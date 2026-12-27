"""알림 전달(D182) — 훅이 넘긴 사건을 구독에 맞춰 채널마다 보낸다. 정의 · 비밀 · 글은 `notifications` 가 맡는다.

전달은 run 을 막지 않는다. 훅(`RunManager` 의 이벤트 콜백 · run 끝, Routine 스케줄러)은 `Notifier` 의 입구를 부르고 바로 돌아온다 — 입구는
예외를 내지 않는다. 정의 파일이 없으면 입구에서 끝난다(파일 하나의 stat). 구독 해석 · 이름 풀기는 스레드에서, 보내기는 채널마다 하나인 일꾼이
순서대로 한다 — 한 채널이 느리거나 죽어도 다른 채널은 기다리지 않는다. 대기열은 메모리다 — 서버가 끝날 때 남은 알림은 잠깐 기다린 뒤 버리고
다시 켜도 다시 보내지 않는다(글을 디스크에 남기지 않는다).

재시도는 닿지 않았거나 받는 쪽이 다시 하라고 한 것만이다(연결 실패 · 시간 초과 · 408 · 429 · 5xx). 그 밖의 4xx 와 리디렉트는 바로 실패다 —
리디렉트를 따라가면 Buzz 의 비밀 머리가 다른 호스트로 간다. 채널(켜짐 · 주소 · 비밀)은 시도마다 다시 읽는다 — 백오프 사이의 지우기 · 끄기 ·
주소 바꾸기가 다음 요청에 닿는다. 실패는 고정된 분류(`timeout` · `http_404` · `slack_no_service` …)로만 남는다 — httpx 의 예외 문장은
주소를 품는다.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import httpx

from backend import notifications, storage

_log = logging.getLogger("nabla.notifications")


class _HideWebhookRequests(logging.Filter):
    """httpx 는 응답마다 `HTTP Request: POST <주소> …` 를 INFO 로 남긴다 — 웹훅 주소는 비밀이라 그 줄만 버린다(다른 요청의 줄은 그대로).
    로거 `httpx` 에 직접 건다 — httpx 가 그 이름의 로거에 바로 쓰므로 어느 처리기가 붙든 먼저 걸러진다."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        return not any(isinstance(a, httpx.URL) and notifications.is_webhook_url(a) for a in args)


_WEBHOOK_LOG_FILTER = _HideWebhookRequests()
logging.getLogger("httpx").addFilter(_WEBHOOK_LOG_FILTER)

ATTEMPTS = 3
RETRY_DELAYS = (2.0, 8.0)        # 첫 시도 뒤 두 번 더 — 2초 · 8초(±20%)
RETRY_AFTER_CAP = 60.0           # 429 의 Retry-After 를 따르되 이보다 오래 기다리지 않는다
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MIN_INTERVAL = 1.0               # 채널마다 보내기 사이 — Slack 웹훅의 초당 1건
WINDOW_SECONDS = 600.0
WINDOW_MAX = 30                  # 채널마다 10분에 30건 — 넘으면 세기만 하고 다음 알림이 그 수를 말한다
QUEUE_MAX = 100
DEDUPE_KEEP = 1000
SHUTDOWN_GRACE = 3.0
LINEAGE_MAX = 32                 # 재개 사슬(`resumed_from`)을 거슬러 읽는 기록 수의 상한
_ERROR_HEAD = 256                # Slack 오류 문자열을 읽는 데까지(바이트) — 본문 전부를 읽지 않는다
APPROVAL_EVENTS = frozenset({"approval_required", "permission_required"})
# Slack 문서가 드는 웹훅 오류 문자열 — 이 목록 안의 것만 분류로 남긴다(본문을 그대로 남기지 않는다)
_SLACK_ERRORS = frozenset({
    "action_prohibited", "channel_is_archived", "channel_not_found", "invalid_payload", "invalid_token",
    "no_active_hooks", "no_service", "no_service_id", "no_team", "no_text", "posting_to_general_channel_denied",
    "team_disabled", "too_many_attachments", "user_not_found",
})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ── 훅이 넘기는 요약 — 큰 run 기록을 붙들지 않는다 ─────────────────────────

