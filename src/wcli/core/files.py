"""Workspace file discovery and @file context formatting."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".cache",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".dmg",
    ".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx",
    ".dylib", ".so", ".a", ".o", ".exe", ".woff", ".woff2",
    ".mp3", ".mp4", ".wav", ".mov", ".db", ".sqlite",
}

MAX_FILE_BYTES = 128 * 1024
_MENTION_RE = re.compile(r"(?:^|\s)@([^\s@]+)")


@dataclass(frozen=True, slots=True)
class AttachedFile:
    """Loaded text file context for a user prompt."""

    display_path: str
    content: str
    truncated: bool = False


def list_workspace_files(root: Path, max_files: int = 2000) -> list[str]:
    """Walk the workspace cleanly and return relative file paths."""
    results: list[str] = []
    root = root.resolve()
    for current_root, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".DS_Store"))
        rel_dir = Path(current_root).relative_to(root)
        for fname in sorted(files):
            if fname == ".DS_Store":
                continue
            ext = Path(fname).suffix.lower()
            if ext in BINARY_EXTENSIONS:
                continue
            rel_path = fname if rel_dir == Path(".") else str(rel_dir / fname)
            results.append(rel_path)
            if len(results) >= max_files:
                return results
    return results


def fuzzy_filter_files(files: list[str], query: str, limit: int = 10) -> list[str]:
    """Score and filter file paths for @mention autocomplete."""
    if not query:
        return files[:limit]
    q = query.lower()
    scored: list[tuple[int, str]] = []
    for path in files:
        lower = path.lower()
        basename = Path(path).name.lower()
        if basename == q:
            scored.append((0, path))
        elif basename.startswith(q):
            scored.append((1, path))
        elif q in basename:
            scored.append((2, path))
        elif q in lower:
            scored.append((3, path))
        else:
            # Subsequence match
            it = iter(lower)
            if all(ch in it for ch in q):
                scored.append((4, path))
    scored.sort(key=lambda item: (item[0], len(item[1]), item[1]))
    return [item[1] for item in scored[:limit]]


def _guess_lang(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mapping = {
        "py": "python",
        "ts": "typescript",
        "tsx": "tsx",
        "js": "javascript",
        "jsx": "jsx",
        "rs": "rust",
        "sh": "bash",
        "zsh": "bash",
        "md": "markdown",
        "yml": "yaml",
        "json": "json",
        "toml": "toml",
        "tcss": "css",
        "css": "css",
        "cpp": "cpp",
        "h": "cpp",
        "c": "c",
    }
    return mapping.get(ext, ext)


def read_context_file(raw_path: str, cwd: Path, max_bytes: int = MAX_FILE_BYTES) -> AttachedFile:
    """Read a workspace or absolute/tilde path into a bounded UTF-8 AttachedFile."""
    expanded = Path(raw_path).expanduser()
    target = expanded if expanded.is_absolute() else (cwd / expanded)
    if not target.is_file():
        raise FileNotFoundError(f"找不到文件: {raw_path}")
    if target.suffix.lower() in BINARY_EXTENSIONS:
        raise ValueError(f"暂不支持读取二进制文件: {raw_path}")

    raw_bytes = target.read_bytes()
    if b"\x00" in raw_bytes[:4096]:
        raise ValueError(f"检测到二进制内容，已跳过: {raw_path}")

    truncated = len(raw_bytes) > max_bytes
    if truncated:
        raw_bytes = raw_bytes[:max_bytes]
    text = raw_bytes.decode("utf-8", errors="replace")

    try:
        display = str(target.resolve().relative_to(cwd.resolve()))
    except ValueError:
        display = str(target)
    return AttachedFile(display_path=display, content=text, truncated=truncated)


def extract_at_mentions(text: str) -> list[str]:
    """Extract unique @path references from user input preserving order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _MENTION_RE.finditer(text):
        token = match.group(1).rstrip(".,;:!?)]}\"'。，；：！？）】》、")
        if token and token not in seen:
            seen.add(token)
            ordered.append(token)
    return ordered


def format_prompt_with_files(prompt: str, files: list[AttachedFile]) -> str:
    """Prepend referenced file contents cleanly before the user prompt."""
    if not files:
        return prompt
    blocks: list[str] = []
    for item in files:
        lang = _guess_lang(Path(item.display_path))
        note = " (truncated to 128KB)" if item.truncated else ""
        blocks.append(f"### File: {item.display_path}{note}\n```{lang}\n{item.content.rstrip()}\n```")
    return "\n\n".join(blocks) + "\n\n---\n\n" + prompt
