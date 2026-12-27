"""Connect REST와 클라이언트 사이의 오류 계약."""
from __future__ import annotations

from typing import Any


class ConnectError(Exception):
    """Structured error raised by ConnectManager for REST API handlers."""

    def __init__(self, status: int, code: str, message: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.extra = dict(extra or {})

    def body(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {"code": self.code, "message": self.message},
            "detail": self.message,
        }
        payload.update(self.extra)
        return payload
