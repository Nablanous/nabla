"""Windows 임시 포트 할당기의 "한 바퀴에 한 번" 실패(WinError 10055)를 시험 프로세스 안에서 한 번 다시 불러 흡수한다 (진단 PR #167 의 R1).

**완화이지 수리가 아니다.** 원인은 이 레포 밖에 있다. Windows 는 임시 포트를 49152 부터 차례로 내주는데, 범위의 마지막 배정 가능 포트(65534)를 오래 사는 연결이
쥐고 있으면(이 PC 에서는 tailscaled) 한 바퀴를 돌 때마다 **호출 하나가** WSAENOBUFS(winerror 10055)로 실패하고, 바로 다음 호출은 49152 부터 다시 받는다.
Windows 에는 AF_UNIX `socketpair` 가 없어서 asyncio 이벤트 루프마다 loopback TCP 쌍(`bind(0)` + `connect`)으로 자기 파이프를 만든다 - 전체 스위트 한 번이 그 바퀴를
대략 한 번 돌리고, 걸린 시험은 무작위로 빨개진다(혼자 돌리면 통과한다). 풀이 찬 것도 시험이 새는 것도 아니다. 진단 때 CI 기록에서 본 실패는 전부 `bind(0)` 이나 `connect`
(암묵 bind)에서 났다 - 자기 파이프(`socketpair` 안)와 `socket.create_connection` 안.

그래서 Windows 에서만 `socket.socketpair` · `socket.socket.bind` · `socket.socket.connect` 를 감싸, `winerror == 10055` 인 OSError 는 **같은 인자로 정확히 한 번**
다시 부른다. 그 밖의 오류와 두 번째 10055 는 바뀌지 않고 그대로 올라간다 - 반복하지 않으니 정말로 고갈된 풀은 가려지지 않는다. 감싼 호출은 겹칠 수 있다:
`socketpair` 안의 `bind` · `connect` 가 먼저 자기 호출을 한 번 다시 부르고, 그래도 안 되면 `socketpair` 가 처음부터 한 번 더 한다(각자 한 번이다).

흡수한 횟수는 `STATS` 가 세고 `tests/conftest.py` 가 pytest 요약에 "WinError 10055 retries absorbed: N" 으로 찍는다. 덮이지 않는 길(관찰된 실패에는 없었다): 시험이 띄우는
자식 프로세스의 소켓, asyncio proactor 가 `_overlapped` 로 직접 하는 비동기 connect, `connect_ex`. xdist(`-n`)에서는 시험이 워커 프로세스 안에서 돌아 워커마다 따로 세므로,
워커가 끝날 때 자기 횟수를 `config.workeroutput` 로 보내고(`snapshot`) 컨트롤러가 받는 대로 자기 `STATS` 에 더한다(`merge`) - 요약 줄은 컨트롤러와 워커 전부의 합이다.

기계 쪽이 고쳐지면(Tailscale 이 65534 를 놓거나 Windows 가 고치면) 이 층은 지워도 된다 - 요약 줄이 계속 0 이면 이 층이 할 일이 없다는 뜻이다.

**오지 않는 연결.** 같은 배정기에 실패가 하나 더 있고, 이것은 오류가 아니라 **멈춤**이다. 까닭과 고침은 제품의 `backend/_winpair.py` 에 있고, 여기서는 그 고침에
이 층의 횟수를 붙여 다시 만든 횟수를 요약 줄에 찍는다.
"""
from __future__ import annotations

import functools
import socket
import sys
import threading

from backend import _winpair

WSAENOBUFS = 10055                    # winerror - "lacked sufficient buffer space or because a queue was full"
_MARK = "_win10055_retry"             # 감싼 함수에 달아 두 번 감싸지 않는다


