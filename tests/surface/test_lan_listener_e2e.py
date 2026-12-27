"""사무실 LAN 파일럿 LP1 - **리스너부터 백엔드까지** 실제로 이어서 잰다.

클라이언트(원시 TLS 소켓) → 실제 `vite preview`(`frontend/lan/` 의 설정, `127.0.0.2` 에서 HTTPS) → 실제 `create_app()`(uvicorn 스레드, 루프백 임시 포트). 리스너 층의 거절(금지 머리 · 낯선 Host ·
낯선 Origin · `/api` 밖 · WS 업그레이드)과 통과한 요청에 붙는 신호, 백엔드 층의 "자격이 아니다"를 한 사슬로 보고, **거절한 요청이 백엔드까지 가지 않았는지**를 기록기(`Recorder`)로 센다.
한 번 돌린 요청 묶음의 결과를 시험들이 나눠 판정한다(vite 를 요청마다 띄우지 않는다). 도구(node · vite · openssl)가 없으면 skip, CI 의 프런트 단계에서는 실패다.

**tailnet 모드(LP2, D482)** 는 맨 아래 절이다 - tailscaled 를 흉내 내는 평문 클라이언트(tailscaled 가 붙이는 머리 그대로) → 실제 `vite preview`(tailnet 모드, `127.0.0.1` 의 임시 포트, 평문) →
실제 `create_app()`. 백엔드가 받는 전달 · 신원 머리가 정확히 표식 · XFF · proto 와 (있으면) `X-Nabla-Tailnet-Login` 뿐인지, tailscaled 의 모양이 아닌 요청 · MCP 경로가 백엔드에 닿지 않는지,
TLS 가 없는지, 위조를 겪은 뒤에도 살아 있는지를 잰다. 진짜 tailscale · tailnet 은 쓰지 않는다.

실제 소켓은 루프백 임시 포트와 `127.0.0.2` 뿐이다 - 외부 네트워크 · 상주 포트(8000 · 5173 · 5443 · 8790)는 쓰지 않는다.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from _lan_stack import (FRONTEND, LAN_BIND, LAN_HOST, WS_KEY, Recorder, Served, build_app, free_port, make_certificate, raw_http, raw_upgrade, require_tools,
                        run_probe)
from backend import ingress

pytestmark = pytest.mark.no_api_auth
REQUIRED = bool(os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"))      # CI 의 프런트 단계에서는 도구 부재가 skip 이 아니라 실패다
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
FETCH = [("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Dest", "empty")]
#: 클라이언트가 보낼 수 있는 모든 전달 · 신원 · 열쇠 머리 - 리스너가 값을 보지 않고 요청째 거절해야 한다
SPOOFS = ["X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port", "Forwarded", "X-Real-IP", "Via", "Tailscale-User-Login",
          "Tailscale-Funnel-Request", "CF-Connecting-IP", "CF-Ray", "X-Original-URL", "Ngrok-Trace-Id", "X-Nabla-Ingress", "X-Nabla-Connection-Key",
          "X-Nabla-Approval-Key", "X-Nabla-Memory-Key", "X-Nabla-Hook-Key", "X-Nabla-Anything"]
BAD_PATHS = {"mcp_registry": "/api/mcp/servers", "mcp_registry_upper": "/api/MCP/servers", "mcp_encoded": "/api/%6dcp/servers",
             "dot_dot": "/api/../mcp", "dot_dot_encoded": "/api/%2e%2e/mcp", "double_slash": "/api//runs", "backslash": "/api/runs/%5cx",
             "api_prefix_only": "/apix/runs", "api_prefix_dash": "/api-docs/x"}
OUTSIDE_API = {"health": "/health", "openapi": "/openapi.json", "docs": "/docs", "redoc": "/redoc", "mcp": "/mcp", "mcp_sub": "/mcp/x"}
#: 기본 uvicorn(proxy headers 켬, 신뢰 주소 127.0.0.1) · `--no-proxy-headers` · 잘못된 설정(모든 주소를 믿는다) - 판정은 셋 어디서도 원시 머리와 TCP 상대로 한다
VARIANTS = {"default": {}, "no_proxy_headers": {"proxy_headers": False}, "trust_every_proxy": {"forwarded_allow_ips": "*"}}
MINI = ["screen", "status", "bearer", "login", "bootstrap", "cookie", "ws_none", "ws_token"]


@dataclass
class Chain:
    port: int
    backend_port: int
    results: dict[str, dict[str, Any]]
    seen: list[dict[str, Any]]
    cookie: str = ""
    started: bool = True
    ids: list[str] = field(default_factory=list)

    def reached(self, request_id: str) -> list[dict[str, Any]]:
        """그 요청 때문에 백엔드가 실제로 받은 요청들 - `X-Probe` 로 가른다."""
        return [row for row in self.seen if dict(row["headers"]).get("x-probe") == request_id]

    def status(self, request_id: str) -> int | None:
        return self.results[request_id].get("status")

    def body(self, request_id: str) -> Any:
        try:
            return json.loads(self.results[request_id].get("body") or "")
        except ValueError:
            return None


_CACHE: dict[str, Chain] = {}


@pytest.mark.parametrize("mode", ["lan", "tailnet"])
@pytest.mark.parametrize("color", [False, True], ids=["no-color", "force-color"])
def test_proxy_connection_errors_never_log_callback_secrets(tmp_path, monkeypatch, mode, color):
    """실제 Vite 의 프록시가 닫힌 백엔드에서 실패해도 Google · 앱 OAuth 콜백의 query 와 오류 객체는 logger 로 나가지 않는다. HTTP · WS 와 두 모드를 무색 · 강제 색상 환경에서 잰다."""
    monkeypatch.delenv("NO_COLOR" if color else "FORCE_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR" if color else "NO_COLOR", "1")
    node = require_tools(REQUIRED)
    port = free_port("127.0.0.1")
    host = "listener.example.ts.net" if mode == "tailnet" else f"{LAN_HOST}:{port}"
    origin = f"https://{host}"
    forwarding = [("X-Forwarded-Host", host), ("X-Forwarded-Proto", "https"), ("X-Forwarded-For", "100.64.0.8")] if mode == "tailnet" else []
    query = "?code=PLANTED_CALLBACK_CODE&state=PLANTED_CALLBACK_STATE&error_description=PLANTED_CALLBACK_ERROR"
    requests = [{"id": name, "kind": "plain" if mode == "tailnet" else "tls", "raw": raw_http("GET", path + query, host, forwarding)}
                for name, path in (("google", "/api/auth/callback"), ("app", "/api/apps/oauth/callback"))]
    requests.append({"id": "ws", "kind": "plain" if mode == "tailnet" else "tls",
                     "raw": raw_upgrade("/api/auth/callback" + query, host, [("Origin", origin), *forwarding])})
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<p>listener test</p>", encoding="utf-8")
    tls = {}
    if mode == "lan":
        cert, key = make_certificate(tmp_path)
        tls = {"cert": str(cert), "key": str(key)}
    # 소켓을 붙잡되 listen 하지 않아 다른 프로세스가 포트를 차지하는 경합 없이 연결 거절을 만든다.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        out = run_probe(tmp_path, node, {"mode": mode, "bind": "127.0.0.1", "port": port, "backendPort": unavailable.getsockname()[1],
                                       "hostnames": [host.split(":")[0]], "origins": [origin], "dist": str(dist), "captureLogs": True,
                                       "requests": requests, **tls})
    # Vite 의 프록시가 닿지 못한 백엔드에 내는 답이다 - Vite+ 코어(Vite 8)는 502, 옛 Vite 6 은 500 이었다.
    assert out["started"] and out["results"]["google"]["status"] == out["results"]["app"]["status"] == 502
    assert len(out["logs"]) >= len(requests)
    assert all(row == {"message": "The listener could not reach the backend.", "options": {"timestamp": True}} for row in out["logs"])
    assert "PLANTED_CALLBACK_" not in json.dumps(out)


@pytest.mark.parametrize("prefix", ["http proxy error", "ws proxy error", "ws proxy socket error"])
def test_proxy_logger_redacts_each_colored_error_and_keeps_other_errors(tmp_path, monkeypatch, prefix):
    """실제 picocolors 의 ANSI 접두를 강제로 켜서 세 오류 갈래를 각각 잰다. WS 소켓 오류는 운영 소켓의 타이밍에 기대지 않고 같은 logger 훅으로 보낸다."""
    node = require_tools(REQUIRED)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    source = """
