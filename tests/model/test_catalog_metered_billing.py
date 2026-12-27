"""API 서브모델은 종량 과금으로 읽히고 `allow_metered` 동의 없이는 추천에서 빠진다(2026-10-19 카탈로그 갱신).

과금은 엔트리의 `interface` 에서 나온다(`model_tasks.billing_of` — cli 는 구독, api 는 종량). 추천의 하드 게이트
(`agent_profiles.is_eligible_for_recommendation`)는 용량 상태가 `metered` 이면 동의가 없을 때 `metered_excluded` 로 거른다.
이 파일은 그 두 기존 함수를 실 레지스트리의 행에 그대로 불러, 새로 더한 API 서브모델(claude-haiku-5-5 · gemini-4-argon)이 종량
쪽에 머물고 자동 선택 후보가 되지 않는지 잠근다. 함수를 고치지 않고 부르기만 한다 — 네트워크 · 서브프로세스 · 실머신 상태 0.
"""
from __future__ import annotations


import pytest

from backend import agent_profiles as ap
from backend import model_tasks

from _models import load_models

MODELS = {m["id"]: m for m in load_models()}
TODAY = "2026-10-19"
STAMP = "2026-10-19T00:00:00Z"

# 이번 갱신이 API 엔트리에 더한 서브모델 — (엔트리 id, 서브모델, 런타임)
NEW_API_SUBMODELS = [
    ("claude-api", "claude-haiku-5-5", "anthropic"),
    ("gemini-api", "gemini-4-carbon", "openai_compat"),
]


def _agent(mid: str, sub: str, runtime: str) -> dict:
    return {"id": f"{mid}-probe", "runtime": runtime, "engine": {"model_id": mid, "submodel": sub}}


def _profile(agent: dict, entry: dict) -> dict:
    """프로필의 모델 · 용량 두 절은 서버가 만드는 그 함수로, 나머지(가용 상태)는 '연결됨' 으로 고정한다."""
    return {
        "status": {"enabled": True, "installed": True, "signed_in": "yes", "available": True, "reason": "Ready"},
        "base": {"runtime": agent["runtime"], "transport": "headless"},
        "capacity": ap._build_capacity_section(agent, entry, {}, computed_at=STAMP),
        "models": ap._build_models_section(agent, entry, computed_at=STAMP),
    }


def _row(profile: dict, sub: str) -> dict:
    return next(r for r in profile["models"] if r["submodel"] == sub)


@pytest.mark.parametrize("mid,sub,runtime", NEW_API_SUBMODELS)
def test_a_new_api_submodel_is_metered_and_never_auto_selectable(mid, sub, runtime):
    entry = MODELS[mid]
    assert entry["interface"] == "api" and sub in entry["submodels"]

    price = model_tasks.registry_price(entry, sub)
    assert price is not None and price["in"] > 0 and price["out"] > 0        # 단가 행이 있어도 구독이 되지 않는다
    assert model_tasks.billing_of(entry, price) == "api"

    agent = _agent(mid, sub, runtime)
    profile = _profile(agent, entry)
    row = _row(profile, sub)
    assert row["billing"] == "api"
    assert profile["capacity"]["state"] == "metered"
    assert not row["billing_note"] and not row["superseded_by"] and not row["retire_after"]   # 막는 까닭은 종량 하나뿐이다

    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=False, today=TODAY) == (False, "metered_excluded")
    # 동의가 있으면 이 행을 막는 다른 규칙은 없다 — 위 거절이 종량 때문임을 보인다
    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=True, today=TODAY) == (True, None)


def test_every_api_submodel_in_the_registry_reads_as_metered():
    """새 행만이 아니다 — 종량 엔트리의 모든 서브모델이 같은 길로 읽힌다(로컬 모델은 토큰 비용이 0 이라 구독도 종량도 아니다)."""
    checked = 0
    for mid, entry in MODELS.items():
        if entry.get("interface") != "api":
            continue
        agent = _agent(mid, str(entry["api"]["model"]), "openai_compat")
        profile = _profile(agent, entry)
        for row in profile["models"]:
            price = model_tasks.registry_price(entry, row["submodel"])
            expected = model_tasks.billing_of(entry, price or {"blended": None})
            assert row["billing"] == expected, (mid, row["submodel"])
            if expected != "api":
                continue
            checked += 1
            assert ap.is_eligible_for_recommendation(profile, row, allow_metered=False, today=TODAY) == (
                False, "metered_excluded"), (mid, row["submodel"])
    assert checked >= len(NEW_API_SUBMODELS)


def test_the_cli_sibling_of_a_new_api_submodel_stays_on_the_subscription():
    """같은 모델이라도 구독 CLI 쪽은 종량이 아니다 — claude-code 의 claude-haiku-5-5 는 구독 쿼터 안에서 돌고 동의 없이도 후보다."""
    entry = MODELS["claude-code"]
    agent = _agent("claude-code", "claude-haiku-5-5", "cli")
    profile = _profile(agent, entry)
    row = _row(profile, "claude-haiku-5-5")
    assert row["billing"] == "subscription" and profile["capacity"]["state"] != "metered"
    assert ap.is_eligible_for_recommendation(profile, row, allow_metered=False, today=TODAY) == (True, None)
