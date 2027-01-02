"""에이전트 로고 — 출처 · 파일 · 지도를 기계로 잰다(`frontend/src/assets/agent-logos/`, D503).

로고에 관한 사실은 `MANIFEST.json` 한 곳에 있다(어느 id 가 어느 로고인가 · 파일 · 칠하는 법 · 출처 · 조건). 이 시험은 그 표가 실제와 어긋나지 않게 잠근다:

1. 파일 — 폴더의 파일은 전부 어느 한 로고의 것이고(고아 없음), 해시가 매니페스트와 같고(공식 키트는 "있는 그대로" 를 요구한다), 폴더가 그리는 법(`mark/` 는 인라인 한 색,
   `image/` 는 그대로 보이는 그림)과 맞는다.
2. 출처 — 로고마다 출처 URL · 라이선스 · 조건이 있고, 공식 출처를 못 구해 옛 아이콘을 둔 것과 소유자가 사이트에 낸 아이콘으로 임시로 대신한 것(`vendor-site`)은 교체 방법을 적었다(그 목록이 PR 본문에 간다).
3. SVG 안전 — 스크립트 · 바깥 주소 · 외부 참조 없음. 한 색으로 칠하는 마크는 path 만이고 칠이 없다(칠은 앱이 입힌다).
4. 칠 대비 — 로고 뒤에는 판이 없다(D769). 브랜드 색으로 칠하는 마크와 제 색을 가진 그림은 두 판의 모든 바탕 위에서 그대로 보여야 한다. 한 판에서 사라지는 그림은
   배경을 까는 대신 매니페스트의 `flip` 이 그 판의 이름을 적고 화면이 그 판에서만 명암을 뒤집는다 - 뒤집을 까닭이 있는 그림만이고, 뒤집은 그림은 다시 잰다.
   앱의 마크만 판을 갖는다: 앱 아이콘의 바탕은 그 회사의 브랜드 색(`app`)이고, 마크는 그 바탕에서, 바탕은 페이지에서 보인다.
   전문 도구의 마크는 Chat 의 카드에만 서므로 그 카드의 면에서 잰다(D843).
   클라우드 개인 에이전트의 캐릭터(`fill`)는 봇 얼굴과 눈에 보이는 크기가 같다. 빌드는 화면이 읽는 칸을 덜어 내지 않는다(`frontend/vite.config.js` 의 `LOGO_FIELDS`).
5. 지도 — 하네스 카탈로그의 id · 감지 명령, 로스터, 모델 제공자, 이 PC 에서 도는 모델의 갈래가 전부 존재하는 로고를 가리킨다. 중립으로 가는 칸은 이름으로 적힌 것뿐이다.
   Apps 카탈로그(`backend/app_catalog.json`)의 앱도 전부 로고(`ids.app`)가 있거나 글자 표지로 가는 까닭이 이름으로 적혀 있다(D514).
   마크를 가진 전문 도구(`ids.tool`)는 모두 도구의 표(`backend/expertise/trade.py`)에 있다(D843). 마크가 없는 도구는 선 그림으로 선다.
6. 문서 — `MANIFEST.md` 가 모든 로고를, `THIRD_PARTY_LICENSES.md` 가 매니페스트를 가리킨다.

JS 쪽 해소 규칙(에이전트 문서 → 로고)은 `tests/surface/test_agent_logo_map.py` 가 node 로 잰다.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlparse

import pytest

from _optional import needs
from _paths import REPO_ROOT

ROOT = REPO_ROOT
LOGOS = ROOT / "frontend" / "src" / "assets" / "agent-logos"
MANIFEST_JSON = LOGOS / "MANIFEST.json"
MANIFEST_MD = LOGOS / "MANIFEST.md"
CSS = ROOT / "frontend" / "src" / "index.css"
ROSTER_DIR = ROOT / "registry" / "roster"
CATALOG = ROOT / "registry" / "harnesses.json"
APP_CATALOG = ROOT / "backend" / "app_catalog.json"
APP_DIRECTORY = ROOT / "backend" / "app_directory.json"
MODELS = ROOT / "registry" / "models.json"
MODEL_CATALOG = ROOT / "registry" / "model-catalog.json"

BASES = {"simple-icons", "brand-kit", "vendor-repo", "vendor-site", "kept-current", "placeholder", "project",
         "owner"}                                    # owner — 소유자가 자기 개인 에이전트에 고른 아바타 그림(D514). 출처 URL 이 없고 제3자 권리가 없다
TONES = {"mono", "tint", "color", "pair", "png", "glyph", "generic"}
NEEDS_URL = BASES - {"placeholder", "project", "owner"}
NEEDS_REPLACEMENT = {"kept-current", "placeholder", "vendor-site"}          # vendor-site 도 임시다 — 키트가 나오면 바꾼다
FILE_SLOTS = {"mono": {"mark"}, "tint": {"mark"}, "color": {"mark"}, "png": {"mark"}, "pair": {"light", "dark"}, "glyph": set(), "generic": set()}
MARK_TONES = {"mono", "tint"}                     # mark/ 폴더 — 인라인으로 한 색 칠
IMAGE_TONES = {"color", "pair", "png"}            # image/ 폴더 — <img> 로 그대로
# 화면이 읽는 칸 — `lib/agentLogos.js` 의 `build` 가 읽는 것이고 빌드는 이 칸만 남긴다. 나머지는 출처와 조건의 기록이다. 이 두 묶음 밖의 칸은 아무도 읽지 않는 글이라 받지 않는다
SCREEN_FIELDS = {"name", "tone", "color", "tile", "scale", "fill", "flip", "app", "files", "glyph"}
RECORD_FIELDS = {"basis", "url", "license", "terms", "retrieved", "sha256", "note", "replaceWith"}

# 마크 자산이 없어 중립 아이콘을 쓰는 하네스 행 — 정한 것만 여기 있다(D198). 새 행이 들어오면 로고를 붙이거나 여기 적는다.
# oh-my-hermes(D523) — 커뮤니티 플러그인이라 공식 키트 · 소유자 저장소의 마크가 없다
NEUTRAL_ROWS = {"aider", "oh-my-hermes"}
# 하네스 행이 없어도 얼굴이 정해져 있는 런타임 — lib/agentLogoMap.js 의 폴백 분기와 같은 목록이어야 한다.
FALLBACK_RUNTIMES = {
    "dsh": "DeepSeek mark (the Del harness builder runs on DeepSeek)",
    "openai_compat": "provider mark of the engine model, else the neutral icon",
    "anthropic": "provider mark of the engine model, else the neutral icon",
}
CLOUD_SERVICE_IDS = {"claude-duet", "dot", "gemini", "grok-bot", "muse", "other"}
# 마크 없이 글자 표지로 가는 Apps 카탈로그 앱과 그 까닭(D514) — 새 앱은 로고를 `ids.app` 에 올리거나 여기 까닭과 함께 적는다.
# 카탈로그의 앱은 모두 마크가 있다: 2026-11-05 owner 결정(D583 의 9)으로 Slack · Playwright · Filesystem(MCP 프로젝트의 마크) · Notion 도 공식 파일을 싣는다
MONOGRAM_APPS: dict[str, str] = {
    **{app: "Simple Icons has no mark of it" for app in (
        "black-forest-labs", "comfy-cloud", "descript", "fal", "higgsfield", "krea", "luma", "onshape", "runway", "splice")},
    **{app: "neither Simple Icons nor the publisher offers a mark to use" for app in (
        "airbridge", "ashby", "aws", "cafe24-ai-space", "docsend", "elicit", "flow", "inflearn", "jitter", "klaviyo", "naver-works", "plaid", "qonto",
        "scribe", "tiro")},
    **{app: "the publisher offers only a wide word mark" for app in ("consensus", "flourish", "mailerlite", "scite", "synthesia", "vidiq")},
    **{app: "the publisher's file comes with the GPL-3.0 license" for app in ("felt", "gocardless", "readwise")},
    "fastmail": "the publisher's media kit has only a picture 3,073 pixels wide",
    "kajabi": "the publisher offers only a white square with a soft right edge",
}
# 앱 마크의 출처 — Simple Icons · 공식 브랜드 키트, 그리고 키트 없이 자기 저장소에만 로고를 둔 곳(Playwright · MCP, 커밋 고정)
APP_BASES = {"simple-icons", "brand-kit", "vendor-repo"}
# 제공자 이름 공간에 일부러 없는 값 — 브랜드가 아니라 "바깥 에이전트" 표지다
NOT_A_BRAND = {"external"}

SVG_NS = "http://www.w3.org/2000/svg"
EDITOR_NS = {"http://www.inkscape.org/namespaces/inkscape", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"}   # Inkscape 이 남긴 편집 메타(namedview · guide · grid)
SAFE_ELEMENTS = {"svg", "g", "path", "circle", "rect", "ellipse", "line", "polyline", "polygon", "defs", "linearGradient", "radialGradient", "stop",
                 "clipPath", "mask", "title", "desc",
                 "filter", "feGaussianBlur", "feDropShadow"}      # 번짐 · 그림자 효과 — 공식 키트가 그라디언트(Antigravity)와 앱 아이콘 그림자(Amp)를 이것으로 그린다. 바깥을 부르지 못하는 순수 그림 요소다
EDITOR_ELEMENTS = {"namedview", "guide", "grid"}
MARK_ATTRS = {"path": {"d", "fill-rule", "clip-rule"}, "svg": {"xmlns", "viewBox", "role"}, "title": set()}


def _manifest() -> dict:
    return json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))


M = _manifest()
LOGO_ITEMS = sorted(M["logos"].items())
FILES = sorted({rel for _k, e in LOGO_ITEMS for rel in (e.get("files") or {}).values()})


def _sha256(rel: str) -> str:
    data = (LOGOS / rel).read_bytes()
    if rel.endswith(".svg"):
        data = data.replace(b"\r\n", b"\n")          # 저장소는 LF 하나다(.gitattributes) — 체크아웃의 줄바꿈이 해시를 흔들지 않게
    return hashlib.sha256(data).hexdigest()


_LIN = tuple(c / 255 / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in range(256))


def _luminance(hex6: str) -> float:
    return 0.2126 * _LIN[int(hex6[1:3], 16)] + 0.7152 * _LIN[int(hex6[3:5], 16)] + 0.0722 * _LIN[int(hex6[5:7], 16)]


def _contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    return (la + 0.05) / (lb + 0.05) if la >= lb else (lb + 0.05) / (la + 0.05)


@functools.cache
def _css_text() -> str: return CSS.read_text(encoding="utf-8")


@functools.cache
def _theme_colour(name: str) -> tuple[str, str]:
    """색 토큰 `--color-<name>` 의 두 판 값 — 밝은 판은 `@theme`, 어두운 판은 `:root[data-theme="dark"]`."""
    css = _css_text()
    token = re.compile(rf"--color-{name}\s*:\s*(#[0-9a-fA-F]{{6}})")
    light = token.search(css, css.index("@theme {"))
    dark = token.search(css, css.index(':root[data-theme="dark"] {'))
    assert light and dark, f"index.css 에서 --color-{name} 를 못 읽었다"
    return light.group(1), dark.group(1)


def _rgb(hex6: str) -> tuple[int, int, int]:
    return tuple(int(hex6[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb) -> str:
    return "#" + "".join(f"{min(255, max(0, round(c))):02X}" for c in rgb)


def _css_rule(css: str, selector: str) -> str:
    """그 선택자 규칙의 몸통(공백을 한 칸으로) - 줄 머리에서 시작하는 규칙만 읽는다"""
    rule = re.search(rf"\n{re.escape(selector)}\s*\{{(.*?)\}}", css, re.S)
    assert rule, f"index.css 에 {selector} 규칙이 없다"
    return re.sub(r"\s+", " ", rule.group(1)).strip()


# 로고 · 얼굴이 판 없이 앉는 면(D769) - 본문과 카드, 칩, 목록(사이드바)의 줄과 그 포인터 · 고른 줄, 메뉴의 포인터
SURFACES = ("bg", "panel", "panel2", "sidebar", "sidebar-hover", "sidebar-sel", "hover")
THEMES = ("light", "dark")


@functools.cache
def _pages(theme: str) -> MappingProxyType[str, str]:
    """그 판의 면마다 색 - {토큰 이름: #rrggbb}"""
    idx = THEMES.index(theme)
    return MappingProxyType({name: _theme_colour(name)[idx] for name in SURFACES})


def _inverted(hex6: str) -> str:
    """화면이 뒤집어 그린 색 - `filter: invert(1) hue-rotate(180deg)`(index.css, 아래 시험이 그 식을 잠근다). 명암만 뒤집히고 색상은 남는다. 계수는 Filter Effects 1 의 hue-rotate 행렬이다"""
    r, g, b = (255 - c for c in _rgb(hex6))
    return _hex((-0.574 * r + 1.430 * g + 0.144 * b, 0.426 * r + 0.430 * g + 0.144 * b, 0.426 * r + 1.430 * g - 0.856 * b))


@functools.cache
def _declared_colours(rel: str) -> frozenset[str]:
    """그 SVG 가 실제로 칠하는 색 - 적어 둔 hex(3자리는 6자리로 편다)와 `black` · `white`. 칠을 적지 않은 그림 요소는 SVG 의 기본값인 검정이다. 대문자 #RRGGBB 의 집합."""
    assert rel.endswith(".svg"), rel
    text = (LOGOS / rel).read_text(encoding="utf-8")
    found = {"#" + (h if len(h) == 6 else "".join(c * 2 for c in h)).upper() for h in re.findall(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", text)}
    for name, colour in (("black", "#000000"), ("white", "#FFFFFF")):
        if re.search(rf"(?:fill|stroke|stop-color)\s*[=:]\s*[\"']?\s*{name}\b", text):
            found.add(colour)
    root = ET.fromstring(text.encode("utf-8"))
    if "fill" not in root.attrib and any(el.tag.endswith("}path") and "fill" not in el.attrib and "fill" not in el.attrib.get("style", "") for el in root.iter()
                                         if isinstance(el.tag, str)) and not re.search(r"<g\b[^>]*\bfill=", text):
        found.add("#000000")
    return frozenset(found)


def _png_rows(data: bytes) -> list[list[tuple[int, int, int, int]]]:
    """8비트 · 비월 없는 PNG 를 풀어 줄마다 픽셀의 (r, g, b, a) 를 낸다 — 뒤집을 까닭이 있는 사진인지와 캐릭터의 눈에 보이는 크기를 재는 데 쓴다."""
    import struct
    import zlib
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, plte, trns = 8, b"", [], b""
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            width, height, depth, ctype, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            plte = [tuple(body[i:i + 3]) for i in range(0, len(body), 3)]
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    assert depth == 8 and interlace == 0, "8비트 · 비월 없는 PNG 만 푼다"
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw, stride, prev, i, rows = zlib.decompress(idat), width * ch, bytearray(width * ch), 0, []
    for _y in range(height):
        flt, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a, b, c = (line[x - ch] if x >= ch else 0), prev[x], (prev[x - ch] if x >= ch else 0)
            if flt == 1:
                line[x] = (line[x] + a) & 255
            elif flt == 2:
                line[x] = (line[x] + b) & 255
            elif flt == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif flt == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        row = []
        for x in range(width):
            px = line[x * ch:(x + 1) * ch]
            if ctype == 3:
                row.append((*plte[px[0]], trns[px[0]] if px[0] < len(trns) else 255))
            else:
                row.append((*((px[0],) * 3 if ctype in (0, 4) else px[:3]), px[-1] if ctype in (4, 6) else 255))
        rows.append(row)
        prev = line
    return rows


@functools.cache
def _png_rows_for(rel: str) -> tuple[tuple[tuple[int, int, int, int], ...], ...]:
    """로고 PNG 한 장을 워커당 한 번만 풀어 바꿀 수 없는 행 튜플로 공유한다."""
    return tuple(tuple(row) for row in _png_rows((LOGOS / rel).read_bytes()))


class _ColourCounts(Mapping[str, int]):
    __slots__ = ("_d", "_n")

    def __init__(self, counts: Counter[str]):
        self._d, self._n = MappingProxyType(dict(counts)), counts.total()

    def __getitem__(self, k: str) -> int: return self._d[k]
    def __iter__(self): return iter(self._d)
    def __len__(self) -> int: return len(self._d)
    def total(self) -> int: return self._n


@functools.cache
def _png_opaque(rel: str) -> _ColourCounts:
    """그 PNG 의 불투명(알파 160 이상) 픽셀의 색마다 개수 — {#RRGGBB: 픽셀 수}"""
    return _ColourCounts(Counter("#%02X%02X%02X" % px[:3] for row in _png_rows_for(rel) for px in row if px[3] >= 160))


def _clear_sides(path: Path) -> list[str]:
    """정사각 PNG 의 네 변 가운데 비치는 데가 있는 변 - 모서리는 둥글어도 되므로 변마다 한가운데의 절반만 본다"""
    try:
        rows = _png_rows_for(path.relative_to(LOGOS).as_posix())
    except ValueError:
        rows = _png_rows(path.read_bytes())
    side = len(rows)
    assert side == len(rows[0]), f"{path.name}: 앱 아이콘은 정사각이다"
    middle = range(side // 4, side - side // 4)
    edges = {"top": [rows[0][x] for x in middle], "bottom": [rows[-1][x] for x in middle], "left": [rows[y][0] for y in middle], "right": [rows[y][-1] for y in middle]}
    return [name for name, pixels in edges.items() if any(px[3] < 160 for px in pixels)]


# ── 1. 매니페스트 모양 ─────────────────────────────────────────────────
def test_the_manifest_has_the_expected_shape():
    assert M["schema"] == 1
    assert M["fallback"] in M["logos"] and M["logos"][M["fallback"]]["tone"] == "generic"
    assert set(M["ids"]) == {"harness", "provider", "model", "service", "app", "tool"}
    for space, table in M["ids"].items():
        assert table, space
        for name, key in table.items():
            assert key in M["logos"], f"ids.{space}[{name!r}] 가 없는 로고 {key!r} 를 가리킨다"
    assert CLOUD_SERVICE_IDS <= set(M["ids"]["service"])


def _own_ground(entry: dict) -> str | None:
    """그 로고의 파일이 안에 품은 바탕 - 그림 상자를 덮는 네모나 원(SVG), 둘레까지 칠한 픽셀(PNG). 없으면 None"""
    if entry.get("tile"):
        return "tile"
    for rel in (entry.get("files") or {}).values():
        if rel.endswith(".png"):
            rows = _png_rows_for(rel)
            rim = [*rows[0], *rows[-1], *(row[0] for row in rows), *(row[-1] for row in rows)]
            if sum(px[3] >= 160 for px in rim) > len(rim) / 4:
                return f"{rel}: 둘레가 칠해져 있다"
            continue
        root = ET.fromstring((LOGOS / rel).read_bytes())
        view = root.attrib.get("viewBox") or f'0 0 {root.attrib["width"]} {root.attrib["height"]}'
        width, height = (float(n) for n in view.replace(",", " ").split()[2:])
        hidden = {id(shape) for el in root.iter() if isinstance(el.tag, str) and _local(el.tag)[1] in ("defs", "clipPath", "mask") for shape in el.iter()}
        for el in root.iter():
            if not isinstance(el.tag, str) or id(el) in hidden:
                continue
            name, box = _local(el.tag)[1], (0.0, 0.0)
            if name == "rect":
                box = (float(el.attrib["width"]), float(el.attrib["height"]))
            elif name == "circle":
                box = (2 * float(el.attrib["r"]),) * 2
            if box[0] >= 0.7 * width and box[1] >= 0.7 * height:
                return f"{rel}: <{name}> 이 그림을 덮는다"
    return None


def test_no_agent_logo_brings_a_ground_of_its_own():
    """에이전트의 로고는 어디에나 배경 없이 선다(2026-12-23 소유자 요청) - 얼굴의 오른쪽 아래에 살짝 걸친 로고가 네모난 판을 달고 있으면 얼굴을 가린다. 앱 아이콘만 제 바탕을 갖는다."""
    ids = M["ids"]
    bare = {key for space in ("harness", "provider", "service", "tool") for key in ids[space].values()}
    grounds = {key: found for key in sorted(bare) if (found := _own_ground(M["logos"][key]))}
    assert not grounds, f"배경이 든 로고다 - 마크만 남긴 파일을 쓴다: {grounds}"
    assert _own_ground(M["logos"]["mcp"]) == "tile"
    assert _own_ground({"files": {"mark": "image/mcp-favicon.svg"}}), "네모를 품은 파일을 잡지 못한다"


def test_every_logo_is_used_by_the_map():
    """아무도 가리키지 않는 로고는 죽은 자산이다 — 지도에서 빼거나 지도에 올린다."""
    used = {k for table in M["ids"].values() for k in table.values()} | {M["fallback"]}
    assert set(M["logos"]) - used == set(), sorted(set(M["logos"]) - used)


# ── 2. 파일 ────────────────────────────────────────────────────────────
def test_every_file_belongs_to_a_logo_and_nothing_is_orphaned():
    on_disk = {p.relative_to(LOGOS).as_posix() for p in LOGOS.rglob("*") if p.is_file()} - {"MANIFEST.json", "MANIFEST.md"}
    assert on_disk == set(FILES), f"고아 파일: {sorted(on_disk - set(FILES))} · 없는 파일: {sorted(set(FILES) - on_disk)}"
    seen: dict[str, str] = {}
    for key, e in LOGO_ITEMS:
        for rel in (e.get("files") or {}).values():
            assert rel not in seen, f"{rel} 를 {seen[rel]} 와 {key} 가 같이 쓴다"
            seen[rel] = key


@pytest.mark.parametrize("key,entry", LOGO_ITEMS, ids=[k for k, _ in LOGO_ITEMS])
def test_files_match_the_tone_the_folder_and_the_recorded_hash(key: str, entry: dict):
    tone = entry["tone"]
    assert tone in TONES, tone
    files = entry.get("files") or {}
    assert set(files) == FILE_SLOTS[tone], f"{key}: tone {tone} 의 파일 칸은 {sorted(FILE_SLOTS[tone])}"
    assert set(entry.get("sha256") or {}) == set(files.values()), f"{key}: sha256 의 키가 files 와 다르다"
    for rel in files.values():
        folder = rel.split("/", 1)[0]
        assert folder == ("mark" if tone in MARK_TONES else "image"), f"{rel}: tone {tone} 은 {'mark' if tone in MARK_TONES else 'image'}/ 에 둔다"
        assert rel.endswith(".png") == (tone == "png"), rel
        assert _sha256(rel) == entry["sha256"][rel], f"{rel}: 해시가 다르다 — 파일을 고쳤다면 매니페스트의 sha256 도 같이(실제 {_sha256(rel)})"
    if tone == "glyph":
        assert re.fullmatch(r"[MmLlHhVvCcAaQqZz0-9 .,\-]+", entry.get("glyph", "")), f"{key}: glyph 는 path 데이터다"
    else:
        assert "glyph" not in entry


# ── 3. 출처 ────────────────────────────────────────────────────────────
# 얼굴을 가득 채우는 캐릭터 - 클라우드 개인 에이전트의 표(`ids.service`)만 가리키는 로고다. 하네스 · 제공자 · 앱의 마크는 상표라 칸 안에 여백을 두고 선다
CHARACTERS = set(M["ids"]["service"].values()) - {key for space in ("harness", "provider", "model", "app", "tool") for key in M["ids"][space].values()} - {M["fallback"]}
HEX = re.compile(r"#[0-9A-Fa-f]{6}")


@pytest.mark.parametrize("key,entry", LOGO_ITEMS, ids=[k for k, _ in LOGO_ITEMS])
def test_each_logo_records_where_it_came_from_and_on_what_terms(key: str, entry: dict):
    assert set(entry) <= SCREEN_FIELDS | RECORD_FIELDS, f"{key}: 모르는 칸 {sorted(set(entry) - SCREEN_FIELDS - RECORD_FIELDS)}"
    assert entry["basis"] in BASES, entry["basis"]
    for field in ("name", "license", "terms", "retrieved"):
        assert isinstance(entry.get(field), str) and entry[field].strip(), f"{key}: {field} 가 비었다"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["retrieved"])
    if entry["basis"] in NEEDS_URL:
        assert re.fullmatch(r"https://\S+", entry.get("url", "")), f"{key}: 출처 URL(https)이 없다"
    if entry["basis"] in NEEDS_REPLACEMENT:
        assert entry.get("replaceWith", "").strip(), f"{key}: 옛 아이콘을 둔 까닭과 바꿀 방법(replaceWith)을 적는다"
    else:
        assert "replaceWith" not in entry, f"{key}: 공식 출처인데 replaceWith 가 남았다"
    if entry["basis"] == "vendor-site":
        assert "Provisional" in entry["terms"], f"{key}: vendor-site 는 임시 출처다 — terms 가 그렇게 밝힌다"
    if entry["basis"] == "simple-icons":
        assert re.fullmatch(r"https://github\.com/simple-icons/simple-icons/blob/16\.35\.0/icons/[a-z0-9]+\.svg", entry["url"]), entry["url"]
        assert "CC0-1.0" in entry["license"]
    if entry["basis"] in {"vendor-repo", "brand-kit"} and urlparse(entry.get("url", "")).hostname == "github.com":      # 저장소 파일만 — brand.github.com 같은 공식 키트 주소는 아니다
        assert re.search(r"/blob/[0-9a-f]{40}/", entry["url"]), f"{key}: 저장소 파일은 커밋 SHA 로 고정한다"
    if entry["tone"] == "tint":
        assert HEX.fullmatch(entry.get("color", "")), f"{key}: tint 는 #RRGGBB 색이 필요하다"
    else:
        assert "color" not in entry, f"{key}: color 는 tint 만 쓴다"
    if "tile" in entry:
        # 파일이 이미 앱 아이콘이라 칸을 가득 채운다 - 네 변의 가운데가 비치면 칸의 바탕이 새어 나와 아이콘이 아니라 떠 있는 그림이 된다
        assert entry["tone"] in {"color", "png"} and entry["tile"] is True
        if entry["tone"] == "png":
            assert not _clear_sides(LOGOS / entry["files"]["mark"]), f"{key}: 네 변까지 칠하지 않은 그림은 tile 이 아니다({_clear_sides(LOGOS / entry['files']['mark'])})"
    if "fill" in entry:
        assert entry["fill"] is True and entry["tone"] in {"png", "color"} and key in CHARACTERS, f"{key}: fill 은 클라우드 개인 에이전트의 캐릭터만이다({sorted(CHARACTERS)})"
    if "flip" in entry:
        # 뒤집어 그리는 판의 이름(D746 7 → D769) - 제 색을 가진 그림 하나만이다. 한 색 마크는 판의 잉크가, 짝 로고는 판마다의 파일이 그 일을 한다
        assert entry["flip"] in THEMES and entry["tone"] in {"color", "png"}, f"{key}: flip 은 color · png 로고의 light 나 dark 다"
    if entry["basis"] == "owner":
        assert "fill" in entry and "url" not in entry and "Not a vendor mark" in entry["terms"], f"{key}: owner 는 출처 URL 없이 틀을 채우는 아바타다"
    if "scale" in entry:
        # 눈에 보이는 크기를 맞추는 배율(D813) - 파일 안에 여백이 든 그림은 키우고, 칸을 꽉 채우는 그림은 조금 줄인다. 크기가 맞는지는 frontend/tests/agent-logos.spec.js 가 그려서 잰다
        bare = {logo for space in ("harness", "provider", "model", "service", "tool") for logo in M["ids"][space].values()}
        assert key in bare and "fill" not in entry and isinstance(entry["scale"], (int, float)) and 0.8 <= entry["scale"] <= 3, f"{key}: scale 은 에이전트 로고와 도구 마크의 [0.8, 3] 배율이다"
    if "app" in entry:
        # 앱 아이콘의 바탕(D769) - 한 색으로 칠하는 마크와, 바탕이 고르는 흰 · 검은 짝 파일만 브랜드 색 위에 설 수 있다. 제 색을 가진 그림은 색 없는 바탕에 선다
        app = entry["app"]
        assert key in M["ids"]["app"].values() and entry["tone"] in MARK_TONES | {"pair"}, f"{key}: app 은 Apps 카탈로그의 한 색 마크 · 짝 로고만 갖는다"
        assert set(app) <= {"ground", "ink", "flip", "fit"} and HEX.fullmatch(app.get("ground", "")), f"{key}: app 은 ground(#RRGGBB)와 ink · flip · fit 이다"
        assert "ink" not in app or (HEX.fullmatch(app["ink"]) and entry["tone"] in MARK_TONES), f"{key}: ink 는 한 색 마크의 #RRGGBB 다"
        assert app.get("flip", True) is True and 0 < app.get("fit", 1) <= 1, f"{key}: flip 은 true, fit 은 (0, 1] 이다"


def test_claude_wears_one_mark_everywhere():
    """Claude 의 로고는 어디서나 주황 별빛 하나다(D769) - 하네스(Claude Code 와 그 명령) · 제공자 · 개인 에이전트의 표가 같은 로고를 가리키고, 전에 하네스가 쓰던 픽셀 캐릭터는
    항목도 파일도 없다. 두 벌이면 같은 에이전트가 화면마다 다른 얼굴로 선다."""
    ids = M["ids"]
    assert {ids["harness"]["claude"], ids["harness"]["claude-agent-teams"], ids["provider"]["anthropic"], ids["service"]["claude"]} == {"claude"}
    assert M["logos"]["claude"]["tone"] == "tint" and M["logos"]["claude"]["color"].upper() == "#D97757"
    assert "claude-code" not in M["logos"] and not [rel for rel in FILES if "claude-code" in rel]


# ── 4. SVG 안전 ────────────────────────────────────────────────────────
def _local(tag: str) -> tuple[str, str]:
    return (tag[1:].split("}")[0], tag.split("}")[1]) if tag.startswith("{") else ("", tag)


SVG_FILES = [rel for rel in FILES if rel.endswith(".svg")]


@pytest.mark.parametrize("rel", SVG_FILES)
def test_svg_files_carry_nothing_executable_and_load_nothing(rel: str):
    text = (LOGOS / rel).read_text(encoding="utf-8")
    assert not re.search(r"<!DOCTYPE|<!ENTITY", text), "DOCTYPE · ENTITY 는 받지 않는다"
    assert not re.search(r"javascript:|@import|expression\(", text, re.I)
    assert not re.search(r"url\(\s*(?!['\"]?#)", text), "url() 은 같은 파일의 조각(#id)만 가리킨다"
    assert "data:" not in text, "data URI 로 숨긴 그림은 받지 않는다"
    root = ET.fromstring(text.encode("utf-8"))
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        ns, name = _local(el.tag)
        if ns in EDITOR_NS:
            assert name in EDITOR_ELEMENTS, f"{rel}: 편집기 요소 {name}"
        else:
            assert ns in ("", SVG_NS) and name in SAFE_ELEMENTS, f"{rel}: 허용 목록에 없는 요소 <{name}>"
        for attr, value in el.attrib.items():
            a_ns, a_name = _local(attr)
            assert not a_name.lower().startswith("on"), f"{rel}: 이벤트 속성 {a_name}"
            assert a_name != "href", f"{rel}: href 는 받지 않는다"
            assert not re.search(r"https?://", value), f"{rel}: 속성 {a_name} 이 바깥 주소를 든다"
        if el.text:
            assert not re.search(r"https?://", el.text), f"{rel}: 글에 바깥 주소"


MARK_FILES = [rel for rel in FILES if rel.startswith("mark/")]


@pytest.mark.parametrize("rel", MARK_FILES)
def test_filled_marks_are_plain_paths_the_app_can_paint(rel: str):
    """mono · tint 마크는 인라인으로 그려 칠을 앱이 정한다 — path 의 d · fill-rule 만, 칠 · 선 · 스타일 · 변형이 없다(있으면 앱의 색이 먹지 않는다)."""
    root = ET.fromstring((LOGOS / rel).read_bytes())
    paths = 0
    for el in root.iter():
        ns, name = _local(el.tag)
        assert name in MARK_ATTRS, f"{rel}: 인라인 마크에 <{name}> 은 못 쓴다"
        extra = {_local(a)[1] for a in el.attrib} - MARK_ATTRS[name]
        assert not extra, f"{rel}: <{name}> 의 속성 {sorted(extra)} 는 앱의 칠을 막는다"
        paths += name == "path"
    assert paths >= 1
    box = root.attrib.get("viewBox", "").replace(",", " ").split()
    assert len(box) == 4 and all(float(n) for n in box[2:]), f"{rel}: viewBox 가 필요하다"


# ── 5. 칠 대비 ─────────────────────────────────────────────────────────
# 판 없이 바탕에 바로 서는 로고 - 하네스 · 제공자 · 모델 · 개인 에이전트의 것이다. 앱의 마크는 앱 아이콘의 바탕 위에만 선다(5c)
BARE = sorted({key for space in ("harness", "provider", "model", "service") for key in M["ids"][space].values()} - {M["fallback"]})
VISIBLE = 2.5


@functools.cache
def _page_lums(theme: str, surfaces: tuple[str, ...] = SURFACES) -> tuple[tuple[float, str], ...]:
    pages = _pages(theme)
    return tuple((_luminance(pages[name]), name) for name in surfaces)


def _worst(colour: str, theme: str, surfaces: tuple[str, ...] = SURFACES) -> tuple[float, str]:
    """그 색이 그 판에서 가장 흐려지는 면 - (대비, 면의 이름)"""
    lc = _luminance(colour)
    return min((((lc + 0.05) / (lp + 0.05) if lc >= lp else (lp + 0.05) / (lc + 0.05)), name)
               for lp, name in _page_lums(theme, surfaces))


BARE_TINTED = [key for key in BARE if M["logos"][key]["tone"] == "tint"]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("key", BARE_TINTED)
def test_tinted_marks_stay_visible_without_a_plate(key: str, theme: str):
    """브랜드 색 마크는 판 없이 앉는 면마다 2.5:1 이상이다(D769 - 판이 없으니 바탕이 곧 그 면이다). 흐려지면 판을 깔지 않고 흑백(`mono`)으로 바꾼다."""
    ratio, where = _worst(M["logos"][key]["color"], theme)
    assert ratio >= VISIBLE, f"{key}: {M['logos'][key]['color']} 는 {theme} 판의 {where} 면 위에서 {ratio:.2f}:1 이다 - mono 로 바꾼다"


# 전문 도구의 마크만의 면(D843) - Chat 의 카드(에이전트 · 스웜)와 그 위의 포인터를 올린 줄이다. 줄의 색은 카드에 `--accent` 를 60% 얹은 것이라 `panel2` 와 거의 같다. 사이드바와 메뉴에는 서지 않는다
CARD = ("bg", "panel", "panel2")
TOOL_ONLY = sorted(set(M["ids"]["tool"].values()) - set(BARE))


@pytest.mark.parametrize("key", TOOL_ONLY)
def test_a_tool_mark_wears_its_own_colour_wherever_the_card_shows_it(key: str):
    """도구의 마크는 제 색으로 서고, 카드의 어느 면에서 2.5:1 에 못 미치는 것만 테마의 잉크(`mono`)로 선다. 모든 면에서 재면 주황 Blender 가 카드에서도 검은 마크가 된다."""
    e = M["logos"][key]
    colour = e.get("color") or re.search(r"Simple Icons lists (#[0-9A-F]{6})", e["note"]).group(1)
    ratio, where, theme = min((*_worst(colour, theme, CARD), theme) for theme in THEMES)
    assert e["tone"] == ("tint" if ratio >= VISIBLE else "mono"), f"{key}: {colour} 는 {theme} 판의 {where} 면 위에서 {ratio:.2f}:1 이다"


def test_the_bare_marks_are_all_measured():
    """위 시험의 범위 - 표가 비거나 이름이 바뀌어 0건이 되면 아무것도 재지 않는다"""
    assert {"claude", "mistral", "qwen", "meta"} <= set(BARE_TINTED)
    assert len(BARE) >= 50 and not {"generic", "github"} & set(BARE)


# ── 5b. 제 색을 가진 그림과 뒤집기(`flip`, D746 7 → D769) ─────────────────
# 판마다 그리는 그림 - (로고, 판, 파일). 짝 로고는 그 판의 파일이고 나머지는 한 파일이다. 캐릭터(`fill`)는 아래에서 픽셀로 잰다
BARE_PICTURES = [(key, theme, M["logos"][key]["files"].get("mark") or M["logos"][key]["files"][theme]) for key in BARE for theme in THEMES
                 if M["logos"][key]["tone"] in IMAGE_TONES and not M["logos"][key].get("fill")]


@pytest.mark.parametrize("key,theme,rel", BARE_PICTURES, ids=[f"{key}-{theme}" for key, theme, _ in BARE_PICTURES])
def test_a_bare_picture_shows_on_every_surface_of_both_themes(key: str, theme: str, rel: str):
    """배경 없이 선 그림에는 그 판의 어느 면에서나 보이는 색이 있다 - SVG 는 칠한 색 가운데 하나, PNG 는 불투명 픽셀의 5% 이상이 2.5:1 을 넘는다(파일이 검은 앱 아이콘이면
    어두운 판에서 남는 것은 그 안의 흰 글자뿐이다). `flip` 이 이 판의 이름이면 뒤집은 색으로 잰다. 못 미치면 판을 깔지 않고 `flip` 을 단다."""
    seen = _inverted if M["logos"][key].get("flip") == theme else str
    paints = _png_opaque(rel) if rel.endswith(".png") else Counter(_declared_colours(rel))
    assert paints, f"{rel}: 칠한 색을 못 읽었다"
    if rel.endswith(".png"):
        for name, page in _pages(theme).items():
            share = sum(n for colour, n in paints.items() if _contrast(seen(colour), page) >= VISIBLE) / paints.total()
            assert share >= 0.05, f"{key}: {theme} 판의 {name} 면에서 {share:.0%} 만 보인다"
        return
    best = max((_worst(seen(colour), theme)[0], colour) for colour in paints)
    assert best[0] >= VISIBLE, f"{key}: 가장 또렷한 색 {best[1]} 도 {theme} 판에서 {best[0]:.2f}:1 이다 - 매니페스트에 flip 을 단다"


FLIPPED = [key for key, e in LOGO_ITEMS if "flip" in e and not e.get("fill")]


@pytest.mark.parametrize("key", FLIPPED)
def test_only_a_picture_that_vanishes_is_drawn_inverted(key: str):
    """뒤집는 까닭 - 그 판의 바탕(1.5:1 아래)에 묻히는 색을 칠하는 그림만이다. 뒤집은 그 색은 같은 판의 모든 면에서 2.5:1 을 넘어 또렷하다. 까닭 없이 뒤집은 상표는 제 색을 잃는다."""
    e = M["logos"][key]
    theme, page = e["flip"], _theme_colour("bg")[THEMES.index(e["flip"])]
    rel = e["files"]["mark"]
    lost = {colour for colour in (_png_opaque(rel) if rel.endswith(".png") else _declared_colours(rel)) if _contrast(colour, page) < 1.5}
    assert lost, f"{key}: {theme} 판에 묻히는 색이 없다 - flip 을 걷는다"
    assert any(_worst(_inverted(colour), theme)[0] >= VISIBLE for colour in lost), f"{key}: 뒤집어도 {theme} 판에서 보이지 않는다({sorted(lost)})"


PHOTOS = [(k, e) for k, e in LOGO_ITEMS if e.get("fill") and e["tone"] == "png"]


def _faint_share(pixels: Counter) -> tuple[float, str]:
    """불투명 픽셀 가운데 어두운 판의 면에서 3:1 아래인(그 면에 묻히는) 것의 몫 — 가장 많이 묻히는 면의 몫과 그 면의 이름"""
    return max((sum(n for colour, n in pixels.items() if _contrast(colour, page) < 3) / pixels.total(), name) for name, page in _pages("dark").items())


@pytest.mark.parametrize("key,entry", PHOTOS, ids=[k for k, _ in PHOTOS])
def test_a_character_does_not_vanish_into_the_dark_theme(key: str, entry: dict):
    """캐릭터 사진은 판 없이 면에 바로 선다(D746). 그림의 대부분(불투명 픽셀의 절반 넘게)이 어두운 판의 어느 면에서 3:1 아래로 묻히면 `flip: "dark"` 를 달아
    그 판에서만 명암을 뒤집어 그린다 - Grok Bot 의 검은 몸통은 윤곽 빛만으로는 묻혔다(2026-12-14 소유자 결정). 뒤집은 그림은 어느 면에서도 묻히는 몫이
    10% 아래여야 하고(남는 것은 눈 · 가장자리), 묻히지 않는 사진(파란 몸의 dot · 크림색 Muse)은 뒤집지 않는다 - 제 색을 잃는다."""
    pixels = _png_opaque(entry["files"]["mark"])
    share, where = _faint_share(pixels)
    if entry.get("flip") != "dark":
        assert share <= 0.5, f"{key}: 그림의 {share:.0%} 가 어두운 판의 {where} 면에서 3:1 아래다 - 매니페스트에 flip: dark 를 단다"
        return
    assert share > 0.5, f"{key}: 어두운 판에서 {share:.0%} 만 묻히는 사진을 뒤집는다 - 제 색을 잃으니 flip 을 걷는다"
    turned = Counter()
    for colour, n in pixels.items():
        turned[_inverted(colour)] += n
    inverted, where = _faint_share(turned)
    assert inverted < 0.1, f"{key}: 뒤집은 그림도 {inverted:.0%} 가 어두운 판의 {where} 면에서 3:1 아래다"


def test_the_inversion_touches_only_the_theme_it_names():
    """`flip` 은 AgentLogo 가 그 그림에 `data-logo-flip="<판>"` 으로 달고, index.css 가 그 판에서만 뒤집는다(D769). `dark` 를 고르는 규칙은 모두 어두운 판 아래에, `light` 를 고르는
    규칙은 모두 어두운 판이 아닐 때에 있다 - 다른 판의 그림은 파일 그대로다. 뒤집는 식은 `_inverted` 가 셈하는 그 식 하나다."""
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    rules = re.findall(r"([^{}]*data-logo-flip[^{}]*)\{([^{}]*)\}", css)
    scopes = {"dark": ':root[data-theme="dark"] ', "light": ':root:not([data-theme="dark"]) '}
    turned = set()
    for selector, body in rules:
        for part in (p.strip() for p in selector.split(",")):
            theme = re.search(r'data-logo-flip="(light|dark)"', part)
            assert theme and part.startswith(scopes[theme.group(1)]), f"다른 판에도 걸리는 규칙이다: {part}"
            if "filter: invert(1) hue-rotate(180deg);" in body:
                turned.add(theme.group(1))
    assert turned == {"light", "dark"}, f"그 판의 그림을 뒤집는 규칙이 없다: {sorted({'light', 'dark'} - turned)}"
    assert {e["flip"] for _k, e in LOGO_ITEMS if "flip" in e} == {"light", "dark"}, "매니페스트가 두 판을 다 쓰지 않는다 - 안 쓰는 쪽의 규칙을 걷는다"
    src = ROOT / "frontend" / "src"
    assert "data-logo-flip={a.flip || undefined}" in (src / "components" / "AgentLogo.jsx").read_text(encoding="utf-8"), "AgentLogo 가 data-logo-flip 을 달지 않는다"
    assert "flip: e.flip || null" in (src / "lib" / "agentLogos.js").read_text(encoding="utf-8"), "lib/agentLogos.js 가 flip 을 건네지 않는다"


# 얼굴과 로고가 서는 상자 - 봇 얼굴 · 개인 에이전트의 얼굴 · Del 의 마크 · 얼굴 위와 이름 뒤의 하네스 로고 · 팀 아이콘의 자리 · Agent Hub 카드의 얼굴 칸
FACE_BOXES = ("bot-face", "agent-photo", "personal-face", "brand-mark", "agent-with-harness", "agent-harness", "model-logo", "harness-mark", "agent-face", "team-icon", "team-seat", "hub-card-face")
PLATE = re.compile(r"(?:^|;)\s*(?:background(?:-color|-image)?|box-shadow|border(?:-(?:top|right|bottom|left|color|width|style))?)\s*:\s*(?!\s|(?:none|transparent|0)\s*(?:;|$))")


def _plated_boxes(css: str) -> list[str]:
    """얼굴 · 로고의 상자 자신에게 면 · 그림자 · 테두리를 칠하는 선택자들 - 선택자의 끝 조각(칠을 받는 요소)이 그 상자인 규칙만 본다"""
    boxes = re.compile(rf"\.(?:{'|'.join(FACE_BOXES)})(?![\w-])[^\s>+~]*$")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [sel.strip() for selectors, body in re.findall(r"([^{}]*)\{([^{}]*)\}", css) if PLATE.search(body)
            for sel in re.split(r",(?![^(]*\))", selectors) if boxes.search(sel.strip()) and ":focus-visible" not in sel]


def test_no_rule_paints_a_plate_behind_a_face_or_a_logo():
    """얼굴과 로고 뒤에는 판도 테두리도 그림자도 없다(D769) - 브랜드 색을 섞은 Agent Hub 의 판과 팀 아이콘 자리의 회색 판, 그 색을 건네던 사용자 속성이 돌아오지 않는다."""
    css = CSS.read_text(encoding="utf-8")
    missing = [name for name in ("bot-face", "personal-face", "agent-harness", "harness-mark", "team-seat", "hub-card-face") if f".{name} {{" not in css]
    assert not missing, f"얼굴 상자의 규칙을 못 찾았다 - 이 시험이 헛돈다: {missing}"
    assert not _plated_boxes(css), f"얼굴 · 로고 뒤에 판이 있다: {_plated_boxes(css)}"
    old = re.findall(r"--(?:tile-(?:tint|base|face)|seat-(?:wash|plate|tint))[a-z-]*", css)
    assert not old, f"판 색을 섞던 속성이 남았다: {sorted(set(old))}"


@pytest.mark.parametrize("planted,found", [
    (".team-seat { background: red; }", True), (".hub-card:hover .hub-card-face { box-shadow: 0 0 1px red; }", True), (".a, .bot-face[data-face] { border: 1px solid red; }", True),
    (".agent-harness { background-color: transparent; border: 0; }", False), (".bot-face > img { background: red; }", False), (".hub-card-face:focus-visible { box-shadow: 0 0 1px red; }", False),
    (".face-button { background: red; }", False),
])
def test_the_plate_scanner_catches_what_it_should(planted: str, found: bool):
    """자기 검증 - 상자 자신에게 칠한 면 · 그림자 · 테두리만 잡고, 빈 값과 안쪽 그림, 키보드 링, 얼굴을 고르는 단추의 포인터 면은 지나간다"""
    assert bool(_plated_boxes(planted)) == found


# ── 5c. 앱 아이콘의 바탕(D769) ─────────────────────────────────────────
APP_ICONS = [(app, M["logos"][key]["app"]) for app, key in sorted(M["ids"]["app"].items()) if "app" in M["logos"][key]]
OWN_COLOUR_APPS = [app for app, key in sorted(M["ids"]["app"].items()) if "app" not in M["logos"][key]]


def _app_icon(app: dict, theme: str) -> tuple[str, str]:
    """그 판에서 앱 아이콘이 칠하는 두 색 - (바탕, 마크). 바탕이 거의 검은 아이콘(`flip`)은 어두운 판에서 둘을 맞바꾼다"""
    ground, ink = app["ground"], app.get("ink", "#FFFFFF")
    return (ink, ground) if theme == "dark" and app.get("flip") else (ground, ink)


@pytest.mark.parametrize("app,icon", APP_ICONS, ids=[app for app, _ in APP_ICONS])
def test_an_app_mark_stays_visible_on_its_ground(app: str, icon: dict):
    """마크는 제 아이콘의 바탕에서 2.5:1 이상이다 - 밝은 브랜드 색(Hugging Face 의 노랑 · Neon 의 초록)은 흰 마크 대신 `ink` 로 짙은 마크를 얹는다."""
    ratio = _contrast(*_app_icon(icon, "light"))
    assert ratio >= VISIBLE, f"{app}: 마크 {icon.get('ink', '#FFFFFF')} 는 제 바탕 {icon['ground']} 에서 {ratio:.2f}:1 이다 - 매니페스트의 app.ink 에 짙은 색을 적는다"


@pytest.mark.parametrize("app,icon", APP_ICONS, ids=[app for app, _ in APP_ICONS])
def test_an_app_icon_stands_out_from_the_page(app: str, icon: dict):
    """앱 아이콘은 테두리도 그림자도 없어 바탕색만으로 페이지에서 갈린다. 어두운 판에서는 바탕이 모든 면에서 2:1 이상이다 - 못 미치는 거의 검은 바탕만 `flip` 으로 두 색을 맞바꾼다
    (까닭 없이 맞바꾸면 그 회사의 색을 잃는다). 밝은 판에서 바탕이 페이지에 녹는 아이콘(흰 바탕의 Todoist · 옅은 노랑의 Hugging Face)은 마크가 페이지에서 2.5:1 을 넘는다."""
    fades = min(_contrast(icon["ground"], page) for page in _pages("dark").values()) < 2
    assert fades == bool(icon.get("flip")), f"{app}: 어두운 판에서 바탕 {icon['ground']} 이 {'묻히는데 flip 이 없다' if fades else '보이는데 뒤집는다'}"
    for theme in THEMES:
        ground, ink = _app_icon(icon, theme)
        for name, page in _pages(theme).items():
            tile, mark = _contrast(ground, page), _contrast(ink, page)
            assert tile >= (2 if theme == "dark" else 1.5) or (theme == "light" and mark >= VISIBLE), \
                f"{app}: {theme} 판의 {name} 면에서 바탕이 {tile:.2f}:1, 마크가 {mark:.2f}:1 이다 - 아이콘이 페이지에 녹는다"


# 바탕색이 매니페스트에 적힌 그 회사의 색(tint 의 `color` · note 의 Simple Icons 색)도, 그 로고 파일이 칠하는 색도 아닌 앱
GROUNDS_FROM_ELSEWHERE = {"github": "the kit's file is plain black, the ground is the #181717 that Simple Icons lists for GitHub",
                          "linear": "the kit's files are near-black and white, the ground is the #5E6AD2 that Simple Icons lists for Linear",
                          "netlify": "black instead of the teal #00C7B7 that Simple Icons lists"}


def test_an_app_ground_is_a_colour_of_that_brand():
    """앱 아이콘의 바탕은 지어낸 색이 아니다 - 바탕이나 마크 가운데 하나는 매니페스트가 적어 둔 그 회사의 색이거나 그 로고 파일이 칠하는 색이다. 아닌 것은 까닭과 함께 이름으로 적는다."""
    strange = set()
    for app, icon in APP_ICONS:
        e = M["logos"][M["ids"]["app"][app]]
        listed = re.search(r"Simple Icons lists (#[0-9A-Fa-f]{6})", e.get("note", ""))
        brand = {c.upper() for c in (e.get("color"), listed and listed.group(1)) if c}
        if e["tone"] == "pair":
            brand |= _declared_colours(e["files"]["light"])
        if not brand & {icon["ground"].upper(), icon.get("ink", "").upper()}:
            strange.add(app)
    assert strange == set(GROUNDS_FROM_ELSEWHERE), f"출처를 모르는 바탕색: {sorted(strange - set(GROUNDS_FROM_ELSEWHERE))} · 까닭만 남은 앱: {sorted(set(GROUNDS_FROM_ELSEWHERE) - strange)}"


@pytest.mark.parametrize("app", OWN_COLOUR_APPS)
def test_an_app_picture_with_its_own_colours_shows_on_the_plain_ground(app: str):
    """제 색을 가진 앱 그림(`app` 이 없는 로고)은 밝은 판에서 옅은 회색에, 어두운 판에서 흰 바탕에 선다 - 두 바탕 모두 밝아 짝 로고는 밝은 판의 파일을 쓴다. 파일이 이미 앱 아이콘인
    것(`tile`)은 칸을 가득 채워 페이지에 바로 서고, 한 판에서 묻히면 `flip` 이 있다."""
    e = M["logos"][M["ids"]["app"][app]]
    assert e["tone"] in IMAGE_TONES
    rel = e["files"].get("mark") or e["files"]["light"]
    colours = _png_opaque(rel) if rel.endswith(".png") else Counter(_declared_colours(rel))
    if e.get("tile"):
        for theme in THEMES:
            seen = _inverted if e.get("flip") == theme else str
            assert colours and any(_worst(seen(c), theme)[0] >= VISIBLE for c in colours), f"{app}: {theme} 판에서 보이는 색이 없다"
        return
    head, page = _theme_colour("head")[0], _theme_colour("bg")[0]
    plain = _hex(h * 0.06 + p * 0.94 for h, p in zip(_rgb(head), _rgb(page)))
    for ground in (plain, "#FFFFFF"):
        share = sum(n for c, n in colours.items() if _contrast(c, ground) >= VISIBLE) / colours.total()
        assert share >= 0.25, f"{app}: 바탕 {ground} 에서 {share:.0%} 만 보인다"


def test_the_app_icon_paints_the_way_these_tests_model_it():
    """위 시험들이 셈하는 앱 아이콘의 두 색이 화면과 같은 식인지 잠근다(D769): 바탕은 `--app-ground`, 마크는 `--app-ink`(없으면 흰색), `data-flip` 은 어두운 판에서 둘을 맞바꾼다.
    제 색을 가진 그림의 바탕은 밝은 판에서 글자색 6%, 어두운 판에서 흰색이다. 아이콘에는 테두리 · 그림자가 없다. 두 색은 AppLogo 가 매니페스트의 `app` 에서 건넨다."""
    css = CSS.read_text(encoding="utf-8")
    assert _css_rule(css, '.app-icon[data-ground="brand"]') == "background-color: var(--app-ground); color: var(--app-ink, white);"
    assert _css_rule(css, ':root[data-theme="dark"] .app-icon[data-flip]') == "background-color: var(--app-ink, white); color: var(--app-ground);"
    assert "background-color: color-mix(in srgb, var(--color-head) 6%, transparent);" in _css_rule(css, '.app-icon[data-ground="plain"]')
    assert _css_rule(css, ':root[data-theme="dark"] .app-icon[data-logo="mark"][data-ground="plain"]') == "background-color: white;"
    edges = [sel.strip() for sel, body in re.findall(r"\n([^{}\n]*\.app-icon(?![\w-])[^{}\n]*)\{([^{}]*)\}", css) if re.search(r"box-shadow|border(?!-radius)|outline", body)]
    assert not edges, f"앱 아이콘에 테두리나 그림자가 있다: {edges}"
    logo = (ROOT / "frontend" / "src" / "features" / "marketplace" / "AppLogo.jsx").read_text(encoding="utf-8")
    assert "'--app-ground': app.ground, '--app-ink': app.ink" in logo and "data-flip={app?.flip ? '' : undefined}" in logo, "AppLogo 가 매니페스트의 두 색과 flip 을 건네지 않는다"
    assert "inherit={Boolean(app)}" in logo, "브랜드 색 바탕 위의 마크가 바탕의 글자색(`--app-ink`)을 물려받지 않는다"


def test_the_app_icon_model_would_catch_a_mark_that_fades():
    """자기 점검 - 흰 마크를 노란 바탕에 얹으면 기준에 못 미치고, 거의 검은 바탕은 `flip` 없이 어두운 판에 묻히며, 맞바꾼 뒤에는 보인다"""
    assert _contrast(*_app_icon({"ground": "#FFD21E"}, "light")) < VISIBLE
    black = {"ground": "#0B0D0E"}
    dark = _pages("dark").values()
    assert min(_contrast(_app_icon(black, "dark")[0], page) for page in dark) < 2 < min(_contrast(_app_icon({**black, "flip": True}, "dark")[0], page) for page in dark)


# ── 5d. 캐릭터의 크기(D769) ───────────────────────────────────────────
# 눈에 보이는 크기 - 투명하지 않은 부분을 감싼 네모의 √(너비 × 높이)가 정사각 그림의 이만큼이다. 봇의 처음 머리(assets/agent-heads/classic-*)가 그 값이라 나란히 선 캐릭터와 봇이 같은 크기로 읽힌다.
# 봇 얼굴은 WebP 라 여기서 풀지 못한다 - 두 쪽을 화면에서 맞대 재는 것은 frontend/tests/agent-character-avatars.spec.js 다
FACE_FILL = 0.93


def _svg_box(rel: str) -> tuple[float, float, float]:
    """직선 · 3차 곡선(M L H V C Z, 절대 좌표)만 쓰는 SVG 의 (그림의 너비, 높이, viewBox 한 변)"""
    root = ET.fromstring((LOGOS / rel).read_bytes())
    _x, _y, side, tall = (float(n) for n in root.attrib["viewBox"].split())
    assert side == tall, f"{rel}: 캐릭터의 그림은 정사각이다"
    xs, ys = [], []
    for el in root.iter():
        if _local(el.tag)[1] != "path":
            continue
        tokens = re.findall(r"[A-Za-z]|-?\d*\.?\d+", el.attrib["d"])
        assert set(filter(str.isalpha, tokens)) <= set("MLHVCZ"), f"{rel}: 절대 좌표의 직선 · 3차 곡선만 잰다"
        at, i, cmd = (0.0, 0.0), 0, ""
        while i < len(tokens):
            if tokens[i].isalpha():
                cmd, i = tokens[i], i + 1
                continue
            need = {"H": 1, "V": 1, "C": 6}.get(cmd, 2)
            n = [float(t) for t in tokens[i:i + need]]
            i += need
            if cmd == "C":
                pts = [at, (n[0], n[1]), (n[2], n[3]), (n[4], n[5])]
                for step in range(1, 25):
                    u = step / 24
                    w = ((1 - u) ** 3, 3 * u * (1 - u) ** 2, 3 * u * u * (1 - u), u ** 3)
                    xs.append(sum(a * p[0] for a, p in zip(w, pts)))
                    ys.append(sum(a * p[1] for a, p in zip(w, pts)))
                at = pts[3]
            else:
                at = (n[0], at[1]) if cmd == "H" else (at[0], n[0]) if cmd == "V" else (n[0], n[1])
                xs.append(at[0])
                ys.append(at[1])
    return max(xs) - min(xs), max(ys) - min(ys), side


def _png_box(rel: str) -> tuple[float, float, float]:
    """정사각 PNG 의 (눈에 보이는 부분의 너비, 높이, 한 변) - 거의 투명한 가장자리(알파 40 아래)는 세지 않는다"""
    rows = _png_rows_for(rel)
    assert len(rows) == len(rows[0]), f"{rel}: 캐릭터의 그림은 정사각이다"
    ys = [y for y, row in enumerate(rows) if any(px[3] >= 40 for px in row)]
    xs = [x for x in range(len(rows)) if any(row[x][3] >= 40 for row in rows)]
    return xs[-1] - xs[0] + 1, ys[-1] - ys[0] + 1, len(rows)


@pytest.mark.parametrize("key", sorted(CHARACTERS))
def test_a_character_is_as_large_as_the_bot_faces(key: str):
    """캐릭터(dot · Grok Bot · Muse · Duet)는 틀을 채우고(`fill`), 눈에 보이는 크기가 봇 얼굴과 같다(D769, 2026-12-23 소유자 결정) - 투명한 여백이 남은 원본은 봇 옆에서 작아 보였다."""
    e = M["logos"][key]
    assert e.get("fill") is True, f"{key}: 개인 에이전트의 캐릭터인데 fill 이 없다 - 여백을 두고 작게 선다"
    rel = e["files"]["mark"]
    w, h, side = _png_box(rel) if rel.endswith(".png") else _svg_box(rel)
    fill = math.sqrt(w * h) / side
    assert 0.95 <= fill / FACE_FILL <= 1.05, f"{key}: 눈에 보이는 크기가 틀의 {fill:.3f} 다(봇 얼굴은 {FACE_FILL}) - 투명한 여백만 자르거나 viewBox 를 맞춘다"


def test_the_build_keeps_every_field_the_screen_reads():
    """빌드는 매니페스트에서 출처 · 조건을 덜어 내고 그리는 칸만 남긴다(`frontend/vite.config.js` 의 `LOGO_FIELDS`). 화면이 읽는 칸이 거기서 빠지면 개발 서버 ·
    시험에서는 멀쩡하고 빌드한 앱에서만 조용히 사라진다."""
    config = (ROOT / "frontend" / "vite.config.js").read_text(encoding="utf-8")
    fields = re.search(r"const LOGO_FIELDS = \[([^\]]*)\]", config)
    assert fields, "frontend/vite.config.js 에서 LOGO_FIELDS 를 못 읽었다"
    kept = set(re.findall(r"'([A-Za-z]+)'", fields.group(1)))
    assert kept == SCREEN_FIELDS, f"빌드가 남기는 칸 {sorted(kept)} 이 화면이 읽는 칸 {sorted(SCREEN_FIELDS)} 과 다르다"
    source = (ROOT / "frontend" / "src" / "lib" / "agentLogos.js").read_text(encoding="utf-8")
    build = source[source.index("function build(key) {"):source.index("export function logoAsset")]
    assert set(re.findall(r"\be\.([A-Za-z]+)", build)) == SCREEN_FIELDS, "lib/agentLogos.js 의 build 가 읽는 칸이 SCREEN_FIELDS 와 다르다"


def _freeze(obj):
    return MappingProxyType({k: _freeze(v) for k, v in obj.items()}) if isinstance(obj, dict) else tuple(_freeze(x) for x in obj) if isinstance(obj, list) else obj


# ── 6. 지도 ────────────────────────────────────────────────────────────
@functools.cache
def _catalog_rows() -> tuple[Mapping, ...]:
    doc = json.loads(CATALOG.read_text(encoding="utf-8"))
    return tuple(_freeze(r) for r in doc["harnesses"] if isinstance(r, dict) and r.get("id"))


def _names_of(row: dict) -> list[str]:
    return [n for n in [row["id"], row.get("detect"), *(row.get("detect_aliases") or [])] if n]


def test_every_catalog_row_and_detect_command_resolves_to_one_logo():
    table = M["ids"]["harness"]
    for row in _catalog_rows():
        keys = {table.get(name) for name in _names_of(row)}
        assert None not in keys, f"{row['id']}: 지도에 없는 이름 {[n for n in _names_of(row) if n not in table]}"
        assert len(keys) == 1, f"{row['id']}: 이름마다 로고가 갈린다 {keys}"


def test_the_harness_table_has_no_stray_names():
    names = {n for row in _catalog_rows() for n in _names_of(row)}
    assert set(M["ids"]["harness"]) - names == set(), "카탈로그에 없는 이름 — 아무도 부르지 않는 줄이다"


def test_only_the_listed_catalog_rows_use_the_neutral_icon():
    table = M["ids"]["harness"]
    neutral = {row["id"] for row in _catalog_rows() if table[row["id"]] == M["fallback"]}
    assert neutral == NEUTRAL_ROWS, f"중립 아이콘을 쓰는 행: {sorted(neutral)} (정한 것 {sorted(NEUTRAL_ROWS)}) — 새 행은 로고를 붙이거나 NEUTRAL_ROWS 에 적는다"


def test_model_providers_and_endpoint_vendors_have_a_logo():
    providers = M["ids"]["provider"]
    models = json.loads(MODELS.read_text(encoding="utf-8"))
    rows = models.get("models", []) if isinstance(models, dict) else models
    seen = {m.get("provider") for m in rows if isinstance(m, dict) and m.get("provider")}
    catalog = json.loads(MODEL_CATALOG.read_text(encoding="utf-8"))
    seen |= {v.get("vendor") for v in catalog["endpoints"].values() if isinstance(v, dict) and v.get("vendor")}
    assert seen - NOT_A_BRAND - set(providers) == set(), f"로고가 없는 제공자: {sorted(seen - NOT_A_BRAND - set(providers))}"
    assert not (NOT_A_BRAND & set(providers))


# 로스터 편 → 카탈로그 행 조인(백엔드 `harness_row_for` 와 같은 규칙) — 정적 거울이고 아래 시험이 실제와 같은 답을 내는지 잰다
@functools.cache
def _models() -> tuple[Mapping, ...]:
    if not MODELS.is_file():
        return ()
    doc = json.loads(MODELS.read_text(encoding="utf-8"))
    return tuple(_freeze(m) for m in (doc.get("models", []) if isinstance(doc, dict) else doc) if isinstance(m, dict))


def _command_of(doc: dict, models: list[dict]) -> str:
    engine = doc.get("engine") or {}
    entry = next((m for m in models if m.get("id") == engine.get("model_id")), None)
    return (engine.get("command") or (entry or {}).get("command") or "").strip()


def _harness_row(doc: dict, rows: list[dict], models: list[dict]) -> dict | None:
    if doc.get("runtime") not in ("cli", "dsh"):
        return None
    by_id = {r["id"]: r for r in rows}
    if doc["id"] in by_id:
        return by_id[doc["id"]]
    cmd = _command_of(doc, models)
    if not cmd:
        return None
    for r in rows:
        if cmd in [c for c in [r.get("detect"), *(r.get("detect_aliases") or [])] if c]:
            return r
    return None


ROSTER = sorted(ROSTER_DIR.glob("*.json"))


@pytest.mark.parametrize("path", ROSTER, ids=lambda p: p.stem)
def test_every_roster_agent_has_a_logo_or_a_named_fallback(path: Path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = _harness_row(doc, _catalog_rows(), _models())
    if row is not None and M["ids"]["harness"][row["id"]] != M["fallback"]:
        return
    where = f"카탈로그 {row['id']!r} 에 로고가 없고" if row else "하네스 행이 없고"
    assert doc.get("runtime") in FALLBACK_RUNTIMES, (
        f"{doc['id']}: {where} 런타임 {doc.get('runtime')!r} 은 폴백 규칙에도 없다 — lib/agentLogoMap.js 의 폴백 분기와 FALLBACK_RUNTIMES 에 같이 적어라")


def test_the_static_join_mirrors_the_runtime_join(monkeypatch):
    """위 `_harness_row` 가 pty 전송로의 `harness_row_for` 와 같은 답을 내는가 — 두 벌이면 갈라진다."""
    from backend import storage
    from backend.executor.sessions import harness_row_for

    monkeypatch.setattr(storage, "registry_dir", lambda: ROOT / "registry")
    rows, models = _catalog_rows(), _models()
    for path in ROSTER:
        doc = json.loads(path.read_text(encoding="utf-8"))
        engine = doc.get("engine") or {}
        entry = next((m for m in models if m.get("id") == engine.get("model_id")), None)
        cmd = _command_of(doc, models)
        merged = {**(entry or {}), **({"command": cmd} if cmd else {})}
        live = harness_row_for(doc["id"], merged) if doc.get("runtime") in ("cli", "dsh") else None
        mine = _harness_row(doc, rows, models)
        assert (live or {}).get("id") == (mine or {}).get("id"), doc["id"]


def test_every_catalog_app_has_a_logo_or_a_named_monogram():
    """Apps 카탈로그와 공식 앱 목록(D727)의 앱마다 마크가 있거나(`ids.app`) 글자 표지로 가는 까닭이 `MONOGRAM_APPS` 에 있다 — 둘 다는 안 된다."""
    apps = {row["id"] for path in (APP_CATALOG, APP_DIRECTORY) for row in json.loads(path.read_text(encoding="utf-8"))["apps"]}
    marked = set(M["ids"]["app"])
    assert marked <= apps, f"카탈로그에 없는 앱의 로고: {sorted(marked - apps)}"
    assert apps - marked == set(MONOGRAM_APPS), f"로고도 글자 표지의 까닭도 없는 앱: {sorted(apps - marked - set(MONOGRAM_APPS))} · 까닭만 남은 앱: {sorted(set(MONOGRAM_APPS) - (apps - marked))}"
    for app, key in M["ids"]["app"].items():
        assert M["logos"][key]["basis"] in APP_BASES, f"{app}: 앱 마크는 Simple Icons · 공식 브랜드 키트 · 그 회사의 저장소(커밋 고정)에서만 왔다"


def test_a_mark_only_a_tool_wears_stays_out_of_the_first_bundle():
    """도구만 쓰는 마크는 `mark/tools/` 에 있고(첫 화면이 함께 받는 것은 `mark/` 바로 아래뿐이다), 카드가 그리는 부품이 그 폴더를 들여온다(D843)."""
    elsewhere = {key for space, table in M["ids"].items() if space != "tool" for key in table.values()}
    own = set(M["ids"]["tool"].values()) - elsewhere
    assert {rel for rel in FILES if rel.startswith("mark/tools/")} == {M["logos"][key]["files"]["mark"] for key in own}
    assert {M["logos"][key]["basis"] for key in own} <= APP_BASES
    assert "agent-logos/mark/{apps,tools}/*.svg" in (ROOT / "frontend" / "src" / "features" / "chat" / "ToolMark.jsx").read_text(encoding="utf-8")


@needs("backend.expertise")
def test_every_tool_with_a_mark_is_a_tool_an_expert_uses():
    """`ids.tool` 의 id 는 전문 도구의 표에 있다(D843) - 표에서 걷거나 이름을 바꾼 도구의 마크는 아무도 그리지 않는다. 제 마크를 가진 도구는 로고의 이름이 카드의 이름이라 표의 이름과 같다."""
    from backend.expertise.trade import TOOLS
    tools = M["ids"]["tool"]
    assert set(tools) <= set(TOOLS), f"표에 없는 도구의 마크: {sorted(set(tools) - set(TOOLS))}"
    renamed = {tool: M["logos"][key]["name"] for tool, key in tools.items() if tool == key and M["logos"][key]["name"] != TOOLS[tool].name}
    assert renamed == {"wolfram": "Wolfram"}, "로고의 이름이 도구의 이름과 다르다(Wolfram 의 로고는 앱의 것이기도 하다)"


# ── 7. 문서와 옛 자리 ──────────────────────────────────────────────────
def test_the_docs_point_at_the_manifest_and_list_every_logo():
    md = MANIFEST_MD.read_text(encoding="utf-8")
    missing = [key for key in M["logos"] if f"`{key}`" not in md]
    assert not missing, f"MANIFEST.md 가 빠뜨린 로고: {missing}"
    fields = set(re.findall(r"`([a-zA-Z]+)`", md[md.index("## How a logo is drawn"):md.index("\n## ", md.index("## How a logo is drawn") + 4)]))
    gone = sorted(fields & {"plate", "plateStrength", "inlay", "chip", "darkInvert"})
    assert not gone, f"MANIFEST.md 가 걷은 칸을 아직 설명한다: {gone}"
    stale = [key for key in re.findall(r"(?m)^\| `([a-z0-9-]+)` \|", md) if key not in M["logos"] and key not in TONES | SCREEN_FIELDS | RECORD_FIELDS]
    assert not stale, f"MANIFEST.md 의 표에 매니페스트가 모르는 줄이 남았다: {stale}"
    licenses = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "frontend/src/assets/agent-logos/MANIFEST.md" in licenses


def test_the_second_hand_logo_folders_stay_gone():
    """옛 `assets/harness`(Orca 사본 30장)와 `assets/vendor-logos` 는 이 폴더로 합쳐졌다 — 로고 자산을 다시 흩지 않는다."""
    for old in ("harness", "vendor-logos"):
        assert not (ROOT / "frontend" / "src" / "assets" / old).exists(), old


def test_the_logo_code_loads_nothing_from_the_network():
    """로고 코드는 앱 번들의 파일만 그린다(오프라인 · CSP) — 바깥 주소를 코드에 적지 않는다."""
    code = [ROOT / "frontend" / "src" / rel for rel in (
        "components/AgentLogo.jsx", "components/HarnessLogo.jsx", "components/ModelLogo.jsx", "features/agent-hub/PersonalLogo.jsx",
        "features/chat/ToolMark.jsx", "lib/agentLogos.js", "lib/agentLogoMap.js")]
    for path in code:
        text = path.read_text(encoding="utf-8")
        assert text.strip(), path
        stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        stripped = re.sub(r"(?m)(^|\s)//.*$", "", stripped)          # 줄 주석만 걷는다(`'https://…'` 의 `//` 앞은 공백이 아니다)
        assert not re.search(r"https?://", stripped), f"{path.name}: 코드에 바깥 주소가 있다"
