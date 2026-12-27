"""429가 Retry-After를 주지 않아도 모든 조회 경로가 계정별로 기다리는지 확인한다."""
from datetime import datetime, timedelta, timezone
from threading import Lock

import pytest

from backend import agent_login, usage


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 10, 10, 12, tzinfo=timezone.utc)]

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]

    monkeypatch.setattr(usage, "datetime", FixedDateTime)
    monkeypatch.setattr(usage.time, "monotonic", lambda: now[0].timestamp())
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    monkeypatch.setattr(usage, "_failure_backoff", {})
    return now


@pytest.mark.parametrize("retry_at", [None, "bad-date", "2026-10-10T11:00:00Z"])
def test_headerless_rate_limit_suppresses_refresh_and_backs_off(clock, retry_at):
    calls = []

    def limited():
        calls.append(1)
        return {"status": "error", "failure_kind": "rate-limited", "retry_at": retry_at, "windows": []}

    lock = Lock()
    for delay in (300, 600, 1200, 2400, 3600, 3600):
        result = usage._through_cache("claude", lock, 60, limited, True)
        assert usage._parse_ts(result["retry_at"]) == clock[0] + timedelta(seconds=delay)
        count = len(calls)
        clock[0] += timedelta(seconds=delay - 1)
        assert usage._through_cache("claude", lock, 60, limited, True) == result
        assert usage._through_cache("claude", lock, 60, limited, False) == result
        assert len(calls) == count
        clock[0] += timedelta(seconds=1)


def test_vendor_deadline_accounts_and_success_keep_backoff(clock):
    lock = Lock()
    future = (clock[0] + timedelta(seconds=901)).isoformat()
    limited = lambda: {"status": "error", "failure_kind": "rate-limited", "retry_at": future, "windows": []}
    first = usage._through_cache("claude", lock, 60, limited, False)
    assert first["retry_at"] == future
    other = usage._through_cache("claude:work", lock, 60, lambda: {**limited(), "retry_at": None}, True)
    assert usage._parse_ts(other["retry_at"]) == clock[0] + timedelta(seconds=300)
    clock[0] += timedelta(seconds=901)
    usage._through_cache("claude", lock, 60, lambda: {"status": "ok", "windows": []}, True)
    clock[0] += timedelta(seconds=4)
    again = usage._through_cache("claude", lock, 60, lambda: {**limited(), "retry_at": None}, True)
    assert usage._parse_ts(again["retry_at"]) == clock[0] + timedelta(seconds=600)


def test_recovery_paces_normal_lookups_but_allows_manual_refresh(clock):
    lock = Lock()
    calls = []

    def ok():
        calls.append(clock[0])
        return {"status": "ok", "windows": []}

    usage._through_cache("claude", lock, 60,
                         lambda: {"status": "error", "failure_kind": "rate-limited", "windows": []}, False)
    clock[0] += timedelta(seconds=300)
    recovered = usage._through_cache("claude", lock, 60, ok, False)
    clock[0] += timedelta(seconds=60)
    assert usage._through_cache("claude", lock, 60, ok, False) is recovered
    assert len(calls) == 1
    usage._through_cache("claude", lock, 60, ok, True)
    assert len(calls) == 2
    clock[0] += timedelta(seconds=299)
    usage._through_cache("claude", lock, 60, ok, False)
    assert len(calls) == 2
    clock[0] += timedelta(seconds=1)
    usage._through_cache("claude", lock, 60, ok, False)
    assert len(calls) == 3
    clock[0] += timedelta(hours=1)
    usage._through_cache("claude", lock, 60, ok, False)
    assert "claude" not in usage._rate_limit_streaks
    assert "claude" not in usage._rate_limit_pacing
    clock[0] += timedelta(seconds=60)
    usage._through_cache("claude", lock, 60, ok, False)
    assert len(calls) == 5


