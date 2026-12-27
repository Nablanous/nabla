"""기억 사이의 링크 (D716)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02

기억 항목 둘을 잇는 방향 있는 관계 한 줄(Nabla Memory 로드맵 PR-2). 더하기만 한다 — 기존 설치의 링크는 0개로 시작한다.
양 끝은 `memory_entries` 를 가리키고 항목을 잊으면 링크도 같이 지워진다(`ON DELETE CASCADE`). 같은 두 끝 · 같은 관계는 한 줄이고(UNIQUE),
자기 자신을 가리키는 링크는 표가 거절한다. 방향 없는 관계(`related` · `contradicts`)는 서버가 두 끝을 id 순으로 적어 거꾸로 된 중복도 막는다.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

RELATIONS = ("related", "supports", "contradicts", "supersedes", "derived_from", "part_of")
ORIGINS = ("human", "agent", "auto")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "memory_links",
        sa.Column("link_id", sa.String(40), primary_key=True),
        sa.Column("source_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("by_agent", sa.String(160)),
        sa.Column("by_user", sa.String(64)),
        sa.Column("connection", sa.String(64)),
        sa.Column("session_id", sa.String(160)),
        sa.Column("run_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_id", "target_id", "relation", name="uq_memory_links_edge"),
        sa.CheckConstraint("source_id <> target_id", name="ck_memory_links_self"),
        sa.CheckConstraint(_in("relation", RELATIONS), name="ck_memory_links_relation"),
        sa.CheckConstraint(_in("origin", ORIGINS), name="ck_memory_links_origin"),
    )
    op.create_index("ix_memory_links_target", "memory_links", ["target_id"])


def downgrade() -> None:
    op.drop_index("ix_memory_links_target", table_name="memory_links")
    op.drop_table("memory_links")
