"""모델이 모두 은퇴한 행 - OpenAI 의 Deep Research 둘(o3-deep-research · o4-mini-deep-research, 2026-07-23 에 끝남)이 그 첫 보기다.

여기서 잠그는 것은 다섯이다.
  1. 새로 고르는 자리(모델 후보 · MCP 목록 · Del 과 추천의 후보 · 키 칸)에 두 이름도 그 행도 없다. 키가 없어 지금 못 쓰는 다른 행은 그대로 있다.
  2. 이미 그 모델을 적은 에이전트와 팀의 파일은 바뀌지 않고 열린다. 새로 적는 것만 거절한다.
  3. 시작하는 길마다 비용 문과 모델 앞에서 멈추고, 모델 이름 · 끝난 날 · 다른 모델을 고르라는 말을 한다. 다른 모델로 바꿔 돌지 않는다.
     스웜은 다른 일꾼이 돌 수 있어도 멈추고, 맡긴 Task 는 비용 문보다 먼저 말한다. Routine 의 회차는 `tests/engine/test_agent_routines.py` · `test_team_routines.py` 가 잰다.
  4. 에이전트의 페이지는 설치 · 로그인 · 키보다 모델이 끝난 것을 먼저 말하고, 같은 키를 쓰는 살아 있는 모델로 옮길 수 있다.
  5. "기본 모델은 목록 안에 있다"는 규칙은 모델이 모두 은퇴한 출하 행에서만 풀린다. 옛 판의 뿌리를 새 씨앗으로 합쳐도 같다.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import date
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from backend import (agent_profiles, api_keys, atomic_io, availability, chat_engine, chat_engine_leads, chat_operate, model_catalog, node_chat, roster, spend_gate, storage, swarm,
                     system_load, task_conditions, tasks)
from backend.automations import chat_runs
from backend.executor.adapters import build_adapter
from backend.main import RunManager, create_app
from backend.memory import api as memory_api
from backend.optional_modules import lazy
from backend.schema.validator import validate_structure

from _optional import needs, needs_seed_roster
from _paths import REPO_ROOT

# 공개판에 없는 모듈 둘 - 이름만 쥐고 처음 쓸 때 읽는다(D663)
people_sessions = lazy("backend.people_sessions")
platform_candidates = lazy("backend.platform_candidates")
swarm_launch = lazy("backend.swarm_launch")
task_delegation = lazy("backend.task_delegation")

ROW, O3, O4, DAY = "openai-deep-research", "o3-deep-research", "o4-mini-deep-research", "2026-07-23"
TODAY = date(2026, 12, 27)
AGO = (TODAY - date.fromisoformat(DAY)).days
#: 노드나 에이전트가 적은 서브모델 → 멈출 때 말하는 모델 이름(비우면 행의 기본이다)
PICKS = {O3: O3, O4: O4, None: O4}
DEEP = {"deep-o3": O3, "deep-o4": O4, "deep-own": O4}


def old_agent(aid: str, submodel: str | None) -> dict[str, Any]:
    """앞 판이 저장한 에이전트 문서 - 그때의 목록(`engine.submodels`)이 함께 적혀 있다."""
    return {"id": aid, "name": aid.title(), "runtime": "openai_responses", "surface": "headless", "source": "user", "enabled": True,
            "engine": {"model_id": ROW, "model": O4, "submodels": [O4, O3], **({"submodel": submodel} if submodel else {})},
            "auth": {"api_key_env": "OPENAI_API_KEY"}, "harness": {}}


def old_team(tid: str, *nodes: dict[str, Any]) -> dict[str, Any]:
    rows = [{"role_prompt": "Research it", **n} for n in nodes]
    return {"meta": {"id": tid, "name": tid, "version": 1, "status": "draft"},
            "graph": {"nodes": rows, "edges": [], "parallel_groups": [], "final_output": rows[-1]["id"]},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


def ref(submodel: str | None) -> dict[str, Any]:
    return {"id": ROW, **({"submodel": submodel} if submodel else {})}


def says_it_ended(text: str, name: str) -> None:
    assert name in text and DAY in text, text
    assert "choose another model" in text.lower(), text
    assert "OPENAI_API_KEY" not in text and "key" not in text.lower(), text


@pytest.fixture
def world(tmp_path, monkeypatch):
    """registry 사본 위의 앱 - 실제 어댑터 공장을 쓰되 시작과 비용 문을 가로채 센다. OpenAI 키는 없다."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    agents = tmp_path / "registry" / "roster"
    agents.mkdir(exist_ok=True)
    for aid, sub in (("deep-o3", O3), ("deep-o4", O4), ("deep-own", None)):
        (agents / f"{aid}.json").write_text(json.dumps(old_agent(aid, sub)), encoding="utf-8")
    reached: list[str] = []
    monkeypatch.setattr(RunManager, "start", lambda self, *a, **k: reached.append("start"))
    app = create_app()
    app.state.adapter_factory = build_adapter
    app.state.run_admission = lambda **kw: reached.append("cost gate")
    return SimpleNamespace(app=app, root=tmp_path, reached=reached)


async def post(world, path: str, body: dict[str, Any]) -> str:
    async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
        answer = await client.post(path, json=body)
    assert answer.status_code == 400, answer.text
    assert world.reached == [], "비용 문이나 시작까지 갔다"
    return answer.json()["detail"]


# ── 1. 고르는 자리 ───────────────────────────────────────────────────────
def test_the_row_stays_for_the_date_but_has_nothing_to_pick(world):
    rows = {m["id"]: m for m in storage.list_models()}
    row = rows[ROW]
    assert row["submodels"] == [] and row["retire_after"] == {O3: DAY, O4: DAY}
    assert row["available"] is False and row["model_disabled"] is False and not row.get("pricing")
    says_it_ended(row["availability_reason"], O4)
    assert [m["id"] for m in rows.values() if availability.row_ended(m, today=TODAY)] == [ROW]          # 키 없는 행 · 설치 안 된 행은 들지 않는다
    assert rows["gemini-deep-research"]["submodels"] and rows["openai-api"]["available"] is False and rows["openai-api"]["submodels"]


