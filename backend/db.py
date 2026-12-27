"""Postgres 인덱스·원장(D114) — **파일이 정본이고 이 모듈은 파생층이다.**

`NABLA_DATABASE_URL` 이 비어 있으면 아무 일도 하지 않는다(파일 모드, 2026-09 이전과 같다).
설정되면 `runs/<날짜>/run_<id>/run.json` 과 `runs/chat/sessions/*.json` 을 읽어 표에 옮겨 적고,
목록·집계·usage 가 디렉터리 스캔 대신 SQL 을 탄다. run.json 과 세션 파일은 그대로 남고 계속
쓰인다 — 이 DB 는 언제든 `nabla db sync` 로 전량 재생성되며, 지워도 데이터가 사라지지 않는다.

세 규칙.

1. **DB 가 죽어도 실행·조회는 죽지 않는다.** 연결 실패는 경고 한 줄과 파일 모드 폴백이다
   (`available()` 이 실패를 짧게 기억해 요청마다 재시도하지 않는다). `/health` 가 상태를 낸다.
2. **인덱스 쓰기는 항상 best-effort 다.** run 이 끝난 뒤 `index_run` 이 실패해도 run 은 성공이다.
   빠진 것은 서버 기동 시 `startup()` 과 주기 `sync_runs(recent_only=True)` 가 메꾼다.
3. **표는 파일의 사영이다.** 열은 run.json 의 값을 옮겨 적은 것이고 `doc` 이 전문이다. 파일 모드와
   같은 답을 내야 하므로 시각(`ts`)은 run.json 의 문자열 그대로 두고 문자열로 비교한다.

스키마는 Alembic(`alembic.ini`·`migrations/`)이 관리한다. 테스트는 `create_all()` 로 SQLite 에 같은
표를 만들고, `tests/governance/test_db_migrations.py` 가 마이그레이션 결과와 이 메타데이터의 어긋남을
잡는다. 표를 고치면 **둘 다** 고친다.

⚠️ **기억 표 셋(`memory_*`, D175)은 예외다 — 파생이 아니라 정본이다.** 기억 항목은 파일에 없고 이 표에만 있다.
`nabla db sync` 는 runs·세션만 다시 만들고 기억 표에는 손대지 않는다. 기억이 사는 데이터베이스는 둘 중 하나다(2026-10-13 제품
결정 — `backend/memory/database.py`): 이 URL 이 PostgreSQL 이면 이 DB(Team · 클라우드 등급 — 백업은 `pg_dump`), 아니면 데이터 뿌리의
SQLite 파일 `memory/memory.sqlite`(기본 — 백업은 그 파일의 사본; 이전 `memory/memory.db` 는 처음 열 때 자동 이전). 그곳을 지우면 기억을 잃는다. 저장소 코드는 `backend/memory/` 에 있고
여기에는 표와 스키마 관리만 둔다 — 같은 메타데이터 · 마이그레이션이 두 백엔드에 표를 만든다.
"""
from __future__ import annotations

import contextlib
import importlib
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, TYPE_CHECKING

from backend import run_record, safepath
from backend.optional_modules import lazy

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

sa = lazy("sqlalchemy")
hosted_db = lazy("backend.hosted_db")
_schema = lazy("backend.db_schema")

try:
    tenancy = importlib.import_module("backend.tenancy")
except ModuleNotFoundError as exc:
    # 공개판(OSS)에는 테넌시(MP1)가 없다 - 인덱스가 묶을 워크스페이스가 없으니 테넌시를 읽을 수 없을 때(`_tenancy_doc()` 가 None)와 같이 닫힌다. 그 안의 다른 import 실패는 감추지 않는다.
    if exc.name != "backend.tenancy":
        raise
    tenancy = None

_log = logging.getLogger("nabla.db")

ENV_URL = "NABLA_DATABASE_URL"
# 연결 실패를 기억하는 시간 — 그동안은 프로브 없이 파일 모드로 내려간다(요청마다 TCP 타임아웃을 기다리지 않게).
DOWN_TTL_SECONDS = 15.0
CONNECT_TIMEOUT_SECONDS = 3

MEMORY_SCOPES = ("personal", "task", "agent", "workspace", "org")
MEMORY_KINDS = ("semantic", "episodic")
MEMORY_STATUSES = ("inferred", "confirmed", "retired")
MEMORY_ORIGINS = ("human", "agent_api", "run_promotion", "import")
MEMORY_BODY_MAX = 4000
MEMORY_TEMPORAL_ORIGINS = ("explicit", "write_time", "legacy_unknown")
MEMORY_JOB_STATES = ("queued", "leased", "done", "failed", "paused", "cancelled")
MEMORY_ATTEMPT_STATES = ("intent", "ok", "error", "unknown")
MEMORY_RESERVATION_STATES = ("held", "settled", "released", "unknown")
#: 기억 링크의 관계 · 출처(D716, `backend/memory/graph.py`) — 마이그레이션 0007 의 CHECK 와 같은 값이다
MEMORY_LINK_RELATIONS = ("related", "supports", "contradicts", "supersedes", "derived_from", "part_of")
MEMORY_LINK_ORIGINS = ("human", "agent", "auto")
#: 정제 대기열의 상태(D718, `backend/memory/curator.py`) — 마이그레이션 0008 의 CHECK 와 같은 값이다
MEMORY_CAPTURE_STATES = ("queued", "running", "done", "failed", "skipped", "refused")
#: 잠근 기억의 읽기 요청(D785, `backend/memory/locks.py`) — 마이그레이션 0010 의 CHECK 와 같은 값이다
MEMORY_ACCESS_STATES = ("waiting", "allowed", "refused", "ended")


_SCHEMA_EXPORTS = {
    'metadata', 'JSONDoc', 'BigSerial', 'runs', 'run_calls',
    'chat_sessions', 'app_state', 'memory_entries', 'memory_sources',
    'memory_revisions', 'memory_jobs',
    'memory_job_attempts', 'memory_job_inputs', 'memory_budget_days', 'memory_budget_reservations', 'memory_requests',
    'memory_core_blocks', 'memory_core_revisions', 'memory_links', 'memory_captures', 'memory_sealed', 'memory_access',
    'memory_vectors', 'Vector',
}


def __getattr__(name: str) -> Any:
    if name in _SCHEMA_EXPORTS:
        return getattr(_schema, name)
    raise AttributeError(name)


# ── 엔진 ─────────────────────────────────────────────────────────────
_engine: Optional[Engine] = None
_engine_url: Optional[str] = None
_engine_lock = threading.RLock()
_sqlite_transaction_lock = threading.RLock()
_down_until = 0.0
_down_error: Optional[str] = None
# 연결 장애는 workspace가 아니라 URL에 묶인다. 기억에서 먼저 감지해도 인덱스 프로브가 보존한다.
_connection_down_url: Optional[str] = None
# 성공한 프로브도 짧게 기억한다 — 목록·집계가 요청마다 `SELECT 1` 을 한 번 더 보내지 않게.
UP_TTL_SECONDS = 5.0
_up_until = 0.0
_up_url: Optional[str] = None
_probe_context: Optional[tuple[str, Optional[str]]] = None
_probe_generation = 0
_bound_probe_state: Optional[tuple[Engine, str, str]] = None
TENANCY_WORKSPACE_KEY = "tenancy_workspace_id"
SYNC_MARKER_KEYS = ("runs_last_sync", "sessions_last_sync")


class WorkspaceBindingError(RuntimeError):
    """다른 뿌리의 인덱스는 읽기·쓰기·prune 전에 거절한다."""


def _tenancy_doc() -> dict[str, Any] | None:
    """MP1 의 테넌시 문서 - 읽을 수 없거나(`invalid` · `unavailable`) 테넌시가 없는 설치(공개판)면 None."""
    return tenancy.current() if tenancy is not None else None


def _tenancy_columns() -> dict[str, str]:
    doc = _tenancy_doc()
    if doc is None:
        raise WorkspaceBindingError("Invalid tenancy; use a valid identity before connecting the index")
    return {"org_id": doc["org"]["id"], "workspace_id": doc["workspace"]["id"]}


