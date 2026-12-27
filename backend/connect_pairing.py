"""Nabla Connect 의 일회용 페어링 코드(D725) - 호스트가 화면에 띄운 짧은 코드로 새 기기의 키를 승인한다.

코드는 두 컴퓨터 밖으로 나가지 않는다. 양쪽이 코드에서 scrypt 로 같은 키를 만들고 그 키로 만든 HMAC 꼬리표만 주고받는다 - 기기의 것은 기기가 서명한
mint proof 안에, 호스트의 것은 그 기기만 푸는 답 안에 들어간다. Relay 는 꼬리표를 나를 뿐이라 코드를 모르고, 다른 호스트로 바꿔치지도 못한다.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable

from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from backend import connect_protocol as cp

CODE_LENGTH = 8
CODE_TTL_S = 300
MAX_ATTEMPTS = 5
SCRYPT_N = 2**17  # 한 번 재는 데 약 0.3초 · 128MB - 꼬리표를 본 Relay 가 5분 안에 35비트를 다 맞혀 보지 못하게 한다

_LOOKALIKES = str.maketrans("OIL", "011")
_LINK_RE = re.compile(r"nabla-pair://relay/v1/(dev_[a-z2-7]{26})/([0-9A-Za-z]{8})/?", re.ASCII)


def normalize_code(text: str) -> str | None:
    """사람이 친 코드의 정본 꼴 - 대소문자 · 빈칸 · 붙임표 · 닮은 글자(O · I · L)를 흡수하고, 코드일 수 없으면 None."""
    code = re.sub(r"[\s-]", "", text).upper().translate(_LOOKALIKES)
    if len(code) != CODE_LENGTH or any(ch not in cp.CROCKFORD_BASE32_ALPHABET for ch in code):
        return None
    return code


def locator(host_device_id: str) -> str:
    """코드의 첫 글자 - 호스트의 공개 id 에서 나오므로 비밀이 아니고, 새 기기가 계정의 어느 컴퓨터에 물을지 고르는 데만 쓴다."""
    digest = hashlib.sha256(f"nabla-connect-pairing-v1:locator:{host_device_id}".encode("utf-8")).digest()
    return cp.CROCKFORD_BASE32_ALPHABET[digest[0] >> 3]


def pairing_link(host_device_id: str, code: str) -> str:
    """QR 과 링크가 함께 쓰는 주소 - Relay 주소를 담지 않아, 남이 만든 링크가 로그인할 곳을 바꾸지 못한다."""
    return f"nabla-pair://relay/v1/{host_device_id}/{code}"


@dataclass(frozen=True)
class PairingInput:
    code: str
    device_id: str | None = None  # 링크에만 있다


def parse_pairing_input(text: str) -> PairingInput | None:
    """새 기기에 들어온 글(친 코드 또는 붙여넣은 링크)을 푼다."""
    raw = text.strip()
    link = _LINK_RE.fullmatch(raw)
    code = normalize_code(link.group(2) if link else raw)
    if code is None:
        return None
    return PairingInput(code=code, device_id=link.group(1) if link else None)


@dataclass(frozen=True)
class PairingTags:
    client: str
    host: str


def pairing_tags(
    code: str,
    *,
    host_device_id: str,
    client_jkt: str,
    client_enc_pub: str,
    requested_role: str,
    jti: str,
) -> PairingTags:
    """이 요청 하나에만 맞는 꼬리표 한 쌍 - 호스트 · 기기 키 · 암호화 키 · 요청 번호를 모두 소금에 넣어 다른 요청으로 옮겨 쓰지 못한다. 느리므로 `TagWorker` 로 부른다."""
    transcript = json.dumps(
        ["nabla-connect-pairing-v1", host_device_id, client_jkt, client_enc_pub, requested_role, jti],
        separators=(",", ":"),
    )
    salt = hashlib.sha256(transcript.encode("utf-8")).digest()
    key = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=8, p=1).derive(code.encode("ascii"))
    return PairingTags(
        client=cp.b64url_encode(hmac.digest(key, b"client", "sha256")),
        host=cp.b64url_encode(hmac.digest(key, b"host", "sha256")),
    )


class TagWorker:
    """꼬리표 계산 한 자리. 요청이 끊겨도 돌던 계산이 끝나야 비므로, 계산이 겹쳐 돌지 않는다.

    새 기기 쪽과 호스트 쪽이 하나씩 따로 쓴다 - 이 컴퓨터에 몰려 들어온 코드가, 이 컴퓨터가 띄운 코드의 확인을 늦추지 않는다.
    """

    def __init__(self) -> None:
        self._running: asyncio.Task[PairingTags] | None = None

    @property
    def busy(self) -> bool:
        return self._running is not None and not self._running.done()

    async def work_out(self, code: str, **request: str) -> PairingTags:
        while self.busy:
            await asyncio.wait({self._running})
        self._running = asyncio.create_task(asyncio.to_thread(pairing_tags, code, **request))
        return await asyncio.shield(self._running)


@dataclass
class _Offer:
    id: str
    code: str
    host_device_id: str
    expires_at: int
    expires_mono: float
    latest_clock: float
    expired: bool = False
    attempts: int = 0  # 코드를 잰 횟수 - 소비된 뒤에는 그 기기의 재시도 횟수
    checking: bool = False  # 지금 이 코드의 꼬리표(scrypt)를 재는 중이다
    delivering: int = 0  # 코드를 소비한 기기에 자격을 발급 · 전달하는 중이다
    client_jkt: str = ""  # 이 코드를 소비한 기기의 키
    client_label: str = ""
    paired: bool = False  # 그 기기가 이 컴퓨터를 쓸 수 있다
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    on_end_callbacks: list[Callable[[], None]] = field(default_factory=list)

    def end(self) -> None:
        self.ended.set()
        callbacks = list(self.on_end_callbacks)
        self.on_end_callbacks.clear()
        for cb in callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass


class PairingDesk:
    """호스트가 띄운 코드 하나. 메모리에만 있고, 새로 만들거나 창을 닫거나 호스트 터널이 멈추면 사라진다."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._monotonic = monotonic
        self._offer: _Offer | None = None
        self._checking = asyncio.Lock()
        self._worker = TagWorker()

    def open(self, host_device_id: str) -> dict[str, Any]:
        previous = self._offer
        secret = "".join(secrets.choice(cp.CROCKFORD_BASE32_ALPHABET) for _ in range(CODE_LENGTH - 1))
        now = float(self._clock())
        offer = _Offer(
            id="pair_" + secrets.token_hex(8),
            code=locator(host_device_id) + secret,
            host_device_id=host_device_id,
            expires_at=int(now) + CODE_TTL_S,
            expires_mono=float(self._monotonic()) + CODE_TTL_S,
            latest_clock=now,
        )
        self._offer = offer
        if previous is not None:
            previous.end()
        return {
            **self._view(offer),
            "code": f"{offer.code[:4]}-{offer.code[4:]}",
            "link": pairing_link(host_device_id, offer.code),
        }

    def status(self, offer_id: str) -> dict[str, Any] | None:
        """창이 묻는 상태 - 코드와 링크는 다시 주지 않는다."""
        offer = self._offer
        return self._view(offer) if offer is not None and offer.id == offer_id else None

    def close(self, offer_id: str) -> None:
        if self._offer is not None and self._offer.id == offer_id:
            closing = self._offer
            self._offer = None
            closing.end()

    def clear(self) -> None:
        closing = self._offer
        self._offer = None
        if closing is not None:
            closing.end()

    def paired(self, client_jkt: str) -> None:
        """이 기기가 이 컴퓨터를 쓸 수 있게 됐다 - 코드를 소비한 기기이면 창이 그렇게 말한다."""
        if self._offer is not None and self._offer.client_jkt == client_jkt:
            self._offer.paired = True

    @contextmanager
    def delivering(self, offer: _Offer | None):
        """코드를 소비한 기기에 자격을 만들고 전하는 동안 다섯째 재시도도 `waiting` 을 유지한다."""
        if offer is None:
            yield
            return
        offer.delivering += 1
        try:
            yield
        finally:
            offer.delivering = max(0, offer.delivering - 1)

    def removed(self, client_jkt: str) -> None:
        """호스트가 이 기기를 뺐다 - 제가 소비한 코드로 돌아올 수 없고, 그 코드는 다른 기기도 쓸 수 없다."""
        if self._offer is not None and self._offer.client_jkt == client_jkt:
            closing = self._offer
            self._offer = None
            closing.end()

    def shows(self, code: str) -> bool:
        """이 컴퓨터가 지금 띄운 코드인가 - 코드를 만든 컴퓨터에 되친 사람에게 알려 준다."""
        return self._offer is not None and hmac.compare_digest(self._offer.code, code)

    def active_offer(self) -> _Offer | None:
        """지금 살아 있는 코드 제안을 돌려준다(닫혔거나 만료됐으면 None)."""
        offer = self._offer
        return offer if offer is not None and not self._expired(offer) else None

    def is_offer_active(self, offer: _Offer | None, client_jkt: str) -> bool:
        """자격 발급 전에 검증한 바로 그 코드 제안이 여전히 닫히거나 바뀌거나 만료되지 않았는지 확인한다."""
        if offer is None or self._offer is not offer or self._expired(offer):
            return False
        if offer.client_jkt not in ("", client_jkt):
            return False
        return offer.attempts < MAX_ATTEMPTS if not offer.client_jkt else offer.attempts <= MAX_ATTEMPTS

    async def wait_offer_ended(self, offer: _Offer, client_jkt: str, *, poll_s: float = 0.02) -> None:
        """답 전달이 확정되기 전까지 코드 제안이 닫히거나 바뀌거나 만료되는지 감시한다."""
        while self.is_offer_active(offer, client_jkt):
            try:
                await asyncio.wait_for(offer.ended.wait(), timeout=poll_s)
            except asyncio.TimeoutError:
                pass

    async def redeem(
        self,
        proof: cp.ClientMintProofClaims,
        *,
        client_label: str,
    ) -> str | None:
        """기기의 꼬리표가 맞으면 그 키로 코드를 소비하고 호스트의 꼬리표를 준다. 거절은 까닭 없이 None 이다.

        한 번에 하나씩, 시도를 먼저 세고 재므로 동시에 보내도 `MAX_ATTEMPTS` 를 넘겨 맞혀 볼 수 없다.
        """
        async with self._checking:
            offer = self._offer
            if offer is None or not self._open_to(offer, proof.client_jkt):
                return None
            offer.attempts += 1
            if proof.requested_role != "client":
                return None
            offer.checking = True
            try:
                tags = await self._worker.work_out(
                    offer.code,
                    host_device_id=offer.host_device_id,
                    client_jkt=proof.client_jkt,
                    client_enc_pub=proof.client_enc_pub,
                    requested_role=proof.requested_role,
                    jti=proof.jti,
                )
            finally:
                offer.checking = False
            # 재는 동안 창을 닫았거나 시간이 지났으면 맞는 코드도 받지 않는다
            if self._offer is not offer or self._expired(offer):
                return None
            if not hmac.compare_digest(tags.client, proof.pairing_proof):
                return None
            if not offer.client_jkt:
                offer.client_jkt, offer.client_label = proof.client_jkt, client_label
                offer.attempts = 0  # 이제부터는 이 기기의 재시도를 센다
            return tags.host

    def _expired(self, offer: _Offer) -> bool:
        if offer.expired:
            return True
        now = float(self._clock())
        if now > offer.latest_clock:
            offer.latest_clock = now
        if offer.latest_clock >= offer.expires_at or float(self._monotonic()) >= offer.expires_mono:
            offer.expired = True
            offer.end()
        return offer.expired

    def _open_to(self, offer: _Offer, client_jkt: str) -> bool:
        if self._expired(offer) or offer.attempts >= MAX_ATTEMPTS:
            return False
        return offer.client_jkt in ("", client_jkt)  # 소비된 코드는 답을 잃은 그 기기의 재시도만 받는다

    def _view(self, offer: _Offer) -> dict[str, Any]:
        expired = self._expired(offer)
        if offer.paired:
            status = "paired"
        elif offer.attempts >= MAX_ATTEMPTS and not offer.client_jkt and not offer.checking:
            status = "locked"
        elif (offer.attempts >= MAX_ATTEMPTS and not offer.checking and offer.delivering == 0) or expired:
            status = "expired"
        else:
            status = "waiting"
        return {
            "id": offer.id,
            "status": status,
            "expires_at": offer.expires_at,
            "device": {"client_jkt": offer.client_jkt, "label": offer.client_label} if offer.client_jkt else None,
        }
