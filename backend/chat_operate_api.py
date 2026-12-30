"""봇 대화(D587)의 라우트 — 연결 범위 `/api/connections/{conn_id}/chat/*` 여섯과 사람의 `/api/chat/sessions/{sid}/approve` · `reject` · `stop` 셋.

판정은 `backend/chat_operate.py` 한 곳이고, 이 파일은 HTTP 와 이벤트 루프(구동기 깨우기 · run 멈추기)를 잇는다.

- **연결의 라우트.** MCP 다리(`nabla mcp` · `nabla mcp call` · loopback HTTP)가 부른다. 연결 열쇠는 경로의 `conn_id` 가 자기 연결일 때만 열리고(`connection_keys.ROUTES` 의
  `chat_operate` 줄) 전역 토큰으로 온 다리 호출도 처리기가 연결 · 철회 · 능력 · 종류를 다시 잰다(`chat_operate.connection`). 남의 연결 · 남의 대화는 없는 것과 같은 404 다.
- **사람의 라우트.** 승인은 **브라우저 세션만**이다 — 승인 정책이 Off 여도 전역 토큰 · tailnet 신원은 403 `needs: "session"` 이다(D551 · D472 와 같은 문: 이 PC 에서 도는 봇은
  토큰 파일을 읽을 수 있어, 토큰이 사람으로 쳐지면 봇이 자기 지시를 스스로 승인한다). 거절 · 멈춤은 일을 줄이는 쪽이라 토큰도 된다. 연결 열쇠는 이 라우트에 닿지 못한다
  (열쇠 허용표에 없다).
- **사람의 개입(D595).** 사람의 메시지(`/messages`)와 돌려주기(`/release`)는 봇을 세게 하거나 승인 없이 일을 돌리므로 승인과 같은 문이다 - **브라우저 세션만**. 넘겨받기(`/takeover`)와 멈춤은 봇을 줄이는
  쪽이라 토큰도 된다. 연결 열쇠는 이 라우트들에 닿지 못한다.
- 본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) `chat_operate` 가 손으로 검증한다 — pydantic 의 422 가 입력을 되비추지 않게. 오류 문장은 영어 고정이다.
"""
from __future__ import annotations

import asyncio
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from backend import api_refusals, audit, chat_operate, open_work, pa_confirmation, pa_questions, pc_home_computers, storage, tasks
from backend.api_auth import HumanRequired, require_human

APPROVE_SESSION_ONLY = ("An instruction that a connection sent to a chat can be approved only from a browser session in the Nabla web app, "
                        "not with the API token or a connection key")

OWNER_SESSION_ONLY = ("A message to a bot's chat can be sent only from a browser session in the Nabla web app, "
                      "not with the API token or a connection key")
HAND_BACK_SESSION_ONLY = ("A bot's chat can be handed back only from a browser session in the Nabla web app, "
                          "not with the API token or a connection key")

router = APIRouter()


_http = api_refusals.http


def _after(value: Optional[str]) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise tasks.Invalid("after must be a whole number, the next_after of your previous chat_get") from None
    if number < 0:
        raise tasks.Invalid("after must be a whole number, the next_after of your previous chat_get")
    return number


def _wait_secs(value: Optional[str]) -> int:
    if value in (None, ""):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise tasks.Invalid(f"wait_secs must be a whole number from 0 to {chat_operate.WAIT_MAX}") from None
    if not 0 <= number <= chat_operate.WAIT_MAX:
        raise tasks.Invalid(f"wait_secs must be a whole number from 0 to {chat_operate.WAIT_MAX}")
    return number


WAIT_POLL_SECONDS = 0.5


def _close_flag(body: Any) -> bool:
    if body is None:
        return False
    if not isinstance(body, dict) or set(body) - {"close"} or not isinstance(body.get("close", False), bool):
        raise tasks.Invalid("The body holds close (true or false)")
    return body.get("close", False)


def _decision(body: Any, *, with_scope: bool) -> tuple[str, str]:
    fields = {"request_id", "scope"} if with_scope else {"request_id"}
    if not isinstance(body, dict) or set(body) - fields or not isinstance(body.get("request_id"), str):
        raise tasks.Invalid("The body holds " + " and ".join(sorted(fields)))
    scope = body.get("scope", "message")
    return body["request_id"], scope


