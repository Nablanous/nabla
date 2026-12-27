"""서버가 끝낸 로그인(`backend/ended_sign_ins.py`) - 상태 명령은 이 PC 에 저장된 로그인만 보고 "로그인됨" 이라 답하므로, 서버에 실제로 물어본 쪽이 들은 말이 이긴다.

적힌 것은 그때의 자격 파일이 그대로인 동안만 참이다. 세계는 기본 계정(임시 홈의 `~/.codex`)과 둘째 계정(제 `CODEX_HOME`)이고 자격 파일은 가짜 글이다 - 실제 CLI · 로그인은 쓰지 않는다.
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import agent_readiness, agent_status, ended_sign_ins, harness_catalog, roster
from backend.accounts import identity

from _agent_specs import make_world
from _chat_engine_world import account

SAID = ("Error running remote compact task: Your access token could not be refreshed because your refresh token was revoked. "
        "Please log out and sign in again.")
SIGNED_IN_AT = 1_800_000_000.0


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = make_world(tmp_path, monkeypatch)
    home = tmp_path / "ended-home"
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe" if cmd else None)
    monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, folder: subprocess.CompletedProcess(["codex"], 0, "Logged in using ChatGPT", ""))
    folders = {"codex": home / ".codex", "codex-work": account("codex-work", root, vendor="codex")}
    for folder in folders.values():
        sign_in(folder, SIGNED_IN_AT)
    identity.clear_cache()
    ended_sign_ins.clear()
    yield folders
    ended_sign_ins.clear()
    identity.clear_cache()


def sign_in(folder: Path, at: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "auth.json"
    path.write_text(f"synthetic {at}", encoding="utf-8")
    os.utime(path, (at, at))


def auth(agent_id: str):
    return agent_status.auth_status(roster.get_agent(agent_id), None).auth


def test_a_sign_in_the_server_ended_is_signed_out_until_the_person_signs_in_again(world):
    assert auth("codex").status == "authenticated"                             # 상태 명령은 저장된 로그인만 본다
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 60), ended=True)
    got = auth("codex")
    assert (got.status, got.source) == ("unauthenticated", "server")
    assert datetime.fromisoformat(got.checked_at).timestamp() == SIGNED_IN_AT + 60
    assert auth("codex-work").status == "authenticated"                        # 다른 계정은 그대로다
    sign_in(world["codex"], SIGNED_IN_AT + 120)
    assert auth("codex").status == "authenticated"
    sign_in(world["codex"], SIGNED_IN_AT)                                      # 풀린 뒤에는 같은 때의 파일이 돌아와도 되살아나지 않는다
    assert auth("codex").status == "authenticated"


def test_a_second_account_ends_on_its_own(world):
    ended_sign_ins.note_check("codex", str(world["codex-work"]), iso(SIGNED_IN_AT + 60), ended=True)
    assert auth("codex-work").source == "server"
    assert auth("codex").status == "authenticated"


def test_a_check_that_began_before_the_new_sign_in_says_nothing_about_it(world):
    sign_in(world["codex"], SIGNED_IN_AT + 90)                                 # 확인은 60초에 시작했고 그 사이 다시 로그인했다
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 60), ended=True)
    assert auth("codex").status == "authenticated"


def test_a_later_check_that_reaches_the_server_clears_it_and_an_older_one_does_not(world):
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 60), ended=True)
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 30), ended=False)
    assert auth("codex").source == "server"
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 90), ended=False)
    assert auth("codex").status == "authenticated"


@pytest.mark.parametrize("checked_at", [None, "", "yesterday", 5])
def test_a_check_without_a_readable_time_is_dropped(world, checked_at):
    ended_sign_ins.note_check("codex", None, checked_at, ended=True)
    assert auth("codex").status == "authenticated"


def test_an_account_without_a_sign_in_file_is_never_noted(world):
    """OS 키링에 든 로그인은 다시 로그인해도 볼 파일이 없어, 적으면 풀 길이 없다."""
    (world["codex"] / "auth.json").unlink()
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 60), ended=True)
    assert ended_sign_ins.ended_at(roster.get_agent("codex")) is None


@pytest.mark.parametrize(("error", "ended"), [
    (SAID, True),
    ("401 OAuth token has been revoked. Please obtain a new token.", True),
    ("Failed to authenticate. API Error: 401 Invalid authentication credentials", False),       # 지나가는 401 은 로그인이 끝났다는 말이 아니다
    ("Your access token could not be refreshed. Please try again later.", False),
    ("", False),
    (None, False),
])
def test_only_words_that_signing_in_again_can_fix_end_a_sign_in(world, monkeypatch, error, ended):
    monkeypatch.setattr(ended_sign_ins.time, "time", lambda: SIGNED_IN_AT + 60)
    ended_sign_ins.note_run("codex", error, 5.0)
    assert (auth("codex").source == "server") is ended


def test_a_run_that_began_before_the_new_sign_in_does_not_end_it(world, monkeypatch):
    monkeypatch.setattr(ended_sign_ins.time, "time", lambda: SIGNED_IN_AT + 60)
    ended_sign_ins.note_run("codex", SAID, 90.0)                               # 로그인하기 30초 전에 시작한 실행이다
    assert auth("codex").status == "authenticated"
    ended_sign_ins.note_run("no-such-agent", SAID, 1.0)
    assert auth("codex").status == "authenticated"


def test_agent_hub_and_a_run_read_the_same_answer(world):
    doc = roster.get_agent("codex")
    ended_sign_ins.note_check("codex", None, iso(SIGNED_IN_AT + 60), ended=True)
    for purpose in ("screen", "cached", "preflight", "fresh"):
        snap = agent_status.snapshot(doc, purpose=purpose)
        assert (snap.availability, snap.unavailable_reason) == ("unavailable", "signed_out"), purpose
    status = {"logged_in": False, "login_available": True, "snapshot": {"auth": {"source": "server", "checked_at": "2027-01-15T17:01:00"}}}
    got = agent_readiness.readiness(doc, status, runs=[])
    assert (got["state"], got["reason"], got["source"], got["at"]) == ("offline", "This sign-in has ended. Sign in again.", "login", "2027-01-15T17:01:00")
