"""에이전트별 API 비용 시험의 공용 재료 - 지어낸 레지스트리 · 로스터와 run 기록 만들기 (`test_usage_api_cost.py` · `test_db_usage_api_cost.py`).

모델 이름은 지어낸 것이고(`acme-*`) 단가표는 `pricing.py` 가 읽는 모양 그대로 시험이 쥔다. 모든 호출 기록에 일부러 큰 저장 비용(`cost_usd: 999`)과 하네스 보고값
(`reported_cost_usd: 888`)을 심어 둔다 - 어느 경로로든 합계에 새면 숫자가 한눈에 틀어진다. 기준일은 `snapshot(today=…)` 로 못 박는다(시계를 읽지 않는다).
"""
from __future__ import annotations

import json
from datetime import date, timedelta, timezone
from pathlib import Path

from backend import roster, storage, usage_api_cost, usage_ledger

TODAY = date(2026, 10, 21)                      # 수요일
KST = timezone(timedelta(hours=9))
RATES = {"input_per_mtok": 2.0, "cached_input_per_mtok": 0.5, "output_per_mtok": 10.0}
BIG = {"input_per_mtok": 8.0, "cached_input_per_mtok": 2.0, "output_per_mtok": 40.0}
PEAK = {"multiplier": 2.0, "utc_windows": [["01:00", "04:00"]], "weekdays": [0, 1, 2, 3, 4]}
#: 긴 프롬프트 구간 - 요청 하나의 프롬프트가 20만 이상이면 그 요청 전체가 이 단가다(`pricing.requests_of`). 맨 위 단가는 RATES 다
TIER = {"prompt_tokens_at_least": 200_000, "input_per_mtok": 4.0, "cached_input_per_mtok": 1.0, "output_per_mtok": 20.0}


def api_row(mid: str, **extra) -> dict:
    """종량 API 행 - 카탈로그가 채운 단가표(`catalog: True`)라서 목록에 없는 서브모델은 단가가 없다."""
    return {"id": mid, "interface": "api", "api": {"model": f"{mid}-base"},
            "pricing": {"currency": "USD", "catalog": True, **RATES, "submodels": {"big": BIG}, **extra},
            "catalog": {"auth_type": "api_key", "metered": True, "endpoint_unverified": []}}


MODELS = [
    api_row("acme-api"),
    api_row("peak-api", peak=PEAK),
    {"id": "noprice-api", "interface": "api", "api": {"model": "np"}, "pricing": None,
     "catalog": {"auth_type": "api_key", "metered": True, "endpoint_unverified": []}},
    {"id": "seat-cli", "interface": "cli", "pricing": None,
     "catalog": {"auth_type": "subscription", "metered": False, "endpoint_unverified": []}},
    {"id": "local-llm", "interface": "api", "api": {"model": "l"}, "pricing": None,
     "catalog": {"auth_type": "none", "metered": False, "endpoint_unverified": []}},
    {"id": "legacy-cli", "interface": "cli", "pricing": None},       # 카탈로그가 모르는 옛 행 - 종량이라는 증거가 없다
    api_row("tier-api", tiers=[TIER]),                                # 긴 프롬프트 구간이 있는 모델 - 여러 요청을 합친 호출은 요청별 내역으로 센다
]
AGENTS = [{"id": "alpha", "name": "Alpha", "engine": {"model_id": "acme-api"}},
          {"id": "beta", "name": "Beta", "engine": {"model_id": "acme-api"}},          # alpha 와 모델을 나눠 쓴다
          {"id": "gamma", "name": "Gamma", "engine": {"model_id": "peak-api"}},        # 이 모델은 gamma 만 쓴다
          {"id": "seat", "name": "Seat", "engine": {"model_id": "seat-cli"}}]


def usd(total_in: int, out: int, *, cached: int = 0, rates: dict = RATES, mult: float = 1.0) -> float:
    """기대값 - `pricing` 을 부르지 않고 손으로 센다(캐시분은 입력의 부분집합)."""
    fresh = total_in - cached
    return round((fresh * rates["input_per_mtok"] + cached * rates["cached_input_per_mtok"] + out * rates["output_per_mtok"]) / 1e6 * mult, 6)


def call(model: str, agent: str | None, tokens: dict, *, sub: str | None = None, **extra) -> dict:
    return {"node": "n", "iteration": 1, "agent_id": agent, "model": model, "submodel": sub, "status": "ok", "tokens": tokens,
            "cost_usd": 999.0, "reported_cost_usd": 888.0, "seconds": 2.0, **extra}


def tk(inp: int, out: int, cached: int = 0) -> dict:
    return {"input": inp, "output": out, "total": inp + out, "cached": cached, "requests": 1}


def write_run(root: Path, run_id: str, ts: str, calls: list[dict], **doc) -> Path:
    path = root / "runs" / ts[:10] / f"run_{run_id}" / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"run_id": run_id, "timestamp": ts, "call_executions": calls, **doc}), encoding="utf-8")
    return path


def make_world(tmp_path: Path, monkeypatch) -> Path:
    """임시 run 폴더 + 지어낸 레지스트리 · 로스터. DB 는 봉인된 채(파일 모드)다."""
    monkeypatch.delenv("NABLA_USAGE_HISTORY_ROOT", raising=False)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(usage_ledger, "_cache", {})
    monkeypatch.setattr(storage, "read_model_rows", lambda: [dict(r) for r in MODELS])
    monkeypatch.setattr(roster, "list_agents", lambda: [dict(a) for a in AGENTS])
    monkeypatch.setattr(roster, "get_agent", lambda agent: next((dict(a) for a in AGENTS if a["id"] == agent), None))
    return tmp_path


def snap(period: str = "all", **kw) -> dict:
    return usage_api_cost.snapshot(period, today=TODAY, local_tz=KST, **kw)


def agent_of(out: dict, ident: str | None) -> dict:
    return next(a for a in out["agents"] if a["id"] == ident)


def model_of(agent: dict, model: str, sub: str | None = None) -> dict:
    return next(m for m in agent["models"] if m["model"] == model and m["submodel"] == sub)


def corpus(world: Path) -> None:
    """파일 모드 코퍼스 - 측정 · 캐시 · 서브모델 · 피크 · 추정 · 합계만 · 비어 있음 · 구독 · 레지스트리 밖 · mock · human · 어시스턴트 · 미귀속."""
    write_run(world, "a", f"{TODAY}T12:00:00", [
        call("acme-api", "alpha", tk(1_000_000, 100_000, cached=400_000)), call("acme-api", "alpha", tk(10, 5), sub="big"),
        call("acme-api", "alpha", {"total": 99}), call("acme-api", "alpha", {}),
        call("acme-api", "beta", {}, prompt_composed="q" * 33, output_raw="r" * 17),
        call("acme-api", "beta", {"input": 8, "output": 2, "total": 10}, tokens_estimated=True),
        call("noprice-api", "beta", tk(7, 7)), call("retired-model", "beta", tk(7, 7)),
        call("seat-cli", "seat", tk(100, 100)), call("human", "alpha", {})], platform_agent="nabla")
    write_run(world, "b", "2026-10-21T10:30:00", [call("peak-api", "gamma", tk(2_000_000, 300_000))])
    write_run(world, "c", f"{TODAY - timedelta(days=10)}T09:00:00", [call("peak-api", None, tk(5, 5)), call("acme-api", None, tk(5, 5))])
    write_run(world, "m", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(9_000_000, 9))], mock_run=True)
