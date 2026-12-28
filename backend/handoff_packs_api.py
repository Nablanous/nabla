"""REST routes for structured handoffs, step checkpoints, silence detection, and connection-scoped handoff packs.

- Connection-scoped (`/api/connections/{conn_id}/handoffs`): bound to `conn_id` by `connection_keys.ROUTES`
  and `oauth_scopes.ROUTE_SCOPES`, bounded request body before JSON parsing (`MAX_REQUEST_BYTES`), and
  re-checks connection liveness and the `handoffs` capability.
- Owner/HOST (`/api/handoffs*`): one-click resume pack (`GET /api/handoffs/pack`), structured handoff
  listing/proposal/decision (`GET/POST /api/handoffs`, `POST /api/handoffs/{handoff_id}/decide`),
  continuous step checkpoints (`GET/POST /api/handoffs/checkpoints/{ref}`), and assistant silence
  detection (`GET /api/handoffs/silence`, `PUT /api/handoffs/silence/config`,
  `POST /api/handoffs/silence/{ref}/dismiss`). All writes pass `require_human`.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from backend import handoff_packs, handoff_silence, pa_confirmation, pa_questions, task_checkpoints, tasks
from backend.api_auth import require_human

router = APIRouter()

MAX_REQUEST_BYTES = handoff_packs.PACK_BYTES_MAX * 2  # 64 KB raw wire cap enforced before JSON parsing


def _http(exc: tasks.TaskError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _stale_manager_response(exc: tasks.StaleManagerRevision) -> JSONResponse:
    return JSONResponse({"detail": tasks.MANAGER_STALE, "manager_revision": exc.current}, status_code=409)


async def _read_bounded_json(request: Request) -> Any:
    """Read request body up to `MAX_REQUEST_BYTES` before decoding/parsing JSON (413 on overflow, 400 on malformed JSON)."""
    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            if int(raw_len) > MAX_REQUEST_BYTES:
                raise HTTPException(413, "The request body is too large")
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length header") from None
    chunks = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(chunks) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "The request body is too large")
        chunks.extend(chunk)
    if not chunks:
        return None
    try:
        return json.loads(chunks.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise HTTPException(400, "The body must be a JSON object") from None


def _oauth_allows_memory_read(request: Request) -> Optional[bool]:
    """OAuth 토큰 요청이면 `nabla:read` 스코프와 메모리 읽기 도구가 함께 허용됐는지 판정한다."""
    auth = getattr(request.state, "nabla_auth", None)
    if not isinstance(auth, dict) or auth.get("kind") != "oauth":
        return None
    scope_tokens = set(str(auth.get("scope") or "").split())
    tools = set(auth.get("tools") or ())
    return "nabla:read" in scope_tokens and bool({"memory_read", "memory_search"} & tools)


@router.get("/connections/{conn_id}/handoffs")
async def get_handoff_pack(
    conn_id: str,
    request: Request,
    handoff_id: Optional[str] = Query(None),
    ref: Optional[str] = Query(None),
    from_connection: Optional[str] = Query(None),
    limit: int = Query(handoff_packs.LIST_DEFAULT),
    status: Optional[str] = Query(None),
    handoff_type: Optional[str] = Query(None),
    include_checkpoints: bool = Query(True),
    include_memory: bool = Query(True),
):
    """Read one structured handoff pack, a Task one-click resume pack, or list recent packs in this connection's tenant."""
    try:
        conn = await asyncio.to_thread(handoff_packs.connection, conn_id)
        return await asyncio.to_thread(
            handoff_packs.get_pack,
            conn,
            handoff_id=handoff_id,
            ref=ref,
            from_connection=from_connection,
            limit=limit,
            status=status,
            handoff_type=handoff_type,
            include_checkpoints=include_checkpoints,
            include_memory=include_memory,
            oauth_allows_memory_read=_oauth_allows_memory_read(request),
        )
    except tasks.TaskError as exc:
        raise _http(exc) from None


