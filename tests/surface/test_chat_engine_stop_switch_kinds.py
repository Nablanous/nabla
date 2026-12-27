"""채팅 엔진 멈춤 스위치의 2차 보강(2026-11-20, PR #663 보강의 적대적 검토 P3 둘).

1. 손으로 고친 죽은 칸 - service 연결이 `can.chat_engine: true` 를 들고 있어도 종류가 켤 수 없어 죽은 칸이다(`capability_on` 이 거짓). 종류를 local 로 바꾸는 토큰 저장이 그 칸을
   살리면 켜기다 - `tasks.newly_enabled` 가 "지금 켜짐" 을 종류까지 보고 잰다. 세션의 저장은 그대로 된다.
2. 거절 문장의 사람의 길 - `nabla engine setup` 은 엔진 연결 하나만 다룬다. 엔진 연결이 아닌데 `chat_engine` 을 켠 연결의 열쇠 거절은 연결 열쇠 CLI 를 가리킨다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다. 토큰 · 세션은 요청마다 명시한다.
"""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io, chat_engine, tasks
from backend import connection_capabilities as groups
from backend.main import create_app
from conftest import TEST_API_TOKEN
from _chat_engine_world import world

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
CAP = chat_engine.CAPABILITY


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


def session(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def hand_edited_inert(conn_id: str) -> bytes:
    """service 연결을 저장한 뒤 파일에 `can.chat_engine: true` 를 손으로 적는다 - 종류가 켤 수 없어 죽은 칸이다."""
    tasks.put_connection(conn_id, {"kind": "service", "service": "claude", "can": {}, "allow": {"agents": ["codex"]}})
    path = tasks.connection_path(conn_id)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["can"] = {**doc["can"], CAP: True}
    atomic_io.write_json(path, doc)
    conn = tasks.get_connection(conn_id)
    assert conn["can"][CAP] is True and not groups.capability_on(conn["can"], conn["kind"], CAP)
    return path.read_bytes()


def as_local(conn_id: str) -> dict:
    conn = tasks.get_connection(conn_id)
    return {"kind": "local", "service": conn["service"], "can": {**conn["can"], CAP: True}, "allow": conn["allow"]}


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_save_that_changes_the_kind_cannot_bring_a_dead_engine_flag_to_life(root, client, mode):
    before = hand_edited_inert("svc-a")
    policy(mode)
    refused = client.put("/api/connections/svc-a", json=as_local("svc-a"), headers=TOKEN)
    assert refused.status_code == 403 and refused.json()["needs"] == "session", refused.text
    if mode == "none":
        assert refused.json()["detail"] == tasks.CHAT_ENGINE_SESSION_ONLY
    assert tasks.connection_path("svc-a").read_bytes() == before
    conn = tasks.get_connection("svc-a")
    assert conn["kind"] == "service" and not groups.capability_on(conn["can"], conn["kind"], CAP)


def test_a_browser_session_can_still_make_that_change(root, client):
    hand_edited_inert("svc-a")
    saved = client.put("/api/connections/svc-a", json=as_local("svc-a"), headers=session(client))
    assert saved.status_code == 200, saved.text
    conn = tasks.get_connection("svc-a")
    assert groups.capability_on(conn["can"], conn["kind"], CAP)


def test_the_domain_save_not_from_a_session_refuses_the_same_change(root):
    before = hand_edited_inert("svc-a")
    with pytest.raises(tasks.SessionOnly) as refused:
        tasks.put_connection("svc-a", as_local("svc-a"), session=False)
    assert str(refused.value) == tasks.CHAT_ENGINE_SESSION_ONLY
    assert tasks.connection_path("svc-a").read_bytes() == before


def test_already_on_means_live_for_the_current_kind():
    """칸이 참이어도 지금 종류로 죽어 있으면 꺼진 것으로 본다. 살아 있으면 그대로 켜진 것이다(켜진 채 다른 칸을 고치는 저장은 지금처럼 지난다)."""
    body = {"kind": "local", "can": {CAP: True}}
    assert tasks.newly_enabled({"kind": "service", "can": {CAP: True}}, body) == [CAP]
    assert tasks.newly_enabled({"kind": "local", "can": {CAP: True}}, body) == []
    assert tasks.newly_enabled({"kind": "local", "can": {CAP: False}}, body) == [CAP]


def test_a_token_save_that_keeps_a_live_engine_on_still_works(root, client):
    """엄하게 한 것은 죽은 칸뿐이다 - 켜진 엔진 연결의 다른 칸을 토큰으로 고치는 저장은 지금처럼 된다(정책 `none`)."""
    tasks.put_connection("eng-b", {"kind": "local", "service": "claude", "can": {CAP: True}, "allow": {}})
    conn = tasks.get_connection("eng-b")
    body = {"kind": "local", "service": conn["service"], "can": conn["can"], "allow": {"agents": ["codex"]}}
    saved = client.put("/api/connections/eng-b", json=body, headers=TOKEN)
    assert saved.status_code == 200, saved.text


def test_the_key_refusal_for_another_engine_connection_names_the_connection_key_cli(root, client):
    tasks.put_connection("eng-b", {"kind": "local", "service": "claude", "can": {CAP: True}, "allow": {}})
    for route in ("/api/connections/eng-b/key", "/api/connections/eng-b/key/rotate"):
        refused = client.post(route, headers=TOKEN)
        assert refused.status_code == 403, refused.text
        detail = refused.json()["detail"]
        assert detail == tasks.CHAT_ENGINE_BOUND_KEY_SESSION_ONLY
        assert "nabla connections key issue" in detail and "nabla engine setup" not in detail


def test_the_key_refusal_for_the_engine_connection_still_names_engine_setup(root, client):
    chat_engine.setup()
    refused = client.post(f"/api/connections/{chat_engine.CONNECTION_ID}/key/rotate", headers=TOKEN)
    assert refused.status_code == 403 and refused.json()["detail"] == tasks.CHAT_ENGINE_KEY_SESSION_ONLY, refused.text
    assert "nabla engine setup" in refused.json()["detail"]
