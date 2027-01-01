"""Nabla 가 만든 엔진 스레드의 주인 라우트(D651 3단계 - 설계 §5.1 · §4.8) — TUI 의 대화, Inbox 의 엔진 줄, 상대 목록.

판정과 엔진 호출은 `backend/engine_threads.py`, 기다리는 요청의 표는 `backend/engine_watch.py`(`app.state.engine_watch`)다. 이 파일은 HTTP 를 잇는다.
본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) 손으로 검증한다 - pydantic 의 422 가 입력을 되비추지 않게. 오류는 계약의 꼴 `{"error": {code, message, hint?},
"detail"}` 이다.

| 라우트 | 능력(`route_capabilities`) | 문 |
|---|---|---|
| `GET /api/engine/threads`(`?caller=tui\\|task\\|routine` · `?active=1`) | host | 이 PC 주인의 자격(토큰 · 브라우저 세션 · D180 tailnet) - `active=1` 은 엔진에 지금 물은 도는 차례(셸의 끝내기 물음) |
| `POST /api/engine/threads` | run · local_runner | 주인 · 이 PC - TUI 의 새 대화(호출자 tui, 도장 person) |
| `GET /api/engine/threads/{thread_id}` | host | 주인 - 엔진의 ThreadView 와 Nabla 의 기록 한 줄 |
| `POST /api/engine/threads/{thread_id}/messages` | run · local_runner | 주인 · 이 PC - TUI 스레드의 다음 말(Task · Routine 의 스레드는 409 - Chat 에서 연다) |
| `POST /api/engine/threads/{thread_id}/stop` | run · local_runner | 주인 · 이 PC - `runId` 면 그 차례만(Esc), 없으면 Stop |
| `GET /api/engine/requests` | host | 주인 - 감시자의 기다리는 요청 표 |
| `POST /api/engine/threads/{thread_id}/requests/{request_id}` | host | 넓히는 답(accept · 글 답)은 `require_human`, 연결의 Task 나 Routine 의 스레드면 브라우저 세션만(D551 · D472 · D823 - 토큰을 읽는 에이전트가 자기 일을 스스로 승인하지 못하게). 일을 줄이는 답(decline · cancel)은 주인의 자격이면 된다 |
| `GET /api/engine/open-cards` | host | 이 PC 의 브라우저 세션 - 답을 받지 못해 Inbox 에 서는 계획 · 질문 카드(D912) |
| `POST /api/engine/open-cards/dismiss` | host | 이 PC 의 브라우저 세션 · `require_human` - 카드를 Inbox 에서만 내린다(D912) |
| `GET /api/engine/targets` | host | 주인 - TUI 의 상대 목록(엔진에서 돌 수 없는 줄은 까닭과 함께) |
| `POST` · `GET` · `DELETE /api/engine/rest` | host | 주인 · 이 PC - 업데이트 앞에 도는 대화를 걸음 사이에서 쉬게 하기 · 지금 상태 · 그만 쉬기(셸이 부른다, D903) |

LAN 요청 · 계정 세션 · 연결 열쇠는 이 문에 닿지 못한다 - 미들웨어(`ApiAuth` · `route_capabilities`)가 먼저 닫고 처리기가 자격의 종류를 다시 잰다.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from backend import approval_policy, audit, chat_engine, engine_threads, ingress
from backend.api_auth import own_device, require_human, require_session
from backend.chat_engine import EngineError

router = APIRouter()

_CREATE_KEYS = {"agent", "workspace", "title", "permission", "model", "effort", "text", "requestKey"}
_MESSAGE_KEYS = {"text", "mode", "requestKey"}
_ANSWER_KEYS = {"decision", "feedback", "answers"}
_EFFORT_RE = re.compile(r"^[a-z]{1,16}$")
DEFAULT_PERMISSION = "research"           # 고르지 않은 대화는 엔진의 가장 좁은 모드(approval-required)다(owner 결정 2026-10-29 - 엔진의 프로젝트 기본을 따르지 않는다)
LIST_DEFAULT, LIST_MAX = 100, 500         # 목록은 새로운 기록부터 - 기록은 쌓인다(끝난 Task 의 스레드도 남는다)
#: 사람이 앞에 없이 도는 스레드 - 터미널에서 이어 쓰지 않고, 넓히는 답은 브라우저 세션만 한다
UNATTENDED = {"task": {"send": "This conversation belongs to a Nabla task. Open it in Chat to add to it.",
                       "answer": "Answer this from the Nabla app on this computer. A delegated task's requests need a browser session."},
              "routine": {"send": "This conversation belongs to a Routine. Open it in Chat to add to it.",
                          "answer": "Answer this from the Nabla app on this computer. A Routine's requests need a browser session."}}


def _fail(exc: EngineError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def _owner(request: Request) -> dict[str, Any]:
    """이 PC 주인의 자격(토큰 · 브라우저 세션 · D180 tailnet 신원)만 - 연결 열쇠 · 기억 열쇠 · 계정 세션은 이 문을 쓰지 않는다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in ("session", "token", "tailnet"):
        raise EngineError(403, "owner_only", "Only this computer's owner can use Nabla's chat engine conversations")
    return auth


