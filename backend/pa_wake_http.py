"""개인 에이전트 깨우기(D497 · D499)의 HTTP 한 길 — 주소 규칙 · 연결할 때 주소 다시 재기(SSRF) · Standard Webhooks 서명 · 서명된 POST 하나와 그 결과의 분류.

저장 · 사건 · 대기열은 모른다(`pa_wake` · `pa_wake_delivery`). MCP Events 구독(길 1)과 사람이 등록한 webhook(길 2)이 이 한 길을 같이 쓴다(D497 의 결정 2).

- **주소(OQ-W33).** 구독자가 준 callback 은 공개 HTTPS 의 DNS 이름뿐이다. 사람이 Settings 에서 등록하는 주소는 그것에 더해 이 PC 의 개인 에이전트를 위한 loopback
  리터럴의 http(`http://127.0.0.1:<포트>/…` · `http://[::1]:<포트>/…`)를 받는다. 이름 `localhost` · LAN · tailnet(`100.64.0.0/10`) · 그 밖의 사설 대역과 nabla 자신의
  리스너 포트(`NABLA_PORTS`)는 거절한다 — 깨우기가 nabla 자기 API 를 부르는 길을 막는다. IP 리터럴 · 점 없는 이름 · 특수 용도 이름은 알림 채널과 같은 규칙이다
  (`notifications._host_problem`).
- **연결할 때마다 다시 잰다.** 이름을 풀어 나온 주소 전부를 재고 전역이 아닌 대역(루프백 · 사설 · 링크 로컬 · CGNAT · ULA · 문서용 · IPv4 를 품은 IPv6 꼴)이 하나라도
  있으면 보내지 않는다(`blocked_address`). 잰 주소로 바로 잇되 `Host` 와 TLS 의 SNI(인증서 검사)는 원래 이름이다 — 구독 때 한 번 재는 것으로는 DNS rebinding 을 막지
  못한다. 요청마다 새 클라이언트를 쓴다: 연결 풀은 주소로 연결을 다시 쓰므로 같은 IP 의 다른 이름이 앞 이름으로 검사한 TLS 연결을 물려받을 수 있다.
- **따르지 않는다.** 리디렉트(3xx 는 실패) · 환경의 프록시(`trust_env=False` — 프록시를 지나면 잰 주소로 잇지 못한다). 연결 5초 · 전체 10초, 응답 본문은 확인(challenge)
  에서만 4 KiB 까지 읽고 쿠키는 없다(요청마다 새 클라이언트). 그 4 KiB 는 선 위의 바이트이자 압축을 푼 바이트다 — gzip · deflate 한 겹을 그만큼만 풀고, 겹친
  압축은 풀지 않는다(`_read_head`).
- **서명.** Standard Webhooks — `webhook-signature: v1,<base64(HMAC-SHA256(키, "{id}.{timestamp}.{body}"))>`, 회전 중에는 둘을 빈칸으로 잇는다. 비밀은 `whsec_` + base64 이고
  풀면 24 ~ 64 바이트다. 사람이 붙여 넣은 글이 `whsec_` 꼴이 아니면 그 글의 UTF-8 바이트를 키로 쓴다(받는 쪽이 비밀 글자 그대로 HMAC 하는 경우 — Hermes 의 route 비밀).
- **결과는 고정 분류뿐이다.** 응답 본문 · 주소 · 예외 문장은 남기지 않는다(httpx 의 요청 로그 줄도 이 길에서는 버린다).
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextvars
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import ssl
import time
import zlib
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, NamedTuple, Optional
from urllib.parse import urlsplit, urlunsplit

from backend import notifications

_log = logging.getLogger("nabla.pa_wake")
_IN_WAKE: contextvars.ContextVar[bool] = contextvars.ContextVar("pa_wake_request", default=False)


class _HideWakeRequests(logging.Filter):
    """httpx 는 응답마다 `HTTP Request: POST <주소> …` 를 INFO 로 남긴다 — 깨우기의 주소(경로에 받는 쪽의 열쇠가 실릴 수 있다)는 남기지 않는다. 이 모듈이 보내는 동안만
    켜지는 문맥 표지로 고른다(주소는 잰 IP 라 주소 꼴로는 가를 수 없다)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not _IN_WAKE.get()


