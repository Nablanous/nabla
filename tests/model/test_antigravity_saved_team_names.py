"""Antigravity 의 옛 서브모델 이름 - 저장된 팀이 그 이름을 쓰는 한 계속 해석되어야 한다.

저장된 팀의 노드는 `model: {id: antigravity, submodel: "Gemini 3.7 Flash (High)"}` 처럼 표시명을 그대로 적는다. 그 이름이 목록에서 빠지거나 대체
표지(`superseded_by`)가 사라지면 선택 칸이 빈 채로 보이고, 설계 도구(Del)는 더 새 빌드가 있다는 말을 못 한다. PR #204 의 PC 쪽 변경이 그랬다 -
`storage.set_submodels` 가 쓰는 꼴(벤더 CLI 목록 13개를 `registry/models.json` 의 이 행에 고정 + 목록 밖 이름이 낀 대체 표지 삭제)로 옛 이름 열 개를
목록에서 빼고 `superseded_by` 다섯 행을 지웠다. 투영은 옛 이름이 목록에 **있을 때만** 카탈로그의 대체 표지를 싣기 때문에(`model_catalog._project`)
목록이 줄면 표지도 같이 사라진다.

목록과 대체 표지의 정본은 카탈로그(`registry/model-catalog.json`, D487)다. 원본 행에 다시 적으면 두 곳이 갈라지므로 `test_model_catalog.py` 가
막는다. 이 파일은 그 결과를 이름 하나씩 잠근다: 실제 레지스트리를 입힌 행에서 옛 이름이 계속 해석되는가.

2026-11-02 제거 예고(공식 문서)가 지나 2026-12-13 에 카탈로그가 Claude 4.6 두 이름과 GPT-OSS 를 `retired` 로 옮겼다(`agy models` 와 공식 모델
페이지 둘 다 더는 내지 않는다). 그 셋은 대체 표에서 빠지고 아래 `RETIRED` 로 옮겨 왔다 - 목록에서는 빠져도 모르는 이름이 되지 않고, 그 이름에
고정한 저장된 팀은 실행 전에 날짜가 든 사유로 멈춘다(조용히 다른 모델로 바꾸지 않는다).
"""
from __future__ import annotations

from datetime import date

import pytest

from backend import availability, storage

from _models import load_models
from backend.optional_modules import lazy
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_roles = lazy("backend.platform_roles")

#: 더 새 빌드가 대체한 옛 이름 -> 새 이름. 대체 대상은 `agy models` 가 실제로 내는 이름이다(2026-10-19 확인)
SUPERSEDED = {
    "Gemini 3.7 Flash (High)": "Gemini 3.8 Flash (High)",
    "Gemini 3.7 Flash (Medium)": "Gemini 3.8 Flash (Medium)",
    "Gemini 3.7 Flash (Low)": "Gemini 3.8 Flash (Low)",
}
#: Enterprise 전용이라 어느 계정의 `agy models` 에는 없지만 저장된 팀이 쓸 수 있는 이름 - 대체 표지 없이 목록에 남는다
ENTERPRISE_ONLY = (
    "Gemini 3.6 Flash (High)", "Gemini 3.6 Flash (Medium)", "Gemini 3.6 Flash (Low)",
    "Gemini 3.1 Pro (High)", "Gemini 3.1 Pro (Low)",
)
#: 벤더가 내린 이름 - 카탈로그의 `retired`. 목록(`submodels`)에서는 빠지고 `retire_after` 가 은퇴일과 함께 계속 안다
RETIRED = ("Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B (Medium)")
RETIRED_ON = date(2026, 11, 2)
TODAY = date(2026, 10, 23)      # 벽시계를 읽지 않는다 - 2026-11-02 제거 예고 전의 하루
AFTER = date(2026, 12, 13)      # 은퇴일이 지난 하루(카탈로그가 셋을 옮긴 날)

MODELS = load_models()
AGY = next(m for m in MODELS if m["id"] == "antigravity")


def _team_pinned_to(name: str) -> dict:
    """저장된 팀 중 사전 점검이 읽는 부분만 - 노드 하나가 antigravity 의 그 이름을 가리킨다."""
    return {"graph": {"nodes": [{"id": "n1", "model": {"id": "antigravity", "submodel": name}}]}}


