"""runs 인덱스 · 호출 원장 · 채팅 세션 · app_state (D114)

Revision ID: 0001
Revises:
Create Date: 2026-09-12
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# backend/db.py 의 타입과 같아야 한다 — tests/governance/test_db_migrations.py 가 열 이름을 대조한다.
JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")
BigSerial = sa.Integer().with_variant(sa.BigInteger(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("ts", sa.String(40), nullable=False),
        sa.Column("date", sa.String(10), nullable=False),
        sa.Column("structure_id", sa.String(120)),
        sa.Column("structure_name", sa.Text()),
        sa.Column("mode", sa.String(32)),
        sa.Column("status", sa.String(32)),
        sa.Column("query", sa.Text()),
        sa.Column("calls", sa.Integer()),
        sa.Column("seconds", sa.Float()),
        sa.Column("tokens_total", sa.BigInteger()),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("rating", sa.Integer()),
        sa.Column("rating_comment", sa.Text()),
        sa.Column("workspace", sa.Text()),
        sa.Column("mock_run", sa.Boolean()),
        sa.Column("source", sa.String(32)),
        sa.Column("platform_agent", sa.String(32)),
        sa.Column("schema", sa.Integer()),
        sa.Column("run_dir", sa.Text(), nullable=False),
        sa.Column("file_mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("indexed_at", sa.String(40), nullable=False),
        sa.Column("doc", JSONDoc, nullable=False),
    )
    op.create_index("ix_runs_ts", "runs", ["ts"])
    op.create_index("ix_runs_date", "runs", ["date"])
    op.create_index("ix_runs_structure_id", "runs", ["structure_id"])
    op.create_index("ix_runs_status", "runs", ["status"])

    op.create_table(
        "run_calls",
        sa.Column("id", BigSerial, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(64), sa.ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("ts", sa.String(40), nullable=False),
        sa.Column("date", sa.String(10), nullable=False),
        sa.Column("mock_run", sa.Boolean()),
        sa.Column("platform_agent", sa.String(32)),
        sa.Column("node", sa.String(160)),
        sa.Column("iteration", sa.Integer()),
        sa.Column("agent_id", sa.String(120)),
        sa.Column("model", sa.String(120)),
        sa.Column("submodel", sa.String(160)),
        sa.Column("status", sa.String(32)),
        sa.Column("tokens_in", sa.BigInteger(), nullable=False),
        sa.Column("tokens_out", sa.BigInteger(), nullable=False),
        sa.Column("tokens_total", sa.BigInteger(), nullable=False),
        sa.Column("tokens_cached", sa.BigInteger(), nullable=False),
        sa.Column("requests", sa.BigInteger(), nullable=False),
        sa.Column("tokens_estimated", sa.Boolean(), nullable=False),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("ledger_in", sa.BigInteger()),
        sa.Column("ledger_out", sa.BigInteger()),
        sa.Column("ledger_total", sa.BigInteger()),
        sa.Column("ledger_estimated", sa.Boolean(), nullable=False),
        sa.Column("ledger_source", sa.String(40)),
        sa.Column("ledger_requests", sa.BigInteger(), nullable=False),
        sa.Column("ledger_cached", sa.BigInteger(), nullable=False),
        sa.Column("ledger_cost_usd", sa.Float()),
        sa.Column("ledger_seconds", sa.Float(), nullable=False),
        sa.Column("error", sa.Text()),
    )
    op.create_index("ix_run_calls_run_id", "run_calls", ["run_id"])
    op.create_index("ix_run_calls_model_date", "run_calls", ["model", "date"])
    op.create_index("ix_run_calls_agent_date", "run_calls", ["agent_id", "date"])

    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("title", sa.Text()),
        sa.Column("turns", sa.Integer()),
        sa.Column("file_mtime_ns", sa.BigInteger()),
        sa.Column("doc", JSONDoc, nullable=False),
    )
    op.create_index("ix_chat_sessions_updated_at", "chat_sessions", ["updated_at"])

    op.create_table(
        "app_state",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("value", JSONDoc, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_state")
    op.drop_index("ix_chat_sessions_updated_at", table_name="chat_sessions")
    op.drop_table("chat_sessions")
    for ix in ("ix_run_calls_agent_date", "ix_run_calls_model_date", "ix_run_calls_run_id"):
        op.drop_index(ix, table_name="run_calls")
    op.drop_table("run_calls")
    for ix in ("ix_runs_status", "ix_runs_structure_id", "ix_runs_date", "ix_runs_ts"):
        op.drop_index(ix, table_name="runs")
    op.drop_table("runs")
