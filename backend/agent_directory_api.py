"""에이전트 목록 · 등록 · 일 맡기기 · PC Home 잇기의 연결 범위 라우트(D754) - `/api/connections/{conn_id}/agents` 넷. 판정은 `backend/agent_directory.py` 한 곳이다.
비서의 자기소개(D775, `/api/connections/{conn_id}/introduction`)도 여기 선다 - 능력은 `report` 이고 판정은 `backend/bot_callers.py` 다.

연결 열쇠 · OAuth 토큰은 경로의 `conn_id` 가 자기 연결이고 능력 `agents` 가 켜졌을 때만 열리며(`connection_keys.ROUTES` · `oauth_scopes.ROUTE_SCOPES`), 처리기가 연결 · 철회 ·
종류 · 구역 · 능력을 다시 잰다. 이 PC(또는 호스트) 주인의 토큰 · 세션으로 오면 그 연결로 행동한다 - 라우트는 `HOST` 다(`route_capabilities`). 본문은 어떤 JSON 이든 받아
(`Body(None)` 의 `Any`) 손으로 검증한다 - pydantic 의 422 가 입력을 되비추지 않게. 오류 문장은 영어 고정이다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from backend import agent_directory, api_refusals, bot_callers, pa_confirmation, reports, tasks, workspace_overview

router = APIRouter()


_http = api_refusals.http


def _connection(conn_id: str) -> dict[str, Any]:
    if not tasks.valid_connection_id(conn_id):
        raise tasks.NotFound("Connection not found")
    conn, unreadable = tasks.get_connection_checked(conn_id)
    if unreadable:
        raise agent_directory.Unavailable(agent_directory.UNREADABLE)
    if conn is None:
        raise tasks.NotFound("Connection not found")
    return conn


@router.get("/connections/{conn_id}/overview")
async def overview(conn_id: str, request: Request, check: bool = False, setup: bool = False):
    """`workspace_overview` - 계정 · 컴퓨터 · 열린 일 · 새로 만들 때의 기본값을 한 번에(D870 · D926)."""
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        return JSONResponse(await workspace_overview.read(conn, auth=getattr(request.state, "nabla_auth", None), check=check, setup=setup), headers={"Cache-Control": "no-store"})
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/connections/{conn_id}/agents")
async def list_agents(conn_id: str, computer: Optional[str] = None):
    """`agents_list` - 같은 사람의 자리 및 실행 에이전트들."""
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        return await agent_directory.members_async(conn, computer)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/agents")
async def create_agent(conn_id: str, body: Any = Body(None)):
    """`agent_create` - 같은 사람 아래에 자리 또는 실행 에이전트 하나를 등록한다(같은 이름이면 있는 것, 200)."""
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        out, created = await agent_directory.create_async(conn, body)
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return JSONResponse(out, status_code=201 if created else 200)


@router.post("/connections/{conn_id}/agents/teams")
async def create_team(conn_id: str, body: Any = Body(None)):
    """`team_create` - 켜진 에이전트들로 동적 팀을 만들어 바로 쓴다(같은 이름이면 있는 것, 200)."""
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        out, created = await agent_directory.create_team_async(conn, body)
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return JSONResponse(out, status_code=201 if created else 200)


@router.post("/connections/{conn_id}/agents/invoke")
async def invoke_agent(conn_id: str, request: Request, body: Any = Body(None)):
    """`agent_invoke` - 같은 사람의 다른 자리 에이전트(메일함) 또는 실행 에이전트(권한 단계에 따른 대화)에게 일을 맡긴다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        out, created = await agent_directory.invoke_async(conn, body, auth=auth, app=request.app)
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return JSONResponse(out, status_code=201 if created else 200)


@router.post("/connections/{conn_id}/agents/pc")
async def pair_pc(conn_id: str, request: Request, body: Any = Body(None)):
    """`pc_pair` - 주인의 PC 를 Connect 너머로 짝짓는 제안을 만들거나 상태를 확인하고 선택적으로 개인 기억을 동기화한다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    try:
        conn = await asyncio.to_thread(_connection, conn_id)
        out, created = await agent_directory.pair_pc_async(conn, body, auth=auth)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return JSONResponse(out, status_code=201 if created else 200)


@router.post("/connections/{conn_id}/introduction")
async def introduce(conn_id: str, body: Any = Body(None)):
    """`introduce_yourself` - 이 연결을 쓰는 비서가 제 이름을 댄다(D775). 답의 `name` 이 주인의 화면에 서는 이름이다."""
    try:
        return await bot_callers.introduce(await asyncio.to_thread(reports.reporting_connection, conn_id), body)
    except tasks.TaskError as exc:
        raise _http(exc) from None
