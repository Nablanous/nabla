"""인증 프로브는 이벤트 루프 스레드에서 서브프로세스를 띄우지 않는다 (A-12, 2026-09-25 감사).

async 경로(`create_run` 의 `model_id` 해석·노드 채팅의 엔트리 조회)가 `storage.list_models()` → `enrich_models`
→ `_check_cli` → 이 프로브에 닿는다. 캐시(300초)가 식으면 `agy models`(약 4초, 상한 10초)가 루프를 막아 다른
run 의 스트림·정지 API 가 그동안 굶었다. 루프 스레드에서는 캐시를 그대로 내고(없으면 None — "모른다") 재측정은
데몬 스레드가 한다. 동기 경로(스레드풀의 라우트)는 종전대로 그 자리에서 묻는다.

**시간 문턱이 아니라 조건으로 순서를 정한다(2026-09-27).** 예전 판은 0.3초짜리 가짜 프로브를 0.6초 고정 대기로 보거나
"0.2초 안에 돌아왔나" 로 비차단을 쟀다 — 기계가 바쁘면 재측정 스레드가 끝나기 전에 단언이 돌아 **재지 못한 채 통과**했고
(세대 검사를 지워도 초록), 반대로 스레드 기동이 늦으면 멀쩡한 코드가 빨개졌다. 지금은 가짜 프로브를 문(`_Gate`)으로 붙잡는다:
"시작했다" 를 확인하고, 테스트가 문을 연 뒤, 재측정 스레드가 **끝날 때까지** 기다리고 나서 캐시를 본다. `WAIT` 는 문턱이 아니라
고장 났을 때 멈추지 않게 하는 상한이다 — 정상 경로는 그 시간을 쓰지 않는다.
"""
from __future__ import annotations

import subprocess
import threading
import time

import pytest

from backend import availability as av

ENTRY = {"id": "agy-probe", "auth_probe": {"command": ["agy", "models"],
                                           "unauthenticated_marker": "not logged into Antigravity"}}
THREAD = "nabla-auth-probe:agy-probe"      # 이 모듈의 재측정 스레드 이름(`_refresh_in_background`) — 다른 테스트의 스레드는 안 센다
WAIT = 10.0        # 조건 대기의 상한(고장 시 멈춤 방지) — 통과 조건이 아니다
_gates: list["_Gate"] = []


@pytest.fixture(autouse=True)
def _open_every_gate():
    """단언이 중간에 실패해도 붙잡힌 스레드를 풀고 끝까지 기다린다 — 다음 테스트가 남은 스레드를 세지 않게."""
    yield
    for g in _gates:
        g.release.set()
    _gates.clear()
    _join_probes()


class _Gate:
    """가짜 `_run_auth_probe` — 시작을 알리고, 문이 열릴 때까지 붙잡혀 있다가, 끝났음을 알린다."""

    def __init__(self, *, rc: int = 0):
        self.rc = rc
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def fake(self, cmd, *, timeout=None):
        self.calls.append(threading.current_thread().name)
        self.started.set()
        self.release.wait(WAIT)
        self.finished.set()
        return subprocess.CompletedProcess(cmd, self.rc, "gemini\tGemini\n", "")


def _install(monkeypatch, *, rc: int = 0) -> _Gate:
    gate = _Gate(rc=rc)
    _gates.append(gate)
    monkeypatch.setattr(av, "_run_auth_probe", gate.fake)
    # 재측정 장부·키 잠금은 테스트마다 새것 — 앞 테스트의 스레드가 남긴 자리를 물려받지 않는다
    monkeypatch.setattr(av, "_bg_probes", {})
    monkeypatch.setattr(av, "_probe_locks", {})
    av.clear_cache()
    return gate


def _probe_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == THREAD]


def _join_probes() -> None:
    """재측정 스레드가 **끝날 때까지** 기다린다 — 그다음에 보는 캐시는 그 스레드가 쓸 것을 다 쓴 뒤의 캐시다."""
    for t in _probe_threads():
        t.join(WAIT)
        assert not t.is_alive(), f"{t.name} did not finish"


async def test_on_the_event_loop_a_cold_cache_answers_unknown_without_blocking(monkeypatch):
    gate = _install(monkeypatch)
    try:
        state = av.auth_probe_state(ENTRY)
        assert state is None                                   # 모른다 — 기다리지 않는다
        # 문은 아직 닫혀 있다 — 위 호출이 프로브를 기다렸다면 None 을 들고 여기 올 수 없었다(끝났거나 멈췄다)
        assert gate.started.wait(WAIT), "the background probe never started"
        assert not gate.finished.is_set()
    finally:
        gate.release.set()
    _join_probes()
    hit = av._probe_cache.get("agy-probe")
    assert hit is not None and hit[1] is True                  # 데몬 스레드가 재서 적었다
    assert gate.calls and all(name.startswith("nabla-auth-probe") for name in gate.calls)
    assert av.auth_probe_state(ENTRY) is True                  # 다음 읽기는 캐시


