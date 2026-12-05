"""Model discovery and runtime profile presets."""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from wcli.core.config import AppConfig, default_models_root


class BackendKind(StrEnum):
    """Supported local and OpenAI-compatible inference engines."""

    OMNI_CLI = "omni_cli"
    MLX_VLM = "mlx_vlm"
    LLAMA_SERVER = "llama_server"
    REMOTE_OPENAI = "remote_openai"


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """A runnable model + runtime preset."""

    id: str
    name: str
    label: str
    kind: BackendKind
    model_path: Path
    mode: str
    ctx_size: int
    disk_bytes: int
    default_chinese_prompt: bool = False
    description: str = ""
    base_url: str = ""
    api_key: str = ""

    @property
    def ctx_label(self) -> str:
        """Human-friendly context window string (e.g. 128K)."""
        if self.ctx_size <= 0:
            return "API"
        return f"{self.ctx_size // 1024}K" if self.ctx_size >= 1024 else str(self.ctx_size)

    @property
    def size_gb(self) -> str:
        """Human-friendly disk size string."""
        if self.disk_bytes <= 0:
            return "API"
        gb = self.disk_bytes / (1024**3)
        if gb >= 1.0:
            return f"{gb:.1f} GB"
        mb = self.disk_bytes / (1024**2)
        return f"{mb:.0f} MB"


def _dir_size_bytes(path: Path) -> int:
    """Compute recursive file size in bytes without failing on broken symlinks."""
    total = 0
    try:
        for item in path.rglob("*"):
            if item.is_file():
                with contextlib.suppress(OSError):
                    total += item.stat().st_size
    except OSError:
        pass
    return total


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _clean_omni_name(stem: str) -> str:
    """Produce a compact display name for LCO GGUF files."""
    if "minicpm5-15b" in stem.lower():
        return "MiniCPM5-15B-LCO"
    return stem


def _clean_mlx_name(dirname: str) -> str:
    """Produce a compact display name for MLX directories."""
    short = dirname.split("--", 1)[-1]
    if "lfm2.5-8b" in short.lower():
        return "LFM2.5-8B-MLX"
    return short


def discover_models(models_root: Path | str | None = None) -> list[ModelProfile]:
    """Scan gguf-lco, mlx, and gguf directories under `models_root` and build profiles."""
    root = Path(models_root or default_models_root()).expanduser()
    profiles: list[ModelProfile] = []

    lco_dir = root / "gguf-lco"
    if lco_dir.is_dir():
        for gguf in sorted(lco_dir.glob("*.gguf")):
            if not gguf.is_file():
                continue
            try:
                size = gguf.stat().st_size
            except OSError:
                size = 0
            name = _clean_omni_name(gguf.stem)
            base_id = _slug(gguf.stem)
            omni_presets = [
                ("les", 131072, "LES · 128K", "省内存流式模式 · 零 Swap 多任务推荐"),
                ("fast", 32768, "Fast · 32K", "全加载高速模式 · 多任务安全上限"),
                ("fast", 131072, "Fast · 128K", "全加载超长上下文 · 单任务满速"),
            ]
            for mode, ctx, mode_label, desc in omni_presets:
                profiles.append(
                    ModelProfile(
                        id=f"omni:{base_id}:{mode}:{ctx}",
                        name=name,
                        label=f"{name} ({mode_label})",
                        kind=BackendKind.OMNI_CLI,
                        model_path=gguf,
                        mode=mode,
                        ctx_size=ctx,
                        disk_bytes=size,
                        description=desc,
                    )
                )

    mlx_dir = root / "mlx"
    if mlx_dir.is_dir():
        for entry in sorted(mlx_dir.iterdir()):
            if not entry.is_dir():
                continue
            if not (entry / "config.json").is_file():
                continue
            name = _clean_mlx_name(entry.name)
            base_id = _slug(entry.name)
            size = _dir_size_bytes(entry)
            is_lfm = "lfm" in entry.name.lower()
            profiles.append(
                ModelProfile(
                    id=f"mlx:{base_id}:32768",
                    name=name,
                    label=f"{name} (32K)",
                    kind=BackendKind.MLX_VLM,
                    model_path=entry,
                    mode="mlx",
                    ctx_size=32768,
                    disk_bytes=size,
                    default_chinese_prompt=is_lfm,
                    description="Apple Silicon 原生 MLX · ~72 t/s 零 Swap",
                )
            )

    gguf_dir = root / "gguf"
    if gguf_dir.is_dir():
        for gguf in sorted(gguf_dir.glob("*.gguf")):
            if not gguf.is_file():
                continue
            try:
                size = gguf.stat().st_size
            except OSError:
                size = 0
            name = gguf.stem
            base_id = _slug(gguf.stem)
            for ctx in (16384, 32768):
                ctx_label = f"{ctx // 1024}K"
                profiles.append(
                    ModelProfile(
                        id=f"gguf:{base_id}:{ctx}",
                        name=name,
                        label=f"{name} ({ctx_label})",
                        kind=BackendKind.LLAMA_SERVER,
                        model_path=gguf,
                        mode="gguf",
                        ctx_size=ctx,
                        disk_bytes=size,
                        description=f"标准 llama.cpp 引擎 · {ctx_label} 上下文",
                    )
                )

    return profiles


