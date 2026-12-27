"""run PTY의 모든 닫기 길은 같은 스냅숏을 한 번 기록한다(WL1)."""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from httpx import ASGITransport, AsyncClient

from backend import answer_source
from backend.executor import team_runner
from backend.executor.sessions import PtySession
from backend.main import create_app
from backend.terminal import idle, inject
from backend.terminal import session as term

from _m2_helpers import make_runner, node, team
from _session_cleanup_helpers import finish_transcript, memory_terminal, terminal_registry  # noqa: F401


async def test_natural_exit_list_keeps_screen_until_runner_closes_and_records_it(tmp_path, terminal_registry):
    path = tmp_path / "terminals" / "worker.t-one.ansi"
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker", transcript=path)
    screen = "\x1b[2Jfirst\rsecond\r\nlast\x1b[0m"
    session._emit(screen)
    session._pty.live = False
    session._pty.exitstatus = 7
    session.exited_at = session.started_at + 1
    session._emit_exit(7)
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        response = await client.get("/api/terminals")
    assert response.status_code == 200
    assert terminal_registry.get(session.id) is session
    assert session.buffer() == screen
    assert not path.exists() and session._transcript_thread is None
    assert next(s for s in response.json()["terminals"] if s["id"] == session.id)["alive"] is False
    # 목록 요청 뒤에 읽기 스레드의 마지막 조각이 도착해도 러너의 닫기 전까지 보존한다.
    session._emit("late reader callback\r\n")
    screen += "late reader callback\r\n"
    assert session.buffer() == screen
    wrapper = PtySession({"id": "fake", "launch": ["fake-tui"]}, run_id="r", node_id="worker")
    wrapper.session = session
    wrapper.close()
    assert terminal_registry.get(session.id) is None and session.buffer() == ""
    finish_transcript(session)
    ansi_before, metadata_before = path.read_bytes(), path.with_suffix(".json").read_bytes()
    assert ansi_before == screen.encode("utf-8")
    meta = json.loads(metadata_before)
    assert meta["exitstatus"] == 7 and meta["node"] == "worker" and meta["chars"] == len(screen)
    wrapper.close()
    session._emit("late reader callback")
    session.close()
    assert path.read_bytes() == ansi_before and path.with_suffix(".json").read_bytes() == metadata_before
    assert session.buffer() == ""


def test_last_resize_metadata_remains_readable_after_registry_removal(tmp_path, terminal_registry):
    path = tmp_path / "terminals" / "worker.sid.ansi"
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker", transcript=path)
    session.resize(180, 60)
    session._emit("wide screen\r\n")
    session.resize(92, 26)
    terminal_registry.close(session.id, reason="finished")
    finish_transcript(session)
    metadata = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert terminal_registry.get(session.id) is None
    assert (metadata["cols"], metadata["rows"]) == (92, 26)
    assert metadata["terminal_id"] == session.id and metadata["node"] == "worker"
    assert metadata["started_at"] <= metadata["exited_at"]
    assert metadata["chars"] == len("wide screen\r\n") and metadata["truncated"] is False
    assert session.buffer() == ""


def test_ringbuffer_transcript_stays_within_its_cap_and_reports_truncation(tmp_path, terminal_registry, monkeypatch):
    monkeypatch.setattr(term, "BUFFER_CHARS", 32)
    path = tmp_path / "terminals" / "worker.sid.ansi"
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker", transcript=path)
    session._emit("x" * 64 + "tail")
    terminal_registry.close(session.id)
    finish_transcript(session)
    metadata = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert path.read_bytes() == ("x" * 28 + "tail").encode()
    assert metadata["chars"] == 32 and metadata["truncated"] is True


