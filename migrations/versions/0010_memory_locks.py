"""잠근 기억과 읽기 허락 (D785)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-23

조직 · Workspace 기억 가운데 사람이 잠근 것은 에이전트가 허락을 받아야 읽는다. 더하기만 한다 — 기존 설치의 행은 모두 잠기지 않은 채다.

- `memory_entries` 의 세 칸: 언제 · 누가 잠갔고, 에이전트에게 보이는 이름이 무엇인가.
- `memory_sealed`: 잠근 기억의 글. 검색 · 꾸러미 · 그래프 · 이력 · 임베딩이 읽는 행(`memory_entries` · `memory_revisions`)에서 글을 빼 이 표로 옮긴다 — 그 길 가운데
  하나가 잠금을 잊어도 새어 나갈 글이 없다. `token` 은 판의 `body_hash` 자리에 서는 무작위 값이다(글의 해시를 두면 짐작한 글이 맞는지 잴 수 있다).
- `memory_access`: 에이전트의 읽기 요청과 사람의 답. 글은 없다. 기억을 잊으면 같이 지워진다(`ON DELETE CASCADE`).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

STATES = ("waiting", "allowed", "refused", "ended")
_INDEX_NAME = "ix_memory_access_state"
_INDEX_COLUMNS = ["state", "asked_at"]
_ENTRY_COLUMNS = (("locked_at", sa.DateTime(timezone=True)), ("locked_by", sa.String(64)), ("locked_name", sa.String(120)))


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    # 중단된 SQLite 마이그레이션이 남긴 것 위에서도 다시 돈다(0008 과 같은 까닭) — 이미 있는 칸 · 표는 건너뛴다
    insp = sa.inspect(op.get_bind())
    have = {c["name"] for c in insp.get_columns("memory_entries")}
    for name, kind in _ENTRY_COLUMNS:
        if name not in have:
            op.add_column("memory_entries", sa.Column(name, kind))
    if not insp.has_table("memory_sealed"):
        op.create_table(
            "memory_sealed",
            sa.Column("memory_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("token", sa.String(64), primary_key=True),
            sa.Column("body", sa.Text, nullable=False),
        )
    if not insp.has_table("memory_access"):
        op.create_table(
            "memory_access",
            sa.Column("access_id", sa.String(40), primary_key=True),
            sa.Column("memory_id", sa.String(40), sa.ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
            sa.Column("session_key", sa.String(160), nullable=False),
            sa.Column("agent_id", sa.String(160), nullable=False),
            sa.Column("owner_id", sa.String(64)),
            sa.Column("run_id", sa.String(64)),
            sa.Column("reason", sa.Text, nullable=False),
            sa.Column("state", sa.String(16), nullable=False),
            sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("decided_at", sa.DateTime(timezone=True)),
            sa.Column("decided_by", sa.String(64)),
            sa.Column("expires_at", sa.DateTime(timezone=True)),
            sa.Column("used_at", sa.DateTime(timezone=True)),
            sa.UniqueConstraint("memory_id", "session_key", "agent_id", name="uq_memory_access_asker"),
            sa.CheckConstraint(_in("state", STATES), name="ck_memory_access_state"),
        )
    if _INDEX_NAME not in {ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes("memory_access")}:
        op.create_index(_INDEX_NAME, "memory_access", _INDEX_COLUMNS)


def downgrade() -> None:
    # 잠근 글을 원래 행으로 돌려놓고 내려간다 — 표만 지우면 글이 사라진다. 해시는 모르는 채로 둔다(합치기의 열쇠일 뿐이고 다음 쓰기가 새로 적는다)
    op.execute(sa.text(
        "UPDATE memory_revisions SET body = (SELECT s.body FROM memory_sealed s "
        "WHERE s.memory_id = memory_revisions.memory_id AND s.token = memory_revisions.body_hash) "
        "WHERE body IS NULL AND EXISTS (SELECT 1 FROM memory_sealed s "
        "WHERE s.memory_id = memory_revisions.memory_id AND s.token = memory_revisions.body_hash)"))
    op.execute(sa.text(
        "UPDATE memory_entries SET body = COALESCE((SELECT r.body FROM memory_revisions r "
        "WHERE r.revision_id = memory_entries.latest_revision_id), body) WHERE locked_at IS NOT NULL"))
    op.drop_index(_INDEX_NAME, table_name="memory_access")
    op.drop_table("memory_access")
    op.drop_table("memory_sealed")
    for name, _kind in reversed(_ENTRY_COLUMNS):
        op.drop_column("memory_entries", name)