@pytest.mark.parametrize("minimum_interval", [120, 300])
def test_warm_loop_stays_recovered_when_provider_needs_a_longer_interval(clock, minimum_interval):
    lock = Lock()
    calls = []
    last_ok = clock[0]
    failures = 0

    def provider():
        nonlocal last_ok
        calls.append(clock[0])
        if (clock[0] - last_ok).total_seconds() < minimum_interval:
            return {"status": "error", "failure_kind": "rate-limited", "windows": []}
        last_ok = clock[0]
        return {"status": "ok", "windows": []}

    usage._through_cache("claude", lock, 60, lambda: {"status": "ok", "windows": []}, False)
    for _ in range(180):
        clock[0] += timedelta(seconds=60)
        result = usage._through_cache("claude", lock, 60, provider, False)
        failures += result.get("failure_kind") == "rate-limited"
    assert len(calls) < 45
    assert failures < 30


def test_cache_invalidation_clears_prior_account_pacing(clock):
    lock = Lock()
    limited = lambda: {"status": "error", "failure_kind": "rate-limited", "windows": []}
    usage._through_cache("claude:work", lock, 60, limited, False)
    usage._cache.clear()
    fresh = usage._through_cache("claude:work", lock, 60, limited, False)
    assert usage._parse_ts(fresh["retry_at"]) == clock[0] + timedelta(seconds=300)


def test_backoff_preserves_last_success_without_quota_reuse(clock):
    lock = Lock()
    ok = {"status": "ok", "windows": [{"percent": 12}], "as_of": clock[0].isoformat()}
    usage._through_cache("claude", lock, 60, lambda: ok, False)
    clock[0] += timedelta(seconds=61)
    fail = usage._through_cache("claude", lock, 60,
                                lambda: {"status": "error", "failure_kind": "rate-limited", "windows": []}, False)
    assert fail["last_ok"]["windows"] == ok["windows"]
    assert fail["windows"] == []


# ── 인증 · 네트워크 실패 백오프 & 비대화형(브라우저 억제) 폴링 ─────────────────────────
def test_auth_failure_backs_off_background_polls_and_allows_manual_refresh(clock):
    lock = Lock()
    calls = []

    def expired():
        calls.append(clock[0])
        return {"status": "auth_expired", "failure_kind": "stale-token",
                "error": "Sign in to Antigravity again", "windows": []}

    for delay in (300, 600, 1200, 2400, 3600, 3600):
        res = usage._through_cache("antigravity", lock, 60, expired, False)
        assert res["status"] == "auth_expired"
        assert res["failure_kind"] == "stale-token"
        assert usage._parse_ts(res["retry_at"]) == clock[0] + timedelta(seconds=delay)
        count = len(calls)
        clock[0] += timedelta(seconds=delay - 1)
        assert usage._through_cache("antigravity", lock, 60, expired, False) == res
        assert len(calls) == count
        clock[0] += timedelta(seconds=1)

    # 수동 새로고침(refresh=True)은 백오프 중에도 즉시 재확인한다(_FORCE_MIN_INTERVAL 뒤)
    count = len(calls)
    clock[0] += timedelta(seconds=4)
    usage._through_cache("antigravity", lock, 60, expired, True)
    assert len(calls) == count + 1

    # 성공으로 회복하면 백오프 이력이 초기화된다
    clock[0] += timedelta(seconds=4)
    ok = usage._through_cache("antigravity", lock, 60, lambda: {"status": "ok", "windows": []}, True)
    assert ok["status"] == "ok"
    assert "antigravity" not in usage._failure_backoff


def test_signing_in_ends_the_wait_for_that_vendor_only(clock):
    lock = Lock()
    antigravity = ("antigravity", "acct:config:0:antigravity:work:source")
    for key in (*antigravity, "codex"):
        usage._through_cache(key, lock, 60, lambda: {"status": "auth_expired", "failure_kind": "stale-token", "windows": []}, False)
    agent_login.auth_changed("agy", "antigravity", {})
    read = {key: usage._through_cache(key, lock, 60, lambda: {"status": "ok", "windows": []}, False)["status"] for key in (*antigravity, "codex")}
    assert read == {**dict.fromkeys(antigravity, "ok"), "codex": "auth_expired"}


def test_a_lookup_that_began_signed_out_does_not_postpone_the_next_one(clock):
    lock = Lock()

    def signs_in_meanwhile():
        agent_login.auth_changed("agy", "antigravity", {})
        return {"status": "auth_expired", "failure_kind": "stale-token", "windows": []}

    usage._through_cache("antigravity", lock, 60, signs_in_meanwhile, False)
    assert usage._through_cache("antigravity", lock, 60, lambda: {"status": "ok", "windows": []}, False)["status"] == "ok"


