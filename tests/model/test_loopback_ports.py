"""닫힌 루프백 포트의 빠른 답(`backend/loopback_ports.py`) - 진짜 소켓 · 진짜 OS 연결표로 잰다."""
from __future__ import annotations

import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from backend import availability, chat_engine, local_models, loopback_peer, loopback_ports

WINDOWS = sys.platform == "win32"
SUPPORTED = WINDOWS or sys.platform.startswith("linux")
WAIT = 1.5             # Windows 가 SYN 을 다시 보내며 쓰는 2초보다 짧고, 바쁜 CI 의 한 번 멈춤보다 길다


def closed_port(family: int = socket.AF_INET, host: str = "127.0.0.1") -> int:
    try:
        with socket.socket(family) as probe:
            probe.bind((host, 0))
            return probe.getsockname()[1]
    except OSError:
        pytest.skip(f"{host} is not available here")


@pytest.fixture
def listener():
    server = socket.create_server(("127.0.0.1", 0))
    yield server
    server.close()


@pytest.mark.parametrize("family,host", [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1"), (socket.AF_INET, "localhost")])
def test_a_closed_loopback_port_answers_at_once(family, host):
    """Windows 는 닫힌 루프백 포트에 SYN 을 다시 보내느라 2초를 쓴다 - 그 기다림이 모델 목록과 로컬 서버 찾기를 세웠다."""
    port = closed_port(family, "::1" if family == socket.AF_INET6 else "127.0.0.1")
    started = time.monotonic()
    with pytest.raises(OSError):
        loopback_ports.quick_connect(host, port, timeout=10)
    assert loopback_ports.port_open(host, port, timeout=10) is False
    assert loopback_ports.nobody_listens(host, port) is WINDOWS      # 다른 OS 는 거절이 곧 오므로 미리 재지 않는다
    assert time.monotonic() - started < WAIT


def test_an_open_loopback_port_connects_and_keeps_the_asked_timeout(listener):
    port = listener.getsockname()[1]
    with loopback_ports.quick_connect("127.0.0.1", port, timeout=3) as client:
        assert client.gettimeout() == 3                      # 잇고 나면 부른 쪽의 상한이 선다 - 막힌 채로 돌려주지 않는다
        accepted, _ = listener.accept()
        with accepted:
            client.sendall(b"ping")
            assert accepted.recv(4) == b"ping"
    assert loopback_ports.port_open("127.0.0.1", port) is True
    assert loopback_ports.nobody_listens("127.0.0.1", port) is False


def test_the_quick_refusal_is_only_an_extra(monkeypatch, listener):
    """소켓 옵션이 듣지 않는 기계에서도 답은 같다 - 부른 쪽의 상한으로 기다릴 뿐이다. 루프백이 아닌 주소에는 걸지 않는다."""
    timeouts = []

    class Plain(socket.socket):
        def connect(self, address):
            timeouts.append(self.gettimeout())
            return super().connect(address)

    port = listener.getsockname()[1]
    monkeypatch.setattr(loopback_ports, "_one_syn", lambda sock, timeout: False)
    monkeypatch.setattr(loopback_ports.socket, "socket", Plain)
    assert loopback_ports.port_open("127.0.0.1", port, timeout=5) is True
    assert timeouts == [5]
    monkeypatch.setattr(loopback_ports, "_one_syn", lambda sock, timeout: pytest.fail("only loopback sockets are changed"))
    monkeypatch.setattr(loopback_ports.socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("203.0.113.1", 9))])
    monkeypatch.setattr(Plain, "connect", lambda self, address: timeouts.append((address, self.gettimeout())))
    loopback_ports.quick_connect("remote.example", 9, timeout=0.25).close()
    assert timeouts[-1] == (("203.0.113.1", 9), 0.25)


@pytest.mark.parametrize("host,port", [("127.0.0.1", 70000), ("127.0.0.1", 0), ("bad host name", 80), ("a" * 70 + ".example", 80)])
def test_an_unusable_address_is_not_open(host, port):
    assert loopback_ports.port_open(host, port) is False
    assert loopback_ports.nobody_listens(host, port) is False


