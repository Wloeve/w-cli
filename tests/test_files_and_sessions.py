"""Tests for @file workspace context handling and session persistence."""

from pathlib import Path

from wcli.core.config import SYSTEM_PROMPT_PRESETS, AppConfig, load_config, save_config
from wcli.core.files import (
    extract_at_mentions,
    format_prompt_with_files,
    fuzzy_filter_files,
    list_workspace_files,
    read_context_file,
)
from wcli.core.sessions import (
    ChatSession,
    SessionMessage,
    SessionStore,
    export_session_markdown,
)


def test_workspace_files_and_mentions(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("ignored", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("ignored", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n")

    files = list_workspace_files(tmp_path)
    assert files == ["src/main.py"]
    assert fuzzy_filter_files(files, "main") == ["src/main.py"]

    mentions = extract_at_mentions("请检查 @src/main.py 里的语法，顺便对比 @src/main.py。")
    assert mentions == ["src/main.py"]

    loaded = read_context_file("src/main.py", tmp_path)
    prompt = format_prompt_with_files("解释这段代码", [loaded])
    assert "### File: src/main.py" in prompt
    assert "```python\nprint('hi')\n```" in prompt
    assert prompt.endswith("解释这段代码")


def test_session_store_rewind_and_export(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions")
    sess = ChatSession.new("omni:minicpm5:les:131072", str(tmp_path))
    sess.append_message(SessionMessage(role="user", content="你好"))
    sess.append_message(
        SessionMessage(role="assistant", content="你好！有什么可以帮你的？", thinking="简单问候", stats="12.0 t/s")
    )
    sess.append_message(SessionMessage(role="user", content="第二问"))
    sess.append_message(SessionMessage(role="assistant", content="第二答"))

    store.save(sess)
    reloaded = store.load(sess.id)
    assert reloaded.title == "你好"
    assert len(reloaded.messages) == 4
    assert len(store.list_sessions()) == 1

    removed = reloaded.rewind_last_turn()
    assert removed == 2
    assert len(reloaded.messages) == 2

    md_path = export_session_markdown(reloaded, tmp_path / "chat.md")
    md_text = md_path.read_text(encoding="utf-8")
    assert "# 你好" in md_text
    assert "<details><summary>Thinking</summary>" in md_text
    assert "你好！有什么可以帮你的？" in md_text


def test_config_default_system_prompt_and_presets(tmp_path: Path) -> None:
    cfg = AppConfig()
    assert cfg.system_preset == "default"
    assert cfg.custom_system_prompt == SYSTEM_PROMPT_PRESETS["default"][1]
    assert {"default", "coder", "concise", "translator", "writer", "tutor"}.issubset(
        SYSTEM_PROMPT_PRESETS
    )

    cfg_path = tmp_path / "settings.json"
    cfg.system_preset = "coder"
    cfg.custom_system_prompt = SYSTEM_PROMPT_PRESETS["coder"][1]
    save_config(cfg, cfg_path)

    reloaded = load_config(cfg_path)
    assert reloaded.system_preset == "coder"
    assert reloaded.custom_system_prompt == SYSTEM_PROMPT_PRESETS["coder"][1]