@pytest.mark.parametrize("aid", ["deep-o3", "deep-o4", "deep-own"])
def test_an_agent_on_the_row_offers_no_model(world, aid):
    entry, doc = roster.model_row(ROW), roster.get_agent(aid)
    assert agent_profiles.candidate_submodels(entry, doc) == []
    assert task_conditions.model_options(aid) == ([], None)                     # 고를 것도, 고르지 않았을 때의 기본도 없다
    assert agent_profiles._build_models_section(doc, entry, computed_at="2026-12-27T00:00:00Z") == []   # 추천과 자동 배정의 후보


def connect(*agents: str, teams: tuple[str, ...] = ()) -> dict[str, Any]:
    return tasks.put_connection("bot", {"kind": "local", "service": "claude", "transport": "stdio", "auto_accept": [],
                                        "allow": {"agents": list(agents), "teams": list(teams), "workspace_roots": [], "max_permission": "edits"}})


@needs("backend.task_delegation")
@pytest.mark.parametrize("profile", ["read", "unreadable"])
def test_the_lists_an_agent_reads_over_mcp_name_no_ended_model(world, monkeypatch, profile):
    """`list_agents` 의 진짜 다리(서버의 라우트까지) · `chat_agents` · 에이전트 세션의 목록. 에이전트는 남고 끝난 이름과 고를 것이 없는 행만 빠진다."""
    alive = {**old_agent("alive", None), "engine": {"model_id": "openai-api", "submodel": "alive-model"}}
    (world.root / "registry" / "roster" / "alive.json").write_text(json.dumps(alive), encoding="utf-8")
    conn, client = connect(*DEEP, "alive"), TestClient(world.app)

    def forward(request: httpx.Request) -> httpx.Response:
        if profile == "unreadable" and request.url.path.endswith("/profile"):
            return httpx.Response(500, json={"detail": "no"})
        got = client.request(request.method, request.url.path, params=request.url.params, content=request.content,
                             headers={"authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]})
        return httpx.Response(got.status_code, content=got.content, headers={"content-type": "application/json"})

    listed = {row["id"]: row for row in task_delegation.TaskDelegation(connection="bot", transport=httpx.MockTransport(forward)).list_agents()["agents"]}
    assert set(listed) == {*DEEP, "alive"} and {aid: listed[aid]["models"] for aid in DEEP} == dict.fromkeys(DEEP, [])
    assert "alive-model" in {m["submodel"] for m in listed["alive"]["models"]}                 # 프로필을 못 읽어도 살아 있는 에이전트는 제 모델을 말한다

    monkeypatch.setattr(memory_api, "_session_ctx", lambda request: ({}, {}))
    for rows in (chat_operate.options(conn)["agents"], memory_api.list_session_agents(None)["agents"]):
        shown = {row["agent_id"]: (row["models"], row["default_model"]) for row in rows}
        assert {aid: shown[aid] for aid in DEEP} == dict.fromkeys(DEEP, ([], None)) and shown["alive"][1] == "alive-model"


def test_an_ended_pick_is_not_passed_off_as_another_model(world):
    """살아 있는 모델이 있는 행에서 끝난 이름을 적은 에이전트 - 목록은 살아 있는 것을 내되, 고르지 않은 모델을 기본이라고 말하지 않는다."""
    row = {**roster.model_row(ROW), "submodels": ["o9-deep-research"], "api": {"model": "o9-deep-research"}}
    assert agent_profiles._primary_submodel(row, old_agent("x", O3)) == ""
    assert agent_profiles._primary_submodel(row, old_agent("x", None)) == "o9-deep-research"


def test_a_refreshed_list_that_still_names_them_offers_nothing_either(world):
    row = {**roster.model_row(ROW), "submodels": [O4, O3]}
    assert availability.row_ended(row, today=TODAY) and agent_profiles.candidate_submodels(row, old_agent("x", O3)) == []


@needs("backend.platform_candidates")
def test_the_candidates_del_and_recommendations_read_leave_the_row_out(world):
    models = storage.read_model_rows()
    agents = [old_agent("deep-o3", O3), old_agent("deep-own", None),
              *({"id": mid, "name": mid, "engine": {"model_id": mid}} for mid in ("gemini-deep-research", "openai-api"))]
    out = platform_candidates.build_candidate_rows(
        agents, models, usage_snapshot={}, benchmarks=[], benchmark_date=None, domain_benchmarks={}, profile={}, reserved=set(),
        available_fn=lambda entry, agent: (False, "API key not configured"))
    assert {row["agent_id"] for row in out} == {"gemini-deep-research", "openai-api"}                   # 키가 없는 행은 못 쓰는 채로 남는다
    assert not {O3, O4} & {row["model"].get("submodel") for row in out}


def test_the_openai_key_no_longer_says_it_opens_the_row(world):
    slot = {s["env"]: s for s in api_keys.slots()}
    assert ROW not in slot["OPENAI_API_KEY"]["models"] and "openai-api" in slot["OPENAI_API_KEY"]["models"]
    only = [m for m in api_keys._catalog_rows() if m["id"] == ROW]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(api_keys, "_catalog_rows", lambda: only)
        assert "OPENAI_API_KEY" in {s["env"] for s in api_keys.slots()}          # 키 칸 자체는 남는다


# ── 2. 이미 적은 문서 ────────────────────────────────────────────────────
def test_saved_agents_and_teams_open_unchanged_and_only_a_new_pick_is_refused(world):
    files = sorted((world.root / "registry" / "roster").glob("deep-*.json"))
    before = [f.read_bytes() for f in files]
    assert len(files) == 3
    team = old_team("deep_team", {"id": "a", "model": ref(O3)}, {"id": "b", "model": ref(None)}, {"id": "c", "agent_ref": "deep-o4"})
    path = world.root / "structures" / "deep_team.json"
    path.write_text(json.dumps(team), encoding="utf-8")
    storage.list_models()
    assert storage.get_structure("deep_team")["graph"]["nodes"] == team["graph"]["nodes"]
    assert validate_structure(team, registry_dir=world.root / "registry").valid
    for f in files:
        assert roster.get_agent(f.stem)["engine"] == json.loads(f.read_text(encoding="utf-8"))["engine"]
    assert [f.read_bytes() for f in files] == before and json.loads(path.read_text(encoding="utf-8")) == team
    saved = roster.get_agent("deep-own")
    roster._check_catalog_models(saved, saved)                                  # 이름만 바꾸는 저장은 막지 않는다
    for submodel, name in PICKS.items():
        doc = old_agent("brand-new", submodel)
        doc["engine"].pop("submodels")
        with pytest.raises(ValueError, match=rf"{name} \(discontinued {DAY}\)"):
            roster._check_catalog_models(doc, {})


# ── 3. 시작하는 길 ───────────────────────────────────────────────────────
@pytest.mark.parametrize("submodel,name", PICKS.items())
def test_the_sentence(submodel, name):
    row = next(m for m in model_catalog.project_rows(json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))) if m["id"] == ROW)
    first = "Default model" if submodel is None else "model"
    want = f"Node 'n' → {ROW}: {first} retired ({name}, {DAY} — {AGO}d ago). Choose another model"
    team = old_team("t", {"id": "n", "model": ref(submodel)})
    for state in ({"available": True}, {"available": False, "model_disabled": False, "availability_reason": "OPENAI_API_KEY is not set"}):
        shown = [{**row, "model_disabled": False, **state}]
        assert availability.unavailable_models_in(team, shown, today=TODAY) == [want], state
        assert availability.ended_nodes(team, shown, today=TODAY) == [want], state
    assert availability.ended_nodes(team, [{**row, "model_disabled": False}], today=date.fromisoformat(DAY)) == []       # 끝나는 날까지는 돈다


