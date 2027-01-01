"""채팅 엔진(D648)의 라우트 — 엔진이 연결 열쇠로 부르는 제어 평면(`/api/connections/{conn_id}/engine/*`, 계약 4.1 ~ 4.6)과 Nabla 화면의 주인 라우트
(`/api/engine/*`, 계약 5 · 6). 계약은 포크의 `docs/nabla/interface.md` 다. 설계 어시스턴트의 계획 승인 길(`/api/engine/design/plans*`, D652)은 어시스턴트의
라우터가 낸다(없는 판에는 없다). 팀 실행 요청(4.6, D655)의 판정은 `backend/chat_engine_teams.py` 이고 승인은 Inbox 의 사람 문(D472)이다. 앱 중계의 두 길
(`/engine/apps/tools*`, D661)은 엔진 세션이 띄운 중계가 같은 열쇠로 부르고 판정 · 다리의 수명은 `backend/chat_engine_apps.py` 다.

판정과 자료는 `backend/chat_engine.py` 한 곳이고 이 파일은 HTTP 를 잇는다. 본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) 서비스가 손으로 검증한다 —
pydantic 의 422 가 입력을 되비추지 않게. 오류 본문은 계약의 꼴 `{"error": {code, message, hint?}}` 에 화면이 읽는 `detail` 을 같이 싣는다.

- **엔진 라우트는 그 연결의 열쇠만 받는다.** 미들웨어(`ApiAuth`)가 열쇠를 허용표(`connection_keys.ROUTES` 의 `chat_engine` 줄)로 먼저 재고 처리기가 다시 잰다:
  이 PC 의 루프백에서 왔고(`_on_this_computer` — `ingress` 의 LAN · tailnet 리스너 판정과 전달 흔적은 403), 자격이 경로의 그 연결의 열쇠이고(전역 토큰 · 세션 · 계정 ·
  tailnet 신원은 403), 연결이 있고 철회되지 않았고 능력 `chat_engine` 이 켜져 있다(`groups.capability_on`). LAN 요청은 미들웨어가 열쇠를 자격으로 보지 않아
  처리기에 오지 않는다(D473 · `ingress.is_lan`).
- **호출마다 감사 한 줄**(계약 4) — 비용 문은 판정 줄(`engine.admission`, 서비스가 쓴다), 그 밖은 호출 줄(`engine.call`)이다. 본문 · 열쇠는 싣지 않는다.
  엔진이 몇 초마다 스스로 되풀이하는 목록 읽기만 상태가 그대로인 동안 한 시간에 한 줄로 모으고 그 수를 싣는다(D797, `chat_engine.audit_call`).
- **비용 문(D649)** — `admit` 은 이 파일의 `COST_DOOR`(판정 모듈 `backend/spend_chat_engine.py` - 결제 영역의 보호 경로)를 지난다(`spend_gate.ENTRANCES` 의
  `engine.turn` · `engine.text`, 준비 상태 `engine`). 문이 빠지면(None) 엔진의 모든 입구가 거절이다 — 닫힌 쪽으로 실패한다.
- **주인 라우트** — 상태 · 목록은 이 PC 주인의 자격(토큰 · 세션 · D180 tailnet), 켜기와 만들기는 `require_human`, embed 는 브라우저 세션
  (`require_session`)이고 이 PC 의 루프백이다(엔진 웹의 일회용 자격이 다른 기기로 가지 않게). 예외는 주인이 이 PC 의 환경으로 켠 원격 Chat(D667) 하나다 -
  D180 이 인증한 tailnet 브라우저 세션이고 그 로그인이 원격 Chat 의 허용 목록에 있을 때만 엔진 웹의 원격 출처로 주소를 낸다(`chat_engine_remote`). 데스크톱의 다시 열기(`POST /api/engine/setup`, D659)는
  `require_human` 에 더해 승인 정책과 상관없이 브라우저 세션이고 이 PC 의 루프백이다(사람의 멈춤 스위치를 푸는 문이다).
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import re
from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Body, Request, Response
from fastapi.responses import JSONResponse

from backend import audit, chat_engine, chat_engine_teams, ingress, spend_chat_engine, storage, tasks, team_compat
from backend import chat_engine_supervisor  # 데스크톱의 다시 열기(D659)가 감독에게 다시 시도를 청한다 - 위 줄을 고치지 않고 더한다
from backend import chat_engine_remote  # 원격 Chat(D667)의 판정 - 위 줄들을 고치지 않고 더한다
from backend import engine_threads  # 끝내기 · 업데이트 앞의 물음이 허락한 차례를 센다(D659 7) - 위 줄들을 고치지 않고 더한다
from backend import chat_engines  # Chat 에 쓸 엔진(D672)의 목록과 Agent Hub 의 스위치 - 위 줄들을 고치지 않고 더한다
from backend import swarm_api  # 스웜으로 도는 run 의 조각별 진척(D765) - 위 줄들을 고치지 않고 더한다
from backend import chat_swarms  # 대화의 카드에서 시작한 스웜(D808)을 그 대화의 에이전트가 읽고 멈춘다 - 위 줄들을 고치지 않고 더한다
from backend import folder_trust  # 프로젝트가 스스로 시작하는 것과 사람의 답(D890) - 위 줄들을 고치지 않고 더한다
from backend.optional_modules import lazy
# 앱 중계(D661)의 두 길 - 위 줄들을 고치지 않고 더한다. 그 모듈은 다리 세션(`backend.mcp.client`)을 맨 위에서 부르고 MCP 처리 코드는 공개판에 없으므로
# 처음 쓸 때 읽는다(backend/optional_modules.py, 2026-11-14 결정) - 그러지 않으면 MCP 없는 설치에서 앱이 기동부터 넘어진다
chat_engine_apps = lazy("backend.chat_engine_apps")
from backend.api_auth import require_human, require_session
from backend.api_auth import HumanRequired  # 엔진 팀 허락의 세션 거절(D656) - 위 줄을 고치지 않고 더한다(가드 이름이 든 줄의 변경은 하드 스톱 승인이다)
from backend.chat_engine import EngineError

router = APIRouter()
_log = logging.getLogger("nabla.engine")

#: 엔진의 모델 호출 입구 넷(D649 1)이 지나는 문 - `spend_gate.ENTRANCES` 의 `engine.turn` · `engine.text` 가 이 칸을 읽어 준비 상태를 잰다. 시험이 바꿔 끼운다
COST_DOOR: Any = spend_chat_engine

_AGENT = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_THREAD = chat_engine._THREAD_RE                                    # 엔진 스레드 id 의 꼴은 판정 모듈 한 곳에서 온다


def _fail(exc: EngineError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def _context(source: Any) -> tuple[Optional[str], Optional[str]]:
    """감사 줄의 (에이전트, 스레드) - 꼴이 맞는 값만 싣는다(요청의 아무 글이나 원장에 남기지 않는다)."""
    source = source if isinstance(source, dict) else {}
    agent, thread = source.get("agentId"), source.get("threadId")
    return (agent if isinstance(agent, str) and _AGENT.fullmatch(agent) else None,
            thread if isinstance(thread, str) and _THREAD.fullmatch(thread) else None)


def _on_this_computer(scope: dict[str, Any]) -> bool:
    """이 PC 의 루프백에서 곧바로 온 요청인가 - LAN · tailnet 리스너가 넘긴 요청(`ingress.is_lan` - 표식 머리 · 리스너의 출발 주소)도, 프록시 · 터널의 흔적
    (`ingress.forwarded_trace`)이 있는 요청도 아니고 서버가 본 TCP 상대가 루프백 주소다. Host · Origin 같은 머리로는 정하지 않는다(누구나 지어 붙인다)."""
    if ingress.is_lan(scope) or ingress.forwarded_trace(scope):
        return False
    try:
        return ipaddress.ip_address(ingress.peer(scope)).is_loopback
    except ValueError:
        return False


def _connection(request: Request, conn_id: str) -> dict[str, Any]:
    """엔진 라우트의 문 - 루프백 · 그 연결의 열쇠 · 살아 있는 연결 · 능력. 미들웨어의 허용표와 같은 기준을 처리기가 다시 잰다."""
    if not _on_this_computer(request.scope):
        raise EngineError(403, "loopback_only", "The chat engine control plane answers only on this computer")
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") != "connection" or auth.get("connection") != conn_id:
        raise EngineError(403, "connection_key_required", "Call the chat engine routes with this connection's own key")
    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise EngineError(404, "not_found", "Connection not found")
    if conn.get("revoked_at"):
        raise EngineError(403, "revoked", "This connection was revoked in Nabla")
    if not chat_engine._groups().capability_on(conn.get("can"), conn.get("kind"), chat_engine.CAPABILITY):
        raise EngineError(403, "not_enabled", "This connection is not allowed to use the chat engine routes")
    return conn


def _serve(request: Request, conn_id: str, route: str, work: Callable[[dict[str, Any]], Any], source: Any = None) -> Any:
    """엔진 라우트 하나 - 문을 지나 일을 하고, 성공이든 실패든 호출 줄 하나를 남긴다."""
    agent, thread = _context(source)
    status, code = 500, "internal"          # 일이 답을 돌려주기 전까지는 실패다 - 뜻밖의 예외가 500 으로 나가면서 감사에 200 으로 적히지 않는다(R1 P2)
    try:
        answer = work(_connection(request, conn_id))
        status, code = 200, None
        return team_compat.engine_response(route, answer)
    except EngineError as exc:
        status, code = exc.status, exc.code
        return _fail(exc)
    finally:
        if tasks.valid_connection_id(conn_id):
            chat_engine.audit_call(conn_id, route, status, agent=agent, thread=thread, code=code)


def _control_plane(request: Request) -> Optional[str]:
    """이 Nabla 가 이 요청을 받은 루프백 주소(설계 도구 띄우개가 되부를 곳) - 소켓의 자리(`scope["server"]`)에서 짓는다. Host 머리는 누구나 지어 붙이므로 쓰지 않는다."""
    server = request.scope.get("server")
    if not isinstance(server, (tuple, list)) or len(server) != 2 or not isinstance(server[1], int):
        return None
    host = str(server[0])
    return chat_engine._loopback_origin(f"{request.scope.get('scheme') or 'http'}://{f'[{host}]' if ':' in host else host}:{server[1]}")


# ── 엔진의 제어 평면(계약 4) ──────────────────────────────────────────────────
@router.get("/connections/{conn_id}/engine/agents")
def engine_agents(conn_id: str, request: Request):
    """4.1 - 특화 에이전트 목록(커스텀 편만, 거절된 편은 까닭과 함께). Nabla 자기 연결이 아닌 연결에는 띄우개가 있어야 하는 편이 거절된 줄이다(`connection_refusal`).
    목록을 짓기 전에 엔진이 부른 자리를 기억한다(D673 - 설계 어시스턴트의 모델 중계가 쓴다)."""
    def work(conn: dict[str, Any]) -> Any:
        chat_engine.note_caller(conn_id, _control_plane(request))
        return chat_engines.settled(lambda: chat_engine.listing(conn_id=conn_id))

    return _serve(request, conn_id, "agents", work)


@router.post("/connections/{conn_id}/engine/overlay")
def engine_overlay(conn_id: str, request: Request, body: Any = Body(None)):
    """4.2 - 특화 에이전트 세션의 오버레이(soul · 스킬 · 모델 · 강도 · 상한, 거절). 설계 어시스턴트의 세션에는 설계 도구의 stdio 서버가 더해진다(D650)."""
    def work(conn: dict[str, Any]) -> Any:
        chat_engine.note_caller(conn_id, _control_plane(request))
        return chat_engine.overlay(body, conn_id=conn_id, control_plane=_control_plane(request))

    return _serve(request, conn_id, "overlay", work, body)


@router.get("/connections/{conn_id}/engine/design/tools")
def engine_design_tools(conn_id: str, request: Request):
    """4.5 - 설계 어시스턴트의 도구 목록(플랫폼 서버와 같은 정의). 질의 `agentId`(그 어시스턴트만) · `threadId`."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "design.tools", lambda conn: chat_engine.design_tools(params), params)


