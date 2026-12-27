"""GET /api/usage — 프로바이더 사용량 파서/정규화 + 엔드포인트 검증."""
from __future__ import annotations

import json
import os
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage, usage, usage_sources
from backend.executor.adapters import cli_common
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _paths import REPO_ROOT
from backend import hostpath


# ── (a) codex 세션 로그 파서 ────────────────────────────────────────
@pytest.fixture
def isolated_codex(tmp_path, monkeypatch, sealed_home):
    """codex 사용량 시험의 전제 — 이 기계의 Codex 는 아무것도 보이지 않는다.

    세션 루트만 tmp 로 돌려서는 모자란다. `codex_usage()` 는 파일 스캔과 **어댑터 push 캐시(`_codex_pushed`)** 중 timestamp 가 새것인 쪽을 쓰는데,
    push 는 모듈 전역이라 앞선 시험이 어댑터를 거쳐 밀어 넣은 실측이 그대로 이긴다(2026-10-18 main CI: 빈 트리인데 "ok", plan "pro" · 37%).
    캐시를 비우고, 홈(`sealed_home` - `Path.home` · `HOME` · `USERPROFILE`)과 `CODEX_HOME` 도 tmp 로 돌려 루트 patch 가 빠져도 실홈은 보이지 않게 한다.
    """
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setattr(usage, "_codex_pushed", None)


@pytest.mark.usefixtures("isolated_codex")
def test_codex_parser(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    new_dir = root / "2026" / "07" / "15"
    old_dir = root / "2026" / "07" / "14"
    new_dir.mkdir(parents=True)
    old_dir.mkdir(parents=True)

    # 오래된 파일 — rate_limits 이벤트 없음
    old_f = old_dir / "rollout-old.jsonl"
    old_f.write_text(
        '{"timestamp":"2026-07-14T01:00:00.000Z","type":"event_msg","payload":{"type":"other"}}\n',
        encoding="utf-8",
    )
    # 최신 파일 — 꼬리에 rate_limits 이벤트 + 그 뒤 잡음 라인들
    event = {
        "timestamp": "2026-07-15T12:51:03.455Z", "type": "event_msg",
        "payload": {"type": "token_count", "info": {}, "rate_limits": {
            "limit_id": "codex", "limit_name": None,
            "primary": {"used_percent": 3.0, "window_minutes": 10080, "resets_at": 1784711768},
            "secondary": None, "credits": None, "individual_limit": None,
            "plan_type": "prolite", "rate_limit_reached_type": None,
        }},
    }
    new_f = new_dir / "rollout-new.jsonl"
    new_f.write_text(
        json.dumps(event) + "\n"
        + '{"timestamp":"2026-07-15T12:51:04.000Z","type":"event_msg","payload":{"type":"noise"}}\n'
        + "json 아닌 잡음 라인\n",
        encoding="utf-8",
    )
    now = old_f.stat().st_mtime
    os.utime(old_f, (now - 100, now - 100))  # mtime 내림차순 보장

    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [root])
    out = usage.codex_usage(force=True)
    assert out["status"] == "ok"
    assert out["plan"] == "prolite"
    assert out["source"] == "codex session log rate_limits snapshot + adapter push"
    assert len(out["windows"]) == 1  # secondary=None 은 제외
    w = out["windows"][0]
    assert w["id"] == "primary"
    assert w["label"] == "Weekly"
    assert w["percent"] == 3.0
    assert w["window_minutes"] == 10080
    # resets_at: unix 초 → ISO UTC
    assert w["resets_at"] == datetime.fromtimestamp(1784711768, tz=timezone.utc).isoformat()
    assert out["as_of"] == "2026-07-15T12:51:03.455Z"
    assert isinstance(out["stale_seconds"], int) and out["stale_seconds"] >= 0


@pytest.mark.usefixtures("isolated_codex")
def test_codex_empty_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [tmp_path / "없는곳"])
    out = usage.codex_usage(force=True)
    assert out["status"] == "no_data"
    assert out["windows"] == []
    assert out["as_of"] is None and out["stale_seconds"] is None


@pytest.mark.usefixtures("isolated_codex")
def test_codex_missing_timestamp(tmp_path, monkeypatch):
    """rate_limits 이벤트에 timestamp 가 없어도 stale_seconds 가 천문학값이 아닌 null."""
    d = tmp_path / "sessions" / "2026" / "07" / "15"
    d.mkdir(parents=True)
    (d / "rollout-nots.jsonl").write_text(json.dumps({
        "type": "event_msg",
        "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 7.0, "window_minutes": 10080, "resets_at": 1784711768},
            "plan_type": "prolite",
        }},
    }) + "\n", encoding="utf-8")
    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [tmp_path / "sessions"])
    out = usage.codex_usage(force=True)
    assert out["status"] == "ok"
    assert out["windows"][0]["percent"] == 7.0
    assert out["as_of"] is None and out["stale_seconds"] is None


