"""계정별 사용량(`accounts[]`) — Settings › Usage accounts 의 추가 계정 · 기본 계정의 메일 · 응답 모양 · 설정 라우트.

전부 tmp 에 가짜 자격 · 프로필을 깔고 프로바이더 함수와 벤더 호출을 바꿔 끼운다 — 이 기계의 계정을 읽지 않는다(conftest 의
`_hermetic_usage_accounts` 가 기본으로 막고, 여기서는 자기 tmp 로 다시 심는다). 메일 · 숫자는 전부 지어낸 값이다.
"""
from __future__ import annotations

import base64
import errno
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import roster, usage, usage_ledger, usage_sources
from backend.executor.adapters.isolation import cli_home_root
from backend.main import create_app
from _optional import needs

_PROVIDERS = ("claude", "codex", "kimi", "grok", "antigravity", "gemini", "cursor")
_SECRET = "SENTINEL-account-token-do-not-leak-91c2"
_FETCH_KIMI_PROFILE_EMAIL = usage._fetch_kimi_profile_email
_DEFAULT_SOURCE_OVERRIDES = usage._default_source_overrides
_KIMI_CREDS_PATH = usage._kimi_creds_path
_IDENTITY_SOURCES = usage._identity_sources


@pytest.mark.parametrize("profile", [{}, {"oauthAccount": {}}, {"oauthAccount": {"emailAddress": "invalid"}}, "broken"])
def test_default_claude_email_falls_back_when_nested_profile_has_no_email(tmp_path, monkeypatch, profile):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    creds = tmp_path / ".claude" / ".credentials.json"
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)
    _write(tmp_path / ".claude.json", {"oauthAccount": {"emailAddress": "test@example.invalid"}})
    nested = _write(creds.parent / ".claude.json", profile)
    if profile == "broken":
        nested.write_text("{invalid-json", encoding="utf-8")
    monkeypatch.setattr(usage, "_identity_sources", _IDENTITY_SOURCES)
    assert _IDENTITY_SOURCES()["claude"] == tmp_path / ".claude.json"
    assert usage.agent_email({"runtime": "cli", "engine": {"command": "claude"}}, {}) == "test@example.invalid"


def test_claude_email_prefers_home_profile_unless_missing_or_explicit_config_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    creds = tmp_path / ".claude" / ".credentials.json"
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)
    nested = _write(creds.parent / ".claude.json", {"oauthAccount": {"emailAddress": "stale-nested@example.invalid"}})
    home_profile = _write(tmp_path / ".claude.json", {"oauthAccount": {"emailAddress": "default@example.invalid"}})
    # Without CLAUDE_CONFIG_DIR, Claude CLI writes ~/.claude.json, so it must beat a stale ~/.claude/.claude.json.
    assert _IDENTITY_SOURCES()["claude"] == home_profile
    # When ~/.claude.json has no readable email, fall back to a readable nested profile.
    _write(home_profile, {})
    assert _IDENTITY_SOURCES()["claude"] == nested
    # With CLAUDE_CONFIG_DIR explicitly set, always read from that folder even if empty.
    _write(nested, {})
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(creds.parent))
    assert _IDENTITY_SOURCES()["claude"] == nested
    assert usage._read_identity("claude", nested)[0] is None


def _jwt(claims: dict) -> str:
    def part(doc: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(doc).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def _write(path: Path, doc) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _claude_creds(path: Path, token: str) -> Path:
    return _write(path, {"claudeAiOauth": {"accessToken": token, "refreshToken": _SECRET, "expiresAt": 9999999999999,
                                           "subscriptionType": "max", "rateLimitTier": "default_claude_max_5x"}})


def _codex_home(home: Path, *, email: str, plan: str, primary: float, secondary: float) -> Path:
    _write(home / "auth.json", {"tokens": {"access_token": _SECRET, "refresh_token": _SECRET, "id_token": _jwt({
        "email": email, "https://api.openai.com/auth": {"chatgpt_plan_type": plan}})}})
    day = home / "sessions" / "2026" / "10" / "10"
    day.mkdir(parents=True)
    (day / "rollout-a.jsonl").write_text(json.dumps({
        "timestamp": "2026-10-10T09:00:00.000Z", "type": "event_msg",
        "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": primary, "window_minutes": 300, "resets_at": 1791640800},
            "secondary": {"used_percent": secondary, "window_minutes": 10080, "resets_at": 1792000000},
            "plan_type": plan}}}) + "\n", encoding="utf-8")
    return home


_KIMI_USAGES = {
    "user": {"membership": {"level": "LEVEL_INTERMEDIATE"}},
    "usage": {"limit": "100", "used": "30", "remaining": "70", "resetTime": "2026-10-14T07:00:00Z"},
    "limits": [],
}


@pytest.fixture
def world(tmp_path, monkeypatch, unsealed_usage_snapshot):
    """기본 계정의 자격 자리 · 추가 계정 파일 · 메일 프로필을 tmp 로 돌리고 프로바이더 다섯과 벤더 호출을 가짜로 바꾼다."""
    home = tmp_path / "home"
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: home / ".claude" / ".credentials.json")
    monkeypatch.setattr(usage, "_codex_default_home", lambda: home / ".codex")
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: home / ".kimi-code" / "credentials" / "kimi-code.json")
    config = tmp_path / "config" / "usage_accounts.json"
    monkeypatch.setattr(usage, "_accounts_config_path", lambda: config)
    sources: dict[str, Path] = {}
    monkeypatch.setattr(usage, "_identity_sources", lambda: dict(sources))
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_identity_cache", {})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(roster, "list_agents", lambda: [])
    monkeypatch.setattr(usage_ledger, "aggregate", lambda agents: {"by_agent": {}, "by_model": {}, "days": []})
    calls = {name: 0 for name in _PROVIDERS}
    bodies: dict[str, dict] = {}

    def fake(name):
        def fn(force=False):
            calls[name] += 1
            return json.loads(json.dumps(bodies.get(name) or {"status": "no_data", "windows": []}))
        return fn

    for name in _PROVIDERS:
        monkeypatch.setattr(usage_sources if name in ("gemini", "cursor") else usage, name + "_usage", fake(name))
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})
    # Del 의 월간 한도 계정 줄(D581, `kind: quota`)은 D651 3단계에 걷혔다 - Del 공급자의 사용량 줄(`usage_rows`)은 Del 의 행 하나만 낸다
    # (tests/surface/test_del_access.py 가 잰다). 그래서 이 파일의 계정 목록에 Del 의 줄을 막을 것이 없다
    fetched: list[str] = []

    def fetch_claude(token):
        fetched.append(token)
        return {"limits": [{"kind": "session", "group": "session", "percent": 61, "severity": "normal",
                            "resets_at": "2026-10-10T18:00:00+00:00", "scope": None, "is_active": False}]}

    monkeypatch.setattr(usage, "_fetch_claude_usage", fetch_claude)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: fetched.append(token) or _KIMI_USAGES)
    return SimpleNamespace(tmp=tmp_path, home=home, config=config, sources=sources, bodies=bodies, calls=calls,
                           fetched=fetched)


