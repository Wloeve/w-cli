"""OpenAI-compatible HTTP + SSE backends (managed local servers and remote APIs)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

from wcli.backends.base import BaseBackend, StatusCallback, StreamEvent, TurnTimings
from wcli.core.registry import ModelProfile


def resolve_mlx_python_bin() -> Path:
    """Resolve the Python interpreter containing `mlx_vlm`."""
    override = os.environ.get("WCLI_MLX_PYTHON")
    if override:
        return Path(override).expanduser()
    candidate = Path.home() / ".local" / "share" / "mlx-vlm-env" / "bin" / "python"
    if candidate.exists():
        return candidate
    return Path(sys.executable)


def resolve_llama_server_bin() -> Path:
    """Resolve `llama-server` via `WCLI_LLAMA_SERVER_BIN`, PATH, or `~/.local/bin`."""
    override = os.environ.get("WCLI_LLAMA_SERVER_BIN")
    if override:
        return Path(override).expanduser()
    which = shutil.which("llama-server")
    if which:
        return Path(which)
    return Path.home() / ".local" / "bin" / "llama-server"


def normalize_openai_base_url(raw_url: str) -> str:
    """Ensure base URL is normalized to include `/v1` when no version suffix is present."""
    clean = raw_url.strip().rstrip("/")
    if not clean:
        return "http://127.0.0.1:11434/v1"
    if clean.endswith("/v1") or "/v1/" in clean:
        return clean
    return f"{clean}/v1"


def find_free_port() -> int:
    """Bind an ephemeral localhost TCP socket briefly to allocate an unused port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def parse_sse_data(line: str) -> dict | None:
    """Parse a single SSE `data: ...` line, returning None for comments or `[DONE]`."""
    stripped = line.strip()
    if not stripped.startswith("data:"):
        return None
    payload = stripped[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        obj = json.loads(payload)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


class _BaseOpenAISSEBackend(BaseBackend):
    """Shared OpenAI Chat Completions SSE streaming client."""

    def __init__(self, profile: ModelProfile) -> None:
        super().__init__(profile)
        self._client: httpx.AsyncClient | None = None
        self._active_response: httpx.Response | None = None
        self._cancel_requested: bool = False
        self._resolved_model_id: str = profile.name

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        user_text: str,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
    ) -> AsyncIterator[StreamEvent]:
        _ = user_text
        if not self.is_running or self._client is None:
            await self.start(system_prompt=system_prompt, temperature=temperature, top_p=top_p)
        assert self._client is not None

        self._cancel_requested = False
        started = time.monotonic()
        payload = {
            "model": self._resolved_model_id,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "top_p": top_p,
        }

        last_timings: TurnTimings | None = None
        token_chunks = 0

        try:
            async with self._client.stream("POST", "/chat/completions", json=payload) as resp:
                self._active_response = resp
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    yield StreamEvent(kind="error", text=f"HTTP {resp.status_code}: {body.strip()}")
                    yield StreamEvent(
                        kind="done",
                        timings=TurnTimings(elapsed_s=time.monotonic() - started),
                    )
                    return

                async for line in resp.aiter_lines():
                    if self._cancel_requested:
                        break
                    data = parse_sse_data(line)
                    if data is None:
                        continue

                    if "error" in data:
                        err = data["error"]
                        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        yield StreamEvent(kind="error", text=msg)
                        continue

                    choices = data.get("choices") or []
                    if choices:
                        delta = choices[0].get("delta") or {}
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if reasoning:
                            token_chunks += 1
                            yield StreamEvent(kind="thinking", text=str(reasoning))
                        content = delta.get("content") or ""
                        if content:
                            token_chunks += 1
                            yield StreamEvent(kind="content", text=str(content))

                    raw_timings = data.get("timings")
                    if isinstance(raw_timings, dict):
                        last_timings = TurnTimings(
                            prompt_tps=raw_timings.get("prompt_per_second"),
                            decode_tps=raw_timings.get("predicted_per_second"),
                            elapsed_s=time.monotonic() - started,
                            completion_tokens=raw_timings.get("predicted_n"),
                        )
                    elif isinstance(data.get("usage"), dict):
                        comp_tokens = data["usage"].get("completion_tokens")
                        elapsed = max(0.01, time.monotonic() - started)
                        if comp_tokens:
                            last_timings = TurnTimings(
                                decode_tps=float(comp_tokens) / elapsed,
                                elapsed_s=elapsed,
                                completion_tokens=int(comp_tokens),
                            )
        except httpx.HTTPError as exc:
            if not self._cancel_requested:
                yield StreamEvent(kind="error", text=f"请求失败: {exc}")
        finally:
            self._active_response = None

        elapsed = time.monotonic() - started
        if last_timings is None and token_chunks > 0 and elapsed > 0:
            last_timings = TurnTimings(
                decode_tps=token_chunks / elapsed,
                elapsed_s=elapsed,
                completion_tokens=token_chunks,
            )
        if last_timings is not None:
            yield StreamEvent(kind="timings", timings=last_timings)
        yield StreamEvent(kind="done", timings=last_timings or TurnTimings(elapsed_s=elapsed))

    async def cancel_turn(self) -> None:
        self._cancel_requested = True
        if self._active_response is not None:
            with contextlib.suppress(Exception):
                await self._active_response.aclose()

    async def reset_conversation(self) -> None:
        # HTTP API is stateless per request; clearing UI history resets context cleanly.
        return


