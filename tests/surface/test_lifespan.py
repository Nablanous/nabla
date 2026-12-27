"""선택적 CLI 홈 예열 실패는 서버의 기동·종료를 막지 않는다."""
from __future__ import annotations

import logging

import pytest
from starlette.testclient import TestClient

from backend.executor.adapters import isolation
from backend.main import create_app


@pytest.mark.parametrize("message", [
    "Private storage cannot contain hard links",
    "Private storage must belong to this account",
    "Private storage cannot be a link or junction",
])
def test_cli_home_warmup_failure_does_not_block_startup(tmp_path, monkeypatch, caplog, message):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    calls = []

    def failed_warmup():
        calls.append(1)
        raise OSError(message)

    monkeypatch.setattr(isolation, "cli_home_root", failed_warmup)
    with caplog.at_level(logging.WARNING, logger="nabla.main"):
        with TestClient(create_app()) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/api/auth/status").status_code == 200
    assert calls == [1]
    warnings = [record.getMessage() for record in caplog.records if record.name == "nabla.main"]
    assert any("CLI home warmup failed" in warning and message in warning
               and "startup will continue" in warning for warning in warnings)


def test_a_startup_failure_after_the_engine_starts_still_stops_all_started_services(tmp_path, monkeypatch):
    """기동 도중 어느 단계(`pa_wake.start()` 등)가 실패해도 이미 시작한 감독 · 부하 표본기 · Routine 스케줄러 · 배경 작업을 모두 정리한 뒤 실패를 올린다."""
    import asyncio

    from backend import chat_engine_supervisor as sup
    from backend import system_load

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    seen = []
    monkeypatch.setattr(sup, "start", lambda *a, **k: seen.append("engine.start"))
    monkeypatch.setattr(sup, "stop", lambda timeout=None: seen.append("engine.stop"))
    real_sampler_stop = system_load.sampler.stop

    def track_sampler_stop():
        seen.append("sampler.stop")
        return real_sampler_stop()

    monkeypatch.setattr(system_load.sampler, "stop", track_sampler_stop)
    app = create_app()
    real_sched_close = app.state.routine_scheduler.close

    async def track_sched_close():
        seen.append("scheduler.close")
        return await real_sched_close()

    async def broken_pa_wake():
        seen.append("pa_wake.start")
        raise RuntimeError("pa wake did not start")

    monkeypatch.setattr(app.state.routine_scheduler, "close", track_sched_close)
    monkeypatch.setattr(app.state.pa_wake, "start", broken_pa_wake)

    async def run():
        async with app.router.lifespan_context(app):
            pytest.fail("the lifespan started")

    with pytest.raises(RuntimeError, match="pa wake"):
        asyncio.run(run())
    assert "engine.start" in seen and "engine.stop" in seen
    assert "sampler.stop" in seen
    assert "scheduler.close" in seen
    assert app.state.routine_scheduler.loop_task is None or app.state.routine_scheduler.loop_task.done()


def test_a_startup_failure_after_scheduler_starts_still_shuts_down_runs_and_terminals(tmp_path, monkeypatch):
    """예약기 첫 tick 이 Connect 초기화 중 run 을 띄운 뒤 기동이 실패·취소돼도 run · 터미널 회수 경로가 돈다."""
    import asyncio

    from backend import main

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    shutdown_called = []

    async def fake_shutdown(manager):
        shutdown_called.append(manager)

    monkeypatch.setattr(main, "_shutdown_runs_and_terminals", fake_shutdown)
    app = create_app()

    async def broken_pa_wake():
        raise RuntimeError("pa wake failed")

    monkeypatch.setattr(app.state.pa_wake, "start", broken_pa_wake)

    async def run():
        async with app.router.lifespan_context(app):
            pytest.fail("the lifespan started")

    with pytest.raises(RuntimeError, match="pa wake failed"):
        asyncio.run(run())
    assert len(shutdown_called) == 1


def test_cancelling_startup_while_engine_start_runs_waits_before_stopping(tmp_path, monkeypatch):
    """기동 취소 시 워커 스레드에서 돌고 있는 `chat_engine_supervisor.start` 가 끝난 뒤에야 `stop` 이 불린다."""
    import asyncio
    import threading

    from backend import chat_engine_supervisor as sup

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    entered = threading.Event()
    release = threading.Event()
    order = []

    def slow_start(*a, **k):
        order.append("start.begin")
        entered.set()
        release.wait(timeout=5.0)
        order.append("start.end")

    def track_stop(timeout=None):
        order.append("stop")

    monkeypatch.setattr(sup, "start", slow_start)
    monkeypatch.setattr(sup, "stop", track_stop)
    app = create_app()

    async def run():
        cm = app.router.lifespan_context(app)
        task = asyncio.create_task(cm.__aenter__())
        while not entered.is_set():
            await asyncio.sleep(0.005)
        task.cancel()
        await asyncio.sleep(0.02)
        assert order == ["start.begin"], f"stop ran before start finished: {order}"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert order == ["start.begin", "start.end", "stop"]


def test_spend_sweep_waits_for_sibling_when_one_fails(tmp_path, monkeypatch, caplog):
    """두 비용 훑기 중 한쪽이 먼저 예외를 내도 다른 쪽이 끝날 때까지 기다린 뒤 HTTP 를 연다."""
    import threading
    import time

    from backend import spend_gate, task_cost

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    finished = threading.Event()

    def slow_task_sweep():
        time.sleep(0.08)
        finished.set()
        return {"released": 0}

    def failing_gate_sweep():
        raise RuntimeError("gate sweep exploded")

    monkeypatch.setattr(task_cost, "sweep", slow_task_sweep)
    monkeypatch.setattr(spend_gate, "sweep", failing_gate_sweep)
    with caplog.at_level(logging.WARNING, logger="nabla.main"):
        with TestClient(create_app()) as client:
            assert finished.is_set(), "HTTP opened while task_cost.sweep was still running"
            assert client.get("/health").status_code == 200
    warnings = [record.getMessage() for record in caplog.records if record.name == "nabla.main"]
    assert any("spend sweep failed" in w and "gate sweep exploded" in w for w in warnings)


def test_startup_warm_delay_is_off_in_mock_and_fast_test_runs(monkeypatch):
    """기동 직후 뒤 작업의 첫 차례를 미루는 초 - 모의 · 주기를 줄인 시험에서는 0 이라 시험이 기다리지 않는다."""
    from backend import main

    monkeypatch.delenv("NABLA_MOCK", raising=False)
    monkeypatch.setattr(main, "USAGE_POLL_PERIOD", 60)
    assert main._startup_warm_delay() == main.STARTUP_WARM_DELAY > 0
    monkeypatch.setattr(main, "USAGE_POLL_PERIOD", 1)
    assert main._startup_warm_delay() == 0
    monkeypatch.setattr(main, "USAGE_POLL_PERIOD", 60)
    monkeypatch.setenv("NABLA_MOCK", "1")
    assert main._startup_warm_delay() == 0
