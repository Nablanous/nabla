"""FastAPI ASGI application for the self-hostable Nabla Connect Relay Server."""

from __future__ import annotations

import asyncio
import hmac
import html
import json
import logging
import os
import shutil
import sqlite3
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from importlib import util
from typing import Any, Callable

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend.connect_hooks import HOOK_VERSION
from backend.connect_protocol import (
    AUTH_POLL_RATE_LIMIT_PER_MIN,
    AUTH_REFRESH_RATE_LIMIT_PER_MIN,
    AUTH_START_RATE_LIMIT_PER_MIN,
    CLIENT_WS_RATE_LIMIT_PER_MIN,
    CLOCK_SKEW_S,
    ENGINE_DEVICE_HEADER,
    GUEST_VERSION,
    HOST_WS_RATE_LIMIT_PER_MIN,
    JTI_REPLAY_TTL_S,
    MAX_GLOBAL_UNAUTH_WS,
    MAX_UNAUTH_HOST_WS,
    MINT_RATE_LIMIT_PER_MIN,
    PC_HOME_BIND_PREFIX,
    PROTOCOL_VERSION,
    TUNNEL_IDLE_TIMEOUT_S,
    ClientMintProofError,
    DpopVerificationError,
    ProtocolError,
    b64url_decode,
    b64url_encode,
    build_device_registration_payload,
    canonical_json,
    engine_account_claim,
    engine_mcp_issuer,
    validate_direct_endpoint_url,
    verify_client_mint_proof,
    verify_device_registration,
    verify_dpop_proof,
    verify_host_hello,
    verify_pc_home_bind_request,
)
from backend.connect_relay.auth import (
    GO_COOKIE_NAME,
    OAUTH_COOKIE_NAME,
    PENDING_LOGIN_TTL_S,
    AuthError,
    RelayAuthService,
    VerifiedAccount,
)
from backend.connect_relay.broker import (
    FrameTooLargeError,
    HostOfflineError,
    MintTimeoutError,
    RelayBroker,
    SessionLimitError,
)
from backend.connect_relay.config import RelayConfig
from backend.connect_relay.engine_mcp import install_engine_mcp
from backend.connect_relay.guests import PAGE_STYLE, install_guests, style_source
from backend.connect_relay.hooks import install_hooks
from backend.connect_relay.reports import install_reports, reports_kept
from backend.connect_relay.selection import install_selection, table_kept
from backend.connect_relay.store import (
    DeviceLimitExceededError,
    DeviceOwnershipConflictError,
    DeviceRemovedError,
    RelayStore,
)

_ALLOWED_PLATFORMS = frozenset({"windows", "darwin", "linux"})
_MAX_CONTROL_JSON_BYTES = 65_536
_HOST_HELLO_TIMEOUT_S = 10.0
#: 디스크에 이보다 적게 남으면 `/healthz` 가 503 이다(2026-12-27 에 다른 서버의 디스크가 차서 로그인이 한 시간 끊겼는데 건강 확인은 200 이었다)
STORE_ROOM = 64 * 1024 * 1024

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_CALLBACK_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


# ── Request Models ────────────────────────────────────────────────────────────


class AuthStartRequest(BaseModel):
    code_challenge: str
    code_challenge_method: str = "S256"
    device_name: str = ""


class AuthPollRequest(BaseModel):
    login_id: str
    poll_token: str
    code_verifier: str


class AuthRefreshRequest(BaseModel):
    refresh_token: str


class SharedSecretRequest(BaseModel):
    secret: str
    account_id: str | None = None


class DeviceRegisterRequest(BaseModel):
    device_id: str
    public_key_ed25519: str
    name: str
    platform: str
    engine_environment_id: str | None = None
    engine_signing_public_key: str | None = None
    direct_endpoints: list[str] = Field(default_factory=list)
    protocol_version: int = PROTOCOL_VERSION
    timestamp: int
    nonce: str
    signature: str
    rejoin: bool | None = None  # A person at this computer asked for it just now (D828). Apps before 0.5.0 do not say.


class MintRequest(BaseModel):
    client_device_id: str
    client_label: str = ""
    client_enc_pub: str
    client_mint_proof: str
    requested_role: str = "client"


class PcHomeDiscoverRequest(BaseModel):
    proof_type: str
    proof_token: str
    mcp_issuer: str


class PcHomeBindRequest(BaseModel):
    proof_type: str
    proof_token: str
    mcp_issuer: str
    mcp_public: str
    person: str
    tenant: str
    offer_id: str
    issued: int
    nonce: str
    signature: str


# ── Runtime Container ─────────────────────────────────────────────────────────


def _record_host_seen(store: RelayStore, device_id: str, now: int) -> None:
    try:
        store.touch_device_seen(device_id, now=now)
    except sqlite3.Error:
        # 시각 기록 실패로 등록이나 전송 중인 터널을 끊지 않는다.
        logging.getLogger(__name__).warning("Could not persist host presence")


