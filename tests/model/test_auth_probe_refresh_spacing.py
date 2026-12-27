"""앞당긴 재측정의 간격(D642, PR #558 교차 검토 2차 P2) - 명령을 나눠 쓰는 항목이 여럿이어도 그 명령은 하나의 간격으로 잰다.

가짜 시계(`availability.time.monotonic`)와 가짜 프로브(`availability._run_auth_probe`)로 한 시간을 흘린다. 실제 CLI 는 띄우지 않는다. 뒤 재측정 스레드는
읽을 때마다 끝날 때까지 기다린다(시간 문턱이 아니라 스레드 끝으로 순서를 정한다).
- 같은 명령을 나눠 쓰는 항목 2 · 3 개가 엇갈려 읽혀도 호출 수는 항목 하나일 때와 같다(검토자 재현: 2개에서 첫 한 시간 29회, dev 12회).
- 판정용 읽기가 없을 때(뒤 작업의 읽기 `background_reads` 만 - 기동 예열 · 화면의 뒤 계산)는 앞당기지 않는다 - dev 와 같은 수다.
"""
from __future__ import annotations

import subprocess
import threading

import pytest

from backend import availability as av

GROK = {"command": ["grok", "models"], "unauthenticated_marker": "not authenticated", "reason": "Auth expired"}


@pytest.fixture
def world(monkeypatch):
    clock = {"t": 10_000.0}
    calls: list[float] = []

    def probe(cmd, *, timeout=None):
        calls.append(clock["t"])
        return subprocess.CompletedProcess(cmd, 0, "grok-4\n", "")

    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(av, "_run_auth_probe", probe)
    monkeypatch.setattr(av, "_bg_probes", {})
    monkeypatch.setattr(av, "_probe_locks", {})
    monkeypatch.setattr(av, "_probe_used", {})
    av.clear_cache()
    yield clock, calls
    _join()
    av.clear_cache()


def _join() -> None:
    for t in [t for t in threading.enumerate() if t.name.startswith("nabla-auth-probe:")]:
        t.join(10)
        assert not t.is_alive(), f"{t.name} did not finish"


def _hour(world, entries: int, *, background: bool = False) -> list[float]:
    """한 시간 동안 매분 항목들을 엇갈려 읽는다(분 안에서 고르게 나눠). `background` 면 뒤 작업의 읽기(`av.background_reads`)로만 읽는다."""
    clock, calls = world
    items = [{"id": f"grok-{i}", "auth_probe": dict(GROK)} for i in range(entries)]
    for _ in range(60):
        for item in items:
            clock["t"] += 60.0 / entries
            if background:
                with av.background_reads():
                    av.auth_probe_state(item)
            else:
                av.auth_probe_state(item)
            _join()
    return list(calls)


def test_entries_sharing_a_command_refresh_ahead_on_one_schedule(world):
    """앞당김을 쓰는 동안(판정용 읽기가 있다) 한 명령의 호출 수는 그 명령을 나눠 쓰는 엔트리 수와 무관하다 - 한 시간에 많아야 15회(간격 240초, 첫 측정 포함)."""
    one = len(_hour(world, 1))
    for entries in (2, 3):
        av.clear_cache()
        world[1].clear()
        many = _hour(world, entries)
        assert len(many) == one, f"{entries} entries sharing one command measured {len(many)} times in an hour, one entry {one}"
    assert one == 15, one


def test_measurements_of_one_command_are_spaced_by_the_ttl_minus_the_lead(world):
    stamps = _hour(world, 3)
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert gaps and min(gaps) >= av._AUTH_PROBE_TTL - av._AUTH_PROBE_REFRESH_AHEAD - 1, gaps


def test_without_recent_use_only_the_ttl_triggers_a_measurement(world, monkeypatch):
    """뒤 작업의 읽기(`warm_usage` · 화면의 뒤 계산)만 있을 때는 앞당기지 않는다 - 앞당김을 끈 dev 꼴과 같은 수(한 시간 12회)다."""
    idle = len(_hour(world, 2, background=True))
    av.clear_cache()
    world[1].clear()
    monkeypatch.setattr(av, "_AUTH_PROBE_REFRESH_AHEAD", 0.0)
    plain = len(_hour(world, 2, background=True))
    assert idle == plain == 12, (idle, plain)


