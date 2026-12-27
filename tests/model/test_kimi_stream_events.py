"""Kimi Code 의 stream-json 한 줄 → 진행 조각들(D533) — 한 줄의 도구 호출을 전부 내고, `role: tool` 줄을 그 호출의 `result` 로 잇는다."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import availability
from backend.executor.adapters import kimi_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.kimi_cli import KimiCLIAdapter, stream_events

ENTRY = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/kimi-for-coding", "supports_session": False}


def call(ident, name, **args):
    return {"id": ident, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def events(row, *, audit=False):
    return stream_events(json.dumps(row), audit=audit)


def test_every_tool_call_of_a_line_comes_out_with_its_id():
    row = {"role": "assistant", "content": "", "tool_calls": [
        call("tool_a", "Read", path="notes.txt"), call("tool_b", "Edit", path="a.py", old="x", new="y"),
        call("tool_c", "Bash", command="pytest -q", description="Run the tests")]}
    assert events(row) == [
        {"kind": "tool", "tool": "Read", "target": "notes.txt", "call_id": "tool_a"},
        {"kind": "write", "tool": "Edit", "target": "a.py", "call_id": "tool_b"},
        {"kind": "tool", "tool": "Bash", "target": "pytest -q", "call_id": "tool_c", "desc": "Run the tests"},
    ]


def test_each_call_carries_only_its_own_audit_fields():
    row = {"role": "assistant", "tool_calls": [call("tool_a", "Bash", command="rm old.txt"), call("tool_b", "Read", path=".env")]}
    bash, read = events(row, audit=True)
    assert [a["action"]["command"] for a in bash["audit_actions"]] == ["rm old.txt"]
    assert [a["action"]["paths"] for a in read["audit_actions"]] == [[".env"]]


def test_a_tool_line_is_the_result_of_its_call():
    assert events({"role": "tool", "tool_call_id": "tool_b", "content": "Replaced 1 occurrence in a.py"}) == [
        {"kind": "result", "call_id": "tool_b", "text": "Replaced 1 occurrence in a.py", "lines": 1}]
    listed = events({"role": "tool", "tool_call_id": "tool_c", "content": [{"type": "text", "text": "3 passed"}]})
    assert listed == [{"kind": "result", "call_id": "tool_c", "text": "3 passed", "lines": 1}]


def test_text_and_thinking_come_before_the_calls_of_the_same_line():
    row = {"role": "assistant", "content": [{"type": "think", "text": "Check  the\nfile"},
                                            {"type": "text", "text": "Reading it now.\n"}],
           "tool_calls": [call("tool_a", "Read", path="notes.txt")]}
    assert [e["kind"] for e in events(row)] == ["think", "say", "tool"]
    assert events(row)[:2] == [{"kind": "think", "text": "Check  the\nfile"}, {"kind": "say", "text": "Reading it now.\n\n"}]


def test_thinking_reads_the_think_key_of_kimi_cli():
    """kimi-cli 의 생각 블록은 `{"type":"think","think":…}` 다(kosong 의 `ThinkPart`, D588) — 예전엔 `text` 만 읽어 버렸다."""
    row = {"role": "assistant", "content": [{"type": "think", "think": "Plan the edit", "encrypted": None},
                                            {"type": "text", "text": "Done."}]}
    assert events(row) == [{"kind": "think", "text": "Plan the edit"}, {"kind": "say", "text": "Done.\n\n"}]


def test_a_text_answer_keeps_its_lines():
    assert events({"role": "assistant", "content": "Done.\n\n- a\n- b"}) == [{"kind": "say", "text": "Done.\n\n- a\n- b\n\n"}]


@pytest.mark.parametrize("raw", ["not json", "[]", json.dumps({"role": "user", "content": "Q"}),
                                 json.dumps({"session_id": "s1"}), json.dumps({"role": "assistant", "content": "  "})])
def test_lines_without_a_new_fact_are_quiet(raw):
    assert stream_events(raw) == []


def test_unreadable_arguments_still_show_the_call():
    row = {"role": "assistant", "tool_calls": [{"id": "tool_z", "function": {"name": "Write", "arguments": "{\"path\": "}}, "junk"]}
    assert events(row) == [{"kind": "write", "tool": "Write", "target": "", "call_id": "tool_z"}]


async def test_a_watched_call_streams_calls_and_results(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    availability.clear_cache()
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: tmp_path / "home")
    rows = [{"role": "assistant", "tool_calls": [call("tool_a", "Read", path="notes.txt"), call("tool_b", "Read", path="b.txt")]},
            {"role": "tool", "tool_call_id": "tool_a", "content": "hello"},
            {"role": "tool", "tool_call_id": "tool_b", "content": "world"},
            {"role": "assistant", "content": [{"type": "text", "text": "PONG"}]}]
    stdout = "\n".join(json.dumps(r) for r in rows)

    async def run(args, **kw):
        for ln in stdout.splitlines():
            kw["on_line"](ln)
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", run)
    seen: list[dict] = []
    res = await KimiCLIAdapter(ENTRY).call("Q", {"id": "n"}, Path(tmp_path), on_progress=seen.append)
    assert res.ok and res.text == "PONG"
    assert [(e["kind"], e.get("call_id")) for e in seen] == [
        ("tool", "tool_a"), ("tool", "tool_b"), ("result", "tool_a"), ("result", "tool_b"), ("say", None)]
    assert all(e["node"] == "n" for e in seen)