class RemoteOpenAIBackend(_BaseOpenAISSEBackend):
    """Connects directly to an external OpenAI-compatible HTTP endpoint (Ollama/vLLM/OpenAI)."""

    def __init__(self, profile: ModelProfile) -> None:
        super().__init__(profile)
        self._base_url = normalize_openai_base_url(profile.base_url)

    @property
    def is_running(self) -> bool:
        return self._client is not None

    async def start(
        self,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> None:
        _ = system_prompt, temperature, top_p
        await self.stop()

        headers: dict[str, str] = {}
        if self.profile.api_key:
            headers["Authorization"] = f"Bearer {self.profile.api_key}"

        if on_status:
            on_status(f"正在连接 {self._base_url}...")

        self._client = httpx.AsyncClient(base_url=self._base_url, headers=headers, timeout=None)
        if self.profile.name in ("", "auto"):
            try:
                resp = await self._client.get("/models", timeout=5.0)
                if resp.status_code == 200:
                    items = resp.json().get("data") or []
                    if items and items[0].get("id"):
                        self._resolved_model_id = str(items[0]["id"])
            except httpx.HTTPError as exc:
                await self.stop()
                raise RuntimeError(f"无法连接远端服务 {self._base_url}: {exc}") from exc

        if on_status:
            on_status(f"{self._resolved_model_id} (API) 已就绪")

    async def stop(self) -> None:
        await self.cancel_turn()
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def debug_info(self) -> dict[str, str]:
        return {
            "engine": "remote_openai",
            "pid": "-",
            "port": self._base_url,
            "ctx": self.profile.ctx_label,
            "mode": "api",
        }


class _ManagedOpenAIServerBackend(_BaseOpenAISSEBackend):
    """Shared lifecycle + OpenAI Chat Completions SSE streaming for managed local subprocesses."""

    def __init__(self, profile: ModelProfile) -> None:
        super().__init__(profile)
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_lines: deque[str] = deque(maxlen=60)
        self._drain_tasks: list[asyncio.Task[None]] = []
        self._resolved_model_id = str(profile.model_path)

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_server_cmd(self, port: int) -> list[str]:
        raise NotImplementedError

    async def _poll_until_ready(
        self,
        client: httpx.AsyncClient,
        on_status: StatusCallback | None,
    ) -> None:
        raise NotImplementedError

    async def start(
        self,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> None:
        _ = system_prompt, temperature, top_p
        await self.stop()

        port = find_free_port()
        self.port = port
        cmd = self._build_server_cmd(port)
        self._stderr_lines.clear()
        self._cancel_requested = False

        if on_status:
            on_status(f"正在启动 {self.profile.label} (127.0.0.1:{port})...")

        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.pid = self._proc.pid
        self._drain_tasks = [
            asyncio.create_task(self._drain_pipe(self._proc.stdout)),
            asyncio.create_task(self._drain_pipe(self._proc.stderr)),
        ]
        self._client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/v1", timeout=None)
        root_client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=None)

        try:
            await asyncio.wait_for(self._poll_until_ready(root_client, on_status), timeout=180.0)
        except Exception:
            await self.stop()
            raise
        finally:
            await root_client.aclose()

    async def _drain_pipe(self, stream) -> None:
        if stream is None:
            return
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, stream.readline)
            if not line:
                break
            decoded = line.decode("utf-8", errors="replace").rstrip()
            if decoded:
                self._stderr_lines.append(decoded)

    def _ensure_alive(self) -> None:
        if self._proc is not None and self._proc.poll() is not None:
            tail = "\n".join(self._stderr_lines)
            raise RuntimeError(
                f"后端进程已退出 (exit={self._proc.returncode}):\n{tail or '(无日志输出)'}"
            )

    async def stop(self) -> None:
        await self.cancel_turn()
        if self._client is not None:
            await self._client.aclose()
            self._client = None

        proc = self._proc
        self._proc = None
        self.pid = None
        self.port = None

        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.terminate()
            for _ in range(30):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)

        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

        for task in self._drain_tasks:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        self._drain_tasks.clear()