@pytest.mark.parametrize("kwargs", [{}, {"login": "agent"}, {"run_id": "r", "login": "agent"}])
def test_person_and_login_sessions_never_write_transcripts(tmp_path, terminal_registry, kwargs):
    path = tmp_path / "terminals" / "private.ansi"
    session = memory_terminal(tmp_path, terminal_registry, transcript=path, **kwargs)
    session._emit("private screen")
    terminal_registry.close(session.id)
    assert session._transcript_thread is None
    assert not path.exists() and not path.with_suffix(".json").exists()
    assert session.buffer() == ""


def test_slow_failing_transcript_io_does_not_block_stop_or_keep_buffers(tmp_path, terminal_registry, monkeypatch, caplog):
    entered, release = threading.Event(), threading.Event()
    path = tmp_path / "terminals" / "worker.sid.ansi"
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker", transcript=path)
    session._emit("final screen")

    def broken_write(*_args):
        entered.set()
        assert release.wait(10)
        raise OSError("simulated full disk")

    monkeypatch.setattr(term.atomic_io, "write_text", broken_write)
    before = time.monotonic()
    try:
        assert terminal_registry.close_run("r", reason="stopped") == 1
        assert time.monotonic() - before < 5
        assert entered.wait(10)
        assert not session.alive and session.buffer() == "" and terminal_registry.get(session.id) is None
    finally:
        release.set()
        finish_transcript(session)
    assert "could not save terminal transcript" in caplog.text


def test_transcript_thread_failure_still_closes_the_process(tmp_path, terminal_registry, monkeypatch, caplog):
    path = tmp_path / "terminals" / "worker.sid.ansi"
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="worker", transcript=path)
    session._emit("final screen")
    start = threading.Thread.start

    def fail_transcript_only(worker):
        if worker.name.startswith("pty-transcript-"):
            raise RuntimeError("simulated exhausted thread slots")
        return start(worker)

    monkeypatch.setattr(threading.Thread, "start", fail_transcript_only)
    assert terminal_registry.close_run("r", reason="stopped") == 1
    assert not session.alive and not session._pty.live and session.buffer() == ""
    assert terminal_registry.get(session.id) is None
    assert "transcript" in caplog.text


def test_fresh_context_records_old_terminal_and_uses_a_new_file(tmp_path, terminal_registry, monkeypatch):
    """실제 PtySession의 open 경로와 러너의 fresh_context 회수가 두 기록을 섞지 않는다."""
    opened = []
    row = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}

    def fake_open(_argv, **kwargs):
        session = memory_terminal(kwargs.pop("cwd"), terminal_registry, **kwargs)
        session._emit(f"screen-{len(opened) + 1}\r\n")
        opened.append(session)
        return session

    async def quiet(*_args, **_kwargs):
        return "idle"

    async def runner_types(terminal, text, **_kwargs):
        assert not terminal.held
        terminal.write(text)
        terminal._emit("followup output")
        return "idle"

    monkeypatch.setattr(term, "open_session", fake_open)
    monkeypatch.setattr(idle, "wait_idle", quiet)
    monkeypatch.setattr(inject, "type_prompt", runner_types)
    monkeypatch.setattr(answer_source, "spec_for", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *_args: row)
    spec = node("worker", transport="pty", harness_mode="inherit")
    runner = make_runner(team([spec], [], "worker"), tmp_path)
    entry = {"id": "claude-code", "command": "fake-tui"}
    runner._node_model["worker"] = entry
    adapter = runner.adapter_factory(entry)

    async def go():
        old = runner._session_for("worker", spec, entry, adapter)
        assert (await old.send("first", spec, tmp_path)).ok
        assert (await old.send("followup", spec, tmp_path)).ok
        assert old.session.held is False, "러너의 다음 턴 타이핑은 사람의 입력이 아니다"
        runner._fresh_session("worker")
        fresh = runner._session_for("worker", spec, entry, adapter)
        assert fresh is not old and (await fresh.send("second", spec, tmp_path)).ok
        runner._close_sessions()

    asyncio.run(go())
    assert len(opened) == 2 and opened[0].id != opened[1].id
    for index, session in enumerate(opened, 1):
        finish_transcript(session)
        expected = f"screen-{index}\r\n" + ("followup output" if index == 1 else "")
        assert session.transcript.read_bytes() == expected.encode()
        assert session.transcript.name == f"worker.{session.id}.ansi"
    assert opened[0].transcript != opened[1].transcript


