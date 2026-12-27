"""이 PC 가 바쁘면 서버가 새 일을 거절하고, 보는 사람 없이 일이 끝난 터미널은 닫힌다(D568).

고정 상한(run 8 · 연결당 터미널 8)을 걷고 부하 하나로 문을 연다. 문은 서버 수명 동안 도는 표본기의 최신 값만 읽는다 — 시험은 그 값을 직접 심는다
(`conftest` 가 시험마다 표본기를 끄고 "모른다" 로 둔다). 사람 · handoff 의 에이전트 터미널은 뷰어가 유예만큼 없고 턴 중이 아니며 화면이 그만큼 조용하면
주기 회수가 닫고, 턴 끝 훅이 오면 그 자리에서 닫는다.
"""
from __future__ import annotations

import sys
import time

import pytest
from starlette.testclient import TestClient

from backend import run_manager, system_load
from backend.main import create_app
from backend.terminal import registry as live_registry
from backend.terminal import session as term

from _session_cleanup_helpers import memory_terminal, terminal_registry  # noqa: F401 - 시험마다 새 대장(회수가 다른 시험의 세션을 거두지 않게)

BUSY = {"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None, "measured_at": "2030-01-01T00:00:00Z",
        "memory": {"total_gb": 62.0, "available_gb": 2.1, "used_percent": 96.6}, "cpu": {"logical": 16, "used_percent": 30.0}}
CALM = {**BUSY, "state": "normal", "can_start": 8, "limited_by": [], "memory": {"total_gb": 62.0, "available_gb": 30.0, "used_percent": 51.6}}
ARGV = [sys.executable, "-c", "import time; time.sleep(30)"]


def _reading(monkeypatch, doc):
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: None if doc is None else dict(doc))


# ── 판정 ────────────────────────────────────────────────────────────────
def test_the_gate_refuses_only_when_nothing_more_fits(monkeypatch):
    _reading(monkeypatch, BUSY)
    assert system_load.refusal() == BUSY
    _reading(monkeypatch, {**BUSY, "state": "warning", "can_start": 1})
    assert system_load.refusal() is None
    _reading(monkeypatch, CALM)
    assert system_load.refusal() is None


def test_an_unmeasured_computer_is_not_refused(monkeypatch):
    _reading(monkeypatch, None)
    assert system_load.refusal() is None
    _reading(monkeypatch, {"state": "unknown", "can_start": None, "limited_by": []})
    assert system_load.refusal() is None


@pytest.mark.parametrize("value", ["off", "0", "false", "NO"])
def test_the_emergency_switch_opens_the_gate(monkeypatch, value):
    _reading(monkeypatch, BUSY)
    monkeypatch.setenv(system_load.GATE_ENV, value)
    assert system_load.refusal() is None


def test_the_refusal_says_what_is_short_what_is_left_and_what_it_takes():
    cpu, small = {"logical": 16, "used_percent": 97.0}, {"total_gb": 7.8, "available_gb": 0.9, "used_percent": 88.5}
    assert system_load.busy_message(BUSY) == ("This computer has 2.1 GB of memory free, and an agent needs 5 GB. "
                                              "Close something or wait for running work to finish, then try again.")        # CPU 는 막지 않은 까닭이라 싣지 않는다
    memory = "This computer has 0.9 GB of memory free, and an agent needs 1.3 GB."
    assert system_load.why_busy({**BUSY, "memory": small}) == memory
    assert system_load.why_busy({**CALM, "cpu": cpu}) == "This computer's CPU is at 97%, and an agent needs it under 92%."
    assert system_load.why_busy({**BUSY, "memory": small, "cpu": cpu}) == f"{memory} Its CPU is at 97%, and an agent needs it under 92%."


@pytest.mark.parametrize("doc", [
    {**BUSY, "memory": {"total_gb": 255.8, "available_gb": 10.4, "used_percent": 95.9}},
    {**CALM, "cpu": {"logical": 16, "used_percent": 100.0}},
])
def test_the_first_sentence_fits_the_line_a_person_reads(doc):
    """실행 창은 한 줄에 100자까지만 서버의 문장을 싣고(`errorText.js`), 넘으면 `too many requests` 로 바꾼다 - 앞에 무엇을 못 했는지가 붙은 길이로 잰다."""
    first = system_load.busy_message(doc).split(". ")[0]
    assert len(f"Couldn't start this routine — {first}") <= 100


