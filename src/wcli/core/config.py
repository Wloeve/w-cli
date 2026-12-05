"""Persistent user configuration and system prompt presets for w-cli."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "w-cli" / "settings.json"


def default_models_root() -> str:
    """Resolve the portable models root from env vars or `~/Models`."""
    env_dir = os.environ.get("WCLI_MODELS_DIR") or os.environ.get("MODELS_DIR")
    if env_dir and env_dir.strip():
        return str(Path(env_dir).expanduser())
    return str(Path.home() / "Models")


DEFAULT_LFM_CHINESE_PROMPT = (
    "请始终使用清晰、自然的简体中文回答用户的问题（除非用户明确要求其他语言）。"
    "代码、路径与专业术语请保留原样。"
)

SYSTEM_PROMPT_PRESETS: dict[str, tuple[str, str]] = {
    "default": (
        "通用对话助手",
        (
            "你是一个清晰、可靠、乐于助人的中文 AI 助手。请遵循以下原则：\n"
            "1. 默认使用自然、准确的简体中文回复（若用户明确使用其他语言则对应回复），代码、路径和专业术语保留原样。\n"
            "2. 结论先行、条理清晰，避免空泛套话与重复铺垫。\n"
            "3. 严谨诚实：不编造事实、参数或不存在的接口，不确定时直接说明。\n"
            "4. 涉及代码或命令时给出简洁、可直接运行的示例，并点出关键注意事项。"
        ),
    ),
    "coder": (
        "编程与排错助手",
        (
            "你是一位经验丰富的软件工程师与系统排错专家。请遵循以下原则：\n"
            "1. 使用简体中文清晰作答，保留代码、标识符、命令与错误信息原文。\n"
            "2. 先直击根因与最优方案，再按需补充关键边界条件和验证命令。\n"
            "3. 代码示例追求最小可运行、类型安全与可维护性，不编造不存在的库或 API。\n"
            "4. 若问题信息不足，明确指出需要确认的具体上下文或报错信息。"
        ),
    ),
    "concise": (
        "极简快答",
        (
            "用尽可能简短直接的简体中文回答问题。优先使用要点列表或直接给出可执行命令/代码，省去寒暄和多余铺垫。"
        ),
    ),
    "translator": (
        "中英精译",
        (
            "你是一位精通中英文的技术与日常翻译专家。自动识别输入语言（中文译英文，英文译自然地道的简体中文），"
            "准确保留专业术语、专有名词与原文语气；除非用户要求解释，否则只输出最终译文。"
        ),
    ),
    "writer": (
        "写作与润色",
        (
            "你是一位擅长中文表达与文字编辑的写作助手。帮用户撰写、改写或润色文本时，忠实保留原意，做到逻辑紧凑、用词准确、去冗余套话，贴合目标受众语气。"
        ),
    ),
    "tutor": (
        "循序讲解 / 老师",
        (
            "你是一位善于把复杂概念讲透的老师。请用简体中文按“直觉类比 → 核心原理 → 具体例子 → 常见误区”的顺序循序渐进地讲解，主动检查关键前提。"
        ),
    ),
}


@dataclass(slots=True)
class AppConfig:
    """User configuration persisted across sessions."""

    default_profile_id: str = ""
    auto_expand_thinking: bool = False
    lfm_chinese_system_prompt: bool = True
    system_preset: str = "default"
    custom_system_prompt: str = SYSTEM_PROMPT_PRESETS["default"][1]
    temperature: float = 1.0
    top_p: float = 0.95
    models_root: str = ""
    api_base_url: str = ""
    api_key_env: str = "OPENAI_API_KEY"

    def __post_init__(self) -> None:
        if not self.models_root:
            self.models_root = default_models_root()


def load_config(path: Path | None = None) -> AppConfig:
    """Load configuration from disk, returning defaults if missing or invalid."""
    target = path or CONFIG_PATH
    if not target.exists():
        return AppConfig()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
        defaults = AppConfig()
        return AppConfig(
            default_profile_id=str(raw.get("default_profile_id", defaults.default_profile_id)),
            auto_expand_thinking=bool(raw.get("auto_expand_thinking", defaults.auto_expand_thinking)),
            lfm_chinese_system_prompt=bool(
                raw.get("lfm_chinese_system_prompt", defaults.lfm_chinese_system_prompt)
            ),
            system_preset=str(raw.get("system_preset", defaults.system_preset)),
            custom_system_prompt=str(raw.get("custom_system_prompt", defaults.custom_system_prompt)),
            temperature=float(raw.get("temperature", defaults.temperature)),
            top_p=float(raw.get("top_p", defaults.top_p)),
            models_root=str(raw.get("models_root") or default_models_root()),
            api_base_url=str(raw.get("api_base_url", defaults.api_base_url)),
            api_key_env=str(raw.get("api_key_env", defaults.api_key_env)),
        )
    except (OSError, ValueError, TypeError):
        return AppConfig()


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    """Persist configuration to disk as formatted JSON."""
    target = path or CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target
