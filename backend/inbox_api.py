"""Personal agent · 보고 라우트 — `/api/personal-agents*` · `/api/inbox/*`(hub08-personal-agents).

판정은 `backend/reports.py` 한 곳이고, 이 파일은 HTTP 와 서버의 run 배관을 잇는다. 보고에서의 위임은 `tasks.TaskService.delegate_from_report`
(MCP 로 맡긴 Task 의 승인과 같은 검사)를 부르고, 갱신 조회는 `tasks_api.ServerRuns.view` 로 도는 run 의 상태를 따라 적는다 — 새 실행 경로는 없다.

사람의 라우트와 다리의 라우트가 섞여 있다. 다리(`nabla mcp` 의 보고 도구)가 부르는 것은 `GET /api/personal-agents?connection=` ·
`POST /api/inbox/reports`(본문에 연결) · `GET /api/inbox/updates?connection=` 셋이고 연결로 묶인다 — 연결이 없거나 철회됐거나 보고를 못 하거나
그 연결에 묶인 에이전트가 없으면 거절하고, 남의 에이전트의 보고 · Task 는 없는 것과 같은 404 다. 위임 · 상태 · 메모 · 설정 문안은 사람의 것이다 —
MCP 도구로 내지 않는다. 위임·담당 업무 수정은 공용 승인 정책을 따른다. Off는 토큰·세션, 켜면 브라우저 세션만 된다. 연결 id 자체는 인증 경계가 아니다.
`GET /api/personal-agents?view=overview`(Agents 탭의 읽기 전용 개요)도 사람의 읽기라 MCP 도구가 없다 — 다리의 `get_duties` 는 선택자 없는 목록만 부른다.
`DELETE /api/personal-agents/{id}`(D634, 등록 지우기 + 연결 철회)도 사람의 것이다.

본문은 어떤 JSON 이든 받아(`Body(...)` 의 `Any`) `reports` 가 손으로 검증한다 — 객체가 아니어도 400 이고, 오류 문장은 영어이며 요청의 값 · 경로를
싣지 않는다(pydantic 의 422 가 긴 입력을 되비추지 않는다).

사람의 메모는 원장(D494)의 종류가 아니라서 개인 에이전트 깨우기(D499)가 원장 구독으로 알아채지 못한다. 그래서 메모 라우트가 저장 뒤 그 연결의 쓸기를
재촉한다(`_wake` — D499 「미룬 것」 3 의 메모 쪽 신호). 1분 쓸기가 바닥이라 신호가 빠지거나 실패해도 깨우기가 늦을 뿐이다.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from fastapi import Depends, APIRouter, Body, HTTPException, Request

from backend.api_auth import HumanRequired, require_human
from backend.api_auth import require_session
from backend import chat_engine_api, inbox_questions, inbox_senders

from backend import reports, team_compat, tasks, tasks_api
from backend.project_managers import desk

_log = logging.getLogger("nabla.pa_wake")


def _http(exc: tasks.TaskError) -> Exception:
    return exc if isinstance(exc, tasks.CostError) else HTTPException(exc.status, str(exc))


def _wake(app: Any, conn_id: Any) -> None:
    """메모가 그 연결의 피드를 바꿨다 — 깨우기(`app.state.pa_wake`, D499)에 그 연결의 쓸기 하나를 재촉한다(1분 쓸기를 기다리지 않는다). 깨우기가 없는 앱
    (라우터만 단 시험 앱)이면 아무것도 하지 않는다. `nudge` 는 막지 않고 예외를 내지 않지만 여기서도 실패를 삼킨다 — 메모는 이미 저장됐고, 오류로 답하면 같은 메모를
    다시 보내게 된다."""
    wake = getattr(app.state, "pa_wake", None)
    if wake is None:
        return
    try:
        wake.nudge(conn_id)
    except Exception as exc:  # noqa: BLE001 — 깨우기의 신호가 메모 저장의 응답을 깨지 않는다(1분 쓸기가 바닥이다)
        _log.warning("A wake signal for a note could not be queued (%s)", type(exc).__name__)


def _only(body: Any, field: str) -> Any:
    """`{field: 값}` 한 칸짜리 본문의 값 — 객체가 아니거나 다른 칸이 있으면 400(요청의 값을 싣지 않는다)."""
    if not isinstance(body, dict) or set(body) != {field}:
        raise tasks.Invalid(f"The body holds {field}")
    return body[field]


def _state_body(body: Any) -> tuple[Any, Any]:
    """`{state}` 또는 `{state, if_state}` 본문 — 객체가 아니거나 다른 칸이 있으면 400(요청의 값을 싣지 않는다)."""
    if not isinstance(body, dict) or "state" not in body or set(body) - {"state", "if_state"}:
        raise tasks.Invalid("The body holds state and optional if_state")
    if "if_state" in body and body["if_state"] is None:
        raise tasks.Invalid("if_state must be " + ", ".join(reports.STATES))
    return body["state"], body.get("if_state")


def make_router(manager: Any) -> APIRouter:
    """Personal agent · 보고 라우트. `manager` 는 앱 하나의 실행 관리자다(`app.state.manager`) — Task 서비스는 `tasks_api` 가 만든 것을
    같이 쓴다(Task 별 잠금이 서비스 하나에 있어서, 둘이면 같은 Task 의 승인 둘이 run 둘을 띄울 수 있다)."""
    router = APIRouter()

    def service() -> tasks.TaskService:
        svc = getattr(manager, "task_service", None)
        if svc is None:                                   # `tasks_api` 없이 이 라우터만 만든 경우(시험)
            svc = manager.task_service = tasks.TaskService(tasks_api.ServerRuns(manager))
        return svc

    # ── Personal agent ─────────────────────────────────────────────
    @router.get("/personal-agents")
    async def list_personal_agents(connection: Optional[str] = None, view: Optional[str] = None):
        """Personal agent 목록 — `connection` 을 주면 그 연결에 묶인 것만(다리가 `get_duties` 에 쓴다).

        `view=overview` 는 Agents 탭의 `Personal agents` 구역이 읽는 **읽기 전용 투영**이다(`reports.agent_overview` — 이름 · 서비스 · 연결 상태 · 권한 상한 · 마지막 보고,
        열쇠 · 담당 업무 · 경로는 없다). 이 경로는 열쇠 허용표(`report` 능력, `connection` 쿼리로 묶임) · 골든에 있다.
        열쇠로 부르는 쪽은 자기 연결 하나만 받는다."""
        if connection is not None and not tasks.valid_connection_id(connection):
            raise HTTPException(400, "connection must be a connection ID")
        if view is not None:
            if view != "overview":
                raise HTTPException(400, "view must be overview")
            return {"personal_agents": await asyncio.to_thread(reports.agent_overview, connection=connection)}
        return {"personal_agents": await asyncio.to_thread(reports.list_agents, connection=connection)}

    @router.get("/personal-agents/{agent_id}")
    async def get_personal_agent(agent_id: str):
        doc = await asyncio.to_thread(reports.get_agent, agent_id)
        if doc is None:
            raise HTTPException(404, "Personal agent not found")
        return doc

    @router.put("/personal-agents/{agent_id}")
    async def put_personal_agent(agent_id: str, body: Any = Body(...), proof: dict = Depends(require_human)):
        """Personal agent 만들기 · 고치기 — 묶는 연결은 있고 · `personal` 이고 · 철회되지 않았고 · 다른 에이전트에 묶이지 않아야 하며, 만든 뒤에는
        바꾸지 않는다(409). 담당 업무의 `created_at` 은 서버가 붙인다. 본문에 `create_only: true` 를 실으면 만들기만 한다 - 이미 있는 id 는 409 이고 문서를 건드리지
        않는다(D634, Agent Hub 의 Register 가 쓴다)."""
        try:
            return await asyncio.to_thread(reports.put_agent, agent_id, body, now=reports.utc_now())
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.delete("/personal-agents/{agent_id}")
    async def remove_personal_agent(agent_id: str, proof: dict = Depends(require_human)):
        """Personal agent 지우기(D634) — 등록을 지우고 그 연결을 철회한다(`reports.remove_agent`). 받은 보고는 Inbox 에 남는다. 사람의 동작이다:
        MCP 도구가 없고 연결 열쇠 · 원격 OAuth 토큰의 허용표에도 없으며(`connection_keys` · `mcp/oauth_scopes` 는 모르는 라우트를 닫는다) 계정 세션에는
        `host` 다. 고정 클라우드 서비스(Grok Bot · dot · Muse)의 연결에 묶인 에이전트는 409 다. CLI 짝은 `nabla personal remove <id>` 다."""
        try:
            return await asyncio.to_thread(reports.remove_agent, agent_id)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.get("/personal-agents/{agent_id}/setup")
    async def personal_agent_setup(agent_id: str):
        """그 에이전트의 서비스에 붙여 넣을 영어 설정 문안(`{personal_agent, connection, text}`)."""
        try:
            return await asyncio.to_thread(reports.setup_for, agent_id, now=reports.utc_now())
        except tasks.TaskError as exc:
            raise _http(exc) from None

    # ── 보고 ──────────────────────────────────────────────────────
    @router.get("/inbox/reports")
    async def list_reports(state: Optional[str] = None, agent: Optional[str] = None, duty: Optional[str] = None,
                           sender: Optional[str] = None, limit: Optional[str] = None) -> Any:
        """최근 순 보고 목록 — 보낸 이마다 가장 새것 하나이고, `sender` 는 그 하나의 보고 모두다(D900). `state`(쉼표로 여럿) · `agent` · `duty` 로도 거른다.
        `limit` 기본 50 최대 200. 한 줄은 본문 대신 앞부분을 싣는다.
        미열람 수를 읽을 때는 보고의 읽음 여부와 관계없이 열린 물음도 함께 보낸다(D900).
        `limit` 는 글로 받아 `reports` 가 판정한다 — 숫자가 아니면 FastAPI 의 422(입력을 되비춘다)가 아니라 400 이다."""
        try:
            return await asyncio.to_thread(reports.list_reports, state=state, agent=agent, duty=duty, sender=sender,
                                           limit=reports.LIST_DEFAULT if limit is None else limit)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/inbox/reports")
    async def submit_report(body: Any = Body(...)):
        """보고 한 건(다리의 제출 — 본문에 연결). 보낸 이는 연결이 정한다. 같은 연결 + `report_key` 의 같은 내용은 처음 받은 보고를 돌려주고
        (`created: false`) 다른 내용이면 409 다."""
        try:
            report, created = await asyncio.to_thread(reports.submit_report, body, now=reports.utc_now())
        except tasks.TaskError as exc:
            raise _http(exc) from None
        return {"report": report, "created": created}

    @router.get("/inbox/reports/{report_id}")
    async def get_report(report_id: str):
        doc = await asyncio.to_thread(reports.get_report, report_id)
        if doc is None:
            raise HTTPException(404, "Report not found")
        return {**doc, "sender": await asyncio.to_thread(lambda: inbox_senders.Senders().view(doc))}

    @router.post("/inbox/reports/{report_id}/state")
    async def set_report_state(report_id: str, body: Any = Body(...)):
        """읽음 표시 — `unread` · `read` · `archived`(어느 쪽으로든 옮길 수 있다).
        선택 칸 `if_state` 를 주면 저장 시점에 보고의 상태가 그 값일 때만 덮어쓴다(자동 읽음이 다른 창의 보관 등을 되돌리지 않게)."""
        try:
            state, if_state = _state_body(body)
            return await asyncio.to_thread(reports.set_state, report_id, state, if_state=if_state)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/inbox/reports/{report_id}/notes")
    async def add_report_note(report_id: str, request: Request, body: Any = Body(...)):
        """사람의 메모 한 줄 — 보고를 보낸 에이전트의 다음 `get_updates` 에 보인다. 저장한 뒤 그 보고의 연결을 깨우기에 재촉한다(`_wake`)."""
        try:
            report = await asyncio.to_thread(reports.add_note, report_id, _only(body, "text"), now=reports.utc_now())
        except tasks.TaskError as exc:
            raise _http(exc) from None
        _wake(request.app, report.get("connection"))
        return report

    @router.post("/inbox/reports/{report_id}/delegate")
    async def delegate_report(report_id: str, req: Request, body: Any = Body(...), proof: dict = Depends(require_human)):
        """보고에서 위임 — 사람의 동작이다(MCP 도구가 없다). `{suggestion: <번호, 1부터>}` 또는 `{agent_id|team_id, task, context?, workspace?,
        permission?}`, 비운 칸은 그 담당 업무의 `follow_up` 에서 채운다. Task 를 만들고(누름이 승인이다) 한 동작으로 시작한다 — 범위 검사 ·
        팀의 full 노드 거절 · 시작 직전의 연결 재확인은 MCP 로 맡긴 Task 의 승인과 같다. 같은 요청은 Task 하나다. 시작이 거절되면(작업 폴더가
        쓰는 중 409 · run 상한 429 …) 그 상태 코드 그대로이고 Task 는 승인 대기로 남는다 — 다시 누르면 같은 Task 로 시작을 다시 시도한다."""
        try:
            report, agent, conn = await asyncio.to_thread(reports.delegation_context, report_id)
            expected = body.get("expected_request_id") if isinstance(body, dict) else None
            request = {k: v for k, v in body.items() if k != "expected_request_id"} if isinstance(body, dict) else body
            draft = await asyncio.to_thread(reports.delegation_draft, report, agent, conn, request)
            if expected is not None and expected != draft["request_id"]:
                raise tasks.Conflict("The delegation changed since the preview — open the preview again")
            if proof.get("by") != "session" and await asyncio.to_thread(tasks.agent_authored_team, conn, draft.get("assignee")):
                # 그 연결의 에이전트가 직접 쓴 초안 팀(D472) - 실행 요청과 같은 규칙이다: 승인 정책이 Off 여도 토큰 · tailnet 신원은 못 시작한다
                raise HumanRequired(403, "session", tasks.AGENT_TEAM_SESSION_ONLY)
            task_id = tasks.task_id_for(conn["id"], draft["request_id"])
            try:
                await service().delegate_from_report(conn, draft, proof=proof, auth=getattr(req.state, "nabla_auth", None))
            except tasks.TaskError:
                # Task 가 이미 적혔으면(시작이 거절돼 대기로 남았다) 보고에도 적는다 — 아니면 아무것도 남지 않았다
                if await asyncio.to_thread(tasks.read_task, task_id) is not None:
                    await asyncio.to_thread(reports.record_action, report_id, task_id, now=reports.utc_now())
                raise
            updated = await asyncio.to_thread(reports.record_action, report_id, task_id, now=reports.utc_now())
            return {"task": team_compat.task_response(await service().detail(task_id)), "report": updated}
        except tasks.TaskError as exc:
            raise _http(exc) from None

    # ── 갱신 · 늦은 보고 ──────────────────────────────────────────
    @router.get("/inbox/updates")
    async def inbox_updates(connection: Optional[str] = None, cursor: Optional[str] = None, count_only: bool = False):
        """다리의 `get_updates` — 그 연결에 묶인 에이전트의 보고에서 나온 Task 의 상태(결과 요약은 `share_results` 가 참일 때만)와 사람의 메모, 그 연결이 낸 실행 요청
        (`request_team_run`, D472)의 결정 · 진행 · 결과(`type: run_request`). 커서가 없으면 최신 20 개, 있으면 그 뒤로 20 개와 불투명한 `next_cursor` · `has_more`. 다른 에이전트의 것은 없다.
        `count_only` 는 같은 권한으로 미수신 개수만 읽고 읽은 위치를 바꾸지 않는다. 본문을 반환한 쪽만 연결의 읽은 위치를 전진시킨다."""
        try:
            if not tasks.valid_connection_id(connection):
                raise tasks.Invalid("connection must be a connection ID")

            def page() -> dict[str, Any]:
                reports.reporting_connection(connection)
                agent = reports.agent_for_connection(connection)
                if agent is None:
                    raise tasks.NotFound("No personal agent is set up for this connection yet")
                if count_only:
                    return {"count": reports.unread_update_count(agent, service().port.view)}
                result = reports.updates_page(agent, cursor, service().port.view)
                try:
                    reports.mark_updates_read(agent, result["next_cursor"])
                except OSError:
                    # 읽음 표지를 못 적으면 알림이 다시 나올 뿐, 이미 읽은 본문을 오류로 바꾸지 않는다.
                    pass
                return result

            return await asyncio.to_thread(page)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.get("/inbox/overdue")
    async def inbox_overdue():
        """늦은 보고 — 주기가 있는 담당 업무나 맡은 프로젝트(D813)가 기대 시각을 1시간 넘게 지나도록 보고가 없는 것. Nabla 는 그 에이전트를 실행하지 않는다 — 표시만 한다."""
        now = reports.utc_now()
        try:
            rows = await asyncio.to_thread(lambda: [*reports.overdue_duties(now=now), *desk.late(now=now)])
        except tasks.TaskError as exc:
            raise _http(exc) from None
        return {"overdue": sorted(rows, key=lambda row: row["overdue_since"]), "checked_at": reports.stamp(now)}

    @router.get("/inbox/reports/{report_id}/delegation-preview")
    async def delegation_preview(report_id: str, suggestion: str):
        """위임 초안만 보여 준다 — Task · run · 보고의 상태나 위임 기록을 만들지 않는다."""
        try:
            if not suggestion.isascii() or not suggestion.isdigit() or len(suggestion) > 2:
                raise tasks.Invalid("suggestion must be a number counting from 1")
            report, agent, conn = await asyncio.to_thread(reports.delegation_context, report_id)
            return await asyncio.to_thread(reports.delegation_draft, report, agent, conn, {"suggestion": int(suggestion)})
        except tasks.TaskError as exc:
            raise _http(exc) from None

    def decide_question(request: Request, report_id: str, body: Any, *, dismiss: bool = False):
        if not chat_engine_api._on_this_computer(request.scope):
            raise HTTPException(403, "Answer Inbox questions on this computer")
        try:
            return inbox_questions.decide(report_id, request.headers.get("if-match"), body, dismiss=dismiss)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/inbox/reports/{report_id}/answer")
    def answer_report(report_id: str, request: Request, body: Any = Body(...)):
        require_session(request)
        return decide_question(request, report_id, body)

    @router.post("/inbox/reports/{report_id}/dismiss")
    def dismiss_report(report_id: str, request: Request):
        require_session(request)
        return decide_question(request, report_id, None, dismiss=True)

    return router
