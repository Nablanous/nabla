"""과제 절의 보강(D194, PRD orchestration §5.3 · 수용 기준 N2) — `[담당 풀]` 과 `[감독자]` 의 후보 줄.

풀 리더는 예전에 아이디 목록만, 감독자는 조건 · 대상 · 남은 예산만 받았다. 이제 후보마다 한 줄이 더해진다 — 담당이 실제로 돌 칸(모델 ·
강도), 사용량 상태, 그 과제 종류의 Nabla 측정, 허락된 출처의 공개 지표. **숫자는 프로필 · 결과 지표의 그 칸에서 그대로 옮긴다**(모델이
짓지 않는다) — 이 파일은 그 숫자가 같은 사실에서 따로 지은 프로필(`agent_profiles.build` → `project(..., "agent")`)과 같은지 잰다. 이용 허락이
확인되지 않은 출처(AA)의 값은 원값도 순위도 이 절에 들지 않는다(§3.5). 실제 TUI 는 띄우지 않는다(mock_headless).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import agent_profiles, assignment, outcomes, roster
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, team
from _m2_helpers import run as _run
from _optional import needs_seed_roster

LEAD = {"subtasks": "list", "final_answer": "str"}
MERGED = json.dumps({"subtasks": [], "final_answer": "merged"})

# 합성 값 — 실제 측정 · 실제 벤치마크 숫자가 아니다(D142 의 합성 행 규칙)
_WINDOW = {"label": "5h", "used_percent": 41.0, "resets_at": "2030-01-01T05:00:00Z"}
_CELL = {"n_executions": 23,
         "first_review_clean": {"rate": 0.61, "lower": 0.4123, "upper": 0.7801, "n": 23, "passes": 14, "layer": "run"},
         "failure_rate": {"rate": 0.07, "lower": 0.02, "upper": 0.19, "n": 23, "failures": 2},
         "median_seconds": {"value": 240.0}, "median_usd_per_task": {"value": 0.6}}
_PERMITTED = {"metric": "coding_index", "domain": "coding", "value": 50.25, "unit": "index", "higher_is_better": True,
              "source": "epoch", "attribution": "Epoch AI", "row": "synthetic", "submodel": None, "effort": None,
              "fetched_at": "2030-01-01T00:00:00Z", "state": "fresh"}
_UNPERMITTED = {**_PERMITTED, "value": 97.75, "source": "aa", "attribution": "Artificial Analysis"}


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


@pytest.fixture(autouse=True)
def _facts(monkeypatch):
    """codex 의 사용량 · 공개 지표를 고정한다 — 나머지 에이전트는 봉인된 기본값(모름) 그대로."""
    from backend import availability

    monkeypatch.setattr(availability, "cached_entry_status",
                        lambda entry, agent, **_kw: {"installed": True, "signed_in": "yes", "available": True, "reason": "ok"})
    real_cap, real_bench = agent_profiles._build_capacity_section, agent_profiles._build_benchmarks_section

    def _cap(agent, entry, snap, *, computed_at):
        out = real_cap(agent, entry, snap, computed_at=computed_at)
        if entry.get("id") == "codex":
            return {**out, "state": "normal", "windows": [dict(_WINDOW)], "fresh": True}
        if entry.get("id") == "kimi":
            return {**out, "state": "exhausted", "windows": [{**_WINDOW, "used_percent": 100.0}], "fresh": True}
        if entry.get("id") == "grok-cli":
            return {**out, "state": "warning", "windows": [{**_WINDOW, "used_percent": 78.0, "label": "week"}], "fresh": True}
        return out

    def _bench(agent, entry, snap):
        return [dict(_PERMITTED), dict(_UNPERMITTED)] if entry.get("id") == "codex" else real_bench(agent, entry, snap)

    monkeypatch.setattr(agent_profiles, "_build_capacity_section", _cap)
    monkeypatch.setattr(agent_profiles, "_build_benchmarks_section", _bench)


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _pool_team(assign=None) -> dict:
    worker = node("worker", is_template=True, pool=["codex", "kimi"], task_kind="coding")
    if assign:
        worker["assign"] = assign
    return team([_j("lead", LEAD), worker],
                [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
                 edge("worker", "lead", max_iterations=1)], "lead")


def _outcomes(root: Path) -> dict:
    report = {"cells": {outcomes.cell_key_str(("codex", "codex", None, None, "coding")): _CELL}}
    (root / "cache").mkdir(parents=True, exist_ok=True)
    (root / "cache" / "outcomes.json").write_text(json.dumps(report), encoding="utf-8")
    return report


def _leader_prompt(tmp_path, s) -> str:
    lead = [json.dumps({"subtasks": [{"task": "a"}], "final_answer": ""}), MERGED]
    out, _ = _run(s, tmp_path, mock_headless=True, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    return next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "lead")


def _line(prompt: str, head: str) -> str:
    return next(ln for ln in prompt.splitlines() if ln.startswith(f"- {head}"))


def _agent_profile(aid: str) -> dict:
    snap = agent_profiles.snapshot_data(outcomes={})
    return agent_profiles.project(agent_profiles.build(roster.get_agent(aid), snapshot=snap), audience="agent")


@pytest.mark.parametrize("assign", [None, "auto"])
@needs_seed_roster
def test_the_pool_lines_carry_the_profiles_numbers(tmp_path, assign):
    report = _outcomes(tmp_path)
    prompt = _leader_prompt(tmp_path, _pool_team(assign))
    line = _line(prompt, "codex")
    prof = _agent_profile("codex")
    window = prof["capacity"]["windows"][0]
    assert f"사용량 {prof['capacity']['state']}({window['label']} {window['used_percent']:g}%)" in line
    cell = outcomes.get_cell(report, agent="codex", model="codex", submodel=None, effort=None, task_kind="coding")
    box = cell["first_review_clean"]
    assert f"coding 첫 리뷰 통과 하한 {box['lower']}(n={box['n']}, Nabla 측정)" in line
    allowed = next(b for b in prof["benchmarks"] if b["metric"] == "coding_index")
    assert f"허락된 공개 지표 coding_index {allowed['value']}({allowed['source']})" in line


@needs_seed_roster
def test_values_from_a_source_without_permission_never_reach_the_brief(tmp_path):
    prompt = _leader_prompt(tmp_path, _pool_team("auto"))
    assert str(_UNPERMITTED["value"]) not in prompt
    assert "(aa)" not in prompt and "Artificial Analysis" not in prompt
    assert all(b["source"] != "aa" for b in _agent_profile("codex")["benchmarks"]), "에이전트 청중의 프로필에도 없다"


def test_an_exhausted_candidate_says_when_it_comes_back(tmp_path):
    line = _line(_leader_prompt(tmp_path, _pool_team("auto")), "kimi")
    assert line.startswith("- kimi") and f"지금 못 씀(사용량 소진, 리셋 {_WINDOW['resets_at']})" in line


@pytest.mark.parametrize("why,word", [("plan_inactive", "구독이 멈춤"), ("account_refused", "로그인이 거절됨")])
def test_a_candidate_whose_account_is_turned_away_is_not_called_used_up(tmp_path, monkeypatch, why, word):
    """멈춘 구독과 거절된 로그인은 리셋이 풀지 않는다 - 리더가 리셋을 기다리지 않게 그 말을 적는다."""
    measured = agent_profiles._build_capacity_section

    def _turned_away(agent, entry, snap, *, computed_at):
        out = measured(agent, entry, snap, computed_at=computed_at)
        return {**out, "why": why} if entry.get("id") == "kimi" else out

    monkeypatch.setattr(agent_profiles, "_build_capacity_section", _turned_away)
    line = _line(_leader_prompt(tmp_path, _pool_team("auto")), "kimi")
    assert f"지금 못 씀({word})" in line and "소진" not in line and "리셋" not in line


def test_leader_mode_lines_leave_out_the_auto_assign_filters(tmp_path, monkeypatch):
    """리더 모드의 줄은 이름으로 적어도 소용없는 사유만 말한다 — 자동 배정의 정책 · 팬아웃 거름은 그 모드의 것이다."""
    monkeypatch.setattr(assignment, "pool_drop_reason", lambda facts, *, policy=None, fallback=False: (
        None if fallback else {"code": "policy_blocked", "detail": "cloud", "message": "Cloud agents run only when you name them"}))
    leader = _line(_leader_prompt(tmp_path / "leader", _pool_team()), "codex")
    auto = _line(_leader_prompt(tmp_path / "auto", _pool_team("auto")), "codex")
    assert "정책상" not in leader and "정책상 자동으로는 고르지 않는다" in auto


def test_the_template_line_marks_the_default_assignee(tmp_path):
    prompt = _leader_prompt(tmp_path, _pool_team("auto"))
    assert any(ln.startswith("- claude-code(기본 담당") for ln in prompt.splitlines())
    assert "적지 않거나 `auto` 로 적으면 Nabla 가 근거로 고르고" in prompt


def test_the_supervisor_brief_adds_each_workers_usage_word(tmp_path):
    s = team(
        [_j("manager", {"next": "builder|checker|done"}, dispatch=True), node("builder", model={"id": "grok-cli"}),
         node("checker", model={"id": "codex"}), node("done_node")],
        [edge("manager", "builder", condition="output.next == 'builder'"),
         edge("manager", "checker", condition="output.next == 'checker'"),
         edge("manager", "done_node", condition="output.next == 'done'"),
         edge("builder", "manager", max_iterations=2), edge("checker", "manager", max_iterations=2)],
        "done_node")
    script = {"manager": [json.dumps({"next": "done"})]}
    out, _ = _run(s, tmp_path, mock_headless=True, factory=lambda e: MockAdapter(e, scripted=script))
    prompt = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "manager")
    builder = next(ln for ln in prompt.splitlines() if "→ builder" in ln)
    checker = next(ln for ln in prompt.splitlines() if "→ checker" in ln)
    assert "(담당 · 사용량 warning)" in builder and "(담당 · 사용량 normal)" in checker