@router.post("/connections/{conn_id}/engine/design/tools/{name}")
def engine_design_call(conn_id: str, name: str, request: Request, body: Any = Body(None)):
    """4.5 - 설계 도구 하나를 그 스레드의 설계 대화(`engine:<스레드>`)로 돌린다. 계획 승인은 사람의 Inbox 동작이고 도구는 대기 결과를 돌려준다(D650 · D652)."""
    return _serve(request, conn_id, chat_engine.design_route(name), lambda conn: chat_engine.design_call(name, body), body)


def _note_turn(body: Any, decision: Any) -> None:
    """허락한 차례의 시작을 끝내기 · 업데이트 앞의 물음에 남긴다(`engine_threads.note_admitted_turn`, D659 7) - 판정 뒤의 기록일 뿐이고 실패해도 판정을 바꾸지 않는다."""
    try:
        if isinstance(body, dict) and body.get("phase") == "turn.start" and isinstance(decision, dict) and decision.get("decision") == "allow":
            engine_threads.note_admitted_turn(body.get("threadId"))
            from backend import engine_usage

            engine_usage.note_effort(body.get("runId"), body.get("attemptId"), body.get("effort"))
    except Exception:  # noqa: BLE001 - 기억이 비용 문의 답을 깨지 않는다
        pass


@router.post("/connections/{conn_id}/engine/admit")
def engine_admit(conn_id: str, request: Request, body: Any = Body(None)):
    """4.3 - 비용 문(D649). 판정 줄은 서비스가 남기고, 요청이 틀려 판정까지 못 간 호출(EngineError)과 뜻밖의 예외(500 · `internal`, 예외의 글은 싣지 않는다 -
    `_serve` 와 같다)만 호출 줄을 남긴다. 판정 줄을 쓴 뒤의 예외면 두 줄이 다 남는다."""
    agent, thread = _context(body)
    try:
        conn = _connection(request, conn_id)
        if COST_DOOR is None:
            return spend_chat_engine.admit(conn, body, door_open=False)
        decision = COST_DOOR.admit(conn, body)
        _note_turn(body, decision)
        return decision
    except EngineError as exc:
        if tasks.valid_connection_id(conn_id):
            chat_engine.audit_call(conn_id, "admit", exc.status, agent=agent, thread=thread, code=exc.code)
        return _fail(exc)
    except BaseException:  # noqa: BLE001 - 뜻밖의 예외도 호출 줄 하나를 남기고 그대로 올린다(census - 전에는 줄이 없었다)
        if tasks.valid_connection_id(conn_id):
            chat_engine.audit_call(conn_id, "admit", 500, agent=agent, thread=thread, code="internal")
        raise


@router.post("/connections/{conn_id}/engine/usage")
def engine_usage_report(conn_id: str, request: Request, body: Any = Body(None)):
    """4.3b - 끝난 provider 턴 하나의 토큰 수(D671). 관측이지 입구가 아니다 - 비용 문을 지나지 않고 판정 · 청구하지 않는다.
    `providerTurnId` 로 한 번만 적는다(`backend/engine_usage.py`)."""
    from backend import engine_usage

    return _serve(request, conn_id, "usage", lambda conn: engine_usage.record(conn, body), body)


@router.post("/connections/{conn_id}/engine/memory/search")
def engine_memory_search(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "memory.search", lambda conn: chat_engine.memory_lookup(conn, body), body)


@router.post("/connections/{conn_id}/engine/memory")
def engine_memory_write(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "memory.write", lambda conn: chat_engine.memory_write(conn, body), body)


@router.get("/connections/{conn_id}/engine/memory/{memory_id}")
def engine_memory_read(conn_id: str, memory_id: str, request: Request):
    params = dict(request.query_params)
    return _serve(request, conn_id, "memory.read", lambda conn: chat_engine.memory_read(conn, memory_id, params), params)


@router.post("/connections/{conn_id}/engine/memory/{memory_id}/ask")
def engine_memory_ask(conn_id: str, memory_id: str, request: Request, body: Any = Body(None)):
    """사람이 잠근 기억을 읽게 해 달라는 그 대화의 청(D785 · D788) - 답은 지금의 상태(`waiting` · `allowed` · `refused`)다."""
    return _serve(request, conn_id, "memory.ask", lambda conn: chat_engine.memory_ask(conn, memory_id, body), body)


@router.delete("/connections/{conn_id}/engine/memory/{memory_id}")
def engine_memory_forget(conn_id: str, memory_id: str, request: Request):
    params = dict(request.query_params)
    return _serve(request, conn_id, "memory.forget", lambda conn: chat_engine.memory_forget(conn, memory_id, params), params)


@router.post("/connections/{conn_id}/engine/skills/search")
def engine_skills_search(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "skills.search", lambda conn: chat_engine.skills_search(body), body)


@router.post("/connections/{conn_id}/engine/skills")
def engine_skills_save(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "skills.save", lambda conn: chat_engine.skills_save(body), body)


