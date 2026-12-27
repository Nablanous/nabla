"""Codex 의 `exec --json` 한 줄 → 진행 조각들(D533) — 호출은 `item.started` 에서, 끝은 같은 항목의 `item.completed` 가 `result` 로 낸다.

항목의 모양은 `codex-rs` 의 exec 이벤트 정의(command_execution · file_change · mcp_tool_call · web_search · todo_list)를 따른다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor.adapters.codex_cli import _ProgressStream, stream_events


def line(kind: str, item_type: str, **fields) -> str:
    return json.dumps({"type": kind, "item": {"type": item_type, **fields}})


def test_a_shell_command_pairs_with_its_exit_code_and_output_head():
    started = stream_events(line("item.started", "command_execution", id="item_1", command="pytest -q",
                                 aggregated_output="", exit_code=None, status="in_progress"))
    assert started == [{"kind": "tool", "tool": "shell", "target": "pytest -q", "call_id": "item_1"}]
    output = "\n".join(f"test_{n} PASSED" for n in range(20))
    done = stream_events(line("item.completed", "command_execution", id="item_1", command="pytest -q",
                              aggregated_output=output, exit_code=0, status="completed"))
    assert done == [{"kind": "result", "call_id": "item_1", "ok": True, "exit_code": 0,
                     "text": "\n".join(output.splitlines()[:12]), "lines": 20}]


def test_a_failing_command_is_not_ok():
    (done,) = stream_events(line("item.completed", "command_execution", id="item_2", command="false",
                                 aggregated_output="boom\n", exit_code=2, status="failed"))
    assert done == {"kind": "result", "call_id": "item_2", "ok": False, "exit_code": 2, "text": "boom", "lines": 1}


def test_a_command_without_an_exit_code_reads_its_status():
    (declined,) = stream_events(line("item.completed", "command_execution", id="item_3", command="git push",
                                     aggregated_output="", exit_code=None, status="declined"))
    assert declined["ok"] is False and "exit_code" not in declined
    (finished,) = stream_events(line("item.completed", "command_execution", id="item_4", command="ls", status="completed"))
    assert finished == {"kind": "result", "call_id": "item_4", "ok": True}


def test_a_file_change_shows_on_every_update_and_ends_with_a_result():
    changes = [{"path": "src/a.py", "kind": "update"}, {"path": "src/b.py", "kind": "add"}]
    started = stream_events(line("item.started", "file_change", id="item_5", changes=changes, status="in_progress"))
    assert started == [{"kind": "write", "tool": "patch", "target": "src/a.py, src/b.py", "call_id": "item_5"}]
    done = stream_events(line("item.completed", "file_change", id="item_5", changes=changes, status="completed"))
    assert done == [{"kind": "write", "tool": "patch", "target": "src/a.py, src/b.py", "call_id": "item_5"},
                    {"kind": "result", "call_id": "item_5", "ok": True}]
    failed = stream_events(line("item.completed", "file_change", id="item_6", changes=changes, status="failed",
                                error={"message": "patch rejected"}))
    assert failed[-1] == {"kind": "result", "call_id": "item_6", "ok": False, "text": "patch rejected", "lines": 1}


def test_an_mcp_call_result_carries_its_text():
    started = stream_events(line("item.started", "mcp_tool_call", id="item_7", server="docs", tool="search",
                                 arguments={"q": "nabla"}, status="in_progress"))
    assert started == [{"kind": "tool", "tool": "docs.search", "target": "", "call_id": "item_7"}]
    ok = stream_events(line("item.completed", "mcp_tool_call", id="item_7", server="docs", tool="search", status="completed",
                            result={"content": [{"type": "text", "text": "Found 2 pages"}, {"type": "image", "data": "…"}]}))
    assert ok == [{"kind": "result", "call_id": "item_7", "ok": True, "text": "Found 2 pages\n[image]", "lines": 2}]
    failed = stream_events(line("item.completed", "mcp_tool_call", id="item_8", server="docs", tool="search", status="failed",
                                error={"message": "server not reachable"}))
    assert failed == [{"kind": "result", "call_id": "item_8", "ok": False, "text": "server not reachable", "lines": 1}]


def test_a_web_search_ends_with_a_result():
    assert stream_events(line("item.completed", "web_search", id="item_9", query="nabla")) == [
        {"kind": "result", "call_id": "item_9", "ok": True}]


def test_a_plan_is_a_checklist_result_that_updates():
    items = [{"text": "Read the notes", "completed": True}, {"text": "Write the report", "completed": False}]
    started = stream_events(line("item.started", "todo_list", id="item_10", items=items))
    assert started == [{"kind": "tool", "tool": "update_plan", "target": "", "call_id": "item_10"},
                       {"kind": "result", "call_id": "item_10", "text": "✔ Read the notes\n□ Write the report", "lines": 2}]
    items[1]["completed"] = True
    assert stream_events(line("item.updated", "todo_list", id="item_10", items=items)) == [
        {"kind": "result", "call_id": "item_10", "text": "✔ Read the notes\n✔ Write the report", "lines": 2}]


def test_reasoning_and_messages_keep_their_shapes():
    assert stream_events(line("item.completed", "reasoning", id="r1", text="Look  at\nthe tests")) == [
        {"kind": "think", "text": "Look  at\nthe tests"}]   # 요약 블록 전부 — 줄바꿈을 지킨다(D588)
    assert stream_events(line("item.completed", "agent_message", id="m1", text="Done.\n\n- a\n- b")) == [
        {"kind": "say", "text": "Done.\n\n- a\n- b\n\n"}]
    assert stream_events(line("item.started", "agent_message", id="m1", text="")) == []


@pytest.mark.parametrize("raw", [
    line("item.updated", "command_execution", id="item_1", command="ls", aggregated_output="a\n"),
    line("item.completed", "error", id="e1", message="reconnecting"),
    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1}}),
    "not json",
])
def test_lines_without_a_new_fact_are_quiet(raw):
    assert stream_events(raw) == []


def test_only_the_call_carries_audit_fields():
    (call,) = stream_events(line("item.started", "command_execution", id="item_1", command="rm old.txt"), audit=True)
    assert call["action"] == {"source": "codex", "tool": "shell", "command": "rm old.txt"}
    (done,) = stream_events(line("item.completed", "command_execution", id="item_1", command="rm old.txt",
                                 exit_code=0, aggregated_output=""), audit=True)
    assert not ({"detail", "action", "audit_actions"} & set(done)), "결과는 감사 대상이 아니다 — 호출 한 번에 감사 한 줄"


@pytest.mark.parametrize("item_type,kind", [("reasoning", "think"), ("agent_message", "say")])
def test_live_blocks_arrive_before_completion_without_repeating_the_final_snapshot(item_type, kind):
    stream = _ProgressStream()
    started = stream.feed(line("item.started", item_type, id="text-1", text=""))
    first = stream.feed(line("item.updated", item_type, id="text-1", text="Check  one\n"))
    second = stream.feed(line("item.updated", item_type, id="text-1", text="Check  one\nand two"))
    final = stream.feed(line("item.completed", item_type, id="text-1", text="Check  one\nand two"))
    assert started == [{"kind": kind, "text": "", "block_id": "text-1", "text_mode": "append", "block_done": False}]
    assert first[0]["text"] == "Check  one\n" and first[0]["block_done"] is False
    assert second[0]["text"] == "and two" and second[0]["text_mode"] == "append"
    assert final[0]["text"] == "" and final[0]["block_done"] is True
    assert "".join(e["text"] for e in started + first + second + final) == "Check  one\nand two"
    assert stream.feed(line("item.completed", item_type, id="text-1", text="Check  one\nand two")) == []
    assert stream.feed(line("item.updated", item_type, id="text-1", text="late old update")) == []


def test_a_revised_native_snapshot_replaces_only_its_own_block():
    stream = _ProgressStream()
    stream.feed(line("item.updated", "reasoning", id="reason-1", text="An earlier summary"))
    (revised,) = stream.feed(line("item.updated", "reasoning", id="reason-1", text="A corrected summary"))
    assert revised["text_mode"] == "replace" and revised["text"] == "A corrected summary" and revised["block_id"] == "reason-1"
    (other,) = stream.feed(line("item.completed", "reasoning", id="reason-2", text="A separate block"))
    assert other["text_mode"] == "append" and other["block_id"] == "reason-2"


def test_live_command_output_does_not_finish_or_audit_the_running_call():
    stream = _ProgressStream()
    (call,) = stream.feed(line("item.started", "command_execution", id="cmd-1", command="pytest -q"), audit=True)
    assert call["tool_status"] == "running" and call["action"]["command"] == "pytest -q"
    (output,) = stream.feed(line("item.updated", "command_execution", id="cmd-1", aggregated_output="first\n"), audit=True)
    assert output == {"kind": "tool_output", "call_id": "cmd-1", "text": "first", "lines": 1, "text_mode": "replace"}
    assert stream.feed(line("item.updated", "command_execution", id="cmd-1", aggregated_output="first\n")) == []
    assert stream.feed(line("item.started", "command_execution", id="cmd-1", command="pytest -q"), audit=True) == []
    (done,) = stream.feed(line("item.completed", "command_execution", id="cmd-1", aggregated_output="first\nsecond", exit_code=0,
                               status="completed"), audit=True)
    assert done == {"kind": "result", "call_id": "cmd-1", "ok": True, "exit_code": 0, "text": "first\nsecond", "lines": 2}
    assert not {"detail", "action", "audit_actions"} & output.keys()
    assert stream.feed(line("item.updated", "command_execution", id="cmd-1", aggregated_output="stale")) == []
    assert stream.feed(line("item.completed", "command_execution", id="cmd-1", aggregated_output="first\nsecond", exit_code=0,
                            status="completed")) == []


@pytest.mark.parametrize("item_type", ["reasoning", "agent_message"])
def test_live_snapshots_withhold_split_known_credentials(item_type):
    secret = "fixture-memory-sensitive"
    stream = _ProgressStream((secret,))
    prefix = secret[:12]
    first = stream.feed(line("item.updated", item_type, id="safe", text="Checking " + prefix))
    assert first[0]["text"] == "Checking "
    final = stream.feed(line("item.completed", item_type, id="safe", text="Checking " + secret + " safely"))
    assert "".join(e["text"] for e in first + final) == "Checking <secret> safely"
    assert all(prefix not in e["text"] for e in first + final)


def test_a_progress_stream_keeps_legacy_shape_when_the_native_item_has_no_id():
    raw = line("item.completed", "agent_message", text="legacy text")
    assert _ProgressStream().feed(raw) == stream_events(raw)
