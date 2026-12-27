"""Connect의 인증된 호스트 소켓으로만 전달하는 외부 엔진 MCP 입구."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import secrets
from typing import TYPE_CHECKING, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from backend import connect_protocol as cp
from backend.connect_relay.broker import HostOfflineError, SessionLimitError

if TYPE_CHECKING:
    from backend.connect_relay.app import RelayRuntime

_MOUNT = "/v1/devices/{device_id}/engine"
_RESOURCE = "/.well-known/oauth-protected-resource"
_ISSUER = "/.well-known/oauth-authorization-server"
_ROUTES = {
    ("GET", _RESOURCE + _MOUNT + "/mcp"): "resource",
    ("GET", _ISSUER + _MOUNT): "issuer",
    ("GET", _MOUNT + _RESOURCE + "/mcp"): "resource",
    ("GET", _MOUNT + _ISSUER): "issuer",
    ("POST", _MOUNT + "/oauth/mcp/register"): "register",
    ("GET", _MOUNT + "/oauth/mcp/authorize"): "approval",
    ("POST", _MOUNT + "/oauth/mcp/authorize"): "decision",
    ("POST", _MOUNT + "/oauth/mcp/token"): "token",
    ("POST", _MOUNT + "/mcp"): "rpc",
    ("DELETE", _MOUNT + "/mcp"): "terminate",
}
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}


def _registered_name(device: object) -> str:
    """그 컴퓨터가 등록할 때 댄 이름과 운영체제 - 제 이름을 말하지 않는 옛 앱을 위한 이름표다(D870, `cp.COMPUTER_HEADER`)."""
    doc = {"name": str(getattr(device, "name", "") or "")[:120], "platform": str(getattr(device, "platform", "") or "")[:32]}
    return cp.b64url_encode(json.dumps(doc, ensure_ascii=False).encode())


def _bad_request() -> HTTPException:
    return HTTPException(400, "invalid_engine_mcp_request", headers=_HEADERS)


async def _body(request: Request) -> bytes:
    result = bytearray()
    async for chunk in request.stream():
        if len(result) + len(chunk) > cp.ENGINE_MCP_MAX_REQUEST:
            raise HTTPException(413, "engine_mcp_request_too_large")
        result.extend(chunk)
    return bytes(result)


def _fields(data: str) -> dict[str, str]:
    try:
        fields = parse_qs(data, keep_blank_values=True, max_num_fields=32, errors="strict")
    except ValueError as exc:
        raise _bad_request() from exc
    if any(len(values) != 1 for values in fields.values()):
        raise _bad_request()
    return {key: values[0] for key, values in fields.items()}


def _consent(params: dict[str, str], name: str, issuer: str, device_name: str,
             request_id: str, retry: bool) -> HTMLResponse:
    # 호스트가 공급한 HTML이나 스크립트를 공유 릴레이 출처에서 실행하지 않는다.
    write = ""
    if "orchestration:operate" in params.get("scope", "").split(" "):
        write = '<option value="approval-required">Supervised — start and message your own threads</option>'
    error = ('<p role="alert">Check the code and access level, then try again.</p>' if retry else "")
    target = html.escape(params["redirect_uri"])
    query = html.escape(json.dumps(params))
    return HTMLResponse(f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="referrer" content="same-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Connect to Nabla</title>
<main><h1>Connect to <bdi>{html.escape(device_name)}</bdi></h1>{error}
<p>The app identifies itself as <strong><bdi>{html.escape(name)}</bdi></strong>.</p>
<p>Verify the PC address <bdi>{html.escape(issuer)}</bdi> and callback <bdi>{target}</bdi>.</p>
<p>This app can read projects, threads, skills and memory. Only continue if you trust it.</p>
<form method="post" action="{html.escape(issuer)}/oauth/mcp/authorize">
<input type="hidden" name="request" value="{query}">
<label>Access <select name="access"><option value="read-only">Read only</option>{write}</select></label>
<p>The relay terminates TLS and can read approval codes, tokens, requests and results.</p>
<p>On this computer, open “Use Nabla in another app (MCP)”. Match request <bdi>{html.escape(request_id[:12])}</bdi>,
the app and callback before getting a one-time code for that access level.</p>
<label>Approval code <input name="code" type="password" autocomplete="off" required maxlength="32"></label>
<button name="action" value="allow">Approve</button>
<button name="action" value="deny" formnovalidate>Deny</button></form></main></html>""", headers=_HEADERS)


def _approval_response(body: bytes, params: dict[str, str], issuer: str, operation: str,
                       device_name: str, retry: bool) -> Response:
    try:
        data = json.loads(body)
        callback = params["redirect_uri"]
        if operation == "approval" and isinstance(data.get("clientName"), str):
            return _consent(params, data["clientName"], issuer, device_name, data["relayRequestId"], retry)
        target = data["redirectTo"]
        url = urlsplit(target)
        if (not target.isascii() or re.search(r"[\x00-\x20\x7f\\#]", target)
                or not target.startswith(callback + ("&" if "?" in callback else "?"))
                or not (url.scheme == "https" and url.hostname
                        or url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
                        or callback == "grokbot://mcp/oauth/callback")
                or url.username is not None or url.password is not None):
            raise ValueError
        return RedirectResponse(target, status_code=303, headers=_HEADERS)
    except (AttributeError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, "invalid_approval_response") from exc


