"""Main Antigravity-styled Textual application (`WCliApp`)."""

from __future__ import annotations

import asyncio
import contextlib
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static, TextArea

from wcli.backends.base import BackendState
from wcli.backends.manager import BackendManager
from wcli.core.config import (
    DEFAULT_LFM_CHINESE_PROMPT,
    SYSTEM_PROMPT_PRESETS,
    AppConfig,
    load_config,
    save_config,
)
from wcli.core.files import (
    AttachedFile,
    extract_at_mentions,
    format_prompt_with_files,
    fuzzy_filter_files,
    list_workspace_files,
    read_context_file,
)
from wcli.core.memory import sample_memory_stats
from wcli.core.registry import (
    ModelProfile,
    discover_models,
    get_variant_profiles,
    pick_profile,
)
from wcli.core.sessions import (
    ChatSession,
    SessionMessage,
    SessionStore,
    export_session_markdown,
)
from wcli.ui.modals import (
    HelpModal,
    ModelPickerModal,
    SessionPickerModal,
    SettingsModal,
    SystemPromptModal,
)
from wcli.ui.widgets.composer import (
    AttachmentsStrip,
    ChatInput,
    CompletionEntry,
    CompletionPopup,
)
from wcli.ui.widgets.logo import WelcomeHeader
from wcli.ui.widgets.messages import (
    AssistantMessageWidget,
    SystemNoteWidget,
    UserMessageWidget,
)
from wcli.ui.widgets.status_bar import FooterBar


@dataclass(frozen=True, slots=True)
class SlashCommandSpec:
    """Metadata for a slash command shown in `/` autocomplete."""

    name: str
    aliases: tuple[str, ...]
    takes_arg: bool
    description: str


SLASH_COMMANDS: tuple[SlashCommandSpec, ...] = (
    SlashCommandSpec("/model", (), False, "切换本地模型与运行模式 (LES / Fast)"),
    SlashCommandSpec("/mode", (), False, "切换当前模型的运行模式与上下文大小"),
    SlashCommandSpec("/clear", ("/new",), False, "清空当前对话并重置模型上下文"),
    SlashCommandSpec("/resume", ("/switch",), False, "恢复或删除历史会话"),
    SlashCommandSpec("/rewind", (), False, "回退到上一轮对话"),
    SlashCommandSpec("/compact", (), False, "总结并压缩当前对话上下文"),
    SlashCommandSpec("/read", (), True, "挂载指定文件到本轮上下文"),
    SlashCommandSpec("/system", (), True, "切换系统提示词预设 (/system coder) 或自定义"),
    SlashCommandSpec("/copy", (), True, "复制最后回复 (/copy code 仅复制代码块)"),
    SlashCommandSpec("/export", (), True, "导出当前会话为 Markdown 文件"),
    SlashCommandSpec("/status", (), False, "查看托管引擎 PID、端口与内存/Swap"),
    SlashCommandSpec("/config", ("/settings",), False, "打开参数与交互设置"),
    SlashCommandSpec("/help", ("/keybindings",), False, "显示快捷键与斜杠命令说明"),
    SlashCommandSpec("/exit", ("/quit",), False, "释放本地模型并退出"),
)

_AT_TOKEN_RE = re.compile(r"(?:^|\s)@([^\s@]*)$")


