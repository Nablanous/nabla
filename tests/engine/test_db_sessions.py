"""D114 — 채팅 세션의 DB 모드. 파일이 정본이고 표는 목록·조회의 파생층이다.

파일 모드의 100개 상한(`_prune`)은 DB 모드에서 꺼진다 — 목록이 표에서 오므로 파일을 매번 읽지 않고,
그래서 파일을 자를 이유가 없다. 자르지 않으니 "어제 그 대화가 사라졌다" 가 더는 생기지 않는다.
"""
from __future__ import annotations
from _optional import needs_index_workspace

import json
import os
import time

import pytest

from backend import db, sessions, storage


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path


@pytest.fixture
def sqlite_url(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'index.db').as_posix()}"
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    db.create_all()
    yield url
    db.reset()


def _doc(sid: str, n: int) -> dict:
    return {"id": sid, "history": [[f"q{n}", f"a{n}"]],
            "messages": [{"role": "user", "text": f"q{n}"}, {"role": "assistant", "text": f"a{n}"}],
            "mode": "model", "model": {"id": "claude-code", "submodel": None}}


@needs_index_workspace
def test_sync_imports_existing_files_and_lists_from_db(root, sqlite_url, monkeypatch):
    # 파일 모드로 먼저 세 편을 남긴다(봉인을 잠깐 흉내 — URL 을 비워 파일 모드)
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    for i, sid in enumerate(("s-a", "s-b", "s-c")):
        d = sessions.save_doc(_doc(sid, i))
        d["updated_at"] = f"2026-09-0{i + 1}T00:00:00"      # 순서를 뚜렷하게
        sessions._write_json(sessions.sessions_dir() / f"{sid}.json", d)
    file_order = [d["id"] for d in sessions.list_docs()]
    assert set(file_order) == {"s-a", "s-b", "s-c"}

    monkeypatch.setenv(db.ENV_URL, sqlite_url)
    db.reset()
    counts = db.sync_sessions()
    assert counts["indexed"] == 3 and counts["deleted"] == 0
    assert [d["id"] for d in sessions.list_docs()] == ["s-c", "s-b", "s-a"]   # updated_at 내림차순
    assert sessions.load_doc("s-b")["history"] == [["q1", "a1"]]
    assert db.sync_sessions()["skipped"] == 3


@needs_index_workspace
def test_db_mode_writes_through_and_never_prunes(root, sqlite_url, monkeypatch):
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)
    for i, sid in enumerate(("k-1", "k-2", "k-3")):
        sessions.save_doc(_doc(sid, i))
        time.sleep(0.01)
    files = sorted(p.stem for p in sessions.sessions_dir().glob("*.json"))
    assert files == ["k-1", "k-2", "k-3"]                 # DB 모드 — 자르지 않는다
    assert {d["id"] for d in sessions.list_docs()} == {"k-1", "k-2", "k-3"}
    assert db.get_session("k-2")["messages"][0]["text"] == "q1"
    assert not sessions.prune_log_path().exists()

    # 다시 저장한 트랜스크립트도 표에 반영된다(옛 `append_messages` 는 감사 S-21 에서 지웠다 — CLI 채팅 잔재)
    more = _doc("k-2", 1)
    more["messages"] += [{"role": "user", "text": "more"}, {"role": "assistant", "text": "ok"}]
    sessions.save_doc(more)
    assert db.get_session("k-2")["turns"] == 2
    assert sessions.load_doc("k-2")["turns"] == 2       # 파일도 같은 값

    # 삭제 → 행도 없다
    assert sessions.delete_doc("k-1") is True
    assert db.get_session("k-1") is None
    assert {d["id"] for d in sessions.list_docs()} == {"k-2", "k-3"}


def test_file_mode_still_prunes(root, monkeypatch):
    """DB 가 없으면 예전 그대로 — 상한을 넘기면 오래된 것이 잘리고 장부에 남는다."""
    assert not db.configured()
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)
    for i, sid in enumerate(("f-1", "f-2", "f-3")):
        sessions.save_doc(_doc(sid, i))
        os.utime(sessions.sessions_dir() / f"{sid}.json", (1_700_000_000 + i, 1_700_000_000 + i))
    sessions.save_doc(_doc("f-4", 9))
    remaining = sorted(p.stem for p in sessions.sessions_dir().glob("*.json"))
    assert len(remaining) == 2 and "f-4" in remaining
    assert "dropped" in sessions.prune_log_path().read_text(encoding="utf-8")


@needs_index_workspace
def test_db_down_keeps_file_semantics(root, sqlite_url, monkeypatch):
    sessions.save_doc(_doc("d-1", 1))
    assert db.get_session("d-1") is not None

    def _boom():
        raise RuntimeError("down")
    outage = pytest.MonkeyPatch()                  # 픽스처의 패치(runs_dir·URL)는 살려 둔다
    outage.setattr(db, "engine", _boom)
    db._up_until = 0.0
    sessions.save_doc(_doc("d-2", 2))                        # 표 쓰기 실패 — 파일은 저장된다
    assert (sessions.sessions_dir() / "d-2.json").is_file()
    assert {d["id"] for d in sessions.list_docs()} == {"d-1", "d-2"}   # 파일 모드 폴백
    outage.undo()
    db.reset()
    assert db.get_session("d-2") is None                     # 빠진 것은 sync 가 메꾼다
    db.sync_sessions()
    assert db.get_session("d-2")["id"] == "d-2"