def _by_id(snapshot: dict) -> dict[str, dict]:
    return {a["id"]: a for a in snapshot["accounts"]}


# ── 기본 계정 — 벤더마다 하나, 메일은 프로필 · 토큰에서 읽히는 것만 ─────────────────────
def test_every_vendor_has_a_default_account_with_emails_only_where_derivable(world):
    w = world
    w.sources["claude"] = _write(w.home / ".claude.json", {"oauthAccount": {"emailAddress": "dev@example.com"},
                                                            "numStartups": 3})
    w.sources["codex"] = _write(w.home / ".codex" / "auth.json", {"tokens": {"access_token": _SECRET, "id_token": _jwt({
        "email": "codex@example.org", "https://api.openai.com/auth": {"chatgpt_plan_type": "pro"}})}})
    w.sources["kimi"] = _write(w.home / ".kimi-code" / "credentials" / "kimi-code.json",
                               {"access_token": _jwt({"sub": "user-1", "secret": _SECRET}), "refresh_token": _SECRET})
    w.bodies.update({
        "claude": {"status": "ok", "plan": "max", "as_of": "2026-10-10T10:00:00+00:00", "quality": "measured",
                   "source": "Anthropic OAuth usage API", "windows": [
                       {"id": "session", "label": "Session (5h)", "percent": 12.0,
                        "resets_at": "2026-10-10T15:00:00+00:00", "severity": "normal", "is_active": False}]},
        "codex": {"status": "ok", "plan": None, "as_of": "2026-10-10T09:00:00Z", "windows": [
            {"id": "primary", "label": "Weekly", "percent": None, "resets_at": None, "window_minutes": 10080}]},
        "kimi": {"status": "ok", "plan": "Subscription (Kimi Code)", "account_status": "auth_expired",
                 "account_error": "HTTP 401 — run kimi once in a terminal to refresh", "tokens_today": {"total": 9}},
        "grok": {"status": "ok", "plan": "Subscription (grok.com login)", "quota_known": False,
                 "quota_note": "No documented account quota", "tokens_today": {"total": 640}},
        "antigravity": {"status": "ok", "plan": "Google Antigravity", "account_status": "ok", "account": {
            "status": "ok", "as_of": "2026-10-10T10:01:00+00:00", "source": "Official account quota",
            "windows": [{"id": "pro", "label": "Gemini Pro", "percent": 25.0,
                         "resets_at": "2026-10-10T20:00:00+00:00"}]}},
    })
    snap = usage.snapshot()
    assert [a["id"] for a in snap["accounts"]] == list(_PROVIDERS)
    accounts = _by_id(snap)
    for a in snap["accounts"]:
        assert a["default"] is True and a["vendor"] == a["id"]
        assert {"id", "vendor", "email", "plan", "windows", "status", "as_of"} <= set(a)
        for win in a["windows"]:
            assert {"label", "percent", "resets_at"} <= set(win)
    assert accounts["claude"]["email"] == "dev@example.com" and accounts["claude"]["plan"] == "max"
    assert accounts["claude"]["windows"] == [{"id": "session", "label": "Session (5h)", "percent": 12.0,
                                              "resets_at": "2026-10-10T15:00:00+00:00", "severity": "normal"}]
    # codex — 메일 · 플랜은 id_token 에서. 퍼센트를 모르는 창은 0 이 아니라 null 로 남는다
    assert accounts["codex"]["email"] == "codex@example.org" and accounts["codex"]["plan"] == "pro"
    assert accounts["codex"]["windows"][0]["percent"] is None and "severity" not in accounts["codex"]["windows"][0]
    # kimi — 토큰에 메일 클레임이 없으면 모름이다. 계정 조회의 실패 사유가 계정 칸에 온다
    assert accounts["kimi"]["email"] is None
    assert accounts["kimi"]["status"] == "auth_expired" and accounts["kimi"]["windows"] == []
    assert accounts["kimi"]["error"].startswith("HTTP 401")
    # grok — 계정 쿼터가 없다: 창도 시각도 지어내지 않는다(로그의 토큰 합은 한도가 아니다)
    assert accounts["grok"] == {"id": "grok", "vendor": "grok", "label": None, "default": True, "email": None,
                                "plan": "Subscription (grok.com login)", "windows": [], "status": "unknown",
                                "as_of": None, "note": "No documented account quota", "billing": {"status": "ok"}}
    assert accounts["antigravity"]["email"] is None and accounts["antigravity"]["status"] == "ok"
    assert accounts["antigravity"]["windows"][0]["percent"] == 25.0
    assert accounts["antigravity"]["as_of"] == "2026-10-10T10:01:00+00:00"
    # 옛 모양은 그대로다 — 프로바이더 칸은 원값 그대로 남는다
    assert snap["providers"]["claude"]["windows"][0]["is_active"] is False
    assert snap["providers"]["kimi"]["tokens_today"] == {"total": 9}
    text = json.dumps(snap)
    assert _SECRET not in text and "id_token" not in text and w.tmp.name not in text


def test_an_unreadable_or_oversized_profile_leaves_the_email_unknown(world, monkeypatch):
    w = world
    w.sources["claude"] = w.home / ".claude.json"
    w.sources["claude"].parent.mkdir(parents=True, exist_ok=True)
    w.sources["claude"].write_text("{ not json", encoding="utf-8")
    w.sources["codex"] = _write(w.home / ".codex" / "auth.json", {"tokens": {"id_token": "not-a-jwt"}})
    w.sources["kimi"] = _write(w.home / "kimi.json", {"access_token": _jwt({"email": "not an email"})})
    accounts = _by_id(usage.snapshot())
    assert [accounts[v]["email"] for v in ("claude", "codex", "kimi")] == [None, None, None]
    _write(w.sources["claude"], {"oauthAccount": {"emailAddress": "dev@example.com"}})
    monkeypatch.setattr(usage, "_PROFILE_MAX_BYTES", 8)
    assert _by_id(usage.snapshot())["claude"]["email"] is None
    monkeypatch.setattr(usage, "_PROFILE_MAX_BYTES", 16 * 1024 * 1024)
    assert _by_id(usage.snapshot())["claude"]["email"] == "dev@example.com"


