"""설정 키 `usage_poll`(S19) — Settings › Usage polling 이 지나는 문. 저장은 bool 만 받고, 아니면 저장 전에 400 이다. GET 은 env 가 정한
값(`usage_poll_forced`)을 덧붙인다 — 화면의 토글이 그 값으로 잠긴다. 일일 출처 갱신(OR2, Settings › Model & benchmark data)도 같은 꼴로
`refresh_sources_daily_forced`(env `NABLA_SOURCES_REFRESH`)를 덧붙인다.

registry 는 tmp 다(`tests/surface/test_chat_dials.py` 의 `_put_settings` 꼴 — 실 설정 파일을 건드리지 않는다). lifespan 은 돌지 않는다.
"""
from __future__ import annotations

import json
import os

import pytest
from httpx import ASGITransport, AsyncClient

from backend import optional_modules, storage
from backend.main import create_app

REFUSAL = "usage_poll must be true or false"


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """tmp registry 의 설정 파일 — 다른 칸에 기본값이 아닌 값을 두고 시작한다(저장이 그 칸을 지우지 않는지 보려고)."""
    reg = tmp_path / "registry"
    reg.mkdir()
    path = reg / "settings.json"
    path.write_text(json.dumps({"model_fallback": {"enabled": False, "proactive_threshold": 80}}, indent=2) + "\n",
                    encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    return path


async def _call(method: str, body=None):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.request(method, "/api/settings", json=body)


def _saved(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


async def test_usage_poll_is_saved_as_a_boolean(settings_file):
    off = await _call("PUT", {"usage_poll": False})
    assert off.status_code == 200, off.text
    assert off.json()["usage_poll"] is False and _saved(settings_file)["usage_poll"] is False
    assert _saved(settings_file)["model_fallback"] == {"enabled": False, "proactive_threshold": 80}   # 다른 칸은 그대로
    assert storage.usage_poll_choice() is False                     # 예열 루프가 읽는 값
    assert (await _call("GET")).json()["usage_poll"] is False
    on = await _call("PUT", {"usage_poll": True})
    assert on.status_code == 200 and _saved(settings_file)["usage_poll"] is True
    assert storage.usage_poll_choice() is True


def test_the_choice_reads_a_boolean_only_and_none_when_the_file_is_unreadable(settings_file):
    """손으로 고친 파일의 bool 아닌 값과 빠진 키는 기본(켬)으로 읽는다. 깨진 파일은 기본값이 아니라 None 이다 — 예열 루프가 앞 값을 쓴다."""
    for value in ("false", 0, None):
        settings_file.write_text(json.dumps({"usage_poll": value}), encoding="utf-8")
        assert storage.usage_poll_choice() is True, value
    settings_file.write_text("{}", encoding="utf-8")
    assert storage.usage_poll_choice() is True
    settings_file.unlink()
    assert storage.usage_poll_choice() is True                     # 새 뿌리 — 파일이 없다
    settings_file.write_text("{ not json", encoding="utf-8")
    assert storage.usage_poll_choice() is None


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None, [], {}])
async def test_a_non_boolean_usage_poll_is_refused_and_nothing_is_written(settings_file, value):
    """문자열 `"false"` 가 파일에 남으면 읽기(`usage_poll_choice`)가 켬으로 읽는다 — 저장 전에 거절하고, 같이 온 다른 칸도 쓰지 않는다."""
    before = settings_file.read_bytes()
    response = await _call("PUT", {"usage_poll": value, "model_fallback": {"enabled": True}})
    assert response.status_code == 400 and response.json()["detail"] == REFUSAL
    assert settings_file.read_bytes() == before


def _expected_features() -> dict[str, bool]:
    del_ok = False
    if optional_modules.present("backend.platform_agents"):
        from backend import platform_agents

        del_ok = platform_agents.account_allowed()
    return {"mcp": optional_modules.present("backend.mcp"), "del": del_ok}


def _expected_settings(features: dict[str, bool]) -> dict:
    doc = storage.app_settings()
    if not features["del"]:
        doc = {k: v for k, v in doc.items() if k not in ("design_assistant", "platform_agents")}
    return {**doc, **storage.ui_prefs()}


@pytest.mark.parametrize("env,forced", [(None, None), ("", None), ("0", False), (" 0 ", False), ("false", False), ("OFF", False),
                                        ("no", False), ("1", True), ("yes", True), ("true", True)])
async def test_get_settings_reports_the_env_override(settings_file, monkeypatch, env, forced):
    """`usage_poll_forced` — env 가 없거나 비면 null(설정을 따른다), `0` · `false` · `off` · `no`(대소문자 무시)면 false, 그 밖의 값이면
    true. 나머지 몸은 설정 그대로이고, 화면이 이 몸을 그대로 돌려보내도 PUT 은 모르는 키를 버린다(파일에 남지 않는다)."""
    if env is None:
        monkeypatch.delenv(storage.USAGE_POLL_ENV, raising=False)
    else:
        monkeypatch.setenv(storage.USAGE_POLL_ENV, env)
    got = await _call("GET")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body.pop("usage_poll_forced") is forced
    assert body.pop("usage_poll_interval_forced") is None
    assert body.pop("refresh_sources_daily_forced") is None          # 출처 갱신 env 는 봉인이 지웠다 - 폴링 env 가 그 칸을 바꾸지 않는다
    features = _expected_features()
    assert body.pop("features") == features                          # 이 설치의 선택 꾸러미(D663) · Del 접근(D707) - 읽기 전용 칸이다
    assert body == _expected_settings(features)
    echoed = await _call("PUT", got.json())
    assert echoed.status_code == 200, echoed.text
    for key in ("usage_poll_forced", "usage_poll_interval_forced", "refresh_sources_daily_forced", "features"):
        assert key not in _saved(settings_file) and key not in echoed.json()
    assert "theme" not in _saved(settings_file)                     # 판은 config/ui.json 으로 간다


