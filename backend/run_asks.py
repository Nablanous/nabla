"""도는 run 의 열린 질문(TB4, D617) - 사람 노드(D108)와 엣지 승인 게이트(D109)가 사람을 기다리며 낸 질문 하나씩.

Inbox 의 `Agents waiting for you` 가 이것을 읽는다(`GET /api/runs/active` 의 run 행마다 `asks`). 질문의 글은 러너의
`approval_required` 사건이 들고(질문마다 `ask_id`, D575), 지금 기다리는 중인지는 러너의 `node_states` 가, 이미 답을 받았는지는
`TeamRunner.human_question` 이 정한다 - 이 모듈은 셋을 맞대어 읽기만 한다(쓰기 0, 새 사건 0).
답은 기존 승인 라우트(`POST /api/runs/{run_id}/nodes/{node}/approve` · `reject`, 본문에 그 `ask_id`)가 받고, 러너가 그 답을 노드의
출력으로 하류에 넘기며 run 이 이어진다. 권한 요청(`awaiting_permission`)은 여기 없다 - 승인 대기열(`GET /api/approvals`)이 정본이다.

응답에는 인계 전문의 경로(`context_path`)를 싣지 않는다 - 전문은 run 의 게이트 라우트(`GET /api/runs/{id}/gates/{node}/{iteration}`)가 준다.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Optional

from backend.textcut import cut_at_token

QUESTION_CHARS = 1000      # 질문 한 줄의 상한 - 노드 프롬프트는 사람이 쓴 글이라 대개 짧다
HANDOFF_CHARS = 1200       # 인계 미리보기의 상한 - 러너는 앞 2,000자(`context_preview`)를 싣는다. 카드에는 그 앞부분만 선다
ISSUE_CHARS = 300          # 에스컬레이션 미해결 항목 한 줄의 상한
ISSUES_MAX = 12            # 에스컬레이션 미해결 항목의 상한
ASKS_MAX = 20              # run 하나의 열린 질문 상한 - 노드가 많은 병렬 run 에서도 응답이 커지지 않게


def _role_of(nodes: Mapping[str, Any], nid: str) -> Optional[str]:
    node = nodes.get(nid)
    role = node.get("role") if isinstance(node, dict) else None
    title = role.get("title") if isinstance(role, dict) else None
    if not isinstance(title, str):
        return None
    return title.strip()[:120] or None


def _iteration(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _escalation_view(raw: Mapping[str, Any], *, nid: str, edge: Optional[str]) -> dict[str, Any]:
    """에스컬레이션 사건의 요약 칸을 화면용으로 정리한다 — 경로 없이 길이만 잘라 담는다."""
    raw_verdict = raw.get("last_verdict")
    verdict = str(raw_verdict).strip()[:120] if raw_verdict is not None and str(raw_verdict).strip() else None
    eval_raw = raw.get("last_evaluation") if isinstance(raw.get("last_evaluation"), str) else ""
    eval_text, _ = cut_at_token(eval_raw.strip(), QUESTION_CHARS)
    issues: list[str] = []
    for item in raw.get("unresolved_issues") if isinstance(raw.get("unresolved_issues"), list) else []:
        if isinstance(item, str) and item.strip():
            trimmed, _ = cut_at_token(item.strip(), ISSUE_CHARS)
            issues.append(trimmed)
            if len(issues) >= ISSUES_MAX:
                break
    return {
        "edge": edge,
        "checker": str(raw.get("checker") or nid),
        "target": str(raw.get("target") or ""),
        "attempts": _iteration(raw.get("attempts")),
        "consecutive_failures": _iteration(raw.get("consecutive_failures")),
        "threshold": _iteration(raw.get("threshold")),
        "last_verdict": verdict,
        "last_evaluation": eval_text,
        "unresolved_issues": issues,
    }


def open_asks(node_states: Mapping[str, Any], events: Iterable[Mapping[str, Any]], *,
              question: Optional[Callable[[str], Optional[Mapping[str, Any]]]] = None,
              nodes: Optional[Mapping[str, Any]] = None) -> list[dict[str, Any]]:
    """지금 사람의 답을 기다리는 질문들 - 노드마다 하나(그 노드의 가장 최근 `approval_required`).

    `node_states` 는 러너의 노드 상태(`state: waiting` · `reason: awaiting_input` 만 센다), `events` 는 run 핸들의 사건 목록(덧붙이기만 하는 목록 -
    뒤에서부터 읽어 기다리는 노드의 질문을 다 찾으면 멈춘다), `question` 은 `TeamRunner.human_question`(그 노드의 지금 질문 id 와 결정 - 이미
    결정된 질문은 깨어나기 전이라도 빼고, 사건의 id 가 지금 질문과 다르면 아직 사건이 닿지 않은 것이라 뺀다), `nodes` 는 노드 id → 그래프 노드(역할 이름).
    """
    waiting = [nid for nid, st in node_states.items()
               if isinstance(nid, str) and isinstance(st, dict) and st.get("state") == "waiting" and st.get("reason") == "awaiting_input"]
    if not waiting:
        return []
    wanted = set(waiting)
    latest: dict[str, Mapping[str, Any]] = {}
    seq = events if isinstance(events, list) else list(events)
    for ev in reversed(seq):
        if not isinstance(ev, Mapping) or ev.get("event") != "approval_required":
            continue
        nid = ev.get("node")
        if nid in wanted and nid not in latest:
            latest[nid] = ev
            if len(latest) == len(wanted):
                break
    out: list[dict[str, Any]] = []
    for nid in waiting:
        ev = latest.get(nid)
        ask_id = ev.get("ask_id") if ev is not None else None
        if not isinstance(ask_id, str) or not ask_id:
            continue
        now = question(nid) if question is not None else None
        if now is not None and (now.get("ask_id") != ask_id or now.get("decided") is not None):
            continue
        prompt = ev.get("prompt") if isinstance(ev.get("prompt"), str) else ""
        text, _ = cut_at_token(prompt.strip(), QUESTION_CHARS)
        preview = ev.get("context_preview") if isinstance(ev.get("context_preview"), str) else ""
        handoff, cut = cut_at_token(preview, HANDOFF_CHARS)
        chars = ev.get("context_chars")
        chars = chars if isinstance(chars, int) and not isinstance(chars, bool) and chars >= 0 else len(preview)
        edge = ev.get("edge") if isinstance(ev.get("edge"), str) and ev.get("edge") else None
        raw_esc = ev.get("escalation") if ev.get("kind") == "escalation" and isinstance(ev.get("escalation"), Mapping) else None
        kind = "escalation" if raw_esc is not None else ("review" if edge else "question")
        row: dict[str, Any] = {
            "node": nid, "ask_id": ask_id, "iteration": _iteration(ev.get("iteration")),
            # 엣지 게이트는 인계를 검토하는 일, 사람 노드는 사람의 답(입력)을 청하는 일, 에스컬레이션은 반복 실패 개입이다 - 모두 같은 승인 라우트가 받는다
            "kind": kind, "edge": edge,
            "role": _role_of(nodes or {}, nid), "question": text,
            "handoff": handoff, "handoff_chars": chars, "handoff_truncated": cut or chars > len(handoff),
        }
        if raw_esc is not None:
            row["escalation"] = _escalation_view(raw_esc, nid=nid, edge=edge)
        out.append(row)
        if len(out) >= ASKS_MAX:
            break
    return out
