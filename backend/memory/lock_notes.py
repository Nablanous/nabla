"""잠근 기억(D785)을 만난 에이전트에게 하는 말 — 서버(`policy` · `injection` · `chat_engine`)와 기억 다리(`mcp_tools`)가 같은 글을 쓴다.

DB 를 읽지 않는 글뿐이다: 다리는 도구마다 새로 뜨는 짧은 프로세스라 저장소의 모듈(`locks`)을 부르지 않는다. 읽기 도구의 이름은 자리마다 다르다 — Nabla 가 띄운 세션은 `memory_read`,
Chat 은 `nabla_memory_read` 다.
"""
from __future__ import annotations

RUN_SEARCH, RUN_READ, RUN_CORE = "memory_search", "memory_read", "memory_read with target core"
CHAT_SEARCH, CHAT_READ, CHAT_CORE = "nabla_memory_search", "nabla_memory_read", "nabla_memory_core"

#: 허락을 받아 읽은 글도 이 일에만 쓴다 — 다시 저장하면 잠기지 않은 사본이 남는다
READ = ("A person let this session read this locked memory. Use it for this task only: do not save it or copy it into another memory, "
        "a file or a message unless the person asks for that.")
REFUSED = "A person did not allow this. Do the task without it, say what is missing, and do not ask again unless a person tells you to."
OUTSIDE = "This memory is locked. Read it in the Nabla app"


def how_to_read(tool: str) -> str:
    """잠근 기억을 이유 없이 열려 했을 때의 거절."""
    return f"A person locked this memory. To read it, call {tool} with its id and a reason. A person who manages it is then asked"


def names(more: int, tool: str) -> str:
    """찾기의 답에 이름만 실렸을 때 — `more` 는 싣지 못한 수다."""
    return (f"People locked the memories under locked, so only their names are shown. If your task needs one, call {tool} with its id "
            "and a reason: Nabla then asks a person."
            + (f" {more} more are locked. Names that match your query come first: search with words you expect in the name." if more else ""))


def pack(tool: str) -> str:
    """세션을 시작할 때 실린 이름 옆의 말."""
    return f"Lines marked locked are memories a person has locked. If your task needs one, call {tool} with its id and a reason: Nabla then asks a person."


def waiting(tool: str) -> str:
    return (f"A person has been asked in Nabla and has not answered yet. Go on with the parts that do not need it, then call {tool} again "
            "with the same id and reason. Do not look for the same text elsewhere.")


def answer(state: str, tool: str) -> str:
    """청에 대한 지금의 답 — 허락이면 할 말이 없다(글이 간다)."""
    return "" if state == "allowed" else waiting(tool) if state == "waiting" else REFUSED
