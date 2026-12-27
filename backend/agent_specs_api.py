"""Builder Studio 에이전트의 쓰기 문 · 켜짐 판정 조회(D195 · AP1).

경로는 새 이름표 `/registry/agent-specs` 다 — `/registry/roster/{agent_id}` 와 세그먼트가 갈려 가림 짝이 없고, D174 의 계산되는
읽기 모델(`/registry/profiles`)과 이름이 섞이지 않는다(⟨결정 7⟩). 쓰기 넷(만들기 · 고치기 · Undo · 지우기)은 모두 `require_human` 을
**먼저** 지난다 — 승인을 켠 정책에서는 브라우저 세션만 쓴다(D163 · `tests/surface/test_approval_human.py` 의 표). 고치기 · Undo ·
지우기는 `base_revision` 을 받고 어긋나면 409 다(`repository_edit.DocumentConflict` 의 처리기).

`GET /registry/harness-capabilities` 는 화면이 회색 칸과 까닭을 그리는 원천이다 — 하네스 목록 · 칸 · 판정을 화면에 다시 적지 않는다.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request

from backend import agent_specs, api_errors, repository_edit, roster
from backend import harness_capabilities as caps
from backend.api_auth import require_human

router = APIRouter()
_log = logging.getLogger("nabla.agent_specs_api")


def _answer(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except agent_specs.SpecMissing:
        raise HTTPException(404, "Agent not found") from None
    except repository_edit.DocumentConflict:
        raise
    except roster.AgentNotDeleted as exc:        # 지우기가 채팅 엔진 설정 줄을 걷지 못했다 - 로스터 지우기와 같은 409
        raise HTTPException(
            409,
            api_errors.safe_api_detail(
                exc, fallback="Could not delete this agent right now",
                logger=_log, context="delete agent spec",
            ),
        ) from None
    except ValueError as exc:                    # SpecError 와 저장 문(`roster.save_agent`)의 거절
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                exc, fallback="Could not save this agent",
                logger=_log, context="agent spec request",
            ),
        ) from None


def _cleared(out: Any) -> Any:
    from backend.availability import forget_checks

    forget_checks()                              # 방금 쓴 에이전트가 고르기에 곧바로 보이게(로스터 라우트와 같다)
    return out


@router.get("/registry/harness-capabilities")
def harness_capabilities_view():
    """범위의 하네스마다 하네스 단의 까닭과 칸마다의 판정(PRD §7.3) — 지금 판은 측정된 칸이 있을 때만 읽는다."""
    from backend import harness_catalog

    def version_for(harness: str) -> Callable[[], Optional[str]]:
        row = harness_catalog.get(harness) or {}
        command = row.get("detect") or (row.get("launch") or [None])[0]
        return lambda: caps.current_version(command)

    return {"harnesses": [caps.view(h, version_for(h)) for h in caps.HARNESSES]}


@router.get("/registry/agent-specs/{agent_id}")
def agent_spec_read(agent_id: str):
    return _answer(lambda: agent_specs.read(agent_id))


@router.post("/registry/agent-specs")
def agent_spec_create(body: dict[str, Any], request: Request):
    require_human(request)
    return _cleared(_answer(lambda: agent_specs.create(body)))


@router.put("/registry/agent-specs/{agent_id}")
def agent_spec_update(agent_id: str, body: dict[str, Any], request: Request):
    require_human(request)
    return _cleared(_answer(lambda: agent_specs.update(agent_id, body)))


@router.post("/registry/agent-specs/{agent_id}/undo")
def agent_spec_undo(agent_id: str, body: dict[str, Any], request: Request):
    require_human(request)
    return _cleared(_answer(lambda: agent_specs.undo(agent_id, body.get("base_revision"))))


@router.delete("/registry/agent-specs/{agent_id}")
def agent_spec_delete(agent_id: str, request: Request, base_revision: Optional[int] = None):
    require_human(request)
    return _cleared(_answer(lambda: agent_specs.delete(agent_id, base_revision)))
