"""설정 키 `theme` — Settings › Appearance 가 지나는 문. 기본은 light 이고 light · dark · system 만 저장한다. 손으로 고친 파일의
모르는 값은 기본값으로 읽는다(화면이 깨진 값으로 칠하지 않게).

판은 화면 취향이라 추적 `registry/settings.json` 이 아니라 gitignore 된 `config/ui.json` 에 산다 — 판을 고를 때마다 레포가
dirty 가 되지 않게. registry 는 tmp 이고 취향 파일은 `_hermetic_ui_prefs` 가 테스트 폴더로 돌린다(실 파일을 건드리지 않는다).
"""
from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from _paths import REPO_ROOT
from _optional import withheld
from backend import storage
from backend.main import create_app


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    reg.mkdir()
    path = reg / "settings.json"
    path.write_text(json.dumps({"usage_poll": False}, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    return path


async def _call(method: str, body=None):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.request(method, "/api/settings", json=body)


def _prefs() -> dict:
    return json.loads(storage._ui_prefs_path().read_text(encoding="utf-8"))


async def test_theme_defaults_to_light_and_saves_each_choice_outside_the_tracked_file(settings_file):
    before = settings_file.read_bytes()
    got = await _call("GET")
    assert got.status_code == 200 and got.json()["theme"] == "light"
    for choice in ("dark", "system", "light"):
        put = await _call("PUT", {"theme": choice})
        assert put.status_code == 200, put.text
        assert put.json()["theme"] == choice and _prefs() == {"theme": choice}
        assert put.json()["usage_poll"] is False                        # 몸은 설정과 한 몸이다
        assert settings_file.read_bytes() == before                     # 판만 고른 저장은 설정 파일을 쓰지 않는다
    assert (await _call("GET")).json()["theme"] == "light"


async def test_a_mixed_save_splits_the_theme_from_the_settings(settings_file):
    put = await _call("PUT", {"theme": "dark", "usage_poll": True})
    assert put.status_code == 200, put.text
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["usage_poll"] is True and "theme" not in saved
    assert _prefs() == {"theme": "dark"} and (await _call("GET")).json()["theme"] == "dark"


async def test_a_theme_only_save_works_while_the_settings_file_is_broken(settings_file):
    settings_file.write_text("{ not json", encoding="utf-8")
    put = await _call("PUT", {"theme": "dark"})
    assert put.status_code == 200, put.text
    assert settings_file.read_text(encoding="utf-8") == "{ not json"     # 깨진 설정은 고칠 때까지 그대로 둔다
    assert (await _call("PUT", {"usage_poll": True})).status_code == 409


@pytest.mark.parametrize("value", ["Dark", "blue", "", None, 1, True, ["dark"], {"mode": "dark"}])
async def test_an_unknown_theme_is_refused_and_nothing_is_written(settings_file, value):
    before = settings_file.read_bytes()
    response = await _call("PUT", {"theme": value, "usage_poll": True})
    assert response.status_code == 400 and response.json()["detail"] == "theme must be one of light, dark, system"
    assert settings_file.read_bytes() == before and not storage._ui_prefs_path().exists()


@pytest.mark.parametrize("text", ['{"theme": "blue"}', '{"theme": 3}', '{"theme": null}', '["dark"]', "{ not json"])
def test_a_hand_edited_or_broken_prefs_file_reads_as_the_default(text):
    path = storage._ui_prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert storage.ui_prefs()["theme"] == "light"


@pytest.mark.skipif(withheld("registry/settings.json"), reason="the tracked settings file is not in the open-source build (D663)")
def test_the_tracked_settings_file_carries_no_ui_prefs():
    """추적 파일에는 화면 취향이 없다 — 판을 고를 때마다 레포가 dirty 가 되면 안 된다. 설정 칸의 순서는 저장 순서와 같다."""
    tracked = json.loads((REPO_ROOT / "registry" / "settings.json").read_text(encoding="utf-8"))
    assert not set(tracked) & set(storage.UI_PREFS_DEFAULTS)
    assert not set(storage._SETTINGS_DEFAULTS) & set(storage.UI_PREFS_DEFAULTS)
    assert list(tracked) == [k for k in storage._SETTINGS_DEFAULTS if k in tracked]
