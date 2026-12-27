"""`tasks.TaskError` → HTTP 거절. 문장 곁의 칸(`extra`, D870 - 어느 컴퓨터가 왜 못 하고 무엇이 대신 되는지)이 있으면 함께 옮긴다."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import tasks


class Explained(HTTPException):
    """칸이 더 있는 거절. 처리기(`install`)가 `{code, computer, …, detail}` 로 옮기고, 처리기가 없는 앱에서도 상태와 문장은 같다."""

    def __init__(self, status: int, detail: str, extra: dict[str, Any]):
        super().__init__(status, detail)
        self.extra = extra


def http(exc: tasks.TaskError) -> HTTPException:
    return Explained(exc.status, str(exc), exc.extra) if exc.extra else HTTPException(exc.status, str(exc))


def install(app: FastAPI) -> None:
    @app.exception_handler(Explained)
    async def explained(_request: Request, exc: Explained) -> JSONResponse:
        return JSONResponse({**exc.extra, "detail": exc.detail}, status_code=exc.status_code)
