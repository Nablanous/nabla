"""D114 — DB 인덱스 모드는 파일 모드와 **같은 답**을 낸다. 파일이 정본, 표는 파생층.

SQLite(tmp 파일)로 돈다 — 네트워크 0. `NABLA_TEST_DATABASE_URL` 이 있으면 같은 검사를 실 Postgres 로도
돌린다(CI 의 ubuntu 잡이 service 컨테이너로 준다). Postgres 에서는 스키마를 Alembic 으로 만들어
마이그레이션이 실제 방언에서 도는지도 같이 본다. 두 방언의 결과가 파일 모드와 글자까지 같아야
"DB 를 붙여도 화면이 안 바뀐다" 가 성립한다.
"""
from __future__ import annotations

import json
import os
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from backend import db, sessions, storage, usage_ledger

from _db_index import clear_postgres_index
from _optional import needs_index_workspace

# 기준일은 **테스트마다** 정한다(`_dates`) — 모듈 임포트 시점에 잡으면 자정을 넘기는 스위트에서 코퍼스의 "오늘" 과
# 집계 코드가 읽는 `date.today()` 가 갈라진다(감사 T-14). 테스트 한 건 안에서 자정을 넘길 가능성만 남는다.
TODAY = YESTERDAY = OLD = ""


@pytest.fixture(autouse=True)
def _dates(monkeypatch):
    today = date.today()
    monkeypatch.setitem(globals(), "TODAY", today.isoformat())
    monkeypatch.setitem(globals(), "YESTERDAY", (today - timedelta(days=1)).isoformat())
    monkeypatch.setitem(globals(), "OLD", (today - timedelta(days=20)).isoformat())

AGENTS = [{"id": "claude", "engine": {"model_id": "claude-code"}},
          {"id": "codexer", "engine": {"model_id": "codex"}}]


