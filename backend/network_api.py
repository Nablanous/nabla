"""Nabla network(D592)의 라우트 — 연결 범위 `/api/connections/{conn_id}/network/*` 다섯과 사람의 읽기 둘(`/api/chat/sessions/{sid}/network` · `…/network/thread`, D628).

판정은 `backend/network_mail.py` 한 곳이고, 이 파일은 HTTP 와 기다림(`check_inbox` 의 `wait_secs`)을 잇는다.

- **연결의 라우트.** MCP 다리(`nabla mcp` · `nabla mcp call` · loopback HTTP)와 `nabla network …` CLI 가 부른다. 연결 열쇠는 경로의 `conn_id` 가 자기 연결일 때만 열리고
  (`connection_keys.ROUTES` 의 `messages` 줄) 전역 토큰으로 온 다리 호출도 처리기가 연결 · 철회 · 능력 · 종류를 다시 잰다(`network_mail.connection`).
- **사람의 라우트.** 대화에 온 메일을 읽는 것(화면)뿐이다. 연결 열쇠는 이 라우트에 닿지 못한다. 주인의 대화를 Nabla network 에 여닫던 `PUT …/network`(D592)는
  D651 3단계에서 걷었다 - 주인의 대화는 채팅 엔진의 스레드이고 메일 받는 곳이 아니다(`network_mail.resolve`).
- **채널(D911).** 주인이 채널에서 이 PC 의 비서를 부른 말은 메일이 아니라 방에 있다. `check_inbox` 가 메일과 함께 주고, `send_message` 의 받는 이가 `channel:` 이면 그 방에 답을
  세운다(`channel_calls`). 원격 앱의 비서는 스레드 도구로 받는다.
- 본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) 손으로 검증한다 — pydantic 의 422 가 입력을 되비추지 않게. 오류 문장은 영어 고정이다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request

from backend import api_auth, assistant_work, channel_calls, network_mail, tasks

POLL_SECONDS = 0.5           # 기다리는 동안 자격 · 연결을 다시 재는 틱
READ_FLOOR_SECONDS = 2.0     # 깨움 없이도 메일함을 다시 읽는 바닥 주기(D741) - 같은 프로세스의 새 메일은 `network_mail.ring` 이 곧바로 깨운다

router = APIRouter()


def _http(exc: tasks.TaskError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _inbox_body(body: Any) -> tuple[int, Any]:
    if body is None:
        return 0, None
    if not isinstance(body, dict) or set(body) - {"wait_secs", "ack"}:
        raise tasks.Invalid("The body holds wait_secs and ack")
    wait = body.get("wait_secs", 0)
    if wait is None:
        wait = 0
    if not isinstance(wait, int) or isinstance(wait, bool) or not 0 <= wait <= network_mail.WAIT_MAX:
        raise tasks.Invalid(f"wait_secs must be a whole number from 0 to {network_mail.WAIT_MAX}")
    return wait, body.get("ack")


# ── 연결의 라우트 ──────────────────────────────────────────────────────────────────────────
@router.get("/connections/{conn_id}/network/team")
async def list_team(conn_id: str, filter: Optional[str] = None):  # noqa: A002 - 도구 인자 이름 그대로
    """`list_team` — 이 연결이 보낼 수 있는 받는 이(범위 안만)."""
    try:
        conn = await asyncio.to_thread(network_mail.connection, conn_id)
        return await asyncio.to_thread(network_mail.team, conn, filter)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/network/messages")
async def send_message(conn_id: str, request: Request, body: Any = Body(None)):
    """`send_message` — 받는 이 하나에. 결과는 `queued`(층과 함께) 또는 `refused`(까닭 — 범위 · 상한, 본문은 저장하지 않는다). 같은 request_id 의 같은 메일은 처음 결과다.
    사람이 켠 연결 짝의 봇 대화로 간 새 메일은 그 대화의 차례를 승인 없이 연다(D626, `chat_operate.mail_turn`) - 그때 영수증의 안내가 "지금 답하는 중" 이다."""
    from backend import chat_operate

    try:
        conn = await asyncio.to_thread(network_mail.connection, conn_id)
        if isinstance(body, dict) and channel_calls.addressed(body.get("to")):
            return await asyncio.to_thread(channel_calls.answer, conn, body)
        out, created = await asyncio.to_thread(network_mail.send, conn, body)
    except tasks.TaskError as exc:
        raise _http(exc) from None

    async def woken(row: dict[str, Any], fresh: bool) -> dict[str, Any]:
        to = row.get("to") if isinstance(row.get("to"), str) else ""
        if fresh and row.get("state") == "queued" and row.get("tier") == "turn" and to.startswith("chat:"):
            sid = to[len("chat:"):]
            if await asyncio.to_thread(chat_operate.mail_turn, conn, sid, row.get("id")):
                chat_operate.wake(request.app, sid)
                return {**row, "note": network_mail.TURN_NOW_NOTE}
        return row

    if isinstance(out.get("messages"), list):
        # 여러 받는 이(D741) - 받는 이마다 짝의 봇 대화면 차례를 연다(D626 그대로, 명시적 짝만)
        rows = [await woken(row, row.get("created") is True) for row in out["messages"]]
        return {**out, "messages": rows, "created": created}
    return {**(await woken(out, created)), "created": created}


@router.get("/connections/{conn_id}/network/messages")
async def message_status(conn_id: str, ids: Optional[str] = None):
    """`message_status` — 자기가 보낸 메일의 상태(내용 없음). `ids` 는 쉼표로 여럿."""
    try:
        conn = await asyncio.to_thread(network_mail.connection, conn_id)
        return await asyncio.to_thread(network_mail.status, conn, ids or "")
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/connections/{conn_id}/network/inbox")
async def peek_inbox(conn_id: str):
    """다리의 안 읽음 줄 — 자기 메일함의 새 메일과 채널에서 새로 불린 말의 수, 자기 대화들이 다음 차례를 기다리는 메일 수. 상태를 바꾸지 않는다."""
    try:
        conn = await asyncio.to_thread(network_mail.connection, conn_id)
        counts = await asyncio.to_thread(network_mail.counts, conn)
        return {**counts, "unread": counts["unread"] + await asyncio.to_thread(channel_calls.waiting, conn)}
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/network/inbox")
async def check_inbox(conn_id: str, request: Request, body: Any = Body(None)):
    """`check_inbox` — `ack` 를 적고 한 묶음을 돌려준다. 비어 있으면 `wait_secs`(최대 30초)까지 기다린다 — 기다리는 동안 매 폴링과 최종 전달 시점에 자격(연결 열쇠 · OAuth grant)과 연결을 다시 잰다(철회 · 회전 시 즉시 401/403, 미전달). 롤백은 이 요청이 새로 넘긴 `delivery` 만 되돌린다. 채널에서 불린 말도 함께 준다."""
    recheck = getattr(request.state, "nabla_recheck", None)
    try:
        wait, ack = _inbox_body(body)
        ack, called = channel_calls.split(ack)
        if recheck is not None:
            refused = await asyncio.to_thread(recheck)
            if refused is not None:
                raise HTTPException(refused[0], refused[1])
        conn = await asyncio.to_thread(network_mail.connection, conn_id)
        # 깨움은 첫 읽기 전에 단다 - 첫 읽기와 기다림 사이에 온 메일의 깨움을 놓치지 않게(D741)
        waiter = network_mail.inbox_waiter(conn_id) if wait else None
        try:
            calls = await asyncio.to_thread(channel_calls.take, conn, called)
            out, delivery_id, owned_ids = await asyncio.to_thread(network_mail.take_inbox, conn, ack, authorize=recheck, return_delivery=True)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait
            next_read = loop.time() + READ_FLOOR_SECONDS
            while waiter is not None and not out["messages"] and not calls["messages"] and loop.time() < deadline:
                if await request.is_disconnected():
                    break
                try:
                    await asyncio.wait_for(waiter.event.wait(), timeout=max(0.0, min(POLL_SECONDS, deadline - loop.time())))
                except asyncio.TimeoutError:
                    pass
                # 자격 · 연결은 틱마다 다시 잰다(철회 · 회전은 곧바로 401/403). 메일함은 깨웠을 때와 바닥 주기에만 다시 읽는다
                if recheck is not None:
                    refused = await asyncio.to_thread(recheck)
                    if refused is not None:
                        raise HTTPException(refused[0], refused[1])
                conn = await asyncio.to_thread(network_mail.connection, conn_id)
                if not waiter.event.is_set() and loop.time() < next_read:
                    continue
                waiter.event.clear()
                next_read = loop.time() + READ_FLOOR_SECONDS
                out, delivery_id, owned_ids = await asyncio.to_thread(network_mail.take_inbox, conn, None, authorize=recheck, return_delivery=True)
                calls = await asyncio.to_thread(channel_calls.take, conn)
        finally:
            if waiter is not None:
                network_mail.drop_waiter(conn_id, waiter)
        if out["messages"]:
            await asyncio.to_thread(network_mail.commit_inbox, conn_id, owned_ids, delivery=delivery_id, authorize=recheck)
    except network_mail.CredentialRevoked as exc:
        raise HTTPException(exc.status, exc.detail) from None
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return channel_calls.joined(out, calls)


# ── 사람의 라우트 ──────────────────────────────────────────────────────────────────────────
@router.get("/chat/sessions/{sid}/network")
async def chat_network(sid: str):
    """그 대화의 Nabla network 칸 — 메일을 받는 대화(봇 대화)인가 · 온 메일(최근 40통) · 다음 차례를 기다리는 수. 봇 대화가 아니고 온 메일도 없으면 404 다(주인의
    대화는 이미 온 메일만 보존 기한까지 읽는다, D651 3단계)."""
    view = await asyncio.to_thread(network_mail.chat_view, sid)
    if not view["open"] and not view["mail"]:
        raise HTTPException(404, "Chat not found")
    return view


@router.get("/network/activity")
async def network_activity(connection: Optional[str] = None, limit: int = Query(network_mail.ACTIVITY_DEFAULT)):
    """연결 하나가 보내고 받은 메시지(D741) — Agent Hub 의 에이전트 활동이 `Sent message to …` · `Message from …` 한 줄로 그린다. 사람의 읽기이고 상태를 바꾸지 않는다."""
    try:
        return await asyncio.to_thread(network_mail.activity, connection, limit)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/chat/sessions/{sid}/network/thread")
async def chat_network_thread(sid: str, with_addr: Optional[str] = Query(None, alias="with")):
    """봇 대화에 메일을 보낸 연결(`with=pa:<id>`)과 그 대화의 운영 연결 사이에 오간 메일, 두 방향(D628) — 받는 대화의 `Message from` 표지가 연다. 읽기만 한다."""
    try:
        return await asyncio.to_thread(network_mail.thread, sid, with_addr)
    except tasks.TaskError as exc:
        raise _http(exc) from None


# 맡긴 일의 본문과 사람이 누르는 단추(D925). 계정 세션, 연결 열쇠, API 토큰에는 열지 않는다.
def _owner_work(action: Any, *args: Any):
    try:
        return action(*args)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/assistant-work")
def assistant_work_list(request: Request, thread_id: Optional[str] = None, assistant: Optional[str] = None):
    api_auth.require_session(request)
    return _owner_work(assistant_work.overview, thread_id, assistant)


@router.post("/assistant-work/{work_id}/forwarded")
def assistant_work_forwarded(request: Request, work_id: str):
    api_auth.require_session(request)
    return _owner_work(assistant_work.mark, work_id, "forwarded")


@router.post("/assistant-work/{work_id}/withdraw")
def assistant_work_withdraw(request: Request, work_id: str):
    api_auth.require_session(request)
    return _owner_work(assistant_work.mark, work_id, "withdrawn")


@router.put("/assistant-work/assistants/{address}")
def assistant_work_strengths(request: Request, address: str, body: Any = Body(None)):
    api_auth.require_session(request)
    return _owner_work(assistant_work.describe, address, body)
