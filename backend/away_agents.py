"""본인의 다른 컴퓨터가 이 컴퓨터에 에이전트를 만드는 길(D886) - 이 컴퓨터의 대화를 거기서 보다가 에이전트 카드를 눌렀을 때다. 문의 규칙은 `away_door` 다.

- **카드에 필요한 것만 말한다.** 바탕이 될 에이전트와 모델의 이름, 로그인됐는지, 키가 있는지, 이미 쓰인 얼굴이다. 이미 있는 에이전트의 글(이름 · 지시문 · 스킬 · 도구)은 카드가 실어 보낸
  글과 같은지만 답한다.
- **저장은 이 컴퓨터 앞에서 누른 것과 같다.** 같은 함수가 같은 검증과 같은 거절(409)로 만든다. 만들기만 한다 - 이미 있는 에이전트를 고치거나 지우는 길은 없고, id 를 늘 받으므로 같은
  부탁이 다시 와도 둘이 생기지 않는다. 저장하는 사이에 승인이 거두어지면 쓴 것을 걷는다.
- **주소와 키 이름은 이 컴퓨터가 적는다.** API 키로 도는 에이전트는 이 컴퓨터의 모델 행을 고를 뿐이다. 부탁한 쪽이 주소를 적을 수 있으면 이 컴퓨터의 키가 그 주소로 나간다.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import (agent_pictures, agent_prompts, api_errors, api_keys, audit, builder_library, builder_templates, chat_engine, chat_engines, connect_own, default_model, functions,
                     graph_util, ingress, read_scope, repository_edit, roster, roster_api, runs_api, skill_hub, skill_store, storage, studio_tools, text_clean)
from backend.away_door import asked_here, holds, in_line, key_name, let_in, models, only, sayable

_ROW = ("agentId", "instanceId", "enabled", "refusal", "baseAgentId", "baseDriver", "model", "permissionCeiling", "runtimeModeCeiling", "delegatable")
_TOOL = ("id", "name", "description", "icon", "operation", "expression", "serverId", "toolName", "model", "tests")

_PLAN = {"id": str, "agent": dict, "skills": dict, "tools": dict}
_log = logging.getLogger("nabla.away_agents")
router = APIRouter()


# ── 다른 컴퓨터의 Agent Hub (D888) ───────────────────────────────────────────────────
@router.get("/agent-hub")
async def agent_hub(request: Request):
    """본인에게만 카드와 Chat 가능 여부를 보인다. 읽는 사이에 승인을 거두면 답도 내주지 않는다."""
    device = asked_here(request)
    let_in(device)
    result, docs = await asyncio.to_thread(_hub_cards)
    agents = result["agents"]
    shown = [docs.get(agent["id"]) for agent in agents]
    # HTTP 외에는 _screen_reads 한 줄에 선다. 뒤쪽도 읽을 수 있도록 묶음 크기에 따라 한 기한을 정한다.
    queued = sum(1 for doc in shown if doc and doc.get("enabled") is not False and doc.get("runtime") not in roster.HTTP_RUNTIMES)
    deadline = asyncio.get_running_loop().time() + min(5.0, 1.0 + 0.1 * queued)
    statuses = [_hub_status(doc, deadline) for doc in shown]
    (busy, waiting), *states = await asyncio.gather(_hub_activity(request.app.state.manager), *statuses)
    for agent, status in zip(agents, states):
        aid = agent["id"]
        agent["status"] = status
        agent["busy"] = aid in busy
        agent["waiting"] = aid in waiting
    let_in(device)
    return result


# 첫 로그인 확인은 기다리지 않는다. 로컬 모델 서버 조회나 하트비트 읽기까지 늦으면 이번 카드에서는 그 사실만 뺀다.
_HUB_IO_TIMEOUT = 0.5


async def _hub_activity(manager: Any) -> tuple[set[str], set[str]]:
    """liveData.foldMembers 와 같은 출처다. 물음과 노드 이름은 이 컴퓨터에 남긴다."""
    busy, waiting = set(), set()
    try:
        async with asyncio.timeout(_HUB_IO_TIMEOUT):
            runs = await runs_api.active_runs(manager, recover_orphans=False)
        for run in runs:
            busy.update(run.get("busy_agents") or [])
            busy.update(node.get("agent_id") for node in run.get("active_nodes") or [] if node.get("agent_id"))
            for node in (run.get("nodes") or {}).values():
                if aid := node.get("agent_id"):
                    if node.get("state") == "waiting":
                        waiting.add(aid)
                    elif node.get("state") == "running":
                        busy.add(aid)
    except Exception:  # noqa: BLE001 - 실행을 못 읽어도 카드와 로그인 상태는 보인다
        return set(), set()
    return busy, waiting


async def _hub_status(doc: dict[str, Any] | None, lane_deadline: float) -> dict[str, Any]:
    """카드 판정에 쓰는 값만 새로 짓는다. 중복 계정의 id, 키 이름, 사유 문장은 싣지 않는다."""
    if not doc or doc.get("enabled") is False:
        return {}
    try:
        if doc.get("runtime") in roster.HTTP_RUNTIMES:
            async with asyncio.timeout(_HUB_IO_TIMEOUT):
                status = await roster_api.screen_status_async(doc, check_local_model=False)
        else:
            async with asyncio.timeout_at(lane_deadline):
                status = await roster_api.screen_status_async(doc)
        if status.get("checking") or status.get("error"):
            return {}
        out = {key: status[key] for key in ("installed", "logged_in", "uniqueness_verified") if isinstance(status.get(key), bool)}
        if status.get("duplicate_of"):
            out["duplicate_of"] = True
        if status.get("key") == "missing":
            out["key"] = "missing"
        source = ((status.get("snapshot") or {}).get("auth") or {}).get("source")
        if source in ("endpoint_key", "harness_key"):
            out["snapshot"] = {"auth": {"source": source}}
        ready = status.get("readiness") or {}
        if ready.get("state") in ("ready", "offline", "failing"):
            out["readiness"] = {"state": ready["state"]}
            if ready.get("reason_code") in ("model_disabled", "model_ended", "model_unavailable"):
                out["readiness"]["reason_code"] = ready["reason_code"]
        return out
    except Exception:  # noqa: BLE001 - 한 편의 상태를 읽지 못하면 모델만 보인다
        return {}


#: 사람이 적은 글에서 걷는 조각 - 주소, 메일, 파일의 자리(괄호나 다른 글에 붙은 것까지), 키 이름
_HIDDEN = re.compile(r"""\S+://\S*|[^\s@]+@[^\s@]+\.[^\s@]+|[(\[{]*(?:\b[A-Za-z]:[\\/]|\\\\)[^"'<>|\n]*|\S*(?<![\w.~/])(?:~/|/[^\s/]+/)\S*"""
                     r"|\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")


