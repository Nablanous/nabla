"""연결 열쇠 라우트 - `/api/connections/{conn_id}` 와 `/api/connections/{conn_id}/key*`(D201, PRD #114 의 PR L1).

판정은 `backend/connection_keys.py` 에 있고 이 파일은 HTTP 로 옮길 뿐이다. 호출자는 둘이다:

- **사람(토큰 · 세션)** - 열쇠를 발급 · 회전(`require_human` - 승인 정책이 켜져 있으면 브라우저 세션만. 채팅 엔진에 묶인 연결은 정책과 상관없이 세션만이다 -
  `connection_keys.engine_bound`, D655 2)하고, 상태를 읽고, 거둔다. 거두기(`DELETE`)는 연결 철회
  (`POST /connections/{id}/revoke`)처럼 거절이라 `require_human` 이 없다 - 토큰으로도 된다. 열쇠의 원문은 발급 · 회전의 응답에 **한 번** 나온다
  (`Cache-Control: no-store`). 상태 조회는 시각만 돌려주고 원문도 해시도 싣지 않는다.
- **연결 열쇠** - `GET /connections/{conn_id}` 하나만 열려 있다(자기 연결 문서 읽기 - 다리가 열쇠 방식에서 연결의 범위 · 철회를 다시 읽는 문). `/key*` 는
  허용 목록(`connection_keys.ROUTES`)에 없어 열쇠로는 403 이고, `require_human` 은 모르는 자격 종류를 사람으로 치지 않으므로 그쪽도 못 지난다.

오류는 `tasks.TaskError`(상태 코드를 든다)를 그대로 HTTP 로 옮긴다 - 문장은 영어이고 값 · 경로를 싣지 않는다. 저장소 락을 못 잡으면(`TimeoutError`) 락 파일 경로가
든 예외 문장을 그대로 내지 않고 고정 문장 409 를 낸다. 함수 이름에 허락을 뜻하는 낱말을 쓰지 않는다(`tests/surface/test_approval_human.py` 의 전수가 그 낱말로 찾는다).

주의: `main.py` 가 이 라우터를 기존 라우트 **전부 뒤에** include 한다 - 라우트 골든은 뒤에 더하기만 한다.
"""
from __future__ import annotations

import asyncio
import functools
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import connection_keys, tasks, team_compat
from backend.api_auth import HumanRequired, require_human

router = APIRouter()

BUSY = "Nabla is busy updating connection keys — try again"


async def _run(fn: Callable[..., Any], *args: Any) -> Any:
    """블로킹 일(파일 읽기 · 락 · 쓰기)을 스레드에서 돌리고 오류를 HTTP 로 옮긴다."""
    try:
        return await asyncio.to_thread(fn, *args)
    except tasks.SessionOnly as exc:
        raise HumanRequired(403, "session", str(exc)) from None
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, BUSY) from None


def _connection(conn_id: str) -> dict[str, Any]:
    """저장된 연결 문서 - 없으면 404. 문서 안의 id 가 파일 이름과 다르면 연결로 치지 않는다(`tasks.list_connections` · `connection_keys` 와 같다)."""
    conn = tasks.get_connection(conn_id)
    if conn is None or conn.get("id") != conn_id:
        raise tasks.NotFound("Connection not found")
    return conn


def _key_status(conn_id: str) -> dict[str, Any]:
    _connection(conn_id)
    return {"connection": conn_id, "key": connection_keys.status(conn_id)}


def _no_store(result: dict[str, Any]) -> JSONResponse:
    """열쇠 원문이 든 응답 - 프록시 · 브라우저 캐시에 남기지 않는다."""
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/connections/{conn_id}")
async def read_connection(conn_id: str, request: Request):
    """연결 문서 하나(저장된 그대로). 연결 열쇠로 열리는 유일한 `/connections` 문이다 - 자기 연결만(허용 목록의 `path` 행). 로그인한 원격 앱에는 이 요청을 판정한 능력을
    싣는다 - 로그인 창에서 허락한 것까지다(D793). 앱의 도구 목록이 이 문서를 따른다. 연결된 컴퓨터가 여럿이면 그 수도 싣는다(D870)."""
    conn = await _run(_connection, conn_id)
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") == "oauth" and isinstance(auth.get("can"), dict):
        conn = {**conn, "can": auth["can"]}
    if auth.get("kind") in ("oauth", "connection") and conn.get("tenant"):
        linked = await asyncio.to_thread(_linked_computers, conn)
        if linked > 1:
            conn = {**conn, "linked_computers": linked}
    return team_compat.connection_response(conn)


def _linked_computers(conn: dict[str, Any]) -> int:
    from backend import pc_home

    try:
        who = pc_home.person_and_tenant(conn)
        return len(pc_home.computers(*who)) if who else 0
    except (tasks.TaskError, OSError):               # 도구 목록의 칸 하나를 가르는 수다 - 읽지 못해도 앱은 제 문서를 읽는다
        return 0


@router.get("/connections/{conn_id}/key")
async def read_connection_key_status(conn_id: str):
    """이 연결의 지금 열쇠 상태 - `key` 는 `{"issued_at", "rotated_at"}` 이거나 열쇠가 없으면 null. 원문도 해시도 싣지 않는다. 연결이 없으면 404."""
    return await _run(_key_status, conn_id)


async def _keyed(fn: Callable[..., Any], conn_id: str, proof: dict) -> JSONResponse:
    """발급 · 회전의 몸 - 엔진에 묶인 연결(`connection_keys.engine_bound`)은 승인 정책과 상관없이 브라우저 세션만이다(D655 2, PR #663 보안 검토 P2-1). 판정은 여기서
    먼저 읽지 않고 `connection_keys` 가 쓰기와 같은 잠금 안에서 한다. 거절은 연결 저장과 같은 `needs: "session"` 403 이다(`_run`)."""
    return _no_store(await _run(functools.partial(fn, conn_id, session=proof.get("by") == "session")))


@router.post("/connections/{conn_id}/key")
async def issue_connection_key(conn_id: str, proof: dict = Depends(require_human)):
    """열쇠 첫 발급 - 응답의 `key` 가 원문이 나오는 유일한 자리다. 이미 있으면 409(`rotate` 로 갈아 끼운다)."""
    return await _keyed(connection_keys.issue, conn_id, proof)


@router.post("/connections/{conn_id}/key/rotate")
async def rotate_connection_key(conn_id: str, proof: dict = Depends(require_human)):
    """열쇠를 새로 짓고 옛 것을 죽인다 - 옛 열쇠는 다음 요청부터 401. 열쇠가 없으면 404(`issue` 먼저)."""
    return await _keyed(connection_keys.rotate, conn_id, proof)


@router.delete("/connections/{conn_id}/key")
async def revoke_connection_key(conn_id: str):
    """열쇠만 거둔다(연결은 그대로) - 두 번 불러도 같다. 연결 자체의 철회는 `POST /connections/{conn_id}/revoke` 다."""
    return await _run(connection_keys.revoke, conn_id)
