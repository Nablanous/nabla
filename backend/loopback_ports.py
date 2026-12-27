"""닫힌 루프백 포트의 빠른 답 - 아무도 듣지 않는 자기 PC 의 포트를 기다리지 않고 안다.

Windows 는 거절(RST)을 받아도 SYN 을 0.5초 간격으로 다시 보내, 아무도 듣지 않는 루프백 포트에 잇는 데 2초쯤 쓴다(2026-12-22 에 이 저장소의 개발
PC 에서 2,057ms). 로컬 서버 다섯을 차례로 찔러 보는 화면 · 아직 뜨는 엔진의 상태를 묻는 화면은 그 동안 멎는다. 소켓 하나의 다시 보내기를 끄면
첫 거절이 곧 답이다(같은 PC 에서 0.1ms). 값은 mstcpip.h 의 `SIO_TCP_INITIAL_RTO` 와 `TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS` 다.

연결표(`serve.loopback_listener`)만으로 거르지 않는다 - 표는 이 Windows 의 소켓만 대어, WSL 의 미러 네트워크처럼 호스트에 듣는 줄이 없는 서버를 놓친다.
비밀을 싣는 연결의 상대 확인은 여기가 아니라 `backend/loopback_peer.py` 다 - 이 모듈은 아무 바이트도 보내지 않고, 열렸는지만 안다.
"""
from __future__ import annotations

import functools
import ipaddress
import socket
import struct
import sys
from typing import Optional

from backend import loopback_peer

PLATFORM = sys.platform                   # 시험이 다른 OS 를 꾸밀 때 바꾼다
_SIO_TCP_INITIAL_RTO = 0x98000011
_NO_SYN_RETRANSMISSIONS = 0xFE
_LISTEN = 2                               # MIB_TCP_STATE_LISTEN


