"""Nostr 열쇠의 꼴(D589) — NIP-01 의 secp256k1 열쇠, NIP-19 의 bech32 글(`npub` · `nsec`), NIP-49 의 암호 백업(`ncryptsec`).

비밀(32바이트 열쇠와 그 `nsec` 글)은 이 모듈의 인자 · 반환으로만 오간다. 어디에 두고 누구에게 보이는지는 부르는 쪽
(OS 키링 칸 하나를 쥔 신원 모듈)이 정하고, 이 모듈의 예외 문장에는 값을 싣지 않는다(고정 문장). 이 모듈은 키링 · 파일 ·
네트워크에 닿지 않는다.

- **곡선** — libsecp256k1 바인딩 `coincurve`. 비밀 열쇠는 [1, n-1] 의 32바이트 수이고 공개 키는 BIP-340 의 x 전용 32바이트다
  (NIP-01: "32-bytes lowercase hex-encoded public key"). 0 · n 이상은 `coincurve.PrivateKey` 가 거절한다.
- **bech32** — BIP-173 의 정의대로 이 모듈이 짰다(참조 구현을 옮기지 않았다). bech32m 이 아니다(NIP-19: "bech32-(not-m)"). 길이 상한은
  NIP-19 의 5,000자다 — BIP-173 의 90자를 걸면 `ncryptsec`(162자)을 읽지 못한다.
- **NIP-49** — 암호를 NFKC 로 맞추고 scrypt(salt 16바이트, r=8, p=1, 2^LOG_N)로 32바이트 열쇠를 얻어 XChaCha20-Poly1305(libsodium,
  `PyNaCl`, nonce 24바이트)로 비밀 열쇠를 싼다. 판 바이트 `0x02` · LOG_N · salt · nonce · 열쇠 보안 바이트(연관 데이터) · 암호문 48바이트를
  이은 91바이트를 `ncryptsec` 으로 bech32 한다. scrypt 는 표준 라이브러리 `hashlib.scrypt` 이고, OpenSSL 의 기본 `maxmem`(32 MiB)으로는
  LOG_N 16(64 MiB)이 돌지 않아 LOG_N 에 맞춰 올린다.

Python 의 bytes · str 은 지울 수 없다 — NIP-49 의 "zero out the memory of passwords and private keys" 를 이 모듈은 다 지키지 못한다.
그래서 비밀을 쥔 시간을 줄이는 것(함수 안 지역 변수, 캐시 없음)이 이 모듈이 하는 전부다.
"""
from __future__ import annotations

import hashlib
import secrets
import unicodedata

MAX_BECH32_LENGTH = 5000
HRP_PUBLIC = "npub"
HRP_SECRET = "nsec"
HRP_ENCRYPTED = "ncryptsec"
NIP49_VERSION = 0x02
# NIP-49 의 열쇠 보안 바이트 — 0x00 위험하게 다뤄진 적이 있다 · 0x01 그렇지 않다 · 0x02 기록하지 않는다
KEY_SECURITY_VALUES = (0x00, 0x01, 0x02)
# 이 PC 가 풀어 줄 LOG_N 의 범위 — 20 이면 scrypt 가 1 GiB 를 쓴다. 그 위는 서버 프로세스의 메모리를 넘길 수 있어 받지 않는다
MIN_LOG_N = 1
MAX_LOG_N = 20
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_NONCE_BYTES = 24
_ENCRYPTED_BYTES = 91

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_CHARSET_INDEX = {ch: i for i, ch in enumerate(_CHARSET)}
_BECH32_CONSTANT = 1
_GENERATORS = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)

# 고정 문장 — 입력 값을 싣지 않는다(인자 순서를 바꿔 부른 쪽이 비밀을 문장에 옮기지 않게)
BAD_TEXT = "That isn't a valid Nostr key"
BAD_SECRET = "That isn't a valid Nostr secret key"
BAD_BACKUP = "That isn't a valid encrypted Nostr key backup"
BAD_PASSPHRASE = "The passphrase does not open this backup"
TOO_STRONG = "This backup asks for more memory than Nabla allows to open it"


class CodecError(ValueError):
    """꼴이 틀린 입력 — 문장은 위의 고정 문장 하나다."""


class BadPassphrase(CodecError):
    """NIP-49 백업의 꼴은 맞는데 암호로 열리지 않는다(또는 암호문이 바뀌었다 — 둘은 가를 수 없다)."""


# ── bech32(BIP-173) ─────────────────────────────────────────────────────

def _polymod(values) -> int:
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for bit, generator in enumerate(_GENERATORS):
            if (top >> bit) & 1:
                checksum ^= generator
    return checksum


