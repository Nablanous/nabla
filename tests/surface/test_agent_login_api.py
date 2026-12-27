"""앱 안 로그인 터미널 라우트(D474) — 인증·Host·Origin·직접 로컬 UI, 로컬 UI 한정 세션, 입력 비기록, 수명.

가짜 로그인 CLI 는 **실제 PTY 자식**(파이썬)이다. 실제 `agent_login.plan` 을 지나되 고정 표(`LOGIN_COMMANDS`)만 시험용으로 바꿔 끼운다 — 벤더 CLI·자격·
네트워크는 열리지 않는다. 세션은 이벤트 루프를 잡으므로 HTTP 와 WS 가 같은 루프를 쓰게 `with TestClient(...)` 로 연다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import agent_login, hostpath, roster
from backend.main import create_app
from backend.terminal import session as term

URL = "/api/registry/roster/test-agent/login"
ORIGIN = "http://localhost:5173"
HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
WS_HEADERS = {"origin": ORIGIN, "sec-fetch-site": "same-origin"}
SECRET = "hunter2-NOT-A-REAL-SECRET-7f3a91"

# 시험이 영원히 멈추지 않게 모든 가짜 자식에 안전 타이머를 건다(daemon — 먼저 끝나면 기다리지 않는다).
_WATCHDOG = "import os, threading\n_t = threading.Timer(20, lambda: os._exit(9)); _t.daemon = True; _t.start()\n"
# 키를 에코 없이 읽고 값은 출력에 되비치지 않는다 — 벤더 CLI 의 비밀번호 칸과 같은 모양.
ASK = _WATCHDOG + (
    "import getpass, sys\n"
    "print('Add credential', flush=True)\n"
    "secret = getpass.getpass('API key: ')\n"
    "print('stored' if secret else 'empty', flush=True)\n"
    "sys.exit(0 if secret else 3)\n")
# 읽은 줄을 그대로 출력한다 — 민감한 값을 되비치는 CLI 라는 최악의 모양. 닫을 때 화면 조각이 비워지는지 잰다.
ECHOES = _WATCHDOG + (
    "print('type something', flush=True)\n"
    "line = input()\n"
    "print('got:' + line, flush=True)\n")
QUICK = _WATCHDOG + "print('boom', flush=True)\n"
HANG = _WATCHDOG + "import time\nprint('waiting', flush=True)\ntime.sleep(25)\n"
# 한 줄을 읽어 되비치고 계속 사는 자식 - 닫는 순간 읽기 스레드가 에코 조각을 이벤트 루프에 예약해 두었는지 시험이 직접 본다.
RACE = _WATCHDOG + (
    "import time\n"
    "print('ready', flush=True)\n"
    "value = input()\n"
    "print('synthetic echoed input:' + value, flush=True)\n"
    "time.sleep(25)\n")


class _FakePty:
    """읽기 스레드 없는 가짜 PTY - 일반 터미널 하나를 대장에 꽂아 일괄 닫기가 닫는지만 본다(진짜 자식을 띄우지 않는다)."""

    def __init__(self):
        self.running = True

    def isalive(self):
        return self.running

    def terminate(self, force=False):
        self.running = False


def _fake_terminal(tmp_path):
    s = term.TerminalSession([sys.executable], cwd=tmp_path, env={})
    s._pty = _FakePty()
    return term.registry.add(s)


class World:
    def __init__(self, monkeypatch, tmp_path):
        self.mp, self.tmp = monkeypatch, tmp_path
        self.app = create_app()

    def child(self, code: str) -> None:
        """다음 로그인이 띄울 가짜 자식 — 고정 표의 한 칸을 시험용 argv 로 바꾼다. 그 밖의 `plan()` 은 실물이다."""
        self.mp.setattr(agent_login, "LOGIN_COMMANDS", {"claude": (("fakecli", "-I", "-c", code), "test")})

    def local(self, peer: str = "127.0.0.1", **kwargs) -> TestClient:
        return TestClient(self.app, base_url="http://localhost:8000", client=(peer, 50000), **kwargs)


@pytest.fixture
def world(monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(data))
    monkeypatch.setattr(roster, "get_agent",
                        lambda ident: {"id": ident, "name": "Test Agent", "runtime": "cli"} if ident in {"test-agent", "other-agent"} else None)
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "claude"})
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: sys.executable)
    w = World(monkeypatch, tmp_path)
    w.child(ASK)
    yield w
    term.registry.close_all()


def _next(ws, timeout: float = 25.0) -> dict:
    """WS 이벤트 하나 — 받는 쪽이 멈춰도 시험이 같이 멈추지 않게 시간 상한을 둔다."""
    box: dict = {}

    def pull():
        try:
            box["ev"] = ws.receive_json()
        except BaseException as exc:                      # noqa: BLE001 — 끊김도 시험이 읽는다
            box["err"] = exc

    t = threading.Thread(target=pull, daemon=True)
    t.start()
    t.join(timeout)
    assert "ev" in box, f"no terminal event within {timeout}s ({box.get('err')!r})"
    return box["ev"]


def _until(ws, pred, timeout: float = 25.0) -> tuple[str, dict]:
    """조건을 만족하는 이벤트가 올 때까지 읽고, 지금까지 받은 화면 글자와 그 이벤트를 낸다."""
    text, deadline = "", time.monotonic() + timeout
    while time.monotonic() < deadline:
        ev = _next(ws, timeout=max(1.0, deadline - time.monotonic()))
        if ev.get("event") in {"backlog", "data"}:
            text += ev.get("data") or ""
        if pred(ev, text):
            return text, ev
        if ev.get("event") == "exit":
            break
    return text, ev


def _ws_outcome(client, url: str, headers: dict) -> dict:
    """WS 를 열어 본 결과 — 핸드셰이크 거절(낯선 Origin 은 `accept()` 이전에 1008)이거나 첫 이벤트다."""
    from starlette.websockets import WebSocketDisconnect

    try:
        with client.websocket_connect(url, headers=headers) as ws:
            return _next(ws)
    except WebSocketDisconnect as exc:
        return {"refused": exc.code}


def _wait_dead(s, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while s.alive and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not s.alive, "the fake login child did not end"
    while s.exited_at is None and time.monotonic() < deadline:
        time.sleep(0.02)


def _open(c: TestClient, **body):
    r = c.post(URL, headers=HEADERS, json=body)
    assert r.status_code == 200, r.text
    return r.json(), term.registry.get(r.json()["id"])


# ── 열기 · 응답 모양 ──────────────────────────────────────────────────────────
def test_authenticated_local_login_opens_an_in_app_session_and_returns_its_info(world):
    with world.local() as c:
        body, s = _open(c, cols=90, rows=30)
    assert body["opened"] is True and body["alive"] is True
    assert body["login"] == "test-agent" and body["label"] == "Sign in · Test Agent"
    assert body["agent_id"] is None                           # 화면이 agent_id 로 폴백 매칭하지 못하게
    assert (body["cols"], body["rows"]) == (90, 30)
    assert "buffer" not in body and "screen" not in body      # 화면은 응답이 아니라 WS 로만 나간다
    assert s is not None and s.login == "test-agent"
    assert s.argv[-3:-1] == ["-I", "-c"] and s.argv[0] == sys.executable   # 고정 표의 argv 그대로


def test_body_may_only_resize_the_window(world):
    """본문의 명령·환경·argv 는 읽지 않는다 — 크기만. 엉뚱한 크기는 기본값으로 떨어진다."""
    with world.local() as c:
        body, s = _open(c, command="ignored & malicious", env={"X": "1"}, argv=["rm", "-rf", "/"], cols="abc", rows=-3)
        assert (body["cols"], body["rows"]) == (term.DEFAULT_COLS, term.DEFAULT_ROWS)
        assert s.argv[0] == sys.executable and "malicious" not in " ".join(s.argv)
        assert "X" not in s.env or s.env["X"] != "1"
        r = c.post("/api/registry/roster/other-agent/login", headers=HEADERS)         # 본문이 아예 없어도 된다
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("peer, headers", [
    ("192.0.2.1", HEADERS),
    ("127.0.0.1", {**HEADERS, "Origin": "https://evil.example"}),
    ("127.0.0.1", {**HEADERS, "Host": "evil.example"}),
    ("127.0.0.1", {**HEADERS, "X-Forwarded-For": "127.0.0.1"}),
    ("127.0.0.1", {**HEADERS, "Tailscale-User-Login": "someone@example.com"}),
    ("127.0.0.1", {**HEADERS, "Sec-Fetch-Site": "cross-site"}),
    ("127.0.0.1", {}),
])
def test_remote_and_cross_origin_requests_cannot_open_a_login(world, peer, headers):
    r = world.local(peer).post(URL, headers=headers)
    assert r.status_code == 403, r.text
    assert term.registry.list(include_login=True) == []


@pytest.mark.no_api_auth
def test_login_requires_authentication(world):
    r = world.local().post(URL, headers=HEADERS)
    assert r.status_code == 401
    assert term.registry.list(include_login=True) == []


def test_tailnet_identity_never_opens_a_login(world, monkeypatch):
    """opt-in tailnet 신뢰(D180)는 토큰 수준 인증이지만 로그인 터미널의 문은 직접 로컬 연결만 연다."""
    monkeypatch.setenv("NABLA_TRUST_TAILSCALE", "1")
    tail = {"Authorization": "", "Tailscale-User-Login": "me@example.com", "X-Forwarded-For": "100.64.1.2"}
    r = world.local().post(URL, headers={**HEADERS, **tail})
    assert r.status_code == 403
    assert term.registry.list(include_login=True) == []


def test_errors_do_not_echo_exception_details(world, monkeypatch):
    def fail(argv, **kwargs):
        raise OSError("private OS details")

    monkeypatch.setattr(term, "open_session", fail)
    with world.local() as c:
        response = c.post(URL, headers=HEADERS)
        missing = c.post("/api/registry/roster/missing/login", headers=HEADERS)
        monkeypatch.setattr(term, "open_session", lambda argv, **kw: (_ for _ in ()).throw(term.SessionError("private pty details")))
        refused = c.post(URL, headers=HEADERS)
    assert response.status_code == 503 and "private" not in response.text
    assert refused.status_code == 503 and "private" not in refused.text
    assert missing.status_code == 404


def test_unsupported_agent_is_a_400_with_the_fixed_message(world, monkeypatch):
    monkeypatch.setattr(agent_login, "WINDOWS", False)
    with world.local() as c:
        r = c.post(URL, headers=HEADERS)
    assert r.status_code == 400 and "No documented local login command" in r.json()["detail"]
    assert term.registry.list(include_login=True) == []


def test_login_is_refused_while_the_server_logs_websocket_frames(world):
    """`uvicorn.error` 가 DEBUG 이하면 WS 라이브러리가 프레임(키 입력)을 로그에 남긴다 — 그때는 터미널을 열지 않는다."""
    log = logging.getLogger("uvicorn.error")
    before = log.level
    log.setLevel(logging.DEBUG)
    try:
        with world.local() as c:
            r = c.post(URL, headers=HEADERS)
    finally:
        log.setLevel(before)
    assert r.status_code == 400 and "debug level" in r.json()["detail"]
    assert term.registry.list(include_login=True) == []


def test_a_second_login_for_the_same_agent_replaces_the_first(world):
    world.child(HANG)
    with world.local() as c:
        first_body, first = _open(c)
        other = c.post("/api/registry/roster/other-agent/login", headers=HEADERS).json()
        second_body, second = _open(c)
        assert first_body["id"] != second_body["id"]
        _wait_dead(first)
        assert term.registry.get(first.id) is None and not first.alive       # 낡은 세션은 닫혔다
        assert term.registry.get(second.id) is second and second.alive
        assert term.registry.get(other["id"]) is not None                     # 다른 에이전트의 로그인은 그대로


# ── 로컬 UI 한정 ──────────────────────────────────────────────────────────────
def _denied_clients(world, monkeypatch, *, reads: bool):
    """로그인 세션을 볼 수 없는 호출자들 — 기계 토큰을 들고 있어도 로컬 UI 가 아니면 없는 세션이다.

    Origin 없는 호출(`no origin`)은 **읽기에서는 로컬이다** — 루프백의 토큰 보유자(재시작 스크립트 · 데스크톱 셸의 점검)는 `local_ui_verdict` 가
    GET 에 Origin 을 요구하지 않으므로 통과하고, 그래야 업데이트 · 재시작이 열린 로그인을 "열린 터미널" 로 센다. 상태를 바꾸는 DELETE · POST 와
    WS 는 Origin 이 필수라 거절된다."""
    monkeypatch.setenv("NABLA_TRUST_TAILSCALE", "1")
    out = {
        "lan peer": (world.local("192.0.2.1"), {"Origin": ORIGIN}),
        "forwarded": (world.local(), {"Origin": ORIGIN, "X-Forwarded-For": "192.0.2.9"}),
        "tailnet": (world.local(), {"Authorization": "", "Origin": ORIGIN, "Tailscale-User-Login": "me@example.com",
                                    "X-Forwarded-For": "100.64.1.2"}),
        "foreign origin": (world.local(), {"Origin": "https://evil.example"}),
    }
    if not reads:
        out["no origin"] = (world.local(), {})
    return out


def test_login_sessions_are_invisible_and_unreachable_to_everyone_but_the_local_ui(world, monkeypatch):
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        sid = body["id"]
        missing = c.get("/api/terminals/nope", headers=HEADERS)
        assert missing.status_code == 404

        # 로컬 UI 는 목록에서 보고, 상태를 읽고(화면 없이), 닫을 수 있다.
        assert sid in [t["id"] for t in c.get("/api/terminals", headers=HEADERS).json()["terminals"]]
        for q in ("", "?screen=true"):
            got = c.get(f"/api/terminals/{sid}{q}", headers=HEADERS)
            assert got.status_code == 200 and got.json()["login"] == "test-agent"
            assert "buffer" not in got.json() and "screen" not in got.json()

        for name, (client, hdr) in _denied_clients(world, monkeypatch, reads=True).items():
            ctx = f"[{name}]"
            listed = client.get("/api/terminals", headers=hdr)
            # 낯선 Origin 은 미들웨어(BrowserGuard)가 먼저 403 으로 막는다 — 그 밖에는 라우트가 목록에서 뺀다.
            assert listed.status_code == 403 or sid not in [t["id"] for t in listed.json()["terminals"]], ctx
            got = client.get(f"/api/terminals/{sid}", headers=hdr)
            assert got.status_code in {403, 404} and sid not in got.text, ctx
            if got.status_code == 404:
                assert got.json() == missing.json(), ctx                                   # 없는 세션과 같은 답
        for name, (client, hdr) in _denied_clients(world, monkeypatch, reads=False).items():
            ctx = f"[{name}]"
            assert client.delete(f"/api/terminals/{sid}", headers=hdr).status_code in {403, 404}, ctx
            assert client.post(f"/api/terminals/{sid}/turn", headers=hdr, json={"state": "start"}).status_code in {401, 403, 404}, ctx
            assert term.registry.get(sid) is s and s.alive, f"{ctx} reached the session"

        # 닫기는 로컬 UI 만 — 프로세스가 끝나고 화면 조각이 비워진다.
        assert c.delete(f"/api/terminals/{sid}", headers=HEADERS).status_code == 200
    _wait_dead(s)
    assert term.registry.get(sid) is None and s.buffer() == ""


def test_the_terminal_stream_is_local_ui_only(world, monkeypatch):
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        url = f"ws://localhost:8000/api/terminals/{body['id']}/stream"
        with c.websocket_connect(url, headers=WS_HEADERS) as ws:
            first = _next(ws)
            assert first["event"] == "backlog" and first["info"]["login"] == "test-agent"
            text, _ = _until(ws, lambda ev, t: "waiting" in t)
            assert "waiting" in (first["data"] + text)
        for name, (client, hdr) in _denied_clients(world, monkeypatch, reads=False).items():
            ws_hdr = {k.lower(): v for k, v in hdr.items()}
            outcome = _ws_outcome(client, url, ws_hdr)
            # 화면(backlog)은 어느 경우에도 받지 못한다 — 없는 세션과 같은 오류이거나 핸드셰이크가 거절된다.
            assert outcome in ({"event": "error", "message": "Terminal not found"}, {"refused": 1008}), (name, outcome)
        assert term.registry.get(body["id"]) is s and s.alive


# ── 자격 안전: 입력은 어디에도 남지 않는다 ─────────────────────────────────────────
def _files_containing(roots: list[Path], needle: str) -> list[str]:
    raw = [needle.encode("utf-8"), needle.encode("utf-16-le")]
    hits = []
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file():
                try:
                    data = p.read_bytes()
                except OSError:
                    continue
                if any(r in data for r in raw):
                    hits.append(str(p))
    return hits


def test_typed_input_is_never_persisted_logged_or_returned(world, caplog):
    from backend import audit

    # 루트 로거를 DEBUG 로 열어 모든 로거의 기록을 잡되, 가드가 읽는 `uvicorn.error` 만 INFO 로 고정해 로그인이 거절되지 않게 한다.
    uv = logging.getLogger("uvicorn.error")
    before = uv.level
    uv.setLevel(logging.INFO)
    caplog.set_level(logging.DEBUG)
    try:
        with world.local() as c:
            body, s = _open(c)
            sid = body["id"]
            screen = ""
            with c.websocket_connect(f"ws://localhost:8000/api/terminals/{sid}/stream", headers=WS_HEADERS) as ws:
                backlog = _next(ws)
                screen += backlog["data"]
                text, _ = _until(ws, lambda ev, t: "API key" in (screen + t))
                screen += text
                ws.send_json({"event": "data", "data": SECRET + "\r"})
                text, last = _until(ws, lambda ev, t: ev.get("event") == "exit")
                screen += text
                assert last["event"] == "exit"
                # 종료 뒤에도 GET 은 상태만 — 화면도 입력도 없다.
                after = c.get(f"/api/terminals/{sid}?screen=true", headers=HEADERS)
                assert after.status_code == 200 and "buffer" not in after.json()
                assert SECRET not in after.text
            assert "stored" in screen and SECRET not in screen               # 에코 없는 칸 — 값은 화면에도 안 나왔다
            assert SECRET not in s.buffer()
            listing = c.get("/api/terminals", headers=HEADERS)
            assert SECRET not in listing.text
    finally:
        uv.setLevel(before)
    audit.flush()
    assert SECRET not in caplog.text
    assert not [r for r in caplog.records if SECRET in r.getMessage()]
    roots = [world.tmp, Path(hostpath.scratch_root())]
    assert _files_containing(roots, SECRET) == []                              # 데이터 뿌리 · 감사 · 임시 폴더 어디에도 없다


def test_a_closed_session_frees_its_screen_pieces(world):
    """CLI 가 민감한 값을 되비치는 최악의 경우에도, 닫는 순간 서버 메모리의 화면 조각이 비워진다."""
    world.child(ECHOES)
    with world.local() as c:
        body, s = _open(c)
        sid = body["id"]
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{sid}/stream", headers=WS_HEADERS) as ws:
            _next(ws)
            _until(ws, lambda ev, t: "type something" in t)
            ws.send_json({"event": "data", "data": SECRET + "\r"})
            _until(ws, lambda ev, t: "got:" + SECRET in t)
            assert SECRET in s.buffer()                                        # 시험이 의미 있으려면 정말 버퍼에 있어야 한다
        assert c.delete(f"/api/terminals/{sid}", headers=HEADERS).status_code == 200
    assert s.buffer() == "" and term.registry.get(sid) is None


# ── 수명: 끝난 것 · 뷰어가 사라진 것 ───────────────────────────────────────────────
def test_an_ended_login_is_kept_briefly_for_a_late_viewer_then_freed(world):
    world.child(QUICK)
    with world.local() as c:
        body, s = _open(c)
        _wait_dead(s)
        assert term.registry.reap_dead() == 0 and term.registry.get(s.id) is s    # 일반 회수는 로그인 세션을 거두지 않는다
        listed = c.get("/api/terminals", headers=HEADERS).json()["terminals"]
        assert s.id not in [t["id"] for t in listed]                              # 끝난 것은 "열린 터미널" 로 세지 않는다
        assert c.get(f"/api/terminals/{s.id}", headers=HEADERS).json()["alive"] is False

        # 끝난 직후에 붙는 뒤늦은 뷰어도 출력과 끝 표지를 본다.
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{s.id}/stream", headers=WS_HEADERS) as ws:
            first = _next(ws)
            assert first["event"] == "backlog" and "boom" in first["data"]
            assert _next(ws)["event"] == "exit"

        assert term.registry.reap_login(now=s.exited_at + term.LOGIN_EXIT_KEEP - 1) == 0
        assert s.buffer() != ""
        assert term.registry.reap_login(now=s.exited_at + term.LOGIN_EXIT_KEEP) == 1
        assert term.registry.get(s.id) is None and s.buffer() == ""


def test_an_ended_login_reports_its_exit_code(world):
    """창이 성공 · 실패를 보일 수 있게 — 읽기가 끝난 직후엔 프로세스가 아직 끝나는 중이라 코드를 바로 읽으면 늘 None 이었다."""
    world.child(_WATCHDOG + "import sys\nprint('nope', flush=True)\nsys.exit(3)\n")
    with world.local() as c:
        body, s = _open(c)
        _wait_dead(s)
        assert s.exit_note == "Ended with an error" and s.exitstatus == 3
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{s.id}/stream", headers=WS_HEADERS) as ws:
            first = _next(ws)
            assert first["event"] == "backlog" and first["info"]["exit_note"] == "Ended with an error" and first["info"]["exit_code"] == 3
            ended = _next(ws)
            assert ended["event"] == "exit" and ended["info"]["exit_note"] == "Ended with an error" and ended["info"]["exit_code"] == 3


def test_an_end_that_lands_right_after_subscribing_still_reaches_the_viewer_through_the_queue(world, monkeypatch):
    """`ended` 는 "구독하기 **전에** 이미 끝났는가" 를 묻는다. 구독한 뒤에 끼어든 끝 표지는 큐가 받아 `data` 다음에 `exit` 로 나간다 - 구독 **뒤**에 읽으면 그것을
    "이미 끝났다" 로 읽어 큐의 마지막 조각을 건너뛴다(PR #133 의 스냅샷 시험이 `subscribe()` 안에서 조각과 끝 표지를 넣어 두 PR 을 합친 트리에서 드러났다)."""
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        real_subscribe = term.TerminalSession.subscribe

        def subscribe_then_end(self, maxsize=512):
            q = real_subscribe(self, maxsize)
            self._emit("FINAL\r\n")
            self._emit_exit(0)
            return q

        monkeypatch.setattr(term.TerminalSession, "subscribe", subscribe_then_end)
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{s.id}/stream", headers=WS_HEADERS) as ws:
            assert _next(ws)["event"] == "backlog"
            data = _next(ws)
            assert data["event"] == "data" and "FINAL" in data["data"]
            assert _next(ws)["event"] == "exit"


def test_a_login_with_no_viewer_is_ended_but_one_being_watched_is_not(world):
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        ttl = term.LOGIN_DETACH_TTL
        assert term.registry.reap_login(now=s.detached_at + ttl - 1) == 0          # 방금 떠서 아직 기한 안이다
        q = s.subscribe()                                                          # 보는 사람이 있다
        assert term.registry.reap_login(now=s.detached_at + ttl * 100) == 0
        s.unsubscribe(q)                                                           # 떠났다 — 이때부터 다시 잰다
        assert term.registry.reap_login(now=s.detached_at + ttl - 1) == 0
        assert term.registry.reap_login(now=s.detached_at + ttl) == 1
    _wait_dead(s)
    assert term.registry.get(s.id) is None and s.buffer() == ""


def test_a_login_with_no_viewer_is_still_collected(world, monkeypatch):
    """일반 터미널은 시간으로 닫히지 않지만(D559) 로그인 세션은 그대로 거둔다 — 보는 사람 없는 로그인 창은 뜻이 없다(D474)."""
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        assert term.registry.reap_login(now=s.detached_at + term.LOGIN_DETACH_TTL) == 1


def test_close_all_by_agent_does_not_depend_on_the_login_marker(world):
    """로그인 세션은 `agent_id` 가 비어 있다 — 에이전트 단위 전량 회수가 모르고 건드리지 않는다(화면의 폴백 매칭과 같은 이유)."""
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        assert term.registry.close_all(agent_id="test-agent") == 0
        assert term.registry.get(s.id) is s
        assert term.registry.close_login("test-agent") == 1


# ── 일괄 닫기도 같은 문이다 (리뷰 P0) ──────────────────────────────────────────────
def test_bulk_close_neither_closes_nor_counts_a_login_for_anyone_but_the_local_ui(world, monkeypatch):
    """`POST /api/terminals/close-all` 이 로그인 세션의 문을 우회하면, 개별 GET · DELETE 에서 404 를 받는 호출자가 일괄 닫기로 로그인을 끊고 수로 존재를 안다."""
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        for name, (client, hdr) in _denied_clients(world, monkeypatch, reads=False).items():
            ctx = f"[{name}]"
            plain = _fake_terminal(world.tmp)                                 # 일반 터미널은 이 호출자도 닫을 수 있다
            r = client.post("/api/terminals/close-all", headers=hdr, json={})
            assert r.status_code in {200, 403}, ctx                          # 낯선 Origin 은 미들웨어(BrowserGuard)가 먼저 막는다
            if r.status_code == 200:
                assert r.json() == {"closed": 1}, f"{ctx} {r.text}"          # 일반 터미널 하나뿐 - 로그인 세션은 수에도 들지 않는다
                assert plain._closed, ctx
            term.registry.close(plain.id)
            assert term.registry.get(s.id) is s and s.alive and not s._closed, f"{ctx} reached the login session"

        # 에이전트 단위 요청도 마찬가지다 - 로그인 세션은 agent_id 가 비어 있다
        r = c.post("/api/terminals/close-all", headers=HEADERS, json={"agent_id": "test-agent"})
        assert r.status_code == 200 and r.json() == {"closed": 0} and s.alive

        # 로컬 UI 는 일괄로도 닫을 수 있다 - 수에도 든다
        plain = _fake_terminal(world.tmp)
        r = c.post("/api/terminals/close-all", headers=HEADERS, json={})
        assert r.status_code == 200 and r.json() == {"closed": 2}
        assert plain._closed and term.registry.get(s.id) is None
    _wait_dead(s)
    assert s.buffer() == ""


def test_the_restart_script_style_call_sees_a_login_but_cannot_bulk_close_it(world):
    """`restart-services.ps1`: 루프백 토큰, Origin 없음. GET 목록에는 로그인이 보여 `-Force` 없이는 재시작이 먼저 멈추고, `-Force` 의 POST close-all 은 일반
    터미널만 닫는다(Origin 없는 POST 는 로컬 UI 가 아니다) - 그 직후 서버를 죽이면 kill-on-close Job(D117)이 로그인 자식도 함께 거둔다."""
    world.child(HANG)
    with world.local() as c:
        body, s = _open(c)
        script = world.local()                                                # Authorization 만 있고 Origin 이 없다
        listed = script.get("/api/terminals").json()["terminals"]
        assert [t["id"] for t in listed if t["alive"]] == [s.id]              # 스크립트는 이것을 "열린 터미널" 로 센다
        plain = _fake_terminal(world.tmp)
        r = script.post("/api/terminals/close-all", json={})
        assert r.status_code == 200 and r.json() == {"closed": 1}
        assert plain._closed and term.registry.get(s.id) is s and s.alive


def test_output_the_reader_already_queued_cannot_refill_a_closed_logins_buffer(world):
    """리뷰가 실제 ConPTY 자식으로 재현한 경합 - 읽기 스레드가 에코를 이벤트 루프에 예약한 직후 닫으면, 예약된 콜백이 비운 링버퍼에 다시 채웠다."""
    async def go():
        s = term.open_session([sys.executable, "-I", "-c", RACE], label="race", login="fake-agent")
        try:
            for _ in range(500):
                if "ready" in s.buffer():
                    break
                await asyncio.sleep(0.01)
            assert "ready" in s.buffer(), "the fake child did not start"
            queued = threading.Event()
            deliver = s._deliver

            def watch(fn, arg):
                deliver(fn, arg)
                if isinstance(arg, str) and "synthetic echoed input:" in arg:
                    queued.set()

            s._deliver = watch
            s.write("review-value\r")
            # 이벤트 루프 스레드를 막고 기다린다 - 예약된 콜백은 이 스레드가 양보하기 전에는 돌지 못한다
            assert queued.wait(15), "the reader never queued the echoed value"
            s.close(wait=True)
            assert s.buffer() == ""
            await asyncio.sleep(0.4)                                           # 이제 예약된 콜백이 돈다
            assert s.buffer() == ""
            assert s._closed and s.exited_at is not None
        finally:
            term.registry.close(s.id)

    asyncio.run(go())


# ── 로그인 카드(D640): 승인 페이지는 로컬 UI 의 스트림으로만 · 어디에도 남지 않는다 ─────────────────────────────
# 가짜 CLI 는 승인 주소를 환경 변수에서 읽어 찍는다 - 주소를 argv 에 넣으면 세션 정보(`argv`)에 실려 "GET 에 없다" 를 잴 수 없다.
PAGE_STATE = "SYNTHETIC-STATE-5d1c0e"
PAGE = f"https://claude.com/cai/oauth/authorize?code=true&client_id=SYNTHETIC&response_type=code&state={PAGE_STATE}"
PASTED = "SYNTHETIC-PASTED-CODE-90ab17"
PRINTS_PAGE = _WATCHDOG + (
    "import os, sys\n"
    "print('Opening browser to sign in...', flush=True)\n"
    "print(\"If the browser didn't open, visit: \" + os.environ['FAKE_SIGN_IN_PAGE'], flush=True)\n"
    "code = input('Paste code here if prompted > ')\n"
    "print('Login successful.' if code else 'no code', flush=True)\n"
    "sys.exit(0 if code else 4)\n")


def _prompt_world(world, monkeypatch, page):
    monkeypatch.setenv("FAKE_SIGN_IN_PAGE", page)
    world.child(PRINTS_PAGE)


def test_the_sign_in_page_reaches_the_local_ui_stream_and_nowhere_else(world, monkeypatch, caplog):
    from backend import audit

    _prompt_world(world, monkeypatch, PAGE)
    uv = logging.getLogger("uvicorn.error")
    before = uv.level
    uv.setLevel(logging.INFO)
    caplog.set_level(logging.DEBUG)
    try:
        with world.local() as c:
            body, s = _open(c)
            assert body["sign_in"]["kind"] == "page" and ["claude.com", "/cai/oauth/authorize"] in body["sign_in"]["pages"]
            assert PAGE_STATE not in repr(body)
            sid = body["id"]
            url = f"ws://localhost:8000/api/terminals/{sid}/stream"
            with c.websocket_connect(url, headers=WS_HEADERS) as ws:
                _, ev = _until(ws, lambda ev, t: ev.get("event") == "auth_prompt" and ev.get("paste"))
                assert ev == {"event": "auth_prompt", "url": PAGE, "code": None, "paste": True, "rejected": False}
                # 다시 붙는 뷰어(카드를 닫았다 연 창 · Reconnect)도 backlog 바로 뒤에 같은 것을 받는다
                with c.websocket_connect(url, headers=WS_HEADERS) as late:
                    assert _next(late)["event"] == "backlog"
                    assert _next(late) == {"event": "auth_prompt", "url": PAGE, "code": None, "paste": True, "rejected": False}
                # 주소와 코드는 상태 · 목록 GET 에 없다
                for q in ("", "?screen=true"):
                    got = c.get(f"/api/terminals/{sid}{q}", headers=HEADERS)
                    assert got.status_code == 200 and PAGE_STATE not in got.text
                assert PAGE_STATE not in c.get("/api/terminals", headers=HEADERS).text
                # Paste code 칸이 보내는 길 - 기존 키 입력 프레임 그대로다
                ws.send_json({"event": "data", "data": PASTED + "\r"})
                text, last = _until(ws, lambda ev, t: ev.get("event") == "exit")
                assert last["event"] == "exit" and last["info"]["exit_code"] == 0 and "Login successful." in text
            _wait_dead(s)
            assert c.delete(f"/api/terminals/{sid}", headers=HEADERS).status_code == 200
        assert s.auth_prompt is None and s.buffer() == ""                          # 닫으면 버린다
    finally:
        uv.setLevel(before)
    audit.flush()
    for needle in (PAGE_STATE, PASTED):
        assert needle not in caplog.text
        assert _files_containing([world.tmp, Path(hostpath.scratch_root())], needle) == []


AGY_PAGE = "https://accounts.google.com/o/oauth2/auth?client_id=SYNTHETIC&response_type=code&state=SYNTHETIC-AGY-STATE"
ASKS_FIRST = _WATCHDOG + (
    "import os\n"
    "input('Select login method:\\n > 1. Google OAuth\\n   2. Use a Google Cloud project\\n')\n"
    "print('visit: ' + os.environ['FAKE_SIGN_IN_PAGE'], flush=True)\n"
    "input()\n"
    "print('Got an error: token exchange failed', flush=True)\n"
    "input()\n")


def test_a_login_that_asks_for_its_method_first_still_opens_its_page_and_reports_a_rejected_code(world, monkeypatch):
    monkeypatch.setenv("FAKE_SIGN_IN_PAGE", AGY_PAGE)
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "antigravity"})
    monkeypatch.setattr(agent_login, "LOGIN_COMMANDS", {"antigravity": (("fakecli", "-I", "-c", ASKS_FIRST), "test")})
    with world.local() as c:
        body, s = _open(c, cols=100, rows=18)
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{body['id']}/stream", headers=WS_HEADERS) as ws:
            _, asked = _until(ws, lambda ev, t: ev.get("event") == "auth_prompt")
            assert asked == {"event": "auth_prompt", "url": AGY_PAGE, "code": None, "paste": True, "rejected": False}
            ws.send_json({"event": "data", "data": PASTED + "\r"})
            _, refused = _until(ws, lambda ev, t: ev.get("event") == "auth_prompt")
            assert refused == {**asked, "rejected": True} and s.alive


