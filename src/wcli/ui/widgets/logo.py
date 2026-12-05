"""Rainbow pixel-art Antigravity 'A' logo and top welcome header."""

from __future__ import annotations

import contextlib
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from wcli import __version__

# 7-row x 29-col pixel mask rendering `W-cli` in rainbow pixel blocks.
_LOGO_MASK: tuple[str, ...] = (
    "##     ##              ##  ##",
    "##     ##              ##    ",
    "##  #  ##        ####  ##  ##",
    "## ### ##  ###  ##     ##  ##",
    "#### ####       ##     ##  ##",
    "###   ###       ##     ##  ##",
    "##     ##        ####  ##  ##",
)


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        round(c1[0] + (c2[0] - c1[0]) * t),
        round(c1[1] + (c2[1] - c1[1]) * t),
        round(c1[2] + (c2[2] - c1[2]) * t),
    )


def _pixel_rgb(row: int, col: int, rows: int, cols: int) -> str:
    """Compute smooth truecolor RGB hex matching the screenshot's rainbow gradient."""
    u = col / max(1, cols - 1)
    v = row / max(1, rows - 1)

    top_color = _lerp_color((250, 204, 21), (249, 115, 22), u)
    if u < 0.45:
        bottom_color = _lerp_color((56, 189, 248), (168, 85, 247), u / 0.45)
    else:
        bottom_color = _lerp_color((168, 85, 247), (59, 130, 246), (u - 0.45) / 0.55)

    if u < 0.45 and 0.15 < v < 0.65:
        mid_left = _lerp_color((132, 204, 22), (20, 184, 166), (v - 0.15) / 0.50)
        base = _lerp_color(top_color, bottom_color, v)
        rgb = _lerp_color(base, mid_left, 0.72 * (1.0 - u / 0.45))
    elif u >= 0.45 and 0.15 < v < 0.65:
        mid_right = _lerp_color((251, 113, 133), (192, 132, 252), (v - 0.15) / 0.50)
        base = _lerp_color(top_color, bottom_color, v)
        rgb = _lerp_color(base, mid_right, 0.68)
    else:
        rgb = _lerp_color(top_color, bottom_color, v)

    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def format_cwd_tilde(cwd: str | Path) -> str:
    """Shorten home directory prefix to `~`."""
    path_str = str(cwd)
    home = str(Path.home())
    if path_str == home:
        return "~"
    if path_str.startswith(home + "/"):
        return "~" + path_str[len(home) :]
    return path_str


def build_logo_renderable() -> Text:
    """Render the standalone 7x29 rainbow pixel 'W-cli' logo."""
    rows = len(_LOGO_MASK)
    cols = len(_LOGO_MASK[0])
    out = Text()
    for r, mask in enumerate(_LOGO_MASK):
        for c, ch in enumerate(mask):
            if ch == "#":
                out.append("█", style=Style(color=_pixel_rgb(r, c, rows, cols)))
            else:
                out.append(" ")
        if r < rows - 1:
            out.append("\n")
    return out


class WelcomeHeader(Horizontal):
    """Top-of-stream header mirroring the Antigravity CLI startup banner."""

    def __init__(self, model_label: str, cwd: str | Path, **kwargs) -> None:
        super().__init__(**kwargs)
        self._model_label = model_label or "No model selected"
        self._cwd = format_cwd_tilde(cwd)

    def compose(self) -> ComposeResult:
        yield Static(build_logo_renderable(), id="welcome-logo")
        with Vertical(id="welcome-meta"):
            yield Static(f"W-cli {__version__}", id="welcome-version")
            yield Static(self._model_label, id="welcome-model", markup=False)
            yield Static(self._cwd, id="welcome-cwd", markup=False)

    def set_model_label(self, model_label: str) -> None:
        self._model_label = model_label or "No model selected"
        with contextlib.suppress(Exception):
            self.query_one("#welcome-model", Static).update(self._model_label)