def test_a_reading_on_the_line_never_says_that_enough_is_free():
    """잰 값은 0.1 단위로 맞춘 것이라, 문턱에 걸친 때에는 남은 것이 있어야 하는 것보다 커 보일 수 있다."""
    said = system_load.why_busy({**BUSY, "memory": {"total_gb": 61.7, "available_gb": 5.0, "used_percent": 92.0}})
    assert said == "This computer has 5 GB of memory free, and an agent needs 5.1 GB."


# ── 표본기 ──────────────────────────────────────────────────────────────
def test_the_sampler_averages_the_last_ten_seconds_of_cpu(monkeypatch):
    sampler = system_load.Sampler()
    monkeypatch.setattr(sampler, "latest", system_load.Sampler.latest.__get__(sampler))
    busy_steps = iter([0, 100, 100, 0, 0, 0, 100])           # 각 사이의 바쁜 비율(%) — 앞 표본과의 차로 잰다
    idle, total = [0], [0]

    def times():
        idle[0] += 100 - next(busy_steps, 0)
        total[0] += 100
        return idle[0], total[0]

    monkeypatch.setattr(system_load, "_cpu_times", times)
    monkeypatch.setattr(system_load, "_memory", lambda: {"total_gb": 62.0, "available_gb": 30.0, "used_percent": 51.6})
    monkeypatch.setattr(system_load, "_gpus", lambda: None)
    sampler.tick()
    assert sampler.latest()["cpu"] is None, "첫 표본은 비교할 앞 표본이 없다"
    for _ in range(6):
        sampler.tick()
    assert sampler.latest()["cpu"]["used_percent"] == 40.0       # 마지막 다섯(100 · 0 · 0 · 0 · 100)의 평균


def test_low_priority_work_is_measured_only_while_the_computer_is_busy(monkeypatch):
    """이 PC 의 모든 프로세스를 묻는 일이라 한가할 때는 하지 않는다. 그 몫은 판정에서만 빠지고 보이는 CPU 는 그대로다."""
    steps, clock, asked = iter([10, 10, 10, 100, 100, 100, 100, 100, 100]), {"idle": 0, "total": 0, "low": 0}, []

    def times():
        clock["idle"] += 100 - next(steps)
        clock["total"] += 100
        return clock["idle"], clock["total"]

    def low_times():
        asked.append(1)
        clock["low"] += 90
        return {"backup": (True, clock["low"])}
    monkeypatch.setattr(system_load, "_cpu_times", times)
    monkeypatch.setattr(system_load, "_low_times", low_times)
    monkeypatch.setattr(system_load, "_memory", lambda: CALM["memory"])
    sampler = system_load.Sampler()
    monkeypatch.setattr(sampler, "latest", system_load.Sampler.latest.__get__(sampler))
    for _ in range(4):
        sampler.tick()
    assert asked == [] and sampler.latest()["cpu"]["low_priority_percent"] is None
    for _ in range(5):
        sampler.tick()
    doc = sampler.latest()
    assert len(asked) == 5 and (doc["cpu"]["used_percent"], doc["cpu"]["low_priority_percent"]) == (100.0, 72.0)       # 처음 묻는 표본은 견줄 앞의 값이 없어 0 으로 센다
    assert (doc["state"], doc["limited_by"]) == ("normal", []) and doc["can_start"] > 1


def test_the_sampler_never_starts_the_graphics_card_tool(monkeypatch):
    """표본기는 앱이 켜져 있는 내내 돈다(D789) - 부를 때마다 프로세스 하나를 띄우고 노트북의 그래픽카드를 깨우는 `nvidia-smi` 는 누가 부하를 물을 때만 부른다."""
    asked = []
    monkeypatch.setattr(system_load, "_query_gpus", lambda: asked.append(1) or [{"name": "Card", "used_percent": 99.0, "memory_used_percent": 10.0}])
    monkeypatch.setattr(system_load, "_cpu_times", lambda: None)
    monkeypatch.setattr(system_load, "_memory", lambda: CALM["memory"])
    sampler = system_load.Sampler()
    monkeypatch.setattr(sampler, "latest", system_load.Sampler.latest.__get__(sampler))
    monkeypatch.setattr(system_load, "sampler", sampler)
    for _ in range(3):
        sampler.tick()
    assert system_load.refusal() is None and asked == [], "문은 GPU 없이 판정한다"
    doc = system_load.current()
    assert asked == [1] and doc["gpus"][0]["used_percent"] == 99.0
    assert (doc["state"], doc["can_start"], doc["limited_by"]) == ("critical", 1, ["gpu"]), "물은 쪽은 GPU 까지 본 판정을 받는다"
    assert doc["memory"] == CALM["memory"] and doc["measured_at"] == sampler.latest()["measured_at"]


