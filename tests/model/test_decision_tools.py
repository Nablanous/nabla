"""Decision 도구의 정의, 공급자별 전송과 비용 문. 키링과 HTTP 는 가짜만 쓴다."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

import httpx
import pytest

from backend import cli, decision_tools, provider_keys, repository_edit, skill_store, spend_gate, spend_ledger, studio_tools

pytestmark = pytest.mark.spend_gate

DRAFT = {"operation": "decision", "decision": {
    "provider": "openai", "model": "gpt-6-luna", "type": "predicate", "question": "Is this a bug?",
    "threshold": 0.8, "examples": [{"input": "It crashes", "expect": True}],
}}
TOOL = {"id": "bug", "name": "Bug", "description": "Classify a ticket", **DRAFT}


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(spend_ledger, "clock", lambda: datetime(2027, 1, 1, 12, tzinfo=timezone.utc))
    monkeypatch.setattr(provider_keys, "secret", lambda name, *, app: "fake" if app == provider_keys.APP else None)
    sent = []

    def handle(request):
        assert spend_ledger.today_summary()["reserved_usd_milli"] > 0
        sent.append(request)
        return httpx.Response(200, json={"model": "gpt-6-luna", "usage": {"input_tokens": 82},
                                         "answers": [{"name": "result", "type": "predicate", "probability": 0.92}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: handle(request))
    return sent


def call():
    return studio_tools.call("bug", studio_tools.ToolCall(arguments={"input": "It crashes"}), allow_decision=True)["output"]


def test_chat_card_checks_the_decision_without_saving_or_running(server):
    from backend import chat_engine

    assert chat_engine.tools_save({**TOOL, "check": True}) == {"problems": []}
    bad = {**TOOL, "decision": {**TOOL["decision"], "model": "unknown"}}
    assert chat_engine.tools_save({**bad, "check": True})["problems"]
    assert not studio_tools.has_standalone(TOOL["id"])
    assert not server


def test_save_is_free_and_a_browser_budget_covers_multiple_requests(server):
    saved = studio_tools.save("bug", studio_tools.ToolCreate(**TOOL))
    assert saved["destination"] == "OpenAI"
    assert saved["decision"]["examples"] == DRAFT["decision"]["examples"]
    for _ in range(2):
        with pytest.raises(skill_store.SkillError, match="decision_limit_required"):
            call()
    assert not server and not spend_gate.list_approvals()
    spend_ledger.set_policy({"decision_daily_cap_usd": 2})
    assert call() == call() == {"status": "answered", "value": True, "confidence": 0.92}
    assert len(server) == 2
    assert spend_ledger.today_summary()["decisions"] == {"limit_usd": 2, "spent_usd": 0.002, "reserved_usd": 0}
    assert not spend_gate.list_approvals()


def test_private_decision_text_accepts_paths_but_never_credentials(server):
    path = r"Crash at C:\Users\demo\main.py and /home/demo/main.py"
    draft = {**DRAFT["decision"], "question": path, "examples": [{"input": path, "expect": True}]}
    saved = studio_tools.save("bug", studio_tools.ToolCreate(**{**TOOL, "decision": draft}))
    studio_tools.publish("bug", saved["version"], True)
    assert "/home/" not in json.dumps(studio_tools.read("bug", public_only=True))
    approve()

    def send(text):
        return studio_tools.call("bug", studio_tools.ToolCall(arguments={"input": text}), allow_decision=True)

    assert send(path)["output"]["value"] is True
    for key in ("api_key", "token", "password"):
        text = (path + "\n") * 25 + key + "=syntheticOnly123"
        with pytest.raises(decision_tools.Failure, match="invalid_input"):
            send(text)
        with pytest.raises(ValueError):
            decision_tools.Decision(**{**draft, "question": text})
    assert len(server) == 1


def test_unconfigured_limit_is_off_even_without_a_key(server, monkeypatch):
    save()
    monkeypatch.setattr(provider_keys, "secret", lambda *a, **kw: pytest.fail("checked the key before the limit"))
    with pytest.raises(decision_tools.Failure, match="decision_limit_required"):
        call()
    assert not server


def test_reservation_counts_utf8_bytes_of_the_transmitted_body(server, monkeypatch):
    save()
    approve()
    send = httpx.HTTPTransport.handle_request

    def inspect(self, request):
        size = len(request.content)
        assert size > 9000
        assert spend_ledger.today_summary()["reserved_usd_milli"] == (size + 4096 + 3999) // 4000
        return send(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", inspect)
    result = studio_tools.call("bug", studio_tools.ToolCall(arguments={"input": "글" * 3000}), allow_decision=True)
    assert result["output"]["value"] is True and len(server) == 1


def test_ten_short_calls_fit_one_dollar_and_timeouts_leave_room(server, monkeypatch):
    from threading import Barrier

    save()
    approve(milli=1000)
    barrier = Barrier(10)
    send = httpx.HTTPTransport.handle_request

    def together(self, request):
        barrier.wait(timeout=15)
        return send(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", together)
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(call) for _ in range(10)]
        errors = [str(f.exception()) for f in futures if f.exception()]
        assert not errors
        assert all(f.result()["value"] is True for f in futures)
    assert len(server) == 10

    def late(self, request):
        raise httpx.ReadTimeout("synthetic timeout")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", late)
    for _ in range(5):
        with pytest.raises(decision_tools.Failure, match="timeout"):
            call()
    assert spend_ledger.today_summary()["spent_usd_milli"] < 50
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    assert call()["value"] is True


def approve(action=call, milli=1000):
    with pytest.raises(decision_tools.Failure, match="decision_limit_required"):
        action()
    spend_ledger.set_policy({"decision_daily_cap_usd": milli / 1000})


def save():
    return studio_tools.save("bug", studio_tools.ToolCreate(**TOOL))


def test_edit_keeps_examples_private_and_requires_the_current_version(server):
    saved = save()
    published = studio_tools.publish("bug", saved["version"], True)
    public = studio_tools.read("bug", public_only=True)
    assert public["destination"] == "OpenAI" and "examples" not in public["decision"]
    with pytest.raises(decision_tools.Failure, match="denied"):
        studio_tools.call("bug", studio_tools.ToolCall(arguments={"input": "ticket"}), public_only=True, allow_decision=True)
    with pytest.raises(decision_tools.Failure, match="denied"):
        studio_tools.call("bug", studio_tools.ToolCall(arguments={"input": "ticket"}))
    update = studio_tools.ToolUpdate(name="Bug", description="Detect bugs", baseVersion=published["version"],
                                     operation="decision", decision={**DRAFT["decision"], "threshold": 0.95})
    changed = studio_tools.save("bug", update)
    assert changed["decision"]["threshold"] == 0.95
    with pytest.raises(repository_edit.DocumentConflict):
        studio_tools.save("bug", update)
    assert not server
    approve()
    assert call() == {"status": "unsure", "value": None, "confidence": 0.92}


@pytest.mark.parametrize("bad", [{"model": "anything"}, {"provider": "other"}, {"url": "https://example.test"},
                                 {"examples": []}, {"examples": [{"input": "ticket", "expect": 1}]},
                                 {"threshold": float("nan")}, {"threshold": 1.1}, {"question": "   "}, {"options": ["a"]},
                                 {"type": "score", "options": list("abcdefghijk")}, {"type": "choice", "options": ["a", "a"]}])
def test_invalid_definition_never_sends(server, bad):
    with pytest.raises(ValueError):
        studio_tools.ToolCreate(**{**TOOL, "decision": {**DRAFT["decision"], **bad}})
    assert not server


@pytest.mark.parametrize("provider,model,url,slot", [
    ("openai", "gpt-6-luna", "https://api.openai.com/v1/decisions", "OPENAI_API_KEY"),
    ("perplexity", "pplx-decider-v1.3", "https://api.perplexity.ai/v1/decisions", "PERPLEXITY_API_KEY"),
    ("typesafe", "jev-1.16.0", "https://api.typesafe.ai/v1/systemone", "TYPESAFE_API_KEY"),
    ("liquid", "d1.3", "https://api.liquid.ai/decisions/v1/systemone", "LIQUID_API_KEY"),
])
@pytest.mark.parametrize("kind,expected", [("predicate", False), ("choice", "high"), ("score", 0.95)])
def test_the_two_wire_formats_return_one_typed_answer(server, monkeypatch, provider, model, url, slot, kind, expected):
    options = [] if kind == "predicate" else ["low", "high"]
    spec = {**DRAFT["decision"], "provider": provider, "model": model, "type": kind, "options": options,
            "examples": [{"input": "ticket", "expect": expected}]}
    draft = studio_tools.ToolTry(operation="decision", decision=spec, arguments={"input": "ticket"})
    monkeypatch.setattr(provider_keys, "secret", lambda name, *, app: "fake" if name == slot and app == provider_keys.APP else None)
    approve(lambda: studio_tools.attempt(draft))

    def send(self, request):
        server.append(request)
        assert request.url == url and request.method == "POST"
        assert request.headers["Authorization"] == "Bearer fake"
        body = json.loads(request.content)
        assert body["model"] == model and "examples" not in body
        openai = provider == "openai"
        if openai:
            assert body["input"] == "ticket" and body["prompt_cache_options"] == {"mode": "explicit"}
            [question] = body["questions"]
            assert question["name"] == "result"
        else:
            assert body["state"] == "ticket"
            question = body["questions"]["result"]
        assert question["instructions"] == spec["question"]
        answer = {"type": kind, "name": "result"}
        if kind == "predicate":
            if openai:
                answer["probability"] = 0.05
            else:
                answer = {"type": "noul", "noul": 0.05}
        else:
            labels = options if kind == "choice" else [0, 1]
            answer.update({kind: expected, "confidence": 0.95})
            if openai:
                assert [o["description"] for o in question["choices" if kind == "choice" else "levels"]] == options
                answer["probabilities"] = [{"value": k, "probability": p} for k, p in zip(labels, [0.05, 0.95])]
            else:
                assert list(question["criteria"]) == options
                answer["probabilities"] = {str(k): p for k, p in zip(labels, [0.05, 0.95])}
        assert question["type"] == answer["type"]
        return httpx.Response(200, json={"model": model, "answers": [answer] if openai else {"result": answer},
                                         "usage": {"input_tokens": 350, "output_tokens": 0}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    result = studio_tools.attempt(draft)["output"]
    assert result == {"status": "answered", "value": expected, "confidence": 0.95}
    assert type(result["value"]) is type(expected)
    assert len(server) == 1 and not studio_tools.has_standalone("bug")


def test_examples_only_run_on_explicit_request_and_count_mismatches(server):
    save()
    draft = studio_tools.ToolTry(operation="decision", arguments={}, runExamples=True,
                                decision={**DRAFT["decision"], "examples": [
                                    {"input": "crash", "expect": True}, {"input": "suggestion", "expect": False}]})
    approve(lambda: studio_tools.attempt(draft))
    assert not server
    report = studio_tools.attempt(draft)
    assert (report["matched"], report["total"]) == (1, 2)
    assert [json.loads(r.content)["input"] for r in server] == ["crash", "suggestion"]


@pytest.mark.parametrize("fault", ["timeout", "refusal", "bad_probability", "redirect", "other_model", "no_usage"])
def test_no_fallback_and_unconfirmed_cost_keeps_the_whole_reservation(server, monkeypatch, fault):
    save()
    approve()

    def send(self, request):
        server.append(request)
        assert spend_ledger.today_summary()["decisions"]["reserved_usd"] == 0.002
        if fault == "timeout":
            raise httpx.ReadTimeout("SENSITIVE TEXT")
        if fault == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.test"})
        return httpx.Response(200, json={"model": "wrong" if fault == "other_model" else "gpt-6-luna",
                                        "answers": [{"name": "result", "type": "refusal" if fault == "refusal" else "predicate",
                                                     "probability": 1.2 if fault == "bad_probability" else 0.99, "message": "SENSITIVE TEXT"}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    if fault == "no_usage":
        assert call()["value"] is True
    else:
        with pytest.raises(decision_tools.Failure) as error:
            call()
        assert error.value.detail["code"] == (fault if fault in ("refusal", "timeout") else "provider_error")
        assert "SENSITIVE" not in str(error.value)
    assert spend_ledger.today_summary()["spent_usd_milli"] == 2 and len(server) == 1


def test_spending_is_closed_before_sending_on_caps_revocation_and_day_change(server, monkeypatch):
    save()
    approve(milli=2)
    spend_ledger.set_policy({"daily_cap_usd": 0.001})
    with pytest.raises(decision_tools.Failure, match="daily_cap_reached"):
        call()
    spend_ledger.set_policy({"daily_cap_usd": 1})
    assert call()["value"] is True
    with pytest.raises(decision_tools.Failure, match="decision_daily_limit_reached"):
        call()
    spend_ledger.set_policy({"decision_daily_cap_usd": 0})
    with pytest.raises(decision_tools.Failure, match="decision_limit_required"):
        call()
    spend_ledger.set_policy({"decision_daily_cap_usd": 0.5, "daily_cap_usd": 0.002})
    with pytest.raises(decision_tools.Failure, match="daily_cap_reached"):
        call()
    now = spend_ledger.now()
    monkeypatch.setattr(spend_ledger, "clock", lambda: now + timedelta(hours=12))
    assert call()["value"] is True and len(server) == 2
    assert spend_ledger.today_summary()["decisions"]["spent_usd"] == 0.001


def test_other_live_approvals_count_against_the_global_limit(server):
    save()
    approve()
    spend_ledger.set_policy({"daily_cap_usd": 1})
    assert spend_ledger.approve_reserve("other", 999)["ok"]
    with pytest.raises(decision_tools.Failure, match="daily_cap_reached"):
        call()
    assert not server


@pytest.mark.parametrize("reported", [6000, 50000])
def test_overrun_is_recorded_and_closes_the_pair_even_when_mills_round_equal(server, monkeypatch, reported):
    save()
    approve()

    def send(self, request):
        server.append(request)
        return httpx.Response(200, json={"model": "gpt-6-luna", "usage": {"input_tokens": reported},
                                         "answers": [{"name": "result", "type": "predicate", "probability": 0.92}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    with pytest.raises(decision_tools.Failure, match="cost_bound_exceeded"):
        call()
    spend_ledger.reset_caches()
    with pytest.raises(decision_tools.Failure, match="cost_bound_unavailable"):
        call()
    today = spend_ledger.today_summary()
    assert today["spent_usd_milli"] == (reported * 250 + 999999) // 1000000
    assert len(server) == 1
    assert next(iter(spend_ledger.load_day(today["day"]).requests.values())).usage == {"input_tokens": reported}


def test_an_in_flight_request_holds_the_whole_maximum_against_parallel_calls(server, monkeypatch):
    save()
    approve(milli=3)
    entered, finish = Event(), Event()
    send = httpx.HTTPTransport.handle_request

    def delayed(self, request):
        entered.set()
        assert finish.wait(timeout=10)
        return send(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(call)
        try:
            assert entered.wait(timeout=10)
            with pytest.raises(decision_tools.Failure, match="decision_daily_limit_reached"):
                call()
        finally:
            finish.set()
        assert first.result()["value"] is True and len(server) == 1
    assert call()["value"] is True and len(server) == 2


def test_the_shared_limit_does_not_supply_another_providers_key(server, monkeypatch):
    save()
    approve()
    other = {**DRAFT["decision"], "provider": "liquid", "model": "d1.3"}
    monkeypatch.setattr(provider_keys, "secret", lambda name, *, app: "fake" if name == "OPENAI_API_KEY" else None)
    with pytest.raises(decision_tools.Failure, match="key_required"):
        studio_tools.attempt(studio_tools.ToolTry(operation="decision", decision=other, arguments={"input": "x"}))
    monkeypatch.setattr(provider_keys, "secret", lambda *args, **kwargs: None)
    with pytest.raises(decision_tools.Failure, match="key_required"):
        call()
    assert not server


def test_cli_save_try_and_call_use_json(server, capsys, tmp_path):
    (tmp_path / "registry").mkdir()
    path = tmp_path / "tool.json"
    path.write_text(json.dumps(TOOL), encoding="utf-8")
    assert cli.main(["tools", "save", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["destination"] == "OpenAI"
    approve()
    path.write_text(json.dumps({**DRAFT, "arguments": {"input": "ticket"}}), encoding="utf-8")
    assert cli.main(["tools", "try", str(path)]) == 0
    expected = json.loads(capsys.readouterr().out)["output"]
    assert cli.main(["tools", "call", "bug", "--arg", "input=ticket"]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    assert len(server) == 2


@pytest.mark.parametrize("kind,expected", [("predicate", False), ("choice", "high"), ("score", 0.95)])
def test_google_uses_shared_gemini_slot_and_input_only_billing(server, monkeypatch, kind, expected):
    from backend import api_keys, decision_providers

    monkeypatch.setattr(api_keys, "slots", lambda: [{"env": "GEMINI_API_KEY", "models": ["gemini"]}])
    [slot] = [s for s in api_keys.secure_slots() if s["env"] == "GEMINI_API_KEY"]
    assert slot["models"] == ["gemini"]
    assert slot["env"] not in decision_providers.KEYRING_ONLY
    assert slot["decision"] == {"provider": "google", "model": "gemini-decision-2",
                                "destination": "Google", "max_usd_milli": 27}
    options = [] if kind == "predicate" else ["low", "high"]
    spec = decision_tools.Decision(**{**DRAFT["decision"], "provider": "google", "model": "gemini-decision-2",
                                     "type": kind, "options": options, "examples": [{"input": "x", "expect": expected}]})
    monkeypatch.setattr(provider_keys, "secret", lambda name, *, app: "fake" if name == slot["env"] else None)
    text = "글" * 3000
    approve(lambda: decision_tools.run(spec, text), milli=2)

    def send(self, request):
        server.append(request)
        assert spend_ledger.today_summary()["decisions"]["reserved_usd"] == 0.002
        assert request.url == "https://generativelanguage.googleapis.com/v1beta/decisions"
        assert request.headers["x-goog-api-key"] == "fake" and "Authorization" not in request.headers
        question = {"type": "noul" if not options else kind, "instructions": spec.question}
        answer = {"type": question["type"], "confidence": 0.95}
        if options:
            question["criteria"] = {k: k for k in options} if kind == "choice" else options
            answer.update({kind: expected, "probabilities": dict(zip(options if kind == "choice" else ["0", "1"], [0.05, 0.95]))})
        else:
            answer["noul"] = 0.05
        assert json.loads(request.content) == {"input": text, "model": spec.model, "questions": {"result": question}}
        return httpx.Response(200, json={"answers": {"result": answer},
                                         "usage": {"total_input_tokens": 3200, "total_output_tokens": 0}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    assert decision_tools.run(spec, text)["value"] == expected
    assert spend_ledger.today_summary()["decisions"] == {"spent_usd": 0.001, "reserved_usd": 0, "limit_usd": 0.002}
    with pytest.raises(decision_tools.Failure, match="decision_daily_limit_reached"):
        decision_tools.run(spec, text)
    assert len(server) == 1
