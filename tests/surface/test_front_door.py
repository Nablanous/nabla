"""앱보다 먼저 여는 문(D795, `backend/front_door.py`) — 첫 문서와 "이 포트는 내 것이다" 에만 답하고, 나머지 연결은 읽지 않은 채 앱에 넘긴다."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time

import pytest

import _serve_env as se
from _serve_env import served  # noqa: F401 — 픽스처
from backend import front_door, serve

PAGE = "<!doctype html><title>nabla-ui-marker</title>"


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text(PAGE, encoding="utf-8")
    return tmp_path / "dist"


@pytest.fixture
def door(dist):
    listener = serve.bind(0)
    opened = front_door.FrontDoor(listener, dist, "inst", "9.9.9")
    opened.port = listener.getsockname()[1]
    opened.listener = listener
    opened.open()
    yield opened
    opened.shut()
    listener.close()


def knock(port: int, text: str = "") -> socket.socket:
    conn = socket.create_connection(("127.0.0.1", port), timeout=10)
    conn.sendall(text.format(port=port).encode())
    return conn


def reply(conn: socket.socket) -> tuple[int, dict[str, str], str]:
    with conn:
        answer = http.client.HTTPResponse(conn)
        answer.begin()
        return answer.status, {k.lower(): v for k, v in answer.getheaders()}, answer.read().decode()


def silent(conn: socket.socket) -> bool:
    """아직 한 바이트도 오지 않았고 끊기지도 않았다."""
    conn.setblocking(False)
    try:
        conn.recv(1, socket.MSG_PEEK)
        return False
    except BlockingIOError:
        return True
    finally:
        conn.settimeout(10)


class App:
    """문이 넘긴 연결을 받는 작은 앱 — 받은 요청을 그대로 되돌려 말한다."""

    def __init__(self, door, *, fails: bool = False) -> None:
        import uvicorn

        async def app(scope, receive, send):
            if scope["type"] == "lifespan":
                await receive()
                await send({"type": "lifespan.startup.failed" if fails else "lifespan.startup.complete"})
                await receive()
                await send({"type": "lifespan.shutdown.complete"})
                return
            body = b""
            while True:
                part = await receive()
                body += part.get("body", b"")
                if not part.get("more_body"):
                    break
            said = [scope["method"], scope["path"], scope["query_string"].decode(), body.decode(), scope["client"][0]]
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": json.dumps(said).encode()})

        self.server = serve.make_server(uvicorn.Config(app, lifespan="on", log_config=None, timeout_graceful_shutdown=2), door=door)
        self.thread = threading.Thread(target=self.run, args=(door.listener,), daemon=True)

    def run(self, listener) -> None:
        try:
            self.server.run(sockets=[listener])
        except SystemExit:                       # 기동 실패의 uvicorn 종료
            pass

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.server.should_exit = True
        self.thread.join(20)
        assert not self.thread.is_alive()


HOST = "Host: 127.0.0.1:{port}\r\n"


def test_the_document_and_the_port_mark_come_before_the_app(door):
    status, headers, body = reply(knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "Sec-Fetch-Site: none\r\n\r\n"))
    assert (status, body) == (200, PAGE) and headers["cache-control"] == "no-cache" and headers["connection"] == "close"
    assert (headers.get("content-security-policy"), headers.get("x-frame-options")) == ("frame-ancestors 'none'", "DENY")      # 남의 틀에 들지 않는다
    status, headers, body = reply(knock(door.port, f"GET {front_door.STARTING} HTTP/1.1\r\n" + HOST + "\r\n"))
    assert (status, json.loads(body)) == (200, {"starting": True, "instance": "inst", "version": "9.9.9"})


KEPT = {
    "api": ("GET /api/auth/status HTTP/1.1\r\n" + HOST + "\r\n", ["GET", "/api/auth/status", "", ""]),
    "health": ("GET /health HTTP/1.1\r\n" + HOST + "\r\n", ["GET", "/health", "", ""]),
    "asset": ("GET /assets/index-abc.js HTTP/1.1\r\n" + HOST + "\r\n", ["GET", "/assets/index-abc.js", "", ""]),
    "another address of the page": ("GET /?a=1 HTTP/1.1\r\n" + HOST + "\r\n", ["GET", "/", "a=1", ""]),
    "write": ("POST / HTTP/1.1\r\n" + HOST + "Content-Length: 5\r\n\r\nhello", ["POST", "/", "", "hello"]),
    "page with a body": ("GET / HTTP/1.1\r\n" + HOST + "Content-Length: 2\r\n\r\nhi", ["GET", "/", "", "hi"]),
    "page with an empty body": ("GET / HTTP/1.1\r\n" + HOST + "Content-Length: 0\r\n\r\n", ["GET", "/", "", ""]),
    "someone else's host": ("GET / HTTP/1.1\r\nHost: evil.invalid\r\n\r\n", ["GET", "/", "", ""]),
    "another site": ("GET / HTTP/1.1\r\n" + HOST + "Sec-Fetch-Site: cross-site\r\n\r\n", ["GET", "/", "", ""]),
    "another origin": (f"GET {front_door.STARTING} HTTP/1.1\r\n" + HOST + "Origin: http://evil.invalid\r\n\r\n", ["GET", "/health", "starting=1", ""]),
    "a header twice": ("GET / HTTP/1.1\r\n" + HOST + "X-A: 1\r\nX-A: 2\r\n\r\n", ["GET", "/", "", ""]),
}


def test_everything_else_waits_unread_and_the_app_answers_it(door):
    conns = {name: knock(door.port, text) for name, (text, _said) in KEPT.items()}
    idle, half = knock(door.port), knock(door.port, "GET /half HTTP/1.1\r\nHost: 127")
    assert reply(knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "\r\n"))[2] == PAGE      # 앞의 것들을 다 본 뒤에 온 연결이 답을 받았다
    assert all(silent(conn) for conn in (*conns.values(), idle, half))
    with App(door):
        for name, conn in conns.items():
            assert json.loads(reply(conn)[2]) == [*KEPT[name][1], "127.0.0.1"], name
        idle.sendall(b"GET /late HTTP/1.1\r\nHost: x\r\n\r\n")
        assert json.loads(reply(idle)[2])[1] == "/late"
        half.sendall(b".0.0.1\r\n\r\n")
        assert json.loads(reply(half)[2])[1] == "/half"
        assert json.loads(reply(knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "\r\n"))[2])[1] == "/"      # 이제 문서도 앱의 것이다


def test_a_connection_past_the_limit_waits_in_the_queue_for_the_app(door, monkeypatch):
    monkeypatch.setattr(front_door, "_HOLD_LIMIT", 2)
    conns = [knock(door.port, f"GET /{n} HTTP/1.1\r\nHost: x\r\n\r\n") for n in range(4)]
    page = knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "\r\n")
    time.sleep(0.2)
    assert silent(page)
    with App(door):
        assert [json.loads(reply(conn)[2])[1] for conn in (*conns, page)] == ["/0", "/1", "/2", "/3", "/"]


@pytest.mark.parametrize("stop", ["shut", "failed app"])
def test_kept_connections_are_cut_when_no_app_comes(door, stop):
    conn = knock(door.port, "GET /api/x HTTP/1.1\r\n" + HOST + "\r\n")
    reply(knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "\r\n"))
    if stop == "shut":
        door.shut()
    else:
        with App(door, fails=True) as app:
            app.thread.join(20)
    try:
        assert conn.recv(1) == b""
    except ConnectionError:
        pass
    assert door.close() == []


def test_a_page_that_is_not_a_plain_file_is_left_to_the_app(door, dist):
    (dist / "index.html").unlink()
    (dist / "index.html").mkdir()
    page = knock(door.port, "GET / HTTP/1.1\r\n" + HOST + "\r\n")
    reply(knock(door.port, f"GET {front_door.STARTING} HTTP/1.1\r\n" + HOST + "\r\n"))
    assert silent(page)


def test_a_real_start_answers_the_page_first_and_the_app_answers_the_same_page(served, dist):
    proc = se.start({**served.env, "NABLA_UI_DIST": str(dist)}, served.logs, "inst-door")
    served.procs.append(proc)
    state, deadline = served.root / "server.json", time.monotonic() + se.READY_SEC
    while not state.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    port = json.loads(state.read_text(encoding="utf-8"))["port"]
    api = knock(port, "GET /api/auth/status HTTP/1.1\r\n" + HOST + "Authorization: " + se.AUTH_HEADERS["Authorization"] + "\r\n\r\n")
    early = reply(knock(port, "GET / HTTP/1.1\r\n" + HOST + "\r\n"))
    mark = json.loads(reply(knock(port, f"GET {front_door.STARTING} HTTP/1.1\r\n" + HOST + "\r\n"))[2])
    assert early[2] == PAGE and mark["starting"] is True and mark["instance"] == "inst-door"
    api.settimeout(se.READY_SEC)
    assert json.loads(reply(api)[2])["authenticated"] is True

    late = reply(knock(port, "GET / HTTP/1.1\r\n" + HOST + "\r\n"))
    own = lambda headers: {k: v for k, v in headers.items() if k not in ("date", "server", "connection")}      # noqa: E731
    assert early[0] == late[0] == 200 and early[2] == late[2] and own(early[1]) == own(late[1])
    ready = json.loads(reply(knock(port, f"GET {front_door.STARTING} HTTP/1.1\r\n" + HOST + "Connection: close\r\n\r\n"))[2])
    assert ready["instance"] == "inst-door" and ready["version"] == mark["version"] and "starting" not in ready
    assert se.close_and_wait(proc) == 0
