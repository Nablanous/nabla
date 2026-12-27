"""기억 Phase 2 의 기반 — revision · 작업 큐 · 전송 원장 · 예산 · 멱등 키 (D544)

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-30

더하기만 한다. P0 행의 id · 본문 · 상태 · 출처 · support · 시각은 그대로이고, 항목마다 초기 revision 하나가 생긴다(PRD §11-3): 시스템 시각은 이 마이그레이션의 시각, 사건 시각은 모름(NULL),
`temporal_origin = legacy_unknown`. P0 는 status · 꼬리표의 과거 판을 남기지 않았으므로 `created_at` 을 복사해 그때도 지금 상태였던 것처럼 꾸미지 않는다. 본문을 지운(`purged_at`) 행은 revision 에도
본문과 해시가 없고, 옛 해시를 남기지 않게 항목의 해시도 비운다.

임베딩 표(`memory_vectors`)는 Alembic 밖의 표다(`db.ensure_memory_vectors`) — 있을 때만 칸을 더하고, 없으면 나중에 새 칸을 가진 채로 생긴다.

SQLite 의 `memory_entries` 는 batch 로 다시 만들지 않는다 — FTS 트리거가 사라진다. 칸은 `ALTER TABLE` 로 더하고 뺀다.
"""
from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

# backend/db.py 의 타입 · 값과 같아야 한다 — tests/governance/test_db_migrations.py 가 열 이름을 대조한다.
JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")
STATUSES = ("inferred", "confirmed", "retired")
TEMPORAL_ORIGINS = ("explicit", "write_time", "legacy_unknown")
JOB_STATES = ("queued", "leased", "done", "failed", "paused", "cancelled")
ATTEMPT_STATES = ("intent", "ok", "error", "unknown")
RESERVATION_STATES = ("held", "settled", "released", "unknown")
BODY_MAX = 4000


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    op.add_column("memory_entries", sa.Column("latest_revision_id", sa.String(40)))
    op.create_table(
        "memory_revisions",
        sa.Column("revision_id", sa.String(40), primary_key=True),
        sa.Column("memory_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text()),
        sa.Column("body_hash", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("tags", JSONDoc, nullable=False),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_to", sa.DateTime(timezone=True)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
        sa.Column("temporal_origin", sa.String(16), nullable=False),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("supersedes_revision_id", sa.String(40)),
        sa.Column("by_agent", sa.String(160)),
        sa.Column("by_user", sa.String(64)),
        sa.Column("connection", sa.String(64)),
        sa.Column("session_id", sa.String(160)),
        sa.Column("run_id", sa.String(64)),
        sa.Column("search_tsv", sa.Text().with_variant(TSVECTOR(), "postgresql")),
        sa.CheckConstraint(_in("status", STATUSES), name="ck_memory_revisions_status"),
        sa.CheckConstraint(_in("temporal_origin", TEMPORAL_ORIGINS), name="ck_memory_revisions_origin"),
        sa.CheckConstraint("valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to", name="ck_memory_revisions_valid"),
        sa.CheckConstraint("invalidated_at IS NULL OR recorded_at < invalidated_at", name="ck_memory_revisions_recorded"),
        sa.CheckConstraint(f"body IS NULL OR length(body) <= {BODY_MAX}", name="ck_memory_revisions_body"),
    )
    op.create_index("ix_memory_revisions_memory", "memory_revisions", ["memory_id", "invalidated_at"])
    op.create_index("ix_memory_revisions_recorded", "memory_revisions", ["memory_id", "recorded_at"])
    op.create_index("ix_memory_revisions_hash", "memory_revisions", ["body_hash"])

    # 키워드 색인을 먼저 — 아래의 초기 revision 이 트리거를 지나 색인에 들어간다(PRD §5.2 "새 revision 문서 rebuild")
    if dialect == "postgresql":
        op.execute("CREATE TRIGGER tg_memory_revisions_tsv BEFORE INSERT OR UPDATE OF body ON memory_revisions "
                   "FOR EACH ROW EXECUTE FUNCTION tsvector_update_trigger(search_tsv, 'pg_catalog.english', body)")
        op.execute("CREATE INDEX ix_memory_revisions_fts ON memory_revisions USING gin (search_tsv)")
    elif dialect == "sqlite":
        op.execute("CREATE VIRTUAL TABLE memory_revision_fts USING fts5(revision_id UNINDEXED, body, tokenize = 'porter unicode61')")
        op.execute("CREATE TRIGGER tg_memory_revision_fts_ai AFTER INSERT ON memory_revisions WHEN new.body IS NOT NULL BEGIN "
                   "INSERT INTO memory_revision_fts (revision_id, body) VALUES (new.revision_id, new.body); END")
        op.execute("CREATE TRIGGER tg_memory_revision_fts_ad AFTER DELETE ON memory_revisions BEGIN "
                   "DELETE FROM memory_revision_fts WHERE revision_id = old.revision_id; END")
        op.execute("CREATE TRIGGER tg_memory_revision_fts_au AFTER UPDATE OF body ON memory_revisions BEGIN "
                   "DELETE FROM memory_revision_fts WHERE revision_id = old.revision_id; "
                   "INSERT INTO memory_revision_fts (revision_id, body) SELECT new.revision_id, new.body WHERE new.body IS NOT NULL; END")

    # 초기 revision — id 는 항목 id 에서 낸다(`mem_<hex>` → `rev_<hex>`). 무작위가 없어 다시 재어 볼 수 있다
    entries = sa.table("memory_entries", *[sa.column(name) for name in (
        "id", "version", "body", "body_hash", "status", "tags", "importance", "by_agent", "by_user", "connection", "session_id",
        "run_id", "purged_at", "latest_revision_id")])
    revisions = sa.table("memory_revisions", *[sa.column(name) for name in (
        "revision_id", "memory_id", "version", "body", "body_hash", "status", "tags", "importance", "recorded_at", "temporal_origin",
        "operation", "by_agent", "by_user", "connection", "session_id", "run_id")])
    rev_id = sa.literal("rev_") + sa.func.substr(entries.c.id, 5)
    alive = entries.c.purged_at.is_(None)
    op.execute(revisions.insert().from_select(
        ["revision_id", "memory_id", "version", "body", "body_hash", "status", "tags", "importance", "recorded_at", "temporal_origin",
         "operation", "by_agent", "by_user", "connection", "session_id", "run_id"],
        sa.select(rev_id, entries.c.id, entries.c.version, sa.case((alive, entries.c.body), else_=None),
                  sa.case((alive, entries.c.body_hash), else_=None), entries.c.status, entries.c.tags, entries.c.importance,
                  sa.literal(datetime.now(timezone.utc), sa.DateTime(timezone=True)), sa.literal("legacy_unknown"), sa.literal("legacy"),
                  entries.c.by_agent, entries.c.by_user, entries.c.connection, entries.c.session_id, entries.c.run_id)))
    op.execute(entries.update().values(latest_revision_id=rev_id))
    op.execute(entries.update().where(entries.c.purged_at.isnot(None)).values(body_hash=""))

    op.create_table(
        "memory_jobs",
        sa.Column("job_id", sa.String(40), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=False),
        sa.Column("memory_id", sa.String(40)),
        sa.Column("revision_id", sa.String(40)),
        sa.Column("fingerprint", sa.String(64)),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("lease_owner", sa.String(64)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(40)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("dedupe_key", name="uq_memory_jobs_dedupe"),
        sa.CheckConstraint(_in("state", JOB_STATES), name="ck_memory_jobs_state"),
    )
    op.create_index("ix_memory_jobs_state", "memory_jobs", ["state", "next_attempt_at"])
    op.create_index("ix_memory_jobs_memory", "memory_jobs", ["memory_id"])
    op.create_table(
        "memory_job_attempts",
        sa.Column("job_id", sa.String(40), sa.ForeignKey("memory_jobs.job_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("attempt_no", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(32)),
        sa.Column("model", sa.String(200)),
        sa.Column("endpoint_host", sa.String(255)),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(40)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("reservation_id", sa.String(40)),
        sa.Column("reserved_micros", sa.BigInteger(), nullable=False),
        sa.Column("cost_micros", sa.BigInteger()),
        sa.Column("usage_kind", sa.String(16)),
        sa.CheckConstraint(_in("status", ATTEMPT_STATES), name="ck_memory_job_attempts_status"),
    )
    op.create_table(
        "memory_job_inputs",
        sa.Column("job_id", sa.String(40), primary_key=True),
        sa.Column("attempt_no", sa.Integer(), primary_key=True),
        sa.Column("ordinal", sa.Integer(), primary_key=True),
        sa.Column("memory_id", sa.String(40), nullable=False),
        sa.Column("revision_id", sa.String(40)),
        sa.Column("version", sa.Integer()),
        sa.Column("role", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["job_id", "attempt_no"], ["memory_job_attempts.job_id", "memory_job_attempts.attempt_no"],
                                ondelete="CASCADE", name="fk_memory_job_inputs_attempt"),
    )
    op.create_index("ix_memory_job_inputs_memory", "memory_job_inputs", ["memory_id"])
    op.create_table(
        "memory_budget_days",
        sa.Column("payer", sa.String(64), primary_key=True),
        sa.Column("day", sa.String(10), primary_key=True),
        sa.Column("reserved_micros", sa.BigInteger(), nullable=False),
        sa.Column("spent_micros", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "memory_budget_reservations",
        sa.Column("reservation_id", sa.String(40), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("job_id", sa.String(40)),
        sa.Column("amount_micros", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(_in("state", RESERVATION_STATES), name="ck_memory_budget_reservations_state"),
    )
    op.create_index("ix_memory_budget_reservations_day", "memory_budget_reservations", ["payer", "day", "state"])
    op.create_table(
        "memory_requests",
        sa.Column("writer_key", sa.String(255), primary_key=True),
        sa.Column("request_id", sa.String(128), primary_key=True),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("response", JSONDoc, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_memory_requests_created_at", "memory_requests", ["created_at"])

    # 임베딩 표 — 있을 때만(PRD §5.2 "존재/부재를 먼저 검사"). 옛 줄은 지금의 본문에서 지은 것으로 표시하고 지문은 모른다(NULL)
    if sa.inspect(bind).has_table("memory_vectors"):
        op.add_column("memory_vectors", sa.Column("body_hash", sa.String(64)))
        op.add_column("memory_vectors", sa.Column("fingerprint", sa.String(64)))
        vectors = sa.table("memory_vectors", sa.column("memory_id"), sa.column("body_hash"))
        op.execute(vectors.update().values(body_hash=sa.select(entries.c.body_hash).where(entries.c.id == vectors.c.memory_id).scalar_subquery()))


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("memory_vectors"):
        columns = {c["name"] for c in sa.inspect(bind).get_columns("memory_vectors")}
        for name in ("fingerprint", "body_hash"):
            if name in columns:
                op.execute(f"ALTER TABLE memory_vectors DROP COLUMN {name}")
    op.drop_index("ix_memory_requests_created_at", table_name="memory_requests")
    op.drop_table("memory_requests")
    op.drop_index("ix_memory_budget_reservations_day", table_name="memory_budget_reservations")
    op.drop_table("memory_budget_reservations")
    op.drop_table("memory_budget_days")
    op.drop_index("ix_memory_job_inputs_memory", table_name="memory_job_inputs")
    op.drop_table("memory_job_inputs")
    op.drop_table("memory_job_attempts")
    op.drop_index("ix_memory_jobs_memory", table_name="memory_jobs")
    op.drop_index("ix_memory_jobs_state", table_name="memory_jobs")
    op.drop_table("memory_jobs")
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_memory_revisions_fts")
        op.execute("DROP TRIGGER IF EXISTS tg_memory_revisions_tsv ON memory_revisions")
    elif bind.dialect.name == "sqlite":
        for trigger in ("tg_memory_revision_fts_au", "tg_memory_revision_fts_ad", "tg_memory_revision_fts_ai"):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        op.execute("DROP TABLE IF EXISTS memory_revision_fts")
    op.drop_index("ix_memory_revisions_hash", table_name="memory_revisions")
    op.drop_index("ix_memory_revisions_recorded", table_name="memory_revisions")
    op.drop_index("ix_memory_revisions_memory", table_name="memory_revisions")
    op.drop_table("memory_revisions")
    op.execute("ALTER TABLE memory_entries DROP COLUMN latest_revision_id")
