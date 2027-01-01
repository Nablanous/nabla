"""개인 에이전트 깨우기(D497 · D499)의 보내기 — 쓸기 · 신호 · 연결마다 한 줄 · 상한과 묶기(OQ-W30) · 재시도 · 멈춤 · 구독 확인(challenge). 판정과 저장은 `pa_wake`,
HTTP 한 길은 `pa_wake_http` 다.

알림 채널의 `Notifier`(D182)와 같은 꼴이다 — 서버 하나에 하나(`WakeService`)이고 기동이 `start`, 종료가 `close` 를 부른다. 막지 않는다: 신호(`nudge` · 원장의 구독)는
바로 돌아오고 예외를 내지 않으며, 생성기 · 일꾼 · 기록의 실패는 원장 쓰기 · run · 요청을 기다리게 하지 않는다(§9.10). 대기열은 메모리다 — 사건을 디스크에 남기지
않고, 재시작 뒤에는 저장된 피드 위치 뒤의 항목을 다시 짓는다(같은 `eventId` — 적어도 한 번).

- **신호와 바닥(§6).** 원장(D494)의 덧붙이기 구독으로 `task.*` 행을 받으면 그 연결을 다시 쓸고, 1분마다 깨울 길이 있는 연결을 모두 쓴다(구독 큐는 넘치면 줄을 버린다).
  사람의 메모는 원장의 종류가 아니라서 메모 라우트(`inbox_api.add_report_note`)가 저장 뒤 `nudge` 를 부른다. 쓸기는 연결마다 한 번에 하나다.
- **연결마다 한 줄(§9.6).** 연결마다 한 번에 POST 하나, 10분에 30번(시도마다 센다 — Hermes 의 관문은 POST 마다 에이전트를 돌린다). 넘치면 보내지 않고 쥐었다가 창이
  열릴 때 목적지마다 가장 새 사건 하나만 보낸다 — 쥐고 있는 동안 도착한 사건도, 상한이 열리기를 기다린 재시도도 그 묶기에 든다. 나머지는 버린다 — 깨어난
  PA 는 피드에서 전부 읽는다. 창이 열린 뒤에 온 사건은 묶지 않는다. `quiet_hours` 는 걸지 않는다(PA 는 24/7 이다).
- **재시도(§9.4).** 연결 실패 · 시간 초과 · 408 · 425 · 429 · 5xx 를 네 번까지(바로 · 30초 · 2분 · 8분, ±20%), `Retry-After` 는 10분까지 따른다. 시도마다 `eventId` 와
  본문 바이트는 같고 시각과 서명은 새로다. 410 · 413 · 그 밖의 4xx · 3xx 는 다시 하지 않는다. 보내기 직전마다(재시도 간격 · 상한을 기다린 뒤의 다시 보내기도) 그
  목적지가 아직 살아 있는지 · 항목이 아직 피드에 있는지 다시 잰다(캐시 없음).
- **멈춤(§9.5).** 사건 다섯이 잇달아 실패하거나 한 시간 동안 성공이 없으면 그 목적지를 멈춘다(`pa_wake.record_outcome`) — 구독은 성공한 갱신이, webhook 은 사람의
  `Resume` 이 푼다. 멈춘 동안의 사건은 쌓지 않는다. 상한을 기다리다 더 새 사건에 밀려 그만둔 재시도도 실패한 사건 하나로 센다(이미 실패한 시도다).
"""
from __future__ import annotations

import asyncio
import logging
import random
import secrets
import time
from collections import deque
from datetime import datetime
from typing import Any, Callable, Optional

from backend import audit, channel_calls, pa_wake, tasks
from backend import pa_wake_http as http
from backend.optional_modules import lazy

# MCP 처리 코드는 공개판에 없다 — 처음 쓸 때 읽어 MCP 없는 설치에서도 이 모듈이 import 된다(backend/optional_modules.py, 2026-11-14 결정)
protocol = lazy("backend.mcp.events_protocol")

_log = logging.getLogger("nabla.pa_wake")

ATTEMPTS = 4
RETRY_DELAYS = (30.0, 120.0, 480.0)              # 첫 시도 뒤 — 30초 · 2분 · 8분(±20%)
RETRY_AFTER_CAP = 600.0                          # `Retry-After` 는 10분까지 따른다
SWEEP_SECONDS = 60.0
SETTLE_SECONDS = 1.5                             # 지금 초의 항목이 지난 초가 되기를 기다렸다 다시 쓴다
CHALLENGE_GAP = 10.0                             # 같은 목적지 호스트의 확인은 10초에 한 번
SHUTDOWN_GRACE = 3.0