def test_a_stale_reading_counts_as_unknown(monkeypatch):
    sampler = system_load.Sampler()
    monkeypatch.setattr(system_load, "_cpu_times", lambda: None)
    monkeypatch.setattr(system_load, "_memory", lambda: CALM["memory"])
    monkeypatch.setattr(system_load, "_gpus", lambda: None)
    clock = [1000.0]
    monkeypatch.setattr(system_load.time, "monotonic", lambda: clock[0])
    sampler.tick()
    assert system_load.Sampler.latest(sampler)["state"] == "normal"
    clock[0] += system_load.FRESH_S + 1
    assert system_load.Sampler.latest(sampler) is None


def test_the_sampler_thread_starts_once_and_stops(monkeypatch):
    monkeypatch.setattr(system_load, "SAMPLE_INTERVAL_S", 0.05)
    monkeypatch.setattr(system_load, "_gpus", lambda: None)
    sampler = system_load.Sampler()
    _start(sampler)
    first = sampler._thread
    _start(sampler)
    assert sampler._thread is first, "두 번 불러도 스레드는 하나다"
    deadline = time.monotonic() + 5
    while system_load.Sampler.latest(sampler) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert system_load.Sampler.latest(sampler) is not None
    sampler.stop()
    assert first is not None and not first.is_alive()


def _start(sampler):
    """conftest 가 `Sampler.start` 를 막아 두므로 원래 몸을 직접 부른다."""
    import threading

    if sampler._thread is not None and sampler._thread.is_alive():
        return
    sampler._stop.clear()
    sampler._thread = threading.Thread(target=sampler._loop, daemon=True)
    sampler._thread.start()


# ── run 의 문: 고정 상한 대신 부하 ─────────────────────────────────────────
def test_runs_have_no_fixed_cap(monkeypatch):
    _reading(monkeypatch, CALM)
    manager = create_app().state.manager
    held = [manager.reserve(None) for _ in range(20)]               # 옛 상한 8 을 넘는다
    for r in held:
        r.release()
    assert manager._reserved == 0


def test_a_busy_computer_refuses_a_new_run(monkeypatch):
    _reading(monkeypatch, BUSY)
    manager = create_app().state.manager
    with pytest.raises(run_manager.TooManyRuns, match="an agent needs"):
        manager.reserve(None)
    assert manager._reserved == 0 and not manager._active_ws, "거절은 자리도 작업 공간도 남기지 않는다"


def test_a_run_that_sizes_itself_is_not_refused(monkeypatch):
    """스웜은 이 PC 의 사정을 재어 몇이 돌지 스스로 정한다(D850) — 문이 막으면 사람이 몇 시간씩 Start 를 다시 눌러야 했다."""
    _reading(monkeypatch, BUSY)
    manager = create_app().state.manager
    held = manager.reserve(None, paced=True)
    assert manager._reserved == 1
    held.release()


# ── 터미널의 문 ──────────────────────────────────────────────────────────
@pytest.fixture
def opened():
    made = []
    yield made
    for s in made:
        live_registry.close(s.id)


def test_a_busy_computer_refuses_a_new_terminal(monkeypatch, tmp_path):
    _reading(monkeypatch, BUSY)
    with pytest.raises(term.SystemBusy, match="an agent needs"):
        term.open_session(ARGV, cwd=tmp_path)
    assert live_registry.list() == []


@pytest.mark.parametrize("kind", ["login", "run", "setup"])
def test_sign_in_setup_and_running_teams_still_open(monkeypatch, tmp_path, opened, kind):
    """로그인 · 설치 창은 사람이 고치는 길이고, 이미 시작한 run 의 노드는 run 의 문을 지났다 — 바쁜 PC 에서도 연다."""
    _reading(monkeypatch, BUSY)
    extra = {"login": {"login": "codex"}, "run": {"run_id": "r1", "node_id": "n"}, "setup": {"load_exempt": True}}[kind]
    opened.append(term.open_session(ARGV, cwd=tmp_path, **extra))


def test_the_terminal_route_refuses_with_429(monkeypatch):
    _reading(monkeypatch, BUSY)
    reply = TestClient(create_app()).post("/api/terminals", json={"shell": True})
    assert reply.status_code == 429 and "an agent needs" in reply.json()["detail"]


