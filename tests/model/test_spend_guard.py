"""요청 층의 훅 - 보내기 전에 최악 비용을 예약하고 응답 뒤 원시 사용량으로 정산한다 (Nebula N1 design §6.4, 밀폐 · `httpx.MockTransport` · 합성 단가).

훅(`spend_guard.Guard`)은 노드 명세의 비공개 칸 `_spend_guard` 로 어댑터에 건네진다. 이 파일은 어댑터의 모든 전송 자리(`_post` · `_stream_round` · `_stream_once` · Anthropic 의 `_once` ·
`_stream`)가 같은 규칙을 지키는지 잰다: 남은 몫보다 비싼 요청은 **보내지 않고**, 사용량을 모르거나 보낸 뒤 끊긴 요청은 예약액을 쓴 것으로 세며, 상한에서 끊긴 응답은 D116 의 실패로
바뀌기 **전**의 원시 값으로 정산된다. 훅이 없으면 요청은 지금과 바이트로 같다.
"""
from __future__ import annotations

import asyncio
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from backend import audit, spend_gate as gate, spend_guard as sg, spend_ledger as ledger
from backend.executor.adapters import base
from backend.executor.adapters.anthropic_api import AnthropicAdapter, MessagesRelay
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.executor.team_runner import _state_for_status
from _spend_helpers import Clock, Wire, chat_ok, make_approval, paid_entry
from _optional import needs

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

OAI = paid_entry(max_tokens=500)
ANT = paid_entry("claude-test-api", model="claude-test", fmt="anthropic", max_tokens=500)
WS = Path(".")


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")


def pair_of(entry):
    return gate.make_pair(agent_id="paid-agent", harness=entry["id"], model=gate.effective_model(entry))


def guard_with(budget: int, entry=OAI, **kw):
    doc = make_approval(scope="chat_session", entry=entry, approved_milli=budget, key=f"k{budget}-{kw.get('tag', '')}")
    return sg.Guard(doc["approval_id"], pair_of(entry), entry, since=gate.since_day(doc) or None, **{k: v for k, v in kw.items() if k != "tag"}), doc


def call(adapter, guard=None, *, node=None, on_progress=None, prompt="hello"):
    spec = {"id": "n", "model": {"id": adapter.model_entry["id"]}, **(node or {})}
    if guard is not None:
        spec["_spend_guard"] = guard
    return asyncio.run(adapter.call(prompt, spec, WS, timeout=10, on_progress=on_progress))


def today() -> str:
    return ledger.day_of(ledger.now())


def ledger_lines(kind: str | None = None, day: str | None = None) -> list[dict]:
    path = ledger.day_path(day or today())
    rows = [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip()] if path.exists() else []
    return [r for r in rows if kind is None or r["kind"] == kind]


def sse(*events: dict, done: bool = True) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


# ═══ 바이트 · 출력 상한 ═════════════════════════════════════════════════════
def test_without_a_guard_the_openai_compat_body_is_byte_identical_to_today():
    wire = Wire(chat_ok())
    res = asyncio.run(OpenAICompatAdapter(OAI, transport=wire.transport).call("hello", {"id": "n", "model": {"id": OAI["id"]}}, WS, timeout=10, system_prompt="be brief"))
    assert res.ok
    assert json.dumps(wire.requests[0], sort_keys=True) == '{"messages": [{"content": "be brief", "role": "system"}, {"content": "hello", "role": "user"}], "model": "paid-model"}'
    assert "max_tokens" not in wire.requests[0]                                                    # 훅이 없으면 출력 상한도 싣지 않는다
    assert ledger_lines() == []                                                                    # 장부에도 아무것도 쓰지 않는다


def test_without_a_guard_the_anthropic_body_is_byte_identical_to_today():
    wire = Wire({"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 3, "output_tokens": 2}, "stop_reason": "end_turn"})
    res = asyncio.run(AnthropicAdapter(ANT, transport=wire.transport).call("hello", {"id": "n", "model": {"id": ANT["id"]}}, WS, timeout=10))
    assert res.ok and json.dumps(wire.requests[0], sort_keys=True) == '{"max_tokens": 500, "messages": [{"content": "hello", "role": "user"}], "model": "claude-test"}'
    assert ledger_lines() == []


@pytest.mark.parametrize("image", [
    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 1_400_000}},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 1_400_000}},
])
def test_an_image_in_the_body_is_reserved_at_the_per_image_ceiling_not_its_base64_length(image):
    """요청에 실린 그림(D585)은 base64 바이트가 아니라 장당 상한(`inline_images.TOKEN_CEILING`)으로 잰다 — 1MB 그림 하나가 140만 토큰으로 잡혀 하루 상한에
    걸리지 않게. 그림을 뺀 나머지는 지금처럼 바이트로 재고, 잰다고 보낼 본문이 바뀌지 않는다."""
    from backend import inline_images

    guard, _doc = guard_with(1000)
    body = {"model": "paid-model", "max_tokens": 500, "messages": [{"role": "user", "content": [{"type": "text", "text": "hello"}, image]}]}
    sent = json.dumps(body)
    bare = {"type": image["type"], **({"source": {**image["source"], "data": ""}} if "source" in image else {})}

    def size_of(part):
        return len(json.dumps({**body, "messages": [{"role": "user", "content": [{"type": "text", "text": "hello"}, part]}]}, ensure_ascii=False).encode())

    size = size_of(bare)
    assert guard.bound(body) == ledger.milli_ceil(((size + 16 + 64 + inline_images.TOKEN_CEILING) / 1e6 * 1.0 + 500 / 1e6 * 4.0))
    assert json.dumps(body) == sent
    # 끝점이 장당 최댓값을 밝혔으면(`catalog.image_tokens`) 그 값으로 예약한다 — 장당 1천 토큰 남짓 쓰는 모델의 턴이 그림 몇 장에 승인액을 넘지 않게
    priced, _doc = guard_with(1000, entry={**OAI, "catalog": {"image_tokens": 1024}}, tag="img")
    assert priced.bound(body) == ledger.milli_ceil(((size + 16 + 64 + 1024) / 1e6 * 1.0 + 500 / 1e6 * 4.0))
    # 비우는 것은 그림의 자료뿐이다 - 그 곁에 적힌 글은 그림값에 묻히지 않고 바이트로 센다
    for name in ("title", "source" if image["type"] == "image_url" else "image_url"):               # 다른 종류의 그림 칸 이름을 빌린 글도 그렇다
        beside = {**body, "messages": [{"role": "user", "content": [{"type": "text", "text": "hello"}, {**image, name: "x" * 100_000}]}]}
        assert priced.bound(beside) == ledger.milli_ceil(((size_of({**bare, name: "x" * 100_000}) + 16 + 64 + 1024) / 1e6 * 1.0 + 500 / 1e6 * 4.0)) > 100, name