def user_agent() -> str:
    from backend.version import app_version

    return f"Nabla/{app_version()} wake"


class _Lane:
    """연결 하나의 대기열과 상한 장부 — 목적지마다 순서 있는 항목들, 이미 줄에 선 것(같은 항목을 두 번 세우지 않는다), 목적지마다 줄에서 내린 마지막 자리,
    상한에 걸려 쥐고 있는가(`held` — 창이 열리면 그 사이 도착한 것까지 다시 묶는다)."""

    def __init__(self) -> None:
        self.queues: dict[str, deque[pa_wake.Item]] = {}
        self.dests: dict[str, pa_wake.Destination] = {}
        self.queued: set[tuple[str, str, str]] = set()
        self.floor: dict[str, tuple[str, int, str]] = {}
        self.window: deque[float] = deque()
        self.task: Optional[asyncio.Task] = None
        self.held = False

    def drop(self, dest_id: str) -> None:
        for item in self.queues.pop(dest_id, deque()):
            self.queued.discard((dest_id, item.key, item.at))
        self.dests.pop(dest_id, None)
        self.floor.pop(dest_id, None)

    def head(self) -> Optional[tuple[str, pa_wake.Item]]:
        """목적지들 가운데 피드 순서로 가장 앞의 항목 — 목적지끼리 공평하게 한 줄로 선다."""
        found = [(queue[0].order, dest_id) for dest_id, queue in self.queues.items() if queue]
        if not found:
            return None
        _, dest_id = min(found)
        return dest_id, self.queues[dest_id][0]

    def pop(self, dest_id: str) -> None:
        item = self.queues[dest_id].popleft()
        self.queued.discard((dest_id, item.key, item.at))
        self.floor[dest_id] = max(self.floor.get(dest_id, item.order), item.order)