# ── 추가 계정 — 각자의 자격으로 읽는다 ────────────────────────────────────────────
def _plant_extras(w) -> dict[str, Path]:
    claude_dir = w.tmp / "claude-work"
    _claude_creds(claude_dir / ".credentials.json", "tok-claude-work")
    _write(claude_dir / ".claude.json", {"oauthAccount": {"emailAddress": "work@example.com"}})
    codex_home = _codex_home(w.tmp / "codex-2", email="second@example.net", plan="plus", primary=41.0, secondary=7.0)
    kimi_home = w.tmp / "kimi-2"
    _write(kimi_home / "credentials" / "kimi-code.json",
           {"access_token": "tok-kimi-2", "refresh_token": _SECRET, "expires_at": 9999999999})
    usage.save_account_config([
        {"vendor": "claude", "path": str(claude_dir), "label": "Work"},
        {"vendor": "codex", "path": str(codex_home / "auth.json")},
        {"vendor": "kimi", "path": str(kimi_home), "label": "Side project"},
    ])
    return {"claude": claude_dir, "codex": codex_home, "kimi": kimi_home}


def test_extra_accounts_are_read_from_their_own_credentials(world):
    w = world
    _plant_extras(w)
    snap = usage.snapshot()
    assert [a["id"] for a in snap["accounts"]] == [
        "claude", "claude:work", "codex", "codex:codex", "kimi", "kimi:side-project", "grok", "antigravity", "gemini", "cursor"]
    accounts = _by_id(snap)
    work = accounts["claude:work"]
    assert (work["vendor"], work["label"], work["default"], work["email"], work["plan"], work["status"]) == (
        "claude", "Work", False, "work@example.com", "max", "ok")
    assert work["windows"] == [{"id": "session", "label": "Session (5h)", "percent": 61.0,
                                "resets_at": "2026-10-10T18:00:00+00:00", "severity": "normal"}]
    second = accounts["codex:codex"]
    assert (second["email"], second["plan"], second["status"], second["label"]) == ("second@example.net", "plus", "ok", None)
    assert [(x["label"], x["percent"]) for x in second["windows"]] == [("Session (5h)", 41.0), ("Weekly", 7.0)]
    assert second["as_of"] == "2026-10-10T09:00:00.000Z"
    side = accounts["kimi:side-project"]
    assert side["plan"] == "Subscription (Kimi Code · LEVEL_INTERMEDIATE)" and side["email"] is None
    assert [(x["label"], x["percent"]) for x in side["windows"]] == [("Weekly", 30.0)]
    assert sorted(w.fetched) == ["tok-claude-work", "tok-kimi-2"]      # 기본 계정은 프로바이더 값을 옮길 뿐 다시 안 부른다
    # 기본 계정의 메일 · 숫자가 추가 계정에 섞이지 않는다
    assert accounts["claude"]["email"] is None and accounts["claude"]["windows"] == []
    text = json.dumps(snap)
    assert _SECRET not in text and "tok-claude-work" not in text and "tok-kimi-2" not in text
    assert w.tmp.name not in text                                       # 자격 경로는 설정 화면만 본다


def test_extra_accounts_go_through_the_cache_and_cached_reads_never_fetch(world):
    w = world
    _plant_extras(w)
    usage.snapshot()
    usage.snapshot()
    assert sorted(w.fetched) == ["tok-claude-work", "tok-kimi-2"]       # TTL 안 — 다시 안 부른다
    usage.snapshot(refresh=True)
    assert sorted(w.fetched) == ["tok-claude-work"] * 2 + ["tok-kimi-2"] * 2
    cached = _by_id(usage.snapshot(cached_only=True))
    assert len(w.fetched) == 4                                          # 캐시만 읽기는 벤더를 부르지 않는다
    assert cached["claude:work"]["windows"][0]["percent"] == 61.0
    assert cached["claude:work"]["cache_age_seconds"] >= 0
    # 설정을 다시 저장하면 그 계정들의 묵은 값이 지워진다 — 캐시만 읽기는 모름(no_data)이다
    usage.save_account_config(usage.load_account_config())
    after = _by_id(usage.snapshot(cached_only=True))
    assert after["claude:work"]["status"] == "no_data" and after["claude:work"]["windows"] == []
    assert len(w.fetched) == 4


