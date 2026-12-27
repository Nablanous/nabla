"""에이전트 고유 기억 범위(`agent` scope)와 소유 에이전트 열(`owner_agent_id`)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11

Universal Memory 에 `agent` 범위와 `owner_agent_id` 열을 더한다(Persistent Agent v2 Phase 2).
- `owner_agent_id` 는 기억의 소유 주체(`personal:<id>` · `roster:<id>`)이고, `by_agent` 는 작성자 출처다.
- 기존 `personal` · `task` · `workspace` · `org` 행과 `0008_memory_captures` 의 `memory_captures` 테이블은 모두 보존된다.
- SQLite 는 `CHECK` 제약을 제자리에서 바꿀 수 없으므로 `PRAGMA foreign_keys = OFF`(트랜잭션 밖) 상태에서 새 표로 복사한 뒤
  원 표를 지우고 이름을 바꾸며(`memory_revisions` · `memory_sources` · `memory_links` · `memory_vectors` · `memory_captures`
  외래 키 보존), FTS5 동기화 트리거 셋과 색인을 복구한 뒤 `PRAGMA foreign_keys` 원복 및 `PRAGMA foreign_key_check` 를 검증한다.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

OLD_SCOPES = ("personal", "task", "workspace", "org")
NEW_SCOPES = ("personal", "task", "agent", "workspace", "org")
KINDS = ("semantic", "episodic")
STATUSES = ("inferred", "confirmed", "retired")
ORIGINS = ("human", "agent_api", "run_promotion", "import")
BODY_MAX = 4000
AGENT_OWNER_CHECK = "(scope <> 'agent' AND owner_agent_id IS NULL) OR (scope = 'agent' AND owner_agent_id IS NOT NULL)"

_BASE_COLUMNS = (
    "id", "scope", "owner_id", "task_id", "workspace_id", "org_id", "kind", "status", "body", "body_hash",
    "tags", "importance", "support", "origin", "by_agent", "by_user", "connection", "session_id", "run_id",
    "version", "created_at", "updated_at", "last_used_at", "retired_at", "retired_reason", "purged_at",
    "latest_revision_id", "search_tsv",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _sqlite_delete_agent_rows() -> None:
    """downgrade 시 `scope = 'agent'` 행과 모든 자식 행 · FTS5 행을 `foreign_keys` 설정과 무관하게 정리한다."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    agent_ids = "SELECT id FROM memory_entries WHERE scope = 'agent'"
    if insp.has_table("memory_links"):
        op.execute(sa.text(
            f"DELETE FROM memory_links WHERE source_id IN ({agent_ids}) OR target_id IN ({agent_ids})"
        ))
    if insp.has_table("memory_captures"):
        op.execute(sa.text(f"DELETE FROM memory_captures WHERE memory_id IN ({agent_ids})"))
    if insp.has_table("memory_vectors"):
        op.execute(sa.text(f"DELETE FROM memory_vectors WHERE memory_id IN ({agent_ids})"))
    if insp.has_table("memory_sources"):
        op.execute(sa.text(f"DELETE FROM memory_sources WHERE memory_id IN ({agent_ids})"))
    if insp.has_table("memory_revisions"):
        op.execute(sa.text(f"DELETE FROM memory_revisions WHERE memory_id IN ({agent_ids})"))
    op.execute(sa.text("DELETE FROM memory_entries WHERE scope = 'agent'"))
    # FTS5 정합성 보장 (트리거가 비활성화되었거나 이전 단계에서 어긋난 잔여 행까지 정리)
    if insp.has_table("memory_revision_fts") and insp.has_table("memory_revisions"):
        op.execute(sa.text(
            "DELETE FROM memory_revision_fts WHERE revision_id NOT IN (SELECT revision_id FROM memory_revisions)"
        ))
    if insp.has_table("memory_fts"):
        op.execute(sa.text(
            "DELETE FROM memory_fts WHERE id NOT IN (SELECT id FROM memory_entries)"
        ))


