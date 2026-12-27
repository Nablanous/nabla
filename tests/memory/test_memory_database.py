"""로컬 SQLite 기억 파일의 마이그레이션(D175 — 기본 저장소가 데이터 뿌리의 SQLite 파일이다). DB 서버 없이 시험 폴더의 파일로 돈다."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import database as memory_database


def _engine(path, *, wal: bool = False):
    url = f"sqlite:///{path.as_posix()}"
    eng = sa.create_engine(url)
    memory_database.configure_sqlite(eng, wal=wal)
    return eng, url


def test_alembic_runs_one_at_a_time_in_a_process(monkeypatch, tmp_path):
    """Alembic 의 `context` · `op` 는 모듈 전역 프록시다 — 인덱스 DB 의 `db.upgrade` 와 기억 파일의 `database.migrate` 는 같은 잠금
    (`db.ALEMBIC_LOCK`) 아래에서만 Alembic 을 부른다. 두 스레드가 겹쳐 띄우면 멈추거나 한쪽 문장이 다른 쪽 연결로 간다(인덱스를 SQLite 로 둔
    개발 설정에서 서버 기동의 인덱스 마이그레이션과 첫 기억 호출이 겹칠 수 있다)."""
    from alembic import command

    held: list[bool] = []
    real = command.upgrade

    def spy(cfg, rev):
        held.append(db.ALEMBIC_LOCK.locked())
        return real(cfg, rev)

    monkeypatch.setattr(command, "upgrade", spy)
    eng, url = _engine(tmp_path / "memory.db")
    try:
        memory_database.migrate(eng, url)
        assert memory_database._revision(eng) == db.head_revision()
    finally:
        eng.dispose()
    monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'index.db').as_posix()}")
    db.reset()
    try:
        db.upgrade()
    finally:
        db.reset()
    assert held == [True, True]


def test_a_failed_first_migration_is_fine_when_another_process_finished_it(monkeypatch, tmp_path):
    """서버와 CLI run 이 같은 새 파일을 동시에 처음 열면 늦은 쪽의 CREATE 가 실패한다 — 리비전을 다시 재서 앞선 쪽이 끝냈으면 그대로 간다.
    끝나지 않은 실패는 그대로 올린다(저장소가 `MemoryUnavailable` 로 바꿔 기억만 끈다)."""
    from alembic import command

    real = command.upgrade

    def other_process_won(cfg, rev):
        real(cfg, rev)                                         # 다른 프로세스가 먼저 끝냈다
        conn = cfg.attributes.get("connection")
        if conn is not None:
            conn.commit()
        raise sa.exc.OperationalError("CREATE TABLE memory_entries", {}, Exception("table memory_entries already exists"))

    monkeypatch.setattr(command, "upgrade", other_process_won)
    eng, url = _engine(tmp_path / "raced.db")
    try:
        memory_database.migrate(eng, url)
        assert memory_database._revision(eng) == db.head_revision()
        assert sa.inspect(eng).has_table("memory_vectors")     # 그 뒤의 임베딩 표도 만든다
    finally:
        eng.dispose()

    def disk_full(cfg, rev):
        raise OSError("disk full")

    monkeypatch.setattr(command, "upgrade", disk_full)
    eng, url = _engine(tmp_path / "broken.db")
    try:
        with pytest.raises(OSError, match="disk full"):
            memory_database.migrate(eng, url)
    finally:
        eng.dispose()


def test_legacy_memory_db_migrates_with_wal_frames_to_memory_sqlite(monkeypatch, tmp_path, memory_on):
    """이전 판의 `memory/memory.db` (WAL 미체크포인트 행 포함)를 처음 열 때 `memory/memory.sqlite` 로 손실 없이 옮기고,
    Windows `.db` 확장자 충돌을 피하도록 구 파일은 `memory.db.migrated` 로 치운다."""
    import sqlite3
    from backend import storage
    from backend.memory import store as store_mod
    from backend.memory.models import Caller, WriteRequest

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)

    legacy = tmp_path / "memory" / "memory.db"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    eng, url = _engine(legacy, wal=True)
    try:
        memory_database.migrate(eng, url)
    finally:
        eng.dispose()

    # WAL 모드로 직접 행을 넣고 체크포인트하지 않은 상태(별도 reader 가 WAL 을 잡아 두어도 backup 이 포함해야 한다)
    legacy_id = "mem_" + "a" * 32
    legacy_rev = "rev_" + "b" * 32
    writer = sqlite3.connect(str(legacy))
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.execute(
        "INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, origin, version, created_at, updated_at) "
        "VALUES (?, 'personal', 'semantic', 'confirmed', 'Remember pytest worktree rule', 'h1', '[]', 0.5, 1, 'human', 1, '2026-12-01 00:00:00', '2026-12-01 00:00:00')",
        (legacy_id,),
    )
    writer.execute(
        "INSERT INTO memory_revisions (revision_id, memory_id, version, body, body_hash, status, tags, importance, recorded_at, temporal_origin, operation) "
        "VALUES (?, ?, 1, 'Remember pytest worktree rule', 'h1', 'confirmed', '[]', 0.5, '2026-12-01 00:00:00', 'write_time', 'create')",
        (legacy_rev, legacy_id),
    )
    writer.execute("UPDATE memory_entries SET latest_revision_id = ? WHERE id = ?", (legacy_rev, legacy_id))
    writer.commit()
    # reader 를 열어 둔 채 writer 를 닫아 WAL 파일이 체크포인트되지 않고 남게 한다
    wal_holder = sqlite3.connect(str(legacy))
    wal_holder.execute("BEGIN")
    wal_holder.execute("SELECT COUNT(*) FROM memory_entries").fetchone()
    writer.close()
    assert (tmp_path / "memory" / "memory.db-wal").stat().st_size > 0
    wal_holder.close()

    # 열기 전 describe() 는 아직 남아 있는 legacy 파일을 정확히 보고한다
    assert memory_database.describe() == {"backend": "sqlite", "path": str(legacy), "exists": True}

    try:
        s = store_mod.MemoryStore(embedder=None)
        found = s.read(Caller(kind="human"), legacy_id)
        assert found["body"] == "Remember pytest worktree rule"
        target = tmp_path / "memory" / "memory.sqlite"
        assert target.is_file()
        assert not legacy.exists()
        assert (tmp_path / "memory" / "memory.db.migrated").is_file()
        assert memory_database.describe() == {"backend": "sqlite", "path": str(target), "exists": True}
        # 마이그레이션 뒤 새 쓰기도 정상 동작한다
        added = s.write(Caller(kind="human"), WriteRequest(scope="personal", body="New sqlite memory"))
        assert s.read(Caller(kind="human"), added["id"])["body"] == "New sqlite memory"
    finally:
        memory_database.reset()
        db.reset()


def test_existing_memory_sqlite_wins_over_stray_legacy_db(monkeypatch, tmp_path, memory_on):
    """`memory.sqlite` 가 이미 있으면 옆에 남은 `memory.db` 를 덮어쓰지 않고 그대로 `memory.sqlite` 를 쓴다."""
    from backend import storage
    from backend.memory import store as store_mod
    from backend.memory.models import Caller, WriteRequest

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)

    try:
        s = store_mod.MemoryStore(embedder=None)
        saved = s.write(Caller(kind="human"), WriteRequest(scope="personal", body="Canonical sqlite entry"))
        memory_database.reset()
        stray = tmp_path / "memory" / "memory.db"
        stray.write_bytes(b"not-a-sqlite-file")
        assert store_mod.MemoryStore(embedder=None).read(Caller(kind="human"), saved["id"])["body"] == "Canonical sqlite entry"
        assert stray.read_bytes() == b"not-a-sqlite-file"
    finally:
        memory_database.reset()
        db.reset()


def test_failed_legacy_migration_falls_back_to_legacy_without_losing_data(monkeypatch, tmp_path, memory_on, caplog):
    """이전 중 오류가 나면 임시 파일을 지우고 기존 `memory.db` 를 그대로 열어 기존 기억을 가리지 않는다."""
    import logging
    import sqlite3
    from backend import storage
    from backend.memory import store as store_mod
    from backend.memory.models import Caller

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)

    legacy = tmp_path / "memory" / "memory.db"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    eng, url = _engine(legacy)
    try:
        memory_database.migrate(eng, url)
    finally:
        eng.dispose()

    def broken_place(tmp_file, target_file):
        raise OSError("disk full at C:/secret-path")

    monkeypatch.setattr(memory_database, "_place_without_overwrite", broken_place)
    try:
        with caplog.at_level(logging.WARNING, logger="nabla.memory"):
            st = store_mod.MemoryStore(embedder=None).status()
        assert st["available"] is True
        assert legacy.is_file()
        assert not (tmp_path / "memory" / "memory.sqlite").exists()
        assert not list((tmp_path / "memory").glob("*.tmp"))
        logs = " ".join(r.getMessage() for r in caplog.records if r.name == "nabla.memory")
        assert "OSError" in logs and "secret-path" not in logs
    finally:
        memory_database.reset()
        db.reset()
