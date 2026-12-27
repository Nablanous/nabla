"""앱의 OAuth 클라이언트(`backend/app_oauth.py`) — 발견 · 동적 등록 · PKCE · 교환 · 새로 고침 · 철회를 잰다.

가짜 MCP 서버와 가짜 인가 서버는 `httpx.MockTransport` 하나(`World`)이고, 교환 · 새로 고침이 돌려준 토큰은 시험의 확정(`_commit` —
백엔드 바탕의 `commit_secret` 이 잠금 안에서 할 일)이 가짜 OS 키링(`fake_keyring`)에 둔다 — 실제 앱 · 실제 OAuth 서버 · 실제 키링은
부르지 않는다. 토큰 · secret 은 눈에 띄는 카나리아 값이라 예외 문장 · repr · 로그에 새면 바로 보인다.
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import logging
import threading
import time
import urllib.parse

import httpx
import pytest

from backend import app_oauth, app_secrets
from backend.app_oauth import OAuthError, SignInNeeded

RS = "https://mcp.example.test/mcp"
RS_ORIGIN = "https://mcp.example.test"
ISSUER = "https://auth.example.test"
AGENT = "claude"
OTHER_AGENT = "codex"
APP = "linear"
REDIRECT = app_oauth.redirect_uri(47217)
NOW = 1_800_000_000.0

ACCESS = "CanaryAccessToken0123456789"
REFRESH = "CanaryRefreshToken0123456789"
ROTATED = "CanaryRotatedRefresh0123456789"
NEW_ACCESS = "CanaryNewAccessToken0123456789"
DCR_SECRET = "CanaryDcrFixture0123456789"
APP_SECRET = "Canary:App+Secret/=0123"
DESCRIPTION = "CanaryErrorDescription0123456789"
CANARIES = (ACCESS, REFRESH, ROTATED, NEW_ACCESS, DCR_SECRET, APP_SECRET, DESCRIPTION)


@pytest.fixture(autouse=True)
def _sealed(fake_keyring):
    # 봉인(`_hermetic_keyring`)이 빠지면 이 픽스처가 없어 모든 시험이 실제 키링에 닿기 전에 멈춘다.
    assert fake_keyring.hermetic


def _json(doc, status=200, headers=None):
    return httpx.Response(status, json=doc, headers=headers)


def _token_body(access=ACCESS, refresh=REFRESH, expires_in=3600, **extra):
    body = {"access_token": access, "token_type": "Bearer", "expires_in": expires_in}
    if refresh is not None:
        body["refresh_token"] = refresh
    body.update(extra)
    return body


def _form(request: httpx.Request) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(request.content.decode("utf-8"), keep_blank_values=True).items()}


class World:
    """가짜 MCP 서버(보호 자원) + 인가 서버. `routes` 의 "방법 주소"(질의 빼고)가 답을 정하고 나머지는 404 다. 받은 요청을 `requests` 에 쌓는다."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.token_calls = 0
        self.token_delay = 0.0
        self.token_replies: list = []
        self._lock = threading.Lock()
        self.prm = {"resource": RS, "authorization_servers": [ISSUER], "scopes_supported": ["read", "write"]}
        self.as_doc = {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/authorize",
            "token_endpoint": ISSUER + "/token",
            "registration_endpoint": ISSUER + "/register",
            "revocation_endpoint": ISSUER + "/revoke",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_basic", "client_secret_post"],
        }
        self.routes = {
            f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp": lambda r: _json(self.prm),
            f"GET {ISSUER}/.well-known/oauth-authorization-server": lambda r: _json(self.as_doc),
            f"POST {ISSUER}/register": lambda r: _json({"client_id": "client-dcr-1"}, 201),
            f"POST {ISSUER}/token": self._token,
            f"POST {ISSUER}/revoke": lambda r: httpx.Response(200),
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self.requests.append(request)
        route = self.routes.get(f"{request.method} {request.url.copy_with(query=None)}")
        return route(request) if route else httpx.Response(404)

    def _token(self, request):
        with self._lock:
            self.token_calls += 1
            reply = self.token_replies.pop(0) if self.token_replies else None
        if self.token_delay:
            time.sleep(self.token_delay)
        if isinstance(reply, Exception):
            raise reply
        return reply if reply is not None else _json(_token_body())

    def client(self, **kwargs) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), **kwargs)

    def urls(self, method: str | None = None) -> list[str]:
        return [str(r.url.copy_with(query=None)) for r in self.requests if method is None or r.method == method]

    def posts(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST" and r.url.path == path]


@pytest.fixture
def world():
    return World()


def _metadata(world):
    return app_oauth.discover(RS, http=world.client())


def _commit(result, root=None):
    """확정 — 백엔드 바탕의 `commit_secret` 이 하는 일의 키링 쪽(그 에이전트의 잠금 안에서 토큰 칸에 둔다, PRD §6.2)."""
    with app_secrets.lock(result.agent_id, root=root):
        app_secrets.put(result.agent_id, result.app_id, result.FIELD, result.value, root=root)


def _sign_in(world, *, agent=AGENT, source=app_oauth.SOURCE_DCR, now=NOW, scopes=("read",), root=None):
    meta = _metadata(world)
    if source == app_oauth.SOURCE_DCR:
        app_oauth.register(agent, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=now, root=root)
    pending = app_oauth.authorization_url(agent, APP, meta, redirect_uri=REDIRECT, scopes=scopes, client_source=source,
                                          now=now, root=root)
    _commit(app_oauth.exchange(pending, code="code-1", http=world.client(), now=now, root=root), root=root)
    return meta, pending


def _refresh(agent=AGENT, *, root=None, **kwargs):
    """다리의 새로 고침 — 잠금 → 새로 고침 → 같은 잠금 안에서 확정(PRD §6.2). 기록 · 세대 대조는 백엔드 바탕의 몫이라 여기서는 뺀다."""
    with app_secrets.lock(agent, root=root):
        result = app_oauth.refresh(agent, APP, root=root, **kwargs)
        if result.changed:
            _commit(result, root=root)
    return result


def _stored_tokens(agent=AGENT, root=None) -> dict:
    return json.loads(app_secrets.get(agent, APP, app_secrets.FIELD_OAUTH_TOKENS, root=root))


def _delete_all(agent=AGENT, app=APP, root=None) -> int:
    with app_secrets.lock(agent, root=root):
        return app_secrets.delete_all(agent, app, root=root)


# ── 발견 ──────────────────────────────────────────────────────────────────


def test_discover_reads_the_path_inserted_resource_metadata_first(world):
    meta = _metadata(world)
    assert meta.resource == RS and meta.issuer == ISSUER
    assert meta.authorization_endpoint == ISSUER + "/authorize" and meta.token_endpoint == ISSUER + "/token"
    assert meta.registration_endpoint == ISSUER + "/register" and meta.revocation_endpoint == ISSUER + "/revoke"
    assert meta.scopes_supported == ("read", "write")      # 보호 자원이 알린 범위가 먼저다
    assert "client_secret_post" in meta.token_endpoint_auth_methods and meta.iss_parameter_supported is False
    assert world.urls() == [f"{RS_ORIGIN}/.well-known/oauth-protected-resource/mcp",
                            f"{ISSUER}/.well-known/oauth-authorization-server"]


def test_discover_falls_back_to_the_root_resource_metadata_and_accepts_the_origin(world):
    del world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp"]
    world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource"] = lambda r: _json({**world.prm, "resource": RS_ORIGIN})
    meta = _metadata(world)
    assert meta.resource == RS_ORIGIN
    assert world.urls()[:2] == [f"{RS_ORIGIN}/.well-known/oauth-protected-resource/mcp",
                                f"{RS_ORIGIN}/.well-known/oauth-protected-resource"]


def test_discover_follows_the_www_authenticate_resource_metadata(world):
    del world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp"]
    world.routes[f"GET {RS}"] = lambda r: httpx.Response(
        401, headers={"WWW-Authenticate": 'Bearer error="invalid_token", resource_metadata="https://mcp.example.test/meta/prm.json"'})
    world.routes[f"GET {RS_ORIGIN}/meta/prm.json"] = lambda r: _json(world.prm)
    meta = _metadata(world)
    assert meta.resource == RS and meta.issuer == ISSUER
    assert f"{RS_ORIGIN}/meta/prm.json" in world.urls()


def test_discover_uses_only_the_resource_metadata_url_it_is_given(world):
    world.routes[f"GET {RS_ORIGIN}/meta/prm.json"] = lambda r: _json(world.prm)
    meta = app_oauth.discover(RS, resource_metadata_url=f"{RS_ORIGIN}/meta/prm.json", http=world.client())
    assert meta.issuer == ISSUER
    assert f"{RS_ORIGIN}/.well-known/oauth-protected-resource/mcp" not in world.urls()
    with pytest.raises(OAuthError) as caught:
        app_oauth.discover(RS, resource_metadata_url=f"{RS_ORIGIN}/meta/missing.json", http=world.client())
    assert caught.value.code == "discovery_failed"


def test_discover_falls_back_to_the_legacy_origin_issuer(world):
    world.routes = {f"GET {RS_ORIGIN}/.well-known/oauth-authorization-server":
                    lambda r: _json({**world.as_doc, "issuer": RS_ORIGIN})}
    meta = _metadata(world)
    assert meta.issuer == RS_ORIGIN and meta.resource == RS


def test_authorization_server_metadata_is_searched_in_the_spec_order_for_a_path_issuer(world):
    issuer = ISSUER + "/tenant1"
    world.prm["authorization_servers"] = [issuer]
    world.routes.pop(f"GET {ISSUER}/.well-known/oauth-authorization-server")
    world.routes[f"GET {ISSUER}/tenant1/.well-known/openid-configuration"] = lambda r: _json({**world.as_doc, "issuer": issuer})
    meta = _metadata(world)
    assert meta.issuer == issuer
    assert world.urls()[1:] == [f"{ISSUER}/.well-known/oauth-authorization-server/tenant1",
                                f"{ISSUER}/.well-known/openid-configuration/tenant1",
                                f"{ISSUER}/tenant1/.well-known/openid-configuration"]


def test_a_path_less_issuer_tolerates_only_a_trailing_slash(world):
    world.as_doc["issuer"] = ISSUER + "/"
    assert _metadata(world).issuer == ISSUER + "/"
    issuer = ISSUER + "/tenant1"
    world.prm["authorization_servers"] = [issuer]
    world.routes[f"GET {ISSUER}/.well-known/oauth-authorization-server/tenant1"] = lambda r: _json({**world.as_doc, "issuer": issuer + "/"})
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "issuer_mismatch"


@pytest.mark.parametrize("resource", ["https://other.example.test/mcp", "https://mcp.example.test/other", RS_ORIGIN])
def test_resource_metadata_naming_another_server_is_refused(world, resource):
    world.prm["resource"] = resource
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "resource_mismatch"


def test_a_server_that_names_its_whole_host_is_accepted_only_by_the_name_that_was_read_beforehand(world):
    world.prm["resource"] = RS_ORIGIN
    assert app_oauth.discover(RS, resource=RS_ORIGIN, http=world.client()).resource == RS_ORIGIN
    elsewhere = "https://other.example.test"
    for named, answered in ((None, RS_ORIGIN), (RS_ORIGIN + "/other", RS_ORIGIN), (RS_ORIGIN, RS_ORIGIN + "/other"), (elsewhere, RS_ORIGIN), (elsewhere, elsewhere)):
        world.prm["resource"] = answered
        with pytest.raises(OAuthError) as caught:
            app_oauth.discover(RS, resource=named, http=world.client())
        assert caught.value.code == "resource_mismatch"                 # 적어 둔 이름이라도 다른 호스트면 받지 않는다


def test_an_issuer_that_names_itself_differently_is_refused(world):
    world.as_doc["issuer"] = "https://evil.example.test"
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "issuer_mismatch"


@pytest.mark.parametrize("methods", [None, ["plain"], "S256"])
def test_a_server_without_s256_pkce_is_refused(world, methods):
    if methods is None:
        del world.as_doc["code_challenge_methods_supported"]
    else:
        world.as_doc["code_challenge_methods_supported"] = methods
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "pkce_unsupported"


@pytest.mark.parametrize("change", ["server", "issuer", "token", "registration", "userinfo", "fragment"])
def test_only_https_urls_without_userinfo_or_fragment_are_used(world, change):
    server = RS
    if change == "server":
        server = "http://mcp.example.test/mcp"
    elif change == "issuer":
        world.prm["authorization_servers"] = ["http://auth.example.test"]
    elif change == "token":
        world.as_doc["token_endpoint"] = "http://auth.example.test/token"
    elif change == "registration":
        world.as_doc["registration_endpoint"] = "https://user@auth.example.test/register"
    elif change == "userinfo":
        server = "https://user:pw@mcp.example.test/mcp"
    else:
        server = RS + "#frag"
    with pytest.raises(OAuthError) as caught:
        app_oauth.discover(server, http=world.client())
    assert caught.value.code == "bad_url"


def test_redirects_are_never_followed_even_by_a_client_that_would(world):
    elsewhere = "https://elsewhere.example.test/prm"
    world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp"] = lambda r: httpx.Response(302, headers={"Location": elsewhere})
    world.routes[f"GET {ISSUER}/.well-known/oauth-authorization-server"] = lambda r: httpx.Response(307, headers={"Location": elsewhere})
    with pytest.raises(OAuthError) as caught:
        app_oauth.discover(RS, http=world.client(follow_redirects=True))
    assert caught.value.code == "discovery_failed"
    assert not any("elsewhere" in url for url in world.urls())


def test_an_oversize_response_is_not_read(world):
    world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp"] = lambda r: httpx.Response(
        200, content=b'{"resource": "' + b"x" * (300 * 1024) + b'"}')
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "bad_response"


