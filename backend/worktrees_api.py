"""프로젝트 worktree의 준비 · 지우기 표면. 실행과 파일 복사는 후속 소비자의 몫이다."""
from __future__ import annotations

import logging
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, ValidationError

from backend import api_errors, projects, worktrees
from backend.api_auth import require_human

router = APIRouter()
_log = logging.getLogger("nabla.worktrees_api")


class WorktreeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: StrictStr
    branch: StrictStr | None = None
    base: StrictStr | None = None
    clone: StrictStr | None = None
    detached: StrictBool = False


def _answer(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except worktrees.WorktreeError as exc:
        detail = {
            "message": api_errors.safe_api_detail(
                exc, fallback="Could not complete the worktree request",
                logger=_log, context="worktree request",
            )
        }
        if exc.worktree_id:
            detail["worktree_id"] = exc.worktree_id
        raise HTTPException(exc.status_code, detail) from None
    except projects.ProjectError as exc:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                exc, fallback="Could not inspect this project",
                logger=_log, context="worktree project request",
            ),
        ) from None
    except OSError:
        raise HTTPException(409, "Could not access this project's worktree files") from None


@router.get("/projects/{project_id}/worktrees")
def project_worktrees(project_id: str):
    return {"worktrees": _answer(lambda: worktrees.list_worktrees(project_id))}


@router.post("/worktrees")
def worktree_create(request: Request, body: dict[str, Any] | None = None):
    require_human(request)
    try:
        params = WorktreeCreate.model_validate(body or {})
    except ValidationError:
        raise HTTPException(400, "Provide a project and valid worktree options") from None
    return _answer(lambda: worktrees.create_worktree(params.project, branch=params.branch,
                                                    base=params.base, clone=params.clone,
                                                    detached=params.detached))


@router.post("/worktrees/{worktree_id}/setup")
def worktree_setup(worktree_id: str, request: Request):
    require_human(request)
    return _answer(lambda: worktrees.retry_setup(worktree_id))


@router.delete("/worktrees/{worktree_id}")
def worktree_remove(worktree_id: str, request: Request):
    """Nabla 가 만든 worktree 와 그 로컬 브랜치를 지운다(WP21) - `nabla worktrees remove` 와 같은 서비스 함수, 잃을 것이 있으면 409 와 까닭."""
    require_human(request)
    return _answer(lambda: worktrees.remove_worktree(worktree_id))
