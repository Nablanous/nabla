"""코어가 설계 어시스턴트에 묻는 이음매(`backend/design_assistant.py`, D647) - 발견 · 기본값 · 특권 집게.

이 파일은 Del 모듈을 import 하지 않는다 - Del 이 빠진 판에서도 돈다. Del 모듈은 이름 글자로만 막고(`sys.modules[...] = None`), 공급자 모듈은 이음매가
이름으로 부르게 하거나(`ASSISTANT_MODULE`) 같은 이름의 지어낸 모듈로 바꿔 끼운다. 시험마다 이음매가 고른 공급자와 공급자 모듈 자리를 되돌린다.
"""
from __future__ import annotations

import asyncio
import dataclasses
import importlib
import importlib.util
import re
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from backend import design_assistant as seam

PROVIDER_INSTALLED = importlib.util.find_spec(seam.ASSISTANT_MODULE) is not None
#: 경계 검사가 Del 모듈로 가르는 꼴 - `DEL_MODULES` 는 모두 이 꼴이다
DEL_PATTERN = r"backend\.(platform_(agents|api|drafts|edit|skills|tools|roles|candidates)|del_\w+|mcp\.platform_server)"
TAG = "synthetic-assistant-tag"
PROFILE = seam.TurnProfile(memory_write_on_plan=True, skip_app_bridge=True, skip_transcript=True, skip_runtime_approval=True)
MCP = object()


class SyntheticProvider:
    """시험이 지은 공급자 - 특권 칸을 모두 참으로 답하고, 스스로 프로세스 안 공급자라고 단다(이음매는 그 칸을 보지 않아야 한다)."""

    name = "Synthetic"
    tags = frozenset({TAG})
    in_process = True

    def __init__(self, profile=PROFILE, exempt=True):
        self.profile, self.exempt = profile, exempt

    def exempts(self, tag):
        return self.exempt

    def turn_profile_for(self, platform_agent, design_kind):
        return self.profile

    def mcp_provider(self):
        return MCP


@pytest.fixture
def fresh(monkeypatch):
    """이음매가 아직 아무 공급자도 고르지 않은 상태 - 시험 뒤에는 그 전의 공급자로 돌아간다."""
    monkeypatch.setattr(seam, "_impl", None)


def _import_as(monkeypatch, body):
    """이음매의 `importlib.import_module` 을 바꿔 끼운다 - 공급자 모듈 이름을 부르면 `body()` 가 import 를 흉내 낸다."""
    def import_module(name):
        assert name == seam.ASSISTANT_MODULE
        return body()

    monkeypatch.setattr(seam, "importlib", SimpleNamespace(import_module=import_module))


def _provider_module(monkeypatch, provider, *, registers=True):
    """`ASSISTANT_MODULE` 이름의 지어낸 공급자 모듈 - import 끝에서 붙는 꼴(`registers`)과 이미 import 되어 다시 돌지 않는 꼴."""
    module = ModuleType(seam.ASSISTANT_MODULE)
    if provider is not None:
        setattr(module, seam.PROVIDER_ATTR, provider)
    monkeypatch.setitem(sys.modules, seam.ASSISTANT_MODULE, module)

    def body():
        if registers and provider is not None:
            seam.register(provider)
        return module

    _import_as(monkeypatch, body)
    return module


# ── 발견 ──────────────────────────────────────────────────────────────────────────────────────────
def test_del_modules_name_the_provider_and_only_del_modules():
    assert isinstance(seam.DEL_MODULES, frozenset) and seam.ASSISTANT_MODULE in seam.DEL_MODULES
    assert all(re.fullmatch(DEL_PATTERN, name) for name in seam.DEL_MODULES), sorted(seam.DEL_MODULES)
    assert "backend.design_assistant" not in seam.DEL_MODULES


def test_a_blocked_provider_module_means_no_assistant_with_one_empty_list_route(monkeypatch, fresh):
    monkeypatch.setitem(sys.modules, seam.ASSISTANT_MODULE, None)
    assert seam.current() is seam.NO_ASSISTANT
    assert seam.current() is seam.NO_ASSISTANT                            # 한 번 고른 것을 그대로 쓴다
    assert seam.in_process() is False
    routers = seam.current().routers()
    assert len(routers) == 1
    assert [(sorted(route.methods), route.path) for route in routers[0].routes] == [(["GET"], "/platform-agents")]
    app = FastAPI()
    app.include_router(routers[0], prefix="/api")
    with TestClient(app) as client:
        response = client.get("/api/platform-agents")
    assert response.status_code == 200 and response.json() == {"agents": []}


@pytest.mark.parametrize("blocked", sorted(seam.DEL_MODULES - {seam.ASSISTANT_MODULE}))
def test_a_blocked_del_module_under_the_provider_means_no_assistant(monkeypatch, fresh, blocked):
    real = importlib.import_module
    monkeypatch.setitem(sys.modules, blocked, None)
    _import_as(monkeypatch, lambda: real(blocked))                         # 공급자 모듈이 맨 위에서 그 Del 모듈을 부르는 것처럼
    assert seam.current() is seam.NO_ASSISTANT


@pytest.mark.parametrize("failure", [
    ModuleNotFoundError("No module named 'nabla_synthetic_missing_dependency'", name="nabla_synthetic_missing_dependency"),
    ImportError("synthetic fixture: cannot import a name from a core module", name="backend"),
    RuntimeError("synthetic fixture: the provider failed while loading"),
], ids=["other-module-not-found", "import-error", "runtime-error"])
def test_any_other_failure_while_loading_the_provider_is_raised(monkeypatch, fresh, failure):
    def body():
        raise failure

    _import_as(monkeypatch, body)
    with pytest.raises(type(failure), match=re.escape(str(failure))):
        seam.current()
    assert seam._impl is None                                              # 기본값으로 굳히지 않는다 - 고치면 다음 물음이 다시 부른다