def test_an_unreachable_server_is_a_network_error(world):
    def down(request):
        raise httpx.ConnectError("connection refused", request=request)
    world.routes[f"GET {RS_ORIGIN}/.well-known/oauth-protected-resource/mcp"] = down
    with pytest.raises(OAuthError) as caught:
        _metadata(world)
    assert caught.value.code == "network"


# ── 동적 등록 ──────────────────────────────────────────────────────────────


def test_register_posts_a_public_pkce_client_and_keeps_it_in_the_keyring(world):
    info = app_oauth.register(AGENT, APP, _metadata(world), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    [post] = world.posts("/register")
    assert json.loads(post.content) == {"client_name": "Nabla", "redirect_uris": [REDIRECT],
                                        "grant_types": ["authorization_code", "refresh_token"],
                                        "response_types": ["code"], "token_endpoint_auth_method": "none"}
    assert info == app_oauth.ClientInfo(client_id="client-dcr-1", source="dcr", auth_method="none", issuer=ISSUER,
                                        redirect_uris=(REDIRECT,), has_secret=False)
    stored = json.loads(app_secrets.get(AGENT, APP, app_secrets.FIELD_OAUTH_CLIENT))
    assert stored["client_id"] == "client-dcr-1" and stored["source"] == "dcr" and stored["client_secret"] is None
    assert app_oauth.client_info(AGENT, APP) == info
    assert app_oauth.client_info(OTHER_AGENT, APP) is None


def test_a_confidential_registration_keeps_its_secret_only_in_the_keyring(world):
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json(
        {"client_id": "client-dcr-2", "client_secret": DCR_SECRET, "client_secret_expires_at": 0,
         "registration_access_token": "CanaryRegistrationToken", "registration_client_uri": ISSUER + "/register/2"}, 201)
    info = app_oauth.register(AGENT, APP, _metadata(world), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert info.has_secret and info.auth_method == "client_secret_basic"
    assert DCR_SECRET not in repr(info) and "CanaryRegistrationToken" not in repr(info)
    stored = json.loads(app_secrets.get(AGENT, APP, app_secrets.FIELD_OAUTH_CLIENT))
    assert stored["client_secret"] == DCR_SECRET and stored["registration_access_token"] == "CanaryRegistrationToken"


def test_a_live_registration_is_reused_unless_forced_or_stale(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert len(world.posts("/register")) == 1
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, force=True, http=world.client(), now=NOW)
    assert len(world.posts("/register")) == 2
    app_oauth.register(AGENT, APP, meta, redirect_uri=app_oauth.redirect_uri(47218), http=world.client(), now=NOW)
    assert len(world.posts("/register")) == 3
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json(
        {"client_id": "client-dcr-9", "client_secret": DCR_SECRET, "client_secret_expires_at": int(NOW) + 30}, 201)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, force=True, http=world.client(), now=NOW)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)   # 30초 뒤 만료 — 다시
    assert len(world.posts("/register")) == 5


def test_a_server_without_registration_is_refused_without_a_request(world):
    del world.as_doc["registration_endpoint"]
    meta = _metadata(world)
    before = len(world.requests)
    with pytest.raises(OAuthError) as caught:
        app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert caught.value.code == "registration_unsupported"
    assert len(world.requests) == before