def _here(request: Request) -> None:
    """만들기 · 보내기 · 멈춤은 이 PC 의 루프백에서만이다(계약 5 의 `this computer`) - LAN · tailnet 리스너가 넘긴 요청과 프록시 · 터널의 흔적이 있는 요청은
    토큰이 있어도 403 이다. 판정은 엔진 라우트 · embed 의 `chat_engine_api._on_this_computer` 와 같은 세 줄(서버가 본 TCP 상대)이다. 그 도우미를 부르지 않고
    여기 다시 적는 것은 가드를 품은 도우미를 파일 너머로 부르지 않는 D610 감사 때문이다 - 두 판정이 같다는 것은 시험이 잰다(한쪽을 바꾸면 다른 쪽도)."""
    scope = request.scope
    try:
        loopback = ipaddress.ip_address(ingress.peer(scope)).is_loopback
    except ValueError:
        loopback = False
    if not loopback or ingress.is_lan(scope) or ingress.forwarded_trace(scope):
        raise EngineError(403, "loopback_only", "Start, continue and stop Nabla's chat engine conversations from this computer")


def _watch(request: Request) -> Any:
    return getattr(request.app.state, "engine_watch", None)


def _object(body: Any, keys: set[str], what: str) -> dict[str, Any]:
    if body is None:
        body = {}
    if not isinstance(body, dict) or set(body) - keys:
        raise EngineError(400, "invalid_request", f"{what} holds " + ", ".join(sorted(keys)))
    return body


def _int_param(params: Any, key: str, *, least: int = 0, maximum: Optional[int] = None) -> Optional[int]:
    raw = params.get(key)
    if raw in (None, ""):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise EngineError(400, "invalid_request", f"{key} must be a whole number") from None
    if value < least or (maximum is not None and value > maximum):
        raise EngineError(400, "invalid_request", f"{key} must be a whole number from {least}" + (f" to {maximum}" if maximum is not None else ""))
    return value


def _record(thread_id: str) -> dict[str, Any]:
    record = engine_threads.read_record(thread_id)
    if record is None:
        raise EngineError(404, "thread_not_found", "Nabla did not start this conversation.")
    return record


def _row(record: dict[str, Any], watch: Any) -> dict[str, Any]:
    """기록 한 줄에 감시자가 아는 엔진의 상태를 붙인다(모르면 null)."""
    state = watch.status_of(record["thread_id"]) if watch is not None else None
    return {**engine_threads.summary(record),
            "engine": {key: (state or {}).get(key) for key in ("status", "latestRunId", "activeRunId", "pendingRequestCount")}}


