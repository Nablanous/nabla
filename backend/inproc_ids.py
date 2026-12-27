"""프로세스 안 MCP 가상 서버의 코어 규약 - 가상 id 의 꼴과 세션 표지.

노드 `mcp` 목록에는 등록된 서버 id 말고 가상 id `platform:<이름>:<chat_id>` 가 실릴 수 있다. 이 id 는 서브프로세스가 아니라
같은 프로세스 안의 세션(설계 어시스턴트의 도구 세션)을 가리킨다. 이름은 설계 어시스턴트의 꼬리표(`agent_ids.ASSISTANT_TAGS`)만
받고, 옛 이름(`agent_ids.LEGACY_NAMES`, D136 전의 `nabla`)은 지금 이름으로 읽어 돌려준다. chat_id 가 id 안에 있는 까닭은
저장 도구가 어느 대화의 승인에 묶이는지를 서버가 정하기 위해서다(노드 스펙은 서버가 만들고 모델은 볼 수 없다).

매 호출 경로의 코어 판정이 이 모듈만 부른다 - 툴 라운드 상한(`toolbelt.tool_rounds`), 러너의 설계 턴 판정
(`TeamRunner._query_tails` · `_fallback_prompt`), claude CLI 의 플랫폼 턴 판정과 plan 모드 허락 규칙. 그래서 설계 어시스턴트
모듈이 없어도 이 판정들은 import 로 넘어지지 않는다. 이 모듈은 `backend/mcp` 밖에 산다 - 공개판으로 내보낼 코어(러너 · 어댑터)가
내보내기에서 빠지는 `backend/mcp` 에 기대지 않게 하려는 것이다. MCP 쪽 자리 `backend/mcp/inproc.py` 는 이 이름들을 다시 내보낸다.

`InprocSession` 은 프로세스 안 세션의 표지 기반 클래스다. 설계 어시스턴트의 도구 세션(`PlatformToolSession`)이 이것을 상속한다.
이 표지는 도구 출처 `platform` 을 가르는 신호가 되고, 승인 정책은 그 출처를 면제한다(HTTP 로는 낼 수 없는 출처다). 그러니
`mcp/client.connect` 가 가상 id 로 여는 세션 말고는 이 클래스를 상속하지 않는다.

표준 라이브러리와 `backend.agent_ids` 만 import 한다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from backend import agent_ids

SERVER_ID = "platform"          # 툴의 정규화 이름 접두 - `platform__save_team`
_VIRTUAL_PREFIX = "platform:"
_CHAT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
# 노드 `mcp` 항목의 스키마 상한(`structure.schema.json`)과 같이 움직인다 - 넘으면 도구를 안 붙인다.
VIRTUAL_ID_MAX = 64
#: 채팅 엔진(D648 · D650)의 설계 대화 id 머리 - 엔진 스레드 하나에서 설계하는 Del 의 대화 id 는 `engine:<스레드 id>` 다. 이 id 는 가상 id 에 싣지 않는다
#: (엔진의 Del 은 가상 서버가 아니라 Nabla 의 HTTP 길로 도구를 부른다, D652). 스레드 id 에 점을 받지 않는 까닭은 설계 상태 · 초안의 파일 이름
#: (`<스레드>.json` · `<스레드>.draft.json`)이 서로 겹치지 않게 하려는 것이다
ENGINE_CHAT_PREFIX = "engine:"
_ENGINE_THREAD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")


def canonical(name: Any) -> Optional[str]:
    """가상 id 가 받는 이름이면 지금 이름(옛 `nabla` 는 `del`), 아니면 None."""
    if not isinstance(name, str) or name not in agent_ids.ASSISTANT_TAGS:
        return None
    return agent_ids.LEGACY_NAMES.get(name, name)


def valid_chat_id(chat_id: Any) -> bool:
    """가상 id 에 실을 수 있는 대화 id 인가."""
    return isinstance(chat_id, str) and _CHAT_RE.fullmatch(chat_id) is not None


def engine_thread(chat_id: Any) -> Optional[str]:
    """`engine:<스레드>` 꼴의 설계 대화 id 면 그 스레드 id, 아니면 None."""
    if not isinstance(chat_id, str) or not chat_id.startswith(ENGINE_CHAT_PREFIX):
        return None
    thread = chat_id[len(ENGINE_CHAT_PREFIX):]
    return thread if _ENGINE_THREAD_RE.fullmatch(thread) else None


def engine_chat_id(thread: Any) -> Optional[str]:
    """엔진 스레드 id → 그 스레드의 설계 대화 id(`engine:<스레드>`). 받을 수 없는 스레드 id 면 None."""
    if not isinstance(thread, str) or not _ENGINE_THREAD_RE.fullmatch(thread):
        return None
    return ENGINE_CHAT_PREFIX + thread


def valid_design_chat_id(chat_id: Any) -> bool:
    """설계 대화 id 인가 - Chat 의 대화 id(`valid_chat_id`) 또는 엔진 스레드의 `engine:<스레드>`(D650)."""
    return valid_chat_id(chat_id) or engine_thread(chat_id) is not None


def virtual_id(platform: str, chat_id: str) -> Optional[str]:
    """`platform:del:<chat_id>` - 노드 `mcp` 목록에 실리는 가상 서버 id. 못 만들면 None."""
    platform = canonical(platform)
    if platform is None or not valid_chat_id(chat_id):
        return None
    value = f"{_VIRTUAL_PREFIX}{platform}:{chat_id}"
    return value if len(value) <= VIRTUAL_ID_MAX else None


def parse_virtual_id(value: Any) -> Optional[tuple[str, str]]:
    """가상 id → (platform, chat_id). 아니면 None."""
    if not isinstance(value, str) or not value.startswith(_VIRTUAL_PREFIX):
        return None
    rest = value[len(_VIRTUAL_PREFIX):]
    platform, _, chat_id = rest.partition(":")
    platform = canonical(platform)
    if platform is None or not _CHAT_RE.fullmatch(chat_id or ""):
        return None
    return platform, chat_id


def is_virtual(value: Any) -> bool:
    return parse_virtual_id(value) is not None


class InprocSession:
    """프로세스 안에서 `backend.mcp.client.MCPSession` 계약(list_tools · call_tool · close · server_id)을 지키는 세션의 표지.

    구현은 하위 클래스가 가진다. 코어는 `isinstance(session, InprocSession)` 로 "서브프로세스 · HTTP 가 아니라 이 프로세스 안의
    세션인가" 만 묻는다."""