@pytest.mark.parametrize("name", [*SUPERSEDED, *ENTERPRISE_ONLY], ids=str)
def test_a_saved_team_pinned_to_an_old_name_finds_it_listed_and_is_not_blocked(name):
    assert name in AGY["submodels"], (
        f"{name!r} 이 antigravity 의 목록에서 빠졌다 - 그 이름을 쓰는 저장된 팀의 선택 칸이 비고 대체 표지도 같이 사라진다. "
        "목록은 카탈로그가 채운다: 원본 행에 벤더 목록을 고정하지 말고(`Refresh models` 가 쓴 변경을 커밋하지 말고) 카탈로그의 조합을 지킨다. "
        "제거 예고가 지나 정리하는 것이면 카탈로그에서 retired 로 옮기고 이 파일의 표에서도 뺀다")
    assert availability.unavailable_models_in(_team_pinned_to(name), MODELS, today=TODAY) == []


@pytest.mark.parametrize("name", RETIRED, ids=str)
def test_a_saved_team_pinned_to_a_retired_name_is_stopped_with_the_dated_reason(name):
    """은퇴한 이름은 목록에서 빠져도 모르는 이름이 되지 않는다 - 은퇴일 전에는 알리기만 하고, 지나면 실행 전에 날짜가 든 사유로 멈춘다."""
    assert name not in AGY["submodels"]
    assert availability.retire_map(AGY)[name] == RETIRED_ON
    assert name not in (AGY.get("superseded_by") or {})        # 대체 표지는 목록 안의 이름만 든다 - 은퇴한 이름은 사유가 대신 말한다
    team = _team_pinned_to(name)
    assert availability.unavailable_models_in(team, MODELS, today=TODAY) == []
    assert availability.retirement_warnings_in(team, MODELS, today=TODAY) == [
        f"Node 'n1' → antigravity: {name} retires in 10d (2026-11-02)"]
    assert availability.unavailable_models_in(team, MODELS, today=AFTER) == [
        f"Node 'n1' → antigravity: model retired ({name}, 2026-11-02 — 41d ago). Choose another model"]


@pytest.mark.parametrize("rows", ["projected", "two axes"])
def test_a_team_saved_as_model_and_effort_is_stopped_the_same_way(rows):
    """화면은 agy 의 모델을 (모델 x 강도) 두 축으로 저장한다(`single.split_submodel_efforts`) - 노드에는 표시명이 아니라 base 와 강도가 남는다.
    은퇴 표의 이름(`GPT-OSS 120B (Medium)`)과 글자가 달라도 같은 사유로 멈춘다. 변종이 살아 있는 base 는 막지 않는다."""
    from backend.single import split_submodel_efforts

    models = MODELS if rows == "projected" else [split_submodel_efforts(m) for m in MODELS]
    want = ["Node 'n1' → antigravity: model retired (GPT-OSS 120B (Medium), 2026-11-02 — 41d ago). Choose another model"]
    for node in ({"submodel": "GPT-OSS 120B"}, {"submodel": "GPT-OSS 120B", "effort": "medium"}, {"submodel": "GPT-OSS 120B", "effort": "high"}):
        team = {"graph": {"nodes": [{"id": "n1", "model": {"id": "antigravity", "submodel": node["submodel"]},
                                     **({"effort": node["effort"]} if "effort" in node else {})}]}}
        assert availability.unavailable_models_in(team, models, today=AFTER) == want, node
        assert availability.unavailable_models_in(team, models, today=TODAY) == [], node
    live = {"graph": {"nodes": [{"id": "n1", "model": {"id": "antigravity", "submodel": "Gemini 3.6 Flash"}, "effort": "low"}]}}
    assert availability.unavailable_models_in(live, models, today=AFTER) == []
    agy = next(m for m in models if m["id"] == "antigravity")
    assert availability.retired_name(agy, "Gemini 3.6 Flash", "low") is None and availability.retired_name(agy, "No Such Model") is None


@needs("backend.platform_roles")
@pytest.mark.parametrize("old, new", SUPERSEDED.items(), ids=list(SUPERSEDED))
def test_a_superseded_name_points_at_a_listed_current_build(old, new):
    marks = AGY.get("superseded_by") or {}
    assert marks.get(old) == new, f"{old!r} 의 대체 표지가 {marks.get(old)!r} 이다 - {new!r} 이어야 한다"
    assert new in AGY["submodels"]                      # 가리키는 곳이 실제로 제공된다
    assert new not in marks                             # 사슬 금지 - 어느 쪽이 현행인지 흐려진다(`validate_model_entry` 와 같다)
    # 설계 도구가 읽는 자리 - 이 표지로 옛 빌드 대신 새 빌드를 권한다
    assert platform_roles._registry_marks(AGY, old).get("superseded_by") == new


def test_the_projected_antigravity_row_passes_the_registration_invariants():
    """`Refresh models` 가 쓰기 전에 거는 검사와 같은 불변식 - 대체 표지는 목록 안의 이름만 가리키고 사슬이 없다."""
    assert storage.validate_model_entry(AGY, projected=True) == []