@router.get("/connections/{conn_id}/engine/skills/{name}")
def engine_skills_read(conn_id: str, name: str, request: Request):
    return _serve(request, conn_id, "skills.read", lambda conn: chat_engine.skills_read(name))


@router.post("/connections/{conn_id}/engine/tools/search")
def engine_tools_search(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "tools.search", lambda conn: chat_engine.tools_search(body), body)


@router.get("/connections/{conn_id}/engine/tools/{id}")
def engine_tools_read(conn_id: str, id: str, request: Request):
    return _serve(request, conn_id, "tools.read", lambda conn: chat_engine.tools_read(id))


@router.post("/connections/{conn_id}/engine/tools")
def engine_tools_save(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "tools.save", lambda conn: chat_engine.tools_save(body), body)


@router.post("/connections/{conn_id}/engine/tools/call")
def engine_tools_call(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "tools.call", lambda conn: chat_engine.tools_call(body, conn_id=conn_id), body)


@router.post("/connections/{conn_id}/engine/inbox")
def engine_inbox(conn_id: str, request: Request, body: Any = Body(None)):
    """4.4 - Inbox 보고(`reportKey` 로 멱등)."""
    return _serve(request, conn_id, "inbox", lambda conn: chat_engine.inbox_submit(conn, body), body)