async def test_on_the_event_loop_a_stale_cache_is_served_while_it_refreshes(monkeypatch):
    gate = _install(monkeypatch)
    # 식은 값 — TTL 을 넘긴 기록 시각을 직접 적는다(기다려서 식히지 않는다)
    av._probe_cache["agy-probe"] = (time.monotonic() - av._AUTH_PROBE_TTL - 1, False, "Auth expired")
    try:
        assert av.auth_probe_state(ENTRY) is False            # 식은 값을 바로 낸다 — 재측정은 아직 붙잡혀 있다
        assert gate.started.wait(WAIT), "the background refresh never started"
    finally:
        gate.release.set()
    _join_probes()
    assert av._probe_cache["agy-probe"][1] is True and len(gate.calls) == 1


async def test_many_loop_reads_start_only_one_background_probe(monkeypatch):
    gate = _install(monkeypatch)
    try:
        for _ in range(20):
            av.auth_probe_state(ENTRY)
        assert gate.started.wait(WAIT)
        # 첫 재측정이 문에 붙잡혀 있는 동안 센다 — 스레드는 `start()` 가 돌아오면 이미 살아 있고, 문이 닫혀 있으니 끝날 수도 없다.
        # (프로브 호출 수만 세면 못 잡는다: 스레드를 읽기마다 띄워도 뒤엣것들은 키 잠금 뒤에서 방금 잰 캐시를 보고 그냥 끝난다.)
        assert len(_probe_threads()) == 1
    finally:
        gate.release.set()
    _join_probes()
    assert len(gate.calls) == 1


def test_off_the_loop_the_probe_still_answers_in_place(monkeypatch):
    """스레드풀의 동기 라우트(로그인 흐름의 `fresh` 폴링 등)는 종전대로 그 자리에서 잰다."""
    gate = _install(monkeypatch)
    gate.release.set()                                         # 붙잡을 이유가 없다 — 이 스레드가 곧 호출자다
    assert av.auth_probe_state(ENTRY) is True
    assert gate.calls == [threading.current_thread().name]


async def test_clear_cache_is_not_undone_by_a_running_background_probe(monkeypatch):
    """키를 저장하면 캐시를 비운다 — 그 직전에 시작된 재측정이 옛 결과를 되살리면 안 된다."""
    gate = _install(monkeypatch)
    try:
        av.auth_probe_state(ENTRY)                           # 백그라운드 재측정 시작
        assert gate.started.wait(WAIT), "the background probe never started"
        av.clear_cache()                                     # 그 재측정이 도는 중에 비운다
    finally:
        gate.release.set()
    _join_probes()                                           # 끝까지 돌았다 — 쓸 것이 있었다면 이미 썼다
    assert gate.finished.is_set()
    assert av._probe_cache.get("agy-probe") is None


# ── 수명 안의 앞당긴 재측정 · 표시용 낡은 값(D642, PR #558 교차 검토 1차) ─────────────────────────────
def test_off_the_loop_an_expired_value_is_measured_in_place_not_served(monkeypatch):
    """스레드(실행 전 판정이 도는 자리)는 TTL 이 지난 값을 내지 않는다 - dev 와 같다. 낡은 값은 표시용 읽기만 받는다."""
    gate = _install(monkeypatch)
    gate.release.set()
    av._probe_cache["agy-probe"] = (time.monotonic() - av._AUTH_PROBE_TTL - 1, False, "Auth expired")
    assert av.auth_probe_state(ENTRY) is True
    assert gate.calls == [threading.current_thread().name]


def test_a_read_near_the_end_of_the_ttl_answers_in_ttl_and_refreshes_once_ahead(monkeypatch):
    """나이가 `TTL - 앞당김` 을 넘긴 읽기는 수명 안의 값을 바로 내고 데몬 하나가 미리 다시 잰다 - 판정은 수명 안의 값만 받고, 수명이 끝나기 전에 새 값이 선다."""
    gate = _install(monkeypatch)
    av._probe_cache["agy-probe"] = (time.monotonic() - (av._AUTH_PROBE_TTL - av._AUTH_PROBE_REFRESH_AHEAD) - 1, False, "Auth expired")
    try:
        for _ in range(5):
            assert av.auth_probe_state(ENTRY) is False                # 수명 안의 값 - 기다리지 않는다
        assert gate.started.wait(WAIT), "the refresh ahead never started"
        assert len(_probe_threads()) == 1
    finally:
        gate.release.set()
    _join_probes()
    assert gate.calls == [THREAD]
    assert av.auth_probe_state(ENTRY) is True


def test_a_young_value_starts_no_refresh(monkeypatch):
    gate = _install(monkeypatch)
    av._probe_cache["agy-probe"] = (time.monotonic() - 10, True, "")
    assert av.auth_probe_state(ENTRY) is True
    assert not _probe_threads() and gate.calls == []


def test_only_a_display_read_takes_an_expired_value_and_only_up_to_the_max_stale_age(monkeypatch):
    _install(monkeypatch)
    av._probe_cache["agy-probe"] = (time.monotonic() - av._AUTH_PROBE_TTL - 1, False, "Auth expired")
    assert av.cached_auth_probe_state(ENTRY) is None                   # 판정용 캐시 읽기 - 수명이 지났으면 모른다
    assert av.cached_auth_probe_state(ENTRY, stale_ok=True) is False   # 표시용 - 낡은 값
    av._probe_cache["agy-probe"] = (time.monotonic() - av._AUTH_PROBE_MAX_STALE - 1, False, "Auth expired")
    assert av.cached_auth_probe_state(ENTRY, stale_ok=True) is None    # 상한을 넘긴 값은 표시용도 모른다