# ── (c) claude 정규화 ───────────────────────────────────────────────
_CLAUDE_SAMPLE = {
    "five_hour": {"utilization": 4.0, "resets_at": "2026-07-15T17:40:00.147912+00:00"},
    "seven_day": {"utilization": 50.0, "resets_at": "2026-07-19T12:59:59.147937+00:00"},
    "limits": [
        {"kind": "session", "group": "session", "percent": 4, "severity": "normal",
         "resets_at": "2026-07-15T17:40:00.147912+00:00", "scope": None, "is_active": False},
        {"kind": "weekly_all", "group": "weekly", "percent": 50, "severity": "normal",
         "resets_at": "2026-07-19T12:59:59.147937+00:00", "scope": None, "is_active": False},
        {"kind": "weekly_scoped", "group": "weekly", "percent": 88, "severity": "warning",
         "resets_at": "2026-07-19T13:00:00.148281+00:00",
         "scope": {"model": {"id": None, "display_name": "Fable"}, "surface": None},
         "is_active": True},
    ],
    "extra_usage": {}, "spend": {},
}


def _write_creds(tmp_path):
    creds = tmp_path / ".credentials.json"
    creds.write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "test-token-do-not-leak", "refreshToken": "r",
        "expiresAt": 9999999999999, "scopes": [],
        "subscriptionType": "max", "rateLimitTier": "default_claude_max_20x",
    }}), encoding="utf-8")
    return creds


def test_claude_normalize(tmp_path, monkeypatch):
    creds = _write_creds(tmp_path)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_claude_usage", lambda token: _CLAUDE_SAMPLE)
    out = usage.claude_usage(force=True)
    assert out["status"] == "ok"
    assert out["plan"] == "max"
    assert out["plan_detail"] == "default_claude_max_20x"
    assert out["error"] is None
    assert [w["id"] for w in out["windows"]] == ["session", "weekly_all", "weekly_scoped"]
    session, weekly_all, scoped = out["windows"]
    assert session["label"] == "Session (5h)" and session["percent"] == 4.0
    assert weekly_all["label"] == "Weekly (all)" and weekly_all["severity"] == "normal"
    assert scoped["label"] == "Weekly · Fable"
    assert scoped["scope_model"] == "Fable"
    assert scoped["severity"] == "warning"
    assert scoped["is_active"] is True
    # 토큰 값이 응답 어디에도 새면 안 됨
    assert "test-token-do-not-leak" not in json.dumps(out)


def test_claude_no_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: tmp_path / "없음.json")
    assert usage.claude_usage(force=True)["status"] == "no_auth"


def test_claude_auth_expired(tmp_path, monkeypatch):
    creds = _write_creds(tmp_path)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)

    def _boom(token):
        raise urllib.error.HTTPError("https://x", 401, "Unauthorized", None, None)

    monkeypatch.setattr(usage, "_fetch_claude_usage", _boom)
    out = usage.claude_usage(force=True)
    assert out["status"] == "auth_expired"
    assert out["windows"] == []
    assert "test-token-do-not-leak" not in json.dumps(out)


# ── (c2) kimi 계정 쿼터 (/usages, D44) ──────────────────────────────
_KIMI_USAGES_SAMPLE = {
    "user": {"region": "REGION_OVERSEA", "membership": {"level": "LEVEL_ADVANCED"}},
    "usage": {"limit": "100", "used": "20", "remaining": "80",
              "resetTime": "2026-07-26T07:34:12.228964Z"},
    "limits": [{"window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
                "detail": {"limit": "100", "used": "10", "remaining": "90",
                           "resetTime": "2026-07-21T09:34:12.228964Z"}}],
    "parallel": {"limit": "30"},
}


def _write_kimi_creds(tmp_path):
    creds = tmp_path / "kimi-code.json"
    creds.write_text(json.dumps({"access_token": "test-kimi-token-do-not-leak",
                                 "refresh_token": "r", "expires_at": 9999999999}),
                     encoding="utf-8")
    return creds


def test_kimi_account_normalize(tmp_path, monkeypatch):
    creds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: _KIMI_USAGES_SAMPLE)
    out = usage.kimi_account()
    assert out["status"] == "ok"
    assert out["membership"] == "LEVEL_ADVANCED" and out["parallel_limit"] == 30
    weekly, session = out["windows"]
    assert weekly["label"] == "Weekly"
    assert (weekly["limit"], weekly["used"], weekly["remaining"]) == (100, 20, 80)
    assert weekly["percent"] == 20.0 and weekly["resets_at"].startswith("2026-07-26")
    assert session["label"] == "Session (5h)" and session["percent"] == 10.0
    assert "test-kimi-token-do-not-leak" not in json.dumps(out)  # 토큰 비노출


def test_kimi_account_no_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: tmp_path / "없음.json")
    assert usage.kimi_account()["status"] == "no_auth"


# ── access token 자동 갱신(수명 15분) ────────────────────────────────
def _expired_creds(d: Path, name: str = "kimi-code.json", *, rt: str = "old-rt") -> Path:
    p = d / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"access_token": "old-at", "refresh_token": rt,
                             "expires_at": 1, "expires_in": 900}), encoding="utf-8")
    return p


