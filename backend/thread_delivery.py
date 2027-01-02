"""코딩 스레드가 받은 메일을 그 스레드의 차례로 배달한다(D759) — 메일함(`network_mail`)에서 집어 채팅 엔진에 넣고 끝을 메일함에 적는다. 보낸 이는 다른 코딩
스레드이거나, 그 스레드가 물은 것에 답하는 주인의 비서(D761)다.

- **보내는 때.** `engine_send` 가 메일을 저장한 뒤 `deliver` 를 부르고 잠깐 기다린다 - 보낸 에이전트가 같은 답에서 받는 쪽이 일을 시작했는지 안다. 받는 스레드마다 일꾼
  스레드 하나가 먼저 온 메일부터 하나씩 넣으므로 순서가 바뀌지 않는다.
- **한 번만.** 저장이 먼저이고, 엔진의 명령 · 메시지 id 는 메일 id 에서 정해진다(`engine_threads.agent_message`). 답을 잃었거나 앱이 도중에 끝나도 다시 보내면 엔진이
  되풀이로 답한다.
- **판정은 엔진이 한다.** 엔진은 `engine_thread_send` 와 같은 규칙으로 받는다: 쉬는 스레드는 차례를 시작하고, 도는 스레드는 지금 차례에서 읽거나 다음 차례로 기다린다. 받는
  스레드의 권한이 보낸 쪽보다 넓으면 거절한다. 거절(4xx)된 메일은 까닭과 함께 메일함에 남고, 닿지 않음 · 시간 초과 · 엔진의 실패 · 받는 에이전트가 지금 꺼져 있음(`LATER`)은
  간격을 늘리며 다시 보낸다.
- **메일함을 기다리던 스레드**(`nabla_network_inbox` 의 `waitSecs`)는 메일을 도구의 답으로 받는다 - 같은 말이 차례로 한 번 더 들어가지 않게 가져갈 틈을 먼저 준다.
- **비용.** 여기서 모델을 부르지 않는다. 차례마다 엔진이 비용 문(D649)을 지나고, 다른 에이전트의 말이라는 도장(`agent` · `mcp`)이 그 판정에 실린다. 주인의 신뢰
  정책 "Message each other"(D741)를 끄면 배달하지 않는다.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from typing import Any, Optional

from backend import agent_trust, audit, engine_threads, network_mail, storage
from backend.chat_engine import RUNTIME_MODES, EngineError

_log = logging.getLogger("nabla.thread_delivery")

WORKER = "nabla-thread-mail"          # 일꾼 스레드의 이름 앞 - 시험은 이 이름으로 끝을 기다린다(`tests/conftest.py`)
READER_GRACE = 1.5                    # 초 - 메일함을 기다리던 스레드가 스스로 가져갈 틈
RETRY_FIRST, RETRY_MAX = 2.0, 60.0    # 초 - 엔진이 받지 못한 메일을 다시 보내기까지(두 배씩)
TICK = 2.0                            # 초 - 다시 보낼 때가 된 스레드를 보는 주기(메모리만 본다)
#: 그 메일 탓이 아니라 시간이 지나면 풀리는 거절(4xx) - 받는 스레드의 에이전트가 지금 꺼져 있거나(로그아웃 · Use in Chat 끔 · 앱이 막 떠 로그인을 확인하는 몇 초),
#: 엔진이 든 비밀이 아직 이 앱의 것이 아니다
LATER = frozenset({"instance_disabled", "embed_secret_invalid"})


class _Job:
    """받는 스레드 하나의 배달 - 도는 동안 온 메일은 한 바퀴 더 돌아 넣는다."""

    __slots__ = ("again", "done")

    def __init__(self) -> None:
        self.again = False
        self.done = threading.Event()


_LOCK = threading.Lock()
_JOBS: dict[str, _Job] = {}
#: 받는 스레드 → (이어서 실패한 수, 다시 보낼 `time.monotonic` 시각, 까닭의 낱말)
_RETRY: dict[str, tuple[int, float, str]] = {}
_WAKES: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()


def _notify_retry() -> None:
    with _LOCK:
        targets = list(_WAKES)
    for loop, event in targets:
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(event.set)


def deliver(thread_ids: list[str], *, until: float) -> None:
    """이 스레드들의 메일을 배달하고 끝나기를 `until`(`time.monotonic`)까지 기다린다. 결과는 메일함이 말한다 - 늦으면 배달은 뒤에서 이어진다."""
    for job in [_wake(thread_id) for thread_id in dict.fromkeys(thread_ids)]:
        job.done.wait(max(0.0, until - time.monotonic()))


def waits_for(thread_id: str) -> Optional[str]:
    """그 스레드의 메일을 왜 다시 보내는 중인가 - 엔진이 마지막에 답한 낱말이다. 이 앱이 아직 보내 보지 않았으면 None."""
    with _LOCK:
        return _RETRY[thread_id][2] if thread_id in _RETRY else None


def delivering(thread_id: str) -> bool:
    """지금 그 스레드에 메일을 넣고 있는가 - 집힌 메일은 엔진의 답을 기다리는 중이다. 다시 보낼 때를 기다리는 동안은 아니다."""
    with _LOCK:
        return thread_id in _JOBS


def _wake(thread_id: str) -> _Job:
    with _LOCK:
        job = _JOBS.get(thread_id)
        if job is not None:
            job.again = True
            return job
        job = _JOBS[thread_id] = _Job()
    threading.Thread(target=_work, args=(thread_id, job), name=f"{WORKER}:{thread_id[:60]}", daemon=True).start()
    return job


def _work(thread_id: str, job: _Job) -> None:
    try:
        while True:
            try:
                why = _drain(thread_id)
            except Exception as exc:  # noqa: BLE001 - 메일은 메일함에 있다. 다음 때에 다시 집는다
                _log.warning("Nabla network: could not deliver to a coding thread (%s: %s)", type(exc).__name__, exc)
                why = "failed"
            with _LOCK:
                if why is None:
                    _RETRY.pop(thread_id, None)
                    if job.again:
                        job.again = False
                        continue
                else:
                    fails = _RETRY.get(thread_id, (0, 0.0, ""))[0] + 1
                    _RETRY[thread_id] = (fails, time.monotonic() + min(RETRY_FIRST * 2 ** (fails - 1), RETRY_MAX), why)
                del _JOBS[thread_id]
            if why is not None:
                _notify_retry()
            return
    finally:
        job.done.set()


def _drain(thread_id: str) -> Optional[str]:
    """그 스레드의 메일을 먼저 온 것부터 넣는다. 다시 보내야 할 것이 남았으면 그 까닭의 낱말이고, 다 끝냈으면 None 이다."""
    until = time.monotonic() + READER_GRACE
    while network_mail.awaited(thread_id) and time.monotonic() < until:
        time.sleep(0.05)
    while (mail := network_mail.claim_push(thread_id)) is not None:
        why = _hand_over(thread_id, mail)
        if why is not None:
            return why
    return None


def _hand_over(thread_id: str, mail: dict[str, Any]) -> Optional[str]:
    """집은 메일 하나를 엔진에 넣고 끝(받음 · 거절)을 적는다. 다시 보내야 하면 그 까닭의 낱말을 돌려주고 메일은 집힌 채로 남는다."""
    if not agent_trust.policy().get("open_messages"):
        network_mail.hold_push(thread_id, mail, "policy_off")
        return None
    kind, sender = network_mail.parse_address(mail["from"])
    answers = mail.get("answers")
    try:
        done = engine_threads.agent_message(thread_id, text=mail["body"], source=_source(mail, kind, sender), mail_id=mail["id"],
                                            reply_to=mail.get("reply_to") if answers else None, answer=answers == "first")
    except EngineError as exc:
        if exc.status >= 500 or exc.code in LATER:
            return exc.code
        network_mail.hold_push(thread_id, mail, "engine_off" if exc.code == "engine_not_configured" else exc.code)
        return None
    landed = done["delivery"] or "started"
    network_mail.land_push(thread_id, mail, run_id=done["runId"] or done["messageId"], landed=landed)
    audit.record("network_message_delivered", "A message from another agent reached a coding thread", data_root=storage.root(),
                 actor={"type": "thread" if kind == "thread" else "connection", "id": sender},
                 detail={"id": mail["id"], "to": mail["to"], "delivery": landed, "run": done["runId"]})
    return None


def _source(mail: dict[str, Any], kind: str, sender: str) -> dict[str, Any]:
    """엔진에 말하는 보낸 이 - 코딩 스레드이거나, 그 스레드의 물음에 답하는 비서(D761)다. 비서는 엔진에 스레드가 없으므로 이름과 가장 좁은 상한을 준다. 이 길로는
    받는 스레드가 청한 첫 답만 오고 엔진은 그 답에 상한을 견주지 않는다 - 다른 말이 잘못 들어오면 이 상한에서 거절된다."""
    if kind == "thread":
        return {"threadId": sender}
    return {"address": mail["from"], "name": mail.get("from_name") or sender, "runtimeMode": RUNTIME_MODES[0], "interactionMode": "plan"}


def retry_due() -> list[str]:
    """다시 보낼 때가 된 스레드들을 깨운다."""
    now = time.monotonic()
    with _LOCK:
        due = [thread_id for thread_id, (_, at, _) in _RETRY.items() if at <= now and thread_id not in _JOBS]
    for thread_id in due:
        _wake(thread_id)
    return due


def resume() -> list[str]:
    """앱이 끝나며 남긴 메일이 있는 스레드들을 깨운다."""
    waiting = network_mail.push_pending()
    for thread_id in waiting:
        _wake(thread_id)
    return waiting


class DeliveryService:
    """앱의 수명 동안 남은 메일을 다시 보낸다 - 뜰 때 메일함을 한 번 훑고, 그 뒤로는 실패한 스레드만 본다."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        """주기를 멈춘다. 도는 배달은 기다리지 않는다 - 다음 기동이 메일함에서 다시 잇는다."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _loop(self) -> None:
        event = asyncio.Event()
        key = (asyncio.get_running_loop(), event)
        with _LOCK:
            _WAKES.add(key)
        try:
            try:
                await asyncio.to_thread(resume)
            except Exception as exc:  # noqa: BLE001 - 훑기 실패가 다시 보내기를 멈추지 않는다
                _log.warning("Nabla network: could not look for undelivered messages (%s)", type(exc).__name__)
            while True:
                event.clear()
                with _LOCK:
                    due = [at for tid, (_, at, _) in _RETRY.items() if tid not in _JOBS]
                delay = None if not due else max(0.0, min(due) - time.monotonic())
                if delay is None:
                    await event.wait()
                elif delay > 0:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(event.wait(), timeout=delay)
                else:
                    await asyncio.sleep(0)
                if not retry_due() and delay == 0.0:
                    await asyncio.sleep(TICK)
        finally:
            with _LOCK:
                _WAKES.discard(key)
