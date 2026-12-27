"""Cursor 대시보드 계량. 자격과 응답 원문은 반환하거나 기록하지 않는다."""
from __future__ import annotations

import base64
import json
import sqlite3
import time
import urllib.error
import urllib.parse
from contextlib import closing

from backend.usage_ledger import number


def _jwt(token):
    try:
        doc = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==="))
        return doc if isinstance(doc, dict) else {}
    except (ValueError, IndexError, TypeError):
        return {}


def _fresh(payload):
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip() or len(sub) > 512:
        return False
    expiry = payload.get("exp")
    return expiry is None or (number(expiry) is not None and expiry > time.time())


def _cursor_credential():
    # 기존 monkeypatch 봉인과 다른 공급자의 공용 I/O를 유지한다.
    from backend import usage_sources as src

    stale = None
    cli_sub = None
    for path in src.credential_paths("cursor"):
        if path.suffix == ".vscdb":
            if not path.is_file():
                continue
            try:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                    row = db.execute("SELECT value FROM ItemTable WHERE key = ?",
                                     ("cursorAuth/accessToken",)).fetchone()
                    token = row[0] if row else None
            except (OSError, sqlite3.Error):
                continue
        else:
            token = src._json(path).get("accessToken")
        if isinstance(token, str) and 0 < len(token) <= 32768:
            claims = _jwt(token)
            sub = claims.get("sub")
            # CLI 프로필 메일을 desktop의 다른 계정에 붙이지 않는다. 식별값은 함수 밖에 싣지 않는다.
            if path.suffix != ".vscdb" and cli_sub is None and isinstance(sub, str) and sub.strip() and len(sub) <= 512:
                cli_sub = sub
            if _fresh(claims):
                return token, cli_sub is not None and sub == cli_sub
            stale = stale or token
    return stale, False


def _cursor_token():
    return _cursor_credential()[0]


def _window(ident, label, percent, reset, scopes):
    from backend import usage

    return {"id": ident, "label": label, "percent": max(0, percent),
            "resets_at": reset, "severity": usage._severity_of(percent), "scope_families": scopes}


def parse_cursor(doc):
    from backend import usage

    unreadable = not isinstance(doc, dict)
    doc = doc if isinstance(doc, dict) else {}
    reset = doc.get("billingCycleEnd")
    reset = reset if usage._parse_ts(reset) else None
    individual = doc.get("individualUsage")
    unreadable |= individual is not None and not isinstance(individual, dict)
    individual = individual if isinstance(individual, dict) else {}
    plan = individual.get("plan")
    unreadable |= plan is not None and not isinstance(plan, dict)
    plan = plan if isinstance(plan, dict) else {}
    demand = individual.get("onDemand")
    unreadable |= demand is not None and not isinstance(demand, dict)
    demand = demand if isinstance(demand, dict) else {}
    windows = []
    unlimited = doc.get("isUnlimited") is True
    if plan.get("enabled") is not False and not unlimited:
        for key, label, field, scopes in (
                ("included", "Included", "totalPercentUsed", []),
                ("auto", "Auto", "autoPercentUsed", ["auto"]),
                ("api", "API", "apiPercentUsed", ["cursor-api"])):
            pct = number(plan.get(field))
            if pct is not None:
                windows.append(_window(key, label, pct, reset, scopes))
    spent, limit = number(demand.get("used")), number(demand.get("limit"))
    on_demand = {"enabled": demand.get("enabled") if isinstance(demand.get("enabled"), bool) else None,
                 "spent_usd": spent / 100 if spent is not None else None}
    if limit is not None:
        on_demand["limit_usd"] = limit / 100
    if demand.get("enabled") is True and spent is not None and limit is not None and limit > 0:
        pct = number(spent / limit * 100)
        if pct is not None:
            windows.append({**_window("on_demand", "On-demand", pct, reset, []), "account_only": True})
    name = usage._plan_text(doc.get("membershipType"))
    name = {"ultra": "Ultra", "pro": "Pro", "pro_plus": "Pro+", "free": "Free"}.get(name, name)
    result = {"status": "ok" if windows or unlimited else "no_data", "plan": name, "windows": windows,
              "resets_at": reset, "unlimited": unlimited, "on_demand": on_demand}
    if result["status"] == "no_data":
        result["detail"] = "unreadable" if unreadable else (
            "plan-disabled" if plan.get("enabled") is False else "no-windows")
    return result


def _legacy_window(doc):
    """요청 수 기반 옛 응답에서 한도가 가장 큰 유효 모델 행 하나만 읽는다."""
    from backend import usage

    if not isinstance(doc, dict):
        return None
    candidates = []
    for row in doc.values():
        if not isinstance(row, dict):
            continue
        used, limit = number(row.get("numRequests")), number(row.get("maxRequestUsage"))
        if used is not None and used >= 0 and limit is not None and limit > 0:
            pct = number(used / limit * 100)
            if pct is not None:
                candidates.append((limit, pct))
    if not candidates:
        return None
    start = usage._parse_ts(doc.get("startOfMonth"))
    reset = None
    if start:
        # 다음 청구월 경계. 월말도 날짜를 잃지 않도록 다음 달의 마지막 날로 제한한다.
        import calendar
        year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
        if year <= 9999:
            reset = start.replace(year=year, month=month,
                                  day=min(start.day, calendar.monthrange(year, month)[1])).isoformat()
    return _window("included", "Included", max(candidates)[1], reset, [])


def _failed(base, exc):
    from backend import usage

    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return {**base, "status": "auth_expired", "failure_kind": "stale-token",
                    "error": "Sign in to Cursor again"}
        if exc.code == 429:
            return {**base, "status": "error", **usage._http_failure(exc),
                    "error": "Rate limited; retry later"}
        return {**base, "status": "error", "failure_kind": "server", "error": "Cursor usage server error"}
    kind = usage._failure_of_exc(exc) or {"failure_kind": "network"}
    return {**base, "status": "error", **kind, "error": "Cursor usage lookup failed"}


def cursor_usage(force=False):
    from backend import usage_sources as src

    base = src._base("Cursor usage-summary API")
    token, cli_match = _cursor_credential()
    if not token:
        return base
    payload = _jwt(token)
    if not _fresh(payload):
        return {**base, "status": "auth_expired", "error": "Sign in to Cursor again",
                "failure_kind": "stale-token"}
    sub = payload["sub"]
    result = None
    try:
        cookie = urllib.parse.quote(sub, safe="") + "%3A%3A" + token
        headers = {"Cookie": "WorkosCursorSessionToken=" + cookie, "Accept": "application/json",
                   "Origin": "https://cursor.com", "Referer": "https://cursor.com/dashboard"}
        result = parse_cursor(src._request("https://cursor.com/api/usage-summary", headers))
        result["cli_account_match"] = cli_match
        if result["status"] == "no_data":
            doc = src._request("https://cursor.com/api/usage?" + urllib.parse.urlencode({"user": sub}), headers)
            window = _legacy_window(doc)
            if window:
                result.update(status="ok", windows=[window], resets_at=window["resets_at"])
                result.pop("detail", None)
                base["source"] = "Cursor legacy usage API"
        if not cli_match:
            for window in result["windows"]:
                window["account_only"] = True
        return {**{k: v for k, v in base.items() if k not in ("error", "failure_kind")}, **result}
    except Exception as exc:
        return _failed({**base, **(result or {})}, exc)
