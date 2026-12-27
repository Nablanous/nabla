"""Windows 에서 접속 하나 때문에 서버가 귀를 닫지 않게 한다(D791).

asyncio 의 Windows 루프(Proactor)는 접속을 하나 받을 때마다 다음 받기를 건다. 그 받기가 실패하면 **듣는 소켓을 닫고 끝낸다** - 줄에서 기다리던 상대가 먼저
끊은 것(`WinError 64`) 하나로도 그렇다(CPython #93821, 3.14 에서 고쳐졌다). 받은 접속을 넘기다 난 예외(메모리 부족 등)는 더 조용하다: 소켓은 열려 있는데 아무도
받지 않는다. 어느 쪽이든 프로세스는 살아 있어서 예약 작업의 keep-alive 도 데스크톱 셸도 다시 띄우지 않는다. PC 가 바빠 루프가 밀리는 사이 물러난 접속이면
일어난다 - 2026-12-22 밤 :8000 이 그렇게 멎어 다음 날까지 답하지 않았다.

그래서 받는 고리만 바꾼다. 접속 하나의 실패는 그 접속만 버리고 계속 받고, 자원이 모자라면 잠깐 쉬었다 다시 받는다. 듣는 소켓이 정말 닫혔을 때만 끝난다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import struct
import time
from types import CodeType
from typing import Any, Callable

_log = logging.getLogger("nabla.accept")

#: 받기 전에 상대가 끊었다 - 소켓은 멀쩡하니 곧바로 다음 접속을 받는다
#: (ERROR_NETNAME_DELETED · ERROR_CONNECTION_ABORTED · WSAECONNABORTED · WSAECONNRESET · WSAENOTCONN)
_PEER_GONE = frozenset({64, 1236, 10053, 10054, 10057})
#: 듣는 소켓이 망가졌다 - 다시 걸어도 같은 답이다 (ERROR_INVALID_HANDLE · WSAEINVAL · WSAENOTSOCK · WSAEOPNOTSUPP)
_LISTENER_BROKEN = frozenset({6, 10022, 10038, 10045})
#: 그 밖의 실패(메모리 · 소켓이 모자람)는 이만큼 쉬고 다시 받는다 - asyncio 의 다른 루프가 쓰는 `ACCEPT_RETRY_DELAY` 와 같다
RETRY_SECONDS = 1.0
#: 되풀이되는 실패를 로그에 적는 간격(초)
_WARN_EVERY = 60.0


async def _accept(proactor: Any, listener: socket.socket) -> tuple[socket.socket, Any]:
    """접속 하나를 받는다 - 못 받으면 받으려던 소켓을 닫고 그 오류를 그대로 올린다."""
    import _overlapped

    proactor._register_with_iocp(listener)
    conn = proactor._get_accept_socket(listener.family)
    try:
        ov = _overlapped.Overlapped(0)
        ov.AcceptEx(listener.fileno(), conn.fileno())
        await proactor._register(ov, listener, lambda _sent, _key, done: done.getresult())
        conn.setsockopt(socket.SOL_SOCKET, _overlapped.SO_UPDATE_ACCEPT_CONTEXT, struct.pack("@P", listener.fileno()))
        conn.settimeout(listener.gettimeout())
        return conn, conn.getpeername()
    except BaseException:
        conn.close()
        raise


async def _keep_accepting(loop: Any, listener: socket.socket, hand_over: Callable[[socket.socket, Any], None]) -> None:
    """듣는 소켓이 닫히거나 이 과제가 취소될 때(서버가 멈출 때)까지 받는다."""
    warned = -_WARN_EVERY
    while True:
        try:
            conn, peer = await _accept(loop._proactor, listener)
        except (OSError, MemoryError) as exc:
            code = getattr(exc, "winerror", None)
            if listener.fileno() == -1:
                return
            if code in _LISTENER_BROKEN:
                loop.call_exception_handler({"message": "Accept failed on a socket", "exception": exc})
                listener.close()
                return
            if code in _PEER_GONE:
                await asyncio.sleep(0)
                continue
            if time.monotonic() - warned >= _WARN_EVERY:
                warned = time.monotonic()
                _log.warning("could not accept a connection, trying again: %r", exc)
            await asyncio.sleep(RETRY_SECONDS)
            continue
        try:
            hand_over(conn, peer)
        except Exception as exc:  # noqa: BLE001 - 이 접속만 버린다. 여기서 새면 아무도 다음 접속을 받지 않는다
            conn.close()
            loop.call_exception_handler({"message": "Error on transport creation for incoming connection", "exception": exc})
        await asyncio.sleep(0)                                 # 접속이 몰려도 한 바퀴에 하나씩 - 다른 일이 굶지 않는다


def _start_serving(self: Any, protocol_factory: Callable[[], Any], sock: socket.socket, sslcontext: Any = None, server: Any = None,
                   backlog: int = 100, ssl_handshake_timeout: Any = None, ssl_shutdown_timeout: Any = None) -> None:
    """`BaseProactorEventLoop._start_serving` 자리 - 서버가 멈출 때 루프가 `_accept_futures` 의 것을 취소하고 소켓을 닫는 약속은 그대로다."""
    def hand_over(conn: socket.socket, peer: Any) -> None:
        protocol, extra = protocol_factory(), {"peername": peer}
        if sslcontext is None:
            self._make_socket_transport(conn, protocol, extra=extra, server=server)
        else:
            self._make_ssl_transport(conn, protocol, sslcontext, server_side=True, extra=extra, server=server,
                                     ssl_handshake_timeout=ssl_handshake_timeout, ssl_shutdown_timeout=ssl_shutdown_timeout)

    self._accept_futures[sock.fileno()] = self.create_task(_keep_accepting(self, sock, hand_over))


def _python_keeps_accepting(plain: Any) -> bool:
    """이 Python 의 받는 고리가 끊긴 접속을 스스로 넘기는가 - 고친 판의 고리는 `ConnectionResetError` 를 따로 잡는다."""
    return any(isinstance(inner, CodeType) and "ConnectionResetError" in inner.co_names for inner in plain.__code__.co_consts)


def install() -> bool:
    """이 프로세스가 앞으로 여는 asyncio 서버 모두에 건다 - 걸었으면(이미 걸려 있어도) True. Windows 가 아니거나 Python 이 고쳐진 판이면 그대로 둔다."""
    if os.name != "nt":
        return False
    from asyncio.proactor_events import BaseProactorEventLoop

    if BaseProactorEventLoop._start_serving is _start_serving:
        return True
    if _python_keeps_accepting(BaseProactorEventLoop._start_serving):
        return False
    BaseProactorEventLoop._start_serving = _start_serving
    return True
