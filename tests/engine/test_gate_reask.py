"""게이트는 넘길 인계가 바뀌면 다시 묻는다 (D120 — D116 열린 정책 b 를 닫는다).

예전엔 게이트가 그 노드로 처음 들어올 때 한 번만 섰고 루프 재실행에서는 다시 묻지 않았다(D109) — 계획-구현-검증 팀
(`tests/_teams.py` 의 `plan_build_verify`)의 재계획(reviewer → planner)이 사람의 재승인 없이 builder 로 갔다. 지금은 게이트가
승인한 인계 전문의 해시를 기억하고, 같은 게이트를 다시 지날 때 인계가 달라졌으면 다시 묻고 같으면 묻지 않는다(승인 코멘트는
그대로 다시 쓴다).

여기서 잠그는 것:
  - 재계획으로 명세가 바뀌면 다시 묻는다 — 재질문은 그 회차의 게이트 파일(`builder-3.md`)에 새 명세를 쓴다
  - 명세가 같으면 다시 묻지 않는다 · 교정 회차(명세 그대로)도 묻지 않고 승인 코멘트를 다시 싣는다
  - 재질문을 거절하면: 되돌릴 루프가 없으면 run stopped · 타깃 rejected — 재개는 승인을 복원하지 않고 다시 묻는다
  - 루프 본문 안의 재질문을 거절해 되돌렸는데 재검증을 못 넘으면(게이트가 닫히면) run 을 멈춘다(빈 입력으로 이어 돌지 않는다)
  - 재질문을 기다리는 동안의 정지는 stopped 다
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.composite import resolve_agents
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, make_runner, node, team
from _teams import plan_build_verify


def _pbv() -> dict:
    return resolve_agents(plan_build_verify())


SPEC = json.dumps({"goal": "same goal", "plan": ["step"], "files": ["f.py"], "acceptance_criteria": ["c"],
                   "risks": ["r"]})
APPROVE = json.dumps({"verdict": "approve", "reasons": ["ok"], "final_answer": "done"})


class Seen(MockAdapter):
    def __init__(self, entry, seen, **kw):
        super().__init__(entry, **kw)
        self._seen = seen

    async def call(self, prompt, node_spec, ws, **kw):
        self._seen.setdefault(node_spec["id"], []).append(prompt)
        return await super().call(prompt, node_spec, ws, **kw)


def _answering(struct, tmp_path, answers, *, scripted=None, factory=None, **kw):
    """사람의 답을 순서대로 준다 — 답이 떨어지면 승인. 답이 `"stop"` 이면 그 질문에서 정지를 요청한다."""
    seen: dict = {}
    r = make_runner(struct, tmp_path, human_policy="wait",
                    factory=factory or (lambda e: Seen(e, seen, scripted=scripted)), **kw)
    asks: list[dict] = []

    def cb(t, d):
        if t != "approval_required":
            return
        asks.append(d)
        a = answers.pop(0) if answers else (True, None)
        if a == "stop":
            r.request_stop()
        else:
            r.resolve_human(d["node"], *a)

    r.event_cb = cb
    return asyncio.run(asyncio.wait_for(r.run(), timeout=30)), r, asks, seen


def _ran(out) -> list[str]:
    return [e["node"] for e in out["node_executions"]]


# ── 바뀌면 묻고, 같으면 안 묻는다 ────────────────────────────────────────

def test_a_replan_that_changes_the_spec_asks_for_approval_again(tmp_path):
    out, r, asks, _ = _answering(_pbv(), tmp_path, [])
    assert out["status"] == "completed", out["status"]
    assert _ran(out) == ["planner", "builder", "verifier", "builder", "verifier", "reviewer",
                         "planner", "builder", "verifier", "reviewer"]
    # 첫 질문(1회차)과 재계획 뒤의 재질문(builder 3회차) — 교정 회차(2회차)는 명세가 그대로라 묻지 않는다
    assert [(a["node"], a["iteration"], a["edge"]) for a in asks] == [
        ("builder", 1, "planner->builder"), ("builder", 3, "planner->builder")], asks
    files = [Path(a["context_path"]) for a in asks]
    assert [p.name for p in files] == ["builder-1.md", "builder-3.md"]
    assert "planner:goal#0" in files[0].read_text(encoding="utf-8")
    assert "planner:goal#1" in files[1].read_text(encoding="utf-8"), "재질문이 새 명세를 보여 주지 않았다"


def test_a_replan_with_the_same_spec_is_not_asked_again(tmp_path):
    out, _, asks, _ = _answering(_pbv(), tmp_path, [], scripted={"planner": [SPEC]})
    assert out["status"] == "completed"
    assert out["loop_counts"] == {"verifier->builder": 1, "reviewer->planner": 1}
    assert [(a["node"], a["iteration"]) for a in asks] == [("builder", 1)]


def test_an_approval_comment_rides_along_with_the_handoff_it_approved(tmp_path):
    """교정 회차는 명세(인계)가 그대로라 묻지 않는다 — 그 인계를 승인하며 남긴 코멘트는 다시 과제 절로 간다. 예전엔 첫 회차에만
    실려, 새 대화로 도는 builder 는 교정 회차에서 승인자의 지시를 잃었다."""
    out, _, asks, seen = _answering(_pbv(), tmp_path, [(True, "use pytest, not unittest")],
                                    scripted={"planner": [SPEC]})
    assert out["status"] == "completed" and len(asks) == 1
    builder = seen["builder"]
    assert len(builder) == 3
    assert all("[승인자 코멘트]\nuse pytest, not unittest" in p for p in builder), "승인한 인계의 코멘트가 빠졌다"


# ── 거절 · 재개 · 정지 ───────────────────────────────────────────────────

def test_rejecting_the_re_ask_stops_the_run_and_resume_asks_again(tmp_path):
    first, _, asks, _ = _answering(_pbv(), tmp_path / "a", [(True, None), (False, "the new plan drops the tests")])
    assert len(asks) == 2
    assert first["status"] == "stopped"
    st = first["node_states"]["builder"]
    assert (st["state"], st["reason"]) == ("stopped", "rejected")
    # 거절한 재계획 뒤로는 아무것도 돌지 않았다 — planner 의 v2 가 마지막 기록이다
    assert _ran(first)[-1] == "planner"

    # 재개는 승인 기억을 복원하지 않는다 — v2 명세를 다시 묻고, 승인하면 이어 간다
    again, r2, asks2, _ = _answering(_pbv(), tmp_path / "b", [], scripted={"reviewer": [APPROVE]}, resume_from=first)
    assert "planner" in r2._resume_skip and "builder" not in r2._resume_skip
    assert [(a["node"], a["edge"]) for a in asks2] == [("builder", "planner->builder")]
    assert "planner:goal#1" in Path(asks2[0]["context_path"]).read_text(encoding="utf-8")
    assert again["status"] == "completed" and not again["outcome"]["unresolved"]


def test_a_stop_while_the_re_ask_waits_ends_as_stopped(tmp_path):
    out, _, asks, _ = _answering(_pbv(), tmp_path, [(True, None), "stop"])
    assert len(asks) == 2 and asks[1]["iteration"] == 3
    assert out["status"] == "stopped" and out["outcome"]["stopped_by_user"] is True
    assert _ran(out)[-1] == "planner"


V = {"verdict": "pass|fail", "feedback": "str"}


def _verdict(v: str, fb: str) -> str:
    return json.dumps({"verdict": v, "feedback": fb})


def test_a_gate_that_closes_inside_a_loop_body_stops_the_run(tmp_path):
    """바깥 루프(r→p)가 게이트 타깃 t 를 다시 부르기 전에 재질문하고, 사람이 거절해 되돌린(v→p) 인계가 재검증을 못 넘으면 게이트가
    닫힌다(E-1). 루프 본문 안이라 t 만 건너뛸 수 없다 — 뒤 본문(r)이 t 의 옛 출력으로 돈다. run 을 멈춘다."""
    s = team([node("p"), node("v", output_contract="structured_json", output_schema=V), node("t"),
              node("r", output_contract="structured_json",
                   output_schema={"verdict": "approve|replan", "reasons": "list", "final_answer": "str"})],
             [edge("p", "v"),
              edge("v", "p", condition="output.verdict != 'pass'", max_iterations=3),
              edge("v", "t", condition="output.verdict == 'pass'", approval=True),
              edge("t", "r"),
              edge("r", "p", condition="output.verdict != 'approve'", max_iterations=1)], "r")
    scripted = {"v": [_verdict("fail", "f0"), _verdict("pass", "ok 1"), _verdict("pass", "ok 2"),
                      _verdict("fail", "f3"), _verdict("fail", "f4"), _verdict("fail", "f5")]}
    out, _, asks, _ = _answering(s, tmp_path, [(True, None), (False, "not this one")], scripted=scripted)
    assert [(a["node"], a["iteration"]) for a in asks] == [("t", 1), ("t", 2)]
    assert out["status"] == "stopped"
    st = out["node_states"]["t"]
    assert (st["state"], st["reason"]) == ("stopped", "rejected")
    assert _ran(out).count("t") == 1 and _ran(out).count("r") == 1, "닫힌 게이트 뒤로 본문이 이어 돌았다"
    assert any(u.get("kind") == "gate" and u.get("target") == "t" for u in out["outcome"]["unresolved"])


class SpecWriter(MockAdapter):
    """writer 는 회차마다 **같은 답**을 내고 같은 이름의 산출물(spec.md)을 쓴다 — 내용은 `same` 이 아니면 회차마다 다르다."""

    def __init__(self, entry, same: bool):
        super().__init__(entry)
        self._same, self._n = same, 0

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "writer":
            self._n += 1
            d = Path(ws) / "artifacts"
            d.mkdir(exist_ok=True)
            (d / "spec.md").write_text("spec v1" if self._same else f"spec v{self._n}", encoding="utf-8")
            return AdapterResult(text="wrote spec.md", duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _spec_team():
    return team([node("writer"), node("pub"),
                 node("rev", output_contract="structured_json",
                      output_schema={"verdict": "approve|replan", "reasons": "list", "final_answer": "str"})],
                [edge("writer", "pub", approval=True), edge("pub", "rev"),
                 edge("rev", "writer", condition="output.verdict != 'approve'", max_iterations=1)], "rev")


def test_an_artifact_whose_content_changed_is_asked_again(tmp_path):
    """전문에는 산출물 **경로**만 있다 — 답이 같아도 타깃이 파일로 받는 산출물의 내용이 바뀌었으면 승인한 인계가 아니다."""
    out, _, asks, _ = _answering(_spec_team(), tmp_path / "a", [], factory=lambda e: SpecWriter(e, same=False))
    assert out["status"] == "completed"
    assert [(a["node"], a["iteration"]) for a in asks] == [("pub", 1), ("pub", 2)]
    same, _, asks2, _ = _answering(_spec_team(), tmp_path / "b", [], factory=lambda e: SpecWriter(e, same=True))
    assert same["status"] == "completed"
    assert [(a["node"], a["iteration"]) for a in asks2] == [("pub", 1)], "산출물 이름·내용·답이 그대로인데 다시 물었다"


def test_the_first_ask_still_happens_once_per_entry(tmp_path):
    """게이트가 없는 재실행·같은 인계에는 사람을 부르지 않는다 — 조건 루프가 여러 번 돌아도 게이트 밖 노드는 조용하다."""
    s = team([node("coder"), node("checker", output_contract="structured_json", output_schema=V), node("pub")],
             [edge("coder", "checker"), edge("checker", "coder", condition="output.verdict != 'pass'", max_iterations=3),
              edge("checker", "pub", approval=True)], "pub")
    out, r, asks, _ = _answering(s, tmp_path, [])
    assert out["status"] == "completed"
    assert [a["node"] for a in asks] == ["pub"]
    assert [e["event"] for e in events_of(r)].count("approval_required") == 1
