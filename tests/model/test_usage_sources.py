"""새 공급자 계약을 가짜 자격·응답으로 검사한다. 사용자 파일과 네트워크는 읽지 않는다."""
import base64
import hashlib
import json
import sqlite3
import time
import urllib.error
import importlib.util

import pytest
from _optional import has

from backend import usage, usage_sources as src


def jwt(claims):
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "e30." + payload + ".signature"


def plant(tmp_path, monkeypatch, vendor, doc):
    path = tmp_path / (vendor + ".json")
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(src, "credential_paths", lambda name: [path] if name == vendor else [])
    return path


def cursor_doc():
    # 독립적으로 지어낸 숫자이며 이 기계의 실측값을 픽스처에 복제하지 않는다.
    return {"membershipType": "sample-plan", "billingCycleEnd": "2027-03-04T01:00:00Z",
            "individualUsage": {"plan": {"enabled": True, "totalPercentUsed": 23.1,
                                        "autoPercentUsed": 6.4, "apiPercentUsed": 91.2},
                                "onDemand": {"enabled": False, "used": 375}}}


def test_cursor_parser_preserves_distinct_windows_and_cents():
    value = src.parse_cursor(cursor_doc())
    assert value["status"] == "ok" and value["plan"] == "sample-plan"
    assert [(w["id"], w["percent"]) for w in value["windows"]] == [
        ("included", 23.1), ("auto", 6.4), ("api", 91.2)]
    assert value["windows"][1]["scope_families"] == ["auto"]
    assert all(w["resets_at"] == "2027-03-04T01:00:00Z" for w in value["windows"])
    assert value["on_demand"] == {"enabled": False, "spent_usd": 3.75}


@pytest.mark.parametrize("doc", [{}, {"individualUsage": []}, {"individualUsage": {"plan": [1]}},
                                   {"individualUsage": {"plan": {"enabled": True, "totalPercentUsed": True,
                                                             "autoPercentUsed": float("nan")}}}])
def test_missing_cursor_values_are_unknown_not_zero(doc):
    value = src.parse_cursor(doc)
    assert value["status"] == "no_data" and value["windows"] == []
    assert value["on_demand"]["spent_usd"] is None


def test_unlimited_cursor_has_no_finite_quota():
    doc = cursor_doc()
    doc["isUnlimited"] = True
    value = src.parse_cursor(doc)
    assert value["status"] == "ok" and value["unlimited"] and not value["windows"]


def test_cursor_cookie_uses_escaped_subject_and_never_exposes_token(tmp_path, monkeypatch):
    token = jwt({"sub": "user/a@example.invalid", "exp": time.time() + 3600})
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": token})
    calls = []
    monkeypatch.setattr(src, "_request", lambda url, headers: calls.append((url, headers)) or cursor_doc())
    value = src.cursor_usage()
    assert calls[0][0] == "https://cursor.com/api/usage-summary"
    assert calls[0][1]["Cookie"] == "WorkosCursorSessionToken=user%2Fa%40example.invalid%3A%3A" + token
    assert token not in json.dumps(value) and "Cookie" not in json.dumps(value)


@pytest.mark.parametrize("claims", [{"sub": "u", "exp": 1}, {}, {"sub": []}])
def test_invalid_or_expired_cursor_never_calls_endpoint(tmp_path, monkeypatch, claims):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt(claims)})
    monkeypatch.setattr(src, "_request", lambda *a: pytest.fail("invalid token sent"))
    assert src.cursor_usage()["status"] == "auth_expired"


@pytest.mark.parametrize("code,status,kind", [(401, "auth_expired", "stale-token"),
                                             (429, "error", "rate-limited")])
def test_cursor_http_failure_is_sanitized(tmp_path, monkeypatch, code, status, kind):
    token = jwt({"sub": "u"})
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": token})
    def fail(*args):
        raise urllib.error.HTTPError("https://cursor.com", code, token, {"Retry-After": "125"}, None)
    monkeypatch.setattr(src, "_request", fail)
    value = src.cursor_usage()
    assert value["status"] == status and value["failure_kind"] == kind
    assert token not in json.dumps(value)
    if code == 429:
        assert usage._parse_ts(value["retry_at"]) is not None