# ── 목록 · 만들기 ──────────────────────────────────────────────────────────────
@router.get("/engine/threads")
def engine_threads_list(request: Request):
    """Nabla 가 만든 엔진 스레드 - 마지막 걸음이 새로운 것부터 `?limit=`(기본 100, 500 까지)개. `?caller=tui|task|routine` 으로 거른다.

    `?active=1` 은 데스크톱 셸의 끝내기 · 업데이트 앞의 물음(D148 · D659)이다 - 감시자의 표가 아니라 엔진에 지금 물어 차례가 도는 스레드만 `{threads, engine,
    unchecked}` 로 돌려준다(`engine_threads.active_threads`). 줄의 `engine.resumes` 는 다시 띄운 뒤 스스로 이어지는 대화다(D903) - 말하지 않는 옛 엔진의 줄은
    거짓이다. `unchecked` 는 묻지 못한 차례의 수다(엔진 화면에서 직접 연 대화 · 상한 밖). 엔진이 없으면
    `engine: off` 와 빈 목록, 묻지 못하면 503 · 504 · 502 다 - 빈 목록에 `unchecked: 0` 은 "물었고 아무것도 돌지 않는다" 일 때만이다. 예외는 관리 밖의 엔진이
    답하지 않을 때다 - 데스크톱이 끝내지 않는 엔진이라 `engine: unowned` 와 빈 목록이다(R6-C 5)."""
    try:
        _owner(request)
        caller = request.query_params.get("caller")
        if caller not in (None, "", *engine_threads.CALLERS):
            raise EngineError(400, "invalid_request", "caller must be tui, task or routine")
        active = request.query_params.get("active")
        if active not in (None, "", "0", "1"):
            raise EngineError(400, "invalid_request", "active must be 1 or 0")
        if active == "1":
            if caller or request.query_params.get("limit") not in (None, ""):
                raise EngineError(400, "invalid_request", "active takes no caller or limit")
            watch = _watch(request)
            found = engine_threads.active_threads(watch.in_flight() if watch is not None else ())
            keys = ("status", "latestRunId", "activeRunId", "pendingRequestCount")
            return {"engine": found["engine"], "unchecked": found["unchecked"],
                    "threads": [{**engine_threads.summary(record),
                                 "engine": {**{key: row.get(key) for key in keys}, "resumes": row.get("resumes") is True}}
                                for record, row in found["threads"]]}
        limit = _int_param(request.query_params, "limit", least=1, maximum=LIST_MAX) or LIST_DEFAULT
        watch = _watch(request)
        return {"threads": [_row(record, watch) for record in engine_threads.list_records(caller or None, limit=limit)]}
    except EngineError as exc:
        return _fail(exc)


def _create_args(body: Any) -> dict[str, Any]:
    """TUI 의 새 대화 본문 → `engine_threads.start` 의 인자. 상대는 로스터 에이전트 id(또는 Del)이고 Nabla 가 대상으로 푼다(`target_for`)."""
    body = _object(body, _CREATE_KEYS, "A new conversation")
    target, refusal = engine_threads.target_for(body.get("agent"))
    if target is None:
        code = (refusal or {}).get("code") or "agent_unavailable"
        raise EngineError(404 if code == "unknown_agent" else 409, code, (refusal or {}).get("message") or "This agent is not available in chat.")
    mode, interaction = engine_threads.modes_for(body.get("permission") or DEFAULT_PERMISSION)
    if target.ceiling is not None and chat_engine._MODE_RANK[mode] > chat_engine._MODE_RANK[target.ceiling]:
        raise EngineError(400, "runtime_mode_above_ceiling", f"{target.name} may run with at most {target.ceiling} access.")
    model, effort = body.get("model"), body.get("effort")
    if model is not None and (not isinstance(model, str) or not chat_engine._SLUG_RE.fullmatch(model)):
        raise EngineError(400, "invalid_request", "model must be a model name")
    if effort is not None and (not isinstance(effort, str) or not _EFFORT_RE.fullmatch(effort)):
        raise EngineError(400, "invalid_request", "effort must be one of the model's effort levels")
    text = body.get("text")
    title = body.get("title")
    if title is not None and (not isinstance(title, str) or len(title) > engine_threads.TITLE_MAX or "\n" in title):
        raise EngineError(400, "invalid_request", f"title must be one line of at most {engine_threads.TITLE_MAX} characters")
    # 엔진에 보내는 대화 이름 - 첫 줄에서 짓는다. Nabla 의 기록에는 적지 않는다(`engine_threads.start` - 기록은 중립 이름)
    first_line = text.strip().split("\n", 1)[0][:80] if isinstance(text, str) and text.strip() else ""
    title = (title or "").strip() or first_line or "Terminal chat"
    return {"target": target, "workspace": engine_threads.check_workspace(body.get("workspace")), "runtime_mode": mode,
            "interaction_mode": interaction, "model": model, "effort": effort, "text": text, "title": title,
            "request_key": body.get("requestKey")}


@router.post("/engine/threads", status_code=201)
def engine_threads_create(request: Request, body: Any = Body(None)):
    """TUI 의 새 대화 `{agent, workspace: {path} | {scratch: true}, title?, permission?, model?, effort?, text?, requestKey?}` → 201 `{threadId, messageId,
    runId, status, …, thread}`. 호출자는 tui, 엔진 도장은 사람(`(user, server)`)이다. 권한을 고르지 않으면 엔진의 가장 좁은 모드다."""
    try:
        _owner(request)
        _here(request)
        args = _create_args(body)
        answer = engine_threads.start(caller_kind="tui", caller_key=None, sender="person", **args)
    except EngineError as exc:
        return _fail(exc)
    record = engine_threads.read_record(answer["threadId"])
    audit.record(engine_threads.ENGINE_THREAD, "Chat engine conversation started from the terminal",
                 detail={"threadId": answer["threadId"], "runtimeMode": args["runtime_mode"], "agent": args["target"].agent_id
                         or args["target"].roster_agent, "replayed": answer["replayed"]})
    # 대화 이름은 엔진만 쥔다(기록은 중립 이름 - `engine_threads.RECORD_NAMES`). 이 답은 방금 그 말을 보낸 주인에게 엔진에 보낸 이름을 되돌려 줄 뿐 어디에도 적지 않는다
    return {**answer, "thread": {**_row(record, _watch(request)), "title": args["title"]} if record else None}