def test_an_image_a_tool_returned_is_reserved_like_any_other_image():
    """에이전트가 읽은 그림 파일은 도구의 결과 안에 실린다(D880). 거기서도 base64 를 글로 재지 않는다."""
    from backend import inline_images

    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 1_400_000}}

    def body(image):
        return {"model": "claude-test", "max_tokens": 500, "messages": [
            {"role": "user", "content": [image, {"type": "tool_result", "tool_use_id": "t", "content": [image, {"type": "text", "text": "seen"}]},
                                         {"type": "tool_result", "tool_use_id": "u", "content": "plain"}]}]}
    guard, _doc = guard_with(1000, ANT, tag="inner")
    asked = body(picture)
    sent = json.dumps(asked)
    size = len(json.dumps(body({"type": "image", "source": {**picture["source"], "data": ""}}), ensure_ascii=False).encode())
    assert guard.bound(asked) == ledger.milli_ceil((size + 16 + 64 + 2 * inline_images.TOKEN_CEILING) / 1e6 * 1.0 + 500 / 1e6 * 4.0)
    assert json.dumps(asked) == sent


def test_the_output_cap_is_carried_only_when_a_guard_is_present_and_it_is_the_entrys_own():
    wire = Wire(chat_ok(), chat_ok())
    ad = OpenAICompatAdapter(OAI, transport=wire.transport)
    call(ad)
    guard, _ = guard_with(1000)
    call(ad, guard)
    assert "max_tokens" not in wire.requests[0] and wire.requests[1]["max_tokens"] == 500
    default = paid_entry(max_tokens=None)
    wire2 = Wire(chat_ok())
    g2, _ = guard_with(2000, default, tag="d")
    call(OpenAICompatAdapter(default, transport=wire2.transport), g2)
    assert wire2.requests[0]["max_tokens"] == gate.DEFAULT_OUTPUT_CAP                              # 엔트리가 정하지 않았으면 기본 상한을 싣는다


# ═══ 예약 · 정산 ═══════════════════════════════════════════════════════════
def test_the_guard_reserves_the_worst_case_of_the_body_it_sends_then_settles_from_the_usage():
    guard, doc = guard_with(1000)
    wire = Wire(chat_ok(prompt=10, completion=5))
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard)
    assert res.ok and wire.sent == 1
    reserved = ledger_lines("request.reserve")[0]
    assert reserved["usd_milli"] == guard.bound(wire.requests[0])                                  # 보낸 본문으로 잰 최악 비용이다
    assert reserved["usd_milli"] == ledger.milli_ceil(((len(json.dumps(wire.requests[0], ensure_ascii=False).encode()) + 16 + 64) / 1e6 * 1.0 + 500 / 1e6 * 4.0))
    settled = ledger_lines("request.settle")[0]
    assert settled["usd_milli"] == ledger.milli_ceil((10 * 1.0 + 5 * 4.0) / 1e6) == 1 and settled["unknown"] is False
    assert settled["usage"] == {"prompt_tokens": 10, "completion_tokens": 5} and settled["finish"] == "stop"
    assert settled["returned_usd_milli"] == reserved["usd_milli"] - 1                               # 쓰지 않은 몫은 승인으로 돌아온다
    assert ledger.status(doc["approval_id"])["R"] == 1000 - 1


def test_a_request_dearer_than_the_remaining_share_is_not_sent_and_the_error_has_a_fixed_prefix():
    guard, _ = guard_with(1)
    wire = Wire(chat_ok())
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard)
    assert not res.ok and wire.sent == 0 and ledger_lines("request.reserve") == []                  # 전송 0 - 예약 줄도 없다
    assert res.error.startswith(gate.SPEND_LIMIT_PREFIX) and "approved budget is used up" in res.error
    # 이 문장은 쿼터 · 인증 · 대화상자 · 사용량 한도의 낱말과 겹치지 않는다 - 겹치면 러너가 폴백을 걸거나 쿼터 소진으로 읽는다
    assert not base.is_quota_error(res.error) and not base.is_auth_error(res.error) and not base.is_dialog_error(res.error)
    from backend.usage_limit import is_usage_limit_error

    assert not is_usage_limit_error(res.error)
    assert base.is_cost_refusal(res.error) and base.is_no_retry_error(res.error) and base.cost_refusal_code(res.error) == "spend_limit_reached"
    assert _state_for_status("failed", res.error) == ("failed", {"reason": "spend_limit_reached"})   # 상태 어휘는 그대로(failed)이고 까닭만 reason 에 싣는다


@pytest.mark.parametrize("code,reason", [("approval_exhausted", "approved budget is used up"), ("daily_cap", "daily spend cap"), ("approval_not_live", "no longer active"),
                                         ("approval_expired", "has expired"), ("pair_closed", "closed for today"), ("ledger_unavailable", "could not be written"),
                                         ("output_cap_missing", "no output cap")])
def test_every_denial_keeps_the_fixed_prefix_and_is_a_cost_refusal(code, reason):
    denied = sg.denial(code)
    assert denied.error.startswith(gate.SPEND_LIMIT_PREFIX) and reason in denied.error and base.is_cost_refusal(denied.error)


def test_a_day_changed_denial_asks_for_a_new_approval_instead_of_claiming_the_limit():
    denied = sg.denial("day_changed")
    assert denied.error == f"{gate.NEEDS_COST_APPROVAL}: day_changed" and base.is_cost_refusal(denied.error) and base.cost_refusal_code(denied.error) == gate.NEEDS_COST_APPROVAL


def test_a_body_without_an_output_cap_is_not_sent():
    guard, _ = guard_with(1000)
    assert guard.bound({"model": "m", "messages": [{"role": "user", "content": "x"}]}) == -1
    denied = guard.reserve({"model": "m", "messages": []})
    assert isinstance(denied, sg.Denied) and denied.code == "output_cap_missing"


def test_unknown_usage_counts_the_reservation_as_spent():
    guard, doc = guard_with(1000)
    no_usage = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
    res = call(OpenAICompatAdapter(OAI, transport=Wire(no_usage).transport), guard)
    assert res.ok
    line = ledger_lines("request.settle")[0]
    assert line["unknown"] is True and line["usd_milli"] == ledger_lines("request.reserve")[0]["usd_milli"] and line["returned_usd_milli"] == 0
    assert ledger.approval_spend(doc["approval_id"])["unknown"] == 1


@pytest.mark.parametrize("failure", ["timeout", "connect", "http500", "badjson", "notobject"])
def test_a_request_that_was_sent_and_then_failed_stays_counted_as_spent(failure):
    def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if failure == "connect":
            raise httpx.ConnectError("down", request=request)
        if failure == "http500":
            return httpx.Response(500, text="upstream blew up")
        if failure == "badjson":
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, json=["a list"])

    guard, doc = guard_with(1000)
    res = call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard)
    assert not res.ok
    reserved, settled = ledger_lines("request.reserve")[0], ledger_lines("request.settle")[0]
    assert settled["unknown"] is True and settled["usd_milli"] == reserved["usd_milli"]               # 보낸 뒤의 실패는 예약액을 쓴 것으로 센다
    assert ledger.today_summary()["spent_usd_milli"] == reserved["usd_milli"]