@pytest.mark.parametrize("answers,raised", [
    ((TimeoutError, ConnectionRefusedError), TimeoutError), ((ConnectionRefusedError, TimeoutError), TimeoutError),
    ((ConnectionRefusedError, ConnectionRefusedError), ConnectionRefusedError)])
def test_a_name_is_refused_only_when_every_address_refuses(monkeypatch, answers, raised):
    """`localhost` 는 두 주소다 - 하나가 답하지 않았으면 다른 하나의 거절이 그것을 덮지 않는다."""
    left = list(answers)

    class Answering(socket.socket):
        def connect(self, address):
            raise left.pop(0)("scripted")

    monkeypatch.setattr(loopback_ports.socket, "socket", Answering)
    monkeypatch.setattr(loopback_ports.socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, 9)) for address in ("127.0.0.2", "127.0.0.1")])
    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    monkeypatch.setattr(loopback_ports, "_one_syn", lambda sock, timeout: False)
    monkeypatch.setattr(loopback_peer, "_win_rows", lambda family: [])
    with pytest.raises(raised):
        loopback_ports.quick_connect("localhost", 9, timeout=1)
    left[:] = answers
    assert loopback_ports.nobody_listens("localhost", 9) is (raised is ConnectionRefusedError)
    assert left == []


def test_only_a_refusal_of_this_computer_means_nobody_listens(monkeypatch):
    """답이 없는 것 · 다른 기계의 주소는 모르는 것이다 - 부른 쪽이 하던 대로 잇는다."""
    def slow(host, port, timeout):
        raise TimeoutError("no answer")

    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    monkeypatch.setattr(loopback_ports, "quick_connect", slow)
    assert loopback_ports.nobody_listens("127.0.0.1", 9) is False
    monkeypatch.setattr(loopback_ports, "quick_connect", lambda *a: pytest.fail("another computer is never probed here"))
    for host in ("203.0.113.1", "model.example", "192.168.0.4", ""):
        assert loopback_ports.nobody_listens(host, 9) is False


def test_a_busy_listener_that_refuses_is_still_a_listener(monkeypatch, listener):
    """Windows 는 받을 줄이 찬 리스너도 거절로 답한다 - 듣는 줄이 연결표에 있으면 없다고 하지 않고, 표를 못 읽어도 그렇다."""
    def refused(host, port, timeout):
        raise ConnectionRefusedError("backlog is full")

    port = listener.getsockname()[1]
    monkeypatch.setattr(loopback_ports, "quick_connect", refused)
    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    rows = [("127.0.0.1", port, "0.0.0.0", 0, 2, 4)]
    monkeypatch.setattr(loopback_peer, "_win_rows", lambda family: rows if family == socket.AF_INET else [])
    assert loopback_ports.nobody_listens("127.0.0.1", port) is False
    rows[:] = [("127.0.0.1", port, "127.0.0.1", 50000, 5, 4)]        # 이어진 줄은 듣는 줄이 아니다
    assert loopback_ports.nobody_listens("127.0.0.1", port) is True

    def unreadable(family):
        raise OSError("no table")

    monkeypatch.setattr(loopback_peer, "_win_rows", unreadable)
    assert loopback_ports.nobody_listens("127.0.0.1", port) is False


@pytest.mark.parametrize("host,listening,known", [
    ("127.0.0.1", "0.0.0.0", False), ("127.0.0.1", "::", False),            # 모든 주소에 선 서버는 이 주소로 온 연결도 받는다
    ("127.0.0.1", "::1", True), ("127.0.0.1", "192.168.0.4", True),         # 같은 포트라도 다른 주소에 선 서버는 이 주소의 연결을 받지 않는다
    ("::1", "::", False), ("::1", "::1", False), ("::1", "0.0.0.0", True), ("::1", "127.0.0.1", True),
    ("localhost", "127.0.0.1", False), ("localhost", "::1", False), ("localhost", "10.0.0.7", True)])