def test_network_failure_backs_off_background_polls_across_providers(clock):
    lock = Lock()
    calls = []

    def net_fail():
        calls.append(clock[0])
        return {"status": "error", "failure_kind": "network", "error": "lookup failed", "windows": []}

    for delay in (120, 240, 480, 960, 1920, 3600, 3600):
        res = usage._through_cache("claude", lock, 60, net_fail, False)
        assert usage._parse_ts(res["retry_at"]) == clock[0] + timedelta(seconds=delay)
        count = len(calls)
        clock[0] += timedelta(seconds=delay - 1)
        assert usage._through_cache("claude", lock, 60, net_fail, False) == res
        assert len(calls) == count
        clock[0] += timedelta(seconds=1)

    # 자격 파일 변경(cache_valid() == False)은 백오프를 즉시 뚫고 재확인한다
    count = len(calls)
    res = usage._through_cache("claude", lock, 60, lambda: {"status": "ok", "windows": []}, False,
                               cache_valid=lambda: False)
    assert res["status"] == "ok"
    assert "claude" not in usage._failure_backoff
    assert len(calls) == count


def test_antigravity_history_present_with_expired_account_still_backs_off(clock):
    """로컬 history.jsonl 이 있어 status='ok' 여도 account_status='auth_expired' 이면 백오프한다."""
    lock = Lock()
    calls = []

    def agy_fail():
        calls.append(clock[0])
        return {"status": "ok", "account_status": "auth_expired", "failure_kind": "stale-token",
                "account_error": "Sign in to Antigravity again", "windows": []}

    first = usage._through_cache("antigravity", lock, 60, agy_fail, False)
    assert usage._parse_ts(first["retry_at"]) == clock[0] + timedelta(seconds=300)
    clock[0] += timedelta(seconds=120)
    assert usage._through_cache("antigravity", lock, 60, agy_fail, False) == first
    assert len(calls) == 1


def test_no_browser_env_and_run_sync_prevent_interactive_oauth(monkeypatch):
    import os
    import subprocess
    from backend import _winexec, availability
    from backend.executor.adapters import cli_common

    env = cli_common.no_browser_env({"PATH": "x"})
    assert env["NO_BROWSER"] == "1"
    assert env["BROWSER"] == ""
    assert env["GIT_TERMINAL_PROMPT"] == "0"

    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    probe_env = availability._probe_env(["agy", "models"])
    assert probe_env["NO_BROWSER"] == "1"
    assert probe_env["BROWSER"] == ""
    assert "SSH_CONNECTION" not in probe_env
    assert probe_env[cli_common.AGY_SELF_UPDATE_ENV] == "true"

    seen: dict = {}

    class FakeStdin:
        closed = False

        def close(self):
            self.closed = True

    class FakeProc:
        def __init__(self, args, **kwargs):
            import io

            seen["args"] = args
            seen["kwargs"] = kwargs
            self.stdin = FakeStdin()
            self.stdout = io.BytesIO(b"ok")
            self.stderr = io.BytesIO(b"")
            self.returncode = 0
            self.pid = 1234

        def wait(self, timeout=None):
            seen["stdin_closed_before_wait"] = self.stdin.closed
            return self.returncode

    monkeypatch.setattr(cli_common._winexec.ProcessTree, "attach", classmethod(lambda cls, pid: None))
    monkeypatch.setattr(cli_common.subprocess, "Popen", FakeProc)
    proc = cli_common.run_sync(["agy", "-p", "/usage"], timeout=5.0, env=env, console=False)
    assert proc.returncode == 0
    assert seen["kwargs"]["stdin"] is subprocess.PIPE
    assert seen["stdin_closed_before_wait"] is True
    if os.name == "nt":
        assert seen["kwargs"]["creationflags"] == _winexec.DETACHED
    else:
        assert seen["kwargs"].get("start_new_session") is True

    seen.clear()
    assert cli_common.run_sync(["cursor-agent", "status"], timeout=5.0, env=env).returncode == 0
    if os.name == "nt":
        assert seen["kwargs"]["creationflags"] == _winexec.NO_WINDOW
    else:
        assert "start_new_session" not in seen["kwargs"]


