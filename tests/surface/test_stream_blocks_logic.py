"""모델 누적 출력의 교체·토큰 이어붙임이 노드 패널과 사후 답 비교에서도 중복되지 않는다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
RUNNER = """
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const stream = await import(pathToFileURL(process.argv[2]).href)
const live = await import(pathToFileURL(process.argv[3]).href)
const calls = JSON.parse(readFileSync(process.argv[4], 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  if (name === 'stream') { const blocks = new Map(); return args.map((event) => stream.advanceStream(blocks, event)) }
  if (name === 'segments') { const out = []; for (const event of args) live.pushOutput(out, event); return out }
  return live[name](...args)
})))
"""


def read(tmp_path, *calls):
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node is required")
    runner = tmp_path / "streams.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "streams.json"
    data.write_text(json.dumps(calls), encoding="utf-8")
    result = subprocess.run([node, str(runner), str(LIB / "streamBlocks.js"), str(LIB / "liveState.js"), str(data)],
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def block(text, *, mode="replace", node="worker", iteration=1, kind="say", id="answer", **extra):
    return {"event": "node_output", "node": node, "iteration": iteration, "kind": kind,
            "block_id": id, "text_mode": mode, "text": text, **extra}


def test_prefix_snapshots_write_only_new_terminal_content_and_empty_final_appends_nothing(tmp_path):
    events = [block("one"), block("one two"), block("one two", block_done=True), block("", mode="append", block_done=True)]
    [updates] = read(tmp_path, ("stream", events))
    assert [row["delta"] for row in updates] == ["one", " two", "", ""]
    assert [row["replaced"] for row in updates] == [False] * 4
    assert [row["justDone"] for row in updates] == [False, False, True, False]


def test_nonprefix_revisions_are_explicit_and_update_the_single_node_segment(tmp_path):
    events = [block("first draft"), block("corrected answer")]
    updates, segments = read(tmp_path, ("stream", events), ("segments", events))
    assert updates[-1]["replaced"] is True and updates[-1]["delta"] == "corrected answer"
    assert len(segments) == 1 and segments[0]["text"] == "corrected answer"


def test_whitespace_and_newlines_survive_token_appends_and_late_append_after_done_is_ignored(tmp_path):
    events = [block("line 1\n", mode="append"), block("  line 2 ", mode="append", block_done=True), block("duplicate", mode="append")]
    [segments] = read(tmp_path, ("segments", events))
    assert [row["text"] for row in segments] == ["line 1\n  line 2 "]


def test_block_identity_is_scoped_to_node_iteration_and_content_kind(tmp_path):
    events = [block("one"), block("two", node="worker#2"), block("three", iteration=2), block("four", kind="think")]
    [segments] = read(tmp_path, ("segments", events))
    assert [row["text"] for row in segments] == ["one", "two", "three", "… thinking"]
    assert len({row["stream_key"] for row in segments}) == 4


def test_partial_say_and_final_text_share_the_same_answer_block(tmp_path):
    events = [block("partial"), block("final", kind="text", block_done=True)]
    [segments] = read(tmp_path, ("segments", events))
    assert len(segments) == 1 and segments[0]["text"] == "final"


def test_late_nonfinal_snapshot_cannot_replace_a_finished_block(tmp_path):
    events = [block("final", block_done=True), block("stale partial")]
    updates, segments = read(tmp_path, ("stream", events), ("segments", events))
    assert updates[-1]["text"] == "final" and updates[-1]["delta"] == "" and updates[-1]["replaced"] is False
    assert len(segments) == 1 and segments[0]["text"] == "final"


def test_server_scoping_of_a_maximum_length_source_id_remains_replaceable(tmp_path):
    events = [block("first", id="12:" + "x" * 80), block("final", id="12:" + "x" * 80, block_done=True)]
    [segments] = read(tmp_path, ("segments", events))
    assert len(segments) == 1 and segments[0]["text"] == "final"


def test_empty_block_end_markers_do_not_invent_thinking_output(tmp_path):
    events = [block("", mode="append", kind="think", block_done=True), block("late", mode="append", kind="think")]
    assert read(tmp_path, ("segments", events)) == [[]]


def test_legacy_deltas_remain_separate_from_replaceable_blocks(tmp_path):
    events = [block("draft"), {"kind": "say", "text": " old "}, block("final"),
              {"kind": "say", "text": "record"}, {"kind": "text", "text": "."}]
    [segments] = read(tmp_path, ("segments", events))
    assert [row["text"] for row in segments] == ["final", " old record."]


def test_recorded_answer_is_not_repeated_after_cumulative_streaming_finishes(tmp_path):
    events = [block("Hello"), block("Hello world"), block("Hello world", block_done=True),
              {"event": "node_end", "node": "worker", "iteration": 1, "output_preview": "Hello world"}]
    detail = {"node_executions": [{"node": "worker", "iteration": 1, "output_raw": "Hello world"}]}
    assert read(tmp_path, ("recordedNodeOutputs", [events, detail, "worker"])) == [[]]
    detail["node_executions"][0]["output_raw"] = "A different authoritative answer"
    [recorded] = read(tmp_path, ("recordedNodeOutputs", [events, detail, "worker"]))
    assert len(recorded) == 1 and recorded[0]["source"] == "record"


def test_tool_output_is_not_a_terminal_result_and_completion_reuses_its_preview(tmp_path):
    events = [block("pass", kind="tool_output", call_id="call"), block("pass\n", kind="tool_output", call_id="call")]
    [inflight] = read(tmp_path, ("segments", events))
    assert len(inflight) == 1 and inflight[0]["kind"] == "tool_output"
    events.append({"event": "node_output", "node": "worker", "iteration": 1, "kind": "result", "call_id": "call", "text": "", "ok": True})
    [finished] = read(tmp_path, ("segments", events))
    assert len(finished) == 1 and finished[0]["kind"] == "result" and finished[0]["text"] == "↳ pass"


def test_a_later_terminal_screen_replaces_its_snapshot_when_comparing_recorded_answers(tmp_path):
    events = [block("old screen", kind="pty"), block("final screen", kind="pty")]
    detail = {"node_executions": [{"node": "worker", "iteration": 1, "output_raw": "final screen"}]}
    assert read(tmp_path, ("recordedNodeOutputs", [events, detail, "worker"])) == [[]]