def test_a_shared_terminal_records_every_node_it_served(tmp_path, terminal_registry, monkeypatch):
    """`session_scope: run` 처럼 두 노드가 한 PtySession 을 이어 쓰면 대장의 `node_ids` 와 기록 옆 파일의 `nodes` 에 둘 다 남는다."""
    opened = []
    row = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}

    def fake_open(_argv, **kwargs):
        session = memory_terminal(kwargs.pop("cwd"), terminal_registry, **kwargs)
        session._emit("writer screen\r\n")
        opened.append(session)
        return session

    async def quiet(*_args, **_kwargs):
        return "idle"

    async def runner_types(terminal, text, **_kwargs):
        terminal.write(text)
        terminal._emit("reviewer screen\r\n")
        return "idle"

    monkeypatch.setattr(term, "open_session", fake_open)
    monkeypatch.setattr(idle, "wait_idle", quiet)
    monkeypatch.setattr(inject, "type_prompt", runner_types)
    monkeypatch.setattr(answer_source, "spec_for", lambda *_args, **_kwargs: None)
    shared = PtySession(row, run_id="r", node_id="writer", transcript=tmp_path / "terminals" / "writer.ansi")

    async def go():
        await shared.send("draft it", {"id": "writer"}, tmp_path)
        assert [s.info()["node_ids"] for s in opened] == [["writer"]]
        await shared.send("review it", {"id": "reviewer"}, tmp_path)
        assert [s.info()["node_ids"] for s in opened] == [["writer", "reviewer"]], "다음 노드의 턴이 같은 터미널에 붙지 않았다"
        shared.close()

    asyncio.run(go())
    finish_transcript(opened[0])
    meta = json.loads(opened[0].transcript.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["node"] == "writer" and meta["nodes"] == ["writer", "reviewer"]
    assert opened[0].transcript.name == f"writer.{opened[0].id}.ansi"


def test_a_dead_shared_terminal_reopened_by_the_next_node_is_tagged_with_that_node_only(tmp_path, terminal_registry, monkeypatch):
    """공유 PtySession 의 터미널이 죽은 뒤 다음 노드가 턴을 보내면 새 터미널을 연다 — 새 터미널은 그 노드의 것이고, 앞 터미널의 기록은 앞 노드의 것이다."""
    opened = []
    row = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}

    def fake_open(_argv, **kwargs):
        session = memory_terminal(kwargs.pop("cwd"), terminal_registry, **kwargs)
        session._emit(f"screen {len(opened) + 1}\r\n")
        opened.append(session)
        return session

    async def quiet(*_args, **_kwargs):
        return "idle"

    monkeypatch.setattr(term, "open_session", fake_open)
    monkeypatch.setattr(idle, "wait_idle", quiet)
    monkeypatch.setattr(answer_source, "spec_for", lambda *_args, **_kwargs: None)
    shared = PtySession(row, run_id="r", node_id="writer", transcript=tmp_path / "terminals" / "writer.ansi")

    async def go():
        await shared.send("draft it", {"id": "writer"}, tmp_path)
        opened[0]._pty.live = False                       # the writer's TUI exits on its own
        await shared.send("review it", {"id": "reviewer"}, tmp_path)
        shared.close()

    asyncio.run(go())
    assert len(opened) == 2
    assert [(s.info()["node_id"], s.info()["node_ids"]) for s in opened] == [("writer", ["writer"]), ("reviewer", ["reviewer"])]
    for session, node in zip(opened, ("writer", "reviewer")):
        finish_transcript(session)
        meta = json.loads(session.transcript.with_suffix(".json").read_text(encoding="utf-8"))
        assert (meta["node"], meta["nodes"]) == (node, [node])
