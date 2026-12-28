"""D155 — 로컬 인덱스는 호스티드(Supabase) 데이터베이스에 쓰이지 않는다.

로컬 인덱스(`backend/db.py`)는 run.json 전문·프롬프트·채팅 전문을 표에 옮겨 적는다. `NABLA_DATABASE_URL` 을 Supabase 로 돌리면 기동 때
alembic 이 그 표들을 `public` 에 RLS 없이 만든다 — 이 파일은 그 설정 하나가 **연결도, 마이그레이션도, sync 도** 열지 못한다는 것과,
로컬 URL 의 동작은 그대로라는 것을 잠근다. DB 없이 돈다(순수 함수 + SQLite).
"""
from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy as sa

from backend import db, hosted_db

HOSTED = [
    "postgresql+psycopg://postgres:pw@db.abcdefghij.supabase.co:5432/postgres",
    "postgresql+psycopg://postgres.abcdefghij:pw@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres",
    "postgresql://u:p@AWS-1-US-EAST-1.POOLER.SUPABASE.COM:5432/postgres?sslmode=require",
    "postgresql+psycopg://u:p@db.x.supabase.co./postgres",            # 끝 점이 붙은 FQDN
]
LOCAL = [
    "postgresql+psycopg://nabla:pw@127.0.0.1:5432/nabla",
    "postgresql+psycopg://nabla@localhost/nabla",
    "postgresql+psycopg://u:p@100.64.0.9:5432/nabla",                  # tailnet 의 다른 기계 — 막지 않는다(기존 동작)
    "sqlite:///x.db", "sqlite://",
    "postgresql+psycopg://u:p@notsupabase.co/db",                      # 꼬리 한 글자가 아니라 라벨 경계로 잰다
    "postgresql+psycopg://u:p@supabase.co.evil.example/db",
    "postgresql+psycopg://u:p@supabase.example.com/db",
    "", None, "not a url",
]


@pytest.mark.parametrize("url", HOSTED)
def test_supabase_hosts_are_recognised(url):
    assert hosted_db.is_hosted(url)
    assert hosted_db.refusal(url) == hosted_db.REFUSAL


@pytest.mark.parametrize("url", LOCAL)
def test_everything_else_is_left_alone(url):
    assert not hosted_db.is_hosted(url)
    assert hosted_db.refusal(url) is None
    assert hosted_db.connect_args(url or "") == {}


def test_the_refusal_names_the_reason_and_the_way_forward():
    assert "hosted Supabase" in hosted_db.REFUSAL and "metadata only" in hosted_db.REFUSAL
    assert "supabase/README.md" in hosted_db.REFUSAL
    assert chr(0x2013) not in hosted_db.REFUSAL              # en-dash 금지(AGENTS.md)


@pytest.fixture
def hosted_env(monkeypatch):
    monkeypatch.setenv(db.ENV_URL, HOSTED[1])
    db.reset()

    def boom(*_a, **_k):
        raise AssertionError("an engine must never be built for a hosted URL")

    monkeypatch.setattr(db, "_make_engine", boom)
    yield HOSTED[1]
    db.reset()


def test_no_connection_is_ever_opened(hosted_env):
    assert db.configured() and db.refusal() == hosted_db.REFUSAL
    assert db.available() is False
    with pytest.raises(RuntimeError, match="hosted Supabase"):
        db.engine()


def test_health_and_startup_say_why_instead_of_failing_silently(hosted_env):
    h = db.health()
    assert h["configured"] is True and h["ok"] is False and "hosted Supabase" in h["error"]
    assert ":***@" in h["url"] and "pw" not in h["url"]                  # 비밀번호는 가린다
    s = db.startup()
    assert s["configured"] is True and s["ok"] is False and "hosted Supabase" in s["error"]
    assert "revision" not in s and "runs" not in s                       # 마이그레이션도 sync 도 돌지 않았다