def test_kimi_refreshes_expired_token(tmp_path, monkeypatch):
    """만료면 refresh_token grant 로 갱신하고, **회전된 refresh_token 을 되쓴다**.
    되쓰지 않으면 다음 갱신이 invalid_grant 로 죽어 재로그인이 필요해진다."""
    creds = _expired_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_refresh", lambda rt: {
        "access_token": "new-at", "refresh_token": "rotated-rt", "expires_in": 900,
        "token_type": "Bearer", "scope": "kimi-code"})
    seen: list[str] = []
    monkeypatch.setattr(usage, "_fetch_kimi_usages",
                        lambda token: seen.append(token) or _KIMI_USAGES_SAMPLE)

    out = usage.kimi_account()
    assert out["status"] == "ok"
    assert seen == ["new-at"]                       # 갱신된 토큰으로 조회
    saved = json.loads(creds.read_text(encoding="utf-8"))
    assert saved["access_token"] == "new-at"
    assert saved["refresh_token"] == "rotated-rt"   # 회전분 보존 — 핵심
    assert saved["expires_at"] > int(time.time())
    assert "new-at" not in json.dumps(out) and "rotated-rt" not in json.dumps(out)


def test_kimi_refresh_failure_keeps_original(tmp_path, monkeypatch):
    """갱신이 실패해도 원본 크레덴셜은 절대 손대지 않는다(로그인 파괴 방지)."""
    creds = _expired_creds(tmp_path)
    before = creds.read_text(encoding="utf-8")
    monkeypatch.setattr(usage, "_fetch_kimi_refresh",
                        lambda rt: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)

    def _boom(token):
        raise urllib.error.HTTPError("https://x", 401, "Unauthorized", None, None)

    monkeypatch.setattr(usage, "_fetch_kimi_usages", _boom)
    assert usage.kimi_account()["status"] == "auth_expired"
    assert creds.read_text(encoding="utf-8") == before


def test_kimi_picks_live_lineage_and_syncs(tmp_path, monkeypatch):
    """실홈이 죽고 격리홈이 살아 있는 상태(회전 사고) — 최신 계보로 갱신하고 둘을 합친다."""
    home = _expired_creds(tmp_path / "home", rt="dead-rt")
    iso = tmp_path / "iso" / "kimi-code.json"
    iso.parent.mkdir(parents=True)
    iso.write_text(json.dumps({"access_token": "iso-at", "refresh_token": "live-rt",
                               "expires_at": 2, "expires_in": 900}), encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: home)
    monkeypatch.setattr(usage, "_kimi_extra_creds_paths", lambda: [iso])
    used: list[str] = []
    monkeypatch.setattr(usage, "_fetch_kimi_refresh", lambda rt: used.append(rt) or {
        "access_token": "new-at", "refresh_token": "rotated-rt", "expires_in": 900})
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: _KIMI_USAGES_SAMPLE)

    assert usage.kimi_account()["status"] == "ok"
    assert used == ["live-rt"]        # expires_at 이 더 늦은 격리홈 계보를 골랐다
    for p in (home, iso):             # 둘 다 같은 토큰으로 수렴 = 계보 복구
        d = json.loads(p.read_text(encoding="utf-8"))
        assert (d["access_token"], d["refresh_token"]) == ("new-at", "rotated-rt")


@pytest.mark.skipif(not hostpath.FILE_MODE_IS_ENFORCED,
                    reason="Windows 는 파일 모드가 ACL 이라 chmod 가 no-op 이다 — hostpath.harden_file 설명 참조")
def test_kimi_creds_written_with_owner_only_mode(tmp_path, monkeypatch):
    creds = _expired_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_refresh", lambda rt: {
        "access_token": "new-at", "refresh_token": "rotated-rt", "expires_in": 900})
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: _KIMI_USAGES_SAMPLE)
    usage.kimi_account()
    assert oct(creds.stat().st_mode)[-3:] == "600"
    assert not list(creds.parent.glob(".*nabla-tmp"))   # 임시파일 잔여 없음


def test_kimi_account_auth_expired(tmp_path, monkeypatch):
    creds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)

    def _boom(token):
        raise urllib.error.HTTPError("https://x", 401, "Unauthorized", None, None)

    monkeypatch.setattr(usage, "_fetch_kimi_usages", _boom)
    out = usage.kimi_account()
    assert out["status"] == "auth_expired"
    assert "test-kimi-token-do-not-leak" not in json.dumps(out)


def _kimi_wire(tmp_path):
    """오늘 시각의 usage.record 1건짜리 wire.jsonl."""
    import time

    wire = tmp_path / "wire.jsonl"
    wire.write_text(json.dumps({
        "type": "usage.record", "time": time.time() * 1000,
        "usage": {"inputOther": 100, "output": 10}}) + "\n", encoding="utf-8")
    return wire


def test_kimi_usage_merges_account(tmp_path, monkeypatch):
    """로그 실측 + /usages 계정 쿼터 병기 — %는 계정 주간 창이 정본(설정 quota 보다 우선)."""
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [_kimi_wire(tmp_path)])
    creds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: _KIMI_USAGES_SAMPLE)
    out = usage.kimi_usage(force=True)
    assert out["status"] == "ok" and out["quota_known"] is True
    assert out["requests_today"] == 1 and out["tokens_today"]["total"] == 110
    assert out["percent"] == 20.0 and out["quality"] == "measured"
    assert out["account"]["windows"][0]["label"] == "Weekly"
    assert out["plan"].endswith("LEVEL_ADVANCED)")


