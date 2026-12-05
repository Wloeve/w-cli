"""macOS unified memory and Swap telemetry."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")
_STAT_LINE_RE = re.compile(r"^([^:]+):\s+(\d+)\.$")
_SWAP_USED_RE = re.compile(r"used\s*=\s*([0-9.]+)([KMG])")


@dataclass(frozen=True, slots=True)
class MemoryStats:
    """Snapshot of macOS memory and swap pressure."""

    free_pct: int
    swap_used_mb: int
    health: str  # "ok" | "warn" | "danger"


def parse_vm_stat(output: str) -> int:
    """Compute reclaimable/available RAM percentage from `vm_stat` output."""
    page_size = 16384
    m_ps = _PAGE_SIZE_RE.search(output)
    if m_ps:
        page_size = int(m_ps.group(1))

    counts: dict[str, int] = {}
    for line in output.splitlines():
        m = _STAT_LINE_RE.match(line.strip())
        if m:
            counts[m.group(1).strip()] = int(m.group(2))

    free_pages = (
        counts.get("Pages free", 0)
        + counts.get("Pages inactive", 0)
        + counts.get("Pages speculative", 0)
        + counts.get("Pages purgeable", 0)
    )
    active_pages = (
        counts.get("Pages active", 0)
        + counts.get("Pages wired down", 0)
        + counts.get("Pages occupied by compressor", 0)
    )
    total_pages = free_pages + active_pages
    if total_pages <= 0:
        return 0
    _ = page_size
    return max(0, min(100, round(free_pages * 100 / total_pages)))


def parse_swap_used_mb(output: str) -> int:
    """Parse `sysctl -n vm.swapusage` string into integer MB."""
    m = _SWAP_USED_RE.search(output)
    if not m:
        return 0
    value = float(m.group(1))
    unit = m.group(2)
    if unit == "G":
        return round(value * 1024)
    if unit == "K":
        return round(value / 1024)
    return round(value)


async def sample_memory_stats() -> MemoryStats:
    """Asynchronously read current macOS RAM free % and Swap usage."""
    try:
        p1, p2 = await asyncio.gather(
            asyncio.create_subprocess_exec(
                "vm_stat",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            ),
            asyncio.create_subprocess_exec(
                "sysctl",
                "-n",
                "vm.swapusage",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            ),
        )
        (out1, _), (out2, _) = await asyncio.gather(p1.communicate(), p2.communicate())
        free_pct = parse_vm_stat(out1.decode("utf-8", errors="ignore"))
        swap_mb = parse_swap_used_mb(out2.decode("utf-8", errors="ignore"))
    except OSError:
        return MemoryStats(free_pct=0, swap_used_mb=0, health="warn")

    if swap_mb >= 2048 or free_pct <= 12:
        health = "danger"
    elif swap_mb >= 512 or free_pct <= 22:
        health = "warn"
    else:
        health = "ok"
    return MemoryStats(free_pct=free_pct, swap_used_mb=swap_mb, health=health)