def test_a_reservation_settles_or_releases_exactly_once():
    guard, doc = guard_with(1000)
    body = {"model": "paid-model", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}]}
    first = guard.reserve(body)
    assert isinstance(first, sg.Reservation)
    out = first.settle({"prompt_tokens": 3, "completion_tokens": 2}, "stop")
    assert first.settle({"prompt_tokens": 999, "completion_tokens": 999}, "stop") is out             # 두 번째는 아무것도 하지 않는다
    assert len(ledger_lines("request.settle")) == 1
    second = guard.reserve(body)
    second.release()
    second.release()
    freed = ledger_lines("request.settle")[1]
    assert freed.get("released") is True and freed["usd_milli"] == 0 and freed["returned_usd_milli"] == second.usd_milli
    assert guard.reservations == [first, second]
    assert ledger.status(doc["approval_id"])["R"] == 1000 - (first.usd_milli - out["returned"])


def test_a_ledger_that_cannot_be_written_stops_the_request_before_it_leaves(monkeypatch):
    guard, _ = guard_with(1000)
    wire = Wire(chat_ok())
    monkeypatch.setattr(ledger, "request_reserve", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard)
    assert not res.ok and wire.sent == 0 and "could not be written" in res.error and res.error.startswith(gate.SPEND_LIMIT_PREFIX)


def test_a_settle_that_cannot_be_written_never_raises_and_the_reservation_stays_counted(monkeypatch):
    guard, doc = guard_with(1000)
    monkeypatch.setattr(ledger, "request_settle", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    res = call(OpenAICompatAdapter(OAI, transport=Wire(chat_ok()).transport), guard)
    assert res.ok                                                                                  # 응답은 이미 왔다 - 정산 실패가 호출을 죽이지 않는다
    assert ledger.approval_spend(doc["approval_id"])["inflight"] == ledger_lines("request.reserve")[0]["usd_milli"]


# ═══ 상한에서 끊긴 응답은 원시 값으로 정산된다 ════════════════════════════════
def test_a_json_response_cut_at_the_cap_settles_from_its_raw_usage_not_the_reservation():
    guard, _ = guard_with(1000)
    res = call(OpenAICompatAdapter(OAI, transport=Wire(chat_ok(finish="length", prompt=20, completion=500)).transport), guard)
    assert not res.ok and "truncated" in res.error                                                 # D116 - 어댑터 결과는 여전히 실패다
    settled = ledger_lines("request.settle")[0]
    assert settled["finish"] == "length" and settled["usage"]["completion_tokens"] == 500 and settled["unknown"] is False
    assert settled["usd_milli"] == ledger.milli_ceil((20 * 1.0 + 500 * 4.0) / 1e6) and settled["usd_milli"] < ledger_lines("request.reserve")[0]["usd_milli"] + 1


def test_a_stream_cut_at_the_cap_settles_from_its_raw_usage_without_progress_callback():
    guard, _ = guard_with(1000)
    handler = lambda r: sse({"choices": [{"index": 0, "delta": {"content": "long"}}]},                # noqa: E731
                            {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}], "usage": {"prompt_tokens": 7, "completion_tokens": 400}})
    res = call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert not res.ok and "truncated" in res.error
    settled = ledger_lines("request.settle")[0]
    assert settled["finish"] == "length" and settled["usage"] == {"prompt_tokens": 7, "completion_tokens": 400}


@needs("backend.mcp")
def test_a_tool_round_stream_cut_at_the_cap_settles_from_its_raw_usage(monkeypatch):
    from backend.mcp import toolbelt

    class Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            raise AssertionError("no tool call is expected")

        async def aclose(self):
            return None

    async def fake_open(ids):
        return Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    guard, _ = guard_with(1000)
    handler = lambda r: sse({"choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": "length"}], "usage": {"prompt_tokens": 9, "completion_tokens": 450}})  # noqa: E731
    res = call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard, node={"mcp": ["platform:del:c"]}, on_progress=lambda ev: None)
    assert not res.ok
    settled = ledger_lines("request.settle")[0]
    assert settled["finish"] == "length" and settled["usage"]["completion_tokens"] == 450


def test_an_anthropic_response_cut_at_max_tokens_settles_from_its_raw_usage():
    guard, _ = guard_with(1000, ANT, tag="a")
    cut = {"content": [{"type": "text", "text": "half"}], "usage": {"input_tokens": 11, "output_tokens": 500}, "stop_reason": "max_tokens"}
    wire = Wire(cut)
    res = call(AnthropicAdapter(ANT, transport=wire.transport), guard)
    assert not res.ok and wire.requests[0]["max_tokens"] == 500
    settled = ledger_lines("request.settle")[0]
    assert settled["finish"] == "max_tokens" and settled["usage"] == {"input_tokens": 11, "output_tokens": 500}
    assert settled["usd_milli"] == ledger.milli_ceil((11 * 1.0 + 500 * 4.0) / 1e6)


def test_an_anthropic_stream_settles_and_an_error_event_counts_as_spent():
    guard, _ = guard_with(2000, ANT, tag="s")
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 12, "output_tokens": 0}}},
              {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 6}}]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    ok = call(AnthropicAdapter(ANT, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"}))),
              guard, on_progress=lambda ev: None)
    assert ok.ok and ledger_lines("request.settle")[0]["usage"]["output_tokens"] == 6
    err = "data: " + json.dumps({"type": "error", "error": {"message": "overloaded"}}) + "\n\n"
    bad = call(AnthropicAdapter(ANT, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=err.encode(), headers={"content-type": "text/event-stream"}))),
               guard, on_progress=lambda ev: None)
    assert not bad.ok and ledger_lines("request.settle")[1]["unknown"] is True


# ═══ 한 호출 안의 여러 요청 ═════════════════════════════════════════════════
@needs("backend.mcp")
def test_every_request_inside_one_adapter_call_reserves_and_settles_on_its_own(monkeypatch):
    """도구 라운드 둘 = 요청 둘 - 예약도 정산도 요청마다 따로이고 각자 다른 요청 번호를 쓴다."""
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    class Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            return MCPCallResult(text="tool says hi")

        async def aclose(self):
            return None

    async def fake_open(ids):
        return Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    guard, doc = guard_with(1000)
    first = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 30, "completion_tokens": 4}}
    wire = Wire(first, chat_ok("done", prompt=50, completion=6))
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard, node={"mcp": ["platform:del:c"]})
    assert res.ok and wire.sent == 2 and all(b["max_tokens"] == 500 for b in wire.requests)
    reserves, settles = ledger_lines("request.reserve"), ledger_lines("request.settle")
    assert len(reserves) == 2 and len(settles) == 2 and len({r["request_ref"] for r in reserves}) == 2
    assert [s["usage"]["completion_tokens"] for s in settles] == [4, 6]
    assert reserves[1]["usd_milli"] >= reserves[0]["usd_milli"]                                    # 둘째 요청은 도구 결과가 더해져 본문이 더 크다
    assert ledger.approval_spend(doc["approval_id"])["requests"] == 2


