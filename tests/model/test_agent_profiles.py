"""통합 에이전트 프로필 읽기 모델(`backend/agent_profiles.py`) 단위 테스트 (OR1 · R1).

주의: 테스트 픽스처의 벤치마크 수치는 모두 합성(synthetic) 값만 사용한다.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import agent_profiles, roster, roster_api
from backend.optional_modules import lazy
from _models import load_models
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")


def _seed_registry(root: Path, *, probe: dict | None = None) -> None:
    reg = root / "registry"
    roster_dir = reg / "roster"
    roster_dir.mkdir(parents=True, exist_ok=True)
    (reg / "souls").mkdir(parents=True, exist_ok=True)
    (reg / "harnesses").mkdir(parents=True, exist_ok=True)
    (root / "runs" / "cache").mkdir(parents=True, exist_ok=True)

    models = [
        {
            "id": "claude",
            "name": "Claude Code",
            "provider": "anthropic",
            "interface": "cli",
            "command": "claude",
            "cli_model": "claude-sonnet-4-6",
            "submodels": ["claude-sonnet-4-6", "claude-opus-4-6"],
            "efforts": ["low", "medium", "high"],
            "effort_aliases": {"max": "high"},
            "strengths": ["coding", "review"],
            "pricing": {"input": 3.0, "output": 15.0, "as_of": "2026-10-01"},
            "available": True,
        },
        {
            "id": "api-worker",
            "name": "API Worker",
            "provider": "openai",
            "interface": "api",
            "api": {"format": "openai_compat", "base_url": "https://api.example.invalid/v1", "api_key_env": "TEST_API_KEY"},
            "cli_model": "gpt-synth-1",
            "submodels": ["gpt-synth-1"],
            "efforts": ["low", "medium"],
            "strengths": ["analysis"],
            "pricing": {"input": 1.0, "output": 4.0, "as_of": "2026-10-01"},
            "available": True,
        },
    ]
    (reg / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")

    agent_claude = {
        "id": "claude",
        "name": "Claude Code",
        "version": 1,
        "source": "builtin",
        "enabled": True,
        "runtime": "cli",
        "surface": "headless",
        "transport": "headless",
        "harness_mode": "isolated",
        "description": "Anthropic coding agent (C:\\Users\\alice\\.claude\\settings.json) user@example.com",
        "tags": ["coding", "cli"],
        "engine": {"model_id": "claude", "submodel": "claude-sonnet-4-6"},
        "harness": {
            "soul": "claude.md",
            "skills": [],
            "mcp": ["filesystem"],
            "rules": ["always-test"],
            "evals": ["smoke"],
            "effort": "medium",
        },
        "provenance": {
            "source": "scan",
            "origin": "C:\\Users\\alice\\.claude\\settings.json",
            "imported_at": "2026-10-01T00:00:00Z",
        },
    }
    if probe is not None:
        agent_claude["last_probe"] = probe
    (roster_dir / "claude.json").write_text(json.dumps(agent_claude, indent=2), encoding="utf-8")
    (reg / "souls" / "claude.md").write_text("# Claude Soul\nFollow repo conventions.\n", encoding="utf-8")

    agent_api = {
        "id": "api-worker",
        "name": "API Worker",
        "version": 1,
        "source": "user",
        "enabled": True,
        "runtime": "openai_compat",
        "surface": "headless",
        "transport": "headless",
        "harness_mode": "isolated",
        "description": "Synthetic metered API agent",
        "tags": ["analysis"],
        "engine": {"model_id": "api-worker", "submodel": "gpt-synth-1"},
        "harness": {"soul": None, "skills": [], "mcp": ["filesystem"], "rules": [], "evals": []},
        "provenance": {"source": "form", "origin": "manual", "imported_at": "2026-10-02T00:00:00Z"},
    }
    (roster_dir / "api-worker.json").write_text(json.dumps(agent_api, indent=2), encoding="utf-8")

    benchmarks = {
        "benchmarks": [
            {"id": "synth_code", "category": "coding", "unit": "percent", "higher_is_better": True},
        ],
        "models": [
            {
                "model_id": "claude",
                "submodel": "claude-sonnet-4-6",
                "scores": {
                    "synth_code": {
                        "value": 75.0,
                        "source_url": "https://example.invalid/bench",
                        "as_of": "2026-10-01",
                        "notes": "Synthetic pass@1 note",
                    }
                },
            }
        ],
    }
    (reg / "benchmarks.json").write_text(json.dumps(benchmarks, indent=2), encoding="utf-8")
    (reg / "mcp.json").write_text(
        json.dumps([{"id": "filesystem", "name": "Filesystem", "enabled": True}], indent=2),
        encoding="utf-8",
    )


def _synthetic_aa() -> tuple[list[dict], str]:
    return (
        [
            {
                "slug": "claude-sonnet-4-6",
                "name": "Claude Sonnet 4.6",
                "intelligence_index": 50.0,
                "coding_index": 50.0,
                "agentic_index": 50.0,
                "math_index": 25.0,
                "evals": {"gpqa": 50.0},
                "output_tps": 100.0,
                "ttft_s": 1.0,
            }
        ],
        "2026-10-10T00:00:00Z",
    )


def _synthetic_usage(*, used_percent: float | None = 20.0, fresh: bool = True, calls: int = 4) -> dict:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    windows = []
    remaining = None
    if used_percent is not None:
        remaining = round(100.0 - used_percent, 1)
        windows.append({
            "label": "5h",
            "percent": used_percent,
            "used_percent": used_percent,
            "resets_at": "2026-10-15T00:00:00Z",
            "as_of": now_iso if fresh else "2020-01-01T00:00:00Z",
        })
    return {
        "as_of": now_iso,
        "accounts": [
            {
                "id": "claude-main",
                "provider_id": "claude",
                "label": "Work Claude",
                "email": "owner@example.com",
                "plan": "max",
                "windows": windows,
            }
        ],
        "providers": {
            "claude": {
                "source": "claude_oauth",
                "as_of": now_iso,
                "windows": windows,
                "plan": "max",
            }
        },
        "agents": [
            {
                "id": "claude",
                "provider_id": "claude",
                "account_id": "claude-main",
                "email": "owner@example.com",
                "quota": {
                    "fresh": fresh,
                    "base_fresh": fresh,
                    "as_of": now_iso,
                    "windows": windows,
                    "all_windows": windows,
                    "remaining_percent": remaining,
                },
                "local": {"total": {"calls": calls, "seconds": calls * 5.0}},
            }
        ],
        "local": {"by_model": {"claude": {"total": {"calls": calls, "seconds": calls * 5.0}}}},
    }


@needs("backend.platform_agents")
def test_build_and_list_profiles_match_and_align_with_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R1: build(id) 와 list_profiles() 가 동일하며 platform_agents · roster_api 원천 계산과 일치한다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_registry(tmp_path, probe={"ok": True, "at": "2026-10-10T00:00:00Z", "seconds": 1.2, "version": "1.0.0"})
    aa_rows, aa_date = _synthetic_aa()
    usage_snap = _synthetic_usage(used_percent=25.0, fresh=True, calls=4)
    snap = agent_profiles.snapshot_data(
        usage_snapshot=usage_snap,
        benchmarks=aa_rows,
        benchmark_date=aa_date,
        computed_at="2026-10-14T09:00:00Z",
    )

    single = agent_profiles.build("claude", snapshot=snap)
    listed = agent_profiles.list_profiles(snapshot=snap)
    by_id = {row["agent_id"]: row for row in listed}
    assert set(by_id) == {"claude", "api-worker"}
    assert single == by_id["claude"]

    # Every section carries source + computed_at
    for sec in agent_profiles.PROFILE_SECTIONS:
        sec_val = single[sec]
        if isinstance(sec_val, dict):
            assert sec_val.get("source"), f"section {sec} missing source"
            assert sec_val.get("computed_at") == "2026-10-14T09:00:00Z", f"section {sec} missing computed_at"
        elif isinstance(sec_val, list):
            for item in sec_val:
                assert item.get("source"), f"list section {sec} item missing source"

    # Compare against platform_agents.build_context and roster_api.with_harness
    ctx = platform_agents.build_context(
        "del",
        usage_snapshot=usage_snap,
        benchmarks=aa_rows,
    )
    cand = next(
        c for c in ctx["candidates"]
        if c["agent_id"] == "claude" and c["model"].get("submodel") == "claude-sonnet-4-6"
    )
    enriched = roster_api.with_harness(roster.get_agent("claude"))

    caps = single["capabilities"]
    assert caps["supports_mcp"] == cand["supports_mcp"]
    assert caps["enforces_plan"] == cand["enforces_plan"]
    assert caps["mcp_selected"] == ("D" if cand["supports_mcp"] else "N")
    assert caps["permission"] == ("enforced" if cand["enforces_plan"] else "unenforced")

    first_model = single["models"][0]
    assert first_model["model"] == "claude"
    assert first_model["submodel"] == "claude-sonnet-4-6"
    assert first_model["efforts"] == cand["efforts"]
    assert first_model["effort_aliases"] == cand["effort_aliases"]

    assert single["base"]["harness"] == (enriched.get("harness_id") or "claude")
    assert single["capacity"]["state"] == "normal"
    assert single["capacity"]["remaining_percent"] == 75.0
    assert isinstance(single["capacity"]["pool_group"], int)

    # Synthetic benchmark values preserved in raw build
    assert any(b["source"] == "aa" and b["metric"] == "intelligence_index" and b["value"] == 50.0 for b in single["benchmarks"])
    assert any(b["source"] == "registry" and b["metric"] == "synth_code" and b["value"] == 75.0 for b in single["benchmarks"])


def test_capacity_state_transitions_including_usage_limited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R1 + #71: capacity.state 전이(normal / warning / critical / exhausted / metered / unknown)와 usage_limited 호환."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    aa_rows, aa_date = _synthetic_aa()

    def build_for(aid: str, usage_snap: dict, *, probe: dict | None = None) -> dict:
        _seed_registry(tmp_path, probe=probe)
        snap = agent_profiles.snapshot_data(
            usage_snapshot=usage_snap,
            benchmarks=aa_rows,
            benchmark_date=aa_date,
        )
        return agent_profiles.build(aid, snapshot=snap)

    # 1. Normal (20% used)
    p_norm = build_for("claude", _synthetic_usage(used_percent=20.0, fresh=True))
    assert p_norm["capacity"]["state"] == "normal"
    assert p_norm["capacity"]["why"] is None

    # 2. Warning (75% used)
    p_warn = build_for("claude", _synthetic_usage(used_percent=75.0, fresh=True))
    assert p_warn["capacity"]["state"] == "warning"

    # 3. Critical (92% used)
    p_crit = build_for("claude", _synthetic_usage(used_percent=92.0, fresh=True))
    assert p_crit["capacity"]["state"] == "critical"

    # 4. Exhausted via quota threshold (>=95% used or remaining <= 0)
    p_exh = build_for("claude", _synthetic_usage(used_percent=96.0, fresh=True))
    assert p_exh["capacity"]["state"] == "exhausted"
    assert p_exh["capacity"]["why"] == "quota_threshold"

    # 5. Exhausted via #71 usage_limited on last_probe with future resets_at
    future_reset = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    p_ul = build_for(
        "claude",
        _synthetic_usage(used_percent=None, fresh=False, calls=0),
        probe={"ok": False, "status": "usage_limited", "usage_limit": {"resets_at": future_reset}},
    )
    assert p_ul["capacity"]["state"] == "exhausted"
    assert p_ul["capacity"]["why"] == "usage_limited"
    assert any(w["resets_at"] == future_reset for w in p_ul["capacity"]["windows"])

    # 6. #71 usage_limited with expired resets_at -> falls back to normal when quota is fresh
    past_reset = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    p_ul_exp = build_for(
        "claude",
        _synthetic_usage(used_percent=30.0, fresh=True),
        probe={"ok": True, "status": "usage_limited", "usage_limit": {"resets_at": past_reset}},
    )
    assert p_ul_exp["capacity"]["state"] == "normal"
    assert p_ul_exp["capacity"]["why"] is None

    # 7. Metered (API agent without subscription windows)
    p_metered = build_for("api-worker", _synthetic_usage(used_percent=None, fresh=False, calls=0))
    assert p_metered["capacity"]["state"] == "metered"

    # 8. Unknown (CLI agent without fresh quota or usage_limited)
    p_unk = build_for("claude", _synthetic_usage(used_percent=None, fresh=False, calls=0))
    assert p_unk["capacity"]["state"] == "unknown"

    # 9. 사용량을 묻는 요청만 429 로 거절됐다 - 계정의 한도가 아니므로 막힌 계정으로 보지 않는다
    busy = _synthetic_usage(used_percent=None, fresh=False, calls=0)
    for row in (busy["accounts"][0], busy["providers"]["claude"]):
        row.update(status="error", error="HTTP 429", failure_kind="rate-limited", retry_at=future_reset)
    p_busy = build_for("claude", busy)
    assert p_busy["capacity"]["state"] == "unknown" and p_busy["capacity"]["why"] is None


def test_project_sections_and_audience_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """project(profile, audience, sections=...) 가 섹션 필터·청중 검증·미분류 칸 거절을 수행한다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_registry(tmp_path, probe={"ok": True, "at": "2026-10-10T00:00:00Z"})
    aa_rows, aa_date = _synthetic_aa()
    snap = agent_profiles.snapshot_data(
        usage_snapshot=_synthetic_usage(),
        benchmarks=aa_rows,
        benchmark_date=aa_date,
    )
    raw = agent_profiles.build("claude", snapshot=snap)

    subset = agent_profiles.project(raw, "agent", sections=["base", "capabilities", "capacity"])
    assert "base" in subset and "capabilities" in subset and "capacity" in subset
    assert "benchmarks" not in subset and "outcomes" not in subset

    with pytest.raises(ValueError, match="Unknown audience"):
        agent_profiles.project(raw, "admin")

    with pytest.raises(ValueError, match="Unknown profile section"):
        agent_profiles.project(raw, "agent", sections=["base", "nonexistent_section"])

    tampered = dict(raw, rogue_field="secret")
    with pytest.raises(ValueError, match="Unclassified profile field"):
        agent_profiles.project(tampered, "agent")


