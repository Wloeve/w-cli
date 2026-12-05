"""Minimalist 1-row footer bar matching the Antigravity CLI screenshot."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static

from wcli.backends.base import BackendState
from wcli.core.memory import MemoryStats


class FooterBar(Horizontal):
    """Single-line status footer rendered beneath the composer hairline."""

    def __init__(self, model_label: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self._model_label = model_label
        self._backend_state = BackendState.IDLE
        self._status_note = ""
        self._last_speed = ""
        self._memory = MemoryStats(free_pct=0, swap_used_mb=0, health="ok")

    def compose(self) -> ComposeResult:
        yield Static(self._render_left(), id="footer-left")
        yield Static(self._render_right(), id="footer-right")

    def set_model_label(self, label: str) -> None:
        self._model_label = label
        self._refresh_bar()

    def set_state(self, state: BackendState, note: str = "") -> None:
        self._backend_state = state
        self._status_note = note
        self._refresh_bar()

    def set_speed(self, speed_summary: str) -> None:
        self._last_speed = speed_summary
        self._refresh_bar()

    def set_memory(self, stats: MemoryStats) -> None:
        self._memory = stats
        self._refresh_bar()

    def _refresh_bar(self) -> None:
        try:
            self.query_one("#footer-left", Static).update(self._render_left())
            self.query_one("#footer-right", Static).update(self._render_right())
        except Exception:
            pass

    def _render_left(self) -> Text:
        out = Text()
        if self._backend_state == BackendState.GENERATING:
            out.append("● ", style=Style(color="#6e9bf2"))
            out.append("Generating…", style=Style(color="#d1d5db"))
            out.append("  ·  Esc interrupt  ·  Ctrl+O thinking", style=Style(color="#52525b"))
        elif self._backend_state == BackendState.LOADING:
            out.append("◐ ", style=Style(color="#fbbf24"))
            out.append(self._status_note or "Loading model…", style=Style(color="#d1d5db"))
        elif self._backend_state == BackendState.ERROR:
            out.append("▲ ", style=Style(color="#fb7185"))
            out.append(self._status_note or "Error", style=Style(color="#fb7185"))
        elif self._status_note:
            out.append(self._status_note, style=Style(color="#9ca3af"))
        else:
            out.append("? for shortcuts", style=Style(color="#71717a"))
            if self._last_speed:
                out.append(f"  ·  {self._last_speed}", style=Style(color="#52525b"))
        return out

    def _render_right(self) -> Text:
        out = Text()
        dot_color = {
            BackendState.READY: "#34d399",
            BackendState.GENERATING: "#6e9bf2",
            BackendState.LOADING: "#fbbf24",
            BackendState.ERROR: "#fb7185",
            BackendState.IDLE: "#52525b",
        }[self._backend_state]

        out.append("● ", style=Style(color=dot_color))
        out.append(self._model_label, style=Style(color="#9ca3af"))

        if self._memory.free_pct > 0 or self._memory.swap_used_mb > 0:
            swap_color = {
                "ok": "#52525b",
                "warn": "#fbbf24",
                "danger": "#fb7185",
            }[self._memory.health]
            out.append("  ·  ", style=Style(color="#3f3f46"))
            out.append(f"RAM {self._memory.free_pct}%", style=Style(color="#71717a"))
            out.append(f" · Swap {self._memory.swap_used_mb}M", style=Style(color=swap_color))
        return out
