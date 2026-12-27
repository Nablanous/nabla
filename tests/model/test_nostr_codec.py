"""Nostr 열쇠의 꼴(`backend/nostr_codec.py`, D589) — 사양이 공개한 예시 값으로 잰다.

값은 모두 사양의 공개 예시다(누구의 열쇠도 아니다): NIP-19 의 `Examples` 절, NIP-49 의 `Decryption` 절 · 정규화 예시, BIP-340 의
`test-vectors.csv` 0 ~ 2 번 줄(2026-11-06 에 각 사양의 원문에서 옮겼다). `.gitleaks.toml` 의 `nostr-secret-key` 규칙에 걸리는 두 bech32
예시는 그 줄의 `gitleaks:allow` 로만 빠진다(까닭과 함께 — `test_oss_guards_workflow.py` 가 그 두 줄 밖의 허용을 막는다). 시험이 만드는 다른 열쇠는 모두 그 자리에서 뽑은 일회용이고 어디에도 찍지 않는다.
"""
from __future__ import annotations

import unicodedata

import pytest

from backend import nostr_codec as codec

# NIP-19 Examples — (bech32, 16진)
NIP19_NPUB = ("npub10elfcs4fr0l0r8af98jlmgdh9c8tcxjvz9qkw038js35mp4dma8qzvjptg",
              "7e7e9c42a91bfef19fa929e5fda1b72e0ebc1a4c1141673e2794234d86addf4e")
NIP19_NSEC = ("nsec1vl029mgpspedva04g90vltkh6fvh240zqtv9k0t9af8935ke9laqsnlfe5",  # gitleaks:allow — NIP-19 의 공개 예시(누구의 열쇠도 아니다)
              "67dea2ed018072d675f5415ecfaed7d2597555e202d85b3d65ea4e58d2d92ffa")
# NIP-49 Decryption — 암호 'nostr' · LOG_N 16 으로 풀리는 값
NIP49_BACKUP = "ncryptsec1qgg9947rlpvqu76pj5ecreduf9jxhselq2nae2kghhvd5g7dgjtcxfqtd67p9m0w57lspw8gsq6yphnm8623nsl8xn9j4jdzz84zm3frztj3z7s35vpzmqf6ksu8r89qk5z2zxfmu5gv8th8wclt0h4p"  # gitleaks:allow — NIP-49 의 공개 예시
NIP49_OPENS_TO = "3501454135014541350145413501453fefb02227e449e57cf4d3a3ce05378683"
# BIP-340 test-vectors.csv 0 ~ 2 — (곡선의 수, x 전용 공개 키)
BIP340_ROWS = (
    ("0000000000000000000000000000000000000000000000000000000000000003", "F9308A019258C31049344F85F89D5229B531C845836F99B08601F113BCE036F9"),
    ("B7E151628AED2A6ABF7158809CF4F3C762E7160F38B4DA56A784D9045190CFEF", "DFF1D77F2A671C5F36183726DB2341BE58FEAE1DA2DECED843240F7B502BA659"),
    ("C90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B14E5C9", "DD308AFEC5777E13121FA72B9CC1B7CC0139715309B086C960E18FD969774EB8"),
)
# 시험 안에서만 쓰는 약한 강도 — 실제 백업의 강도(16 · 18)는 이 PC 에서 한 번에 1초 남짓이라 왕복 시험은 낮춰 잰다
FAST = 4


def test_nip19_examples_decode_and_encode_both_ways():
    npub, pub_hex = NIP19_NPUB
    assert codec.npub_decode(npub).hex() == pub_hex
    assert codec.npub_encode(bytes.fromhex(pub_hex)) == npub
    nsec, sec_hex = NIP19_NSEC
    assert codec.nsec_decode(nsec).hex() == sec_hex
    assert codec.nsec_encode(bytes.fromhex(sec_hex)) == nsec


@pytest.mark.parametrize("number,expected", BIP340_ROWS)
def test_public_keys_match_bip340(number, expected):
    assert codec.public_key_hex(bytes.fromhex(number)) == expected.lower()


def test_public_keys_agree_with_an_independent_curve_implementation():
    """libsecp256k1(coincurve)의 x 전용 공개 키를 pyca `cryptography` 의 SECP256K1 곱셈(다른 구현)과 맞댄다."""
    from cryptography.hazmat.primitives.asymmetric import ec

    for _ in range(8):
        number = codec.new_secret()
        point = ec.derive_private_key(int.from_bytes(number, "big"), ec.SECP256K1()).public_key().public_numbers()
        assert codec.public_key(number) == point.x.to_bytes(32, "big")


def test_the_nip49_example_opens_with_its_passphrase_only():
    opened, key_security = codec.decrypt_secret(NIP49_BACKUP, "nostr")
    assert opened.hex() == NIP49_OPENS_TO and key_security == 0x00
    assert codec.backup_log_n(NIP49_BACKUP) == 16
    with pytest.raises(codec.BadPassphrase) as wrong:
        codec.decrypt_secret(NIP49_BACKUP, "nostR")
    assert str(wrong.value) == codec.BAD_PASSPHRASE


