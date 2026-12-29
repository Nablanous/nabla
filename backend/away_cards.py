"""본인의 다른 컴퓨터가 이 컴퓨터의 대화에 선 카드를 누르는 길(D886) - 팀과 워크플로 · 그 요약, 코드로 만든 도구, 평가, 능력, 루틴, 공급자. 에이전트 카드는 `away_agents`, 도는 것(스웜 · 시험)은
`away_runs` 이고 문의 규칙은 `away_door` 다.

- **카드가 하는 것만 한다.** 저장은 이 컴퓨터 앞에서 누른 것과 같은 함수가 같은 검증과 같은 거절(409)로 한다. 무엇도 지우지 않고, 이미 있는 팀과 평가를 고치지 않는다. 도구는 카드가 읽은 판
  (`baseVersion`)을 적었을 때만 고친다(시험 카드의 평가도 그렇다 - `away_runs`).
- **같은 부탁이 다시 와도 둘이 생기지 않는다.** 보는 컴퓨터는 저장한 답을 놓칠 수 있고, 다시 누르면 같은 것이 또 온다. 이미 카드의 것 그대로 있으면 그것으로 답하고, 같은 이름의 다른 것이면
  이름이 겹쳤다고 거절한다. 닫힌 창이 다시 열렸을 때 저장하지 않고 묻기만 하는 길은 팀에만 있다(`teams/check`).
- **루틴은 사람이 카드에서 읽은 그것일 때만 켜고 돌린다**(`seen`, D823). 꺼 주는 길과 고치는 길은 없고, 목록을 주는 길도 없다 - 카드가 부른 id 하나다. 누가 지은 루틴인지는 가리지 않는다. 대화의
  에이전트가 사람이 지은 루틴을 고쳐도 같은 카드가 선다.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from backend import (audit, capability_suggestions, chat_engine, chat_engines, eval_store, evals_api, ingress, projects, read_scope, registry_api, repository_edit, roster, roster_api,
                     script_tools, skill_origin, skill_store, skills_api, storage, structures_api, studio_tools)
from backend.automations import authoring, store
from backend.away_door import asked_here, expect, holds, in_line, let_in, models, only, sayable
from backend.hermes_import import api as routines_api
from backend.run_manager import RunRefused

_log = logging.getLogger("nabla.away_cards")
router = APIRouter()

_TEAM = {
    "meta": {"id": str, "name": str, "description": str, "version": int, "status": frozenset({"draft"}), "task_tags": [str]},
    "graph": {
        "nodes": [{"id": str, "kind": frozenset({"agent"}), "agent_ref": str, "role": {"title": str}, "role_prompt": str,
                   "output_contract?": frozenset({"structured_json"}), "output_schema?": {"verdict": str, "failed_items": str, "feedback": str, "answer": str},
                   "display_field?": str, "memory?": frozenset({"stateless"}), "transport?": frozenset({"headless"})}],
        "edges": [{"from": str, "to": str, "transfer": {"mode": frozenset({"relay"}), "payload": str, "cap?": int}, "condition?": str, "approval?": bool, "handoff?": {"goal": str},
                   "max_iterations?": int}],
        "parallel_groups": [{"id": str, "nodes": [str]}], "final_output": str, "final_outputs?": [str]},
    "policy": {"max_parallel": int, "retry_per_node": int, "on_node_failure?": str, "orchestration?": {"mode": frozenset({"dynamic"}), "conductor": str}},
    "base_version": str,
}
_TOOL = {"id": str, "name": str, "description": str, "icon?": str, "operation": frozenset({script_tools.OPERATION}), "expression": str, "tests": [dict], "target_agent_id?": str,
         "baseVersion?": str}
_EVAL = {"schema_version": int, "id": str, "display_name": str, "description": str, "kind": frozenset({"rubric"}), "applies_to": frozenset({"node_output"}), "version": int,
         "criteria": [{"id": str, "description": str}]}


@router.get("/chat-cards/models")
async def card_models(request: Request):
    """카드가 모델의 이름과 강도를 읽는 이 컴퓨터의 모델 행들."""
    asked_here(request)
    return {"models": await asyncio.to_thread(models)}


# ── 팀과 워크플로 ─────────────────────────────────────────────────────────────────────
@router.post("/chat-cards/teams", status_code=201)
async def create_team(request: Request, after: BackgroundTasks, body: dict[str, Any] = Body(...)):
    """팀이나 워크플로 하나. `opens` 는 카드가 다른 에이전트의 일도 맡게 된다고 알린 팀원이고, 팀이 서지 못하면 그것도 열지 않은 것으로 되돌린다."""
    device = asked_here(request)
    expect(body, {"team": _TEAM, "opens": [str]})
    ident = body["team"]["meta"]["id"]
    if await in_line(_save_team, body["team"], body["opens"], device, after):
        audit.record("team_created", "Team created from another computer", detail={"team": ident, **({"delegation_on": body["opens"]} if body["opens"] else {})})
    return {"id": ident}


def _save_team(team: dict[str, Any], opens: list[str], device: ingress.Device, after: BackgroundTasks) -> bool:
    let_in(device)
    if set(opens) - {node.get("agent_ref") for node in team["graph"]["nodes"]}:
        raise HTTPException(400, "Only this team's own members can start working for other agents")
    saved = storage.get_structure(team["meta"]["id"])
    if saved is not None and not holds(saved, team):
        raise repository_edit.DocumentConflict("A team with this name already exists")
    opened: list[str] = []
    try:
        for ident in opens:
            if not chat_engine.owner_view(ident).get("delegatable"):
                opened.append(ident)
                chat_engine.set_switches(ident, {"delegatable": True})
        let_in(device)
        if saved is None:
            structures_api.save_structure({**team, "base_version": repository_edit.NEW_DOCUMENT_VERSION}, after)
        return saved is None or bool(opened)
    except BaseException as exc:
        for ident in opened:
            try:
                chat_engine.set_switches(ident, {"delegatable": False})
            except Exception as left:                              # 무엇이든 나머지는 이어서 되돌린다
                _log.warning("Allow delegation stayed on for %s after its team was not saved (%s)", ident, type(left).__name__)
        if isinstance(exc, chat_engine.EngineError):
            raise HTTPException(exc.status, exc.message) from None
        raise


@router.post("/chat-cards/teams/check")
async def check_team(request: Request, body: dict[str, Any] = Body(...)):
    """이미 있는 그 팀이 카드의 것인가(`same`) - 답을 놓쳤거나 이름이 겹쳤을 때 화면이 묻는다. 저장하지 않는다."""
    asked_here(request)
    expect(body, {"team": _TEAM})
    saved = await in_line(storage.get_structure, body["team"]["meta"]["id"])
    if saved is None:
        raise HTTPException(404, "Team not found")
    return {"same": holds(saved, body["team"])}


@router.get("/chat-cards/teams")
async def shown_teams(request: Request):
    """요약 카드가 그리는 팀과 워크플로 `{teams: {id: 문서}}` - 누가 어떤 차례로 일하고 어디서 되돌리고 묻는가뿐이다. 지시문도, 조건과 물음의 글도 없다. 지운 것은 빠진다."""
    asked_here(request)
    return {"teams": await asyncio.to_thread(_shown_teams, request.query_params.getlist("id")[:2])}


def _shown_teams(ids: list[str]) -> dict[str, Any]:
    found = {}
    for ident in ids:
        try:
            doc = structures_api.get_structure(ident)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            continue
        graph = doc["graph"]
        found[ident] = {
            "meta": only(doc["meta"], ("id", "name")), "policy": {"orchestration": only((doc.get("policy") or {}).get("orchestration"), ("mode", "conductor"))},
            "graph": {"nodes": [{**_words(node, ("id", "kind", "agent_ref")), "role": _words(node.get("role"), ("title",))} for node in graph["nodes"]],
                      "edges": [{**only(edge, ("from", "to", "max_iterations")), **{key: bool(edge[key]) for key in ("condition", "approval") if edge.get(key) is not None}}
                                for edge in graph.get("edges") or []]}}
    return sayable(found)


def _words(row: Any, keys: tuple[str, ...]) -> dict[str, str]:
    return {key: one for key, one in only(row, keys).items() if isinstance(one, str)}


# ── 코드로 만든 도구 ──────────────────────────────────────────────────────────────────
@router.post("/chat-cards/tools", status_code=201)
async def save_tool(request: Request, body: dict[str, Any] = Body(...)):
    """도구 하나의 시험을 이 컴퓨터에서 돌리고 통과하면 저장한다(D805). `baseVersion` 이 있으면 저장된 그 도구의 새 코드다."""
    device = asked_here(request)
    expect(body, _TOOL)
    ident = body["id"]
    try:
        fields = (studio_tools.ToolUpdate.model_validate({key: value for key, value in body.items() if key != "id"}) if "baseVersion" in body
                  else studio_tools.ToolCreate.model_validate(body))
    except ValidationError as exc:
        first = exc.errors()[0]
        raise HTTPException(400, f"{'.'.join(map(str, first['loc'])) or 'tool'}: {first['msg']}") from None
    with skills_api._hub_errors():
        if not await asyncio.to_thread(_has_tool, ident, body):
            let_in(device)
            try:
                await asyncio.to_thread(studio_tools.prove, ident, fields)                     # 몇 초가 걸리므로 저장의 줄 밖에서. 통과한 답은 저장할 때 그대로 쓴다
                await in_line(_save_tool, ident, fields, device)
            except (skill_store.SkillExists, repository_edit.DocumentConflict):
                if not await in_line(_has_tool, ident, body):                                  # 함께 온 같은 부탁이 먼저 저장했으면 그것이 답이다
                    raise
            else:
                audit.record("tool_saved", "Tool saved from another computer", detail={"tool": ident})
    return {"id": ident}


def _has_tool(ident: str, planned: dict[str, Any]) -> bool:
    """그 도구가 이미 카드의 것 그대로인가 - 저장한 답을 놓치고 다시 누른 것이다."""
    try:
        saved = studio_tools.read(ident)
    except KeyError:
        return False
    target = planned.get("target_agent_id")
    return holds(saved, {key: value for key, value in planned.items() if key not in ("target_agent_id", "baseVersion")}) and (target is None or target in saved["attachedAgentIds"])


def _save_tool(ident: str, fields: studio_tools.ToolInput, device: ingress.Device) -> None:
    let_in(device)
    studio_tools.save(ident, fields, author=skill_origin.BUILDER)


# ── 평가 ──────────────────────────────────────────────────────────────────────────────
@router.post("/chat-cards/evals", status_code=201)
async def create_eval(request: Request, body: dict[str, Any] = Body(...)):
    device = asked_here(request)
    expect(body, {"definition": _EVAL})
    ident = body["definition"]["id"]
    try:
        if await in_line(_save_eval, body["definition"], device):
            audit.record("eval_created", "Eval created from another computer", detail={"eval": ident})
    except (eval_store.EvalError, TimeoutError) as exc:
        raise evals_api._http(exc) from None
    return {"id": ident}


def _save_eval(definition: dict[str, Any], device: ingress.Device) -> bool:
    let_in(device)
    saved = eval_store.detail(definition["id"])
    if saved is not None and holds(saved, definition):
        return False
    eval_store.save(definition, create=True)
    return True


@router.post("/chat-cards/evals/attach")
async def attach_eval(request: Request, body: dict[str, Any] = Body(...)):
    """평가 하나를 카드가 말한 에이전트나 팀의 답에 붙인다. 이미 붙어 있으면 그대로다."""
    device = asked_here(request)
    expect(body, {"eval": str, "target": frozenset({"agent", "team"}), "targetId": str})
    try:
        await in_line(_attach_eval, body["eval"], body["target"], body["targetId"], device)
    except TimeoutError:
        raise HTTPException(409, "This is being edited on that computer. Try again") from None
    audit.record("eval_attached", "Eval attached from another computer", detail={"eval": body["eval"], body["target"]: body["targetId"]})
    return {"id": body["eval"]}


def _attach_eval(ident: str, target: str, target_id: str, device: ingress.Device) -> None:
    let_in(device)
    change = {"field": "evals", "value": ident}
    with repository_edit.transaction():
        if target == "agent":
            agent = roster.get_agent(target_id)
            registry_api.attach_agent_repository_item(target_id, {**change, "base_version": repository_edit.version_of(agent)})
        else:
            team = structures_api.get_structure(target_id)
            structures_api.attach_repository_item(target_id, {**change, "node_id": team["graph"].get("final_output"), "base_version": team["base_version"]})


# ── 능력 ──────────────────────────────────────────────────────────────────────────────
@router.post("/chat-cards/capability")
async def decide_capability(request: Request, body: dict[str, Any] = Body(...)):
    """사람이 고른 능력 하나 - 이 컴퓨터의 카드와 같은 함수가 같은 장부에 적으므로, 어느 컴퓨터에서 다시 눌러도 한 번만 한다."""
    device = asked_here(request)
    if body.get("type") == "agent_changes":
        raise HTTPException(403, "Change agents on that computer")
    try:
        result = await in_line(_decide, body, device)
    except chat_engine.EngineError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
    if result["status"] == "applied":
        chat_engines.tell_engine()
        audit.record("capability_applied", "Suggestion applied from another computer", agent=result["agentId"])
    return result


def _decide(body: dict[str, Any], device: ingress.Device) -> dict[str, Any]:
    with repository_edit.transaction():                            # 다른 저장을 기다린 뒤에 승인을 본다
        let_in(device)
        return capability_suggestions.decide(body)


# ── 루틴 ──────────────────────────────────────────────────────────────────────────────
_WHEN = ("kind", "cron", "once_at", "every_minutes", "timezone")              # webhook 의 주소(`hook`)는 비밀이다


@router.get("/chat-cards/routines/{ident}")
async def shown_routine(ident: str, request: Request):
    """대화의 에이전트가 저장한 루틴 하나와 카드가 부르는 이름들. 이 컴퓨터에 없으면 404 다."""
    asked_here(request)
    return await asyncio.to_thread(_shown_routine, ident)


def _managed(ident: str) -> dict[str, Any]:
    row = store.definition(ident) if store.ID.fullmatch(ident) else None
    if row is None or not authoring.is_managed_routine(row):
        raise HTTPException(404, "Routine not found")
    return row


def _shown_routine(ident: str) -> dict[str, Any]:
    with read_scope.scope():
        row = routines_api.agent_view(_managed(ident))
        owner, status, chat = row.get("owner") or {}, row.get("status") or {}, row.get("chat")
        agent = roster.get_agent(owner["agent_id"]) if owner.get("agent_id") else None
        agent = agent and roster.with_harness(agent)
        team = storage.get_structure(owner["team_id"]) if owner.get("team_id") else None
        project = next((one for one in projects.list_projects(include_hidden=True) if one.get("project_id") == row["project_id"]), None) if row.get("project_id") else None
        engine = only((agent or {}).get("engine"), ("model_id",))
        return {
            "routine": {
                **only(row, ("id", "name", "kind", "runner", "description", "enabled", "network", "mode", "project_id", "consent")), "owner": only(owner, ("agent_id", "team_id")),
                "task": only(row.get("task"), ("template",)), "trigger": only(row.get("trigger"), _WHEN), "notify": only(row.get("notify"), ("when",)),
                **({"chat": only(chat, ("model", "effort", "permission", "conversation", "worktree"))} if isinstance(chat, dict) else {}),
                "status": {**only(status, ("active", "next_run", "last_thread", "unavailable")), "active_chat": only(status.get("active_chat"), ("thread_id",)) or None}},
            "agent": {**only(agent, ("id", "name", "harness_id")), "engine": engine} if agent else None,
            "team": {"meta": only(team["meta"], ("id", "name"))} if team else None,
            "project": only(project, ("project_id", "name")) or None,
            "models": [one for one in models() if one.get("id") == engine.get("model_id")],
        }


@router.post("/chat-cards/routines/{ident}/on")
async def turn_routine_on(ident: str, request: Request, body: dict[str, Any] = Body(...)):
    """사람이 카드에서 읽은 그 루틴을 켠다 - 그사이 하는 일이 바뀌었으면, 이미 켜져 있어도 거절한다."""
    device = asked_here(request)
    expect(body, {"seen": str})
    try:
        if await in_line(_turn_on, ident, body["seen"], device):
            audit.record("routine_turned_on", "Routine turned on from another computer", detail={"routine": ident})
    except (ValueError, OSError) as exc:
        raise routines_api.problem(exc) from None
    return {"id": ident}


def _turn_on(ident: str, seen: str, device: ingress.Device) -> bool:
    row = _managed(ident)
    authoring.still_seen(row, seen)
    let_in(device)
    authoring.turn(ident, True, seen=seen)
    return row.get("enabled") is not True


@router.post("/chat-cards/routines/{ident}/run")
async def run_routine(ident: str, request: Request, body: dict[str, Any] = Body(...)):
    """사람이 카드에서 읽은 그 루틴을 지금 한 번 돌린다. 준비하는 사이에 승인이 거두어졌으면 시작하지 않는다."""
    device = asked_here(request)
    expect(body, {"seen": str})
    await asyncio.to_thread(_managed, ident)
    let_in(device)
    try:
        started = await request.app.state.routine_scheduler.fire(ident, seen=body["seen"], recheck=lambda: let_in(device))
    except RunRefused as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except chat_engine.EngineError as exc:
        raise HTTPException(409, exc.message) from None
    except (ValueError, OSError, RuntimeError) as exc:
        raise routines_api.problem(exc) from None
    audit.record("routine_run", "Routine run from another computer", detail={"routine": ident})
    return only(started, ("status", "reason"))


# ── 공급자 ────────────────────────────────────────────────────────────────────────────
@router.get("/chat-cards/providers")
async def shown_providers(request: Request):
    """대화의 에이전트가 이어 달라고 한 공급자가 이 컴퓨터에서 도는가. 무엇이 남았는지 고르는 규칙은 화면의 것(`connectCard` · `chatEngines`) 하나이고 여기서는 그 재료를 추려 준다.
    명령도 키의 이름도 없다 - 설치와 키는 이 컴퓨터 앞에서 하고, 로그인은 제 창(D883)이 한다."""
    asked_here(request)
    found = await asyncio.to_thread(_shown_providers)
    ids = [row["agentId"] for row in found["connectable"] if row.get("agentId") and not row.get("connected")]
    states = await asyncio.gather(*(roster_api.roster_agent_status(ident) for ident in ids), return_exceptions=True)
    return sayable({**found, "statuses": {ident: only(state, ("installed", "logged_in")) for ident, state in zip(ids, states)}})


def _shown_providers() -> dict[str, Any]:
    with read_scope.scope():
        listed, engines = chat_engine.owner_listing(), chat_engines.owner_listing()
        return {
            "connectable": [only(row, ("id", "name", "also", "agentId", "worksIn", "connected")) for row in listed["connectable"]],
            "installed": [{"agentId": row["agentId"], "refusal": only(row.get("refusal"), ("code", "message")) or None} for row in listed["installed"]],
            "engines": {
                "agents": {ident: {**only(row, ("instanceId",)), "refusal": only(row.get("refusal"), ("code", "message")) or None} for ident, row in engines["agents"].items()},
                "engines": [{**only(row, ("instanceId", "name", "useInChat", "enabled")), "refusal": only(row.get("refusal"), ("code", "message")) or None,
                             "instance": only(row.get("instance"), ("enabled", "installed", "status", "message", "pendingEnabled")) or None} for row in engines["engines"]],
            },
        }