@pytest.mark.parametrize("new_failure", [False, True])
@pytest.mark.parametrize("old_rate_limited", [False, True])
def test_inflight_old_account_lookup_cannot_repopulate_changed_settings(world, monkeypatch, new_failure, old_rate_limited):
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    old, new = world.tmp / "old-account", world.tmp / "new-account"
    for folder, email in ((old, "old@example.com"), (new, "new@example.com")):
        _claude_creds(folder / ".credentials.json", "synthetic-token")
        _write(folder / ".claude.json", {"oauthAccount": {"emailAddress": email}})

    def configure(path):
        usage.save_account_config([{"vendor": "claude", "id": "work", "label": "Work", "path": str(path)}])

    configure(old)
    started, finish = Event(), Event()
    calls = []
    stamp = "2026-10-10T12:00:00+00:00"

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 10, 12, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(usage, "datetime", Clock)

    def lookup(vendor, path):
        calls.append(path)
        if path == str(old):
            started.set()
            assert finish.wait(timeout=10)
            if old_rate_limited:
                return {"status": "error", "failure_kind": "rate-limited", "windows": [], "as_of": stamp}
            return {"status": "ok", "windows": [{"id": "session", "percent": 11}], "as_of": stamp}
        if new_failure:
            return {"status": "error", "failure_kind": "network", "windows": [], "as_of": stamp}
        return {"status": "ok", "windows": [{"id": "session", "percent": 88}], "as_of": stamp}

    monkeypatch.setattr(usage, "_extra_account_value", lookup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(usage.snapshot)
        try:
            assert started.wait(timeout=10)
            configure(new)
        finally:
            finish.set()
        old_result = _by_id(pending.result(timeout=15))["claude:work"]
    assert old_result["windows"] == [] and "last_ok" not in old_result
    assert not any(key.startswith("acct:") for key in usage._cache)
    assert not any(key.startswith("acct:") for key in usage._rate_limit_streaks)
    assert not any(key.startswith("acct:") for key in usage._rate_limit_pacing)
    # 마지막 완료가 옛 조회여도 새 설정의 캐시에는 숫자와 last_ok 가 모두 없어야 한다.
    cached = _by_id(usage.snapshot(cached_only=True))["claude:work"]
    assert cached["email"] == "new@example.com" and cached["windows"] == []
    assert "last_ok" not in cached
    current = _by_id(usage.snapshot())["claude:work"]
    assert current["email"] == "new@example.com" and "last_ok" not in current
    if new_failure:
        assert current["status"] == "error" and current["windows"] == []
    else:
        assert current["windows"][0]["percent"] == 88
    assert calls == [str(old), str(new)]
    assert str(old) not in json.dumps(current) and str(new) not in json.dumps(current)
    assert "synthetic-token" not in json.dumps(current)


def test_account_settings_discard_completed_old_rate_limit_bookkeeping(world, monkeypatch):
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    folder = world.tmp / "account"
    _claude_creds(folder / ".credentials.json", "synthetic-token")
    rows = [{"vendor": "claude", "id": "work", "path": str(folder)}]
    calls = []

    def lookup(vendor, path):
        calls.append(path)
        if len(calls) == 1:
            return {"status": "error", "failure_kind": "rate-limited", "windows": []}
        return {"status": "ok", "windows": [{"id": "session", "percent": 88}]}

    monkeypatch.setattr(usage, "_extra_account_value", lookup)
    usage.save_account_config(rows)
    assert _by_id(usage.snapshot())["claude:work"]["failure_kind"] == "rate-limited"
    assert any(key.startswith("acct:") for key in usage._rate_limit_streaks)
    assert any(key.startswith("acct:") for key in usage._rate_limit_pacing)
    usage.save_account_config(rows)
    assert not any(key.startswith("acct:") for key in usage._rate_limit_streaks)
    assert not any(key.startswith("acct:") for key in usage._rate_limit_pacing)
    assert _by_id(usage.snapshot())["claude:work"]["windows"][0]["percent"] == 88
    assert calls == [str(folder), str(folder)]


def test_extra_account_failures_report_a_status_and_never_a_number(world, monkeypatch):
    w = world
    usage.save_account_config([
        {"vendor": "claude", "path": str(w.tmp / "claude-empty")},
        {"vendor": "codex", "path": str(w.tmp / "codex-empty")},
        {"vendor": "kimi", "path": str(w.tmp / "kimi-empty" / "kimi-code.json")},
    ])
    accounts = _by_id(usage.snapshot())
    for ident in ("claude:claude", "codex:codex", "kimi:kimi"):
        a = accounts[ident]
        assert a["status"] == "no_auth" and a["windows"] == [] and a["failure_kind"] == "missing-credentials", ident
    # 조회가 터져도 숫자를 지어내지 않고, 예외 문자열(토큰이 섞일 수 있다)을 싣지 않는다
    _claude_creds(w.tmp / "claude-empty" / ".credentials.json", "tok-boom")

    def boom(token):
        raise RuntimeError(f"Authorization: Bearer {token} {_SECRET}")

    monkeypatch.setattr(usage, "_fetch_claude_usage", boom)
    a = _by_id(usage.snapshot(refresh=True))["claude:claude"]
    assert a["status"] == "error" and a["windows"] == [] and a["error"] == "Usage lookup failed (RuntimeError)"
    assert _SECRET not in json.dumps(a) and "tok-boom" not in json.dumps(a)


def test_a_mock_instance_reads_no_profile_and_seals_extra_accounts(world, monkeypatch):
    w = world
    w.sources["claude"] = _write(w.home / ".claude.json", {"oauthAccount": {"emailAddress": "dev@example.com"}})
    _plant_extras(w)

    def forbidden(*args, **kwargs):
        pytest.fail("a sealed mock instance read an account")

    monkeypatch.setattr(usage, "_fetch_claude_usage", forbidden)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", forbidden)
    monkeypatch.setattr(usage, "_read_identity", forbidden)
    monkeypatch.setenv("NABLA_MOCK", "1")
    for kwargs in ({}, {"refresh": True}, {"cached_only": True}):
        snap = usage.snapshot(**kwargs)
        assert len(snap["accounts"]) == len(_PROVIDERS) + 3
        assert all(a["email"] is None and a["windows"] == [] for a in snap["accounts"])
        extras = [a for a in snap["accounts"] if not a["default"]]
        assert len(extras) == 3 and all(a["sealed"] == "mock" and a["status"] == "no_data" for a in extras)
        if not kwargs.get("cached_only"):                               # 캐시만 읽기는 원래 봉인 표지 없이 빈 캐시를 읽는다
            assert all(a.get("sealed") == "mock" for a in snap["accounts"])
    assert usage._cache == {}
    assert w.calls == {name: 0 for name in _PROVIDERS}


def test_a_broken_accounts_layer_keeps_the_old_shape(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("accounts")

    monkeypatch.setattr(usage, "_accounts", broken)
    snap = usage.snapshot()
    assert snap["accounts"] == [] and set(snap["providers"]) == set(_PROVIDERS)


# ── 설정 검증 · 저장 ───────────────────────────────────────────────────────────
def _refusal(rows) -> str:
    with pytest.raises(ValueError) as e:
        usage.validate_account_config(rows)
    return str(e.value)


def test_config_refuses_paths_that_are_not_a_separate_local_account(world):
    w = world
    _claude_creds(w.home / ".claude" / ".credentials.json", "tok-default")
    ok = str(w.tmp / "claude-2")
    assert "vendor must be one of" in _refusal([{"vendor": "grok", "path": ok}])
    assert "a credentials path is required" in _refusal([{"vendor": "claude", "path": "  "}])
    assert "must be absolute" in _refusal([{"vendor": "claude", "path": "claude-2"}])
    for unc in ("\\\\server\\share\\claude", "//server/share/claude"):
        assert "network paths are not supported" in _refusal([{"vendor": "claude", "path": unc}])
    # 기본 계정 — 폴더로 적어도 파일로 적어도 같은 계정이다
    for path in (w.home / ".claude", w.home / ".claude" / ".credentials.json"):
        assert "this is the default Claude account" in _refusal([{"vendor": "claude", "path": str(path)}])
    assert "default Codex account" in _refusal([{"vendor": "codex", "path": str(w.home / ".codex")}])
    assert "default Kimi account" in _refusal([{"vendor": "kimi", "path": str(w.home / ".kimi-code")}])
    # Nabla 의 격리홈은 기본 계정의 사본이다 — 따로 갱신하면 kimi 의 토큰 계보가 갈린다
    for vendor in ("kimi", "codex", "claude"):
        refusal = _refusal([{"vendor": vendor, "path": str(cli_home_root() / f"{vendor}-home-2")}])
        assert "isolated agent homes" in refusal, vendor
    assert "unknown fields: token" in _refusal([{"vendor": "claude", "path": ok, "token": "x"}])
    _claude_creds(Path(ok) / ".credentials.json", "tok-2")             # 파일로 적은 행이 폴더로 적은 행과 같은 계정이 되게
    assert "listed twice" in _refusal([{"vendor": "claude", "path": ok},
                                        {"vendor": "claude", "path": str(Path(ok) / ".credentials.json")}])
    assert "used twice" in _refusal([{"vendor": "claude", "path": ok, "id": "work"},
                                      {"vendor": "claude", "path": ok + "-b", "id": "work"}])
    assert "the id must be" in _refusal([{"vendor": "claude", "path": ok, "id": "Work!"}])
    assert "the label must be" in _refusal([{"vendor": "claude", "path": ok, "label": "x" * 41}])
    assert "the label must be" in _refusal([{"vendor": "claude", "path": ok, "label": "bad\nlabel"}])
    assert "must be an object" in _refusal(["claude"])
    assert "must be a list" in _refusal({"vendor": "claude"})
    rows = [{"vendor": "claude", "path": f"{ok}-{i}"} for i in range(13)]
    assert "At most 12" in _refusal(rows)


def test_config_names_ids_from_labels_and_keeps_explicit_ids(world):
    ok = str(world.tmp / "acct")
    rows = usage.validate_account_config([
        {"vendor": "claude", "path": ok + "-1", "label": "Work"},
        {"vendor": "claude", "path": ok + "-2", "label": "work"},
        {"vendor": "claude", "path": ok + "-3"},
        {"vendor": "codex", "path": ok + "-4", "label": "Work"},
        {"vendor": "kimi", "path": ok + "-5", "id": "main", "label": ""},
    ])
    assert [(r["vendor"], r["id"], r["label"]) for r in rows] == [
        ("claude", "work", "Work"), ("claude", "work-2", "work"), ("claude", "claude", None),
        ("codex", "work", "Work"), ("kimi", "main", None)]
    assert all(set(r) == {"id", "vendor", "path", "label"} for r in rows)


def test_config_is_saved_as_lf_json_and_loading_skips_bad_rows(world):
    w = world
    assert usage.load_account_config() == []                            # 파일이 없다
    saved = usage.save_account_config([{"vendor": "claude", "path": str(w.tmp / "c1"), "label": "Work"}])
    raw = w.config.read_bytes()
    assert b"\r\n" not in raw and json.loads(raw) == {"accounts": saved}
    assert usage.load_account_config() == saved
    # 손으로 고친 파일 — 잘못된 행만 버리고 나머지는 선다
    _write(w.config, {"accounts": [*saved, {"vendor": "claude", "path": "relative"}, "x",
                                   {"vendor": "codex", "path": str(w.tmp / "x2"), "extra": 1},
                                   {"vendor": "codex", "path": str(w.tmp / "x3")}]})
    assert [r["path"] for r in usage.load_account_config()] == [str(w.tmp / "c1"), str(w.tmp / "x3")]
    w.config.write_text("{ not json", encoding="utf-8")
    assert usage.load_account_config() == []
    _write(w.config, ["not", "an", "object"])
    assert usage.load_account_config() == []


# ── 설정 라우트 — 경로는 감추고, 기존 행은 id로 경로를 유지한다. 같은 출처 규칙도 지킨다 ──────
async def test_settings_routes_read_validate_and_save(world):
    w = world
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        got = await c.get("/api/settings/usage-accounts")
        assert got.status_code == 200
        assert got.json() == {"accounts": [], "vendors": [
            {"id": "claude", "name": "Claude"}, {"id": "codex", "name": "Codex"}, {"id": "kimi", "name": "Kimi"}]}
        row = {"vendor": "codex", "path": str(w.tmp / "codex-work"), "label": "Work laptop"}
        put = await c.put("/api/settings/usage-accounts", json={"accounts": [row]})
        assert put.status_code == 200, put.text
        shown = {"vendor": "codex", "id": "work-laptop", "label": "Work laptop", "configured": True, "email": None}
        assert put.json()["ok"] is True and put.json()["accounts"] == [shown]
        assert str(w.tmp) not in put.text
        before = w.config.read_bytes()
        bad = await c.put("/api/settings/usage-accounts", json={"accounts": [{"vendor": "codex", "path": "rel"}]})
        assert bad.status_code == 400 and "must be absolute" in bad.json()["detail"]
        assert w.config.read_bytes() == before                          # 거절은 아무것도 안 쓴다
        assert (await c.get("/api/settings/usage-accounts")).json()["accounts"] == [shown]
        kept = await c.put("/api/settings/usage-accounts", json={"accounts": [{**shown, "label": "Renamed"}]})
        assert kept.status_code == 200 and usage.load_account_config()[0]["path"] == row["path"]
        cross = await c.get("/api/settings/usage-accounts", headers={"Sec-Fetch-Site": "same-site"})
        assert cross.status_code == 403
        same = await c.get("/api/settings/usage-accounts", headers={"Sec-Fetch-Site": "same-origin"})
        assert same.status_code == 200

# ── 창의 덧붙임 — 화면의 계정 카드가 `Active` 표시 · kimi 의 사용/한도를 그대로 싣는다 ────────────────
def test_window_entry_keeps_typed_details_and_invents_none():
    full = usage._window_entry({"id": "weekly_scoped", "label": "Weekly (Opus)", "percent": 40, "resets_at": "2026-10-12T00:00:00+00:00",
                                "is_active": True, "scope_model": "opus", "used": 120, "limit": 400, "remaining": 280})
    assert full["is_active"] is True and full["scope_model"] == "opus"
    assert (full["used"], full["limit"], full["remaining"]) == (120, 400, 280)
    # 거짓 · 빈 글 · 불리언 · 글자 숫자 · 모름은 옮기지 않는다 - 칸이 없는 것이 "모름" 이다
    bare = usage._window_entry({"label": "Weekly", "percent": None, "is_active": False, "scope_model": "",
                                "used": True, "limit": "400", "remaining": None})
    assert set(bare) == {"id", "label", "percent", "resets_at"} and bare["percent"] is None


@pytest.mark.parametrize("vendor,command,doc,email", [
    ("cursor", r"C:\tools\cursor-agent.CMD", {"authInfo": {"email": "cursor@example.com", "token": _SECRET}}, "cursor@example.com"),
    ("gemini", "gemini", {"active": "gemini@example.com", "old": ["old@example.com"]}, "gemini@example.com"),
    ("grok", "grok", {"issuer::client": {"email": "grok@example.com", "key": _SECRET}}, "grok@example.com"),
    ("grok", "grok", {"a": {"email": "a@example.com"}, "b": {"email": "b@example.com"}}, None),
    ("cursor", "cursor-agent", {"authInfo": {"email": "<script>@example.com"}}, None),
])
def test_agent_identity_uses_the_cli_and_never_returns_profile_fields(world, monkeypatch, vendor, command, doc, email):
    import subprocess
    from backend import roster_api
    from backend.accounts import identity as account_identity
    w = world
    w.sources[vendor] = _write(w.tmp / (vendor + ".json"), doc)
    agent = {"id": "test-cli", "runtime": "cli", "engine": {"command": command}}
    monkeypatch.setattr(roster_api, "_logged_in", lambda *a, **kw: True)
    monkeypatch.setattr(roster_api, "command_of", lambda doc: command)
    if vendor == "cursor":
        # D696: Cursor 에이전트 신원은 cli-config.json 이 아니라 공식 상태 JSON(`cursor-agent status --format json`)만 읽는다.
        monkeypatch.setattr(account_identity, "_cache", {})
        monkeypatch.setattr(account_identity, "_failed", {})
        monkeypatch.setattr(roster_api.harness_catalog, "installed_path", lambda cmd: command)
        payload = {"isAuthenticated": True, "userInfo": {"email": doc["authInfo"]["email"]}, "token": _SECRET}
        monkeypatch.setattr(account_identity, "_run_status",
                            lambda v, exe, folder: subprocess.CompletedProcess([exe], 0, json.dumps(payload), ""))
    else:
        monkeypatch.setattr(roster_api.harness_catalog, "installed_path", lambda cmd: None)
    assert usage.agent_email(agent, {}) == email
    status = roster_api.agent_status(agent)
    assert status["email"] == email
    assert _SECRET not in json.dumps(status) and str(w.tmp) not in json.dumps(status)
    assert usage.agent_email({**agent, "runtime": "openai_compat"}, {}) is None
    monkeypatch.setattr(roster, "list_agents", lambda: [agent])
    snap = usage.snapshot()
    assert snap["agents"][0]["email"] == email
    if vendor != "grok":
        assert _by_id(snap)[vendor]["email"] == email
    monkeypatch.setenv("NABLA_MOCK", "1")
    assert usage.agent_email(agent, {}) is None


def test_a_claude_agent_uses_its_config_directory_instead_of_the_default_account(world):
    w = world
    w.sources["claude"] = _write(w.tmp / "default.json", {"oauthAccount": {"emailAddress": "default@example.com"}})
    directory = w.tmp / "personal"
    _write(directory / ".claude.json", {"oauthAccount": {"emailAddress": "personal@example.com"}})
    agent = {"runtime": "cli", "engine": {"command": "claude", "env": {"CLAUDE_CONFIG_DIR": str(directory)}}}
    assert usage.agent_email(agent, {}) == "personal@example.com"


def test_antigravity_reads_only_its_auth_status_and_tracks_wal_updates(world):
    import sqlite3
    w = world
    path = w.tmp / "state.vscdb"
    w.sources["antigravity"] = path
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO ItemTable VALUES (?, ?)", ("antigravityAuthStatus", json.dumps({"email": "agy@example.com", "apiKey": _SECRET})))
        conn.commit()
        assert usage._read_identity("antigravity", path) == ("agy@example.com", None)
        conn.execute("UPDATE ItemTable SET value = ?", (json.dumps({"email": "new@example.com", "apiKey": _SECRET}),))
        conn.commit()
        assert usage._read_identity("antigravity", path) == ("new@example.com", None)


def test_kimi_profile_email_is_cached_for_agent_cards_without_another_remote_lookup(world, monkeypatch):
    w = world
    path = _write(w.home / ".kimi-code/credentials/kimi-code.json", {"access_token": _SECRET, "expires_at": 9999999999})
    w.sources["kimi"] = path
    calls = []
    monkeypatch.setattr(usage, "_fetch_kimi_profile_email", lambda token: calls.append(token) or "kimi@example.com")
    result = usage._kimi_account_from([path])
    assert result["email"] == "kimi@example.com"
    agent = {"runtime": "cli", "engine": {"command": "kimi"}}
    assert usage.agent_email(agent, {}) == "kimi@example.com"
    assert usage.agent_email(agent, {}) == "kimi@example.com" and calls == [_SECRET]
    assert _SECRET not in json.dumps(result) and str(w.tmp) not in json.dumps(result)


def test_kimi_profile_failure_never_leaks_a_secret_or_breaks_quota(world, monkeypatch):
    def fail(*a, **kw):
        raise OSError(_SECRET)
    monkeypatch.setattr(usage.usage_sources, "open_signed_in", fail)
    assert _FETCH_KIMI_PROFILE_EMAIL(_SECRET) is None


@pytest.mark.parametrize("doc,expected", [({"email": "kimi@example.com", "phone": _SECRET}, "kimi@example.com"),
                                          ({"email": "<script>@example.com"}, None), ({"user_id": "abc"}, None)])
def test_kimi_profile_request_returns_only_a_valid_email(world, monkeypatch, doc, expected):
    from io import BytesIO
    calls = []
    def fetch(request, timeout):
        calls.append((request.full_url, request.get_header("Authorization")))
        return BytesIO(json.dumps(doc).encode())
    monkeypatch.setattr(usage.usage_sources, "open_signed_in", fetch)
    assert _FETCH_KIMI_PROFILE_EMAIL(_SECRET) == expected
    assert calls == [("https://api.kimi.com/coding/v1/me", "Bearer " + _SECRET)]


@needs("backend.platform_agents")
def test_identity_emails_are_absent_from_the_design_assistant_context(world, monkeypatch):
    from backend import platform_agents
    w = world
    agent = {"id": "cursor", "name": "Cursor", "runtime": "cli", "engine": {"model_id": "cursor"}}
    snap = {"agents": [{"id": "cursor", "email": "PRIVATE@example.com", "provider_id": "cursor"}],
            "accounts": [{"email": "PRIVATE@example.com"}], "providers": {}, "local": {}}
    monkeypatch.setattr(platform_agents, "_cached_available", lambda *a: (True, ""))
    ctx = platform_agents.build_context("del", agents=[agent], models=[{"id": "cursor", "interface": "cli", "command": "cursor-agent"}],
                                       usage_snapshot=snap, benchmarks=[], domain_benchmarks={}, servers=[])
    assert "PRIVATE@example.com" not in json.dumps(ctx) and "email" not in json.dumps(ctx)


@pytest.mark.skipif(__import__("os").name != "nt", reason="로컬 WSL 파일 공급자는 Windows 전용")
def test_local_wsl_credentials_are_allowed_but_network_and_traversal_paths_are_refused(world, monkeypatch):
    monkeypatch.setattr(Path, "is_file", lambda p: False)
    path = r"\\wsl.localhost\Ubuntu\home\test\.claude"
    assert usage.validate_account_config([{"vendor": "claude", "path": path}])[0]["path"] == path
    for path in [r"\\server\share\credentials", r"\\wsl.localhost\Ubuntu\home\test\..\.claude", r"\\wsl.localhost.evil\Ubuntu\home\test\.claude",
                 r"\\wsl.localhost\Ubuntu\home\test\x/../../../etc/f"]:
        with pytest.raises(ValueError, match="network paths"):
            usage.validate_account_config([{"vendor": "claude", "path": path}])


def test_default_source_overrides_accept_only_local_supported_files(world, monkeypatch):
    w = world
    monkeypatch.setattr(usage.storage, "root", lambda: w.tmp)
    local = str(w.tmp / "kimi.json")
    path = _write(w.tmp / "config" / "usage_sources.json", {
        "kimi": local, "gemini": "relative.json", "antigravity": local, "cursor": r"\\remote\share\login.json",
        "grok": [local], "unknown": local,
    })
    assert _DEFAULT_SOURCE_OVERRIDES() == {"antigravity": Path(local)}
    path.write_text("invalid", encoding="utf-8")
    assert _DEFAULT_SOURCE_OVERRIDES() == {}


def test_codex_sessions_follow_the_selected_codex_home(world, monkeypatch):
    w = world
    selected = w.tmp / "selected-codex"
    monkeypatch.setattr(usage, "_codex_default_home", lambda: selected)
    assert usage._codex_session_roots()[0] == selected / "sessions"


def test_selected_kimi_account_does_not_merge_or_rewrite_host_credentials(world, monkeypatch):
    w = world
    selected = w.tmp / "selected.json"
    host_copy = _write(w.tmp / "host-copy.json", {"access_token": _SECRET})
    before = host_copy.read_bytes()
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: selected)
    monkeypatch.setattr(usage, "_kimi_extra_creds_paths", lambda: [host_copy])
    seen = []
    monkeypatch.setattr(usage, "_kimi_account_from", lambda paths: seen.extend(paths) or {})
    monkeypatch.setenv("KIMI_CODE_HOME", str(w.tmp))
    usage.kimi_account()
    assert seen == [selected] and host_copy.read_bytes() == before


def test_display_source_cannot_replace_the_kimi_runtime_account(world, monkeypatch):
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: world.home)
    monkeypatch.setattr(usage, "_default_source_overrides", lambda: {"kimi": world.tmp / "other.json"})
    assert _KIMI_CREDS_PATH() == world.home / ".kimi-code/credentials/kimi-code.json"


