"""Workspace 프로젝트 화면의 세션 · 활동(D669) — 그 프로젝트 폴더의 엔진 스레드를 읽고 주인의 Stop · Archive · Restore · Message · New session 을 보낸다.

프로젝트는 등록부(`config/projects.json`)의 레포다. 그 레포의 클론 폴더마다 엔진의 폴더 읽기(계약 6a `GET /api/nabla/threads?workspaceRoot=`)를 부르고 줄을
스레드 id 로 모은다 - 엔진 프로젝트의 뿌리면 그 worktree 의 스레드까지 온다. 폴더 글자는 등록부에 적힌 그대로 보낸다(계약 - 엔진은 대소문자를 고치지 않고
`projects.key_for_path` 의 열쇠는 엔진이 모른다). 줄의 `workspacePath` 는 엔진이 적은 그대로(Windows 는 역슬래시)라 비교는 고른 꼴로 한다.

- **누구의 세션인가.** 엔진은 사람을 모른다(계약 6a). 한 사람 설치에서는 모두 이 PC 주인의 것이다 - 화면이 `Who` 칸을 숨긴다. 조직의 사람 도장은 `team` 슬롯의 몫이다.
- **비용.** 엔진이 차례마다 보내는 쓰임(계약 4.3b, Nabla 의 Usage 단위가 `usage.sample` 추적 행으로 적는다)을 스레드 id 로 모은다. 그 행이 없으면 `null` 이고 화면은
  `—`(`Not counted yet`)이다. 지어내지 않는다.
- **쓰는 일.** 기록이 있는 스레드(Nabla 의 TUI · Task)는 `engine_threads.send` · `interrupt` 로 걸음을 남기고, 사람이 Chat 에서 연 스레드는 기록 없이 엔진에 바로
  보낸다(`engine_threads.person_message` · `stop_thread` · `archive_thread`). 어느 쪽이든 Nabla 의 비용 문 판정표는 그대로다(`spend_chat_engine.py` 는 건드리지 않는다).
  쓰기 전에 엔진이 스레드 ID와 이 프로젝트의 폴더를 대조한다 - 다른 폴더의 스레드에 손대지 않는다.
- **활동.** 추적 원장(D169)에서 이 프로젝트의 열쇠(`project_key` - 가려진 경로 열쇠는 곁의 등록 id `project_id`)를 단 행(Task · run · 터미널 · 기억 · Workspace 의 일)과 엔진 스레드의 시작을 새로운 것부터 모은다.

Nabla 의 쓰기는 모두 추적 행 `workspace.*` 로 남는다(무엇을 했나 · 어느 스레드 · 누가 - 메시지 글은 남기지 않는다).
"""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import PureWindowsPath
from typing import Any, Callable, Iterable, Optional

from backend import audit, chat_engine, chat_engines, engine_threads, engine_usage, network_mail, projects, tracking, tracking_kinds
from backend.chat_engine import EngineError

ROOTS_MAX = 5                      # 한 프로젝트에서 읽는 클론 폴더의 상한(호출 한 번에 5초까지)
LIST_LIMIT = 100
COUNT_TTL = 10.0                   # 프로젝트별로 캐시하고 빠진 프로젝트만 한꺼번에 센다
STOP_REASON = "Stopped from Workspace"   # 엔진이 이 글로 사람의 Stop 을 알아본다(`stoppedChat.ts` 의 personStop)
SESSION_TITLE = "New session"
RUN_TEXT_MAX = 6_000               # 옆 칸의 답 하나(글자) - 더 긴 답은 Chat 에서 읽는다
ASK_TEXT_MAX = 2_000               # 그 차례를 연 말
RUNS_SHOWN = 5                     # 옆 칸이 보이는 마지막 차례
ASK_PAGES = 20                     # 물은 말의 자리를 찾느라 한 번에 훑는 쪽(쪽마다 글 100개)
ASKS_KEPT = 128
USAGE_DAYS = 30
SPEND_DAYS = 7                     # Overview 의 `Spend, last 7 days`
ACTIVITY_DAYS = 30
ACTIVITY_MAX = 200
ACTIVITY_KINDS = ("task.", "run.", "session.", "memory.", "pr.", "review.", "workspace.", "message.")
LEDGER_PAGE = 500                  # 과거 조회 한 쪽의 행 수
LEDGER_PAGES = 20                  # 뒤로 넘기는 쪽의 상한(1만 줄) - 넘으면 `truncated` 다
READ_TTL = 3.0                     # 읽기(목록 · 서랍 · Overview · Activity)가 나눠 쓰는 엔진 폴더 읽기 - 쓰기는 늘 새로 읽는다
REQUEST_KEY_MAX = 110              # Nabla 기록이 있는 스레드는 앞에 `ws-message:` 를 붙여 엔진 기록의 128자 규칙으로 보낸다
WRITE_KINDS = {"stop": "workspace.session_stopped", "archive": "workspace.session_archived", "restore": "workspace.session_restored",
               "message": "workspace.message_sent", "create": "workspace.session_started"}
NOT_SET_UP = "off"