def install_engine_mcp(app: FastAPI, runtime: Callable[[], RelayRuntime]) -> None:
    source_salt = secrets.token_bytes(32)

    async def dispatch(request: Request, device_id: str) -> Response:
        rt = runtime()
        try:
            issuer = cp.engine_mcp_issuer(rt.config.public_url, device_id)
        except ValueError as exc:
            raise HTTPException(404, "engine_unavailable") from exc
        path = request.scope["route"].path
        operation = _ROUTES[(request.method, path)]
        if request.scope["raw_path"] != path.format(device_id=device_id).encode("ascii"):
            raise _bad_request()
        rpc = operation in ("rpc", "terminate")
        ip = request.client.host if request.client else "unknown"
        if not rt.auth.rate_limiter.allow(f"engine:{ip}:{rpc}", limit=180 if rpc else 40):
            raise HTTPException(429, "rate_limited")
        if request.url.query and operation != "approval":
            raise _bad_request()
        if operation == "decision":
            if request.headers.getlist("origin") != [rt.config.public_url]:
                raise HTTPException(403, "invalid_origin")
        elif "origin" in request.headers:
            raise HTTPException(403, "invalid_origin")
        headers: dict[str, str] = {}
        if rpc:
            for key in ("authorization", "mcp-session-id", "mcp-protocol-version"):
                values = request.headers.getlist(key)
                if len(values) > 1:
                    raise _bad_request()
                if values:
                    headers[key] = values[0]
            if "authorization" not in headers:
                metadata = f"{rt.config.public_url}{_RESOURCE}{urlsplit(issuer).path}/mcp"
                return Response(status_code=401, headers={
                    **_HEADERS, "WWW-Authenticate": f'Bearer resource_metadata="{metadata}"',
                })
            if headers["authorization"].lower().startswith(cp.PC_HOME_BIND_PREFIX.lower()):
                raise HTTPException(403, "invalid_authorization")
        elif "authorization" in request.headers:
            raise _bad_request()
        if operation == "approval":
            # 외부 헤더는 무시하고, 요청 제한에 쓰는 주소를 기기별 임시 식별자로만 전달한다.
            headers[cp.ENGINE_MCP_SOURCE_HEADER] = hashlib.blake2s(
                f"{device_id}:{ip}".encode(), key=source_salt, digest_size=16,
            ).hexdigest()
        try:
            cp.engine_mcp_headers(operation, headers)
        except ValueError as exc:
            raise _bad_request() from exc
        if request.method == "POST":
            expected = ("application/x-www-form-urlencoded" if operation in ("token", "decision")
                        else "application/json")
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != expected:
                raise HTTPException(415, "invalid_content_type")
        body = await _body(request)
        if request.method != "POST" and body:
            raise _bad_request()
        params: dict[str, str] = {}
        retry = False
        if operation == "approval":
            params = _fields(request.url.query)
            retry = params.pop("_retry", None) == "1"
            body = json.dumps(params).encode()
        if operation == "decision":
            try:
                form = _fields(body.decode())
                params = json.loads(form["request"])
                if not isinstance(params, dict) or not all(isinstance(v, str) for v in params.values()):
                    raise ValueError
                decision = {"_tag": "deny"}
                if form["action"] == "allow":
                    decision = {"_tag": "pairing-code", "code": form["code"], "access": form["access"]}
                elif form["action"] != "deny":
                    raise ValueError
                body = json.dumps({"authorization": params, "decision": decision}).encode()
            except (KeyError, ValueError, RecursionError) as exc:
                raise _bad_request() from exc
        if len(body) > cp.ENGINE_MCP_MAX_REQUEST:
            raise _bad_request()
        device = await asyncio.to_thread(rt.store.get_device, device_id)
        if not device:
            raise HTTPException(404, "engine_unavailable")
        try:
            reply = await rt.broker.request_engine_mcp(
                device_id=device_id, owner=device.owner_user_id, issuer=issuer,
                operation=operation, headers=headers, body=cp.b64url_encode(body),
            )
        except HostOfflineError as exc:
            raise HTTPException(503, "engine_unavailable") from exc
        except SessionLimitError as exc:
            raise HTTPException(429, "engine_busy") from exc
        except TimeoutError as exc:
            raise HTTPException(504, "engine_timeout") from exc
        status = reply["status"]
        if rpc and status == 504:
            raise HTTPException(504, "engine_timeout")
        if type(status) is not int or not (200 <= status < 300 or 400 <= status < 500):
            raise HTTPException(502, "invalid_engine_response")
        if operation in ("approval", "decision"):
            if operation == "decision" and status == 400 and form["action"] == "allow":
                # 원래 요청을 다시 검증한다. 잘못 입력한 승인 코드는 URL에 싣지 않는다.
                query = urlencode({**params, "_retry": "1"})
                return RedirectResponse(f"{issuer}/oauth/mcp/authorize?{query}", status_code=303, headers=_HEADERS)
            if status != 200:
                raise _bad_request()
            return _approval_response(reply["body"], params, issuer, operation, device.name, retry)
        response_headers = dict(_HEADERS)
        if rpc and status == 401:
            metadata = f"{rt.config.public_url}{_RESOURCE}{urlsplit(issuer).path}/mcp"
            response_headers["WWW-Authenticate"] = f'Bearer resource_metadata="{metadata}", error="invalid_token"'
        session = reply.get("session")
        if rpc and isinstance(session, str) and re.fullmatch(r"[!-~]{1,512}", session):
            response_headers["Mcp-Session-Id"] = session
        if rpc and status == 200 and headers["authorization"].startswith(cp.PC_HOME_PREFIX):
            # 컴퓨터는 제가 연결한 게이트웨이의 서명이 맞을 때만 200 으로 답한다(`pc_home_forward.verify`) - 낯선 요청자는 이름을 보지 못한다
            response_headers[cp.COMPUTER_HEADER] = _registered_name(device)
        mime = "text/event-stream" if rpc and reply.get("sse") else "application/json"
        return Response(reply["body"], status_code=status, headers=response_headers, media_type=mime)

    for method, path in _ROUTES:
        app.add_api_route(path, dispatch, methods=[method], include_in_schema=False)