def _write_run(runs_dir: Path, run_id: str, ts: str, *, sid="s1", name="Team S1", status="completed",
               rating=None, calls=None, nodes=None, totals=None, extra=None, raw=None) -> Path:
    d = runs_dir / ts[:10] / f"run_{run_id}"
    d.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        (d / "run.json").write_text(raw, encoding="utf-8")
        return d / "run.json"
    doc = {"run_id": run_id, "timestamp": ts, "mode": "team", "query": f"question for {run_id}",
           "structure": {"meta": {"id": sid, "name": name}} if sid else {},
           "status": status, "rating": rating, "rating_comment": None,
           "totals": totals if totals is not None else {"calls": 2, "seconds": 3.5, "tokens": {"total": 300}, "cost_usd": 0.5},
           "schema": 2}
    if calls is not None:
        doc["call_executions"] = calls
    if nodes is not None:
        doc["node_executions"] = nodes
    doc.update(extra or {})
    (d / "run.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return d / "run.json"


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    """파일 모드 코퍼스 — 시대별 키 분포를 흉내 낸다(새 call_executions · 옛 node_executions · mock · 손상)."""
    runs = tmp_path / "runs"
    monkeypatch.setattr(storage, "runs_dir", lambda: runs)
    storage._runs_cache.clear(), storage._stats_cache.clear()
    storage._run_path_cache.clear()
    usage_ledger._cache.clear()
    # 요약의 추가 필드(V2-F-2) — r1 미해결 1(게이트)·토큰 미상 1, r4 빈 목록(0)·미상 0, r5 미해결 2, r3 이상한 값(None),
    # r2 는 옛 run(키 없음 → None). DB 는 이 조각을 `doc` 의 JSON 경로로 고른다.
    _write_run(runs, "r1", f"{TODAY}T10:00:00", rating=4, totals={
        "calls": 2, "seconds": 3.5, "tokens": {"total": 300}, "cost_usd": 0.5,
        "tokens_unknown_calls": 1, "tokens_complete": False,
    }, extra={"outcome": {"unresolved": [{"kind": "gate", "checker": "a", "target": "b", "gap": "g" * 60}]}}, calls=[
        {"node": "a", "iteration": 1, "agent_id": "claude", "model": "claude-code", "status": "ok",
         "tokens": {"input": 100, "output": 50, "total": 150, "cached": 20, "requests": 1},
         "cost_usd": 0.3, "seconds": 1.25},
        {"node": "b", "iteration": 1, "agent_id": "claude", "model": "claude-code", "status": "ok",
         "tokens": {"input": 80, "output": 70, "total": 150}, "cost_usd": 0.2, "seconds": 2.25},
    ])
    _write_run(runs, "r2", f"{YESTERDAY}T09:00:00", nodes=[  # 옛 run — node_executions 만, 토큰은 total 만
        {"node": "x", "model": "codex", "tokens": {"total": 400}, "cost_usd": None, "seconds": 4.0},
    ], totals={"calls": 1, "seconds": 4.0, "tokens": {"total": 400}, "cost_usd": 0.0})
    _write_run(runs, "r3", f"{OLD}T08:00:00", sid="s2", name="Team S2", rating=2, extra={
        "mock_run": True, "outcome": {"unresolved": "not a list"},
        # 기동 복구가 닫은 run(V2-S-3) — 목록 요약의 `recovered` 가 파일·DB 에서 같아야 한다
        "recovered": {"at": f"{OLD}T09:00:00", "reason": "owner_process_gone", "owner": {"pid": 1}}}, totals={
        "calls": 2, "seconds": 3.5, "tokens": {"total": 300}, "cost_usd": 0.5, "tokens_unknown_calls": -1}, calls=[
        {"node": "m", "agent_id": "codexer", "model": "codex", "status": "ok",
         "tokens": {"input": 10, "output": 10}, "tokens_estimated": True, "cost_usd": 0.01, "seconds": 0.5},
    ])
    _write_run(runs, "r4", f"{TODAY}T11:00:00", sid=None, status="failed", extra={"outcome": {"unresolved": []}},
               totals={"calls": 0, "seconds": 0.2, "tokens": {"total": 0}, "cost_usd": 0.0,
                       "tokens_unknown_calls": 0, "tokens_complete": True}, calls=[])
    _write_run(runs, "r5", f"{TODAY}T12:00:00", sid="s2", name="Team S2", rating=5, extra={
        "query": "[이전 대화 …]\n[현재 질문]\nlatest question only", "platform_agent": "nabla",
        "outcome": {"unresolved": [{"edge": "p->q", "iterations": 3}, {"kind": "branch", "checker": "q"}]}}, calls=[
        {"node": "h", "model": "human", "tokens": {}, "seconds": 0.0},
        {"node": "p", "model": "claude-code", "status": "ok", "tokens": {},   # 토큰 없음 → 표시 텍스트 추정
         "prompt_composed": "p" * 40, "output_raw": "o" * 80, "cost_usd": None, "seconds": 3.0},
        {"node": "q", "model": "codex", "status": "ok", "tokens": {}, "seconds": 1.0},   # 미상
    ])
    _write_run(runs, "r6", f"{YESTERDAY}T07:00:00", raw="{not json")   # 손상 — 양쪽 다 건너뛴다
    return runs


def _file_mode_snapshot():
    """파일 모드 결과 — DB 봉인 상태(autouse) 에서 잰다."""
    assert not db.configured()
    return {
        "list": storage.list_runs(),
        "page": storage.list_runs_page(2, 1),
        "page_s2": storage.list_runs_page(10, 0, "s2"),
        "summary": storage.runs_summary(),
        "stats": storage._aggregate_stats_by_structure(),
        "ledger": usage_ledger.aggregate(AGENTS),
        "r1": storage.get_run("r1"),
        "r5_dir": storage.run_dir("r5"),
    }


def _enable_db(dialect: str, tmp_path, monkeypatch) -> str:
    """인덱스 DB 를 켠다 — SQLite 는 항상, Postgres 는 NABLA_TEST_DATABASE_URL 이 있을 때만(없으면 skip).

    ⚠️ Postgres 는 표를 **비운다** — 실 `nabla` DB 를 가리키지 마라(`nabla_test` 가 그 용도다, AGENTS.md).
    """
    if dialect == "sqlite":
        url = f"sqlite:///{(tmp_path / 'index.db').as_posix()}"
    else:
        url = os.environ.get("NABLA_TEST_DATABASE_URL")
        if not url:
            pytest.skip("NABLA_TEST_DATABASE_URL not set")
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    if dialect == "sqlite":
        db.create_all()
    else:
        clear_postgres_index()
        db.upgrade()   # 실 방언에서 마이그레이션이 도는지도 본다
    return url


@pytest.fixture(params=["sqlite", "postgres"])
def db_url(request, tmp_path, monkeypatch):
    yield _enable_db(request.param, tmp_path, monkeypatch)
    db.reset()


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://nabla@localhost/nabla",
    "postgresql+psycopg://nabla@localhost/nabla?application_name=nabla_test",
    "sqlite:///nabla_test",
    "",
])
def test_postgres_cleanup_refuses_non_test_databases_before_connecting(monkeypatch, url):
    monkeypatch.setenv(db.ENV_URL, url)

    def must_not_connect():
        raise AssertionError("Unsafe test database URL reached the engine")

    monkeypatch.setattr(db, "engine", must_not_connect)
    with pytest.raises(pytest.skip.Exception, match="PostgreSQL.*\\*_test database"):
        clear_postgres_index()


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
@needs_index_workspace
def test_db_mode_matches_file_mode(corpus, monkeypatch, tmp_path, dialect):
    snap = _file_mode_snapshot()     # DB 를 켜기 **전에** 파일 모드의 답을 잰다
    assert [r["run_id"] for r in snap["list"]] == ["r5", "r4", "r1", "r2", "r3"]   # r6 손상은 없다
    assert snap["list"][0]["query"] == "latest question only"                        # 스니펫 규칙
    # 요약의 추가 필드(V2-F-2) — 옛 run·이상한 값은 None 이고 빈 목록은 0 이다. 아래 DB 비교가 같은 값을 요구한다.
    assert [(r["unresolved"], r["tokens_unknown_calls"]) for r in snap["list"]] == [
        (2, None), (0, 0), (1, 1), (None, None), (None, None)]
    assert [r["recovered"] for r in snap["list"]] == [False, False, False, False, True]   # r3 만 복구 기록
    # 모형으로 돈 r3(별점 2)은 팀의 전적에 들지 않는다 - 아래 DB 비교가 같은 값을 요구한다
    assert (snap["stats"]["s2"]["runs"], snap["stats"]["s2"]["avg_rating"]) == (1, 5.0)

    _enable_db(dialect, tmp_path, monkeypatch)
    counts = db.sync_runs()
    assert counts["indexed"] == 5 and counts["errors"] == 1 and counts["deleted"] == 0
    assert db.available()

    assert storage.list_runs() == snap["list"]
    assert storage.list_runs_page(2, 1) == snap["page"]
    assert storage.list_runs_page(10, 0, "s2") == snap["page_s2"]
    assert storage.runs_summary() == snap["summary"]
    assert storage._aggregate_stats_by_structure() == snap["stats"]
    assert usage_ledger.aggregate(AGENTS) == snap["ledger"]
    assert storage.get_run("r1") == snap["r1"]
    assert storage.run_dir("r5") == snap["r5_dir"]
    # 표는 사영이다 — doc 전문이 있고, 원장 행 수가 usage_records 의 합과 같다
    assert db.run_doc("r5")["platform_agent"] == "nabla"
    with db.engine().connect() as c:
        n = c.execute(sa.select(sa.func.count()).select_from(db.run_calls)).scalar()
        rc = db.run_calls.c
        plain = c.execute(sa.select(rc.run_id, *(sa.func.sum(col) for col in (rc.tokens_in, rc.tokens_out, rc.tokens_total, rc.tokens_cached, rc.requests)))
                          .group_by(rc.run_id)).all()
    assert n == 2 + 1 + 1 + 0 + 3
    # `tokens_*` 는 보고된 그대로다 - 총량만 받은 옛 run(r2)도 총량이 남고, 토큰이 없는 호출(r5)은 0 이다
    assert {row[0]: tuple(int(v) for v in row[1:]) for row in plain} == {
        "r1": (180, 120, 300, 20, 1), "r2": (0, 0, 400, 0, 0), "r3": (10, 10, 20, 0, 0), "r5": (0, 0, 0, 0, 0)}
    # 다시 돌리면 아무것도 다시 적지 않는다(mtime·size)
    again = db.sync_runs()
    assert again["indexed"] == 0 and again["skipped"] == 5
    db.reset()


