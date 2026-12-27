"""진행 조각의 새 칸(D533) — 러너가 어댑터의 조각을 `node_output` 으로 옮길 때 호출 id · 결과 칸을 싣고, `/` 명령 목록은 `node_commands` 로 낸다."""
from __future__ import annotations

import asyncio

import pytest

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import OUTPUT_TAIL_CHARS, THOUGHT_EVENT_CHARS, TeamRunner

from _models import load_models
from _paths import REPO_ROOT
from _teams import solo


@pytest.fixture
def sink():
    """조각 하나를 넣으면 러너가 낸 이벤트 · 진행 콜백 · 감사 호출을 돌려준다."""
    runner = object.__new__(TeamRunner)
    seen: dict[str, list] = {"events": [], "progress": [], "audited": []}
    runner._emit_sync = lambda event, **payload: seen["events"].append({"event": event, **payload})
    runner._progress_sink = lambda nid, ev: seen["progress"].append(ev)
    runner._track_tool_output = lambda nid, iteration, ev, node_spec=None: seen["audited"].append(ev)

    def feed(event: dict) -> dict[str, list]:
        for bucket in seen.values():
            bucket.clear()
        runner._output_sink("agent", 2)(event)
        return seen
    return feed


def test_a_result_carries_its_call_id_and_outcome(sink):
    seen = sink({"kind": "result", "call_id": "toolu_1", "ok": False, "text": "boom\nline 2", "lines": 2, "exit_code": 1})
    assert seen["events"] == [{"event": "node_output", "node": "agent", "iteration": 2, "kind": "result",
                               "text": "boom\nline 2", "call_id": "1:toolu_1", "ok": False, "lines": 2, "exit_code": 1}]


def test_a_tool_call_carries_its_id_description_and_line_counts(sink):
    seen = sink({"kind": "write", "tool": "Edit", "target": "a.py", "call_id": "toolu_2", "desc": "Fix the import",
                 "added": 3, "removed": 0})
    (event,) = seen["events"]
    assert {k: event[k] for k in ("kind", "tool", "target", "call_id", "desc", "added", "removed")} == {
        "kind": "write", "tool": "Edit", "target": "a.py", "call_id": "1:toolu_2", "desc": "Fix the import",
        "added": 3, "removed": 0}
    assert seen["audited"] and seen["progress"], "도구 조각은 종전처럼 감사와 진행 콜백을 지난다"


def test_a_subagents_piece_keeps_who_started_it(sink):
    (event,) = sink({"kind": "tool", "tool": "Agent", "target": "Look", "call_id": "task", "agent": "Explore"})["events"]
    (inner,) = sink({"kind": "tool", "tool": "Grep", "target": "x", "call_id": "grep", "parent_id": "task"})["events"]
    assert (event["agent"], event["call_id"]) == ("Explore", "1:task") and "parent_id" not in event
    assert (inner["parent_id"], inner["call_id"]) == ("2:task", "2:grep")           # 호출 id 와 같은 번호가 앞에 붙는다


def test_what_a_subagent_was_asked_and_answered_is_not_cut_short(sink):
    (asked,) = sink({"kind": "tool", "tool": "Agent", "target": "Look", "call_id": "task", "task": "a" * 9_000})["events"]
    (answer,) = sink({"kind": "result", "call_id": "task", "text": "b" * 9_000, "_whole": True})["events"]
    assert (len(asked["task"]), len(answer["text"])) == (THOUGHT_EVENT_CHARS, THOUGHT_EVENT_CHARS) and "_whole" not in answer


def test_each_adapter_call_numbers_its_call_ids(sink):
    # 벤더의 호출 id 는 그 CLI 호출 안에서만 다르다 — 재시도 · 폴백의 새 호출이 같은 번호를 다시 써도 화면이 앞 호출에 합치지 않는다
    first = sink({"kind": "tool", "tool": "Read", "target": "a.py", "call_id": "0"})["events"][0]["call_id"]
    second = sink({"kind": "tool", "tool": "Read", "target": "b.py", "call_id": "0"})["events"][0]["call_id"]
    assert (first, second) == ("1:0", "2:0")


