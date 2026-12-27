"""지금 열려 있는 일을 한 번에(D870) - `thread_list` · `chat_list` 의 `scope` 와, 두 목록이 서로를 가리키는 말.

사람은 "지금 뭐 떠 있어?" 라고 묻고, 봇은 두 목록 가운데 하나만 부른다. 그래서 대화 목록은 Nabla 에 열린 스레드가 몇 개인지 말하고, 스레드 목록은 이 앱의 대화를 곁들인다.

- `all`(기본) 모두 · `app` Nabla 앱에서 열린 것 · `mcp` 비서가 도구로 연 것. 누가 열었는지는 줄마다 `opened_by` 가 말한다(`assistant_threads._opener`).
- 컴퓨터의 버전과 상관없이 같다 - 옛 앱이 주는 줄에도 `opened_by` 와 `status` 가 있어, 거르고 세는 일은 답을 받은 쪽이 한다.
"""
from __future__ import annotations

from typing import Any, Mapping

from backend import chat_operate, tasks

SCOPES = ("all", "app", "mcp")
IN_APP = ("owner", "nabla")
CHATS_SHOWN = 10
_CHAT_STATUS = {"pending_approval": "needs_owner"}       # 대화의 상태를 스레드 목록의 말로


def checked(scope: Any) -> str:
    if scope in (None, ""):
        return "all"
    if scope not in SCOPES:
        raise tasks.Invalid("scope is one of " + ", ".join(SCOPES))
    return scope


def most(limit: Any) -> int:
    if limit in (None, ""):
        return chat_operate.LIST_DEFAULT
    count = int(limit) if isinstance(limit, str) and limit.isascii() and limit.isdigit() and len(limit) < 4 else 0
    if not 1 <= count <= chat_operate.LIST_MAX:
        raise tasks.Invalid(f"limit must be a number from 1 to {chat_operate.LIST_MAX}")
    return count


def threads_in(answer: Mapping[str, Any], scope: str, limit: int) -> dict[str, Any]:
    """목록 전부(`LIST_MAX` 까지)를 받아 `scope` 로 거르고 `limit` 으로 자른다."""
    rows = [row for row in answer.get("threads") or () if scope == "all" or (row.get("opened_by") in IN_APP) == (scope == "app")]
    return {**answer, "threads": rows[:limit], "total": len(rows) if scope != "all" else answer.get("total"), "truncated": answer.get("truncated") is True or len(rows) > limit}


def counts(answer: Mapping[str, Any]) -> dict[str, Any]:
    """열린 스레드의 수 - 전체 · 도는 것 · 사람을 기다리는 것. 목록이 잘렸으면 `at_least` 가 참이다."""
    rows = [row for row in answer.get("threads") or () if isinstance(row, dict)]
    total = answer.get("total")
    return {"open": total if type(total) is int else len(rows), "running": sum(row.get("status") in ("queued", "running") for row in rows),
            "waiting_for_person": sum(row.get("status") == "needs_owner" for row in rows), **({"at_least": True} if answer.get("truncated") is True else {})}


def with_chats(answer: dict[str, Any], chats: Mapping[str, Any], wanted: set[str]) -> dict[str, Any]:
    """스레드 목록에 이 앱의 대화를 짧게 곁들인다 - 닫힌 것은 빼고, 없으면 칸도 없다."""
    rows = [{"session_id": row.get("session_id"), "title": row.get("title"), "status": _CHAT_STATUS.get(row.get("status"), row.get("status")), "updated_at": row.get("updated_at")}
            for row in chats.get("chats") or () if isinstance(row, dict) and row.get("status") != "closed"]
    rows = [row for row in rows if not wanted or row["status"] in wanted]
    return {**answer, "chats": rows[:CHATS_SHOWN], "note": f"chats are the ones you opened with chat_start: read them with chat_get. {answer.get('note') or ''}".rstrip()} if rows else answer


def with_threads(answer: dict[str, Any], threads: Mapping[str, Any] | str) -> dict[str, Any]:
    """대화 목록에 Nabla 에 열린 스레드의 수를 단다. 글이면 세지 못한 까닭이다."""
    if isinstance(threads, str):
        return {**answer, "note": f"Coding threads are not counted here: {threads.rstrip('.')}. {answer.get('note') or ''}".rstrip()}
    found = counts(threads)
    if not found["open"]:
        return {**answer, "open_threads": found}
    many = f"{found['open']}{' or more' if found.get('at_least') else ''} coding thread{'' if found['open'] == 1 else 's'}"
    return {**answer, "open_threads": found, "note": f"This list has only the chats you opened. {many} {'is' if found['open'] == 1 else 'are'} open in Nabla: call thread_list to see "
                                                     f"them. {answer.get('note') or ''}".rstrip()}
