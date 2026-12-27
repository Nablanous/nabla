"""강도 목록의 기준(`single.effort_basis`·`allowed_efforts`·`effort_problem`) — 채팅 픽커와 로스터 턴의 게이트가 같이 쓰는 규칙.

submodel 을 안 고른 노드가 실제로 무엇으로 도는지는 하네스 모드가 정한다. 격리 모드는 카탈로그 기본(`cli_model`·`api.model`)이
돌고, 상속 모드는 모델 인자 없이 벤더 자기 설정으로 돈다. 그래서 강도 목록의 기준도 둘로 갈린다 — `submodels[0]` 은 도는
모델이 아니라 기준이 아니다. 화면의 같은 규칙(`frontend/src/lib/chatModel.js`)이 아래 `CASES` 표를 같이 먹어 두 언어가 갈리지
않게 한다(표는 JSON 으로 옮길 수 있는 값만 쓴다 — 행은 목록 조회가 주는 꼴, 즉 `efforts` 가 늘 목록인 행이다).
"""
from __future__ import annotations

import json

import pytest

from backend import single, storage


CLI = {"id": "cli-x", "interface": "cli", "command": "vendor-x", "cli_model": "m-default",
       "submodels": ["m-first", "m-default", "m-quiet"], "efforts": ["low", "medium", "high"],
       "submodel_efforts": {"m-first": ["low"], "m-default": ["low", "high", "max"], "m-quiet": []}}
API = {"id": "api-x", "interface": "api", "provider": "vendor", "api": {"format": "openai_compat", "model": "a-default"},
       "submodels": ["a-default", "a-pro"], "efforts": ["none", "low", "high"],
       "submodel_efforts": {"a-pro": ["low", "high", "max"]}}
# 기본 모델의 목록이 없고 첫 변형에만 있다 — 첫 변형으로 떨어지면 max 가 새어 나온다
FIRST_ONLY = {"id": "first-only", "interface": "cli", "command": "vendor-f", "cli_model": "f-default",
              "submodels": ["f-first", "f-default"], "efforts": ["low", "high"], "submodel_efforts": {"f-first": ["max"]}}
BARE = {"id": "bare", "interface": "cli", "command": "vendor-b", "cli_model": "b", "submodels": ["b"], "efforts": []}

CASES = [
    {"name": "a picked submodel reads its own list", "entry": CLI, "submodel": "m-first", "harness_mode": "inherit",
     "basis": "m-first", "allowed": ["low"]},
    {"name": "an empty list is still the list", "entry": CLI, "submodel": "m-quiet", "harness_mode": "isolated",
     "basis": "m-quiet", "allowed": []},
    {"name": "a picked submodel without a list reads the entry", "entry": API, "submodel": "a-default",
     "harness_mode": "isolated", "basis": "a-default", "allowed": ["none", "low", "high"]},
    {"name": "isolated without a pick runs the CLI default", "entry": CLI, "submodel": None, "harness_mode": "isolated",
     "basis": "m-default", "allowed": ["low", "high", "max"]},
    {"name": "inherit without a pick runs the vendor setting", "entry": CLI, "submodel": None, "harness_mode": "inherit",
     "basis": None, "allowed": ["low", "medium", "high"]},
    {"name": "no mode reads the entry", "entry": CLI, "submodel": None, "harness_mode": None,
     "basis": None, "allowed": ["low", "medium", "high"]},
    {"name": "isolated API without a pick runs api.model", "entry": API, "submodel": None, "harness_mode": "isolated",
     "basis": "a-default", "allowed": ["none", "low", "high"]},
    {"name": "never the first submodel", "entry": FIRST_ONLY, "submodel": None, "harness_mode": "isolated",
     "basis": "f-default", "allowed": ["low", "high"]},
    {"name": "an entry without levels", "entry": BARE, "submodel": None, "harness_mode": "isolated",
     "basis": "b", "allowed": []},
    {"name": "an empty submodel is no pick", "entry": CLI, "submodel": "", "harness_mode": "inherit",
     "basis": None, "allowed": ["low", "medium", "high"]},
    # 상속 에이전트의 카탈로그 기본(ux02-default-model)은 여기서 읽지 않는다 — 평탄화(`default_model.fill`)가 노드에 채우고 게이트는
    # 채운 서브모델을 받는다. 세 벌 모두 부르는 쪽이 해석값을 넘긴다(로스터 표지를 모르는 이 함수가 짐작하면 틀린다)
    {"name": "a catalog default is filled by the flattening, not read here",
     "entry": {**CLI, "default_submodel": "m-first", "default_effort": "low"}, "submodel": None, "harness_mode": "inherit",
     "basis": None, "allowed": ["low", "medium", "high"]},
]