def test_a_refused_registration_keeps_only_the_error_code(world):
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json(
        {"error": "invalid_client_metadata", "error_description": DESCRIPTION}, 400)
    with pytest.raises(OAuthError) as caught:
        app_oauth.register(AGENT, APP, _metadata(world), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert (caught.value.code, caught.value.status, caught.value.error) == ("registration_failed", 400, "invalid_client_metadata")
    assert DESCRIPTION not in str(caught.value) and DESCRIPTION not in repr(caught.value)
    assert not app_secrets.has(AGENT, APP, app_secrets.FIELD_OAUTH_CLIENT)


# ── 로그인 주소 ──────────────────────────────────────────────────────────────


def _query(url: str) -> dict:
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query, keep_blank_values=True))


def test_the_authorization_url_carries_pkce_s256_a_fresh_state_and_the_resource(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    first = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, scopes=["read", "write"], now=NOW)
    second = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, scopes=["read", "write"], now=NOW)
    q = _query(first.url)
    assert first.url.startswith(ISSUER + "/authorize?")
    assert q["response_type"] == "code" and q["client_id"] == "client-dcr-1" and q["redirect_uri"] == REDIRECT
    assert q["state"] == first.state and q["code_challenge_method"] == "S256"
    assert q["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(first.code_verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["scope"] == "read write" and q["resource"] == RS
    assert len(first.code_verifier) == 86
    assert first.state != second.state and first.code_verifier != second.code_verifier
    assert first.expires_at == NOW + app_oauth.STATE_TTL_SEC and not first.expired(NOW + 599) and first.expired(NOW + 601)
    assert first.matches_state(first.state) and not first.matches_state(second.state) and not first.matches_state(None)
    assert first.code_verifier not in repr(first)


def test_the_resource_can_be_left_out_for_providers_that_refuse_it(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, send_resource=False, now=NOW)
    assert "resource" not in _query(pending.url) and pending.resource is None and "scope" not in _query(pending.url)


def test_extra_params_are_added_but_never_override_core_ones(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW,
                                          extra_params={"access_type": "offline", "prompt": "consent"})
    assert _query(pending.url)["access_type"] == "offline" and _query(pending.url)["prompt"] == "consent"
    for core in ("state", "client_id", "redirect_uri", "code_challenge", "resource", "scope", "response_type",
                 "code_challenge_method"):
        with pytest.raises(ValueError):
            app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW, extra_params={core: "x"})
    for bad in ({"Bad-Key": "x"}, {"prompt": ""}, {"prompt": "a\nb"}):
        with pytest.raises(ValueError):
            app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW, extra_params=bad)
    for scopes in (["has space"], ['quo"te'], "read", ["x"] * 65):
        with pytest.raises(ValueError):
            app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW, scopes=scopes)


def test_a_query_already_in_the_authorization_endpoint_is_kept(world):
    world.as_doc["authorization_endpoint"] = ISSUER + "/authorize?tenant=t1"
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    assert _query(pending.url)["tenant"] == "t1" and _query(pending.url)["state"] == pending.state
    world.as_doc["authorization_endpoint"] = ISSUER + "/authorize?client_id=evil"
    meta = _metadata(world)
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    assert caught.value.code == "bad_url"


def test_the_authorization_url_needs_a_matching_client(world):
    meta = _metadata(world)
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    assert caught.value.code == "no_client"
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=app_oauth.redirect_uri(47218), now=NOW)
    assert caught.value.code == "redirect_mismatch"
    other_issuer = app_oauth.ServerMetadata(**{**meta.__dict__, "issuer": "https://other.example.test"})
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, other_issuer, redirect_uri=REDIRECT, now=NOW)
    assert caught.value.code == "no_client"
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, client_source="app", now=NOW)
    assert caught.value.code == "no_client"
    with pytest.raises(ValueError):
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, client_source="cloud", now=NOW)
    with pytest.raises(OAuthError) as caught:
        app_oauth.authorization_url(AGENT, APP, meta, redirect_uri="http://localhost:47217/api/apps/oauth/callback", now=NOW)
    assert caught.value.code == "redirect_mismatch"


@pytest.mark.parametrize("listed, secret, expected", [
    ([], APP_SECRET, "client_secret_basic"),
    (["client_secret_post"], APP_SECRET, "client_secret_post"),
    (["client_secret_basic", "client_secret_post"], APP_SECRET, "client_secret_basic"),
    (["client_secret_post"], None, "none"),
])
def test_an_app_client_without_a_method_takes_one_the_server_lists(world, listed, secret, expected):
    world.as_doc["token_endpoint_auth_methods_supported"] = listed
    meta = _metadata(world)
    info = app_oauth.save_app_client(APP, client_id="slack-client", client_secret=secret)
    assert info.source == "app" and info.has_secret is bool(secret) and APP_SECRET not in repr(info)
    assert app_oauth.app_client(APP) == info
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, client_source="app", now=NOW)
    assert pending.auth_method == expected and pending.client_id == "slack-client"


def test_save_app_client_refuses_bad_shapes():
    for kwargs in ({"client_id": ""}, {"client_id": "has space"}, {"client_id": "x" * 513},
                   {"client_id": "ok", "client_secret": ""}, {"client_id": "ok", "client_secret": "a\x00b"},
                   {"client_id": "ok", "auth_method": "private_key_jwt"},
                   {"client_id": "ok", "auth_method": "client_secret_post"}):
        with pytest.raises(ValueError):
            app_oauth.save_app_client(APP, **kwargs)
    assert app_oauth.app_client(APP) is None


# ── 교환 ──────────────────────────────────────────────────────────────────


def _writes(fake_keyring) -> list:
    return [call for call in fake_keyring.calls if call[0] in ("set", "delete")]


def test_exchange_returns_the_tokens_for_the_caller_to_commit(world, fake_keyring):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, scopes=("read",), now=NOW)
    fake_keyring.calls.clear()
    result = app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    [post] = world.posts("/token")
    assert _form(post) == {"grant_type": "authorization_code", "code": "code-1", "redirect_uri": REDIRECT,
                           "code_verifier": pending.code_verifier, "resource": RS, "client_id": "client-dcr-1"}
    assert "authorization" not in post.headers
    assert _writes(fake_keyring) == [] and app_oauth.token_info(AGENT, APP) is None   # 키링에 쓰지 않았다
    expected = app_oauth.TokenInfo(issuer=ISSUER, token_type="Bearer", expires_at=NOW + 3600, scopes=("read",),
                                   has_refresh_token=True, client_source="dcr")
    assert (result.agent_id, result.app_id, result.FIELD, result.changed, result.info) == (
        AGENT, APP, app_secrets.FIELD_OAUTH_TOKENS, True, expected)
    assert ACCESS not in repr(result) and REFRESH not in repr(result)
    stored = json.loads(result.value)
    assert stored["access_token"] == ACCESS and stored["refresh_token"] == REFRESH
    assert stored["token_endpoint"] == ISSUER + "/token" and stored["revocation_endpoint"] == ISSUER + "/revoke"
    assert stored["expires_at"] == NOW + 3600 and stored["issuer"] == ISSUER and stored["client_source"] == "dcr"
    _commit(result)
    assert app_oauth.token_info(AGENT, APP) == expected and _stored_tokens() == stored
    assert app_oauth.access_token(AGENT, APP, now=NOW) == ACCESS


def test_an_expired_sign_in_is_refused_before_any_request(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW + app_oauth.STATE_TTL_SEC + 1)
    assert caught.value.code == "state_expired" and not world.posts("/token")


def test_the_iss_of_the_response_is_checked(world):
    world.as_doc["authorization_response_iss_parameter_supported"] = True
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    assert pending.iss_required
    for iss, code in (("https://evil.example.test", "issuer_mismatch"), (None, "iss_missing")):
        with pytest.raises(OAuthError) as caught:
            app_oauth.exchange(pending, code="code-1", iss=iss, http=world.client(), now=NOW)
        assert caught.value.code == code
    assert not world.posts("/token")
    _commit(app_oauth.exchange(pending, code="code-1", iss=ISSUER, http=world.client(), now=NOW))
    assert app_oauth.token_info(AGENT, APP) is not None


@pytest.mark.parametrize("code", ["", "has space", "x" * 4097, "tab\there"])
def test_a_malformed_code_is_refused(world, code):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code=code, http=world.client(), now=NOW)
    assert caught.value.code == "bad_request"


def test_a_client_that_changed_after_the_sign_in_started_is_refused(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json({"client_id": "client-dcr-2"}, 201)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, force=True, http=world.client(), now=NOW)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert caught.value.code == "client_changed" and not world.posts("/token")
    app_oauth.save_app_client(APP, client_id="slack-client", client_secret=APP_SECRET)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, client_source="app", now=NOW)
    _delete_all(app_secrets.APP_CLIENT)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert caught.value.code == "no_client"


