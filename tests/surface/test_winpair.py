"""`backend/_winpair.py` - Windows 에서 이벤트 루프의 소켓 쌍이 오지 않는 연결을 끝없이 기다리지 않는다.

못 닿는 연결은 소켓의 대역으로 만들어 어느 OS 에서든 재고, 진짜 실패(방금 쓴 두 포트가 다시 나온 것)는 Windows 에서만 만든다.
"""
from __future__ import annotations

import errno
import logging
import socket
import subprocess
import sys

import pytest

from _paths import REPO_ROOT
from backend import _winpair

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="only Windows builds the pair from a loopback connection")

#: 연결을 하나 맺고 connect 한 쪽을 먼저 닫아 그 두 포트를 TIME_WAIT 에 둔 뒤, 다음 쌍이 똑같은 두 포트를 받게 하는 소켓(`Reused`)
REUSED_PORTS = """
import socket
real = socket.socket
with real() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    client = socket.create_connection(listener.getsockname(), timeout=10)
    server, _ = listener.accept()
    used = [listener.getsockname(), client.getsockname()]
client.shutdown(socket.SHUT_WR)
assert server.recv(1) == b""
client.close()
server.close()

class Reused(real):
    def bind(self, address):
        super().bind(used.pop(0) if used else address)

    def connect(self, address):
        if used:
            self.bind(address)          # Windows 가 connect 에서 스스로 고르는 포트가 방금 쓴 그 포트인 셈이다
        super().connect(address)
"""


def never_called(*args):
    raise AssertionError(f"the original socketpair was called: {args}")


def lossy(times: int, error: OSError):
    """처음 `times` 번은 connect 가 아무 데도 닿지 않고 `error` 만 내는 소켓."""
    class Lossy(socket.socket):
        left = times

        def connect(self, address):
            if Lossy.left:
                Lossy.left -= 1
                raise error
            super().connect(address)

    return Lossy


def in_progress() -> OSError:
    return BlockingIOError(errno.EWOULDBLOCK, "in progress")


def winsock(code: int) -> OSError:
    exc = OSError(code, "fake winsock error")
    exc.winerror = code
    return exc


def speaks(pair) -> bool:
    ssock, csock = pair
    with ssock, csock:
        ssock.sendall(b"to the client")
        csock.sendall(b"to the server")
        assert ssock.getblocking() and csock.getblocking()
        return csock.recv(32) == b"to the client" and ssock.recv(32) == b"to the server"


def test_a_connection_that_never_arrives_is_made_again_on_new_ports(caplog):
    with caplog.at_level(logging.WARNING, logger="nabla.socketpair"):
        assert speaks(_winpair.arriving_pair(never_called, make=lossy(2, in_progress()), wait=0.05)())
    assert [r.getMessage().split(":")[0] for r in caplog.records] == ["could not connect a socket pair, trying new ports"] * 2


def test_connections_that_keep_getting_lost_end_in_an_error_instead_of_a_wait():
    lost, make = [], lossy(100, in_progress())
    with pytest.raises(ConnectionError, match="never arrived"):
        _winpair.arriving_pair(never_called, lost=lost.append, make=make, wait=0.05, tries=3)()
    assert len(lost) == 3 and make.left == 97


def test_a_failure_of_the_port_allocator_gets_new_ports_and_any_other_error_goes_up_at_once():
    lost = []
    assert speaks(_winpair.arriving_pair(never_called, lost=lost.append, make=lossy(1, winsock(10055)))())
    assert len(lost) == 1
    refused = winsock(10013)                                   # 막힌 것은 새 포트로도 막힌다
    with pytest.raises(OSError) as raised:
        _winpair.arriving_pair(never_called, lost=lost.append, make=lossy(1, refused))()
    assert raised.value is refused and len(lost) == 1


def test_a_pair_that_arrives_reports_nothing_and_other_families_go_to_the_original():
    asked, lost = [], []

    def original(*args):
        asked.append(args)
        return "theirs"

    pair = _winpair.arriving_pair(original, lost=lost.append)
    assert speaks(pair()) and speaks(pair(socket.AF_INET, socket.SOCK_STREAM, 0)) and asked == []
    assert pair(socket.AF_INET6) == pair(type=socket.SOCK_DGRAM) == "theirs"
    assert asked == [(socket.AF_INET6, socket.SOCK_STREAM, 0), (socket.AF_INET, socket.SOCK_DGRAM, 0)] and lost == []


@windows_only
def test_two_ports_that_were_just_used_are_not_waited_on():
    """진짜 실패다. `select` 없이 `accept()` 로 바로 가면(파이썬의 코드) 이 시험은 끝나지 않는다."""
    scope: dict = {}
    exec(REUSED_PORTS, scope)                                  # noqa: S102 - 위의 글이다
    lost = []
    assert speaks(_winpair.arriving_pair(never_called, lost=lost.append, make=scope["Reused"])())
    assert scope["used"] == [] and len(lost) == 1


@windows_only
def test_a_process_of_the_product_starts_its_event_loop_on_ports_that_were_just_used():
    """새 프로세스가 `backend` 를 import 하기만 하면 된다 - 어느 모듈로 뜨든, `asyncio.run` 을 어디서 부르든."""
    code = REUSED_PORTS + """
import asyncio
import backend
socket.socket = Reused
print(asyncio.run(asyncio.sleep(0, "ran")), used)
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ["ran", "[]"], done.stderr
    assert done.stderr.count("could not connect a socket pair") == 1


def test_off_windows_nothing_changes(monkeypatch):
    monkeypatch.setattr(_winpair.os, "name", "posix")
    before = socket.socketpair
    assert _winpair.install() is False and socket.socketpair is before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows installs it")
def test_off_windows_the_package_does_not_load_it():
    code = "import sys, backend; print('backend._winpair' in sys.modules, 'socket' in sys.modules)"
    done = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(REPO_ROOT)!r}); {code}"], capture_output=True, text=True, timeout=60)
    assert done.stdout.split()[0] == "False", done.stderr
