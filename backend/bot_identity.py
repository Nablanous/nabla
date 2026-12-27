"""봇 대화의 화자 신원(D593)의 규칙 - 연결 하나를 나눠 쓰는 여러 봇(Grok Bot 의 Alpha PM · Beta PM · Gamma PM …)이 저마다의 이름과 얼굴로 선다.

이 모듈은 꼴만 안다 - 이름 · id 규칙, 그림 검사, 인자 읽기, MCP clientInfo 읽기. 표준 라이브러리만 쓰므로 stdio 다리
(`nabla mcp` - 도구 스키마 · clientInfo) 와 CLI(`nabla chat … --caller-avatar`)가 서버 모듈 없이 불러 쓴다. 등록부 · 그림 저장 · 화면에 싣기는 `backend/bot_callers.py`,
대화 문서의 칸은 `sessions`, 시작 · 보내기의 판정은 `chat_operate` 다.

- **출처는 둘이다.** (1) 인자 `caller`(`{id?, name?, avatar?}`) - `chat_start` · `chat_send` 의 MCP 인자 · REST 본문 · `nabla mcp call` 의 JSON ·
  `nabla chat start|send --caller-*`. 엄격하다: 틀리면 400 이고 봇이 고칠 문장을 받는다. (2) stdio 다리가 받은 MCP `initialize` 의 `clientInfo` - `title` 이 이름,
  `icons` 의 data: 그림이 얼굴이다(MCP 2025-11-25 의 `Implementation`). 다리가 본문의 `client` 칸으로 싣고 너그럽다: 틀리거나 막히면 버리고 연결의 이름으로 선다
  (clientInfo 하나 때문에 봇의 호출이 실패하지 않는다). 둘 다 있으면 `caller` 가 이긴다. `title` 없는 clientInfo 는 쓰지 않는다 - `name` 은 프로그램의 이름(`claude-ai`
  따위)이라 사람이 정한 연결의 이름을 덮지 않게 한다.
- **신원은 봇이 스스로 말한 것이다.** 진짜 신원은 연결(열쇠)이다 - 화면은 늘 `via MCP` 와 그 연결의 이름(사람이 정한다)을 함께 보이고, 승인 카드가 그 연결을 말한다.
  사람 · Nabla 의 자리 이름(`RESERVED`)은 받지 않는다. 이름은 한 줄의 보이는 글자다 - 줄바꿈 · 제어 · 서식 문자(양방향 덮어쓰기 · 폭 없는 글자)가 없다.
- **그림.** PNG · JPEG · WebP 의 `data:` URL 만, `AVATAR_BYTES` 바이트 · 한 변 `AVATAR_SIDE` 픽셀까지다. 크기는 파일 머리에서 읽는다 - 작은 파일이 거대한 그림으로 풀려
  사람의 브라우저를 잡아먹지 않게. SVG 는 글이라 스크립트를 품을 수 있어 받지 않고, https 주소는 가져오지 않는다(이 기능은 바깥으로 요청하지 않는다).

틀린 값은 `CallerError`(문장은 영어 고정이고 요청의 값을 되비추지 않는다)다 - 서버 쪽(`bot_callers.claim`)이 400 으로 바꾼다.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

NAME_CHARS = 80                      # 표시 이름 - 봇 대화의 `operator.name`(`sessions.OPERATOR_NAME_MAX`) · 개인 에이전트 이름(`reports.AGENT_NAME_CHARS`)과 같다
ID_CHARS = 48
AVATAR_BYTES = 256 * 1024            # 그림 하나의 바이트 상한
AVATAR_SIDE = 1024                   # 그림 한 변의 픽셀 상한
AVATAR_URL_CHARS = 350_000           # data: URL 의 글자 상한 - AVATAR_BYTES 의 base64(349,528자) + 머리
ICONS_READ = 16                      # clientInfo 의 icons 가운데 보는 수
FIELDS = ("id", "name", "avatar")
# 그림 꼴 → 파일 확장자. `image/jpg` 는 흔한 잘못이라 `image/jpeg` 로 읽는다
TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_ALIASES = {"image/jpg": "image/jpeg"}
# 사람 · Nabla 의 자리 이름 - 화면이 사람의 줄(`You`)과 플랫폼(Nabla · 설계 어시스턴트 Del)에 쓰는 이름이다. 봇이 이 이름으로 서면 누가 말했는지 헷갈린다
RESERVED = frozenset({"you", "me", "owner", "the owner", "nabla", "del", "system"})

# 꼴은 패턴 글로 두고 `re.fullmatch` 로 잰다(`re` 가 컴파일한 것을 기억한다)
ID_PATTERN = r"[a-z0-9][a-z0-9-]{0,47}"
REF_PATTERN = r"sha256:([0-9a-f]{64})"
_DATA_URL = r"data:([A-Za-z0-9.+/-]{1,40});base64,([A-Za-z0-9+/]*={0,2})"
# JPEG 의 프레임 머리(SOFn) - 크기를 든다. C4(DHT) · C8(JPG) · CC(DAC)은 이름만 비슷하다
_SOF = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})

CALLER_HINT = "caller holds id, name and avatar"
ID_HINT = f"caller.id is 1-{ID_CHARS} lowercase letters, digits or hyphens, starting with a letter or digit"
NAME_HINT = f"caller.name is one line of 1-{NAME_CHARS} characters"
RESERVED_HINT = "caller.name can't be a name Nabla uses for people or for itself"
NEED_NAME = "caller needs a name, or the id of a caller this connection sent before"
AVATAR_HINT = (f"caller.avatar must be a data: URL of a PNG, JPEG or WebP picture (data:image/png;base64,...), at most "
               f"{AVATAR_BYTES // 1024} KB and {AVATAR_SIDE} pixels a side. Nabla does not fetch https addresses")

MISSING: Any = object()              # 칸이 없다 - 등록부의 값을 그대로 둔다(None 은 그림을 지운다)


class CallerError(ValueError):
    """`caller` · 그림이 틀렸다 - 문장은 봇이 고칠 수 있는 영어 한 줄이다."""


def valid_id(value: Any) -> bool:
    """봇 id 의 꼴 - 소문자 · 숫자 · 하이픈 1~`ID_CHARS` 자, 글자나 숫자로 시작한다."""
    return isinstance(value, str) and re.fullmatch(ID_PATTERN, value) is not None


def ref_digest(value: Any) -> Optional[str]:
    """그림 주소(`sha256:<hex>`) → 해시, 꼴이 아니면 None."""
    m = re.fullmatch(REF_PATTERN, value) if isinstance(value, str) else None
    return m.group(1) if m else None


@dataclass(frozen=True)
class Claim:
    """봇이 말한 신원 - 아직 등록부에 적지 않았다. `avatar` 는 MISSING · None · (꼴, 바이트)다. `lenient` 는 clientInfo 에서 왔다는 뜻이다(막히면 버린다)."""
    id: Optional[str]
    name: Optional[str]
    avatar: Any = MISSING
    lenient: bool = False


# ── 이름 · id ──────────────────────────────────────────────────────────────────────────────
def name_key(text: str) -> str:
    """이름 견주기의 열쇠 - NFKC · 대소문자 접기 · 공백 하나."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def clean_name(value: Any) -> str:
    """표시 이름 - 한 줄의 보이는 글자 1~`NAME_CHARS` 자이고 자리 이름이 아니다."""
    if not isinstance(value, str):
        raise CallerError(NAME_HINT)
    text = unicodedata.normalize("NFC", value).strip()
    if not text or len(text) > NAME_CHARS or not text.isprintable():
        raise CallerError(NAME_HINT)
    if name_key(text) in RESERVED:
        raise CallerError(RESERVED_HINT)
    return text


