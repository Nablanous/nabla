"""본인의 다른 컴퓨터가 이 컴퓨터의 Routines 와 Inbox 를 그 자리에서 보고 다루는 길(D919). 문의 규칙은 `away_door` 다.

- **목록과 단건이 같은 잘라내기 함수를 쓴다**(`cut_routine`). webhook 주소(`hook`), `origin`, 바인딩, 경로, 비밀은 싣지 않는다.
- **끄기는 바뀌었는지 묻지 않는다.** `seen` 은 꼴만 보고, 이 컴퓨터의 Routines 탭과 같은 `authoring.turn` 으로 쓰기 바로 앞에 승인을 다시 본다(`recheck`).
- **기다리는 것(`waiting`)은 행에 필요한 칸만 준다.** 명령 원문과 파일 경로는 싣지 않고, `others` 는 값싸게 셀 수 있는 종류만 수를 싣는다.
  읽지 못한 것은 빈 것으로 말하지 않는다: 엔진이 답하지 않으면 `cards` 가 null 이고, 셀 수 없는 종류는 `others` 에 없다.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import stat
import threading
import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from backend import (
    app_requests,
    audit,
    chat_engine,
    engine_threads,
    hard_stop_approvals,
    inbox_questions,
    ingress,
    projects,
    read_scope,
    reports,
    roster,
    setup_requests,
    skill_store,
    spend_gate,
    storage,
    task_files,
    tasks,
    text_clean,
)
from backend.automations import agent_authoring, authoring, proposals, store
from backend.away_door import asked_here, expect, in_line, let_in, models, only
from backend.chat_engine import EngineError
from backend.hermes_import import api as routines_api
from backend.memory import policy as memory_policy
from backend.memory import store as memory_store
from backend.memory.models import Caller, MemoryRequestError

_log = logging.getLogger("nabla.away_lists")
router = APIRouter()

WHEN = ("kind", "cron", "once_at", "every_minutes", "timezone")        # webhook 주소(`hook`)와 서명은 비밀이다
_ROUTINE_KEYS = ("id", "name", "kind", "runner", "description", "enabled", "network", "mode", "project_id", "consent")
_OFF_KEYS = ("by", "name", "reason", "at", "changed")
CHAT = ("model", "effort", "permission", "conversation", "worktree")
_LIMITS = ("runtime_seconds", "daily_runs", "max_calls")
_OPEN_CARDS_TIMEOUT = 1.5

#: 사람이 적은 글이나 요청 제목에서 걷는 조각 - 주소, 메일, 절대 · 상대 경로, 환경 변수 이름
_HIDDEN = re.compile(
    r"""\S+://\S*|[^\s@]+@[^\s@]+\.[^\s@]+|[(\[{]*(?:\b[A-Za-z]:[\\/]|\\\\)[^"'<>|\n]*"""
    r"""|\S*(?<![\w.~/])(?:~/|/[^\s/]+/)\S*|(?:^|(?<=\s))\.\.?[\\/]\S*|\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b"""
)
_FIXED_REQUEST_TITLES = {
    "command": "Run this?",
    "file-change": "Edit files?",
    "file-read": "Read files?",
}
_REQUEST_KIND_WORDS = {
    "command": "Command",
    "file-read": "File read",
    "file-change": "File change",
    "mcp-elicitation": "Tool input",
    "permission": "Permission",
    "user_input": "Question",
    "dynamic_tool_call": "Tool call",
    "auth_refresh": "Sign-in",
}


def _safe_text(value: Any, limit: int = 240) -> str:
    """주소 · 메일 · 경로 · 비밀을 걷은 한 줄 글."""
    if not isinstance(value, str):
        return ""
    text, _ = text_clean.strip_unseen(html.unescape(value[:1000]))
    if any(row["kind"] == "secret" for row in skill_store.warnings_in(text)):
        return ""
    text = chat_engine.redact_secrets(text)
    text = " ".join(_HIDDEN.sub(" ", text).split())
    if not text or skill_store.warnings_in(text):
        return ""
    return text[:limit]


