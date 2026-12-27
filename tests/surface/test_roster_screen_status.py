"""화면의 상태 읽기(D642) - `GET /registry/roster/{id}/status`(fresh 아님)는 캐시에서 답하고, 첫 답이 없을 때만 기다리며, 그래도 없으면 "모름" 이다.

공식 상태 명령(`claude auth status`)은 `identity._run_status` 를 문(`Gate`)으로 붙잡는 가짜로 바꾼다 - 실제 CLI · 자격은 쓰지 않는다. 시간 문턱이 아니라
문이 열렸는가 · 스레드가 끝났는가로 순서를 정한다(`tests/model/test_auth_probe_event_loop.py` 와 같은 꼴). `WAIT` 는 고장 났을 때 멈추지 않게 하는 상한이다.
로그인 창의 확인(`?fresh=1`)은 종전대로 그 자리에서 잰다 - 그 답이 "로그인됐다" 의 근거라 낡은 값이면 안 된다.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

from backend import harness_catalog, roster, roster_api, storage
from backend.accounts import identity

WAIT = 10.0
AGENT = "claude"


class Gate:
    """가짜 `_run_status` - 부른 스레드 이름을 남기고, 문이 열릴 때까지 붙잡혀 있다가 `logged` 대로 답한다."""

    def __init__(self, logged: bool = True):
        self.logged = logged
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, vendor, exe, folder):
        self.calls.append(threading.current_thread().name)
        self.started.set()
        self.release.wait(WAIT)
        doc = {"loggedIn": self.logged, "authMethod": "claude.ai" if self.logged else "none"}
        if self.logged:
            doc.update(email="screen@example.test", subscriptionType="pro")
        return subprocess.CompletedProcess([exe], 0 if self.logged else 1, json.dumps(doc), "")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    # 로그인 판정 파일(`auth_file`)은 일부러 없다 - 첫 답 전의 대체 판정이 "로그아웃" 이 되는 자리다
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "auth_file": str(tmp_path / "missing" / "cred")},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    (tmp_path / "claude-config").mkdir()
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    identity.clear_cache()
    roster.save_agent({"id": AGENT, "name": "Claude", "runtime": "cli", "engine": {"model_id": "claude-code"}, "capabilities": {}, "source": "user"})
    fake = Gate()
    monkeypatch.setattr(identity, "_run_status", fake)
    yield fake
    fake.release.set()
    _join()
    identity.clear_cache()


def _join() -> None:
    for t in [t for t in threading.enumerate() if t.name.startswith("nabla-status:")]:
        t.join(WAIT)
        assert not t.is_alive(), f"{t.name} did not finish"


def _screen(wait: float = 0.0) -> dict:
    return roster_api.screen_status(roster.get_agent(AGENT), wait=wait)


def _age_official_answer() -> None:
    """공식 상태의 TTL(600초)이 지났고 화면 상한(1,800초) 안인 모습 - 값은 그대로 두고 잰 시각(단조)만 20분 전으로 돌린다."""
    for key, hit in list(identity._cache.items()):
        identity._cache[key] = (hit[0] - 1_200, *hit[1:])


def test_a_first_answer_still_being_checked_is_unknown_not_logged_out(gate):
    """첫 답 전에는 대체 판정(`auth_file` 이 없다 → False)을 싣지 않는다 - 화면이 로그아웃 경고 · 로그인 단추를 내면 안 된다."""
    s = _screen(wait=0)
    assert gate.started.wait(WAIT), "the background check never started"
    assert s["logged_in"] is None and s["checking"] is True
    gate.release.set()
    _join()
    s = _screen(wait=0)
    assert s["logged_in"] is True and "checking" not in s
    assert gate.calls == [f"nabla-status:{AGENT}"], "the official status command runs only on the background thread"


def test_the_route_waits_for_a_first_answer_like_it_used_to(gate):
    timer = threading.Timer(0.2, gate.release.set)
    timer.start()
    try:
        s = _screen(wait=WAIT)
    finally:
        timer.cancel()
    assert s["logged_in"] is True and "checking" not in s
    assert len(gate.calls) == 1


def test_a_stale_answer_is_served_at_once_and_a_sign_out_shows_on_the_next_read(gate, monkeypatch):
    gate.release.set()
    assert _screen(wait=WAIT)["logged_in"] is True
    _join()
    _age_official_answer()
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    gate.logged = False
    gate.release.clear()
    t0 = time.monotonic()
    assert _screen(wait=WAIT)["logged_in"] is True
    assert time.monotonic() - t0 < WAIT / 2, "a stale answer must not wait for the status command"
    gate.release.set()
    _join()
    assert _screen()["logged_in"] is False


def test_a_warm_answer_does_not_run_the_command_again_within_its_ttl(gate):
    """뒤 계산은 캐시의 TTL 을 지킨다 - 화면이 자주 물어도 공식 상태 명령을 더 자주 띄우지 않는다."""
    gate.release.set()
    assert _screen(wait=WAIT)["logged_in"] is True
    _join()
    roster_api._status_refresh.clear()                    # 간격 제한까지 풀어도
    for _ in range(3):
        # 잰 지 1분 - fresh 바닥(10초)은 지났고 TTL(600초)은 안 지났다. 뒤 계산이 TTL 이 아니라 fresh 로 쟀다면 여기서 명령이 다시 뜬다
        for key, hit in list(identity._cache.items()):
            identity._cache[key] = (hit[0] - 60, *hit[1:])
        _screen()
        _join()
        roster_api._status_refresh.clear()
    assert len(gate.calls) == 1


def test_concurrent_reads_start_one_background_check_per_agent(gate):
    results: list[dict] = []
    threads = [threading.Thread(target=lambda: results.append(_screen(wait=0))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert gate.started.wait(WAIT)
    assert len([t for t in threading.enumerate() if t.name == f"nabla-status:{AGENT}"]) == 1
    gate.release.set()
    _join()
    assert len(gate.calls) == 1
    assert all(r["logged_in"] is None for r in results)


def test_the_cached_read_never_runs_the_status_command_itself(gate):
    roster_api.agent_status(roster.get_agent(AGENT), cached_only=True)
    assert gate.calls == []


def test_cached_only_status_route_never_warms_or_enforces_account_state(gate, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.accounts import store

    def unexpected(*args, **kwargs):
        raise AssertionError("a cached-only display read called an account refresh or write path")

    monkeypatch.setattr(roster_api, "_refresh_status", unexpected)
    monkeypatch.setattr(store, "enforce_unique_account", unexpected)
    monkeypatch.setattr(store, "retry_rejected_receipts", unexpected)
    app = FastAPI()
    app.include_router(roster_api.router, prefix="/api")
    with TestClient(app) as client:
        response = client.get(f"/api/registry/roster/{AGENT}/status", params={"cached_only": "1"})
    assert response.status_code == 200
    assert response.json()["installed"] is True
    assert gate.calls == []


def test_a_changed_credential_file_is_rechecked_at_once_even_inside_the_refresh_interval(gate, tmp_path):
    """로그인 · 로그아웃 · CLI 의 토큰 갱신은 자격 파일을 바꾼다 - 방금 뒤 계산을 했어도(간격 안) 다시 재고, 그동안 화면은 마지막 답을 그대로 보인다(D864)."""
    gate.release.set()
    assert _screen(wait=WAIT)["logged_in"] is True
    _join()
    (tmp_path / "claude-config" / ".credentials.json").write_text('{"synthetic": "x"}', encoding="utf-8")
    gate.release.clear()
    s = _screen(wait=0)
    assert s["logged_in"] is True and "checking" not in s and s["rechecking"] is True
    gate.logged = False
    gate.release.set()
    _join()
    s = _screen()
    assert s["logged_in"] is False and "rechecking" not in s
    assert len(gate.calls) == 2


def test_the_sign_in_check_still_measures_in_place(gate, monkeypatch):
    """`?fresh=1`(로그인 창)은 화면 읽기를 지나지 않는다 - 그 자리에서 공식 상태를 다시 잰다(호출자 스레드가 명령을 띄운다)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    gate.release.set()
    app = FastAPI()
    app.include_router(roster_api.router, prefix="/api")
    with TestClient(app) as client:
        got = client.get(f"/api/registry/roster/{AGENT}/status", params={"fresh": "1"}).json()
    assert got["logged_in"] is True
    assert gate.calls and not gate.calls[0].startswith("nabla-status:")
    assert not [t for t in threading.enumerate() if t.name.startswith("nabla-status:")]
