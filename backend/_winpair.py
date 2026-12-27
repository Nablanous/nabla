"""Windows 에서 이벤트 루프를 만들다 끝없이 멈추지 않게 한다.

Windows 에는 `socketpair` 가 없어서 파이썬은 자기에게 거는 TCP 연결로 대신하고(`socket._fallback_socketpair`), asyncio 의 루프는 저마다 이 쌍을 하나씩 만든다.
끝난 연결의 두 포트는 잠시(TIME_WAIT) 다시 이을 수 없는데, 그사이 임시 포트가 한 바퀴를 돌면 방금 쓴 두 포트가 똑같이 다시 나온다. 그 연결은 바로 실패하지만
논블로킹이라 오류는 소켓 안에만 남고, 파이썬은 그것을 보지 않은 채 `accept()` 에서 기다린다. 오류도 기록도 없이 그 스레드가 선다 - 기동이면 앱이 켜지지 않고,
`asyncio.run` 을 부른 스레드면 맡은 일이 끝나지 않는다. 2026-12-24 의 시험 실행이 이렇게 섰다(이벤트 로그 Tcpip 4227).

그래서 연결이 왔는지 실패했는지를 `select` 로 보고, 오지 않으면 새 포트로 다시 만든다. `backend/__init__.py` 가 부른다 - 루프를 만드는 자리는 스무 곳이 넘고
모두 그 뒤다. 켜는 길의 맨 앞이라 기록은 쓸 때 부른다.
"""
from __future__ import annotations

import functools
import os
import select
import socket
from typing import Any, Callable, Optional

#: 연결 하나를 기다리는 한도(초). 온 것도 실패한 것도 `select` 에 곧바로 보이므로 둘 다 보이지 않을 때만 다 쓴다
WAIT_S = 10.0
#: 새 포트로 다시 만드는 것까지 합친 횟수
TRIES = 5
#: 임시 포트 배정기가 한 바퀴에 한 번 내는 실패(WSAENOBUFS) - 바로 다음 배정은 된다
_NO_PORT = 10055


def _pair(make: Callable[..., socket.socket], wait: float) -> tuple[socket.socket, socket.socket]:
    """`_fallback_socketpair`(IPv4)와 같은 쌍을 만든다. 연결이 오지 않으면 `accept()` 에서 기다리는 대신 ConnectionError 를 낸다."""
    with make(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        client = make(socket.AF_INET, socket.SOCK_STREAM)
        try:
            client.setblocking(False)
            try:
                client.connect(listener.getsockname())
            except (BlockingIOError, InterruptedError):
                pass
            # Windows 는 실패한 논블로킹 connect 를 세 번째 목록에 준다
            arrived, _, _ = select.select([listener], [], [client], wait)
            if not arrived:
                raise ConnectionError(f"the loopback connection never arrived (error {client.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)})")
            client.setblocking(True)
            listener.settimeout(wait)
            server, _ = listener.accept()
        except BaseException:
            client.close()
            raise
    try:                                                       # 우리보다 먼저 건 다른 프로그램의 연결을 쓰지 않는다
        if server.getsockname() != client.getpeername() or client.getsockname() != server.getpeername():
            raise ConnectionError("Unexpected peer connection")
    except BaseException:
        server.close()
        client.close()
        raise
    return server, client


def _warn(exc: OSError) -> None:
    import logging

    logging.getLogger("nabla.socketpair").warning("could not connect a socket pair, trying new ports: %s", exc)


def arriving_pair(original: Callable[..., Any], *, lost: Callable[[OSError], None] = _warn, make: Optional[Callable[..., socket.socket]] = None,
                  wait: float = WAIT_S, tries: int = TRIES) -> Callable[..., Any]:
    """`original`(Windows 의 `socket.socketpair`)과 같은 쌍을 돌려주되, 연결이 오지 않으면 새 포트로 다시 만드는 함수. `tries` 번 모두 안 되면 마지막 오류가 올라간다.

    기본값(IPv4 · TCP)이 아닌 것은 `original` 에 그대로 넘긴다. `lost` 는 못 만든 때마다 불린다. `make` 는 시험이 소켓의 대역을 끼우는 자리다."""
    @functools.wraps(original)
    def pair(family: int = socket.AF_INET, type: int = socket.SOCK_STREAM, proto: int = 0) -> Any:
        if (family, type, proto) != (socket.AF_INET, socket.SOCK_STREAM, 0):
            return original(family, type, proto)
        for left in reversed(range(tries)):
            try:
                return _pair(make or socket.socket, wait)
            except OSError as exc:
                if not isinstance(exc, (ConnectionError, TimeoutError)) and getattr(exc, "winerror", None) != _NO_PORT:
                    raise
                lost(exc)
                if not left:
                    raise

    return pair


def install() -> bool:
    """이 프로세스가 앞으로 만드는 소켓 쌍 모두에 건다 - 걸었으면(이미 걸려 있어도) True. Windows 가 아니거나 파이썬이 진짜 `socketpair` 를 쓰는 판이면 그대로 둔다."""
    if os.name != "nt":
        return False
    plain = getattr(socket, "_fallback_socketpair", None)
    if plain is not None and socket.socketpair is plain:
        socket.socketpair = arriving_pair(plain)
    return getattr(socket.socketpair, "__wrapped__", None) is plain
