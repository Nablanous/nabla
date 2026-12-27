"""끝난 노드의 터미널 기록 — `GET /api/runs/{run_id}/nodes/{node}/terminals` 와 `backend.terminal_logs`(WL1 의 `terminals/*.ansi`).

기록 파일은 실제 작성기(`TerminalSession.close` → `_write_transcript`)로 만든다 — 형식을 여기서 따로 흉내 내지 않는다. 지키는 것:

- 노드에 속하는 기록은 옆 파일의 `node`(세션을 연 노드)나 `nodes`(턴을 보낸 노드 모두)로 고른다. 같은 에이전트의 다른 노드 기록은 오지 않는다.
- 화면 바이트(CR · LF · 이스케이프)가 그대로 오고, 응답에 절대 경로가 없다. 세션을 연 시각 순이다.
- 큰 파일은 꼬리를 주고 `clipped` 를 세운다. 옆 파일이 없거나 깨졌거나 `.ansi` 가 없으면 건너뛴다. 옆 파일의 크기 칸은 범위 안으로 읽는다.
- 도는 run 은 메모리 핸들의 `run_dir` 로, 끝난 run 은 디스크에서 찾는다. 없는 run 은 404. 라우트는 호스트 전용(`HOST`)이다.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from backend import route_capabilities, run_manager, runs_api, storage, terminal_logs

from _session_cleanup_helpers import finish_transcript, memory_terminal, terminal_registry  # noqa: F401

ROUTE = ("GET", "/api/runs/{run_id}/nodes/{node}/terminals")


def _record(run_dir, registry, node, screen, *, started, bound=()):
    """러너의 PTY 처럼 미리 정한 id 의 `terminals/<노드>.<id>.ansi` 를 기록 경로로 준 세션을 닫아 실제 기록을 남긴다."""
    sid = f"{node}-{int(started * 10)}"
    session = memory_terminal(run_dir, registry, run_id="r1", node_id=node, session_id=sid,
                              transcript=run_dir / "terminals" / f"{node}.{sid}.ansi")
    session.started_at = started
    for other in bound:
        session.bind_node(other)
    session._emit(screen)
    session.close()
    finish_transcript(session)
    return session


def test_a_node_gets_its_own_logs_in_start_order_with_screen_bytes_intact(tmp_path, terminal_registry):
    run_dir = tmp_path / "runs" / "2026-11-04" / "run_r1"
    later = _record(run_dir, terminal_registry, "writer", "\x1b[2Jsecond session\r\n", started=200.0)
    first = _record(run_dir, terminal_registry, "writer", "\x1b[31mfirst\x1b[0m\rline\r\n", started=100.0)
    _record(run_dir, terminal_registry, "reviewer", "REVIEWER SCREEN", started=150.0)
    logs = terminal_logs.for_node(run_dir, "writer")
    assert [log["terminal_id"] for log in logs] == [first.id, later.id]
    assert logs[0]["text"] == "\x1b[31mfirst\x1b[0m\rline\r\n" and logs[1]["text"] == "\x1b[2Jsecond session\r\n"
    assert logs[0]["cols"] == first.cols and logs[0]["rows"] == first.rows and logs[0]["clipped"] is False
    assert "REVIEWER SCREEN" not in json.dumps(logs)
    assert str(tmp_path) not in json.dumps(logs) and str(tmp_path).replace("\\", "/") not in json.dumps(logs)


def test_a_shared_session_log_belongs_to_every_node_it_served(tmp_path, terminal_registry):
    """`session_scope: run` 의 기록 파일 이름은 세션을 연 노드다 — 다음 노드는 옆 파일의 `nodes` 로만 찾는다."""
    run_dir = tmp_path / "run_r1"
    shared = _record(run_dir, terminal_registry, "writer", "writer turn\r\nreviewer turn\r\n", started=10.0, bound=("reviewer",))
    assert [log["terminal_id"] for log in terminal_logs.for_node(run_dir, "reviewer")] == [shared.id]
    assert [log["terminal_id"] for log in terminal_logs.for_node(run_dir, "writer")] == [shared.id]
    assert terminal_logs.for_node(run_dir, "summary") == []


def test_broken_or_partial_records_are_skipped_and_odd_sizes_are_bounded(tmp_path):
    folder = tmp_path / "terminals"
    folder.mkdir()
    (folder / "writer.nojson.ansi").write_text("no sidecar", encoding="utf-8")
    (folder / "writer.noansi.json").write_text(json.dumps({"terminal_id": "noansi", "node": "writer"}), encoding="utf-8")
    (folder / "writer.broken.json").write_text("{not json", encoding="utf-8")
    (folder / "writer.broken.ansi").write_text("broken", encoding="utf-8")
    (folder / "writer.list.json").write_text("[1, 2]", encoding="utf-8")
    (folder / "writer.list.ansi").write_text("list", encoding="utf-8")
    (folder / "writer.odd.json").write_text(json.dumps({"terminal_id": "odd", "node": "writer", "cols": 99999, "rows": "tall",
                                                        "exitstatus": True, "started_at": "soon", "truncated": "yes"}), encoding="utf-8")
    (folder / "writer.odd.ansi").write_text("odd", encoding="utf-8")
    logs = terminal_logs.for_node(tmp_path, "writer")
    assert [log["terminal_id"] for log in logs] == ["odd"]
    assert logs[0]["cols"] == 1000 and logs[0]["rows"] == 32 and logs[0]["exit_code"] is None
    assert logs[0]["started_at"] is None and logs[0]["truncated"] is False
    assert terminal_logs.for_node(tmp_path / "missing-run", "writer") == [] and terminal_logs.for_node(None, "writer") == []


def test_a_huge_log_returns_its_tail_and_says_it_was_clipped(tmp_path, monkeypatch):
    monkeypatch.setattr(terminal_logs, "LOG_TEXT_CAP", 64)
    folder = tmp_path / "terminals"
    folder.mkdir()
    body = "가" * 40 + "END OF THE SESSION"
    (folder / "writer.big.ansi").write_bytes(body.encode("utf-8"))
    (folder / "writer.big.json").write_text(json.dumps({"terminal_id": "big", "node": "writer"}), encoding="utf-8")
    [log] = terminal_logs.for_node(tmp_path, "writer")
    assert log["clipped"] is True and log["bytes"] == len(body.encode("utf-8"))
    assert log["text"].endswith("END OF THE SESSION") and "�" not in log["text"] and len(log["text"].encode("utf-8")) <= 64


def test_only_the_newest_logs_are_read_and_returned(tmp_path, monkeypatch):
    """새 대화로 세션을 여러 번 연 노드 — 옆 파일로 최근 `MAX_LOGS` 개를 먼저 고르고 그 본문만 읽는다(기록이 쌓여도 한 요청의 읽기가 늘지 않게)."""
    folder = tmp_path / "terminals"
    folder.mkdir()
    total = terminal_logs.MAX_LOGS + 3
    for n in range(total):
        (folder / f"writer.t{n:02d}.ansi").write_text(f"session {n}", encoding="utf-8")
        (folder / f"writer.t{n:02d}.json").write_text(json.dumps({"terminal_id": f"t{n:02d}", "node": "writer", "started_at": float(n)}),
                                                     encoding="utf-8")
    read = []
    original = terminal_logs._read
    monkeypatch.setattr(terminal_logs, "_read", lambda ansi, meta: read.append(meta["terminal_id"]) or original(ansi, meta))
    newest = [f"t{n:02d}" for n in range(3, total)]
    assert [log["terminal_id"] for log in terminal_logs.for_node(tmp_path, "writer")] == newest
    assert sorted(read) == newest, "older bodies were read before the limit"


def test_a_terminals_folder_that_points_outside_the_run_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "writer.x.ansi").write_text("SECRET OUTSIDE THE RUN", encoding="utf-8")
    (outside / "writer.x.json").write_text(json.dumps({"terminal_id": "x", "node": "writer"}), encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    try:
        os.symlink(outside, run_dir / "terminals", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create a directory link")
    assert terminal_logs.for_node(run_dir, "writer") == []


@pytest.fixture
def client(tmp_path, monkeypatch):
    """이 라우트가 읽는 관리자 칸은 메모리 핸들(`handles`)뿐이다 — 인증 · 분류는 전체 앱의 문과 `ROUTE_CAPABILITIES` 가 맡는다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    manager = SimpleNamespace(handles={})
    app = FastAPI()
    app.include_router(runs_api.make_router(manager), prefix="/api")
    return TestClient(app), manager