def _bind_workspace(conn: sa.Connection, expected_workspace_id: Optional[str] = None) -> None:
    """옛 행의 출처를 증명한 뒤 원자적으로 한 번 묶는다. NULL은 이 묶음의 소속이다(#37 T18)."""
    from backend import storage

    workspace_id = _tenancy_columns()["workspace_id"]
    if expected_workspace_id is not None and workspace_id != expected_workspace_id:
        raise WorkspaceBindingError("Workspace changed during index verification")

    existing = _workspace_binding(conn)
    if existing is None:
        if conn.dialect.name == "postgresql":
            # 첫 연결끼리만 줄을 세운다. 잠금 뒤 다시 읽어 먼저 이긴 쪽을 따른다.
            conn.execute(sa.text("LOCK TABLE app_state, runs, run_calls, chat_sessions IN SHARE ROW EXCLUSIVE MODE"))
            existing = _workspace_binding(conn)
        if existing is None:
            run_dirs = conn.execute(sa.select(_schema.runs.c.run_id, _schema.runs.c.run_dir)).all()
            session_ids = conn.execute(sa.select(_schema.chat_sessions.c.id)).scalars().all()
            for _, directory in run_dirs:
                if not directory or not Path(directory).is_absolute() or not safepath.inside(storage.runs_dir(), Path(directory)):
                    raise WorkspaceBindingError("Index has runs outside this data root; use a separate index or explicitly run `nabla db rebind`")
            for sid in session_ids:
                path = safepath.child(storage.runs_dir() / "chat" / "sessions", sid, ".json")
                if path is None or safepath.reserved_device_name(sid) or not path.is_file():
                    raise WorkspaceBindingError("Index sessions cannot be proven to belong to this data root; use a separate index or explicitly run `nabla db rebind`")
            orphan = conn.execute(sa.select(_schema.run_calls.c.id).outerjoin(_schema.runs, _schema.run_calls.c.run_id == _schema.runs.c.run_id)
                                  .where(_schema.runs.c.run_id.is_(None)).limit(1)).first()
            unknown_state = conn.execute(sa.select(_schema.app_state.c.key).where(
                _schema.app_state.c.key.not_in(SYNC_MARKER_KEYS)).limit(1)).first()
            if orphan is not None or (not run_dirs and not session_ids and unknown_state is not None):
                raise WorkspaceBindingError("Index ownership cannot be proven; use a separate index or explicitly run `nabla db rebind`")
            # 두 방언 모두 첫 연결은 트랜잭션 잠금 안이다. 충돌 처리도 두어 중복 주장을 덮지 않는다.
            if conn.dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert
            conn.execute(insert(_schema.app_state).values(key=TENANCY_WORKSPACE_KEY, updated_at=_now_iso(), value=workspace_id)
                         .on_conflict_do_nothing(index_elements=[_schema.app_state.c.key]))
            existing = _workspace_binding(conn)
    if existing != workspace_id:
        raise WorkspaceBindingError("Index is bound to another workspace; using file mode. Use a separate index or explicitly run `nabla db rebind`")


def url() -> Optional[str]:
    """`NABLA_DATABASE_URL` — 빈 문자열은 미설정과 같다(테스트 봉인이 빈 값으로 덮는다)."""
    v = (os.environ.get(ENV_URL) or "").strip()
    return v or None


def configured() -> bool:
    return url() is not None


def refusal() -> Optional[str]:
    """호스티드(Supabase) URL 이면 거절 사유(D155), 아니면 None. 로컬 인덱스는 프롬프트·답 본문을 표에 옮겨 적는다 —
    그것을 API 로 노출되는 스키마에 RLS 없이 올리는 설정 하나를 여기서 막는다(`backend/hosted_db.py`)."""
    return hosted_db.refusal(url())


def masked_url(u: Optional[str] = None) -> Optional[str]:
    """비밀번호를 가린 URL — 로그·`nabla db status`·`/health` 용."""
    u = u if u is not None else url()
    if not u:
        return None
    return re.sub(r"://([^:/@]+):[^@]*@", r"://\1:***@", u)


def _make_engine(u: str) -> Engine:
    kw: dict[str, Any] = {"future": True}
    if u.startswith("sqlite"):
        from sqlalchemy.pool import StaticPool

        # 메모리 SQLite 는 연결마다 다른 DB 다 — 테스트가 스레드풀(동기 라우트)에서도 같은 표를
        # 보게 StaticPool 로 연결 하나를 공유한다. 파일 SQLite 도 같은 인자가 무해하다.
        kw.update(connect_args={"check_same_thread": False}, poolclass=StaticPool)
    else:
        kw.update(pool_pre_ping=True, pool_size=5, max_overflow=10, pool_recycle=1800,
                  connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS})
    return sa.create_engine(u, **kw)


def _invalidate_probe() -> None:
    """호출자는 엔진 잠금을 쥔 상태에서 이전 프로브 결과를 폐기한다."""
    global _up_until, _up_url, _bound_probe_state, _probe_generation
    _up_until, _up_url, _bound_probe_state = 0.0, None, None
    _probe_generation += 1


def engine() -> Engine:
    """URL 별로 하나. URL 이 바뀌면(테스트) 이전 엔진을 버린다."""
    global _engine, _engine_url
    u = url()
    if u is None:
        raise RuntimeError(f"{ENV_URL} is not set")
    why = hosted_db.refusal(u)
    if why:
        raise RuntimeError(why)        # 엔진이 만들어지는 유일한 자리 — 호스티드 URL 로는 연결 자체가 안 열린다(D155)
    with _engine_lock:
        if _engine is None or _engine_url != u:
            _invalidate_probe()
            if _engine is not None:
                _engine.dispose()
            _engine = _make_engine(u)
            _engine_url = u
        return _engine


def reset() -> None:
    """엔진·실패 기억을 버린다 — 테스트 사이, 그리고 URL 을 바꿔 다시 잡을 때."""
    global _engine, _engine_url, _down_until, _down_error, _connection_down_url, _probe_context
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
        _engine, _engine_url = None, None
        _down_until, _down_error, _connection_down_url, _probe_context = 0.0, None, None, None
        _invalidate_probe()


def _mark_down(exc: BaseException) -> None:
    global _down_until, _down_error, _connection_down_url
    with _engine_lock:
        _invalidate_probe()
        _down_until = time.monotonic() + DOWN_TTL_SECONDS
        _down_error = f"{type(exc).__name__}: {exc}"[:300]
        _connection_down_url = url() if is_connection_error(exc) else None
    _log.warning("database unavailable — falling back to files for %.0fs (%s)",
                 DOWN_TTL_SECONDS, masked_url())


def is_connection_error(exc: BaseException) -> bool:
    """DB 에 **못 닿은** 실패인가(연결·드라이버·인터페이스). 데이터 한 줄의 거절(DataError·IntegrityError)은 아니다."""
    if isinstance(exc, (sa.exc.OperationalError, sa.exc.InterfaceError, sa.exc.TimeoutError)):
        return True
    return bool(getattr(exc, "connection_invalidated", False)) or isinstance(exc, ConnectionError)


def note_failure(exc: BaseException, what: str) -> None:
    """인덱스 쓰기 실패의 분류(감사 S-11) — 연결 실패만 DB 를 "다운" 으로 기억한다. run.json 하나의 데이터 거절로
    서버 전체가 15초씩 파일 모드로 내려가던 자리다. 데이터 거절은 그 파일만의 경고다(파일이 정본이라 잃는 것은 없다)."""
    if is_connection_error(exc):
        _mark_down(exc)
    else:
        _log.warning("database index skipped %s (%s: %s)", what, type(exc).__name__, str(exc)[:300])


