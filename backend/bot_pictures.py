"""연결된 비서가 제 프로필 사진을 올리는 한 번짜리 주소(D873).

비서가 부르는 도구(MCP)는 글만 나른다 - 사진을 글자로 옮겨 적게 하면 모델이 틀린다. 그래서 자기소개(`introduce_yourself`)의 답에 주소를 하나 주고, 비서가 제 컴퓨터의 셸에서 그 파일을
그대로 보낸다. 요청은 바깥 서비스가 부르는 주소(D824)와 같은 길로 오므로 이 PC 에 새로 열리는 것이 없다.

- **주소.** 토큰은 256비트 난수이고 이 앱의 메모리에 해시로만 있다. 사진을 한 번 받거나, `VALID_SECONDS` 가 지나거나, 앱을 끄면 사라진다. 주소를 아는 쪽이 할 수 있는 일은 그 봇의
  사진 한 장을 두는 것뿐이다.
- **받는 것.** PNG · JPEG · WebP 뿐이고 바이트와 픽셀의 상한은 대화에 실려 온 그림과 같다(`bot_identity.check_picture`). SVG 는 받지 않는다.
- **자리.** 봇의 사진은 그 봇의 줄에, 이름이 없는 비서의 것은 그 연결에 적는다(`pc_home_callers.set_own_picture`). 주인이 고른 사진은 어떤 비서도 바꾸지 못한다.
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from backend import bot_callers, bot_identity, bot_marks, connect_hooks, pc_home_callers, tasks

VALID_SECONDS = 15 * 60
MAX_OPEN = 64
MAX_TRIES = 8                        # 크기가 넘는 사진을 보낸 비서가 줄여서 다시 보낸다


@dataclass
class _Address:
    caller: str
    bot: Optional[str]
    until: float
    tries: int = 0


_OPEN: dict[str, _Address] = {}      # 토큰의 해시 → 누구의 사진인가
_LOCK = threading.Lock()


def _key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def _sweep(now: float) -> None:
    for key in [key for key, row in _OPEN.items() if row.until <= now]:
        del _OPEN[key]


def open_address(caller_id: str, bot_id: Optional[str]) -> str:
    """이 봇의 사진을 받을 새 토큰 - 앞서 준 것은 그 자리에서 닫힌다."""
    token, now = "nhk_" + secrets.token_urlsafe(32), time.monotonic()
    with _LOCK:
        _sweep(now)
        for key in [key for key, row in _OPEN.items() if (row.caller, row.bot) == (caller_id, bot_id)]:
            del _OPEN[key]
        while len(_OPEN) >= MAX_OPEN:
            del _OPEN[min(_OPEN, key=lambda key: _OPEN[key].until)]
        _OPEN[_key(token)] = _Address(caller_id, bot_id, now + VALID_SECONDS)
    return token


def answer(who: Mapping[str, Any], said: Any, *, reachable: bool) -> Optional[dict[str, Any]]:
    """자기소개에 실려 온 사진 이야기(`{new?, shape?, color?}`) → 답에 실을 것. 모양과 색을 댄 봇은 그 자리에서 그림이 서고, 사진이 아직 없는 봇은 올릴 주소의 토큰을 받는다.
    할 일이 없으면 None 이다."""
    if not isinstance(said, Mapping):
        return None
    caller, bot, new = str(who["id"]), (who.get("bot") or {}).get("id"), said.get("new") is True
    mark = bot_marks.reference(said.get("shape"), said.get("color"))
    if mark is not None:
        pc_home_callers.set_own_picture(caller, bot, mark, over_photo=new)
        return {"saved": True}
    if not (new or pc_home_callers.wants_picture(caller, bot)):
        return None
    return {"token": open_address(caller, bot)} if reachable else None


def reachable(app: Any) -> bool:
    """바깥에서 이 PC 로 요청이 닿는가 - 닿지 않으면 주소를 주지 않는다."""
    runner = getattr(getattr(getattr(app, "state", None), "connect_manager", None), "host_runner", None)
    return getattr(runner, "hooks_open", False) is True


class Door:
    """`connect_hooks.HookHandler` - 사진의 주소면 여기서 받고, 그 밖의 것은 다음 문(Routine)에 넘긴다."""

    def __init__(self, following: connect_hooks.HookHandler):
        self._following = following

    async def deliver(self, request: connect_hooks.HookRequest, key: bytes) -> str:
        with _LOCK:
            _sweep(time.monotonic())
            row = _OPEN.get(_key(request.token))
        if row is None:
            return await self._following.deliver(request, key)
        return await asyncio.to_thread(_receive, _key(request.token), row, request.body)


def _receive(key: str, row: _Address, body: bytes) -> str:
    with _LOCK:
        if _OPEN.get(key) is not row:                            # 같은 주소로 나란히 온 둘째 요청
            return "not_found"
        row.tries += 1
        if row.tries >= MAX_TRIES:
            del _OPEN[key]
    if bot_identity.sniff(body)[0] is None:
        return "not_a_picture"
    try:
        kind = bot_identity.check_picture(body)
    except bot_identity.CallerError:
        return "picture_size"
    try:
        kept = pc_home_callers.set_own_picture(row.caller, row.bot, bot_callers.keep_picture(kind, body))
    except (OSError, TimeoutError, tasks.TaskError):
        return "failed"
    with _LOCK:
        _OPEN.pop(key, None)
    return "accepted" if kept else "not_found"
