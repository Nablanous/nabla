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


@pytest.mark.parametrize("on_progress", [None, lambda ev: None], ids=["whole", "streamed"])
@pytest.mark.parametrize("handler", [
    lambda req: httpx.Response(401, text=f"invalid key {req.headers['x-api-key']}"),
    lambda req: httpx.Response(200, content=_sse([{"type": "error", "error": {"message": f"invalid key {req.headers['x-api-key']}"}}]).encode()),
    lambda req: (_ for _ in ()).throw(httpx.ConnectError(f"refused with {req.headers['x-api-key']}")),
])
def test_a_vendor_that_repeats_the_key_does_not_put_it_on_the_record(handler, on_progress):
    """오류와 원문은 실행 기록에 실린다 - 벤더나 앞단의 프록시가 받은 키를 되뇌어도 그 글은 지워진다."""
    res = _call(AnthropicAdapter(ENTRY, transport=httpx.MockTransport(handler)), on_progress=on_progress)
    assert res.ok is False and "[key]" in f"{res.error} {res.raw}" and "sk-test-not-real" not in f"{res.error} {res.raw}"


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


# ── 띄운 프로그램의 요청을 대신 보내는 중계(D880) ────────────────────────────────
ASK = {"model": "deep-1", "stream": True, "max_tokens": 256_000, "messages": [{"role": "user", "content": "hi"}]}
ANSWER = [{"type": "message_start", "message": {"usage": {"input_tokens": 20, "cache_read_input_tokens": 5, "output_tokens": 1}}},
          {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
          {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}, {"type": "message_stop"}]


class Hook:
    """비용 문의 자리 - 무엇을 예약하고 무엇으로 정산했는지 적는다. `deny` 면 보내지 않는다."""

    def __init__(self, deny=None):
        self.deny, self.asked, self.settled, self.returned = deny, [], [], 0

    def reserve(self, body):
        from backend.spend_guard import Denied

        self.asked.append(body)
        return Denied("approval_exhausted", self.deny) if self.deny else self

    def settle(self, usage=None, finish=None):
        self.settled.append((dict(usage) if usage else None, finish))

    def release(self):
        self.returned += 1


def _relayed(upstream, use, hook=None):
    """중계를 열고 `use(relay, client)` 를 돌린다 -> (그 결과, 중계, 훅). `upstream` 은 벤더 노릇을 하는 응답이나 함수다."""
    from backend.executor.adapters.anthropic_api import MessagesRelay

    hook = hook or Hook()

    async def go():
        handler = upstream if callable(upstream) else (lambda req: upstream)
        relay = MessagesRelay(hook, model="deep-1", url="https://models.test/v1/", key="sk-real", output_cap=16384, transport=httpx.MockTransport(handler))
        async with relay, httpx.AsyncClient(base_url=relay.address, headers={"x-api-key": relay.token}, timeout=10, trust_env=False) as client:
            return await use(relay, client), relay
    got, relay = asyncio.run(go())
    return got, relay, hook


def _streamed(*events):
    return httpx.Response(200, content=_sse(events or ANSWER).encode(), headers={"content-type": "text/event-stream"})


def test_the_relay_sends_the_request_with_the_real_key_and_hands_the_answer_back_unchanged():
    """프로그램은 진짜 키를 모르고, 벤더는 프로그램이 스스로 붙인 신원을 받지 않는다. 출력 상한은 승인한 값으로 줄고, 예약한 본문이 곧 보낸 본문이다."""
    seen = []

    def upstream(req):
        seen.append(req)
        return _streamed()

    async def use(relay, client):
        extra = {"x-deepseek-harness-user-id": "me", "x-deepseek-harness-session-id": "s1", "anthropic-beta": "files-api-2025-04-14"}
        first = await client.post("/v1/messages", json={**ASK, "system": "한국어로"}, headers=extra)
        beta = {"anthropic-beta": "files-api-2025-04-14,mid-conversation-tool-changes-2026-07-01"}
        return first, await client.post("/v1/messages", json={**ASK, "max_tokens": 90}, headers=beta), relay.token

    (first, second, token), relay, hook = _relayed(upstream, use)
    assert first.status_code == second.status_code == 200 and first.content == _sse(ANSWER).encode()
    assert first.headers["content-type"] == "text/event-stream"
    assert [str(r.url) for r in seen] == ["https://models.test/v1/messages"] * 2 and {r.headers["x-api-key"] for r in seen} == {"sk-real"}
    assert token not in str([(r.headers.raw, r.content) for r in seen])
    assert not any(name.startswith("x-deepseek") for r in seen for name in r.headers)
    assert "anthropic-beta" not in seen[0].headers and seen[1].headers["anthropic-beta"] == "mid-conversation-tool-changes-2026-07-01"
    sent = [json.loads(r.content) for r in seen]
    assert sent == hook.asked and [b["max_tokens"] for b in sent] == [16384, 90] and sent[0]["system"] == "한국어로"
    assert hook.settled == [({"input_tokens": 20, "cache_read_input_tokens": 5, "output_tokens": 3}, "end_turn")] * 2
    assert relay.tokens() == {"input": 50, "output": 6, "cached": 10, "total": 56, "requests": 2}
    assert relay.denied is None and relay.failure is None


def test_the_relay_answers_only_the_program_it_was_opened_for():
    """이 PC 의 다른 프로그램은 열쇠를 모른다. 모델을 부르는 요청 말고는 아무것도 벤더에 가지 않는다 - 파일 올리기도 그렇다."""
    async def pieces():
        yield b"{}"

    async def head_only(relay, *lines):
        reader, writer = await asyncio.open_connection("127.0.0.1", int(relay.address.rpartition(":")[2]))
        writer.write("\r\n".join(["POST /v1/messages HTTP/1.1", f"x-api-key: {relay.token}", *lines, "", ""]).encode())
        writer.write_eof()
        said = await reader.read()
        writer.close()
        return said[9:12].decode()

    async def use(relay, client):
        asked = [client.build_request("POST", "/v1/messages", json=ASK, headers={"x-api-key": "sk-real"}),
                 client.build_request("POST", "/v1/files", content=b"x" * 200_000), client.build_request("GET", "/v1/messages"),
                 client.build_request("GET", "/v1/models"), client.build_request("POST", "/v1/messages/count_tokens", json=ASK),
                 client.build_request("POST", "/v1/messages", content=pieces())]
        codes = [(await client.send(req)).status_code for req in asked]
        sizes = [[f"content-length: {relay.BODY + 1}"], ["content-length: 1", "content-length: 1"], ["content-length: -1"], ["content-length: 5"]]
        return codes, [await head_only(relay, *lines) for lines in sizes]

    (codes, sizes), relay, hook = _relayed(lambda req: pytest.fail("nothing may leave"), use)
    assert codes == [401, 404, 404, 404, 404, 411] and sizes == ["413", "411", "411", ""]      # 마지막은 본문을 다 보내지 않고 떠났다
    assert hook.asked == [] and relay.tokens() == {}


@pytest.mark.parametrize("change, word", [
    ({"model": "deep-1-pro"}, "only deep-1 is approved"),
    ({"stream": False}, "streamed"),
    ({"service_tier": "priority"}, "service_tier"),
    ({"tools": [{"type": "web_search_20250305", "name": "web_search"}]}, "web_search_20250305"),
    ({"tools": [{"type": ""}]}, "tool"),
    ({"system": [{"type": "document"}]}, "document"),
    ({"messages": "hi"}, "messages"),
    ({"messages": [{"role": "user", "content": [{"type": "document", "source": {"type": "url", "url": "https://a.test"}}]}]}, "document"),
    ({"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "file", "file_id": "f1"}}]}]}, "image by reference"),
    ({"messages": [{"role": "user", "content": [{"type": "image", "source": "https://a.test/a.png"}]}]}, "image by reference"),
    ({"messages": [{"role": "user", "content": [{"type": "tool_result", "content": [{"type": "image", "source": {"type": "url"}}]}]}]}, "image by reference"),
    ({"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "application/pdf", "data": "QUJD"}}]}]}, "another kind"),
    ({"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ["QUJD"]}}]}]}, "another kind"),
    ({"messages": [{"role": "user", "content": [{"type": "tool_result", "content": [{"type": "image", "source": {"type": "base64", "data": "QUJD"}}]}]}]}, "another kind"),
    ({"messages": [{"role": "user", "content": [{"type": "server_tool_use"}]}]}, "server_tool_use"),
    ({"messages": [{"role": "system", "content": [{"type": "tool_addition", "tool": {"type": "web_search_20250305", "name": "web_search"}}]}]}, "unlisted tool"),
    ({"messages": [{"role": "system", "content": [{"type": "tool_addition", "tool": "web_search"}]}]}, "unlisted tool"),
    ({"messages": [{"role": "system", "content": [{"type": "tool_addition", "tool": {"type": "tool_reference", "name": "web_search"}}]}]}, "unlisted tool"),
    ({"tools": [{"name": "read"}], "messages": [{"role": "system", "content": [{"type": "tool_removal", "tool": {"type": "tool_reference", "name": "write"}}]}]}, "unlisted tool"),
    ({"messages": [{"role": "user", "content": [{"type": ""}]}]}, "block"),
])
def test_the_relay_does_not_send_what_it_cannot_cap(change, word):
    """본문의 바이트가 입력 토큰의 상한이다. 벤더가 스스로 더하는 것(제 도구 · 올려 둔 파일 · 주소로 적은 그림)과 모르는 칸은 그 상한 밖이다."""
    async def use(relay, client):
        return await client.post("/v1/messages", json={**ASK, **change})

    got, relay, hook = _relayed(lambda req: pytest.fail("nothing may leave"), use)
    assert got.status_code == 400 and word in got.json()["error"]["message"] and hook.asked == []
    assert relay.failure == f"api: {got.json()['error']['message']}" and relay.tokens() == {}


def test_the_relay_takes_everything_the_program_really_sends():
    """2026-12-28 에 dsh 0.3 의 소스에서 읽은 꼴 전부 - 생각 · 도구 · 도구를 도중에 더하고 빼는 블록 · 도구 결과 속의 그림."""
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
    body = {**ASK, "system": "s", "temperature": 0.2, "stop_sequences": ["x"], "thinking": {"type": "enabled"}, "output_config": {"effort": "high"},
            "tools": [{"name": "read", "description": "d", "input_schema": {"type": "object"}, "defer_loading": True}],
            "messages": [{"role": "system", "content": [{"type": "tool_addition", "tool": {"type": "tool_reference", "name": "read"}}]},
                         {"role": "user", "content": [{"type": "text", "text": "a"}, picture]},
                         {"role": "assistant", "content": [{"type": "thinking", "thinking": "t", "signature": "s"},
                                                           {"type": "tool_use", "id": "1", "name": "read", "input": {}}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": [picture, {"type": "text", "text": "b"}]},
                                                      {"type": "tool_removal", "tool": {"type": "tool_reference", "name": "read"}}]}]}

    async def use(relay, client):
        return await client.post("/v1/messages", json=body)

    got, _relay, hook = _relayed(_streamed(), use)
    assert got.status_code == 200 and hook.asked == [{**body, "max_tokens": 16384}]


def test_a_text_cut_in_the_middle_of_a_letter_still_goes_out():
    """도구의 출력을 자르다 이모지가 반으로 갈리면 JSON 에는 짝 없는 서로게이트가 온다. 고치고 나서 이름이 같아진 두 칸은 하나만 간다 - 예약한 본문이 곧 보낸 본문이다."""
    sent = []

    def upstream(req):
        sent.append(req.content.decode())
        return _streamed()

    async def use(relay, client):
        tool = {"name": "t", "input_schema": {"\ud83d": "x" * 5000, "\ufffd": 1}}
        cut = json.dumps({**ASK, "system": "\ud83d end 한", "tools": [tool]}).encode()
        return await client.post("/v1/messages", content=cut)

    got, _relay, hook = _relayed(upstream, use)
    assert got.status_code == 200 and hook.asked[0]["system"] == "\ufffd end 한" and hook.asked[0]["tools"][0]["input_schema"] == {"\ufffd": 1}
    assert sent == [json.dumps(hook.asked[0], ensure_ascii=False, separators=(",", ":"))]


def test_a_refused_request_is_not_sent_and_the_reason_is_kept_word_for_word():
    async def use(relay, client):
        return await client.post("/v1/messages", json=ASK)

    why = "api: spend limit reached (the approved budget is used up)"
    got, relay, hook = _relayed(lambda req: pytest.fail("nothing may leave"), use, Hook(deny=why))
    assert got.status_code == 402 and got.json()["error"]["message"] == why
    assert relay.denied == why and relay.tokens() == {} and hook.settled == []


def test_an_error_answer_goes_back_as_it_came_and_counts_as_spent():
    """벤더의 오류는 상태와 글 그대로다 - 프로그램이 스스로 읽고 다시 할지 정한다. 얼마가 나갔는지 모르므로 예약액을 쓴 것으로 센다. 다음 답이 오면 까닭은 지운다."""
    answers = [httpx.Response(429, json={"error": {"message": "slow down"}}, headers={"retry-after": "7", "x-other": "1"}), _streamed()]

    async def use(relay, client):
        first = await client.post("/v1/messages", json=ASK)
        return first, relay.failure, await client.post("/v1/messages", json=ASK)

    (first, why, second), relay, hook = _relayed(lambda req: answers.pop(0), use)
    assert (first.status_code, first.json(), first.headers["retry-after"]) == (429, {"error": {"message": "slow down"}}, "7") and "x-other" not in first.headers
    assert why.startswith("api 429: ") and "slow down" in why
    assert second.status_code == 200 and relay.failure is None and hook.settled[0] == (None, None)
    assert relay.tokens() == {"input": 25, "output": 3, "cached": 5, "total": 28, "requests": 2, "incomplete": True}


def test_a_model_that_cannot_be_reached_is_an_answer_too():
    async def use(relay, client):
        return await client.post("/v1/messages", json=ASK)

    def refused(req):
        raise httpx.ConnectError("refused")

    got, relay, hook = _relayed(refused, use)
    assert got.status_code == 502 and relay.failure == "api connection failed: refused" and hook.settled == [(None, None)]
    assert "models.test" not in got.text


def test_a_vendor_that_repeats_the_key_tells_it_neither_to_the_program_nor_to_the_record():
    """프로그램은 진짜 키를 모른다 - 벤더가 오류에 되뇌어도 그렇다. 까닭의 글은 실행 기록에도 실린다."""
    async def use(relay, client):
        return await client.post("/v1/messages", json=ASK)

    def unreachable(req):
        raise httpx.ConnectError(f"refused with {req.headers['x-api-key']}")

    for upstream in (lambda req: httpx.Response(401, json={"error": {"message": f"bad key {req.headers['x-api-key']}"}}), unreachable):
        got, relay, _hook = _relayed(upstream, use)
        assert "[key]" in relay.failure and "sk-real" not in got.text + relay.failure and relay.unsaid("bad key sk-real") == "bad key [key]"


@pytest.mark.parametrize("size", [1, 3, 7, 10_000])
@pytest.mark.parametrize("then", [None, "broken"])
def test_an_error_inside_the_answer_does_not_carry_the_key_either(size, then):
    """답이 시작된 뒤의 오류는 답의 조각으로 온다. 프로그램은 그 글을 대화의 기록에 적는다 - 키가 두 조각에 걸쳐 와도 가린다. 까닭은 벤더의 말이다."""
    events = [*ANSWER[:2], {"type": "error", "error": {"type": "authentication_error", "message": "key sk-real was revoked"}}]
    whole = _sse(events).encode() + b"data: the last line, sk-real"
    pieces = [whole[at:at + size] for at in range(0, len(whole), size)]
    heard = []

    async def use(relay, client):
        try:
            async with client.stream("POST", "/v1/messages", json=ASK) as got:
                async for piece in got.aiter_bytes():
                    heard.append(piece)
        except httpx.RemoteProtocolError:
            heard.append(b"cut")

    _got, relay, hook = _relayed(httpx.Response(200, stream=Flow(*pieces, then=_broken if then else None)), use)
    said = _sse(events).encode().replace(b"sk-real", b"[key]")
    assert b"".join(heard) == said + (b"cut" if then else b"data: the last line, [key]")
    assert relay.failure == "api error: key [key] was revoked" and hook.settled == [(None, None)]


@pytest.mark.parametrize("last", [{}, {"cache_read_input_tokens": None, "input_tokens": None}, {"cache_read_input_tokens": 0, "input_tokens": 0}, {"cache_read_input_tokens": 900}])
def test_a_count_that_comes_empty_or_smaller_later_does_not_make_the_input_free(last):
    """사용량은 누적이다. 끝 사건의 빈 칸이 앞의 수를 지우면 캐시에서 읽은 입력을 정산하지 않는다."""
    start = {"type": "message_start", "message": {"usage": {"input_tokens": 20, "cache_read_input_tokens": 900, "output_tokens": 1}}}
    end = {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3, **last}}

    async def use(relay, client):
        return await client.post("/v1/messages", json=ASK)

    _got, relay, hook = _relayed(_streamed(start, end, ANSWER[-1]), use)
    assert hook.settled == [({"input_tokens": 20, "cache_read_input_tokens": 900, "output_tokens": 3}, "end_turn")]
    assert relay.tokens() == {"input": 920, "output": 3, "cached": 900, "total": 923, "requests": 1}


def test_nothing_is_sent_once_the_relay_is_closed():
    """닫는 동안 이 PC 가 받아 둔 접속은 닫은 뒤에 넘어온다. 호출은 이미 끝났으므로 그 요청은 벤더에 가지 않는다."""
    import socket

    async def after(turns):
        sent, closed = [], []

        def upstream(req):
            sent.append(bool(closed))
            return _streamed()

        from backend.executor.adapters.anthropic_api import MessagesRelay

        relay = MessagesRelay(Hook(), model="deep-1", url="https://models.test/v1", key="sk-real", output_cap=16, transport=httpx.MockTransport(upstream))
        async with relay:
            asked = json.dumps(ASK).encode()
            with socket.create_connection(("127.0.0.1", int(relay.address.rpartition(":")[2])), timeout=5) as early:
                early.sendall(f"POST /v1/messages HTTP/1.1\r\nx-api-key: {relay.token}\r\ncontent-length: {len(asked)}\r\n\r\n".encode() + asked)
                for _ in range(turns):
                    await asyncio.sleep(0)
                await relay.__aexit__()
                closed.append(True)
                await asyncio.sleep(0.05)
        return sent, len(relay._open)

    for turns in range(6):
        sent, left = asyncio.run(after(turns))
        assert True not in sent and left == 0, turns


class Flow(httpx.AsyncByteStream):
    """벤더의 흐르는 답 - 조각을 차례로 주고, 끝에서 `then` 을 한다. 닫혔는지 적는다."""

    def __init__(self, *pieces, then=None):
        self.pieces, self.then, self.closed = pieces, then, False

    async def __aiter__(self):
        for piece in self.pieces:
            yield piece
        if self.then is not None:
            await self.then()

    async def aclose(self):
        self.closed = True


async def _broken():
    raise httpx.ReadError("cut")


@pytest.mark.parametrize("events, then", [(ANSWER[:2], _broken), (ANSWER[:3], _broken), (ANSWER[:2], None),
                                          ([*ANSWER[:3], {"type": "error", "error": {"message": "overloaded"}}], None)])
def test_an_answer_cut_in_the_middle_counts_as_spent(events, then):
    """끝까지 오지 않은 답은 얼마를 썼는지 모른다. 연결이 끊긴 것은 받는 쪽에도 끊긴 것으로 보인다 - 다 온 답처럼 끝맺지 않는다."""
    async def use(relay, client):
        try:
            return (await client.post("/v1/messages", json=ASK)).content
        except httpx.RemoteProtocolError:
            return "cut"

    got, relay, hook = _relayed(httpx.Response(200, stream=Flow(_sse(events).encode(), then=then)), use)
    assert got == ("cut" if then else _sse(events).encode())
    assert [usage for usage, _finish in hook.settled] == [None] and relay.tokens() == {"input": 0, "output": 0, "total": 0, "requests": 1, "incomplete": True}


def test_the_bill_is_settled_before_the_program_hears_the_end():
    """프로그램은 끝 표지를 보면 곧바로 다음 요청을 보낸다. 앞 요청의 예약이 그때도 걸려 있으면 남은 몫이 있는데도 거절된다."""
    async def forever():
        await asyncio.Event().wait()

    flow = Flow(_sse(ANSWER[:2]).encode(), _sse(ANSWER[2:]).encode(), then=forever)

    async def use(relay, client):
        async with client.stream("POST", "/v1/messages", json=ASK) as got:
            async for piece in got.aiter_bytes():
                if b"message_stop" in piece:
                    return list(hook.settled)

    hook = Hook()
    settled, _relay, _hook = _relayed(httpx.Response(200, stream=flow), use, hook)
    assert settled == [({"input_tokens": 20, "cache_read_input_tokens": 5, "output_tokens": 3}, "end_turn")] == hook.settled and flow.closed


@pytest.mark.parametrize("leaves", ["program", "relay"])
def test_a_request_ends_when_the_program_or_the_call_ends(leaves):
    """프로그램이 죽거나 호출이 끝나면 벤더와의 연결도 끊는다 - 아무도 읽지 않을 답이 계속 만들어지지 않게. 쓴 것으로 센다."""
    async def forever():
        await asyncio.Event().wait()

    flow, left = Flow(_sse(ANSWER[:2]).encode(), then=forever), []

    async def use(relay, client):
        async with client.stream("POST", "/v1/messages", json=ASK) as got:
            async for _piece in got.aiter_bytes():
                break
            if leaves == "relay":
                await relay.__aexit__()
                left.append(flow.closed)
        for _ in range(200):
            if flow.closed:
                break
            await asyncio.sleep(0.01)
        return flow.closed

    closed, relay, hook = _relayed(httpx.Response(200, stream=flow), use)
    assert closed and hook.settled == [(None, None)] and relay.tokens()["incomplete"] is True and left in ([], [True])


def test_a_program_that_leaves_while_the_budget_is_asked_gets_the_reservation_back():
    import threading

    asked, may = threading.Event(), threading.Event()

    class Slow(Hook):
        def reserve(self, body):
            asked.set()
            may.wait(5)
            return super().reserve(body)

    async def use(relay, client):
        sending = asyncio.ensure_future(client.post("/v1/messages", json=ASK))
        await asyncio.to_thread(asked.wait, 5)
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        await asyncio.sleep(0.05)
        may.set()
        for _ in range(200):
            if hook.returned:
                break
            await asyncio.sleep(0.01)

    hook = Slow()
    _relayed(lambda req: pytest.fail("nothing may leave"), use, hook)
    assert hook.returned == 1 and hook.settled == []