def test_agent_identity_rejects_network_env_before_any_filesystem_access(world, monkeypatch):
    def forbidden(path):
        raise AssertionError("must not touch a network path")
    monkeypatch.setattr(Path, "is_file", forbidden)
    world.sources["claude"] = world.tmp / "profile.json"
    agent = {"runtime": "cli", "engine": {"command": "claude", "env": {"CLAUDE_CONFIG_DIR": r"\\remote\share\profile"}}}
    assert usage.agent_email(agent, {}) is None


def test_null_antigravity_value_is_unknown_and_does_not_break_usage(world):
    import sqlite3
    path = world.tmp / "state.vscdb"
    world.sources["antigravity"] = path
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO ItemTable VALUES ('antigravityAuthStatus', NULL)")
    assert usage._read_identity("antigravity", path) == (None, None)
    assert usage.snapshot()["accounts"]


async def test_invalid_display_account_identity_returns_400(world):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as client:
        for row in [{"vendor": [], "id": "x"}, {"vendor": "kimi", "id": {}}]:
            answer = await client.put("/api/settings/usage-accounts", json={"accounts": [row]})
            assert answer.status_code == 400


_UNC_PATHS = [r"\/remote\share\profile", r"/\remote\share\profile",
              r"\\remote\share\profile", "//remote/share/profile"]


