"""블록 하나의 파일 일을 이벤트 루프 밖에서 한 걸음에 한다(D851).

폴더를 만들고 프롬프트와 답을 적고 산출물을 거두는 일은 블록마다 시스템 호출 수십 번이다. 블록이 몇 개면 보이지 않지만, 일꾼 1,000 이 도는 run 에서는 그것이 이벤트 루프를 붙잡아 화면의 요청과
다른 호출이 함께 멈췄다. 호출 하나마다 파이썬의 자물쇠를 놓았다가 다시 기다리므로 다른 스레드가 바쁘면 더 길어진다.

전용 스레드 넷이 한다. 더 두면 자물쇠를 다투는 쪽만 늘고, 기본 실행기(`asyncio.to_thread`)에 맡기면 git 이나 벤더 조회처럼 오래 걸리는 일 뒤에 줄을 선다.
"""
from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

THREADS = 4
AT_ONCE = 8                         # 한 번에 끝낼 파일 여럿(`together`)을 여는 스레드

_lock = threading.Lock()
_pool: Optional[ThreadPoolExecutor] = None


def write(path: Path, text: str) -> None:
    """글을 곧바로 적는다(LF 그대로). `atomic_io` 의 임시 파일과 이름 바꾸기가 없어 작은 파일이 수천이면 몇 배 싸다 — 쓰다 끊겨도 아무도 그 파일을 믿지 않는 자리에서만 쓴다."""
    data = text.encode("utf-8")
    try:
        path.write_bytes(data)
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def only(folder: Path, names: Iterable[str] = ()) -> bool:
    """폴더에 이 이름들 말고는 아무것도 없는가. 없는 폴더도 그렇다 — `rglob` 과 `copytree` 를 부르기 전에 한 번 훑어 빈 폴더 수천을 거른다."""
    try:
        with os.scandir(folder) as rows:
            return all(row.name in names for row in rows)
    except (FileNotFoundError, NotADirectoryError):
        return True


def together(work: Callable[[Any], Any], rows: Iterable[Any]) -> list[Any]:
    """줄마다 같은 일을 스레드 여럿으로 하고 결과를 차례대로 낸다. 작은 파일을 여는 값은 거의 기다림이라(Windows 는 갓 쓴 파일을 백신이 먼저 본다) 함께 열면 그만큼 짧다.
    이벤트 루프 밖에서 부른다. 일의 오류는 그대로 올라온다."""
    rows = list(rows)
    if len(rows) <= AT_ONCE:
        return [work(row) for row in rows]
    with ThreadPoolExecutor(AT_ONCE, thread_name_prefix="nabla-run-files") as pool:
        return list(pool.map(work, rows))


def _workers() -> ThreadPoolExecutor:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(THREADS, thread_name_prefix="nabla-run-files")
        return _pool


async def away(work: Callable[..., Any], *args: Any) -> Any:
    return await asyncio.get_running_loop().run_in_executor(_workers(), work, *args)


def aside(work: Callable[..., Any], *args: Any) -> None:
    """맡기고 기다리지 않는다. 일의 오류는 버린다."""
    _workers().submit(work, *args)


async def through(work: Callable[..., Any], *args: Any) -> tuple[Any, Optional[asyncio.CancelledError]]:
    """`away` 와 같지만 기다리는 사이 취소가 와도 일을 끝낸다. 취소는 돌려준다 — 부른 쪽이 할 일을 마친 뒤 다시 올린다."""
    job = asyncio.get_running_loop().run_in_executor(_workers(), work, *args)
    cancelled: Optional[asyncio.CancelledError] = None
    while not job.done():
        try:
            await asyncio.shield(job)
        except asyncio.CancelledError as exc:
            if job.cancelled():
                raise
            cancelled = cancelled or exc
        except Exception:  # noqa: BLE001 — 일의 오류는 아래에서 한 번만 올린다
            break
    return job.result(), cancelled