def test_a_retried_call_keeps_its_own_tool_rows(tmp_path):
    """Codex 1차 리뷰의 재현 — 첫 CLI 호출이 실패하고 재시도의 새 호출이 같은 벤더 id 를 다시 쓴다. run 의 사건에서는 두 호출이다."""
    calls: list[str] = []

    class Retried(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, *, on_progress=None, **kw):
            calls.append(prompt)
            on_progress({"kind": "tool", "tool": "Read", "target": f"try-{len(calls)}.txt", "call_id": "0"})
            on_progress({"kind": "result", "call_id": "0", "ok": len(calls) > 1, "text": "x"})
            if len(calls) == 1:
                return AdapterResult(text="", duration=0.0, ok=False, error="mock forced failure")
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    seen: list[tuple[str, dict]] = []
    registry = REPO_ROOT / "registry"
    runner = TeamRunner(solo(), "q", registry_dir=registry, runs_root=tmp_path, adapter_factory=Retried,
                         models=load_models(registry), timeout_grace=0.0, event_cb=lambda event, data: seen.append((event, data)))
    assert asyncio.run(runner.run())["status"] == "completed" and len(calls) == 2
    rows = [(d["kind"], d["call_id"]) for event, d in seen if event == "node_output" and d.get("kind") in ("tool", "result")]
    assert [kind for kind, _ in rows] == ["tool", "result", "tool", "result"]
    first, first_result, second, second_result = (call_id for _, call_id in rows)
    assert first == first_result and second == second_result and first != second


def test_a_repaint_reaches_the_screen_but_not_the_audit_or_the_progress_line(sink):
    seen = sink({"kind": "write", "tool": "Edit a.py", "target": "a.py", "call_id": "e1", "added": 2, "removed": 1,
                 "_display_only": True})
    assert seen["events"] == [{"event": "node_output", "node": "agent", "iteration": 2, "kind": "write", "tool": "Edit a.py",
                               "target": "a.py", "call_id": "1:e1", "added": 2, "removed": 1}]
    assert seen["audited"] == [] and seen["progress"] == [], "같은 편집을 감사 기록 · CLI 진행 줄에 두 번 세지 않는다"


def test_native_pending_claude_tool_is_ui_only_until_its_real_arguments_arrive():
    import json
    from backend.executor.adapters.claude_cli import ClaudeStreamProgress

    runner = object.__new__(TeamRunner)
    shown, audited, progress_calls = [], [], []
    runner._emit_sync = lambda event, **payload: shown.append(payload)
    runner._progress_sink = lambda nid, event: progress_calls.append(event)
    runner._track_tool_output = lambda nid, iteration, event, node_spec=None: audited.append(event)
    output = runner._output_sink('agent', 1)
    parser = ClaudeStreamProgress()
    rows = [
        {'type': 'stream_event', 'event': {'type': 'message_start', 'message': {'id': 'native-message'}}},
        {'type': 'stream_event', 'event': {'type': 'content_block_start', 'index': 0,
         'content_block': {'type': 'tool_use', 'id': 'native-call', 'name': 'Bash', 'input': {}}}},
        {'type': 'assistant', 'message': {'id': 'native-message', 'content': [
         {'type': 'tool_use', 'id': 'native-call', 'name': 'Bash', 'input': {'command': 'pytest -q'}}]}},
    ]
    for row in rows:
        for event in parser.feed(json.dumps(row), audit=True):
            output(event)
    assert [event['tool_status'] for event in shown] == ['pending', 'running']
    assert len({event['call_id'] for event in shown}) == 1
    assert len(audited) == len(progress_calls) == 1
    assert audited[0]['detail'] == {'command': 'pytest -q'}


@pytest.mark.parametrize("field,value", [
    ("call_id", 7), ("call_id", ""), ("desc", ["x"]), ("added", -1), ("removed", True), ("lines", 2.5),
    ("ok", "yes"), ("ok", 1), ("exit_code", False), ("exit_code", "1"),
])
def test_a_badly_shaped_field_is_left_out(sink, field, value):
    seen = sink({"kind": "result", "text": "x", field: value})
    assert field not in seen["events"][0]