@pytest.mark.parametrize("path", _UNC_PATHS)
@pytest.mark.parametrize("vendor,name,source", [
    ("claude", "CLAUDE_CONFIG_DIR", usage._claude_source),
    ("codex", "CODEX_HOME", usage._codex_source),
    ("kimi", "KIMI_CODE_HOME", usage._kimi_source),
])
def test_all_unc_forms_are_refused_before_stat(world, monkeypatch, path, vendor, name, source):
    def forbidden(*args, **kwargs):
        raise AssertionError("must not stat a network path")

    monkeypatch.setattr(Path, "stat", forbidden)
    monkeypatch.setattr(Path, "is_file", forbidden)
    assert usage._blocked_network_path(path)
    with pytest.raises(ValueError, match="Network paths"):
        source(path)
    assert "network paths are not supported" in _refusal([{"vendor": vendor, "path": path}])
    assert usage._read_identity(vendor, Path(path)) == (None, None)
    assert not usage._profile_is_file(Path(path))
    world.sources[vendor] = Path(path)
    agent = {"runtime": "cli", "engine": {"command": vendor, "env": {name: path}}}
    assert usage.agent_email(agent, {}) is None


@pytest.mark.parametrize("path", _UNC_PATHS)
def test_display_overrides_refuse_all_unc_forms(world, monkeypatch, path):
    monkeypatch.setattr(usage.storage, "root", lambda: world.tmp)
    _write(world.tmp / "config" / "usage_sources.json", {"cursor": path})
    assert _DEFAULT_SOURCE_OVERRIDES() == {}


