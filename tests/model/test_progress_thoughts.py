"""생각 조각(D588) — 어댑터는 생각 블록 전부를 사건 하나로 싣고(줄바꿈 유지 · 8,000자 상한), 러너는 `think` 조각만 그 상한까지 싣는다.

예전에는 어댑터가 200자 한 줄로 접고 러너가 400자에서 다시 잘라 생각을 볼 수 없었다. 다른 조각(글 · 결과 · 알림)의 400자 상한은 그대로다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor import team_runner
from backend.executor.adapters import grok_cli, kimi_cli, progress


def test_a_thought_keeps_its_paragraphs_and_trims_line_ends():
    assert progress.think("  First line.  \n\n\n\nSecond   line.\t\n") == {"kind": "think", "text": "First line.\n\nSecond   line."}


def test_an_empty_thought_is_none_and_the_marker_has_no_text():
    assert progress.think(" \n ") is None and progress.think(None) is None
    assert progress.thought_marker() == {"kind": "think", "text": ""}


def test_a_long_thought_is_cut_at_the_cap_with_a_mark():
    event = progress.think("word " * 3000)
    assert len(event["text"]) == progress.THOUGHT_CHARS and event["text"].endswith("…")
    assert progress.think("x" * progress.THOUGHT_CHARS)["text"] == "x" * progress.THOUGHT_CHARS   # 상한 안이면 그대로


def test_the_runner_cap_for_thoughts_matches_the_adapter_cap():
    assert team_runner.THOUGHT_EVENT_CHARS == progress.THOUGHT_CHARS
    assert team_runner.OUTPUT_TAIL_CHARS == 400 and progress.THINK_CHARS == 200


def test_the_runner_sink_keeps_a_whole_thought_and_cuts_other_parts():
    runner = object.__new__(team_runner.TeamRunner)
    sent = []
    runner._emit_sync = lambda event, **data: sent.append((event, data))
    runner._progress_sink = lambda nid, ev: None
    runner._track_tool_output = lambda *args, **kwargs: None
    sink = runner._output_sink("agent", 1)
    long = "x" * 5000
    sink({"kind": "think", "text": long})
    sink({"kind": "status", "text": long})
    sink({"kind": "result", "text": long, "call_id": "c1"})
    sink({"kind": "think", "text": "y" * (progress.THOUGHT_CHARS + 10)})
    texts = [(data["kind"], len(data["text"])) for event, data in sent if event == "node_output"]
    assert texts == [("think", 5000), ("status", 400), ("result", 400), ("think", progress.THOUGHT_CHARS)]


def test_the_blocks_of_a_messages_line_keep_whole_thoughts_and_markers():
    line = {"type": "assistant", "message": {"content": [
        {"type": "thinking", "thinking": "Plan:\n\n1. read\n2. fix", "signature": "s"},
        {"type": "thinking", "thinking": "", "signature": "omitted"},
        {"type": "redacted_thinking", "data": "abc"},
        {"type": "text", "text": "Done."}]}}
    events = progress.messages_events(line, source="claude", target_keys=(), write_tools=frozenset(), counters={})
    assert events == [{"kind": "think", "text": "Plan:\n\n1. read\n2. fix"}, {"kind": "think", "text": ""},
                      {"kind": "think", "text": ""}, {"kind": "say", "text": "Done.\n\n"}]


@pytest.mark.parametrize("provider", ["grok", "kimi"])
def test_direct_cli_thinking_blocks_keep_provider_supplied_multiline_text(provider):
    thought = "Read the source first.\n\n" + ("Retain the whole provided summary. " * 30).rstrip() + "\nCheck the result."
    assert 400 < len(thought) < progress.THOUGHT_CHARS
    if provider == "grok":
        raw = {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": thought}]}}
        shown = grok_cli.stream_events(json.dumps(raw))
    else:
        raw = {"role": "assistant", "content": [{"type": "think", "think": thought}]}
        shown = kimi_cli.stream_events(json.dumps(raw))
    assert shown == [{"kind": "think", "text": thought}]
