"""코어가 설계 어시스턴트에 묻는 한 자리(D647) - 프로토콜 · 어시스턴트가 없을 때의 기본값 · 적재기 · 특권 집게.

코어는 설계 어시스턴트 Del 의 모듈(`DEL_MODULES`)을 이름으로도 부르지 않고 이 모듈만 부른다. Del 쪽 `backend/del_assistant.py` 가 아래 프로토콜
(`Assistant`)을 Del 의 기존 함수에 위임해 구현하고 import 끝에서 `register` 한다. Del 은 코어를 import 해도 된다(허용 방향). Del 은 dev 판에만 있고,
공개판에는 이 파일만 간다 - 공급자가 없으면 기본값 `NO_ASSISTANT` 가 답한다. 꼴은 팀 모듈의 이음매 `backend/owner_identity.py` 를 본떴다.

- **멤버는 오늘 코어가 Del 에 묻는 자리마다 하나이고 묶음은 여덟이다** - 정체(`name` · `tags` · `describe` · `routers`), 턴(`prepare_turn` · `finish_turn` ·
  `check_resume`, 거절은 `AssistantRefused`), 몫(`allowance`, D581), 비용 문(`exempts`), 러너(`turn_profile_for`), MCP(`mcp_provider`), 설정 · 표시
  (`settings_sections` · `usage_rows` · `subjects` · mock 의 `mock_turn` 동기 · `mock_tool_turn` 비동기), 채팅 엔진(`engine_profile`, D650 · D652).
- **오가는 값**: `TurnPlan` · `TurnProfile` · `ResumeDecision` · `EngineProfile` 은 JSON 으로 옮길 수 있는 칸만 가진 frozen dataclass 다. 콜백은 담지 않는다 - 사후 훅은
  부르는 쪽이 `finish_turn` 을 감싸 만든다. `Allowance` · `SettingsSection` 은 프로세스 안에서만 쓰는 함수 묶음이다.
- **없을 때(`NO_ASSISTANT`)**: 목록은 비고, 라우터는 `GET /api/platform-agents` 하나가 `{"agents": []}`(꺼진 Del 이 오늘 내는 몸)를 낸다. 꼬리표
  (`platform_agent`)가 실린 Chat 턴은 설계 상태 쓰기 · 비용 문보다 먼저 404 로, 꼬리표가 있는 옛 run 의 재개 · CLI 재개 · 노드 대화는 비용 문 앞에서 409 로
  거절한다. 몫 · 러너 프로필 · MCP · mock 은 None, 면제는 늘 거짓, 설정 절 · 사용량 줄 · 신원 주체는 비어 있다.
- **발견은 하나뿐이다**: `current()` 가 처음 불릴 때 `_load()` 가 RLock 아래서 `ASSISTANT_MODULE` 을 `importlib.import_module` 로 부른다. 그 import 가
  `DEL_MODULES` 의 이름을 단 `ModuleNotFoundError` 로 끝나면 `NO_ASSISTANT` 이고, 그 밖의 오류는 그대로 올린다(감추지 않는다). 진입점(entry point)
  발견과 환경 변수 스위치는 없다. 시험은 `register(NO_ASSISTANT)` 나 `sys.modules[...] = None` 으로 기본값을 고른다.
- **특권 집게**: 프로세스 안 공급자인가(`in_process`)는 공급자가 스스로 선언하는 칸이 아니라 이 모듈이 출처로 잰다 - 지금 공급자가 `ASSISTANT_MODULE`
  이름으로 import 된 모듈이 내보낸 바로 그 객체(`PROVIDER_ATTR`)일 때만 참이다. 시험이 `register` 한 공급자와 호스팅 공급자는 거짓이다. 코어는 비용 문
  면제(`exempts`), 러너의 특권 칸(실행 중 승인 건너뛰기 · plan 에서의 기억 쓰기 승격 · 앱 다리 제외 · 대화 전문 제외, `turn_profile_for`), 프로세스 안
  MCP 세션(`mcp_provider` - 도구 출처 `platform` 이 승인 정책의 면제를 받는다), 채팅 엔진에 기본 탑재 특화 에이전트로 서는 꼴(`engine_profile` - 엔진의
  설계 도구 길이 그 공급자의 세션을 쓴다)을 이 모듈의 같은 이름 함수로만 받는다. 그 함수들은 프로세스 안 공급자가 아니면 거짓 · None 을 낸다 - 코어는
  공급자의 같은 이름 멤버를 직접 부르지 않는다.

이 파일은 하드 스톱 auth 보호 경로에 오른다 - 집게 · 프로토콜 · `DEL_MODULES` 를 바꾸는 일은 승인 PR 이다.
"""
from __future__ import annotations

