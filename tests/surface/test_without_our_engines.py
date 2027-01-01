"""우리만의 엔진이 없는 판(D807) — 스웜 · 고르기 · 도구 짓기 · 시험을 맡는 모듈이 없을 때 앱이 넘어지지 않고 무엇을 못 하는지 말하는가.

공개판은 그 파일들을 싣지 않는다. 개발 트리에서는 그 이름들을 막아 같은 판을 흉내 내므로 이 시험은 두 트리에서 같은 것을 잰다.
"""
from __future__ import annotations

import importlib
import json
import sys

import pytest
from httpx import ASGITransport, AsyncClient

from backend import chat_engine, cli, eval_runs_api, ingress, optional_modules, own_computers, storage, swarm
from backend.chat_engine import EngineError
from backend.main import create_app

from _chat_engine_world import skill, world
from _engine_fake import engine_world
from _surface_helpers import client_for, make_surface_app

OURS = ("backend.selection", "backend.expertise", "backend.toolsmith", "backend.evaluation", "backend.agent_kit", "backend.agent_practices",
        "backend.swarm_ledger", "backend.swarm_plan", "backend.swarm_launch", "backend.swarm_git", "backend.swarm_room",
        "backend.executor.swarm_codex", "backend.executor.swarm_engine", "backend.executor.swarm_folders", "backend.executor.swarm_record", "backend.executor.swarm_resume", "backend.executor.swarm_seats")
SWARM_TEAM = {
    "meta": {"id": "army", "name": "army", "version": 1, "status": "draft"},
    "graph": {"nodes": [{"id": "one", "model": {"id": "claude-code"}, "role_prompt": "work"}, {"id": "two", "model": {"id": "claude-code"}, "role_prompt": "work"}],
              "edges": [], "parallel_groups": [], "final_output": "one"},
    "policy": {"max_parallel": 2, "on_node_failure": "abort", "retry_per_node": 0, "orchestration": {"mode": "swarm", "conductor": "one"}},
}


@pytest.fixture(autouse=True)
def without_our_engines(monkeypatch):
    for name in OURS:
        parent, _, leaf = name.rpartition(".")
        monkeypatch.delattr(importlib.import_module(parent), leaf, raising=False)
        for loaded in [name, *(each for each in sys.modules if each.startswith(name + "."))]:
            monkeypatch.setitem(sys.modules, loaded, None)
    assert not any(optional_modules.present(name) for name in OURS)


# ── 스웜 ─────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_app_says_there_is_no_swarm_and_starts_none(tmp_path, monkeypatch):
    async with client_for(make_surface_app(tmp_path, monkeypatch)) as c:
        for got in (await c.get("/api/swarm/workers"), await c.post("/api/swarm/suggest", json={"task": "Build it"}), await c.put("/api/swarm/accounts/claude", json={"at_once": 9})):
            assert (got.status_code, got.json()["detail"]) == (404, swarm.ABSENT)
        refused = await c.post("/api/runs", json={"query": "Build it", "swarm": {"agents": ["claude"]}})
        assert (refused.status_code, refused.json()["detail"]) == (400, swarm.ABSENT)
    assert not list((tmp_path / "runs").glob("*"))


@pytest.mark.asyncio
async def test_a_team_saved_as_a_swarm_opens_but_does_not_start(tmp_path, monkeypatch):
    app = make_surface_app(tmp_path, monkeypatch)
    (tmp_path / "structures" / "army.json").write_text(json.dumps(SWARM_TEAM), encoding="utf-8")
    async with client_for(app) as c:
        opened = await c.get("/api/structures/army")
        assert opened.status_code == 200 and opened.json()["policy"]["orchestration"]["mode"] == "swarm"
        assert swarm.ABSENT in (await c.post("/api/structures/validate", json=SWARM_TEAM)).json()["errors"]
        refused = await c.post("/api/runs", json={"query": "Build it", "structure_id": "army"})
        assert refused.status_code in (400, 422) and swarm.ABSENT in refused.text
    assert not list((tmp_path / "runs").glob("*"))


@pytest.mark.asyncio
async def test_a_swarm_that_ran_elsewhere_stays_readable_but_does_not_go_on(tmp_path, monkeypatch):
    app = make_surface_app(tmp_path, monkeypatch)
    lead = {"id": "coordinator", "model": {"id": "claude-code"}, "role_prompt": "split", "swarm": {"workers": ["one"]}}
    struct = {**SWARM_TEAM, "graph": {**SWARM_TEAM["graph"], "nodes": [lead, {**SWARM_TEAM["graph"]["nodes"][0], "is_template": True}], "final_output": "coordinator"},
              "policy": {"max_parallel": 2, "on_node_failure": "abort", "retry_per_node": 0}}
    where = tmp_path / "runs" / "2026-12-24" / "run_0123456789ab"
    results = swarm.results_dir(where, "coordinator", 1)
    results.mkdir(parents=True)
    (results / "api.md").write_text("The API is typed.", encoding="utf-8")
    pieces = [{"id": "api", "title": "API", "task": "Type the API", "state": "done", "output": "api.md"}, {"id": "docs", "title": "Docs", "task": "Write the docs", "state": "ready"}]
    swarm.record_path(where, "coordinator", 1).write_text(json.dumps({"node": "coordinator", "iteration": 1, "phase": "stopped", "items": pieces, "counts": {"done": 1, "total": 2}}), encoding="utf-8")
    (where / "run.json").write_text(json.dumps({"run_id": "0123456789ab", "status": "usage_limited", "query": "Type it", "structure": struct, "node_executions": []}), encoding="utf-8")
    async with client_for(app) as c:
        [seen] = (await c.get("/api/runs/0123456789ab/swarm")).json()["swarms"]
        assert [item["state"] for item in seen["items"]] == ["done", "ready"] and seen["live"] is False
        piece = await c.get("/api/runs/0123456789ab/swarm/piece", params={"node": "coordinator", "item": "api"})
        assert piece.json()["piece"]["result"] == "The API is typed."
        refused = await c.post("/api/runs/0123456789ab/resume")
        assert refused.status_code == 400 and "this edition of Nabla cannot run a swarm" in refused.json()["detail"]
    assert [path.name for path in where.parent.iterdir()] == ["run_0123456789ab"]