def test_an_entry_reads_the_newest_value_of_its_command(world):
    """같은 명령을 다른 엔트리가 더 나중에 쟀으면 그 값을 읽는다 - 자기 열쇠의 옛 값(수명 안이어도)이 아니라(앞당김도 그 나이로 정한다)."""
    clock, calls = world
    a, b = {"id": "grok-a", "auth_probe": dict(GROK)}, {"id": "grok-b", "auth_probe": dict(GROK)}
    assert av.auth_probe_state(a) is True and av.auth_probe_state(b) is True and len(calls) == 1
    clock["t"] += 100.0
    # a 쪽에서 같은 명령을 다시 쟀다 - 이번엔 로그아웃(`_probe_now` 가 적는 두 열쇠를 그대로 적는다)
    av._probe_cache["grok-a"] = (clock["t"], False, "Auth expired")
    av._probe_cache[av._shared_key(GROK["command"], GROK["unauthenticated_marker"])] = (clock["t"], False, "")
    clock["t"] += 5.0
    assert av.auth_probe_state(b) is False, "b must read the newer result of the same command, not its own older one"


def test_one_background_refresh_runs_per_command_while_it_is_measuring(world, monkeypatch):
    """앞당긴 재측정이 도는 동안 같은 명령의 다른 엔트리가 읽어도 뒤 스레드를 하나 더 띄우지 않는다(공유 명령 열쇠마다 하나)."""
    clock, calls = world
    release = threading.Event()
    started = threading.Event()

    def slow(cmd, *, timeout=None):
        calls.append(clock["t"])
        started.set()
        release.wait(10)
        return subprocess.CompletedProcess(cmd, 0, "grok-4\n", "")

    items = [{"id": f"grok-{i}", "auth_probe": dict(GROK)} for i in range(3)]
    av.auth_probe_state(items[0])                                     # 처음 잰다(여기서는 문이 아직 없다)
    monkeypatch.setattr(av, "_run_auth_probe", slow)
    clock["t"] += av._AUTH_PROBE_TTL - av._AUTH_PROBE_REFRESH_AHEAD + 1
    try:
        av.auth_probe_state(items[0])
        assert started.wait(10), "the refresh ahead never started"
        for item in items[1:]:
            av.auth_probe_state(item)
        alive = [t for t in threading.enumerate() if t.name.startswith("nabla-auth-probe:") and t.is_alive()]
        assert len(alive) == 1, [t.name for t in alive]
    finally:
        release.set()
    _join()
    assert len(calls) == 2


def test_the_startup_warm_read_is_a_background_read():
    """기동 예열(`main.warm_usage`)은 모델 목록을 뒤 작업의 읽기로 읽는다 - 직접 `storage.list_models` 를 넘기면 예열 하나가 모든 명령을 "쓰였다" 로 적어
    쉬는 동안에도 앞당긴 재측정이 돈다(한 시간 12 → 15회). 함수 안의 중첩 함수라 소스로 잠근다."""
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[2] / "backend" / "main.py").read_text(encoding="utf-8"))
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    warm, models = funcs["warm_usage"], funcs["_warm_models"]
    assert not any(isinstance(n, ast.Attribute) and n.attr == "list_models" for n in ast.walk(warm)), "warm_usage must read models through _warm_models"
    scoped = [w for w in ast.walk(models) if isinstance(w, ast.With)
              and any(isinstance(i.context_expr, ast.Call) and getattr(i.context_expr.func, "attr", "") == "background_reads" for i in w.items)]
    assert scoped and any(isinstance(n, ast.Attribute) and n.attr == "list_models" for w in scoped for n in ast.walk(w))


def test_a_decision_read_through_the_short_availability_cache_still_counts_as_use(world, monkeypatch):
    """판정용 가용성 읽기(`check_availability`)는 15초 캐시에 가려 프로브까지 안 닿아도 그 명령을 "쓰였다" 로 적는다 - 그 뒤의 예열 읽기가 앞당겨 잰다."""
    clock, calls = world
    entry = {"id": "grok-0", "interface": "cli", "command": "grok", "auth_probe": dict(GROK)}
    monkeypatch.setattr(av, "_check_cli", lambda e: (True, ""))      # 15초 캐시를 채운 판 - 프로브에는 닿지 않는다
    with av.background_reads():
        av.auth_probe_state(entry)                                    # 예열이 처음 잰다
    assert len(calls) == 1 and av._probe_used == {}
    av.check_availability(entry)                                      # 판정용 읽기(프로브에 안 닿는다)
    clock["t"] += av._AUTH_PROBE_TTL - av._AUTH_PROBE_REFRESH_AHEAD + 1
    with av.background_reads():
        assert av.auth_probe_state(entry) is True                     # 수명 안의 값 - 그리고 앞당겨 다시 잰다
    _join()
    assert len(calls) == 2
