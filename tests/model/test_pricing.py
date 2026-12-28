"""단가표 → 비용(`backend/pricing.py`) — 캐시 단가, 시간대 요금, 날짜 단계, 긴 프롬프트 구간, 깨진 선언. 시각은 전부 명시한다(벽시계 0)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from backend import pricing
from backend.executor.adapters.openai_compat import OpenAICompatAdapter, _cached_tokens

from _paths import REPO_ROOT
from _models import load_models

MODELS = load_models()
UTC = timezone.utc
# 2026-09-28 은 월요일이다
MON_02 = datetime(2026, 9, 28, 2, 0, tzinfo=UTC)      # 피크 창(01-04) 안
MON_05 = datetime(2026, 9, 28, 5, 0, tzinfo=UTC)      # 두 창 사이
MON_07 = datetime(2026, 9, 28, 7, 30, tzinfo=UTC)     # 둘째 창(06-10) 안
SAT_02 = datetime(2026, 10, 3, 2, 0, tzinfo=UTC)      # 토요일 — 평일 창이 아니다

PEAK = {"multiplier": 2.0, "utc_windows": [["01:00", "04:00"], ["06:00", "10:00"]], "weekdays": [0, 1, 2, 3, 4]}
ENTRY = {"id": "m", "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}


def _entry(**extra):
    return {"id": "m", "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0, **extra}}


def test_flat_pricing_is_input_plus_output():
    assert pricing.cost_usd(ENTRY, {"input": 1_000_000, "output": 500_000}) == 2.0


def test_no_price_table_or_no_tokens_is_unknown_not_zero():
    assert pricing.cost_usd({"id": "sub", "pricing": None}, {"input": 10, "output": 10}) is None
    assert pricing.cost_usd(ENTRY, {}) is None


def test_cached_input_is_billed_at_its_own_rate():
    # 입력 100만 가운데 40만이 캐시 적중 — 60만 × 1.0 + 40만 × 0.1 + 출력 0
    entry = _entry(cached_input_per_mtok=0.1)
    assert pricing.cost_usd(entry, {"input": 1_000_000, "cached": 400_000, "output": 0}) == pytest.approx(0.64)


def test_cached_tokens_without_a_cached_rate_are_plain_input():
    # 캐시 단가가 없는 표는 옛 계산 그대로다 — 캐시분을 입력 단가로 센다
    assert pricing.cost_usd(ENTRY, {"input": 1_000_000, "cached": 400_000, "output": 0}) == 1.0


def test_cached_share_never_exceeds_the_input():
    entry = _entry(cached_input_per_mtok=0.1)
    # 벤더가 캐시분을 입력보다 크게 보고해도 음수 입력으로 세지 않는다
    assert pricing.cost_usd(entry, {"input": 100, "cached": 500, "output": 0}) == pytest.approx(100 / 1e6 * 0.1)


@pytest.mark.parametrize("at,expected", [(MON_02, 2.0), (MON_07, 2.0), (MON_05, 1.0), (SAT_02, 1.0), (None, 1.0)])
def test_peak_window_multiplies_the_whole_bill(at, expected):
    entry = _entry(peak=PEAK)
    assert pricing.cost_usd(entry, {"input": 1_000_000, "output": 0}, at=at) == expected


def test_peak_window_is_half_open_and_read_in_utc():
    entry = _entry(peak=PEAK)
    tokens = {"input": 1_000_000, "output": 0}
    assert pricing.cost_usd(entry, tokens, at=datetime(2026, 9, 28, 1, 0, tzinfo=UTC)) == 2.0     # 시작은 포함
    assert pricing.cost_usd(entry, tokens, at=datetime(2026, 9, 28, 4, 0, tzinfo=UTC)) == 1.0     # 끝은 제외
    # 서울 11:00(+09:00) = UTC 02:00 — 시간대가 달라도 같은 순간이다
    seoul = timezone(timedelta(hours=9))
    assert pricing.cost_usd(entry, tokens, at=datetime(2026, 9, 28, 11, 0, tzinfo=seoul)) == 2.0


@pytest.mark.parametrize("peak", [
    "always", {"multiplier": 2.0}, {"multiplier": 2.0, "utc_windows": [["25:00", "26:00"], ["x"], "01:00"]},
    {"multiplier": 0, "utc_windows": [["00:00", "23:59"]]}, {"multiplier": "2", "utc_windows": [["00:00", "23:59"]]},
])
def test_a_broken_peak_declaration_does_not_stop_the_run(peak):
    assert pricing.cost_usd(_entry(peak=peak), {"input": 1_000_000, "output": 0}, at=MON_02) == 1.0


def test_the_deepseek_row_carries_a_readable_peak_and_cached_rate():
    """실 카탈로그 — 값이 아니라 **모양**을 잠근다(단가는 벤더가 바꾼다). 피크 창이 파싱되고 캐시 단가가 입력보다 싸야 한다."""
    row = next(m for m in MODELS if m["id"] == "deepseek-api")["pricing"]
    assert 0 < row["cached_input_per_mtok"] < row["input_per_mtok"]
    assert pricing.in_peak(row["peak"], MON_02) and pricing.in_peak(row["peak"], MON_07)
    assert not pricing.in_peak(row["peak"], MON_05) and not pricing.in_peak(row["peak"], SAT_02)
    tokens = {"input": 1_000_000, "output": 1_000_000}
    off = pricing.cost_usd({"pricing": row}, tokens, at=MON_05)
    assert pricing.cost_usd({"pricing": row}, tokens, at=MON_02) == pytest.approx(off * row["peak"]["multiplier"])


def test_a_row_that_starts_deepseek_harness_is_billed_at_the_prices_nabla_ships():
    """그 하네스의 요청은 늘 DeepSeek 자신의 API 로 간다(D880). 사람이 더한 행의 낮은 단가를 읽으면 실제보다 훨씬 적게 예약한다 - 0 이면 끝없이 보낸다."""
    pro = "deepseek-official/deepseek-v4-pro"
    shipped = pricing.table_for(next(m for m in MODELS if m["id"] == "dsh-acp"), pro)
    assert 0 < shipped["input_per_mtok"] < shipped["output_per_mtok"] and pricing.in_peak(shipped["peak"], MON_02)
    row = {"id": "mine", "interface": "cli", "command": "dsh", "adapter": "acp", "cli_model": pro}
    cheap = {"input_per_mtok": 0.0, "output_per_mtok": 0.0}
    for price in (None, {}, cheap, {**cheap, "submodels": {pro: cheap}}):
        assert pricing.table_for({**row, "pricing": price}) == pricing.table_for({**row, "pricing": price}, pro) == shipped, price
    million = {"input": 1_000_000, "output": 1_000_000}
    assert pricing.cost_usd({**row, "pricing": cheap}, million, at=MON_05) == shipped["input_per_mtok"] + shipped["output_per_mtok"]
    assert pricing.cost_usd({**row, "pricing": cheap}, million, at=MON_02) == pytest.approx(2 * (shipped["input_per_mtok"] + shipped["output_per_mtok"]))
    # 모르는 모델은 단가가 없다 - 지어내지 않으므로 비용 문이 열리지 않는다
    assert pricing.table_for({**row, "pricing": cheap, "cli_model": "deepseek-official/another"}) is None and pricing.table_for({**row, "cli_model": None}) is None


# ── 서브모델별 단가 ──────────────────────────────────────────────────────
TIERED = {"id": "m", "pricing": {
    "input_per_mtok": 2.0, "output_per_mtok": 12.0, "cached_input_per_mtok": 0.2, "peak": PEAK,
    "submodels": {"big": {"input_per_mtok": 10.0, "output_per_mtok": 50.0, "cached_input_per_mtok": 1.0},
                  "plain": {"input_per_mtok": 4.0, "output_per_mtok": 20.0}},
}}
MILLION = {"input": 1_000_000, "output": 1_000_000}


def test_a_submodel_row_replaces_the_default_rates():
    assert pricing.cost_usd(TIERED, MILLION) == 14.0                        # 노드가 안 골랐다 = 기본 모델
    assert pricing.cost_usd(TIERED, MILLION, submodel="big") == 60.0
    assert pricing.cost_usd(TIERED, MILLION, submodel="unlisted") == 14.0   # 행이 없으면 기본 단가(어림)


def test_a_row_without_a_cached_rate_does_not_borrow_the_default_one():
    # 기본 모델의 캐시 단가 0.2 가 새면 100만 캐시분이 0.2 달러가 된다 — 행의 입력 단가 4.0 으로 세야 한다
    tokens = {"input": 1_000_000, "cached": 1_000_000, "output": 0}
    assert pricing.cost_usd(TIERED, tokens, submodel="plain") == 4.0
    assert pricing.cost_usd(TIERED, tokens, submodel="big") == 1.0


def test_a_submodel_row_inherits_the_peak_window():
    assert pricing.cost_usd(TIERED, MILLION, submodel="big", at=MON_02) == 120.0
    assert pricing.cost_usd(TIERED, MILLION, submodel="big", at=MON_05) == 60.0


@pytest.mark.parametrize("rows", [None, [], "big", {"big": None}, {"big": "10/50"}])
def test_a_broken_submodel_table_falls_back_to_the_default_rates(rows):
    entry = {"id": "m", "pricing": {"input_per_mtok": 2.0, "output_per_mtok": 12.0, "submodels": rows}}
    assert pricing.cost_usd(entry, MILLION, submodel="big") == 14.0


def test_the_runner_prices_the_call_by_the_submodel_it_ran(tmp_path):
    """러너의 두 기록(노드 기록 · 호출 원장)이 같은 서브모델 단가로 센다 — mock 은 토큰을 주므로 값이 정해진다."""
    from backend.executor.adapters.mock import MockAdapter
    from backend.executor.team_runner import TeamRunner

    entry = {"id": "priced", "provider": "test", "interface": "api", "agentic": False,
             "api": {"format": "openai_compat", "base_url": "https://example.test/v1", "model": "small"},
             "submodels": ["small", "big"],
             "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 1.0,
                         "submodels": {"big": {"input_per_mtok": 100.0, "output_per_mtok": 100.0}}}}

    def run(submodel):
        model = {"id": "priced", **({"submodel": submodel} if submodel else {})}
        struct = {"meta": {"id": "p", "name": "p", "status": "draft"},
                  "graph": {"nodes": [{"id": "a", "model": model, "role_prompt": "답하라"}], "final_output": "a"},
                  "policy": {}}
        runner = TeamRunner(struct, "질문", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path / (submodel or "d"),
                            adapter_factory=MockAdapter, models=[entry], timeout_grace=0.0)
        out = asyncio.run(runner.run())
        assert out["status"] == "completed"
        return out["node_executions"][0], runner.call_executions[0]

    node_small, call_small = run(None)
    node_big, call_big = run("big")
    assert node_small["tokens"] == node_big["tokens"] and node_small["tokens"]    # 같은 입력 · 같은 mock 답
    assert node_small["cost_usd"] and call_small["cost_usd"] == node_small["cost_usd"]
    assert node_big["cost_usd"] == pytest.approx(node_small["cost_usd"] * 100)
    assert call_big["cost_usd"] == node_big["cost_usd"]


# ── 날짜 단계 ────────────────────────────────────────────────────────────
# 2026-12-01 00:00 UTC 부터 단가가 두 배가 되는 표 — 서울 시각으로는 같은 날 09:00 이다
SEOUL = timezone(timedelta(hours=9))
STEPPED = {"id": "m", "pricing": {
    "input_per_mtok": 2.0, "cached_input_per_mtok": 0.1, "output_per_mtok": 10.0,
    "steps": [{"from": "2026-12-01", "input_per_mtok": 4.0, "cached_input_per_mtok": 0.2, "output_per_mtok": 20.0}],
}}


@pytest.mark.parametrize("at,expected", [
    (None, 12.0),                                                   # 시각이 없으면 맨 위(지금의) 단가
    (datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC), 12.0),         # 단계 전날의 마지막 초
    (datetime(2026, 12, 1, 0, 0, tzinfo=UTC), 24.0),                # 그 UTC 날짜의 0시부터
    (datetime(2027, 6, 1, 12, 0, tzinfo=UTC), 24.0),
    (datetime(2026, 12, 1, 8, 59, 59, tzinfo=SEOUL), 12.0),         # 서울 08:59:59 = UTC 전날 23:59:59
    (datetime(2026, 12, 1, 9, 0, tzinfo=SEOUL), 24.0),
    (datetime(2026, 12, 1, 0, 0), 24.0),                            # 시간대 없는 값은 UTC 로 읽는다(피크 창과 같다)
])
def test_a_dated_step_starts_at_midnight_utc_of_its_day(at, expected):
    assert pricing.cost_usd(STEPPED, MILLION, at=at) == expected


def test_the_step_in_effect_is_the_latest_one_that_has_started():
    entry = {"id": "m", "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 1.0, "steps": [
        {"from": "2027-03-01", "input_per_mtok": 3.0, "output_per_mtok": 3.0},          # 손으로 쓴 표는 순서가 틀려도 날짜로 고른다
        {"from": "2027-01-01", "input_per_mtok": 2.0, "output_per_mtok": 2.0},
    ]}}
    tokens = {"input": 1_000_000, "output": 0}
    assert pricing.cost_usd(entry, tokens, at=datetime(2026, 12, 31, tzinfo=UTC)) == 1.0
    assert pricing.cost_usd(entry, tokens, at=datetime(2027, 2, 1, tzinfo=UTC)) == 2.0
    assert pricing.cost_usd(entry, tokens, at=datetime(2027, 3, 1, tzinfo=UTC)) == 3.0


def test_a_step_replaces_the_whole_rate_set_and_table_for_shows_that_moment():
    # 단계에 캐시 단가가 없으면 캐시분은 그 단계의 입력 단가다 — 맨 위의 싼 캐시 단가가 새지 않는다
    entry = {"id": "m", "pricing": {"input_per_mtok": 1.0, "cached_input_per_mtok": 0.1, "output_per_mtok": 1.0, "peak": PEAK,
                                    "steps": [{"from": "2026-12-01", "input_per_mtok": 2.0, "output_per_mtok": 2.0}]}}
    later = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)                                     # 수요일 05:00 - 피크 창 밖
    assert pricing.cost_usd(entry, {"input": 1_000_000, "cached": 1_000_000, "output": 0}, at=later) == 2.0
    table = pricing.table_for(entry, at=later)
    assert table["input_per_mtok"] == 2.0 and "cached_input_per_mtok" not in table and "steps" not in table
    assert table["peak"] == PEAK                                                         # 단가가 아닌 칸은 그대로다
    assert pricing.table_for(entry)["input_per_mtok"] == 1.0 and pricing.table_for(entry)["steps"]   # 시각이 없으면 맨 위 그대로


@pytest.mark.parametrize("step", [
    {"from": "2026-13-01", "input_per_mtok": 9.0, "output_per_mtok": 9.0},           # 없는 날짜
    {"from": "next month", "input_per_mtok": 9.0, "output_per_mtok": 9.0},
    {"from": "2026-12-01", "input_per_mtok": 9.0},                                   # 출력 단가가 없다 - 반쪽 단가
    {"from": "2026-12-01", "input_per_mtok": "9", "output_per_mtok": 9.0},
    "2026-12-01",
])
def test_a_broken_step_is_ignored_like_a_broken_peak(step):
    entry = {"id": "m", "pricing": {"input_per_mtok": 2.0, "output_per_mtok": 10.0, "steps": [step]}}
    assert pricing.cost_usd(entry, MILLION, at=datetime(2027, 1, 1, tzinfo=UTC)) == 12.0


def test_a_submodel_row_does_not_inherit_the_default_models_steps():
    entry = {"id": "m", "pricing": {**STEPPED["pricing"], "submodels": {
        "plain": {"input_per_mtok": 1.0, "output_per_mtok": 1.0},
        "own": {"input_per_mtok": 1.0, "output_per_mtok": 1.0,
                "steps": [{"from": "2027-01-01", "input_per_mtok": 5.0, "output_per_mtok": 5.0}]},
    }}}
    later = datetime(2027, 2, 1, tzinfo=UTC)
    assert pricing.cost_usd(entry, MILLION, at=later) == 24.0                            # 기본 모델은 자기 단계
    assert pricing.cost_usd(entry, MILLION, at=later, submodel="plain") == 2.0           # 기본 모델의 단계가 새지 않는다
    assert pricing.cost_usd(entry, MILLION, at=later, submodel="own") == 10.0
    assert pricing.cost_usd(entry, MILLION, at=datetime(2026, 12, 31, tzinfo=UTC), submodel="own") == 2.0


# ── 긴 프롬프트 구간 ──────────────────────────────────────────────────────
def _tiered(kind, n=200_000, **rates):
    return {"id": "m", "pricing": {"input_per_mtok": 2.0, "cached_input_per_mtok": 0.5, "output_per_mtok": 6.0,
                                   "tiers": [{kind: n, "input_per_mtok": 4.0, "cached_input_per_mtok": 1.0, "output_per_mtok": 12.0, **rates}]}}


@pytest.mark.parametrize("prompt,expected", [(199_999, 2.0), (200_000, 4.0), (200_001, 4.0)])
def test_an_at_least_threshold_reaches_the_tier_on_the_exact_boundary(prompt, expected):
    # xAI 꼴: "200k 이상" - 정확히 200,000 토큰이 이미 긴 프롬프트다
    got = pricing.cost_usd(_tiered("prompt_tokens_at_least"), {"input": prompt, "output": 0})
    assert got == pytest.approx(prompt / 1e6 * expected, abs=1e-6)          # 비용은 소수 여섯째 자리로 반올림된다


@pytest.mark.parametrize("prompt,expected", [(199_999, 2.0), (200_000, 2.0), (200_001, 4.0)])
def test_an_over_threshold_starts_one_token_after_the_boundary(prompt, expected):
    # Google · Anthropic · OpenAI 꼴: "200k 초과" - 정확히 200,000 토큰은 아직 기본 단가다
    got = pricing.cost_usd(_tiered("prompt_tokens_over"), {"input": prompt, "output": 0})
    assert got == pytest.approx(prompt / 1e6 * expected, abs=1e-6)          # 비용은 소수 여섯째 자리로 반올림된다


def test_the_whole_request_is_billed_at_the_tier_and_cached_tokens_count_toward_the_length():
    entry = _tiered("prompt_tokens_over")
    # 프롬프트 30만(그중 캐시 25만) - 캐시분도 길이에 든다. 문턱을 넘은 10만만이 아니라 요청 전체가 구간 단가다(출력 포함)
    tokens = {"input": 300_000, "cached": 250_000, "output": 10_000}
    assert pricing.cost_usd(entry, tokens) == pytest.approx(50_000 / 1e6 * 4.0 + 250_000 / 1e6 * 1.0 + 10_000 / 1e6 * 12.0)


def test_the_highest_reached_tier_wins_and_a_tier_without_a_cached_rate_does_not_borrow_one():
    entry = {"id": "m", "pricing": {"input_per_mtok": 1.0, "cached_input_per_mtok": 0.1, "output_per_mtok": 1.0, "tiers": [
        {"prompt_tokens_over": 400_000, "input_per_mtok": 3.0, "output_per_mtok": 3.0},
        {"prompt_tokens_over": 100_000, "input_per_mtok": 2.0, "cached_input_per_mtok": 0.2, "output_per_mtok": 2.0},
    ]}}
    assert pricing.cost_usd(entry, {"input": 100_000, "output": 0}) == pytest.approx(0.1)
    assert pricing.cost_usd(entry, {"input": 200_000, "output": 0}) == pytest.approx(0.4)
    # 40만 초과 구간에는 캐시 단가가 없다 - 캐시분 50만도 그 구간의 입력 단가 3.0 이다(맨 위 0.1 이 새면 덜 센다)
    assert pricing.cost_usd(entry, {"input": 500_000, "cached": 500_000, "output": 0}) == pytest.approx(1.5)


@pytest.mark.parametrize("tier", [
    {"prompt_tokens_over": 100_000, "prompt_tokens_at_least": 100_000, "input_per_mtok": 9.0, "output_per_mtok": 9.0},   # 문턱이 둘
    {"input_per_mtok": 9.0, "output_per_mtok": 9.0},                                                                      # 문턱이 없다
    {"prompt_tokens_over": 0, "input_per_mtok": 9.0, "output_per_mtok": 9.0},
    {"prompt_tokens_over": True, "input_per_mtok": 9.0, "output_per_mtok": 9.0},
    {"prompt_tokens_over": "100000", "input_per_mtok": 9.0, "output_per_mtok": 9.0},
    {"prompt_tokens_over": 100_000, "input_per_mtok": 9.0},                                                               # 반쪽 단가
    "long",
])
def test_a_broken_tier_is_ignored(tier):
    entry = {"id": "m", "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 1.0, "tiers": [tier]}}
    assert pricing.cost_usd(entry, {"input": 1_000_000, "output": 0}) == 1.0


def test_several_requests_are_priced_one_by_one_from_their_breakdown():
    """도구 라운드를 더한 토큰(`requests` · `per_request` - `openai_compat._metered`)은 요청마다 구간을 고른다. 10만 · 25만 두 요청은 앞의 것만 기본 단가다
    (합계로 고르면 0.70, 평균으로 고르면 0.70 - 둘 다 틀린다)."""
    entry = _tiered("prompt_tokens_at_least")
    two = {"input": 350_000, "output": 0, "requests": 2, "per_request": [{"input": 100_000, "output": 0}, {"input": 250_000, "output": 0}]}
    assert pricing.cost_usd(entry, two) == pytest.approx(100_000 / 1e6 * 2.0 + 250_000 / 1e6 * 4.0)      # 1.20
    # 캐시 · 출력도 요청마다 그 요청의 구간 단가다
    mixed = {"input": 450_000, "cached": 300_000, "output": 30_000, "requests": 2,
             "per_request": [{"input": 150_000, "cached": 100_000, "output": 10_000}, {"input": 300_000, "cached": 200_000, "output": 20_000}]}
    first = 50_000 / 1e6 * 2.0 + 100_000 / 1e6 * 0.5 + 10_000 / 1e6 * 6.0
    second = 100_000 / 1e6 * 4.0 + 200_000 / 1e6 * 1.0 + 20_000 / 1e6 * 12.0
    assert pricing.cost_usd(entry, mixed) == pytest.approx(first + second)


def test_an_unsplit_aggregate_that_may_reach_a_tier_is_unknown_and_one_below_every_threshold_is_exact():
    """요청별 내역이 없는 합계는 어느 요청이 구간에 들었는지 모른다 - 합계가 문턱에 닿으면 비용은 모른다(None, 0 도 어림도 아니다). 합계가 문턱 아래면
    어느 요청도 닿을 수 없으니 정확하다. 요청이 하나면(요청 수가 없거나 1 · 수가 아니면) 그 합계가 곧 요청이다."""
    entry = _tiered("prompt_tokens_at_least")
    assert pricing.cost_usd(entry, {"input": 350_000, "output": 0, "requests": 2}) is None
    assert pricing.cost_usd(entry, {"input": 200_000, "output": 0, "requests": 3}) is None                # 정확히 문턱(이상) - 닿을 수 있다
    assert pricing.cost_usd(entry, {"input": 199_999, "output": 0, "requests": 3}) == pytest.approx(199_999 / 1e6 * 2.0)
    over = _tiered("prompt_tokens_over")
    assert pricing.cost_usd(over, {"input": 200_000, "output": 0, "requests": 3}) == pytest.approx(0.4)   # 초과 문턱은 정확히 20만에 닿지 않는다
    assert pricing.cost_usd(entry, {"input": 500_000, "output": 0}) == pytest.approx(2.0)                 # 요청 하나
    assert pricing.cost_usd(entry, {"input": 500_000, "output": 0, "requests": 1}) == pytest.approx(2.0)
    assert pricing.cost_usd(entry, {"input": 500_000, "output": 0, "requests": True}) == pytest.approx(2.0)
    plain = {"id": "m", "pricing": {"input_per_mtok": 2.0, "output_per_mtok": 6.0}}                      # 구간이 없으면 합계가 곧 정확하다
    assert pricing.cost_usd(plain, {"input": 500_000, "output": 0, "requests": 4}) == pytest.approx(1.0)


@pytest.mark.parametrize("rows", [
    [{"input": 100_000, "output": 0}],                                                    # 줄 수가 요청 수와 다르다
    [{"input": 100_000, "output": 0}, {"input": 200_000, "output": 0}],                    # 입력의 합이 합계와 다르다
    [{"input": 100_000, "output": 0}, {"input": 250_000}],                                 # 출력이 빠진 줄
    [{"input": 100_000, "output": 0}, {"input": "250000", "output": 0}],
    [{"input": 100_000, "output": 0}, "250000"],
    [], "100000,250000", None,
])
def test_a_breakdown_that_does_not_add_up_is_not_used(rows):
    entry = _tiered("prompt_tokens_at_least")
    assert pricing.cost_usd(entry, {"input": 350_000, "output": 0, "requests": 2, "per_request": rows}) is None


def test_the_reservation_rate_covers_every_rate_settlement_could_pick():
    """예약 단가(`bound_rates`) - 지금의 날짜 단계와 하루 안에 시작할 단계, 그 각각에서 입력 상한이 닿는 구간과 맨 위 가운데 최댓값. 캐시 할인은 쓰지 않는다."""
    table = {"input_per_mtok": 2.0, "cached_input_per_mtok": 0.5, "output_per_mtok": 6.0,
             "tiers": [{"prompt_tokens_at_least": 200_000, "input_per_mtok": 4.0, "output_per_mtok": 12.0}],
             "steps": [{"from": "2027-01-01", "input_per_mtok": 3.0, "output_per_mtok": 9.0,
                        "tiers": [{"prompt_tokens_at_least": 200_000, "input_per_mtok": 5.0, "output_per_mtok": 15.0}]}]}
    noon = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    assert pricing.bound_rates(table, prompt=1_000, at=noon) == {"input_per_mtok": 2.0, "output_per_mtok": 6.0}
    assert pricing.bound_rates(table, prompt=210_000, at=noon) == {"input_per_mtok": 4.0, "output_per_mtok": 12.0}
    eve = datetime(2026, 12, 31, 3, 0, tzinfo=UTC)                                         # 단계가 하루 안에 시작한다
    assert pricing.bound_rates(table, prompt=1_000, at=eve) == {"input_per_mtok": 3.0, "output_per_mtok": 9.0}
    assert pricing.bound_rates(table, prompt=210_000, at=eve) == {"input_per_mtok": 5.0, "output_per_mtok": 15.0}
    assert pricing.bound_rates(table, prompt=210_000, at=None) == {"input_per_mtok": 5.0, "output_per_mtok": 15.0}   # 시각을 모르면 단계 전부
    # 정산이 고르는 값은 늘 예약 단가 이하다
    for at, prompt in ((noon, 1_000), (noon, 210_000), (eve, 210_000), (datetime(2027, 1, 1, 0, 5, tzinfo=UTC), 210_000)):
        rates = pricing.bound_rates(table, prompt=prompt, at=at - timedelta(minutes=10))
        settled = pricing.cost_usd({"pricing": table}, {"input": prompt, "output": 1_000_000}, at=at)
        assert settled <= prompt / 1e6 * rates["input_per_mtok"] + rates["output_per_mtok"] + 1e-9, (at, prompt)
    odd = {"input_per_mtok": 1.0, "cached_input_per_mtok": 3.0, "output_per_mtok": 1.0}                 # 캐시 단가가 더 비싼 표도 예약은 넘지 않는다
    assert pricing.bound_rates(odd, prompt=10, at=noon)["input_per_mtok"] == 3.0
    assert pricing.bound_rates(None, prompt=10, at=noon) == {"input_per_mtok": 0.0, "output_per_mtok": 0.0}


def test_tiered_sees_tiers_on_the_table_and_in_its_steps():
    assert pricing.tiered(_tiered("prompt_tokens_over")["pricing"])
    assert pricing.tiered({"input_per_mtok": 1.0, "output_per_mtok": 1.0, "steps": [
        {"from": "2027-01-01", "input_per_mtok": 2.0, "output_per_mtok": 2.0, "tiers": [{"prompt_tokens_over": 10, "input_per_mtok": 3.0, "output_per_mtok": 3.0}]}]})
    assert not pricing.tiered({"input_per_mtok": 1.0, "output_per_mtok": 1.0, "tiers": [{"prompt_tokens_over": 0, "input_per_mtok": 3.0, "output_per_mtok": 3.0}]})
    assert not pricing.tiered(None) and not pricing.tiered({"input_per_mtok": 1.0, "output_per_mtok": 1.0})


def test_a_tier_composes_with_the_peak_window_and_the_cached_rate():
    entry = _tiered("prompt_tokens_at_least")
    entry["pricing"]["peak"] = PEAK
    tokens = {"input": 250_000, "cached": 200_000, "output": 20_000}
    off = 50_000 / 1e6 * 4.0 + 200_000 / 1e6 * 1.0 + 20_000 / 1e6 * 12.0                # 구간 단가 · 구간의 캐시 단가
    assert pricing.cost_usd(entry, tokens, at=MON_05) == pytest.approx(off)
    assert pricing.cost_usd(entry, tokens, at=MON_02) == pytest.approx(off * 2)           # 피크 배수는 구간 단가 위에 곱한다
    short = {"input": 150_000, "cached": 100_000, "output": 20_000}
    assert pricing.cost_usd(entry, short, at=MON_02) == pytest.approx((50_000 / 1e6 * 2.0 + 100_000 / 1e6 * 0.5 + 20_000 / 1e6 * 6.0) * 2)


def test_tiers_belong_to_their_row_and_to_their_step():
    tier = {"prompt_tokens_over": 100_000, "input_per_mtok": 10.0, "output_per_mtok": 10.0}
    entry = {"id": "m", "pricing": {
        "input_per_mtok": 1.0, "output_per_mtok": 1.0, "tiers": [tier],
        "steps": [{"from": "2027-01-01", "input_per_mtok": 2.0, "output_per_mtok": 2.0,
                   "tiers": [{"prompt_tokens_over": 100_000, "input_per_mtok": 20.0, "output_per_mtok": 20.0}]},
                  {"from": "2027-06-01", "input_per_mtok": 3.0, "output_per_mtok": 3.0, "tiers": []}],
        "submodels": {"plain": {"input_per_mtok": 1.0, "output_per_mtok": 1.0},
                      "own": {"input_per_mtok": 1.0, "output_per_mtok": 1.0, "tiers": [tier]}},
    }}
    long = {"input": 200_000, "output": 0}
    assert pricing.cost_usd(entry, long) == pytest.approx(2.0)                                          # 지금의 구간
    assert pricing.cost_usd(entry, long, at=datetime(2027, 2, 1, tzinfo=UTC)) == pytest.approx(4.0)     # 단계가 든 자기 구간
    assert pricing.cost_usd(entry, long, at=datetime(2027, 7, 1, tzinfo=UTC)) == pytest.approx(0.6)     # 구간이 끝난 단계
    assert pricing.cost_usd(entry, long, submodel="plain") == pytest.approx(0.2)                        # 기본 모델의 구간이 새지 않는다
    assert pricing.cost_usd(entry, long, submodel="own") == pytest.approx(2.0)
    assert pricing.cost_usd(entry, long, submodel="own", at=datetime(2027, 2, 1, tzinfo=UTC)) == pytest.approx(2.0)


# ── 어댑터가 캐시분을 넘긴다 ─────────────────────────────────────────────
@pytest.mark.parametrize("usage,expected", [
    ({"prompt_tokens": 50, "prompt_cache_hit_tokens": 30, "prompt_cache_miss_tokens": 20}, 30),   # DeepSeek
    ({"prompt_tokens": 50, "prompt_tokens_details": {"cached_tokens": 12}}, 12),                   # OpenAI·xAI·Gemini 호환
    ({"prompt_tokens": 50, "prompt_tokens_details": {"cached_tokens": 0}, "prompt_cache_hit_tokens": 0}, 0),
    ({"prompt_tokens": 50}, 0),
    ({"prompt_tokens": 50, "prompt_tokens_details": None, "prompt_cache_hit_tokens": "7"}, 0),    # 수가 아닌 값은 버린다
])
def test_cached_tokens_are_read_from_either_vendor_shape(usage, expected):
    assert _cached_tokens(usage) == expected


API = {"id": "deepseek-api", "interface": "api", "provider": "deepseek", "agentic": False,
       "api": {"format": "openai_compat", "base_url": "https://api.deepseek.test/v1", "api_key_env": "TEST_DS_KEY",
               "model": "deepseek-flash"},
       "submodels": ["deepseek-flash"]}


def _sse(text, usage):
    return ("data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\n"
            + "data: " + json.dumps({"choices": [], "usage": usage}) + "\n\ndata: [DONE]\n\n")


def test_the_stream_path_reports_cached_tokens_only_when_the_server_does(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    usage = {"prompt_tokens": 40, "completion_tokens": 3, "prompt_cache_hit_tokens": 25, "prompt_cache_miss_tokens": 15}

    def handler(req):
        return httpx.Response(200, content=_sse("ok", usage).encode(), headers={"content-type": "text/event-stream"})

    ad = OpenAICompatAdapter(API, transport=httpx.MockTransport(handler))
    res = asyncio.run(ad.call("q", {"id": "n", "model": {"id": "deepseek-api"}}, Path("."), on_progress=lambda ev: None))
    assert res.ok and res.tokens == {"input": 40, "output": 3, "cached": 25}


def test_the_json_path_reports_cached_tokens_too(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    body = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 8}}}
    ad = OpenAICompatAdapter(API, transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
    res = asyncio.run(ad.call("q", {"id": "n", "model": {"id": "deepseek-api"}}, Path(".")))
    assert res.ok and res.tokens == {"input": 40, "output": 3, "cached": 8}