def _checked_connection(conn_id: str) -> dict[str, Any]:
    from backend import connection_capabilities as groups, pc_home

    if not tasks.valid_connection_id(conn_id):
        raise tasks.NotFound(chat_operate.NO_CONNECTION)
    conn, unreadable = tasks.get_connection_checked(conn_id)
    if unreadable:
        raise pc_home.HomeRecordsUnavailable("Nabla could not read its workspace connection records. Try again in a moment")
    if conn is None:
        raise tasks.NotFound(chat_operate.NO_CONNECTION)
    if conn.get("revoked_at"):
        raise tasks.Forbidden(chat_operate.REVOKED)
    if not groups.capability_on(conn.get("can"), conn.get("kind"), chat_operate.CAPABILITY):
        raise tasks.Forbidden(chat_operate.NOT_ENABLED)
    return conn


def _local_chat_options(conn: dict[str, Any]) -> dict[str, Any]:
    from backend import pc_home, roster

    try:
        with roster.strict_io():
            out = chat_operate.options(conn)
    except OSError as exc:
        raise pc_home.HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc
    if conn.get("tenant") and not out["agents"]:              # 원격 앱의 에이전트는 그 사람의 PC 에 있다 - 여기까지 왔으면 짝지은 PC 가 없다
        out["note"] = pc_home.NOT_PAIRED
    return out


def _local_chat_start(conn: dict[str, Any], body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    from backend import pc_home, roster

    try:
        with roster.strict_io():
            return chat_operate.start(conn, body)
    except tasks.Forbidden as exc:
        if str(exc) == chat_operate.AGENT_NOT_ALLOWED and _local_chat_options(conn)["note"] == pc_home.NOT_PAIRED:
            raise tasks.Conflict(pc_home.NOT_PAIRED) from None
        raise
    except OSError as exc:
        raise pc_home.HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc


# ── 연결의 라우트 ──────────────────────────────────────────────────────────────────────────
@router.get("/connections/{conn_id}/chat/agents")
async def chat_agents(conn_id: str, computer: Optional[str] = None):
    """`chat_agents` — 이 연결이 대화할 수 있는 에이전트 · 작업 폴더 이름 · 권한 상한 · 한도."""
    try:
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        route = await pc_home_computers.route(conn, computer)
        if route is not None:
            data = (await route.call("chat_agents", {}))["data"]
            if isinstance(data, dict) and "caller_policy" in data:
                data = {k: v for k, v in data.items() if k != "caller_policy"}
            return route.told(data, listing=True)
        return await asyncio.to_thread(_local_chat_options, conn)
    except tasks.TaskError as exc:
        raise _http(exc) from None


def _can_read_network_mail(request: Request, conn: dict, *, include_network: Optional[str] = None) -> bool:
    """Only callers with messaging read authorization (connection `messages` capability, OAuth `nabla:messages:read`
    scope AND effective `check_inbox` tool authorization) may see Nabla network mail or unread counts."""
    from backend import connection_capabilities

    if isinstance(include_network, str) and include_network.strip().lower() in ("0", "false", "no"):
        return False
    if not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "messages"):
        return False
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") == "oauth":
        granted = set(str(auth.get("scope") or "").split())
        tools = set(auth.get("tools") or ())
        return "nabla:messages:read" in granted and "check_inbox" in tools
    return True


