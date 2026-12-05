"""Tests for `llama-omni-cli` PTY encoding and incremental stream parser."""

from wcli.backends.omni_cli import OmniStreamParser, encode_omni_prompt


def test_encode_omni_prompt_multiline_and_special_chars() -> None:
    assert encode_omni_prompt("hello") == b"hello\n"
    assert encode_omni_prompt("line1\nline2") == b"line1\\\nline2\n"
    assert encode_omni_prompt("path/\nnext") == b"path/\\\nnext\n"
    assert encode_omni_prompt("ends with slash/") == b"ends with slash/ \n"
    assert encode_omni_prompt("ends with bs\\") == b"ends with bs\\ \n"
    assert encode_omni_prompt("/not-a-command") == b" /not-a-command\n"


def test_omni_stream_parser_chunked_thinking_content_timings() -> None:
    parser = OmniStreamParser()

    boot_events = parser.feed(b"Loading model...\r\nmodel: minicpm\r\n\r\n> ")
    assert [e.kind for e in boot_events] == ["ready"]
    assert parser.phase == "idle"

    parser.start_turn()
    stream_bytes = (
        b"[Start thinking]\r\nStep 1: analyze.\r\n"
        b"\r\n[End thinking]\r\n\r\n"
        b"Final answer line 1.\r\n\r\nFinal answer line 2."
        b"\r\n\r\n[ Prompt: 23.9 t/s | Generation: 11.8 t/s ]\r\n\r\n> "
    )

    events = []
    # Feed in awkward tiny 3-byte chunks to stress marker boundary splitting.
    for i in range(0, len(stream_bytes), 3):
        events.extend(parser.feed(stream_bytes[i : i + 3]))

    thinking = "".join(e.text for e in events if e.kind == "thinking")
    content = "".join(e.text for e in events if e.kind == "content")
    timings = [e.timings for e in events if e.kind == "timings"]
    done = [e for e in events if e.kind == "done"]

    assert thinking.strip() == "Step 1: analyze."
    assert content == "Final answer line 1.\n\nFinal answer line 2."
    assert len(timings) == 1
    assert timings[0] is not None
    assert timings[0].prompt_tps == 23.9
    assert timings[0].decode_tps == 11.8
    assert len(done) == 1
    assert parser.phase == "idle"


def test_omni_parser_ignores_markdown_blockquote_during_generation() -> None:
    parser = OmniStreamParser()
    parser.feed(b"\n> ")
    parser.start_turn()

    events = parser.feed(b"Here is a quote:\n> hello markdown\nMore text")
    content = "".join(e.text for e in events if e.kind == "content")
    assert parser.phase == "generating"
    assert "> hello markdown" in content

    end_events = parser.feed(b"\n\n[ Prompt: 30.0 t/s | Generation: 40.0 t/s ]\n\n> ")
    assert any(e.kind == "done" for e in end_events)
    assert parser.phase == "idle"


def test_omni_parser_cancel_and_clear() -> None:
    parser = OmniStreamParser()
    parser.feed(b"\n> ")
    parser.start_turn()
    parser.feed(b"partial output")
    parser.start_cancel()
    events = parser.feed(b"\n[ Prompt: 10.0 t/s | Generation: 5.0 t/s ]\n\n> ")
    assert any(e.kind == "done" for e in events)
    assert parser.phase == "idle"

    parser.start_clear()
    clear_events = parser.feed(b"Chat history cleared.\n\n> ")
    assert [e.kind for e in clear_events] == ["ready"]
    assert parser.phase == "idle"
