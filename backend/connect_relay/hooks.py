"""바깥 서비스의 요청(webhook)을 받아 그 주소의 PC 에 건넨다(D824). PC 와의 약속은 `backend/connect_hooks.py` 에 있다.

맞는 토큰인지는 PC 만 안다. 릴레이는 PC 의 답을 보고, 틀린 토큰을 자꾸 대는 곳을 잠시 막는다. 토큰 · 본문 · 머리글 · 질의는 로그에도 DB 에도 적지 않고,
PC 가 떨어져 있으면 맡아 두지 않는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
from collections import Counter
from typing import TYPE_CHECKING, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.requests import ClientDisconnect

from backend.connect_hooks import MAX_BODY, MAX_HEADER_BYTES, MAX_HEADERS, METHODS, OUTCOMES, TOKEN
from backend.connect_relay.auth import SlidingWindowRateLimiter
from backend.connect_relay.guests import while_connected

if TYPE_CHECKING:
    from backend.connect_relay.app import RelayRuntime

# 1분에 몇 번까지인가
FROM_ONE_PLACE = 600        # 보내는 서비스는 여러 고객의 것을 같은 IP 로 보낸다
WITH_ONE_TOKEN = 120
WRONG_TOKENS = 30           # 한 곳이 한 PC 에 댈 수 있는 틀린 토큰
GONE_AFTER = 3              # PC 가 이만큼 모른다고 한 주소는 1분 동안 릴레이가 답한다. 지운 Routine 을 계속 부르는 서비스가 제 IP 를 막지 않게

BODY_TIMEOUT = 10
MAX_HELD = 32 * 1024 * 1024
MAX_HELD_FROM_ONE_PLACE = MAX_HELD // 4
REQUEST_COST = 128 * 1024   # 본문이 없는 요청도 연결과 작업의 자리를 차지한다

_DEVICE_ID = re.compile(r"dev_[a-z2-7]{26}")
# 이 길의 것이지 보낸 서비스의 말이 아닌 머리글. `x-forwarded-*` 도 그렇다
_TRANSPORT = frozenset({"host", "cookie", "connection", "content-length", "transfer-encoding", "forwarded", "via", "expect", "keep-alive", "te", "trailer",
                        "upgrade", "proxy-authorization", "proxy-connection", "x-real-ip"})
# PC 의 낱말 말고 릴레이가 정하는 것
_STATUS = {**OUTCOMES, "offline": 503, "outdated": 503, "timeout": 504, "unknown_answer": 502, "rate_limited": 429, "overloaded": 503,
           "too_large": 413, "too_slow": 408, "headers_too_large": 431}
_RETRY_AFTER = {"busy": "60", "offline": "60", "rate_limited": "60", "overloaded": "30"}


def _answer(outcome: str) -> JSONResponse:
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if outcome in _RETRY_AFTER:
        headers["Retry-After"] = _RETRY_AFTER[outcome]
    return JSONResponse({"outcome": outcome}, _STATUS[outcome], headers)


def _source(request: Request) -> str:
    """보낸 곳. IPv6 는 한 사람이 /64 를 통째로 쓰므로 그 앞쪽만 본다."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        return str(address.ipv4_mapped or address.exploded[:19])
    return host


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _message(request: Request) -> dict | None:
    """PC 에 건넬 메서드 · 질의 · 머리글. 질의도 머리글과 함께 세어 너무 크면 None 이다 - 모두 한 메시지로 간다."""
    query, headers, size = request.scope["query_string"], {}, len(request.scope["query_string"])
    for raw_name, raw in request.scope["headers"]:
        name = raw_name.decode("latin-1").lower()
        if name in _TRANSPORT or name.startswith("x-forwarded-"):
            continue
        size += len(raw_name) + len(raw) + len(", ")
        if size > MAX_HEADER_BYTES:
            return None                                     # 끝까지 읽지 않는다. 같은 이름을 수십만 번 이어 붙이면 릴레이 전체가 1초 넘게 멈춘다
        headers[name] = f"{headers[name]}, {_text(raw)}" if name in headers else _text(raw)
    if size > MAX_HEADER_BYTES or len(headers) > MAX_HEADERS:
        return None
    return {"method": request.method, "query": _text(query), "headers": headers}


class _Held:
    """릴레이가 지금 쥐고 있는 요청의 크기 - 모두 더한 것과 보낸 곳마다의 것."""

    def __init__(self) -> None:
        self.total = 0
        self.by_source: Counter[str] = Counter()

    def take(self, source: str, size: int) -> bool:
        if self.total + size > MAX_HELD or self.by_source[source] + size > MAX_HELD_FROM_ONE_PLACE:
            return False
        self.total += size
        self.by_source[source] += size
        return True

    def give_back(self, source: str, size: int) -> None:
        self.total -= size
        self.by_source[source] -= size
        if not self.by_source[source]:
            del self.by_source[source]


def install_hooks(app: FastAPI, runtime: Callable[[], RelayRuntime]) -> None:
    counts = SlidingWindowRateLimiter()     # 로그인의 것과 따로 둔다 - 표가 차면 새 이름을 모두 거절한다
    held = app.state.hooks_held = _Held()

    @app.api_route("/v1/devices/{device_id}/hooks/{token}", methods=list(METHODS), include_in_schema=False)
    async def hook(device_id: str, token: str, request: Request) -> Response:
        if not _DEVICE_ID.fullmatch(device_id) or not TOKEN.fullmatch(token):
            return _answer("not_found")
        rt, source = runtime(), _source(request)
        if not counts.allow(f"from:{source}", limit=FROM_ONE_PLACE):
            return _answer("rate_limited")
        address, wrong = hashlib.sha256(f"{device_id}/{token}".encode()).hexdigest(), f"wrong:{device_id}:{source}"
        if counts.used_up(f"gone:{address}", limit=GONE_AFTER):
            return _answer("not_found")
        if counts.used_up(f"token:{address}", limit=WITH_ONE_TOKEN) or counts.used_up(wrong, limit=WRONG_TOKENS):
            return _answer("rate_limited")
        # 건넬 수 없는 요청의 본문은 받지 않는다
        if closed := rt.broker.hooks_closed(device_id):
            known = closed != "offline" or await asyncio.to_thread(rt.store.get_device, device_id) is not None
            return _answer(closed if known else "not_found")
        if (message := _message(request)) is None:
            return _answer("headers_too_large")
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _answer("too_large")
        if not held.take(source, REQUEST_COST):
            return _answer("overloaded")
        taken, body = REQUEST_COST, bytearray()
        try:
            async with asyncio.timeout(BODY_TIMEOUT):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_BODY:
                        return _answer("too_large")
                    if not held.take(source, len(chunk)):
                        return _answer("overloaded")
                    taken += len(chunk)
                    body += chunk
            outcome = await while_connected(request, rt.broker.request_hook(device_id, {"token": token, **message}, body))
        except TimeoutError:
            return _answer("too_slow")
        except ClientDisconnect:
            return Response(status_code=499)
        finally:
            held.give_back(source, taken)
        if outcome == "not_found":
            counts.allow(f"gone:{address}", limit=GONE_AFTER)
            counts.allow(wrong, limit=WRONG_TOKENS)
        elif outcome in OUTCOMES:
            counts.allow(f"token:{address}", limit=WITH_ONE_TOKEN)
        return _answer(outcome)