# ── 주인 라우트(계약 5 · 6) ───────────────────────────────────────────────────
def _owner(request: Request) -> None:
    """이 PC 주인의 자격(토큰 · 브라우저 세션 · D180 tailnet 신원)만 - 연결 열쇠 · 기억 열쇠 · 계정 세션은 이 문을 쓰지 않는다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in ("session", "token", "tailnet"):
        raise EngineError(403, "owner_only", "Only this computer's owner can use the chat engine settings")


@router.get("/engine/status")
def engine_status(request: Request):
    """`{configured, webOrigin, serverOrigin, reachable, version}` - 엔진 서버의 생존 확인은 2초다. 화면은 출처를 이 답에서 읽는다(빌드에 굽지 않는다)."""
    try:
        _owner(request)
    except EngineError as exc:
        return _fail(exc)
    return chat_engine.status()


@router.post("/engine/embed")
def engine_embed(request: Request, body: Any = Body(None)):
    """Chat 탭의 일회용 로그인 주소(계약 6) - 브라우저 세션만이고 이 PC 의 루프백, 또는 원격 Chat(D667)의 판정을 지난 주인의 tailnet 기기다.
    엔진의 embed 비밀은 응답에 싣지 않는다. 몸 `{threadId?}` 를 주면 그 스레드로 바로 여는 주소다(Tasks · Inbox 의 `Open in Chat`, D651 3단계). 빈 몸은 엔진의
    첫 화면이다. 몸 `{page}` 는 Settings 칸이 틀에 넣는 엔진 설정 페이지 하나다(D670) - 원격 기기의 요청은 Chat 탭과 똑같은 원격 판정을 지난다. 몸 `{engine}` 은
    Agent Hub 가 틀에 담는 엔진의 설정 화면(D672, 계약 6c)이고 이 PC 에서만 연다. 세 칸은 함께 오지 않는다(계약 6). 원격 판정에 걸린 요청은 지금과 같은 403 `loopback_only` 이고 까닭 낱말은 로그에만 남는다. 원격 발급은 감사 한 줄을 남긴다(로그인 · 주소 없이)."""
    require_session(request, "Open the chat from the Nabla app on this computer")
    try:
        # Agent Hub 의 엔진 설정 화면(`{engine}`, D672 · 계약 6c)은 이 PC 에서만 연다 - 원격 Chat(D667)은 대화의 길이고 엔진의 실행 설정까지 넓히지 않는다
        engine = chat_engine.embed_engine(body)
        if _on_this_computer(request.scope):
            if engine is not None:
                return chat_engine.embed_url(engine=engine)
            thread, page = chat_engine.embed_request(body)
            return chat_engine.embed_url(thread, page=page)
        if engine is not None:
            raise EngineError(403, "loopback_only", "Set up agents for Chat from the Nabla app on this computer")
        remote, reason = chat_engine_remote.remote_embed_origin(request)
        if remote is None:
            _log.info("Remote Chat refused (%s)", reason)
            raise EngineError(403, "loopback_only", "Open the chat from the Nabla app on this computer")
        thread, page = chat_engine.embed_request(body)
        result = chat_engine.embed_url(thread, remote=True, page=page)
        chat_engine_remote.audit_grant(thread is not None, page=page)   # 어느 설정 페이지의 표였는가도 적는다(D670 결정 11)
        return result
    except EngineError as exc:
        return _fail(exc)


@router.get("/engine/agents")
def engine_owner_agents(request: Request):
    """Agent Hub 의 목록 - 계약 4.1 과 같은 줄에 `eligibility`(엔진에서 돌 수 있는가 · 지금 선택기에 있는가 · 까닭)를 더한다."""
    try:
        _owner(request)
    except EngineError as exc:
        return _fail(exc)
    return chat_engine.owner_listing()


def _require_studio_session(request: Request, body: Any) -> None:
    """빌더와 Hub가 공유하는 새 필드는 승인 정책이 꺼져도 브라우저 세션에서만 쓴다."""
    fields = {"library", "newSkills", "newTools", "studioTools", "studioToolIds", "tools", "profileIcon", "profileColor", "profileHead"}
    if isinstance(body, dict) and not fields.isdisjoint(body):
        require_session(request)


@router.put("/engine/agents/{agent_id}")
def engine_agent_switches(agent_id: str, request: Request, body: Any = Body(None)):
    """"Use in chat" 스위치 `{enabled}`, 이 PC 의 모델로 도는 편의 모델 `{localModel}`, 붙은 도구 `{tools}`(D768) - 사람의 문(`require_human`)을 먼저 지난다."""
    require_human(request)
    _require_studio_session(request, body)
    try:
        saved = chat_engine.set_switches(agent_id, body)
    except EngineError as exc:
        return _fail(exc)
    chat_engines.tell_engine()
    return saved


@router.post("/engine/capability-suggestions")
def engine_capability_decision(request: Request, body: Any = Body(None)):
    """카드 답은 엔진 연결이나 모델이 대신 보낼 수 없다."""
    require_session(request)
    require_human(request)
    from backend import capability_suggestions

    try:
        result = capability_suggestions.decide(body)
        if body.get("type") == "agent_changes" and body.get("action") == "accept" and result["status"] == "applied":
            chat_engines.tell_engine()
        return result
    except EngineError as exc:
        return _fail(exc)


@router.post("/engine/agents", status_code=201)
def engine_agent_create(request: Request, body: Any = Body(None)):
    """Agent Hub 에서 특화 에이전트 만들기 - v1 커스텀 로스터 편 + soul 파일 + 이 PC 의 설정(켜짐). 사람의 문(`require_human`)을 먼저 지난다."""
    require_human(request)
    _require_studio_session(request, body)
    try:
        saved = chat_engine.create_agent(body)
    except EngineError as exc:
        return _fail(exc)
    chat_engines.tell_engine()
    return saved


# ── 팀 실행 요청(계약 4.6, D655) ──────────────────────────────────────────
# 엔진의 에이전트가 사람이 엔진 연결에 허락한 팀(`allow.teams`)의 실행을 청하고, 그 요청과 run 을 읽고 멈춘다. 요청은 D472 의 실행 요청 Task 이고
# (`tasks.TaskService.request_run`) 사람이 Inbox 에서 브라우저 세션으로 승인해야만 run 이 생긴다 - 이 길은 run 을 시작하지 않는다. 판정과 꼴은 `backend/chat_engine_teams.py` 다.
# 문 · 감사는 위의 엔진 라우트와 같다(루프백 · 그 연결의 열쇠 · 능력 `chat_engine`, 호출마다 `engine.call` 한 줄). 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다)
STOP_WAIT = 2.0          # 멈춤을 건 뒤 run 이 실제로 멈추기를 기다리는 상한(초) - 엔진의 호출 상한(계약 4 의 5초) 안이다


def _tasks_service(request: Request) -> Any:
    """같은 앱의 Task 서비스(`tasks_api.make_router` 가 실행 관리자에 단다) - Inbox 의 승인 · 보드와 같은 서비스여야 Task 마다의 잠금이 하나다."""
    service = getattr(getattr(request.app.state, "manager", None), "task_service", None)
    if service is None:
        raise EngineError(503, "unavailable", "Nabla's run service is not ready")
    return service


async def _serve_teams(request: Request, conn_id: str, route: str, work: Callable[[dict[str, Any]], Awaitable[Any]],
                        source: Any = None) -> Any:
    """`_serve` 의 비동기 판 - 팀 길은 Task 서비스(비동기)를 부른다. 문을 지나 일을 하고, 성공이든 실패든 호출 줄 하나를 남긴다. Task 판정의 거절은 계약 4 의 오류로 옮긴다."""
    from backend import repository_edit, team_drafts

    agent, thread = _context(source)
    status, code = 500, "internal"          # `_serve` 와 같다 - 답을 돌려주기 전까지는 실패다(R1 P2)
    try:
        try:
            conn = await asyncio.to_thread(_connection, request, conn_id)
            answer = await work(conn)
            answer = team_compat.engine_response(route, answer)
            status, code = 200, None
            return answer
        except tasks.TaskError as exc:
            raise chat_engine_teams.engine_error(exc) from None
        except repository_edit.DocumentConflict as exc:
            raise EngineError(409, "conflict", str(exc) or "The team changed while Nabla read it. Try again") from None
        except TimeoutError:
            raise EngineError(409, "busy", team_drafts.BUSY) from None
    except EngineError as exc:
        status, code = exc.status, exc.code
        return _fail(exc)
    finally:
        if tasks.valid_connection_id(conn_id):
            chat_engine.audit_call(conn_id, route, status, agent=agent, thread=thread, code=code)


async def _run_answer(request: Request, conn_id: str, task: dict[str, Any], run_id: str) -> dict[str, Any]:
    """`GET /runs/{runId}` 의 답 - Task 를 run 에 맞춰 다시 적은 뒤(만료 · 결과 따라 적기), 도는 run 은 러너의 노드 상태(이 루프 스레드에서 읽는다)로, 끝난 run 은 run.json 으로 짓는다.
    대화에서 시작한 스웜(`chat_engine_teams.chat_run`)은 청한 Task 가 없어 맞출 것이 없다."""
    if "id" in task:
        task = await _tasks_service(request).get(task["id"], connection=conn_id)
    manager = request.app.state.manager
    live = chat_engine_teams.live_nodes(manager.handles, run_id)
    doc = None
    if live is None:
        doc = await asyncio.to_thread(storage.get_run, run_id)
        handle = manager.handles.get(run_id)
        if doc is None and handle is not None and isinstance(handle.result, dict):
            doc = handle.result
    return chat_engine_teams.run_view(task, run_id, live=live, doc=doc, swarms=await swarm_api.documents(manager, run_id))


def _legacy_engine(request: Request, response: Response, result: Any) -> Any:
    """엔진 고정판의 주소와 응답 이름을 유지한다. 권한 확인과 실행은 정식 라우트 한 곳에서 한다."""
    from urllib.parse import quote

    # FastAPI 버전에 따라 라우터의 /api 접두어는 scope의 경로에서 빠진다.
    template = "/api" + request.scope["route"].path.removeprefix("/api")
    successor = team_compat.REST_ROUTE_ALIASES[template]
    params = team_compat.upgrade_id_key(request.path_params)
    headers = team_compat.deprecation_headers(quote(successor.format(**params), safe="/"))
    team_compat.warn_once(template, successor)
    if isinstance(result, Response):
        result.headers.update(headers)
        return result
    response.headers.update(headers)
    return team_compat.legacy_response(result)


@router.get("/connections/{conn_id}/engine/squads", deprecated=True)
async def legacy_engine_teams(conn_id: str, request: Request, response: Response):
    return _legacy_engine(request, response, await engine_teams(conn_id, request))


@router.post("/connections/{conn_id}/engine/squads/{squad_id}/run-requests", deprecated=True)
async def legacy_engine_team_run_request(conn_id: str, squad_id: str, request: Request, response: Response, body: Any = Body(None)):
    return _legacy_engine(request, response, await engine_team_run_request(conn_id, squad_id, request, body))


@router.get("/connections/{conn_id}/engine/teams")
async def engine_teams(conn_id: str, request: Request):
    """4.6 - 사람이 엔진 연결에 허락한 팀 `{teams: [{id, name, description, agents, nodes}]}`."""
    async def work(conn: dict[str, Any]) -> Any:
        return await asyncio.to_thread(chat_engine_teams.list_teams, conn)

    return await _serve_teams(request, conn_id, "teams", work)


@router.post("/connections/{conn_id}/engine/teams/{team_id}/run-requests")
async def engine_team_run_request(conn_id: str, team_id: str, request: Request, body: Any = Body(None)):
    """4.6 - 실행 요청 `{threadId, agentId, query, workspace, permission}` → `{requestId, status: "pending_approval", approveIn: "Nabla Inbox"}`. Task 하나를 사람의 승인 대기로 쓸 뿐
    run 을 만들지 않는다(D472) - Inbox 에 실행 요청 카드로 서고 브라우저 세션의 승인만 시작한다."""
    async def work(conn: dict[str, Any]) -> Any:
        payload, requester = await asyncio.to_thread(chat_engine_teams.parse_request, conn, team_id, body)
        task = await _tasks_service(request).request_run(conn_id, team_id, payload, requester=requester)
        return chat_engine_teams.receipt(task)

    return await _serve_teams(request, conn_id, "teams.run_request", work, body)


@router.get("/connections/{conn_id}/engine/run-requests/{request_id}")
async def engine_run_request(conn_id: str, request_id: str, request: Request):
    """4.6 - 요청 하나의 결정 `{requestId, teamId, status, runId, reason}`. 질의 `threadId` · `agentId` 가 부른 쪽이고, 그 에이전트가 낸 엔진의 요청만 닿는다(아니면 404)."""
    params = dict(request.query_params)

    async def work(conn: dict[str, Any]) -> Any:
        who = await asyncio.to_thread(chat_engine_teams.caller, params)
        task = await asyncio.to_thread(chat_engine_teams.find_request, conn_id, request_id, who.who)
        task = await _tasks_service(request).get(task["id"], connection=conn_id)
        return chat_engine_teams.request_status(task)

    return await _serve_teams(request, conn_id, "run_requests.read", work, params)


async def _stop_chat_run(request: Request, conn_id: str, who: chat_engine_teams.Caller, run_id: str) -> None:
    """대화에서 시작한 스웜을 카드의 Stop 과 같은 길(`Launchers.stop`)로 멈추고 `STOP_WAIT` 초까지 기다린다. 이미 끝났으면 아무것도 하지 않는다."""
    manager = request.app.state.manager
    handle = manager.handles.get(run_id)
    if handle is None or manager.launchers.stop(run_id).get("already_done"):
        return
    audit.record("run_stop_requested", "Run stop requested by the chat engine", run_id=run_id, connection=conn_id,
                 actor={"type": "connection", "id": conn_id}, detail={"agent": who.who, "threadId": who.thread})
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(handle.done.wait(), STOP_WAIT)


@router.get("/connections/{conn_id}/engine/runs/{run_id}")
async def engine_run(conn_id: str, run_id: str, request: Request):
    """4.6 - run 하나 `{runId, teamId, status, startedAt, finishedAt, nodes, output, problems}`(상태 낱말은 불변식 6 의 어휘). 그 에이전트의 엔진 요청이 만든 run 과 부른 대화의
    카드에서 시작한 스웜(D808)만 닿는다. 스웜을 이어 했으면 지금의 run 으로 답한다."""
    params = dict(request.query_params)

    async def work(conn: dict[str, Any]) -> Any:
        who = await asyncio.to_thread(chat_engine_teams.caller, params)
        mine = await asyncio.to_thread(chat_swarms.find, who.thread, run_id)
        if mine is not None:
            return await _run_answer(request, conn_id, chat_engine_teams.chat_run(mine), mine["run_id"])
        task = await asyncio.to_thread(chat_engine_teams.find_run, conn_id, run_id, who.who)
        return await _run_answer(request, conn_id, task, run_id)

    return await _serve_teams(request, conn_id, "runs.read", work, params)


@router.post("/connections/{conn_id}/engine/runs/{run_id}/cancel")
async def engine_run_cancel(conn_id: str, run_id: str, request: Request, body: Any = Body(None)):
    """4.6 - 멈춤 `{threadId, agentId}` → `{ok: true, status}`. 그 요청의 마지막 run 이 돌고 있으면 기존 정지 길(`TaskService.stop`)로 멈추고 `STOP_WAIT` 초까지 기다린 뒤의 낱말을
    돌려준다(아직 멈추는 중이면 `running`). 이미 끝난 run 은 그 끝의 낱말 그대로다. 그 에이전트의 엔진 요청이 만든 run 과 부른 대화의 카드에서 시작한 스웜(D808)만 닿는다."""
    async def work(conn: dict[str, Any]) -> Any:
        who = await asyncio.to_thread(chat_engine_teams.caller, body)
        mine = await asyncio.to_thread(chat_swarms.find, who.thread, run_id)
        if mine is not None:
            await _stop_chat_run(request, conn_id, who, mine["run_id"])
            view = await _run_answer(request, conn_id, chat_engine_teams.chat_run(mine), mine["run_id"])
            return {"ok": True, "status": view["status"]}
        task = await asyncio.to_thread(chat_engine_teams.find_run, conn_id, run_id, who.who)
        if chat_engine_teams.latest_run_id(task) == run_id:
            stopped = await _tasks_service(request).stop(task["id"], connection=conn_id)
            if stopped.get("action") == "stop_requested":
                audit.record("run_stop_requested", "Run stop requested by the chat engine", run_id=run_id, task_id=task["id"], connection=conn_id,
                             actor={"type": "connection", "id": conn_id}, detail={"agent": who.who, "threadId": who.thread})
                handle = request.app.state.manager.handles.get(run_id)
                if handle is not None:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(handle.done.wait(), STOP_WAIT)
        view = await _run_answer(request, conn_id, task, run_id)
        return {"ok": True, "status": view["status"]}

    return await _serve_teams(request, conn_id, "runs.cancel", work, body)


# ── 엔진에 허락할 팀과 상한(사람의 쪽, D656) ─────────────────────────────────
# 엔진에 보일 팀(`allow.teams`)와 엔진의 팀 실행 요청의 상한(`allow.max_permission` · `allow.workspace_roots`)을 사람이 정하는 주인 라우트 - Agent Hub › Agent Teams 와
# `nabla engine teams` 가 부른다. 읽기는 이 PC 주인의 자격(`_owner`), 쓰기는 사람 확인 문(`require_human` - 정책이 켜지면 브라우저 세션)이다. 쓰기는 연결 저장의 길
# (`tasks.edit_connection` → `tasks.put_connection`)의 검증 · 잠금 · 감사(`connection_saved`)를 그대로 지난다. 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다)
def _owner_write(proof: dict, work: Callable[[bool], Any]) -> Any:
    """사람의 쓰기 하나 - 세션 전용의 거절은 연결 저장 라우트처럼 `needs: session` 403 이고, 그 밖의 거절은 계약 4절의 오류 꼴이다."""
    try:
        return work(proof.get("by") == "session")
    except tasks.SessionOnly as exc:
        raise HumanRequired(403, "session", str(exc)) from None
    except EngineError as exc:
        return _fail(exc)


@router.get("/engine/squads", deprecated=True)
def legacy_engine_owner_teams(request: Request, response: Response):
    return _legacy_engine(request, response, engine_owner_teams(request))


@router.put("/engine/squads/{squad_id}", deprecated=True)
def legacy_engine_owner_team(squad_id: str, request: Request, response: Response, body: Any = Body(None)):
    proof = require_human(request)
    result = _owner_write(proof, lambda session: chat_engine_teams.set_allowed(squad_id, body, session=session))
    return _legacy_engine(request, response, result)


@router.put("/engine/squad-limits", deprecated=True)
def legacy_engine_owner_team_limits(request: Request, response: Response, body: Any = Body(None)):
    proof = require_human(request)
    result = _owner_write(proof, lambda session: chat_engine_teams.set_limits(body, session=session))
    return _legacy_engine(request, response, result)


@router.get("/engine/teams")
def engine_owner_teams(request: Request):
    """저장된 팀마다 `{id, name, allowed, saved}` 와 엔진 연결의 `max_permission` · `workspace_roots` - 엔진이 구성되지 않았으면(연결이 없다) 409 다."""
    try:
        _owner(request)
        return chat_engine_teams.access_view()
    except EngineError as exc:
        return _fail(exc)


@router.put("/engine/teams/{team_id}")
def engine_owner_team(team_id: str, request: Request, body: Any = Body(None)):
    """`{allowed}` - 그 팀을 엔진에 보이게 하거나 거둔다. 사람의 문(`require_human`)을 먼저 지난다. 답은 GET 과 같은 꼴이다."""
    proof = require_human(request)
    return _owner_write(proof, lambda session: chat_engine_teams.set_allowed(team_id, body, session=session))


@router.put("/engine/team-limits")
def engine_owner_team_limits(request: Request, body: Any = Body(None)):
    """`{max_permission?, workspace_roots?}` - 엔진의 팀 실행 요청이 청할 수 있는 가장 넓은 권한(plan · edits)과 작업 폴더 뿌리. 사람의 문을 먼저 지난다. 답은 GET 과 같은 꼴이다."""
    proof = require_human(request)
    return _owner_write(proof, lambda session: chat_engine_teams.set_limits(body, session=session))


# ── 데스크톱의 다시 열기(D659) ──────────────────────────────────────────────────
# 데스크톱 앱에는 `nabla` CLI 가 PATH 에 없고 Settings › Connection keys 는 열쇠 발급 · `chat_engine` 능력 스위치를 두지 않는다. 그래서 감독(관리 모드)이 사람의 멈춤 스위치
# (끈 능력 `engine_disabled` · 거둔 열쇠 `engine_key_revoked`)에 막혀 `refused` 로 섰을 때 그것을 푸는 길이 이 라우트다 - Chat 탭의 `Turn the chat engine back on`.
# 본문 `{repair: true}`(기본)는 `nabla engine setup` 과 같은 `chat_engine.setup(repair=True)` 를 부르고(능력을 다시 켜면 감사 줄은 `REENABLED`) 감독에게 다시 시도를
# 청한다. `{repair: false}` 는 아무것도 다시 열지 않고 다시 시도만 청한다 - `failed` 와 그 밖의 `refused` 칸의 Retry 다(감독은 띄울 때마다 `setup(repair=False)` 를 돌므로
# 그새 사람이 끈 능력 · 거둔 열쇠는 그대로 거절로 선다). 사람 확인 문(`require_human`)에 더해 승인 정책과 상관없이 브라우저 세션만이고 이 PC 의 루프백만이다 - 끄기 ·
# 거두기는 사람의 멈춤 스위치라(D655 2) 토큰을 들고 부르는 요청은 다시 열지 못한다. 옆길도 같은 규칙이다(2026-11-20, PR #663 보안 검토 P2-1): 연결 저장
# (`PUT /api/connections/{id}`)으로 `chat_engine` 을 켜는 것은 `tasks.SESSION_ONLY_CAPABILITIES` 이고, 엔진에 묶인 연결의 열쇠 발급 · 회전(`POST /api/connections/{id}/key*`)은
# `connection_keys.engine_bound` 로 세션만이다 - 둘 다 정책과 상관없고 끄기 · 거두기는 누구든 된다. 남는 길은 사람의 길이다: `nabla engine setup`(데이터 뿌리의 파일을 쓰는
# 사람)과 이 라우트. 이것은 경계가 아니라 실수 막이다 - 같은 OS 계정의 프로세스는 `POST /api/auth/login`(또는 `nabla token --url`)으로 토큰을 세션으로 바꿔 이 문들을 지날 수
# 있고, CLI 를 직접 돌리거나 파일을 손으로 고칠 수도 있다. 막는 것은 정직한 에이전트가 우연히 · 프롬프트 주입으로 다시 여는 것이고, 일부러 하는 여러 단계 공격은 막지 못한다
# (D163 · D201 의 한계). 관리 모드의 길이다(계약 5절) - 엔진을 스스로 띄우지 않는 판
# (개발 · 상주)은 409 `not_managed` 이고 거기서 다시 여는 길은 `nabla engine setup` 이다. 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다)
SETUP_SESSION_ONLY = "Turn the chat engine back on from the Nabla app on this computer"
SETUP_AUDIT = "engine.setup"         # 다시 열기 · 다시 시도의 감사 줄 - 무엇을 청했고 무엇이 바뀌었고 감독이 다시 시도하는가(값은 싣지 않는다)


def _repair_wanted(body: Any) -> bool:
    """본문 `{repair?: boolean}` - 본문이 없으면 다시 열기(참, `nabla engine setup` 과 같다). 그 밖의 꼴은 400 이다."""
    if body is None:
        return True
    if not isinstance(body, dict) or set(body) - {"repair"} or not isinstance(body.get("repair", True), bool):
        raise EngineError(400, "invalid_request", "Send repair as true or false")
    return body.get("repair", True)


@router.post("/engine/setup")
def engine_setup(request: Request, body: Any = Body(None)):
    """다시 열기 · 다시 시도 → `{ok, repaired, changed, restarted}`. `changed` 는 `setup` 이 바꾼 것(`connection` · `capability` · `key` · `embed_secret`)이고
    `restarted` 는 감독이 멈춘 상태(`refused` · `failed`)에서 다시 시도를 받았는가다(셸이 관리 모드를 켰지만 감독이 아직 없거나 엔진이 돌면 거짓이다)."""
    require_session(request, SETUP_SESSION_ONLY)
    proof = require_human(request)
    try:
        if not _on_this_computer(request.scope):
            raise EngineError(403, "loopback_only", SETUP_SESSION_ONLY)
        repair = _repair_wanted(body)
        if chat_engine_supervisor.view() is None:
            raise EngineError(409, "not_managed", "This Nabla does not start the chat engine itself",
                              "To set the chat engine up again, run nabla engine setup on this computer")
        changed: list[str] = []
        if repair:
            try:
                done = chat_engine.setup(repair=True, server=_control_plane(request) or chat_engine.DEFAULT_CONTROL_PLANE)
            except tasks.TaskError as exc:
                status = int(getattr(exc, "status", 400) or 400)
                raise EngineError(status, "conflict" if status == 409 else "invalid_request",
                                  str(exc) or "Nabla could not set up the chat engine connection") from None
            changed = list(done["changed"])
        supervisor = chat_engine_supervisor.current()
        restarted = bool(supervisor is not None and supervisor.request_restart())
    except EngineError as exc:
        return _fail(exc)
    audit.record(SETUP_AUDIT, "Chat engine turned back on" if repair else "Chat engine asked to start again", actor=audit.actor(proof),
                 connection=chat_engine.CONNECTION_ID, detail={"repair": repair, "changed": changed, "restarted": restarted})
    return {"ok": True, "repaired": repair, "changed": changed, "restarted": restarted}


# ── 앱 중계(계약 4.2 의 Apps relay, D661 2) ─────────────────────────────────────
# 켜지고 연결된 앱이 있는 특화 에이전트의 세션이 띄운 중계(`backend/mcp/engine_launch.py --server apps`)가 그 연결의 열쇠로 부른다 - 엔진 자신은 부르지 않는다. 그 뒤에서
# Nabla 가 그 에이전트의 앱 다리를 (연결, 에이전트, 스레드)마다 돌린다(`backend/chat_engine_apps.py` - 토큰은 다리가 이쪽 키링에서 읽는다). 문 · 감사는 위의 엔진 라우트와 같다
# (루프백 · 그 연결의 열쇠 · 능력 `chat_engine`, 호출마다 `engine.call` 한 줄 - 앱 호출의 결과 코드는 다리의 `apps.call` 줄이 따로 남긴다). 처리기가 그 에이전트가 엔진에서
# 돌 수 있는지와 그 오버레이가 중계를 실어 준 스레드인지를 더 잰다. 동기 처리기라 다리를 기다리는 동안 이벤트 루프를 막지 않는다(스레드 풀).
# 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다)
@router.get("/connections/{conn_id}/engine/apps/tools")
def engine_apps_tools(conn_id: str, request: Request):
    """그 에이전트 · 그 스레드의 앱 도구 목록 `{tools: [{name, description, inputSchema}]}`. 질의 `agentId` · `threadId`."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "apps.tools", lambda conn: chat_engine_apps.tools(params, connection=conn_id), params)