def test_desktop_sqlite_fallback_is_read_only(tmp_path, monkeypatch):
    path = tmp_path / "state.vscdb"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
        token = jwt({"sub": "desktop-test", "exp": time.time() + 3600})
        db.execute("INSERT INTO ItemTable VALUES (?, ?)", ("cursorAuth/accessToken", token))
    before = path.read_bytes()
    monkeypatch.setattr(src, "credential_paths", lambda vendor: [tmp_path / "absent.json", path])
    assert src._cursor_token() == token
    assert path.read_bytes() == before


def test_missing_credentials_do_not_call_network(monkeypatch):
    monkeypatch.setattr(src, "_request", lambda *a: pytest.fail("missing credentials sent"))
    for fn in (src.cursor_usage, src.gemini_usage, src.grok_billing):
        value = fn()
        assert value["status"] == "no_auth" and value["error"] == "Not connected"


def test_gemini_quota_and_grok_credits_are_distinct(tmp_path, monkeypatch):
    plant(tmp_path, monkeypatch, "gemini", {"access_token": "gemini-sentinel"})
    monkeypatch.setattr(src, "_request", lambda *a: {"cloudaicompanionProject": "sample-project", "buckets": [{"modelId": "sample", "remainingFraction": .7,
                                                              "resetTime": "2027-01-01T00:00:00Z"}]})
    assert src.gemini_usage()["windows"][0]["percent"] == pytest.approx(30)
    # 실제 `auth.json` 의 칸 이름(1.0.116, 2026-12-25 실측). 다른 회사가 낸 칸은 `test_grok_build_cli.py` 가 본다
    plant(tmp_path, monkeypatch, "grok", {"cursor::session": {"key": "other-sentinel"}, "https://auth.x.ai::client": {"key": "grok-sentinel"}})
    sent = []
    monkeypatch.setattr(src, "_request", lambda *a: sent.append(a) or {"config": {"prepaidBalance": {"val": 27}}})
    value = src.grok_billing()
    assert [headers for _url, headers in sent] == [{"Authorization": "Bearer grok-sentinel"}]
    assert value["balance_credits"] == 27 and value["windows"] == []
    assert "usd" not in json.dumps(value) and "grok-sentinel" not in json.dumps(value)


def test_claude_feed_is_bound_to_sign_in_and_preferred(tmp_path, monkeypatch):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "claude-sentinel"}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: path)
    monkeypatch.setattr(usage, "_claude_feed", None)
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_fetch_claude_usage", lambda token: pytest.fail("fresh feed called OAuth"))
    feed = {"five_hour": {"used_percentage": 32, "resets_at": 1900000000},
            "seven_day_fable": {"used_percentage": 83, "resets_at": 1900000000},
            "prompt": "DO-NOT-STORE"}
    with pytest.raises(ValueError, match="sign-in"):
        usage.accept_claude_rate_limits(feed, "wrong")
    usage.accept_claude_rate_limits(feed, hashlib.sha256(b"claude-sentinel").hexdigest())
    value = usage.claude_usage()
    assert value["source"] == "Claude Code statusLine rate_limits"
    assert len(value["windows"]) == 1  # 공식 statusLine 계약 밖의 seven_day_fable은 받지 않는다.
    assert "DO-NOT-STORE" not in json.dumps(value) and "claude-sentinel" not in json.dumps(value)
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "other"}}), encoding="utf-8")
    assert usage._fresh_claude_feed() is None