@pytest.mark.parametrize("vendor", ["cursor", "claude"])
@pytest.mark.parametrize("cached_only", [False, True])
def test_profile_eacces_preserves_other_usage_cards(world, monkeypatch, vendor, cached_only):
    w = world
    monkeypatch.setattr(Path, "home", lambda: w.home)
    monkeypatch.setattr(usage, "_identity_sources", _IDENTITY_SOURCES)
    monkeypatch.setenv("APPDATA", str(w.home / "appdata"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    profiles = {
        "claude": _write(w.home / ".claude" / ".claude.json", {"oauthAccount": {"emailAddress": "claude@example.com"}}),
        "cursor": _write(w.home / ".cursor" / "cli-config.json", {"authInfo": {"email": "cursor@example.com"}}),
    }
    _write(w.home / ".gemini" / "google_accounts.json", {"active": "gemini@example.com"})
    original = Path.stat

    def denied(path, *args, **kwargs):
        if path == profiles[vendor]:
            raise PermissionError(errno.EACCES, "profile access denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied)
    accounts = _by_id(usage.snapshot(cached_only=cached_only))
    assert set(_PROVIDERS) | {"gemini"} <= accounts.keys()
    assert accounts["gemini"]["email"] == "gemini@example.com"
    if vendor == "claude":
        assert accounts["claude"]["email"] is None
        assert accounts["cursor"]["email"] == "cursor@example.com"


@pytest.mark.parametrize("vendor", usage.ACCOUNT_VENDORS)
async def test_settings_profile_eacces_keeps_rows_editable(world, monkeypatch, vendor):
    w = world
    bad = w.tmp / "unreadable"
    saved = usage.save_account_config([
        {"vendor": vendor, "path": str(bad), "id": "bad"},
        {"vendor": "claude", "path": str(w.tmp / "good"), "id": "good"},
    ])
    _write(w.tmp / "good" / ".claude.json", {"oauthAccount": {"emailAddress": "good@example.com"}})
    original = Path.stat

    def denied(path, *args, **kwargs):
        if path == bad or bad in path.parents:
            raise PermissionError(errno.EACCES, "profile access denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied)
    assert usage.load_account_config() == saved
    assert f"{vendor}:bad" in _by_id(usage.snapshot())
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as client:
        got = await client.get("/api/settings/usage-accounts")
        assert got.status_code == 200
        rows = got.json()["accounts"]
        assert [r["email"] for r in rows] == [None, "good@example.com"]
        kept = await client.put("/api/settings/usage-accounts", json={"accounts": rows})
        assert kept.status_code == 200 and kept.json()["accounts"] == rows
        removed = await client.put("/api/settings/usage-accounts", json={"accounts": []})
        assert removed.status_code == 200 and removed.json()["accounts"] == []


@pytest.mark.parametrize("claim", ["sub", "user_id"])
def test_kimi_email_survives_rotation_on_all_display_surfaces(world, monkeypatch, claim):
    w = world
    path = _write(w.home / ".kimi-code" / "credentials" / "kimi-code.json", {
        "access_token": _jwt({claim: "user-1"}), "expires_at": 9999999999,
    })
    w.sources["kimi"] = path
    usage.save_account_config([{"vendor": "kimi", "path": str(w.tmp / "extra-kimi"), "id": "work"}])
    extra = _write(w.tmp / "extra-kimi" / "credentials" / "kimi-code.json", {
        "access_token": _jwt({claim: "user-2"}), "expires_at": 9999999999,
    })
    calls = []
    monkeypatch.setattr(usage, "_fetch_kimi_profile_email", lambda token: calls.append(token) or "kimi@example.com")
    assert usage._kimi_account_from([path])["email"] == "kimi@example.com"
    assert _by_id(usage.snapshot())["kimi:work"]["email"] == "kimi@example.com"
    assert len(calls) == 2
    old_stats = {p: (p.stat().st_mtime, p.stat().st_size) for p in (path, extra)}
    for p in (path, extra):
        _write(p, {"access_token": _jwt({claim: "user-1" if p == path else "user-2", "rotation": "new-token"}),
                   "expires_at": 9999999999})
        assert (p.stat().st_mtime, p.stat().st_size) != old_stats[p]
    agent = {"runtime": "cli", "engine": {"command": "kimi"}}
    assert usage.agent_email(agent, {}) == "kimi@example.com"
    assert usage.account_config()["accounts"][0]["email"] == "kimi@example.com"
    assert _by_id(usage.snapshot(cached_only=True))["kimi:work"]["email"] == "kimi@example.com"
    assert usage._kimi_account_from([path])["email"] == "kimi@example.com"
    assert usage._kimi_account_from([extra])["email"] == "kimi@example.com"
    assert len(calls) == 2


@pytest.mark.parametrize("logout", [True, False])
@pytest.mark.parametrize("before,after", [
    ({"sub": "alice"}, {"sub": "bob"}),
    ({"user_id": "alice"}, {"user_id": "bob"}),
    ({"sub": "same", "user_id": "alice"}, {"sub": "same", "user_id": "bob"}),
    ({"sub": "alice", "user_id": "same"}, {"sub": "bob", "user_id": "same"}),
    ({"sub": "alice"}, {}),
    ({}, {}),
])
def test_kimi_email_is_replaced_for_another_account_at_the_same_path(world, monkeypatch, before, after, logout):
    path = world.home / ".kimi-code" / "credentials" / "kimi-code.json"
    world.sources["kimi"] = path
    old_token = _jwt({**before, "rotation": "first"})
    new_token = _jwt({**after, "rotation": "replacement"})
    calls = []

    def profile_email(token):
        calls.append(token)
        return {old_token: "alice@example.com", new_token: "bob@example.com"}[token]

    monkeypatch.setattr(usage, "_fetch_kimi_profile_email", profile_email)
    _write(path, {"access_token": old_token, "expires_at": 9999999999})
    assert usage._kimi_account_from([path])["email"] == "alice@example.com"
    agent = {"runtime": "cli", "engine": {"command": "kimi"}}
    assert usage.agent_email(agent, {}) == "alice@example.com"
    if logout:
        path.unlink()
        assert usage.agent_email(agent, {}) is None
        assert usage._kimi_account_from([path])["status"] == "no_auth"
    _write(path, {"access_token": new_token, "expires_at": 9999999999})
    assert usage.agent_email(agent, {}) is None
    assert usage._kimi_account_from([path])["email"] == "bob@example.com"
    assert usage.agent_email(agent, {}) == "bob@example.com"
    assert usage._kimi_account_from([path])["email"] == "bob@example.com"
    assert calls == [old_token, new_token]


def test_extra_kimi_email_falls_back_to_cached_quota(world, monkeypatch):
    usage.save_account_config([{"vendor": "kimi", "path": str(world.tmp / "extra-kimi"), "id": "work"}])
    calls = []

    def quota(vendor, path):
        calls.append(path)
        return {"status": "ok", "email": "cached@example.com"}

    monkeypatch.setattr(usage, "_extra_account_value", quota)
    monkeypatch.setattr(usage, "_read_identity", lambda *args: (None, None))
    assert _by_id(usage.snapshot())["kimi:work"]["email"] == "cached@example.com"
    assert _by_id(usage.snapshot(cached_only=True))["kimi:work"]["email"] == "cached@example.com"
    assert calls == [str(world.tmp / "extra-kimi")]


@pytest.mark.parametrize("vendor,name,isolated", [
    ("claude", "CLAUDE_CONFIG_DIR", "isolated_claude_config"),
    ("codex", "CODEX_HOME", "isolated_codex_home"),
    ("kimi", "KIMI_CODE_HOME", "isolated_kimi_code_home"),
])
def test_usage_and_isolated_adapters_share_the_selected_native_login(world, monkeypatch, vendor, name, isolated):
    from backend.executor.adapters import isolation
    selected = world.tmp / "native-login"
    monkeypatch.setenv(name, str(selected))
    monkeypatch.setattr(isolation, "cli_home_root", lambda: world.tmp / "isolated")
    seen = []

    def capture_config(source, destination, *, kimi_home=False):
        assert kimi_home == (vendor == "kimi")
        seen.append(source)

    monkeypatch.setattr(isolation, "copy_vendor_config", capture_config)
    for function in ("_copy_if", "_share_file", "_link_dir"):
        monkeypatch.setattr(isolation, function, lambda source, destination: seen.append(source))
    getattr(isolation, isolated)()
    assert seen and all(p.parent == selected for p in seen)