def test_status_matches_the_gate_when_the_switch_is_off(monkeypatch):
    """보고하는 거절 여부는 시작 문과 같은 판정이다(리뷰 1회차 P2) — 스위치를 끄면 값이 critical 이어도 거절하지 않는다고 말한다."""
    _reading(monkeypatch, BUSY)
    monkeypatch.setattr(system_load, "current", lambda: dict(BUSY))
    client = TestClient(create_app())
    assert client.get("/api/system/load").json()["nabla"]["refuses_new_work"] is True
    monkeypatch.setenv(system_load.GATE_ENV, "off")
    assert client.get("/api/system/load").json()["nabla"]["refuses_new_work"] is False


# ── 사람 · handoff 가 여는 터미널의 턴 훅 ────────────────────────────────────
@pytest.fixture
def launched(monkeypatch):
    """`launch_terminal` 이 띄우려던 argv 와 id — 실제 CLI 는 띄우지 않는다."""
    from backend.terminal import api as terminal_api

    seen = {}

    def capture(argv, **kw):
        seen.update(argv=list(argv), session_id=kw.get("session_id"))
        raise term.SessionError("captured")

    monkeypatch.setattr(term, "open_session", capture)
    monkeypatch.setattr(terminal_api, "hook_base", lambda: "http://127.0.0.1:8123")
    return seen


@pytest.mark.parametrize("command,flag", [("claude", "--settings"), ("codex", "notify=")])
def test_a_launched_agent_terminal_carries_turn_hooks_for_its_own_id(monkeypatch, launched, command, flag):
    """러너만 턴 훅을 심던 것을(리뷰 1회차 P1) 사람 · handoff 가 여는 터미널도 심는다 — 턴이 끝났다는 신호가 와야 일이 끝난 뒤에 닫는다."""
    from backend import harness_catalog

    row = {"id": f"fixture-{command}", "name": command, "command": command, "launch": [command], "inject": "argv"}
    monkeypatch.setattr(harness_catalog, "get", lambda hid: dict(row) if hid == row["id"] else None)
    reply = TestClient(create_app()).post("/api/terminals", json={"harness_id": row["id"], "prompt": "Review the code"})
    assert reply.status_code == 400 and launched["session_id"]
    joined = " ".join(launched["argv"])
    assert flag in joined and launched["session_id"] in joined and "8123" in joined


def test_a_harness_without_hooks_still_launches_without_them(monkeypatch, launched):
    from backend import harness_catalog

    row = {"id": "fixture-grok", "name": "grok", "command": "grok", "launch": ["grok"], "inject": "argv"}
    monkeypatch.setattr(harness_catalog, "get", lambda hid: dict(row) if hid == row["id"] else None)
    TestClient(create_app()).post("/api/terminals", json={"harness_id": row["id"]})
    assert launched["argv"][0] == "grok" and "--settings" not in launched["argv"] and launched["session_id"]


# ── 보는 사람 없이 일이 끝난 터미널(D568) ─────────────────────────────────
GRACE = 30.0


def _left(s, *, viewer_ago, output_ago, now=1_000_000.0):
    """마지막 뷰어가 떠난 때와 마지막 출력이 온 때를 `now` 앞으로 둔다."""
    s.detached_at, s.last_output_at = now - viewer_ago, now - output_ago
    return now


@pytest.mark.parametrize("kw,closed", [
    ({}, True),                                        # 사람 · handoff 가 연 에이전트 TUI
    ({"keep_background": True}, False),                # 사람의 셸 · 연결의 셸 · 설치 창 - 그 안의 일은 그 사람 것이다
    ({"run_id": "r1", "node_id": "n"}, False),         # 러너가 닫는다
    ({"login": "codex"}, False),                       # 로그인은 `reap_login` 의 규칙이다(D474)
])
def test_the_sweep_closes_only_agent_terminals_a_person_or_handoff_opened(tmp_path, terminal_registry, kw, closed):
    s = memory_terminal(tmp_path, terminal_registry, **kw)
    now = _left(s, viewer_ago=GRACE + 1, output_ago=GRACE + 1)
    assert terminal_registry.reap_unwatched(GRACE, now=now) == int(closed)
    assert (terminal_registry.get(s.id) is None) is closed
    assert s.close_reason == ("finished" if closed else None)


