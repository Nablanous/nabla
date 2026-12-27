"""회사의 서버가 끝낸 로그인 - 거둬들였거나 이미 쓴 refresh token 은 다시 로그인해야만 산다.

`codex login status` 는 이 PC 에 저장된 로그인만 보고 "로그인됨" 이라 답한다. 서버에 실제로 물어본 쪽(채팅 엔진의 확인, 팀 실행)이 들은 말을 여기에 두면 상태 판정
(`agent_status.auth_status`)이 그 계정을 로그아웃으로 읽고, Agent Hub · 모델 고르기 · 실행 전 점검이 함께 따른다.

- 적힌 것은 그때의 자격 파일이 그대로인 동안만 참이다. 다시 로그인하면 파일이 바뀌어 저절로 풀린다. 자격 파일이 없는 계정(OS 키링)은 풀 길을 알 수 없어 적지 않는다.
- 확인을 시작한 뒤에 바뀐 파일은 새 로그인이다 - 늦게 온 옛 답이 그것을 끊긴 것으로 적지 않는다. 같은 파일로 뒤의 확인이 통과하면 역시 지운다.
- 메모리에만 둔다. 앱을 다시 켜면 엔진이 곧 다시 확인한다.
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any, Optional

# 다시 불러도 낫지 않는 말만이다. 지나가는 401 은 넣지 않는다 - 서버가 잠깐 틀려도 멀쩡한 계정이 꺼진다
_ENDED_RE = re.compile(r"access token could not be refreshed[\s\S]*sign in again|oauth token (?:has been |was )?revoked", re.I)
_guard = Lock()
_ended: dict[tuple[str, str], tuple[tuple[int, int], float]] = {}     # (벤더, 계정 폴더) → (자격 파일의 stamp, 끊긴 것을 안 epoch 초)


def _credential(vendor: str, folder: Optional[str]) -> tuple[tuple[str, str], Optional[tuple[int, int]]]:
    from backend.accounts import identity

    base = Path(folder) if folder else identity._default_folder(vendor)
    key = (vendor, os.path.normcase(os.path.abspath(base)))
    name = identity._STAMP_FILE.get(vendor)
    return key, identity._file_stamp(base / name) if name else None


def note(vendor: str, folder: Optional[str], seen: float) -> None:
    """`seen`(epoch 초)에 그 계정의 로그인이 서버에서 끝나 있었다. `folder` 가 None 이면 기본 계정이다."""
    key, stamp = _credential(vendor, folder)
    if stamp is None or stamp[0] / 1e9 > seen:
        return
    with _guard:
        _ended[key] = (stamp, seen)


def note_check(vendor: str, folder: Optional[str], checked_at: Any, *, ended: bool) -> None:
    """채팅 엔진의 확인이 들은 것 - `checked_at` 은 그 확인을 시작한 ISO 시각이다. `ended` 가 거짓이면 그 로그인으로 서버에 닿았다는 답이다."""
    try:
        seen = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError):
        return
    if ended:
        note(vendor, folder, seen)
    elif _ended:
        key = _credential(vendor, folder)[0]
        with _guard:
            if key in _ended and _ended[key][1] < seen:
                del _ended[key]


def note_run(agent_id: Any, error: Any, seconds: float) -> None:
    """방금 `seconds` 초 만에 실패한 실행의 오류가 로그인이 끝났다는 말이면 적는다."""
    from backend import roster
    from backend.accounts import identity

    if not isinstance(agent_id, str) or not isinstance(error, str) or not _ENDED_RE.search(error):
        return
    doc = roster.get_agent(agent_id)
    found = identity.target(doc) if doc else None
    if found:
        note(found[0], found[1], time.time() - max(0.0, seconds))


def ended_at(doc: dict[str, Any]) -> Optional[str]:
    """이 등록의 로그인이 서버에서 끝난 시각, 아니면 None."""
    from backend.accounts import identity

    if not _ended:
        return None
    found = identity.target(doc)
    if not found:
        return None
    key, stamp = _credential(*found)
    with _guard:
        hit = _ended.get(key)
        if hit and hit[0] != stamp:
            del _ended[key]
            hit = None
    return datetime.fromtimestamp(hit[1]).isoformat(timespec="seconds") if hit else None


def clear() -> None:
    with _guard:
        _ended.clear()