# ── 한 스레드 ──────────────────────────────────────────────────────────────────
@router.get("/engine/threads/{thread_id}")
def engine_thread_read(thread_id: str, request: Request):
    """엔진의 `ThreadView`(스레드 · run · 항목 · 기다리는 요청)에 Nabla 의 기록 한 줄(`nabla`)을 붙인다. 질의 `afterPosition` · `limit` · `maxCharsPerItem` 은 엔진에
    그대로 가고, `waitMs`(20,000 까지)를 주면 먼저 엔진의 기다리기로 그만큼 쉰다(TUI 가 답을 흘려 볼 때)."""
    try:
        _owner(request)
        record = _record(thread_id)
        params = request.query_params
        wait_ms = _int_param(params, "waitMs", maximum=engine_threads.WAIT_MAX_MS)
        after = _int_param(params, "afterPosition", least=-1)
        limit = _int_param(params, "limit", least=1, maximum=engine_threads.READ_LIMIT_MAX)
        chars = _int_param(params, "maxCharsPerItem", least=1, maximum=engine_threads.ITEM_CHARS_MAX)
        if wait_ms:
            engine_threads.wait(thread_id, timeout_ms=wait_ms)
        view = engine_threads.read(thread_id, after_position=after, limit=limit, max_chars=chars)
        # 터미널의 승인 글도 Inbox 처럼 비밀 꼴을 가린다(명령 줄에 비밀이 섞일 수 있다)
        pending = [{**row, "detail": chat_engine.redact_secrets(row["detail"])} if isinstance(row, dict) and isinstance(row.get("detail"), str) else row
                   for row in view["pendingRequests"]]
        return {**view, "pendingRequests": pending, "nabla": _row(record, _watch(request))}
    except EngineError as exc:
        return _fail(exc)


@router.post("/engine/threads/{thread_id}/messages")
def engine_thread_send(thread_id: str, request: Request, body: Any = Body(None)):
    """TUI 스레드의 다음 말 `{text, mode?: auto | queue | steer | restart, requestKey?}`(기본 queue) → `{messageId, runId, status, delivery, replayed}`. Task · Routine 의
    스레드는 409 다 - 사람이 그 일에 끼어드는 자리는 Chat 의 그 스레드다(엔진의 사람 도장으로 들어간다)."""
    try:
        _owner(request)
        _here(request)
        body = _object(body, _MESSAGE_KEYS, "A message")
        record = _record(thread_id)
        kind = record["caller"]["kind"]
        if kind in UNATTENDED:
            raise EngineError(409, f"{kind}_thread", UNATTENDED[kind]["send"])
        return engine_threads.send(thread_id, text=body.get("text"), sender="person", mode=body.get("mode") or "queue",
                                   request_key=body.get("requestKey"))
    except EngineError as exc:
        return _fail(exc)


@router.post("/engine/threads/{thread_id}/stop")
def engine_thread_stop(thread_id: str, request: Request, body: Any = Body(None)):
    """멈춤 `{runId?}` - `runId` 면 그 차례만(TUI 의 Esc), 없으면 Stop(도는 차례 · 대기열 · 위임한 일). 일을 줄이는 동작이라 주인의 자격이면 된다. 답 `{runId, status}`."""
    try:
        _owner(request)
        _here(request)
        body = _object(body, {"runId"}, "A stop")
        record = _record(thread_id)
        run_id = body.get("runId")
        answer = engine_threads.interrupt(thread_id, run_id=run_id, stop=run_id is None)
    except EngineError as exc:
        return _fail(exc)
    audit.record(engine_threads.ENGINE_THREAD, "Chat engine conversation stopped" if run_id is None else "Chat engine turn interrupted",
                 detail={"threadId": thread_id, "runId": answer.get("runId"), "caller": record["caller"]["kind"]},
                 **({"task_id": record["caller"]["key"]} if record["caller"]["kind"] == "task" else {}))
    return answer