def _hub_text(value: Any) -> str:
    """사람이 적은 이름과 설명. 걸린 조각만 걷는다 - 통째로 버리면 어느 카드인지 알 수 없다. 키가 든 글과 중첩 문서는 내지 않는다."""
    if not isinstance(value, str):
        return ""
    text, _ = text_clean.strip_unseen(html.unescape(value[:1000]))
    if any(row["kind"] == "secret" for row in skill_store.warnings_in(text)):
        return ""
    text = " ".join(_HIDDEN.sub(" ", text).split())
    return "" if skill_store.warnings_in(text) else text


def _hub_agent(doc: dict[str, Any], item: chat_engine.EngineAgent | None) -> dict[str, Any]:
    row = (item.own or item).summary if item else {}
    assistant = item is not None and item.assistant is not None
    agent = row if assistant else doc
    harness = {} if assistant else roster.harness_of(doc)
    entry = {} if assistant else roster.model_entry(doc) or {}
    defaults = default_model.resolve(entry, doc, harness_mode=roster.default_harness_mode(doc))
    model = (doc.get("engine") or {}).get("submodel") or row.get("model") or defaults["submodel"]
    labels = entry.get("submodel_labels")
    label = row.get("modelLabel") or (labels.get(model) if isinstance(labels, dict) and isinstance(model, str) else None)
    if not model or model == "agent-default":
        model = harness.get("harness_name")
    return {
        "id": doc["id"], "name": _hub_text(agent.get("name")) or doc["id"], "description": _hub_text(agent.get("description")),
        "model": _hub_text(label or model), "effort": _hub_text(row.get("effort") or defaults["effort"]),
        "enabled": agent.get("enabled") is not False, "inChat": bool(item and item.refusal is None),
        "picture": None if assistant else agent_pictures.face(doc), "harness_id": _hub_text(harness.get("harness_id")),
    }


