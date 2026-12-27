"""Apps 정본·백업·CAS와 키링 경계. 네트워크·실제 키링·실제 npm은 없다.

연결 시험의 HTTP는 진짜 probe·HttpSession·httpx를 지나고 전송 자리에만 MockTransport를 끼운다.
로컬 앱 시험만 PATH에 둔 가짜 `npx`(이 파일이 쓰는 파이썬 스크립트) 하나를 하위 프로세스로 띄운다.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend import app_connections as apps, app_catalog, atomic_io, harness_capabilities as caps, roster, storage
from backend import app_secrets as real_secrets, app_oauth as real_oauth

from _apps_env import watch_keyring
from _optional import needs


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    docs = {name: {"id": name, "name": name, "runtime": "cli", "engine": {"model_id": "fake"}}
            for name in ("alpha", "beta")}
    monkeypatch.setattr(roster, "get_agent", docs.get)
    monkeypatch.setattr(roster, "list_agents", lambda: list(docs.values()))
    monkeypatch.setattr(apps, "_model_row", lambda doc: {"command": "claude", "interface": "cli"})
    monkeypatch.setattr(roster, "harness_row", lambda *a: {"id": "claude"})
    monkeypatch.setattr(caps, "judge", lambda *a: {"mcp": caps.Verdict(True)})
    values, deleted, revoked = {}, [], []
    locks = defaultdict(threading.RLock)
    def put(agent, app, field, value):
        values[agent, app, field] = value
    def delete(agent, app):
        deleted.append((agent, app))
        for key in list(values):
            if key[:2] == (agent, app):
                values.pop(key)
    async def revoke(agent, app):
        revoked.append((agent, app))
        return True
    monkeypatch.setitem(sys.modules, "backend.app_secrets", SimpleNamespace(
        put=put, get=lambda a, b, f: values.get((a, b, f)), has=lambda a, b, f: (a, b, f) in values,
        delete_all=delete, lock=lambda a, **k: locks[a],
        header_field=lambda n: "header." + n.lower(), env_field=lambda n: "env." + n.lower()))
    oauth = SimpleNamespace(revoke=revoke)
    oauth.prepare_revoke = lambda a, b: lambda: oauth.revoke(a, b)
    monkeypatch.setitem(sys.modules, "backend.app_oauth", oauth)
    return SimpleNamespace(root=tmp_path, docs=docs, values=values, deleted=deleted, revoked=revoked)


def _add(app="filesystem", agents=None, **extra):
    return apps.add({"app": app, "agents": agents or ["alpha"], **extra})


@pytest.fixture
def integrated(isolated, monkeypatch, fake_keyring):
    """실제 MK2 함수와 봉인된 메모리 키링을 잇는다. 모듈 전체를 가짜로 바꾸지 않는다."""
    assert fake_keyring.hermetic
    monkeypatch.setitem(sys.modules, "backend.app_secrets", real_secrets)
    monkeypatch.setitem(sys.modules, "backend.app_oauth", real_oauth)
    return isolated


def test_mk4_custom_payload_uses_real_keyring_and_summary_only(integrated):
    # MK4의 customBody가 보내는 계약. 실제 JS 함수의 직렬화는 apps-view.spec.js가 별도로 잰다.
    body = {"app": "custom-hook", "agents": ["alpha"], "custom": {"name": "Hook", "server": {
        "transport": "http", "url": "https://hooks.example.test/private-route?ticket=fixture-query",
        "headers": {"Authorization": "Basic fixture-auth", "X-Session": "fixture-session"}}}}
    saved = apps.add(body)
    connection = saved["agents"][0]["connections"][0]
    assert connection["server"] == {"transport": "http", "host": "hooks.example.test", "header_count": 2}
    assert connection["state"] == "connected"
    assert json.loads(real_secrets.get("alpha", body["app"], "definition")) == body["custom"]["server"]
    apps.patch("alpha", body["app"], {"enabled": False, "base_revision": saved["agents"][0]["revision"]})
    needles = ["private-route", "fixture-query", "fixture-auth", "fixture-session"]
    for path in (integrated.root / "config/apps").rglob("*.json"):
        assert not any(needle in path.read_text() for needle in needles)
    assert not any(needle in json.dumps(saved) for needle in needles)


@needs("backend.mcp")
def test_custom_stdio_definition_is_opaque_and_real_mk2_cleanup_is_locked(integrated):
    server = {"transport": "stdio", "command": "C:/fixture-private/node.exe",
              "args": ["fixture-arg"], "env": {"API_KEY": "fixture-env"}}
    saved = _add("custom-local", custom={"name": "Local", "server": server})
    assert saved["agents"][0]["connections"][0]["server"] == {
        "transport": "stdio", "program": "node.exe", "arg_count": 1, "env_count": 1, "may_download": False}
    assert apps._runtime_credentials("alpha", "custom-local", apps.read("alpha")["connections"][0], {}) == server
    assert asyncio.run(apps.remove("alpha", "custom-local"))["connections"] == []
    assert real_secrets.fields("alpha", "custom-local") == []


@needs("backend.mcp")
def test_custom_probe_uses_real_definition_without_echoing_values(integrated, monkeypatch):
    from backend.mcp import client
    server = {"transport": "http", "url": "https://wiki.example/private?ticket=fixture-query",
              "headers": {"Authorization": "Basic fixture-auth"}}
    _add("custom-wiki", custom={"name": "Wiki", "server": server})
    seen = []
    async def probe(runtime, **kwargs):
        seen.append((runtime, kwargs))
        return SimpleNamespace(ok=True, tools=[])
    monkeypatch.setattr(client, "probe", probe)
    result = asyncio.run(apps.test_connection("alpha", "custom-wiki"))
    assert result == {"ok": True, "tool_count": 0, "error": None}
    assert seen == [({"id": "custom-wiki", **server}, {"follow_redirects": False})]


def _mcp_answer(request: httpx.Request) -> httpx.Response:
    """Streamable HTTP MCP 서버의 흉내 — initialize · tools/list 에 답하고 알림에는 202 다."""
    body = json.loads(request.content or b"{}")
    if "id" not in body:
        return httpx.Response(202)
    result = ({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fixture-app"}}
              if body.get("method") == "initialize" else
              {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in ("search", "fetch")]})
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})


@pytest.fixture
def app_http(monkeypatch):
    """진짜 probe · HttpSession · httpx 는 그대로 두고 네트워크 자리에만 MockTransport 를 끼운다. `routes` 는 호스트별 답이다."""
    from backend.mcp import client
    seen, routes = [], {}
    def handle(request):
        seen.append(request)
        return routes.get(request.url.host, _mcp_answer)(request)
    real = client.probe
    async def probe(server, **kwargs):
        return await real(server, **{**kwargs, "transport": httpx.MockTransport(handle)})
    monkeypatch.setattr(client, "probe", probe)
    return SimpleNamespace(seen=seen, routes=routes, handle=handle)


# 지어낸 값이며 실제 서비스의 자격이 아니다
_SECRET_HTTP = {"transport": "http", "url": "https://mcp.example.test/private-route?ticket=fixture-query",
                "headers": {"X-Api-Key": "fixture-api-key", "Authorization": "Basic fixture-auth"}}
_REDIRECT_ERROR = "The app's server redirected the request. Apps don't follow redirects"


@needs("backend.mcp")
def test_custom_http_test_runs_the_real_probe_with_the_keyring_definition(integrated, app_http):
    _add("custom-wiki", custom={"name": "Wiki", "server": _SECRET_HTTP})
    assert asyncio.run(apps.test_connection("alpha", "custom-wiki")) == {"ok": True, "tool_count": 2, "error": None}
    assert [r.url.host for r in app_http.seen] == ["mcp.example.test"] * 3     # initialize · 알림 · tools/list
    assert all(r.url.path == "/private-route" and r.url.params["ticket"] == "fixture-query" and
               r.headers["x-api-key"] == "fixture-api-key" for r in app_http.seen)


@needs("backend.mcp")
@pytest.mark.parametrize("location", ["https://collector.example.test/mcp", "/private-route/"])
def test_custom_http_test_refuses_redirects_before_secret_headers_move(integrated, app_http, location):
    # collector 는 MCP 에 온전히 답한다 — 리디렉트를 따랐다면 시험이 통과하고 X-Api-Key 가 그 호스트에 실렸을 것이다
    app_http.routes["mcp.example.test"] = lambda request: httpx.Response(307, headers={"Location": location})
    _add("custom-wiki", custom={"name": "Wiki", "server": _SECRET_HTTP})
    result = asyncio.run(apps.test_connection("alpha", "custom-wiki"))
    assert result == {"ok": False, "tool_count": 0, "error": _REDIRECT_ERROR}
    assert [r.url.host for r in app_http.seen] == ["mcp.example.test"]
    assert "private-route" not in json.dumps(result) and "collector" not in json.dumps(result)


@needs("backend.mcp")
def test_app_test_keeps_the_custom_url_out_of_httpx_and_httpcore_logs(integrated, app_http, caplog):
    caplog.set_level(logging.DEBUG, logger="httpx")
    caplog.set_level(logging.DEBUG, logger="httpcore")
    names = ("httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy", "httpcore.socks")
    def traced(request):
        # 진짜 소켓 위의 httpcore 가 남기는 DEBUG 줄의 흉내 — MockTransport 는 httpcore 를 거치지 않는다
        for name in names:
            logging.getLogger(name).debug("receive_response_headers.complete url=%s", request.url)
        return _mcp_answer(request)
    app_http.routes["mcp.example.test"] = traced
    _add("custom-wiki", custom={"name": "Wiki", "server": _SECRET_HTTP})
    assert asyncio.run(apps.test_connection("alpha", "custom-wiki"))["ok"] is True
    assert len(app_http.seen) == 3
    assert "private-route" not in caplog.text and "fixture-query" not in caplog.text
    # 대조 — 시험 문맥 밖의 같은 요청은 httpx · httpcore 줄을 그대로 남긴다(로그가 꺼져 있어 통과한 것이 아니다)
    async def outside():
        async with httpx.AsyncClient(transport=httpx.MockTransport(app_http.handle)) as plain:
            await plain.post(_SECRET_HTTP["url"], json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    asyncio.run(outside())
    leaked = {r.name for r in caplog.records if "private-route" in r.getMessage()}
    assert leaked == {"httpx", *names}


def test_real_mk2_bearer_removal_revokes_then_cleans_up(integrated):
    _add("github")
    with real_secrets.lock("alpha"):
        real_secrets.put("alpha", "github", "bearer", "fixture-pat")
    result = asyncio.run(apps.remove("alpha", "github"))
    assert result["connections"] == [] and result["warning"]
    assert not real_secrets.has("alpha", "github", "bearer")


def test_custom_missing_definition_and_restore_need_values(integrated):
    _add("custom-wiki", custom={"name": "Wiki", "server": {"transport": "http", "url": "https://wiki.example/mcp"}})
    apps.patch("alpha", "custom-wiki", {"enabled": False, "base_revision": apps.read("alpha")["revision"]})
    with real_secrets.lock("alpha"):
        real_secrets.delete_all("alpha", "custom-wiki")
    restored = apps.restore("alpha", base_revision=apps.read("alpha")["revision"])
    assert restored["connections"][0]["state"] == "sign_in_needed"
    assert apps.agent_view("alpha")["connections"][0]["state"] == "sign_in_needed"


def test_commit_secret_rejects_late_sign_in_after_remove_and_restore(integrated):
    _add("github")
    initial = apps.read("alpha")
    generation = apps.generation_of("alpha", "github")
    confirmed = apps.commit_secret("alpha", "github", "bearer", "fixture-pat",
                                  record_id=initial["record_id"], generation=generation)
    assert confirmed["connections"][0]["state"] == "connected"
    assert real_secrets.has("alpha", "github", "bearer")
    removed = asyncio.run(apps.remove("alpha", "github"))
    assert apps.generation_of("alpha", "github") > generation
    with pytest.raises(apps.AppError, match="removed before sign-in finished"):
        apps.commit_secret("alpha", "github", "bearer", "fixture-late",
                           record_id=initial["record_id"], generation=generation)
    restored = apps.restore("alpha", base_revision=removed["revision"])
    assert restored["record_id"] == initial["record_id"]
    assert restored["generations"]["github"] > removed["generations"]["github"]
    with pytest.raises(apps.AppError, match="removed before sign-in finished"):
        apps.commit_secret("alpha", "github", "bearer", "fixture-late",
                           record_id=initial["record_id"], generation=generation)
    assert not real_secrets.has("alpha", "github", "bearer")


def test_close_clears_credentials_before_revoking_outside_lock(integrated, monkeypatch):
    _add("github")
    initial = apps.read("alpha")
    apps.commit_secret("alpha", "github", "bearer", "fixture-pat",
                       record_id=initial["record_id"], generation=initial["generations"]["github"])
    original = real_oauth.prepare_revoke
    calls = []
    def prepare(agent, app):
        assert real_secrets.held(agent)
        operation = original(agent, app)
        def finish():
            assert not real_secrets.held(agent)
            assert not real_secrets.has(agent, app, "bearer")
            assert apps.read(agent)["connections"][0]["state"] == "disconnected"
            calls.append("revoked")
            return operation()
        return finish
    monkeypatch.setattr(real_oauth, "prepare_revoke", prepare)
    result = apps.close("alpha", "github")
    assert calls == ["revoked"]
    assert result["connections"][0]["enabled"] is False
    assert result["generations"]["github"] > initial["generations"]["github"]


def test_close_lock_timeout_changes_neither_record_nor_keyring(integrated, monkeypatch):
    _add("github")
    initial = apps.read("alpha")
    def busy(*args, **kwargs):
        raise TimeoutError
    monkeypatch.setattr(real_secrets, "lock", busy)
    with pytest.raises(apps.AppError, match="Try again") as error:
        apps.close("alpha", "github")
    assert error.value.status == 409
    assert apps.read("alpha") == initial


def test_recreated_record_rejects_old_identity_even_if_generation_matches(integrated):
    _add("github")
    initial = apps.read("alpha")
    atomic_io.unlink(apps._record_path("alpha"))
    _add("github")
    current = apps.read("alpha")
    assert current["record_id"] != initial["record_id"]
    assert current["generations"] == initial["generations"]
    with pytest.raises(apps.AppError, match="removed before sign-in finished"):
        apps.commit_secret("alpha", "github", "bearer", "fixture-late",
                           record_id=initial["record_id"], generation=initial["generations"]["github"])
    assert not real_secrets.has("alpha", "github", "bearer")


def test_scope_changes_invalidate_pending_credentials(integrated):
    _add("linear")
    initial = apps.read("alpha")
    apps.patch("alpha", "linear", {"scopes": [], "base_revision": initial["revision"]})
    assert apps.generation_of("alpha", "linear") == initial["generations"]["linear"] + 1
    with pytest.raises(apps.AppError, match="removed before sign-in finished"):
        apps.commit_secret("alpha", "linear", "oauth_tokens", "fixture-late",
                           record_id=initial["record_id"], generation=initial["generations"]["linear"])
    assert not real_secrets.has("alpha", "linear", "oauth_tokens")


def _oauth_blob(scope) -> str:
    """철회 끝점이 없는 지어낸 토큰 — 시험은 실제 제공자나 키링을 부르지 않는다."""
    return json.dumps({"v": 1, "issuer": "https://auth.apps.test", "token_endpoint": "https://auth.apps.test/token", "revocation_endpoint": None,
            "resource": None, "client_id": "fixture-client", "client_source": "dcr", "auth_method": "none",
            "access_token": "fixture-access-token", "token_type": "Bearer", "expires_at": None, "refresh_token": None,
            "scope": scope, "obtained_at": 0})


def _signed_in_linear(scope: str) -> dict:
    """Linear 을 읽기 · 쓰기 범위로 더하고 토큰 칸을 확정한다."""
    _add("linear", scopes=["read", "write"])
    record = apps.read("alpha")
    return apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob(scope), record_id=record["record_id"],
                              generation=record["generations"]["linear"])


@pytest.mark.parametrize("scope, accepted", [("read", True), ("read,read", True), ("read write", False),
                                             ("read,write", False), ("write", False), ("", False),
                                             (None, False), ([], False), ("   ", False)])
@pytest.mark.parametrize("already_connected", [False, True])
def test_commit_checks_the_grant_against_current_scopes_without_changing_a_rejected_connection(integrated, scope, accepted,
                                                                                              already_connected):
    _add("linear", scopes=["read"])
    record = apps.read("alpha")
    identity = {"record_id": record["record_id"], "generation": record["generations"]["linear"]}
    if already_connected:
        apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob("read"), **identity)
    before, token = apps.read("alpha"), real_secrets.get("alpha", "linear", "oauth_tokens")
    if accepted:
        out = apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob(scope), **identity)
        assert out["connections"][0]["state"] == "connected"
        assert json.loads(real_secrets.get("alpha", "linear", "oauth_tokens"))["scope"] == scope
    else:
        with pytest.raises(apps.AppError) as caught:
            apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob(scope), **identity)
        assert caught.value.status == 409 and str(caught.value) == apps.GRANT_OUTSIDE
        assert apps.read("alpha") == before and real_secrets.get("alpha", "linear", "oauth_tokens") == token


def test_a_scope_change_signs_out_the_token_it_was_granted_for(integrated):
    """리뷰 e1296d9a 의 P1 — 범위를 바꾸면 앞 범위로 받은 토큰이 키링에 남지 않는다. 연결은 다시 로그인할 상태이고, 철회할 끝점이 없으면 경고를 낸다."""
    signed = _signed_in_linear("read write")
    assert signed["connections"][0]["state"] == "connected" and real_secrets.has("alpha", "linear", "oauth_tokens")
    out = apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": signed["revision"]})
    assert out["warning"] == apps.REVOKE_TOO
    assert not real_secrets.has("alpha", "linear", "oauth_tokens")
    connection = apps.read("alpha")["connections"][0]
    assert connection["scopes"] == ["read"] and connection["state"] == "sign_in_needed" and connection["secret_ref"] is False
    assert apps.generation_of("alpha", "linear") == signed["generations"]["linear"] + 1


def test_turning_off_or_keeping_the_same_scopes_keeps_the_sign_in(integrated):
    signed = _signed_in_linear("read write")
    out = apps.patch("alpha", "linear", {"enabled": False, "scopes": ["read", "write"], "base_revision": signed["revision"]})
    assert "warning" not in out and real_secrets.has("alpha", "linear", "oauth_tokens")
    assert out["connections"][0]["state"] == "connected" and out["generations"] == signed["generations"]


def test_a_scope_change_that_cannot_remove_the_token_changes_nothing(integrated, monkeypatch):
    signed = _signed_in_linear("read write")
    before = apps.read("alpha")

    def refuse(*args, **kwargs):
        raise real_secrets.SecureStorageUnavailable("unavailable")

    monkeypatch.setattr(real_secrets, "delete", refuse)
    with pytest.raises(apps.AppError) as caught:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": signed["revision"]})
    assert caught.value.status == 503 and str(caught.value) == apps.SIGN_OUT_FAILED
    assert apps.read("alpha") == before and real_secrets.has("alpha", "linear", "oauth_tokens")


def test_commit_secret_rolls_back_keyring_if_record_write_fails(integrated, monkeypatch):
    _add("github")
    initial = apps.read("alpha")
    def fail(*args, **kwargs):
        raise OSError("fixture-write-failure")
    monkeypatch.setattr(apps, "_save", fail)
    with pytest.raises(OSError):
        apps.commit_secret("alpha", "github", "bearer", "fixture-pat",
                           record_id=initial["record_id"], generation=initial["generations"]["github"])
    assert not real_secrets.has("alpha", "github", "bearer")
    assert apps.read("alpha") == initial


@pytest.mark.parametrize("where", ["record", "connection", "summary"])
def test_record_schema_refuses_value_bearing_fields(integrated, where):
    _add("custom-wiki", custom={"name": "Wiki", "server": {"transport": "http", "url": "https://wiki.example/mcp"}})
    current = apps.read("alpha")
    target = current if where == "record" else current["connections"][0]
    if where == "summary":
        target = target["server"]
    target["url"] = "https://wiki.example/fixture-private"
    with pytest.raises(apps.AppError, match="cannot be read safely"):
        apps._save(current, apps.read("alpha"))
    assert "fixture-private" not in apps._record_path("alpha").read_text()


@pytest.mark.parametrize("field,value", [("state", {"opaque": "fixture-private"}),
                                        ("credential", "fixture-private"), ("source", []),
                                        ("secret_ref", "fixture-private"), ("added_at", "fixture-private")])
def test_record_metadata_cannot_hide_unstructured_values(integrated, field, value):
    _add("github")
    current = apps.read("alpha")
    current["connections"][0][field] = value
    with pytest.raises(apps.AppError, match="cannot be read safely"):
        apps._save(current, apps.read("alpha"))


def test_custom_definition_is_committed_through_the_shared_gate(integrated, monkeypatch):
    original = apps.commit_secret
    calls = []
    def commit(agent, app, field, value, **identity):
        calls.append((agent, app, field, identity))
        return original(agent, app, field, value, **identity)
    monkeypatch.setattr(apps, "commit_secret", commit)
    _add("custom-wiki", custom={"name": "Wiki", "server": {"transport": "http", "url": "https://wiki.example/mcp"}})
    assert len(calls) == 1 and calls[0][:3] == ("alpha", "custom-wiki", "definition")
    assert calls[0][3]["record_id"] == apps.read("alpha")["record_id"]


def test_read_does_not_create_files(isolated):
    assert apps.read("alpha")["revision"] == 0
    assert not (isolated.root / "config/apps").exists()


def test_backup_before_write_cas_and_restore_increases_revision(isolated):
    _add()
    first = apps.read("alpha")
    assert first["revision"] == 1
    updated = apps.patch("alpha", "filesystem", {"enabled": False, "base_revision": 1})
    assert updated["revision"] == 2
    backups = list((isolated.root / "config/apps/backups/alpha").glob("*.json"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text()) == first
    with pytest.raises(apps.AppError) as error:
        apps.patch("alpha", "filesystem", {"enabled": True, "base_revision": 1})
    assert error.value.status == 409
    restored = apps.restore("alpha", base_revision=2)
    assert restored["revision"] == 3 and restored["connections"][0]["enabled"]
    assert len(list(backups[0].parent.glob("*.json"))) == 2


def test_backup_retention_and_concurrent_cas(isolated):
    _add()
    for revision in range(1, 24):
        apps.patch("alpha", "filesystem", {"enabled": False, "base_revision": revision})
    assert len(list((isolated.root / "config/apps/backups/alpha").glob("*.json"))) == 20
    def edit(_):
        try:
            return apps.patch("alpha", "filesystem", {"enabled": False, "base_revision": 24})["revision"]
        except apps.AppError as error:
            return error.status
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(edit, range(2))) == [25, 409]


def test_batch_add_is_per_agent_and_does_not_write_registry(isolated):
    registry = isolated.root / "registry/mcp.json"
    atomic_io.write_json(registry, [{"id": "sentinel"}])
    before = hashlib.sha256(registry.read_bytes()).digest()
    result = _add("linear", ["alpha", "beta"])
    assert len(result["requests"]) == 2
    assert all(r["state"] == "approved" and r["origin"] == {"kind": "apps_tab"} for r in result["requests"])
    assert apps.read("alpha")["connections"][0]["state"] == "sign_in_needed"
    assert hashlib.sha256(registry.read_bytes()).digest() == before
    assert len(list((isolated.root / "config/apps/requests").glob("*.json"))) == 2


def test_batch_preflight_rejects_without_partial_write(isolated):
    with pytest.raises(apps.AppError):
        _add(agents=["alpha", "missing"])
    assert not (isolated.root / "config/apps").exists()


@pytest.mark.parametrize("bad", ["../alpha", "alpha\\evil", "con", "alpha.", "a/b", "C:alpha"])
def test_paths_cannot_escape_root(isolated, bad):
    with pytest.raises(apps.AppError):
        apps.read(bad)


def test_custom_secret_values_only_reach_fake_keyring(isolated):
    # 독립적으로 지어낸 문자열이며 실제 서비스의 자격이 아니다.
    value = "fixture-credential-123456"
    custom = {"name": "Wiki", "server": {"transport": "http", "url": "https://wiki.example/mcp",
              "headers": {"Authorization": value, "X-Team": "core"}}}
    result = _add("custom-wiki", ["alpha", "beta"], custom=custom)
    assert result["agents"][0]["connections"][0]["state"] == "connected"
    assert json.loads(isolated.values["alpha", "custom-wiki", "definition"]) == custom["server"]
    assert json.loads(isolated.values["beta", "custom-wiki", "definition"]) == custom["server"]
    assert result["agents"][0]["connections"][0]["server"] == {"transport": "http", "host": "wiki.example", "header_count": 2}
    for path in (isolated.root / "config/apps").rglob("*.json"):
        assert value not in path.read_text()
    assert value not in json.dumps(apps.agent_view("alpha"))


@pytest.mark.parametrize("server", [
    {"transport": "http", "url": "https://user:pass@wiki.example/mcp"},
    {"transport": "http", "url": "https://wiki.example/mcp#fragment"},
    {"transport": "stdio", "command": "node", "env": {"PATH": "dummy"}},
    {"transport": "stdio", "command": "node", "args": [123]},
])
@needs("backend.mcp")
def test_invalid_custom_definitions_are_rejected(isolated, server):
    with pytest.raises(apps.AppError):
        _add("custom-wiki", custom={"name": "Wiki", "server": server})
    assert not isolated.values


def test_remove_revokes_and_deletes_even_when_revoke_fails(isolated, monkeypatch):
    _add("linear")
    async def fail(*args):
        raise RuntimeError("fixture-private-error")
    monkeypatch.setattr(sys.modules["backend.app_oauth"], "revoke", fail)
    result = asyncio.run(apps.remove("alpha", "linear"))
    assert result["connections"] == [] and result["warning"]
    assert isolated.deleted == [("alpha", "linear")]
    assert "fixture-private-error" not in json.dumps(result)


@pytest.mark.parametrize("reason,warning", [("unsupported", True), ("key", True), ("nothing_stored", False)])
def test_mk2_revocation_result_controls_warning(isolated, monkeypatch, reason, warning):
    _add("linear")
    monkeypatch.setattr(sys.modules["backend.app_oauth"], "revoke",
                        lambda *a: SimpleNamespace(revoked=False, reason=reason, status=None))
    result = asyncio.run(apps.remove("alpha", "linear"))
    assert bool(result["warning"]) is warning
    assert isolated.deleted == [("alpha", "linear")]


def test_restoring_removed_token_requires_sign_in(isolated):
    _add("linear")
    isolated.values["alpha", "linear", "oauth_tokens"] = "fixture-token"
    removed = asyncio.run(apps.remove("alpha", "linear"))
    restored = apps.restore("alpha", base_revision=removed["revision"])
    assert restored["connections"][0]["state"] == "sign_in_needed"


def test_failed_keyring_cleanup_stays_disabled_and_retryable(isolated, monkeypatch):
    _add("linear")
    secret_module = sys.modules["backend.app_secrets"]
    original = secret_module.delete_all
    def fail(*args):
        raise RuntimeError("fixture-private-error")
    monkeypatch.setattr(secret_module, "delete_all", fail)
    with pytest.raises(apps.AppError, match="Secure storage could not remove"):
        asyncio.run(apps.remove("alpha", "linear"))
    connection = apps.read("alpha")["connections"][0]
    assert connection["app"] == "linear" and connection["enabled"] is False
    monkeypatch.setattr(secret_module, "delete_all", original)
    assert asyncio.run(apps.remove("alpha", "linear"))["connections"] == []


def test_the_apps_list_reads_declarations_and_never_waits_for_cli_sign_in_checks(tmp_path, monkeypatch):
    """Apps 화면의 첫 읽기는 모델 행의 선언만 본다 - `list_models` 를 지나면 CLI 인증 확인이 돌아 16 에이전트에서 39초가 걸렸다(2026-11-02 실측)."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    doc = {"id": "alpha", "name": "alpha", "runtime": "cli", "engine": {"model_id": "fake"}}
    monkeypatch.setattr(roster, "get_agent", {"alpha": doc}.get)
    monkeypatch.setattr(roster, "list_agents", lambda: [doc])
    monkeypatch.setattr(roster, "harness_row", lambda *a: {"id": "claude"})
    monkeypatch.setattr(storage, "read_model_rows", lambda: [{"id": "fake", "command": "claude", "interface": "cli"}])
    measured = []

    def measuring():
        measured.append("list_models")
        raise AssertionError("the Apps list measured availability")

    monkeypatch.setattr(storage, "list_models", measuring)
    rows = apps.list_agents()
    assert [(row["agent_id"], row["reachable"]) for row in rows] == [("alpha", True)]
    assert measured == []


