"""화면의 상태 읽기가 확인의 처지마다 무엇을 내는가(D642, PR #558 교차 검토 2차 P2) - 모름을 로그아웃으로 단정하지 않는다.

| 처지 | `logged_in` | `checking` |
|---|---|---|
| 공식 상태 - 첫 확인이 도는 중 | null | true |
| 공식 상태 - 확인이 시간 초과 · 오류로 끝났다(답 없음) | null | 없음 |
| 공식 상태 - 답 있음 | 그 답 | 없음 |
| 공식 상태 - 옛 답이 상한(1,800초)을 넘겼고 다시 재기가 실패한다 | null | 없음 |
| 공식 상태 - 옛 답이 상한을 넘겼고 아직 다시 묻지 않았다(잠자기에서 깼다) | 옛 답 | 없음 |
| 공식 상태 - 옛 답이 상한 안(수명은 지남) | 옛 답 | 없음 |
| 선언 프로브 - 첫 확인이 도는 중 | null | true |
| 선언 프로브 - 시간 초과 · 오류(상태 None) | null(파일 물러남 없음) | 없음 |
| 선언 프로브 - 답 있음 | 그 답 | 없음 |
| 공식 상태 · 프로브 없음 - 판정 파일만 | 파일 있음 | 없음 |

준비 점(`readiness`)과 Setup 띠의 로그인 수(`setup_status`)도 같은 답으로 센다. 실제 CLI · 자격은 쓰지 않는다(문으로 붙잡는 가짜 `_run_status` ·
`_run_auth_probe`, 가짜 단조 시계). 나이는 캐시의 기록 시각과 가짜 시계를 옮겨 만든다.
"""
from __future__ import annotations

import json
import subprocess
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend import agent_status, availability, harness_catalog, roster, roster_api, storage
from backend.accounts import identity

WAIT = 10.0
MARKER = "not logged into Antigravity"


class Gate:
    def __init__(self, answer):
        self.answer = answer
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, *args, **kwargs):
        self.started.set()
        self.release.wait(WAIT)
        return self.answer(*args, **kwargs)


def _claude_ok(vendor, exe, folder):
    doc = {"loggedIn": True, "authMethod": "claude.ai", "email": "table@example.test", "subscriptionType": "pro"}
    return subprocess.CompletedProcess([exe], 0, json.dumps(doc), "")


def _timeout(*args, **kwargs):
    raise subprocess.TimeoutExpired(["fake"], 15)


def _agy_out(cmd, *, timeout=None):
    return subprocess.CompletedProcess(cmd, 1, "", f"You are {MARKER}.")


@pytest.fixture
def world(tmp_path, monkeypatch):
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    present = tmp_path / "present-cred"
    present.write_text("x", encoding="utf-8")
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "auth_file": str(tmp_path / "missing" / "cred")},
        # 선언 프로브와 함께 판정 파일이 있다 - 프로브가 답하지 못했을 때 이 파일로 "로그인됨" 이 되면 안 된다
        {"id": "antigravity", "interface": "cli", "command": "agy", "auth_file": str(present),
         "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": MARKER, "reason": "Not logged into Antigravity"}},
        {"id": "kimi", "interface": "cli", "command": "kimi", "auth_file": str(present)},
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
    for agent_id, model in (("claude", "claude-code"), ("agy", "antigravity"), ("kimi", "kimi")):
        roster.save_agent({"id": agent_id, "name": agent_id, "runtime": "cli", "engine": {"model_id": model}, "capabilities": {}, "source": "user"})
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


def _read(agent_id: str, wait: float = WAIT) -> dict:
    return roster_api.screen_status(roster.get_agent(agent_id), wait=wait)


def _row(s: dict) -> tuple:
    return s["logged_in"], s.get("checking", False)


def test_official_first_check_running_reads_unknown_and_checking(world, monkeypatch):
    gate = Gate(_claude_ok)
    world.append(gate)
    monkeypatch.setattr(identity, "_run_status", gate)
    assert _row(_read("claude", wait=0)) == (None, True)


def test_official_check_that_timed_out_reads_unknown_not_signed_out(world, monkeypatch):
    monkeypatch.setattr(identity, "_run_status", _timeout)
    s = _read("claude")
    assert _row(s) == (None, False), "a timed-out official check must not fall back to the missing auth file (false)"
    assert s["readiness"]["source"] != "login", "the readiness dot must not say 'Not signed in' from an unanswered check"


def test_official_answer_is_shown(world, monkeypatch):
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    assert _row(_read("claude")) == (True, False)


