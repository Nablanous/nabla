"""Linux 가 시험에 내주는 빈 포트(`bind(…, 0)`)에 Nabla 의 상주 서비스 포트가 섞이지 않게 한다.

Linux 의 임시 포트 범위(보통 32768 ~ 60999)에는 봉인(`_no_network`)이 막는 포트가 들어 있다(47217 · 47221 · 47601 …). 시험이 그 번호를 받으면 자기가 띄운 서버에도
물을 수 없어, 서버가 끝내 뜨지 않은 것처럼 보인다 - 엔진 감독을 4,800번 띄우니 세 번이 그랬다(CI 51354575123). 커널 6.3 부터는 소켓마다 받을 범위를 정할 수 있으므로
(`IP_LOCAL_PORT_RANGE`, ip(7)) 빈 포트를 묻는 소켓에 막힌 포트가 없는 가장 넓은 구간을 준다.

그보다 오래된 커널은 이 선택지를 모른다 - 그때는 전과 같다. Windows 와 macOS 의 범위(49152 ~ 65535)에는 막힌 포트가 없어 아무것도 감싸지 않는다. 시험이 띄우는
자식 프로세스가 스스로 고르는 포트에는 닿지 않는다.

`keep` 과 `kept` 는 번호를 먼저 알아야 하는 시험 서버를 위한 것이다. 받은 번호를 놓았다가 서버가 다시 묶으면, 그 사이에 같은 기계의 다른 시험이 나가는
연결에 그 번호를 쓸 수 있고 서버는 "address already in use" 로 뜨지 못한다(CI 52126139032).
"""
from __future__ import annotations

import contextlib
import functools
import socket
import struct
import sys
from collections.abc import Iterable
from pathlib import Path

IP_LOCAL_PORT_RANGE = 51              # linux/in.h - 윗 16비트가 끝, 아랫 16비트가 처음이다(양 끝 포함)
RANGE_FILE = Path("/proc/sys/net/ipv4/ip_local_port_range")
_KEPT: dict[int, socket.socket] = {}
_MARK = "_free_ports"                 # 감싼 함수에 달아 두 번 감싸지 않는다


def widest_gap(low: int, high: int, blocked: Iterable[int]) -> tuple[int, int]:
    """`low` ~ `high` 에서 `blocked` 가 하나도 들지 않는 가장 넓은 구간(양 끝 포함)."""
    edges = [low - 1, *sorted({port for port in blocked if low <= port <= high}), high + 1]
    return max(((below + 1, above - 1) for below, above in zip(edges, edges[1:])), key=lambda gap: gap[1] - gap[0])


def within(bind, gap: tuple[int, int]):
    """운영체제가 포트를 고르는 `bind` 만 그 전에 `gap` 을 소켓에 적는 함수 - 정한 포트를 묶는 호출은 그대로다."""
    option = struct.pack("=I", gap[1] << 16 | gap[0])

    @functools.wraps(bind)
    def wrapper(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and address[1:2] == (0,):
            with contextlib.suppress(OSError):        # 6.3 보다 오래된 커널
                self.setsockopt(socket.IPPROTO_IP, IP_LOCAL_PORT_RANGE, option)
        return bind(self, address)

    setattr(wrapper, _MARK, True)
    return wrapper


def install(blocked: Iterable[int]) -> bool:
    """Linux 에서만 `socket.socket.bind` 를 감싼다. 감쌌으면 True."""
    if sys.platform != "linux" or getattr(socket.socket.bind, _MARK, False):
        return False
    low, high = map(int, RANGE_FILE.read_text(encoding="ascii").split())
    socket.socket.bind = within(socket.socket.bind, widest_gap(low, high, blocked))
    return True


def keep(refused: Iterable[int] = ()) -> int:
    """127.0.0.1 의 빈 포트. 서버가 `kept` 로 가져갈 때까지 이 프로세스가 묶어 둔다."""
    refused = set(refused)
    for _ in range(64):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        if port not in refused:
            _KEPT[port] = sock
            return port
        sock.close()
    raise RuntimeError("no free port outside the refused ones")


def kept(port: int) -> list[socket.socket] | None:
    """`uvicorn.Server.run(sockets=…)` 에 넘길 것. `keep` 이 준 번호가 아니거나 이미 가져갔으면 None 이고, 서버가 번호를 스스로 묶는다."""
    sock = _KEPT.pop(port, None)
    return [sock] if sock else None