# ── 기다리는 요청(Inbox 의 엔진 줄) ────────────────────────────────────────────
def _needs_session(row: dict[str, Any]) -> bool:
    """넓히는 답에 브라우저 세션이 드는가 - 연결의 Task 와 Routine 의 스레드는 늘, TUI 스레드는 승인 정책이 켜졌을 때(`require_human` 과 같은 판정)."""
    if (row.get("caller") or {}).get("kind") in UNATTENDED:
        return True
    return approval_policy.load()["mode"] != "none"


def _titled(row: dict[str, Any]) -> dict[str, Any]:
    """요청 줄의 호출자 이름 - 읽을 때 그 Task 의 지시 첫 줄(`task_threads.title_of`)이나 그 Routine 의 이름을 싣는다. 스레드 기록에는 중립 이름만 있다."""
    caller = row.get("caller") or {}
    if caller.get("kind") == "routine":
        from backend.automations import store

        name = store.definition(caller.get("key")).get("name")
        return {**row, "caller": {**caller, "label": name}} if isinstance(name, str) else row
    if caller.get("kind") != "task":
        return row
    from backend import task_threads, tasks

    task = tasks.read_task(caller.get("key"))
    return {**row, "caller": {**caller, "label": task_threads.title_of(task)}} if isinstance(task, dict) else row


@router.get("/engine/requests")
def engine_requests(request: Request):
    """기다리는 엔진 요청 - `{requests: [{threadId, requestId, runId, kind, title, detail, createdAt, status, answer, questions, caller, agent, acceptNeedsSession}],
    watching}`. `answer` 는 approve(승인 · 거절로 답한다) · questions(`questions` 의 답을 고른다 - 비었으면 Chat 에서 답한다) · none(엔진 화면에서만 답한다)이다. `status` 는
    pending 이거나, 답을 받았지만 에이전트에게 전하지 못한 undelivered 다. 요청 글은 화면에만 간다."""
    try:
        _owner(request)
    except EngineError as exc:
        return _fail(exc)
    watch = _watch(request)
    rows = [_titled(row) for row in (watch.pending() if watch is not None else [])]
    return {"requests": [{**row, "acceptNeedsSession": _needs_session(row)} for row in rows],
            "watching": bool(watch is not None and watch.running)}


@router.post("/engine/threads/{thread_id}/requests/{request_id}")
def engine_request_answer(thread_id: str, request_id: str, request: Request, body: Any = Body(None)):
    """요청 하나에 답한다 - 승인은 `{decision: accept | decline | cancel, feedback?}`(한마디는 decline 에만), 질문은 `{answers}`. 넓히는 답(accept · answers)은
    사람 확인 문(`require_human`)이고, 연결이 맡긴 Task 나 Routine 의
    스레드면 정책과 무관하게 브라우저 세션만이다. decline · cancel 은 일을 줄이므로 토큰도 된다. 먼저 답한 쪽이 이긴다 - 늦은 답은 엔진의 409 `request_not_pending`
    이고 Inbox 의 줄을 걷는다. 감사에는 요청 id · 답의 종류만 남는다(요청 글 · 답 글은 남기지 않는다)."""
    try:
        auth = _owner(request)
        body = _object(body, _ANSWER_KEYS, "An answer")
        record = _record(thread_id)
    except EngineError as exc:
        return _fail(exc)
    decision = body.get("decision")
    widening = decision in engine_threads.WIDENING_DECISIONS or body.get("answers") is not None
    if widening:
        if record["caller"]["kind"] in UNATTENDED:
            require_session(request, UNATTENDED[record["caller"]["kind"]]["answer"])
        else:
            require_human(request)
    watch = _watch(request)
    try:
        answer = engine_threads.answer(thread_id, request_id, decision=decision, feedback=body.get("feedback"), answers=body.get("answers"))
    except EngineError as exc:
        # 엔진 화면에서 먼저 답했거나(409) 그 요청이 없어졌으면(404) Inbox 의 줄을 걷는다 - 다음 읽기를 기다리지 않는다
        if exc.code in ("request_not_pending", "request_not_found") and watch is not None:
            watch.forget_request(thread_id, request_id)
        return _fail(exc)
    if watch is not None:
        watch.forget_request(thread_id, request_id)
    caller = record["caller"]
    audit.record(engine_threads.ENGINE_REQUEST, f"Chat engine request {decision or 'answered'}",
                 detail={"threadId": thread_id, "requestId": request_id, "decision": decision or "answers", "caller": caller["kind"],
                         "by": auth.get("kind")},
                 **({"task_id": caller["key"]} if caller["kind"] == "task" else {}))
    return answer


