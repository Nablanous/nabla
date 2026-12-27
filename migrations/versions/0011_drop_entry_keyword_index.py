"""읽는 쪽이 없는 옛 키워드 색인을 걷는다 (D544 의 뒷정리)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23

키워드 검색은 0005 부터 판마다의 색인(`memory_revision_fts` · `memory_revisions.search_tsv`)만 읽는다. 항목마다의 옛 색인(0002)은 옛 앱으로 되돌아갈 때를 위해 남겨 둔 것이고 그동안에도 저장할 때마다
채워졌다 — 1,500자짜리 기억이면 파일의 5분의 1이 이 사본이다. 되돌아갈 창(0.4.0 앞의 앱)이 지났다. 검색의 답과 기억의 글은 그대로다.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

_SQLITE_TRIGGERS = {
    "tg_memory_fts_ai": "AFTER INSERT ON memory_entries BEGIN INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END",
    "tg_memory_fts_ad": "AFTER DELETE ON memory_entries BEGIN DELETE FROM memory_fts WHERE id = old.id; END",
    "tg_memory_fts_au": "AFTER UPDATE OF body ON memory_entries BEGIN DELETE FROM memory_fts WHERE id = old.id; INSERT INTO memory_fts (id, body) VALUES (new.id, new.body); END",
}


def upgrade() -> None:
    # 중단된 SQLite 마이그레이션이 남긴 것 위에서도 다시 돈다 — 이미 없는 것은 건너뛴다
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS tg_memory_entries_tsv ON memory_entries")
        op.execute("DROP INDEX IF EXISTS ix_memory_entries_fts")
    elif bind.dialect.name == "sqlite":
        for trigger in _SQLITE_TRIGGERS:
            op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        op.execute("DROP TABLE IF EXISTS memory_fts")
    if "search_tsv" in {c["name"] for c in sa.inspect(bind).get_columns("memory_entries")}:
        op.drop_column("memory_entries", "search_tsv")


def downgrade() -> None:
    op.add_column("memory_entries", sa.Column("search_tsv", sa.Text().with_variant(TSVECTOR(), "postgresql")))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("UPDATE memory_entries SET search_tsv = to_tsvector('pg_catalog.english', COALESCE(body, ''))")
        op.execute("CREATE TRIGGER tg_memory_entries_tsv BEFORE INSERT OR UPDATE OF body ON memory_entries "
                   "FOR EACH ROW EXECUTE FUNCTION tsvector_update_trigger(search_tsv, 'pg_catalog.english', body)")
        op.execute("CREATE INDEX ix_memory_entries_fts ON memory_entries USING gin (search_tsv)")
    elif op.get_bind().dialect.name == "sqlite":
        op.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(id UNINDEXED, body, tokenize = 'porter unicode61')")
        op.execute("INSERT INTO memory_fts (id, body) SELECT id, body FROM memory_entries")
        for trigger, does in _SQLITE_TRIGGERS.items():
            op.execute(f"CREATE TRIGGER {trigger} {does}")