@router.post("/connections/{conn_id}/engine/apps/tools/{name}")
def engine_apps_call(conn_id: str, name: str, request: Request, body: Any = Body(None)):
    """앱 도구 하나 `{threadId, agentId, arguments}` → MCP 의 `tools/call` 결과. 다리의 거절은 `isError` 결과다."""
    return _serve(request, conn_id, chat_engine_apps.call_route(name), lambda conn: chat_engine_apps.call(name, body, connection=conn_id), body)


# ── Chat 에 쓸 엔진(계약 4.8 · 6c, D672) ────────────────────────────────────────
# Agent Hub 가 엔진마다의 `Use in Chat` 을 쥔다. 엔진(포크의 `NablaEngineRegistry`)이 그 연결의 열쇠로 목록을 읽어 provider instance 를 켜고 끄며 둘째 계정의 `hub-*`
# instance 를 짓는다. 판정 · 저장은 `backend/chat_engines.py` 다. 엔진의 길은 위의 엔진 라우트와 같은 문 · 감사(호출마다 `engine.call` 한 줄 - 엔진 목록의 `message` 는
# 싣지 않는다)이고, 사람의 쪽은 읽기가 이 PC 주인의 자격, 쓰기가 사람 확인 문이다. 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다)
@router.get("/connections/{conn_id}/engine/engines")
def engine_engines(conn_id: str, request: Request):
    """4.8 - `{revision, engines: [{instanceId, driver, displayName, homePath, enabled, account}], keepAwake}`."""
    def work(conn: dict[str, Any]) -> Any:
        return chat_engines.settled(chat_engines.control_listing)

    return _serve(request, conn_id, "engines", work)


