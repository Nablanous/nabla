"""에이전트별 API 비용 - 인덱스 DB 모드가 파일 모드와 같은 답을 낸다 (`backend/usage_api_cost.py` · `db.ledger_calls`).

SQLite(tmp 파일)는 항상 돌고, `NABLA_TEST_DATABASE_URL`(`*_test` DB)이 있으면 같은 검사를 실 Postgres 로도 돌린다. 이 파일은 이름이 `test_db_` 로 시작해서 `db` 마커가
자동으로 붙고 CI 의 Postgres 잡(`-m db`)이 모은다. 재료는 `tests/_usage_api_cost.py` 에 있다.
"""
from __future__ import annotations

import json
import os

import pytest
import sqlalchemy as sa

from backend import db, usage_api_cost, usage_ledger

from _db_index import clear_postgres_index
from _usage_api_cost import KST, MODELS, TODAY, call, corpus, make_world, write_run
from _optional import needs_index_workspace


@pytest.fixture(autouse=True)
def _reset_db():
    """DB 모드 시험이 중간에 실패해도 엔진 · 실패 기억이 다음 시험에 남지 않게 한다."""
    yield
    db.reset()


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


def _enable_db(dialect: str, tmp_path, monkeypatch) -> None:
    """인덱스 DB 를 켠다 - SQLite 는 항상, Postgres 는 `NABLA_TEST_DATABASE_URL` 이 있을 때만(없으면 skip).

    ⚠️ Postgres 는 표를 **비운다** - 실 `nabla` DB 를 가리키지 마라(`*_test` 로 끝나는 DB 만 받는다, `clear_postgres_index`)."""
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
        db.upgrade()                    # 실 방언에서 마이그레이션이 도는지도 같이 본다


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
@needs_index_workspace
def test_db_mode_matches_file_mode_for_every_period(world, tmp_path, monkeypatch, dialect):
    corpus(world)
    periods = [("today", None, None), ("7d", None, None), ("30d", None, None), ("all", None, None),
               ("7d", "2026-10-11", "2026-10-21")]
    files = {p: usage_api_cost.snapshot(p[0], p[1], p[2], today=TODAY, local_tz=KST) for p in periods}
    assert {v["source"] for v in files.values()} == {"files"}
    assert files[("all", None, None)]["totals"]["metered"]["calls"] > 5

    _enable_db(dialect, tmp_path, monkeypatch)
    counts = db.sync_runs()
    assert counts["indexed"] == 4 and db.available()
    monkeypatch.setattr(usage_api_cost, "_file_calls", lambda *a: pytest.fail("DB mode must not read the run files"))
    for p, expected in files.items():
        got = usage_api_cost.snapshot(p[0], p[1], p[2], today=TODAY, local_tz=KST)
        assert got.pop("source") == "db"
        assert {k: v for k, v in expected.items() if k != "source"} | {"as_of": got["as_of"]} == got, p


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
@needs_index_workspace
def test_db_rows_carry_no_stored_cost_and_exclude_mock_and_human(world, tmp_path, monkeypatch, dialect):
    corpus(world)
    _enable_db(dialect, tmp_path, monkeypatch)
    db.sync_runs()
    rows = db.ledger_calls()
    assert rows and all(set(r) == {"run_id", "seq", "ts", "date", "agent_id", "model", "submodel", "platform_agent", "input", "output",
                                   "total", "cached", "requests", "per_request", "estimated", "source"} for r in rows)
    assert not any("cost" in key for r in rows for key in r)
    assert all(r["model"] != "human" for r in rows)
    assert sum(r["input"] == 9_000_000 for r in rows) == 0                                 # mock run
    assert {r["date"] for r in db.ledger_calls("2026-10-21", "2026-10-21")} == {"2026-10-21"}
    assert db.ledger_calls("2026-10-22") == []
    # 저장된 비용 열이 독으로 차 있어도 답은 그대로다
    with db.begin() as conn:
        conn.execute(sa.update(db.run_calls).values(cost_usd=777.0, ledger_cost_usd=777.0))
    poisoned = usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)
    assert poisoned["source"] == "db" and "777" not in json.dumps({k: v for k, v in poisoned.items() if k != "as_of"})


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
@needs_index_workspace
def test_db_mode_prices_a_multi_request_call_per_request_like_the_runner_and_the_file_mode(world, tmp_path, monkeypatch, dialect):
    """긴 프롬프트 구간이 있는 모델의 도구 라운드 호출 - DB 모드는 행의 요청 수와 run 원문의 요청별 내역(`db.call_breakdowns`)으로 센다. 값은 파일 모드와 같고
    러너가 그 호출에 매긴 비용(`TeamRunner._call_cost`)과도 같다. 내역이 없는 옛 기록은 두 모드 모두 모른다, 문턱 아래의 합계는 두 모드 모두 정확하다."""
    from backend.executor.team_runner import TeamRunner

    split = {"input": 350_000, "output": 2_000, "total": 352_000, "cached": 0, "requests": 2,
             "per_request": [{"input": 100_000, "output": 1_000}, {"input": 250_000, "output": 1_000}]}
    unsplit = {k: v for k, v in split.items() if k != "per_request"}
    short = {"input": 120_000, "output": 2_000, "total": 122_000, "cached": 0, "requests": 2}
    write_run(world, "t", f"{TODAY}T12:00:00", [call("tier-api", "alpha", split), call("tier-api", "alpha", unsplit),
                                                 call("tier-api", "alpha", short)])
    files = usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)
    _enable_db(dialect, tmp_path, monkeypatch)
    db.sync_runs()
    monkeypatch.setattr(usage_api_cost, "_file_calls", lambda *a: pytest.fail("DB mode must not read the run files"))
    got = usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)
    assert files.pop("source") == "files" and got.pop("source") == "db"
    assert {k: v for k, v in files.items() if k != "as_of"} == {k: v for k, v in got.items() if k != "as_of"}
    entry = next(r for r in MODELS if r["id"] == "tier-api")
    runner = [TeamRunner._call_cost(entry, t, None) for t in (split, unsplit, short)]             # 시각이 상관없는 모델(피크 · 단계 없음)
    assert runner[1] is None and runner[0] and runner[2]
    m = next(x for x in next(a for a in got["agents"] if a["id"] == "alpha")["models"] if x["model"] == "tier-api")
    assert m["cost_usd"] == round(runner[0] + runner[2], 6) and m["unknown_reasons"] == {"no_price": 1}
    assert db.call_breakdowns([("t", 0), ("t", 1), ("missing", 0)]) == {("t", 0): split["per_request"]}