import functools
import importlib
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, Protocol

ASSISTANT_MODULE = "backend.del_assistant"
#: 공급자 모듈이 내보내는 공급자 객체의 이름 - 특권 집게가 지금 공급자가 이 객체인지 잰다
PROVIDER_ATTR = "PROVIDER"
#: 설계 어시스턴트 Del 의 백엔드 모듈 - Del 이 빠진 판(공개판)에는 이 파일들이 없다. 공급자를 import 하다 이 가운데 하나의 이름을 단 `ModuleNotFoundError` 가
#: 나면 Del 이 없는 설치다. `del_mock` 은 mock 의 설계 턴 흉내가 옮겨 갈 자리다. 아직 없는 모듈을 점 이름 글자로 적으면 정적 import 검사
#: (`scripts/check_static_imports.py` 의 문자열 표적)가 낡은 이름으로 잡으므로 꾸러미 아래 이름으로 적는다. 터미널 Chat 의 설계 화면(`cli_design`)은
#: 공급자가 import 하지 않아 여기 없다.
DEL_MODULES = frozenset(f"backend.{name}" for name in (
    "del_assistant", "del_mock", "del_quota", "mcp.platform_server",
    "platform_agents", "platform_api", "platform_candidates", "platform_drafts", "platform_edit",
    "platform_roles", "platform_skills", "platform_tools",
))
#: 꼬리표가 있는 run 을 잇는 자리 - 웹 재개(`api`) · CLI 재개(`cli`) · 노드 대화(`node_chat`)
SURFACES = ("api", "cli", "node_chat")

#: 어시스턴트가 없는 설치의 거절 문구(사람이 읽는다)
NO_TURN = "This computer has no design assistant. Choose an agent to chat with instead."
NO_RESUME = "This run was made with a design assistant that isn't installed on this computer, so it can't continue. You can still open it."


# ── 오가는 값 ───────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TurnPlan:
    """꼬리표가 실린 Chat 턴 하나의 계획 - `prepare_turn` 이 내고 Chat 턴의 시작이 적용한다. 칸은 JSON 값뿐이다."""

    platform_agent: str                                             # 정규화한 꼬리표 - run.json · 사용량에 남는 불투명 값
    session_id: str                                                 # 이 설계 대화의 id(요청에 없었으면 공급자가 지은 것)
    request: Mapping[str, Any] = field(default_factory=dict)        # 요청 칸 덮어쓰기 - 실행체 · 모델 · 강도 · 역할 문장 · 하네스 · 재개 열쇠 · 권한 · MCP · 네트워크
    node: Mapping[str, Any] = field(default_factory=dict)           # 평탄화 앞 solo 노드 칸 덮어쓰기 - 정체성 · raw · 동적 워크플로 · 강도
    mcp: tuple[str, ...] = ()                                       # 노드에 붙일 가상 MCP id - 비었으면 도구 없는 턴이다
    fallback_models: tuple[Mapping[str, Any], ...] = ()             # 노드의 폴백 후보
    fallback_role_prompt: Optional[str] = None                      # 폴백 후보로 이을 때 보낼 도구 없는 판
    routing: Optional[Mapping[str, Any]] = None                     # 응답의 `routing`
    design: Optional[Mapping[str, Any]] = None                      # 응답의 `design`(설계 상태)
    design_kind: Optional[str] = None                               # run 에 남는 불투명 꼬리표 - 설계하는 종류
    quota_user: Optional[str] = None                                # 월간 몫(D581)을 쓰는 턴의 몫 주인. 몫을 쓰지 않으면 None
    finish: Optional[Mapping[str, Any]] = None                      # `finish_turn` 이 읽는 사후 재료. None 이면 사후에 할 일이 없다