RUNNING = engine_threads.RUNNING
_count_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_read_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_threads_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_count_lock = threading.Lock()
_generations: dict[str, int] = {}
_asks: dict[str, dict[str, Any]] = {}                               # 스레드 → {after: 훑은 자리, at: {메시지: 자리}, said: {메시지: 말}}


def _cached(cache, pid, ttl, fresh=False):
    with _count_lock:
        generation = _generations.get(pid, 0)
        entry = cache.get(pid)
        if not fresh and entry and time.monotonic() - entry[0] < ttl:
            return generation, entry[1]
        return generation, None


def _publish(cache, pid, generation, doc):
    with _count_lock:
        if isinstance(pid, str) and _generations.get(pid, 0) == generation:
            cache[pid] = (time.monotonic(), doc)


def _path_key(raw: Any) -> str:
    """경로 비교의 꼴 - 구분자 · 끝 구분자를 고르고 Windows 는 대소문자도 고른다(줄의 `workspacePath` 는 엔진이 적은 그대로다)."""
    text = str(raw or "").replace("\\", "/").rstrip("/")
    return str(PureWindowsPath(text)).lower() if len(text) > 1 and text[1] == ":" else text


def roots(project: dict[str, Any], *, all_clones: bool = False) -> list[str]:
    """엔진에 물을 폴더 - 등록된 클론의 경로를 등록부에 적힌 그대로(같은 폴더는 한 번)."""
    seen: dict[str, str] = {}
    for clone in project.get("clones") or []:
        path = clone.get("path") if isinstance(clone, dict) else None
        if isinstance(path, str) and path and _path_key(path) not in seen:
            seen[_path_key(path)] = path
    return list(seen.values()) if all_clones else list(seen.values())[:ROOTS_MAX]


