"""Nabla 가 만든 엔진 스레드의 감시자(D651 3단계 - 설계 §4.8 · §4.10 · §4.11) — 묶음 상태 읽기, 기다리는 요청의 메모리 표, 바뀐 스레드 알리기.

v1 은 묻기(polling)다. 엔진의 WS 를 붙들거나 엔진이 밀어 보내게 하지 않는다 - 재시작 뒤 맞추려면 결국 묻기가 또 필요하다(§4.11).

- **잇기.** 앱이 뜰 때 기록(`inbox/engine-threads/`)의 열린 스레드를 나이와 무관하게 모두 한 번 읽어 잇는다(§4.10 의 Nabla 재시작 - 사람의 답을 하루 넘게
  기다리는 스레드도 Inbox 에 다시 선다). 60초마다 기록을 다시 훑고, 같은 프로세스의 새 걸음은 `engine_threads.subscribe` 의 알림(`nudge`)으로 바로 안다.
- **묶음 읽기.** 2초마다 때가 된 스레드를 50 개씩 묶어 `POST /api/nabla/threads/status` 로 읽는다. 도는 run 이 있거나 30초 안에 걸음이 나갔거나 run id 가 빈 걸음이
  있는 스레드는 매번(2초), 사람의 답만 기다리는 스레드는 15초마다, 조용한 열린 스레드는 60초마다다. 24시간 수평선은 조용한 스레드에만 건다 - 마지막 걸음이
  그보다 오래된 조용한 스레드는 한 번 읽은 뒤 새 걸음이 올 때까지 읽지 않고, 도는 run · 기다리는 요청이 있는 스레드는 마지막 걸음이 오래돼도 읽는다(`_live`).
- **요청 표.** 사람이 볼 요청(기다리는 것 · 답이 에이전트에게 닿지 못한 것)은 묶음 답에서 읽어 메모리
  표를 고친다 - 수가 같아도 다른 요청일 수 있다(Chat 에서 답한 사이 온 새 질문). Inbox 가 `GET /api/engine/requests` 로 읽는다. 요청 글(`detail` ·
  `questions`)은 화면에만 간다: 이 표는 메모리에만 있고 비밀 꼴을 가리며 기록 · 감사에 싣지 않는다(§4.8 의 5). 같은 읽기로 run id 가 빈 걸음을 채운다(`engine_threads.reconcile`).
- **사라진 스레드.** 엔진이 모르는 스레드(`missing`)는 기록을 닫는다 - 만들기가 아직 답을 기다리는 동안(2분)은 기다린다.
- **알림.** 상태 · run · 기다리는 요청 수가 바뀐 스레드는 듣는 쪽(`subscribe` - Task 상태 고치기 같은 것)에 사건 하나로 알린다. 듣는 쪽은 감시자의 일꾼 스레드에서
  불리므로 짧아야 한다(이벤트 루프의 일은 그쪽이 `run_coroutine_threadsafe` 로 넘긴다).
- **멈춤.** 앱이 끝날 때 멈춘다(`close`). 도는 읽기(최대 5초)는 기다리지 않고 버린다 - 다음 기동이 기록에서 다시 잇는다.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from backend import chat_engine, chat_engines, engine_threads
from backend.chat_engine import EngineError

_log = logging.getLogger("nabla.engine_watch")

INTERVAL = 2.0                    # 도는 스레드를 읽는 주기(초) - 루프의 한 박자다
SLOW = 15.0                       # 사람의 답만 기다리는 스레드
IDLE = 60.0                       # 조용한 열린 스레드 · 기록을 다시 훑는 주기
FRESH = 30.0                      # 걸음이 나간 뒤 매 박자 읽는 동안
HORIZON = 24 * 3600.0             # 조용한 스레드를 읽는 동안(마지막 걸음부터) - 도는 · 기다리는 스레드에는 걸지 않는다
CREATE_GRACE = 120.0              # 엔진이 아직 모르는 새 스레드를 사라졌다고 보지 않는 동안
BACKOFF = 10.0                    # 엔진이 닿지 않을 때 다시 묻기까지
UNACKED_WINDOW = 600.0            # run id 가 빈 걸음을 채우려고 애쓰는 동안 - 그 뒤는 보내지 못한 걸음으로 두고 매 박자 읽지 않는다
ANSWERS = ("approve", "questions", "none")
QUESTION_CHARS_MAX = 10_000


def _age(stamp: Any) -> Optional[float]:
    """ISO 시각부터 지금까지의 초 - 못 읽으면 None."""
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds()


def _text(value: Any, limit: int) -> Optional[str]:
    return value[:limit] if isinstance(value, str) else None


def _unacked(record: dict[str, Any]) -> bool:
    """엔진이 받았는지 아직 모르는 메시지 걸음이 있는가(보낸 지 10분 안) - 그동안 그 스레드를 매 박자 읽어 run id 를 채운다(`reconcile`)."""
    for step in record.get("dispatches") or []:
        if step.get("message_id") and step.get("run_id") is None and not step.get("refused"):
            age = _age(step.get("at"))
            if age is None or age < UNACKED_WINDOW:
                return True
    return False


def _open_requests(row: dict[str, Any]) -> int:
    """사람이 볼 요청의 수. 옛 엔진은 `undeliveredAnswerCount` 를 싣지 않는다."""
    return sum(count for count in (row.get("pendingRequestCount"), row.get("undeliveredAnswerCount")) if isinstance(count, int))


def _pickable(rows: Any) -> list[dict[str, Any]]:
    """고른 값은 그대로 에이전트에게 가야 해서 `detail` 처럼 자르거나 가리지 않는다. 그대로 실을 수 없으면 통째로 비우고 Chat 에서 답한다(D730)."""
    try:
        questions = [{"id": row["id"], "header": row["header"], "question": row["question"], "multiSelect": row["multiSelect"] is True,
                      "options": [{key: option[key] for key in ("value", "label", "description")} for option in row["options"]]} for row in rows]
        texts = [text for q in questions for text in (q["id"], q["header"], q["question"], *(t for option in q["options"] for t in option.values()))]
        safe = sum(map(len, texts)) <= QUESTION_CHARS_MAX and all(chat_engine.redact_secrets(text) == text for text in texts)
    except (KeyError, TypeError):
        return []
    return questions if safe and all(q["options"] for q in questions) else []


def _member(row: Any) -> dict[str, Any]:
    """대화의 에이전트가 일을 맡긴 다른 에이전트가 물으면 그 에이전트. 기본 에이전트의 이름은 엔진이 모른다."""
    if not isinstance(row, dict):
        return {}
    name = _text(row.get("name"), 200) or chat_engines.display_name(row.get("instanceId"))
    return {"agent": {"name": name or None, "agentId": None, "rosterAgent": None}}


def clean_request(row: Any) -> Optional[dict[str, Any]]:
    """엔진의 요청 한 줄 → 표의 꼴. 요청 id 가 없거나 사람이 볼 것이 아니면 None. 글은 길이를 자르고 비밀 꼴을 가린다(명령 줄에 비밀이 섞일 수 있다)."""
    if not isinstance(row, dict) or not isinstance(row.get("requestId"), str) or not chat_engine._RUN_RE.fullmatch(row["requestId"]):
        return None
    status = row.get("status", "pending")
    if status not in ("pending", "undelivered"):
        return None
    detail = row.get("detail")
    return {"requestId": row["requestId"], "status": status, "runId": _text(row.get("runId"), 512), "kind": _text(row.get("kind"), 40) or "unknown",
            "title": _text(row.get("title"), 200) or "", "appName": _text(row.get("appName"), 80), "createdAt": _text(row.get("createdAt"), 64),
            "detail": chat_engine.redact_secrets(detail)[:2000] if isinstance(detail, str) else "",
            "answer": row.get("answer") if row.get("answer") in ANSWERS else "none", "questions": _pickable(row.get("questions")),
            **_member(row.get("member"))}


class EngineWatch:
    """감시자 하나 - 앱마다 하나다(`app.state.engine_watch`). `poll_once` 는 한 박자를 같은 스레드에서 돈다(시험이 바로 부른다)."""

    def __init__(self, *, interval: float = INTERVAL, slow: float = SLOW, idle: float = IDLE, fresh: float = FRESH,
                 horizon: float = HORIZON, grace: float = CREATE_GRACE, clock: Callable[[], float] = time.monotonic):
        self.interval, self.slow, self.idle, self.fresh, self.horizon, self.grace = interval, slow, idle, fresh, horizon, grace
        self._clock = clock
        self._lock = threading.Lock()
        self._known: dict[str, dict[str, Any]] = {}         # 스레드 → 그 기록(열린 것)
        self._status: dict[str, dict[str, Any]] = {}        # 스레드 → 엔진의 마지막 상태 줄
        self._requests: dict[str, list[dict[str, Any]]] = {}
        self._due: dict[str, float] = {}
        self._nudged: dict[str, float] = {}
        self._stale: set[str] = set()                       # 알림이 와서 기록을 다시 읽을 스레드
        self._listeners: list[Callable[[dict[str, Any]], Any]] = []
        self._scanned: Optional[float] = None
        self._task: Optional[asyncio.Task] = None
        self._wake: Optional[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = None
        self._stopping = False
        self._failed_once = False

    def _signal_wake(self) -> None:
        if self._wake is not None:
            with contextlib.suppress(RuntimeError):
                self._wake[0].call_soon_threadsafe(self._wake[1].set)

    # ── 수명 ────────────────────────────────────────────────────────────
    async def start(self) -> None:
        self._stopping = False
        self._wake = (asyncio.get_running_loop(), asyncio.Event())
        engine_threads.subscribe(self.nudge)
        self._task = self._wake[0].create_task(self._loop(), name="engine-watch")

    async def close(self, grace: float = 1.0) -> None:
        """멈춘다 - 루프를 거두고 알림을 끊는다. 도는 읽기는 일꾼 스레드에서 제 시간 상한까지 가다 버려진다(기다리지 않는다)."""
        self._stopping = True
        self._signal_wake()
        engine_threads.unsubscribe(self.nudge)
        task, self._task, self._wake = self._task, None, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(asyncio.shield(task), grace)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _next_wait(self) -> float:
        now = self._clock()
        with self._lock:
            if self._stale or self._scanned is None:
                return 0.0
            return min([max(0.0, self._scanned + self.idle - now), *(max(0.0, self._due.get(t, now) - now) for t in self._known)])

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                await asyncio.to_thread(self.poll_once)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 한 박자의 실패가 감시를 멈추지 않는다
                if not self._failed_once:
                    self._failed_once = True
                    _log.warning("engine watch: one round failed (%s)", type(exc).__name__)
            await asyncio.sleep(self.interval)
            if self._stopping:
                break
            event = self._wake[1] if self._wake else None
            if event is not None:
                event.clear()
            extra = self._next_wait()
            if extra > 0:
                with contextlib.suppress(asyncio.TimeoutError):
                    await (asyncio.wait_for(event.wait(), timeout=extra) if event else asyncio.sleep(extra))

    # ── 듣기 · 알리기 ───────────────────────────────────────────────────
    def subscribe(self, listener: Callable[[dict[str, Any]], Any]) -> None:
        """바뀐 스레드의 사건 `{threadId, caller, status, latestRunId, activeRunId, pendingRequestCount, runs, missing}` 을 듣는다."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[dict[str, Any]], Any]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def nudge(self, thread_id: str) -> None:
        """새 걸음이 나간 스레드 - 다음 박자에 그 기록을 다시 읽고 엔진에 묻고, `fresh` 초 동안 매 박자 읽는다."""
        with self._lock:
            now = self._clock()
            self._nudged[thread_id] = now
            self._due[thread_id] = now
            self._stale.add(thread_id)
        self._signal_wake()

    def _emit(self, event: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception as exc:  # noqa: BLE001 - 듣는 쪽의 실패가 감시를 멈추지 않는다
                _log.warning("engine watch: a listener failed (%s)", type(exc).__name__)

    # ── 읽기 ────────────────────────────────────────────────────────────
    def pending(self) -> list[dict[str, Any]]:
        """기다리는 요청 전부(Inbox 의 엔진 줄) - 줄마다 그 스레드의 호출자와 묻는 에이전트를 붙인다. 오래된 것부터."""
        with self._lock:
            rows = []
            for thread_id, requests in self._requests.items():
                record = self._known.get(thread_id) or {}
                caller = record.get("caller") or {}
                target = record.get("target") or {}
                for request in requests:
                    rows.append({"threadId": thread_id,
                                 "caller": {"kind": caller.get("kind"), "key": caller.get("key"), "label": caller.get("label") or ""},
                                 "agent": {"name": target.get("name"), "agentId": target.get("agent_id"), "rosterAgent": target.get("roster_agent")},
                                 **request})
        rows.sort(key=lambda row: (row.get("createdAt") or "", row["requestId"]))
        return rows

    def status_of(self, thread_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._status.get(thread_id)
            return dict(row) if row else None

    def in_flight(self) -> list[str]:
        """마지막 읽기에서 차례가 돌거나 사람의 답을 기다리던 스레드 - 끝내기 · 업데이트 앞의 물음(`engine_threads.active_threads`)이 먼저 묻는다."""
        with self._lock:
            return [thread_id for thread_id, row in self._status.items()
                    if thread_id in self._known and engine_threads.turn_in_flight(row)]

    def forget_request(self, thread_id: str, request_id: str) -> None:
        """답했거나 이미 답한(늦은 409) 요청을 표에서 걷는다 - 다음 읽기를 기다리지 않는다."""
        with self._lock:
            rows = self._requests.get(thread_id) or []
            kept = [row for row in rows if row["requestId"] != request_id]
            if kept:
                self._requests[thread_id] = kept
            else:
                self._requests.pop(thread_id, None)
            self._due[thread_id] = self._clock()
        self._signal_wake()

    # ── 한 박자 ─────────────────────────────────────────────────────────
    def _scan(self, now: float) -> None:
        """기록을 다시 훑는다 - 열린 기록 가운데 읽을 스레드(`_live`)만 목록에 둔다. 닫힌 기록은 표에서도 걷는다.
        기동 뒤 첫 훑기는 열린 기록을 나이와 무관하게 모두 한 번 읽는다(§4.10 - 사람의 답을 하루 넘게 기다리는 스레드가 재시작 뒤에도 Inbox 에 선다). 그 뒤의
        훑기는 24시간보다 오래 쓰이지 않은 파일을 열지 않는다(`list_records` 의 `within` - 기록은 쌓이기만 한다). 이미 읽던 스레드는 예외다."""
        with self._lock:
            first = self._scanned is None
            watched = set(self._known) | set(self._nudged)
        records = engine_threads.list_records(within=None if first else self.horizon, include=watched)
        with self._lock:
            keep: dict[str, dict[str, Any]] = {}
            for record in records:
                thread_id = record["thread_id"]
                if record.get("closed_at"):
                    continue
                if first or self._live(thread_id, record, now):
                    keep[thread_id] = record
                    self._due.setdefault(thread_id, now)
            for gone in set(self._known) - set(keep):
                self._drop(gone)
            self._known = keep
            self._scanned = now

    def _live(self, thread_id: str, record: dict[str, Any], now: float) -> bool:
        """잠금 안에서 부른다 - 이 스레드를 계속 읽는가. 마지막 걸음이 24시간 안이거나, run id 가 빈 걸음이 있거나, 막 알림이 왔거나, 아직 한 번도 읽지 못했거나
        (기동 때 이었는데 엔진이 닿지 않았다), 마지막 읽기가 도는 run · 사람을 기다리는 요청을 봤으면 읽는다. 수평선은 조용한 스레드에만 건다 - 기다리는 요청은
        마지막 걸음이 오래돼도 남는다(자동 거절이 없다 - §8.2). 조용한 옛 스레드는 한 번 읽은 뒤 걷는다(새 걸음의 알림이 다시 잇는다)."""
        age = _age(engine_threads.last_activity(record))
        if age is None or age <= self.horizon or _unacked(record) or now - self._nudged.get(thread_id, -1e18) <= self.fresh:
            return True
        row = self._status.get(thread_id)
        if row is None:
            return thread_id in self._known
        count = row.get("pendingRequestCount")
        return (row.get("status") in engine_threads.RUNNING | engine_threads.WAITING
                or (isinstance(count, int) and not isinstance(count, bool) and count > 0))

    def _drop(self, thread_id: str) -> None:
        self._status.pop(thread_id, None)
        self._requests.pop(thread_id, None)
        self._due.pop(thread_id, None)
        self._nudged.pop(thread_id, None)
        self._known.pop(thread_id, None)

    def _due_now(self, now: float) -> list[str]:
        # 알림이 온 스레드는 기록을 다시 읽는다 - 새 걸음(run id 가 빈 걸음 · 후속 Task 로 바뀐 호출자)이 감시자의 사본에 바로 선다
        with self._lock:
            stale, self._stale = self._stale, set()
        for thread_id in stale:
            record = engine_threads.read_record(thread_id)
            with self._lock:
                if record is not None and not record.get("closed_at"):
                    self._known[thread_id] = record
                else:
                    self._drop(thread_id)                       # 닫혔거나 없어진 기록 - 표에서도 걷는다(다시 열리면 다음 알림이 다시 잇는다)
        with self._lock:
            return [thread_id for thread_id in self._known if self._due.get(thread_id, now) <= now]

    def _next(self, thread_id: str, row: Optional[dict[str, Any]], now: float) -> float:
        unacked = _unacked(self._known.get(thread_id) or {})
        fresh = now - self._nudged.get(thread_id, -1e18) <= self.fresh
        status = (row or {}).get("status")
        waiting = _open_requests(row or {}) > 0
        if fresh or unacked or (status in engine_threads.RUNNING | engine_threads.WAITING and not waiting):
            return now + self.interval
        if waiting:
            return now + self.slow                                    # 사람의 답만 기다린다 - 답은 Inbox 의 누름이 `forget_request` 로 앞당긴다
        return now + self.idle

    def poll_once(self) -> dict[str, Any]:
        """한 박자 - 때가 된 스레드를 묶어 읽고 표를 고친다. 답 `{polled, changed, missing}`(시험 · 기록용)."""
        now = self._clock()
        if self._scanned is None or now - self._scanned >= self.idle:
            self._scan(now)
        due = self._due_now(now)
        report: dict[str, Any] = {"polled": 0, "changed": [], "missing": []}
        for start in range(0, len(due), engine_threads.BATCH):
            if self._stopping:
                break
            batch = due[start:start + engine_threads.BATCH]
            try:
                answer = engine_threads.statuses(batch)
            except EngineError:
                answer = {"threads": {}, "missing": []}
            now = self._clock()
            failed = set(batch).difference(answer["threads"], answer["missing"])
            with self._lock:
                for thread_id in failed:
                    self._due[thread_id] = now + BACKOFF
            report["polled"] += len(batch) - len(failed)
            for thread_id, row in answer["threads"].items():
                if self._stopping:
                    return report
                if self._apply(thread_id, row, now):
                    report["changed"].append(thread_id)
            for thread_id in answer["missing"]:
                if self._missing(thread_id, now):
                    report["missing"].append(thread_id)
        return report

    def _apply(self, thread_id: str, row: dict[str, Any], now: float) -> bool:
        """상태 줄 하나 - 요청 원문은 상태 캐시에 두지 않고 가린 사본만 요청 표에 둔다."""
        with self._lock:
            before = self._status.get(thread_id)
            record = self._known.get(thread_id) or {}
            self._status[thread_id] = {k: v for k, v in row.items() if k not in ("pendingRequests", "undeliveredAnswers")}
            count = _open_requests(row)
            unacked = _unacked(record)
            if count == 0:
                self._requests.pop(thread_id, None)
        if count or unacked:
            self._read_view(thread_id, row, count, unacked)
        with self._lock:
            self._due[thread_id] = self._next(thread_id, row, now)
        keys = ("status", "latestRunId", "activeRunId", "pendingRequestCount")
        changed = before is None or any(before.get(key) != row.get(key) for key in keys)
        if changed:
            self._emit({"threadId": thread_id, "caller": dict(record.get("caller") or {}), "missing": False,
                        **{key: row.get(key) for key in keys}, "runs": list(row.get("runs") or [])})
        return changed

    def _read_view(self, thread_id: str, view: dict[str, Any], count: int, unacked: bool) -> None:
        # 옛 엔진은 요청 수만 보내고 run 에 메시지 id 가 없다.
        if not isinstance(view.get("pendingRequests"), list) or not isinstance(view.get("undeliveredAnswers"), list):
            try:
                view = engine_threads.read(thread_id, limit=1, max_chars=200)
            except EngineError:
                return
        if unacked and engine_threads.reconcile(thread_id, view):
            record = engine_threads.read_record(thread_id)
            with self._lock:
                if record is not None and thread_id in self._known:
                    self._known[thread_id] = record
        shown = [*(view.get("pendingRequests") or []), *(view.get("undeliveredAnswers") or [])]
        rows = [clean for clean in map(clean_request, shown) if clean is not None]
        with self._lock:
            if rows and count:
                self._requests[thread_id] = rows
            else:
                self._requests.pop(thread_id, None)

    def _missing(self, thread_id: str, now: float) -> bool:
        """엔진이 모르는 스레드 - 만들기가 아직 답을 기다리는 중이면 기다리고, 아니면 기록을 닫고 알린다."""
        with self._lock:
            record = self._known.get(thread_id) or {}
        acked = any(step.get("run_id") for step in record.get("dispatches") or [])
        age = _age(record.get("created_at"))
        if not acked and (age is None or age < self.grace):
            with self._lock:
                self._due[thread_id] = now + self.interval
            return False
        engine_threads.close(thread_id, reason="missing")
        with self._lock:
            self._drop(thread_id)
        self._emit({"threadId": thread_id, "caller": dict(record.get("caller") or {}), "missing": True, "status": None,
                    "latestRunId": None, "activeRunId": None, "pendingRequestCount": 0, "runs": []})
        return True
