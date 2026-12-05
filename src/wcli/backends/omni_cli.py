"""PTY-managed backend for tc-mb/llama.cpp-omni (`llama-omni-cli`)."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
import pty
import re
import shutil
import signal
import subprocess
import termios
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

from wcli.backends.base import BaseBackend, StatusCallback, StreamEvent, TurnTimings
from wcli.core.registry import ModelProfile


def resolve_omni_cli_bin() -> Path:
    """Resolve `llama-omni-cli` via `WCLI_OMNI_CLI_BIN`, PATH, or `~/.local/bin`."""
    override = os.environ.get("WCLI_OMNI_CLI_BIN")
    if override:
        return Path(override).expanduser()
    which = shutil.which("llama-omni-cli")
    if which:
        return Path(which)
    return Path.home() / ".local" / "bin" / "llama-omni-cli"

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TIMINGS_RE = re.compile(
    r"\[ Prompt:\s*([0-9.]+)\s*t/s\s*\|\s*Generation:\s*([0-9.]+)\s*t/s\s*\]"
)

START_THINKING_MARKER = "[Start thinking]\n"
END_THINKING_MARKER = "\n[End thinking]\n\n"
PROMPT_MARKER = "\n> "


def encode_omni_prompt(text: str) -> bytes:
    """Encode multiline text according to `common/console.cpp` readline_simple rules."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines:
        return b" \n"

    # Prevent cli.cpp from treating user text starting with '/' as an internal slash command.
    if lines[0].startswith("/"):
        lines[0] = " " + lines[0]

    encoded_lines: list[str] = []
    last_idx = len(lines) - 1
    for idx, line in enumerate(lines):
        if idx < last_idx:
            # In readline_simple, trailing '\' toggles multiline_input (from false -> true).
            if line.endswith("\\"):
                encoded_lines.append(line + " \\")
            else:
                encoded_lines.append(line + "\\")
        else:
            # Trailing '/' forces return-control immediately; trailing '\' waits for another line.
            if line.endswith("/") or line.endswith("\\"):
                encoded_lines.append(line + " ")
            else:
                encoded_lines.append(line)

    return ("\n".join(encoded_lines) + "\n").encode("utf-8")


def _trailing_partial_len(text: str, markers: tuple[str, ...]) -> int:
    """Return length of the longest suffix of `text` that is a proper prefix of any marker."""
    max_len = 0
    for marker in markers:
        limit = min(len(text), len(marker) - 1)
        for k in range(limit, 0, -1):
            if text.endswith(marker[:k]):
                if k > max_len:
                    max_len = k
                break
    return max_len


