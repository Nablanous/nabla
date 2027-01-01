"""Claude 403 계정 상태 분류(plan-inactive · refused), closed 전달, 라우팅 차단 시험."""
from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from threading import Lock

import pytest

from backend import agent_profiles, assignment, chat_engines, roster, usage, usage_ledger, usage_sources


_SYNTH_TOKEN = "synthetic-oauth-token-only"
_BODY_SECRET = "SENTINEL-body-text-must-not-leak"


def _write_claude_creds(tmp_path, **more):
    creds = tmp_path / ".credentials.json"
    oauth = {"subscriptionType": "max", "rateLimitTier": "default_claude_max_5x", **more}
    oauth["accessToken"] = _SYNTH_TOKEN
    creds.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")
    return creds


def _http_error(code: int, body: bytes | str | None = None, retry_after: int | None = None):
    headers = {}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    fp = None
    if body is not None:
        raw = body.encode("utf-8") if isinstance(body, str) else body
        fp = io.BytesIO(raw)
    return urllib.error.HTTPError("https://example.invalid/usage", code, f"HTTP {code}", headers, fp)


def _run_claude_with(monkeypatch, tmp_path, exc):
    creds = _write_claude_creds(tmp_path)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)

    def fail(_token):
        raise exc

    monkeypatch.setattr(usage, "_fetch_claude_usage", fail)
    return usage.claude_usage(force=True)


def test_claude_403_distinguishes_plan_inactive_from_unknown_refused(tmp_path, monkeypatch):
    known = json.dumps({
        "type": "error",
        "error": {
            "type": "permission_error",
            "message": f"OAuth authentication is currently not allowed {_BODY_SECRET}",
            "details": {"error_code": "oauth_not_allowed_for_organization"},
        },
    })
    out = _run_claude_with(monkeypatch, tmp_path, _http_error(403, known))
    assert out["status"] == "error"
    assert out["failure_kind"] == "plan-inactive"
    assert out["error"] == "HTTP 403"
    assert out["windows"] == []
    assert _BODY_SECRET not in json.dumps(out)
    assert "OAuth authentication" not in json.dumps(out)

    # details 없이 error.error_code 만 있는 경우도 알아본다
    fallback = json.dumps({
        "type": "error",
        "error": {"error_code": "oauth_not_allowed_for_organization", "message": _BODY_SECRET},
    })
    out_fb = _run_claude_with(monkeypatch, tmp_path, _http_error(403, fallback))
    assert out_fb["status"] == "error" and out_fb["failure_kind"] == "plan-inactive"
    assert _BODY_SECRET not in json.dumps(out_fb)

    # 모르는 error_code · 본문 없음 · 빈 본문 · 깨진 JSON · 4KB 넘겨 잘린 JSON 은 모두 refused
    oversized = json.dumps({
        "type": "error",
        "error": {
            "message": "x" * 5000,
            "details": {"error_code": "oauth_not_allowed_for_organization"},
        },
    })
    for body in (
        json.dumps({"error": {"details": {"error_code": "some_other_code"}, "message": _BODY_SECRET}}),
        None,
        "",
        "{broken json",
        oversized,
    ):
        got = _run_claude_with(monkeypatch, tmp_path, _http_error(403, body))
        assert got["status"] == "error", body
        assert got["failure_kind"] == "refused", body
        assert got["error"] == "HTTP 403"
        assert got["windows"] == []
        assert _BODY_SECRET not in json.dumps(got)

    # 401 은 그대로 auth_expired / stale-token, 429 는 그대로 rate-limited
    unauth = _run_claude_with(monkeypatch, tmp_path, _http_error(401))
    assert unauth["status"] == "auth_expired" and unauth["failure_kind"] == "stale-token"
    rl = _run_claude_with(monkeypatch, tmp_path, _http_error(429, retry_after=90))
    assert rl["status"] == "error" and rl["failure_kind"] == "rate-limited" and rl.get("retry_at")


def test_a_rested_claude_account_is_unread_and_not_asked(tmp_path, monkeypatch):
    """기한이 지난 토큰은 CLI 가 다음에 돌 때 새로 받는다 - 로그인 만료라고 말하지 않고, 답이 401 뿐인 물음도 보내지 않는다."""
    asked = []

    def refuse(token):
        asked.append(token)
        raise _http_error(401)

    monkeypatch.setattr(usage, "_fetch_claude_usage", refuse)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: tmp_path / ".credentials.json")
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_failure_backoff", {})
    _write_claude_creds(tmp_path, expiresAt=1_000)                       # 1970 년
    out = usage.claude_usage(force=True)
    assert (out["status"], out["failure_kind"], out["windows"], out["plan"]) == ("no_data", "idle-token", [], "max")
    assert asked == [] and usage._backoff_kind(out) is None              # 물러서지 않으니 새 토큰은 다음 읽기에서 바로 쓰인다
    before = {"status": "ok", "windows": [{"id": "session", "percent": 20}], "as_of": usage._now_iso()}
    assert usage._with_last_ok(out, before)["last_ok"]["windows"] == before["windows"]

    monkeypatch.setattr(usage, "_cache", {})
    _write_claude_creds(tmp_path, expiresAt=9_999_999_999_999)           # 2286 년 - 아직 산 토큰을 거절했다면 로그인이 끝난 것이다
    out = usage.claude_usage(force=True)
    assert (out["status"], out["failure_kind"]) == ("auth_expired", "stale-token") and len(asked) == 1


