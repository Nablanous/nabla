"""`Start chats with Full access` 스위치의 문 — 브라우저 세션만 켠다 · Full 을 못 거는 에이전트에는 켜지 않는다 · 지운 에이전트는 스위치를 놓는다(`backend/chat_yolo.py`).

스위치는 새 대화의 기본을 넓히므로 Del 의 도구 · 번들이 쓰는 로스터 정의가 아니라 사람의 문 하나로만 쓰인다. 화면은 로스터 응답의 `chat_permissions.yolo` 를 읽는다.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from backend import api_auth, chat_yolo, roster, roster_api, storage


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    docs = {"claude": {"id": "claude", "name": "Claude", "runtime": "cli", "engine": {"model_id": "claude-code"}, "source": "user"},
            "tool": {"id": "tool", "name": "Tool", "runtime": "cli", "engine": {"model_id": "local-tool"}, "source": "user"}}
    monkeypatch.setattr(roster, "get_agent", docs.get)
    rows = [{"id": "local-tool", "interface": "cli", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"]}},
            {"id": "claude-code", "interface": "cli", "command": "claude"}]
    monkeypatch.setattr(storage, "read_model_rows", lambda: rows)
    allowed = {"session": True}

    def fake_session(request: Request, message: str = "") -> None:
        if not allowed["session"]:
            raise HTTPException(403, message)

    monkeypatch.setattr(api_auth, "require_session", fake_session)
    app = FastAPI()
    app.include_router(roster_api.router, prefix="/api")
    test = TestClient(app)
    test.allowed = allowed
    return test


def put(client, agent, body):
    return client.put(f"/api/registry/roster/{agent}/yolo", json=body)


def test_a_browser_session_turns_it_on_and_off(client, tmp_path):
    assert put(client, "claude", {"enabled": True}).json() == {"id": "claude", "yolo": True}
    assert chat_yolo.enabled("claude")
    assert put(client, "claude", {"enabled": False}).json() == {"id": "claude", "yolo": False}
    assert not chat_yolo.enabled("claude")


def test_a_machine_token_cannot_turn_it_on(client):
    client.allowed["session"] = False
    assert put(client, "claude", {"enabled": True}).status_code == 403
    assert not chat_yolo.enabled("claude")


@pytest.mark.parametrize("body", [{"enabled": "true"}, {}, {"enabled": True, "agent": "other"}, ["enabled"], None])
def test_only_the_one_field_is_taken(client, body):
    assert put(client, "claude", body).status_code == 400
    assert not chat_yolo.enabled("claude")


def test_an_agent_that_cannot_keep_full_access_is_refused(client):
    refused = put(client, "tool", {"enabled": True})
    assert refused.status_code == 409 and "Full access" in refused.json()["detail"]
    assert not chat_yolo.enabled("tool")
    assert put(client, "tool", {"enabled": False}).status_code == 200    # 끄기는 언제나 된다


def test_an_unknown_agent_is_not_found(client):
    assert put(client, "nobody", {"enabled": True}).status_code == 404


def test_a_broken_file_reads_as_off(tmp_path):
    path = tmp_path / "config" / "chat-yolo.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert not chat_yolo.enabled("claude", root=tmp_path)
    path.write_text('{"agents": "claude"}', encoding="utf-8")
    assert not chat_yolo.enabled("claude", root=tmp_path)


def test_forget_drops_only_that_agent(tmp_path):
    chat_yolo.set_enabled("a", True, root=tmp_path)
    chat_yolo.set_enabled("b", True, root=tmp_path)
    chat_yolo.forget("a", root=tmp_path)
    assert not chat_yolo.enabled("a", root=tmp_path) and chat_yolo.enabled("b", root=tmp_path)
