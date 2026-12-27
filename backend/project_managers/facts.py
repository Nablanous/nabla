"""Nabla 가 아는 사실(D813) - 맡은 프로젝트에서 무엇이 끝났고, 무엇이 돌고, 무엇이 주인을 기다리는가.

비서의 말이 아니라 엔진의 스레드 줄에서 읽는다. 보고마다 비서의 글 옆에 따로 붙으므로, "다 했다" 는 말과 실제로 끝난 일을 사람이 나란히 본다. Task 가 연 스레드는 비서가 읽을 수 없는
것이라 세지 않는다(`assistant_threads._listed`).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional

from backend import assistant_threads, chat_operate, project_sessions, reports
from backend.chat_engine import EngineError

SHOWN = 10                    # 갈래마다 이름을 적는 스레드 - 나머지는 수로만 말한다
EVENTS = 15
EVENT_KINDS = ("task.", "run.", "pr.", "review.")
#: 갈래와 제목에 쓰는 말(하나일 때 · 여럿일 때). 사람이 먼저 알아야 하는 차례다
KINDS = {"needs_you": ("needs you", "need you"), "failed": ("failed", "failed"), "done": ("done", "done"), "in_progress": ("running", "running")}
_ENDED = {"completed": "done", "failed": "failed", "rolled_back": "failed"}


def after(stamp: Any, since: datetime) -> bool:
    """그때나 그 뒤에 있었던 일인가. 보고와 점검의 때는 초까지만 적으므로 같은 초의 일은 뒤에 있었던 것으로 친다 - 두 번 말하는 편이 빠뜨리는 것보다 낫다."""
    at = chat_operate._parse(stamp)
    return at is not None and at >= since


def _kind(row: Mapping[str, Any], since: datetime) -> Optional[str]:
    """이 스레드의 갈래. 그 시각 앞에 끝난 것과 사람이 멈춘 것은 아무 갈래도 아니다."""
    status = assistant_threads._status(row, None)
    if status in ("needs_owner", "running"):
        return "needs_you" if status == "needs_owner" else "in_progress"
    return _ENDED.get(str(row.get("status"))) if after(row.get("lastActivityAt"), since) else None


def gather(project: Mapping[str, Any], *, since: datetime) -> dict[str, Any]:
    """`{since, state, counts, needs_you, failed, done, in_progress, spend}`. `state` 가 `ok` 가 아니면 엔진을 읽지 못한 것이고 수는 비어 있다."""
    read = project_sessions.engine_sessions(dict(project))
    found: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
    for row in [*read["rows"], *read["archived"]]:
        kind = _kind(row, since) if row.get("madeBy") != "task" else None
        if kind is not None:
            found[kind].append({"thread_id": row["threadId"], "title": assistant_threads._shown(row.get("title"), row.get("workspacePath")),
                                "agent": row.get("agentName") or "An agent", "at": row.get("lastActivityAt")})
    return {"since": reports.stamp(since), "state": read["state"], "counts": {kind: len(rows) for kind, rows in found.items()} if read["state"] == "ok" else {},
            **{kind: rows[:SHOWN] for kind, rows in found.items()},
            "spend": None if read["state"] != "ok" or read.get("usageIncomplete") else read.get("spend")}


def headline(facts: Mapping[str, Any]) -> str:
    """사실로 지은 제목 한 줄 - `2 done, 1 needs you`."""
    if facts["state"] != "ok":
        return "Report"
    counts = facts["counts"]
    return ", ".join(f"{counts[kind]} {words[counts[kind] != 1]}" for kind, words in KINDS.items() if counts[kind]) or "Nothing new"


def events(project: Mapping[str, Any], *, since: datetime) -> list[dict[str, Any]]:
    """스레드 말고 이 프로젝트에 있었던 일(Task · 팀 실행 · PR · 리뷰), 새것부터. 원장을 읽지 못하면 비어 있다."""
    try:
        rows = project_sessions.activity(dict(project))["rows"]
    except EngineError:
        return []
    return [{"at": row["at"], "text": assistant_threads._shown(row["text"]), **({"by": row["agent"]} if row.get("agent") else {})}
            for row in rows if row["type"].startswith(EVENT_KINDS) and after(row["at"], since)][:EVENTS]
