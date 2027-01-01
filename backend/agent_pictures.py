"""특화 에이전트의 얼굴(D737 · D769) - 고른 봇 얼굴이나 올린 사진."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import agent_faces, atomic_io, bot_identity, read_scope, safepath, storage

IMAGE_BYTES = 128 * 1024
_NAME = r"[a-z][a-z0-9-]{0,31}"
_HINT = f"A picture is an icon, a color and a head, or a PNG, JPEG or WebP image up to {IMAGE_BYTES // 1024} KB"


class PictureError(ValueError):
    pass


def _path(agent_id: Any) -> Optional[Path]:
    return safepath.child(Path(storage.root()) / "config" / "agent-pictures", agent_id, ".json")


def is_photo(value: Any) -> bool:
    """올린 사진 `{image}` 인가 - 상한 안의 PNG · JPEG · WebP data: URL 이다. 프로젝트의 사진(`project_pictures.py`)도 이것으로 잰다."""
    if not isinstance(value, dict) or set(value) != {"image"}:
        return False
    try:
        return len(bot_identity.decode_avatar(value["image"])[1]) <= IMAGE_BYTES
    except bot_identity.CallerError:
        return False


def check(value: Any) -> dict[str, str]:
    named = isinstance(value, dict) and {"icon", "color"} <= set(value) <= {"icon", "color", "head"}      # 머리를 고르기 전에 저장한 얼굴에는 둘뿐이다
    if (named and all(isinstance(name, str) and re.fullmatch(_NAME, name) for name in value.values())) or is_photo(value):
        return dict(value)
    raise PictureError(_HINT)


def _existing_stems() -> Optional[frozenset[str]]:
    """요청 범위 안에서 저장된 얼굴 파일 이름 목록을 한 번만 읽는다(D927)."""
    folder = Path(storage.root()) / "config" / "agent-pictures"
    try:
        return frozenset(p.stem for p in folder.iterdir() if p.name.endswith(".json"))
    except FileNotFoundError:
        return frozenset()
    except OSError:
        return None


def read(agent_id: Any) -> Optional[dict[str, str]]:
    if isinstance(agent_id, str):
        stems = read_scope.once(("agent_pictures.stems", str(storage.root())), _existing_stems)
        if stems is not None and agent_id not in stems:
            return None
    path = _path(agent_id)
    if path is None:
        return None
    try:
        return check(json.loads(atomic_io.read_text(path)))
    except (OSError, ValueError):
        return None


def face(doc: dict[str, Any]) -> dict[str, str]:
    """특화 에이전트 하나의 얼굴 - 사람이 고른 것이 먼저이고, 없으면 역할에서 정한 봇 얼굴이다(D769)."""
    picture = read(doc.get("id"))
    if picture is None:
        return agent_faces.unsaved(doc)
    return picture if "image" in picture else agent_faces.shown(picture["icon"], picture["color"], picture.get("head"))


def for_agents(docs: Iterable[Any]) -> dict[str, dict[str, str]]:
    """목록 속 특화 에이전트의 얼굴. 기본 에이전트의 얼굴은 만든 회사의 로고라 여기 없다."""
    return {doc["id"]: face(doc) for doc in docs if _specialized(doc)}


def taken() -> list[agent_faces.Face]:
    """다른 특화 에이전트가 이미 쓰는 봇 얼굴들 - 새 얼굴이 피한다."""
    from backend import roster

    return [one for one in for_agents(roster.list_agents()).values() if "icon" in one]


def save(agent_id: str, value: Any) -> Optional[dict[str, str]]:
    if value is None:
        return forget(agent_id)
    picture = check(value)
    path = _path(agent_id)
    if path is None:
        raise PictureError("That agent can't hold a picture")
    atomic_io.write_json(path, picture)
    return picture


def forget(agent_id: str) -> None:
    path = _path(agent_id)
    if path is not None:
        atomic_io.unlink(path, missing_ok=True)


def _specialized(doc: Any) -> bool:
    from backend import roster

    return isinstance(doc, dict) and isinstance(doc.get("id"), str) and roster.is_specialized(doc)


def profile(doc: Any) -> dict[str, str]:
    """엔진과 스레드에 싣는 얼굴의 이름 셋. 기본 에이전트와 모르는 문서는 비고, 사진 원문은 보내지 않는다."""
    if not _specialized(doc):
        return {}
    picture = face(doc)
    return {} if "image" in picture else {"profile_icon": picture["icon"], "profile_color": picture["color"], "profile_head": picture["head"]}