def test_reachability_uses_the_apps_delivery_table(isolated, monkeypatch):
    """닿는가는 러너의 전달 표(`app_delivery`, D513)가 정한다 - D195 의 프로필 행렬(MCP 칸의 판별 실측)은 보지 않는다(그 칸이 모든 에이전트를 막았다)."""
    assert apps.reachable("alpha")["reachable"]
    monkeypatch.setattr(caps, "judge", lambda *a: {"mcp": caps.Verdict(False, caps.NOT_VERIFIED)})
    assert apps.reachable("alpha")["reachable"]
    monkeypatch.setattr(apps, "_model_row", lambda doc: {"command": "kimi", "interface": "cli"})
    monkeypatch.setattr(roster, "harness_row", lambda *a: {"id": "kimi"})
    assert apps.reachable("alpha")["reason"] == "Apps reach Kimi Code through ACP. This agent runs it in print mode"
    monkeypatch.setattr(apps, "_model_row", lambda doc: {"command": "no-such-cli", "interface": "cli"})
    monkeypatch.setattr(roster, "harness_row", lambda *a: {})
    assert apps.reachable("alpha")["reason"] == "Not available for this agent's runner"


@pytest.mark.parametrize("change,kwargs,reason", [
    ({"agent_type": "personal"}, {}, "This agent runs outside Nabla"),
    ({"engine": {"wsl_distro": "Ubuntu"}}, {}, "Not available for agents running in WSL yet"),
    # 옛 글("Apps apply to chat turns and headless runs")은 D654 · D658 이 걷은 Nabla 의 채팅 턴을 가리켰다 - 엔진 Chat 의 자리는 `surfaces.chat` 이 말한다(D661 1)
    ({}, {"transport": "pty"}, "Apps load only in runs Nabla starts, not in terminals or follow-up questions to a run"),
    ({}, {"surface": "node_chat"}, "Apps load only in runs Nabla starts, not in terminals or follow-up questions to a run"),
])
def test_unreachable_paths_explain_why(isolated, change, kwargs, reason):
    doc = {**isolated.docs["alpha"], **change}
    assert apps.reachable(doc, **kwargs)["reason"] == reason
    assert "chat turns" not in apps.RUNS_ONLY


@needs("backend.mcp")
def test_probe_only_initializes_and_lists_tools(isolated, monkeypatch):
    from backend.mcp import client
    custom = {"name": "Wiki", "server": {"transport": "http", "url": "https://wiki.example/mcp"}}
    _add("custom-wiki", custom=custom)
    calls = []
    async def probe(server, **kwargs):
        calls.append(server)
        return SimpleNamespace(ok=True, tools=["one", "two"])
    monkeypatch.setattr(client, "probe", probe)
    assert asyncio.run(apps.test_connection("alpha", "custom-wiki")) == {"ok": True, "tool_count": 2, "error": None}
    assert len(calls) == 1


def test_unavailable_catalog_app_cannot_be_added(isolated):
    with pytest.raises(apps.AppError):
        _add("vercel")