@needs("backend.mcp")
@pytest.mark.parametrize("node", [{"mcp": ["platform:del:c"]}, {"_memory_lookup": {"server": "http://127.0.0.1:1", "key": "k", "plain": "hello"}}], ids=["mcp", "memory"])
def test_the_second_request_of_a_call_is_refused_when_the_first_used_up_the_share(monkeypatch, node):
    """기억을 찾는 호출(D799)도 같다 — 한도가 막으면 도구를 뺀 요청으로 다시 묻지도 않는다."""
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    class Belt:
        tools: list = ["t"]
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            return MCPCallResult(text="x")

        async def aclose(self):
            return None

    async def fake_open(ids, **_attached):
        return Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    probe = sg.Guard("x", pair_of(OAI), OAI)
    needed = probe.bound({"model": "paid-model", "max_tokens": 500, "messages": [{"role": "user", "content": "hello"}]})
    guard, _ = guard_with(needed + 1)                                                              # 첫 요청이 간신히 들어가는 몫
    first = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100000, "completion_tokens": 500}}                              # 쓴 몫이 커서 돌려받을 몫이 거의 없다
    wire = Wire(first, chat_ok())
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard, node=node)
    assert not res.ok and wire.sent == 1 and res.error.startswith(gate.SPEND_LIMIT_PREFIX)        # 둘째 요청은 나가지 않았다
    assert len(ledger_lines("request.reserve")) == 1


# ═══ 경고 · 닫힘 ═══════════════════════════════════════════════════════════
def test_an_overrun_is_recorded_closes_the_pair_for_the_day_and_raises_an_audit_event(monkeypatch):
    seen = []
    monkeypatch.setattr(audit, "record", lambda kind, message, **kw: seen.append((kind, kw)))
    guard, doc = guard_with(1000)
    huge = chat_ok(prompt=10, completion=2000)                                                     # 벤더가 출력 상한(500)을 어겼다 - 예약을 조금 넘는다(승인의 남은 몫은 남는다)
    res = call(OpenAICompatAdapter(OAI, transport=Wire(huge).transport), guard)
    assert res.ok
    assert [kind for kind, _ in seen] == ["spend_overrun"] and seen[0][1]["detail"]["pair"]["harness"] == OAI["id"]
    assert gate.pair_key(pair_of(OAI)) in ledger.load_day(today()).closed_pairs
    wire = Wire(chat_ok())
    again = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard)
    assert not again.ok and wire.sent == 0 and "closed for today" in again.error                   # 그날 그 짝은 더 보내지 않는다


