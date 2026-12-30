"""Tests for the single-origin `/api/runtime/*` HTTP + WebSocket reverse proxy (D685 Milestones 2 and 3).

Covers:
  - HTTP GET/POST/PUT/PATCH/DELETE/HEAD & multi-chunk streaming through `/api/runtime` & `/api/runtime/*`
  - Bidirectional WebSocket text + binary frames & subprotocol negotiation through `/api/runtime/*`
  - Cookie isolation: Nabla session/oauth/auth/handoff cookies stripped upstream; single & multiple
    downstream `Set-Cookie` headers rewritten to `Path=/api/runtime` preserving all attributes
  - `Location` header rewriting (root-relative, upstream loopback origin, already-prefixed, external)
  - Security negative tests: unauthenticated 401/1008, non-session (Bearer token, connection key,
    account session) 403/1008, WS disallowed Origin, remote tailnet gating, path traversal
    (`..`, `\\`, `//`, control chars), non-loopback target fail-closed, unowned loopback peer
    fail-closed (HTTP & WS), forged `X-Forwarded-*` stripped, client `Authorization` / `DPoP` and
    `__Host-` cookies never reach the engine
  - `POST /api/engine/embed` and `GET /api/engine/status` on the one runtime path
"""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import pytest
import websockets.asyncio.server
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from _chat_engine_world import world
from backend import api_auth, chat_engine, chat_engine_remote, http_guard, loopback_peer, runtime_proxy
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50123)}
OWNER = "synthetic-owner@example.com"
OTHER = "synthetic-other@example.com"
SHELL = "https://my-pc.my-tailnet.ts.net:8443"
REMOTE = "https://my-pc.my-tailnet.ts.net:8444"
SAME_ORIGIN_FETCH = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
TAILNET = {
    "Tailscale-User-Login": OWNER,
    "X-Forwarded-For": "100.101.102.103",
    "X-Forwarded-Host": "my-pc.my-tailnet.ts.net:8443",
    "X-Forwarded-Proto": "https",
}


class MockRuntimeHTTP:
    """Real loopback HTTP/1.1 upstream recording requests and serving echo/stream/redirect/cookie routes."""

    def __init__(self, embed_secret: str = ""):
        self.embed_secret = embed_secret
        self.requests: list[dict[str, Any]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _record(self, method: str, body: bytes) -> dict[str, Any]:
                rec = {
                    "method": method,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body.decode("utf-8", errors="replace"),
                }
                parent.requests.append(rec)
                return rec

            def _send_json(self, status: int, payload: Any, extra_headers: list[tuple[str, str]] | None = None) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in extra_headers or []:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                rec = self._record(method, body)

                if self.path == chat_engine.HEALTH_PATH:
                    self._send_json(200, {"ok": True, "product": "Nabla", "version": "0.1.10-test"})
                    return

                if method == "POST" and self.path == chat_engine.EMBED_TICKET_PATH:
                    matched = bool(parent.embed_secret) and self.headers.get(chat_engine.EMBED_HEADER) == parent.embed_secret
                    parsed = json.loads(body or b"null") if body else None
                    thread = parsed.get("threadId") if isinstance(parsed, dict) else None
                    ticket_path = f"/threads/{thread}?embedTicket=syn-1" if thread else "/?embedTicket=syn-1"
                    self._send_json(200 if matched else 403, {"path": ticket_path} if matched else {"error": "denied"})
                    return

                if self.path == "/stream":
                    chunks = [b"chunk-1\n", b"chunk-2\n", b"chunk-3\n"]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for chunk in chunks:
                        self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    return

                if self.path == "/cookies":
                    self._send_json(
                        200,
                        {"cookies": rec["headers"].get("cookie", "")},
                        extra_headers=[
                            ("Set-Cookie", "rt_sid=abc123; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600; Domain=.example.com"),
                            ("Set-Cookie", "rt_pref=dark; path=/; Secure; Expires=Wed, 21 Oct 2037 07:28:00 GMT"),
                            ("Set-Cookie", "rt_sub=1; Path=/sub; HttpOnly"),
                            ("Set-Cookie", "rt_nopath=yes; SameSite=Strict"),
                            ("Set-Cookie", "rt_already=ok; Path=/api/runtime; HttpOnly"),
                            ("Set-Cookie", "rt_dup=1; Path=/a; Path=/../../escape; HttpOnly"),
                            ("Set-Cookie", "nabla_session=shadowed; Path=/"),
                            ("Set-Cookie", "__Host-rt=bad; Path=/; Secure"),
                        ],
                    )
                    return

                if self.path == "/html-doc":
                    data = b"<!doctype html><html><body>runtime</body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Credentials", "true")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                if self.path == "/html-doc-weak-csp":
                    data = b"<!doctype html><html><body>runtime</body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Security-Policy", "frame-ancestors *; object-src *; script-src 'self'")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                if self.path == "/redirect-root":
                    self._send_json(302, {"go": "root"}, extra_headers=[("Location", "/threads/abc?x=1")])
                    return

                if self.path == "/redirect-already":
                    self._send_json(302, {"go": "already"}, extra_headers=[("Location", "/api/runtime/threads/abc")])
                    return

                if self.path == "/redirect-upstream":
                    self._send_json(302, {"go": "up"}, extra_headers=[("Location", f"{parent.origin}/pair?k=1#frag")])
                    return

                if self.path == "/redirect-external":
                    self._send_json(302, {"go": "ext"}, extra_headers=[("Location", "https://example.com/oauth?s=1")])
                    return

                if self.path == "/redirect-proto-rel":
                    self._send_json(302, {"go": "proto"}, extra_headers=[("Location", "//evil.example/steal")])
                    return

                if self.path == "/redirect-js":
                    self._send_json(302, {"go": "js"}, extra_headers=[("Location", "javascript:alert(1)")])
                    return

                if self.path == "/redirect-escape":
                    self._send_json(302, {"go": "esc"}, extra_headers=[("Location", "/../../api/auth/logout")])
                    return

                if self.path == "/redirect-runtime-escape":
                    self._send_json(302, {"go": "resc"}, extra_headers=[("Location", "/api/runtime/../../api/auth/logout")])
                    return

                if self.path == "/encoded-gzip":
                    payload = gzip.compress(b"<!doctype html><html><body>gzip-runtime</body></html>")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(payload)
                    return

                if self.path == "/encoded-br":
                    # Valid Brotli stream for `<!doctype html><html><body>br-runtime</body></html>`
                    payload = bytes.fromhex("1b3200181ca7c39a9f1b1fa1d253ceadae78c4aac5a7056144166144883c00e1c755a8e39805")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Encoding", "br")
                    self.send_header("Vary", "Accept-Encoding")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(payload)
                    return

                if self.path == "/encoded-hop-by-hop":
                    # Malformed upstream response naming `content-encoding` in `Connection` (RFC 9110 §7.6.1).
                    payload = gzip.compress(b"corrupt-if-unlabeled")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Connection", "content-encoding")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(payload)
                    return

                if method == "HEAD":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("X-Runtime-Head", "ok")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                self._send_json(200, rec)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

            def do_PATCH(self):
                self._handle("PATCH")

            def do_DELETE(self):
                self._handle("DELETE")

            def do_HEAD(self):
                self._handle("HEAD")

            def do_OPTIONS(self):
                self._handle("OPTIONS")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class MockRuntimeWS:
    """Real loopback WebSocket upstream echoing text/binary frames and capturing handshake headers."""

    def __init__(self):
        self.connections: list[dict[str, Any]] = []
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop_fut: asyncio.Future | None = None
        self.port = 0
        self.origin = ""
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        assert self._ready.wait(timeout=10), "MockRuntimeWS failed to start"

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        parent = self

        async def handler(ws):
            req = ws.request
            hdrs = {k.lower(): v for k, v in req.headers.items()}
            info = {
                "path": req.path,
                "headers": hdrs,
                "subprotocol": ws.subprotocol,
            }
            parent.connections.append(info)
            async for msg in ws:
                if msg == "__handshake__":
                    await ws.send(json.dumps(info))
                elif isinstance(msg, bytes):
                    await ws.send(b"bin:" + msg)
                else:
                    await ws.send("echo:" + msg)

        self._stop_fut = self._loop.create_future()
        async with websockets.asyncio.server.serve(
            handler,
            "127.0.0.1",
            0,
            subprotocols=["nabla-v1", "chat-v2"],
        ) as srv:
            self.port = srv.sockets[0].getsockname()[1]
            self.origin = f"http://127.0.0.1:{self.port}"
            self._ready.set()
            await self._stop_fut

    def close(self) -> None:
        if self._stop_fut is not None and not self._stop_fut.done():
            self._loop.call_soon_threadsafe(self._stop_fut.set_result, None)
        self._thread.join(timeout=5)
        self._loop.close()


