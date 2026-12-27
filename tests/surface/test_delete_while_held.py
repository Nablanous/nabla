"""다른 프로세스가 쥔 파일의 삭제 — 쓰기처럼 짧게 재시도하고, 끝내 쥐여 있으면 500 이 아니라 409 와 이유 문구다.

프런트 e2e 에서 `DELETE /api/structures/…` 가 `PermissionError [WinError 32]` 로 500 이 났다(정리 도우미가 다시 시도해서 지워졌다).
같은 모양(재시도 없는 `unlink`·`rmtree`)이 run·로스터·하네스·채팅 세션 삭제에도 있었다. run 폴더는 더 나빴다 — rmtree 가 쥐인
파일 앞까지만 지우고 멈춰 **반쯤 지워진** run 이 남았다(스크래치 재현: events.ndjson 은 지워지고 run.json 만 남음).

공유 위반은 Windows 의 의미론이라 파일을 실제로 열어 둔 채 재는 것은 Windows 에서만 돈다(CI windows 잡).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, harness, roster, sessions, storage

from _paths import REPO_ROOT

windows_only = pytest.mark.skipif(os.name != "nt", reason="공유 위반은 Windows 의 의미론이다")


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    monkeypatch.setattr(atomic_io, "RETRY_SECONDS", 0.2)
    return tmp_path


@pytest.fixture
def client(root):
    from backend.main import create_app

    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


def _held_then_released(client, url: str, held_path, *, release_after: float = 0.0):
    """`held_path` 를 열어 둔 채 DELETE — `release_after` 초 뒤에 놓으면 재시도가 그것을 기다린다."""
    fh = open(held_path, "rb")
    if release_after:
        t = threading.Timer(release_after, fh.close)
        t.start()
        try:
            return client.delete(url)
        finally:
            t.join()
            fh.close()
    try:
        return client.delete(url)
    finally:
        fh.close()


@windows_only
def test_structure_delete_waits_out_a_short_hold(client, root):
    p = root / "structures" / "held.json"
    p.write_text(json.dumps({"meta": {"id": "held"}}), encoding="utf-8")
    r = _held_then_released(client, "/api/structures/held", p, release_after=0.05)
    assert r.status_code == 200 and not p.exists()


@windows_only
def test_structure_delete_held_for_good_is_409_not_500_and_can_be_retried(client, root):
    p = root / "structures" / "held.json"
    p.write_text(json.dumps({"meta": {"id": "held"}}), encoding="utf-8")
    r = _held_then_released(client, "/api/structures/held", p)
    assert r.status_code == 409, r.text
    assert "held.json" in r.json()["detail"] and "in use" in r.json()["detail"]
    assert p.exists()
    assert client.delete("/api/structures/held").status_code == 200 and not p.exists()


@windows_only
def test_run_delete_is_all_or_nothing_while_a_file_inside_is_held(client, root):
    rd = root / "runs" / "2026-09-25" / "run_abc123def456"
    rd.mkdir(parents=True)
    (rd / "run.json").write_text(json.dumps({"run_id": "abc123def456", "status": "completed"}), encoding="utf-8")
    (rd / "events.ndjson").write_text('{"event":"run_start"}\n', encoding="utf-8")
    r = _held_then_released(client, "/api/runs/abc123def456", rd / "events.ndjson")
    assert r.status_code == 409, r.text
    assert sorted(p.name for p in rd.iterdir()) == ["events.ndjson", "run.json"], "반쯤 지워졌다"
    assert client.delete("/api/runs/abc123def456").status_code == 200
    assert not rd.exists() and not list(rd.parent.glob(".deleting-*")), "옮겨 둔 조각이 남았다"
    assert storage.get_run("abc123def456") is None


@windows_only
def test_roster_harness_and_session_deletes_answer_409_while_held(client, root):
    agent = roster.roster_dir() / "held-agent.json"
    agent.write_text(json.dumps({"id": "held-agent", "source": roster.USER_SOURCE}), encoding="utf-8")
    assert _held_then_released(client, "/api/registry/roster/held-agent", agent).status_code == 409
    assert agent.exists()

    patch = harness.patch_path("held-agent")
    patch.parent.mkdir(parents=True, exist_ok=True)
    patch.write_text("model: x\n", encoding="utf-8")
    assert _held_then_released(client, "/api/registry/harness/held-agent", patch).status_code == 409
    assert patch.exists()

    # 대화 문서는 저장소 함수로 쓴다 — 통째 저장 라우트(`PUT /api/chat/sessions/{sid}`)는 D651 3단계에 걷혔다
    sid = sessions.new_session_id()
    sessions.save_doc({"id": sid, "title": "t", "messages": [{"role": "user", "text": "hi"}]})
    path = sessions._session_path(sid)
    assert path is not None and path.exists()
    r = _held_then_released(client, f"/api/chat/sessions/{sid}", path)
    assert r.status_code == 409, "있는데 쥐여 있는 세션을 '없다'(404)로 답했다"
    assert client.delete(f"/api/chat/sessions/{sid}").status_code == 200


def test_file_busy_is_still_a_permission_error_for_old_callers():
    """`except PermissionError`·`except OSError` 로 잡던 호출자는 그대로 잡는다 — 재시도가 끝난 뒤의 모양만 바뀌었다."""
    assert issubclass(atomic_io.FileBusy, PermissionError)
    e = atomic_io.FileBusy(13, "in use", "x.json")
    assert e.filename == "x.json" and isinstance(e, OSError)


@windows_only
def test_unlink_retries_until_the_holder_lets_go(tmp_path):
    p = tmp_path / "a.json"
    p.write_text("{}", encoding="utf-8")
    fh = open(p, "rb")
    t = threading.Timer(0.1, fh.close)
    t.start()
    started = time.monotonic()
    atomic_io.unlink(p)
    t.join()
    assert not p.exists() and time.monotonic() - started >= 0.05
