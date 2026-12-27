"""설계 하네스의 스키마 사본이 원본과 같은 모양인가 — 설명문(`description`)을 뺀 나머지를 비교한다.

`agents/del/schemas/team-document.schema.json` 은 `backend/schema/structure.schema.json` 의, `agents/del/schemas/document.schema.json`
은 `backend/schema/agent.schema.json` 의 사본이다(설계 어시스턴트 Del 의 두 제안 스키마가 `$ref` 로 읽는다, D136). 초안 도구는 허용 칸을
**원본**에서 읽고 저장 문은 **사본**으로 검증하므로, 원본에만 칸을 넣으면 어시스턴트가 만든 초안이 저장에서 거절된다.
2026-09-28 에 원본에 노드 칸 둘을 넣으면서 이 검사를 세웠다(D130) — 그때 두 벌은 `mcp` 의 설명문 한 줄만 달랐다.
설명문은 비교하지 않는다: 사본의 문장은 모델이 읽는 글이라 따로 다듬을 수 있다.
"""
from __future__ import annotations

import json

import pytest

from _paths import REPO_ROOT
from _optional import needs

PAIRS = [
    ("backend/schema/structure.schema.json", "agents/del/schemas/team-document.schema.json"),
    ("backend/schema/agent.schema.json", "agents/del/schemas/document.schema.json"),
]
#: 사본은 Del 의 것(`agents/del/`)이다 - Del 이 없는 판(공개판)에는 사본이 없어 잴 것이 없다(D663)
DEL_PAIRS = [pytest.param(*pair, marks=needs("backend.del_assistant")) for pair in PAIRS]


def _shape(value):
    """설명문을 뺀 스키마 — 칸 이름이 `description` 인 속성(`properties.description`)은 남긴다."""
    if isinstance(value, dict):
        return {k: (_shape(v) if k != "properties" else {name: _shape(sub) for name, sub in v.items()})
                for k, v in value.items() if k != "description" or not isinstance(v, str)}
    if isinstance(value, list):
        return [_shape(v) for v in value]
    return value


@pytest.mark.parametrize("original,copy", DEL_PAIRS)
def test_the_copy_has_the_same_shape_as_the_original(original, copy):
    a = json.loads((REPO_ROOT / original).read_text(encoding="utf-8"))
    b = json.loads((REPO_ROOT / copy).read_text(encoding="utf-8"))
    assert _shape(a) == _shape(b), f"{copy} 가 {original} 과 갈렸다 — 칸을 넣거나 뺐으면 두 벌을 같은 커밋에서 고친다"


def test_the_comparison_sees_a_missing_field():
    """비교가 헛돌지 않는가 — 칸 하나를 빼면 달라져야 하고, 설명문만 바꾸면 같아야 한다."""
    doc = json.loads((REPO_ROOT / PAIRS[0][0]).read_text(encoding="utf-8"))
    node = doc["$defs"]["node"]["properties"]
    assert "fanout_limits" in node and "description" in node["fanout_limits"]
    reworded = json.loads(json.dumps(doc))
    reworded["$defs"]["node"]["properties"]["fanout_limits"]["description"] = "다른 문장"
    assert _shape(reworded) == _shape(doc)
    trimmed = json.loads(json.dumps(doc))
    del trimmed["$defs"]["node"]["properties"]["fanout_limits"]
    assert _shape(trimmed) != _shape(doc)