def reachable() -> bool:
    """정본 기억용 연결 확인. 연결 장애 TTL만 공유하고 인덱스 바인딩 거절은 무시한다."""
    u = url()
    if u is None or hosted_db.refusal(u):
        return False
    with _engine_lock:
        if _connection_down_url == u and time.monotonic() < _down_until:
            return False
    try:
        with engine().connect() as conn:
            conn.execute(sa.text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001 — 기억 응답에는 예외의 URL·자격값을 싣지 않는다
        if is_connection_error(exc):
            _mark_down(exc)
        return False


def _workspace_binding(conn: sa.Connection) -> Any:
    state = _schema.app_state
    return conn.execute(sa.select(state.c.value).where(state.c.key == TENANCY_WORKSPACE_KEY)).scalar()


def _binding_matches(selected: Engine, workspace_id: str) -> bool:
    lock = _sqlite_transaction_lock if selected.dialect.name == "sqlite" else contextlib.nullcontext()
    try:
        with lock, selected.connect() as conn:
            actual = _workspace_binding(conn)
    except sa.exc.DBAPIError as exc:
        # PostgreSQL undefined_table 및 SQLite 의 대응 오류는 스키마부터 다시 확인한다.
        if getattr(exc.orig, "sqlstate", None) == "42P01" or (
            selected.dialect.name == "sqlite" and "no such table:" in str(exc.orig)
        ):
            return False
        raise
    if actual is not None and actual != workspace_id:
        raise WorkspaceBindingError("Index is bound to another workspace; using file mode. Use a separate index or explicitly run `nabla db rebind`")
    return actual == workspace_id


def available() -> bool:
    """이 워크스페이스의 파생 인덱스를 쓸 수 있는가. 정본 기억은 reachable()로 따로 확인한다."""
    global _up_until, _up_url, _down_error, _down_until, _connection_down_url, _probe_context, _bound_probe_state
    u = url()
    if u is None:
        with _engine_lock:
            if _probe_context is not None:
                _invalidate_probe()
                _probe_context = None
        return False
    why = hosted_db.refusal(u)
    if why:
        with _engine_lock:
            _invalidate_probe()
            _probe_context = None
            _down_error = why
        return False
    doc = _tenancy_doc()
    workspace_id = doc["workspace"]["id"] if doc else None
    context = (u, workspace_id)
    with _engine_lock:
        if context != _probe_context:
            _invalidate_probe()
            _probe_context = context
            if _connection_down_url != u:
                _down_until, _down_error, _connection_down_url = 0.0, None, None
        now = time.monotonic()
        if now < _down_until:
            return False
        if now < _up_until and _up_url == u:
            return True
        try:
            selected = engine()
        except Exception as exc:  # noqa: BLE001
            _mark_down(exc)
            return False
        generation = _probe_generation
        fast = workspace_id is not None and _bound_probe_state == (selected, u, workspace_id)

    # SQLite 잠금·네트워크 I/O 동안에는 상태 잠금을 놓고, 무효화된 결과는 반영하지 않는다.
    try:
        bound = fast and _binding_matches(selected, workspace_id)
        if not bound:
            lock = _sqlite_transaction_lock if selected.dialect.name == "sqlite" else contextlib.nullcontext()
            with lock, selected.connect() as conn:
                empty = not sa.inspect(conn).get_table_names()
                if empty:
                    conn.execute(sa.text("SELECT 1"))
            if not empty:
                with _bound_transaction(selected, workspace_id) as conn:
                    conn.execute(sa.text("SELECT 1"))
                bound = workspace_id is not None
    except Exception as exc:  # noqa: BLE001 — 어떤 드라이버 예외든 '지금은 없다'로 접는다
        with _engine_lock:
            if generation == _probe_generation and u == url():
                _mark_down(exc)
        return False
    with _engine_lock:
        if generation != _probe_generation or u != url():
            return False
        _bound_probe_state = (selected, u, workspace_id) if bound else None
        _up_until, _up_url = time.monotonic() + UP_TTL_SECONDS, u
        return True


@contextlib.contextmanager
def begin() -> Iterator[sa.Connection]:
    """모든 인덱스 읽기·쓰기 앞에 바인딩을 검사한다. 거절은 기존 best-effort 폴백으로 간다."""
    with _bound_transaction(engine()) as conn:
        yield conn


@contextlib.contextmanager
def _bound_transaction(selected: Engine, expected_workspace_id: Optional[str] = None) -> Iterator[sa.Connection]:
    # 시험의 StaticPool은 한 연결을 스레드끼리 공유하므로 BEGIN도 한 번에 하나만 한다.
    lock = _sqlite_transaction_lock if selected.dialect.name == "sqlite" else contextlib.nullcontext()
    with lock, selected.connect() as conn:
        if conn.dialect.name == "sqlite":
            existing = _workspace_binding(conn)
            conn.rollback()
            # 첫 바인딩만 쓰기 잠금이 필요하다. 이미 묶인 인덱스의 읽기는 RESERVED 잠금을 잡지 않는다.
            conn.exec_driver_sql("BEGIN IMMEDIATE" if existing is None else "BEGIN")
        else:
            conn.begin()
        try:
            _bind_workspace(conn, expected_workspace_id)
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def health() -> dict[str, Any]:
    """`/health` 의 db 블록. 미설정이면 ok=None(해당 없음)."""
    if not configured():
        return {"configured": False, "ok": None, "url": None, "error": None}
    ok = available()
    return {"configured": True, "ok": ok, "url": masked_url(),
            "error": None if ok else _down_error}


# ── 스키마 관리 ──────────────────────────────────────────────────────
def create_all() -> None:
    """메타데이터로 표를 만든다 — **테스트 전용**. 실제 설치는 `upgrade()`(Alembic)다."""
    _schema.metadata.create_all(engine())


def _alembic_config():
    from alembic.config import Config

    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url() or "")
    # 프로그램 호출(서버 기동·`nabla db`)은 로깅 설정을 건드리지 않는다 — migrations/env.py 의 주석.
    cfg.attributes["configure_logger"] = False
    return cfg


#: 한 프로세스의 Alembic 실행은 하나씩 — Alembic 의 `context` · `op` 는 모듈 전역 프록시라 두 마이그레이션이 겹치면 한쪽의 문장이 다른
#: 쪽의 연결로 간다. 서버 기동의 인덱스 마이그레이션(`db_keeper` 스레드)과 기억 SQLite 파일의 첫 마이그레이션(`memory.database.migrate`)이
#: 이 잠금으로 줄을 선다(인덱스를 SQLite 로 둔 개발 설정에서 둘이 겹칠 수 있다)
ALEMBIC_LOCK = threading.Lock()


@contextlib.contextmanager
def migration_transaction(conn: sa.Connection):
    """SQLite 표 재구축과 Alembic 판 기록이 한 쓰기 트랜잭션에서 끝나게 한다."""
    if conn.dialect.name != "sqlite":
        with conn.begin():
            yield
        return

    raw = conn.connection.dbapi_connection
    # SQLite 는 트랜잭션 안에서 foreign_keys 설정을 바꿀 수 없다.
    if conn.in_transaction() or raw.in_transaction:
        raise RuntimeError("SQLite migrations require a fresh connection")
    with contextlib.closing(raw.cursor()) as cursor:
        foreign_keys = cursor.execute("PRAGMA foreign_keys").fetchone()[0]
        cursor.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn.begin():
            if not raw.in_transaction:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            yield
    finally:
        if not conn.invalidated:
            try:
                with contextlib.closing(raw.cursor()) as cursor:
                    cursor.execute(f"PRAGMA foreign_keys = {foreign_keys}")
            except Exception:
                conn.invalidate()
                raise


def upgrade() -> str:
    """기억 스키마는 인덱스 증명과 별개로 올린다. 이미 묶인 다른 workspace만 변경을 거절한다."""
    from alembic import command
    from alembic.runtime.migration import MigrationContext

    why = refusal()
    if why:
        raise RuntimeError(why)        # alembic 은 `engine()` 을 거치지 않고 자기 엔진을 만든다 — 여기서도 막는다
    selected = engine()
    lock = _sqlite_transaction_lock if selected.dialect.name == "sqlite" else contextlib.nullcontext()
    with ALEMBIC_LOCK, lock, selected.connect() as conn, migration_transaction(conn):
        if sa.inspect(conn).has_table("app_state"):
            if conn.dialect.name == "postgresql":
                # 첫 바인딩과 스키마 변경 사이에 남의 workspace가 끼지 않게 한다.
                conn.execute(sa.text("LOCK TABLE app_state IN SHARE ROW EXCLUSIVE MODE"))
            bound = conn.execute(sa.select(_schema.app_state.c.value).where(
                _schema.app_state.c.key == TENANCY_WORKSPACE_KEY)).scalar()
            doc = _tenancy_doc()
            if bound is not None and doc is not None and bound != doc["workspace"]["id"]:
                raise WorkspaceBindingError("Index is bound to another workspace; schema changes are refused")
        cfg = _alembic_config()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        ensure_memory_vectors(conn)
        return MigrationContext.configure(conn).get_current_revision() or ""


def ensure_memory_vectors(conn: sa.Connection, *, enabled: Optional[bool] = None) -> str:
    """기억 임베딩 표를 pgvector 가 있을 때만 만든다(D175). 반환 — `ready` · `off`(임베딩 제공자가 `none` 이다) · `missing`(확장이 이
    서버에 없다) · `denied`(확장을 만들 권한이 없다 — pgvector 는 trusted 확장이 아니라 superuser 가 한 번 `CREATE EXTENSION vector` 를
    해야 한다).

    **의미 검색은 opt-in 이다**(2026-10-13 제품 결정) — `enabled` 가 거짓이면(기본은 설정의 제공자, `memory/embeddings.opted_in`) PostgreSQL
    에서는 확장도 표도 건드리지 않는다. 고르지 않은 설치에 `CREATE EXTENSION` 을 시도하지 않고, 이미 있는 표는 쓰지 않을 뿐 그대로 둔다.
    나중에 제공자를 고르고 다시 띄우면 이 확인이 표를 만들고 서버가 이미 있는 항목의 벡터를 채운다(`MemoryStore.backfill`).

    마이그레이션 안이 아니라 여기인 까닭: 리비전은 한 번만 돈다. pgvector 를 나중에 깐 DB 가 다음 기동(`startup` → `upgrade`)에서
    의미 검색을 얻게 하려면 이 확인이 매번 돌아야 한다. 확장이 없는 DB 에서 리비전이 확장을 요구하면 `startup` 이 통째로 실패해
    runs 인덱스까지 파일 모드로 떨어진다 — 그래서 기억의 핵심 표는 확장 없이 서는 `0002_memory` 에 두고 임베딩 표만 여기서 붙인다.
    SQLite(테스트)는 표 대조를 위해 그냥 만든다(타입 이름 `vector` 를 그대로 받는다).
    """
    if conn.dialect.name != "postgresql":
        _schema.memory_vectors.create(conn, checkfirst=True)
        return "ready"
    if enabled is None:
        from backend.memory import embeddings

        enabled = embeddings.opted_in()
    if not enabled:
        return "off"
    if conn.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first() is None:
        if conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first() is None:
            return "missing"
        try:
            with conn.begin_nested():
                conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        except sa.exc.DBAPIError:
            return "denied"
    _schema.memory_vectors.create(conn, checkfirst=True)
    return "ready"


def current_revision() -> Optional[str]:
    from alembic.runtime.migration import MigrationContext

    with engine().connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def head_revision() -> Optional[str]:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


