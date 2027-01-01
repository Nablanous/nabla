"""AGY 진행 표시와 최종 결과의 경계를 검증한다. 실 CLI/계정은 읽지 않는다."""
import json

import pytest

from backend.executor.adapters import antigravity_cli as agy
from backend.executor.adapters.cli_common import ProcResult


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    monkeypatch.setattr(agy, "isolated_antigravity_home", lambda **kw: tmp_path)
    return agy.AntigravityCLIAdapter({"id": "antigravity", "command": "agy"})


def step(kind="agent_response", **fields):
    return {"event": "step_update", "step_update": {"step_index": 3, "step_type": kind, **fields}}


async def test_progress_arrives_before_exit_with_lossless_final_usage(adapter, tmp_path, monkeypatch):
    progress = []
    answer = "안녕하세요\n" + "결과 " * 300
    events = [{"event": "init", "init": {}},
              step(state="ACTIVE", text_delta="안녕하세요"),
              step(state="DONE", text_delta=answer[len("안녕하세요"):], usage={"total_tokens": 80}),
              step(state="DONE", usage={"total_tokens": 90}),
              {"event": "result", "result": {"status": "SUCCESS", "response": answer,
                "conversation_id": "session-1", "usage": {"input_tokens": 100, "output_tokens": 30,
                    "thinking_tokens": 10, "cache_read_tokens": 80, "total_tokens": 130}}}]

    async def run(args, **kw):
        assert args[args.index("--output-format") + 1] == "stream-json"
        assert kw["timeout"] == 42
        assert args[args.index("--print-timeout") + 1] == "72s"
        for event in events:
            kw["on_line"](json.dumps(event))
        kw["on_stderr_line"]("\x1b[33mWaiting for network\x1b[0m")
        assert progress[0]["kind"] == "status"
        assert "".join(p["text"] for p in progress if p["kind"] == "say") == answer
        return ProcResult(0, "\n".join(map(json.dumps, events)), "", .1)

    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("질문", {"id": "research"}, tmp_path, timeout=42, on_progress=progress.append)
    assert result.ok and result.text == answer.strip()
    assert result.session_token == "session-1"
    assert result.tokens == {"input": 100, "output": 30, "total": 130, "cached": 80, "reasoning": 10}
    assert not result.tokens_estimated
    assert len([p for p in progress if p["kind"] == "say"]) == 2
    assert progress[-1] == {"kind": "status", "text": "Waiting for network"}


def test_tool_progress_deduplicates_transitions_and_reports_failure():
    progress = []
    stream = agy._ProgressStream(progress.append)
    tool = step("tool", state="ACTIVE", tool_name="read_url_content",
                tool_info={"parameters": {"Url": "https://example.com"}})
    stream.line(json.dumps(tool))
    tool["step_update"].update(state="DONE", tool_info={"error": {"message": "HTTP 404"}})
    stream.line(json.dumps(tool))
    stream.line(json.dumps(tool))
    shown = [{k: v for k, v in ev.items() if k not in {"detail", "action"}} for ev in progress]
    # 단계 번호가 호출 id 다(D533) — 실패 사유는 그 호출의 결과 글이다
    assert shown == [{"kind": "tool", "tool": "read_url_content", "target": "https://example.com", "call_id": "3", "tool_status": "running"},
                     {"kind": "result", "call_id": "3", "ok": False, "text": "HTTP 404", "lines": 1}]
    assert progress[0]["detail"] == {"Url": "https://example.com"}
    stream.line(json.dumps(step("tool", step_index=4, state="DONE", tool_name="write_to_file",
                                tool_info={"parameters": {"TargetFile": "report.md"}})))
    assert [{k: v for k, v in ev.items() if k not in {"detail", "action"}} for ev in progress[-2:]] == [
        {"kind": "write", "tool": "write_to_file", "target": "report.md", "call_id": "4"},
        {"kind": "result", "call_id": "4", "ok": True}]
    assert progress[-2]["detail"] == {"TargetFile": "report.md"}


