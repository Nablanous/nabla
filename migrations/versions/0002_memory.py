"""기억 항목 · 출처 (D175)

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-12

임베딩 표(`memory_vectors`)는 이 리비전이 아니라 `backend.db.ensure_memory_vectors` 가 만든다 — pgvector 가 없는 DB 에서도 이
리비전은 서야 하고(그래야 runs 인덱스가 계속 돈다), 나중에 pgvector 를 깐 DB 는 다음 기동에서 그 표를 얻는다. 내릴 때는 그 표도
지운다(이 리비전의 표를 가리키는 외래 키가 있다).

두 백엔드(2026-10-13 제품 결정 — SQLite 가 기본, PostgreSQL 은 Team · 클라우드): 키워드 검색의 색인만 다르다. PostgreSQL 은 저장 tsvector +
GIN, SQLite 는 FTS5 가상 표(`memory_fts`) + 동기화 트리거다. FTS5 표는 본문의 사본을 스스로 든다(external content 가 아니다) — 문자열 기본
키 표의 rowid 는 VACUUM 에서 바뀔 수 있어 rowid 로 잇는 외부 내용 표는 어긋날 수 있다. 행은 `id` 로 잇는다.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# backend/db.py 의 타입 · 값과 같아야 한다 — tests/governance/test_db_migrations.py 가 열 이름을 대조한다.
JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")
BigSerial = sa.Integer().with_variant(sa.BigInteger(), "postgresql")
SCOPES = ("personal", "task", "workspace", "org")
KINDS = ("semantic", "episodic")
STATUSES = ("inferred", "confirmed", "retired")
ORIGINS = ("human", "agent_api", "run_promotion", "import")
BODY_MAX = 4000


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "memory_entries",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.String(64)),
        sa.Column("task_id", sa.String(160)),
        sa.Column("workspace_id", sa.String(64)),
        sa.Column("org_id", sa.String(64)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_hash", sa.String(64), nullable=False),
        sa.Column("tags", JSONDoc, nullable=False),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column("support", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("by_agent", sa.String(160)),
        sa.Column("by_user", sa.String(64)),
        sa.Column("connection", sa.String(64)),
        sa.Column("session_id", sa.String(160)),
        sa.Column("run_id", sa.String(64)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.Column("retired_reason", sa.String(32)),
        sa.Column("purged_at", sa.DateTime(timezone=True)),
        sa.Column("search_tsv", sa.Text().with_variant(TSVECTOR(), "postgresql")),
        sa.CheckConstraint(_in("scope", SCOPES), name="ck_memory_entries_scope"),
        sa.CheckConstraint(_in("kind", KINDS), name="ck_memory_entries_kind"),
        sa.CheckConstraint(_in("status", STATUSES), name="ck_memory_entries_status"),
        sa.CheckConstraint(_in("origin", ORIGINS), name="ck_memory_entries_origin"),
        sa.CheckConstraint("importance >= 0 AND importance <= 1", name="ck_memory_entries_importance"),
        sa.CheckConstraint("support >= 1", name="ck_memory_entries_support"),
        sa.CheckConstraint(f"length(body) <= {BODY_MAX}", name="ck_memory_entries_body"),
    )
    op.create_index("ix_memory_entries_scope_owner", "memory_entries", ["scope", "owner_id"])
    op.create_index("ix_memory_entries_scope_task", "memory_entries", ["scope", "task_id"])
    op.create_index("ix_memory_entries_body_hash", "memory_entries", ["scope", "body_hash"])
    op.create_index("ix_memory_entries_by_agent", "memory_entries", ["by_agent"])
    op.create_index("ix_memory_entries_created_at", "memory_entries", ["created_at"])
    op.create_index("ix_memory_entries_status", "memory_entries", ["status"])

    op.create_table(
        "memory_sources",
        sa.Column("id", BigSerial, primary_key=True, autoincrement=True),
        sa.Column("memory_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("by_agent", sa.String(160)),
        sa.Column("by_user", sa.String(64)),
        sa.Column("connection", sa.String(64)),
        sa.Column("task_id", sa.String(160)),
        sa.Column("session_id", sa.String(160)),
        sa.Column("run_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_memory_sources_memory_id", "memory_sources", ["memory_id"])

    if op.get_bind().dialect.name == "postgresql":
        # 키워드 검색(Postgres 전문 검색) — 본문의 tsvector 를 저장 열에 두고 GIN 으로 찾는다(PostgreSQL 문서 12.4.3 의 내장 트리거).
        # 질의마다 `to_tsvector` 를 다시 재면 범위의 모든 행을 다시 파싱한다(1만 행에서 쓰기 한 번에 100ms 넘게 — 벤치가 잡았다).
        # english 설정은 영어 낱말을 어간으로 접고 한글 낱말은 그대로 둔다.
        op.execute("CREATE TRIGGER tg_memory_entries_tsv BEFORE INSERT OR UPDATE OF body ON memory_entries "
                   "FOR EACH ROW EXECUTE FUNCTION tsvector_update_trigger(search_tsv, 'pg_catalog.english', body)")
        op.execute("CREATE INDEX ix_memory_entries_fts ON memory_entries USING gin (search_tsv)")
        # 꼬리표 거르기(`tags @> '["x"]'`) — jsonb_path_ops 는 포함 연산자만 받는 대신 작고 빠르다
        op.execute("CREATE INDEX ix_memory_entries_tags ON memory_entries USING gin (tags jsonb_path_ops)")
    elif op.get_bind().dialect.name == "sqlite":
        # 키워드 검색(SQLite FTS5) — porter 는 영어 낱말을 어간으로 접고(Postgres 의 english 설정과 같은 쪽) 한글 낱말은 그대로 둔다
        op.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(id UNINDEXED, body, tokenize = 'porter unicode61')")
        op.execute("CREATE TRIGGER tg_memory_fts_ai AFTER INSERT ON memory_entries BEGIN "
                   "INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END")
        op.execute("CREATE TRIGGER tg_memory_fts_ad AFTER DELETE ON memory_entries BEGIN "
                   "DELETE FROM memory_fts WHERE id = old.id; END")
        op.execute("CREATE TRIGGER tg_memory_fts_au AFTER UPDATE OF body ON memory_entries BEGIN "
                   "DELETE FROM memory_fts WHERE id = old.id; INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_vectors")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_memory_entries_tags")
        op.execute("DROP INDEX IF EXISTS ix_memory_entries_fts")
        op.execute("DROP TRIGGER IF EXISTS tg_memory_entries_tsv ON memory_entries")
    elif op.get_bind().dialect.name == "sqlite":
        for trigger in ("tg_memory_fts_au", "tg_memory_fts_ad", "tg_memory_fts_ai"):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        op.execute("DROP TABLE IF EXISTS memory_fts")
    op.drop_index("ix_memory_sources_memory_id", table_name="memory_sources")
    op.drop_table("memory_sources")
    for ix in ("ix_memory_entries_status", "ix_memory_entries_created_at", "ix_memory_entries_by_agent",
               "ix_memory_entries_body_hash", "ix_memory_entries_scope_task", "ix_memory_entries_scope_owner"):
        op.drop_index(ix, table_name="memory_entries")
    op.drop_table("memory_entries")