@pytest.fixture
def env_root(tmp_path, monkeypatch):
    root = world(tmp_path, monkeypatch)
    monkeypatch.delenv(runtime_proxy.PROXY_TARGET_ENV, raising=False)
    for name in (chat_engine_remote.WEB_ORIGIN_ENV, chat_engine_remote.LOGINS_ENV, "NABLA_ACCOUNT_LOGIN"):
        monkeypatch.delenv(name, raising=False)
    origins = [*http_guard.ALLOWED_ORIGINS, SHELL, "http://127.0.0.1:8100"]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    return root


@pytest.fixture
def http_upstream(env_root, monkeypatch, caplog):
    # 502 는 까닭을 말하지 않는다. 시험이 드물게 실패하면 그 기록에 까닭(예외의 이름)이 남게 한다
    caplog.set_level(logging.DEBUG, logger=runtime_proxy._log.name)
    chat_engine.setup()
    upstream = MockRuntimeHTTP(embed_secret=chat_engine.read_embed_secret() or "")
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, upstream.origin)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, upstream.origin)
    yield upstream
    upstream.close()


@pytest.fixture
def ws_upstream(env_root, monkeypatch):
    upstream = MockRuntimeWS()
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, upstream.origin)
    yield upstream
    upstream.close()


@pytest.fixture
def client(env_root):
    with TestClient(create_app(), **LOCAL) as c:
        yield c


def session_cookie(client: TestClient) -> tuple[str, str]:
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest runtime proxy")
    assert status == 200
    return store.cookie_name, raw


def session_headers(client: TestClient, extra_cookies: str = "", **extra: str) -> dict[str, str]:
    cname, raw = session_cookie(client)
    cookie = f"{cname}={raw}"
    if extra_cookies:
        cookie = f"{cookie}; {extra_cookies}"
    return {"Cookie": cookie, **extra}


# ── HTTP proxying & streaming ─────────────────────────────────────────────────
def test_http_methods_root_subpath_and_streaming(client, http_upstream):
    hdrs = session_headers(client, Origin="http://127.0.0.1:8100")

    r_root = client.get("/api/runtime", headers=hdrs)
    assert r_root.status_code == 200, r_root.text
    assert r_root.json()["method"] == "GET" and r_root.json()["path"] == "/"
    assert r_root.json()["headers"]["host"] == f"127.0.0.1:{http_upstream.port}"
    assert r_root.json()["headers"]["origin"] == http_upstream.origin
    assert r_root.json()["headers"]["x-nabla-runtime-base-url"] == "http://127.0.0.1:8100/api/runtime"

    r_get = client.get("/api/runtime/api/v1/threads?limit=5", headers=hdrs)
    assert r_get.status_code == 200
    assert r_get.json()["path"] == "/api/v1/threads?limit=5"

    for method in ("POST", "PUT", "PATCH", "DELETE"):
        payload = {"verb": method, "n": 7}
        res = client.request(method, "/api/runtime/items/42?draft=1", headers=hdrs, json=payload)
        assert res.status_code == 200, (method, res.text)
        body = res.json()
        assert body["method"] == method
        assert body["path"] == "/items/42?draft=1"
        assert json.loads(body["body"]) == payload

    r_head = client.head("/api/runtime/head-check", headers=hdrs)
    assert r_head.status_code == 200
    assert r_head.headers.get("x-runtime-head") == "ok"
    assert r_head.content == b""

    r_stream = client.get("/api/runtime/stream", headers=hdrs)
    assert r_stream.status_code == 200
    assert r_stream.text == "chunk-1\nchunk-2\nchunk-3\n"


# ── Cookie isolation ──────────────────────────────────────────────────────────
def test_cookie_isolation_strips_nabla_cookies_and_rewrites_multiple_set_cookies(client, http_upstream):
    hdrs = session_headers(
        client,
        extra_cookies="nabla_session=legacy; nabla_oauth_abc=flow; nabla_auth_x=1; nabla_handoff_z=2; rt_keep=val=99; theme=dark",
    )
    res = client.get("/api/runtime/cookies", headers=hdrs)
    assert res.status_code == 200, res.text

    # Upstream must NEVER see any Nabla cookie, while preserving runtime cookies verbatim.
    sent_cookie = res.json()["cookies"]
    assert "nabla_session" not in sent_cookie
    assert "nabla_oauth_" not in sent_cookie
    assert "nabla_auth_" not in sent_cookie
    assert "nabla_handoff_" not in sent_cookie
    assert "rt_keep=val=99" in sent_cookie
    assert "theme=dark" in sent_cookie

    # Downstream must preserve safe Set-Cookie headers individually, drop Nabla/__Host- shadowing,
    # strip Domain=, collapse duplicate/traversal Path=, and scope Path to /api/runtime.
    set_cookies = res.headers.get_list("set-cookie")
    assert len(set_cookies) == 6, set_cookies
    by_name = {c.split("=", 1)[0]: c for c in set_cookies}
    assert "nabla_session" not in by_name
    assert "__Host-rt" not in by_name
    assert "Path=/api/runtime" in by_name["rt_sid"]
    assert "Domain=" not in by_name["rt_sid"]
    assert "HttpOnly" in by_name["rt_sid"] and "SameSite=Lax" in by_name["rt_sid"] and "Max-Age=3600" in by_name["rt_sid"]
    assert "Path=/api/runtime" in by_name["rt_pref"]
    assert "Secure" in by_name["rt_pref"] and "Expires=Wed, 21 Oct 2037 07:28:00 GMT" in by_name["rt_pref"]
    assert "Path=/api/runtime/sub" in by_name["rt_sub"] and "HttpOnly" in by_name["rt_sub"]
    assert "Path=/api/runtime" in by_name["rt_nopath"] and "SameSite=Strict" in by_name["rt_nopath"]
    assert "Path=/api/runtime" in by_name["rt_already"] and "/api/runtime/api/runtime" not in by_name["rt_already"]
    assert by_name["rt_dup"].count("Path=") == 1 and "Path=/api/runtime" in by_name["rt_dup"]
    assert ".." not in by_name["rt_dup"]

    # Force Secure on TLS responses and reject __Secure- without Secure when non-TLS
    forced = runtime_proxy.rewrite_set_cookie("rt_tls=1; Path=/; HttpOnly", force_secure=True)
    assert forced is not None and "Secure" in forced and "Path=/api/runtime" in forced
    assert runtime_proxy.rewrite_set_cookie("__Secure-bad=1; Path=/", force_secure=False) is None

    # Downstream CORS headers stripped and HTML baseline CSP enforced
    r_html = client.get("/api/runtime/html-doc", headers=hdrs)
    assert r_html.status_code == 200
    assert "access-control-allow-origin" not in r_html.headers
    assert "access-control-allow-credentials" not in r_html.headers
    csp = r_html.headers.get("content-security-policy", "")
    assert "frame-ancestors 'self'" in csp and "object-src 'none'" in csp and "base-uri 'self'" in csp