def _pending(world):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    return app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)


@pytest.mark.parametrize("reply, code", [
    (_json({"error": "invalid_grant", "error_description": DESCRIPTION}, 400), "token_rejected"),
    (_json({"error": "temporarily_unavailable"}, 503), "network"),
    (httpx.ConnectError("refused"), "network"),
    (httpx.Response(200, content=b"<html>not json</html>"), "bad_response"),
    (_json({"token_type": "Bearer"}), "bad_response"),
    (_json(_token_body(token_type="mac")), "unsupported_token_type"),
    (httpx.Response(302, headers={"Location": "https://elsewhere.example.test/token"}), "bad_response"),
])
def test_token_endpoint_failures_map_to_codes_and_store_nothing(world, reply, code):
    pending = _pending(world)
    world.token_replies.append(reply)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert caught.value.code == code and not isinstance(caught.value, SignInNeeded)
    if code == "token_rejected":
        assert caught.value.error == "invalid_grant" and caught.value.status == 400
    assert DESCRIPTION not in str(caught.value) and DESCRIPTION not in repr(caught.value)
    assert app_oauth.token_info(AGENT, APP) is None
    assert not any("elsewhere" in url for url in world.urls())


UNKNOWN = app_oauth.UNKNOWN_ERROR
# 예전의 꼴 거름(소문자 · 숫자 · `._-` · 64 자까지)을 그대로 지나는 모양의 합성 비밀 — 그 거름이 비밀을 걸러 주지 않았다는 증거다.
LOWER_REFRESH = "canary-refresh-token-0123456789abcdef"
LOWER_CODE = "canary-authorization-code-0123456789"


def test_the_known_oauth_error_codes_are_a_closed_list():
    assert app_oauth._OAUTH_ERRORS == {
        "invalid_request", "unauthorized_client", "access_denied", "unsupported_response_type", "invalid_scope",
        "server_error", "temporarily_unavailable", "invalid_client", "invalid_grant", "unsupported_grant_type",
        "unsupported_token_type", "invalid_target", "invalid_redirect_uri", "invalid_client_metadata",
        "invalid_software_statement", "unapproved_software_statement"}
    assert UNKNOWN == "unknown_error" and UNKNOWN not in app_oauth._OAUTH_ERRORS


@pytest.mark.parametrize("value, expected", [
    ("invalid_grant", "invalid_grant"), ("invalid_client", "invalid_client"), ("invalid_target", "invalid_target"),
    ("temporarily_unavailable", "temporarily_unavailable"),
    ("Invalid_Grant", UNKNOWN), ("invalid_grant ", UNKNOWN), ("", UNKNOWN), ("custom_vendor_error", UNKNOWN),
    (LOWER_CODE, UNKNOWN), (123, UNKNOWN), (["invalid_grant"], UNKNOWN), ({"code": "invalid_grant"}, UNKNOWN), (True, UNKNOWN),
    (None, None),
], ids=["grant", "client", "target", "unavailable", "case", "space", "empty", "vendor", "token-shaped", "number", "list",
        "object", "bool", "null"])
def test_token_errors_keep_only_known_codes(world, value, expected):
    pending = _pending(world)
    world.token_replies.append(_json({"error": value, "error_description": DESCRIPTION}, 400))
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert caught.value.code == "token_rejected" and caught.value.error == expected
    assert DESCRIPTION not in repr(caught.value)


def test_a_provider_echoing_the_refresh_token_in_error_does_not_leak_it(world, caplog):
    # 리뷰의 재현 — 새로 고침 요청의 토큰을 `error` 에 되비추는 제공자. 예전에는 `caught.error == 보낸 새로 고침 토큰` 이었다.
    caplog.set_level(logging.DEBUG)
    world.token_replies.append(_json(_token_body(refresh=LOWER_REFRESH)))
    _sign_in(world)

    def echo(request):
        sent = _form(request)["refresh_token"]
        return _json({"error": sent, "error_description": "bad " + sent}, 400)
    world.routes[f"POST {ISSUER}/token"] = echo
    with pytest.raises(SignInNeeded) as caught:
        _refresh(force=True, http=world.client(), now=NOW + 10)
    error = caught.value
    assert _form(world.posts("/token")[-1])["refresh_token"] == LOWER_REFRESH   # 대조군: 보낸 것이 그 토큰이다
    assert (error.code, error.status, error.error) == ("refresh_rejected", 400, UNKNOWN)
    seen = [str(error), repr(error), repr(error.args), str(error.error), str(error.__cause__), str(error.__context__), caplog.text]
    assert not any(LOWER_REFRESH in text for text in seen)


@pytest.mark.parametrize("echoed", ["code", "code_verifier"])
def test_a_provider_echoing_the_sign_in_request_in_error_does_not_leak_it(world, echoed):
    pending = _pending(world)
    world.routes[f"POST {ISSUER}/token"] = lambda r: _json({"error": _form(r)[echoed]}, 400)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code=LOWER_CODE, http=world.client(), now=NOW)
    sent = LOWER_CODE if echoed == "code" else pending.code_verifier
    assert caught.value.error == UNKNOWN
    assert sent not in repr(caught.value) and sent not in str(caught.value) and sent not in repr(caught.value.args)


@pytest.mark.parametrize("body, expected", [({"error": "invalid_redirect_uri"}, "invalid_redirect_uri"),
                                            ({"error": "nabla-" + LOWER_CODE}, UNKNOWN),
                                            ({"error_description": DESCRIPTION}, None)], ids=["known", "other", "absent"])
def test_registration_errors_keep_only_known_codes(world, body, expected):
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json(body, 400)
    with pytest.raises(OAuthError) as caught:
        app_oauth.register(AGENT, APP, _metadata(world), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert (caught.value.code, caught.value.error) == ("registration_failed", expected)


@pytest.mark.parametrize("method", ["client_secret_basic", "client_secret_post", "none"])
def test_client_authentication_is_encoded_per_method(world, method):
    meta = _metadata(world)
    secret = None if method == "none" else APP_SECRET
    app_oauth.save_app_client(APP, client_id="slack:client+id/1", client_secret=secret, auth_method=method)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, client_source="app", now=NOW)
    app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    [post] = world.posts("/token")
    form = _form(post)
    if method == "client_secret_basic":
        expected = base64.b64encode(f"{urllib.parse.quote_plus('slack:client+id/1')}:{urllib.parse.quote_plus(APP_SECRET)}".encode())
        assert post.headers["authorization"] == "Basic " + expected.decode()
        assert "client_secret" not in form and "client_id" not in form
    elif method == "client_secret_post":
        assert form["client_id"] == "slack:client+id/1" and form["client_secret"] == APP_SECRET
        assert "authorization" not in post.headers
    else:
        assert form["client_id"] == "slack:client+id/1" and "client_secret" not in form
        assert "authorization" not in post.headers


def test_the_exchange_uses_the_explicit_data_root(world, tmp_path, fake_keyring):
    root = tmp_path / "data-root"
    _sign_in(world, root=root)
    rid = app_secrets.root_id(root)
    assert any(t.startswith(f"nabla:{rid}:{AGENT}:{APP}:") for t in fake_keyring.targets())
    assert app_oauth.token_info(AGENT, APP) is None and app_oauth.token_info(AGENT, APP, root=root) is not None
    assert (app_secrets.locks_dir(root) / f"secrets-{AGENT}.lock").is_file()
    assert not list(app_secrets.locks_dir(root).glob("oauth-*"))   # 잠금은 에이전트마다 하나다(PRD §6.2)


# ── 새로 고침 ──────────────────────────────────────────────────────────────


def test_refresh_does_not_call_the_server_while_the_token_is_fresh(world):
    _sign_in(world)
    result = _refresh(http=world.client(), now=NOW + 100)
    assert result.info.expires_at == NOW + 3600 and not result.changed and world.token_calls == 1
    assert json.loads(result.value) == _stored_tokens()   # 고칠 것이 없으면 키링의 것 그대로다


def test_refresh_stores_a_rotated_refresh_token(world):
    _sign_in(world)
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED, scope="read write")))
    info = _refresh(http=world.client(), now=NOW + 3590).info
    post = world.posts("/token")[-1]
    assert _form(post) == {"grant_type": "refresh_token", "refresh_token": REFRESH, "resource": RS, "client_id": "client-dcr-1"}
    stored = _stored_tokens()
    assert stored["access_token"] == NEW_ACCESS and stored["refresh_token"] == ROTATED
    assert info.expires_at == NOW + 3590 + 3600 and info.scopes == ("read", "write")


