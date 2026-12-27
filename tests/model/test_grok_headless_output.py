"""grok 의 headless 출력 — 끝 객체(`json`)와 Messages 스트림(`streaming-messages-json`)에서 답·토큰·비용·실패를 읽는다(D130).

표본은 2026-09-28 에 이 기계에서 어댑터 경로로 받은 출력을 줄인 것이다(grok 1.0.13). 값은 그대로, 긴 글과 서명만 잘랐다.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.executor.adapters import grok_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.grok_cli import GrokCLIAdapter, _final_object, _spend, stream_events

ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.7"}

# `--output-format json` — 캐시가 안 걸린 한 턴
JSON_PONG = {
    "text": "PONG", "stopReason": "end_turn", "sessionId": "01a0e64e-83fa", "requestId": "959ed97f",
    "thought": "The user wants me to reply with exactly one word: PONG.",
    "usage": {"input_tokens": 13385, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
              "output_tokens": 33, "reasoning_tokens": 31, "total_tokens": 13418},
    "num_turns": 1, "total_cost_usd": 0.00916912, "total_cost_usd_ticks": 91691200,
    "modelUsage": {"grok-4.7-build": {"inputTokens": 13385, "outputTokens": 33, "cacheReadInputTokens": 0,
                                      "cacheCreationInputTokens": 0, "modelCalls": 1, "costUSD": 0.00916912}},
}
# 승인이 필요한 호출에서 끊긴 턴 — 파일은 안 만들어졌고 text 는 중간 서술이다
JSON_CANCELLED = {
    "text": "I'll run the shell command and write the file with the editing tool, then report what each one did.",
    "stopReason": "cancelled", "sessionId": "01a0e64f-a91c",
    "usage": {"input_tokens": 16776, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
              "output_tokens": 167, "reasoning_tokens": 85, "total_tokens": 16943},
    "num_turns": 1, "total_cost_usd": 0.01174836,
}
JSON_ERROR = {"type": "error",
              "message": "Couldn't set model 'nabla-nonexistent-model': Invalid params: \"unknown model id\". "
                         "Run 'grok models' to see available models."}

STREAM = [
    {"type": "system", "subtype": "init", "session_id": "01a0e650-fe9c", "apiKeySource": "oauth", "model": "grok-4.7",
     "permissionMode": "bypassPermissions", "tools": ["run_terminal_command", "read_file", "write"], "mcp_servers": []},
    {"type": "assistant", "message": {"id": "msg_0", "role": "assistant", "model": "grok-4.7", "content": [
        {"type": "thinking", "thinking": "The user wants me to read notes.txt and create out.txt.", "signature": "Fo0e"},
        {"type": "tool_use", "id": "call-0", "name": "read_file", "input": {"target_file": "C:\\ws\\notes.txt"}}],
        "stop_reason": "tool_use", "usage": {"input_tokens": 15434, "output_tokens": 109,
                                             "cache_read_input_tokens": 1280, "cache_creation_input_tokens": 0}},
     "parent_tool_use_id": None, "session_id": "01a0e650-fe9c"},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "call-0", "content": "nabla stream probe", "is_error": False}]},
     "parent_tool_use_id": None, "session_id": "01a0e650-fe9c"},
    {"type": "assistant", "message": {"id": "msg_1", "role": "assistant", "model": "grok-4.7", "content": [
        {"type": "thinking", "thinking": "I'll write the uppercase version to out.txt.", "signature": "mde7"},
        {"type": "tool_use", "id": "call-1", "name": "write",
         "input": {"file_path": "C:\\ws\\out.txt", "content": "NABLA STREAM PROBE\n"}}],
        "stop_reason": "tool_use"}, "parent_tool_use_id": None, "session_id": "01a0e650-fe9c"},
    {"type": "assistant", "message": {"id": "msg_2", "role": "assistant", "model": "grok-4.7", "content": [
        {"type": "thinking", "thinking": "One short sentence reply.", "signature": "Yg0t"},
        {"type": "text", "text": "Wrote `out.txt` with the notes text in upper case."}],
        "stop_reason": "end_turn"}, "parent_tool_use_id": None, "session_id": "01a0e650-fe9c"},
    {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5659, "num_turns": 3,
     "result": "Wrote `out.txt` with the notes text in upper case.", "stop_reason": "end_turn",
     "total_cost_usd": 0.0236232,
     "usage": {"input_tokens": 28555, "output_tokens": 227, "cache_read_input_tokens": 22016,
               "cache_creation_input_tokens": 0, "server_tool_use": {"web_search_requests": 0}},
     "modelUsage": {"grok-4.7-build": {"inputTokens": 28555, "outputTokens": 227, "cacheReadInputTokens": 22016,
                                       "cacheCreationInputTokens": 0, "webSearchRequests": 0, "costUSD": 0.0236232}},
     "session_id": "01a0e650-fe9c"},
]


def _ndjson(rows) -> str:
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def _parse(stdout: str, rc: int = 0, stderr: str = ""):
    return GrokCLIAdapter(ENTRY)._parse(ProcResult(rc, stdout, stderr, 0.1, False))


# ── 끝 객체 ────────────────────────────────────────────────────────────
def test_the_json_object_gives_the_answer_the_cost_and_cache_inclusive_tokens():
    res = _parse(json.dumps(JSON_PONG))
    assert res.ok and res.text == "PONG" and res.session_token == "01a0e64e-83fa"
    assert res.tokens == {"input": 13385, "output": 33, "total": 13418, "cached": 0, "requests": 1}
    assert res.cost_usd == pytest.approx(0.00916912) and res.tokens_estimated is False


def test_a_cancelled_turn_is_not_an_answer():
    """승인을 물을 사람이 없어 끊긴 턴의 text 는 "이제 하겠다" 는 중간 서술이다 — 예전엔 그것이 ok 답이었다."""
    res = _parse(json.dumps(JSON_CANCELLED))
    assert not res.ok and res.text == ""
    assert "cancelled" in res.error and "I'll run the shell command" in res.error
    assert res.tokens["input"] == 16776 and res.cost_usd == pytest.approx(0.01174836)   # 쓴 것은 센다


@pytest.mark.parametrize("stop", ["max_tokens", "max_turn_requests", "refusal"])
def test_any_stop_reason_but_end_turn_fails(stop):
    res = _parse(json.dumps({**JSON_PONG, "stopReason": stop}))
    assert not res.ok and stop in res.error


def test_an_object_without_a_stop_reason_is_still_an_answer():
    """옛 판의 출력에는 stopReason 이 없다 — 없는 것을 실패로 읽지 않는다."""
    res = _parse(json.dumps({"text": "답이다.", "sessionId": "s1", "usage": {"input_tokens": 100, "output_tokens": 20,
                                                                          "total_tokens": 120}}))
    assert res.ok and res.tokens == {"input": 100, "output": 20, "total": 120} and res.cost_usd is None


def test_a_startup_error_keeps_its_message():
    res = _parse(json.dumps(JSON_ERROR), rc=1, stderr="Error: Couldn't set model")
    assert not res.ok and res.error.startswith("Couldn't set model 'nabla-nonexistent-model'")


# ── 스트림 ─────────────────────────────────────────────────────────────
def test_the_stream_result_line_gives_the_answer():
    res = _parse(_ndjson(STREAM))
    assert res.ok and res.text == "Wrote `out.txt` with the notes text in upper case."
    assert res.session_token == "01a0e650-fe9c"
    # 입력은 캐시를 더한 총 입력이다 — 안 더하면 28,555 로 절반 가까이 덜 보인다
    assert res.tokens == {"input": 28555 + 22016, "output": 227, "total": 28555 + 22016 + 227,
                          "cached": 22016, "requests": 3}
    assert res.cost_usd == pytest.approx(0.0236232)


def test_a_stream_that_dies_before_the_result_line_fails():
    res = _parse(_ndjson(STREAM[:3]), rc=1, stderr="connection reset")
    assert not res.ok and res.text == "" and res.error == "connection reset"


def test_a_stream_error_result_is_a_failure():
    rows = STREAM[:-1] + [{"type": "result", "subtype": "error_max_turns", "is_error": True, "result": "",
                           "errors": ["Reached the maximum number of turns (2)"], "stop_reason": "max_turn_requests",
                           "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 0,
                                     "cache_creation_input_tokens": 0}, "total_cost_usd": 0}]
    res = _parse(_ndjson(rows))
    assert not res.ok and res.error == "Reached the maximum number of turns (2)"
    assert res.cost_usd is None, "스트림의 0 은 공짜가 아니라 모른다는 뜻이다"


def test_the_final_object_is_found_by_shape_not_by_flag():
    assert _final_object(json.dumps(JSON_PONG))["text"] == "PONG"
    assert _final_object(_ndjson(STREAM))["type"] == "result"
    assert _final_object(json.dumps(JSON_ERROR))["type"] == "error"
    assert _final_object(_ndjson(STREAM[:2])) is None
    assert _final_object(json.dumps(STREAM[0])) is None          # init 한 줄만 남기고 죽은 스트림
    assert _final_object("not json") is None


@pytest.mark.parametrize("row,expected", [
    # 한 줄의 블록은 순서대로 전부 나온다(D533) — 도구 앞의 생각도, 호출 id(`call_id`)도
    (STREAM[1], [{"kind": "think", "text": "The user wants me to read notes.txt and create out.txt."},
                 {"kind": "tool", "tool": "read_file", "target": "C:\\ws\\notes.txt", "call_id": "call-0"}]),
    (STREAM[2], [{"kind": "result", "call_id": "call-0", "ok": True, "text": "nabla stream probe", "lines": 1}]),
    (STREAM[3], [{"kind": "think", "text": "I'll write the uppercase version to out.txt."},
                 {"kind": "write", "tool": "write", "target": "C:\\ws\\out.txt", "call_id": "call-1", "added": 1, "removed": 0}]),
    (STREAM[4], [{"kind": "think", "text": "One short sentence reply."},
                 {"kind": "say", "text": "Wrote `out.txt` with the notes text in upper case.\n\n"}]),
    (STREAM[0], []), (STREAM[5], []),
])
def test_stream_lines_become_progress_events(row, expected):
    assert stream_events(json.dumps(row)) == expected


def test_a_line_with_only_thinking_is_a_think_event():
    row = {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "weighing  the\noptions"}]}}
    assert stream_events(json.dumps(row)) == [{"kind": "think", "text": "weighing  the\noptions"}]   # 블록 전부(D588)
    assert stream_events("not json") == []


def test_each_tool_call_carries_only_its_own_audit_fields():
    row = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "call-7", "name": "run_terminal_command",
         "input": {"command": "rm -rf build", "description": "Clear the build folder"}},
        {"type": "tool_use", "id": "call-8", "name": "read_file", "input": {"target_file": "C:\\ws\\a.txt"}}]}}
    shell, read = stream_events(json.dumps(row), audit=True)
    assert shell["desc"] == "Clear the build folder" and shell["target"] == "rm -rf build"
    assert [(a["action"]["tool"], a["action"]["command"]) for a in shell["audit_actions"]] == [("run_terminal_command", "rm -rf build")]
    assert [(a["action"]["tool"], a["detail"]) for a in read["audit_actions"]] == [("read_file", {"target_file": "C:\\ws\\a.txt"})]
    assert "audit_actions" not in stream_events(json.dumps(row))[0], "화면용 조각에는 감사 칸이 없다"


# ── 토큰·비용 규약 ─────────────────────────────────────────────────────
def test_incomplete_usage_is_marked_as_a_lower_bound():
    tokens, cost = _spend({"usage": {"input_tokens": 5, "output_tokens": 1, "cache_read_input_tokens": 2,
                                     "cache_creation_input_tokens": 0, "total_tokens": 8},
                           "usage_is_incomplete": True})
    assert tokens == {"input": 7, "output": 1, "total": 8, "cached": 2, "incomplete": True} and cost is None


def test_missing_usage_is_unknown_not_zero():
    tokens, cost = _spend({"text": "hi"})
    assert tokens == {"input": None, "output": None, "total": None} and cost is None


# ── 호출 형태 ──────────────────────────────────────────────────────────
def _call(monkeypatch, tmp_path, stdout, **kw):
    cap: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, on_line=None, **_kw):
        cap["args"] = list(args)
        for ln in stdout.splitlines():
            if on_line is not None:
                on_line(ln)
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(grok_cli, "run_cli", _run)
    cap["result"] = asyncio.run(GrokCLIAdapter(ENTRY).call("p", {"id": "n"}, tmp_path, **kw))
    return cap


def test_a_watched_call_streams_and_an_unwatched_call_does_not(monkeypatch, tmp_path):
    events: list = []
    watched = _call(monkeypatch, tmp_path, _ndjson(STREAM), on_progress=events.append)
    a = watched["args"]
    assert a[a.index("--output-format") + 1] == "streaming-messages-json"
    assert [e["kind"] for e in events] == ["think", "tool", "result", "think", "write", "think", "say"]
    assert all(e["node"] == "n" for e in events)
    assert [e.get("call_id") for e in events if e["kind"] in ("tool", "result", "write")] == ["call-0", "call-0", "call-1"]
    assert watched["result"].ok and watched["result"].text.startswith("Wrote")

    quiet = _call(monkeypatch, tmp_path, json.dumps(JSON_PONG))
    a = quiet["args"]
    assert a[a.index("--output-format") + 1] == "json" and quiet["result"].text == "PONG"


def test_a_watched_call_still_reads_a_single_error_object(monkeypatch, tmp_path):
    """관전이 있는 호출도 기동 실패는 객체 하나로 끝난다 — 형식을 플래그가 아니라 출력으로 가른다."""
    events: list = []
    cap = _call(monkeypatch, tmp_path, json.dumps(JSON_ERROR), on_progress=events.append)
    assert not cap["result"].ok and "unknown model id" in cap["result"].error and events == []


# ── 프로브도 같은 스트림을 읽는다 ──────────────────────────────────────
def test_the_probe_reads_the_messages_stream():
    from backend import harness_probe as hp, roster

    fam = hp.FAMILIES["grok"]["stream"]
    assert fam == {"format": "grok-messages-json", "args": ["--output-format", "streaming-messages-json"]}
    assert fam["format"] in roster.STREAM_FORMATS
    rows = [dict(r) for r in STREAM]
    rows[-1] = {**rows[-1], "result": hp.PROBE_TOKEN}
    assert hp.final_text("grok-messages-json", _ndjson(rows)) == hp.PROBE_TOKEN
    # 옛 manifest 의 형식 이름은 계속 읽힌다 — 다시 프로브하기 전까지 파일에 남아 있다
    assert {"grok-acp-ndjson", "grok-json"} <= set(roster.STREAM_FORMATS)
