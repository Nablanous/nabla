"""웹 칸 라우트(D554) — 화면의 WS 하나와 에이전트의 REST 다섯.

칸 엔진은 이 PC 에서 돈다. 칸 하나가 이 PC 의 네트워크 안에서 페이지를 여는 문이라 문은 로그인 터미널과 같다(`login_denied`, D474): 직접 연결한 로컬 UI · 루프백의 기계 토큰 ·
다른 기기에서 Google 로 들어온 owner 세션(D510)만 받는다. LAN 요청과 동료의 계정 세션은 닫힌다 — 원격 동료가 PC 의 내부망을 재는 문이 되지 않게(D188 7 의 남는 뜻).

에이전트는 `browser` 능력을 사람이 켠 local 연결이고 **자기가 연 칸만** 본다(터미널과 같다, D491). 사람이 연 칸은 없는 칸과 같은 404 다. 사람은 에이전트가 연 칸을 화면에서 보고 이어서 쓴다.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from backend.http_guard import ALLOWED_ORIGINS
from backend.terminal.api import _acting, login_denied
from backend.web_engine import agent, get_engine, policy, stream
from backend.web_engine.chromium import CdpError
from backend.web_engine.engine import MAX_PER_CONNECTION, MAX_TABS, Tab, WebEngine

_log = logging.getLogger("nabla.web_engine")

router = APIRouter()

NOT_ALLOWED = "This connection is not allowed to use web tabs"
NOT_FOUND = "Web tab not found"
_RPC_TIMEOUT_S = 60.0


def app_ports(scope: dict, headers: Any) -> set[int]:
    """앱이 이 PC 에서 듣는 포트 — 허용 출처 · 이 서버 · 요청의 Host. 칸이 그 포트의 루프백을 열면 앱을 여는 것이다."""
    ports: set[int] = set()
    server = scope.get("server")
    if isinstance(server, (tuple, list)) and len(server) == 2 and isinstance(server[1], int):
        ports.add(server[1])
    for value in [*ALLOWED_ORIGINS, f"//{headers.get('host') or ''}"]:
        try:
            parts = urlsplit(value)
            port = parts.port or {"https": 443, "http": 80}.get(parts.scheme)
        except ValueError:
            continue
        if port:
            ports.add(port)
    return ports


# ── 화면의 WS ────────────────────────────────────────────────────────────────

async def _tab_call(engine: WebEngine, op: str, tab: Tab, message: dict) -> dict:
    if op == "navigate":
        url = policy.typed_url(message.get("url"))
        return await engine.navigate(tab, url) if url else {"error": "address"}
    if op == "back":
        return await engine.back(tab)
    if op == "forward":
        return await engine.forward(tab)
    if op == "reload":
        return await engine.reload(tab)
    if op == "stop":
        return await engine.stop_loading(tab)
    if op == "move":
        return engine.move(tab, message.get("index"))
    if op == "close":
        return await engine.close_tab(tab.id)
    if op == "selection":
        return {"text": await engine.selection(tab)}
    return {"error": "op"}


async def _rpc(engine: WebEngine, viewer: stream.Viewer, op: Any, message: dict) -> dict:
    if op == "list":
        return engine.snapshot()
    if op == "views":
        return await engine.set_views(viewer, message.get("rows"))
    if op == "dialog":
        return engine.answer_dialog(message.get("dialog"), message.get("answer"))
    if op == "clearData":
        return await engine.clear_data()
    if op == "create":
        text = message.get("url")
        url = policy.typed_url(text) if text else None
        if text and url is None:
            return {"error": "address"}
        verdict = engine.verdict(url) if url else "allow"
        if verdict != "allow":
            return {"error": "app" if verdict == "app" else "scheme"}
        if len(engine.snapshot()["tabs"]) >= MAX_TABS:
            return {"error": "tab"}
        tab = engine.add_tab()
        if url:
            await engine.navigate(tab, url)
        return {"id": tab.id}
    tab = engine.find(message.get("tab"))
    return await _tab_call(engine, op, tab, message) if tab is not None else {"error": "tab"}


async def _answer(engine: WebEngine, viewer: stream.Viewer, op: Any, message: dict) -> None:
    try:
        result = await asyncio.wait_for(_rpc(engine, viewer, op, message), _RPC_TIMEOUT_S)
    except (CdpError, asyncio.TimeoutError):
        result = {"error": "engine"}
    except Exception as exc:  # noqa: BLE001 — 답이 없으면 화면이 그 약속을 영영 기다린다
        _log.warning("web tab call failed (%s)", type(exc).__name__)
        result = {"error": "engine"}
    viewer.say({"event": "reply", "id": message.get("id"), "result": result})


async def _receive(ws: WebSocket, engine: WebEngine, viewer: stream.Viewer) -> None:
    pending: set[asyncio.Task] = set()
    while True:
        raw = await ws.receive_text()
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        op = message.get("op")
        # 입력 · 확인은 답이 없고 차례를 지켜야 한다 — 여기서 바로 보낸다. 나머지는 엔진이 뜨는 동안 입력 줄을 막지 않게 태스크로 돈다
        if op == "input":
            tab = engine.find(message.get("tab"))
            if tab is not None:
                engine.send_input(tab, message.get("event"))
        elif op == "ack":
            tab = engine.find(message.get("tab"))
            if tab is not None:
                engine.ack(tab, message.get("ack"))
        elif op == "repaint":
            tab = engine.find(message.get("tab"))
            if tab is not None:
                engine.repaint(tab)
        elif op == "hello":
            engine.set_languages(message.get("languages"))
        elif op == "selection" and isinstance(message.get("id"), int):
            await _answer(engine, viewer, op, message)  # 잘라내기는 키가 페이지에 닿기 전에 고른 글을 읽어야 한다 — 두 글이 한 번에 오면 넘겨 둔 일보다 키가 먼저 간다
        elif isinstance(message.get("id"), int):
            task = asyncio.ensure_future(_answer(engine, viewer, op, message))
            pending.add(task)
            task.add_done_callback(pending.discard)


@router.websocket("/web-tabs/stream")
async def web_tabs_stream(ws: WebSocket) -> None:
    """양방향 — 나가는 것은 칸 상태(글)와 프레임(이진), 들어오는 것은 칸 명령과 입력. 터미널 스트림과 같이 Origin 검사는 `accept()` 앞이다 — 아무 웹페이지나 사람의 칸에 키를 치면 안 된다."""
    origin = ws.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        await ws.close(code=1008)
        return
    await ws.accept()
    from backend import http_guard

    why = login_denied(ws.scope, ws.headers)
    if why:
        try:
            await ws.send_json({"event": "denied"})
        except (*http_guard.ws_disconnect_errors(), RuntimeError):
            pass
        await http_guard.ws_close_quietly(ws)
        return
    engine = get_engine()
    engine.note_app(app_ports(ws.scope, ws.headers), ALLOWED_ORIGINS)
    viewer = stream.Viewer(ws.send_text, ws.send_bytes)
    engine.join(viewer)
    viewer.say({"event": "state", "state": engine.snapshot()})
    pump = asyncio.ensure_future(viewer.pump())
    receive = asyncio.ensure_future(_receive(ws, engine, viewer))
    try:
        await asyncio.wait({pump, receive}, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in (pump, receive):
            task.cancel()
        for task in (pump, receive):
            if task.done() and not task.cancelled():
                task.exception()
        engine.leave(viewer)
        await http_guard.ws_close_quietly(ws)


# ── 에이전트의 REST(MCP `browser_*`) ─────────────────────────────────────────

def _gate(request: Request, body: Optional[dict] = None) -> Optional[str]:
    """이 요청이 어느 연결의 것인가 — None 이면 사람이고 화면의 문과 같은 문을 지나야 한다."""
    acting = _acting(request, body, capability="browser", refused=NOT_ALLOWED)
    if acting is None:
        why = login_denied(request.scope, request.headers)
        if why:
            raise HTTPException(403, why)
    return acting


def _question(acting: Optional[str], action: str, tab: Optional[Tab], confirmation_id: Any, **facts: Any) -> Optional[dict]:
    """개인 비서(personal 연결)의 칸 동작이 결제 · 삭제 · 비밀 · 병합에 걸리면 하지 않고, 비서가 제 대화에서 사람에게 물을 말과 확인 번호를 돌려준다(D595 · D763). 묻지 않게 둔
    연결도 이 넷은 묻는다. 답을 받아 온 번호는 그 칸의 그 동작에 한 번 선다. 스크롤 · 키 · 대화상자는 재지 않는다."""
    from backend import bot_guard, pa_confirmation, tasks

    conn = tasks.get_connection(acting) if acting is not None else None
    verdict = bot_guard.classify_web(action, **facts) if conn is not None and conn.get("kind") == "personal" else None
    if verdict is None:
        return None
    try:
        pa_confirmation.enforce_pa_gate(
            {**conn, "personal_assistant": True}, tool="web_tab", execution=None, question=verdict.question, always=True,
            args_for_hash={"tab": tab.id if tab is not None else "new", "kind": verdict.kind, "basis": verdict.basis}, confirmation_id=confirmation_id)
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    _audit("connection.web_tab_confirmed", "A connection's web tab action passed after its person said yes", acting, tab.id if tab is not None else "new",
           action=verdict.kind)
    return None


def _tab(engine: WebEngine, tab_id: str, acting: Optional[str]) -> Tab:
    tab = engine.find(tab_id)
    if tab is None or (acting is not None and tab.owner != acting):
        raise HTTPException(404, NOT_FOUND)
    return tab


def _audit(kind: str, summary: str, conn: Optional[str], tab_id: str, **detail: str) -> None:
    """연결이 칸을 열고 닫은 일과, 사람에게 묻고 한 일의 종류만 남긴다. 주소 · 제목 · 페이지의 글은 남기지 않는다(D188 7)."""
    if conn is None:
        return
    from backend import audit

    audit.record(kind, summary, connection=conn, detail={"tab": tab_id, **detail})


def _refuse(exc: BaseException) -> HTTPException:
    if isinstance(exc, agent.ActError):
        return HTTPException(400, str(exc))
    return HTTPException(409, "The web tab did not answer. Call browser_list, then try again")


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "Send a JSON object")
    return body


@router.get("/web-tabs")
async def list_web_tabs(request: Request) -> dict:
    acting = _gate(request)
    engine = get_engine()
    tabs = engine.tabs_of(acting) if acting is not None else engine.all_tabs()
    return {"tabs": [agent.view_of(engine, tab) for tab in tabs]}


@router.post("/web-tabs")
async def open_web_tab(request: Request) -> dict:
    body = await _json_body(request)
    acting = _gate(request, body)
    engine = get_engine()
    engine.note_app(app_ports(request.scope, request.headers), ALLOWED_ORIGINS)
    if acting is not None and len(engine.tabs_of(acting)) >= MAX_PER_CONNECTION:
        raise HTTPException(409, f"A connection can keep {MAX_PER_CONNECTION} web tabs open. Close one first")
    if len(engine.snapshot()["tabs"]) >= MAX_TABS:
        raise HTTPException(409, "Too many web tabs are open")
    question = _question(acting, "open", None, body.get("confirmation_id"), url=body.get("url") if isinstance(body.get("url"), str) else "")
    if question is not None:
        return question
    try:
        view = await agent.open_tab(engine, body.get("url"), acting)
    except (agent.ActError, CdpError) as exc:
        raise _refuse(exc) from None
    _audit("connection.web_tab_opened", "A connection opened a web tab", acting, view["id"])
    return view


@router.get("/web-tabs/{tab_id}")
async def read_web_tab(tab_id: str, request: Request) -> dict:
    acting = _gate(request)
    engine = get_engine()
    tab = _tab(engine, tab_id, acting)
    question = _question(acting, "read", tab, request.query_params.get("confirmation_id"), url=tab.url)
    if question is not None:
        return question
    try:
        return await agent.read_page(engine, tab)
    except (agent.ActError, CdpError) as exc:
        raise _refuse(exc) from None


@router.post("/web-tabs/{tab_id}/act")
async def act_on_web_tab(tab_id: str, request: Request) -> dict:
    acting = _gate(request)
    engine = get_engine()
    tab = _tab(engine, tab_id, acting)
    body = await _json_body(request)
    engine.note_app(app_ports(request.scope, request.headers), ALLOWED_ORIGINS)
    kind, facts = body.get("action"), {}
    if kind == "navigate" and isinstance(body.get("to"), str) and body["to"] not in ("back", "forward", "reload"):
        facts = {"url": body["to"]}
    elif kind in ("click", "type"):
        role, name = tab.ref_info.get(body.get("ref"), ("", "")) if isinstance(body.get("ref"), str) else ("", "")
        facts = {"role": role, "name": name, "url": tab.url}
    question = _question(acting, kind, tab, body.get("confirmation_id"), **facts) if facts else None
    if question is not None:
        return question
    try:
        return await agent.act(engine, tab, body)
    except (agent.ActError, CdpError) as exc:
        raise _refuse(exc) from None


@router.delete("/web-tabs/{tab_id}")
async def close_web_tab(tab_id: str, request: Request) -> dict:
    acting = _gate(request)
    engine = get_engine()
    tab = _tab(engine, tab_id, acting)
    await engine.close_tab(tab.id)
    _audit("connection.web_tab_closed", "A connection closed a web tab", acting, tab_id)
    return {"id": tab_id, "closed": True}
