"""화면으로 가는 길(D554) — 뷰어 한 명의 보내기 줄, 프레임 꾸러미, 화면이 보낸 입력의 검사.

프레임은 칸마다 **최신 한 장**만 쥔다. 늦은 뷰어에게 밀린 그림을 차례로 보낼 까닭이 없고, 브라우저는 뷰어가 그림을 그린 뒤 돌려준 확인(`ack`)을 받아야 다음 프레임을 내므로
그림 줄이 쌓이지 않는다 — 보이지 않는 창은 `requestAnimationFrame` 이 서서 확인이 없고 그래서 CPU 도 쓰지 않는다.
입력은 화면이 고른 CDP 이름을 그대로 믿지 않는다. 표에 있는 종류와 값의 꼴만 지난다.
"""
from __future__ import annotations

import asyncio
import json
import math
import struct
from typing import Any, Awaitable, Callable, Optional

MAX_TEXT = 16_384                 # 붙여넣기 한 번의 상한
MAX_IME = 256
MAX_VIEW = 7680

_MOUSE_TYPES = frozenset({"mouseMoved", "mousePressed", "mouseReleased", "mouseWheel"})
_MOUSE_BUTTONS = frozenset({"none", "left", "middle", "right", "back", "forward"})
_KEY_TYPES = frozenset({"keyDown", "rawKeyDown", "keyUp"})


def frame_packet(tab_id: str, ack: int, meta: dict, jpeg: bytes) -> bytes:
    head = json.dumps({"tab": tab_id, "ack": ack, "w": meta.get("deviceWidth"), "h": meta.get("deviceHeight")},
                      separators=(",", ":")).encode("utf-8")
    return struct.pack("<I", len(head)) + head + jpeg


def _number(value: Any, low: float, high: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(min(high, max(low, value)))


def _whole(value: Any, low: int, high: int, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return min(high, max(low, value))


def _text(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def mouse_params(event: dict) -> Optional[dict]:
    kind = event.get("type")
    x, y = _number(event.get("x"), 0, MAX_VIEW), _number(event.get("y"), 0, MAX_VIEW)
    if kind not in _MOUSE_TYPES or x is None or y is None:
        return None
    params: dict[str, Any] = {"type": kind, "x": x, "y": y, "modifiers": _whole(event.get("modifiers"), 0, 15)}
    if kind == "mouseWheel":
        params["deltaX"] = _number(event.get("deltaX"), -10_000, 10_000) or 0.0
        params["deltaY"] = _number(event.get("deltaY"), -10_000, 10_000) or 0.0
        return params
    button = event.get("button")
    params["button"] = button if button in _MOUSE_BUTTONS else "none"
    params["buttons"] = _whole(event.get("buttons"), 0, 31)
    params["clickCount"] = _whole(event.get("clickCount"), 0, 3)
    return params


def key_params(event: dict) -> Optional[dict]:
    kind = event.get("type")
    if kind not in _KEY_TYPES:
        return None
    params: dict[str, Any] = {"type": kind, "key": _text(event.get("key"), 32), "code": _text(event.get("code"), 32),
                              "windowsVirtualKeyCode": _whole(event.get("windowsVirtualKeyCode"), 0, 255),
                              "modifiers": _whole(event.get("modifiers"), 0, 15), "location": _whole(event.get("location"), 0, 3),
                              "autoRepeat": event.get("autoRepeat") is True}
    text = _text(event.get("text"), 8)
    if kind == "keyDown" and text:
        params["text"] = text
        params["unmodifiedText"] = text
    return params


def input_command(event: Any) -> Optional[tuple[str, dict]]:
    """화면이 보낸 입력 하나 → (CDP 이름, 값). 표에 없는 꼴이면 None 이고 보내지 않는다."""
    if not isinstance(event, dict):
        return None
    kind = event.get("kind")
    if kind == "mouse":
        params = mouse_params(event)
        return ("Input.dispatchMouseEvent", params) if params else None
    if kind == "key":
        params = key_params(event)
        return ("Input.dispatchKeyEvent", params) if params else None
    if kind == "text":
        text = _text(event.get("text"), MAX_TEXT)
        return ("Input.insertText", {"text": text}) if text else None
    if kind == "ime":
        text = _text(event.get("text"), MAX_IME)
        at = _whole(event.get("at"), 0, MAX_IME, len(text))
        return "Input.imeSetComposition", {"text": text, "selectionStart": at, "selectionEnd": at}
    return None


def view_rows(rows: Any) -> dict[str, tuple[int, int, float]]:
    """`views` 의 행 → 칸 id → (폭, 높이, 배율). 자리의 x · y 는 화면의 일이라 버린다."""
    out: dict[str, tuple[int, int, float]] = {}
    if not isinstance(rows, list):
        return out
    for row in rows[:16]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        width, height = _number(row.get("width"), 0, MAX_VIEW), _number(row.get("height"), 0, MAX_VIEW)
        scale = _number(row.get("scale"), 1, 3) or 1.0
        if width and height and width >= 1 and height >= 1:
            out[row["id"]] = (round(width), round(height), scale)
    return out


class Viewer:
    """WS 하나 — 화면 한 벌. 답은 순서대로 다 보내고 칸 상태 · 프레임은 최신 것만 보낸다(멈춘 화면 앞에 줄이 쌓이지 않는다). 보내기는 태스크 하나라 WS 쓰기가 겹치지 않는다."""

    def __init__(self, send_text: Callable[[str], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]]) -> None:
        self._send_text = send_text
        self._send_bytes = send_bytes
        self._texts: list[str] = []
        self._state: Optional[str] = None
        self._frames: dict[str, bytes] = {}
        self._wake = asyncio.Event()
        self.views: dict[str, tuple[int, int, float]] = {}

    def say(self, message: dict) -> None:
        text = json.dumps(message, separators=(",", ":"))
        if message.get("event") == "state":
            self._state = text
        else:
            self._texts.append(text)
        self._wake.set()

    def offer(self, tab_id: str, packet: bytes) -> None:
        self._frames[tab_id] = packet
        self._wake.set()

    async def pump(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._state or self._texts or self._frames:
                # 상태가 답보다 먼저다 — 새 칸의 답이 오면 화면은 그 칸을 이미 알아야 한다
                if self._state:
                    text, self._state = self._state, None
                    await self._send_text(text)
                    continue
                if self._texts:
                    await self._send_text(self._texts.pop(0))
                    continue
                tab_id = next(iter(self._frames))
                await self._send_bytes(self._frames.pop(tab_id))