@dataclass
class RelayRuntime:
    config: RelayConfig
    store: RelayStore
    auth: RelayAuthService
    broker: RelayBroker

    @classmethod
    def build(
        cls,
        config: RelayConfig,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> RelayRuntime:
        store = RelayStore(config.db_path)
        auth = RelayAuthService(config, http_transport=http_transport)

        broker = RelayBroker(on_heartbeat=partial(_record_host_seen, store))
        return cls(config=config, store=store, auth=auth, broker=broker)

    def close(self) -> None:
        self.store.close()


# ── Helpers ───────────────────────────────────────────────────────────────────


def _extract_bearer(header_value: str | None) -> str:
    if not header_value:
        raise AuthError(401, "missing_authorization")
    parts = header_value.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthError(401, "invalid_authorization")
    return parts[1].strip()


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _ws_candidate_urls(public_url: str, path: str) -> tuple[str, str]:
    http_url = f"{public_url.rstrip('/')}{path}"
    if http_url.startswith("https://"):
        ws_url = "wss://" + http_url[len("https://") :]
    elif http_url.startswith("http://"):
        ws_url = "ws://" + http_url[len("http://") :]
    else:
        ws_url = http_url
    return http_url, ws_url


def _render_callback_html(*, ok: bool, message: str) -> str:
    title = "Nabla Connect Sign-In Complete" if ok else "Nabla Connect Sign-In Failed"
    heading = "Sign-in complete" if ok else "Sign-in could not be completed"
    accent = "#16a34a" if ok else "#dc2626"
    escaped_msg = html.escape(message, quote=True)
    return (
        "<!doctype html>"
        "<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{title}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#0f1115;color:#e5e7eb;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:24px;}"
        ".card{max-width:440px;width:100%;background:#181b22;border:1px solid #2a2f3a;"
        "border-radius:12px;padding:28px;box-sizing:border-box;}"
        f"h1{{margin:0 0 12px;font-size:20px;color:{accent};}}"
        "p{margin:0;line-height:1.5;font-size:14px;color:#cbd5e1;}"
        "</style></head><body><main class=\"card\">"
        f"<h1>{heading}</h1><p>{escaped_msg}</p>"
        "</main></body></html>"
    )


_GO_STYLE = PAGE_STYLE + """
.name{padding:.6rem 1rem;margin:0 0 1rem;border:1px solid #8886;border-radius:.6rem;color:inherit;font-size:1rem;overflow-wrap:anywhere}
.name small{display:block;color:#777}
.warn{color:inherit}
"""
# The way back from Google is part of the form's trip, so the form may go to other sites.
_GO_SECURITY_HEADERS = {
    **_CALLBACK_SECURITY_HEADERS,
    "Content-Security-Policy": (f"default-src 'none'; style-src {style_source(_GO_STYLE)}; "
                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self' https: http:"),
}


def _render_go_html(device_name: str, *, google: bool) -> str:
    """The page a sign-in link opens. Whoever made the link also chose the name, so it stands apart from our words."""
    name = " ".join("".join(ch for ch in device_name if ch.isprintable()).split())[:60] or "Unknown computer"
    return (
        "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>Sign in to Nabla</title><style>{_GO_STYLE}</style>"
        "<main><h1>Sign in to Nabla</h1>"
        f"<p class=\"name\"><small>Computer</small>{html.escape(name, quote=True)}</p>"
        f"<form method=\"post\"><button class=\"go\">Continue{' with Google' if google else ''}</button></form>"
        "<p class=\"warn\">Did someone send you this link? Close this page. Signing in would give them your account.</p>"
        "</main></html>"
    )


def _raise_http_auth_error(exc: AuthError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


async def _hung_up(request: Request) -> None:
    """Return when the requester closes the connection. The body is already read, so nothing else can arrive."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


# ── App Factory ───────────────────────────────────────────────────────────────


def create_relay_app(
    config: RelayConfig | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    insights_clock: Callable[[], float] = time.time,
) -> FastAPI:
    """Create the Nabla Connect Relay FastAPI ASGI app.

    When ``config`` is None (module-level ``app`` for ``uvicorn``), filesystem
    state is initialized lazily during ASGI lifespan startup so importing this
    module has zero side effects.
    """
    eager_runtime = RelayRuntime.build(config, http_transport=http_transport) if config is not None else None

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if application.state.relay is None:
            application.state.relay = RelayRuntime.build(
                RelayConfig.from_env(),
                http_transport=http_transport,
            )
        try:
            cfg = application.state.relay.config
            async with table_kept(cfg), reports_kept(application, cfg, insights_clock):
                yield
        finally:
            rt: RelayRuntime | None = application.state.relay
            if rt is not None:
                rt.close()

    app = FastAPI(title="Nabla Connect Relay", version="1.0.0", lifespan=lifespan)
    app.state.relay = eager_runtime
    unauth_ws_lock = asyncio.Lock()
    unauth_ws_count = 0
    unauth_host_ws_count = 0

    def get_runtime() -> RelayRuntime:
        rt: RelayRuntime | None = app.state.relay
        if rt is None:
            rt = RelayRuntime.build(RelayConfig.from_env(), http_transport=http_transport)
            app.state.relay = rt
        return rt

    async def require_account(request: Request, *, check_entitlement: bool = True) -> VerifiedAccount:
        rt = get_runtime()
        try:
            token = _extract_bearer(request.headers.get("authorization"))
            return await rt.auth.verify_bearer_token(token, check_entitlement=check_entitlement)
        except AuthError as exc:
            _raise_http_auth_error(exc)
            raise AssertionError("unreachable")

    # ── Public Discovery & Health ─────────────────────────────────────────────

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        rt = get_runtime()
        ok = shutil.disk_usage(rt.config.db_path.parent).free >= STORE_ROOM      # 디스크가 차면 등록도 로그인도 안 된다 - 살아 있다고 답하지 않는다
        return JSONResponse(status_code=200 if ok else 503, content={
            "ok": ok,
            "service": "nabla-connect-relay",
            "auth_mode": rt.config.auth_mode,
            "protocol": PROTOCOL_VERSION,
        })

    @app.get("/.well-known/nabla-connect.json")
    async def well_known() -> JSONResponse:
        rt = get_runtime()
        return JSONResponse(
            content=rt.auth.keyring.jwks_document(rt.config.public_url),
            headers={"Cache-Control": "public, max-age=300"},
        )

    install_selection(app, get_runtime)
    install_reports(app, require_account)
    if util.find_spec("backend.connect_relay.insights_admin") is not None:
        from backend.connect_relay.insights_admin import install_admin

        install_admin(app, require_account)

    # ── Auth Endpoints ────────────────────────────────────────────────────────

    install_engine_mcp(app, get_runtime)
    install_guests(app, get_runtime, require_account)
    install_hooks(app, get_runtime)

    @app.post("/v1/auth/start")
    async def auth_start(body: AuthStartRequest, request: Request) -> JSONResponse:
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"auth_start:{ip}", limit=AUTH_START_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            result = rt.auth.start_pkce_login(
                code_challenge=body.code_challenge,
                code_challenge_method=body.code_challenge_method,
                device_name=body.device_name,
            )
        except AuthError as exc:
            _raise_http_auth_error(exc)
        return JSONResponse(content=result, headers=_NO_STORE_HEADERS)

    def go_refused(message: str, status_code: int) -> HTMLResponse:
        return HTMLResponse(_render_callback_html(ok=False, message=message), status_code=status_code, headers=_CALLBACK_SECURITY_HEADERS)

    @app.get("/v1/auth/go")
    async def auth_go(request: Request, s: str | None = None):
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"auth_go:{ip}", limit=AUTH_START_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        if not s or not s.strip():
            return go_refused("Missing sign-in session token.", 400)
        try:
            device_name, go_cookie = rt.auth.ask_before_sign_in(s.strip())
        except AuthError as exc:
            return go_refused("This sign-in link has expired or was already used.", exc.status_code)
        response = HTMLResponse(_render_go_html(device_name, google=rt.config.auth_mode == "supabase"), headers=_GO_SECURITY_HEADERS)
        response.set_cookie(
            key=GO_COOKIE_NAME,
            value=go_cookie,
            max_age=int(PENDING_LOGIN_TTL_S),
            path="/v1/auth/go",
            httponly=True,
            samesite="strict",  # A page of another site cannot press the button
            secure=rt.config.public_url.startswith("https://"),
        )
        return response

    @app.post("/v1/auth/go")
    async def auth_go_on(request: Request, s: str | None = None):
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"auth_go_on:{ip}", limit=AUTH_START_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            target_url, cookie_val = rt.auth.prepare_oauth_go_redirect((s or "").strip(), request.cookies.get(GO_COOKIE_NAME))
        except AuthError as exc:
            return go_refused("This sign-in could not continue. Start it again in Nabla.", exc.status_code)
        response = RedirectResponse(
            url=target_url,
            status_code=303,
            headers={**_NO_STORE_HEADERS, "Referrer-Policy": "no-referrer"},
        )
        response.set_cookie(
            key=OAUTH_COOKIE_NAME,
            value=cookie_val,
            max_age=int(PENDING_LOGIN_TTL_S),
            path="/v1/auth/callback",
            httponly=True,
            samesite="lax",
            secure=rt.config.public_url.startswith("https://"),
        )
        return response

    @app.get("/v1/auth/callback")
    async def auth_callback(
        request: Request,
        state: str | None = None,
        code: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        rt = get_runtime()
        oauth_cookie = request.cookies.get(OAUTH_COOKIE_NAME)
        ok, message = rt.auth.handle_oauth_callback(
            state=state,
            oauth_cookie=oauth_cookie,
            code=code,
            error=error,
        )
        response = HTMLResponse(
            content=_render_callback_html(ok=ok, message=message),
            status_code=200 if ok else 400,
            headers=_CALLBACK_SECURITY_HEADERS,
        )
        response.delete_cookie(
            key=OAUTH_COOKIE_NAME,
            path="/v1/auth/callback",
            httponly=True,
            samesite="lax",
            secure=rt.config.public_url.startswith("https://"),
        )
        return response

    @app.post("/v1/auth/poll")
    async def auth_poll(body: AuthPollRequest, request: Request) -> JSONResponse:
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"auth_poll:{ip}", limit=AUTH_POLL_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            status_code, payload = await rt.auth.poll_pkce_login(
                login_id=body.login_id,
                poll_token=body.poll_token,
                code_verifier=body.code_verifier,
            )
        except AuthError as exc:
            _raise_http_auth_error(exc)
        return JSONResponse(content=payload, status_code=status_code, headers=_NO_STORE_HEADERS)

    @app.post("/v1/auth/refresh")
    async def auth_refresh(body: AuthRefreshRequest, request: Request) -> JSONResponse:
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"auth_refresh:{ip}", limit=AUTH_REFRESH_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            payload = await rt.auth.refresh_tokens(refresh_token=body.refresh_token)
        except AuthError as exc:
            _raise_http_auth_error(exc)
        return JSONResponse(content=payload, headers=_NO_STORE_HEADERS)

    @app.post("/v1/auth/shared-secret")
    async def auth_shared_secret(body: SharedSecretRequest, request: Request) -> JSONResponse:
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"shared_secret:{ip}", limit=AUTH_START_RATE_LIMIT_PER_MIN):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            payload = rt.auth.login_shared_secret(secret=body.secret, account_id=body.account_id)
        except AuthError as exc:
            _raise_http_auth_error(exc)
        return JSONResponse(content=payload, headers=_NO_STORE_HEADERS)

    @app.get("/v1/auth/me")
    async def auth_me(request: Request) -> JSONResponse:
        account = await require_account(request, check_entitlement=False)
        profile = account.profile()
        if ENGINE_DEVICE_HEADER in request.headers:
            rt = get_runtime()
            device_id = request.headers[ENGINE_DEVICE_HEADER]
            if not rt.auth.rate_limiter.allow(f"engine_identity:{account.user_id}", limit=12):
                raise HTTPException(429, "rate_limited")
            device = await asyncio.to_thread(rt.store.get_device, device_id)
            if not device or device.owner_user_id != account.user_id:
                raise HTTPException(403, "engine_account_unverified")
            try:
                acct_key, acct_email = await rt.auth.engine_account_identity(account)
                await asyncio.to_thread(
                    rt.store.set_device_engine_account,
                    device_id,
                    account.user_id,
                    acct_key,
                    acct_email,
                )
                profile["engine_account"] = engine_account_claim(device_id, acct_key, acct_email)
                profile["engine_account_proof"] = rt.auth.keyring.sign_engine_account_proof(
                    issuer=rt.config.public_url,
                    device_id=device_id,
                    engine_account=profile["engine_account"],
                )
            except AuthError as exc:
                _raise_http_auth_error(exc)
        return JSONResponse(
            content={
                **profile,
                "entitlement_ok": account.entitlement_ok,
            },
            headers=_NO_STORE_HEADERS,
        )

    # ── Device Registry & Mint Endpoints ──────────────────────────────────────

    @app.post("/v1/devices/register")
    async def register_device(body: DeviceRegisterRequest, request: Request) -> dict[str, Any]:
        rt = get_runtime()
        account = await require_account(request, check_entitlement=True)

        if body.protocol_version != PROTOCOL_VERSION:
            raise HTTPException(status_code=400, detail="unsupported_protocol_version")
        name = body.name.strip()
        if not name or len(name) > 120:
            raise HTTPException(status_code=400, detail="invalid_device_name")
        platform = body.platform.strip().lower()
        if platform not in _ALLOWED_PLATFORMS:
            raise HTTPException(status_code=400, detail="invalid_platform")
        nonce = body.nonce.strip()
        if not nonce or len(nonce) > 128 or any(ch.isspace() or ord(ch) < 32 for ch in nonce):
            raise HTTPException(status_code=400, detail="invalid_registration_nonce")
        if len(body.direct_endpoints) > 16:
            raise HTTPException(status_code=400, detail="too_many_direct_endpoints")

        normalized_endpoints: list[str] = []
        for ep in body.direct_endpoints:
            ok, norm_or_err = validate_direct_endpoint_url(ep, allow_loopback=False)
            if not ok:
                raise HTTPException(status_code=400, detail=f"invalid_direct_endpoint:{norm_or_err}")
            if norm_or_err not in normalized_endpoints:
                normalized_endpoints.append(norm_or_err)

        engine_env_id = body.engine_environment_id.strip() if body.engine_environment_id else None
        engine_sig_pub = body.engine_signing_public_key.strip() if body.engine_signing_public_key else None
        if engine_sig_pub is not None and len(engine_sig_pub) > 1024:
            raise HTTPException(status_code=400, detail="invalid_engine_signing_public_key")

        sig_ok = verify_device_registration(
            body.public_key_ed25519,
            body.signature,
            device_id=body.device_id,
            owner_user_id=account.user_id,
            timestamp=body.timestamp,
            nonce=nonce,
            name=name,
            platform=platform,
            engine_environment_id=engine_env_id,
            engine_signing_public_key=engine_sig_pub,
            direct_endpoints=normalized_endpoints,
        )
        if not sig_ok:
            raise HTTPException(status_code=401, detail="invalid_device_signature")

        reg_jti = f"reg:{body.device_id}:{nonce}"
        reg_exp = int(body.timestamp) + CLOCK_SKEW_S + 60
        if not await asyncio.to_thread(rt.store.check_and_record_jti, reg_jti, reg_exp):
            raise HTTPException(status_code=401, detail="registration_replay")

        reg_payload = build_device_registration_payload(
            device_id=body.device_id,
            owner_user_id=account.user_id,
            timestamp=body.timestamp,
            nonce=nonce,
            name=name,
            platform=platform,
            engine_environment_id=engine_env_id,
            engine_signing_public_key=engine_sig_pub,
            direct_endpoints=normalized_endpoints,
        )
        reg_payload_json = canonical_json(reg_payload)

        reg_acct_key: str | None = None
        reg_acct_email: str | None = None
        if rt.config.auth_mode == "supabase":
            try:
                reg_acct_key, reg_acct_email = await rt.auth.engine_account_identity(account)
            except AuthError:
                pass  # 기기 등록 자체는 유지하고 PC Home 검색 인덱스만 보류한다.

        try:
            record = await asyncio.to_thread(
                rt.store.upsert_device,
                device_id=body.device_id,
                owner_user_id=account.user_id,
                public_key_ed25519=body.public_key_ed25519,
                name=name,
                platform=platform,
                engine_environment_id=engine_env_id,
                engine_signing_public_key=engine_sig_pub,
                direct_endpoints=normalized_endpoints,
                registration_payload_json=reg_payload_json,
                registration_signature=body.signature,
                engine_account_key=reg_acct_key,
                owner_email=reg_acct_email,
                protocol_version=body.protocol_version,
                rejoin=body.rejoin,
            )
        except DeviceOwnershipConflictError as exc:
            raise HTTPException(status_code=409, detail="device_ownership_conflict") from exc
        except DeviceRemovedError as exc:
            raise HTTPException(status_code=403, detail="device_removed") from exc
        except DeviceLimitExceededError as exc:
            raise HTTPException(status_code=400, detail="device_limit_exceeded") from exc

        return record.to_public_dict(online=rt.broker.is_online(record.device_id))

    @app.post("/v1/devices/pc-home/discover")
    async def pc_home_discover(body: PcHomeDiscoverRequest, request: Request) -> JSONResponse:
        """Discover a user's registered Connect PCs using a fresh browser Google/Supabase proof (D756)."""
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"pc_home_discover_ip:{ip}", limit=30):
            raise HTTPException(status_code=429, detail="rate_limited")
        mcp_issuer = body.mcp_issuer.strip().rstrip("/")
        if mcp_issuer not in rt.config.trusted_mcp_issuers:
            raise HTTPException(status_code=403, detail="untrusted_mcp_issuer")
        try:
            acct_key, acct_email = await rt.auth.verify_pc_home_user_proof(
                proof_type=body.proof_type,
                proof_token=body.proof_token,
            )
        except AuthError as exc:
            _raise_http_auth_error(exc)
        if not rt.auth.rate_limiter.allow(f"pc_home_discover:{acct_key}", limit=12):
            raise HTTPException(status_code=429, detail="rate_limited")
        devices = await asyncio.to_thread(rt.store.list_devices_by_engine_account, acct_key, acct_email)
        rows = [
            {
                "device_id": d.device_id,
                "name": d.name,
                "platform": d.platform,
                "online": bool(rt.broker.is_online(d.device_id)),
                "last_seen_at": d.last_seen_at,
            }
            for d in devices
        ]
        rows.sort(key=lambda item: (not item["online"], -int(item["last_seen_at"]), item["device_id"]))
        return JSONResponse(content={"devices": rows}, headers=_NO_STORE_HEADERS)

    @app.post("/v1/devices/{device_id}/pc-home/bind")
    async def pc_home_bind(device_id: str, body: PcHomeBindRequest, request: Request) -> JSONResponse:
        """Relay a verified browser-consented PC Home bind from a trusted MCP gateway to the owner's PC (D756)."""
        rt = get_runtime()
        ip = _client_ip(request)
        if not rt.auth.rate_limiter.allow(f"pc_home_bind_ip:{ip}", limit=18):
            raise HTTPException(status_code=429, detail="rate_limited")
        mcp_issuer = body.mcp_issuer.strip().rstrip("/")
        if mcp_issuer not in rt.config.trusted_mcp_issuers:
            raise HTTPException(status_code=403, detail="untrusted_mcp_issuer")
        pinned_keys = rt.config.trusted_mcp_keys_map.get(mcp_issuer)
        if not pinned_keys:
            raise HTTPException(status_code=403, detail="mcp_key_not_configured")
        matched_pub = next(
            (k for k in pinned_keys if hmac.compare_digest(body.mcp_public.encode("utf-8"), k.encode("utf-8"))),
            None,
        )
        if matched_pub is None:
            raise HTTPException(status_code=403, detail="mcp_key_mismatch")
        try:
            acct_key, acct_email = await rt.auth.verify_pc_home_user_proof(
                proof_type=body.proof_type,
                proof_token=body.proof_token,
            )
        except AuthError as exc:
            _raise_http_auth_error(exc)
        if not rt.auth.rate_limiter.allow(f"pc_home_bind:{acct_key}", limit=6):
            raise HTTPException(status_code=429, detail="rate_limited")

        device = await asyncio.to_thread(rt.store.get_device, device_id)
        if (
            device is None
            or not device.engine_account_key
            or not device.owner_email
            or device.engine_account_key != acct_key
            or device.owner_email != acct_email
        ):
            raise HTTPException(status_code=404, detail="device_not_found")

        if not verify_pc_home_bind_request(
            matched_pub,
            body.signature,
            mcp_issuer=mcp_issuer,
            device_id=device.device_id,
            person=body.person,
            tenant=body.tenant,
            offer_id=body.offer_id,
            issued=body.issued,
            nonce=body.nonce,
        ):
            raise HTTPException(status_code=401, detail="invalid_bind_signature")

        nonce_jti = f"pc-home-bind-nonce:{device.device_id}:{body.nonce}"
        if not await asyncio.to_thread(rt.store.check_and_record_jti, nonce_jti, int(body.issued) + 60):
            raise HTTPException(status_code=401, detail="bind_replay")

        try:
            issuer = engine_mcp_issuer(rt.config.public_url, device.device_id)
            claim = engine_account_claim(device.device_id, acct_key, acct_email)
            bind_jwt = rt.auth.keyring.sign_pc_home_bind_proof(
                issuer=rt.config.public_url,
                device_id=device.device_id,
                mcp_issuer=mcp_issuer,
                mcp_public=matched_pub,
                person=body.person,
                tenant=body.tenant,
                offer_id=body.offer_id,
                engine_account=claim,
                ttl_s=60,
            )
        except (ValueError, ProtocolError) as exc:
            raise HTTPException(status_code=400, detail="invalid_bind_request") from exc

        wire_body = json.dumps(
            {
                "device_id": device.device_id,
                "issued": int(body.issued),
                "mcp_issuer": mcp_issuer,
                "nonce": body.nonce,
                "offer_id": body.offer_id,
                "person": body.person,
                "signature": body.signature,
                "tenant": body.tenant,
            },
            separators=(",", ":"),
        ).encode("utf-8")

        try:
            reply = await rt.broker.request_engine_mcp(
                device_id=device.device_id,
                owner=device.owner_user_id,
                issuer=issuer,
                operation="rpc",
                headers={"authorization": PC_HOME_BIND_PREFIX + bind_jwt},
                body=b64url_encode(wire_body),
            )
        except HostOfflineError as exc:
            raise HTTPException(status_code=503, detail="host_offline") from exc
        except SessionLimitError as exc:
            raise HTTPException(status_code=429, detail="engine_busy") from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="engine_timeout") from exc

        status = reply.get("status")
        if status == 504:
            raise HTTPException(status_code=504, detail="engine_timeout")
        if type(status) is not int or not (200 <= status < 300 or 400 <= status < 500):
            raise HTTPException(status_code=502, detail="invalid_host_response")
        try:
            parsed = json.loads(reply.get("body") or b"{}")
            if not isinstance(parsed, dict):
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=502, detail="invalid_host_response") from exc

        await asyncio.to_thread(
            rt.store.record_audit,
            "pc_home_bind_ok" if 200 <= status < 300 else "pc_home_bind_refused",
            owner_user_id=device.owner_user_id,
            device_id=device.device_id,
            detail={"mcp_issuer": mcp_issuer, "status": status},
        )
        return JSONResponse(status_code=status, content=parsed, headers=_NO_STORE_HEADERS)

    @app.get("/v1/devices")
    async def list_devices(request: Request) -> dict[str, Any]:
        rt = get_runtime()
        account = await require_account(request, check_entitlement=True)
        devices = await asyncio.to_thread(rt.store.list_devices, account.user_id)
        return {
            "devices": [d.to_public_dict(online=rt.broker.is_online(d.device_id)) for d in devices],
        }

    @app.delete("/v1/devices/{device_id}")
    async def delete_device(device_id: str, request: Request, may_return: bool = False) -> dict[str, Any]:
        """`may_return` is what a computer says when it leaves the account itself, as it does when its person signs out."""
        rt = get_runtime()
        account = await require_account(request, check_entitlement=True)
        deleted, removed_at = await asyncio.to_thread(
            rt.store.remove_device, device_id, account.user_id, stay_away=not may_return
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="device_not_found")
        await rt.broker.disconnect_device(device_id, reason="device_deleted")
        if removed_at is not None:
            rt.broker.notify_device_removed(account.user_id, device_id, removed_at)
        return {
            "deleted": True,
            "device_id": device_id,
            **({"removed_at": removed_at} if removed_at is not None else {}),
        }

    @app.post("/v1/devices/{device_id}/mint")
    async def mint_credential(device_id: str, body: MintRequest, request: Request) -> JSONResponse:
        rt = get_runtime()
        account = await require_account(request, check_entitlement=True)

        device = await asyncio.to_thread(rt.store.get_device_for_owner, device_id, account.user_id)
        if device is None:
            raise HTTPException(status_code=404, detail="device_not_found")

        if not rt.auth.rate_limiter.allow(
            f"mint:{account.user_id}:{device_id}",
            limit=MINT_RATE_LIMIT_PER_MIN,
        ):
            raise HTTPException(status_code=429, detail="rate_limited")

        dpop_header = request.headers.get("dpop") or ""
        expected_url = f"{rt.config.public_url}/v1/devices/{device_id}/mint"
        try:
            dpop_claims = verify_dpop_proof(
                dpop_header,
                "POST",
                expected_url,
                expected_access_token=account.raw_token,
            )
        except DpopVerificationError as exc:
            raise HTTPException(status_code=401, detail=f"invalid_dpop:{exc.code}") from exc

        if not await asyncio.to_thread(
            rt.store.check_and_record_jti,
            f"dpop:{dpop_claims.jti}",
            int(dpop_claims.iat) + JTI_REPLAY_TTL_S,
        ):
            raise HTTPException(status_code=401, detail="dpop_replay")

        if body.requested_role not in ("client", "peer"):
            raise HTTPException(status_code=400, detail="invalid_requested_role")
        if not body.client_device_id.strip():
            raise HTTPException(status_code=400, detail="invalid_client_device_id")
        try:
            if len(b64url_decode(body.client_enc_pub)) != 32:
                raise HTTPException(status_code=400, detail="invalid_client_enc_pub")
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail="invalid_client_enc_pub") from exc

        try:
            client_proof = verify_client_mint_proof(
                body.client_mint_proof,
                expected_host_device_id=device.device_id,
                expected_client_jwk=dpop_claims.jwk,
                expected_client_jkt=dpop_claims.jkt,
            )
        except ClientMintProofError as exc:
            raise HTTPException(status_code=401, detail=f"invalid_client_mint_proof:{exc.code}") from exc
        canonical_client_label = body.client_label.strip()[:120]
        if (
            client_proof.client_enc_pub != body.client_enc_pub
            or client_proof.requested_role != body.requested_role
            or client_proof.client_label != canonical_client_label
        ):
            raise HTTPException(status_code=400, detail="client_mint_proof_mismatch")
        if not await asyncio.to_thread(
            rt.store.check_and_record_jti,
            f"cmint:{client_proof.jti}",
            int(client_proof.exp) + CLOCK_SKEW_S + 60,
        ):
            raise HTTPException(status_code=401, detail="client_mint_proof_replay")

        assertion_jwt = rt.auth.keyring.sign_mint_assertion(
            issuer=rt.config.public_url,
            owner_sub=account.user_id,
            host_device_id=device.device_id,
            client_device_id=body.client_device_id.strip()[:128],
            client_jkt=dpop_claims.jkt,
            client_jwk=dpop_claims.jwk,
            client_label=body.client_label.strip()[:120],
            client_enc_pub=body.client_enc_pub,
            client_mint_proof=body.client_mint_proof,
            requested_role=body.requested_role,
            ttl_s=60,
        )

        mint = asyncio.create_task(
            rt.broker.request_mint(
                host_device_id=device.device_id,
                owner_user_id=account.user_id,
                mint_assertion_jwt=assertion_jwt,
            )
        )
        hung_up = asyncio.create_task(_hung_up(request))
        try:
            await asyncio.wait({mint, hung_up}, return_when=asyncio.FIRST_COMPLETED)
            if not mint.done():
                raise HTTPException(status_code=499, detail="client_closed_request")
            host_reply = mint.result()
        except HostOfflineError as exc:
            raise HTTPException(status_code=503, detail="host_offline") from exc
        except MintTimeoutError as exc:
            raise HTTPException(status_code=504, detail="mint_timeout") from exc
        finally:
            mint.cancel()
            hung_up.cancel()

        status_val = host_reply.get("status")
        if status_val == "minted":
            required = ("host_ephemeral_pub", "nonce", "ciphertext", "aad_jti", "host_signature")
            if not all(isinstance(host_reply.get(k), str) and host_reply[k] for k in required):
                raise HTTPException(status_code=502, detail="invalid_host_response")
            await asyncio.to_thread(
                rt.store.record_audit,
                "mint_ok",
                owner_user_id=account.user_id,
                device_id=device.device_id,
                detail={"client_jkt": dpop_claims.jkt, "role": body.requested_role},
            )
            return JSONResponse(
                status_code=200,
                content={
                    "status": "minted",
                    "host_ephemeral_pub": host_reply["host_ephemeral_pub"],
                    "nonce": host_reply["nonce"],
                    "ciphertext": host_reply["ciphertext"],
                    "aad_jti": host_reply["aad_jti"],
                    "host_signature": host_reply["host_signature"],
                },
                headers=_NO_STORE_HEADERS,
            )

        if status_val == "approval_required":
            await asyncio.to_thread(
                rt.store.record_audit,
                "mint_pending",
                owner_user_id=account.user_id,
                device_id=device.device_id,
                detail={"client_jkt": dpop_claims.jkt, "role": body.requested_role},
            )
            return JSONResponse(
                status_code=202,
                content={
                    "status": "approval_required",
                    "approval_id": host_reply.get("approval_id"),
                    "verification_code": host_reply.get("verification_code"),
                    "expires_at": host_reply.get("expires_at"),
                },
                headers=_NO_STORE_HEADERS,
            )

        if status_val == "approval_denied":
            await asyncio.to_thread(
                rt.store.record_audit,
                "mint_denied",
                owner_user_id=account.user_id,
                device_id=device.device_id,
                detail={"client_jkt": dpop_claims.jkt, "role": body.requested_role},
            )
            return JSONResponse(
                status_code=403,
                content={"status": "approval_denied", "detail": "approval_denied"},
                headers=_NO_STORE_HEADERS,
            )

        raise HTTPException(status_code=502, detail="invalid_host_response")

    # ── WebSocket Tunnel Endpoints ────────────────────────────────────────────

    @app.websocket("/v1/tunnel/host")
    async def tunnel_host(websocket: WebSocket) -> None:
        nonlocal unauth_ws_count, unauth_host_ws_count
        rt = get_runtime()
        ip = websocket.client.host if (websocket.client and websocket.client.host) else "unknown"
        if not rt.auth.rate_limiter.allow(f"host_ws:{ip}", limit=HOST_WS_RATE_LIMIT_PER_MIN):
            await websocket.close(code=4429, reason="rate_limited")
            return
        async with unauth_ws_lock:
            if unauth_host_ws_count >= MAX_UNAUTH_HOST_WS or unauth_ws_count >= MAX_GLOBAL_UNAUTH_WS:
                await websocket.close(code=4429, reason="too_many_unauth_handshakes")
                return
            unauth_host_ws_count += 1
            unauth_ws_count += 1

        slot_held = True
        try:
            await websocket.accept()

            nonce = b64url_encode(os.urandom(32))
            await websocket.send_json(
                {
                    "type": "hello_challenge",
                    "nonce": nonce,
                    "server_time": int(time.time()),
                }
            )

            try:
                raw_hello = await asyncio.wait_for(websocket.receive_text(), timeout=_HOST_HELLO_TIMEOUT_S)
            except (asyncio.TimeoutError, WebSocketDisconnect):
                try:
                    await websocket.close(code=4408, reason="hello_timeout")
                except Exception:  # noqa: BLE001
                    pass
                return

            if len(raw_hello.encode("utf-8")) > _MAX_CONTROL_JSON_BYTES:
                await websocket.close(code=1009, reason="hello_too_large")
                return
            try:
                hello = json.loads(raw_hello)
            except json.JSONDecodeError:
                await websocket.close(code=4400, reason="invalid_hello_json")
                return
            if not isinstance(hello, dict) or hello.get("type") != "hello_auth":
                await websocket.close(code=4400, reason="expected_hello_auth")
                return

            device_id = str(hello.get("device_id") or "")
            access_token = str(hello.get("access_token") or "")
            signature = str(hello.get("signature") or "")

            try:
                account = await rt.auth.verify_bearer_token(access_token, check_entitlement=True)
            except AuthError as exc:
                await websocket.close(code=4401 if exc.status_code == 401 else 4403, reason=exc.code)
                return

            device = await asyncio.to_thread(rt.store.get_device_for_owner, device_id, account.user_id)
            if device is None:
                await websocket.close(code=4404, reason="device_not_found")
                return

            if not verify_host_hello(device.public_key_ed25519, signature, device_id=device.device_id, nonce=nonce):
                await websocket.close(code=4401, reason="invalid_host_signature")
                return
            if rt.config.auth_mode == "supabase" and (not device.engine_account_key or not device.owner_email):
                try:
                    ws_acct_key, ws_acct_email = await rt.auth.engine_account_identity(account)
                    await asyncio.to_thread(
                        rt.store.set_device_engine_account,
                        device.device_id,
                        account.user_id,
                        ws_acct_key,
                        ws_acct_email,
                    )
                except AuthError:
                    pass
        finally:
            if slot_held:
                async with unauth_ws_lock:
                    unauth_host_ws_count = max(0, unauth_host_ws_count - 1)
                    unauth_ws_count = max(0, unauth_ws_count - 1)
                slot_held = False

        issuer = None
        if hello.get("engine_mcp") is not None:
            try:
                expected = engine_mcp_issuer(rt.config.public_url, device.device_id)
                if hello["engine_mcp"] == expected:
                    issuer = expected
            except ValueError:
                pass  # MCP만 비활성화하고 인증된 기기 간 터널은 유지한다.
        guests = hello.get("guest") == GUEST_VERSION
        hooks = hello.get("hooks") == HOOK_VERSION
        try:
            conn = await rt.broker.register_host(
                engine_issuer=issuer,
                guests=guests,
                hooks=hooks,
                device_id=device.device_id,
                owner_user_id=account.user_id,
                websocket=websocket,
                ready=False,
            )
        except SessionLimitError:
            await websocket.close(code=4429, reason="relay_ws_limit_exceeded")
            return

        try:
            # 교체 중 이전 소켓을 닫는 동안에도 더 새 연결이 들어올 수 있다.
            if not rt.broker.is_current_host(conn):
                return
            await asyncio.to_thread(_record_host_seen, rt.store, device.device_id, conn.last_seen_at)
            if not rt.broker.is_current_host(conn):
                return
            removed = await asyncio.to_thread(rt.store.list_removed_device_notices, account.user_id)
            if not rt.broker.is_current_host(conn):
                return
            await conn.greet(
                {
                    "type": "hello_ok",
                    **({"engine_mcp": issuer} if issuer else {}),
                    **({"engine_mcp_error": "issuer_mismatch"} if "engine_mcp" in hello and not issuer else {}),
                    **({"guest": GUEST_VERSION} if guests else {}),
                    **({"hooks": HOOK_VERSION} if hooks else {}),
                    "device_id": device.device_id,
                    "server_time": int(time.time()),
                    "removed": removed,
                }
            )
            while True:
                try:
                    event = await asyncio.wait_for(websocket.receive(), timeout=TUNNEL_IDLE_TIMEOUT_S)
                except asyncio.TimeoutError:
                    await conn.close(code=1001, reason="idle_timeout")
                    break
                msg_type = event.get("type")
                if msg_type == "websocket.disconnect":
                    break
                if event.get("bytes") is not None:
                    try:
                        await rt.broker.handle_host_binary(conn, event["bytes"])
                    except FrameTooLargeError:
                        await conn.close(code=1009, reason="frame_too_large")
                        break
                elif event.get("text") is not None:
                    text = event["text"]
                    if len(text.encode("utf-8")) > _MAX_CONTROL_JSON_BYTES:
                        await conn.close(code=1009, reason="control_frame_too_large")
                        break
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        await rt.broker.handle_host_json(conn, parsed)
        except WebSocketDisconnect:
            pass
        finally:
            await rt.broker.unregister_host(device.device_id, conn)

    @app.websocket("/v1/tunnel/client/{device_id}")
    async def tunnel_client(websocket: WebSocket, device_id: str) -> None:
        nonlocal unauth_ws_count
        rt = get_runtime()
        ip = websocket.client.host if (websocket.client and websocket.client.host) else "unknown"
        if not rt.auth.rate_limiter.allow(f"client_ws:{ip}", limit=CLIENT_WS_RATE_LIMIT_PER_MIN):
            await websocket.close(code=4429, reason="rate_limited")
            return
        async with unauth_ws_lock:
            if unauth_ws_count >= MAX_GLOBAL_UNAUTH_WS:
                await websocket.close(code=4429, reason="too_many_unauth_handshakes")
                return
            unauth_ws_count += 1

        slot_held = True
        try:
            try:
                token = _extract_bearer(websocket.headers.get("authorization"))
                account = await rt.auth.verify_bearer_token(token, check_entitlement=True)
            except AuthError as exc:
                await websocket.close(code=4401 if exc.status_code == 401 else 4403, reason=exc.code)
                return

            dpop_header = websocket.headers.get("dpop") or ""
            http_htu, ws_htu = _ws_candidate_urls(rt.config.public_url, f"/v1/tunnel/client/{device_id}")
            dpop_claims = None
            last_err: DpopVerificationError | None = None
            for candidate_url in (ws_htu, http_htu):
                try:
                    dpop_claims = verify_dpop_proof(
                        dpop_header,
                        "GET",
                        candidate_url,
                        expected_access_token=account.raw_token,
                    )
                    break
                except DpopVerificationError as exc:
                    last_err = exc
                    if exc.code != "url_mismatch":
                        break
            if dpop_claims is None:
                reason = f"invalid_dpop:{last_err.code}" if last_err else "invalid_dpop"
                await websocket.close(code=4401, reason=reason)
                return

            if not await asyncio.to_thread(
                rt.store.check_and_record_jti,
                f"dpop:{dpop_claims.jti}",
                int(dpop_claims.iat) + JTI_REPLAY_TTL_S,
            ):
                await websocket.close(code=4401, reason="dpop_replay")
                return

            device = await asyncio.to_thread(rt.store.get_device_for_owner, device_id, account.user_id)
            if device is None:
                await websocket.close(code=4404, reason="device_not_found")
                return
        finally:
            if slot_held:
                async with unauth_ws_lock:
                    unauth_ws_count = max(0, unauth_ws_count - 1)
                slot_held = False

        await websocket.accept()
        try:
            session = await rt.broker.open_client_session(
                host_device_id=device.device_id,
                owner_user_id=account.user_id,
                client_jkt=dpop_claims.jkt,
                websocket=websocket,
            )
        except HostOfflineError:
            await websocket.close(code=4503, reason="host_offline")
            return
        except SessionLimitError:
            await websocket.close(code=4429, reason="session_limit_exceeded")
            return

        try:
            await asyncio.to_thread(
                rt.store.record_audit,
                "tunnel_open",
                owner_user_id=account.user_id,
                device_id=device.device_id,
                detail={"client_jkt": dpop_claims.jkt},
            )
            while True:
                quiet_until = session.last_activity_at + TUNNEL_IDLE_TIMEOUT_S
                try:
                    event = await asyncio.wait_for(websocket.receive(), timeout=quiet_until - time.monotonic())
                except asyncio.TimeoutError:
                    if session.last_activity_at + TUNNEL_IDLE_TIMEOUT_S > quiet_until:
                        continue  # An answer keeps coming, and the computer that reads it has nothing to send.
                    await session.close(code=1001, reason="idle_timeout")
                    break
                msg_type = event.get("type")
                if msg_type == "websocket.disconnect":
                    break
                if event.get("bytes") is not None:
                    try:
                        await rt.broker.forward_client_binary(session, event["bytes"])
                    except FrameTooLargeError:
                        await session.close(code=1009, reason="frame_too_large")
                        break
                    except HostOfflineError:
                        await session.close(code=1001, reason="host_offline")
                        break
                elif event.get("text") is not None:
                    await session.close(code=1003, reason="binary_frames_only")
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await rt.broker.close_client_session(session, notify_host=True, reason="client_closed")

    return app


app = create_relay_app()
