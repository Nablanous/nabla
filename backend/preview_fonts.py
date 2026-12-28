"""문서 미리보기의 한중일 글꼴(D875) - `GET /api/preview-fonts/{name}`.

Word · Excel · PowerPoint 미리보기의 엔진은 시스템 글꼴을 보지 못하고 받은 글꼴로만 그린다. 그래서 화면 묶음이 Noto CJK 다섯(35 MB)을 갖는데,
Windows 설치 파일은 그 다섯을 싣지 않는다(`desktop/scripts/stage-app.mjs`). 화면은 제 묶음에 없는 글꼴만 여기에 묻는다
(`runtime/apps/web/src/nabla/previewFonts.ts`).

- 이 PC 의 브라우저가 곧바로 물으면 이 PC 에 깔린 글꼴을 준다. Noto 가 대신하던 바로 그 글꼴이고, 밖으로 나가는 요청이 없다.
- 다른 기기의 화면에는 이 PC 의 글꼴을 넘기지 않는다(Windows 의 글꼴은 나눠 줄 수 없다). 그때와, 이 PC 에 그 글꼴이 없을 때만 Noto 를
  GitHub 에서 한 번 받는다. 고정한 커밋의 파일을 크기와 sha256 으로 확인하고 `runs/cache/fonts` 에 둔다.
- 받지 못하면 503 이고, 화면은 그 글꼴 없이 그린다.
"""
from __future__ import annotations

import hashlib
import logging
import os
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from backend import atomic_io, http_guard, safepath, storage

_log = logging.getLogger("nabla.preview_fonts")
router = APIRouter()

#: 화면이 쓰는 글꼴 꾸러미의 판(`runtime/pnpm-lock.yaml`). 아래 표의 크기와 해시는 이 판의 파일과 같다
PACKAGE = "@betteroffice/fonts-cjk@0.4.0"
#: 받는 곳 - Noto CJK 저장소의 고정한 커밋. 이 서버(GitHub)에 이 PC 의 주소가 보인다
NOTO = "https://raw.githubusercontent.com/notofonts/noto-cjk/f8d157532fbfaeda587e826d4cd5b21a49186f7c/"
#: 받지 못한 글꼴을 다시 청하기까지의 초 - 인터넷이 없는 PC 에서 문서를 열 때마다 기다리지 않게
RETRY_AFTER = 60.0
#: 외곽선으로 그릴 때 쓰지 않는 표 - 작은 글자의 비트맵, 크기별 너비, 서명
_UNUSED_TABLES = frozenset((b"EBDT", b"EBLC", b"EBSC", b"DSIG", b"hdmx", b"LTSH", b"VDMX"))
_OUTLINES = (b"\0\1\0\0", b"OTTO", b"true")

#: 시험이 바꿔 끼우는 전송로
_transport: Optional[httpx.BaseTransport] = None


@dataclass(frozen=True)
class Face:
    installed: tuple[str, ...]          # Windows 글꼴 폴더의 파일. 앞의 것부터 찾는다
    path: str                           # `NOTO` 안의 자리
    size: int
    sha256: str
    lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)


FACES = {
    "NotoSansKR-Regular.otf": Face(
        ("malgun.ttf",), "Sans/SubsetOTF/KR/NotoSansKR-Regular.otf",
        4644748, "69975a0ac8472717870aefeab0a4d52739308d90856b9955313b2ad5e0148d68"),
    "NotoSansJP-Regular.otf": Face(
        # Yu Gothic 은 Medium 이 먼저다 - Regular 는 Noto 보다 한참 가늘다
        ("YuGothM.ttc", "YuGothR.ttc", "msgothic.ttc"), "Sans/SubsetOTF/JP/NotoSansJP-Regular.otf",
        4533028, "dff723ba59d57d136764a04b9b2d03205544f7cd785a711442d6d2d085ac5073"),
    "NotoSansSC-Regular.otf": Face(
        ("msyh.ttc",), "Sans/SubsetOTF/SC/NotoSansSC-Regular.otf",
        8331336, "faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9"),
    "NotoSansTC-Regular.otf": Face(
        ("msjh.ttc",), "Sans/SubsetOTF/TC/NotoSansTC-Regular.otf",
        5683368, "5bab0cb3c1cf89dde07c4a95a4054b195afbcfe784d69d75c340780712237537"),
    "NotoSerifSC-Regular.otf": Face(
        ("simsun.ttc",), "Serif/SubsetOTF/SC/NotoSerifSC-Regular.otf",
        11625800, "e8f396decc1f0963a016a989c3d8852e863d1350996f573860a80767c83a1cd3"),
}
#: 이름 → 마지막으로 받지 못한 때(단조 시계)
_failed: dict[str, float] = {}