def _hub_member(node: dict[str, Any], docs: dict[str, Any], teams: dict[str, str]) -> dict[str, str]:
    ref = node.get("agent_ref")
    role = _hub_text((node.get("role") or {}).get("title"))
    if node.get("kind") == "org":
        return {"name": teams.get(node.get("org_ref")) or role or "Team", "step": "team"}
    if node.get("kind") == "human":
        return {"name": role or "You", "step": "person"}
    if ref in docs:
        doc = docs[ref]
        if roster.is_specialized(doc):
            return {"agent": ref}
        # 기반 계정은 이름과 id 대신 공급자만 보인다.
        harness = roster.harness_of(doc)
        return {"name": _hub_text(harness.get("harness_name")) or role or "Agent", "harness_id": _hub_text(harness.get("harness_id"))}
    model = node.get("model") or {}
    return {"name": role or _hub_text(model.get("submodel")) or _hub_text(model.get("id")) or "Agent"}


def _hub_team(row: dict[str, Any], docs: dict[str, Any], teams: dict[str, str]) -> dict[str, Any]:
    """리드가 앞에 선다. 손으로 고쳐 읽을 수 없는 팀은 이름만 남는다 - 하나가 목록 전체를 닫지 않는다."""
    try:
        nodes = [node for node in row["graph"]["nodes"] if not functions.is_function(node)]
        leads = graph_util.orchestrator_roles(nodes, row["graph"].get("edges") or [])
        members = [_hub_member(node, docs, teams) for node in sorted(nodes, key=lambda node: node.get("id") not in leads)]
    except (AttributeError, TypeError):
        members = []
    return {"name": teams[row["meta"]["id"]], "members": members}


@read_scope.scoped
def _hub_cards() -> tuple[dict[str, Any], dict[str, Any]]:
    # 홈은 특화 에이전트(Studio 폼 포함)와 설계 도우미만이다. 엔진 목록에는 팀을 대표하는 줄도 있어 그대로 쓰지 않는다.
    items = {item.agent_id: item for item in chat_engine.engine_agents()}
    docs = {doc["id"]: doc for doc in roster.list_agents() if roster._ID_RE.fullmatch(doc["id"])}
    agents = [_hub_agent(item.doc, item) for item in items.values() if item.assistant is not None]
    agents.extend(_hub_agent(doc, items.get(aid)) for aid, doc in docs.items() if roster.is_specialized(doc))
    room = connect_own.ANSWER_MAX * 3 // 4                     # 사진이 많아 답이 상한을 넘으면 목록 전체가 닫힌다 - 넘치는 사진만 뺀다
    for agent in agents:
        size = len((agent["picture"] or {}).get("image", ""))
        if size > room:
            agent["picture"] = None
        else:
            room -= size
    rows = storage.list_structures()
    names = {row["meta"]["id"]: _hub_text(row["meta"].get("name")) or "Team" for row in rows}
    return {"agents": agents, "teams": [_hub_team(row, docs, names) for row in rows]}, docs