@dataclass(frozen=True)
class TurnProfile:
    """꼬리표가 있는 run 을 도는 러너가 읽는 칸 - `turn_profile_for` 가 내고 실행 호스트가 러너에 싣는다. 기본값은 아무 특권도 주지 않는다."""

    design_tail: Optional[Mapping[str, str]] = None   # 질문 뒤에 붙는 설계 대화 꼬리 - 도구가 붙은 판(`tools`) · 없는 판(`plain`)의 글. None 이면 꼬리가 없다
    memory_adapters: tuple[str, ...] = ()             # 기억 MCP 다리를 더 받는 어댑터(`모듈:클래스`)
    memory_write_on_plan: bool = False                # plan 권한에서도 기억 쓰기를 연다(승격)
    memory_agent: Optional[str] = None                # 기억 호출자의 에이전트 - 실행체가 대화마다 바뀌어도 이 이름의 기억이다
    memory_note: Optional[str] = None                 # 기억 절에 붙는 안내 글
    skip_app_bridge: bool = False                     # 앱 다리를 붙이지 않는다
    skip_transcript: bool = False                     # 작업 폴더에 대화 전문을 깔지 않는다
    skip_runtime_approval: bool = False               # 실행 중 승인을 묻지 않는다


@dataclass(frozen=True)
class ResumeDecision:
    """꼬리표가 있는 run 을 그 자리에서 이어도 될 때의 답 - 안 되면 `check_resume` 이 `AssistantRefused` 를 낸다."""

    structure: Optional[Mapping[str, Any]] = None     # 이 구조로 잇는다(지금 설정으로 다시 잰 폴백 후보 등). None 이면 부르는 쪽의 구조 그대로다


@dataclass(frozen=True)
class EngineProfile:
    """채팅 엔진(D648)에 기본 탑재 특화 에이전트로 서는 어시스턴트의 꼴(D650) - `engine_profile` 이 내고 코어(`chat_engine`)가 엔진 목록 · 오버레이로 옮긴다.
    모델 · 강도는 공급자의 설정값이고 코어가 모델 카탈로그로 다시 잰다(모르는 이름이면 카탈로그의 기본이다). 칸은 JSON 값뿐이다."""

    agent_id: str                                      # 엔진 목록의 `agentId` - instance id 는 코어가 짓는다
    name: str
    description: str = ""
    instructions: str = ""                             # 엔진의 시스템 프롬프트 뒤에 붙는 모델 대면 글(턴마다의 대화 뼈대는 없다)
    model: Optional[str] = None                        # 설정에서 고른 모델 이름. None 이면 고르지 않았다
    effort: Optional[str] = None
    ceiling: str = "plan"                              # Nabla 의 권한 어휘(plan · research · edits · full) - 엔진의 런타임 모드 상한이 된다
    disallowed_tools: tuple[str, ...] = ()             # 엔진 세션에서 막는 도구 이름
    refusal: Optional[Mapping[str, str]] = None        # 지금 엔진에서 돌 수 없으면 `{code, message}`(예: 꺼진 어시스턴트)
    # D673 - 기반 드라이버와 그 홈. 기본값(Claude Code, 드라이버의 기본 홈)이면 위의 칸만으로 지금과 같다. `codex` 는 공급자가 모델을 고정해 낸다 -
    # 코어는 그 이름을 카탈로그로 다시 재지 않고 `allowedModels` 로 묶는다. `model_label` 은 Nabla 화면이 그 모델을 부르는 이름이다
    base_driver: str = "claudeAgent"
    home_path: Optional[str] = None
    model_label: Optional[str] = None


