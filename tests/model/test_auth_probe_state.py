"""로그인 판정 — `auth_probe` 가 파일보다 먼저다 (S7 agy-status-fix, D110 보완, 2026-09-07).

agy 1.1.27 은 `~/.gemini/antigravity-cli/antigravity-oauth-token` 없이 로그인돼 있다(실측). 파일 추측이
틀리면 CLI 의 말이 남은 근거여야 하고, 못 물어봤을 때는 "안 됐다" 가 아니라 "모른다" 여야 한다.
여기서는 서브프로세스 이음매(`availability._run_auth_probe`)만 갈아끼운다 — 실 CLI 는 절대 안 띄운다
(`tests/conftest.py::_hermetic_auth_probe` 가 기본으로 막고, 이 파일이 케이스마다 다시 연다).
"""
from __future__ import annotations

import contextvars
import subprocess
import threading
import time

import pytest

from backend import availability as av

PROBE = {"command": ["agy", "models"], "unauthenticated_marker": "not logged into Antigravity",
         "reason": "Not logged into Antigravity — open agy once and sign in"}


def _entry(**extra):
    return {"id": "antigravity", "interface": "cli", "command": "agy", "auth_probe": dict(PROBE), **extra}


def _done(rc=0, out="gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n", err="Fetching available models...\n"):
    return subprocess.CompletedProcess(["agy", "models"], rc, out, err)


@pytest.fixture
def probe(monkeypatch):
    """`_run_auth_probe` 를 갈아끼우는 손잡이 — `set(fn)` 으로 케이스마다 바꾼다. 호출 횟수도 센다."""
    calls: list[list[str]] = []
    box = {"fn": lambda cmd, *, timeout=None: _done(out="grok-4\n") if cmd[0] == "grok" else _done()}

    def _fake(cmd, *, timeout=None):
        calls.append(list(cmd))
        return box["fn"](cmd, timeout=timeout)

    monkeypatch.setattr(av, "_run_auth_probe", _fake)
    av.clear_cache()

    class H:
        def set(self, fn):
            box["fn"] = fn
        @property
        def calls(self):
            return calls
    return H()


# ── 판정 ───────────────────────────────────────────────────────────────
def test_a_marker_anywhere_in_stdout_or_stderr_means_not_logged_in(probe):
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="error getting token source: You are not logged into Antigravity.\n"))
    assert av.auth_probe_state(_entry()) is False
    av.clear_cache()
    probe.set(lambda cmd, *, timeout=None: _done(rc=0, out="You are not logged into Antigravity.\n", err=""))
    assert av.auth_probe_state(_entry()) is False, "stdout 에 있어도 잡는다 — 어느 쪽으로 나올지 모른다"


def test_the_marker_is_matched_case_insensitively(probe):
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="NOT LOGGED INTO ANTIGRAVITY\n"))
    assert av.auth_probe_state(_entry()) is False


def test_a_clean_model_list_means_logged_in(probe):
    assert av.auth_probe_state(_entry()) is True


@pytest.mark.parametrize(("command", "marker", "output", "expected"), [
    (["devin", "auth", "status"], "Not logged in", "Not logged in.", False),
    (["devin", "auth", "status"], "Not logged in", "Logged in (via Devin).", True),
    # 로그인 없이 되는 모델도 쓸 수 있는 모델이다. 아무것도 찍지 않으면 쓸 것이 없다는 답이다
    (["opencode", "models"], None, "opencode/big-pickle\r\nlocal/qwen3.5-4b\r\n", True),
    (["opencode", "models"], None, "\n", False),
    (["opencode", "models"], None, "Something it never said before", None),
])
def test_cli_status_text_disambiguates_successful_exit_codes(probe, command, marker, output, expected):
    entry = _entry(auth_probe={"command": command, "unauthenticated_marker": marker})
    probe.set(lambda cmd, *, timeout=None: _done(out=output, err=""))
    assert av.auth_probe_state(entry) is expected


