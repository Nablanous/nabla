"""정제 대기열 (D718)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-02

run 끝 에피소드(D717) 하나를 사람이 고른 Curator 에이전트로 정제하는 일 한 줄(Nabla Memory 로드맵 PR-4). 더하기만 한다 — 기존 설치는 0줄로 시작하고,
Curator 를 켜지 않은 설치에는 줄이 생기지 않는다. 본문은 싣지 않는다 — 정제할 때 에피소드의 지금 판을 읽는다. 에피소드를 잊으면 그 줄도 지워진다
(`ON DELETE CASCADE`). 한 run · 한 에피소드는 한 줄이다(UNIQUE).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

STATES = ("queued", "running", "done", "failed", "skipped", "refused")
_INDEX_NAME = "ix_memory_captures_state"
_INDEX_COLUMNS = ["state", "updated_at"]
_EXPECTED_COLUMNS = {
    "capture_id": False,
    "run_id": False,
    "memory_id": False,
    "task_id": False,
    "project_key": True,
    "state": False,
    "reason": True,
    "attempts": False,
    "curator": True,
    "curator_run_id": True,
    "written": False,
    "linked": False,
    "lease_until": True,
    "created_at": False,
    "updated_at": False,
}


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _create_table() -> None:
    op.create_table(
        "memory_captures",
        sa.Column("capture_id", sa.String(40), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("memory_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.String(160), nullable=False),
        sa.Column("project_key", sa.Text),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("curator", sa.String(160)),
        sa.Column("curator_run_id", sa.String(64)),
        sa.Column("written", sa.Integer, nullable=False),
        sa.Column("linked", sa.Integer, nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", name="uq_memory_captures_run"),
        sa.UniqueConstraint("memory_id", name="uq_memory_captures_memory"),
        sa.CheckConstraint(_in("state", STATES), name="ck_memory_captures_state"),
        sa.CheckConstraint("attempts >= 0 AND written >= 0 AND linked >= 0", name="ck_memory_captures_counts"),
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        insp = sa.inspect(bind)
        if insp.has_table("memory_captures"):
            have = {c["name"]: bool(c["nullable"]) for c in insp.get_columns("memory_captures")}
            if have != _EXPECTED_COLUMNS:
                raise RuntimeError(f"Existing memory_captures table has unexpected columns: {sorted(have)}")
            pk = list((insp.get_pk_constraint("memory_captures") or {}).get("constrained_columns") or [])
            if pk != ["capture_id"]:
                raise RuntimeError(f"Existing memory_captures table has unexpected primary key: {pk}")
            indexes = {ix["name"]: list(ix.get("column_names") or []) for ix in insp.get_indexes("memory_captures")}
            if _INDEX_NAME not in indexes:
                op.create_index(_INDEX_NAME, "memory_captures", _INDEX_COLUMNS)
            elif indexes[_INDEX_NAME] != _INDEX_COLUMNS:
                raise RuntimeError(f"Existing {_INDEX_NAME} index has unexpected columns: {indexes[_INDEX_NAME]}")
            return
    _create_table()
    op.create_index(_INDEX_NAME, "memory_captures", _INDEX_COLUMNS)


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="memory_captures")
    op.drop_table("memory_captures")
