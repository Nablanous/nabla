"""CAMEL 은 완료 표지(<<TASK_DONE>>)가 나오면 끝나고, 상한을 다 쓰고도 안 나오면 미해결이다 (R-6).

예전 CAMEL 은 루프 엣지에 조건이 없어 왕복 상한(3)까지 **무조건** 돌았다 — 완성본이 나와도 멈추지 않았고, 상한을
다 써도 미해결이 아니었다. 논문(Li et al. 2023)의 과제 완료 토큰을 텍스트 술어로 건다. 팀은 `tests/_teams.py` 의 `camel` 이다 —
역할 지시에 표지가 든 산문 노드는 mock 이 2회차부터 표지를 낸다(그 규칙을 여기서만 잰다).
"""
from __future__ import annotations

from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, run
from _teams import camel


def test_camel_ends_on_the_done_marker_before_the_cap(tmp_path):
    s = camel()
    loop = next(e for e in s["graph"]["edges"] if e["from"] == "assistant")
    assert loop["condition"] == "text not contains '<<TASK_DONE>>'" and loop["max_iterations"] == 3
    v = validate_structure(s, registry_dir=REGISTRY)
    assert v.valid and not v.warnings, (v.errors, v.warnings)
    out, _ = run(s, tmp_path)
    assert out["status"] == "completed"
    assert out["loop_counts"]["assistant->instructor"] == 1, "mock 수행자는 2회차에 표지를 낸다 — 상한 전에 끝나야 한다"
    assert not out["outcome"]["unresolved"]
    assert out["final_output"].rstrip().endswith("<<TASK_DONE>>")


def test_camel_without_the_marker_is_unresolved_at_the_cap(tmp_path):
    out, _ = run(camel(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"assistant": ["still working"]}))
    assert out["loop_counts"]["assistant->instructor"] == 3
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "assistant"