def test_kimi_usage_account_only_without_logs(tmp_path, monkeypatch):
    """wire 로그가 하나도 없어도 계정 쿼터가 오면 ok 로 표시."""
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [])
    creds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: _KIMI_USAGES_SAMPLE)
    out = usage.kimi_usage(force=True)
    assert out["status"] == "ok" and out["quota_known"] is True
    assert out["account"]["windows"][0]["percent"] == 20.0


def test_kimi_usage_account_failure_keeps_logs(tmp_path, monkeypatch):
    """계정 API 실패에도 로그 실측은 그대로 — account_error 로만 남긴다(no_auth 는 조용히)."""
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [_kimi_wire(tmp_path)])
    creds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: creds)

    def _boom(token):
        raise urllib.error.HTTPError("https://x", 500, "Server Error", None, None)

    monkeypatch.setattr(usage, "_fetch_kimi_usages", _boom)
    out = usage.kimi_usage(force=True)
    assert out["status"] == "ok" and out["requests_today"] == 1
    assert "account" not in out and "500" in out["account_error"]


# ── (e) API 엔드포인트 + TTL 캐시 ───────────────────────────────────
def _mock_factory(entry):
    return MockAdapter(entry)


@pytest.fixture
def app(tmp_path, monkeypatch):
    # test_api.py 패턴 — runs/structures/registry 를 tmp 로 격리
    import shutil
    from pathlib import Path

    real_registry = REPO_ROOT / "registry"
    shutil.copytree(real_registry, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    a = create_app()
    a.state.adapter_factory = _mock_factory
    return a


async def test_usage_endpoint(app, monkeypatch, unsealed_usage_snapshot):
    """`snapshot` 합성 자체를 재는 유일한 테스트라 conftest 의 원장 봉인을 다시 연다 —
    프로바이더 다섯은 아래에서 직접 심으므로 실머신을 읽지 않는다."""
    calls = {"claude": 0, "codex": 0, "kimi": 0, "grok": 0, "antigravity": 0}

    def _fake(name, body):
        def fn(force=False):
            calls[name] += 1
            return dict(body)
        return fn

    monkeypatch.setattr(usage, "claude_usage", _fake("claude", {"status": "ok", "windows": []}))
    monkeypatch.setattr(usage, "codex_usage", _fake("codex", {"status": "no_data", "windows": []}))
    monkeypatch.setattr(usage, "kimi_usage", _fake("kimi", {"status": "no_data"}))
    monkeypatch.setattr(usage, "grok_usage", _fake("grok", {"status": "no_data"}))
    monkeypatch.setattr(usage, "antigravity_usage", _fake("antigravity", {"status": "no_data"}))
    monkeypatch.setattr(usage, "_cache", {})  # 모듈 TTL 캐시 격리
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)  # 증폭 방어 간격 없이 우회 검증

    once = {"claude": 1, "codex": 1, "kimi": 1, "grok": 1, "antigravity": 1}
    twice = {k: 2 for k in once}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/usage")
        assert r.status_code == 200
        body = r.json()
        # 옛 네 칸은 그대로 두고 계정 칸(accounts[])만 더했다 — 옛 화면 · rocket-designer 같은 소비자가 깨지지 않는다
        assert set(body) == {"as_of", "providers", "local", "agents", "accounts"}
        assert set(body["providers"]) == set(_PROVIDERS)
        assert set(body["local"]) == {"by_model", "days", "by_agent"}
        # 계정은 벤더 계정뿐이고 순서는 그대로다 — Del 의 월간 한도 계정(D581)은 D651 3단계로 걷혔다(추적 설정이 Del 을 OpenRouter 로 고정해도 서지 않는다,
        # Del 은 채팅 엔진의 Claude Code 구독으로만 돈다)
        assert [a["id"] for a in body["accounts"]] == list(_PROVIDERS)
        assert calls == once

        # 두 번째 호출 = TTL 캐시 적중(프로바이더 재호출 없음)
        assert (await c.get("/api/usage")).status_code == 200
        assert calls == once

        # refresh=1 = 캐시 우회
        r3 = await c.get("/api/usage?refresh=1")
        assert r3.status_code == 200
        assert calls == twice


# ── (f) ux08-sidebar-usage — mock 봉인 · 캐시만 읽기 ────────────────────
_PROVIDERS = ("claude", "codex", "kimi", "grok", "antigravity", "gemini", "cursor")


def _plant_providers(monkeypatch, bodies=None):
    """프로바이더 다섯을 호출 횟수를 세는 가짜로 바꾼다. 캐시와 증폭 방어 간격도 격리한다."""
    calls = {name: 0 for name in _PROVIDERS}
    bodies = bodies or {}

    def fake(name):
        def fn(force=False):
            calls[name] += 1
            return dict(bodies.get(name) or {"status": "ok", "windows": [
                {"id": "weekly_all", "label": "Weekly (all)", "percent": 34.0}]})
        return fn

    for name in _PROVIDERS:
        monkeypatch.setattr(usage_sources if name in ("gemini", "cursor") else usage, name + "_usage", fake(name))
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    return calls