def run_context(structure: Any, *, run_id: str, source: Optional[str] = None, origin: Any = None,
                platform_agent: Optional[str] = None, resume_from: Any = None) -> dict[str, Any]:
    """run 이 시작할 때 한 번 — 이 run 에 맞는 에이전트(평탄화된 노드의 `agent_ref`, 없으면 모델 id — 감사 · 승인의 `agent` 와 같은
    규칙 — 와 풀(D138)의 id), 팀 이름, 출처. 에이전트는 자르지 않는다 — 구독 맞추기는 전부로 하고, 글이 이름 수를 줄인다
    (`notifications._names`). `resume_from` 은 재개가 넘긴 원본 run 기록이다(`RunManager.start`)."""
    structure = structure if isinstance(structure, dict) else {}
    meta = structure.get("meta") if isinstance(structure.get("meta"), dict) else {}
    graph = structure.get("graph") if isinstance(structure.get("graph"), dict) else {}
    agents: list[str] = []
    nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
    for node in nodes:
        if not isinstance(node, dict) or node.get("kind") not in (None, "agent"):
            continue
        model = node.get("model") if isinstance(node.get("model"), dict) else {}
        ident = node.get("agent_ref") or model.get("id")
        if isinstance(ident, str) and ident:
            agents.append(ident)
        pool = node.get("pool") if isinstance(node.get("pool"), list) else []
        agents += [m for m in pool if isinstance(m, str) and m]
    sid, name = meta.get("id"), meta.get("name")
    # 에이전트 하나와 하는 대화 구조(`runs_api._agent_solo_structure` 의 `agent_…`)의 이름은 에이전트 이름의 되풀이다 — 싣지 않는다
    team = None if isinstance(sid, str) and sid.startswith("agent_") else name
    origin = origin if isinstance(origin, dict) else {}
    # `task` — 위임 Task 가 시작한 run(D165). 에이전트에게 맡긴 Task 는 채팅 턴으로 돌아 `source` 가 chat 이지만 대화가 아니다.
    # 재개(`/runs/{id}/resume`)는 `source` 만 잇고 `origin` 은 잇지 않는다(재개한 것은 Task 가 아니라 사람이라 감사 · Inbox 의 Task 가
    # 아니다) — 그래도 맡긴 일의 이어짐이라 알림은 원본 기록의 Task 표지를 읽는다. 재개를 재개한 run 은 원본까지의 사슬을
    # 전달 스레드가 필요할 때만 따라간다(`_task_lineage`) — 여기는 루프라 파일을 읽지 않는다.
    task = bool(origin.get("task_id"))
    lineage = None
    if not task and isinstance(resume_from, dict):
        task = _has_task(resume_from)
        lineage = None if task else _run_ref(resume_from.get("resumed_from"))
    return {"run_id": run_id, "source": source, "platform_agent": platform_agent,
            "automation_id": origin.get("automation_id"), "task": task, "lineage": lineage,
            "team": team if isinstance(team, str) else None, "agents": list(dict.fromkeys(agents))}


def _has_task(record: dict[str, Any]) -> bool:
    origin = record.get("origin")
    return isinstance(origin, dict) and bool(origin.get("task_id"))


