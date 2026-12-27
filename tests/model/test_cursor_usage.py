"""Cursor 실패·폴백 계약. JWT와 수치는 독립적으로 만든 가짜 값만 쓴다."""
import json
import http.client
import sqlite3
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import usage, usage_sources as src
from backend.usage_providers import cursor
from _optional import has
from tests.model.test_usage_sources import jwt, plant, cursor_doc

_credential_paths = src.credential_paths


@pytest.fixture
def summary():
    return json.loads((Path(__file__).parent / "fixtures/cursor-usage-summary.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("claims", [{"sub": "old", "exp": 1}, {}, {"sub": []}, {"sub": " "},
                                    {"sub": "old", "exp": False}, {"sub": "old", "exp": "invalid"}])
@pytest.mark.parametrize("desktop", [False, True])
def test_bad_earlier_token_falls_through(tmp_path, monkeypatch, claims, desktop):
    expired = tmp_path / "first.json"
    expired.write_text(json.dumps({"accessToken": jwt(claims)}), encoding="utf-8")
    token = jwt({"sub": "fresh", "exp": 4102444800})
    fresh = tmp_path / ("state.vscdb" if desktop else "next.json")
    if desktop:
        with sqlite3.connect(fresh) as db:
            db.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
            db.execute("INSERT INTO ItemTable VALUES (?, ?)", ("cursorAuth/accessToken", token))
    else:
        fresh.write_text(json.dumps({"accessToken": token}), encoding="utf-8")
    monkeypatch.setattr(src, "credential_paths", lambda _: [expired, fresh])
    seen = []
    monkeypatch.setattr(src, "_request", lambda url, headers: seen.append(headers) or cursor_doc())
    assert src.cursor_usage()["status"] == "ok"
    assert seen[0]["Cookie"].endswith(token)
    assert seen[0]["Accept"] == "application/json"
    assert seen[0]["Referer"] == "https://cursor.com/dashboard"


@pytest.mark.parametrize("same_account", [False, True])
def test_cross_account_fallthrough_is_display_only(tmp_path, monkeypatch, same_account):
    earlier, desktop = tmp_path / "auth.json", tmp_path / "state.vscdb"
    earlier.write_text(json.dumps({"accessToken": jwt({"sub": "cli-account", "exp": 1})}), encoding="utf-8")
    with sqlite3.connect(desktop) as db:
        db.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
        db.execute("INSERT INTO ItemTable VALUES (?, ?)", ("cursorAuth/accessToken", jwt({
            "sub": "cli-account" if same_account else "desktop-account", "exp": 4102444800})))
    monkeypatch.setattr(src, "credential_paths", lambda _: [earlier, desktop])
    doc = cursor_doc()
    doc["individualUsage"]["plan"]["totalPercentUsed"] = 100
    monkeypatch.setattr(src, "_request", lambda *a: doc)
    value = src.cursor_usage()
    assert value["status"] == "ok" and value["cli_account_match"] is same_account
    assert len(value["windows"]) == 3
    row = usage._default_account("cursor", value, "fabricated-cli-profile", "fabricated-plan")
    assert (row["email"] is not None) is same_account
    quota = usage._quota(value, submodel="auto")
    assert quota["known"] is same_account
    if has("backend.platform_agents"):              # Del 의 몫 계산 - 공개판에는 Del 이 없다(D663)
        from backend import platform_agents

        del_quota = platform_agents._quota(value, "auto", {"quota": quota})
        assert del_quota["known"] is same_account
    if not same_account:
        assert all(w.get("account_only") is True for w in value["windows"])
        assert "cli-account" not in json.dumps(value) and "desktop-account" not in json.dumps(value)
    # 마지막 정상값도 CLI 메일을 다시 붙이는 구멍이 되어서는 안 된다.
    failure = {"status": "error", "failure_kind": "server", "windows": []}
    previous = usage._with_last_ok(failure, value)
    repeated = usage._with_last_ok(failure, previous)
    assert repeated["last_ok"]["cli_account_match"] is same_account
    row = usage._default_account("cursor", repeated, "fabricated-cli-profile", None)
    assert (row["email"] is not None) is same_account


def test_unbound_desktop_fallback_does_not_claim_cli_quota(tmp_path, monkeypatch):
    desktop = tmp_path / "state.vscdb"
    with sqlite3.connect(desktop) as db:
        db.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
        db.execute("INSERT INTO ItemTable VALUES (?, ?)", ("cursorAuth/accessToken", jwt({"sub": "desktop"})))
    monkeypatch.setattr(src, "credential_paths", lambda _: [tmp_path / "absent.json", desktop])
    monkeypatch.setattr(src, "_request", lambda *a: cursor_doc())
    value = src.cursor_usage()
    assert value["status"] == "ok" and value["cli_account_match"] is False
    assert usage._default_account("cursor", value, "fake-cli-profile", None)["email"] is None
    assert not usage._quota(value, submodel="auto")["known"]


