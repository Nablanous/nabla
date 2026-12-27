"""Claude Code 의 stream-json 한 줄 → 진행 조각들(D533) — 블록 순서대로 전부, 호출 id 로 결과를 잇고, `/` 명령의 줄을 읽는다.

`/context` · `/compact` 의 모양은 2026-10-30 에 이 PC 에서 잰 것이다(Claude Code 2.1.312, 상속 모드, 프롬프트는 stdin,
`-p --output-format stream-json --verbose`). 값은 그대로, 긴 표만 줄였다.
"""
from __future__ import annotations

import json
import time

import pytest

from backend.executor.adapters import claude_cli, progress
from backend.executor.adapters.claude_cli import COMPACTED_ANSWER, ClaudeCLIAdapter, ClaudeStreamProgress, stream_events
from backend.executor.adapters.cli_common import ProcResult

ENTRY = {"id": "claude-code", "command": "claude"}
SESSION = "5f0c1e3a-2b7d-4c8e-9a10-1b2c3d4e5f60"


def assistant(*blocks, model="claude-sonnet-5"):
    return {"type": "assistant", "message": {"model": model, "role": "assistant", "content": list(blocks)},
            "parent_tool_use_id": None, "session_id": SESSION}


def tool_results(*blocks):
    return {"type": "user", "message": {"role": "user", "content": list(blocks)}, "session_id": SESSION}


def final(text, **extra):
    return {"type": "result", "subtype": "success", "is_error": False, "result": text, "num_turns": 1,
            "usage": {"input_tokens": 0, "output_tokens": 0}, "session_id": SESSION, **extra}


def events(row, *, audit=False):
    return stream_events(json.dumps(row), audit=audit)


def partial(kind, *, parent=None, **fields):
    return {"type": "stream_event", "parent_tool_use_id": parent, "event": {"type": kind, **fields}}


def progress_events(parser, row, *, audit=False):
    return parser.feed(json.dumps(row), audit=audit)


def begin_block(parser, block, *, ident="msg-stream", parent=None, index=0):
    progress_events(parser, partial("message_start", parent=parent, message={"id": ident}))
    return progress_events(parser, partial("content_block_start", parent=parent, index=index, content_block=block))


def test_partial_thinking_updates_one_block_then_reconciles_the_complete_snapshot():
    parser = ClaudeStreamProgress()
    (start,) = begin_block(parser, {"type": "thinking", "thinking": ""})
    assert start["kind"] == "think" and start["text"] == "" and start["block_done"] is False
    first, = progress_events(parser, partial("content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": "Read "}))
    second, = progress_events(parser, partial("content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": "the file.\n\nThen edit."}))
    assert first["text"] == "Read " and second["text"] == "the file.\n\nThen edit."
    assert first["block_id"] == second["block_id"] == start["block_id"]
    assert second["text_mode"] == "append"
    stopped, = progress_events(parser, partial("content_block_stop", index=0))
    assert stopped["block_done"] is True and stopped["text"] == ""
    snapshot = assistant({"type": "thinking", "thinking": first["text"] + second["text"], "signature": "not-display-content"})
    snapshot["message"]["id"] = "msg-stream"
    assert progress_events(parser, snapshot) == []
    assert progress_events(parser, partial("content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": "Late data"})) == []


def test_a_final_snapshot_corrects_the_streamed_text_without_adding_a_second_answer():
    parser = ClaudeStreamProgress()
    start, = begin_block(parser, {"type": "text", "text": "Hello "})
    delta, = progress_events(parser, partial("content_block_delta", index=0, delta={"type": "text_delta", "text": "world"}))
    snapshot = assistant({"type": "text", "text": "Hello world!"})
    snapshot["message"]["id"] = "msg-stream"
    completed, = progress_events(parser, snapshot)
    assert start["kind"] == delta["kind"] == completed["kind"] == "say"
    assert start["block_id"] == delta["block_id"] == completed["block_id"]
    assert completed["text"] == "!\n\n" and completed["block_done"] is True
    assert progress_events(parser, snapshot) == []