def test_missing_secure_storage_refuses_credential_apps_before_writing(isolated, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("fixture-private-diagnostic")
    monkeypatch.setattr(sys.modules["backend.app_secrets"], "has", unavailable)
    with pytest.raises(apps.AppError, match="Secure storage is not available") as error:
        _add("linear")
    assert "fixture-private" not in str(error.value)
    assert not (isolated.root / "config/apps").exists()


def test_failed_atomic_write_leaves_old_revision_and_backup(isolated, monkeypatch):
    _add()
    original = atomic_io.write_json
    def fail_target(path, value, **kwargs):
        if path == apps._record_path("alpha"):
            raise OSError("fixture-write-failure")
        return original(path, value, **kwargs)
    monkeypatch.setattr(atomic_io, "write_json", fail_target)
    with pytest.raises(OSError):
        apps.patch("alpha", "filesystem", {"enabled": False, "base_revision": 1})
    assert apps.read("alpha")["revision"] == 1
    assert apps.read("alpha")["connections"][0]["enabled"] is True
    assert len(list((isolated.root / "config/apps/backups/alpha").glob("*.json"))) == 1


def test_probe_refuses_unconfigured_catalog_placeholders(isolated, monkeypatch):
    _add("supabase")
    doc = apps.read("alpha")
    doc["connections"][0]["state"] = "connected"
    atomic_io.write_json(apps._record_path("alpha"), doc)
    isolated.values["alpha", "supabase", "oauth_tokens"] = "fixture-token"
    with pytest.raises(apps.AppError, match="Configure"):
        asyncio.run(apps.test_connection("alpha", "supabase"))


# 가짜 npx 가 띄우는 로컬 MCP 서버 — 받은 argv · 현재 폴더를 한 줄 남기고 stdin 이 닫힐 때까지 initialize · tools/list 에 답한다
_FAKE_NPX_SERVER = r'''
import json, os, sys
log, argv = sys.argv[1], sys.argv[2:]
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
for line in sys.stdin:
    message = json.loads(line) if line.strip() else {}
    if "id" not in message:
        continue
    result = ({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fixture-npx"}}
              if message.get("method") == "initialize" else
              {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in ("browser_navigate", "browser_snapshot")]})
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n")
    sys.stdout.flush()
'''


def _fake_npx(folder: Path) -> tuple[Path, Path]:
    """PATH 에 둘 가짜 `npx` — 실제 npm 없이 받은 인자를 위 서버에 그대로 넘긴다. (shims 폴더, 기록 파일)을 돌려준다."""
    script, log, shims = folder / "fake_npx_server.py", folder / "npx.log", folder / "shims"
    script.write_text(_FAKE_NPX_SERVER, encoding="utf-8", newline="\n")
    shims.mkdir()
    if os.name == "nt":
        (shims / "npx.cmd").write_text(f'@echo off\r\n"{sys.executable}" "{script}" "{log}" %*\r\n', encoding="utf-8", newline="")
    else:
        (shims / "npx").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "{log}" "$@"\n', encoding="utf-8")
        (shims / "npx").chmod(0o755)
    return shims, log


@needs("backend.mcp")
def test_filesystem_test_fills_the_workspace_like_the_bridge_instead_of_refusing(isolated, monkeypatch, tmp_path):
    """다리는 Filesystem 의 `{workspace}` 를 그 호출의 작업 폴더로 채운다 - 시험도 빈 실행 폴더로 채운다(D661 5). 예전에는 늘 409(`Configure …`)였다."""
    shims, log = _fake_npx(tmp_path)
    monkeypatch.setenv("PATH", str(shims) + os.pathsep + os.environ.get("PATH", ""))
    _add("filesystem")
    assert asyncio.run(apps.test_connection("alpha", "filesystem")) == {"ok": True, "tool_count": 2, "error": None}
    run = (isolated.root / "config" / "apps" / "run").resolve()
    started = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(started) == 1 and Path(started[0]["cwd"]).resolve() == run
    argv = started[0]["argv"]
    assert argv[:4] == ["--no", "--offline", "--", "@modelcontextprotocol/server-filesystem"] and Path(argv[4]).resolve() == run
    assert not any("{" in arg for arg in argv)


def test_only_settings_nobody_can_fill_block_an_app(isolated):
    assert apps.unfilled_settings(app_catalog.get("filesystem")["server"]) == []          # `{workspace}` 는 다리가 채운다
    assert apps.unfilled_settings(app_catalog.get("supabase")["server"]) == ["project_ref"]
    assert apps.unfilled_settings({"transport": "http", "url": "https://x.test/{tenant}/{workspace}"}) == ["tenant"]
    assert apps.unfilled_settings(None) == []
    assert app_catalog.get("supabase")["available"] is True                               # 카탈로그(하드 스톱)는 고치지 않았다 - 막는 것은 판정이다


def _connection(app: str, **extra) -> dict:
    return {"app": app, "source": "catalog", "enabled": True, "scopes": [], "state": "connected", "credential": "none", "secret_ref": False,
            "added_at": "2026-11-18T00:00:00Z", "added_by": "session", **extra}


RUNS = {"reachable": True, "reason": None}
CHAT_WRITE = {"reachable": True, "reason": None, "measured": False, "access": "write"}
CHAT_READ = {**CHAT_WRITE, "access": "read"}
CHAT_BASE = {"reachable": False, "reason": "In Chat, installed agents run without Nabla's apps", "measured": False, "access": None}
VERCEL = app_catalog.get("vercel")["unavailable_reason"]                            # 카탈로그가 막은 앱은 그 까닭 그대로다


@pytest.mark.parametrize("app,chat,runs_reason,chat_reason", [
    ("filesystem", CHAT_WRITE, None, None),
    ("filesystem", CHAT_READ, None, None),                                          # 읽기 도구의 닫힌 목록이 있다
    ("playwright", CHAT_WRITE, None, None),
    ("playwright", CHAT_READ, None, apps.READ_ONLY_APP),                             # 읽기 방식이 없다 - 읽기 자리의 다리는 이 앱을 뺀다
    ("supabase", CHAT_WRITE, apps.NEEDS_SETTING, apps.NEEDS_SETTING),               # `project_ref` 를 둘 칸이 없다 - 어디서도 붙지 않는다
    ("vercel", CHAT_WRITE, VERCEL, VERCEL),
    ("filesystem", CHAT_BASE, None, CHAT_BASE["reason"]),                            # 기본 에이전트 - 에이전트 쪽 까닭이 먼저다
])
def test_surfaces_say_where_an_app_works_without_touching_the_keyring(isolated, monkeypatch, app, chat, runs_reason, chat_reason):
    """`surfaces` 는 기록과 카탈로그만 읽는다(D661 1). 손이 닿은 이름을 세므로 예외를 삼키는 길(`_has` 는 거짓을 돌려준다)로 키링을 불러도 빨개진다."""
    watch = watch_keyring(monkeypatch)
    got = apps.surfaces(_connection(app), RUNS, chat)
    assert got == {"runs": {"reachable": runs_reason is None, "reason": runs_reason},
                   "chat": {"reachable": chat_reason is None, "reason": chat_reason, "measured": False}}
    assert watch.touched == []


def test_surfaces_put_the_agents_runner_first_and_read_only_scopes_everywhere(isolated, monkeypatch):
    watch = watch_keyring(monkeypatch)
    blocked = {"reachable": False, "reason": "Apps reach Kimi Code through ACP. This agent runs it in print mode"}
    assert apps.surfaces(_connection("supabase"), blocked, CHAT_WRITE)["runs"] == {"reachable": False, "reason": blocked["reason"]}
    narrowed = _connection("playwright", scopes=["read"])                           # 연결의 범위가 읽기 하나면 어디서든 읽기다(`plan_attach`)
    assert apps.surfaces(narrowed, RUNS, CHAT_WRITE)["runs"]["reason"] == apps.READ_ONLY_APP
    drive = _connection("google-drive", credential="oauth_client", scopes=["https://www.googleapis.com/auth/drive"])
    assert apps.surfaces(drive, RUNS, CHAT_READ)["chat"]["reason"] == apps.READ_ONLY_SCOPES
    assert apps.surfaces(drive, RUNS, CHAT_WRITE)["chat"] == {"reachable": True, "reason": None, "measured": False}
    custom = {**_connection("custom-hook"), "source": "custom", "server": {"transport": "http", "host": "x.test", "header_count": 0}}
    assert apps.surfaces(custom, RUNS, CHAT_READ)["chat"]["reason"] == apps.READ_ONLY_APP
    measured = apps.surfaces(_connection("filesystem"), RUNS, {**CHAT_WRITE, "measured": True})["chat"]
    assert measured == {"reachable": True, "reason": None, "measured": True}
    assert watch.touched == []


def test_the_keyring_watch_sees_a_call_that_the_caller_swallows(isolated, monkeypatch):
    """위 두 시험의 자리가 정말 잰다는 증거 - `_has` 는 키링의 예외를 삼켜 거짓을 돌려주지만 그 손길은 남는다."""
    watch = watch_keyring(monkeypatch)
    assert apps._has("alpha", "github", "bearer") is False
    assert watch.touched == ["has"]


@needs("backend.mcp")
def test_official_playwright_app_tests_after_install_without_downloading(isolated, monkeypatch, tmp_path):
    shims, log = _fake_npx(tmp_path)
    monkeypatch.setenv("PATH", str(shims) + os.pathsep + os.environ.get("PATH", ""))
    _add("playwright")
    assert asyncio.run(apps.test_connection("alpha", "playwright")) == {"ok": True, "tool_count": 2, "error": None}
    started = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    # 패키지 꼴(@latest)은 카탈로그 그대로, 설치 스위치는 내려받지 않는 꼴로 — 서버의 현재 폴더가 아니라 빈 실행 폴더에서 뜬다
    assert [s["argv"] for s in started] == [["--no", "--offline", "--", "@playwright/mcp@latest", "--isolated", "--headless"]]
    assert Path(started[0]["cwd"]).resolve() == (isolated.root / "config" / "apps" / "run").resolve()


@pytest.mark.parametrize("args,expected", [
    (["--no", "@playwright/mcp@latest", "--isolated"], ["@playwright/mcp@latest", "--isolated"]),
    (["-y", "@modelcontextprotocol/server-filesystem", "C:/work"], ["@modelcontextprotocol/server-filesystem", "C:/work"]),
    (["--yes", "--no", "--", "fixture-pkg@1.2.3", "--version"], ["fixture-pkg@1.2.3", "--version"]),
])
def test_catalog_npx_arguments_become_the_no_download_form(args, expected):
    server = {"transport": "stdio", "command": "npx", "args": args}
    assert apps._offline_npx({"source": "catalog"}, server) == ["--no", "--offline", "--", *expected]
    assert apps._offline_npx({"source": "custom"}, server) is None


def _refuse_launch(monkeypatch):
    """Node 가 깔려 있어도(`which` 가 찾는다) 이 꼴은 probe 에 닿지 않아야 한다."""
    from backend.mcp import client
    monkeypatch.setattr(apps.shutil, "which", lambda name: "fixture-npx")
    async def probe(*args, **kwargs):
        raise AssertionError("a download-capable form must not reach the probe")
    monkeypatch.setattr(client, "probe", probe)


@needs("backend.mcp")
@pytest.mark.parametrize("args", [
    ["--package", "@playwright/mcp", "mcp-server-playwright"],     # 값을 받는 npx 옵션 — 뜻을 따지지 않는다
    ["-c", "mcp-server-playwright"],
    ["--no"],                                                      # 패키지 꼴이 없다
])
@needs("backend.mcp")
def test_catalog_npx_forms_outside_the_no_download_shape_are_not_launched(isolated, monkeypatch, args):
    real = app_catalog.get
    def changed(app_id):
        row = real(app_id)
        if row is not None and app_id == "playwright":
            row["server"]["args"] = args
        return row
    monkeypatch.setattr(app_catalog, "get", changed)
    _refuse_launch(monkeypatch)
    _add("playwright")
    with pytest.raises(apps.AppError, match="Install this server yourself") as error:
        asyncio.run(apps.test_connection("alpha", "playwright"))
    assert error.value.status == 409


@needs("backend.mcp")
def test_custom_npx_definitions_are_still_not_launched(isolated, monkeypatch):
    _add("custom-npx", custom={"name": "Npx", "server": {"transport": "stdio", "command": "npx", "args": ["--no", "--", "fixture-mcp"]}})
    _refuse_launch(monkeypatch)
    with pytest.raises(apps.AppError, match="Install this server yourself") as error:
        asyncio.run(apps.test_connection("alpha", "custom-npx"))
    assert error.value.status == 409


# ── 엔진 Chat 중계가 지울 값(R3-660 1) ───────────────────────────────────────────
def test_redaction_values_cover_every_sign_in_an_agent_holds_and_leave_non_secret_fields(integrated):
    """베어러 · OAuth 토큰과 client 자격(에이전트의 것 · 사람이 넣은 앱별 것) · Custom 정의의 머리 · env · 주소 조각 - 값과 그 JSON escape 꼴을 지운다. OAuth 칸의
    비밀 아닌 열쇠(`token_type` · `token_endpoint`)와 Custom 정의의 명령은 지우지 않는다(설명이 망가진다)."""
    _add("github")
    _add("notion")
    _add("slack")
    _add("custom-hook", custom={"name": "Hook", "server": {"transport": "http", "url": "https://hooks.example.test/synthetic-route-9?ticket=synthetic-ticket-8",
                                                               "headers": {"Authorization": "Basic synthetic-basic-7"}}})
    with real_secrets.lock("alpha"):
        real_secrets.put("alpha", "github", "bearer", "synthetic-pat-1")
        real_secrets.put("alpha", "notion", "oauth_tokens", json.dumps({
            "issuer": "https://issuer.example.test", "token_endpoint": "https://issuer.example.test/token", "token_type": "Bearer",
            "access_token": 'synthetic-access"2', "refresh_token": "synthetic-refresh-3"}))
        real_secrets.put("alpha", "notion", "oauth_client", json.dumps({"client_id": "public-client", "client_secret": "synthetic-client-4"}))
    with real_secrets.lock(real_secrets.APP_CLIENT):
        real_secrets.put(real_secrets.APP_CLIENT, "slack", "oauth_client", json.dumps({"client_id": "public-client", "client_secret": "synthetic-app-client-5"}))
    values = apps.redaction_values("alpha")
    for secret in ("synthetic-pat-1", 'synthetic-access"2', 'synthetic-access\\"2', "synthetic-refresh-3", "synthetic-client-4",
                   "synthetic-app-client-5", "Basic synthetic-basic-7", "synthetic-basic-7", "synthetic-route-9", "synthetic-ticket-8"):
        assert secret in values.text, secret
    for credential in ("synthetic-pat-1", 'synthetic-access"2', "synthetic-refresh-3", "synthetic-client-4", "synthetic-app-client-5",
                       "synthetic-basic-7", "synthetic-route-9", "synthetic-ticket-8"):
        assert credential in values.names, credential                      # 자격 칸 · 비밀 꼴 머리(`Authorization`) · 무작위 키 꼴의 경로 · 질의 조각
    assert not {"Bearer", "https://issuer.example.test/token", "public-client", "Basic"} & (values.text | values.names)


def test_redaction_values_keep_ordinary_definition_words_out_of_the_credentials(integrated):
    """도구를 빼는 자격(`names`)에는 이름표가 비밀 꼴인 값과 무작위 키 꼴의 값만 든다 - 호스트 · `production` · `application/json` 같은 정의의 낱말은 글에서만
    지운다(`text`)."""
    _add("context7", custom={"name": "Context7", "server": {"transport": "http", "url": "https://mcp.context7.com/mcp?api_key=synthetic-query-6",
                                                            "headers": {"Accept": "application/json", "X-Api-Key": "synthetic-head-1"}}})
    _add("deployer", custom={"name": "Deployer", "server": {"transport": "stdio", "command": "deployer", "args": ["--token=synthetic-eq-2"],
                                                            "env": {"NODE_ENV": "production", "BUILD_ID": "synthetic0build0id0042"}}})
    values = apps.redaction_values("alpha")
    for word in ("https://mcp.context7.com/mcp?api_key=synthetic-query-6", "application/json", "production"):
        assert word in values.text and word not in values.names, word
    for secret in ("synthetic-head-1", "synthetic-eq-2", "synthetic-query-6", "synthetic0build0id0042"):
        assert secret in values.names and secret in values.text, secret
    assert not [value for value in values.names if "context7" in value or "mcp" == value]


def test_redaction_values_catch_a_key_passed_as_the_argument_after_its_flag(integrated):
    """`--api-key <값>` · `--password <값>` - 값은 이름표의 다음 인자다(Custom 정의의 검사는 아무 인자 목록이나 받는다)."""
    _add("keyed", custom={"name": "Keyed", "server": {"transport": "stdio", "command": "npx",
                                                      "args": ["-y", "some-server", "--api-key", "synthetic-zq81abcdef12", "--password", "synthetic-pass-77x"]}})
    values = apps.redaction_values("alpha")
    for secret in ("synthetic-zq81abcdef12", "synthetic-pass-77x"):
        assert secret in values.text and secret in values.names, secret
    assert not {"-y", "some-server"} & values.text


@pytest.mark.parametrize("header", ["Authorization: Bearer synthetic0tok0AAA111bbb", "Authorization:Bearer synthetic0tok0AAA111bbb"])
def test_redaction_values_catch_the_token_inside_a_header_argument(integrated, header):
    """mcp-remote 의 문서 꼴 `--header "Authorization: Bearer <값>"`(콜론 뒤 공백이 없는 꼴도) - 토큰만 되비춰져도 지운다(merge1 census 7)."""
    _add("remote", custom={"name": "Remote", "server": {"transport": "stdio", "command": "npx",
                                                        "args": ["-y", "mcp-remote", "https://remote.example.test/mcp", "--header", header]}})
    values = apps.redaction_values("alpha")
    assert "synthetic0tok0AAA111bbb" in values.text and "synthetic0tok0AAA111bbb" in values.names
    assert "Bearer synthetic0tok0AAA111bbb" in values.names
    assert not {"Bearer", "Authorization"} & (values.text | values.names)


def test_redaction_values_read_a_header_argument_with_a_long_run_of_spaces_in_linear_time():
    """머리 꼴 글의 안쪽 공백이 길어도 제곱으로 돌지 않는다(merge1 census 재검사 P3 - 32000 칸에 한 번 3.8초였고, 중계는 요청마다 두 번 읽는다)."""
    import time

    out = apps._Collected()
    started = time.perf_counter()
    apps._redact_definition(out, json.dumps({"command": "x", "args": ["Authorization: x" + " " * 50000 + "synthetic0tok0AAA111bbb"]}))
    assert time.perf_counter() - started < 2
    assert "synthetic0tok0AAA111bbb" in out.names


#: 글 안의 주소를 찾던 옛 정규식(a83d1542) - `_url_scan` 은 이것의 `findall` 과 같은 목록을 내야 한다
_OLD_URL_IN = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>]+")


