"""기억 시험의 공용 픽스처 — 두 백엔드(D175, 2026-10-13 제품 결정: SQLite 가 기본, PostgreSQL 은 Team · 클라우드)와 결정론 임베딩.

`memdb` 는 시험마다 두 번 돈다 — `sqlite`(데이터 뿌리의 `memory/memory.db`, 설치 없음 — 어느 스위트에서나 돈다)와 `postgresql`(실 Postgres
`NABLA_TEST_DATABASE_URL`, 이름이 `_test` 로 끝나는 DB 만 — URL 이 없으면 건너뛴다). DB 시험 파일은 `test_db_memory_*.py` 라 `db` 마커가 붙고
CI 의 Postgres 잡(`-m db`, pgvector 이미지)이 두 백엔드를 모두 돌린다. 기본 스위트는 SQLite 쪽을 돌린다. Postgres 에만 있는 행동(잠금 대기 ·
문장 시간 제한 · 닿지 않는 서버 · pgvector · HNSW)을 재는 시험은 `postgres` 를 쓴다. 시험이 표를 볼 때는 `memory_database`(그 백엔드의 엔진)를
지난다 — `db.engine()` 은 Nabla 의 인덱스 DB 이고 SQLite 백엔드에서는 설정돼 있지 않다.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import database as memory_database

from _db_index import clear_postgres_index

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc)


class Clock:
    """주입하는 시계 — 시험은 벽시계를 읽지 않는다."""

    def __init__(self, at: datetime = T0):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **kw) -> None:
        self.at = self.at + timedelta(**kw)


class HashEmbedder:
    """낱말 주머니를 해시로 접은 64차원 단위 벡터 — 같은 낱말이 많을수록 가깝다. 시험 · 벤치 전용이고 제품의 의미 검색이 아니다."""
    model = "test-hash-64"
    dim = 64

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in re.findall(r"\w+", t.lower()):
                v[int(hashlib.sha256(w.encode()).hexdigest(), 16) % self.dim] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


@pytest.fixture(params=["sqlite", "postgresql"])
def memdb(request, monkeypatch, tmp_path, tmp_path_factory, memory_on):
    """기억 저장소의 백엔드 하나 — 값은 `"sqlite"` 또는 `"postgresql"`. 기억을 켠다(`memory_on` — 시험의 기본은 꺼짐). SQLite 는 시험의
    `tmp_path` 를 데이터 뿌리로 삼는다(뒤에 뿌리를 같은 `tmp_path` 로 돌리는 픽스처 · 시험과 어긋나지 않게)."""
    from backend import storage
    from backend.memory import store as store_mod

    monkeypatch.setattr(storage, "root", lambda: tmp_path)      # 두 백엔드 모두 같은 시험 뿌리(Inbox · 레지스트리 · SQLite 파일)
    if request.param == "postgresql":
        url = os.environ.get("NABLA_TEST_DATABASE_URL")
        if not url:
            pytest.skip("NABLA_TEST_DATABASE_URL not set")
        if not url.split("?", 1)[0].rsplit("/", 1)[-1].endswith("_test"):
            pytest.skip("NABLA_TEST_DATABASE_URL must point at a *_test database")
        monkeypatch.setenv(db.ENV_URL, url)
        db.reset()
        clear_postgres_index()
        db.upgrade()
        with db.begin() as c:
            c.execute(sa.text("DELETE FROM memory_entries"))     # 출처 · 벡터 · 판은 외래 키로 같이 지워진다
            for table in ("memory_jobs", "memory_budget_reservations", "memory_budget_days", "memory_requests", "memory_core_blocks"):
                c.execute(sa.text(f"DELETE FROM {table}"))       # 원장은 항목을 따라 지워지지 않는다(묘비로 남는다)
    else:
        from _memory_template import fresh_memory_db

        monkeypatch.setenv(db.ENV_URL, "")
        db.reset()
        fresh_memory_db(tmp_path_factory, tmp_path)
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)
    yield request.param
    memory_database.reset()
    db.reset()


@pytest.fixture
def postgres(memdb):
    """PostgreSQL 에만 있는 행동을 재는 시험 — SQLite 백엔드에서는 건너뛴다."""
    if memdb != "postgresql":
        pytest.skip("PostgreSQL-only behaviour")
    return memdb


@pytest.fixture
def vectors(memdb):
    """의미 검색 시험 — 제공자를 고른 설치처럼 벡터 표를 청한다(의미 검색은 opt-in 이라 Postgres 의 `db.upgrade()` 는 기본 `none` 에서
    표를 만들지 않는다 — SQLite 는 늘 있다). pgvector 가 없는 Postgres 시험 DB 면 건너뛴다."""
    with memory_database.begin() as c:
        db.ensure_memory_vectors(c, enabled=True)
        if not sa.inspect(c).has_table("memory_vectors"):
            pytest.skip("pgvector is not installed in the test database")
    return True


@pytest.fixture
def clock():
    return Clock()