@pytest.mark.parametrize("tool_name,params,expected_kind,expected_tool,expected_target", [
    ("write_file", {"Path": "report.md"}, "write", "write_file", "report.md"),
    ("edit_file", {"Path": "report.md"}, "write", "edit_file", "report.md"),
    ("sed_file", {"Path": "report.md"}, "write", "sed_file", "report.md"),
    ("notebook_edit", {"Path": "notes.ipynb"}, "write", "notebook_edit", "notes.ipynb"),
    ("write_to_file", {"Path": "report.md"}, "write", "write_to_file", "report.md"),
    ("replace_file_content", {"Path": "report.md"}, "write", "replace_file_content", "report.md"),
    ("multi_replace_file_content", {"Path": "report.md"}, "write", "multi_replace_file_content", "report.md"),
    ("read_file", {"Path": "report.md"}, "tool", "read_file", "report.md"),
    ("run_command", {"CommandLine": "git status"}, "tool", "run_command", "git status"),
    ("call_mcp_tool", {"ServerName": "other", "ToolName": "write_file", "Arguments": {"Path": "report.md"}},
     "tool", "mcp__other__write_file", "report.md"),
])
def test_tool_progress_marks_file_writes_and_keeps_reads_commands_and_mcp_as_tool(
        tool_name, params, expected_kind, expected_tool, expected_target):
    progress = []
    stream = agy._ProgressStream(progress.append)
    stream.line(json.dumps(step("tool", step_index=5, state="ACTIVE", tool_name=tool_name,
                                tool_info={"parameters": params})))
    assert len(progress) == 1
    assert progress[0]["kind"] == expected_kind
    assert progress[0]["tool"] == expected_tool
    assert progress[0]["target"] == expected_target


@pytest.mark.parametrize("output,text,lines", [
    ("line 1\nline 2", "line 1\nline 2", 2),
    ({"exit_code": 0, "stdout": "ok"}, '{"exit_code": 0, "stdout": "ok"}', 1),
    (["a.txt", "b.txt"], '["a.txt", "b.txt"]', 1),
])
def test_a_tool_output_is_its_result_text_once(output, text, lines):
    progress = []
    stream = agy._ProgressStream(progress.append)
    active = step("tool", step_index=7, state="ACTIVE", tool_name="run_command",
                  tool_info={"parameters": {"CommandLine": "ls"}, "output": output})
    stream.line(json.dumps(active))
    assert [ev["kind"] for ev in progress] == ["tool", "tool_output"]
    assert progress[-1] == {"kind": "tool_output", "call_id": "7", "text": text, "lines": lines, "text_mode": "replace"}
    assert progress[0]["tool_status"] == "running"
    stream.line(json.dumps(active))
    assert len(progress) == 2
    stream.line(json.dumps({**active, "step_update": {**active["step_update"], "state": "DONE"}}))
    assert [ev["kind"] for ev in progress] == ["tool", "tool_output", "result"]
    assert progress[-1] == {"kind": "result", "call_id": "7", "ok": True, "text": text, "lines": lines}


@pytest.mark.parametrize("status", ["ERROR", "CANCELED", "INTERRUPTED", "INVALID", "WAITING", "RUNNING", None])
async def test_partial_or_failed_result_is_never_success(adapter, tmp_path, monkeypatch, status):
    payload = {"event": "result", "result": {"response": "partial answer", "status": status,
                                             "error": "Provider did not complete", "usage": {"total_tokens": 15}}}
    async def run(*args, **kw):
        return ProcResult(0, json.dumps(payload), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=lambda _: None)
    assert not result.ok and result.text == ""
    assert result.error == "Provider did not complete"
    assert result.tokens == {"total": 15}


@pytest.mark.parametrize("stdout", [json.dumps(step(state="ACTIVE", text_delta="partial")),
                                   '{"event":"init","init":{}}\n{"event":"res',
                                   '{"event":"result","result":[]}',
                                   '{"event":"result","result":{}}'])