def _expand(hrp: str) -> list[int]:
    return [ord(ch) >> 5 for ch in hrp] + [0] + [ord(ch) & 31 for ch in hrp]


def _regroup(data, source_bits: int, target_bits: int, *, pad: bool) -> list[int]:
    """비트 묶음의 폭을 바꾼다(8 → 5 는 채움, 5 → 8 은 채움이 0 이고 4비트 이하일 때만)."""
    acc = bits = 0
    out: list[int] = []
    limit = (1 << target_bits) - 1
    for value in data:
        if value < 0 or value >> source_bits:
            raise CodecError(BAD_TEXT)
        acc = (acc << source_bits) | value
        bits += source_bits
        while bits >= target_bits:
            bits -= target_bits
            out.append((acc >> bits) & limit)
    if pad:
        if bits:
            out.append((acc << (target_bits - bits)) & limit)
    elif bits >= source_bits or (acc << (target_bits - bits)) & limit:
        raise CodecError(BAD_TEXT)
    return out


def bech32_encode(hrp: str, payload: bytes) -> str:
    """`payload`(바이트)를 사람이 읽는 접두사 `hrp` 의 bech32 글로 — 소문자."""
    words = _regroup(payload, 8, 5, pad=True)
    check = _polymod(_expand(hrp) + words + [0] * 6) ^ _BECH32_CONSTANT
    words += [(check >> 5 * (5 - i)) & 31 for i in range(6)]
    text = hrp + "1" + "".join(_CHARSET[w] for w in words)
    if len(text) > MAX_BECH32_LENGTH:
        raise CodecError(BAD_TEXT)
    return text


def bech32_decode(text: object) -> tuple[str, bytes]:
    """bech32 글 → (접두사, 바이트). 대소문자 섞임 · 길이 · 글자 · 체크섬(bech32m 은 틀린 체크섬이다)을 잰다."""
    if not isinstance(text, str):
        raise CodecError(BAD_TEXT)
    candidate = text.strip()
    if not candidate or len(candidate) > MAX_BECH32_LENGTH or any(ord(ch) < 33 or ord(ch) > 126 for ch in candidate):
        raise CodecError(BAD_TEXT)
    if candidate.lower() != candidate and candidate.upper() != candidate:
        raise CodecError(BAD_TEXT)
    candidate = candidate.lower()
    cut = candidate.rfind("1")
    if cut < 1 or cut + 7 > len(candidate):
        raise CodecError(BAD_TEXT)
    hrp, rest = candidate[:cut], candidate[cut + 1:]
    try:
        words = [_CHARSET_INDEX[ch] for ch in rest]
    except KeyError:
        raise CodecError(BAD_TEXT) from None
    if _polymod(_expand(hrp) + words) != _BECH32_CONSTANT:
        raise CodecError(BAD_TEXT)
    return hrp, bytes(_regroup(words[:-6], 5, 8, pad=False))


def _decode_as(text: object, hrp: str, size: int, message: str) -> bytes:
    try:
        found, payload = bech32_decode(text)
    except CodecError:
        raise CodecError(message) from None
    if found != hrp or len(payload) != size:
        raise CodecError(message)
    return payload


# ── 열쇠(NIP-01 · NIP-19) ───────────────────────────────────────────────

def _private_key(secret: bytes):
    import coincurve

    if not isinstance(secret, (bytes, bytearray)) or len(secret) != 32:
        raise CodecError(BAD_SECRET)
    try:
        return coincurve.PrivateKey(bytes(secret))
    except Exception:  # noqa: BLE001 — 0 · n 이상(coincurve 의 ValueError)과 그 밖의 거절을 한 문장으로
        pass
    raise CodecError(BAD_SECRET)


def new_secret() -> bytes:
    """OS 난수의 새 비밀 열쇠 32바이트 — 곡선이 받지 않는 값(0 · n 이상, 사실상 나오지 않는다)이면 다시 뽑는다."""
    while True:
        candidate = secrets.token_bytes(32)
        try:
            _private_key(candidate)
        except CodecError:
            continue
        return candidate


def public_key(secret: bytes) -> bytes:
    """비밀 열쇠 → BIP-340 의 x 전용 공개 키 32바이트."""
    return _private_key(secret).public_key_xonly.format()


def public_key_hex(secret: bytes) -> str:
    return public_key(secret).hex()


def npub_encode(pubkey: bytes) -> str:
    if not isinstance(pubkey, (bytes, bytearray)) or len(pubkey) != 32:
        raise CodecError(BAD_TEXT)
    return bech32_encode(HRP_PUBLIC, bytes(pubkey))


def npub_decode(text: object) -> bytes:
    return _decode_as(text, HRP_PUBLIC, 32, BAD_TEXT)