def test_only_a_listener_on_the_asked_address_counts(monkeypatch, host, listening, known):
    def refused(host, port, timeout):
        raise ConnectionRefusedError("scripted")

    family = socket.AF_INET6 if ":" in listening else socket.AF_INET
    monkeypatch.setattr(loopback_ports, "quick_connect", refused)
    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    monkeypatch.setattr(loopback_peer, "_win_rows", lambda asked: [(listening, 4321, "::", 0, 2, 4)] if asked == family else [])
    assert loopback_ports.nobody_listens(host, 4321) is known


def test_a_computer_without_ipv6_still_answers_at_once(monkeypatch):
    """IPv6 를 끈 Windows 에는 그 표가 없다 - IPv4 포트의 답까지 모르는 것이 되지 않는다."""
    def refused(host, port, timeout):
        raise ConnectionRefusedError("scripted")

    def rows(family):
        if family != socket.AF_INET:
            raise OSError(50, "GetExtendedTcpTable failed")
        return []

    monkeypatch.setattr(loopback_ports, "quick_connect", refused)
    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    monkeypatch.setattr(loopback_peer, "_win_rows", rows)
    assert loopback_ports.nobody_listens("127.0.0.1", 9) is True


def test_only_windows_is_measured_first(monkeypatch):
    """다른 OS 의 닫힌 포트는 곧 거절한다 - 미리 재면 산 서버마다 빈 연결 하나를 더할 뿐이다."""
    monkeypatch.setattr(loopback_ports, "quick_connect", lambda *a: pytest.fail("no extra connection on this system"))
    monkeypatch.setattr(loopback_ports, "PLATFORM", "linux")
    assert loopback_ports.nobody_listens("127.0.0.1", 9) is False
    with httpx.Client() as client:
        assert loopback_ports.refuse_at_once(client) is client and client.event_hooks == {"request": [], "response": []}


@pytest.mark.skipif(not WINDOWS, reason="only Windows answers a full accept queue with a refusal")
def test_the_real_windows_table_sees_a_listener_with_a_full_queue():
    server = socket.socket()
    held = []
    try:
        server.bind(("127.0.0.1", 0))
        server.listen(0)
        port = server.getsockname()[1]
        for _ in range(8):
            client = socket.socket()
            client.setblocking(False)
            held.append(client)
            try:
                client.connect(("127.0.0.1", port))
            except BlockingIOError:
                pass
        deadline = time.monotonic() + 10
        while loopback_ports.port_open("127.0.0.1", port):              # 바쁜 기계에서는 줄이 차는 데 시간이 든다 - 거절을 본 뒤에 묻는다
            assert time.monotonic() < deadline, "the accept queue never filled"
        assert loopback_ports.nobody_listens("127.0.0.1", port) is False
    finally:
        for client in held:
            client.close()
        server.close()


# ── 엔진으로 가는 HTTP ─────────────────────────────────────────────────────────
class _Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server 의 이름
        self.server.seen.append(self.path)
        body = b'{"ok": true, "product": "Nabla", "version": "1.2.3", "instance": null}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def engine():
    server = HTTPServer(("127.0.0.1", 0), _Health)
    server.seen = []
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(5)


def test_a_stopped_engine_is_unreachable_at_once():
    """엔진이 꺼졌거나 아직 뜨는 동안 상태를 묻는 화면이 물을 때마다 2초를 기다렸다 - 비밀을 싣는 호출과 건강 확인이 같다."""
    origin = f"http://127.0.0.1:{closed_port()}"
    started = time.monotonic()
    assert chat_engine.health_answer(origin) is None
    assert chat_engine.probe_health(origin) == (False, None)
    with chat_engine.secret_client(10) as client, pytest.raises(httpx.ConnectError):
        client.post(origin + "/api/nabla/embed-ticket", headers={chat_engine.EMBED_HEADER: "secret"})
    assert time.monotonic() - started < WAIT


