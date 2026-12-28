"""하네스 표로 들인 CLI(Devin)의 로그인을 캐시 판정이 읽는다 - 모델 행 없이 로스터 편 · 하네스 행의 `auth_probe` 로.

화면의 상태 읽기(`roster_api._logged_in`)는 그 선언을 이미 병합했지만, 캐시 판정(`availability.cached_entry_status` · `cached_available` - 에이전트 프로필 ·
위임 풀이 읽는다)은 모델 행만 봐서 Devin 을 늘 `signed_in: "unknown"` 으로 읽었다. 여기서는 로그인 전 → `devin auth login` 이 끝난 뒤(로그인 종료 훅
`agent_login._login_finished`) → Providers 의 켜기(`agent_catalog.set_enabled`)까지 한 줄로 잰다.
실 CLI 는 띄우지 않는다 - 서브프로세스 이음매(`availability._run_auth_probe`)만 갈아끼우고, 글은 `devin auth status` 가 찍는 꼴만 흉내 낸다(계정 값은 없다).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from backend import agent_catalog, agent_login, availability, harness_catalog, roster, roster_api, storage

DEVIN_PROBE = {"command": ["devin", "auth", "status"], "unauthenticated_marker": "Not logged in", "reason": "Devin is not logged in"}
SIGNED_OUT = "Not logged in.\n  Credentials path: C:\\Users\\someone\\AppData\\Roaming\\devin\\credentials.toml\nRun `devin.exe auth login` to authenticate.\n"
SIGNED_IN = "Logged in\n\nCredentials\n  File: C:\\Users\\someone\\AppData\\Roaming\\devin\\credentials.toml\n"


@pytest.fixture
def reg(tmp_path, monkeypatch):
    """Devin 행만 든 하네스 표와 빈 모델 표 - Devin 에는 models.json 행이 없다(D696 이 하네스 행 · 로스터에 선언을 두었다)."""
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text("[]", encoding="utf-8")
    row = {"id": "devin", "name": "Devin", "detect": "devin", "launch": ["devin"], "inject": "stdin-after-start",
           "headless": None, "measured": False, "auth": {"auth_probe": dict(DEVIN_PROBE)}}
    (d / harness_catalog.CATALOG_FILE).write_text(json.dumps({"harnesses": [row]}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


@pytest.fixture
def probe(monkeypatch):
    """`devin auth status` 의 답을 고르는 손잡이 - `answer(text)` 로 바꾸고 띄운 횟수를 센다."""
    box = {"out": SIGNED_OUT, "calls": 0}

    def fake(cmd, *, timeout=None):
        assert cmd == DEVIN_PROBE["command"]
        box["calls"] += 1
        return subprocess.CompletedProcess(cmd, 0, box["out"], "")

    monkeypatch.setattr(availability, "_run_auth_probe", fake)
    availability.clear_cache()

    class Handle:
        def answer(self, text):
            box["out"] = text

        @property
        def calls(self):
            return box["calls"]
    return Handle()


def _devin(auth):
    return {"id": "devin", "name": "Devin", "runtime": "cli", "surface": "pty", "engine": {"command": "devin"},
            "provenance": {"source": "harness-catalog", "origin": "devin", "made_as": "base"}, "auth": auth}


def _installed(command):
    return "/bin/devin" if command == "devin" else None


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    monkeypatch.setattr(harness_catalog, "installed_path", _installed)


def _signed_in(doc):
    return availability.cached_entry_status({}, doc)["signed_in"]


def _finish_login():
    """앱 안 로그인 터미널이 끝났다 - 서버가 그때 부르는 훅 그대로다(그 CLI 의 프로브 캐시를 비운다)."""
    plan = agent_login.LoginPlan(agent_id="devin", vendor="devin", argv=("devin", "auth", "login"), cwd=Path.home(), env={}, label="Sign in · Devin")
    agent_login._login_finished(plan, None)


# 로스터 편이 선언을 들고 있는 판(D696 뒤 `_pty_manifest`)과 옛 판(`"auth": {}` - 하네스 행의 선언으로 물러난다) 둘 다
@pytest.mark.parametrize("auth", [{"auth_probe": dict(DEVIN_PROBE)}, {}], ids=["roster-declares", "harness-row-declares"])
def test_devin_goes_from_signed_out_to_signed_in_in_the_cached_status(reg, probe, auth):
    doc = _devin(auth)
    assert _signed_in(doc) == "unknown", "a cold cache is unknown, not signed out"
    assert probe.calls == 0, "the cached status must not start the CLI"

    # 화면의 상태 읽기(뒤 계산)가 프로브를 채운다 - 같은 병합이다
    assert roster_api._logged_in(doc, None) is False
    assert _signed_in(doc) == "no"

    probe.answer(SIGNED_IN)
    _finish_login()
    assert _signed_in(doc) == "unknown", "the login hook clears the old signed-out answer"
    assert roster_api._logged_in(doc, None, fresh=True) is True
    assert _signed_in(doc) == "yes"
    assert probe.calls == 2


def test_a_model_row_without_a_declaration_falls_back_to_the_harness_row(reg, probe):
    """모델 행은 있지만 로그인 선언이 없는 CLI - 캐시 판정의 가용성도 하네스 행의 프로브를 따른다(헤드리스 등록이라 터미널 전용 판정에 가리지 않는다)."""
    entry = {"id": "devin-cli", "interface": "cli", "command": "devin"}
    doc = {**_devin({}), "surface": "headless", "engine": {"command": "devin", "model_id": "devin-cli"}}
    assert availability.auth_probe_state(harness_catalog.auth_entry(doc, entry)) is False
    assert availability.cached_available(entry, doc) == (False, "Sign in required")
    probe.answer(SIGNED_IN)
    _finish_login()
    assert availability.auth_probe_state(harness_catalog.auth_entry(doc, entry), fresh=True) is True
    assert availability.cached_available(entry, doc) == (True, "Connected")


def test_a_model_row_declaration_still_wins_over_the_harness_row(reg, probe):
    """모델 행에 자기 선언이 있으면 그것이 하네스 행의 선언을 덮는다(병합 차례 - 하네스 행 → 모델 행 → 로스터)."""
    entry = {"id": "devin-cli", "interface": "cli", "command": "devin",
             "auth_probe": {"command": DEVIN_PROBE["command"], "unauthenticated_marker": "Logged in"}}
    probe.answer(SIGNED_IN)
    assert availability.auth_probe_state(harness_catalog.auth_entry(_devin({}), entry)) is False
    assert availability.cached_entry_status(entry, _devin({}))["signed_in"] == "no"


def test_a_wsl_devin_never_borrows_the_sign_in_of_the_devin_on_this_pc(reg, probe):
    """Devin 이 이 PC 와 WSL 에 같이 깔렸다 - 프로브 캐시는 이 PC 의 CLI 답이다. WSL 등록의 캐시 판정은 그 배포판의 상태가 생길 때까지 모른다이고
    (실시간 `roster_api._agent_status` 의 `logged_in` 도 None), 이 PC 의 로그아웃이 그 등록의 가용성을 막지 않는다."""
    windows = _devin({"auth_probe": dict(DEVIN_PROBE)})
    wsl = {**windows, "id": "devin-ubuntu", "engine": {"command": "devin", "wsl_distro": "Ubuntu"}}
    entry = {"id": "devin-cli", "interface": "cli", "command": "devin"}
    headless = {**wsl, "surface": "headless", "engine": {**wsl["engine"], "model_id": "devin-cli"}}

    assert roster_api._logged_in(windows, None) is False                  # 이 PC 의 Devin 은 로그아웃 - 화면의 상태 읽기가 캐시를 채운다
    assert _signed_in(windows) == "no"
    assert _signed_in(wsl) == "unknown"
    assert roster_api._agent_status(wsl, fresh=False, cached_only=True)["logged_in"] is None    # 실시간 경로와 같은 답
    assert availability.cached_available(entry, headless) == (True, "Connected; authentication checked at run start")
    local = {**headless, "engine": {"command": "devin", "model_id": "devin-cli"}}
    assert availability.cached_available(entry, local) == (False, "Sign in required")

    probe.answer(SIGNED_IN)
    _finish_login()
    assert roster_api._logged_in(windows, None, fresh=True) is True
    assert _signed_in(windows) == "yes"
    assert _signed_in(wsl) == "unknown", "a sign-in on this PC is not a sign-in in the distro either"


def test_turning_devin_on_in_connect_providers_enables_the_signed_in_registration(reg, probe, monkeypatch):
    """Remove from Nabla 가 끈 등록을 다시 켠다 - 켜기는 로그인과 따로이고(CLI 의 로그인은 그대로다), 켠 뒤 캐시 판정이 로그인된 Devin 을 읽는다."""
    monkeypatch.setattr(harness_catalog, "installed_path", _installed)
    monkeypatch.setattr(agent_catalog, "wsl_distros", lambda: [])
    monkeypatch.setattr(agent_catalog.hostpath, "refresh_path", lambda: None)
    # 설치 검사는 30초를 기억한다 - 이 시험의 가짜 설치가 뒤 시험으로 새지 않게 처음 · 끝의 값을 되돌린다
    monkeypatch.setattr(agent_catalog, "_SCAN_CACHE", None)
    roster.save_agent({**_devin({"auth_probe": dict(DEVIN_PROBE)}), "enabled": False})
    probe.answer(SIGNED_IN)

    snap = agent_catalog.set_enabled("devin", None, True)
    row = next(r for r in snap["installed"] if r["id"] == "devin")
    assert (row["agent_id"], row["enabled"]) == ("devin", True)
    doc = roster.get_agent("devin")
    assert doc.get("enabled") is not False
    assert roster_api._logged_in(doc, None, fresh=True) is True
    assert _signed_in(doc) == "yes"


@pytest.mark.parametrize("value", ["not-a-variable", "NOTIFY_DEV_URL", "NABLA_API_TOKEN"])
def test_invalid_key_reference_never_appears_in_availability_reason(monkeypatch, value):
    monkeypatch.setattr(availability, "_has_adapter", lambda entry: True)
    entry = {"api": {"api_key_env": value, "format": "openai_compat", "base_url": "https://api.example.invalid/v1"}}
    ok, reason = availability._check_api(entry)
    assert not ok and "api_key_env" in reason and value not in reason
