"""연결 능력 등록표 — 연결(`tasks` 의 연결 문서)의 `can` 키 이름 · 새 연결의 기본값 · 켤 수 있는 연결 종류 · 독점 능력과 그 판정(`capability_on`).

서버의 연결 검증(`tasks.normalize_connection`) · 연결 열쇠의 라우트 문(`connection_keys`) · 채팅 엔진 연결(`chat_engine`) · 기억 · 터미널 · 메일의 능력 검사가
이 표를 읽는다. MCP 도구 묶음(`backend/mcp/groups.py` 의 `ToolGroup` · `register` · `enabled_tools`)은 MCP 처리 코드라 공개판에 싣지 않지만(2026-11-14 결정),
이 표는 MCP 를 부르지 않는 순수 자료라 코어다(D663) - 그래서 MCP 가 없는 설치(공개판)에서도 연결 · 연결 열쇠 · 채팅 엔진 연결이 선다. `backend/mcp/groups.py`
는 이 모듈의 이름을 그대로 다시 내보낸다(같은 객체다 - 표를 바꿔 끼우는 시험은 이 모듈을 바꾼다).

글은 `backend/mcp/groups.py` 에서 옮긴 그대로다(뜻은 바뀌지 않았다). 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

#: 능력 이름 → 새 연결의 기본값(그 능력을 켤 수 있는 종류의 연결에서 — `CAPABILITY_KINDS`). 서버의 `can` 검증 · 기본값이 이 표만
#: 읽는다(선언 순서가 `tools/list` 의 순서다).
CAPABILITIES: dict[str, bool] = {
    "delegate": True,       # Task 도구 여섯 — `backend/mcp/task_server.py` 가 묶음을 붙인다
    "report": True,         # Personal agent 의 보고 도구 셋(hub08) — `personal` 연결에서만 켜진다
    # 기억 도구(D175) — `backend/memory/mcp_tools.py` 가 묶음을 붙인다. 기본 켜짐으로 두어 모든 연결 에이전트가
    # 개인 지식베이스를 자동으로 읽고 기록할 수 있게 하며, 조직 · Workspace 기억은 별도 격리 · ON/OFF 로 보호한다.
    # 쓰기는 읽기와 함께만(`tasks.normalize_connection`). 원하면 연결마다 끌 수 있다(`--memory none|read`).
    "memory_read": True,    # memory_search · memory_read
    "memory_write": True,   # memory_write · memory_forget
    "hermes_import": False, # 로컬 소유자가 명시적으로 켠 가져오기 도구
    "library": False,       # 공개 Skills·Evals의 읽기만. 사용자가 명시적으로 켠다.
    "orchestrate": False,   # 에이전트 프로필 · 라우트 추천 · 오케스트레이션 가이드 읽기(OR5) — local 연결에서만 명시적으로 켠다.
    "team_drafts": False,   # 연결 초안 팀 짓기 · 검증 · 읽기(orchestration PRD §13, AM1) — local · personal 연결에서 사람이 켠다(personal 은 D472).
    # 연구 연결(D420) — `research-scan` 팀 하나를 읽기 전용으로 시작하고 자기가 시작한 Task 를 읽는다. 독점 능력(`EXCLUSIVE`)이다.
    "research_scan": False,
    # 터미널(D491) — 이 PC 에 셸을 열고 키를 치고 화면을 읽고 닫는다. 코드를 실행하는 문이라 **기본 꺼짐**이고 local 연결에서 사람이 명시적으로 켠다(Settings ›
    # Connection keys 또는 `PUT /api/connections/<id>`). 켜도 자기 연결이 연 터미널만 다룬다(`terminal/api.py` 의 소유 검사). 다른 능력의 기본값을 바꾸지 않는다.
    # (D595) 원격 봇(personal 연결)도 켠다 - 켜기는 브라우저 세션만이고 구역(`tenant`)이 있는 연결(공개 게이트웨이)은 못 켠다. 켠 뒤에는 local 연결처럼 터미널에 무엇이든
    # 제출한다(D595 개정 8, 주인 결정). 웹 칸에서 사람에게 먼저 물을 동작은 `backend/bot_guard.py` 가 가린다
    "terminal": False,
    # 웹 칸(D554) — 사람이 화면에서 보는 칸을 에이전트가 열고 읽고 누르고 친다. 로그인된 사이트를 사람처럼 쓸 수 있는 문이라 **기본 꺼짐**이고 local 연결에서 사람이 켠다. 자기가 연 칸만 다룬다
    "browser": False,
    # MCP Events 의 깨우기 구독(D499 · OQ-W29) — `events/*` 메서드와 그 연결 열쇠의 구독 라우트가 요구한다. 도구 묶음이 없는 능력이다(`tools/list` 에 더하는
    # 것이 없다). personal 연결만, 기본 꺼짐, 사람이 브라우저 세션에서 켠다. 읽기 전용 연결(dot)도 켤 수 있다 — 구독은 배달 등록이지 데이터의 쓰기가 아니다
    "events": False,
    # 앱 연결 요청(Apps — agent-apps-gallery PRD §5.1) — `backend/mcp/app_request_tools.py` 가 `request_app_connect` 하나를 붙인다. personal 연결만, 기본 꺼짐.
    # 요청은 대기 기록 하나일 뿐이고 앱은 사람이 브라우저 세션으로 승인 · 로그인해야 켜진다
    "apps_request": False,
    # 봇 대화(D587) — `backend/mcp/chat_tools.py` 가 도구 여섯(chat_agents · chat_start · chat_send · chat_get · chat_list · chat_stop)을 붙인다. 이 PC 의 에이전트와
    # Chat 대화를 열고 이어 시키는 문이라 **기본 꺼짐**이고 local · personal 연결에서 사람이 브라우저 세션으로 켠다(`tasks.SESSION_ONLY_CAPABILITIES`). 개인 비서는 먼저 제 대화에서
    # 사람에게 묻고(D763) 그 밖의 연결의 지시는 사람의 승인 뒤에만 돈다(D551). 터미널 · 웹 칸 · PTY 치기는 없다 — 메시지 기반의 조작이다
    "chat_operate": False,
    # Nabla network(D592) — `backend/mcp/message_tools.py` 가 도구 넷(list_team · send_message · check_inbox · message_status)을 붙인다. 다른 에이전트의 세션 하나에 메시지를
    # 보내고 자기 메일함을 읽는 문이라 **기본 꺼짐**이고 local · personal 연결에서 사람이 브라우저 세션으로 켠다(`tasks.SESSION_ONLY_CAPABILITIES`). 메일은 스스로 차례를
    # 시작하지 않고(D551) 다른 연결과는 사람이 짝(`allow.message_peers`)을 켤 때만 오간다
    "messages": False,
    # dev loop(D629) — `backend/mcp/project_tools.py` 가 도구 넷(project_list · project_get · project_add · worktree_create)을 붙인다. 이 PC 의 프로젝트 등록부를 읽고
    # 폴더 · 저장소를 프로젝트로 더하고(클론은 바깥 네트워크에 닿는다) 그 프로젝트에 새 브랜치의 worktree 를 만드는 문이라 **기본 꺼짐**이고 local · personal 연결에서 사람이
    # 브라우저 세션으로 켠다(`tasks.SESSION_ONLY_CAPABILITIES`). GitHub 저장소 만들기 · 준비 명령 · worktree 뿌리 설정은 연결에게 없다(사람의 브라우저 세션만 - `projects_api`)
    "dev_loop": False,
    # 채팅 엔진(D648 · D649) — 엔진이 그 연결의 열쇠로 부르는 제어 평면(`backend/chat_engine_api.py` 의 `/api/connections/{conn_id}/engine/*` - 특화 에이전트 목록 ·
    # 오버레이 · 비용 문 · 기억 · 스킬 · Inbox). 도구 묶음이 없는 능력이다(엔진이 자기 MCP 도구에서 부른다). 엔진은 이 PC 의 프로세스라 local 연결만 켜고 **기본 꺼짐**이며,
    # `nabla engine setup` 이 연결 `chat-engine` 에 이 능력 하나만 켠다. 라우트는 루프백 · 그 연결의 열쇠만 받는다
    "chat_engine": False,
    # Routine 만들기 · 고치기 · 읽기 — `backend/mcp/routine_tools.py` 가 도구 넷(list_routines · get_routine · create_routine · update_routine)을 붙인다.
    # 만든 Routine 은 `registry/automations/*.json` 에 꺼진 채(`enabled: false`) 저장되어 Routines 탭에 곧바로 뜬다. 켜기 · 삭제는 사람의 문(`require_human`)이다
    "routines": False,
    # 구조화된 에이전트 인계 꾸러미(get_handoff_pack · submit_handoff · respond_handoff) — `backend/mcp/handoff_tools.py` 가 도구 셋을 붙인다.
    # 같은 구역(tenant) 안에서 목표 · 완료 · 남은 일 · 결과 링크 · 제약을 주고받으며 자동 실행이나 외부 푸시는 하지 않는다. 기본 꺼짐이고 사람이 명시적으로 켠다
    "handoffs": False,
    # 에이전트 목록 · 등록 · 팀 만들기 · 일 맡기기(D754 · D926) — `backend/mcp/agent_tools.py` 가 도구 여섯(workspace_overview · agents_list · agent_create · team_create · agent_invoke · pc_pair)을 붙인다. 같은 사람(그 사람의 연결과
    # 자리, D753)의 에이전트를 보고, 그 사람 아래에 새 자리 · 개인 에이전트 · 동적 팀을 등록하고, 메일함으로 일을 맡긴다(스스로 돌지 않는다 - D551). 새 신원을 만드는 문이라
    # **기본 꺼짐**이고 구역이 있는 personal 연결에서 사람이 브라우저 세션(또는 이 호스트의 CLI)으로 켠다(`tasks.SESSION_ONLY_CAPABILITIES`). 등록한 에이전트는 이 능력을 받지 않는다
    "agents": False,
    # 코딩 스레드(D761) — `backend/mcp/thread_tools.py` 가 도구 열둘(thread_agents · thread_list · thread_get · thread_start · thread_send · thread_archive · thread_stop 과,
    # 프로젝트를 맡는(D813) project_manage · project_status · project_report, 혼자 쓰는 조직의 project_todos · project_todo_add(D895))를 붙인다. 주인이 Chat 에서 쓰는 코딩 에이전트의 스레드를 보고, 열고, 메시지를 보내는 문이라 **기본 꺼짐**이고 local · personal 연결에서 사람이 브라우저 세션으로 켠다
    # (`tasks.SESSION_ONLY_CAPABILITIES`). 켜면 그 연결에 허락한 폴더의 스레드를 읽는다 — 새 스레드와 남의 스레드에 보내는 첫 메시지는 비서가 먼저 사람에게 묻는다(`backend/assistant_threads.py`, D763)
    "threads": False,
}

#: 능력 → 그것을 켤 수 있는 연결 종류(`tasks.KINDS` 의 이름). 선언하지 않은 능력은 어느 종류든 켠다. 종류 밖의 연결은 기본이 꺼짐이고
#: 켜려 하면 서버가 400 으로 거절한다 — Personal agent 는 보고만 하고 위임하지 못하며, 위임하는 연결은 보고하지 못한다.
#: `team_drafts` 는 personal 연결도 켠다(D472) — 사람이 켠 연결만 팀 초안을 짓고, 실행(`request_team_run`)은 비서가 제 대화에서 사람의 허락을 받은 뒤에 시작된다(D763).
CAPABILITY_KINDS: dict[str, tuple[str, ...]] = {
    "delegate": ("local", "service"),
    "report": ("personal",),
    "hermes_import": ("local",),
    "orchestrate": ("local",),
    "team_drafts": ("local", "personal"),
    "research_scan": ("local",),
    "terminal": ("local", "personal"),
    "browser": ("local", "personal"),
    "events": ("personal",),
    "apps_request": ("personal",),
    "chat_operate": ("local", "personal"),
    "messages": ("local", "personal"),
    "dev_loop": ("local", "personal"),
    "chat_engine": ("local",),
    "routines": ("local", "personal"),
    "handoffs": ("local", "personal"),
    "agents": ("personal",),
    "threads": ("local", "personal"),
}

#: 옛 이름으로 저장된 연결이 켠 능력 - 새 이름의 능력으로 읽는다(`team_compat`, D501). 손으로 고치거나 옛 판이 쓴 `can.squad_drafts: true` 도 켠 것으로 본다
LEGACY_CAPABILITY_NAMES: dict[str, str] = {"team_drafts": "squad_drafts"}

#: 독점 능력 — 그 능력을 켤 수 있는 종류의 연결에서 켜져 있으면 다른 능력은 하나도 쓰이지 않는다(`capability_on` 이 거짓을 낸다). 저장 검증
#: (`tasks.normalize_connection`)은 저장을 지날 때만 걸리므로, 손으로 고친 파일에서 다른 능력이 같이 참이어도 넓어지지 않게 하는 장치다(D420).
EXCLUSIVE: tuple[str, ...] = ("research_scan",)


def _check_declared() -> None:
    for name, default in CAPABILITIES.items():
        if not _NAME.fullmatch(name) or not isinstance(default, bool):
            raise ValueError(f"capability {name!r} must be a lowercase name with a true or false default")
    for name, kinds in CAPABILITY_KINDS.items():
        if name not in CAPABILITIES or not isinstance(kinds, tuple) or not kinds \
                or not all(isinstance(k, str) and _KIND.fullmatch(k) for k in kinds):
            raise ValueError(f"CAPABILITY_KINDS {name!r} must name a declared capability and lowercase connection kinds")
    for name in EXCLUSIVE:
        if name not in CAPABILITY_KINDS:
            raise ValueError(f"EXCLUSIVE {name!r} must be a declared capability with declared connection kinds")


_check_declared()                                   # 잘못 적은 선언이 조용히 서버 검증을 바꾸지 않게 — import 때 멈춘다


def capability_defaults(kind: str = "local") -> dict[str, bool]:
    """선언된 능력 → 새 `kind` 연결의 기본값(그 종류가 켤 수 없는 능력은 꺼짐). 서버의 `can` 검증이 이것으로 키를 받고 빈 칸을 채운다.
    연결의 종류를 모르는 호출(Nabla 가 안 닿는 다리)은 기본 종류(`local`)로 본다."""
    return {name: default and (name not in CAPABILITY_KINDS or kind in CAPABILITY_KINDS[name]) for name, default in CAPABILITIES.items()}


def capability_kinds() -> dict[str, Optional[tuple[str, ...]]]:
    """선언된 능력 → 그것을 켤 수 있는 연결 종류(None 이면 어느 종류든). 서버의 `can` 검증이 종류 밖의 켬을 거절하는 근거다."""
    return {name: CAPABILITY_KINDS.get(name) for name in CAPABILITIES}


def capability_on(can: Any, kind: Any, capability: str) -> bool:
    """연결(`can` · 종류)이 그 능력을 쓸 수 있는가 — `can` 의 키가 참이고 그 연결 종류가 켤 수 있는 종류(`CAPABILITY_KINDS`)여야 한다. 서버의 검증
    (`tasks.normalize_connection`)은 저장을 지날 때만 걸려서 손으로 고친 파일(`can.delegate: true` 인 personal 연결)에는 안 걸린다 — 다리가 종류도 봐서 그
    묶음이 보이지도 불리지도 않게 한다. 종류를 모르면(없음 · 문자열이 아님) 기본 종류 `local` 로 본다(`capability_defaults` 와 같다).

    **독점 능력**(`EXCLUSIVE`)이 켜진 연결은 그 능력 하나만 쓴다 — 손으로 고친 파일에서 다른 능력이 같이 참이어도 거짓이다(D420). 서버의 모든 능력 검사와
    다리의 도구 목록 · 호출이 이 함수를 지나므로 한 곳에서 걸린다."""
    can = can if isinstance(can, dict) else {}
    kind = kind if isinstance(kind, str) else "local"
    for sole in EXCLUSIVE:
        if capability != sole and can.get(sole) is True and kind in CAPABILITY_KINDS[sole]:
            return False
    allowed = CAPABILITY_KINDS.get(capability)
    on = can.get(capability) is True or can.get(LEGACY_CAPABILITY_NAMES.get(capability, "")) is True
    return on and (allowed is None or kind in allowed)
