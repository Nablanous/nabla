"""API 어댑터의 종료 판정 — 잘리거나 막히거나 도중에 실패한 답은 성공이 아니다 (A-7, D116).

2026-09-25 감사에서 MockTransport 로 넷을 재현했다: 툴 라운드 소진 문구가 `ok`, OpenRouter 형식의
스트림 중간 오류가 반쪽 답으로 `ok`, `finish_reason: length` 로 잘린 코드가 `ok`, anthropic
`stop_reason: max_tokens`(기본 4096)가 `ok`. 전부 하류 노드의 인계물이 됐다. 네트워크 0.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.executor.adapters.anthropic_api import DEFAULT_MAX_TOKENS, AnthropicAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter

OAI = {"id": "or", "provider": "openrouter", "interface": "api",
       "api": {"format": "openai_compat", "base_url": "https://example.invalid/v1", "model": "m"}}
ANT = {"id": "claude-api", "interface": "api", "api": {"format": "anthropic", "model": "m"}}
WS = Path(".")


def _sse(chunks: list[dict], *, done: bool = True) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _stream(handler):
    ad = OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler))
    return asyncio.run(ad.call("q", {"id": "n"}, WS, timeout=10, on_progress=lambda _e: None))


# ── openai_compat · 스트림 ─────────────────────────────────────────────────
def test_openrouter_mid_stream_error_is_a_failure_with_the_upstream_message():
    res = _stream(lambda r: _sse([
        {"choices": [{"index": 0, "delta": {"content": "The answer is"}}]},
        {"error": {"code": 502, "message": "Provider returned error"},
         "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}]},
    ]))
    assert not res.ok and res.text == ""
    assert res.error == "api error: Provider returned error (502)"


def test_mid_stream_rate_limit_keeps_its_words_so_the_runner_can_fall_back():
    """상류 문구를 지우면 `is_quota_error` 가 못 읽어 폴백도 안 걸린다."""
    from backend.executor.adapters.base import is_quota_error

    res = _stream(lambda r: _sse([{"error": {"code": 429, "message": "Rate limit exceeded"}}]))
    assert not res.ok and is_quota_error(res.error)


@pytest.mark.parametrize("reason,word", [("length", "truncated"), ("content_filter", "content filter"),
                                         ("error", "failed mid-response")])
def test_abnormal_finish_reason_in_a_stream_is_a_failure(reason, word):
    res = _stream(lambda r: _sse([
        {"choices": [{"index": 0, "delta": {"content": "def f():\n    return ["}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}],
         "usage": {"prompt_tokens": 7, "completion_tokens": 50}},
    ]))
    assert not res.ok and res.text == ""
    assert word in res.error and f"finish_reason={reason}" in res.error
    # 쓴 토큰은 비용이다 — 실패여도 실측으로 남는다
    assert res.tokens == {"input": 7, "output": 50} and res.tokens_estimated is False


def test_normal_stop_is_still_a_success():
    res = _stream(lambda r: _sse([
        {"choices": [{"index": 0, "delta": {"content": "done"}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]))
    assert res.ok and res.text == "done"


def test_a_stream_without_any_finish_reason_is_not_second_guessed():
    """finish_reason 을 안 싣는 호환 서버도 있다 — 없다는 이유만으로 실패로 만들지 않는다."""
    res = _stream(lambda r: _sse([{"choices": [{"index": 0, "delta": {"content": "hi"}}]}]))
    assert res.ok and res.text == "hi"


# ── openai_compat · JSON 한 번 ────────────────────────────────────────────
def _json_once(payload: dict):
    ad = OpenAICompatAdapter(OAI, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)))
    return asyncio.run(ad.call("q", {"id": "n"}, WS, timeout=10))


def test_truncated_json_response_is_a_failure():
    res = _json_once({"choices": [{"message": {"role": "assistant", "content": "half"}, "finish_reason": "length"}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    assert not res.ok and "truncated" in res.error


def test_error_body_with_status_200_is_a_failure():
    res = _json_once({"error": {"message": "upstream exploded", "code": 500}})
    assert not res.ok and res.error == "api error: upstream exploded (500)"


def test_non_object_json_body_is_a_parse_failure_not_a_crash():
    ad = OpenAICompatAdapter(OAI, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[1, 2])))
    res = asyncio.run(ad.call("q", {"id": "n"}, WS, timeout=10))
    assert not res.ok and res.error.startswith("api response parse failed")


# ── anthropic ─────────────────────────────────────────────────────────────
def test_anthropic_sends_the_larger_default_and_honours_the_entry_override():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                         "usage": {"input_tokens": 1, "output_tokens": 1}})

    asyncio.run(AnthropicAdapter(ANT, transport=httpx.MockTransport(handler)).call("q", {"id": "n"}, WS))
    entry = {**ANT, "api": {**ANT["api"], "max_tokens": 2048}}
    asyncio.run(AnthropicAdapter(entry, transport=httpx.MockTransport(handler)).call("q", {"id": "n"}, WS))
    assert DEFAULT_MAX_TOKENS == 16384
    assert [b["max_tokens"] for b in seen] == [16384, 2048]


@pytest.mark.parametrize("stop,word", [("max_tokens", "truncated at max_tokens (16384)"),
                                       ("refusal", "refused")])
def test_anthropic_abnormal_stop_reason_is_a_failure(stop, word):
    payload = {"content": [{"type": "text", "text": "Part 1 of a long answer ..."}], "stop_reason": stop,
               "usage": {"input_tokens": 10, "output_tokens": 16384}}
    res = asyncio.run(AnthropicAdapter(ANT, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=payload))).call("q", {"id": "n"}, WS))
    assert not res.ok and res.text == "" and word in res.error
    assert res.tokens == {"input": 10, "output": 16384}


def test_anthropic_stream_truncation_is_a_failure():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 5, "output_tokens": 1}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Part 1"}},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 16384}},
        {"type": "message_stop"},
    ]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    res = asyncio.run(AnthropicAdapter(ANT, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"}))).call(
        "q", {"id": "n"}, WS, on_progress=lambda _e: None))
    assert not res.ok and "max_tokens" in res.error


def test_anthropic_end_turn_is_still_a_success():
    payload = {"content": [{"type": "text", "text": "fine"}], "stop_reason": "end_turn",
               "usage": {"input_tokens": 1, "output_tokens": 1}}
    res = asyncio.run(AnthropicAdapter(ANT, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=payload))).call("q", {"id": "n"}, WS))
    assert res.ok and res.text == "fine"
