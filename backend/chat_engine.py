"""채팅 엔진(D648)의 Nabla 쪽 제어 평면 — 엔진이 연결 열쇠(D201)로 부르는 판정과 자료가 사는 한 곳.

두 저장소의 계약은 포크의 `docs/nabla/interface.md` 다(4.1 ~ 4.4 · 5 · 6). 이 모듈은 FastAPI 를 모른다 — 라우트는 `backend/chat_engine_api.py`,
CLI 는 `backend/chat_engine_cli.py` 가 잇는다. 거절 · 오류 문장은 화면과 엔진에 그대로 뜨는 영어이고 값(경로 · 열쇠 · 비밀)을 되비추지 않는다.

- **특화 에이전트 목록(4.1).** 로스터의 커스텀 편(`roster.agent_class` 가 `custom` — v1 · v2)만 싣는다. 기본 CLI 에이전트는 엔진 자기 provider
  instance 가 맡으므로 싣지 않는다. instance id 는 Nabla 가 짓는다(`instance_id`, 엔진은 짓지 않는다). 기반 드라이버는 v2 는 바인딩의
  `base_agent`(`agent_specs.check_binding`), v1 은 그 편(또는 Agent Hub 가 고른 기반 등록)의 모델 행에서 오고 claude · codex · antigravity 밖은
  거절(`unsupported_base`)이다. antigravity 는 계정 폴더가 없고 모델의 이름을 엔진의 id 로 옮겨 적으며(`backend/chat_harness_agents.py`, D847), 읽기 전용 상한은 걸
  수 없어 거절한다(`read_only_refusal`). 이 PC 의 모델로 도는 편(`localModel`, D768)의 줄 · 도구 · 만들기는 `backend/chat_local_agents.py` 가 짓는다.
  거절된 편도 목록에 실어 화면이 까닭을 말하게 하되 엔진은 등록하지 않는다.
- **팀(`backend/chat_engine_leads.py`).** 저장된 팀마다 리더와 대화하는 줄 하나(`squad--<토큰>` · `nabla-squad--<토큰>`)가 특화 에이전트 뒤에 선다.
  줄의 칸은 리더에게서 오고, 오버레이는 리더의 soul · 스킬 뒤에 팀 지휘 절(멤버 명단 · 위임 대상)을 싣는다. 위임은 늘 꺼짐이다.
- **격리는 지우지 않는다(불변식 7).** v1 편이 격리 하네스(`roster.default_harness_mode` 가 `isolated`)면 `isolated_harness` 로 거절한다. v2 편은
  `harness_mode` 칸을 갖지 않는 판이라(쓰기 문 `agent_specs` 가 쓰지 않는다) 손으로 적은 `isolated` 만 거절하고, 바탕 층(`base_layer`, 기본 `clean`)이
  `inherit` 가 아니면 엔진이 그 층을 걷어 낼 수 없어 지원하지 않는 칸으로 거절한다.
- **칸을 조용히 버리지 않는다.** 엔진이 이 단계에서 싣지 못하는 칸(MCP 서버 · 번들 · raw · 폴백 모델 · 동적 워크플로 켬 · v2 의 도구 규칙 · 훅 …)을
  가진 편은 `unsupported_fields` 로 거절한다 — `agent_specs.run_refusal` 과 같은 원칙이다(켜진 칸을 버리고 돌지 않는다).
- **켜짐 · 기반 · 상한.** 사람이 켜는 "Use in chat" 스위치(`enabled`)는
  `config/engine-agents.json` 에 산다(이 PC 의 사실이라 `/config/` — gitignore). Agent Hub 에서 만든 v1 편의 기반 등록(`base_agent`)과 권한 상한
  (`ceiling`)도 같은 자리다 — v1 편은 `harness.permission`(v2 칸)을 가질 수 없고, 계정 폴더(D173)를 추적되는 로스터 파일에 적지 않는다.
- **오버레이(4.2).** soul(`registry/souls/<이름>`, 8000자 상한) 다음 에이전트 스킬(`prompt_composer.skill_plan` 의 합산 상한)이고 절 제목은
  모델이 읽는 글이라 한국어다. 비밀 꼴은 가린다. MCP 서버는 켜지고 연결된 앱이 있는 특화 에이전트에만 하나 선다 - Nabla 의 앱 중계 `nabla-apps`(D661,
  `backend/chat_engine_apps.py`)이고 미리 허락하지 않는다(`allowedTools` 에 없다 - 엔진이 스레드의 모드대로 묻는다). 앱의 판(앱 id 와 세대)은 지문에 접힌다. 상한이 읽기
  전용(plan · research)인 Claude 편은 편집 · 셸 도구를 막는다(`READ_ONLY_TOOLS`, D657 14).
- **비용 문(4.3, D649).** 판정은 이 모듈이 아니라 결제 영역의 보호 경로 `backend/spend_chat_engine.py` 에 산다 — 이 모듈은 그 판정이 읽는 특화
  에이전트의 자료(`find` · 거절 · 상한 · 묶인 모델)를 낸다.
- **기억 · 스킬 · Inbox(4.4).** 기억은 D175 의 규칙 그대로다 — 엔진 스레드가 과제(`engine:<스레드>`)이고 쓴 쪽은 특화 에이전트 id(기본 에이전트는
  `basic:<instance>`)다. 쓰기는 후보(`inferred`)이고, 상한이 읽기 전용(plan · research)인 에이전트는 쓰지 못한다(403).
- **Del(D650 · D652).** 설계 어시스턴트는 이음매(`design_assistant.engine_profile` - 프로세스 안 공급자만)가 답할 때만 목록 맨 앞에 `builtIn` 줄로 선다 - 없는 판에는
  Del 의 흔적이 없다. 기반은 공급자가 정한다 - Del 은 D673 부터 Codex 이고 모델 · 강도 · 홈은 공급자가 고정해 낸다(Nabla 의 모델 중계, `backend/del_relay.py`). 위임은 늘
  꺼짐, 켜짐(`Use in chat`)의 기본은 켬이다. 오버레이는 지침과 함께 설계 도구의 stdio 띄우개(`backend/mcp/engine_launch.py`)를 싣고, 설계 도구 길(계약 4.5 -
  `design_tools` · `design_call`)은 이음매의 MCP 공급자 세션을 대화 id `engine:<스레드>` 로 열어 stdio 플랫폼 서버와 같은 처리기(`jsonrpc_server.handle`)로 돌린다.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from backend import agent_faces, atomic_io, builder_library, builder_templates, filelock, inproc_ids, read_scope, roster, storage
from backend.self_address import loopback_origin as _loopback_origin
from backend.loopback_peer import PeerNotVerified  # noqa: F401 - 엔진의 포트를 쥔 프로세스를 확인하지 못했다(띄우개와 같은 예외, `engine_threads` 가 이 이름으로 잡는다)

_log = logging.getLogger("nabla.chat_engine")

# ── 이름과 기본값 ──────────────────────────────────────────────────────────────
CONNECTION_ID = "chat-engine"                     # `nabla engine setup` 이 만드는 연결 - 엔진의 `NABLA_CONNECTION_ID` 기본값과 같다
CAPABILITY = "chat_engine"                        # 연결 능력(`backend/connection_capabilities.py`) - 이 모듈의 라우트를 여는 열쇠의 문
WEB_ORIGIN_ENV = "NABLA_ENGINE_WEB_ORIGIN"
SERVER_ORIGIN_ENV = "NABLA_ENGINE_SERVER_ORIGIN"
EMBED_SECRET_ENV = "NABLA_EMBED_SECRET_FILE"
APP_ORIGINS_ENV = "NABLA_APP_ORIGINS"             # 엔진의 브라우저가 열지 않는 앱의 주소(D822)
RUNTIME_BASE_PATH = "/api/runtime"
DEFAULT_WEB_ORIGIN = "http://127.0.0.1:43733"
DEFAULT_SERVER_ORIGIN = "http://127.0.0.1:43773"
DEFAULT_CONTROL_PLANE = "http://127.0.0.1:8000"   # `nabla engine setup --server` 의 기본 - 다른 CLI 의 `--server` 기본과 같다
EMBED_HEADER = "X-Nabla-Embed-Secret"
HEALTH_PATH = "/api/nabla/health"
EMBED_TICKET_PATH = "/api/nabla/embed-ticket"
HEALTH_TIMEOUT = 2.0                              # 계약 6 - 상태 조회의 생존 확인은 2초
EMBED_TIMEOUT = 5.0                               # 엔진 쪽 한 호출의 시간 상한(계약 4)과 같은 값
SETTINGS_FILE = "engine-agents.json"
SETTINGS_SCHEMA = 1
SOUL_LIMIT = 8000                                 # `prompt_composer.REGISTRY_FILE_CAP` · `agent_prompts.LIMIT` 와 같다
MAX_SKILLS = roster.MAX_AGENT_SKILLS
SEARCH_LIMIT_MAX = 20                             # 계약 4.4 - 기억 찾기는 20 건까지
SKILL_SEARCH_MAX = 50
EVAL_SEARCH_MAX = 50
EVAL_TESTS_SHOWN = 5                              # 평가 하나에 함께 내는 지난 시험(D806) - 새것부터
PROPOSALS_LIMIT_MAX = 50
TASKS_LIMIT_MAX = 30
APPS_LIMIT_MAX = 50
BASIC_CALLER = "basic:"                           # 계약 4.4 - 기본 instance 의 호출자 `basic:<instanceId>`(기억 · 보고의 쓴 쪽도 이 꼴이다)
# 엔진의 기본 provider instance → 사람이 읽는 제품 이름(D657). 엔진의 기본 instance id 는 드라이버 id 와 같다(포크의 `defaultInstanceIdForDriver`) - 이름은 포크의
# `PROVIDER_DISPLAY_NAMES`(packages/contracts/src/model.ts) 그대로다. 사람이 더한 instance(`work` …)는 표에 없어 그 id 를 쓴다(`basic_name`)
BASIC_NAMES = {"claudeAgent": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok", "opencode": "OpenCode", "pi": "Pi",
               "antigravity": "Antigravity", "kiro": "Kiro", "muse": "Muse Code", "acpRegistry": "ACP Registry", "fx": "fx", "localModel": "Local Models"}
NABLA_INSTANCE_PREFIX = "nabla-"                  # 특화 에이전트의 instance 앞글자(`instance_id`) - 포크의 `isNablaInstanceId` 와 같다

# 엔진의 런타임 모드(`providerPolicy.ts` 의 `RuntimeMode`)와 그 넓이 - 엔진의 `isRuntimeModeAbove` 와 같은 순서다
RUNTIME_MODES = ("approval-required", "auto-accept-edits", "auto", "full-access")
_MODE_RANK = {mode: rank for rank, mode in enumerate(RUNTIME_MODES)}
# Nabla 권한 상한 → 엔진 런타임 모드(계약 4.1). 읽기 전용 둘(plan · research)은 사람의 승인을 묻는 모드이고, 그 모드에서 사람이 허락할 수 있는 편집 · 셸 도구는
# 오버레이가 뺀다(`READ_ONLY_TOOLS`)
CEILING_MODES = {"plan": "approval-required", "research": "approval-required", "edits": "auto-accept-edits", "full": "full-access"}
CEILINGS = tuple(CEILING_MODES)
RUNTIME_MODE_CEILINGS = {"approval-required": "research", "auto-accept-edits": "edits", "auto": "full", "full-access": "full"}
# 상한이 읽기 전용(`permissions.READ_ONLY` - plan · research)인 Claude 특화 에이전트의 오버레이가 막는 도구. 엔진의 approval-required 는 사람이 허락하면 편집 · 셸을
# 돌리고, 저장소에 커밋된 `.claude/settings.json` 의 허락 규칙은 허락 카드조차 건너뛴다(계약 9 - 특화 세션도 프로젝트 설정은 읽는다). 막기 규칙은 허락 규칙을 이긴다.
# 이름은 Claude Code 의 도구 이름이고(Agent SDK 0.3.321 의 `BUILTIN_TOOL_NAMES` - Windows 의 셸 도구는 Bash · PowerShell 둘), MultiEdit 은 그 목록에 없는 옛 판의
# 이름이라 사람이 고른 옛 claude 실행 파일을 위해 남긴다. Del 의 엔진 세션이 막는 목록(`del_assistant.ENGINE_DISALLOWED_TOOLS`)과 같다. 읽기(Read · Glob · Grep)는 남는다
READ_ONLY_TOOLS = ("Edit", "MultiEdit", "Write", "NotebookEdit", "Bash", "PowerShell")
# 기반 벤더(`accounts.store.vendor_of`) → 엔진 드라이버. 1단계는 claude, 2단계가 codex 다(계약 4.1). 계정 폴더(D173)가 있는 벤더는 이 둘뿐이다
DRIVERS = {"claude": "claudeAgent", "codex": "codex"}
# 계정 폴더가 없는 기반 벤더 → 엔진 드라이버. 포크의 그 어댑터가 오버레이를 싣는다(포크 `OVERLAY_DRIVERS`). 그 밖은 `unsupported_base`
HARNESS_BASE_DRIVERS = {"antigravity": "antigravity"}
#: 팀 리더도 될 수 있는 엔진 드라이버 - 포크의 `SUPPORTED_BASE_DRIVERS` · `OVERLAY_DRIVERS` 에는 특화 에이전트만 되는 `localModel` 이 더 있다
#: (`chat_local_agents`, D768) - 위임 도구를 받지 않아 팀을 이끌지 못한다
OVERLAY_BASE_DRIVERS = (*DRIVERS.values(), *HARNESS_BASE_DRIVERS.values())
#: 상한이 읽기 전용(plan · research)이면 거절하는 드라이버 - Antigravity 의 approval-required 는 사람이 허락하면 편집 · 셸을 돌리고, Claude 처럼 도구를 뺄 길도
#: Codex 처럼 읽기 전용 샌드박스도 없다. 상한을 버리고 돌지 않는다
READ_ONLY_REFUSED_DRIVERS = tuple(HARNESS_BASE_DRIVERS.values())
PHASES = ("turn.start", "turn.steer", "model.switch", "text.generate")
TURN_PHASES = ("turn.start", "turn.steer", "model.switch")
SUBSCRIPTION, METERED = "subscription", "metered"

_INSTANCE_ILLEGAL = re.compile(r"[^a-zA-Z0-9_-]")
_INSTANCE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")          # 엔진의 provider instance id 규칙
# 엔진 스레드 · run · attempt id 는 엔진이 짓는 불투명한 글이다(계약 4.3). 사람이 만든 스레드는 UUID 지만 엔진이 지은 스레드와 run · attempt 는
# `thread:project:<id>:<id>` · `run:thread:<스레드>:ordinal:1` · `run-attempt:run:<퍼센트 부호화한 run>:attempt:1` 처럼 `:` · `%` 를 품는다.
# 스레드는 `engine:<스레드>` 가 기억의 과제 열쇠 · 세션 칸(160자 - `backend/memory/models.py` 의 `_TASK` · `SESSION_MAX`)이 되므로 153자까지,
# run · attempt 는 감사 줄에만 실리므로 512자까지다. 공백 · 빗금 · 제어 문자는 어느 쪽에도 없다
_THREAD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,152}$")
_RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,511}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_ACTOR_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")                   # 엔진의 createdBy · creationSource 낱말(`user` · `agent` · `mcp` …)
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,127}$")
_SECRET_HEX = re.compile(r"^[0-9a-f]{64}$")
_EMBED_PATH_RE = re.compile(r"^/(?!/)[\x21-\x7e]{0,2047}$")
_REPORT_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_VERSION_RE = re.compile(r"^[\x20-\x7e]{1,64}$")
_ENGINE_INSTANCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")         # 엔진이 받는 `NABLA_ENGINE_INSTANCE` 의 꼴(포크 계약 3) - provider instance id 가 아니다
_FILE_MAX = 4096

# 오버레이 글에서 가리는 비밀 꼴 - `skill_store` 의 경고 꼴과 `redact.audit_text` 의 열쇠 꼴을 합친 것이다(경로는 가리지 않는다 - 비밀이 아니고 지침의 일부일 수 있다)
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    re.compile(r"nck_[A-Za-z0-9_-]{43}"),
    re.compile(r"niv_[A-Za-z0-9_-]{43}"),
    re.compile(r"(?i)\b(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
)
# 이름이 키 · 비밀번호인 칸에 글자와 숫자가 섞인 12자 이상의 값(`skill_store` 의 경고 꼴) - 이름은 남기고 값만 가린다. 낱말 뒤에 `:` 나 `=` 가 있을 때만 이름을 읽는다
_KEY_VALUE = re.compile(r"(?i)(\b(?=\w*+(?:-\w*+)?\s*[:=])(?>\w*(?:api[_-]?key|secret|token|password|passwd))\w*+\s*[:=]\s*['\"]?)"
                        r"((?=[^\s'\"<>{}$]*\d)(?=[^\s'\"<>{}$]*[a-z])[^\s'\"<>{}$]{12,})")
REDACTED = "<redacted>"
# 감사 원장의 종류 둘 - 비용 문의 판정 한 줄과 그 밖의 호출 한 줄. 엔진이 몇 초마다 부르므로 기본 Activity 에서는 조용하다(`tracking_kinds.QUIET_KINDS`)
ENGINE_ADMISSION = "engine.admission"
ENGINE_CALL = "engine.call"
#: 엔진이 몇 초마다 스스로 다시 읽는 목록(D797). 상태가 그대로면 한 시간에 한 줄로 모은다 - 켜 둔 PC 의 원장이 이 줄로 가득 차지 않게
POLLED_ROUTES = frozenset({"agents", "engines", "org.threads", "folder_trust", "share"})
POLL_ROW_EVERY = 3600.0
_poll_rows: dict[tuple[str, str, str], tuple[float, int]] = {}      # (뿌리, 연결, 길) -> (마지막 줄의 시각, 그 뒤로 모은 수)
_poll_guard = threading.Lock()
# 설계 어시스턴트(D650)의 엔진 몫 - 기반 드라이버 · 설계 도구 MCP 서버의 이름(계약 4.2 · 4.5) · 그 서버를 띄우는 파일
ASSISTANT_DRIVER = "claudeAgent"
DESIGN_SERVER = "nabla-design"
DESIGN_LAUNCHER = Path(__file__).resolve().parent / "mcp" / "engine_launch.py"
#: Nabla 의 앱 중계(D661) - 같은 띄우개 파일의 `--server apps` 다. 이름은 앱 다리의 서버 이름(`app_server.SERVER_NAME`)과 같다
APPS_SERVER = "nabla-apps"
# 목록만 읽는 설계 도구 세션의 스레드 자리 - 도구 목록은 스레드와 무관하고 이 세션은 아무것도 쓰지 않는다
CATALOG_THREAD = "catalog"
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
#: 로컬 비밀 없는 stdio MCP 서버 오버레이 계약(포크 `NablaAgentOverlayResolver.ts` 의 `OVERLAY_ENVIRONMENT` 와 같은 허용 표)
_OVERLAY_MCP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_OVERLAY_MCP_ENV = {
    "NABLA_ROOT": re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])[^\0\r\n]*$"),
    "PYTHONUTF8": re.compile(r"^[01]$"),
    "PYTHONIOENCODING": re.compile(r"^[A-Za-z0-9_.:-]{1,64}$"),
}
_RESERVED_OVERLAY_MCP_PREFIXES = ("nabla-", "t3-")       # 앞의 것은 Nabla 자신의 서버들이다(`mcp/registry.py` 의 `_is_nablas` 와 같은 뜻)
MAX_OVERLAY_MCP = 16


class EngineError(Exception):
    """엔진 · 화면에 그대로 가는 실패 하나 - 상태 코드 · 낱말 · 영어 문장 · 고치는 법. 본문은 계약의 꼴(`{"error": {...}}`)에 Nabla 화면이 읽는
    `detail` 을 같이 싣는다."""

    def __init__(self, status: int, code: str, message: str, hint: Optional[str] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.hint = status, code, message, hint

    def body(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message, **({"hint": self.hint} if self.hint else {})}
        return {"error": error, "detail": self.message}


def _invalid(message: str) -> EngineError:
    return EngineError(400, "invalid_request", message)


def _refusal(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def basic_name(instance: Any) -> str:
    """기본 provider instance 의 사람이 읽는 이름 - 알려진 드라이버면 제품 이름(`BASIC_NAMES`), 아니면 그 id. instance 를 모르면 빈 글이다(화면이 "An agent" 로 쓴다)."""
    if not isinstance(instance, str) or not instance:
        return ""
    return BASIC_NAMES.get(instance, instance)


def instance_id(agent_id: Any) -> str:
    """특화 에이전트 → 엔진의 provider instance id(계약 4.1). `nabla-` 를 앞에 붙이고 `[a-zA-Z0-9_-]` 밖의 글자를 모두 `_` 로 바꾸고
    64자에서 자른다 - 숫자로 시작하는 id 도 `nabla-` 가 앞에 와서 엔진의 규칙(글자로 시작)을 지킨다. 엔진은 이 값을 짓지 않고 받기만 한다."""
    return (NABLA_INSTANCE_PREFIX + _INSTANCE_ILLEGAL.sub("_", str(agent_id)))[:64]


def gone_agent_name(ident: str) -> str:
    """지운 특화 에이전트나 팀의 이름. 남은 것은 id(또는 그 instance id)뿐이라 낱말로 읽는다 - `desk_helper` 는 `Desk helper`, `squad--shop_check` 는 `Shop check` 다
    (Chat 의 `wordsOfId`, agentNames.ts 와 같은 규칙)."""
    words = re.sub(r"[_-]+", " ", re.sub(r"^(?:team|squad)--", "", ident.removeprefix(NABLA_INSTANCE_PREFIX))).strip()
    return words[:1].upper() + words[1:] or ident


# ── 설정과 파일 자리 ──────────────────────────────────────────────────────────
def engine_dir() -> Path:
    """`<데이터 뿌리>/config/engine` - 연결 열쇠 파일과 기본 embed 비밀 파일의 폴더(이 계정만 여는 폴더로 만든다)."""
    return storage.root() / "config" / "engine"


def key_file() -> Path:
    return engine_dir() / "connection.key"


def embed_secret_file() -> Path:
    """embed 비밀 파일(계약 6) - `NABLA_EMBED_SECRET_FILE`(절대 경로) 또는 데이터 뿌리의 `config/engine/embed-secret`."""
    raw = (os.environ.get(EMBED_SECRET_ENV) or "").strip()
    if raw:
        path = Path(raw).expanduser()
        if path.is_absolute():
            return path
    return engine_dir() / "embed-secret"


def _custom_secret_file() -> bool:
    return bool((os.environ.get(EMBED_SECRET_ENV) or "").strip())


def origins() -> tuple[Optional[str], Optional[str], list[str]]:
    """(웹 출처, 서버 출처, 문제들) - 실행 중에 읽는다(빌드에 굽지 않는다, D648 3). 꼴이 틀린 값은 None 이고 문제에 까닭이 선다."""
    problems: list[str] = []
    web = _loopback_origin(os.environ.get(WEB_ORIGIN_ENV) or DEFAULT_WEB_ORIGIN)
    server = _loopback_origin(os.environ.get(SERVER_ORIGIN_ENV) or DEFAULT_SERVER_ORIGIN)
    if web is None:
        problems.append(f"{WEB_ORIGIN_ENV} must be a loopback origin such as {DEFAULT_WEB_ORIGIN}")
    if server is None:
        problems.append(f"{SERVER_ORIGIN_ENV} must be a loopback origin such as {DEFAULT_SERVER_ORIGIN}")
    if web and server and urlsplit(web).hostname != urlsplit(server).hostname:
        problems.append("The engine web and server origins must use the same host (127.0.0.1 for both)")
    return web, server, problems


def read_embed_secret() -> Optional[str]:
    """embed 비밀 - 64자리 16진수 한 줄이면 그 값, 없거나 꼴이 틀리면 None. 값은 어디에도 싣지 않는다."""
    try:
        with open(embed_secret_file(), "rb") as handle:
            raw = handle.read(_FILE_MAX + 1)
    except (OSError, ValueError):
        return None
    if len(raw) > _FILE_MAX:
        return None
    try:
        text = raw.decode("utf-8-sig").strip().lower()
    except UnicodeError:
        return None
    return text if _SECRET_HEX.fullmatch(text) else None


# ── 에이전트마다의 엔진 설정(`config/engine-agents.json`) ─────────────────────
def settings_path() -> Path:
    return storage.root() / "config" / SETTINGS_FILE


def _clean_setting(row: Any) -> dict[str, Any]:
    """한 에이전트의 설정. 옛 위임 값은 다른 설정을 고칠 때 보존만 한다(D929)."""
    row = row if isinstance(row, dict) else {}
    out: dict[str, Any] = {"enabled": row.get("enabled") is True}
    if isinstance(row.get("delegatable"), bool):
        out["delegatable"] = row["delegatable"]
    if row.get("ceiling") in CEILINGS:
        out["ceiling"] = row["ceiling"]
    if row.get("runtime_mode_ceiling") in RUNTIME_MODES:
        out["runtime_mode_ceiling"] = row["runtime_mode_ceiling"]
    if isinstance(row.get("base_agent"), str) and roster._ID_RE.fullmatch(row["base_agent"]):
        out["base_agent"] = row["base_agent"]
    elif row.get("base_agent_unbound") is True:
        out["base_agent_unbound"] = True
    return out


#: 설정 파일이 있는데 읽을 수 없을 때(깨짐 · 읽기 실패 · 모르는 판)의 거절 - 모든 에이전트가 꺼짐이고 쓰기는 그 파일을 덮지 않는다(R1 P1)
SETTINGS_UNREADABLE = "unreadable"
_SETTINGS_UNREADABLE_MESSAGE = ("Nabla could not read config/engine-agents.json, where the Use in chat switches live, "
                                "so every agent stays out of chat until it is fixed.")
_SETTINGS_UNREADABLE_HINT = "Fix or remove config/engine-agents.json, then try again"


def settings_state() -> tuple[dict[str, dict[str, Any]], Optional[str]]:
    """(에이전트 id → 설정, 문제). 파일이 없으면 처음 설치라 ({}, None) 이다. 있는데 읽을 수 없거나(읽기 실패 · 인코딩 · JSON) 이 판이 모르는 꼴(다른 `schema` ·
    `agents` 가 객체가 아님)이면 ({}, `SETTINGS_UNREADABLE`) 이다 - 처음 설치와 같은 빈 설정으로 읽으면 줄 없는 판의 기본이 켬인 설계 어시스턴트가 사람이 끈
    스위치를 넘어 다시 켜진다. 그 판은 목록 · 설계 도구에서 모두 꺼짐이고 까닭이 보이며, 쓰기는 거절된다(`_require_readable`)."""
    try:
        raw = atomic_io.read_bytes(settings_path())
    except FileNotFoundError:
        return {}, None
    except OSError:
        return {}, SETTINGS_UNREADABLE
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return {}, SETTINGS_UNREADABLE
    agents = doc.get("agents") if isinstance(doc, dict) and doc.get("schema") == SETTINGS_SCHEMA else None
    if not isinstance(agents, dict):
        return {}, SETTINGS_UNREADABLE
    return {aid: _clean_setting(row) for aid, row in agents.items() if is_listed_id(aid)}, None


def read_settings() -> dict[str, dict[str, Any]]:
    """에이전트 id → 설정. 파일이 없거나 읽을 수 없으면 빈 dict 다 - 읽을 수 없는 판을 가려야 하는 쪽(목록 · 쓰기)은 `settings_state` 를 쓴다."""
    return settings_state()[0]


def _settings_refusal() -> dict[str, str]:
    return _refusal("settings_unreadable", _SETTINGS_UNREADABLE_MESSAGE)


def _require_readable(problem: Optional[str]) -> None:
    """읽을 수 없는 설정 파일에는 쓰지 않는다 - 되살릴 수 있는 파일 · 더 새 판의 파일을 이 판의 한 줄로 덮지 않는다(사람이 고치거나 치운 뒤에 다시)."""
    if problem is not None:
        raise EngineError(409, "settings_unreadable", _SETTINGS_UNREADABLE_MESSAGE, _SETTINGS_UNREADABLE_HINT)


def settings_writable() -> None:
    """설정 파일에 지금 쓸 수 있는가 - 아니면 `write_setting` 과 같은 409. 여러 곳에 쓰는 일(에이전트 만들기)이 먼저 잰다."""
    _require_readable(settings_state()[1])


_UNSET = object()


#: 설계 어시스턴트(D650) · 팀의 줄 없는 판 - `Use in chat` 의 기본이 켬이다(특화 에이전트는 꺼짐)
ASSISTANT_DEFAULTS = {"enabled": True}

_settings_held = threading.local()


@contextmanager
def settings_lock():
    """복합 계정 변경의 읽기·쓰기·롤백도 일반 설정 쓰기와 같은 락을 지난다."""
    path = (settings_path().parent / "engine-agents.lock").resolve()
    held = getattr(_settings_held, "paths", None)
    if held is None:
        held = _settings_held.paths = set()
    if path in held:
        yield
        return
    with filelock.exclusive(path):
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)


def write_setting(agent_id: str, *, enabled: Any = _UNSET, delegatable: Any = _UNSET, ceiling: Any = _UNSET,
                  runtime_mode_ceiling: Any = _UNSET, base_agent: Any = _UNSET, base_agent_unbound: Any = _UNSET,
                  missing: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """한 에이전트의 설정을 고친다(준 칸만) - 읽고 고치고 쓰기를 파일 잠금 하나 안에서 한다. 쓰기는 `atomic_io` 다. 줄이 아직 없으면 그 에이전트의 줄 없는 판의 값
    (`missing` - 설계 어시스턴트는 `ASSISTANT_DEFAULTS`, 없으면 꺼짐 · 위임 불가)에서 시작한다 - 보내지 않은 칸은 지금 값 그대로다(D657)."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with settings_lock():
        current, problem = settings_state()
        _require_readable(problem)
        row = dict(current.get(agent_id) or {"enabled": False, **(missing or {})})
        for key, value in (("enabled", enabled), ("delegatable", delegatable), ("ceiling", ceiling),
                           ("runtime_mode_ceiling", runtime_mode_ceiling), ("base_agent", base_agent)):
            if value is _UNSET:
                continue
            if value is None:
                row.pop(key, None)
            else:
                row[key] = value
                if key == "base_agent":
                    row.pop("base_agent_unbound", None)
        if base_agent_unbound is not _UNSET:
            if base_agent_unbound is True:
                row.pop("base_agent", None)
                row["base_agent_unbound"] = True
            else:
                row.pop("base_agent_unbound", None)
        row["updated_at"] = _now()
        current[agent_id] = row
        atomic_io.write_json(path, {"schema": SETTINGS_SCHEMA, "agents": {aid: current[aid] for aid in sorted(current)}})
    return _clean_setting(row)


def forget_setting(agent_id: str) -> None:
    """지운 에이전트의 설정을 걷는다 - 같은 id 로 다시 만든 편이 옛 스위치를 물려받지 않게(`chat_yolo.forget` 과 같은 까닭). 읽을 수 없는 파일이면 409 다 -
    `roster.delete_agent` 는 편보다 먼저 이것을 부르고, 실패하면 편을 지우지 않는다(A/P3)."""
    path = settings_path()
    if not path.exists():
        return
    with settings_lock():
        current, problem = settings_state()
        _require_readable(problem)
        if current.pop(agent_id, None) is not None:
            atomic_io.write_json(path, {"schema": SETTINGS_SCHEMA, "agents": {aid: current[aid] for aid in sorted(current)}})


# ── 목록(4.1) ─────────────────────────────────────────────────────────────────
@dataclass
class EngineAgent:
    """목록의 한 줄과 그 판정에 쓴 재료. `summary` 가 계약 4.1 의 꼴이고 나머지는 오버레이 · 비용 문 · 화면 설명이 다시 읽는다."""
    doc: dict[str, Any]
    summary: dict[str, Any]
    ceiling: Optional[str] = None                 # Nabla 의 권한 어휘(plan · research · edits · full)
    soul: Optional[str] = None
    skills: list[str] = field(default_factory=list)
    disallowed: list[str] = field(default_factory=list)
    structural: Optional[dict[str, str]] = None   # 켜기로 풀리지 않는 거절(격리 · 기반 · 칸 · 계정 · 모델 · 충돌)
    notes: list[str] = field(default_factory=list)
    instructions: str = ""
    assistant: Any = None                         # 설계 어시스턴트의 줄이면 이음매가 낸 `EngineProfile`(D650), 특화 에이전트면 None
    apps: list = field(default_factory=list)      # Chat 의 앱 중계가 실을 앱의 판 `[[앱, 세대], ...]`(`chat_engine_apps.live_apps`, D661) - 비면 중계가 없다
    mcp_servers: dict[str, dict[str, Any]] = field(default_factory=dict)  # `registry/mcp.json` 의 비밀 없는 로컬 stdio MCP 서버 오버레이
    team: Optional[dict[str, Any]] = None        # 팀의 리더 줄이면 그 팀의 지휘 절 재료(`chat_engine_leads`), 아니면 None
    tools: Optional[list[dict[str, Any]]] = None  # 이 PC 의 모델로 도는 편이면 함수로 실을 Studio 도구(`chat_local_agents.attach`), 아니면 None
    read_only: Optional[bool] = None             # Nabla 가 띄우는 하네스로 도는 편이면 읽는 도구만 남기는가(`chat_harness_agents`), 다른 기반은 None

    account_id: Optional[str] = None
    account_name: Optional[str] = None
    own: Optional[EngineAgent] = None            # 한도가 풀릴 때까지 다른 계정으로 도는 편이면 제 모습(`chat_next_plan`, D849)
    own_until: Optional[str] = None              # 제 계정으로 돌아가는 때

    @property
    def refusal(self) -> Optional[dict[str, str]]:
        return self.summary.get("refusal")

    @property
    def agent_id(self) -> str:
        return self.summary["agentId"]


