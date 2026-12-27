"""기억의 core 블록 (D546)

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-30

에이전트가 세션을 넘어 고쳐 쓰는 작은 작업 문맥(PRD §9). 사실 저장소와 따로다 — 검색에 섞이지 않고, 켜진 설치의 세션 시작에 그대로 실린다. 더하기만 한다. 기존 설치의 블록은 0개로 시작한다.
`partition_key` 는 서버가 주인 · 에이전트 · 범위 · 과제로 짓는 값이다 — 비어 있을 수 있는 칸을 그대로 UNIQUE 에 넣으면 NULL 끼리 겹쳐도 막지 못한다(PRD §5.1).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

MUTABILITY = ("human_locked", "agent_owned")
SCOPES = ("personal", "task")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "memory_core_blocks",
        sa.Column("block_id", sa.String(40), primary_key=True),
        sa.Column("partition_key", sa.String(512), nullable=False),
        sa.Column("label", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.String(64)),
        sa.Column("agent_id", sa.String(160), nullable=False),
        sa.Column("task_id", sa.String(160)),
        sa.Column("mutability", sa.String(16), nullable=False),
        sa.Column("char_limit", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("written_by_person", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("partition_key", "label", name="uq_memory_core_blocks_label"),
        sa.CheckConstraint(_in("mutability", MUTABILITY), name="ck_memory_core_blocks_mutability"),
        sa.CheckConstraint(_in("scope", SCOPES), name="ck_memory_core_blocks_scope"),
        sa.CheckConstraint("length(body) <= char_limit", name="ck_memory_core_blocks_size"),
    )
    op.create_index("ix_memory_core_blocks_agent", "memory_core_blocks", ["agent_id", "owner_id"])
    op.create_table(
        "memory_core_revisions",
        sa.Column("block_id", sa.String(40), sa.ForeignKey("memory_core_blocks.block_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("by_agent", sa.String(160)),
        sa.Column("by_user", sa.String(64)),
        sa.Column("connection", sa.String(64)),
        sa.Column("session_id", sa.String(160)),
        sa.Column("run_id", sa.String(64)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("memory_core_revisions")
    op.drop_index("ix_memory_core_blocks_agent", table_name="memory_core_blocks")
    op.drop_table("memory_core_blocks")