def test_parallel_parent_streams_reusing_a_block_index_remain_separate():
    parser = ClaudeStreamProgress()
    a, = begin_block(parser, {"type": "thinking", "thinking": "Parent"}, ident="same-native-id")
    b, = begin_block(parser, {"type": "thinking", "thinking": "Child"}, ident="same-native-id", parent="tool-parent")
    updated, = progress_events(parser, partial("content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": " work"}))
    assert updated["text"] == " work" and updated["block_id"] == a["block_id"]
    assert a["block_id"] != b["block_id"] and len(a["block_id"]) <= 80


def test_a_subagents_lines_name_the_call_that_started_it():
    parser = ClaudeStreamProgress()
    task, = progress_events(parser, assistant({"type": "tool_use", "id": "toolu_task", "name": "Task", "input": {
        "description": "Find the loader", "prompt": "Look for load_config", "subagent_type": "Explore"}}))
    assert (task["agent"], task["desc"], task["target"]) == ("Explore", "Find the loader", "Look for load_config") and "parent_id" not in task
    inner = {**assistant({"type": "tool_use", "id": "toolu_grep", "name": "Grep", "input": {"pattern": "load_config"}}), "parent_tool_use_id": "toolu_task"}
    call, = progress_events(parser, inner)
    done, = progress_events(parser, {**tool_results({"type": "tool_result", "tool_use_id": "toolu_grep", "content": "a.py"}), "parent_tool_use_id": "toolu_task"})
    assert (call["parent_id"], done["parent_id"]) == ("toolu_task", "toolu_task") and "agent" not in call
    streamed, = begin_block(parser, {"type": "text", "text": "Looking"}, parent="toolu_task")
    assert streamed["parent_id"] == "toolu_task"


def test_partial_tool_metadata_pairs_with_one_rich_call_and_one_result():
    parser = ClaudeStreamProgress()
    pending, = begin_block(parser, {"type": "tool_use", "id": "tool-native", "name": "Bash", "input": {}})
    assert pending == {"kind": "tool", "tool": "Bash", "call_id": "tool-native", "tool_status": "pending", "_display_only": True}
    assert progress_events(parser, partial("content_block_delta", index=0,
        delta={"type": "input_json_delta", "partial_json": '{"command":"pytest -q"}'})) == []
    snapshot = assistant({"type": "tool_use", "id": "tool-native", "name": "Bash", "input": {"command": "pytest -q"}})
    snapshot["message"]["id"] = "msg-stream"
    running, = progress_events(parser, snapshot, audit=True)
    assert running["call_id"] == pending["call_id"] and running["target"] == "pytest -q" and running["tool_status"] == "running"
    assert running["detail"] == {"command": "pytest -q"}
    assert progress_events(parser, snapshot, audit=True) == []
    result, = progress_events(parser, tool_results({"type": "tool_result", "tool_use_id": "tool-native", "content": "Passed"}))
    assert result == {"kind": "result", "call_id": "tool-native", "ok": True, "text": "Passed", "lines": 1}


def test_partial_answer_is_not_cut_at_the_thought_limit_or_resent_on_every_delta():
    parser = ClaudeStreamProgress()
    body = 'x' * (progress.THOUGHT_CHARS + 1001)
    emitted = list(begin_block(parser, {'type': 'text', 'text': body[:1000]}))
    for offset in range(1000, len(body), 300):
        emitted.extend(progress_events(parser, partial('content_block_delta', index=0,
            delta={'type': 'text_delta', 'text': body[offset:offset + 300]})))
    row = assistant({'type': 'text', 'text': body})
    row['message']['id'] = 'msg-stream'
    emitted.extend(progress_events(parser, row))
    assert all(item['text_mode'] == 'append' for item in emitted)
    assert ''.join(item['text'] for item in emitted) == body + '\n\n'
    assert emitted[-1]['block_done'] is True


