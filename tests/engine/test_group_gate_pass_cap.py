"""그룹 게이트 재질문이 상한(8회)까지 되돌리기를 멈추지 못하면, 코멘트 없는 승인이어도 낡은 승인으로 진행하지 않는다 (E-28).

뒤 멤버의 거절 되돌리기는 앞서 승인한 멤버의 미리보기를 낡게 할 수 있어 그룹의 게이트를 처음부터 다시 훑는다. 방어 상한을
다 쓰고도 안 멈추면 안전하게 닫는다는 규칙이었지만, 조건이 `and gate_notes` 라 승인 코멘트가 없으면 그냥 지나가
낡은 승인으로 라운드에 들어갔다.

D120(게이트는 넘길 인계가 바뀌면 다시 묻는다)부터 다시 훑을 때 **인계가 승인한 그대로인 게이트는 묻지 않는다.**
그래서 예전 시나리오(m1 의 인계는 m2 의 되돌리기와 무관하다)는 m1 을 한 번만 묻고 정착한다 — 상한을 재는 시나리오는 두
멤버의 인계가 서로의 되돌리기로 바뀌는 교차 구조다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, team

V = {"verdict": "pass|fail", "feedback": "str"}


class AlwaysPass(MockAdapter):
    """판정자는 언제나 pass — `counted` 에 든 판정자는 부를 때마다 feedback 이 달라진다(되돌린 인계가 실제로 바뀐다)."""

    def __init__(self, entry, checkers, counted=()):
        super().__init__(entry)
        self._checkers, self._counted, self._n = set(checkers), set(counted), 0

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        if nid in self._checkers:
            self._n += 1
            fb = f"ok {self._n}" if nid in self._counted else "ok"
            return AdapterResult(text=json.dumps({"verdict": "pass", "feedback": fb}), duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _run(s, tmp_path, factory, reject):
    asks = {"m1": 0, "m2": 0}

    async def go():
        r = make_runner(s, tmp_path, factory=factory, human_policy="wait")

        def cb(t, d):
            if t != "approval_required":
                return
            nid = d["node"]
            asks[nid] += 1
            r.resolve_human(nid, not reject(nid, asks[nid]), None)

        r.event_cb = cb
        return await asyncio.wait_for(r.run(), timeout=30)

    return asyncio.run(go()), asks


def test_a_member_whose_handoff_did_not_change_is_not_asked_again(tmp_path):
    """m2 의 거절 되돌리기(s2→w2)는 m1 의 인계(s1 의 출력)를 바꾸지 않는다 — m1 을 다시 묻지 않고, m2 는 되돌린 인계를 승인한
    뒤 그대로라 다시 묻지 않는다. 그룹은 두 번째 훑기에서 정착해 라운드에 들어간다. 예전엔 훑을 때마다 전부 다시 물어, m2 가
    묻는 족족 번갈아 거절하면 m1 을 8번 묻고 상한으로 닫혔다."""
    s = team([node("s1"), node("w2"), node("s2", output_contract="structured_json", output_schema=V),
              node("m1"), node("m2"), node("out")],
             [edge("w2", "s2"), edge("s2", "w2", condition="output.verdict != 'pass'", max_iterations=30),
              edge("s1", "m1", approval=True), edge("s2", "m2", approval=True),
              edge("m1", "out"), edge("m2", "out")],
             "out", groups=[{"id": "g", "nodes": ["m1", "m2"], "rounds": 1}])
    out, asks = _run(s, tmp_path, lambda e: AlwaysPass(e, {"s2"}),
                     reject=lambda nid, n: nid == "m2" and n % 2 == 1)
    assert asks == {"m1": 1, "m2": 2}, asks
    assert out["status"] == "completed"
    assert {e["node"] for e in out["node_executions"]} >= {"m1", "m2", "out"}


def test_an_unsettled_group_gate_closes_even_without_comments(tmp_path):
    """교차 구조 — m1 의 인계에는 sb 가, m2 의 인계에는 sa 가 든다. m1 의 거절은 sa 를, m2 의 거절은 sb 를 되돌리므로 훑을
    때마다 두 인계가 서로 바뀌어 매번 다시 묻는다. 상한(8)을 다 쓰면 코멘트 없는 승인이어도 라운드에 들어가지 않는다."""
    s = team([node("wa"), node("sa", output_contract="structured_json", output_schema=V),
              node("wb"), node("sb", output_contract="structured_json", output_schema=V),
              node("m1"), node("m2"), node("out")],
             [edge("wa", "sa"), edge("sa", "wa", condition="output.verdict != 'pass'", max_iterations=30),
              edge("wb", "sb"), edge("sb", "wb", condition="output.verdict != 'pass'", max_iterations=30),
              edge("sa", "m1", approval=True), edge("sb", "m1"),
              edge("sb", "m2", approval=True), edge("sa", "m2"),
              edge("m1", "out"), edge("m2", "out")],
             "out", groups=[{"id": "g", "nodes": ["m1", "m2"], "rounds": 1}])
    out, asks = _run(s, tmp_path, lambda e: AlwaysPass(e, {"sa", "sb"}, counted={"sa", "sb"}),
                     reject=lambda nid, n: n % 2 == 1)
    assert asks == {"m1": 16, "m2": 16}, asks          # 훑기 8번 × (거절 → 되돌린 인계 승인)
    assert out["status"] == "stopped", "상한을 다 쓰고도 낡은 승인으로 라운드에 들어갔다"
    assert not [e for e in out["node_executions"] if e["node"] in ("m1", "m2")]
