"""사람이 결정하는 인계의 전문이 run 폴더에 남고 `approval_required` 가 그 경로를 싣는다 (E-21).

`approval_required.context_preview` 는 앞 2,000자뿐이다. research_design 의 게이트는 40k 짜리 설계 중 판정 머리만
보고 승인하게 됐고, 대기 중엔 run.json 도 없어 전문을 볼 길이 없었다. 기존 필드는 그대로이고 경로·길이를 얹는다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, make_runner, node, team

LONG = "DESIGN " * 1500 + "TAIL-MARK"


class Long(MockAdapter):
    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "planner":
            return AdapterResult(text=LONG, duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _approve_all(r):
    return lambda t, d: r.resolve_human(d["node"], True, None) if t == "approval_required" else None


def test_an_edge_gate_writes_the_full_handoff(tmp_path):
    s = team([node("planner"), node("coder")],
             [edge("planner", "coder", approval=True, transfer={"mode": "relay", "payload": "full", "cap": None})],
             "coder")

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Long(e), human_policy="wait")
        r.event_cb = _approve_all(r)
        return await r.run(), r

    out, r = asyncio.run(go())
    ask = next(e for e in events_of(r) if e["event"] == "approval_required")
    assert len(ask["context_preview"]) == 2000 and "TAIL-MARK" not in ask["context_preview"]
    assert ask["context_chars"] > 2000
    body = Path(ask["context_path"]).read_text(encoding="utf-8")
    assert "TAIL-MARK" in body and Path(ask["context_path"]).parent == r.run_dir / "gates"


def test_a_human_node_writes_its_full_context_too(tmp_path):
    s = team([node("planner"), {"id": "gate", "kind": "human", "prompt": "approve?"}, node("coder")],
             [edge("planner", "gate", transfer={"mode": "relay", "payload": "full", "cap": None}),
              edge("gate", "coder")], "coder")

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Long(e), human_policy="wait")
        r.event_cb = _approve_all(r)
        return await r.run(), r

    out, r = asyncio.run(go())
    ask = next(e for e in events_of(r) if e["event"] == "approval_required")
    assert "TAIL-MARK" in Path(ask["context_path"]).read_text(encoding="utf-8")


def test_a_re_ask_after_a_rejection_writes_its_own_file(tmp_path):
    """거절 되돌리기 뒤 같은 회차에 다시 묻는 것은 새 파일이다(2차 감사 V2-E-19) — 예전엔 `-1.md` 를 덮어써 사람이 무엇을
    거절했는지가 사라졌다. 규칙: 첫 질문 `<node>-<회차>.md`, 재질문 `<node>-<회차>-<묻는 번호>.md`."""
    import json

    V = {"verdict": "pass|fail", "feedback": "str"}

    class Drafts(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            n = self._counts[nid] = self._counts.get(nid, 0) + 1
            if nid == "planner":
                return AdapterResult(text=f"PLAN-DRAFT-{n}", duration=0.0, ok=True)
            if nid == "checker":
                which = "PLAN-DRAFT-2" if "PLAN-DRAFT-2" in prompt else "PLAN-DRAFT-1"
                return AdapterResult(text=json.dumps({"verdict": "pass", "feedback": f"checked {which}"}),
                                     duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("planner"), node("checker", output_contract="structured_json", output_schema=V), node("coder")],
             [edge("planner", "checker"),
              edge("checker", "planner", condition="output.verdict != 'pass'", max_iterations=3),
              edge("checker", "coder", approval=True)], "coder")
    answers = [(False, "wrong scope"), (True, None)]

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Drafts(e), human_policy="wait")
        r.event_cb = lambda t, d: r.resolve_human(d["node"], *answers.pop(0)) if t == "approval_required" else None
        return await r.run(), r

    out, r = asyncio.run(go())
    assert out["status"] == "completed"
    asks = [e for e in events_of(r) if e["event"] == "approval_required"]
    paths = [Path(a["context_path"]) for a in asks]
    assert [p.name for p in paths] == ["coder-1.md", "coder-1.ask2.md"]
    assert "PLAN-DRAFT-1" in paths[0].read_text(encoding="utf-8")
    assert "PLAN-DRAFT-2" in paths[1].read_text(encoding="utf-8")