def test_a_page_outside_the_vendor_list_never_reaches_the_card(world, monkeypatch):
    _prompt_world(world, monkeypatch, PAGE.replace("claude.com", "claude.com.evil.example"))
    with world.local() as c:
        body, s = _open(c)
        with c.websocket_connect(f"ws://localhost:8000/api/terminals/{body['id']}/stream", headers=WS_HEADERS) as ws:
            seen = []
            _until(ws, lambda ev, t: seen.append(ev.get("event")) or "Paste code here" in t)
            ws.send_json({"event": "data", "data": "x\r"})
            _until(ws, lambda ev, t: seen.append(ev.get("event")) or ev.get("event") == "exit")
        assert "auth_prompt" not in seen and s.auth_prompt is None


def test_a_menu_style_login_is_marked_so_the_card_opens_its_terminal(world, monkeypatch):
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "hermes"})
    monkeypatch.setattr(agent_login, "LOGIN_COMMANDS", {"hermes": (("fakecli", "-I", "-c", HANG), "test")})
    with world.local() as c:
        body, _ = _open(c)
    assert body["sign_in"] == {"kind": "menu", "pages": [], "code": False, "paste": False}


@pytest.mark.parametrize("kind", ["tailnet", "connection", "approval_key", "memory_key", "unknown", None])
def test_only_a_browser_session_or_the_machine_token_passes_the_login_door(kind):
    """로그인 세션의 문은 인증 종류를 따로 본다 — 실제 tailnet 요청은 전달 헤더가 붙어 `local_ui_verdict` 가 이미 거절하지만,
    그 판정이 느슨해져도 이 종류들이 문을 열지 못한다(방어 심층)."""
    from backend.terminal.api import login_denied

    def scope(auth):
        return {"type": "http", "method": "GET", "scheme": "http", "server": ("localhost", 8000), "client": ("127.0.0.1", 50000),
                "headers": [(b"host", b"localhost:8000")], "state": {"nabla_auth": auth}}

    headers = {"host": "localhost:8000"}
    assert login_denied(scope({"kind": kind} if kind else None), headers) == "Local browser required"
    for ok in ("session", "token"):
        assert login_denied(scope({"kind": ok}), headers) is None


