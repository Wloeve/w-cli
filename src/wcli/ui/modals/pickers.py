"""Minimalist flat modal screens matching Antigravity CLI overlays."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static, Switch
from textual.widgets.option_list import Option

from wcli.core.config import SYSTEM_PROMPT_PRESETS, AppConfig
from wcli.core.registry import ModelProfile
from wcli.core.sessions import ChatSession


class ModelPickerModal(ModalScreen[ModelProfile | None]):
    """Overlay to choose an installed local model and runtime/context preset."""

    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(
        self,
        profiles: list[ModelProfile],
        current_profile: ModelProfile | None,
        *,
        title: str = "Select Model & Runtime Mode",
    ) -> None:
        super().__init__()
        self._profiles = profiles
        self._current = current_profile
        self._title = title

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static(self._title, classes="modal-title")
            yield Static(
                "↑/↓ 选择 · Enter 切换（自动释放旧模型防爆 Swap） · Esc 取消",
                classes="modal-subtitle",
            )
            yield OptionList(id="model-options", classes="modal-list")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="cancel-btn", classes="modal-btn")

    def on_mount(self) -> None:
        opt_list = self.query_one("#model-options", OptionList)
        if not self._profiles:
            opt_list.add_option(Option("未在 ~/Models 发现可用模型", disabled=True))
            return

        selected_idx = 0
        for idx, prof in enumerate(self._profiles):
            is_cur = self._current is not None and prof.id == self._current.id
            if is_cur:
                selected_idx = idx
            line = Text()
            line.append("● " if is_cur else "  ", style=Style(color="#34d399" if is_cur else "#52525b"))
            line.append(f"{prof.label:<34}", style=Style(color="#f3f4f6", bold=is_cur))
            line.append(f"{prof.size_gb:<8}", style=Style(color="#6e9bf2"))
            line.append(prof.description, style=Style(color="#71717a"))
            opt_list.add_option(Option(line, id=prof.id))

        opt_list.highlighted = selected_idx
        opt_list.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if 0 <= event.option_index < len(self._profiles):
            self.dismiss(self._profiles[event.option_index])

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-btn":
            self.dismiss(None)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class SessionPickerModal(ModalScreen[tuple[str, ChatSession] | None]):
    """Overlay to resume or delete previously saved conversations."""

    BINDINGS = [
        Binding("escape", "dismiss_none", "Close"),
        Binding("d", "delete_highlighted", "Delete"),
    ]

    def __init__(self, sessions: list[ChatSession], current_id: str) -> None:
        super().__init__()
        self._sessions = sessions
        self._current_id = current_id

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static("Resume Conversation", classes="modal-title")
            yield Static("↑/↓ 选择 · Enter 恢复 · d 删除 · Esc 关闭", classes="modal-subtitle")
            yield OptionList(id="session-options", classes="modal-list")
            with Horizontal(classes="modal-actions"):
                yield Button("Delete", id="delete-btn", variant="error", classes="modal-btn")
                yield Button("Cancel", id="cancel-btn", classes="modal-btn")

    def on_mount(self) -> None:
        self._populate()
        self.query_one("#session-options", OptionList).focus()

    def _populate(self) -> None:
        opt_list = self.query_one("#session-options", OptionList)
        opt_list.clear_options()
        if not self._sessions:
            opt_list.add_option(Option("暂无历史会话", disabled=True))
            return
        for sess in self._sessions:
            is_cur = sess.id == self._current_id
            line = Text()
            line.append("● " if is_cur else "  ", style=Style(color="#6e9bf2"))
            line.append(f"{sess.title:<36}", style=Style(color="#f3f4f6", bold=is_cur))
            line.append(f" {len(sess.messages):>2} msgs  ", style=Style(color="#71717a"))
            line.append(sess.updated_at[:16].replace("T", " "), style=Style(color="#52525b"))
            opt_list.add_option(Option(line, id=sess.id))
        opt_list.highlighted = 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if 0 <= event.option_index < len(self._sessions):
            self.dismiss(("resume", self._sessions[event.option_index]))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-btn":
            self.dismiss(None)
        elif event.button.id == "delete-btn":
            self.action_delete_highlighted()

    def action_delete_highlighted(self) -> None:
        if not self._sessions:
            return
        idx = self.query_one("#session-options", OptionList).highlighted
        if idx is not None and 0 <= idx < len(self._sessions):
            self.dismiss(("delete", self._sessions[idx]))

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class SettingsModal(ModalScreen[AppConfig | None]):
    """Interactive configuration modal backed by ~/.config/w-cli/settings.json."""

    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._config = config

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static("W-cli Settings", classes="modal-title")
            yield Static("修改配置后立即生效并保存到 ~/.config/w-cli/settings.json", classes="modal-subtitle")

            with Horizontal(classes="setting-row"):
                yield Static("自动展开思考过程 (Thought Block)", classes="setting-label")
                yield Switch(value=self._config.auto_expand_thinking, id="sw-thinking")

            with Horizontal(classes="setting-row"):
                yield Static("LFM2.5 默认附带中文 System Prompt", classes="setting-label")
                yield Switch(value=self._config.lfm_chinese_system_prompt, id="sw-lfm-zh")

            with Horizontal(classes="setting-row"):
                yield Static("Temperature (采样温度)", classes="setting-label")
                yield Input(value=f"{self._config.temperature:.2f}", id="inp-temp", classes="setting-input")

            with Horizontal(classes="setting-row"):
                yield Static("Top-P", classes="setting-label")
                yield Input(value=f"{self._config.top_p:.2f}", id="inp-top-p", classes="setting-input")

            with Horizontal(classes="modal-actions"):
                yield Button("Save", id="save-btn", variant="primary", classes="modal-btn")
                yield Button("Cancel", id="cancel-btn", classes="modal-btn")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-btn":
            self.dismiss(None)
            return
        if event.button.id == "save-btn":
            try:
                temp = max(0.0, min(2.0, float(self.query_one("#inp-temp", Input).value)))
            except ValueError:
                temp = self._config.temperature
            try:
                top_p = max(0.05, min(1.0, float(self.query_one("#inp-top-p", Input).value)))
            except ValueError:
                top_p = self._config.top_p

            updated = AppConfig(
                default_profile_id=self._config.default_profile_id,
                auto_expand_thinking=self.query_one("#sw-thinking", Switch).value,
                lfm_chinese_system_prompt=self.query_one("#sw-lfm-zh", Switch).value,
                system_preset=self._config.system_preset,
                custom_system_prompt=self._config.custom_system_prompt,
                temperature=temp,
                top_p=top_p,
                models_root=self._config.models_root,
            )
            self.dismiss(updated)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class HelpModal(ModalScreen[None]):
    """Shortcuts and slash-command reference overlay."""

    BINDINGS = [
        Binding("escape", "dismiss_help", "Close"),
        Binding("enter", "dismiss_help", "Close"),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static("W-cli — Shortcuts & Commands", classes="modal-title")
            help_text = Text()
            sections = [
                ("快捷键", [
                    ("Enter", "发送消息 / 执行高亮命令"),
                    ("Shift+Enter / Ctrl+J", "输入框内换行"),
                    ("Tab", "接受 `/` 命令或 `@` 文件补全"),
                    ("Shift+Tab", "快捷切换当前模型运行模式 (LES ↔ Fast)"),
                    ("Ctrl+O", "全局折叠 / 展开思考过程"),
                    ("Esc / Ctrl+C", "中断当前生成（空闲连按两次 Ctrl+C 退出）"),
                    ("Ctrl+D", "优雅退出并释放模型内存"),
                ]),
                ("斜杠命令", [
                    ("/model", "选择模型、LES/Fast 模式与上下文窗口"),
                    ("/mode", "快速切换当前模型的模式或上下文"),
                    ("/clear  /new", "清空当前会话并重置模型 KV 上下文"),
                    ("/resume /switch", "恢复或删除历史会话"),
                    ("/rewind", "撤回上一轮对话"),
                    ("/compact", "压缩当前长对话历史为摘要"),
                    ("/read <file>", "挂载文件上下文（或直接输入 @文件名）"),
                    ("/system [preset|text]", "切换对话系统提示词预设或自定义内容"),
                    ("/copy [code]", "复制最后回复或最后一段代码到剪贴板"),
                    ("/export [path]", "导出当前对话为 Markdown"),
                    ("/status", "查看托管模型进程 PID、端口与内存/Swap 详情"),
                    ("/config", "打开设置面板"),
                ]),
            ]
            for heading, rows in sections:
                help_text.append(f"{heading}\n", style=Style(color="#93c5fd", bold=True))
                for key, desc in rows:
                    help_text.append(f"  {key:<22}", style=Style(color="#e5e7eb", bold=True))
                    help_text.append(f"{desc}\n", style=Style(color="#9ca3af"))
                help_text.append("\n")

            yield Static(help_text)
            with Horizontal(classes="modal-actions"):
                yield Button("Close (Esc)", id="close-btn", classes="modal-btn")

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_dismiss_help(self) -> None:
        self.dismiss(None)


class SystemPromptModal(ModalScreen[tuple[str, str] | None]):
    """Overlay to inspect active system prompt and choose a common preset."""

    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(self, current_preset: str, current_prompt: str) -> None:
        super().__init__()
        self._current_preset = current_preset
        self._current_prompt = current_prompt.strip()
        self._choices: list[tuple[str, str, str]] = [
            (key, title, prompt) for key, (title, prompt) in SYSTEM_PROMPT_PRESETS.items()
        ]
        self._choices.append(("off", "关闭系统提示词（裸模型）", ""))

    def compose(self) -> ComposeResult:
        preview = self._current_prompt.splitlines()[0][:58] if self._current_prompt else "(未设置 / 裸模型)"
        if len(self._current_prompt) > 58:
            preview += "..."
        with Vertical(classes="modal-card"):
            yield Static("System Prompt Presets", classes="modal-title")
            yield Static(f"当前 [{self._current_preset}]: {preview}", classes="modal-subtitle", markup=False)
            yield OptionList(id="system-options", classes="modal-list")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="cancel-btn", classes="modal-btn")

    def on_mount(self) -> None:
        opt_list = self.query_one("#system-options", OptionList)
        selected_idx = 0
        for idx, (key, title, prompt) in enumerate(self._choices):
            is_cur = key == self._current_preset
            if is_cur:
                selected_idx = idx
            summary = prompt.splitlines()[0][:36] if prompt else "清空全局系统提示词"
            line = Text()
            line.append("● " if is_cur else "  ", style=Style(color="#34d399" if is_cur else "#52525b"))
            line.append(f"{key:<12}", style=Style(color="#6e9bf2", bold=True))
            line.append(f"{title:<16}", style=Style(color="#f3f4f6", bold=is_cur))
            line.append(summary, style=Style(color="#71717a"))
            opt_list.add_option(Option(line, id=key))

        opt_list.highlighted = selected_idx
        opt_list.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if 0 <= event.option_index < len(self._choices):
            key, _title, prompt = self._choices[event.option_index]
            self.dismiss((key, prompt))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-btn":
            self.dismiss(None)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)
