"""코딩 스레드(D761)의 라우트 — 연결 범위 `/api/connections/{conn_id}/threads*` 일곱. 판정은 `backend/assistant_threads.py` 한 곳이다.

- 연결 열쇠는 경로의 `conn_id` 가 자기 연결일 때만 열리고(`connection_keys.ROUTES` 의 `threads` 줄), 처리기가 연결 · 철회 · 능력을 다시 잰다.
- **PC 와 짝지은 원격 연결**(PC Home, D754)이면 인자를 그대로 그 PC 로 보낸다. 허락 · 물음 · 멱등은 모두 그 PC 가 정하고, 게이트웨이는 판정하지 않는다.
  짝지은 PC 가 답하지 않으면 이 컴퓨터의 스레드인데, 그것은 `Coding threads` 를 켠 연결만 쓴다(D793).
- 연결된 컴퓨터가 여럿이면 `computer` 가 고른 곳으로 간다(D870, `pc_home_computers`). 그 칸은 스레드의 요청이 아니라 어디서 할지라 보내기 전에 본문에서 뗀다.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Callable, Optional

from fastapi import APIRouter, Body, HTTPException, Request

from backend import api_refusals, assistant_threads, bot_callers, chat_operate, open_work, pc_home, pc_home_computers, tasks
from backend.pa_confirmation import ConfirmationRequired

router = APIRouter()
_LISTS = ("thread_list", "thread_agents", "project_status", "project_todos")


async def _serve(conn_id: str, op: str, args: dict[str, Any], *, request_id: Any = None, computer: Any = None,
                 recheck: Optional[Callable] = None) -> dict[str, Any]:
    try:
        return await _answer(conn_id, op, args, request_id=request_id, computer=computer, recheck=recheck)
    except tasks.TaskError as exc:
        raise api_refusals.http(exc) from None


async def _answer(conn_id: str, op: str, args: dict[str, Any], *, request_id: Any = None, computer: Any = None,
                  recheck: Optional[Callable] = None) -> dict[str, Any]:
    args, bot = _bot(args)
    body = args.get("body")
    if isinstance(body, dict) and "computer" in body:
        computer, args = body["computer"], {**args, "body": {key: value for key, value in body.items() if key != "computer"}}
    try:
        there = await _there(await asyncio.to_thread(assistant_threads.connection, conn_id, here=False), op, args, request_id, bot, computer)
        if there is not None:
            return there
        return await asyncio.to_thread(assistant_threads.call, lambda: assistant_threads.serve(_here(conn_id, bot), op, args, recheck=recheck))
    except ConfirmationRequired as exc:
        return exc.response


def _bot(args: dict[str, Any]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """본문에서 봇이 댄 이름(`caller` - `{id?, name?}`, D775)을 뗀다. 스레드의 요청이 아니라 누가 말했는지다."""
    body = args.get("body")
    if not isinstance(body, dict) or "caller" not in body:
        return args, None
    bot = body["caller"]
    if bot_callers.claim(bot, None) is None or set(bot) - {"id", "name"}:
        raise tasks.Invalid("caller holds id and name")
    return {**args, "body": {key: value for key, value in body.items() if key != "caller"}}, bot


def _here(conn_id: str, bot: Optional[dict[str, Any]] = None) -> assistant_threads.Caller:
    conn = assistant_threads.connection(conn_id)
    return assistant_threads.local_caller(conn, bot_callers.commit(conn, bot_callers.claim(bot, None)))


async def _there(conn: dict[str, Any], op: str, args: dict[str, Any], request_id: Any = None,
                 bot: Optional[dict[str, Any]] = None, computer: Any = None) -> Optional[dict[str, Any]]:
    """그 사람의 컴퓨터가 준 답. 연결된 컴퓨터가 없으면 None 이다."""
    route = await pc_home_computers.route(conn, computer)
    if route is None:
        return None
    writes = {"request_id": request_id if isinstance(request_id, str) else uuid.uuid4().hex} if op in pc_home.OPS_THREAD_WRITE else {}
    # 할 일은 맡지 않은 프로젝트에도 있다. 같은 id 를 다른 컴퓨터에서 찾거나 거기에 적지 않는다.
    item = None if op in pc_home.OPS_PROJECT_TODOS else args.get("thread_id") or args.get("project_id")
    answer = (await route.call(op, args, item=item, bot=bot, **writes))["data"]
    if isinstance(answer, dict):
        route.remember(answer.get("thread_id"), *(row.get("thread_id") for row in answer.get("threads") or ()))
    return route.told(answer, listing=op in _LISTS)


async def open_threads(conn_id: str, auth: Optional[dict[str, Any]], computer: Any = None) -> dict[str, Any] | str:
    """대화 목록 곁에 셀 열린 스레드 전부(`open_work.with_threads`) - 셀 수 없으면 그 까닭이다. 그사이 주인이 그 컴퓨터를 닫았으면 거절로 올려, 먼저 읽은 대화도 나가지 않게 한다."""
    from backend.agent_directory import oauth_allows

    if not oauth_allows(auth, "nabla:threads:read", "thread_list"):
        return "this app has not been allowed to read them. Call thread_list to ask your person for it"
    try:
        async with asyncio.timeout(pc_home_computers.SEEK_SECONDS):
            return await _answer(conn_id, "thread_list", {"status": None, "limit": str(chat_operate.LIST_MAX)}, computer=computer)
    except tasks.TaskError as exc:
        if pc_home_computers.closed(exc):
            raise
        return exc.detail
    except TimeoutError:
        return "the computer did not answer in time"


def _whole(value: Optional[str], name: str, most: Optional[int] = None) -> Optional[int]:
    if value in (None, ""):
        return None
    number = int(value) if value.isascii() and value.isdigit() and len(value) <= 9 else -1
    if number < 0 or (most is not None and number > most):
        raise HTTPException(400, f"{name} must be a whole number" + (f" from 0 to {most}" if most is not None else ", the next_after of your previous thread_get"))
    return number


@router.get("/connections/{conn_id}/threads/agents")
async def thread_agents(conn_id: str, computer: Optional[str] = None):
    """`thread_agents` — 스레드를 열 수 있는 에이전트 · 모델 · 강도 · 작업 폴더 이름 · 권한 · 한도."""
    return await _serve(conn_id, "thread_agents", {}, computer=computer)


@router.get("/connections/{conn_id}/threads")
async def thread_list(conn_id: str, request: Request, bot: Optional[str] = None, status: Optional[str] = None, limit: Optional[str] = None, scope: Optional[str] = None, computer: Optional[str] = None):
    """`thread_list` — 허락한 폴더의 열린 스레드, 최근에 움직인 것부터. `status` 는 쉼표로 여럿, `limit` 기본 20 최대 50. `scope` 는 앱에서 연 것(`app`)이나 비서가 연 것(`mcp`)만 고르고,
    이 앱의 대화가 있으면 곁들인다(D870)."""
    from backend import chat_operate_api

    try:
        scope, most = open_work.checked(scope), open_work.most(limit)
    except tasks.TaskError as exc:
        raise api_refusals.http(exc) from None
    args = {"status": status, "limit": limit if scope == "all" else str(chat_operate.LIST_MAX)}
    if bot is not None:
        args["work_bot"] = bot
    threads = open_work.threads_in(await _serve(conn_id, "thread_list", args, computer=computer), scope, most)
    if scope == "app":
        return threads
    try:
        chats = await chat_operate_api.own_chats(conn_id, getattr(request.state, "nabla_auth", None), computer)
    except tasks.TaskError as exc:
        raise api_refusals.http(exc) from None
    return open_work.with_chats(threads, chats, set((status or "").split(",")) - {""})


@router.post("/connections/{conn_id}/threads")
async def thread_start(conn_id: str, body: Any = Body(None)):
    """`thread_start` — 새 스레드와 첫 말. 처음에는 비서가 사람에게 물을 말과 확인 번호를 주고, 그 번호로 다시 부르면 곧바로 연다. 같은 request_id 의 같은 요청은 같은 스레드다."""
    return await _serve(conn_id, "thread_start", {"body": body}, request_id=(body or {}).get("request_id") if isinstance(body, dict) else None)


@router.get("/connections/{conn_id}/threads/{thread_id}")
async def thread_get(conn_id: str, thread_id: str, request: Request, bot: Optional[str] = None, after: Optional[str] = None, wait_secs: Optional[str] = None):
    """`thread_get` — 상태 · 이 연결의 요청 · 마지막 차례들의 답. `after` 는 그 자리 다음의 대화도 싣고, `wait_secs`(최대 30초)는 상태가 바뀔 때까지 기다린다."""
    start_at, wait = _whole(after, "after"), _whole(wait_secs, "wait_secs", assistant_threads.WAIT_MAX) or 0
    recheck = getattr(request.state, "nabla_recheck", None)

    async def still_there() -> bool:
        refused = await asyncio.to_thread(recheck) if recheck is not None else None
        if refused is not None:
            raise HTTPException(refused[0], refused[1])
        return not await request.is_disconnected()

    try:
        conn = await asyncio.to_thread(assistant_threads.connection, conn_id, here=False)
        args = {"thread_id": thread_id, "after": start_at, "wait": wait}
        if bot is not None:
            args["work_bot"] = bot
        there = await _there(conn, "thread_get", args)
        if there is not None:
            await still_there()                         # 그 컴퓨터가 답하는 사이에 이 앱의 연결을 거두었으면 답을 넘기지 않는다
            return there
        return await assistant_threads.get_waiting(lambda: _here(conn_id), thread_id, after=start_at, wait=wait, still_there=still_there)
    except tasks.TaskError as exc:
        raise api_refusals.http(exc) from None


@router.post("/connections/{conn_id}/threads/{thread_id}/messages")
async def thread_send(conn_id: str, thread_id: str, body: Any = Body(None)):
    """`thread_send` — 스레드에 말 하나. 사람이 이미 답한 스레드면 곧바로 넣고, 아니면 먼저 물을 말과 확인 번호를 준다. 같은 request_id 의 같은 말은 한 번이다."""
    return await _serve(conn_id, "thread_send", {"thread_id": thread_id, "body": body},
                        request_id=(body or {}).get("request_id") if isinstance(body, dict) else None)


@router.post("/connections/{conn_id}/threads/{thread_id}/archive")
async def thread_archive(conn_id: str, thread_id: str, body: Any = Body(None)):
    """`thread_archive` — 이 연결이 연 스레드를 보관하거나(`archived: false` 면) 되돌린다. 아직 시작하지 않은 스레드면 그 요청을 거둔다."""
    archived = body.get("archived", True) if isinstance(body, dict) else body is None
    if (isinstance(body, dict) and set(body) - {"archived"}) or not isinstance(archived, bool) or not (body is None or isinstance(body, dict)):
        raise HTTPException(400, "The body holds archived (true or false)")
    return await _serve(conn_id, "thread_archive", {"thread_id": thread_id, "archived": archived})


@router.post("/connections/{conn_id}/threads/{thread_id}/stop")
async def thread_stop(conn_id: str, thread_id: str):
    """`thread_stop` — 이 연결의 기다리는 요청을 거두고, 이 연결이 연 스레드에서 이 연결의 말로 시작한 차례를 멈춘다(D926)."""
    return await _serve(conn_id, "thread_stop", {"thread_id": thread_id})