def test_the_passphrase_is_nfkc_normalized_like_the_nip49_example():
    raw = "\u212b\u2126\u1e9b\u0323"
    assert unicodedata.normalize("NFKC", raw).encode("utf-8") == bytes([0xC3, 0x85, 0xCE, 0xA9, 0xE1, 0xB9, 0xA9])
    number = codec.new_secret()
    sealed = codec.encrypt_secret(number, raw, log_n=FAST)
    assert codec.decrypt_secret(sealed, unicodedata.normalize("NFKC", raw))[0] == number   # 같은 글의 다른 꼴로도 열린다


def test_an_encrypted_backup_round_trips_and_is_fresh_every_time():
    number = codec.new_secret()
    first = codec.encrypt_secret(number, "correct horse battery staple", log_n=FAST, key_security=0x01)
    second = codec.encrypt_secret(number, "correct horse battery staple", log_n=FAST, key_security=0x01)
    assert first != second                                                       # salt · nonce 가 새롭다
    assert first.startswith("ncryptsec1") and len(first) == 162
    assert codec.decrypt_secret(first, "correct horse battery staple") == (number, 0x01)
    assert codec.backup_log_n(first) == FAST


def test_a_tampered_backup_does_not_open():
    number = codec.new_secret()
    hrp, payload = codec.bech32_decode(codec.encrypt_secret(number, "a long passphrase", log_n=FAST))
    for index in (2, 30, 42, 60, 90):                                            # salt · nonce · 보안 바이트 · 암호문 · 태그
        broken = bytearray(payload)
        broken[index] ^= 0x01
        text = codec.bech32_encode(hrp, bytes(broken))
        with pytest.raises(codec.CodecError):
            codec.decrypt_secret(text, "a long passphrase")


def test_oversized_scrypt_cost_is_refused_before_any_work():
    number = codec.new_secret()
    hrp, payload = codec.bech32_decode(codec.encrypt_secret(number, "a long passphrase", log_n=FAST))
    heavy = bytearray(payload)
    heavy[1] = codec.MAX_LOG_N + 1
    with pytest.raises(codec.CodecError) as refused:
        codec.decrypt_secret(codec.bech32_encode(hrp, bytes(heavy)), "a long passphrase")
    assert str(refused.value) == codec.TOO_STRONG
    with pytest.raises(codec.CodecError):
        codec.encrypt_secret(number, "a long passphrase", log_n=codec.MAX_LOG_N + 1)


def test_bech32_rules():
    npub, _ = NIP19_NPUB
    assert codec.bech32_decode(npub.upper())[0] == "npub"                       # 한 가지 대소문자는 받는다
    for bad in (npub[:20] + npub[20].upper() + npub[21:],                         # 섞인 대소문자
                npub[:-1] + ("q" if npub[-1] != "q" else "p"),                    # 체크섬
                npub.replace("1", "b", 1),                                        # 나눔 글자 없음
                "npub1" + "b" * 58,                                               # bech32 밖의 글자
                "", "   ", 42, None):
        with pytest.raises(codec.CodecError):
            codec.bech32_decode(bad)
    with pytest.raises(codec.CodecError):                                         # 공개 키 자리에 비밀 열쇠 글
        codec.npub_decode(NIP19_NSEC[0])
    with pytest.raises(codec.CodecError):
        codec.nsec_decode(npub)


def test_bech32m_checksums_are_not_bech32():
    """NIP-19 는 bech32 다(bech32m 이 아니다) — bech32m 상수로 만든 체크섬은 틀린 체크섬이다."""
    words = codec._regroup(bytes(32), 8, 5, pad=True)
    check = codec._polymod(codec._expand("npub") + words + [0] * 6) ^ 0x2BC830A3
    text = "npub1" + "".join(codec._CHARSET[w] for w in words + [(check >> 5 * (5 - i)) & 31 for i in range(6)])
    with pytest.raises(codec.CodecError):
        codec.bech32_decode(text)


def test_the_length_limit_is_nip19s_not_bip173s():
    long_text = codec.bech32_encode("nprofile", bytes(200))                       # 90자를 넘는다
    assert len(long_text) > 90 and codec.bech32_decode(long_text) == ("nprofile", bytes(200))
    with pytest.raises(codec.CodecError):
        codec.bech32_encode("x", bytes(4000))                                     # 5,000자를 넘는다


def test_invalid_curve_numbers_are_refused():
    for number in (bytes(32), bytes.fromhex("FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141"), b"short"):
        with pytest.raises(codec.CodecError):
            codec.public_key(number)
        with pytest.raises(codec.CodecError):
            codec.nsec_encode(number)


def test_error_messages_never_echo_the_input():
    canary = "nsec1" + "q" * 58
    for call in (lambda: codec.nsec_decode(canary), lambda: codec.npub_decode(canary), lambda: codec.decrypt_secret(canary, "x")):
        with pytest.raises(codec.CodecError) as refused:
            call()
        assert canary not in str(refused.value) and refused.value.__cause__ is None


def test_looks_secret_only_flags_the_nsec_prefix():
    assert codec.looks_secret("  NSEC1abc") and codec.looks_secret(NIP19_NSEC[0])
    assert not codec.looks_secret(NIP19_NPUB[0]) and not codec.looks_secret("ncryptsec1abc") and not codec.looks_secret(None)