# ── Location redirect rewriting ───────────────────────────────────────────────
def test_location_redirect_rewriting(client, http_upstream):
    hdrs = session_headers(client)
    cases = [
        ("/api/runtime/redirect-root", "/api/runtime/threads/abc?x=1"),
        ("/api/runtime/redirect-already", "/api/runtime/threads/abc"),
        ("/api/runtime/redirect-upstream", "/api/runtime/pair?k=1#frag"),
        ("/api/runtime/redirect-external", "https://example.com/oauth?s=1"),
    ]
    for url, expected in cases:
        res = client.get(url, headers=hdrs, follow_redirects=False)
        assert res.status_code == 302, (url, res.status_code, res.text)
        assert res.headers["location"] == expected, (url, res.headers["location"])

    # Dangerous schemes, protocol-relative URLs, and traversal escaping /api/runtime are stripped/refused.
    assert runtime_proxy.rewrite_location("javascript:alert(1)", http_upstream.origin) is None
    assert runtime_proxy.rewrite_location("data:text/html,x", http_upstream.origin) is None
    assert runtime_proxy.rewrite_location("//evil.example/steal", http_upstream.origin) is None
    assert runtime_proxy.rewrite_location("/../../api/auth/logout", http_upstream.origin) is None
    assert runtime_proxy.rewrite_location("/api/runtime/../../api/auth/logout", http_upstream.origin) is None

    for dropped_url in (
        "/api/runtime/redirect-proto-rel",
        "/api/runtime/redirect-escape",
        "/api/runtime/redirect-runtime-escape",
    ):
        res = client.get(dropped_url, headers=hdrs, follow_redirects=False)
        assert res.status_code == 302
        assert "location" not in res.headers, (dropped_url, res.headers.get("location"))

    # Upstream emitting non-HTTP scheme like javascript: is rejected fail-closed (never passed through)
    res_js = client.get("/api/runtime/redirect-js", headers=hdrs, follow_redirects=False)
    assert res_js.status_code in (302, 502)
    assert "location" not in res_js.headers


# ── WebSocket proxying (text, binary, subprotocols, cookie/origin isolation) ──
def test_websocket_bidirectional_text_binary_subprotocol_and_cookie_isolation(client, ws_upstream):
    hdrs = session_headers(
        client,
        extra_cookies="nabla_oauth_1=secret; rt_ws=ok",
        Host="127.0.0.1:8100",
        Origin="http://127.0.0.1:8100",
    )
    with client.websocket_connect("/api/runtime/ws?room=42", headers=hdrs, subprotocols=["nabla-v1"]) as ws:
        assert ws.accepted_subprotocol == "nabla-v1"
        ws.send_text("hello-runtime")
        assert ws.receive_text() == "echo:hello-runtime"

        ws.send_bytes(b"\x00\x01\x02binary-frame")
        assert ws.receive_bytes() == b"bin:\x00\x01\x02binary-frame"

        ws.send_text("__handshake__")
        handshake = json.loads(ws.receive_text())
        assert handshake["path"] == "/ws?room=42"
        assert handshake["subprotocol"] == "nabla-v1"
        assert handshake["headers"]["origin"] == ws_upstream.origin
        assert handshake["headers"]["x-nabla-runtime-base-url"] == "http://127.0.0.1:8100/api/runtime"
        assert "rt_ws=ok" in handshake["headers"].get("cookie", "")
        assert "nabla_session" not in handshake["headers"].get("cookie", "")
        assert "nabla_oauth_" not in handshake["headers"].get("cookie", "")


def test_client_credentials_never_reach_the_upstream_runtime(client, http_upstream, ws_upstream, monkeypatch):
    """A browser session request that also carries a client credential reaches the engine without it: no
    `Authorization`, no `DPoP` proof, and no cookie the engine could not have set through the proxy (Nabla's
    `__Host-` consent cookies). The engine's own cookies still pass (D685 M3 - one session, the engine's)."""
    credentials = {"Authorization": "DPoP paired-device-access-token", "DPoP": "eyJhbGciOiJFUzI1NiJ9.proof.sig"}
    cookies = "__Host-nabla-consent=consent-1; __Host-nabla-consent-flow=flow-1; __Host-other=x; rt_keep=1"
    hdrs = session_headers(client, extra_cookies=cookies, **credentials)
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, http_upstream.origin)
    res = client.get("/api/runtime/cookies", headers=hdrs)
    assert res.status_code == 200, res.text
    sent = res.json()["cookies"]
    assert "rt_keep=1" in sent and "__Host-" not in sent and "consent-1" not in sent and "flow-1" not in sent
    seen = http_upstream.requests[-1]["headers"]
    assert "authorization" not in seen and "dpop" not in seen

    ws_hdrs = session_headers(client, extra_cookies=cookies, Host="127.0.0.1:8100", Origin="http://127.0.0.1:8100",
                              **credentials)
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, ws_upstream.origin)
    with client.websocket_connect("/api/runtime/ws", headers=ws_hdrs, subprotocols=["nabla-v1"]) as ws:
        ws.send_text("__handshake__")
        handshake = json.loads(ws.receive_text())
    assert "authorization" not in handshake["headers"] and "dpop" not in handshake["headers"]
    assert "rt_keep=1" in handshake["headers"].get("cookie", "") and "__Host-" not in handshake["headers"].get("cookie", "")


# ── Security negative tests ───────────────────────────────────────────────────
def test_unauthenticated_and_non_session_credentials_are_rejected(client, http_upstream, ws_upstream, monkeypatch):
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, http_upstream.origin)
    # 1. Unauthenticated HTTP -> 401
    assert client.get("/api/runtime/ping").status_code == 401
    assert client.post("/api/runtime/ping", json={}).status_code == 401

    # 2. Bearer API token -> 403 session required
    bearer = {"Authorization": f"Bearer {TEST_API_TOKEN}"}
    r_tok_get = client.get("/api/runtime/ping", headers=bearer)
    assert r_tok_get.status_code == 403 and r_tok_get.json()["needs"] == "session"
    r_tok_post = client.post("/api/runtime/ping", headers=bearer, json={})
    assert r_tok_post.status_code == 403 and r_tok_post.json()["needs"] == "session"

    # 3. Connection key -> rejected (not a browser session)
    r_conn = client.get("/api/runtime/ping", headers={"X-Nabla-Connection-Key": "nck_" + "a" * 43})
    assert r_conn.status_code in (401, 403)

    # 4. Account session -> rejected by authorize_caller & ApiAuth
    assert runtime_proxy.authorize_caller(
        {"type": "http", "method": "GET", "client": ("127.0.0.1", 50000), "headers": []},
        {"kind": "account", "user_id": "usr_1", "access_role": "owner"},
    ) == "session_required"

    # 5. Unauthenticated & Bearer WebSocket -> rejected before accept (1008)
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, ws_upstream.origin)
    with pytest.raises(WebSocketDisconnect) as exc_unauth:
        with client.websocket_connect("/api/runtime/ws"):
            pass
    assert exc_unauth.value.code == 1008

    with pytest.raises(WebSocketDisconnect) as exc_tok:
        with client.websocket_connect("/api/runtime/ws", headers=bearer):
            pass
    assert exc_tok.value.code == 1008
    assert http_upstream.requests == []
    assert ws_upstream.connections == []


def test_websocket_disallowed_origin_rejected_before_accept(client, ws_upstream):
    hdrs = session_headers(client, Origin="https://evil.example")
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/runtime/ws", headers=hdrs):
            pass
    assert exc.value.code == 1008
    assert ws_upstream.connections == []


def test_engine_asset_url_names_pass_the_proxy():
    table = Path(__file__).resolve().parents[1] / "runtime/apps/server/src/nabla/assetUrlNameCases.ndjson"
    cases = [json.loads(line) for line in table.read_text(encoding="utf-8").splitlines()]
    assert len(cases) >= 14
    for case in cases:
        name, segment = case["name"], case["segment"]
        path = f"api/assets/payload.signature/{unquote(segment)}"
        raw = f"/api/runtime/api/assets/payload.signature/{segment}".encode("ascii")
        assert runtime_proxy.sanitize_proxy_path(path, raw_scope_path=raw) == "/" + path

        original = quote(name, safe="!~'()*")
        if original != segment:
            raw_original = f"/api/runtime/api/assets/payload.signature/{original}".encode("ascii")
            with pytest.raises(runtime_proxy.RuntimeProxyError) as exc:
                runtime_proxy.sanitize_proxy_path(f"api/assets/payload.signature/{name}", raw_scope_path=raw_original)
            assert exc.value.status == 400, name


