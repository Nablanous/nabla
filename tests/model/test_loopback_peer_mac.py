"""macOS 의 상대 확인(`backend/loopback_peer.py`) - 지어낸 `net.inet.tcp.pcblist_n` 표로 잰다.

표는 xnu 가 쓰는 꼴 그대로 짓는다: `xinpgen` 머리, 소켓마다 토막 여섯, 같은 꼴의 꼬리. 필드의 자리는 아래 `Socket.chunks` 가 C 구조체의 순서대로 채워
스스로 셈한다(모듈의 상수를 빌리지 않는다). 모듈이 커널에 묻는 `_mac_table` 만 바꿔 끼우고, 줄을 고르고 읽는 일은 진짜다. 진짜 커널의 표는
`tests/model/test_loopback_peer.py` 가 macOS 에서 잰다. 남의 사용자가 연 포트를 정말 거절하는지는 맥 러너가 잰다(`desktop/scripts/mac/`).
"""
from __future__ import annotations

import ipaddress
import os
import socket
import struct
from dataclasses import dataclass, replace

import pytest

from backend import loopback_peer

ME, STRANGER = 501, 502
OURS, THEIRS = ("127.0.0.1", 50000), ("127.0.0.1", 47221)
CLOSED, LISTEN, SYN_SENT, SYN_RECEIVED, ESTABLISHED, CLOSE_WAIT, FIN_WAIT_1, TIME_WAIT = 0, 1, 2, 3, 4, 5, 6, 10


def edge(count: int) -> bytes:
    """`struct xinpgen` - 길이, 수, 세대 둘(`#pragma pack(4)`)."""
    return struct.pack("<IIQQ", 24, count, 7, 9)


@dataclass(frozen=True)
class Socket:
    local: tuple[str, int]
    remote: tuple[str, int]
    state: int = ESTABLISHED
    uid: int = ME
    pid: int = 4242
    handle: int = 0xDEADBEEF
    vflag: int | None = None

    def chunks(self) -> list[bytes]:
        def address(text: str) -> tuple[bytes, int]:
            ip = ipaddress.ip_address(text)
            return (bytes(12) + ip.packed, 0x1) if ip.version == 4 else (ip.packed, 0x2)

        (local, family), (remote, _) = address(self.local[0]), address(self.remote[0])
        vflag = family if self.vflag is None else self.vflag
        # xi_len, xi_kind, xi_inpp | fport, lport(네트워크 순서) | inp_ppcb, gencnt, flags, flow | vflag, ttl, ip_p, 채움 | 원격, 로컬 | tos, 채움, hlim, 채움, cksum, ifindex, hops, flowhash, flags2
        inpcb = (struct.pack("<IIQ", 104, 0x010, 0xA1) + struct.pack(">HH", self.remote[1], self.local[1]) + struct.pack("<QQiI", 0xA2, 5, 0, 0)
                 + struct.pack("<BBBx", vflag, 64, 6) + remote + local + struct.pack("<B3xB3xiHhII", 0, 0, 0, 0, 0, 0, 0))
        # xso_len, xso_kind, xso_so | type, 채움, options | linger, state | so_pcb | protocol, family | qlen, incqlen, qlimit, timeo, error, 채움 | pgid, oobmark, uid, last_pid, e_pid | gencnt | flags .. filter
        xsocket = (struct.pack("<IIQ", 104, 0x001, self.handle) + struct.pack("<h2xIhh", 1, 0, 0, 0) + struct.pack("<Q", 0xA3) + struct.pack("<ii", 6, 2)
                   + struct.pack("<hhhhH2x", 0, 0, 128, 0, 0) + struct.pack("<iIIii", self.pid, 0, self.uid, self.pid, 0) + struct.pack("<Q", 3)
                   + struct.pack("<IIiiI", 0, 0, 1, 0, 0))
        buffers = [struct.pack("<II4Iihh", 32, kind, 0, 131072, 0, 0, 1, 0, 0) for kind in (0x002, 0x004)]
        stats = struct.pack("<II", 136, 0x008) + bytes(128)
        # xt_len, xt_kind, t_segq | t_dupacks, t_timer[4], t_state | 나머지
        tcpcb = struct.pack("<IIQ", 204, 0x020, 0) + struct.pack("<i4ii", 0, 1, 2, 3, 4, self.state) + bytes(204 - 40)
        assert (len(inpcb), len(xsocket), len(tcpcb)) == (104, 104, 204)
        return [inpcb, xsocket, *buffers, stats, tcpcb]


def table(*sockets: Socket) -> bytes:
    body = b"".join(chunk + bytes(-len(chunk) % 8) for entry in sockets for chunk in entry.chunks())
    return edge(len(sockets)) + body + edge(len(sockets))


def client(**changes) -> Socket:
    """우리 쪽 끝 - 이 프로세스가 연 소켓이다."""
    return replace(Socket(OURS, THEIRS, pid=os.getpid()), **changes)