def test_real_credential_path_order_is_locked(tmp_path, monkeypatch):
    monkeypatch.setattr(src.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert _credential_paths("cursor") == [tmp_path / "appdata/Cursor/auth.json",
        tmp_path / "home/.cursor/auth.json", tmp_path / "home/.cursor/cli/auth.json",
        tmp_path / "xdg/cursor/auth.json", tmp_path / "appdata/Cursor/User/globalStorage/state.vscdb"]


def test_first_fresh_token_wins_and_all_stale_do_not_call_network(tmp_path, monkeypatch):
    paths = [tmp_path / f"{i}.json" for i in range(3)]
    tokens = [jwt({"sub": str(i), "exp": exp}) for i, exp in enumerate([1, 4102444800, 4102444800])]
    for path, token in zip(paths, tokens):
        path.write_text(json.dumps({"accessToken": token}), encoding="utf-8")
    monkeypatch.setattr(src, "credential_paths", lambda _: paths)
    assert src._cursor_token() == tokens[1]
    monkeypatch.setattr(src, "credential_paths", lambda _: paths[:1])
    monkeypatch.setattr(src, "_request", lambda *a: pytest.fail("stale token sent"))
    assert src.cursor_usage()["failure_kind"] == "stale-token"


@pytest.mark.parametrize("enabled,count", [(False, 0), (True, 3), (None, 3), (0, 3), ("yes", 3), ("missing", 3)])
def test_plan_enabled_unless_explicitly_false(enabled, count):
    doc = cursor_doc()
    if enabled == "missing":
        doc["individualUsage"]["plan"].pop("enabled")
    else:
        doc["individualUsage"]["plan"]["enabled"] = enabled
    result = src.parse_cursor(doc)
    assert len(result["windows"]) == count
    if count == 0:
        assert result["detail"] == "plan-disabled"


def test_real_key_fixture_with_fabricated_values(summary):
    value = src.parse_cursor(summary)
    assert value["plan"] == "Pro" and value["status"] == "ok"
    assert [(w["id"], w["percent"]) for w in value["windows"]] == [
        ("included", 27), ("auto", 18), ("api", 72), ("on_demand", 17.5)]
    assert value["on_demand"] == {"enabled": True, "spent_usd": 4.2, "limit_usd": 24}
    summary["isUnlimited"] = True
    assert [w["id"] for w in src.parse_cursor(summary)["windows"]] == ["on_demand"]


@pytest.mark.parametrize("enabled,used,limit,count", [(True, 0, 100, 1), (False, 20, 100, 0),
    (None, 20, 100, 0), (True, 20, 0, 0), (True, 20, -1, 0), (True, None, 100, 0), (True, 20, None, 0)])
def test_on_demand_requires_enabled_and_a_positive_limit(enabled, used, limit, count):
    doc = {"individualUsage": {"onDemand": {"enabled": enabled, "used": used, "limit": limit}}}
    assert len(src.parse_cursor(doc)["windows"]) == count


@pytest.mark.parametrize("doc,detail", [({}, "no-windows"), ([], "unreadable"),
    ({"individualUsage": []}, "unreadable"), ({"individualUsage": {"plan": {"enabled": False}}}, "plan-disabled")])
def test_no_data_reasons_are_fixed_strings(doc, detail):
    result = src.parse_cursor(doc)
    assert result["status"] == "no_data" and result["detail"] == detail


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("code,status,kind", [(401, "auth_expired", "stale-token"), (403, "error", "server"),
    (429, "error", "rate-limited"), (500, "error", "server"), (302, "error", "server")])
def test_http_error_mapping_never_exposes_secrets(tmp_path, monkeypatch, legacy, code, status, kind):
    token = jwt({"sub": "fake-user", "exp": 4102444800})
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": token})
    def request(url, headers):
        if legacy and url.endswith("usage-summary"):
            return {}
        raise urllib.error.HTTPError(url, code, token, {"Retry-After": "125", "Set-Cookie": token}, None)
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert (value["status"], value["failure_kind"]) == (status, kind)
    assert token not in json.dumps(value) and "fake-user" not in json.dumps(value)
    if code == 429:
        delta = (usage._parse_ts(value["retry_at"]) - datetime.now(timezone.utc)).total_seconds()
        assert 120 < delta <= 125


@pytest.mark.parametrize("exc", [json.JSONDecodeError("private-body", "private-body", 0),
    UnicodeDecodeError("utf-8", b"private-body", 0, 1, "private-reason"), ValueError("private-body")])
def test_parse_errors_are_sanitized(tmp_path, monkeypatch, exc):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt({"sub": "fake-user"})})
    def request(*a):
        raise exc
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert value["status"] == "error" and value["failure_kind"] == "parse"
    assert "private" not in json.dumps(value)


def test_legacy_fallback_selects_highest_limit_and_escapes_subject(tmp_path, monkeypatch):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt({"sub": "fake/user?&"})})
    calls = []
    def request(url, headers):
        calls.append((url, headers))
        return {} if len(calls) == 1 else {"startOfMonth": "2027-12-04T01:00:00Z",
            "small": {"numRequests": 15, "maxRequestUsage": 20},
            "large": {"numRequests": 50, "maxRequestUsage": 200},
            "broken": {"numRequests": True, "maxRequestUsage": 1000}}
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert calls[1][0] == "https://cursor.com/api/usage?user=fake%2Fuser%3F%26"
    assert calls[0][1] == calls[1][1]
    assert value["status"] == "ok" and len(value["windows"]) == 1 and "detail" not in value
    assert value["windows"][0]["percent"] == 25
    assert value["resets_at"] == "2028-01-04T01:00:00+00:00"


