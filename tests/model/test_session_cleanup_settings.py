"""세션 정리 설정의 원자적 검증과 env 우선순위(WL1)."""
from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.main import create_app


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "registry" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"model_fallback": {"enabled": False, "proactive_threshold": 80}}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: path.parent)
    return path


async def _settings(method="GET", body=None):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.request(method, "/api/settings", json=body)


def test_only_the_finished_grace_is_left_and_partial_settings_merge(settings_file):
    assert storage.app_settings()["session_cleanup"] == {"finished_grace_s": 30}
    actual = storage.save_app_settings({"session_cleanup": {"finished_grace_s": 0}})
    assert actual["session_cleanup"] == {"finished_grace_s": 0}
    assert actual["model_fallback"] == {"enabled": False, "proactive_threshold": 80}
    assert json.loads(settings_file.read_text(encoding="utf-8"))["session_cleanup"] == actual["session_cleanup"]


@pytest.mark.parametrize("old", [{"idle_ttl_s": 900}, {"idle_ttl_s": 0}, {"max_sessions": 8}, {"unattended_ttl_s": 3600}])
def test_a_time_limit_or_cap_saved_by_an_older_version_is_ignored(settings_file, old):
    """시간으로 닫거나 세션 수를 막는 설정은 없어졌다(D559). 옛 판이 저장한 값이 파일에 남아 있어도 읽히지 않는다."""
    settings_file.write_text(json.dumps({"session_cleanup": {"finished_grace_s": 12, **old}}), encoding="utf-8")
    assert storage.app_settings()["session_cleanup"] == {"finished_grace_s": 12}


@pytest.mark.parametrize("patch", [
    None, [], 30,
    {"finished_grace_s": -1}, {"finished_grace_s": 601}, {"finished_grace_s": 0.05},
    {"finished_grace_s": "30"}, {"finished_grace_s": True}, {"finished_grace_s": None},
])
async def test_invalid_patch_is_400_without_writing_any_field(settings_file, patch):
    before = settings_file.read_bytes()
    response = await _settings("PUT", {"session_cleanup": patch, "usage_poll": False})
    assert response.status_code == 400, response.text
    assert settings_file.read_bytes() == before


@pytest.mark.parametrize("grace", [0, 600])
async def test_boundary_values_are_accepted_and_get_reports_them(settings_file, grace):
    response = await _settings("PUT", {"session_cleanup": {"finished_grace_s": grace}})
    assert response.status_code == 200, response.text
    assert (await _settings()).json()["session_cleanup"] == {"finished_grace_s": grace}