def test_outcomes_wilson_and_primary_submodel_and_no_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R1: 설정 서브모델 바인딩, measured_share=0.0, Wilson 95% 구간 및 n<10 unmeasured, 서브프로세스 0 검증."""
    import subprocess

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_registry(tmp_path)

    # Configure claude agent to use the 2nd submodel (claude-opus-4-6) with submodel-specific pricing & AA row
    reg = tmp_path / "registry"
    models = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    models[0]["pricing"] = {
        "input_per_mtok": 3.0,
        "output_per_mtok": 15.0,
        "as_of": "2026-10-01",
        "submodels": {"claude-opus-4-6": {"input_per_mtok": 15.0, "output_per_mtok": 75.0}},
    }
    (reg / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")

    ag_doc = json.loads((reg / "roster" / "claude.json").read_text(encoding="utf-8"))
    ag_doc["engine"]["submodel"] = "claude-opus-4-6"
    (reg / "roster" / "claude.json").write_text(json.dumps(ag_doc, indent=2), encoding="utf-8")

    outcomes_doc = {
        "window_days": 90,
        "computed_at": "2026-10-12T00:00:00Z",
        "by_agent": {
            "claude": {
                "coding": {
                    "n": 20,
                    "first_review_clean": {"k": 18, "n": 20},
                    "failure_rate": {"k": 1, "n": 20},
                    "median_seconds": 42.5,
                    "p90_seconds": 80.0,
                    "median_usd_per_task": 0.12,
                    "measured_share": 0.0,
                },
                "bugfix": {
                    "n": 4,
                    "first_review_clean": {"k": 4, "n": 4},
                },
            }
        },
    }
    aa_rows = [
        {"slug": "claude-sonnet-4-6", "name": "Claude Sonnet 4.6", "output_tps": 100.0, "ttft_s": 0.8},
        {"slug": "claude-opus-4-6", "name": "Claude Opus 4.6", "output_tps": 55.0, "ttft_s": 1.4},
    ]

    # Forbid any subprocess execution during cold snapshot_data + build
    def _no_subprocess(*args, **kwargs):
        raise AssertionError(f"Unexpected subprocess call: {args}")

    monkeypatch.setattr(subprocess, "run", _no_subprocess)

    snap = agent_profiles.snapshot_data(
        usage_snapshot=_synthetic_usage(),
        benchmarks=aa_rows,
        benchmark_date="2026-10-10T00:00:00Z",
        outcomes=outcomes_doc,
        computed_at="2026-10-14T09:00:00Z",
    )
    prof = agent_profiles.build("claude", snapshot=snap)
    api_prof = agent_profiles.build("api-worker", snapshot=snap)

    # Configured submodel (claude-opus-4-6) is used for speed.public and cost.list_price, not subs[0]
    assert prof["speed"]["public"]["output_tps"] == 55.0
    assert prof["cost"]["list_price"]["input_per_mtok"] == 15.0
    assert prof["cost"]["list_price"]["output_per_mtok"] == 75.0

    # measured_share=0.0 is preserved (not coerced to 1.0)
    assert prof["cost"]["observed"]["coding"]["measured_share"] == 0.0
    assert prof["speed"]["observed"]["coding"]["median_seconds"] == 42.5
    assert prof["speed"]["observed"]["coding"]["p90_seconds"] == 80.0

    # api-worker has no outcomes -> speed.observed is empty (does not fabricate median from mean/probe latency)
    assert api_prof["speed"]["observed"] == {}
    assert api_prof["capabilities"]["structured_output"] == "P"
    assert prof["capabilities"]["structured_output"] == "D"

    # Outcomes Wilson 95% confidence interval and n < 10 -> unmeasured
    coding_out = prof["outcomes"]["by_task_kind"]["coding"]
    assert coding_out["state"] == "measured"
    assert coding_out["first_review_clean"]["low_95"] is not None
    assert coding_out["first_review_clean"]["high_95"] is not None
    assert coding_out["first_review_clean"]["lower"] == coding_out["first_review_clean"]["low_95"]
    assert coding_out["first_review_clean"]["upper"] == coding_out["first_review_clean"]["high_95"]
    assert 0.65 < coding_out["first_review_clean"]["low_95"] < 0.90
    assert 0.90 < coding_out["first_review_clean"]["high_95"] <= 1.0

    bugfix_out = prof["outcomes"]["by_task_kind"]["bugfix"]
    assert bugfix_out["state"] == "unmeasured"

    # Both agent and owner projections succeed without unclassified-field ValueError
    assert agent_profiles.check_field_classes(prof) == []
    proj_agent = agent_profiles.project(prof, "agent")
    proj_owner = agent_profiles.project(prof, "owner")
    assert proj_agent["outcomes"]["by_task_kind"]["coding"]["state"] == "measured"
    assert proj_owner["outcomes"]["by_task_kind"]["bugfix"]["state"] == "unmeasured"


def test_real_outcomes_writer_cache_roundtrip_into_agent_profiles_and_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REAL non-empty outcomes written via outcomes.refresh_outcomes_cache in tmp_path reach agent_profiles and project() does not raise."""
    from backend import atomic_io, outcomes

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_registry(tmp_path)
    runs_dir = tmp_path / "runs"

    for i in range(12):
        run_doc = {
            "run_id": f"real_out_{i}",
            "timestamp": f"2026-10-{(i % 9) + 1:02d}T10:00:00Z",
            "started_at": f"2026-10-{(i % 9) + 1:02d}T10:00:00Z",
            "mock_run": False,
            "structure": {
                "meta": {"id": "team-real", "name": "Team Real"},
                "graph": {
                    "nodes": [
                        {"id": "impl", "type": "model", "agent": "claude", "model": "claude", "task_kind": "coding"},
                        {"id": "rev", "type": "model", "agent": "api-worker", "model": "api-worker", "task_kind": "verification"},
                    ],
                    "edges": [{"from": "impl", "to": "rev"}],
                },
            },
            "node_executions": [
                {
                    "node_id": "impl",
                    "node_type": "model",
                    "agent_id": "claude",
                    "model": "claude",
                    "submodel": "claude-sonnet-4-6",
                    "effort": "medium",
                    "task_kind": "coding",
                    "fanout": "off",
                    "confidence": "exact",
                    "answer_source": "stdout",
                    "status": "error" if i == 11 else "ok",
                    "duration_s": float(20 + i),
                    "cost_usd": round(0.10 + 0.01 * i, 4),
                },
                {
                    "node_id": "rev",
                    "node_type": "model",
                    "agent_id": "api-worker",
                    "model": "api-worker",
                    "submodel": "gpt-synth-1",
                    "effort": "low",
                    "task_kind": "verification",
                    "fanout": "none",
                    "confidence": "exact",
                    "answer_source": "stdout",
                    "status": "ok",
                    "duration_s": 5.0,
                    "cost_usd": 0.02,
                    "output_parsed": {"verdict": "fail" if i in (9, 10) else "pass"},
                },
            ],
        }
        atomic_io.write_json(runs_dir / f"run_real_out_{i}" / "run.json", run_doc)

    written_report = outcomes.refresh_outcomes_cache(
        runs_dir=runs_dir,
        as_of="2026-10-14T12:00:00Z",
    )
    assert (runs_dir / "cache" / "outcomes.json").is_file()
    assert "claude" in written_report["by_agent_task_kind"]

    # Load from disk cache via snapshot_data(outcomes=None)
    aa_rows, aa_date = _synthetic_aa()
    snap = agent_profiles.snapshot_data(
        usage_snapshot=_synthetic_usage(),
        benchmarks=aa_rows,
        benchmark_date=aa_date,
        computed_at="2026-10-14T12:05:00Z",
    )
    prof = agent_profiles.build("claude", snapshot=snap)

    coding_cell = prof["outcomes"]["by_task_kind"]["coding"]
    assert coding_cell["n"] == 12
    assert coding_cell["state"] == "measured"
    assert coding_cell["first_review_clean"]["n"] == 12
    assert coding_cell["first_review_clean"]["k"] == 10
    assert coding_cell["first_review_clean"]["layer"] == "run"
    assert 0.50 < coding_cell["first_review_clean"]["lower"] < coding_cell["first_review_clean"]["rate"]
    assert coding_cell["failure_rate"]["n"] == 12
    assert coding_cell["failure_rate"]["k"] == 1
    assert coding_cell["median_seconds"] == 25.5
    assert coding_cell["p90_seconds"] is not None
    assert coding_cell["median_usd_per_task"] == 0.155
    assert coding_cell["measured_share"] == 1.0

    # speed.observed and cost.observed also pick up the recorded outcomes
    assert prof["speed"]["observed"]["coding"]["median_seconds"] == 25.5
    assert prof["speed"]["observed"]["coding"]["n"] == 12
    assert prof["cost"]["observed"]["coding"]["median_usd_per_task"] == 0.155
    assert prof["cost"]["observed"]["coding"]["measured_share"] == 1.0
    assert prof["cost"]["observed"]["coding"]["n"] == 12

    assert agent_profiles.check_field_classes(prof) == []
    proj_agent = agent_profiles.project(prof, "agent")
    proj_owner = agent_profiles.project(prof, "owner")
    assert proj_agent["outcomes"]["by_task_kind"]["coding"]["first_review_clean"]["k"] == 10
    assert proj_owner["outcomes"]["by_task_kind"]["coding"]["failure_rate"]["k"] == 1

    exported = agent_profiles.export_doc("agent", snapshot=snap)
    nabla_src = next(s for s in exported["sources"] if s["id"] == "nabla")
    assert nabla_src["fetched_at"] == written_report["computed_at"]

    # Backward-compatible read when outcomes dict only has cells + generated_at (no by_agent_task_kind / computed_at)
    legacy_cells_only = {
        "schema_version": 1,
        "generated_at": written_report["generated_at"],
        "window_days": 90,
        "cells": written_report["cells"],
    }
    snap_cells_only = agent_profiles.snapshot_data(
        usage_snapshot=_synthetic_usage(),
        benchmarks=aa_rows,
        benchmark_date=aa_date,
        outcomes=legacy_cells_only,
        computed_at="2026-10-14T12:05:00Z",
    )
    prof_cells_only = agent_profiles.build("claude", snapshot=snap_cells_only)
    assert prof_cells_only["outcomes"]["by_task_kind"]["coding"]["n"] == 12
    assert prof_cells_only["speed"]["observed"]["coding"]["median_seconds"] == 25.5
    assert agent_profiles.project(prof_cells_only, "agent")["outcomes"]["by_task_kind"]["coding"]["state"] == "measured"