async def test_mock_instance_never_calls_provider_functions(app, monkeypatch, unsealed_usage_snapshot):
    """NABLA_MOCK 인스턴스는 프로바이더 함수 · 서브프로세스 · 외부 HTTP 를 한 번도 부르지 않는다(snapshot 과 HTTP 둘 다,
    refresh 포함). 대조군 — env 를 끄면 같은 호출이 프로바이더를 부른다."""
    calls = _plant_providers(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("a sealed mock instance reached outside the process")

    monkeypatch.setattr(usage.subprocess, "run", forbidden)
    monkeypatch.setattr(cli_common, "run_sync", forbidden)
    monkeypatch.setattr(usage.urllib.request.OpenerDirector, "open", forbidden)      # `urlopen` 도 로그인 토큰을 싣는 길도 여기를 지난다
    monkeypatch.setenv("NABLA_MOCK", "1")

    for refresh in (False, True):
        out = usage.snapshot(refresh=refresh)
        assert {name: p.get("sealed") for name, p in out["providers"].items()} == {name: "mock" for name in _PROVIDERS}
        assert all(p["windows"] == [] and p["status"] == "no_data" for p in out["providers"].values())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        for path in ("/api/usage", "/api/usage?refresh=1", "/api/usage?cached=1"):
            r = await c.get(path)
            assert r.status_code == 200
            assert all(p["status"] == "no_data" for p in r.json()["providers"].values())
    assert calls == {name: 0 for name in _PROVIDERS}
    assert usage._cache == {}      # 봉인된 값은 캐시에 쓰지 않는다

    monkeypatch.delenv("NABLA_MOCK")
    usage.snapshot()
    assert calls == {name: 1 for name in _PROVIDERS}


async def test_cached_query_reads_the_server_cache_only(app, monkeypatch, unsealed_usage_snapshot):
    """?cached=1 은 서버 캐시만 읽는다 — refresh=1 이 같이 와도 프로바이더에 나가지 않는다. 캐시에 든 프로바이더는
    cache_age_seconds 를 갖고, 없는 프로바이더는 no_data 에 나이 키가 없다(한 번도 못 읽음)."""
    calls = _plant_providers(monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        # 캐시가 빈 채로 — 아무것도 부르지 않고 전부 no_data
        r0 = await c.get("/api/usage?cached=1")
        assert r0.status_code == 200
        assert calls == {name: 0 for name in _PROVIDERS}
        assert all(p["status"] == "no_data" and "cache_age_seconds" not in p for p in r0.json()["providers"].values())

        assert (await c.get("/api/usage")).status_code == 200      # 전체 읽기가 캐시를 채운다
        once = {name: 1 for name in _PROVIDERS}
        assert calls == once

        for path in ("/api/usage?cached=1", "/api/usage?cached=1&refresh=1"):
            body = (await c.get(path)).json()
            assert calls == once, path
            for p in body["providers"].values():
                assert p["status"] == "ok" and p["windows"][0]["percent"] == 34.0
                assert isinstance(p["cache_age_seconds"], float) and p["cache_age_seconds"] >= 0.0

        # 한 프로바이더만 캐시에서 빠지면 그것만 나이 키 없는 no_data
        del usage._cache["grok"]
        body = (await c.get("/api/usage?cached=1")).json()
        assert body["providers"]["grok"] == {"status": "no_data", "windows": [], "as_of": None}
        assert "cache_age_seconds" in body["providers"]["claude"]
        assert calls == once


def test_cached_snapshot_does_not_mutate_the_cache(monkeypatch, unsealed_usage_snapshot):
    """cache_age_seconds 는 복사본에만 붙는다 — 캐시의 값 자체를 바꾸면 비캐시 읽기의 응답에도 묻는다."""
    _plant_providers(monkeypatch)
    usage.snapshot()
    usage.snapshot(cached_only=True)
    assert all("cache_age_seconds" not in value for _, value in usage._cache.values())
    assert all("cache_age_seconds" not in p for p in usage.snapshot()["providers"].values())


# ── (g) ux08-sidebar-usage — retry_at · failure_kind · last_ok · severity ──
import email.utils  # noqa: E402
import http.client  # noqa: E402

_SENTINEL = "SENTINEL-do-not-leak-7f3a"


def _http_error(code, retry_after=None, *, leak=False):
    """헤더를 가진 HTTPError. leak=True 면 메시지 · URL · 헤더에 센티널을 심어 응답에 새는지 본다."""
    hdrs = http.client.HTTPMessage()
    if retry_after is not None:
        hdrs["Retry-After"] = str(retry_after)
    if leak:
        hdrs["X-Leak"] = _SENTINEL
    url = f"https://x/?t={_SENTINEL}" if leak else "https://x"
    return urllib.error.HTTPError(url, code, f"bad {_SENTINEL}" if leak else "bad", hdrs, None)


def _http_date(when):
    return email.utils.format_datetime(when, usegmt=True)


def _iso_in(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _claude_failing_with(monkeypatch, tmp_path, exc):
    creds = _write_creds(tmp_path)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)

    def boom(token):
        raise exc

    monkeypatch.setattr(usage, "_fetch_claude_usage", boom)
    return usage.claude_usage(force=True)


def test_claude_429_sets_retry_at_from_retry_after(tmp_path, monkeypatch):
    def retry_at_for(retry_after):
        out = _claude_failing_with(monkeypatch, tmp_path, _http_error(429, retry_after))
        assert out["status"] == "error" and out["error"] == "HTTP 429"      # 기존 문자열 무변경
        assert out["failure_kind"] == "rate-limited"
        return usage._parse_ts(out.get("retry_at"))

    now = datetime.now(timezone.utc)
    secs = retry_at_for(120)
    assert secs is not None and 110 <= (secs - now).total_seconds() <= 130
    dated = retry_at_for(_http_date(now + timedelta(minutes=5)))              # HTTP-date
    assert dated is not None and 280 <= (dated - now).total_seconds() <= 320
    huge = retry_at_for(10 * 86400)                                           # 24시간으로 자른다
    assert huge is not None and 86300 <= (huge - now).total_seconds() <= 86500
    for bad in (None, 0, -5, "soon", "nan", "inf", _http_date(now - timedelta(minutes=5))):
        assert retry_at_for(bad) is None, bad
    # 헤더 객체가 아예 없는 HTTPError(기존 테스트가 이렇게 만든다)도 죽지 않는다
    out = _claude_failing_with(monkeypatch, tmp_path, urllib.error.HTTPError("https://x", 429, "x", None, None))
    assert out["failure_kind"] == "rate-limited" and "retry_at" not in out


def test_provider_keeps_the_cached_429_until_retry_at_even_when_forced(monkeypatch, unsealed_usage_snapshot):
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    calls = []
    state = {"retry_at": _iso_in(600)}

    def fn(force=False):
        calls.append(force)
        return {"status": "error", "windows": [], "error": "HTTP 429", "failure_kind": "rate-limited",
                "retry_at": state["retry_at"], "as_of": usage._now_iso()}

    first = usage._provider("claude", fn, False)
    assert len(calls) == 1 and first["retry_at"] == state["retry_at"]
    for refresh in (False, True, True):                 # 강제 새로 고침도 Retry-After 를 넘지 못한다
        assert usage._provider("claude", fn, refresh) is first
    assert len(calls) == 1
    # Retry-After 가 지나면 다시 부른다
    state["retry_at"] = _iso_in(-1)
    usage._cache["claude"] = (usage._cache["claude"][0], {**usage._cache["claude"][1], "retry_at": _iso_in(-1)})
    usage._provider("claude", fn, True)
    assert len(calls) == 2


def test_failure_kind_matrix(tmp_path, monkeypatch):
    cases = [
        (_http_error(401), "auth_expired", "stale-token"),
        (_http_error(403), "auth_expired", "stale-token"),
        (_http_error(429, 30), "error", "rate-limited"),
        (_http_error(500), "error", "server"),
        (_http_error(404), "error", "server"),
        (urllib.error.URLError("down"), "error", "network"),
        (TimeoutError("slow"), "error", "network"),
        (json.JSONDecodeError("bad", "x", 0), "error", "parse"),
        (KeyError("k"), "error", "parse"),
        (RuntimeError("unclassified"), "error", None),
    ]
    for exc, status, kind in cases:
        out = _claude_failing_with(monkeypatch, tmp_path, exc)
        assert out["status"] == status, exc
        assert out.get("failure_kind") == kind, exc
        assert out["windows"] == []
    # 기존 error 문자열은 바이트 그대로
    assert _claude_failing_with(monkeypatch, tmp_path, _http_error(500))["error"] == "HTTP 500"
    assert _claude_failing_with(monkeypatch, tmp_path, urllib.error.URLError("down"))["error"] == "Usage lookup failed (URLError)"
    # 크레덴셜이 없거나 못 읽으면 missing-credentials
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: tmp_path / "없음.json")
    assert usage.claude_usage(force=True)["failure_kind"] == "missing-credentials"
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: bad)
    assert usage.claude_usage(force=True)["failure_kind"] == "missing-credentials"
    # kimi — 같은 분류
    kcreds = _write_kimi_creds(tmp_path)
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: kcreds)
    for exc, kind in ((_http_error(401), "stale-token"), (_http_error(429, 60), "rate-limited"),
                      (_http_error(502), "server"), (urllib.error.URLError("x"), "network")):
        monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token, exc=exc: (_ for _ in ()).throw(exc))
        out = usage.kimi_account()
        assert out["failure_kind"] == kind and out["windows"] == []
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: tmp_path / "없음.json")
    assert usage.kimi_account()["failure_kind"] == "missing-credentials"


