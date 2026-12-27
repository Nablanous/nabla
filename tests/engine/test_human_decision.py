"""사람의 거절은 결정이지 실패가 아니다 (D121 — D116 열린 정책 b 의 뒷절).

예전엔 human 노드 거절이 그 노드를 `failed` 로 적어 run 이 failed 였고(abort), skip 정책이면 거절된 인계가 조건 없는 하류로
그대로 흘러 run 이 completed 였다. 엣지 게이트 거절은 stopped·`reason: rejected` 라 같은 사람의 같은 말이 두 뜻이었다.

지금:
  - human 노드의 거절은 status `ok` 에 결정 출력(`rejected: …`·`{"decision": "rejected"}`)을 남긴다.
  - 나가는 엣지의 조건이 그 결정을 받아 가면(정방향 분기든 되돌림 루프든) run 은 계속된다 — `on_node_failure` 와 무관하다.
  - 받아 가는 조건이 없으면 게이트 거절과 같이 run 을 `stopped`·`reason: rejected` 로 멈춘다(하류를 거절된 인계로 돌리지 않는다).
  - 재개: 받아 간 거절은 복원하고, 멈춘 거절은 복원하지 않는다(그 자리에서 다시 묻는다).
  - validator: 결정을 볼 수 없는 조건(오타 난 결정 낱말·없는 필드·결정 낱말에 없는 표지)은 WARNING.
"""
from __future__ import annotations

import asyncio

from backend.executor import team_runner
from backend.executor.adapters.mock import MockAdapter
from backend.schema import validator
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, events_of, make_runner, node, team


def _human(nid: str = "review", prompt: str = "Ship it?") -> dict:
    return {"id": nid, "kind": "human", "prompt": prompt}


def _branching(publish_cond="output.decision == 'approved'", revise_cond="output.decision == 'rejected'", policy=None):
    """draft → review(사람) → publish(승인) | revise(거절)."""
    s = team([node("draft"), _human(), node("publish"), node("revise")],
             [edge("draft", "review"), edge("review", "publish", condition=publish_cond),
              edge("review", "revise", condition=revise_cond)],
             "publish", policy=policy)
    s["graph"]["final_outputs"] = ["publish", "revise"]
    return s


def _looping():
    """writer → review(사람) → publish. 거절이면 review→writer 로 되돌려 다시 쓰고 다시 묻는다(상한 3)."""
    return team([node("writer"), _human(), node("publish")],
                [edge("writer", "review"),
                 edge("review", "writer", condition="output.decision == 'rejected'", max_iterations=3),
                 edge("review", "publish", condition="output.decision == 'approved'")],
                "publish")


def _straight(policy=None):
    """planner → gate(사람) → implementer — 조건 없는 인계(거절을 받아 가는 길이 없다)."""
    return team([node("planner"), _human("gate", "Approve the plan?"), node("implementer")],
                [edge("planner", "gate"), edge("gate", "implementer")], "implementer", policy=policy)


def _answering(struct, tmp_path, answers, **kw):
    r = make_runner(struct, tmp_path, human_policy="wait", **kw)
    asked: list[str] = []

    def cb(t, d):
        if t == "approval_required":
            asked.append(d["node"])
            ok, text = answers.pop(0) if answers else (True, None)
            r.resolve_human(d["node"], ok, text)

    r.event_cb = cb
    return asyncio.run(r.run()), r, asked


def _ran(out) -> list[str]:
    return [e["node"] for e in out["node_executions"]]


def _prompts(out, nid) -> list[str]:
    return [e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid]


# ── 받아 가는 조건이 있으면 run 은 계속된다 ─────────────────────────────

def test_a_rejection_a_branch_takes_continues_the_run_under_abort(tmp_path):
    out, r, asked = _answering(_branching(), tmp_path, [(False, "numbers wrong")])
    assert out["status"] == "completed", "받아 가는 분기가 있는 거절이 run 을 실패로 만들었다(예전: failed)"
    assert "revise" in _ran(out) and "publish" not in _ran(out)
    rec = next(e for e in out["node_executions"] if e["node"] == "review")
    assert rec["status"] == "ok" and "error" not in rec
    assert rec["output_parsed"] == {"decision": "rejected", "comment": "numbers wrong"}
    assert out["node_states"]["review"]["state"] == "done" and out["node_states"]["review"]["reason"] == "rejected"
    assert "rejected: numbers wrong" in _prompts(out, "revise")[0]
    end = next(e for e in events_of(r) if e["event"] == "node_end" and e["node"] == "review")
    assert end["status"] == "ok" and end["decision"] == "rejected" and end.get("error") is None


def test_a_text_predicate_takes_the_rejection_too(tmp_path):
    s = _branching("text contains 'approved'", "text contains 'rejected'")
    out, _, _ = _answering(s, tmp_path, [(False, "approved? no")])
    assert out["status"] == "completed"
    assert "revise" in _ran(out) and "publish" not in _ran(out)


