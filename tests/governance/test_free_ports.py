"""`tests/_free_ports.py` - 시험이 운영체제에서 받는 빈 포트는 봉인이 막는 상주 서비스 포트가 아니고, 서버가 들을 때까지 다른 시험이 쓰지 못한다."""
from __future__ import annotations

import errno
import socket
import struct
import sys

import pytest

import _free_ports as free_ports


@pytest.mark.parametrize("low, high, blocked, gap", [
    (32768, 60999, {43733, 43773, 47217, 47221, 47600, 47601}, (47602, 60999)),
    (49152, 65535, {8000, 5173, 47217}, (49152, 65535)),          # 범위 밖의 포트는 구간을 줄이지 않는다
    (100, 200, {100, 200}, (101, 199)),
    (100, 200, set(), (100, 200)),
])
def test_the_widest_gap_leaves_every_blocked_port_out(low, high, blocked, gap):
    assert free_ports.widest_gap(low, high, blocked) == gap


class Recorder:
    """`setsockopt` 와 `bind` 의 차례를 적는 소켓 대역."""

    def __init__(self, family, *, old_kernel=False):
        self.family, self.old_kernel, self.calls = family, old_kernel, []

    def setsockopt(self, level, option, value):
        self.calls.append(("range", level, option, struct.unpack("=I", value)[0]))
        if self.old_kernel:
            raise OSError(errno.ENOPROTOOPT, "Protocol not available")

    def bind(self, address):
        self.calls.append(("bind", address))
        return "bound"


@pytest.mark.parametrize("family, address", [(socket.AF_INET, ("127.0.0.1", 0)), (socket.AF_INET6, ("::1", 0, 0, 0))])
@pytest.mark.parametrize("old_kernel", [False, True])
def test_a_socket_that_asks_for_a_free_port_gets_the_gap_first(family, address, old_kernel):
    sock = Recorder(family, old_kernel=old_kernel)
    assert free_ports.within(Recorder.bind, (47602, 60999))(sock, address) == "bound"
    assert sock.calls == [("range", socket.IPPROTO_IP, 51, 60999 << 16 | 47602), ("bind", address)]


@pytest.mark.parametrize("family, address", [(socket.AF_INET, ("127.0.0.1", 50123)), ("unix", "/run/nabla.sock"), (socket.AF_INET, None)])
def test_every_other_bind_goes_through_untouched(family, address):
    sock = Recorder(family)
    free_ports.within(Recorder.bind, (47602, 60999))(sock, address)
    assert sock.calls == [("bind", address)]


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux hands out ports from a range that holds Nabla's own")
def test_linux_hands_out_no_port_the_seal_blocks():
    """감싸지 않으면 200번 가운데 절반쯤이 구간 밖에서 나온다 - 막힌 포트를 우연히 맞기를 기다리지 않고 구간으로 잰다."""
    from conftest import _RESIDENT_PORTS

    low, high = free_ports.widest_gap(*map(int, free_ports.RANGE_FILE.read_text(encoding="ascii").split()), _RESIDENT_PORTS)
    given = set()
    for _ in range(200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.setsockopt(socket.IPPROTO_IP, free_ports.IP_LOCAL_PORT_RANGE, struct.pack("=I", 0))
            except OSError:
                pytest.skip("this kernel is older than 6.3")
            sock.bind(("127.0.0.1", 0))
            given.add(sock.getsockname()[1])
    assert given and all(low <= port <= high for port in given)


def test_a_kept_port_belongs_to_the_one_who_asked_until_a_server_takes_it():
    port = free_ports.keep()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other, pytest.raises(OSError) as taken:
        other.bind(("127.0.0.1", port))
    assert taken.value.errno == errno.EADDRINUSE
    [sock] = free_ports.kept(port)
    with sock:
        sock.listen()
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            pass
    assert free_ports.kept(port) is None


def test_a_refused_number_is_not_handed_out(monkeypatch):
    first = free_ports.keep()
    free_ports.kept(first)[0].close()
    monkeypatch.setattr(free_ports.socket, "socket", lambda *_: _Numbered(next(numbers)))
    numbers = iter([first, first + 1])
    assert free_ports.keep({first}) == first + 1
    assert free_ports.kept(first) is None and free_ports.kept(first + 1)


class _Numbered:
    def __init__(self, port):
        self.port = port

    def bind(self, address):
        pass

    def getsockname(self):
        return "127.0.0.1", self.port

    def close(self):
        pass
