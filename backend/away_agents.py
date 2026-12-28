"""본인의 다른 컴퓨터가 이 컴퓨터에 에이전트를 만드는 길(D886) - 이 컴퓨터의 대화를 거기서 보다가 에이전트 카드를 눌렀을 때다. 문의 규칙은 `away_door` 다.

- **카드에 필요한 것만 말한다.** 바탕이 될 에이전트와 모델의 이름, 로그인됐는지, 키가 있는지, 이미 쓰인 얼굴이다. 이미 있는 에이전트의 글(이름 · 지시문 · 스킬 · 도구)은 카드가 실어 보낸
  글과 같은지만 답한다.
- **저장은 이 컴퓨터 앞에서 누른 것과 같다.** 같은 함수가 같은 검증과 같은 거절(409)로 만든다. 만들기만 한다 - 이미 있는 에이전트를 고치거나 지우는 길은 없고, id 를 늘 받으므로 같은
  부탁이 다시 와도 둘이 생기지 않는다. 저장하는 사이에 승인이 거두어지면 쓴 것을 걷는다.
- **주소와 키 이름은 이 컴퓨터가 적는다.** API 키로 도는 에이전트는 이 컴퓨터의 모델 행을 고를 뿐이다. 부탁한 쪽이 주소를 적을 수 있으면 이 컴퓨터의 키가 그 주소로 나간다.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import (agent_pictures, agent_prompts, api_errors, api_keys, audit, builder_library, builder_templates, chat_engine, chat_engines, ingress, read_scope, repository_edit,
                     roster, roster_api, skill_hub, skill_store, storage, studio_tools)
from backend.away_door import asked_here, holds, in_line, key_name, let_in, models, only, sayable

_ROW = ("agentId", "instanceId", "enabled", "refusal", "baseAgentId", "baseDriver", "model", "permissionCeiling", "runtimeModeCeiling", "delegatable")
_TOOL = ("id", "name", "description", "icon", "operation", "expression", "serverId", "toolName", "model", "tests")

_PLAN = {"id": str, "agent": dict, "skills": dict, "tools": dict}
_log = logging.getLogger("nabla.away_agents")
router = APIRouter()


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