def test_official_old_answer_beyond_the_bound_reads_unknown_even_when_the_wall_clock_was_set_back(world, monkeypatch):
    """옛 답의 나이는 단조 시계로 잰다 - 벽시계(시간대)를 한 시간 되돌려도 실제 40분 된 답은 상한(30분)을 넘긴 것이다."""
    clock = {"t": 50_000.0}
    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    assert _read("claude")["logged_in"] is True
    _join()
    real_now = datetime.now()
    clock["t"] += 40 * 60                                    # 40분이 흘렀다
    monkeypatch.setattr(identity, "_run_status", _timeout)   # 다시 재기는 실패한다

    class Rolled(datetime):                                  # 벽시계는 한 시간 되돌아갔다 - checked_at 이 10분 전으로 보인다
        @classmethod
        def now(cls, tz=None):
            return real_now + timedelta(minutes=10)

    monkeypatch.setattr(agent_status, "datetime", Rolled)
    roster_api._status_refresh.clear()
    assert _read("claude")["logged_in"] is None


def test_an_answer_measured_off_screen_keeps_its_real_age_when_the_wall_clock_is_set_back_before_the_screen_sees_it(world, monkeypatch):
    """화면 밖(판정 · 예열)에서 잰 답을 화면이 시계를 되돌린 뒤에야 처음 봐도 나이는 잰 때부터다 - 화면이 언제 처음 봤는지로 어림하지 않는다."""
    clock = {"t": 50_000.0}
    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    assert identity.for_agent(roster.get_agent("claude"))["logged_in"] is True   # 판정 길이 쟀다 - 화면은 아직 안 봤다
    real_now = datetime.now()
    clock["t"] += 40 * 60
    monkeypatch.setattr(identity, "_run_status", _timeout)

    class Rolled(datetime):                                  # 벽시계는 한 시간 되돌아갔다 - checked_at 이 10분 전으로 보인다
        @classmethod
        def now(cls, tz=None):
            return real_now + timedelta(minutes=10)

    monkeypatch.setattr(agent_status, "datetime", Rolled)
    assert _read("claude")["logged_in"] is None


def test_official_age_reads_the_identity_cache_shape(world, monkeypatch):
    """`_official_age` 는 하드 스톱 보호 경로의 캐시(열쇠 → (단조 시각, stamp, 값))를 읽기만 한다 - 그 모양이 바뀌면 여기서 빨갛다(모든 공식 답이 모름이 되기 전에)."""
    clock = {"t": 50_000.0}
    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    value = identity.for_agent(roster.get_agent("claude"))
    clock["t"] += 123.0
    assert agent_status._official_age(value) == pytest.approx(123.0, abs=2.0)
    assert agent_status._official_age({**value, "email": "other@example.test"}) == float("inf")   # 캐시에 없는 답은 수명 지남


def test_official_old_answer_by_the_wall_clock_reads_unknown_even_when_the_monotonic_clock_stood_still(world, monkeypatch):
    """절전에서 깬 뒤처럼 단조 시계가 멈췄다 흐른 플랫폼에서는 벽시계 나이가 더 크다 - 두 나이 가운데 큰 쪽을 써 "오래됐을 수 있다" 쪽으로 틀린다. 깬 뒤의 첫 읽기가
    바로 다시 묻고(D864), 그 물음이 실패하면 그때부터 모름이다."""
    clock = {"t": 50_000.0}
    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    assert _read("claude")["logged_in"] is True
    _join()
    real_now = datetime.now()
    monkeypatch.setattr(identity, "_run_status", _timeout)

    class Slept(datetime):                                   # 벽시계로는 40분이 지났다 - 단조 시계는 그대로다
        @classmethod
        def now(cls, tz=None):
            return real_now + timedelta(minutes=40)

    monkeypatch.setattr(agent_status, "datetime", Slept)
    monkeypatch.setattr(identity, "datetime", Slept)
    roster_api._status_refresh.clear()
    _read("claude")
    _join()
    assert _read("claude")["logged_in"] is None


