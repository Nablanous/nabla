"""읽기 전용 Automations 인벤토리. 기존 Routine 쓰기 라우트는 그대로 둔다."""
from fastapi import APIRouter, Depends, Query, Request

from backend.api_auth import require_human

router = APIRouter()


@router.get('/automations')
def inventory(request: Request, kind: str | None = Query(None, pattern='^(routine|workflow)$'),
              owner: str | None = None, source: str | None = None, status: str | None = None,
              show_system: bool = False):
    return request.app.state.automation_inventory.snapshot(kind=kind, owner_id=owner, source=source,
                                                          status=status, show_system=show_system)


@router.post('/automations/refresh')
def refresh(request: Request):
    return request.app.state.automation_inventory.snapshot(refresh=True)


@router.post('/automations/scan-stopped-distributions')
def scan_stopped(request: Request, proof: dict = Depends(require_human)):
    return request.app.state.automation_inventory.snapshot(refresh=True, scan_stopped=True)