def test_the_overrun_callback_and_a_failing_audit_never_break_the_settlement(monkeypatch):
    monkeypatch.setattr(audit, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit down")))
    got = []
    guard, _ = guard_with(1000, on_overrun=lambda g, r, over: got.append(over))
    res = call(OpenAICompatAdapter(OAI, transport=Wire(chat_ok(completion=900_000)).transport), guard)
    assert res.ok and len(got) == 1 and got[0] > 0


def test_measurement_mode_reserves_the_context_window_but_sends_the_small_cap():
    guard, _ = guard_with(5000, output_cap=16, reserve_output=100_000, tag="m")
    wire = Wire(chat_ok(finish="length", completion=16))
    call(OpenAICompatAdapter(OAI, transport=wire.transport), guard)
    assert wire.requests[0]["max_tokens"] == 16                                                    # 보내는 상한은 작다
    assert ledger_lines("request.reserve")[0]["usd_milli"] >= ledger.milli_ceil(100_000 / 1e6 * 4.0)    # 예약은 문맥 창 전체로 잡았다


def test_a_declared_peak_multiplier_scales_the_reservation():
    peaky = paid_entry("peaky-api", model="peaky", max_tokens=500, peak={"multiplier": 2.0, "utc_windows": [["00:00", "23:59"]], "weekdays": [0, 1, 2, 3, 4, 5, 6]})
    plain = paid_entry("plain-api", model="plain", max_tokens=500)
    body = {"model": "m", "max_tokens": 500, "messages": [{"role": "user", "content": "hello"}]}
    peak_guard = sg.Guard("x", pair_of(peaky), peaky)
    plain_guard = sg.Guard("x", pair_of(plain), plain)
    assert peak_guard.multiplier == 2.0 and plain_guard.multiplier == 1.0
    assert peak_guard.bound(body) >= 2 * plain_guard.bound(body) - 1                               # 시각과 상관없이 선언된 최댓값을 곱한다(올림 오차 1)


@pytest.mark.parametrize("sent, answered, times", [((9, 59), (10, 1), 2), ((5, 59), (6, 1), 2), ((9, 0), (9, 1), 2), ((11, 0), (11, 1), 1)])
def test_a_request_across_the_edge_of_the_peak_hours_is_booked_at_the_dearer_side(monkeypatch, sent, answered, times):
    """벤더가 보낸 때와 끝난 때 가운데 어느 쪽의 단가로 받는지 밝히지 않으면 비싼 쪽으로 센다 - 싼 쪽으로 세면 승인보다 많이 쓴다."""
    peaky = paid_entry("edge-api", model="edge", max_tokens=500, peak={"multiplier": 2.0, "utc_windows": [["06:00", "10:00"]], "weekdays": [0, 1, 2, 3, 4, 5, 6]})
    clock = Clock(2026, 12, 28)
    clock.now = datetime(2026, 12, 28, *sent, tzinfo=timezone.utc)
    monkeypatch.setattr(ledger, "clock", clock)
    guard, _ = guard_with(1000, entry=peaky)
    got = guard.reserve({"model": "edge", "max_tokens": 500, "messages": [{"role": "user", "content": "x" * 100_000}]})
    clock.now = datetime(2026, 12, 28, *answered, tzinfo=timezone.utc)
    settled = got.settle({"prompt_tokens": 100_000, "completion_tokens": 500}, "stop")
    assert settled["ok"] and ledger_lines("request.settle")[0]["usd_milli"] == ledger.milli_ceil((0.1 * 1.0 + 0.0005 * 4.0) * times) <= got.usd_milli


def test_the_reservation_covers_a_long_prompt_that_reaches_a_tier():
    """구간 단가가 있는 모델 - 입력 상한(본문 바이트)이 문턱에 닿으면 예약은 구간 단가로 잡는다. 기본 단가로 잡으면 정산이 예약을 넘는다(초과 → 그날 닫힘)."""
    tiered = paid_entry("tier-test-api", model="tier", max_tokens=16_384, price=(2.0, 6.0))
    tiered["pricing"]["tiers"] = [{"prompt_tokens_at_least": 200_000, "input_per_mtok": 4.0, "output_per_mtok": 12.0}]
    guard = sg.Guard("x", pair_of(tiered), tiered)
    body = {"model": "tier", "max_tokens": 16_384, "messages": [{"role": "user", "content": "x" * 210_000}]}
    settled = ledger.milli_ceil(210_000 / 1e6 * 4.0 + 16_384 / 1e6 * 12.0)                                 # 실제 토큰(바이트 수 이하)이 구간에 든 정산
    base = ledger.milli_ceil(210_000 / 1e6 * 2.0 + 16_384 / 1e6 * 6.0)
    assert guard.bound(body) >= settled > base
    short = {"model": "tier", "max_tokens": 16_384, "messages": [{"role": "user", "content": "hello"}]}
    assert guard.bound(short) < ledger.milli_ceil(16_384 / 1e6 * 12.0)                                    # 짧은 본문은 구간 단가를 예약하지 않는다


def test_the_reservation_uses_the_dated_step_now_or_starting_within_a_day(monkeypatch):
    """날짜 단계 - 측정 모드처럼 출력 예약이 큰 요청도 지금의 단계 단가로 잡고, 하루 안에 시작하는 단계면 그 단가로 잡는다(정산이 그 뒤에 올 수 있다)."""
    stepped = paid_entry("step-test-api", model="step", max_tokens=500, price=(0.75, 3.75))
    stepped["pricing"]["steps"] = [{"from": "2027-01-01", "input_per_mtok": 1.5, "output_per_mtok": 7.5}]
    clock = Clock(2026, 12, 15, 12, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    guard = sg.Guard("x", pair_of(stepped), stepped, output_cap=16, reserve_output=1_000_000)
    body = {"model": "step", "max_tokens": 16, "messages": [{"role": "user", "content": "hello"}]}
    before = guard.bound(body)
    assert ledger.milli_ceil(1_000_000 / 1e6 * 3.75) <= before < ledger.milli_ceil(1_000_000 / 1e6 * 7.5)
    clock.now = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)                                           # 단계가 하루 안에 시작한다
    eve = guard.bound(body)
    clock.now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    after = guard.bound(body)
    assert eve == after >= ledger.milli_ceil(1_000_000 / 1e6 * 7.5)
    # 연결 시험 창의 견적(`spend_diagnostic.describe`)이 읽는 짧은 요청 단가 - 지금 유효한 날짜 단계의 맨 위 단가다(예약의 하루 앞보기는 들지 않는다)
    clock.now = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
    assert (guard.rate_in, guard.rate_out) == (0.75, 3.75)
    clock.now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
    assert (guard.rate_in, guard.rate_out) == (1.5, 7.5)
    assert after >= ledger.milli_ceil(1 / 1e6 * 1.5 + 1_000_000 / 1e6 * 7.5)                              # 단계 단가의 정산을 넘지 않는다


def test_usage_helpers_keep_only_known_numeric_fields():
    assert sg.flatten_usage({"prompt_tokens": 5, "completion_tokens": 2, "weird": 9, "total_tokens": True, "prompt_tokens_details": {"cached_tokens": 3},
                             "completion_tokens_details": {"reasoning_tokens": 1}}) == {"prompt_tokens": 5, "completion_tokens": 2, "cached_tokens": 3, "reasoning_tokens": 1}
    assert sg.flatten_usage(None) == {} and sg.flatten_usage("x") == {}
    assert sg.tokens_of("openai_compat", {}) is None and sg.tokens_of("anthropic", {}) is None
    assert sg.tokens_of("openai_compat", {"prompt_tokens": 5, "completion_tokens": 2, "cached_tokens": 3}) == {"input": 5, "output": 2, "cached": 3}
    assert sg.tokens_of("anthropic", {"input_tokens": 5, "output_tokens": 2, "cache_creation_input_tokens": 1, "cache_read_input_tokens": 4}) == {"input": 10, "output": 2, "cached": 4}
    assert sg.guard_of({"_spend_guard": object()}) is None and sg.guard_of(None) is None and sg.guard_of({"_spend_guard": sg.Guard("x", {}, OAI)}) is not None


# ═══ 동시성 ════════════════════════════════════════════════════════════════
def test_four_concurrent_adapter_runs_never_push_the_day_past_the_cap():
    cap = ledger.cap_milli()
    guards = [guard_with(cap // 4, tag=f"w{i}")[0] for i in range(4)]
    peak: list[int] = []
    barrier = threading.Barrier(4)
    outcomes: list[bool] = []

    def run(guard):
        barrier.wait()
        wire = Wire(chat_ok(prompt=10, completion=5))
        adapter = OpenAICompatAdapter(OAI, transport=wire.transport)
        for _ in range(12):
            outcomes.append(call(adapter, guard).ok)
            peak.append(ledger.load_day(today()).T())

    threads = [threading.Thread(target=run, args=(g,)) for g in guards]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(peak) <= cap and ledger.load_day(today()).T() <= cap and any(outcomes)


# ═══ 불완전한 사용량 · 끊긴 스트림은 모름이다 (1회차 리뷰 P0) ═════════════════════════════════
# 입력 · 출력 중 한쪽만 있는 `usage` 를 없는 쪽 0 으로 채워 정산하면 그 몫이 승인으로 돌아가고, 같은 응답이 되풀이될수록 하드 상한을 넘겨 보내게 된다.
HALF_OAI = [{"prompt_tokens": 10}, {"completion_tokens": 5}]
HALF_ANT = [{"input_tokens": 11}, {"output_tokens": 7}]


def open_belt(monkeypatch):
    """도구 라운드 시험용 가짜 툴벨트 - 도구 한 번을 부르고 끝난다(`open_toolbelt` 를 바꿔 끼운다)."""
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    class Belt:
        rounds: list = []
        errors: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            return {"source": "mcp", "tool": name}

        async def call(self, name, args):
            return MCPCallResult(text="tool says hi")

        async def aclose(self):
            return None

    async def fake_open(ids):
        return Belt()

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)


def tool_call_reply(usage: dict) -> dict:
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}], "usage": usage}


def assert_counted_as_spent(settled: dict, reserved: dict) -> None:
    assert settled["unknown"] is True and settled["usd_milli"] == reserved["usd_milli"] and settled["returned_usd_milli"] == 0 and settled["usage"] == {}


@pytest.mark.parametrize("fmt,usage", [("openai_compat", u) for u in HALF_OAI] + [("anthropic", u) for u in HALF_ANT]
                         + [("openai_compat", {"prompt_tokens": 0, "completion_tokens": 5}), ("openai_compat", {"prompt_tokens": 10, "completion_tokens": "5"}),
                            ("anthropic", {"input_tokens": 0, "output_tokens": 7})])
def test_a_usage_missing_one_side_or_the_input_is_unknown_and_never_zero_filled(fmt, usage):
    assert sg.tokens_of(fmt, sg.flatten_usage(usage)) is None