@pytest.mark.parametrize("submodel,name", PICKS.items())
async def test_a_team_a_single_model_and_a_resumed_run_stop_before_any_cost(world, monkeypatch, submodel, name):
    team = old_team("deep_team", {"id": "a", "model": ref(submodel)})
    says_it_ended(await post(world, "/api/runs", {"query": "q", "structure": team}), name)
    (world.root / "structures" / "deep_team.json").write_text(json.dumps(team), encoding="utf-8")
    says_it_ended(await post(world, "/api/runs", {"query": "q", "structure_id": "deep_team"}), name)
    single = {"query": "q", "model_id": ROW, **({"submodel": submodel} if submodel else {})}
    says_it_ended(await post(world, "/api/runs", single), name)
    says_it_ended(await post(world, "/api/runs", {**single, "effort": "high"}), name)                    # 강도 문구가 끝난 날을 가리지 않는다
    monkeypatch.setattr(storage, "get_run", lambda run_id: {"run_id": run_id, "status": "stopped", "query": "q", "structure": team})
    says_it_ended(await post(world, "/api/runs/0123456789ab/resume", {}), name)


@pytest.mark.parametrize("aid,name", [("deep-o3", O3), ("deep-o4", O4), ("deep-own", O4)])
@pytest.mark.parametrize("more", [{}, {"permission": "plan"}, {"strict": True}, {"permission": "plan", "strict": True}, {"effort": "high"}], ids=str)
async def test_an_agent_run_stops_with_the_date_whatever_else_would_refuse_it(world, aid, name, more):
    body = {"query": "q", "agent": {"id": aid, **({"strict_permission": True} if more.get("strict") else {}),
                                    **({"effort": more["effort"]} if "effort" in more else {})},
            **({"permission": more["permission"]} if "permission" in more else {})}
    says_it_ended(await post(world, "/api/runs", body), name)
    says_it_ended(await post(world, "/api/runs", {"query": "q", "structure": old_team("t", {"id": "n", "agent_ref": aid})}), name)


@pytest.mark.parametrize("aid,name", [("deep-o3", O3), ("deep-o4", O4), ("deep-own", O4)])
def test_chat_and_a_bot_chat_say_it_too(world, aid, name):
    rows = {row["id"]: row for row in roster.model_rows()}
    doc = {**roster.get_agent(aid), "agent_class": "custom"}
    refusal = chat_engine._build(doc, {"enabled": True}, rows).summary["refusal"]
    assert refusal["code"] == "model_unavailable"
    assert refusal["message"] == f"This agent's model, {name}, ended on {DAY}. Choose another model for the agent in Agent Hub."
    says_it_ended(chat_operate.cannot_run(aid, "plan"), name)
    other = chat_operate.cannot_run("deep-own", "plan", {"model": ref(O3)})      # 대화가 고른 모델이 에이전트의 설정보다 먼저다
    says_it_ended(other, O3)


@pytest.mark.parametrize("aid,name", [("deep-o3", O3), ("deep-o4", O4), ("deep-own", O4)])
def test_the_agents_page_names_the_end_before_the_missing_key(world, aid, name):
    """키를 넣어도 돌지 않는 에이전트에게 키를 넣으라고 하지 않는다. 같은 키를 쓰는 살아 있는 모델로 옮기면 그때 키를 말한다."""
    client = TestClient(world.app)
    said = client.get(f"/api/registry/roster/{aid}/status").json()
    assert said["key"] == "missing"
    assert said["readiness"] == {"state": "offline", "source": "model", "reason_code": "model_ended", "reason": f"This agent's model, {name}, ended on {DAY}.", "at": None}
    alive = next(m for m in storage.read_model_rows() if m["id"] == "openai-api")["submodels"][0]
    doc = client.get(f"/api/registry/roster/{aid}").json()
    doc.update(runtime="openai_compat", engine={**doc["engine"], "model_id": "openai-api", "model": alive, "submodel": alive, "submodels": [alive]})
    saved = client.post("/api/registry/roster", json=doc)
    assert saved.status_code == 200, saved.text
    assert client.get(f"/api/registry/roster/{aid}/status").json()["readiness"]["source"] == "key"