def test_path_traversal_backslash_double_slash_and_control_chars_rejected(client, http_upstream):
    hdrs = session_headers(client)
    # Direct sanitizer tests covering raw & decoded forms (including `.`, `%2e`, `%25`, `%3f`, `%23`, `;`, `%2f`)
    for bad_path, raw in [
        ("../etc/passwd", None),
        ("a/../b", None),
        ("a/..", None),
        ("./api/nabla/health", None),
        ("a/./b", None),
        ("api/nabla?x=1", None),
        ("api/nabla#x", None),
        ("api/nabla;x/health", None),
        ("a\\b", None),
        ("//evil.com/x", None),
        ("a//b", None),
        ("bad\x00null", None),
        ("bad\r\ninject", None),
        ("ok", b"/api/runtime/%2e/api/nabla/health"),
        ("ok", b"/api/runtime/%2e%2e/secret"),
        ("ok", b"/api/runtime/a/%2e%2e/b"),
        ("ok", b"/api/runtime/a/%252e%252e/api/nabla/health"),
        ("ok", b"/api/runtime/api/nabla%3fx=1"),
        ("ok", b"/api/runtime/api/nabla%23x"),
        ("ok", b"/api/runtime/api/nabla%3bx/health"),
        ("ok", b"/api/runtime/a%2fb"),
        ("ok", b"/api/runtime/a%5cb"),
        ("ok", b"/api/runtime/a%00b"),
        ("ok", b"/api/runtime//evil.com"),
    ]:
        with pytest.raises(runtime_proxy.RuntimeProxyError) as exc:
            runtime_proxy.sanitize_proxy_path(bad_path, raw_scope_path=raw)
        assert exc.value.status == 400, (bad_path, raw, exc.value.status)

    # Live HTTP route checks
    for url in (
        "/api/runtime/%2e/api/nabla/health",
        "/api/runtime/%2e%2e/secret",
        "/api/runtime/a/%252e%252e/api/nabla/health",
        "/api/runtime/api/nabla%3fx=1",
        "/api/runtime/api/nabla%23x",
        "/api/runtime/api/nabla;x/health",
        "/api/runtime/a%5cb",
        "/api/runtime//evil.example/x",
        "/api/runtime/a//b",
    ):
        res = client.get(url, headers=hdrs)
        assert res.status_code == 400, (url, res.status_code, res.text)
    assert http_upstream.requests == []


@pytest.mark.parametrize(
    "bad_target",
    [
        "http://192.168.1.25:43773",
        "https://evil.example",
        "http://127.0.0.1:43773/nested",
        "ftp://127.0.0.1:43773",
        "http://user:pass@127.0.0.1:43773",
    ],
)
def test_non_loopback_or_malformed_upstream_target_is_rejected(client, env_root, monkeypatch, bad_target):
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, bad_target)
    res = client.get("/api/runtime/ping", headers=session_headers(client))
    assert res.status_code == 502 and res.json()["error"]["code"] == "invalid_upstream"


def test_unowned_loopback_peer_rejected_fail_closed_http_and_ws(client, http_upstream, ws_upstream, monkeypatch):
    monkeypatch.setattr(loopback_peer, "SAME_USER", lambda _pid: False)
    monkeypatch.setattr(loopback_peer, "SAME_UID", lambda _uid: False)

    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, http_upstream.origin)
    res = client.get("/api/runtime/ping", headers=session_headers(client))
    assert res.status_code == 502 and res.json()["error"]["code"] == "upstream_unverified"
    assert http_upstream.requests == []

    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, ws_upstream.origin)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/runtime/ws", headers=session_headers(client)):
            pass
    assert exc.value.code == 1008
    assert ws_upstream.connections == []


def test_upstream_unreachable_returns_502_json(client, env_root, monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, f"http://127.0.0.1:{closed_port}")
    res = client.get("/api/runtime/ping", headers=session_headers(client))
    assert res.status_code == 502 and res.json()["error"]["code"] == "upstream_unreachable"


def test_forged_forwarded_headers_rejected_locally_and_stripped_upstream(client, http_upstream, monkeypatch):
    # Local loopback caller presenting forged forwarding headers is refused (not direct loopback, single-origin off)
    hdrs = session_headers(
        client,
        **{
            "X-Forwarded-For": "203.0.113.9",
            "X-Forwarded-Host": "spoof.example",
            "X-Forwarded-Proto": "https",
            "Forwarded": "for=203.0.113.9",
            "X-Real-IP": "203.0.113.9",
        },
    )
    res = client.get("/api/runtime/ping", headers=hdrs)
    assert res.status_code == 403
    assert http_upstream.requests == []

    # Client-supplied x-nabla-*, nabla-engine-*, and cf-* headers are stripped/replaced
    spoof_hdrs = session_headers(
        client,
        **{
            "X-Nabla-Runtime-Base-Url": "https://attacker.example/api/runtime",
            "X-Nabla-Runtime-Remote": "1",
            "X-Nabla-Connect-Tunnel": "forged-secret",
            "X-Nabla-Hook-Key": "forged-hook",
            "Nabla-Engine-Internal": "forged",
            "CF-Visitor": '{"scheme":"https"}',
        },
    )
    res_spoof = client.get("/api/runtime/ping", headers=spoof_hdrs)
    assert res_spoof.status_code == 200
    assert res_spoof.json()["headers"]["x-nabla-runtime-base-url"] == "http://127.0.0.1:8100/api/runtime"
    # Direct local loopback never stamps X-Nabla-Runtime-Remote
    assert "x-nabla-runtime-remote" not in res_spoof.json()["headers"]
    assert "x-nabla-connect-tunnel" not in res_spoof.json()["headers"]
    assert "x-nabla-hook-key" not in res_spoof.json()["headers"]
    assert "nabla-engine-internal" not in res_spoof.json()["headers"]
    assert "cf-visitor" not in res_spoof.json()["headers"]

    # Local dev proxy (Vite changeOrigin: true): verified loopback Origin preserves browser authority
    vite_hdrs = session_headers(client, Origin="http://127.0.0.1:5173")
    res_vite = client.get("/api/runtime/ping", headers=vite_hdrs)
    assert res_vite.status_code == 200
    assert res_vite.json()["headers"]["x-nabla-runtime-base-url"] == "http://127.0.0.1:5173/api/runtime"

    # Full engine REFUSED_PATHS + REFUSED_PATH_PREFIX are refused through /api/runtime/*
    for blocked in (
        "/api/runtime/api/nabla/embed-ticket",
        "/api/runtime/api/nabla/health",
        "/api/runtime/API/NABLA/embed-ticket",
        "/api/runtime/api/nabla",
        "/api/runtime/api/connect/relay-config",
        "/api/runtime/api/connect/unlink",
        "/api/runtime/api/nabla-engine-connect/mint",
        "/api/runtime/oauth/token",
        "/api/runtime/.well-known/oauth-protected-resource",
        "/api/runtime/mcp",
        "/api/runtime/api/guest/redeem",
        "/api/runtime/api/hooks/run",
        "/api/runtime/api/auth/pairing-token",
        "/api/runtime/api/auth/connect-devices",
        "/api/runtime/connect-agent",
        "/api/runtime/approve-agent",
    ):
        r_blocked = client.get(blocked, headers=session_headers(client))
        assert r_blocked.status_code == 403, (blocked, r_blocked.status_code)
        assert r_blocked.json()["error"]["code"] == "path_refused"

    # Direct header sanitizer strips all hop-by-hop, forwarded, cf-*, x-nabla-*, nabla-engine-* headers
    scope = {
        "client": ("127.0.0.1", 50000),
        "headers": [
            (b"host", b"127.0.0.1:8100"),
            (b"origin", b"https://my-pc.my-tailnet.ts.net:8443"),
            (b"x-forwarded-for", b"100.64.0.1"),
            (b"x-forwarded-host", b"my-pc.my-tailnet.ts.net:8443"),
            (b"x-forwarded-proto", b"https"),
            (b"forwarded", b"for=100.64.0.1"),
            (b"x-real-ip", b"100.64.0.1"),
            (b"tailscale-user-login", b"owner@example.com"),
            (b"cf-visitor", b"https"),
            (b"x-nabla-custom", b"drop"),
            (b"nabla-engine-extra", b"drop"),
            (b"connection", b"keep-alive, x-custom-hop"),
            (b"x-custom-hop", b"drop-me"),
            (b"x-keep", b"yes"),
        ],
    }
    built = dict(runtime_proxy.build_upstream_headers(scope, "http://127.0.0.1:43773"))
    assert built["host"] == "127.0.0.1:43773"
    assert built["origin"] == "http://127.0.0.1:43773"
    assert built["x-keep"] == "yes"
    assert built["x-nabla-runtime-base-url"] == "https://my-pc.my-tailnet.ts.net:8443/api/runtime"
    assert built["x-nabla-runtime-remote"] == "1"
    for stripped in (
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "forwarded",
        "x-real-ip",
        "tailscale-user-login",
        "cf-visitor",
        "x-nabla-custom",
        "nabla-engine-extra",
        "connection",
        "x-custom-hop",
    ):
        assert stripped not in built

    # Unverified/duplicated X-Forwarded-Host fails closed (never omits X-Nabla-Runtime-Base-Url)
    for bad_fwd_scope in (
        {
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"x-forwarded-for", b"100.64.0.1"),
                (b"x-forwarded-host", b"unverified.evil.example:8443"),
                (b"x-forwarded-proto", b"https"),
            ],
        },
        {
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"x-forwarded-for", b"100.64.0.1"),
                (b"x-forwarded-host", b"my-pc.my-tailnet.ts.net:8443"),
                (b"x-forwarded-host", b"evil.example:8443"),
                (b"x-forwarded-proto", b"https"),
            ],
        },
        {
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"x-forwarded-for", b"100.64.0.1"),
                (b"x-forwarded-host", b"my-pc.my-tailnet.ts.net:8443"),
                (b"x-forwarded-proto", b"https, http"),
            ],
        },
    ):
        assert runtime_proxy.resolve_public_base_url(bad_fwd_scope) is None
        with pytest.raises(runtime_proxy.RuntimeProxyError) as exc_auth:
            runtime_proxy.build_upstream_headers(bad_fwd_scope, "http://127.0.0.1:43773")
        assert exc_auth.value.status == 400 and exc_auth.value.code == "invalid_authority"