def test_claude_feed_expires_without_resetting_backoff(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_claude_identity_stamp", lambda: "stamp")
    monkeypatch.setattr(usage, "_claude_feed", (time.monotonic() - 121, "stamp", {}))
    assert usage._fresh_claude_feed() is None


def test_claude_feed_keeps_oauth_scopes_and_retry_after(tmp_path, monkeypatch, unsealed_usage_snapshot):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake-cli-token"}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: path)
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0)
    calls = []
    def fetch(token):
        calls.append(token)
        if len(calls) > 1:
            raise urllib.error.HTTPError("https://example.invalid", 429, "sanitized", {"Retry-After": "3600"}, None)
        return {"limits": [{"kind": "session", "percent": 8}, {"kind": "weekly_all", "percent": 19},
                {"kind": "weekly_scoped", "percent": 97, "scope": {"model": {"display_name": "Fable"}}},
                {"kind": "weekly_scoped", "percent": 11, "scope": {"model": {"display_name": "Sonnet"}}}]}
    monkeypatch.setattr(usage, "_fetch_claude_usage", fetch)
    usage._provider("claude", usage.claude_usage, True)
    failed = usage._provider("claude", usage.claude_usage, True)
    pacing = usage._rate_limit_pacing.copy()
    streaks = usage._rate_limit_streaks.copy()
    usage.accept_claude_rate_limits({"five_hour": {"used_percentage": 30, "resets_at": 1900000000},
                                    "seven_day": {"used_percentage": 40, "resets_at": 1900000000}},
                                   hashlib.sha256(b"fake-cli-token").hexdigest())
    feed = usage._provider("claude", usage.claude_usage, True)
    assert [w["percent"] for w in feed["windows"]] == [30, 40, 97, 11]
    assert all(w.get("as_of") for w in feed["windows"][2:])
    assert feed["retry_at"] == failed["retry_at"] and feed["failure_kind"] == "rate-limited"
    assert usage._cache["claude"][1] is failed
    assert usage._rate_limit_pacing == pacing and usage._rate_limit_streaks == streaks
    assert usage._quota(feed, submodel="claude-fable-5")["remaining_percent"] == 3
    assert usage._quota(feed, submodel="claude-sonnet-5")["remaining_percent"] == 60
    # 원격 조회가 락을 잡고 있어도 cached_only의 feed 합성은 기다리지 않는다.
    with usage._provider_locks["claude"]:
        assert usage.snapshot(cached_only=True)["providers"]["claude"]["windows"] == feed["windows"]
    # 자격이 다시 쓰여도 활성 Retry-After를 우회하거나 옛 자격의 범위 창을 합치지 않는다.
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake-rotated-token"}}), encoding="utf-8")
    usage.accept_claude_rate_limits({"five_hour": {"used_percentage": 30, "resets_at": 1900000000}},
                                   hashlib.sha256(b"fake-rotated-token").hexdigest())
    rotated = usage._provider("claude", usage.claude_usage, True)
    assert len(calls) == 2 and rotated["retry_at"] == failed["retry_at"]
    assert [w["id"] for w in rotated["windows"]] == ["session"]
    monkeypatch.setattr(usage, "_claude_feed", (time.monotonic() - 121, usage._claude_feed[1], usage._claude_feed[2]))
    assert usage._provider("claude", usage.claude_usage, True) is failed
    assert len(calls) == 2


def test_claude_reused_model_scope_is_not_made_fresh_by_feed():
    from datetime import datetime, timedelta, timezone
    old = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat()
    value = {"status": "ok", "as_of": usage._now_iso(), "windows": [
        {"percent": 12}, {"percent": 99, "scope_families": ["claude-fable"], "as_of": old}]}
    assert usage._quota(value, submodel="claude-fable-5")["fresh"] is False
    assert usage._quota(value, submodel="claude-sonnet-5")["fresh"] is True
    if has("backend.platform_agents"):              # Del 의 몫 계산 - 공개판에는 Del 이 없다(D663)
        from backend import platform_agents

        fable = usage._quota(value, submodel="claude-fable-5")
        assert platform_agents._quota(value, "claude-fable-5", {"quota": fable})["fresh"] is False
        assert platform_agents._quota(value, "claude-sonnet-5", {"quota": fable})["fresh"] is True