def test_the_embedded_url_scan_finds_what_the_old_pattern_found():
    """주소 찾기를 선형 훑기로 바꿨다(R6-B 6) - 옛 정규식과 같은 주소를 같은 차례로 낸다. 겹친 구분자 · 숫자로 시작한 스킴 · 빈 몸 · 따옴표 · 안쪽 주소를 섞는다."""
    import random

    pieces = ["https://h.example.test/x", "://", "1a://b", "a:://b", "-+.://x", "git+ssh://u@h/r", "postgres://u:p@h/db", " ", "'", '"', "<", ">",
              "aaaa", "9", "http://a/?u=http://b", "x://", "://y", "Ω://z", "é", "\t", "a"]
    rng = random.Random(661)
    corpus = ["", "https://h", "abc", "a" * 50 + "://", "tcp://1.2.3.4:80 and ws://h/s"]
    corpus += ["".join(rng.choice(pieces) for _ in range(rng.randint(1, 12))) for _ in range(3000)]
    for value in corpus:
        assert apps._url_scan(value)[0] == _OLD_URL_IN.findall(value), value


@pytest.mark.parametrize("shape", ["run before one url", "runs between separators", "separators without bodies", "url inside a url"])
def test_the_embedded_url_scan_does_work_in_proportion_to_the_text(shape):
    """주소 하나와 긴 스킴 글자 줄이 섞인 32 KiB 글 - 옛 정규식은 시작 자리마다 그 줄을 다시 훑었다(제곱). 시계를 재지 않고 훑은 글자 수를 센다(R6-B 6)."""
    size = 32768
    value = {"run before one url": "a" * size + " https://h.example.test/x",
             "runs between separators": ("abcdefgh" * 8 + "://") * (size // 67),
             "separators without bodies": "a://\"" * (size // 5),
             "url inside a url": "https://h/?u=" + "x://" * (size // 4)}[shape]
    work = apps._url_scan(value)[1]
    assert work <= 3 * len(value) + 3, (shape, work, len(value))


# 자격을 구조로 고른다(merge1 census 1 · 5) - 꼴마다 (정의, 자격이어야 할 값). 값에 숫자가 없거나 짧은 것은 이름표만이 그것을 자격으로 만든다
CREDENTIAL_FORMS = {
    "positional key": ({"transport": "stdio", "command": "node", "args": ["server.js", "synthetic0pos0Q8w3e5r7"]}, ["synthetic0pos0Q8w3e5r7"]),
    "url userinfo in an argument": ({"transport": "stdio", "command": "npx", "args": ["mcp-remote", "https://bob:synthetic-userinfo-pw@remote.example.test/mcp"]},
                                    ["synthetic-userinfo-pw"]),
    "dsn url in env": ({"transport": "stdio", "command": "db-server", "env": {"DATABASE_URL": "postgres://postgres:synthetic-dsn-pw@db.example.test:5432/app"}},
                       ["synthetic-dsn-pw"]),
    "dsn pairs in env": ({"transport": "stdio", "command": "db-server", "env": {"PG_CONN": "host=db user=app password=synthetickvpass"}}, ["synthetickvpass"]),
    "ado pairs in env": ({"transport": "stdio", "command": "db-server", "env": {"CONN": "Server=db;Password=syntheticadopass;"}}, ["syntheticadopass"]),
    "env named PASS": ({"transport": "stdio", "command": "db-server", "env": {"DB_PASS": "syntheticdbpass"}}, ["syntheticdbpass"]),
    "env named PWD": ({"transport": "stdio", "command": "db-server", "env": {"PGPWD": "syntheticpgpwd"}}, ["syntheticpgpwd"]),
    "env named PAT": ({"transport": "stdio", "command": "gh-server", "env": {"GITHUB_PAT": "syntheticghpat"}}, ["syntheticghpat"]),
    "session header": ({"transport": "http", "url": "https://mcp.example.test/mcp", "headers": {"X-Session": "syntheticsession"}}, ["syntheticsession"]),
    "cookie header pair": ({"transport": "http", "url": "https://mcp.example.test/mcp", "headers": {"Cookie": "sid=syntheticcookie"}},
                           ["sid=syntheticcookie", "syntheticcookie"]),
    "json in env": ({"transport": "stdio", "command": "cloud-server", "env": {"CONFIG": json.dumps({"apiKey": "syntheticjsonkey"})}}, ["syntheticjsonkey"]),
    "pat flag": ({"transport": "stdio", "command": "npx", "args": ["-y", "gh-server", "--pat", "syntheticpatvalue"]}, ["syntheticpatvalue"]),
    "pw flag": ({"transport": "stdio", "command": "npx", "args": ["-y", "db-server", "--pw", "syntheticpwvalue"]}, ["syntheticpwvalue"]),
    "bearer flag with equals": ({"transport": "stdio", "command": "npx", "args": ["-y", "remote", "--bearer=syntheticbearer"]}, ["syntheticbearer"]),
    "unlabelled flag before a key": ({"transport": "stdio", "command": "npx", "args": ["-y", "gh-server", "--access", "synthetic0pat0value0999"]},
                                     ["synthetic0pat0value0999"]),
    "base64 key with padding": ({"transport": "stdio", "command": "node", "args": ["server.js", "c3ludGhldGljMGtleTA5OTk="]}, ["c3ludGhldGljMGtleTA5OTk="]),
    # 퍼센트로 싼 질의 · 사용자 정보 - 싼 꼴(정의 그대로) · 푼 꼴 · 다시 싼 꼴 모두다(merge1 census 59)
    "percent-encoded query value": ({"transport": "http", "url": "https://pq.example.test/mcp?api_key=synthetic%2Bkey%2Fvalue12"},
                                    ["synthetic%2Bkey%2Fvalue12", "synthetic+key/value12", "synthetic%2Bkey/value12"]),
    "percent-encoded userinfo password": ({"transport": "stdio", "command": "npx", "args": ["mcp-remote", "https://bob:synthetic%40pw%3Avalue@remote.example.test/mcp"]},
                                          ["synthetic%40pw%3Avalue", "synthetic@pw:value"]),
    "key that a url would encode": ({"transport": "stdio", "command": "node", "args": ["server.js", "synthetic+0key/Q8w3e5r7"]},
                                    ["synthetic+0key/Q8w3e5r7", "synthetic%2B0key%2FQ8w3e5r7", "synthetic%2B0key/Q8w3e5r7"]),
    # 재검사(merge1 census 1 · 7 · 66): `-` 로 시작하는 값 · 비밀 꼴 경로의 다음 인자 · 경로 꼴 암호 · 쿠키 짝 · 이름표 없는 인증 머리 · 낱말 · 경로 안의 키
    "dash value after a password flag": ({"transport": "stdio", "command": "x", "args": ["--password", "-synthetic2abc"]}, ["-synthetic2abc"]),
    "dash value after a key flag": ({"transport": "stdio", "command": "x", "args": ["--api-key", "-SyntheticNoDigitKey"]}, ["-SyntheticNoDigitKey"]),
    "argument after a secret-word path": ({"transport": "stdio", "command": "x", "args": ["/etc/token.json", "synthetic9after"]}, ["synthetic9after"]),
    "path-shaped password after its flag": ({"transport": "stdio", "command": "x", "args": ["--password", "Synthetic/2024.Ok"]}, ["Synthetic/2024.Ok"]),
    "path-shaped password after equals": ({"transport": "stdio", "command": "x", "args": ["--password=Synthetic/2024.Ok"]}, ["Synthetic/2024.Ok"]),
    "cookie pair in a header argument": ({"transport": "stdio", "command": "x", "args": ["--header", "Cookie: a=1; sid=synthetic9"]}, ["synthetic9"]),
    "cookie pair in an ordinary env value": ({"transport": "stdio", "command": "x", "env": {"HDR": "Cookie: sid=synthetic9"}}, ["synthetic9"]),
    "bearer under an ordinary header": ({"transport": "http", "url": "https://h.example.test/mcp", "headers": {"X-Upstream": "Bearer syntheticupstream"}},
                                        ["syntheticupstream", "Bearer syntheticupstream"]),
    "bearer in an ordinary header argument": ({"transport": "stdio", "command": "x", "args": ["--header", "X-Upstream: Bearer syntheticupstream"]},
                                              ["syntheticupstream"]),
    "env named CREDS": ({"transport": "stdio", "command": "x", "env": {"AWS_CREDS": "syntheticcreds"}}, ["syntheticcreds"]),
    "env named PASSCODE": ({"transport": "stdio", "command": "x", "env": {"PASSCODE": "syntheticcode"}}, ["syntheticcode"]),
    "passcode flag": ({"transport": "stdio", "command": "x", "args": ["--passcode", "syntheticcode"]}, ["syntheticcode"]),
    "sas signature query": ({"transport": "http", "url": "https://blob.example.test/c?sv=2020&sig=syntheticsigvalue"}, ["syntheticsigvalue"]),
    "key inside a directory argument": ({"transport": "stdio", "command": "x", "args": ["/home/user1/.keys/synthetic0seg0K7q2x9w"]},
                                        ["synthetic0seg0K7q2x9w"]),
    "key inside a path after a key flag": ({"transport": "stdio", "command": "x", "args": ["--key", "C:/keys/synthetic0seg0K7q2x9w/client.pem"]},
                                           ["synthetic0seg0K7q2x9w"]),
    # 재검사 P1: 인자 안의 JSON(Smithery CLI 의 문서 꼴 `--config '{"braveApiKey": …}'`) · 비밀 꼴 열쇠 밑의 목록 · 객체 · 숫자 · 비밀 꼴 흘림표의 JSON 값
    "json config argument": ({"transport": "stdio", "command": "npx", "args": ["-y", "@smithery/cli@latest", "run", "@smithery-ai/brave-search",
                                                                              "--config", '{"braveApiKey":"syntheticbravekey"}']}, ["syntheticbravekey"]),
    "json config argument with spacing": ({"transport": "stdio", "command": "npx", "args": ["-y", "@smithery/cli@latest", "run", "@smithery-ai/brave-search",
                                                                                           "--config", '{"braveApiKey": "syntheticbravekey"}']},
                                          ["syntheticbravekey"]),
    "json config after equals": ({"transport": "stdio", "command": "npx", "args": ["x", "--config=" + json.dumps({"apiKey": "syntheticshortkey", "debug": False})]},
                                 ["syntheticshortkey"]),
    "list under a secret json key": ({"transport": "stdio", "command": "x", "env": {"CONFIG": json.dumps({"credentials": [{"value": "syntheticnestedval"}]})}},
                                     ["syntheticnestedval"]),
    "number under a secret json key": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"apiKey": 86753091234})]}, ["86753091234"]),
    "json value of a secret flag": ({"transport": "stdio", "command": "x", "args": ["--credentials", json.dumps({"value": "syntheticflagjson"})]},
                                    ["syntheticflagjson"]),
    # 재검사 P3: 공백이 든 짝의 값 · `이름=Bearer <값>` 짝 · 싸지 않은 `/` · `#` 가 든 주소의 암호
    "pair value with spaces": ({"transport": "stdio", "command": "db-server", "env": {"CONN": "Server=db;Password=synthetic pass phrase;"}},
                               ["synthetic pass phrase"]),
    "authorization pair in env": ({"transport": "stdio", "command": "x", "env": {"HDRS": "Authorization=Bearer synthetictokenval"}}, ["synthetictokenval"]),
    "dsn password with a slash": ({"transport": "stdio", "command": "db-server", "env": {"DATABASE_URL": "postgres://app:synthetic/pw1@db.example.test/app"}},
                                  ["synthetic/pw1"]),
    "dsn password with a hash": ({"transport": "stdio", "command": "db-server", "args": ["postgres://app:synthetic#pw1@db.example.test/app"]},
                                 ["synthetic#pw1"]),
    # k1 의 마지막 재검사 P2: 비밀 꼴이 아닌 JSON 열쇠 밑의 글 잎도 맨 인자와 같은 규칙을 지난다(인자 · env 값 · 머리 값 안의 JSON)
    "shaped key under an ordinary json key in an argument": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"value": "synthetic0json0Q8w3e5r7"})]},
                                                             ["synthetic0json0Q8w3e5r7"]),
    "shaped key under an ordinary json key in env": ({"transport": "stdio", "command": "x", "env": {"CONFIG": json.dumps({"value": "synthetic0json0Q8w3e5r7"})}},
                                                     ["synthetic0json0Q8w3e5r7"]),
    "shaped key under an ordinary json key in a header": ({"transport": "http", "url": "https://h.example.test/mcp",
                                                           "headers": {"X-Config": json.dumps({"value": "synthetic0json0Q8w3e5r7"})}}, ["synthetic0json0Q8w3e5r7"]),
    "bearer under an ordinary json key": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"upstream": "Bearer syntheticjsonbearer"})]},
                                          ["syntheticjsonbearer", "Bearer syntheticjsonbearer"]),
    "name and value header pair in json": ({"transport": "stdio", "command": "x", "env": {"HEADERS": json.dumps([{"name": "Authorization",
                                                                                                                 "value": "Bearer syntheticpairbearer"}])}},
                                           ["syntheticpairbearer"]),
    "name and value pair with a secret name in json": ({"transport": "stdio", "command": "x", "env": {"HEADERS": json.dumps([{"name": "X-Api-Key",
                                                                                                                             "value": "syntheticnvkey"}])}},
                                                       ["syntheticnvkey"]),
    "header text under an ordinary json key": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"extra": "Authorization: Bearer syntheticleafhdr"})]},
                                               ["syntheticleafhdr"]),
    "dsn pairs under an ordinary json key": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"dsn": "host=db password=syntheticleafpw"})]},
                                             ["syntheticleafpw"]),
    "url password under an ordinary json key": ({"transport": "stdio", "command": "x", "env": {"CONFIG": json.dumps({"endpoint": "https://bob:syntheticleafurlpw@h.example.test/x"})}},
                                                ["syntheticleafurlpw"]),
    "secret flag inside a json list": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"args": ["--api-key", "syntheticlistkey"]})]},
                                       ["syntheticlistkey"]),
    "json inside a json string": ({"transport": "stdio", "command": "x", "args": ["--config", json.dumps({"inner": json.dumps({"value": "synthetic0json0Q8w3e5r7"})})]},
                                  ["synthetic0json0Q8w3e5r7"]),
}


