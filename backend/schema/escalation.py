"""검증기와 실행기가 함께 읽는 조건 재시도 루프의 사람 개입 정책."""
from __future__ import annotations

from typing import Any

DEFAULT_ESCALATION_THRESHOLD = 3


def escalation_threshold(edge: dict[str, Any]) -> int | None:
    """정책이 켜져 있으면 연속 실패 임계값, 꺼짐(기본)이면 None."""
    esc = edge.get("escalation")
    if not isinstance(esc, dict) or esc.get("enabled") is not True:
        return None
    raw = esc.get("max_consecutive_failures", DEFAULT_ESCALATION_THRESHOLD)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return DEFAULT_ESCALATION_THRESHOLD
    return raw