# ── 루틴 잘라내기 (단건 · 목록 공용) ──────────────────────────────────────────────────
def managed_routine(ident: str) -> dict[str, Any]:
    """이 컴퓨터에서 켜고 끄고 돌릴 수 있는 Routine 하나(직접 만든 것 포함). 가져온 Hermes Routine 과 없는 id 는 404 다."""
    row = store.definition(ident) if store.ID.fullmatch(ident) else None
    if not row or not authoring.is_managed_routine(row):
        raise HTTPException(404, "Routine not found")
    return row


def cut_agent(agent: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(agent, dict):
        return None
    engine = only(agent.get("engine"), ("model_id",))
    harness_id = agent["harness_id"] if "harness_id" in agent else roster.harness_of(agent).get("harness_id")
    return {**only(agent, ("id", "name")), "harness_id": harness_id, "engine": engine}


def cut_team(team: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(team, dict) or not isinstance(team.get("meta"), dict):
        return None
    return {"meta": only(team["meta"], ("id", "name"))}


def cut_project(project: dict[str, Any] | None) -> dict[str, Any] | None:
    return only(project, ("project_id", "name")) or None


def refs(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """루틴(또는 설정 요청의 앞뒤 정의)이 가리키는 에이전트 · 팀 · 프로젝트 · 모델을 한 번씩. 폴더 · 계정 · 끝점은 없다."""
    def named(pick) -> list[str]:
        return list(dict.fromkeys(one for row in rows if isinstance(one := pick(row), str) and one))

    def owner(row: dict[str, Any]) -> dict[str, Any]:
        return row["owner"] if isinstance(row.get("owner"), dict) else {}

    agents = [cut for ident in named(lambda row: owner(row).get("agent_id")) if (cut := cut_agent(roster.get_agent(ident))) is not None]
    teams = [cut for ident in named(lambda row: owner(row).get("team_id")) if (cut := cut_team(storage.get_structure(ident))) is not None]
    wanted = named(lambda row: row.get("project_id"))
    known = {one["project_id"]: one for one in projects.list_projects(include_hidden=True) if isinstance(one, dict) and one.get("project_id") in wanted} if wanted else {}
    model_ids = {ident for agent in agents if isinstance(ident := agent["engine"].get("model_id"), str) and ident}
    return {
        "agents": agents,
        "teams": teams,
        "projects": [cut for ident in wanted if (cut := cut_project(known.get(ident))) is not None],
        "models": models(model_ids) if model_ids else [],
    }


def _cut_status(status: Any) -> dict[str, Any]:
    st = status if isinstance(status, dict) else {}
    raw_completion = st.get("completion") if isinstance(st.get("completion"), dict) else {}
    completion = only(raw_completion, ("result", "at", "reason"))
    if "result" not in completion and isinstance(st.get("last_result"), str) and st["last_result"]:
        completion["result"] = st["last_result"]
    raw_rest = st.get("rest") if isinstance(st.get("rest"), dict) else None
    rest = None
    if raw_rest and isinstance(raw_rest.get("until"), str) and raw_rest["until"]:
        rest = {"until": raw_rest["until"]}
        reason = _safe_text(raw_rest.get("reason"), 200)
        if reason:
            rest["reason"] = reason
    return {
        "active": bool(st.get("active")),
        **only(st, ("next_run", "last_thread", "unavailable")),
        "active_chat": only(st.get("active_chat"), ("thread_id",)) or None,
        **({"completion": completion} if completion else {}),
        **({"rest": rest} if rest else {}),
    }


def cut_routine(row: dict[str, Any], *, imported: bool = False, pending_requests: int = 0) -> dict[str, Any]:
    """`GET /api/chat-cards/routines` 와 `GET /api/chat-cards/routines/{ident}` 가 함께 쓰는 Routine 한 줄."""
    owner, chat, off, limits = row.get("owner") or {}, row.get("chat"), row.get("turned_off"), row.get("limits")
    return {
        **only(row, _ROUTINE_KEYS),
        "imported": imported,
        "pending_requests": int(pending_requests),
        "owner": only(owner, ("agent_id", "team_id")),
        **({"turned_off": only(off, _OFF_KEYS)} if isinstance(off, dict) and off else {}),
        "task": only(row.get("task"), ("template",)),
        "trigger": only(row.get("trigger"), WHEN),
        "notify": only(row.get("notify"), ("when",)),
        **({"limits": only(limits, _LIMITS)} if isinstance(limits, dict) else {}),
        **({"chat": only(chat, CHAT)} if isinstance(chat, dict) else {}),
        "status": _cut_status(row.get("status")),
    }


def _pending_setup_counts(now: datetime | None = None) -> dict[str, int]:
    """대기 중인 루틴 설정 요청을 대상 id 별로 값싸게 센다(검증을 다시 돌리지 않고 파일 상태와 기한만 본다)."""
    folder = setup_requests._directory()
    if not folder.is_dir():
        return {}
    moment = now or authoring.clock()
    counts: dict[str, int] = {}
    for path in folder.glob("sur_*.json"):
        if not setup_requests._ID.fullmatch(path.stem):
            continue
        try:
            row = store.read(path)
            if (isinstance(row, dict) and row.get("id") == path.stem and row.get("kind") == "routine"
                    and row.get("state") == "pending" and isinstance(row.get("target"), str)
                    and moment < setup_requests._expires(row)):
                target = row["target"]
                counts[target] = counts.get(target, 0) + 1
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
    return counts


def pending_setup_count(ident: str, now: datetime | None = None) -> int:
    return _pending_setup_counts(now).get(ident, 0)


_def_cache_lock = threading.Lock()
_def_cache: tuple[str, dict[str, task_files._File], float] = ("", {}, float("-inf"))
_state_cache_lock = threading.Lock()
_state_cache: dict[str, tuple[tuple[int, int, int, int], dict[str, Any]]] = {}


def _list_definitions_fast() -> list[dict[str, Any]]:
    """`store.list_definitions()` 와 같은 목록을 mtime 캐시(`task_files.scan`)로 값싸게 읽는다."""
    global _def_cache
    directory = storage.registry_dir() / "automations"
    where, clock = str(directory), time.monotonic()
    with _def_cache_lock:
        known = _def_cache[1] if _def_cache[0] == where else {}
        listed = _def_cache[0] == where and clock - _def_cache[2] < task_files.MEASURE_SECONDS
    try:
        found, _unreadable, keep = task_files.scan(directory, "", known, task_files.KEPT_MAX, listed=listed)
    except OSError:
        return []
    with _def_cache_lock:
        _def_cache = (where, keep, _def_cache[2] if listed else clock)
    rows: list[dict[str, Any]] = []
    for stem in sorted(found):
        if not store.ID.fullmatch(stem):
            continue
        try:
            raw = found[stem].doc()
        except (ValueError, UnicodeDecodeError):
            continue
        row = store._upgraded(raw)
        if isinstance(row, dict) and row.get("kind") == "routine" and isinstance(row.get("id"), str) and store.ID.fullmatch(row["id"]):
            rows.append(row)
    return rows


def _read_json_cached(path: str) -> dict[str, Any] | None:
    """상태 파일 하나를 mtime · 크기 기준으로 캐시해 읽는다. 없거나 심볼릭 링크면 None, 깨졌으면 ValueError."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("Invalid state file")
    stamp = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _state_cache_lock:
        hit = _state_cache.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    with open(path, "rb") as handle:
        data = json.loads(handle.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid state JSON")
    if max(st.st_mtime_ns, st.st_ctime_ns) < time.time_ns() - task_files.SETTLED_NS:
        with _state_cache_lock:
            if len(_state_cache) > 2000:
                _state_cache.clear()
            _state_cache[path] = (stamp, data)
    return data


def _routines_list() -> dict[str, Any]:
    with read_scope.scope():
        pending_setup = _pending_setup_counts()
        state_root = storage.root() / "automation-state"
        existing_states: set[str] = set()
        try:
            with os.scandir(state_root) as listing:
                existing_states = {entry.name for entry in listing if entry.is_dir(follow_symlinks=False)}
        except OSError:
            pass
        state_base = str(state_root)

        views: list[tuple[dict[str, Any], bool]] = []
        for raw in _list_definitions_fast():
            managed = authoring.is_managed_routine(raw)
            if not managed and authoring.runner_of(raw) != authoring.IMPORTED:
                continue
            ident = raw["id"]
            if ident in existing_states:
                try:
                    status = _read_json_cached(os.path.join(state_base, ident, "state.json")) or {}
                except (OSError, ValueError, TypeError):
                    status = {"unavailable": True}
                pending_proposals = (
                    proposals.pending_count(ident)
                    if managed and raw.get("runner") == "team" and os.path.isfile(os.path.join(state_base, ident, "proposals.json"))
                    else 0
                )
            else:
                status, pending_proposals = {}, 0
            row = {
                **raw,
                **({"consent": authoring.consent_mark(raw)} if managed else {}),
                "status": status,
                **({"pending_proposals": pending_proposals} if pending_proposals else {}),
            }
            views.append((row, not managed))

        if any(isinstance(row.get("turned_off"), dict) for row, _ in views):
            enriched = agent_authoring.with_who_turned_off([row for row, _ in views])
            views = [(row, imp) for row, (_, imp) in zip(enriched, views)]

        routines = [cut_routine(row, imported=imported, pending_requests=int(row.get("pending_proposals") or 0) + pending_setup.get(row["id"], 0))
                    for row, imported in views]
        return {"routines": routines, **refs([row for row, _ in views])}


@router.get("/chat-cards/routines")
async def list_routines(request: Request):
    """이 컴퓨터의 모든 Routine(직접 만든 것과 가져온 Hermes Routine 까지)과 참조하는 이름들."""
    device = asked_here(request)
    let_in(device)
    result = await asyncio.to_thread(_routines_list)
    let_in(device)
    return result


# ── 루틴 끄기 ────────────────────────────────────────────────────────────────────────
@router.post("/chat-cards/routines/{ident}/off")
async def turn_routine_off(ident: str, request: Request, body: dict[str, Any] = Body(...)):
    """루틴을 끈다. 끄기는 그사이 바뀌었어도 된다 - `seen` 은 꼴만 본다."""
    device = asked_here(request)
    expect(body, {"seen": str})
    try:
        if await in_line(_turn_off, ident, device):
            audit.record("routine_turned_off", "Routine turned off from another computer", detail={"routine": ident})
    except (ValueError, OSError) as exc:
        raise routines_api.problem(exc) from None
    return {"id": ident}


def _turn_off(ident: str, device: ingress.Device) -> bool:
    was = managed_routine(ident).get("enabled")
    authoring.turn(ident, False, recheck=lambda: let_in(device))
    return was is True


# ── Inbox 기다림 요약 (waiting) ───────────────────────────────────────────────────────
def _cut_open_card(card: dict[str, Any]) -> dict[str, Any] | None:
    tid, iid, tool = card.get("threadId"), card.get("itemId"), card.get("tool")
    if not (isinstance(tid, str) and tid and isinstance(iid, str) and iid and isinstance(tool, str) and tool):
        return None
    raw_sender = card.get("sender") if isinstance(card.get("sender"), dict) else {}
    sender: dict[str, Any] = {"name": _safe_text(raw_sender.get("name"), 120)}
    for key in ("agent_id", "team_id"):
        if isinstance(raw_sender.get(key), str) and raw_sender[key]:
            sender[key] = raw_sender[key]
    raw_names = card.get("names") if isinstance(card.get("names"), list) else []
    names = [cleaned for raw in raw_names if (cleaned := _safe_text(raw, 120))]
    question = _safe_text(card.get("question"), 240) if tool == "nabla_build_ask" else ""
    count = card.get("count") if type(card.get("count")) is int and card["count"] >= 0 else len(names)
    return {
        "threadId": tid,
        "itemId": iid,
        "tool": tool,
        "threadTitle": _safe_text(card.get("threadTitle"), 200),
        "names": names,
        "count": count,
        "question": question or None,
        "sender": sender,
        "shownAt": card.get("shownAt") if isinstance(card.get("shownAt"), str) else "",
    }


def _request_title(row: dict[str, Any]) -> str:
    """엔진 요청의 안전한 한 줄 제목 - 명령 원문과 파일 경로는 절대 싣지 않는다."""
    kind = str(row.get("kind") or "")
    if kind in _FIXED_REQUEST_TITLES:
        return _FIXED_REQUEST_TITLES[kind]
    if kind in ("permission", "mcp-elicitation"):
        app = _safe_text(row.get("appName"), 80)
        return f"Use {app}?" if app and app != "Nabla" else "Use this app?"
    clean = _safe_text(row.get("title"), 200)
    return clean or _REQUEST_KIND_WORDS.get(kind, "Request")


def _cut_engine_request(row: dict[str, Any]) -> dict[str, Any] | None:
    tid, rid = row.get("threadId"), row.get("requestId")
    if not (isinstance(tid, str) and tid and isinstance(rid, str) and rid):
        return None
    raw_agent = row.get("agent") if isinstance(row.get("agent"), dict) else {}
    roster_agent = raw_agent.get("rosterAgent")
    clean_roster = roster_agent if isinstance(roster_agent, str) and roster._ID_RE.fullmatch(roster_agent) else None
    return {
        "threadId": tid,
        "requestId": rid,
        "kind": str(row.get("kind") or "unknown")[:40],
        "title": _request_title(row),
        "agent": {"name": _safe_text(raw_agent.get("name"), 120) or None, "rosterAgent": clean_roster},
        "createdAt": row.get("createdAt") if isinstance(row.get("createdAt"), str) else None,
    }


def _cut_setup_request(row: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(row, dict) or row.get("kind") != "routine" or row.get("state") != "pending":
        return None
    ident = row.get("id")
    after = row.get("after") if isinstance(row.get("after"), dict) else None
    if not (isinstance(ident, str) and ident and after and isinstance(after.get("id"), str) and after["id"]):
        return None
    before = row.get("before") if isinstance(row.get("before"), dict) else None
    owner = after.get("owner") if isinstance(after.get("owner"), dict) else {}
    name = _safe_text(after.get("name"), 120) or after["id"]
    by_name = _safe_text(row.get("by_name"), 120)
    return {
        "id": ident,
        "kind": "routine",
        "state": "pending",
        "change": row.get("change") if row.get("change") in ("create", "update") else "update",
        "turns_on": bool(row.get("turns_on")),
        "name": name,
        "by": row.get("by") if isinstance(row.get("by"), str) else "",
        **({"by_name": by_name} if by_name else {}),
        "created_at": row.get("created_at") if isinstance(row.get("created_at"), str) else "",
        "after": {
            **only(after, ("id", "enabled")),
            "name": name,
            "owner": only(owner, ("agent_id", "team_id")),
        },
        **({"before": only(before, ("enabled",))} if before is not None else {}),
    }


def _read_open_cards() -> list[dict[str, Any]] | None:
    """대화에서 기다리는 카드. 엔진이 답하지 않으면 None 이다 - 기다리는 것이 없다는 말과 다르다."""
    try:
        raw = engine_threads.open_cards()
    except (EngineError, OSError, ValueError):
        return None
    return [cut for row in raw if isinstance(row, dict) and (cut := _cut_open_card(row)) is not None]


def _read_setup_requests() -> list[dict[str, Any]]:
    try:
        rows = setup_requests.list_requests("pending")
    except (setup_requests.RequestError, OSError, ValueError):
        return []
    return [cut for row in rows if (cut := _cut_setup_request(row)) is not None]


def _others_counts() -> dict[str, int]:
    """이 컴퓨터의 Inbox 에서만 답하는 나머지 종류의 수. 무겁거나 프로세스 · DB 를 새로 여는 종류는 추측하지 않고 뺀다."""
    out: dict[str, int] = {}

    # 1. 비용 승인 (diagnostic 제외)
    priced: set[str] = set()
    try:
        if spend_gate.inert():
            out["cost"] = 0
        else:
            pending_cost = [
                doc for doc in spend_gate.list_approvals(states=("pending",), limit=300)
                if isinstance(doc, dict) and doc.get("approval_id") and doc.get("scope") != "diagnostic"
            ]
            out["cost"] = len(pending_cost)
            priced = {doc["task_id"] for doc in pending_cost if doc.get("scope") == "task" and isinstance(doc.get("task_id"), str)}
    except Exception:  # noqa: BLE001 - 한 종류가 못 읽혀도 나머지는 싣는다
        pass

    # 2. 팀 실행 요청(run)과 시작 승인(start) - 로컬 Inbox 와 같은 mtime 캐시(`shared_tasks`)
    try:
        run_count, start_count = 0, 0
        for task in tasks.shared_tasks():
            if (task.get("status") != "requested" or (task.get("approval") or {}).get("state") != "pending"
                    or task.get("id") in priced):
                continue
            if (task.get("source") or {}).get("kind") == "run_request":
                run_count += 1
            elif task.get("start_approval") is True:
                start_count += 1
        out["run"] = run_count
        out["start"] = start_count
    except Exception:  # noqa: BLE001
        pass

    # 3. 하드 스톱 승인
    try:
        out["hard_stop"] = len(hard_stop_approvals.pending_approvals())
    except Exception:  # noqa: BLE001
        pass

    # 4. 보고에 붙은 물음 - 로컬 Inbox 와 같은 mtime 캐시(`iter_reports`)
    try:
        out["question"] = sum(1 for doc in reports.iter_reports() if inbox_questions._card(doc) is not None)
    except Exception:  # noqa: BLE001
        pass

    # 5. 앱 연결 요청 - 폴더가 없으면 잠금 파일도 만들지 않고 0
    try:
        if not app_requests._dir(storage.root()).is_dir():
            out["app"] = 0
        else:
            open_apps = app_requests.list_requests(states=app_requests.APPROVABLE)
            out["app"] = sum(1 for doc in open_apps if (doc.get("origin") or {}).get("kind") != "apps_tab")
    except Exception:  # noqa: BLE001
        pass

    # 6. 잠근 팀 기억 요청 - 닫혔으면 0, 열려 있고 저장소가 이미 떠 있을 때만 묻는다(DB 를 새로 열지 않는다)
    try:
        if not memory_policy.shared_enabled():
            out["memory"] = 0
        else:
            mem = memory_store._store
            if mem is not None and mem._tables_ok_url and memory_policy.load_shared():
                found = mem.read_requests(Caller(kind="human", present=True))
                out["memory"] = len(found.get("waiting") or [])
    except (MemoryRequestError, OSError, ValueError):
        pass

    return out


def _waiting_sync(pending_engine: list[dict[str, Any]]) -> dict[str, Any]:
    with read_scope.scope():
        return {
            "requests": [cut for row in pending_engine if isinstance(row, dict) and (cut := _cut_engine_request(row)) is not None],
            "routines": _read_setup_requests(),
            "others": _others_counts(),
        }


@router.get("/chat-cards/waiting")
async def waiting_inbox(request: Request):
    """이 컴퓨터의 Inbox 에서 사람을 기다리는 것들 - 계획 카드, 엔진 요청, 루틴 설정 요청과 나머지 종류의 수."""
    device = asked_here(request)
    let_in(device)
    watch = getattr(request.app.state, "engine_watch", None)
    pending_engine = watch.pending() if watch is not None else []

    async def read_cards() -> list[dict[str, Any]] | None:
        try:
            async with asyncio.timeout(_OPEN_CARDS_TIMEOUT):
                return await asyncio.to_thread(_read_open_cards)
        except TimeoutError:
            return None

    cards, rest = await asyncio.gather(read_cards(), asyncio.to_thread(_waiting_sync, pending_engine))
    let_in(device)
    return {"cards": cards, **rest}