def test_upgrade_and_the_cli_refuse(hosted_env, capsys):
    with pytest.raises(RuntimeError, match="hosted Supabase"):
        db.upgrade()
    assert db.main(["upgrade"]) == 2
    assert db.main(["sync"]) == 2
    out = capsys.readouterr().out
    assert out.count("hosted Supabase") == 2
    assert db.main(["status"]) == 0                                      # 상태는 이유와 함께 읽을 수 있다
    status = json.loads(capsys.readouterr().out)
    assert status["ok"] is False and "hosted Supabase" in status["error"]


def test_alembic_run_directly_refuses_too(hosted_env):
    from alembic import command

    with pytest.raises(RuntimeError, match="hosted Supabase"):
        command.upgrade(db._alembic_config(), "head")


def test_a_local_url_is_neither_refused_nor_kept_from_migrating(tmp_path, monkeypatch):
    # 거절 안전벨트의 몫 - 테넌시가 없는 공개판에서도 선다(D663 결정 1).
    monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'ok.db').as_posix()}")
    db.reset()
    try:
        assert db.refusal() is None
        assert db.upgrade() == db.head_revision()
    finally:
        db.reset()


@pytest.mark.skipif(db.tenancy is None, reason="backend.tenancy is absent (open build): the local index has no workspace to bind to yet (D663)")
def test_a_local_url_behaves_exactly_as_before(tmp_path, monkeypatch):
    # 인덱스가 서는 것은 워크스페이스 묶음(테넌시)의 몫이다 - 공개판은 아직 묶을 워크스페이스가 없어 닫힌다(D663 남은 것, OSS-B).
    monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'ok.db').as_posix()}")
    db.reset()
    try:
        assert db.refusal() is None
        assert db.available() is True
        assert db.upgrade() == db.head_revision()
        assert db.startup()["ok"] is True
    finally:
        db.reset()


# ── 후일 쓰기 경로가 쓸 연결 인자 ────────────────────────────────────
def test_connect_args_for_the_transaction_pooler_turn_prepared_statements_off():
    args = hosted_db.connect_args(HOSTED[1])
    assert args == {"sslmode": "require", "prepare_threshold": None}


def test_connect_args_for_session_and_direct_connections_keep_prepared_statements():
    assert hosted_db.connect_args("postgresql+psycopg://u:p@aws-0-x.pooler.supabase.com:5432/postgres") == {"sslmode": "require"}
    assert hosted_db.connect_args(HOSTED[0]) == {"sslmode": "require"}


def test_an_explicit_sslmode_in_the_url_wins():
    url = "postgresql+psycopg://u:p@db.x.supabase.co:5432/postgres?sslmode=verify-full"
    assert hosted_db.connect_args(url) == {}


# ── RLS 사용자 문맥 ──────────────────────────────────────────────────
def test_user_claims_are_built_from_a_validated_uuid_only():
    uid = uuid.uuid4()
    claims, sub = hosted_db.user_claims(str(uid).upper())
    assert sub == str(uid)
    assert json.loads(claims) == {"sub": str(uid), "role": "authenticated"}
    assert hosted_db.user_claims(uid)[1] == str(uid)


@pytest.mark.parametrize("bad", ["", "not-a-uuid", "'; select 1; --", '{"sub":"x"}', "1234", None, 42])
def test_a_non_uuid_never_reaches_sql_or_json(bad):
    with pytest.raises(ValueError):
        hosted_db.user_claims(bad)


def test_user_scope_needs_postgresql():
    eng = sa.create_engine("sqlite://")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        with hosted_db.user_scope(eng, uuid.uuid4()):
            pass


def test_the_context_is_transaction_local():
    """`set_config(..., true)` — 트랜잭션이 끝나면 사라진다. 세션 단위로 바꾸면 풀러가 연결을 돌려쓸 때 사용자가 샌다."""
    sql = str(hosted_db._CONTEXT_SQL)
    assert sql.count("true)") == 3 and "false" not in sql
    assert "request.jwt.claims" in sql and "request.jwt.claim.sub" in sql


def test_pooler_name_must_begin_at_a_host_label():
    assert hosted_db.connect_args("postgresql://notpooler.supabase.com:6543/postgres") == {"sslmode": "require"}
    assert hosted_db.connect_args("postgresql://pooler.supabase.com:6543/postgres")["prepare_threshold"] is None
