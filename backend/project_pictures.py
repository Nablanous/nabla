"""프로젝트의 사진(D813) - 사람이 올린 그림이 먼저이고, 없으면 그 폴더가 이미 가진 아이콘이다. 둘 다 없으면 화면이 이름의 첫 글자로 그린다.

아이콘을 찾는 자리와 차례는 Chat 의 `ProjectFaviconResolver.ts` 와 같다 - 같은 프로젝트가 두 화면에서 같은 그림으로 선다. 읽는 것은 등록된 폴더의 안뿐이다: 링크는 따라가지 않고(받은
저장소의 링크가 네트워크 폴더를 가리키면 읽기만 해도 SMB 인증이 나간다), 바깥 주소의 아이콘은 받아 오지 않는다. 그림의 꼴은 이름이 아니라 내용으로 안다.
"""
from __future__ import annotations

import base64
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import agent_pictures, atomic_io, bot_identity, safepath, storage

HINT = f"A project picture is a PNG, JPEG or WebP image up to {agent_pictures.IMAGE_BYTES // 1024} KB"
FOUND_SECONDS = 600                 # 찾은 아이콘과 없다는 답을 기억하는 시간 - Chat 과 같다
MISSING_SECONDS = 60
PAGE_BYTES = 256 * 1024             # 아이콘을 적은 파일에서 읽는 앞부분

ICONS = (
    "favicon.svg", "favicon.ico", "favicon.png", "public/favicon.svg", "public/favicon.ico", "public/favicon.png", "app/favicon.ico", "app/favicon.png",
    "app/icon.svg", "app/icon.png", "app/icon.ico", "src/favicon.ico", "src/favicon.svg", "src/app/favicon.ico", "src/app/icon.svg", "src/app/icon.png",
    "assets/icon.svg", "assets/icon.png", "assets/logo.svg", "assets/logo.png", ".idea/icon.svg",
)
PAGES = ("index.html", "public/index.html", "app/routes/__root.tsx", "src/routes/__root.tsx", "app/root.tsx", "src/root.tsx", "src/index.html")
_TAG = re.compile(r"<link\b[^>]{0,2000}>", re.I)
_REL = re.compile(r"\brel\s?[=:]\s?[\"'](?:shortcut )?icon[\"']", re.I)
_HREF = re.compile(r"\bhref\s?[=:]\s?[\"']([^\"'?#]{1,500})", re.I)

_found: dict[str, tuple[float, Optional[str]]] = {}


class PictureError(ValueError):
    pass


def _path(project_id: Any) -> Optional[Path]:
    return safepath.child(Path(storage.root()) / "config" / "project-pictures", project_id, ".json")


def read(project_id: Any) -> Optional[str]:
    """사람이 올린 그림의 data: URL."""
    path = _path(project_id)
    try:
        picture = json.loads(atomic_io.read_text(path)) if path else None
    except (OSError, ValueError):
        return None
    return picture["image"] if agent_pictures.is_photo(picture) else None


def shown(project: dict[str, Any]) -> Optional[dict[str, Any]]:
    """지금 보일 그림 `{image, chosen}` - `chosen` 은 사람이 올린 것인가. 없으면 None."""
    if image := read(project["project_id"]):
        return {"image": image, "chosen": True}
    image = next((image for clone in project.get("clones") or [] if (image := found(clone["path"]))), None)
    return {"image": image, "chosen": False} if image else None


def for_projects(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["project_id"]: picture for row in rows if (picture := shown(row))}


def save(project: dict[str, Any], picture: Any) -> Optional[dict[str, Any]]:
    """그림 `{image}` 를 두거나(None 이면 거둔다) 그 뒤에 보일 것을 돌려준다."""
    path = _path(project["project_id"])
    if path is None:
        raise PictureError("That project can't hold a picture")
    if picture is None:
        atomic_io.unlink(path, missing_ok=True)
    elif agent_pictures.is_photo(picture):
        atomic_io.write_json(path, picture)
    else:
        raise PictureError(HINT)
    return shown(project)


def found(folder: str) -> Optional[str]:
    """그 폴더가 가진 아이콘의 data: URL."""
    now = time.monotonic()
    held = _found.get(folder)
    if held is None or held[0] <= now:
        image = _search(folder)
        if len(_found) >= 512:
            _found.clear()
        held = _found[folder] = (now + (FOUND_SECONDS if image else MISSING_SECONDS), image)
    return held[1]


def _search(folder: str) -> Optional[str]:
    for name in ICONS:
        if image := _icon(folder, name):
            return image
    for name in PAGES:
        href = _linked((_read(folder, name, PAGE_BYTES, whole=False) or b"").decode("utf-8", "replace"))
        if href and (image := _icon(folder, "public/" + href) or _icon(folder, href)):
            return image
    return None


def _linked(source: str) -> Optional[str]:
    """`<link rel="icon" href="…">` 이나 `{ rel: "icon", href: "…" }` 가 가리키는 주소."""
    for part in (*_TAG.findall(source), *source.split("}")):
        if _REL.search(part) and (href := _HREF.search(part)):
            return href.group(1).strip()
    return None


def _icon(folder: str, name: str) -> Optional[str]:
    data = _read(folder, name, agent_pictures.IMAGE_BYTES)
    kind = _kind(data) if data else None
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}" if kind else None


def _kind(data: bytes) -> Optional[str]:
    if data[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<svg", b"<?xml", b"<!--", b"<!doctype svg")) and b"<svg" in head:
        return "image/svg+xml"          # `<img>` 안에서는 스크립트도 바깥 주소도 살지 않는다
    return bot_identity.sniff(data)[0]


def _read(folder: str, name: str, limit: int, *, whole: bool = True) -> Optional[bytes]:
    """폴더 안의 파일 하나 - 폴더 밖을 가리키는 이름, 링크를 지나는 자리, `whole` 인데 `limit` 를 넘는 파일은 None 이다."""
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or any(not safepath.plain_name(part) or safepath.reserved_device_name(part) for part in parts):
        return None
    path = folder
    try:
        for depth, part in enumerate(parts, 1):
            path = os.path.join(path, part)
            info = os.lstat(path)
            surrogate = getattr(info, "st_reparse_tag", 0) & 0x20000000          # 다른 자리를 가리키는 이름(링크 · junction). 클라우드 폴더의 파일은 아니다
            if surrogate or not (stat.S_ISREG(info.st_mode) if depth == len(parts) else stat.S_ISDIR(info.st_mode)):
                return None
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except (OSError, ValueError):
        return None
    return None if whole and len(data) > limit else data[:limit]