@dataclass(frozen=True)
class Allowance:
    """설계 어시스턴트의 월간 몫(D581) - 함수 다섯 묶음이다. 프로세스 안에서만 쓰고, 장부 파일을 다루므로 이벤트 루프에서는 스레드에서 부른다.

    - `check(model)` - 그 실행체(모델 id 또는 모델 행)가 몫을 쓰면 몫 주인을 재서 돌려준다. 다 썼으면 429, 장부를 못 읽으면 503 의 `AssistantRefused`
      (`payload` 에 몫). 몫을 쓰지 않는 실행체면 None.
    - `begin(user, run_id, after_run)` - 시작 직전에 그 run 을 장부에 적고, run 을 정산한 뒤 `after_run`(없어도 된다)을 부르는 사후 훅을 돌려준다.
      못 적으면 503 의 `AssistantRefused`.
    - `forget(user, run_id)` - 시작이 거절된 턴의 표시를 지운다. 올리지 않는다(못 지우면 공급자가 기록하고 장부가 기한 뒤 스스로 닫는다).
    - `charge_node_chat(user, run_id, entry, spec, result, sent_at)` - 노드 대화 한 턴의 몫을 적고 응답에 실을 표(`recorded` 와 몫)를 돌려준다. 올리지 않는다.
    - `spent_on(day, day_of)` - 그날 설계 턴이 쓴 몫의 합(USD). 장부를 못 읽으면 None.
    """

    check: Callable[[Any], Optional[str]]
    begin: Callable[..., Any]
    forget: Callable[[str, str], None]
    charge_node_chat: Callable[..., Mapping[str, Any]]
    spent_on: Callable[[str, Callable[[datetime], str]], Optional[float]]


