"""로컬 인덱스와 기억 저장소가 공유하는 SQLAlchemy 메타데이터."""
from __future__ import annotations

from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index,
                        Integer, MetaData, String, Table, Text, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from backend.db import (MEMORY_SCOPES, MEMORY_KINDS, MEMORY_STATUSES, MEMORY_ORIGINS, MEMORY_BODY_MAX,
                        MEMORY_TEMPORAL_ORIGINS, MEMORY_JOB_STATES, MEMORY_ATTEMPT_STATES, MEMORY_RESERVATION_STATES,
                        MEMORY_LINK_RELATIONS, MEMORY_LINK_ORIGINS, MEMORY_CAPTURE_STATES, MEMORY_ACCESS_STATES)

# ── 스키마 ───────────────────────────────────────────────────────────
metadata = MetaData()

# JSON 은 Postgres 에서 JSONB — SQLite(테스트)는 TEXT 로 저장되는 JSON 타입이다.
JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")
# SQLite 의 자동 증가는 INTEGER PRIMARY KEY 여야 한다 — BigInteger PK 는 SQLite 에서 자동 증가가 안 된다.
BigSerial = Integer().with_variant(BigInteger(), "postgresql")

runs = Table(
    "runs", metadata,
    Column("run_id", String(64), primary_key=True),
    Column("org_id", String(64)),
    Column("workspace_id", String(64)),
    # run.json 의 timestamp 원문(로컬 naive ISO). 파일 모드가 문자열로 비교하므로 여기서도 문자열이다.
    Column("ts", String(40), nullable=False),
    Column("date", String(10), nullable=False),
    Column("structure_id", String(120)),
    Column("structure_name", Text),
    Column("mode", String(32)),
    Column("status", String(32)),
    Column("query", Text),
    Column("calls", Integer),
    Column("seconds", Float),
    Column("tokens_total", BigInteger),
    Column("cost_usd", Float),
    Column("rating", Integer),
    Column("rating_comment", Text),
    Column("workspace", Text),
    Column("mock_run", Boolean),
    Column("source", String(32)),
    Column("platform_agent", String(32)),
    Column("schema", Integer),
    # 파일 정본의 위치 — 상세 조회는 여기서 run.json 을 다시 읽는다(글롭 대신 O(1) 조회).
    Column("run_dir", Text, nullable=False),
    Column("file_mtime_ns", BigInteger, nullable=False),
    Column("file_size", BigInteger, nullable=False),
    Column("indexed_at", String(40), nullable=False),
    Column("doc", JSONDoc, nullable=False),
    Index("ix_runs_ts", "ts"),
    Index("ix_runs_date", "date"),
    Index("ix_runs_structure_id", "structure_id"),
    Index("ix_runs_status", "status"),
)

