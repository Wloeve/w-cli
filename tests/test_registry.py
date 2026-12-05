"""Tests for model discovery, env-var defaults, remote profiles, and overrides."""

from pathlib import Path

from wcli.core.config import AppConfig, default_models_root
from wcli.core.registry import (
    BackendKind,
    discover_models,
    get_variant_profiles,
    make_remote_profile,
    pick_profile,
)


def test_default_models_root_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("WCLI_MODELS_DIR", str(tmp_path))
    assert default_models_root() == str(tmp_path)


def test_discover_custom_tree_and_pick_overrides(tmp_path: Path) -> None:
    (tmp_path / "gguf-lco").mkdir()
    (tmp_path / "gguf-lco" / "MiniCPM5-15B-A2_5B-Q4_K_M-LCO.gguf").write_bytes(b"GGUF")
    (tmp_path / "mlx" / "LiquidAI--LFM2.5-8B-A1B-MLX-6bit").mkdir(parents=True)
    (tmp_path / "mlx" / "LiquidAI--LFM2.5-8B-A1B-MLX-6bit" / "config.json").write_text("{}")
    (tmp_path / "gguf").mkdir()
    (tmp_path / "gguf" / "Qwen3-8B-Q4_K_M.gguf").write_bytes(b"GGUF")

    profiles = discover_models(tmp_path)
    cfg = AppConfig(models_root=str(tmp_path))

    omni_profiles = [p for p in profiles if p.kind == BackendKind.OMNI_CLI]
    assert [p.label for p in omni_profiles] == [
        "MiniCPM5-15B-LCO (LES · 128K)",
        "MiniCPM5-15B-LCO (Fast · 32K)",
        "MiniCPM5-15B-LCO (Fast · 128K)",
    ]

    mlx_profiles = [p for p in profiles if p.kind == BackendKind.MLX_VLM]
    assert len(mlx_profiles) == 1
    assert mlx_profiles[0].default_chinese_prompt is True

    picked_fast = pick_profile(profiles, cfg, model_query="minicpm5", mode_query="fast")
    assert picked_fast is not None
    assert picked_fast.mode == "fast"
    assert picked_fast.ctx_size == 32768

    picked_ctx = pick_profile(profiles, cfg, model_query="minicpm5", mode_query="les", ctx_override=65536)
    assert picked_ctx is not None
    assert picked_ctx.ctx_size == 65536
    assert "64K" in picked_ctx.label

    picked_gguf = pick_profile(profiles, cfg, model_query="qwen3")
    assert picked_gguf is not None
    assert picked_gguf.kind == BackendKind.LLAMA_SERVER

    variants = get_variant_profiles(profiles, picked_fast)
    assert len(variants) == 3


def test_make_remote_profile() -> None:
    prof = make_remote_profile("qwen2.5-coder:7b", "http://127.0.0.1:11434/v1/")
    assert prof.kind == BackendKind.REMOTE_OPENAI
    assert prof.name == "qwen2.5-coder:7b"
    assert prof.label == "qwen2.5-coder:7b (API)"
    assert prof.size_gb == "API"
    assert prof.base_url == "http://127.0.0.1:11434/v1"