def test_kimi_403_keeps_existing_auth_expired_behavior(tmp_path, monkeypatch):
    creds = tmp_path / "kimi.json"
    doc = {"expires_at": 9999999999}
    doc["access_token"] = _SYNTH_TOKEN
    creds.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda _t: (_ for _ in ()).throw(_http_error(403)))
    out = usage.kimi_account()
    assert out["status"] == "auth_expired" and out["failure_kind"] == "stale-token"


@pytest.mark.parametrize("kind", ["plan-inactive", "refused"])
def test_plan_inactive_and_refused_drop_last_ok_and_use_auth_backoff(monkeypatch, kind):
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
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)

    lock = Lock()
    ok = {"status": "ok", "windows": [{"id": "session", "percent": 20}], "as_of": now[0].isoformat()}
    usage._through_cache("claude", lock, 60, lambda: ok, False)
    now[0] += timedelta(seconds=61)

    calls = []

    def fail():
        calls.append(now[0])
        return {"status": "error", "failure_kind": kind, "error": "HTTP 403", "windows": [], "as_of": now[0].isoformat()}

    for delay in (300, 600, 1200):
        res = usage._through_cache("claude", lock, 60, fail, False)
        assert "last_ok" not in res
        assert usage._parse_ts(res["retry_at"]) == now[0] + timedelta(seconds=delay)
        seen = len(calls)
        now[0] += timedelta(seconds=delay - 1)
        assert usage._through_cache("claude", lock, 60, fail, False) == res
        assert len(calls) == seen
        now[0] += timedelta(seconds=1)

    # 수동 refresh 는 백오프를 넘어 즉시 재확인한다
    seen = len(calls)
    usage._through_cache("claude", lock, 60, fail, True)
    assert len(calls) == seen + 1


