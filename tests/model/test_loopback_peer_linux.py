"""Linux 의 상대 확인(`backend/loopback_peer.py`, 보안 검토 2 의 P2-A) - 지어낸 `/proc/net/tcp` · `/proc/net/tcp6` 의 글로 잰다.

커널은 리스너가 아직 받지 않은 연결의 uid 칸에 0 을 찍는다(WSL 커널 6.6.87 에서 쟀다). 그래서 주인은 듣는 줄에서 읽고, 이어진 줄의 0 은 듣는 줄이 모두
이 사용자의 것일 때만 "아직 받지 않음" 이다. 표의 글은 리틀 엔디언 기계가 찍는 꼴 그대로 적었고, 모듈이 표를 여는 `open` 만 바꿔 끼운다 - 줄을 고르고
읽는 일은 진짜다. 실효 uid 는 `SAME_UID` 로 꾸민다(Windows 에는 `os.geteuid` 가 없고, 시험이 root 로 돌 수도 없다).
"""
from __future__ import annotations

import io
import socket
import sys

import pytest

from backend import loopback_peer

pytestmark = pytest.mark.skipif(sys.byteorder != "little", reason="the table text below is what a little-endian kernel prints")

HEAD = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
TAIL = "00000000:00000000 00:00000000 00000000 {uid:>5}        0 {inode} 1 0000000000000000 100 0 0 10 0"

ENGINE = "0100007F:1F90"            # 127.0.0.1:8080 - 엔진이 듣는 끝(우리의 상대)
CLIENT = "0100007F:C350"            # 127.0.0.1:50000 - 우리 소켓
OTHER_HOST = "0200007F:1F90"        # 127.0.0.2:8080 - 같은 포트지만 우리 연결을 받을 수 없는 주소
ANY4 = "00000000:1F90"              # 0.0.0.0:8080
NONE4 = "00000000:0000"
ANY6 = "00000000000000000000000000000000:1F90"     # [::]:8080
NONE6 = "00000000000000000000000000000000:0000"
OURS, THEIRS = ("127.0.0.1", 50000), ("127.0.0.1", 8080)
ME, STRANGER = 1000, 1001


def row(n: int, local: str, remote: str, state: str, uid: int, inode: int | None = None) -> str:
    """inode 를 주지 않으면 uid 0 은 inode 0(받기 전), 그 밖은 실제 inode 다."""
    inode = (0 if uid == 0 else 40000 + n) if inode is None else inode
    return f"{n:4}: {local} {remote} {state} " + TAIL.format(uid=uid, inode=inode)


def table(*rows: str) -> str:
    return HEAD + "".join(line + "\n" for line in rows)


class FakeSocket:
    """`owned_by_me` 가 묻는 세 가지만 답하는 이은 소켓."""

    family = socket.AF_INET

    def getsockname(self):
        return OURS

    def getpeername(self):
        return THEIRS


ABSENT = "<absent>"


def tables(monkeypatch, *, tcp: str | None, tcp6: str | None = table(), euid: int = ME) -> None:
    """모듈이 여는 두 표를 지어낸 글로 바꾸고, 실효 uid 를 `euid` 로 꾸민다. None 인 표는 열리지 않고(PermissionError), ABSENT 인 표는 없다
    (FileNotFoundError - IPv6 를 끈 커널)."""
    files = {"/proc/net/tcp": tcp, "/proc/net/tcp6": tcp6}

    def fake_open(name, *args, **kwargs):
        text = files.get(name)
        if text is ABSENT:
            raise FileNotFoundError(2, "synthetic: no such table", name)
        if text is None:
            raise PermissionError(13, "synthetic: table not readable", name)
        return io.StringIO(text)

    monkeypatch.setattr(loopback_peer, "open", fake_open, raising=False)
    monkeypatch.setattr(loopback_peer, "PLATFORM", "linux")
    monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: uid == euid)


def verdict() -> bool:
    return loopback_peer.owned_by_me(FakeSocket())


