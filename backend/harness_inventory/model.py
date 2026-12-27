"""하네스 인벤토리의 데이터 모양 — 에이전트 상세 `MCP & plugins` 보기가 받는 것.

이 모양에는 env · 헤더 · 인자 · URL 쿼리를 담을 칸이 없다. 수집기는 벤더 출력에서 이름 · 전송 방식 · 표시용 대상만
뽑아 담고, 대상과 설명은 `safe` 를 지난 문자열만 받는다(Codex `mcp list --json` · Devin `mcp list` 는 값을 원문으로 낸다).

상태 어휘는 닫혀 있다. 설정만 읽은 줄은 `configured` · `disabled` · `pending`(승인 · 신뢰 전이라 안 붙는 것)이고,
연결 확인(`live`)을 거친 줄만 `connected` · `needs_auth` · `failed` 를 갖는다. `unknown` 은 벤더가 낸 상태 글을
이 어휘로 옮기지 못했을 때다 — 짐작해서 초록으로 칠하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Optional

STATUSES = ("connected", "needs_auth", "failed", "pending", "disabled", "configured", "unknown")
TRANSPORTS = ("stdio", "http", "sse", "ws", "unknown")


@dataclass(frozen=True)
class Method:
    """어떤 방식으로 읽었는지 — 화면에 그대로 나가는 영어 한 줄과, 서버에 실제로 붙어 봤는지."""

    label: str
    live: bool = False

    def to_json(self) -> dict:
        return {"label": self.label, "live": self.live}


@dataclass(frozen=True)
class Server:
    name: str
    transport: str = "unknown"
    target: Optional[str] = None
    source: Optional[str] = None
    status: str = "configured"
    detail: Optional[str] = None
    tools: Optional[int] = None

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"unknown server status {self.status!r}")
        if self.transport not in TRANSPORTS:
            raise ValueError(f"unknown transport {self.transport!r}")

    def to_json(self) -> dict:
        return {"name": self.name, "transport": self.transport, "target": self.target, "source": self.source,
                "status": self.status, "detail": self.detail, "tools": self.tools}

    @classmethod
    def from_json(cls, row: dict) -> "Server":
        """`to_json` 의 역 - 인벤토리 JSON 이 더 싣는 칸(줄의 `toggle` 따위)은 버린다."""
        return cls(**{f.name: row[f.name] for f in fields(cls) if f.name in row})


@dataclass(frozen=True)
class Plugin:
    """`key` 는 벤더가 그 플러그인을 부르는 id(`bkit@bkit-marketplace` 꼴) - 스위치가 명령 · 설정 칸에 쓴다. 화면에는 `name` 이 보이고,
    JSON 의 `id`(`key`, 없으면 `name`)가 스위치의 주소다 - 다른 마켓의 같은 이름 플러그인 둘을 가른다. 경로도 비밀도 아니다."""

    name: str
    version: Optional[str] = None
    enabled: Optional[bool] = None
    source: Optional[str] = None
    mcp: tuple[str, ...] = ()
    key: Optional[str] = None

    @property
    def ident(self) -> str:
        return self.key or self.name

    def to_json(self) -> dict:
        return {"name": self.name, "id": self.ident, "version": self.version, "enabled": self.enabled, "source": self.source,
                "mcp": list(self.mcp)}


@dataclass(frozen=True)
class Listing:
    """한 구역(MCP · 플러그인 · 연결 확인)의 결과. 못 읽었으면 `error` 에 이미 가린 이유 한 줄."""

    method: Method
    items: tuple = ()
    error: Optional[str] = None

    def to_json(self) -> dict:
        return {"method": self.method.to_json(), "items": [i.to_json() for i in self.items], "error": self.error}


def transport_of(declared: object, *, command: object = None, url: object = None) -> str:
    """벤더마다 다른 전송 이름을 어휘로 접는다. 선언이 없으면 `command` 는 stdio, `url` 은 http 로 본다(벤더 기본과 같다)."""
    word = str(declared or "").strip().lower().replace("-", "_")
    if word in ("stdio", "local", "command"):
        return "stdio"
    if word in ("http", "streamable_http", "streamablehttp", "streamable", "remote"):
        return "http"
    if word == "sse":
        return "sse"
    if word in ("ws", "websocket"):
        return "ws"
    if not word:
        if command:
            return "stdio"
        if url:
            return "http"
    return "unknown"