@router.get("/engine/engines")
def engine_owner_engines(request: Request):
    """Agent Hub 의 엔진 목록 - Nabla 의 스위치와 엔진이 알린 instance 의 상태(설치 · 로그인 · 도는 턴), 로스터 에이전트마다의 엔진 칸. 계정 폴더 경로는 없다."""
    try:
        _owner(request)
    except EngineError as exc:
        return _fail(exc)
    return chat_engines.owner_listing()


@router.put("/engine/engines/{instance_id}")
def engine_owner_engine_switch(instance_id: str, request: Request, body: Any = Body(None)):
    """`Use in Chat` `{enabled}` - 사람의 문(`require_human`)을 먼저 지난다. 답은 GET 과 같은 꼴이다."""
    require_human(request)
    try:
        listing = chat_engines.set_switch(instance_id, body)
    except EngineError as exc:
        return _fail(exc)
    chat_engines.tell_engine()
    return listing


@router.put("/engine/keep-awake")
def engine_owner_keep_awake(request: Request, body: Any = Body(None)):
    """Power 스위치를 엔진에 비춘다 `{enabled}` → `{keepAwake}` - 데스크톱 셸이 쥔 값이고 화면이 그 값을 받을 때 부른다. 사람의 문을 먼저 지난다."""
    require_human(request)
    try:
        return chat_engines.set_keep_awake(body)
    except EngineError as exc:
        return _fail(exc)


# ── Nabla 플랫폼 읽기 전용 제어 평면 확장(Core Memory · Evals · Routines · Tasks · Spend · Runs · Apps) ──
# 엔진의 특화 도구(`nabla_memory_core` · `nabla_evals_*` · `nabla_routines_list` · `nabla_routine_proposals` ·
# `nabla_tasks_list` · `nabla_spend_status` · `nabla_runs_list` · `nabla_apps_list`)가 같은 연결 열쇠 · 루프백 문으로
# 부르는 읽기 전용 길이다. 이 절은 기존 라우트 뒤에만 더한다(라우트 골든은 뒤에 더하기만 한다).
@router.get("/connections/{conn_id}/engine/memory-core")
def engine_memory_core(conn_id: str, request: Request):
    """호출자의 Core Memory 블록 읽기."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "memory.core", lambda conn: chat_engine.memory_core(conn, params), params)


@router.post("/connections/{conn_id}/engine/evals/search")
def engine_evals_search(conn_id: str, request: Request, body: Any = Body(None)):
    """Studio 도서관의 완성된 Eval 검색."""
    return _serve(request, conn_id, "evals.search", lambda conn: chat_engine.evals_search(body), body)


@router.get("/connections/{conn_id}/engine/evals/{eval_id}")
def engine_evals_read(conn_id: str, eval_id: str, request: Request):
    """완성된 Eval 정의 하나 읽기."""
    return _serve(request, conn_id, "evals.read", lambda conn: chat_engine.evals_read(eval_id))


@router.get("/connections/{conn_id}/engine/routines")
def engine_routines_list(conn_id: str, request: Request):
    """등록된 Nabla Routine 목록과 최신 상태 요약."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "routines.list", lambda conn: chat_engine.routines_list(params))