# ── 카드가 고르게 할 것 ───────────────────────────────────────────────────────────────
@router.get("/new-agents")
async def choices(request: Request):
    """새 에이전트의 바탕 · 모델 · 강도와 그것을 지금 쓸 수 있는가. 고르는 규칙은 화면의 것(`builderDocs.builderBases`) 하나이고 여기서는 그 재료를 추려 준다."""
    asked_here(request)
    found = sayable(await asyncio.to_thread(_choices))
    states = await asyncio.gather(*(roster_api.roster_agent_status(row["id"]) for row in found["bases"]), return_exceptions=True)
    return {**found, "statuses": {row["id"]: only(state, ("installed", "logged_in")) for row, state in zip(found["bases"], states)}}


def _choices() -> dict[str, Any]:
    with read_scope.scope():
        agents = roster.list_agents()
        listed = chat_engine.owner_listing()
        special = {row["agentId"] for row in listed["agents"]}
        return {
            "bases": [{**only(row, ("id", "name", "runtime", "harness_id", "enabled")), "engine": only(row.get("engine"), ("model_id", "submodel"))}
                      for row in map(roster.with_harness, agents) if row.get("runtime") == "cli" and row.get("enabled") is not False and row["id"] not in special],
            "models": models(),
            "installed": [{"agentId": row["agentId"], "refusal": only(row["refusal"], ("code",)) or None} for row in listed["installed"]],
            "connectable": [only(row, ("id", "name", "agentId", "worksIn", "personOnly")) for row in listed["connectable"]],
            "keys": [only(row, ("env", "provider", "configured")) for row in api_keys.list_keys()],
            "faces": {ident: face for ident, face in agent_pictures.for_agents(agents).items() if "icon" in face},
        }


@router.get("/new-agents/programs")
async def programs(request: Request):
    """카드에 실린 전문 도구가 이 컴퓨터에 있는가(D843)."""
    asked_here(request)
    return await asyncio.to_thread(chat_engine.expert_tools, request.query_params.getlist("id"))


# ── 저장과 확인 ───────────────────────────────────────────────────────────────────────
@router.post("/new-agents", status_code=201)
async def create(request: Request, body: dict[str, Any] = Body(...)):
    """사람이 그 컴퓨터의 화면에서 누른 에이전트 하나. `kind` 는 대화에서 도는 에이전트(`engine`)이거나 API 키로 도는 에이전트(`api`)다."""
    device = asked_here(request)
    save, agent = _SAVES.get(str(body.get("kind"))), body.get("agent")
    if set(body) != {"kind", "agent"} or save is None or not isinstance(agent, dict) or not isinstance(agent.get("id"), str):
        raise HTTPException(400, "Send kind and agent")
    try:
        made = await in_line(_save, save, agent, device)
    except chat_engine.EngineError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
    except repository_edit.DocumentConflict:
        raise
    except ValueError as exc:
        raise HTTPException(400, api_errors.safe_api_detail(exc, fallback="Could not create this agent on that computer", logger=_log, context="An agent made from another computer")) from None
    audit.record("agent_created", "Agent created from another computer", agent=made["agentId"])
    return made


def _save(save: Any, agent: dict[str, Any], device: ingress.Device) -> dict[str, Any]:
    def still_let_in(*_: Any) -> None:                         # 저장하는 사이에 이 컴퓨터 앞의 사람이 승인을 거두었을 수 있다
        let_in(device)

    still_let_in()
    return save(agent, still_let_in)


def _save_engine(agent: dict[str, Any], still_let_in: Any) -> dict[str, Any]:
    if "localModel" in agent:                                  # 카드는 이 컴퓨터의 모델 행을 새로 쓰지 않는다
        raise HTTPException(400, "Choose an installed agent to build on")
    row = chat_engine.owner_view(chat_engine.save_new_agent(agent, record=still_let_in))
    chat_engines.tell_engine()
    return only(row, ("agentId", "instanceId", "enabled", "refusal"))