def _session_agents(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """목록의 공개 범위를 먼저 적용하고, 실제로 나온 팀만 리드를 찾는다."""
    from backend import chat_engine_leads

    ids = {row["agentId"] for row in rows if isinstance(row.get("agentId"), str) and row["agentId"]}
    visible = chat_engine.visible_agents() if ids else {}
    agents = {aid: visible[aid] for aid in ids if aid in visible}
    teams = {a["teamId"] for a in agents.values() if a.get("teamId")}
    if teams:
        leads = chat_engine_leads.team_leads(teams)
        for aid, agent in agents.items():
            if lead := leads.get(agent["teamId"]):
                agents[aid] = {**agent, "lead": lead}
    return agents


def _agent_of(row: dict[str, Any], engine_name: Callable[[Any], str], agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """줄의 에이전트 `{agentName, teamId}` - 특화 에이전트와 팀은 Nabla 의 이름(`chat_engine.visible_agents`), 기본 instance 는 제품 이름(Claude · Codex …),
    Nabla 의 표에 없는 instance 는 Agent Hub 가 그리는 엔진 목록의 이름(`chat_engines.display_namer` - Usage 와 같은 하나, 읽기 하나에 하나), 모르면 빈 글이다
    (화면이 `An agent`). `teamId` 는 저장된 팀의 스레드에만 있다. 리드를 알면 이름과 얼굴을 따로 준다."""
    agent_id = row.get("agentId")
    if isinstance(agent_id, str) and agent_id:
        known = agents.get(agent_id) or {"name": chat_engine.gone_agent_name(agent_id), "teamId": None}
        return {"agentName": known["name"], "teamId": known["teamId"], **({"lead": known["lead"]} if "lead" in known else {})}
    return {"agentName": engine_name(row.get("instanceId") or row.get("driver")), "teamId": None}


def _number(value: Any) -> Optional[float]:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _ledger(*, kind: str, since: str, keep, want: Optional[int] = None, raise_errors: bool = False) -> tuple[list[dict[str, Any]], bool]:
    """같은 시각의 행도 빠짐없이 넘긴다. 상한과 읽기 실패는 부분 집계다."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    more = False
    try:
        for events, more in tracking.history_pages(kind=kind, since=since, page_size=LEDGER_PAGE, pages=LEDGER_PAGES):
            for event in events:
                mark = event["event_id"]
                if mark not in seen and keep(event):
                    out.append(event)
                    seen.add(mark)
            if want is not None and len(out) >= want:
                break
    except (ValueError, OSError):
        if raise_errors:
            raise EngineError(503, "activity_unavailable", "Project activity cannot be read right now.") from None
        return out, True
    return out, more


def _usage_thread_lookup(thread_ids: Iterable[str]) -> dict[str, str]:
    """보이는 스레드 id 와 그 원장 꼴(`engine_usage._atom`) → 원래 스레드 id. 화면에는 원래 id 만 돌려준다."""
    lookup = {tid: tid for tid in thread_ids}
    for tid in list(lookup):
        lookup.setdefault(engine_usage._atom(tid), tid)
    return lookup


def _usage_thread(row: dict[str, Any], thread_ids: dict[str, str] | set[str]) -> Optional[str]:
    """`usage.sample` 행의 엔진 스레드 - Usage 단위(N5)는 `session_id` 를 `chat:<스레드>` 로, payload 에 `thread_id` 를 싣는다.
    원장에 해시(`engine_usage._atom`)로 적힌 스레드도 원래 스레드 id 로 되돌린다."""
    lookup = thread_ids if isinstance(thread_ids, dict) else _usage_thread_lookup(thread_ids)
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    session = row.get("session_id")
    for candidate in (session, session[5:] if isinstance(session, str) and session.startswith("chat:") else None, payload.get("thread_id")):
        if isinstance(candidate, str) and candidate in lookup:
            return lookup[candidate]
    return None


def _usage_by_thread(thread_ids: set[str]) -> tuple[dict[str, dict[str, Any]], dict[str, Any], bool]:
    """엔진 차례의 쓰임(`usage.sample`, 계약 4.3b)을 스레드마다 지난 30일과 프로젝트의 최근 7일 합계 및 불완전 여부 - `{tokens, usd, billing}`. 토큰은 `tokens_total`(Usage 단위가 주 에이전트의 수에
    `otherUsage` 를 더해 적는다), 없으면 `tokens_in + tokens_out` 이다. 요금 종류는 행이 달러를 말할 때만 `metered` 이고 그 밖은 모른다(null) - 엔진의 보고는
    비용도 요금 종류도 싣지 않으므로 토큰만 있는 차례를 구독이라 부르지 않는다. 그 행이 아직 없으면 빈 표다 - 화면은 `Not counted yet` 이다."""
    spend = {"tokens": None, "usd": None}
    if not thread_ids:
        return {}, spend, False
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=USAGE_DAYS)).isoformat()
    recent = now - timedelta(days=SPEND_DAYS)
    lookup = _usage_thread_lookup(thread_ids)
    events, incomplete = _ledger(kind="usage.sample", since=since, keep=lambda row: _usage_thread(row, lookup) is not None)
    if incomplete:
        return {}, spend, True
    out: dict[str, dict[str, Any]] = {}
    for row in events:
        thread = _usage_thread(row, lookup)
        payload = tracking_kinds.read_usage(row["payload"]) if isinstance(row.get("payload"), dict) else {}
        total = _number(payload.get("tokens_total"))
        if total is None:
            parts = [n for n in (_number(payload.get("tokens_in")), _number(payload.get("tokens_out"))) if n is not None]
            total = sum(parts) if parts else None
        usd = _number(payload.get("cost_usd"))
        slot = out.setdefault(thread, {"tokens": None, "usd": None, "billing": None})
        if total is not None:
            slot["tokens"] = (slot["tokens"] or 0) + total
        if usd is not None and usd > 0:
            slot["usd"] = (slot["usd"] or 0) + usd
            slot["billing"] = "metered"
        if tracking._time(row["ts"]) >= recent:
            if total is not None:
                spend["tokens"] = (spend["tokens"] or 0) + total
            if usd is not None and usd > 0:
                spend["usd"] = (spend["usd"] or 0) + usd
    return out, spend, False


def _records() -> dict[str, str]:
    """Nabla 가 만든 스레드(기록이 있다) - 스레드 id → 호출자 종류(tui · task)."""
    out: dict[str, str] = {}
    for record in engine_threads.list_records(limit=500):
        caller = record.get("caller") if isinstance(record.get("caller"), dict) else {}
        if isinstance(record.get("thread_id"), str) and caller.get("kind") in engine_threads.CALLERS:
            out[record["thread_id"]] = caller["kind"]
    return out


def _decorate(row: dict[str, Any], made: dict[str, str], usage: dict[str, dict[str, Any]], engine_name: Callable[[Any], str], agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {**row, **_agent_of(row, engine_name, agents), "madeBy": made.get(row["threadId"]), "usage": usage.get(row["threadId"])}


def engine_sessions(project: dict[str, Any], *, fresh: bool = True) -> dict[str, Any]:
    """그 프로젝트의 엔진 스레드 - `{state, message, rows, archived, truncated}`. `state` 는 ok · off(Chat 이 이 PC 에 설정되지 않았다) · unreachable(엔진이
    답하지 않는다)이다. 줄은 스레드 id 로 모아 마지막 활동이 늦은 것부터. `fresh=False` 는 읽기 화면들(서랍 · Overview · Activity 가 같은 몇 초에 따로
    부른다)이 3초 안의 같은 답을 나눠 쓴다 - 엔진의 폴더 읽기 · 기록 · 원장을 한 번만 돈다. 쓰기 전의 확인(`find_row`)은 늘 새로 읽는다."""
    pid = project.get("project_id")
    generation, cached = _cached(_read_cache, pid, READ_TTL, fresh)
    if cached is not None:
        return cached
    doc = _engine_sessions(project)
    if doc["state"] == "ok" and not doc["usageIncomplete"]:
        _publish(_read_cache, pid, generation, doc)
    return doc


def _engine_sessions(project: dict[str, Any]) -> dict[str, Any]:
    if not engine_threads.configured():
        return {"state": NOT_SET_UP, "message": None, "rows": [], "archived": [], "truncated": False}
    active: dict[str, dict[str, Any]] = {}
    archived: dict[str, dict[str, Any]] = {}
    folders = roots(project, all_clones=True)
    truncated = len(folders) > ROOTS_MAX
    try:
        for root in folders[:ROOTS_MAX]:
            doc = engine_threads.folder_threads(root, limit=LIST_LIMIT)
            truncated = truncated or doc["truncated"]
            for row in doc["threads"]:
                active.setdefault(row["threadId"], row)
            for row in doc["archivedThreads"]:
                archived.setdefault(row["threadId"], row)
    except EngineError as exc:
        state = "unreachable" if exc.code in ("engine_unreachable", "engine_timeout") else "error"
        return {"state": state, "message": exc.message, "rows": [], "archived": [], "truncated": False}
    for thread_id in set(active) & set(archived):
        archived.pop(thread_id, None)
    ids = set(active) | set(archived)
    made = _records()
    usage, spend, incomplete = _usage_by_thread(ids)
    agents = _session_agents((*active.values(), *archived.values()))
    for tid in ids:
        if tid not in made:
            found, doc = engine_threads.admission_record(tid)
            if found == "ok":
                made[tid] = doc["caller"]["kind"]
    engine_name = chat_engines.display_namer()                  # 줄마다 이름을 묻는다 - 로스터는 이 읽기에 한 번만 읽는다
    order = lambda rows: sorted(rows, key=lambda r: (r.get("lastActivityAt") or "", r["threadId"]), reverse=True)  # noqa: E731
    return {"state": "ok", "message": None, "rows": [_decorate(r, made, usage, engine_name, agents) for r in order(active.values())],
            "archived": [_decorate(r, made, usage, engine_name, agents) for r in order(archived.values())], "truncated": truncated,
            "usageIncomplete": incomplete, "spend": spend if not truncated else {"tokens": None, "usd": None}}


def active_threads(project: dict[str, Any], *, fresh: bool = False) -> dict[str, Any]:
    """그 프로젝트 폴더의 보관하지 않은 엔진 스레드 줄만 가볍게 읽는다 - `{state, rows}`.
    `engine_sessions` 와 달리 보관된 스레드 · Nabla 기록(`_records`) · 30일 원장 쓰임(`_usage_by_thread`)은 읽지 않는다.
    `fresh=False` 면 `READ_TTL` 동안 같은 프로젝트의 답을 나눠 쓴다."""
    if not engine_threads.configured():
        return {"state": NOT_SET_UP, "rows": []}
    pid = project.get("project_id")
    generation, cached = _cached(_threads_cache, pid, READ_TTL, fresh)
    if cached is not None:
        return cached
    folders = roots(project, all_clones=True)
    truncated = len(folders) > ROOTS_MAX
    active: dict[str, dict[str, Any]] = {}
    try:
        for root in folders[:ROOTS_MAX]:
            page = engine_threads.folder_threads(root, limit=LIST_LIMIT)
            truncated |= page["truncated"]
            for row in page["threads"]:
                active.setdefault(row["threadId"], row)
    except EngineError as exc:
        state = "unreachable" if exc.code in ("engine_unreachable", "engine_timeout") else "error"
        return {"state": state, "message": exc.message, "rows": []}
    ordered = sorted(active.values(), key=lambda r: (r.get("lastActivityAt") or "", r["threadId"]), reverse=True)
    doc = {"state": "ok", "rows": ordered, "truncated": truncated}
    _publish(_threads_cache, pid, generation, doc)
    return doc


def _counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """도는 세션과 사람을 기다리는 세션의 수 - 사람을 기다리는지는 기다리는 요청이 말한다. 낱말 `waiting` 은 답 뒤를 마무리하는 중이라 도는 것이다(계약 6a)."""
    waiting = sum(1 for r in rows if r.get("pendingRequest"))
    working = sum(1 for r in rows if r.get("status") in RUNNING | engine_threads.WAITING and not r.get("pendingRequest"))
    last = max((r.get("lastActivityAt") or "" for r in rows), default="") or None
    return {"working": working, "waiting": waiting, "total": len(rows), "lastActivityAt": last}


def session_counts(project_list: list[dict[str, Any]]) -> dict[str, Any]:
    """목록의 Sessions 칸. 캐시에 없는 프로젝트를 한꺼번에 세고 실패한 묶음은 부분 응답으로 표시한다."""
    if not engine_threads.configured():
        return {"state": NOT_SET_UP, "projects": {}}
    out: dict[str, Any] = {}
    pending = []
    state = "ok"
    for project in project_list:
        pid = project.get("project_id")
        if not isinstance(pid, str):
            continue
        generation, cached = _cached(_count_cache, pid, COUNT_TTL)
        if cached is not None:
            out[pid] = cached
        else:
            folders = roots(project, all_clones=True)
            if len(folders) > 128:
                state = "partial"
                continue
            pending.append((pid, generation, folders))
    for start in range(0, len(pending), 128):
        batch = pending[start:start + 128]
        try:
            counts = engine_threads.folder_counts([folders for _, _, folders in batch])
        except EngineError as exc:
            if exc.code in ("engine_unreachable", "engine_timeout"):
                return {"state": "unreachable", "projects": out}
            state = "partial"
            continue
        for (pid, generation, _), counted in zip(batch, counts):
            _publish(_count_cache, pid, generation, counted)
            out[pid] = counted
    return {"state": state, "projects": out}


def _forget_counts(project_id: str) -> None:
    with _count_lock:
        _generations[project_id] = _generations.get(project_id, 0) + 1
        _count_cache.pop(project_id, None)
        _read_cache.pop(project_id, None)
        _threads_cache.pop(project_id, None)
    for listener in _LISTENERS:
        listener(project_id)


_LISTENERS: list[Callable[[str], None]] = []


def on_change(listener: Callable[[str], None]) -> None:
    """이 프로젝트의 세션에 쓴 일(시작 · 보내기 · 멈춤 · 보관)을 듣는다 - 보고 있는 방(`project_room`)이 곧바로 다시 읽는다."""
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def find_row(project: dict[str, Any], thread_id: str, *, fresh: bool = True) -> dict[str, Any]:
    """ID와 등록 경로로 엔진에서 소속을 검증한다. 쓰기 전 확인에는 사용량을 싣지 않는다."""
    thread_id = engine_threads.engine_id(thread_id)
    if not engine_threads.configured():
        raise EngineError(409, "engine_not_configured", "The chat engine is not set up on this computer", "Run nabla engine setup")
    folders = roots(project, all_clones=True)
    row = None
    for start in range(0, len(folders), ROOTS_MAX):
        row = engine_threads.folder_thread(folders[start:start + ROOTS_MAX], thread_id)
        if row is not None:
            break
    if row is None:
        raise EngineError(404, "session_not_found", "This session is not in this project's folders.")
    agents = _session_agents([row])
    found, record = engine_threads.admission_record(thread_id)
    made = {thread_id: record["caller"]["kind"]} if found == "ok" else {}
    usage = {}
    if not fresh:
        usage, _, _ = _usage_by_thread({thread_id})
    return _decorate(row, made, usage, chat_engines.display_namer(), agents)


def _track(project: dict[str, Any], action: str, row: dict[str, Any], summary: str, *, status: Optional[str] = None) -> None:
    """추적 행 하나(`workspace.*`) - 이 프로젝트의 열쇠 · 그 스레드 · 에이전트 이름 · 엔진의 상태 낱말. 행의 일(`task_id`)은 그 Chat 세션(`chat:<스레드>`)이다.
    추적의 id 꼴에 맞지 않는 스레드 id 는 싣지 않는다(쓰기가 조용히 버려지지 않게)."""
    thread = row.get("threadId")
    atom = isinstance(thread, str) and audit._atom(thread)
    payload = {**({"thread_id": thread} if atom else {}), "agent_name": (row.get("agentName") or "")[:80] or None,
               **({"status": status[:80]} if isinstance(status, str) and status else {})}
    if action in ("archive", "restore"):
        payload.pop("status", None)
    audit.emit(WRITE_KINDS[action], summary, source="chat", project_key=project.get("project_key"),
               task_id=f"chat:{thread}" if atom else "workspace", payload=payload)


def _check_key(value: Any) -> str:
    """요청 열쇠는 110자까지다 - Nabla 기록이 있는 스레드는 `ws-message:` · `ws-stop:` 를 붙여 엔진 기록의 128자 규칙(`engine_threads.REQUEST_KEY_RE`)으로 간다."""
    if not isinstance(value, str) or len(value) > REQUEST_KEY_MAX or not engine_threads.REQUEST_KEY_RE.fullmatch(value):
        raise EngineError(400, "invalid_request", f"requestKey must be 1-{REQUEST_KEY_MAX} letters, digits, dots, underscores, colons or hyphens")
    return value


def _record_kind(thread_id: str, fallback: Optional[str] = None) -> Optional[str]:
    """쓰기 전 대상 스레드 id 의 Nabla 기록을 직접 읽어 호출자 종류(`tui` · `task`)를 가른다 — 최근 500개 목록 밖으로 밀린 오래된 Task 스레드도 보호하고,
    기록 파일의 읽기 오류 · 손상은 기록 없음으로 넘기지 않고 503 으로 닫는다."""
    found, doc = engine_threads.admission_record(thread_id)
    if found == "broken":
        raise EngineError(503, "thread_record_unreadable",
                          "Nabla could not read this session's record, so Workspace did not change it.")
    if found == "ok":
        return doc["caller"]["kind"]
    return fallback


def _archive_stop_key(key: str) -> str:
    """Archive 가 실행 중 세션을 먼저 멈출 때 쓰는 내부 Stop 요청 열쇠 — 별도 네임스페이스의 고정 길이 해시라 106~110자 Archive 열쇠도 Stop 의 110자 규칙을 넘지 않는다."""
    return "archive-stop:" + hashlib.sha256(f"archive-stop:{key}".encode("utf-8")).hexdigest()[:40]


def stop(project: dict[str, Any], thread_id: str, *, request_key: Any) -> dict[str, Any]:
    """Stop - 도는 차례 · 대기열 · 위임한 일을 멈춘다(`interrupt` 의 `stop: true`, 까닭 `Stopped from Workspace`)."""
    key = _check_key(request_key)
    row = find_row(project, thread_id)
    made_by = _record_kind(row["threadId"], row.get("madeBy"))
    if made_by:
        answer = engine_threads.interrupt(row["threadId"], stop=True, reason=STOP_REASON, request_key=f"ws-stop:{key}")
    else:
        command = engine_threads.workspace_command_id(project["project_id"], row["threadId"], "stop", key)
        answer = engine_threads.stop_thread(row["threadId"], command=command, reason=STOP_REASON)
    _forget_counts(project["project_id"])
    _track(project, "stop", row, "Session stopped from Workspace", status=answer.get("status"))
    return answer


def archive(project: dict[str, Any], thread_id: str, *, archived: Any, request_key: Any) -> dict[str, Any]:
    """Archive · Restore - 도는 스레드는 먼저 멈추고 보관한다(계약 6a - 엔진이 도는 차례를 어떻게 하는지 재지 않았다)."""
    key = _check_key(request_key)
    if not isinstance(archived, bool):
        raise EngineError(400, "invalid_request", "archived must be true or false")
    row = find_row(project, thread_id)
    made_by = _record_kind(row["threadId"], row.get("madeBy"))
    if made_by == "task":
        # Task 의 스레드를 엔진에서만 보관하면 그 Task 의 다음 걸음이 409 `thread_archived` 로 까닭 없이 깨진다 - Message 와 같이 Chat 으로 보낸다
        raise EngineError(409, "task_thread", "This session belongs to a Nabla task. Open it in Chat to change it.")
    if archived and (row.get("status") in RUNNING or row.get("status") == "waiting" or row.get("activeRunId")):
        stop(project, row["threadId"], request_key=_archive_stop_key(key))
    command = engine_threads.workspace_command_id(project["project_id"], row["threadId"], "archive" if archived else "restore", key)
    answer = engine_threads.archive_thread(row["threadId"], archived=archived, command=command)
    _forget_counts(project["project_id"])
    _track(project, "archive" if archived else "restore", row, "Session archived from Workspace" if archived else "Session restored from Workspace")
    return answer


def message(project: dict[str, Any], thread_id: str, *, text: Any, request_key: Any) -> dict[str, Any]:
    """Message - 주인의 말 한 줄을 그 스레드의 대기열에 넣는다(엔진 도장 `(user, server)` - 사람의 말). 보관된 스레드는 엔진이 409 `thread_archived` 로 거절한다."""
    key = _check_key(request_key)
    row = find_row(project, thread_id)
    made_by = _record_kind(row["threadId"], row.get("madeBy"))
    if made_by == "task":
        raise EngineError(409, "task_thread", "This session belongs to a Nabla task. Open it in Chat to add to it.")
    if made_by == "tui":
        answer = engine_threads.send(row["threadId"], text=text, sender="person", mode="queue", request_key=f"ws-message:{key}")
    else:
        command = engine_threads.workspace_command_id(project["project_id"], row["threadId"], "message", key)
        message_id = engine_threads.derived_uuid(f"{command}:message")
        answer = engine_threads.person_message(row["threadId"], text=text, command=command, message_id=message_id)
    _forget_counts(project["project_id"])
    _track(project, "message", row, "Message sent from Workspace", status=answer.get("status"))
    return answer


def _asked(thread_id: str, wanted: list[str]) -> dict[str, dict[str, Any]]:
    """차례를 연 말 `{메시지 id: {text, by, from?}}`. 엔진은 글을 앞에서부터만 준다 - 한 글자씩만 받아 자리를 찾고(훑은 곳을 기억해 다음에는 거기서 잇는다)
    그 자리의 글만 다시 읽는다. 한 번 읽은 말은 바뀌지 않는다. 읽지 못하면 있는 것만 준다 - 답은 물은 말 없이도 읽힌다."""
    with _count_lock:
        kept = _asks.pop(thread_id, None) or {"after": -1, "at": {}, "said": {}}
        _asks[thread_id] = kept
        while len(_asks) > ASKS_KEPT:
            _asks.pop(next(iter(_asks)))
    try:
        for _ in range(ASK_PAGES):
            if all(message in kept["at"] for message in wanted):
                break
            page = engine_threads.messages_page(thread_id, after=kept["after"])
            for item in page["items"]:
                if isinstance(item, dict) and item.get("type") == "user_message" and isinstance(item.get("position"), int):
                    kept["at"][item.get("messageId")] = item["position"]
            if isinstance(page.get("nextPosition"), int):
                kept["after"] = max(kept["after"], page["nextPosition"])
            if page.get("hasMore") is not True:
                break
        for message in wanted:
            if message in kept["said"] or message not in kept["at"]:
                continue
            items = engine_threads.messages_page(thread_id, after=kept["at"][message] - 1, limit=1, max_chars=ASK_TEXT_MAX)["items"]
            item = items[0] if items and isinstance(items[0], dict) and items[0].get("messageId") == message else {}
            if isinstance(item.get("text"), str) and item["text"].strip():
                by = item.get("createdBy")
                cut = item.get("textTruncated") is True
                said = {"text": item["text"].strip() + ("…" if cut else ""), "by": "person" if by in (None, "user") else "agent"}
                # 다른 대화의 에이전트도 같은 모양의 글을 보낼 수 있다(`engine_thread_send`). 메시지 id 가 메일 id 에서 정해진 것만 Nabla 가 넣은 말이다.
                mail = network_mail.turn_message(item["text"], truncated=cut) if by == "agent" else None
                if mail and engine_threads.network_message_id(mail[0]) == message:
                    said = mail[1]
                kept["said"][message] = said
    except EngineError:
        pass
    return {message: kept["said"][message] for message in wanted if message in kept["said"]}


def peek(project: dict[str, Any], thread_id: str) -> dict[str, Any]:
    """옆 칸 - 소속을 확인한 줄, 마지막 차례 몇 개(그 차례를 연 말과 끝 답, 새로운 것부터) · 기다리는 요청 수."""
    row = find_row(project, thread_id, fresh=False)
    doc = engine_threads.peek(row["threadId"], runs=RUNS_SHOWN)
    turns = [run for run in doc.get("runs") or [] if isinstance(run, dict)]
    said = _asked(row["threadId"], [run["userMessageId"] for run in turns if isinstance(run.get("userMessageId"), str)])
    runs = []
    for run in turns:
        text = run.get("finalText") if isinstance(run.get("finalText"), str) else None
        runs.append({"runId": run.get("runId"), "status": run.get("status"), "startedAt": run.get("startedAt"),
                     "completedAt": run.get("completedAt"), "asked": said.get(run.get("userMessageId")),
                     "finalText": (text[:RUN_TEXT_MAX] + ("…" if len(text) > RUN_TEXT_MAX else "")) if text else None})
    pending = doc.get("pendingRequests") if isinstance(doc.get("pendingRequests"), list) else []
    return {"session": row, "runs": runs, "pendingRequests": len(pending)}


def creation_ids(project_id: str, request_key: str) -> tuple[str, str]:
    """할 일을 먼저 그 대화에 묶을 때와 실제로 열 때 같은 명령과 스레드 id 를 쓴다."""
    command = engine_threads.workspace_command_id(project_id, "new", "create", _check_key(request_key))
    return command, engine_threads.derived_uuid(f"{command}:thread")


def create(project: dict[str, Any], *, agent: Any, where: Any, text: Any, request_key: Any,
           scope_id: str | None = None, before_start: Callable[[str], None] | None = None) -> dict[str, Any]:
    """New session - 이 프로젝트의 첫 클론(또는 엔진이 짓는 새 worktree)에서 그 에이전트와 새 스레드를 연다. 첫 말은 주인이 쓴 글이다(없으면 빈 스레드).
    권한은 엔진의 가장 좁은 모드(TUI 의 기본과 같다 - 사람이 Chat 에서 넓힌다). 답 `{threadId, …}` - 화면이 그 스레드를 Chat 에서 연다."""
    command, thread_id = creation_ids(scope_id or project["project_id"], request_key)
    if where not in engine_threads.STRATEGIES:
        raise EngineError(400, "invalid_request", "where must be root or worktree")
    # 선택한 에이전트와 계정 지문은 한 쌍이다. 지문이 없는 이전 화면도 새로 고르게 한다.
    selection = agent if isinstance(agent, dict) else {}
    target, _ = engine_threads.target_for(selection.get("id"))
    if target is None or not target.account_version or selection.get("accountVersion") != target.account_version:
        raise EngineError(409, "account_changed", "The account changed. Select an agent again to continue.")
    folders = roots(project)
    if not folders:
        raise EngineError(409, "no_checkout", "This project has no checkout on this computer.")
    workspace = {**engine_threads.check_workspace({"path": folders[0], "strategy": where}), "path": folders[0]}
    mode, interaction = engine_threads.modes_for("research")
    if target.ceiling is not None and chat_engine._MODE_RANK[mode] > chat_engine._MODE_RANK[target.ceiling]:
        mode = target.ceiling
    body = text if isinstance(text, str) and text.strip() else None
    first_line = body.strip().split("\n", 1)[0][:80] if body else ""
    message_id = engine_threads.derived_uuid(f"{command}:message") if body else None
    if before_start:
        before_start(thread_id)
    answer = engine_threads.person_thread(thread_id=thread_id, command=command, message_id=message_id, target=target, workspace=workspace,
                                          title=first_line or SESSION_TITLE, runtime_mode=mode, interaction_mode=interaction, text=body,
                                          project_title=project.get("name"))
    _forget_counts(project["project_id"])
    _track(project, "create", {"threadId": thread_id, "agentName": target.name, "title": first_line or SESSION_TITLE},
           "Session started from Workspace", status=answer.get("status"))
    return answer


# ── 활동 ────────────────────────────────────────────────────────────────────────
def _activity_kind(kind: str) -> str:
    if kind.startswith("task."):
        return "task"
    if kind.startswith("workspace.message") or kind.startswith("message."):
        return "message"
    if kind.startswith(("workspace.", "session.", "run.")):
        return "session"
    return "other"


def activity(project: dict[str, Any], sessions: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """이 프로젝트의 기록 - `{rows: [{id, at, kind, text, agent, person, threadId, taskId}], sessions: state, truncated}`. 새로운 것부터 200줄까지.
    추적 원장에서 이 프로젝트의 열쇠를 단 행과, 엔진 스레드의 시작(`createdAt`)을 모은다. 한 사람 설치의 사람은 늘 주인(`You`)이다. 원장은 활동 종류만
    먼저 거르고 뒤로 넘기며 30일 · 200줄을 채운다 - 다 못 읽었으면 `truncated` 다(화면이 그렇다고 말한다)."""
    key = project.get("project_key")
    ident = project.get("project_id")
    sessions = sessions if sessions is not None else engine_sessions(project, fresh=False)
    # 이 프로젝트의 Chat 세션 - 추적 행의 일(`chat:<스레드>`)로도 묶는다. 경로가 열쇠인 프로젝트(원격 없는 레포)는 추적 행의 `project_key` 가 가림(`<path>`)이라
    # 열쇠만으로는 Workspace 의 일조차 찾지 못한다
    threads = {f"chat:{row['threadId']}" for row in (sessions.get("rows") or []) + (sessions.get("archived") or [])}
    rows: list[dict[str, Any]] = []
    since = (datetime.now(timezone.utc) - timedelta(days=ACTIVITY_DAYS)).isoformat()

    def mine(event: dict[str, Any]) -> bool:
        kind = event.get("kind")
        if not isinstance(kind, str) or not kind.startswith(ACTIVITY_KINDS):
            return False
        # 등록 id(`audit._emit` 이 열쇠 곁에 단다)로도 받는다 - 원격 없는 레포는 행의 열쇠가 가려져 Task · run · 기억의 행이 열쇠로는 맞지 않는다
        return (event.get("project_key") == key or (bool(ident) and event.get("project_id") == ident)
                or (kind.startswith("workspace.") and event.get("task_id") in threads))

    groups = ",".join(prefix.rstrip(".") for prefix in ACTIVITY_KINDS)
    events, truncated = _ledger(kind=groups, since=since, keep=mine, want=ACTIVITY_MAX, raise_errors=True)
    for event in events:
        kind = event["kind"]
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        actor = event.get("actor") if isinstance(event.get("actor"), dict) else {}
        actor_type = actor.get("type")
        agent_label = payload.get("agent_name") or event.get("agent_id")
        if actor_type in ("human", "owner", "user", "local", "session", "device", "token", "tailnet"):
            person = {"name": "You"}
            actor_info = {"kind": "person", "name": "You"}
        elif actor_type == "agent":
            person = None
            actor_info = {"kind": "agent", "name": agent_label or actor.get("id")}
        elif actor_type == "system":
            person = None
            actor_info = {"kind": "system", "name": None}
        else:
            # Missing/unattributed actor is explicitly unknown, never invented.
            person = None
            actor_info = {"kind": "unknown", "name": None}
        rows.append({"id": event.get("event_id") or f"{event.get('ts')}:{kind}", "at": event.get("ts"), "kind": _activity_kind(kind),
                     "type": kind, "text": str(event.get("summary") or kind.replace(".", " "))[:200],
                     "agent": agent_label, "person": person, "actor": actor_info,
                     "title": payload.get("title"), "threadId": payload.get("thread_id"), "taskId": event.get("task_id")})
    rows.sort(key=lambda r: r.get("at") or "", reverse=True)
    return {"state": "ok", "rows": rows[:ACTIVITY_MAX], "sessions": sessions.get("state"), "truncated": truncated or sessions.get("truncated", False) or len(rows) > ACTIVITY_MAX}


def overview(project: dict[str, Any]) -> dict[str, Any]:
    """Overview 의 수 - 도는 · 기다리는 세션, 열린 Task, 마지막 활동, 지난 7일의 쓰임(엔진 차례의 토큰 · 달러). 모르는 칸은 null 이다."""
    sessions = engine_sessions(project, fresh=False)
    counts = None
    state = sessions["state"]
    if state == "ok":
        if sessions["truncated"]:
            batch = session_counts([project])
            counts = batch["projects"].get(project["project_id"])
            state = batch["state"]
        else:
            counts = _counts(sessions["rows"])
    incomplete = sessions.get("usageIncomplete", False) or sessions["truncated"]
    return {"sessions": counts, "sessionsState": state, "spend": sessions.get("spend", {"tokens": None, "usd": None}),
            "spendIncomplete": incomplete, "lastActivityAt": counts["lastActivityAt"] if counts else None}


def _opener(path: str) -> None:
    """이 PC 의 파일 관리자로 그 폴더를 연다 - 셸을 거치지 않는다(경로는 등록부의 클론이다, 요청의 글이 아니다)."""
    import os
    import subprocess
    import sys

    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - 등록된 클론 폴더만
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603,S607


def open_folder(project: dict[str, Any]) -> dict[str, Any]:
    """Overview 의 Open folder - 첫 클론을 이 PC 의 파일 관리자로 연다. 폴더가 없으면 409 다. 답 `{opened: true}`(경로는 싣지 않는다)."""
    folders = roots(project)
    if not folders:
        raise EngineError(409, "no_checkout", "This project has no checkout on this computer.")
    from pathlib import Path

    if not Path(folders[0]).is_dir():
        raise EngineError(409, "folder_missing", "The project's folder is not on this computer anymore.")
    try:
        _opener(folders[0])
    except OSError:
        raise EngineError(500, "open_failed", "Nabla could not open the folder on this computer.") from None
    return {"opened": True}


def project_or_404(project_id: str) -> dict[str, Any]:
    try:
        return projects.get_project(project_id)
    except projects.ProjectError as exc:
        status = 404 if str(exc).startswith("Project not found;") else 400
        raise EngineError(status, "project_not_found" if status == 404 else "invalid_request", str(exc)) from None
