"""최종 노드가 루프 안에 있는 팀 — 루프가 그 노드로 돌아와 끝나면 그 노드의 마지막 답이 최종 답이다 (D137 · D139).

감독자(`dispatch`)가 최종 노드면 `done` 을 고르는 순간(그쪽 엣지가 없다) 루프가 끝나고 감독자의 final_answer 가 나간다.
순차 스폰(`spawn.sequential`)의 단계들은 앞 단계 결과를 이어받은 뒤 집계 루프로 계획자에게 돌아오고, 계획자의 마무리가
최종 답이다. 감독자 규칙 자체(담당 전환 · 예산 · 정체 · 재개)는 `test_dispatch_loop.py`, 순차 스폰 자체는 `test_loop_toggles.py`
가 잰다 — 거기 팀은 끝을 따로 맡는 노드(finish · report)가 있어 이 모양을 보지 않는다. 팀은 `tests/_teams.py` 의 인라인 팀이다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import run
from _teams import step_plan, supervisor


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 어떤 노드도 mock 이 아니라 실제 TUI(PtySession)로 새지 않게."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


def _go(struct, tmp_path, scripted=None):
    return run(struct, tmp_path, mock_headless=True, factory=lambda e: MockAdapter(e, scripted=scripted))


def _order(out):
    return [e["node"] for e in out["node_executions"]]


def _prompt(out, nid, i=0):
    return [e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid][i]


def test_supervisor_switches_workers_until_done(tmp_path):
    m = lambda nxt, fa="": json.dumps({"next": nxt, "instruction": f"do {nxt}", "final_answer": fa})
    out, _ = _go(supervisor(), tmp_path, {
        "manager": [m("builder"), m("checker"), m("builder"), m("checker"), m("done", "FINAL")],
        "builder": ["v1", "v2"], "checker": ["FAIL: fix x", "PASS"]})
    assert out["status"] == "completed"
    assert _order(out) == ["manager", "builder", "manager", "checker", "manager", "builder", "manager",
                           "checker", "manager"]
    assert out["final_output"] == "FINAL"
    assert out["outcome"]["unresolved"] == []
    assert "v1" in _prompt(out, "checker"), "검증 담당은 작성본을 본다"


def test_supervisor_walks_its_options_on_the_default_mock(tmp_path):
    """mock 인스턴스(스크립트 없음)에서도 감독자가 담당을 바꿔 가며 돌다 끝난다 — 화면에서 모델 없이 볼 수 있게."""
    out, _ = _go(supervisor(), tmp_path)
    assert out["status"] == "completed"
    assert _order(out) == ["manager", "builder", "manager", "checker", "manager"]
    assert out["outcome"]["unresolved"] == []


def test_step_plan_passes_earlier_steps_forward(tmp_path):
    plan = json.dumps({"steps": ["schema", "api", "ui"], "final_answer": ""})
    done = json.dumps({"steps": [], "final_answer": "shipped"})
    out, _ = _go(step_plan(), tmp_path, {"planner": [plan, done], "executor": ["S-0", "S-1", "S-2"]})
    assert out["status"] == "completed"
    assert "S-0" in _prompt(out, "executor#2") and "S-1" in _prompt(out, "executor#2")
    assert out["final_output"] == "shipped"