def test_a_probe_that_cannot_run_is_unknown_not_false(probe):
    def boom(cmd, *, timeout=None):
        raise FileNotFoundError("agy")
    probe.set(boom)
    assert av.auth_probe_state(_entry()) is None
    av.clear_cache()

    def slow(cmd, *, timeout=None):
        raise subprocess.TimeoutExpired(cmd, timeout or 10)
    probe.set(slow)
    assert av.auth_probe_state(_entry()) is None


def test_a_nonzero_exit_without_the_marker_is_unknown(probe):
    probe.set(lambda cmd, *, timeout=None: _done(rc=2, out="", err="some other failure\n"))
    assert av.auth_probe_state(_entry()) is None


@pytest.mark.parametrize("output", ["", "Warning: please retry", "Fetching available models..."])
def test_successful_exit_without_authentication_evidence_is_unknown(probe, output):
    probe.set(lambda cmd, *, timeout=None: _done(out=output, err=""))
    assert av.auth_probe_state(_entry()) is None


def test_a_broken_declaration_is_unknown_and_never_runs_anything(probe):
    assert av.auth_probe_state(_entry(auth_probe={"command": "agy models"})) is None
    assert av.auth_probe_state(_entry(auth_probe={"command": ["agy"], "unauthenticated_marker": ""})) is None
    assert av.auth_probe_state({"id": "x"}) is None
    assert probe.calls == []


# ── 캐시·fresh·단일 비행 ────────────────────────────────────────────────
def test_the_probe_result_is_cached_for_the_ttl(probe, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])
    assert av.auth_probe_state(_entry()) is True
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="not logged into Antigravity"))
    clock["t"] += av._AUTH_PROBE_TTL - 1
    assert av.auth_probe_state(_entry()) is True, "TTL 안에서는 다시 재지 않는다"
    clock["t"] += 2
    assert av.auth_probe_state(_entry()) is False, "TTL 이 지나면 다시 잰다"
    assert len(probe.calls) == 2


def test_a_fresh_read_reprobes_after_the_floor_but_not_before(probe, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])
    assert av.auth_probe_state(_entry()) is True
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="not logged into Antigravity"))
    clock["t"] += av._AUTH_PROBE_FRESH_FLOOR - 1
    assert av.auth_probe_state(_entry(), fresh=True) is True, "바닥 안에서는 fresh 도 캐시를 쓴다 — 3초 폴링이 4초 프로브를 쌓지 않게"
    clock["t"] += 2
    assert av.auth_probe_state(_entry(), fresh=True) is False, "바닥을 넘기면 fresh 가 다시 잰다"
    assert len(probe.calls) == 2


def test_post_login_invalidation_clears_shared_and_adopted_answers(probe):
    agy = _entry()
    alias = {**agy, "id": "agy-alias"}
    other = _entry(id="other", auth_probe={"command": ["devin", "auth", "status"], "unauthenticated_marker": "signed out"})
    probe.set(lambda cmd, *, timeout=None: _done(out=PROBE["unauthenticated_marker"]))
    assert av.auth_probe_state(agy) is False
    assert av.auth_probe_state(alias) is False
    assert av.auth_probe_state(other) is None
    assert len(probe.calls) == 2
    av.invalidate_probe_cache("agy", "C:/official/AGY.EXE")
    probe.set(lambda cmd, *, timeout=None: _done())
    assert av.auth_probe_state(alias, fresh=True) is True
    assert av.auth_probe_state(agy, fresh=True) is True
    assert av.auth_probe_state(other, fresh=True) is None
    assert len(probe.calls) == 3


def test_a_probe_started_before_login_cannot_restore_the_signed_out_answer(probe):
    started, finished = threading.Event(), threading.Event()

    def pending(cmd, *, timeout=None):
        started.set()
        assert finished.wait(3)
        return _done(out=PROBE["unauthenticated_marker"])

    probe.set(pending)
    reader = threading.Thread(target=av.auth_probe_state, args=(_entry(),))
    reader.start()
    try:
        assert started.wait(3)
        av.invalidate_probe_cache("agy", "agy")
    finally:
        finished.set()
        reader.join(3)
    assert not reader.is_alive()
    assert av.cached_probe_answer(_entry()) is None
    probe.set(lambda cmd, *, timeout=None: _done())
    assert av.auth_probe_state(_entry(), fresh=True) is True