class WakeService:
    """서버 하나의 깨우기 — `app.state.pa_wake` 로 산다. `view` 는 도는 Task 를 run 에 맞춰 다시 적는 서버의 run 읽기(`ServerRuns.view`)이고, `poster` · `clock` ·
    `sleep` · `jitter` · `now` 는 시험이 꽂는 자리다."""

    def __init__(self, *, view: Optional[Callable[[str], Any]] = None, poster: Optional[http.Poster] = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Optional[Callable[[float], Any]] = None,
                 jitter: Optional[Callable[[], float]] = None, now: Optional[Callable[[], datetime]] = None) -> None:
        self._view = view
        self._poster = poster or http.Poster()
        self._clock = clock
        self._sleep = sleep or asyncio.sleep
        self._jitter = jitter or (lambda: random.uniform(0.8, 1.2))
        self._now = now or pa_wake.utc_now
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._tasks: set[asyncio.Task] = set()
        self._lanes: dict[str, _Lane] = {}
        self._scanning: dict[str, bool] = {}               # 연결 → 쓰는 중에 신호가 또 왔는가
        self._challenges: dict[str, float] = {}
        self._challenge_locks: dict[str, asyncio.Lock] = {}
        self._unsubscribe: Optional[Callable[[], None]] = None
        self._sweeper: Optional[asyncio.Task] = None
        self._closing = False

    # ── 수명 ──
    async def start(self, *, sweep: bool = True) -> None:
        """루프를 기억하고 원장의 덧붙이기를 구독하며 1분 쓸기를 띄운다(첫 쓸기는 바로 — 재시작 뒤 위치 뒤의 항목을 메운다)."""
        self._loop = asyncio.get_running_loop()
        self._closing = False
        if self._unsubscribe is None:
            self._unsubscribe = audit.subscribe(self._on_audit)
        if sweep and self._sweeper is None:
            self._sweeper = self._loop.create_task(self._sweep_loop())

    async def close(self, grace: float = SHUTDOWN_GRACE) -> None:
        """새 신호를 받지 않고, 도는 일을 `grace` 초 기다린 뒤 끊는다."""
        self._closing = True
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._sweeper is not None:
            self._sweeper.cancel()
            await asyncio.gather(self._sweeper, return_exceptions=True)
            self._sweeper = None
        if not await self.idle(grace):
            pending = [t for t in self._tasks if not t.done()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def idle(self, timeout: Optional[float] = None) -> bool:
        """도는 쓸기 · 보내기가 다 끝날 때까지 기다린다(그 사이 생긴 것까지). 다 끝났으면 True."""
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        while True:
            pending = [t for t in self._tasks if not t.done()]
            if not pending:
                return True
            remaining = None if deadline is None else deadline - loop.time()
            if remaining is not None and remaining <= 0:
                return False
            await asyncio.wait(pending, timeout=remaining)

    def _track(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ── 신호 — 막지 않고 예외를 내지 않는다 ──
    def nudge(self, conn_id: Any) -> None:
        """그 연결의 피드가 바뀌었을 수 있다 — 쓸기를 하나 세운다(어느 스레드에서 불러도 된다)."""
        try:
            if self._closing or not tasks.valid_connection_id(conn_id) or self._loop is None or self._loop.is_closed():
                return
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is self._loop:
                self._spawn_scan(conn_id)
            else:
                self._loop.call_soon_threadsafe(self._spawn_scan, conn_id)
        except Exception as exc:  # noqa: BLE001 — 깨우기가 원장 · 요청을 깨지 않는다
            _log.warning("A wake signal could not be queued (%s)", type(exc).__name__)

    def note_answer(self, conn_id: Any) -> None:
        """그 연결이 자기 자격으로 nabla 를 불렀다(`Answered`, §9.9) — 기록은 스레드에서 한다."""
        try:
            if self._closing or not tasks.valid_connection_id(conn_id) or self._loop is None or self._loop.is_closed():
                return
            self._loop.call_soon_threadsafe(lambda: self._track(asyncio.to_thread(pa_wake.note_answer, conn_id)))
        except Exception as exc:  # noqa: BLE001
            _log.warning("A wake answer could not be recorded (%s)", type(exc).__name__)

    def _on_audit(self, target: Any, row: dict[str, Any]) -> None:      # noqa: ARG002 — 파일 경로는 쓰지 않는다
        """원장의 덧붙이기(구독 스레드) — Task 의 행이거나 채널에서 불린 줄(D911)이면 그 연결을 다시 쓴다. 연결이 행에 없으면 Task 를 읽어 찾는다."""
        kind = row.get("kind") if isinstance(row, dict) else None
        if not isinstance(kind, str) or not (kind.startswith(("task.", "task_")) or kind == channel_calls.CALLED):
            return
        conn_id = row.get("connection")
        if not isinstance(conn_id, str):
            task_id = row.get("task_id")
            task = tasks.read_task(task_id) if isinstance(task_id, str) else None
            conn_id = task.get("connection") if isinstance(task, dict) else None
        if isinstance(conn_id, str):
            self.nudge(conn_id)

    # ── 쓸기 ──
    async def sweep_once(self) -> None:
        """깨울 길이 있는 연결을 모두 한 번 쓴다(쓸기의 한 바퀴 — 첫 바퀴는 기동 때 바로 돈다)."""
        try:
            await asyncio.to_thread(pa_wake.cleanup_orphan_secrets)
            for conn_id in await asyncio.to_thread(pa_wake.wake_targets):
                self._spawn_scan(conn_id)
        except Exception as exc:  # noqa: BLE001 — 쓸기의 뜻밖의 실패가 다음 쓸기를 막지 않는다
            _log.warning("Wake sweep failed (%s)", type(exc).__name__)

    async def _sweep_loop(self) -> None:
        while not self._closing:
            await self.sweep_once()
            await self._sleep(SWEEP_SECONDS)

    def _spawn_scan(self, conn_id: str) -> None:
        if self._closing:
            return
        if conn_id in self._scanning:
            self._scanning[conn_id] = True                  # 쓰는 중 — 끝나면 한 번 더 쓴다
            return
        self._scanning[conn_id] = False
        self._track(self._scan(conn_id))

    async def _scan(self, conn_id: str) -> None:
        try:
            while True:
                plan = await asyncio.to_thread(pa_wake.plan, conn_id, self._view, now=self._now())
                self._enqueue(plan)
                again = self._scanning.get(conn_id)
                if not again:
                    break
                self._scanning[conn_id] = False
            if plan.fresh and not self._closing:
                self._track(self._settle_then_scan(conn_id))
        except Exception as exc:  # noqa: BLE001
            _log.warning("A wake scan failed (%s)", type(exc).__name__)
        finally:
            self._scanning.pop(conn_id, None)

    async def _settle_then_scan(self, conn_id: str) -> None:
        await self._sleep(SETTLE_SECONDS)
        self._spawn_scan(conn_id)

    def _enqueue(self, plan: pa_wake.Plan) -> None:
        lane = self._lanes.setdefault(plan.connection, _Lane())
        live = {dest.id for dest, _ in plan.work}
        for dest_id in list(lane.queues):
            if dest_id not in live:
                lane.drop(dest_id)                          # 길이 바뀌었다(쉬는 쪽의 위치는 `plan` 이 머리로 옮겼다)
        for dest, items in plan.work:
            prev = lane.dests.get(dest.id)
            if prev is not None and (prev.generation != dest.generation or prev.auth_kind != dest.auth_kind
                                     or prev.oauth_family_id != dest.oauth_family_id
                                     or prev.oauth_subject != dest.oauth_subject
                                     or prev.oauth_issuer != dest.oauth_issuer):
                lane.drop(dest.id)
            lane.dests[dest.id] = dest
            queue = lane.queues.setdefault(dest.id, deque())
            floor = lane.floor.get(dest.id)
            for item in items:
                mark = (dest.id, item.key, item.at)
                if mark in lane.queued or (floor is not None and item.order <= floor):
                    continue
                lane.queued.add(mark)
                queue.append(item)
        if any(lane.queues.values()) and (lane.task is None or lane.task.done()) and not self._closing:
            lane.task = self._track(self._drain(plan.connection, lane))

    # ── 보내기 ──
    def _room(self, lane: _Lane) -> float:
        """창에 자리가 있으면 0, 없으면 자리가 날 때까지의 초."""
        now = self._clock()
        window = pa_wake.WINDOW.total_seconds()
        while lane.window and now - lane.window[0] >= window:
            lane.window.popleft()
        if len(lane.window) < pa_wake.WAKES_PER_WINDOW:
            return 0.0
        return max(0.001, lane.window[0] + window - now)

    async def _coalesce(self, lane: _Lane) -> None:
        """상한에 걸렸다 — 목적지마다 가장 새 사건 하나만 남기고 그 앞의 항목(사건과 건너뛸 것)을 내린다. 위치는 남긴 사건이 나가며 그 앞을 함께 지난다.
        쥐기 시작할 때와 창이 열릴 때 부른다 — 기다리는 사이 쓸기가 세운 사건도 창이 열릴 때 함께 묶인다(D499 4항). 감사 줄을 쓰는 사이 쓸기(`_enqueue`)가
        목적지를 더하거나 내릴 수 있어 그 자리의 목록을 떠 두고 돌며, 그 사이 내려간 목적지는 건너뛴다."""
        for dest_id, queue in list(lane.queues.items()):
            if lane.queues.get(dest_id) is not queue:
                continue
            events = [i for i, item in enumerate(queue) if item.event is not None]
            if len(events) <= 1:
                continue
            keep = events[-1]
            for _ in range(keep):
                lane.pop(dest_id)
            await asyncio.to_thread(pa_wake.note_coalesced, lane.dests[dest_id], len(events) - 1)

    async def _drain(self, conn_id: str, lane: _Lane) -> None:
        while not self._closing:
            found = lane.head()
            if found is None:
                lane.held = False                           # 쥔 것이 다 빠졌다 - 뒤에 오는 것은 창이 열린 뒤의 새 사건이다
                return
            dest_id, item = found
            dest = lane.dests[dest_id]
            try:
                if item.event is None:
                    await asyncio.to_thread(pa_wake.advance, dest, item.key, item.at)
                    lane.pop(dest_id)
                    continue
                wait = self._room(lane)
                if wait > 0:
                    lane.held = True
                    await self._coalesce(lane)
                    await self._sleep(wait)
                    continue
                if lane.held:                               # 창이 열렸다 - 쥐고 있는 동안 도착한 사건도 목적지마다 가장 새 것 하나로 묶고 머리를 다시 고른다
                    lane.held = False
                    await self._coalesce(lane)
                    continue
                if not await asyncio.to_thread(pa_wake.destination_live, dest, now=self._now()):
                    lane.drop(dest_id)                      # 지웠거나 · 멈췄거나 · 만료됐거나 · 연결이 깨울 수 없다 - 다음 쓸기가 길을 다시 고른다
                    continue
                if not await asyncio.to_thread(pa_wake.still_visible, conn_id, item.key, item.at):
                    await asyncio.to_thread(pa_wake.record_outcome, dest, item, "dropped", "not_visible", attempts=0, now=self._now())
                    lane.pop(dest_id)
                    continue
                result, error, attempts = await self._deliver(dest, item, lane)
                if result == "inactive":
                    lane.drop(dest_id)
                    continue
                happened = await asyncio.to_thread(pa_wake.record_outcome, dest, item, result, error, attempts=attempts, now=self._now())
                if dest_id in lane.queues and lane.queues[dest_id] and lane.queues[dest_id][0] is item:
                    lane.pop(dest_id)
                if happened in ("suspended", "removed"):
                    lane.drop(dest_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — 한 항목의 뜻밖의 실패가 남은 줄을 버리지 않게(그 항목은 다음 쓸기가 다시 세운다)
                _log.warning("Wake delivery failed unexpectedly (%s)", type(exc).__name__)
                lane.drop(dest_id)

    async def _deliver(self, dest: pa_wake.Destination, item: pa_wake.Item, lane: _Lane) -> tuple[str, Optional[str], int]:
        """한 사건을 한 목적지로 — (결과, 분류, 시도 수). 결과는 `delivered` · `failed` · `dropped` · `gone`. 첫 시도 앞의 창은 `_drain` 이 쟀으므로 여기서
        상한을 기다리는 것은 늘 이미 실패한 재시도다. 그 사이 같은 목적지에 더 새 사건이 섰으면 재시도를 그만두고 그것이 그 사건의 끝이라 마지막 분류의 `failed` 다
        (§9.5 가 센다 — 세지 않으면 짧은 `Retry-After` 로 답하는 죽은 받는 쪽이 멈추지 않는다). 남은 것의 묶기(D499 4항)는 `_drain` 이 한다. 밀려나지 않았으면
        기다리는 사이 다른 목적지에 쥔 것을 묶고 쥐기를 푼 뒤 재시도를 보낸다 — 창이 열린 뒤에 온 사건은 묶지 않는다. 본문은 한 번 직렬화해 재시도마다 같은 바이트를
        보낸다."""
        event = item.event
        body = http.encode(http.event_payload(event.event_id, event.name, event.timestamp, event.data))
        try:
            target = dest.target
        except http.UrlProblem:
            return "failed", "blocked_address", 0
        attempt = 0
        error: Optional[str] = None
        while True:
            wait = self._room(lane)
            if wait > 0:                                    # 재시도도 시도다 - 창에 자리가 날 때까지 기다린다
                lane.held = True
                await self._sleep(wait)
                gone = await self._recheck(dest, item)
                if gone is not None:
                    return gone[0], gone[1], attempt
                if self._superseded(lane, dest.id, item):    # 창이 열렸다 - 같은 목적지에 더 새 사건이 섰다, 이 재시도는 그만두고 가장 새 것 하나가 나간다
                    return "failed", error, attempt
                await self._coalesce(lane)                  # 이 목적지의 줄에는 더 새 사건이 없다 - 기다리는 사이 쥔 것만 묶고, 창이 열린 뒤에 오는 것은 묶지 않는다
                lane.held = False
                continue
            attempt += 1
            keys = await asyncio.to_thread(pa_wake.signing_keys, dest, now=self._now())
            if not keys:
                if not await asyncio.to_thread(pa_wake.destination_live, dest, now=self._now()):
                    return "inactive", None, attempt - 1
                return "failed", "missing_secret", attempt - 1
            headers = http.headers_for(event.event_id, body, keys, subscription_id=dest.subscription_id, user_agent=user_agent())
            lane.window.append(self._clock())
            outcome = await self._poster.post(target, body, headers)
            if outcome.state == "ok":
                return "delivered", None, attempt
            if outcome.state == "gone":
                return "gone", outcome.error, attempt
            if outcome.state == "drop":
                return "dropped", outcome.error, attempt
            if outcome.state == "fail" or attempt >= ATTEMPTS:
                return "failed", outcome.error, attempt
            error = outcome.error
            delay = (min(outcome.retry_after, RETRY_AFTER_CAP) if outcome.retry_after is not None
                     else RETRY_DELAYS[min(attempt, len(RETRY_DELAYS)) - 1] * self._jitter())
            await self._sleep(delay)
            gone = await self._recheck(dest, item)
            if gone is not None:
                return gone[0], gone[1], attempt

    async def _recheck(self, dest: pa_wake.Destination, item: pa_wake.Item) -> Optional[tuple[str, Optional[str]]]:
        """기다린 뒤 다시 보내기 직전 — 첫 시도 앞(`_drain`)과 같은 둘을 캐시 없이 다시 잰다. 보내도 되면 None, 아니면 버릴 (결과, 분류)."""
        if not await asyncio.to_thread(pa_wake.destination_live, dest, now=self._now()):
            return "dropped", None                          # 기다리는 사이 사람이 지우거나 끄거나 멈췄다
        if not await asyncio.to_thread(pa_wake.still_visible, dest.connection, item.key, item.at):
            return "dropped", "not_visible"                 # 기다리는 사이 그 항목이 다시 바뀌었거나 범위에서 빠졌다 - 낡은 사건을 보내지 않는다
        return None

    @staticmethod
    def _superseded(lane: _Lane, dest_id: str, item: pa_wake.Item) -> bool:
        """그 항목이 아직 그 목적지 줄의 머리이고 그 뒤에 사건이 하나라도 섰는가 — 그러면 그 재시도는 그만두고(`_drain` 이 실패로 적고 줄에서 내린다) 남은 것은
        `_coalesce` 가 가장 새 사건 하나로 묶는다."""
        queue = lane.queues.get(dest_id)
        if not queue or queue[0] is not item:
            return False
        return any(other.event is not None for other in list(queue)[1:])

    # ── 사람의 시험 · 구독의 확인 ──
    async def send_test(self, conn_id: str) -> dict[str, Any]:
        """사람이 누르는 `Send test` — 서명된 `nabla.test` 사건 하나를 한 번만(재시도 없음) 보낸다. 대기열 · 상한을 지나지 않고 꺼진 · 멈춘 webhook 에도 보낸다.
        받는 쪽이 에이전트를 한 번 돌릴 수 있다(화면이 말한다)."""
        dest = await asyncio.to_thread(pa_wake.webhook_destination, conn_id)
        keys = await asyncio.to_thread(pa_wake.signing_keys, dest, now=self._now(), require_live=False)
        if not keys:
            return {"status": "failed", "error": "missing_secret"}
        event_id = "evt_" + secrets.token_hex(16)
        body = http.encode(http.event_payload(event_id, protocol.TEST_EVENT, pa_wake.stamp(self._now()), {}))
        outcome = await self._poster.post(dest.target, body, http.headers_for(event_id, body, keys, user_agent=user_agent()))
        status = "sent" if outcome.state == "ok" else "failed"
        await asyncio.to_thread(pa_wake.note_test, dest, status, outcome.error)
        return {"status": status, "error": outcome.error}

    async def subscribe(self, conn: dict[str, Any], body: Any, *, auth: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """`events/subscribe`(§7) — 판정(`prepare_subscription`) → 새 구독이면 확인(서명된 challenge, 10초) → 저장(`commit_subscription`). 확인이 틀리면
        `CallbackEndpointError`(424 · `callback_endpoint_error`)이고 아무것도 저장하지 않는다."""
        now = self._now()
        draft = await asyncio.to_thread(pa_wake.prepare_subscription, conn, body, now=now, auth=auth)
        checked = False
        if draft.needs_check:
            ok, reason = await self._challenge(draft)
            if not ok:
                raise pa_wake.Refused(424, "callback_endpoint_error", "The callback endpoint did not confirm the subscription",
                                      reason=reason)
            checked = True
        return await asyncio.to_thread(pa_wake.commit_subscription, draft, now=self._now(), checked=checked)

    async def _challenge(self, draft: pa_wake.SubscriptionDraft) -> tuple[bool, Optional[str]]:
        """서명된 `{"type": "verification", "challenge": …}` 를 보내고 10초 안에 2xx 와 같은 challenge 의 JSON 을 받아야 한다(상수 시간 비교). 같은 목적지 호스트의
        확인은 10초에 한 번이다 — 앞의 확인이 끝나기를 기다린다."""
        host = draft.target.host_label
        lock = self._challenge_locks.setdefault(host, asyncio.Lock())
        async with lock:
            gap = self._challenges.get(host)
            if gap is not None:
                wait = gap + CHALLENGE_GAP - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            self._challenges[host] = self._clock()
            challenge = secrets.token_urlsafe(32)
            body = http.encode(http.verification_payload(challenge))
            message_id = "msg_verification_" + secrets.token_hex(16)
            headers = http.headers_for(message_id, body, [http.secret_key(draft.secret)], subscription_id=draft.id, user_agent=user_agent())
            outcome = await self._poster.post(draft.target, body, headers, read_head=True)
        if outcome.state != "ok":
            return False, outcome.error or "challenge_failed"
        if not http.challenge_matches(outcome.head, challenge):
            return False, "challenge_failed"
        return True, None