@pytest.mark.parametrize("field", ["cache_read_input_tokens", "cache_creation_input_tokens"])
def test_a_cache_count_nobody_can_read_makes_the_whole_usage_unknown(field):
    """Anthropic 형식의 캐시 칸은 입력에 더한다. 읽지 못한 칸을 빼고 정산하면 0 으로 센 것이고, 큰 입력이 거의 공짜가 된다. null 은 없는 것이다."""
    for count in ("500000", 500000.0, -1, True, [500000]):
        assert sg.flatten_usage({"input_tokens": 5, "output_tokens": 2, field: count}) == {}, count
    assert sg.tokens_of("anthropic", sg.flatten_usage({"input_tokens": 5, "output_tokens": 2, field: None})) == {"input": 5, "output": 2, "cached": 0}
    guard, _ = guard_with(1000, ANT, tag="cache")
    body = {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 5, "output_tokens": 2, field: "500000"}, "stop_reason": "end_turn"}
    assert call(AnthropicAdapter(ANT, transport=Wire(body).transport), guard).ok
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


@pytest.mark.parametrize("usage", HALF_OAI)
def test_an_openai_response_with_half_a_usage_counts_the_reservation_as_spent(usage):
    guard, _ = guard_with(1000)
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}], "usage": usage}
    res = call(OpenAICompatAdapter(OAI, transport=Wire(body).transport), guard)
    assert res.ok                                                                                  # 응답은 쓸 수 있다 - 정산만 모름이다
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


@pytest.mark.parametrize("usage", HALF_ANT)
def test_an_anthropic_response_with_half_a_usage_counts_the_reservation_as_spent(usage):
    guard, _ = guard_with(1000, ANT, tag="half")
    body = {"content": [{"type": "text", "text": "hi"}], "usage": usage, "stop_reason": "end_turn"}
    res = call(AnthropicAdapter(ANT, transport=Wire(body).transport), guard)
    assert res.ok
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


def test_a_half_usage_repeated_cannot_push_the_spend_past_the_approved_maximum():
    """리뷰의 재현 - 승인 10 밀리달러 · 요청당 예약 5. 출력이 빠진 `usage` 를 입력만으로 정산하면 요청마다 4 가 돌아와 여섯 번 나갔고, 실제 출력이 상한만큼 찼다면 하드 상한을 넘었다."""
    entry = paid_entry(max_tokens=1000)
    guard, doc = guard_with(10, entry, tag="half-cap")
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10}}
    wire = Wire(body)
    adapter = OpenAICompatAdapter(entry, transport=wire.transport)
    results = [call(adapter, guard) for _ in range(6)]
    per = guard.bound(wire.requests[0])
    assert per == 5 and wire.sent == 2 and [r.ok for r in results] == [True, True, False, False, False, False]
    assert ledger.today_summary()["spent_usd_milli"] == wire.sent * per <= 10                      # 나간 만큼이 예약액 그대로 센 값이다
    assert "approved budget is used up" in results[-1].error


def test_an_openai_stream_cut_before_its_finish_reason_counts_the_reservation_as_spent():
    """정상 EOF 로 닫혔어도 끝 사유가 없으면 도중에 끊긴 스트림이다 - 안에 실린 usage 는 도중의 값이라 이미 생성돼 과금된 출력을 모른다."""
    guard, _ = guard_with(1000)
    handler = lambda r: sse({"choices": [{"index": 0, "delta": {"content": "par"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 1}}, done=False)    # noqa: E731
    res = call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert res.ok
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


def test_an_openai_stream_that_ended_with_an_upstream_error_counts_the_reservation_as_spent():
    guard, _ = guard_with(1000)
    handler = lambda r: sse({"choices": [{"index": 0, "delta": {"content": "x"}}]},                                                                  # noqa: E731
                            {"error": {"message": "upstream failed"}, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 7, "completion_tokens": 1}})
    res = call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert not res.ok
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


@needs("backend.mcp")
def test_a_tool_round_stream_cut_before_its_finish_reason_counts_the_reservation_as_spent(monkeypatch):
    open_belt(monkeypatch)
    guard, _ = guard_with(1000)
    handler = lambda r: sse({"choices": [{"index": 0, "delta": {"content": "par"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 2}}, done=False)    # noqa: E731
    call(OpenAICompatAdapter(OAI, transport=httpx.MockTransport(handler)), guard, node={"mcp": ["platform:del:c"]}, on_progress=lambda ev: None)
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


def test_an_anthropic_stream_without_its_message_delta_counts_the_reservation_as_spent():
    """`message_start` 의 입력 · 작은 출력(1)만 받고 끊긴 스트림 - 두 칸이 모두 있어도 끝 사유가 든 `message_delta` 가 없으면 출력은 모른다."""
    guard, _ = guard_with(2000, ANT, tag="cut")
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 12, "output_tokens": 1}}},
              {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}}]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    handler = lambda r: httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})      # noqa: E731
    call(AnthropicAdapter(ANT, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


# ═══ 기한이 지난 승인으로는 다음 요청을 예약하지 못한다 (1회차 리뷰 P0) ══════════════════════════════
BODY = {"model": "paid-model", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}]}


def test_a_guard_cannot_reserve_after_its_conversation_approval_expired(monkeypatch):
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    guard, doc = guard_with(1000)
    day0 = today()
    first = guard.reserve(BODY)
    assert isinstance(first, sg.Reservation)
    clock.advance(hours=25)                                                                        # 24 시간 기한을 넘겼다 - 날도 넘어갔다
    assert gate.is_expired(gate.read_approval(doc["approval_id"]))
    refused = guard.reserve(BODY)
    assert isinstance(refused, sg.Denied) and refused.code == "approval_expired" and refused.error.startswith(gate.SPEND_LIMIT_PREFIX)
    assert "has expired" in refused.error and base.is_cost_refusal(refused.error) and base.cost_refusal_code(refused.error) == "spend_limit_reached"
    closed = gate.read_approval(doc["approval_id"])
    assert closed["state"] == "expired" and ledger.status(doc["approval_id"], since=gate.since_day(doc) or None)["state"] == "released"      # 닫고 남은 몫을 풀었다
    assert len(ledger_lines("request.reserve", day0)) == 1 and ledger_lines("request.reserve", today()) == []                                  # 다음 날 예약 줄은 없다
    out = first.settle({"prompt_tokens": 3, "completion_tokens": 2}, "stop")                       # 이미 보낸 요청의 정산은 그대로다
    assert out["ok"] and out["c"] == 1 and out["returned"] == 0                                    # 승인이 닫혀 돌려줄 곳이 없다 - 쓴 몫만 센다
    again = guard.reserve(BODY)
    assert isinstance(again, sg.Denied) and again.code in ("approval_expired", "approval_not_live")


