"""새로 고침이 거절됐을 때 연결 상태를 `sign_in_needed` 로 바꾸는 문(`app_connections.mark_sign_in_needed`, PRD §6.2) - 실제 MK1 · MK2 함수와
봉인된 메모리 키링. 외부 프로세스 · 네트워크 · 실제 키링은 없다."""
import asyncio

import pytest

from _apps_env import build
from backend import app_connections as apps
from backend import app_secrets

TOKEN = "fixture-pat-0123456789"


@pytest.fixture
def connected(monkeypatch, tmp_path, fake_keyring):
    build(monkeypatch, tmp_path)
    saved = apps.add({"app": "github", "agents": ["alpha"]})["agents"][0]
    record_id, generation = saved["record_id"], saved["generations"]["github"]
    apps.commit_secret("alpha", "github", "bearer", TOKEN, record_id=record_id, generation=generation)
    assert apps.read("alpha")["connections"][0]["state"] == "connected"
    return record_id, generation


def test_a_live_connection_becomes_sign_in_needed_and_keeps_its_secret(connected):
    record_id, generation = connected
    saved = apps.mark_sign_in_needed("alpha", "github", record_id=record_id, generation=generation)
    connection = saved["connections"][0]
    assert connection["state"] == "sign_in_needed"
    assert saved["generations"]["github"] == generation          # 상태만 바뀐다 - 세대를 올리지 않는다(로그인 중인 토큰을 버리지 않는다)
    assert connection["secret_ref"] is True and app_secrets.has("alpha", "github", "bearer")
    assert apps.read("alpha")["connections"][0]["state"] == "sign_in_needed"


def test_a_stale_identity_generation_or_unknown_app_changes_nothing(connected):
    record_id, generation = connected
    before = apps.read("alpha")
    assert apps.mark_sign_in_needed("alpha", "github", record_id=record_id, generation=generation + 1) is None
    assert apps.mark_sign_in_needed("alpha", "github", record_id="0" * 32, generation=generation) is None
    assert apps.mark_sign_in_needed("alpha", "linear", record_id=record_id, generation=generation) is None
    assert apps.read("alpha") == before


def test_it_does_not_revive_a_closed_connection_and_writes_once(connected):
    record_id, generation = connected
    assert apps.mark_sign_in_needed("alpha", "github", record_id=record_id, generation=generation) is not None
    revision = apps.read("alpha")["revision"]
    assert apps.mark_sign_in_needed("alpha", "github", record_id=record_id, generation=generation) is None   # 이미 sign_in_needed
    assert apps.read("alpha")["revision"] == revision
    closed = asyncio.run(apps.remove("alpha", "github"))
    assert closed["connections"] == []
    assert apps.mark_sign_in_needed("alpha", "github", record_id=record_id, generation=closed["generations"]["github"]) is None
    assert apps.read("alpha")["connections"] == []