# ── 앱 안 Sign out - 로그인 창의 문에 브라우저 세션만 더한다 ─────────────────────────────
LOGOUT = "/api/registry/roster/test-agent/logout"


@pytest.fixture
def ran(monkeypatch):
    """로그아웃이 돌린 명령 - 실제 CLI 는 띄우지 않는다. 시험이 `code` 를 바꿔 실패한 로그아웃을 흉내 낸다."""
    import types

    from backend.executor.adapters import cli_common

    calls = {"runs": [], "code": 0}
    monkeypatch.setattr(cli_common, "run_sync", lambda argv, **kw: calls["runs"].append((argv, kw)) or types.SimpleNamespace(returncode=calls["code"]))
    return calls


@pytest.mark.human_api
def test_a_browser_session_signs_the_agent_out_with_the_fixed_argv(world, ran):
    with world.local() as c:
        r = c.post(LOGOUT, headers=HEADERS, json={"command": "ignored & malicious", "env": {"X": "1"}})
        assert r.status_code == 200, r.text
        assert r.json() == {"signed_out": True, "agent_id": "test-agent"}
        assert c.get("/api/registry/roster/test-agent/status", params={"fresh": "true"}).json()["logout_available"] is True
    (argv, kw), = ran["runs"]
    assert argv == [sys.executable, "auth", "logout"] and kw["cwd"] == Path.home() and "X" not in kw["env"]


