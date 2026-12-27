"""스킬 출처는 내보낼 수 있는 본문과 분리한다. 판이 맞지 않는 로컬 기록은 작성 근거가 아니다."""
from __future__ import annotations

import json
import logging
import stat
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend import atomic_io, safepath, storage


@dataclass(frozen=True)
class Author:
    kind: str
    source: str
    agentId: str | None = None
    agentName: str | None = None


USER = Author("user", "studio")
BUILDER = Author("agent", "builder")
DESIGN = Author("agent", "design", "del", "Del")
UNKNOWN = Author("unknown", "file")
_log = logging.getLogger(__name__)


def _path(name: str) -> Path:
    root = storage.root()
    folder = root / "config" / "skill-origins"
    if folder.exists():
        info = folder.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError("Unsafe skill origin folder")
    path = safepath.child(folder, name, ".json")
    if path is None or not safepath.inside(root, path) or path.is_symlink():
        raise OSError("Unsafe skill origin path")
    return path


def _read(name: str) -> dict[str, Any]:
    try:
        path = _path(name)
        if path.stat().st_size <= 16384:
            data = json.loads(atomic_io.read_text(path))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _timestamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _author(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and value.get("kind") in ("agent", "user", "unknown"):
        if isinstance(value.get("source"), str) and all(
            value.get(k) is None or isinstance(value[k], str) for k in ("agentId", "agentName")
        ):
            return asdict(Author(value["kind"], value["source"], value.get("agentId"), value.get("agentName")))
    return asdict(UNKNOWN)


def describe(name: str, version: str, path: Path) -> dict[str, Any]:
    record = _read(name)
    try:
        modified = _timestamp(path.stat().st_mtime)
    except OSError:
        modified = None
    if record.get("version") != version:
        return {"createdAt": None, "createdBy": asdict(UNKNOWN), "updatedAt": modified, "updatedBy": asdict(UNKNOWN)}
    created, updated = record.get("createdAt"), record.get("updatedAt")
    return {"createdAt": created if isinstance(created, str) else None, "createdBy": _author(record.get("createdBy")),
            "updatedAt": updated if isinstance(updated, str) else modified, "updatedBy": _author(record.get("updatedBy"))}


def record(name: str, version: str, author: Author, *, previous: str | None = None) -> None:
    """호출자는 저장소 잠금 안에서 본문 저장 성공 뒤에 호출한다. 부가 기록 실패로 본문 저장을 재시도시키지 않는다."""
    prior = _read(name) if previous is not None else {}
    prior_matches = previous is not None and previous == prior.get("version")
    now = datetime.now(timezone.utc).isoformat()
    created = _author(prior.get("createdBy")) if prior_matches else asdict(UNKNOWN)
    try:
        atomic_io.write_json(_path(name), {
            "version": version,
            "createdAt": now if previous is None else prior.get("createdAt") if prior_matches else None,
            "createdBy": asdict(author) if previous is None else created,
            "updatedAt": now, "updatedBy": asdict(author),
        })
    except OSError:
        _log.warning("Could not record skill provenance")


def forget(name: str) -> None:
    try:
        atomic_io.unlink(_path(name), missing_ok=True)
    except OSError:
        _log.warning("Could not remove skill provenance")
