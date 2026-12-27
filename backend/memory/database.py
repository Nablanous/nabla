"""기억 저장소의 데이터베이스 — **SQLite 가 기본이고 PostgreSQL 은 Team · 클라우드 등급이다**(D175, 2026-10-13 제품 결정).

- `NABLA_DATABASE_URL` 이 **PostgreSQL** 이면 기억은 그 데이터베이스에 산다(Nabla 의 인덱스 DB — D114 · D155 의 규칙 그대로, 호스티드 URL 은
  거절). pgvector 가 있으면 의미 검색이 pgvector 를 탄다.
- 그 밖(미설정 · SQLite 인덱스)은 데이터 뿌리의 `memory/memory.sqlite` — SQLite 파일 하나, 설치가 없다. 서버가 뜰 때(못 했으면 처음 쓸 때 — D470)
  같은 Alembic 마이그레이션(`migrations/`)으로 표를 만든다. 키워드 검색은 FTS5, 의미 검색(제공자를 켰을 때)은 BLOB 벡터 + 프로세스 안 코사인이다.
  이전 판의 `memory/memory.db` 가 남아 있는 설치는 처음 열 때 SQLite 백업 API 로 WAL 변경분까지 합쳐 `memory/memory.sqlite` 로 무중단 이전하고
  예전 파일은 `.db` 확장자 충돌(Windows 의 ANSYS 등)을 피하도록 `memory.db.migrated` 로 옮겨 둔다.

두 백엔드는 같은 저장소 코드(`backend/memory/store.py`)를 지나고, 다른 자리는 `dialect` 로 가른다. SQLite 의 쓰기 트랜잭션은
`BEGIN IMMEDIATE` 로 연다(`IMMEDIATE` 실행 옵션) — 쓰는 쪽을 처음부터 줄 세워, Postgres 의 권고 잠금 · `FOR UPDATE` 가 하던 일(확인과 변경
사이에 다른 쓰기가 끼지 않게)을 한다. 서버와 CLI run 이 같은 파일을 쓰므로 WAL 로 연다. 외래 키(`ON DELETE CASCADE`)는 연결마다 켠다.
"""
from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Optional

import sqlalchemy as sa
from sqlalchemy import event

from backend import db

_log = logging.getLogger("nabla.memory")

FOLDER = "memory"
FILE = "memory.sqlite"
LEGACY_FILE = "memory.db"
BUSY_SECONDS = 5.0                 # 다른 쓰기가 잡은 잠금을 기다리는 상한 — 넘으면 그 호출은 503(기억은 선택 기능이다)
#: SQLite 쓰기 트랜잭션을 `BEGIN IMMEDIATE` 로 여는 실행 옵션 — `writing(engine)` 이 붙인다
IMMEDIATE = "nabla_sqlite_immediate"

_lock = threading.Lock()
_local: Optional[sa.Engine] = None
_local_url: Optional[str] = None
_head: Optional[str] = None


def team_database() -> bool:
    """기억이 Nabla 의 PostgreSQL(Team · 클라우드 등급)에 사는가. 아니면 로컬 SQLite 파일이다."""
    u = db.url()
    if not u:
        return False
    try:
        return sa.engine.make_url(u).get_backend_name() == "postgresql"
    except Exception:  # noqa: BLE001 — 꼴이 틀린 URL 은 인덱스도 못 쓴다. 기억은 로컬 파일로 돈다
        return False


def local_path() -> Path:
    """로컬 SQLite 파일의 자리 — 데이터 뿌리 아래(레포 체크아웃이면 `.gitignore` 의 `/memory/` 가 잡는다)."""
    from backend import storage

    return storage.root() / FOLDER / FILE


def legacy_local_path() -> Path:
    """이전 판의 로컬 SQLite 파일(`memory/memory.db`) — Windows 의 `.db` 확장자 충돌을 피하려 `memory.sqlite` 로 옮겼다."""
    from backend import storage

    return storage.root() / FOLDER / LEGACY_FILE


def _safe_is_file(path: Any) -> Optional[bool]:
    try:
        return bool(path.is_file())
    except OSError:                  # 폴더에 접근할 수 없다(Windows 권한 등) — 상태 라우트가 500 이 되지 않고, 모른다(None)고 말한다
        return None


def engine() -> sa.Engine:
    """기억의 엔진 — Team 데이터베이스면 Nabla 의 인덱스 엔진(`db.engine()`), 아니면 로컬 SQLite 엔진(처음 부를 때 만들고 마이그레이션한다)."""
    return db.engine() if team_database() else _local_engine()