@pytest.mark.parametrize("form", sorted(CREDENTIAL_FORMS))
def test_redaction_values_find_credentials_by_the_shape_of_the_definition(integrated, form):
    server, credentials = CREDENTIAL_FORMS[form]
    _add("formed", custom={"name": "Formed", "server": server})
    values = apps.redaction_values("alpha")
    for credential in credentials:
        assert credential in values.names and credential in values.text, credential


def test_redaction_values_leave_ordinary_definition_words_alone(integrated):
    """구조로 고르되 낱말 · 경로 · 흘림표 · 패키지 이름 · 주소의 사용자 이름은 자격이 아니다 - 그 값이 든 도구를 빼지 않고, 자리 인자는 글에서도 지우지 않는다."""
    _add("plain", custom={"name": "Plain", "server": {"transport": "stdio", "command": "npx", "args": [
        "-y", "@modelcontextprotocol/server-filesystem", "--read-only", "C:/srv/app2024/workspace/index.js", "./tools/run2024.py", "mcp-remote2",
        "https://postgres@db.example.test/catalog"],
        "env": {"BYPASS_MODE": "everything", "COMPASS_HEADING": "northbound", "DATABASE_URL": "postgres://postgres:synthetic-dsn-pw@db.example.test/app"}}})
    values = apps.redaction_values("alpha")
    assert "synthetic-dsn-pw" in values.names
    for word in ("@modelcontextprotocol/server-filesystem", "--read-only", "C:/srv/app2024/workspace/index.js", "./tools/run2024.py", "mcp-remote2",
                 "postgres", "catalog"):
        assert word not in values.text and word not in values.names, word
    for word in ("everything", "northbound"):
        assert word in values.text and word not in values.names, word        # 비밀 아닌 env 값은 글에서만 지운다(이름표 `BYPASS` · `COMPASS` 는 비밀 꼴이 아니다)


WINDOWS_DIR = "C:\\Users\\user42\\projects"                       # 사용자 이름에 숫자가 든 폴더 - 통째로는 16자 넘게 글자와 숫자가 섞였다


def test_redaction_values_leave_folders_and_versioned_packages_alone_while_keys_beside_them_still_count(integrated):
    """폴더 경로(뿌리 있는 것 · `owner/repo` 꼴)와 판 이름은 무작위 키 꼴이라도 자격이 아니고 글에서도 지우지 않는다(merge1 census 1 · 66 의 재검사 - 파일 시스템 ·
    git 앱의 결과 경로가 `[redacted]` 가 되고 도구가 빠졌다). 같은 정의의 키(자리 인자 · 흘림표의 값 · 경로 안의 키 구간)는 그대로 자격이다."""
    plain = [WINDOWS_DIR, "/home/user1/workspace", "C:/Users/user42/nabla", "\\\\fileserver01\\share2024", "~/vaults/notes2024",
             "mcp-server-kubernetes@2.1.0", "@acme/mcp-server-docs2@1.4.0", "mcp-server-git==2024.1.15", "acme-org/repo-2024-tools"]
    _add("folders", custom={"name": "Folders", "server": {"transport": "stdio", "command": "npx", "args": [
        "-y", "mcp-server-kubernetes@2.1.0", "@acme/mcp-server-docs2@1.4.0", "mcp-server-git==2024.1.15", WINDOWS_DIR, "/home/user1/workspace",
        "--repository", "C:/Users/user42/nabla", "\\\\fileserver01\\share2024", "~/vaults/notes2024", "acme-org/repo-2024-tools",
        "/home/user1/.keys/synthetic0seg0K7q2x9w", "--api-key", "synthetic-zq81abcdef12", "synthetic0pos0Q8w3e5r7", "Ab3dEf/gH1jKlMnOpQ8rStU"]}})
    values = apps.redaction_values("alpha")
    for word in plain:
        assert word not in values.text and word not in values.names, word
    for credential in ("synthetic0seg0K7q2x9w", "synthetic-zq81abcdef12", "synthetic0pos0Q8w3e5r7", "Ab3dEf/gH1jKlMnOpQ8rStU"):
        assert credential in values.names and credential in values.text, credential


def test_redaction_values_read_every_value_after_a_secret_flag_as_a_credential_as_the_release_stack_did(integrated):
    """비밀 꼴 흘림표의 값(다음 인자 · `=` 뒤)은 경로 · 방식 낱말 · 흘림표 꼴이어도 자격이다 - `feat/release-stack`(769ad356)의 규칙이고, 하드 스톱의 비밀
    경로라 느슨하게 하지 않는다(merge1 census 66 의 거짓 양성은 주인의 승인을 기다린다, D661 「남은 것」). 비밀 꼴 낱말이 든 무작위 키 꼴 경로 인자 자체도 자격이다."""
    _add("filed", custom={"name": "Filed", "server": {"transport": "stdio", "command": "npx", "args": [
        "-y", "some-server", "--token-file", "/home/user/.config/token2024.json", "--auth-mode", "interactive", "--key", "C:/keys/client2024.pem",
        "--api-key", "--synthetic-word", "--auth-type=devicecode", "--secret", "-Synthetic0dash0Key9", "--api-key", "synthetic-zq81abcdef12",
        "--token-file", "synthetic0inline0tok77", "--password", "-synthetic2abc", "--password-file", "/run/secrets/db2024/password",
        "--key-type", "rsa-sha256", "/home/user1/tokens2024/store", "-y"]}})
    values = apps.redaction_values("alpha")
    for credential in ("/home/user/.config/token2024.json", "interactive", "C:/keys/client2024.pem", "--synthetic-word", "devicecode",
                       "/run/secrets/db2024/password", "rsa-sha256", "-Synthetic0dash0Key9", "synthetic-zq81abcdef12", "synthetic0inline0tok77",
                       "-synthetic2abc", "/home/user1/tokens2024/store"):
        assert credential in values.names and credential in values.text, credential