# `storage.usage_records(run)` 의 행 하나 = 여기 한 행. 새 run 은 call_executions, 옛 run 은
# node_executions 다(파일 모드와 같은 규칙). 토큰은 뜻이 다른 두 벌이고 인덱스 시점에 함께 계산한다:
# `tokens_*` 는 어댑터가 보고한 그대로(없으면 0, total 은 in+out 폴백), `ledger_*` 는
# `usage_ledger` 의 규칙(없음·추정·실측을 구분, 표시 텍스트 추정 폴백)이다.
run_calls = Table(
    "run_calls", metadata,
    Column("id", BigSerial, primary_key=True, autoincrement=True),
    Column("org_id", String(64)),
    Column("workspace_id", String(64)),
    Column("run_id", String(64), ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("ts", String(40), nullable=False),
    Column("date", String(10), nullable=False),
    Column("mock_run", Boolean),
    Column("platform_agent", String(32)),
    Column("node", String(160)),
    Column("iteration", Integer),
    Column("agent_id", String(120)),
    Column("model", String(120)),
    Column("submodel", String(160)),
    Column("effort", String(32)),
    Column("task_kind", String(32)),
    Column("status", String(32)),
    Column("tokens_in", BigInteger, nullable=False),
    Column("tokens_out", BigInteger, nullable=False),
    Column("tokens_total", BigInteger, nullable=False),
    Column("tokens_cached", BigInteger, nullable=False),
    Column("requests", BigInteger, nullable=False),
    Column("tokens_estimated", Boolean, nullable=False),
    Column("cost_usd", Float),
    Column("seconds", Float, nullable=False),
    Column("ledger_in", BigInteger),
    Column("ledger_out", BigInteger),
    Column("ledger_total", BigInteger),
    Column("ledger_estimated", Boolean, nullable=False),
    Column("ledger_source", String(40)),
    Column("ledger_requests", BigInteger, nullable=False),
    Column("ledger_cached", BigInteger, nullable=False),
    Column("ledger_cost_usd", Float),
    Column("ledger_seconds", Float, nullable=False),
    Column("error", Text),
    Index("ix_run_calls_run_id", "run_id"),
    Index("ix_run_calls_model_date", "model", "date"),
    Index("ix_run_calls_agent_date", "agent_id", "date"),
)

chat_sessions = Table(
    "chat_sessions", metadata,
    Column("id", String(64), primary_key=True),
    Column("org_id", String(64)),
    Column("workspace_id", String(64)),
    Column("updated_at", String(40), nullable=False),
    Column("title", Text),
    Column("turns", Integer),
    Column("file_mtime_ns", BigInteger),
    Column("doc", JSONDoc, nullable=False),
    Index("ix_chat_sessions_updated_at", "updated_at"),
)

# 키·값 한 표 — `runs_last_sync`·`sessions_last_sync` 같은 단건 상태.
app_state = Table(
    "app_state", metadata,
    Column("key", String(64), primary_key=True),
    Column("updated_at", String(40), nullable=False),
    Column("value", JSONDoc, nullable=False),
)


# ── 기억(D175) — 정본 표. 모듈 독스트링의 ⚠️ ─────────────────────────────
class Vector(sa.types.UserDefinedType):
    """pgvector 의 `vector` 열 — 열은 차원을 정하지 않는다(임베딩 모델마다 다르고 모델은 아직 고르지 않았다, D175).

    값은 `backend/memory/store.py` 가 `CAST(:v AS vector(N))` 로 글자('[1,2,3]')를 넘겨 쓰고 읽는다. `dim` 을 주면 `vector(N)` —
    차원별 부분 HNSW 색인의 식(`embedding::vector(N)`)과 질의의 캐스트가 같은 꼴이어야 색인을 탄다(pgvector README 의 "차원이 다른
    벡터를 한 열에" 절). SQLite(시험)는 모르는 타입 이름을 그대로 받는다 — 표 대조(`test_db_migrations`)만 그 위에서 돈다.
    """
    cache_ok = True

    def __init__(self, dim: Optional[int] = None):
        self.dim = dim

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({int(self.dim)})" if self.dim else "vector"



def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# 항목 하나 = 사실·결정 한 건. 범위의 열쇠는 범위마다 한 칸이다 — personal 은 owner_id(빈 값 = 이 설치의 로컬 주인, #37 §4.3),
# task 는 task_id(Inbox 의 task_<hex> 또는 암묵 과제 run:<id> · chat:<id>), agent 는 owner_agent_id(정규화 id personal:<id> · roster:<id>,
# 작성자 by_agent 와 분리된다), workspace · org 는 #37 phase 1 의 자리.
memory_entries = Table(
    "memory_entries", metadata,
    Column("id", String(40), primary_key=True),
    Column("scope", String(16), nullable=False),
    Column("owner_id", String(64)),
    Column("task_id", String(160)),
    Column("owner_agent_id", String(160)),
    Column("workspace_id", String(64)),
    Column("org_id", String(64)),
    Column("kind", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("body", Text, nullable=False),
    # 중복 합치기의 열쇠 — NFC · 줄 끝 · 앞뒤 공백만 접은 원문의 sha256(`backend/memory/models.body_hash`, D175)
    Column("body_hash", String(64), nullable=False),
    Column("tags", JSONDoc, nullable=False),
    Column("importance", Float, nullable=False),
    # 같은 내용을 쓴 서로 다른 세션 수(#37 §8.3) — 출처 행(`memory_sources`)에서 센다
    Column("support", Integer, nullable=False),
    # 출처 — 서버가 찍는다. 첫 쓰기의 것이고, 합쳐진 쓰기는 `memory_sources` 에 한 줄씩 더한다
    Column("origin", String(16), nullable=False),
    Column("by_agent", String(160)),
    Column("by_user", String(64)),
    Column("connection", String(64)),
    Column("session_id", String(160)),
    Column("run_id", String(64)),
    Column("version", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    # 마지막으로 호출 꾸러미에 실리거나 읽힌 때 — 쇠퇴의 시계(#37 §8.4)
    Column("last_used_at", DateTime(timezone=True)),
    Column("retired_at", DateTime(timezone=True)),
    Column("retired_reason", String(32)),
    # 폐기 30일 뒤 본문을 지운 때(묘비) — 행과 출처는 남는다
    Column("purged_at", DateTime(timezone=True)),
    # 마지막에 낸 판(D544) — 표시용 포인터다. 시간 · 상태의 정본은 `memory_revisions` 다
    Column("latest_revision_id", String(40)),
    # 잠금(D785, `backend/memory/locks.py`) — 잠근 때 · 잠근 사람(빈 값 = 이 설치의 주인) · 에이전트에게 보이는 이름. 잠근 글은 이 행과 판에 없고 `memory_sealed` 에 있다
    Column("locked_at", DateTime(timezone=True)),
    Column("locked_by", String(64)),
    Column("locked_name", String(120)),
    CheckConstraint(_in("scope", MEMORY_SCOPES), name="ck_memory_entries_scope"),
    CheckConstraint("(scope <> 'agent' AND owner_agent_id IS NULL) OR (scope = 'agent' AND owner_agent_id IS NOT NULL)",
                    name="ck_memory_entries_agent_owner"),
    CheckConstraint(_in("kind", MEMORY_KINDS), name="ck_memory_entries_kind"),
    CheckConstraint(_in("status", MEMORY_STATUSES), name="ck_memory_entries_status"),
    CheckConstraint(_in("origin", MEMORY_ORIGINS), name="ck_memory_entries_origin"),
    CheckConstraint("importance >= 0 AND importance <= 1", name="ck_memory_entries_importance"),
    CheckConstraint("support >= 1", name="ck_memory_entries_support"),
    CheckConstraint(f"length(body) <= {MEMORY_BODY_MAX}", name="ck_memory_entries_body"),
    Index("ix_memory_entries_scope_owner", "scope", "owner_id"),
    Index("ix_memory_entries_scope_task", "scope", "task_id"),
    Index("ix_memory_entries_scope_agent", "scope", "owner_agent_id"),
    Index("ix_memory_entries_body_hash", "scope", "body_hash"),
    Index("ix_memory_entries_by_agent", "by_agent"),
    Index("ix_memory_entries_created_at", "created_at"),
    Index("ix_memory_entries_status", "status"),
)

# 쓰기 한 번 = 한 줄. 같은 항목으로 합쳐진 쓰기도 출처를 잃지 않는다(#37 §8.4 "출처를 더한다").
memory_sources = Table(
    "memory_sources", metadata,
    Column("id", BigSerial, primary_key=True, autoincrement=True),
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("origin", String(16), nullable=False),
    Column("by_agent", String(160)),
    Column("by_user", String(64)),
    Column("connection", String(64)),
    Column("task_id", String(160)),
    Column("session_id", String(160)),
    Column("run_id", String(64)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_memory_sources_memory_id", "memory_id"),
)

# 판 하나 = 값(본문 · 상태 · 꼬리표 · 중요도)과 두 시간축(D544, PRD §5). 바꾸면 행을 고치지 않고 닫고 더한다(`backend/memory/revisions.py`). 키워드 색인은 판마다다 — Postgres 는 `search_tsv`,
# SQLite 는 FTS5 표 `memory_revision_fts`(0005 의 트리거).
memory_revisions = Table(
    "memory_revisions", metadata,
    Column("revision_id", String(40), primary_key=True),
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("body", Text),
    Column("body_hash", String(64)),
    Column("status", String(16), nullable=False),
    Column("tags", JSONDoc, nullable=False),
    Column("importance", Float, nullable=False),
    Column("valid_from", DateTime(timezone=True)),
    Column("valid_to", DateTime(timezone=True)),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    Column("invalidated_at", DateTime(timezone=True)),
    Column("temporal_origin", String(16), nullable=False),
    Column("operation", String(16), nullable=False),
    Column("supersedes_revision_id", String(40)),
    Column("by_agent", String(160)),
    Column("by_user", String(64)),
    Column("connection", String(64)),
    Column("session_id", String(160)),
    Column("run_id", String(64)),
    Column("search_tsv", Text().with_variant(TSVECTOR(), "postgresql")),
    CheckConstraint(_in("status", MEMORY_STATUSES), name="ck_memory_revisions_status"),
    CheckConstraint(_in("temporal_origin", MEMORY_TEMPORAL_ORIGINS), name="ck_memory_revisions_origin"),
    CheckConstraint("valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to", name="ck_memory_revisions_valid"),
    CheckConstraint("invalidated_at IS NULL OR recorded_at < invalidated_at", name="ck_memory_revisions_recorded"),
    CheckConstraint(f"body IS NULL OR length(body) <= {MEMORY_BODY_MAX}", name="ck_memory_revisions_body"),
    Index("ix_memory_revisions_memory", "memory_id", "invalidated_at"),
    Index("ix_memory_revisions_recorded", "memory_id", "recorded_at"),
    Index("ix_memory_revisions_hash", "body_hash"),
)

# 작업 하나 = 모델로 가는 일 하나(D544, PRD §5.1). 쓰기와 같은 트랜잭션에서 내고(outbox) 작업자가 DB lease 로 맡는다(`backend/memory/jobs.py`). 원문 · 키는 싣지 않는다.
memory_jobs = Table(
    "memory_jobs", metadata,
    Column("job_id", String(40), primary_key=True),
    Column("kind", String(16), nullable=False),
    Column("dedupe_key", String(200), nullable=False),
    Column("memory_id", String(40)),
    Column("revision_id", String(40)),
    Column("fingerprint", String(64)),
    Column("generation", Integer, nullable=False),
    Column("state", String(16), nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("next_attempt_at", DateTime(timezone=True)),
    Column("lease_owner", String(64)),
    Column("lease_until", DateTime(timezone=True)),
    Column("error_code", String(40)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    UniqueConstraint("dedupe_key", name="uq_memory_jobs_dedupe"),
    CheckConstraint(_in("state", MEMORY_JOB_STATES), name="ck_memory_jobs_state"),
    Index("ix_memory_jobs_state", "state", "next_attempt_at"),
    Index("ix_memory_jobs_memory", "memory_id"),
)
# 전송 원장 — 어느 판이 어느 제공자로 갔는가. 호출 전에 커밋하고 본문 · 키 · 응답은 없다. 기억을 잊어도 입력 행은 불투명한 id 로 남는다(외래 키가 없다, PRD §5.1 · §11)
memory_job_attempts = Table(
    "memory_job_attempts", metadata,
    Column("job_id", String(40), ForeignKey("memory_jobs.job_id", ondelete="CASCADE"), primary_key=True),
    Column("attempt_no", Integer, primary_key=True),
    Column("provider", String(32)),
    Column("model", String(200)),
    Column("endpoint_host", String(255)),
    Column("generation", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("error_code", String(40)),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True)),
    Column("reservation_id", String(40)),
    Column("reserved_micros", BigInteger, nullable=False),
    Column("cost_micros", BigInteger),
    Column("usage_kind", String(16)),
    CheckConstraint(_in("status", MEMORY_ATTEMPT_STATES), name="ck_memory_job_attempts_status"),
)
memory_job_inputs = Table(
    "memory_job_inputs", metadata,
    Column("job_id", String(40), primary_key=True),
    Column("attempt_no", Integer, primary_key=True),
    Column("ordinal", Integer, primary_key=True),
    Column("memory_id", String(40), nullable=False),
    Column("revision_id", String(40)),
    Column("version", Integer),
    Column("role", String(16), nullable=False),
    ForeignKeyConstraint(["job_id", "attempt_no"], ["memory_job_attempts.job_id", "memory_job_attempts.attempt_no"],
                         ondelete="CASCADE", name="fk_memory_job_inputs_attempt"),
    Index("ix_memory_job_inputs_memory", "memory_id"),
)
# 기억 전용 예산(D544, PRD §10) — 호출 전에 원자적으로 잡는다(`backend/memory/budget.py`). 정수 micro-USD 다
memory_budget_days = Table(
    "memory_budget_days", metadata,
    Column("payer", String(64), primary_key=True),
    Column("day", String(10), primary_key=True),
    Column("reserved_micros", BigInteger, nullable=False),
    Column("spent_micros", BigInteger, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
memory_budget_reservations = Table(
    "memory_budget_reservations", metadata,
    Column("reservation_id", String(40), primary_key=True),
    Column("payer", String(64), nullable=False),
    Column("day", String(10), nullable=False),
    Column("job_id", String(40)),
    Column("amount_micros", BigInteger, nullable=False),
    Column("state", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("settled_at", DateTime(timezone=True)),
    CheckConstraint(_in("state", MEMORY_RESERVATION_STATES), name="ck_memory_budget_reservations_state"),
    Index("ix_memory_budget_reservations_day", "payer", "day", "state"),
)
# 멱등 키(PRD §8) — 같은 쓴 쪽 · 같은 키 · 같은 내용은 처음 답을 다시 돌려준다. 같은 키에 다른 내용은 409 다
memory_requests = Table(
    "memory_requests", metadata,
    Column("writer_key", String(255), primary_key=True),
    Column("request_id", String(128), primary_key=True),
    Column("operation", String(32), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("response", JSONDoc, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_memory_requests_created_at", "created_at"),
)

# core 기억(D546, PRD §9) — 에이전트가 세션을 넘어 고쳐 쓰는 작은 작업 문맥. `partition_key` 는 서버가 짓는다(비어 있을 수 있는 칸을 UNIQUE 에 그대로 넣지 않는다)
memory_core_blocks = Table(
    "memory_core_blocks", metadata,
    Column("block_id", String(40), primary_key=True),
    Column("partition_key", String(512), nullable=False),
    Column("label", String(32), nullable=False),
    Column("scope", String(16), nullable=False),
    Column("owner_id", String(64)),
    Column("agent_id", String(160), nullable=False),
    Column("task_id", String(160)),
    Column("mutability", String(16), nullable=False),
    Column("char_limit", Integer, nullable=False),
    Column("position", Integer, nullable=False),
    Column("body", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("written_by_person", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("partition_key", "label", name="uq_memory_core_blocks_label"),
    CheckConstraint("mutability IN ('human_locked', 'agent_owned')", name="ck_memory_core_blocks_mutability"),
    CheckConstraint("scope IN ('personal', 'task')", name="ck_memory_core_blocks_scope"),
    CheckConstraint("length(body) <= char_limit", name="ck_memory_core_blocks_size"),
    Index("ix_memory_core_blocks_agent", "agent_id", "owner_id"),
)
memory_core_revisions = Table(
    "memory_core_revisions", metadata,
    Column("block_id", String(40), ForeignKey("memory_core_blocks.block_id", ondelete="CASCADE"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("body", Text, nullable=False),
    Column("operation", String(16), nullable=False),
    Column("by_agent", String(160)),
    Column("by_user", String(64)),
    Column("connection", String(64)),
    Column("session_id", String(160)),
    Column("run_id", String(64)),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
)

# 기억 사이의 링크(D716) — 항목 둘을 잇는 방향 있는 관계 한 줄. 항목을 잊으면 같이 지워지고, 같은 두 끝 · 같은 관계는 한 줄이다. 방향 없는 관계는 서버가 두 끝을 id 순으로 적는다
# (`backend/memory/graph.py`). 읽기는 양 끝을 모두 읽을 수 있는 호출자에게만 보인다 — 표는 범위 칸을 따로 갖지 않고 양 끝의 범위를 따른다
memory_links = Table(
    "memory_links", metadata,
    Column("link_id", String(40), primary_key=True),
    Column("source_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("target_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("relation", String(16), nullable=False),
    Column("origin", String(16), nullable=False),
    Column("by_agent", String(160)),
    Column("by_user", String(64)),
    Column("connection", String(64)),
    Column("session_id", String(160)),
    Column("run_id", String(64)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("source_id", "target_id", "relation", name="uq_memory_links_edge"),
    CheckConstraint("source_id <> target_id", name="ck_memory_links_self"),
    CheckConstraint(_in("relation", MEMORY_LINK_RELATIONS), name="ck_memory_links_relation"),
    CheckConstraint(_in("origin", MEMORY_LINK_ORIGINS), name="ck_memory_links_origin"),
    Index("ix_memory_links_target", "target_id"),
)

# 정제 대기열(D718) — run 끝 에피소드(D717) 하나를 사람이 고른 Curator 에이전트로 정제하는 일 한 줄. 본문은 없다 — 정제할 때 에피소드의 지금 판을 읽는다.
# 에피소드를 잊으면 같이 지워진다(정제가 잊힌 글을 되살리지 않게). 한 run · 한 에피소드는 한 줄이다. Curator 를 켜지 않은 설치에는 줄이 생기지 않는다
memory_captures = Table(
    "memory_captures", metadata,
    Column("capture_id", String(40), primary_key=True),
    Column("run_id", String(64), nullable=False),
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("task_id", String(160), nullable=False),
    Column("project_key", Text),
    Column("state", String(16), nullable=False),
    Column("reason", String(64)),
    Column("attempts", Integer, nullable=False),
    Column("curator", String(160)),
    Column("curator_run_id", String(64)),
    Column("written", Integer, nullable=False),
    Column("linked", Integer, nullable=False),
    Column("lease_until", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("run_id", name="uq_memory_captures_run"),
    UniqueConstraint("memory_id", name="uq_memory_captures_memory"),
    CheckConstraint(_in("state", MEMORY_CAPTURE_STATES), name="ck_memory_captures_state"),
    CheckConstraint("attempts >= 0 AND written >= 0 AND linked >= 0", name="ck_memory_captures_counts"),
    Index("ix_memory_captures_state", "state", "updated_at"),
)

# 잠근 기억의 글(D785) — 다른 표가 읽는 행에서 빼 여기에만 둔다. `token` 은 그 판의 `body_hash` 자리에 서는 무작위 값이다(글의 해시가 아니다 — 짐작한 글이 맞는지 재지 못하게)
memory_sealed = Table(
    "memory_sealed", metadata,
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), primary_key=True),
    Column("token", String(64), primary_key=True),
    Column("body", Text, nullable=False),
)

# 잠근 기억의 읽기 요청과 답(D785) — 한 기억 · 한 세션 · 한 에이전트에 한 줄이고 제자리에서 바뀐다. 늘 허락한 줄은 `session_key` 가 `*` 이고 기한이 없다. 글은 싣지 않는다
memory_access = Table(
    "memory_access", metadata,
    Column("access_id", String(40), primary_key=True),
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False),
    Column("session_key", String(160), nullable=False),
    Column("agent_id", String(160), nullable=False),
    Column("owner_id", String(64)),
    Column("run_id", String(64)),
    Column("reason", Text, nullable=False),
    Column("state", String(16), nullable=False),
    Column("asked_at", DateTime(timezone=True), nullable=False),
    Column("decided_at", DateTime(timezone=True)),
    Column("decided_by", String(64)),
    Column("expires_at", DateTime(timezone=True)),
    # 이 허락으로 글을 처음 읽은 때 — 읽은 세션의 대화 · run 은 자동으로 저장하지 않는다(글이 다른 기억으로 새지 않게)
    Column("used_at", DateTime(timezone=True)),
    UniqueConstraint("memory_id", "session_key", "agent_id", name="uq_memory_access_asker"),
    CheckConstraint(_in("state", MEMORY_ACCESS_STATES), name="ck_memory_access_state"),
    Index("ix_memory_access_state", "state", "asked_at"),
)

# 임베딩 — 임베딩 제공자를 고른(opt-in) 설치의 pgvector 가 있는 DB 에만 생긴다(`ensure_memory_vectors`). 항목 하나에 모델마다 한 줄이라
# 모델을 바꿔도 옛 줄을 지우지 않고 새 모델의 줄을 더한다. 검색은 지금 설정된 모델의 줄만 본다.
memory_vectors = Table(
    "memory_vectors", metadata,
    Column("memory_id", String(40), ForeignKey("memory_entries.id", ondelete="CASCADE"), primary_key=True),
    Column("model", String(200), primary_key=True),
    Column("dim", Integer, nullable=False),
    Column("embedding", Vector(), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # 어느 본문에서 어느 제공자로 지었나(D544) — 본문이 바뀌거나 끝점이 바뀐 벡터는 비교하지 않는다. NULL 은 옛 줄의 지문이다(모른다)
    Column("body_hash", String(64)),
    Column("fingerprint", String(64)),
)