@needs("backend.mcp")
def test_a_turn_whose_approval_expires_between_its_requests_sends_only_the_first(monkeypatch):
    """한 턴의 도구 라운드 둘 사이에 기한이 지났다 - 둘째 요청은 새 승인 없이 나가지 않는다."""
    open_belt(monkeypatch)
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    guard, doc = guard_with(1000)

    def first_reply(request, body):
        clock.advance(hours=25)                                                                    # 첫 응답이 오는 사이 기한이 지난다
        return httpx.Response(200, json=tool_call_reply({"prompt_tokens": 30, "completion_tokens": 4}))

    wire = Wire(first_reply, chat_ok("done", prompt=50, completion=6))
    res = call(OpenAICompatAdapter(OAI, transport=wire.transport), guard, node={"mcp": ["platform:del:c"]})
    assert not res.ok and wire.sent == 1 and res.error.startswith(gate.SPEND_LIMIT_PREFIX) and "has expired" in res.error
    assert gate.read_approval(doc["approval_id"])["state"] == "expired"


def test_a_task_approval_has_no_deadline_so_a_started_task_keeps_its_share(monkeypatch):
    """Task 승인은 이미 시작한 일을 끊지 않으므로 기한이 없다(`spend_gate.lapsed`) - 기한 검사가 그 규칙을 바꾸지 않는다."""
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    doc = make_approval(scope="task", task_id="t1", key="task-deadline", approved_milli=1000)
    guard = sg.Guard(doc["approval_id"], pair_of(OAI), OAI, since=gate.since_day(doc) or None)
    clock.advance(hours=25)
    assert gate.is_expired(gate.read_approval(doc["approval_id"])) and not gate.lapsed(gate.read_approval(doc["approval_id"]))
    assert isinstance(guard.reserve(BODY), sg.Reservation)


# ═══ 2회차 리뷰 P0 - 마지막 `message_delta` 에 출력 사용량이 없으면 `message_start` 의 중간값은 최종값이 아니다 ═══════════════════
# `message_start` 의 `output_tokens` 는 늘 도중의 값(보통 1)이다. 끝 사유가 든 마지막 `message_delta` 가 `usage` · `output_tokens` 를 못 실었는데 그 중간값을 실제 사용량으로 정산하면
# 출력 예약이 승인으로 돌아가고, 같은 응답이 되풀이될수록 하드 상한을 넘겨 보내게 된다.
def ant_stream(*events: dict):
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return lambda request: httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


A_START = {"type": "message_start", "message": {"usage": {"input_tokens": 12, "output_tokens": 1}}}
A_TEXT = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}}
A_STOP = {"type": "message_stop"}
A_END = {"stop_reason": "end_turn"}

