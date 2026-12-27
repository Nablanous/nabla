"""준비된 팀(D812)의 라우트 - 진짜 앱에서 팀을 더하면 에이전트 · 스킬 · 팀이 그 사람의 것으로 서고, 실패하면 아무것도 남지 않는다."""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, chat_engine, roster, skill_store, storage
from backend.main import create_app
from backend.ready_teams import add as adding
from backend.ready_teams.members import BY_ID as MEMBERS
from backend.ready_teams.teams import BY_ID as TEAMS, TEAMS as ALL, people
from conftest import TEST_API_TOKEN

from _chat_engine_world import skill, world

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


@pytest.fixture
def client(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    return TestClient(create_app(), **LOCAL)


@pytest.fixture
def person(client):
    """브라우저 세션 - 에이전트를 만드는 문은 이것만 연다."""
    store = client.app.state.api_auth
    _, raw = store.login(TEST_API_TOKEN, "pytest human")
    return {"Cookie": f"{store.cookie_name}={raw}"}


def add(client, person, ready):
    answer = client.post(f"/api/ready-teams/{ready}/add", headers=person)
    assert answer.status_code == 200, answer.text
    return answer.json()


def everything():
    """이 PC 에 서 있는 것 - 에이전트 · 스킬 · 팀 · 더한 기록."""
    skills = storage.registry_dir() / "skills"
    return (sorted(doc["id"] for doc in roster.list_agents()), sorted(path.name for path in skills.glob("*.md")) if skills.exists() else [],
            sorted(row["meta"]["id"] for row in storage.list_structures()), adding._path().exists())


def test_the_shelf_lists_every_team_and_leaves_the_computer_alone(client, person):
    before = everything()
    rows = client.get("/api/ready-teams", headers=person).json()["teams"]
    assert [row["id"] for row in rows] == [team.id for team in ALL] and all(row["team"] is None for row in rows)
    assert [member["name"] for member in rows[0]["members"]] == ["Tech Lead", "Developer", "Test Engineer", "Code Reviewer"]
    one = client.get("/api/ready-teams/development", headers=person).json()
    assert one["problem"] is None and all(member["base"] and member["agent"] is None for member in one["members"])
    assert client.get("/api/ready-teams/nothing", headers=person).status_code == 404
    assert everything() == before


@pytest.mark.parametrize("ready", TEAMS)
def test_every_team_becomes_a_saved_team_that_chat_can_lead(client, person, ready):
    out = add(client, person, ready)
    struct = storage.get_structure(out["team"])
    assert [node["agent_ref"] for node in struct["graph"]["nodes"]] == out["agents"] == out["created"]
    assert struct["policy"]["orchestration"]["conductor"] == struct["graph"]["nodes"][0]["id"]
    for ident, member in zip(out["agents"], people(TEAMS[ready])):
        doc = roster.get_agent(ident)
        assert (doc["name"], doc["provenance"]["made_as"]) == (MEMBERS[member].name, "custom")
        assert (doc["profileIcon"], doc["profileColor"], doc["profileHead"]) == (MEMBERS[member].icon, MEMBERS[member].color, MEMBERS[member].head)
        assert doc["harness"].get("skills", []) == [f"{name}.md" for name in MEMBERS[member].skills]
    row = next(row for row in client.get("/api/engine/agents", headers=person).json()["agents"] if row.get("teamId") == out["team"])
    assert row["refusal"] is None and row["enabled"] and row["memberCount"] == len(out["agents"])


def test_the_lead_gets_a_target_for_every_member(client, person):
    """리더의 지침에 멤버마다 넘길 대상과 이 팀의 배역이 온전히 실린다 - 잘리거나 넘길 수 없는 멤버가 없다."""
    for ready, team in TEAMS.items():
        out = add(client, person, ready)
        item = next(item for item in chat_engine.engine_agents() if item.team and item.team["teamId"] == out["team"])
        section = item.team["section"]
        assert "넘길 수 없다" not in section and "싣지 못한" not in section, ready
        for member, part in team.parts:
            assert part in section, (ready, member)
        assert item.team["role"] == team.order


def test_teams_share_their_people(client, person):
    first, second = add(client, person, "development"), add(client, person, "bug-fix")
    assert second["agents"][0] == first["agents"][0] and second["created"] == [second["agents"][1]]
    shown = client.get("/api/ready-teams/code-review", headers=person).json()["members"]
    assert [member["agent"] is None for member in shown] == [False, False, True, False]


def test_adding_twice_gives_the_same_team(client, person):
    first, again = add(client, person, "research"), add(client, person, "research")
    assert again == {**first, "created": [], "already": True}
    assert next(row for row in client.get("/api/ready-teams", headers=person).json()["teams"] if row["id"] == "research")["team"] == first["team"]


def test_what_was_deleted_can_be_added_again(client, person):
    first = add(client, person, "research")
    storage.delete_structure(first["team"])
    roster.delete_agent(first["agents"][2])
    again = add(client, person, "research")
    assert not again["already"] and again["agents"][:2] == first["agents"][:2] and len(again["created"]) == 1


def test_your_own_things_keep_their_names(client, person):
    """같은 이름의 에이전트와 스킬이 이미 있으면 그대로 두고, 새 에이전트는 이름을 달리하며 스킬은 있는 것을 붙인다."""
    chat_engine.create_agent({"name": "Researcher", "baseAgent": "claude"})
    skill("source_check", title="My way")
    out = add(client, person, "research")
    assert roster.get_agent(out["agents"][1])["name"] == "Researcher 2" and out["agents"][1] != "researcher"
    assert skill_store.load("source_check").title == "My way"
    assert roster.get_agent(out["agents"][1])["harness"]["skills"] == ["source_check.md"]


def _break_third_agent(patch):
    made, real = [], chat_engine.create_agent

    def create(body):
        made.append(body["name"])
        if len(made) == 3:
            raise chat_engine.EngineError(503, "unavailable", "Nabla could not save the new agent, and nothing was kept. Try again")
        return real(body)
    patch.setattr(chat_engine, "create_agent", create)


def _break_team(patch):
    def save(*args, **kwargs):
        raise ValueError("Broken team")
    patch.setattr(storage, "save_structure", save)


def _break_record(patch):
    real = atomic_io.write_json

    def write(path, *args, **kwargs):
        if path.name == "ready-teams.json":
            raise TimeoutError
        return real(path, *args, **kwargs)
    patch.setattr(atomic_io, "write_json", write)


@pytest.mark.parametrize(("broken", "status"), [(_break_third_agent, 503), (_break_team, 400), (_break_record, 409)])
def test_a_failure_leaves_nothing_behind(client, person, monkeypatch, broken, status):
    before = everything()
    with monkeypatch.context() as patch:
        broken(patch)
        answer = client.post("/api/ready-teams/development/add", headers=person)
    assert answer.status_code == status, answer.text
    assert everything() == before
    assert not add(client, person, "development")["already"]


def test_only_a_person_in_the_app_adds_a_team(client):
    before = everything()
    assert client.post("/api/ready-teams/development/add", headers=TOKEN).status_code == 403
    assert client.post("/api/ready-teams/development/add").status_code == 401
    assert everything() == before


def test_without_a_provider_the_way_out_is_said(client, person, monkeypatch):
    monkeypatch.setattr("backend.chat_engine.build_bases", dict)
    monkeypatch.setattr("backend.chat_engine.spare_bases", dict)
    assert client.get("/api/ready-teams/research", headers=person).json()["problem"] == adding.NO_BASE
    answer = client.post("/api/ready-teams/research/add", headers=person)
    assert (answer.status_code, answer.json()["detail"]) == (409, adding.NO_BASE)


def test_a_broken_record_is_read_as_nothing_added(client, person):
    adding._path().parent.mkdir(parents=True, exist_ok=True)
    adding._path().write_text(json.dumps(["not", "a", "record"]), encoding="utf-8")
    assert all(row["team"] is None for row in client.get("/api/ready-teams", headers=person).json()["teams"])