@needs("backend.people_sessions")
@pytest.mark.parametrize("aid,name", [("deep-o3", O3), ("deep-o4", O4), ("deep-own", O4)])
def test_a_shared_session_says_it_too(world, aid, name):
    says_it_ended(people_sessions.cannot_run(aid, "plan"), name)


@pytest.mark.parametrize("submodel,name", PICKS.items())
def test_a_message_to_a_node_of_a_finished_run_stops_before_the_adapter(world, monkeypatch, submodel, name):
    run = {"run_id": "0123456789ab", "status": "completed", "query": "q", "structure": old_team("t", {"id": "n", "model": ref(submodel)}),
           "node_executions": [{"node": "n", "status": "ok", "output_raw": "answer"}]}
    monkeypatch.setattr(storage, "get_run", lambda run_id: run)
    monkeypatch.setattr(node_chat, "HeadlessSession", lambda *a, **k: pytest.fail("the adapter was reached"))
    with pytest.raises(node_chat.NodeChatError) as said:
        asyncio.run(node_chat.chat("0123456789ab", "n", "hello", done=True, adapter_factory=build_adapter))
    assert said.value.status == 409
    says_it_ended(str(said.value), name)


def test_the_command_line_stops_the_same_way(world, capsys):
    from backend import cli

    (world.root / "structures" / "deep_team.json").write_text(json.dumps(old_team("deep_team", {"id": "a", "model": ref(O3)})), encoding="utf-8")
    assert cli.main(["run", "deep_team", "q", "--no-branch", "--json"]) == 2
    err = capsys.readouterr().err
    assert f"✗ Unavailable model: Node 'a' → {ROW}: model retired ({O3}, {DAY} — " in err and "Choose another model" in err


def test_a_pool_member_on_an_ended_model_is_refused_before_the_call(world, tmp_path):
    """실행 전 검사는 템플릿 자신의 모델만 본다 - 리더가 풀에서 고른 담당은 부르기 직전에 잰다."""
    from _m2_helpers import make_runner, node, team

    runner = make_runner(team([node("w")], [], "w"), tmp_path, factory=build_adapter)
    says_it_ended(runner._dispatch_refusal({"id": "w#0", "agent_ref": "deep-o3", "model": ref(O3)}, "deep-o3"), O3)
    says_it_ended(runner._dispatch_refusal({"id": "w#0", "model": ref(None)}, ROW), O4)
    assert runner._dispatch_refusal({"id": "w#0", "model": {"id": "gemini-deep-research"}}, "gemini-deep-research") is None


# ── 스웜 ─────────────────────────────────────────────────────────────────
ENDED = {"id": "ended", "available": False, "model_disabled": False, "availability_reason": "OPENAI_API_KEY is not set", "cli_model": O4, "submodels": [],
         "retire_after": {O3: DAY, O4: DAY}}
CREW = [ENDED, {"id": "up", "available": True, "submodels": ["m"], "retire_after": {"old": DAY}},
        {"id": "out", "available": False, "model_disabled": False, "availability_reason": "Not signed in"},
        {**ENDED, "id": "off", "model_disabled": True, "availability_reason": "Turned off"}]


def crew(lead: Any, *workers: Any, **spec: Any) -> dict[str, Any]:
    """코디네이터 `c` 와 일꾼 `w0` · `w1` … 의 평탄한 그래프 - 모델은 id 나 `(id, submodel)` 이다."""
    ref_of = lambda m: {"id": m} if isinstance(m, str) else {"id": m[0], "submodel": m[1]}      # noqa: E731
    names = [f"w{n}" for n in range(len(workers))]
    return {"graph": {"nodes": [{"id": "c", "model": ref_of(lead), "swarm": {"workers": names, **spec}},
                                *({"id": w, "model": ref_of(m), "is_template": True} for w, m in zip(names, workers))], "edges": []}}


@pytest.mark.parametrize("graph,node,name", [
    (crew("up", "up", "ended"), "w1", O4), (crew("up", "up", ("ended", O3)), "w1", O3), (crew(("ended", O4), "up"), "c", O4), (crew("up", "up", ("up", "old")), "w1", "old"),
    (crew("up", "up", "up", setups={"w1": {"again": {"": {"submodel": "old"}}}}), "w1", "old"),
], ids=["a worker", "a worker by name", "the orchestrator", "a live row", "a seat of the worker"])
def test_a_swarm_never_hands_an_ended_model_to_someone_else(graph, node, name):
    bad, notes = availability.run_preflight(graph, CREW)
    assert len(bad) == 1 and bad[0].startswith(f"Node '{node}' → ") and notes == [], (bad, notes)
    says_it_ended(bad[0], name)
    inside = {"graph": {"nodes": [{"id": "before", "model": {"id": "up"}}, *graph["graph"]["nodes"]], "edges": [{"from": "before", "to": "c"}]}}     # 팀 안의 스웜 노드
    assert availability.run_preflight(inside, CREW) == (bad, [])


def test_a_swarm_still_goes_on_without_whoever_is_signed_out_or_turned_off():
    assert availability.run_preflight(crew("out", "up", "out"), CREW) == ([], ["Node 'c' → out: Not signed in", "Node 'w1' → out: Not signed in"])
    assert availability.run_preflight(crew("up", "up", "off"), CREW) == ([], ["Node 'w1' → off: Turned off"])
    bad, notes = availability.run_preflight(crew("up", "up", "out", "ended"), CREW)
    assert len(bad) == 1 and "'w2'" in bad[0] and notes == ["Node 'w1' → out: Not signed in"]