def test_kimi_usage_lifts_the_account_failure_to_the_top_level(tmp_path, monkeypatch):
    """kimi 의 창은 `account` 아래라 실패 칸도 최상위로 올라와야 화면이 사유를 말한다."""
    monkeypatch.setattr(usage, "_quota_value", lambda provider, key: None)
    monkeypatch.setattr(usage, "kimi_account", lambda: {"status": "error", "error": "HTTP 429", "windows": [],
                                                        "failure_kind": "rate-limited", "retry_at": _iso_in(90)})
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [])
    out = usage.kimi_usage(force=True)
    assert out["failure_kind"] == "rate-limited" and out["retry_at"]
    wire = tmp_path / "wire.jsonl"
    wire.write_text(json.dumps({"type": "usage.record", "time": int(time.time() * 1000),
                                "usage": {"inputOther": 5, "output": 5}}) + "\n", encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [wire])
    out = usage.kimi_usage(force=True)
    assert out["status"] == "ok" and out["failure_kind"] == "rate-limited" and out["account_error"] == "HTTP 429"
    assert "account" not in out and "percent" not in out and usage._windows_of(out) == []


def test_failures_never_carry_the_token(tmp_path, monkeypatch):
    """센티널을 크레덴셜 파일 · 예외 메시지 · URL · 헤더에 심고, 실패 응답과 캐시 전체에 그 문자열이 없다(D30)."""
    creds = tmp_path / ".credentials.json"
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": _SENTINEL, "refreshToken": _SENTINEL,
                                                   "subscriptionType": "max"}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: creds)
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    # (예외, 기대하는 failure_kind) — 일곱 길이 **전부 프로바이더 함수에 닿아야** 한다. 첫 429 가 캐시에 남긴 retry_at 이 뒤 경우를
    # 캐시 값으로 돌려보내면 그 갈래의 str(e) 누출은 아무도 못 본다(평가 FAIL #4) — 그래서 경우마다 캐시를 비우고 호출 수를 센다.
    cases = [
        (_http_error(429, 45, leak=True), "rate-limited"),
        (_http_error(429, _SENTINEL, leak=True), "rate-limited"),        # 못 읽는 Retry-After 대신 비밀이 없는 대기 시각을 만든다
        (_http_error(401, leak=True), "stale-token"),
        (_http_error(500, leak=True), "server"),
        (urllib.error.URLError(f"reason {_SENTINEL}"), "network"),
        (TimeoutError(_SENTINEL), "network"),
        (ValueError(_SENTINEL), "parse"),
    ]
    reached = []
    for exc, kind in cases:
        monkeypatch.setattr(usage, "_cache", {})
        before = len(reached)

        def boom(token, exc=exc):
            reached.append(exc)
            raise exc
        monkeypatch.setattr(usage, "_fetch_claude_usage", boom)
        out = usage._provider("claude", usage.claude_usage, True)
        assert len(reached) == before + 1, exc                    # 이 경우가 실제로 프로바이더 함수에 닿았다
        assert out.get("failure_kind") == kind, exc
        assert _SENTINEL not in json.dumps(out), exc
        assert _SENTINEL not in json.dumps({k: v[1] for k, v in usage._cache.items()}), exc
    assert len(reached) == len(cases)
    # 센티널 헤더도 429라 대기하되 헤더의 비밀값은 응답에 싣지 않는다.
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_fetch_claude_usage", lambda token: (_ for _ in ()).throw(_http_error(429, _SENTINEL, leak=True)))
    limited = usage._provider("claude", usage.claude_usage, True)
    assert usage._retry_active(limited)
    assert _SENTINEL not in json.dumps(limited)
    # 예외가 `fn` 밖으로 나온 경우(`_provider` 의 바깥 except)도 같다
    monkeypatch.setattr(usage, "_cache", {})
    out = usage._provider("claude", lambda force=False: (_ for _ in ()).throw(urllib.error.URLError(_SENTINEL)), True)
    assert out["failure_kind"] == "network" and _SENTINEL not in json.dumps(out)
    # kimi — access · refresh 둘 다
    kcreds = tmp_path / "kimi-code.json"
    kcreds.write_text(json.dumps({"access_token": _SENTINEL, "refresh_token": _SENTINEL, "expires_at": 0}), encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: kcreds)
    monkeypatch.setattr(usage, "_fetch_kimi_refresh", lambda rt: (_ for _ in ()).throw(RuntimeError(_SENTINEL)))
    monkeypatch.setattr(usage, "_fetch_kimi_usages", lambda token: (_ for _ in ()).throw(_http_error(429, 30, leak=True)))
    out = usage.kimi_account()
    assert out["failure_kind"] == "rate-limited" and _SENTINEL not in json.dumps(out)