def _run_ref(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and storage.valid_run_id(value) else None


def _task_lineage(run_id: Optional[str]) -> bool:
    """재개 사슬(`resumed_from`)을 거슬러 원본이 위임 Task 의 run 인가 — 전달 스레드에서만 부른다(run.json 을 읽는다). 기록이 없거나
    사슬이 끊기면 아니다."""
    seen: set[str] = set()
    while run_id and run_id not in seen and len(seen) < LINEAGE_MAX:
        seen.add(run_id)
        try:
            record = storage.get_run(run_id)
        except (OSError, ValueError):
            return False
        if not isinstance(record, dict):
            return False
        if _has_task(record):
            return True
        run_id = _run_ref(record.get("resumed_from"))
    return False


def summarize_run(result: Any) -> dict[str, Any]:
    result = result if isinstance(result, dict) else {}
    totals = result.get("totals") if isinstance(result.get("totals"), dict) else {}
    workspace = result.get("workspace")
    if isinstance(workspace, dict):            # run 뒤 `_record` 가 작업 공간 정보(dict)로 바꿔 적는다
        workspace = workspace.get("path")
    output = result.get("final_output")
    return {"status": result.get("status"), "seconds": totals.get("seconds"),
            "output": output[:8000] if isinstance(output, str) else None,
            "workspace": workspace if isinstance(workspace, str) else None}


def summarize_approval(event_type: str, data: Any) -> Optional[dict[str, Any]]:
    """승인 사건의 요약 — 명령 · 경로 · 미리보기 · 사람 노드의 질문은 옮기지 않는다."""
    data = data if isinstance(data, dict) else {}
    if event_type == "permission_required":
        from backend.redact import audit_text

        approval = data.get("approval") if isinstance(data.get("approval"), dict) else {}
        action = approval.get("action") if isinstance(approval.get("action"), dict) else {}
        tool = action.get("tool")
        return {"kind": "action", "node": data.get("node"), "iteration": data.get("iteration"),
                "agent": approval.get("agent") if isinstance(approval.get("agent"), str) else None,
                # ACP 의 도구 이름은 명령을 통째로 담은 제목일 때가 있다. 카드의 글은 경로를 남기므로 밖으로 나가기 전에 지운다
                "tool": audit_text(tool, data_root=storage.root()) if isinstance(tool, str) else None,
                "categories": [c for c in approval.get("categories") or [] if isinstance(c, str)],
                "approval_id": approval.get("id") if isinstance(approval.get("id"), str) else None}
    if event_type == "approval_required":
        return {"kind": "input", "node": data.get("node"), "iteration": data.get("iteration")}
    return None


# ── 구독 해석(스레드) ────────────────────────────────────────────────────

def _agent_name(ident: str) -> Optional[str]:
    from backend import roster

    try:
        doc = roster.get_agent(ident) if isinstance(ident, str) else None
    except (OSError, ValueError):
        return None
    name = doc.get("name") if isinstance(doc, dict) else None
    return name if isinstance(name, str) and name.strip() else None


def _routine_name(ident: str) -> Optional[str]:
    from backend.automations import store

    try:
        row = store.definition(ident)
    except (OSError, ValueError):
        return None
    name = row.get("name") if isinstance(row, dict) else None
    return name if isinstance(name, str) and name.strip() else None


def _plan(kind: str, ctx: dict[str, Any], summary: dict[str, Any]) -> list[tuple[str, notifications.Alert]]:
    doc = notifications.load_quiet()
    if not any(doc["subscriptions"].values()):
        return []
    cache: dict[str, Optional[str]] = {}

    def name_of(ident: str) -> Optional[str]:
        if ident not in cache:
            cache[ident] = _agent_name(ident)
        return cache[ident]

    if kind == "run":
        lineage = ctx.get("lineage")
        return notifications.plan_run_end(doc, ctx, summary, name_of,
                                          (lambda: _task_lineage(lineage)) if lineage else None)
    if kind == "approval":
        return notifications.plan_approval(doc, ctx, summary, name_of, _routine_name)
    if kind == "routine":
        return notifications.plan_routine_end(doc, summary)
    return []


# ── 보내기 ──────────────────────────────────────────────────────────────

def _retry_after(value: Optional[str]) -> Optional[float]:
    """`Retry-After` 의 초. 날짜 꼴은 읽지 않는다(기본 백오프를 쓴다)."""
    try:
        seconds = float((value or "").strip())
    except ValueError:
        return None
    return max(0.0, seconds) if seconds == seconds else None


def _http_error(kind: str, code: int, head: bytes) -> str:
    if 300 <= code < 400:
        return "redirect"
    if kind == "slack" and head:
        text = head.decode("ascii", "ignore").strip()
        if text in _SLACK_ERRORS:
            return "slack_" + text
    return f"http_{code}"


async def _read_head(resp: httpx.Response) -> bytes:
    head = b""
    async for chunk in resp.aiter_bytes():
        head += chunk
        if len(head) >= _ERROR_HEAD:
            break
    return head[:_ERROR_HEAD]


class _Lane:
    """채널 하나의 대기열과 속도 장부. 일꾼은 대기열이 비면 끝나고 다음 알림이 다시 띄운다."""

    def __init__(self) -> None:
        self.queue: deque[notifications.Alert] = deque()
        self.task: Optional[asyncio.Task] = None
        self.window: deque[float] = deque()
        self.last = float("-inf")
        self.suppressed = 0


class Notifier:
    """서버 하나의 알림 전달. `app.state.notifier` 로 산다 — 기동이 `bind`, 종료가 `close` 를 부른다."""

    def __init__(self, *, transport: Optional[httpx.AsyncBaseTransport] = None,
                 sleep: Optional[Callable[[float], Any]] = None, clock: Callable[[], float] = time.monotonic,
                 jitter: Optional[Callable[[], float]] = None) -> None:
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._clock = clock
        self._jitter = jitter or (lambda: random.uniform(0.8, 1.2))
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None
        self._tasks: set[asyncio.Task] = set()
        self._lanes: dict[str, _Lane] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._closing = False

    def bind(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        """이 서버의 루프를 기억한다 — 스레드에서 들어온 사건을 그 루프로 넘긴다."""
        self._loop = loop or asyncio.get_running_loop()
        self._closing = False

    # ── 입구 — 막지 않고 예외를 내지 않는다 ──

    def run_ended(self, ctx: dict[str, Any], result: Any) -> None:
        self._submit("run", ctx, lambda: summarize_run(result))

    def approval(self, ctx: dict[str, Any], event_type: str, data: Any) -> None:
        if event_type in APPROVAL_EVENTS:
            self._submit("approval", ctx, lambda: summarize_approval(event_type, data))

    def routine_ended(self, summary: dict[str, Any]) -> None:
        self._submit("routine", {}, lambda: dict(summary))

    def _submit(self, kind: str, ctx: dict[str, Any], summarize: Callable[[], Optional[dict[str, Any]]]) -> None:
        try:
            if self._closing or not notifications.config_path().is_file():
                return
            summary = summarize()
            if summary is None:
                return
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                if self._loop is None:
                    self._loop = loop
                self._spawn(kind, ctx, summary)
            elif self._loop is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._spawn, kind, ctx, summary)
        except Exception as exc:  # noqa: BLE001 — 알림이 run · 스케줄러를 깨지 않는다
            _log.warning("Notification could not be queued (%s)", type(exc).__name__)

    def _track(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _spawn(self, kind: str, ctx: dict[str, Any], summary: dict[str, Any]) -> None:
        if not self._closing:
            self._track(self._plan_and_queue(kind, ctx, summary))

    async def _plan_and_queue(self, kind: str, ctx: dict[str, Any], summary: dict[str, Any]) -> None:
        try:
            plans = await asyncio.to_thread(_plan, kind, ctx, summary)
        except Exception as exc:  # noqa: BLE001
            _log.warning("Notification planning failed (%s)", type(exc).__name__)
            return
        for channel_id, alert in plans:
            self._enqueue(channel_id, alert)

    def _enqueue(self, channel_id: str, alert: notifications.Alert) -> None:
        key = channel_id + "|" + alert.key
        if key in self._seen:
            return
        self._seen[key] = None
        while len(self._seen) > DEDUPE_KEEP:
            self._seen.popitem(last=False)
        lane = self._lanes.setdefault(channel_id, _Lane())
        if len(lane.queue) >= QUEUE_MAX:
            lane.suppressed += 1
            self._track(self._record(channel_id, alert, {"status": "suppressed", "error": "queue_full", "attempts": 0}))
            return
        lane.queue.append(alert)
        if lane.task is None or lane.task.done():
            lane.task = self._track(self._drain(channel_id, lane))

    async def _drain(self, channel_id: str, lane: _Lane) -> None:
        while lane.queue:
            alert = lane.queue.popleft()
            try:
                now = self._clock()
                while lane.window and now - lane.window[0] >= WINDOW_SECONDS:
                    lane.window.popleft()
                if len(lane.window) >= WINDOW_MAX:
                    lane.suppressed += 1
                    await self._record(channel_id, alert, {"status": "suppressed", "error": "rate_limited", "attempts": 0})
                    continue
                wait = lane.last + MIN_INTERVAL - now
                if wait > 0:
                    await self._sleep(wait)
                told = lane.suppressed          # 이 알림이 말할 수 — 보내는 동안 넘친 몫은 다음 알림이 말한다
                outcome, kind = await self.deliver(channel_id, alert, suppressed=told)
                if outcome.get("attempts"):
                    lane.last = self._clock()
                    lane.window.append(lane.last)
                if outcome["status"] == "sent":
                    lane.suppressed = max(0, lane.suppressed - told)
                await self._record(channel_id, alert, outcome, kind=kind)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — 한 알림의 뜻밖의 실패가 남은 대기열을 버리지 않게
                _log.warning("Notification delivery failed unexpectedly (%s)", type(exc).__name__)

    def _http(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop or self._client.is_closed:
            from backend.version import app_version

            self._client = httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT, follow_redirects=False,
                                             headers={"User-Agent": f"Nabla/{app_version()} notifications"})
            self._client_loop = loop
        return self._client

    async def deliver(self, channel_id: str, alert: notifications.Alert, *, suppressed: int = 0,
                      attempts: int = ATTEMPTS, allow_disabled: bool = False) -> tuple[dict[str, Any], Optional[str]]:
        """한 알림을 한 채널로 — (결과, 채널 종류). 결과는 `{status, error, attempts}` 이고 `error` 는 고정된 분류다.

        채널은 시도마다 다시 읽는다 — 백오프(429 면 60초까지) 사이에 사람이 채널을 지우거나 끄면 다음 요청을 보내지 않고, 주소 · 비밀을
        바꾸면 다음 요청은 새 값으로 간다. 이미 나간 요청은 되돌릴 수 없다. 멈춘 결과의 `attempts` 는 실제로 보낸 수다."""
        kind: Optional[str] = None
        error = "network"
        for attempt in range(1, attempts + 1):
            ch = await asyncio.to_thread(notifications.channel_for_send, channel_id)
            if ch is None:
                return {"status": "failed", "error": "channel_missing", "attempts": attempt - 1}, kind
            kind = ch["kind"]
            if not ch["enabled"] and not allow_disabled:
                return {"status": "suppressed", "error": "disabled", "attempts": attempt - 1}, kind
            if ch["problem"]:
                return {"status": "failed", "error": ch["problem"], "attempts": attempt - 1}, kind
            body = notifications.render(kind, alert, suppressed)
            headers = {"Content-Type": "application/json"}
            if kind == "buzz":
                headers["X-Webhook-Secret"] = ch["secret"]
            retry_after = None
            try:
                async with self._http().stream("POST", ch["url"], json=body, headers=headers) as resp:
                    code = resp.status_code
                    if 200 <= code < 300:
                        return {"status": "sent", "error": None, "attempts": attempt}, kind
                    head = await _read_head(resp) if kind == "slack" and 400 <= code < 500 else b""
                    retry_after = _retry_after(resp.headers.get("retry-after")) if code == 429 else None
            except httpx.TimeoutException:
                error = "timeout"
            except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError, ValueError):
                error = "network"                 # 예외 문장은 주소를 품는다 — 분류만 남긴다
            else:
                error = _http_error(kind, code, head)
                if not (code in (408, 429) or code >= 500):
                    return {"status": "failed", "error": error, "attempts": attempt}, kind
            if attempt < attempts:
                delay = retry_after if retry_after is not None else \
                    RETRY_DELAYS[min(attempt, len(RETRY_DELAYS)) - 1] * self._jitter()
                await self._sleep(min(delay, RETRY_AFTER_CAP))
        return {"status": "failed", "error": error, "attempts": attempts}, kind

    async def _record(self, channel_id: str, alert: notifications.Alert, outcome: dict[str, Any], *,
                      kind: Optional[str] = None, test: bool = False) -> None:
        if outcome.get("status") == "failed":
            _log.warning("Notification to channel %s failed (%s)", channel_id, outcome.get("error"))
        try:
            await asyncio.to_thread(notifications.record_outcome, channel_id, kind, alert, outcome, _now(), test=test)
        except Exception as exc:  # noqa: BLE001
            _log.warning("Notification result could not be recorded (%s)", type(exc).__name__)

    async def test(self, channel_id: str) -> dict[str, Any]:
        """사람이 누르는 시험 전송 — 대기열 · 속도 장부를 지나지 않고 한 번만(재시도 없음) 보낸다. 꺼진 채널에도 보낸다."""
        name = await asyncio.to_thread(lambda: (notifications.load()["channels"].get(channel_id) or {}).get("name"))
        if name is None:
            raise LookupError("Notification channel not found")
        alert = notifications.check_alert(name)
        outcome, kind = await self.deliver(channel_id, alert, attempts=1, allow_disabled=True)
        await self._record(channel_id, alert, outcome, kind=kind, test=True)
        return {"status": outcome["status"], "error": outcome.get("error")}

    async def idle(self, timeout: Optional[float] = None) -> bool:
        """도는 해석 · 전달이 다 끝날 때까지 기다린다(그 사이 생긴 일꾼까지). 다 끝났으면 True."""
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

    async def close(self, grace: float = SHUTDOWN_GRACE) -> None:
        """새 사건을 받지 않고, 도는 전달을 `grace` 초 기다린 뒤 끊는다."""
        self._closing = True
        if not await self.idle(grace):
            pending = [t for t in self._tasks if not t.done()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        if self._client is not None:
            await self._client.aclose()
            self._client = None