def test_remote_tailnet_owner_reaches_runtime_with_forwarded_headers_stripped(client, http_upstream, monkeypatch):
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, f"{OWNER},{OTHER}")
    monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, OWNER)
    monkeypatch.setenv(chat_engine_remote.WEB_ORIGIN_ENV, REMOTE)

    boot = client.post("/api/auth/bootstrap", headers={**TAILNET, "Origin": SHELL, **SAME_ORIGIN_FETCH})
    assert boot.status_code == 200

    # The allowlisted tailnet owner reaches the runtime: forwarding headers stripped, remote flag stamped
    ok = client.get("/api/runtime/ping", headers={**TAILNET, "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 200, ok.text
    upstream_hdrs = ok.json()["headers"]
    assert "x-forwarded-for" not in upstream_hdrs
    assert "x-forwarded-host" not in upstream_hdrs
    assert "x-forwarded-proto" not in upstream_hdrs
    assert "tailscale-user-login" not in upstream_hdrs
    assert upstream_hdrs["x-nabla-runtime-base-url"] == f"{SHELL}/api/runtime"
    assert upstream_hdrs["x-nabla-runtime-remote"] == "1"

    # Remote embed needs no second-port NABLA_ENGINE_REMOTE_WEB_ORIGIN
    monkeypatch.delenv(chat_engine_remote.WEB_ORIGIN_ENV, raising=False)
    rem_emb = client.post("/api/engine/embed", headers={**TAILNET, "Origin": SHELL, **SAME_ORIGIN_FETCH})
    assert rem_emb.status_code == 200, rem_emb.text
    assert rem_emb.json() == {"url": "/api/runtime/?embedTicket=syn-1"}

    # Cross-site fetch metadata rejected
    cross = client.get("/api/runtime/ping", headers={**TAILNET, "Sec-Fetch-Site": "same-site"})
    assert cross.status_code == 403

    # Non-allowlisted tailnet user rejected
    other_headers = {**TAILNET, "Tailscale-User-Login": OTHER}
    other_client = TestClient(create_app(), **LOCAL)
    with other_client:
        b2 = other_client.post("/api/auth/bootstrap", headers={**other_headers, "Origin": SHELL, **SAME_ORIGIN_FETCH})
        assert b2.status_code == 200
        denied = other_client.get("/api/runtime/ping", headers={**other_headers, "Sec-Fetch-Site": "same-origin"})
        assert denied.status_code == 403


# ── Embed & status on the one runtime path ────────────────────────────────────
def test_embed_and_status_use_the_runtime_path(client, http_upstream):
    bearer = {"Authorization": f"Bearer {TEST_API_TOKEN}"}

    status = client.get("/api/engine/status", headers=bearer).json()
    assert status["runtimeBasePath"] == "/api/runtime"
    assert "singleOrigin" not in status

    emb_root = client.post("/api/engine/embed", headers=session_headers(client))
    assert emb_root.status_code == 200
    assert emb_root.json() == {"url": "/api/runtime/?embedTicket=syn-1"}

    emb_thread = client.post("/api/engine/embed", headers=session_headers(client), json={"threadId": "t-42"})
    assert emb_thread.status_code == 200
    assert emb_thread.json() == {"url": "/api/runtime/threads/t-42?embedTicket=syn-1"}


def test_dns_rebinding_body_cap_local_cross_site_and_supervisor_base_path(client, http_upstream, env_root, monkeypatch):
    # 1. Pre-connect DNS rebinding defense rejects non-loopback resolutions before any TCP SYN
    with monkeypatch.context() as mp:
        mp.setattr(
            socket,
            "getaddrinfo",
            lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 43773))],
        )
        with pytest.raises(loopback_peer.PeerNotVerified):
            runtime_proxy._resolve_loopback_addresses("localhost", 43773)

    # 2. Request body exceeding MAX_PROXY_BODY_BYTES returns 413 payload_too_large
    monkeypatch.setattr(runtime_proxy, "MAX_PROXY_BODY_BYTES", 32)
    r_big = client.post("/api/runtime/upload", headers=session_headers(client), content=b"x" * 64)
    assert r_big.status_code == 413 and r_big.json()["error"]["code"] == "payload_too_large"
    assert http_upstream.requests == []

    # 3. Local duplicate Host/Origin and Sec-Fetch-Site: cross-site are refused
    assert runtime_proxy.authorize_caller(
        {"type": "http", "method": "GET", "client": ("127.0.0.1", 50000), "headers": [(b"host", b"127.0.0.1:8100"), (b"host", b"127.0.0.1:8100")]},
        {"kind": "session"},
    ) == "duplicate_headers"
    assert runtime_proxy.authorize_caller(
        {"type": "http", "method": "GET", "client": ("127.0.0.1", 50000), "headers": [(b"sec-fetch-site", b"cross-site")]},
        {"kind": "session"},
    ) == "cross_site"

    # 4. The managed supervisor always serves the engine under NABLA_RUNTIME_BASE_PATH=/api/runtime
    from backend import chat_engine_supervisor

    setup_env = {name: f"val-{name}" for name in chat_engine_supervisor.ENGINE_NAMES}
    env = chat_engine_supervisor.engine_env(setup_env, "http://127.0.0.1:8100", "inst-1", root=env_root)
    assert env[chat_engine_supervisor.RUNTIME_BASE_PATH_ENV] == "/api/runtime"


