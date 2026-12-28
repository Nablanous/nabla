"""초대받은 사람이 자기 앱에서 남의 방에 들어가는 길의 봉투와 양쪽 끝(D780).

    손님의 앱 --(봉한 요청)--> 릴레이 --(호스트 터널)--> 호스트의 `GuestDoor` --> 사람 모듈의 처리기

- **릴레이는 읽지 못한다.** 호스트는 실행마다 X25519 열쇠를 새로 만들어 기기 열쇠(Ed25519)로 서명해 내준다. 손님은 초대 링크에 적힌 `device_id`(기기
  공개 열쇠의 해시)로 그 서명을 확인하므로 릴레이가 열쇠를 바꿔치기할 수 없다. 요청은 그 열쇠에 HPKE 로 봉하고, 답은 요청 안에 넣어 보낸 일회용 열쇠로 봉한다.
- **신원은 둘이 함께 말한다.** `enter` 에는 릴레이가 서명한 "이 Google 계정이 이 본문을 보냈다" 가 붙고(`verify_guest_proof`), 본문 안에는 손님 기기 열쇠의
  서명이 든다. 링크의 토큰은 봉한 본문 안에만 있다. 릴레이가 뚫려도 초대 없이 들어오거나 남의 세션을 새로 받을 수 없다.
- **되쓰기.** 요청마다 `jti` 와 호스트 시각이 있고, 문이 기억하는 동안(`WINDOW_S`) 같은 `jti` 는 한 번만 연다. 다시 켜면 열쇠가 바뀌어 옛 봉투는 열리지 않는다.
- 누구를 들이고 무엇을 하게 할지는 여기서 정하지 않는다. `GuestHandler`(사람 모듈의 구현)가 정하고, 이 모듈은 사람 모듈을 import 하지 않는다(D684).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import time
import zlib
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite

from backend import connect_protocol as cp
from backend.connect_errors import ConnectError

WINDOW_S = 120                           # 손님은 호스트가 알려 준 시각으로 맞추므로 두 PC 의 시계가 달라도 된다
SEEN_MAX = 20_000
PLAIN_MAX = 8 * 1024 * 1024              # 푼 답의 상한 - 호스트가 부풀린 답으로 손님의 메모리를 채우지 못하게 한다
LINK = re.compile(r"(?:(?:https://[a-z0-9.-]+|http://127\.0\.0\.1)(?::[0-9]{1,5})?/join#|nabla-pair://join/v1/)(dev_[a-z2-7]{26})[./](niv_[A-Za-z0-9_-]{43})/?")

_SUITE = Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM)
_KID = 8


def parse_link(value: Any) -> tuple[str, str] | None:
    """초대 링크에서 `(호스트 device_id, 초대 토큰)`. 릴레이 주소는 이 앱의 설정을 쓴다 - 링크가 다른 서버로 보내지 못한다."""
    found = LINK.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 400 else None
    return (found[1], found[2]) if found else None


def make_link(relay_url: str, device_id: str, token: str) -> str:
    return f"{relay_url}/join#{device_id}.{token}"


# ── 봉투 ──────────────────────────────────────────────────────────────────────────────
def _info(op: str, device_id: str) -> bytes:
    return f"nabla-guest-v1|{op}|{device_id}".encode()


def _reply_aad(device_id: str, jti: str) -> bytes:
    return f"nabla-guest-reply-v1|{device_id}|{jti}".encode()


def _kid(public: bytes) -> bytes:
    return hashlib.sha256(public).digest()[:_KID]


def _pack(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _document(raw: bytes) -> dict[str, Any]:
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("expected an object")
    return doc


def seal_reply(reply_key: bytes, device_id: str, jti: str, document: Mapping[str, Any]) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(reply_key).encrypt(nonce, zlib.compress(_pack(document), 5), _reply_aad(device_id, jti))


def open_reply(reply_key: bytes, device_id: str, jti: str, sealed: bytes) -> dict[str, Any]:
    plain = AESGCM(reply_key).decrypt(sealed[:12], sealed[12:], _reply_aad(device_id, jti))
    inflate = zlib.decompressobj()
    raw = inflate.decompress(plain, PLAIN_MAX)
    if inflate.unconsumed_tail or not inflate.eof:
        raise ValueError("reply too large")
    return _document(raw)


def _device_message(host: str, jti: str, reply_key: bytes, ask: str) -> bytes:
    return b"nabla-guest-device-v1\n" + cp.canonical_json([host, jti, hashlib.sha256(reply_key).hexdigest(), ask]).encode()


# ── 호스트 쪽 ─────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Visitor:
    """`enter` 를 보낸 사람 - 릴레이가 확인한 Google 계정과, 그 요청에 서명한 기기."""
    google_sub: str
    supabase_user_id: str
    issuer: str
    email: str
    name: str
    device_id: str


class GuestHandler(Protocol):
    """누구를 들이고 무엇을 하게 할지 정하는 쪽(사람 모듈). 답은 손님에게 봉해서 간다."""

    async def enter(self, visitor: Visitor, ask: str, token: str | None) -> dict[str, Any]: ...

    async def call(self, request: Mapping[str, Any]) -> dict[str, Any]: ...


class Refused(Exception):
    """봉투를 열지 못한 요청 - 릴레이에 돌려줄 낱말 하나(`connect_relay.guests._HOST_ERRORS`)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class GuestDoor:
    """호스트의 문 - 열쇠를 내주고, 봉투를 열어 처리기에 건네고, 답을 봉한다."""
    identity: ed25519.Ed25519PrivateKey
    device_id: str
    handler: GuestHandler
    verify: Callable[[str, str], Awaitable[dict[str, Any]]]             # (증명, 본문 해시) -> 주장. 서명 열쇠와 `jti` 소비는 연결 쪽이 안다
    _key: x25519.X25519PrivateKey = field(default_factory=x25519.X25519PrivateKey.generate)      # gitleaks:allow - 형의 이름이지 값이 아니다
    _seen: OrderedDict[str, float] = field(default_factory=OrderedDict)

    def __post_init__(self) -> None:
        self._public = cp.x25519_public_key_bytes(self._key)

    def key(self) -> bytes:
        now = int(time.time())
        claims = [self.device_id, cp.b64url_encode(self._public), now]
        signature = self.identity.sign(b"nabla-guest-key-v1\n" + cp.canonical_json(claims).encode())
        return _pack({"identity": cp.ed25519_public_key_to_b64(self.identity), "key": claims[1], "now": now, "sig": cp.b64url_encode(signature)})

    def _open(self, op: str, sealed: bytes) -> dict[str, Any]:
        if sealed[:_KID] != _kid(self._public):
            raise Refused("key_changed")
        try:
            doc = _document(_SUITE.decrypt(sealed[_KID:], self._key, info=_info(op, self.device_id)))
            jti, stamp, doc["reply_key"] = doc["jti"], doc["ts"], cp.b64url_decode(doc["reply_key"])
            if not isinstance(jti, str) or not 16 <= len(jti) <= 64 or type(stamp) is not int or len(doc["reply_key"]) != 32:
                raise ValueError("bad envelope")
        except (InvalidTag, ValueError, KeyError, TypeError, RecursionError):
            raise Refused("refused") from None
        now = time.time()
        while self._seen and next(iter(self._seen.values())) < now:
            self._seen.popitem(last=False)
        if abs(now - stamp) > WINDOW_S:
            raise Refused("expired")
        if jti in self._seen:
            raise Refused("refused")
        if len(self._seen) >= SEEN_MAX:
            raise Refused("busy")                      # 기억을 비워 되쓰기를 여는 대신 잠시 받지 않는다
        self._seen[jti] = now + 2 * WINDOW_S
        return doc

    async def answer(self, op: str, sealed: bytes, proof: str) -> bytes:
        if op == "key":
            return self.key()
        if op not in ("enter", "call"):
            raise Refused("refused")
        doc = self._open(op, sealed)
        if op == "call":
            reply = await self.handler.call(doc)
        else:
            reply = await self._enter(doc, sealed, proof)
        return seal_reply(doc["reply_key"], self.device_id, doc["jti"], reply)

    async def _enter(self, doc: dict[str, Any], sealed: bytes, proof: str) -> dict[str, Any]:
        try:
            claims = await self.verify(proof, cp.guest_body_digest(sealed))
            ask, device = doc["ask"], doc["device"]
            public = cp.ed25519_public_key_from_b64(device["identity"])
            public.verify(cp.b64url_decode(device["sig"]), _device_message(self.device_id, doc["jti"], doc["reply_key"], ask))
            token = doc.get("token")
            if ask not in ("peek", "join", "renew", "still") or not (token is None or isinstance(token, str)):
                raise ValueError("bad ask")
        except (cp.ProtocolError, InvalidSignature, ValueError, KeyError, TypeError):
            raise Refused("refused") from None
        visitor = Visitor(claims["google_sub"], claims["sub"], claims["iss"], claims["email"], claims.get("name") or "",
                          cp.derive_device_id(cp.ed25519_public_key_bytes(public)))
        return await self.handler.enter(visitor, ask, token)