logging.getLogger("httpx").addFilter(_HideWakeRequests())


def _httpx():
    """httpx 는 처음 쓸 때 읽는다 - 이 모듈을 끌어 쓰는 판이 import 때 httpx 를 싣지 않게. 바깥에서는 `모듈.httpx` 로 닿는다(`__getattr__` - 시험이
    `모듈.httpx.AsyncClient` 를 바꿔 끼운다). 모듈 이름 `httpx` 를 바꿔 끼웠으면 그것을 쓴다."""
    mod = globals().get("httpx")
    if mod is None:
        import httpx as mod
    return mod


def _timeout() -> Any:
    return globals().get("TIMEOUT") or _httpx().Timeout(_TIMEOUT_ARGS[0], connect=_TIMEOUT_ARGS[1])


def __getattr__(name: str) -> Any:
    if name == "httpx":
        return _httpx()
    if name == "TIMEOUT":
        return _timeout()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


URL_MAX = 2048
#: 보내기 한 번의 상한 - `httpx.Timeout(10.0, connect=5.0)`(`_timeout` 이 짓는다. 바깥에서는 `TIMEOUT` 으로 닿는다)
_TIMEOUT_ARGS = (10.0, 5.0)
TOTAL_SECONDS = 10.0
CHALLENGE_READ = 4096
ADDRESSES_TRIED = 3
SECRET_PREFIX = "whsec_"
SECRET_BYTES = (24, 64)                          # Standard Webhooks · dot 문서 — 풀면 24 ~ 64 바이트
GENERATED_BYTES = 32
#: nabla 자신의 리스너 포트 — 사람이 등록하는 loopback 주소가 이 포트면 거절한다(깨우기가 nabla 자기 API 를 부르지 않게). 백엔드 8000 · 화면(Vite, LAN 리스너) 5173 ·
#: 랜딩 5180 · loopback MCP 8790(D471) · 원격 MCP 입구 8443(D496) · 데스크톱 셸의 고정 포트 47217 ~ 47220. 옛 내부판(Lab, #260 에서 걷혔다)이 쓰던
#: 8100 · 5190 도 계속 막는다
NABLA_PORTS = frozenset({8000, 5173, 5180, 8790, 8443, 8100, 5190, 47217, 47218, 47219, 47220})
#: 사람이 등록하는 http 주소에 쓸 수 있는 호스트의 전부(OQ-W33) — 이름이 아니라 리터럴만이다(`localhost` · `127.1` · `0177.0.0.1` 은 아니다)
LOOPBACK_HOSTS = {"127.0.0.1": "127.0.0.1", "[::1]": "::1"}
#: IPv4 를 품은 IPv6 꼴 — 그 안의 IPv4 가 사설이어도 `is_global` 이 참으로 읽힐 수 있다(NAT64 · 6to4 · Teredo · 옛 호환 꼴)
_V4_CARRIERS = tuple(ipaddress.ip_network(net) for net in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32", "::/96"))

#: 보낸 결과의 분류 — 응답 본문 · 주소 · 예외 문장 대신 이것만 남긴다(구독 확인 실패의 `data.reason` 도 이 낱말이다)
ERRORS = ("connection_refused", "timeout", "tls_error", "http_4xx", "http_5xx", "redirect", "challenge_failed", "blocked_address")
_RETRY_STATUS = frozenset({408, 425, 429})


class UrlProblem(ValueError):
    """주소가 규칙에 맞지 않는다 — 문장은 고정이고 입력을 되비추지 않는다."""


@dataclass(frozen=True)
class Target:
    """보낼 곳 하나 — `url` 은 정규화한 주소, `kind` 는 `public`(공개 HTTPS) · `loopback`(사람이 등록한 이 PC 의 http), `host` 는 이름(공개) 또는 리터럴(loopback)."""
    url: str
    kind: str
    host: str
    port: int
    path: str

    @property
    def host_label(self) -> str:
        """기록 · 화면에 남기는 호스트 — 이름과 기본이 아닌 포트(경로 · 쿼리는 없다)."""
        default = 443 if self.kind == "public" else 80
        return self.host if self.port == default else f"{self.host}:{self.port}"

    def masked(self) -> str:
        """화면에 보이는 주소 — 호스트와 경로의 끝 네 글자만(경로에 받는 쪽의 열쇠가 실릴 수 있다)."""
        scheme = "https" if self.kind == "public" else "http"
        tail = self.path[-4:] if len(self.path) > 8 else ""
        return f"{scheme}://{self.host_label}/…{tail}"


def _netloc_host(netloc: str) -> str:
    """`netloc` 의 호스트 글자 그대로(포트를 뗀다) — `[::1]:8644` → `[::1]`, `127.0.0.1:8644` → `127.0.0.1`."""
    if netloc.startswith("["):
        end = netloc.find("]")
        return netloc[: end + 1] if end > 0 else netloc
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


def _split(raw: Any):
    url = raw.strip() if isinstance(raw, str) else ""
    if not url:
        raise UrlProblem("Enter the wake URL")
    if len(url) > URL_MAX or any(ch.isspace() or not ch.isprintable() for ch in url):
        raise UrlProblem("The wake URL is not valid")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UrlProblem("The wake URL is not valid") from None
    if "@" in parts.netloc or parts.fragment or not parts.netloc:
        raise UrlProblem("The wake URL is not valid")
    return parts, port


def check_public_url(raw: Any) -> Target:
    """공개 HTTPS 주소(구독자가 준 callback 과 사람이 등록한 공개 주소). IP 리터럴 · 점 없는 이름 · 특수 용도 이름은 거절한다. 실제 주소는 보낼 때 다시 잰다."""
    parts, port = _split(raw)
    if parts.scheme.lower() != "https":
        raise UrlProblem("The wake URL must start with https://")
    host = (parts.hostname or "").rstrip(".")
    if notifications._host_problem(host):
        raise UrlProblem("The wake URL must use a public host name, not an IP address or a local name")
    port = 443 if port is None else port
    if not 1 <= port <= 65535:
        raise UrlProblem("The wake URL is not valid")
    path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    netloc = host if port == 443 else f"{host}:{port}"
    return Target(urlunsplit(("https", netloc, parts.path or "/", parts.query, "")), "public", host, port, path)


def check_registered_url(raw: Any) -> Target:
    """사람이 Settings 에서 등록하는 주소(OQ-W33) — 공개 HTTPS, 또는 loopback 리터럴(`127.0.0.1` · `[::1]`)의 http. loopback 은 nabla 자신의 포트(`NABLA_PORTS`)가 아니어야 한다."""
    parts, port = _split(raw)
    scheme = parts.scheme.lower()
    if scheme == "https":
        return check_public_url(raw)
    if scheme != "http":
        raise UrlProblem("The wake URL must start with https:// or be http://127.0.0.1 or http://[::1] for an agent on this computer")
    literal = _netloc_host(parts.netloc)
    if literal not in LOOPBACK_HOSTS:
        raise UrlProblem("An http wake URL must use 127.0.0.1 or [::1] for an agent on this computer. Use https:// for anything else")
    port = 80 if port is None else port
    if not 1 <= port <= 65535:
        raise UrlProblem("The wake URL is not valid")
    if port in NABLA_PORTS:
        raise UrlProblem("That port belongs to Nabla itself. Use the port your agent's webhook listens on")
    path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    return Target(urlunsplit(("http", f"{literal}:{port}", parts.path or "/", parts.query, "")), "loopback", literal, port, path)


def address_problem(text: Any) -> bool:
    """이 주소로 보내면 안 되는가 — 전역이 아닌 대역(IANA 특수 용도: 루프백 · 사설 · 링크 로컬 · `100.64.0.0/10` · ULA · 문서용 · 멀티캐스트 · 예약), IPv4-mapped 는
    안의 IPv4 로, IPv4 를 품은 IPv6 꼴은 통째로 거절한다. 읽을 수 없으면 거절이다."""
    try:
        address = ipaddress.ip_address(str(text).split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif any(address in net for net in _V4_CARRIERS):
            return True
    return (not address.is_global or address.is_multicast or address.is_reserved or address.is_unspecified
            or address.is_loopback or address.is_link_local or address.is_private)


# ── 비밀 · 서명 ──────────────────────────────────────────────────────
def _decode(secret: str) -> Optional[bytes]:
    try:
        return base64.b64decode(secret[len(SECRET_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        return None


def secret_shape_ok(value: Any) -> bool:
    """`whsec_` + base64 이고 풀면 24 ~ 64 바이트인가(구독자가 주는 비밀의 꼴 — dot 문서)."""
    if not isinstance(value, str) or not value.startswith(SECRET_PREFIX) or len(value) > 200:
        return False
    key = _decode(value)
    return key is not None and SECRET_BYTES[0] <= len(key) <= SECRET_BYTES[1]


def new_secret() -> str:
    """nabla 가 짓는 비밀 — 32 바이트 난수의 `whsec_` 꼴."""
    return SECRET_PREFIX + base64.b64encode(secrets.token_bytes(GENERATED_BYTES)).decode("ascii")


def pasted_secret(raw: Any) -> str:
    """사람이 붙여 넣은 비밀 → 저장할 `whsec_` 꼴. `whsec_` 꼴은 그대로(풀어서 24 ~ 64 바이트), 그 밖의 글은 그 UTF-8 바이트(24 ~ 64)를 키로 감싼다 — 받는 쪽이
    비밀 글자 그대로 HMAC 하든 Standard Webhooks 대로 풀든 같은 키가 된다. 문장은 값을 되비추지 않는다."""
    text = raw.strip() if isinstance(raw, str) else ""
    if text.startswith(SECRET_PREFIX):
        if not secret_shape_ok(text):
            raise ValueError("A whsec_ secret must hold 24 to 64 bytes of base64")
        return text
    if any(ch.isspace() or not ch.isprintable() for ch in text):
        raise ValueError("The secret must be visible characters with no spaces")
    data = text.encode("utf-8")
    if not SECRET_BYTES[0] <= len(data) <= SECRET_BYTES[1]:
        raise ValueError("The secret must be 24 to 64 bytes long")
    return SECRET_PREFIX + base64.b64encode(data).decode("ascii")


def secret_key(secret: str) -> bytes:
    """저장된 `whsec_` 비밀 → HMAC 키. 꼴이 틀리면 ValueError(값을 되비추지 않는다)."""
    if not secret_shape_ok(secret):
        raise ValueError("The stored wake secret is not valid")
    return _decode(secret)


def signature(key: bytes, message_id: str, timestamp: int, body: bytes) -> str:
    """Standard Webhooks 의 서명 하나 — `v1,` + base64(HMAC-SHA256(키, "{id}.{timestamp}.{body}"))."""
    signed = message_id.encode("utf-8") + b"." + str(int(timestamp)).encode("ascii") + b"." + body
    return "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode("ascii")


def signature_header(keys: list[bytes], message_id: str, timestamp: int, body: bytes) -> str:
    """서명 머리 — 회전 중에는 새 키 · 옛 키의 서명 둘을 빈칸으로 잇는다(Standard Webhooks)."""
    return " ".join(signature(key, message_id, timestamp, body) for key in keys)


# ── 봉투 ────────────────────────────────────────────────────────────
def encode(payload: dict[str, Any]) -> bytes:
    """한 번 직렬화한 UTF-8 JSON — 재시도마다 이 바이트를 그대로 보낸다(서명이 바이트를 덮는다)."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def event_payload(event_id: str, name: str, timestamp: str, data: dict[str, Any]) -> dict[str, Any]:
    """사건 봉투 — `eventId` · `name` · `timestamp`(ISO 8601 UTC) · `data` · `cursor`(다시 보낼 수 없는 사건이라 null)."""
    return {"eventId": event_id, "name": name, "timestamp": timestamp, "data": data, "cursor": None}


def verification_payload(challenge: str) -> dict[str, Any]:
    return {"type": "verification", "challenge": challenge}


def headers_for(message_id: str, body: bytes, keys: list[bytes], *, subscription_id: Optional[str] = None,
                user_agent: str, now: Optional[float] = None) -> dict[str, str]:
    """보낼 머리 — `webhook-id` · `webhook-timestamp`(서명한 때의 유닉스 초, 시도마다 새로) · `webhook-signature` · 구독이면 `X-MCP-Subscription-Id`. 그 밖의 nabla 자격
    (토큰 · 열쇠 · 쿠키)은 싣지 않는다."""
    stamp = int(time.time() if now is None else now)
    out = {"Content-Type": "application/json", "User-Agent": user_agent, "webhook-id": message_id,
           "webhook-timestamp": str(stamp), "webhook-signature": signature_header(keys, message_id, stamp, body)}
    if subscription_id:
        out["X-MCP-Subscription-Id"] = subscription_id
    return out


# ── 보내기 ──────────────────────────────────────────────────────────
class Outcome(NamedTuple):
    """POST 하나의 결과 — `state` 는 `ok`(2xx) · `retry`(다시 해 볼 것) · `fail`(다시 하지 않는다) · `gone`(410 — 받는 쪽의 의도된 거절) · `drop`(413 — 그 사건만 버린다).
    `error` 는 `ERRORS` 의 낱말, `head` 는 확인 응답을 읽을 때만의 앞 4 KiB 다."""
    state: str
    error: Optional[str] = None
    status: Optional[int] = None
    retry_after: Optional[float] = None
    head: bytes = b""


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def system_resolver(host: str, port: int) -> list[str]:
    """이름 → 주소들(OS 의 풀이). 보낼 때마다 부른다."""
    rows = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    return [row[4][0] for row in rows]


def _retry_after(value: Optional[str]) -> Optional[float]:
    try:
        seconds = float((value or "").strip())
    except ValueError:
        return None
    return max(0.0, seconds) if seconds == seconds else None


def _is_tls(exc: BaseException) -> bool:
    seen = 0
    while exc is not None and seen < 8:
        if isinstance(exc, ssl.SSLError):
            return True
        exc, seen = exc.__cause__ or exc.__context__, seen + 1
    return False


def classify(status: int, retry_after: Optional[str] = None) -> Outcome:
    """HTTP 상태 → 결과. 다시 하는 것은 408 · 425 · 429 · 5xx, 다시 하지 않는 것은 410(멈춤) · 413(그 사건만 버림) · 그 밖의 4xx · 3xx 다."""
    if 200 <= status < 300:
        return Outcome("ok", None, status)
    if status == 410:
        return Outcome("gone", "http_4xx", status)
    if status == 413:
        return Outcome("drop", "http_4xx", status)
    if 300 <= status < 400:
        return Outcome("fail", "redirect", status)
    if status in _RETRY_STATUS or status >= 500:
        return Outcome("retry", "http_5xx" if status >= 500 else "http_4xx", status,
                       _retry_after(retry_after) if status in (429, 503) else None)
    return Outcome("fail", "http_4xx" if 400 <= status < 500 else "http_5xx", status)


#: 확인 응답에서 푸는 압축 — httpx 가 늘 푸는 둘이다. 모르는 낱말은 httpx 처럼 없는 것으로 친다. 확인 요청의 `Accept-Encoding` 도 이 둘만 적는다(`_HEAD_ACCEPT`) —
#: httpx 의 기본값은 깔린 해독기를 따라 `brotli` · `zstandard` 가 깔리면 br · zstd 까지 청하고, 그 꼴의 답은 여기서 풀지 못해 압축 바이트가 머리가 된다
_HEAD_CODINGS = ("gzip", "deflate")
_HEAD_ACCEPT = ", ".join(_HEAD_CODINGS)


class _Inflater:
    """gzip · deflate 한 겹 — 부를 때마다 내는 바이트를 `limit` 아래로 묶는다(zlib 의 `max_length`). 깨지면 httpx 가 풀다 깨질 때와 같은 `httpx.DecodingError` 다.
    deflate 는 httpx 처럼 첫 덩이가 zlib 머리 없이 오면 날 deflate 로 다시 읽는다."""

    def __init__(self, coding: str) -> None:
        self._raw_retry = coding == "deflate"
        self._z = zlib.decompressobj(zlib.MAX_WBITS | 16 if coding == "gzip" else zlib.MAX_WBITS)

    def take(self, chunk: bytes, limit: int) -> bytes:
        httpx = _httpx()
        if limit <= 0:
            return b""                                  # zlib 에서 0 은 상한 없음이다
        retry, self._raw_retry = self._raw_retry, False
        try:
            return self._z.decompress(chunk, limit)     # 상한에 닿으면 남은 입력은 `unconsumed_tail` 에 남는다 - 부른 쪽은 그때 읽기를 멈춘다
        except zlib.error:
            if not retry:
                raise httpx.DecodingError("The challenge reply could not be decompressed") from None
        self._z = zlib.decompressobj(-zlib.MAX_WBITS)
        return self.take(chunk, limit)


async def _read_head(response: httpx.Response) -> bytes:
    """확인(challenge) 응답 본문의 앞 `CHALLENGE_READ` 바이트 — 선 위에서도, 압축을 풀어서도 그 이상 만들지 않는다.

    httpx 의 `aiter_bytes` 는 받은 덩이를 통째로 푼 뒤에 넘기므로, 작은 압축 본문이 자르기 전에 메모리에서 수백 배로 부푼다(겹친 압축이면 겹마다 곱해진다). 그래서 날
    바이트(`aiter_raw`)를 받아 모자란 만큼만 푼다. 압축은 gzip · deflate 한 겹만 풀고, 그런 꼴이 둘 이상 겹쳤으면 읽지 않아 빈 머리를 돌려준다(확인은
    `challenge_failed`)."""
    codings = [value.strip().lower() for value in response.headers.get_list("content-encoding", split_commas=True)]
    codings = [value for value in codings if value in _HEAD_CODINGS]
    if len(codings) > 1:
        return b""
    inflate = _Inflater(codings[0]) if codings else None
    head, wire = b"", 0
    async for chunk in response.aiter_raw():
        wire += len(chunk)
        room = CHALLENGE_READ - len(head)
        head += inflate.take(chunk, room) if inflate is not None else chunk[:room]
        if len(head) >= CHALLENGE_READ or wire >= CHALLENGE_READ:
            break
    return head


class Poster:
    """서명된 POST 하나를 보낸다 — 주소를 재고(공개 주소), 잰 주소로 잇고, 결과를 분류한다. `transport` · `resolver` 는 시험이 꽂는 자리다(운영은 None — 실제 소켓 ·
    OS 의 이름 풀이)."""

    def __init__(self, *, transport: Optional[httpx.AsyncBaseTransport] = None, resolver: Optional[Resolver] = None,
                 total_seconds: float = TOTAL_SECONDS):
        self._transport = transport
        self._resolver = resolver or system_resolver
        self._total = total_seconds

    async def _addresses(self, target: Target) -> tuple[list[str], Optional[Outcome]]:
        if target.kind == "loopback":
            return [LOOPBACK_HOSTS[target.host]], None              # 사람이 등록한 리터럴 — 풀이가 없다
        try:
            found = await self._resolver(target.host, target.port)
        except (OSError, UnicodeError, ValueError):
            return [], Outcome("retry", "connection_refused")
        if not found:
            return [], Outcome("retry", "connection_refused")
        if any(address_problem(address) for address in found):
            return [], Outcome("fail", "blocked_address")
        unique = list(dict.fromkeys(str(address).split("%", 1)[0] for address in found))
        return unique[:ADDRESSES_TRIED], None

    async def post(self, target: Target, body: bytes, headers: dict[str, str], *, read_head: bool = False) -> Outcome:
        """보내고 분류한다. 예외를 내지 않는다 — 실패는 `Outcome` 의 고정 분류다."""
        token = _IN_WAKE.set(True)
        try:
            async with asyncio.timeout(self._total):
                return await self._post(target, body, headers, read_head)
        except TimeoutError:
            return Outcome("retry", "timeout")
        except Exception as exc:                                  # noqa: BLE001 — 뜻밖의 실패도 분류 하나로 접는다(예외 문장은 주소를 품을 수 있다)
            _log.warning("A wake request failed unexpectedly (%s)", type(exc).__name__)
            return Outcome("retry", "connection_refused")
        finally:
            _IN_WAKE.reset(token)

    async def _post(self, target: Target, body: bytes, headers: dict[str, str], read_head: bool) -> Outcome:
        httpx = _httpx()
        addresses, refused = await self._addresses(target)
        if refused is not None:
            return refused
        scheme = "https" if target.kind == "public" else "http"
        sent = {**headers, "Host": target.host_label}
        if read_head:
            sent["Accept-Encoding"] = _HEAD_ACCEPT                  # 확인은 `_read_head` 가 푸는 꼴만 청한다 - 깔린 httpx 해독기를 따르지 않는다
        last = Outcome("retry", "connection_refused")
        for address in addresses:
            literal = f"[{address}]" if ":" in address else address
            url = f"{scheme}://{literal}:{target.port}{target.path}"
            extensions = {"sni_hostname": target.host} if scheme == "https" else {}
            try:
                async with httpx.AsyncClient(transport=self._transport, timeout=_timeout(), follow_redirects=False,
                                             trust_env=False) as client:
                    async with client.stream("POST", url, content=body, headers=sent, extensions=extensions) as response:
                        head = await _read_head(response) if read_head and 200 <= response.status_code < 300 else b""
                        outcome = classify(response.status_code, response.headers.get("retry-after"))
                        return outcome._replace(head=head)
            except httpx.ConnectTimeout:
                last = Outcome("retry", "timeout")
                continue
            except httpx.ConnectError as exc:
                if _is_tls(exc):
                    return Outcome("fail", "tls_error")
                last = Outcome("retry", "connection_refused")
                continue
            except httpx.TimeoutException:
                return Outcome("retry", "timeout")
            except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError, ValueError) as exc:
                return Outcome("fail", "tls_error") if _is_tls(exc) else Outcome("retry", "connection_refused")
        return last


def challenge_matches(head: bytes, challenge: str) -> bool:
    """확인 응답의 본문이 같은 `challenge` 를 담은 JSON 객체인가 — 상수 시간 비교."""
    try:
        doc = json.loads(head.decode("utf-8"))
    except (UnicodeError, ValueError):
        return False
    answer = doc.get("challenge") if isinstance(doc, dict) else None
    return isinstance(answer, str) and hmac.compare_digest(answer.encode("utf-8"), challenge.encode("utf-8"))