class OmniStreamParser:
    """Incremental parser for `llama-omni-cli --simple-io --color off` PTY output."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.phase: str = "boot"  # "boot" | "idle" | "generating" | "clearing" | "cancelling"
        self._buf: str = ""
        self._in_thinking: bool = False
        self._saw_timings: bool = False
        self._pending_newlines: str = ""

    def start_turn(self) -> None:
        self.phase = "generating"
        self._in_thinking = False
        self._saw_timings = False
        self._pending_newlines = ""
        self._buf = ""

    def start_clear(self) -> None:
        self.phase = "clearing"
        self._in_thinking = False
        self._saw_timings = False
        self._pending_newlines = ""
        self._buf = ""

    def start_cancel(self) -> None:
        if self.phase == "generating":
            self.phase = "cancelling"

    def feed(self, raw_bytes: bytes) -> list[StreamEvent]:
        """Feed raw PTY bytes and return parsed StreamEvents."""
        chunk = self._decoder.decode(raw_bytes)
        if not chunk:
            return []
        chunk = chunk.replace("\r\n", "\n").replace("\r", "")
        chunk = _ANSI_ESCAPE_RE.sub("", chunk)
        self._buf += chunk

        events: list[StreamEvent] = []

        if self.phase in ("boot", "clearing"):
            idx = self._buf.rfind(PROMPT_MARKER)
            if idx != -1 and idx + len(PROMPT_MARKER) == len(self._buf):
                self._buf = ""
                self.phase = "idle"
                events.append(StreamEvent(kind="ready"))
            elif len(self._buf) > 4096:
                self._buf = self._buf[-512:]
            return events

        if self.phase == "cancelling":
            if self._buf.endswith(PROMPT_MARKER):
                self._buf = ""
                self._in_thinking = False
                self.phase = "idle"
                events.append(StreamEvent(kind="done"))
            return events

        if self.phase != "generating":
            return events

        # Process streaming output deterministically even when markers split across reads.
        while self._buf:
            # Remove leading prompt echo if any stray whitespace preceded Start thinking.
            if START_THINKING_MARKER in self._buf and not self._in_thinking:
                idx = self._buf.find(START_THINKING_MARKER)
                before = self._buf[:idx]
                if before:
                    self._emit_content(before, events)
                self._buf = self._buf[idx + len(START_THINKING_MARKER) :]
                self._in_thinking = True
                continue

            if self._in_thinking and END_THINKING_MARKER in self._buf:
                idx = self._buf.find(END_THINKING_MARKER)
                thought_part = self._buf[:idx]
                if thought_part:
                    events.append(StreamEvent(kind="thinking", text=thought_part))
                self._buf = self._buf[idx + len(END_THINKING_MARKER) :]
                self._in_thinking = False
                continue

            # Detect `[ Prompt: ... | Generation: ... ]` line emitted after generation finishes.
            m_timings = _TIMINGS_RE.search(self._buf)
            if m_timings:
                before = self._buf[: m_timings.start()]
                # Strip separating blank lines inserted by cli.cpp right before timings.
                before_trimmed = before.rstrip("\n")
                if before_trimmed:
                    if self._in_thinking:
                        events.append(StreamEvent(kind="thinking", text=before_trimmed))
                        self._in_thinking = False
                    else:
                        self._emit_content(before_trimmed, events, flush_newlines=False)
                self._pending_newlines = ""
                self._saw_timings = True
                timings = TurnTimings(
                    prompt_tps=float(m_timings.group(1)),
                    decode_tps=float(m_timings.group(2)),
                )
                events.append(StreamEvent(kind="timings", timings=timings))
                self._buf = self._buf[m_timings.end() :]
                continue

            # Detect Error: line from cli.cpp
            if self._buf.startswith("Error: ") and "\n" in self._buf:
                nl = self._buf.find("\n")
                err_msg = self._buf[7:nl].strip()
                self._buf = self._buf[nl + 1 :]
                events.append(StreamEvent(kind="error", text=err_msg))
                continue

            # After timings have been printed, `\n> ` signals ready for the next user turn.
            if self._saw_timings and self._buf.endswith(PROMPT_MARKER):
                self._buf = ""
                self._in_thinking = False
                self._pending_newlines = ""
                self.phase = "idle"
                events.append(StreamEvent(kind="done"))
                break

            # Hold back any suffix that might be the start of a marker or timings block.
            markers = (
                START_THINKING_MARKER,
                END_THINKING_MARKER,
                "[ Prompt:",
                PROMPT_MARKER,
                "Error: ",
            )
            hold = _trailing_partial_len(self._buf, markers)
            idx_prompt = self._buf.rfind("[ Prompt:")
            if idx_prompt != -1 and "\n" not in self._buf[idx_prompt:] and len(self._buf) - idx_prompt < 120:
                hold = max(hold, len(self._buf) - idx_prompt)
            if self._saw_timings:
                # After timings, only whitespace and PROMPT_MARKER remain; wait cleanly.
                break

            emit_len = len(self._buf) - hold
            if emit_len <= 0:
                break

            safe = self._buf[:emit_len]
            self._buf = self._buf[emit_len:]
            if self._in_thinking:
                events.append(StreamEvent(kind="thinking", text=safe))
            else:
                self._emit_content(safe, events)

        return events

    def _emit_content(
        self,
        text: str,
        events: list[StreamEvent],
        *,
        flush_newlines: bool = True,
    ) -> None:
        """Buffer trailing newlines briefly so cli.cpp's closing `\\n\\n` before timings isn't emitted."""
        combined = self._pending_newlines + text
        self._pending_newlines = ""
        if not combined:
            return
        if flush_newlines:
            stripped = combined.rstrip("\n")
            trailing = combined[len(stripped) :]
            # Hold at most 2 trailing newlines in case `[ Prompt:` immediately follows.
            if len(trailing) > 2:
                emit_now = stripped + trailing[:-2]
                self._pending_newlines = trailing[-2:]
            elif stripped:
                emit_now = stripped
                self._pending_newlines = trailing
            else:
                self._pending_newlines = trailing
                emit_now = ""
            if emit_now:
                events.append(StreamEvent(kind="content", text=emit_now))
        else:
            events.append(StreamEvent(kind="content", text=combined))


class OmniCliBackend(BaseBackend):
    """Managed PTY wrapper around `llama-omni-cli`."""

    def __init__(self, profile: ModelProfile, binary: Path | None = None) -> None:
        super().__init__(profile)
        self.binary = binary or resolve_omni_cli_bin()
        self._proc: subprocess.Popen[bytes] | None = None
        self._master_fd: int | None = None
        self._parser = OmniStreamParser()
        self._event_queue: asyncio.Queue[StreamEvent] = asyncio.Queue()
        self._stderr_lines: deque[str] = deque(maxlen=40)
        self._stderr_task: asyncio.Task[None] | None = None
        self._reader_attached: bool = False
        self._loaded_system_prompt: str = ""

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_args(self, *, system_prompt: str, temperature: float, top_p: float) -> list[str]:
        args = [
            str(self.binary),
            "--simple-io",
            "--color",
            "off",
            "--no-display-prompt",
            "-m",
            str(self.profile.model_path),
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
            "--min-p",
            "0",
            "--temp",
            f"{temperature:.2f}",
            "--top-p",
            f"{top_p:.2f}",
            "--jinja",
        ]
        if self.profile.mode == "les":
            args.extend(["--moe-slot-bank", "864", "--moe-predictor"])
        if system_prompt.strip():
            args.extend(["-sys", system_prompt.strip()])
        return args

    async def start(
        self,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> None:
        await self.stop()
        if not self.binary.exists():
            raise FileNotFoundError(f"找不到 llama-omni-cli: {self.binary}")

        loop = asyncio.get_running_loop()
        master_fd, slave_fd = pty.openpty()

        # Disable local echo and ONLCR CR translation so PTY stdout matches raw cli.cpp output.
        attrs = termios.tcgetattr(slave_fd)
        attrs[3] &= ~(termios.ECHO | termios.ECHOE | termios.ECHOK | termios.ECHONL)
        attrs[1] &= ~termios.ONLCR
        termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)

        args = self._build_args(system_prompt=system_prompt, temperature=temperature, top_p=top_p)
        if on_status:
            on_status(f"正在加载 {self.profile.label}...")

        self._parser = OmniStreamParser()
        self._event_queue = asyncio.Queue()
        self._stderr_lines.clear()
        self._loaded_system_prompt = system_prompt.strip()

        try:
            self._proc = subprocess.Popen(
                args,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=subprocess.PIPE,
                close_fds=True,
                start_new_session=True,
            )
        except Exception:
            os.close(slave_fd)
            os.close(master_fd)
            raise
        finally:
            with contextlib.suppress(OSError):
                os.close(slave_fd)

        self.pid = self._proc.pid
        self._master_fd = master_fd
        os.set_blocking(master_fd, False)

        loop.add_reader(master_fd, self._on_pty_readable)
        self._reader_attached = True
        self._stderr_task = asyncio.create_task(self._drain_stderr())

        try:
            await asyncio.wait_for(self._wait_for_ready(on_status=on_status), timeout=180.0)
        except Exception:
            await self.stop()
            raise

    def _on_pty_readable(self) -> None:
        if self._master_fd is None:
            return
        try:
            data = os.read(self._master_fd, 8192)
        except BlockingIOError:
            return
        except OSError:
            data = b""

        if not data:
            self._detach_reader()
            self._event_queue.put_nowait(StreamEvent(kind="eof"))
            return

        for evt in self._parser.feed(data):
            self._event_queue.put_nowait(evt)

    def _detach_reader(self) -> None:
        if self._reader_attached and self._master_fd is not None:
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().remove_reader(self._master_fd)
            self._reader_attached = False

    async def _drain_stderr(self) -> None:
        if self._proc is None or self._proc.stderr is None:
            return
        loop = asyncio.get_running_loop()
        stream = self._proc.stderr
        while True:
            line = await loop.run_in_executor(None, stream.readline)
            if not line:
                break
            decoded = line.decode("utf-8", errors="replace").rstrip()
            if decoded:
                self._stderr_lines.append(decoded)

    async def _wait_for_ready(self, *, on_status: StatusCallback | None = None) -> None:
        while True:
            evt = await self._event_queue.get()
            if evt.kind == "ready":
                if on_status:
                    on_status(f"{self.profile.label} 已就绪")
                return
            if evt.kind == "eof":
                tail = "\n".join(self._stderr_lines)
                raise RuntimeError(f"llama-omni-cli 提前退出:\n{tail or '(无 stderr 输出)'}")

    def _write_pty(self, payload: bytes) -> None:
        if self._master_fd is None or not self.is_running:
            raise RuntimeError("llama-omni-cli 进程未运行")
        view = memoryview(payload)
        while view:
            written = os.write(self._master_fd, view)
            view = view[written:]

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        user_text: str,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
    ) -> AsyncIterator[StreamEvent]:
        _ = messages, temperature, top_p
        # If system prompt changed on an existing omni session, restart so -sys takes effect.
        if not self.is_running or system_prompt.strip() != self._loaded_system_prompt:
            await self.start(system_prompt=system_prompt, temperature=temperature, top_p=top_p)

        # Drain any stale events before issuing the turn.
        while not self._event_queue.empty():
            self._event_queue.get_nowait()

        started = time.monotonic()
        self._parser.start_turn()
        self._write_pty(encode_omni_prompt(user_text))

        while True:
            evt = await self._event_queue.get()
            if evt.kind == "eof":
                tail = "\n".join(self._stderr_lines)
                yield StreamEvent(
                    kind="error",
                    text=f"模型进程意外退出:\n{tail}" if tail else "模型进程意外退出",
                )
                yield StreamEvent(kind="done", timings=TurnTimings(elapsed_s=time.monotonic() - started))
                return
            if evt.kind == "timings" and evt.timings is not None:
                yield StreamEvent(
                    kind="timings",
                    timings=TurnTimings(
                        prompt_tps=evt.timings.prompt_tps,
                        decode_tps=evt.timings.decode_tps,
                        elapsed_s=time.monotonic() - started,
                    ),
                )
                continue
            if evt.kind == "done":
                yield StreamEvent(kind="done", timings=TurnTimings(elapsed_s=time.monotonic() - started))
                return
            yield evt

    async def cancel_turn(self) -> None:
        if not self.is_running or self._proc is None:
            return
        self._parser.start_cancel()
        try:
            os.kill(self._proc.pid, signal.SIGINT)
        except OSError:
            return

        # Wait briefly for prompt return so the session remains clean.
        deadline = time.monotonic() + 3.0
        while self._parser.phase == "cancelling" and time.monotonic() < deadline:
            try:
                evt = await asyncio.wait_for(self._event_queue.get(), timeout=0.5)
                if evt.kind in ("done", "eof"):
                    break
            except TimeoutError:
                continue

    async def reset_conversation(self) -> None:
        if not self.is_running:
            return
        while not self._event_queue.empty():
            self._event_queue.get_nowait()
        self._parser.start_clear()
        self._write_pty(b"/clear\n")
        try:
            await asyncio.wait_for(self._wait_for_ready(), timeout=5.0)
        except TimeoutError:
            await self.stop()

    async def stop(self) -> None:
        self._detach_reader()
        proc = self._proc
        self._proc = None
        self.pid = None

        if proc is not None and proc.poll() is None:
            try:
                if self._master_fd is not None:
                    os.write(self._master_fd, b"/exit\n")
            except OSError:
                pass
            for _ in range(25):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)

        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.terminate()
            for _ in range(20):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)

        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

        if self._stderr_task is not None:
            self._stderr_task.cancel()
            with contextlib.suppress(BaseException):
                await self._stderr_task
            self._stderr_task = None

        if self._master_fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._master_fd)
            self._master_fd = None

    def debug_info(self) -> dict[str, str]:
        info = super().debug_info()
        info["binary"] = str(self.binary)
        info["model_path"] = str(self.profile.model_path)
        return info
