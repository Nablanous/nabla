"""교차 플랫폼 인터럽트 훅 — POSIX 는 loop.add_signal_handler, Windows 는 signal.signal.

Windows(ProactorEventLoop)의 `add_signal_handler` 는 NotImplementedError 다. 대신
`signal.signal` 로 잡아 `loop.call_soon_threadsafe` 로 루프에 넘긴다 — 프로액터 루프는
생성 시 `signal.set_wakeup_fd` 로 자기 소켓을 걸어두므로 IOCP 대기 중에도 즉시 깨어난다.

Windows 에서는 SIGBREAK(Ctrl-Break)도 같이 잡는다. 다른 프로세스가 nabla 를 끊는 유일한
길이 `GenerateConsoleCtrlEvent` 인데, CTRL_C_EVENT 는 프로세스 그룹을 지정할 수 없어서
(지정하면 전달 자체가 안 된다) 실제로 쓰이는 건 CTRL_BREAK_EVENT → SIGBREAK 뿐이다.

⚠️ `signal.signal` 핸들러는 루프가 닫혀도 **프로세스에 남는다**. add_signal_handler 처럼
자동 해제되지 않으므로 반환된 uninstall 을 반드시 부른다 — 안 그러면 다음 턴의 REPL 에서
Ctrl-C 가 이미 죽은 루프에 call_soon_threadsafe 를 걸어 RuntimeError 를 낸다.
POSIX 쪽 uninstall 은 no-op 이다(기존 동작을 한 글자도 안 바꾸기 위해).
"""
from __future__ import annotations

import asyncio
import os
import signal
from typing import Callable


def _noop() -> None:
    return None


def install(callback: Callable[[], None]) -> Callable[[], None]:
    """실행 중인 루프에 인터럽트 콜백을 걸고, 해제 함수를 돌려준다.

    콜백은 항상 이벤트 루프 스레드에서 불린다(POSIX·Windows 동일).
    """
    if os.name != "nt":
        try:
            asyncio.get_running_loop().add_signal_handler(signal.SIGINT, callback)
        except (NotImplementedError, ValueError):  # 비-유닉스·비-메인스레드 폴백
            pass
        return _noop

    loop = asyncio.get_running_loop()

    def _on_signal(_signum, _frame) -> None:
        loop.call_soon_threadsafe(callback)

    prev: list[tuple] = []
    for sig in (signal.SIGINT, getattr(signal, "SIGBREAK", None)):
        if sig is None:
            continue
        try:
            prev.append((sig, signal.signal(sig, _on_signal)))
        except (ValueError, OSError):  # 메인 스레드가 아니면 등록 불가
            pass

    def _uninstall() -> None:
        for sig, old in prev:
            try:
                signal.signal(sig, old)
            except (ValueError, OSError):
                pass
        prev.clear()

    return _uninstall