def test_ws_and_http_wire_target_parity_and_weak_csp_and_d180_secure_cookies(client, http_upstream, ws_upstream, monkeypatch):
    # 1. HTTP and WS send identical RFC 3986 percent-encoded wire targets for paths containing spaces.
    hdrs = session_headers(client, Host="127.0.0.1:8100", Origin="http://127.0.0.1:8100")
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, http_upstream.origin)
    r_http = client.get("/api/runtime/ws/my%20room?room=a%20b", headers=hdrs)
    assert r_http.status_code == 200, r_http.text
    http_wire_path = r_http.json()["path"]

    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, ws_upstream.origin)
    with client.websocket_connect("/api/runtime/ws/my%20room?room=a%20b", headers=hdrs, subprotocols=["nabla-v1"]) as ws:
        ws.send_text("__handshake__")
        ws_wire_path = json.loads(ws.receive_text())["path"]
    assert http_wire_path == "/ws/my%20room?room=a%20b"
    assert ws_wire_path == http_wire_path

    # 2. Upstream weak HTML CSP cannot weaken Nabla's independent baseline CSP header.
    monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, http_upstream.origin)
    r_weak = client.get("/api/runtime/html-doc-weak-csp", headers=hdrs)
    assert r_weak.status_code == 200
    csps = r_weak.headers.get_list("content-security-policy")
    assert len(csps) == 2, csps
    assert "script-src 'self'" in csps[0]
    assert csps[1] == runtime_proxy._HTML_BASELINE_CSP

    # 3. D180 HTTPS forwarded requests force `Secure` on non-Secure upstream cookies even over HTTP loopback hop.
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, OWNER)
    monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, OWNER)
    boot = client.post("/api/auth/bootstrap", headers={**TAILNET, "Origin": SHELL, **SAME_ORIGIN_FETCH})
    assert boot.status_code == 200
    r_d180_cookies = client.get("/api/runtime/cookies", headers={**TAILNET, "Sec-Fetch-Site": "same-origin"})
    assert r_d180_cookies.status_code == 200
    for sc in r_d180_cookies.headers.get_list("set-cookie"):
        assert "Secure" in sc, sc


def test_authority_port_validation_location_invalid_port_and_ipv6_fallback(monkeypatch):
    import httpcore

    # 1. Invalid / out-of-range / non-decimal ports rejected by _valid_public_host and rewrite_location.
    for bad_host in (
        "my-pc.my-tailnet.ts.net:abc",
        "my-pc.my-tailnet.ts.net:70000",
        "my-pc.my-tailnet.ts.net:0",
        "my-pc.my-tailnet.ts.net:",
        "my-pc.my-tailnet.ts.net:08443",
        "[::1]:99999",
    ):
        assert runtime_proxy._valid_public_host(bad_host) is None, bad_host
    assert runtime_proxy._valid_public_host("my-pc.my-tailnet.ts.net:443", scheme="https") == "my-pc.my-tailnet.ts.net"
    assert runtime_proxy._valid_public_host("my-pc.my-tailnet.ts.net:8443", scheme="https") == "my-pc.my-tailnet.ts.net:8443"

    # Malformed Location ports return None fail-closed instead of raising ValueError.
    assert runtime_proxy.rewrite_location("http://127.0.0.1:99999/x", "http://127.0.0.1:43773") is None
    assert runtime_proxy.rewrite_location("http://example.com:badport/x", "http://127.0.0.1:43773") is None

    # 2. Remote forwarded authority requires full canonical origin match (not hostname-only allowed_hosts).
    monkeypatch.setenv(http_guard.HOSTS_ENV, "my-pc.my-tailnet.ts.net")
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", [SHELL])
    for bad_scope in (
        {
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"x-forwarded-for", b"100.64.0.1"),
                (b"x-forwarded-host", b"my-pc.my-tailnet.ts.net:9999"),
                (b"x-forwarded-proto", b"https"),
            ],
        },
        {
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"x-forwarded-for", b"100.64.0.1"),
                (b"x-forwarded-host", b"my-pc.my-tailnet.ts.net:8443"),
                (b"x-forwarded-proto", b"http"),
            ],
        },
    ):
        assert runtime_proxy.resolve_public_base_url(bad_scope) is None

    # 3. _AsyncOwnedPeerBackend falls back across loopback IPs on httpcore.ConnectError,
    #    but fails closed immediately on PeerNotVerified without trying the next IP.
    class FakeStream:
        def __init__(self, ip: str):
            self.ip = ip
            self.closed = False

        def get_extra_info(self, _key: str):
            return self.ip

        async def aclose(self) -> None:
            self.closed = True

    async def _run_fallback_checks() -> None:
        attempted: list[str] = []
        backend = runtime_proxy._AsyncOwnedPeerBackend()

        async def fake_connect(ip_literal: str, _port: int, **_kw):
            attempted.append(ip_literal)
            if ip_literal == "::1":
                raise httpcore.ConnectError("IPv6 listener refused")
            return FakeStream(ip_literal)

        monkeypatch.setattr(
            runtime_proxy,
            "_resolve_loopback_addresses",
            lambda _h, p: [
                (socket.AF_INET6, socket.SOCK_STREAM, 6, ("::1", p, 0, 0), "::1"),
                (socket.AF_INET, socket.SOCK_STREAM, 6, ("127.0.0.1", p), "127.0.0.1"),
            ],
        )
        monkeypatch.setattr(backend._inner, "connect_tcp", fake_connect)
        monkeypatch.setattr(runtime_proxy, "verify_peer_socket", lambda sock: sock == "127.0.0.1")

        stream = await backend.connect_tcp("localhost", 43773)
        assert attempted == ["::1", "127.0.0.1"]
        assert stream.ip == "127.0.0.1"

        # PeerNotVerified on first IP must NOT fall back to second IP.
        attempted.clear()
        unowned = FakeStream("::1")

        async def fake_connect_unowned(ip_literal: str, _port: int, **_kw):
            attempted.append(ip_literal)
            return unowned

        monkeypatch.setattr(backend._inner, "connect_tcp", fake_connect_unowned)
        monkeypatch.setattr(runtime_proxy, "verify_peer_socket", lambda _sock: False)
        with pytest.raises(loopback_peer.PeerNotVerified):
            await backend.connect_tcp("localhost", 43773)
        assert attempted == ["::1"]
        assert unowned.closed is True

    asyncio.run(_run_fallback_checks())


def test_http_response_start_cleanup_ws_cancel_cleanup_and_http_pool_reuse(env_root, monkeypatch):
    # 1. HTTP _OwnedStreamingResponse closes upstream response even if ASGI http.response.start fails before body iteration.
    async def _check_http_start_failure() -> None:
        closed = []

        async def cleanup() -> None:
            closed.append(1)

        async def body_iter():
            yield b"never-reached"

        resp = runtime_proxy._OwnedStreamingResponse(body_iter(), cleanup=cleanup, status_code=200)

        async def failing_send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raise RuntimeError("client disconnected before response start")

        async def dummy_receive() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        with pytest.raises(RuntimeError, match="client disconnected"):
            await resp({"type": "http"}, dummy_receive, failing_send)
        assert closed == [1]

    asyncio.run(_check_http_start_failure())

    # 2. WS cancellation while asyncio.to_thread is connecting closes the orphan socket deterministically.
    async def _check_ws_cancel_and_pre_handshake_cleanup() -> None:
        started = threading.Event()
        release = threading.Event()
        created: list[Any] = []

        class DummySock:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        def slow_connect(_host: str, _port: int, _timeout: float, _cancel: threading.Event | None = None):
            started.set()
            release.wait(timeout=5)
            sock = DummySock()
            created.append(sock)
            return sock

        monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, "http://127.0.0.1:43773")
        monkeypatch.setattr(runtime_proxy, "_connect_verified_loopback_socket", slow_connect)

        class FakeWS:
            def __init__(self) -> None:
                self.scope = {
                    "type": "websocket",
                    "client": ("127.0.0.1", 50123),
                    "headers": [(b"host", b"127.0.0.1:8100"), (b"origin", b"http://127.0.0.1:8100")],
                    "raw_path": b"/api/runtime/ws",
                }
                self.headers = {"host": "127.0.0.1:8100", "origin": "http://127.0.0.1:8100"}
                self.url = type("U", (), {"query": ""})()
                self.state = type("S", (), {"nabla_auth": {"kind": "session"}})()
                self.app = type("A", (), {"state": type("AS", (), {})()})()
                self.closed_codes: list[int] = []

            async def close(self, code: int = 1000) -> None:
                self.closed_codes.append(code)

        ws_task = asyncio.create_task(runtime_proxy.proxy_websocket(FakeWS(), "ws"))
        await asyncio.to_thread(started.wait, 5)
        ws_task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await ws_task
        # Wait briefly for the worker thread to settle and close the orphan socket via handoff_lock.
        for _ in range(50):
            if created and created[0].closed:
                break
            await asyncio.sleep(0.02)
        assert len(created) == 1 and created[0].closed is True

        # Also verify pre-ws_connect failure (e.g. TLS setup error after socket acquisition) closes the socket.
        tls_sock = DummySock()
        with monkeypatch.context() as mp:
            mp.setenv(runtime_proxy.PROXY_TARGET_ENV, "https://127.0.0.1:43773")
            mp.setattr(runtime_proxy, "_connect_verified_loopback_socket", lambda *_a, **_kw: tls_sock)
            mp.setattr(runtime_proxy.ssl, "create_default_context", lambda: (_ for _ in ()).throw(RuntimeError("tls init boom")))
            with pytest.raises(RuntimeError, match="tls init boom"):
                await runtime_proxy.proxy_websocket(FakeWS(), "ws")
        assert tls_sock.closed is True

    asyncio.run(_check_ws_cancel_and_pre_handshake_cleanup())

    # 3. Pooled HTTP client is reused across requests on the same (app, loop) and closed cleanly on shutdown.
    async def _check_http_pool_reuse() -> None:
        fake_app = type("App", (), {"state": type("State", (), {})()})()
        c1, shared1 = runtime_proxy.get_http_client(fake_app)
        c2, shared2 = runtime_proxy.get_http_client(fake_app)
        assert shared1 is True and shared2 is True
        assert c1 is c2
        assert len(c1.cookies) == 0
        c1.cookies.set("leaked", "secret")
        assert len(c1.cookies) == 0
        assert not c1.is_closed
        await runtime_proxy.close_http_client(fake_app)
        assert c1.is_closed

    asyncio.run(_check_http_pool_reuse())


