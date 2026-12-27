"""Repository의 정의·참조 변경을 같은 문으로 직렬화하고 저장본의 기준 판을 대조한다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Callable, Iterator, TypeVar, cast

from backend import agent_faces, filelock, safepath, team_compat

_locks_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}
_depth = threading.local()
# 응답에만 있는 파생 칸 — `roster.DERIVED_KEYS` 를 모두 담아야 한다(GET → POST 왕복 저장이 파생 칸을 파일에 쓰지 않게, 시험이 그 포함을 잰다)
_DERIVED = ("base_version", "harness_id", "harness_name", "effective_harness_mode", "effective_transport", "pty_carries", "recommended",
            "eligibility", "chat_permissions", "chat_commands", "chat_resume", "agent_class", "specialized", "on_local_model", "local_model", *agent_faces.PROFILE)
_VERSION = re.compile(r"[a-f0-9]{64}")
_LOCK_TIMEOUT = 60.0
F = TypeVar("F", bound=Callable)


class DocumentConflict(ValueError):
    """서버가 본 문서와 사용자가 편집한 문서가 달라진 경우. HTTP는 409로 보인다."""


def _lock_path() -> Path:
    from backend import storage

    root = storage.root().resolve()
    parent = root / "config" / "repository_bundles"
    for component in (root / "config", parent):
        if component.exists():
            info = component.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise DocumentConflict("The Repository lock folder cannot contain links")
    path = safepath.child(parent, "edits.lock")
    linked = path is not None and path.exists() and bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    if path is None or not safepath.inside(root, path) or path.is_symlink() or linked:
        raise DocumentConflict("The Repository lock path cannot be used safely")
    return path


@contextmanager
def transaction(*, write: bool = True) -> Iterator[None]:
    """프로세스 사이에는 filelock, 중첩 호출에는 스레드별 깊이를 쓴다. 잠금 순서는 이 문 다음 개별 정의다."""
    path = _lock_path()
    key = os.path.normcase(str(path.resolve()))
    with _locks_guard:
        lock = _locks.setdefault(key, threading.RLock())
    if not lock.acquire(timeout=_LOCK_TIMEOUT):
        raise TimeoutError("This Repository is being edited. Try again")
    try:
        depths = getattr(_depth, "roots", None)
        if depths is None:
            depths = _depth.roots = {}
        if depths.get(key, 0):
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        if not write and not path.exists():
            # 첫 쓰기 전 미리 보기는 잠금 파일조차 만들지 않는다. 쓰기 이후의 읽기는 같은 파일 잠금을 지난다.
            yield
            return
        with filelock.exclusive(path):
            depths[key] = 1
            try:
                yield
            finally:
                depths.pop(key, None)
    finally:
        lock.release()


def serialized(fn: F) -> F:
    @wraps(fn)
    def guarded(*args, **kwargs):
        with transaction():
            return fn(*args, **kwargs)
    return cast(F, guarded)


def reading(fn: F) -> F:
    @wraps(fn)
    def guarded(*args, **kwargs):
        with transaction(write=False):
            return fn(*args, **kwargs)
    return cast(F, guarded)


def nodes_of(document: dict) -> list:
    """손으로 고쳤거나 깨진 문서에서도 읽히는 노드 목록 — 그래프가 객체가 아니거나 `nodes` 가 목록이 아니면 빈 목록이다. 원소는 부르는 쪽이 거른다."""
    graph = document.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    return nodes if isinstance(nodes, list) else []


def clean_document(document: dict, *, preserve_repository: bool = False) -> dict:
    """HTTP의 계산 칸은 저장하지 않는다. 지문도 같은 사본을 써서 계산 칸 때문에 판이 달라지지 않는다."""
    out = {key: value for key, value in document.items() if key not in _DERIVED}
    out = json.loads(json.dumps(out, ensure_ascii=False, allow_nan=False))
    if not preserve_repository:
        for key in ("repository_definitions", "repository_pool_overlays"):
            out.pop(key, None)
        for node in nodes_of(out):
            if isinstance(node, dict):
                for key in ("repository_context", "team_repository_bundles", team_compat.LEGACY_NODE_BUNDLES, "repository_bundle_scopes"):
                    node.pop(key, None)
    return out


def version_of(document: dict | None) -> str:
    content = clean_document(document) if document is not None else None
    if content is not None and isinstance(content.get("meta"), dict):
        content["meta"].pop("stats", None)
    raw = json.dumps(content, sort_keys=True,
                     ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


NEW_DOCUMENT_VERSION = version_of(None)


def has_references(document: dict | None) -> bool:
    if not isinstance(document, dict):
        return False
    holders = [document, document.get("harness"), *nodes_of(document)]
    return any(isinstance(holder, dict) and any(holder.get(key) for key in
               ("evals", "agent_evals", "repository_bundles", "agent_repository_bundles", "team_repository_bundles",
                team_compat.LEGACY_NODE_BUNDLES)) for holder in holders)


def check_version(proposed: dict, current: dict | None, base_version: str | None) -> None:
    if base_version is None:
        if has_references(proposed) or has_references(current):
            raise DocumentConflict("Reload this document before saving Repository attachments; base_version is required")
        return
    if not isinstance(base_version, str) or not _VERSION.fullmatch(base_version) or base_version != version_of(current):
        raise DocumentConflict("This document changed. Reload or merge it before saving")