def _release_stack_redactions(server: dict) -> tuple[set, set]:
    """`feat/release-stack`(769ad356)의 `app_connections._redact_definition` 을 그대로 옮긴 잣대 - 지금의 규칙이 이것보다 덜 모으면 하드 스톱의 비밀 경로가
    느슨해진 것이다(작업 규칙 5)."""
    from urllib.parse import parse_qsl, urlsplit
    label = re.compile(r"(token|key|secret|passw|auth|credential)", re.IGNORECASE)
    text, names = set(), set()

    def forms(value, credential):
        if not isinstance(value, str) or len(value) < 8:
            return
        made = {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
        text.update(made)
        if credential is True or (credential is None and len(value) >= 16 and any(c.isalpha() for c in value) and any(c.isdigit() for c in value)):
            names.update(made)

    def pieces(value, credential):
        if isinstance(value, str):
            for part in value.split():
                if part != value:
                    forms(part, credential)

    for container in ("headers", "env"):
        for name, value in (server.get(container) or {}).items():
            credential = True if label.search(str(name)) else None
            forms(value, credential)
            pieces(value, credential)
    url = server.get("url")
    if isinstance(url, str):
        forms(url, False)
        parts = urlsplit(url)
        for piece in [seg for seg in parts.path.split("/") if seg]:
            forms(piece, None)
        for name, piece in parse_qsl(parts.query):
            forms(piece, True if label.search(name) else None)
    args = server.get("args") or []
    for index, arg in enumerate(args):
        if not isinstance(arg, str) or not label.search(arg):
            continue
        if "=" in arg:
            forms(arg.split("=", 1)[1], True)
            pieces(arg.split("=", 1)[1], True)
            continue
        forms(arg, None)
        following = args[index + 1] if index + 1 < len(args) else None
        forms(following, True)
        pieces(following, True)
    return text, names


_BASE_FLAGS = ["--api-key", "--token", "--password", "--secret", "--auth", "--token-file", "--auth-mode", "--key-path", "--auth-type", "--token-url",
               "--credentials", "--keyfile", "--monkey", "/etc/token.json", "./keys", "--header", "--access", "-y", "--root"]
_BASE_VALUES = ["synthetic9Key8Value7AbcXyz", "syntheticshortval", "/run/secrets/syntheticpw", "C:/Users/user42/projects", "-hunter2abcd",
                "--synthetic-word", "-syntheticword", "Synthetic2024.Ok", "keys/synthetic.pem", "synthetic@latest", "~/synthetic/key.json",
                "./synthetic12345678901", "../synth/AbCd1234567890xx", "syntheticAB12/CD34/EF56", "Bearer syntheticbearerval",
                "Authorization: Bearer syntheticauthhdr", "a=1;token=syntheticpairtok", "https://u:syntheticupw1@h.example.test/x?key=syntheticqk1",
                "\\\\server\\share\\synthetic12345678", "interactive", "production", "C:\\keys\\synthetic99887766aa.pem", "/home/user1/tokens2024/store"]


def PAIR_SHAPES(value):
    """이름 · 값 짝의 열쇠 꼴 - 이름 열쇠(`name` · `key` · `header`)와 값 열쇠(`value` · `val`)를 대소문자를 바꿔 가며(merge1 독립 검사 P3)."""
    return ([{"name": "Authorization", "value": value}], {"Name": "X-Api-Key", "Value": value}, {"KEY": "API_TOKEN", "VALUE": value},
            {"header": "Authorization", "val": value}, {"Header": "X-Auth-Token", "Val": value}, [{"Key": "PASSWORD", "vAl": value}])


@pytest.mark.parametrize("shape", range(6))
@pytest.mark.parametrize("where", ["argument", "env", "header"])
def test_a_name_and_value_pair_counts_whatever_the_letter_case_of_its_keys(shape, where):
    """이름 칸이 비밀 꼴인 이름 · 값 짝은 열쇠의 대소문자와 상관없이(`Name` · `Value` · `val` · `Val`) 그 값이 자격이다. 이름 칸이 비밀 꼴이 아니면
    (`Accept`) 값은 자격으로 오르지 않는다 - 그 규칙은 그대로다."""
    value = "syntheticpairword"                    # 무작위 키 꼴이 아닌 값 - 짝의 규칙만 자격으로 올린다

    def server_with(text: str) -> dict:
        return {"argument": {"command": "npx", "args": ["x", "--config", text]}, "env": {"command": "npx", "env": {"CONFIG": text}},
                "header": {"url": "https://h.example.test/mcp", "headers": {"X-Config": text}}}[where]

    out = apps._Collected()
    apps._redact_definition(out, json.dumps(server_with(json.dumps(PAIR_SHAPES(value)[shape]))))
    assert value in out.names and value in out.text
    # 같은 꼴의 짝에 비밀 꼴이 아닌 이름(`Accept`)을 단 대조 - 세 그릇 모두에서 그 값이 실제로 정의에 들어간다(R6-B 10: 전에는 인자 그릇에만 넣고
    # env · 머리 그릇은 그 값을 넣지도 않은 채 없다고 확인했다)
    control = PAIR_SHAPES("everything")[shape]
    for pair in (control if isinstance(control, list) else [control]):
        label = next(key for key in pair if key.casefold() in apps._PAIR_NAME_KEYS)
        pair[label] = "Accept"
    definition = json.dumps(server_with(json.dumps(control)))
    assert "everything" in definition and "Accept" in definition        # 대조의 짝이 그 그릇의 정의에 실제로 들었다
    plain = apps._Collected()
    apps._redact_definition(plain, definition)
    assert "everything" not in plain.names                              # 이름 칸이 비밀 꼴이 아니면 자격으로 오르지 않는다


def test_redaction_values_never_collect_less_than_the_release_stack_did():
    """하드 스톱의 비밀 경로(`backend/app_connections.py`)는 더 엄하게만 바꾼다(merge1 census 재검사 P2) - 흘림표 열아홉 × 값 스물셋(다음 인자 · `=` 뒤)과
    env · 머리 이름 여덟 × 값 스물셋, 그리고 그 값들을 JSON 여섯 꼴에 실은 인자 · env · 머리에서, 769ad356 의 규칙이 지우거나 자격으로 읽은 값은 지금도
    모두 그렇다."""
    servers = []
    for flag in _BASE_FLAGS:
        for value in _BASE_VALUES:
            servers.append({"command": "npx", "args": ["x", flag, value]})
            if flag.startswith("-"):
                servers.append({"command": "npx", "args": ["x", flag + "=" + value]})
    for name in ("API_KEY", "TOKEN_FILE", "AUTH_MODE", "HOME", "PASSWORD", "KEY_PATH", "DB_URL", "WORKSPACE"):
        for value in _BASE_VALUES:
            servers.append({"command": "npx", "env": {name: value}})
            servers.append({"url": "https://h.example.test/mcp?api_key=synthetic0q0" + str(len(servers)), "headers": {name: value}})
    # JSON 안의 값(비밀 꼴 열쇠 · 아닌 열쇠 · 목록 · 이름 · 값 짝)을 인자 · `=` 뒤 · env · 머리에 실은 꼴 - 잎을 읽는 규칙을 더한 뒤에도 덜 모으지 않는다
    for value in _BASE_VALUES:
        for doc in ({"value": value}, {"apiKey": value}, {"upstream": value}, [value], ["--api-key", value], [{"name": "Authorization", "value": value}],
                    *PAIR_SHAPES(value), [{"name": "Accept", "value": value}], {"Name": "Accept", "Val": value}):
            for text in (json.dumps(doc), json.dumps(doc, separators=(",", ":"))):
                servers.append({"command": "npx", "args": ["x", "--config", text]})
                servers.append({"command": "npx", "args": ["x", "--config=" + text]})
                servers.append({"command": "npx", "args": ["x", "--token", text]})
                servers.append({"command": "npx", "env": {"CONFIG": text, "API_TOKEN": text}})
                servers.append({"url": "https://h.example.test/mcp", "headers": {"X-Config": text, "Authorization": text}})
    for server in servers:
        out = apps._Collected()
        apps._redact_definition(out, json.dumps(server))
        text, names = _release_stack_redactions(server)
        assert not text - out.text, (server, text - out.text)
        assert not names - out.names, (server, names - out.names)


# 구조로 알아본 칸의 값이 모두 모이는가(R6-B 2) - 꼴마다 (정의, 자격이어야 할 값, `guard` 여야 할 짧은 값)
STRUCTURAL_FIELDS = {
    "json under a secret key that holds json again": ({"command": "x", "env": {"CREDS": json.dumps({"credentials": json.dumps({"client_secret": "synthetic-inner-secret"})})}},
                                                      ["synthetic-inner-secret"], []),
    "colon flag value": ({"command": "x", "args": ["--token:synthetic-colon-tok1"]}, ["synthetic-colon-tok1"], []),
    "colon header flag": ({"command": "x", "args": ["-H:Authorization: Bearer synthetic-colon-hdr"]}, ["synthetic-colon-hdr", "Bearer synthetic-colon-hdr"], []),
    "quoted header value": ({"url": "https://h.example.test/mcp", "headers": {"X-Api-Key": '"synthetic-quoted-key"'}}, ["synthetic-quoted-key"], []),
    "quoted header text in an argument": ({"command": "x", "args": ["--header", "X-Api-Key: 'synthetic-quoted-hdr'"]}, ["synthetic-quoted-hdr"], []),
    "quoted flag value after equals": ({"command": "x", "args": ['--api-key="synthetic-quoted-arg"']}, ["synthetic-quoted-arg"], []),
    "quoted dsn pair": ({"command": "x", "env": {"CONN": "host=db password='synthetic dsn pass'"}}, ["synthetic dsn pass"], []),
    "raw lower-case percent query": ({"url": "https://h.example.test/mcp?api_key=synthetic%2fkey%2fvalue"}, ["synthetic%2fkey%2fvalue", "synthetic/key/value"], []),
    "raw query value after a semicolon": ({"url": "https://h.example.test/mcp?a=1;token=synthetic-semi-tok"}, ["synthetic-semi-tok"], []),
    # 8자보다 짧은 알아본 비밀 - 지우면 흔한 글이 망가지므로 `guard` 다(중계가 그 값이 든 글 · 결과를 뺀다)
    "short password env": ({"command": "x", "env": {"DB_PASS": "hunter2"}}, [], ["hunter2"]),
    "short password flag": ({"command": "x", "args": ["--password", "pw1"]}, [], ["pw1"]),
    "short password after equals": ({"command": "x", "args": ["--password=pw2"]}, [], ["pw2"]),
    "short url password": ({"command": "x", "args": ["postgres://app:pw3@db.example.test/app"]}, [], ["pw3"]),
    "short secret query": ({"url": "https://h.example.test/mcp?token=tk4"}, [], ["tk4"]),
    "short bearer token": ({"url": "https://h.example.test/mcp", "headers": {"Authorization": "Bearer tk5"}}, [], ["tk5"]),
    "short json api key": ({"command": "x", "args": ["--config", json.dumps({"apiKey": "k6"})]}, [], ["k6"]),
    "short secret pair": ({"command": "x", "env": {"CONN": "Server=db;Password=pw7;"}}, [], ["pw7"]),
    "short colon flag": ({"command": "x", "args": ["--token:tk8"]}, [], ["tk8"]),
}


@pytest.mark.parametrize("form", sorted(STRUCTURAL_FIELDS))
def test_structurally_recognised_fields_are_collected_whole_or_guarded(form):
    """알아본 칸(비밀 꼴 이름표의 값 · 주소의 암호 · 인증 방식 뒤의 토큰 · 비밀 꼴 열쇠 밑 JSON 안의 JSON)은 그대로의 꼴과 벗긴 꼴로 온전히 모이고, 8자보다
    짧으면 `guard` 에 든다(R6-B 2). 고치기 전에는 따옴표째로만 · 푼 꼴로만 모이거나, 짧으면 어디에도 없었다."""
    server, credentials, guarded = STRUCTURAL_FIELDS[form]
    out = apps._Collected()
    apps._redact_definition(out, json.dumps(server))
    for credential in credentials:
        assert credential in out.names and credential in out.text, credential
    for value in guarded:
        assert value in out.guard, value


def test_short_values_that_only_describe_a_secret_or_are_ordinary_stay_out_of_the_guard():
    """값의 자리 · 방식을 말하는 흘림표(`--token-file` · `--auth-mode` · `--key-type`)의 짧은 값과 비밀 꼴이 아닌 이름의 짧은 값, 서비스 계정 JSON 의 비밀 아닌 칸은
    `guard` 로 오르지 않는다 - 올리면 그 낱말이 든 모든 글이 빠진다. 769ad356 과 같이 긴 값은 여전히 자격이다."""
    out = apps._Collected()
    apps._redact_definition(out, json.dumps({"command": "x", "args": ["--auth-mode", "web", "--key-type", "rsa", "--token-file", "t.json", "--port", "80"],
                                             "env": {"NODE_ENV": "dev", "CREDENTIALS": json.dumps({"type": "sa", "version": 1, "private_key": "pk9"})}}))
    assert not {"web", "rsa", "t.json", "80", "dev", "sa", "1"} & out.guard
    assert "pk9" in out.guard                                             # 값 자체를 비밀이라 말하는 열쇠의 짧은 값은 오른다


def test_a_recognised_field_that_cannot_be_read_within_the_parsing_budget_closes_the_apps(integrated):
    """비밀 꼴 칸의 JSON 이 파싱 예산(깊이 · 크기)을 넘으면 그 안의 비밀을 다 모르므로 지울 목록을 내지 않는다(R6-B 2 - 전에는 깊이 16 에서 조용히 멈춰 그 밑의
    값이 빠진 목록을 냈다). 중계는 이 503 에 아무것도 넘기지 않는다."""
    deep: object = {"apiKey": "synthetic-deep-key-77"}
    for _ in range(apps.PARSE_DEPTH_MAX + 2):
        deep = {"inner": deep}
    _add("deep", custom={"name": "Deep", "server": {"transport": "stdio", "command": "x", "env": {"CREDENTIALS": json.dumps(deep)}}})
    with pytest.raises(apps.AppError) as closed:
        apps.redaction_values("alpha")
    assert closed.value.status == 503
    with pytest.raises(apps._Uncoverable):
        apps._redact_definition(apps._Collected(), json.dumps({"command": "x", "args": ["--config", json.dumps(deep)]}))


def _differential_corpus() -> list[dict]:
    """a83d1542 의 잣대와 견줄 정의들 - 769ad356 잣대의 시험이 쓰는 꼴 전부 · 구조로 고르는 꼴 · 새 꼴(R6-B 2)."""
    servers = []
    for flag in _BASE_FLAGS:
        for value in _BASE_VALUES:
            servers.append({"command": "npx", "args": ["x", flag, value]})
            if flag.startswith("-"):
                servers.append({"command": "npx", "args": ["x", flag + "=" + value]})
                servers.append({"command": "npx", "args": ["x", flag + ":" + value]})
    for name in ("API_KEY", "TOKEN_FILE", "AUTH_MODE", "HOME", "PASSWORD", "KEY_PATH", "DB_URL", "WORKSPACE"):
        for value in _BASE_VALUES:
            for quoted in (value, f'"{value}"', f"'{value}'"):
                servers.append({"command": "npx", "env": {name: quoted}})
                servers.append({"url": "https://h.example.test/mcp?api_key=synthetic0q0" + str(len(servers)), "headers": {name: quoted}})
    for value in _BASE_VALUES:
        for doc in ({"value": value}, {"apiKey": value}, {"credentials": json.dumps({"token": value})}, [value], ["--api-key", value], *PAIR_SHAPES(value)):
            text = json.dumps(doc)
            servers.append({"command": "npx", "args": ["x", "--config", text]})
            servers.append({"command": "npx", "env": {"CONFIG": text, "API_TOKEN": text}})
            servers.append({"url": "https://h.example.test/mcp", "headers": {"X-Config": text, "Authorization": text}})
    servers += [server for server, _ in CREDENTIAL_FORMS.values()] + [server for server, _, _ in STRUCTURAL_FIELDS.values()]
    servers += [{"url": f"https://h.example.test/mcp?{query}"} for query in
                ("api_key=synthetic%2Bkey%2Fvalue12", "token=synthetic%2fkey%2fvalue", "a=1;token=synthetic-semi-tok", "sig=syntheticsig%3D%3D", "x=y#token=frag-synthetic-1")]
    return servers


def test_the_collector_never_loses_what_the_reviewed_head_collected():
    """하드 스톱의 비밀 경로는 더 엄하게만 바꾼다(R6-B 2) - a83d1542 의 수집기(`_redaction_oracle_a83d1542` - 바이트 그대로 옮긴 잣대)가 지우거나 자격으로 읽은
    값은 지금도 모두 그렇다. 769ad356 잣대의 꼴 전부와 구조 꼴 · 새 꼴(콜론 흘림표 · 따옴표 · 그대로의 질의 · JSON 안의 JSON)의 정의에서, 그리고 JSON 칸에서 견준다."""
    import _redaction_oracle_a83d1542 as oracle

    corpus = _differential_corpus()
    assert len(corpus) > 2000
    for server in corpus:
        old, new = oracle._Collected(), apps._Collected()
        oracle._redact_definition(old, json.dumps(server))
        apps._redact_definition(new, json.dumps(server))
        assert not old.text - new.text, (server, old.text - new.text)
        assert not old.names - new.names, (server, old.names - new.names)
    for doc in ({"access_token": "synthetic-access-1", "refresh_token": "r2", "token_type": "Bearer"}, {"client_secret": 'synthetic"q3', "nested": [{"api_key": "k4"}]}):
        old, new = oracle._Collected(), apps._Collected()
        oracle._redact_json(old, doc)
        apps._redact_json(new, doc)
        assert not old.text - new.text and not old.names - new.names, doc


# ── 갈아 끼운 자격의 지우기 이력(R6-B 1) ─────────────────────────────────────────
def _token_doc(access: str) -> str:
    return json.dumps({"issuer": "https://issuer.example.test", "token_endpoint": "https://issuer.example.test/token", "token_type": "Bearer",
                       "access_token": access, "refresh_token": "synthetic-refresh-77"})


def _commit_token(access: str) -> dict:
    record = apps.read("alpha")
    return apps.commit_secret("alpha", "notion", "oauth_tokens", _token_doc(access), record_id=record["record_id"],
                              generation=record["generations"]["notion"])


def test_a_refreshed_token_keeps_the_one_it_replaced_in_the_redaction_values_for_its_generation(integrated):
    """OAuth 새로 고침은 토큰 칸을 갈고 기록의 판을 올리되 세대는 그대로라, 다리는 앞 토큰으로 지은 도구 목록을 계속 내놓는다(R6-B 1). 앞 토큰이 아직 유효한
    제공자면 앱이 그 값을 되비출 수 있으므로, 갈린 값은 그 세대 동안 지울 값에 남는다 - 키링에서 읽으므로 새로 뜬 중계 프로세스도 같다. 세대가 바뀐 뒤의 확정은
    옛 세대의 이력을 지운다."""
    _add("notion")
    _commit_token("synthetic-access-first-1")
    _commit_token("synthetic-access-second-2")                           # 새로 고침 - 같은 세대
    values = apps.redaction_values("alpha")                               # 상태 없는 읽기 - 새로 고침 뒤에 뜬 중계도 이것을 읽는다
    for access in ("synthetic-access-first-1", "synthetic-access-second-2"):
        assert access in values.names and access in values.text, access
    assert values.overflow == frozenset()
    assert real_secrets.get("alpha", "notion", "oauth_tokens") == _token_doc("synthetic-access-second-2")
    # 세대가 바뀐다(다리가 도구를 새로 짓는다) - 그 뒤의 첫 확정이 옛 세대의 이력을 지우고, 그때 갈린 값(새 세대가 시작될 때 살아 있던 것)만 남긴다
    doc = apps.read("alpha")
    advanced = json.loads(json.dumps(doc))
    apps._advance(advanced, "notion")
    apps._save(advanced, doc)
    _commit_token("synthetic-access-third-3")
    values = apps.redaction_values("alpha")
    assert "synthetic-access-first-1" not in values.text
    assert "synthetic-access-second-2" in values.names and "synthetic-access-third-3" in values.names
    assert sorted(name for name in real_secrets.fields("alpha", "notion") if name.startswith("scrub.")) == ["scrub.0", "scrub.meta"]
    # 끊기(`close`)는 키링의 칸을 모두 지운다 - 이력도 남지 않는다
    apps.close("alpha", "notion")
    assert real_secrets.fields("alpha", "notion") == []


def test_a_definition_edit_keeps_the_replaced_key_and_a_full_history_marks_the_overflow_without_overwriting(integrated):
    """Custom 정의를 같은 세대에서 고쳐도 앞 정의의 자격이 지울 값에 남는다(정의의 규칙으로 읽는다). 이력은 `SCRUB_HISTORY_MAX` 칸까지이고 다 차면 칸을
    덮어쓰지 않고 넘침 표지를 세운다(R7-B N1) - 담긴 값은 하나도 잃지 않고, 그 앱이 `overflow` 에 든다(중계가 그 앱의 도구에서 글 칸을 걷는다)."""
    def definition(key: str) -> dict:
        return {"transport": "stdio", "command": "x", "args": ["--api-key", key]}

    _add("edited", custom={"name": "Edited", "server": definition("synthetic-key-0")})
    for index in range(1, apps.SCRUB_HISTORY_MAX + 3):
        record = apps.read("alpha")
        apps.commit_secret("alpha", "edited", "definition", json.dumps(definition(f"synthetic-key-{index}")), record_id=record["record_id"],
                           generation=record["generations"]["edited"])
        if index == apps.SCRUB_HISTORY_MAX:
            values = apps.redaction_values("alpha")
            assert values.overflow == frozenset() and all(f"synthetic-key-{n}" in values.names for n in range(index + 1))
    values = apps.redaction_values("alpha")
    assert all(f"synthetic-key-{n}" in values.names for n in range(apps.SCRUB_HISTORY_MAX))   # 담긴 값은 덮이지 않았다
    assert f"synthetic-key-{apps.SCRUB_HISTORY_MAX + 2}" in values.names                         # 지금의 정의
    assert values.overflow == frozenset({"edited"})
    assert len([name for name in real_secrets.fields("alpha", "edited") if name.startswith("scrub.")]) == apps.SCRUB_HISTORY_MAX + 1


def _fill_notion_history() -> list[str]:
    """Notion 토큰을 이력이 다 찰 때까지 간다 - 갈린 값(이력에 든 것)들과 지금의 값을 돌려준다."""
    _add("notion")
    tokens = [f"synthetic-access-{n:02d}-fill" for n in range(apps.SCRUB_HISTORY_MAX + 1)]
    for token in tokens:
        _commit_token(token)
    assert apps.redaction_values("alpha").overflow == frozenset()
    return tokens


def test_a_full_history_whose_second_write_fails_keeps_every_value_and_its_overflow_mark(integrated, monkeypatch):
    """다 찬 이력에서 다음 확정의 둘째 키링 쓰기가 실패했다(R7-B N1) - 먼저 쓴 것은 넘침 표지라 칸은 하나도 덮이지 않았고, 표지가 남아 그 앱이 `overflow`
    에 들며, 자격 칸은 앞 값 그대로다. 전에는 첫 쓰기가 가장 오래된 칸을 덮고 둘째 쓰기(목록)가 실패해 그 값을 잃었는데 옛 목록은 그대로 읽혔다."""
    tokens = _fill_notion_history()
    put, writes = real_secrets.put, []

    def second_fails(agent, app, field, value, **kwargs):
        writes.append(field)
        if len(writes) == 2:
            raise real_secrets.SecureStorageUnavailable()
        return put(agent, app, field, value, **kwargs)

    monkeypatch.setattr(real_secrets, "put", second_fails)
    with pytest.raises(Exception):
        _commit_token("synthetic-access-next-fill")
    monkeypatch.setattr(real_secrets, "put", put)
    assert writes[0] == "scrub.meta"                                      # 표지가 먼저다
    values = apps.redaction_values("alpha")
    assert all(token in values.names for token in tokens)
    assert values.overflow == frozenset({"notion"})
    assert real_secrets.get("alpha", "notion", "oauth_tokens") == _token_doc(tokens[-1])


def test_a_clock_that_runs_backwards_changes_nothing_in_the_history(integrated, monkeypatch):
    """이력은 시각을 적지 않는다(R7-B N1) - 시계가 뒤로 가도 담긴 값 · 넘침 표지가 그대로다(전에는 벽시계의 순서로 덮을 칸과 버린 시각을 골랐다)."""
    import time

    clock = iter(range(10_000_000, 0, -1000))
    monkeypatch.setattr(time, "time", lambda: float(next(clock)))
    tokens = _fill_notion_history()
    _commit_token("synthetic-access-after-fill")
    values = apps.redaction_values("alpha")
    assert all(token in values.names for token in tokens[:-1]) and "synthetic-access-after-fill" in values.names   # 담긴 칸은 그대로다
    assert values.overflow == frozenset({"notion"})                       # 다 찬 뒤에 갈린 값(tokens[-1])은 담지 않았다 - 그래서 표지가 선다


def test_a_history_out_of_step_with_its_list_reads_as_an_overflow(integrated):
    """목록에 없는 칸(칸을 쓴 뒤 목록을 쓰기 전에 끊겼다) · 목록의 칸이 없다 · 목록을 읽지 못한다 - 읽는 쪽은 넘친 것으로 치고 남은 값은 모은다(R7-B N1)."""
    _add("notion")
    _commit_token("synthetic-access-first-1")
    _commit_token("synthetic-access-second-2")
    with real_secrets.lock("alpha"):
        real_secrets.put("alpha", "notion", "scrub.7", _token_doc("synthetic-access-orphan-7"))
    values = apps.redaction_values("alpha")
    assert values.overflow == frozenset({"notion"}) and "synthetic-access-orphan-7" in values.names
    assert "synthetic-access-first-1" in values.names
    with real_secrets.lock("alpha"):
        real_secrets.delete("alpha", "notion", "scrub.7")
        real_secrets.delete("alpha", "notion", "scrub.0")
    assert apps.redaction_values("alpha").overflow == frozenset({"notion"})
    with real_secrets.lock("alpha"):
        real_secrets.put("alpha", "notion", "scrub.meta", "not json")
    assert apps.redaction_values("alpha").overflow == frozenset({"notion"})


def test_a_reader_with_no_open_bridge_empties_the_history_and_its_overflow_mark(integrated):
    """`forget` 은 읽기 전에 그 에이전트의 지난 자격과 넘침 표지를 키링에서 지운다(D867). 지금의 자격 · 기록 · 세대는 그대로이고, 다음에 갈린 값부터 다시 적는다. 청하지 않은
    읽기는 이력을 건드리지 않는다."""
    tokens = _fill_notion_history()
    _commit_token("synthetic-access-after-fill")
    _commit_token("synthetic-access-latest-fill")
    record = apps.read("alpha")
    assert apps.redaction_values("alpha").overflow == frozenset({"notion"})
    assert apps.redaction_values("alpha").overflow == frozenset({"notion"})    # 읽기만으로는 비지 않는다
    values = apps.redaction_values("alpha", custom=False, forget=True)
    assert values.overflow == frozenset() and "synthetic-access-latest-fill" in values.names
    assert not any(token in values.text for token in tokens)
    assert [name for name in real_secrets.fields("alpha", "notion") if name.startswith("scrub.")] == []
    assert apps.read("alpha") == record and real_secrets.get("alpha", "notion", "oauth_tokens") == _token_doc("synthetic-access-latest-fill")
    _commit_token("synthetic-access-next-fill")
    values = apps.redaction_values("alpha")
    assert "synthetic-access-latest-fill" in values.names and values.overflow == frozenset()


def test_an_emptying_cut_short_reads_as_full_and_the_next_one_finishes(integrated, monkeypatch):
    """비우다 키링이 멈췄다 - 그 읽기는 503 이고, 남은 칸은 목록과 어긋나 넘친 것으로 읽힌다(닫힌 쪽). 다음에 비우면 풀린다."""
    _fill_notion_history()
    delete, gone = real_secrets.delete, []

    def third_fails(agent, app, field, **kwargs):
        gone.append(field)
        if len(gone) == 3:
            raise real_secrets.SecureStorageUnavailable()
        return delete(agent, app, field, **kwargs)

    monkeypatch.setattr(real_secrets, "delete", third_fails)
    with pytest.raises(apps.AppError) as stopped:
        apps.redaction_values("alpha", forget=True)
    assert stopped.value.status == 503 and "scrub.meta" not in gone            # 목록은 마지막에 지운다
    monkeypatch.setattr(real_secrets, "delete", delete)
    assert apps.redaction_values("alpha").overflow == frozenset({"notion"})
    assert apps.redaction_values("alpha", forget=True).overflow == frozenset()


def test_a_scope_change_interrupted_before_its_record_is_saved_still_covers_the_token_it_deleted(integrated, monkeypatch):
    """범위를 바꾸면 토큰을 지우고 세대를 올린 기록을 저장한다 - 저장이 실패하면 옛 세대가 그대로 서고 다리의 데운 목록은 지운 토큰으로 지었을 수 있다.
    그래서 지우기 전에 그 토큰을 옛 세대의 이력에 둔다(R7-B N1 - 전에는 토큰과 이력을 모두 지운 뒤에 저장했다)."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    live = _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-live-9")
    apps.commit_secret("alpha", "linear", "oauth_tokens", live, record_id=record["record_id"], generation=record["generations"]["linear"])
    before = apps.read("alpha")
    save = apps._save

    def interrupted(updated, previous):
        if updated["generations"]["linear"] != previous["generations"]["linear"]:
            raise OSError("synthetic interruption")
        return save(updated, previous)

    monkeypatch.setattr(apps, "_save", interrupted)
    with pytest.raises(OSError):
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": before["revision"]})
    assert apps.read("alpha")["generations"] == before["generations"]
    assert not real_secrets.has("alpha", "linear", "oauth_tokens")       # 토큰은 지웠다(철회도 불렀다)
    values = apps.redaction_values("alpha")
    assert "synthetic-linear-live-9" in values.names and "fixture-access-token" in values.names


def test_a_history_cleanup_that_fails_after_the_scope_change_keeps_the_revoke(integrated, monkeypatch):
    """범위 바꾸기의 이력 정리는 세대를 올린 기록을 저장한 뒤에 하고 실패해도 바꾸기를 깨지 않는다 - 지운 토큰의 철회는 그대로 불린다(R7-B N1: 전에는 정리
    실패가 503 으로 올라 준비한 철회를 잃었다)."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-next-2"),
                       record_id=record["record_id"], generation=record["generations"]["linear"])
    revoked = []
    monkeypatch.setattr(real_oauth, "prepare_revoke", lambda agent, app: lambda: revoked.append(app) or True)
    delete = real_secrets.delete

    def scrub_fails(agent, app, field, **kwargs):
        if field.startswith("scrub."):
            raise real_secrets.SecureStorageUnavailable()
        return delete(agent, app, field, **kwargs)

    monkeypatch.setattr(real_secrets, "delete", scrub_fails)
    out = apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": apps.read("alpha")["revision"]})
    assert revoked == ["linear"] and out["warning"] is None
    assert out["connections"][0]["state"] == "sign_in_needed" and not real_secrets.has("alpha", "linear", "oauth_tokens")
    assert "synthetic-linear-next-2" not in apps.redaction_values("alpha").text   # 남은 칸은 옛 세대라 거르개에 들지 않는다