def test_the_case_table_is_plain_json():
    """화면 쪽 테스트가 같은 표를 node 로 넘길 수 있어야 한다 — 파이썬 전용 값이 끼면 두 언어가 다른 것을 잰다."""
    assert json.loads(json.dumps(CASES)) == CASES


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_effort_basis_and_allowed_efforts(case):
    entry, sub, mode = case["entry"], case["submodel"], case["harness_mode"]
    assert single.effort_basis(entry, sub, harness_mode=mode) == case["basis"]
    assert single.allowed_efforts(entry, sub, harness_mode=mode) == case["allowed"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_effort_problem_is_the_tail_of_the_message(case):
    entry, sub, mode, allowed = case["entry"], case["submodel"], case["harness_mode"], case["allowed"]
    for level in allowed:
        assert single.effort_problem(entry, level, sub, harness_mode=mode) is None
    assert single.effort_problem(entry, None, sub, harness_mode=mode) is None
    assert single.effort_problem(entry, "", sub, harness_mode=mode) is None
    expected = ("supported: " + ", ".join(allowed)) if allowed else "this model takes no reasoning effort"
    assert single.effort_problem(entry, "not-a-level", sub, harness_mode=mode) == expected


def test_a_raw_row_without_levels_falls_back_like_supported_efforts():
    """원본 카탈로그 행(설계 어시스턴트의 고정값 검사)은 `efforts` 가 없을 수 있다 — 그때는 `supported_efforts` 의 폴백이다."""
    claude_like = {"id": "c", "interface": "cli", "command": "claude", "cli_model": "c-1", "submodels": ["c-1"]}
    assert single.allowed_efforts(claude_like, None, harness_mode="isolated") == list(single.EFFORTS)
    plain = {"id": "p", "interface": "cli", "command": "vendor-p", "cli_model": "p-1", "submodels": ["p-1"]}
    assert single.allowed_efforts(plain, None, harness_mode="isolated") == []


def test_a_picked_submodel_agrees_with_supported_efforts_on_the_real_catalog():
    """고른 submodel 이 있으면 새 규칙은 옛 `supported_efforts` 와 같다 — 갈리는 것은 고르지 않았을 때뿐이다."""
    for entry in storage.list_models():
        for sub in entry.get("submodels") or []:
            for mode in ("inherit", "isolated", None):
                assert single.allowed_efforts(entry, sub, harness_mode=mode) == single.supported_efforts(entry, sub), (
                    entry["id"], sub, mode)


def test_the_real_catalog_rows_that_differ_by_harness_mode():
    """목록 조회 행(발견·동적 워크플로가 얹힌 꼴)에서 모드가 기준을 바꾸는 실제 자리들."""
    rows = {m["id"]: m for m in storage.list_models()}
    agy = rows["antigravity"]
    # 표시명에 강도가 박힌 agy — 격리 모드는 기본 모델의 강도를 받고, 상속 모드는 강도를 모델 이름에 싣지 못해 버린다
    assert single.effort_basis(agy, None, harness_mode="isolated") == agy["cli_model"] == "Gemini 4 Hydrogen"
    assert single.allowed_efforts(agy, None, harness_mode="isolated") == ["low", "medium", "high", "xhigh"]
    assert single.allowed_efforts(agy, None, harness_mode="inherit") == []
    claude = rows["claude-code"]
    assert "ultracode" in single.allowed_efforts(claude, None, harness_mode="inherit")
    # Haiku 4.5 는 effort 를 받지 않는다(공식 model-config, 2026-10-20 정정) — 종전 선언 `low, medium, high, max` 는 틀렸다
    assert single.effort_problem(claude, "ultracode", "claude-haiku-4-5", harness_mode="inherit") == (
        "this model takes no reasoning effort")
    deepseek = rows["deepseek-api"]
    assert single.allowed_efforts(deepseek, None, harness_mode="isolated") == deepseek["efforts"]
    assert deepseek["effort_aliases"] == {"minimal": "low", "medium": "high", "xhigh": "high"}   # 목록 조회가 그대로 싣는다
    assert deepseek["effort_vendor_default"] == "high"