def _catalog_row(model_id: str) -> dict:
    return next(row for row in load_models() if row["id"] == model_id)


def _models_section(model_id: str, *, effort: str | None = None) -> dict[str, dict]:
    row = _catalog_row(model_id)
    agent = {"id": "a", "engine": {"model_id": model_id}, "harness": {"effort": effort} if effort else {}}
    return {m["submodel"]: m for m in agent_profiles._build_models_section(agent, row, computed_at="2026-12-13T00:00:00Z")}


def test_the_profile_default_effort_is_the_models_own_default_not_its_highest_level() -> None:
    """강도를 적지 않은 에이전트의 `models[].default_effort` 는 그 모델이 실제로 도는 강도다(2026-12-13 감사 P2) - 목록의 마지막(가장 높은 단계)이 아니다.
    마지막 단계를 내면 추천과 자동 배정이 아무도 고르지 않은 강도로 돈다: Codex 의 persistent · ultra 는 하위 에이전트까지 띄운다."""
    codex, claude, grok = _models_section("codex"), _models_section("claude-code"), _models_section("grok-cli")
    for row, name, usual, top in ((codex, "gpt-6.3-astra", "medium", "persistent"), (codex, "gpt-6.2-sol", "low", "ultra"),
                                  (claude, "claude-opus-5-5", "medium", "max"), (grok, "grok-4.7", "high", "xhigh")):
        assert (row[name]["default_effort"], row[name]["efforts"][-1]) == (usual, top), name
    # 어느 모델도 '가장 높은 단계라서' 기본이 되지 않는다 - 기본을 아는 모델은 그 값이고, 모르는 모델은 비운다(강도를 보내지 않는다)
    for rid in ("codex", "claude-code", "grok-cli", "kimi", "deepseek-api", "antigravity", "opencode-acp"):
        for name, m in _models_section(rid).items():
            assert m["default_effort"] is None or m["default_effort"] in m["efforts"], (rid, name)
            assert m["default_effort"] == agent_profiles.model_default_effort(_catalog_row(rid), name, m["efforts"]), (rid, name)
    assert codex["gpt-5.6-sol"]["efforts"][-1] == "ultra" and codex["gpt-5.6-sol"]["default_effort"] is None   # 기본을 모르는 옛 모델


