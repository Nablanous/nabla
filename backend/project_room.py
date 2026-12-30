"""Workspace 의 방(D766) — 한 프로젝트에서 지금 벌어지는 일을 한 번에 읽고, 바뀔 때만 답한다.

옛 화면은 세션(5초) · Overview(15초) · Activity(15초)를 따로 물었고 그때마다 보관한 스레드와 30일 원장까지 훑었다. 방을 그리는 데는 보관하지 않은 세션의
껍데기와 마지막 답 한 토막이면 된다. 그래서 읽기는 하나다.

- **답.** `{cursor, engine: {state, message, truncated}, sessions: [...], reports: [...]}`. `after` 가 지금의 `cursor` 와 같으면 바뀔 때까지(`wait_ms`) 기다렸다가 답하고,
  그대로면 `{cursor, unchanged: true}` 다. `cursor` 는 내용의 지문이라 백엔드를 다시 띄워도 같은 내용은 같은 값이다. `reports` 는 이 프로젝트를 맡은 비서가 보낸 마지막 보고들이다
  (D813, 받은 차례대로) - 보낸 글은 바뀌지 않아 한 번만 읽는다.
- **엔진에 묻는 것은 방마다 하나다.** 몇 창이 보든 감시 하나가 다시 읽고(도는 세션이 있으면 `BUSY`, 없으면 `IDLE` 간격), 보는 사람이 없으면 멈춘다.
  쓰기(시작 · 보내기 · 멈춤 · 보관)와 엔진이 알리는 차례의 시작 · 끝은 `poke` 로 곧바로 다시 읽게 한다.
- **마지막 답**은 끝난 차례마다 한 번 읽는다. 도는 동안은 앞의 답을 쓰고, 없을 때만 두 차례를 한 번 읽는다. 첫 답은 그 읽기를 기다리지 않는다 - 껍데기가 먼저 서고 글이 뒤따른다.
- 엔진이 잠깐 답하지 않으면 마지막 줄을 그대로 두고 `state` 만 바꾼다 - Chat 을 다시 띄우는 동안 방이 비지 않는다.

에이전트의 답 글은 이 PC 주인의 것이다. 멤버에게는 이 답을 그대로 내지 않는다(멤버의 읽기는 공유 세션만이다 - `people_workspace`).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
import weakref
from typing import Any, Awaitable, Callable, Optional

from backend import chat_engines, engine_threads, project_sessions, reports, tasks
from backend.chat_engine import EngineError

WAIT_MAX_MS = 25_000
FRESH = 1.0                        # 이보다 새 읽기는 다시 읽지 않고 나눠 쓴다
BUSY, IDLE = 1.5, 4.0              # 보는 사람이 있는 동안 다시 읽는 간격(초) - 도는 세션이 있을 때 · 없을 때
SLICE = 1.0                        # 기다리는 요청이 상대가 떠났는지 보는 간격
REPLY_MAX = 600                    # 마지막 답 한 토막(글자)
REPLY_ROWS = 40                    # 마지막 답을 읽는 세션 - 최근 활동부터
REPLY_AT_ONCE = 4
REPORTS = 20                       # 방에 세우는 마지막 보고
NAMES_TTL = 30.0
ROOMS_MAX = 32

_log = logging.getLogger("nabla.project_room")
_ROW_KEYS = ("threadId", "title", "status", "pendingRequest", "agentId", "instanceId", "driver", "createdAt", "lastActivityAt")
_rooms: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, Room]]" = weakref.WeakKeyDictionary()
_rooms_lock = threading.Lock()                                      # `poke` 는 다른 스레드에서 온다


class Room:
    """한 프로젝트의 방. 상태는 자기 이벤트 루프에서만 바뀌고, 엔진 읽기만 스레드에서 돈다."""

    def __init__(self, project: dict[str, Any]):
        self.project = project
        self.engine: dict[str, Any] = {"state": "loading", "message": None, "truncated": False}
        self.rows: list[dict[str, Any]] = []
        self.reports: list[dict[str, Any]] = []
        self.doc: dict[str, Any] = {}
        self.cursor = ""
        self.read_at = 0.0                                          # 마지막 읽기를 **시작한** 때
        self.touched_at = 0.0                                       # 마지막으로 깨운 때 - 그 뒤에 시작한 읽기만 그 일을 본 것이다
        self.waiters = 0
        self.lock = asyncio.Lock()
        self.changed = asyncio.Event()
        self.poked = asyncio.Event()
        self.watcher: Optional[asyncio.Task] = None
        self.reader: Optional[asyncio.Task] = None
        self.replies: dict[str, tuple[str, Optional[dict[str, Any]]]] = {}   # 스레드 → (run 과 상태, 마지막 답)
        self.agents: dict[str, dict[str, Any]] = {}
        self.agents_at = 0.0
        self.makers: dict[str, Optional[str]] = {}

    # ── 읽기 ────────────────────────────────────────────────────────────────
    async def refresh(self, *, max_age: float = 0.0) -> None:
        asked = time.monotonic() - max_age
        async with self.lock:
            # 같은 시각이면 다시 읽는다 - Windows 의 시계는 16ms 씩 뛰어, 그 사이의 쓰기를 못 본 읽기일 수 있다
            if self.doc and self.read_at > max(asked, self.touched_at):
                return                                              # 기다리는 사이 다른 요청이 읽었다
            started = time.monotonic()
            (engine, rows), told = await asyncio.to_thread(lambda: (self._read(), self._read_reports()))
            self.read_at = started
            self.engine, self.reports = engine, told
            if rows is not None:
                self.rows = rows
                live = {row["threadId"] for row in rows}
                self.replies = {tid: kept for tid, kept in self.replies.items() if tid in live}
            self._publish()
        if self.reader is None or self.reader.done():
            missing = self._missing()
            if missing:
                self.reader = asyncio.create_task(self._read_replies(missing))

    def _read(self) -> tuple[dict[str, Any], Optional[list[dict[str, Any]]]]:
        """엔진의 폴더 읽기 한 번. 줄을 못 읽었으면 None 이다(마지막 줄을 그대로 둔다)."""
        read = project_sessions.active_threads(self.project, fresh=True)
        state = read["state"]
        engine = {"state": state, "message": read.get("message"), "truncated": bool(read.get("truncated"))}
        if state != "ok":
            return engine, [] if state == project_sessions.NOT_SET_UP else None
        roots = {project_sessions._path_key(root) for root in project_sessions.roots(self.project, all_clones=True)}
        agents = self._agents(read["rows"])
        rows = []
        for row in read["rows"]:
            folder = str(row.get("workspacePath") or "").replace("\\", "/").rstrip("/")
            rows.append({**{key: row.get(key) for key in _ROW_KEYS}, **agents[_agent_key(row)], "madeBy": self._maker(row["threadId"]),
                         # 경로는 싣지 않는다 - 프로젝트 폴더가 아니면 그 worktree 의 폴더 이름만이다
                         "worktree": folder.rsplit("/", 1)[-1] if folder and project_sessions._path_key(folder) not in roots else None,
                         "run": row.get("latestRunId")})
        return engine, rows

    def _read_reports(self) -> list[dict[str, Any]]:
        """맡은 비서의 마지막 보고들. 지금 읽지 못하면 앞의 것을 그대로 둔다."""
        kept = {row["id"]: row for row in self.reports}
        try:
            ids = reports.project_report_ids(self.project["project_id"])[-REPORTS:]
            return [row for ident in ids if (row := kept.get(ident) or _report(reports.get_report(ident)))]
        except (OSError, tasks.TaskError):
            return self.reports

    def _agents(self, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """에이전트의 이름과 팀 - 로스터와 엔진 목록을 읽는 일이라 모르는 상대가 나오거나 `NAMES_TTL` 이 지났을 때만 다시 짓는다."""
        if time.monotonic() - self.agents_at > NAMES_TTL or any(_agent_key(row) not in self.agents for row in rows):
            visible = project_sessions._session_agents(rows)
            engine_name = chat_engines.display_namer()
            self.agents = {_agent_key(row): project_sessions._agent_of(row, engine_name, visible) for row in rows}
            self.agents_at = time.monotonic()
        return self.agents

    def _maker(self, thread_id: str) -> Optional[str]:
        """Nabla 가 만든 스레드의 호출자(`tui` · `task`). 기록은 만들기 전에 선다 - 한 번 읽은 답은 그대로다. 깨진 기록만 다시 읽는다."""
        if thread_id not in self.makers:
            found, record = engine_threads.admission_record(thread_id)
            if found == "broken":
                return None
            self.makers[thread_id] = record["caller"]["kind"] if found == "ok" else None
        return self.makers[thread_id]

    # ── 마지막 답 ────────────────────────────────────────────────────────────
    def _missing(self) -> list[tuple[str, str, bool]]:
        out = []
        for row in self.rows[:REPLY_ROWS]:
            key = _run_key(row)
            previous, reply = self.replies.get(row["threadId"], ("", None))
            running = row["status"] in engine_threads.RUNNING
            if key and previous != key and not (running and reply):
                out.append((row["threadId"], key, running))
        return out if self.engine["state"] == "ok" else []

    async def _read_replies(self, missing: list[tuple[str, str, bool]]) -> None:
        gate = asyncio.Semaphore(REPLY_AT_ONCE)

        async def one(thread_id: str, key: str, running: bool) -> None:
            async with gate:
                try:
                    view = await asyncio.to_thread(engine_threads.peek, thread_id, runs=2 if running else 1)
                except EngineError as exc:
                    if exc.status == 404 or running:
                        self.replies[thread_id] = (key, None)       # 사라진 스레드와 도는 차례는 다시 묻지 않는다
                    return
                self.replies[thread_id] = (key, _last_reply(view))

        await asyncio.gather(*(one(*item) for item in missing))
        self._publish()

    # ── 알리기 ───────────────────────────────────────────────────────────────
    def _publish(self) -> None:
        sessions = []
        for row in self.rows:
            kept = self.replies.get(row["threadId"])
            sessions.append({**{k: v for k, v in row.items() if k != "run"}, "reply": kept[1] if row.get("run") and kept else None})
        doc = {"engine": self.engine, "sessions": sessions, "reports": self.reports}
        cursor = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
        if cursor == self.cursor:
            return
        self.doc, self.cursor = doc, cursor
        self.changed.set()
        self.changed = asyncio.Event()

    def answer(self, after: str) -> dict[str, Any]:
        return {"cursor": self.cursor, "unchanged": True} if after == self.cursor else {"cursor": self.cursor, **self.doc}

    # ── 기다리기 ──────────────────────────────────────────────────────────────
    def touch(self) -> None:
        self.touched_at = time.monotonic()
        self.poked.set()

    async def wait(self, seconds: float, gone: Optional[Callable[[], Awaitable[bool]]] = None) -> None:
        """바뀌거나(`changed`) 시간이 다 되거나 상대가 떠날(`gone`) 때까지. 기다리는 동안만 감시가 돈다."""
        changed = self.changed
        deadline = time.monotonic() + seconds
        self.waiters += 1
        if self.watcher is None or self.watcher.done():
            self.watcher = asyncio.create_task(self._watch())
        try:
            while not changed.is_set() and (left := deadline - time.monotonic()) > 0:
                try:
                    await asyncio.wait_for(changed.wait(), min(SLICE, left))
                except asyncio.TimeoutError:
                    if gone is not None and await gone():
                        return
        finally:
            self.waiters -= 1

    async def _watch(self) -> None:
        while self.waiters > 0:
            busy = any(row.get("status") in engine_threads.RUNNING for row in self.rows)
            try:
                await asyncio.wait_for(self.poked.wait(), max(0.0, self.read_at + (BUSY if busy else IDLE) - time.monotonic()))
            except asyncio.TimeoutError:
                pass
            self.poked.clear()
            if self.waiters <= 0:
                return
            try:
                await self.refresh()
            except Exception:  # noqa: BLE001 - 읽기 하나의 뜻밖의 실패가 방을 멈추지 않는다. 다음 간격에 다시 읽는다
                _log.warning("Could not read the project room", exc_info=True)
                self.read_at = time.monotonic()


def _agent_key(row: dict[str, Any]) -> str:
    return str(row.get("agentId") or row.get("instanceId") or row.get("driver") or "")


def _run_key(row: dict[str, Any]) -> str:
    """같은 차례가 준비에서 실행으로 넘어가도 앞의 답을 다시 묻지 않는다."""
    status = row.get("status")
    phase = "running" if status in engine_threads.RUNNING else status
    return f"{row['run']}:{phase}" if row.get("run") else ""


def _report(doc: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    return doc and {"id": doc["id"], "at": doc["received_at"], "by": doc["source"]["sender"], "title": doc["title"], "text": doc["body"][:REPLY_MAX]}


def _last_reply(view: dict[str, Any]) -> Optional[dict[str, Any]]:
    for run in [run for run in view.get("runs") or [] if isinstance(run, dict)]:       # 새로운 것부터다(계약 6a)
        text = run.get("finalText")
        if isinstance(text, str) and text.strip():
            text = text.strip()
            return {"text": text[:REPLY_MAX] + ("…" if len(text) > REPLY_MAX else ""), "at": run.get("completedAt")}
    return None


def _room(project: dict[str, Any]) -> Room:
    with _rooms_lock:
        rooms = _rooms.setdefault(asyncio.get_running_loop(), {})
    room = rooms.pop(project["project_id"], None) or Room(project)
    room.project = project                                          # 등록부가 바뀌었으면(클론을 더했다) 다음 읽기부터 그 폴더도 본다
    rooms[project["project_id"]] = room                             # 최근에 연 방이 뒤다
    for ident in [ident for ident, kept in rooms.items() if not kept.waiters and kept is not room][:max(0, len(rooms) - ROOMS_MAX)]:
        del rooms[ident]
    return room


async def read(project: dict[str, Any], *, after: str = "", wait_ms: int = 0, gone: Optional[Callable[[], Awaitable[bool]]] = None) -> dict[str, Any]:
    """방의 지금 - `after` 가 지금과 같으면 바뀔 때까지 최대 `wait_ms` 를 기다린다."""
    room = _room(project)
    await room.refresh(max_age=FRESH if not wait_ms else IDLE)
    if after and after == room.cursor and wait_ms > 0:
        await room.wait(min(wait_ms, WAIT_MAX_MS) / 1000, gone)
    return room.answer(after)


def poke(project_id: Optional[str] = None) -> None:
    """방을 곧바로 다시 읽게 한다(어느 스레드에서 불러도 된다). `project_id` 를 모르면(엔진이 스레드만 알릴 때) 기억하는 방 모두다."""
    with _rooms_lock:
        known = [(loop, list(rooms.items())) for loop, rooms in _rooms.items()]
    for loop, rooms in known:
        for ident, room in rooms:
            if project_id is None or ident == project_id:
                try:
                    loop.call_soon_threadsafe(room.touch)
                except RuntimeError:
                    break                                           # 그 사이 루프가 닫혔다


project_sessions.on_change(poke)
engine_threads.on_turn(poke)