# ── run 인덱스 ───────────────────────────────────────────────────────
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v: Any) -> Optional[float]:
    """usage_ledger.number 와 같은 규칙 — 없음·불리언·음수·NaN 은 None."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if math.isfinite(v) and v >= 0:
            return v
    return None


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError, OverflowError):     # NaN·Infinity·문자열 — 한 행이 sync 를 죽이지 않게
        return 0


def _finite(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v or 0.0)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _clean(obj: Any) -> Any:
    """Postgres 가 거절하는 값을 걷는다(감사 S-11) — 문자열의 NUL(텍스트·JSONB 둘 다 못 담는다: 에이전트가 UTF-16
    출력이나 바이너리를 찍으면 생긴다)과 NaN·Infinity(JSONB 가 거절한다). 파일은 그대로다 — 표만 걸러 적는다."""
    if isinstance(obj, str):
        return obj.replace("\x00", "") if "\x00" in obj else obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {(_clean(k) if isinstance(k, str) else k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _calls_rows(run_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    """run.json → run_calls 행. 토큰의 두 벌(`tokens_*` · `ledger_*`)을 인덱스 시점에 함께 계산한다(뜻은 `db_schema.run_calls`)."""
    from backend import storage

    ts = str(doc.get("timestamp") or "")
    base = {**_tenancy_columns(), "run_id": run_id, "ts": ts, "date": ts[:10], "mock_run": bool(doc.get("mock_run")),
            "platform_agent": doc.get("platform_agent") if isinstance(doc.get("platform_agent"), str) else None}
    rows: list[dict[str, Any]] = []
    for seq, e in enumerate(storage.usage_records(doc)):
        if not isinstance(e, dict):
            continue
        tk = e.get("tokens") if isinstance(e.get("tokens"), dict) else {}
        # 어댑터가 보고한 그대로 - 없으면 0, total 은 in+out
        tin, tout = _int(tk.get("input")), _int(tk.get("output"))
        ttotal = _int(tk.get("total")) or (tin + tout)
        # usage_ledger 규칙(_compress + _add) — 표시 텍스트 추정 폴백 포함
        l_in, l_out, l_total = _num(tk.get("input")), _num(tk.get("output")), _num(tk.get("total"))
        # token_source 는 usage_ledger._compress 가 폴백을 밟을 때만 붙인다 — 기록의 값은 안 읽는다(같은 규칙).
        l_est, l_src = bool(e.get("tokens_estimated")), None
        l_tokens = tk
        if not any(x is not None for x in (l_in, l_out, l_total)):
            visible = e.get("visible_text_tokens")
            prompt, answer = e.get("prompt_composed"), e.get("output_raw")
            if isinstance(visible, dict) and _num(visible.get("total")) is not None:
                l_tokens, l_est, l_src = dict(visible), True, "visible_text_estimate"
            elif isinstance(prompt, str) and prompt and isinstance(answer, str) and answer:
                vin = math.ceil(len(prompt.encode("utf-8")) / 4)
                vout = math.ceil(len(answer.encode("utf-8")) / 4)
                l_tokens, l_est, l_src = {"input": vin, "output": vout, "total": vin + vout}, True, "visible_text_estimate"
            l_in, l_out, l_total = _num(l_tokens.get("input")), _num(l_tokens.get("output")), _num(l_tokens.get("total"))
        if l_total is None and l_in is not None and l_out is not None:
            l_total = l_in + l_out
        if l_total is None:
            l_in = l_out = None   # usage_ledger._add 는 total 미상이면 in/out 도 더하지 않는다
        cost = e.get("cost_usd")
        rows.append({
            **base, "seq": seq,
            "node": str(e.get("node"))[:160] if e.get("node") is not None else None,
            "iteration": e.get("iteration") if isinstance(e.get("iteration"), int) else None,
            "agent_id": str(e.get("agent_id"))[:120] if e.get("agent_id") else None,
            "model": (str(e.get("model")) if e.get("model") else "?")[:120],
            "submodel": str(e.get("submodel"))[:160] if e.get("submodel") else None,
            "effort": str(e.get("effort"))[:32] if e.get("effort") else None,
            "task_kind": str(e.get("task_kind"))[:32] if e.get("task_kind") else None,
            "status": str(e.get("status"))[:32] if e.get("status") else None,
            "tokens_in": tin, "tokens_out": tout, "tokens_total": ttotal,
            "tokens_cached": _int(tk.get("cached")), "requests": _int(tk.get("requests")),
            "tokens_estimated": bool(e.get("tokens_estimated")),
            "cost_usd": float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
            "seconds": _finite(e.get("seconds")),
            "ledger_in": int(l_in) if l_in is not None else None,
            "ledger_out": int(l_out) if l_out is not None else None,
            "ledger_total": int(l_total) if l_total is not None else None,
            "ledger_estimated": l_est, "ledger_source": str(l_src)[:40] if l_src else None,
            "ledger_requests": int(_num(l_tokens.get("requests")) or 0),
            "ledger_cached": int(_num(l_tokens.get("cached")) or 0),
            "ledger_cost_usd": _num(cost),
            "ledger_seconds": float(_num(e.get("seconds")) or 0),
            "error": str(e.get("error"))[:2000] if e.get("error") else None,
        })
    return rows


def _run_row(run_id: str, path: Path, doc: dict[str, Any], st: os.stat_result) -> dict[str, Any]:
    from backend.usage_limit import USAGE_LIMITED_STATUS, run_usage_limit

    if "usage_limit" not in doc:
        ul = run_usage_limit(doc)
        if ul is not None:
            doc = {**doc, "status_detail": USAGE_LIMITED_STATUS, "usage_limit": ul}
    meta = (doc.get("structure") or {}).get("meta") if isinstance(doc.get("structure"), dict) else None
    meta = meta if isinstance(meta, dict) else {}
    totals = doc.get("totals") if isinstance(doc.get("totals"), dict) else {}
    tokens = totals.get("tokens") if isinstance(totals.get("tokens"), dict) else {}
    ws = doc.get("workspace")
    ws_path = ws.get("path") if isinstance(ws, dict) else ws
    ts = str(doc.get("timestamp") or "")
    rating = doc.get("rating")
    return {
        **_tenancy_columns(), "run_id": run_id, "ts": ts, "date": ts[:10],
        "structure_id": str(meta.get("id"))[:120] if meta.get("id") else None,
        "structure_name": meta.get("name") if isinstance(meta.get("name"), str) else None,
        "mode": str(doc.get("mode"))[:32] if doc.get("mode") else None,
        "status": str(doc.get("status"))[:32] if doc.get("status") else None,
        "query": doc.get("query") if isinstance(doc.get("query"), str) else None,
        "calls": totals.get("calls") if isinstance(totals.get("calls"), int) else None,
        "seconds": float(totals["seconds"]) if isinstance(totals.get("seconds"), (int, float)) else None,
        "tokens_total": int(tokens["total"]) if isinstance(tokens.get("total"), (int, float)) else None,
        "cost_usd": float(totals["cost_usd"]) if isinstance(totals.get("cost_usd"), (int, float)) else None,
        "rating": rating if isinstance(rating, int) and not isinstance(rating, bool) else None,
        "rating_comment": doc.get("rating_comment") if isinstance(doc.get("rating_comment"), str) else None,
        "workspace": str(ws_path) if ws_path else None,
        "mock_run": bool(doc.get("mock_run")) if "mock_run" in doc else None,
        "source": str(doc.get("source"))[:32] if doc.get("source") else None,
        "platform_agent": str(doc.get("platform_agent"))[:32] if doc.get("platform_agent") else None,
        "schema": doc.get("schema") if isinstance(doc.get("schema"), int) else None,
        "run_dir": str(path.parent),
        "file_mtime_ns": int(st.st_mtime_ns), "file_size": int(st.st_size),
        "indexed_at": _now_iso(), "doc": doc,
    }


def _locate_run_file(path: Path) -> Optional[tuple[str, os.stat_result]]:
    """run.json 의 신원(run id)과 파일 지문(stat) — SQL 을 쓰지 않는다. 뿌리 밖의 파일은 `WorkspaceBindingError`, id 가 없거나 파일을 못 보면 None."""
    from backend import storage

    if not safepath.inside(storage.runs_dir(), path):
        raise WorkspaceBindingError("Run file is outside this data root")
    run_id = storage._run_id_of(path)
    if not run_id:
        return None
    try:
        return run_id, path.stat()
    except OSError:
        return None


def _read_run_doc(path: Path) -> Optional[dict[str, Any]]:
    """run.json 의 문서 — 못 읽거나 꼴이 어긋나면(객체가 아니다) None. SQL 을 쓰지 않는다."""
    try:
        doc = run_record.read(path)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _write_run_rows(c: sa.Connection, run_id: str, path: Path, doc: dict[str, Any], st: os.stat_result) -> None:
    """그 run 의 행(run 하나 · 호출 원장)을 갈아 끼운다. 부르는 쪽이 바로 앞에서 바인딩을 확인한다."""
    row = _clean(_run_row(run_id, path, doc, st))
    calls = _clean(_calls_rows(run_id, doc))
    c.execute(sa.delete(_schema.run_calls).where(_schema.run_calls.c.run_id == run_id))
    c.execute(sa.delete(_schema.runs).where(_schema.runs.c.run_id == run_id))
    c.execute(sa.insert(_schema.runs).values(**row))
    if calls:
        c.execute(sa.insert(_schema.run_calls), calls)


def index_run_file(path: Path, *, force: bool = False, conn: Optional[sa.Connection] = None) -> str:
    """run.json 하나를 표에 옮겨 적는다. 반환 'indexed' | 'skipped'(파일이 안 변했다) | 'error'.

    같은 mtime·size 면 건너뛴다 — 파싱은 바뀐 파일만 한다. `force` 는 rating 갱신처럼 방금 파일을 쓴 쪽이 mtime 해상도에
    기대지 않고 확실히 다시 적을 때 쓴다. 전량 sync 는 이 함수를 파일마다 부르지 않는다 — 지문을 한 번에 읽는다(`sync_runs`).
    """
    located = _locate_run_file(path)
    if located is None:
        return "error"
    run_id, st = located

    def _do(c: sa.Connection) -> str:
        if not force:
            cur = c.execute(sa.select(_schema.runs.c.file_mtime_ns, _schema.runs.c.file_size)
                            .where(_schema.runs.c.run_id == run_id)).first()
            if cur and cur[0] == st.st_mtime_ns and cur[1] == st.st_size:
                return "skipped"
        doc = _read_run_doc(path)
        if doc is None:
            return "error"
        _write_run_rows(c, run_id, path, doc, st)
        return "indexed"

    if conn is not None:
        _bind_workspace(conn)
        return _do(conn)
    with begin() as c:
        return _do(c)


def index_run(run_id: str, *, force: bool = False) -> bool:
    """run 하나를 best-effort 로 인덱스한다 — 러너·CLI 가 run 종료 뒤 부른다. 실패는 False + 경고."""
    from backend import storage

    if not available():
        return False
    try:
        f = storage._find_run_file(run_id)
        if f is None:
            return False
        return index_run_file(f, force=force) != "error"
    except Exception as exc:  # noqa: BLE001 — 인덱스 실패가 run 을 실패로 만들면 안 된다
        note_failure(exc, f"run {run_id}")
        return False


def delete_run_row(run_id: str) -> None:
    if not available():
        return
    try:
        with begin() as c:
            c.execute(sa.delete(_schema.run_calls).where(_schema.run_calls.c.run_id == run_id))
            c.execute(sa.delete(_schema.runs).where(_schema.runs.c.run_id == run_id))
    except Exception as exc:  # noqa: BLE001
        note_failure(exc, f"delete of run {run_id}")


def _index_in_savepoint(c: sa.Connection, what: str, fn) -> Optional[Any]:
    """전량 sync 의 한 파일 — **자기 savepoint 안에서**(감사 S-11). 예전엔 sync 전체가 트랜잭션 하나라 Postgres 가
    거절한 run.json 하나(NUL·NaN)가 전량을 롤백했다 — 기동 sync 도, 10분 자가치유도 매번. 연결 실패는 그대로 올린다."""
    try:
        with c.begin_nested():
            return fn()
    except Exception as exc:  # noqa: BLE001
        if is_connection_error(exc):
            raise
        _log.warning("database index skipped %s (%s: %s)", what, type(exc).__name__, str(exc)[:300])
        return None


#: `IN` 목록 하나에 싣는 run id 수 — SQLite 의 바인드 변수 상한(옛 빌드 999) 아래다
_STAMP_CHUNK = 500


def _chunks(items: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(items), max(1, size)):
        yield items[start:start + max(1, size)]


def _known_run_stamps(c: sa.Connection, run_ids: Optional[Iterable[str]] = None) -> dict[str, tuple[Any, Any]]:
    """표가 아는 run 의 파일 지문 `{run id: (mtime ns, 크기)}` — 전량이면 한 문장, id 를 주면 `IN` 묶음(`_STAMP_CHUNK`)마다 한 문장이다."""
    R = _schema.runs
    q = sa.select(R.c.run_id, R.c.file_mtime_ns, R.c.file_size)
    if run_ids is None:
        return {row[0]: (row[1], row[2]) for row in c.execute(q)}
    known: dict[str, tuple[Any, Any]] = {}
    for chunk in _chunks(sorted({i for i in run_ids if i}), _STAMP_CHUNK):
        known.update({row[0]: (row[1], row[2]) for row in c.execute(q.where(R.c.run_id.in_(chunk)))})
    return known


def _sync_run_file(c: sa.Connection, path: Path, known: dict[str, tuple[Any, Any]]) -> str:
    """전량 sync 의 한 파일 — 'indexed' | 'skipped' | 'error'. 표가 아는 지문과 같은 파일, 못 읽는 파일은 **SQL 없이** 답한다.

    바뀌었거나 새 파일만 자기 savepoint 를 열고(`_index_in_savepoint`, 감사 S-11), 그 안에서 바인딩을 다시 확인한 뒤 적는다 — 다른 뿌리의 인덱스에
    쓰지 않는 문(`_bind_workspace`)은 쓰기마다 그대로 선다. 적은 뒤에는 `known` 을 고쳐, 같은 id 가 두 날짜 폴더에 있을 때의 답도 예전과 같다.
    """
    try:
        located = _locate_run_file(path)
    except WorkspaceBindingError as exc:
        _log.warning("database index skipped %s (%s: %s)", path, type(exc).__name__, str(exc)[:300])
        return "error"
    if located is None:
        return "error"
    run_id, st = located
    stamp = known.get(run_id)
    if stamp is not None and stamp[0] == st.st_mtime_ns and stamp[1] == st.st_size:
        return "skipped"
    doc = _read_run_doc(path)
    if doc is None:
        return "error"

    def write() -> bool:
        _bind_workspace(c)
        _write_run_rows(c, run_id, path, doc, st)
        return True

    if not _index_in_savepoint(c, str(path), write):
        return "error"
    known[run_id] = (int(st.st_mtime_ns), int(st.st_size))
    return "indexed"


def sync_runs(*, prune: bool = True, recent_only: bool = False,
              recent_seconds: float = 3 * 86400) -> dict[str, int]:
    """`runs/` 전량(또는 최근 날짜 폴더만)을 표와 맞춘다. 파일이 사라진 행은 지운다(prune).

    recent_only: 날짜 폴더의 mtime 이 최근인 것만 훑는다 — 폴더 mtime 은 안에 항목이 생길 때 바뀌므로
    새 run 이 들어온 폴더만 잡힌다. 주기 자가치유(서버)가 쓰고, 전량은 `nabla db sync` 다.

    표가 아는 지문은 **한 번에** 읽는다(`_known_run_stamps`) — 예전엔 파일마다 savepoint 를 열고 바인딩과 지문을 한 줄씩 다시 읽어, 바뀐 것이
    없어도 파일당 네 문장이었다(run 1,000개 = 4,000문장, 기동과 10분 자가치유마다). 전량은 표를 먼저 읽고 폴더를 훑는다 — 읽은 뒤에 생긴 run 의
    행은 이 목록에 없어 prune 이 건드리지 않는다. 최근만 볼 때는 훑은 run 의 지문만 읽고 지우지 않는다.
    """
    from backend import storage

    counts = {"indexed": 0, "skipped": 0, "errors": 0, "deleted": 0, "scanned": 0}
    rd = storage.runs_dir()
    if not rd.exists():
        return counts
    cutoff = time.time() - recent_seconds
    seen: set[str] = set()
    with begin() as c:
        known = None if recent_only else _known_run_stamps(c)
        files: list[Path] = []
        for day in sorted(rd.iterdir()):
            if not day.is_dir():
                continue
            if recent_only:
                try:
                    if day.stat().st_mtime < cutoff:
                        continue
                except OSError:
                    continue
            files.extend(sorted(day.glob("run_*/run.json")))
        if known is None:
            known = _known_run_stamps(c, (storage._run_id_of(run_json) for run_json in files))
        indexed_before = set(known)
        for run_json in files:
            counts["scanned"] += 1
            seen.add(storage._run_id_of(run_json))
            r = _sync_run_file(c, run_json, known)
            counts["indexed" if r == "indexed" else "skipped" if r == "skipped" else "errors"] += 1
        if prune and not recent_only:
            gone = sorted(indexed_before - seen)
            if gone:
                _bind_workspace(c)              # 지우기 앞의 확인 — 파일마다 하던 확인이 없어진 자리를 메운다
                for chunk in _chunks(gone, _STAMP_CHUNK):
                    c.execute(sa.delete(_schema.run_calls).where(_schema.run_calls.c.run_id.in_(chunk)))
                    c.execute(sa.delete(_schema.runs).where(_schema.runs.c.run_id.in_(chunk)))
            counts["deleted"] = len(gone)
        set_state("runs_last_sync", {"at": _now_iso(), "recent_only": recent_only, **counts}, conn=c)
    return counts


# ── run 조회 ─────────────────────────────────────────────────────────
# `unresolved`·`tokens_unknown_calls` 는 열이 없다 — 마이그레이션 없이 `doc` 의 JSON 경로로 그 조각만 고른다(V2-F-2).
# `doc` 전체를 읽지 않는다(run.json 은 MB 단위다). 미해결 목록은 작은 배열이라 통째로 받아 파이썬에서 센다 —
# 배열 길이 함수는 방언마다 다르고 Postgres 의 것은 배열이 아닌 값에서 쿼리 전체를 실패시킨다.
def _summary_cols():
    return (_schema.runs.c.run_id, _schema.runs.c.ts, _schema.runs.c.mode, _schema.runs.c.structure_name, _schema.runs.c.structure_id,
                 _schema.runs.c.status, _schema.runs.c.query, _schema.runs.c.calls, _schema.runs.c.seconds, _schema.runs.c.tokens_total,
                 _schema.runs.c.cost_usd, _schema.runs.c.rating, _schema.runs.c.workspace,
                 _schema.runs.c.doc["outcome"]["unresolved"].label("unresolved"),
                 _schema.runs.c.doc["totals"]["tokens_unknown_calls"].label("tokens_unknown_calls"),
                 _schema.runs.c.doc["totals"]["cost_unknown_calls"].label("cost_unknown_calls"),
                 _schema.runs.c.doc["recovered"].label("recovered"),
                 _schema.runs.c.doc["status_detail"].label("status_detail"),
                 _schema.runs.c.doc["usage_limit"].label("usage_limit"))


def _summary(row: sa.Row) -> dict[str, Any]:
    from backend import storage

    return {"run_id": row.run_id, "timestamp": row.ts, "mode": row.mode,
            "structure_name": row.structure_name, "structure_id": row.structure_id,
            "status": row.status, "query": storage.query_snippet(row.query or ""),
            "calls": row.calls, "seconds": row.seconds, "tokens": row.tokens_total,
            "cost_usd": row.cost_usd, "rating": row.rating, "workspace": row.workspace,
            "unresolved": storage.unresolved_count(row.unresolved),
            "tokens_unknown_calls": storage.unknown_calls(row.tokens_unknown_calls),
            "cost_unknown_calls": storage.unknown_calls(row.cost_unknown_calls),
            "recovered": storage.recovered_flag(row.recovered),
            "status_detail": row.status_detail if isinstance(row.status_detail, str) else None,
            "usage_limit": row.usage_limit if isinstance(row.usage_limit, dict) else None}


def list_run_summaries() -> list[dict[str, Any]]:
    """`storage.list_runs` 의 DB 판 — 최신순 전량."""
    with begin() as c:
        rows = c.execute(sa.select(*_summary_cols()).order_by(_schema.runs.c.ts.desc(), _schema.runs.c.run_id)).all()
    return [_summary(r) for r in rows]


def run_page(limit: int, offset: int, structure_id: Optional[str] = None) -> tuple[int, list[dict[str, Any]]]:
    """한 페이지 + 총 건수 — `GET /api/runs` 가 전량을 받아 자르지 않게 한다."""
    q = sa.select(*_summary_cols())
    cnt = sa.select(sa.func.count()).select_from(_schema.runs)
    if structure_id is not None:
        q = q.where(_schema.runs.c.structure_id == structure_id)
        cnt = cnt.where(_schema.runs.c.structure_id == structure_id)
    q = q.order_by(_schema.runs.c.ts.desc(), _schema.runs.c.run_id).limit(limit).offset(offset)
    with begin() as c:
        total = int(c.execute(cnt).scalar() or 0)
        rows = c.execute(q).all()
    return total, [_summary(r) for r in rows]


def run_location(run_id: str) -> Optional[Path]:
    """run 폴더 — 글롭 없이 표에서. 행이 없으면 None(호출부가 글롭으로 폴백)."""
    with begin() as c:
        v = c.execute(sa.select(_schema.runs.c.run_dir).where(_schema.runs.c.run_id == run_id)).scalar()
    return Path(v) if v else None


def run_doc(run_id: str) -> Optional[dict[str, Any]]:
    with begin() as c:
        v = c.execute(sa.select(_schema.runs.c.doc).where(_schema.runs.c.run_id == run_id)).scalar()
    return v if isinstance(v, dict) else None


def runs_summary(today: str) -> dict[str, Any]:
    """`storage.runs_summary` 의 DB 판 — 합계·오늘·구조별을 SQL 로."""
    agg = (sa.func.count().label("runs"),
           sa.func.coalesce(sa.func.sum(_schema.runs.c.calls), 0).label("calls"),
           sa.func.coalesce(sa.func.sum(_schema.runs.c.tokens_total), 0).label("tokens"),
           sa.func.coalesce(sa.func.sum(_schema.runs.c.cost_usd), 0.0).label("cost_usd"))
    # 그룹 키는 literal_column 이다 — 바인드 파라미터("?")면 Postgres 가 SELECT 와 GROUP BY 의 두 파라미터를
    # 같은 식으로 보지 못해 "must appear in the GROUP BY clause" 로 거절한다(SQLite 는 관대해서 안 잡힌다).
    sid = sa.func.coalesce(_schema.runs.c.structure_id, sa.literal_column("'?'"))
    with begin() as c:
        t = c.execute(sa.select(*agg)).one()
        d = c.execute(sa.select(*agg).where(_schema.runs.c.date == today)).one()
        by = c.execute(sa.select(sid.label("sid"), *agg).group_by(sid)).all()

    def _blk(r: sa.Row) -> dict[str, Any]:
        return {"runs": int(r.runs), "calls": int(r.calls), "tokens": int(r.tokens),
                "cost_usd": round(float(r.cost_usd), 4)}

    return {"total": _blk(t), "today": _blk(d), "by_structure": {r.sid: _blk(r) for r in by}}


def stats_by_structure() -> dict[str, dict[str, Any]]:
    """`storage._aggregate_stats_by_structure` 의 DB 판. AVG 는 NULL 을 빼고 내고, 모형으로 돈 실행은 세지 않는다(파일 모드와 같다)."""
    runs = _schema.runs.c
    q = (sa.select(runs.structure_id, sa.func.count().label("n"),
                   sa.func.avg(runs.rating).label("r"), sa.func.avg(runs.calls).label("c"),
                   sa.func.avg(runs.seconds).label("s"))
         .where(runs.structure_id.is_not(None), sa.or_(runs.mock_run.is_(False), runs.mock_run.is_(None))).group_by(runs.structure_id))
    with begin() as c:
        rows = c.execute(q).all()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out[r.structure_id] = {"runs": int(r.n),
                               "avg_rating": round(float(r.r), 2) if r.r is not None else None,
                               "avg_calls": round(float(r.c), 2) if r.c is not None else None,
                               "avg_seconds": round(float(r.s), 2) if r.s is not None else None}
    return out


def ledger_groups() -> list[dict[str, Any]]:
    """`usage_ledger.aggregate` 의 원료 — (date, model, agent_id, platform_agent) 별 합계.

    mock run 과 `model == 'human'` 행은 파일 모드처럼 뺀다. 소유자 추론(agent_id 없는 옛 기록)과
    하네스 행 귀속은 파이썬(usage_ledger)이 그대로 한다 — 규칙이 한 곳에만 있게.
    """
    rc = _schema.run_calls.c
    q = (sa.select(rc.date, rc.model, rc.agent_id, rc.platform_agent,
                   sa.func.count().label("calls"),
                   sa.func.sum(sa.case((sa.and_(rc.ledger_total.is_not(None), rc.ledger_estimated.is_(False)), 1), else_=0)).label("measured_calls"),
                   sa.func.sum(sa.case((sa.and_(rc.ledger_total.is_not(None), rc.ledger_estimated.is_(True)), 1), else_=0)).label("estimated_calls"),
                   sa.func.sum(sa.case((rc.ledger_total.is_(None), 1), else_=0)).label("unknown_calls"),
                   sa.func.sum(sa.case((rc.ledger_source == "visible_text_estimate", 1), else_=0)).label("text_estimated_calls"),
                   sa.func.coalesce(sa.func.sum(rc.ledger_requests), 0).label("requests"),
                   sa.func.coalesce(sa.func.sum(rc.ledger_cached), 0).label("tokens_cached"),
                   sa.func.coalesce(sa.func.sum(sa.case((rc.ledger_estimated.is_(False), rc.ledger_total), else_=0)), 0).label("measured_tokens"),
                   sa.func.coalesce(sa.func.sum(sa.case((rc.ledger_estimated.is_(True), rc.ledger_total), else_=0)), 0).label("estimated_tokens"),
                   sa.func.sum(rc.ledger_total).label("tokens_total"),
                   sa.func.sum(rc.ledger_in).label("tokens_in"),
                   sa.func.sum(rc.ledger_out).label("tokens_out"),
                   sa.func.sum(rc.ledger_cost_usd).label("cost_usd"),
                   sa.func.coalesce(sa.func.sum(rc.ledger_seconds), 0.0).label("seconds"))
         .where(sa.or_(rc.mock_run.is_(False), rc.mock_run.is_(None)), rc.model != "human")
         .group_by(rc.date, rc.model, rc.agent_id, rc.platform_agent))
    with begin() as c:
        rows = c.execute(q).all()
    out = []
    for r in rows:
        out.append({"date": r.date, "model": r.model, "agent_id": r.agent_id, "platform_agent": r.platform_agent,
                    "calls": int(r.calls), "measured_calls": int(r.measured_calls or 0),
                    "estimated_calls": int(r.estimated_calls or 0), "unknown_calls": int(r.unknown_calls or 0),
                    "text_estimated_calls": int(r.text_estimated_calls or 0),
                    "requests": int(r.requests), "tokens_cached": int(r.tokens_cached),
                    "measured_tokens": int(r.measured_tokens), "estimated_tokens": int(r.estimated_tokens),
                    "tokens_total": int(r.tokens_total) if r.tokens_total is not None else None,
                    "tokens_in": int(r.tokens_in) if r.tokens_in is not None else None,
                    "tokens_out": int(r.tokens_out) if r.tokens_out is not None else None,
                    "cost_usd": float(r.cost_usd) if r.cost_usd is not None else None,
                    "seconds": float(r.seconds)})
    return out


def ledger_calls(start: Optional[str] = None, end: Optional[str] = None) -> list[dict[str, Any]]:
    """`usage_api_cost` 의 원료 - 호출 한 건이 한 줄이다(`ledger_groups` 처럼 묶지 않는다).

    호출마다 단가 · 서브모델 · 피크 시각이 다르고 캐시분 상한 같은 판정이 호출 안에서 갈려서, 묶은 합으로는 호출마다 센 값과 같아지지 않는다.
    거름은 `ledger_groups` 와 같다(mock run 과 `model == 'human'` 행 제외). 기간은 run 의 로컬 날짜 `date` 로 가르고(`start` · `end` 는 `YYYY-MM-DD`,
    양끝 포함, 없으면 열린 끝) 시각 `ts` 는 run.json 의 `timestamp` 원문 그대로다(로컬 naive - 호출 단위 시각은 기록에 없다).
    저장된 비용 열(`cost_usd` · `ledger_cost_usd`)은 고르지 않는다 - 비용은 읽는 쪽이 카탈로그 단가로 다시 센다.
    요청 수(`requests` - 1 보다 클 때만, 아니면 None)와 그 호출을 run 원문에서 찾는 열쇠(`run_id` · `seq`)도 싣는다 - 요청 여럿을 합친 호출의 요청별 내역은
    인덱스 열에 없어서 필요한 호출만 `call_breakdowns` 로 읽는다.
    """
    rc = _schema.run_calls.c
    q = (sa.select(rc.run_id, rc.seq, rc.ts, rc.date, rc.agent_id, rc.model, rc.submodel, rc.platform_agent, rc.ledger_in, rc.ledger_out,
                   rc.ledger_total, rc.ledger_cached, rc.ledger_requests, rc.ledger_estimated, rc.ledger_source)
         .where(sa.or_(rc.mock_run.is_(False), rc.mock_run.is_(None)), rc.model != "human")
         .order_by(rc.ts, rc.run_id, rc.seq))
    if start:
        q = q.where(rc.date >= start)
    if end:
        q = q.where(rc.date <= end)
    with begin() as c:
        rows = c.execute(q).all()
    return [{"run_id": r.run_id, "seq": int(r.seq), "ts": r.ts, "date": r.date, "agent_id": r.agent_id, "model": r.model,
             "submodel": r.submodel, "platform_agent": r.platform_agent,
             "input": int(r.ledger_in) if r.ledger_in is not None else None,
             "output": int(r.ledger_out) if r.ledger_out is not None else None,
             "total": int(r.ledger_total) if r.ledger_total is not None else None,
             "cached": int(r.ledger_cached or 0),
             "requests": int(r.ledger_requests) if (r.ledger_requests or 0) > 1 else None, "per_request": None,
             "estimated": bool(r.ledger_estimated), "source": r.ledger_source} for r in rows]


def call_breakdowns(keys: Iterable[tuple[str, int]]) -> dict[tuple[str, int], list[Any]]:
    """`(run_id, seq)` → 그 호출 기록의 요청별 사용량(`tokens.per_request` - 도구 라운드마다 하나). run 원문(`runs.doc`)에서 읽는다 - `seq` 는 `_calls_rows`
    가 매긴 `storage.usage_records` 의 순번이다. 내역이 없거나 목록이 아니면 그 열쇠는 빠진다(부르는 쪽은 "모른다" 로 읽는다). 원문은 필요한 run 만 읽는다."""
    from backend import storage

    wanted: dict[str, set[int]] = {}
    for run_id, seq in keys:
        wanted.setdefault(str(run_id), set()).add(int(seq))
    out: dict[tuple[str, int], list[Any]] = {}
    ids = sorted(wanted)
    with begin() as c:
        for i in range(0, len(ids), 200):
            for r in c.execute(sa.select(_schema.runs.c.run_id, _schema.runs.c.doc).where(_schema.runs.c.run_id.in_(ids[i:i + 200]))):
                records = storage.usage_records(r.doc) if isinstance(r.doc, dict) else []
                for seq in wanted.get(r.run_id, ()):
                    e = records[seq] if 0 <= seq < len(records) else None
                    tk = e.get("tokens") if isinstance(e, dict) else None
                    rows = tk.get("per_request") if isinstance(tk, dict) else None
                    if isinstance(rows, list) and rows:
                        out[(r.run_id, seq)] = list(rows)
    return out


# ── 채팅 세션 ────────────────────────────────────────────────────────
def upsert_session(doc: dict[str, Any], *, file_mtime_ns: Optional[int] = None,
                   conn: Optional[sa.Connection] = None) -> None:
    sid = doc.get("id")
    if not isinstance(sid, str) or not sid:
        return
    doc = _clean(doc)                     # NUL·NaN — Postgres 가 거절하는 값(감사 S-11)
    row = {**_tenancy_columns(), "id": sid, "updated_at": str(doc.get("updated_at") or ""),
           "title": doc.get("title") if isinstance(doc.get("title"), str) else None,
           "turns": doc.get("turns") if isinstance(doc.get("turns"), int) else None,
           "file_mtime_ns": file_mtime_ns, "doc": doc}

    def _do(c: sa.Connection) -> None:
        n = c.execute(sa.update(_schema.chat_sessions).where(_schema.chat_sessions.c.id == sid)
                      .values(**{k: v for k, v in row.items() if k != "id"})).rowcount
        if not n:
            c.execute(sa.insert(_schema.chat_sessions).values(**row))

    if conn is not None:
        _bind_workspace(conn)
        _do(conn)
    else:
        with begin() as c:
            _do(c)


def delete_session(sid: str, *, conn: Optional[sa.Connection] = None) -> bool:
    def _do(c: sa.Connection) -> bool:
        return bool(c.execute(sa.delete(_schema.chat_sessions).where(_schema.chat_sessions.c.id == sid)).rowcount)

    if conn is not None:
        _bind_workspace(conn)
        return _do(conn)
    with begin() as c:
        return _do(c)


def get_session(sid: str) -> Optional[dict[str, Any]]:
    with begin() as c:
        v = c.execute(sa.select(_schema.chat_sessions.c.doc).where(_schema.chat_sessions.c.id == sid)).scalar()
    return v if isinstance(v, dict) else None


def list_sessions(limit: Optional[int] = None) -> list[dict[str, Any]]:
    """최신순(updated_at, 그다음 id) — 파일 모드의 mtime 순과 같은 뜻이다. `limit` 이 있으면 최근 그만큼만 읽는다(`ORDER BY … LIMIT` —
    대화 검색의 본문 범위. 기본 `None` 은 지금과 같이 전부)."""
    query = sa.select(_schema.chat_sessions.c.doc).order_by(_schema.chat_sessions.c.updated_at.desc(), _schema.chat_sessions.c.id.desc())
    if limit is not None:
        query = query.limit(max(0, int(limit)))
    with begin() as c:
        rows = c.execute(query).all()
    return [r[0] for r in rows if isinstance(r[0], dict)]


# 목록 응답이 안 쓰는 큰 칸 — 트랜스크립트(`messages` 최대 400개)와 컨텍스트 복원용 `history`.
SESSION_HEAVY_KEYS = ("messages", "history")


def list_session_summaries() -> list[dict[str, Any]]:
    """`list_sessions` 와 같은 순서·같은 문서에서 트랜스크립트만 **DB 에서** 빼고 읽는다(감사 S-16).

    DB 모드는 보관함을 자르지 않아(D114) 표가 계속 자란다. 사이드바 목록이 전문을 전부 끌어오면 한 번 읽을 때마다
    세션 수 × 트랜스크립트가 오간다. Postgres 는 `jsonb - key`, SQLite(테스트)는 `json_remove` 다 — 둘 다 값의
    타입(불린·배열·객체)을 그대로 둔다. 미리보기(`preview`)는 트랜스크립트의 꼬리 글 몇 개만 앞부분을 잘라 꺼내 만든다 —
    파일 모드와 같은 규칙(`sessions.preview_of`)이고 전문은 여전히 오가지 않는다.
    """
    from backend import sessions

    doc = _schema.chat_sessions.c.doc
    keep = sessions.PREVIEW_CHARS * 2       # 앞 공백은 SQL 이 걷고, 유니코드 공백까지 걷어도 상한을 채울 만큼
    with begin() as c:
        if c.dialect.name == "postgresql":
            slim: Any = doc
            for k in SESSION_HEAVY_KEYS:
                slim = slim.op("-")(sa.literal(k, sa.Text))

            def at(*path: Any) -> Any:
                return sa.func.jsonb_extract_path_text(doc, *map(str, path))
        else:
            slim = sa.func.json_remove(doc, *(f"$.{k}" for k in SESSION_HEAVY_KEYS))

            def at(*path: Any) -> Any:
                steps = (f".{p}" if isinstance(p, str) else f"[#{p}]" if p < 0 else f"[{p}]" for p in path)
                return sa.func.json_extract(doc, "$" + "".join(steps))
        tail = [at("messages", -n, "text") for n in range(1, sessions.PREVIEW_TAIL + 1)] + [at("history", -1, 1), at("history", -1, 0)]
        rows = c.execute(sa.select(sa.type_coerce(slim, _schema.JSONDoc), *(sa.func.substr(sa.func.ltrim(t, " \t\r\n"), 1, keep) for t in tail))
                         .order_by(_schema.chat_sessions.c.updated_at.desc(), _schema.chat_sessions.c.id.desc())).all()
    return [{**r[0], "preview": sessions.preview_of(r[1:])} for r in rows if isinstance(r[0], dict)]


def set_state(key: str, value: Any, *, conn: Optional[sa.Connection] = None) -> None:
    if key == TENANCY_WORKSPACE_KEY:
        raise WorkspaceBindingError("Workspace binding cannot be changed")
    row = {"key": key, "updated_at": _now_iso(), "value": value}

    def _do(c: sa.Connection) -> None:
        n = c.execute(sa.update(_schema.app_state).where(_schema.app_state.c.key == key)
                      .values(updated_at=row["updated_at"], value=value)).rowcount
        if not n:
            c.execute(sa.insert(_schema.app_state).values(**row))

    if conn is not None:
        _bind_workspace(conn)
        _do(conn)
    else:
        with begin() as c:
            _do(c)


def get_state(key: str) -> Any:
    with begin() as c:
        return c.execute(sa.select(_schema.app_state.c.value).where(_schema.app_state.c.key == key)).scalar()


def delete_state(key: str, *, conn: Optional[sa.Connection] = None) -> None:
    if key == TENANCY_WORKSPACE_KEY:
        raise WorkspaceBindingError("Workspace binding cannot be deleted")
    if conn is not None:
        _bind_workspace(conn)
        conn.execute(sa.delete(_schema.app_state).where(_schema.app_state.c.key == key))
        return
    with begin() as c:
        c.execute(sa.delete(_schema.app_state).where(_schema.app_state.c.key == key))


def sync_sessions() -> dict[str, int]:
    """`runs/chat/sessions/*.json` → chat_sessions. 파일이 더 새로울 때만 다시 적고, 사라진 파일의 행은 지운다."""
    from backend import sessions

    counts = {"indexed": 0, "skipped": 0, "errors": 0, "deleted": 0}
    d = sessions.sessions_dir()
    seen: set[str] = set()
    with begin() as c:
        known = {r[0]: r[1] for r in c.execute(sa.select(_schema.chat_sessions.c.id, _schema.chat_sessions.c.file_mtime_ns))}
        for p in sorted(d.glob("*.json")):
            try:
                st = p.stat()
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                counts["errors"] += 1
                continue
            if not isinstance(raw, dict) or not raw.get("id"):
                counts["errors"] += 1
                continue
            sid = str(raw["id"])
            seen.add(sid)
            if known.get(sid) == st.st_mtime_ns:
                counts["skipped"] += 1
                continue
            done = _index_in_savepoint(c, str(p), lambda r=raw, m=st.st_mtime_ns: (
                upsert_session(sessions.sanitize_doc(r), file_mtime_ns=m, conn=c) or True))
            counts["indexed" if done else "errors"] += 1
        for sid in known:
            if sid not in seen:
                delete_session(sid, conn=c)
                counts["deleted"] += 1
        set_state("sessions_last_sync", {"at": _now_iso(), **counts}, conn=c)
    return counts


# ── 기동·CLI ─────────────────────────────────────────────────────────
def rebind() -> dict[str, Any]:
    """명시적으로 파생 표만 비우고 현재 뿌리로 묶어 재색인한다. 기억 정본·스키마·파일은 손대지 않는다."""
    global _down_until, _down_error, _connection_down_url, _probe_context
    _tenancy_columns()                 # 신원이 깨졌으면 삭제 전에 거절한다.
    selected = engine()                # 호스티드 URL 거절도 우회하지 않는다.
    lock = _sqlite_transaction_lock if selected.dialect.name == "sqlite" else contextlib.nullcontext()
    with lock, selected.connect() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.begin()
            conn.execute(sa.text("LOCK TABLE app_state, runs, run_calls, chat_sessions IN SHARE ROW EXCLUSIVE MODE"))
        try:
            # 목록을 열거한다. metadata 전체 삭제·TRUNCATE CASCADE는 기억까지 지울 수 있다.
            for table in (_schema.run_calls, _schema.runs, _schema.chat_sessions, _schema.app_state):
                conn.execute(sa.delete(table))
            _bind_workspace(conn)
            with _engine_lock:
                conn.commit()
                # 재색인이 실패해도 다음 sync에서 다시 시도한다.
                _down_until, _down_error, _connection_down_url, _probe_context = 0.0, None, None, None
                _invalidate_probe()
        except BaseException:
            conn.rollback()
            raise
    with selected.connect() as conn:
        inspector = sa.inspect(conn)
        if any(not {"org_id", "workspace_id"} <= {column["name"] for column in inspector.get_columns(table.name)}
               for table in (_schema.runs, _schema.run_calls, _schema.chat_sessions)):
            # rebind는 스키마를 바꾸지 않는다. 옛 바인딩은 해제됐으므로 이제 upgrade가 증명 거절 없이 돈다.
            raise WorkspaceBindingError("Index rebound; its schema needs an upgrade before re-indexing. "
                                        "Run `nabla db upgrade`, then `nabla db sync`. Canonical memory is preserved.")
    return {"runs": sync_runs(), "sessions": sync_sessions()}


def startup() -> dict[str, Any]:
    """서버 기동 시 한 번 — 마이그레이션 적용 + 전량 sync. 실패는 경고로 접는다(파일 모드로 뜬다)."""
    if not configured():
        return {"configured": False}
    out: dict[str, Any] = {"configured": True, "url": masked_url()}
    why = refusal()
    if why:
        _log.warning("database refused - %s", why)
        out["ok"], out["error"] = False, why
        return out
    try:
        out["revision"] = upgrade()
        out["runs"] = sync_runs()
        out["sessions"] = sync_sessions()
        out["ok"] = True
        _log.info("database ready — %s · runs %s · sessions %s", masked_url(), out["runs"], out["sessions"])
    except Exception as exc:  # noqa: BLE001
        _mark_down(exc)
        out["ok"] = False
        out["error"] = _down_error
    return out


def status() -> dict[str, Any]:
    """`nabla db status` — 설정·연결·리비전·건수."""
    h = health()
    if not h["configured"] or not h["ok"]:
        return h
    with begin() as c:
        h["runs"] = int(c.execute(sa.select(sa.func.count()).select_from(_schema.runs)).scalar() or 0)
        h["run_calls"] = int(c.execute(sa.select(sa.func.count()).select_from(_schema.run_calls)).scalar() or 0)
        h["chat_sessions"] = int(c.execute(sa.select(sa.func.count()).select_from(_schema.chat_sessions)).scalar() or 0)
        h["runs_last_sync"] = c.execute(sa.select(_schema.app_state.c.value).where(_schema.app_state.c.key == "runs_last_sync")).scalar()
    try:
        h["revision"], h["head"] = current_revision(), head_revision()
    except Exception as exc:  # noqa: BLE001 — alembic_version 표가 아직 없으면 리비전이 없는 것
        h["revision"], h["head"], h["revision_error"] = None, None, str(exc)[:200]
    return h


def main(argv: Optional[list[str]] = None) -> int:
    """`nabla db <upgrade|sync|status|rebind>` 와 `python -m backend.db` 의 몸체."""
    import argparse

    from backend.env import load_env

    load_env()
    p = argparse.ArgumentParser(prog="nabla db", description="database index maintenance (files stay canonical)")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("upgrade", help="apply schema migrations (alembic upgrade head)")
    ps = sub.add_parser("sync", help="re-index runs/ and chat sessions from files")
    ps.add_argument("--no-prune", action="store_true", help="keep rows whose files are gone")
    sub.add_parser("status", help="connection, revision and row counts")
    sub.add_parser("rebind", help="clear derived index/app_state and rebuild for this root; preserve canonical memory")
    args = p.parse_args(argv)
    if not configured():
        print(f"{ENV_URL} is not set — running in file mode (nothing to do)")
        return 2 if args.cmd else 0
    why = refusal()
    if why and args.cmd in ("upgrade", "sync", "rebind"):
        print(why)
        return 2
    if args.cmd == "rebind":
        import sys

        print("Warning: replacing this database's derived index and app_state with this data root. "
              "Stop other processes using this index first. Canonical memory is preserved.", file=sys.stderr)
        try:
            result = rebind()
        except WorkspaceBindingError as exc:
            print(str(exc))
            return 2
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.cmd == "upgrade":
        try:
            revision = upgrade()
        except WorkspaceBindingError as exc:
            print(str(exc))
            return 2
        print(f"schema at revision {revision or '(none)'} — {masked_url()}")
        return 0
    if args.cmd == "sync":
        try:
            r = sync_runs(prune=not args.no_prune)
            s = sync_sessions()
        except WorkspaceBindingError as exc:
            print(str(exc))
            return 2
        print(json.dumps({"runs": r, "sessions": s}, ensure_ascii=False))
        return 0
    if args.cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0
    p.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover — 수동 진입점
    raise SystemExit(main())