def _windows(percent, resets_in=3600):
    return [{"id": "weekly_all", "label": "Weekly (all)", "percent": percent, "resets_at": _iso_in(resets_in),
             "severity": "critical"}]


def _sequence_provider(monkeypatch, results):
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    queue = list(results)

    def fn(force=False):
        return dict(queue.pop(0))

    return lambda: usage._provider("claude", fn, True)


def test_last_ok_is_a_separate_field_and_windows_stay_empty(monkeypatch, unsealed_usage_snapshot):
    ok = {"status": "ok", "windows": _windows(99.0), "as_of": usage._now_iso(), "plan": "max"}
    fail = {"status": "error", "windows": [], "error": "HTTP 500", "failure_kind": "server", "as_of": usage._now_iso()}
    call = _sequence_provider(monkeypatch, [ok, fail, fail, ok])
    first = call()
    assert "last_ok" not in first and first["windows"][0]["percent"] == 99.0
    second = call()
    assert second["windows"] == [] and second["status"] == "error"          # windows 의 뜻은 그대로
    assert second["last_ok"]["windows"][0]["percent"] == 99.0
    assert second["last_ok"]["as_of"] == ok["as_of"] and second["last_ok"]["plan"] == "max"
    third = call()                                                          # 연속 실패 - 처음 성공값을 이어 든다
    assert third["windows"] == [] and third["last_ok"]["as_of"] == ok["as_of"]
    assert "last_ok" not in call()                                          # 다시 성공하면 사라진다


