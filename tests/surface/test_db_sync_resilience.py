"""인덱스 sync 는 파일 하나 때문에 통째로 무너지지 않는다(감사 S-11, D114).

sync 전체가 트랜잭션 하나였다. Postgres JSONB 는 문자열의 NUL(`\\u0000` — 에이전트가 UTF-16 출력·바이너리를 찍으면
생긴다)과 NaN 을 거절한다(실 DB 에서 읽기 전용 CAST 로 확인). 그런 run.json 하나가 기동 sync 와 10분 자가치유를 매번
롤백했고, 인덱스 쓰기 실패 하나가 DB 를 15초씩 "다운" 으로 만들었다. 여기서는 tmp SQLite 로 잰다 — SQLite 는 NUL 을
받으므로 거절 자체는 합성 예외로 흉내 낸다.

`NABLA_TEST_DATABASE_URL` 이 있으면 같은 검사가 **실 Postgres** 로도 돈다(2차 감사 V2-S-8 — CI 의 Postgres 잡이 `-m db` 로
이 파일을 모은다). 거기서는 NUL·NaN 정리가 JSONB 에 실제로 들어가는지를 합성이 아니라 진짜 방언으로 잰다.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from backend import db, sessions, storage

from _db_index import clear_postgres_index
from _optional import needs_index_workspace


@pytest.fixture(params=["sqlite", "postgres"])
def indexed(request, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    monkeypatch.setattr(storage, "runs_dir", lambda: runs)
    storage._run_path_cache.clear()
    if request.param == "sqlite":
        monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'i.db').as_posix()}")
        db.reset()
        db.create_all()
    else:
        url = os.environ.get("NABLA_TEST_DATABASE_URL")
        if not url:
            pytest.skip("NABLA_TEST_DATABASE_URL not set")
        # 표를 비운다 — 실 인덱스(`nabla`)를 가리키면 사용자 기록이 사라진다. *_test DB 만 받는다.
        if not url.split("?", 1)[0].rsplit("/", 1)[-1].endswith("_test"):
            pytest.skip("NABLA_TEST_DATABASE_URL must point at a *_test database")
        monkeypatch.setenv(db.ENV_URL, url)
        db.reset()
        clear_postgres_index()
        db.upgrade()
    yield runs
    db.reset()


def _run(runs: Path, rid: str, **extra) -> Path:
    d = runs / "2026-09-25" / f"run_{rid}"
    d.mkdir(parents=True)
    doc = {"run_id": rid, "timestamp": "2026-09-25T10:00:00", "status": "completed",
           "structure": {"meta": {"id": "s"}}, **extra}
    (d / "run.json").write_text(json.dumps(doc, allow_nan=True), encoding="utf-8")
    return d / "run.json"


def test_clean_strips_what_postgres_rejects():
    got = db._clean({"a": "x\x00y", "n": float("nan"), "i": float("inf"), "k\x00": [1.5, "\x00"]})
    assert got == {"a": "xy", "n": None, "i": None, "k": [1.5, ""]}


@needs_index_workspace
def test_nul_and_nan_runs_are_indexed_cleanly(indexed):
    _run(indexed, "aaaaaaaaaaa1", call_executions=[
        {"node": "n\x00", "model": "m", "tokens": {"total": float("nan")}, "seconds": float("nan"),
         "output_raw": "utf16\x00junk", "cost_usd": float("inf")}])
    counts = db.sync_runs()
    assert counts["indexed"] == 1 and counts["errors"] == 0
    with db.engine().connect() as c:
        doc = c.execute(sa.select(db.runs.c.doc)).scalar()
        row = c.execute(sa.select(db.run_calls)).mappings().one()
    text = json.dumps(doc)
    assert "\\u0000" not in text and "NaN" not in text
    assert row["seconds"] == 0.0 and row["node"] == "n" and math.isfinite(row["ledger_seconds"])


@needs_index_workspace
def test_one_rejected_run_does_not_roll_back_the_others(indexed, monkeypatch):
    for i in range(1, 4):
        _run(indexed, f"bbbbbbbbbbb{i}")
    real = db._run_row

    def picky(run_id, path, doc, st):
        if run_id == "bbbbbbbbbbb2":
            raise sa.exc.DataError("INSERT", {}, Exception("unsupported Unicode escape sequence"))
        return real(run_id, path, doc, st)

    monkeypatch.setattr(db, "_run_row", picky)
    counts = db.sync_runs()
    assert counts["indexed"] == 2 and counts["errors"] == 1
    with db.engine().connect() as c:
        ids = sorted(r[0] for r in c.execute(sa.select(db.runs.c.run_id)))
    assert ids == ["bbbbbbbbbbb1", "bbbbbbbbbbb3"], "한 파일의 거절이 전량을 롤백했다"


@needs_index_workspace
def test_a_data_error_does_not_mark_the_database_down(indexed, monkeypatch):
    _run(indexed, "ccccccccccc1")

    def rejected(*a, **k):
        raise sa.exc.DataError("INSERT", {}, Exception("invalid input syntax for type json"))

    monkeypatch.setattr(db, "index_run_file", rejected)
    assert db.index_run("ccccccccccc1", force=True) is False
    assert db.available(), "데이터 한 줄의 거절로 서버 전체가 파일 모드로 내려갔다"


def test_connection_errors_still_mark_it_down(indexed, monkeypatch):
    _run(indexed, "ddddddddddd1")

    def gone(*a, **k):
        raise sa.exc.OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(db, "index_run_file", gone)
    db.index_run("ddddddddddd1", force=True)
    assert not db.available()


@needs_index_workspace
def test_session_sync_survives_one_rejected_session(indexed, monkeypatch):
    d = sessions.sessions_dir()
    for sid in ("s-1", "s-2", "s-3"):
        (d / f"{sid}.json").write_text(json.dumps({"id": sid, "messages": [{"role": "user", "text": sid}]}),
                                       encoding="utf-8")
    real = db.upsert_session

    def picky(doc, **kw):
        if doc.get("id") == "s-2":
            raise sa.exc.DataError("INSERT", {}, Exception("rejected"))
        return real(doc, **kw)

    monkeypatch.setattr(db, "upsert_session", picky)
    counts = db.sync_sessions()
    assert counts["indexed"] == 2 and counts["errors"] == 1