@pytest.mark.parametrize("rewrite", [False, True])
def test_fresh_feed_loads_oauth_scopes_after_restart_or_credentials_rewrite(tmp_path, monkeypatch,
                                                                         unsealed_usage_snapshot, rewrite):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake-before"}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: path)
    calls = []
    def fetch(token):
        calls.append(token)
        return {"limits": [{"kind": "session", "percent": 8}, {"kind": "weekly_all", "percent": 19},
                {"kind": "weekly_scoped", "percent": 97, "scope": {"model": {"display_name": "Fable"}}}]}
    monkeypatch.setattr(usage, "_fetch_claude_usage", fetch)
    if rewrite:
        usage._provider("claude", usage.claude_usage, False)
        # 실패나 TTL 만료 없이 자격 파일을 다시 써도 현재 자격의 OAuth를 다시 읽어야 한다.
        path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake-after-rewrite"}}), encoding="utf-8")
    feed = {"five_hour": {"used_percentage": 30, "resets_at": 1900000000},
            "seven_day": {"used_percentage": 40, "resets_at": 1900000000}}
    token = b"fake-after-rewrite" if rewrite else b"fake-before"
    usage.accept_claude_rate_limits(feed, hashlib.sha256(token).hexdigest())
    # 채팅의 cached_only 경로는 새 프로세스에서도 조회하지 않는다.
    before = len(calls)
    usage.snapshot(cached_only=True)
    assert len(calls) == before
    value = usage._provider("claude", usage.claude_usage, False)
    assert calls == (["fake-before", "fake-after-rewrite"] if rewrite else ["fake-before"])
    assert [w["percent"] for w in value["windows"]] == [30, 40, 97]
    quota = usage._quota(value, submodel="claude-fable-5-1")
    assert quota["remaining_percent"] == 3 and quota["fresh"]
    assert usage._cache["claude"][1]["source"] == "Anthropic OAuth usage API"
    usage._provider("claude", usage.claude_usage, True)
    assert len(calls) == before + 1  # 신선한 OAuth는 수동 Refresh 최소 간격을 지킨다.


def test_fresh_feed_periodically_refreshes_oauth_without_promoting_old_scopes(tmp_path, monkeypatch,
                                                                           unsealed_usage_snapshot):
    from datetime import datetime, timedelta, timezone
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake-token"}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: path)
    clock = [1000.0]
    start = datetime(2026, 10, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(usage.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(usage, "_now_iso", lambda: (start + timedelta(seconds=clock[0] - 1000)).isoformat())
    calls = []
    monkeypatch.setattr(usage, "_fetch_claude_usage", lambda token: calls.append(token) or {
        "limits": [{"kind": "weekly_scoped", "percent": 97 if len(calls) == 1 else 62,
                    "scope": {"model": {"display_name": "Fable"}}}]})
    feed = {"five_hour": {"used_percentage": 30, "resets_at": 1900000000}}
    usage.accept_claude_rate_limits(feed, hashlib.sha256(b"fake-token").hexdigest())
    first = usage._provider("claude", usage.claude_usage, False)
    clock[0] += 30
    usage.accept_claude_rate_limits(feed, hashlib.sha256(b"fake-token").hexdigest())
    cached = usage._provider("claude", usage.claude_usage, False)
    assert len(calls) == 1 and cached["windows"][1]["as_of"] == first["windows"][1]["as_of"]
    clock[0] += usage._TTL["claude"]
    usage.accept_claude_rate_limits(feed, hashlib.sha256(b"fake-token").hexdigest())
    refreshed = usage._provider("claude", usage.claude_usage, False)
    assert len(calls) == 2 and refreshed["windows"][1]["percent"] == 62
    assert refreshed["windows"][1]["as_of"] == usage._now_iso()


@pytest.mark.parametrize("discovered,fallback,expected", [("cli-project", "env-project", "cli-project"),
                                                         (None, "env-project", "env-project"), (None, None, None)])
def test_gemini_requires_a_resolved_project(tmp_path, monkeypatch, discovered, fallback, expected):
    plant(tmp_path, monkeypatch, "gemini", {"access_token": "fake-gemini-token"})
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT_ID", raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", fallback or "")
    calls = []
    def request(url, headers, body):
        calls.append((url, body))
        if url.endswith(":loadCodeAssist"):
            return {"cloudaicompanionProject": discovered}
        assert body == {"project": expected} and expected
        return {"buckets": [{"modelId": "sample", "remainingFraction": .25}]}
    monkeypatch.setattr(src, "_request", request)
    value = src.gemini_usage()
    assert len(calls) == (2 if expected else 1)
    assert value["status"] == ("ok" if expected else "no_data")
    assert "fake-gemini-token" not in json.dumps(value)


@pytest.mark.parametrize("kind", ["missing-credentials", "rate-limited"])
def test_grok_billing_failure_does_not_throttle_log_meter(monkeypatch, kind):
    calls = []
    monkeypatch.setattr(usage, "_TTL", {**usage._TTL, "grok": 0})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0)
    def billing():
        calls.append("billing")
        return {"status": "no_auth" if kind == "missing-credentials" else "error", "failure_kind": kind}
    monkeypatch.setattr(src, "grok_billing", billing)
    def logs(force=False):
        calls.append("logs")
        return {"status": "ok", "requests_today": calls.count("logs"), "windows": []}
    monkeypatch.setattr(usage, "grok_usage", logs)
    first = usage._provider("grok", usage._grok_provider, True)
    second = usage._provider("grok", usage._grok_provider, True)
    assert first["requests_today"] == 1 and second["requests_today"] == 2
    assert "failure_kind" not in second and "retry_at" not in second
    assert second["billing"]["failure_kind"] == kind
    if kind == "rate-limited":
        assert calls.count("billing") == 1 and second["billing"].get("retry_at")