def test_long_ids_and_descriptions_are_capped(sink):
    seen = sink({"kind": "tool", "tool": "Bash", "call_id": "c" * 200, "desc": "d" * 500})
    (event,) = seen["events"]
    assert event["call_id"] == "1:" + "c" * 80 and event["desc"] == "d" * 120


def test_a_result_text_keeps_the_head_within_the_chunk_cap(sink):
    seen = sink({"kind": "result", "call_id": "c1", "ok": True, "text": "x" * 1000, "lines": 1})
    (event,) = seen["events"]
    assert event["text"] == "x" * OUTPUT_TAIL_CHARS


def test_live_block_ids_are_scoped_to_each_adapter_call_and_only_allowed_fields_cross_the_sink(sink):
    raw = {"kind": "think", "text": "Checking", "block_id": "native-1", "text_mode": "append", "block_done": False,
           "rawInput": {"private": "not for the UI"}, "detail": {"private": "not for the UI"}}
    first = sink(raw)["events"][0].copy()
    second = sink(raw)["events"][0]
    assert (first["block_id"], second["block_id"]) == ("1:native-1", "2:native-1")
    assert first["text_mode"] == "append" and first["block_done"] is False
    assert not {"rawInput", "detail"} & first.keys()


def test_a_split_snapshot_replaces_once_and_marks_only_its_last_piece_done(sink):
    text = "a" * OUTPUT_TAIL_CHARS + "b" * OUTPUT_TAIL_CHARS + "final"
    rows = sink({"kind": "say", "text": text, "block_id": "m1", "text_mode": "replace", "block_done": True})["events"]
    assert [row["text_mode"] for row in rows] == ["replace", "append", "append"]
    assert [row["block_done"] for row in rows] == [False, False, True]
    assert {row["block_id"] for row in rows} == {"1:m1"} and "".join(row["text"] for row in rows) == text


def test_live_tool_output_keeps_its_preview_bound_and_never_creates_an_audit_call(sink):
    seen = sink({"kind": "tool_output", "call_id": "c1", "text": "x" * 1000, "text_mode": "replace", "lines": 20})
    (event,) = seen["events"]
    assert event == {"event": "node_output", "node": "agent", "iteration": 2, "kind": "tool_output",
                     "call_id": "1:c1", "text": "x" * OUTPUT_TAIL_CHARS, "text_mode": "replace", "lines": 20}
    assert seen["audited"] == []


@pytest.mark.parametrize("field,value", [("block_id", 3), ("block_id", ""), ("block_done", 1), ("block_done", "yes"),
                                        ("text_mode", []), ("text_mode", "delete"), ("tool_status", {}), ("tool_status", "completed")])
def test_malformed_live_metadata_is_not_forwarded(sink, field, value):
    assert field not in sink({"kind": "say", "text": "ok", field: value})["events"][0]


def test_old_shaped_events_still_pass_unchanged(sink):
    seen = sink({"kind": "tool", "tool": "Read", "target": "notes.txt"})
    assert seen["events"] == [{"event": "node_output", "node": "agent", "iteration": 2, "kind": "tool",
                               "tool": "Read", "target": "notes.txt"}]


def test_the_cli_command_list_is_its_own_event_and_nothing_else(sink):
    names = ["compact", "/context", "", 3, None, "x" * 65, "y" * 64, "compact", "plugin:review"]
    seen = sink({"kind": "commands", "commands": names})
    assert seen["events"] == [{"event": "node_commands", "node": "agent", "iteration": 2,
                               "commands": ["compact", "context", "y" * 64, "plugin:review"]}]
    assert seen["progress"] == [] and seen["audited"] == [], "명령 목록은 출력이 아니다 — 진행 줄 · 감사에 안 간다"


def test_the_cli_command_list_is_capped(sink):
    seen = sink({"kind": "commands", "commands": [f"skill-{i}" for i in range(400)]})
    (event,) = seen["events"]
    assert event["commands"] == [f"skill-{i}" for i in range(300)]


def test_a_malformed_command_list_is_an_empty_list(sink):
    seen = sink({"kind": "commands", "commands": "compact"})
    assert seen["events"] == [{"event": "node_commands", "node": "agent", "iteration": 2, "commands": []}]
