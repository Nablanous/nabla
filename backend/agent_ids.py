"""코어 이름표 — 설계 어시스턴트 몫으로 비워 둔 에이전트 id, 어시스턴트 꼬리표, 옛 이름 표, 표시 이름 풀기.

코어(위임 `tasks` · 넘겨주기 `agent_handoffs` · 과제판 `task_board` · 초안 검증 `team_drafts` · Routine 짓기 ·
에이전트 id 고르기 `agent_specs`)가 "이 id 는 설계 어시스턴트의 것인가" 를 물을 때 Del 모듈 대신 이 표를 읽는다.
Del(`platform_agents`)도 같은 표를 여기서 다시 가져다 쓴다 — 한 벌이라 두 쪽이 갈라지지 않는다.
표준 라이브러리만 쓰고 다른 backend 모듈을 import 하지 않는다.

봇 화자 이름의 예약(`bot_identity.RESERVED` — `you` · `owner` · `system` 포함)은 표시 이름의 규칙이라 뜻이 달라 여기에 합치지 않는다.
"""
from __future__ import annotations

import html
import re
from typing import Any

#: 로스터 · 위임 · 넘겨주기가 언제나 비워 두는 실행체 id — 설계 어시스턴트의 지금 이름(`del`) · 옛 이름(`nabla`) · 옛 dsh 하네스(`delp`)
RESERVED = frozenset({"nabla", "del", "delp"})
#: 설계 어시스턴트를 가리키는 이름 — 지금 이름과 옛 이름. run · 세션의 `platform_agent` 꼬리표와 넘겨주기에서 거절하는 대상이 이 둘이다
ASSISTANT_TAGS = frozenset({"del", "nabla"})
#: 옛 설계 어시스턴트 이름 → 지금 이름. 옛 채팅 세션 · CLI 설정 · 요청이 들고 있다(D136).
LEGACY_NAMES = {"nabla": "del"}


def is_reserved(agent_id: Any) -> bool:
    """설계 어시스턴트 몫의 이름(지금 이름 · 옛 이름 · 옛 dsh 하네스)인가 — 위임(`backend/tasks.py`)이 언제나 거절하는 실행체다."""
    return isinstance(agent_id, str) and agent_id in RESERVED


def display_name(value: Any) -> Any:
    """모델이 HTML로 이스케이프한 표시 이름만 풀어 준다. id·본문·프롬프트는 손대지 않는다."""
    if not isinstance(value, str):
        return value
    return re.sub(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);",
                  lambda match: html.unescape(match.group()), value)
