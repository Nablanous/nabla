"""기억 저장소 예열과 제한된 데몬 작업자."""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import weakref
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

_memory_log = logging.getLogger("nabla.memory")
MEMORY_OPEN_TIMEOUT = 60.0
MEMORY_MAX_WORKERS = 4
_MEMORY_SLOTS = threading.BoundedSemaphore(MEMORY_MAX_WORKERS)


class MemoryBusy(RuntimeError):
    """기억 스레드의 슬롯이 다 찼다 — 앞의 작업이 아직 멈춰 있다. 이번 호출은 기억 없이 간다."""


@dataclass
class _Line:
    """슬롯 하나의 묶음 앞에 선 줄(D851). `moving` 은 부른 쪽이 아직 기다리는 작업의 수다 — 시간을 넘겨 버려진 작업은 세지 않는다."""
    moving: int = 0
    waiting: deque[tuple[asyncio.AbstractEventLoop, asyncio.Future]] = field(default_factory=deque)


_LINES: "weakref.WeakKeyDictionary[Any, _Line]" = weakref.WeakKeyDictionary()
_LINES_LOCK = threading.Lock()


def _tell(waiter: tuple[asyncio.AbstractEventLoop, asyncio.Future], mine: bool, slots: Any) -> None:
    """줄에 선 하나를 깨운다 — `mine` 이면 슬롯을 그대로 넘겨받은 것이다. 그새 떠난 자리면(시간 초과 · 취소 · 닫힌 루프) 그 슬롯을 다음에게 넘긴다."""
    loop, fut = waiter

    def deliver() -> None:
        if not fut.done():
            fut.set_result(mine)
        elif mine:
            _pass_on(slots)

    try:
        loop.call_soon_threadsafe(deliver)
    except RuntimeError:                # 기다리던 루프가 닫혔다
        if mine:
            _pass_on(slots)


def _pass_on(slots: Any) -> None:
    """받은 슬롯을 쓰지 않고 떠난다."""
    _give_back(slots)
    _step_back(slots)


def _give_back(slots: Any) -> None:
    """슬롯 하나를 돌려준다 — 줄이 있으면 맨 앞에게 바로 넘긴다."""
    with _LINES_LOCK:
        line = _LINES.get(slots)
        heir = line.waiting.popleft() if line is not None and line.waiting else None
        if heir is None:
            slots.release()
        elif line is not None:
            line.moving += 1            # 넘겨받은 쪽이 곧 일을 시작한다
    if heir is not None:
        _tell(heir, True, slots)


def _step_back(slots: Any) -> None:
    """작업 하나가 끝났거나 부른 쪽이 더 기다리지 않는다. 움직이는 작업이 하나도 남지 않으면 줄 전체를 돌려보낸다 — 슬롯은 모두 멈춘 스레드의 것이다."""
    with _LINES_LOCK:
        line = _LINES.get(slots)
        if line is None:
            return
        line.moving -= 1
        stranded = list(line.waiting) if line.moving <= 0 else []
        if stranded:
            line.waiting.clear()
    for waiter in stranded:
        _tell(waiter, False, slots)


async def _take_slot(slots: Any, timeout: float) -> bool:
    """슬롯 하나를 얻는다. 다 찼어도 앞의 작업이 움직이고 있으면 `timeout` 초까지 줄을 선다 - 일꾼 수백이 한꺼번에 시작하면 넷 말고는 모두 기억 없이 갔다(D851).
    앞의 작업이 모두 멈췄으면(버려진 스레드) 기다리지 않는다."""
    loop = asyncio.get_running_loop()
    with _LINES_LOCK:
        line = _LINES.setdefault(slots, _Line())
        if not line.waiting and slots.acquire(blocking=False):
            line.moving += 1
            return True
        if line.moving <= 0:
            return False
        fut: asyncio.Future = loop.create_future()
        line.waiting.append((loop, fut))
    mine = False
    try:
        mine = await asyncio.wait_for(fut, timeout)
        return mine
    except asyncio.TimeoutError:
        return False
    finally:
        if not mine:
            with _LINES_LOCK:
                if (loop, fut) in line.waiting:
                    line.waiting.remove((loop, fut))
            if fut.done() and not fut.cancelled() and fut.result():
                _pass_on(slots)         # 넘겨받은 바로 그 순간에 취소됐다


