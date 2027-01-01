"""연결 범위의 Routine 라우트 — 외부 MCP 연결(`routines` 능력)이 Nabla Routine 을 읽고 만들고 고치는 HTTP 입구.

- 대상: `/api/connections/{conn_id}/routines` · `/api/connections/{conn_id}/routines/{routine_id}`.
- 문: `connection_keys.ROUTES` 의 `routines` 줄과 처리기의 `_connection` 검사(연결 존재 · 철회 안 됨 · 능력 `routines` 켬 · 열쇠가 자기 연결임).
- 쓰기: `agent_authoring.create_routine` / `update_routine` → `authoring.create` / `update`.
  새 Access 를 고른 비서가 확인을 마친 일반 Routine 은 예약한다. 나머지는 꺼진 채로 둔다. 하는 일을 고치면 다시 꺼진다 -
  웹도 없는 읽기 전용 보고서만 켜 둔 채다(D823).
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request

from backend import chat_engine, pa_confirmation, pa_questions, tasks, team_compat
from backend.automations import agent_authoring, chat_runs, team_routines, store
from backend.connection_capabilities import capability_on

router = APIRouter()
CAPABILITY = "routines"


def _connection(request: Request, conn_id: str) -> dict[str, Any]:
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") != "connection":
        raise HTTPException(403, "Connection routine routes require a connection key")
    if not tasks.valid_connection_id(conn_id):
        raise HTTPException(400, "Invalid connection ID")
    if auth.get("connection") != conn_id:
        raise HTTPException(403, "A connection key can act only for its own connection")
    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise HTTPException(404, "Connection not found")
    if conn.get("revoked_at"):
        raise HTTPException(403, "This connection was revoked in Nabla")
    if not capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
        raise HTTPException(403, "This connection does not have the routines capability. Turn it on in Nabla")
    return conn


def _http(exc: agent_authoring.RoutineAuthoringError) -> HTTPException:
    """틀린 Routine 은 이 문의 다른 거절처럼 400 이다. 다리는 422 를 본문 검증 오류로 보고 문장을 버려서(`TaskDelegation._detail`), 모델이 무엇을 고칠지 알지 못한다."""
    detail = f"{exc.message.rstrip('.')}. {exc.hint}" if exc.hint else exc.message
    return HTTPException(400 if exc.status == 422 else exc.status, detail)


@router.get("/connections/{conn_id}/routines")
def connection_routines_list(
    conn_id: str,
    request: Request,
    mode: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
):
    _connection(request, conn_id)
    if mode is not None and mode not in team_routines.MODES:
        raise HTTPException(400, "mode must be research, maintain or build")
    out: list[dict[str, Any]] = []
    for row in store.list_definitions():
        detail = agent_authoring.format_detail(row, redact=chat_engine._redacted_text, camel=False)
        if mode is not None and detail["mode"] != mode:
            continue
        if enabled is not None and detail["enabled"] is not enabled:
            continue
        # 목록에서는 짧은 요약만 싣는다(전체 task 본문은 get_routine 으로 읽는다)
        out.append({k: detail[k] for k in (
            "id", "name", "description", "runner", "mode", "enabled", "schedule",
            "owner", "agent_id", "team_id", "project_id", "runs_in", "last_status", "last_run_at",
            "next_run_at", "pending_proposals",
        )})
    return {"routines": [team_compat.response_aliases(row) for row in out]}


@router.get("/connections/{conn_id}/routines/{routine_id}")
def connection_routine_get(conn_id: str, routine_id: str, request: Request):
    _connection(request, conn_id)
    try:
        row = agent_authoring.read_routine_definition(routine_id)
    except agent_authoring.RoutineAuthoringError as exc:
        raise _http(exc) from None
    return {"routine": team_compat.response_aliases(agent_authoring.format_detail(row, redact=chat_engine._redacted_text, camel=False))}


@router.post("/connections/{conn_id}/routines", status_code=201)
def connection_routine_create(conn_id: str, request: Request, body: Any = Body(None)):
    conn = _connection(request, conn_id)
    payload = dict(body) if isinstance(body, dict) else {}
    access = pa_confirmation.assistant_access(conn)
    confirmation = payload.pop("confirmation_id", None)
    payload.pop("human_confirmed", None)

    def before_start(doc: dict[str, Any]) -> bool:
        # 조건 판단과 팀의 외부 도구 사용은 별도의 권한 부여다. 대신 동의하지 않는다.
        if doc.get("condition") or ((doc.get("owner") or {}).get("team_id") and doc.get("network")):
            return False
        execution = pa_confirmation.resolve_routine_execution(doc)
        pa_confirmation.enforce_pa_gate(
            conn, tool="create_routine", args_for_hash=payload, execution=execution, confirmation_id=confirmation,
            question=pa_questions.create_routine(doc["name"], pa_questions.who(execution)),
        )
        return True

    try:
        saved, warnings = agent_authoring.create_routine(
            payload, origin={"kind": "connection", "connection": conn["id"]}, by=conn["id"],
            before_start=before_start if access else None,
        )
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except agent_authoring.RoutineAuthoringError as exc:
        raise _http(exc) from None
    return {
        "routine": team_compat.response_aliases(agent_authoring.format_detail(saved, redact=chat_engine._redacted_text, camel=False)),
        "warnings": warnings,
        "next": "Scheduled in Nabla's Routines tab." if saved["enabled"] else "Saved and visible in Nabla's Routines tab (paused). The user turns it on in Nabla Routines.",
    }


_ROUTINE_RETARGET_KEYS = frozenset({
    "agentId", "agent_id", "teamId", "team_id", "squadId", "squad_id",
    "task", "mode", "network", "projectId", "project_id", "runsIn", "runs_in", "triggerKind", "trigger_kind", "webhook", "condition", "remove_condition", *chat_runs.FIELDS,
})


@router.put("/connections/{conn_id}/routines/{routine_id}")
def connection_routine_update(conn_id: str, routine_id: str, request: Request, body: Any = Body(None)):
    conn = _connection(request, conn_id)
    payload = body if isinstance(body, dict) else {}
    is_pa = pa_confirmation.is_personal_assistant(conn)
    if is_pa:
        confirmation_id = payload.get("confirmation_id")
        human_confirmed = payload.get("human_confirmed")
        if human_confirmed not in (None, True, False):
            raise HTTPException(400, "human_confirmed must be true or false")
        payload = {k: v for k, v in payload.items() if k not in ("confirmation_id", "human_confirmed")}
        try:
            current, proposal = agent_authoring.check_update(routine_id, payload)
        except agent_authoring.RoutineAuthoringError as exc:
            raise _http(exc) from None
        if current.get("enabled") is True or (_ROUTINE_RETARGET_KEYS & set(payload.keys())):
            exec_info = pa_confirmation.resolve_routine_execution(proposal)
            try:
                pa_confirmation.enforce_pa_gate(
                    conn,
                    tool="update_routine",
                    args_for_hash={"routine_id": routine_id, **payload},
                    execution=exec_info,
                    confirmation_id=confirmation_id,
                    question=pa_questions.routine(str(proposal.get("name") or routine_id), pa_questions.who(exec_info)),
                )
            except pa_confirmation.ConfirmationRequired as exc:
                return exc.response
            except tasks.TaskError as exc:
                raise HTTPException(exc.status, str(exc)) from None
    try:
        saved, state, warnings = agent_authoring.update_routine_with_state(
            routine_id,
            payload,
            by=conn["id"],
        )
    except agent_authoring.RoutineAuthoringError as exc:
        raise _http(exc) from None
    out: dict[str, Any] = {
        "routine": team_compat.response_aliases(agent_authoring.format_detail(saved, redact=chat_engine._redacted_text, camel=False, state=state)),
        "warnings": warnings,
        "next": agent_authoring.TURNED_OFF if agent_authoring.TURNED_OFF in warnings
        else "Updated in Nabla's Routines tab. Its enabled state was left unchanged.",
    }
    if is_pa:
        out = pa_confirmation.stamp_execution(
            out,
            caller=conn,
            fallback=pa_confirmation.resolve_routine_execution(saved),
        )
    return out