@needs_index_workspace
def test_run_lists_project_only_the_snippet_and_count_before_fetching(corpus, db_url, monkeypatch):
    samples = [
        ("이전" * 5000 + "[현재 질문]\n\n" + "🪐한글" * 40, [{"gap": "x" * 1000}] * 100),
        ("\nno marker" + "🪐" * 90, []),
        ("[현재 질문]\n  keep[현재 질문]\nagain", "[]"),
        ("[현재 질문]\r\nkeep", {"item": 1}),
        ("prefix[현재 질문]\n\n", None),
        (None, False),
    ]
    for n, (query, unresolved) in enumerate(samples):
        _write_run(corpus, f"sample{n}", f"{TODAY}T13:00:0{n}", sid="samples",
                   extra={"query": query, "outcome": {"unresolved": unresolved}})
    db.sync_runs()
    expected = db.list_run_summaries()
    page = db.run_page(3, 1, "samples")
    with db.begin() as conn:
        query = storage._run_summary_query(conn.dialect.name)
        projected = conn.execute(query.where(db.runs.c.structure_id == "samples").order_by(None).order_by(db.runs.c.run_id))
        assert [(r.query, r.unresolved) for r in projected] == [
            (storage.query_snippet(q or ""), storage.unresolved_count(v)) for q, v in samples
        ]

    # 경로가 실패해 파일 모드로 돌아가거나 원래의 무거운 쿼리를 불러도 시험이 통과하지 않게 한다.
    def unexpected(*args, **kwargs):
        pytest.fail("Expected indexed summary projections")

    monkeypatch.setattr(storage, "_iter_run_files", unexpected)
    monkeypatch.setattr(db, "list_run_summaries", unexpected)
    monkeypatch.setattr(db, "run_page", unexpected)
    assert json.dumps(storage.list_runs(), ensure_ascii=False) == json.dumps(expected, ensure_ascii=False)
    assert json.dumps(storage.list_runs_page(3, 1, "samples")) == json.dumps(page)
    assert storage.list_runs_page(5, 100, "samples") == (len(samples), [])