def test_unknown_results_are_cached_too_so_a_missing_cli_is_not_hammered(probe):
    def boom(cmd, *, timeout=None):
        raise FileNotFoundError("agy")
    probe.set(boom)
    assert av.auth_probe_state(_entry()) is None
    assert av.auth_probe_state(_entry()) is None
    assert len(probe.calls) == 1


def test_an_answer_that_came_too_late_is_asked_again_sooner_and_never_faster_than_the_floor(probe, monkeypatch):
    """바쁜 PC 에서 `agy models` 가 시간을 넘겼다 - 로그인한 사람이 5분 내내 모름으로 보이지 않게 2분 뒤에 다시 묻는다. 못 띄운 CLI 는 그대로 5분이다."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])

    def slow(cmd, *, timeout=None):
        raise subprocess.TimeoutExpired(cmd, timeout or 10)

    probe.set(slow)
    assert av.auth_probe_state(_entry()) is None
    clock["t"] += av._AUTH_PROBE_FRESH_FLOOR - 1
    assert av.auth_probe_state(_entry(), fresh=True) is None and len(probe.calls) == 1
    clock["t"] += av._AUTH_PROBE_LATE_TTL - av._AUTH_PROBE_FRESH_FLOOR
    monkeypatch.setattr(av, "_AUTH_PROBE_REFRESH_AHEAD", 0.0)
    assert av.auth_probe_state(_entry()) is None and len(probe.calls) == 1
    probe.set(lambda cmd, *, timeout=None: _done())
    clock["t"] += 2
    assert av.auth_probe_state(_entry()) is True and len(probe.calls) == 2
    clock["t"] += av._AUTH_PROBE_LATE_TTL + 1
    assert av.auth_probe_state(_entry()) is True and len(probe.calls) == 2      # 제때 온 답은 다시 5분이다


def test_only_a_read_nobody_waits_for_lets_a_slow_cli_take_its_time(probe):
    limits: list[float] = []

    def record(cmd, *, timeout=None):
        limits.append(timeout)
        return _done()

    probe.set(record)
    av.auth_probe_state(_entry())
    av.clear_cache()
    with av.background_reads():
        av.auth_probe_state(_entry())
    assert limits == [av._AUTH_PROBE_TIMEOUT, av._AUTH_PROBE_PATIENT_TIMEOUT]
    assert limits[0] < 20 < limits[1]


def test_a_decision_waits_for_the_slow_check_behind_it_no_longer_than_for_its_own(probe, monkeypatch):
    """뒤의 확인이 답하지 않는 CLI 를 45초까지 쥐고 있어도, 실행 앞의 판정은 제 상한에서 모름으로 끝난다."""
    monkeypatch.setattr(av, "_AUTH_PROBE_TIMEOUT", 0.2)
    started, release = threading.Event(), threading.Event()

    def hung(cmd, *, timeout=None):
        started.set()
        release.wait(30)
        return _done()

    probe.set(hung)
    with av.background_reads():
        behind = threading.Thread(target=contextvars.copy_context().run, args=(av.auth_probe_state, _entry()))
    behind.start()
    try:
        assert started.wait(10)
        assert av.auth_probe_state(_entry()) is None
        assert behind.is_alive() and len(probe.calls) == 1
    finally:
        release.set()
        behind.join(30)
    assert av.auth_probe_state(_entry()) is True and len(probe.calls) == 1      # 뒤의 답이 오면 그것을 쓴다


def test_concurrent_reads_share_one_subprocess(probe):
    def slow(cmd, *, timeout=None):
        time.sleep(0.15)
        return _done()
    probe.set(slow)
    results: list = []

    def read():
        results.append(av.auth_probe_state(_entry()))

    threads = [threading.Thread(target=read) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results == [True] * 6
    assert len(probe.calls) == 1, "같은 키를 동시에 읽어도 서브프로세스는 하나다"


# ── 규칙: 프로브 > 파일 > 모른다 ────────────────────────────────────────
def test_the_probe_wins_over_a_missing_auth_file(probe, tmp_path):
    e = _entry(auth_file=str(tmp_path / "does-not-exist"))
    assert av.login_state(e) is True, "파일 추측이 틀려도 CLI 가 로그인됐다고 하면 True 다"


def test_a_missing_auth_file_still_means_false_when_no_probe_is_declared(probe, tmp_path):
    e = {"id": "claude-code", "auth_file": str(tmp_path / "claude-auth.json")}
    assert av.login_state(e) is False
    (tmp_path / "claude-auth.json").write_text("{}", encoding="utf-8")
    assert av.login_state(e) is True
    assert probe.calls == []


def test_an_unrunnable_probe_falls_back_to_the_auth_file(probe, tmp_path):
    def boom(cmd, *, timeout=None):
        raise FileNotFoundError("grok")
    probe.set(boom)
    auth = tmp_path / "auth.json"
    e = {"id": "grok-cli", "auth_probe": dict(PROBE, command=["grok", "models"]), "auth_file": str(auth)}
    assert av.login_state(e) is False
    av.clear_cache()
    auth.write_text("{}", encoding="utf-8")
    assert av.login_state(e) is True


def test_login_state_without_probing_reads_only_the_cache(probe, tmp_path):
    """Setup 띠(S12)는 프로브를 새로 띄우지 않는다 — 캐시가 차가우면 파일 판정으로, 캐시가 있으면 그 값으로(서브프로세스 0)."""
    e = _entry(auth_file=str(tmp_path / "absent.json"))
    assert av.login_state(e, probe=False) is False and probe.calls == []       # 차가운 캐시 → 파일(없음) → False
    assert av.login_state(e) is True and len(probe.calls) == 1                 # 한 번 재면
    assert av.login_state(e, probe=False) is True and len(probe.calls) == 1    # 캐시만 읽는다 — 다시 안 잰다


def test_nothing_declared_is_unknown(probe):
    assert av.login_state({"id": "hermes"}) is None
    assert probe.calls == []


# ── 옛 진입점 `_auth_probe` 는 얇은 래퍼다 ─────────────────────────────
@pytest.fixture
def cli(monkeypatch):
    from backend import harness_catalog

    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(av, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(av, "_check_cli", av._check_cli.real)


def test_preflight_skips_the_probe_for_an_uninstalled_cli(probe, cli, monkeypatch):
    from backend import harness_catalog

    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: None)
    assert av._check_cli(_entry()) == (False, "CLI not installed")
    assert probe.calls == []


def test_preflight_reports_the_declared_probe_reason(probe, cli):
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="not logged into Antigravity"))
    assert av._check_cli(_entry()) == (False, PROBE["reason"])
    av.clear_cache()
    probe.set(lambda cmd, *, timeout=None: _done())
    assert av._check_cli(_entry()) == (True, "CLI available")


def test_preflight_treats_unknown_as_potentially_available(probe, cli):
    def boom(cmd, *, timeout=None):
        raise FileNotFoundError("agy")
    probe.set(boom)
    assert av._check_cli(_entry()) == (True, "CLI available"), "프로브 실패는 미가용 근거가 아니다"


# ── 같은 명령, 엔트리 둘(D135 — argv 와 ACP) ───────────────────────────
GROK = {"command": ["grok", "models"], "unauthenticated_marker": "not authenticated"}


def test_two_entries_with_the_same_probe_ask_the_cli_once(probe, cli):
    """`grok-cli` 와 `grok-acp` 는 같은 CLI 다 — 엔트리마다 물으면 캐시가 빈 직후의 모델 목록이 그만큼 느려진다."""
    argv = {"id": "grok-cli", "command": "grok", "auth_probe": dict(GROK, reason="Auth expired — run `grok login`")}
    acp = {"id": "grok-acp", "command": "grok", "auth_probe": dict(GROK, reason="Log in to grok first")}
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="You are not authenticated"))
    assert av.auth_probe_state(argv) is False and av.auth_probe_state(acp) is False
    assert probe.calls == [["grok", "models"]], "두 번째 엔트리는 첫 엔트리가 잰 것을 읽는다"
    # 사유는 엔트리마다 자기 선언의 것이다
    assert av._check_cli(argv) == (False, "Auth expired — run `grok login`")
    assert av._check_cli(acp) == (False, "Log in to grok first")
    assert av.cached_auth_probe_state(acp) is False and len(probe.calls) == 1


def test_a_shared_result_keeps_its_age(probe, monkeypatch):
    """가져다 쓴 결과의 나이는 잰 때부터다 — 엔트리를 번갈아 읽는다고 TTL 이 늘지 않는다. 앞당긴 재측정(D642)은 끄고 수명만 본다 — 앞당김의 간격은
    `test_auth_probe_refresh_spacing.py` 가 잠근다(이 시험은 TTL 1초 전의 읽기라 앞당김이 켜져 있으면 데몬이 한 번 더 잰다)."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(av, "_AUTH_PROBE_REFRESH_AHEAD", 0.0)
    argv, acp = {"id": "grok-cli", "auth_probe": dict(GROK)}, {"id": "grok-acp", "auth_probe": dict(GROK)}
    assert av.auth_probe_state(argv) is True
    clock["t"] += av._AUTH_PROBE_TTL - 1
    assert av.auth_probe_state(acp) is True and len(probe.calls) == 1
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="not authenticated"))
    clock["t"] += 2
    assert av.auth_probe_state(acp) is False, "처음 잰 때부터 TTL 이 지났다 — 다시 잰다"
    assert av.auth_probe_state(argv) is False and len(probe.calls) == 2, "새 결과도 나눠 쓴다"


