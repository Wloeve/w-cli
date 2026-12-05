"""Tests for OpenAI SSE line parsing and macOS memory telemetry parsing."""

from wcli.backends.openai_http import parse_sse_data
from wcli.core.memory import parse_swap_used_mb, parse_vm_stat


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


def test_parse_macos_memory_helpers() -> None:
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
    # free = 10000 + 20000 + 5000 + 5000 = 40000; active = 60000; total = 100000 -> 40%
    assert pct == 40

    assert parse_swap_used_mb("total = 0.00M  used = 0.00M  free = 0.00M") == 0
    assert parse_swap_used_mb("total = 4096.00M  used = 1536.50M  free = 2559.50M") == 1536
    assert parse_swap_used_mb("total = 4.00G  used = 1.50G  free = 2.50G") == 1536