def test_individual_block_snapshots_under_one_native_message_keep_their_streamed_rows():
    parser = ClaudeStreamProgress()
    thought, = begin_block(parser, {"type": "thinking", "thinking": "Read first."})
    progress_events(parser, partial("content_block_stop", index=0))
    text, = progress_events(parser, partial("content_block_start", index=1,
        content_block={"type": "text", "text": "A partial answer"}))
    progress_events(parser, partial("content_block_stop", index=1))
    def snapshot(block, uuid):
        row = assistant(block)
        row["message"]["id"] = "msg-stream"
        row["uuid"] = uuid
        return row
    first = snapshot({"type": "thinking", "thinking": "Read first."}, "snapshot-thought")
    assert progress_events(parser, first) == []
    second = snapshot({"type": "text", "text": "The complete answer."}, "snapshot-text")
    corrected, = progress_events(parser, second)
    assert corrected["kind"] == "say" and corrected["text"] == "The complete answer.\n\n"
    assert corrected["block_id"] == text["block_id"] != thought["block_id"]
    assert progress_events(parser, first) == progress_events(parser, second) == []


def test_multiple_text_blocks_reconcile_in_the_native_block_order():
    parser = ClaudeStreamProgress()
    first, = begin_block(parser, {"type": "text", "text": "First"})
    progress_events(parser, partial("content_block_stop", index=0))
    second, = progress_events(parser, partial("content_block_start", index=1,
        content_block={"type": "text", "text": "Second"}))
    progress_events(parser, partial("content_block_stop", index=1))
    for index, (before, expected) in enumerate(((first, "First corrected"), (second, "Second corrected"))):
        row = assistant({"type": "text", "text": expected})
        row["message"]["id"], row["uuid"] = "msg-stream", f"snapshot-{index}"
        after, = progress_events(parser, row)
        assert after["block_id"] == before["block_id"] and after["text"] == expected + "\n\n"


def test_redacted_thinking_and_signatures_never_turn_into_display_text():
    parser = ClaudeStreamProgress()
    begin_block(parser, {"type": "redacted_thinking", "data": "private-payload"})
    assert progress_events(parser, partial("content_block_delta", index=0,
        delta={"type": "signature_delta", "signature": "private-signature"})) == []
    assert progress_events(parser, partial("content_block_delta", index=0,
        delta={"type": "thinking_delta", "thinking": "private-payload"})) == []
    marker, = progress_events(parser, partial("content_block_stop", index=0))
    assert marker["text"] == ""


def test_a_sensitive_value_split_across_partial_blocks_is_never_published():
    sensitive = "synthetic-invocation-private-value"
    for kind, field in (("thinking", "thinking"), ("text", "text")):
        for split in range(1, len(sensitive)):
            parser = ClaudeStreamProgress([sensitive])
            begin_block(parser, {"type": kind, field: ""})
            before, = progress_events(parser, partial("content_block_delta", index=0,
                delta={"type": field + "_delta", field: "Before: " + sensitive[:split]}))
            after, = progress_events(parser, partial("content_block_delta", index=0,
                delta={"type": field + "_delta", field: sensitive[split:] + " after."}))
            assert before["text"] == "Before: " and after["text"] == "<secret> after."
            assert sensitive not in json.dumps([before, after])


def test_malformed_partial_frames_are_quiet_and_legacy_messages_still_work():
    parser = ClaudeStreamProgress()
    for row in ({"type": "stream_event", "event": []}, partial("content_block_delta", index=0),
                {"type": "assistant", "message": {"id": [], "content": []}}):
        assert progress_events(parser, row) == []
    ordinary = assistant({"type": "text", "text": "Old CLI"})
    assert progress_events(parser, ordinary) == events(ordinary)


def test_a_terminal_result_closes_a_partial_block_without_revealing_its_withheld_tail():
    sensitive = "synthetic-invocation-private-value"
    parser = ClaudeStreamProgress([sensitive])
    begin_block(parser, {"type": "thinking", "thinking": "Check: " + sensitive[:12]})
    closed, = progress_events(parser, final("Done"))
    assert closed["block_done"] is True and closed["text"] == "<secret>"
    assert progress_events(parser, final("Done")) == []