def server(**changes) -> Socket:
    """그 연결의 서버 쪽 끝."""
    return replace(Socket(THEIRS, OURS), **changes)


LISTENER = Socket(THEIRS, ("0.0.0.0", 0), state=LISTEN)
NOISE = (Socket(("10.0.0.7", 51000), ("93.184.216.34", 443), pid=88), Socket(("::1", 6000), ("::1", 6001), uid=0, pid=1),
         Socket(("::", 5353), ("::", 0), state=LISTEN, uid=STRANGER, pid=99, vflag=0x3))


class FakeSocket:
    family = socket.AF_INET

    def __init__(self, ours=OURS, theirs=THEIRS):
        self._ends = ours, theirs

    def getsockname(self):
        return self._ends[0]

    def getpeername(self):
        return self._ends[1]


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(loopback_peer, "PLATFORM", "darwin")
    monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: uid == ME)

    def use(raw: bytes | Exception, *, euid: int = ME) -> None:
        def read() -> bytes:
            if isinstance(raw, Exception):
                raise raw
            return raw

        monkeypatch.setattr(loopback_peer, "_mac_table", read)
        monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: uid == euid)

    return use


def owned(*ends) -> bool:
    return loopback_peer.owned_by_me(FakeSocket(*ends))


def test_a_connection_to_this_users_listener_is_mine_before_and_after_the_accept(mac):
    # 받기 전의 서버 쪽 줄은 듣는 소켓의 uid 와 pid 를 물려받는다. 마지막 ACK 를 처리하기 전이면 상태가 SYN_RECEIVED 다
    for state in (ESTABLISHED, SYN_RECEIVED):
        mac(table(*NOISE, LISTENER, client(), server(state=state)))
        assert owned() is True
    assert loopback_peer.peer_pid(FakeSocket()) == 4242


def test_another_users_listener_is_refused_even_next_to_ours(mac):
    mac(table(LISTENER, client(), server(uid=STRANGER)))
    assert owned() is False
    mac(table(LISTENER, client(), server(uid=0)))                    # root 가 연 포트다 - 부르는 쪽은 root 가 아니다
    assert owned() is False
    mac(table(LISTENER, client(), server(), server(uid=STRANGER)))   # 두 줄이 다르게 말하면 답이 아니다
    assert owned() is False


@pytest.mark.parametrize("state", [CLOSED, LISTEN, SYN_SENT, CLOSE_WAIT, FIN_WAIT_1, TIME_WAIT])
def test_a_server_end_that_is_not_open_is_refused(mac, state):
    mac(table(LISTENER, client(), server(state=state)))
    assert owned() is False


def test_the_table_must_hold_both_ends_of_this_very_connection(mac):
    mac(table(*NOISE, LISTENER, client()))                            # 서버 쪽 줄이 없다 - 듣는 줄이 우리 것이어도 답이 아니다
    assert owned() is False
    mac(table(*NOISE, LISTENER, server()))                            # 우리 쪽 줄이 없다
    assert owned() is False
    other = ("127.0.0.1", OURS[1] + 1)
    mac(table(client(), Socket(THEIRS, other), Socket(other, THEIRS, pid=os.getpid())))      # 같은 포트의 다른 연결이다
    assert owned() is False


def test_our_own_end_is_the_ruler_of_the_layout(mac):
    """새 macOS 가 필드의 자리를 바꾸면 우리 쪽 줄이 먼저 어긋난다 - 답을 아는 줄이 틀리면 표 전체를 믿지 않는다."""
    for wrong in (client(uid=STRANGER), client(pid=os.getpid() + 1), client(handle=0), client(state=SYN_SENT)):
        mac(table(LISTENER, wrong, server()))
        assert owned() is False
    # root 에서는 어긋난 자리의 0 이 제 uid 로 읽힌다 - pid 가 가려낸다
    mac(table(LISTENER, client(uid=0, pid=0), server(uid=0)), euid=0)
    assert owned() is False
    mac(table(LISTENER, client(uid=0), server(uid=0)), euid=0)
    assert owned() is True


def test_a_userspace_tcp_flow_has_no_owner(mac):
    """사용자 공간 TCP 의 줄(`nstat_userland_to_xsocket_n`)은 uid 를 채우지 않는다 - root 로 도는 Nabla 가 그 0 을 제 것으로 읽지 않는다."""
    mac(table(LISTENER, client(uid=0), server(uid=0, handle=0)), euid=0)
    assert owned() is False
    assert loopback_peer.peer_pid(FakeSocket()) is None


