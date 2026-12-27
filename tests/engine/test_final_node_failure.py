"""skip 정책이어도 확정된 최종 노드가 실패하면 run 은 failed 다 (2차 감사 V2-E-2, D116).

skip 은 **중간** 노드의 실패를 건너뛰는 정책이다. 예전엔 최종 노드(종합자·심사자)가 403 으로 실패해도 그 출력이 outputs 에
있기만 하면(빈 문자열) completed·종료 코드 0 이었다 — 당시 출하 프리셋 5종(best_of_n·debate·mixture_of_agents·llm_blender·
storm_lite)이 모두 skip 이라 구독이 만료된 종합자의 빈 답을 rocket-designer 가 성공으로 받았다. 기준선 a9f421c 도 같았다.
프리셋은 없어졌고, 같은 모양을 `tests/_teams.py` 의 인라인 빌더로 짓는다. mixture_of_agents 는 best_of_n 과 위상이 같아서
(병렬 후보 셋 → 합류 노드 하나, skip) 뺐다.
"""
from __future__ import annotations

import pytest

from backend import cli, ended_sign_ins
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team
from _teams import best_of_n, debate, hierarchy, llm_blender, map_reduce


def _spawn_leader() -> dict:
    """옛 storm_lite 의 모양 — 스폰한 인스턴스를 모아 쓰는 리더가 최종 노드다. hierarchy 에 skip 정책을 건다."""
    s = hierarchy(sid="spawn_leader")
    s["policy"]["on_node_failure"] = "skip"
    return s


# 최종 노드가 서로 다른 자리에 있는 skip 팀들
SKIP_TEAMS = {
    "best_of_n": best_of_n,         # 병렬 후보 → 심사자(judge)
    "debate": debate,               # 2라운드 병렬 그룹 → 종합자(synthesizer)
    "llm_blender": llm_blender,     # 구조화(ranker) + 산문 입력을 받는 융합자(fuser)
    "spawn_leader": _spawn_leader,  # 스폰 리더(leader)
    "map_reduce": map_reduce,       # 스폰 인스턴스 → 취합자(reducer)
}


class FinalDies(MockAdapter):
    def __init__(self, entry, final):
        super().__init__(entry)
        self._final = final

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == self._final:
            return AdapterResult(text="", duration=0.0, ok=False, error="403 Forbidden: subscription expired")
        return await super().call(prompt, node_spec, ws, **kw)


def _exit_code(out: dict) -> int:
    return 0 if (out["status"] == "completed" and not cli._unresolved_lines(out)) else 1


@pytest.mark.parametrize("name", list(SKIP_TEAMS))
def test_a_failed_final_node_fails_the_run_even_under_skip(tmp_path, name):
    s = SKIP_TEAMS[name]()
    assert s["policy"]["on_node_failure"] == "skip", "이 테스트의 전제(skip 정책)가 바뀌었다"
    final = s["graph"]["final_output"]
    out, _ = run(s, tmp_path, factory=lambda e: FinalDies(e, final), human_policy="auto_approve")
    last = [e for e in out["node_executions"] if e["node"] == final][-1]
    assert last["status"] == "failed"
    assert "failure_class" not in last and "retryable" not in last
    assert {"kind": "adapter_failure", "node": final, "reason": "failure_class=auth, retryable=false"} in out["warnings"]
    assert out["status"] == "failed" and _exit_code(out) == 1, (name, out["status"])


def test_a_member_whose_sign_in_the_server_ended_tells_the_sign_in_check(tmp_path, monkeypatch):
    """다음 실행이 같은 자리에서 또 실패하지 않게, 회사의 서버가 한 말을 상태 판정에 넘긴다(D846). 다른 까닭의 실패는 넘기지 않는다."""
    told: list[tuple] = []
    monkeypatch.setattr(ended_sign_ins, "note_run", lambda *args: told.append(args))
    said = "Your access token could not be refreshed because your refresh token was revoked. Please log out and sign in again."

    class Ended(FinalDies):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] in ("gen_a", "gen_b"):
                return AdapterResult(text="", duration=0.0, ok=False, error=said if node_spec["id"] == "gen_a" else "Connection reset by peer")
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("gen_a"), node("gen_b"), node("judge")], [edge("gen_a", "judge"), edge("gen_b", "judge")], "judge",
             policy={"on_node_failure": "skip", "retry_per_node": 0})
    run(s, tmp_path, factory=lambda e: Ended(e, None))
    assert [(error, seconds >= 0) for _, error, seconds in told] == [(said, True)]


def test_a_failed_middle_node_still_skips(tmp_path):
    """중간 노드의 skip 의미는 그대로다 — 후보 하나가 죽어도 심사자가 살아 있으면 completed."""
    s = team([node("gen_a"), node("gen_b"), node("judge")], [edge("gen_a", "judge"), edge("gen_b", "judge")], "judge",
             policy={"on_node_failure": "skip", "retry_per_node": 0})
    out, _ = run(s, tmp_path, factory=lambda e: FinalDies(e, "gen_b"))
    assert out["status"] == "completed"
    assert [e["status"] for e in out["node_executions"] if e["node"] == "gen_b"] == ["failed"]


def test_the_first_candidate_that_ran_is_the_one_judged(tmp_path):
    """D33 후보 규칙을 적용한 **뒤**의 최종 노드를 본다 — 분기로 건너뛴 후보는 판정 대상이 아니다."""
    V = {"route": "a|b"}
    s = team([node("router", output_contract="structured_json", output_schema=V), node("A"), node("B")],
             [edge("router", "A", condition="output.route == 'a'"), edge("router", "B", condition="output.route == 'b'")],
             "A", policy={"on_node_failure": "skip", "retry_per_node": 0})
    s["graph"]["final_outputs"] = ["B", "A"]
    out, _ = run(s, tmp_path, factory=lambda e: FinalDies(e, "A"))
    assert out["final_output_node"] == "A" and out["status"] == "failed"