def _task_service(request: Request) -> Any:
    manager = getattr(request.app.state, "manager", None)
    return getattr(manager, "task_service", None)


@router.post("/connections/{conn_id}/handoffs")
async def submit_handoff(conn_id: str, request: Request):
    """Propose a structured handoff pack within this connection's tenant (pull-only, never auto-executed or pushed).

    A new proposal between trusted assistants of the same owner applies at once under the owner's trust setting (D741,
    `handoff_packs.auto_apply_async`): the same accept path as the Inbox, so the manager CAS, the running-task 409 and the
    audit trail stay. Anything else stays proposed for the owner; the answer's `auto_apply` says which and why."""
    body = await _read_bounded_json(request)
    try:
        conn = await asyncio.to_thread(handoff_packs.connection, conn_id)
        is_pa = pa_confirmation.is_personal_assistant(conn)
        clean_body = body
        exec_info: Optional[dict[str, Any]] = None
        answer: Optional[dict[str, Any]] = None
        if is_pa and isinstance(body, dict):
            confirmation_id = body.get("confirmation_id")
            human_confirmed = body.get("human_confirmed")
            if human_confirmed not in (None, True, False):
                raise tasks.Invalid("human_confirmed must be true or false")
            clean_body = {k: v for k, v in body.items() if k not in ("confirmation_id", "human_confirmed")}
            if clean_body.get("handoff_type") == handoff_packs.HAND_OFF_EXECUTION:
                req_id = clean_body.get("request_id")
                existing_pack = False
                if isinstance(req_id, str) and tasks._REQUEST_ID.fullmatch(req_id):
                    hid = handoff_packs.pack_id_for(
                        conn["id"], req_id, conn.get("created_at"), tenant=conn.get("tenant")
                    )
                    existing_path = handoff_packs._pack_path(handoff_packs._scope_dir(conn), hid)
                    existing_pack = bool(existing_path is not None and existing_path.is_file())
                if not existing_pack:
                    normalized = await asyncio.to_thread(
                        handoff_packs._normalize_submit, conn, clean_body, check_task_access=True
                    )
                    target_exec = normalized.get("target_executor") or {}
                    exec_info = await asyncio.to_thread(
                        pa_confirmation.resolve_agent_execution, target_exec.get("id")
                    )
                    answer = await asyncio.to_thread(
                        pa_confirmation.enforce_pa_gate,
                        conn,
                        tool="submit_handoff",
                        args_for_hash=clean_body,
                        execution=exec_info,
                        confirmation_id=confirmation_id,
                        question=pa_questions.hand_over(pa_questions.who(exec_info), normalized.get("title") or normalized.get("goal")),
                    )
                    service = _task_service(request)
                    if service is not None and (answer or {}).get("mode") == pa_confirmation.DONT_ASK:
                        await asyncio.to_thread(service.refuse_unasked_hand_over, normalized["root_task_id"])
        out, created = await asyncio.to_thread(handoff_packs.submit_pack, conn, clean_body)
        if created:
            out = await handoff_packs.auto_apply_async(out, conn, task_service=_task_service(request), answer=answer)
        if is_pa and isinstance(out, dict) and out.get("handoff_type") == handoff_packs.HAND_OFF_EXECUTION:
            if exec_info is None:
                target_exec = out.get("target_executor") if isinstance(out.get("target_executor"), dict) else {}
                exec_info = await asyncio.to_thread(
                    pa_confirmation.resolve_agent_execution, target_exec.get("id")
                )
            out = await asyncio.to_thread(pa_confirmation.stamp_execution, out, caller=conn, fallback=exec_info)
        return out
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.StaleManagerRevision as exc:
        return _stale_manager_response(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/handoffs/{handoff_id}/respond")
async def respond_handoff(conn_id: str, handoff_id: str, request: Request):
    """The recipient accepts (takes over) or declines a handoff sent to it, or the sender withdraws its own (`respond_handoff`, D741).

    Recipient decisions need the owner's trust setting on and a trusted same-owner sender that still holds the task; the
    sender may always cancel. The decision runs the Inbox accept path, so the CAS and running-task 409 stay."""
    body = await _read_bounded_json(request)
    try:
        conn = await asyncio.to_thread(handoff_packs.connection, conn_id)
        is_pa = pa_confirmation.is_personal_assistant(conn)
        clean_body = body
        confirmation_id: Any = None
        if is_pa and isinstance(body, dict):
            confirmation_id = body.get("confirmation_id")
            human_confirmed = body.get("human_confirmed")
            if human_confirmed not in (None, True, False):
                raise tasks.Invalid("human_confirmed must be true or false")
            clean_body = {k: v for k, v in body.items() if k not in ("confirmation_id", "human_confirmed")}
        if not isinstance(clean_body, dict) or set(clean_body) - {"decision", "note"} or "decision" not in clean_body:
            raise tasks.Invalid("The body holds decision (accept, decline or cancel) and an optional note")
        note = clean_body.get("note")
        if note is not None and not isinstance(note, str):
            raise tasks.Invalid("note must be text")
        exec_info: Optional[dict[str, Any]] = None
        answer: Optional[dict[str, Any]] = None
        if is_pa and clean_body.get("decision") == "accept":
            pack_view = await asyncio.to_thread(
                handoff_packs.get_pack,
                conn,
                handoff_id=handoff_id,
                include_checkpoints=False,
                include_memory=False,
            )
            handoff_item = pack_view.get("handoff") if isinstance(pack_view, dict) else None
            if (
                isinstance(handoff_item, dict)
                and handoff_item.get("handoff_type") == handoff_packs.HAND_OFF_EXECUTION
                and handoff_item.get("status") == handoff_packs.PROPOSED
            ):
                target_exec = handoff_item.get("target_executor") if isinstance(handoff_item.get("target_executor"), dict) else {}
                exec_info = await asyncio.to_thread(
                    pa_confirmation.resolve_agent_execution, target_exec.get("id")
                )
                answer = await asyncio.to_thread(
                    pa_confirmation.enforce_pa_gate,
                    conn,
                    tool="respond_handoff",
                    args_for_hash={"handoff_id": handoff_id, **clean_body},
                    execution=exec_info,
                    confirmation_id=confirmation_id,
                    question=pa_questions.hand_over(pa_questions.who(exec_info), handoff_item.get("title") or handoff_item.get("goal")),
                )
        out = await handoff_packs.respond_async(handoff_id, clean_body.get("decision"), conn, note=note,
                                                task_service=_task_service(request), answer=answer)
        if is_pa and exec_info is not None and isinstance(out, dict):
            out = await asyncio.to_thread(pa_confirmation.stamp_execution, out, caller=conn, fallback=exec_info)
        return out
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.StaleManagerRevision as exc:
        return _stale_manager_response(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None


# ── Owner / HOST structured handoff, checkpoint, and silence detection routes ──

@router.get("/handoffs")
async def list_structured_handoffs(
    status: Optional[str] = Query(None),
    handoff_type: Optional[str] = Query(None),
    ref: Optional[str] = Query(None),
    from_connection: Optional[str] = Query(None),
    limit: int = Query(handoff_packs.LIST_DEFAULT),
):
    """List structured handoff proposals across local and tenant scopes for the PC owner."""
    try:
        return await asyncio.to_thread(
            handoff_packs.owner_list_packs,
            status=status,
            handoff_type=handoff_type,
            ref=ref,
            from_connection=from_connection,
            limit=limit,
        )
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/handoffs")
async def propose_structured_handoff(request: Request, _proof: dict = Depends(require_human)):
    """Propose a structured handoff (`share_context` | `transfer_manager` | `hand_off_execution`) as the owner."""
    body = await _read_bounded_json(request)
    try:
        out, _created = await asyncio.to_thread(handoff_packs.owner_submit_pack, body)
        return out
    except tasks.StaleManagerRevision as exc:
        return _stale_manager_response(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/handoffs/pack")
async def read_handoff_pack(
    handoff_id: Optional[str] = Query(None),
    ref: Optional[str] = Query(None),
    from_connection: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    handoff_type: Optional[str] = Query(None),
    limit: int = Query(handoff_packs.LIST_DEFAULT),
    include_checkpoints: bool = Query(True),
    include_memory: bool = Query(True),
):
    """Read-only one-click resume package for a Task, handoff ID, or recent handoffs (owner view)."""
    try:
        return await asyncio.to_thread(
            handoff_packs.owner_get_pack,
            handoff_id=handoff_id,
            ref=ref,
            from_connection=from_connection,
            status=status,
            handoff_type=handoff_type,
            limit=limit,
            include_checkpoints=include_checkpoints,
            include_memory=include_memory,
        )
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/handoffs/silence")
async def list_silence_alerts(request: Request):
    """Detect silent running or assigned assistants past the configured threshold for Inbox takeover cards."""
    manager = getattr(request.app.state, "manager", None)
    try:
        return await asyncio.to_thread(handoff_silence.detect_silent_tasks, manager=manager)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.put("/handoffs/silence/config")
async def update_silence_config(body: Any = Body(...), _proof: dict = Depends(require_human)):
    """Update silence detection threshold and enabled state."""
    try:
        return await asyncio.to_thread(handoff_silence.set_config, body)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/handoffs/silence/{ref}/dismiss")
async def dismiss_silence_alert(ref: str, request: Request, _proof: dict = Depends(require_human)):
    """Dismiss a silence takeover alert for the current activity watermark."""
    manager = getattr(request.app.state, "manager", None)
    try:
        return await asyncio.to_thread(handoff_silence.dismiss, ref, manager=manager)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/handoffs/checkpoints/{ref}")
async def list_task_checkpoints(ref: str, limit: int = Query(task_checkpoints.LIST_DEFAULT)):
    """List continuous step-by-step checkpoints for a Task or ref (owner view)."""
    from backend.memory.models import Caller

    try:
        return await asyncio.to_thread(
            task_checkpoints.list_checkpoints,
            ref,
            caller=Caller(kind="human"),
            limit=limit,
        )
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/handoffs/checkpoints/{ref}")
async def create_task_checkpoint(ref: str, request: Request, body: Any = Body(...), proof: dict = Depends(require_human)):
    """Record a structured step-by-step checkpoint for a Task or ref."""
    from backend.memory.models import Caller

    auth = getattr(request.state, "nabla_auth", None)
    actor = tasks._history_actor(proof=proof, auth=auth)
    try:
        cp, created = await asyncio.to_thread(
            task_checkpoints.record_checkpoint,
            ref,
            body,
            caller=Caller(kind="human"),
            default_actor=actor,
            redact_text=False,
        )
        return {"checkpoint": cp, "created": created}
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/handoffs/{handoff_id}/decide")
async def decide_structured_handoff(
    handoff_id: str,
    request: Request,
    body: Any = Body(...),
    proof: dict = Depends(require_human),
):
    """Explicit state transition for a proposed structured handoff (`accept` | `decline` | `cancel`)."""
    if not isinstance(body, dict) or "decision" not in body or set(body) - {"decision", "note", "base_manager_revision"}:
        raise HTTPException(400, "Send decision (accept, decline or cancel) with optional note and base_manager_revision")
    auth = getattr(request.state, "nabla_auth", None)
    manager = getattr(request.app.state, "manager", None)
    task_service = getattr(manager, "task_service", None)
    try:
        return await handoff_packs.decide_handoff_async(
            handoff_id,
            body.get("decision"),
            note=body.get("note"),
            base_manager_revision=body.get("base_manager_revision"),
            task_service=task_service,
            proof=proof,
            auth=auth,
        )
    except tasks.StaleManagerRevision as exc:
        return _stale_manager_response(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None
