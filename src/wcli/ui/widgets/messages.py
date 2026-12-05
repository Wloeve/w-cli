"""Conversation stream widgets: User, SystemNote, Collapsible Thinking, Assistant Markdown."""

from __future__ import annotations

import re
import time

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Markdown, Static

_CODE_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)


class UserMessageWidget(Vertical):
    """Renders a user prompt with Antigravity blue `> ` glyph."""

    def __init__(
        self,
        text: str,
        attached_files: list[str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.user_text = text
        self.attached_files = attached_files or []

    def compose(self) -> ComposeResult:
        with Horizontal(classes="user-row"):
            yield Static("> ", classes="user-prompt-glyph")
            yield Static(self.user_text, classes="user-body", markup=False)
        if self.attached_files:
            tags = "  ".join(f"@{name}" for name in self.attached_files)
            yield Static(tags, classes="user-files", markup=False)


class SystemNoteWidget(Static):
    """Renders an Antigravity indented command note (`  └  ...`)."""

    def __init__(self, message: str, *, tone: str = "normal", **kwargs) -> None:
        color = "#9ca3af"
        glyph_color = "#6e9bf2"
        if tone == "error":
            color = "#fb7185"
            glyph_color = "#fb7185"
        elif tone == "warn":
            color = "#fbbf24"
            glyph_color = "#fbbf24"
        elif tone == "ok":
            color = "#a7f3d0"
            glyph_color = "#34d399"

        rendered = Text()
        rendered.append("  └  ", style=Style(color=glyph_color))
        rendered.append(message, style=Style(color=color))
        super().__init__(rendered, **kwargs)


class ThinkingWidget(Vertical):
    """Collapsible reasoning block toggled globally with Ctrl+O or by clicking."""

    def __init__(self, *, expanded: bool = False, initial_text: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.expanded = expanded
        self._chunks: list[str] = [initial_text] if initial_text else []
        self._started_at: float | None = None
        self._elapsed: float = 0.0
        self._streaming: bool = False
        self._toggle: Static | None = None
        self._body: Static | None = None
        self._last_render_at: float = 0.0

    @property
    def text(self) -> str:
        return "".join(self._chunks)

    def compose(self) -> ComposeResult:
        self._toggle = Static(self._header_text(), classes="thinking-toggle")
        self._body = Static("", classes="thinking-body", markup=False)
        self._body.display = self.expanded
        yield self._toggle
        yield self._body

    def on_mount(self) -> None:
        if self._chunks:
            self._sync_body()

    def _header_text(self) -> Text:
        arrow = "▾" if self.expanded else "▸"
        hint = Text()
        hint.append(f"{arrow} ", style=Style(color="#6e9bf2" if self._streaming else "#6b7280"))
        if self._streaming:
            hint.append("Thinking…", style=Style(color="#9ca3af", italic=True))
        elif self._elapsed > 0:
            hint.append(f"Thought ({self._elapsed:.1f}s)", style=Style(color="#6b7280", italic=True))
        else:
            hint.append("Thought", style=Style(color="#6b7280", italic=True))
        hint.append("  [Ctrl+O]", style=Style(color="#3f3f46"))
        return hint

    def append_delta(self, delta: str) -> None:
        if not delta:
            return
        if not self._streaming:
            self._streaming = True
            self._started_at = time.monotonic()
        self._chunks.append(delta)
        self.display = True
        now = time.monotonic()
        if self._toggle is not None:
            self._toggle.update(self._header_text())
        if self.expanded and (now - self._last_render_at >= 0.05):
            self._last_render_at = now
            self._sync_body()

    def finish(self) -> None:
        if self._streaming and self._started_at is not None:
            self._elapsed = max(0.1, time.monotonic() - self._started_at)
        self._streaming = False
        if self._toggle is not None:
            self._toggle.update(self._header_text())
        if self.expanded:
            self._sync_body()

    def set_expanded(self, expanded: bool) -> None:
        self.expanded = expanded
        if self._toggle is not None:
            self._toggle.update(self._header_text())
        if self._body is not None:
            self._body.display = expanded
            if expanded:
                self._sync_body()

    def _sync_body(self) -> None:
        if self._body is not None:
            self._body.update(self.text.strip())

    def on_click(self) -> None:
        self.set_expanded(not self.expanded)


class AssistantMessageWidget(Vertical):
    """Renders an assistant response with optional thinking block, Markdown, and timings."""

    def __init__(
        self,
        *,
        expand_thinking: bool = False,
        initial_thinking: str = "",
        initial_content: str = "",
        initial_stats: str = "",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._expand_thinking = expand_thinking
        self._content_chunks: list[str] = [initial_content] if initial_content else []
        self._initial_thinking = initial_thinking
        self._stats_text = initial_stats
        self._last_md_flush: float = 0.0
        self.thinking_widget: ThinkingWidget | None = None
        self.markdown_widget: Markdown | None = None
        self.stats_widget: Static | None = None

    @property
    def content_text(self) -> str:
        return "".join(self._content_chunks)

    @property
    def thinking_text(self) -> str:
        return self.thinking_widget.text if self.thinking_widget else ""

    @property
    def stats_text(self) -> str:
        return self._stats_text

    def last_code_block(self) -> str | None:
        matches = _CODE_FENCE_RE.findall(self.content_text)
        return matches[-1].rstrip() if matches else None

    def compose(self) -> ComposeResult:
        self.thinking_widget = ThinkingWidget(
            expanded=self._expand_thinking,
            initial_text=self._initial_thinking,
        )
        self.thinking_widget.display = bool(self._initial_thinking.strip())
        yield self.thinking_widget

        self.markdown_widget = Markdown(
            "".join(self._content_chunks) or " ",
            classes="assistant-body",
        )
        yield self.markdown_widget

        self.stats_widget = Static(self._stats_text, classes="assistant-stats")
        self.stats_widget.display = bool(self._stats_text)
        yield self.stats_widget

    async def append_thinking(self, delta: str) -> None:
        if self.thinking_widget is not None:
            self.thinking_widget.append_delta(delta)

    async def append_content(self, delta: str) -> None:
        if not delta:
            return
        if self.thinking_widget is not None and self.thinking_widget._streaming:
            self.thinking_widget.finish()
        self._content_chunks.append(delta)
        now = time.monotonic()
        if self.markdown_widget is not None and (now - self._last_md_flush >= 0.04):
            self._last_md_flush = now
            await self.markdown_widget.update(self.content_text)

    async def finalize(self, stats: str = "") -> None:
        if self.thinking_widget is not None:
            self.thinking_widget.finish()
        if self.markdown_widget is not None:
            final_md = self.content_text.strip() or "*(无输出)*"
            await self.markdown_widget.update(final_md)
        if stats:
            self._stats_text = stats
        if self.stats_widget is not None and self._stats_text:
            self.stats_widget.update(self._stats_text)
            self.stats_widget.display = True