@pytest.mark.parametrize("doc", [cursor_doc(), {"isUnlimited": True},
    {"individualUsage": {"onDemand": {"enabled": True, "used": 10, "limit": 100}}}])
def test_usable_summary_does_not_call_legacy(tmp_path, monkeypatch, doc):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt({"sub": "fake-user"})})
    def request(url, headers):
        assert url.endswith("usage-summary")
        return doc
    monkeypatch.setattr(src, "_request", request)
    assert src.cursor_usage()["status"] == "ok"


def test_accounts_preserve_cursor_windows_and_no_data_detail(summary):
    value = {**src.parse_cursor(summary), "as_of": usage._now_iso()}
    row = usage._default_account("cursor", value, None, None)
    assert row["status"] == "ok" and len(row["windows"]) == 4
    assert row["on_demand"]["limit_usd"] == 24
    row = usage._default_account("cursor", src.parse_cursor({}), None, None)
    assert row["detail"] == "no-windows"


def test_on_demand_spend_limit_is_not_a_cli_exhaustion_gate(summary):
    summary["individualUsage"]["onDemand"]["used"] = 2400
    value = {**src.parse_cursor(summary), "as_of": usage._now_iso()}
    quota = usage._quota(value, submodel="auto")
    assert len(quota["all_windows"]) == 4
    assert quota["remaining_percent"] == 73
    if has("backend.platform_agents"):              # Del 의 몫 계산 - 공개판에는 Del 이 없다(D663)
        from backend import platform_agents

        assert platform_agents._quota(value, "auto", {"quota": quota})["remaining_percent"] == 73


@pytest.mark.parametrize("summary,detail", [({}, "no-windows"),
    ({"individualUsage": {"plan": {"enabled": False}}}, "plan-disabled"),
    ({"individualUsage": []}, "unreadable")])
def test_legacy_200_without_usable_rows_preserves_no_data(tmp_path, monkeypatch, summary, detail):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt({"sub": "fake-user"})})
    calls = []
    def request(url, headers):
        calls.append(url)
        return summary if len(calls) == 1 else {"broken": {"numRequests": None, "maxRequestUsage": 20}}
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert len(calls) == 2 and value["status"] == "no_data" and value["detail"] == detail
    assert value["source"] == "Cursor usage-summary API" and value["windows"] == []


@pytest.mark.parametrize("exc", [urllib.error.URLError("private-detail"), TimeoutError("private-detail"),
    http.client.IncompleteRead(b"private-body")])
def test_network_errors_never_become_missing_credentials(tmp_path, monkeypatch, exc):
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": jwt({"sub": "fake-user"})})
    def request(*a):
        raise exc
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert value["status"] == "error" and value["failure_kind"] == "network"
    assert "private" not in json.dumps(value)


def test_failed_legacy_preserves_summary_metadata_and_account_binding(monkeypatch):
    token = jwt({"sub": "fake-desktop"})
    monkeypatch.setattr(cursor, "_cursor_credential", lambda: (token, False))
    def request(url, headers):
        if url.endswith("usage-summary"):
            return {"membershipType": "pro", "individualUsage": {"plan": {"enabled": False},
                    "onDemand": {"enabled": False, "used": 100}}}
        raise urllib.error.HTTPError(url, 403, "private-detail", {}, None)
    monkeypatch.setattr(src, "_request", request)
    value = src.cursor_usage()
    assert value["status"] == "error" and value["failure_kind"] == "server"
    assert value["plan"] == "Pro" and value["on_demand"]["spent_usd"] == 1
    assert value["detail"] == "plan-disabled" and value["cli_account_match"] is False
    assert usage._default_account("cursor", value, "fake-cli-profile", None)["email"] is None


def test_success_ignores_sensitive_unknown_response_fields(tmp_path, monkeypatch, summary):
    token = jwt({"sub": "fake-private-subject", "exp": 4102444800})
    plant(tmp_path, monkeypatch, "cursor", {"accessToken": token})
    summary.update(accessToken=token, email="fake-private-email", cookie="fake-private-cookie", jwt={"sub": "fake-private-subject"})
    monkeypatch.setattr(src, "_request", lambda *a: summary)
    serialized = json.dumps(src.cursor_usage())
    for value in (token, "fake-private-email", "fake-private-cookie", "fake-private-subject"):
        assert value not in serialized


def test_shared_request_keeps_timeout_and_disables_redirects(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, size): return b"{}"
    class Opener:
        def open(self, request, timeout):
            assert timeout == 10
            return Response()
    def build(handler):
        assert handler.redirect_request(None, None, 302, None, None, "https://example.invalid") is None
        return Opener()
    monkeypatch.setattr(src.urllib.request, "build_opener", build)
    assert src._request("https://cursor.com/api/usage-summary", {}) == {}
