"""사람 입력과 xterm 자동 응답을 같은 WebSocket 경로에서 가른다(WL1)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend.main import create_app
from backend.executor.sessions import PtySession

from _m2_helpers import make_runner, node, team
from _session_cleanup_helpers import memory_terminal, terminal_registry  # noqa: F401
from tests.surface.test_terminal_lifecycle import _within


ROOT = Path(__file__).parents[2]


def _fixture():
    return json.loads((ROOT / "tests" / "fixtures" / "xterm_replies.json").read_text(encoding="utf-8"))


def _write_through_ws(session, messages, monkeypatch):
    writes = []
    real_write = session.write

    def write(text):
        writes.append((text, session.held))
        written = real_write(text)
        written.add_done_callback(lambda _done: session._emit("ack"))   # 답은 프로그램이 입력을 받은 뒤에 온다
        return written

    monkeypatch.setattr(session, "write", write)

    def interact():
        with TestClient(create_app()).websocket_connect(f"/api/terminals/{session.id}/stream") as ws:
            assert ws.receive_json()["event"] == "backlog"
            for message in messages:
                ws.send_json(message)
                if message["event"] == "data":
                    assert ws.receive_json() == {"event": "data", "data": "ack"}

    _within(10, interact)
    return writes


def test_reply_fixture_is_pinned_to_the_installed_xterm_version():
    fixture = _fixture()
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    assert fixture["xterm_version"] == lock["packages"]["node_modules/@xterm/xterm"]["version"]
    assert fixture["cases"] and all("query" in case and "reply" in case for case in fixture["cases"])


def test_every_actual_xterm_reply_passes_without_holding_a_run_session(tmp_path, terminal_registry, monkeypatch):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    cases = _fixture()["cases"]
    replies = [case["reply"] for case in cases if case["reply"]]
    writes = _write_through_ws(session, [{"event": "data", "data": reply} for reply in replies], monkeypatch)
    assert [text for text, _held in writes] == replies
    assert not session.held and not any(held for _text, held in writes)


@pytest.mark.parametrize("text", [
    "a", "한글 확정", "🙂", "paste\nseveral lines", "\x1b[200~paste\x1b[201~",
    "\x1b[<0;12;4M", "\x1b[M !!", "\x1b[A", "\x03",
    "\x1b[12;40Rtrailing", "prefix\x1b[?1;2c", "\x1b[", "\x1b[4;600;800t",
])
def test_non_reply_data_holds_before_the_pty_receives_it(tmp_path, terminal_registry, monkeypatch, text):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    assert _write_through_ws(session, [{"event": "data", "data": text}], monkeypatch) == [(text, True)]
    assert session.held and session._pty.inputs == [text]


@pytest.mark.parametrize("body, expected", [({"text": "hello"}, "hello"), ({"keys": ["ctrl-c"]}, "\x03")])
def test_http_human_input_holds_a_run_terminal_before_writing(tmp_path, terminal_registry, monkeypatch, body, expected):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    writes = []
    real_write = session.write

    def write(text):
        writes.append((text, session.held))
        return real_write(text)

    monkeypatch.setattr(session, "write", write)
    with TestClient(create_app()) as client:
        response = client.post(f"/api/terminals/{session.id}/input", json=body)
    assert response.status_code == 200, response.text
    assert writes == [(expected, True)] and session._pty.inputs == [expected]


def test_http_connection_input_does_not_mark_a_terminal_as_human_held(tmp_path, terminal_registry, monkeypatch):
    from backend import tasks

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    tasks.put_connection("conn", {"kind": "local", "service": "claude", "can": {"terminal": True}})
    session = memory_terminal(tmp_path, terminal_registry, opened_by="conn")
    with TestClient(create_app()) as client:
        response = client.post(f"/api/terminals/{session.id}/input", params={"connection": "conn"}, json={"text": "hello"})
    assert response.status_code == 200, response.text
    assert session._pty.inputs == ["hello"] and not session.held


def test_hold_precedes_an_ambiguous_shift_f3_reply_shaped_key(tmp_path, terminal_registry, monkeypatch):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    text = "\x1b[1;2R"
    writes = _write_through_ws(session, [{"event": "hold"}, {"event": "data", "data": text}], monkeypatch)
    assert writes == [(text, True)] and session.held


def test_empty_data_does_not_hold_a_terminal(tmp_path, terminal_registry, monkeypatch):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    observed = []
    real_resize = session.resize

    def resized(cols, rows):
        real_resize(cols, rows)
        observed.append(session.held)
        session._emit("resized")

    monkeypatch.setattr(session, "resize", resized)

    def interact():
        with TestClient(create_app()).websocket_connect(f"/api/terminals/{session.id}/stream") as ws:
            assert ws.receive_json()["event"] == "backlog"
            ws.send_json({"event": "data", "data": ""})
            ws.send_json({"event": "resize", "cols": 90, "rows": 24})
            assert ws.receive_json()["data"] == "resized"

    _within(10, interact)
    assert observed == [False] and session._pty.inputs == [""]


@pytest.mark.parametrize("messages", [[{"event": "hold"}, {"event": "data", "data": "\x1b[1;2R"}],
                                      [{"event": "data", "data": "한글"}],
                                      [{"event": "data", "data": "\x1b[<0;12;4M"}]])
def test_ws_human_marker_prevents_the_finished_callback_from_closing_the_session(tmp_path, terminal_registry, monkeypatch, messages):
    terminal = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker")
    terminal._emit("already finished")
    _write_through_ws(terminal, messages, monkeypatch)
    spec = node("worker", transport="pty", harness_mode="inherit")
    runner = make_runner(team([spec], [], "worker"), tmp_path)
    wrapper = PtySession({"id": "fake", "launch": ["fake-tui"]}, run_id="r", node_id="worker")
    wrapper.session = terminal
    key = "node:worker:fixture"
    runner._sessions[key] = wrapper
    runner.node_states["worker"] = {"state": "done"}
    runner._reap_finished_session("worker", key, wrapper)
    assert terminal.alive and terminal.buffer() and runner._sessions[key] is wrapper
    runner._close_sessions()
    assert not terminal.alive and terminal.buffer() == ""


def test_automatic_reply_does_not_prevent_the_finished_callback(tmp_path, terminal_registry, monkeypatch):
    terminal = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker")
    reply = next(case["reply"] for case in _fixture()["cases"] if case["reply"])
    _write_through_ws(terminal, [{"event": "data", "data": reply}], monkeypatch)
    spec = node("worker", transport="pty", harness_mode="inherit")
    runner = make_runner(team([spec], [], "worker"), tmp_path)
    wrapper = PtySession({"id": "fake", "launch": ["fake-tui"]}, run_id="r", node_id="worker")
    wrapper.session = terminal
    key = "node:worker:fixture"
    runner._sessions[key] = wrapper
    runner.node_states["worker"] = {"state": "done"}
    runner._reap_finished_session("worker", key, wrapper)
    assert not terminal.held and not terminal.alive and terminal.buffer() == ""
    assert terminal_registry.get(terminal.id) is None and key not in runner._sessions
