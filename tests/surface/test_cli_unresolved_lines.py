"""CLI 의 미해결 경고 줄 — 루프·게이트·분기를 각자의 말로 적는다(D116).

엔진이 루프 말고도 미해결을 적게 되면서(`kind: gate` — 거절한 인계가 재검증을 못 넘어 게이트 타깃이 안 돌았다,
`kind: branch` — 판정을 못 읽어 분기가 닫혔다) 옛 문구는 "0/None rework rounds" 를 찍었다. 이 줄들은 `⚠` 로 시작해
rocket-designer 가 파싱하는 `▸ ✓ ✗ ↺` 계약 밖이다.
"""
from __future__ import annotations

import re

from backend.cli import _unresolved_lines

_CONTRACT = [re.compile(r"^▸\s+(\S+)\s+(?:시작|start)\b"),
             re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)"),
             re.compile(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")]


def _lines(*unresolved: dict) -> list[str]:
    return _unresolved_lines({"outcome": {"unresolved": list(unresolved)}})


def test_loop_line_keeps_rounds_and_verdict():
    (line,) = _lines({"checker": "verifier", "iterations": 3, "max_iterations": 3, "last_verdict": "fail",
                      "failed_items": ["units"]})
    assert "3/3 rework rounds" in line and "last verdict=fail" in line and "units" in line


def test_unbounded_loop_has_no_none_cap():
    (line,) = _lines({"checker": "verifier", "iterations": 5, "max_iterations": None, "last_verdict": "fail"})
    assert "None" not in line and "after 5 rework rounds" in line


def test_gate_and_branch_have_their_own_wording():
    gate, branch = _lines(
        {"kind": "gate", "checker": "verifier", "target": "concept", "iterations": 0, "max_iterations": None,
         "gap": "the approver rejected this handoff"},
        {"kind": "branch", "checker": "router", "target": None, "iterations": 0, "max_iterations": None,
         "gap": "answer was scraped from the screen"},
    )
    assert gate.startswith("⚠ Handoff rejected") and "'concept' was not run" in gate and "None" not in gate
    assert branch.startswith("⚠ Branch not taken") and "'router'" in branch and "None" not in branch


def test_dispatch_has_its_own_wording():
    (line,) = _lines({"kind": "dispatch", "checker": "manager", "target": "builder", "iterations": 4,
                      "max_iterations": 3, "gap": "'manager' picked 'builder' again but its budget is used up"})
    assert line.startswith("⚠ Dispatch not finished") and "'manager'" in line and "4 round(s)" in line
    assert "budget" in line and "rework rounds" not in line


def test_warning_lines_stay_outside_the_stderr_contract():
    lines = _lines({"checker": "v", "iterations": 1, "max_iterations": 1},
                   {"kind": "gate", "checker": "v", "target": "t"}, {"kind": "branch", "checker": "r"},
                   {"kind": "dispatch", "checker": "m", "iterations": 2})
    for line in lines:
        assert not any(rx.match(line) for rx in _CONTRACT), line
