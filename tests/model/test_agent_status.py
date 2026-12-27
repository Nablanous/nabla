"""상태 스냅숏(`backend/agent_status.py`)의 판정 행렬 - 벤더 × 계정(기본 · 둘째) × 공식 상태(ok · fail · 오류 · 상한 넘김) × 목적(screen · preflight).

| 공식 상태 | screen | preflight |
|---|---|---|
| ok | authenticated · official | authenticated · official |
| fail | unauthenticated · official · `signed_out` | 같다 |
| 오류(시간 초과) | unknown · official(파일로 내려가지 않는다) | 옛 규칙: 그 등록의 자격 파일(기본=카탈로그 파일, 둘째=계정 파일) |
| 상한 넘김(옛 답 40분) | unknown · official | 다시 잰다 - 실패하면 오류 줄과 같다 |

둘째 계정은 자기 폴더의 자격 파일만 근거로 쓴다 - 기본 계정의 파일 · 프로브 캐시를 빌리지 않는다. 실제 CLI · 자격은 쓰지 않는다(가짜 `_run_status`,
가짜 단조 시계, 임시 홈).
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from backend import agent_readiness, agent_status, availability, harness_catalog, roster, roster_api, storage
from backend.accounts import identity

ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
MODEL = {"claude": "claude-code", "codex": "codex", "cursor": "cursor-agent"}


def _answer(vendor: str, signed_in: bool) -> subprocess.CompletedProcess:
    if vendor == "claude":
        body = {"loggedIn": signed_in, "authMethod": "claude.ai", "email": "matrix@example.test"}
        return subprocess.CompletedProcess(["claude"], 0 if signed_in else 1, json.dumps(body), "")
    if vendor == "codex":
        return subprocess.CompletedProcess(["codex"], 0 if signed_in else 1, "Logged in using ChatGPT" if signed_in else "Not logged in", "")
    body = {"isAuthenticated": signed_in, "userInfo": {"email": "matrix@example.test"} if signed_in else None}
    return subprocess.CompletedProcess(["cursor-agent"], 0 if signed_in else 1, json.dumps(body), "")


def _timeout(*args, **kwargs):
    raise subprocess.TimeoutExpired(["fake"], 15)


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    for name in (*ENV.values(), "KIMI_CODE_HOME", "NABLA_MOCK"):
        monkeypatch.delenv(name, raising=False)
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    present = tmp_path / "present-cred"
    present.write_text("x", encoding="utf-8")
    (rd / "models.json").write_text(json.dumps([
        # 기본 계정의 자격 파일은 없다 - 둘째 계정의 파일만 있다(빌려 쓰면 행렬이 갈린다)
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "auth_file": str(home / ".claude" / ".credentials.json")},
        {"id": "codex", "interface": "cli", "command": "codex", "agentic": True, "auth_file": str(home / ".codex" / "auth.json")},
        {"id": "cursor-agent", "interface": "cli", "command": "cursor-agent", "agentic": True},
        {"id": "grok-cli", "interface": "cli", "command": "grok", "auth_file": str(present),
         "auth_probe": {"command": ["grok", "models"], "unauthenticated_marker": "not authenticated", "reason": "Auth expired"}},
        {"id": "kimi", "interface": "cli", "command": "kimi", "auth_file": str(present)},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe" if cmd else None)
    monkeypatch.setattr(availability, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda name: f"C:/fake/{name}.exe")
    monkeypatch.setattr(availability, "_bg_probes", {})
    monkeypatch.setattr(availability, "_probe_locks", {})
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    clock = {"t": 50_000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(identity, "_run_status", lambda v, exe, folder: _answer(v, False))
    identity.clear_cache()
    availability.clear_cache()
    yield {"tmp": tmp_path, "clock": clock}
    identity.clear_cache()
    availability.clear_cache()


def _agent(world, vendor: str, account: str) -> dict:
    doc = {"id": f"{vendor}-{account}", "name": vendor, "runtime": "cli", "engine": {"model_id": MODEL[vendor]},
           "capabilities": {}, "source": "user"}
    if account == "second":
        folder = world["tmp"] / f"second-{vendor}"
        folder.mkdir(exist_ok=True)
        (folder / identity._STAMP_FILE[vendor]).write_text("{}", encoding="utf-8")   # 둘째 계정에는 자격 파일이 있다
        doc["engine"]["env"] = {ENV[vendor]: str(folder)}
    saved = roster.save_agent(doc)
    identity.clear_cache()
    return saved


CASES = [(v, a) for v in ("claude", "codex") for a in ("default", "second")] + [("cursor", "default")]


def _expect(official: str, purpose: str, vendor: str, account: str) -> tuple[str, str]:
    if official == "ok":
        return "authenticated", "official"
    if official == "fail":
        return "unauthenticated", "official"
    if purpose == "screen":
        return "unknown", "official"                  # 물어야 할 확인이 답을 못 받았다 - 파일 추측으로 단정하지 않는다
    if account == "second":
        return "authenticated", "account"             # 그 계정 폴더의 자격 파일
    if vendor == "cursor":
        return "unknown", "none"                      # 판정 파일 선언이 없다
    return "unknown", "official"                      # 기본 계정에 카탈로그 파일이 없어도, 답을 못 들은 채 로그아웃이라 하지 않는다(D864)


@pytest.mark.parametrize("vendor,account", CASES)
@pytest.mark.parametrize("official", ["ok", "fail", "error", "stale"])
@pytest.mark.parametrize("purpose", ["screen", "preflight"])
def test_vendor_account_official_matrix(world, monkeypatch, vendor, account, official, purpose):
    doc = _agent(world, vendor, account)
    if official == "error":
        monkeypatch.setattr(identity, "_run_status", _timeout)
    else:
        monkeypatch.setattr(identity, "_run_status", lambda v, exe, folder: _answer(v, official != "fail"))
    if official in ("ok", "fail") and purpose == "screen":
        identity.for_agent(doc)                       # 화면은 명령을 띄우지 않는다 - 판정 길이 먼저 잰 답을 읽는다
    if official == "stale":
        assert identity.for_agent(doc)["logged_in"] is True
        world["clock"]["t"] += 40 * 60                # 상한(30분)과 캐시 수명(10분)을 모두 넘겼다
        monkeypatch.setattr(identity, "_run_status", _timeout)   # 다시 재기는 실패한다
        if purpose == "screen":
            assert identity.for_agent(doc) is None    # 화면은 다시 묻기가 실패한 뒤에 옛 답을 거둔다(D864)
    snap = agent_status.snapshot(doc, purpose=purpose)
    assert (snap.auth.status, snap.auth.source) == _expect(official, purpose, vendor, account)
    assert snap.installed is True and snap.path == f"C:/fake/{identity.executable(vendor)}.exe"
    if snap.auth.status == "unauthenticated":
        assert (snap.availability, snap.unavailable_reason) == ("unavailable", "signed_out")
    elif snap.auth.status == "authenticated":
        assert (snap.availability, snap.unavailable_reason) == ("available", None)
    else:
        assert snap.availability == "unknown"
    # 공식 답은 판정에 쓴 그 답만 싣는다 - 준비 점 · 조직 이름이 같은 답을 읽는다
    assert (snap.official is not None) == (snap.auth.source == "official" and snap.auth.status != "unknown")
    if snap.auth.source == "official" and snap.official:
        assert snap.auth.checked_at == snap.official["checked_at"]


@pytest.mark.parametrize("vendor,account", CASES)
def test_the_screen_route_carries_the_same_snapshot_as_its_old_fields(world, monkeypatch, vendor, account):
    """고유성이 저장된 계정의 화면 라우트는 스냅숏과 같은 판정을 보인다."""
    from backend.accounts import store

    doc = _agent(world, vendor, account)
    if vendor == "codex":
        from backend import usage
        from tests.model.test_agent_accounts import _fake_jwt

        folder = (world["tmp"] / "second-codex") if account == "second" else (Path.home() / ".codex")
        folder.mkdir(exist_ok=True)
        (folder / "auth.json").write_text(json.dumps({
            "tokens": {"id_token": _fake_jwt({"sub": "matrix-subject"})},
        }), encoding="utf-8")
        monkeypatch.setattr(usage, "_identity_sources", lambda: {"codex": folder / "auth.json"})
    monkeypatch.setattr(identity, "_run_status", lambda v, exe, folder: _answer(v, True))
    identity.for_agent(doc)
    if vendor in store.ENV_NAMES:
        assert store.enforce_unique_account(doc["id"], fresh=True) is None
    out = roster_api.agent_status(doc, cached_only=True)
    snap = agent_status.snapshot(doc, purpose="screen")
    assert out["snapshot"]["auth"] == {"status": snap.auth.status, "source": snap.auth.source, "checked_at": snap.auth.checked_at}
    assert (out["installed"], out["logged_in"], out["key"]) == (snap.installed, snap.logged_in, snap.key["key"])
    assert out["snapshot"]["availability"] == "available" and out["readiness"]["state"] == agent_readiness.READY
    assert roster_api._logged_in(doc, roster.model_entry(doc), probe=False, stale_ok=True) is snap.logged_in


def test_a_passing_probe_or_an_installed_binary_never_makes_an_agent_authenticated(world, monkeypatch):
    """설치 · 사람이 누른 Probe 의 성공(`last_probe.ok`) · 종료 코드 0 은 로그인 근거가 아니다 - 근거가 없으면 모름이다."""
    monkeypatch.setattr(identity, "_run_status", _timeout)
    doc = roster.save_agent({"id": "cursor-plain", "name": "cursor", "runtime": "cli", "engine": {"model_id": "cursor-agent"},
                             "capabilities": {}, "source": "user", "last_probe": {"ok": True, "at": "2026-12-01T00:00:00"}})
    snap = agent_status.snapshot(doc, purpose="preflight")
    assert snap.installed is True
    assert (snap.auth.status, snap.availability) == ("unknown", "unknown")


def test_declared_probe_and_file_report_which_evidence_decided(world, monkeypatch):
    """선언된 로그인 확인 명령이 답하면 `auth_probe`, 못 답하면(판정 길) 파일이 판정하고 그 근거가 `auth_file` 로 실린다. 화면 읽기는 파일로 내려가지 않는다."""
    grok = roster.save_agent({"id": "grok", "name": "grok", "runtime": "cli", "engine": {"model_id": "grok-cli"}, "capabilities": {}, "source": "user"})
    kimi = roster.save_agent({"id": "kimi", "name": "kimi", "runtime": "cli", "engine": {"model_id": "kimi"}, "capabilities": {}, "source": "user"})
    monkeypatch.setattr(availability, "_run_auth_probe", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "error: not authenticated"))
    assert (agent_status.snapshot(grok).auth.status, agent_status.snapshot(grok).auth.source) == ("unauthenticated", "auth_probe")
    availability.clear_cache()

    def cannot_run(cmd, **kw):
        raise OSError("no such binary")

    monkeypatch.setattr(availability, "_run_auth_probe", cannot_run)
    snap = agent_status.snapshot(grok, purpose="preflight")
    assert (snap.auth.status, snap.auth.source) == ("authenticated", "auth_file")
    assert agent_status.snapshot(grok, purpose="screen").auth.status == "unknown"
    assert (agent_status.snapshot(kimi).auth.status, agent_status.snapshot(kimi).auth.source) == ("authenticated", "auth_file")
    # 준비 점은 실제로 판정한 근거를 말한다 - 선언에 프로브가 있다고 "CLI 확인" 으로 적지 않는다
    status = roster_api.agent_status(grok)
    assert status["readiness"]["reason"] == "Signed in — local sign-in is present"


def test_status_failures_are_data_not_exceptions(world, monkeypatch):
    doc = _agent(world, "claude", "default")

    def broken(cmd):
        raise RuntimeError("PATH lookup blew up")

    monkeypatch.setattr(harness_catalog, "installed_path", broken)
    snap = agent_status.snapshot(doc, purpose="screen")
    assert (snap.availability, snap.unavailable_reason, snap.auth.status) == ("unavailable", "status_error", "unknown")


def test_a_failing_sign_in_check_keeps_the_install_answer(world, monkeypatch):
    """판정마다 따로 받는다 - 로그인 확인이 터져도 설치 답은 그대로이고, 화면 라우트는 500 이 아니라 모름을 낸다."""
    doc = _agent(world, "claude", "default")

    def broken(*args, **kwargs):
        raise OSError("credential folder vanished")

    monkeypatch.setattr(agent_status, "auth_status", broken)
    snap = agent_status.snapshot(doc, purpose="preflight")
    assert (snap.installed, snap.auth.status, snap.unavailable_reason) == (True, "unknown", "status_error")
    out = roster_api.agent_status(doc, cached_only=True)
    assert (out["installed"], out["logged_in"], out["snapshot"]["unavailable_reason"]) == (True, None, "status_error")


def test_a_corrupt_account_is_unknown_with_a_reason(world, monkeypatch):
    monkeypatch.setattr(identity, "_run_status", _timeout)
    # 손상된 계정은 저장소가 거절하므로 디스크에서 읽은 것처럼 문서를 바로 넘긴다(손으로 고친 파일 · 옛 판의 파일)
    doc = {"id": "claude-bad", "name": "c", "runtime": "cli", "engine": {"model_id": "claude-code"},
           "account": {"vendor": "claude", "config_dir": "relative", "credentials_ref": "nope"}}
    snap = agent_status.snapshot(doc, purpose="preflight")
    assert (snap.auth.status, snap.auth.source) == ("unknown", "account")
    assert (snap.availability, snap.unavailable_reason) == ("unavailable", "account_invalid")


def test_not_installed_and_wsl_never_measured(world, monkeypatch):
    doc = _agent(world, "codex", "default")
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: None)
    snap = agent_status.snapshot(doc, purpose="screen")
    assert (snap.installed, snap.availability, snap.unavailable_reason) == (False, "unavailable", "not_installed")
    from backend import agent_catalog

    monkeypatch.setattr(agent_catalog, "_SCAN_CACHE", None)
    wsl = {"id": "codex-wsl", "name": "c", "runtime": "cli", "surface": "pty", "harness_mode": "inherit",
           "engine": {"command": "codex", "wsl_distro": "Ubuntu"}}
    snap = agent_status.snapshot(wsl, purpose="screen")
    assert (snap.installed, snap.auth.status, snap.availability, snap.unavailable_reason) == (None, "unknown", "unknown", "install_unknown")


def test_an_unknown_purpose_is_a_caller_bug():
    with pytest.raises(ValueError):
        agent_status.snapshot({"id": "x"}, purpose="later")   # type: ignore[arg-type]


def test_a_disabled_model_blocks_readiness_despite_a_signed_in_account(world, monkeypatch):
    from backend.accounts import store

    doc = _agent(world, "claude", "second")
    path = storage.registry_dir() / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0].update(available=False, unavailable_reason="Review and enable")
    path.write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.setattr(identity, "_run_status", lambda v, exe, folder: _answer(v, True))
    identity.for_agent(doc)
    assert store.enforce_unique_account(doc["id"], fresh=True) is None
    status = roster_api.agent_status(doc, cached_only=True)
    assert status["logged_in"] is True
    assert status["snapshot"]["unavailable_reason"] == "model_disabled"
    assert status["readiness"]["state"] == agent_readiness.OFFLINE
    assert status["readiness"]["reason_code"] == "model_disabled"
    assert availability.cached_available(roster.model_entry(doc), doc) == (False, "Review and enable")


@pytest.mark.parametrize(("login_available", "distro", "reason"), [
    (True, None, "Not signed in. Select Sign in in Nabla."),
    (False, "Ubuntu", "Not signed in. Sign in from a terminal in WSL."),
    (False, None, "Not signed in. Sign in from a terminal on this computer."),
])
def test_readiness_points_to_the_available_sign_in_surface(world, login_available, distro, reason):
    doc = _agent(world, "claude", "second")
    doc["engine"]["wsl_distro"] = distro
    status = {"installed": True, "logged_in": False, "login_available": login_available}
    assert agent_readiness.readiness(doc, status)["reason"] == reason


def _api_agent(monkeypatch, base_url: str, answer=(True, "", {}), listening: bool = True) -> dict:
    """그 주소의 모델로 도는 커스텀 편. `answer` 는 그 서버가 모델 목록에서 한 답(`installed_model_check`)이다."""
    from backend import local_models

    path = storage.registry_dir() / "models.json"
    row = {"id": "helper", "name": "qwen3:8b", "interface": "api", "api": {"format": "openai_compat", "base_url": base_url, "api_key_env": None, "model": "qwen3:8b"}}
    path.write_text(json.dumps([*json.loads(path.read_text(encoding="utf-8")), row]), encoding="utf-8")
    monkeypatch.setattr(local_models, "installed_model_check", lambda *args, **kwargs: answer)
    monkeypatch.setattr(availability, "_probe_port", lambda url: listening)
    return roster.save_agent({"id": "helper", "name": "Helper", "runtime": "openai_compat", "engine": {"model_id": "helper"}, "capabilities": {}, "source": "user"})


OLLAMA = "http://127.0.0.1:11434/v1"


@pytest.mark.parametrize("answer,listening,state,code,reason", [
    ((True, "", {}), True, "ready", None, "Its model is ready to use"),
    ((False, "This model is no longer in Ollama. Choose another one.", None), True, "offline", "model_unavailable", "This model is no longer in Ollama. Choose another one."),
    ((None, "", None), False, "offline", "model_unavailable", "Ollama isn't running. Start it and try again."),
    ((None, "", None), True, "offline", None, "Not verified yet"),
    ((False, "Labs didn't respond in time.", None), True, "offline", None, "Not verified yet"),
], ids=["installed", "removed", "server off", "server does not list models", "late answer"])
def test_an_agent_on_this_computer_needs_no_key_and_is_judged_by_its_model(world, monkeypatch, answer, listening, state, code, reason):
    """이 PC 의 모델로 도는 편(D768) - 키를 넣으라고 하지 않고, 모델을 부르지 않은 채 그 서버의 목록으로 판정한다. 늦은 답은 없다는 답이 아니다."""
    doc = _api_agent(monkeypatch, OLLAMA, answer, listening)
    status = roster_api.agent_status(doc, cached_only=True)
    assert (status["key"], status["snapshot"]["unavailable_reason"]) == ("not_needed", None)
    readiness = status["readiness"]
    assert (readiness["state"], readiness.get("reason_code")) == (state, code) and readiness["reason"].startswith(reason)


def test_a_failed_last_chat_still_outranks_a_model_that_is_there(world, monkeypatch):
    doc = _api_agent(monkeypatch, OLLAMA)
    monkeypatch.setattr(agent_readiness, "last_chat_run", lambda *args: {"ok": False, "at": "2026-12-23T01:00:00", "run_id": "r", "reason": "timed out"})
    assert agent_readiness.readiness(doc, {})["state"] == agent_readiness.FAILING


def test_an_agent_on_a_remote_endpoint_still_needs_its_key(world, monkeypatch):
    doc = _api_agent(monkeypatch, "https://models.example.com/v1", (False, "never asked", None), False)
    status = roster_api.agent_status(doc, cached_only=True)
    assert (status["key"], status["readiness"]["reason"]) == ("needed", "No API key name configured")


def test_catalog_scan_reads_official_sign_in_without_a_default_credential_file(world, monkeypatch):
    monkeypatch.setattr(harness_catalog.hostpath, "refresh_path", lambda: None)
    monkeypatch.setattr(harness_catalog, "rows", lambda: [{"id": "claude", "detect": "claude"}])
    monkeypatch.setattr(identity, "_run_status", lambda v, exe, folder: _answer(v, True))
    (item,) = harness_catalog.scan()
    assert item["logged_in"] is True
