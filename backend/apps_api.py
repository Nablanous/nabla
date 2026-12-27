"""Apps 읽기와 사람의 연결 관리 REST. 권한 확대는 정책과 무관하게 세션만 받는다."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from backend import app_capabilities, app_catalog, app_connections, app_sources, chat_engine_apps, native_apps, roster
from backend.api_auth import require_human, require_session

router = APIRouter(prefix="/apps")


async def _call(fn, *args, **kwargs):
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except app_connections.AppError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except (OSError, TimeoutError):
        raise HTTPException(409, "Apps are busy. Try again") from None


def _catalog_row(row: dict) -> dict:
    """카탈로그 한 줄 + 다리에 붙지 못하는 까닭 `needs_setting`(D661 5) - 연결 기록에 둘 칸이 없는 설정을 청하는 앱(Supabase 의 `project_ref`)이면 그 영어 한 줄, 아니면
    None. 카탈로그 파일은 하드 스톱이라 고치지 않고 응답에만 싣는다 - 화면은 그 앱의 `Connect` 를 되는 것처럼 내놓지 않는다(에이전트 자기 설정에 넣는 길은 따로다)."""
    needs = app_connections.NEEDS_SETTING if app_connections.unfilled_settings(row.get("server")) else None
    return _found({**row, "needs_setting": needs, "capabilities": app_capabilities.CAPABILITIES.get(row["id"], []),
                   "description": app_capabilities.DESCRIPTIONS.get(row["id"], row["description"]),
                   "safety": {**row["safety"], "notes": app_capabilities.NOTES.get(row["id"], row["safety"].get("notes") or [])}})


def _found(row: dict) -> dict:
    """앱 한 줄 + 찾는 칸이 함께 읽는 말 `said`(D859, 화면에는 그리지 않는다) + 읽기로만 붙는 앱이면 그때 하는 일 `reads`(D861)."""
    reads = {"reads": app_capabilities.READS[row["id"]][0]} if row.get("reads_only") else {}
    return {**row, "said": app_capabilities.korean(row["id"], row["category"], row["capabilities"]), **reads}


def _agent_rows(views: list[dict]) -> list[dict]:
    """에이전트 줄 + `agent_class` 와 쓸 수 없는 앱 `unusable`(`{앱: 까닭}`)."""
    index, catalog = chat_engine_apps.engine_index(), app_connections.catalog_index()
    rows = []
    for view in views:
        doc = roster.get_agent(view["agent_id"]) or {}
        kind = roster.agent_class(doc)
        unusable = chat_engine_apps.unusable_apps(doc, view, index, catalog) if kind == roster.CUSTOM else native_apps.unusable_apps(doc)
        rows.append({**view, "agent_class": kind, "unusable": unusable})
    return rows


@router.get("/catalog")
async def catalog(category: str | None = None, q: str | None = None):
    return {"apps": [_catalog_row(row) for row in app_catalog.list_apps(category=category, query=q)]}


@router.get("/catalog/{app}")
async def catalog_app(app: str):
    result = app_catalog.get(app)
    if result is None:
        raise HTTPException(404, "App not found")
    return _catalog_row(result)


@router.get("/directory")
async def directory():
    return {"apps": [_found(row) for row in app_sources.directory()]}


@router.get("/agents")
async def agents():
    return {"agents": await _call(lambda: _agent_rows(app_connections.list_agents()))}


@router.get("/agents/{agent}")
async def agent_apps(agent: str):
    return await _call(lambda: _agent_rows([app_connections.agent_view(agent)])[0])


@router.post("/connections")
async def add_connections(body: Any = Body(None), session: str = Depends(require_session)):
    return await _call(app_connections.add, body, added_by=session)


@router.patch("/agents/{agent}/connections/{app}")
async def change_connection(agent: str, app: str, request: Request, body: Any = Body(None)):
    # 끄기만 human이다. 범위 변경·켜기·틀린 본문은 세션 검사 뒤에 검증한다.
    narrowing = (isinstance(body, dict) and body.get("enabled") is False and
                 set(body) <= {"enabled", "base_revision"})
    require_human(request) if narrowing else require_session(request)
    return await _call(app_connections.patch, agent, app, body)


@router.delete("/agents/{agent}/connections/{app}")
async def remove_connection(agent: str, app: str, base_revision: int | None = None,
                            proof: dict = Depends(require_human)):
    try:
        return await app_connections.remove(agent, app, base_revision=base_revision)
    except app_connections.AppError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except (OSError, TimeoutError):
        raise HTTPException(409, "Apps are busy. Try again") from None


@router.post("/agents/{agent}/connections/{app}/test")
async def test_connection(agent: str, app: str, proof: dict = Depends(require_human)):
    try:
        return await app_connections.test_connection(agent, app)
    except app_connections.AppError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.post("/agents/{agent}/restore")
async def restore_apps(agent: str, body: Any = Body(None), session: str = Depends(require_session)):
    if not isinstance(body, dict) or set(body) != {"base_revision"}:
        raise HTTPException(400, "base_revision is required")
    return await _call(app_connections.restore, agent, base_revision=body["base_revision"])