def _sqlite_rebuild_memory_entries(*, with_agent_scope: bool) -> None:
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction or bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        raise RuntimeError("0009 requires an SQLite migration transaction with foreign_keys disabled")

    if not with_agent_scope:
        _sqlite_delete_agent_rows()

    tmp = "_memory_entries_0009_tmp"
    scopes = NEW_SCOPES if with_agent_scope else OLD_SCOPES
    cols: list[sa.Column | sa.CheckConstraint] = [
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.String(64)),
        sa.Column("task_id", sa.String(160)),
    ]
    if with_agent_scope:
        cols.append(sa.Column("owner_agent_id", sa.String(160)))
    cols.extend([
        sa.Column("workspace_id", sa.String(64)),
        sa.Column("org_id", sa.String(64)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_hash", sa.String(64), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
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
        sa.Column("latest_revision_id", sa.String(40)),
        sa.Column("search_tsv", sa.Text()),
        sa.CheckConstraint(_in("scope", scopes), name="ck_memory_entries_scope"),
        *(
            [sa.CheckConstraint(AGENT_OWNER_CHECK, name="ck_memory_entries_agent_owner")]
            if with_agent_scope
            else []
        ),
        sa.CheckConstraint(_in("kind", KINDS), name="ck_memory_entries_kind"),
        sa.CheckConstraint(_in("status", STATUSES), name="ck_memory_entries_status"),
        sa.CheckConstraint(_in("origin", ORIGINS), name="ck_memory_entries_origin"),
        sa.CheckConstraint("importance >= 0 AND importance <= 1", name="ck_memory_entries_importance"),
        sa.CheckConstraint("support >= 1", name="ck_memory_entries_support"),
        sa.CheckConstraint(f"length(body) <= {BODY_MAX}", name="ck_memory_entries_body"),
    ])

    op.create_table(tmp, *cols)
    if with_agent_scope:
        dst = ", ".join((*_BASE_COLUMNS[:4], "owner_agent_id", *_BASE_COLUMNS[4:]))
        src = ", ".join((*_BASE_COLUMNS[:4], "NULL", *_BASE_COLUMNS[4:]))
        op.execute(sa.text(f"INSERT INTO {tmp} ({dst}) SELECT {src} FROM memory_entries"))
    else:
        col_list = ", ".join(_BASE_COLUMNS)
        op.execute(sa.text(f"INSERT INTO {tmp} ({col_list}) SELECT {col_list} FROM memory_entries WHERE scope <> 'agent'"))
    for trigger in ("tg_memory_fts_au", "tg_memory_fts_ad", "tg_memory_fts_ai"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger}"))
    op.drop_table("memory_entries")
    op.rename_table(tmp, "memory_entries")
    op.create_index("ix_memory_entries_scope_owner", "memory_entries", ["scope", "owner_id"])
    op.create_index("ix_memory_entries_scope_task", "memory_entries", ["scope", "task_id"])
    if with_agent_scope:
        op.create_index("ix_memory_entries_scope_agent", "memory_entries", ["scope", "owner_agent_id"])
    op.create_index("ix_memory_entries_body_hash", "memory_entries", ["scope", "body_hash"])
    op.create_index("ix_memory_entries_by_agent", "memory_entries", ["by_agent"])
    op.create_index("ix_memory_entries_created_at", "memory_entries", ["created_at"])
    op.create_index("ix_memory_entries_status", "memory_entries", ["status"])
    # 0002 가 만든 FTS5 동기화 트리거를 그대로 되살린다
    op.execute("CREATE TRIGGER tg_memory_fts_ai AFTER INSERT ON memory_entries BEGIN "
               "INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END")
    op.execute("CREATE TRIGGER tg_memory_fts_ad AFTER DELETE ON memory_entries BEGIN "
               "DELETE FROM memory_fts WHERE id = old.id; END")
    op.execute("CREATE TRIGGER tg_memory_fts_au AFTER UPDATE OF body ON memory_entries BEGIN "
               "DELETE FROM memory_fts WHERE id = old.id; INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END")

    violations = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed after 0009 rebuild: {violations[:5]}")


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        _sqlite_rebuild_memory_entries(with_agent_scope=True)
        return
    op.add_column("memory_entries", sa.Column("owner_agent_id", sa.String(160)))
    op.drop_constraint("ck_memory_entries_scope", "memory_entries", type_="check")
    op.create_check_constraint("ck_memory_entries_scope", "memory_entries", _in("scope", NEW_SCOPES))
    op.create_check_constraint("ck_memory_entries_agent_owner", "memory_entries", AGENT_OWNER_CHECK)
    op.create_index("ix_memory_entries_scope_agent", "memory_entries", ["scope", "owner_agent_id"])


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        _sqlite_rebuild_memory_entries(with_agent_scope=False)
        return
    op.drop_index("ix_memory_entries_scope_agent", table_name="memory_entries")
    op.drop_constraint("ck_memory_entries_agent_owner", "memory_entries", type_="check")
    op.execute(sa.text("DELETE FROM memory_entries WHERE scope = 'agent'"))
    op.drop_constraint("ck_memory_entries_scope", "memory_entries", type_="check")
    op.create_check_constraint("ck_memory_entries_scope", "memory_entries", _in("scope", OLD_SCOPES))
    op.drop_column("memory_entries", "owner_agent_id")
