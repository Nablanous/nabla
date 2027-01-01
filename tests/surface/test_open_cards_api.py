"""대화에 묻힌 계획 · 질문 카드의 서버 문(D912) - 이 PC 의 사람 세션만 읽고 내린다."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from _chat_engine_world import custom, engine_connection, saved_team, world
from backend import (
    api_auth,
    approval_policy,
    atomic_io,
    chat_engine,
    connection_keys,
    engine_threads,
    ingress,
    own_computers,
    roster,
    route_capabilities,
    storage,
)
from backend.chat_engine import EngineError
from backend.main import create_app
from conftest import TEST_API_TOKEN, _human_headers

pytestmark = pytest.mark.no_api_auth
URL = "/api/engine/open-cards"
DISMISS = f"{URL}/dismiss"


def _card(item_id: str = "turn-item:1", **extra):
    return {
        "itemId": item_id,
        "threadId": "thread:project:1:alpha",
        "threadTitle": "Design review",
        "instanceId": "nabla-reviewer",
        "tool": "nabla_build_agent",
        "names": ["CAD Designer"],
        "count": 1,
        "question": None,
        "shownAt": "2026-12-31T10:00:00.000Z",
        "wroteAfter": False,
        **extra,
    }


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root, monkeypatch):
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, "me@example.test")
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "none"})
    with TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000)) as http:
        yield http


def test_only_a_local_human_session_can_read_or_dismiss_even_with_policy_off(client, monkeypatch):
    assert approval_policy.load()["mode"] == "none"
    seen: list[tuple[str, str, object]] = []

    def fake_call(method, path, *, body=None, **_kw):
        seen.append((method, path, body))
        if method == "GET" and path == engine_threads.OPEN_CARDS_PATH:
            return {"cards": [_card("turn-item:1")]}
        if method == "POST" and path == engine_threads.OPEN_CARDS_DISMISS_PATH:
            return {"ok": True, "dismissed": True}
        raise AssertionError(f"unexpected engine call: {method} {path}")

    monkeypatch.setattr(engine_threads, "_call", fake_call)
    owner = _human_headers(client.app.state.api_auth)
    token = {"Authorization": "Bearer " + TEST_API_TOKEN}
    connection = {connection_keys.HEADER: engine_connection()}
    tail = {"Tailscale-User-Login": "me@example.test", "X-Forwarded-For": "100.64.1.2"}
    device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: True)
    remote = TestClient(own_computers._Asked(client.app, device), client=("127.0.0.1", 50001))
    shared = TestClient(client.app, base_url="http://127.0.0.1:8100", client=(ingress.LISTENER_SOURCE, 50002))

    for route in (("GET", URL), ("POST", DISMISS)):
        assert route_capabilities.ROUTE_CAPABILITIES[route] == route_capabilities.HOST
        assert not route_capabilities.device_route_allowed(route)
        assert not route_capabilities.account_route_allowed(route, "editor")

    for method, path in (("GET", URL), ("POST", DISMISS)):
        for headers in (token, {**owner, **token}, tail):
            denied = client.request(method, path, headers=headers)
            assert denied.status_code == 403 and denied.json()["needs"] == "session"
        assert client.request(method, path, headers=connection).status_code == 403
        assert remote.request(method, path).status_code == 403
        assert client.request(method, path, headers={**owner, **tail}).status_code == 403
        # 원격 주인의 세션도 `session` 이다. 이 PC 의 루프백에서 오지 않으면 닫힌다.
        for auth, there in (
            ({"kind": "account", "access_role": "editor", "user_id": "guest"}, client),
            ({"kind": "session", "session": "test", "remote": True}, shared),
            ({"kind": "session", "session": "test", "tailnet": "me@example.test"}, shared),
        ):
            with monkeypatch.context() as patch:
                patch.setattr(client.app.state.api_auth, "credentials", lambda *args, **kw: auth)
                assert there.request(method, path).status_code == 403
    assert seen == []

    listed = client.get(URL, headers=owner)
    assert listed.status_code == 200, listed.text
    assert [row["itemId"] for row in listed.json()["cards"]] == ["turn-item:1"]

    # `%3A` 가 글자로 든 id 도 그대로 엔진에 간다.
    dismissed = client.post(DISMISS, headers=owner, json={"itemId": "item:literal%3Aid"})
    assert dismissed.status_code == 200 and dismissed.json() == {"ok": True, "dismissed": True}
    assert seen[-1] == ("POST", engine_threads.OPEN_CARDS_DISMISS_PATH, {"itemId": "item:literal%3Aid"})

    asked = len(seen)
    for body in (None, {}, {"itemId": 7}, {"itemId": "two words"}, {"itemId": "item:1", "threadId": "t"}, ["item:1"]):
        assert client.post(DISMISS, headers=owner, json=body).status_code == 400, body
    assert len(seen) == asked


def test_engine_off_and_old_engine_return_errors_never_an_empty_list(client, monkeypatch):
    owner = _human_headers(client.app.state.api_auth)

    def down(*_a, **_kw):
        raise EngineError(503, "engine_unreachable", engine_threads.ENGINE_DOWN, engine_threads.ENGINE_DOWN_HINT)

    monkeypatch.setattr(engine_threads, "_call", down)
    res = client.get(URL, headers=owner)
    assert res.status_code == 503 and res.json()["error"]["code"] == "engine_unreachable"
    assert "cards" not in res.json()

    def old_engine(*_a, **_kw):
        raise EngineError(404, "engine_refused", "Not Found")

    monkeypatch.setattr(engine_threads, "_call", old_engine)
    res = client.get(URL, headers=owner)
    assert res.status_code == 503 and res.json()["error"]["code"] == "engine_outdated"
    assert "cards" not in res.json()

    dismiss = client.post(DISMISS, headers=owner, json={"itemId": "item-1"})
    assert dismiss.status_code == 503 and dismiss.json()["error"]["code"] == "engine_outdated"


def test_sender_name_and_face_resolve_without_cli_probes(client, monkeypatch):
    custom("reviewer", name="Code Reviewer")
    saved_team("release", "Release Team")
    owner = _human_headers(client.app.state.api_auth)

    def forbid_probe(*_a, **_kw):
        raise AssertionError("open-cards must not run CLI probes (D864)")

    monkeypatch.setattr(roster, "harness_of", forbid_probe)
    monkeypatch.setattr(storage, "list_models", forbid_probe)
    monkeypatch.setattr(
        engine_threads,
        "_call",
        lambda *_a, **_kw: {
            "cards": [
                _card("item:1", instanceId="nabla-reviewer"),
                _card("item:2", instanceId="claudeAgent"),
                _card("item:3", instanceId="nabla-squad--release"),
                _card("item:4", instanceId="nabla-gone_helper"),
                _card("item:5", instanceId="localModel"),
            ]
        },
    )

    res = client.get(URL, headers=owner)
    assert res.status_code == 200, res.text
    by_id = {row["itemId"]: row["sender"] for row in res.json()["cards"]}
    assert by_id["item:1"]["name"] == "Code Reviewer" and by_id["item:1"]["agent_id"] == "reviewer"
    assert by_id["item:2"]["agent_id"] == "claude" and by_id["item:2"]["name"]
    assert by_id["item:3"]["name"] == "Release Team" and by_id["item:3"]["team_id"] == "release"
    assert by_id["item:4"]["name"] == "Gone helper"
    assert by_id["item:5"]["name"] == chat_engine.BASIC_NAMES["localModel"] and "agent_id" not in by_id["item:5"]


def test_a_card_that_names_an_agent_by_its_id_shows_the_name(client, monkeypatch):
    custom("reviewer", name="Code Reviewer")
    named = ["reviewer", "Night shift", "gone_helper", "../../secret"]
    monkeypatch.setattr(engine_threads, "_call", lambda *_a, **_kw: {"cards": [
        _card("item:1", tool="nabla_change_agents", names=named), _card("item:2", tool="nabla_build_test", names=["reviewer"]),
        _card("item:3", tool="nabla_build_tools", names=["reviewer"])]})
    cards = client.get(URL, headers=_human_headers(client.app.state.api_auth)).json()["cards"]
    assert [card["names"] for card in cards] == [["Code Reviewer", *named[1:]], ["Code Reviewer"], ["reviewer"]]


def test_a_card_this_version_does_not_know_still_waits_and_a_broken_row_is_left_out(client, monkeypatch):
    rows = [_card("item:new", tool="nabla_build_dashboard"), _card("item:tool", tool="rm -rf"), _card("item:when", shownAt=None),
            _card("bad id"), _card("item:who", instanceId="../x", names="CAD", count=True), "text"]
    monkeypatch.setattr(engine_threads, "_call", lambda *_a, **_kw: {"cards": rows})
    cards = client.get(URL, headers=_human_headers(client.app.state.api_auth)).json()["cards"]
    assert [(card["itemId"], card["tool"], card["instanceId"], card["names"], card["count"]) for card in cards] == [
        ("item:new", "nabla_build_dashboard", "nabla-reviewer", ["CAD Designer"], 1), ("item:who", "nabla_build_agent", None, [], 0)]
    assert cards[1]["sender"]["name"] == ""


def test_secrets_and_invisible_characters_are_scrubbed_from_card_text(client, monkeypatch):
    owner = _human_headers(client.app.state.api_auth)
    fake_api = "sk-" + "a1b2c3d4" * 3
    fake_gh = "ghp_" + "9z8y7x6w" * 3
    fake_bearer = "Bearer " + "AbCdEf1234567890"
    monkeypatch.setattr(
        engine_threads,
        "_call",
        lambda *_a, **_kw: {
            "cards": [
                _card(
                    "item:secret",
                    tool="nabla_build_ask",
                    threadTitle=f"Fix\u202e login with {fake_api}\nnext line",
                    names=[f"Helper {fake_gh}"],
                    count=1,
                    question=f"Use {fake_bearer} for staging?",
                )
            ]
        },
    )

    res = client.get(URL, headers=owner)
    assert res.status_code == 200, res.text
    [card] = res.json()["cards"]
    for leaked in (fake_api, fake_gh, fake_bearer, "\u202e", "\n"):
        assert leaked not in card["threadTitle"]
        assert leaked not in card["names"][0]
        assert leaked not in card["question"]
    assert chat_engine.REDACTED in card["threadTitle"]
    assert chat_engine.REDACTED in card["names"][0]
    assert chat_engine.REDACTED in card["question"]
