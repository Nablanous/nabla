"""Settings › Spend 의 에이전트 과금 행(`GET /api/spend/agents`)은 모델을 고르지 않은 턴이 실제로 부를 모델로 잰다.

상속 Claude Code 는 카탈로그의 기본 서브모델(`default_model`, D487)로 돈다. 이 목록이 엔트리의 `cli_model`(Fable)로 재던 때는 구독으로 도는 기본 턴의 에이전트를
Fable 의 과금 표지로 `metered · billing_note` 라고 적었다 - 2026-11-01 하네스 점검에서 시작 문은 같은 에이전트를 Sonnet 구독으로 돌렸는데 이 목록만 종량이었다.
고른 모델이 Fable 이거나 모델을 CLI 자기 설정에 맡긴 에이전트는 지금도 과금 표지로 읽는다(시작 문과 같은 판정). 밀폐 - 공식 로그인 상태는 가짜이고 CLI 를 띄우지 않는다.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil

import pytest

from _paths import REPO_ROOT
from _optional import needs_seed_roster
from backend import spend_api

SUBSCRIPTION = {"class": "subscription", "basis": "official_status"}
FABLE_NOTE = {"class": "metered", "basis": "billing_note"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    from backend.accounts import identity

    # Claude Code 의 공식 상태가 구독 플랜으로 로그인했다고 말한다(`claude auth status`) - 다른 벤더는 모름이다
    monkeypatch.setattr(identity, "status", lambda vendor, folder=None, **_: (
        {"logged_in": True, "auth_method": "claude.ai", "plan": "max"} if vendor == "claude" else None))
    return tmp_path


def _claude_like(root, agent_id: str, *, engine: dict | None = None, mode: str | None = None) -> None:
    doc = copy.deepcopy(json.loads((root / "registry" / "roster" / "claude.json").read_text(encoding="utf-8")))
    doc["id"], doc["name"] = agent_id, f"Claude Code · {agent_id}"
    doc["engine"] = {**doc["engine"], **(engine or {})}
    if mode:
        doc["harness_mode"] = mode
    (root / "registry" / "roster" / f"{agent_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def _billing() -> dict[str, dict]:
    return {row["agent_id"]: row["billing"] for row in asyncio.run(spend_api.list_agents())["agents"]}


@needs_seed_roster
def test_a_claude_agent_that_picks_no_model_is_billed_like_the_default_turn_it_runs(root):
    assert "submodel" not in json.loads((root / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))["engine"]
    assert _billing()["claude"] == SUBSCRIPTION


@needs_seed_roster
def test_a_picked_model_without_a_billing_note_stays_a_subscription(root):
    _claude_like(root, "claude-sonnet", engine={"submodel": "claude-sonnet-5-5"})
    assert _billing()["claude-sonnet"] == SUBSCRIPTION


@needs_seed_roster
def test_an_agent_that_runs_fable_keeps_the_billing_note(root):
    _claude_like(root, "claude-fable", engine={"submodel": "claude-fable-5-1"})
    assert _billing()["claude-fable"] == FABLE_NOTE


@needs_seed_roster
def test_the_cli_own_setting_is_read_as_the_entry_default_because_nabla_cannot_see_its_model(root):
    _claude_like(root, "claude-own", engine={"model_source": "cli"})
    assert _billing()["claude-own"] == FABLE_NOTE


@needs_seed_roster
def test_an_isolated_agent_is_read_with_the_model_its_adapter_runs(root):
    # 격리 노드에는 카탈로그 기본을 싣지 않는다 - 어댑터가 엔트리의 `cli_model` 을 부른다(`default_model.fill`)
    _claude_like(root, "claude-isolated", mode="isolated")
    assert _billing()["claude-isolated"] == FABLE_NOTE
