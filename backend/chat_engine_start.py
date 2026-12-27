"""새 대화가 처음에 듣는 말(D794) — 엔진이 새 벤더 세션의 첫 말을 보내기 직전에 한 번 묻는다.

- **기억의 글은 싣지 않는다.** 무엇이 몇 개 있고 사람의 첫 말 가운데 어떤 낱말이 거기에 나오는지만 알린다(`memory.brief`). 에이전트가 골라 찾고 연 기억만 그 모델의 회사로 간다. 세는 범위는 그
  에이전트가 스스로 찾을 때와 같다(`chat_engine.memory_caller`).
- **앞 대화를 이어도 되는가를 답한다.** 특화 에이전트의 새 대화는 같은 프로젝트에서 바로 전에 나눈 대화의 끝을 이어받는다. 그 글은 엔진에 있고 여기서는 읽지 않는다. 사람의 노트(D773)나 잠근 기억(D785)을
  연 대화는 잇지 않는다 — 그 글은 그 대화에서만 읽기로 한 것이다.
- **대화를 막지 않는다.** 못 지으면 빈 글이고, 이어도 되는지 모르면 잇지 않는다. 엔진도 제 시간 제한 안에 답이 없으면 그냥 시작한다.
"""
from __future__ import annotations

import logging
from typing import Any

from backend import chat_engine

_log = logging.getLogger("nabla.memory")

QUERY_MAX = 2000                # 첫 말에서 낱말을 읽는 길이
BOUND = 3.0                     # 저장소의 문장 · 잠금 대기의 상한(초) — 엔진이 기다리는 시간보다 짧다
HEAD = "## Memory"


def begin(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """`{text}` — 첫 말 앞에 붙일 글이고, 알릴 것이 없으면 비어 있다. `previousThreadId` 를 실으면 `previousChat` 도 답한다: 이어도 되면 `open`, 아니면 `closed`."""
    if not isinstance(body, dict):
        raise chat_engine.EngineError(400, "invalid", "The request body must be an object")
    query, previous = body.get("query", ""), body.get("previousThreadId")
    if not isinstance(query, str):
        raise chat_engine.EngineError(400, "invalid", "query must be text")
    caller = chat_engine.memory_caller(conn, body)
    return {"text": _memory(caller, query[:QUERY_MAX]),
            **({} if previous is None else {"previousChat": _previous(chat_engine._required_thread({"threadId": previous}))})}


def _memory(caller: Any, query: str) -> str:
    from backend.memory import brief, lock_notes
    from backend.memory.store import default_store

    try:
        text, _notes = brief.start(default_store(), caller, query, search=lock_notes.CHAT_SEARCH, read=lock_notes.CHAT_READ,
                                   notes_tool=lock_notes.CHAT_CORE, bound=BOUND)
    except Exception as exc:  # noqa: BLE001 - 기억은 선택 기능이다. 저장소의 어떤 실패도 대화의 시작을 막지 않는다
        _log.warning("chat memory: a new chat started without a word about its memories (%s)", type(exc).__name__)
        return ""
    return f"{HEAD}\n{text}" if text else ""


def _previous(thread: str) -> str:
    from backend.memory import notes
    from backend.memory.store import default_store

    try:
        shut = notes.opened(thread) or default_store().opened_locked([chat_engine.thread_task(thread)])
    except Exception as exc:  # noqa: BLE001 - 모르면 잇지 않는다
        _log.warning("chat memory: could not tell whether the last chat may be continued (%s)", type(exc).__name__)
        shut = True
    return "closed" if shut else "open"