@pytest.mark.skipif(not SUPPORTED, reason="the peer check answers only on Windows and Linux")
def test_a_running_engine_is_reached_and_its_owner_is_still_checked(monkeypatch, engine):
    origin = f"http://127.0.0.1:{engine.server_address[1]}"
    assert chat_engine.health_answer(origin) == chat_engine.EngineHealth(version="1.2.3", instance=None)
    with chat_engine.secret_client(5) as client:
        assert client.get(origin + "/secret").status_code == 200
    assert engine.seen == [chat_engine.HEALTH_PATH, "/secret"]
    monkeypatch.setattr(loopback_peer, "owned_by_me", lambda sock: False)     # 다른 사용자가 그 포트를 쥐었다 - 듣는 이는 있다
    with chat_engine.secret_client(5) as client, pytest.raises(loopback_peer.PeerNotVerified):
        client.get(origin + "/secret")
    assert engine.seen == [chat_engine.HEALTH_PATH, "/secret"]                # 요청은 나가지 않았다


@pytest.mark.skipif(not WINDOWS, reason="only Windows is measured first")
def test_a_client_measures_a_port_once(monkeypatch, engine):
    """산 엔진에는 클라이언트마다 빈 연결 하나까지다 - 이은 연결을 다시 쓰는 요청은 재지 않는다."""
    measured = []
    real = loopback_ports.nobody_listens
    monkeypatch.setattr(loopback_ports, "nobody_listens", lambda host, port: measured.append((host, port)) or real(host, port))
    origin = f"http://127.0.0.1:{engine.server_address[1]}"
    with loopback_ports.refuse_at_once(httpx.Client()) as client:
        for path in ("/one", "/two", "/three"):
            assert client.get(origin + path).status_code == 200
        gone = closed_port()
        for _ in range(2):                                                  # 닫힌 자리는 볼 때마다 다시 잰다 - 그 사이에 뜰 수 있다
            with pytest.raises(httpx.ConnectError):
                client.get(f"http://127.0.0.1:{gone}/")
    assert measured == [("127.0.0.1", engine.server_address[1]), ("127.0.0.1", gone), ("127.0.0.1", gone)]


@pytest.mark.parametrize("url,port", [("http://127.0.0.1", 80), ("https://127.0.0.1", 443), ("http://127.0.0.1:0", 0), ("http://127.0.0.1:81", 81)])
def test_a_written_port_is_kept(monkeypatch, url, port):
    """`:0` 도 적힌 포트다 - 기본 포트로 읽으면 다른 서버에 묻는다."""
    asked = []
    monkeypatch.setattr(loopback_ports, "nobody_listens", lambda host, port: asked.append(port) or True)
    monkeypatch.setattr(loopback_ports, "port_open", lambda host, port, timeout: asked.append(port) or False)
    monkeypatch.setattr(loopback_ports, "PLATFORM", "win32")
    assert local_models._not_listening(url, transport=None) == f"Nothing is listening on port {port}"
    assert availability._probe_port(url) is False
    with loopback_ports.refuse_at_once(httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))) as client:
        with pytest.raises(httpx.ConnectError):
            client.get(url)
    assert asked == [port] * 3
    assert local_models.ipv4_loopback_url("http://localhost:0/v1") == "http://127.0.0.1:0/v1"


@pytest.mark.skipif(not WINDOWS, reason="only Windows is measured first")
def test_the_refusal_keeps_the_hooks_a_client_already_has():
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)),
                          event_hooks={"request": [lambda request: calls.append("mine")], "response": [lambda response: calls.append("answer")]})
    with loopback_ports.refuse_at_once(client):
        with pytest.raises(httpx.ConnectError):
            client.get(f"http://127.0.0.1:{closed_port()}/")
        assert calls == []
        assert client.get("https://api.example/").status_code == 200          # 루프백이 아니면 재지 않는다
    assert calls == ["mine", "answer"]
