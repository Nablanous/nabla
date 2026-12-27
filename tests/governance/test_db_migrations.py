"""Alembic 마이그레이션 ⟺ `backend.db.metadata` 가 같은 표를 만든다(D114).

표를 고칠 때 한쪽만 고치는 사고를 잡는다 — `create_all`(테스트)과 `upgrade`(실제 설치)가 다른 스키마를
만들면 테스트는 초록인데 설치본이 깨진다. 방언은 SQLite 지만 열 이름·NULL 허용·표 이름은 방언과 무관하다.
"""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from backend import db


@pytest.fixture
def migrated(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    rev = db.upgrade()
    yield rev
    db.reset()


def _columns(insp: sa.Inspector, table: str) -> dict[str, bool]:
    return {c["name"]: bool(c["nullable"]) for c in insp.get_columns(table)}


def test_migration_head_matches_metadata(migrated):
    assert migrated == db.head_revision() == db.current_revision()
    insp = sa.inspect(db.engine())
    # SQLite 의 기억 키워드 색인(FTS5 가상 표 `memory_revision_fts` 와 그 그림자 표)은 메타데이터의 표가 아니다 — Postgres 의 GIN 색인과 같은
    # 자리이고 0005 가 SQLite 에서만 만든다(D175 의 두 백엔드). 항목마다의 옛 색인은 0011 이 걷었다
    tables = {t for t in insp.get_table_names() if t != "memory_revision_fts" and not t.startswith("memory_revision_fts_")} - {"alembic_version"}
    assert tables == set(db.metadata.tables), "표 목록이 다르다 — migrations/versions 와 db.metadata 를 같이 고쳐라"
    for name, table in db.metadata.tables.items():
        expected = {c.name: bool(c.nullable) for c in table.columns}
        assert _columns(insp, name) == expected, f"{name}: 열 이름·NULL 허용이 다르다"
        have = {ix["name"] for ix in insp.get_indexes(name)}
        want = {ix.name for ix in table.indexes}
        assert want <= have, f"{name}: 인덱스가 빠졌다 — {want - have}"


def test_alembic_has_single_head():
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(db._alembic_config()).get_heads()
    assert len(heads) == 1, f"Alembic 리비전 분기가 생겼다(단일 head 여야 한다): {heads}"
    assert heads[0] == db.head_revision()


def test_upgrade_is_idempotent(migrated):
    assert db.upgrade() == migrated


def _upgrade_to_0007(url: str) -> sa.Engine:
    from alembic import command

    eng = sa.create_engine(url, future=True, connect_args={"check_same_thread": False})
    from backend.memory import database as memdb

    memdb.configure_sqlite(eng, wal=False)
    cfg = db._alembic_config()
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    with db.ALEMBIC_LOCK, memdb.writing(eng).begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0007")
    return eng


def _assert_memory_captures_matches_metadata(eng: sa.Engine) -> None:
    insp = sa.inspect(eng)
    table = db.metadata.tables["memory_captures"]
    expected = {c.name: bool(c.nullable) for c in table.columns}
    assert _columns(insp, "memory_captures") == expected
    have = {ix["name"] for ix in insp.get_indexes("memory_captures")}
    want = {ix.name for ix in table.indexes}
    assert want <= have


@pytest.mark.parametrize("with_index", [False, True], ids=["table_without_index", "table_and_index"])
@pytest.mark.parametrize("via", ["memory_migrate", "db_upgrade"])
def test_0008_recovers_from_partial_sqlite_upgrade(tmp_path, monkeypatch, with_index, via):
    """중단된 SQLite 마이그레이션이 0007 리비전에 `memory_captures` 표(인덱스 있음 · 없음)를 남겼어도 `upgrade head` 가 복구한다."""
    from backend.memory import database as memdb

    url = f"sqlite:///{(tmp_path / f'partial_{via}_{with_index}.db').as_posix()}"
    eng = _upgrade_to_0007(url)
    try:
        assert memdb._revision(eng) == "0007"
        assert not sa.inspect(eng).has_table("memory_captures")
        with memdb.writing(eng).begin() as conn:
            db.memory_captures.create(conn)
            if not with_index:
                conn.exec_driver_sql("DROP INDEX ix_memory_captures_state")
        assert memdb._revision(eng) == "0007"
        assert sa.inspect(eng).has_table("memory_captures")
        have_idx = {ix["name"] for ix in sa.inspect(eng).get_indexes("memory_captures")}
        assert ("ix_memory_captures_state" in have_idx) is with_index

        if via == "memory_migrate":
            memdb.migrate(eng, url)
            assert memdb._revision(eng) == db.head_revision()
            _assert_memory_captures_matches_metadata(eng)
        else:
            monkeypatch.setenv(db.ENV_URL, url)
            db.reset()
            try:
                assert db.upgrade() == db.head_revision()
                assert db.current_revision() == db.head_revision()
                _assert_memory_captures_matches_metadata(db.engine())
            finally:
                db.reset()
    finally:
        eng.dispose()


def test_0008_rejects_mismatched_existing_memory_captures_table_on_sqlite(tmp_path):
    """이미 있는 `memory_captures` 표의 열이 0008 스키마와 다르면 조용히 넘기지 않고 거절한다."""
    from backend.memory import database as memdb

    url = f"sqlite:///{(tmp_path / 'bad_0008.db').as_posix()}"
    eng = _upgrade_to_0007(url)
    try:
        with memdb.writing(eng).begin() as conn:
            conn.exec_driver_sql("CREATE TABLE memory_captures (capture_id VARCHAR(40) PRIMARY KEY, bogus TEXT)")
        with pytest.raises(RuntimeError, match="unexpected columns"):
            memdb.migrate(eng, url)
        assert memdb._revision(eng) == "0007"
    finally:
        eng.dispose()


def test_local_memory_migrate_is_transactional_on_sqlite(tmp_path, monkeypatch):
    """로컬 SQLite 기억 마이그레이션(`memory.database.migrate`)은 쓰기 트랜잭션 안에서 돌아, 도중 실패 시 표 생성까지 함께 롤백된다."""
    from alembic import op as alembic_op
    from backend.memory import database as memdb

    url = f"sqlite:///{(tmp_path / 'tx_0008.db').as_posix()}"
    eng = _upgrade_to_0007(url)
    try:
        real_create_index = alembic_op.create_index

        def boom(name, *args, **kwargs):
            if name == "ix_memory_captures_state":
                raise RuntimeError("interrupted after create_table")
            return real_create_index(name, *args, **kwargs)

        monkeypatch.setattr(alembic_op, "create_index", boom)
        with pytest.raises(RuntimeError, match="interrupted after create_table"):
            memdb.migrate(eng, url)
        assert memdb._revision(eng) == "0007"
        assert not sa.inspect(eng).has_table("memory_captures")

        monkeypatch.setattr(alembic_op, "create_index", real_create_index)
        memdb.migrate(eng, url)
        assert memdb._revision(eng) == db.head_revision()
        _assert_memory_captures_matches_metadata(eng)
    finally:
        eng.dispose()
