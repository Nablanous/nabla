"""진행 조각(D533) — 어댑터가 `on_progress` 로 내는 조각 가운데 벤더마다 같은 꼴.

칸의 뜻은 `docs/contracts/progress-pieces.md` 에 있다. 여기에는 여러 어댑터가 같이 쓰는 것만 둔다 — 글 · 생각 조각,
도구 호출 하나의 끝(`result`), 편집이 바꾼 줄 수, Messages 꼴(claude 의 stream-json · grok 의 streaming-messages-json) 한 줄의 블록들.
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Callable, Optional

from backend.approval_actions import arguments_action

#: `result` 조각에 싣는 출력의 앞 줄 수 — 러너가 다시 글자 수 상한에서 자른다
RESULT_HEAD_LINES = 12
#: 생각 한 줄 발췌의 상한 — 화면 · TUI 가 접어 그리는 발췌이고, 줄 단위로 내는 어댑터(ACP · 외부 CLI)의 줄 상한이다
THINK_CHARS = 200
#: 생각 블록 하나의 글 상한(D588) — 블록 전부를 사건 하나로 싣는다. 러너는 `think` 조각을 이 길이까지 싣는다(`team_runner.THOUGHT_EVENT_CHARS`)
THOUGHT_CHARS = 8_000
#: 하위 에이전트에게 맡긴 글 · 그가 낸 답의 상한 — 그 대화를 여는 화면이 전문을 보인다(D790). 러너는 `_whole` 조각의 글을 생각과 같은 길이까지 싣는다
AGENT_CHARS = THOUGHT_CHARS
#: 도구 대상 한 줄의 상한(종전 그대로)
TARGET_CHARS = 120
#: 줄 수를 세는 비교의 상한 — 앞뒤의 같은 줄을 걷은 가운데의 (지운 쪽 줄 수 × 더한 쪽 줄 수)
LINE_DIFF_BUDGET = 40_000

LineCounter = Callable[[dict[str, Any]], Optional[tuple[int, int]]]


def say(text: Any) -> Optional[dict[str, Any]]:
    """글 블록 하나 → `say`. 줄바꿈은 그대로 두고 끝에 빈 줄을 싣는다 — 화면이 조각을 이어 붙여도 블록끼리 문단이 붙지 않는다. 빈 글은 None."""
    body = str(text or "").rstrip()
    return {"kind": "say", "text": body + "\n\n"} if body.strip() else None


def think(text: Any) -> Optional[dict[str, Any]]:
    """생각 블록 하나 → `think`. 블록 전부를 싣는다(D588) — 줄 끝 공백을 걷고 빈 줄은 하나까지만 두어 문단을 지키며, `THOUGHT_CHARS` 를
    넘으면 자르고 끝에 `…` 를 단다. 화면 · TUI 는 이 글을 한 줄로 펴 발췌만 그린다. 빈 생각은 None(생각했다는 표지는 `thought_marker`)."""
    lines = [line.rstrip() for line in str(text or "").strip().splitlines()]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not body:
        return None
    if len(body) > THOUGHT_CHARS:
        body = body[:THOUGHT_CHARS - 1].rstrip() + "…"
    return {"kind": "think", "text": body}


def thought_marker() -> dict[str, Any]:
    """글 없는 생각 — 벤더가 생각을 했다고만 알렸다(Claude 5 계열이 기본으로 생략해 보내는 빈 `thinking` · `redacted_thinking`, D588).
    Trace 는 그 시간을 `Thinking — text not provided` 로 보이고, CLI 꼴 화면은 그 CLI 처럼 접힌 `Thinking…` 한 줄을 그린다."""
    return {"kind": "think", "text": ""}


def result(call_id: Any, *, ok: Optional[bool] = None, output: Optional[str] = None, **extra: Any) -> dict[str, Any]:
    """도구 호출 하나의 끝. `ok` 가 None 이면 성공 여부를 모르고, `output` 이 None 이면 출력을 모른다 — 모르는 칸은 싣지 않는다."""
    event: dict[str, Any] = {"kind": "result"}
    if isinstance(call_id, str) and call_id:
        event["call_id"] = call_id
    if ok is not None:
        event["ok"] = bool(ok)
    if output is not None:
        lines = output.splitlines()
        event["text"] = "\n".join(lines[:RESULT_HEAD_LINES])
        event["lines"] = len(lines)
    event.update(extra)
    return event


def content_text(content: Any) -> Optional[str]:
    """도구 결과의 내용 → 글. 문자열이면 그대로, 블록 목록이면 글 블록을 줄로 잇고 글이 아닌 블록은 `[image]` 처럼 이름만 적는다. 모르는 꼴은 None."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            text = block.get("text")
            parts.append(text if block.get("type") == "text" and isinstance(text, str) else f"[{block.get('type') or 'content'}]")
    return "\n".join(parts)


def line_changes(old: str, new: str) -> Optional[tuple[int, int]]:
    """두 글의 줄 단위 차이 → (더한 줄, 지운 줄). 앞뒤의 같은 줄을 걷은 가운데만 비교하고, 그 가운데의 두 쪽 줄 수 곱이
    `LINE_DIFF_BUDGET` 을 넘으면 None(세지 않는다) — 스트림 콜백은 이벤트 루프 위에서 돌고, 같은 줄이 많은 글의 비교는 그 곱만큼 든다."""
    a, b = old.splitlines(), new.splitlines()
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    a, b = a[head:len(a) - tail], b[head:len(b) - tail]
    if not a or not b:
        return len(b), len(a)
    if len(a) * len(b) > LINE_DIFF_BUDGET:
        return None
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