def test_a_fresh_read_does_not_reuse_an_old_shared_result(probe, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(av.time, "monotonic", lambda: clock["t"])
    argv, acp = {"id": "grok-cli", "auth_probe": dict(GROK)}, {"id": "grok-acp", "auth_probe": dict(GROK)}
    assert av.auth_probe_state(argv) is True
    clock["t"] += av._AUTH_PROBE_FRESH_FLOOR + 1
    probe.set(lambda cmd, *, timeout=None: _done(rc=1, out="", err="not authenticated"))
    assert av.auth_probe_state(acp, fresh=True) is False and len(probe.calls) == 2, "로그인 폴링은 바닥을 넘긴 결과를 다시 잰다"
    assert av.cached_auth_probe_state(argv) is True, "읽기만 하는 쪽은 자기 캐시를 본다(TTL 안)"


def test_a_different_command_or_marker_is_not_shared(probe):
    a = {"id": "one", "auth_probe": dict(GROK)}
    b = {"id": "two", "auth_probe": dict(GROK, command=["grok", "whoami"])}
    c = {"id": "three", "auth_probe": dict(GROK, unauthenticated_marker="signed out")}
    assert [av.auth_probe_state(e) for e in (a, b, c)] == [True, None, True]
    assert len(probe.calls) == 3, "표지가 다르면 같은 출력도 다르게 읽는다 — 나눠 쓰지 않는다"


def test_clearing_the_cache_clears_the_shared_result_too(probe):
    argv, acp = {"id": "grok-cli", "auth_probe": dict(GROK)}, {"id": "grok-acp", "auth_probe": dict(GROK)}
    assert av.auth_probe_state(argv) is True
    av.clear_cache()
    assert av.cached_auth_probe_state(acp) is None
    assert av.auth_probe_state(acp) is True and len(probe.calls) == 2


def test_a_merged_roster_entry_without_an_id_is_keyed_by_its_command(probe):
    """카탈로그 없는 에이전트의 병합본은 `id` 가 없다 — 빈 문자열 키를 나눠 갖지 않는다."""
    a = {"auth_probe": dict(PROBE, command=["agy", "models"])}
    b = {"auth_probe": dict(PROBE, command=["antigravity", "models"])}
    probe.set(lambda cmd, *, timeout=None: _done() if cmd[0] == "agy" else _done(rc=1, err="not logged into Antigravity"))
    assert av.auth_probe_state(a) is True
    assert av.auth_probe_state(b) is False
