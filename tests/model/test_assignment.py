"""OR4 (#79 · D174): 결정론 배정 라우터 및 경로 정책 (`backend/assignment.py`) 단위 테스트."""
from __future__ import annotations

import copy
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend import assignment, model_tasks, profile_sources
from backend import outcomes as outcomes_mod


def _make_profile(
    agent_id: str,
    *,
    name: str | None = None,
    vendor: str = "anthropic",
    available: bool = True,
    enabled: bool = True,
    login: bool | None = True,
    headless: bool = True,
    stream: bool = True,
    resume: bool = True,
    structured_output: bool = True,
    mcp: bool = False,
    long_running: bool = False,
    sub_models: list[dict[str, Any]] | None = None,
    cap_state: str = "ok",
    cap_headroom: float | None = 80.0,
    cap_resets_at: str | None = None,
    cap_why: str = "window_pct",
    pool_group: int | None = 1,
    tok_s: float | None = 60.0,
    ttft_s: float | None = 0.8,
    billing_mode: str = "subscription",
    input_per_mtok: float | None = None,
    output_per_mtok: float | None = None,
    registry_scores: dict[str, Any] | None = None,
    sources_entries: dict[str, Any] | None = None,
    outcomes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if sub_models is None:
        sub_models = [
            {
                "id": "claude-opus-4-6",
                "label": "Claude Opus 4.6",
                "enabled": True,
                "available": True,
                "default_effort": "high",
                "allowed_efforts": ["low", "medium", "high"],
                "context_window": 200_000,
            }
        ]
    return {
        "schema": 1,
        "id": agent_id,
        "base": {
            "id": agent_id,
            "name": name or agent_id,
            "kind": "cli",
            "vendor": vendor,
            "runtime": "cli",
            "enabled": enabled,
        },
        "status": {
            "available": available,
            "login": login,
            "probe_ok": True,
            "why": "ok" if available else "offline",
        },
        "models": {
            "default_sub_model": sub_models[0]["id"] if sub_models else None,
            "sub_models": sub_models,
        },
        "capacity": {
            "state": cap_state,
            "headroom_pct": cap_headroom,
            "resets_at": cap_resets_at,
            "why": cap_why,
            "pool_group": pool_group,
        },
        "speed": {
            "tok_s": tok_s,
            "ttft_s": ttft_s,
            "source": "aa",
        },
        "cost": {
            "billing_mode": billing_mode,
            "currency": "USD",
            "input_per_mtok": input_per_mtok,
            "output_per_mtok": output_per_mtok,
        },
        "benchmarks": {
            "registry": registry_scores
            or {
                "intelligence": 60.0,
                "coding": 82.0,
                "math": 78.0,
                "reasoning": 84.0,
                "tool_use": 80.0,
                "context_tokens": 200_000,
                " domains": {},
            },
            "sources": sources_entries or {},
        },
        "capabilities": {
            "headless": headless,
            "stream": stream,
            "resume": resume,
            "structured_output": structured_output,
            "mcp": mcp,
            "long_running": long_running,
            "permission": "enforced",
        },
        "outcomes": outcomes
        or {
            "window_days": 30,
            "runs_total": 5,
            "runs_completed": 5,
            "runs_failed": 0,
            "pass_rate": 1.0,
            "eval_count": 2,
            "eval_mean": 92.5,
            "last_probe_ok": True,
        },
    }


def _snapshot_of(*profiles: dict[str, Any], rev: str = "rev_test_1234") -> dict[str, Any]:
    return {
        "schema": 1,
        "rev": rev,
        "generated_at": "2026-10-15T12:00:00+00:00",
        "profiles": list(profiles),
    }


# ---------------------------------------------------------------------------
# 1. Task-kind public benchmark ranking & source permission gates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("task_kind", list(model_tasks.TASKS))
def test_ranks_all_11_task_kinds_by_public_benchmark(task_kind: str):
    """Caller supplies any of the 11 task_kinds; router ranks eligible candidates by that task_kind's public benchmark."""
    low_agent = _make_profile(
        "agent-low",
        vendor="openai",
        sub_models=[{"id": "gpt-low", "enabled": True, "available": True, "allowed_efforts": ["medium"]}],
        registry_scores={
            "intelligence": 45.0,
            "coding": 50.0,
            "math": 48.0,
            "reasoning": 49.0,
            "tool_use": 47.0,
            "context_tokens": 128_000,
            "domains": {task_kind: 51.0},
        },
    )
    high_agent = _make_profile(
        "agent-high",
        vendor="anthropic",
        sub_models=[{"id": "claude-high", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={
            "intelligence": 68.0,
            "coding": 91.0,
            "math": 89.0,
            "reasoning": 92.0,
            "tool_use": 90.0,
            "context_tokens": 1_000_000,
            "domains": {task_kind: 94.0},
        },
    )
    snap = _snapshot_of(low_agent, high_agent)
    res = assignment.recommend_route(task_kind=task_kind, snapshot=snap)

    assert res["ok"] is True
    assert res["action"] == "route"
    assert res["task_kind"] == task_kind
    assert res["choice"]["agent_id"] == "agent-high"
    assert res["choice"]["model_id"] == "claude-high"
    assert res["choice"]["benchmark"]["score"] > res["candidates"][1]["benchmark"]["score"]


def test_models_of_one_agent_without_scores_keep_the_order_their_row_lists():
    """근거가 같은 모델끼리는 이름순이 아니라 행의 차례다 - 이름이 앞서는 새 모델이 행의 첫 모델을 밀어내지 않는다."""
    names = ["model-3:14b", "model-3:4b", "model-3.5:1b", "model-4:35b"]
    assert sorted(names)[0] != names[0]
    profile = {
        "agent_id": "local-helper",
        "status": {"enabled": True, "installed": True, "signed_in": "yes", "available": True},
        "base": {"runtime": "openai_compat", "transport": "headless"},
        "capacity": {"state": "normal", "pool_group": 1},
        "models": [{"model": "local-row", "submodel": name, "efforts": [], "default_effort": None, "billing": "free"} for name in names],
    }
    res = assignment.recommend_route(task_kind="coding", snapshot={"profiles": [profile]}, persist_cache=False)
    assert [c["submodel"] for c in res["candidates"]] == names
    assert res["choice"]["submodel"] == names[0]


def test_agent_audience_uses_only_permitted_public_sources_not_aa_or_openrouter():
    """On the agent path, Epoch/Arena/Registry are permitted, while AA and OpenRouter are never used to rank."""
    # Agent A has a huge AA score (99) but modest Epoch score (72).
    # Agent B has a higher Epoch score (88) and no AA score.
    agent_a = _make_profile(
        "agent-aa-only",
        vendor="openai",
        sub_models=[{"id": "model-a", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={"intelligence": 50.0, "coding": 60.0},
        sources_entries={
            "aa": {"entries": {"model-a": {"coding": 99.0, "intelligence": 99.0}}},
            "epoch": {"entries": {"model-a": {"eci": 135.0, "swe_bench_verified": 72.0}}},
        },
    )
    agent_b = _make_profile(
        "agent-epoch-leader",
        vendor="anthropic",
        sub_models=[{"id": "model-b", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={"intelligence": 50.0, "coding": 60.0},
        sources_entries={
            "epoch": {"entries": {"model-b": {"eci": 148.0, "swe_bench_verified": 88.0}}},
        },
    )
    snap = _snapshot_of(agent_a, agent_b)

    res_agent = assignment.recommend_route(task_kind="coding", audience="agent", snapshot=snap)
    assert res_agent["choice"]["agent_id"] == "agent-epoch-leader"
    assert res_agent["choice"]["benchmark"]["source"] == "epoch"
    for cand in res_agent["candidates"]:
        assert cand["benchmark"]["source"] in {"epoch", "arena", "registry"}


def test_owner_audience_permits_aa_in_dev_checkout_and_blocks_in_installed_build(monkeypatch):
    """Owner audience can use AA in dev checkout (!NABLA_SEED_DIR), but blocks AA when NABLA_SEED_DIR is set."""
    agent_aa = _make_profile(
        "agent-aa",
        vendor="openai",
        sub_models=[{"id": "model-aa", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={"intelligence": 50.0, "coding": 60.0},
        sources_entries={
            "aa": {"entries": {"model-aa": {"coding": 97.0, "intelligence": 95.0}}},
            "epoch": {"entries": {"model-aa": {"swe_bench_verified": 70.0}}},
        },
    )
    agent_epoch = _make_profile(
        "agent-epoch",
        vendor="anthropic",
        sub_models=[{"id": "model-epoch", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={"intelligence": 50.0, "coding": 60.0},
        sources_entries={
            "epoch": {"entries": {"model-epoch": {"swe_bench_verified": 85.0}}},
        },
    )
    snap = _snapshot_of(agent_aa, agent_epoch)

    # Dev checkout (NABLA_SEED_DIR unset): owner audience may consult AA
    monkeypatch.delenv("NABLA_SEED_DIR", raising=False)
    res_owner_dev = assignment.recommend_route(task_kind="coding", audience="owner", snapshot=snap)
    assert res_owner_dev["choice"]["agent_id"] == "agent-aa"
    assert res_owner_dev["choice"]["benchmark"]["source"] == "aa"

    # Installed build (NABLA_SEED_DIR set): AA is blocked even for owner audience
    monkeypatch.setenv("NABLA_SEED_DIR", "C:/FakeSeedDir")
    assert profile_sources.is_installed_build() is True
    res_owner_built = assignment.recommend_route(task_kind="coding", audience="owner", snapshot=snap)
    assert res_owner_built["choice"]["agent_id"] == "agent-epoch"
    assert res_owner_built["choice"]["benchmark"]["source"] == "epoch"


# ---------------------------------------------------------------------------
# 2. User preference re-ranking within top tolerance band
# ---------------------------------------------------------------------------


def test_user_preference_reranks_within_top_tolerance_band_only():
    """Preference (`quality` | `usage_headroom` | `cost` | `speed`) re-ranks within top tolerance band;
    out-of-band candidates never leapfrog top-band candidates."""
    # Top score = 90.0. With tolerance = 0.90, top band threshold is 81.0.
    # - cand_quality: score 90.0, headroom 25%, metered $15/$75, speed 30 tok/s
    # - cand_headroom: score 85.0 (in top band >= 81), headroom 95%, metered $10/$50, speed 45 tok/s
    # - cand_cost: score 83.0 (in top band >= 81), headroom 50%, subscription ($0 marginal), speed 40 tok/s
    # - cand_speed: score 82.0 (in top band >= 81), headroom 40%, metered $5/$25, speed 140 tok/s
    # - cand_out_of_band: score 70.0 (< 81, outside top band), headroom 100%, free/subscription, speed 300 tok/s
    cand_quality = _make_profile(
        "cand-quality",
        vendor="anthropic",
        cap_headroom=25.0,
        billing_mode="api",
        input_per_mtok=15.0,
        output_per_mtok=75.0,
        tok_s=30.0,
        ttft_s=1.5,
        registry_scores={"coding": 90.0, "intelligence": 90.0},
    )
    cand_headroom = _make_profile(
        "cand-headroom",
        vendor="openai",
        cap_headroom=95.0,
        billing_mode="api",
        input_per_mtok=10.0,
        output_per_mtok=50.0,
        tok_s=45.0,
        ttft_s=1.0,
        registry_scores={"coding": 85.0, "intelligence": 85.0},
    )
    cand_cost = _make_profile(
        "cand-cost",
        vendor="google",
        cap_headroom=50.0,
        billing_mode="subscription",
        input_per_mtok=None,
        output_per_mtok=None,
        tok_s=40.0,
        ttft_s=1.1,
        registry_scores={"coding": 83.0, "intelligence": 83.0},
    )
    cand_speed = _make_profile(
        "cand-speed",
        vendor="xai",
        cap_headroom=40.0,
        billing_mode="api",
        input_per_mtok=5.0,
        output_per_mtok=25.0,
        tok_s=140.0,
        ttft_s=0.3,
        registry_scores={"coding": 82.0, "intelligence": 82.0},
    )
    cand_out_of_band = _make_profile(
        "cand-out-of-band",
        vendor="deepseek",
        cap_headroom=100.0,
        billing_mode="subscription",
        tok_s=300.0,
        ttft_s=0.1,
        registry_scores={"coding": 70.0, "intelligence": 70.0},
    )
    snap = _snapshot_of(cand_quality, cand_headroom, cand_cost, cand_speed, cand_out_of_band)
    pol = {**assignment.DEFAULT_POLICY, "tolerance": 0.90}

    r_qual = assignment.recommend_route(task_kind="coding", prefer="quality", policy=pol, snapshot=snap)
    assert r_qual["choice"]["agent_id"] == "cand-quality"

    r_head = assignment.recommend_route(task_kind="coding", prefer="usage_headroom", policy=pol, snapshot=snap)
    assert r_head["choice"]["agent_id"] == "cand-headroom"

    r_cost = assignment.recommend_route(task_kind="coding", prefer="cost", policy=pol, snapshot=snap)
    assert r_cost["choice"]["agent_id"] == "cand-cost"

    r_tok_sav = assignment.recommend_route(task_kind="coding", prefer="token_savings", policy=pol, snapshot=snap)
    assert r_tok_sav["choice"]["agent_id"] == "cand-cost"

    r_speed = assignment.recommend_route(task_kind="coding", prefer="speed", policy=pol, snapshot=snap)
    assert r_speed["choice"]["agent_id"] == "cand-speed"

    # Out-of-band candidate is always ranked last (index 4), never leapfrogging top-band candidates
    for res in (r_qual, r_head, r_cost, r_speed):
        assert res["candidates"][-1]["agent_id"] == "cand-out-of-band"
        assert res["candidates"][-1]["in_top_band"] is False
        assert res["choice"]["in_top_band"] is True


def test_default_preference_from_route_policy_json_and_per_call_override():
    """Default preference is read from config/route_policy.json and can be overridden per call."""
    cand_q = _make_profile(
        "cand-q",
        vendor="anthropic",
        cap_headroom=20.0,
        tok_s=40.0,
        registry_scores={"coding": 90.0},
    )
    cand_s = _make_profile(
        "cand-s",
        vendor="openai",
        cap_headroom=90.0,
        tok_s=150.0,
        registry_scores={"coding": 86.0},
    )
    snap = _snapshot_of(cand_q, cand_s)

    assignment.save_policy({"default_preference": "speed", "tolerance": 0.90})
    res_default = assignment.recommend_route(task_kind="coding", snapshot=snap)
    assert res_default["prefer"] == "speed"
    assert res_default["choice"]["agent_id"] == "cand-s"

    res_override = assignment.recommend_route(task_kind="coding", prefer="quality", snapshot=snap)
    assert res_override["prefer"] == "quality"
    assert res_override["choice"]["agent_id"] == "cand-q"


# ---------------------------------------------------------------------------
# 3. Usage limit exclusion & wait_for_reset exception
# ---------------------------------------------------------------------------


def test_exhausted_account_excluded_when_reset_not_soon():
    """Accounts at usage limit are excluded when reset is far in the future (> max_wait_minutes)."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    far_reset = (now + timedelta(minutes=120)).isoformat()

    exhausted_top = _make_profile(
        "claude-top",
        vendor="anthropic",
        cap_state="exhausted",
        cap_headroom=0.0,
        cap_resets_at=far_reset,
        cap_why="usage_limited",
        registry_scores={"coding": 95.0},
    )
    healthy_second = _make_profile(
        "codex-second",
        vendor="openai",
        cap_state="ok",
        cap_headroom=75.0,
        registry_scores={"coding": 84.0},
    )
    snap = _snapshot_of(exhausted_top, healthy_second)

    res = assignment.recommend_route(
        task_kind="coding",
        other_work_blocked=False,
        snapshot=snap,
        now=now,
    )
    assert res["ok"] is True
    assert res["action"] == "route"
    assert res["wait_for_reset"] is None
    assert res["choice"]["agent_id"] == "codex-second"
    assert any(
        ex["agent_id"] == "claude-top" and ex["reason"] == "exhausted"
        for ex in res["excluded"]
    )


def test_wait_for_reset_recommended_when_top_model_resets_soon_and_other_work_not_blocked():
    """If top-ranked model is exhausted, resets_at <= max_wait_minutes, AND other_work_blocked=False,
    recommend wait_for_reset instead of switching to a lower-ranked model."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    soon_reset = (now + timedelta(minutes=12)).isoformat()

    exhausted_top = _make_profile(
        "claude-top",
        vendor="anthropic",
        cap_state="exhausted",
        cap_headroom=0.0,
        cap_resets_at=soon_reset,
        cap_why="usage_limited",
        registry_scores={"coding": 95.0},
    )
    healthy_lower = _make_profile(
        "codex-lower",
        vendor="openai",
        cap_state="ok",
        cap_headroom=80.0,
        registry_scores={"coding": 82.0},
    )
    snap = _snapshot_of(exhausted_top, healthy_lower)

    res = assignment.recommend_route(
        task_kind="coding",
        other_work_blocked=False,
        snapshot=snap,
        now=now,
    )
    assert res["ok"] is True
    assert res["action"] == "wait_for_reset"
    assert res["wait_for_reset"] is not None
    assert res["wait_for_reset"]["recommended"] is True
    assert res["wait_for_reset"]["agent_id"] == "claude-top"
    assert res["wait_for_reset"]["wait_seconds"] == 12 * 60
    assert res["wait_for_reset"]["resets_at"] == soon_reset
    # Fallback choice is still populated for callers that inspect fallback
    assert res["choice"]["agent_id"] == "codex-lower"


def test_wait_for_reset_not_used_when_other_work_is_blocked():
    """When other_work_blocked=True, router does NOT recommend waiting even if reset is 5 minutes away."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    soon_reset = (now + timedelta(minutes=5)).isoformat()

    exhausted_top = _make_profile(
        "claude-top",
        vendor="anthropic",
        cap_state="exhausted",
        cap_headroom=0.0,
        cap_resets_at=soon_reset,
        cap_why="usage_limited",
        registry_scores={"coding": 95.0},
    )
    healthy_lower = _make_profile(
        "codex-lower",
        vendor="openai",
        cap_state="ok",
        cap_headroom=80.0,
        registry_scores={"coding": 82.0},
    )
    snap = _snapshot_of(exhausted_top, healthy_lower)

    res = assignment.recommend_route(
        task_kind="coding",
        other_work_blocked=True,
        snapshot=snap,
        now=now,
    )
    assert res["ok"] is True
    assert res["action"] == "route"
    assert res["wait_for_reset"] is None
    assert res["choice"]["agent_id"] == "codex-lower"


# ---------------------------------------------------------------------------
# 4. Explicit account pairing in config/route_policy.json
# ---------------------------------------------------------------------------


def test_explicit_account_pairing_switches_only_between_paired_accounts():
    """Automatic account switching only happens between accounts explicitly paired in config/route_policy.json."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    far_reset = (now + timedelta(hours=3)).isoformat()

    claude_main = _make_profile(
        "claude",
        vendor="anthropic",
        cap_state="exhausted",
        cap_headroom=0.0,
        cap_resets_at=far_reset,
        pool_group=1,
        registry_scores={"coding": 94.0},
    )
    claude_paired = _make_profile(
        "claude-work",
        vendor="anthropic",
        cap_state="ok",
        cap_headroom=85.0,
        pool_group=1,
        registry_scores={"coding": 94.0},
    )
    codex_other = _make_profile(
        "codex",
        vendor="openai",
        cap_state="ok",
        cap_headroom=70.0,
        pool_group=2,
        registry_scores={"coding": 85.0},
    )
    snap = _snapshot_of(claude_main, claude_paired, codex_other)

    # Case A: NOT paired in route_policy.json -> claude-work is rejected as unpaired_account!
    pol_unpaired = {**assignment.DEFAULT_POLICY, "account_pairs": []}
    res_unpaired = assignment.recommend_route(
        task_kind="coding",
        policy=pol_unpaired,
        snapshot=snap,
        now=now,
    )
    assert res_unpaired["action"] == "route"
    assert res_unpaired["choice"]["agent_id"] == "codex"
    assert any(
        ex["agent_id"] == "claude-work" and ex["reason"] == "unpaired_account"
        for ex in res_unpaired["excluded"]
    )

    # Case B: Explicitly paired in route_policy.json -> automatically switches to claude-work!
    pol_paired = {**assignment.DEFAULT_POLICY, "account_pairs": [["claude", "claude-work"]]}
    res_paired = assignment.recommend_route(
        task_kind="coding",
        policy=pol_paired,
        snapshot=snap,
        now=now,
    )
    assert res_paired["action"] == "route"
    assert res_paired["choice"]["agent_id"] == "claude-work"
    assert res_paired["choice"]["account_id"] == "claude-work"
    assert res_paired["choice"]["account_switched"] is True
    assert res_paired["choice"]["switched_from_account"] == "claude"


def test_account_candidates_kwarg_also_enforces_explicit_pairing():
    """Synthesized account_candidates for a single agent only switch if explicitly paired in policy."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    far_reset = (now + timedelta(hours=4)).isoformat()

    claude_main = _make_profile(
        "claude",
        vendor="anthropic",
        cap_state="exhausted",
        cap_headroom=0.0,
        cap_resets_at=far_reset,
        registry_scores={"coding": 94.0},
    )
    codex_backup = _make_profile(
        "codex",
        vendor="openai",
        cap_state="ok",
        cap_headroom=80.0,
        registry_scores={"coding": 82.0},
    )
    snap = _snapshot_of(claude_main, codex_backup)
    extra_accounts = {
        "claude": [
            {"account_id": "claude-acct-2", "state": "ok", "headroom_pct": 90.0},
            {"account_id": "claude-unpaired", "state": "ok", "headroom_pct": 95.0},
        ]
    }

    pol = {**assignment.DEFAULT_POLICY, "account_pairs": [["claude", "claude-acct-2"]]}
    res = assignment.recommend_route(
        task_kind="coding",
        policy=pol,
        snapshot=snap,
        account_candidates=extra_accounts,
        now=now,
    )
    assert res["choice"]["agent_id"] == "claude"
    assert res["choice"]["account_id"] == "claude-acct-2"
    assert res["choice"]["account_switched"] is True
    assert res["choice"]["switched_from_account"] == "claude"
    assert any(
        ex.get("account_id") == "claude-unpaired" and ex["reason"] == "unpaired_account"
        for ex in res["excluded"]
    )


# ---------------------------------------------------------------------------
# 5. Outcomes recorded as evidence only (do not override benchmark ranking)
# ---------------------------------------------------------------------------


def test_outcomes_attached_as_evidence_without_overriding_public_benchmark():
    """Outcomes (#77) are shown on choice and candidates as evidence, never overriding benchmark ranking."""
    high_bench_low_outcomes = _make_profile(
        "high-bench",
        vendor="anthropic",
        registry_scores={"coding": 93.0},
        outcomes={
            "window_days": 30,
            "runs_total": 10,
            "runs_completed": 4,
            "runs_failed": 6,
            "pass_rate": 0.4,
            "eval_count": 3,
            "eval_mean": 55.0,
            "last_probe_ok": True,
        },
    )
    low_bench_perfect_outcomes = _make_profile(
        "low-bench",
        vendor="openai",
        registry_scores={"coding": 75.0},
        outcomes={
            "window_days": 30,
            "runs_total": 50,
            "runs_completed": 50,
            "runs_failed": 0,
            "pass_rate": 1.0,
            "eval_count": 20,
            "eval_mean": 99.0,
            "last_probe_ok": True,
        },
    )
    snap = _snapshot_of(high_bench_low_outcomes, low_bench_perfect_outcomes)
    res = assignment.recommend_route(task_kind="coding", snapshot=snap)

    assert res["choice"]["agent_id"] == "high-bench"
    assert res["choice"]["evidence"]["overrode_ranking"] is False
    assert res["choice"]["outcomes"]["runs_completed"] == 4
    assert res["choice"]["outcomes"]["pass_rate"] == 0.4
    assert res["candidates"][1]["agent_id"] == "low-bench"
    assert res["candidates"][1]["outcomes"]["pass_rate"] == 1.0
    assert res["candidates"][1]["evidence"]["overrode_ranking"] is False


# ---------------------------------------------------------------------------
# 6. One-call API, modes, deterministic route_id & route cache
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["single", "max", "swarm", "workflow", "team"])
def test_one_call_modes_and_route_cache(mode: str):
    """recommend_route supports single/max/swarm/workflow/team modes and caches route_id for get_cached_route."""
    p1 = _make_profile("claude", vendor="anthropic", registry_scores={"coding": 92.0, "verification": 90.0})
    p2 = _make_profile("codex", vendor="openai", registry_scores={"coding": 89.0, "verification": 91.0})
    p3 = _make_profile("gemini", vendor="google", registry_scores={"coding": 86.0, "research": 93.0})
    snap = _snapshot_of(p1, p2, p3)

    res = assignment.recommend_route(
        task="Implement and verify router",
        task_kind="coding",
        mode=mode,
        fanout=2,
        roles=["planner", "implementer", "reviewer"] if mode in {"workflow", "team"} else None,
        snapshot=snap,
    )
    assert res["ok"] is True
    assert res["mode"] == mode
    assert res["route_id"].startswith("rte_")
    assert isinstance(res["plan"]["nodes"], list)
    assert len(res["plan"]["nodes"]) >= 1

    # Deterministic route_id for identical inputs & snapshot.rev
    res2 = assignment.recommend_route(
        task="Implement and verify router",
        task_kind="coding",
        mode=mode,
        fanout=2,
        roles=["planner", "implementer", "reviewer"] if mode in {"workflow", "team"} else None,
        snapshot=snap,
    )
    assert res2["route_id"] == res["route_id"]

    # get_cached_route retrieves from cache by route_id
    resolved = assignment.get_cached_route(res["route_id"])
    assert resolved["route_id"] == res["route_id"]
    assert resolved["choice"]["agent_id"] == res["choice"]["agent_id"]

    # the agent audience (MCP connections) gets the same route shape
    mcp_res = assignment.recommend_route(
        task_kind="coding",
        mode=mode,
        fanout=2,
        audience="agent",
        snapshot=snap,
    )
    assert mcp_res["ok"] is True
    assert mcp_res["audience"] == "agent"


def test_eligibility_hard_gates_needs_constraints_and_cache_ttl():
    """Disabled, not_signed_in, unavailable, cloud, metered, and Fable-restricted submodels are gated;
    needs/constraints filter candidates; route cache expires after TTL."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    p_disabled = _make_profile("disabled-ag", enabled=False, registry_scores={"coding": 99.0})
    p_logged_out = _make_profile("logged-out-ag", login=False, registry_scores={"coding": 98.0})
    p_fable = _make_profile(
        "fable-ag",
        sub_models=[{"id": "claude-fable-preview", "enabled": True, "available": True, "allowed_efforts": ["high"]}],
        registry_scores={"coding": 97.0},
    )
    p_slow = _make_profile("slow-ag", tok_s=15.0, structured_output=False, registry_scores={"coding": 91.0})
    p_fast = _make_profile("fast-ag", tok_s=120.0, structured_output=True, registry_scores={"coding": 88.0})

    snap = _snapshot_of(p_disabled, p_logged_out, p_fable, p_slow, p_fast)

    res = assignment.recommend_route(
        task_kind="coding",
        needs={"structured_output": True},
        constraints={"min_tps": 50.0},
        snapshot=snap,
        now=now,
    )
    assert res["choice"]["agent_id"] == "fast-ag"
    reasons = {ex["agent_id"]: ex["reason"] for ex in res["excluded"]}
    assert reasons["disabled-ag"] == "disabled"
    assert reasons["logged-out-ag"] == "not_signed_in"
    assert reasons["fable-ag"] == "restricted_submodel"
    assert reasons["slow-ag"] == "missing_structured_output"

    # Route cache TTL check: valid before 15m, expired after 16m
    assert assignment.get_cached_route(res["route_id"], now=now + timedelta(minutes=10)) is not None
    assert assignment.get_cached_route(res["route_id"], now=now + timedelta(minutes=16)) is None


def test_a_new_route_clears_the_answers_that_ran_out():
    """답은 15분 동안만 쓰인다. 에이전트의 남은 한도가 바뀌면 같은 물음의 답도 새 파일이라, 지난 것을 치우지 않으면 묻는 만큼 끝없이 쌓였다(하나에 100 KB 남짓)."""
    folder = assignment.routes_cache_dir()

    def ask(rev):
        return assignment.recommend_route(task_kind="coding", snapshot=_snapshot_of(_make_profile("claude"), rev=rev))["route_id"]

    first, second = ask("rev_1"), ask("rev_2")
    assert first != second
    beside = folder / "notes.json"
    beside.write_text("{}", encoding="utf-8")
    past = time.time() - assignment.ROUTE_CACHE_TTL_SECONDS - 60
    for path in (folder / f"{first}.json", beside):
        os.utime(path, (past, past))
    third = ask("rev_3")
    assert {path.name for path in folder.iterdir()} == {f"{second}.json", f"{third}.json", "notes.json"}      # 아직 쓰이는 답과 남의 파일은 그대로다


def test_corrupt_route_policy_falls_back_to_default_with_warning():
    """Unreadable or invalid route_policy.json falls back to DEFAULT_POLICY with a warning and does not crash."""
    p = assignment.policy_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not valid json", encoding="utf-8")

    loaded = assignment.load_policy()
    assert loaded["default_preference"] == "quality"
    assert loaded["account_pairs"] == []
    assert isinstance(loaded["warning"], str) and "default policy" in loaded["warning"]


def test_route_id_distinguishes_eligibility_overrides_and_preserves_cache():
    """Different needs, constraints, allow_metered, and allow_cloud produce distinct route_ids
    and do not overwrite each other's cached route on disk."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    p_top_plain = _make_profile(
        "top-plain",
        vendor="anthropic",
        structured_output=False,
        tok_s=30.0,
        registry_scores={"coding": 95.0},
    )
    p_structured_fast = _make_profile(
        "structured-fast",
        vendor="openai",
        structured_output=True,
        tok_s=120.0,
        registry_scores={"coding": 88.0},
    )
    p_metered_leader = _make_profile(
        "metered-leader",
        vendor="google",
        cap_state="metered",
        billing_mode="api",
        input_per_mtok=10.0,
        output_per_mtok=30.0,
        structured_output=True,
        tok_s=150.0,
        registry_scores={"coding": 99.0},
    )
    p_cloud_leader = _make_profile(
        "cloud-leader",
        vendor="xai",
        structured_output=True,
        tok_s=160.0,
        registry_scores={"coding": 99.5},
    )
    p_cloud_leader["base"]["runtime"] = "cloud"

    snap = _snapshot_of(p_top_plain, p_structured_fast, p_metered_leader, p_cloud_leader)

    r_default = assignment.recommend_route(task_kind="coding", snapshot=snap, now=now)
    r_needs = assignment.recommend_route(
        task_kind="coding",
        needs={"structured_output": True},
        snapshot=snap,
        now=now,
    )
    r_constraints = assignment.recommend_route(
        task_kind="coding",
        constraints={"min_tps": 100.0},
        snapshot=snap,
        now=now,
    )
    r_metered = assignment.recommend_route(
        task_kind="coding",
        allow_metered=True,
        snapshot=snap,
        now=now,
    )
    r_cloud = assignment.recommend_route(
        task_kind="coding",
        allow_cloud=True,
        snapshot=snap,
        now=now,
    )

    route_ids = [
        r_default["route_id"],
        r_needs["route_id"],
        r_constraints["route_id"],
        r_metered["route_id"],
        r_cloud["route_id"],
    ]
    assert len(set(route_ids)) == 5

    # None of the subsequent calls overwrote earlier cached routes
    assert assignment.get_cached_route(r_default["route_id"], now=now)["choice"]["agent_id"] == "top-plain"
    assert assignment.get_cached_route(r_needs["route_id"], now=now)["choice"]["agent_id"] == "structured-fast"
    assert assignment.get_cached_route(r_constraints["route_id"], now=now)["choice"]["agent_id"] == "structured-fast"
    assert assignment.get_cached_route(r_metered["route_id"], now=now)["choice"]["agent_id"] == "metered-leader"
    assert assignment.get_cached_route(r_cloud["route_id"], now=now)["choice"]["agent_id"] == "cloud-leader"


def test_review_of_prefers_different_maker_family_and_distinguishes_route_id():
    """`review_of` ranks candidates from a different model maker/family ahead of same-maker
    candidates (including aggregator CLIs serving the same maker) and changes `route_id`."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    p_codex = _make_profile(
        "codex",
        vendor="openai",
        sub_models=[{"id": "gpt-5.4", "default_effort": "xhigh", "allowed_efforts": ["high", "xhigh"]}],
        registry_scores={"coding": 96.0, "domains": {"review": 96.0}},
    )
    p_antigravity_claude = _make_profile(
        "antigravity",
        vendor="antigravity",
        sub_models=[{"id": "claude-opus-4-6", "default_effort": "high", "allowed_efforts": ["high"]}],
        registry_scores={"coding": 94.0, "domains": {"review": 94.0}},
    )
    p_claude = _make_profile(
        "claude",
        vendor="anthropic",
        sub_models=[{"id": "claude-opus-4-6", "default_effort": "high", "allowed_efforts": ["high"]}],
        registry_scores={"coding": 95.0, "domains": {"review": 95.0}},
    )
    snap = _snapshot_of(p_codex, p_antigravity_claude, p_claude)

    # Without review_of, codex wins by score (96.0)
    r_plain = assignment.recommend_route(task_kind="review", snapshot=snap, now=now)
    assert r_plain["choice"]["agent_id"] == "codex"

    # Reviewing codex (openai) picks claude (anthropic) over codex
    r_rev_codex = assignment.recommend_route(
        task_kind="review",
        review_of="codex",
        snapshot=snap,
        now=now,
    )
    assert r_rev_codex["choice"]["agent_id"] == "claude"
    assert r_rev_codex["choice"]["distinct_maker"] is True
    assert any("cross-family review of 'codex'" in w for w in r_rev_codex["why"])
    assert r_rev_codex["route_id"] != r_plain["route_id"]

    # Reviewing claude (anthropic) skips both claude and antigravity-served claude, picking codex (openai)
    r_rev_claude = assignment.recommend_route(
        task_kind="review",
        review_of="claude",
        snapshot=snap,
        now=now,
    )
    assert r_rev_claude["choice"]["agent_id"] == "codex"
    assert r_rev_claude["choice"]["distinct_maker"] is True
    assert r_rev_claude["route_id"] not in {r_plain["route_id"], r_rev_codex["route_id"]}


def test_max_cost_usd_and_max_seconds_filter_or_demote_and_forward_from_endpoints(monkeypatch):
    """`max_cost_usd` and `max_seconds` filter candidates exceeding caps, demote unmeasured/p90-overrun
    candidates behind verified within-cap candidates for the agent audience, and are forwarded by `post_route`."""
    from types import SimpleNamespace

    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

    p_expensive_slow = _make_profile(
        "expensive-slow",
        vendor="anthropic",
        sub_models=[{"id": "claude-opus-4-6", "default_effort": "high", "allowed_efforts": ["high"]}],
        registry_scores={"coding": 97.0},
    )
    p_expensive_slow["cost"]["observed"] = {"coding": {"median_usd_per_task": 0.90}}
    p_expensive_slow["speed"]["observed"] = {"coding": {"median_seconds": 55.0, "p90_seconds": 80.0}}

    p_unmeasured_p90_high = _make_profile(
        "p90-overrun",
        vendor="google",
        sub_models=[{"id": "gemini-3.1-pro", "default_effort": "high", "allowed_efforts": ["high"]}],
        registry_scores={"coding": 94.0},
    )
    p_unmeasured_p90_high["cost"]["observed"] = {}
    p_unmeasured_p90_high["Speed"] = {}
    p_unmeasured_p90_high["speed"]["observed"] = {"coding": {"median_seconds": 18.0, "p90_seconds": 45.0}}

    p_within_caps = _make_profile(
        "within-caps",
        vendor="openai",
        sub_models=[{"id": "gpt-5.4", "default_effort": "high", "allowed_efforts": ["high"]}],
        registry_scores={"coding": 91.0},
    )
    p_within_caps["cost"]["observed"] = {"coding": {"median_usd_per_task": 0.25}}
    p_within_caps["speed"]["observed"] = {"coding": {"median_seconds": 14.0, "p90_seconds": 22.0}}

    snap = _snapshot_of(p_expensive_slow, p_unmeasured_p90_high, p_within_caps)

    # 1. max_cost_usd=0.50 filters expensive-slow (0.90 > 0.50) and demotes unmeasured p90-overrun behind within-caps (0.25)
    r_cost = assignment.recommend_route(
        task_kind="coding",
        max_cost_usd=0.50,
        audience="agent",
        snapshot=snap,
        now=now,
    )
    assert r_cost["choice"]["agent_id"] == "within-caps"
    assert any(ex["agent_id"] == "expensive-slow" and ex["reason"] == "exceeds_max_cost_usd" for ex in r_cost["excluded"])

    # 2. max_seconds=30.0 filters expensive-slow (55s > 30s) and demotes p90-overrun (p90=45s > 30s) behind within-caps
    r_time = assignment.recommend_route(
        task_kind="coding",
        max_seconds=30.0,
        audience="agent",
        snapshot=snap,
        now=now,
    )
    assert r_time["choice"]["agent_id"] == "within-caps"
    assert any(ex["agent_id"] == "expensive-slow" and ex["reason"] == "exceeds_max_seconds" for ex in r_time["excluded"])
    assert r_time["route_id"] != r_cost["route_id"]

    # 3. post_route forwards review_of, max_cost_usd, and max_seconds
    captured: dict[str, Any] = {}
    orig_recommend = assignment.recommend_route

    def _spy_recommend(*args, **kwargs):
        captured.update(kwargs)
        return orig_recommend(*args, **kwargs, snapshot=snap, now=now)

    monkeypatch.setattr(assignment, "recommend_route", _spy_recommend)
    fake_req = SimpleNamespace(state=SimpleNamespace(nabla_auth={"kind": "token"}))
    out = assignment.post_route(
        fake_req,
        {
            "task_kind": "coding",
            "review_of": "expensive-slow",
            "max_cost_usd": 0.50,
            "max_seconds": 30.0,
        },
    )
    assert captured["review_of"] == "expensive-slow"
    assert captured["max_cost_usd"] == 0.50
    assert captured["max_seconds"] == 30.0
    assert out["choice"]["agent_id"] == "within-caps"


# ---------------------------------------------------------------------------
# 7. auto_pick — 모드 계획마다, 그 계획이 실제로 돌릴 칸의 근거 층으로 판정한다 (nebula N1a · PRD orchestration §4.2 단계 6)
# ---------------------------------------------------------------------------

#: 프로필의 집계(에이전트 × 과제 종류) — 순위의 근거(`basis`)를 세운다. 자동 선택은 이것을 읽지 않고 칸 문서(`_cells`)를 읽는다.
_MEASURED_CODING = {
    "by_task_kind": {
        "coding": {"n": 14, "state": "measured",
                   "first_review_clean": {"rate": 0.9, "n": 14, "low_95": 0.7, "high_95": 0.97}},
    },
}


def _cell(n: int = 14, *, boxes: tuple[str, ...] = ("first_review_clean", "failure_rate")) -> dict[str, Any]:
    """OR3 결과 지표 칸 하나(합성 값 — 실제 측정이 아니다). 표본이 하한(`MEASURED_MIN_N`) 이상일 때만 비율 상자가 정책이 쓸 만큼 선다."""
    doc: dict[str, Any] = {"n_executions": n}
    if "first_review_clean" in boxes:
        doc["first_review_clean"] = {"rate": 0.9, "lower": 0.7, "upper": 0.97, "n": n, "passes": int(n * 0.9), "layer": "run"}
    if "failure_rate" in boxes:
        doc["failure_rate"] = {"rate": 0.05, "lower": 0.01, "upper": 0.2, "n": n, "failures": 1}
    return doc


def _cells(agent_id: str, *, effort: str = "high", submodel: str | None = "claude-opus-4-6", model: str | None = None,
           n: int = 14, **kw: Any) -> dict[str, Any]:
    """그 칸 하나만 든 OR3 `cells` 묶음 — 칸 열쇠는 `_make_profile` 의 후보가 싣는 (에이전트 · 모델 · 서브모델 · 강도 · 과제 종류) 그대로다
    (모델은 에이전트 id, 서브모델은 기본 `claude-opus-4-6`, 강도는 기본 `high`)."""
    key = (agent_id, model or agent_id, submodel, effort, "coding")
    return {outcomes_mod.cell_key_str(key): _cell(n, **kw)}


def _picks(res: dict[str, Any]) -> dict[str, bool]:
    return {m: res["modes"][m]["auto_pick"] for m in assignment.MODES}


def _route(*profiles: dict[str, Any], cells: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    """`cells` 가 있으면 스냅샷의 OR3 결과 보고서(`outcomes.cells`)로 싣는다 — 라우트가 칸 단위 측정을 읽는 곳이다."""
    kw.setdefault("persist_cache", False)
    snap = _snapshot_of(*profiles)
    if cells is not None:
        snap["outcomes"] = {"cells": cells}
    return assignment.recommend_route(task_kind=kw.pop("task_kind", "coding"), snapshot=snap, **kw)


def _pins(agent_id: str, **pin: Any) -> dict[str, Any]:
    return {"pinned": {"coding": {"agent_id": agent_id, **pin}}}


def test_auto_pick_is_true_only_for_the_pinned_and_measured_tiers():
    assert assignment.AUTO_PICK_TIERS == ("pinned", "measured")
    for tier in ("pinned", "measured"):
        assert assignment.auto_pick_allowed(tier) is True
    for tier in ("public", "none", "", None, "PINNED", "measured ", 0):
        assert assignment.auto_pick_allowed(tier) is False, tier


@pytest.mark.parametrize("pinned, measured, public, want", [
    (True, True, True, "pinned"), (True, False, False, "pinned"),
    (False, True, True, "measured"), (False, True, False, "measured"),
    (False, False, True, "public"), (False, False, False, "none"),
])
def test_cell_tier_ladder_is_pinned_then_measured_then_public_then_none(pinned, measured, public, want):
    assert assignment.cell_tier(pinned=pinned, measured=measured, public=public) == want


def test_route_plans_and_pool_assign_pass_through_one_auto_pick_judgement(monkeypatch):
    """판정이 둘이면 같은 후보가 풀에서는 자동 선택되고 라우트에서는 사람에게 묻는 어긋남이 생긴다. 함수 하나를 바꾸면 두 길이 같이 뒤집힌다."""
    facts = {"candidate": "solo", "agent_id": "solo", "template_self": False, "model": "m1", "submodel": None,
             "effective_model": "m1", "restricted": False, "effort": None, "transport": "headless", "path": None,
             "fanout": "none", "enabled": True, "refusal": None, "installed": True, "signed_in": "yes", "cloud": False,
             "metered": False, "personal": False, "capacity": {"state": "normal"},
             "benchmarks": [{"metric": "coding_index", "value": 80.0, "source": "registry"}]}
    profile = _make_profile("solo", registry_scores={"coding": 80.0})
    pin = _pins("solo")

    assert _route(profile)["modes"]["single"]["auto_pick"] is False            # 공개 벤치마크는 두 길 모두 고르지 못한다
    assert assignment.pool_assign([facts], task_kind="coding")["auto_pick"] is False
    assert _route(profile, policy=pin)["modes"]["single"]["auto_pick"] is True
    assert assignment.pool_assign([facts], task_kind="coding", policy=pin)["auto_pick"] is True

    seen: list[Any] = []
    monkeypatch.setattr(assignment, "auto_pick_allowed", lambda tier: seen.append(tier) or False)
    assert _route(profile, policy=pin)["modes"]["single"]["auto_pick"] is False
    assert assignment.pool_assign([facts], task_kind="coding", policy=pin)["auto_pick"] is False
    assert seen.count("pinned") >= 2, "라우트와 풀이 각자 이 함수에 물었다"


def test_public_benchmarks_alone_never_make_a_plan_auto_pickable():
    """OR4 수용 기준 — 공개 벤치마크만으로 `auto_pick` 이 참인 경우는 0."""
    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}),
                 _make_profile("claude", vendor="anthropic", registry_scores={"coding": 99.0}))

    assert res["ok"] is True and res["choice"]["agent_id"] == "claude"
    assert [c["tier"] for c in res["candidates"]] == ["public", "public"]
    assert _picks(res) == {"single": False, "max": False, "swarm": False, "workflow": False, "team": False}
    assert res["auto_pick"] is False and res["plan"]["auto_pick"] is False


def test_every_plan_carries_a_boolean_auto_pick_even_without_candidates():
    res = _route(_make_profile("offline", available=False))

    assert res["ok"] is False and res["action"] == "none"
    assert _picks(res) == {m: False for m in assignment.MODES}
    assert res["auto_pick"] is False


def test_a_policy_pin_makes_single_max_and_swarm_auto_pickable_but_not_workflow_or_team():
    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}),
                 _make_profile("claude", vendor="anthropic", registry_scores={"coding": 99.0}),
                 policy=_pins("codex"))

    (cand,) = res["candidates"]
    assert cand["agent_id"] == "codex" and cand["tier"] == "pinned"
    assert cand["basis"] == "public", "`basis` 는 순위를 낸 근거이고 `tier` 는 자동 선택의 권한이다 — 둘은 다른 낱말이다"
    assert res["choice"]["tier"] == "pinned"
    assert _picks(res) == {"single": True, "max": True, "swarm": True, "workflow": False, "team": False}
    assert res["auto_pick"] is True, "맨 위의 값은 기본 계획(single)의 것이다"


def test_naming_an_agent_in_the_request_is_a_pin():
    """D174 §3.7 — 이름으로 부른 에이전트는 `pinned` 이다(안내서: 사람이 이름으로 지정했을 때만 `agent_id` 를 넘긴다)."""
    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}),
                 _make_profile("claude", vendor="anthropic", registry_scores={"coding": 99.0}),
                 agent_id="codex")

    assert [(c["agent_id"], c["tier"]) for c in res["candidates"]] == [("codex", "pinned")]
    assert res["modes"]["single"]["auto_pick"] is True


def test_a_pin_is_not_lent_to_an_agent_the_pin_does_not_name():
    """정책이 codex 를 지정했는데 요청이 claude 를 이름으로 부르면 요청이 이긴다 — claude 는 사람이 부른 쪽이라 `pinned` 이고, 정책의 `workflow`
    지정은 codex 의 것이라 claude 의 `workflow` 계획에는 닿지 않는다."""
    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}),
                 _make_profile("claude", vendor="anthropic", registry_scores={"coding": 99.0}),
                 policy=_pins("codex", mode="workflow"), agent_id="claude")

    assert [(c["agent_id"], c["tier"]) for c in res["candidates"]] == [("claude", "pinned")]
    assert _picks(res) == {"single": True, "max": True, "swarm": True, "workflow": False, "team": False}


def test_workflow_is_auto_pickable_only_when_the_policy_designates_the_mode_for_that_agent():
    codex = _make_profile("codex", vendor="openai", registry_scores={"coding": 90.0})

    named = _route(codex, policy=_pins("codex", mode="workflow"))
    assert named["modes"]["workflow"]["auto_pick"] is True and named["modes"]["workflow"]["feasible"] is True

    other_mode = _route(codex, policy=_pins("codex", mode="max"))
    assert other_mode["modes"]["workflow"]["auto_pick"] is False

    by_request = _route(codex, agent_id="codex")
    assert by_request["modes"]["single"]["auto_pick"] is True
    assert by_request["modes"]["workflow"]["auto_pick"] is False, "벤더 안 무리는 단일 실행의 지정을 빌리지 않는다"

    measured = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}, outcomes=_MEASURED_CODING),
                      policy={"measured_overrides_public": True}, cells=_cells("codex"))
    assert measured["modes"]["single"]["auto_pick"] is True and measured["modes"]["workflow"]["auto_pick"] is False


def test_team_plan_is_never_auto_pickable(monkeypatch):
    """팀은 라우터가 칸을 재서 고르는 대상이 아니고 정책의 `pinned` 에는 팀을 가리키는 칸이 없다 — 팀은 사람이 고른다."""
    monkeypatch.setattr(assignment.storage, "list_structures", lambda: [{"meta": {"id": "review-and-fix"}}])

    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}), policy=_pins("codex", mode="team"))

    team = res["modes"]["team"]
    assert team["available"] is True and team["teams"] == ["review-and-fix"]
    legacy = res["modes"]["squad"]
    assert team["team_id"] == team["squad_id"] == legacy["team_id"] == legacy["squad_id"] == "review-and-fix"
    assert legacy["squads"] == legacy["teams"] == team["teams"]
    assert legacy["mode"] == "squad" and team["mode"] == "team"
    assert legacy["plan_id"] == res["route_id"] + ".squad" and team["plan_id"] == res["route_id"] + ".team"
    assert team["auto_pick"] is False
    assert res["modes"]["single"]["auto_pick"] is True


def test_measurement_selects_only_when_the_policy_lets_measurements_choose():
    measured = _make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}, outcomes=_MEASURED_CODING)
    public = _make_profile("claude", vendor="anthropic", registry_scores={"coding": 88.0})

    off = _route(measured, public, cells=_cells("codex"))
    assert [c["tier"] for c in off["candidates"]] == ["public", "public"]
    assert not any(_picks(off).values()), "측정은 정책이 켤 때까지 기록 · 표시만 한다"

    on = _route(measured, public, policy={"measured_overrides_public": True}, cells=_cells("codex"))
    assert [(c["agent_id"], c["tier"], c["basis"]) for c in on["candidates"]] == [
        ("codex", "measured", "measured"), ("claude", "public", "public")]
    assert on["modes"]["single"]["auto_pick"] is True and on["auto_pick"] is True


@pytest.mark.parametrize("n, want", [(assignment.MEASURED_MIN_N - 1, "public"), (assignment.MEASURED_MIN_N, "measured")])
def test_measured_cell_tier_needs_the_sample_floor(n, want):
    """칸의 표본이 하한 아래면 프로필의 집계(순위의 근거)가 아무리 두꺼워도 그 칸은 측정으로 서지 못한다."""
    res = _route(_make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING), policy={"measured_overrides_public": True},
                 cells=_cells("codex", n=n))

    assert res["candidates"][0]["tier"] == want and res["auto_pick"] is (want == "measured")


@pytest.mark.parametrize("boxes", [("first_review_clean",), ("failure_rate",)])
def test_either_outcome_box_makes_the_cell_measured_like_the_pool_does(boxes):
    """풀 배정과 같은 술어(`cell_has_measurement`) - 첫 리뷰 통과율이든 실패율이든 하한을 넘긴 상자가 하나 있으면 그 칸은 측정이 서 있다."""
    res = _route(_make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING), policy={"measured_overrides_public": True},
                 cells=_cells("codex", boxes=boxes))

    assert res["candidates"][0]["tier"] == "measured" and res["auto_pick"] is True


# ── 측정은 그 칸에서만 선다 — 같은 에이전트의 다른 강도 · 서브모델 · 모델에서 잰 값은 이 칸을 허락하지 않는다(PRD orchestration §4.2 단계 6 · O2) ──


@pytest.mark.parametrize("measured_cell", [
    _cells("codex", effort="low"),                      # 다른 강도 - 후보는 기본 강도 high 로 돈다
    _cells("codex", submodel="claude-sonnet-4-6"),      # 다른 서브모델
    _cells("codex", submodel=None),                     # 서브모델을 적지 않은 칸
    _cells("codex", model="other-model"),               # 다른 모델
    _cells("claude"),                                   # 다른 에이전트
], ids=["other-effort", "other-submodel", "no-submodel", "other-model", "other-agent"])
def test_a_measurement_on_another_cell_does_not_authorize_this_one(measured_cell):
    """프로필의 집계는 에이전트 × 과제 종류로 합쳐져 있어 순위에는 `measured` 로 읽히지만(`basis`), 자동 선택은 그 칸에 측정이 있을 때만이다."""
    res = _route(_make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING), policy={"measured_overrides_public": True},
                 cells=measured_cell)

    (cand,) = res["candidates"]
    assert (cand["effort"], cand["basis"]) == ("high", "measured"), "순위는 집계를 읽는다"
    assert cand["tier"] == "public"
    assert _picks(res) == {m: False for m in assignment.MODES} and res["auto_pick"] is False


def test_a_model_switch_inside_one_agent_is_judged_by_its_own_cell():
    """같은 에이전트의 서브모델 둘 — 한쪽에서 잰 값이 다른 쪽의 자동 선택을 열지 않는다(리뷰 지적: Opus 의 측정이 Sonnet 요청을 허락하던 경로)."""
    subs = [{"id": "claude-opus-4-6", "default_effort": "high", "allowed_efforts": ["low", "medium", "high"]},
            {"id": "claude-sonnet-4-6", "default_effort": "high", "allowed_efforts": ["low", "medium", "high"]}]
    on = {"measured_overrides_public": True}

    for measured, other in (("claude-opus-4-6", "claude-sonnet-4-6"), ("claude-sonnet-4-6", "claude-opus-4-6")):
        res = _route(_make_profile("solo", sub_models=subs, outcomes=_MEASURED_CODING), policy=on,
                     cells=_cells("solo", submodel=measured), submodel=measured)
        assert res["choice"]["submodel"] == measured and res["modes"]["single"]["auto_pick"] is True, measured

        res = _route(_make_profile("solo", sub_models=subs, outcomes=_MEASURED_CODING), policy=on,
                     cells=_cells("solo", submodel=measured), submodel=other)
        assert res["choice"]["submodel"] == other, other
        assert res["choice"]["tier"] == "public" and _picks(res) == {m: False for m in assignment.MODES}, other


def test_without_a_cell_report_only_a_pin_can_make_a_plan_auto_pickable():
    """프로필 목록만 받은 호출에는 칸 보고서가 없다 — 집계만으로는 아무 칸도 측정으로 고르지 않고, 사람의 지정은 그대로 선다."""
    profile = _make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING)

    measured = _route(profile, policy={"measured_overrides_public": True})
    assert measured["candidates"][0]["basis"] == "measured" and measured["candidates"][0]["tier"] == "public"
    assert measured["auto_pick"] is False

    pinned = _route(profile, policy={**_pins("codex"), "measured_overrides_public": True})
    assert pinned["auto_pick"] is True and pinned["candidates"][0]["tier"] == "pinned"


@pytest.mark.parametrize("report", [None, "nope", [], {"cells": None}, {"cells": "nope"}, {"cells": [1, 2]}, {"cells": {"x": "y"}}])
def test_a_malformed_cell_report_means_no_measurement_and_never_stops_the_route(report):
    """칸 보고서는 기계가 쓰는 캐시다 — 손상돼도 라우트는 답하고, 그 칸들을 측정으로 고르지만 않는다."""
    snap = _snapshot_of(_make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING))
    snap["outcomes"] = report

    res = assignment.recommend_route(task_kind="coding", snapshot=snap, policy={"measured_overrides_public": True},
                                     persist_cache=False)

    assert res["ok"] is True and res["candidates"][0]["tier"] == "public" and res["auto_pick"] is False


def test_swarm_is_auto_pickable_only_when_every_member_is():
    measured = _make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}, outcomes=_MEASURED_CODING)
    other = _make_profile("claude", vendor="anthropic", registry_scores={"coding": 88.0})
    policy = {"measured_overrides_public": True}

    mixed = _route(measured, other, policy=policy, cells=_cells("codex"))
    assert [m["agent_id"] for m in mixed["modes"]["swarm"]["members"]] == ["codex", "claude"]
    assert mixed["modes"]["single"]["auto_pick"] is True
    assert mixed["modes"]["swarm"]["auto_pick"] is False, "구성원 하나가 측정이 없으면 그 계획의 auto_pick 은 거짓이다"

    both = _route(measured, _make_profile("claude", vendor="anthropic", registry_scores={"coding": 88.0},
                                          outcomes=_MEASURED_CODING), policy=policy,
                  cells={**_cells("codex"), **_cells("claude")})
    assert both["modes"]["swarm"]["auto_pick"] is True


def test_max_runs_a_different_effort_so_it_borrows_neither_a_measurement_nor_a_pinned_effort():
    """D174 O2 — 고른 칸의 측정이 다른 강도의 실행을 허락하지 않는다. `max` 는 가장 높은 강도의 칸을 돈다."""
    medium_default = [{"id": "claude-opus-4-6", "default_effort": "medium", "allowed_efforts": ["low", "medium", "high"]}]
    on = {"measured_overrides_public": True}

    def codex() -> dict[str, Any]:
        return _make_profile("codex", vendor="openai", sub_models=medium_default, outcomes=_MEASURED_CODING)

    chosen_cell = _route(codex(), policy=on, cells=_cells("codex", effort="medium"))
    assert chosen_cell["choice"]["effort"] == "medium" and chosen_cell["modes"]["max"]["effort"] == "high"
    assert chosen_cell["modes"]["single"]["auto_pick"] is True
    assert chosen_cell["modes"]["max"]["auto_pick"] is False, "고른 칸(medium)의 측정은 다른 강도의 max 를 허락하지 않는다"

    max_cell = _route(codex(), policy=on, cells=_cells("codex", effort="high"))
    assert max_cell["modes"]["single"]["auto_pick"] is False, "max 칸(high)의 측정은 고른 칸(medium)의 실행을 허락하지 않는다"
    assert max_cell["modes"]["max"]["auto_pick"] is True, "max 는 자기 칸(high)의 측정으로 선다"

    both_cells = _route(codex(), policy=on, cells={**_cells("codex", effort="medium"), **_cells("codex", effort="high")})
    assert both_cells["modes"]["single"]["auto_pick"] is True and both_cells["modes"]["max"]["auto_pick"] is True

    pinned_effort = _route(_make_profile("codex", vendor="openai", sub_models=medium_default),
                           policy=_pins("codex", effort="medium"))
    assert pinned_effort["modes"]["single"]["auto_pick"] is True
    assert pinned_effort["modes"]["max"]["auto_pick"] is False, "사람이 강도를 적었으면 그 강도에서만 지정이다"

    pinned_agent = _route(_make_profile("codex", vendor="openai", sub_models=medium_default), policy=_pins("codex"))
    assert pinned_agent["modes"]["max"]["effort"] == "high" and pinned_agent["modes"]["max"]["auto_pick"] is True

    top_effort = _route(_make_profile("codex", vendor="openai", outcomes=_MEASURED_CODING),
                        policy={"measured_overrides_public": True}, cells=_cells("codex"))
    assert top_effort["choice"]["effort"] == top_effort["modes"]["max"]["effort"] == "high"
    assert top_effort["modes"]["max"]["auto_pick"] is True, "고른 칸이 이미 가장 높은 강도면 max 는 같은 칸이다"


def test_a_disabled_plan_is_not_auto_pickable():
    res = _route(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}), policy={
        **_pins("codex"), "modes_enabled": {"max": False}})

    assert res["modes"]["max"]["available"] is False and res["modes"]["max"]["auto_pick"] is False
    assert res["modes"]["single"]["auto_pick"] is True


def test_waiting_for_a_reset_is_not_auto_pickable():
    """기다림을 권하는 응답은 사람이 기다릴지 내려갈지 정한다 — 내려갈 자리가 측정된 칸이어도 계획의 auto_pick 은 거짓이다."""
    now = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    soon = (now + timedelta(minutes=12)).isoformat()
    exhausted_top = _make_profile("claude-top", vendor="anthropic", cap_state="exhausted", cap_headroom=0.0,
                                  cap_resets_at=soon, cap_why="usage_limited", registry_scores={"coding": 95.0})
    measured_lower = _make_profile("codex-lower", vendor="openai", registry_scores={"coding": 82.0}, outcomes=_MEASURED_CODING)

    res = _route(exhausted_top, measured_lower, policy={"measured_overrides_public": True}, now=now, cells=_cells("codex-lower"))

    assert res["action"] == "wait_for_reset" and res["choice"]["agent_id"] == "codex-lower"
    assert res["choice"]["tier"] == "measured"
    assert _picks(res) == {m: False for m in assignment.MODES} and res["auto_pick"] is False


# ── 종량제 · 과금을 모르는 칸은 층과 상관없이 자동 선택이 아니다(N1a — 유료 API 비용 문은 뒤 단계가 세운다) ───────────────


@pytest.mark.parametrize("profile_kw, policy_extra", [
    ({"billing_mode": "api"}, {}),                                   # 종량제 API 행 — 사용량 칸은 평범해도 과금이 종량이다
    ({"cap_state": "metered"}, {"allow_metered": True}),             # 사용량이 종량으로 읽히는 행 — 동의(allow_metered)가 있어야 후보에 든다
    ({"billing_mode": "surprise"}, {}),                              # 과금을 모르는 값 — 양성 증거가 없으면 정액으로 치지 않는다
], ids=["api-billing", "metered-capacity", "unknown-billing"])
def test_metered_or_unknown_billing_is_never_auto_pickable_even_when_pinned_or_measured(profile_kw, policy_extra):
    pinned = _route(_make_profile("payg", vendor="deepseek", registry_scores={"coding": 95.0}, **profile_kw),
                    policy={**_pins("payg"), **policy_extra})
    assert pinned["candidates"][0]["tier"] == "pinned", "층은 사실대로 pinned 다 — 막는 것은 층이 아니라 과금이다"
    assert pinned["modes"]["single"]["available"] is True
    assert _picks(pinned) == {m: False for m in assignment.MODES}
    assert pinned["auto_pick"] is False

    measured = _route(_make_profile("payg", vendor="deepseek", registry_scores={"coding": 95.0}, outcomes=_MEASURED_CODING,
                                    **profile_kw),
                      policy={"measured_overrides_public": True, **policy_extra}, cells=_cells("payg"))
    assert measured["candidates"][0]["tier"] == "measured"
    assert _picks(measured) == {m: False for m in assignment.MODES}


def test_a_flat_rate_row_is_auto_pickable_on_the_same_pin_that_a_metered_row_is_not():
    """대조군 — 같은 지정에서 과금만 정액인 행은 참이다. 위 시험이 과금 때문에 거짓이었음을 보인다."""
    for billing in ("subscription", "local"):
        res = _route(_make_profile("flat", registry_scores={"coding": 95.0}, billing_mode=billing), policy=_pins("flat"))
        assert res["modes"]["single"]["auto_pick"] is True, billing
        assert res["candidates"][0]["cost"]["billing_known"] is True, billing


def _without_billing(profile: dict[str, Any], *, native: bool, row_billing: str | None = None) -> dict[str, Any]:
    """과금을 말하지 않는 프로필 — `cost` 를 지우고 모델 행에도 `billing` 을 적지 않는다(`native` 면 `models` 가 행 목록인 정식 꼴)."""
    out = copy.deepcopy(profile)
    out.pop("cost", None)
    rows = out["models"]["sub_models"]
    for row in rows:
        row.pop("billing", None)
    if native:
        out["models"] = [
            {"model": out["id"], "submodel": r["id"], "efforts": list(r["allowed_efforts"]), "default_effort": r["default_effort"],
             **({"billing": row_billing} if row_billing else {})}
            for r in rows
        ]
    return out


@pytest.mark.parametrize("native", [False, True], ids=["sub_models-form", "models-list-form"])
def test_a_profile_that_does_not_state_its_billing_is_not_auto_pickable(native):
    """리뷰 지적 — 과금을 말하지 않는 프로필에는 순위용 기본값 `subscription` 이 채워지지만 그것은 정액의 증거가 아니다. 순위는 기본값 그대로이고
    자동 선택만 막는다(addendum 0004: 과금을 모르는 칸을 새로 자동 선택 가능하게 만들지 않는다). 지정이어도 측정이어도 마찬가지다."""
    quiet = _without_billing(_make_profile("quiet", registry_scores={"coding": 95.0}, outcomes=_MEASURED_CODING), native=native)

    pinned = _route(quiet, policy=_pins("quiet"))
    (cand,) = pinned["candidates"]
    assert cand["tier"] == "pinned" and pinned["modes"]["single"]["available"] is True
    assert cand["cost"]["billing"] == "subscription" and cand["cost"]["billing_known"] is False
    assert _picks(pinned) == {m: False for m in assignment.MODES} and pinned["auto_pick"] is False

    measured = _route(quiet, policy={"measured_overrides_public": True}, cells=_cells("quiet"))
    assert measured["candidates"][0]["tier"] == "measured"
    assert _picks(measured) == {m: False for m in assignment.MODES}


@pytest.mark.parametrize("stated, want", [("subscription", True), ("local", True), ("api", False)])
def test_a_native_model_row_that_states_its_billing_is_judged_by_that_value(stated, want):
    """대조군 — 같은 정식 꼴 행이 `billing` 을 적으면 그 값으로 판정한다(위 시험이 과금을 말하지 않았기 때문에 거짓이었음을 보인다)."""
    row = _without_billing(_make_profile("quiet", registry_scores={"coding": 95.0}), native=True, row_billing=stated)

    res = _route(row, policy=_pins("quiet"))

    assert res["candidates"][0]["cost"]["billing_known"] is True
    assert res["modes"]["single"]["auto_pick"] is want


@pytest.mark.parametrize("stated, want", [("medium", "medium"), (None, None), ("", None)])
def test_the_chosen_effort_is_the_profiles_default_and_never_the_highest_level_by_itself(stated, want):
    """자동 배정이 고르는 강도는 프로필이 말한 기본이다(2026-12-13 감사 P2). 프로필이 기본을 비워 두면(그 모델의 기본을 모른다) 강도를 보내지 않는다 -
    가장 높은 단계로 채우면 아무도 고르지 않은 강도(Codex 의 ultra · persistent)로 돈다. `max` 모드만 가장 높은 단계를 쓴다(그 모드의 뜻이다)."""
    profile = _without_billing(_make_profile("quiet", registry_scores={"coding": 95.0}), native=True, row_billing="subscription")
    profile["models"][0].update(efforts=["low", "medium", "high", "ultra"], default_effort=stated)

    res = _route(profile, policy=_pins("quiet"))

    assert res["candidates"][0]["effort"] == want and res["modes"]["single"]["effort"] == want
    assert res["modes"]["max"]["effort"] == "ultra"


def test_a_hand_built_model_row_without_a_default_keeps_the_old_fallback():
    """기본 강도 칸이 아예 없는 행(손으로 만든 프로필 목록)은 예전 규칙 그대로 목록의 마지막 단계다 - 정식 프로필은 그 칸을 늘 싣는다."""
    profile = _without_billing(_make_profile("quiet", registry_scores={"coding": 95.0}), native=True, row_billing="subscription")
    profile["models"][0].update(efforts=["low", "medium", "high"])
    del profile["models"][0]["default_effort"]

    assert _route(profile, policy=_pins("quiet"))["candidates"][0]["effort"] == "high"


@pytest.mark.parametrize("cand, want", [
    ({"capacity": {"state": "ok"}, "cost": {"billing": "subscription", "billing_known": True}}, True),
    ({"capacity": {"state": "ok"}, "cost": {"billing": "local", "billing_known": True}}, True),
    ({"capacity": {"state": "ok"}, "cost": {"billing": "free", "billing_known": True}}, True),
    ({"capacity": {"state": "ok"}, "cost": {"billing": "subscription"}}, False),                          # 기본값 - 말하지 않음
    ({"capacity": {"state": "ok"}, "cost": {"billing": "subscription", "billing_known": False}}, False),
    ({"capacity": {"state": "metered"}, "cost": {"billing": "subscription", "billing_known": True}}, False),
    ({"capacity": {"state": "ok"}, "cost": {"billing": "api", "billing_known": True}}, False),
    ({"capacity": {"state": "ok"}, "cost": {"billing": "surprise", "billing_known": True}}, False),
    ({"capacity": {"state": "ok"}, "cost": {}}, False),
    ({}, False),
])
def test_flat_rate_needs_a_stated_flat_billing_and_a_non_metered_capacity(cand, want):
    assert assignment._flat_rate(cand) is want


def test_the_pool_path_is_left_as_it_was_for_metered_seats():
    """풀 배정(OR7)은 이 변경으로 달라지지 않는다 — 사람이 `allow_metered` 로 동의하고 지정까지 한 종량제 칸은 풀에서 이미 자동 선택이었다
    (동의가 없으면 `policy_blocked`). 라우트의 새 칸만 종량제를 뺀다."""
    facts = {"candidate": "payg", "agent_id": "payg", "template_self": False, "model": "m1", "submodel": None,
             "effective_model": "m1", "restricted": False, "effort": None, "transport": "headless", "path": None,
             "fanout": "none", "enabled": True, "refusal": None, "installed": True, "signed_in": "yes", "cloud": False,
             "metered": True, "personal": False, "capacity": {"state": "metered"}, "benchmarks": []}
    pin = {"pinned": {"coding": {"agent_id": "payg"}}}

    blocked = assignment.pool_assign([facts], task_kind="coding", policy=pin)
    assert blocked["auto_pick"] is False and blocked["candidates"][0]["reason"]["code"] == "policy_blocked"

    consented = assignment.pool_assign([facts], task_kind="coding", policy={**pin, "allow_metered": True})
    assert consented["auto_pick"] is True and consented["tier"] == "pinned"


def test_the_top_level_auto_pick_follows_the_requested_mode():
    codex = _make_profile("codex", vendor="openai", registry_scores={"coding": 90.0})
    kw: dict[str, Any] = {"policy": _pins("codex")}

    for mode, want in (("single", True), ("max", True), ("workflow", False), ("team", False)):
        res = _route(codex, mode=mode, **kw)
        assert res["mode"] == mode and res["plan"]["mode"] == mode
        assert res["auto_pick"] is res["plan"]["auto_pick"] is res["modes"][mode]["auto_pick"] is want, mode


def test_auto_pick_survives_the_agent_audience_and_the_route_cache():
    """`audience="agent"` 의 계정 가림과 15분 캐시 왕복을 지나도 값이 그대로다 — `delegate_task(plan_id)` 가 캐시에서 계획을 푼다."""
    snap = _snapshot_of(_make_profile("codex", vendor="openai", registry_scores={"coding": 90.0}))

    res = assignment.recommend_route(task_kind="coding", snapshot=snap, policy=_pins("codex"), audience="agent")
    cached = assignment.get_cached_route(res["route_id"])

    assert res["modes"]["single"]["auto_pick"] is True
    assert cached is not None and cached["modes"]["single"]["auto_pick"] is True