def derived_id(name: str) -> str:
    """id 없이 온 이름의 등록부 id - 읽을 수 있는 앞(ASCII 낱말)과 이름 열쇠의 해시 8자리. 한글만인 이름끼리도 다른 id 를 얻고, 대소문자 · 공백만 다른 이름은 같은 id 다."""
    ascii_words = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_words).strip("-")[:ID_CHARS - 9].strip("-")
    digest = hashlib.sha256(name_key(name).encode("utf-8")).hexdigest()[:8]
    return f"{base}-{digest}" if base else f"bot-{digest}"


# ── 그림 ────────────────────────────────────────────────────────────────────────────────────
def _jpeg_size(data: bytes) -> Optional[tuple[int, int]]:
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                                   # 채움 바이트
            i += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:  # 길이 없는 표지
            i += 2
            continue
        if marker in (0xD9, 0xDA):                           # 그림 끝 · 스캔 시작 - 그 앞에 크기가 없었다
            return None
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if length < 2:
            return None
        if marker in _SOF:
            if i + 9 > len(data):
                return None
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length
    return None


def _webp_size(data: bytes) -> Optional[tuple[int, int]]:
    chunk = data[12:16]
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X" and len(data) >= 30:
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    return None


def sniff(data: bytes) -> tuple[Optional[str], Optional[tuple[int, int]]]:
    """바이트의 그림 꼴과 (가로, 세로) - 파일 머리만 읽는다. 모르는 꼴이면 (None, None), 크기를 못 읽으면 (꼴, None)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if len(data) >= 24 and data[12:16] == b"IHDR":
            width, height = struct.unpack(">II", data[16:24])
            return "image/png", (width, height)
        return "image/png", None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", _jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", _webp_size(data)
    return None, None


def check_picture(data: bytes, declared: Optional[str] = None) -> str:
    """그림 바이트 → 꼴. 받는 꼴(PNG · JPEG · WebP) · 바이트 · 픽셀 상한 안이고 `declared` 가 있으면 그 꼴과 같아야 한다 - 아니면 `CallerError`(`AVATAR_HINT`)."""
    if not data or len(data) > AVATAR_BYTES:
        raise CallerError(AVATAR_HINT)
    kind, size = sniff(data)
    if kind not in TYPES or (declared is not None and kind != declared) or size is None:
        raise CallerError(AVATAR_HINT)
    if not (1 <= size[0] <= AVATAR_SIDE and 1 <= size[1] <= AVATAR_SIDE):
        raise CallerError(AVATAR_HINT)
    return kind


def decode_avatar(value: Any) -> tuple[str, bytes]:
    """data: URL → (꼴, 바이트). 받는 꼴 · 크기가 아니면 `CallerError`(`AVATAR_HINT`)."""
    if not isinstance(value, str) or len(value) > AVATAR_URL_CHARS:
        raise CallerError(AVATAR_HINT)
    m = re.fullmatch(_DATA_URL, value)
    if m is None:
        raise CallerError(AVATAR_HINT)
    declared = m.group(1).lower()
    declared = _ALIASES.get(declared, declared)
    if declared not in TYPES:
        raise CallerError(AVATAR_HINT)
    try:
        data = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise CallerError(AVATAR_HINT) from None
    return check_picture(data, declared), data


def data_url(data: bytes) -> str:
    """그림 바이트 → data: URL(`nabla chat … --caller-avatar` 가 파일을 실을 때 · 화면에 그림을 실을 때). 받는 그림이 아니면 `CallerError`."""
    kind = check_picture(data)
    return f"data:{kind};base64," + base64.b64encode(data).decode("ascii")


# ── 칸 읽기 ─────────────────────────────────────────────────────────────────────────────────
def parse(value: Any, *, lenient: bool = False) -> Optional[Claim]:
    """`caller` 칸 → Claim. None 이면 None. 틀리면 `CallerError` 다 - `lenient`(clientInfo 에서 온 것)면 쓸 수 없는 그림만 버리고, 신원 자체가 틀리면 None 이다."""
    if value is None:
        return None
    try:
        if not isinstance(value, dict) or not value or set(value) - set(FIELDS):
            raise CallerError(CALLER_HINT)
        cid = value.get("id")
        if cid is not None and not valid_id(cid):
            raise CallerError(ID_HINT)
        name = clean_name(value["name"]) if value.get("name") is not None else None
        if cid is None and name is None:
            raise CallerError(NEED_NAME)
    except CallerError:
        if lenient:
            return None
        raise
    avatar = MISSING
    if "avatar" in value:
        try:
            avatar = None if value["avatar"] is None else decode_avatar(value["avatar"])
        except CallerError:
            if not lenient:
                raise
    return Claim(cid, name, avatar, lenient)


def claim_of(caller: Any, client: Any) -> Optional[Claim]:
    """본문의 `caller`(봇이 준 인자 - 엄격) · `client`(다리가 실은 clientInfo - 너그러움) → Claim. `caller` 가 있으면 그것이 이긴다."""
    if caller is not None:
        return parse(caller)
    return parse(client, lenient=True)


def from_client_info(info: Any) -> Optional[dict[str, Any]]:
    """MCP `initialize` 의 clientInfo(`Implementation` - name · title · icons) → 다리가 `client` 칸으로 실을 신원. `title` 이 없거나 쓸 수 없으면 None.
    그림은 `icons` 가운데 받을 수 있는 data: 그림 하나다 - 어두운 판 전용(`theme: dark`)이 아닌 것을 먼저 고른다(얼굴 판은 두 판 모두 밝다). https 주소의 아이콘은 가져오지 않는다."""
    if not isinstance(info, dict):
        return None
    try:
        name = clean_name(info.get("title"))
    except CallerError:
        return None
    out: dict[str, Any] = {"name": name}
    icons = [i for i in info["icons"][:ICONS_READ] if isinstance(i, dict)] if isinstance(info.get("icons"), list) else []
    for icon in sorted(icons, key=lambda i: i.get("theme") == "dark"):
        try:
            decode_avatar(icon.get("src"))
        except CallerError:
            continue
        out["avatar"] = icon["src"]
        break
    return out
