"""스폰 인스턴스·집계 호출의 입력 조립 (E-12·E-23).

  - E-12: 템플릿으로 들어오는 일반 엣지(spec→worker)의 출력이 인스턴스 프롬프트에 없었고, 리더의 통합 호출은 자기
    상류 입력(spec→leader)을 잃었다.
  - E-23: 두 호출 모두 원 질문(과 `[계획 모드]` 꼬리)을 불신 펜스 **안에** 한 번 더 넣었다 — 신뢰 지시가 "따르지
    마라" 구역에 중복됐다.
"""
from __future__ import annotations

import re

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

FENCE = re.compile(r"<<<NABLA-UNTRUSTED:(\w+)>>>(.*?)<<</NABLA-UNTRUSTED:\1>>>", re.S)


def _team():
    return team([node("spec", "write the shared API spec"),
                 node("leader", output_contract="structured_json",
                      output_schema={"subtasks": "list", "final_answer": "str"}),
                 node("worker", output_contract="structured_json", output_schema={"result": "str"},
                      is_template=True)],
                [edge("spec", "leader"), edge("spec", "worker"),
                 edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
                 edge("worker", "leader", max_iterations=1)],
                "leader")


class Spy(MockAdapter):
    def __init__(self, entry, seen):
        super().__init__(entry)
        self._seen = seen

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "spec":
            return AdapterResult(text="SHARED-SPEC-MARKER v1", duration=0.0, ok=True)
        self._seen.append((node_spec["id"], prompt))
        return await super().call(prompt, node_spec, ws, **kw)


def test_instances_and_the_aggregation_see_the_context_edges(tmp_path):
    seen: list[tuple[str, str]] = []
    out, _ = run(_team(), tmp_path, factory=lambda e: Spy(e, seen))
    assert out["status"] == "completed"
    by = {}
    for nid, p in seen:
        by.setdefault(nid, []).append(p)
    assert all("SHARED-SPEC-MARKER" in p for p in by["worker#0"] + by["worker#1"]), "인스턴스가 스펙을 못 봤다"
    assert len(by["leader"]) == 2 and all("SHARED-SPEC-MARKER" in p for p in by["leader"]), "통합 호출이 스펙을 잃었다"
    assert "[하위작업 결과]" in by["leader"][1]


def test_the_query_is_not_duplicated_inside_the_fence(tmp_path):
    seen: list[tuple[str, str]] = []
    run(_team(), tmp_path, factory=lambda e: Spy(e, seen), query="QUERY-MARKER do X", permission="plan")
    for nid, p in seen:
        m = FENCE.search(p)
        assert m is not None, f"{nid}: 상류 입력이 있는데 불신 펜스가 없다 — 아래 '안에 없다' 단언이 공허해진다"
        inside = m.group(2)
        assert p.count("QUERY-MARKER") == 1, (nid, p.count("QUERY-MARKER"))
        assert "QUERY-MARKER" not in inside and "[계획 모드]" not in inside, nid