@pytest.mark.parametrize("submodel,remaining", [("auto", 76.9), ("cursor-api", 0), (None, 76.9)])
def test_cursor_api_pool_does_not_drive_auto_quota(submodel, remaining):
    doc = cursor_doc()
    doc["individualUsage"]["plan"]["apiPercentUsed"] = 100
    value = {**src.parse_cursor(doc), "as_of": usage._now_iso()}
    quota = usage._quota(value, submodel=submodel)
    assert quota["remaining_percent"] == pytest.approx(remaining)
    assert len(quota["all_windows"]) == 3
    assert any(w["id"] == "api" for w in quota["windows"]) is (submodel == "cursor-api")


def test_wsl_identity_does_not_inherit_windows_quota():
    doc = {"id": "claude-ubuntu", "runtime": "cli", "engine": {"command": "claude", "wsl_distro": "Ubuntu"}}
    assert usage._provider_id(doc, {}) is None and usage.agent_email(doc, {}) is None


def test_statusline_forwarder_sends_only_quota_fields_to_loopback(tmp_path, monkeypatch):
    from _paths import REPO_ROOT
    spec = importlib.util.spec_from_file_location("statusline_test", REPO_ROOT / "scripts/claude_usage_statusline.py")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    monkeypatch.setenv("NABLA_API_URL", "http://127.0.0.1:19000")
    monkeypatch.setenv("NABLA_API_TOKEN", "local-api-sentinel")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "cli-sentinel"}}), encoding="utf-8")
    requests = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, size): return b"{}"
    class Opener:
        def open(self, req, timeout):
            requests.append(req)
            assert timeout == 1
            return Response()
    monkeypatch.setattr(helper.urllib.request, "build_opener", lambda handler: Opener())
    data = {"prompt": "PRIVATE", "transcript_path": "PRIVATE", "rate_limits": {
        "five_hour": {"used_percentage": 32, "resets_at": 1900000000, "extra": "PRIVATE"},
        "unknown": {"secret": "PRIVATE"}}}
    helper.forward(data)
    body = json.loads(requests[0].data)
    assert body["rate_limits"] == {"five_hour": {"used_percentage": 32, "resets_at": 1900000000}}
    assert body["credential_fingerprint"] == hashlib.sha256(b"cli-sentinel").hexdigest()
    assert "PRIVATE" not in requests[0].data.decode() and "cli-sentinel" not in requests[0].data.decode()
    monkeypatch.setenv("NABLA_API_URL", "https://remote.example.invalid")
    helper.forward(data)
    assert len(requests) == 1