async def _memory_call_within(timeout: float, fn: Callable[..., Any], *args: Any, slots=_MEMORY_SLOTS, **kwargs: Any) -> Any:
    """기억 단계 하나를 데몬 스레드에서 돌리고 `timeout` 초까지만 기다린다.

    기본 executor(`asyncio.to_thread`)를 쓰지 않는다 — `wait_for` 는 기다리는 쪽만 끊고 스레드는 계속 돌며, `nabla run` 을 감싼
    `asyncio.run()` 이 끝날 때 그 스레드를 기다려 프로세스가 끝나지 않았다(교차 검토 3차 P1-1). 데몬 스레드는 종료를 막지 않고, DB 쪽의
    작업은 그 호출에 건 문장 · 잠금 시간 제한(`MemoryStore._deadline`)이 끊는다. 늦게 온 결과는 버린다(그래서 꾸러미는 고르기만 하고
    사용 표시는 실은 뒤에 한다). 스레드는 늘 슬롯의 수까지다 — 다 찼으면 줄을 서고(`_take_slot`), 앞의 작업들이 멈춰 있으면 `MemoryBusy` 다."""
    if not await _take_slot(slots, timeout):
        # 앞의 기억 작업들이 아직 멈춰 있다 — 스레드를 더 만들지 않는다(교차 검토 4차 P1-1)
        raise MemoryBusy("memory workers are busy")
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()

    def deliver(setter: Callable[[Any], None], value: Any) -> None:
        if not fut.done():
            setter(value)

    def work() -> None:
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 — 결과로 넘긴다
            outcome: tuple[Callable[[Any], None], Any] = (fut.set_exception, exc)
        else:
            outcome = (fut.set_result, result)
        finally:
            _give_back(slots)
        try:
            loop.call_soon_threadsafe(deliver, *outcome)
        except RuntimeError:            # 루프가 이미 닫혔다 — 기다리는 쪽이 없다
            pass

    try:
        try:
            threading.Thread(target=work, name="nabla-memory", daemon=True).start()
        except BaseException:
            _give_back(slots)
            raise
        return await asyncio.wait_for(fut, timeout)
    finally:
        _step_back(slots)


_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")
REASON_CAP = 300               # 경고 사유 한 줄의 상한(자) — 호스티드 DB 거절 문장(272자)이 잘리지 않게 그보다 넉넉하다


def _scrub(text: str) -> str:
    """경고 사유의 마지막 걸름(D470) — URL 모양(`postgresql://user:pw@host/db` 따위)은 통째로 가리고 길이를 자른다(잘리면 `...` 로 끝난다).
    사유를 만드는 쪽이 이미 조심하지만, 기록이 들어가는 자리(`_memory_skipped`)에서 한 번 더 건다 — 자격이 든 주소가 run.json 에 남는 일은
    한 번이면 되돌릴 수 없다."""
    text = _URL.sub("<url>", str(text))
    return text if len(text) <= REASON_CAP else text[:REASON_CAP - 3] + "..."


def _memory_reason(exc: BaseException, fallback: str = "the memory step failed") -> str:
    """run 의 경고(`warnings`)에 싣는 사유 한 문장(D470) — 사람에게 그대로 보여도 되는 것만이다. 시간 초과 · 슬롯 부족은 고정 문장이고, 기억
    저장소의 거절(`MemoryRequestError`)은 요청 값을 되비추지 않는 짧은 영어(그 클래스의 계약)라 그대로 싣는다. 그 밖의 예외는 클래스 이름만
    싣는다 — DB 오류 문장은 주소 · 경로 · SQL 을 담을 수 있다."""
    from backend.memory.models import MemoryRequestError

    if isinstance(exc, asyncio.TimeoutError):
        return "the memory store did not answer in time"
    if isinstance(exc, MemoryBusy):
        return "memory workers are busy"
    if isinstance(exc, MemoryRequestError):
        return _scrub(str(exc))
    return f"{fallback} ({type(exc).__name__})"


async def prewarm_memory(*, timeout: float = MEMORY_OPEN_TIMEOUT, slots=_MEMORY_SLOTS) -> bool:
    """로컬 기억 파일을 지금 만들고 마이그레이션한다(D470) — 서버는 기동 때(배경 작업), `nabla run` 은 첫 노드 전에 부른다. 첫 기억 호출이
    하던 일(`default_store().engine()` — 폴더 · 파일 · 같은 Alembic 마이그레이션 · 표 확인)을 앞당길 뿐 새 표 · 열은 없다. 첫 생성은 한 걸음
    상한(`MEMORY_STEP_TIMEOUT`)보다 오래 걸릴 수 있어 `MEMORY_OPEN_TIMEOUT` 까지 기다린다. Team 데이터베이스(PostgreSQL)는 `db.startup` 이
    이미 올리므로 할 일이 없다(False). 어떤 실패도 올리지 않는다 — 기억은 선택 기능이고, 열리지 않으면 첫 기억 단계가 같은 까닭을 run 의
    경고로 남긴다. 열렸으면 True."""
    def open_local() -> bool:
        from backend.memory import database as memory_database
        from backend.memory.store import default_store

        if memory_database.team_database():
            return False
        default_store().engine()
        return True

    try:
        return await _memory_call_within(timeout, open_local, slots=slots)
    except Exception as exc:  # noqa: BLE001 — 예열 실패는 기동 · run 을 막지 않는다
        _memory_log.warning("memory store warm-up skipped: %s", _memory_reason(exc, "the memory store could not be opened"))
        return False