@pytest.fixture
def alive(world, monkeypatch):
    """지금 돌 수 있는 에이전트 하나 - 스웜의 다른 일꾼이다."""
    doc = {**old_agent("alive", None), "engine": {"model_id": "openai-api"}}
    (world.root / "registry" / "roster" / "alive.json").write_text(json.dumps(doc), encoding="utf-8")
    listed = storage.list_models
    monkeypatch.setattr(storage, "list_models", lambda: [{**m, "available": True} if m["id"] == "openai-api" else m for m in listed()])
    return doc


@needs("backend.executor.swarm_engine")
@pytest.mark.parametrize("lead", ["alive", "deep-o3"])
async def test_a_saved_swarm_with_an_ended_model_stops_at_every_start(world, monkeypatch, alive, capsys, lead):
    team = swarm.ad_hoc([alive, roster.get_agent("deep-o3")], coordinator=lead)
    team["meta"] = {**team["meta"], "id": "deep_swarm", "name": "deep_swarm"}
    (world.root / "structures" / "deep_swarm.json").write_text(json.dumps(team), encoding="utf-8")
    says_it_ended(await post(world, "/api/runs", {"query": "q", "structure_id": "deep_swarm"}), O3)
    from backend import cli, run_prep

    flat = run_prep.prepare_structure(team).structure
    monkeypatch.setattr(storage, "get_run", lambda run_id: {"run_id": run_id, "status": "stopped", "query": "q", "structure": flat})
    says_it_ended(await post(world, "/api/runs/0123456789ab/resume", {}), O3)
    assert await asyncio.to_thread(cli.main, ["run", "deep_swarm", "q", "--no-branch", "--json"]) == 2
    err = capsys.readouterr().err
    assert "✗ Unavailable model: Node 'deep-o3' → " in err and DAY in err and "take its pieces" not in err


@needs("backend.swarm_launch")
def test_a_swarm_made_on_the_spot_leaves_an_ended_agent_out_unless_it_is_named(world, alive):
    """고르지 않았으면 끝난 모델의 에이전트는 끼지 않는다. 이름을 적었으면 끝난 날을 말하며 거절한다."""
    stale = {**alive, "id": "stale", "name": "Stale", "engine": {"model_id": "openai-api", "submodel": "old"}}
    (world.root / "registry" / "roster" / "stale.json").write_text(json.dumps(stale), encoding="utf-8")
    path = world.root / "registry" / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    next(m for m in rows if m["id"] == "openai-api").setdefault("retire_after", {})["old"] = DAY
    path.write_text(json.dumps(rows), encoding="utf-8")
    listed = {row["id"]: row for row in swarm_launch.survey()["workers"]}
    says_it_ended(listed["deep-o3"]["why"], O3)
    assert listed["stale"]["default"] is False and "old" in listed["stale"]["held"] and DAY in listed["stale"]["held"]
    with pytest.raises(swarm_launch.Refused) as said:
        swarm_launch.build(["deep-o3"])
    says_it_ended(str(said.value), O3)


@pytest.fixture
def stale(world, alive, monkeypatch):
    """로그인된 채 끝난 모델을 적은 에이전트 - 같은 행에 살아 있는 모델도 있다. `out` 에 든 에이전트는 로그아웃했다."""
    doc = {**alive, "id": "stale", "name": "Stale", "engine": {"model_id": "openai-api", "submodel": "old"}}
    atomic_io.write_json(world.root / "registry" / "roster" / "stale.json", doc)
    path = world.root / "registry" / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    row = next(m for m in rows if m["id"] == "openai-api")
    row["retire_after"] = {**row.get("retire_after", {}), "old": DAY}
    atomic_io.write_json(path, rows)
    out: set[str] = set()
    monkeypatch.setattr(availability, "cached_entry_status", lambda entry, agent: {
        "available": agent["id"] not in out, "reason": "Not signed in", "installed": True, "signed_in": "no" if agent["id"] in out else "yes"})
    return SimpleNamespace(out=out, live=roster.model_row("openai-api")["submodels"][0])


@needs("backend.swarm_launch")
@pytest.mark.parametrize("out", [(), ("stale",)], ids=["signed in", "signed out"])
@pytest.mark.parametrize("asked,name", [
    ({"agents": ["alive", "stale"]}, "old"), ({"agents": ["alive"], "coordinator": "stale"}, "old"), ({"agents": ["alive", "deep-own"]}, O4),
    ({"agents": ["alive"], "experts": [{"name": "Judge", "agent": "stale"}]}, "old"), ({"experts": [{"name": "Judge", "agent": "stale"}]}, "old"),
    ({"experts": [{"name": "Judge", "agent": "stale", "effort": "high"}]}, "old"), ({"experts": [{"name": "Judge", "agent": "deep-o3"}]}, O3),
    ({"agents": ["alive"], "experts": [{"name": "Judge", "agent": "deep-own"}]}, O4), ({"experts": [{"name": "Judge", "agent": "alive", "model": "old"}]}, "old"),
    ({"experts": [{"name": "Judge", "model": "old"}]}, "old"), ({"experts": [{"name": "Judge", "model": O3}]}, O3),
    ({"agents": ["alive"], "chosen": [{"agent": "alive", "model": "old"}]}, "old"),
], ids=str)
def test_a_swarm_made_on_the_spot_refuses_an_ended_model_wherever_it_is_named(stale, asked, name, out):
    """미리보기(`/api/swarm/suggest`)와 `swarm run --here` 가 읽는 답이다 - 다른 에이전트가 대신한다고 알리지 않는다."""
    stale.out.update(out)
    with pytest.raises(swarm_launch.Refused) as said:
        swarm_launch.build(**asked)
    says_it_ended(str(said.value), name)