@contextlib.contextmanager
def begin() -> Iterator[sa.Connection]:
    """쓰기 트랜잭션 하나(SQLite 면 `BEGIN IMMEDIATE`)."""
    with writing(engine()).begin() as conn:
        yield conn


def writing(eng: sa.Engine) -> sa.Engine:
    """쓰기 트랜잭션용 엔진 — SQLite 면 `BEGIN IMMEDIATE` 로 연다(같은 풀을 쓴다). PostgreSQL 은 그대로다(권고 잠금 · `FOR UPDATE`)."""
    return eng.execution_options(**{IMMEDIATE: True}) if eng.dialect.name == "sqlite" else eng


def describe() -> dict[str, Any]:
    """상태 라우트의 저장소 칸 — 백엔드와(로컬이면) 파일 자리, 그 파일이 지금 있는가(`exists`, D470 — 로컬 SQLite 만의 칸이다: 파일은
    서버 기동 때(못 했으면 처음 쓸 때) 만들어지므로 만들지 못한 설치에서는 없을 수 있고, Memory 탭의 빈 화면이 파일이 없다는 것(`that is missing`)을
    말하는 근거다). 파일을 들여다볼 수 없으면(접근 오류) `None` 이다 — 볼 수 없다는 것은 없다는 증거가 아니라서 `False` 로 말하지 않는다.
    비밀번호가 든 URL 은 싣지 않는다."""
    if team_database():
        return {"backend": "postgresql", "path": None}
    path = local_path()
    exists = _safe_is_file(path)
    if exists is False and isinstance(path, Path):
        legacy = path.with_name(LEGACY_FILE)
        if legacy != path and _safe_is_file(legacy) is True:
            return {"backend": "sqlite", "path": str(legacy), "exists": True}
    return {"backend": "sqlite", "path": str(path), "exists": exists}


def reset() -> None:
    """로컬 엔진을 버린다 — 시험 사이, 그리고 데이터 뿌리를 바꿔 다시 잡을 때."""
    global _local, _local_url
    with _lock:
        if _local is not None:
            _local.dispose()
        _local, _local_url = None, None


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _retire_legacy_file(legacy: Path) -> None:
    """이전 `memory.db` 를 `.db` 가 아닌 이름으로 옮겨 Windows 확장자 충돌을 막는다 — 실패해도 새 파일은 이미 준비됐으므로 무시한다."""
    archived = legacy.with_name(f"{LEGACY_FILE}.migrated")
    if archived.exists():
        archived = legacy.with_name(f"{LEGACY_FILE}.migrated.{int(time.time())}")
    try:
        legacy.replace(archived)
    except OSError:
        return
    for suffix in ("-wal", "-shm"):
        _unlink_quiet(legacy.with_name(f"{LEGACY_FILE}{suffix}"))


def _place_without_overwrite(tmp: Path, target: Path) -> bool:
    """`tmp` 를 `target` 자리에 덮어쓰지 않고 옮긴다 — 다른 프로세스가 먼저 옮겼으면 `False`."""
    try:
        os.link(tmp, target)
    except FileExistsError:
        _unlink_quiet(tmp)
        return False
    except OSError:
        if target.exists():
            _unlink_quiet(tmp)
            return False
        os.replace(tmp, target)
        return True
    _unlink_quiet(tmp)
    return True