class MlxVlmBackend(_ManagedOpenAIServerBackend):
    """Managed `mlx_vlm.server` backend for Apple Silicon MLX models."""

    def __init__(self, profile: ModelProfile, python_bin: Path | None = None) -> None:
        super().__init__(profile)
        self.python_bin = python_bin or resolve_mlx_python_bin()

    def _build_server_cmd(self, port: int) -> list[str]:
        if not self.python_bin.exists():
            raise FileNotFoundError(f"找不到 mlx-vlm Python: {self.python_bin}")
        return [
            str(self.python_bin),
            "-m",
            "mlx_vlm.server",
            "--model-dir",
            str(self.profile.model_path.parent),
            "--model",
            str(self.profile.model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--max-kv-size",
            str(self.profile.ctx_size),
            "--max-num-seqs",
            "1",
            "--prefill-step-size",
            "512",
        ]

    async def _poll_until_ready(
        self,
        client: httpx.AsyncClient,
        on_status: StatusCallback | None,
    ) -> None:
        while True:
            self._ensure_alive()
            try:
                resp = await client.get("/health", timeout=2.0)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("preload_failures"):
                        raise RuntimeError(f"MLX 模型预加载失败: {data['preload_failures']}")
                    if data.get("model_ready"):
                        loaded = data.get("loaded_model")
                        if isinstance(loaded, str) and loaded:
                            self._resolved_model_id = loaded
                        else:
                            await self._resolve_model_from_list(client)
                        if on_status:
                            on_status(f"{self.profile.label} 已就绪")
                        return
                    progress = data.get("model_load_progress")
                    if on_status and progress is not None:
                        if isinstance(progress, dict):
                            stage = progress.get("stage", "loading")
                            pct = progress.get("stage_percent")
                            done = progress.get("completed_layers")
                            total = progress.get("total_layers")
                            if pct is not None and done is not None and total is not None:
                                on_status(f"正在加载 {self.profile.name} ({stage} {pct:.0f}% · {done}/{total})...")
                            else:
                                on_status(f"正在加载 {self.profile.name} ({stage})...")
                        else:
                            on_status(f"正在加载 {self.profile.name} ({progress})...")
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.4)

    async def _resolve_model_from_list(self, client: httpx.AsyncClient) -> None:
        try:
            resp = await client.get("/v1/models", timeout=2.0)
            if resp.status_code == 200:
                items = resp.json().get("data") or []
                for item in items:
                    mid = item.get("id", "")
                    if self.profile.model_path.name in mid or str(self.profile.model_path) == mid:
                        self._resolved_model_id = mid
                        return
                if items:
                    self._resolved_model_id = items[0].get("id", str(self.profile.model_path))
        except httpx.HTTPError:
            pass


class LlamaServerBackend(_ManagedOpenAIServerBackend):
    """Managed standard `llama-server` backend for GGUF models."""

    def __init__(self, profile: ModelProfile, binary: Path | None = None) -> None:
        super().__init__(profile)
        self.binary = binary or resolve_llama_server_bin()

    def _build_server_cmd(self, port: int) -> list[str]:
        if not self.binary.exists():
            raise FileNotFoundError(f"找不到 llama-server: {self.binary}")
        return [
            str(self.binary),
            "-m",
            str(self.profile.model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "-ngl",
            "99",
            "-fa",
            "on",
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
            "-c",
            str(self.profile.ctx_size),
            "-np",
            "1",
            "--jinja",
        ]

    async def _poll_until_ready(
        self,
        client: httpx.AsyncClient,
        on_status: StatusCallback | None,
    ) -> None:
        while True:
            self._ensure_alive()
            try:
                resp = await client.get("/health", timeout=2.0)
                if resp.status_code == 200:
                    self._resolved_model_id = self.profile.model_path.name
                    if on_status:
                        on_status(f"{self.profile.label} 已就绪")
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.4)