def test_a_rejection_a_loop_takes_reworks_and_asks_again(tmp_path):
    out, r, asked = _answering(_looping(), tmp_path, [(False, "tighten the intro"), (True, "good")])
    assert asked == ["review", "review"]
    assert out["status"] == "completed", out["status"]
    assert _ran(out) == ["writer", "review", "writer", "review", "publish"]
    assert out["loop_counts"] == {"review->writer": 1}
    assert "tighten the intro" in _prompts(out, "writer")[1], "거절 코멘트가 재작업 입력에 없다"
    assert not out["outcome"]["unresolved"]


# ── 받아 가는 조건이 없으면 멈춘다 ─────────────────────────────────────

def test_a_rejection_nothing_takes_stops_the_run_even_under_skip(tmp_path):
    """skip 정책은 **실패**를 건너뛰게 하는 것이다 — 거절은 실패가 아니므로 skip 이어도 거절된 인계를 하류로 넘기지 않는다.
    예전엔 skip 이면 implementer 가 `rejected: …` 를 입력으로 받아 돌고 run 이 completed 였다."""
    out, r, _ = _answering(_straight(policy={"on_node_failure": "skip"}), tmp_path, [(False, "wrong approach")])
    assert out["status"] == "stopped"
    assert "implementer" not in _ran(out), "거절된 인계로 하류가 돌았다"
    st = out["node_states"]["gate"]
    assert (st["state"], st["reason"]) == ("stopped", "rejected")
    assert out["outcome"]["stopped_by_user"] is False
    assert next(e for e in out["node_executions"] if e["node"] == "gate")["status"] == "ok"
    starts = [e["node"] for e in events_of(r) if e["event"] == "node_start"]
    ends = [e["node"] for e in events_of(r) if e["event"] == "node_end"]
    assert sorted(starts) == sorted(ends), "시작마다 끝이 짝지어져야 한다(불변식 6)"


def test_an_approval_is_unchanged(tmp_path):
    out, r, _ = _answering(_straight(), tmp_path, [(True, "go")])
    assert out["status"] == "completed" and "implementer" in _ran(out)
    st = out["node_states"]["gate"]
    assert (st["state"], st["reason"]) == ("done", None)
    end = next(e for e in events_of(r) if e["event"] == "node_end" and e["node"] == "gate")
    assert end["status"] == "ok" and end["decision"] == "approved"


# ── 재개 ────────────────────────────────────────────────────────────────

def test_resume_asks_again_after_a_rejection_that_stopped_the_run(tmp_path):
    """멈춘 거절은 복원하지 않는다 — 복원하면 조건 없는 하류가 거절된 인계로 돈다. 재개는 그 자리에서 다시 묻는다."""
    first, _, _ = _answering(_straight(), tmp_path / "a", [(False, "not yet")])
    assert first["status"] == "stopped"
    again, r2, asked = _answering(_straight(), tmp_path / "b", [(True, "now go")], resume_from=first)
    assert "gate" not in r2._resume_skip
    assert asked == ["gate"]
    assert again["status"] == "completed"
    assert _ran(again) == ["gate", "implementer"]
    assert "now go" in _prompts(again, "implementer")[0]


def test_resume_keeps_a_rejection_a_branch_took(tmp_path):
    """받아 간 거절은 결정이 끝난 노드다 — 재개는 다시 묻지 않고 그 결정으로 이어 간다(예전엔 failed 기록이라 다시 물었다)."""
    first, _, _ = _answering(_branching(), tmp_path / "a", [(False, "redo")],
                             factory=lambda e: MockAdapter(e, fail_nodes={"revise"}))
    assert first["status"] == "failed"
    again, r2, asked = _answering(_branching(), tmp_path / "b", [], resume_from=first)
    assert asked == [], "받아 간 거절을 재개가 다시 물었다"
    assert "review" in r2._resume_skip
    assert again["status"] == "completed" and _ran(again) == ["revise"]


# ── validator ───────────────────────────────────────────────────────────

def _warnings(struct) -> str:
    res = validate_structure(struct, registry_dir=REGISTRY)
    assert res.valid, res.errors
    return "\n".join(res.warnings)


def test_the_validator_warns_about_conditions_that_never_see_a_decision():
    typo = _warnings(_branching(revise_cond="output.decision == 'reject'"))
    assert "'reject' never matches" in typo and "stops the run" in typo
    marker = _warnings(_branching("text contains 'LGTM'", "text not contains 'LGTM'"))
    assert marker.count("sees only the decision word") == 2
    field = _warnings(_branching(revise_cond="output.verdict != 'pass'"))
    assert "output.verdict is never set" in field


def test_the_validator_is_quiet_about_conditions_that_see_the_decision():
    for pub, rev in (("output.decision == 'approved'", "output.decision != 'approved'"),
                     ("text contains 'approve'", "text contains 'reject'"),
                     ("output.decision == 'approved'", "output.comment != ''")):
        assert "human node" not in _warnings(_branching(pub, rev)), (pub, rev)


def test_the_validator_and_the_runner_share_the_decision_words():
    assert validator._HUMAN_DECISIONS == team_runner.HUMAN_DECISIONS