class WCliApp(App[None]):
    """Antigravity CLI-inspired terminal frontend for local LLMs."""

    CSS_PATH = "styles.tcss"
    TITLE = "W-cli"

    BINDINGS = [
        Binding("ctrl+o", "toggle_thinking", "Toggle Thinking", priority=True),
        Binding("shift+tab", "cycle_mode", "Cycle Mode", priority=True),
        Binding("ctrl+c", "handle_ctrl_c", "Interrupt / Exit", priority=True),
        Binding("ctrl+d", "quit_cleanly", "Exit", priority=True),
        Binding("escape", "handle_escape", "Close / Interrupt"),
    ]

    def __init__(
        self,
        *,
        cwd: Path | None = None,
        config: AppConfig | None = None,
        profiles: list[ModelProfile] | None = None,
        initial_profile: ModelProfile | None = None,
        manager: BackendManager | None = None,
        session_store: SessionStore | None = None,
        autoload: bool = True,
        resume_latest: bool = False,
        config_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.cwd = (cwd or Path.cwd()).resolve()
        self.config_path = config_path
        self.config = config or load_config(config_path)
        self.profiles = profiles if profiles is not None else discover_models(self.config.models_root)
        self.current_profile = initial_profile or pick_profile(self.profiles, self.config)
        self.manager = manager or BackendManager()
        self.session_store = session_store or SessionStore()
        self.autoload = autoload
        self.resume_latest = resume_latest

        self.session = ChatSession.new(
            profile_id=self.current_profile.id if self.current_profile else "",
            cwd=str(self.cwd),
        )
        self._thinking_expanded = self.config.auto_expand_thinking
        self._queued_files: list[AttachedFile] = []
        self._workspace_files: list[str] = []
        self._generation_task: asyncio.Task[None] | None = None
        self._load_task: asyncio.Task[None] | None = None
        self._last_ctrl_c: float = 0.0
        self._suppress_completion: bool = False

    def compose(self) -> ComposeResult:
        model_label = self.current_profile.label if self.current_profile else "No model found"
        with VerticalScroll(id="stream"):
            yield WelcomeHeader(model_label=model_label, cwd=self.cwd, id="welcome")

        yield CompletionPopup(id="completion-popup")
        yield AttachmentsStrip(id="attachments-strip")
        with Horizontal(id="composer-box"):
            yield Static("> ", id="composer-glyph")
            yield ChatInput(id="chat-input")
        yield FooterBar(model_label=model_label, id="footer-bar")

    async def on_mount(self) -> None:
        chat_input = self.query_one("#chat-input", ChatInput)
        popup = self.query_one("#completion-popup", CompletionPopup)
        chat_input.popup_provider = popup
        chat_input.focus()

        # Index workspace files without blocking initial render.
        self._workspace_files = await asyncio.to_thread(list_workspace_files, self.cwd)

        # Resume most recent session if requested.
        if self.resume_latest:
            recent = self.session_store.list_sessions(limit=1)
            if recent:
                await self._load_session_into_ui(recent[0])

        # Start live macOS memory telemetry.
        await self._refresh_memory()
        self.set_interval(3.0, self._schedule_memory_refresh)

        if not self.profiles:
            await self._add_note(
                f"未在 {self.config.models_root} 发现本地模型（可用 WCLI_MODELS_DIR 或 --models-dir 指定目录，或 --base-url 连接 Ollama/OpenAI 服务）。",
                tone="warn",
            )
            self._set_footer_state(BackendState.IDLE, "No models")
            return

        if self.autoload and self.current_profile is not None:
            self._start_model_load(self.current_profile)
        elif self.current_profile is not None:
            self._set_footer_state(BackendState.IDLE, "Model not loaded (/model to start)")

    def _schedule_memory_refresh(self) -> None:
        asyncio.create_task(self._refresh_memory())

    async def _refresh_memory(self) -> None:
        stats = await sample_memory_stats()
        self.query_one("#footer-bar", FooterBar).set_memory(stats)

    def _effective_system_prompt(self, profile: ModelProfile | None = None) -> str:
        target = profile or self.current_profile
        custom = self.config.custom_system_prompt.strip()
        if custom:
            return custom
        if target and target.default_chinese_prompt and self.config.lfm_chinese_system_prompt:
            return DEFAULT_LFM_CHINESE_PROMPT
        return ""

    def _set_footer_state(self, state: BackendState, note: str = "") -> None:
        footer = self.query_one("#footer-bar", FooterBar)
        footer.set_state(state, note)
        box = self.query_one("#composer-box", Horizontal)
        if state == BackendState.GENERATING:
            box.add_class("generating")
        else:
            box.remove_class("generating")

    def _start_model_load(self, profile: ModelProfile, *, announce: bool = False) -> None:
        if self._load_task is not None and not self._load_task.done():
            self._load_task.cancel()
        self.current_profile = profile
        self.session.profile_id = profile.id
        self.query_one("#welcome", WelcomeHeader).set_model_label(profile.label)
        self.query_one("#footer-bar", FooterBar).set_model_label(profile.label)
        self._load_task = asyncio.create_task(self._load_profile_task(profile, announce=announce))

    async def _load_profile_task(self, profile: ModelProfile, *, announce: bool) -> None:
        self._set_footer_state(BackendState.LOADING, f"Loading {profile.label}…")
        try:
            await self.manager.switch_profile(
                profile,
                system_prompt=self._effective_system_prompt(profile),
                temperature=self.config.temperature,
                top_p=self.config.top_p,
                on_status=lambda msg: self._set_footer_state(BackendState.LOADING, msg),
            )
            self.config.default_profile_id = profile.id
            save_config(self.config, self.config_path)
            self._set_footer_state(BackendState.READY)
            if announce:
                await self._add_note(f"Model set to {profile.label}", tone="ok")
        except asyncio.CancelledError:
            return
        except Exception as exc:
            self._set_footer_state(BackendState.ERROR, "Load failed")
            await self._add_note(f"模型加载失败: {exc}", tone="error")

    async def _scroll_stream_end(self) -> None:
        stream = self.query_one("#stream", VerticalScroll)
        stream.scroll_end(animate=False)

    async def _add_user_entry(self, text: str, files: list[str] | None = None) -> None:
        stream = self.query_one("#stream", VerticalScroll)
        await stream.mount(UserMessageWidget(text, attached_files=files))
        await self._scroll_stream_end()

    async def _add_note(self, text: str, *, tone: str = "normal", persist: bool = False) -> None:
        stream = self.query_one("#stream", VerticalScroll)
        await stream.mount(SystemNoteWidget(text, tone=tone))
        if persist:
            self.session.append_message(SessionMessage(role="system_note", content=text))
            self.session_store.save(self.session)
        await self._scroll_stream_end()

    async def _clear_stream_widgets(self) -> None:
        stream = self.query_one("#stream", VerticalScroll)
        for child in list(stream.children):
            if child.id != "welcome":
                await child.remove()

    # ── TextArea change -> `/` and `@` autocomplete ──────────────────────────

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id != "chat-input":
            return
        if self._suppress_completion:
            self._suppress_completion = False
            return
        popup = self.query_one("#completion-popup", CompletionPopup)
        text = event.text_area.text

        if text.startswith("/") and "\n" not in text and " " not in text:
            q = text.lower()
            entries = [
                CompletionEntry(
                    insert_text=cmd.name + (" " if cmd.takes_arg else ""),
                    label=cmd.name,
                    detail=cmd.description,
                    kind="command",
                )
                for cmd in SLASH_COMMANDS
                if cmd.name.startswith(q) or any(a.startswith(q) for a in cmd.aliases)
            ]
            popup.show_entries(entries[:10])
            return

        # Match `@query` immediately before the cursor on the current line.
        row, col = event.text_area.cursor_location
        lines = text.split("\n")
        line_prefix = lines[row][:col] if row < len(lines) else ""
        m_at = _AT_TOKEN_RE.search(line_prefix)
        if m_at:
            query = m_at.group(1)
            if not self._workspace_files:
                self._workspace_files = list_workspace_files(self.cwd)
            matches = fuzzy_filter_files(self._workspace_files, query, limit=8)
            entries = [
                CompletionEntry(insert_text=path, label=path, detail="file", kind="file")
                for path in matches
            ]
            popup.show_entries(entries)
            return

        popup.hide()

    async def on_completion_popup_accepted(self, event: CompletionPopup.Accepted) -> None:
        chat_input = self.query_one("#chat-input", ChatInput)
        popup = self.query_one("#completion-popup", CompletionPopup)
        entry = event.entry
        popup.hide()

        self._suppress_completion = True
        if entry.kind == "command":
            if event.submit_command and not entry.insert_text.endswith(" "):
                chat_input.load_text("")
                chat_input.sync_height()
                chat_input.focus()
                await self._handle_slash_command(entry.label)
                return
            chat_input.load_text(entry.insert_text)
            chat_input.move_cursor((0, len(entry.insert_text)))
            chat_input.sync_height()
        else:
            row, col = chat_input.cursor_location
            lines = chat_input.text.split("\n")
            cur_line = lines[row] if row < len(lines) else ""
            prefix = cur_line[:col]
            suffix = cur_line[col:]
            m_at = _AT_TOKEN_RE.search(prefix)
            if m_at:
                at_start = prefix.rfind("@")
                replaced_prefix = prefix[:at_start] + f"@{entry.insert_text} "
                lines[row] = replaced_prefix + suffix
                chat_input.load_text("\n".join(lines))
                chat_input.move_cursor((row, len(replaced_prefix)))
                chat_input.sync_height()
        chat_input.focus()

    def on_chat_input_open_help_requested(self, _event: ChatInput.OpenHelpRequested) -> None:
        self.push_screen(HelpModal(), callback=lambda _: self._focus_input())

    # ── Prompt / Slash-command submission ────────────────────────────────────

    async def on_chat_input_submitted(self, event: ChatInput.Submitted) -> None:
        raw = event.text.strip()
        if not raw:
            return
        if raw.startswith("/"):
            await self._handle_slash_command(raw)
            return
        await self._send_user_prompt(raw)

    async def _send_user_prompt(self, raw_prompt: str) -> None:
        if self._generation_task is not None and not self._generation_task.done():
            await self._add_note("上一轮仍在生成中，按 Esc 或 Ctrl+C 中断后再发送。", tone="warn")
            return

        if self._load_task is not None and not self._load_task.done():
            await self._add_note("模型正在加载中，请等待就绪后再发送。", tone="warn")
            return

        if self.current_profile is None:
            await self._add_note(
                f"没有可用模型。请检查 {self.config.models_root} 或使用 --base-url 连接 OpenAI/Ollama 服务。",
                tone="error",
            )
            return

        # Resolve `@path` mentions + manually `/read`-queued files.
        files_to_attach: list[AttachedFile] = list(self._queued_files)
        seen_paths = {item.display_path for item in files_to_attach}
        for mention in extract_at_mentions(raw_prompt):
            try:
                loaded = read_context_file(mention, self.cwd)
                if loaded.display_path not in seen_paths:
                    files_to_attach.append(loaded)
                    seen_paths.add(loaded.display_path)
            except (FileNotFoundError, ValueError) as exc:
                await self._add_note(str(exc), tone="warn")

        self._queued_files.clear()
        self.query_one("#attachments-strip", AttachmentsStrip).set_files([])

        display_files = [item.display_path for item in files_to_attach]
        await self._add_user_entry(raw_prompt, files=display_files)

        full_prompt = format_prompt_with_files(raw_prompt, files_to_attach)
        self.session.append_message(
            SessionMessage(role="user", content=full_prompt, attached_files=display_files)
        )
        self.session_store.save(self.session)

        self._generation_task = asyncio.create_task(self._run_generation(full_prompt))

    async def _run_generation(self, prompt_for_omni: str) -> None:
        assert self.current_profile is not None
        stream = self.query_one("#stream", VerticalScroll)
        assistant_widget = AssistantMessageWidget(expand_thinking=self._thinking_expanded)
        await stream.mount(assistant_widget)
        await self._scroll_stream_end()

        self._set_footer_state(BackendState.GENERATING)
        stats_summary = ""

        try:
            sys_prompt = self._effective_system_prompt(self.current_profile)
            backend = await self.manager.switch_profile(
                self.current_profile,
                system_prompt=sys_prompt,
                temperature=self.config.temperature,
                top_p=self.config.top_p,
                on_status=lambda msg: self._set_footer_state(BackendState.LOADING, msg),
            )
            self._set_footer_state(BackendState.GENERATING)

            openai_msgs = self.session.to_openai_messages(system_prompt=sys_prompt)
            async for evt in backend.stream_chat(
                openai_msgs,
                prompt_for_omni,
                system_prompt=sys_prompt,
                temperature=self.config.temperature,
                top_p=self.config.top_p,
            ):
                if evt.kind == "thinking":
                    await assistant_widget.append_thinking(evt.text)
                    await self._scroll_stream_end()
                elif evt.kind == "content":
                    await assistant_widget.append_content(evt.text)
                    await self._scroll_stream_end()
                elif evt.kind == "timings" and evt.timings is not None:
                    stats_summary = evt.timings.format_summary()
                    self.query_one("#footer-bar", FooterBar).set_speed(stats_summary)
                elif evt.kind == "error":
                    await self._add_note(evt.text, tone="error")
                elif evt.kind == "done" and evt.timings is not None and not stats_summary:
                    stats_summary = evt.timings.format_summary()
        except asyncio.CancelledError:
            if self.manager.active_backend is not None:
                await self.manager.active_backend.cancel_turn()
            stats_summary = (stats_summary + " · Interrupted").strip(" ·")
        except Exception as exc:
            await self._add_note(f"推理出错: {exc}", tone="error")
            self._set_footer_state(BackendState.ERROR, "Inference error")
        finally:
            await assistant_widget.finalize(stats_summary)
            await self._scroll_stream_end()
            if assistant_widget.content_text.strip() or assistant_widget.thinking_text.strip():
                self.session.append_message(
                    SessionMessage(
                        role="assistant",
                        content=assistant_widget.content_text.strip(),
                        thinking=assistant_widget.thinking_text.strip(),
                        stats=stats_summary,
                    )
                )
                self.session_store.save(self.session)
            if self.manager.active_backend and self.manager.active_backend.is_running:
                self._set_footer_state(BackendState.READY)
            else:
                self._set_footer_state(BackendState.IDLE)

    # ── Slash Commands ───────────────────────────────────────────────────────

    async def _handle_slash_command(self, raw: str) -> None:
        parts = raw.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        await self._add_user_entry(raw)

        if cmd in ("/exit", "/quit"):
            await self.action_quit_cleanly()
            return

        if cmd == "/model":
            if arg:
                matched = pick_profile(self.profiles, self.config, model_query=arg)
                if matched is not None:
                    self._start_model_load(matched, announce=True)
                else:
                    await self._add_note(f"未找到匹配 '{arg}' 的模型。", tone="warn")
                return
            self.push_screen(
                ModelPickerModal(self.profiles, self.current_profile),
                callback=self._on_model_picked,
            )
            return

        if cmd == "/mode":
            if self.current_profile is None:
                await self._add_note("当前未选择模型。", tone="warn")
                return
            variants = get_variant_profiles(self.profiles, self.current_profile)
            if arg:
                matched = pick_profile(variants, self.config, mode_query=arg)
                if matched is None and arg.lower().endswith("k") and arg[:-1].isdigit():
                    matched = pick_profile(variants, self.config, ctx_override=int(arg[:-1]) * 1024)
                if matched is not None:
                    self._start_model_load(matched, announce=True)
                    return
            self.push_screen(
                ModelPickerModal(variants, self.current_profile, title="Switch Runtime Mode / Context"),
                callback=self._on_model_picked,
            )
            return

        if cmd in ("/clear", "/new"):
            if self._generation_task is not None and not self._generation_task.done():
                self._generation_task.cancel()
            self.session = ChatSession.new(
                profile_id=self.current_profile.id if self.current_profile else "",
                cwd=str(self.cwd),
            )
            await self._clear_stream_widgets()
            if self.manager.active_backend is not None and self.manager.active_backend.is_running:
                await self.manager.active_backend.reset_conversation()
            await self._add_note("Started a fresh conversation and cleared context.")
            return

        if cmd in ("/resume", "/switch"):
            sessions = self.session_store.list_sessions()
            self.push_screen(
                SessionPickerModal(sessions, self.session.id),
                callback=self._on_session_action,
            )
            return

        if cmd == "/rewind":
            removed = self.session.rewind_last_turn()
            if removed == 0:
                await self._add_note("当前没有可撤回的对话轮次。", tone="warn")
                return
            self.session_store.save(self.session)
            await self._load_session_into_ui(self.session)
            # Re-sync stateful omni CLI backend with remaining messages when rewinding.
            if self.manager.active_backend and self.current_profile:
                await self.manager.active_backend.reset_conversation()
            await self._add_note(f"已撤回上一轮对话（共移除 {removed} 条记录）。")
            return

        if cmd == "/compact":
            if not self.session.messages:
                await self._add_note("当前对话为空，无需压缩。", tone="warn")
                return
            await self._compact_conversation()
            return

        if cmd == "/read":
            if not arg:
                await self._add_note("用法: /read <文件路径>", tone="warn")
                return
            try:
                loaded = read_context_file(arg, self.cwd)
                if all(f.display_path != loaded.display_path for f in self._queued_files):
                    self._queued_files.append(loaded)
                self.query_one("#attachments-strip", AttachmentsStrip).set_files(
                    [f.display_path for f in self._queued_files]
                )
                await self._add_note(f"已挂载 {loaded.display_path}，下一条消息将一并发送。", tone="ok")
            except (FileNotFoundError, ValueError) as exc:
                await self._add_note(str(exc), tone="error")
            return

        if cmd == "/system":
            if not arg:
                self.push_screen(
                    SystemPromptModal(
                        self.config.system_preset,
                        self._effective_system_prompt(),
                    ),
                    callback=self._on_system_picked,
                )
                return
            lowered = arg.lower()
            if lowered in ("clear", "reset", "off", "none"):
                self.config.system_preset = "off"
                self.config.custom_system_prompt = ""
                save_config(self.config, self.config_path)
                await self._add_note("已清空系统提示词（将使用裸模型或默认中文策略）。", tone="ok")
                return
            if lowered in SYSTEM_PROMPT_PRESETS:
                title, prompt = SYSTEM_PROMPT_PRESETS[lowered]
                self.config.system_preset = lowered
                self.config.custom_system_prompt = prompt
                save_config(self.config, self.config_path)
                await self._add_note(f"System prompt set to [{lowered}] {title}", tone="ok")
                return
            self.config.system_preset = "custom"
            self.config.custom_system_prompt = arg
            save_config(self.config, self.config_path)
            await self._add_note("已更新自定义 System Prompt。", tone="ok")
            return

        if cmd == "/copy":
            await self._copy_last_reply(code_only=(arg.lower() == "code"))
            return

        if cmd == "/export":
            target = (
                Path(arg).expanduser()
                if arg
                else Path.home() / "Desktop" / f"wcli-{self.session.id}.md"
            )
            saved = export_session_markdown(self.session, target)
            await self._add_note(f"已导出对话到 {saved}", tone="ok")
            return

        if cmd == "/status":
            await self._show_status_note()
            return

        if cmd in ("/config", "/settings"):
            self.push_screen(SettingsModal(self.config), callback=self._on_settings_saved)
            return

        if cmd in ("/help", "/keybindings"):
            self.push_screen(HelpModal(), callback=lambda _: self._focus_input())
            return

        await self._add_note(f"未知命令: {cmd}（输入 /help 查看所有命令）", tone="warn")

    def _focus_input(self) -> None:
        with contextlib.suppress(Exception):
            self.query_one("#chat-input", ChatInput).focus()

    def _on_model_picked(self, profile: ModelProfile | None) -> None:
        self._focus_input()
        if profile is None:
            return
        self._start_model_load(profile, announce=True)

    def _on_system_picked(self, choice: tuple[str, str] | None) -> None:
        self._focus_input()
        if choice is None:
            return
        key, prompt = choice
        self.config.system_preset = key
        self.config.custom_system_prompt = prompt
        save_config(self.config, self.config_path)
        if key == "off":
            asyncio.create_task(self._add_note("System prompt turned off.", tone="ok"))
        else:
            title = SYSTEM_PROMPT_PRESETS.get(key, (key, ""))[0]
            asyncio.create_task(self._add_note(f"System prompt set to [{key}] {title}", tone="ok"))

    def _on_session_action(self, result: tuple[str, ChatSession] | None) -> None:
        self._focus_input()
        if result is None:
            return
        action, session = result
        if action == "delete":
            self.session_store.delete(session.id)
            asyncio.create_task(self._add_note(f"已删除会话: {session.title}"))
        elif action == "resume":
            asyncio.create_task(self._load_session_into_ui(session, announce=True))

    async def _load_session_into_ui(self, session: ChatSession, *, announce: bool = False) -> None:
        self.session = session
        await self._clear_stream_widgets()
        stream = self.query_one("#stream", VerticalScroll)
        for msg in session.messages:
            if msg.role == "user":
                await stream.mount(UserMessageWidget(msg.content, attached_files=msg.attached_files))
            elif msg.role == "assistant":
                await stream.mount(
                    AssistantMessageWidget(
                        expand_thinking=self._thinking_expanded,
                        initial_thinking=msg.thinking,
                        initial_content=msg.content,
                        initial_stats=msg.stats,
                    )
                )
            elif msg.role == "system_note":
                await stream.mount(SystemNoteWidget(msg.content))
        if announce:
            await self._add_note(f"Resumed session: {session.title}", tone="ok")
        await self._scroll_stream_end()

    def _on_settings_saved(self, updated: AppConfig | None) -> None:
        self._focus_input()
        if updated is None:
            return
        self.config = updated
        save_config(updated, self.config_path)
        self._thinking_expanded = updated.auto_expand_thinking
        asyncio.create_task(
            self._add_note(
                f"设置已保存 (temp={updated.temperature:.2f}, top_p={updated.top_p:.2f})",
                tone="ok",
            )
        )

    async def _compact_conversation(self) -> None:
        if self.current_profile is None or not self.manager.active_backend:
            await self._add_note("请等待模型就绪后再执行 /compact。", tone="warn")
            return
        self._set_footer_state(BackendState.GENERATING, "Compacting…")
        compact_prompt = (
            "请用精炼的要点总结以上全部对话的关键事实、代码路径、结论和待办事项，保留重要细节，使用简体中文输出。"
        )
        summary_parts: list[str] = []
        try:
            sys_prompt = self._effective_system_prompt(self.current_profile)
            msgs = self.session.to_openai_messages(system_prompt=sys_prompt)
            msgs.append({"role": "user", "content": compact_prompt})
            async for evt in self.manager.active_backend.stream_chat(
                msgs,
                compact_prompt,
                system_prompt=sys_prompt,
                temperature=0.3,
                top_p=0.9,
            ):
                if evt.kind == "content":
                    summary_parts.append(evt.text)
            summary = "".join(summary_parts).strip()
            if not summary:
                await self._add_note("未能生成有效的上下文摘要。", tone="warn")
                return
            await self.manager.active_backend.reset_conversation()
            self.session.messages = [
                SessionMessage(role="user", content="[以下为已压缩的历史对话摘要]"),
                SessionMessage(role="assistant", content=summary, timestamp=datetime.now().strftime("%H:%M")),
            ]
            self.session_store.save(self.session)
            await self._load_session_into_ui(self.session)
            await self._add_note("已压缩历史对话并重置底层 KV 上下文。", tone="ok")
        finally:
            self._set_footer_state(BackendState.READY)

    async def _copy_last_reply(self, *, code_only: bool) -> None:
        stream = self.query_one("#stream", VerticalScroll)
        assistants = list(stream.query(AssistantMessageWidget))
        if not assistants:
            await self._add_note("暂无可复制的助手回复。", tone="warn")
            return
        last = assistants[-1]
        payload = last.last_code_block() if code_only else last.content_text.strip()
        if not payload:
            await self._add_note("最后一条回复中没有可复制的代码块。", tone="warn")
            return
        clip_cmd = self._clipboard_command()
        if clip_cmd is None:
            await self._add_note("未检测到系统剪贴板工具（pbcopy / wl-copy / xclip / clip）。", tone="error")
            return
        try:
            subprocess.run(clip_cmd, input=payload.encode("utf-8"), check=True)
            label = "最后一个代码块" if code_only else "最后一条回复"
            await self._add_note(f"已复制{label}到系统剪贴板。", tone="ok")
        except Exception as exc:
            await self._add_note(f"剪贴板复制失败: {exc}", tone="error")

    @staticmethod
    def _clipboard_command() -> list[str] | None:
        if sys.platform == "darwin" and shutil.which("pbcopy"):
            return ["pbcopy"]
        if sys.platform.startswith("win"):
            return ["clip"]
        if shutil.which("wl-copy"):
            return ["wl-copy"]
        if shutil.which("xclip"):
            return ["xclip", "-selection", "clipboard"]
        if shutil.which("xsel"):
            return ["xsel", "--clipboard", "--input"]
        return None

    async def _show_status_note(self) -> None:
        mem = await sample_memory_stats()
        if self.manager.active_backend is not None:
            info = self.manager.active_backend.debug_info()
            detail = (
                f"Engine={info['engine']} · Mode={info['mode']} · Ctx={info['ctx']} · "
                f"PID={info['pid']} · Port={info['port']} · RAM={mem.free_pct}% free · Swap={mem.swap_used_mb}M"
            )
        else:
            detail = f"未加载模型 · RAM={mem.free_pct}% free · Swap={mem.swap_used_mb}M"
        await self._add_note(detail)

    # ── Global Keybinding Actions ────────────────────────────────────────────

    def action_toggle_thinking(self) -> None:
        self._thinking_expanded = not self._thinking_expanded
        for widget in self.query("#stream ThinkingWidget"):
            widget.set_expanded(self._thinking_expanded)

    def action_cycle_mode(self) -> None:
        if self.current_profile is None:
            return
        variants = get_variant_profiles(self.profiles, self.current_profile)
        if len(variants) <= 1:
            asyncio.create_task(self._add_note("当前模型只有一种运行模式。", tone="normal"))
            return
        idx = next((i for i, p in enumerate(variants) if p.id == self.current_profile.id), 0)
        next_profile = variants[(idx + 1) % len(variants)]
        self._start_model_load(next_profile, announce=True)

    async def action_handle_escape(self) -> None:
        if len(self.screen_stack) > 1:
            self.pop_screen()
            self._focus_input()
            return
        popup = self.query_one("#completion-popup", CompletionPopup)
        if popup.is_open:
            popup.hide()
            return
        if self._generation_task is not None and not self._generation_task.done():
            self._generation_task.cancel()
            if self.manager.active_backend is not None:
                await self.manager.active_backend.cancel_turn()
            self._set_footer_state(BackendState.READY, "Interrupted")

    async def action_handle_ctrl_c(self) -> None:
        if self._generation_task is not None and not self._generation_task.done():
            self._generation_task.cancel()
            if self.manager.active_backend is not None:
                await self.manager.active_backend.cancel_turn()
            return
        now = time.monotonic()
        if now - self._last_ctrl_c <= 2.0:
            await self.action_quit_cleanly()
            return
        self._last_ctrl_c = now
        self._set_footer_state(
            BackendState.READY if self.manager.active_backend else BackendState.IDLE,
            "再按一次 Ctrl+C 退出",
        )

    async def action_quit_cleanly(self) -> None:
        if self._generation_task is not None and not self._generation_task.done():
            self._generation_task.cancel()
        if self._load_task is not None and not self._load_task.done():
            self._load_task.cancel()
        self._set_footer_state(BackendState.LOADING, "正在释放本地模型…")
        await self.manager.shutdown()
        self.exit()
