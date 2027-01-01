"""호스트 소유자가 읽는 감사 목록. 기존 계열 뒤에 등록한다.

원장에는 사람 id(`actor.id`)만 쓰여 있다. **읽을 때** member actor 에 표시 이름(`actor.name`)을 붙인다(LP2, D482) - 뺀 사람도 풀린다(기록을 지우지 않는다).
`route_capabilities`는 이 라우트를 `host`로 닫는다. private 세션의 행을 메타데이터만 남기는
계정별 투영은 아직 없으므로, 계정 세션에 원장 전체를 공개하지 않는다.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from backend import audit

router = APIRouter()


def _stamp(value: str | None, *, end=False):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if len(value) == 10 and end:
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999000)
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except ValueError:
        raise HTTPException(400, "Audit dates must use ISO 8601") from None


def _named(rows: list[dict], request: Request) -> list[dict]:
    """member actor 에 표시 이름을 붙인다. 원장의 줄은 고치지 않고 사본에 붙인다. 이름은 사람 파일이 안다(`owner_identity` - 팀 모듈이 없는 설치는 이름 없이 그대로다)."""
    if not any((row.get("actor") or {}).get("type") == "member" for row in rows):
        return rows
    from backend import owner_identity

    store = request.app.state.api_auth.people()
    try:
        owner = owner_identity.current().owner()
    except Exception:  # noqa: BLE001 - 테넌시를 못 읽어도 감사 목록은 읽힌다(이름만 빠진다)
        owner = None
    named = []
    for row in rows:
        who = row.get("actor") or {}
        if who.get("type") == "member":
            name = store.display_name(str(who.get("id") or ""), owner)
            row = {**row, "actor": {**who, "name": name} if name else who}
        named.append(row)
    return named


@router.get("/audit")
def activity(request: Request, since: str | None = None, until: str | None = None, agent: str | None = None,
             run: str | None = None, kind: str | None = None, limit: int = 100,
             category: str | None = None, node: str | None = None):
    rows = audit.read(since=_stamp(since), until=_stamp(until, end=True),
                      agent=agent, run=run, kind=kind, category=category, node=node, limit=limit,
                      early_stop=True)
    return {"items": _named(rows, request)}