# ── 손님 쪽 ───────────────────────────────────────────────────────────────────────────
_SAY = {
    "host_offline": (503, "That computer is offline"),
    "timeout": (504, "That computer did not answer. Try again."),
    "busy": (429, "That computer is busy. Try again in a moment."),
    "rate_limited": (429, "Too many requests. Try again in a minute."),
    "host_outdated": (409, "Ask them to update Nabla on their computer"),
    "not_open": (409, "Ask them to update Nabla on their computer"),
    "host_not_found": (404, "That computer is not signed in to Nabla"),
    "own_computer": (409, "You own this organization, so open it from the Workspace menu"),
    "engine_account_unverified": (403, "Sign in to Nabla with Google first"),
}


@dataclass
class _HostKey:
    public: x25519.X25519PublicKey
    kid: bytes
    offset: int                              # 호스트 시각 - 내 시각


class GuestCaller:
    """손님의 앱이 호스트에 말하는 길. 호스트마다 확인한 열쇠를 기억하고, 바뀌었으면 한 번 다시 받아 보낸다."""

    def __init__(self, client: Callable[..., httpx.AsyncClient], token: Callable[..., Awaitable[tuple[str, str]]],
                 identity: Callable[[], ed25519.Ed25519PrivateKey]) -> None:
        self._client, self._token, self._identity = client, token, identity
        self._keys: dict[str, _HostKey] = {}

    async def _post(self, device_id: str, op: str, body: bytes) -> bytes:
        rejected = None
        for _ in range(2):
            relay, token = await self._token(rejected)
            try:
                async with self._client(timeout=cp.GUEST_TIMEOUT + 5) as client:
                    resp = await client.post(f"{relay}/v1/devices/{device_id}/guest", params={"op": op}, content=body, headers={
                        "Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"})
            except httpx.TimeoutException as exc:
                raise ConnectError(504, "timeout", _SAY["timeout"][1]) from exc
            except (httpx.HTTPError, OSError) as exc:
                raise ConnectError(502, "relay_unreachable", "Could not reach Nabla Connect. Check your internet connection.") from exc
            if resp.status_code == 200:
                return resp.content
            if resp.status_code != 401 or rejected is not None:
                break
            rejected = token                                       # 만료 전이라도 릴레이가 거절하면 한 번 새로 받는다
        if resp.status_code == 401:
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla first")
        try:
            code = resp.json().get("detail")
        except (ValueError, AttributeError):
            code = None
        if code in ("key_changed", "expired"):
            raise ConnectError(409, code, _SAY["timeout"][1])
        status, message = _SAY.get(code, (502, "Nabla Connect could not reach that computer. Try again."))
        raise ConnectError(status, code if code in _SAY else "guest_failed", message)

    async def _key(self, device_id: str) -> _HostKey:
        found = self._keys.get(device_id)
        if found is not None:
            return found
        try:
            doc = _document(await self._post(device_id, "key", b""))
            identity = cp.ed25519_public_key_from_b64(doc["identity"])
            if not cp.verify_device_id(device_id, cp.ed25519_public_key_bytes(identity)) or type(doc["now"]) is not int:
                raise ValueError("not the invited computer")
            identity.verify(cp.b64url_decode(doc["sig"]), b"nabla-guest-key-v1\n" + cp.canonical_json([device_id, doc["key"], doc["now"]]).encode())
            public = cp.x25519_public_key_from_b64(doc["key"])
        except (cp.ProtocolError, InvalidSignature, ValueError, KeyError, TypeError) as exc:
            raise ConnectError(502, "guest_failed", "That computer could not be verified") from exc
        self._keys[device_id] = found = _HostKey(public, _kid(cp.x25519_public_key_bytes(public)), doc["now"] - int(time.time()))
        return found

    async def _send(self, device_id: str, op: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        for attempt in (0, 1):
            key = await self._key(device_id)
            jti, reply_key = secrets.token_urlsafe(18), secrets.token_bytes(32)
            doc = {**fields, "jti": jti, "ts": int(time.time()) + key.offset, "reply_key": cp.b64url_encode(reply_key)}
            if op == "enter":
                me = await asyncio.to_thread(self._identity)
                doc["device"] = {"identity": cp.ed25519_public_key_to_b64(me),
                                 "sig": cp.b64url_encode(me.sign(_device_message(device_id, jti, reply_key, fields["ask"])))}
            sealed = key.kid + _SUITE.encrypt(_pack(doc), key.public, info=_info(op, device_id))
            if len(sealed) > cp.GUEST_MAX_REQUEST:
                raise ConnectError(413, "too_large", "That is too long to send")
            try:
                raw = await self._post(device_id, op, sealed)
            except ConnectError as exc:
                if attempt or exc.code not in ("key_changed", "expired"):
                    raise
                self._keys.pop(device_id, None)                   # 그 앱이 다시 켜졌거나 시계가 바뀌었다
                continue
            try:
                return open_reply(reply_key, device_id, jti, raw)
            except (InvalidTag, ValueError, zlib.error) as exc:
                raise ConnectError(502, "guest_failed", "That computer could not be verified") from exc
        raise AssertionError("unreachable")

    async def enter(self, device_id: str, ask: str, token: str | None = None) -> dict[str, Any]:
        return await self._send(device_id, "enter", {"ask": ask, **({"token": token} if token else {})})

    async def call(self, device_id: str, *, session: str, method: str, path: str, query: str = "", body: str | None = None) -> dict[str, Any]:
        return await self._send(device_id, "call", {"session": session, "method": method, "path": path, "query": query,
                                                    **({"body": body} if body is not None else {})})