def test_the_commands_say_so_too(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    assert cli.main(["swarm", "run", "Build it", "--here", "--mock"]) == 2 and f"✗ {swarm.ABSENT}" in capsys.readouterr().err
    assert cli.main(["swarm", "workers"]) == 1 and f"✗ {swarm.ABSENT}" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


@pytest.mark.human_api
@pytest.mark.asyncio
async def test_a_card_in_the_conversation_learns_why_it_cannot_start(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    folder = tmp_path / "scratch"
    folder.mkdir()
    card = {"thread": fake.web_thread(str(folder), "Type the API"), "item": "toolu_01Card"}
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8100") as c:
        started = await c.post("/api/engine/swarms", json={**card, "goal": "Type the whole API", "swarm": {"agents": ["claude"]}})
        assert (started.status_code, started.json()["detail"]) == (400, swarm.ABSENT)
        tested = await c.post("/api/engine/tests", json={**card, "eval": "e1", "agent": "claude"})
        assert (tested.status_code, tested.json()["detail"]) == (404, eval_runs_api.ABSENT)
        assert (await c.get("/api/engine/swarms", params=card)).json()["run"] is None
    # 본인의 다른 컴퓨터에서 누른 같은 카드(D886)도 같은 까닭을 듣는다
    asked = own_computers._Asked(app, ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: True))
    async with AsyncClient(transport=ASGITransport(app=asked), base_url="http://127.0.0.1", headers={"Authorization": ""}) as laptop:
        assert (await laptop.post("/api/chat-cards/crew", json={"task": "Build it"})).json() == {"workers": [], "defaults": {}, "plan": None, "refused": swarm.ABSENT}
        assert (await laptop.post("/api/chat-cards/test-plan", json={"eval": "e1", "agent": "claude"})).json() == {"plan": None, "refused": eval_runs_api.ABSENT}
        started = await laptop.post("/api/chat-cards/swarm", json={**card, "goal": "Type the whole API", "swarm": {"agents": ["claude"]}})
        assert (started.status_code, started.json()) == (400, {"detail": swarm.ABSENT})
    assert not (root / "inbox" / "chat-swarms").exists()


# ── 대화의 에이전트가 읽는 것 ──────────────────────────────────────────────
@pytest.fixture
def chat(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


def test_the_guides_that_are_read_never_point_to_one_that_is_not_here(chat):
    for name in ("build_agent", "build_team", "build_squad", "build_workflow", "build_capability"):
        text = chat_engine.skills_read(name)["body"]
        assert "## 작업 절차" in text and not any(mark in text for mark in ("{mcp_servers}", "{fields}", "{kinds}", "{shapes}", "{ways}")), name
        assert not any(f"`{absent}`" in text for absent in ("build_swarm", "build_tools", "build_tests", "ways_to_work")), name
    for name in ("build_swarm", "build_tools", "build_tests", "ways_to_work"):
        with pytest.raises(EngineError) as refused:
            chat_engine.skills_read(name)
        assert (refused.value.status, str(refused.value)) == (404, "This edition of Nabla cannot do what that skill is for")


def test_an_agent_without_the_kit_is_told_how_to_look_for_itself(chat):
    with pytest.raises(EngineError) as refused:
        chat_engine.agents_kit({"work": ["Review the change"]})
    assert (refused.value.status, str(refused.value)) == (404, chat_engine.NO_KIT)
    # 카드의 글을 보는 일은 고르는 엔진 없이도 된다
    planned = {"name": "Reviewer", "description": "Reviews a change", "instructions": "Read token = sk-fixturefixturefixture1234 first."}
    assert chat_engine.agents_kit({"check": True, "agents": [planned]})["problems"]
    skill("review_diff", title="Review a diff", description="Review a change before it is merged")
    assert [row["name"] for row in chat_engine.skills_search({"query": "review"})["skills"]] == ["review_diff"]
    assert "github" in [row["id"] for row in chat_engine.apps_list({"query": "github"})["apps"]]
    assert chat_engine.tools_search({"query": "sum"})["tools"] == []
