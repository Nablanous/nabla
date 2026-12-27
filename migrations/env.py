"""Alembic 환경 — 메타데이터는 `backend.db.metadata` 하나다.

URL 은 `backend.db._alembic_config` 가 `sqlalchemy.url` 로 넣어 준다(`nabla db upgrade`). alembic CLI 를
직접 쓸 때는 `NABLA_DATABASE_URL` 을 읽는다. 오프라인 모드는 쓰지 않는다 — 이 프로젝트의 마이그레이션은
서버 기동과 `nabla db upgrade` 가 직접 적용한다.

⚠️ 로깅 설정은 **alembic CLI 로 직접 돌 때만** 한다. `backend.db._alembic_config` 는
`attributes["configure_logger"] = False` 를 넣어 부른다 — 서버 기동(`db.startup`)이 여기를 지나기 때문이다.
`fileConfig` 의 기본값 `disable_existing_loggers=True` 는 uvicorn·nabla 로거를 전부 끈다. 2026-09-16 부터
9일 동안 상주 백엔드의 접근 로그·500 traceback·DB 다운 경고가 한 줄도 남지 않은 원인이 그것이었다.
CLI 로 돌 때도 이미 있는 로거는 끄지 않는다.
"""
from __future__ import annotations

import os
import sys
from contextlib import nullcontext
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import db as _db  # noqa: E402
from backend import hosted_db as _hosted  # noqa: E402

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", os.environ.get(_db.ENV_URL, ""))

# 호스티드(Supabase) 데이터베이스에는 이 마이그레이션이 만드는 로컬 인덱스 표를 만들지 않는다(D155) — 그 표는 프롬프트·답 본문을
# 담고, 호스티드 쪽은 `supabase/migrations/` 의 메타데이터 전용 스키마다. `nabla db upgrade` 가 아니라 alembic CLI 로 직접 불러도 막힌다.
_refused = _hosted.refusal(config.get_main_option("sqlalchemy.url"))
if _refused:
    raise RuntimeError(_refused)

target_metadata = _db.metadata


def _run_migrations(connection) -> None:
    sqlite = connection.dialect.name == "sqlite"
    transaction = _db.migration_transaction(connection) if sqlite and not connection.in_transaction() else nullcontext()
    with transaction:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=sqlite)
        with context.begin_transaction():
            context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run_migrations(connection)
        return
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}),
                                     prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _run_migrations(connection)


run_migrations_online()
