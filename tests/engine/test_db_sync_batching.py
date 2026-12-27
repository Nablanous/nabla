"""`db.sync_runs` 는 바뀌지 않은 run 에 SQL 을 쓰지 않는다(D114).

전량 sync 는 run.json 마다 savepoint 를 열고 바인딩과 (mtime, 크기)를 한 줄씩 다시 읽었다 - 바뀐 것이 하나도 없어도 파일당 네 문장이라
run 1,000개면 4,000문장이었고, 서버 기동과 10분 자가치유가 매번 그 값을 냈다. 지금은 표가 아는 (mtime, 크기)를 한 번에 읽고, 바뀌었거나 새
파일만 자기 savepoint 안에서 바인딩을 다시 확인하고 적는다. 못 읽는 파일도 SQL 없이 센다.

문장 수는 엔진의 `before_cursor_execute` 로 센다(벽시계가 아니다). SQLite 로 돌고 `NABLA_TEST_DATABASE_URL` 이 있으면 실 Postgres 로도 돈다.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from pathlib import Path

import pytest
import sqlalchemy as sa

from backend import db, storage

from _db_index import clear_postgres_index
from _optional import needs_index_workspace

pytestmark = needs_index_workspace

DAY, OTHER_DAY = "2026-10-02", "2026-10-03"
# 바뀐 것이 없는 sync 한 번의 문장 상한 - 바인딩 확인 · 지문 한 번 읽기 · 마지막 sync 표지. run 수와 무관하다
FLAT_MAX = 8


@pytest.fixture(params=["sqlite", "postgres"])
def runs(request, tmp_path, monkeypatch):
    root = tmp_path / "runs"
    root.mkdir()
    monkeypatch.setattr(storage, "runs_dir", lambda: root)
    storage._run_path_cache.clear()
    if request.param == "sqlite":
        monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'index.db').as_posix()}")
        db.reset()
        db.create_all()
    else:
        url = os.environ.get("NABLA_TEST_DATABASE_URL")
        if not url:
            pytest.skip("NABLA_TEST_DATABASE_URL not set")
        monkeypatch.setenv(db.ENV_URL, url)
        db.reset()
        clear_postgres_index()          # *_test DB 가 아니면 여기서 건너뛴다
        db.upgrade()
    yield root
    db.reset()


def _write(root: Path, run_id: str, *, day: str = DAY, query: str = "q", calls: int = 1) -> Path:
    folder = root / day / f"run_{run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"run_id": run_id, "timestamp": f"{day}T10:00:00", "mode": "team", "query": query, "status": "completed", "schema": 2,
           "structure": {"meta": {"id": "s1", "name": "Team"}},
           "totals": {"calls": calls, "seconds": 1.0, "tokens": {"total": 10 * calls}, "cost_usd": 0.0},
           "call_executions": [{"node": f"n{i}", "iteration": 1, "model": "claude-code", "status": "ok",
                                "tokens": {"input": 5, "output": 5, "total": 10}, "seconds": 1.0} for i in range(calls)]}
    (folder / "run.json").write_text(json.dumps(doc), encoding="utf-8")
    return folder / "run.json"


def _fill(root: Path, start: int, stop: int) -> None:
    for i in range(start, stop):
        _write(root, f"r{i:04d}")


@contextlib.contextmanager
def _statements():
    """이 구간에 엔진이 실행한 SQL 문장들 - 대문자 첫 낱말로 가른다."""
    seen: list[str] = []
    engine = db.engine()

    def before(conn, cursor, statement, parameters, context, executemany):
        seen.append(" ".join(statement.split()))

    sa.event.listen(engine, "before_cursor_execute", before)
    try:
        yield seen
    finally:
        sa.event.remove(engine, "before_cursor_execute", before)


def _savepoints(statements: list[str]) -> int:
    return sum(1 for s in statements if s.upper().startswith("SAVEPOINT"))


def _rows() -> dict[str, dict]:
    with db.engine().connect() as c:
        return {r["run_id"]: dict(r) for r in c.execute(sa.select(db.runs)).mappings()}


def _call_counts() -> dict[str, int]:
    with db.engine().connect() as c:
        return dict(c.execute(sa.select(db.run_calls.c.run_id, sa.func.count()).group_by(db.run_calls.c.run_id)).all())


# ── 문장 수 ──────────────────────────────────────────────────────────────
def test_an_unchanged_full_sync_costs_the_same_few_statements_whatever_the_run_count(runs):
    _fill(runs, 0, 30)
    assert db.sync_runs()["indexed"] == 30
    with _statements() as small:
        counts = db.sync_runs()
    assert counts == {"indexed": 0, "skipped": 30, "errors": 0, "deleted": 0, "scanned": 30}
    assert len(small) <= FLAT_MAX and _savepoints(small) == 0, small

    _fill(runs, 30, 90)
    assert db.sync_runs()["indexed"] == 60
    with _statements() as large:
        counts = db.sync_runs()
    assert counts == {"indexed": 0, "skipped": 90, "errors": 0, "deleted": 0, "scanned": 90}
    # run 이 세 배가 돼도 문장 수는 그대로다 - 파일당 문장이 0 이다
    assert len(large) == len(small) and _savepoints(large) == 0, large


def test_an_unchanged_recent_only_sync_is_flat_too_and_reads_stamps_in_chunks(runs, monkeypatch):
    """주기 자가치유(`recent_only`)는 훑은 run 의 지문만 `IN` 묶음으로 읽는다 - 묶음 크기를 넘으면 묶음 수만큼만 는다."""
    _fill(runs, 0, 30)
    db.sync_runs()
    with _statements() as small:
        assert db.sync_runs(recent_only=True) == {"indexed": 0, "skipped": 30, "errors": 0, "deleted": 0, "scanned": 30}
    assert len(small) <= FLAT_MAX and _savepoints(small) == 0, small

    _fill(runs, 30, 90)
    db.sync_runs()
    with _statements() as large:
        assert db.sync_runs(recent_only=True)["skipped"] == 90
    assert len(large) == len(small), large

    monkeypatch.setattr(db, "_STAMP_CHUNK", 25)
    with _statements() as chunked:
        assert db.sync_runs(recent_only=True) == {"indexed": 0, "skipped": 90, "errors": 0, "deleted": 0, "scanned": 90}
    assert len(chunked) == len(large) + 3, chunked          # 90개 = 25개 묶음 넷 - 한 묶음일 때보다 세 문장 많다


def test_only_changed_and_new_files_open_a_savepoint(runs):
    _fill(runs, 0, 20)
    db.sync_runs()
    _write(runs, "r0003", query="edited question")      # 내용 · 크기가 바뀐다
    _write(runs, "r0100")                               # 새 run
    with _statements() as seen:
        counts = db.sync_runs()
    assert counts == {"indexed": 2, "skipped": 19, "errors": 0, "deleted": 0, "scanned": 21}
    assert _savepoints(seen) == 2, seen
    # 바뀐 파일 둘의 쓰기(각각 바인딩 확인 · 지우기 둘 · 넣기 둘 · savepoint 둘)가 더해질 뿐이다
    assert len(seen) <= FLAT_MAX + 2 * 8, seen


def test_unreadable_files_are_counted_without_touching_the_database(runs):
    _fill(runs, 0, 5)
    bad = runs / DAY / "run_broken"
    bad.mkdir(parents=True)
    (bad / "run.json").write_text("{not json", encoding="utf-8")
    listy = runs / DAY / "run_listy"
    listy.mkdir(parents=True)
    (listy / "run.json").write_text("[1, 2]", encoding="utf-8")
    assert db.sync_runs() == {"indexed": 5, "skipped": 0, "errors": 2, "deleted": 0, "scanned": 7}
    with _statements() as seen:
        assert db.sync_runs() == {"indexed": 0, "skipped": 5, "errors": 2, "deleted": 0, "scanned": 7}
    assert len(seen) <= FLAT_MAX and _savepoints(seen) == 0, seen
    assert sorted(_rows()) == [f"r{i:04d}" for i in range(5)]


# ── 바뀐 · 새 · 지워진 파일의 정확성 ───────────────────────────────────────
def test_modified_new_and_deleted_files_end_up_exactly_as_the_files_say(runs):
    _fill(runs, 0, 12)
    _write(runs, "r0500", calls=3)
    db.sync_runs()
    before = _rows()
    assert _call_counts()["r0500"] == 3

    _write(runs, "r0001", query="a longer edited question")          # 바뀜 - 크기가 다르다
    touched = runs / DAY / "run_r0002" / "run.json"                   # 바뀜 - 글자 수는 같고 mtime 만 다르다
    doc = json.loads(touched.read_text(encoding="utf-8"))
    touched.write_text(json.dumps({**doc, "query": "Q"}), encoding="utf-8")
    stat = touched.stat()
    os.utime(touched, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    _write(runs, "r0500", calls=1)                                    # 바뀜 - 호출 행이 줄어든다
    _write(runs, "r0900", day=OTHER_DAY)                              # 새 run(다른 날짜 폴더)
    shutil.rmtree(runs / DAY / "run_r0004")                           # 지워짐
    shutil.rmtree(runs / DAY / "run_r0005")                           # 지워짐

    counts = db.sync_runs()
    assert counts == {"indexed": 4, "skipped": 8, "errors": 0, "deleted": 2, "scanned": 12}
    after = _rows()
    assert sorted(after) == sorted(({*before} - {"r0004", "r0005"}) | {"r0900"})
    assert after["r0001"]["query"] == "a longer edited question" and after["r0002"]["query"] == "Q"
    assert after["r0900"]["date"] == OTHER_DAY
    for run_id in ("r0001", "r0002", "r0500", "r0900"):
        path = Path(after[run_id]["run_dir"]) / "run.json"
        assert (after[run_id]["file_mtime_ns"], after[run_id]["file_size"]) == (path.stat().st_mtime_ns, path.stat().st_size)
    # 손대지 않은 run 의 행은 글자 그대로다(다시 적지 않았다 - indexed_at 까지 같다)
    for run_id in sorted({*before} - {"r0001", "r0002", "r0004", "r0005", "r0500"}):
        assert after[run_id] == before[run_id], run_id
    # 호출 원장도 따라온다 - 줄어든 run 은 줄고, 지워진 run 의 행은 남지 않는다
    calls = _call_counts()
    assert calls["r0500"] == 1 and calls["r0900"] == 1 and "r0004" not in calls and "r0005" not in calls
    assert sum(calls.values()) == 12 - 2 + 1 + 1
    # 그 뒤의 sync 는 다시 아무것도 적지 않는다
    assert db.sync_runs() == {"indexed": 0, "skipped": 12, "errors": 0, "deleted": 0, "scanned": 12}
    assert _rows() == after


def test_many_deleted_runs_are_pruned_in_chunks(runs, monkeypatch):
    _fill(runs, 0, 40)
    _write(runs, "r0700", calls=2)
    db.sync_runs()
    for i in range(0, 33):
        shutil.rmtree(runs / DAY / f"run_r{i:04d}")
    monkeypatch.setattr(db, "_STAMP_CHUNK", 10)
    with _statements() as seen:
        counts = db.sync_runs()
    assert counts == {"indexed": 0, "skipped": 8, "errors": 0, "deleted": 33, "scanned": 8}
    assert sorted(_rows()) == [*(f"r{i:04d}" for i in range(33, 40)), "r0700"]
    assert sorted(_call_counts()) == sorted(_rows())
    deletes = [s for s in seen if s.upper().startswith("DELETE")]
    assert len(deletes) == 2 * 4, deletes               # 33개 = 10개 묶음 넷, 묶음마다 원장 · run 한 문장씩


def test_prune_off_and_recent_only_never_delete(runs):
    _fill(runs, 0, 6)
    db.sync_runs()
    shutil.rmtree(runs / DAY / "run_r0000")
    assert db.sync_runs(prune=False)["deleted"] == 0 and "r0000" in _rows()
    assert db.sync_runs(recent_only=True)["deleted"] == 0 and "r0000" in _rows()
    assert db.sync_runs()["deleted"] == 1 and "r0000" not in _rows()


def test_the_same_run_id_in_two_date_folders_keeps_the_last_one_as_before(runs):
    """같은 id 가 두 날짜 폴더에 있으면(손으로 옮긴 폴더) 뒤 폴더의 것이 남는다 - 둘의 지문이 달라 sync 마다 둘 다 다시 적는다(예전과 같다)."""
    _write(runs, "rdup", day=DAY, query="first")
    _write(runs, "rdup", day=OTHER_DAY, query="second, later folder")
    for _ in range(2):
        counts = db.sync_runs()
        assert counts["indexed"] == 2 and counts["skipped"] == 0 and counts["errors"] == 0
        rows = _rows()
        assert list(rows) == ["rdup"] and rows["rdup"]["query"] == "second, later folder" and rows["rdup"]["date"] == OTHER_DAY


def test_a_rejected_row_keeps_its_old_copy_and_does_not_stop_the_others(runs, monkeypatch):
    _fill(runs, 0, 4)
    db.sync_runs()
    for i in range(4):
        _write(runs, f"r{i:04d}", query=f"edited {i}")
    real = db._run_row

    def picky(run_id, path, doc, st):
        if run_id == "r0002":
            raise sa.exc.DataError("INSERT", {}, Exception("unsupported Unicode escape sequence"))
        return real(run_id, path, doc, st)

    monkeypatch.setattr(db, "_run_row", picky)
    assert db.sync_runs() == {"indexed": 3, "skipped": 0, "errors": 1, "deleted": 0, "scanned": 4}
    rows = _rows()
    assert [rows[f"r{i:04d}"]["query"] for i in range(4)] == ["edited 0", "edited 1", "q", "edited 3"]
    # 거절된 파일은 지문이 옛것이라 다음 sync 가 다시 본다
    monkeypatch.setattr(db, "_run_row", real)
    assert db.sync_runs() == {"indexed": 1, "skipped": 3, "errors": 0, "deleted": 0, "scanned": 4}
    assert _rows()["r0002"]["query"] == "edited 2"


# ── 바인딩 경계 ───────────────────────────────────────────────────────────
def test_every_write_is_still_preceded_by_a_binding_check(runs, monkeypatch):
    """다른 뿌리의 인덱스에 쓰지 않는 문(`_bind_workspace`)은 그대로다 - run 하나를 적기 전마다, 그리고 지우기 · 마지막 표지 앞에 다시 확인한다."""
    _fill(runs, 0, 6)
    db.sync_runs()
    _write(runs, "r0001", query="edited")
    _write(runs, "r0300")
    shutil.rmtree(runs / DAY / "run_r0005")
    events: list[str] = []
    real = db._bind_workspace

    def bind(conn, expected_workspace_id=None):
        events.append("bind")
        return real(conn, expected_workspace_id)

    monkeypatch.setattr(db, "_bind_workspace", bind)
    engine = db.engine()

    def before(conn, cursor, statement, parameters, context, executemany):
        head = " ".join(statement.split()).upper()
        if head.startswith(("INSERT INTO RUNS", "DELETE FROM RUNS", "UPDATE APP_STATE", "INSERT INTO APP_STATE")):
            events.append("write")

    sa.event.listen(engine, "before_cursor_execute", before)
    try:
        counts = db.sync_runs()
    finally:
        sa.event.remove(engine, "before_cursor_execute", before)
    assert counts == {"indexed": 2, "skipped": 4, "errors": 0, "deleted": 1, "scanned": 6}
    assert events[0] == "bind" and "write" in events
    # 쓰기 묶음(run 하나의 지우고-넣기, 지워진 run 의 정리, 마지막 표지)마다 바로 앞에 확인이 선다
    groups = "".join("b" if e == "bind" else "w" for e in events).split("b")
    assert groups[0] == "" and all(len(g) <= 2 for g in groups), events
    assert events.count("bind") >= 1 + 2 + 1 + 1          # 시작 · 바뀐 파일 둘 · 지우기 · 마지막 표지


def test_a_binding_refusal_in_the_middle_writes_nothing_more_for_that_file(runs, monkeypatch):
    _fill(runs, 0, 3)
    db.sync_runs()
    for i in range(3):
        _write(runs, f"r{i:04d}", query=f"edited {i}")
    real = db._bind_workspace
    calls = {"n": 0}

    def bind(conn, expected_workspace_id=None):
        calls["n"] += 1
        if calls["n"] == 3:             # 시작(1) · r0000(2) 뒤, r0001 을 적기 직전의 확인
            raise db.WorkspaceBindingError("Index is bound to another workspace; using file mode")
        return real(conn, expected_workspace_id)

    monkeypatch.setattr(db, "_bind_workspace", bind)
    assert db.sync_runs() == {"indexed": 2, "skipped": 0, "errors": 1, "deleted": 0, "scanned": 3}
    rows = _rows()
    assert [rows[f"r{i:04d}"]["query"] for i in range(3)] == ["edited 0", "q", "edited 2"]