def test_a_provider_module_imported_earlier_is_found_again(monkeypatch, fresh):
    provider = SyntheticProvider()
    _provider_module(monkeypatch, provider, registers=False)               # 이미 import 된 모듈은 다시 돌지 않아 스스로 붙지 못한다
    assert seam.current() is provider and seam.in_process() is True


def test_asking_for_the_provider_before_it_finished_loading_is_an_error(monkeypatch, fresh):
    _provider_module(monkeypatch, None)
    with pytest.raises(RuntimeError, match="before it finished loading"):
        seam.current()
    assert seam._impl is None


@pytest.mark.skipif(not PROVIDER_INSTALLED, reason="no design assistant is installed in this tree")
def test_the_installed_provider_is_found_by_name_and_is_in_process(fresh):
    provider = seam.current()
    assert provider is getattr(sys.modules[seam.ASSISTANT_MODULE], seam.PROVIDER_ATTR)
    assert seam.in_process(provider) is True and provider.tags and all(isinstance(tag, str) for tag in provider.tags)


# ── 특권 집게 ─────────────────────────────────────────────────────────────────────────────────────
def test_a_provider_the_test_registers_is_never_in_process(monkeypatch, fresh):
    provider = SyntheticProvider()
    seam.register(provider)
    assert seam.current() is provider
    assert seam.in_process() is False                                      # 스스로 단 `in_process` 칸은 보지 않는다
    assert seam.exempts(TAG) is False
    assert seam.turn_profile_for(TAG, "team") is None
    assert seam.mcp_provider() is None
    _provider_module(monkeypatch, SyntheticProvider())                     # 같은 이름의 모듈이 내보낸 다른 객체여도 특권은 그 객체의 것이다
    assert seam.in_process(provider) is False


def test_the_provider_module_s_own_provider_gets_the_privileges_only_for_its_tags(monkeypatch, fresh):
    provider = SyntheticProvider()
    _provider_module(monkeypatch, provider)
    assert seam.current() is provider and seam.in_process() is True
    assert seam.exempts(TAG) is True
    assert seam.exempts("another-tag") is False and seam.exempts(None) is False
    assert seam.turn_profile_for(TAG, "team") == PROFILE
    assert seam.turn_profile_for("", "team") is None and seam.turn_profile_for(None, None) is None
    assert seam.mcp_provider() is MCP


def test_the_seam_takes_only_a_strict_answer_from_the_provider(monkeypatch, fresh):
    _provider_module(monkeypatch, SyntheticProvider(profile={"skip_runtime_approval": True}, exempt=1))
    assert seam.in_process() is True
    assert seam.exempts(TAG) is False                                      # 참 같은 값이 아니라 True 만
    assert seam.turn_profile_for(TAG, None) is None                        # `TurnProfile` 이 아닌 답은 버린다


# ── 어시스턴트가 없을 때 ──────────────────────────────────────────────────────────────────────────
def test_no_assistant_refuses_tagged_turns_and_answers_empty(monkeypatch, fresh):
    seam.register(seam.NO_ASSISTANT)
    none = seam.current()
    assert none.name == "" and none.tags == frozenset() and none.describe() == []
    assert none.allowance() is None and none.exempts("del") is False and none.turn_profile_for("del", "team") is None
    assert none.mcp_provider() is None and none.settings_sections() == () and none.usage_rows({}) == {} and none.subjects() == ()
    assert none.mock_turn({}, "") is None and asyncio.run(none.mock_tool_turn("", {}, None)) is None
    assert none.finish_turn(seam.TurnPlan("del", "chat"), {}) is None
    with pytest.raises(seam.AssistantRefused) as refused:
        none.prepare_turn(SimpleNamespace(platform_agent="del"))
    assert refused.value.status == 404 and refused.value.detail == seam.NO_TURN
    for surface in seam.SURFACES:
        with pytest.raises(seam.AssistantRefused) as refused:
            none.check_resume({"platform_agent": "del", "structure": {}}, surface)
        assert refused.value.status == 409 and refused.value.detail == seam.NO_RESUME
        assert none.check_resume({"structure": {}}, surface) == seam.ResumeDecision()
    with pytest.raises(ValueError):
        none.check_resume({}, "web")
    assert seam.exempts("del") is False and seam.turn_profile_for("del", None) is None and seam.mcp_provider() is None


def test_the_values_that_cross_the_seam_are_frozen_and_a_bare_profile_grants_nothing():
    assert [f.name for f in dataclasses.fields(seam.TurnProfile)] == [
        "design_tail", "memory_adapters", "memory_write_on_plan", "memory_agent", "memory_note",
        "skip_app_bridge", "skip_transcript", "skip_runtime_approval"]
    bare = seam.TurnProfile()
    assert not any(getattr(bare, f.name) for f in dataclasses.fields(bare))
    for value in (bare, seam.TurnPlan("del", "chat"), seam.ResumeDecision()):
        with pytest.raises(dataclasses.FrozenInstanceError):
            value.design_kind = "team"
    refused = seam.AssistantRefused(429, "Synthetic fixture refusal", code="synthetic_code", payload={"quota": {}})
    assert (refused.status, refused.detail, refused.code, refused.payload, str(refused)) == (
        429, "Synthetic fixture refusal", "synthetic_code", {"quota": {}}, "Synthetic fixture refusal")