# ── assistant 줄 ─────────────────────────────────────────────────────────
def test_every_block_of_a_line_comes_out_in_order():
    row = assistant({"type": "thinking", "thinking": "Read it,\n  then  fix."},
                    {"type": "text", "text": "I'll read the file first.\n\n- then edit it\n"},
                    {"type": "tool_use", "id": "toolu_01", "name": "Read", "input": {"file_path": "src/app.py"}},
                    {"type": "tool_use", "id": "toolu_02", "name": "Bash",
                     "input": {"command": "pytest -q", "description": "Run the  tests"}})
    assert events(row) == [
        # 생각 블록은 전부 — 줄 끝 공백만 걷고 줄바꿈은 지킨다(D588). 화면 · TUI 가 한 줄로 펴 발췌를 그린다
        {"kind": "think", "text": "Read it,\n  then  fix."},
        {"kind": "say", "text": "I'll read the file first.\n\n- then edit it\n\n"},
        {"kind": "tool", "tool": "Read", "target": "src/app.py", "call_id": "toolu_01"},
        {"kind": "tool", "tool": "Bash", "target": "pytest -q", "call_id": "toolu_02", "desc": "Run the tests"},
    ]


def test_a_long_text_block_is_not_cut():
    text = "# Plan\n\n" + "A long paragraph. " * 100
    (say,) = events(assistant({"type": "text", "text": text}))
    assert say == {"kind": "say", "text": text.rstrip() + "\n\n"}


def test_blank_blocks_are_not_events():
    assert events(assistant({"type": "text", "text": "  \n"}, "noise")) == []


def test_thinking_without_text_is_a_marker_so_its_time_shows():
    """Claude 5 계열은 생각 글을 기본으로 생략한다(빈 `thinking` + `signature`) — 버리지 않고 글 없는 표지로 낸다(D588)."""
    omitted = {"type": "thinking", "thinking": "", "signature": "EqQBCkgIBxABGAIqQ"}
    assert events(assistant(omitted)) == [{"kind": "think", "text": ""}]
    assert events(assistant({"type": "redacted_thinking", "data": "EmwKAhgBEgy3va"})) == [{"kind": "think", "text": ""}]


def test_a_long_thought_is_kept_up_to_the_thought_cap():
    text = "Step one.\n\n\n\n" + "x" * (progress.THOUGHT_CHARS + 50)
    (think,) = events(assistant({"type": "thinking", "thinking": text}))
    assert think["text"].startswith("Step one.\n\nx") and think["text"].endswith("…")
    assert len(think["text"]) == progress.THOUGHT_CHARS


@pytest.mark.parametrize("name,args,counts", [
    ("Edit", {"file_path": "a.py", "old_string": "x = 1\ny = 2\n", "new_string": "x = 1\ny = 3\nz = 4\n"}, (2, 1)),
    ("MultiEdit", {"file_path": "a.py", "edits": [{"old_string": "a", "new_string": "b"},
                                                  {"old_string": "c\nd", "new_string": ""}]}, (1, 3)),
    ("Write", {"file_path": "new.md", "content": "# Title\n\nBody\n"}, (3, 0)),
])
def test_edits_carry_the_lines_they_change(name, args, counts):
    (event,) = events(assistant({"type": "tool_use", "id": "toolu_09", "name": name, "input": args}))
    assert event["kind"] == "write" and (event["added"], event["removed"]) == counts


def test_identical_lines_around_an_edit_are_counted_without_comparing_them():
    # Codex 1차 리뷰의 재현 — 같은 줄 6,000개 뒤에 한 줄을 더한 Edit 가 줄 수를 세느라 스트림 콜백(이벤트 루프)을 약 3초 막았다
    started = time.perf_counter()
    (event,) = events(assistant({"type": "tool_use", "id": "toolu_11", "name": "Edit",
                                 "input": {"file_path": "a.txt", "old_string": "x\n" * 6000, "new_string": "x\n" * 6001}}))
    assert (event["added"], event["removed"]) == (1, 0)
    assert time.perf_counter() - started < 1.0