def account_version(agent: str, driver: Optional[str], account: Optional[str], home: Optional[str]) -> str:
    """같은 드라이버의 계정 전환과 같은 등록의 폴더 재연결도 구분한다. 브라우저에는 지문만 준다."""
    binding = json.dumps([agent, driver, account, home], separators=(",", ":"))
    return hashlib.sha256(binding.encode("utf-8")).hexdigest()


def account_label(base: dict[str, Any]) -> str:
    from backend.accounts import names

    return _text(names.title(base), 120) or "Default account"


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _vendor_of(doc: Optional[dict[str, Any]]) -> Optional[str]:
    if not isinstance(doc, dict) or doc.get("runtime") not in (None, "cli"):
        return None
    from backend.accounts import store as accounts

    try:
        return accounts.vendor_of(doc)
    except Exception:  # noqa: BLE001 - 벤더를 모르면 지원하지 않는 기반이다(넓히지 않는다)
        return None


def _driver_of(doc: Optional[dict[str, Any]]) -> Optional[str]:
    """이 등록의 CLI 를 돌리는 엔진 드라이버 - Chat 이 특화 에이전트의 기반으로 쓰지 않는 것이면 None."""
    from backend import chat_harness_agents

    vendor = _vendor_of(doc)
    return (DRIVERS.get(vendor) or HARNESS_BASE_DRIVERS.get(vendor) if vendor else None) or chat_harness_agents.driver_of(doc)


def _bases_on(vendors: dict[str, str]) -> dict[str, str]:
    bases = {doc["id"]: _vendor_of(doc) for doc in roster.list_agents() if roster.agent_class(doc) == roster.BASE and doc.get("enabled") is not False}
    return {ident: vendor for ident, vendor in bases.items() if vendor in vendors}


def build_bases() -> dict[str, str]:
    """새 특화 에이전트의 바탕이 되는 기본 에이전트 → 카드의 `provider`. 구독으로 도는 Claude Code 와 Codex 뿐이다 - 쓴 만큼 돈이 나가는 API 는 사람이 청할 때만 쓴다."""
    return _bases_on(DRIVERS)


def spare_bases() -> dict[str, str]:
    """`build_bases` 로 지을 수 없을 때만 Nabla 가 스스로 고르는 바탕(Antigravity, D847). 사람이 이름을 대면 언제든 쓴다."""
    return _bases_on(HARNESS_BASE_DRIVERS)


def harnesses_here(*, check: bool = True) -> list[str]:
    """켜져 있는 설치된 에이전트의 벤더들 - 일하는 방식의 표(`expertise.ways`, D905)가 여기서 되는 것만 말하게 거른다. `check` 면 이 PC 에 깔린 것만이고, 하나도 못 찾으면 켜진 것 전부다
    (다른 컴퓨터의 답을 읽는 화면이나 갓 깐 PC 에서 방식이 통째로 사라지지 않게). 벤더 명령은 띄우지 않는다."""
    from backend import agent_status

    on = [(vendor, doc) for doc in roster.list_agents() if roster.agent_class(doc) == roster.BASE and doc.get("enabled") is not False and (vendor := _vendor_of(doc))]
    here = [vendor for vendor, doc in on if agent_status.installation(doc, cached_only=True, entry=roster.declared_entry(doc))[0] is not False] if check else []
    return sorted(set(here or [vendor for vendor, _ in on]))


def _base_of(doc: dict[str, Any], setting: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    """이 편이 도는 기반 등록(계정)과 거절. v2 는 바인딩(`config/agent-bindings`), v1 은 Agent Hub 가 고른 기반(`config/engine-agents.json` 의 `base_agent`) 또는
    그 편 자신(모델 행과 `engine.env` 의 계정 폴더를 그대로 쓴다)이다."""
    if roster.is_custom_spec(doc):
        from backend import agent_bindings, agent_specs

        binding = agent_bindings.get(doc.get("id"))
        if binding is None:
            return None, _refusal("unsupported_base", "This agent has no account on this computer yet. Choose one in Studio.")
        base, problems = agent_specs.check_binding(doc, binding["base_agent"])
        if problems:
            return None, _refusal("unsupported_base", problems[0])
        return base, None
    if setting.get("base_agent_unbound") is True:
        return None, _refusal("unsupported_base", "This agent has no account selected. Choose one in Agent Hub.")
    base_id = setting.get("base_agent")
    if not base_id:
        return doc, None
    base = roster.agent_in_scope(base_id)
    if base is None or roster.agent_class(base) != roster.BASE:
        return None, _refusal("unsupported_base", "The installed agent this agent was built on is gone. Build the agent again in Agent Hub.")
    if base.get("enabled") is False:
        return None, _refusal("unsupported_base", "The installed agent this agent runs on is turned off. Turn it on in Agent Hub.")
    if (base.get("engine") or {}).get("model_id") != (doc.get("engine") or {}).get("model_id"):
        return None, _refusal("unsupported_base", "The installed agent this agent was built on now runs a different harness.")
    return base, None


def _is_reserved_mcp_name(name: str) -> bool:
    return name.lower().startswith(_RESERVED_OVERLAY_MCP_PREFIXES)


def _registry_mcp_map() -> dict[str, dict[str, Any]]:
    """`registry/mcp.json` 의 서버 표(id → 문서). 파일이 없거나 깨졌으면 빈 표다 — 선택 꾸러미(`backend.mcp`)를 import 하지 않는다."""
    path = storage.registry_dir() / "mcp.json"
    if not path.is_file():
        return {}
    try:
        rows = json.loads(atomic_io.read_text(path))
    except (OSError, ValueError):
        return {}
    if not isinstance(rows, list):
        return {}
    return {str(r["id"]).strip(): r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].strip()}


def _overlay_mcp_entry(row: Any) -> Optional[dict[str, Any]]:
    """`registry/mcp.json` 행 하나 → 계약 4.2 의 stdio `mcpServers` 항목. 활성화 · stdio · 비밀 없음 · 허용된 env 만 통과한다."""
    if not isinstance(row, dict) or row.get("enabled") is False:
        return None
    sid = str(row.get("id") or "").strip()
    if not sid or not _OVERLAY_MCP_NAME_RE.fullmatch(sid) or _is_reserved_mcp_name(sid):
        return None
    if str(row.get("transport") or "stdio").strip().lower() != "stdio":
        return None
    command = row.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    args = row.get("args")
    if args is None:
        args = []
    if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
        return None
    if row.get("secret_env"):
        return None
    raw_env = row.get("env")
    if raw_env is None:
        raw_env = {}
    if not isinstance(raw_env, dict):
        return None
    env: dict[str, str] = {}
    for k, v in raw_env.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return None
        pattern = _OVERLAY_MCP_ENV.get(k)
        if pattern is None or not pattern.fullmatch(v):
            return None
        env[k] = v
    return {"type": "stdio", "command": command.strip(), "args": list(args), "env": env}