def test_an_explicit_agent_effort_wins_and_falls_back_per_model() -> None:
    """에이전트가 적은 강도가 먼저다. 그 강도를 받지 않는 모델에서는 그 모델의 기본으로 내려간다 - 가장 높은 단계로 가지 않는다."""
    codex = _models_section("codex", effort="ultra")
    assert codex["gpt-6.3-astra"]["default_effort"] == "ultra" and codex["gpt-6.2-sol"]["default_effort"] == "ultra"
    assert "ultra" not in codex["gpt-6-luna"]["efforts"] and codex["gpt-6-luna"]["default_effort"] == "medium"
    assert _models_section("claude-code", effort="max")["claude-opus-5-5"]["default_effort"] == "max"
    assert _models_section("grok-cli", effort="not-a-level")["grok-4.7"]["default_effort"] == "high"


def test_the_model_default_effort_reads_the_catalog_pair_then_the_combo_then_the_vendor_default() -> None:
    entry = {"id": "vx", "submodels": ["m-def", "m-combo", "m-plain"], "default_submodel": "m-def", "default_effort": "low",
             "catalog": {"combos": {"m-def": {"effort_default": "high"}, "m-combo": {"effort_default": "medium"}}}}
    levels = ["low", "medium", "high", "max"]
    assert agent_profiles.model_default_effort(entry, "m-def", levels) == "low"            # 카탈로그 기본 짝이 먼저
    assert agent_profiles.model_default_effort(entry, "m-combo", levels) == "medium"       # 그 모델 조합의 기본
    assert agent_profiles.model_default_effort(entry, "m-plain", levels) is None           # 모르면 비운다 - max 가 아니다
    assert agent_profiles.model_default_effort({**entry, "effort_vendor_default": "high"}, "m-plain", levels) == "high"
    assert agent_profiles.model_default_effort({**entry, "effort_vendor_default": "ultra"}, "m-plain", levels) is None   # 받지 않는 단계
    assert agent_profiles.model_default_effort(entry, "m-combo", ["low", "high"]) is None  # 그 모델이 받는 단계가 아니면 쓰지 않는다
    assert agent_profiles.model_default_effort(entry, None, levels) is None and agent_profiles.model_default_effort({}, "m", []) is None