class Unavailable(Exception):
    """이 PC 에 없고 받지도 못한 글꼴."""


def _system_folder() -> Optional[Path]:
    """Windows 의 글꼴 폴더. 다른 운영체제에는 없다. 시험 monkeypatch 지점."""
    return Path(os.environ.get("SystemRoot") or r"C:\Windows") / "Fonts" if os.name == "nt" else None


def alone(data: bytes) -> bytes:
    """글꼴 파일의 첫 글꼴을 홀로 선 파일로 낸다. 문서 엔진과 브라우저의 `FontFace` 는 여러 글꼴의 모음(.ttc)을 읽지 못한다."""
    start = struct.unpack_from(">I", data, 12)[0] if data[:4] == b"ttcf" else 0
    kind, count = struct.unpack_from(">4sH", data, start)
    if kind not in _OUTLINES:
        raise ValueError("not an outline font")
    rows = [struct.unpack_from(">4sIII", data, start + 12 + 16 * i) for i in range(count)]
    rows = [row for row in rows if row[0] not in _UNUSED_TABLES]
    if not rows:
        raise ValueError("a font without tables")
    power = len(rows).bit_length() - 1
    at = 12 + 16 * len(rows)
    head = [struct.pack(">4sHHHH", kind, len(rows), 16 << power, power, 16 * len(rows) - (16 << power))]
    body = []
    for tag, checksum, where, size in rows:
        table = data[where:where + size]
        if len(table) != size:
            raise ValueError(f"the {tag!r} table is cut short")
        table += bytes(-size % 4)
        head.append(struct.pack(">4sIII", tag, checksum, at, size))
        body.append(table)
        at += len(table)
    return b"".join(head + body)


def installed(face: Face) -> Optional[bytes]:
    """이 PC 에 깔린 글꼴. 없거나 읽지 못하면 None."""
    folder = _system_folder()
    for name in face.installed if folder is not None else ():
        try:
            return alone((folder / name).read_bytes())
        except (OSError, ValueError, struct.error) as exc:
            _log.info("%s is not usable (%s)", name, type(exc).__name__)
    return None


def _kept(name: str) -> Path:
    root = storage.runs_dir()
    kept = safepath.child(root / "cache" / "fonts", name)
    if kept is None or not safepath.inside(root, kept):
        raise Unavailable("Invalid font cache path")
    return kept


def _checked(face: Face, data: bytes) -> bool:
    return len(data) == face.size and hashlib.sha256(data).hexdigest() == face.sha256


def _download(face: Face) -> bytes:
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), transport=_transport, follow_redirects=False, trust_env=False,
                      headers={"User-Agent": "nabla", "Accept-Encoding": "identity"}) as http:
        with http.stream("GET", NOTO + face.path) as answer:
            answer.raise_for_status()
            data = bytearray()
            for part in answer.iter_bytes():
                data += part
                if len(data) > face.size:
                    break
    if not _checked(face, bytes(data)):
        raise Unavailable("the downloaded font is not the pinned one")
    return bytes(data)


def noto(name: str) -> bytes:
    """Noto 글꼴 - 이미 받은 것, 없으면 받아서 남긴다. 함께 온 요청은 한 번만 받는다."""
    face = FACES[name]
    kept = _kept(name)
    with face.lock:
        try:
            data = kept.read_bytes()
            if _checked(face, data):
                return data
        except OSError:
            pass
        tried = _failed.get(name)
        if tried is not None and time.monotonic() - tried < RETRY_AFTER:
            raise Unavailable("the last download failed a moment ago")
        try:
            data = _download(face)
        except (httpx.HTTPError, Unavailable) as exc:
            _failed[name] = time.monotonic()
            _log.warning("Could not download %s (%s)", name, type(exc).__name__)
            raise Unavailable(str(exc)) from exc
        _failed.pop(name, None)
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            atomic_io.write_bytes(kept, data)
        except OSError as exc:                     # 남기지 못해도 이번 문서는 그린다
            _log.warning("Could not keep %s (%s)", name, type(exc).__name__)
        return data


@router.get("/preview-fonts/{name}")
def get_preview_font(name: str, request: Request) -> Response:
    face = FACES.get(name)
    if face is None:
        raise HTTPException(404, "Unknown font")
    # 자동 세션과 같은 판정이다 - 프록시와 원격 접속을 거친 요청은 다른 기기의 것으로 본다
    here = http_guard.transport_verdict(request.scope, request.headers) is None
    data = installed(face) if here else None
    if data is None:
        try:
            data = noto(name)
        except Unavailable:
            raise HTTPException(503, "This font could not be downloaded. Check the internet connection and open the file again.") from None
    return Response(data, media_type="font/otf" if data[:4] == b"OTTO" else "font/ttf",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})