@pytest.mark.parametrize("signed_in, calls_an_hour", [(True, 12), (False, 20)])
def test_an_open_screen_rechecks_a_signed_out_cli_and_leaves_a_signed_in_one(world, monkeypatch, signed_in, calls_an_hour):
    """화면만 열려 있을 때(판정용 읽기 없음) 화면의 뒤 계산은 뒤 작업의 읽기라 앞당긴 재측정을 걸지 않는다 - 로그인된 CLI 의 선언 프로브는 한 시간 12회다. 로그아웃으로
    들은 답은 처음 10분 동안 화면이 읽을 때마다 다시 재고 그 뒤로는 5분마다다(D864) - 터미널에서 `agy` 로 마친 로그인을 바로 알되, 열어 둔 화면이 밤새 CLI 를 띄우지 않는다."""
    clock = {"t": 50_000.0}
    calls: list[float] = []

    def answer(cmd, *, timeout=None):
        calls.append(clock["t"])
        return subprocess.CompletedProcess(cmd, 0, "gemini-3-pro\tGemini 3 Pro\n", "") if signed_in else _agy_out(cmd)

    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(availability, "_run_auth_probe", answer)
    for _ in range(60):
        clock["t"] += 60.0
        assert _read("agy")["logged_in"] is signed_in
        _join()
    assert len(calls) == calls_an_hour, calls


def test_official_old_answer_inside_the_bound_is_shown(world, monkeypatch):
    clock = {"t": 50_000.0}
    monkeypatch.setattr(roster_api.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", _claude_ok)
    assert _read("claude")["logged_in"] is True
    _join()
    clock["t"] += 20 * 60                                    # 공식 캐시의 수명(600초)은 지났고 상한(1,800초) 안이다
    roster_api._status_refresh.clear()
    slow = Gate(_claude_ok)
    world.append(slow)
    monkeypatch.setattr(identity, "_run_status", slow)
    assert _row(_read("claude", wait=WAIT)) == (True, False)


def test_declared_probe_first_check_running_reads_unknown_and_checking(world, monkeypatch):
    gate = Gate(_agy_out)
    world.append(gate)
    monkeypatch.setattr(availability, "_run_auth_probe", gate)
    assert _row(_read("agy", wait=0)) == (None, True)


def test_declared_probe_that_timed_out_reads_unknown_without_the_file_fallback(world, monkeypatch):
    monkeypatch.setattr(availability, "_run_auth_probe", _timeout)
    s = _read("agy")
    assert _row(s) == (None, False), "a probe that could not answer must not read as signed in because a file exists"


def test_declared_probe_answer_is_shown(world, monkeypatch):
    monkeypatch.setattr(availability, "_run_auth_probe", _agy_out)
    assert _row(_read("agy")) == (False, False)


def test_a_login_file_without_a_verified_identity_is_not_a_connected_account(world):
    status = _read("kimi")
    assert _row(status) == (None, False)
    assert status["snapshot"]["auth"]["status"] == "authenticated"
    assert status["uniqueness_verified"] is False
    assert status["readiness"]["state"] != "ready"


@pytest.mark.parametrize("case", ["asks", "mock", "not-installed"])
def test_official_asks_matches_when_identity_would_run_the_status_command(world, monkeypatch, case):
    """`_official_asks` 는 `identity.status` 가 명령을 띄우기 전에 보는 조건과 같아야 한다 - 참이면 신원 판독이 명령을 띄우고, 거짓이면 안 띄운다
    (거짓인 편은 dev 처럼 옛 규칙이 근거다 - mock 인스턴스의 화면 · 설치 안 된 CLI). 어긋나면 화면이 물을 수 없는 확인을 영영 "모름" 으로 두거나
    답 없는 확인을 파일 추측으로 그린다."""
    ran: list[str] = []
    monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, folder: ran.append(vendor) or _claude_ok(vendor, exe, folder))
    if case == "mock":
        monkeypatch.setenv("NABLA_MOCK", "1")
    if case == "not-installed":
        monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: None)
    doc = roster.get_agent("claude")
    asks = agent_status.official_asks(doc)
    identity.for_agent(doc)
    assert asks is (case == "asks") and bool(ran) is asks, (case, asks, ran)


def test_the_setup_band_counts_the_same_answers(world, monkeypatch):
    """Setup 띠의 로그인 수도 화면과 같은 답으로 센다 - 시간 초과한 확인을 파일 추측으로 "로그인됨" 에 세지 않는다."""
    monkeypatch.setattr(identity, "_run_status", _timeout)
    monkeypatch.setattr(availability, "_run_auth_probe", _timeout)
    for agent_id in ("claude", "agy", "kimi"):
        _read(agent_id)
    _join()
    band = roster_api.setup_status(which=lambda name: None, node_version=lambda: None, git_version=lambda: None, refresh=lambda: None)
    assert band["logins"]["agents"] == ["kimi"]
