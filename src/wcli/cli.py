"""CLI entrypoint for `wcli`."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from wcli import __version__
from wcli.core.config import load_config
from wcli.core.registry import discover_models, make_remote_profile, pick_profile
from wcli.ui.app import WCliApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wcli",
        description="W-cli — Antigravity CLI 风格的本地大模型 / OpenAI 兼容终端界面",
    )
    parser.add_argument("--version", action="version", version=f"W-cli {__version__}")
    parser.add_argument(
        "--model",
        "-m",
        default=None,
        help="指定启动模型名称关键词（本地模型名或远端 API 模型 ID）",
    )
    parser.add_argument(
        "--mode",
        choices=("les", "fast", "mlx", "gguf", "api"),
        default=None,
        help="指定运行模式（les / fast / mlx / gguf / api）",
    )
    parser.add_argument(
        "--ctx",
        "-c",
        type=int,
        default=None,
        help="覆盖上下文窗口大小（如 32768、65536、131072）",
    )
    parser.add_argument(
        "--models-dir",
        default=None,
        help="指定本地模型根目录（默认 $WCLI_MODELS_DIR 或 ~/Models）",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="连接任意 OpenAI 兼容 API（如 http://127.0.0.1:11434/v1）",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="远端 API Key（默认读取 $WCLI_API_KEY 或 $OPENAI_API_KEY）",
    )
    parser.add_argument(
        "--resume",
        "-r",
        action="store_true",
        help="自动恢复最近一次会话",
    )
    parser.add_argument(
        "--no-autoload",
        action="store_true",
        help="启动时不自动加载模型（按需使用 /model 加载）",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = load_config()
    if args.models_dir:
        config.models_root = str(Path(args.models_dir).expanduser())

    profiles = discover_models(config.models_root)

    explicit_base_url = args.base_url or os.environ.get("WCLI_API_BASE") or ""
    base_url = explicit_base_url or config.api_base_url
    api_key = (
        args.api_key
        or os.environ.get("WCLI_API_KEY")
        or os.environ.get(config.api_key_env, "")
    )

    remote_profile = None
    if base_url.strip():
        remote_profile = make_remote_profile(
            args.model or "auto",
            base_url,
            api_key=api_key,
            ctx_size=args.ctx or 32768,
        )
        profiles.insert(0, remote_profile)

    if explicit_base_url or args.mode == "api":
        initial_profile = remote_profile
    else:
        initial_profile = pick_profile(
            profiles,
            config,
            model_query=args.model,
            mode_query=args.mode,
            ctx_override=args.ctx,
        )

    app = WCliApp(
        cwd=Path.cwd(),
        config=config,
        profiles=profiles,
        initial_profile=initial_profile,
        autoload=not args.no_autoload,
        resume_latest=args.resume,
    )
    app.run()