def test_fetch_antigravity_quota_passes_no_browser_env_and_classifies_failures(monkeypatch):
    import json
    import subprocess
    from backend.executor.adapters import cli_common

    captured_env: list[dict] = []
    consoles: list[bool] = []
    responses = [
        subprocess.CompletedProcess(
            ["agy"], 1,
            stdout=json.dumps({"status": "ERROR", "error": "authentication failed or timed out"}),
            stderr="Error: authentication required. Run 'agy.exe' to log in, then retry. https://accounts.google.com/o/oauth2/auth?token=SECRET123",
        ),
        subprocess.CompletedProcess(
            ["agy"], 1,
            stdout="",
            stderr="lookup oauth2.googleapis.com: no such host",
        ),
        subprocess.CompletedProcess(
            ["agy"], 1,
            stdout="",
            stderr="HTTP 429 too many requests",
        ),
    ]

    def fake_run(args, *, timeout, env=None, cwd=None, console=True):
        captured_env.append(dict(env or {}))
        consoles.append(console)
        return responses.pop(0)

    monkeypatch.setattr(usage.shutil, "which", lambda name: "C:\\bin\\agy.exe")
    monkeypatch.setattr(cli_common, "run_sync", fake_run)

    # 1. 인증 만료 -> auth_expired + stale-token, 원문/URL/토큰 누출 없음
    auth_res = usage.antigravity_account()
    assert auth_res["status"] == "auth_expired"
    assert auth_res["failure_kind"] == "stale-token"
    assert "SECRET123" not in str(auth_res) and "accounts.google.com" not in str(auth_res)
    assert captured_env[0]["NO_BROWSER"] == "1"
    assert captured_env[0]["BROWSER"] == ""
    assert consoles == [False]
    assert captured_env[0][cli_common.AGY_SELF_UPDATE_ENV] == "true"

    # 2. DNS / 네트워크 실패 -> error + network
    net_res = usage.antigravity_account()
    assert net_res["status"] == "error"
    assert net_res["failure_kind"] == "network"
    assert "oauth2.googleapis.com" not in str(net_res)

    # 3. 429 -> error + rate-limited
    rl_res = usage.antigravity_account()
    assert rl_res["status"] == "error"
    assert rl_res["failure_kind"] == "rate-limited"

    # 4. history 유무와 관계없이 계정 행이 auth_expired / stale-token 으로 내려온다
    monkeypatch.setattr(usage, "_agy_history_paths", lambda: [])
    monkeypatch.setattr(usage, "antigravity_account", lambda: auth_res)
    u = usage.antigravity_usage()
    assert u["status"] == "auth_expired"
    assert u["failure_kind"] == "stale-token"
    acct = usage._default_account("antigravity", u, None, None)
    assert acct["status"] == "auth_expired"
    assert acct["failure_kind"] == "stale-token"


def test_effective_ttl_follows_configured_poll_interval(monkeypatch):
    from backend import storage

    monkeypatch.setattr(storage, "usage_poll_interval", lambda: 60)
    assert usage._effective_ttl("antigravity") == 60.0
    assert usage._effective_ttl("codex") == 30.0
    monkeypatch.setattr(storage, "usage_poll_interval", lambda: 300)
    assert usage._effective_ttl("antigravity") == 300.0
    assert usage._effective_ttl("codex") == 300.0
    monkeypatch.setattr(usage, "_TTL", {**usage._TTL, "claude": 0})
    assert usage._effective_ttl("claude") == 0