def test_ipv6_and_mapped_addresses_are_the_same_connection(mac):
    ours, theirs = ("::1", 50000), ("::1", 47221)
    mac(table(Socket(ours, theirs, pid=os.getpid()), Socket(theirs, ours)))
    assert owned(ours, theirs) is True
    mapped = [Socket((f"::ffff:{a[0]}", a[1]), (f"::ffff:{b[0]}", b[1]), pid=pid) for a, b, pid in ((OURS, THEIRS, os.getpid()), (THEIRS, OURS, 7))]
    mac(table(*mapped))
    assert owned() is True
    assert owned((f"::ffff:{OURS[0]}", OURS[1]), (f"::ffff:{THEIRS[0]}", THEIRS[1])) is True


def test_a_connection_to_itself_has_no_listener(mac):
    mac(table(Socket(OURS, OURS, pid=os.getpid())))
    assert owned(OURS, OURS) is False


def test_an_unreadable_table_is_refused(mac):
    good = table(*NOISE, LISTENER, client(), server())
    for error in (OSError(1, "not permitted"), ValueError("x"), AttributeError("sysctlbyname")):
        mac(error)
        assert owned() is False
        assert loopback_peer.peer_pid(FakeSocket()) is None
    chunks = [chunk + bytes(-len(chunk) % 8) for entry in (client(), server()) for chunk in entry.chunks()]
    broken = {
        "empty": b"", "head only": edge(0), "no tail": good[:-24], "half a tail": good[:-12], "more after the tail": good + edge(1),
        "cut in a chunk": good[:-100], "wrong head": struct.pack("<I", 32) + good[4:],
        "a chunk longer than the table": edge(2) + struct.pack("<II", 1 << 20, 0x010) + b"".join(chunks)[8:] + edge(2),
        "a chunk of no length": edge(2) + bytes(8) + b"".join(chunks) + edge(2),
        "a socket without its address": edge(2) + b"".join(chunks[1:]) + edge(2),
        "a state without its socket": edge(2) + chunks[0] + b"".join(chunks[2:]) + edge(2),
        "an address without its state": edge(2) + b"".join(chunks[:-1]) + edge(2),
    }
    for name, raw in broken.items():
        mac(raw)
        assert owned() is False, name
    mac(good)
    assert owned() is True


def test_a_new_kind_of_chunk_does_not_hide_the_answer(mac):
    """새 macOS 가 소켓마다 토막 하나를 더해도 읽는다 - 구조가 뒤로 길어지는 것(늘 있던 일)도 같다."""
    raw = edge(2)
    for entry in (client(), server()):
        first, *rest = entry.chunks()
        longer = struct.pack("<I", len(first) + 16) + first[4:] + bytes(16)
        raw += longer + b"".join(chunk + bytes(-len(chunk) % 8) for chunk in [*rest[:-1], struct.pack("<II", 40, 0x400) + bytes(32), rest[-1]])
    mac(raw + edge(2))
    assert owned() is True


# ── 원격 연결이 못 박는 듣는 프로세스(`backend/connect_client.py`) ──────────────
def test_the_listener_is_known_by_its_pid_and_the_time_it_started(mac, monkeypatch):
    """원격 연결은 엔진 포트를 듣는 프로세스를 (PID, 뜬 때) 로 못 박고, 이을 때마다 저쪽 끝이 그 프로세스인지 다시 잰다. PID 만으로는 그 뒤에 같은 번호를 받은
    프로세스와 가려지지 않는다."""
    from backend import _macos, connect_client

    born = {4242: 1_790_000_000.25, 77: 1_790_000_009.5}
    monkeypatch.setattr(_macos, "process", lambda pid: (True, born[pid]) if pid in born else (False, None))
    find = connect_client._resolve_owned_loopback_listener_identity
    mac(table(*NOISE, LISTENER, client(), server()))
    pinned = find("127.0.0.1", 47221)
    assert pinned == (4242, "darwin:4242:1790000000250000") and connect_client._process_start_token(4242) == pinned[1]
    check = lambda: connect_client._verify_loopback_peer(FakeSocket(), expected_pid=pinned[0], expected_process_token=pinned[1])  # noqa: E731
    assert check()
    born[4242] += 60                                                     # 같은 번호의 다른 프로세스
    assert not check()
    born[4242] -= 60
    mac(table(LISTENER, client(), server(pid=77)))                       # 이 사용자의 다른 프로세스가 답한다
    assert not check()

    for others in ([replace(LISTENER, uid=STRANGER)], [LISTENER, replace(LISTENER, local=("::", 47221), uid=STRANGER, pid=99)], [LISTENER, replace(LISTENER, pid=77)],
                   [replace(LISTENER, pid=5)], [client(), server()], []):
        mac(table(*NOISE, *others))
        assert find("127.0.0.1", 47221) is None, others
    mac(table(replace(LISTENER, local=("::", 47221))))
    assert find("127.0.0.1", 47221) == pinned                            # 모든 주소를 듣는 이 사용자의 것
    mac(OSError("no table"))
    assert find("127.0.0.1", 47221) is None