def pick_profile(
    profiles: list[ModelProfile],
    config: AppConfig,
    *,
    model_query: str | None = None,
    mode_query: str | None = None,
    ctx_override: int | None = None,
) -> ModelProfile | None:
    """Pick the best matching profile given CLI overrides or saved defaults."""
    if not profiles:
        return None

    candidates = profiles
    if model_query:
        q = model_query.lower()
        filtered = [p for p in candidates if q in p.id.lower() or q in p.name.lower() or q in p.label.lower()]
        if filtered:
            candidates = filtered

    if mode_query:
        m = mode_query.lower()
        filtered = [p for p in candidates if p.mode.lower() == m]
        if filtered:
            candidates = filtered

    if ctx_override:
        exact_ctx = [p for p in candidates if p.ctx_size == ctx_override]
        if exact_ctx:
            return exact_ctx[0]
        base = candidates[0]
        mode_tag = f"{base.mode.upper()} · " if base.kind == BackendKind.OMNI_CLI else ""
        ctx_k = f"{ctx_override // 1024}K" if ctx_override >= 1024 else str(ctx_override)
        return ModelProfile(
            id=f"{base.id.rsplit(':', 1)[0]}:{ctx_override}",
            name=base.name,
            label=f"{base.name} ({mode_tag}{ctx_k})",
            kind=base.kind,
            model_path=base.model_path,
            mode=base.mode,
            ctx_size=ctx_override,
            disk_bytes=base.disk_bytes,
            default_chinese_prompt=base.default_chinese_prompt,
            description=base.description,
        )

    if not model_query and not mode_query and config.default_profile_id:
        for p in profiles:
            if p.id == config.default_profile_id:
                return p

    return candidates[0]


def get_variant_profiles(profiles: list[ModelProfile], current: ModelProfile) -> list[ModelProfile]:
    """Return runtime/context variants of the same underlying model file/directory."""
    if current.kind == BackendKind.REMOTE_OPENAI:
        return [current]
    variants = [p for p in profiles if p.model_path == current.model_path]
    return variants or [current]


def make_remote_profile(
    model_name: str,
    base_url: str,
    *,
    api_key: str = "",
    ctx_size: int = 32768,
) -> ModelProfile:
    """Create a runtime profile targeting an OpenAI-compatible HTTP endpoint (e.g. Ollama/vLLM)."""
    clean_name = model_name.strip() or "auto"
    clean_url = base_url.strip().rstrip("/")
    return ModelProfile(
        id=f"remote:{_slug(clean_name)}:{_slug(clean_url)}",
        name=clean_name,
        label=f"{clean_name} (API)",
        kind=BackendKind.REMOTE_OPENAI,
        model_path=Path(clean_name),
        mode="api",
        ctx_size=ctx_size,
        disk_bytes=0,
        description=f"OpenAI-compatible endpoint ({clean_url})",
        base_url=clean_url,
        api_key=api_key,
    )
