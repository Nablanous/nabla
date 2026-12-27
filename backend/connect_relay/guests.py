"""초대받은 사람의 요청을 그 사람을 부른 호스트에 나른다(D780).

릴레이는 봉한 바이트만 본다. `enter`(초대 보기 · 들어가기 · 다시 로그인)에서만 계정을 확인해 "이 Google 계정이 바로 이 본문을 보냈다" 를 서명한다.
누구를 들일지, 무엇을 할 수 있는지는 호스트가 정한다. 여기에는 멤버 목록이 없다.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from backend import connect_protocol as cp
from backend.connect_relay.auth import AuthError, VerifiedAccount
from backend.connect_relay.broker import HostOfflineError, HostUnsupportedError, SessionLimitError

if TYPE_CHECKING:
    from backend.connect_relay.app import RelayRuntime

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
# 호스트가 봉하지 않고 돌려주는 답은 이 낱말뿐이다. 그 밖의 글은 옮기지 않는다.
_HOST_ERRORS = {"key_changed": 409, "expired": 409, "refused": 403, "not_open": 404, "busy": 429, "timeout": 504}

PAGE_STYLE = """
:root{color-scheme:light dark}
body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.5 system-ui,sans-serif;background:#fff;color:#1c1c1a}
main{width:min(22rem,88vw);text-align:center}
h1{font-size:1.25rem;font-weight:600;margin:0 0 1.25rem}
a,button{display:block;box-sizing:border-box;width:100%;padding:.7rem 1rem;margin:.5rem 0;border-radius:.6rem;font:inherit;text-decoration:none;cursor:pointer}
.go{background:#1c1c1a;color:#fff;border:0}
.quiet{background:none;color:inherit;border:1px solid #8886}
p{color:#777;font-size:.875rem;margin:1rem 0 0}
[hidden]{display:none}
@media(prefers-color-scheme:dark){body{background:#1b1b19;color:#f2f1ed}.go{background:#f2f1ed;color:#1b1b19}}
"""
# 초대는 `#` 뒤에만 있어 이 서버에 오지 않는다. 앱 링크도 이 창 안에서 만든다.
_SCRIPT = """
const invite=/^#(dev_[a-z2-7]{26})\\.(niv_[A-Za-z0-9_-]{43})$/.exec(location.hash)
const link=document.getElementById('open'),copy=document.getElementById('copy'),note=document.getElementById('note')
if(invite){link.href='nabla-pair://join/v1/'+invite[1]+'/'+invite[2]
copy.onclick=async()=>{await navigator.clipboard.writeText(location.href);copy.textContent='Copied'}}
else{link.hidden=true;copy.hidden=true;note.textContent='This invite link is not complete. Ask for a new one.'}
"""


def style_source(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


_JOIN_PAGE = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Join on Nabla</title><style>{PAGE_STYLE}</style>
<main><h1>You're invited</h1>
<a class="go" id="open">Open in Nabla</a><button class="quiet" id="copy">Copy link</button>
<a class="quiet" href="https://nablanous.com">Get Nabla</a><p id="note">No Nabla yet? Install it, then open this link again.</p></main>
<script>{_SCRIPT}</script></html>"""
_JOIN_HEADERS = {
    **_HEADERS,
    "Content-Security-Policy": (f"default-src 'none'; style-src {style_source(PAGE_STYLE)}; script-src {style_source(_SCRIPT)}; "
                                "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}


async def _hung_up(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def while_connected(request: Request, work: Awaitable[Any]) -> Any:
    """부른 쪽이 연결을 끊으면 기다리지 않는다. 방을 옮길 때마다 호스트의 자리가 묶이지 않게 한다."""
    task, gone = asyncio.ensure_future(work), asyncio.create_task(_hung_up(request))
    try:
        await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            raise HTTPException(499, "client_closed")
        return task.result()
    finally:
        for each in (task, gone):
            each.cancel()
        await asyncio.gather(task, gone, return_exceptions=True)


def install_guests(app: FastAPI, runtime: Callable[[], RelayRuntime], account_of: Callable[..., Awaitable[VerifiedAccount]]) -> None:
    @app.get("/join", include_in_schema=False)
    async def join_page() -> HTMLResponse:
        return HTMLResponse(_JOIN_PAGE, headers=_JOIN_HEADERS)

    @app.post("/v1/devices/{device_id}/guest", include_in_schema=False)
    async def guest(device_id: str, request: Request, op: str = "") -> Response:
        rt = runtime()
        ip = request.client.host if request.client else "unknown"
        if not rt.auth.rate_limiter.allow(f"guest_ip:{ip}", limit=900):
            raise HTTPException(429, "rate_limited")
        if op not in cp.GUEST_OPS or "origin" in request.headers:
            raise HTTPException(400, "invalid_guest_request")
        account = await account_of(request, check_entitlement=False)          # 자리는 팀의 것이다(D702). 들어오는 사람의 플랜은 묻지 않는다
        if not rt.auth.rate_limiter.allow(f"guest:{account.user_id}:{device_id}", limit=360):
            raise HTTPException(429, "rate_limited")
        sealed = bytearray()
        async for chunk in request.stream():
            sealed += chunk
            if len(sealed) > cp.GUEST_MAX_REQUEST:
                raise HTTPException(413, "guest_request_too_large")
        if bool(sealed) == (op == "key"):
            raise HTTPException(400, "invalid_guest_request")
        device = await asyncio.to_thread(rt.store.get_device, device_id)
        if device is None:
            raise HTTPException(404, "host_not_found")
        if device.owner_user_id == account.user_id:
            raise HTTPException(409, "own_computer")
        proof = ""
        if op == "enter":
            if not rt.auth.rate_limiter.allow(f"guest_enter:{account.user_id}", limit=12):
                raise HTTPException(429, "rate_limited")
            try:
                google_sub, email, name = await rt.auth.google_identity(account)
                proof = rt.auth.keyring.sign_guest_proof(
                    issuer=rt.config.public_url, device_id=device_id, user_id=account.user_id, google_sub=google_sub,
                    email=email, name=name, body_digest=cp.guest_body_digest(bytes(sealed)),
                )
            except AuthError as exc:
                raise HTTPException(exc.status_code, exc.code) from exc
            except cp.ProtocolError as exc:
                raise HTTPException(403, "engine_account_unverified") from exc
        try:
            reply = await while_connected(request, rt.broker.request_guest(
                device_id=device_id, account=account.user_id, op=op, body=cp.b64url_encode(bytes(sealed)) if sealed else "", proof=proof))
        except HostOfflineError as exc:
            raise HTTPException(503, "host_offline") from exc
        except HostUnsupportedError as exc:
            raise HTTPException(409, "host_outdated") from exc
        except SessionLimitError as exc:
            raise HTTPException(429, "busy") from exc
        except TimeoutError as exc:
            raise HTTPException(504, "timeout") from exc
        if reply["status"] == 200:
            return Response(reply["body"], media_type="application/octet-stream", headers=_HEADERS)
        code = reply.get("error")
        return JSONResponse({"detail": code if code in _HOST_ERRORS else "invalid_host_reply"}, status_code=_HOST_ERRORS.get(code, 502), headers=_HEADERS)