def test_disabled_providers_skip_usage_snapshot_and_background_auth_probes(
    tmp_path, monkeypatch, unsealed_usage_snapshot
):
    """providerInstances.<id>.enabled=false · chat-engines.json · roster · models.json 이 사용량 폴링과
    백그라운드 인증 프로브를 재시작 없이 즉시 멈추고 다시 켜면 즉시 재개하는지 확인한다."""
    import json
    import os
    import subprocess
    from backend import availability, storage

    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "models.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)

    engine_home = tmp_path / "engine"
    settings_path = engine_home / "userdata" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    monkeypatch.setenv("NABLA_ENGINE_HOME", str(engine_home))

    calls = {"antigravity": 0, "claude": 0}
    empty_ok = lambda force=False: {"status": "no_data", "windows": [], "as_of": None}
    monkeypatch.setattr(usage, "claude_usage", lambda force=False: (calls.__setitem__("claude", calls["claude"] + 1) or {"status": "ok", "windows": [], "as_of": None}))
    monkeypatch.setattr(usage, "codex_usage", empty_ok)
    monkeypatch.setattr(usage, "kimi_usage", empty_ok)
    monkeypatch.setattr(usage, "_grok_provider", lambda force=False, **_k: empty_ok())
    monkeypatch.setattr(usage, "antigravity_usage", lambda force=False: (calls.__setitem__("antigravity", calls["antigravity"] + 1) or {"status": "ok", "windows": [], "as_of": None}))
    from backend import usage_sources
    monkeypatch.setattr(usage_sources, "cursor_usage", empty_ok)
    monkeypatch.setattr(usage_sources, "gemini_usage", empty_ok)

    # 1. providerInstances.antigravity.enabled=false -> antigravity 스킵, claude 정상 조회
    settings_path.write_text(json.dumps({
        "providerInstances": {
            "antigravity": {"driver": "antigravity", "enabled": False},
            "nabla-del": {"driver": "claudeAgent", "enabled": False},
        }
    }), encoding="utf-8")
    assert usage.disabled_providers() == {"antigravity"}
    snap = usage.snapshot(refresh=True)
    assert calls["antigravity"] == 0
    assert calls["claude"] == 1
    assert snap["providers"]["antigravity"]["disabled"] is True
    assert snap["providers"]["antigravity"]["status"] == "no_data"

    # 2. 백그라운드 인증 프로브(`background_reads`)도 비활성 프로바이더(agy)를 건너뛴다
    probe_calls: list[list[str]] = []

    def fake_probe(cmd, *, timeout=None):
        probe_calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="gemini-3\tGemini 3\n", stderr="")

    monkeypatch.setattr(availability, "_run_auth_probe", fake_probe)
    agy_entry = {
        "id": "antigravity", "interface": "cli", "command": "agy",
        "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": "not logged in"},
    }
    with availability.background_reads():
        assert availability.auth_probe_state(agy_entry) is None
    assert probe_calls == []
    # 포그라운드 확인은 그대로 동작한다
    assert availability.auth_probe_state(agy_entry) is True
    assert probe_calls == [["agy", "models"]]

    # 3. settings.json 에서 다시 켜면 즉시 재개된다(재시작 없음)
    settings_path.write_text(json.dumps({
        "providerInstances": {"antigravity": {"driver": "antigravity", "enabled": True}}
    }), encoding="utf-8")
    assert "antigravity" not in usage.disabled_providers()
    snap2 = usage.snapshot(refresh=True)
    assert calls["antigravity"] == 1
    assert snap2["providers"]["antigravity"].get("disabled") is None

    # 4. config/chat-engines.json 이 더 최근이면 그쪽 스위치(끔)가 이긴다
    ce_path = tmp_path / "config" / "chat-engines.json"
    ce_path.parent.mkdir(parents=True, exist_ok=True)
    ce_path.write_text(json.dumps({"schema": 1, "engines": {"antigravity": {"enabled": False}}}), encoding="utf-8")
    newer_ns = settings_path.stat().st_mtime_ns + 2_000_000_000
    os.utime(ce_path, ns=(newer_ns, newer_ns))
    assert "antigravity" in usage.disabled_providers()

    # 5. roster 에이전트가 전부 enabled: false 면 비활성, 하나라도 켜져 있으면 활성
    ce_path.unlink()
    settings_path.unlink()
    (reg / "roster" / "agy.json").write_text(
        json.dumps({"id": "agy", "runtime": "cli", "enabled": False, "engine": {"command": "agy"}}),
        encoding="utf-8",
    )
    assert "antigravity" in usage.disabled_providers()
    (reg / "roster" / "agy.json").write_text(
        json.dumps({"id": "agy", "runtime": "cli", "enabled": True, "engine": {"command": "agy"}}),
        encoding="utf-8",
    )
    assert "antigravity" not in usage.disabled_providers()

    # 6. models.json 의 기본 CLI 엔트리가 전부 available: false 면 비활성
    (reg / "models.json").write_text(
        json.dumps([{"id": "antigravity", "interface": "cli", "command": "agy", "available": False}]),
        encoding="utf-8",
    )
    assert "antigravity" in usage.disabled_providers()
