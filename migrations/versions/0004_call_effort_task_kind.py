"""run_calls 의 effort · task_kind 열 (D174 OR3)

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-14
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("run_calls", sa.Column("effort", sa.String(32)))
    op.add_column("run_calls", sa.Column("task_kind", sa.String(32)))


def downgrade() -> None:
    with op.batch_alter_table("run_calls") as batch_op:
        batch_op.drop_column("task_kind")
        batch_op.drop_column("effort")