def _overlay_mcp_servers(doc: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """에이전트의 `harness.mcp` 가운데 Chat 오버레이에 실을 수 있는 서버와 못 싣는 id 목록."""
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    raw = harness.get("mcp") or []
    try:
        custom = builder_library.resolve(doc.get("studioToolIds", []))
    except ValueError:
        return {}, ["studioToolIds"]
    if not raw and not custom:
        return {}, []
    if not isinstance(raw, list) or len(custom) + len(raw) > MAX_OVERLAY_MCP:
        return {}, ["mcp"]
    catalog = _registry_mcp_map()
    resolved: dict[str, dict[str, Any]] = {}
    unresolved: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            unresolved.append(str(item))
            continue
        sid = item.strip()
        entry = _overlay_mcp_entry(catalog.get(sid))
        if entry is None:
            unresolved.append(sid)
        else:
            resolved[sid] = entry
    for tool in custom:
        name = tool.get("serverId") or "studio_" + tool["id"]
        if name in resolved:
            unresolved.append(name)
        elif tool.get("serverId"):
            # 편집한 문서가 같은 이름의 다른 로컬 프로그램에 권한을 주지 않게 한다.
            entry = _overlay_mcp_entry(catalog.get(name))
            expected = builder_library.preset_server(name, tool["title"], tool["template"])
            if entry and entry == _overlay_mcp_entry(expected):
                resolved[name] = entry
            else:
                unresolved.append(name)
        else:
            resolved[name] = builder_templates.server(tool)
    return resolved, unresolved


def _unsupported(doc: dict[str, Any], vendor: Optional[str]) -> tuple[list[str], list[str]]:
    """(엔진이 이 단계에서 싣지 못하는 칸의 이름, 오버레이가 막을 도구). 막을 도구는 동적 워크플로 끔(D130)의 Claude 판 - 자식 에이전트 도구를 뺀다."""
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    fields: list[str] = []
    disallowed: list[str] = []
    if harness.get("mcp") or doc.get("studioToolIds"):
        _, unresolved_mcp = _overlay_mcp_servers(doc)
        if unresolved_mcp:
            fields.append("MCP servers")
    if harness.get("repository_bundles"):
        fields.append("Repository bundles")
    if harness.get("raw"):
        fields.append("raw messages")
    if harness.get("fallback_models"):
        fields.append("fallback models")
    workflow = harness.get("dynamic_workflow")
    if workflow is True or workflow == "on":                 # `single.dynamic_workflow_on` 이 켬으로 읽는 두 값
        fields.append("dynamic workflow")
    elif workflow == "off":
        if vendor == "claude":
            disallowed += ["Agent", "Workflow"]              # `claude_cli` 의 팬아웃 끔과 같은 두 규칙 이름
        else:
            fields.append("dynamic workflow off")
    if doc.get("schema") == roster.SPEC_VERSION:
        if harness.get("soul_mode") == "replace":
            fields.append("replacing the harness instructions")
        if (harness.get("base_layer") or "clean") != "inherit":
            fields.append("the clean base layer")
        rules = harness.get("tool_rules") if isinstance(harness.get("tool_rules"), dict) else {}
        if rules.get("allow") or rules.get("deny"):
            fields.append("tool rules")
        for key, label in (("harness_plugins", "harness plugins"), ("hooks", "hooks"), ("subagents", "subagents"),
                           ("fanout_limits", "fan-out limits")):
            if harness.get(key):
                fields.append(label)
    return fields, disallowed


def _read_only_tools(disallowed: list[str], ceiling: Optional[str], vendor: Optional[str]) -> list[str]:
    """막을 도구에 읽기 전용 상한의 편집 · 셸 도구(`READ_ONLY_TOOLS`)를 더한다 - 상한이 plan · research 인 Claude 편만이다. 이름이 Claude Code 의 것이라 Codex 에는
    싣지 않는다(계약 9a - 엔진이 Codex 에 적용하지 않는다. Codex 의 읽기 전용은 런타임 모드의 몫이다). 판(`_fingerprint`)이 이 목록을 품으므로 목록이 바뀌면 판도 바뀐다."""
    from backend import permissions

    if ceiling not in permissions.READ_ONLY or vendor != "claude":
        return disallowed
    return list(dict.fromkeys([*disallowed, *READ_ONLY_TOOLS]))


def _home_of(source: dict[str, Any], vendor: str) -> tuple[Optional[str], Optional[dict[str, str]]]:
    """계정 폴더(D173) - 기반 등록이 고른 `CLAUDE_CONFIG_DIR` · `CODEX_HOME`. 고른 폴더가 없으면 None(드라이버 기본). 등록이 망가졌으면 거절이다 - 다른 계정으로
    조용히 돌지 않는다."""
    from backend.accounts import store as accounts

    try:
        env = accounts.launch_env(source, vendor)
    except (ValueError, OSError, TypeError, AttributeError):
        return None, _refusal("account_unavailable", "This agent's account folder is not usable. Reconnect the account in Agent Hub.")
    home = env.get(accounts.ENV_NAMES[vendor]) if isinstance(env, dict) else None
    return (home if isinstance(home, str) and home else None), None


def _ended_model(doc: dict[str, Any], row: Optional[dict[str, Any]]) -> Optional[dict[str, str]]:
    """이 편이 부를 모델이 이미 은퇴했으면 모델 이름과 끝난 날이 든 거절, 아니면 None(`availability.agent_ended_model`)."""
    from backend import availability

    if (ended := availability.agent_ended_model(doc, row)) is None:
        return None
    return _refusal("model_unavailable", f"This agent's model, {ended[0]}, ended on {ended[1].isoformat()}. Choose another model for the agent in Agent Hub.")


def _model_of(doc: dict[str, Any], row: Optional[dict[str, Any]]) -> tuple[Optional[str], Optional[dict[str, str]]]:
    """엔진 모델 이름 - 이 편의 `engine.submodel` 을 모델 카탈로그로 투영한 행(`roster.model_rows`)의 목록에서 찾는다. 없으면 None(instance 기본). 카탈로그가 모르거나
    은퇴로 표시한 이름이면 거절이다 - 엔진이 다른 모델로 조용히 돌지 않게."""
    from backend import default_model

    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    sub = engine.get("submodel")
    if not isinstance(sub, str) or sub.strip() in ("", default_model.AGENT_DEFAULT) or engine.get("model_source") == "cli":
        return None, None
    if (ended := _ended_model(doc, row)) is not None:
        return None, ended
    names = row.get("submodels") if isinstance(row, dict) and isinstance(row.get("submodels"), list) else []
    retired = row.get("retire_after") if isinstance(row, dict) and isinstance(row.get("retire_after"), dict) else {}
    if sub not in names or sub in retired or not _SLUG_RE.fullmatch(sub):
        return None, _refusal("model_unavailable", "This agent's model is not in the model catalog for its base any more. "
                                                   "Choose another model for the agent in Agent Hub.")
    return sub, None


def _effort_of(doc: dict[str, Any], row: Optional[dict[str, Any]], model: Optional[str], notes: list[str]) -> Optional[str]:
    """강도 - 그 모델의 강도 목록(`submodel_efforts`, 모델이 없으면 행의 공통 `efforts`)에 있을 때만. 없는 값은 엔진 기본으로 두고 화면 설명에 적는다."""
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    effort = harness.get("effort")
    if not isinstance(effort, str) or not effort:
        return None
    row = row if isinstance(row, dict) else {}
    per_model = row.get("submodel_efforts") if isinstance(row.get("submodel_efforts"), dict) else {}
    levels = per_model.get(model) if model and isinstance(per_model.get(model), list) else row.get("efforts")
    if isinstance(levels, list) and effort in levels:
        return effort
    notes.append(f"The effort '{effort[:40]}' is not one of this model's effort levels, so chat uses the model's default effort.")
    return None


def _runs_as(doc: dict[str, Any], row: Optional[dict[str, Any]], driver: Optional[str], notes: list[str]) -> tuple[Optional[str], Optional[str], Optional[dict[str, str]]]:
    """이 편이 Chat 에서 도는 (모델, 강도, 거절) - 모델을 부르는 말은 그 기반의 엔진 드라이버가 아는 것이다."""
    if driver in HARNESS_BASE_DRIVERS.values():
        from backend import chat_harness_agents

        return (*chat_harness_agents.chat_choice(doc, row, notes), None)
    model, why = _model_of(doc, row)
    return model, _effort_of(doc, row, model, notes), why


def read_only_refusal(driver: Optional[str], ceiling: Optional[str]) -> Optional[dict[str, str]]:
    """읽기 전용 상한(plan · research)을 걸 수 없는 드라이버(`READ_ONLY_REFUSED_DRIVERS`)면 그 거절 - 상한을 버리고 넓게 돌지 않는다."""
    from backend import permissions

    if driver not in READ_ONLY_REFUSED_DRIVERS or ceiling not in permissions.READ_ONLY:
        return None
    name = BASIC_NAMES.get(driver, driver)
    return _refusal("unsupported_ceiling", f"Chat can't hold an agent on {name} to read-only access ({ceiling}), and Nabla does not run it "
                                           "with more. Let it edit files to use it in chat.")


def _ceiling_of(doc: dict[str, Any], setting: dict[str, Any]) -> Optional[str]:
    """권한 상한 - 정의의 상한(`roster.permission_ceiling`, v2 의 `harness.permission`)과 Agent Hub 가 둔 상한 가운데 좁은 쪽(`permissions.within`)."""
    from backend import permissions

    declared, chosen = roster.permission_ceiling(doc), setting.get("ceiling")
    if declared and chosen:
        return permissions.within(chosen, declared)
    return declared or chosen


def _narrower_mode(*modes: Optional[str]) -> Optional[str]:
    picked: Optional[str] = None
    for mode in modes:
        if mode in _MODE_RANK and (picked is None or _MODE_RANK[mode] < _MODE_RANK[picked]):
            picked = mode
    return picked


def _runtime_mode_ceiling_of(ceiling: Optional[str], setting: dict[str, Any]) -> Optional[str]:
    """엔진 런타임 모드 상한 - Nabla 권한 상한의 모드와 설정의 `runtime_mode_ceiling` 가운데 좁은 쪽."""
    base_mode = CEILING_MODES.get(ceiling) if ceiling else None
    return _narrower_mode(base_mode, setting.get("runtime_mode_ceiling"))


def _resolve_ceiling_pair(ceiling: Any, mode_ceiling: Any) -> tuple[Optional[str], Optional[str]]:
    if ceiling is not None and ceiling not in CEILINGS:
        raise _invalid("permissionCeiling must be plan, research, edits or full")
    if mode_ceiling is not None and mode_ceiling not in RUNTIME_MODES:
        raise _invalid("runtimeModeCeiling must be one of " + ", ".join(RUNTIME_MODES))
    if ceiling is None and mode_ceiling is not None:
        ceiling = RUNTIME_MODE_CEILINGS[mode_ceiling]
    if ceiling is not None and mode_ceiling is not None:
        if _MODE_RANK[mode_ceiling] > _MODE_RANK[CEILING_MODES[ceiling]]:
            raise _invalid(f"runtimeModeCeiling {mode_ceiling} exceeds permissionCeiling {ceiling}")
        stored_mode = mode_ceiling if mode_ceiling != CEILING_MODES[ceiling] else None
    else:
        stored_mode = None
    return ceiling, stored_mode


def _soul_text(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    from backend import safepath
    from backend.executor import prompt_composer

    path = safepath.child(storage.registry_dir() / "souls", name)
    return prompt_composer._read(path) if path is not None else None


def _skill_reader(name: str) -> Optional[str]:
    from backend import safepath
    from backend.executor import prompt_composer

    path = safepath.child(storage.registry_dir() / "skills", name)
    return prompt_composer._read(path) if path is not None else None


def redact_secrets(text: str) -> str:
    """오버레이 글의 비밀 꼴을 `<redacted>` 로 바꾼다(계약 4.2 - 지침은 비밀을 싣지 않는다). 이름이 키 · 비밀인 칸의 값도 가린다."""
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(REDACTED, out)
    return _KEY_VALUE.sub(lambda match: match.group(1) + REDACTED, out)


@functools.lru_cache(maxsize=256)
def _redacted_instructions(text: str) -> str:
    """지침의 비밀 꼴을 가린다. 고치지 않은 에이전트의 지침은 늘 같은 글이라, 목록을 지을 때마다 다시 훑지 않는다."""
    return redact_secrets(text)


def _takes(row: dict[str, Any]) -> str:
    """코드로 만든 도구가 받는 것 - 정의를 읽지 않고도 바로 부르게 한다."""
    if not row.get("inputs"):
        return ""
    return " (" + ", ".join(f"{item['name']}{'' if item['required'] else '?'}: {item['kind']}" for item in row["inputs"]) + ")"


def _instructions(item: EngineAgent) -> str:
    """오버레이의 지침 - soul 절 다음 에이전트 스킬 절(노드 스킬은 없다 - 엔진 턴은 배역이 없다). 상한과 빠진 스킬의 말은 `prompt_composer` 와 같다.
    설계 어시스턴트의 줄은 이음매가 낸 지침 그대로다(비밀 꼴만 가린다)."""
    from backend.executor import prompt_composer

    if item.assistant is not None:
        return _redacted_instructions(str(item.assistant.instructions or "").strip())
    parts: list[str] = []
    soul = _soul_text(item.soul)
    if soul:
        parts.append(f"## 성향 (Soul)\n{soul.strip()}")
    agent_parts, _, dropped = prompt_composer.skill_plan({"agent_skills": list(item.skills)}, _skill_reader)
    parts += [f"## 에이전트 스킬 (Agent skill: {name})\n{body.strip()}" for name, body in agent_parts]
    if dropped:
        parts.append("## 싣지 못한 스킬\n"
                     f"이 세션의 스킬 합산 상한({prompt_composer.SKILL_BUDGET_CHARS:,}자)을 넘어 본문을 싣지 못한 에이전트 스킬: "
                     + ", ".join(dropped) + " — 본문을 본 적 없는 스킬의 절차를 지어내지 마라.")
        item.notes.append("Some skills do not fit the skill budget and are left out: " + ", ".join(dropped))
    from backend import studio_tools
    attached = studio_tools.for_agent(item.agent_id) if item.tools is None else []
    if attached:
        parts.append("## Studio 도구\nnabla_tools_read로 최신 정의와 판을 확인하고 nabla_tools_call로 호출한다.\n"
                     + "\n".join(f"- {row['id']}: {row['description']}{_takes(row)}" for row in attached))
    if item.team is not None:
        from backend import chat_engine_leads

        parts += chat_engine_leads.instruction_parts(item.team)
    return _redacted_instructions("\n\n".join(parts).strip())


def _build(doc: dict[str, Any], setting: dict[str, Any], rows: dict[str, dict[str, Any]]) -> EngineAgent:
    """로스터의 커스텀 편 하나 → 목록의 한 줄. 거절은 첫 것 하나만 싣는다(모델이 모두 은퇴한 행 → 격리 → 기반 → 칸 → 계정 → 모델 순). Nabla 가 띄우는 하네스로 도는 편은
    이 PC 에서 그 하네스를 시작할 수 없는 까닭이 맨 뒤다(`chat_harness_agents`)."""
    from backend import availability, chat_harness_agents, chat_local_agents
    from backend.executor.adapters.isolation import ISOLATED

    if (local := chat_local_agents.build(doc, setting, rows)) is not None:
        return local
    aid = str(doc["id"])
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    notes: list[str] = []
    model_id = (doc.get("engine") or {}).get("model_id") if isinstance(doc.get("engine"), dict) else None
    row = rows.get(model_id) if isinstance(model_id, str) else None
    # 모델이 모두 은퇴한 행의 편은 격리나 기반을 고쳐도 돌지 못한다 - 끝난 날이 먼저다
    structural = _ended_model(doc, row) if row is not None and availability.row_ended(row) else None
    isolated = (doc.get("harness_mode") == ISOLATED if doc.get("schema") == roster.SPEC_VERSION
                else roster.default_harness_mode(doc) == ISOLATED)
    if structural is None and isolated:
        structural = _refusal("isolated_harness", "This agent runs in an isolated harness, and Nabla never turns isolation off. "
                                                  "Build an agent that inherits its harness in Agent Hub to use it in chat.")
    base, why = _base_of(doc, setting)
    vendor = _vendor_of(base) if base is not None else None
    driver = _driver_of(base)
    if structural is None and why is not None:
        structural = why
    if structural is None and driver is None:
        label = {"kimi": "Kimi", "grok": "Grok Build", "gemini": "Gemini", "cursor": "Cursor"}.get(vendor or "")
        structural = _refusal("unsupported_base", "Chat runs agents built on Claude Code, Codex, Antigravity, DeepSeek or a local model. "
                                                  + (f"This agent runs on {label}." if label else "This agent's model is none of these."))
    fields, disallowed = _unsupported(doc, vendor)
    if structural is None and fields:
        structural = _refusal("unsupported_fields", "Chat cannot use this agent's " + ", ".join(fields)
                                                    + " yet, and Nabla does not run an agent without them.")
    home = None
    if base is not None and vendor in DRIVERS:
        home, why = _home_of(base, vendor)
        if structural is None and why is not None:
            structural = why
    model, effort, why = _runs_as(doc, row, driver, notes)
    structural = structural or why
    ceiling = _ceiling_of(doc, setting)
    if structural is None:
        structural = read_only_refusal(driver, ceiling)
    disallowed = _read_only_tools(disallowed, ceiling, vendor)
    on_harness = chat_harness_agents.harness_of(base) if driver == chat_harness_agents.DRIVER else None
    enabled = setting.get("enabled") is True
    refusal = structural
    if refusal is None and doc.get("enabled") is False:
        refusal = _refusal("disabled", "This agent is turned off in Agent Hub.")
    if refusal is None and not enabled:
        refusal = _refusal("disabled", "Turn on Use in chat for this agent in Agent Hub to use it in chat.")
    if refusal is None and on_harness is not None:
        refusal = chat_harness_agents.setup_refusal(base)
    skills = [s for s in (harness.get("skills") or []) if isinstance(s, str)][:MAX_SKILLS]
    summary = {
        "agentId": aid, "instanceId": instance_id(aid), "name": _text(doc.get("name"), 120) or aid,
        "description": _text(doc.get("description"), 300),
        **{key: doc[key] for key in builder_templates.PROFILE_KEYS if isinstance(doc.get(key), str)},
        "accentColor": None,
        "baseDriver": driver, "homePath": home, "model": model, "modelLabel": None, "allowedModels": [model] if model else [], "effort": effort,
        "runtimeModeCeiling": _runtime_mode_ceiling_of(ceiling, setting),
        "memoryReadOnly": _memory_read_only(ceiling),
        # 옛 엔진도 읽는 결과다. 사람의 API 키를 쓰는 하네스에는 맡기지 않는다(D880).
        "delegatable": refusal is None and not chat_harness_agents.on_your_key(on_harness),
        "enabled": enabled, "builtIn": False, "revision": 0, "refusal": refusal,
        **(chat_harness_agents.fields(on_harness, row, model) if on_harness is not None else {}),
    }
    soul = harness.get("soul") if isinstance(harness.get("soul"), str) and harness.get("soul") else None
    resolved_mcp, unresolved_mcp = _overlay_mcp_servers(doc)
    return EngineAgent(doc=doc, summary=summary, ceiling=ceiling, soul=soul, skills=skills, disallowed=disallowed,
                       structural=structural, notes=notes, mcp_servers=resolved_mcp if not unresolved_mcp else {},
                       account_id=(base or {}).get("id"), account_name=account_label(base) if base and base is not doc else "Default account",
                       read_only=chat_harness_agents.reads_only(ceiling) if on_harness is not None else None)


def _claude_row(rows: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    """이 카탈로그의 Claude Code 구독 행(설계 어시스턴트가 엔진에서 도는 기반, D649 · D650) - CLI 하네스 `claude-code` 이고 구독 인증인 첫 행. 없으면 None."""
    for row in rows.values():
        catalog = row.get("catalog") if isinstance(row.get("catalog"), dict) else {}
        if row.get("interface") == "cli" and catalog.get("harness") == "claude-code" and catalog.get("auth_type") == "subscription":
            return row
    return None


def _assistant_model(preferred: Any, row: dict[str, Any]) -> Optional[str]:
    """설계 어시스턴트의 엔진 모델 - 설정의 이름이 그 행이 아는(은퇴하지 않은) Claude 모델이면 그것, 아니면 그 행의 카탈로그 기본(`default_model.catalog_default`,
    없으면 행의 실행 기본). 그것도 그 행의 이름이 아니면 None(엔진 instance 의 기본)."""
    from backend import default_model

    names = [s for s in (row.get("submodels") or []) if isinstance(s, str) and _SLUG_RE.fullmatch(s)]
    retired = row.get("retire_after") if isinstance(row.get("retire_after"), dict) else {}
    live = [s for s in names if s not in retired]
    if isinstance(preferred, str) and preferred in live:
        return preferred
    for fallback in (default_model.catalog_default(row)[0], default_model.running_default(row)):
        if fallback in live:
            return fallback
    return None


def _assistant_agent(settings: dict[str, dict[str, Any]], rows: dict[str, dict[str, Any]], problem: Optional[str] = None) -> Optional[EngineAgent]:
    """설계 어시스턴트의 줄(D650) - 이음매가 프로세스 안 공급자의 꼴을 낼 때만이다(없으면 None, 목록에 흔적이 없다). 위임은 늘 꺼짐이고 `Use in chat` 의 기본은
    켬이다(이 PC 의 설정에 줄이 없으면). 기반 행이 없으면 켜기로 풀리지 않는 거절, 꺼진 어시스턴트 · 꺼진 `Use in chat` 은 `disabled` 다. 설정 파일을 읽을 수
    없으면(`problem`) 줄이 없는 판이 아니라 꺼짐이고 거절은 `settings_unreadable` 이다 - 사람이 끈 스위치가 파일이 깨졌다고 켜지지 않는다(R1 P1)."""
    from backend import design_assistant

    profile = design_assistant.engine_profile()
    if profile is None or not isinstance(profile.agent_id, str) or not roster._ID_RE.fullmatch(profile.agent_id):
        return None
    aid = profile.agent_id
    setting = settings.get(aid)
    enabled = False if problem is not None else ASSISTANT_DEFAULTS["enabled"] if setting is None else setting.get("enabled") is True
    notes: list[str] = []
    home: Optional[str] = None
    if profile.base_driver == DRIVERS["codex"]:
        # D673 - 공급자가 고정한 모델로 Codex 위에서 돈다(Nabla 의 모델 중계). 이름은 카탈로그로 다시 재지 않는다 - 모델 · 강도 · 홈은 공급자의 것이다
        model = profile.model if isinstance(profile.model, str) and _SLUG_RE.fullmatch(profile.model) else None
        effort = profile.effort
        home = profile.home_path if isinstance(profile.home_path, str) and profile.home_path else None
        structural = None if model is not None and home is not None else _refusal(
            "model_unavailable", f"{profile.name}'s model is missing from this computer's model catalog, so {profile.name} can't run in Chat.")
    else:
        row = _claude_row(rows)
        structural = None if row is not None else _refusal(
            "unsupported_base", f"Chat runs {profile.name} on Claude Code, and this computer's model catalog has no Claude Code subscription.")
        model = _assistant_model(profile.model, row) if row is not None else None
        effort = _effort_of({"harness": {"effort": profile.effort}}, row, model, notes) if row is not None and profile.effort else None
    ceiling = profile.ceiling if profile.ceiling in CEILING_MODES else "plan"
    assistant_off = profile.refusal if isinstance(profile.refusal, dict) and profile.refusal.get("code") else None
    refusal = structural or (_refusal(str(assistant_off["code"]), str(assistant_off.get("message") or "")) if assistant_off else None)
    if refusal is None and problem is not None:
        refusal = _settings_refusal()
    if refusal is None and not enabled:
        refusal = _refusal("disabled", f"Turn on Use in chat for {profile.name} to use it in chat.")
    model_label = _text(getattr(profile, "model_label", None), 60) or None
    summary = {
        "agentId": aid, "instanceId": instance_id(aid), "name": _text(profile.name, 120) or aid, "description": _text(profile.description, 300),
        "accentColor": None, "baseDriver": profile.base_driver if profile.base_driver in DRIVERS.values() else ASSISTANT_DRIVER,
        "homePath": home, "model": model, "modelLabel": model_label, "allowedModels": [model] if model else [],
        "effort": effort, "runtimeModeCeiling": CEILING_MODES[ceiling],
        "memoryReadOnly": _memory_read_only(ceiling),
        "delegatable": False, "enabled": enabled, "builtIn": True,
        "revision": 0, "refusal": refusal,
    }
    return EngineAgent(doc={"id": aid}, summary=summary, ceiling=ceiling, disallowed=[str(t) for t in profile.disallowed_tools],
                       structural=structural, notes=notes, assistant=profile)


def _memory_read_only(ceiling: Optional[str]) -> bool:
    """특화 에이전트 · 어시스턴트 · Chat 팀 리드의 유효 메모리 읽기 전용 여부 — `memory_caller` 와 같은 매핑이다.
    `ceiling is None` 은 상한이 없는(쓰기 가능) 정상 설정이므로 `access_for_permission(None)` 과 같이 False 다."""
    from backend.memory import keys as memory_keys

    return memory_keys.access_for_permission(ceiling) == "read"


def _fingerprint(item: EngineAgent) -> str:
    """이 편이 엔진에 주는 모든 것의 지문 - 요약 칸 · 지침 글 · 막는 도구 · 앱의 판. soul · 스킬 파일만 고쳐도, 앱을 잇거나 끄거나 지워도 판이 바뀐다(엔진의 오버레이
    캐시가 풀린다 - D661 3). 앱의 판은 비밀이 없는 앱 id 와 세대뿐이고, 앱이 없는 편의 지문은 앱의 판이 생기기 전과 같은 바이트다. 팀장의 이름(`leadName`)과 팀의 얼굴들(`faces`)은
    목록에만 보이는 칸이라 뺀다 - 이름이나 얼굴을 바꿨다고 도는 팀 대화를 다시 열지 않는다(D884)."""
    view = {key: value for key, value in item.summary.items() if key not in ("revision", "leadName", "faces")}
    doc: dict[str, Any] = {"summary": view, "instructions": item.instructions, "disallowed": item.disallowed}
    if item.apps:
        doc["apps"] = item.apps
    if item.mcp_servers:
        doc["mcp_servers"] = item.mcp_servers
    if item.tools:
        doc["tools"] = item.tools
    if item.read_only is not None:                    # plan · research 와 "늘 묻는다" 는 엔진의 모드가 같다 - 바꾸면 도는 세션을 새로 열어야 한다
        doc["read_only"] = item.read_only
    data = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@read_scope.scoped
def engine_agents(*, include_teams: bool = True) -> list[EngineAgent]:
    """특화 에이전트 전부 - 설치된 설계 어시스턴트(D650)가 맨 앞이고, 로스터의 커스텀 편(v1 · v2)마다 한 줄, 로스터 순서 그대로. 같은 instance id 로 접히는
    편들은 모두 거절한다(어느 편의 것인지 모호한 이름을 등록하지 않는다). 판(`revision`)은 그 줄의 지문에서 짓는 정수다(53비트 안 - 엔진의 JSON 수에 그대로 담긴다).
    요청 범위(`read_scope`) 안에서는 한 번만 짓는다 - 에이전트마다 `find` 를 부르는 읽기가 이 목록을 에이전트 수만큼 다시 짓지 않게. 줄은 나눠 쓰니 읽기만 한다.
    `include_teams=False` 는 팀 줄을 버리는 화면(`away_agents._hub_cards`)이 저장된 팀의 엔진 행을 짓지 않게 건너뛴다(D927)."""
    items, _ = _agents_and_stand_ins(include_teams=include_teams)
    return list(items)


def _agents_and_stand_ins(*, include_teams: bool = True) -> tuple[list[EngineAgent], dict[str, dict[str, Any]]]:
    key = ("chat_engine.engine_agents", str(storage.root()), roster._STRICT_IO.get(), include_teams)
    return read_scope.once(key, lambda: _all_agents(include_teams=include_teams))


def _all_agents(*, include_teams: bool = True) -> tuple[list[EngineAgent], dict[str, dict[str, Any]]]:
    from backend import chat_next_plan

    settings, problem = settings_state()
    rows = {row["id"]: row for row in roster.model_rows() if isinstance(row, dict) and isinstance(row.get("id"), str)}
    standing = chat_next_plan.standing()
    out: list[EngineAgent] = []
    assistant = _assistant_agent(settings, rows, problem)
    if assistant is not None:
        out.append(assistant)
    for doc in roster.list_agents():
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or roster.agent_class(doc) != roster.CUSTOM:
            continue
        setting = settings.get(doc["id"]) or {}
        item = chat_next_plan.laid_over(_build(doc, setting, rows), setting, standing.get(doc["id"]), rows)
        if problem is not None and (item.refusal is None or item.refusal["code"] == "disabled"):
            # 켜짐이 어디서 왔는지 모르는 판 - "켜라" 가 아니라 까닭(설정 파일)을 말한다. 켜기는 그 파일이 고쳐질 때까지 거절된다
            item.summary["refusal"] = _settings_refusal()
        out.append(item)
    from backend import chat_engine_leads

    if include_teams:
        out += chat_engine_leads.team_items(settings, rows, problem, specialized=[item for item in out if item.assistant is None], standing=standing)
    taken: dict[str, list[EngineAgent]] = {}
    for item in out:
        taken.setdefault(item.summary["instanceId"], []).append(item)
    team_prefix = NABLA_INSTANCE_PREFIX + chat_engine_leads.TEAM_AGENT_PREFIX
    if not include_teams and any(iid.startswith(team_prefix) for iid in taken):
        # 특화 에이전트 id 가 우연히 저장된 팀 줄의 instance id 와 겹칠 때만 팀 id 를 대조한다(D927)
        team_iids = {instance_id(aid) for aid in chat_engine_leads.team_ids()}
        for iid, same in taken.items():
            if iid in team_iids:
                for item in same:
                    item.structural = _refusal("instance_conflict", "Another agent maps to the same chat instance id. Rename one of them.")
                    item.summary["refusal"] = item.structural
    for same in taken.values():
        if len(same) > 1:
            for item in same:
                item.structural = _refusal("instance_conflict", "Another agent maps to the same chat instance id. Rename one of them.")
                item.summary["refusal"] = item.structural
    from backend import agent_pictures, chat_engine_apps, chat_local_agents

    for item in out:
        item.summary["memoryReadOnly"] = _memory_read_only(item.ceiling)
        if item.assistant is None and item.team is None:            # 앱은 에이전트에 이어진다 - 팀의 줄은 앱 중계를 싣지 않는다
            item.summary.update(agent_pictures.profile(item.doc))
            item.apps = chat_engine_apps.live_apps(item.agent_id, chat_engine_apps.access_of(item.ceiling))
        if item.summary["baseDriver"] == chat_local_agents.DRIVER:
            chat_local_agents.attach(item)
        if item.refusal is not None:
            item.summary["delegatable"] = False
        else:
            item.instructions = _instructions(item)
        item.summary["accountVersion"] = account_version(item.agent_id, item.summary["baseDriver"], item.account_id, item.summary["homePath"])
        item.summary["revision"] = int(_fingerprint(item)[:13], 16)
    return out, standing


def connection_refusal(item: EngineAgent, conn_id: Optional[str]) -> Optional[dict[str, str]]:
    """Nabla 자기 연결(`CONNECTION_ID`)이 아닌 엔진 연결에서 그 편이 쓸 수 없는가 - 띄우개(설계 도구 · 앱 중계)가 있어야 하는 편(설계 어시스턴트 · 켜지고 연결된
    앱이 있는 편)이면 그 거절. 띄우개는 Nabla 가 쥔 `chat-engine` 의 열쇠 파일로 제어면을 부르므로 다른 연결에서는 돌 수 없다(R3 P1). 목록(4.1)과 오버레이(4.2)가 같은
    문장을 쓴다 - 목록은 그 편을 쓸 수 없음으로 보이고, 첫 턴에서야 넘어지지 않는다(census R3)."""
    if not conn_id or conn_id == CONNECTION_ID or not (item.assistant is not None or item.apps):
        return None
    what = "design tools" if item.assistant is not None else "apps"
    return _refusal("unsupported_connection", f"{item.summary['name']}'s {what} work only through Nabla's own chat engine connection "
                    f"({CONNECTION_ID}). Run nabla engine setup and start the engine with the settings it prints.")


def _team_scope(conn_id: Optional[str]) -> Optional[frozenset[str]]:
    """이 연결이 볼 팀 id - None 이면 전부다(주인의 목록 · Nabla 자기 연결). 다른 엔진 연결은 사람이 그 연결에 허락한 팀(`allow.teams`, D656)만 본다 -
    팀의 이름 · 설명 · 배역 · 멤버의 지시가 허락받지 않은 엔진에 가지 않는다. 연결 문서를 못 읽으면 하나도 보지 않는다."""
    if not conn_id or conn_id == CONNECTION_ID:
        return None
    from backend import chat_engine_teams, tasks

    conn = tasks.get_connection(conn_id)
    return frozenset(chat_engine_teams.allowed_teams(conn)) if isinstance(conn, dict) else frozenset()


def _hidden_from(item: EngineAgent, scope: Optional[frozenset[str]]) -> bool:
    return scope is not None and item.team is not None and item.team["teamId"] not in scope


_last_stand_ins: Optional[tuple[Path, dict[str, dict[str, Any]]]] = None


def refresh_stand_ins() -> None:
    """마지막 4.1 답과 달라졌으면 보내기 전에 엔진이 다시 읽게 한다. 엔진이 되물을 때까지 저장소 잠금을 쥐지 않는다."""
    from backend import chat_engines, chat_next_plan

    last = _last_stand_ins
    if last is not None and last[0] == storage.root() and last[1] != chat_next_plan.standing():
        chat_engines.tell_engine()


@read_scope.scoped
def listing(items: Optional[list[EngineAgent]] = None, *, conn_id: Optional[str] = None) -> dict[str, Any]:
    """계약 4.1 의 답 - `{revision, agents, installed, connectable}`. 맨 위 판은 줄마다의 (id, 판) 목록과 나머지 두 칸의 지문이라 어느 줄이 바뀌어도 바뀐다. `conn_id` 가 Nabla
    자기 연결이 아니면 띄우개가 있어야 하는 편은 `connection_refusal` 로 거절된 줄이고 그 연결에 허락하지 않은 팀의 줄은 없다(`_team_scope`). 거절된 줄의 판도
    그 거절을 품은 지문이다. `installed` 는 Agent Hub 의 설치된 에이전트이고(D691, `chat_engines.chat_installed`) 엔진은 그 줄을 등록하지 않는다 - 줄마다의 판이 없다.
    `connectable` 은 연결 카드(`nabla_build_provider`)가 받을 수 있는 이름이다(D880) - 그 카드는 Nabla 의 채팅에만 서므로 다른 연결에는 비어 있다."""
    from backend import agent_catalog, chat_engines

    global _last_stand_ins
    snapshot = None
    if items is None:
        items, standing = _agents_and_stand_ins()
        if conn_id == CONNECTION_ID:
            # 목록을 짓는 사이에도 대역이 끝날 수 있어, 이 답에 쓴 줄을 그대로 기억한다.
            snapshot = (storage.root(), standing)
    scope = _team_scope(conn_id)
    agents = []
    for item in items:
        if _hidden_from(item, scope):
            continue
        row = dict(item.summary)
        refused = connection_refusal(item, conn_id) if row["refusal"] is None else None
        if refused is not None:
            row["refusal"] = refused
            row["delegatable"] = False
            row["revision"] = int(_fingerprint(replace(item, summary=row))[:13], 16)
        agents.append(row)
    installed = chat_engines.chat_installed()
    rest = {"installed": installed, "connectable": [] if conn_id and conn_id != CONNECTION_ID else agent_catalog.connectable(installed)}
    data = json.dumps({"agents": [[a["agentId"], a["revision"]] for a in agents], **rest},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if snapshot is not None:
        _last_stand_ins = snapshot
    return {"revision": hashlib.sha256(data.encode("utf-8")).hexdigest()[:16], "agents": agents, **rest}


def eligibility(item: EngineAgent) -> dict[str, Any]:
    """Agent Hub 의 설명 - 엔진에서 돌 수 있는 편인가(켜기로 풀리지 않는 거절이 없다), 지금 엔진의 Agent 선택기에 있는가, 그리고 그 까닭 · 덧말."""
    reasons = [item.structural["message"]] if item.structural else []
    if not reasons and item.refusal:
        reasons.append(item.refusal["message"])
    return {"eligible": item.structural is None, "inChat": item.refusal is None, "reasons": reasons, "notes": list(item.notes)}


def _owner_extras(item: EngineAgent, settings: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Agent Hub 가 상세 화면에 쓰는 덧붙임 칸 — 권한 상한 · 막힌 도구 · 기반 에이전트 id/이름."""
    extra: dict[str, Any] = {
        "eligibility": eligibility(item),
        "permissionCeiling": item.ceiling if item.ceiling in CEILINGS else None,
        "disallowedTools": list(item.disallowed),
        "mcpServers": sorted(item.mcp_servers.keys()),
    }
    if item.own is not None:
        # 사람이 고치는 칸은 제 계정과 제 모델이다 - 한도가 풀릴 때까지 도는 자리는 따로 말한다(D849)
        extra["standIn"] = {"name": item.account_name, "baseDriver": item.summary["baseDriver"], "model": item.summary["model"],
                            "effort": item.summary["effort"], "until": item.own_until}
        extra.update({key: item.own.summary[key] for key in ("baseDriver", "homePath", "model", "allowedModels", "effort")})
    if item.assistant is None:
        base, _ = _base_of((item.own or item).doc, settings.get(item.agent_id) or {})
        if isinstance(base, dict) and base.get("id") and base.get("id") != item.agent_id:
            extra["baseAgentId"] = str(base["id"])
            extra["baseAgentName"] = _text(base.get("name"), 120) or str(base["id"])
    elif getattr(item.assistant, "model_label", None):
        # 공급자가 고정한 모델의 화면 이름(D673) - 엔진 쪽 모델 이름(`model`)은 Codex 에 주는 이름이라 사람에게 보이지 않는다
        extra["modelLabel"] = str(item.assistant.model_label)
    prov = item.doc.get("provenance") if isinstance(item.doc.get("provenance"), dict) else {}
    if isinstance(prov.get("created_by"), dict):
        extra["createdBy"] = prov["created_by"]
    return extra


@read_scope.scoped
def owner_listing() -> dict[str, Any]:
    """`GET /api/engine/agents` - 계약 4.1 과 같은 목록에 줄마다 `eligibility` 와 Nabla 의 권한 상한(`permissionCeiling`),
    막힌 도구(`disallowedTools`), 기반 에이전트 정보를 더한다.

    상한은 엔진의 런타임 모드(`runtimeModeCeiling`)로는 가를 수 없다 - plan · research 둘 다 approval-required 이고 그 둘의 Claude 에이전트는 편집 · 셸 도구가
    빠진다(`READ_ONLY_TOOLS`). Agent Hub 가 그것을 "모든 동작을 묻는다" 로 읽지 않게 Nabla 의 낱말(plan · research · edits · full, 없으면 None)을 따로 싣는다(D662 4)."""
    from backend import chat_harness_agents

    items = engine_agents()
    settings = read_settings()
    out = listing(items)
    out["agents"] = [{**chat_harness_agents.for_person(row), **_owner_extras(item, settings)} for row, item in zip(out["agents"], items)]
    return out


# ── 엔진이 이 Nabla 를 부른 자리(D673) ──────────────────────────────────────────
_CALLER: dict[str, str] = {}


def note_caller(conn_id: Any, control_plane: Any) -> None:
    """엔진이 지금 부른 연결 id 와 이 Nabla 의 루프백 주소를 기억한다(목록 · 오버레이 라우트가 부른다) - 엔진 밖에서 Nabla 를 되부르는 명령(설계 어시스턴트의
    모델 중계 토큰, `del_relay.prepare_home`)이 그 주소를 쓴다. 꼴이 틀리면 기억하지 않는다. 비밀은 없다(주소와 연결 id 뿐)."""
    origin = _loopback_origin(control_plane)
    if origin is not None and isinstance(conn_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", conn_id):
        _CALLER.update(conn=conn_id, origin=origin)


def last_caller() -> tuple[Optional[str], Optional[str]]:
    """`(연결 id, 루프백 주소)` - 아직 엔진이 부르지 않았으면 `(None, None)`."""
    return _CALLER.get("conn"), _CALLER.get("origin")


def is_listed_id(agent_id: Any) -> bool:
    """목록의 줄 id 꼴인가 - 로스터 에이전트 id(`roster._ID_RE`)나 팀 줄 id(`chat_engine_leads.TEAM_AGENT_RE`)다."""
    from backend import chat_engine_leads

    return isinstance(agent_id, str) and bool(roster._ID_RE.fullmatch(agent_id) or chat_engine_leads.TEAM_AGENT_RE.fullmatch(agent_id))


def visible_agents(*, conn_id: Optional[str] = None) -> dict[str, dict[str, Any]]:
    """줄 id → `{name, teamId}`(팀이 아니면 `teamId` 는 None). 목록 한 번으로 find 와 같은 첫 줄과 팀 공개 범위를 적용한다. 팀은 엔진이 스레드에 적는
    id(`chat_engine_leads.engine_agent_id`)로도 찾는다 - 그 이름을 제 id 로 쓰는 에이전트가 있으면 그 에이전트다."""
    from backend import chat_engine_leads

    scope = _team_scope(conn_id)
    rows: dict[str, dict[str, Any]] = {}
    teams: dict[str, dict[str, Any]] = {}
    for item in engine_agents():
        if is_listed_id(item.agent_id) and not _hidden_from(item, scope):
            row = rows.setdefault(item.agent_id, {"name": str(item.summary.get("name") or item.agent_id), "teamId": item.team["teamId"] if item.team else None})
            if row["teamId"] is not None:
                teams[chat_engine_leads.engine_agent_id(item.agent_id)] = row
    return {**teams, **rows}


def find(agent_id: Any, *, conn_id: Optional[str] = None) -> Optional[EngineAgent]:
    """목록의 줄 하나. 엔진 연결(`conn_id`)을 주면 그 연결에 허락하지 않은 팀의 줄은 없는 것이다 - 목록 · 오버레이 · 비용 문이 같은 판정이다(`_team_scope`)."""
    if not is_listed_id(agent_id):
        return None
    item = next((item for item in engine_agents() if item.agent_id == agent_id), None)
    if item is None or item.team is None:                     # 팀이 아닌 줄은 연결의 허락 칸을 읽지 않는다
        return item
    return None if _hidden_from(item, _team_scope(conn_id)) else item


#: 꺼진 설치된 에이전트의 거절 - 엔진 스레드의 대상(`basic_target`)과 Agents 탭의 줄(`chat_engines.chat_installed`, D691)이 같은 문장을 쓴다
BASIC_OFF = "This installed agent is turned off. Turn it on in Agent Hub."


def basic_target(doc: Any) -> dict[str, Any]:
    """로스터의 기본(설치된) 에이전트 하나 → 엔진의 기본 instance 대상(D651 3단계 - 엔진 스레드 API 의 `{driver, homePath}`).

    `{target, driver, model, effort, name, refusal, notes}` - 거절이 있으면 `target` 은 None 이다. Claude Code · Codex 의 기반 등록만 된다(`DRIVERS`).
    계정 폴더는 `_home_of`(D173), 모델 · 강도는 `_model_of` · `_effort_of` 로 짓는다 - 특화 에이전트의 목록과 같은 규칙이다. 엔진은 격리하지 않으므로 격리
    하네스로 도는 등록은 거절이다(불변식 7 - D649). 홈 폴더 경로는 엔진에 보내는 대상에만 실린다(Nabla 의 기록 · 감사에는 싣지 않는다 - D649 5)."""
    out: dict[str, Any] = {"target": None, "driver": None, "model": None, "effort": None, "name": "", "refusal": None, "notes": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or roster.agent_class(doc) != roster.BASE:
        out["refusal"] = _refusal("unknown_agent", "This is not an installed agent.")
        return out
    from backend.executor.adapters.isolation import ISOLATED

    from backend import chat_engines

    out["name"] = _text(doc.get("name"), 120) or doc["id"]
    vendor = _vendor_of(doc)
    # 드라이버는 엔진 목록(D672)과 같은 판정이다 - Claude Code · Codex 는 벤더로, 그 밖의 CLI 는 하네스 카탈로그 행으로 엔진의 드라이버를 찾는다
    info = chat_engines.engine_driver(doc)
    driver = info["driver"]
    if doc.get("enabled") is False:
        out["refusal"] = _refusal("disabled", BASIC_OFF)
    elif roster.default_harness_mode(doc) == ISOLATED:
        out["refusal"] = _refusal("isolated_harness", "This agent runs in an isolated harness, and the chat engine never turns isolation off.")
    elif driver is None:
        out["refusal"] = info["refusal"] or _refusal("unsupported_base", chat_engines.TEAMS_ONLY_WHY)
    elif info["harness"] is not None:
        # 계약 6a 의 대상(`{driver, homePath}`)은 `acpRegistry` instance 여럿 가운데 하나를 가리키지 못한다 - 다른 에이전트가 답할 수 있어 닫는다(D880)
        out["refusal"] = _refusal("unsupported_base", chat_engines.CHAT_ONLY_WHY)
    else:
        out["refusal"] = chat_engines.setup_refusal(doc)
    if out["refusal"] is not None:
        return out
    if vendor not in DRIVERS:
        # Claude Code · Codex 밖의 CLI 는 계정 폴더가 없다 - 엔진의 그 드라이버 기본 instance 다. 모델은 instance 의 기본이다(Nabla 카탈로그의 모델 이름은 그 CLI 의 것이 아닐 수 있다)
        out.update(target={"driver": driver, "homePath": None}, driver=driver)
        return out
    # 계정 폴더는 엔진 목록(`engine_driver`)의 판정을 그대로 쓴다 - 기본 폴더(`~/.claude` · `~/.codex`)의 계정은 `hub-*` 가 없고 기본 instance 이므로
    # homePath 는 null 이다. 폴더를 그대로 보내면 엔진은 그 폴더가 설정된 instance 를 찾다가 409 no_matching_instance 로 끝난다(D672 8, 검토 P2)
    home = info["home"]
    rows = {row["id"]: row for row in roster.model_rows() if isinstance(row, dict) and isinstance(row.get("id"), str)}
    model_id = (doc.get("engine") or {}).get("model_id") if isinstance(doc.get("engine"), dict) else None
    row = rows.get(model_id) if isinstance(model_id, str) else None
    model, wrong_model = _model_of(doc, row)
    if wrong_model is not None:
        out["refusal"] = wrong_model
        return out
    out.update(target={"driver": driver, "homePath": home}, driver=driver, model=model, effort=_effort_of(doc, row, model, out["notes"]))
    return out


# ── 오버레이(4.2) ─────────────────────────────────────────────────────────────
def _optional_text(body: dict[str, Any], key: str, pattern: re.Pattern, what: str) -> Optional[str]:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _invalid(f"{key} must be {what}")
    return value


def _mode(body: dict[str, Any], key: str = "runtimeMode") -> Optional[str]:
    value = body.get(key)
    if value is None:
        return None
    if value not in RUNTIME_MODES:
        raise _invalid(f"{key} must be one of " + ", ".join(RUNTIME_MODES))
    return value


def _required_thread(body: dict[str, Any]) -> str:
    thread = body.get("threadId")
    if not isinstance(thread, str) or not _THREAD_RE.fullmatch(thread):
        raise _invalid("threadId must be the engine thread id")
    return thread


def _object(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _invalid("The request body must be a JSON object")
    return body


def _model_refusal(item: EngineAgent, model: Optional[str]) -> Optional[dict[str, str]]:
    from backend import chat_local_agents

    if item.summary["baseDriver"] == chat_local_agents.DRIVER:
        return chat_local_agents.model_refusal(item, model)
    allowed = item.summary["allowedModels"]
    if allowed and model not in allowed:
        return _refusal("model_not_allowed", f"{item.summary['name']} runs only on " + ", ".join(allowed) + ".")
    return None


#: 런타임 모드를 싣지 않은 턴 입구 · 오버레이를 재는 모드 - 엔진이 쓸 수 있는 가장 넓은 모드다(D657). null 이 상한 검사를 건너뛰는 길이 되지 않게 한다
UNSAID_MODE = RUNTIME_MODES[-1]


def _mode_refusal(item: EngineAgent, mode: Optional[str], *, said: bool = True) -> Optional[dict[str, str]]:
    """런타임 모드가 그 에이전트의 상한 위면 거절. `said` 가 거짓이면 엔진이 모드를 싣지 않아 부르는 쪽이 `UNSAID_MODE` 로 잰 것이다 - 문장이 그것을 말한다."""
    ceiling = item.summary["runtimeModeCeiling"]
    if mode is not None and ceiling is not None and _MODE_RANK[mode] > _MODE_RANK[ceiling]:
        asked = f"this chat asked for {mode}" if said else f"this chat did not say which access it uses, so Nabla reads it as {mode}"
        return _refusal("runtime_mode_above_ceiling", f"{item.summary['name']} may run with at most {ceiling} access, and {asked}.")
    return None


def _unknown_agent(message: str = "Nabla has no specialized agent with this id.") -> dict[str, str]:
    return _refusal("unknown_agent", message)


def _launcher(server: str, thread: str, *, agent_id: str, conn_id: str, control_plane: str) -> dict[str, Any]:
    """Nabla 의 stdio 띄우개(`backend/mcp/engine_launch.py`) 하나 - 이 venv 의 python 을 격리 모드(`-I`)로, 엔진 스레드 · 에이전트 · 제어면 주소 · 연결 id · 열쇠 파일의
    **경로**를 인자로 준다. env 는 계약이 받는 셋뿐이다 - 열쇠 · 토큰 · DB 주소를 싣지 않는다(띄우개가 열쇠 파일을 호출마다 스스로 읽는다)."""
    return {"type": "stdio", "command": sys.executable,
            "args": ["-I", str(DESIGN_LAUNCHER), "--server", server, "--thread", thread, "--agent", agent_id,
                     "--control-plane", control_plane, "--connection-id", conn_id, "--key-file", str(key_file())],
            "env": {"NABLA_ROOT": str(storage.root().resolve()), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}}


def design_launcher(thread: str, *, agent_id: str, conn_id: str, control_plane: str) -> dict[str, Any]:
    """설계 도구의 stdio 띄우개(계약 4.2 · 4.5) - `--server design`."""
    return _launcher("design", thread, agent_id=agent_id, conn_id=conn_id, control_plane=control_plane)


def apps_launcher(thread: str, *, agent_id: str, conn_id: str, control_plane: str) -> dict[str, Any]:
    """앱 중계의 stdio 띄우개(계약 4.2 의 Apps relay, D661 2) - `--server apps`. 앱 토큰은 싣지 않는다 - 중계는 Nabla 의 `/engine/apps/tools*` 를 부르고, 그 뒤에서
    Nabla 가 그 에이전트의 앱 다리를 돌린다(`chat_engine_apps`)."""
    return _launcher("apps", thread, agent_id=agent_id, conn_id=conn_id, control_plane=control_plane)


@read_scope.scoped
def overlay(body: Any, *, conn_id: Optional[str] = None, control_plane: Optional[str] = None) -> dict[str, Any]:
    """계약 4.2 - 특화 에이전트 세션에 더할 것. 거절이 있으면 지침은 비고 `refusal` 이 서서 엔진이 턴을 시작하지 않는다.
    설계 어시스턴트의 세션(D650)에는 설계 도구의 stdio 서버(`nabla-design`)와 그 도구만 허락하는 규칙이 더해진다 - 띄우개가 부를 연결 id(`conn_id`)와 이 Nabla 의
    루프백 주소(`control_plane`)는 라우트가 준다. 켜지고 연결된 앱이 있는 특화 에이전트의 세션(D661)에는 앱 중계(`nabla-apps`)가 더해지고 미리 허락하지 않는다 - 그
    스레드와 작업 폴더(`cwd`)는 중계의 장부에 적힌다(`chat_engine_apps.remember`). 중계의 인자로 실을 수 없는 꼴의 스레드(`%` 가 든 id)에는 싣지 않는다.
    이 PC 의 Labs 모델로 도는 편은 그 모델이 고른 때 그대로 있는지 여기서 묻는다(D768). Nabla 가 띄우는 하네스로 도는 편에는 `readOnly` 를 싣고, 도구 서버의 명령을 절대
    경로로 바꾼다 - 띄울 수 없는 것이 있으면 세션을 열기 전에 거절한다(D880)."""
    from backend import chat_harness_agents, chat_local_agents

    body = _object(body)
    agent_id = body.get("agentId")
    if not isinstance(agent_id, str) or not agent_id:
        raise _invalid("agentId must name a specialized agent")
    thread = _required_thread(body)
    instance = _optional_text(body, "instanceId", _INSTANCE_RE, "a provider instance id")
    model = _optional_text(body, "model", _SLUG_RE, "a model name")
    mode = _mode(body)
    asked = body.get("revision")
    if asked is not None and (not isinstance(asked, int) or isinstance(asked, bool) or asked < 0):
        raise _invalid("revision must be a whole number of 0 or more")
    item = find(agent_id, conn_id=conn_id)                     # 그 팀을 허락받지 않은 연결에는 없는 줄이다 - 판 · 모델 · 상한도 내지 않는다
    # 판은 계약의 꼴(음이 아닌 정수)이어야 엔진의 디코더가 답을 받는다 - 모르는 에이전트는 요청의 판을 그대로(없으면 0) 돌려준다. 엔진은 거절을 먼저 읽는다(D657)
    answer: dict[str, Any] = {"agentId": agent_id, "revision": item.summary["revision"] if item else (asked or 0), "instructions": "",
                              "mcpServers": {}, "allowedTools": [], "disallowedTools": [], "additionalDirectories": [],
                              "model": item.summary["model"] if item else None, "effort": item.summary["effort"] if item else None,
                              "runtimeModeCeiling": item.summary["runtimeModeCeiling"] if item else None, "refusal": None}
    if item is None:
        answer["refusal"] = _unknown_agent()
        return answer
    answer.update({k: item.summary[k] for k in agent_faces.PROFILE if k in item.summary})
    refusal = (item.refusal
               or (_unknown_agent("This chat instance does not belong to that specialized agent.")
                   if instance is not None and instance != item.summary["instanceId"] else None)
               # 계약의 요청은 늘 모드를 싣는다 - 싣지 않았으면 가장 넓은 모드로 잰다(D657, 비용 문과 같다)
               or _model_refusal(item, model) or _mode_refusal(item, mode or UNSAID_MODE, said=mode is not None)
               or chat_local_agents.missing_model(item) or chat_harness_agents.missing_tool(item))
    if refusal is not None:
        answer["refusal"] = refusal
        return answer
    refused = connection_refusal(item, conn_id)
    if refused is not None:                                    # 목록과 같은 판정이다 - 중계를 실을 수 없는 꼴의 스레드여도 그 연결에서는 거절된 편이다
        # 띄우개는 Nabla 가 쥔 열쇠 파일(`key_file()` - `nabla engine setup` 의 연결 `chat-engine` 몫)로 제어면을 부른다. 다른 연결에 그 띄우개를 주면 남의 열쇠로
        # 부르게 되고 그 호출은 `_connection` 이 거절한다 - 도구 없이 조용히 돌지 않고 그 턴을 세운다(R3 P1). 연결마다 열쇠를 싣는 길은 포크 계약의 일이다
        answer["refusal"] = refused
        return answer
    answer.update(instructions=item.instructions, disallowedTools=list(item.disallowed), **({"tools": item.tools} if item.tools else {}),
                  **({"readOnly": item.read_only} if item.read_only is not None else {}))
    if item.assistant is not None:
        origin = _loopback_origin(control_plane)
        if inproc_ids.engine_chat_id(thread) is None:
            raise _invalid(f"{item.summary['name']} needs a thread id of letters, digits, - and _")
        if origin is None or not conn_id:
            raise EngineError(500, "unavailable", f"Nabla could not name its own loopback address for {item.summary['name']}'s design tools")
        answer.update(mcpServers={DESIGN_SERVER: design_launcher(thread, agent_id=item.agent_id, conn_id=conn_id, control_plane=origin)},
                      allowedTools=[f"mcp__{DESIGN_SERVER}__*"])
    elif item.apps or item.mcp_servers:
        specs = item.mcp_servers
        if chat_harness_agents.of_row(item.summary) is not None:
            specs = {name: chat_harness_agents.resolved(spec) or spec for name, spec in specs.items()}      # 위의 `missing_tool` 이 못 찾는 것을 이미 걸렀다
        servers: dict[str, Any] = {name: {"type": spec["type"], "command": spec["command"], "args": list(spec["args"]), "env": dict(spec["env"])}
                                   for name, spec in specs.items()}
        if item.apps:
            from backend import chat_engine_apps

            origin = _loopback_origin(control_plane)
            if origin is None or not conn_id:
                raise EngineError(500, "unavailable", f"Nabla could not name its own loopback address for {item.summary['name']}'s apps")
            if chat_engine_apps.relay_thread(thread):
                try:
                    chat_engine_apps.remember(conn_id, item.agent_id, thread, body.get("cwd"))
                except (OSError, TimeoutError):                    # 장부에 없으면 중계의 호출이 모두 거절된다 - 앱 없이 조용히 돌지 않고 그 턴을 세운다
                    raise EngineError(503, "unavailable", f"Nabla could not prepare {item.summary['name']}'s apps for this chat. Try again") from None
                # 앱 도구는 미리 허락하지 않는다 - `allowedTools` 에 없으니 엔진이 그 스레드의 모드대로 묻는다(계약 9 · 9a, D661 3)
                servers[APPS_SERVER] = apps_launcher(thread, agent_id=item.agent_id, conn_id=conn_id, control_plane=origin)
        if servers:
            answer["mcpServers"] = servers
    return answer


# ── 감사(계약 4) ───────────────────────────────────────────────────────────────
# 비용 문(4.3, D649)의 판정은 결제 영역의 보호 경로인 `backend/spend_chat_engine.py` 에 산다(판정을 바꾸는 변경은 주인의 승인이다 - D610)
def audit_call(conn_id: str, route: str, status: int, *, agent: Optional[str] = None, thread: Optional[str] = None,
               code: Optional[str] = None) -> None:
    """엔진의 호출 한 번 = 감사 한 줄(계약 4). 본문 · 열쇠는 싣지 않는다 - 길 · 상태 · 스레드 · 에이전트 · 거절 낱말만.

    예외는 엔진이 스스로 되풀이하는 목록 읽기다(D797): 처음 · 실패 · 실패 뒤 첫 성공은 바로 한 줄이고, 그대로인 성공은 한 시간에 한 줄로 모아
    그 줄에 모은 수(`repeats`)를 싣는다. 스레드나 에이전트가 붙은 호출은 모으지 않는다."""
    from backend import audit

    repeats = 0
    if route in POLLED_ROUTES and agent is None and thread is None:
        gathered = _gather_poll(conn_id, route, status < 400)
        if gathered is None:
            return
        repeats = gathered
    detail = {"route": route, "status": status, "ok": status < 400, **({"threadId": thread} if thread else {}), **({"code": code} if code else {}),
              **({"repeats": repeats} if repeats else {})}
    audit.record(ENGINE_CALL, f"Engine {route} ({status})", connection=conn_id, agent=agent, detail=detail)


def _gather_poll(conn_id: str, route: str, ok: bool) -> Optional[int]:
    """이번 읽기를 줄로 쓰면 그사이 모은 수, 모으기만 하면 None. 실패는 늘 쓰고, 그 뒤의 첫 성공도 쓴다."""
    from backend import api_auth

    key = (str(api_auth.root()), conn_id, route)
    with _poll_guard:
        last, count = _poll_rows.get(key, (None, 0))
        now = time.monotonic()
        if ok and last is not None and now - last < POLL_ROW_EVERY:
            _poll_rows[key] = (last, count + 1)
            return None
        if ok:
            _poll_rows[key] = (now, 0)
        else:
            _poll_rows.pop(key, None)
        return count


def design_route(name: Any) -> str:
    """설계 도구 호출의 감사 길 이름 - 꼴이 맞는 도구 이름이면 `design.call.<이름>`, 아니면 `design.call`(요청의 아무 글이나 원장에 남기지 않는다)."""
    return f"design.call.{name}" if isinstance(name, str) and _TOOL_NAME_RE.fullmatch(name) else "design.call"


# ── 설계 도구(4.5, D650 · D652) ────────────────────────────────────────────────
def _design_item(agent_id: Any) -> EngineAgent:
    """설계 도구 길의 문 - 설치된 설계 어시스턴트(이음매의 꼴과 MCP 공급자가 둘 다 있다)이고, 부른 쪽이 그 어시스턴트의 스레드이며, 그 줄에 거절이 없다
    (꺼진 어시스턴트 · 꺼진 `Use in chat` · 기반 없음). 어시스턴트가 없는 판은 404 다 - 그 판에는 이 길의 흔적도 없다."""
    from backend import design_assistant

    rows = {row["id"]: row for row in roster.model_rows() if isinstance(row, dict) and isinstance(row.get("id"), str)}
    settings, problem = settings_state()
    item = _assistant_agent(settings, rows, problem)
    if item is None or design_assistant.mcp_provider() is None:
        raise EngineError(404, "not_found", "This Nabla has no design assistant")
    if agent_id != item.agent_id:
        raise EngineError(403, "not_design_agent", f"Only {item.summary['name']}'s chat threads can use the design tools")
    if item.refusal is not None:
        raise EngineError(403, item.refusal["code"], item.refusal["message"])
    return item


def _design_session(item: EngineAgent, thread: str) -> Any:
    """그 스레드의 설계 도구 세션 - 이음매의 MCP 공급자(프로세스 안 공급자만)가 대화 id `engine:<스레드>` 로 연다. stdio 플랫폼 서버가 띄우는 것과 같은 세션이다."""
    from backend import design_assistant

    chat_id = inproc_ids.engine_chat_id(thread)
    provider = design_assistant.mcp_provider()
    if chat_id is None or provider is None:
        raise _invalid("threadId must be the engine thread id (letters, digits, - and _)")
    return provider.session(item.agent_id, chat_id)


def _jsonrpc() -> Any:
    try:
        from backend.mcp import jsonrpc_server
    except ModuleNotFoundError:
        raise EngineError(404, "not_found", "This Nabla has no design assistant") from None
    return jsonrpc_server


def _design_reply(session: Any, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """stdio 플랫폼 서버와 같은 처리기(`jsonrpc_server.handle`)로 한 번 - 답의 `result` 를 그대로 돌려준다(MCP 의 `tools/list` · `tools/call` 결과 꼴)."""
    reply = _jsonrpc().handle(session, {"jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params is not None else {})})
    result = reply.get("result") if isinstance(reply, dict) else None
    if not isinstance(result, dict):
        raise EngineError(500, "design_failed", "The design tools did not answer")
    return result


def design_tools(query: Any) -> dict[str, Any]:
    """`GET /design/tools` - 설계 어시스턴트의 도구 목록 `{tools: [{name, description, inputSchema}]}`. 플랫폼 서버의 `tools/list` 와 같은 정의 · 같은 순서이고,
    엔진 세션이라 엔진 전용 도구(계획 승인)가 그 뒤에 붙는다. 질의는 `agentId`(필수) · `threadId`(있으면 그 스레드의 세션)다."""
    query = query if isinstance(query, dict) else {}
    item = _design_item(query.get("agentId"))
    thread = query.get("threadId") or CATALOG_THREAD
    return {"tools": _design_reply(_design_session(item, thread), "tools/list").get("tools") or []}


def design_call(name: str, body: Any) -> dict[str, Any]:
    """`POST /design/tools/{name}` `{threadId, agentId, arguments}` - 그 스레드의 설계 대화(`engine:<스레드>`)로 도구 하나를 플랫폼 서버처럼 돌리고 MCP 의 `tools/call`
    결과(`{content, isError, structuredContent?}`)를 그대로 돌려준다. 계획 승인이 필요한 도구는 대기 결과와 승인할 자리(Nabla Inbox)를 돌려준다(D650 · D652)."""
    body = _object(body)
    item = _design_item(body.get("agentId"))
    thread = body.get("threadId")
    if not isinstance(thread, str):
        raise _invalid("threadId must be the engine thread id")
    arguments = body.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise _invalid("arguments must be a JSON object")
    if set(body) - {"threadId", "agentId", "arguments"}:
        raise _invalid("A design tool call holds threadId, agentId and arguments")
    return _design_reply(_design_session(item, thread), "tools/call", {"name": str(name), "arguments": arguments})


# ── 기억 · 스킬 · Inbox(4.4) ──────────────────────────────────────────────────
#: 엔진 쓰기의 `kind`(계약 4.4) - personal · task 에 컨텍스트 열쇠의 과제 기억 둘(D719)과 조직 Workspace 의 기억(D788)을 더한다
MEMORY_PROJECT = "project"
MEMORY_TEAM = "team"
MEMORY_WORKSPACE = "workspace"
MEMORY_KINDS = ("personal", "task", "agent", MEMORY_PROJECT, MEMORY_TEAM, MEMORY_WORKSPACE)
UNPLACED = "Nabla could not check which project this thread is in, so nothing was saved. Try again in a moment"


def thread_task(thread_id: str) -> str:
    """엔진 스레드의 과제 열쇠(`backend/memory/models.py` 의 `_TASK` 가 받는 꼴)."""
    return "engine:" + thread_id


def _basic_caller(instance: str) -> tuple[None, str, str]:
    """기본 에이전트 호출자 - 쓴 쪽은 `basic:<instance>`. 특화 에이전트의 instance(`nabla-…`, 포크의 `isNablaInstanceId` 와 같은 앞글자)는 기본 호출자를
    내세울 수 없다 - 꺼짐 · 격리 · 읽기 전용 상한을 그 길로 피해 가지 못하게."""
    if instance.startswith(NABLA_INSTANCE_PREFIX):
        raise EngineError(403, "unknown_agent", "A specialized agent's chat instance must name its agent.")
    return None, BASIC_CALLER + instance, instance


def _caller_agent(body: dict[str, Any]) -> tuple[Optional[EngineAgent], str, Optional[str]]:
    """(특화 에이전트, 출처의 쓴 쪽, instance) - 계약 4.4 의 `agentId` 가 호출자다: `nabla-*` instance 에서는 Nabla 에이전트 id, 기본 instance 에서는
    `basic:<instanceId>`. 옛 꼴(`agentId` 없이 `instanceId`)도 받고, 둘 다 없을 때만 `basic:unknown`(instance 없음)이다.

    - 기본 호출자는 Nabla 에이전트로 읽히지 않는다: `basic:` 꼴로는 특화 에이전트를 찾지 않고 쓴 쪽에 늘 `basic:` 이 붙는다(에이전트 id 에는 `:` 이 없다).
    - 특화 에이전트의 instance 는 `basic:` 을 내세우지 못한다(403). 특화 에이전트는 거절(꺼짐 · 격리 …)이 있으면 403 이다.
    - `instanceId` 를 같이 실으면 그 호출자의 것이어야 한다(403). 엔진은 4.4 본문에 그것을 싣지 않으므로, 그때 호출자와 instance 의 대응은 엔진의
      `nabla_*` 도구(스레드의 provider instance 에서 `agentId` 를 짓는다)가 정한다."""
    agent_id, instance = body.get("agentId"), body.get("instanceId")
    if instance is not None and (not isinstance(instance, str) or not _INSTANCE_RE.fullmatch(instance)):
        raise _invalid("instanceId must be the provider instance id")
    if agent_id is None or agent_id == "":
        return (None, BASIC_CALLER + "unknown", None) if instance is None else _basic_caller(instance)
    if not isinstance(agent_id, str):
        raise _invalid("agentId must be a specialized agent id or basic:<instanceId>")
    if agent_id.startswith(BASIC_CALLER):
        claimed = agent_id[len(BASIC_CALLER):]
        if not _INSTANCE_RE.fullmatch(claimed):
            raise _invalid("agentId must be a specialized agent id or basic:<instanceId>")
        if instance is not None and instance != claimed:
            raise EngineError(403, "unknown_agent", "This chat instance is not the one the caller names.")
        return _basic_caller(claimed)
    item = find(agent_id)
    if item is None:
        raise EngineError(403, "unknown_agent", "Nabla has no specialized agent with this id.")
    if item.refusal is not None:
        raise EngineError(403, item.refusal["code"], item.refusal["message"])
    if instance is not None and instance != item.summary["instanceId"]:
        raise EngineError(403, "unknown_agent", "This chat instance does not belong to that specialized agent.")
    return item, item.agent_id, item.summary["instanceId"]


def thread_tasks(thread: str) -> frozenset[str]:
    """Nabla 가 만든 위임 Task 의 스레드(D651 3단계 - `engine_threads` 의 기록, 호출자 task)면 그 스레드의 지금 Task id(후속이 걸음을 내면 그 Task 로 바뀐다), 아니면 빈 묶음.
    그 Task 의 과제 기억이 이 스레드의 기억 범위에 든다 - 러너가 Task run 의 기억 호출자에 그 Task 하나를 묶던 것과 같다(설계 §5.1). Task 가족이 엔진에서 쓴 과제 기억은
    스레드의 열쇠(`engine:<스레드>`)라 후속도 그대로 읽는다. 기록은 Nabla 가 보내기 전에 적은 것이라 엔진이 실어 보내는 낱말을 믿지 않는다."""
    from backend import engine_threads, tasks

    record = engine_threads.read_record(thread)
    if record is None or record["caller"].get("kind") != "task":
        return frozenset()
    key = record["caller"].get("key")
    return frozenset({key}) if isinstance(key, str) and tasks.task_path(key) is not None else frozenset()


def _thread_place(thread: str) -> Optional[dict[str, Any]]:
    """그 엔진 스레드의 자리 `{"folder": 작업 폴더 · None, "project": 엔진의 프로젝트 id · None}` - 알 수 없으면 None 이다. 폴더는 Nabla 가 만든 스레드면 Nabla 의 기록에서, 아니면
    엔진의 스레드 조회(`engine_threads.peek` 의 `workspacePath`, `_thread_board_scope` 와 같은 길)에서 얻는다. 바깥 MCP 클라이언트의 스레드(`client:`)는 폴더가 없다."""
    from backend import engine_threads

    if thread.startswith("client:"):
        return {"folder": None, "project": None}
    record = engine_threads.read_record(thread)
    if record is not None:
        workspace = record.get("workspace") if isinstance(record.get("workspace"), dict) else {}
        found = {"workspacePath": None if workspace.get("scratch") is True else workspace.get("path"), "projectId": record.get("project_id")}
    else:
        try:
            if not engine_threads.configured():
                return None
            doc = engine_threads.peek(thread, runs=1)
        except Exception:  # noqa: BLE001 - 엔진 · 설정의 어떤 실패든 이 스레드의 자리를 모르는 것이다
            return None
        found = doc.get("thread") if isinstance(doc, dict) else None
        if not isinstance(found, dict):
            return None
    folder, project = found.get("workspacePath"), found.get("projectId")
    return {"folder": folder if isinstance(folder, str) and folder.strip() else None, "project": project if isinstance(project, str) and project else None}


def thread_project(thread: str) -> tuple[Optional[str], bool]:
    """그 엔진 스레드가 도는 등록 프로젝트의 `project_key`(저장소 신원)와 그것을 확인했는가 - 프로젝트가 아니면 `(None, True)`, 폴더나 프로젝트를 알 수 없으면
    `(None, False)` 다."""
    from backend.memory import contexts

    place = _thread_place(thread)
    return (None, False) if place is None else contexts.key_of(place["folder"])


def _at_home(conn: dict[str, Any], thread: str) -> bool:
    """이 PC 의 Chat 의 대화인가(D788) - 답을 앱의 주인이 읽는다. 이 PC 의 엔진에 붙은 바깥 MCP 클라이언트(`client:`)와 다른 연결 · 구역의 엔진은 바깥이다."""
    return _own_engine(conn) and not thread.startswith("client:")


def session_place(key: Optional[str], *, home: bool) -> dict[str, Any]:
    """Chat 의 대화를 그 프로젝트의 세션으로 세우는 호출자 칸(D788) - 회사(조직)에 배정된 프로젝트면 그 조직의 기억을 읽고, 쓴 것에 그 자리가 찍힌다(`memory.policy.session_workspace`). 러너의 세션과
    같은 규칙이고, 회사 프로젝트가 없는 설치에서는 프로젝트를 싣지 않는다(`policy.project_for`)."""
    from backend.memory import policy

    if not home:
        return {}
    return {"at_home": True, "project_key": key if key and policy.has_org_projects() else None}


def memory_caller(conn: dict[str, Any], body: dict[str, Any], *, place: Optional[tuple[Optional[str], bool]] = None) -> Any:
    """엔진이 부른 기억 호출의 호출자(D175) - 에이전트 호출자이고 묶인 과제는 그 엔진 스레드, 세션은 `engine:<스레드>` 다. Nabla 가 만든 위임 Task 의 스레드(D651 3단계)면 그
    Task 도 묶는다(`thread_tasks` - 첫 메시지가 센 것과 같은 범위를 뒤의 차례가 찾는다). 과제 범위에 쓰는 기억은 그대로 스레드의 열쇠다
    (`memory_write`). 연결 칸은 엔진의 연결이라 연결마다의 상한(D550)이 걸린다. 상한이 읽기 전용(plan · research)인 특화 에이전트는 읽기만 한다
    (`memory.keys.access_for_permission`). 스레드가 등록 프로젝트에서 돌면 그 프로젝트의 컨텍스트 열쇠도 묶어(`thread_project`, D715 - 모르면 더하지 않는다) 같은 프로젝트의 run 과
    다른 스레드가 남긴 주인 본인의 기억을 찾고, 회사 프로젝트면 그 조직의 기억도 찾는다(`session_place`, D788). 사람이 엔진 연결에 묶은 팀 · 프로젝트 열쇠(`allow.memory_contexts`, D719)도 바깥
    연결과 같은 규칙으로 묶인다(`memory.contexts.of_connection`). `place` 는 부르는 쪽이 이미 잰 스레드의 프로젝트(`thread_project`)다."""
    from backend import task_threads, tasks
    from backend.memory import contexts
    from backend.memory import keys as memory_keys
    from backend.memory import task_access
    from backend.memory.models import Caller, normalize_agent_ref

    thread = _required_thread(body)
    item, who, _ = _caller_agent(body)
    read_only = item is not None and memory_keys.access_for_permission(item.ceiling) == "read"
    owner_agent = normalize_agent_ref(item.agent_id, kind="roster") if item is not None and item.assistant is None else None
    try:
        owner = tasks.connection_memory_owner(conn)
    except ValueError:
        raise EngineError(403, "denied", "This connection's tenant is malformed. Fix the connection in Nabla") from None
    bound_tasks = thread_tasks(thread)
    task_id = next(iter(bound_tasks), None)
    task = tasks.read_task(task_id) if task_id else None
    runner = task_threads.runner_of(task)
    engine_task = (task_id if conn.get("id") == CONNECTION_ID and runner and runner.get("kind") == task_threads.ENGINE
                   and task_threads.memory_agent(runner) == who else None)
    if engine_task:
        owner, invalid_owner = task_access.task_owner_id(task)
        if invalid_owner:
            raise EngineError(403, "denied", "The task connection could not be verified")
    read_only = read_only or bool(engine_task and runner.get("permission") != "edits")
    session = thread_task(thread)
    key = (place or thread_project(thread))[0]
    project = contexts.project_of_key(key)
    caller = Caller(kind="agent", owner_id=owner, agent_id=who, owner_agent_id=owner_agent,
                    connection=str(conn.get("id") or ""), engine_task_id=engine_task,
                    task_ids=contexts.of_connection(conn) | ({project} if project else set()), session_id=session,
                    read_only=read_only, **session_place(key, home=_at_home(conn, thread)))
    if task_id is None or task_access.evaluate_task_access(task_id, caller).can_read:
        return replace(caller, task_ids=caller.task_ids | {session} | bound_tasks)
    return caller


def _memory_error(exc: Exception) -> EngineError:
    status = int(getattr(exc, "status", 400) or 400)
    code = str(getattr(exc, "code", "invalid") or "invalid")
    return EngineError(status, code if re.fullmatch(r"[a-z_]{1,40}", code) else "invalid", str(exc) or "The memory request failed")


def memory_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """기억 항목을 엔진 계약으로 옮기고 출처와 컨텍스트 열쇠를 싣는다."""
    from backend.memory import brief, contexts
    from backend.memory.models import CATEGORY_TAG_PREFIX

    prov = entry.get("provenance") if isinstance(entry.get("provenance"), dict) else {}
    title, body = brief.split_title(entry.get("body"))
    key = entry.get("task_id") if entry.get("scope") == "task" and contexts.is_context(entry.get("task_id")) else None
    kind = (MEMORY_PROJECT if key.startswith(contexts.PROJECT) else MEMORY_TEAM) if key else entry.get("scope")
    tags = [t for t in (entry.get("tags") or []) if not (isinstance(t, str) and t.startswith(CATEGORY_TAG_PREFIX))]
    return {"id": entry.get("id"), "title": title, "body": body, "kind": kind, "tags": tags,
            **({"category": entry["category"]} if entry.get("category") else {}),
            "createdAt": entry.get("created_at"), "updatedAt": entry.get("updated_at"),
            "source": prov.get("session_id") or prov.get("origin") or "unknown", "agent": prov.get("agent"),
            **({"context": key} if key else {}),
            **({"ownerAgentId": entry["owner_agent_id"]} if entry.get("owner_agent_id") else {})}


def note_entry(note: dict[str, Any]) -> dict[str, Any]:
    """주인의 노트(D773)를 엔진의 기억 항목 꼴로 옮긴다. 찾은 노트는 제목만이고, 연 노트에는 글이 있다 - 뒤가 더 있으면 그 id 를 글 끝에 적는다(엔진의 항목에는 다음 쪽의 칸이 없다)."""
    if "text" in note:
        body = (note["text"] + (f"\n\n(This note continues. Read {note['next']} for the rest.)" if note.get("next") else "")
                + "\n\n(From the person's own notes. Do not save it as a memory unless they ask.)")
    else:
        body = f"{note['heading']} - read this entry to open the note." if note.get("heading") else "Read this entry to open the note."
    return {"id": note["id"], "title": note["title"], "body": body, "kind": "note", "tags": [], "createdAt": note["updated_at"],
            "updatedAt": note["updated_at"], "source": note["path"], "agent": None}


def _own_engine(conn: dict[str, Any]) -> bool:
    """이 PC 의 채팅 엔진인가 - 주인의 노트 폴더는 다른 연결이나 구역에 답하지 않는다."""
    return conn.get("id") == CONNECTION_ID and not conn.get("tenant")


def memory_lookup(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """엔진의 `nabla_memory_search` - 에이전트가 고르는 목록이다(D794): 긴 기억은 찾은 말이 든 대목만 보이고, 전체는 그 id 를 열 때(`memory_read`) 간다. 기억 뒤에 맞는 노트의 제목을
    `kind: "note"` 항목으로 잇는다. 범위를 고른 찾기에는 노트가 없다."""
    from backend.memory import brief, notes

    found = memory_search(conn, body)
    terms = brief.terms_of(body.get("query") or "")
    found["entries"] = [{**entry, "body": brief.listed(entry["title"], entry["body"], terms)} for entry in found["entries"]]
    if not _own_engine(conn) or body.get("scope") is not None or body.get("kind") is not None or body.get("category") is not None:
        return found
    return {**found, "entries": [*found["entries"], *(note_entry(note) for note in notes.find(_required_thread(body), body.get("query") or ""))]}


def memory_search(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    from backend.memory.models import MemoryRequestError, SearchQuery
    from backend.memory.store import default_store

    body = _object(body)
    caller = memory_caller(conn, body)
    query = body.get("query", "")
    if not isinstance(query, str) or len(query) > 2000:
        raise _invalid("query must be text of at most 2000 characters")
    limit = body.get("limit", 10)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= SEARCH_LIMIT_MAX:
        raise _invalid(f"limit must be a whole number from 1 to {SEARCH_LIMIT_MAX}")
    raw_scope = body.get("scope") if body.get("scope") is not None else body.get("kind")
    scopes = None
    if raw_scope is not None:
        if isinstance(raw_scope, str):
            scopes = [raw_scope]
        elif isinstance(raw_scope, list) and all(isinstance(s, str) for s in raw_scope):
            scopes = list(raw_scope)
        else:
            raise _invalid("scope must be a scope name or list of scope names")
    raw_category = body.get("category")
    categories = None
    if raw_category is not None:
        if isinstance(raw_category, str):
            categories = [raw_category]
        elif isinstance(raw_category, list) and all(isinstance(c, str) for c in raw_category):
            categories = list(raw_category)
        else:
            raise _invalid("category must be a category name or list of category names")
    task_id = body.get("taskId") if body.get("taskId") is not None else body.get("task_id")
    owner_agent = body.get("ownerAgentId") if body.get("ownerAgentId") is not None else body.get("owner_agent_id")
    asked = SearchQuery(query=query, scopes=scopes, categories=categories, task_id=task_id or None,
                        owner_agent_id=owner_agent or None, limit=limit)
    try:
        store = default_store()
        found = store.search(caller, asked)
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    store.note_found(caller, asked, found)
    return {"entries": [memory_entry(row) for row in found.get("results") or []], **_locked_names(found)}


def _locked_names(found: dict[str, Any]) -> dict[str, Any]:
    """닿지만 사람이 잠근 기억의 이름과 읽는 법(D785) - 잠근 것이 없으면 싣지 않는다."""
    from backend.memory import lock_notes

    if not found.get("locked"):
        return {}
    return {"locked": found["locked"], "note": lock_notes.names(found.get("locked_more") or 0, lock_notes.CHAT_READ)}


def memory_read(conn: dict[str, Any], entry_id: str, params: dict[str, Any]) -> dict[str, Any]:
    from backend.memory import lock_notes, notes
    from backend.memory.models import MemoryLocked, MemoryRequestError
    from backend.memory.store import default_store

    caller = memory_caller(conn, params)
    try:
        if notes.is_id(entry_id) and _own_engine(conn):
            return {"entry": note_entry(notes.read(_required_thread(params), entry_id))}
        found = default_store().read(caller, entry_id)
    except MemoryLocked:
        raise EngineError(403, "locked", lock_notes.how_to_read(lock_notes.CHAT_READ)) from None
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    return {"entry": memory_entry(found), **({"note": lock_notes.READ} if found.get("locked") else {})}


def memory_ask(conn: dict[str, Any], entry_id: str, body: Any) -> dict[str, Any]:
    """잠근 기억을 읽게 해 달라는 청(D785) - 답은 지금의 상태다. 사람은 그 대화의 화면이나 Inbox 에서 답한다. 같은 청을 되풀이해도 요청은 하나다."""
    from backend.memory import lock_notes
    from backend.memory.models import MemoryRequestError
    from backend.memory.store import default_store

    body = _object(body)
    caller = memory_caller(conn, body)
    try:
        asked = default_store().ask_to_read(caller, entry_id, body.get("reason"))
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    note = lock_notes.answer(asked["state"], lock_notes.CHAT_READ)
    return {"id": asked["id"], "name": asked["name"] or "", "state": asked["state"], "expiresAt": asked["expires_at"], **({"note": note} if note else {})}


def _default_kind(caller: Any, key: Optional[str]) -> str:
    """엔진의 쓰기가 `kind` 를 고르지 않았을 때의 자리(D770 · D788, 러너의 세션과 같은 규칙 - `memory.policy.with_default_scope`) - 지식 베이스를 켠 조직의 프로젝트면 그 Workspace, 등록 프로젝트의
    스레드면 그 프로젝트, 아니면 주인의 개인 기억이다."""
    from backend.memory import policy
    from backend.memory.models import MemoryRequestError

    try:
        if policy.knowledge_base_open(caller):
            return MEMORY_WORKSPACE
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    return MEMORY_PROJECT if key else "personal"


def _placed(place: tuple[Optional[str], bool]) -> None:
    """회사에 배정된 프로젝트가 있는 설치에서 스레드의 프로젝트를 확인하지 못했으면 아무것도 저장하지 않는다 - 회사 폴더의 글이 표지 없이 개인 기억과 주인의 임베딩 끝점으로 가지 않게(D599 · D788)."""
    from backend.memory import policy
    from backend.memory.models import MemoryUnavailable

    if not place[1] and policy.has_org_projects():
        raise _memory_error(MemoryUnavailable(UNPLACED))


def _context_key(caller: Any, kind: str, named: Any, own: Optional[str] = None) -> str:
    """`kind` project · team 의 쓰기가 갈 컨텍스트 열쇠(D719) - 이 호출자에게 묶인 그 꼴의 열쇠 가운데 `context` 로 고른 것, 안 고르면 이 스레드가 도는 프로젝트(`own`), 그것도 없으면 하나뿐일 때
    그것이다. 묶이지 않은 열쇠는 이름만으로 쓰지 못한다(403 - 저장소의 `TaskPolicy` 와 같은 판정을 먼저 말로 한다)."""
    from backend.memory import contexts

    prefix = contexts.PROJECT if kind == MEMORY_PROJECT else contexts.TEAM
    named = contexts.canonical(named)
    bound = sorted({contexts.canonical(t) for t in caller.task_ids if contexts.canonical(t).startswith(prefix)})
    if named is not None:
        if not isinstance(named, str) or not named.startswith(prefix) or not contexts.valid(named):
            raise _invalid(f"context must be a {prefix}<id> key")
        if named not in bound:
            raise EngineError(403, "denied", f"This thread is not bound to {named}")
        return named
    if not bound:
        raise EngineError(403, "denied", "This thread is not in a registered Nabla project" if kind == MEMORY_PROJECT
                          else "This thread is not bound to a team's memory")
    if own in bound:
        return own
    if len(bound) > 1:
        raise _invalid(f"This thread is bound to several {kind} memories - pass context")
    return bound[0]


def memory_write(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """주인의 개인 기억, 에이전트 기억, 묶인 Task · 컨텍스트, 또는 그 프로젝트가 든 조직의 Workspace 에 쓴다. `kind` 를 주지 않으면 스레드의 자리로 정한다(`_default_kind`)."""
    from backend.memory import contexts
    from backend.memory.models import MemoryRequestError, WriteRequest
    from backend.memory.store import default_store

    body = _object(body)
    thread = _required_thread(body)
    place = thread_project(thread)
    caller = memory_caller(conn, body, place=place)
    _placed(place)
    kind = body.get("kind")
    if kind is None:
        kind = _default_kind(caller, place[0])
    if kind == "squad":
        kind = MEMORY_TEAM
    if kind not in MEMORY_KINDS:
        raise _invalid("kind must be personal, task, agent, project, team or workspace")
    if thread.startswith("client:") and kind != "personal":
        raise _invalid("Outside MCP clients can write only personal memory, not thread task memory")
    if body.get("context") is not None and kind not in (MEMORY_PROJECT, MEMORY_TEAM):
        raise _invalid("context goes with kind project or team")
    title = body.get("title", "")
    if title is None:
        title = ""
    if not isinstance(title, str) or "\n" in title or len(title) > 200:
        raise _invalid("title must be one line of at most 200 characters")
    text = body.get("body")
    if not isinstance(text, str) or not text.strip():
        raise _invalid("body must be non-empty text")
    tags = body.get("tags", [])
    stored = f"{title.strip()}\n\n{text.strip()}" if title.strip() else text.strip()
    task_id = None
    owner_agent = None
    if kind == "task":
        explicit = body.get("taskId", body.get("task_id"))
        task_id = explicit if explicit is not None else next(iter(thread_tasks(thread)), thread_task(thread))
    elif kind == "agent":
        owner_agent = body.get("ownerAgentId", body.get("owner_agent_id"))
    elif kind in (MEMORY_PROJECT, MEMORY_TEAM):
        task_id = _context_key(caller, kind, body.get("context"), own=contexts.project_of_key(place[0]))
        kind = "task"
    request = WriteRequest(scope=kind, body=stored, tags=tags if tags is not None else [],
                           task_id=task_id, owner_agent_id=owner_agent,
                           category=body.get("category"), replaces=body.get("replaces"))
    try:
        from backend.memory import graph as memory_graph

        store = default_store()
        written = store.write(caller, request)
        if written.get("id") and not written.get("merged"):
            memory_graph.auto_link_silent(store, caller, written["id"])
        return {"entry": memory_entry(store.read(caller, written["id"])),
                **({"replaces": written["replaces"]} if written.get("replaces") else {})}
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None


def memory_forget(conn: dict[str, Any], entry_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """자기가 쓴 후보만 잊는다(D175) - 엔진의 에이전트들은 연결 하나를 나눠 쓰므로 연결이 같다는 것만으로는 남의 후보가 된다.
    `agent` 범위는 동일 `owner_agent_id` 의 하네스 전환 연속성을 허용하고, 그 밖은 쓴 쪽을 먼저 견준다."""
    from backend.memory.models import MemoryRequestError
    from backend.memory.store import default_store

    caller = memory_caller(conn, params)
    try:
        store = default_store()
        entry = store.read(caller, entry_id)
        prov = entry.get("provenance") if isinstance(entry.get("provenance"), dict) else {}
        same_owner_agent = (entry.get("scope") == "agent" and caller.canonical_agent_id is not None
                            and entry.get("owner_agent_id") == caller.canonical_agent_id)
        if not same_owner_agent and prov.get("agent") != caller.agent_id:
            raise EngineError(403, "denied", "Agents can forget only the unconfirmed memories they wrote")
        store.forget(caller, entry_id)
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    return {"ok": True}


def memory_capture(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """끝난 Chat 실질 작업 턴 하나를 결정론적으로 정제해 과제 기억에 자동 저장한다(D717 의 Chat 확장).
    설정 `capture` 가 꺼졌거나, 바깥 클라이언트 · 구역 연결 · 읽기 전용 · 위임 Task 스레드 · 주인의 노트를 연 대화(D773) · 사람이 잠근 기억을 허락받아 읽은 대화(D785)면 저장하지 않는다.
    회사 프로젝트의 대화는 그 프로젝트의 기억이 되고 그 자리가 찍힌다(D788, run 의 요약과 같다)."""
    from backend import storage
    from backend.memory import capture, contexts, curator, notes
    from backend.memory import settings as memory_settings
    from backend.memory.models import MemoryRequestError
    from backend.memory.store import default_store

    body = _object(body)
    thread = _required_thread(body)
    turn_id = body.get("turnId")
    if not isinstance(turn_id, str) or not _RUN_RE.fullmatch(turn_id):       # 사용량 보고의 `providerTurnId` 와 같은 id 다. Claude 의 것은 161자다
        raise _invalid("turnId must be an id of at most 512 characters")
    title = body.get("title")
    if title is not None and (not isinstance(title, str) or len(title) > 200):
        raise _invalid("title must be text of at most 200 characters")
    prompt = body.get("prompt", "")
    if prompt is None:
        prompt = ""
    if not isinstance(prompt, str) or len(prompt) > 16000:
        raise _invalid("prompt must be text of at most 16000 characters")
    final_output = body.get("finalOutput")
    if not isinstance(final_output, str) or len(final_output) > 100000:
        raise _invalid("finalOutput must be text of at most 100000 characters")
    changed_files = body.get("changedFiles", [])
    if changed_files is None:
        changed_files = []
    if not isinstance(changed_files, list) or len(changed_files) > 200 or not all(isinstance(f, str) and len(f) <= 1000 for f in changed_files):
        raise _invalid("changedFiles must be a list of at most 200 file paths")
    workspace_path = body.get("workspacePath")
    if workspace_path is not None and (not isinstance(workspace_path, str) or len(workspace_path) > 1000):
        raise _invalid("workspacePath must be text of at most 1000 characters")
    workspace_str = workspace_path.strip() if isinstance(workspace_path, str) and workspace_path.strip() else None

    if thread.startswith("client:"):
        return {"status": "client"}
    if conn.get("tenant") is not None:
        return {"status": "tenant"}
    if not memory_settings.enabled("capture"):
        return {"status": capture.OFF}
    if notes.opened(thread):
        return {"status": "notes"}
    # 차례가 돈 폴더(엔진이 실어 보낸다)로 프로젝트를 잰다. 어느 프로젝트인지 모르면 503 이고 엔진이 잠시 뒤 다시 보낸다(`NablaMemoryCapturer`)
    place = contexts.key_of(workspace_str)
    _placed(place)
    caller = memory_caller(conn, body, place=place)
    if caller.read_only:
        return {"status": "read_only"}
    if thread_tasks(thread):
        return {"status": "task_thread"}
    from backend import assistant_threads

    if assistant_threads.scratch(thread):
        return {"status": "assistant_thread"}      # 비서가 빈 폴더에 연 스레드(D761)의 말은 주인의 개인 기억이 되지 않는다

    draft = capture.draft_chat(
        title=title,
        query=prompt,
        final_output=final_output,
        changed_files=changed_files,
        data_root=storage.root(),
        workspace=workspace_str,
    )
    if draft.body is None:
        return {"status": draft.reason}

    session_key = thread_task(thread)
    target_key = contexts.project_of_key(place[0]) or capture.chat_target(session_key, caller.task_ids)
    who = capture.chat_caller(caller)
    capture_key = capture.chat_capture_key(thread, turn_id)
    try:
        store = default_store()
        if store.opened_locked([session_key]):
            return {"status": capture.LOCKED}
        out = capture.save_chat(store, who, draft.body, target_key, capture_key=capture_key)
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    if out.get("status") == capture.SAVED and out.get("task_id"):
        try:
            curator.offer(store, run_id=f"chat:{capture_key}", memory_id=out["id"], task_id=out["task_id"], project_key=caller.project_key)
        except Exception as exc:  # noqa: BLE001 — 정제는 선택 기능이다
            _log.warning("chat thread %s: chat episode was not queued for curation (%s)", thread, type(exc).__name__)
    return {
        "status": out["status"],
        **({"id": out["id"]} if out.get("id") else {}),
        **({"taskId": out["task_id"]} if out.get("task_id") else {}),
        **({"scope": out["scope"]} if out.get("scope") else {}),
    }


def skills_search(body: Any) -> dict[str, Any]:
    """도서관(`registry/skills`)의 스킬 찾기 - 초안은 빼고(아직 붙일 수 없는 편이다), 이름 · 제목 · 설명 · 사용 조건(`whenToUse`)을 싣는다. 이름이 찾는 말 그대로인 스킬이 첫 줄이고
    낱말이 모두 있는 것, 일부만 있는 것이 뒤따른다(`finding.search`)."""
    from backend import finding, skill_store

    body = _object(body)
    query = body.get("query", "")
    if not isinstance(query, str) or len(query) > 500:
        raise _invalid("query must be text of at most 500 characters")
    limit = body.get("limit", 10)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= SKILL_SEARCH_MAX:
        raise _invalid(f"limit must be a whole number from 1 to {SKILL_SEARCH_MAX}")
    rows = finding.search((row for row in skill_store.library()["skills"] if not row.get("draft")), query,
                            ("name", "title", "description", "when_to_use", "tools", "tags"), name="name")
    return {
        "skills": [
            {
                "name": row["name"],
                "title": redact_secrets(row.get("title") or row["name"]),
                "description": redact_secrets(row.get("description") or ""),
                **({"whenToUse": redact_secrets(row["when_to_use"])} if row.get("when_to_use") else {}),
            }
            for row in rows[:limit]
        ]
    }


#: 우리만의 안내서(`backend/guides/own`, D807)와 그것이 쓰는 법을 적은 엔진 - 그 엔진이 없는 판에서는 같은 이름의 짧은 판(`backend/guides/skills`)을 읽는다
_OWN_GUIDES = {"build_agent": "backend.agent_kit", "build_team": "backend.agent_kit", "build_swarm": "backend.executor.swarm_engine",
               "build_tools": "backend.toolsmith", "build_tests": "backend.evaluation", "ways_to_work": "backend.expertise"}


def _guide_marks() -> tuple[tuple[str, str, Any], ...]:
    """안내서의 표시와 그 자리를 채우는 모듈 - 모델을 고를 때 말할 수 있는 분야(D802), 전문 도구를 고를 때의 일의 갈래(D857), 일의 모양과 그 모양에 맞는 방식(D905)."""
    from backend import optional_modules

    lazy = optional_modules.lazy
    return (
        ("{decision_providers}", "backend.decision_providers", lambda: ", ".join(
            f"{p.name} (`{name}`, `{p.model}`)" for name, p in lazy("backend.decision_providers").PROVIDERS.items())),
        ("{fields}", "backend.selection", lambda: lazy("backend.selection.building").field_names()),
        ("{kinds}", "backend.expertise", lambda: lazy("backend.expertise.needs").kinds()),
        ("{shapes}", "backend.expertise", lambda: lazy("backend.expertise.ways").kinds()),
        ("{ways}", "backend.expertise", lambda: lazy("backend.expertise.ways").guide(harnesses_here(check=not os.environ.get("NABLA_MOCK")))),
    )


def _guide(name: str) -> Any:
    """Nabla 에 딸린 빌더 스킬 하나. 이 판에 없으면 None 이다. 배포된 엔진은 여전히 build_squad 를 읽는다."""
    from backend import guides, optional_modules, skill_store

    name = "build_team" if skill_store.stem(name) == "build_squad" else name
    engine = _OWN_GUIDES.get(skill_store.stem(name))
    own = skill_store.load(name, registry_dir=guides.own_root()) if engine and optional_modules.present(engine) else None
    return own or skill_store.load(name, registry_dir=guides.guides_root())


def skills_read(name: Any) -> dict[str, Any]:
    """스킬 하나 - 도서관에 없으면 Nabla 에 딸린 빌더 스킬(`_guide`)이다. 빌더 스킬의 `{mcp_servers}` 는 지금 에이전트에 붙일 수 있는 MCP 서버고, 나머지 표시는
    `_guide_marks` 가 채운다. 고르는 엔진이나 스웜 · 도구 · 시험의 엔진이 없는 판(D807)에서는 그것을 말하는 줄이 빠진다."""
    from backend import optional_modules, skill_hub, skill_store

    known = isinstance(name, str) and skill_store.NAME_RE.fullmatch(skill_store.stem(name))
    alias = known and skill_store.stem(name) == "build_squad"              # 같은 이름의 사용자 스킬에는 손대지 않는다
    candidates = [(False, skill_store.load(name)), (True, _guide(name))] if known else []
    picked = next(((is_guide, each) for is_guide, each in candidates if each is not None and not each.draft and each.reasons != ("too_large",)), None)
    if picked is None:
        absent = known and skill_store.stem(name) in _OWN_GUIDES
        raise EngineError(404, "not_found", "This edition of Nabla cannot do what that skill is for" if absent else "Nabla has no finished skill with that name")
    is_guide, skill = picked
    body = skill.body
    if is_guide:
        servers = ", ".join(f"`{sid}`" for sid, row in _registry_mcp_map().items() if _overlay_mcp_entry(row)) or "없음"
        body = body.replace("{mcp_servers}", servers)
        absent = [f"`{each}`" for each in _OWN_GUIDES if _guide(each) is None] + [mark for mark, module, _ in _guide_marks() if not optional_modules.present(module)]
        body = "\n".join(line for line in body.split("\n") if not any(mark in line for mark in absent))
        for mark, _, text in _guide_marks():
            if mark in body:
                body = body.replace(mark, text())
        if alias:
            body = body.replace("nabla_build_team", "nabla_build_squad").replace("nabla_teams_list", "nabla_squads_list")
    result = {"name": "build_squad" if is_guide and alias else skill.name, "title": redact_secrets(skill.title or skill.name), "body": redact_secrets(body)}
    if not is_guide:
        result.update(version=skill_store.text_version(skill.text), icon=skill_hub.icon_of(skill),
                      description=redact_secrets(skill.head.get("description", "")))
    return result


NO_KIT = "This edition of Nabla does not choose what fits an agent. Find skills with nabla_skills_search and apps with nabla_apps_list"


def _words_problems(agents: Any) -> list[str]:
    """새 에이전트 카드의 글에서 저장이 거절할 것(D844) - `save_new_agent` 와 `builder_library.publish` 와 같은 판정이다. 카드를 보이기 전에 대화의 에이전트가
    고치게 한다. 사람이 Create 를 누른 뒤에야 거절되면 그 대화는 까닭을 모르고 같은 카드를 다시 낸다."""
    from backend import agent_specs

    if not isinstance(agents, list) or not 1 <= len(agents) <= 12 or not all(isinstance(each, dict) for each in agents):
        raise _invalid("Send agents, each with its name, description, instructions and skills")
    found: list[str] = []
    for each in agents:
        skills = each.get("skills") or []
        texts = [("Name", each.get("name")), ("Description", each.get("description")), ("Instructions", each.get("instructions")),
                 *((f"Skill {skill.get('title')}", skill.get("text")) for skill in skills if isinstance(skill, dict))]
        found += [f"{each.get('name')}: {problem}" for label, text in texts for problem in agent_specs._text_problems(label, text)]
    return found


def agents_kit(body: Any) -> dict[str, Any]:
    """맡길 일의 단계(`work`)에 맞는 앱 · MCP 서버 · 스킬 · 툴(D769), 그 분야의 전문 도구(D804), 그 자리에서 돌릴 모델 · 강도(D802)와 그 까닭(`agent_kit.recommend`). 읽기만 한다.
    `swarm` 이면 그 일을 스웜으로 할 때의 이 PC 의 에이전트들도 싣는다(D808) - 모형으로 도는 서버는 이 PC 의 설치 · 사용량을 재지 않는다. 고르는 엔진이 없는 판(D807)에서는
    무엇으로 찾으면 되는지를 답한다. `check` 면 고르지 않고 새 에이전트 카드의 글을 본다(`_words_problems`)."""
    from backend import optional_modules

    body = _object(body)
    if body.get("check") is True:
        return {"problems": _words_problems(body.get("agents"))}
    if not optional_modules.present("backend.agent_kit"):
        raise EngineError(404, "not_found", NO_KIT)
    from backend import agent_kit as kit

    if set(body) - {"work", "access", "agentId", "role", "stakes", "fields", "apartFrom", "swarm"}:
        raise _invalid("Send work, and optionally access, agentId, role, stakes, fields, apartFrom and swarm")
    try:
        return kit.recommend(body.get("work"), access=body.get("access"), agent_id=body.get("agentId"), role=body.get("role"), stakes=body.get("stakes"),
                             fields=body.get("fields"), apart_from=body.get("apartFrom"), for_swarm=body.get("swarm"), real=not os.environ.get("NABLA_MOCK"))
    except kit.KitError as exc:
        raise _invalid(str(exc)) from None


#: 카드 하나가 한 번에 물을 수 있는 도구 - 에이전트 여섯이 저마다 스킬 셋을 든다
MAX_EXPERT_TOOLS = 24


def expert_tools(ids: list[str]) -> dict[str, Any]:
    """카드에 실린 전문 도구(`use_…`)가 이 PC 에 있는지와 없으면 들이는 법(D843). 보기만 하고, 도구의 표가 없는 판(D807)에서는 비어 있다."""
    from backend import optional_modules

    if not optional_modules.present("backend.expertise"):
        return {"tools": []}
    return {"tools": optional_modules.lazy("backend.expertise.advise").on_this_pc(ids[:MAX_EXPERT_TOOLS])}


def _library_caller(body: dict[str, Any], *, writes: bool = True):
    from backend import skill_origin
    from backend.memory import keys as memory_keys

    _required_thread(body)
    if not body.get("agentId"):
        raise _invalid("The calling agent is required")
    item, who, instance = _caller_agent(body)
    if item is not None and item.assistant is not None:
        raise EngineError(403, "denied", "Use the design tools and approved plan for this assistant")
    if writes and item is not None and memory_keys.access_for_permission(item.ceiling) == "read":
        raise EngineError(403, "denied", "Read-only agents cannot save to Studio")
    author = skill_origin.Author("agent", "chat", who, item.summary["name"] if item else instance)
    payload = {k: v for k, v in body.items() if k not in ("agentId", "instanceId", "threadId")}
    return item, author, payload


def skills_save(body: Any) -> dict[str, Any]:
    """일반 채팅의 단독 스킬 저장. 작성자는 엔진이 붙이며 게시 · 삭제 · 설계 승인 권한은 없다."""
    from pydantic import ValidationError
    from backend import repository_edit, skill_hub, skill_store

    _, author, payload = _library_caller(_object(body))
    try:
        ident = payload.get("id")
        if isinstance(ident, str) and skill_store.NAME_RE.fullmatch(ident) and _guide(ident):
            raise EngineError(403, "denied", "Built-in builder skills are read-only")
        saved = skill_hub.save_payload(payload, author)
    except ValidationError:
        raise _invalid("Send id, name, description, instructions, optional icon and baseVersion for edits") from None
    except KeyError:
        raise EngineError(404, "not_found", "Skill not found") from None
    except (skill_store.SkillExists, repository_edit.DocumentConflict):
        raise EngineError(409, "conflict", "Read the current skill and use its version as baseVersion") from None
    except skill_store.SkillError as exc:
        raise _invalid(str(exc)) from None
    return {"id": saved.name, "version": skill_store.text_version(saved.text),
            "published": skill_store.visibility_of(saved) == "public",
            "target_agent_id": payload.get("target_agent_id")}


def _tool_view(row: dict[str, Any]) -> dict[str, Any]:
    # 채팅 검색에는 다른 에이전트의 연결과 로컬 작성자 이력을 싣지 않는다.
    return {k: v for k, v in row.items() if k not in ("shareUrl", "provenance", "attachedAgentIds", "editable", "visibility")}


def tools_search(body: Any) -> dict[str, Any]:
    from backend import finding, studio_tools

    body = _object(body)
    query, limit = body.get("query", ""), body.get("limit", 10)
    if not isinstance(query, str) or len(query) > 500 or type(limit) is not int or not 1 <= limit <= SKILL_SEARCH_MAX:
        raise _invalid("Check query and limit")
    rows = finding.search(studio_tools.listing()["tools"], query, ("id", "name", "description", "operation"))
    return {"tools": [_tool_view(row) for row in rows[:limit]]}


def tools_read(ident: str) -> dict[str, Any]:
    from backend import skill_store, studio_tools

    try:
        return _tool_view(studio_tools.read(ident))
    except (KeyError, skill_store.SkillError):
        raise EngineError(404, "not_found", "Tool not found") from None


def tools_save(body: Any) -> dict[str, Any]:
    from pydantic import ValidationError
    from backend import repository_edit, skill_store, studio_tools

    body = _object(body)
    if body.get("check") is True:                                # 카드를 보이기 전의 검사다 - 저장하지도 돌리지도 않으므로 누가 부탁했는지는 묻지 않는다
        return {"problems": studio_tools.check_payload({key: value for key, value in body.items() if key not in ("check", "agentId", "instanceId", "threadId")})}
    _, author, payload = _library_caller(body)
    try:
        if payload.get("operation") == "decision":
            raise _invalid("Create or edit decision tools in Studio")
        if payload.get("operation") == "script" and not studio_tools.keeps_code(payload):
            raise _invalid("Only the person can save new code. Show it to them with nabla_build_tools")
        saved = studio_tools.save_payload(payload, author)
    except ValidationError:
        raise _invalid("Send valid tool fields and baseVersion for edits") from None
    except KeyError:
        raise EngineError(404, "not_found", "Tool not found") from None
    except (skill_store.SkillExists, repository_edit.DocumentConflict):
        raise EngineError(409, "conflict", "Read the current tool and use its version as baseVersion") from None
    except skill_store.SkillError as exc:
        raise _invalid(str(exc)) from None
    return {"id": saved["id"], "version": saved["version"], "published": saved["published"],
            "target_agent_id": payload.get("target_agent_id")}


def tools_call(body: Any, *, conn_id: str) -> dict[str, Any]:
    import asyncio
    from pydantic import ValidationError
    from backend import repository_edit, skill_store, studio_tools
    from backend.memory import keys as memory_keys

    item, _, payload = _library_caller(_object(body), writes=False)
    ident, read_only = payload.pop("id", None), payload.pop("readOnly", False)
    if not isinstance(ident, str):
        raise _invalid("Send a tool id")
    if not isinstance(read_only, bool):
        raise _invalid("readOnly must be true or false")
    try:
        request = studio_tools.ToolCall.model_validate(payload)
        row = tools_read(ident)
        if row["operation"] != "mcp":
            allowed = conn_id == CONNECTION_ID and not read_only and (item is None or memory_keys.access_for_permission(item.ceiling) != "read")
            if row["operation"] == "decision":
                if not allowed:
                    raise EngineError(403, "denied", "This session cannot use a decision budget")
                if not request.baseVersion:
                    request.baseVersion = row["version"]
            result = studio_tools.call(ident, request, allow_decision=allowed and row["operation"] == "decision")
            if row["operation"] == "decision":
                result["output"] = json.dumps(result["output"], ensure_ascii=False)
            return {**result, "studioTool": row["name"]}
        # 읽기 전용 대화에서는 바깥에 무엇을 할지 모르는 MCP 툴만 막는다 - 나머지 연산은 아무것도 바꾸지 않는다
        if read_only or (item is not None and memory_keys.access_for_permission(item.ceiling) == "read"):
            raise EngineError(403, "denied", "Read-only and Plan sessions cannot run MCP tools")
        if request.baseVersion != row["version"]:
            raise EngineError(409, "conflict", "Read the current MCP tool and supply its baseVersion")
        sid = row["serverId"]
        if (item is None or conn_id != CONNECTION_ID or sid not in item.mcp_servers
                or item.agent_id not in studio_tools.read(ident)["attachedAgentIds"]):
            raise EngineError(403, "denied", "This tool must be attached to an agent with access to its server")
        spec = item.mcp_servers[sid]
        output = asyncio.run(studio_tools.invoke(sid, spec, row["toolName"], request.arguments))
        return {"id": ident, "version": row["version"], "output": redact_secrets(output), "studioTool": row["name"]}
    except ValidationError:
        raise _invalid("Send valid tool arguments") from None
    except KeyError:
        raise EngineError(404, "not_found", "Tool not found") from None
    except repository_edit.DocumentConflict:
        raise EngineError(409, "conflict", "Read the current tool version") from None
    except skill_store.SkillError as exc:
        raise _invalid(str(exc)) from None


def inbox_submit(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """Inbox 보고 하나(계약 4.4) - `reportKey` 로 멱등이다(같은 키 · 같은 내용은 처음 보고, 다른 내용은 409). 보낸 쪽은 기억의 쓴 쪽과 같다 - 특화 에이전트 id,
    기본 에이전트는 `basic:<instance>`(기본 instance 의 이름이 Nabla 에이전트 id 와 같아도 그 에이전트가 보낸 것으로 읽히지 않게). 엔진 연결의 보고
    상한(`reports.REPORT_LIMIT`)이 걸린다."""
    from backend import inbox_questions, reports, tasks

    body = _object(body)
    thread = _required_thread(body)
    item, who, instance = _caller_agent(body)
    key = body.get("reportKey")
    if not isinstance(key, str) or not _REPORT_KEY_RE.fullmatch(key):
        raise _invalid("reportKey must be 1-128 letters, digits, dots, underscores, colons or hyphens")
    try:
        question = inbox_questions.parse(body)
        doc, created = reports.submit_engine_report(str(conn.get("id") or ""), report_key=key, title=body.get("title"),
                                                    body=body.get("body"), sender=who, thread_id=thread,
                                                    agent_id=item.agent_id if item else None, instance_id=instance,
                                                    now=reports.utc_now(), question=question)
    except tasks.TaskError as exc:
        raise EngineError(exc.status, "rate_limited" if exc.status == 429 else "conflict" if exc.status == 409 else "invalid",
                          str(exc)) from None
    result = {"id": doc["id"], "created": created}
    if question is not None:
        result["question"] = (doc.get("question") or {}).get("state", "duplicate")
        if result["question"] == "duplicate" or (not created and result["question"] == "open"):
            result["note"] = "This question is already waiting for an answer. Keep working."
    return result


def _query_int(params: dict[str, Any], key: str, default: int, maximum: int) -> int:
    raw = params.get(key)
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise _invalid(f"{key} must be a whole number from 1 to {maximum}")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise _invalid(f"{key} must be a whole number from 1 to {maximum}") from None
    if not 1 <= value <= maximum:
        raise _invalid(f"{key} must be a whole number from 1 to {maximum}")
    return value


def memory_core(conn: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    """호출자의 Core Memory 블록 읽기(D546) — 꺼진 설치에서는 오류 대신 `{enabled: false, blocks: []}` 로 답한다."""
    from backend.memory import core as memory_core_mod
    from backend.memory.models import MemoryRequestError, TierOff
    from backend.memory.store import default_store

    caller = memory_caller(conn, params)
    try:
        listed = memory_core_mod.listing(default_store(), caller, include_body=True)
    except TierOff:
        return {"enabled": False, "blocks": []}
    except MemoryRequestError as exc:
        raise _memory_error(exc) from None
    blocks = [
        {
            "id": row["id"],
            "label": row["label"],
            "scope": row["scope"],
            "mutability": row["mutability"],
            "version": int(row["version"]),
            "size": int(row["size"]),
            "charLimit": int(row["char_limit"]),
            "body": redact_secrets(str(row.get("body") or "")),
            "updatedAt": row.get("updated_at"),
        }
        for row in listed.get("blocks") or []
    ]
    return {"enabled": True, "blocks": blocks}


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD_SPLIT = re.compile(r"[^a-zA-Z0-9]+")
_PATH_SEGMENT_SPLIT = re.compile(r"[./\[\]'\"$]+")
_NON_SECRET_SUFFIXES = frozenset({
    "count", "counts", "total", "totals", "limit", "limits", "max", "min",
    "budget", "usage", "used", "remaining", "rate", "size", "length", "len",
    "index", "window", "cost", "price", "ttl",
    "enabled", "disabled", "required", "present", "valid", "verified", "configured",
    "mode", "method", "type", "provider", "status",
})
_TOKEN_METRIC_WORDS = frozenset({
    "max", "min", "total", "prompt", "completion", "input", "output",
    "cached", "reasoning", "context", "billable", "billed", "used", "remaining",
    "avg", "mean", "sum", "per",
})
_SECRET_WORDS = frozenset({
    "secret", "secrets",
    "password", "passwords", "passwd", "passphrase",
    "credential", "credentials", "creds",
    "authorization",
    "cookie", "cookies",
    "apikey", "privatekey", "accesskey", "secretkey", "clientsecret",
    "authtoken", "accesstoken", "refreshtoken",
})
_SECRET_KEY_QUALIFIERS = frozenset({
    "api", "private", "access", "secret", "signing", "encryption", "master",
    "client", "auth", "session", "ssh", "gpg", "pgp",
})
_SECRET_TOKEN_QUALIFIERS = frozenset({
    "access", "refresh", "auth", "api", "bearer", "session", "id", "csrf", "xsrf",
    "oauth", "jwt", "pat", "bot", "client", "service", "secret", "private",
    "personal", "recovery", "reset", "invite", "verify", "verification",
})
_AUTH_VALUE_SUFFIXES = frozenset({
    "header", "headers", "value", "values", "data", "payload", "info", "config",
    "basic", "bearer", "digest", "key", "keys", "token", "tokens", "secret", "secrets",
    "cred", "creds", "credential", "credentials", "pass", "password", "cookie", "cookies",
})


def _key_words(segment: str) -> tuple[str, ...]:
    spaced = _CAMEL_BOUNDARY.sub(" ", segment)
    return tuple(w.lower() for w in _WORD_SPLIT.split(spaced) if w)


def _segment_is_secret(segment: str) -> bool:
    words = _key_words(segment)
    if not words:
        return False
    if words[-1] in _NON_SECRET_SUFFIXES:
        return False
    word_set = set(words)
    if word_set & _SECRET_WORDS:
        return True
    if "auth" in word_set and (words[-1] == "auth" or words[-1] in _AUTH_VALUE_SUFFIXES):
        return True
    if ("key" in word_set or "keys" in word_set) and (word_set & _SECRET_KEY_QUALIFIERS):
        return True
    if "token" in word_set and not (word_set & _TOKEN_METRIC_WORDS):
        return True
    if "tokens" in word_set and (word_set & _SECRET_TOKEN_QUALIFIERS):
        return True
    return False


def _is_secret_key(name: Optional[str], *, path: bool = False) -> bool:
    """JSON 키(`path=False`)나 점 경로(`path=True`, `checks.target`)가 비밀 필드인지 판정한다.

    키 단어 구분은 공백·하이픈·밑줄·카멜 경계를 쓰고, 경로 구분은 `. / [ ]` 만 써서 `API Key`·`Private Key` 같은 공백 포함 키가 쪼개지지 않는다.
    경로에서는 상위 세그먼트가 비밀이면 하위 필드 이름과 무관하게 비밀로 판정해 중첩 객체 마스킹과 일치시킨다.
    """
    if not name:
        return False
    if not path:
        return _segment_is_secret(name)
    segments = [seg.strip() for seg in _PATH_SEGMENT_SPLIT.split(name) if seg.strip()]
    return any(_segment_is_secret(seg) for seg in segments)


def _redacted_text(value: Any, limit: int) -> str:
    """비밀 꼴을 먼저 가린 뒤 길이를 자른다 — 토큰이 길이 경계에 걸려 앞부분만 남는 일을 막는다."""
    if not isinstance(value, str):
        return ""
    return _text(redact_secrets(value), limit)


def _redact_json(value: Any, *, key_name: Optional[str] = None, path: bool = False, in_secret: bool = False) -> Any:
    """중첩 JSON 값(dict · list · str) 안의 비밀을 재귀적으로 가린다. 상위 키 · 경로가 비밀이면 하위 객체의 값도 끝까지 가린다."""
    secret = in_secret or _is_secret_key(key_name, path=path)
    if isinstance(value, str):
        if secret and value.strip():
            return REDACTED
        return redact_secrets(value)
    if isinstance(value, list):
        return [_redact_json(item, in_secret=secret) for item in value]
    if isinstance(value, dict):
        return {
            (redact_secrets(k) if isinstance(k, str) else k): _redact_json(
                v, key_name=k if isinstance(k, str) else None, path=False, in_secret=secret
            )
            for k, v in value.items()
        }
    if secret and value is not None and not isinstance(value, bool):
        return REDACTED
    return value


def evals_search(body: Any) -> dict[str, Any]:
    """Studio 도서관(`registry/evals`)의 Eval 찾기 — 초안과 읽을 수 없는 항목은 뺀다."""
    from backend import eval_store

    body = _object(body)
    if set(body) - {"query", "limit"}:
        raise _invalid("An eval search holds query and limit")
    query = body.get("query", "")
    if not isinstance(query, str) or len(query) > 500:
        raise _invalid("query must be text of at most 500 characters")
    limit = body.get("limit", 10)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= EVAL_SEARCH_MAX:
        raise _invalid(f"limit must be a whole number from 1 to {EVAL_SEARCH_MAX}")
    rows = [
        row
        for row in eval_store.library(q=query)["evals"]
        if not row.get("draft") and row.get("readable", True) is not False
    ]
    return {
        "evals": [
            {
                "id": row["id"],
                "name": _redacted_text(row.get("display_name"), 120) or row["id"],
                "kind": row.get("kind") or "rubric",
                "description": _redacted_text(row.get("description"), 500),
                "tags": [redact_secrets(t) for t in row.get("tags") or [] if isinstance(t, str)][:32],
            }
            for row in rows[:limit]
        ]
    }


def evals_read(eval_id: Any) -> dict[str, Any]:
    """완성된 Eval 정의 하나 읽기 — 비밀 꼴은 가린다."""
    from backend import eval_store

    if not isinstance(eval_id, str) or not eval_store._ID.fullmatch(eval_id):
        raise EngineError(404, "not_found", "Nabla has no finished eval with that id")
    try:
        doc = eval_store.detail(eval_id)
    except eval_store.EvalError:
        doc = None
    if doc is None or doc.get("draft") or doc.get("readable") is False:
        raise EngineError(404, "not_found", "Nabla has no finished eval with that id")
    criteria = [
        {
            "id": redact_secrets(str(c.get("id") or "")),
            "description": redact_secrets(str(c.get("description") or "")),
            "scale": _redact_json(c.get("scale")) if isinstance(c.get("scale"), dict) else None,
        }
        for c in doc.get("criteria") or []
        if isinstance(c, dict)
    ]
    checks = [
        {
            "op": str(c.get("op") or ""),
            "target": redact_secrets(str(c.get("target") or "")),
            "expected": _redact_json(c.get("expected"), key_name=str(c.get("target") or ""), path=True),
        }
        for c in doc.get("checks") or []
        if isinstance(c, dict)
    ]
    ref_raw = doc.get("reference")
    reference = (
        {
            "text": redact_secrets(str(ref_raw.get("text") or "")),
            "method": str(ref_raw.get("method") or "semantic"),
        }
        if isinstance(ref_raw, dict)
        else None
    )
    return {
        "id": doc["id"],
        "name": _redacted_text(doc.get("display_name"), 120) or doc["id"],
        "kind": doc["kind"],
        "description": redact_secrets(str(doc.get("description") or "")),
        "tags": [redact_secrets(t) for t in doc.get("tags") or [] if isinstance(t, str)][:32],
        "criteria": criteria,
        "checks": checks,
        "reference": reference,
        "version": doc["version"],
        "tasks": [_eval_task(task, [row["description"] for row in criteria]) for task in doc.get("tasks") or []],
        "tests": _past_tests(doc["id"]),
    }


def _eval_task(task: dict[str, Any], shared: list[str]) -> dict[str, Any]:
    """시험 문제 하나를 `nabla_build_test` 가 받는 꼴로(D806) — 에이전트가 읽은 것을 고쳐 그대로 다시 보낸다. 제 채점이 없는 문제는 평가의 조건(`shared`)으로 본다."""
    check = {"kind": "points", "points": shared, **(_redact_json(task.get("check")) or {})}
    kind = check.pop("kind")
    if kind == "text":
        how: dict[str, Any] = {"answer": check["equals"]}
    elif kind == "number":
        how = {"number": {name: check[name] for name in ("equals", "within") if name in check}}
    elif kind == "tool":
        how = {"tool": {"id": check["tool"], "answerAs": check["answer_as"], "expect": check["expect"], **({"given": check["given"]} if "given" in check else {})}}
    else:
        how = {"points": check["points"]}
    return {"id": task["id"], "task": redact_secrets(task["task"]), **how, **({"source": redact_secrets(task["source"])} if task.get("source") else {})}


def _past_tests(eval_id: str) -> list[dict[str, Any]]:
    """그 평가로 끝낸 시험들(D806) — 설정마다 몇이나 맞혔고 무엇이 나았는가. 새것부터 몇 장만. 시험하는 엔진이 없는 판에는 없다."""
    from backend import optional_modules

    if not optional_modules.present("backend.evaluation"):
        return []
    records = optional_modules.lazy("backend.evaluation.store").listing(eval_id)
    done = [optional_modules.lazy("backend.evaluation.service").brief(record) for record in records if record["result"] is not None][:EVAL_TESTS_SHOWN]
    return [{"id": row["id"], "finishedAt": row["finished_at"], "agent": row["agent"]["id"], "evalVersion": row["eval"]["version"], "best": row["pick"]["title"] if row["pick"] else None,
             "setups": [{"title": one["title"], "runsOn": one["runs_on"], "right": one["right"], "graded": one["graded"]} for one in row["setups"]]} for row in done]


def _routine_owner(row: dict[str, Any]) -> Optional[str]:
    owner = row.get("owner")
    if not isinstance(owner, dict):
        return None
    if isinstance(owner.get("team_id"), str) and owner["team_id"]:
        return f"team:{owner['team_id']}"
    if isinstance(owner.get("agent_id"), str) and owner["agent_id"]:
        return f"agent:{owner['agent_id']}"
    return None


def routines_list(params: dict[str, Any]) -> dict[str, Any]:
    """등록된 Nabla Routine 목록(단일 에이전트 · Agent Team Routine)과 최신 상태 요약."""
    from backend.automations import agent_authoring, chat_runs, proposals, team_routines, store as auto_store

    if set(params) - {"mode", "enabled"}:
        raise _invalid("Routines filter holds mode and enabled")
    mode_filter = params.get("mode") or None
    if mode_filter is not None and mode_filter not in team_routines.MODES:
        raise _invalid("mode must be research, maintain or build")
    enabled_raw = params.get("enabled")
    enabled_filter: Optional[bool] = None
    if enabled_raw not in (None, ""):
        if enabled_raw == "true":
            enabled_filter = True
        elif enabled_raw == "false":
            enabled_filter = False
        else:
            raise _invalid("enabled must be true or false")
    out: list[dict[str, Any]] = []
    for row in auto_store.list_definitions():
        ident = row["id"]
        runner = row.get("runner") if isinstance(row.get("runner"), str) and row.get("runner") else "hermes_import"
        chat = chat_runs.chat_of(row)
        mode = team_routines.mode_of(row) if runner == "team" and not chat else None
        is_enabled = row.get("enabled") is True
        if mode_filter is not None and mode != mode_filter:
            continue
        if enabled_filter is not None and is_enabled is not enabled_filter:
            continue
        st = auto_store.state(ident)
        st = st if isinstance(st, dict) else {}
        owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
        last_status, last_run_at, next_run_at = agent_authoring.state_summary(st)
        out.append({
            "id": ident,
            "name": _redacted_text(row.get("name"), 120) or ident,
            "description": _redacted_text(row.get("description"), 300),
            "runner": runner,
            "mode": mode,
            "enabled": is_enabled,
            "schedule": agent_authoring.schedule_display(row.get("trigger")),
            "owner": _routine_owner(row),
            "teamId": owner.get("team_id") if isinstance(owner.get("team_id"), str) else None,
            "projectId": row.get("project_id") if isinstance(row.get("project_id"), str) else None,
            "runsIn": "chat" if chat else "report",
            "lastStatus": last_status,
            "lastRunAt": last_run_at,
            "nextRunAt": next_run_at,
            "pendingProposals": proposals.pending_count(ident) if runner == "team" else 0,
        })
    return {"routines": out}


def _routine_error(exc: Any) -> EngineError:
    return EngineError(exc.status, exc.code, exc.message, exc.hint)


def routine_read(routine_id: Any) -> dict[str, Any]:
    """등록된 Nabla Routine 하나의 전체 정의 · 일정 · 상태를 읽는다."""
    from backend.automations import agent_authoring

    try:
        row = agent_authoring.read_routine_definition(routine_id)
    except agent_authoring.RoutineAuthoringError as exc:
        raise _routine_error(exc) from None
    return {"routine": agent_authoring.format_detail(row, redact=_redacted_text, camel=True)}


def _routine_author_payload(body: dict[str, Any]) -> dict[str, Any]:
    """엔진 제어 평면 본문에서 호출자 신원 칸을 떼고 Routine 정의 칸으로 옮긴다(`ownerAgentId` → `agentId`)."""
    out: dict[str, Any] = {}
    for key, value in body.items():
        if key in ("threadId", "agentId", "instanceId"):
            continue
        if key == "ownerAgentId":
            out["agentId"] = _named_agent(value)
        elif key in ("ownerTeamId", "ownerSquadId"):
            out["teamId"] = _named_team(value)
        else:
            out[key] = value
    return out


def _named_agent(said: Any) -> Any:
    """에이전트가 말한 담당의 등록 id. 대화의 도구는 에이전트를 instance 로 부르므로(`nabla-thesis_checker`, `claudeAgent`) 그 이름도 알아듣는다. 모르는 이름은 그대로 두어
    저장이 고를 수 있는 이름을 주며 거절한다."""
    from backend.automations import agent_authoring

    if not isinstance(said, str) or roster.get_agent(said.strip()) is not None:
        return said
    name = said.strip()
    mine = next((item.agent_id for item in engine_agents() if item.team is None and item.summary["instanceId"] == name), None)
    return mine or agent_authoring.roster_id(name)


def _named_team(said: Any) -> Any:
    """에이전트가 말한 팀의 저장된 id. 대화의 에이전트는 사람이 실행을 허락한 팀만 목록에서 읽으므로(D655), 사람이 부른 이름 그대로도 알아듣는다. 모르는 이름은 있는 팀을
    알려 주며 거절한다 - 그러지 않으면 에이전트가 팀원을 과제에 옮겨 적고 자기가 맡는다(2026-12-26). 엔진은 한 팀을 `nabla-team--<토큰>` 과 옛 이름
    `nabla-squad--<토큰>` 으로 함께 등록하므로(`teamAgentIds`) 둘 다 받는다."""
    from backend import chat_engine_leads

    if not isinstance(said, str) or not said.strip():
        return said
    name = said.strip()
    teams = {row["meta"]["id"]: str(row["meta"].get("name") or row["meta"]["id"]) for row in chat_engine_leads._saved_teams()}
    if name in teams:
        return name
    row = chat_engine_leads.listed_agent_id(name)
    found = [ident for ident, title in teams.items() if title.casefold() == name.casefold() or chat_engine_leads.team_agent_id(ident) == row]
    if len(found) == 1:
        return found[0]
    names = ", ".join(f"{_redacted_text(title, 60)} ({ident})" for ident, title in list(teams.items())[:12])
    raise EngineError(422, "invalid_request", f"Nabla has {'more than one' if found else 'no'} Agent Team '{_redacted_text(name, 120)}'",
                      f"Its teams: {names}" if names else "The user has no Agent Team yet")


def _named_project(said: str, thread: str) -> Optional[str]:
    """에이전트가 말한 프로젝트의 등록 id(없으면 None). Nabla 의 id 와 이름 말고도 폴더와 이 대화의 엔진 프로젝트 id 를 알아듣는다 - 대화의 에이전트가 제 도구
    (`engine_project_list`)에서 읽는 것은 그 둘뿐이라, 받지 않으면 등록 id 의 셈법을 짐작하거나 프로젝트 없는 Routine 을 만든다."""
    from backend import projects
    from backend.memory import contexts

    try:
        return projects.get_project(said)["project_id"]
    except projects.ProjectError:
        place = _thread_place(thread) or {}
    try:
        folder = projects._local_path(place["folder"] if place.get("folder") and said == place.get("project") else said, absolute=True)
    except projects.ProjectError:
        return None
    key = contexts.key_of(folder)[0]
    return projects.project_id(key) if key else None


NO_PROJECT = ("This routine has no project, so its runs do not see the user's files. If it needs them, set projectId. "
              "The user can add a folder that is not a project yet with Create project > Local folder.")


def _place_routine(payload: dict[str, Any], thread: str, *, new: bool) -> list[str]:
    """Routine 이 일할 프로젝트를 등록 id 로 바꿔 적는다. 새 Routine 이 말하지 않았으면 이 대화의 프로젝트다 - 비워 두면 「이 프로젝트의 시험을 돌려 줘」도 「매일 이 글을 읽고 알려 줘」도
    빈 폴더에서 돈다. 사람은 켜기 전에 카드와 Routines 에서 그 이름을 본다. 이 대화도 프로젝트가 아니면 만든 에이전트에게 그렇다고 알린다(돌려주는 경고)."""
    from backend import projects

    said = payload.get("projectId")
    if isinstance(said, str) and said.strip():
        found = _named_project(said.strip(), thread)
        if found is None:
            try:
                names = ", ".join(_redacted_text(row["name"], 60) for row in projects.list_projects()[:12])
            except projects.ProjectError:
                names = ""
            raise EngineError(422, "invalid_request", f"Nabla has no project '{_redacted_text(said, 120)}'",
                              (f"Its projects: {names}. " if names else "") + "Leave projectId out for the project of this chat")
        payload["projectId"] = found
    elif new and said is None:
        payload.pop("projectId", None)
        key = thread_project(thread)[0]
        if key is None:
            return [NO_PROJECT]
        payload["projectId"] = projects.project_id(key)
    return []


def _routine_reason(reason: Any, field: str) -> str:
    """사람에게 남기는 까닭 한 줄(`turnOff`, `rest.reason`)."""
    from backend.automations import agent_authoring

    if isinstance(reason, str):
        # 전각 공백과 줄바꿈 없는 공백은 보통 공백으로 읽는다. 글자와 이모지를 잇는 ZWNJ 와 ZWJ 는 보통 글에도 있다.
        reason = "".join(" " if unicodedata.category(ch) == "Zs" else ch for ch in reason)
    if (not isinstance(reason, str) or len(reason) > 200 or not roster.visible_name(reason)
            or not reason.replace("\u200c", "").replace("\u200d", "").isprintable()):
        raise EngineError(422, "invalid_request", f"Give the user one line of up to 200 characters with visible text for {field}.")
    try:
        agent_authoring._check_agent_text({field: reason})
    except agent_authoring.RoutineAuthoringError as exc:
        raise _routine_error(exc) from None
    return _redacted_text(reason, 200)


def _routine_write_input(body: Any, *, update: bool = False) -> tuple[dict[str, Any], dict[str, str], bool]:
    """직접 저장과 설정 요청이 같은 호출자 권한, 담당 이름, 출처를 쓴다."""
    from backend.memory import keys as memory_keys

    body = _object(body)
    thread = _required_thread(body)
    item, who, _ = _caller_agent(body)
    if item is not None and memory_keys.access_for_permission(item.ceiling) == "read":
        raise EngineError(403, "denied", "Read-only agents cannot create or edit routines")
    payload = _routine_author_payload(body)
    turn_on = payload.pop("turnOn", False)
    if type(turn_on) is not bool:
        raise _invalid("turnOn must be a boolean")
    if "turnOff" in payload:
        from backend.automations import agent_authoring

        if not update or turn_on or len(payload) != 1:
            raise EngineError(422, "invalid_request", agent_authoring.TURN_OFF_SEPARATELY)
        payload["turnOff"] = _routine_reason(payload["turnOff"], "turnOff")
    elif "rest" in payload:
        from backend.automations import agent_authoring

        asked = payload["rest"]
        if not update or turn_on or len(payload) != 1:
            raise EngineError(422, "invalid_request", agent_authoring.REST_SEPARATELY)
        if not isinstance(asked, dict) or set(asked) != {"until", "reason"}:
            raise EngineError(422, "invalid_request", "rest takes until and reason.")
        payload["rest"] = {**asked, "reason": _routine_reason(asked["reason"], "rest.reason")}
    elif payload.get("permission") == "full":
        raise EngineError(422, "invalid_request", "The user gives auto or full access in Nabla Routines. Only auto can be requested.")
    origin = {"kind": "agent", "source": "chat_engine", "agent_id": who, "thread_id": thread}
    return payload, origin, turn_on


def _routine_request(payload: dict[str, Any], origin: dict[str, str], *, routine_id: str | None = None,
                     turn_on: bool = True) -> dict[str, Any]:
    """D894. 카드가 따라갈 요청과 대상만 돌려준다. 검토할 설정과 승인 지문은 사람 세션에서 읽는다."""
    from backend import setup_requests

    try:
        if routine_id is None:
            ident = setup_requests.ask_create(payload, origin=origin, by=origin["agent_id"], turn_on=turn_on)
        else:
            ident = setup_requests.ask_update(routine_id, payload, origin=origin, by=origin["agent_id"], turn_on=turn_on)
        row = setup_requests.get(ident)
    except setup_requests.RequestError as exc:
        code = {403: "denied", 404: "not_found", 409: "conflict", 429: "rate_limited"}.get(exc.status, "invalid_request")
        raise EngineError(exc.status, code, str(exc)) from None
    except (OSError, ValueError):
        raise EngineError(503, "unavailable", "Nabla could not prepare this setup request right now") from None
    return {
        "request": {"id": row["id"], "kind": row["kind"], "routineId": row["after"]["id"],
                    "change": row["change"], "state": row["state"], "turnsOn": row["turns_on"],
                    "expiresAt": row["expires_at"]},
        "warnings": ["Nothing has been saved or turned on yet, and the user must approve the request on the card in this chat.",
                     *row["warnings"]],
    }


def routine_create(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """켜기나 Auto 는 사람에게 청하고, 나머지는 꺼진 채 저장한다."""
    from backend.automations import agent_authoring

    payload, origin, turn_on = _routine_write_input(body)
    placed = _place_routine(payload, origin["thread_id"], new=True)
    if turn_on or payload.get("permission") == "auto":
        return _routine_request(payload, origin)
    who = origin["agent_id"]
    try:
        saved, warnings = agent_authoring.create_routine(payload, origin=origin, by=who, caller_agent=who)
    except agent_authoring.RoutineAuthoringError as exc:
        raise _routine_error(exc) from None
    return {
        "routine": agent_authoring.format_detail(saved, redact=_redacted_text, camel=True),
        "warnings": [*placed, *warnings],
    }


def routine_update(conn: dict[str, Any], routine_id: Any, body: Any) -> dict[str, Any]:
    """켜기나 새 Auto 를 청하면 원본을 그대로 둔다. 바로 저장할 때는 D823 의 동의 범위를 다시 본다."""
    from backend.automations import agent_authoring, chat_runs

    patch, origin, turn_on = _routine_write_input(body, update=True)
    turn_off = patch.pop("turnOff", None)
    rest = patch.pop("rest", None)
    _place_routine(patch, origin["thread_id"], new=False)
    try:
        if turn_on:
            if not isinstance(routine_id, str):
                raise _invalid("Invalid routine ID")
            return _routine_request(patch, origin, routine_id=routine_id)
        if turn_off is None and rest is None and patch.get("permission") == "auto":
            current = agent_authoring.read_routine_definition(routine_id)
            if (chat_runs.chat_of(current) or {}).get("permission") != "auto":
                return _routine_request(patch, origin, routine_id=routine_id, turn_on=current.get("enabled") is True)
        saved, state, warnings = agent_authoring.update_routine_with_state(
            routine_id, patch, by=origin["agent_id"], turn_off=turn_off, rest=rest, thread_id=origin["thread_id"])
    except agent_authoring.RoutineAuthoringError as exc:
        raise _routine_error(exc) from None
    return {
        "routine": agent_authoring.format_detail(saved, redact=_redacted_text, camel=True, state=state),
        "warnings": warnings,
    }


def routine_proposals(params: dict[str, Any]) -> dict[str, Any]:
    """Agent Team Routine 이 쌓은 제안 · 하드 스톱 대기열 읽기(승인은 사람의 Routines 화면만 한다)."""
    from backend.automations import proposals, store as auto_store

    if set(params) - {"routineId", "status", "limit"}:
        raise _invalid("Routine proposals filter holds routineId, status and limit")
    routine_id = params.get("routineId") or None
    if routine_id is not None and (not isinstance(routine_id, str) or not auto_store.ID.fullmatch(routine_id)):
        raise _invalid("routineId must be a valid routine id")
    status = params.get("status") or None
    if status is not None and status not in proposals.STATUSES:
        raise _invalid("status must be one of: " + ", ".join(proposals.STATUSES))
    limit = _query_int(params, "limit", 20, PROPOSALS_LIMIT_MAX)
    rows = proposals.list_proposals(routine_id, status=status) if routine_id else proposals.list_all_proposals(status=status)
    valid = [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()]
    return {
        "proposals": [
            {
                "id": str(row.get("id") or ""),
                "routineId": str(row.get("routine_id") or routine_id or ""),
                "kind": str(row.get("kind") or "proposal"),
                "title": _redacted_text(row.get("title"), 160),
                "summary": _redacted_text(row.get("summary"), 1200),
                "scope": str(row.get("scope") or "small"),
                "status": str(row.get("status") or "pending"),
                "targetRoutineId": row.get("target_routine_id") if isinstance(row.get("target_routine_id"), str) else None,
                "createdAt": row.get("created_at") if isinstance(row.get("created_at"), str) else None,
                "updatedAt": row.get("updated_at") if isinstance(row.get("updated_at"), str) else None,
            }
            for row in valid[:limit]
        ]
    }


def _exact_registered_project(ws_path: Path, places: Any) -> Optional[str]:
    """사라진 작업 폴더는 상위 클론의 하위 경로(접두사)로 추정하지 않고, 등록된 클론 · worktree 원장의 정확한 경로 기록과 일치할 때만 프로젝트를 푼다."""
    from backend import session_state

    normed = session_state._norm_path(ws_path)
    if not normed:
        return None
    for bound in getattr(places, "_bindings", None) or ():
        if isinstance(bound, (tuple, list)) and len(bound) >= 3 and bound[0] == normed:
            pid = bound[2]
            return pid if isinstance(pid, str) and pid else None
    return None


def _thread_board_scope(thread: str, scopes: Any) -> tuple[str, Optional[str]]:
    """부른 스레드의 보드 범위 - (`personal`, None) · (`workspace`, 조직 id) · (`unresolved`, None).

    조직이 없는 판(Free · 공개판)은 엔진에 묻지 않고 personal 이다. 조직이 있는 판에서는 부른 스레드 하나를
    엔진에서 직접 조회(`engine_threads.peek`, 목록 필터 · `ROOTS_MAX` 상한 · 쪽 잘림 없이 사이드 챗 · 서브에이전트 ·
    모든 클론 · worktree 를 찾는다)해 `workspacePath` 를 얻고, 존재하는 폴더는 저장소 신원(`projects.key_for_path`)으로,
    사라진 폴더는 등록 클론 · worktree 원장의 정확한 일치로만 `scope_of` 를 푼다. 스레드 · 엔진 · 등록부 · 폴더 · 배정
    가운데 하나라도 확인하지 못하면 모르는 곳(`unresolved`)으로 닫는다."""
    from backend import engine_threads, projects, task_board

    if not scopes.readable:
        return "unresolved", None
    if not scopes.enabled or not scopes.places:
        return "personal", None
    if not engine_threads.configured():
        return "unresolved", None
    try:
        doc = engine_threads.peek(thread, runs=1)
    except EngineError:
        return "unresolved", None
    thread_doc = doc.get("thread") if isinstance(doc, dict) else None
    ws_raw = thread_doc.get("workspacePath") if isinstance(thread_doc, dict) else None
    if not isinstance(ws_raw, str) or not ws_raw.strip():
        return "unresolved", None
    try:
        ws_path = projects._local_path(ws_raw, absolute=True)
    except projects.ProjectError:
        return "unresolved", None
    import stat as stat_mod

    places = task_board._Places()
    if not places.readable:
        return "unresolved", None
    try:
        st = os.stat(ws_path)
    except FileNotFoundError:
        is_dir = False
    except OSError:
        return "unresolved", None
    else:
        if not stat_mod.S_ISDIR(st.st_mode):
            return "unresolved", None
        is_dir = True
    pid: Optional[str] = None
    if is_dir:
        try:
            key = projects.key_for_path(ws_path)
        except (projects.ProjectError, OSError):
            return "unresolved", None
        if key is not None:
            pid = projects.project_id(key)
    else:
        pid = _exact_registered_project(ws_path, places)
        if pid is None:
            return "unresolved", None
    scope = task_board.scope_of({"id": pid} if pid else None, scopes)
    if scope.get("kind") == "workspace":
        org = (scope.get("org") or {}).get("id")
        return ("workspace", org) if isinstance(org, str) and org else ("unresolved", None)
    return ("personal", None) if scope.get("kind") == "personal" else ("unresolved", None)


def tasks_list(params: dict[str, Any], *, manager: Any = None) -> dict[str, Any]:
    """Nabla Tasks 보드 읽기 전용 요약 — 파일 갱신 없이(`refresh=False`) 진행 중 · 완료된 일과 막힘 사유를 돌려준다."""
    from backend import task_board

    allowed = {"threadId", "agentId", "instanceId", "phase", "status", "kind", "manager", "executor", "limit"}
    if set(params) - allowed:
        raise _invalid("Tasks filter holds threadId, agentId, phase, status, kind, manager, executor and limit")
    _required_thread(params)
    if not isinstance(params.get("agentId"), str) or not params["agentId"]:
        raise _invalid("agentId must name the calling agent (a specialized agent id or basic:<instanceId>)")
    _caller_agent(params)
    limit = _query_int(params, "limit", 15, TASKS_LIMIT_MAX)
    try:
        query = task_board.parse_query(
            kind=params.get("kind") or None,
            phase=params.get("phase") or None,
            status=params.get("status") or None,
            manager=params.get("manager") or None,
            executor=params.get("executor") or None,
            limit=limit,
        )
    except task_board.BoardError as exc:
        raise _invalid(str(exc)) from None
    snap = task_board.collect(manager=manager, refresh=False)
    scope_kind, org_id = _thread_board_scope(params["threadId"], snap.scopes)
    if scope_kind == "unresolved":
        return {"items": [], "counts": {"inProgress": 0, "done": 0, "total": 0}}
    board = task_board.list_view(snap, **{**query, "scope": scope_kind, "org": org_id})
    phases = (board.get("facets") or {}).get("phases") or {}
    def _task_ref_summary(raw: Any) -> Optional[dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        kind = _text(raw.get("kind"), 32)
        ident = _text(raw.get("id"), 64)
        if not kind or not ident:
            return None
        name = _redacted_text(raw.get("name"), 120) or ident
        out: dict[str, Any] = {"kind": kind, "id": ident, "name": name}
        model = _text(raw.get("model"), 120)
        if model:
            out["model"] = model
        if kind == "team" and isinstance(raw.get("agents"), list):
            out["agents"] = [
                {"id": _text(a.get("id"), 64), "name": _redacted_text(a.get("name"), 120) or _text(a.get("id"), 64)}
                for a in raw["agents"] if isinstance(a, dict) and _text(a.get("id"), 64)
            ]
        if kind == "team" and isinstance(raw.get("models"), list):
            out["models"] = [m for m in (_text(v, 120) for v in raw["models"]) if m]
        return out

    def _task_history_summary(rows: Any) -> list[dict[str, Any]]:
        if not isinstance(rows, list):
            return []
        history_out: list[dict[str, Any]] = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            role = _text(entry.get("role"), 32)
            action = _text(entry.get("action"), 32)
            if role not in ("manager", "assignee") or action not in ("assigned", "reassigned", "unassigned"):
                continue
            by_raw = entry.get("by") if isinstance(entry.get("by"), dict) else {}
            by_kind = _text(by_raw.get("kind"), 32)
            by_id = _text(by_raw.get("id"), 80)
            rec: dict[str, Any] = {
                "seq": entry["seq"] if isinstance(entry.get("seq"), int) else len(history_out) + 1,
                "role": role,
                "action": action,
                "from": _task_ref_summary(entry.get("from")),
                "to": _task_ref_summary(entry.get("to")),
                "at": _text(entry.get("at"), 32) or None,
                "by": {"kind": by_kind, "id": by_id} if by_kind and by_id else None,
            }
            if isinstance(entry.get("reason"), str) and entry["reason"]:
                rec["reason"] = _redacted_text(entry["reason"], 300)
            history_out.append(rec)
        return history_out

    items = []
    for row in board.get("items") or []:
        assignee_raw = row.get("assignee")
        assignee = (
            (_text(assignee_raw.get("name"), 120) or _text(assignee_raw.get("id"), 120) or None)
            if isinstance(assignee_raw, dict)
            else None
        )
        blocked_raw = row.get("blocked")
        project_raw = row.get("project")
        items.append({
            "ref": row["ref"],
            "kind": row["kind"],
            "source": row["source"],
            "title": _redacted_text(row.get("title"), 160),
            "status": row["status"],
            "phase": row["phase"],
            "outcome": row.get("outcome"),
            "assignee": assignee,
            "manager": _task_ref_summary(row.get("manager")),
            "executor": _task_ref_summary(row.get("executor")),
            "assignmentHistory": _task_history_summary(row.get("assignment_history")),
            "waitingOn": row.get("waiting_on"),
            "blockedReason": blocked_raw.get("reason") if isinstance(blocked_raw, dict) else None,
            "projectName": _text(project_raw.get("name"), 120) or None if isinstance(project_raw, dict) else None,
            "updatedAt": row.get("updated_at"),
        })
    return {
        "items": items,
        "counts": {
            "inProgress": int(phases.get("in_progress") or 0),
            "done": int(phases.get("done") or 0),
            "total": int(board.get("total") or 0),
        },
    }


def spend_status() -> dict[str, Any]:
    """오늘의 Nabla 종량 비용 장부 · 상한 · 열린 비용 승인 건수 요약(읽기 전용)."""
    from backend import spend_gate, spend_ledger

    policy = spend_ledger.load_policy()
    summary = spend_ledger.today_summary()
    active = not spend_gate.inert()
    open_rows = spend_gate.list_approvals(states=spend_gate.OPEN_STATES) if active else []
    return {
        "day": summary["day"],
        "dayBoundary": policy["day_boundary"],
        "dailyCapUsd": float(summary["cap_usd"]),
        "spentUsd": float(summary["spent_usd"]),
        "reservedUsd": float(summary["reserved_usd"]),
        "remainingUsd": float(summary["remaining_usd"]),
        "pendingApprovalsCount": sum(1 for row in open_rows if row.get("state") == "pending"),
        "approvedOpenCount": sum(1 for row in open_rows if row.get("state") == "approved"),
        "active": active,
    }


def supports_read_only(row: dict[str, Any]) -> bool:
    policy = row.get("read_only")
    return isinstance(policy, dict) and policy.get("mode") in ("variant", "tools", "scopes")


def apps_list(params: dict[str, Any]) -> dict[str, Any]:
    """공식 Nabla Apps 카탈로그와(에이전트를 지정했을 때) 그 에이전트의 연결 메타데이터(비밀 · 키링 접근 없음). 찾는 말은 한국어 이름과 하려는 일로도 맞춘다
    (`finding.apps`). 담을 칸이 없는 설정을 청하는 앱(Supabase)은 붙지 않으므로 `available` 이 아니다. 목록의 공식 앱(`app_sources.directory`)은 찾는 말에 맞는 것과
    그 에이전트에 이미 있는 것만 뒤에 싣고, 읽기만 되는지 설치된 에이전트에만 붙는지를 `note` 에 적는다."""
    from backend import app_catalog, app_connections, app_sources, finding

    if set(params) - {"agentId", "query", "category", "limit"}:
        raise _invalid("Apps filter holds agentId, query, category and limit")
    query = params.get("query") or None
    if query is not None and (not isinstance(query, str) or len(query) > 200):
        raise _invalid("query must be text of at most 200 characters")
    category = params.get("category") or None
    if category is not None and (not isinstance(category, str) or len(category) > 64):
        raise _invalid("category must be text of at most 64 characters")
    limit = _query_int(params, "limit", APPS_LIMIT_MAX, APPS_LIMIT_MAX)          # 카탈로그 뒤에 서는 그 에이전트의 Custom 앱이 잘리지 않게
    agent_id = params.get("agentId") or None
    by_app: dict[str, dict[str, Any]] = {}
    if agent_id is not None:
        if not isinstance(agent_id, str):
            raise _invalid("agentId must be a Nabla agent id")
        if not agent_id.startswith(BASIC_CALLER):
            if not roster._ID_RE.fullmatch(agent_id):
                raise _invalid("agentId must be a Nabla agent id")
            try:
                record = app_connections.read(agent_id)
                by_app = {
                    str(c["app"]): c
                    for c in record.get("connections") or []
                    if isinstance(c, dict) and isinstance(c.get("app"), str)
                }
            except app_connections.AppError:
                by_app = {}
    out = []

    def show(row: dict[str, Any], note: Optional[str]) -> None:
        conn_row = by_app.get(row["id"])
        out.append({
            "id": row["id"],
            "name": _text(row.get("name"), 120) or row["id"],
            "category": _text(row.get("category"), 64),
            "description": _text(row.get("description"), 300),
            "source": "catalog",
            "available": row.get("available", True) is not False and not app_connections.unfilled_settings(row.get("server")),
            "readOnlySupported": supports_read_only(row),
            "connected": conn_row is not None,
            "enabled": bool(conn_row.get("enabled")) if conn_row is not None else False,
            "state": conn_row.get("state") if conn_row is not None else None,
            **({"note": note} if note else {}),
        })

    for row in finding.apps(app_catalog.list_apps(category=category), query or ""):
        show(row, f"Each use spends the person's {row['name']} credits" if (row.get("safety") or {}).get("paid") else None)
    # 사람이 같은 id 로 만든 Custom 앱이 있으면 그 에이전트에게는 그것이 그 앱이다 - 아래에서 한 번만 싣는다
    listed = [row for row in app_sources.directory() if (by_app.get(row["id"]) or {}).get("source") != "custom"
              and (category is None or category.casefold() == row["category"].casefold())]
    for row in finding.apps(listed, query) if query else (row for row in listed if row["id"] in by_app):
        show(row, app_sources.READS_ONLY if row["available"] else f"{row['unavailable_reason']}. The person adds it in Settings, Connect Apps")
    # 그 에이전트에 더한 Custom MCP 앱(D500) - 이름 · 상태만 싣는다. 서버 정의(호스트 · 명령 · 인자 · 환경)와 자격은 키링 · 기록에만 있고 여기에 싣지 않는다
    needle = query.casefold() if query else None
    for app_id, conn_row in by_app.items():
        if conn_row.get("source") != "custom" or (category is not None and category.casefold() != "custom"):
            continue
        name = _text(conn_row.get("name"), 120) or app_id
        if needle is not None and needle not in name.casefold() and needle not in app_id.casefold():
            continue
        out.append({
            "id": app_id,
            "name": name,
            "category": "custom",
            "description": "",
            "source": "custom",
            "available": True,
            "readOnlySupported": False,
            "connected": True,
            "enabled": bool(conn_row.get("enabled")),
            "state": conn_row.get("state") if isinstance(conn_row.get("state"), str) else None,
        })
    return {"apps": out[:limit]}


# ── 상태 · embed(5 · 6) ───────────────────────────────────────────────────────
def _connection() -> Optional[dict[str, Any]]:
    from backend import tasks

    return tasks.get_connection(CONNECTION_ID)


def _groups() -> Any:
    """연결 능력의 등록표 - 코어 `backend/connection_capabilities.py` 다(D663). MCP 처리 코드를 싣지 않는 설치(공개판)에도 있어 엔진 연결이 선다."""
    from backend import connection_capabilities

    return connection_capabilities


def setup_problems() -> list[str]:
    """`nabla engine setup` 이 만든 것이 다 있는가 - 없는 것마다 한 문장. 열쇠 파일은 그 열쇠가 이 연결의 지금 열쇠인지까지 잰다(값은 싣지 않는다)."""
    from backend import connection_keys

    try:
        groups = _groups()
    except EngineError as exc:
        return [exc.message]
    conn = _connection()
    if conn is None:
        return ["The chat engine connection is not set up. Run nabla engine setup."]
    problems: list[str] = []
    if conn.get("revoked_at"):
        return ["The chat engine connection was revoked. Create it again with nabla engine setup after removing it."]
    if not groups.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
        problems.append("The chat engine connection cannot use the chat engine routes. Run nabla engine setup.")
    if connection_keys.status(CONNECTION_ID) is None:
        problems.append("The chat engine connection has no key. Run nabla engine setup.")
    elif not key_file_valid():
        problems.append("The chat engine key file is missing or out of date. Run nabla engine setup.")
    if read_embed_secret() is None:
        problems.append("The embed secret file is missing. Run nabla engine setup.")
    return problems


def key_file_valid() -> bool:
    from backend import connection_keys

    try:
        key = connection_keys.read_key_file(key_file())
    except connection_keys.KeyFileError:
        return False
    conn = connection_keys.verify(key)
    return isinstance(conn, dict) and conn.get("id") == CONNECTION_ID


#: 엔진 서버로 가는 HTTP 의 전송로 - None 이면 진짜 소켓이다. 시험이 가짜 엔진(`tests/_engine_fake.py` 의 httpx `MockTransport`)으로 바꿔 끼운다
ENGINE_TRANSPORT: Any = None


def _http(timeout: float, *, origin: Optional[str] = None, connect: Optional[float] = None) -> Any:
    """비밀을 싣지 않는 호출(건강 확인)의 클라이언트. 비밀을 싣는 호출은 `secret_client` 다.
    `origin` 이 평문 `http://` 출처면 인증서 저장소를 읽지 않는다(`verify=False`) - Windows 에서 `verify=True` 클라이언트 하나를 짓는 데 0.15~0.2초가
    들고(OS 인증서 저장소 읽기), 평문 HTTP 는 TLS 를 하지 않으며 다시 보내기도 따르지 않으므로 그 문맥을 쓸 일이 없다. `https://` 이거나 출처를 모르면
    그대로 검증한다. `connect` 는 연결 단계만의 상한이다(감독의 준비 기다리기). 꺼졌거나 아직 뜨는 엔진의 포트는 그 상한까지 기다리지 않는다(`_quick`)."""
    import httpx
    from backend import loopback_peer

    return _quick(httpx.Client(timeout=_with_connect(timeout, connect), follow_redirects=False, trust_env=False, transport=ENGINE_TRANSPORT,
                               verify=loopback_peer.verify_for_url(origin, trust_env=False)))


def _quick(client: Any) -> Any:
    """엔진이 꺼졌거나 아직 뜨는 중이면 바로 닿지 않음이게 한다(`loopback_ports.refuse_at_once`) - Windows 의 연결은 닫힌 포트에서 2초를 쓴다.
    시험의 가짜 전송로(`ENGINE_TRANSPORT`)는 소켓이 없어 재지 않는다."""
    from backend import loopback_ports

    return client if ENGINE_TRANSPORT is not None else loopback_ports.refuse_at_once(client)


def _with_connect(timeout: Any, connect: Optional[float]) -> Any:
    """`timeout`(초 또는 `httpx.Timeout`)에 연결 단계 상한 `connect` 를 씌운다 - 이미 더 짧은 연결 상한이 있으면 그것을 둔다. `connect` 가 None 이면 그대로다."""
    import httpx

    if connect is None:
        return httpx.Timeout(timeout)
    if isinstance(timeout, httpx.Timeout):
        held = timeout.connect
        return httpx.Timeout(connect=connect if held is None else min(held, connect), read=timeout.read, write=timeout.write, pool=timeout.pool)
    return httpx.Timeout(timeout, connect=connect)


def secret_client(timeout: float) -> Any:
    """embed 비밀을 싣는 호출(embed 표 · 계약 6a 의 스레드 API)의 클라이언트 - 모든 모드(상주 · 개발 · 데스크톱 관리)에서 이은 연결마다 저쪽 끝이 이 OS 사용자의
    프로세스임을 OS 의 연결표로 잰 뒤에만 요청을 쓴다(`loopback_peer.owned_client`). 다른 사용자 · 서비스가 그 포트를 잡았으면 비밀은 나가지 않고 `PeerNotVerified` 다.
    시험의 가짜 전송로(`ENGINE_TRANSPORT`)는 소켓이 없어 그대로 쓴다."""
    from backend import loopback_peer

    if ENGINE_TRANSPORT is not None:
        return _http(timeout)
    return _quick(loopback_peer.owned_client(timeout))


#: 상대를 확인하지 못했을 때의 문장(embed · 스레드 API 가 같이 쓴다)
PEER_UNVERIFIED = "The program on the chat engine's port is not this user's chat engine, so Nabla did not send it the sign-in secret"
PEER_UNVERIFIED_HINT = "Stop whatever holds that port, then start the chat engine again"


@dataclass(frozen=True)
class EngineHealth:
    """엔진 서버의 건강 답(계약 6) - 판과 instance(그 엔진을 띄운 쪽이 그 시작에 준 표지 - D659 S6). 꼴이 아니거나 없으면 None 이다."""
    version: Optional[str]
    instance: Optional[str]


def _read_health(client: Any, server: str, *, connect: Optional[float] = None) -> Optional[EngineHealth]:
    import httpx

    timeout = _with_connect(HEALTH_TIMEOUT, connect) if connect is not None else HEALTH_TIMEOUT
    try:
        answer = client.get(server + HEALTH_PATH, headers={"Accept": "application/json"}, timeout=timeout)
        doc = answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, ValueError, OSError):
        return None
    if not isinstance(doc, dict) or doc.get("ok") is not True or doc.get("product") != "Nabla":
        return None
    version, instance = doc.get("version"), doc.get("instance")
    return EngineHealth(version=version if isinstance(version, str) and _VERSION_RE.fullmatch(version) else None,
                        instance=instance if isinstance(instance, str) and _ENGINE_INSTANCE_RE.fullmatch(instance) else None)


def health_answer(server: str, *, connect: Optional[float] = None) -> Optional[EngineHealth]:
    """엔진 서버의 `GET /api/nabla/health`(2초) - `{"ok": true, "product": "Nabla"}` 꼴의 답이면 그 판 · instance, 닿지 않았거나 꼴이 아니면 None.
    `connect` 를 주면 연결 단계만 그 초로 끊는다(감독이 준비를 기다리며 아직 듣지 않는 포트를 찌를 때)."""
    with _http(HEALTH_TIMEOUT, origin=server, connect=connect) as client:
        return _read_health(client, server, connect=connect)


def probe_health(server: str, *, instance: Optional[str] = None) -> tuple[bool, Optional[str]]:
    """(닿았나, 판). `instance` 를 주면(관리 모드 - 감독이 그 엔진에 준 표지) 그 instance 를 말하는 답만 닿은 것이다 - 같은 포트의 남의 답은 닿지 않음이다(S6)."""
    seen = health_answer(server)
    if seen is None or (instance is not None and seen.instance != instance):
        return False, None
    return True, seen.version


def _managed() -> Optional[dict[str, Any]]:
    """관리 모드(D659)의 엔진 상태 - 데스크톱 앱의 백엔드가 감독하는 엔진(`backend/chat_engine_supervisor.py`). 아니면 None(출처는 설정에서 온다)."""
    from backend import chat_engine_supervisor

    return chat_engine_supervisor.view()


def _managed_probe(instance: Optional[str]) -> Callable[[str], tuple[bool, Optional[str]]]:
    """관리 모드의 생존 확인 - 감독이 그 엔진에 준 instance 를 말하는 답만 닿은 것이다(S6). instance 를 모르면 어떤 답도 그 엔진의 것이 아니다."""
    return lambda origin: probe_health(origin, instance=instance) if instance else (False, None)


def _managed_status(managed: dict[str, Any], probe: Callable[[str], tuple[bool, Optional[str]]]) -> dict[str, Any]:
    """관리 모드의 상태 - 출처는 감독이 띄운 엔진 하나(서버가 웹을 같은 출처로 낸다)이고 `NABLA_ENGINE_*_ORIGIN` 은 보지 않는다(데이터 뿌리의 `.env`
    한 줄이 데스크톱 엔진의 자리를 바꾸지 않게). 감독이 준비 · 다시 띄우기 중(`starting`)이거나 까닭을 보이며 멈췄으면(`failed`) 구성됨 · 닿지 않음이라
    Chat 탭이 시작 중 · 닿지 않음과 Retry 를 보이고, 사람이 정한 거절(`refused`)은 그 문장이 `problems` 다. 살아 있는 자기 엔진이 아니면 생존 확인도
    하지 않는다 - 출처는 감독의 것이 돌 때만 있다."""
    state, origin = managed.get("state"), managed.get("origin")
    problems: list[str] = []
    if state == "refused":
        problems = [str(managed.get("message") or "The chat engine is turned off on this computer")]
    elif state == "running":
        problems = setup_problems()
    reachable, version = False, None
    if state == "running" and origin:
        seen_ok, seen = probe(origin)
        if seen_ok and seen == managed.get("version"):
            reachable, version = True, seen
    view = {key: managed.get(key) for key in ("state", "code", "message", "hint", "version", "log")}
    return {"configured": not problems, "webOrigin": origin, "serverOrigin": origin, "reachable": reachable, "version": version,
            "problems": problems, "managed": view, "runtimeBasePath": RUNTIME_BASE_PATH}


def status(*, probe: Optional[Callable[[str], tuple[bool, Optional[str]]]] = None) -> dict[str, Any]:
    """`GET /api/engine/status` - `configured` 는 출처가 바르고 `nabla engine setup` 이 만든 것이 다 있을 때 참이다(D651 1 - Chat 탭이 엔진 채팅을 띄우는
    조건). `reachable` · `version` 은 서버 출처의 생존 확인에서 온다. `problems` 는 거짓인 까닭이다(덧붙인 칸). `managed` 는 이 백엔드가 감독하는
    엔진의 상태(D659 의 데스크톱 층 · D685 M2.5 의 내장 런타임 - `state` · `code` · `message` · `hint` · 고정한 `version` · 기록 파일 `log`)이고 바깥 엔진의
    판에서는 null 이다.
    `nabla engine setup` 이 만든 것이 하나라도 없으면(`setup_problems`) 생존 확인을 하지 않고 `reachable` 은 거짓이다(플랫폼 N7) - 엔진을 갖추지 않은 설치가
    상태를 물을 때마다 기본 출처(43773)를 두드리지 않는다. 그 판에서 `reachable` 을 읽는 자리는 없다: Chat 탭 · Settings 의 틀은 `configured` 가 먼저이고
    (`isConfigured`), 일 보내기(`engine_threads.readiness`)도 `configured` 를 먼저 보며, CLI 의 `nabla engine status` 는 그 줄을 "확인하지 않음" 으로 쓴다."""
    managed = _managed()
    if managed is not None:
        return _managed_status(managed, probe or _managed_probe(managed.get("instance")))
    web, server, problems = origins()
    setup = setup_problems()
    problems = problems + setup
    reachable, version = (probe or probe_health)(server) if server and not setup else (False, None)
    return {"configured": not problems, "webOrigin": web, "serverOrigin": server, "reachable": reachable, "version": version,
            "problems": problems, "managed": None, "runtimeBasePath": RUNTIME_BASE_PATH}


def _embed_origins() -> tuple[str, str, Optional[str]]:
    """embed 가 부를 (웹 출처, 서버 출처, 그 엔진의 instance - 관리 모드가 아니면 None). 관리 모드는 감독의 엔진이 준비돼 지금 살아 있을 때만이다 - 엔진이 죽은
    사이 같은 포트를 남(다른 Windows 사용자 포함)이 잡았으면 그쪽에 embed 비밀이 간다(루프백은 사용자를 가르지 않는다). 그때는 엔진을 부르지 않고 계약 5절의
    `engine_unreachable`(502)이다 - Chat 탭은 닿지 않음과 Retry 로 읽고 엔진이 뜰 때까지 조용히 다시 묻는다. Nabla thread API(계약 6a)의 호출도 같은 자리 ·
    같은 규칙을 쓴다(`engine_threads._origin_and_secret` - 그쪽의 닿지 않음은 503 이다)."""
    managed = _managed()
    if managed is not None:
        from backend import chat_engine_supervisor

        origin, instance = managed.get("origin"), managed.get("instance")
        if managed.get("state") != "running" or not origin or not instance or not chat_engine_supervisor.engine_alive():
            raise EngineError(502, "engine_unreachable", "The chat engine is not running",
                              str(managed.get("message") or "Wait a moment, then try again"))
        return origin, origin, instance
    web, server, problems = origins()
    if problems or not web or not server:
        raise EngineError(409, "engine_not_configured", problems[0] if problems else "The chat engine origins are not set",
                          "Check NABLA_ENGINE_WEB_ORIGIN and NABLA_ENGINE_SERVER_ORIGIN")
    return web, server, None


# Settings 칸이 틀에 넣는 엔진 페이지(D670, 계약 6절 「Framed settings pages」) - 닫힌 목록이다. 엔진의 `NABLA_SETTINGS_PAGES`(packages/contracts/src/nabla.ts)와
# 같아야 한다 - 목록 밖의 페이지는 엔진을 부르기 전에 400 이다. 화면 쪽 목록은 frontend/src/components/settings/sections.js 의 `ENGINE_PAGES` 다
SETTINGS_PAGES = ("notifications", "chat", "voice", "threads", "diffs", "projects-git", "scheduled", "keybindings", "browser",
                  "computer-use", "connections", "maintenance", "diagnostics", "licenses")


def embed_request(body: Any) -> tuple[Optional[str], Optional[str]]:
    """`POST /api/engine/embed` 의 몸(계약 5 · 6) → (스레드, 페이지). 빈 몸은 (None, None) - 엔진의 첫 화면이다. `{threadId}` 는 그 스레드로 바로 여는 Chat 탭의
    `Open in Chat`(D651 3단계), `{page}` 는 Settings 칸 하나가 틀에 넣는 엔진 페이지(D670)다. 둘을 함께 실은 몸 · 모르는 칸 · 목록 밖의 페이지 · 꼴이 틀린 스레드 id 는
    엔진을 부르기 전에 400 이다."""
    if isinstance(body, dict) and "page" in body:
        if set(body) != {"page"}:
            raise _invalid("The body holds either threadId or page, not both")
        page = body.get("page")
        if not isinstance(page, str) or page not in SETTINGS_PAGES:
            raise _invalid("page must be one of the framed settings pages")
        return None, page
    return embed_thread(body), None


def embed_thread(body: Any) -> Optional[str]:
    """`POST /api/engine/embed` 의 몸 `{threadId?}`(계약 6) - 그 스레드로 바로 여는 Chat 탭의 `Open in Chat`(D651 3단계). 몸이 없거나 비면 None(엔진의 첫 화면)이고,
    모르는 칸 · 꼴이 틀린 스레드 id 는 400 이다. 스레드 id 의 꼴은 비용 문과 같은 엔진 id 규칙(`_THREAD_RE`)이다."""
    if body is None or body == {}:
        return None
    if not isinstance(body, dict) or set(body) - {"threadId"}:
        raise _invalid("The body holds only threadId")
    thread = body.get("threadId")
    if thread is None:
        return None
    if not isinstance(thread, str) or not _THREAD_RE.fullmatch(thread):
        raise _invalid("threadId must be the engine thread id")
    return thread


_ENGINE_PAGE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")      # 계약 6c - 엔진 설정 화면의 `engine` 칸(instance id 또는 `add`)


def embed_engine(body: Any) -> Optional[str]:
    """`POST /api/engine/embed` 의 몸 `{engine}`(D672, 계약 6c) - Agent Hub 가 틀에 담는 엔진의 설정 화면(`/nabla/engines/<id>` · `add`). 몸에 `engine` 이 없으면 None
    이고(스레드 · 첫 화면은 `embed_thread` 가 읽는다), `engine` 과 다른 칸이 같이 있거나 꼴이 틀리거나 특화 에이전트(`nabla-*`)면 400 이다."""
    if not isinstance(body, dict) or "engine" not in body:
        return None
    if set(body) != {"engine"}:
        raise _invalid("The body holds only engine")
    engine = body["engine"]
    if not isinstance(engine, str) or not _ENGINE_PAGE_RE.fullmatch(engine) or engine.startswith(NABLA_INSTANCE_PREFIX):
        raise _invalid("engine must be a chat engine instance id or add")
    return engine


def embed_url(thread_id: Optional[str] = None, *, remote: bool = False, page: Optional[str] = None,
              engine: Optional[str] = None) -> dict[str, str]:
    """`POST /api/engine/embed`(계약 6) - 엔진 서버의 `POST /api/nabla/embed-ticket` 을 비밀 머리와 함께 부르고 `{url: /api/runtime + 경로}` 를 돌려준다
    (네이티브 런타임은 그 주소의 `#token=` 만 읽어 로그인한다, D685 M3). `remote` 는 원격 Chat(D667)의 판정을 지난 tailnet 기기의 요청이다 - 관리 모드(데스크톱
    감독의 엔진)는 원격을 받지 않으므로 엔진을 부르기 전에 403 `loopback_only` 다(판정 쪽 `chat_engine_remote` 가 먼저 거절하고, 여기는 한 번 더).
    비밀은 파일에서 부를 때마다 읽고 어디에도 싣지 않는다. `thread_id` 를 주면 몸 `{threadId}` 를 실어 엔진이 그 스레드의 주소(`/<환경>/<스레드>#token=…`)를 짓는다.
    없으면 지금처럼 빈 몸이다. `page` 를 주면 몸 `{page}` 를 실어 엔진이 그 설정 페이지의 주소(`/nabla/settings/<page>#token=…`, D670)를 짓는다 - 목록 밖의 값은
    엔진을 부르기 전에 400 이다(둘을 함께 주는 일도). `engine` 을 주면 몸 `{engine}` 을 실어 그 엔진의 설정 화면(`/nabla/engines/<id>`, D672 · 계약 6c)을
    짓는다 - 스레드 · 페이지 · 엔진 가운데 하나만 싣는다.
    모든 모드에서 비밀을 싣는 연결은 `secret_client` 다 - 이은 연결의 저쪽 끝이 이 OS 사용자의 프로세스임을 OS 의 연결표로
    잰 뒤에만 요청을 쓴다. 다른 Windows 사용자 · 서비스가 그 포트를 잡았으면(건강 답과 instance 를 흉내 내도) 비밀은 나가지 않고 502 `engine_unverified` 다
    (R1 P0 - 관리 모드의 instance 확인만으로는 그 instance 를 미리 읽어 되풀이하는 남을 막지 못했다). 관리 모드는 그 위에 건강부터 물어 감독이 그 엔진에 준
    instance 가 답할 때만 비밀을 보낸다(S6) - 같은 사용자의 다른 엔진 · 옛 엔진이 그 포트를 쥐었으면 비밀이 나가지 않는다."""
    import httpx

    if remote and _managed() is not None:
        raise EngineError(403, "loopback_only", "Open the chat from the Nabla app on this computer")
    _web, server, instance = _embed_origins()
    if remote and instance is not None:
        raise EngineError(403, "loopback_only", "Open the chat from the Nabla app on this computer")
    secret = read_embed_secret()
    if secret is None:
        raise EngineError(409, "engine_not_configured", "The chat engine is not set up on this computer", "Run nabla engine setup")
    if page is not None and (thread_id is not None or page not in SETTINGS_PAGES):
        raise _invalid("page must be one of the framed settings pages")
    # `engine` 은 Agent Hub 의 설정 화면(D672) - 스레드 · 페이지와 같이 보내지 않는다(엔진이 둘을 같이 받으면 400 이다, 계약 6 · 6c)
    if engine is not None and (thread_id is not None or page is not None):
        raise _invalid("The body holds one of threadId, page and engine")
    extra = ({"json": {"threadId": thread_id}} if thread_id is not None else {"json": {"page": page}} if page is not None
             else {"json": {"engine": engine}} if engine is not None else {})
    try:
        with secret_client(EMBED_TIMEOUT) as client:
            if instance is not None:
                seen = _read_health(client, server)
                if seen is None or seen.instance != instance:
                    raise EngineError(502, "engine_unreachable", "The chat engine did not answer as the engine Nabla started",
                                      "Wait a moment, then try again")
            answer = client.post(server + EMBED_TICKET_PATH, headers={EMBED_HEADER: secret, "Accept": "application/json"}, **extra)
    except PeerNotVerified:
        raise EngineError(502, "engine_unverified", PEER_UNVERIFIED, PEER_UNVERIFIED_HINT) from None
    except (httpx.HTTPError, OSError):
        raise EngineError(502, "engine_unreachable", "Nabla could not reach the chat engine", "Start the chat engine, then try again") from None
    if answer.status_code != 200:
        raise EngineError(502, "engine_refused", f"The chat engine refused the sign-in ticket ({answer.status_code})")
    try:
        doc = answer.json()
    except ValueError:
        doc = None
    path = doc.get("path") if isinstance(doc, dict) else None
    if not isinstance(path, str) or not _EMBED_PATH_RE.fullmatch(path) or "\\" in path:
        raise EngineError(502, "engine_bad_answer", "The chat engine answered without a sign-in path")
    return {"url": RUNTIME_BASE_PATH + path}


# ── 사람의 쓰기(5) ────────────────────────────────────────────────────────────
def set_switches(agent_id: str, body: Any) -> dict[str, Any]:
    """`PUT /api/engine/agents/{agentId}` - 프로필, `{localModel}`(이 PC 의 모델로 도는 편의 모델 바꾸기), `{tools}`(그 편에 붙은 Studio 도구의 온 목록),
    `{baseAgent, model?, effort?, permissionCeiling?, runtimeModeCeiling?}`(다른 계정이나 다른 회사로 옮기기, `agent_moves`) 또는
    `{enabled?, permissionCeiling?, runtimeModeCeiling?}`.
    켜기로 풀리지 않는 거절이 있는 편은 켤 수 없다(409, 까닭을 말한다). 끄기는 언제든 된다."""
    from backend import chat_local_agents, repository_edit

    body = _object(body)
    allowed = {"enabled", "permissionCeiling", "runtimeModeCeiling", "library", "localModel", "tools", "baseAgent", "model", "effort"} | builder_templates.PROFILE_KEYS
    # 옛 앱이 보내는 불리언은 호환용이다. 저장하지 않고 실제 상태를 돌려준다.
    if not body or set(body) - allowed - {"delegatable"}:
        raise _invalid("Send enabled, permissionCeiling, runtimeModeCeiling, baseAgent, localModel, tools, profileIcon, profileColor or profileHead")
    if ("localModel" in body or "tools" in body) and len(body) > 1:
        raise _invalid("Change the model or the tools separately from other settings")
    if "baseAgent" in body and set(body) - {"baseAgent", "model", "effort", "permissionCeiling", "runtimeModeCeiling"}:
        raise _invalid("Change the account separately from other settings")
    if "baseAgent" not in body and ("model" in body or "effort" in body):
        raise _invalid("Send model and effort together with baseAgent")
    for flag in ("enabled", "delegatable"):
        if flag in body and not isinstance(body[flag], bool):
            raise _invalid(f"Send {flag} as true or false")
    if "permissionCeiling" in body and body["permissionCeiling"] not in CEILINGS:
        raise _invalid("permissionCeiling must be plan, research, edits or full")
    if "runtimeModeCeiling" in body and body["runtimeModeCeiling"] not in RUNTIME_MODES:
        raise _invalid("runtimeModeCeiling must be one of " + ", ".join(RUNTIME_MODES))
    if "permissionCeiling" in body or "runtimeModeCeiling" in body:
        _resolve_ceiling_pair(body.get("permissionCeiling"), body.get("runtimeModeCeiling"))
    found = chat_local_agents.find(body["localModel"]) if "localModel" in body else None
    # 찾기와 쓰기를 `roster.delete_agent`(줄 걷기 → 편 지우기)와 같은 저장소 잠금 안에서 한다 - 그 사이에 들어온 켜기가 곧 사라질 편의 이름으로 줄을 새로
    # 쓰지 못한다(A/P3 재검: 전에는 설정 잠금만 잡아, 걷기와 편 지우기 사이의 쓰기가 지운 편의 켜진 줄을 남길 수 있었다). 잠금 순서는 저장소 → 설정 파일이다
    try:
        with repository_edit.transaction():
            return _set_switches(agent_id, body, found)
    except TimeoutError:
        raise EngineError(503, "unavailable", "Nabla is saving another change to its agents. Try again") from None


def _set_switches(agent_id: str, body: dict[str, Any], found: Optional[dict[str, Any]]) -> dict[str, Any]:
    from backend import chat_harness_agents

    item = find(agent_id)
    if item is None:
        raise EngineError(404, "not_found", "Nabla has no specialized agent with this id")
    if found is not None:
        from backend import chat_local_agents

        try:
            chat_local_agents.change_model(item, found)
        except ValueError as exc:
            raise _invalid(str(exc)) from None
        return owner_view(agent_id)
    if "baseAgent" in body:
        from backend import agent_moves

        access = {key: body[key] for key in ("permissionCeiling", "runtimeModeCeiling") if key in body}
        agent_moves.write(agent_moves.plan(item.own or item, read_settings().get(agent_id) or {}, body["baseAgent"], model=body.get("model"), effort=body.get("effort"), access=access))
        return owner_view(agent_id)
    if "tools" in body:
        from backend import skill_store, studio_tools

        tools = body["tools"]
        if not isinstance(tools, list) or not all(isinstance(ident, str) for ident in tools):
            raise _invalid("tools must list Studio tool ids")
        try:
            studio_tools.set_for_agent(agent_id, tools)
        except skill_store.SkillError as exc:
            raise _invalid(str(exc)) from None
        return owner_view(agent_id)
    if "library" in body:
        from backend import repository_edit

        library = body["library"]
        if (set(body) != {"library"} or not isinstance(library, dict)
                or set(library) - {"newSkills", "studioTools", "studioToolIds"}):
            raise _invalid("Save Studio items separately from profile or permission changes")
        doc = roster.get_agent(agent_id)
        if (item.assistant or item.team or not doc or doc.get("source") != roster.USER_SOURCE
                or roster.agent_class(doc) != roster.CUSTOM):
            raise _invalid("Choose a custom chat agent")
        try:
            names, ids = builder_library.bindings(library)
            if not names and not ids:
                raise _invalid("Choose a Studio item")
            updated = dict(doc)
            harness = dict(doc.get("harness") or {})
            if names:
                harness["skills"] = list(dict.fromkeys([*harness.get("skills", []), *names]))
                updated["harness"] = harness
            if ids:
                if item.summary["baseDriver"] == "localModel":
                    raise _invalid("An agent on a local model can't use this tool in chat yet")      # MCP 로 실리는 도구다(`chat_local_agents.build`)
                all_ids = list(dict.fromkeys([*doc.get("studioToolIds", []), *ids]))
                _check_studio_ids(all_ids, harness.get("mcp", []))
                updated["studioToolIds"] = all_ids
            with builder_library.publish(library):
                if updated != doc:
                    roster.save_agent(updated, base_version=repository_edit.version_of(doc))
        except ValueError as exc:
            raise _invalid(str(exc)) from None
        return owner_view(agent_id)
    if builder_templates.PROFILE_KEYS.intersection(body):
        from backend import agent_pictures, repository_edit

        if set(body) - builder_templates.PROFILE_KEYS:
            raise _invalid("Save the agent profile separately from its permissions")
        doc = roster.get_agent(agent_id)
        if item.assistant or item.team or not doc or doc.get("source") != roster.USER_SOURCE or roster.agent_class(doc) != roster.CUSTOM:
            raise _invalid("Choose a custom agent to change its profile")
        try:
            updated = {**doc, **builder_templates.profile(body)}
            if updated != doc:
                roster.save_agent(updated, base_version=repository_edit.version_of(doc))
            agent_pictures.forget(agent_id)      # 전에 고른 그림이 남으면 방금 고른 얼굴을 가린다
        except ValueError as exc:
            raise _invalid(str(exc)) from None
        return owner_view(agent_id)
    if body.get("enabled") is True and item.structural is not None:
        raise EngineError(409, item.structural["code"], item.structural["message"])
    if item.assistant is not None and body.get("delegatable") is True:
        # 설계 어시스턴트는 사람과 설계한다 - 다른 에이전트가 넘기는 일을 받지 않는다(D650, 위임 문은 늘 닫혀 있다)
        raise EngineError(409, "not_delegatable", f"Other agents cannot delegate to {item.summary['name']}. It designs with a person.")
    if item.assistant is not None and ("permissionCeiling" in body or "runtimeModeCeiling" in body):
        raise EngineError(409, "fixed_ceiling", f"{item.summary['name']}'s permission ceiling cannot be changed.")
    if item.team is not None and body.get("delegatable") is True:
        # 사람이 팀의 리더와 대화한다 - 다른 에이전트가 팀을 넘겨받지 않는다
        raise EngineError(409, "not_delegatable", f"Other agents cannot delegate to {item.summary['name']}. A person chats with its lead.")
    if item.team is not None and ("permissionCeiling" in body or "runtimeModeCeiling" in body):
        raise EngineError(409, "fixed_ceiling", f"{item.summary['name']}'s permission ceiling comes from its lead and the team.")
    if body.get("delegatable") is True and chat_harness_agents.only_person(item.summary) is not None:
        raise EngineError(409, "not_delegatable", chat_harness_agents.no_delegation(item.summary["name"], chat_harness_agents.of_row(item.summary)))
    # 칸 하나만 보낸 쓰기가 줄을 새로 지을 때 보내지 않은 칸은 지금 값이다 - 설계 어시스턴트 · 팀의 켬(기본)이 꺼지지 않게(D657)
    patch: dict[str, Any] = {}
    if "enabled" in body:
        patch["enabled"] = body["enabled"]
    if set(body) == {"delegatable"}:
        settings_writable()
        return owner_view(agent_id)
    if "permissionCeiling" in body or "runtimeModeCeiling" in body:
        resolved_ceiling, resolved_mode = _resolve_ceiling_pair(body.get("permissionCeiling"), body.get("runtimeModeCeiling"))
        patch["ceiling"] = resolved_ceiling
        patch["runtime_mode_ceiling"] = resolved_mode
    write_setting(agent_id, missing=ASSISTANT_DEFAULTS if item.assistant is not None or item.team is not None else None, **patch)
    if patch.get("enabled") is True and item.assistant is None and item.team is None:
        _turn_on(agent_id, was_on=item.summary["enabled"])
    return owner_view(agent_id)


def _turn_on(agent_id: str, *, was_on: bool) -> None:
    """꺼진 채 저장된 편(D754)을 사람이 켰다 - Chat 스위치와 함께 로스터의 `enabled` 도 켠다. 그 칸이 꺼진 채면 Chat 도 팀도 맡기기도 거절하는데, 커스텀 편에는 그것을 켤
    다른 스위치가 없다. 스위치를 먼저 쓰고 이것을 나중에 쓴다 - 사이에서 멈춰도 꺼진 쪽이다. 실패하면 스위치도 앞의 값으로 되돌린다. v2(Studio)의 켜짐은 `agent_specs` 의 것이다."""
    from backend import repository_edit

    doc = roster.get_agent(agent_id)
    if not doc or doc.get("enabled") is not False or doc.get("source") != roster.USER_SOURCE or doc.get("schema") == roster.SPEC_VERSION:
        return
    try:
        roster.save_agent({**doc, "enabled": True}, base_version=repository_edit.version_of(doc))
    except (OSError, ValueError) as exc:
        with suppress(OSError, EngineError):
            write_setting(agent_id, enabled=was_on)
        if isinstance(exc, OSError):
            raise EngineError(503, "unavailable", "Nabla could not turn this agent on. Try again") from None
        raise _invalid(str(exc)) from None


def owner_view(agent_id: str) -> dict[str, Any]:
    item = find(agent_id)
    if item is None:
        raise EngineError(404, "not_found", "Nabla has no specialized agent with this id")
    from backend import chat_harness_agents

    return {**chat_harness_agents.for_person(item.summary), **_owner_extras(item, read_settings())}


def _check_studio_ids(ids: list[str], mcp_ids: list[str]) -> None:
    if (len(ids) > 6 or len(mcp_ids) + len(ids) > MAX_OVERLAY_MCP
            or any("studio_" + key in mcp_ids for key in ids)):
        raise _invalid("Choose up to six Studio tools and sixteen distinct tools and MCP servers in total")


_CREATE_KEYS = {"id", "name", "description", "baseAgent", "localModel", "model", "effort", "instructions", "skills", "mcp", "permissionCeiling", "runtimeModeCeiling", "studioTools", "studioToolIds", "newSkills", "newTools"} | builder_templates.PROFILE_KEYS


def create_agent(body: Any) -> dict[str, Any]:
    """`POST /api/engine/agents` - Agent Hub 에서 사람이 특화 에이전트를 만든다. 늘 켜진 채다 - 본문으로 꺼짐을 고르지 못한다(`_CREATE_KEYS`)."""
    return owner_view(save_new_agent(body))


def save_new_agent(
    body: Any,
    *,
    enabled: bool = True,
    record: Optional[Callable[[str], None]] = None,
    created_by: Optional[dict[str, str]] = None,
) -> str:
    """특화 에이전트를 새로 쓰고 그 id 를 돌려준다. v1 커스텀 로스터 편(출처 `Agent Hub` · `made_as: custom` · `harness_mode: inherit`)과
    지시문이 있으면 `registry/souls/<id>.md`(없으면 soul 이 없다, D699 2), 고른 기반 등록 · 상한 · 켜짐(`enabled: true`)을 쓴다. 검증은 `roster.save_agent` 의 `roster.validate_agent` 와 스킬 · 카탈로그 검사를 지난다.
    기반 등록 대신 `localModel`(`ollama:<모델>` · `labs:<끝점>`)을 고르면 이 PC 의 그 모델로 도는 편을 만들고, 그 모델의 행도 같은 id 로 쓴다(`chat_local_agents`, D768).
    한 `repository_edit.transaction` 안에서 soul → 꺼진 설정 줄(기반 · 상한) → 모델 행 → 로스터 편 → 켜기 차례로 쓰고, 어느 쓰기가 실패하면 이 요청이 쓴 것을 거꾸로 걷는다
    (저장소 · 잠금 실패는 503, 거절된 문서는 400). 걷지 못한 것이 있으면 503 이 그렇다고 말한다. 앞선 실패가 남긴 같은 글의 soul 은 다른 쓰임이 부르지 않을 때만 같은 id 의 다시 만들기가 잇는다(`_leftover_soul`).
    `enabled=False` 는 비서가 만드는 길의 꺼진 채 만들기다(D754). Chat 스위치만 두지 않고 로스터의 `enabled` 도 끈다 - 줄이 없으면 켜진 것으로 읽는 곳(목록 · 맡기기 · 팀)이
    이 칸을 읽는다. 둘 다 사람이 Agent Hub 에서 켤 때 켜진다(`_set_switches`). `record(id)` 는 마지막에 부르는 곁 기록(호스트의 주인 기록)이고, 실패하면 쓴 것을 모두 걷는다.
    쓴 뒤에 다시 읽지 않는다 - 읽기 하나가 잠깐 막혔다고 이미 선 편을 실패로 말하지 않게."""
    from backend import agent_pictures, agent_specs, chat_harness_agents, chat_local_agents, repository_edit, safepath, studio_tools

    body = _object(body)
    if set(body) - _CREATE_KEYS - {"delegatable"}:    # 옛 앱의 입력은 모양과 사람 전용 제약만 확인한다
        raise _invalid("An agent holds id, name, description, baseAgent, localModel, model, effort, instructions, skills, mcp, permissionCeiling, runtimeModeCeiling, profileIcon, profileColor, profileHead, newSkills, newTools, studioToolIds and studioTools")
    body, found = chat_local_agents.prepare(body) if "localModel" in body else (chat_harness_agents.prepare(body), None)
    name = body.get("name")
    if not isinstance(name, str) or not roster.visible_name(name) or len(name.strip()) > 80 or "\n" in name:
        raise _invalid("name must be one line of 1-80 characters")
    description = body.get("description", "")
    if description is None:
        description = ""
    if not isinstance(description, str) or len(description) > 300 or "\n" in description:
        raise _invalid("description must be one line of at most 300 characters")
    # 지시문은 고를 수 있다(D699 2) - 비었거나 생략되면 soul 파일을 쓰지 않고 `harness.soul` 도 없다(그 CLI 자기 지시만 실린다). 명시적 null 은 문자열이 아니라 400 이다.
    text = body["instructions"] if "instructions" in body else ""
    if not isinstance(text, str):
        raise _invalid("instructions must be the agent's system prompt as text")
    text = text.lstrip(chr(0xFEFF)).replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > SOUL_LIMIT:
        raise _invalid(f"instructions are limited to {SOUL_LIMIT:,} characters")
    problems = agent_specs._text_problems("Instructions", text) + agent_specs._text_problems("Name", name) \
        + agent_specs._text_problems("Description", description)
    if problems:
        raise _invalid("; ".join(problems))
    skills = body.get("skills", [])
    if skills is None:
        skills = []
    if not isinstance(skills, list) or len(skills) > MAX_SKILLS or not all(isinstance(s, str) for s in skills):
        raise _invalid(f"skills must list up to {MAX_SKILLS} skill names")
    skills = list(dict.fromkeys(s if s.endswith(".md") else s + ".md" for s in skills))
    ceiling, stored_mode_ceiling = _resolve_ceiling_pair(body.get("permissionCeiling"), body.get("runtimeModeCeiling"))
    delegatable = body.get("delegatable", False)
    if not isinstance(delegatable, bool):
        raise _invalid("delegatable must be true or false")
    base_id, shape = (None, None) if found is not None else _cli_shape(body)
    if shape is not None and (unheld := read_only_refusal(_driver_of(shape), ceiling)) is not None:
        raise _invalid(unheld["message"])
    if delegatable and chat_harness_agents.on_your_key(on_harness := chat_harness_agents.harness_of(roster.get_agent(base_id) if base_id else None)):
        raise _invalid(chat_harness_agents.no_delegation(name.strip(), on_harness))
    model = body.get("model")
    harness: dict[str, Any] = {}
    effort = body.get("effort")
    if effort is not None:
        if not isinstance(effort, str) or not re.fullmatch(r"[a-z]{1,16}", effort):
            raise _invalid("effort must be one of the model's effort levels")
        harness["effort"] = effort
    if skills:
        harness["skills"] = skills
    raw_mcp = body.get("mcp", [])
    if raw_mcp is None:
        raw_mcp = []
    if not isinstance(raw_mcp, list) or len(raw_mcp) > MAX_OVERLAY_MCP or not all(isinstance(m, str) and m.strip() for m in raw_mcp):
        raise _invalid(f"mcp must list up to {MAX_OVERLAY_MCP} registered local stdio MCP server IDs")
    listed = body.get("studioToolIds") or []
    # 빌더가 지은 글틀은 에이전트 문서에 이름을 적고, 따로 저장한 도구는 도구 쪽에 붙은 에이전트를 적는다
    saved_tools = [ident for ident in listed if isinstance(ident, str) and studio_tools.can_attach(ident)] if isinstance(listed, list) else []
    try:
        profile = builder_templates.profile(body, defaults=True, taken=agent_pictures.taken())
        new_skills, studio_ids = builder_library.bindings({**body, "studioToolIds": [ident for ident in listed if ident not in saved_tools]} if saved_tools else body)
    except ValueError as exc:
        raise _invalid(str(exc)) from None
    if new_skills:
        harness["skills"] = list(dict.fromkeys([*skills, *new_skills]))
        if len(harness["skills"]) > MAX_SKILLS:
            raise _invalid(f"Choose up to {MAX_SKILLS} skills")
    mcp_ids = list(dict.fromkeys(m.strip() for m in raw_mcp))
    _check_studio_ids(studio_ids, mcp_ids)
    new_tools = body.get("newTools", [])
    if not isinstance(new_tools, list) or len(new_tools) + len(studio_ids) + len(saved_tools) > 6 or len(set(saved_tools)) != len(saved_tools):
        raise _invalid("Choose up to six Studio tools")
    agent_id = body.get("id")
    if isinstance(agent_id, str) and roster.exists(agent_id):    # 이미 있는 id 로는 도구의 시험을 돌리지 않는다. 남은 지시문 파일까지 보는 검사는 아래 잠금 안의 것이다
        raise _existing_agent()
    try:
        studio_tools.prove_new(new_tools)
    except ValueError as exc:
        raise _invalid(str(exc)) from None
    if mcp_ids:
        catalog = _registry_mcp_map()
        bad = [mid for mid in mcp_ids if _overlay_mcp_entry(catalog.get(mid)) is None]
        if bad:
            raise _invalid("mcp servers must be enabled secret-free local stdio servers in registry/mcp.json: " + ", ".join(bad[:5]))
        harness["mcp"] = mcp_ids
    with repository_edit.transaction():
        # 이 PC 의 모델로 도는 편은 제 모델 행과 같은 id 를 쓴다 - 이미 선 행의 id 를 고르면 남의 행을 덮는다
        rows = {row.get("id") for row in roster.model_rows()} if found is not None else set()
        if agent_id is None:
            try:
                agent_id = agent_specs._free_id(name, also=rows)
            except agent_specs.SpecError:
                raise EngineError(409, "conflict", "Choose a different name — Nabla could not make a free id from it") from None
        elif not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id):
            raise _invalid("id must be lowercase letters, digits, - or _, start with a letter and be at most 32 characters")
        soul_path = safepath.child(storage.registry_dir() / "souls", agent_id, ".md")
        if soul_path is None:
            raise _invalid("This id cannot name a prompt file")
        soul_text = text + "\n" if text else None
        leftover = soul_text is not None and _leftover_soul(agent_id, soul_path, soul_text)
        if agent_specs._taken(agent_id) and not leftover:
            raise _taken_conflict(agent_id, soul_path)
        if agent_id in rows:
            raise EngineError(409, "conflict", "That id is already used by another model", "Choose a different id")
        if soul_text is not None:
            harness["soul"] = f"{agent_id}.md"
        model_row = chat_local_agents.model_row(found, agent_id) if found is not None else None
        doc = {"id": agent_id, "name": name.strip(), "description": description.strip(),
               **(chat_local_agents.definition(model_row) if model_row is not None else shape), "harness": harness,
               "source": roster.USER_SOURCE,
               "provenance": {"source": "form", "imported_at": datetime.now().isoformat(timespec="seconds"), "origin": "Agent Hub",
                              "checksum": None, "made_as": roster.CUSTOM,
                              **({"created_by": dict(created_by)} if isinstance(created_by, dict) else {})}}
        doc.update(profile)
        if not enabled:
            doc["enabled"] = False                               # 로스터의 상태 칸이다 - 정의 파일은 사람이 만든 편과 같다(`roster._save_roster`)
        if studio_ids:
            doc["studioToolIds"] = studio_ids
        try:
            with builder_library.publish(body):
                errors = roster.validate_agent({**doc, "harness": {k: v for k, v in harness.items() if k != "soul"}})
                if errors:
                    raise _invalid("; ".join(errors))
                if model_row is None:
                    _check_model_choice(doc, model, effort)
                settings_writable()                              # 읽을 수 없는 설정 파일이면 아무것도 쓰기 전에 409 다
                # 쓰는 차례(R1 P1): soul → 꺼진 설정 줄(기반 계정 · 상한) → 로스터 편 → 켜기. 편은 늘 제 계정 · 상한 줄이 먼저 선 뒤에 생기고, 켜짐은 편이 선 뒤에만
                # 적힌다 - 어느 자리에서 멈춰도(프로세스가 죽어도) 상한 · 계정 없는 편이나 편 없는 켜진 줄이 남지 않는다. 예외는 쓴 것을 거꾸로 걷는다(`_undo_create`).
                # 기반 등록(계정 폴더가 사는 곳)은 이 PC 의 설정에 적는다 - 추적되는 로스터 파일에 계정 폴더를 적지 않는다(D173)
                wrote: list[str] = []
                made: Optional[list[Optional[bytes]]] = None
                try:
                    if soul_text is not None and not leftover:
                        atomic_io.create_text(soul_path, soul_text)  # `_taken` 뒤에 다른 손이 만든 파일은 덮지 않는다(FileExistsError)
                        wrote.append("soul")                         # 이어 쓴 잔여물은 이 요청이 쓴 것이 아니다 - 실패해도 되돌림이 지우지 않는다(A/P3)
                    write_setting(agent_id, enabled=False, ceiling=ceiling,
                                  runtime_mode_ceiling=stored_mode_ceiling, base_agent=base_id)
                    wrote.append("setting")
                    if model_row is not None:
                        storage.save_model(model_row)
                        wrote.append("model")
                    roster.save_agent(doc)
                    wrote.append("roster")
                    with studio_tools.register_for_agent(agent_id, new_tools, saved_tools):
                        if enabled:
                            write_setting(agent_id, enabled=True)
                        if record is not None:
                            made = _written(agent_id, soul_path)
                            record(agent_id)
                except BaseException as exc:
                    left = _undo_create(agent_id, soul_path, wrote, made)
                    if left:
                        _log.warning("agent create %s failed (%s) and left %s behind", agent_id, type(exc).__name__, ", ".join(left))
                        if "roster" in left:
                            raise EngineError(503, "unavailable", "Nabla saved the new agent but could not finish it or take it back. It stays off in chat "
                                              "with the account and access you chose. Delete it in Agent Hub and create it again") from None
                        raise EngineError(503, "unavailable", "Nabla could not save the new agent and could not remove all of what it wrote. Create it again "
                                          "with the same id and instructions to finish it") from None
                    if isinstance(exc, FileExistsError) and not wrote:
                        raise _taken_conflict(agent_id, soul_path) from None
                    if isinstance(exc, ValueError):
                        raise _invalid(str(exc)) from None
                    if isinstance(exc, (OSError, TimeoutError)):
                        raise EngineError(503, "unavailable", "Nabla could not save the new agent, and nothing was kept. Try again") from None
                    raise
        except ValueError as exc:
            raise _invalid(str(exc)) from None
    if model_row is not None:
        from backend import availability

        availability.forget_checks()                             # 방금 쓴 모델 행이 팀의 선택기에도 곧바로 선다
    return agent_id


def describe_base_for(
    base_id: Any,
    model_id: Any,
    submodel: Any = None,
    *,
    subscription_only: bool = True,
) -> dict[str, str]:
    """`agent_create(turn_on=True)` 가 묻기 전에 기반 · 모델 · 표시 문구를 검증해 푼다."""
    from backend import chat_harness_agents, task_conditions

    with roster.strict_io():
        chosen_base, chosen_model_id = base_for(base_id, model_id, subscription_only=subscription_only)
        body = chat_harness_agents.prepare({"baseAgent": chosen_base, **({"model": submodel} if submodel else {})})
        _, shape = _cli_shape(body)
        if submodel:
            _check_model_choice({"id": "preview", **shape}, body.get("model"), body.get("effort"))
        base_doc = roster.get_agent(chosen_base) or {}
        base_name = _text(base_doc.get("name"), 80) or chosen_base
        resolved_model = str(body.get("model") or task_conditions.model_options(chosen_base)[1] or chosen_model_id)
        runs_on = f"{base_name} ({resolved_model})" if resolved_model else base_name
        return {
            "base_id": chosen_base,
            "base_name": base_name,
            "model_id": chosen_model_id,
            "model": resolved_model,
            "runs_on": runs_on,
        }


def save_for_review(
    asked: dict[str, Any],
    *,
    record: Optional[Callable[[str], None]] = None,
    enabled: bool = False,
    can_edit: bool = False,
    created_by: Optional[dict[str, str]] = None,
    subscription_only: bool = False,
) -> tuple[str, str]:
    """비서가 청한 에이전트(D754 · D926)를 저장한다 → (새 id, 도는 모델 행의 id). 원격 MCP 의 `agent_create`(호스트 · 짝지은 PC)와 엔진의 `engine_agent_create` 제안이
    함께 쓴다. 사람이 Agent Hub 에서 만드는 문(`save_new_agent`) 그대로이고, 기본은 꺼진 채 `plan` 상한이다. `enabled=True` 면 사람의 확인(또는 Don't ask) 뒤에
    켜진 채 저장하며 `can_edit=True` 일 때만 상한을 `edits` 로 둔다. `subscription_only` 면 기반은 설치된 구독 앱뿐이다 - 사람이 켜 보기 전에 도는 편은 쓴 만큼 돈이 나가지 않는다."""
    from backend import chat_engines, chat_harness_agents, repository_edit

    try:
        with roster.strict_io(), repository_edit.transaction():
            base_id, model_id = base_for(asked.get("base_agent"), asked.get("model_id"), subscription_only=subscription_only)
            ceiling = "edits" if can_edit else "plan"
            named = (("description", "description"), ("instructions", "persona"), ("model", "submodel"))
            body = {
                "name": asked.get("name"),
                "baseAgent": base_id,
                **chat_harness_agents.held_access(base_id, ceiling),
                **{key: asked[field] for key, field in named if asked.get(field)},
            }
            aid = save_new_agent(body, enabled=enabled, record=record, created_by=created_by)
        if enabled:
            with suppress(Exception):
                chat_engines.tell_engine()
        return aid, model_id
    except repository_edit.DocumentConflict as exc:              # 저장소 잠금 자리를 믿을 수 없다(링크가 든 폴더)
        raise EngineError(409, "conflict", str(exc)) from None


def base_for(base_id: Any, model_id: Any, *, subscription_only: bool = False) -> tuple[str, str]:
    """(기반, 그 모델 행의 id). 규칙은 `_cli_shape` 하나다 - 기반을 말하지 않았으면 로스터 순서에서 그 규칙을 통과하는 첫 기반이다."""
    wanted = model_id.strip() if isinstance(model_id, str) and model_id.strip() else None
    subscription_bases = (*build_bases(), *spare_bases())
    if isinstance(base_id, str) and base_id.strip():
        chosen = base_id.strip()
        if subscription_only and chosen not in subscription_bases:
            raise _invalid(
                "Only installed subscription agents (Claude Code, Codex or Antigravity) can be used as a base here"
            )
        found = _cli_shape({"baseAgent": chosen})[1]["engine"]["model_id"]
        if wanted not in (None, found):
            raise _invalid(f"{chosen} runs on {found}, not {wanted}. Leave the model ID out or choose another installed agent")
        return chosen, found
    for candidate in subscription_bases:
        with suppress(EngineError):
            found = _cli_shape({"baseAgent": candidate})[1]["engine"]["model_id"]
            if wanted in (None, found):
                return candidate, found
    if wanted is not None:
        raise _invalid(f"No installed Claude Code, Codex or Antigravity agent runs on {wanted}. Leave the model ID out or choose an installed agent")
    raise EngineError(409, "no_base", "A new agent needs Claude Code, Codex or Antigravity. Ask your owner to add or turn on one of them in Agent Hub, then try again")


def _cli_shape(body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """`baseAgent` 와 `model` 이 고른 (기반 등록의 id, 그 기반의 CLI 로 도는 편의 실행 칸)."""
    from backend.executor.adapters.isolation import INHERIT

    base_id = body.get("baseAgent")
    base = roster.get_agent(base_id) if isinstance(base_id, str) else None
    if base is None or roster.agent_class(base) != roster.BASE:
        raise _invalid("baseAgent must be an installed agent such as claude or one of its accounts")
    if base.get("enabled") is False:
        raise _invalid("That installed agent is turned off. Turn it on in Agent Hub first")
    vendor = _vendor_of(base)
    model_id = (base.get("engine") or {}).get("model_id") if isinstance(base.get("engine"), dict) else None
    if _driver_of(base) is None or not isinstance(model_id, str):
        raise _invalid("Chat runs specialized agents built on Claude Code, Codex, Antigravity or DeepSeek — choose one of those installed agents")
    engine: dict[str, Any] = {"model_id": model_id}
    model = body.get("model")
    if model is not None:
        # Antigravity 의 모델 이름에는 빈칸과 괄호가 있다(D814) - 목록에 있는 이름인지는 `_check_model_choice` 가 본다
        if not isinstance(model, str) or vendor not in HARNESS_BASE_DRIVERS and not _SLUG_RE.fullmatch(model):
            raise _invalid("model must be a model name from the model catalog")
        engine["submodel"] = model
    permission = "enforced" if roster.permission_enforced(base) else "unenforced"
    return base_id, {"runtime": "cli", "engine": engine, "harness_mode": INHERIT, "transport": "headless",
                     "capabilities": {"agentic": True, "permission": permission}}


def agent_uses_soul(doc: dict, name: str) -> bool:
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    soul = harness.get("soul")
    notes = doc.get("notes") if isinstance(doc.get("notes"), str) else ""
    return (isinstance(soul, str) and soul.casefold() == name.casefold()
            or re.search(rf"(?:^|[\s,·]){re.escape('soul ' + name)}(?:$|[\s,·])", notes, re.IGNORECASE) is not None)


def soul_users(name: str) -> list[str]:
    """`registry/souls/<name>` 을 이름으로 부르는 다른 쓰임 - 사람이 읽는 이름 목록(비면 아무도 쓰지 않는다). 로스터 편의 `harness.soul`(Agent Hub · Studio · 가져오기 ·
    Del 이 지은 플랫폼 편이 다 여기에 적는다), 하네스 빌더가 구운 편의 덧말(`harness.knowledge_note` 의 `soul <이름>` - 다시 저장하면 그 파일을 다시 읽는다), 저장된
    팀 · 옛 생성 구조의 노드 `soul`(`bundle._referenced_assets` 와 같은 칸)이다. 구조 목록을 읽지 못하면 쓰는 것으로 센다(모르면 남의 것이다). 한계: 목록이
    건너뛰는 깨진 구조 파일(`storage._structure_file` 이 None)의 노드는 보지 못하고, 이름을 글로 적은 다른 파일(스킬 본문 · 손으로 쓴 설정)은 찾지 않는다.
    이름은 대소문자를 가리지 않고 맞댄다 - Windows 의 파일 체계에서 `Reviewer.md` 는 `reviewer.md` 와 같은 파일이다(대소문자를 가리는 체계에서는 더 많이 남의 것으로
    볼 뿐이다 - 잇지 않는 쪽으로만 틀린다)."""
    wanted = name.casefold()

    def same(value: Any) -> bool:
        return isinstance(value, str) and value.casefold() == wanted

    users: list[str] = []
    for doc in roster.list_agents():
        if not isinstance(doc, dict):
            continue
        if agent_uses_soul(doc, name):
            users.append(f"agent {doc.get('id')}")
    try:
        structures = storage._load_all_structures()
    except Exception:  # noqa: BLE001 - 구조를 읽지 못하면 그 파일을 쓰는지 모른다 - 남의 것으로 본다
        return users + ["a team Nabla could not read"]
    for sid, rec in structures.items():
        nodes = ((rec.get("struct") or {}).get("graph") or {}).get("nodes") or []
        if any(isinstance(node, dict) and same(node.get("soul")) for node in nodes):
            users.append(f"team {sid}")
    return users


def _leftover_soul(agent_id: str, soul_path: Path, soul_text: str) -> bool:
    """앞선 만들기가 걷지 못하고 남긴 soul 인가 - 로스터에 그 id 가 없고, 다른 어느 쓰임도 그 파일을 이름으로 부르지 않으며(`soul_users` - 로스터 편 · 하네스 편 ·
    팀 노드), 글이 이 요청과 바이트까지 같다. 그러면 같은 요청의 다시 만들기가 그 파일을 이어 쓴다(같은 바이트라 덮어도 잃는 것이 없다). 글이 다른 파일 · 남이 쓰는
    파일은 사람의 것일 수 있어 잇지도 덮지도 않는다(409 - `_taken_conflict` 가 그 파일과 까닭을 말한다)."""
    from backend import agent_specs, safepath

    if (roster.exists(agent_id) or agent_id in agent_specs._reserved() or safepath.reserved_device_name(agent_id)
            or agent_specs.apps_left(agent_id)):
        return False
    try:
        if soul_path.read_bytes() != soul_text.encode("utf-8"):
            return False
    except OSError:
        return False
    return not soul_users(soul_path.name)


def _existing_agent() -> EngineError:
    return EngineError(409, "conflict", "That agent already exists. Edit it in Agent Hub.")


def _taken_conflict(agent_id: str, soul_path: Path) -> EngineError:
    """쓸 수 없는 id 의 409 - 걸린 것이 남은 soul 파일뿐이면 그 파일(데이터 뿌리 기준)을 짚는다. 아무도 쓰지 않는 파일이면 앞선 만들기가 남겼을 수 있으니 지우면 된다고,
    다른 쓰임이 부르는 파일이면 그 쓰임을 말하고 다른 id 를 고르라고 한다(census R1 - 전에는 어느 파일인지 말하지 않아 다른 글의 다시 만들기가 영영 409 였다)."""
    from backend import agent_specs, safepath

    taken = "That id is already used by another agent or prompt file"
    if not roster.exists(agent_id) and agent_specs.apps_left(agent_id):
        # 지운 에이전트의 앱 연결이 그 id 로 남았다 - 새 에이전트는 빈 채로 시작하므로 그 id 를 잇지 않는다
        return EngineError(409, "conflict", "That id still has app connections from an agent that was removed", "Choose a different id")
    if roster.exists(agent_id):
        return _existing_agent()
    if agent_id in agent_specs._reserved() or safepath.reserved_device_name(agent_id) or not soul_path.exists():
        return EngineError(409, "conflict", taken)
    where = f"registry/souls/{soul_path.name}"
    users = soul_users(soul_path.name)
    if users:
        return EngineError(409, "conflict", f"That id's prompt file {where} is used by {', '.join(users[:3])}", "Choose a different id")
    return EngineError(409, "conflict", f"A prompt file {where} already exists and no agent uses it",
                       f"If an earlier create left it behind, remove {where} from the Nabla data folder and create the agent again, "
                       "or choose a different id")


def _written(agent_id: str, soul_path: Path) -> list[Optional[bytes]]:
    """새 편의 파일 셋(정의 · 켜짐 상태 · 프롬프트)의 지금 바이트. 없는 파일은 None 이다."""
    return [path.read_bytes() if path is not None and path.exists() else None
            for path in (roster.agent_path(agent_id), roster.state_path(agent_id), soul_path)]


def _undo_create(agent_id: str, soul_path: Path, wrote: list[str], made: Optional[list[Optional[bytes]]] = None) -> list[str]:
    """만들기의 되돌림 - 이 요청이 쓴 것(`wrote` - soul · 설정 줄 · 로스터 편)을 거꾸로 걷고, 걷지 못한 것의 이름을 돌려준다. 되돌림의 실패는 삼키지 않는다 - 부른 쪽이
    503 으로 알리고 로그에 남긴다. 남은 soul 은 같은 글의 다시 만들기가 잇고(`_leftover_soul`), 남은 설정 줄은 꺼진 채라 다시 만들기가 네 칸을 모두 다시 적는다.
    로스터 편이 남으면(걷기가 실패했거나 걷은 뒤에도 파일이 있으면) 설정 줄과 soul 은 걷지 않는다 - 남은 편이 그 둘(계정 · 상한이 적힌 꺼진 줄, 편이 부르는
    프롬프트)에 기대므로, 걷으면 프롬프트 없고 계정 · 상한 없는 편이 남는다(#663 재검토 R6-A A2). 503 이 말하는 대로 편은 고른 계정 · 접근으로 꺼진 채 남는다.
    편을 내는 도중에 끊겨 표지가 없어도(R7-A F3) 걷기 전에 편 파일을 찾아본다 - 있거나 찾지 못하면 아무것도 걷지 않고 셋 다 남은 것으로 알린다.
    `made`(`_written` - 다 쓴 뒤의 바이트)와 지금 파일이 다르면 그 사이에 누가 고친 편이다 - 그 사람의 것이라 걷지 않는다."""
    left: list[str] = []
    if "roster" in wrote:
        path = roster.agent_path(agent_id)
        try:
            survived = made is not None and _written(agent_id, soul_path) != made
            if not survived:
                atomic_io.unlink(path, missing_ok=True)
                survived = path is not None and path.exists()
        except Exception:  # noqa: BLE001 - 걷지 못한 편은 남은 편이다
            survived = True
        if survived:
            return [name for name in ("roster", "model", "setting", "soul") if name in wrote]
        with suppress(Exception):                                # 켜짐 상태 - 남아도 같은 id 의 다음 저장이 덮는다(`roster._save_roster`)
            atomic_io.unlink(roster.state_path(agent_id), missing_ok=True)
    elif "setting" in wrote:
        # 표지("roster")는 편을 낸 **뒤에** 적힌다 - 낸 바로 뒤에 끊기면 표지 없이 편이 서 있다(R7-A F3). 그러면 걷지 않고 그대로 둔다: 편도(누가 냈는지
        # 이 요청이 확정할 수 없다), 편이 기대는 설정 줄과 soul 도. 찾아보기 자체가 실패해도 남은 것으로 본다.
        try:
            path = roster.agent_path(agent_id)
            published = path is None or path.exists()
        except Exception:  # noqa: BLE001 - 모르면 남은 편이다
            published = True
        if published:
            return ["roster"] + [name for name in ("model", "setting", "soul") if name in wrote]
    steps = (("model", lambda: storage.delete_model(agent_id)),
             ("setting", lambda: forget_setting(agent_id)),
             ("soul", lambda: atomic_io.unlink(soul_path, missing_ok=True)))
    for name, undo in steps:
        if name not in wrote:
            continue
        try:
            undo()
        except Exception:  # noqa: BLE001 - 하나가 실패해도 나머지를 걷는다
            left.append(name)
    return left


def _check_model_choice(doc: dict[str, Any], model: Optional[str], effort: Optional[str]) -> None:
    """고른 모델 · 강도가 그 모델 행의 카탈로그 목록 안인가 - 목록 밖이면 엔진이 그 편을 거절하므로(`model_unavailable`) 만들 때 말한다."""
    if model is None and effort is None:
        return
    runs_on, level, _ = _runs_as(doc, roster.model_row(doc["engine"]["model_id"]), _driver_of(doc), [])
    if model is not None and runs_on is None:
        raise _invalid("model is not in the model catalog for that installed agent")
    if effort is not None and level is None:
        raise _invalid("effort is not one of that model's effort levels")


# ── 준비(`nabla engine setup`) ────────────────────────────────────────────────
# `setup(repair=False)` 의 거절 낱말 - 사람이 끈 능력 · 거둔 열쇠. CLI 는 이 둘을 다른 종료 코드로 낸다(상주 띄우개가 실패와 거절을 가른다)
REPAIR_REFUSALS = ("engine_disabled", "engine_key_revoked")
# 사람이 손으로 돌린 setup 이 꺼진 능력을 다시 켤 때의 감사 줄 - 보통의 연결 저장("Connection saved")과 가른다
REENABLED = "Chat engine setup turned the chat engine routes back on"


def _private_engine_dir() -> Path:
    from backend.private_paths import private_directory

    return private_directory(engine_dir())


def _write_key(key: str) -> None:
    _private_engine_dir()
    atomic_io.write_text(key_file(), key + "\n", mode=0o600)


def _ensure_secret() -> bool:
    """embed 비밀 파일을 둔다 - 이미 바르면 그대로(False), 없거나 틀리면 32 바이트 난수(16진수)를 쓴다(True). 기본 자리는 이 계정만 여는 폴더다.
    `NABLA_EMBED_SECRET_FILE` 로 고른 자리는 그 폴더가 있어야 하고 그 폴더의 권한은 사람의 몫이다(남의 폴더 권한을 통째로 바꾸지 않는다)."""
    if read_embed_secret() is not None:
        return False
    path = embed_secret_file()
    if _custom_secret_file():
        if not path.parent.is_dir():
            raise EngineError(400, "invalid_request", f"The folder for {EMBED_SECRET_ENV} does not exist")
    else:
        _private_engine_dir()
    atomic_io.write_text(path, secrets.token_bytes(32).hex() + "\n", mode=0o600)
    return True


def app_origins(control: str) -> str:
    """이 앱의 화면이 열리는 출처 전부(빈칸으로 가른다) - 제어면과 브라우저 허용 목록(`http_guard.ALLOWED_ORIGINS`: 개발 화면 · 데스크톱 셸 · tailnet · LAN). 이 PC 의 브라우저가
    그 주소를 열면 자동 로그인(D162 · D180)을 받으므로, 엔진은 에이전트가 조종하는 자기 브라우저가 그 주소들에 닿지 못하게 한다(D822)."""
    from backend import http_guard

    return " ".join(dict.fromkeys([control, *http_guard.ALLOWED_ORIGINS]))


def setup(*, rotate_key: bool = False, server: str = DEFAULT_CONTROL_PLANE, repair: bool = True) -> dict[str, Any]:
    """엔진 연결을 준비한다(멱등) - local 연결 `chat-engine`(능력은 `chat_engine` 하나만 켠다), 그 열쇠와 열쇠 파일, embed 비밀 파일. 이미 다 있으면 아무것도
    바꾸지 않는다. 열쇠 파일이 없거나 지금 열쇠가 아니면(Nabla 는 해시만 가져 옛 값을 되살릴 수 없다) 회전해서 다시 쓴다. 돌려주는 값에 열쇠는 없다 - 파일 경로와
    엔진의 환경 줄뿐이다.

    `repair=False`(`nabla engine setup --no-repair` - 사람 없이 도는 상주 띄우개 `serve-engine.ps1` 의 길)는 이미 있는 연결을 넓히지 않는다. 사람이 끈 능력을 다시
    켜지 않고(`engine_disabled`), 열쇠 레코드가 없는 연결(거둔 열쇠 - `connection_keys.revoke` 가 레코드를 지운다 - 이거나 아직 내지 않은 열쇠)에 새 열쇠를 내지
    않는다(`engine_key_revoked`). 둘 다 409 이고 아무것도 쓰지 않는다 - 끄기 · 거두기는 사람의 멈춤 스위치다(D655 2). 없는 연결을 처음 만들고 그 첫 열쇠를 내는
    것, 연결만 쓰고 끊긴 첫 준비를 잇는 것(어떤 열쇠도 낸 적이 없을 때뿐이다 - `connection_keys.none_issued`), 레코드가 있는 열쇠의 파일을 회전으로 되살리는
    것(사람이 이미 준 접근이다), embed 비밀은 `repair` 와 상관없이 한다. 사람이 손으로 돌리는 setup(`repair=True`)이 능력을 다시 켜면 감사 줄이 그
    말(`REENABLED`)이다 - 보통의 연결 저장과 섞이지 않는다."""
    from backend import connection_keys, tasks

    groups = _groups()
    control = _loopback_origin(server)
    if control is None:
        raise EngineError(400, "invalid_request", "--server must be a loopback address such as http://127.0.0.1:8000")
    changed: list[str] = []
    engine_dir().parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(engine_dir().parent / "engine-setup.lock"):
        conn = tasks.get_connection(CONNECTION_ID)
        if conn is not None and conn.get("revoked_at"):
            raise EngineError(409, "conflict", f"The connection {CONNECTION_ID} was revoked, and Nabla does not reuse a revoked connection id",
                              f"Remove inbox/connections/{CONNECTION_ID}.json, then run nabla engine setup again")
        if conn is not None and conn.get("kind") != "local":
            raise EngineError(409, "conflict", f"The connection {CONNECTION_ID} is not a local connection")
        if conn is None:
            can = {name: name == CAPABILITY for name in groups.CAPABILITIES}
            tasks.put_connection(CONNECTION_ID, {"kind": "local", "service": "other", "can": can, "allow": {}}, create_only=True)
            changed.append("connection")
        elif not groups.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
            if not repair:
                raise EngineError(409, "engine_disabled", "The chat engine connection is turned off in Nabla",
                                  "To turn it back on, run nabla engine setup yourself")
            # 능력 하나만 지금 문서에 고쳐 쓴다 - 앞서 읽은 `conn` 통째를 쓰면 그 사이 사람이 거둔 팀 · 작업 폴더 허락이 되살아난다(R1 P1)
            def turn_on(now: dict[str, Any]) -> Optional[dict[str, Any]]:
                if groups.capability_on(now.get("can"), now.get("kind"), CAPABILITY):
                    return None
                return {**now, "can": {**(now.get("can") or {}), CAPABILITY: True}}

            _, wrote = tasks.edit_connection(CONNECTION_ID, turn_on, said=REENABLED)
            if wrote:
                changed.append("capability")
        if connection_keys.status(CONNECTION_ID) is None:
            # 연결을 쓴 뒤 열쇠를 내기 전에 끊긴 첫 준비도 레코드가 없다(관리자 권한으로 켠 0.7.4 가 그랬다). 그것은 사람이 거둔 열쇠가 아니다
            if not repair and conn is not None and not connection_keys.none_issued():
                raise EngineError(409, "engine_key_revoked", "The chat engine connection has no key in Nabla. Its key was revoked or never issued",
                                  "To issue a new key, run nabla engine setup yourself")
            _write_key(connection_keys.issue(CONNECTION_ID)["key"])
            changed.append("key")
        elif rotate_key or not key_file_valid():
            _write_key(connection_keys.rotate(CONNECTION_ID)["key"])
            changed.append("key")
        if _ensure_secret():
            changed.append("embed_secret")
    return {"key_file": str(key_file()), "embed_secret_file": str(embed_secret_file()), "changed": changed,
            "env": {"NABLA_CONTROL_PLANE_URL": control, "NABLA_CONNECTION_ID": CONNECTION_ID,
                    "NABLA_CONNECTION_KEY_FILE": str(key_file()), EMBED_SECRET_ENV: str(embed_secret_file()),
                    APP_ORIGINS_ENV: app_origins(control)}}
