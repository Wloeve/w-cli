"""CLI entrypoint for `wcli`."""

from __future__ import annotations

import argparse
from pathlib import Path

from wcli import __version__
from wcli.core.config import load_config
from wcli.core.registry import discover_models, pick_profile
from wcli.ui.app import WCliApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wcli",
        description="W-cli — Antigravity CLI 风格的本地大模型终端界面",
    )
    parser.add_argument("--version", action="version", version=f"W-cli {__version__}")
    parser.add_argument(
        "--model",
        "-m",
        default=None,
        help="指定启动模型名称关键词（如 minicpm5、lfm2.5）",
    )
    parser.add_argument(
        "--mode",
        choices=("les", "fast", "mlx", "gguf"),
        default=None,
        help="指定运行模式（如 les 或 fast）",
    )
    parser.add_argument(
        "--ctx",
        "-c",
        type=int,
        default=None,
        help="覆盖上下文窗口大小（如 32768、65536、131072）",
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
    profiles = discover_models(config.models_root)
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
