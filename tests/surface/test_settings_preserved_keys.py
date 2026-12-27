"""설계 어시스턴트의 설정 절이 공급자 것이 된 뒤의 앱 설정(`registry/settings.json`) - 공급자가 없는 설치도 Del 의 두 절을 지우지 않는다(C1-18, F1).

`platform_agents`(고정 실행체) · `design_assistant`(켜짐 · 한도 · 폴백)의 기본값 · 검사는 공급자의 `settings_sections()` 가 가진다. 공급자가 없는 판(공개판)이
저장해도 그 두 절은 파일의 값 그대로 남아야 한다 - 같은 데이터 뿌리를 Del 이 있는 판으로 다시 열면 고정값이 그대로다. 그 밖의 모르는 최상위 키는 지금처럼
버린다.

이 파일은 Del 모듈을 import 하지 않는다 - Del 이 빠진 판에서도 돈다. 공급자는 이음매의 `register` 로 고르고(`NO_ASSISTANT` 또는 시험이 지은 절 하나),
시험 뒤에는 그 전의 공급자로 돌아간다. registry 는 tmp 다.
"""
from __future__ import annotations

import json

import pytest

from backend import bootstrap, storage
from backend import design_assistant as seam

KEPT = ("platform_agents", "design_assistant")
#: Del 이 있는 판이 남긴 꼴 - 옛 이름 칸(`nabla`), 공급자의 검사가 거절할 값("yes"), 기본값과 자료형이 다른 수(20 은 20.0 이 아니다), 모르는 칸
DEL_SECTIONS = {
    "platform_agents": {"del": {"agent_id": "openrouter", "model_id": "openrouter-api", "submodel": "vendor/model-x", "effort": None},
                        "nabla": {"agent_id": "legacy"}},
    "design_assistant": {"enabled": "yes", "monthly_quota_usd": 20, "codex_fallback": True, "later": [1, {"a": None}]},
}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    reg.mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    return reg / "settings.json"


@pytest.fixture
def no_assistant(monkeypatch):
    """공급자가 없는 설치 - 시험 뒤에는 그 전의 공급자로 돌아간다."""
    monkeypatch.setattr(seam, "_impl", seam._impl)
    seam.register(seam.NO_ASSISTANT)


def _write(path, doc) -> None:
    storage._write_json_atomic(path, doc)


def _read(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _bytes(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def test_a_save_without_an_assistant_keeps_both_sections_byte_for_byte(registry, no_assistant):
    _write(registry, {"usage_poll": True, "chat_defaults": {"mode": "agent", "agent": "kimi"}, **DEL_SECTIONS, "stray": 1})
    before = _read(registry)

    saved = storage.save_app_settings({"usage_poll": False,
                                       # 공급자가 없으면 두 절은 모르는 키다 - 조각이 고치지 못하고, 꼴이 틀려도 거절하지 않는다
                                       "platform_agents": {"del": {"agent_id": "changed"}}, "design_assistant": "not an object"})

    after = _read(registry)
    for key in KEPT:
        assert _bytes(after[key]) == _bytes(before[key]), key            # 검사 · 기본값 병합 없이 파일의 값 그대로
        assert _bytes(saved[key]) == _bytes(before[key]), key            # 돌려주는 몸도 같은 값
    assert after["usage_poll"] is False and saved["usage_poll"] is False
    assert "stray" not in after and "stray" not in saved                 # 그 밖의 모르는 키는 지금처럼 버린다
    # 두 절은 공급자 절 자리(Del 이 있는 판이 쓰는 자리)에 선다 - 파일의 순서도 그대로다
    assert list(after) == ["model_fallback", "usage_poll", "usage_poll_interval_s", "session_cleanup", "chat_defaults", *KEPT, "refresh_sources_daily", "chat_next_plan"]
    assert {k: _bytes(v) for k, v in storage.app_settings().items() if k in KEPT} == {k: _bytes(before[k]) for k in KEPT}


def test_without_an_assistant_the_sections_are_not_defaults_and_a_new_root_writes_nothing_for_them(registry, no_assistant):
    assert not set(KEPT) & set(storage._SETTINGS_DEFAULTS)
    assert not set(KEPT) & set(storage.app_settings())                   # 파일이 없으면 두 절도 없다
    storage.save_app_settings({"usage_poll": False})
    assert not set(KEPT) & set(_read(registry))                          # 없던 절을 만들지 않는다
    assert bootstrap.fresh_settings() == {} and bootstrap.FRESH_SETTINGS == {}


class _OneSection(seam.NoAssistant):
    """시험이 지은 공급자 - `design_assistant` 절 하나만 가진다(검사 · 새 뿌리의 값과 함께)."""

    SECTION = seam.SettingsSection(key="design_assistant", default={"enabled": True, "limit": 1},
                                   check=lambda key, value: f"design_assistant.{key} must be true or false"
                                   if key == "enabled" and not isinstance(value, bool) else None,
                                   fresh={"enabled": False})

    def settings_sections(self):
        return (self.SECTION,)


@pytest.fixture
def one_section(monkeypatch):
    monkeypatch.setattr(seam, "_impl", seam._impl)
    seam.register(_OneSection())


def test_a_provider_section_is_a_default_with_its_check_and_the_other_section_is_still_kept(registry, one_section):
    defaults = storage._SETTINGS_DEFAULTS
    assert list(defaults).index("design_assistant") == list(defaults).index("chat_defaults") + 1
    assert defaults["design_assistant"] == {"enabled": True, "limit": 1} and "platform_agents" not in defaults
    assert bootstrap.fresh_settings() == {"design_assistant": {"enabled": False}}

    _write(registry, DEL_SECTIONS)
    read = storage.app_settings()
    assert read["design_assistant"] == {"enabled": True, "limit": 1}      # 공급자의 절은 검사 · 병합을 지난다("yes" 는 기본값, 모르는 칸은 버린다)
    assert _bytes(read["platform_agents"]) == _bytes(DEL_SECTIONS["platform_agents"])   # 공급자가 갖지 않은 절은 그대로

    with pytest.raises(ValueError, match="design_assistant.enabled must be true or false"):
        storage.save_app_settings({"design_assistant": {"enabled": "no"}})
    storage.save_app_settings({"design_assistant": {"enabled": False, "limit": 3, "junk": 1}})
    after = _read(registry)
    assert after["design_assistant"] == {"enabled": False, "limit": 3}
    assert _bytes(after["platform_agents"]) == _bytes(DEL_SECTIONS["platform_agents"])