@needs("backend.swarm_launch")
def test_a_swarm_runs_when_the_seat_was_given_a_live_model(stale):
    pick = {"agent": "stale", "model": stale.live}
    for asked in ({"agents": ["alive", "stale"], "chosen": [pick]}, {"agents": ["alive", "stale"], "chosen": [pick], "experts": [{"name": "Judge", "agent": "stale"}]}):
        struct, picked = swarm_launch.build(**asked)
        assert picked["warnings"] == [] and {n["model"]["submodel"] for n in struct["graph"]["nodes"] if n["agent_ref"] == "stale"} == {stale.live}
        assert [e["agent"] for e in picked["experts"]] == ["stale"] * len(asked.get("experts", ()))
    stale.out.add("stale")                                                      # 남은 까닭은 로그인이다 - 끝난 모델이라고 말하지 않는다
    [note] = swarm_launch.build(["alive", "stale"], chosen=[pick])[1]["warnings"]
    assert "retired" not in note and note.endswith("the others take its pieces")


@needs("backend.swarm_launch")
@pytest.mark.parametrize("part", [{}, {"only": "pieces"}, {"only": "lead"}], ids=["all", "pieces", "lead"])
@pytest.mark.parametrize("effort", ["high", "nonsense"])
@pytest.mark.parametrize("aid,name", [*DEEP.items(), ("stale", "old")])
def test_an_effort_alone_does_not_hide_that_the_model_ended(stale, aid, name, effort, part):
    with pytest.raises(swarm_launch.Refused) as said:
        swarm_launch.build(["alive", aid], chosen=[{"agent": aid, "effort": effort, **part}])
    says_it_ended(str(said.value), name)


@needs("backend.swarm_launch")
def test_an_effort_beside_a_live_model_is_measured_on_that_model(stale, monkeypatch):
    """끝난 모델은 받지 않고 정해 준 모델은 받는 강도다. 적은 차례와 상관없이 살아 있는 모델로 돈다."""
    from backend import single

    monkeypatch.setattr(single, "allowed_efforts", lambda entry, model=None: ["low"] if model == "old" else ["high"])
    model = {"agent": "stale", "model": stale.live}
    for part in ("pieces", "lead"):
        effort = {"agent": "stale", "effort": "high", "only": part}
        for chosen in ([model, effort], [effort, model]):
            struct = swarm_launch.build(["alive", "stale"], chosen=chosen)[0]
            assert '"old"' not in json.dumps(struct) and '"high"' in json.dumps(struct)
        with pytest.raises(swarm_launch.Refused, match="'low' is not an effort"):
            swarm_launch.build(["alive", "stale"], chosen=[model, {**effort, "effort": "low"}])
    picked = swarm_launch.build(["alive", "stale"], chosen=[model], experts=[{"name": "Judge", "agent": "stale", "effort": "high"}])[1]
    assert [(e["agent"], e["model"], e["effort"]) for e in picked["experts"]] == [("stale", stale.live, "high")]
    with pytest.raises(swarm_launch.Refused, match="'nonsense' is not an effort"):
        swarm_launch.build(["alive"], chosen=[{"agent": "alive", "effort": "nonsense"}])


@needs("backend.swarm_launch")
@pytest.mark.parametrize("off", [True, False], ids=["off", "absent"])
def test_a_specialist_named_only_by_an_ended_model_hears_the_date_without_its_agent(stale, off):
    for aid in DEEP:
        path = roster.agent_path(aid)
        atomic_io.write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "enabled": False}) if off else path.unlink()

    def refusal(model: str) -> str:
        with pytest.raises(swarm_launch.Refused) as said:
            swarm_launch.build(["alive"], experts=[{"name": "Judge", "model": model}])
        return str(said.value)

    for name in (O3, O4):
        says_it_ended(refusal(name), name)
    assert refusal("no-such-model") == "'Judge': none of these agents has a model called 'no-such-model'"
    assert swarm_launch.build(["alive"], experts=[{"name": "Judge", "model": stale.live}])[1]["experts"][0]["model"] == stale.live
    path = storage.registry_dir() / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    row = next(m for m in rows if m["id"] == ROW)
    atomic_io.write_json(path, [*rows, {**row, "id": "elsewhere", "name": "Elsewhere", "submodels": [O3], "model": O3, "default_submodel": O3, "retire_after": {}}])
    assert "none of these agents" in refusal(O3)                                # 다른 행에서는 살아 있는 이름이다
    row["available"] = False                                                     # 사람이 끈 행은 끝난 날로 말하지 않는다
    atomic_io.write_json(path, rows)
    assert "none of these agents" in refusal(O4)


@needs("backend.swarm_launch")
def test_a_signed_out_agent_of_a_specialist_is_still_replaced_and_nobody_is_forced_in(stale):
    atomic_io.write_json(roster.agent_path("gone-out"), {**roster.get_agent("alive"), "id": "gone-out", "name": "Out"})
    stale.out.add("gone-out")
    picked = swarm_launch.build(["alive"], experts=[{"name": "Judge", "agent": "gone-out"}])[1]
    assert picked["experts"][0]["agent"] == "alive" and picked["warnings"] == ["Out does not work in this swarm — Alive runs Judge"]
    assert not {"stale", *DEEP} & set(swarm_launch.build()[1]["agents"])          # 고르지 않은 스웜은 끝난 모델의 에이전트를 빼고 선다
    assert not {"ended", "behind"} & set(swarm_launch.public(swarm_launch.survey())["workers"][0])


# ── Chat 의 팀 ───────────────────────────────────────────────────────────
def chat_team(tid: str, *nodes: dict[str, Any], **policy: Any) -> str:
    doc = old_team(tid, *nodes)
    doc["policy"].update(policy)
    atomic_io.write_json(storage.structures_dir() / f"{tid}.json", doc)
    return chat_engine_leads.team_agent_id(tid)


