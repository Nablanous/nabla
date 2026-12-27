"""`agent_ref` 없이 `model` 만 고른 CLI 노드(인라인 Claude Code · Codex)는 그 CLI 기본 등록의 공식 로그인 상태로 과금을 잰다.

예전엔 로스터 문서가 없다는 이유로 공식 상태를 묻지 않아 구독으로 도는 노드가 `metered · unknown` 이 됐다 — CAD 팀의
인라인 Claude Code 노드가 매번 비용 승인 카드를 띄웠다. 종량 증거는 그대로 이긴다: API 키 로그인 · 과금 표지 · 끝점 행 ·
자기 계정 폴더를 든 행 · 모르는 에이전트 id 는 지금도 종량(모름 포함)이다. 밀폐 — 공식 상태는 가짜이고 CLI 를 띄우지 않는다.
"""
from __future__ import annotations

import copy
import json
import shutil

import pytest

from _paths import REPO_ROOT
from backend import spend_gate

SUBSCRIPTION = {"class": "subscription", "basis": "official_status"}
UNKNOWN = {"class": "metered", "basis": "unknown"}


@pytest.fixture
def login(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    from backend.accounts import identity

    state = {"claude": {"logged_in": True, "auth_method": "claude.ai", "plan": "max"},
             "codex": {"logged_in": True, "auth_method": "chatgpt", "plan": None}}
    asked: list[tuple[str, object]] = []

    def fake_status(vendor, folder=None, **_):
        asked.append((vendor, folder))
        return state.get(vendor)

    monkeypatch.setattr(identity, "status", fake_status)
    return state, asked


def _entry(model_id: str) -> dict:
    rows = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    return copy.deepcopy(next(r for r in rows if r.get("id") == model_id))


def _classify(entry: dict, *, agent_id: str = "", submodel: str = "") -> dict:
    pair = spend_gate.make_pair(agent_id=agent_id, harness=entry["id"],
                                model=spend_gate.effective_model(entry, submodel or entry.get("default_submodel")))
    return spend_gate.classify_pair(pair, entry, cached_only=True)


@pytest.mark.parametrize("model_id, vendor", [("claude-code", "claude"), ("codex", "codex")])
def test_an_inline_cli_model_node_uses_the_default_login(login, model_id, vendor):
    _state, asked = login
    assert _classify(_entry(model_id)) == SUBSCRIPTION
    assert asked == [(vendor, None)], "기본 등록(계정 폴더 없음)의 공식 상태를 물어야 한다"


def test_an_api_key_login_stays_metered(login):
    state, _asked = login
    state["claude"] = {"logged_in": True, "auth_method": "api_key", "plan": None}
    assert _classify(_entry("claude-code")) == {"class": "metered", "basis": "official_status"}


def test_no_login_stays_unknown_and_metered(login):
    state, _asked = login
    state["claude"] = None
    assert _classify(_entry("claude-code")) == UNKNOWN


def test_a_billing_note_beats_the_subscription_login(login):
    entry = _entry("claude-code")
    entry["billing_notes"] = {"claude-fable-5-1": "usage credits"}
    assert _classify(entry, submodel="claude-fable-5-1") == {"class": "metered", "basis": "billing_note"}
    assert _classify(entry, submodel="claude-sonnet-5-5") == SUBSCRIPTION


@pytest.mark.parametrize("change", [
    {"env": {"CLAUDE_CONFIG_DIR": "elsewhere"}},                # 자기 계정 폴더 — 기본 등록의 로그인이 이 행의 것이 아니다
    {"cli": {"env": {"ANTHROPIC_BASE_URL": "https://x.test"}}}, # ExternalCLIAdapter 의 실제 실행 환경 재정의
    {"endpoint_id": "custom-endpoint"},                          # 다른 끝점의 호출
    {"id": "custom-claude", "source": "user"},                   # 사용자 등록 커스텀 CLI 행
    {"command": "claude-wrapper"},                               # 실행 명령어가 기본 CLI 와 다름
    {"wsl_distro": "Ubuntu"},                                    # WSL 격리 실행
])
def test_rows_that_do_not_run_on_the_default_login_are_not_probed(login, change):
    _state, asked = login
    entry = {**_entry("claude-code"), **change}
    assert spend_gate.is_spending(_classify(entry))
    assert asked == []


def test_entry_resolved_via_endpoint_of_is_not_probed(login, monkeypatch):
    from backend import model_catalog

    _state, asked = login
    monkeypatch.setattr(model_catalog, "endpoint_of", lambda _e: {"id": "ep1", "base_url": "https://api.example"})
    assert spend_gate.is_spending(_classify(_entry("claude-code")))
    assert asked == []


def test_an_unknown_agent_id_is_not_probed(login):
    _state, asked = login
    assert _classify(_entry("claude-code"), agent_id="no-such-agent") == UNKNOWN
    assert asked == []


def test_a_plan_with_an_inline_claude_node_needs_no_approval(login):
    models = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    nodes = [{"id": "render", "role_prompt": "render", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}}]
    items = spend_gate.plan_items(nodes, models, cached_only=True)
    assert [(it["node"], it["class"], it["basis"]) for it in items] == [("render", "subscription", "official_status")]
    assert spend_gate.required_items(items) == []