def test_last_ok_age_caps_and_kinds(monkeypatch, unsealed_usage_snapshot):
    def after_failure(age_s, kind):
        ok = {"status": "ok", "windows": _windows(50.0), "as_of": _iso_in(-age_s)}
        fail = {"status": "error", "windows": [], "failure_kind": kind, "as_of": usage._now_iso()}
        call = _sequence_provider(monkeypatch, [ok, fail])
        call()
        return call()

    assert "last_ok" in after_failure(60, "server")
    assert "last_ok" not in after_failure(31 * 60, "server")                # 일반 실패는 30분
    assert "last_ok" in after_failure(31 * 60, "rate-limited")              # 429 는 24시간
    assert "last_ok" not in after_failure(25 * 3600, "rate-limited")
    assert "last_ok" not in after_failure(60, "missing-credentials")        # 로그아웃 뒤에는 옛 값을 안 든다
    assert "last_ok" not in after_failure(60, None)                         # 분류 안 된 실패도


def test_stale_last_ok_never_triggers_a_proactive_fallback(monkeypatch, unsealed_usage_snapshot):
    """99% 를 본 뒤 조회가 실패하면 last_ok 에만 99% 가 남고 라우팅이 읽는 자리(windows · account.windows · percent)는 비어 있다.
    러너의 사전 폴백은 거짓이고 `_quota` 는 모른다. 대조군 - 99% 가 살아 있을 때는 전환한다."""
    from types import SimpleNamespace

    from backend.executor.team_runner import TeamRunner

    ok = {"status": "ok", "windows": _windows(99.0), "as_of": usage._now_iso()}
    fail = {"status": "error", "windows": [], "error": "HTTP 500", "failure_kind": "server", "as_of": usage._now_iso()}
    bodies = iter([ok, fail])
    monkeypatch.setattr(usage, "claude_usage", lambda force=False: dict(next(bodies)))
    for name in ("codex", "kimi", "grok", "antigravity"):
        monkeypatch.setattr(usage, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)

    runner = SimpleNamespace(_fb_threshold=95, _USAGE_PROVIDER_KEY=TeamRunner._USAGE_PROVIDER_KEY)
    entry = {"id": "claude-code", "provider": "anthropic"}
    assert TeamRunner._provider_over_threshold(runner, entry) is True       # 99% 가 살아 있다 - 대조군
    usage.snapshot(refresh=True)                                            # 이제 실패 응답이 캐시에 든다
    claude = usage.snapshot(cached_only=True)["providers"]["claude"]
    assert claude["windows"] == [] and claude["last_ok"]["windows"][0]["percent"] == 99.0
    assert TeamRunner._provider_over_threshold(runner, entry) is False
    quota = usage._quota(claude)
    assert quota["known"] is False and quota["remaining_percent"] is None and quota["windows"] == []


def test_codex_and_kimi_windows_carry_severity():
    for pct, sev in ((0, "normal"), (69.9, "normal"), (70, "warning"), (89.9, "warning"), (90, "critical"), (100, "critical")):
        win = usage._codex_window("primary", {"used_percent": pct, "window_minutes": 10080, "resets_at": 1784711768})
        assert win["severity"] == sev and win["percent"] == pct and win["label"] == "Weekly"
        kimi = usage._kimi_quota_window("Weekly", {"limit": "1000", "used": str(round(pct * 10))})
        assert kimi["severity"] == sev and kimi["percent"] == pct
    assert "severity" not in usage._codex_window("primary", {"used_percent": None, "window_minutes": 300})
    assert "severity" not in usage._kimi_quota_window("Weekly", {"limit": "0", "used": "0"})
    assert usage._kimi_quota_window("Weekly", {"limit": "100", "used": "70"})["percent"] == 70.0   # 기존 칸 무변경


def test_quota_selection_is_unchanged():
    """`_windows_of` 로 뽑은 뒤에도 `_quota` 는 같은 창을 고른다(kimi 형 · 일반 형 · 계정 쿼터 실패 형)."""
    fresh = usage._now_iso()
    future = _iso_in(3600)
    generic = {"status": "ok", "as_of": fresh, "windows": [{"percent": 40, "resets_at": future}, {"percent": None}]}
    kimi = {"status": "ok", "as_of": fresh, "windows": [], "percent": 5,
            "account": {"status": "ok", "as_of": fresh, "windows": [{"percent": 61, "resets_at": future}]}}
    failed_account = {"status": "ok", "as_of": fresh, "windows": [{"percent": 12, "resets_at": future}],
                      "account": {"status": "error", "windows": [{"percent": 99}]}}
    assert usage._quota(generic)["remaining_percent"] == 60
    assert usage._quota(kimi)["remaining_percent"] == 39
    assert usage._quota(failed_account)["remaining_percent"] == 88
    assert usage._windows_of({"account": {"status": "ok", "windows": [{"percent": 1}, "x"]}}) == [{"percent": 1}]