@needs_index_workspace
def test_a_dead_database_falls_back_to_the_run_files(world, tmp_path, monkeypatch):
    corpus(world)
    _enable_db("sqlite", tmp_path, monkeypatch)
    db.sync_runs()
    monkeypatch.setattr(db, "ledger_calls", lambda *a: (_ for _ in ()).throw(RuntimeError("database is down")))
    out = usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)
    assert out["source"] == "files" and out["totals"]["metered"]["calls"] > 5


@needs_index_workspace
def test_a_preview_reading_another_checkouts_history_stays_in_file_mode(world, tmp_path, monkeypatch):
    corpus(world)
    _enable_db("sqlite", tmp_path, monkeypatch)
    db.sync_runs()
    monkeypatch.setenv("NABLA_USAGE_HISTORY_ROOT", str(tmp_path))
    assert usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)["source"] == "files"



def test_file_scans_over_512_runs_reuse_the_usage_cache(world, monkeypatch):
    count = 600
    for i in range(count):
        write_run(world, f"cache{i:04d}", f"{TODAY}T12:00:00", [call("acme-api", "alpha", {"input": 2, "output": 3})])
    usage_ledger.aggregate([])
    assert len(usage_ledger._cache) == count
    monkeypatch.setattr(usage_ledger, "_compress", lambda _: pytest.fail("second scan re-parsed a run file"))

    out = usage_api_cost.snapshot("all", today=TODAY, local_tz=KST)
    assert out["source"] == "files"
    assert out["totals"]["metered"]["calls"] == count