class Stats:
    """흡수 횟수. 감싼 호출은 서버 스레드 · 이벤트 루프 스레드에서도 불리므로 올리는 일은 잠금 아래에서 한다(드문 길이라 비용은 없다)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.installed = False
        self.absorbed = 0             # 첫 호출이 10055 로 실패하고, 다시 부른 것은 10055 를 다시 내지 않은 횟수(호출자는 10055 를 못 봤다)
        self.repeated = 0             # 다시 부른 것도 10055 로 실패해 그대로 올라간 횟수
        self.lost = 0                 # `socketpair` 의 연결이 오지 않은 횟수(그때마다 새 포트로 다시 만든다)

    def count(self, absorbed: bool) -> None:
        with self._lock:
            if absorbed:
                self.absorbed += 1
            else:
                self.repeated += 1

    def count_lost(self, _exc: OSError | None = None) -> None:
        with self._lock:
            self.lost += 1

    def snapshot(self) -> dict:
        """xdist 워커가 컨트롤러로 보낼 값(`config.workeroutput` 에 실리므로 JSON 으로 직렬화되는 것만)."""
        with self._lock:
            return {"installed": self.installed, "absorbed": self.absorbed, "repeated": self.repeated, "lost": self.lost}

    def merge(self, snapshot: dict) -> None:
        """워커의 `snapshot` 을 더한다 - 컨트롤러가 워커가 끝날 때마다 부른다. 모양이 틀린 값은 세지 않고 지나간다(요약 줄 하나 때문에 실행이 죽으면 안 된다)."""
        if not isinstance(snapshot, dict):
            return
        try:
            absorbed, repeated, lost = (int(snapshot.get(name, 0)) for name in ("absorbed", "repeated", "lost"))
        except (TypeError, ValueError):
            return
        with self._lock:
            self.installed = self.installed or bool(snapshot.get("installed"))
            self.absorbed += absorbed
            self.repeated += repeated
            self.lost += lost

    def line(self) -> str | None:
        """pytest 요약에 찍을 한 줄 - 아무것도 감싸지 않은 프로세스(Windows 가 아닌 곳)에서는 None."""
        if not self.installed:
            return None
        text = f"WinError 10055 retries absorbed: {self.absorbed}"
        if self.repeated:
            text += f" (failed again after the retry: {self.repeated})"
        if self.lost:
            text += f"; loopback connections that never arrived: {self.lost}"
        return text


STATS = Stats()


def _windows() -> bool:
    return sys.platform == "win32"    # 시험이 이 이음매를 바꿔 끼운다 - `sys.platform` 자체를 바꾸면 pytest 가 흔들린다


def _is_10055(exc: BaseException) -> bool:
    return getattr(exc, "winerror", None) == WSAENOBUFS       # 윈도가 아닌 곳의 OSError 에는 `winerror` 가 없다


def retry_once(call, stats: Stats | None = None):
    """`call` 이 winerror 10055 의 OSError 를 내면 같은 인자로 **정확히 한 번** 다시 부르는 함수를 돌려준다.

    다시 부른 것이 10055 를 다시 내지 않으면 흡수로 센다. 성공하면 그 값을 돌려주고, 다른 이유로 실패하면 그 오류가 바뀌지 않고 올라간다 - 논블로킹 connect 는 정상일 때도
    `BlockingIOError` 를 내므로 asyncio 자기 파이프의 흡수는 바로 이 길이다(호출자가 그 오류를 삼킨다). 10055 가 다시 나면 그 오류가 바뀌지 않고 올라가고
    `repeated` 로 센다 - 세 번째는 없다. 10055 가 아닌 OSError 와 OSError 가 아닌 예외는 다시 부르지 않고 바로 올라간다.
    """
    counter = STATS if stats is None else stats

    @functools.wraps(call)
    def wrapper(*args, **kwargs):
        try:
            return call(*args, **kwargs)
        except OSError as first:
            if not _is_10055(first):
                raise
        # except 밖에서 다시 부른다 - 두 번째 오류에 첫 오류가 context 로 엮이지 않고 그 객체 그대로 올라간다.
        try:
            result = call(*args, **kwargs)
        except OSError as second:
            counter.count(absorbed=not _is_10055(second))
            raise
        counter.count(absorbed=True)
        return result

    setattr(wrapper, _MARK, True)
    return wrapper


def install(module=socket, stats: Stats | None = None) -> bool:
    """Windows 에서만 `module.socketpair` · `module.socket.bind` · `module.socket.connect` 를 `retry_once` 로 감싼다. 감쌌으면 True.
    `socketpair` 가 stdlib 의 loopback 판(`_fallback_socketpair`)이거나 제품이 그것을 감싼 것이면 그 자리에 횟수를 세는 `_winpair.arriving_pair` 를 끼운다.

    Windows 가 아니면 아무것도 건드리지 않는다. 이미 감싼 자리는 다시 감싸지 않으므로 conftest 가 두 번 읽혀도 한 겹이다.
    `module` 과 `stats` 는 시험이 대역을 끼우는 자리다 - 기본은 진짜 `socket` 모듈과 세션 전체의 `STATS`.
    """
    if not _windows():
        return False
    counter = STATS if stats is None else stats
    plain = getattr(module, "_fallback_socketpair", None)
    if plain is not None and plain in (module.socketpair, getattr(module.socketpair, "__wrapped__", None)):
        module.socketpair = _winpair.arriving_pair(plain, lost=counter.count_lost)
    for owner, name in ((module, "socketpair"), (module.socket, "bind"), (module.socket, "connect")):
        current = getattr(owner, name)
        if not getattr(current, _MARK, False):
            setattr(owner, name, retry_once(current, counter))
    counter.installed = True
    return True
