"""Antigravity-style bottom composer, history input, and `/` / `@` completion popup."""

from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from rich.text import Text
from textual import events
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import OptionList, Static, TextArea
from textual.widgets.option_list import Option


@dataclass(frozen=True, slots=True)
class CompletionEntry:
    """Single item shown inside the floating `/` or `@` completion popup."""

    insert_text: str
    label: str
    detail: str
    kind: str  # "command" | "file"


class CompletionPopup(Vertical):
    """Floating suggestion list anchored right above the hairline composer."""

    class Accepted(Message):
        def __init__(self, entry: CompletionEntry, *, submit_command: bool = False) -> None:
            super().__init__()
            self.entry = entry
            self.submit_command = submit_command

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._entries: list[CompletionEntry] = []

    def compose(self):
        yield OptionList(id="completion-options")

    @property
    def is_open(self) -> bool:
        return self.has_class("visible") and bool(self._entries)

    def show_entries(self, entries: list[CompletionEntry]) -> None:
        self._entries = entries
        opt_list = self.query_one("#completion-options", OptionList)
        opt_list.clear_options()
        if not entries:
            self.remove_class("visible")
            return

        options: list[Option] = []
        for item in entries:
            line = Text()
            if item.kind == "command":
                line.append(f" {item.label:<16}", style=Style(color="#93c5fd", bold=True))
                line.append(item.detail, style=Style(color="#9ca3af"))
            else:
                line.append(" @", style=Style(color="#6e9bf2", bold=True))
                line.append(item.label, style=Style(color="#e5e7eb"))
            options.append(Option(line, id=item.insert_text))

        opt_list.add_options(options)
        opt_list.highlighted = 0
        self.add_class("visible")

    def hide(self) -> None:
        self._entries = []
        self.remove_class("visible")

    def move_selection(self, delta: int) -> None:
        if not self.is_open:
            return
        opt_list = self.query_one("#completion-options", OptionList)
        count = len(self._entries)
        if count == 0:
            return
        current = opt_list.highlighted or 0
        opt_list.highlighted = (current + delta) % count

    def current_entry(self) -> CompletionEntry | None:
        if not self.is_open:
            return None
        opt_list = self.query_one("#completion-options", OptionList)
        idx = opt_list.highlighted
        if idx is None or not (0 <= idx < len(self._entries)):
            idx = 0
        return self._entries[idx]

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if 0 <= event.option_index < len(self._entries):
            self.post_message(self.Accepted(self._entries[event.option_index]))


class AttachmentsStrip(Static):
    """Subtle strip showing manually queued files from `/read`."""

    def set_files(self, paths: list[str]) -> None:
        if not paths:
            self.remove_class("visible")
            self.update("")
            return
        line = Text("  Attached: ", style=Style(color="#71717a"))
        for idx, item in enumerate(paths):
            if idx:
                line.append("  ")
            line.append(f"@{item}", style=Style(color="#6e9bf2"))
        self.update(line)
        self.add_class("visible")


class ChatInput(TextArea):
    """Borderless auto-sizing input box matching Antigravity CLI prompt ergonomics."""

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    class OpenHelpRequested(Message):
        pass

    def __init__(self, **kwargs) -> None:
        super().__init__(
            "",
            soft_wrap=True,
            show_line_numbers=False,
            highlight_cursor_line=False,
            tab_behavior="focus",
            compact=True,
            placeholder="Ask anything, / for commands, @ for files",
            **kwargs,
        )
        self._history: list[str] = []
        self._history_idx: int | None = None
        self._draft_before_history: str = ""
        self.popup_provider: CompletionPopup | None = None

    def record_history(self, text: str) -> None:
        stripped = text.strip()
        if stripped and (not self._history or self._history[-1] != stripped):
            self._history.append(stripped)
        self._history_idx = None
        self._draft_before_history = ""

    def sync_height(self) -> None:
        lines = max(1, min(8, self.text.count("\n") + 1))
        self.styles.height = lines

    def on_text_area_changed(self, _event: TextArea.Changed) -> None:
        self.sync_height()

    async def _on_key(self, event: events.Key) -> None:
        popup = self.popup_provider
        popup_open = popup is not None and popup.is_open

        if event.key == "question_mark" and not self.text and not popup_open:
            event.prevent_default()
            event.stop()
            self.post_message(self.OpenHelpRequested())
            return

        if popup_open and popup is not None:
            if event.key == "up":
                event.prevent_default()
                event.stop()
                popup.move_selection(-1)
                return
            if event.key == "down":
                event.prevent_default()
                event.stop()
                popup.move_selection(1)
                return
            if event.key == "tab":
                event.prevent_default()
                event.stop()
                entry = popup.current_entry()
                if entry is not None:
                    popup.post_message(CompletionPopup.Accepted(entry))
                return
            if event.key == "enter":
                entry = popup.current_entry()
                if entry is not None and entry.kind == "file":
                    event.prevent_default()
                    event.stop()
                    popup.post_message(CompletionPopup.Accepted(entry, submit_command=False))
                    return
                if entry is not None and entry.kind == "command" and self.text.strip() != entry.label.strip():
                    event.prevent_default()
                    event.stop()
                    popup.post_message(
                        CompletionPopup.Accepted(
                            entry,
                            submit_command=not entry.insert_text.endswith(" "),
                        )
                    )
                    return
            if event.key == "escape":
                event.prevent_default()
                event.stop()
                popup.hide()
                return

        if event.key in ("shift+enter", "ctrl+j"):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            self.sync_height()
            return

        if event.key == "enter":
            event.prevent_default()
            event.stop()
            text = self.text
            if text.strip():
                self.record_history(text)
                self.load_text("")
                self.sync_height()
                if popup is not None:
                    popup.hide()
                self.post_message(self.Submitted(text))
            return

        # Single-line prompt history navigation when completion popup is closed.
        if "\n" not in self.text and self._history:
            if event.key == "up":
                event.prevent_default()
                event.stop()
                if self._history_idx is None:
                    self._draft_before_history = self.text
                    self._history_idx = len(self._history) - 1
                elif self._history_idx > 0:
                    self._history_idx -= 1
                self.load_text(self._history[self._history_idx])
                self.move_cursor((0, len(self.text)))
                self.sync_height()
                return
            if event.key == "down" and self._history_idx is not None:
                event.prevent_default()
                event.stop()
                if self._history_idx < len(self._history) - 1:
                    self._history_idx += 1
                    restored = self._history[self._history_idx]
                else:
                    self._history_idx = None
                    restored = self._draft_before_history
                self.load_text(restored)
                self.move_cursor((0, len(self.text)))
                self.sync_height()
                return

        await super()._on_key(event)