@pytest.mark.parametrize("viewer_ago,output_ago,turn,closed", [
    (GRACE + 1, GRACE + 1, None, True),                # 쉬는 중에 브라우저를 잃었다 · 턴 훅 없는 TUI 가 일을 마치고 조용하다
    (GRACE + 1, GRACE + 1, "waiting", True),           # 턴이 끝난 뒤 브라우저를 잃었다
    (GRACE - 5, GRACE + 1, None, False),               # 뷰어가 방금 떨어졌다 - 새로 고친 화면이 다시 붙을 틈이다
    (GRACE + 1, 3, None, False),                       # 아직 그린다(스피너 · 출력) - 일하는 중으로 본다
    (GRACE + 1, 3, "waiting", False),                  # codex 의 훅은 턴 끝만 알린다 - `waiting` 이어도 화면이 움직이면 다음 턴이다
    (GRACE + 1, GRACE + 1, "working", False),          # claude 의 훅이 턴 중이라고 했다 - 승인 대화상자에서 사람을 기다릴 수 있다
])
def test_finished_means_still_and_unwatched_for_the_grace(tmp_path, terminal_registry, viewer_ago, output_ago, turn, closed):
    s = memory_terminal(tmp_path, terminal_registry)
    s.turn = turn
    now = _left(s, viewer_ago=viewer_ago, output_ago=output_ago)
    assert terminal_registry.reap_unwatched(GRACE, now=now) == int(closed)
    assert (terminal_registry.get(s.id) is None) is closed


def test_a_watched_terminal_is_kept_and_the_grace_starts_when_the_last_viewer_leaves(tmp_path, terminal_registry):
    s = memory_terminal(tmp_path, terminal_registry)
    q = s.subscribe()
    now = _left(s, viewer_ago=10 * GRACE, output_ago=10 * GRACE)
    assert terminal_registry.reap_unwatched(GRACE, now=now) == 0, "보는 사람이 있으면 얼마나 오래 조용해도 닫지 않는다"
    s.unsubscribe(q)
    left = s.detached_at
    assert abs(time.time() - left) < 5
    assert terminal_registry.reap_unwatched(GRACE, now=left + GRACE - 1) == 0
    assert terminal_registry.reap_unwatched(GRACE, now=left + GRACE + 1) == 1


def _turn(client, s, body):
    return client.post(f"/api/terminals/{s.id}/turn", headers={"x-nabla-hook-key": s.hook_key}, json=body)


@pytest.mark.parametrize("viewer_ago,closed", [(GRACE + 1, True), (GRACE - 5, False)])
def test_a_turn_end_closes_an_unwatched_terminal_at_once(tmp_path, terminal_registry, monkeypatch, viewer_ago, closed):
    """턴 끝 훅은 빠른 길이다 - 방금 답을 그려 화면이 조용하지 않아도 훅이 끝을 말한다. 뷰어가 방금 떨어졌으면 회수가 유예 뒤에 거둔다."""
    from backend.terminal import api as terminal_api

    monkeypatch.setattr(terminal_api, "finished_grace", lambda: GRACE)
    s = memory_terminal(tmp_path, terminal_registry)
    s.detached_at, s.last_output_at = time.time() - viewer_ago, time.time()
    client = TestClient(create_app())                  # 앱 수명(lifespan) 없이 - 회수 루프 · 종료 정리가 판정을 가리지 않게
    assert _turn(client, s, {"state": "start"}).json()["turn"] == "working" and terminal_registry.get(s.id) is s
    reply = _turn(client, s, {"state": "stop"})
    assert reply.status_code == 200 and reply.json()["turn"] == "waiting"
    assert (terminal_registry.get(s.id) is None) is closed


def test_a_sign_in_terminal_keeps_its_own_rules(tmp_path, terminal_registry):
    """로그인 세션은 이 길로 닫지 않는다 - 보는 사람 없는 로그인은 `reap_login` 이 거둔다(D474)."""
    s = memory_terminal(tmp_path, terminal_registry, login="codex")
    _left(s, viewer_ago=GRACE + 1, output_ago=GRACE + 1, now=time.time())
    s.turn = "waiting"
    assert terminal_registry.close_if_finished(s.id, grace=GRACE, turn_ended=True) is False and s.alive


async def test_the_reaper_sweeps_with_the_grace_setting(monkeypatch):
    import asyncio

    from backend.terminal import api as terminal_api

    seen = []
    monkeypatch.setattr(terminal_api, "TERMINAL_REAP_INTERVAL", 0.01)
    monkeypatch.setattr(terminal_api, "finished_grace", lambda: 12)
    monkeypatch.setattr(live_registry, "reap_unwatched", lambda grace: seen.append(grace) or 0)
    task = asyncio.create_task(terminal_api._terminal_reaper())
    try:
        for _ in range(200):
            if seen:
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
    assert seen and seen[0] == 12