def test_pooled_http_client_never_leaks_upstream_cookies_between_browser_requests(client, http_upstream):
    # Browser A hits /cookies and receives upstream Set-Cookie headers (rt_sid=abc123, etc.)
    hdrs_a = session_headers(client, extra_cookies="rt_a=alpha")
    r_a = client.get("/api/runtime/cookies", headers=hdrs_a)
    assert r_a.status_code == 200
    assert "rt_a=alpha" in r_a.json()["cookies"]
    assert len(r_a.headers.get_list("set-cookie")) == 6

    # Browser B has NO runtime cookies — the shared TCP pool must NOT attach Browser A's Set-Cookie values!
    client.cookies.clear()
    hdrs_b = session_headers(client)
    r_b = client.get("/api/runtime/cookies", headers=hdrs_b)
    assert r_b.status_code == 200
    assert r_b.json()["cookies"] == "", r_b.json()["cookies"]

    # Browser C sends its own runtime cookie — upstream receives ONLY Browser C's cookie, never A's or B's!
    client.cookies.clear()
    hdrs_c = session_headers(client, extra_cookies="rt_c=gamma")
    r_c = client.get("/api/runtime/cookies", headers=hdrs_c)
    assert r_c.status_code == 200
    assert r_c.json()["cookies"] == "rt_c=gamma", r_c.json()["cookies"]

    # Inspect the pooled client directly: its cookie jar remains strictly empty.
    cached = getattr(client.app.state, runtime_proxy._APP_POOL_ATTR, None)
    assert cached is not None and len(cached[2].cookies) == 0


def test_http_proxy_preserves_content_encoding_and_raw_wire_bytes(client, http_upstream):
    """Brotli/gzip responses from the runtime must keep `Content-Encoding` aligned with raw wire bytes."""
    hdrs = session_headers(client)
    expected_br = bytes.fromhex("1b3200181ca7c39a9f1b1fa1d253ceadae78c4aac5a7056144166144883c00e1c755a8e39805")

    # 1. Upstream Brotli (`br`): inspect the raw wire stream via `iter_raw()` so this passes regardless of
    #    whether an optional Python brotli decoder is installed in the test environment.
    with client.stream("GET", "/api/runtime/encoded-br", headers={**hdrs, "Accept-Encoding": "gzip, deflate, br, zstd"}) as r_br:
        assert r_br.status_code == 200
        assert r_br.headers.get("content-encoding") == "br"
        vary_tokens = {v.strip().lower() for v in (r_br.headers.get("vary") or "").split(",")}
        assert "accept-encoding" in vary_tokens
        assert b"".join(r_br.iter_raw()) == expected_br
        assert runtime_proxy._HTML_BASELINE_CSP in r_br.headers.get_list("content-security-policy")
    assert http_upstream.requests[-1]["headers"].get("accept-encoding") == "gzip, deflate, br, zstd"

    # 2. HEAD on encoded resource preserves `Content-Encoding` with an empty body.
    r_br_head = client.head("/api/runtime/encoded-br", headers={**hdrs, "Accept-Encoding": "br"})
    assert r_br_head.status_code == 200
    assert r_br_head.headers.get("content-encoding") == "br"
    assert r_br_head.content == b""

    # 3. Upstream gzip: proxy streams raw gzip wire bytes + `Content-Encoding: gzip`, which httpx/browsers decode cleanly.
    r_gz = client.get("/api/runtime/encoded-gzip", headers={**hdrs, "Accept-Encoding": "gzip"})
    assert r_gz.status_code == 200
    assert r_gz.headers.get("content-encoding") == "gzip"
    assert r_gz.text == "<!doctype html><html><body>gzip-runtime</body></html>"

    # 4. Malformed upstream response naming `Content-Encoding` in `Connection` fails closed with 502
    #    instead of stripping `Content-Encoding` while streaming raw compressed bytes.
    r_bad_ce = client.get("/api/runtime/encoded-hop-by-hop", headers={**hdrs, "Accept-Encoding": "gzip"})
    assert r_bad_ce.status_code == 502
    assert r_bad_ce.json()["error"]["code"] == "upstream_invalid_response"

    # 5. Caller without `Accept-Encoding`, with blank value, or naming `Accept-Encoding` in `Connection`
    #    receives explicit `identity` upstream on HTTP and never forwards hop-by-hop `Accept-Encoding` on WS.
    scope_no_ae = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [(b"host", b"127.0.0.1:8000")],
    }
    built_no_ae = dict(runtime_proxy.build_upstream_headers(scope_no_ae, "http://127.0.0.1:43773"))
    assert built_no_ae["accept-encoding"] == "identity"

    scope_blank_ae = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [(b"host", b"127.0.0.1:8000"), (b"accept-encoding", b"   ")],
    }
    built_blank_ae = dict(runtime_proxy.build_upstream_headers(scope_blank_ae, "http://127.0.0.1:43773"))
    assert built_blank_ae["accept-encoding"] == "identity"

    scope_conn_ae = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [
            (b"host", b"127.0.0.1:8000"),
            (b"connection", b"accept-encoding"),
            (b"accept-encoding", b"gzip, br"),
        ],
    }
    built_conn_ae = dict(runtime_proxy.build_upstream_headers(scope_conn_ae, "http://127.0.0.1:43773"))
    assert built_conn_ae["accept-encoding"] == "identity"
    assert "connection" not in built_conn_ae

    built_conn_ae_ws = dict(runtime_proxy.build_upstream_headers(scope_conn_ae, "http://127.0.0.1:43773", websocket=True))
    assert "accept-encoding" not in built_conn_ae_ws
    assert "connection" not in built_conn_ae_ws

    scope_with_ae = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [(b"host", b"127.0.0.1:8000"), (b"accept-encoding", b"gzip, br")],
    }
    built_with_ae = dict(runtime_proxy.build_upstream_headers(scope_with_ae, "http://127.0.0.1:43773"))
    assert built_with_ae["accept-encoding"] == "gzip, br"


