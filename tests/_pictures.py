"""시험용 그림 바이트(D593) - 실제 사진을 저장소에 넣지 않으려고 표준 라이브러리로 만든다.

`png` 는 눈 둘이 있는 둥근 얼굴을 그린 진짜 PNG 다(브라우저가 그린다). `jpeg_head` · `webp_*_head` 는 머리만 맞춘 바이트다 - 크기 읽기(`bot_identity.sniff`)를 재는 데만 쓴다.
"""
from __future__ import annotations

import base64
import struct
import zlib


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png(width: int = 64, height: int = 64, rgb: tuple[int, int, int] = (80, 120, 230), *, eyes: bool = True) -> bytes:
    """둥근 얼굴(투명 바탕 위의 원, 흰 눈 둘)의 RGBA PNG."""
    cx, cy, r = (width - 1) / 2, (height - 1) / 2, min(width, height) / 2 - 1
    eye_r = max(1.0, r * 0.14)
    left, right, eye_y = (cx - r * 0.35, cy - r * 0.15), (cx + r * 0.35, cy - r * 0.15), cy - r * 0.15
    rows = bytearray()
    for y in range(height):
        rows.append(0)                                   # 줄마다의 거르기 표지(없음)
        for x in range(width):
            if (x - cx) ** 2 + (y - cy) ** 2 > r * r:
                rows += b"\x00\x00\x00\x00"
            elif eyes and min((x - left[0]) ** 2, (x - right[0]) ** 2) + (y - eye_y) ** 2 <= eye_r * eye_r:
                rows += b"\xff\xff\xff\xff"
            else:
                rows += bytes((*rgb, 255))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + _chunk(b"IEND", b""))


def png_head(width: int, height: int) -> bytes:
    """크기만 적은 PNG 머리 - 작은 파일이 거대한 그림이라고 말하는 경우."""
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + _chunk(b"IEND", b"")


def jpeg_head(width: int, height: int) -> bytes:
    """SOI · APP0(JFIF) · SOF0 · EOI - 크기 읽기만 재는 JPEG 머리."""
    app0 = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", len(app0) + 2) + app0
            + b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof + b"\xff\xd9")


def webp_lossless_head(width: int, height: int) -> bytes:
    payload = b"\x2f" + struct.pack("<I", (width - 1) | ((height - 1) << 14)) + b"\x00" * 8
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def webp_extended_head(width: int, height: int) -> bytes:
    payload = b"\x10\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    chunk = b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def webp_lossy_head(width: int, height: int) -> bytes:
    payload = b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\x00" * 4
    chunk = b"VP8 " + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def data_url(data: bytes, kind: str = "image/png") -> str:
    return f"data:{kind};base64," + base64.b64encode(data).decode("ascii")