async def _chats(conn_id: str, status: Any, limit: Any, computer: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """(연결, 이 앱이 연 대화의 목록) - 그 사람의 컴퓨터에 있으면 거기서 읽는다."""
    conn = await asyncio.to_thread(_checked_connection, conn_id)
    route = await pc_home_computers.route(conn, computer)
    if route is None:
        return conn, await asyncio.to_thread(chat_operate.listing, conn, status=status, limit=limit)
    out = (await route.call("chat_list", {"status": status, "limit": limit}))["data"]
    if not isinstance(out, dict) or not isinstance(out.get("chats"), list):
        return conn, out
    rows = [row for row in out["chats"] if isinstance(row, dict)]
    route.remember(*(row.get("session_id") for row in rows))
    if pa_confirmation.is_personal_assistant(conn):
        rows = [pa_confirmation.stamp_execution(row, row, caller=conn) for row in rows]
    return conn, route.told({**out, "chats": rows}, listing=True)


async def own_chats(conn_id: str, auth: Optional[dict[str, Any]], computer: Any = None) -> dict[str, Any]:
    """스레드 목록에 곁들일 이 앱의 대화(D870, `open_work.with_chats`) - 대화를 쓰지 않는 앱이거나 지금 읽지 못하면 빈 답이다. 곁들이는 것이라 스레드의 답을 막지 않는다.
    그사이 주인이 그 컴퓨터를 닫은 것(`pc_home_computers.closed`)만 거절로 올려, 먼저 읽은 스레드도 나가지 않게 한다."""
    from backend.agent_directory import oauth_allows

    if not oauth_allows(auth, "nabla:read", "chat_list"):
        return {}
    try:
        async with asyncio.timeout(pc_home_computers.SEEK_SECONDS):
            return (await _chats(conn_id, None, str(chat_operate.LIST_MAX), computer))[1]
    except tasks.TaskError as exc:
        if pc_home_computers.closed(exc):
            raise
        return {}
    except TimeoutError:
        return {}


@router.get("/connections/{conn_id}/chat/sessions")
async def chat_list(
    conn_id: str,
    request: Request,
    status: Optional[str] = None,
    limit: Optional[str] = None,
    include_network: Optional[str] = None,
    scope: Optional[str] = None,
    computer: Optional[str] = None,
):
    """`chat_list` — 이 연결이 연 대화, 최신순. `status` 는 쉼표로 여럿, `limit` 기본 20 최대 50(글로 받아 판정한다 — 422 가 아니라 400).
    `scope` 가 `mcp` 면 그것뿐이고, 적지 않으면 Nabla 에 열린 스레드의 수를 함께 말하며, `app` 이면 그 스레드들을 준다(D870)."""
    from backend import assistant_threads_api

    auth = getattr(request.state, "nabla_auth", None)
    try:
        scope, most = open_work.checked(scope), open_work.most(limit)
        if scope == "app":
            conn = await asyncio.to_thread(_checked_connection, conn_id)
            found = await assistant_threads_api.open_threads(conn_id, auth, computer)
            out = {"chats": [], "total": 0, **(open_work.with_threads({}, found) if isinstance(found, str) else open_work.threads_in(found, scope, most))}
        else:
            conn, out = await _chats(conn_id, status, limit, computer)
            if scope == "all":
                out = open_work.with_threads(out, await assistant_threads_api.open_threads(conn_id, auth, computer))
    except tasks.TaskError as exc:
        raise _http(exc) from None
    # Nabla network(D592) — 메시징 읽기 권한이 있을 때만 같은 구역의 대기 메일 수를 싣는다
    if _can_read_network_mail(request, conn, include_network=include_network):
        from backend import network_mail

        for row in out.get("chats") or []:
            waiting = await asyncio.to_thread(
                lambda sid=row.get("session_id"), c=conn: sum(1 for m in network_mail.chat_mail(sid, conn=c) if m.get("state") == "queued")
            )
            if waiting:
                row["network_unread"] = waiting
    return out


def _apply_pc_caller_policy(conn: dict[str, Any], payload: Any) -> dict[str, Any]:
    """이 PC 에서 소유자가 설정한 로컬 권한 단계 덮어쓰기(`caller_policy`)가 있으면 게이트웨이 판정에도 즉시 반영한다."""
    if not isinstance(payload, dict):
        return conn
    pol = payload.get("caller_policy")
    if not isinstance(pol, dict) or not pol.get("override_tier_set"):
        return conn
    tier = pol.get("permission_tier")
    if not pa_confirmation.valid_permission_tier(tier):
        return conn
    merged = dict(conn)
    merged["permission_tier"] = tier
    merged["full_access_expires_at"] = pol.get("full_access_expires_at")
    return merged


def _strip_pa_start_args(checked_body: dict[str, Any]) -> tuple[dict[str, Any], Any, str]:
    human_confirmed = checked_body.get("human_confirmed")
    if human_confirmed not in (None, True, False):
        raise tasks.Invalid("human_confirmed must be true or false")
    confirmation_id = checked_body.get("confirmation_id")
    alias_agent = checked_body.get("agent")
    if alias_agent is not None and checked_body.get("agent_id") is not None and alias_agent != checked_body.get("agent_id"):
        raise tasks.Invalid("agent and agent_id must match when both are given")
    clean = {k: v for k, v in checked_body.items() if k not in ("confirmation_id", "human_confirmed", "agent")}
    if alias_agent is not None and "agent_id" not in clean:
        clean["agent_id"] = alias_agent
    agent_id = clean.get("agent_id")
    if not isinstance(agent_id, str) or not tasks._AGENT_ID.fullmatch(agent_id):
        raise tasks.Invalid(chat_operate.AGENT_NOT_ALLOWED)
    return clean, confirmation_id, agent_id


def _strip_pa_send_args(checked_body: dict[str, Any]) -> tuple[dict[str, Any], Any, Optional[str], Optional[str], Optional[str]]:
    human_confirmed = checked_body.get("human_confirmed")
    if human_confirmed not in (None, True, False):
        raise tasks.Invalid("human_confirmed must be true or false")
    confirmation_id = checked_body.get("confirmation_id")
    for key, raw_val in (("agent", checked_body.get("agent")), ("model", checked_body.get("model")), ("effort", checked_body.get("effort"))):
        if raw_val is not None and (not isinstance(raw_val, str) or not raw_val.strip() or len(raw_val) > 120):
            raise tasks.Invalid(f"{key} must be a non-empty string")
    override_agent = checked_body["agent"].strip() if isinstance(checked_body.get("agent"), str) else None
    override_model = checked_body["model"].strip() if isinstance(checked_body.get("model"), str) else None
    override_effort = checked_body["effort"].strip() if isinstance(checked_body.get("effort"), str) else None
    clean = {
        k: v for k, v in checked_body.items()
        if k not in ("confirmation_id", "human_confirmed", "agent", "model", "effort")
    }
    return clean, confirmation_id, override_agent, override_model, override_effort


@router.post("/connections/{conn_id}/chat/sessions")
async def chat_start(conn_id: str, request: Request, body: Any = Body(None)):
    """`chat_start` — 대화 하나와 첫 지시. 개인 비서에게는 먼저 사람에게 물을 말과 확인 번호를 주고, 그 번호로 다시 부르면 곧바로 돈다. 그 밖의 연결은 사람의 승인을
    기다린다(`pending_approval`). 같은 request_id 의 같은 시작은 같은 대화다. `computer` 는 연결된 컴퓨터 가운데 어디서 할지다(D870)."""
    route = None
    try:
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        is_pa = pa_confirmation.is_personal_assistant(conn)
        start_allowed = ("request_id", "agent_id", "message", "workspace", "permission", "model", "effort", "title", "caller", "client", "computer")
        if is_pa:
            start_allowed = (*start_allowed, "confirmation_id", "human_confirmed", "agent")
            start_required = ("request_id", "message") if isinstance(body, dict) and body.get("agent") is not None else ("request_id", "agent_id", "message")
        else:
            start_required = ("request_id", "agent_id", "message")
        checked_body = chat_operate._only(body, start_allowed, start_required)
        req_id = chat_operate._request_id(checked_body["request_id"])
        checked_body = dict(checked_body)
        route = await pc_home_computers.route(conn, checked_body.pop("computer", None))
        if route is not None:
            from backend import bot_callers

            forward_body = dict(checked_body)
            resolved_exec: Optional[dict[str, Any]] = None
            gate_conn = conn
            if is_pa:
                forward_body, confirmation_id, agent_id = _strip_pa_start_args(checked_body)
                text = chat_operate._message(forward_body["message"])
                ref = tasks.parse_workspace_ref(forward_body.get("workspace"))
                permission = forward_body.get("permission") or chat_operate.DEFAULT_PERMISSION
                model, effort = forward_body.get("model"), forward_body.get("effort")
                title = forward_body.get("title")
                claim = bot_callers.claim(forward_body.get("caller"), forward_body.get("client"))
                # PC 에서 읽지 못하면 여기서 끝난다 - 모델을 모르는 채 물으면 시작하지 못할 일을 사람에게 묻고, 이미 받은 답은 "모델이 바뀌었다" 며 버린다
                opts_data = (await route.call("chat_agents", {})).get("data")
                gate_conn = _apply_pc_caller_policy(conn, opts_data)
                if confirmation_id in (None, ""):           # 답을 받은 다시 부르기는 PC 가 잰다 - 이미 시작한 대화를 돌려줄 수도 있다
                    chat_operate.check_listed(opts_data, agent_id, model, effort, permission, ref)
                if model and effort:
                    resolved_exec = pa_confirmation.format_execution({"agent": agent_id, "model": model, "effort": effort})
                elif isinstance(opts_data, dict):
                    resolved_exec = pa_confirmation.resolve_execution_from_agents_list(
                        opts_data, agent_id, model=model, effort=effort,
                    )
                else:
                    resolved_exec = pa_confirmation.format_execution({
                        "agent": agent_id, "model": model or "default", "effort": effort or "default",
                    })
                pa_conf = await asyncio.to_thread(
                    pa_confirmation.enforce_pa_gate,
                    gate_conn,
                    tool="chat_start",
                    args_for_hash={
                        "agent_id": agent_id,
                        "message": text,
                        "workspace": ref,
                        "permission": permission,
                        "model": model,
                        "effort": effort,
                        "title": title,
                        "caller": claim,
                        **route.key(),
                    },
                    execution=resolved_exec,
                    confirmation_id=confirmation_id,
                    request_id=req_id,
                    agent_id=agent_id,
                    workspace_ref=ref,
                    question=pa_questions.chat(pa_questions.who(resolved_exec, pa_questions.names_in(opts_data)), ref, text, permission),
                )
                if pa_conf is not None:
                    forward_body["pa_confirmation"] = pa_conf
            data = (await route.call("chat_start", forward_body, request_id=req_id))["data"]
            if isinstance(data, dict):
                route.remember(data.get("session_id"))
                if is_pa:
                    data = pa_confirmation.stamp_execution(data, data, caller=gate_conn, fallback=resolved_exec)
            return route.told(data)
        doc, created = await asyncio.to_thread(_local_chat_start, conn, checked_body)
    except pa_confirmation.ConfirmationRequired as exc:
        return route.told(exc.response) if route is not None else exc.response
    except tasks.TaskError as exc:
        raise _http(exc) from None
    if chat_operate.status_of(doc) == "queued":
        chat_operate.wake(request.app, doc["id"])
    return {**chat_operate.bot_view(doc, conn_id), "created": created}


@router.get("/connections/{conn_id}/chat/sessions/{sid}")
async def chat_get(
    conn_id: str,
    sid: str,
    request: Request,
    after: Optional[str] = None,
    wait_secs: Optional[str] = None,
    include_network: Optional[str] = None,
):
    """`chat_get` — 상태 · 기다리는 지시 · 도는 차례 · 대화록 한 쪽(`after` 로 이어 읽는다). 재시작으로 끊긴 대화면 구동기를 깨운다.
    `wait_secs`(최대 30초)가 있으면 대기 · 실행 중일 때 새 메시지가 생기거나 `idle`/`closed` 가 될 때까지 기다린다(기다리는 동안에도 연결과 자격을 다시 잰다)."""
    recheck = getattr(request.state, "nabla_recheck", None)
    try:
        start_at = _after(after)
        wait = _wait_secs(wait_secs)
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        route = await pc_home_computers.route(conn)
        if route is not None:
            view = (await route.call("chat_get", {"sid": sid, "after": start_at, "wait": wait}, item=sid))["data"]
            if isinstance(view, dict) and "caller_policy" in view:
                view = {k: v for k, v in view.items() if k != "caller_policy"}
            if pa_confirmation.is_personal_assistant(conn) and isinstance(view, dict):
                view = pa_confirmation.stamp_execution(view, view, caller=conn)
            mail_pc: list = []
            if _can_read_network_mail(request, conn, include_network=include_network):
                from backend import network_mail

                mail_pc = await asyncio.to_thread(network_mail.chat_mail, sid, conn=conn)
            return route.told({**view, **({"network": mail_pc} if mail_pc else {})})
        doc = await asyncio.to_thread(chat_operate.read_owned, sid, conn)
        chat_operate.wake_if_waiting(request.app, doc)
        if wait > 0:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait
            baseline = start_at if start_at is not None else len(doc.get("messages") or [])
            while (chat_operate.status_of(doc) in ("pending_approval", "queued", "running")
                   and len(doc.get("messages") or []) <= baseline
                   and loop.time() < deadline):
                if await request.is_disconnected():
                    break
                await asyncio.sleep(WAIT_POLL_SECONDS)
                if recheck is not None:
                    refused = await asyncio.to_thread(recheck)
                    if refused is not None:
                        raise HTTPException(refused[0], refused[1])
                conn = await asyncio.to_thread(_checked_connection, conn_id)
                doc = await asyncio.to_thread(chat_operate.read_owned, sid, conn)
                chat_operate.wake_if_waiting(request.app, doc)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    # Nabla network(D592) — 메시징 읽기 권한(`messages` 능력 · OAuth `nabla:messages:read` · `check_inbox` 도구 권한)이 모두 있는 호출자에게만 이 대화의 메일을 싣는다
    mail: list = []
    if _can_read_network_mail(request, conn, include_network=include_network):
        from backend import network_mail

        mail = await asyncio.to_thread(network_mail.chat_mail, sid, conn=conn)
    return {**chat_operate.bot_view(doc, conn_id, after=start_at), **({"network": mail} if mail else {})}


@router.post("/connections/{conn_id}/chat/sessions/{sid}/messages")
async def chat_send(conn_id: str, sid: str, request: Request, body: Any = Body(None)):
    """`chat_send` — 다음 지시를 큐 끝에. 사람이 이미 답한 비서의 대화나 상시 허락이 산 대화면 곧바로 돌고, 아니면 사람의 승인을 기다린다. 같은 request_id 의 같은 지시는 처음 것이다."""
    route = None
    try:
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        is_pa = pa_confirmation.is_personal_assistant(conn)
        send_allowed = ("request_id", "message", "caller", "client")
        if is_pa:
            send_allowed = (*send_allowed, "confirmation_id", "human_confirmed", "agent", "model", "effort")
        checked_body = chat_operate._only(body, send_allowed, ("request_id", "message"))
        req_id = chat_operate._request_id(checked_body["request_id"])
        route = await pc_home_computers.route(conn)
        if route is not None:
            from backend import bot_callers

            forward_body = dict(checked_body)
            resolved_exec: Optional[dict[str, Any]] = None
            gate_conn = conn
            if is_pa:
                forward_body, confirmation_id, ov_agent, ov_model, ov_effort = _strip_pa_send_args(checked_body)
                text = chat_operate._message(forward_body["message"])
                claim = bot_callers.claim(forward_body.get("caller"), forward_body.get("client"))
                pa_conf: Optional[dict[str, Any]] = None
                sess_res = await route.call("chat_get", {"sid": sid, "after": 0, "wait": 0}, item=sid)
                sess_view = sess_res.get("data") if isinstance(sess_res.get("data"), dict) else {}
                gate_conn = _apply_pc_caller_policy(conn, sess_view)
                sess_agent = (sess_view.get("agent") or {}).get("agent_id") if isinstance(sess_view.get("agent"), dict) else None
                sess_model = sess_view.get("model")
                sess_effort = sess_view.get("effort")
                resolved_exec = pa_confirmation.format_execution({
                    "agent": sess_agent or "default",
                    "model": sess_model or "default",
                    "effort": sess_effort or "default",
                })
                if (
                    (ov_agent is not None and ov_agent != sess_agent)
                    or (ov_model is not None and ov_model not in (sess_model, resolved_exec["model"]))
                    or (ov_effort is not None and ov_effort not in (sess_effort, resolved_exec["effort"]))
                ):
                    raise tasks.Invalid(
                        "A chat keeps the agent, model and effort chosen at chat_start; start a new chat to change them"
                    )
                eff_tier = pa_confirmation.effective_permission_tier(
                    gate_conn, agent_id=sess_agent, workspace_ref=sess_view.get("workspace"),
                )
                if not pa_confirmation.tier_requires_confirmation(eff_tier):
                    pa_conf = {
                        "mode": eff_tier,
                        "permission_tier": eff_tier,
                        "confirmed_at": chat_operate._iso(chat_operate._now()),
                        "execution": resolved_exec,
                    }
                else:
                    pa_conf = pa_confirmation.allowed_before(sess_view, resolved_exec) if confirmation_id in (None, "") else None
                    if pa_conf is None:
                        pa_conf = await asyncio.to_thread(
                            pa_confirmation.enforce_pa_gate,
                            gate_conn,
                            tool="chat_send",
                            args_for_hash={"session_id": sid, "message": text, "caller": claim},
                            execution=resolved_exec,
                            confirmation_id=confirmation_id,
                            request_id=req_id,
                            agent_id=sess_agent,
                            workspace_ref=sess_view.get("workspace"),
                            question=pa_questions.chat_message(
                                str(sess_view.get("title") or ""), text,
                                pa_questions.who(resolved_exec, pa_questions.names_in({"agents": [sess_view.get("agent")]}))),
                        )
                if pa_conf is not None:
                    forward_body["pa_confirmation"] = pa_conf
            data = (await route.call("chat_send", {"sid": sid, "body": forward_body}, item=sid, request_id=req_id))["data"]
            if is_pa and isinstance(data, dict):
                data = pa_confirmation.stamp_execution(data, data, caller=gate_conn, fallback=resolved_exec)
            return route.told(data)
        doc, created = await asyncio.to_thread(chat_operate.send, conn, sid, checked_body)
    except pa_confirmation.ConfirmationRequired as exc:
        return route.told(exc.response) if route is not None else exc.response
    except tasks.TaskError as exc:
        raise _http(exc) from None
    chat_operate.wake(request.app, doc["id"])
    return {**chat_operate.bot_view(doc, conn_id), "created": created}


@router.post("/connections/{conn_id}/chat/sessions/{sid}/stop")
async def chat_stop(conn_id: str, sid: str, request: Request, body: Any = Body(None)):
    """`chat_stop` — 도는 차례를 멈추고 기다리는 이 봇의 지시를 거둔다(사람의 줄은 건드리지 않는다, D595). `close` 면 대화를 닫는다(더 받지 않는다). 몇 번을 불러도 같다."""
    try:
        close = _close_flag(body)
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        route = await pc_home_computers.route(conn)
        if route is not None:
            return route.told((await route.call("chat_stop", {"sid": sid, "close": close}, item=sid,
                                                request_id=f"stop-{secrets.token_hex(12)}-{int(close)}"))["data"])
        doc, run_id = await asyncio.to_thread(chat_operate.bot_stop, conn, sid, close=close)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    stopped = chat_operate.stop_run(request.app, run_id)       # 루프 스레드에서 — `Launchers.stop` 의 규칙
    audit.record("chat_operate_stopped", "A connection stopped its chat", data_root=storage.root(),
                 actor={"type": "connection", "id": conn_id}, detail={"session": sid, "closed": close, "run_stopped": stopped},
                 connection=conn_id, task_id=f"chat:{sid}", origin=chat_operate.audit_origin(doc))
    return {**chat_operate.bot_view(doc, conn_id), "stopped_run": stopped}


def _settle_args(body: Any) -> tuple[bool, str]:
    if body is None:
        return True, ""
    if not isinstance(body, dict) or set(body) - {"settled", "summary"}:
        raise tasks.Invalid("Request body accepts only settled (boolean) and optional summary (string)")
    settled = body.get("settled", True)
    if not isinstance(settled, bool):
        raise tasks.Invalid("settled must be true or false")
    raw_summary = body.get("summary")
    if raw_summary is None:
        summary = ""
    elif isinstance(raw_summary, str):
        summary = raw_summary.strip()[:300]
    else:
        raise tasks.Invalid("summary must be a string")
    return settled, summary


@router.post("/connections/{conn_id}/chat/sessions/{sid}/settle")
async def chat_settle(conn_id: str, sid: str, request: Request, body: Any = Body(None)):
    """`chat_settle` — 끝난 대화를 비파괴적으로 settle(닫기·정리)하거나 다시 연다(`settled: false`). 도는 차례나 대기 지시가 있으면 거절한다."""
    try:
        settled, summary = _settle_args(body)
        conn = await asyncio.to_thread(_checked_connection, conn_id)
        route = await pc_home_computers.route(conn)
        if route is not None:
            data = (await route.call("chat_settle", {"sid": sid, "settled": settled, "summary": summary}, item=sid,
                                     request_id=f"settle-{secrets.token_hex(12)}-{int(settled)}"))["data"]
            if pa_confirmation.is_personal_assistant(conn) and isinstance(data, dict):
                data = pa_confirmation.stamp_execution(data, data, caller=conn)
            return route.told(data)
        doc = await asyncio.to_thread(chat_operate.bot_settle, conn, sid, settled=settled, summary=summary)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return chat_operate.bot_view(doc, conn_id)


# ── 사람의 라우트 ──────────────────────────────────────────────────────────────────────────
@router.post("/chat/sessions/{sid}/approve")
async def approve_chat(sid: str, request: Request, body: Any = Body(None), proof: dict = Depends(require_human)):
    """봇의 지시를 승인한다 — `{request_id, scope: message | chat}`. 브라우저 세션만(D551): 토큰 · tailnet 신원은 승인 정책과 상관없이 403 `needs: "session"` 이다.
    `chat` 은 그 대화의 이 봇 지시를 상시 허락한다(`chat_operate.GRANT_TTL`). 승인하면 구동기를 깨운다."""
    if proof.get("by") != "session":
        raise HumanRequired(403, "session", APPROVE_SESSION_ONLY)
    try:
        request_id, scope = _decision(body, with_scope=True)
        doc = await asyncio.to_thread(chat_operate.decide, sid, request_id, approve=True, scope=scope)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    chat_operate.wake(request.app, sid)
    return chat_operate.owner_doc(doc)


@router.post("/chat/sessions/{sid}/reject")
async def reject_chat(sid: str, body: Any = Body(None)):
    """봇의 지시 하나를 거절한다 — `{request_id}`. 그 지시는 대화록에 `rejected` 답 줄로 남고 봇은 `chat_get` 으로 안다."""
    try:
        request_id, _scope = _decision(body, with_scope=False)
        doc = await asyncio.to_thread(chat_operate.decide, sid, request_id, approve=False)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return chat_operate.owner_doc(doc)


@router.post("/chat/sessions/{sid}/stop")
async def stop_chat(sid: str, request: Request, body: Any = Body(None)):
    """사람의 멈춤 — 도는 차례를 멈추고 기다리는 지시를 거둔다. `close` 면 대화를 닫는다(봇이 더 보내지 못한다)."""
    try:
        close = _close_flag(body)
        doc, run_id = await asyncio.to_thread(chat_operate.withdraw, sid, close=close, by="owner", reason="Closed by the owner" if close else "")
    except tasks.TaskError as exc:
        raise _http(exc) from None
    stopped = chat_operate.stop_run(request.app, run_id)
    audit.record("chat_operate_stopped", "The owner stopped a bot's chat", data_root=storage.root(),
                 detail={"session": sid, "closed": close, "run_stopped": stopped},
                 connection=chat_operate.audit_origin(doc)["connection"], task_id=f"chat:{sid}")
    return {**chat_operate.owner_doc(doc), "stopped_run": stopped}


@router.post("/chat/sessions/{sid}/messages")
async def owner_message(sid: str, request: Request, body: Any = Body(None), proof: dict = Depends(require_human)):
    """사람의 지시(D595) - `{request_id, message, interrupt?}`. 큐에서 봇의 지시 앞에 서고 승인이 필요 없다. 브라우저 세션만: 이 PC 의 봇은 토큰 파일을 읽을 수 있어, 토큰이 사람으로 쳐지면 봇이 사람 행세로
    자기 일을 승인 없이 돌린다. 기본은 도는 차례를 기다리고, `interrupt` 면 도는 차례를 멈추고 이 지시를 곧바로 돌린다."""
    if proof.get("by") != "session":
        raise HumanRequired(403, "session", OWNER_SESSION_ONLY)
    try:
        doc, created, run_id = await asyncio.to_thread(chat_operate.owner_send, sid, body)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    stopped = chat_operate.stop_run(request.app, run_id)        # 루프 스레드에서 - `Launchers.stop` 의 규칙
    chat_operate.wake(request.app, sid)
    return {**chat_operate.owner_doc(doc), "created": created, "stopped_run": stopped}


@router.post("/chat/sessions/{sid}/takeover")
async def take_over_chat(sid: str, request: Request):
    """사람이 대화를 넘겨받는다(D595) - 봇의 기다리는 지시를 거두고 봇의 도는 차례를 멈춘 뒤 봇의 새 지시를 막는다. 봇을 줄이는 쪽이라 토큰도 된다. 몇 번을 불러도 같다."""
    try:
        doc, run_id = await asyncio.to_thread(chat_operate.take_over, sid)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    stopped = chat_operate.stop_run(request.app, run_id)
    chat_operate.wake(request.app, sid)
    return {**chat_operate.owner_doc(doc), "stopped_run": stopped}


@router.post("/chat/sessions/{sid}/release")
async def hand_back_chat(sid: str, proof: dict = Depends(require_human)):
    """사람이 대화를 봇에게 돌려준다(D595) - 봇이 다시 지시를 보낼 수 있다(지시마다 승인은 그대로). 봇을 세게 하는 쪽이라 브라우저 세션만."""
    if proof.get("by") != "session":
        raise HumanRequired(403, "session", HAND_BACK_SESSION_ONLY)
    try:
        doc = await asyncio.to_thread(chat_operate.hand_back, sid)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return chat_operate.owner_doc(doc)


@router.post("/chat/sessions/{sid}/settle")
async def settle_chat(sid: str, body: Any = Body(None)):
    """사람의 settle / 다시 열기 — 앱 스레드 목록과 봇 MCP `chat_settle` 이 같은 상태를 공유한다."""
    try:
        settled, summary = _settle_args(body)
        doc = await asyncio.to_thread(chat_operate.settle, sid, settled=settled, by="owner", summary=summary)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    return chat_operate.owner_doc(doc)
