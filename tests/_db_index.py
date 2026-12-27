"""공유 PostgreSQL 시험 인덱스의 투영과 바인딩을 마이그레이션 전에 비운다."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from backend import db


def clear_postgres_index() -> None:
    """*_test DB만 비운다. 기억 정본과 Alembic 리비전은 그대로 둔다."""
    url = db.url()
    selected = sa.engine.make_url(url) if url else None
    if (selected is None or selected.get_backend_name() != "postgresql"
            or not (selected.database or "").endswith("_test")):
        pytest.skip("NABLA_TEST_DATABASE_URL must point at a PostgreSQL *_test database")

    # db.begin()은 이전 시험의 바인딩을 먼저 검사한다. 시험 초기화만 원시 연결로 지운 뒤 제품의 upgrade()를 탄다.
    with db.engine().begin() as conn:
        existing = set(sa.inspect(conn).get_table_names())
        for table in (db.run_calls, db.runs, db.chat_sessions, db.app_state):
            if table.name in existing:
                conn.execute(sa.delete(table))