def test_an_edit_whose_changed_middle_is_too_large_to_compare_has_no_counts():
    old = "\n".join(f"old {n}" for n in range(300))
    new = "\n".join(f"new {n}" for n in range(300))
    assert 300 * 300 > progress.LINE_DIFF_BUDGET
    (event,) = events(assistant({"type": "tool_use", "id": "toolu_12", "name": "Edit",
                                 "input": {"file_path": "a.txt", "old_string": old, "new_string": new}}))
    assert event["kind"] == "write" and "added" not in event and "removed" not in event


def test_an_edit_without_countable_arguments_has_no_counts():
    (event,) = events(assistant({"type": "tool_use", "id": "toolu_10", "name": "NotebookEdit",
                                 "input": {"notebook_path": "a.ipynb", "new_source": "x"}}))
    assert event["kind"] == "write" and "added" not in event and "removed" not in event


def test_each_tool_event_carries_only_its_own_audit_fields():
    row = assistant({"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "rm old.txt"}},
                    {"type": "tool_use", "id": "toolu_2", "name": "Read", "input": {"file_path": ".env"}})
    bash, read = events(row, audit=True)
    assert [a["action"]["command"] for a in bash["audit_actions"]] == ["rm old.txt"]
    assert bash["action"]["tool"] == "Bash" and bash["detail"] == {"command": "rm old.txt"}
    assert [a["action"]["paths"] for a in read["audit_actions"]] == [[".env"]]
    assert all(not ({"detail", "action", "audit_actions"} & set(e)) for e in events(row)), "화면용 조각에는 감사 칸이 없다"


# ── user 줄 — 도구 결과 ────────────────────────────────────────────────────
def test_tool_results_pair_with_their_calls():
    output = "\n".join(f"{n:>4}→line {n}" for n in range(1, 31))
    row = tool_results({"type": "tool_result", "tool_use_id": "toolu_01", "content": output},
                       {"type": "tool_result", "tool_use_id": "toolu_02", "is_error": True,
                        "content": [{"type": "text", "text": "Exit code 1\nFAILED test_app.py"}, {"type": "image", "source": {}}]})
    read, bash = events(row)
    assert read == {"kind": "result", "call_id": "toolu_01", "ok": True,
                    "text": "\n".join(output.splitlines()[:12]), "lines": 30}
    assert bash == {"kind": "result", "call_id": "toolu_02", "ok": False,
                    "text": "Exit code 1\nFAILED test_app.py\n[image]", "lines": 3}


def _agent_result(answer, field="tool_use_result", **done):
    return {**tool_results({"type": "tool_result", "tool_use_id": "toolu_task", "content": [{"type": "text", "text": answer}, {"type": "text", "text": "agentId: a1\n<usage>total_tokens: 9</usage>"}]}),
            field: {"agentId": "a1", "status": "completed", "content": [{"type": "text", "text": answer}], **done}}


@pytest.mark.parametrize("field", ["tool_use_result", "toolUseResult"])
def test_a_subagent_is_kept_whole_what_it_was_asked_and_what_it_answered(field):
    asked, answer = "Look for load_config.\n" + "x" * 900, "\n".join(f"line {i}" for i in range(40))
    (task,) = events(assistant({"type": "tool_use", "id": "toolu_task", "name": "Agent", "input": {"description": "Find it", "prompt": asked}}))
    assert task["task"] == asked and len(task["target"]) == progress.TARGET_CHARS
    (done,) = events(_agent_result(answer, field))
    assert (done["text"], done["lines"], done["ok"], done["_whole"]) == (answer, 40, True, True), "꼬리의 id · 토큰 셈은 답이 아니다"
    (long,) = events(_agent_result("y" * 20_000, field))
    assert len(long["text"]) == progress.AGENT_CHARS


def test_a_subagent_left_running_ends_when_its_notice_comes():
    assert events(_agent_result("Async agent launched successfully.", status="async_launched")) == []
    notice = {"type": "system", "subtype": "task_notification", "task_id": "a1", "tool_use_id": "toolu_task", "status": "failed", "summary": "Agent stopped"}
    assert events(notice) == [{"kind": "result", "call_id": "toolu_task", "ok": False, "text": "Agent stopped", "lines": 1}]
    assert events({**notice, "tool_use_id": None}) == []


def test_a_user_line_without_tool_results_is_quiet():
    assert events({"type": "user", "message": {"role": "user", "content": "plain prompt echo"}}) == []
    assert events(tool_results({"type": "text", "text": "a user message"})) == []


# ── system 줄 — `/` 명령 ───────────────────────────────────────────────────
def test_init_lists_the_sessions_slash_commands():
    init = {"type": "system", "subtype": "init", "session_id": SESSION, "model": "claude-sonnet-5",
            "slash_commands": ["compact", "context", "usage", "code-review", "my-skill"],
            "terminal_slash_commands": ["clear", "vim"]}
    assert events(init) == [{"kind": "commands", "commands": ["compact", "context", "usage", "code-review", "my-skill"]}]


@pytest.mark.parametrize("row", [
    {"type": "system", "subtype": "hook_started", "hook_name": "SessionStart:startup"},
    {"type": "system", "subtype": "hook_response", "hook_name": "SessionStart:startup", "outcome": "success"},
    {"type": "system", "subtype": "init", "session_id": SESSION},
    {"type": "system", "subtype": "status", "status": None, "compact_result": "failed",
     "compact_error": "Not enough messages to compact."},
    final("done"),
])
def test_lines_that_say_nothing_new_are_quiet(row):
    assert events(row) == []


def test_compaction_is_shown_while_it_runs_and_when_it_lands():
    assert events({"type": "system", "subtype": "status", "status": "compacting", "session_id": SESSION}) == [
        {"kind": "status", "text": "Compacting the conversation…"}]
    boundary = {"type": "system", "subtype": "compact_boundary", "session_id": SESSION,
                "compact_metadata": {"trigger": "manual", "pre_tokens": 48213}}
    assert events(boundary) == [{"kind": "status", "text": "Compacted the conversation · 48,213 tokens before"}]
    assert events({**boundary, "compact_metadata": {"trigger": "manual"}}) == [
        {"kind": "status", "text": "Compacted the conversation"}]


# ── 한 턴 — 실측 스트림 ────────────────────────────────────────────────────
CONTEXT_TABLE = "## Context Usage\n\n**Model:** claude-sonnet-5  \n**Tokens:** 21.4k / 200k (11%)\n\n| Category | Tokens |\n|---|---|"
CONTEXT_STREAM = [
    {"type": "system", "subtype": "hook_started", "hook_name": "SessionStart:startup", "session_id": SESSION},
    {"type": "system", "subtype": "hook_response", "hook_name": "SessionStart:startup", "outcome": "success",
     "session_id": SESSION},
    {"type": "system", "subtype": "init", "session_id": SESSION, "slash_commands": ["compact", "context", "usage"],
     "terminal_slash_commands": ["clear"]},
    assistant({"type": "text", "text": CONTEXT_TABLE}, model="<synthetic>"),
    final(CONTEXT_TABLE, num_turns=0),
]
COMPACT_NOTHING_STREAM = [
    {"type": "system", "subtype": "init", "session_id": SESSION, "slash_commands": ["compact"]},
    {"type": "system", "subtype": "status", "status": "compacting", "session_id": SESSION},
    {"type": "system", "subtype": "status", "status": None, "compact_result": "failed",
     "compact_error": "Not enough messages to compact.", "session_id": SESSION},
    assistant({"type": "text", "text": "Not enough messages to compact."}, model="<synthetic>"),
    final("Not enough messages to compact.", num_turns=0),
]


async def _turn(monkeypatch, tmp_path, rows, **node):
    seen: list[dict] = []
    stdout = "\n".join(json.dumps(r) for r in rows) + "\n"

    async def run(args, **kw):
        assert "--include-partial-messages" in args
        for line in stdout.splitlines():
            kw["on_line"](line)
        return ProcResult(0, stdout, "", 0.2)

    monkeypatch.setattr(claude_cli, "run_cli", run)
    res = await ClaudeCLIAdapter(ENTRY).call("/context", {"id": "agent", "harness_mode": "inherit", **node}, tmp_path,
                                             artifacts_dir=tmp_path / "artifacts", on_progress=seen.append)
    return res, [{k: v for k, v in e.items() if k != "node"} for e in seen]


async def test_a_partial_cli_turn_reconciles_its_final_message_before_the_result(monkeypatch, tmp_path):
    snapshot = assistant({"type": "text", "text": "Hello world!"})
    snapshot["message"]["id"] = "msg-stream"
    rows = [partial("message_start", message={"id": "msg-stream"}),
            partial("content_block_start", index=0, content_block={"type": "text", "text": ""}),
            partial("content_block_delta", index=0, delta={"type": "text_delta", "text": "Hello "}),
            partial("content_block_delta", index=0, delta={"type": "text_delta", "text": "world!"}),
            partial("content_block_stop", index=0), snapshot, final("Hello world!")]
    res, seen = await _turn(monkeypatch, tmp_path, rows)
    assert res.ok and res.text == "Hello world!"
    assert [event["text"] for event in seen] == ["", "Hello ", "world!", "\n\n"]
    assert all(event["text_mode"] == "append" for event in seen)
    assert ''.join(event['text'] for event in seen) == res.text + '\n\n'
    assert len({event["block_id"] for event in seen}) == 1 and seen[-1]["block_done"] is True


async def test_a_local_command_answer_streams_as_text(monkeypatch, tmp_path):
    res, seen = await _turn(monkeypatch, tmp_path, CONTEXT_STREAM)
    assert seen == [{"kind": "commands", "commands": ["compact", "context", "usage"]},
                    {"kind": "say", "text": CONTEXT_TABLE + "\n\n"}]
    assert res.ok and res.text == CONTEXT_TABLE


async def test_a_compaction_with_nothing_to_compact_reports_why(monkeypatch, tmp_path):
    res, seen = await _turn(monkeypatch, tmp_path, COMPACT_NOTHING_STREAM)
    assert seen == [{"kind": "commands", "commands": ["compact"]},
                    {"kind": "status", "text": "Compacting the conversation…"},
                    {"kind": "say", "text": "Not enough messages to compact.\n\n"}]
    assert res.ok and res.text == "Not enough messages to compact."


# ── 답 읽기 — 빈 결과 글 ───────────────────────────────────────────────────
def _parse(rows, returncode=0):
    stdout = "\n".join(json.dumps(r) for r in rows) + "\n"
    return ClaudeCLIAdapter(ENTRY)._parse(ProcResult(returncode, stdout, "", 0.1), None, streaming=True)


BOUNDARY = {"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "manual", "pre_tokens": 9000}}


def test_a_compaction_that_ran_is_an_answer_even_with_empty_result_text():
    res = _parse([BOUNDARY, final("")])
    assert res.ok and res.text == COMPACTED_ANSWER == "Compacted the conversation."


def test_an_empty_result_without_a_compaction_is_still_a_failure():
    res = _parse([assistant({"type": "text", "text": "compact_boundary"}), final("")])
    assert not res.ok and res.error == "No response returned. Try again." and res.raw_error == "claude: empty response"


def test_an_error_result_stays_an_error_after_a_compaction():
    res = _parse([BOUNDARY, final("", is_error=True, subtype="error_during_execution")])
    assert not res.ok and res.error == "Claude failed. Try again." and res.raw_error == "claude error (error_during_execution)"


def test_a_stream_without_a_result_is_not_rescued_by_a_compaction():
    res = _parse([BOUNDARY])
    assert not res.ok and res.error == "No response returned. Try again." and res.raw_error == "claude: the stream ended without a result"