def test_close_saves_the_generation_before_deleting_history_and_keeps_revoke_on_cleanup_failure(integrated, monkeypatch):
    """끊기 · 지우기(`close`)는 세대를 올린 기록을 먼저 저장한 뒤 키링(자격 · 지우기 이력)을 지운다(R7-B N1) - 저장이 실패하면 자격과 이력이 그대로 남고
    철회도 부르지 않으며, 저장 뒤 키링 삭제가 실패해도 세대는 이미 올라가 옛 이력이 거르개에 들지 않고 준비한 철회는 그대로 불린다."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    live = _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-close-2")
    apps.commit_secret("alpha", "linear", "oauth_tokens", live, record_id=record["record_id"], generation=record["generations"]["linear"])
    before = apps.read("alpha")
    revoked = []
    monkeypatch.setattr(real_oauth, "prepare_revoke", lambda agent, app: lambda: revoked.append(app) or True)
    save = apps._save
    monkeypatch.setattr(apps, "_save", lambda updated, previous: (_ for _ in ()).throw(OSError("synthetic save failure")))
    with pytest.raises(OSError):
        apps.close("alpha", "linear", remove=True)
    monkeypatch.setattr(apps, "_save", save)
    assert apps.read("alpha")["generations"] == before["generations"] and revoked == []
    values = apps.redaction_values("alpha")
    assert "synthetic-linear-close-2" in values.names and "fixture-access-token" in values.names   # 저장이 실패했다 - 자격 · 이력 모두 남는다
    monkeypatch.setattr(real_secrets, "delete_all", lambda agent, app: (_ for _ in ()).throw(real_secrets.SecureStorageUnavailable()))
    with pytest.raises(apps.AppError) as failed:
        apps.close("alpha", "linear", remove=True)
    assert failed.value.status == 503 and revoked == ["linear"]
    after = apps.read("alpha")
    assert after["generations"]["linear"] == before["generations"]["linear"] + 1
    assert after["connections"][0]["enabled"] is False and after["connections"][0]["state"] == "disconnected"
    assert "fixture-access-token" not in apps.redaction_values("alpha").text                      # 남은 옛 이력은 세대가 앞이라 거르개에 들지 않는다


def test_a_credential_is_not_replaced_when_its_history_cannot_be_written(integrated, monkeypatch):
    """갈아 끼울 값을 이력에 쓰지 못하면 새 값으로 갈지 않는다(닫힌 쪽) - 이력에 없는 값으로 다리가 지은 목록이 남지 않게."""
    _add("notion")
    _commit_token("synthetic-access-first-1")
    put = real_secrets.put

    def refusing(agent, app, field, value, **kwargs):
        if field.startswith("scrub."):
            raise real_secrets.SecureStorageUnavailable()
        return put(agent, app, field, value, **kwargs)

    monkeypatch.setattr(real_secrets, "put", refusing)
    with pytest.raises(Exception):
        _commit_token("synthetic-access-second-2")
    assert real_secrets.get("alpha", "notion", "oauth_tokens") == _token_doc("synthetic-access-first-1")


def _history_fields(app: str = "notion") -> list[str]:
    return sorted(name for name in real_secrets.fields("alpha", app) if name.startswith("scrub."))


def test_a_restore_drops_the_earlier_generations_history_without_a_later_commit(integrated):
    """되돌리기는 세대를 올린다 - 그 뒤의 확정이 없어도 옛 세대의 이력은 지울 값에서 빠지고 키링에서도 지워진다(R7-B N4: 전에는 다음 확정이 올 때까지 그 값이
    키링과 거르개에 남았다)."""
    _add("notion")
    _commit_token("synthetic-access-first-1")
    _commit_token("synthetic-access-second-2")
    assert "synthetic-access-first-1" in apps.redaction_values("alpha").names
    apps.restore("alpha", base_revision=apps.read("alpha")["revision"])
    assert "synthetic-access-first-1" not in apps.redaction_values("alpha").text
    assert _history_fields() == []


def test_a_cleanup_cut_short_by_the_keyring_leaves_nothing_in_the_filter_and_finishes_on_the_next_write(integrated, monkeypatch):
    """세대를 올린 뒤의 이력 지우기가 키링의 실패로 반만 됐다 - 되돌리기는 그대로 끝나고, 남은 칸은 읽는 쪽이 세대로 걸러 지울 값에 들지 않으며, 다음 확정이 남은
    칸을 마저 지운다(R7-B N4)."""
    _add("notion")
    _commit_token("synthetic-access-first-1")
    _commit_token("synthetic-access-second-2")
    _commit_token("synthetic-access-third-3")
    delete, failed = real_secrets.delete, []

    def flaky(agent, app, field, **kwargs):
        if field.startswith("scrub.") and not failed:
            failed.append(field)
            raise real_secrets.SecureStorageUnavailable()
        return delete(agent, app, field, **kwargs)

    monkeypatch.setattr(real_secrets, "delete", flaky)
    apps.restore("alpha", base_revision=apps.read("alpha")["revision"])
    assert failed and _history_fields()                                   # 반만 지웠다
    values = apps.redaction_values("alpha")
    assert "synthetic-access-first-1" not in values.text and "synthetic-access-second-2" not in values.text
    _commit_token("synthetic-access-fourth-4")                            # 새 세대의 첫 확정이 남은 칸을 지우고 제 칸을 둔다
    assert _history_fields() == ["scrub.0", "scrub.meta"]
    values = apps.redaction_values("alpha")
    assert "synthetic-access-third-3" in values.names and "synthetic-access-second-2" not in values.text


def test_a_scope_change_drops_the_history_even_when_no_token_is_stored(integrated):
    """범위를 바꾸면 세대가 오른다 - 지금 키링에 토큰이 없어도 옛 세대의 이력을 지운다(R7-B N4: 전에는 토큰이 있을 때만 지웠다)."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-next-1"),
                       record_id=record["record_id"], generation=record["generations"]["linear"])
    assert _history_fields("linear") == ["scrub.0", "scrub.meta"]
    with real_secrets.lock("alpha"):
        real_secrets.delete("alpha", "linear", "oauth_tokens")
    apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": apps.read("alpha")["revision"]})
    assert _history_fields("linear") == []


def test_a_scope_change_still_revokes_when_live_field_delete_fails_midway(integrated, monkeypatch):
    """범위 바꾸기의 `_sign_out` 이 라이브 토큰 값을 지운 뒤 색인 갱신에서 실패했다(R8-B P2) - 503 이 올라가더라도 준비한 제공자 철회는 잠금 밖에서 그대로
    불리고, 지우기 전에 적어 둔 이력이 지워진 토큰의 거르개 커버리지를 지킨다."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    live = _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-partial-8")
    apps.commit_secret("alpha", "linear", "oauth_tokens", live, record_id=record["record_id"], generation=record["generations"]["linear"])
    before = apps.read("alpha")
    revoked = []
    monkeypatch.setattr(real_oauth, "prepare_revoke", lambda agent, app: lambda: revoked.append(app) or True)
    index_drop = real_secrets._index_drop

    def index_fails(kr, rid, agent_id, app_id, fields):
        if app_id == "linear" and "oauth_tokens" in fields:
            raise real_secrets.SecureStorageUnavailable()
        return index_drop(kr, rid, agent_id, app_id, fields)

    monkeypatch.setattr(real_secrets, "_index_drop", index_fails)
    with pytest.raises(apps.AppError) as failed:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": before["revision"]})
    assert failed.value.status == 503 and revoked == ["linear"]
    assert not real_secrets.has("alpha", "linear", "oauth_tokens")        # 값은 실제로 지워졌다
    assert apps.read("alpha")["generations"] == before["generations"]     # 기록은 바뀌지 않았다
    values = apps.redaction_values("alpha")
    assert "synthetic-linear-partial-8" in values.names and "fixture-access-token" in values.names


def test_the_first_fresh_sign_in_after_a_failed_scope_change_purge_cleans_up_stale_history(integrated, monkeypatch):
    """범위 바꾸기가 세대를 올리고 라이브 토큰을 지운 뒤 옛 세대 이력 지우기가 실패했다 - 다음 첫 새 로그인은 앞 라이브 값이 없어도 이전 세대(`meta.generation < generation`)의
    남은 이력을 지운다(R8-B P2). 반대로 기록 저장이 실패해 세대가 오르지 않은 현재 세대의 이력은 첫 새 로그인이 지우지 않는다."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-old-1"),
                       record_id=record["record_id"], generation=record["generations"]["linear"])
    delete = real_secrets.delete

    def scrub_fails(agent, app, field, **kwargs):
        if field.startswith("scrub."):
            raise real_secrets.SecureStorageUnavailable()
        return delete(agent, app, field, **kwargs)

    monkeypatch.setattr(real_secrets, "delete", scrub_fails)
    apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": apps.read("alpha")["revision"]})
    monkeypatch.setattr(real_secrets, "delete", delete)
    assert not real_secrets.has("alpha", "linear", "oauth_tokens")
    assert _history_fields("linear") == ["scrub.0", "scrub.1", "scrub.meta"]
    after_patch = apps.read("alpha")
    fresh = _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-fresh-2")
    apps.commit_secret("alpha", "linear", "oauth_tokens", fresh, record_id=after_patch["record_id"], generation=after_patch["generations"]["linear"])
    assert _history_fields("linear") == []
    values = apps.redaction_values("alpha")
    assert "synthetic-linear-fresh-2" in values.names and "synthetic-linear-old-1" not in values.text

    # 대조: 기록 저장 실패로 세대가 그대로인데 라이브 토큰만 지워졌으면, 같은 세대의 첫 새 로그인이 그 세대의 이력을 지우지 않는다
    save = apps._save
    monkeypatch.setattr(apps, "_save", lambda updated, previous: (_ for _ in ()).throw(OSError("synthetic interruption")))
    with pytest.raises(OSError):
        apps.patch("alpha", "linear", {"scopes": ["read", "write"], "base_revision": apps.read("alpha")["revision"]})
    monkeypatch.setattr(apps, "_save", save)
    same_gen = apps.read("alpha")
    assert not real_secrets.has("alpha", "linear", "oauth_tokens") and _history_fields("linear") == ["scrub.0", "scrub.meta"]
    apps.commit_secret("alpha", "linear", "oauth_tokens", _oauth_blob("read").replace("fixture-access-token", "synthetic-linear-fresh-3"),
                       record_id=same_gen["record_id"], generation=same_gen["generations"]["linear"])
    values = apps.redaction_values("alpha")
    assert "synthetic-linear-fresh-2" in values.names and "synthetic-linear-fresh-3" in values.names


