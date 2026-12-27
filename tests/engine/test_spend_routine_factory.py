"""Hermes Routine 의 분 틱이 주입하는 실제 공장은 mock 환경 변수만으로 비용 문을 비키지 못한다 (Nebula N1 design §6.8, 2회차 리뷰 P0).

`Scheduler.fire` 는 앱의 공장 대신 호출별 전용 공장(`HermesRoutineAdapter` 를 만든다 - 실제 Hermes CLI 를 띄운다)을 `RunManager.start` 에 넘긴다. 시작 문이 `NABLA_MOCK` 만 보고
면제하면 mock 데이터 뿌리에서도 승인 · 상한 없이 유료 Hermes 설정이 불린다. 면제는 그 호출이 실제로 쓰는 공장이 돈이 안 나간다고 스스로 밝힐 때뿐이다.
모두 밀폐다 - 실행 파일은 `hermes_stub` 의 대역이고 실제 호출이 일어나면 그 대역이 `HERMES_STUB_LOG` 에 한 줄을 남긴다.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from backend import atomic_io, spend_gate as gate
from backend.automations import store
from backend.automations.scheduler import Scheduler
from backend.hermes_import import discovery, service
from backend.main import create_app
from backend.run_manager import RunRefused
from hermes_stub import cron_job, make_stub

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

FIXED = datetime(2026, 10, 13, 0, tzinfo=timezone.utc)


@pytest.fixture
def imported(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "nabla"))
    hermes_root = tmp_path / "hermes"
    home = hermes_root / "profiles/personal"
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(hermes_root))
    monkeypatch.setattr(service, "now", lambda: FIXED)
    exe = make_stub(tmp_path / "bin")
    monkeypatch.setattr(discovery.shutil, "which", lambda _: exe)
    atomic_io.write_text(home / "config.yaml", "timezone: UTC\nmodel:\n  default: fixture-model\n  provider: fixture\nmemory_enabled: false\n")
    atomic_io.write_json(home / "cron/jobs.json", {"jobs": [cron_job("job1", name="fixture-job")]})
    peek = service.preview()
    ident = peek["profiles"][0]["jobs"][0]["id"]
    assert peek["profiles"][0]["jobs"][0]["status"] == "ready"
    service.import_preview(peek["preview_id"], [ident], create_disabled=False)
    return ident


@pytest.fixture
def launches(tmp_path, monkeypatch):
    """대역 실행 파일이 불릴 때마다 한 줄을 남기는 기록 - 가져오기가 끝난 뒤에 켜므로 모델 호출(`chat -q …`)만 센다."""
    log = tmp_path / "hermes-launches.jsonl"
    monkeypatch.setenv("HERMES_STUB_LOG", str(log))

    def read() -> list[dict]:
        return [json.loads(raw) for raw in log.read_text(encoding="utf-8").splitlines() if raw.strip()] if log.exists() else []

    return read


async def test_a_hermes_routine_in_a_mock_environment_goes_through_the_cost_gate_and_launches_nothing(imported, launches, monkeypatch):
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.delenv("NABLA_SPEND_GATE", raising=False)
    assert gate.inert() is True                                                                                   # 환경은 mock 이다
    app = create_app()
    assert app.state.adapter_factory.spends_money is False                                                         # 앱 자신의 공장은 스스로 밝혔다 - 이 시험의 공장은 그것이 아니다
    scheduler = Scheduler(app.state.manager, now=lambda: FIXED)
    with pytest.raises(RunRefused) as raised:
        await scheduler.fire(imported)
    assert raised.value.code == gate.COST_BOUND_UNAVAILABLE and raised.value.status == 422                           # 벤더 CLI 라 상한을 구할 수 없다 - 승인으로도 열리지 않는다
    assert raised.value.payload["reason"] == "transport"
    assert launches() == []                                                                                       # 실제 Hermes 실행 파일은 한 번도 불리지 않았다
    assert app.state.manager.handles == {} and gate.list_approvals() == []
    state = store.state(imported)
    assert state.get("active") is None and state["last_result"] == "failed" and not state.get("successes")


async def test_the_same_routine_in_a_real_environment_is_refused_the_same_way(imported, launches, monkeypatch):
    """대조 - `NABLA_MOCK` 이 없는 실제 앱에서는 처음부터 같은 문을 지난다. mock 환경도 이제 같은 결과다."""
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    monkeypatch.delenv("NABLA_SPEND_GATE", raising=False)
    assert gate.inert() is False
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    with pytest.raises(RunRefused) as raised:
        await scheduler.fire(imported)
    assert raised.value.code == gate.COST_BOUND_UNAVAILABLE and launches() == []