def nsec_encode(secret: bytes) -> str:
    _private_key(secret)
    return bech32_encode(HRP_SECRET, bytes(secret))


def nsec_decode(text: object) -> bytes:
    secret = _decode_as(text, HRP_SECRET, 32, BAD_SECRET)
    _private_key(secret)
    return secret


def looks_secret(text: object) -> bool:
    """사람이 넣은 글이 비밀 열쇠(`nsec1…`)처럼 보이는가 — 받지 않고 되돌려 보내기 전의 판정이다(값을 풀지 않는다)."""
    return isinstance(text, str) and text.strip().lower().startswith(HRP_SECRET + "1")


# ── NIP-49 ─────────────────────────────────────────────────────────────

def _normalized(passphrase: object) -> bytes:
    if not isinstance(passphrase, str) or not passphrase:
        raise CodecError(BAD_PASSPHRASE)
    return unicodedata.normalize("NFKC", passphrase).encode("utf-8")


def _derive(password: bytes, salt: bytes, log_n: int) -> bytes:
    n = 1 << log_n
    # scrypt 의 메모리는 128 · r · N 바이트(+ p 의 몫)다 — 그만큼에 여유 16 MiB 를 더해 OpenSSL 의 상한을 올린다
    maxmem = 128 * _SCRYPT_R * n + 128 * _SCRYPT_R * _SCRYPT_P + (16 << 20)
    return hashlib.scrypt(password, salt=salt, n=n, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=maxmem, dklen=32)


def encrypt_secret(secret: bytes, passphrase: str, *, log_n: int = 16, key_security: int = 0x01) -> str:
    """비밀 열쇠를 NIP-49 `ncryptsec` 글로 싼다. 같은 입력이어도 salt · nonce 가 늘 새로워 글이 다르다."""
    from nacl import bindings

    _private_key(secret)
    if type(log_n) is not int or not MIN_LOG_N <= log_n <= MAX_LOG_N:
        raise CodecError(BAD_BACKUP)
    if key_security not in KEY_SECURITY_VALUES:
        raise CodecError(BAD_BACKUP)
    salt = secrets.token_bytes(_SALT_BYTES)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    key = _derive(_normalized(passphrase), salt, log_n)
    associated = bytes([key_security])
    sealed = bindings.crypto_aead_xchacha20poly1305_ietf_encrypt(bytes(secret), associated, nonce, key)
    payload = bytes([NIP49_VERSION, log_n]) + salt + nonce + associated + sealed
    if len(payload) != _ENCRYPTED_BYTES:
        raise CodecError(BAD_BACKUP)
    return bech32_encode(HRP_ENCRYPTED, payload)


def backup_log_n(text: object) -> int:
    """백업 글의 LOG_N — 풀기 전에 메모리 몫을 잴 때 쓴다(암호가 필요 없다)."""
    payload = _decode_as(text, HRP_ENCRYPTED, _ENCRYPTED_BYTES, BAD_BACKUP)
    return payload[1]


def decrypt_secret(text: object, passphrase: str) -> tuple[bytes, int]:
    """NIP-49 `ncryptsec` 글 → (비밀 열쇠, 열쇠 보안 바이트). 암호가 틀렸거나 암호문이 바뀌었으면 `BadPassphrase`."""
    from nacl import bindings
    from nacl.exceptions import CryptoError

    payload = _decode_as(text, HRP_ENCRYPTED, _ENCRYPTED_BYTES, BAD_BACKUP)
    if payload[0] != NIP49_VERSION:
        raise CodecError(BAD_BACKUP)
    log_n = payload[1]
    if not MIN_LOG_N <= log_n:
        raise CodecError(BAD_BACKUP)
    if log_n > MAX_LOG_N:
        raise CodecError(TOO_STRONG)
    salt = payload[2:2 + _SALT_BYTES]
    nonce = payload[18:18 + _NONCE_BYTES]
    associated = payload[42:43]
    sealed = payload[43:]
    if associated[0] not in KEY_SECURITY_VALUES:
        raise CodecError(BAD_BACKUP)
    key = _derive(_normalized(passphrase), salt, log_n)
    opened = None
    try:
        opened = bindings.crypto_aead_xchacha20poly1305_ietf_decrypt(sealed, associated, nonce, key)
    except CryptoError:
        pass
    if opened is None:
        # except 밖에서 낸다 — libsodium 의 예외를 `__context__` 로 잇지 않는다
        raise BadPassphrase(BAD_PASSPHRASE)
    try:
        _private_key(opened)
    except CodecError:
        raise CodecError(BAD_BACKUP) from None
    return opened, associated[0]
