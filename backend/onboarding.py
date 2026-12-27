"""첫 실행 온보딩의 사람별 기록(D512) - `config/onboarding.json`.

첫 실행 안내(환영 창 · 둘러보기)를 끝냈는지 **사람마다** 기억한다. 데스크톱 창과 다른 기기의 브라우저(D510)가 같은 사람이면 같은 기록을 읽어야 해서 브라우저 저장소가 아니라
데이터 뿌리에 둔다. 이 모듈은 신원을 정하지 않는다 - `ApiAuth` 가 요청에 이미 적은 자격(`request.state.nabla_auth`)의 칸 셋(`kind` · `user_id` · `access_role`)을 기록의 열쇠로
읽기만 하고, 사람 파일 · 사람 판정 · 로그인 모듈은 부르지 않는다.

- 열쇠(`principal`): 이 PC 의 owner 세션(토큰 · 토큰 로그인 · 자동 로그인 · Google 로 들어온 owner · D510 의 원격 owner)과 한 사람 모드의 tailnet 신원(D180)은 모두 `owner` 하나다 -
  한 사람 모드의 사람은 이 PC 의 주인뿐이다. 계정 세션은 그 세션의 사람 id(`usr_<hex32>`)다 - 라우트 능력 표가 멤버(Viewer · Editor)만 들이고 owner 계정의 LP2 범위는
  넓히지 않는다(D504). 기계 자격(연결 열쇠 · OAuth · 승인 열쇠 · 기억 열쇠)은 사람이 아니라 기록이 없다(None).
- 기록: `{"state": "new" | "completed" | "skipped", "at": ISO}`. 기록이 없으면 처음이다. `new` 는 사람이 "다음에 열 때 다시 보인다" 를 고른 것이다.

파일이 없거나 읽을 수 없으면 빈 기록이다(앱이 죽지 않는다). 쓰기는 잠금 안에서 파일을 다시 읽고 고친다.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from backend import atomic_io, filelock, storage

SCHEMA = 1
OWNER = "owner"
STATES = ("new", "completed", "skipped")
# 계정 세션의 사람 id 꼴 - 파일의 열쇠로 그대로 쓰므로 다른 꼴은 받지 않는다
_PERSON = re.compile(r"usr_[0-9a-f]{32}")
# 이 PC 의 주인으로 읽는 자격 - 사람이 아닌 자격(연결 · 승인 · 기억 열쇠 · OAuth)은 여기 없다
_OWNER_KINDS = frozenset({"token", "session", "tailnet"})

_log = logging.getLogger("nabla.onboarding")


def path(root: Path) -> Path:
    return Path(root) / "config" / "onboarding.json"


def _lock_path(root: Path) -> Path:
    return Path(root) / "config" / ".onboarding.lock"


def principal(auth: dict[str, Any] | None) -> str | None:
    """요청 자격의 기록 열쇠 - `owner` · 사람 id · None(사람이 아닌 자격)."""
    auth = auth or {}
    kind = auth.get("kind")
    if kind in _OWNER_KINDS:
        return OWNER
    if kind == "account":
        user_id = auth.get("user_id")
        return user_id if isinstance(user_id, str) and _PERSON.fullmatch(user_id) else None
    return None


def _valid_key(key: Any) -> bool:
    return key == OWNER or (isinstance(key, str) and bool(_PERSON.fullmatch(key)))


def _clean(record: Any) -> dict[str, str] | None:
    """기록 하나 - 모양이 틀리면 None(손으로 고친 파일도 앱을 죽이지 않는다)."""
    if isinstance(record, dict) and record.get("state") in STATES and isinstance(record.get("at"), str):
        return {"state": record["state"], "at": record["at"][:40]}
    return None


def load(root: Path) -> dict[str, dict[str, str]]:
    """열쇠 → 기록. 파일이 없거나 읽을 수 없으면 빈 사전이다."""
    try:
        doc = json.loads(path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeError):
        _log.warning("config/onboarding.json is unreadable; treating it as empty")
        return {}
    people = doc.get("people") if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None
    if not isinstance(people, dict):
        return {}
    found = {key: _clean(value) for key, value in people.items() if _valid_key(key)}
    return {key: value for key, value in found.items() if value is not None}


def record(root: Path, key: str) -> dict[str, str] | None:
    return load(root).get(key) if _valid_key(key) else None


def save(root: Path, key: str, state: str, *, now: float | None = None) -> dict[str, str]:
    """그 사람의 기록을 `state` 로 적는다. 다른 사람의 기록은 그대로다."""
    if not _valid_key(key) or state not in STATES:
        raise ValueError("Unknown person or onboarding state")
    stamp = time.time() if now is None else now
    entry = {"state": state, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))}
    with filelock.exclusive(_lock_path(root)):
        people = load(root)
        people[key] = entry
        atomic_io.write_json(path(root), {"schema": SCHEMA, "people": people})
    return entry


def used_before() -> bool:
    """이 데이터 뿌리를 이미 써 왔는가 - 저장된 run 이나 대화가 하나라도 있으면 참. 기록이 없는 owner 에게 환영 창을 스스로 열지 가르는 데만 쓴다.
    첫 것을 찾으면 멈춘다(run 이 많은 뿌리에서도 디렉터리를 다 읽지 않는다). 모르면 참이다 - 스스로 열지 않고 사람이 Settings · Menu 에서 연다."""
    try:
        runs = storage.runs_dir()
        if next(runs.glob("*/*/run.json"), None) is not None:
            return True
        # 대화 폴더는 `sessions.sessions_dir` 와 같은 자리지만 그 함수는 폴더를 만든다 - 읽기만 하는 물음이라 경로만 잇는다
        return next((runs / "chat" / "sessions").glob("*.json"), None) is not None
    except OSError:
        return True