def _migrate_legacy_file(target: Path) -> Path:
    """이전 판의 `memory.db` 가 있고 `memory.sqlite` 가 아직 없으면 SQLite 백업 API 로 WAL 변경분까지 안전하게 옮긴다.
    실패하면 임시 파일을 지우고 기존 `memory.db` 를 그대로 열어 기존 기억이 빈 파일 뒤에 가려지지 않게 한다."""
    if target.exists():
        return target
    legacy = target.with_name(LEGACY_FILE)
    if legacy == target or not _safe_is_file(legacy):
        return target
    tmp = target.with_name(f"{FILE}.migrating.{os.getpid()}.{threading.get_ident()}.tmp")
    src: Optional[sqlite3.Connection] = None
    dst: Optional[sqlite3.Connection] = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(legacy), timeout=BUSY_SECONDS)
        dst = sqlite3.connect(str(tmp), timeout=BUSY_SECONDS)
        src.backup(dst)
        check = dst.execute("PRAGMA quick_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise sqlite3.DatabaseError("quick_check failed")
        dst.close()
        dst = None
        src.close()
        src = None
        moved = _place_without_overwrite(tmp, target)
        if moved:
            _retire_legacy_file(legacy)
            _log.info("memory: migrated legacy %s to %s", LEGACY_FILE, FILE)
        return target
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 기존 파일을 그대로 열어 데이터 손실을 막는다
        for conn in (dst, src):
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
        for suffix in ("", "-wal", "-shm"):
            _unlink_quiet(tmp.with_name(f"{tmp.name}{suffix}"))
        _log.warning("memory: legacy migration skipped (%s); keeping %s", type(exc).__name__, LEGACY_FILE)
        return target if _safe_is_file(target) else legacy


def _local_engine() -> sa.Engine:
    global _local, _local_url
    target = local_path()
    with _lock:
        path = _migrate_legacy_file(target)
        url = f"sqlite:///{path.as_posix()}"
        if _local is not None and _local_url == url:
            return _local
        if _local is not None:
            _local.dispose()
            _local, _local_url = None, None
        path.parent.mkdir(parents=True, exist_ok=True)
        eng = sa.create_engine(url, future=True, connect_args={"check_same_thread": False, "timeout": BUSY_SECONDS})
        configure_sqlite(eng, wal=True)
        migrate(eng, url)
        _local, _local_url = eng, url
        return eng


def configure_sqlite(eng: sa.Engine, *, wal: bool = False) -> None:
    """SQLAlchemy 문서의 pysqlite 조리법 — 드라이버가 BEGIN 을 몰래 내지 않게 하고(`isolation_level = None`) 트랜잭션을 SQLAlchemy 가 연다.
    쓰기는 `BEGIN IMMEDIATE`, 읽기는 `BEGIN`(WAL 에서 읽기는 쓰기를 막지 않는다). 외래 키는 연결마다 켠다(SQLite 의 기본은 꺼짐)."""

    @event.listens_for(eng, "connect")
    def _on_connect(dbapi_connection, _record):           # noqa: ANN001 — DBAPI 연결
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute(f"PRAGMA busy_timeout = {int(BUSY_SECONDS * 1000)}")
            if wal:
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA temp_store = MEMORY")
                cursor.execute("PRAGMA cache_size = -16384")
                cursor.execute("PRAGMA mmap_size = 67108864")
        finally:
            cursor.close()

    @event.listens_for(eng, "begin")
    def _on_begin(conn):                                   # noqa: ANN001 — sa.Connection
        conn.exec_driver_sql("BEGIN IMMEDIATE" if conn.get_execution_options().get(IMMEDIATE) else "BEGIN")


def _revision_on(conn: sa.Connection) -> Optional[str]:
    if not sa.inspect(conn).has_table("alembic_version"):
        return None
    return conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()


def _revision(eng: sa.Engine) -> Optional[str]:
    with eng.connect() as conn:
        return _revision_on(conn)


def migrate(eng: sa.Engine, url: str) -> None:
    """로컬 SQLite 파일에 같은 Alembic 마이그레이션(`upgrade head`)을 건다 — 표 · FTS5 색인 · 트리거가 생긴다. 이미 최신이면 아무것도 안 한다.
    그 뒤 임베딩 표(`ensure_memory_vectors`) — SQLite 는 평범한 표라 늘 만든다(제공자를 켜기 전에는 비어 있다)."""
    global _head
    from alembic import command

    if _head is None:
        _head = db.head_revision()
    if _revision(eng) != _head:             # 이미 최신이면 Alembic 을 띄우지 않는다(서버 · CLI 의 첫 기억 호출이 가볍게)
        cfg = db._alembic_config()
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))     # configparser 의 보간 — `%` 는 두 번 적는다
        try:
            with db.ALEMBIC_LOCK, writing(eng).connect() as conn, db.migration_transaction(conn):
                if _revision_on(conn) != _head:
                    cfg.attributes["connection"] = conn
                    command.upgrade(cfg, "head")
                db.ensure_memory_vectors(conn)
                return
        except Exception:
            # 서버와 CLI run 이 같은 새 파일을 동시에 처음 열면 늦은 쪽의 CREATE 가 실패한다 — 앞선 쪽이 끝냈으면 그대로 간다
            if _revision(eng) != _head:
                raise
    with writing(eng).begin() as conn:
        db.ensure_memory_vectors(conn)
