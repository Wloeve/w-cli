"""Abstract interface and event types for local LLM backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from enum import StrEnum

from wcli.core.registry import ModelProfile


class BackendState(StrEnum):
    """Lifecycle states of a managed inference backend."""

    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    GENERATING = "generating"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TurnTimings:
    """Performance metrics reported for a completed generation turn."""

    prompt_tps: float | None = None
    decode_tps: float | None = None
    elapsed_s: float = 0.0
    completion_tokens: int | None = None

    def format_summary(self) -> str:
        """Render a concise single-line metrics summary."""
        parts: list[str] = []
        if self.prompt_tps is not None and self.prompt_tps > 0:
            parts.append(f"Prompt {self.prompt_tps:.1f} t/s")
        if self.decode_tps is not None and self.decode_tps > 0:
            parts.append(f"Decode {self.decode_tps:.1f} t/s")
        if self.completion_tokens:
            parts.append(f"{self.completion_tokens} tok")
        if self.elapsed_s > 0:
            parts.append(f"{self.elapsed_s:.1f}s")
        return " · ".join(parts)


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """Single streamed output event emitted by a backend."""

    kind: str  # "thinking" | "content" | "timings" | "error" | "done"
    text: str = ""
    timings: TurnTimings | None = None


StatusCallback = Callable[[str], None]


class BaseBackend(ABC):
    """Contract implemented by every managed local inference engine."""

    def __init__(self, profile: ModelProfile) -> None:
        self.profile = profile
        self.pid: int | None = None
        self.port: int | None = None

    @property
    @abstractmethod
    def is_running(self) -> bool:
        """Return True if the underlying process is alive and ready."""

    @abstractmethod
    async def start(
        self,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> None:
        """Launch the backend process and wait until ready to accept prompts."""

    @abstractmethod
    async def stop(self) -> None:
        """Terminate the backend process cleanly and release all memory."""

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        user_text: str,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
    ) -> AsyncIterator[StreamEvent]:
        """Stream a chat turn and yield StreamEvent objects."""
        yield StreamEvent(kind="done")  # pragma: no cover

    @abstractmethod
    async def cancel_turn(self) -> None:
        """Abort the active generation turn without unloading the model."""

    @abstractmethod
    async def reset_conversation(self) -> None:
        """Reset stateful backend conversation memory (e.g. KV cache/history)."""

    def debug_info(self) -> dict[str, str]:
        """Return runtime details for `/status` display."""
        return {
            "engine": self.profile.kind.value,
            "pid": str(self.pid or "-"),
            "port": str(self.port or "-"),
            "ctx": self.profile.ctx_label,
            "mode": self.profile.mode,
        }