def test_refresh_without_rotation_keeps_the_old_refresh_token(world):
    _sign_in(world)
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=None)))
    _refresh(force=True, http=world.client(), now=NOW + 10)
    stored = _stored_tokens()
    assert stored["access_token"] == NEW_ACCESS and stored["refresh_token"] == REFRESH and stored["scope"] == "read"


@pytest.mark.parametrize("status", [400, 401])
def test_a_refused_refresh_means_sign_in_again(world, status):
    _sign_in(world)
    world.token_replies.append(_json({"error": "invalid_grant", "error_description": DESCRIPTION}, status))
    with pytest.raises(SignInNeeded) as caught:
        _refresh(force=True, http=world.client(), now=NOW + 10)
    assert caught.value.code == "refresh_rejected" and caught.value.error == "invalid_grant" and caught.value.status == status
    assert isinstance(caught.value, OAuthError) and DESCRIPTION not in str(caught.value)


@pytest.mark.parametrize("reply", [_json({}, 502), httpx.ConnectError("refused")])
def test_a_refresh_that_cannot_reach_the_server_leaves_the_tokens_alone(world, reply):
    _sign_in(world)
    before = app_secrets.get(AGENT, APP, app_secrets.FIELD_OAUTH_TOKENS)
    world.token_replies.append(reply)
    with pytest.raises(OAuthError) as caught:
        _refresh(force=True, http=world.client(), now=NOW + 10)
    assert caught.value.code == "network" and not isinstance(caught.value, SignInNeeded)
    assert app_secrets.get(AGENT, APP, app_secrets.FIELD_OAUTH_TOKENS) == before


def test_refresh_needs_a_sign_in_and_a_refresh_token(world):
    with pytest.raises(SignInNeeded) as caught:
        _refresh(http=world.client(), now=NOW)
    assert caught.value.code == "not_signed_in"
    world.token_replies.append(_json(_token_body(refresh=None)))
    _sign_in(world)
    with pytest.raises(SignInNeeded) as caught:
        _refresh(http=world.client(), now=NOW + 3590)
    assert caught.value.code == "no_refresh_token"


def test_refresh_detects_a_changed_client(world):
    _sign_in(world)
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json({"client_id": "client-dcr-2"}, 201)
    app_oauth.register(AGENT, APP, _metadata(world), redirect_uri=REDIRECT, force=True, http=world.client(), now=NOW)
    with pytest.raises(SignInNeeded) as caught:
        _refresh(force=True, http=world.client(), now=NOW + 10)
    assert caught.value.code == "client_changed" and world.token_calls == 1


ISSUER_B = "https://auth-b.example.test"
SECRET_A = "CanaryIssuerASecret0123456789"
SECRET_B = "CanaryIssuerBSecret0123456789"


def _at_issuer_b(meta):
    return dataclasses.replace(meta, issuer=ISSUER_B, authorization_endpoint=ISSUER_B + "/authorize",
                               token_endpoint=ISSUER_B + "/token", registration_endpoint=ISSUER_B + "/register",
                               revocation_endpoint=ISSUER_B + "/revoke")


def _carries(request: httpx.Request, secret: str) -> bool:
    """요청 하나가 `secret` 을 어떤 꼴로든 싣는가 — 본문(그대로 · 폼을 풀어서)과 머리(그대로 · Basic 을 풀어서)."""
    body = request.content.decode("utf-8", "replace")
    texts = [body, urllib.parse.unquote_plus(body)]
    for name, value in request.headers.items():
        texts.append(value)
        if name.lower() == "authorization" and value.startswith("Basic "):
            texts.append(urllib.parse.unquote_plus(base64.b64decode(value[6:]).decode("utf-8", "replace")))
    return any(secret in text for text in texts)


def _same_id_at_two_issuers(world, method):
    # 두 발급자가 같은 client id 를 낸다 — id 는 발급자 안에서만 고유하다(RFC 6749 §2.2).
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json(
        {"client_id": "same-client", "client_secret": SECRET_A, "token_endpoint_auth_method": method}, 201)
    world.routes[f"POST {ISSUER_B}/register"] = lambda r: _json(
        {"client_id": "same-client", "client_secret": SECRET_B, "token_endpoint_auth_method": method}, 201)


@pytest.mark.parametrize("method", ["client_secret_basic", "client_secret_post"])
def test_a_registration_at_another_issuer_with_the_same_client_id_never_gets_the_old_tokens(world, method):
    _same_id_at_two_issuers(world, method)
    meta, _pending = _sign_in(world)   # 발급자 A 에 등록 · 로그인 — 토큰 칸은 A 의 것이다
    [token_post] = world.posts("/token")
    assert _carries(token_post, SECRET_A)   # 대조군: A 의 secret 은 A 의 끝점으로 간다
    app_oauth.register(AGENT, APP, _at_issuer_b(meta), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    assert app_oauth.client_info(AGENT, APP).issuer == ISSUER_B and app_oauth.client_info(AGENT, APP).client_id == "same-client"
    before = len(world.requests)
    with pytest.raises(SignInNeeded) as caught:
        _refresh(force=True, http=world.client(), now=NOW + 10)
    assert caught.value.code == "client_changed"
    assert len(world.requests) == before   # 요청을 짓기 전에 거절 — A 의 토큰 끝점으로 아무것도 가지 않았다
    result = app_oauth.revoke(AGENT, APP, http=world.client())
    revokes = world.requests[before:]
    assert len(revokes) == 2 and all(str(r.url) == ISSUER + "/revoke" for r in revokes)
    assert not any(_carries(r, SECRET_B) or _carries(r, SECRET_A) for r in revokes)
    assert all(_form(r)["client_id"] == "same-client" and "authorization" not in r.headers for r in revokes)
    assert result.revoked   # A 의 끝점이 공개 client 로 받아 주었다(가짜 서버는 200)


def test_an_exchange_after_a_registration_at_another_issuer_is_refused_before_sending(world):
    _same_id_at_two_issuers(world, "client_secret_post")
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    app_oauth.register(AGENT, APP, _at_issuer_b(meta), redirect_uri=REDIRECT, http=world.client(), now=NOW)
    before = len(world.requests)
    with pytest.raises(OAuthError) as caught:
        app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert caught.value.code == "client_changed" and len(world.requests) == before


def test_refresh_only_goes_to_the_endpoint_that_issued_the_token(world):
    _sign_in(world)
    world.as_doc["token_endpoint"] = "https://other-auth.example.test/token"    # 카탈로그 · 메타데이터가 나중에 바뀌어도
    _refresh(force=True, http=world.client(), now=NOW + 10)
    assert world.urls("POST")[-1] == ISSUER + "/token"
    assert not any("other-auth" in url for url in world.urls())


def test_two_bridges_refreshing_one_token_make_one_call(world):
    _sign_in(world)
    world.token_delay = 0.3
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED)))
    results, errors = [], []

    def bridge():
        try:
            results.append(_refresh(http=world.client(), now=NOW + 3590))
        except Exception as exc:   # pragma: no cover - 시험이 실패를 보이게
            errors.append(exc)

    threads = [threading.Thread(target=bridge) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors and len(results) == 2
    assert world.token_calls == 2           # 교환 한 번 + 새로 고침 한 번 — 뒤의 다리는 잠금 안에서 다시 읽은 새 토큰을 쓴다
    assert sorted(r.changed for r in results) == [False, True]
    assert results[0].info.expires_at == results[1].info.expires_at == NOW + 3590 + 3600
    assert _stored_tokens()["refresh_token"] == ROTATED


def test_access_token_never_refreshes_and_says_when_a_refresh_is_needed(world):
    _sign_in(world)
    assert app_oauth.access_token(AGENT, APP, now=NOW + 60) == ACCESS
    with pytest.raises(app_oauth.RefreshNeeded) as caught:
        app_oauth.access_token(AGENT, APP, now=NOW + 3560)
    assert caught.value.code == "refresh_needed" and not isinstance(caught.value, SignInNeeded)
    assert world.token_calls == 1           # 교환 한 번뿐 — access_token 은 제공자를 부르지 않는다
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED)))
    _refresh(http=world.client(), now=NOW + 3560)
    assert app_oauth.access_token(AGENT, APP, now=NOW + 3560) == NEW_ACCESS and world.token_calls == 2
    with pytest.raises(SignInNeeded) as caught:
        app_oauth.access_token(OTHER_AGENT, APP, now=NOW)
    assert caught.value.code == "not_signed_in"
    world.token_replies.append(_json(_token_body(refresh=None)))
    _sign_in(world, agent=OTHER_AGENT)
    with pytest.raises(SignInNeeded) as caught:
        app_oauth.access_token(OTHER_AGENT, APP, now=NOW + 3590)
    assert caught.value.code == "no_refresh_token"