@needs_seed_roster
@pytest.mark.parametrize("submodel,name", PICKS.items())
def test_a_saved_team_in_chat_stops_with_the_node_and_the_date(world, submodel, name):
    """리더가 살아 있어도 멈추고, 리더 노드에 덮어쓴 끝난 모델도 무시하지 않는다. 팀 실행과 같은 문장이다."""
    lead, gone = {"id": "lead", "agent_ref": "claude"}, {"model": ref(submodel)}
    swarming, dynamic = ({"orchestration": {"mode": mode}} for mode in ("swarm", "dynamic"))
    chat_team("inner", {"id": "deep", **gone})
    teams = {"deep": [chat_team("a-member", lead, {"id": "deep", **gone}), chat_team("a-worker", lead, {"id": "deep", **gone}, **swarming),
                      chat_team("a-pick", lead, {"id": "deep", **gone}, **dynamic), chat_team("no-agent", {"id": "deep", **gone}),
                      chat_team("in-a-terminal", lead, {"id": "deep", "agent_ref": "codex", **gone}),
                      chat_team("beside-a-ghost", lead, {"id": "ghost", "agent_ref": "nobody"}, {"id": "deep", **gone})],
             "lead": [chat_team("overwritten", {**lead, **gone})], "block.deep": [chat_team("outer", lead, {"id": "block", "kind": "org", "org_ref": "inner"})]}
    for node, aids in teams.items():
        for aid in aids:
            refusal = chat_engine.find(aid).refusal
            assert refusal["code"] == "model_unavailable" and f"Node '{node}' → {ROW}: " in refusal["message"], (aid, refusal)
            says_it_ended(refusal["message"], name)
            assert chat_engine.overlay({"agentId": aid, "threadId": "t-1", "runtimeMode": "full-access"})["refusal"] == refusal


def test_a_member_whose_own_model_ended_stops_the_team_in_chat(world):
    for aid, name in DEEP.items():
        says_it_ended(chat_engine.find(chat_team(f"with-{aid}", {"id": "lead", "agent_ref": "claude"}, {"id": "m", "agent_ref": aid})).refusal["message"], name)


@needs_seed_roster
def test_other_teams_in_chat_are_told_what_they_were_told_before(world, monkeypatch):
    """로그아웃한 멤버 · 없어진 멤버 · 깨진 안쪽 팀은 새로 막지 않고, 목록은 모델 표를 팀마다 다시 읽거나 설치와 로그인을 재지 않는다."""
    lead = {"id": "lead", "agent_ref": "claude"}
    monkeypatch.setattr(availability, "check_availability", lambda entry: pytest.fail("the list measured an agent"))
    atomic_io.write_json(storage.structures_dir() / "broken.json", {"meta": {"id": "broken", "name": "broken"}, "graph": {"nodes": [{"id": "x", "model": "what"}], "edges": 7}})
    fine = [chat_team("keyless", lead, {"id": "m", "model": {"id": "openai-api"}}), chat_team("ghost", lead, {"id": "m", "agent_ref": "nobody"}),
            chat_team("holds-broken", lead, {"id": "b", "kind": "org", "org_ref": "broken"}), chat_team("holds-none", lead, {"id": "b", "kind": "org", "org_ref": "none"}),
            chat_team("odd-model", lead, {"id": "m", "model": "what"})]
    from backend import default_model

    reads, read = [], default_model.raw_catalog
    monkeypatch.setattr(default_model, "raw_catalog", lambda: reads.append(1) or read())
    listed = {item.agent_id: item.refusal for item in chat_engine.engine_agents()}
    assert [listed[aid] for aid in fine] == [None] * len(fine) and len(reads) == 1


# ── 맡긴 Task ────────────────────────────────────────────────────────────
def delegated(rid: str, **who: Any) -> dict[str, Any]:
    return {"connection": "bot", "request_id": rid, "task": "Look it up", "permission": "plan", **who}


@pytest.fixture
def paid(world, monkeypatch):
    """비용 문이 깨어 있는 앱 - 고치기 전에는 끝난 모델의 Task 를 `cost_bound_unavailable` 로 거절했다."""
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")
    (world.root / "structures" / "deep_team.json").write_text(json.dumps(old_team("deep_team", {"id": "a", "model": ref(None)})), encoding="utf-8")
    connect("deep-o3", "deep-own", teams=("deep_team",))
    return world


@pytest.mark.human_api
@pytest.mark.spend_gate
@pytest.mark.start_approval
async def test_a_task_says_the_date_before_the_cost_and_only_to_who_may_use_the_agent(paid):
    says_it_ended(await post(paid, "/api/tasks", delegated("r-1", agent_id="deep-o3")), O3)
    says_it_ended(await post(paid, "/api/tasks", delegated("r-2", agent_id="deep-own")), O4)
    says_it_ended(await post(paid, "/api/tasks", delegated("r-3", team_id="deep_team")), O4)
    assert tasks.list_tasks() == []                                             # 승인할 카드도 남지 않는다
    async with AsyncClient(transport=ASGITransport(app=paid.app), base_url="http://test") as client:
        answer = await client.post("/api/tasks", json=delegated("r-4", agent_id="deep-o4"))
    assert answer.status_code == 403 and DAY not in answer.text and O4 not in answer.text


def test_the_model_a_task_runs_on_counts_not_only_the_one_of_its_agent(world):
    task = {"assignee": {"agent_id": "gemini"}, "permission": "plan", "execution": {"model": ROW, "submodel": O3}}
    (world.root / "registry" / "roster" / "gemini.json").write_text(json.dumps({**old_agent("gemini", None), "engine": {"model_id": "gemini-deep-research"}}), encoding="utf-8")
    with pytest.raises(tasks.Invalid) as said:
        tasks.check_target(task)
    says_it_ended(str(said.value), O3)
    tasks.check_target({**task, "execution": None})


class Before(date):
    """끝나기 전의 오늘."""

    @classmethod
    def today(cls):
        return cls(2026, 7, 20)


@pytest.fixture
async def waiting(world, monkeypatch):
    """모델이 살아 있을 때 맡겨 사람의 승인을 기다리는 Task - 그 뒤에 모델이 끝났다."""
    connect("deep-o3")
    with monkeypatch.context() as then:
        then.setattr(availability, "date", Before)
        async with AsyncClient(transport=ASGITransport(app=world.app), base_url="http://test") as client:
            made = await client.post("/api/tasks", json=delegated("r-1", agent_id="deep-o3"))
    assert made.status_code in (200, 201) and made.json()["status"] == "requested", made.text
    return made.json()["id"]