@dataclass(frozen=True)
class SettingsSection:
    """앱 설정의 최상위 절 하나 - 공급자가 기본값 · 검사 · 저장 훅을 가진다. 프로세스 안에서만 쓴다.

    - `check(field, value)` - 칸 하나가 틀리면 문구, 맞으면 None.
    - `before_save(patch, request)` - 저장 전. 조각 전체를 받아 저장할 조각을 돌려주거나, 아무것도 쓰기 전에 `AssistantRefused` 를 낸다.
    - `after_save(saved, before)` - 저장 뒤. 저장한 설정과 저장 전 설정을 받아 응답 몸을 돌려주거나 `AssistantRefused` 를 낸다(되돌릴 것은 공급자가 되돌린다).
    """

    key: str                                                                      # 최상위 키
    default: Mapping[str, Any]                                                    # 기본값 - 읽기가 비었거나 모르는 칸을 이 값으로 채운다
    check: Optional[Callable[[str, Any], Optional[str]]] = None
    fresh: Optional[Mapping[str, Any]] = None                                     # 새 설치의 설정 파일에 쓰는 값. None 이면 쓰지 않는다
    before_save: Optional[Callable[[Mapping[str, Any], Any], Mapping[str, Any]]] = None
    after_save: Optional[Callable[[Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]] = None


class AssistantRefused(Exception):
    """공급자가 거절한 요청 - `status`(HTTP 상태) · `detail`(사람이 읽는 영어 문장) · `code`(거절 까닭의 낱말, 없으면 None) · `payload`(응답에 더할 칸).
    부르는 쪽이 자기 꼴(HTTP 응답 · `RunRefused` · CLI 의 `✗` 줄)로 옮긴다."""

    def __init__(self, status: int, detail: str, *, code: Optional[str] = None, payload: Optional[Mapping[str, Any]] = None):
        super().__init__(detail)
        self.status, self.detail, self.code = status, detail, code
        self.payload = dict(payload or {})


# ── 프로토콜 ──────────────────────────────────────────────────────────────────────────────────────
class Assistant(Protocol):
    """코어가 묻는 설계 어시스턴트 하나 - 프로세스 안 공급자(`ASSISTANT_MODULE` 의 `PROVIDER_ATTR`) 또는 기본값(`NO_ASSISTANT`)."""

    # ── 정체 ──
    #: 화면 · 거절 문구에 쓰는 이름. 없으면 빈 글
    name: str
    #: 이 공급자의 run 꼬리표(`platform_agent`) 값들
    tags: frozenset[str]

    def describe(self) -> list[dict[str, Any]]:
        """`GET /api/platform-agents` 의 `agents` - 켜진 어시스턴트의 카드. 꺼졌거나 없으면 빈 목록."""

    def routers(self) -> tuple[Any, ...]:
        """`/api` 아래에 붙일 라우터 - `main` 이 기존 순서의 그 자리에 붙인다."""

    # ── 턴 ──
    def prepare_turn(self, req: Any) -> TurnPlan:
        """꼬리표가 실린 Chat 턴 요청(옛 채팅 턴의 요청 꼴 — 그 입구는 D651 3단계에 걷혔고 이 멤버는 다음 승인 PR 이 걷는다)의 계획. 설계 상태 쓰기 · 비용 문보다
        먼저 거절할 것은 `AssistantRefused` 로 낸다. 꼬리표가 실린 요청에만 부른다. 파일을 읽고 쓰므로 이벤트 루프에서는 스레드에서 부른다."""

    def finish_turn(self, plan: TurnPlan, result: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        """그 턴의 run 이 끝난 뒤 - run.json 에 더할 칸(없으면 None). 부르는 쪽이 사후 훅으로 감싸 스레드에서 부른다."""

    def check_resume(self, run: Mapping[str, Any], surface: str) -> ResumeDecision:
        """꼬리표가 있는 run 을 `surface`(`SURFACES`)에서 이어도 되는가 - 되면 `ResumeDecision`, 안 되면 `AssistantRefused`. 비용 문 앞에서 부른다.
        `run` 의 `structure` 는 부르는 쪽이 지금까지 맞춘 구조다(웹 재개는 검증 · 권한 재확인을 마친 것). 꼬리표가 없는 run 은 `ResumeDecision()` 이다."""

    # ── 몫 ──
    def allowance(self) -> Optional[Allowance]:
        """월간 몫(D581) - 몫이 없는 공급자는 None."""

    # ── 비용 문 ──
    def exempts(self, tag: Any) -> bool:
        """그 꼬리표의 턴이 비용 문의 예외인가. 코어는 이 모듈의 `exempts` 로만 묻는다(특권 집게)."""

    # ── 러너 ──
    def turn_profile_for(self, platform_agent: Any, design_kind: Any) -> Optional[TurnProfile]:
        """그 꼬리표 · 설계 종류로 도는 run 의 러너 칸. 코어는 이 모듈의 `turn_profile_for` 로만 묻는다(특권 집게)."""

    # ── MCP ──
    def mcp_provider(self) -> Any:
        """프로세스 안 MCP 공급자(가상 서버 id 를 받는가 · 세션 · CLI 실행체용 stdio 선언 · 도구 라운드 상한) - 없으면 None. 코어는 이 모듈의
        `mcp_provider` 로만 묻는다(특권 집게)."""

    # ── 설정 · 표시 ──
    def settings_sections(self) -> tuple[SettingsSection, ...]:
        """공급자가 가진 앱 설정의 최상위 절. 없으면 빈 튜플."""

    def usage_rows(self, snapshot: Mapping[str, Any]) -> Mapping[str, Any]:
        """사용량 몸(`GET /api/usage`)에 더할 줄. 빈 매핑이면 더할 것이 없다."""

    def subjects(self) -> tuple[str, ...]:
        """신원(Nostr)을 가지는 어시스턴트 이름 - 주체 종류 `platform` 의 id. 없으면 빈 튜플."""

    def mock_turn(self, spec: Mapping[str, Any], prompt: str) -> Optional[str]:
        """mock 어댑터의 기본 응답기 자리(동기) - 설계 턴이면 그 단계의 답, 아니면 None."""

    async def mock_tool_turn(self, prompt: str, spec: Mapping[str, Any], on_progress: Any) -> Optional[str]:
        """mock 어댑터의 도구 턴 자리(비동기) - 도구로 짓는 설계 턴이면 그 답, 아니면 None."""

    # ── 채팅 엔진 ──
    def engine_profile(self) -> Optional[EngineProfile]:
        """채팅 엔진(D648)에 기본 탑재 특화 에이전트로 서는 꼴(D650) - 엔진에 서지 않는 공급자는 None. 코어는 이 모듈의 `engine_profile` 로만 묻는다(특권 집게)."""


# ── 어시스턴트가 없을 때 ──────────────────────────────────────────────────────────────────────────
class NoAssistant:
    """설계 어시스턴트가 없는 설치(공개판)의 기본값 - 모듈 docstring 의 「없을 때」."""

    name = ""
    tags: frozenset[str] = frozenset()

    def describe(self) -> list[dict[str, Any]]:
        return []

    def routers(self) -> tuple[Any, ...]:
        return (_empty_router(),)

    def prepare_turn(self, req: Any) -> TurnPlan:
        raise AssistantRefused(404, NO_TURN)

    def finish_turn(self, plan: TurnPlan, result: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        return None

    def check_resume(self, run: Mapping[str, Any], surface: str) -> ResumeDecision:
        if surface not in SURFACES:
            raise ValueError(f"Unknown resume surface: {surface!r}")
        if isinstance(run, Mapping) and run.get("platform_agent"):
            raise AssistantRefused(409, NO_RESUME)
        return ResumeDecision()

    def allowance(self) -> Optional[Allowance]:
        return None

    def exempts(self, tag: Any) -> bool:
        return False

    def turn_profile_for(self, platform_agent: Any, design_kind: Any) -> Optional[TurnProfile]:
        return None

    def mcp_provider(self) -> Any:
        return None

    def settings_sections(self) -> tuple[SettingsSection, ...]:
        return ()

    def usage_rows(self, snapshot: Mapping[str, Any]) -> Mapping[str, Any]:
        return {}

    def subjects(self) -> tuple[str, ...]:
        return ()

    def mock_turn(self, spec: Mapping[str, Any], prompt: str) -> Optional[str]:
        return None

    async def mock_tool_turn(self, prompt: str, spec: Mapping[str, Any], on_progress: Any) -> Optional[str]:
        return None

    def engine_profile(self) -> Optional[EngineProfile]:
        return None


NO_ASSISTANT = NoAssistant()


@functools.cache
def _empty_router() -> Any:
    """어시스턴트가 없는 설치의 라우터 - `GET /platform-agents` 하나가 빈 목록을 낸다(꺼진 Del 의 몸과 같다). 화면은 404 와 빈 목록을 둘 다 "없음" 으로 읽는다."""
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/platform-agents")
    def platform_catalog():
        return {"agents": NO_ASSISTANT.describe()}

    return router


# ── 등록 ──────────────────────────────────────────────────────────────────────────────────────────
_impl: Optional[Assistant] = None
_load_lock = threading.RLock()                    # `_load` 안에서 import 된 공급자 모듈이 `register` 를 다시 부른다


def register(provider: Assistant) -> None:
    """공급자를 붙인다 - Del 은 `del_assistant` 가 import 될 때 스스로 부른다. 마지막에 붙인 것이 이긴다. 특권은 붙이는 길이 아니라 출처가 정한다(`in_process`)."""
    global _impl
    _impl = provider


def current() -> Assistant:
    """지금의 공급자. 처음 불릴 때 공급자 모듈을 이름으로 한 번 부르고, Del 모듈이 없으면 `NO_ASSISTANT` 다."""
    found = _impl
    return found if found is not None else _load()


def _load() -> Assistant:
    global _impl
    with _load_lock:
        if _impl is None:
            try:
                module = importlib.import_module(ASSISTANT_MODULE)
            except ModuleNotFoundError as exc:
                if exc.name not in DEL_MODULES:
                    raise
                _impl = NO_ASSISTANT
            else:
                # 처음 import 면 모듈이 끝에서 이미 붙였다. 앞서 import 된 모듈이면 다시 돌지 않으니 내보낸 공급자를 직접 읽는다. 담는 값은 고정 속성
                # (`PROVIDER_ATTR` 의 값)으로 읽는다 - 이름으로 꺼낸 모듈에서 동적 getattr 로 꺼낸 값을 모듈 수준 이름에 담으면 하드 스톱 검사가 접근 연산을
                # 다른 이름으로 내주는 꼴로 본다(`owner_identity._load` 의 `module.TEAM` 과 같은 꼴)
                if _impl is None:
                    if getattr(module, PROVIDER_ATTR, None) is None:
                        # 공급자 모듈의 import 사슬 안에서 공급자를 물었다 - 기본값으로 굳히면 Del 이 있는 설치가 Del 없이 돈다
                        raise RuntimeError(f"{ASSISTANT_MODULE} asked for the design assistant before it finished loading")
                    _impl = module.PROVIDER
        return _impl


# ── 특권 집게 ─────────────────────────────────────────────────────────────────────────────────────
def in_process(provider: Optional[Assistant] = None) -> bool:
    """`provider`(주지 않으면 지금 공급자)가 프로세스 안 공급자인가 - `ASSISTANT_MODULE` 이름으로 import 된 모듈이 내보낸 바로 그 객체일 때만 참이다.
    공급자의 칸(`in_process` 같은 이름을 스스로 달아도)은 보지 않는다."""
    target = current() if provider is None else provider
    module = sys.modules.get(ASSISTANT_MODULE)
    return target is not NO_ASSISTANT and module is not None and getattr(module, PROVIDER_ATTR, None) is target


def exempts(tag: Any) -> bool:
    """그 꼬리표의 턴이 비용 문의 예외인가 - 프로세스 안 공급자이고, 꼬리표가 그 공급자의 `tags` 안이며, 공급자가 예외라고 답할 때만 참이다."""
    provider = current()
    return isinstance(tag, str) and in_process(provider) and tag in provider.tags and provider.exempts(tag) is True


def turn_profile_for(platform_agent: Any, design_kind: Any) -> Optional[TurnProfile]:
    """그 꼬리표 · 설계 종류로 도는 run 의 러너 칸 - 꼬리표가 빈 글이 아닌 글이고 프로세스 안 공급자일 때만 공급자에 묻는다. 아니면 None(특권 없음)이다."""
    if not (isinstance(platform_agent, str) and platform_agent):
        return None
    provider = current()
    if not in_process(provider):
        return None
    profile = provider.turn_profile_for(platform_agent, design_kind)
    return profile if isinstance(profile, TurnProfile) else None


def mcp_provider() -> Any:
    """프로세스 안 MCP 공급자 - 프로세스 안 공급자일 때만 그 공급자의 것이고, 아니면 None(가상 서버 세션 없음)이다."""
    provider = current()
    return provider.mcp_provider() if in_process(provider) else None


def engine_profile() -> Optional[EngineProfile]:
    """채팅 엔진에 서는 어시스턴트의 꼴(D650 · D652) - 프로세스 안 공급자이고 그 답이 `EngineProfile` 일 때만이다. 아니면 None(엔진 목록 · 오버레이 ·
    설계 도구 길에 어시스턴트가 없다). 엔진의 설계 도구 길은 `mcp_provider` 의 세션을 쓰므로 둘이 같은 집게를 지난다."""
    provider = current()
    if not in_process(provider):
        return None
    profile = provider.engine_profile()
    return profile if isinstance(profile, EngineProfile) else None