@needs_index_workspace
def test_write_through_and_prune(corpus, db_url):
    db.sync_runs()
    # rating 갱신 → 파일에 쓰고 표에도 강제 재색인
    storage.set_rating("r2", 5, "good")
    assert db.run_doc("r2")["rating"] == 5
    assert next(r for r in storage.list_runs() if r["run_id"] == "r2")["rating"] == 5
    assert storage._aggregate_stats_by_structure()["s1"]["avg_rating"] == 4.5
    # 삭제 → 행도 사라진다(원장 포함)
    storage.delete_run("r3")
    assert db.run_location("r3") is None
    with db.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.run_calls)
                         .where(db.run_calls.c.run_id == "r3")).scalar() == 0
    # 밖에서 생긴 새 run(CLI 가 서버 없이 남긴 것) — index_run 이나 recent sync 가 집는다
    _write_run(corpus, "r7", f"{TODAY}T13:00:00")
    assert "r7" not in {r["run_id"] for r in storage.list_runs()}
    assert db.index_run("r7") is True
    assert storage.list_runs()[0]["run_id"] == "r7"
    _write_run(corpus, "r8", f"{TODAY}T14:00:00")
    assert db.sync_runs(recent_only=True)["indexed"] == 1
    assert storage.list_runs()[0]["run_id"] == "r8"
    # 밖에서 지워진 run — 전량 sync 가 행을 걷는다
    shutil.rmtree(corpus / TODAY / "run_r1")
    assert db.sync_runs()["deleted"] == 1
    assert storage.get_run("r1") is None


@needs_index_workspace
def test_db_down_falls_back_to_files(corpus, db_url, monkeypatch):
    db.sync_runs()
    snap_db = storage.list_runs()
    # 엔진이 죽었다 — 어떤 예외든 파일 모드로 내려가고, 실패는 DOWN_TTL 동안 기억된다
    def _boom():
        raise RuntimeError("connection refused")
    outage = pytest.MonkeyPatch()                  # 따로 잡는다 — 픽스처의 패치(runs_dir·URL)는 살려 둔다
    outage.setattr(db, "engine", _boom)
    db._up_until = 0.0
    assert db.available() is False
    h = db.health()
    assert h["configured"] is True and h["ok"] is False and "connection refused" in h["error"]
    assert storage.list_runs() == snap_db          # 파일 모드가 같은 답을 낸다
    assert db.index_run("r1") is False             # 인덱스 실패는 False 일 뿐 예외가 아니다
    assert storage.set_rating("r1", 3, None)["rating"] == 3   # 파일 쓰기는 그대로 된다
    outage.undo()
    db.reset()
    assert db.available() is True
    # 실패 사이에 파일이 바뀌었다 — sync 가 mtime 으로 잡아 표를 맞춘다
    assert db.run_doc("r1")["rating"] == 4
    db.sync_runs()
    assert db.run_doc("r1")["rating"] == 3


def test_masked_url_hides_password():
    assert db.masked_url("postgresql+psycopg://nabla:s3cret@127.0.0.1:5432/nabla") == \
        "postgresql+psycopg://nabla:***@127.0.0.1:5432/nabla"
    assert db.masked_url("sqlite:///x.db") == "sqlite:///x.db"