# ── 토큰의 수명(`expires_in`) — 0 · null · 잘못된 값은 바로 만료, 칸이 없으면 모름 ─────────────────────────


def _token_reply_with_lifetime(lifetime_json: str) -> httpx.Response:
    """`expires_in` 을 JSON 글 그대로 싣는 토큰 응답 — NaN · Infinity 처럼 직렬화기가 거절하는 값도 그대로 보낸다."""
    body = (f'{{"access_token":"{ACCESS}","token_type":"Bearer","refresh_token":"{REFRESH}",'
            f'"expires_in":{lifetime_json}}}')
    return httpx.Response(200, content=body.encode("utf-8"), headers={"Content-Type": "application/json"})


@pytest.mark.parametrize("lifetime_json", ["0", '"0"'], ids=["number", "string"])
def test_a_zero_lifetime_is_expired_at_once_not_forever(world, lifetime_json):
    # 리뷰의 재현 — 0 초짜리 성공 응답 뒤 하루가 지나도 새로 고침 요청이 0 건이었다(무기한으로 읽혔다).
    world.token_replies.append(_token_reply_with_lifetime(lifetime_json))
    _sign_in(world)
    assert app_oauth.token_info(AGENT, APP).expires_at == NOW
    with pytest.raises(app_oauth.RefreshNeeded):
        app_oauth.access_token(AGENT, APP, now=NOW + 86400)
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED, expires_in=0)))
    result = _refresh(http=world.client(), now=NOW + 86400)   # force 없이도 고친다
    assert result.changed and world.token_calls == 2
    assert result.info.expires_at == NOW + 86400   # 새로 고친 토큰의 0 도 바로 만료다
    with pytest.raises(app_oauth.RefreshNeeded):
        app_oauth.access_token(AGENT, APP, now=NOW + 86400)


@pytest.mark.parametrize("lifetime_json", ["null", "-1", '"-1"', '"abc"', '""', '"3600s"', '" 3600"', '"１２"', "true",
                                           "[3600]", '{"s": 1}', "NaN", "Infinity", "-0.5", '"1' + "0" * 32 + '"'],
                         ids=["null", "negative", "negative-string", "word", "empty", "suffix", "space", "fullwidth-digits",
                              "bool", "list", "object", "nan", "infinity", "negative-float", "too-many-digits"])
def test_an_invalid_lifetime_is_expired_at_once_unlike_a_missing_one(world, lifetime_json):
    # null 도 여기다 — RFC 6749 §5.1 은 값을 초 단위 숫자로 정하고 생략을 따로 다룬다(리뷰의 재현: null 이 생략으로 읽혀 1 년 뒤에도
    # access_token 이 그 토큰을 그대로 돌려줬다).
    world.token_replies.append(_token_reply_with_lifetime(lifetime_json))
    _sign_in(world)
    assert app_oauth.token_info(AGENT, APP).expires_at == NOW
    with pytest.raises(app_oauth.RefreshNeeded):
        app_oauth.access_token(AGENT, APP, now=NOW)
    with pytest.raises(app_oauth.RefreshNeeded):
        app_oauth.access_token(AGENT, APP, now=NOW + 365 * 86400)
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED)))
    assert _refresh(http=world.client(), now=NOW).changed and world.token_calls == 2


def test_a_missing_lifetime_stays_unknown(world):
    body = {key: value for key, value in _token_body().items() if key != "expires_in"}
    assert "expires_in" not in body and body["access_token"] == ACCESS
    world.token_replies.append(_json(body))
    _sign_in(world)
    assert app_oauth.token_info(AGENT, APP).expires_at is None
    assert app_oauth.access_token(AGENT, APP, now=NOW + 365 * 86400) == ACCESS
    assert not _refresh(http=world.client(), now=NOW + 86400).changed and world.token_calls == 1


@pytest.mark.parametrize("lifetime, expires_at", [("null", NOW + 3590), ("absent", None)], ids=["null", "absent"])
def test_a_refresh_reply_tells_an_explicit_null_lifetime_from_a_missing_one(world, lifetime, expires_at):
    # 새로 고침 응답에서도 같다 — 리뷰의 재현은 교환 · 새로 고침 양쪽에서 명시한 null 을 생략으로 읽었다.
    _sign_in(world)
    body = _token_body(access=NEW_ACCESS, refresh=ROTATED, expires_in=None)   # 직렬화하면 "expires_in": null
    if lifetime == "absent":
        del body["expires_in"]
    world.token_replies.append(_json(body))
    result = _refresh(http=world.client(), now=NOW + 3590)   # 남은 10 초 — force 없이 고친다
    assert result.changed and world.token_calls == 2
    assert result.info.expires_at == expires_at and app_oauth.token_info(AGENT, APP).expires_at == expires_at
    a_year_later = NOW + 365 * 86400
    if expires_at is None:   # 칸이 없으면 수명을 모른다 — 1 년 뒤에도 그대로 쓴다
        assert app_oauth.access_token(AGENT, APP, now=a_year_later) == NEW_ACCESS
    else:                    # 명시한 null 은 잘못 준 값 — 바로 만료다
        with pytest.raises(app_oauth.RefreshNeeded):
            app_oauth.access_token(AGENT, APP, now=a_year_later)


@pytest.mark.parametrize("lifetime_json, lifetime", [("3600", 3600), ('"3600"', 3600), ("3600.7", 3600),
                                                     ("1000000000000", 10 * 365 * 24 * 3600),
                                                     ('"999999999999"', 10 * 365 * 24 * 3600)],
                         ids=["number", "string", "float", "huge", "huge-string"])
def test_a_valid_lifetime_is_read_as_seconds_up_to_ten_years(world, lifetime_json, lifetime):
    world.token_replies.append(_token_reply_with_lifetime(lifetime_json))
    _sign_in(world)
    assert app_oauth.token_info(AGENT, APP).expires_at == NOW + lifetime


# ── 확정의 경계 — 교환 · 새로 고침은 키링에 쓰지 않고, 확정은 잠금 안에서 세대를 대조한다(PRD §6.2 · §7) ─────────────


class _Connection:
    """백엔드 바탕의 연결 기록 대신 — (record_id, 세대, 연결됨) 하나. 실제 `commit_secret` · `close` 는 `app_connections` 의 것이고
    여기서는 그 둘이 이 모듈의 잠금 · 결과로 지을 수 있다는 것만 잰다(같은 잠금 안에서 대조하고 쓴다 · 세대를 올리고 지운다)."""

    def __init__(self, agent=AGENT, app=APP):
        self.agent, self.app = agent, app
        self.record_id, self.generation, self.connected = "rec-1", 1, True

    def started(self):
        return self.record_id, self.generation

    def commit_secret(self, result, started):
        with app_secrets.lock(self.agent):
            if (self.record_id, self.generation) != started or not self.connected:
                return False   # 시작한 뒤 끊겼다 — 받은 토큰을 쓰지 않는다
            app_secrets.put(result.agent_id, result.app_id, result.FIELD, result.value)
            return True

    def close(self):
        with app_secrets.lock(self.agent):
            self.generation += 1
            self.connected = False
            app_secrets.delete_all(self.agent, self.app)


def _token_targets(fake_keyring) -> list:
    return [t for t in fake_keyring.targets() if f":{AGENT}:{APP}:oauth_tokens" in t]


def test_exchange_and_refresh_never_write_the_keyring(world, fake_keyring):
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    fake_keyring.calls.clear()
    first = app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert _writes(fake_keyring) == [] and _token_targets(fake_keyring) == []
    _commit(first)
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED)))
    fake_keyring.calls.clear()
    with app_secrets.lock(AGENT):
        second = app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
    assert _writes(fake_keyring) == [] and second.changed
    assert _stored_tokens()["access_token"] == ACCESS   # 확정 전에는 키링이 그대로다
    assert json.loads(second.value)["access_token"] == NEW_ACCESS and json.loads(second.value)["refresh_token"] == ROTATED


def test_refresh_outside_the_lock_is_refused_without_a_request(world):
    _sign_in(world)
    with pytest.raises(app_secrets.LockNotHeld):
        app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
    with app_secrets.lock(OTHER_AGENT):   # 다른 에이전트의 잠금으로는 안 된다
        with pytest.raises(app_secrets.LockNotHeld):
            app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
    assert world.token_calls == 1   # 교환 한 번뿐