def test_clean_listing_and_snapshot_propagate_closed_with_optional_plan_reason(tmp_path, monkeypatch, unsealed_usage_snapshot):
    until = "2026-12-31T09:00:00Z"
    cleaned = chat_engines._clean_listing({
        "drivers": [],
        "instances": [
            {"instanceId": "claudeAgent", "driver": "claudeAgent", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "closed": {"why": "refused", "until": None, "because": "plan"}},
            {"instanceId": "codex", "driver": "codex", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "closed": {"why": "refused", "until": None, "because": "unknown-value"}},
            {"instanceId": "kimi", "driver": "kimi", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "closed": {"why": "limit", "until": until}},
        ],
    })
    by_id = {i["instanceId"]: i["closed"] for i in cleaned["instances"]}
    assert by_id["claudeAgent"] == {"why": "refused", "until": None, "because": "plan"}
    assert by_id["codex"] == {"why": "refused", "until": None}
    assert by_id["kimi"] == {"why": "limit", "until": until}

    # usage.snapshot 은 accounts[] 행에 closed 를 싣고 usage_limited · resets_at 을 유지한다
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_accounts_config_path", lambda: tmp_path / "usage_accounts.json")
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(usage_ledger, "aggregate", lambda agents: {"by_agent": {}, "by_model": {}, "days": []})
    for name in ("claude", "codex", "kimi", "grok", "antigravity"):
        monkeypatch.setattr(usage, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    for name in ("gemini", "cursor"):
        monkeypatch.setattr(usage_sources, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})
    monkeypatch.setattr(roster, "list_agents", lambda: [
        {"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"command": "claude", "model_id": "claude-code"}},
        {"id": "codex", "name": "Codex", "runtime": "cli", "engine": {"command": "codex", "model_id": "codex"}},
        {"id": "kimi", "name": "Kimi", "runtime": "cli", "engine": {"command": "kimi", "model_id": "kimi"}},
    ])
    monkeypatch.setattr(usage, "_closed_accounts", lambda: {
        "claude": {"why": "refused", "until": None, "because": "plan"},
        "codex": {"why": "refused", "until": None, "because": "bogus"},
        "kimi": {"why": "limit", "until": until},
    })
    snap = usage.snapshot()
    accts = {a["id"]: a for a in snap["accounts"]}
    assert accts["claude"]["usage_limited"] is True and accts["claude"]["resets_at"] is None
    assert accts["claude"]["closed"] == {"why": "refused", "until": None, "because": "plan"}
    assert accts["codex"]["usage_limited"] is True and accts["codex"]["closed"] == {"why": "refused", "until": None}
    assert accts["kimi"]["usage_limited"] is True and accts["kimi"]["resets_at"] == until
    assert accts["kimi"]["closed"] == {"why": "limit", "until": until}


@pytest.mark.parametrize("acct_row,expected_why,expected_msg", [
    ({"id": "claude", "vendor": "claude", "status": "error", "failure_kind": "plan-inactive", "windows": []}, "plan_inactive", "Plan inactive"),
    ({"id": "claude", "vendor": "claude", "status": "error", "failure_kind": "refused", "windows": []}, "account_refused", "Access refused"),
    ({"id": "claude", "vendor": "claude", "status": "no_data", "windows": [], "closed": {"why": "refused", "until": None, "because": "plan"}}, "plan_inactive", "Plan inactive"),
    ({"id": "claude", "vendor": "claude", "status": "no_data", "windows": [], "closed": {"why": "refused", "until": None}}, "account_refused", "Access refused"),
])
def test_routing_treats_plan_inactive_and_refused_as_unusable(acct_row, expected_why, expected_msg):
    agent = {"id": "claude", "name": "Claude Code", "runtime": "cli", "enabled": True, "engine": {"command": "claude", "model_id": "claude-code"}}
    entry = {"id": "claude-code", "provider": "anthropic", "interface": "cli", "native_fanout": "none", "cli_model": "claude-sonnet-4-6", "submodels": ["claude-sonnet-4-6"]}
    snap = {
        "computed_at": "2026-10-10T12:00:00Z",
        "usage_snapshot": {
            "as_of": "2026-10-10T12:00:00Z",
            "providers": {"claude": acct_row},
            "accounts": [acct_row],
            "agents": [{"id": "claude", "provider_id": "claude", "account_id": "claude", "quota": {"known": False, "fresh": False, "windows": []}}],
        },
    }
    cap = agent_profiles._build_capacity_section(agent, entry, snap, computed_at="2026-10-10T12:00:00Z")
    assert cap["state"] == "exhausted"
    assert cap["why"] == expected_why

    profile = {
        "agent_id": "claude",
        "status": {"enabled": True, "installed": True, "signed_in": "yes", "available": True, "reason": "ok"},
        "base": {"runtime": "cli", "transport": "headless"},
        "capacity": cap,
        "models": [{"model": "claude-code", "submodel": "claude-sonnet-4-6", "billing": "subscription"}],
    }
    ok, reason = agent_profiles.is_eligible_for_recommendation(profile, profile["models"][0], declared_submodels=["claude-sonnet-4-6"])
    assert ok is False and reason == expected_why

    facts = assignment.pool_cell_facts("claude", entry=entry, node={"id": "n1", "agent_ref": "claude", "model": {"id": "claude-code", "submodel": "claude-sonnet-4-6"}},
                                       agent_doc=agent, status=profile["status"], capacity=cap)
    drop = assignment.pool_drop_reason(facts)
    assert drop is not None and drop["code"] == "capacity_exhausted" and drop["detail"] == expected_why and drop["message"] == expected_msg


def test_paired_account_switch_skips_blocked_target_and_picks_healthy_target():
    entry = {"id": "claude-code", "provider": "anthropic", "interface": "cli", "native_fanout": "none", "cli_model": "claude-sonnet-4-6", "submodels": ["claude-sonnet-4-6"]}
    exhausted_profile = {
        "agent_id": "claude",
        "base": {"harness": "claude", "runtime": "cli"},
        "capacity": {"state": "exhausted", "why": "plan_inactive", "account_id": "claude", "windows": []},
        "models": [{"model": "claude-code", "submodel": "claude-sonnet-4-6"}],
    }
    usage_snap = {
        "accounts": [
            {"id": "claude", "vendor": "claude", "status": "error", "failure_kind": "plan-inactive", "windows": []},
            {"id": "claude:bad", "vendor": "claude", "label": "Bad", "status": "error", "failure_kind": "refused", "windows": []},
            {"id": "claude:good", "vendor": "claude", "label": "Good", "status": "ok", "windows": [{"label": "Session", "percent": 15}]},
        ],
    }
    policy = {"account_pairs": [["claude", "claude:bad", "claude:good", "claude:idle"]]}
    expanded, unpaired = assignment._synthesize_paired_account_profiles(
        [(exhausted_profile, entry)], {"usage_snapshot": usage_snap}, policy,
    )
    assert unpaired == []
    switched = [p["capacity"]["account_id"] for p, _ in expanded if p.get("_account_switched")]
    assert switched == ["claude:good"]

    # 쉬던 계정의 사용량 조회가 401 이어도 후보로 남는다 - 토큰은 CLI 가 켜질 때 새로 받는다
    usage_snap["accounts"][2] = {"id": "claude:idle", "vendor": "claude", "label": "Idle", "status": "auth_expired",
                                 "failure_kind": "stale-token", "windows": []}
    expanded, _ = assignment._synthesize_paired_account_profiles(
        [(exhausted_profile, entry)], {"usage_snapshot": usage_snap}, policy,
    )
    assert [p["capacity"]["account_id"] for p, _ in expanded if p.get("_account_switched")] == ["claude:idle"]