@pytest.mark.human_api
@pytest.mark.start_approval
async def test_a_task_that_waited_past_the_day_is_refused_when_a_person_approves_it(world, waiting):
    says_it_ended(await post(world, f"/api/tasks/{waiting}/approve", {}), O3)
    assert tasks.read_task(waiting)["runs"] == []


@pytest.mark.human_api
@pytest.mark.start_approval
async def test_a_cost_approval_says_the_date_before_it_reserves_any_money(world, waiting, monkeypatch):
    approval = {"approval_id": "a-1", "scope": "task", "state": "pending", "task_id": waiting}
    tasks._patch(waiting, lambda cur: cur.update(cost={"approval_id": "a-1", "state": "needs_cost_approval"}))
    monkeypatch.setattr(spend_gate, "read_approval", lambda ident: approval)
    monkeypatch.setattr(spend_gate, "is_expired", lambda doc: False)
    monkeypatch.setattr(spend_gate, "uncapped", lambda items: pytest.fail("the cost was asked first"))
    with pytest.raises(tasks.Invalid) as said:
        await world.app.state.manager.task_service.approve_cost("a-1", {}, proof={"by": "session", "session": "s"})
    says_it_ended(str(said.value), O3)


@needs("backend.task_delegation")
@pytest.mark.human_api
@pytest.mark.start_approval
async def test_a_task_that_waited_for_room_past_the_day_closes_with_the_date(world, waiting, monkeypatch):
    async def room(until, stopped):
        return None

    monkeypatch.setattr(system_load, "wait_for_room", room)
    tasks._patch(waiting, lambda cur: cur.update({"pa_confirmation": {"mode": "confirmed", "confirmed_at": tasks._now()}, tasks.ROOM: {"until": tasks._stamp_after(60)},
                                                  "approval": {**cur["approval"], "state": "approved", "by": "confirmed"}}))
    await world.app.state.manager.task_service._start_when_room(waiting, 0)
    closed = tasks.read_task(waiting)
    assert closed["status"] == "withdrawn" and closed["approval"]["reason"] == tasks.REASON_NOT_STARTED and world.reached == []
    says_it_ended(closed["approval"]["detail"], O3)
    client = TestClient(world.app)
    bridge = task_delegation.TaskDelegation(connection="bot", transport=httpx.MockTransport(lambda request: httpx.Response(200, json=client.request(
        request.method, request.url.path, params=request.url.params, headers={"authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}).json())))
    says_it_ended(bridge.get_task(task_id=waiting)["detail"], O3)


@pytest.mark.parametrize("aid,name", DEEP.items())
def test_a_routine_in_chat_says_it_too(world, aid, name):
    plan, reason, detail = chat_runs.prepare({"id": "r", "owner": {"agent_id": aid}, "chat": {"permission": "plan", "worktree": False}}, None)
    assert plan is None and reason == "agent_unavailable"
    says_it_ended(detail, name)


# ── 4. 불변식과 판 상승 ──────────────────────────────────────────────────
def _row() -> dict[str, Any]:
    return next(m for m in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8")) if m["id"] == ROW)


def test_the_default_model_rule_gives_way_only_to_a_row_whose_models_all_ended():
    ended = model_catalog.project_row(_row())
    missing = f"default model '{O4}' is not in submodels"
    assert storage.validate_model_entry(ended, projected=True, today=TODAY) == []
    assert missing in storage.validate_model_entry(ended, projected=True, today=date.fromisoformat(DAY))      # 아직 끝나지 않았다
    form = {k: v for k, v in ended.items() if k not in model_catalog.COMPUTED_KEYS}
    assert missing in storage.validate_model_entry(form, today=TODAY)                                         # 사람이 적는 폼에는 예외가 없다
    typo = {**ended, "api": {**ended["api"], "model": "o4-mini-deep-reserch"}}
    assert "default model 'o4-mini-deep-reserch' is not in submodels" in storage.validate_model_entry(typo, projected=True, today=TODAY)
    empty = {**ended, "retire_after": {}}
    assert missing in storage.validate_model_entry(empty, projected=True, today=TODAY)                        # 까닭 없이 빈 목록
    alive = {**ended, "submodels": ["o9-deep-research"]}
    assert missing in storage.validate_model_entry(alive, projected=True, today=TODAY)                        # 살아 있는 모델이 있는 행
    pinned = {**ended, "submodels": [O4, O3]}
    assert any("is still in submodels" in e for e in storage.validate_model_entry(pinned, projected=True, today=TODAY))


@pytest.mark.parametrize("pinned", [None, [O4, O3], [O3, O4, "o3-deep-research-2025-06-26"]], ids=["as shipped", "pinned", "pinned with a snapshot"])
def test_a_root_from_an_older_version_ends_up_the_same(tmp_path, pinned):
    from backend import bootstrap
    from tests.engine.test_bootstrap import _models, _write, make_seed

    root, shipped = tmp_path / "root", {**_row(), "submodels": [O4, O3]}
    bootstrap.ensure_root(root, make_seed(tmp_path, "0.4.10", models=[shipped]), "0.4.10")
    kept = {k: v for k, v in _row().items()} if pinned is None else {**_row(), "submodels": pinned}
    _write(root / "registry" / "models.json", json.dumps([kept]))
    bootstrap.ensure_root(root, make_seed(tmp_path, "0.4.11", models=[_row()]), "0.4.11")
    row = model_catalog.project_row(_models(root)[ROW])
    assert row["submodels"] == [] and row["retire_after"] == {O3: DAY, O4: DAY}
    assert availability.row_ended(row, today=TODAY) and storage.validate_model_entry(row, projected=True, today=TODAY) == []
    assert agent_profiles.candidate_submodels(row, old_agent("x", O3)) == []
    for submodel, name in PICKS.items():
        says_it_ended(availability.ended_reason(row, submodel, today=TODAY), name)