@pytest.mark.parametrize("step", ["exchange", "refresh"])
def test_a_delete_all_right_before_the_token_response_is_not_undone(world, fake_keyring, step):
    # 리뷰의 재현 그대로 — 토큰 응답을 돌려주기 직전에 delete_all. 예전에는 두 함수 모두 지운 토큰 칸을 다시 만들었다.
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    if step == "refresh":
        _commit(app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW))

    def token(request):
        assert _delete_all() >= 1   # 잠금을 잡고(새로 고침이면 같은 스레드가 쥔 잠금에 다시 들어가) 칸을 모두 지운다
        return _json(_token_body(access=NEW_ACCESS, refresh=ROTATED))
    world.routes[f"POST {ISSUER}/token"] = token
    if step == "exchange":
        result = app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    else:
        with app_secrets.lock(AGENT):
            result = app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
    assert result.changed and json.loads(result.value)["access_token"] == NEW_ACCESS
    assert _token_targets(fake_keyring) == [] and app_oauth.token_info(AGENT, APP) is None


def test_a_disconnect_before_the_token_response_makes_the_commit_drop_the_tokens(world, fake_keyring):
    connection = _Connection()
    meta = _metadata(world)
    app_oauth.register(AGENT, APP, meta, redirect_uri=REDIRECT, http=world.client(), now=NOW)
    pending = app_oauth.authorization_url(AGENT, APP, meta, redirect_uri=REDIRECT, now=NOW)
    started = connection.started()   # 로그인을 시작할 때 쥔 (record_id, 세대) — 승인 라우트가 state 에 묶는다

    def token(request):
        connection.close()   # 토큰 응답 직전의 Disconnect — 잠금을 잡고 세대를 올리고 키링을 지운다
        return _json(_token_body())
    world.routes[f"POST {ISSUER}/token"] = token
    result = app_oauth.exchange(pending, code="code-1", http=world.client(), now=NOW)
    assert connection.commit_secret(result, started) is False
    assert _token_targets(fake_keyring) == [] and app_oauth.token_info(AGENT, APP) is None


def test_a_disconnect_during_a_refresh_waits_for_the_lock_and_removes_the_tokens(world, fake_keyring):
    connection = _Connection()
    _sign_in(world)
    started = connection.started()
    closer = threading.Thread(target=connection.close)

    def token(request):
        closer.start()   # 토큰 응답 직전 — 끊기가 다른 스레드(다른 프로세스와 같은 꼴)에서 잠금을 기다린다
        time.sleep(0.2)
        return _json(_token_body(access=NEW_ACCESS, refresh=ROTATED))
    world.routes[f"POST {ISSUER}/token"] = token
    with app_secrets.lock(AGENT):
        result = app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
        assert closer.is_alive() and connection.connected   # 끊기는 잠금 밖에서 기다리는 중이다
        assert connection.commit_secret(result, started) is True
    closer.join(30)
    assert not closer.is_alive() and not connection.connected and connection.generation == 2
    assert _token_targets(fake_keyring) == []   # 끊기가 확정 뒤에 잠금을 얻어 지웠다


def test_a_disconnect_before_a_refresh_stops_it_before_the_provider(world):
    connection = _Connection()
    _sign_in(world)
    started = connection.started()
    connection.close()
    with app_secrets.lock(AGENT):
        assert (connection.record_id, connection.generation) != started   # 다리는 여기서 제공자를 부르지 않고 멈춘다
        with pytest.raises(SignInNeeded) as caught:
            app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 10)
    assert caught.value.code == "not_signed_in" and world.token_calls == 1


# ── 철회 ──────────────────────────────────────────────────────────────────


def test_revoke_sends_the_refresh_token_then_the_access_token(world):
    app_oauth.save_app_client(APP, client_id="slack-client", client_secret=APP_SECRET)
    _sign_in(world, source=app_oauth.SOURCE_APP)
    result = app_oauth.revoke(AGENT, APP, http=world.client())
    assert result == app_oauth.Revocation(True, None)
    first, second = world.posts("/revoke")
    assert _form(first) == {"token": REFRESH, "token_type_hint": "refresh_token"}
    assert _form(second) == {"token": ACCESS, "token_type_hint": "access_token"}
    assert first.headers["authorization"].startswith("Basic ") and second.headers["authorization"].startswith("Basic ")
    assert app_secrets.has(AGENT, APP, app_secrets.FIELD_OAUTH_TOKENS)     # 키링 항목은 지우지 않는다


def test_prepared_revocation_uses_only_old_tokens_after_keyring_cleanup(world):
    _sign_in(world)
    with app_secrets.lock(AGENT):
        operation = app_oauth.prepare_revoke(AGENT, APP, http=world.client())
        app_secrets.delete_all(AGENT, APP)
        app_secrets.put(AGENT, APP, app_secrets.FIELD_BEARER, "FixtureNewerCredential")
    assert not world.posts("/revoke")
    assert not any(value in repr(operation) for value in CANARIES)
    assert operation() == app_oauth.Revocation(True, None)
    first, second = world.posts("/revoke")
    assert _form(first)["token"] == REFRESH
    assert _form(second)["token"] == ACCESS
    assert app_secrets.get(AGENT, APP, app_secrets.FIELD_BEARER) == "FixtureNewerCredential"


def test_revoke_without_a_client_falls_back_to_the_public_client_id(world):
    app_oauth.save_app_client(APP, client_id="slack-client", client_secret=APP_SECRET)
    _sign_in(world, source=app_oauth.SOURCE_APP)
    _delete_all(app_secrets.APP_CLIENT)
    assert app_oauth.revoke(AGENT, APP, http=world.client()).revoked
    assert all(_form(p)["client_id"] == "slack-client" and "authorization" not in p.headers for p in world.posts("/revoke"))


def test_revoke_without_an_endpoint_is_unsupported(world):
    del world.as_doc["revocation_endpoint"]
    _sign_in(world)
    assert app_oauth.revoke(AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "unsupported")
    assert not world.posts("/revoke")


def test_revoke_reports_network_and_rejection_but_tries_both_tokens(world):
    _sign_in(world)
    calls = []

    def down(request):
        calls.append(request)
        raise httpx.ConnectError("refused", request=request)
    world.routes[f"POST {ISSUER}/revoke"] = down
    assert app_oauth.revoke(AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "network")
    assert len(calls) == 2
    world.routes[f"POST {ISSUER}/revoke"] = lambda r: _json({"error": "unsupported_token_type"}, 400)
    assert app_oauth.revoke(AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "rejected", status=400)
    assert app_secrets.has(AGENT, APP, app_secrets.FIELD_OAUTH_TOKENS)


def test_revoke_without_tokens_tells_a_key_from_nothing(world):
    assert app_oauth.revoke(AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "nothing_stored")
    with app_secrets.lock(AGENT):
        app_secrets.put(AGENT, APP, app_secrets.FIELD_BEARER, "CanaryPastedFixture0123")
    assert app_oauth.revoke(AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "key")
    _delete_all()
    with app_secrets.lock(AGENT):
        app_secrets.put(AGENT, "wiki", app_secrets.header_field("Authorization"), "CanaryHeader0123")
    assert app_oauth.revoke(AGENT, "wiki", http=world.client()) == app_oauth.Revocation(False, "key")
    assert not world.requests


def test_revoke_refuses_bad_ids_and_stays_quiet_otherwise(world):
    with pytest.raises(ValueError):
        app_oauth.revoke("..\\evil", APP, http=world.client())
    with pytest.raises(ValueError):
        app_oauth.revoke(AGENT, "a:b", http=world.client())


# ── 에이전트마다 · 새지 않음 ─────────────────────────────────────────────────


def test_one_agents_tokens_are_invisible_to_another(world):
    _sign_in(world)
    assert app_oauth.token_info(OTHER_AGENT, APP) is None
    assert app_oauth.client_info(OTHER_AGENT, APP) is None
    assert app_oauth.revoke(OTHER_AGENT, APP, http=world.client()) == app_oauth.Revocation(False, "nothing_stored")
    with pytest.raises(SignInNeeded):
        _refresh(OTHER_AGENT, force=True, http=world.client(), now=NOW)