@router.get("/connections/{conn_id}/engine/routines/proposals")
def engine_routine_proposals(conn_id: str, request: Request):
    """Agent Team Routine 제안 · 하드 스톱 대기열 읽기(승인은 사람의 Routines 화면만 한다)."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "routines.proposals", lambda conn: chat_engine.routine_proposals(params))


@router.get("/connections/{conn_id}/engine/tasks")
def engine_tasks_list(conn_id: str, request: Request):
    """Nabla Tasks 보드 읽기 전용 요약."""
    params = dict(request.query_params)
    manager = getattr(request.app.state, "manager", None)
    return _serve(request, conn_id, "tasks.list", lambda conn: chat_engine.tasks_list(params, manager=manager), params)


@router.get("/connections/{conn_id}/engine/spend")
def engine_spend_status(conn_id: str, request: Request):
    """오늘의 종량 비용 장부 · 상한 · 열린 비용 승인 건수 요약."""
    return _serve(request, conn_id, "spend.status", lambda conn: chat_engine.spend_status())


@router.get("/connections/{conn_id}/engine/runs")
async def engine_runs_list(conn_id: str, request: Request):
    """호출자가 엔진에서 낸 최근 팀 실행 요청 · run 목록."""
    params = dict(request.query_params)

    async def work(conn: dict[str, Any]) -> Any:
        return await asyncio.to_thread(chat_engine_teams.list_runs, conn_id, params)

    return await _serve_teams(request, conn_id, "runs.list", work, params)


@router.get("/connections/{conn_id}/engine/apps")
def engine_apps_list(conn_id: str, request: Request):
    """공식 Nabla Apps 카탈로그와 연결 메타데이터(비밀 · 키링 접근 없음)."""
    params = dict(request.query_params)
    return _serve(request, conn_id, "apps.list", lambda conn: chat_engine.apps_list(params), params)


# ── 에이전트 Routine 만들기 · 고치기 · 읽기(계약 4.10 확장) ────────────────────────────
# 채팅 에이전트 · 외부 MCP 클라이언트가 Nabla Routine 을 직접 등록 · 수정해 Routines 탭에 띄운다.
# 새 Routine 은 언제나 꺼진 채(`enabled: false`) 저장되며 켜기 · 삭제는 사람의 Routines 화면(`require_human`)이다.
# 기존 라우트 뒤에만 더한다(`/routines/proposals` 뒤에 `{routine_id}` 가 서서 고정 경로가 먼저 맞는다).
@router.get("/connections/{conn_id}/engine/routines/{routine_id}")
def engine_routine_read(conn_id: str, routine_id: str, request: Request):
    """등록된 Nabla Routine 하나의 전체 정의와 상태 읽기."""
    return _serve(request, conn_id, "routines.read", lambda conn: chat_engine.routine_read(routine_id))


@router.post("/connections/{conn_id}/engine/routines")
def engine_routine_create(conn_id: str, request: Request, body: Any = Body(None)):
    """새 Nabla Routine 을 꺼진 채 저장하거나 설정 승인을 청한다."""
    return _serve(request, conn_id, "routines.create", lambda conn: chat_engine.routine_create(conn, body), body)


@router.put("/connections/{conn_id}/engine/routines/{routine_id}")
def engine_routine_update(conn_id: str, routine_id: str, request: Request, body: Any = Body(None)):
    """기존 Nabla Routine 을 부분 수정하거나 설정 승인을 청한다."""
    return _serve(request, conn_id, "routines.update", lambda conn: chat_engine.routine_update(conn, routine_id, body), body)


@router.post("/connections/{conn_id}/engine/memory/capture")
def engine_memory_capture(conn_id: str, request: Request, body: Any = Body(None)):
    """끝난 Chat 실질 작업 턴의 결정론적 에피소드 자동 저장(D717 의 Chat 확장)."""
    return _serve(request, conn_id, "memory.capture", lambda conn: chat_engine.memory_capture(conn, body), body)


@router.post("/connections/{conn_id}/engine/memory/start")
def engine_memory_start(conn_id: str, request: Request, body: Any = Body(None)):
    """새 대화가 처음에 듣는 말(D794, 계약 4.13) - 기억의 글 없이 무엇이 있는지만, 그리고 앞 대화를 이어도 되는지."""
    from backend import chat_engine_start

    return _serve(request, conn_id, "memory.start", lambda conn: chat_engine_start.begin(conn, body), body)


# ── 내부 일반 코딩 스레드 Nabla Network 메시징 (계약 4.11) ─────────────────────────────
# 로컬 채팅 엔진의 일반 코딩 스레드(Claude · Codex · Antigravity · 특화 에이전트)가 다른 코딩 스레드(`thread:<id>`) ·
# 주인의 개인 에이전트(`pa:<id>` · Claude Duet · dot · Grok Bot · Muse) · 봇 대화(`chat:<sid>`)와 메시지를 주고받는다.
# 문은 위의 엔진 라우트와 같다(루프백 · 그 연결의 열쇠 · 능력 `chat_engine`). 기존 라우트 뒤에만 더한다.
_ENGINE_NET_FLOOR = 1.0


def _engine_net_error(exc: tasks.TaskError) -> EngineError:
    status = int(getattr(exc, "status", 400) or 400)
    code = "conflict" if status == 409 else ("forbidden" if status == 403 else ("not_found" if status == 404 else "invalid_request"))
    return EngineError(status, code, str(exc) or "Nabla network request failed")


def _engine_thread_id(source: Any) -> str:
    tid = source.get("threadId") if isinstance(source, dict) else None
    if not isinstance(tid, str) or not _THREAD.fullmatch(tid):
        raise EngineError(400, "invalid_request", "threadId must be a valid engine thread id")
    return tid


@router.get("/connections/{conn_id}/engine/network/team")
def engine_network_team(conn_id: str, request: Request):
    """코딩 스레드가 메시지를 보낼 수 있는 대상 목록(`thread:` · `pa:` · `chat:`)."""
    params = dict(request.query_params)

    def work(_conn: dict[str, Any]) -> Any:
        from backend import network_mail

        tid = _engine_thread_id(params)
        try:
            return network_mail.engine_team(
                tid,
                at_home=chat_engine._at_home(_conn, tid),
                agent_id=params.get("agentId"),
                title=params.get("threadTitle"),
                filter_text=params.get("filter"),
            )
        except tasks.TaskError as exc:
            raise _engine_net_error(exc) from None

    return _serve(request, conn_id, "network.team", work, params)


@router.post("/connections/{conn_id}/engine/network/messages")
def engine_network_send(conn_id: str, request: Request, body: Any = Body(None)):
    """코딩 스레드에서 다른 코딩 스레드 · 개인 에이전트 · 봇 대화로 메시지 전송."""
    def work(_conn: dict[str, Any]) -> Any:
        from backend import network_mail

        if not isinstance(body, dict):
            raise EngineError(400, "invalid_request", "The body must be a JSON object")
        tid = _engine_thread_id(body)
        payload = {
            "to": body.get("to"),
            "message": body.get("message"),
            "request_id": body.get("requestId") if body.get("requestId") is not None else body.get("request_id"),
            **({"reply_to": body.get("replyTo") if body.get("replyTo") is not None else body.get("reply_to")}
               if (body.get("replyTo") is not None or body.get("reply_to") is not None) else {}),
        }
        try:
            result, _ = network_mail.engine_send(
                tid,
                payload,
                at_home=chat_engine._at_home(_conn, tid),
                agent_id=body.get("agentId"),
                title=body.get("threadTitle"),
            )
            return result
        except tasks.TaskError as exc:
            raise _engine_net_error(exc) from None

    return _serve(request, conn_id, "network.send", work, body)


@router.get("/connections/{conn_id}/engine/network/messages")
def engine_network_status(conn_id: str, request: Request):
    """코딩 스레드가 보낸 메시지들의 전달 · 읽음 · 답장 상태 조회."""
    params = dict(request.query_params)

    def work(_conn: dict[str, Any]) -> Any:
        from backend import network_mail

        tid = _engine_thread_id(params)
        try:
            return network_mail.engine_status(tid, params.get("ids") or "", at_home=chat_engine._at_home(_conn, tid))
        except tasks.TaskError as exc:
            raise _engine_net_error(exc) from None

    return _serve(request, conn_id, "network.status", work, params)


@router.get("/connections/{conn_id}/engine/network/inbox")
def engine_network_inbox_peek(conn_id: str, request: Request):
    """코딩 스레드의 안 읽은 메시지 수 조회(상태 변경 없음)."""
    params = dict(request.query_params)

    def work(_conn: dict[str, Any]) -> Any:
        from backend import network_mail

        tid = _engine_thread_id(params)
        try:
            return network_mail.engine_counts(tid, at_home=chat_engine._at_home(_conn, tid))
        except tasks.TaskError as exc:
            raise _engine_net_error(exc) from None

    return _serve(request, conn_id, "network.inbox.peek", work, params)


@router.post("/connections/{conn_id}/engine/network/inbox")
async def engine_network_inbox(conn_id: str, request: Request, body: Any = Body(None)):
    """코딩 스레드의 받은 메시지함 조회 · 확인(`ack`) · 선택적 대기(`waitSecs`, 0~30초)."""
    from backend import network_mail

    agent, thread = _context(body)
    status, code = 500, "internal"
    try:
        conn = _connection(request, conn_id)
        if not isinstance(body, dict):
            raise EngineError(400, "invalid_request", "The body must be a JSON object")
        tid = _engine_thread_id(body)
        ack = body.get("ack")
        raw_wait = body.get("waitSecs") if body.get("waitSecs") is not None else body.get("wait_secs", 0)
        if isinstance(raw_wait, bool) or not isinstance(raw_wait, int) or not 0 <= raw_wait <= network_mail.WAIT_MAX:
            raise EngineError(400, "invalid_request", f"waitSecs must be a whole number from 0 to {network_mail.WAIT_MAX}")
        agent_id = body.get("agentId")
        title = body.get("threadTitle")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + raw_wait
        waiter_key = network_mail.engine_waiter_key(tid)
        waiter = network_mail.inbox_waiter(waiter_key) if raw_wait > 0 else None
        try:
            while True:
                if waiter is not None:
                    waiter.event.clear()
                try:
                    out = await asyncio.to_thread(
                        network_mail.engine_take_inbox,
                        tid,
                        ack,
                        at_home=chat_engine._at_home(conn, tid),
                        agent_id=agent_id,
                        title=title,
                    )
                except tasks.TaskError as exc:
                    raise _engine_net_error(exc) from None
                ack = None
                left = deadline - loop.time()
                if out["messages"] or raw_wait <= 0 or left <= 0:
                    status, code = 200, None
                    return out
                assert waiter is not None
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(waiter.event.wait(), timeout=min(_ENGINE_NET_FLOOR, left))
        finally:
            if waiter is not None:
                network_mail.drop_waiter(waiter_key, waiter)
    except EngineError as exc:
        status, code = exc.status, exc.code
        return _fail(exc)
    finally:
        if tasks.valid_connection_id(conn_id):
            chat_engine.audit_call(conn_id, "network.inbox", status, agent=agent, thread=thread, code=code)


# ── 특화 에이전트의 구성 고르기(계약 4.12, D769) ─────────────────────────────────────────
# 엔진의 `nabla_agent_kit` 이 맡길 일의 단계를 보내고 붙일 앱 · MCP 서버 · 스킬 · 툴을 까닭과 함께 받는다. 읽기만 하고 아무것도 붙이지 않는다. 기존 라우트 뒤에만 더한다.
@router.post("/connections/{conn_id}/engine/agents/kit")
def engine_agents_kit(conn_id: str, request: Request, body: Any = Body(None)):
    return _serve(request, conn_id, "agents.kit", lambda conn: chat_engine.agents_kit(body), body)


# ── 카드에 실린 전문 도구가 이 PC 에 있는가(계약 5, D843) ────────────────────────────────
# 에이전트 카드와 스웜 카드가 `Install` 을 보일지 정한다. 보기만 한다 - 설치는 사람이 카드를 눌러 그 대화에 부탁한다. 기존 라우트 뒤에만 더한다.
@router.get("/engine/expert-tools")
def engine_expert_tools(request: Request):
    try:
        _owner(request)
    except EngineError as exc:
        return _fail(exc)
    return chat_engine.expert_tools(request.query_params.getlist("id"))


# ── 한도에 닿은 차례를 다음 구독으로 잇기(계약 4.14, D849) ─────────────────────────────────
# 엔진이 요금제의 한도에 걸려 끝난 차례마다 한 번 묻고, 답이 있으면 같은 대화를 그 자리에서 잇는다. 기존 라우트 뒤에만 더한다.
@router.post("/connections/{conn_id}/engine/next-plan")
def engine_next_plan(conn_id: str, request: Request, body: Any = Body(None)):
    from backend import chat_next_plan

    return _serve(request, conn_id, "next_plan", lambda conn: chat_next_plan.begin(body), body)


# ── 프로젝트가 스스로 시작하는 것(계약 4.15 와 5, D890) ─────────────────────────────────────
# 엔진은 차례를 시작하거나 폴더를 살피기 전에 그 폴더의 상태를 읽고, 사람은 카드에서 무엇이 시작되는지 보고 답한다. 답은 이 PC 의 브라우저 세션만 한다 - 승인 정책이 꺼져
# 있어도 토큰, 연결의 열쇠, 다른 기기로는 못 한다. 폴더의 경로가 접근 기록에 남지 않게 읽기도 본문으로 받는다. 기존 라우트 뒤에만 더한다.
FOLDER_SESSION_ONLY = "Answer this in the Nabla app on this computer."
FOLDER_AUDIT = "folder.trust"        # 사람의 답 하나의 감사 줄 - 어느 폴더에 무엇을 골랐는가(찾은 것은 수만)
_FOLDER_KEY = re.compile(r"[0-9a-f]{64}")


def _folder(body: Any, *others: str) -> str:
    if not isinstance(body, dict) or set(body) - {"folder", *others} or not isinstance(body.get("folder"), str) or len(body["folder"]) > 4096:
        raise EngineError(400, "invalid_request", "Send the full path of the folder")
    return body["folder"]


def _folder_work(work: Callable[[], Any]) -> Any:
    try:
        return work()
    except folder_trust.FolderTrustError as exc:
        raise EngineError(exc.status, exc.code, exc.detail) from None


@router.post("/connections/{conn_id}/engine/folder-trust")
def engine_folder_trust(conn_id: str, request: Request, body: Any = Body(None)):
    """4.15 - 그 폴더에서 에이전트마다 어떻게 시작하는가 `{agents: {<에이전트>: none · trusted · without · ask}, roots}`. 찾은 것의 내용은 엔진에 주지 않는다."""
    def work(_conn: dict[str, Any]) -> Any:
        found = _folder_work(lambda: folder_trust.look(_folder(body, "threadId")))
        return {"agents": folder_trust.states(found), "marks": folder_trust.marks(found), "roots": [str(at) for at in found.roots]}

    return _serve(request, conn_id, "folder_trust", work, body)


@router.post("/engine/folder-trust")
def engine_owner_folder_trust(request: Request, body: Any = Body(None)):
    """카드에 싣는 것 - 그 폴더에서 스스로 시작하는 것마다의 파일과 명령, 에이전트마다의 상태. 읽기만 한다."""
    require_session(request, FOLDER_SESSION_ONLY)
    try:
        if not _on_this_computer(request.scope):
            raise EngineError(403, "loopback_only", FOLDER_SESSION_ONLY)
        return _folder_work(lambda: folder_trust.view(_folder(body)))
    except EngineError as exc:
        return _fail(exc)


@router.put("/engine/folder-trust")
def engine_owner_folder_answer(request: Request, body: Any = Body(None)):
    """사람의 답 `{folder, keys, trust}`. `keys` 는 카드가 보인 것 모두이고, 그새 바뀌었으면 409 다. `trust: null` 은 답을 지운다. 답은 읽기와 같은 꼴이다."""
    require_session(request, FOLDER_SESSION_ONLY)
    proof = require_human(request)
    try:
        if not _on_this_computer(request.scope):
            raise EngineError(403, "loopback_only", FOLDER_SESSION_ONLY)
        folder = _folder(body, "keys", "trust")
        trust, keys = body.get("trust"), body.get("keys", [])
        if (trust is not None and not isinstance(trust, bool)) or "trust" not in body:
            raise EngineError(400, "invalid_request", "trust must be true, false or null")
        if not isinstance(keys, list) or len(keys) > folder_trust.MAX_THINGS + 1 or not all(isinstance(key, str) and _FOLDER_KEY.fullmatch(key) for key in keys):
            raise EngineError(400, "invalid_request", "keys must be the keys of the settings that were shown")
        seen = _folder_work(lambda: folder_trust.forget(folder) if trust is None else folder_trust.answer(folder, keys, trust))
    except EngineError as exc:
        return _fail(exc)
    audit.record(FOLDER_AUDIT, "Folder settings trusted" if trust else "Folder settings left out" if trust is False else "Folder answer removed",
                 actor=audit.actor(proof), detail={"folder": seen["folder"], "trust": trust, "things": len(seen["things"])})
    return seen
