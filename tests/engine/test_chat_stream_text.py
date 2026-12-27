"""진행 조각 크기를 제한해도 Chat 본문은 유실하지 않는다."""
import json

from backend.executor.adapters.codex_cli import stream_events
from backend.executor.team_runner import OUTPUT_TAIL_CHARS, TeamRunner


def test_codex_message_keeps_markdown_and_full_text():
    text = "# Answer\n\n" + "A long answer. " * 120
    output = stream_events(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
    assert output == [{"kind": "say", "text": text.rstrip() + "\n\n"}], "블록 끝 빈 줄 — 이어 붙여도 다음 블록과 문단이 붙지 않는다(D533)"


def test_stream_chunk_limit_is_lossless_for_text_and_speech():
    runner = object.__new__(TeamRunner)
    events = []
    runner._emit_sync = lambda event, **payload: events.append({"event": event, **payload})
    runner._progress_sink = lambda *args: None
    text = "줄바꿈을 보존합니다.\n" * 200
    for kind in ("text", "say"):
        events.clear()
        runner._output_sink("writer", 1)({"kind": kind, "text": text})
        assert "".join(event["text"] for event in events) == text
        assert all(len(event["text"]) <= OUTPUT_TAIL_CHARS for event in events)
        assert all(event["node"] == "writer" and event["kind"] == kind for event in events)
