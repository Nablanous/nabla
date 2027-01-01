"""FastAPI router for Nabla Connect (`/api/connect/*`, D684).

100% OSS-clean (`open`) and strictly HOST-gated:
  - Every route is classified ``HOST`` in ``backend/route_capabilities.py`` (refused
    to all account sessions, connection keys, memory keys, and terminal keys).
  - Handlers additionally verify host owner credentials (``session`` | ``token`` |
    ``tailnet``) and enforce ``require_human`` on mutating operations.
  - Zero raw auth tokens or tunnel secrets are ever returned in responses.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import account_login, bot_callers, bot_identity, bot_pictures, own_computers, owner_identity
from backend.api_auth import require_human, require_session
from backend.automations import webhook
from backend.connect_errors import ConnectError

if TYPE_CHECKING:
    from backend.connect_client import ConnectManager as _ConnectManager


NOT_A_PICTURE = f"Choose a PNG, JPEG or WebP picture of at most {bot_identity.AVATAR_BYTES // 1024} KB and {bot_identity.AVATAR_SIDE} pixels a side"


def ConnectManager() -> _ConnectManager:
    from backend.connect_client import ConnectManager as manager_class

    return manager_class()

router = APIRouter()


def _owner(request: Request) -> None:
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in ("session", "token", "tailnet"):
        raise ConnectError(403, "owner_only", "Only this computer's owner can access Nabla Connect")


async def app_manager(app) -> _ConnectManager:
    mgr = getattr(app.state, "connect_manager", None)
    if mgr is not None:
        return mgr
    task = getattr(app.state, "connect_manager_init", None)
    if task is None:
        async def create():
            mgr = await asyncio.to_thread(ConnectManager)
            if hasattr(mgr, "host_runner"):
                mgr.host_runner.task_service = getattr(getattr(app.state, "manager", None), "task_service", None)
                mgr.host_runner.app = app
                mgr.host_runner.guests = owner_identity.current().guests(app)
                mgr.host_runner.own = own_computers.Door(app)
                mgr.host_runner.hooks = bot_pictures.Door(webhook.Door(app, mgr.store))
            app.state.connect_manager = mgr
            app.state.owns_connect_manager = True
            return mgr

        task = asyncio.create_task(create())
        app.state.connect_manager_init = task
    try:
        return await asyncio.shield(task)
    finally:
        if task.done() and app.state.connect_manager_init is task:
            app.state.connect_manager_init = None


async def _manager(request: Request) -> _ConnectManager:
    try:
        return await app_manager(request.app)
    except Exception as exc:  # noqa: BLE001
        raise ConnectError(
            503,
            "connect_unavailable",
            f"Nabla Connect storage is unavailable ({type(exc).__name__})",
        ) from exc


def _fail(exc: ConnectError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.body(), headers={"Cache-Control": "no-store"})


def _json_obj(body: Any) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ConnectError(400, "invalid_request", "Request body must be a JSON object")
    return body


async def _await_or_cancel_on_disconnect(request: Request, work: Awaitable[Any]) -> Any:
    """브라우저가 요청 연결을 끊으면(http.disconnect) 서버 쪽 연결 작업도 즉시 취소한다."""
    if getattr(request, "_is_disconnected", False):
        if asyncio.iscoroutine(work):
            work.close()
        raise ConnectError(499, "client_disconnected", "Request cancelled by client")
    try:
        await request.body()
    except Exception:  # noqa: BLE001
        pass

    async def _wait_disconnect() -> None:
        while True:
            try:
                msg = await request.receive()
            except RuntimeError:
                await asyncio.Event().wait()
                return
            if msg.get("type") == "http.disconnect":
                request._is_disconnected = True
                return

    work_task = asyncio.create_task(work)
    disconnect_task = asyncio.create_task(_wait_disconnect())
    try:
        done, _ = await asyncio.wait(
            {work_task, disconnect_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if work_task in done:
            return await work_task
        work_task.cancel()
        await asyncio.gather(work_task, return_exceptions=True)
        raise ConnectError(499, "client_disconnected", "Request cancelled by client")
    except BaseException:
        if not work_task.done():
            work_task.cancel()
            await asyncio.gather(work_task, return_exceptions=True)
        raise
    finally:
        if not disconnect_task.done():
            disconnect_task.cancel()
            await asyncio.gather(disconnect_task, return_exceptions=True)


# ── Status & Settings ─────────────────────────────────────────────────────────


@router.get("/connect/status")
async def connect_status(request: Request):
    try:
        _owner(request)
        return JSONResponse(content=await (await _manager(request)).get_status(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.put("/connect/settings")
async def connect_update_settings(request: Request, body: Any = Body(None)):
    require_human(request)
    try:
        _owner(request)
        patch = _json_obj(body)
        return JSONResponse(
            content=await (await _manager(request)).update_settings(patch),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── 이 컴퓨터와 주인의 AI 앱(D870) ────────────────────────────────────────────


THIS_COMPUTER_ONLY = "Open Nabla on this computer to do this"


def _in_front(request: Request) -> bool:
    """주인이 이 컴퓨터 앞에서 연 화면인가. 휴대폰처럼 다른 기기에서 연 주인의 화면도 세션이므로 요청이 온 쪽까지 본다."""
    return (getattr(request.state, "nabla_auth", None) or {}).get("kind") == "session" and account_login.side(request.scope) == account_login.LOCAL


def _require_in_front(request: Request) -> None:
    """이 컴퓨터를 앱에 여는 일은 이 컴퓨터 앞의 사람이 누른 것만 받는다. 토큰 · 에이전트 · MCP 는 `require_session` 이 먼저 막고, 여기서는 다른 기기에서 연 주인의 화면을 막는다."""
    if not _in_front(request):
        raise ConnectError(403, "this_computer_only", THIS_COMPUTER_ONLY)


@router.get("/connect/pc-home")
async def connect_pc_home(request: Request, notice: bool = False):
    """이 컴퓨터가 AI 앱에 이어져 있는가와 어느 컴퓨터가 기본인가. `here` 가 참인 화면에서만 누를 수 있다. `notice` 는 알림을 띄울지 묻는 화면의 되풀이다."""
    from backend import pc_home_here

    try:
        _owner(request)
        here = _in_front(request)
        view = await pc_home_here.look(await _manager(request), notice=notice) if here or not notice else {"notice": None}
        return JSONResponse(content={**view, "here": here}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/pc-home")
async def connect_use_this_computer(request: Request):
    from backend import pc_home_here

    require_session(request, THIS_COMPUTER_ONLY)
    try:
        _require_in_front(request)
        return JSONResponse(content={**await pc_home_here.connect(await _manager(request)), "here": True}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.put("/connect/pc-home/main")
async def connect_make_main_computer(request: Request):
    from backend import pc_home_here

    require_session(request, THIS_COMPUTER_ONLY)
    try:
        _require_in_front(request)
        return JSONResponse(content={**await pc_home_here.make_main(await _manager(request)), "here": True}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/pc-home/apps/{app_id}")
async def connect_remove_app(request: Request, app_id: str):
    from backend import pc_home_here

    require_session(request, THIS_COMPUTER_ONLY)
    try:
        _require_in_front(request)
        return JSONResponse(content={**await pc_home_here.remove_app(await _manager(request), app_id), "here": True}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.put("/connect/pc-home/notice")
async def connect_close_pc_home_notice(request: Request, body: Any = Body(None)):
    from backend import pc_home_here

    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=await pc_home_here.quiet(await _manager(request), _json_obj(body).get("kind")), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/pc-home")
async def connect_revoke_pc_home(request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(
            content=await (await _manager(request)).revoke_pc_home(),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── Relay Account Auth ────────────────────────────────────────────────────────


@router.post("/connect/auth/start")
async def connect_auth_start(request: Request, body: Any = Body(None)):
    require_human(request)
    try:
        _owner(request)
        data = _json_obj(body)
        relay_url = data.get("relay_url")
        if relay_url is not None and not isinstance(relay_url, str):
            raise ConnectError(400, "invalid_relay_url", "relay_url must be a string")
        result = await (await _manager(request)).start_auth(relay_url=relay_url)
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/auth/poll")
async def connect_auth_poll(request: Request, body: Any = Body(None)):
    require_human(request)
    try:
        _owner(request)
        data = _json_obj(body)
        login_id = data.get("login_id")
        if not isinstance(login_id, str) or not login_id.strip():
            raise ConnectError(400, "invalid_login_id", "login_id is required")
        manager = await _manager(request)
        status_code, payload = await _await_or_cancel_on_disconnect(request, manager.poll_auth(login_id.strip()))
        return JSONResponse(status_code=status_code, content=payload, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/auth/shared-secret")
async def connect_auth_shared_secret(request: Request, body: Any = Body(None)):
    require_human(request)
    try:
        _owner(request)
        data = _json_obj(body)
        shared_secret = data.get("shared_secret")
        if shared_secret is None:
            shared_secret = data.get("secret")
        if not isinstance(shared_secret, str) or not shared_secret.strip():
            raise ConnectError(400, "invalid_shared_secret", "shared_secret is required")
        relay_url = data.get("relay_url")
        if relay_url is not None and not isinstance(relay_url, str):
            raise ConnectError(400, "invalid_relay_url", "relay_url must be a string")
        account_id = data.get("account_id")
        if account_id is not None and not isinstance(account_id, str):
            raise ConnectError(400, "invalid_account_id", "account_id must be a string")
        result = await (await _manager(request)).login_shared_secret(
            shared_secret=shared_secret,
            relay_url=relay_url,
            account_id=account_id,
        )
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/auth/logout")
async def connect_auth_logout(request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=await (await _manager(request)).logout(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


# ── Devices ───────────────────────────────────────────────────────────────────


@router.get("/connect/devices")
async def connect_list_devices(request: Request):
    try:
        _owner(request)
        return JSONResponse(content=await (await _manager(request)).list_devices(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/devices/{device_id}")
async def connect_delete_device(device_id: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=await (await _manager(request)).delete_device(device_id), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


def _connection_attempt(request: Request, data: dict[str, Any]) -> tuple[bool, str | None, str | None]:
    # 보냈는데 읽을 수 없는 번호를 새 시도로 받지 않는다.
    wait_id = data.get("wait_id")
    if "wait_id" in data and not isinstance(wait_id, str):
        wait_id = ""
    return data.get("manual_connect") is True, wait_id, request.state.nabla_auth.get("session")


@router.post("/connect/devices/{device_id}/connect")
async def connect_device(device_id: str, request: Request, body: Any = Body(None)):
    # 표시 없는 옛 창의 요청도 연결을 시작한다. 그래서 어느 요청이든 이 컴퓨터 앞의 화면에서만 받는다.
    require_session(request, THIS_COMPUTER_ONLY)
    require_human(request)
    try:
        _owner(request)
        _require_in_front(request)
        data = _json_obj(body)
        requested_role = str(data.get("requested_role") or "client")
        manual, wait_id, session_key = _connection_attempt(request, data)
        manager = await _manager(request)
        status_code, payload = await _await_or_cancel_on_disconnect(
            request,
            manager.connect_or_wait(
                device_id, requested_role=requested_role, manual_connect=manual, wait_id=wait_id, session_key=session_key,
            ),
        )
        return JSONResponse(status_code=status_code, content=payload, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/devices/{device_id}/disconnect")
async def connect_disconnect_device(device_id: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(
            content=await (await _manager(request)).disconnect_device(device_id),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── Approvals & Authorized Clients ────────────────────────────────────────────


@router.get("/connect/approvals")
async def connect_list_approvals(request: Request):
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).list_approvals(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/approvals/{approval_id}/approve")
async def connect_approve_request(approval_id: str, request: Request):
    require_session(request)
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).approve_request(approval_id), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/approvals/{approval_id}/deny")
async def connect_deny_request(approval_id: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).deny_request(approval_id), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.get("/connect/clients")
async def connect_list_clients(request: Request):
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).list_clients(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/clients/{client_jkt}")
async def connect_revoke_client(client_jkt: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(
            content=await (await _manager(request)).revoke_client(client_jkt),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── One-time Pairing Codes (Relay) ────────────────────────────────────────────


@router.post("/connect/pairing-codes")
async def connect_create_pairing_code(request: Request):
    require_session(request)
    require_human(request)
    try:
        _owner(request)
        manager = await _manager(request)
        return JSONResponse(
            content=await _await_or_cancel_on_disconnect(request, manager.create_pairing_code()),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/pairing-codes/redeem")
async def connect_redeem_pairing_code(request: Request, body: Any = Body(None)):
    require_session(request, THIS_COMPUTER_ONLY)
    require_human(request)
    try:
        _owner(request)
        _require_in_front(request)
        code = _json_obj(body).get("code")
        if not isinstance(code, str) or len(code) > 512:
            raise ConnectError(400, "invalid_pairing_code", "code must be a string of up to 512 characters")
        manager = await _manager(request)
        return JSONResponse(
            content=await _await_or_cancel_on_disconnect(request, manager.redeem_pairing_code(code)),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


@router.get("/connect/pairing-codes/{code_id}")
async def connect_pairing_code_status(code_id: str, request: Request):
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).get_pairing_code(code_id), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/pairing-codes/{code_id}")
async def connect_cancel_pairing_code(code_id: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(content=(await _manager(request)).cancel_pairing_code(code_id), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


# ── Direct Engine Pairing Link (LAN / Tailscale) ──────────────────────────────


@router.post("/connect/pairing-link")
async def connect_create_pairing_link(request: Request, body: Any = Body(None)):
    require_session(request)
    require_human(request)
    try:
        _owner(request)
        data = _json_obj(body)
        label = data.get("label")
        if label is not None and not isinstance(label, str):
            raise ConnectError(400, "invalid_label", "label must be a string")
        ttl_raw = data.get("ttl_seconds")
        kwargs: dict[str, Any] = {}
        if label is not None:
            kwargs["label"] = label
        if ttl_raw is not None:
            if isinstance(ttl_raw, bool) or not isinstance(ttl_raw, int):
                raise ConnectError(400, "invalid_ttl", "ttl_seconds must be an integer")
            kwargs["ttl_seconds"] = ttl_raw
        return JSONResponse(
            content=await (await _manager(request)).create_pairing_link(**kwargs),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── Direct Offline Pairing ────────────────────────────────────────────────────


@router.post("/connect/direct-pairing/create")
async def connect_create_direct_pairing(request: Request):
    require_session(request)
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(
            content=await (await _manager(request)).create_direct_pairing(),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/direct-pairing/redeem")
async def connect_redeem_direct_pairing(request: Request, body: Any = Body(None)):
    require_session(request, THIS_COMPUTER_ONLY)
    require_human(request)
    try:
        _owner(request)
        _require_in_front(request)
        data = _json_obj(body)
        pairing_code = data.get("pairing_code")
        if not isinstance(pairing_code, str) or not pairing_code.strip():
            raise ConnectError(400, "invalid_pairing_code", "pairing_code is required")
        manager = await _manager(request)
        return JSONResponse(
            content=await _await_or_cancel_on_disconnect(
                request,
                manager.redeem_direct_pairing(pairing_code.strip()),
            ),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── Linked Environments (PeerLinks) ───────────────────────────────────────────


@router.get("/connect/peer-links")
async def connect_list_peer_links(request: Request):
    try:
        _owner(request)
        return JSONResponse(content=await (await _manager(request)).list_peer_links(), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.post("/connect/peer-links")
async def connect_enable_peer_link(request: Request, body: Any = Body(None)):
    require_session(request, THIS_COMPUTER_ONLY)
    require_human(request)
    try:
        _owner(request)
        _require_in_front(request)
        data = _json_obj(body)
        manual, wait_id, session_key = _connection_attempt(request, data)
        device_id = data.get("device_id")
        if not isinstance(device_id, str) or not device_id.strip():
            raise ConnectError(400, "invalid_device_id", "device_id is required")
        manager = await _manager(request)
        status_code, payload = await _await_or_cancel_on_disconnect(
            request,
            manager.enable_peer_link(
                device_id.strip(), manual_connect=manual, wait_id=wait_id, session_key=session_key,
            ),
        )
        return JSONResponse(status_code=status_code, content=payload, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)


@router.delete("/connect/peer-links/{environment_id}")
async def connect_disable_peer_link(environment_id: str, request: Request):
    require_human(request)
    try:
        _owner(request)
        return JSONResponse(
            content=await (await _manager(request)).disable_peer_link(environment_id),
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)


# ── PC Home Remote Bot Callers & Workspaces ───────────────────────────────────


def _require_access_owner(request: Request) -> None:
    from backend import ingress

    if ingress.is_lan(request.scope):
        raise HTTPException(403, "Choose assistant access on this computer")


def _paired_scope() -> tuple[str | None, int]:
    from backend import assistant_work, connect_store, connection_reach, engine_grants, storage, tasks

    pair = engine_grants.active_home_summary(connect_store.default_connect_dir(storage.root()) / "engine-grants")
    if not pair["paired"] or pair["connection"] != connection_reach.HOME or not pair["person"] or not pair["tenant"]:
        return None, 0
    home = tasks.get_connection(connection_reach.HOME)
    if not home or home.get("revoked_at"):
        return None, 0
    return assistant_work.scope(pair), pair["approved_at"]


def _pending_access(scope: str | None, approved_at: int) -> list[str]:
    from backend import pc_home_callers, tasks

    local = ["local:" + row["id"] for row in tasks.list_connections() if tasks.selectable_assistant(row) and "assistant_access" not in row]
    remote = ["remote:" + cid for cid in pc_home_callers.access_candidates(scope, approved_at)] if scope else []
    return local + remote


@router.get("/connect/assistant-access")
def pending_assistant_access(request: Request):
    require_session(request)
    _require_access_owner(request)
    return JSONResponse(content={"pending": _pending_access(*_paired_scope())}, headers={"Cache-Control": "no-store"})


@router.put("/connect/assistant-access")
def choose_assistant_access(request: Request, body: Any = Body(None)):
    """묻는 줄에 있던 연결만 바꾼다. 그 사이 답했거나 철회한 연결, 새로 온 비서는 제외한다."""
    from backend import pc_home_callers, tasks

    require_session(request)
    _require_access_owner(request)
    if not isinstance(body, dict):
        raise HTTPException(400, "Choose assistant access")
    scope, approved_at = _paired_scope()
    choice = body.get("access")
    batch = "pending" in body
    if batch:
        listed = body.get("pending")
        if (set(body) != {"pending", "access"} or choice not in ("keep", "full")
                or not isinstance(listed, list) or not all(isinstance(cid, str) for cid in listed)):
            raise HTTPException(400, "Choose whether to give these assistants full access")
        seen = set(listed)
        targets = [key for key in _pending_access(scope, approved_at) if key in seen]
    else:
        if (set(body) - {"target", "access", "hours"} or not isinstance(body.get("target"), str)
                or choice not in ("full", "ask") or body.get("hours") not in (None, 24, 168)):
            raise HTTPException(400, "Choose Full access or Ask first")
        targets = [body["target"]]
    hours = body.get("hours")
    expires = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat() if hours else None
    try:
        for key in targets:
            where, _, cid = key.partition(":")
            if where == "remote" and scope:
                pc_home_callers.set_access(cid, scope, choice, approved_at=approved_at, expires=expires, pending_only=batch)
            elif where == "local":
                tasks.set_assistant_access(cid, choice, expires=expires, pending_only=batch)
            else:
                raise tasks.NotFound("Assistant not found on this computer")
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return {"pending": _pending_access(scope, approved_at)}


@router.get("/connect/pc-home/callers")
async def connect_list_pc_home_callers(request: Request):
    """이 PC 의 PC Home 으로 연결된 원격 개인 비서 봇 목록과 로컬 `pc-home` 연결의 요약. `limits` 는 이 PC 의 것 가운데 얼마만 쓰는가이고(`connection_reach.limits`) 모두 쓰면
    null 이다 - 봇의 것은 `pc-home` 의 범위에 그 봇에만 정한 범위를 얹은 것이다."""
    from backend import connection_reach, pc_home_callers, pc_home_forward, tasks

    try:
        _owner(request)

        def _read() -> dict[str, Any]:
            conn_id = pc_home_forward.DEFAULT_LOCAL_CONNECTION
            pc_conn = tasks.get_connection(conn_id)
            allow = (pc_conn or {}).get("allow") if isinstance(pc_conn, dict) else {}
            shared = connection_reach.limits(pc_conn)
            return {
                "callers": [{**caller, "limits": _limits(pc_conn, caller, shared)} for caller in bot_callers.with_pictures(pc_home_callers.list_callers())],
                "local_connection": {
                    "id": conn_id,
                    "exists": pc_conn is not None and not pc_conn.get("revoked_at"),
                    "limits": shared,
                    "workspace_roots": list(allow.get("workspace_roots") or []) if isinstance(allow, dict) else [],
                    "max_permission": (allow.get("max_permission") if isinstance(allow, dict) else None) or "plan",
                },
            }

        def _limits(pc_conn: Optional[dict[str, Any]], caller: dict[str, Any], shared: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
            if caller.get("assistant_access") in ("full", "ask"):
                return None
            if pc_conn is None or (caller["allowed_workspaces"] is None and caller["allowed_agents"] is None):
                return shared
            return connection_reach.limits(pc_conn, pc_home_callers.scoped_pc_connection(pc_conn, caller)["allow"])

        return JSONResponse(content=await asyncio.to_thread(_read), headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.put("/connect/pc-home/callers/{caller_id}")
async def connect_update_pc_home_caller(
    caller_id: str,
    request: Request,
    body: Any = Body(None),
    session: str = Depends(require_session),
):
    """이 PC 에서 특정 원격 봇의 이름 · 아이콘 · 계정 라벨 · 권한 단계 · 권한 상한 · 허용 워크스페이스/에이전트를 덮어쓴다(브라우저 세션 전용). `allow_all` 은 이 PC 의 에이전트 ·
    저장된 팀 · 등록된 프로젝트를 모두 쓰게 한다 - 이 봇에만 정해 둔 범위를 걷고, 원격 앱들이 함께 지나는 `pc-home` 연결도 모두로 바꾼다(D813). `picture` 는 주인이 고른 그림(data: URL)이고
    `none` 은 그림을 빼며 null 은 비서의 제 그림으로 돌아간다 - `bot` 이 있으면 그 연결을 나눠 쓰는 봇 하나의 것이다(D873)."""
    _ = session
    from backend import pc_home_callers, pc_home_forward, tasks

    try:
        _owner(request)
        data = _json_obj(body)
        allowed = {
            "name",
            "service",
            "account_label",
            "permission_tier",
            "full_access_expires_at",
            "full_access_hours",
            "allowed_workspaces",
            "allowed_agents",
            "allow_all",
            "max_permission",
            "add_workspace_root",
            "picture",
            "bot",
            "forget_bot",
        }
        if not data or (set(data) - allowed) or ("bot" in data and set(data) != {"bot", "picture"}):
            raise HTTPException(400, "Unsupported fields in PC Home caller update")
        everything = data.get("allow_all")
        if everything not in (None, True) or (everything and {"allowed_workspaces", "allowed_agents"} & set(data)):
            raise HTTPException(400, "allow_all is true and stands without allowed_workspaces and allowed_agents")
        if everything:
            data = {**data, "allowed_workspaces": None, "allowed_agents": None}

        exp = pc_home_callers._UNSET
        if "full_access_hours" in data:
            hours = data.get("full_access_hours")
            if hours is None or hours == 0:
                exp = None
            elif isinstance(hours, (int, float)) and not isinstance(hours, bool) and 1 <= hours <= 24 * 30:
                exp = (datetime.now(timezone.utc) + timedelta(hours=float(hours))).isoformat(timespec="seconds").replace("+00:00", "Z")
            else:
                raise HTTPException(400, "full_access_hours must be null, 0, or a number from 1 to 720")
        elif "full_access_expires_at" in data:
            exp = data.get("full_access_expires_at")

        def _apply() -> dict[str, Any]:
            if everything:
                tasks.set_connection_access(pc_home_forward.DEFAULT_LOCAL_CONNECTION, everything=True)
            if isinstance(data.get("add_workspace_root"), dict):
                root_spec = data["add_workspace_root"]
                tasks.set_connection_access(pc_home_forward.DEFAULT_LOCAL_CONNECTION, add_roots=[root_spec])
            picture = data.get("picture", pc_home_callers._UNSET)
            if isinstance(picture, str) and picture != pc_home_callers.NO_PICTURE:
                try:
                    picture = bot_callers.keep_picture(*bot_identity.decode_avatar(picture))
                except bot_identity.CallerError:
                    raise tasks.Invalid(NOT_A_PICTURE) from None
            return pc_home_callers.update_caller(
                caller_id,
                name=data["name"] if "name" in data else pc_home_callers._UNSET,
                service=data["service"] if "service" in data else pc_home_callers._UNSET,
                account_label=data["account_label"] if "account_label" in data else pc_home_callers._UNSET,
                permission_tier=data["permission_tier"] if "permission_tier" in data else pc_home_callers._UNSET,
                full_access_expires_at=exp,
                allowed_workspaces=data["allowed_workspaces"] if "allowed_workspaces" in data else pc_home_callers._UNSET,
                allowed_agents=data["allowed_agents"] if "allowed_agents" in data else pc_home_callers._UNSET,
                max_permission=data["max_permission"] if "max_permission" in data else pc_home_callers._UNSET,
                picture=picture,
                bot=data.get("bot"),
                forget_bot=data.get("forget_bot"),
            )

        [updated] = await asyncio.to_thread(lambda: bot_callers.with_pictures([_apply()]))
        return JSONResponse(content={"caller": updated}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/connect/pc-home/callers/{caller_id}/activity")
async def connect_pc_home_caller_activity(caller_id: str, request: Request, limit: int = 40):
    """이 PC 에서 특정 원격 봇이 연 대화의 최근 실행 기록."""
    from backend import pc_home_callers, tasks

    try:
        _owner(request)
        items = await asyncio.to_thread(pc_home_callers.caller_activity, caller_id, limit=limit)
        return JSONResponse(content={"caller_id": caller_id, "items": items}, headers={"Cache-Control": "no-store"})
    except ConnectError as exc:
        return _fail(exc)
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.put("/connect/pc-home/workspaces")
async def connect_update_pc_home_workspaces(
    request: Request,
    body: Any = Body(None),
    session: str = Depends(require_session),
):
    """로컬 `pc-home` 연결에 노출할 워크스페이스 뿌리 목록(`workspace_roots`)을 설정한다(브라우저 세션 전용)."""
    _ = session
    from backend import pc_home_forward, tasks

    try:
        _owner(request)
        data = _json_obj(body)
        if set(data) - {"workspace_roots", "max_permission"} or "workspace_roots" not in data:
            raise HTTPException(400, "The body holds workspace_roots and optional max_permission")

        def _save() -> dict[str, Any]:
            conn_id = pc_home_forward.DEFAULT_LOCAL_CONNECTION
            roots = tasks.normalize_roots(data.get("workspace_roots"))

            def _edit(doc: dict[str, Any]) -> dict[str, Any]:
                allow = dict(doc.get("allow") or {})
                allow["workspace_roots"] = roots
                if "max_permission" in data and data["max_permission"] is not None:
                    allow["max_permission"] = data["max_permission"]
                doc["allow"] = allow
                return doc

            saved, _ = tasks.edit_connection(conn_id, _edit, session=True, said="Updated PC Home workspaces")
            return saved

        saved = await asyncio.to_thread(_save)
        return JSONResponse(
            content={"connection": saved["id"], "workspace_roots": (saved.get("allow") or {}).get("workspace_roots") or []},
            headers={"Cache-Control": "no-store"},
        )
    except ConnectError as exc:
        return _fail(exc)
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