@pytest.mark.human_api
def test_a_failed_sign_out_is_a_400_and_an_unknown_agent_is_a_404(world, ran, caplog):
    ran["code"] = 3
    with caplog.at_level("WARNING", logger="nabla.agent_logout"), world.local() as c:
        r = c.post(LOGOUT, headers=HEADERS)
        assert r.status_code == 400
        assert r.json()["detail"] == "Could not sign out. Try again."
        assert "exit code" not in r.json()["detail"].lower()
        assert "exit_code=3" in caplog.text
        assert c.post("/api/registry/roster/nobody/logout", headers=HEADERS).status_code == 404


def test_the_machine_token_cannot_sign_an_agent_out(world, ran):
    """로그인 창은 루프백의 기계 토큰도 받지만 로그아웃은 브라우저 세션만이다 - 에이전트가 토큰으로 제 계정을 로그아웃시키지 못하게."""
    r = world.local().post(LOGOUT, headers=HEADERS)
    assert r.status_code == 403 and r.json().get("needs") == "session"
    assert ran["runs"] == []


@pytest.mark.human_api
@pytest.mark.parametrize("peer, headers", [
    ("192.0.2.1", HEADERS),
    ("127.0.0.1", {**HEADERS, "Origin": "https://evil.example"}),
    ("127.0.0.1", {**HEADERS, "X-Forwarded-For": "127.0.0.1"}),
    ("127.0.0.1", {**HEADERS, "Tailscale-User-Login": "someone@example.com"}),
    ("127.0.0.1", {**HEADERS, "Sec-Fetch-Site": "cross-site"}),
])
def test_remote_and_cross_origin_requests_cannot_sign_an_agent_out(world, ran, peer, headers):
    r = world.local(peer).post(LOGOUT, headers=headers)
    assert r.status_code == 403, r.text
    assert ran["runs"] == []