import path from 'node:path'
import { pathToFileURL } from 'node:url'
const load = (relative) => import(pathToFileURL(path.join(process.argv[1], relative)).href)
const { default: colors } = await load('node_modules/picocolors/picocolors.js')
const { lanGuardPlugin } = await load('lan/previewGuard.js')
const logs = []
const logger = { error(message, options) {
  logs.push({ message, options, errorMessage: options?.error?.message, errorStack: options?.error?.stack })
} }
lanGuardPlugin({ hostnames: [], origins: [] }).configResolved({ logger })
for (const callback of ['/api/auth/callback', '/api/apps/oauth/callback']) {
  const url = callback + '?code=PLANTED_CALLBACK_CODE&state=PLANTED_CALLBACK_STATE&error_description=PLANTED_CALLBACK_ERROR'
  const error = new Error('Backend connection failed for ' + url)
  const heading = process.argv[2] + ':' + (process.argv[2] === 'http proxy error' ? ' ' + url : '')
  logger.error(colors.red(heading) + '\\n' + error.stack, { timestamp: true, error })
}
const options = { error: new Error('Unrelated build failure') }
const message = 'The build could not be completed.'
logger.error(message, options)
const other = logs.pop()
console.log(JSON.stringify({
  colored: colors.isColorSupported && colors.red('http proxy error:').startsWith('\\u001b[31m'),
  logs,
  passthrough: other.message === message && other.options === options,
}))
"""
    done = subprocess.run([node, "--input-type=module", "-e", source, str(FRONTEND), prefix],
                          capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["colored"] is True and out["passthrough"] is True
    assert out["logs"] == [{"message": "The listener could not reach the backend.", "options": {"timestamp": True}}] * 2
    assert "PLANTED_CALLBACK_" not in json.dumps(out)


def build_requests(port: int, cookie: str) -> dict[str, dict[str, str]]:
    host, origin = f"{LAN_HOST}:{port}", f"https://{LAN_HOST}:{port}"
    requests: dict[str, dict[str, str]] = {}

    def add(request_id, method="GET", target="/api/lan-probe", *, headers=(), body="", host=host, upgrade=False, kind="tls"):
        marked = [*headers, ("X-Probe", request_id)]
        raw = raw_upgrade(target, host, marked) if upgrade else raw_http(method, target, host, marked, body)
        requests[request_id] = {"id": request_id, "raw": raw, "kind": kind}

    add("screen", target="/")
    add("plain", target="/", kind="plain")
    add("status", target="/api/auth/status")
    add("bearer", headers=[("Authorization", f"Bearer {TOKEN}")])
    add("login", "POST", "/api/auth/login", headers=[("Origin", origin)], body=json.dumps({"token": TOKEN}))
    add("bootstrap", "POST", "/api/auth/bootstrap", headers=[("Origin", origin), *FETCH], body="{}")
    add("cookie", headers=[("Cookie", cookie)])
    add("ws_none", target="/api/lan-probe/stream", headers=[("Origin", origin)], upgrade=True)
    add("ws_cookie", target="/api/lan-probe/stream", headers=[("Origin", origin), ("Cookie", cookie)], upgrade=True)
    add("ws_token", target="/api/lan-probe/stream", headers=[("Origin", origin), ("Authorization", f"Bearer {TOKEN}")], upgrade=True)
    for name in SPOOFS:
        add(f"spoof:{name}", headers=[(name, "1.2.3.4")])
        add(f"spoof_ws:{name}", target="/api/lan-probe/stream", headers=[("Origin", origin), (name, "1.2.3.4")], upgrade=True)
    add("spoof_empty_value", headers=[("X-Forwarded-For", "")])
    # `Connection` 에 이름을 적으면 앞선 프록시가 그 머리를 떼는 hop-by-hop 규칙 - 리스너가 붙이는 신호 셋이 이 길로 사라지면 안 된다
    add("hop_by_hop_names_the_signals", target="/api/auth/status",
        headers=[("Connection", "keep-alive, X-Nabla-Ingress, X-Forwarded-For, X-Forwarded-Proto")])
    for label, bad in {"evil": f"evil.invalid:{port}", "no_port": LAN_HOST, "other_port": f"{LAN_HOST}:9999", "loopback": "localhost:5173",
                       "ip_literal": f"{LAN_BIND}:{port}", "userinfo": f"user@{LAN_HOST}:{port}", "missing": None}.items():
        add(f"host:{label}", host=bad)
        add(f"host_ws:{label}", target="/api/lan-probe/stream", host=bad, headers=[("Origin", origin)], upgrade=True)
    add("host:duplicate", headers=[("Host", host)])
    add("host:uppercase_is_fine", host=f"{LAN_HOST.upper()}:{port}")
    for label, bad in {"dev": "http://localhost:5173", "loopback_ip": "http://127.0.0.1:5173", "evil": "https://evil.example", "null": "null",
                       "other_port": f"https://{LAN_HOST}:9999", "case": f"https://{LAN_HOST.upper()}:{port}"}.items():
        add(f"origin:{label}", "POST", "/api/auth/bootstrap", headers=[("Origin", bad), *FETCH], body="{}")
        add(f"origin_ws:{label}", target="/api/lan-probe/stream", headers=[("Origin", bad)], upgrade=True)
    add("origin:duplicate", headers=[("Origin", origin), ("Origin", origin)])
    for label, target in {**BAD_PATHS, **{f"outside:{key}": value for key, value in OUTSIDE_API.items()}}.items():
        add(f"path:{label}", target=target)
        add(f"path_ws:{label}", target=target, headers=[("Origin", origin)], upgrade=True)
    add("path:api_root_ok", target="/api/lan-probe")
    add("plain_upgrade_not_websocket", target="/api/lan-probe", headers=[("Upgrade", "h2c"), ("Connection", "Upgrade")])
    # `Expect: 100-continue` - Node 는 이 머리가 있으면 머리 덩어리를 요청 생성자에서 이미 내보낸다. 프록시 이벤트에 신호를 걸던 첫 판은 HTTP 요청이 신호 없이 나갔고(`proxyReq` 가 안 나온다)
    # WS 에서는 이벤트 안의 `setHeader` 가 던져 리스너 프로세스가 죽었다(D473, 독립 리뷰 1회차). 신호는 문이 `req.headers` 에 쓰므로 `Expect` 가 있어도 같아야 한다.
    add("expect_status", target="/api/auth/status", headers=[("Expect", "100-continue")])
    add("expect_login", "POST", "/api/auth/login", headers=[("Origin", origin), ("Expect", "100-continue")], body=json.dumps({"token": TOKEN}))
    add("expect_ws", target="/api/lan-probe/stream", headers=[("Origin", origin), ("Expect", "100-continue")], upgrade=True)
    add("expect_other_value", target="/api/auth/status", headers=[("Expect", "x-unknown-expectation")])
    # 몸통을 선언했거나 GET 이 아닌 업그레이드는 열기 핸드셰이크가 아니다. Node 는 이것도 'upgrade' 로 넘기고 프록시는 몸통 없이 백엔드로 보내 백엔드가 남은 바이트를 기다리며 매달렸다 -
    # 리스너가 바로 400 으로 거절한다.
    stream = "/api/lan-probe/stream"
    handshake = [("Origin", origin), ("Upgrade", "websocket"), ("Connection", "Upgrade"), ("Sec-WebSocket-Key", WS_KEY), ("Sec-WebSocket-Version", "13")]
    requests["ws_with_body"] = {"id": "ws_with_body", "kind": "tls", "raw": raw_http("GET", stream, host, [*handshake, ("X-Probe", "ws_with_body")], "hello", close=False)}
    requests["ws_post"] = {"id": "ws_post", "kind": "tls", "raw": raw_http("POST", stream, host, [*handshake, ("X-Probe", "ws_post")], "hello", close=False)}
    requests["ws_chunked"] = {"id": "ws_chunked", "kind": "tls",
                              "raw": raw_http("GET", stream, host, [*handshake, ("Transfer-Encoding", "chunked"), ("X-Probe", "ws_chunked")], close=False) + "0\r\n\r\n"}
    # 연결을 닫지 말라는(keep-alive) 요청도 거절 응답은 `Connection: close` 로 끝난다 - 읽지 않은 본문이 다음 요청으로 번지지 않게. (요청이 `Connection: close` 면 Node 가 알아서 닫으므로 이 시험만 이 헤더를 잰다.)
    requests["spoof_keepalive"] = {"id": "spoof_keepalive", "kind": "tls", "raw": raw_http("GET", "/api/lan-probe", host, [("X-Forwarded-For", "1.2.3.4"), ("X-Probe", "spoof_keepalive")], close=False)}
    add("alive_at_the_end", target="/api/auth/status")           # 위의 위조 · 거절 · Expect 요청을 모두 겪은 뒤에도 리스너가 살아서 답한다 - 하나라도 프로세스를 죽였다면 여기서 보인다
    return requests


def chain_for(variant: str, tmp_path, monkeypatch) -> Chain:
    """요청 묶음을 한 번 돌려 캐시한다. 첫 시험의 tmp · 봉인 안에서 돌고, 끝나면 백엔드 · 리스너는 모두 내려가 있다."""
    if variant in _CACHE:
        return _CACHE[variant]
    node = require_tools(REQUIRED)
    port = free_port()
    cert, key = make_certificate(tmp_path)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<!doctype html><title>lan listener test</title><p>screen</p>", encoding="utf-8")
    (tmp_path / "data").mkdir()
    origin = f"https://{LAN_HOST}:{port}"
    app = build_app(tmp_path, monkeypatch, origin)
    store = app.state.api_auth
    cookie = f"{store.cookie_name}={store.bootstrap('probe')}"          # 이 PC 의 `local_ui` 세션 - LAN 에서는 자격이 아니어야 한다
    recorder = Recorder(app)
    requests = build_requests(port, cookie)
    if variant != "default":
        requests = {key: value for key, value in requests.items() if key in MINI}
    with Served(recorder, **VARIANTS[variant]) as backend:
        report = run_probe(tmp_path, node, {
            "root": str(tmp_path), "dist": str(tmp_path / "dist"), "cert": str(cert), "key": str(key), "port": port, "backendPort": backend.port,
            "origins": [origin], "requests": list(requests.values())})
    assert report["started"], report
    chain = Chain(port=port, backend_port=backend.port, results=report["results"], seen=list(recorder.seen), cookie=cookie, ids=list(requests))
    _CACHE[variant] = chain
    return chain


@pytest.fixture
def chain(tmp_path, monkeypatch) -> Chain:
    return chain_for("default", tmp_path, monkeypatch)


# ── 화면 · HTTPS ──────────────────────────────────────────────────────────────────────────────
def test_listener_serves_the_built_screen_over_https_and_never_plain_http(chain):
    assert chain.status("screen") == 200 and "lan listener test" in chain.results["screen"]["body"]
    assert chain.reached("screen") == []                                      # 화면은 리스너가 낸다 - 백엔드는 모른다
    headers = chain.results["screen"]["headers"]
    assert (headers.get("content-security-policy"), headers.get("x-frame-options")) == ("frame-ancestors 'none'", "DENY")      # 남의 틀에 들지 않는다
    plain = chain.results["plain"]
    assert plain.get("status") is None or plain["status"] >= 400, plain       # 평문으로 같은 포트에 말을 걸어도 화면이 나오지 않는다
    assert chain.reached("plain") == []


# ── 통과한 요청에 붙는 신호 ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("variant", list(VARIANTS))
def test_listener_stamps_exactly_three_headers_and_the_backend_sees_a_lan_request(variant, tmp_path, monkeypatch):
    chain = chain_for(variant, tmp_path, monkeypatch)
    assert chain.status("status") == 200 and chain.body("status") == {"authenticated": False, "via": None, "remote": True}
    (row,) = chain.reached("status")
    heads = [name for name, _ in row["headers"]]
    values = dict(row["headers"])
    assert values[ingress.MARKER] == "lan" and values["x-forwarded-proto"] == "https"
    assert heads.count("x-forwarded-for") == 1 and heads.count(ingress.MARKER) == 1 and heads.count("x-forwarded-proto") == 1
    assert ingress._is_address(values["x-forwarded-for"]) and "," not in values["x-forwarded-for"]
    assert values["host"] == f"127.0.0.1:{chain.backend_port}"                # changeOrigin - 백엔드의 Host 허용목록을 지난다
    extras = [name for name in heads if name.startswith(("x-forwarded-", "x-nabla-", "tailscale-", "cf-", "x-original-")) and name not in
              {ingress.MARKER, "x-forwarded-for", "x-forwarded-proto"}]
    assert extras == [] and not {"forwarded", "x-real-ip", "via"} & set(heads)
    if variant != "trust_every_proxy":                                          # 모든 주소를 믿는 설정이면 uvicorn 이 상대를 XFF 로 바꾼다 - 판정은 머리라 같다
        assert row["client"][0] == ingress.LISTENER_SOURCE                     # 둘째 분류 입력: 리스너의 출발 주소가 TCP 상대로 보인다
    assert chain.results["status"]["headers"].get("access-control-allow-origin") is None


@pytest.mark.parametrize("request_id", ["ws_none", "ws_cookie", "ws_token"])
def test_websocket_upgrades_carry_the_three_headers_too(chain, request_id):
    """WS 는 connect 미들웨어를 지나지 않고 `upgradeGate` 가 신호를 쓴다 - 백엔드가 본 업그레이드 요청에도 표식 · XFF · proto 가 하나씩 있고 출발 주소가 `127.0.0.2` 다.
    (표식이 빠져도 출발 주소 때문에 거절은 되므로, 거절 시험만으로는 신호가 안 붙는 고장을 알 수 없다.)"""
    (row,) = chain.reached(request_id)
    names = [name for name, _ in row["headers"]]
    assert row["type"] == "websocket"
    assert names.count(ingress.MARKER) == names.count("x-forwarded-for") == names.count("x-forwarded-proto") == 1
    assert row["client"][0] == ingress.LISTENER_SOURCE and dict(row["headers"])["host"] == f"127.0.0.1:{chain.backend_port}"


# ── `Expect: 100-continue` (D473, 독립 리뷰 1회차) ─────────────────────────────────────────────────
def test_an_expect_continue_request_still_carries_the_listener_headers(chain):
    """하네스는 중간 응답 100 을 건너뛰고 최종 응답을 읽는다. 예전에는 `Expect` 요청이 신호 없이 백엔드로 가서 403 "Forwarded headers are not allowed" 가 되었다(출발 주소 방어가 막아 우회는 아니었다)."""
    assert chain.status("expect_status") == 200 and chain.body("expect_status") == {"authenticated": False, "via": None, "remote": True}
    (row,) = chain.reached("expect_status")
    names = [name for name, _ in row["headers"]]
    assert names.count(ingress.MARKER) == names.count("x-forwarded-for") == names.count("x-forwarded-proto") == 1
    assert row["client"][0] == ingress.LISTENER_SOURCE
    # 본문이 있는 POST 도 같다 - 답은 위조 거절 문장이 아니라 백엔드 자신의 "LAN 은 로그인할 수 없다" 이고 세션을 주지 않는다
    login = chain.results["expect_login"]
    assert login["status"] == 403 and chain.body("expect_login") == {"detail": ingress.SIGN_IN} and "set-cookie" not in login["headers"]
    (sent,) = chain.reached("expect_login")
    names = [name for name, _ in sent["headers"]]
    assert names.count(ingress.MARKER) == names.count("x-forwarded-for") == names.count("x-forwarded-proto") == 1


def test_a_websocket_upgrade_with_expect_is_refused_by_the_backend_and_does_not_kill_the_listener(chain):
    """예전에는 `proxyReqWs` 안의 `setHeader` 가 ERR_HTTP_HEADERS_SENT 를 던져 리스너 프로세스가 종료 코드 1 로 죽었다 - 허용된 Host 의 LAN 클라이언트 하나가 요청 하나로 리스너를 내릴 수 있었다."""
    assert chain.status("expect_ws") == 403                                    # 백엔드의 WS handshake 거절(LAN 은 자격이 없다)
    (row,) = chain.reached("expect_ws")
    names = [name for name, _ in row["headers"]]
    assert row["type"] == "websocket" and row["client"][0] == ingress.LISTENER_SOURCE
    assert names.count(ingress.MARKER) == names.count("x-forwarded-for") == names.count("x-forwarded-proto") == 1


@pytest.mark.parametrize("request_id", ["ws_with_body", "ws_post", "ws_chunked"])
def test_an_upgrade_that_is_not_a_bodiless_get_is_refused_at_the_listener(chain, request_id):
    """Node 는 몸통을 선언한 업그레이드와 GET 이 아닌 업그레이드도 'upgrade' 로 넘긴다. 예전에는 프록시가 몸통 없이 백엔드로 보내 백엔드가 남은 바이트를 기다리며 연결이 응답 없이 매달렸다."""
    assert chain.status(request_id) == 400 and chain.body(request_id) == {"detail": "Upgrade not allowed"}
    assert chain.reached(request_id) == []


def test_an_unknown_expectation_is_answered_417_by_the_listener_and_never_reaches_the_backend(chain):
    assert chain.status("expect_other_value") == 417 and chain.reached("expect_other_value") == []


def test_the_listener_still_answers_after_every_hostile_request(chain):
    assert chain.status("alive_at_the_end") == 200 and chain.body("alive_at_the_end")["remote"] is True


def test_a_connection_header_cannot_make_the_listener_drop_its_signals(chain):
    request_id = "hop_by_hop_names_the_signals"
    assert chain.status(request_id) == 200 and chain.body(request_id)["remote"] is True        # 백엔드가 여전히 LAN 요청으로 본다
    (row,) = chain.reached(request_id)
    names = [name for name, _ in row["headers"]]
    assert names.count(ingress.MARKER) == names.count("x-forwarded-for") == names.count("x-forwarded-proto") == 1
    assert row["client"][0] == ingress.LISTENER_SOURCE                                           # 헤더를 다 떼도 출발 주소는 남는다


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_credentials_are_not_credentials_through_the_listener(variant, tmp_path, monkeypatch):
    chain = chain_for(variant, tmp_path, monkeypatch)
    assert chain.status("bearer") == 401                                       # 올바른 기계 토큰
    assert chain.status("cookie") == 401                                       # 이 PC 의 `local_ui` 세션 쿠키
    login = chain.results["login"]
    assert login["status"] == 403 and chain.body("login") == {"detail": ingress.SIGN_IN} and "set-cookie" not in login["headers"]
    boot = chain.results["bootstrap"]
    assert boot["status"] == 403 and chain.body("bootstrap") == {"detail": ingress.SIGN_IN} and "set-cookie" not in boot["headers"]
    for request_id in ("ws_none", "ws_token"):
        assert chain.status(request_id) == 403, request_id                      # WS handshake 거절
    for request_id in ("bearer", "cookie", "login", "bootstrap", "ws_none", "ws_token"):
        assert len(chain.reached(request_id)) == 1                              # 백엔드까지는 갔고 거기서 닫혔다 - 리스너 층이 아니라 백엔드 층의 거절이다
    # 자격 머리가 **백엔드에 닿았는데도** 거절당했다는 증거 - 리스너가 머리를 떼어도 같은 401 이 나오므로 상태 코드만으로는 구분되지 않는다
    assert dict(chain.reached("bearer")[0]["headers"])["authorization"] == f"Bearer {TOKEN}"
    assert dict(chain.reached("cookie")[0]["headers"])["cookie"] == chain.cookie
    assert dict(chain.reached("ws_token")[0]["headers"])["authorization"] == f"Bearer {TOKEN}"


def test_ws_cookie_is_refused_too(chain):
    assert chain.status("ws_cookie") == 403 and len(chain.reached("ws_cookie")) == 1
    assert dict(chain.reached("ws_cookie")[0]["headers"])["cookie"] == chain.cookie                  # 쿠키가 백엔드에 닿았는데도 거절당했다


# ── 위조는 리스너에서 거절하고 백엔드까지 가지 않는다 ──────────────────────────────────────────────────
@pytest.mark.parametrize("name", SPOOFS)
def test_listener_rejects_each_forged_forwarding_identity_or_key_header(chain, name):
    http, ws = f"spoof:{name}", f"spoof_ws:{name}"
    assert chain.status(http) == 403 and chain.body(http) == {"detail": "Forwarded headers are not allowed"}
    assert chain.status(ws) == 403                                              # WS handshake 거절 - 101 이 아니다
    assert chain.reached(http) == [] and chain.reached(ws) == []                # 지우고 계속한 것이 아니라 요청째 거절했다


@pytest.mark.parametrize("request_id,status_line", [
    ("spoof:X-Forwarded-For", "HTTP/1.1 403 Forbidden"), ("spoof_ws:Via", "HTTP/1.1 403 Forbidden"), ("host:evil", "HTTP/1.1 403 Forbidden"),
    ("origin:evil", "HTTP/1.1 403 Forbidden"), ("path:mcp_registry", "HTTP/1.1 404 Not Found"), ("path_ws:mcp_registry", "HTTP/1.1 404 Not Found"),
    ("ws_with_body", "HTTP/1.1 400 Bad Request"), ("plain_upgrade_not_websocket", "HTTP/1.1 400 Bad Request"),
])
def test_a_refusal_from_the_listener_is_a_complete_json_response(chain, request_id, status_line):
    """HTTP 문(`reply`)과 업그레이드 문(`refuseSocket`) 둘 다 - 상태줄의 이유, JSON, 캐시 금지, 연결 닫기(읽지 않은 본문이 다음 요청으로 번지지 않게), 맞는 길이."""
    result = chain.results[request_id]
    headers = result["headers"]
    assert result["statusLine"] == status_line, result
    assert headers["content-type"] == "application/json" and headers["cache-control"] == "no-store" and headers["connection"] == "close", headers
    assert int(headers["content-length"]) == len(result["body"].encode("utf-8")) and isinstance(chain.body(request_id), dict)


def test_a_refused_keep_alive_request_still_closes_the_connection(chain):
    result = chain.results["spoof_keepalive"]
    assert result["status"] == 403 and result["headers"]["connection"] == "close" and not result.get("timeout"), result
    assert chain.reached("spoof_keepalive") == []


def test_listener_rejects_a_forged_header_even_when_its_value_is_empty(chain):
    assert chain.status("spoof_empty_value") == 403 and chain.reached("spoof_empty_value") == []


@pytest.mark.parametrize("label", ["evil", "no_port", "other_port", "loopback", "ip_literal", "userinfo", "missing"])
def test_listener_rejects_an_unregistered_host(chain, label):
    assert chain.status(f"host:{label}") in {400, 403}, chain.results[f"host:{label}"]
    assert chain.status(f"host_ws:{label}") in {400, 403}
    assert chain.reached(f"host:{label}") == [] and chain.reached(f"host_ws:{label}") == []


def test_listener_rejects_a_duplicate_host_and_accepts_the_name_in_any_case(chain):
    assert chain.status("host:duplicate") in {400, 403} and chain.reached("host:duplicate") == []
    assert chain.status("host:uppercase_is_fine") == 401 and len(chain.reached("host:uppercase_is_fine")) == 1


@pytest.mark.parametrize("label", ["dev", "loopback_ip", "evil", "null", "other_port", "case"])
def test_listener_rejects_a_foreign_origin_including_the_loopback_dev_origin(chain, label):
    """루프백 dev 출처(`http://localhost:5173`)는 백엔드 가드의 허용 목록에도 있다 - LAN 리스너가 먼저 거절해야 한다."""
    assert chain.status(f"origin:{label}") == 403 and chain.body(f"origin:{label}") == {"detail": "Origin not allowed on this network"}
    assert chain.status(f"origin_ws:{label}") == 403
    assert chain.reached(f"origin:{label}") == [] and chain.reached(f"origin_ws:{label}") == []


def test_listener_rejects_a_duplicate_origin(chain):
    assert chain.status("origin:duplicate") == 403 and chain.reached("origin:duplicate") == []


# ── 넘기는 경로는 `/api` 의 허용 목록뿐 ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("label", list(BAD_PATHS))
def test_listener_never_forwards_a_path_outside_the_allowed_api_set(chain, label):
    assert chain.status(f"path:{label}") == 404 and chain.status(f"path_ws:{label}") == 404
    assert chain.reached(f"path:{label}") == [] and chain.reached(f"path_ws:{label}") == []


@pytest.mark.parametrize("key", list(OUTSIDE_API))
def test_listener_answers_404_outside_api_and_never_forwards(chain, key):
    """`/health` · `/openapi.json` · `/docs` · loopback MCP 전송의 `/mcp` 는 백엔드로 가지 않고 화면(SPA) 파일로 둘러대지도 않는다 - 진짜 404 다(`appType: 'mpa'`)."""
    result = chain.results[f"path:outside:{key}"]
    assert result["status"] == 404 and "lan listener test" not in str(result.get("body", "")), result
    assert chain.reached(f"path:outside:{key}") == []
    assert chain.status(f"path_ws:outside:{key}") == 404 and chain.reached(f"path_ws:outside:{key}") == []


def test_listener_forwards_a_plain_api_request_and_refuses_a_non_websocket_upgrade(chain):
    assert chain.status("path:api_root_ok") == 401 and len(chain.reached("path:api_root_ok")) == 1
    assert chain.status("plain_upgrade_not_websocket") in {400, 403} and chain.reached("plain_upgrade_not_websocket") == []


# ── 시작을 거절한다 ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("override", [{"host": "0.0.0.0"}, {"host": "::"}, {"https": False}, {"strictPort": False}, {"port": 1}])
def test_listener_refuses_to_start_when_the_command_line_overrides_the_config(override, tmp_path):
    node = require_tools(REQUIRED)
    cert, key = make_certificate(tmp_path)
    (tmp_path / "dist").mkdir()
    port = free_port()
    report = run_probe(tmp_path, node, {"dist": str(tmp_path / "dist"), "cert": str(cert), "key": str(key), "port": port, "backendPort": 1,
                                        "origins": [f"https://{LAN_HOST}:{port}"], "override": override, "requests": []})
    assert report["started"] is False and "refuses to start" in report["error"]


# ── tailnet 모드(LP2, D482) - tailscaled 를 흉내 내는 클라이언트 → 진짜 vite preview(127.0.0.1, 평문) → 진짜 create_app() ──────────────────────────
TAILNET_HOST = "pc.example.ts.net"
TAILNET_ORIGIN = f"https://{TAILNET_HOST}"
TAILNET_BIND = "127.0.0.1"
TAILNET_ADDRESS = "100.101.102.103"
TAILNET_USER = "alice@example.test"
IDENTITY = ("Tailscale-User-Login", "Tailscale-User-Name", "Tailscale-User-Profile-Pic", "Tailscale-Headers-Info")
#: tailscaled 의 집합 밖 머리 - 리스너가 값을 보지 않고 요청째 거절해야 한다(`Tailscale-Funnel-Request` 는 Funnel 을 거쳐 온 요청의 표지다)
TAILNET_SPOOFS = ["Tailscale-Funnel-Request", "Tailscale-App-Capabilities", "Tailscale-User-Email", "X-Forwarded-Port", "X-Forwarded-Server", "Forwarded", "X-Real-IP", "Via",
                  "CF-Connecting-IP", "Ngrok-Trace-Id", "X-Original-URL", "X-Nabla-Ingress", "X-Nabla-Tailnet-Login", "X-Nabla-Connection-Key", "X-Nabla-Anything"]
TAILNET_MINI = ["status", "bearer", "login", "ws"]
#: 백엔드까지 가면 안 되는 tailscaled 의 모양 아닌 요청 - (머리, Host)
TAILNET_SHAPES = {
    "direct_local_request": ([], TAILNET_HOST),                                                                   # 리스너 포트에 곧바로 - 전달 머리가 없다
    "forwarded_host_mismatch": (None, TAILNET_HOST),
    "host_upper_case": (None, "PC.example.ts.net"),
    "host_localhost": (None, "localhost:5443"),
    "host_other_port": (None, f"{TAILNET_HOST}:8443"),
    "xff_outside_tailnet": (None, TAILNET_HOST),
    "xff_list": (None, TAILNET_HOST),
    "xff_duplicate": (None, TAILNET_HOST),
    "proto_http": (None, TAILNET_HOST),
    "missing_xff": (None, TAILNET_HOST),
    "missing_forwarded_host": (None, TAILNET_HOST),
    "login_duplicate": (None, TAILNET_HOST),
}
TAILNET_ORIGINS = {"dev": "http://localhost:5173", "null": "null", "other_tailnet_name": "https://other.example.ts.net", "explicit_port": f"{TAILNET_ORIGIN}:443",
                   "upper_case": "https://PC.example.ts.net", "plain_http": f"http://{TAILNET_HOST}"}
TAILNET_PATHS = {"mcp_registry": "/api/mcp/servers", "mcp_encoded": "/api/%6dcp/servers", "health": "/health", "mcp": "/mcp", "openapi": "/openapi.json", "api_prefix": "/apix/runs"}


def tailscaled(*, drop=(), replace=None, extra=()) -> list[tuple[str, str]]:
    """tailscaled(`ipn/ipnlocal/serve.go`)가 리스너로 넘기는 머리 - `Host` 줄은 `raw_http` 가 따로 쓴다(tailscaled 는 원래 Host 를 그대로 넘긴다)."""
    replace = replace or {}
    pairs = [("X-Forwarded-Host", TAILNET_HOST), ("X-Forwarded-Proto", "https"), ("X-Forwarded-For", TAILNET_ADDRESS), ("Tailscale-User-Login", TAILNET_USER),
             ("Tailscale-User-Name", "Alice Example"), ("Tailscale-User-Profile-Pic", ""), ("Tailscale-Headers-Info", "https://tailscale.com/s/serve-headers")]
    return [(name, replace.get(name, value)) for name, value in pairs if name not in drop] + list(extra)


def tailnet_shape_headers(label: str) -> list[tuple[str, str]]:
    host = TAILNET_SHAPES[label][1]
    return {
        "direct_local_request": [],
        "forwarded_host_mismatch": tailscaled(replace={"X-Forwarded-Host": "other.example.ts.net"}),
        "host_upper_case": tailscaled(replace={"X-Forwarded-Host": host}),
        "host_localhost": tailscaled(replace={"X-Forwarded-Host": host}),
        "host_other_port": tailscaled(replace={"X-Forwarded-Host": host}),
        "xff_outside_tailnet": tailscaled(replace={"X-Forwarded-For": "203.0.113.9"}),
        "xff_list": tailscaled(replace={"X-Forwarded-For": f"{TAILNET_ADDRESS}, 100.101.102.104"}),
        "xff_duplicate": tailscaled(extra=[("X-Forwarded-For", TAILNET_ADDRESS)]),
        "proto_http": tailscaled(replace={"X-Forwarded-Proto": "http"}),
        "missing_xff": tailscaled(drop=("X-Forwarded-For",)),
        "missing_forwarded_host": tailscaled(drop=("X-Forwarded-Host",)),
        "login_duplicate": tailscaled(extra=[("Tailscale-User-Login", "mallory@example.test")]),
    }[label]


def build_tailnet_requests(cookie: str) -> dict[str, dict[str, str]]:
    requests: dict[str, dict[str, str]] = {}

    def add(request_id, method="GET", target="/api/lan-probe", *, headers=None, host=TAILNET_HOST, body="", upgrade=False, kind="plain"):
        marked = [*(tailscaled() if headers is None else headers), ("X-Probe", request_id)]
        raw = raw_upgrade(target, host, marked) if upgrade else raw_http(method, target, host, marked, body)
        requests[request_id] = {"id": request_id, "raw": raw, "kind": kind}

    add("screen", target="/")
    add("screen_without_tailscaled", target="/", headers=[])
    add("status", target="/api/auth/status")
    add("status_tagged_device", target="/api/auth/status", headers=tailscaled(drop=IDENTITY))
    add("status_unprintable_login", target="/api/auth/status", headers=tailscaled(replace={"Tailscale-User-Login": "a" * 321}))
    add("status_ipv6", target="/api/auth/status", headers=tailscaled(replace={"X-Forwarded-For": "fd7a:115c:a1e0::5"}))
    add("status_port_443", target="/api/auth/status", host=f"{TAILNET_HOST}:443", headers=tailscaled(replace={"X-Forwarded-Host": f"{TAILNET_HOST}:443"}))
    add("bearer", headers=[*tailscaled(), ("Authorization", f"Bearer {TOKEN}")])
    add("cookie", headers=[*tailscaled(), ("Cookie", cookie)])
    add("login", "POST", "/api/auth/login", headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN)], body=json.dumps({"token": TOKEN}))
    add("write_without_origin", "POST", "/api/lan-probe", body="{}")
    add("write_with_origin", "POST", "/api/lan-probe", headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN)], body="{}")
    add("ws", target="/api/lan-probe/stream", headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN)], upgrade=True)
    add("ws_token", target="/api/lan-probe/stream", headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN), ("Authorization", f"Bearer {TOKEN}")], upgrade=True)
    for name in TAILNET_SPOOFS:
        add(f"spoof:{name}", headers=[*tailscaled(), (name, "?1")])
        add(f"spoof_ws:{name}", target="/api/lan-probe/stream", headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN), (name, "?1")], upgrade=True)
    for label, (_, host) in TAILNET_SHAPES.items():
        add(f"shape:{label}", headers=tailnet_shape_headers(label), host=host)
        add(f"shape_ws:{label}", target="/api/lan-probe/stream", headers=[*tailnet_shape_headers(label), ("Origin", TAILNET_ORIGIN)], host=host, upgrade=True)
    for label, origin in TAILNET_ORIGINS.items():
        add(f"origin:{label}", "POST", "/api/lan-probe", headers=[*tailscaled(), ("Origin", origin)], body="{}")
        add(f"origin_ws:{label}", target="/api/lan-probe/stream", headers=[*tailscaled(), ("Origin", origin)], upgrade=True)
    for label, target in TAILNET_PATHS.items():
        add(f"path:{label}", target=target)
        add(f"path_ws:{label}", target=target, headers=[*tailscaled(), ("Origin", TAILNET_ORIGIN)], upgrade=True)
    add("tls_attempt", target="/api/auth/status", kind="tls")                                     # 평문 리스너에 TLS 로 말을 건다 - TLS 는 tailscaled 가 끝내고 리스너에는 없다
    add("expect_status", target="/api/auth/status", headers=[*tailscaled(), ("Expect", "100-continue")])
    add("hop_by_hop_names_the_signals", target="/api/auth/status",
        headers=[*tailscaled(), ("Connection", "keep-alive, X-Nabla-Ingress, X-Forwarded-For, X-Forwarded-Proto, X-Nabla-Tailnet-Login")])
    add("alive_at_the_end", target="/api/auth/status")                                            # 위조 · 거절을 모두 겪은 뒤에도 리스너가 살아서 답한다
    return requests


def tailnet_chain_for(variant: str, tmp_path, monkeypatch) -> Chain:
    key = f"tailnet:{variant}"
    if key in _CACHE:
        return _CACHE[key]
    node = require_tools(REQUIRED)
    port = free_port(TAILNET_BIND)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<!doctype html><title>tailnet listener test</title><p>screen</p>", encoding="utf-8")
    app = build_app(tmp_path, monkeypatch, TAILNET_ORIGIN, public=True)
    store = app.state.api_auth
    cookie = f"{store.cookie_name}={store.bootstrap('probe')}"          # 이 PC 의 `local_ui` 세션 - tailnet 에서는 자격이 아니어야 한다
    recorder = Recorder(app)
    requests = build_tailnet_requests(cookie)
    if variant != "default":
        requests = {key_: value for key_, value in requests.items() if key_ in TAILNET_MINI}
    with Served(recorder, **VARIANTS[variant]) as backend:
        report = run_probe(tmp_path, node, {"mode": "tailnet", "bind": TAILNET_BIND, "hostnames": [TAILNET_HOST], "origins": [TAILNET_ORIGIN],
                                            "dist": str(tmp_path / "dist"), "port": port, "backendPort": backend.port, "requests": list(requests.values())})
    assert report["started"], report
    chain = Chain(port=port, backend_port=backend.port, results=report["results"], seen=list(recorder.seen), cookie=cookie, ids=list(requests))
    _CACHE[key] = chain
    return chain


@pytest.fixture
def tailnet(tmp_path, monkeypatch) -> Chain:
    return tailnet_chain_for("default", tmp_path, monkeypatch)


def forwarding_heads(row: dict[str, Any]) -> list[str]:
    return sorted(name for name, _ in row["headers"] if name.startswith(("x-forwarded-", "x-nabla-", "tailscale-", "cf-", "x-original-", "ngrok-")) or name in {"forwarded", "x-real-ip", "via"})


SIGNALS = sorted(["x-forwarded-for", "x-forwarded-proto", ingress.MARKER])


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_tailnet_listener_hands_the_backend_only_its_own_signals(variant, tmp_path, monkeypatch):
    """tailscaled 의 머리(`X-Forwarded-Host` · `Tailscale-*`)는 백엔드에 하나도 닿지 않고, 리스너의 신호 - 표식(`tailnet`) · XFF(tailnet 주소) · proto · `X-Nabla-Tailnet-Login` - 만 각각 한 번 간다.
    백엔드는 이것을 원격 요청으로 알아본다(`remote: true`). uvicorn 의 proxy headers 모드 셋 어디서나 같다."""
    chain = tailnet_chain_for(variant, tmp_path, monkeypatch)
    assert chain.status("status") == 200 and chain.body("status") == {"authenticated": False, "via": None, "remote": True}
    (row,) = chain.reached("status")
    values = dict(row["headers"])
    assert forwarding_heads(row) == sorted([*SIGNALS, ingress.TAILNET_LOGIN])
    assert (values[ingress.MARKER], values["x-forwarded-for"], values["x-forwarded-proto"], values[ingress.TAILNET_LOGIN]) == ("tailnet", TAILNET_ADDRESS, "https", TAILNET_USER)
    assert values["host"] == f"127.0.0.1:{chain.backend_port}"                                  # changeOrigin - 백엔드의 Host 허용목록을 지난다
    if variant != "trust_every_proxy":
        assert row["client"][0] == ingress.LISTENER_SOURCE                                        # 리스너의 출발 주소(127.0.0.2)
    assert chain.results["status"]["headers"].get("access-control-allow-origin") is None


def test_tailnet_listener_serves_the_screen_only_to_tailscaled_and_speaks_no_tls(tailnet):
    assert tailnet.status("screen") == 200 and "tailnet listener test" in tailnet.results["screen"]["body"] and tailnet.reached("screen") == []
    assert tailnet.status("screen_without_tailscaled") == 403 and tailnet.reached("screen_without_tailscaled") == []    # 리스너 포트에 곧바로 온 브라우저는 화면도 못 본다
    tls = tailnet.results["tls_attempt"]
    assert tls.get("status") in (None, 400) and tls.get("status") != 200 and tailnet.reached("tls_attempt") == [], tls


def test_tailnet_listener_carries_the_login_only_when_tailscaled_sent_a_printable_one(tailnet):
    for request_id in ("status_tagged_device", "status_unprintable_login"):
        assert tailnet.status(request_id) == 200, request_id
        (row,) = tailnet.reached(request_id)
        assert forwarding_heads(row) == SIGNALS, (request_id, row["headers"])                     # 로그인이 없거나 꼴이 아니면 싣지 않을 뿐 요청은 통과한다
    (ipv6,) = tailnet.reached("status_ipv6")
    assert dict(ipv6["headers"])["x-forwarded-for"] == "fd7a:115c:a1e0::5"
    assert tailnet.status("status_port_443") == 200 and len(tailnet.reached("status_port_443")) == 1


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_credentials_are_not_credentials_through_the_tailnet_listener(variant, tmp_path, monkeypatch):
    chain = tailnet_chain_for(variant, tmp_path, monkeypatch)
    assert chain.status("bearer") == 401 and dict(chain.reached("bearer")[0]["headers"])["authorization"] == f"Bearer {TOKEN}"    # 백엔드까지 갔고 거기서 닫혔다
    login = chain.results["login"]
    assert login["status"] == 403 and chain.body("login") == {"detail": ingress.SIGN_IN} and "set-cookie" not in login["headers"]
    assert chain.status("ws") == 403 and len(chain.reached("ws")) == 1 and chain.reached("ws")[0]["type"] == "websocket"
    if variant == "default":
        assert chain.status("cookie") == 401 and dict(chain.reached("cookie")[0]["headers"])["cookie"] == chain.cookie
        assert chain.status("ws_token") == 403 and len(chain.reached("ws_token")) == 1


def test_a_tailnet_websocket_upgrade_carries_the_listener_signals(tailnet):
    (row,) = tailnet.reached("ws")
    assert row["type"] == "websocket" and forwarding_heads(row) == sorted([*SIGNALS, ingress.TAILNET_LOGIN]) and row["client"][0] == ingress.LISTENER_SOURCE


def test_a_remote_write_through_the_tailnet_listener_needs_the_public_origin(tailnet):
    """리스너는 Origin 없는 요청을 넘기지만(GET 은 Origin 이 없다) 백엔드가 원격의 쓰기에 Origin 을 요구한다. 공개 출처의 쓰기는 거절이 아니라 자격 없음(401)이다."""
    assert tailnet.status("write_without_origin") == 403 and tailnet.body("write_without_origin") == {"detail": ingress.ORIGIN_REFUSED}
    assert len(tailnet.reached("write_without_origin")) == 1                                     # 백엔드 층의 거절이다
    assert tailnet.status("write_with_origin") == 401 and len(tailnet.reached("write_with_origin")) == 1


@pytest.mark.parametrize("name", TAILNET_SPOOFS)
def test_tailnet_listener_refuses_each_header_outside_the_tailscaled_set(tailnet, name):
    http, ws = f"spoof:{name}", f"spoof_ws:{name}"
    assert tailnet.status(http) == 403 and tailnet.body(http) == {"detail": ingress.FORWARD_REFUSED}
    assert tailnet.status(ws) == 403
    assert tailnet.reached(http) == [] and tailnet.reached(ws) == []


@pytest.mark.parametrize("label", list(TAILNET_SHAPES))
def test_tailnet_listener_refuses_what_tailscaled_would_not_send(tailnet, label):
    http, ws = f"shape:{label}", f"shape_ws:{label}"
    # 대문자 Host 는 Vite+ 코어(Vite 8)의 Host 검사가 대소문자를 가려 문보다 먼저 막는다 - 그 답은 JSON 이 아니라 Vite 의 글이다.
    by_vite = label == "host_upper_case" and tailnet.results[http]["body"].startswith("Blocked request. This host")
    assert tailnet.status(http) == 403 and (by_vite or tailnet.body(http)["detail"] in {ingress.FORWARD_REFUSED, "Host not allowed"}), tailnet.results[http]
    assert tailnet.status(ws) == 403
    assert tailnet.reached(http) == [] and tailnet.reached(ws) == []


@pytest.mark.parametrize("label", list(TAILNET_ORIGINS))
def test_tailnet_listener_refuses_every_origin_but_the_public_one(tailnet, label):
    assert tailnet.status(f"origin:{label}") == 403 and tailnet.body(f"origin:{label}") == {"detail": ingress.ORIGIN_REFUSED}
    assert tailnet.status(f"origin_ws:{label}") == 403
    assert tailnet.reached(f"origin:{label}") == [] and tailnet.reached(f"origin_ws:{label}") == []


@pytest.mark.parametrize("label", list(TAILNET_PATHS))
def test_tailnet_listener_never_forwards_mcp_or_paths_outside_api(tailnet, label):
    assert tailnet.status(f"path:{label}") == 404 and tailnet.status(f"path_ws:{label}") == 404
    assert tailnet.reached(f"path:{label}") == [] and tailnet.reached(f"path_ws:{label}") == []


@pytest.mark.parametrize("request_id,status_line", [("spoof:Tailscale-Funnel-Request", "HTTP/1.1 403 Forbidden"), ("shape:host_localhost", "HTTP/1.1 403 Forbidden"),
                                                    ("spoof_ws:Tailscale-Funnel-Request", "HTTP/1.1 403 Forbidden"), ("path:mcp_registry", "HTTP/1.1 404 Not Found")])
def test_a_tailnet_refusal_is_a_complete_json_response(tailnet, request_id, status_line):
    result = tailnet.results[request_id]
    headers = result["headers"]
    assert result["statusLine"] == status_line, result
    assert headers["content-type"] == "application/json" and headers["cache-control"] == "no-store" and headers["connection"] == "close", headers
    assert int(headers["content-length"]) == len(result["body"].encode("utf-8")) and isinstance(tailnet.body(request_id), dict)


def test_the_tailnet_listener_keeps_its_signals_through_expect_and_hop_by_hop_tricks_and_survives(tailnet):
    for request_id in ("expect_status", "hop_by_hop_names_the_signals"):
        assert tailnet.status(request_id) == 200 and tailnet.body(request_id)["remote"] is True, request_id
        (row,) = tailnet.reached(request_id)
        names = [name for name, _ in row["headers"]]
        assert all(names.count(name) == 1 for name in [*SIGNALS, ingress.TAILNET_LOGIN]), (request_id, names)
        assert row["client"][0] == ingress.LISTENER_SOURCE
    assert tailnet.status("alive_at_the_end") == 200 and tailnet.body("alive_at_the_end")["remote"] is True


@pytest.mark.parametrize("override", [{"host": "0.0.0.0"}, {"host": "::"}, {"host": "127.0.0.2"}, {"https": True}, {"strictPort": False}, {"port": 1}])
def test_tailnet_listener_refuses_to_start_when_the_command_line_overrides_the_config(override, tmp_path):
    """tailnet 모드의 바인드 · 포트 · 평문도 설정만 정한다 - 와일드카드 · 다른 루프백 주소 · TLS · 다른 포트는 소켓을 열기 전에 시작 거절이다."""
    node = require_tools(REQUIRED)
    (tmp_path / "dist").mkdir()
    port = free_port(TAILNET_BIND)
    report = run_probe(tmp_path, node, {"mode": "tailnet", "bind": TAILNET_BIND, "hostnames": [TAILNET_HOST], "origins": [TAILNET_ORIGIN], "dist": str(tmp_path / "dist"),
                                        "port": port, "backendPort": 1, "override": override, "requests": []})
    assert report["started"] is False and "refuses to start" in report["error"], report
