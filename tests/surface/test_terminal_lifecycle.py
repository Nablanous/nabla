"""터미널·run 의 수명 — 회수·종료·느린 뷰어(감사 S-13·S-15, D117).

- 살아 있는 터미널은 시간으로 닫지 않는다(D559) — 일이 끝난 세션은 맡은 쪽이 닫는다. 예전의 유휴 회수(감사 S-13)는 owner 결정으로 없앴다.
- 느린 뷰어의 큐가 넘치면 구독자만 조용히 버려져 화면이 멈춘 채 연결이 살아 있었다 → 복구 표지를 넣고, WS 는 연결과 키 입력과
  종료 표지를 유지한 채 최신 링버퍼를 `snapshot` 으로 보낸다(D451 — 1013 으로 닫으면 같은 출력 부하에 재접속이 끝나지 않았다).
- `close()` 는 terminate 뒤 최대 3초를 **호출 스레드에서** 잤다 — 정지 라우트·러너가 이벤트 루프에서 부르면 서버가 멈췄다.
- 서버의 정상 종료가 도는 run 을 멈추지도, 터미널을 거두지도 않았다.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time

import pytest
from starlette.testclient import TestClient

from backend import main as main_mod
from backend.terminal import session as term

WINDOWS = sys.platform == "win32"
SLEEP = ["cmd", "/c", "ping", "-n", "6", "127.0.0.1"] if WINDOWS else ["sh", "-c", "sleep 5"]


def _within(seconds: float, interact):
    """TestClient 의 `receive_json()` 은 제한 시간이 없다 — 서버가 기다리는 메시지를 안 보내는 회귀는 시험이 실패하는 대신 영원히 멈춘다.
    상호작용을 데몬 스레드에서 돌려 제한 시간 안에 못 끝나면 그 자리에서 실패시킨다."""
    box: dict = {}

    def run():
        try:
            box["value"] = interact()
        except BaseException as exc:  # noqa: BLE001 — 시험 스레드의 예외를 그대로 되던진다
            box["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        pytest.fail(f"the terminal stream did not deliver the expected events within {seconds:.0f}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def test_close_returns_at_once_and_the_session_is_dead():
    async def go():
        s = term.open_session(SLEEP)
        await asyncio.sleep(0.3)
        t0 = time.monotonic()
        term.registry.close(s.id)
        assert time.monotonic() - t0 < 1.0, "close 가 호출 스레드에서 기다렸다 — 루프에서 부르면 서버가 멈춘다"
        assert s.alive is False
    asyncio.run(go())


def test_close_run_takes_only_that_runs_sessions():
    async def go():
        a = term.open_session(SLEEP, run_id="r1", node_id="a")
        b = term.open_session(SLEEP, run_id="r2", node_id="b")
        try:
            assert term.registry.close_run("r1") == 1
            assert term.registry.get(a.id) is None and term.registry.get(b.id) is not None
        finally:
            term.registry.close_all()
    asyncio.run(go())


def test_a_slow_viewer_keeps_its_subscription_and_gets_a_recovery_marker():
    async def go():
        s = term.open_session(SLEEP)
        try:
            q = s.subscribe(maxsize=2)
            for i in range(5):
                s._emit(f"chunk-{i}")
            assert s.subscribers == 1, "구독을 끊으면 뷰어가 다시 붙어 같은 부하에 또 탈락한다"
            assert q.get_nowait() is term.OVERFLOW
            s._emit("latest")
            assert q.get_nowait() == "latest"
            s._emit_exit(0)
            assert q.get_nowait() is None
        finally:
            term.registry.close_all()
    asyncio.run(go())


def test_the_terminal_stream_resyncs_on_overflow_and_still_accepts_input(monkeypatch):
    s = term.open_session(SLEEP)
    real_subscribe = term.TerminalSession.subscribe

    def pre_overflowed(self, maxsize: int = 512):
        q = real_subscribe(self, 2)
        for i in range(10):
            self._emit(f"chunk-{i}\r\n")
        return q

    monkeypatch.setattr(term.TerminalSession, "subscribe", pre_overflowed)
    inputs = []
    monkeypatch.setattr(s, "write", inputs.append)

    def interact():
        with TestClient(main_mod.create_app()).websocket_connect(f"/api/terminals/{s.id}/stream") as ws:
            assert ws.receive_json()["event"] == "backlog"
            snapshot = ws.receive_json()
            assert snapshot["event"] == "snapshot" and "chunk-9" in snapshot["data"]
            ws.send_json({"event": "data", "data": "hello"})
            ws.send_json({"event": "resize", "cols": 90, "rows": 24})

    try:
        _within(15, interact)
        assert inputs == ["hello"]
    finally:
        term.registry.close_all()


def test_overflow_resync_preserves_a_queued_exit_and_the_final_buffer(monkeypatch):
    s = term.open_session(SLEEP)
    real_subscribe = term.TerminalSession.subscribe

    def ended(self, maxsize=512):
        self._emit("FINAL\r\n")
        q = real_subscribe(self, maxsize)
        q.put_nowait(term.OVERFLOW)
        q.put_nowait("duplicate")
        q.put_nowait(None)
        return q

    monkeypatch.setattr(term.TerminalSession, "subscribe", ended)

    def interact():
        with TestClient(main_mod.create_app()).websocket_connect(f"/api/terminals/{s.id}/stream") as ws:
            assert ws.receive_json()["event"] == "backlog"
            snapshot = ws.receive_json()
            assert snapshot["event"] == "snapshot" and "FINAL" in snapshot["data"]
            assert ws.receive_json()["event"] == "exit"

    try:
        _within(15, interact)
    finally:
        term.registry.close_all()


@pytest.mark.parametrize("overflow", [False, True])
def test_exit_only_resets_viewers_that_lost_queued_output(monkeypatch, overflow):
    """끝까지 따라잡은 뷰어는 `data` 와 `exit` 만 받는다 — 이미 맞는 화면을 지우고 스크롤백을 자르지 않는다."""
    s = term.open_session(SLEEP)
    s._deliver = lambda fn, arg: None      # 끝 표지를 넣는 것은 시험이다 - 앱에서는 출력을 다 읽은 뒤에만 서므로, 살아 있는 프로세스가 그 뒤에 찍는 줄은 넘기지 않는다
    real_subscribe = term.TerminalSession.subscribe

    def ended(self, maxsize=512):
        q = real_subscribe(self, 1 if overflow else maxsize)
        self._emit("FINAL\r\n")
        self._emit_exit(0)
        return q

    monkeypatch.setattr(term.TerminalSession, "subscribe", ended)

    def interact():
        with TestClient(main_mod.create_app()).websocket_connect(f"/api/terminals/{s.id}/stream") as ws:
            assert ws.receive_json()["event"] == "backlog"
            event = ws.receive_json()
            assert event["event"] == ("snapshot" if overflow else "data")
            assert "FINAL" in event["data"]
            assert ws.receive_json()["event"] == "exit"

    try:
        _within(15, interact)
    finally:
        term.registry.close_all()


class _FakeRunner:
    def __init__(self, handle):
        self.handle = handle
        self.stopped = False

    def request_stop(self):
        self.stopped = True
        self.handle.done.set()


def test_shutdown_stops_live_runs_and_closes_terminals():
    async def go():
        m = main_mod.RunManager(app=None)
        h = main_mod.RunHandle("r1")
        h.runner = _FakeRunner(h)
        m.handles["r1"] = h
        s = term.open_session(SLEEP)
        await main_mod._shutdown_runs_and_terminals(m, timeout=2)
        assert h.runner.stopped and h.done.is_set()
        assert term.registry.get(s.id) is None and s.alive is False
    asyncio.run(go())


def test_stop_approve_and_reject_run_on_the_event_loop():
    """정지·승인·반려 라우트는 러너의 asyncio 객체를 만지므로 루프 스레드(`async def`)에서 돈다."""
    import inspect

    app = main_mod.create_app()
    names = {"stop_run", "approve_node", "reject_node"}
    found = {}
    for r in app.router.routes:
        for sub in getattr(getattr(r, "original_router", None), "routes", []) or [r]:
            ep = getattr(sub, "endpoint", None)
            if ep is not None and ep.__name__ in names:
                found[ep.__name__] = inspect.iscoroutinefunction(ep)
    assert found == {n: True for n in names}, found


# ── 기본 cwd — 홈 밖 스크래치, 닫히면 지운다(어댑터 감사 인계) ─────────────────────────
def _gone(path, seconds=8.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not path.exists():
            return True
        time.sleep(0.05)
    return not path.exists()


def test_a_default_terminal_cwd_is_scratch_outside_home_and_goes_on_close():
    """예전 기본값 `tempfile.mkdtemp` 는 Windows 에서 `%TEMP%`(홈 안)였고 지우지 않아 `nabla-term-*` 가 2,242개 쌓였다."""
    from pathlib import Path

    from backend import hostpath

    async def go():
        s = term.open_session(SLEEP)
        cwd = s.cwd.resolve()
        try:
            assert cwd.is_dir()
            assert Path(hostpath.scratch_root()).resolve() in cwd.parents
            assert Path.home().resolve() not in cwd.parents, "홈 트리 안 cwd — 조상 CLAUDE.md 가 딸려 온다(불변식 7)"
        finally:
            term.registry.close(s.id)
        return cwd

    cwd = asyncio.run(go())
    assert _gone(cwd), "닫힌 세션의 스크래치 cwd 가 남았다"


def test_a_session_that_exits_by_itself_loses_its_scratch_when_reaped():
    quick = ["cmd", "/c", "exit", "0"] if WINDOWS else ["sh", "-c", "exit 0"]

    async def go():
        s = term.open_session(quick)
        cwd = s.cwd.resolve()
        deadline = time.monotonic() + 10
        while s.alive and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert not s.alive
        assert term.registry.reap_dead() >= 1
        return cwd

    cwd = asyncio.run(go())
    assert _gone(cwd)


def test_a_cwd_the_caller_gave_is_never_removed(tmp_path):
    mine = tmp_path / "mine"

    async def go():
        s = term.open_session(SLEEP, cwd=mine)
        s.close(wait=True)
        term.registry.reap_dead()

    asyncio.run(go())
    assert mine.is_dir(), "호출자가 준 cwd(사용자 폴더·러너 스크래치)를 지웠다"


def test_cleanup_only_removes_a_direct_terminal_scratch_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(term.hostpath, "scratch_root", lambda: tmp_path)
    mine = tmp_path / "nabla-term-1234abcd"
    other = tmp_path / "other"
    nested = other / mine.name
    nested.mkdir(parents=True)
    mine.mkdir()
    term._remove_scratch(other)
    term._remove_scratch(nested)
    term._remove_scratch(mine)
    assert nested.is_dir() and not mine.exists()
