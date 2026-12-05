"""Headless Textual UI tests for WCliApp."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from wcli.backends.base import BaseBackend, StatusCallback, StreamEvent, TurnTimings
from wcli.backends.manager import BackendManager
from wcli.core.config import AppConfig
from wcli.core.registry import BackendKind, ModelProfile
from wcli.core.sessions import SessionStore
from wcli.ui.app import WCliApp
from wcli.ui.modals import HelpModal, ModelPickerModal, SystemPromptModal
from wcli.ui.widgets.composer import ChatInput, CompletionPopup
from wcli.ui.widgets.messages import AssistantMessageWidget, ThinkingWidget, UserMessageWidget


class FakeBackend(BaseBackend):
    """In-memory mock backend for fast deterministic UI tests."""

    def __init__(self, profile: ModelProfile) -> None:
        super().__init__(profile)
        self.pid = 42424
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(
        self,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> None:
        _ = system_prompt, temperature, top_p
        if on_status:
            on_status(f"Loading {self.profile.label}")
        self._running = True

    async def stop(self) -> None:
        self._running = False

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        user_text: str,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
    ) -> AsyncIterator[StreamEvent]:
        _ = messages, system_prompt, temperature, top_p
        yield StreamEvent(kind="thinking", text="Checking context carefully...")
        await asyncio.sleep(0.01)
        yield StreamEvent(kind="content", text=f"Received: `{user_text[:40]}`\n\n```python\nx = 1\n```")
        timings = TurnTimings(prompt_tps=25.0, decode_tps=52.3, elapsed_s=0.5)
        yield StreamEvent(kind="timings", timings=timings)
        yield StreamEvent(kind="done", timings=timings)

    async def cancel_turn(self) -> None:
        return

    async def reset_conversation(self) -> None:
        return


class FakeManager(BackendManager):
    """BackendManager wired to FakeBackend."""

    async def switch_profile(
        self,
        profile: ModelProfile,
        *,
        system_prompt: str = "",
        temperature: float = 1.0,
        top_p: float = 0.95,
        on_status: StatusCallback | None = None,
    ) -> BaseBackend:
        if self.active_backend is not None:
            await self.active_backend.stop()
        self.active_profile = profile
        backend = FakeBackend(profile)
        await backend.start(
            system_prompt=system_prompt,
            temperature=temperature,
            top_p=top_p,
            on_status=on_status,
        )
        self.active_backend = backend
        return backend


def _sample_profiles(tmp_path: Path) -> list[ModelProfile]:
    p_lco = tmp_path / "MiniCPM5-15B-A2_5B-Q4_K_M-LCO.gguf"
    p_lco.write_bytes(b"GGUF")
    p_mlx = tmp_path / "LiquidAI--LFM2.5-8B-A1B-MLX-6bit"
    p_mlx.mkdir()
    return [
        ModelProfile(
            id="omni:minicpm5:les:131072",
            name="MiniCPM5-15B-LCO",
            label="MiniCPM5-15B-LCO (LES · 128K)",
            kind=BackendKind.OMNI_CLI,
            model_path=p_lco,
            mode="les",
            ctx_size=131072,
            disk_bytes=8_600_000_000,
            description="省内存流式模式",
        ),
        ModelProfile(
            id="omni:minicpm5:fast:32768",
            name="MiniCPM5-15B-LCO",
            label="MiniCPM5-15B-LCO (Fast · 32K)",
            kind=BackendKind.OMNI_CLI,
            model_path=p_lco,
            mode="fast",
            ctx_size=32768,
            disk_bytes=8_600_000_000,
            description="全加载高速模式",
        ),
        ModelProfile(
            id="mlx:lfm25:32768",
            name="LFM2.5-8B-MLX",
            label="LFM2.5-8B-MLX (32K)",
            kind=BackendKind.MLX_VLM,
            model_path=p_mlx,
            mode="mlx",
            ctx_size=32768,
            disk_bytes=6_400_000_000,
            default_chinese_prompt=True,
            description="Apple Silicon 原生 MLX",
        ),
    ]


async def test_tui_autocomplete_modals_and_streaming(tmp_path: Path) -> None:
    (tmp_path / "demo.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    profiles = _sample_profiles(tmp_path)
    cfg = AppConfig(models_root=str(tmp_path))
    store = SessionStore(tmp_path / "sessions")

    app = WCliApp(
        cwd=tmp_path,
        config=cfg,
        profiles=profiles,
        initial_profile=profiles[0],
        manager=FakeManager(),
        session_store=store,
        autoload=True,
        config_path=tmp_path / "settings.json",
    )

    async with app.run_test(size=(110, 34)) as pilot:
        await pilot.pause(0.15)
        popup = app.query_one("#completion-popup", CompletionPopup)
        chat_input = app.query_one("#chat-input", ChatInput)

        # 1. Slash command autocomplete popup
        await pilot.press("/", "m", "o")
        await pilot.pause(0.05)
        assert popup.is_open
        await pilot.press("escape")
        await pilot.pause(0.05)
        assert not popup.is_open

        # 2. Send `/model` to open ModelPickerModal, then pick second option via Enter
        chat_input.load_text("")
        await pilot.press("enter")  # empty ignored
        chat_input.load_text("/model")
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert isinstance(app.screen, ModelPickerModal)
        await pilot.press("down", "enter")
        await pilot.pause(0.15)
        assert app.current_profile == profiles[1]

        # 3. Export visual SVG preview at this Antigravity-like state
        svg_path = Path(
            "/Users/wloeve/.gemini/antigravity/brain/fbcab1f5-d5ef-4bee-b13a-b2f1223a7713/scratch/wcli_preview.svg"
        )
        svg_path.parent.mkdir(parents=True, exist_ok=True)
        app.save_screenshot(str(svg_path))
        assert svg_path.exists()

        # 4. Open HelpModal with `?` on empty input and close with Escape
        await pilot.press("question_mark")
        await pilot.pause(0.05)
        assert isinstance(app.screen, HelpModal)
        await pilot.press("escape")
        await pilot.pause(0.05)

        # 5. Test `@demo` file mention completion + chat streaming + Ctrl+O toggle
        await pilot.press("@", "d", "e")
        await pilot.pause(0.05)
        assert popup.is_open
        await pilot.press("tab")
        await pilot.pause(0.05)
        assert "@demo.py " in chat_input.text

        await pilot.press("h", "i", "enter")
        await pilot.pause(0.25)

        users = list(app.query(UserMessageWidget))
        assistants = list(app.query(AssistantMessageWidget))
        assert len(users) >= 2
        assert len(assistants) == 1
        assert "x = 1" in assistants[0].content_text

        thinking = assistants[0].query_one(ThinkingWidget)
        assert thinking.expanded is False
        await pilot.press("ctrl+o")
        await pilot.pause(0.05)
        assert thinking.expanded is True

        # 6. Test `/system` modal and direct preset command
        chat_input.load_text("/system")
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert isinstance(app.screen, SystemPromptModal)
        await pilot.press("down", "enter")
        await pilot.pause(0.05)
        assert app.config.system_preset == "coder"

        chat_input.load_text("/system concise")
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.config.system_preset == "concise"
