"""바깥 서비스가 부르는 주소(webhook)의 약속 - 릴레이와 이 PC 가 함께 쓴다(D824).

    바깥 서비스 --(POST)--> 릴레이 --(이 PC 가 릴레이에 열어 둔 연결)--> `HookHandler`(Routines)

- **이 PC 에는 새로 열리는 주소가 없다.** 요청은 초대받은 사람의 것(D780)과 같은 길로 온다.
- **주소의 토큰은 적어 두지 않는다.** 기기 열쇠에서 뽑으므로(`key_of` · `token_of`) 파일이나 릴레이의 자료가 새도 주소는 새지 않고, 다시 보여 줄 수 있다.
- 보내는 쪽이 우리 방식으로 봉하지 않으니 릴레이가 본문을 볼 수 있다. 그래서 릴레이는 아무것도 적거나 남기지 않고, PC 가 떨어져 있으면 맡아 두지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HOOK_VERSION = 1
# GET 과 HEAD 는 받지 않는다 - 메신저에 붙인 주소를 미리보기가 열기만 해도 돌게 된다
METHODS = ("POST", "PUT", "PATCH")
TOKEN = re.compile(r"nhk_[A-Za-z0-9_-]{43}")

MAX_BODY = 1024 * 1024
MAX_HEADERS = 64
MAX_HEADER_BYTES = 16 * 1024
CHUNK = 40 * 1024
HOST_CONCURRENCY = 8
# GitHub 는 답을 10초만 기다린다. PC 의 처리기 8초, 릴레이 9초
RELAY_TIMEOUT = 9
HOST_TIMEOUT = 8

#: PC 의 처리기가 주는 낱말과 부른 쪽이 받는 HTTP 상태
OUTCOMES = {
    "accepted": 202,            # 받았다. 곧 돈다
    "filtered": 202,            # 거르는 조건에 걸려 돌지 않는다
    "not_a_picture": 415,       # 봇의 사진을 받는 주소(D873)에 그림이 아닌 것이 왔다
    "picture_size": 413,        # 그림이 너무 크다
    "duplicate": 202,           # 이미 받은 것이다
    "combined": 202,            # 기다리는 것과 합쳤다
    "not_found": 404,           # 그런 주소가 없다
    "signature": 401,           # 서명이 맞지 않는다
    "off": 409,                 # Routine 이 꺼져 있다
    "busy": 429,                # 기다리는 것이 가득 찼다
    "daily_limit": 429,         # 오늘 몫을 다 썼다
    "failed": 500,              # 받다가 실패했다
}


@dataclass(frozen=True)
class HookRequest:
    """바깥에서 온 요청 하나. 토큰과 본문은 `repr` 에 싣지 않는다 - 오류 글과 로그로 새지 않게."""
    token: str = field(repr=False)
    method: str
    query: str = field(repr=False)                              # `?` 뒤의 글 그대로
    headers: Mapping[str, str] = field(repr=False)              # 이름은 소문자
    body: bytes = field(repr=False)
    received_at: float


class HookHandler(Protocol):
    """받은 요청으로 무엇을 할지 정하는 쪽(Routines, 봇의 사진). `key` 는 `key_of` 의 것이고, 답은 `OUTCOMES` 의 낱말 하나다."""

    async def deliver(self, request: HookRequest, key: bytes) -> str: ...


def key_of(identity: Ed25519PrivateKey) -> bytes:
    """기기 열쇠에서 뽑은 주소용 열쇠 - 이것이 새도 기기 열쇠는 알 수 없다."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"nabla-hook-key-v1").derive(identity.private_bytes_raw())


def token_of(key: bytes, hook: str) -> str:
    """`hook`(Routine 이 정한 이름)의 토큰 - 같은 PC 와 같은 이름이면 늘 같다."""
    digest = hmac.new(key, b"nabla-hook-v1\n" + hook.encode("utf-8"), hashlib.sha256).digest()
    return "nhk_" + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def address(relay_url: str, device_id: str, token: str) -> str:
    return f"{relay_url}/v1/devices/{device_id}/hooks/{token}"