def replaced(args: dict[str, Any]) -> Optional[tuple[int, int]]:
    """`old_string` → `new_string` 한 번(claude 의 Edit)."""
    old, new = args.get("old_string"), args.get("new_string")
    return line_changes(old, new) if isinstance(old, str) and isinstance(new, str) else None


def replaced_each(args: dict[str, Any]) -> Optional[tuple[int, int]]:
    """`edits` 목록의 바꾸기 합(claude 의 MultiEdit). 셀 수 없는 항목이 하나라도 있으면 None."""
    edits = args.get("edits")
    counts = [replaced(edit) if isinstance(edit, dict) else None for edit in (edits if isinstance(edits, list) else [])]
    if not counts or None in counts:
        return None
    return sum(c[0] for c in counts), sum(c[1] for c in counts)


def written(args: dict[str, Any]) -> Optional[tuple[int, int]]:
    """파일 전체를 쓰는 도구(`content`) — 모든 줄이 더한 줄이다."""
    content = args.get("content")
    return (len(content.splitlines()), 0) if isinstance(content, str) else None


def tool_call(name: str, args: dict[str, Any], *, call_id: Any, source: str, target_keys: tuple[str, ...],
              write_tools: frozenset[str], counters: dict[str, LineCounter]) -> dict[str, Any]:
    """도구 호출 하나 → `tool`/`write` 조각. 감사 칸(`detail` · `action` · `audit_actions`)은 **이 호출의 것 하나만** 싣는다 —
    한 줄에 호출이 여럿이면 조각도 여럿이고, 러너는 조각마다 감사 한 줄을 쓴다(같은 줄의 호출을 두 번 세지 않는다)."""
    target = next((str(args[k]) for k in target_keys if args.get(k)), "")
    action = {**arguments_action(args), "source": source, "tool": name}
    event: dict[str, Any] = {"kind": "write" if name.lower() in write_tools else "tool", "tool": name,
                             "target": target[:TARGET_CHARS]}
    if isinstance(call_id, str) and call_id:
        event["call_id"] = call_id
    desc = args.get("description")
    if isinstance(desc, str) and desc.strip():
        event["desc"] = " ".join(desc.split())
    kind = args.get("subagent_type")
    if isinstance(kind, str) and kind.strip():
        event["agent"] = " ".join(kind.split())         # 이 호출이 띄우는 하위 에이전트의 이름(D765)
    asked = args.get("prompt")
    if ("agent" in event or name.lower() in ("task", "agent")) and isinstance(asked, str) and asked.strip():
        event["task"] = asked.strip()[:AGENT_CHARS]     # 맡긴 글의 전문(D790)
    counter = counters.get(name.lower())
    changes = counter(args) if counter is not None else None
    if changes is not None:
        event["added"], event["removed"] = changes
    return {**event, "detail": args, "action": action, "audit_actions": [{"action": action, "detail": args}]}


def _agent_answer(done: Any) -> Optional[str]:
    """도구 결과 줄에 따라오는 결과 칸 → 하위 에이전트가 낸 답의 전문. 뒤에서 돌기 시작했을 뿐이면(`async_launched`) '' 이고, 하위 에이전트의 것이 아니면 None."""
    if not isinstance(done, dict) or not isinstance(done.get("agentId"), str):
        return None
    return "" if done.get("status") == "async_launched" else content_text(done.get("content"))


def messages_events(obj: dict[str, Any], *, source: str, target_keys: tuple[str, ...], write_tools: frozenset[str],
                    counters: dict[str, LineCounter]) -> list[dict[str, Any]]:
    """Messages 꼴 한 줄 → 조각들. `assistant` 줄은 블록 순서대로 전부(생각 · 글 · 도구 호출), `user` 줄은 `tool_result` 마다 `result` 하나.

    종전엔 한 줄에서 "의미가 큰 것 하나" 만 냈다 — 병렬 도구 호출과 도구 앞의 글이 버려졌다(D533)."""
    message = obj.get("message")
    blocks = message.get("content") if isinstance(message, dict) else None
    if not isinstance(blocks, list):
        return []
    events: list[dict[str, Any]] = []
    if obj.get("type") == "assistant":
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "thinking":
                # 글이 빈 생각(서명뿐)도 버리지 않는다 — 생각에 든 시간이 말 없는 모델 시간으로 사라지지 않게(D588)
                event = think(block.get("thinking")) or thought_marker()
            elif kind == "redacted_thinking":
                event = thought_marker()
            elif kind == "text":
                event = say(block.get("text"))
            elif kind == "tool_use":
                args = block.get("input") if isinstance(block.get("input"), dict) else {}
                event = tool_call(str(block.get("name") or "?"), args, call_id=block.get("id"), source=source,
                                  target_keys=target_keys, write_tools=write_tools, counters=counters)
            else:
                event = None
            if event is not None:
                events.append(event)
    elif obj.get("type") == "user":
        answer = _agent_answer(obj.get("tool_use_result", obj.get("toolUseResult")))     # 흐름은 앞의 이름, 세션 기록은 뒤의 이름이다
        for block in blocks:
            if not isinstance(block, dict) or block.get("type") != "tool_result" or answer == "":
                continue                                # 뒤에서 도는 하위 에이전트는 아직 끝나지 않았다 — 끝은 `task_notification` 이 알린다
            event = result(block.get("tool_use_id"), ok=not block.get("is_error"), output=answer or content_text(block.get("content")))
            events.append({**event, "text": answer.strip()[:AGENT_CHARS], "_whole": True} if answer else event)
    return events
