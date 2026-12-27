"""잘못된 폴백 설정의 저장 거절과 이미 오염된 설정의 복구를 재현한다."""
import json

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.main import create_app
from _optional import needs


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    reg.mkdir()
    path = reg / "settings.json"
    storage_doc = {"usage_poll": False, "chat_defaults": {"model_id": "codex"}}
    path.write_text(json.dumps(storage_doc), encoding="utf-8", newline="\n")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    return path


async def put_settings(body):
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.put("/api/settings", json=body)


async def get_settings():
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/api/settings")


def damage(path, **sections):
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc.update(sections)
    path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")


@pytest.mark.parametrize("value", [
    ["invalid-type"], [], "false", False, 1, None,
    {"enabled": "false"}, {"enabled": 0}, {"enabled": None},
    {"proactive_threshold": -1}, {"proactive_threshold": 101},
    {"proactive_threshold": "95"}, {"proactive_threshold": 95.5},
    {"proactive_threshold": True}, {"proactive_threshold": None},
])
async def test_invalid_fallback_is_400_without_writing_any_settings(settings_file, value):
    before = settings_file.read_bytes()
    response = await put_settings({"model_fallback": value, "usage_poll": True})
    assert response.status_code == 400, response.text
    assert "model_fallback" in response.json()["detail"]
    assert settings_file.read_bytes() == before


@pytest.mark.parametrize("damaged", [["invalid-type"], "bad", None,
                                      {"enabled": "false", "proactive_threshold": -1}])
async def test_valid_patch_recovers_corrupt_fallback_and_preserves_other_settings(settings_file, damaged):
    doc = json.loads(settings_file.read_text(encoding="utf-8"))
    doc["model_fallback"] = damaged
    settings_file.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    response = await put_settings({"model_fallback": {"enabled": False}})
    assert response.status_code == 200, response.text
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["model_fallback"] == {"enabled": False, "proactive_threshold": 95}
    assert saved["usage_poll"] is False
    assert saved["chat_defaults"]["model_id"] == "codex"


@pytest.mark.parametrize("damaged", [["invalid-type"], {"enabled": "false", "proactive_threshold": -1}])
async def test_corrupt_fallback_does_not_fail_a_run(settings_file, tmp_path, damaged):
    settings_file.write_text(json.dumps({"model_fallback": damaged}), encoding="utf-8", newline="\n")
    model = {"id": "test-model", "interface": "cli", "command": "test-model"}
    structure = {"meta": {"id": "fallback-recovery", "name": "Fallback recovery"},
                 "graph": {"nodes": [{"id": "worker", "model": {"id": model["id"]},
                                       "role_prompt": "답하라"}], "final_output": "worker"}, "policy": {}}
    runner = TeamRunner(structure, "복구 확인", registry_dir=settings_file.parent,
                        runs_root=tmp_path / "runs", models=[model], adapter_factory=MockAdapter)
    run = await runner.run()
    assert run["status"] == "completed", run.get("error")
    assert runner._fb_enabled is True and runner._fb_threshold == 95


@pytest.mark.parametrize("threshold", [0, 100])
async def test_threshold_boundaries_and_partial_merge(settings_file, threshold):
    response = await put_settings({"model_fallback": {"enabled": False, "proactive_threshold": threshold}})
    assert response.status_code == 200, response.text
    response = await put_settings({"model_fallback": {"enabled": True}})
    assert response.json()["model_fallback"] == {"enabled": True, "proactive_threshold": threshold}
    runner = object.__new__(TeamRunner)
    runner._load_fallback_settings()
    assert runner._fb_enabled is True and runner._fb_threshold == threshold


async def test_get_reads_each_invalid_fallback_field_as_its_default(settings_file):
    """읽기도 칸 단위다 — 잘못된 칸만 기본값으로 서고 맞는 칸은 그대로 보인다(화면이 이 몸을 되돌려 보내도 400 이 안 난다)."""
    damage(settings_file, model_fallback={"enabled": "false", "proactive_threshold": 40})
    response = await get_settings()
    assert response.status_code == 200, response.text
    assert response.json()["model_fallback"] == {"enabled": True, "proactive_threshold": 40}
    assert (await put_settings(response.json())).status_code == 200


@pytest.mark.parametrize("damaged", [["invalid-type"], "bad", None])
async def test_a_non_object_chat_defaults_reads_as_defaults_and_saving_it_repairs_the_file(settings_file, damaged):
    """객체여야 하는 칸 전부가 같은 병이었다 — 파일의 `chat_defaults` 가 배열이면 그 칸을 저장할 때 병합의 `**` 가 500 을 냈다."""
    damage(settings_file, chat_defaults=damaged)
    response = await get_settings()
    assert response.status_code == 200, response.text
    assert response.json()["chat_defaults"] == storage._SETTINGS_DEFAULTS["chat_defaults"]
    response = await put_settings({"chat_defaults": {"model_id": "kimi"}})
    assert response.status_code == 200, response.text
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["chat_defaults"] == {**storage._SETTINGS_DEFAULTS["chat_defaults"], "model_id": "kimi"}
    assert saved["usage_poll"] is False


@needs("backend.platform_agents")
async def test_a_non_object_platform_agents_is_repaired_by_any_valid_save(settings_file):
    damage(settings_file, platform_agents=["invalid-type"])
    response = await put_settings({"usage_poll": True})
    assert response.status_code == 200, response.text
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["platform_agents"] == storage._SETTINGS_DEFAULTS["platform_agents"]
    assert saved["usage_poll"] is True and saved["chat_defaults"]["model_id"] == "codex"
