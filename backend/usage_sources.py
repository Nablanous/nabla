"""CLI 자격으로 읽는 Cursor·Gemini·Grok의 공급자 계량. 비밀은 함수 안에만 둔다.

Cursor API는 공개 문서가 없는 내부 인터페이스이며 필드를 읽을 수 없으면 미상으로 남긴다.
Gemini 계약 출처: https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/code_assist/server.ts
Grok billing의 credits 응답은 구독 한도를 항상 주지는 않는다. 숫자를 추정하지 않는다.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or {"https": 443, "http": 80}.get(scheme)


class _SameOrigin(urllib.request.HTTPRedirectHandler):
    """로그인 토큰을 처음 보낸 출처(scheme · 호스트 · 포트) 밖으로 내보내지 않는다. urllib 은 리다이렉트를 따라가며 `Authorization` 을 새 주소에도 그대로 싣는다.
    다른 출처로 가라는 답은 따라가지 않고 그 3xx 로 끝난다(`HTTPError`)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            if _origin(newurl) != _origin(req.full_url):
                return None
        except ValueError:                       # 읽을 수 없는 주소는 다른 출처다
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_signed_in(req: urllib.request.Request, *, timeout: float):
    """벤더의 로그인 토큰을 실은 요청을 보낸다 - `urlopen` 과 같고 리다이렉트만 같은 출처 안에서 따라간다. 토큰을 싣는 새 자리도 이것을 부른다."""
    return urllib.request.build_opener(_SameOrigin()).open(req, timeout=timeout)


def credential_paths(vendor: str) -> list[Path]:
    """테스트 봉인 지점. 사용자 토큰을 복사하지 않고 공식 저장 위치만 읽는다."""
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or home / ".config")
    if vendor == "cursor":
        return [appdata / "Cursor" / "auth.json", home / ".cursor" / "auth.json",
                home / ".cursor" / "cli" / "auth.json",
                Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "cursor" / "auth.json",
                appdata / "Cursor" / "User" / "globalStorage" / "state.vscdb"]
    if vendor == "gemini":
        return [home / ".gemini" / "oauth_creds.json"]
    return [home / ".grok" / "auth.json"]


def _json(path):
    try:
        if path.stat().st_size > 1024 * 1024:
            return {}
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _base(source):
    from backend import usage
    return {"status": "no_auth", "windows": [], "plan": None, "quality": "measured",
            "source": source, "as_of": usage._now_iso(), "error": "Not connected",
            "failure_kind": "missing-credentials"}