def test_the_route_finds_finished_runs_on_disk_and_running_runs_by_handle(tmp_path, terminal_registry, client):
    http, manager = client
    finished = tmp_path / "runs" / "2026-11-04" / "run_r1"
    done = _record(finished, terminal_registry, "writer", "finished screen\r\n", started=1.0)
    body = http.get("/api/runs/r1/nodes/writer/terminals").json()
    assert body["node"] == "writer" and [t["terminal_id"] for t in body["terminals"]] == [done.id]
    assert body["terminals"][0]["text"] == "finished screen\r\n"

    live_dir = tmp_path / "scratch-live-run"
    live_dir.mkdir()
    handle = run_manager.RunHandle("live1")
    handle.runner = SimpleNamespace(run_dir=live_dir)
    manager.handles["live1"] = handle
    assert http.get("/api/runs/live1/nodes/writer/terminals").json()["terminals"] == []   # 세션이 닫히기 전에는 기록이 없다
    _record(live_dir, terminal_registry, "writer", "closed after the grace\r\n", started=2.0)
    assert http.get("/api/runs/live1/nodes/writer/terminals").json()["terminals"][0]["text"] == "closed after the grace\r\n"

    assert http.get("/api/runs/nope/nodes/writer/terminals").status_code == 404
    assert http.get("/api/runs/r*/nodes/writer/terminals").status_code == 404


def test_the_route_is_host_only():
    assert route_capabilities.ROUTE_CAPABILITIES[ROUTE].capability == "host"
