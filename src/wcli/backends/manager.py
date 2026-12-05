"""Single-active-backend lifecycle coordinator to prevent 16GB Swap spikes."""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import os
import signal

from wcli.backends.base import BaseBackend, StatusCallback
from wcli.backends.omni_cli import OmniCliBackend
from wcli.backends.openai_http import (
    LlamaServerBackend,
    MlxVlmBackend,
    RemoteOpenAIBackend,
)
from wcli.core.registry import BackendKind, ModelProfile


def create_backend(profile: ModelProfile) -> BaseBackend:
    """Instantiate the appropriate managed backend for a ModelProfile."""
    if profile.kind == BackendKind.OMNI_CLI:
        return OmniCliBackend(profile)
    if profile.kind == BackendKind.MLX_VLM:
        return MlxVlmBackend(profile)
    if profile.kind == BackendKind.LLAMA_SERVER:
        return LlamaServerBackend(profile)
    if profile.kind == BackendKind.REMOTE_OPENAI:
        return RemoteOpenAIBackend(profile)
    raise ValueError(f"未知后端类型: {profile.kind}")


class BackendManager:
    """Guarantees at most one local inference backend process is active at once."""

    def __init__(self) -> None:
        self.active_backend: BaseBackend | None = None
        self.active_profile: ModelProfile | None = None
        self._lock = asyncio.Lock()
        atexit.register(self._sync_cleanup)

    def _sync_cleanup(self) -> None:
        """Last-resort synchronous cleanup when interpreter exits."""
        backend = self.active_backend
        if backend is None or not backend.is_running or backend.pid is None:
            return
        with contextlib.suppress(OSError):
            os.kill(backend.pid, signal.SIGTERM)

    async def switch_profile(
        self,
        profile: ModelProfile,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> BaseBackend:
        """Stop any running backend cleanly before loading the requested model profile."""
        async with self._lock:
            if (
                self.active_backend is not None
                and self.active_profile == profile
                and self.active_backend.is_running
            ):
                return self.active_backend

            if self.active_backend is not None:
                if on_status:
                    on_status(f"正在释放 {self.active_backend.profile.name} 内存...")
                await self.active_backend.stop()
                self.active_backend = None

            self.active_profile = profile
            backend = create_backend(profile)
            await backend.start(
                system_prompt=system_prompt,
                temperature=temperature,
                top_p=top_p,
                on_status=on_status,
            )
            self.active_backend = backend
            return backend

    async def shutdown(self) -> None:
        """Stop the active backend if running."""
        async with self._lock:
            if self.active_backend is not None:
                await self.active_backend.stop()
                self.active_backend = None