def test_secrets_never_reach_exceptions_reprs_or_logs(world, caplog):
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []
    world.routes[f"POST {ISSUER}/register"] = lambda r: _json({"client_id": "client-dcr-2", "client_secret": DCR_SECRET}, 201)
    meta, pending = _sign_in(world)
    seen += [repr(meta), repr(pending), repr(app_oauth.token_info(AGENT, APP)), repr(app_oauth.client_info(AGENT, APP))]
    world.token_replies.append(_json(_token_body(access=NEW_ACCESS, refresh=ROTATED)))
    with app_secrets.lock(AGENT):
        seen.append(repr(app_oauth.refresh(AGENT, APP, force=True, http=world.client(), now=NOW + 5)))   # 확정하지 않은 결과
    app_oauth.save_app_client("slack", client_id="slack-client", client_secret=APP_SECRET)
    seen.append(repr(app_oauth.app_client("slack")))
    failures = [
        _json({"error": "invalid_grant", "error_description": DESCRIPTION + ACCESS}, 400),
        _json({"error": "server_error", "error_description": DESCRIPTION}, 500),
        httpx.ConnectError(f"refused {REFRESH}"),
        httpx.Response(200, content=(DESCRIPTION + REFRESH).encode()),
    ]
    for reply in failures:
        world.token_replies.append(reply)
        try:
            _refresh(force=True, http=world.client(), now=NOW + 10)
        except OAuthError as exc:
            seen += [str(exc), repr(exc), repr(exc.args), str(exc.error), str(exc.__cause__), str(exc.__context__)]
    for bad in ({"client_id": APP_SECRET + " x"}, {"client_id": "ok", "client_secret": APP_SECRET + "\x00"}):
        try:
            app_oauth.save_app_client("slack", **bad)
        except ValueError as exc:
            seen.append(str(exc))
    world.routes[f"POST {ISSUER}/revoke"] = lambda r: _json({"error": "x", "error_description": DESCRIPTION}, 400)
    seen.append(repr(app_oauth.revoke(AGENT, APP, http=world.client())))
    text = "\n".join(seen) + "\n" + caplog.text
    for canary in CANARIES:
        assert canary not in text, canary
    assert len(seen) > 20


# ── 리디렉트 주소 ──────────────────────────────────────────────────────────


def test_redirect_uri_builds_only_loopback_callbacks():
    assert app_oauth.redirect_uri(8000) == "http://127.0.0.1:8000/api/apps/oauth/callback"
    assert app_oauth.redirect_uri(65535, "::1") == "http://[::1]:65535/api/apps/oauth/callback"
    for port in (0, 65536, True, "8000", None):
        with pytest.raises(ValueError):
            app_oauth.redirect_uri(port)
    for host in ("localhost", "0.0.0.0", "192.168.0.2"):
        with pytest.raises(ValueError):
            app_oauth.redirect_uri(8000, host)


@pytest.mark.parametrize("uri", [
    "https://127.0.0.1:8000/api/apps/oauth/callback",
    "HTTP://127.0.0.1:8000/api/apps/oauth/callback",
    "http://localhost:8000/api/apps/oauth/callback",
    "http://127.0.0.2:8000/api/apps/oauth/callback",
    "http://127.0.0.1/api/apps/oauth/callback",
    "http://127.0.0.1:08000/api/apps/oauth/callback",
    "http://127.0.0.1:8000/api/apps/oauth/callback/",
    "http://127.0.0.1:8000/api/apps/oauth/callback?x=1",
    "http://127.0.0.1:8000/api/apps/oauth/callback#x",
    "http://user@127.0.0.1:8000/api/apps/oauth/callback",
    "http://127.0.0.1:99999/api/apps/oauth/callback",
    "http://127.0.0.1:8000/other",
    None,
])
def test_check_redirect_uri_takes_only_the_exact_loopback_form(uri):
    with pytest.raises(OAuthError) as caught:
        app_oauth.check_redirect_uri(uri)
    assert caught.value.code == "redirect_mismatch"


def test_check_redirect_uri_accepts_the_exact_forms():
    for uri in (app_oauth.redirect_uri(47217), app_oauth.redirect_uri(1, "::1")):
        assert app_oauth.check_redirect_uri(uri) == uri


# ── 계약 — PRD §7 의 MK2 함수 계약. 백엔드 바탕(연결 · 철회) · 요청과 로그인(승인 · 콜백) · 다리(새로 고침)가 이 꼴로 부른다 ───────────

_P, _K = "POSITIONAL_OR_KEYWORD", "KEYWORD_ONLY"
_NO = "<required>"
_CONTRACT = {
    "redirect_uri": [("port", _P, _NO), ("host", _P, "127.0.0.1")],
    "check_redirect_uri": [("uri", _P, _NO)],
    "discover": [("server_url", _P, _NO), ("resource", _K, None), ("resource_metadata_url", _K, None), ("http", _K, None)],
    "register": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("metadata", _P, _NO), ("redirect_uri", _K, _NO),
                 ("force", _K, False), ("root", _K, None), ("http", _K, None), ("now", _K, None)],
    "save_app_client": [("app_id", _P, _NO), ("client_id", _K, _NO), ("client_secret", _K, None), ("auth_method", _K, None),
                        ("root", _K, None)],
    "client_info": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("root", _K, None)],
    "app_client": [("app_id", _P, _NO), ("root", _K, None)],
    "authorization_url": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("metadata", _P, _NO), ("redirect_uri", _K, _NO),
                          ("scopes", _K, ()), ("client_source", _K, "dcr"), ("send_resource", _K, True),
                          ("extra_params", _K, None), ("root", _K, None), ("now", _K, None)],
    "exchange": [("pending", _P, _NO), ("code", _K, _NO), ("iss", _K, None), ("root", _K, None), ("http", _K, None),
                 ("now", _K, None)],
    "token_info": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("root", _K, None)],
    "refresh": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("force", _K, False), ("min_valid", _K, 60.0), ("root", _K, None),
                ("http", _K, None), ("now", _K, None)],
    "access_token": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("min_valid", _K, 60.0), ("root", _K, None),
                     ("now", _K, None)],
    "revoke": [("agent_id", _P, _NO), ("app_id", _P, _NO), ("root", _K, None), ("http", _K, None)],
}
_VALUE_OBJECTS = {
    "ServerMetadata": ("resource", "issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint",
                       "revocation_endpoint", "scopes_supported", "token_endpoint_auth_methods", "iss_parameter_supported"),
    "ClientInfo": ("client_id", "source", "auth_method", "issuer", "redirect_uris", "has_secret"),
    "PendingAuthorization": ("agent_id", "app_id", "url", "state", "code_verifier", "redirect_uri", "resource", "issuer",
                             "token_endpoint", "revocation_endpoint", "client_id", "client_source", "auth_method", "scopes",
                             "iss_required", "created_at", "expires_at"),
    "TokenInfo": ("issuer", "token_type", "expires_at", "scopes", "has_refresh_token", "client_source"),
    "TokenResult": ("agent_id", "app_id", "info", "changed", "value"),
    "Revocation": ("revoked", "reason", "status"),
}
_RETURNS = {"exchange": "TokenResult", "refresh": "TokenResult", "access_token": "str", "revoke": "Revocation",
            "token_info": "Optional[TokenInfo]", "discover": "ServerMetadata", "register": "ClientInfo",
            "authorization_url": "PendingAuthorization"}


@pytest.mark.parametrize("name", sorted(_CONTRACT))
def test_the_function_contract_is_locked(name):
    import inspect

    signature = inspect.signature(getattr(app_oauth, name))
    got = [(p.name, p.kind.name, _NO if p.default is inspect.Parameter.empty else p.default)
           for p in signature.parameters.values()]
    assert got == _CONTRACT[name]
    if name in _RETURNS:   # 교환 · 새로 고침은 토큰을 돌려줄 뿐이다(PRD §7)
        assert signature.return_annotation == _RETURNS[name]


def test_the_value_objects_and_shared_names_are_locked():
    for name, expected in _VALUE_OBJECTS.items():
        cls = getattr(app_oauth, name)
        assert tuple(f.name for f in dataclasses.fields(cls)) == expected, name
        assert cls.__dataclass_params__.frozen, name
    assert app_oauth.CALLBACK_PATH == "/api/apps/oauth/callback" and app_oauth.STATE_TTL_SEC == 600
    assert app_oauth.AUTH_METHODS == ("none", "client_secret_basic", "client_secret_post")
    assert (app_oauth.SOURCE_DCR, app_oauth.SOURCE_APP) == ("dcr", "app")
    assert issubclass(SignInNeeded, OAuthError)
    assert issubclass(app_oauth.RefreshNeeded, OAuthError) and not issubclass(app_oauth.RefreshNeeded, SignInNeeded)
    assert app_oauth.TokenResult.FIELD == app_secrets.FIELD_OAUTH_TOKENS
    assert [f.name for f in dataclasses.fields(app_oauth.TokenResult) if not f.repr] == ["value"]
    assert [f.name for f in dataclasses.fields(app_oauth.PendingAuthorization) if not f.repr] == ["code_verifier"]
    error = OAuthError("network", "Could not reach the sign-in server", status=503, error="temporarily_unavailable")
    assert (error.code, error.status, error.error, str(error)) == ("network", 503, "temporarily_unavailable",
                                                                    "Could not reach the sign-in server")
