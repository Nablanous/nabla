"""API 에이전트(openai_compat)의 진행 조각(D588) — 생각 델타는 생각 조각 하나로, 도구 호출은 `call_id` 와 결과 조각으로. 실 API 0.

화면 사건만 늘어난다 — 다음 요청에 되돌려 보내는 `reasoning_content`(`_echo_message`)와 요청 본문은 그대로다. 예전에는 생각이 화면에 오지 않았고
도구 호출에 id 도 결과도 없어 도구 하나가 얼마나 걸렸는지 잴 수 없었다(본 체크아웃의 2026-11 run: DeepSeek 도구 24건 · 결과 0건).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from _optional import needs

ENTRY = {"id": "deepseek-api", "interface": "api", "provider": "deepseek", "agentic": False,
         "api": {"format": "openai_compat", "base_url": "https://api.deepseek.test/v1", "api_key_env": "TEST_DS_KEY", "model": "deepseek-chat"},
         "submodels": ["deepseek-chat"]}


def chunk(delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n"


def done(usage=None):
    tail = "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": usage or {"prompt_tokens": 1,
                                                                                                         "completion_tokens": 1}}) + "\n\n"
    return tail + "data: [DONE]\n\n"


def sse(*parts):
    return httpx.Response(200, content="".join(parts).encode(), headers={"content-type": "text/event-stream"})


def _call(adapter, **kw):
    spec = kw.pop("node", {"id": "n", "model": {"id": "deepseek-api"}})
    return asyncio.run(adapter.call("q", spec, Path("."), **kw))


def test_reasoning_deltas_become_one_thought_before_the_answer(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return sse(chunk({"reasoning_content": "First, "}), chunk({"reasoning_content": "check the cache.\n\nThen answer."}),
                   chunk({"content": "Hel"}), chunk({"content": "lo"}), done())

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)), on_progress=seen.append)
    assert res.ok and res.text == "Hello"
    assert [(e["kind"], e["text"]) for e in seen] == [("think", "First, check the cache.\n\nThen answer."), ("text", "Hel"), ("text", "lo")]
    assert seen[0]["node"] == "n"
    assert "reasoning_content" not in json.dumps(bodies[0])            # 요청 본문은 그대로


@needs("backend.mcp")
@pytest.mark.parametrize("with_tools", [False, True], ids=["plain-stream", "tool-round"])
def test_a_call_that_can_wait_tells_what_came_together_once(monkeypatch, with_tools):
    """스웜의 일꾼(`_patient`)은 함께 온 낱말을 사건 하나로 알린다(D851). 생각과 본문의 차례, 답, 토큰, 진단의 글은 그대로다."""
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    if with_tools:
        _tool_belt(monkeypatch)
    words = [chunk({"reasoning_content": "First, "}), chunk({"reasoning_content": "look."}), chunk({"content": "It "}), chunk({"content": "is "}),
             chunk({"reasoning_content": "Check again."}), chunk({"content": "right"}), chunk({"content": "."}), done({"prompt_tokens": 5, "completion_tokens": 9})]
    node, got = {"id": "n", "model": {"id": "deepseek-api"}, **({"mcp": ["platform:del:c"]} if with_tools else {})}, []
    for patient in (False, True):
        seen = []
        res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(lambda req: sse(*words))), node={**node, "_patient": patient}, on_progress=seen.append)
        got.append((res.ok, res.text, res.tokens, res.raw))
        told = [(e["kind"], e["text"]) for e in seen]
        assert told == ([("think", "First, look."), ("text", "It is "), ("think", "Check again."), ("text", "right.")] if patient else
                        [("think", "First, look."), ("text", "It "), ("text", "is "), ("think", "Check again."), ("text", "right"), ("text", ".")])
    assert got[0] == got[1] and got[0][:3] == (True, "It is right.", {"input": 5, "output": 9})


@needs("backend.mcp")
def test_openrouter_reasoning_is_shown_but_never_echoed(monkeypatch):
    """OpenRouter 는 `delta.reasoning` 에 싣는다 — 화면에만 보이고, 되돌려 보내는 `reasoning_content` 로 바꾸지 않는다."""
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    class _Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            return MCPCallResult(text="line 1\nline 2\nline 3")

        async def aclose(self):
            return None

    async def fake_open(ids):
        return _Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        if len(bodies) == 1:
            return sse(chunk({"reasoning": "I should look it up."}),
                       chunk({"tool_calls": [{"index": 0, "id": "call_7", "type": "function",
                                              "function": {"name": "lookup", "arguments": "{\"q\": 1}"}}]}),
                       "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                                              "usage": {"prompt_tokens": 3, "completion_tokens": 2}}) + "\n\n", "data: [DONE]\n\n")
        return sse(chunk({"content": "Found it."}), done())

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                node={"id": "n", "model": {"id": "deepseek-api"}, "mcp": ["platform:del:c"]}, on_progress=seen.append)
    assert res.ok and res.text == "Found it."
    kinds = [e["kind"] for e in seen]
    assert kinds == ["think", "tool", "result", "text"]
    think, tool, result, _ = seen
    assert think["text"] == "I should look it up."
    assert tool["call_id"] == "r1:call_7" and tool["tool"] == "lookup"      # 화면 id 는 라운드 번호를 단다(검토 OC1)
    assert result == {"kind": "result", "call_id": "r1:call_7", "ok": True, "text": "line 1\nline 2\nline 3", "lines": 3, "node": "n"}
    assert [m["tool_call_id"] for m in bodies[1]["messages"] if m["role"] == "tool"] == ["call_7"]   # 벤더에 가는 id 는 그대로
    echo = next(m for m in bodies[1]["messages"] if m["role"] == "assistant")
    assert "reasoning_content" not in echo and "reasoning" not in echo   # 화면용 생각은 벤더에 되돌아가지 않는다


@needs("backend.mcp")
def test_a_declined_call_ends_with_a_failed_result(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    calls = []

    class _Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "delete_file", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            calls.append(name)
            return MCPCallResult(text="deleted")

        async def aclose(self):
            return None

    async def fake_open(ids):
        return _Belt()

    async def deny(action):
        return {"state": "denied"}

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    rounds = []

    def handler(req):
        rounds.append(1)
        if len(rounds) == 1:
            return sse(chunk({"tool_calls": [{"index": 0, "id": "call_9", "type": "function",
                                              "function": {"name": "delete_file", "arguments": "{}"}}]}),
                       "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}) + "\n\n", "data: [DONE]\n\n")
        return sse(chunk({"content": "I did not delete it."}), done())

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                node={"id": "n", "model": {"id": "deepseek-api"}, "mcp": ["platform:del:c"], "_approval_request": deny},
                on_progress=seen.append)
    assert res.ok and calls == []
    result = next(e for e in seen if e["kind"] == "result")
    assert result["call_id"] == "r1:call_9" and result["ok"] is False and result["text"] == "The person declined this action."


class _Dropping(httpx.AsyncByteStream):
    """생각 델타만 흘려 보내다 끊기는 스트림 — 읽기 시간 초과 · 연결 끊김 · 중지(취소)를 흉내 낸다."""

    def __init__(self, sent: str, exc: BaseException):
        self._sent, self._exc = sent.encode(), exc

    async def __aiter__(self):
        yield self._sent
        raise self._exc


def _tool_belt(monkeypatch):
    """도구 경로(`_stream_round`)를 타게 하는 가짜 도구 벨트 — 도구는 부르지 않는다."""
    from backend.mcp import toolbelt

    class _Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def aclose(self):
            return None

    async def fake_open(ids):
        return _Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)


@needs("backend.mcp")
@pytest.mark.parametrize("with_tools", [False, True], ids=["plain-stream", "tool-round"])
@pytest.mark.parametrize("make_exc", [
    lambda req: httpx.ReadTimeout("slow", request=req),
    lambda req: httpx.ReadError("reset", request=req),
    lambda req: asyncio.CancelledError(),
], ids=["timeout", "dropped", "stopped"])
def test_a_thought_buffered_when_the_stream_dies_is_not_lost(monkeypatch, with_tools, make_exc):
    """생각만 오다 끊긴 호출(시간 초과 · 끊김 · 중지)도 그때까지의 생각을 화면 사건으로 남긴다 — 오래 걸린 턴이 "생각 없음" 으로 읽히지 않게
    (검토 OC2: 예전에는 버퍼에 쥔 채 버려졌다). 두 스트림 경로(도구 없는 길 · 도구 길) 모두."""
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    if with_tools:
        _tool_belt(monkeypatch)
    delta = chunk({"reasoning_content": "Weighing the options."})

    def handler(req):
        return httpx.Response(200, stream=_Dropping(delta, make_exc(req)), headers={"content-type": "text/event-stream"})

    seen = []
    node = {"id": "n", "model": {"id": "deepseek-api"}, **({"mcp": ["platform:del:c"]} if with_tools else {})}
    try:
        res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)), node=node, on_progress=seen.append)
        assert res.ok is False                                            # 끊긴 호출은 실패로 끝난다 — 이 시험은 그 결과를 바꾸지 않는다
    except asyncio.CancelledError:
        pass                                                              # 중지는 호출자에게 다시 던져진다(전과 같다)
    assert [(e["kind"], e["text"]) for e in seen] == [("think", "Weighing the options.")]
    assert seen[0]["node"] == "n"


def _lookup_belt(monkeypatch, *, output="found", secrets=()):
    """`lookup` 도구 하나를 가진 가짜 도구 벨트 — `secrets` 를 주면 그 값을 서버에 넘긴 호출처럼 가리기 포장이 걸린다(실제 `redact_deep`)."""
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult
    from backend.mcp.registry import redact_deep

    class _Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name, "arguments": args}

        async def call(self, name, args):
            return MCPCallResult(text=output)

        def secret_values(self):
            return list(secrets)

        def redact(self, value):
            return redact_deep(value, list(secrets)) if secrets else value

        async def aclose(self):
            return None

    async def fake_open(ids):
        return _Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)


def _calls(call_id, arguments="{}"):
    return sse(chunk({"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "lookup", "arguments": arguments}}]}),
               "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}) + "\n\n", "data: [DONE]\n\n")


@needs("backend.mcp")
def test_a_provider_that_repeats_a_call_id_still_gets_two_steps(monkeypatch):
    """라운드마다 같은 id 를 다시 쓰는 끝점(로컬 서버 · 이 레포의 가짜 `c1`) — 화면 id 는 라운드로 갈려 trace 가 두 호출을 두 단계로 접고,
    벤더에 되돌려 보내는 `tool_call_id` 는 원래 id 그대로다(검토 OC1: 예전에는 두 호출이 한 단계로 합쳐져 둘째 호출의 시간이 답에 들어갔다)."""
    from datetime import datetime, timedelta, timezone

    from backend import turn_trace

    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    _lookup_belt(monkeypatch)
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return _calls("c1") if len(bodies) <= 2 else sse(chunk({"content": "Found it."}), done())

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                node={"id": "n", "model": {"id": "deepseek-api"}, "mcp": ["platform:del:c"]}, on_progress=seen.append)
    assert res.ok and res.text == "Found it."
    assert [(e["kind"], e["call_id"]) for e in seen if e["kind"] in ("tool", "result")] == \
        [("tool", "r1:c1"), ("result", "r1:c1"), ("tool", "r2:c1"), ("result", "r2:c1")]
    assert [m["tool_call_id"] for m in bodies[2]["messages"] if m["role"] == "tool"] == ["c1", "c1"]
    t0 = datetime(2026, 11, 8, 3, 0, tzinfo=timezone.utc)
    stamp = lambda i: (t0 + timedelta(seconds=i)).isoformat().replace("+00:00", "Z")
    events = [{"event": "node_start", "node": "n", "iteration": 1, "ts": stamp(0), "model": "deepseek-api"}]
    events += [{"event": "node_output", "node": "n", "iteration": 1, "ts": stamp(i + 1), **e} for i, e in enumerate(seen)]
    events.append({"event": "node_end", "node": "n", "iteration": 1, "status": "ok", "ts": stamp(len(seen) + 1)})
    folded = turn_trace.build(events, entries={"deepseek-api": ENTRY}, now=t0 + timedelta(minutes=1))
    assert [s["kind"] for s in folded["turns"][0]["steps"]].count("tool") == 2


@needs("backend.mcp")
def test_a_handed_secret_never_reaches_a_thought_a_call_id_or_a_result(monkeypatch):
    """서버에 넘긴 비밀값은 새 화면 사건(생각 · call_id · 결과)으로도 나가지 않는다 — 두 생각 델타에 걸쳐 온 값도(D588 PRD §5 의 약속, 검토 OC3:
    그 약속을 직접 재는 시험이 없었다). 값과 그 반쪽 어느 것도 사건에 남지 않는다."""
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    secret = "sk-handed-fixture-12345"
    _lookup_belt(monkeypatch, output=f"the key is {secret}", secrets=(secret,))
    rounds = []

    def handler(req):
        rounds.append(1)
        if len(rounds) == 1:
            return sse(chunk({"reasoning_content": "I will pass sk-handed-"}), chunk({"reasoning_content": "fixture-12345 to the tool."}),
                       chunk({"tool_calls": [{"index": 0, "id": f"call_{secret}", "type": "function",
                                              "function": {"name": "lookup", "arguments": json.dumps({"key": secret})}}]}),
                       "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}) + "\n\n", "data: [DONE]\n\n")
        return sse(chunk({"content": "Done."}), done())

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                node={"id": "n", "model": {"id": "deepseek-api"}, "mcp": ["platform:del:c"]}, on_progress=seen.append)
    assert res.ok
    assert {e["kind"] for e in seen} >= {"think", "tool", "result", "text"}
    dumped = json.dumps(seen, ensure_ascii=False)
    for piece in (secret, "sk-handed-", "fixture-12345"):
        assert piece not in dumped, piece
