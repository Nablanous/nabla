"""기본 조직·워크스페이스의 파생 인덱스 열(#37 MP1). 옛 NULL 행은 DB 바인딩에 속한다.

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("runs", "run_calls", "chat_sessions"):
        op.add_column(table, sa.Column("org_id", sa.String(64), nullable=True))
        op.add_column(table, sa.Column("workspace_id", sa.String(64), nullable=True))


def downgrade() -> None:
    for table in ("chat_sessions", "run_calls", "runs"):
        op.drop_column(table, "workspace_id")
        op.drop_column(table, "org_id")