def test_an_accepted_connection_on_this_users_listener_passes(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", ME), row(2, CLIENT, ENGINE, "01", ME)))
    assert verdict() is True


def test_a_connection_not_yet_accepted_passes_when_this_user_owns_the_listener(monkeypatch):
    # 받기 전 - 서버 쪽 줄의 uid 는 커널이 찍는 0 이다. 앞 판은 이 0 을 이 사용자(1000)와 견줘 거절했다(경합에 따른 engine_unverified)
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", 0), row(2, CLIENT, ENGINE, "01", ME)))
    assert verdict() is True


def test_a_uid_0_server_row_with_an_inode_is_a_root_owned_accepted_socket_and_is_refused(monkeypatch):
    # R7-A F1 - inode 가 있는 uid 0 줄은 받기 전이 아니라 root 가 이미 받은 소켓이다. root 가 아닌 부르는 쪽에는 남의 것이다(dev 도 거절했다)
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", 0, inode=51234), row(2, CLIENT, ENGINE, "01", ME)))
    assert verdict() is False


def test_a_uid_0_server_row_without_an_inode_passes_only_behind_this_users_listener(monkeypatch):
    # R7-A F1 - inode 0 의 uid 0 줄(받기 전)만 예외이고, 그 예외도 듣는 줄이 모두 이 사용자의 것일 때만 선다
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", 0, inode=0)))
    assert verdict() is True
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", STRANGER), row(1, ENGINE, CLIENT, "01", 0, inode=0)))
    assert verdict() is False


def test_a_root_caller_passes_a_root_accepted_socket_on_its_own_listener(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", 0), row(1, ENGINE, CLIENT, "01", 0, inode=51234)), euid=0)
    assert verdict() is True


def test_a_connection_not_yet_accepted_by_another_users_listener_is_refused(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", STRANGER), row(1, ENGINE, CLIENT, "01", 0), row(2, CLIENT, ENGINE, "01", ME)))
    assert verdict() is False


def test_a_connection_accepted_by_another_user_is_refused_even_on_this_users_listener(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", STRANGER), row(2, CLIENT, ENGINE, "01", ME)))
    assert verdict() is False


@pytest.mark.parametrize("foreign", ["ipv4", "ipv6"])
def test_every_listen_row_on_the_port_must_be_this_users(monkeypatch, foreign):
    # 같은 포트를 듣는 줄이 둘(IPv4 의 상대 주소 · IPv6 의 와일드카드) - 하나라도 남의 것이면 거절이다
    v4, v6 = (STRANGER, ME) if foreign == "ipv4" else (ME, STRANGER)
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", v4), row(1, ENGINE, CLIENT, "01", 0)),
           tcp6=table(row(0, ANY6, NONE6, "0A", v6)))
    assert verdict() is False


def test_two_listen_rows_both_this_users_pass_and_a_wildcard_counts(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ANY4, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", 0)), tcp6=table(row(0, ANY6, NONE6, "0A", ME)))
    assert verdict() is True
    tables(monkeypatch, tcp=table(row(0, ANY4, NONE4, "0A", STRANGER), row(1, ENGINE, CLIENT, "01", 0)), tcp6=table(row(0, ANY6, NONE6, "0A", ME)))
    assert verdict() is False


def test_a_listener_on_another_address_of_the_same_port_does_not_count(monkeypatch):
    # 127.0.0.2:8080 은 127.0.0.1:8080 으로 온 연결을 받을 수 없다 - 그 주인은 판정에 들지 않는다
    tables(monkeypatch, tcp=table(row(0, OTHER_HOST, NONE4, "0A", STRANGER), row(1, ENGINE, NONE4, "0A", ME), row(2, ENGINE, CLIENT, "01", 0)))
    assert verdict() is True


def test_a_root_caller_no_longer_passes_another_users_listener(monkeypatch):
    # euid 0 - 앞 판은 이어진 줄의 0 을 root 의 0 과 견줘 통과시켰고 비밀이 남의 소켓 버퍼에 들어갔다
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", 0)), euid=0)
    assert verdict() is False
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", 0), row(1, ENGINE, CLIENT, "01", 0)), euid=0)
    assert verdict() is True                                      # root 자신이 듣는 리스너는 그대로 지난다


@pytest.mark.parametrize("unreadable", ["/proc/net/tcp", "/proc/net/tcp6"])
def test_an_unreadable_table_is_refused(monkeypatch, unreadable):
    good = table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", ME))
    tables(monkeypatch, tcp=None if unreadable == "/proc/net/tcp" else good, tcp6=None if unreadable == "/proc/net/tcp6" else table())
    assert verdict() is False


def test_an_absent_ipv6_table_means_no_ipv6_listener(monkeypatch):
    # R7-A F2 - IPv6 를 끈 커널에는 /proc/net/tcp6 이 없다. 그 주소족에는 듣는 줄이 없는 것이고, 있는데 읽지 못하는 표는 위 시험대로 거절이다
    good = table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", ME))
    tables(monkeypatch, tcp=good, tcp6=ABSENT)
    assert verdict() is True
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", STRANGER), row(1, ENGINE, CLIENT, "01", 0)), tcp6=ABSENT)
    assert verdict() is False                                     # 남은 IPv4 표의 판정은 그대로다
    tables(monkeypatch, tcp=ABSENT, tcp6=table(row(0, ANY6, NONE6, "0A", ME)))
    assert verdict() is False                                     # IPv4 표가 없으면 닫힌 쪽이다


def test_a_garbled_table_or_a_missing_row_is_refused(monkeypatch):
    listen, served = row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", ME)
    tables(monkeypatch, tcp=table(listen, served, "   2: 0100007F:ZZZZ"))      # 꼴이 맞지 않는 줄 - 일부만 읽은 표로 판정하지 않는다
    assert verdict() is False
    tables(monkeypatch, tcp="no header\n" + listen + "\n" + served + "\n")
    assert verdict() is False
    tables(monkeypatch, tcp=table(served))                                    # 듣는 줄이 없다
    assert verdict() is False
    tables(monkeypatch, tcp=table(listen))                                    # 그 연결의 서버 쪽 줄이 없다
    assert verdict() is False


def test_a_lookup_that_raises_is_refused(monkeypatch):
    tables(monkeypatch, tcp=table(row(0, ENGINE, NONE4, "0A", ME), row(1, ENGINE, CLIENT, "01", ME)))

    def broken(_uid):
        raise OSError("synthetic lookup failure")

    monkeypatch.setattr(loopback_peer, "SAME_UID", broken)
    assert verdict() is False
