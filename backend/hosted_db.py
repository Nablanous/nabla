"""호스티드(Supabase) 데이터베이스 정책(D155) — 로컬 인덱스를 거기에 쓰지 못하게 막고, 후일 메타데이터 전용 쓰기 경로가 쓸
연결 설정과 RLS 사용자 문맥을 한 곳에 둔다.

**왜 막나.** 로컬 인덱스(`backend/db.py`)는 run.json 전문(`runs.doc`)·프롬프트(`runs.query`)·작업 폴더 경로·채팅 전문
(`chat_sessions.doc`)을 표에 옮겨 적는다. `NABLA_DATABASE_URL` 을 Supabase 로 돌리면 기동 때 alembic 이 그 표들을 `public` 에
**RLS 없이** 만들고(`public` 은 API 로 노출되는 스키마다) `sync` 가 전량을 올린다 — 사용자의 모든 질문과 답이 익명 키로 읽힐 수 있는
상태가 한 번의 설정으로 생긴다. 호스티드 쪽에는 `supabase/migrations/` 의 메타데이터 전용 스키마만 간다. 그 쓰기 경로가 생기기
전까지 호스티드 URL 은 거절이다 — 안전벨트이지 보안 경계가 아니다(사용자 지정 도메인·IP 는 알아보지 못한다). 경계는 RLS 와
"무엇을 보내는가" 다.

**이 모듈이 하는 것(전부 순수 함수 · 아직 어떤 라우트에도 안 걸려 있다).**
- `refusal` — 호스티드 URL 이면 거절 사유. `backend.db` 의 `engine()`·`available()`·`upgrade()`·`startup()`·CLI 와 alembic `env.py` 가 부른다.
- `connect_args` — 호스티드 연결의 psycopg 인자(`sslmode=require`, 트랜잭션 풀러에서는 prepared statement 끔).
- `apply_user_context` / `user_scope` — **직접 Postgres 연결**에서 RLS 가 사용자를 알게 하는 트랜잭션 문맥. 아래 보안 주의를 읽어라.

**보안 주의 — 직접 연결의 사용자 문맥은 스스로 주장하는 값이다.** 이 경로(`nabla_app` 역할)는 접속 비밀번호를 쥔 쪽이 어떤 uuid 든 `sub` 로
적을 수 있다. 개인(BYO) 프로젝트에서 사용자 본인이 쥔 비밀번호로만 쓰는 모드다. 여러 사용자가 한 프로젝트를 공유하는 제품 클라우드에서는
DB 비밀번호를 기기에 두지 않고 PostgREST 에 **Supabase Auth 의 사용자 JWT** 로 말해야 한다 — 서버가 검증한 `sub` 만 RLS 가 믿는다.
"""
from __future__ import annotations

import contextlib
import json
import uuid
from typing import Any, Iterator, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import ArgumentError

# Supabase 가 DB 에 붙이는 호스트 꼬리 — 직접 연결 `db.<ref>.supabase.co`, 풀러 `aws-0-<region>.pooler.supabase.com`.
HOSTED_SUFFIXES = ("supabase.co", "supabase.com")
TRANSACTION_POOLER_PORT = 6543

REFUSAL = ("NABLA_DATABASE_URL points at a hosted Supabase database. The local index copies run files and chat "
           "transcripts (your prompts and answers) into plain tables, so it is refused there. The hosted design "
           "stores metadata only, behind row level security - see supabase/README.md.")


def host_of(url: Optional[str]) -> Optional[str]:
    """URL 의 호스트(소문자, 끝 점 없음). 읽을 수 없거나 호스트가 없으면(SQLite 파일 따위) None."""
    if not url:
        return None
    try:
        host = make_url(url).host
    except (ArgumentError, ValueError):
        return None
    return host.lower().rstrip(".") if host else None


def is_hosted(url: Optional[str]) -> bool:
    host = host_of(url)
    return bool(host) and any(host == s or host.endswith("." + s) for s in HOSTED_SUFFIXES)


def refusal(url: Optional[str]) -> Optional[str]:
    """호스티드 URL 이면 로컬 인덱스를 거절하는 사유, 아니면 None(= 기존 동작 그대로)."""
    return REFUSAL if is_hosted(url) else None


def connect_args(url: str) -> dict[str, Any]:
    """호스티드 연결의 psycopg 인자. 로컬 URL 이면 빈 dict — 기존 연결 설정은 바뀌지 않는다.

    - `sslmode=require`: Supabase 는 TLS 없는 연결을 받지 않는다(URL 이 이미 정했으면 그것을 따른다).
    - 트랜잭션 풀러(`*.pooler.supabase.com:6543`)는 서버 쪽 prepared statement 를 못 쓴다 — psycopg 의 자동 prepare 를 끈다.
    """
    if not is_hosted(url):
        return {}
    u = make_url(url)
    args: dict[str, Any] = {}
    if "sslmode" not in u.query:
        args["sslmode"] = "require"
    host = host_of(url) or ""
    if (host == "pooler.supabase.com" or host.endswith(".pooler.supabase.com")) and u.port == TRANSACTION_POOLER_PORT:
        args["prepare_threshold"] = None
    return args


# ── RLS 사용자 문맥 ──────────────────────────────────────────────────
# `set_config(name, value, true)` 의 true 는 "이 트랜잭션만" 이다(`SET LOCAL` 과 같다) — 트랜잭션이 끝나면 사라진다. 트랜잭션 풀러가
# 연결을 다른 클라이언트에게 돌려줘도 문맥이 새지 않는 이유이고, 세션 단위 SET 을 쓰면 안 되는 이유다.
_CONTEXT_SQL = sa.text(
    "select set_config('request.jwt.claims', :claims, true), "
    "set_config('request.jwt.claim.sub', :sub, true), "
    "set_config('request.jwt.claim.role', 'authenticated', true)")


def user_claims(user_id: Any) -> tuple[str, str]:
    """(claims JSON, sub). `user_id` 는 uuid 여야 한다 — 아니면 ValueError(문자열을 그대로 SQL·JSON 에 싣지 않는다)."""
    sub = str(uuid.UUID(str(user_id)))
    return json.dumps({"sub": sub, "role": "authenticated"}, separators=(",", ":")), sub


def apply_user_context(conn: Connection, user_id: Any) -> None:
    """이 트랜잭션이 `user_id` 를 대표하게 한다 — 트랜잭션 **안에서** 첫 문장으로 부른다. `private.current_owner()` 가 읽는 값이다."""
    claims, sub = user_claims(user_id)
    conn.execute(_CONTEXT_SQL, {"claims": claims, "sub": sub})


@contextlib.contextmanager
def user_scope(engine: Engine, user_id: Any) -> Iterator[Connection]:
    """트랜잭션 하나 + 그 트랜잭션만의 사용자 문맥. 호스티드 표를 건드리는 쓰기·읽기는 전부 이 안에서 한다."""
    if engine.dialect.name != "postgresql":
        raise RuntimeError("user_scope needs a PostgreSQL engine")
    with engine.begin() as conn:
        apply_user_context(conn, user_id)
        yield conn
