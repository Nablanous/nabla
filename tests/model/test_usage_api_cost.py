"""에이전트별 API 비용 - 호출마다 토큰 × 모델 카탈로그 단가, 저장된 비용은 읽지 않는다 (`backend/usage_api_cost.py`).

모델 이름은 지어낸 것이고(`acme-*`) 재료는 `tests/_usage_api_cost.py` 에 있다. 모든 호출 기록에 일부러 큰 저장 비용(`cost_usd: 999`)과 하네스 보고값
(`reported_cost_usd: 888`)을 심어 둔다 - 어느 경로로든 합계에 새면 숫자가 한눈에 틀어진다. 인덱스 DB(SQLite · Postgres)와 파일 모드가 같은 답을 내는지는
`test_db_usage_api_cost.py` 가 잰다(`NABLA_TEST_DATABASE_URL` 을 읽는 파일은 이름이 `test_db_` 로 시작해야 CI 의 DB 잡이 모은다).
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from backend import pricing, roster, usage_api_cost, usage_ledger
from backend.executor.team_runner import TeamRunner

from _usage_api_cost import AGENTS, BIG, KST, MODELS, RATES, TIER, TODAY, agent_of, call, make_world, model_of, snap, tk, usd, write_run


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


# ── 비용 = 호출마다 토큰 × 카탈로그 단가 ─────────────────────────────────────
def test_cost_is_tokens_times_catalog_price_per_call_and_equals_pricing_cost_usd(world):
    calls = [call("acme-api", "alpha", tk(1_000_000, 100_000)), call("acme-api", "alpha", tk(250_000, 40_000)),
             call("acme-api", "alpha", tk(10, 3))]
    write_run(world, "r1", f"{TODAY}T12:00:00", calls)
    out = snap()
    a = agent_of(out, "alpha")["metered"]
    entry = MODELS[0]
    expected = round(math.fsum(pricing.cost_usd(entry, {"input": c["tokens"]["input"], "output": c["tokens"]["output"], "cached": 0})
                               for c in calls), 6)
    assert a["cost_usd"] == expected                      # pricing.cost_usd 의 호출별 값을 더한 것과 정확히 같다
    assert a["cost_usd"] == pytest.approx(usd(1_000_000, 100_000) + usd(250_000, 40_000) + usd(10, 3), abs=1e-9)
    assert (a["calls"], a["priced_calls"], a["unknown_calls"]) == (3, 3, 0)
    assert a["tokens"] == {"input": 1_250_010, "cached_input": 0, "output": 140_003, "calls": 3}
    assert out["totals"]["metered"]["cost_usd"] == a["cost_usd"]


def test_cached_input_is_priced_at_the_cached_rate_and_split_from_plain_input(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000_000, 100_000, cached=400_000))])
    m = model_of(agent_of(snap(), "alpha"), "acme-api")
    assert m["cost_usd"] == pytest.approx(usd(1_000_000, 100_000, cached=400_000), abs=1e-9)
    assert m["cost_usd"] == pytest.approx(2.4, abs=1e-9)            # 600k × $2 + 400k × $0.5 + 100k × $10, per 1M
    assert m["tokens"] == {"input": 600_000, "cached_input": 400_000, "output": 100_000, "calls": 1}
    assert m["rates"] == {**RATES, "peak_multiplier": None}


def test_cached_tokens_above_the_input_are_capped_like_pricing_does(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", {"input": 100, "output": 10, "total": 110, "cached": 500})])
    m = model_of(agent_of(snap(), "alpha"), "acme-api")
    assert m["tokens"]["input"] == 0 and m["tokens"]["cached_input"] == 100          # 입력을 넘는 캐시분은 입력으로 자른다
    assert m["cost_usd"] == pricing.cost_usd(MODELS[0], {"input": 100, "output": 10, "cached": 500})


def test_submodel_row_replaces_the_whole_rate_set(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", tk(1_000_000, 100_000, cached=400_000), sub="big"),
        call("acme-api", "alpha", tk(1_000_000, 100_000, cached=400_000))])
    alpha = agent_of(snap(), "alpha")
    big, base = model_of(alpha, "acme-api", "big"), model_of(alpha, "acme-api")
    assert big["cost_usd"] == pytest.approx(usd(1_000_000, 100_000, cached=400_000, rates=BIG), abs=1e-9)
    assert big["rates"]["output_per_mtok"] == BIG["output_per_mtok"]
    assert base["cost_usd"] == pytest.approx(usd(1_000_000, 100_000, cached=400_000), abs=1e-9)
    assert alpha["metered"]["cost_usd"] == pytest.approx(big["cost_usd"] + base["cost_usd"], abs=1e-9)


def test_a_submodel_the_catalog_has_no_price_for_is_unknown_not_the_default_rate(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000, 1_000), sub="unlisted")])
    m = model_of(agent_of(snap(), "alpha"), "acme-api", "unlisted")
    assert m["cost_usd"] is None and m["unknown_calls"] == 1 and m["unknown_reasons"] == {"no_price": 1}
    assert m["rates"] is None


@pytest.mark.parametrize("local_ts, mult", [
    ("2026-10-21T10:30:00", 2.0),     # 서울 10:30 = UTC 01:30 수요일 - 피크 창 안
    ("2026-10-21T10:00:00", 2.0),     # 서울 10:00 = UTC 01:00 - 창의 시작은 포함
    ("2026-10-21T09:59:59", 1.0),     # UTC 00:59:59
    ("2026-10-21T13:00:00", 1.0),     # UTC 04:00 - 창의 끝은 제외
    ("2026-10-21T14:00:00", 1.0),     # UTC 05:00
    ("2026-10-24T10:30:00", 1.0),     # 토요일은 평일 창이 아니다
    ("2026-10-26T10:30:00", 2.0),     # 월요일 UTC 01:30
])
def test_peak_multiplier_reads_the_local_run_time_as_utc(world, local_ts, mult):
    write_run(world, "r1", local_ts, [call("peak-api", "gamma", tk(1_000_000, 100_000))])
    m = model_of(agent_of(snap(), "gamma"), "peak-api")
    assert m["cost_usd"] == pytest.approx(usd(1_000_000, 100_000, mult=mult), abs=1e-9)
    assert m["rates"]["peak_multiplier"] == 2.0


def test_the_local_time_is_not_misread_as_utc(world):
    """UTC 로 잘못 읽으면 서울 10:30 은 UTC 10:30 이라 창 밖(배수 1)이다 - 변환이 빠지면 이 시험이 빨개진다."""
    write_run(world, "r1", "2026-10-21T10:30:00", [call("peak-api", "gamma", tk(1_000_000, 100_000))])
    wrong = pricing.cost_usd(MODELS[1], {"input": 1_000_000, "output": 100_000}, at=datetime(2026, 10, 21, 10, 30))
    right = model_of(agent_of(snap(), "gamma"), "peak-api")["cost_usd"]
    assert wrong == pytest.approx(usd(1_000_000, 100_000), abs=1e-9)
    assert right == pytest.approx(2 * wrong, abs=1e-9)


def test_a_timestamp_with_an_offset_is_converted_regardless_of_the_local_zone(world):
    write_run(world, "r1", "2026-10-21T01:30:00+00:00", [call("peak-api", "gamma", tk(1_000_000, 100_000))])
    write_run(world, "r2", "2026-10-21T01:30:00-05:00", [call("peak-api", "gamma", tk(1_000_000, 100_000))])   # UTC 06:30 - 창 밖
    m = model_of(agent_of(snap(), "gamma"), "peak-api")
    assert m["cost_usd"] == pytest.approx(usd(1_000_000, 100_000, mult=2.0) + usd(1_000_000, 100_000), abs=1e-9)


def test_a_peak_model_with_no_readable_run_time_is_unknown_but_a_flat_model_is_priced(world):
    path = world / "runs" / "2026-10-21" / "run_dateonly" / "run.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"run_id": "dateonly", "timestamp": "2026-10-21", "call_executions": [
        call("peak-api", "gamma", tk(1_000, 1_000)), call("acme-api", "alpha", tk(1_000, 1_000))]}), encoding="utf-8")
    out = snap()
    assert agent_of(out, "gamma")["metered"]["cost_usd"] is None
    assert agent_of(out, "gamma")["metered"]["unknown_reasons"] == {"no_time": 1}
    assert agent_of(out, "alpha")["metered"]["cost_usd"] == pytest.approx(usd(1_000, 1_000), abs=1e-9)


# ── 모름은 0 이 아니다 ───────────────────────────────────────────────────────
@pytest.mark.parametrize("tokens", [
    {},                                                               # 토큰 칸이 비었다
    {"input": None, "output": None, "cached": 0, "requests": 1},      # usage 없는 응답 - 요청 수는 측정이 아니다
    {"input": 0, "output": 0, "total": 0},                            # 둘 다 0 이면 받은 게 아니다
    {"input": 100, "output": None},                                   # 한쪽만 안다
    {"total": 500},                                                   # 합계만 안다 - 입력 · 출력 갈래가 없다
])
def test_missing_token_counts_make_the_cost_unknown_never_zero(world, tokens):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tokens)])
    a = agent_of(snap(), "alpha")["metered"]
    assert a["cost_usd"] is None
    assert (a["calls"], a["priced_calls"], a["unknown_calls"]) == (1, 0, 1)
    assert a["unknown_reasons"] == {"no_tokens": 1}


def test_a_metered_model_without_a_catalog_price_is_unknown_even_with_tokens(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("noprice-api", "alpha", tk(1_000, 500))])
    m = model_of(agent_of(snap(), "alpha"), "noprice-api")
    assert m["cost_usd"] is None and m["unknown_reasons"] == {"no_price": 1} and m["registered"] is True
    assert m["tokens"] == {"input": 1_000, "cached_input": 0, "output": 500, "calls": 1}      # 받은 토큰은 그대로 보인다


def test_known_and_unknown_calls_keep_both_numbers_in_one_group(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", tk(1_000_000, 100_000)),
        call("acme-api", "alpha", {}),
        call("acme-api", "alpha", {"input": 50, "output": None}),
        call("acme-api", "alpha", tk(200_000, 20_000), sub="unlisted")])
    a = agent_of(snap(), "alpha")["metered"]
    assert a["cost_usd"] == pytest.approx(usd(1_000_000, 100_000), abs=1e-9)         # 아는 것만 더한 하한
    assert (a["calls"], a["priced_calls"], a["unknown_calls"]) == (4, 1, 3)
    assert a["unknown_reasons"] == {"no_price": 1, "no_tokens": 2}
    assert set(a["unknown_reasons"]) <= set(usage_api_cost.REASONS)                   # 화면이 말로 바꾸는 어휘 안이다
    assert a["tokens"]["calls"] == 2                                                  # 입력 · 출력을 받은 호출(단가가 없는 것 포함)


def test_visible_text_estimates_are_flagged_estimated_and_never_priced(world):
    prompt, answer = "p" * 40, "o" * 80
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", {}, prompt_composed=prompt, output_raw=answer),             # 토큰 없음 + 텍스트 → 표시 텍스트 추정
        call("acme-api", "alpha", {"input": 100, "output": 50, "total": 150}, tokens_estimated=True),   # 어댑터가 추정한 토큰
        call("acme-api", "alpha", tk(1_000_000, 0))])
    a = agent_of(snap(), "alpha")["metered"]
    assert a["estimated"] == {"calls": 2, "tokens": math.ceil(40 / 4) + math.ceil(80 / 4) + 150}
    assert a["tokens"] == {"input": 1_000_000, "cached_input": 0, "output": 0, "calls": 1}   # 받은 토큰에는 추정이 섞이지 않는다
    assert a["cost_usd"] == pytest.approx(usd(1_000_000, 0), abs=1e-9)
    assert a["unknown_reasons"] == {"estimated": 2}


def test_stored_and_reported_costs_never_reach_the_totals(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000_000, 100_000)),
                                                 call("seat-cli", "seat", tk(500, 500)),
                                                 call("noprice-api", "alpha", tk(500, 500))])
    out = snap()
    blob = json.dumps({k: v for k, v in out.items() if k != "as_of"})
    assert "999" not in blob and "888" not in blob
    assert agent_of(out, "alpha")["metered"]["cost_usd"] == pytest.approx(usd(1_000_000, 100_000), abs=1e-9)
    assert agent_of(out, "alpha")["metered"]["unknown_reasons"] == {"no_price": 1}   # 저장된 999 로 메워지지 않는다


def test_a_model_missing_from_the_registry_is_unknown_not_free_and_not_assumed_billed(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("retired-model", "alpha", tk(1_000, 1_000))])
    m = model_of(agent_of(snap(), "alpha"), "retired-model")
    assert m["registered"] is False and m["cost_usd"] is None and m["unknown_reasons"] == {"no_price": 1} and m["rates"] is None


# ── 종량만 비용 표에 든다 ────────────────────────────────────────────────────
def test_subscription_local_and_legacy_calls_are_listed_separately_and_never_billed(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("seat-cli", "seat", tk(2_000, 1_000)), call("seat-cli", "seat", {}),
        call("seat-cli", "seat", {"input": 7, "output": 3, "total": 10}, tokens_estimated=True),
        call("local-llm", "seat", tk(40, 2)), call("legacy-cli", "seat", tk(5, 5)),
        call("acme-api", "alpha", tk(1_000, 1_000))])
    out = snap()
    seat = agent_of(out, "seat")
    assert seat["metered"]["calls"] == 0 and seat["metered"]["cost_usd"] is None and seat["models"] == []
    assert seat["unmetered"] == {"calls": 5, "kinds": {"local": 1, "other": 1, "subscription": 3},
                                 "measured_tokens": 3_000 + 42 + 10, "estimated_tokens": 10, "token_unknown_calls": 1}
    assert out["totals"]["unmetered"]["calls"] == 5
    assert out["totals"]["metered"]["calls"] == 1                               # 비용 표는 종량 한 건뿐


def test_a_cli_agent_without_a_model_row_is_resolved_like_the_runner_and_kept_out_of_the_cost_table(world, monkeypatch):
    """모델 행이 없는 CLI 에이전트는 호출의 `model` 이 에이전트 id 다(D153) - 레지스트리에 없어도 모르는 비용으로 올리지 않고 종량이 아닌 호출로 센다."""
    virtual = {"id": "virt", "name": "Virtual", "runtime": "cli", "transport": "headless",
               "engine": {"command": "virt-cli", "args": ["-p", "{prompt}"]}}
    assert roster.virtual_model_entry(virtual)["interface"] == "cli"            # 시험의 전제 - 러너가 이 에이전트의 모델 id 를 풀 수 있다
    monkeypatch.setattr(roster, "list_agents", lambda: [dict(a) for a in AGENTS] + [dict(virtual)])
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("virt", "virt", tk(500, 500)), call("ghost", "ghost", tk(5, 5))])
    out = snap()
    virt = agent_of(out, "virt")
    assert virt["metered"]["calls"] == 0 and virt["models"] == []
    assert virt["unmetered"]["kinds"] == {"other": 1} and virt["unmetered"]["measured_tokens"] == 1_000
    ghost = model_of(agent_of(out, "ghost"), "ghost")                           # 로스터에도 레지스트리에도 없는 id 는 풀 수 없다
    assert ghost["registered"] is False and ghost["unknown_reasons"] == {"no_price": 1}


# ── 에이전트별 · 모델별 ──────────────────────────────────────────────────────
def test_per_agent_and_per_model_breakdown_is_sorted_by_known_cost(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", tk(1_000_000, 0)), call("acme-api", "alpha", tk(1_000_000, 0), sub="big"),
        call("noprice-api", "alpha", tk(10, 10)), call("acme-api", "beta", tk(100_000, 0))])
    out = snap()
    assert [a["id"] for a in out["agents"]][:2] == ["alpha", "beta"]
    alpha, beta = agent_of(out, "alpha"), agent_of(out, "beta")
    assert [(m["model"], m["submodel"]) for m in alpha["models"]] == [("acme-api", "big"), ("acme-api", None), ("noprice-api", None)]
    assert alpha["metered"]["cost_usd"] == pytest.approx(usd(1_000_000, 0) + usd(1_000_000, 0, rates=BIG), abs=1e-9)
    assert alpha["metered"]["unknown_calls"] == 1 and beta["metered"]["cost_usd"] == pytest.approx(usd(100_000, 0), abs=1e-9)
    assert sum(m["calls"] for m in alpha["models"]) == alpha["metered"]["calls"] == 3
    assert out["totals"]["metered"]["calls"] == 4
    assert out["totals"]["metered"]["cost_usd"] == pytest.approx(alpha["metered"]["cost_usd"] + beta["metered"]["cost_usd"], abs=1e-9)


# ── 기간 ─────────────────────────────────────────────────────────────────────
def test_resolve_period_windows():
    r = usage_api_cost.resolve_period
    assert r("today", today=TODAY) == {"id": "today", "start": "2026-10-21", "end": "2026-10-21"}
    assert r("7d", today=TODAY) == {"id": "7d", "start": "2026-10-15", "end": "2026-10-21"}       # 오늘을 포함한 7일
    assert r("30d", today=TODAY) == {"id": "30d", "start": "2026-09-22", "end": "2026-10-21"}
    assert r("all", today=TODAY) == {"id": "all", "start": None, "end": None}
    assert r("7d", "2026-10-01", "2026-10-05", today=TODAY) == {"id": "custom", "start": "2026-10-01", "end": "2026-10-05"}
    assert r("7d", "2026-10-01", None, today=TODAY) == {"id": "custom", "start": "2026-10-01", "end": None}


@pytest.mark.parametrize("args, message", [
    (("week",), "period must be one of"), ((None,), "period must be one of"),
    (("7d", "2026-13-01", None), "start must be a date"), (("7d", "yesterday", None), "start must be a date"),
    (("7d", None, "2026/10/05"), "end must be a date"), (("7d", "20261001", None), "start must be a date"),
    (("7d", "2026-10-05", "2026-10-01"), "start must not be after end"),
])
def test_resolve_period_rejects_bad_input(args, message):
    with pytest.raises(ValueError, match=message):
        usage_api_cost.resolve_period(*args, today=TODAY)


def test_period_filters_calls_by_the_run_date(world):
    days = {"today": TODAY, "d6": TODAY - timedelta(days=6), "d7": TODAY - timedelta(days=7),
            "d29": TODAY - timedelta(days=29), "d30": TODAY - timedelta(days=30)}
    for name, day in days.items():
        write_run(world, name, f"{day}T12:00:00", [call("acme-api", "alpha", tk(1_000, 0))])
    calls = {p: snap(p)["totals"]["metered"]["calls"] for p in ("today", "7d", "30d", "all")}
    assert calls == {"today": 1, "7d": 2, "30d": 4, "all": 5}
    custom = usage_api_cost.snapshot("7d", days["d29"].isoformat(), days["d6"].isoformat(), today=TODAY, local_tz=KST)
    assert custom["period"]["id"] == "custom" and custom["totals"]["metered"]["calls"] == 3    # 양끝을 포함한다
    assert snap("7d")["period"] == {"id": "7d", "start": "2026-10-15", "end": "2026-10-21"}


# ── 귀속 ─────────────────────────────────────────────────────────────────────
def test_attribution_follows_usage_ledger_including_inference_and_unattributed(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", tk(1_000, 10)),
        call("peak-api", None, tk(1_000, 10)),               # 옛 기록 - 이 모델을 쓰는 에이전트가 gamma 하나뿐이라 gamma 로 추론
        call("acme-api", None, tk(1_000, 10)),               # alpha · beta 가 나눠 쓰는 모델 - 추론하지 않는다
        call("seat-cli", None, tk(1, 1)),                    # seat 하나뿐 - seat
        call("legacy-cli", None, tk(1, 1))])                 # 아무도 안 쓰는 모델
    out = snap()
    by_id = {a["id"]: a["metered"]["calls"] + a["unmetered"]["calls"] for a in out["agents"]}
    ledger = usage_ledger.aggregate([dict(a) for a in AGENTS])["by_agent"]
    assert {k: v for k, v in by_id.items() if k is not None} == {k: v["total"]["calls"] for k, v in ledger.items()}
    assert by_id[None] == 2 and agent_of(out, None)["name"] == "Unattributed"
    assert agent_of(out, None)["metered"]["cost_usd"] == pytest.approx(usd(1_000, 10), abs=1e-9)    # 미귀속 비용도 사라지지 않는다
    assert out["totals"]["metered"]["calls"] + out["totals"]["unmetered"]["calls"] == 5


def test_assistant_runs_also_appear_under_del_but_the_totals_count_each_call_once(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000_000, 0))], platform_agent="nabla")
    write_run(world, "r2", f"{TODAY}T13:00:00", [call("acme-api", "beta", tk(1_000_000, 0))], platform_agent="del")
    out = snap()
    one = usd(1_000_000, 0)
    assert agent_of(out, "del")["name"] == "Del" and agent_of(out, "del")["platform"] is True
    assert agent_of(out, "del")["metered"]["cost_usd"] == pytest.approx(2 * one, abs=1e-9)     # 옛 nabla 는 Del 로 합친다
    assert agent_of(out, "alpha")["metered"]["cost_usd"] == pytest.approx(one, abs=1e-9)
    assert agent_of(out, "alpha")["platform"] is False
    assert out["totals"]["metered"]["cost_usd"] == pytest.approx(2 * one, abs=1e-9)           # 에이전트 행의 합이 아니다
    assert out["totals"]["metered"]["calls"] == 2


def test_mock_runs_and_human_calls_are_left_out(world):
    write_run(world, "real", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000, 0)), call("human", "alpha", tk(9, 9))])
    write_run(world, "fake", f"{TODAY}T12:05:00", [call("acme-api", "alpha", tk(5_000, 0))], mock_run=True)
    out = snap()
    assert out["totals"]["metered"]["calls"] == 1
    assert out["totals"]["metered"]["cost_usd"] == pytest.approx(usd(1_000, 0), abs=1e-9)


def test_calls_in_old_node_executions_records_are_read_too(world):
    path = world / "runs" / "2026-10-21" / "run_old" / "run.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"run_id": "old", "timestamp": f"{TODAY}T12:00:00", "node_executions": [
        {"node": "x", "agent_id": "alpha", "model": "acme-api", "tokens": tk(1_000, 0), "cost_usd": 999.0}]}), encoding="utf-8")
    assert agent_of(snap(), "alpha")["metered"]["cost_usd"] == pytest.approx(usd(1_000, 0), abs=1e-9)


def test_a_multi_request_call_is_priced_per_request_and_an_unsplit_one_is_unknown(world):
    """긴 프롬프트 구간이 있는 모델 - 도구 라운드를 합친 호출은 기록의 요청별 내역(`per_request`)으로 요청마다 센다. 내역이 없는 옛 기록이 문턱에 닿으면 모른다."""
    split = {"input": 350_000, "output": 2_000, "total": 352_000, "cached": 0, "requests": 2,
             "per_request": [{"input": 100_000, "output": 1_000}, {"input": 250_000, "output": 1_000}]}
    unsplit = {k: v for k, v in split.items() if k != "per_request"}
    write_run(world, "t", f"{TODAY}T12:00:00", [call("tier-api", "alpha", split), call("tier-api", "alpha", unsplit)])
    m = model_of(agent_of(snap(), "alpha"), "tier-api")
    assert m["cost_usd"] == pytest.approx(usd(100_000, 1_000) + usd(250_000, 1_000, rates=TIER))     # 0.21 + 1.02 - 합계로 고르면 1.44, 기본 단가로는 0.72
    assert m["unknown_calls"] == 1 and m["unknown_reasons"] == {"no_price": 1}
    normalized = usage_api_cost._from_entry({"ts": f"{TODAY}T12:00:00", "date": str(TODAY)}, {"model": "tier-api", "tokens": split})
    assert normalized["requests"] == 2 and normalized["per_request"] == split["per_request"]


def test_a_dated_step_model_with_no_readable_run_time_is_unknown():
    stepped = {"id": "s", "interface": "api", "api": {"model": "s"},
               "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 1.0, "steps": [{"from": "2026-12-01", "input_per_mtok": 2.0, "output_per_mtok": 2.0}]}}
    normalized = usage_api_cost._from_entry({"ts": "2026-12-02", "date": "2026-12-02"}, {"model": "s", "tokens": tk(1_000, 1_000)})
    assert usage_api_cost.price_call(stepped, normalized) == (None, "no_time")                    # 그날의 단가를 고를 시각이 없다


# ── 러너와 같은 규칙 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("model, sub, tokens", [
    ("acme-api", None, tk(1_000, 500, cached=100)), ("peak-api", None, tk(1_000, 500, cached=100)),
    ("acme-api", "big", tk(1_000, 500, cached=100)), ("acme-api", "unlisted", tk(1_000, 500)),
    ("noprice-api", None, tk(1_000, 500)), ("acme-api", None, {"input": None, "output": None, "cached": 0, "requests": 1}),
    ("acme-api", None, {"input": 5, "output": None}), ("acme-api", None, {"input": 0, "output": 0}),
    ("acme-api", None, {"total": 99}), ("acme-api", None, {}), ("acme-api", None, tk(1_000, 0)), ("acme-api", None, tk(0, 700)),
    # 긴 프롬프트 구간 - 요청 여럿을 합친 호출은 요청별 내역으로 센다(10만 · 25만 두 요청), 내역이 없고 합계가 문턱에 닿으면 둘 다 모른다, 문턱 아래면 둘 다 정확하다
    ("tier-api", None, {"input": 350_000, "output": 2_000, "total": 352_000, "cached": 0, "requests": 2,
                        "per_request": [{"input": 100_000, "output": 1_000}, {"input": 250_000, "output": 1_000}]}),
    ("tier-api", None, {"input": 350_000, "output": 2_000, "total": 352_000, "cached": 0, "requests": 2}),
    ("tier-api", None, {"input": 120_000, "output": 2_000, "total": 122_000, "cached": 0, "requests": 2}),
    ("tier-api", None, tk(250_000, 1_000, cached=100_000)),
])
def test_price_call_agrees_with_the_runners_call_cost_at_the_same_instant(monkeypatch, model, sub, tokens):
    """`TeamRunner._call_cost` 와 같은 규칙인지 - 시각만 같게 못 박으면 값도 모름도 같아야 한다(추정 토큰은 러너가 보지 않는 축이라 뺀다)."""
    pin = datetime(2026, 10, 21, 1, 30, tzinfo=timezone.utc)                      # 수요일 피크 창 안
    entry = next(r for r in MODELS if r["id"] == model)
    monkeypatch.setattr(TeamRunner, "_cost_usd", staticmethod(
        lambda e, t, submodel=None: pricing.cost_usd(e, t, at=pin, submodel=submodel)))
    rec = {"ts": pin.isoformat(), "date": "2026-10-21", "platform_agent": None}
    normalized = usage_api_cost._from_entry(rec, {"model": model, "submodel": sub, "tokens": tokens})
    cost, reason = usage_api_cost.price_call(entry, normalized)
    assert cost == TeamRunner._call_cost(entry, tokens, sub)
    assert (cost is None) == (reason is not None)


# ── 라우트 ───────────────────────────────────────────────────────────────────
def test_the_route_returns_the_snapshot_and_validates_the_period(world):
    from backend.main import create_app

    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000, 1_000)), call("seat-cli", "seat", tk(5, 5))])
    client = TestClient(create_app())
    ok = client.get("/api/usage/api-cost", params={"period": "all"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["period"]["id"] == "all" and body["source"] == "files"
    assert body["basis"] == {"price": "model_catalog", "time": "run_finished", "cache_write": "counted_as_input"}
    assert agent_of(body, "alpha")["metered"]["cost_usd"] == pytest.approx(usd(1_000, 1_000), abs=1e-9)
    assert agent_of(body, "seat")["unmetered"]["calls"] == 1
    default = client.get("/api/usage/api-cost").json()
    assert default["period"]["id"] == "7d"
    custom = client.get("/api/usage/api-cost", params={"start": "2026-10-21", "end": "2026-10-21"}).json()
    assert custom["period"] == {"id": "custom", "start": "2026-10-21", "end": "2026-10-21"}
    for params, text in (({"period": "week"}, "period must be one of"), ({"start": "2026-13-45"}, "start must be a date"),
                         ({"start": "2026-10-05", "end": "2026-10-01"}, "start must not be after end")):
        bad = client.get("/api/usage/api-cost", params=params)
        assert bad.status_code == 422 and text in bad.json()["detail"], params


def test_the_route_is_read_only(world):
    from backend.main import create_app

    client = TestClient(create_app())
    for verb in ("post", "put", "delete", "patch"):
        assert getattr(client, verb)("/api/usage/api-cost").status_code == 405