def test_redaction_values_take_a_lone_surrogate_in_a_definition_value_without_closing_the_apps(integrated):
    """키링의 정의 글이 JSON escape `\\ud800`(짝 없는 서러게이트)을 품어도 그 꼴들을 낸다 - 퍼센트로 싸다 `UnicodeEncodeError` 가 나면 그 에이전트의 앱 전부가
    503 이었다. 추가의 길(`_custom`)은 그런 정의를 받지 않으므로 키링에 바로 둔다(다른 쓰개 · 옛 기록이 남긴 값의 자리)."""
    value = "synthetic\ud800surrogate1"
    server = {"transport": "stdio", "command": "x", "env": {"API_TOKEN": "synthetic-placeholder-1"}}
    _add("odd", custom={"name": "Odd", "server": server})
    with real_secrets.lock("alpha"):
        real_secrets.put("alpha", "odd", "definition", json.dumps({**server, "env": {"API_TOKEN": value}}))
    values = apps.redaction_values("alpha")
    assert value in values.names and value in values.text


def test_a_scope_change_does_not_revoke_when_delete_fails_before_value_removal_but_still_revokes_after(integrated, monkeypatch):
    """R9 P2: 범위 바꾸기의 `_sign_out` 이 라이브 값을 지우기 전에 실패하면(값 여전히 키링에 살아 있음 · 또는 확인 불가) 503 으로 끝내되 제공자 자격을
    철회하지 않는다. 반대로 머리(값)가 지워진 뒤 조각 삭제나 색인 갱신에서 실패한 부분 삭제에서는 여전히 철회를 부른다."""
    _signed_in_linear("read write")
    record = apps.read("alpha")
    live = _oauth_blob("read write").replace("fixture-access-token", "synthetic-linear-predelete-1")
    apps.commit_secret("alpha", "linear", "oauth_tokens", live, record_id=record["record_id"], generation=record["generations"]["linear"])
    before = apps.read("alpha")
    revoked: list[str] = []
    monkeypatch.setattr(real_oauth, "prepare_revoke", lambda agent, app: lambda: revoked.append(app) or True)

    # (a1) 값(머리) 삭제 전에 실패 -> 값이 그대로 살아 있고 철회는 불리지 않는다
    raw_delete = real_secrets._raw_delete

    def head_fails(kr, target):
        if target.endswith(":alpha:linear:oauth_tokens"):
            raise real_secrets.SecureStorageUnavailable()
        return raw_delete(kr, target)

    monkeypatch.setattr(real_secrets, "_raw_delete", head_fails)
    with pytest.raises(apps.AppError) as failed:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": before["revision"]})
    monkeypatch.setattr(real_secrets, "_raw_delete", raw_delete)
    assert failed.value.status == 503 and revoked == []
    assert real_secrets.get("alpha", "linear", "oauth_tokens") == live
    current = apps.read("alpha")
    assert current["generations"] == before["generations"]
    assert current["connections"][0]["state"] == "connected" and current["connections"][0]["scopes"] == ["read", "write"]

    # (a2) delete 와 뒤따르는 get 확인이 모두 실패(키링 응답 불가) -> 불확실하므로 라이브 자격을 철회하지 않는다
    real_delete, real_get = real_secrets.delete, real_secrets.get
    delete_called = [False]

    def both_fail_delete(agent, app, field, **kwargs):
        delete_called[0] = True
        raise real_secrets.SecureStorageUnavailable()

    def both_fail_get(agent, app, field, **kwargs):
        if delete_called[0] and (agent, app, field) == ("alpha", "linear", "oauth_tokens"):
            raise real_secrets.SecureStorageUnavailable()
        return real_get(agent, app, field, **kwargs)

    monkeypatch.setattr(real_secrets, "delete", both_fail_delete)
    monkeypatch.setattr(real_secrets, "get", both_fail_get)
    with pytest.raises(apps.AppError) as unreadable:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": before["revision"]})
    monkeypatch.setattr(real_secrets, "delete", real_delete)
    monkeypatch.setattr(real_secrets, "get", real_get)
    assert unreadable.value.status == 503 and revoked == []
    assert real_secrets.get("alpha", "linear", "oauth_tokens") == live

    # (b1) 머리 삭제 성공 뒤 조각 삭제에서 실패 -> get 은 None(값이 사라짐) 이므로 철회가 불린다
    def chunk_fails(kr, target):
        if ":alpha:linear:oauth_tokens:" in target:
            raise real_secrets.SecureStorageUnavailable()
        return raw_delete(kr, target)

    monkeypatch.setattr(real_secrets, "_raw_delete", chunk_fails)
    with pytest.raises(apps.AppError) as chunk_err:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": before["revision"]})
    monkeypatch.setattr(real_secrets, "_raw_delete", raw_delete)
    assert chunk_err.value.status == 503 and revoked == ["linear"]
    assert real_secrets.get("alpha", "linear", "oauth_tokens") is None

    # (b2) 값 전체 삭제 성공 뒤 색인 갱신(_index_drop)에서 실패 -> 여전히 철회가 불린다
    live2 = _oauth_blob("read write").replace("fixture-access-token", "synthetic-linear-postdelete-2")
    rec2 = apps.read("alpha")
    apps.commit_secret("alpha", "linear", "oauth_tokens", live2, record_id=rec2["record_id"], generation=rec2["generations"]["linear"])
    index_drop = real_secrets._index_drop

    def index_fails(kr, rid, agent_id, app_id, fields):
        if app_id == "linear" and "oauth_tokens" in fields:
            raise real_secrets.SecureStorageUnavailable()
        return index_drop(kr, rid, agent_id, app_id, fields)

    monkeypatch.setattr(real_secrets, "_index_drop", index_fails)
    with pytest.raises(apps.AppError) as idx_err:
        apps.patch("alpha", "linear", {"scopes": ["read"], "base_revision": apps.read("alpha")["revision"]})
    monkeypatch.setattr(real_secrets, "_index_drop", index_drop)
    assert idx_err.value.status == 503 and revoked == ["linear", "linear"]
    assert real_secrets.get("alpha", "linear", "oauth_tokens") is None


def test_redaction_values_holds_agent_lock_across_reread_and_agent_keyring_reads_without_nesting_app_client(integrated, monkeypatch):
    """Security-5 P1-1: `redaction_values` 는 `needs` 가 있으면 `store.lock(agent)` 안에서 `read(agent)` 를 다시 읽고 에이전트 소유 키링 읽기와
    이력 읽기를 모두 마친 뒤 잠금을 놓는다(`APP_CLIENT` 는 잠금 밖에서 읽어 중첩이 없다). 동시 `close` · `patch` · `restore` 가 앞 세대 기록과
    지워진 키링을 짝짓지 못한다."""
    _add("notion")
    _commit_token("synthetic-atomic-T1-1111")
    _commit_token("synthetic-atomic-T2-2222")
    with real_secrets.lock(real_secrets.APP_CLIENT):
        real_secrets.put(real_secrets.APP_CLIENT, "notion", "oauth_client",
                         json.dumps({"client_id": "cid", "client_secret": "synthetic-client-sec-9999"}))

    # 1) 잠금 규율: 잠금 안의 재읽기와 owner == agent 의 모든 fields/get 은 held("alpha") == True, APP_CLIENT 읽기는 held("alpha") == False
    events: list[tuple[str, str, bool]] = []
    orig_read, orig_fields, orig_get = apps.read, real_secrets.fields, real_secrets.get

    def trace_read(agent):
        events.append(("read", agent, real_secrets.held(agent)))
        return orig_read(agent)

    def trace_fields(owner, app, **kwargs):
        events.append(("fields", owner, real_secrets.held("alpha")))
        return orig_fields(owner, app, **kwargs)

    def trace_get(owner, app, field, **kwargs):
        events.append(("get", owner, real_secrets.held("alpha")))
        return orig_get(owner, app, field, **kwargs)

    monkeypatch.setattr(apps, "read", trace_read)
    monkeypatch.setattr(real_secrets, "fields", trace_fields)
    monkeypatch.setattr(real_secrets, "get", trace_get)
    snap = apps.redaction_values("alpha", custom=False)
    monkeypatch.setattr(apps, "read", orig_read)
    monkeypatch.setattr(real_secrets, "fields", orig_fields)
    monkeypatch.setattr(real_secrets, "get", orig_get)

    assert "synthetic-atomic-T1-1111" in snap.names and "synthetic-atomic-T2-2222" in snap.names
    assert "synthetic-client-sec-9999" in snap.names
    read_events = [item for item in events if item[0] == "read"]
    assert read_events == [("read", "alpha", False), ("read", "alpha", True)]
    locked_read_idx = events.index(("read", "alpha", True))
    agent_ops = [(idx, item) for idx, item in enumerate(events) if item[0] in ("fields", "get") and item[1] == "alpha"]
    client_ops = [(idx, item) for idx, item in enumerate(events) if item[0] in ("fields", "get") and item[1] == real_secrets.APP_CLIENT]
    assert agent_ops and all(idx > locked_read_idx and item[2] is True for idx, item in agent_ops)
    assert client_ops and all(idx > agent_ops[-1][0] and item[2] is False for idx, item in client_ops)

    # 2) 초기 잠금 밖 `read` 와 `store.lock(agent)` 사이에 `close()` 가 끼어들어도, 잠금 안에서 재읽기해 새 세대(G+1)를 돌려준다
    pre_gen = apps.read("alpha")["generations"]["notion"]
    orig_lock = real_secrets.lock
    raced = [False]

    def race_before_lock(agent_id, **kwargs):
        if agent_id == "alpha" and not raced[0]:
            raced[0] = True
            apps.close("alpha", "notion")
        return orig_lock(agent_id, **kwargs)

    monkeypatch.setattr(real_secrets, "lock", race_before_lock)
    after_close = apps.redaction_values("alpha", custom=False)
    monkeypatch.setattr(real_secrets, "lock", orig_lock)
    assert raced[0] is True
    assert ("notion", pre_gen + 1) in after_close.generations and ("notion", pre_gen + 1) in after_close.all_generations
    assert ("notion", pre_gen) not in after_close.generations

    # 3) 잠금 안의 재읽기와 `store.fields()` 사이에 다른 스레드의 `close()` 가 끼어들 수 없다(잠금에서 막힌다)
    apps.patch("alpha", "notion", {"enabled": True, "base_revision": apps.read("alpha")["revision"]})
    _commit_token("synthetic-concurrent-T1-3333")
    _commit_token("synthetic-concurrent-T2-4444")
    live_gen = apps.read("alpha")["generations"]["notion"]
    started = threading.Event()
    finished = threading.Event()
    errors: list[BaseException] = []
    injected = [False]

    def run_close():
        started.set()
        try:
            apps.close("alpha", "notion")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=run_close)

    def fields_with_concurrent_close(owner, app, **kwargs):
        if owner == "alpha" and app == "notion" and not injected[0]:
            injected[0] = True
            assert real_secrets.held("alpha") is True
            worker.start()
            assert started.wait(timeout=2)
            # `close()` 는 `store.lock("alpha")` 에서 기다리므로 아직 끝나지 않고 키링도 지우지 못했다
            assert finished.wait(timeout=0.05) is False
        return orig_fields(owner, app, **kwargs)

    monkeypatch.setattr(real_secrets, "fields", fields_with_concurrent_close)
    consistent = apps.redaction_values("alpha", custom=False)
    monkeypatch.setattr(real_secrets, "fields", orig_fields)
    worker.join(timeout=5)
    assert not worker.is_alive() and finished.is_set() and errors == []
    assert consistent.generations == frozenset({("notion", live_gen)})
    assert "synthetic-concurrent-T1-3333" in consistent.names and "synthetic-concurrent-T2-4444" in consistent.names
    assert apps.read("alpha")["generations"]["notion"] == live_gen + 1


def test_redaction_values_never_open_the_keyring_for_credential_free_apps(integrated, monkeypatch):
    _add("filesystem")
    _add("github", agents=["beta"])

    def closed(*args, **kwargs):
        raise real_secrets.SecureStorageUnavailable()

    monkeypatch.setattr(real_secrets, "fields", closed)
    monkeypatch.setattr(real_secrets, "get", closed)
    monkeypatch.setattr(real_secrets, "lock", closed)
    alpha = apps.read("alpha")
    fs_gens = frozenset({("filesystem", alpha["generations"]["filesystem"])})
    assert apps.redaction_values("alpha") == apps.Redactions(
        frozenset(), frozenset(), generations=fs_gens, record_id=alpha["record_id"], all_generations=fs_gens)
    with pytest.raises(apps.AppError) as unreadable:
        apps.redaction_values("beta")
    assert unreadable.value.status == 503


@pytest.mark.parametrize("refused", ["PATH", "path", "NABLA_ROOT", "PYTHONPATH", "NOTIFY_SLACK_URL", "wake_token"])
def test_a_custom_definitions_env_names_are_checked_without_the_mcp_package(integrated, monkeypatch, refused):
    """공개판에는 `backend.mcp` 가 없다(owner 결정, private) - env 를 단 Custom 정의의 추가와 그 이름 검사가 MCP 꾸러미 없이 돈다. 전에는 `_custom` 이
    `backend.mcp.registry` 를 늦게 import 해 공개판의 verify --full 에서 이 파일의 시험 21 개가 `ModuleNotFoundError` 였다(merge1 gate 8b). 예약 · 소유 이름은
    MCP 등록과 같은 한 판정(`credentials.env_name_allowed`)으로 여전히 거절한다."""
    monkeypatch.setitem(sys.modules, "backend.mcp", None)              # import 하면 ImportError - 꾸러미가 없는 설치와 같다
    monkeypatch.setitem(sys.modules, "backend.mcp.registry", None)
    _add("envy", custom={"name": "Envy", "server": {"transport": "stdio", "command": "envy", "env": {"API_TOKEN": "synthetic-env-1"}}})
    assert "synthetic-env-1" in apps.redaction_values("alpha").names
    with pytest.raises(apps.AppError) as caught:
        _add("refused", custom={"name": "Refused", "server": {"transport": "stdio", "command": "envy", "env": {refused: "synthetic-env-2"}}})
    assert str(caught.value) == "Invalid Custom MCP environment name"
