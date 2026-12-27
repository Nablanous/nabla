"""에이전트별 `Start chats with Full access` 스위치 — 사람이 켠 에이전트의 새 대화는 Full access 로 선다(`chat_permissions.default_mode`).

`registry/harnesses.json` 의 `yolo` 는 그 CLI 의 승인 우회 **플래그**이고 거의 모든 CLI 행에 있다. 그 칸을 "켜졌다" 로 읽으면 대화의 기본이 대부분 Full 이 되어
가장 좁은 칸에서 시작한다는 결정(owner 2026-10-29)이 뒤집힌다. 그래서 켠 사실은 따로 둔다.

저장은 데이터 뿌리의 `config/chat-yolo.json` 한 파일이고, 쓰는 문은 브라우저 세션만 받는 `PUT /api/registry/roster/{id}/yolo` 하나다(`roster_api.set_agent_yolo`).
로스터 정의에 두지 않는 까닭: 정의는 Del 의 초안 · 번들 · 가져오기도 쓰므로, 정의의 칸이면 사람이 누르지 않은 넓힘이 들어올 길이 생긴다. 일반 설정(`PUT /api/settings`)도
브라우저 세션을 요구하지 않아 쓰지 않는다. 비밀이 놓일 칸이 없다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, filelock

LOCK_TIMEOUT_SEC = 10


def _path(root: Optional[Path]) -> Path:
    if root is not None:
        return Path(root) / "config" / "chat-yolo.json"
    from backend import storage   # 부를 때만 — storage 는 DB 층까지 끌어온다

    return Path(storage.root()) / "config" / "chat-yolo.json"


def _read(path: Path) -> list[str]:
    """켠 에이전트 id 목록 — 못 읽거나 꼴이 틀리면 빈 목록이다(넓히는 스위치라 모르면 꺼진 쪽이다)."""
    try:
        doc: Any = json.loads(atomic_io.read_text(path))
    except (OSError, ValueError):
        return []
    ids = doc.get("agents") if isinstance(doc, dict) else None
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def enabled(agent_id: Any, *, root: Optional[Path] = None) -> bool:
    return isinstance(agent_id, str) and agent_id in _read(_path(root))


def set_enabled(agent_id: str, on: bool, *, root: Optional[Path] = None) -> bool:
    """켜거나 끈다 — 돌려주는 값은 그 뒤의 상태다. 쓰기는 파일 잠금 안이다(두 창이 서로의 스위치를 덮지 않게)."""
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(path.with_suffix(".lock"), timeout=LOCK_TIMEOUT_SEC):
        ids = [i for i in _read(path) if i != agent_id]
        if on:
            ids.append(agent_id)
        atomic_io.write_json(path, {"schema": 1, "agents": sorted(ids)})
    return on


def _read_for_delete(path: Path) -> list[str]:
    """삭제는 읽을 수 없는 설정을 빈 목록으로 간주하지 않는다."""
    try:
        doc = json.loads(atomic_io.read_text(path))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise OSError("Could not read chat settings") from exc
    ids = doc.get("agents") if isinstance(doc, dict) else None
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise OSError("Could not read chat settings")
    return ids


def checked_enabled(agent_id: str, *, root: Optional[Path] = None) -> bool:
    """삭제의 복원 원본을 위해 엄격하게 읽는다."""
    return agent_id in _read_for_delete(_path(root))


def forget(agent_id: str, *, root: Optional[Path] = None) -> bool:
    """삭제 전 스위치를 걷고 이전 켜짐을 돌려준다."""
    path = _path(root)
    if not path.parent.is_dir():
        return False
    with filelock.exclusive(path.with_suffix(".lock"), timeout=LOCK_TIMEOUT_SEC):
        ids = _read_for_delete(path)
        if agent_id not in ids:
            return False
        atomic_io.write_json(path, {"schema": 1, "agents": sorted(i for i in ids if i != agent_id)})
        return True