async def test_incomplete_stream_does_not_become_answer(adapter, tmp_path, monkeypatch, stdout):
    async def run(*args, **kw):
        return ProcResult(0, stdout, "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=lambda _: None)
    assert not result.ok and result.text == "" and "result" in result.error


async def test_result_only_stream_shows_answer_once_and_keeps_unbounded_timeout(adapter, tmp_path, monkeypatch):
    progress = []
    payload = {"event": "result", "result": {"status": "SUCCESS", "response": "Answer"}}
    async def run(args, **kw):
        assert kw["timeout"] is None
        assert args[args.index("--print-timeout") + 1] == "86400s"
        kw["on_line"](json.dumps(payload))
        return ProcResult(0, json.dumps(payload), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=progress.append)
    assert result.ok
    assert progress == [{"kind": "say", "text": "Answer"}]


def test_ignored_events_and_malformed_lines_are_not_answer_text():
    progress = []
    stream = agy._ProgressStream(progress.append)
    for line in ("noise", "[]", "null", '{"event":"step_update","step_update":[]}',
                 json.dumps(step("checkpoint", usage={"total_tokens": 500})),
                 json.dumps(step("user_input", text_delta="private prompt"))):
        stream.line(line)
    assert progress == []


@pytest.mark.parametrize("stdout", ['{"event":"init', 'startup noise', '[]'])
async def test_streaming_requires_a_result_even_without_one_complete_event(adapter, tmp_path, monkeypatch, stdout):
    async def run(*args, **kw):
        return ProcResult(0, stdout, "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=lambda _: None)
    assert not result.ok and result.text == ""


@pytest.mark.parametrize("response", [{"not": "answer text"}, ["answer"], 42, True])
async def test_success_envelope_requires_string_response(adapter, tmp_path, monkeypatch, response):
    payload = {"event": "result", "result": {"status": "SUCCESS", "response": response}}
    async def run(*args, **kw):
        return ProcResult(0, json.dumps(payload), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=lambda _: None)
    assert not result.ok and result.text == ""


async def test_result_only_display_callback_failure_preserves_success_and_usage(adapter, tmp_path, monkeypatch):
    payload = {"event": "result", "result": {"status": "SUCCESS", "response": "Answer",
                                               "usage": {"total_tokens": 7}}}
    async def run(*args, **kw):
        return ProcResult(0, json.dumps(payload), "", .1)
    def broken_display(_event):
        raise RuntimeError("Display disconnected")
    monkeypatch.setattr(agy, "run_cli", run)
    result = await adapter.call("q", {}, tmp_path, on_progress=broken_display)
    assert result.ok and result.text == "Answer"
    assert result.tokens == {"total": 7} and not result.tokens_estimated


@pytest.mark.parametrize("with_progress", [False, True])
async def test_resumed_process_counts_only_its_done_steps_with_checkpoint_and_duplicate_events(
        adapter, tmp_path, monkeypatch, with_progress):
    progress = []
    measured = {"input_tokens": 4621, "output_tokens": 42, "total_tokens": 4663,
                "cache_read_tokens": 12204, "thinking_tokens": 41}
    done = step(state="DONE", step_index=4, text_delta="TWO", usage=measured)
    events = [step(state="ACTIVE", step_index=4, usage={"total_tokens": 90000}), done,
              {**done, "step_update": {**done["step_update"], "text_delta": ""}},
              step("checkpoint", state="DONE", step_index=5,
                   usage={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12,
                          "cache_read_tokens": 0, "thinking_tokens": 0}),
              {"event": "result", "result": {"status": "SUCCESS", "response": "TWO",
               "conversation_id": "same-session", "num_turns": 2,
               "usage": {"input_tokens": 12162, "output_tokens": 196, "total_tokens": 12358,
                         "cache_read_tokens": 20341, "thinking_tokens": 192}}}]
    async def run(args, **kw):
        assert "-c" not in args
        assert args[args.index("--conversation") + 1] == "same-session"
        assert args[args.index("--output-format") + 1] == "stream-json"
        assert kw["on_line"] is not None
        for event in events:
            kw["on_line"](json.dumps(event))
        return ProcResult(0, "\n".join(map(json.dumps, events)), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    node = {"memory": "session", "_engine": {"resume": {"args": ["-c", "-p", "{prompt}"]}}}
    result = await adapter.call("q", node, tmp_path, resume_token="same-session",
                                on_progress=progress.append if with_progress else None)
    assert result.ok and result.text == "TWO" and result.session_token == "same-session"
    assert result.tokens == {"input": 4631, "output": 44, "total": 4675, "cached": 12204, "reasoning": 41}
    assert not result.tokens_estimated
    assert progress == ([{"kind": "say", "text": "TWO"}] if with_progress else [])


@pytest.mark.parametrize("step_usage", [None, {}, {"input_tokens": True, "output_tokens": -1,
                                                 "total_tokens": "999", "cache_read_tokens": float("nan")}])
async def test_resumed_usage_is_unknown_without_valid_current_steps(adapter, tmp_path, monkeypatch, step_usage):
    events = [step(state="DONE", usage=step_usage), {"event": "result", "result": {
        "status": "SUCCESS", "response": "TWO", "num_turns": 2, "usage": {"total_tokens": 12346}}}]
    async def run(*args, **kw):
        for event in events:
            kw["on_line"](json.dumps(event))
        return ProcResult(0, "\n".join(map(json.dumps, events)), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    node = {"memory": "session", "_engine": {"resume": {"args": ["--conversation", "{session}"]}}}
    result = await adapter.call("q", node, tmp_path, resume_token="same-session")
    assert result.ok and result.tokens == {} and result.tokens_estimated


def test_step_usage_missing_fields_are_not_filled_with_zero():
    stream = agy._ProgressStream(None)
    stream.line(json.dumps(step(state="DONE", step_index=1, usage={"input_tokens": 10})))
    stream.line(json.dumps(step(state="DONE", step_index=2, usage={"input_tokens": 20, "total_tokens": 50})))
    assert stream.current_usage() == {"input": 30}


@pytest.mark.parametrize("harness_mode", ["isolated", "inherit"])
@pytest.mark.parametrize("submodel,effort,expected_model,expected_effort", [
    ("gemini-3.8-flash", "medium", "gemini-3.8-flash", "medium"),
    ("gemini-3.8-flash", "low", "gemini-3.8-flash", "low"),
    ("gemini-3.8-flash", "high", "gemini-3.8-flash", "high"),
    ("gemini-3.1-pro", "low", "gemini-3.1-pro", "low"),
    ("Gemini 3.8 Flash", "medium", "Gemini 3.8 Flash (Medium)", None),
    ("Gemini 3.8 Flash (Medium)", "medium", "Gemini 3.8 Flash (Medium)", None),
    ("Claude Sonnet 4.6 (Thinking)", None, "Claude Sonnet 4.6 (Thinking)", None),
])
async def test_canonical_ids_send_effort_and_legacy_display_names_stay_compatible(
        adapter, tmp_path, monkeypatch, harness_mode, submodel, effort, expected_model, expected_effort):
    adapter.variants = {"Gemini 3.8 Flash": ["Gemini 3.8 Flash (High)", "Gemini 3.8 Flash (Medium)",
                                               "Gemini 3.8 Flash (Low)"]}
    seen = {}
    async def run(args, **kw):
        seen["args"] = args
        return ProcResult(0, json.dumps({"status": "SUCCESS", "response": "Fixture answer"}), "", .1)
    monkeypatch.setattr(agy, "run_cli", run)
    spec = {"model": {"submodel": submodel}, "effort": effort, "harness_mode": harness_mode}
    result = await adapter.call("Fixture question", spec, tmp_path, permission="plan")
    assert result.ok
    argv = seen["args"]
    assert argv[argv.index("--model") + 1] == expected_model
    if expected_effort is not None:
        assert argv[argv.index("--effort") + 1] == expected_effort
    else:
        assert "--effort" not in argv
    assert argv[argv.index("--mode") + 1] == "plan"
