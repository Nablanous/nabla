"""제공자 연결의 안정성(D864) - 로그인된 사람을 로그아웃으로 읽지 않는다.

CLI 는 토큰을 갱신할 때마다 자격 파일을 새로 쓰고, 바쁜 PC 의 상태 명령은 수십 초가 걸리며, 망이 끊기면 답을 못 한다. 그 사이의 읽기는 마지막 답을 두고 뒤에서 다시
잰다. 한 편의 늦은 답이 다른 편을 세우지도 끄지도 않는다. 비용 문이 읽는 엄격한 답은 바뀌지 않는다(모름은 종량, D165).

실제 CLI · 자격 · 로그인은 쓰지 않는다 - `identity._run_status` 와 `availability._run_auth_probe` 를 가짜로 바꾸고 계정 폴더는 tmp 다.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from pathlib import Path

import pytest

from backend import agent_status, availability, chat_engines, harness_catalog, roster, roster_api, spend_gate, storage
from backend.accounts import identity

WAIT = 10.0
EMAIL = "steady@example.test"
CLAUDE_ROW = {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True}
AGY_ROW = {"id": "antigravity", "interface": "cli", "command": "agy", "agentic": True,
           "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": "not logged into Antigravity", "reason": "Sign in"}}


class Cli:
    """상태 명령의 가짜 - `say` 가 답이고(`None` 이면 시간 초과), `hold` 가 서 있으면 그 문이 열릴 때까지 답하지 않는다."""

    def __init__(self, say):
        self.say = say
        self.calls: list = []
        self.hold: threading.Event | None = None
        self.started = threading.Event()

    def answer(self, key):
        self.calls.append(key)
        self.started.set()
        if self.hold is not None:
            self.hold.wait(WAIT)
        if self.say is None:
            raise subprocess.TimeoutExpired(["fake"], 15)
        return self.say


def _signed(yes: bool) -> subprocess.CompletedProcess:
    doc = {"loggedIn": yes, "authMethod": "claude.ai" if yes else "none", **({"email": EMAIL} if yes else {})}
    return subprocess.CompletedProcess(["claude"], 0 if yes else 1, json.dumps(doc), "")


def _agy(yes: bool) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["agy"], 0 if yes else 1, "gemini-3-pro\tGemini 3 Pro\n" if yes else "",
                                       "" if yes else "You are not logged into Antigravity.")


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """Claude Code 와 Antigravity 가 깔린 PC 하나 - `pc["claude"]` · `pc["agy"]` 가 그 CLI 의 답이다."""
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    (rd / "models.json").write_text(json.dumps([{**CLAUDE_ROW, "auth_file": str(tmp_path / "none" / "cred")}, AGY_ROW]), encoding="utf-8")
    home, folder = tmp_path / "home", tmp_path / "claude-config"
    home.mkdir()
    folder.mkdir()
    (folder / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe" if cmd else None)
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda name: f"C:/fake/{name}.exe")
    monkeypatch.setattr(availability, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(availability, "_bg_probes", {})
    monkeypatch.setattr(availability, "_probe_locks", {})
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    monkeypatch.setattr(roster_api, "_sharing", set())
    clock = {"t": 50_000.0}
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock["t"])
    claude, agy = Cli(_signed(True)), Cli(_agy(True))
    monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, at: claude.answer(at))
    monkeypatch.setattr(availability, "_run_auth_probe", lambda cmd, *, timeout=None: agy.answer(tuple(cmd)))
    identity.clear_cache()
    availability.clear_cache()
    for aid, mid in (("claude", "claude-code"), ("agy", "antigravity")):
        roster.save_agent({"id": aid, "name": aid, "runtime": "cli", "engine": {"model_id": mid}, "capabilities": {}, "source": "user"})
    yield {"claude": claude, "agy": agy, "clock": clock, "creds": folder / ".credentials.json", "tmp": tmp_path}
    for one in (claude, agy):
        if one.hold is not None:
            one.hold.set()
    _join()
    identity.clear_cache()
    availability.clear_cache()


def _join() -> None:
    for t in [t for t in threading.enumerate() if t.name.startswith(("nabla-status:", "nabla-auth-probe:"))]:
        t.join(WAIT)
        assert not t.is_alive(), f"{t.name} did not finish"


def _screen(aid: str) -> str:
    return agent_status.snapshot(roster.get_agent(aid), purpose="screen").auth.status


def test_a_token_refresh_on_a_busy_pc_keeps_the_account_signed_in(pc):
    """토큰 갱신이 자격 파일을 새로 쓴 순간 상태 명령이 답을 못 해도 카드와 실행 전 점검은 로그인됨이다. 비용 문의 읽기만 모름이다."""
    doc = roster.get_agent("claude")
    assert identity.for_agent(doc)["logged_in"] is True and not agent_status.official_due(doc)
    pc["creds"].write_text('{"synthetic": "refreshed"}', encoding="utf-8")
    pc["claude"].say = None
    assert _screen("claude") == "authenticated" and agent_status.official_due(doc)
    snap = agent_status.snapshot(doc)
    assert (snap.auth.status, snap.unavailable_reason) == ("authenticated", None)
    assert len(pc["claude"].calls) == 2                                              # 그사이 다시 물었다
    assert spend_gate.evidence_for("claude", CLAUDE_ROW, cached_only=True).get("official") is None
    assert identity.for_agent(doc) is None                                           # 엄격한 읽기 - 못 들었으면 모름이다


def test_the_kept_answer_ends_when_the_cli_says_so_or_its_file_is_gone(pc):
    doc = roster.get_agent("claude")
    identity.for_agent(doc)
    pc["creds"].write_text('{"synthetic": "changed"}', encoding="utf-8")
    pc["claude"].say = _signed(False)
    identity.for_agent(doc)
    assert _screen("claude") == "unauthenticated" and identity.last_for_agent(doc) is None
    pc["claude"].say = _signed(True)
    pc["clock"]["t"] += 60
    identity.for_agent(doc)
    pc["creds"].unlink()
    assert identity.last_for_agent(doc) is None and _screen("claude") == "unknown"


def test_the_sign_in_window_never_takes_a_kept_answer_as_proof(pc):
    doc = roster.get_agent("claude")
    identity.for_agent(doc)
    pc["claude"].say = None
    pc["clock"]["t"] += 60
    assert agent_status.snapshot(doc, purpose="fresh").auth.status == "unknown"


def test_an_old_answer_stays_until_a_recheck_fails(pc):
    """여덟 시간 잔 PC 는 그 답을 아직 다시 묻지 않은 것뿐이다. 다시 묻기가 실패해 온 오래된 답만 거둔다."""
    doc = roster.get_agent("claude")
    identity.for_agent(doc)
    pc["clock"]["t"] += 8 * 3600
    assert _screen("claude") == "authenticated"
    pc["claude"].say = None
    assert identity.for_agent(doc) is None
    assert _screen("claude") == "unknown"


def test_a_model_row_without_an_agent_uses_the_answer_already_heard(pc):
    """자격을 OS 의 저장소에 둔 계정은 자격 파일이 없다 - 파일만 본 "Auth required" 가 팀의 모델 행을 막지 않는다. 명령은 새로 띄우지 않는다."""
    entry = next(row for row in roster.model_rows() if row["id"] == "claude-code")
    assert availability._check_cli(entry) == (False, "Auth required (not logged in)") and pc["claude"].calls == []
    identity.for_agent(roster.get_agent("claude"))
    assert availability._check_cli(entry) == (True, "CLI available") and len(pc["claude"].calls) == 1


def test_checking_one_account_again_leaves_the_other_ones_answer(pc):
    """한 계정의 로그인을 확인할 때 같은 회사의 다른 계정도 다시 재게 한다(`expire`) - 그 확인이 늦어도 다른 계정의 마지막 답은 남고, 도는 확인도 버리지 않는다."""
    second = pc["tmp"] / "second"
    second.mkdir()
    (second / ".credentials.json").write_text("{}", encoding="utf-8")
    assert identity.status("claude", str(second))["logged_in"] is True
    identity.expire("claude", str(second))
    assert identity.status("claude", str(second), cached_only=True) is None
    assert identity.last_answer("claude", str(second))["email"] == EMAIL

    pc["claude"].hold, got = threading.Event(), []
    pc["claude"].started.clear()
    running = threading.Thread(target=lambda: got.append(identity.status("claude")))
    running.start()
    assert pc["claude"].started.wait(WAIT)
    identity.expire("claude", str(second))
    pc["claude"].hold.set()
    running.join(WAIT)
    assert got[0]["logged_in"] is True and identity.status("claude", cached_only=True) is not None
    identity.invalidate("claude", str(second))
    assert identity.last_answer("claude", str(second)) is None                       # 로그아웃 · 삭제는 그 답까지 버린다


def test_a_failed_declared_check_keeps_the_last_sign_in_on_screen(pc):
    """망이 끊겨 `agy models` 가 답을 못 해도 카드는 로그인됨이다. 다시 재기는 5분이 아니라 2분 뒤이고, 상한(15분)을 넘기면 모름이다."""
    entry = availability.model_catalog.project_row(dict(AGY_ROW))
    assert availability.auth_probe_state(entry) is True
    pc["agy"].say = subprocess.CompletedProcess(["agy"], 1, "", "dial tcp: no such host")
    pc["clock"]["t"] += availability._AUTH_PROBE_TTL
    assert availability.auth_probe_state(entry) is None
    assert _screen("agy") == "authenticated"
    pc["clock"]["t"] += availability._AUTH_PROBE_LATE_TTL
    availability.auth_probe_state(entry)
    assert len(pc["agy"].calls) == 3
    pc["clock"]["t"] += availability._AUTH_PROBE_MAX_STALE
    availability.auth_probe_state(entry)
    assert _screen("agy") == "unknown"
    pc["agy"].say = _agy(False)
    pc["clock"]["t"] += availability._AUTH_PROBE_TTL
    assert availability.auth_probe_state(entry) is False and _screen("agy") == "unauthenticated"


def test_a_signed_out_answer_is_asked_again_soon_only_while_somebody_looks(pc):
    entry = availability.model_catalog.project_row(dict(AGY_ROW))
    pc["agy"].say = _agy(False)
    assert availability.auth_probe_state(entry) is False
    pc["agy"].say = _agy(True)
    pc["clock"]["t"] += availability._AUTH_PROBE_OUT_TTL
    with availability.background_reads():                                            # 예열 - 보는 사람이 없다
        assert availability.auth_probe_state(entry) is False
    with availability.background_reads(looking=True):
        assert availability.auth_probe_state(entry) is True
    assert len(pc["agy"].calls) == 2


def test_a_signed_out_cli_somebody_just_used_is_asked_once(pc):
    """자주 재는 동안의 수명(15초)은 앞당김(60초)보다 짧다 - 앞당긴 재측정을 걸면 읽을 때마다 명령이 하나씩 더 떴다."""
    entry = availability.model_catalog.project_row(dict(AGY_ROW))
    pc["agy"].say = _agy(False)
    assert availability.auth_probe_state(entry) is False                             # 판정용 읽기 - 최근에 쓰인 명령이다
    for _ in range(3):
        with availability.background_reads(looking=True):
            assert availability.auth_probe_state(entry) is False
        _join()
    assert len(pc["agy"].calls) == 1


def test_an_open_card_asks_a_signed_out_cli_at_every_check(pc):
    """답은 계산이 시작한 뒤에 온다 - 그 답이 다음 계산까지 살아 있으면 한 번 걸러 묻게 되어, 밖에서 마친 로그인을 두 배 늦게 안다."""
    doc, now = roster.get_agent("agy"), pc["clock"]
    pc["agy"].say, answer = _agy(False), pc["agy"].answer

    def slowly(key):
        now["t"] += 3.0
        return answer(key)

    pc["agy"].answer = slowly
    began = now["t"]
    assert roster_api._refresh_status(doc, urgent=True).known.wait(WAIT)
    _join()
    pc["agy"].say = _agy(True)                                                       # 터미널에서 로그인했다
    now["t"] = began + roster_api._STATUS_REFRESH_EVERY
    assert roster_api._refresh_status(doc, urgent=False).known.wait(WAIT)
    _join()
    assert _screen("agy") == "authenticated" and len(pc["agy"].calls) == 2


def test_a_signed_out_cli_is_asked_often_only_until_the_person_has_left(pc):
    """엔진은 목록을 밤에도 읽고 열어 둔 Agent Hub 는 자리를 비워도 1분마다 읽는다 - 로그아웃을 들은 뒤 10분이 지나면 전처럼 5분마다만 CLI 를 띄운다. 사람이 그 화면을
    열거나 창으로 돌아오면 바로 다시 자주 묻는다."""
    doc, now, agy = roster.get_agent("agy"), pc["clock"], pc["agy"]
    agy.say = _agy(False)

    def minutes(count, read):
        before = len(agy.calls)
        for _ in range(count):
            read()
            _join()
            now["t"] += 60.0
        return len(agy.calls) - before

    chat = lambda: chat_engines._refresh_blocked_accounts(({}, [], {"agy": {"live": True, "setup": {"code": "signed_out"}}}))  # noqa: E731 - 한 줄짜리 읽기
    card = lambda: roster_api._status_due(doc)  # noqa: E731
    assert minutes(10, chat) == 10
    assert minutes(60, chat) == 12
    assert minutes(60, card) == 12
    now["t"] += roster_api._STATUS_REFRESH_EVERY
    agy.say = _agy(True)                                                             # 돌아오기 전에 터미널에서 로그인했다
    asyncio.run(roster_api.roster_agent_status("agy", opened=True))
    _join()
    assert _screen("agy") == "authenticated"
    agy.say = _agy(False)                                                            # 다음 로그아웃은 새로 10분이다
    now["t"] += availability._AUTH_PROBE_TTL
    assert minutes(10, chat) == 10


def test_coming_back_from_a_terminal_updates_the_providers_screen(pc):
    """Agent Hub 의 공급자 화면은 캐시만 읽어, 터미널에서 로그인하고 돌아와도 화면을 다시 열 때까지 옛 답이었다. 창으로 돌아온 읽기는 확인을 깨우고, 도는 동안에는 그렇다고 말해
    화면이 곧 다시 묻는다. 설치 표를 다시 읽는 것은 지금처럼 명령을 띄우지 않는다."""
    agy, now = pc["agy"], pc["clock"]
    read = lambda **kw: asyncio.run(roster_api.roster_agent_status("agy", cached_only=True, **kw))  # noqa: E731 - 한 줄짜리 읽기
    agy.say = _agy(False)
    asyncio.run(roster_api.roster_agent_status("agy", opened=True))
    _join()
    agy.say, agy.hold = _agy(True), threading.Event()
    now["t"] += roster_api._STATUS_REFRESH_EVERY
    assert read()["logged_in"] is False and len(agy.calls) == 1
    back = read(opened=True)
    assert (back["logged_in"], back["rechecking"]) == (False, True)
    assert read()["rechecking"] is True                                              # 화면은 이 말이 있는 동안 2초마다 다시 읽는다
    agy.hold.set()
    _join()
    done = read()
    assert done["logged_in"] is True and "rechecking" not in done and len(agy.calls) == 2


def test_a_slow_cli_does_not_hold_back_another_agents_answer(pc):
    """모델 목록은 모든 CLI 의 확인을 기다린다 - 한 편의 답은 그 목록보다 먼저 온다."""
    pc["agy"].hold = threading.Event()
    check = roster_api._refresh_status(roster.get_agent("claude"), urgent=True)
    assert check.known.wait(WAIT) and not check.done.is_set()
    assert _screen("claude") == "authenticated"
    pc["creds"].write_text('{"synthetic": "refreshed"}', encoding="utf-8")
    again = roster_api._refresh_status(roster.get_agent("claude"), urgent=True)      # 앞 계산이 목록을 기다리는 동안에도 급한 확인은 바로 돈다
    assert again is not check and again.known.wait(WAIT)
    assert len(pc["claude"].calls) == 2
    pc["agy"].hold.set()
    _join()
    assert check.done.is_set() and again.done.is_set()


def test_chat_asks_again_only_where_no_file_can_tell(pc, monkeypatch):
    """로그아웃된 Antigravity 는 Chat 이 켜진 동안 1분마다 다시 묻는다(로그인을 OS 가 쥐어 볼 파일이 없다). 로그아웃된 Claude Code 는 파일이 바뀔 때만이다."""
    asked = []
    monkeypatch.setattr(roster_api, "_refresh_status", lambda doc, *, urgent, every=roster_api._STATUS_REFRESH_EVERY: asked.append((doc["id"], urgent, every)))
    out = {"live": True, "setup": {"code": "signed_out"}}
    chat_engines._refresh_blocked_accounts(({}, [], {"claude": out, "agy": out}))
    assert asked == [("agy", False, chat_engines.OUTSIDE_SIGN_IN_EVERY)]
    asked.clear()
    identity.for_agent(roster.get_agent("claude"))
    on = {"live": True, "setup": None}
    chat_engines._refresh_blocked_accounts(({}, [], {"claude": on, "agy": on}))
    assert asked == []
    pc["creds"].write_text('{"synthetic": "refreshed"}', encoding="utf-8")
    chat_engines._refresh_blocked_accounts(({}, [], {"claude": on, "agy": on}))
    assert asked == [("claude", True, roster_api._STATUS_REFRESH_EVERY)]
