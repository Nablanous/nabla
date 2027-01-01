"""`get_updates` 의 커서 — 고정 크기 keyset(hub08-personal-agents K1).

갱신(Task 의 상태 · 사람의 메모)은 **(시각, 종류 + id) 의 전순서**로 줄을 세우고, 커서는 마지막으로 준 항목의 (시각, 키) **하나만** 든다. 예전 커서는
"그 시각에 이미 준 id 목록" 을 들어서 같은 초에 갱신이 많으면 길이가 한없이 늘었다 — 서버는 64,000 자까지 받았지만 MCP 다리와 도구 스키마는 4,096 자에서
커서를 못 받거나 버렸고(같은 초에 메모 100 개면 넘는다), 그러면 에이전트가 다음 쪽으로 못 넘어갔다.

이 모듈은 **중립**이다 — 서버(`reports`) · 다리(`task_delegation`) · 도구 스키마(`mcp/task_server`)가 같은 상수(`CURSOR_CHARS`)를 쓴다. httpx 도 서버 모듈도
읽지 않는다. 키의 꼴이 고정이라(`task:<Task id>` · `note:<보고 id>:<세 자리 번호>` · 깨우기만 쓰는 `call:<부른 말의 id>`) 서버가 낼 수 있는 가장 긴 커서가 상한 안에 든다 — 시험이 실제 키로 잰다.

한계와 그 닫음: 시각이 초 단위라서 커서 하나로 같은 초를 가르면, 이미 준 항목과 **같은 초**에 뒤늦게 생기는 항목은 안 간다. 그래서 서버(`reports.updates_page`)는
**지난 초의 항목만** 낸다 — 지난 초에는 새 시각이 찍히지 않는다(시각의 출처는 같은 벽시계의 초). 지금 초의 항목은 그 초가 지나기를 최대 1초 기다려 내거나 다음 호출로
미룬다. 남는 예외는 시계가 거꾸로 가는 경우뿐이다. 같은 초에서 Task 가 메모보다 앞인 것(`order`)과 한 보고의 메모 번호가 늘어 키가 늘 뒤에 서는 것은 그대로다.
"""
from __future__ import annotations

import base64
import binascii
import json
import re

STAMP_CHARS = 20                  # YYYY-MM-DDTHH:MM:SSZ
KEY_CHARS = 64                    # 항목 키의 상한 — 실제 키는 이보다 짧다(`task:task_<32 hex>` 42 · `note:rpt_<32 hex>:<세 자리>` 45)
CURSOR_CHARS = 160                # 서버가 낼 수 있는 가장 긴 커서(키가 상한일 때 142)보다 크다 — 서버 · 다리 · 도구 스키마가 모두 이 값을 쓴다
VERSION = 2

_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_KEY = re.compile(r"^(?:task|note|call):[A-Za-z0-9_:-]{1,%d}$" % (KEY_CHARS - 5))
_URLSAFE = re.compile(r"^[A-Za-z0-9_-]+$")

#: 시각이 없거나 깨진 항목의 자리 — 가장 앞에 서서 한 번 나간다(버리지 않는다)
EPOCH = "1970-01-01T00:00:00Z"


def task_key(task_id: str) -> str:
    return f"task:{task_id}"


def note_key(report_id: str, index: int) -> str:
    """보고 하나의 메모 키 — 번호를 세 자리로 채운다. 글자 순서가 곧 번호 순서라야 한 보고에 뒤늦게 붙는 메모가 커서 뒤에 선다(`…:10` 이 `…:9` 앞에 서면
    같은 초에 뒤늦은 열 번째 메모가 빠진다)."""
    return f"note:{report_id}:{index:03d}"


def call_key(call_id: str) -> str:
    """채널에서 불린 말(D911) - `get_updates` 에는 나오지 않고 깨우기의 위치(`pa_wake.read_feed`)에만 선다."""
    return f"call:{call_id}"


def order(at: str, key: str) -> tuple[str, int, str]:
    """전순서 — 시각, 같은 초에서는 Task 가 메모보다 앞, 그다음 키. 커서보다 큰 것이 다음 쪽이다."""
    return (at, 0 if key.startswith("task:") else 1, key)


def stamp_or_epoch(value: object) -> str:
    return value if isinstance(value, str) and _STAMP.fullmatch(value) else EPOCH


def encode_cursor(at: str, key: str) -> str:
    """불투명한 커서. 빈 (`""`, `""`) 은 "처음부터" 다. 서버가 내는 것이 곧 `decode_cursor` 가 받는 것이어야 하므로 틀린 입력은 ValueError 다."""
    _check(at, key)
    raw = json.dumps({"v": VERSION, "at": at, "k": key}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(text: object) -> tuple[str, str]:
    """커서 → (시각, 키). 없으면(`None` · `""`) ("", "") 이고, 이 모듈이 내지 않은 것은 ValueError 다."""
    if text is None or text == "":
        return "", ""
    if not isinstance(text, str) or len(text) > CURSOR_CHARS or not _URLSAFE.fullmatch(text):
        raise ValueError("not a cursor")
    try:
        raw = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise ValueError("not a cursor") from None
    if not isinstance(raw, dict) or set(raw) != {"v", "at", "k"} or raw["v"] != VERSION:
        raise ValueError("not a cursor")
    at, key = raw["at"], raw["k"]
    _check(at, key)
    return at, key


def _check(at: object, key: object) -> None:
    if not isinstance(at, str) or not isinstance(key, str):
        raise ValueError("not a cursor")
    if (at, key) == ("", ""):
        return
    if not _STAMP.fullmatch(at) or len(key) > KEY_CHARS or not _KEY.fullmatch(key):
        raise ValueError("not a cursor")
