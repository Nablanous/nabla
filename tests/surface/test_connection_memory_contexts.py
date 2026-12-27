"""연결의 기억 컨텍스트 열쇠(`allow.memory_contexts`, D719) — 연결 저장(`PUT /api/connections/{id}`)의 꼴 · 세션 전용 · 구역 거절과 `nabla connections set`.

열쇠를 **더하는** 저장은 그 연결의 MCP 클라이언트가 주인의 팀 · 프로젝트 기억을 읽게 되는 문이라 짝(D592)처럼 브라우저 세션 · CLI 만 된다. 빼기는 누구든 된다.
"""
from __future__ import annotations

import os
import shutil
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _paths import REPO_ROOT
from backend import atomic_io, cli, tasks
from backend.main import create_app
from backend.memory import contexts

pytestmark = pytest.mark.no_api_auth             # 자격은 명시한다 - 전역 토큰(`human()`)과 진짜 로그인으로 만든 브라우저 세션(`person(client)`)

PROJECT = "project:0123456789abcdef"
TEAM = "team:research-team"
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
SESSION_ONLY = ("Team and project memory can be added to a connection only from a browser session in the Nabla web app, "
                "or with nabla connections set --memory-context on this computer")


def human() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_LOAD_GATE", "off")
    return SimpleNamespace(root=root)


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


def test_adding_memory_keys_needs_a_browser_session_and_removing_does_not(hub, client):
    tasks.put_connection("desk", {"kind": "local", "service": "claude", "can": {"memory_read": True}})
    doc = client.get("/api/connections/desk", headers=human()).json()
    assert "memory_contexts" not in doc["allow"]
    bound = {**doc, "allow": {**doc["allow"], "memory_contexts": [PROJECT]}}
    refused = client.put("/api/connections/desk", headers=human(), json=bound)
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and refused.json()["detail"] == SESSION_ONLY
    assert "memory_contexts" not in tasks.get_connection("desk")["allow"]
    saved = client.put("/api/connections/desk", headers=person(client), json=bound)
    assert saved.status_code == 200 and saved.json()["allow"]["memory_contexts"] == [PROJECT]
    # 같은 열쇠를 다시 싣는 토큰 저장(다른 칸을 고치는 저장)은 더하기가 아니다
    again = client.put("/api/connections/desk", headers=human(), json={**saved.json(), "service": "codex"})
    assert again.status_code == 200 and again.json()["allow"]["memory_contexts"] == [PROJECT]
    more = {**again.json(), "allow": {**again.json()["allow"], "memory_contexts": [PROJECT, TEAM]}}
    assert client.put("/api/connections/desk", headers=human(), json=more).status_code == 403
    gone = {**again.json(), "allow": {k: v for k, v in again.json()["allow"].items() if k != "memory_contexts"}}
    assert client.put("/api/connections/desk", headers=human(), json=gone).status_code == 200      # 빼기는 토큰도 된다
    assert "memory_contexts" not in tasks.get_connection("desk")["allow"]


@pytest.mark.parametrize("keys", [["project:0123"], ["team:a/b"], ["task_" + "a" * 32], ["run:r1"], "project:0123456789abcdef",
                                  [f"team:s{i}" for i in range(contexts.CONNECTION_MAX + 1)]])
def test_memory_keys_must_be_team_or_project_keys_within_the_cap(hub, keys):
    with pytest.raises(tasks.Invalid, match="memory_contexts"):
        tasks.put_connection("desk", {"kind": "local", "allow": {"memory_contexts": keys}})


def test_repeated_memory_keys_fold_into_one(hub):
    doc = tasks.put_connection("desk", {"kind": "local", "allow": {"memory_contexts": [TEAM, PROJECT, TEAM]}})
    assert doc["allow"]["memory_contexts"] == [TEAM, PROJECT]
    assert contexts.of_connection(tasks.get_connection("desk")) == frozenset({TEAM, PROJECT})


def test_a_tenant_connection_cannot_bind_memory_keys(hub):
    with pytest.raises(tasks.Invalid, match="without a tenant"):
        tasks.put_connection("gw", {"kind": "personal", "tenant": "alice", "allow": {"memory_contexts": [PROJECT]}})
    tasks.put_connection("gw", {"kind": "personal", "tenant": "alice"})
    # 구역 칸을 빠뜨린 저장(화면 · 옛 클라이언트)도 구역을 이어 쓰므로 같은 거절이다
    with pytest.raises(tasks.Invalid, match="without a tenant"):
        tasks.put_connection("gw", {"kind": "personal", "allow": {"memory_contexts": [PROJECT]}})
    with pytest.raises(tasks.Invalid, match="without a tenant"):
        tasks.set_connection_access("gw", add_contexts=[PROJECT])
    # 손으로 고친 파일이 열쇠를 들고 있어도 집행되는 값은 비었다
    doc = tasks.get_connection("gw")
    doc["allow"]["memory_contexts"] = [PROJECT]
    atomic_io.write_json(tasks.connection_path("gw"), doc)
    assert contexts.of_connection(tasks.get_connection("gw")) == frozenset()


def test_connections_set_adds_and_removes_memory_keys(hub, capsys):
    tasks.put_connection("desk", {"kind": "local", "service": "claude", "can": {"memory_read": True}})
    assert cli.main(["connections", "set", "desk", "--memory-context", PROJECT, "--memory-context", TEAM]) == 0
    assert capsys.readouterr().out == f"updated connection desk: memory {PROJECT}, {TEAM} added\n"
    assert tasks.get_connection("desk")["allow"]["memory_contexts"] == [PROJECT, TEAM]
    assert cli.main(["connections", "set", "desk", "--memory-context", PROJECT]) == 0
    assert capsys.readouterr().out == "connection desk already has that access; nothing changed\n"
    assert cli.main(["connections", "set", "desk", "--remove-memory-context", PROJECT, "--remove-memory-context", TEAM]) == 0
    assert capsys.readouterr().out == f"updated connection desk: memory {PROJECT}, {TEAM} removed\n"
    assert "memory_contexts" not in tasks.get_connection("desk")["allow"]
    assert cli.main(["connections", "set", "desk", "--memory-context", "project:nope"]) == 2
    assert "allow.memory_contexts holds team:<team id> or project:<project id> keys" in capsys.readouterr().err
