"""Tests for OpenAI SSE parsing, URL normalization, and macOS/Linux memory telemetry."""

from wcli.backends.openai_http import normalize_openai_base_url, parse_sse_data
from wcli.core.memory import parse_linux_meminfo, parse_swap_used_mb, parse_vm_stat


def test_parse_sse_data() -> None:
    assert parse_sse_data("") is None
    assert parse_sse_data(": keepalive") is None
    assert parse_sse_data("data: [DONE]") is None
    assert parse_sse_data("data: {broken json") is None

    chunk = parse_sse_data(
        'data: {"choices":[{"delta":{"reasoning_content":"think","content":"ok"}}],"timings":{"predicted_per_second":72.4}}'
    )
    assert chunk is not None
    assert chunk["choices"][0]["delta"]["reasoning_content"] == "think"
    assert chunk["choices"][0]["delta"]["content"] == "ok"
    assert chunk["timings"]["predicted_per_second"] == 72.4


def test_normalize_openai_base_url() -> None:
    assert normalize_openai_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1"
    assert normalize_openai_base_url("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434/v1"
    assert normalize_openai_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"


def test_parse_macos_and_linux_memory_helpers() -> None:
    vm_sample = """
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                             20000.
Pages inactive:                           20000.
Pages speculative:                         5000.
Pages wired down:                         15000.
Pages purgeable:                           5000.
Pages occupied by compressor:             25000.
"""
    pct = parse_vm_stat(vm_sample)
    assert pct == 40

    assert parse_swap_used_mb("total = 0.00M  used = 0.00M  free = 0.00M") == 0
    assert parse_swap_used_mb("total = 4096.00M  used = 1536.50M  free = 2559.50M") == 1536
    assert parse_swap_used_mb("total = 4.00G  used = 1.50G  free = 2.50G") == 1536

    proc_meminfo = """
MemTotal:       16000000 kB
MemFree:         2000000 kB
MemAvailable:    8000000 kB
SwapTotal:       2097152 kB
SwapFree:        1048576 kB
"""
    linux_stats = parse_linux_meminfo(proc_meminfo)
    assert linux_stats.free_pct == 50
    assert linux_stats.swap_used_mb == 1024
    assert linux_stats.health == "warn"