def _save_api(agent: dict[str, Any], _still_let_in: Any) -> dict[str, Any]:
    from backend.availability import clear_cache

    engine = agent.get("engine") if isinstance(agent.get("engine"), dict) else {}
    row = next((row for row in storage.list_models() if row.get("interface") == "api" and row["id"] == engine.get("model_id")), None)
    model = engine.get("model")
    if row is None or not isinstance(model, str) or not model.strip():
        raise HTTPException(400, "Choose a provider and a model on that computer")
    env = key_name(row.get("api"))
    saved = builder_library.create_api_agent({
        **only(agent, ("id", "name", "description", "runtime", "harness", *builder_templates.PROFILE_KEYS)),
        "engine": {"model_id": row["id"], "model": model, "submodel": model, "submodels": [model]},
        "capabilities": {"agentic": False, "supports_session": False, "workspace": "none", "permission": "unenforced"},
        "auth": {"api_key_env": env} if env else {}, "source": roster.USER_SOURCE,
        "provenance": {"source": "file", "imported_at": datetime.now().isoformat(timespec="seconds"), "origin": None, "checksum": None, "made_as": roster.CUSTOM},
    }, agent.get("studio"))
    clear_cache()
    return {"agentId": saved["id"], "instanceId": None, "enabled": True, "refusal": None}


_SAVES = {"engine": _save_engine, "api": _save_api}


@router.post("/new-agents/check")
async def check(request: Request, body: dict[str, Any] = Body(...)):
    """이미 있는 그 에이전트가 카드의 것인가 - 답을 놓쳤거나 이름이 겹쳤을 때 화면이 묻는다. 설정은 그대로 답하고, 글은 카드가 실어 보낸 것과 같은지만 답한다(`same`). 견주는 규칙은
    화면의 것(`builderDocs` 의 `sameEngineAgent` · `sameApiAgent`) 하나다. id 도 본문에 있어 보는 컴퓨터의 접근 기록에 남지 않는다."""
    asked_here(request)
    if set(body) != set(_PLAN) or not all(isinstance(body[key], kind) for key, kind in _PLAN.items()):
        raise HTTPException(400, "Send id, agent, skills and tools")
    return sayable(await in_line(_checked, body["id"], body["agent"], body["skills"], body["tools"]))


def _checked(agent_id: str, planned: dict[str, Any], planned_skills: dict[str, Any], planned_tools: dict[str, Any]) -> dict[str, Any]:
    with read_scope.scope():
        doc = roster.get_agent(agent_id)
        if doc is None or roster.agent_class(doc) != roster.CUSTOM:
            raise HTTPException(404, "Agent not found")
        harness, templates = doc.get("harness") or {}, doc.get("studioToolIds") or []
        row = next((row for row in chat_engine.owner_listing()["agents"] if row["agentId"] == agent_id), None)
        skills = filter(None, map(skill_store.load, [*(harness.get("skills") or []), *(builder_library.PREFIX + ident for ident in templates)]))
        texts = {"name": doc.get("name") or "", "description": doc.get("description") or "", "instructions": agent_prompts.read(agent_id)["text"] or ""}
        return {
            "agent": {**only(doc, ("id", "runtime")), "agent_class": roster.CUSTOM, "studioToolIds": templates,
                      "engine": only(doc.get("engine"), ("model_id", "model", "submodel")), "harness": only(harness, ("effort", "skills", "mcp")),
                      "auth": {"api_key_env": key_name(doc.get("auth"))}},
            "row": only(row, _ROW) or None,
            "same": {
                "agent": set(planned) == set(texts) and holds(texts, planned),
                "skills": {skill.name: holds({"fields": skill_store.fields_of(skill), "icon": skill_hub.icon_of(skill)}, planned_skills[skill.name])
                           for skill in skills if skill.name in planned_skills},
                "tools": {tool["id"]: tool["id"] in planned_tools and holds(only(studio_tools.read(tool["id"]), _TOOL), planned_tools[tool["id"]])
                          for tool in studio_tools.for_agent(agent_id)},
            },
        }