@functools.lru_cache(maxsize=1)
def _win_ioctl():
    import ctypes
    from ctypes import wintypes

    ws2 = ctypes.WinDLL("ws2_32")
    ws2.WSAIoctl.argtypes = [ctypes.c_size_t, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
    ws2.WSAIoctl.restype = ctypes.c_int
    return ws2.WSAIoctl


def _one_syn(sock: socket.socket, timeout: float) -> bool:
    """아직 잇지 않은 이 소켓이 SYN 을 한 번만 보내고 `timeout` 초까지만 답을 기다리게 한다(Windows, 커널의 바닥은 0.3초). 되지 않으면 False 이고
    소켓은 그대로다 - 늦게 답할 뿐 답은 같다."""
    if PLATFORM != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        raw = struct.pack("<HBx", min(max(int(timeout * 1000), 1), 60_000), _NO_SYN_RETRANSMISSIONS)
        returned = wintypes.DWORD()
        return _win_ioctl()(sock.fileno(), _SIO_TCP_INITIAL_RTO, ctypes.create_string_buffer(raw, len(raw)), len(raw), None, 0,
                            ctypes.byref(returned), None, None) == 0
    except (AttributeError, ImportError, OSError, ValueError):
        return False


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def quick_connect(host: str, port: int, timeout: float) -> socket.socket:
    """`socket.create_connection` 과 같다 - 다만 닫힌 **루프백** 포트는 기다리지 않고 바로 거절된다. 다른 주소는 그 함수가 하던 그대로다."""
    error: Optional[OSError] = None                             # 주소가 여럿이면 마지막 것 - 다만 거절은 모든 주소가 거절했을 때만 낸다
    for family, kind, proto, _name, address in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        sock = None
        try:
            sock = socket.socket(family, kind, proto)
            # 상한은 커널이 지킨다(`_one_syn`). 파이썬의 상한을 걸면 소켓이 논블로킹이 되어, 이미 난 답을 `select` 가 시계 한 눈금(15ms) 뒤에야 알린다
            sock.settimeout(None if _is_loopback(str(address[0])) and _one_syn(sock, timeout) else timeout)
            sock.connect(address)
            sock.settimeout(timeout)
            return sock
        except OSError as exc:
            if error is None or not isinstance(exc, ConnectionRefusedError):
                error = exc
            if sock is not None:
                sock.close()
    raise error if error is not None else OSError("getaddrinfo returned no address")


def port_of(port: Optional[int], scheme: str) -> int:
    """주소에 적힌 포트, 없으면 그 방식의 기본 포트. 적힌 0 은 0 이다(어디에도 닿지 않는다)."""
    return port if port is not None else (443 if scheme == "https" else 80)


def port_open(host: str, port: int, timeout: float = 0.2) -> bool:
    """그 포트가 TCP 연결을 받는가 - 아무 바이트도 보내지 않는다. 답을 얻지 못한 모든 경우는 False 다."""
    try:
        with quick_connect(host, port, timeout):
            return True
    except (OSError, OverflowError, UnicodeError, ValueError):
        return False


def _in_the_table(host: str, port: int) -> bool:
    """이 Windows 의 연결표에 그 주소로 온 연결을 받을 듣는 줄이 있는가 - 그 주소나 모든 주소에 선 줄만 센다(`::` 는 IPv4 도 받을 수 있다). IPv6 를
    끈 Windows 에는 IPv6 표가 없다. IPv4 표를 읽지 못하면 `OSError` 다."""
    asked = {"127.0.0.1", "::1"} if host.lower() == "localhost" else {str(ipaddress.ip_address(host.split("%", 1)[0]))}
    asked |= {"::"} if asked == {"::1"} else {"::", "0.0.0.0"}
    rows = loopback_peer._win_rows(socket.AF_INET)
    try:
        rows = [*rows, *loopback_peer._win_rows(socket.AF_INET6)]
    except (OSError, struct.error):
        pass
    return any(state == _LISTEN and lport == port and laddr in asked for laddr, lport, _r, _rport, state, _pid in rows)


def nobody_listens(host: str, port: int) -> bool:
    """그 루프백 포트에 지금 듣는 이가 없다고 **확인됐는가**. 거절당했을 때만 참이고, 답이 없거나 루프백이 아니면 모르는 것이라 False 다(부른 쪽이 하던
    대로 잇는다). Windows 만 잰다 - 다른 OS 는 닫힌 포트가 곧 거절하므로 미리 재면 산 서버에 빈 연결 하나를 더할 뿐이다. Windows 는 받을 줄이 찬 리스너도
    거절로 답하므로 연결표에도 듣는 줄이 없을 때만 참이다 - 바쁜 서버는 다시 보내면 곧 이어진다."""
    if PLATFORM != "win32" or not (host.lower() == "localhost" or _is_loopback(host)) or not 0 < port <= 65535:
        return False
    try:
        with quick_connect(host, port, 0.3):
            return False
    except ConnectionRefusedError:
        pass
    except (OSError, OverflowError, UnicodeError, ValueError):
        return False
    try:
        return not _in_the_table(host, port)
    except (OSError, struct.error):
        return False


def refuse_at_once(client):
    """이 httpx 클라이언트가 닫힌 루프백 포트를 기다리지 않게 한다 - 처음 보내기 전에 재어 듣는 이가 없으면 `httpx.ConnectError` 다. 한 번 듣는 이를
    본 자리는 다시 재지 않는다(다음 요청은 이은 연결을 다시 쓴다). 클라이언트의 전송로(상대의 주인 확인을 포함해)는 건드리지 않는다: 먼저 거절할 뿐,
    무엇도 더 들이지 않는다."""
    if PLATFORM != "win32":
        return client
    import httpx

    reached: set[tuple[str, int]] = set()

    def refuse(request) -> None:
        url = request.url
        where = (url.host, port_of(url.port, url.scheme))
        if where in reached:
            return
        if nobody_listens(*where):
            raise httpx.ConnectError("Nothing is listening on that loopback port", request=request)
        reached.add(where)

    client.event_hooks = {"request": [refuse, *client.event_hooks["request"]], "response": client.event_hooks["response"]}
    return client
