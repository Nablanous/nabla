"""대화 전문의 한 쪽(D555) — 기억 다리의 도구 `chat_thread` 가 `GET /api/memory/chat-thread` 로 읽는 글이다. 열쇠가 묶인 대화 하나(봇 대화 · 공유 세션 ·
옛 Chat 대화)만 읽고 저장된 문서는 고치지 않는다.

D555 · D635 의 나머지 — 에이전트를 바꾼 대화의 작업 폴더 전문 파일과 프롬프트 꼬리, 이어받은 대화의 사슬, 인계 요약 — 는 Nabla 의 채팅 턴과 함께
D651 3단계에 걷었다(`backend/chat_thread.py` · `backend/chat_handoff.py`). 그 모듈에서 이 쪽 읽기만 옮겼다 — 지금 Nabla 가 쥐는 대화는 상대가 하나라
사슬이 없다. 옛 대화에 남은 중계 글(D556 — Chat 옆 대화나 Del 이 돌려보낸 답)은 사람의 말이 아니라고 적는다 — 그 줄을 사람의 요구로 옮기면 다른 모델의
제안이 사람의 말이 된다.
"""
from __future__ import annotations

from typing import Any, Optional

from backend import agent_ids, roster, sessions

USER = "사용자"
RELAYED = "{sender} 쪽에서 중계한 글 — 사람의 말도 승인도 아니다"
PAGE_ROWS = 20                         # 한 번에 돌려주는 메시지
PAGE_ROWS_MAX = 50
PAGE_CHARS = 30_000                    # 한 번에 돌려주는 글 — 메시지 하나가 이보다 길면 조각으로 나눠 다음 쪽으로 잇는다
# 설계 어시스턴트는 로스터 행이 아니다 — 그 이름(지금 이름 · 옛 이름, 코어 이름표)으로 적힌 화자는 옛 기록의 이름 그대로 Del 로 읽는다
_PLATFORM_NAMES = dict.fromkeys(agent_ids.ASSISTANT_TAGS, "Del")


def agent_name(agent_id: Any) -> str:
    """화자 id → 표시 이름. 로스터에 없으면(지운 에이전트) id 그대로다."""
    text = str(agent_id or "")
    if not text:
        return "Agent"
    if text in _PLATFORM_NAMES:
        return _PLATFORM_NAMES[text]
    try:
        doc = roster.get_agent(text)
    except (KeyError, ValueError, OSError):
        doc = None
    return str((doc or {}).get("name") or text)


def _running_row(doc: dict[str, Any], seen_ids: set[str]) -> Optional[dict[str, Any]]:
    """지금 도는 차례(`running`)의 질문 줄 — 봇 대화(D587) · 공유 세션(D582)은 차례가 끝난 뒤에야 `messages` 에 적으므로,
    첫 턴을 포함한 진행 중인 차례에서 `chat_thread` 가 0건을 돌려주지 않게 현재 도는 질문만 덧붙인다. 아직 승인되지 않았을 수 있는
    `queue` 는 절대 싣지 않는다(D551)."""
    running = doc.get("running")
    if not isinstance(running, dict):
        return None
    text = running.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    rid = running.get("id")
    if isinstance(rid, str) and rid and rid in seen_ids:
        return None
    row: dict[str, Any] = {"role": "user", "text": text, "in_progress": True}
    for key in ("id", "author", "speaker"):
        if running.get(key):
            row[key] = running[key]
    stamp = running.get("at") or running.get("started_at")
    if stamp:
        row["timestamp"] = stamp
    return row


def message_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """대화 문서의 메시지 줄 — 메시지가 없는 옛 대화는 질문 · 답 쌍(`history`)을 그 줄로 읽고(그 답은 대화 상대의 것이다),
    진행 중인 차례(`running`)가 아직 `messages` 에 정산되지 않았으면 끝에 덧붙인다(`queue` 는 제외)."""
    msgs = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    rows = [m for m in msgs if isinstance(m, dict)]
    if not rows:
        speaker = str(doc.get("agent") or (f"team:{doc['structure']}" if doc.get("structure") else ""))
        for pair in doc.get("history") if isinstance(doc.get("history"), list) else []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                rows += [{"role": "user", "text": str(pair[0])}, {"role": "assistant", "text": str(pair[1]), **({"speaker": speaker} if speaker else {})}]
    seen_ids = {str(r["id"]) for r in rows if isinstance(r.get("id"), str) and r.get("id")}
    active = _running_row(doc, seen_ids)
    if active is not None:
        rows.append(active)
    return rows


def relay_sender(row: dict[str, Any]) -> Optional[str]:
    """사람이 쓰지 않은 질문 줄(D556)의 보낸 쪽 이름, 사람의 줄이면 None — `agent:del` 은 Del, `agent:<id>` 는 그 에이전트, `person` · 빈 값은 사람이다.
    콜론이 더 붙어도 둘째 조각이 보낸 쪽이다."""
    if row.get("role") != "user":
        return None
    kind, ident = (str(row.get("speaker") or "").split(":") + [""])[:2]
    return agent_name(ident) if kind == "agent" and ident else None


def _rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """대화 문서 → 번호 달린 메시지. 답한 쪽의 이름으로 적고, 중계 글은 사람의 말이 아니라고 적고 `relayed` 를 단다."""
    names: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    for row in message_rows(doc):
        speaker = str(row.get("speaker") or "")
        sender = relay_sender(row)
        if row.get("role") == "user":
            who = RELAYED.format(sender=sender) if sender else USER
        else:
            who = names.setdefault(speaker, agent_name(speaker))
        out.append({"n": len(out) + 1, "who": who, "text": str(row.get("text") or ""), **({"relayed": True} if sender else {}),
                    **({"in_progress": True} if row.get("in_progress") else {}),
                    **({"timestamp": row["timestamp"]} if row.get("timestamp") else {})})
    return out


def _pieces(row: dict[str, Any]) -> list[dict[str, Any]]:
    text = row["text"]
    if len(text) <= PAGE_CHARS:
        return [row]
    starts = range(0, len(text), PAGE_CHARS)
    return [{**row, "text": text[start:start + PAGE_CHARS], "part": n, "parts": len(starts)} for n, start in enumerate(starts, start=1)]


def page(chat_id: str, *, query: str = "", offset: int = 0, limit: int = PAGE_ROWS) -> Optional[dict[str, Any]]:
    """전문의 한 쪽 — 오래된 메시지부터, `query` 가 있으면 그 글이 든 메시지만. 없는 대화는 None. 쪽은 `PAGE_CHARS` 안이고 남은 것은 `next_offset` 으로 잇는다.
    `PAGE_CHARS` 보다 긴 메시지는 조각(`part` / `parts`)으로 나눈다 — `offset` 은 조각을 센다. 긴 메시지의 뒷부분을 읽을 다른 길이 없는 에이전트가 있다."""
    doc = sessions.load_doc(chat_id)
    if not isinstance(doc, dict) or not doc:
        return None
    rows = _rows(doc)
    needle = query.strip().casefold()
    if needle:
        rows = [row for row in rows if needle in row["text"].casefold()]
    pieces = [piece for row in rows for piece in _pieces(row)]
    picked: list[dict[str, Any]] = []
    used = 0
    for piece in pieces[offset:offset + limit]:
        if picked and used + len(piece["text"]) > PAGE_CHARS:
            break
        picked.append(piece)
        used += len(piece["text"])
    end = offset + len(picked)
    return {"chat_id": chat_id, "total": len(pieces), "offset": offset, "messages": picked, **({"next_offset": end} if end < len(pieces) else {})}