@pytest.mark.parametrize("env,forced", [(None, None), ("", None), ("0", False), (" 0 ", False), ("false", False), ("OFF", False),
                                        ("no", False), ("1", True), ("yes", True), ("true", True)])
async def test_get_settings_reports_the_sources_refresh_env_override(settings_file, monkeypatch, env, forced):
    """`refresh_sources_daily_forced` — `usage_poll_forced` 와 같은 규칙이다(`storage._env_switch`). 설치본 Settings 의 Model & benchmark data
    토글이 이 값으로 잠긴다. 설정 파일의 `refresh_sources_daily` 는 반대로 두어, 칸이 파일이 아니라 env 를 싣는지 본다."""
    settings_file.write_text(json.dumps({"refresh_sources_daily": forced is not True}), encoding="utf-8")
    if env is None:
        monkeypatch.delenv(storage.SOURCES_REFRESH_ENV, raising=False)
    else:
        monkeypatch.setenv(storage.SOURCES_REFRESH_ENV, env)
    assert storage.sources_refresh_override() is forced                # 일일 갱신 루프(`profile_sources.auto_refresh_loop`)가 읽는 값
    got = await _call("GET")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body.pop("refresh_sources_daily_forced") is forced
    assert body.pop("usage_poll_forced") is None
    assert body.pop("usage_poll_interval_forced") is None
    assert body["refresh_sources_daily"] is (forced is not True)        # 저장된 선택은 그대로 실린다 - 잠금은 화면이 건다
    features = _expected_features()
    assert body.pop("features") == features
    assert body == _expected_settings(features)
    echoed = await _call("PUT", got.json())
    assert echoed.status_code == 200, echoed.text
    assert "refresh_sources_daily_forced" not in _saved(settings_file) and "refresh_sources_daily_forced" not in echoed.json()
    assert _saved(settings_file)["refresh_sources_daily"] is (forced is not True)


@pytest.mark.parametrize("seconds", [30, 60, 300, 3600])
async def test_usage_poll_interval_is_saved_as_bounded_int(settings_file, seconds):
    res = await _call("PUT", {"usage_poll_interval_s": seconds})
    assert res.status_code == 200, res.text
    assert res.json()["usage_poll_interval_s"] == seconds
    assert _saved(settings_file)["usage_poll_interval_s"] == seconds
    assert _saved(settings_file)["model_fallback"] == {"enabled": False, "proactive_threshold": 80}
    assert storage.usage_poll_interval_choice() == seconds
    assert storage.usage_poll_interval() == seconds
    assert (await _call("GET")).json()["usage_poll_interval_s"] == seconds


@pytest.mark.parametrize("value", [True, False, "60", 60.5, 0, -1, 29, 3601, None, [], {}])
async def test_invalid_usage_poll_interval_is_refused_and_nothing_is_written(settings_file, value):
    before = settings_file.read_bytes()
    response = await _call("PUT", {"usage_poll_interval_s": value, "model_fallback": {"enabled": True}})
    assert response.status_code == 400 and response.json()["detail"] == storage._POLL_INTERVAL_ERROR
    assert settings_file.read_bytes() == before


def test_poll_interval_choice_falls_back_on_invalid_and_none_when_unreadable(settings_file):
    for bad in ("300", True, False, 0, 29, 3601, None):
        settings_file.write_text(json.dumps({"usage_poll_interval_s": bad}), encoding="utf-8")
        assert storage.usage_poll_interval_choice() == storage.USAGE_POLL_INTERVAL_DEFAULT_S, bad
    settings_file.write_text("{}", encoding="utf-8")
    assert storage.usage_poll_interval_choice() == storage.USAGE_POLL_INTERVAL_DEFAULT_S
    settings_file.unlink()
    assert storage.usage_poll_interval_choice() == storage.USAGE_POLL_INTERVAL_DEFAULT_S
    settings_file.write_text("{ not json", encoding="utf-8")
    assert storage.usage_poll_interval_choice() is None


@pytest.mark.parametrize("env,forced", [
    (None, None), ("", None), ("abc", None), ("0", None), ("29", None), ("3601", None), ("-5", None),
    ("30", 30), (" 180 ", 180), ("3600", 3600),
])
async def test_get_settings_reports_the_poll_interval_env_override(settings_file, monkeypatch, env, forced):
    settings_file.write_text(json.dumps({"usage_poll_interval_s": 300}), encoding="utf-8")
    if env is None:
        monkeypatch.delenv(storage.USAGE_POLL_INTERVAL_ENV, raising=False)
    else:
        monkeypatch.setenv(storage.USAGE_POLL_INTERVAL_ENV, env)
    assert storage.usage_poll_interval_override() == forced
    assert storage.usage_poll_interval() == (forced if forced is not None else 300)
    got = await _call("GET")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body.pop("usage_poll_interval_forced") == forced
    assert body["usage_poll_interval_s"] == 300
    echoed = await _call("PUT", got.json())
    assert echoed.status_code == 200, echoed.text
    assert "usage_poll_interval_forced" not in _saved(settings_file)
    assert "usage_poll_interval_forced" not in echoed.json()