def _request(url, headers, body=None):
    """HTTP는 고정된 공급자 URL만 사용한다. 예외·헤더·본문 원문은 공개하지 않는다."""
    req = urllib.request.Request(url, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    # 인증 헤더나 쿠키가 다른 호스트로 전달되지 않게 리다이렉트를 거절한다.
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=10) as response:
        doc = json.loads(response.read(1024 * 1024).decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("Invalid usage response")
    return doc


def _failed(base, exc):
    from backend import usage
    kind = usage._failure_of_exc(exc)
    code = getattr(exc, "code", None)
    expired = code in (401, 403)
    return {**base, "status": "auth_expired" if expired else "error", **kind,
            "error": "Sign in again" if expired else ("Rate limited; retry later" if code == 429
                      else f"Usage lookup failed ({type(exc).__name__})")}


# 기존 호출부와 테스트의 import 경로를 유지한다. 공용 I/O는 이 모듈에 남긴다.
from backend.usage_providers.cursor import cursor_usage, parse_cursor, _cursor_token


def gemini_usage(force=False):
    base = _base("Gemini CLI retrieveUserQuota")
    creds = next((doc for p in credential_paths("gemini") if (doc := _json(p)).get("access_token")), {})
    if not creds:
        return base
    # CLI가 토큰을 갱신한다. 자격 파일을 쓰거나 앱에 OAuth 클라이언트 비밀을 복제하지 않는다.
    expiry = creds.get("expiry_date")
    if isinstance(expiry, (int, float)) and expiry / 1000 <= time.time():
        return {**base, "status": "auth_expired", "error": "Open Gemini CLI to refresh its sign-in",
                "failure_kind": "stale-token"}
    try:
        headers = {"Authorization": "Bearer " + creds["access_token"], "Content-Type": "application/json"}
        fallback = (os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT_ID") or "").strip()
        body = {"metadata": {"ideType": "GEMINI_CLI", "pluginType": "GEMINI", "duetProject": fallback}}
        if fallback:
            body["cloudaicompanionProject"] = fallback
        setup = _request("https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist", headers, body)
        project = setup.get("cloudaicompanionProject") or fallback
        if not isinstance(project, str) or not project.strip():
            return {**base, "status": "no_data", "failure_kind": None,
                    "error": "Quota unknown; open Gemini CLI to finish account setup"}
        # 온보딩·자격 갱신은 CLI 몫이다. 빈 project로 쿼터를 요청하지 않는다.
        doc = _request("https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota", headers,
                       {"project": project.strip()})
        from backend import usage
        from backend.usage_ledger import number
        windows = []
        for bucket in doc.get("buckets") or []:
            remaining = number(bucket.get("remainingFraction"))
            if remaining is None:
                continue
            pct = max(0, min(100, (1 - remaining) * 100))
            model = usage._clean_text(bucket.get("modelId"), 80)
            windows.append({"id": model or "quota", "label": model or "Quota", "percent": pct,
                            "resets_at": bucket.get("resetTime") if usage._parse_ts(bucket.get("resetTime")) else None,
                            "severity": usage._severity_of(pct), "scope_families": [model] if model else []})
        return {**base, "status": "ok" if windows else "no_data", "windows": windows, "error": None,
                "failure_kind": None}
    except Exception as exc:
        return _failed(base, exc)


def _xai_scope(scope) -> bool:
    """`auth.json` 의 이 칸이 xAI 가 낸 로그인인가 - 이름이 `https://auth.x.ai::<client id>` 다(1.0.116, 2026-12-25 실측)."""
    try:
        scheme, host, _ = _origin(str(scope).split("::", 1)[0])
    except ValueError:
        return False
    return scheme == "https" and (host == "x.ai" or host.endswith(".x.ai"))


def grok_billing():
    """1.x 의 로그인으로 읽는 선불 크레딧. 토큰은 그것을 낸 회사의 주소로만 보낸다 - 2.x 의 로그인은 같은 파일의 다른 칸(`cursor::session`)이고 낸 곳이 달라
    `cli-chat-proxy.grok.com` 에 싣지 않는다. 2.x 의 남은 양을 읽는 공식 명령(`grok usage --json`)은 로그인이 있어야 모양을 볼 수 있어 아직 읽지 않는다(D862)."""
    base = _base("Grok Build billing (credits)")
    creds = next((_json(p) for p in credential_paths("grok") if p.is_file()), {})
    keyed = {scope: v for scope, v in creds.items() if isinstance(v, dict)}
    auth = next((v for scope, v in keyed.items() if _xai_scope(scope) and isinstance(v.get("key"), str)), {})
    if not auth and keyed:
        return {**base, "status": "no_data", "failure_kind": None, "error": "Open grok.com/dashboard/usage to see what is left of the plan"}
    if not auth:
        return base
    try:
        doc = _request("https://cli-chat-proxy.grok.com/v1/billing?format=credits",
                       {"Authorization": "Bearer " + auth["key"]})
        from backend import usage
        from backend.usage_ledger import number
        config = doc.get("config") or {}
        balance = config.get("prepaidBalance") or {}
        # credits는 USD가 아니다. config만 오는 계정은 쿼터가 미상이다.
        return {**base, "status": "ok", "error": None, "failure_kind": None,
                "balance_credits": number(balance.get("val")),
                "resets_at": config.get("billingPeriodEnd") if usage._parse_ts(config.get("billingPeriodEnd")) else None}
    except Exception as exc:
        return _failed(base, exc)
