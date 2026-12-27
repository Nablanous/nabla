"""기록의 비서가 지금 누구인가(D813).

비서는 둘 가운데 하나다 - 이 PC 의 연결(`<연결 id>`)이거나, 게이트웨이를 지나 이 PC 로 오는 원격 앱(`remote:<호출자 id>`)이다. 열쇠는 `assistant_threads.Caller.key` 와 같은
글자다. 봇(`bot`)은 한 연결을 나눠 쓰는 앱에서 어느 봇이 맡았는지 적는 이름일 뿐이다 - 허락은 연결의 것이다.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from backend import chat_operate, connection_reach, pc_home_callers, reports, tasks
from backend.connection_capabilities import capability_on

REMOTE = "remote:"


def _threads_on(conn: Optional[Mapping[str, Any]]) -> bool:
    return bool(conn) and not conn.get("revoked_at") and capability_on(conn.get("can"), conn.get("kind"), "threads")


def _edits(conn: Optional[Mapping[str, Any]], own: Any = None) -> bool:
    """파일을 고칠 수 있는가 - `own` 은 이 원격 앱에만 정한 상한이다."""
    return (own or ((conn or {}).get("allow") or {}).get("max_permission")) == "edits"


def of(record: Mapping[str, Any]) -> dict[str, Any]:
    """`{id, kind, name, service, connected, edits}` - 연결이 끊겼거나 다른 비서가 되었으면 `connected` 가 거짓이고 이름은 마지막으로 아는 것이다."""
    key, bot = record["assistant"], record.get("bot") or {}
    if key.startswith(REMOTE):
        caller, home = pc_home_callers.effective_caller(key[len(REMOTE):]) or {}, tasks.get_connection(connection_reach.HOME)
        now = next((row["name"] for row in caller.get("bots") or [] if row["id"] == bot.get("id")), None)
        return {"id": key[len(REMOTE):], "kind": "caller", "name": now or bot.get("name") or caller.get("name") or "Personal agent",
                "service": caller.get("service") or "other", "connected": bool(caller) and _threads_on(home), "edits": _edits(home, caller.get("max_permission"))}
    conn = tasks.get_connection(key)
    same = conn is not None and str(conn.get("created_at") or "") == record["since"]
    agent = reports.agent_for_connection(key) if same else None
    return {"id": key, "kind": "connection", "name": bot.get("name") or (chat_operate._display_name(conn) if same else key),
            "service": (agent or {}).get("service") or (conn.get("service") if same else None) or "other", "connected": same and _threads_on(conn),
            "edits": same and _edits(conn)}
