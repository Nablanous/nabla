"""Account dependency inspection and explicit rebinding API (prop-2026-12-08-3).

Mounted at the end of ``backend/main.py:create_app()`` under ``/api`` so existing
route ordering stays unchanged. All routes are host-only (``HOST`` in
``route_capabilities.py``) and rebinding requires a browser session
(``require_session``) regardless of the approval policy setting.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend import account_dependencies, api_errors, chat_engines
from backend.api_auth import require_session

router = APIRouter()
_log = logging.getLogger("nabla.account_dependencies_api")
_SESSION_DETAIL = "Changing account assignments needs the Nabla window on this computer"


def _detail(exc: BaseException, fallback: str, context: str) -> str:
    return api_errors.safe_api_detail(exc, fallback=fallback, logger=_log, context=context)


@router.get("/account-dependencies/orphans")
def list_orphaned_account_dependencies():
    """Return items currently orphaned by a removed or unassigned account."""
    try:
        return account_dependencies.inspect_orphans()
    except ValueError as exc:
        raise HTTPException(400, _detail(exc, "Could not inspect account dependencies", "inspect orphans")) from None


@router.get("/account-dependencies/{account_id}")
def get_account_dependencies(account_id: str):
    """Return every item that depends on ``account_id`` and available replacement accounts."""
    try:
        return account_dependencies.inspect_account(account_id)
    except ValueError as exc:
        raise HTTPException(400, _detail(exc, "Could not inspect account dependencies", "inspect account")) from None


@router.post("/account-dependencies/rebind")
def rebind_account_dependencies(body: dict[str, Any], request: Request):
    """Apply explicit user-selected rebinding decisions. Never auto-switches accounts."""
    require_session(request, _SESSION_DETAIL)
    if not isinstance(body, dict):
        raise HTTPException(400, "Send rebind decisions as a JSON object")
    extra = set(body) - {"source_account_id", "decisions"}
    if extra:
        raise HTTPException(400, "Unexpected fields in rebind request")
    try:
        done = account_dependencies.apply_rebind(
            body.get("decisions"),
            source_account_id=body.get("source_account_id"),
        )
    except (account_dependencies.RebindConflictError, TimeoutError) as exc:
        raise HTTPException(409, _detail(exc, "Could not update account dependencies right now", "rebind conflict")) from None
    except (account_dependencies.RebindError, ValueError) as exc:
        raise HTTPException(400, _detail(exc, "Could not update account dependencies", "rebind")) from None
    chat_engines.tell_engine()
    return done
