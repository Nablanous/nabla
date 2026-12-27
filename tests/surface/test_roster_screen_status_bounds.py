"""화면의 상태 읽기(D642)의 상한 - PR #558 교차 검토 1차가 "재지 않는다" 고 한 자리를 잰다.

- 차가운 선언 프로브: 캐시 전용 판이 그 자리에서 `agy models` 를 띄우거나 명령 잠금을 기다리지 않는다(P2).
- WSL: 캐시된 감지 읽기가 도는 훑기의 잠금(`agent_catalog._SCAN_LOCK`) 뒤에 서지 않는다(P2).
- 실패한 다시 재기: 공식 상태가 계속 실패하면 옛 "로그인됨" 을 `_OFFICIAL_MAX_STALE` 너머로 내지 않는다(P2).
- 편 사이: 한 편의 느린 뒤 계산이 다른 편의 읽기를 막지 않는다.
- 차가운 편이 많을 때: 첫 답을 기다리는 요청들이 스레드풀을 쥐지 않아 다른 동기 라우트가 답한다.

실제 CLI · 자격은 쓰지 않는다(가짜 `_run_status` · `_run_auth_probe` 를 문으로 붙잡는다). 시간 문턱 대신 문 · 사건 · 스레드 끝으로 순서를 정하고, 나이는 캐시의 기록
시각을 직접 옮긴다. `WAIT` 는 고장 때 멈추지 않게 하는 상한이다.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend import agent_status, agent_catalog, availability, harness_catalog, roster, roster_api, storage
from backend.accounts import identity

WAIT = 10.0
MARKER = "not logged into Antigravity"


class Gate:
    def __init__(self, answer):
        self.answer = answer
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, *args, **kwargs):
        self.calls.append(threading.current_thread().name)
        self.started.set()
        self.release.wait(WAIT)
        return self.answer(*args, **kwargs)


def _claude_ok(vendor, exe, folder):
    doc = {"loggedIn": True, "authMethod": "claude.ai", "email": "bounds@example.test", "subscriptionType": "pro"}
    return subprocess.CompletedProcess([exe], 0, json.dumps(doc), "")


def _agy_ok(cmd, *, timeout=None):
    return subprocess.CompletedProcess(cmd, 0, "gemini-3\tGemini 3\n", "")


@pytest.fixture
def world(tmp_path, monkeypatch):
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "auth_file": str(tmp_path / "missing" / "cred")},
        {"id": "antigravity", "interface": "cli", "command": "agy",
         "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": MARKER, "reason": "Not logged into Antigravity"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    (tmp_path / "claude-config").mkdir()
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(availability, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda name: f"C:/fake/{name}.exe")
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    monkeypatch.setattr(availability, "_bg_probes", {})
    monkeypatch.setattr(availability, "_probe_locks", {})
    identity.clear_cache()
    availability.clear_cache()
    roster.save_agent({"id": "claude", "name": "Claude", "runtime": "cli", "engine": {"model_id": "claude-code"}, "capabilities": {}, "source": "user"})
    roster.save_agent({"id": "agy", "name": "Agy", "runtime": "cli", "engine": {"model_id": "antigravity"}, "capabilities": {}, "source": "user"})
    gates: list[Gate] = []
    yield gates
    for g in gates:
        g.release.set()
    _join()
    identity.clear_cache()
    availability.clear_cache()


def _join() -> None:
    for t in [t for t in threading.enumerate() if t.name.startswith(("nabla-status:", "nabla-auth-probe:"))]:
        t.join(WAIT)
        assert not t.is_alive(), f"{t.name} did not finish"


def _install(monkeypatch, world, target, name, answer) -> Gate:
    gate = Gate(answer)
    world.append(gate)
    monkeypatch.setattr(target, name, gate)
    return gate


def test_the_cache_only_read_never_runs_a_cold_declared_probe(world, monkeypatch):
    """선언 프로브의 답이 한 번도 없다 - 캐시 전용 판은 그 자리에서 `agy models` 를 띄우지도 명령 잠금을 기다리지도 않는다(뒤 계산만 잰다)."""
    gate = _install(monkeypatch, world, availability, "_run_auth_probe", _agy_ok)
    s = roster_api.screen_status(roster.get_agent("agy"), wait=0)
    assert gate.started.wait(WAIT), "the background check never started"
    assert s["logged_in"] is None and s["checking"] is True
    assert all(name.startswith(("nabla-status:", "nabla-auth-probe:")) for name in gate.calls), gate.calls
    gate.release.set()
    _join()
    assert roster_api.screen_status(roster.get_agent("agy"))["logged_in"] is True


def test_a_cached_wsl_read_does_not_wait_behind_a_running_scan(world, monkeypatch):
    monkeypatch.setattr(agent_catalog, "_SCAN_CACHE", (time.monotonic(), {"installed": [], "distros": ["Ubuntu"], "errors": []}))
    took = {}
    with agent_catalog._SCAN_LOCK:                    # 훑기가 WSL 명령을 기다리며 잠금을 쥔 모습

        def read():
            t0 = time.monotonic()
            took["value"] = agent_catalog.cached_detections()
            took["s"] = time.monotonic() - t0

        reader = threading.Thread(target=read)
        reader.start()
        reader.join(2.0)
        assert not reader.is_alive(), "the cached read waited for the scan lock"
    assert took["value"]["distros"] == ["Ubuntu"]


def test_a_failing_official_refresh_does_not_keep_an_old_sign_in_alive(world, monkeypatch):
    """옛 성공 답의 나이가 `_OFFICIAL_MAX_STALE` 를 넘겼고 다시 재기는 계속 실패한다 - 화면은 옛 "로그인됨" 도 파일 추측도 아닌 모름이다. 그 첫 읽기가 다시
    묻기를 깨운다(D864 - 잠자기에서 깬 PC 의 옛 답은 그 물음이 실패할 때까지 남는다)."""
    ok = _install(monkeypatch, world, identity, "_run_status", _claude_ok)
    ok.release.set()
    assert roster_api.screen_status(roster.get_agent("claude"), wait=WAIT)["logged_in"] is True
    _join()
    for key, hit in list(identity._cache.items()):
        old = dict(hit[2], checked_at=(datetime.now() - timedelta(seconds=agent_status._OFFICIAL_MAX_STALE + 60)).isoformat(timespec="seconds"))
        identity._cache[key] = (hit[0] - 100_000, hit[1], old)

    def timeout(vendor, exe, folder):
        raise subprocess.TimeoutExpired([exe], 15)

    monkeypatch.setattr(identity, "_run_status", timeout)
    roster_api._status_refresh.clear()
    roster_api.screen_status(roster.get_agent("claude"), wait=WAIT)
    _join()
    s = roster_api.screen_status(roster.get_agent("claude"), wait=WAIT)
    assert s["logged_in"] is None, "an expired answer whose refresh keeps failing must read as unverified"
    assert s.get("readiness", {}).get("state") != "ready"


def test_an_old_answer_inside_the_max_stale_age_is_still_shown_while_refreshing(world, monkeypatch):
    ok = _install(monkeypatch, world, identity, "_run_status", _claude_ok)
    ok.release.set()
    assert roster_api.screen_status(roster.get_agent("claude"), wait=WAIT)["logged_in"] is True
    _join()
    for key, hit in list(identity._cache.items()):
        identity._cache[key] = (hit[0] - 1_200, *hit[1:])           # TTL(600초)은 지났고 표시 상한(1,800초) 안 - 나이는 이 단조 시각으로 잰다
    roster_api._status_refresh.clear()
    slow = _install(monkeypatch, world, identity, "_run_status", _claude_ok)
    t0 = time.monotonic()
    assert roster_api.screen_status(roster.get_agent("claude"), wait=WAIT)["logged_in"] is True
    assert time.monotonic() - t0 < WAIT / 2
    slow.release.set()


def test_a_slow_refresh_of_one_agent_does_not_hold_another(world, monkeypatch):
    claude = _install(monkeypatch, world, identity, "_run_status", _claude_ok)      # claude 의 뒤 계산은 문에 붙잡힌다
    probe = _install(monkeypatch, world, availability, "_run_auth_probe", _agy_ok)
    probe.release.set()
    roster_api.screen_status(roster.get_agent("claude"), wait=0)
    assert claude.started.wait(WAIT)
    t0 = time.monotonic()
    s = roster_api.screen_status(roster.get_agent("agy"), wait=WAIT)
    assert s["logged_in"] is True and time.monotonic() - t0 < WAIT / 2
    claude.release.set()


def test_many_cold_agents_waiting_do_not_starve_the_thread_pool(world, monkeypatch):
    """첫 답을 기다리는 상태 요청 45개(anyio 스레드풀의 기본 자리 40 보다 많다)가 도는 동안 다른 동기 라우트가 답한다 - 기다림은 이벤트 루프의 future 이지 스레드가 아니다."""
    from fastapi import FastAPI

    for i in range(45):
        roster.save_agent({"id": f"c{i:02d}", "name": f"C{i}", "runtime": "cli", "engine": {"model_id": "claude-code"},
                           "account": None, "capabilities": {}, "source": "user",
                           "provenance": {"made_as": roster.CUSTOM}})
    gate = _install(monkeypatch, world, identity, "_run_status", _claude_ok)
    app = FastAPI()
    app.include_router(roster_api.router, prefix="/api")

    @app.get("/api/ping")
    def ping():                                        # 동기 라우트 - 스레드풀에서 돈다
        return {"ok": True}

    async def scenario():
        import httpx

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            waits = [asyncio.create_task(client.get(f"/api/registry/roster/c{i:02d}/status")) for i in range(45)]
            await asyncio.sleep(0)
            assert await asyncio.to_thread(gate.started.wait, WAIT)
            t0 = time.monotonic()
            pings = await asyncio.gather(*[client.get("/api/ping") for _ in range(50)])
            took = time.monotonic() - t0
            gate.release.set()
            done = await asyncio.gather(*waits)
            return pings, took, done

    pings, took, done = asyncio.run(scenario())
    assert all(r.status_code == 200 for r in pings)
    assert took < WAIT / 2, f"sync routes waited {took:.1f}s behind the status requests"
    assert all(r.status_code == 200 for r in done)
