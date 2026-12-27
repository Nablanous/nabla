"""`/api/usage` 의 Antigravity 토큰 표시 — 품질·범위 표지가 수치의 뜻과 맞는가(감사 S-19).

Antigravity 의 `tokens_today` 는 계정 관측치가 아니라 **Nabla 가 돌린 run 의 합**으로 덮어쓴다. 예전엔
(1) 토큰을 모르는 호출(`unknown_calls`)이 섞여 합계가 하한인데도 추정 호출이 0 이면 `measured` 로 표시했고,
(2) 범위는 언제나 `shared_provider_account` 였다.
"""
from __future__ import annotations

import pytest

from backend import roster, usage_ledger


def _today(**over) -> dict:
    t = usage_ledger.empty()
    t.update({"calls": 3, "measured_calls": 2, "tokens_in": 100, "tokens_out": 20, "tokens_total": 120, **over})
    return t


@pytest.fixture
def snap(unsealed_usage_snapshot, monkeypatch):
    usage = unsealed_usage_snapshot
    for fn in ("claude_usage", "codex_usage", "kimi_usage", "grok_usage", "antigravity_usage"):
        monkeypatch.setattr(usage, fn, lambda force=False: {"status": "ok", "windows": [], "as_of": None})
    usage._cache.clear()
    monkeypatch.setattr(roster, "list_agents", lambda: [
        {"id": "agy", "name": "agy", "runtime": "cli", "engine": {"model_id": "antigravity"}}])
    monkeypatch.setattr(usage, "_catalog", lambda: {"antigravity": {"id": "antigravity", "interface": "cli",
                                                                    "command": "agy"}})

    def run(today: dict) -> dict:
        monkeypatch.setattr(usage_ledger, "aggregate", lambda agents: {
            "by_agent": {}, "by_model": {"antigravity": {"today": today}}, "days": []})
        usage._cache.clear()
        return usage.snapshot()

    yield run
    usage._cache.clear()


def test_unknown_calls_make_the_total_a_lower_bound(snap):
    out = snap(_today(unknown_calls=1))
    agy = out["providers"]["antigravity"]
    assert agy["tokens_today"]["total"] == 120
    assert agy["token_quality"] == "estimated"          # 예전: measured
    row = next(r for r in out["agents"] if r["id"] == "agy")
    assert row["observed"]["quality"] == "estimated"


def test_fully_measured_runs_stay_measured_and_are_scoped_to_nabla_runs(snap):
    out = snap(_today(measured_calls=3))
    agy = out["providers"]["antigravity"]
    assert agy["token_quality"] == "measured" and agy["tokens_scope"] == "nabla_runs"
    row = next(r for r in out["agents"] if r["id"] == "agy")
    assert row["observed"]["scope"] == "nabla_runs"     # 예전: 언제나 shared_provider_account