FINAL_DELTA_WITHOUT_OUTPUT = [
    {"type": "message_delta", "delta": A_END},                                                       # usage 칸이 아예 없다
    {"type": "message_delta", "delta": A_END, "usage": {}},
    {"type": "message_delta", "delta": A_END, "usage": {"input_tokens": 12}},                        # 출력 칸이 없다
    {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": None}},
    {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": "6"}},
    {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": -3}},
    {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": True}},
    {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": 6.5}},
]


@pytest.mark.parametrize("final", FINAL_DELTA_WITHOUT_OUTPUT)
def test_an_anthropic_stream_whose_final_delta_has_no_valid_output_usage_counts_the_reservation_as_spent(final):
    guard, _ = guard_with(2000, ANT, tag="nofinal")
    handler = ant_stream(A_START, A_TEXT, final, A_STOP)
    res = call(AnthropicAdapter(ANT, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert res.ok                                                                                  # 응답은 쓸 수 있다 - 정산만 모름이다
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])
    assert ledger_lines("request.settle")[0]["finish"] == "end_turn"                               # 끝 사유는 그대로 적는다


def test_an_earlier_delta_usage_is_not_the_final_one_when_the_last_delta_carries_none():
    """누적값인 앞 `message_delta` 의 출력 토큰은 마지막 값이 아니다 - 마지막 `message_delta` 가 못 실었으면 모른다."""
    guard, _ = guard_with(2000, ANT, tag="earlier")
    handler = ant_stream(A_START, A_TEXT, {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 3}}, {"type": "message_delta", "delta": A_END}, A_STOP)
    call(AnthropicAdapter(ANT, transport=httpx.MockTransport(handler)), guard, on_progress=lambda ev: None)
    assert_counted_as_spent(ledger_lines("request.settle")[0], ledger_lines("request.reserve")[0])


def test_an_anthropic_stream_with_a_valid_final_output_usage_still_settles_from_it():
    guard, _ = guard_with(2000, ANT, tag="final-ok")
    for delta in ({"type": "message_delta", "delta": A_END, "usage": {"output_tokens": 6}},
                  {"type": "message_delta", "delta": A_END, "usage": {"input_tokens": 12, "output_tokens": 0}}):          # 출력 0 도 유효한 최종값이다
        call(AnthropicAdapter(ANT, transport=httpx.MockTransport(ant_stream(A_START, A_TEXT, delta, A_STOP))), guard, on_progress=lambda ev: None)
    first, second = ledger_lines("request.settle")
    assert first["unknown"] is False and first["usage"]["output_tokens"] == 6 and first["usd_milli"] == ledger.milli_ceil((12 * 1.0 + 6 * 4.0) / 1e6)
    assert second["unknown"] is False and second["usage"]["output_tokens"] == 0


def test_a_final_delta_without_output_usage_repeated_cannot_push_the_spend_past_the_approved_maximum():
    """리뷰의 재현 - 승인 10 밀리달러 · 요청당 예약 5. 마지막 사용량이 빠진 응답을 `message_start` 의 중간값(1)으로 정산하면 요청마다 거의 다 돌아와 여섯 번이 나갔다."""
    entry = paid_entry("claude-test-api", model="claude-test", fmt="anthropic", max_tokens=1000)
    guard, _ = guard_with(10, entry, tag="nofinal-cap")
    sent: list[dict] = []
    reply = ant_stream(A_START, A_TEXT, {"type": "message_delta", "delta": A_END}, A_STOP)

    def handler(request):
        sent.append(json.loads(request.content.decode("utf-8")))
        return reply(request)

    adapter = AnthropicAdapter(entry, transport=httpx.MockTransport(handler))
    results = [call(adapter, guard, on_progress=lambda ev: None) for _ in range(6)]
    per = guard.bound(sent[0])
    assert per == 5 and len(sent) == 2 and [r.ok for r in results] == [True, True, False, False, False, False]
    assert ledger.today_summary()["spent_usd_milli"] == len(sent) * per <= 10                      # 나간 만큼이 예약액 그대로 센 값이다
    assert "approved budget is used up" in results[-1].error


# ═══ 2회차 리뷰 P0 - 기한 판정은 장부 잠금 안에서 예약과 같은 시각에 한다 ═══════════════════════════════════
def test_an_approval_that_expires_while_the_request_waits_for_the_ledger_lock_is_not_reserved(monkeypatch):
    """리뷰의 재현 - 기한 1초 전에 다른 쓰기가 장부 잠금을 쥐고 있다. Guard 의 사전 검사는 통과했고, 잠금을 기다리는 사이 시계가 2초 가 기한을 넘겼다."""
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    guard, doc = guard_with(1000)
    due = gate.parse_stamp(gate.read_approval(doc["approval_id"])["expires_at"])
    clock.now = due - timedelta(seconds=1)
    real_locked = ledger.locked
    waiting = threading.Event()

    @contextmanager
    def watched(*args, **kwargs):
        waiting.set()                                                                              # 장부 잠금을 기다리기 시작했다 = 사전 검사는 이미 끝났다
        with real_locked(*args, **kwargs):
            yield

    monkeypatch.setattr(ledger, "locked", watched)
    outcome: list = []
    with real_locked():                                                                            # 다른 쓰기가 잠금을 쥐고 있다
        worker = threading.Thread(target=lambda: outcome.append(guard.reserve(BODY)))
        worker.start()
        assert waiting.wait(10)
        clock.advance(seconds=2)                                                                   # 기다리는 사이 기한이 지난다
    worker.join(20)
    assert not worker.is_alive() and len(outcome) == 1
    refused = outcome[0]
    assert isinstance(refused, sg.Denied) and refused.code == "approval_expired" and "has expired" in refused.error
    assert refused.error.startswith(gate.SPEND_LIMIT_PREFIX) and base.is_cost_refusal(refused.error)
    assert ledger_lines("request.reserve") == [] and guard.reservations == []                       # 만료 뒤의 예약 줄은 없다
    assert gate.read_approval(doc["approval_id"])["state"] == "expired"
    assert ledger.status(doc["approval_id"], since=gate.since_day(doc) or None)["state"] == "released"      # 닫고 남은 몫을 풀었다


def test_a_request_reserved_before_the_deadline_is_still_settled_after_it(monkeypatch):
    """기한 전에 예약 줄이 적힌 요청은 보낸 것이다 - 기한이 그 정산을 막지 않는다(이미 보낸 요청의 정산 예외는 그대로)."""
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    guard, doc = guard_with(1000)
    due = gate.parse_stamp(gate.read_approval(doc["approval_id"])["expires_at"])
    clock.now = due - timedelta(seconds=1)
    held = guard.reserve(BODY)
    assert isinstance(held, sg.Reservation)
    clock.advance(seconds=5)
    out = held.settle({"prompt_tokens": 3, "completion_tokens": 2}, "stop")
    assert out["ok"] and out["c"] == 1 and out["unknown"] is False
    denied = guard.reserve(BODY)
    assert isinstance(denied, sg.Denied) and denied.code == "approval_expired"


def test_a_deadline_handed_to_the_ledger_is_judged_inside_the_lock_with_the_reservation(monkeypatch):
    clock = Clock(2026, 10, 20, 10, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    doc = make_approval(scope="chat_session", key="deadline-unit", approved_milli=1000)
    aid, since = doc["approval_id"], gate.since_day(doc) or None
    due = clock.now + timedelta(seconds=10)
    fits = ledger.request_reserve(aid, 5, "r-ok", "p", since=since, deadline=due)
    assert fits["ok"] is True
    clock.now = due                                                                                # 기한과 같은 시각부터 지난 것이다
    late = ledger.request_reserve(aid, 5, "r-late", "p", since=since, deadline=due)
    assert late == {"ok": False, "code": "approval_expired"}
    assert [row["request_ref"] for row in ledger_lines("request.reserve")] == ["r-ok"]
    assert ledger.request_reserve(aid, 5, "r-none", "p", since=since)["ok"] is True                # 기한을 안 주는 호출(Task 승인 · 다른 소비자)은 종전과 같다


# ═══ 띄운 프로그램의 요청(D880) - 프로그램이 한 턴에 몇 번을, 하위 에이전트와 몇을 함께 부르든 승인 하나의 몫 안이다 ═══════════════
def through_the_relay(guard, upstream, use):
    async def go():
        relay = MessagesRelay(guard, model="claude-test", url="https://paid.test/v1", key="sk-test", output_cap=1000, transport=httpx.MockTransport(upstream))
        async with relay, httpx.AsyncClient(base_url=relay.address, headers={"x-api-key": relay.token}, timeout=10, trust_env=False) as client:
            return await use(lambda: client.post("/v1/messages", json={"model": "claude-test", "stream": True, "max_tokens": 256_000,
                                                                       "messages": [{"role": "user", "content": "hello"}]})), relay
    return asyncio.run(go())


def test_requests_a_program_sends_together_never_pass_the_approved_maximum():
    """승인 10 밀리달러 · 요청당 예약 5. 다섯이 함께 와도 둘만 나가고, 둘이 적게 쓰고 끝나면 남은 몫으로 다음 요청이 나간다."""
    guard, doc = guard_with(10, ANT, tag="together")
    sent: list[dict] = []
    reply = ant_stream(A_START, A_TEXT, {"type": "message_delta", "delta": A_END, "usage": {"output_tokens": 6}}, A_STOP)

    async def use(ask):
        may = asyncio.Event()
        use.may = may
        asked = [asyncio.ensure_future(ask()) for _ in range(5)]
        while sum(task.done() for task in asked) < 3 or len(sent) < 2:
            await asyncio.sleep(0.01)
        held = await asyncio.to_thread(ledger.approval_spend, doc["approval_id"])
        may.set()
        codes = [(await task).status_code for task in asked]
        return held, sorted(codes), (await ask()).status_code

    async def upstream(request):
        sent.append(json.loads(request.content))
        await use.may.wait()
        return reply(request)

    (held, codes, later), relay = through_the_relay(guard, upstream, use)
    assert held["inflight"] == 10 and codes == [200, 200, 402, 402, 402] and later == 200 and len(sent) == 3
    assert "approved budget is used up" in relay.denied and relay.denied.startswith(base.SPEND_LIMIT_PREFIX)
    spent = ledger.approval_spend(doc["approval_id"])
    assert spent["inflight"] == 0 and spent["unknown"] == 0 and spent["settled"] == 3 * ledger.milli_ceil((12 * 1.0 + 6 * 4.0) / 1e6)
    assert relay.tokens() == {"input": 36, "output": 18, "total": 54, "requests": 3}


def test_a_program_that_never_hears_an_answer_cannot_repeat_past_the_approved_maximum():
    """벤더가 넘어져 있으면 프로그램은 스스로 다시 부른다. 나간 요청은 모두 예약액을 쓴 것으로 세므로 두 번이면 승인이 바닥난다."""
    guard, doc = guard_with(10, ANT, tag="retry")

    async def use(ask):
        return [(await ask()).status_code for _ in range(6)]

    codes, relay = through_the_relay(guard, lambda request: httpx.Response(529, json={"error": {"message": "overloaded"}}), use)
    assert codes == [529, 529, 402, 402, 402, 402] and relay.tokens()["incomplete"] is True
    assert ledger.approval_spend(doc["approval_id"]) == {"settled": 10, "inflight": 0, "requests": 2, "unknown": 2, "spent": 10}
