"""Anthropic Messages 어댑터(S13) — 가짜 httpx transport 로 요청 본문·스트리밍·usage·**실패 시 text 빈 문자열**을 잰다. 실 API 0."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.executor.adapters import build_adapter
from backend.executor.adapters.anthropic_api import AnthropicAdapter

ENTRY = {"id": "claude-api", "interface": "api", "provider": "anthropic", "agentic": False,
         "api": {"format": "anthropic", "base_url": "https://api.anthropic.test/v1", "api_key_env": "TEST_ANTHROPIC_KEY", "model": "claude-haiku-4-5"},
         "submodels": ["claude-haiku-4-5"]}


def _ok(text="hello", inp=11, out=7):
    return {"id": "msg_1", "type": "message", "role": "assistant", "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": inp, "output_tokens": out}}


def _sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def _call(adapter, prompt="hi", *, on_progress=None, history=None, system_prompt=None, node=None):
    spec = node or {"id": "a", "model": {"id": "claude-api"}}
    return asyncio.run(adapter.call(prompt, spec, Path("."), on_progress=on_progress, history=history, system_prompt=system_prompt))


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-test-not-real")


def test_request_shape_headers_system_and_history():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["headers"] = dict(req.headers)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=_ok())

    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(handler))
    res = _call(ad, "second?", history=[{"role": "user", "content": "first?"}, {"role": "assistant", "content": "one"}],
                system_prompt="You are Nabla.", node={"id": "a", "model": {"id": "claude-api", "submodel": "claude-opus-5"}})
    assert res.ok and res.text == "hello" and res.tokens == {"input": 11, "output": 7}
    assert seen["url"].endswith("/v1/messages")
    assert seen["headers"]["x-api-key"] == "sk-test-not-real" and seen["headers"]["anthropic-version"]
    b = seen["body"]
    assert b["model"] == "claude-opus-5" and b["system"] == "You are Nabla." and "temperature" not in b and "stream" not in b
    assert b["messages"] == [{"role": "user", "content": "first?"}, {"role": "assistant", "content": "one"}, {"role": "user", "content": "second?"}]


def test_streaming_yields_text_chunks_and_usage():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 20, "cache_read_input_tokens": 5}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
        {"type": "message_stop"},
    ]

    def handler(req: httpx.Request):
        assert json.loads(req.content)["stream"] is True
        return httpx.Response(200, content=_sse(events).encode(), headers={"content-type": "text/event-stream"})

    chunks = []
    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(handler))
    res = _call(ad, on_progress=lambda ev: chunks.append(ev))
    assert res.ok and res.text == "Hello"
    assert [c["text"] for c in chunks] == ["Hel", "lo"] and all(c["kind"] == "text" and c["node"] == "a" for c in chunks)
    assert res.tokens == {"input": 25, "output": 3}                     # 캐시 토큰은 input 에 합산


def test_a_call_that_can_wait_tells_what_came_together_once():
    """스웜의 일꾼(`_patient`)은 함께 온 낱말을 사건 하나로 알린다(D851). 답과 토큰은 같다. 도중의 오류는 그때까지의 글을 알린 뒤에 난다."""
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
              *({"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}} for t in ("It ", "is ", "right.")),
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}}, {"type": "message_stop"}]
    for rows, told, ok in ((events, ["It is right."], True), ([*events[:3], {"type": "error", "error": {"message": "overloaded"}}], ["It is "], False)):
        adapter, seen = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(lambda req: httpx.Response(200, content=_sse(rows).encode()))), []
        res = _call(adapter, on_progress=seen.append, node={"id": "a", "model": {"id": "claude-api"}, "_patient": True})
        assert [(e["kind"], e["text"], e["node"]) for e in seen] == [("text", text, "a") for text in told]
        assert (res.ok, res.text) == ((True, "It is right.") if ok else (False, "")) and res.tokens == ({"input": 3, "output": 4} if ok else {})


def test_non_streaming_reads_content_and_usage():
    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(lambda req: httpx.Response(200, json=_ok("A" , 3, 4))))
    res = _call(ad)
    assert res.ok and res.text == "A" and res.tokens == {"input": 3, "output": 4} and res.tokens_estimated is False


@pytest.mark.parametrize("handler,prefix", [
    (lambda req: httpx.Response(500, text="boom"), "api 500"),
    (lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused")), "api connection failed"),
    (lambda req: httpx.Response(200, text="not json"), "api response parse failed"),
    (lambda req: httpx.Response(200, json={"content": [], "usage": {"input_tokens": 1, "output_tokens": 0}}), "api: empty response"),
])
def test_failures_never_raise_and_return_empty_text(handler, prefix):
    """S6 carry 6 — 실패 시 text 는 빈 문자열이고 어댑터는 던지지 않는다. 어휘는 openai_compat 과 같다."""
    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(handler))
    res = _call(ad)
    assert res.ok is False and res.text == "" and str(res.error).startswith(prefix)


def test_streaming_failure_status_is_an_answer_too():
    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(lambda req: httpx.Response(429, text="rate")))
    res = _call(ad, on_progress=lambda ev: None)
    assert res.ok is False and res.text == "" and res.error.startswith("api 429")


def test_a_stream_error_event_is_a_failure_with_the_api_error_prefix():
    """SSE 가 HTTP 200 뒤 `error` 이벤트를 보내면(overloaded 등) — 여섯째 어휘 `api error: …`, text 는 비고 ok False."""
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 2}}},
              {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
    ad = AnthropicAdapter(ENTRY, transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=_sse(events).encode(), headers={"content-type": "text/event-stream"})))
    res = _call(ad, on_progress=lambda ev: None)
    assert res.ok is False and res.text == "" and res.error == "api error: Overloaded"


def test_factory_builds_the_anthropic_adapter():
    ad = build_adapter(ENTRY)
    assert isinstance(ad, AnthropicAdapter) and ad.accepts_history is True
