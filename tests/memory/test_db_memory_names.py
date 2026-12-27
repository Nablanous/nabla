"""사람의 화면이 읽는 기억 목록(D770) - 프로젝트의 기억만 거르기, 열쇠 대신 이름, 한 에이전트의 것 모으기. 진짜 앱과 저장소로 잰다."""
from __future__ import annotations

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from backend import chat_engines, projects, reports, storage, tasks
from backend.main import create_app
from backend.memory import names
from backend.memory.models import Caller, write_request
from backend.memory.store import default_store

from _paths import REPO_ROOT

SITE, DOCS, TEAM = "project:0123456789abcdef", "project:fedcba9876543210", "team:release"


@pytest.fixture
def client(memdb, tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "structures" / "release.json").write_text(json.dumps({"meta": {"id": "release", "name": "Release team"}}), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(projects, "list_projects", lambda **_: [{"project_id": SITE[8:], "name": "Site"}])
    monkeypatch.setattr(chat_engines, "display_namer", lambda: {"claudeAgent": "Claude"}.get)
    monkeypatch.setattr(reports, "get_agent", lambda ident: {"id": "grok-bot", "name": "Grok Bot"} if ident == "grok-bot" else None)
    monkeypatch.setattr(tasks, "get_connection", lambda ident: {"id": "desk", "name": "Desktop app"} if ident == "desk" else None)
    monkeypatch.setenv("NABLA_MOCK", "1")
    return TestClient(create_app())


def _save(agent: str, body: str, *, connection: str | None = None, owner_agent: str | None = None, **given) -> str:
    caller = Caller(kind="agent", agent_id=agent, owner_agent_id=owner_agent, connection=connection, session_id="s",
                    task_ids=frozenset({SITE, DOCS, TEAM, "run:r1"}))
    return default_store().write(caller, write_request({"body": body, **given}))["id"]


def _rows(client: TestClient, **params) -> dict[str, dict]:
    answer = client.get("/api/memory/search", params={"mode": "keyword", "limit": 50, **params})
    assert answer.status_code == 200, answer.text
    return {row["body"]: row for row in answer.json()["results"]}


@pytest.fixture
def saved(client):
    _save("basic:claudeAgent", "Site deploys from main.", scope="task", task_id=SITE)
    _save("codex", "Docs use Vale.", scope="task", task_id=DOCS)
    _save("codex", "Tag before building.", scope="task", task_id=TEAM)
    _save("squad--release", "Release on Tuesdays.", scope="task", task_id=TEAM)
    _save("basic:mcp-chatgpt-desktop", "Step two is done.", scope="task", task_id="run:r1")
    _save("grok-bot", "Prefers short replies.", scope="personal", connection="grok")
    _save("grok-bot", "My own checklist.", scope="agent", owner_agent="personal:grok-bot")
    _save("desk", "Saved from the desktop app.", scope="personal", connection="desk")
    return client


def test_project_memory_can_be_listed_apart_from_other_work(saved):
    assert set(_rows(saved, place="project")) == {"Site deploys from main.", "Docs use Vale."}
    assert set(_rows(saved, place="task")) == {"Tag before building.", "Release on Tuesdays.", "Step two is done."}
    assert set(_rows(saved, place="project", task_id=SITE)) == {"Site deploys from main."}
    assert len(_rows(saved)) == 8
    assert saved.get("/api/memory/search", params={"place": "folder"}).status_code == 400
    graph = saved.get("/api/memory/graph/overview", params={"place": "project", "include_concepts": "false"}).json()
    assert len([n for n in graph["nodes"] if n.get("scope") == "task"]) == 2


def test_the_list_names_the_place_and_the_agent(saved):
    found = {body: (row.get("place_name"), row.get("agent_name")) for body, row in _rows(saved).items()}
    assert found == {
        "Site deploys from main.": ("Site", "Claude"),
        "Docs use Vale.": (None, None),                              # 지운 프로젝트와 로스터 에이전트 - 화면이 일반 낱말 · 자기 로스터의 이름으로 쓴다
        "Tag before building.": ("Release team", None),
        "Release on Tuesdays.": ("Release team", "Release team"),     # Chat 에서 그 팀이 적은 것
        "Step two is done.": (None, "Chatgpt Desktop"),
        "Prefers short replies.": (None, "Grok Bot"),
        "My own checklist.": ("Grok Bot", "Grok Bot"),
        "Saved from the desktop app.": (None, "Desktop app"),
    }


def test_an_agent_reads_no_names(saved, monkeypatch):
    """이름은 사람의 화면 몫이다 - 연결의 답은 그대로다."""
    monkeypatch.setattr(tasks, "get_connection",
                        lambda ident: {"id": "desk", "kind": "local", "service": "claude", "name": "Desktop app", "can": {"memory_read": True}})
    rows = _rows(saved, connection="desk")
    assert rows and not any({"place_name", "agent_name"} & set(row) for row in rows.values())


def test_the_graphs_name_the_place_too(saved):
    nodes = saved.get("/api/memory/graph/overview", params={"scope": "task", "place": "project"}).json()["nodes"]
    assert {n["body"]: n.get("place_name") for n in nodes if n["node_type"] == "memory"} == {"Site deploys from main.": "Site", "Docs use Vale.": None}
    root = _rows(saved)["Tag before building."]["id"]
    assert [n.get("place_name") for n in saved.get("/api/memory/graph", params={"id": root}).json()["nodes"]] == ["Release team"]


def test_one_agent_gathers_what_it_wrote_anywhere_and_its_own(saved):
    person = saved.post("/api/memory/agents/roster:codex", json={"body": "Always run the linter."})
    assert person.status_code == 200, person.text
    assert set(_rows(saved, agent="codex")) == {"Docs use Vale.", "Tag before building.", "Always run the linter."}
    assert set(_rows(saved, agent="codex,basic:claudeAgent")) == {"Docs use Vale.", "Tag before building.", "Always run the linter.", "Site deploys from main."}
    assert saved.get("/api/memory/search", params={"agent": "codex,no spaces"}).status_code == 400


def test_a_name_that_cannot_be_read_never_stops_the_list(saved, monkeypatch):
    def broken(*_args, **_kw):
        raise OSError("disk")

    for module, name in ((projects, "list_projects"), (storage, "structure_snapshot"), (chat_engines, "display_namer"), (reports, "get_agent")):
        monkeypatch.setattr(module, name, broken)
    rows = _rows(saved)
    assert len(rows) == 8 and "place_name" not in rows["Site deploys from main."]
    assert names.attach([{"id": "m", "body": "x"}]) == [{"id": "m", "body": "x"}]


def test_a_note_an_agent_keeps_beside_it_names_its_owner(client):
    """Settings › Memory 의 Agents' notes(D546 · D798) - Chat 의 에이전트와 개인 에이전트는 로스터에 없어 서버가 이름을 준다. 로스터 에이전트의 이름은 화면이 이미 안다."""
    for agent in ("basic:claudeAgent", "personal:grok-bot", "squad--release", "codex", "gone:agent"):
        assert client.post("/api/memory/core", json={"agent_id": agent, "label": "working", "body": "Next: ship."}).status_code == 200
    blocks = client.get("/api/memory/core", params={"include_body": True}).json()["blocks"]
    assert {b["agent_id"]: b.get("agent_name") for b in blocks} == {
        "basic:claudeAgent": "Claude", "personal:grok-bot": "Grok Bot", "squad--release": "Release team", "codex": None, "gone:agent": None}
    assert {b["body"] for b in blocks} == {"Next: ship."}


def test_team_rows_and_requests_name_the_agent(client, monkeypatch):
    """동료는 로스터를 읽을 수 없으므로 서버가 이름을 싣는다(D785). 팀 기억의 줄은 모르는 이름을 비워 두고, 잠근 기억의 요청은 id 라도 남긴다 - 누구의 청인지는 있어야 답한다."""
    from backend import roster

    monkeypatch.setattr(roster, "get_agent", lambda ident: {"id": ident, "name": "Release writer"} if ident == "writer" else None)
    agents = ["basic:claudeAgent", "writer", "gone-agent", None]
    rows = names.with_author([{"id": "m", "provenance": {"agent": agent}} for agent in agents] + [{"id": "m"}])
    assert [row.get("agent_name") for row in rows] == ["Claude", "Release writer", None, None, None]
    assert [row["agent_name"] for row in names.with_agent([{"agent": agent} for agent in agents[:3]])] == ["Claude", "Release writer", "gone-agent"]
