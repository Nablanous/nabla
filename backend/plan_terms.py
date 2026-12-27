"""벤더가 요금제에 건 쓰임의 조건(D863) — 돈이 아니라 그 계정이 지킬 약속이다. 어기면 막히는 것은 사람의 계정이라 Nabla 가 스스로 어기지 않는다.

Kimi Code 의 요금제는 사람이 직접 쓰는 일에만 쓸 수 있다. 사람 없이 도는 자동화(스크립트 일괄 실행 따위)에 쓰면 함께 도는 요청 수를 줄이고 심하면 계정을 멈춘다고 적는다(`SOURCE`).
그래서 Routine 은 이 요금제로 돌지 않고, 스웜은 사람이 고를 때만 부른다. Kimi 의 API 키는 이 약속 밖이고 모델 행이 다르다(`interface: api`).
"""
from __future__ import annotations

from typing import Any, Optional

SOURCE = "https://www.kimi.com/code/docs/en/kimi-code/community-guidelines.html"
CHECKED_ON = "2026-12-25"
#: 사용량 프로바이더 id → 사람이 아는 이름
INTERACTIVE_ONLY = {"kimi": "Kimi Code"}


def interactive_only(doc: Any) -> Optional[str]:
    """이 에이전트가 사람이 직접 쓰는 것만 허락하는 요금제로 돌면 그 까닭(영어), 아니면 None."""
    from backend.accounts import store

    name = INTERACTIVE_ONLY.get(store.vendor_of(doc) or "") if isinstance(doc, dict) else None
    return f"{name}'s plan is for interactive use only" if name else None


def hold_unattended(struct: dict[str, Any]) -> Optional[str]:
    """사람 없이 돌 팀에 그런 요금제로 도는 구성원이 있으면 그 까닭, 없으면 None. 막힌 때에 갈아탈 후보(폴백)는 빼고 간다."""
    from backend import roster

    def why(agent_id: Any, ref: Any) -> Optional[str]:
        doc = roster.get_agent(agent_id) if isinstance(agent_id, str) and agent_id else None
        return interactive_only(doc or {"runtime": "cli", "engine": {"model_id": (ref or {}).get("id")}})

    for node in [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]:
        if found := why(node.get("agent_ref"), node.get("model")):
            return f"member '{(node.get('role') or {}).get('title') or node.get('id')}' can't join: {found}"
        if spare := node.get("fallback_models"):
            node["fallback_models"] = [fb for fb in spare if not (isinstance(fb, dict) and fb.get("id") and why(None, fb))]
    return None