# ── 답을 받지 못한 계획 · 질문 카드(D912) ──────────────────────────────────────
@router.get("/engine/open-cards")
def engine_open_cards(request: Request):
    """`{cards: [{itemId, threadId, threadTitle, instanceId, tool, names, count, question, shownAt, wroteAfter, sender}]}`(D912). 카드에 답하는 자리는 이 PC 의
    화면이라 원격 주인과 tailnet 의 브라우저에는 열지 않는다(D886). 엔진에 닿지 못하면 빈 목록이 아니라 오류다 - 못 읽은 것을 없는 것으로 보이지 않는다."""
    require_session(request)
    try:
        _here(request)
        return {"cards": engine_threads.open_cards()}
    except EngineError as exc:
        return _fail(exc)


@router.post("/engine/open-cards/dismiss")
def engine_open_card_dismiss(request: Request, body: Any = Body(None)):
    """`{itemId}` 카드 하나를 Inbox 에서 내린다(D912) - 대화의 카드는 그대로고 에이전트를 깨우지 않는다."""
    require_session(request)
    require_human(request)
    try:
        _here(request)
        return engine_threads.dismiss_open_card(_object(body, {"itemId"}, "Dismissing a card").get("itemId"))
    except EngineError as exc:
        return _fail(exc)


# ── 상대 목록(TUI) ────────────────────────────────────────────────────────────
@router.get("/engine/targets")
def engine_targets(request: Request):
    """TUI 가 대화할 수 있는 상대 - 기본 에이전트(Claude Code · Codex 와 그 계정) · Use in chat 이 켜진 특화 에이전트 · Del. 줄마다 엔진에 물어(`POST /api/nabla/targets`)
    지금 돌 수 있는지 붙이고(`available` · `refusal`), 엔진에서 돌 수 없는 줄은 까닭과 함께 남긴다. 계정 폴더 경로는 싣지 않는다.
    본인의 다른 컴퓨터도 읽는다(D885) - 이 컴퓨터의 조직에서 새 세션을 맡길 상대를 고른다."""
    try:
        if own_device(request) is None:
            _owner(request)
        rows = engine_threads.candidates()
        asked = [index for index, row in enumerate(rows) if row["_target"] is not None and row["refusal"] is None]
        verdicts = engine_threads.resolve_targets([rows[index]["_target"] for index in asked]) if asked else []
    except EngineError as exc:
        return _fail(exc)
    for index, verdict in zip(asked, verdicts):
        row = rows[index]
        row.update(instanceId=verdict["instanceId"], refusal=verdict["refusal"], model=row["model"] or verdict["model"],
                   runtimeModeCeiling=verdict["runtimeModeCeiling"] or row["runtimeModeCeiling"])
    out = []
    for row in rows:
        row.pop("_target", None)
        row.setdefault("instanceId", None)
        out.append({**row, "available": row["refusal"] is None})
    return {"targets": out}


# ── 업데이트 앞의 쉼(D903) ─────────────────────────────────────────────────────
@router.post("/engine/rest")
def engine_rest_start(request: Request, body: Any = Body(None)):
    """도는 대화를 걸음 사이에서 쉬게 한다 - `seconds`(5~300, 없으면 엔진의 90초)까지 하던 걸음이 끝나기를 기다린다. 이미 쉬는 중이면 그 상태다."""
    try:
        _owner(request)
        _here(request)
        seconds = _object(body, {"seconds"}, "A rest").get("seconds")
        least, most = engine_threads.REST_SECONDS
        if seconds is not None and (not isinstance(seconds, int) or isinstance(seconds, bool) or not least <= seconds <= most):
            raise EngineError(400, "invalid_request", f"seconds must be a whole number from {least} to {most}")
        return engine_threads.rest("POST", seconds)
    except EngineError as exc:
        return _fail(exc)


@router.get("/engine/rest")
def engine_rest_read(request: Request):
    try:
        _owner(request)
        _here(request)
        return engine_threads.rest("GET")
    except EngineError as exc:
        return _fail(exc)


@router.delete("/engine/rest")
def engine_rest_end(request: Request):
    """업데이트를 미뤘다 - 쉬던 대화가 이어진다."""
    try:
        _owner(request)
        _here(request)
        return engine_threads.rest("DELETE")
    except EngineError as exc:
        return _fail(exc)