def test_orchestration_protocol_header_is_strictly_allowlisted(client, http_upstream):
    # Valid numeric version (1..8 digits, trimmed) is forwarded on the live proxy route
    hdrs = session_headers(
        client,
        **{
            "X-Nabla-Engine-Orchestration-Protocol": " 2 ",
            "X-Nabla-Runtime-Base-Url": "https://attacker.example/api/runtime",
            "X-Nabla-Runtime-Remote": "1",
            "X-Nabla-Connection-Key": "nck_forged",
            "X-Nabla-Embed-Secret": "forged-secret",
            "X-Nabla-Connect-Tunnel": "forged-tunnel",
            "X-Nabla-Engine-Relay-Token": "forged-relay",
            "X-Nabla-Engine-Orchestration-Protocol-Extra": "2",
            "Nabla-Engine-Internal": "forged",
        },
    )
    res = client.get("/api/runtime/api/orchestration/shell", headers=hdrs)
    assert res.status_code == 200, res.text
    upstream_hdrs = res.json()["headers"]
    assert upstream_hdrs["x-nabla-engine-orchestration-protocol"] == "2"
    assert upstream_hdrs["x-nabla-runtime-base-url"] == "http://127.0.0.1:8100/api/runtime"
    for stripped in (
        "x-nabla-runtime-remote",
        "x-nabla-connection-key",
        "x-nabla-embed-secret",
        "x-nabla-connect-tunnel",
        "x-nabla-engine-relay-token",
        "x-nabla-engine-orchestration-protocol-extra",
        "nabla-engine-internal",
    ):
        assert stripped not in upstream_hdrs

    # Direct sanitizer checks: invalid/malformed protocol values, cf-*, x-nabla-*, duplicates, and hop-by-hop are dropped
    for bad_val in (b"", b"   ", b"abc", b"-1", b"2.0", b"123456789", b"2, 3", b"2\nx", b"v2"):
        scope = {
            "scheme": "http",
            "client": ("127.0.0.1", 50000),
            "headers": [
                (b"host", b"127.0.0.1:8000"),
                (b"x-nabla-engine-orchestration-protocol", bad_val),
                (b"x-nabla-ingress", b"lan"),
                (b"cf-connecting-ip", b"203.0.113.10"),
            ],
        }
        built = dict(
            runtime_proxy.build_upstream_headers(
                scope,
                "http://127.0.0.1:43773",
                public_base_url="http://127.0.0.1:8000/api/runtime",
                is_remote=False,
            )
        )
        assert "x-nabla-engine-orchestration-protocol" not in built, bad_val
        assert "x-nabla-ingress" not in built
        assert "cf-connecting-ip" not in built

    # Duplicate header only forwards one validated value, never a second smuggled value
    dup_scope = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [
            (b"host", b"127.0.0.1:8000"),
            (b"x-nabla-engine-orchestration-protocol", b"2"),
            (b"x-nabla-engine-orchestration-protocol", b"99"),
        ],
    }
    dup_built = runtime_proxy.build_upstream_headers(dup_scope, "http://127.0.0.1:43773")
    proto_vals = [v for k, v in dup_built if k == "x-nabla-engine-orchestration-protocol"]
    assert proto_vals == ["2"]

    # Naming it in Connection still strips it as hop-by-hop
    hop_scope = {
        "scheme": "http",
        "client": ("127.0.0.1", 50000),
        "headers": [
            (b"host", b"127.0.0.1:8000"),
            (b"connection", b"x-nabla-engine-orchestration-protocol"),
            (b"x-nabla-engine-orchestration-protocol", b"2"),
        ],
    }
    hop_built = dict(runtime_proxy.build_upstream_headers(hop_scope, "http://127.0.0.1:43773"))
    assert "x-nabla-engine-orchestration-protocol" not in hop_built


def test_peer_verification_runs_off_event_loop_with_cancel_cleanup_and_ws_disables_loopback_compression(
    env_root, monkeypatch
):
    # 1. _AsyncOwnedPeerBackend.connect_tcp offloads verify_peer_socket via asyncio.to_thread
    #    and closes the connected stream if cancelled while verification is in flight.
    class FakeStream:
        def __init__(self, label: str) -> None:
            self.label = label
            self.closed = False

        def get_extra_info(self, _key: str):
            return self.label

        async def aclose(self) -> None:
            self.closed = True

    async def _check_peer_offload_and_cancel() -> None:
        loop_tid = threading.get_ident()
        verify_tids: list[int] = []
        backend = runtime_proxy._AsyncOwnedPeerBackend()

        monkeypatch.setattr(
            runtime_proxy,
            "_resolve_loopback_addresses",
            lambda _h, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, ("127.0.0.1", p), "127.0.0.1")],
        )

        ok_stream = FakeStream("ok-sock")

        async def fake_connect_ok(_ip: str, _port: int, **_kw):
            return ok_stream

        def record_tid(sock: Any) -> bool:
            verify_tids.append(threading.get_ident())
            return sock == "ok-sock"

        monkeypatch.setattr(backend._inner, "connect_tcp", fake_connect_ok)
        monkeypatch.setattr(runtime_proxy, "verify_peer_socket", record_tid)
        got = await backend.connect_tcp("127.0.0.1", 43773)
        assert got is ok_stream
        assert len(verify_tids) == 1 and verify_tids[0] != loop_tid

        # Cancellation during verify_peer_socket must close the stream before propagating CancelledError.
        started = threading.Event()
        release = threading.Event()
        cancel_stream = FakeStream("cancel-sock")

        async def fake_connect_cancel(_ip: str, _port: int, **_kw):
            return cancel_stream

        def slow_verify(_sock: Any) -> bool:
            started.set()
            release.wait(timeout=5)
            return True

        monkeypatch.setattr(backend._inner, "connect_tcp", fake_connect_cancel)
        monkeypatch.setattr(runtime_proxy, "verify_peer_socket", slow_verify)
        task = asyncio.create_task(backend.connect_tcp("127.0.0.1", 43773))
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancel_stream.closed is True

    asyncio.run(_check_peer_offload_and_cancel())

    # 2. proxy_websocket disables redundant loopback permessage-deflate compression (`compression=None`).
    async def _check_ws_compression_disabled() -> None:
        captured_kwargs: dict[str, Any] = {}

        class DummySock:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        class FakeUpstreamWS:
            subprotocol = None
            close_code = 1000

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

            async def close(self, code: int = 1000) -> None:
                self.close_code = code

        async def fake_ws_connect(_uri: str, **kwargs: Any):
            captured_kwargs.update(kwargs)
            return FakeUpstreamWS()

        from starlette.websockets import WebSocketState

        class FakeClientWS:
            def __init__(self) -> None:
                self.scope = {
                    "type": "websocket",
                    "client": ("127.0.0.1", 50123),
                    "headers": [(b"host", b"127.0.0.1:8100"), (b"origin", b"http://127.0.0.1:8100")],
                    "raw_path": b"/api/runtime/ws",
                }
                self.headers = {"host": "127.0.0.1:8100", "origin": "http://127.0.0.1:8100"}
                self.url = type("U", (), {"query": ""})()
                self.state = type("S", (), {"nabla_auth": {"kind": "session"}})()
                self.app = type("A", (), {"state": type("AS", (), {})()})()
                self.application_state = WebSocketState.CONNECTED
                self.client_state = WebSocketState.CONNECTED

            async def accept(self, subprotocol=None) -> None:
                return None

            async def receive(self) -> dict[str, Any]:
                await asyncio.sleep(10)
                return {"type": "websocket.disconnect", "code": 1000}

            async def close(self, code: int = 1000) -> None:
                self.application_state = WebSocketState.DISCONNECTED
                return None

        import websockets.asyncio.client as ws_client

        monkeypatch.setenv(runtime_proxy.PROXY_TARGET_ENV, "http://127.0.0.1:43773")
        monkeypatch.setattr(runtime_proxy, "_connect_verified_loopback_socket", lambda *_a, **_kw: DummySock())
        monkeypatch.setattr(ws_client, "connect", fake_ws_connect)
        await runtime_proxy.proxy_websocket(FakeClientWS(), "ws")
        assert "compression" in captured_kwargs and captured_kwargs["compression"] is None

    asyncio.run(_check_ws_compression_disabled())
