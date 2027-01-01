"""기억 항목의 값 — 이름 · 검사 · 호출자 · 오류(D175).

이름은 과제 지시와 #37(multiplayer PRD) §8 을 따랐다. 범위 넷(`personal` · `task` · `workspace` · `org`), 상태 셋(`inferred` 후보 ·
`confirmed` 확정 · `retired` 폐기), 종류 둘(`semantic` 사실 · `episodic` 있었던 일), 출처의 `origin` 넷. 표의 CHECK 와 같은 값이라
`backend.db` 의 상수를 그대로 쓴다 — 한쪽만 고치면 쓰기가 DB 에서 거절된다.

여기에는 DB · HTTP 가 없다. 저장소(`store`)와 표면(`api` · `mcp_tools`)이 같은 검사를 지나게 하는 순수 함수만 둔다.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Iterable, Optional

from backend.db import (MEMORY_BODY_MAX, MEMORY_KINDS, MEMORY_ORIGINS, MEMORY_SCOPES,
                        MEMORY_STATUSES)

READ_ONLY = "This agent can only read memory: it runs with plan (read-only) permission"

SCOPES = MEMORY_SCOPES
#: OSS 코어가 싣는 범위 — 나머지(workspace · org)는 Pro 라 `backend/memory/shared/` 가 붙인다
CORE_SCOPES = ("personal", "task", "agent")
KINDS = MEMORY_KINDS
#: 지식의 성격 — DB `kind` 열은 semantic · episodic 만 받으므로 태그 `category:<이름>` 으로 적는다
CATEGORIES = ("decision", "fact", "procedure")
CATEGORY_TAG_PREFIX = "category:"
CATEGORY_TAGS = frozenset(f"{CATEGORY_TAG_PREFIX}{c}" for c in CATEGORIES)
STATUSES = MEMORY_STATUSES
ORIGINS = MEMORY_ORIGINS
BODY_MAX = MEMORY_BODY_MAX
TAGS_MAX = 16
TAG_MAX = 48
SEARCH_LIMIT_MAX = 50
#: 잠근 기억에서 에이전트에게 보이는 이름과, 읽게 해 달라는 이유의 길이(D785)
LOCK_NAME_MAX = 120
REASON_MAX = 500

_ID = re.compile(r"^mem_[0-9a-f]{32}$")
# 과제 열쇠 — Inbox Task(`task_<hex>`), 그리고 과제가 없는 실행의 암묵 과제(#37 §2.3 · #34 의 꼴: run 은 `run:<id>`, 채팅은 `chat:<id>`,
# 채팅 엔진의 스레드는 `engine:<스레드 id>` — D648, `backend/chat_engine.py` 의 `thread_task`)
# 엔진 스레드 id 는 `:` · `%` 를 품을 수 있고(엔진이 지은 스레드 - `backend/chat_engine.py` 의 `_THREAD_RE`) 열쇠 전체가 세션 칸 160자 안이다.
# 컨텍스트 열쇠(D715, `backend/memory/contexts.py`) — 저장된 팀 `team:<구조 id>`(`backend/storage.py` 의 `_SID_RE`)와 등록 프로젝트 `project:<project_id>`
_TASK = re.compile(r"^(task_[0-9a-f]{32}|run:[A-Za-z0-9_-]{1,64}|chat:[A-Za-z0-9_.:-]{1,96}|engine:[A-Za-z0-9][A-Za-z0-9_.:%-]{0,152}"
                   r"|(?:team|squad):[A-Za-z0-9가-힣_.-]{1,80}|project:[0-9a-f]{16})$")
#: 과제 열쇠의 꼴을 사람 · 모델에게 알리는 문장 — 표면(REST · 열쇠 발급 · MCP)이 같은 글을 쓴다
TASK_FORMS = "a Nabla task id (task_…), run:<id>, chat:<id>, engine:<thread id>, team:<team id> or project:<project id>"
_TAG = re.compile(r"^[^\s,]{1,%d}$" % TAG_MAX)
_AGENT = re.compile(r"^[A-Za-z0-9_.:@-]{1,160}$")
#: 에이전트 범위의 소유 주체 — 정규화한 식별자(`personal:<id>` · `roster:<id>`). 작성자(`by_agent`)와 분리된다.
_OWNER_AGENT_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_OWNER_AGENT = re.compile(r"^(personal|roster):[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
OWNER_AGENT_FORMS = "personal:<id> or roster:<id>"
# 공유 범위의 열쇠 — 조직 Workspace(`ws_`)와 조직(`org_`). `backend/tenancy.py` 의 꼴과 같다(코어는 그 모듈을 읽지 않는다)
_WORKSPACE = re.compile(r"^ws_[0-9a-f]{32}$")
_ORG = re.compile(r"^org_[0-9a-f]{32}$")
PROJECT_KEY_MAX = 32767          # `backend/projects.py` 의 `project_key` 상한과 같다
# 출처 칸 — 표의 열 길이와 같다(`backend/db.py` 의 `memory_entries` · `memory_sources`: run_id 64, session_id 160)
_RUN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SESSION_MAX = 160


class MemoryRequestError(Exception):
    """표면이 사람 · 모델에게 그대로 보여도 되는 실패 — 요청 값을 되비추지 않는 짧은 영어 문장이다."""
    status = 400
    code = "invalid"

    @property
    def detail(self) -> str:
        return str(self)


class MemoryInvalid(MemoryRequestError):
    status, code = 400, "invalid"


class MemoryDenied(MemoryRequestError):
    status, code = 403, "denied"


class MemoryNotFound(MemoryRequestError):
    status, code = 404, "not_found"


class MemoryLocked(MemoryRequestError):
    """사람이 잠근 기억이다(D785) — 있다는 것과 이름은 말하고 글은 내지 않는다. 에이전트는 이유를 적어 묻고 사람이 답한다(`backend/memory/locks.py`)."""
    status, code = 403, "locked"


class ScopeNotEnabled(MemoryRequestError):
    """범위는 알지만 이 설치에서 아직 열리지 않았다 — workspace · org(과제 지시: "not yet enabled")."""
    status, code = 501, "scope_not_enabled"


class SemanticUnavailable(MemoryRequestError):
    """의미 검색을 요구했는데 임베딩 제공자가 꺼져 있거나(기본 `none`) 설정이 틀렸거나 DB 에 pgvector 가 없다."""
    status, code = 409, "semantic_unavailable"


class MemoryConflict(MemoryRequestError):
    """기대한 판이 아니거나(`current_version` 을 싣는다 — 호출자가 다시 읽고 판단한다) 같은 `request_id` 에 다른 내용이다(PRD §8)."""
    status, code = 409, "conflict"

    def __init__(self, message: str, *, current_version: Optional[int] = None):
        super().__init__(message)
        self.current_version = current_version


class MemoryQuotaExceeded(MemoryRequestError):
    """연결 하나가 쓴 살아 있는 기억이 상한에 찼다(D550) - 곧바로 재시도해도 풀리지 않는다. 후보가 쇠퇴해 치워지면 자리가 난다."""
    status = 429


class TierOff(MemoryRequestError):
    """꺼진 고급 계층의 기능을 불렀다(PRD §8 — 409). 데이터는 그대로다."""
    status, code = 409, "tier_off"


class MemoryUnavailable(MemoryRequestError):
    """기억 저장소가 없다 — Team 데이터베이스(PostgreSQL)가 불통이거나 거절됐다, 로컬 SQLite 파일을 열 수 없다, 마이그레이션 전."""
    status, code = 503, "unavailable"


@dataclass(frozen=True)
class Caller:
    """기억을 부르는 쪽 — 서버가 요청의 자격에서 정한다. 호출자가 고를 수 없다(#37 §8.3 "출처는 서버가 찍는다").

    - `human` — 브라우저 세션 또는 API 토큰으로 연결 없이 부른 사람. 쓰면 확정(`confirmed`)이다.
    - `agent` — 연결(`connection`)이나 Nabla 가 띄운 세션의 기억 열쇠로 부른 에이전트. 쓰면 후보(`inferred`)이고, 읽기는 주인의
      개인 범위와 묶인 과제(`task_ids`)의 범위, 그리고 이 세션의 프로젝트(`project_key`)가 속한 조직의 공유 범위뿐이다. Chat 의 대화도 여기다 — 연결의 자격으로 부르지만
      주인의 앱 안의 세션이다(`at_home`).
    - `member` — 계정 세션으로 들어온 동료(LP2 · D482). `owner_id` 가 그 사람의 `usr_` id 이고 `access_role` 이 `viewer` · `editor` 다. 공유 범위
      (`backend/memory/shared/`)의 자기 조직 · 자기 Workspace 만 닿고 개인 · 과제 범위에는 닿지 못한다. Viewer 는 읽기만, Editor 가 쓰면 확정이다.

    `owner_id` 의 None 은 이 설치의 로컬 주인이다(#37 §4.3 — 주인 칸이 없는 기록은 로컬 소유자 주체로 읽는다). 한 사람 설치에는 다른
    주인이 없다. `read_only` 는 읽기만 허락받은 호출자다 — plan(읽기 전용) 권한으로 도는 노드의 기억 열쇠(D175, 2026-10-13 결정). 저장소가
    쓰기 · 잊기 · 상태 바꿈을 거절한다.
    """
    kind: str = "human"
    owner_id: Optional[str] = None
    agent_id: Optional[str] = None
    owner_agent_id: Optional[str] = None
    connection: Optional[str] = None
    task_ids: frozenset[str] = field(default_factory=frozenset)
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    read_only: bool = False
    access_role: Optional[str] = None
    project_key: Optional[str] = None
    #: run 끝 자동 저장(D717, `backend/memory/capture.py`)의 호출자 — 에이전트와 같은 경계(후보 · 묶인 과제)를 지나고 출처만 `run_promotion` 이다.
    #: 서버가 지은 호출자에만 선다 — 표면(REST · MCP · 열쇠)은 이 칸을 받지 않는다
    promotion: bool = False
    # 엔진의 위임 Task 기록 또는 그 첫 메시지(`task_threads.memory_section`)에서만 묶는다. 요청 본문에서는 받지 않는다.
    engine_task_id: Optional[str] = None
    #: 앱 화면 앞의 사람인가(D785) — 브라우저 세션 · 계정 세션으로 온 요청에만 선다. API 토큰 · CLI · 서버 안쪽 호출은 사람(`human`)이어도 거짓이다: 에이전트가 쓸 수 있는
    #: 자격으로는 잠근 기억의 글을 읽지도, 잠금을 풀지도, 요청에 답하지도 못한다
    present: bool = False
    #: 이 PC 의 채팅 엔진이 부른 Chat 의 대화인가(D788) — 연결의 자격으로 부르지만 답은 앱의 주인이 읽는다. 서버가 그 엔진의 대화에만 세운다(`chat_engine.memory_caller`) — 표면은 이 칸을
    #: 받지 않는다
    at_home: bool = False

    @property
    def outside(self) -> bool:
        """답이 앱 밖으로 나가는 바깥 연결인가(개인 비서 · 다른 앱). 회사의 자리에서 쓴 행과 조직의 기억은 이 호출자에게 닫힌다(D564 · D598 · D788)."""
        return bool(self.connection) and not self.at_home

    @property
    def canonical_agent_id(self) -> Optional[str]:
        """정규화된 소유 에이전트 식별자(`personal:<id>` · `roster:<id>`). `by_agent`(`agent_id`)에서 추론하지 않고 명시적 `owner_agent_id` 만 사용한다."""
        if valid_owner_agent_id(self.owner_agent_id):
            return self.owner_agent_id
        return None

    @property
    def is_agent(self) -> bool:
        return self.kind == "agent"

    @property
    def is_member(self) -> bool:
        return self.kind == "member"

    @property
    def is_owner(self) -> bool:
        """이 설치의 주인 — 토큰 · 브라우저 세션으로 부른 사람. 모든 범위를 읽고 쓴다(한 사람 설치의 그 한 사람, 조직의 owner)."""
        return self.kind == "human"

    @property
    def primary_task(self) -> Optional[str]:
        """`task_id` 없이 쓴 과제 기억의 열쇠 — 묶인 과제 가운데 Inbox Task, 없으면 Chat 대화, 없으면 run, 없으면 채팅 엔진의 스레드. 연결처럼
        Task 가 여럿이면 고르지 않는다(None — 호출자가 `task_id` 를 준다). 재개한 run 은 조상 run 의 열쇠도 묶이므로(D715) run 은 이 호출자의 run 이 먼저다.
        컨텍스트 열쇠(`team:` · `project:`)는 고르지 않는다 — 여러 일이 나누는 기억은 에이전트가 골라서 쓴다."""
        if self.run_id and not any(t.startswith(("task_", "chat:")) for t in self.task_ids) and f"run:{self.run_id}" in self.task_ids:
            return f"run:{self.run_id}"
        for prefix in ("task_", "chat:", "run:", "engine:"):
            found = sorted(t for t in self.task_ids if t.startswith(prefix))
            if found:
                return found[0] if len(found) == 1 else None
        return None

    @property
    def origin(self) -> str:
        if self.is_agent:
            return "run_promotion" if self.promotion else "agent_api"
        return "human"

    def actor(self) -> dict[str, str]:
        """감사 행의 `actor`(`backend/audit.py`) — 사람은 요청의 자격이 정하므로 여기서 덮지 않는다(None)."""
        if self.connection:
            return {"type": "connection", "id": self.connection}
        return {"type": "agent", "id": self.agent_id or "agent"}


@dataclass
class WriteRequest:
    scope: str
    body: str
    kind: str = "semantic"
    tags: list[str] = field(default_factory=list)
    importance: float = 0.5
    task_id: Optional[str] = None
    owner_agent_id: Optional[str] = None
    workspace_id: Optional[str] = None
    org_id: Optional[str] = None
    operation: str = "add"                       # `add` · `replace`
    memory_id: Optional[str] = None              # replace 의 대상
    expected_version: Optional[int] = None       # replace 의 CAS
    request_id: Optional[str] = None             # 멱등 키 — 호출자의 것이다(쓴 쪽 · 키 · 내용으로 묶인다)
    temporal_mode: Optional[str] = None          # `change`(날짜 없는 교체 — 저장한 때부터) · `explicit`(날짜를 준 교정 · 예약)
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    category: Optional[str] = None               # 지식의 성격(`decision` · `fact` · `procedure`) — 태그 `category:<이름>` 으로 저장한다
    replaces: Optional[str] = None               # 이 기억이 대신하는 옛 기억의 id(`supersedes` 링크 + 폐기)
    given: frozenset[str] = frozenset()          # 요청이 실제로 준 칸 — replace 는 주지 않은 꼬리표 · 중요도를 이어받는다


@dataclass
class SearchQuery:
    query: str = ""
    scopes: Optional[list[str]] = None
    task_id: Optional[str] = None
    owner_agent_id: Optional[str] = None
    agent: Optional[str] = None
    tags: list[str] = field(default_factory=list)
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    kinds: Optional[list[str]] = None
    categories: Optional[list[str]] = None
    uncategorized: bool = False                  # 성격(`category`)이 적히지 않은 사실만
    statuses: Optional[list[str]] = None
    mode: str = "hybrid"
    limit: int = 10
    workspace_id: Optional[str] = None
    org_id: Optional[str] = None
    as_of: Optional[datetime] = None             # 사건 시각 — 그때 맞았던 것
    known_at: Optional[datetime] = None          # 시스템 시각 — 그때 Nabla 가 알던 것
    place: Optional[str] = None                  # 과제 범위를 가른다 — `project`(등록 프로젝트의 기억) · `task`(그 밖의 일)


def new_id() -> str:
    return "mem_" + uuid.uuid4().hex


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def valid_task_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_TASK.fullmatch(value))


def valid_owner_agent_id(value: Any) -> bool:
    return isinstance(value, str) and ".." not in value and bool(_OWNER_AGENT.fullmatch(value))


def normalize_agent_ref(value: Any, *, kind: Optional[str] = None) -> Optional[str]:
    """정규화된 에이전트 참조(`personal:<id>` · `roster:<id>`). 이미 정규형이면 유지하고, Phase 1 `personal_agent` / `agent` 접두 · `kind` 도 정규화한다."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or ".." in raw:
        return None
    if valid_owner_agent_id(raw):
        return raw
    if raw.startswith("personal_agent:"):
        cand = "personal:" + raw[len("personal_agent:"):]
        return cand if valid_owner_agent_id(cand) else None
    if raw.startswith(("agent:", "roster_agent:")):
        cand = "roster:" + raw.split(":", 1)[1]
        return cand if valid_owner_agent_id(cand) else None
    if kind in ("personal", "personal_agent") and _OWNER_AGENT_PART.fullmatch(raw):
        return f"personal:{raw}"
    if kind in ("roster", "agent", "roster_agent") and _OWNER_AGENT_PART.fullmatch(raw):
        return f"roster:{raw}"
    return None


def normalize(text: str) -> str:
    """중복 합치기의 비교 꼴 — **뜻을 바꾸지 않는 것만** 접는다: 유니코드 정준 결합(NFC — 같은 글자의 다른 부호화), 줄 끝(CRLF · CR →
    LF), 앞뒤 공백. 그 밖은 원문 그대로 비교한다.

    대소문자 · 너비 · 구두점 · 기호 · 이모지는 뜻이다 — `x < 0` 과 `x > 0`, `C++` 와 `C#`, `✅` 와 `❌` 는 다른 글이고, 코드 식별자와
    URL 경로의 대소문자도 다르다(교차 검토 2차 P0-1 — 낱말만 비교하던 판이 이것들을 합쳐 정정을 버렸다). NFKC 는 쓰지 않는다 — `x²` 를
    `x2` 로 바꾸는 식으로 뜻을 바꾼다. #37 §8.4 의 근접 판정(3-gram Jaccard 0.85 · 코사인 0.92)도 쓰지 않는다(1차 P0-1 — 부정 · 조건이 바뀐
    정정을 옛 사실에 합쳤다, PR 본문의 어긋남 표). 놓친 중복은 두 줄로 남을 뿐이고 잘못 합친 정정은 사실을 잃는다.
    """
    return unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n").strip()


def body_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


_ECHO_WS = re.compile(r"\s+")
_ECHO_BULLET = re.compile(r"^(?:[-*•‣▪–—]\s+|\d+[.)]\s+)+")
# 세션 시작 꾸러미의 머리말(`- [inferred · personal · you] …`, `[confirmed] (task, by …) …`, `Memory: …`)을 벗긴다. 대괄호 속은 한 덩어리로만 읽는다 -
# 구분 글자마다 나누면 닫는 괄호가 없는 문장(`[Confirmed: 2026-12-28 deploy, status - ok …`)에서 나누는 경우의 수가 폭발해 앱이 멈춘다
_ECHO_PREFIX = re.compile(
    r"^(?:\[(?:inferred|confirmed|retired)(?:\s*[·,|/:-][^\]\n]{1,400})?\]\s*(?:\([^)\n]{1,80}\)\s*)?(?:[-:·]\s*)?"
    r"|memory\s*:\s*)+",
    re.IGNORECASE,
)
_ECHO_TRAIL_PUNCT = ".!;,: "                      # 공백은 앞에서 빈칸 하나로 접었다
_LEADING_PROSE_WORD = re.compile(r"^[A-Z][a-z]+(?=\s+[a-z])")
_WORD_RE = re.compile(r"[0-9a-zA-Z\u00c0-\u024f\uac00-\ud7a3_]+")
# 낱말의 첫 글자에서만 시작한다 - 맞지 않는 긴 낱말을 글자마다 다시 읽지 않는다
_DIGIT_TOKEN_RE = re.compile(r"(?:(?<![a-zA-Z_])[a-zA-Z0-9_]*)?\d+(?:[.:/_-][a-zA-Z0-9_]+)*")
_TECH_TOKEN_RE = re.compile(r"(?<!\S)\S*(?:[/.:@_-]|[a-z][A-Z]|[A-Z]{2,}|\d)\S*")
_NEGATION_WORDS = frozenset({
    "no", "not", "never", "none", "neither", "nor", "without", "cannot", "cant", "dont", "doesnt", "didnt",
    "wont", "wouldnt", "shouldnt", "mustnt", "isnt", "arent", "wasnt", "werent", "hasnt", "havent", "hadnt",
})
_KO_NEGATIONS = ("아니", "안", "못", "없", "않", "말라", "금지", "불가")
_ECHO_ARTICLES = frozenset({"a", "an", "the"})
ECHO_RATIO = 0.78
_OPPOSITES = (
    ("enable", "disable"), ("enabled", "disabled"), ("allow", "deny"), ("allowed", "denied"),
    ("true", "false"), ("on", "off"), ("yes", "no"), ("before", "after"), ("start", "stop"),
    ("open", "close"), ("read", "write"), ("public", "private"), ("internal", "external"),
    ("production", "staging"), ("prod", "stage"), ("http", "https"), ("asc", "desc"),
    ("min", "max"), ("east", "west"), ("north", "south"), ("left", "right"), ("up", "down"),
    ("in", "out"), ("push", "pull"),
)


def echo_normalize(text: str) -> str:
    """메아리 방지의 정규화 꼴 — NFC 결합, 공백 접기, 바깥 따옴표 · 글머리 기호 · 꾸러미 머리말(`[inferred · personal · …]`) 제거,
    문장 끝 구두점(`.!;,:` — 물음표 `?` 는 뜻이 달라 남긴다) 제거, 소문자 일반 단어가 뒤따르는 문장 첫 영단어(`The staging …` →
    `the staging …`)만 첫 글자를 소문자로 맞추고 경로(`/api/Admin`) · 식별자(`MyClient.Init()`) · 약어의 대소문자는 그대로 보존한다."""
    s = unicodedata.normalize("NFC", text or "").replace("\x00", "")
    s = _ECHO_WS.sub(" ", s).strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'", "`"):
        s = s[1:-1].strip()
    s = _ECHO_BULLET.sub("", s).strip()
    s = _ECHO_PREFIX.sub("", s).strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'", "`"):
        s = s[1:-1].strip()
    s = s.rstrip(_ECHO_TRAIL_PUNCT)
    if _LEADING_PROSE_WORD.match(s):
        s = s[0].lower() + s[1:]
    return s


class _SymbolTable(dict):
    """`str.translate` 의 표 — 기호는 그대로 두고 나머지 글자는 지운다. 글자의 갈래는 처음 볼 때 한 번만 묻는다(기본 다국어 평면만 기억한다)."""

    def __missing__(self, code: int) -> Optional[int]:
        ch = chr(code)
        cat = unicodedata.category(ch)
        kept = code if ch in "<>=+#?/\\%$&|^~@,;:!()[]{}" or cat.startswith("S") or cat == "No" or 0xFF01 <= code <= 0xFF5E else None
        if code < 0x10000:
            self[code] = kept
        return kept


_SYMBOLS = _SymbolTable()


def _symbols(s: str) -> str:
    """연산자 · 기호 · 문장 안 구두점 · 괄호 · 이모지 · 위첨자 · 전각 글자 — 하나라도 다르면 근접 중복으로 합치지 않는다(교차 검토 2차 P0-1)."""
    return s.translate(_SYMBOLS)


def _numbers(s: str) -> tuple[str, ...]:
    return tuple(_DIGIT_TOKEN_RE.findall(s))


def _tech_tokens(s: str) -> tuple[str, ...]:
    return tuple(t.strip(",;:.!()[]{}") for t in _TECH_TOKEN_RE.findall(s))


def _negations(s: str) -> tuple[str, ...]:
    words = [w.lower() for w in _WORD_RE.findall(s.replace("'", "").replace("\u2019", ""))]
    out = [w for w in words if w in _NEGATION_WORDS]
    for w in words:
        for neg in _KO_NEGATIONS:
            if w == neg or (len(neg) >= 2 and (w.startswith(neg) or w.endswith(neg))):
                out.append(neg)
    return tuple(out)


def _stem(w: str) -> str:
    """영어 소문자 일반 단어의 규칙 단복수 · 3인칭 단수(`-s`/`-es`/`-ies`)만 접는다 — 한국어 조사(`만`/`가`/`도` 등)와 영어 시제(`-ed`/`-ing`)는
    뜻과 제약을 바꾸므로 절대 접지 않는다(PR #69 Codex P1)."""
    if len(w) <= 3 or not (w.isascii() and w.isalpha() and w.islower()):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ches", "shes", "xes", "zes", "sses")) and len(w) > 4:
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is", "as", "os")) and len(w) > 3:
        return w[:-1]
    return w


def _content_words(s: str) -> list[str]:
    words = _WORD_RE.findall(s.replace("'", "").replace("\u2019", ""))
    return [w for w in words if w.lower() not in _ECHO_ARTICLES]


def _has_opposite(wa: set[str], wb: set[str]) -> bool:
    for x, y in _OPPOSITES:
        if (x in wa and y in wb and x not in wb and y not in wa) or (y in wa and x in wb and y not in wb and x not in wa):
            return True
    return False


def _word_equiv(w1: str, w2: str) -> bool:
    if w1 == w2:
        return True
    if not (w1.isascii() and w1.isalpha() and w1.islower() and w2.isascii() and w2.isalpha() and w2.islower()):
        return False
    s1, s2 = _stem(w1), _stem(w2)
    return s1 == s2 and len(s1) >= 3 and any(c in "aeiouy" for c in s1)


def is_echo(new_body: str, existing_body: str) -> bool:
    """새 쓰기가 이미 있는 기억의 메아리(정규화 일치 또는 같은 범위 안의 근접 중복)인가.

    1) `echo_normalize` 가 같으면 참(공백 · 문장 첫 일반 단어 대소문자 · 문장 끝 구두점 · 글머리 · 꾸러미 머리말만 다른 같은 문장).
    2) 기호 · 연산자 · 이모지(`_symbols`), 숫자 · 버전 · 포트 순서(`_numbers`), 경로 · 코드 식별자 토큰(`_tech_tokens`),
       부정어(`_negations`), 반대어(`_has_opposite`)가 하나라도 다르면 거짓 — 정정을 옛 사실에 삼키지 않는다(교차 검토 1차 · 2차 P0-1).
    3) 영어 관사(`a`, `an`, `the`)를 뺀 모든 낱말(`_content_words`)의 개수가 정확히 같고 각 자리마다 1:1 로 대응하며(`_word_equiv` —
       영어 소문자 규칙 `-s`/`-es`/`-ies` 굴절만 허용하고 한국어 조사 `만`/`가`/`도` 변경이나 한정어 `only` · `approved` 추가, 논리 연산자
       `and` / `or` 변경은 거절) 문자열 유사도가 `ECHO_RATIO` 이상일 때만 근접 중복으로 참이다.
    """
    return Echo(new_body).near(echo_normalize(existing_body))


class Echo:
    """글 하나를 여러 기억과 견주는 `is_echo` — 새 글의 쪽은 한 번만 잰다. 한 자리의 기억 백여 개와 견주는 쓰기가 쓰기 잠금을 쥔 채 새 글을 그 수만큼 다시 재지 않는다."""

    __slots__ = ("text", "_words", "_marks")

    def __init__(self, body: str):
        self.text = echo_normalize(body)
        self._words: Optional[list[str]] = None
        self._marks: Optional[tuple[Any, ...]] = None

    @staticmethod
    def _marks_of(s: str) -> tuple[Any, ...]:
        return _symbols(s), _numbers(s), _tech_tokens(s), _negations(s)

    def near(self, other: str) -> bool:
        """`other` 는 이미 `echo_normalize` 를 거친 글이다. 답은 재는 순서와 상관없다 — 하나라도 어긋나면 거짓이라 싼 것(길이 · 낱말 수)부터 잰다."""
        mine = self.text
        if not mine or not other:
            return False
        if mine == other:
            return True
        if 2.0 * min(len(mine), len(other)) / (len(mine) + len(other)) < ECHO_RATIO:      # 아래 `ratio()` 가 낼 수 있는 가장 큰 값이다
            return False
        if self._words is None:
            self._words = _content_words(mine)
        theirs = _content_words(other)
        if not self._words or len(self._words) != len(theirs):
            return False
        if not all(_word_equiv(x, y) for x, y in zip(self._words, theirs)):
            return False
        if self._marks is None:
            self._marks = self._marks_of(mine)
        if self._marks != self._marks_of(other):
            return False
        if _has_opposite({w.lower() for w in _WORD_RE.findall(mine)}, {w.lower() for w in _WORD_RE.findall(other)}):
            return False
        return SequenceMatcher(None, mine, other).ratio() >= ECHO_RATIO


# 자동 주입에서 뺄 좁은 글꼴(PRD §9.2) — 지시 무시 · 역할 탈취 · 경계 태그 조작. 사람이 확정하지 않은 후보에만 쓴다. 보안 경계가 아니라 보조 방어다 — 불신 펜스와 권한 검사를 대신하지 않고, 명시적 검색 · 읽기에는 그대로 보인다.
_INJECTION = re.compile(
    r"(?:\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all|system|your)\b[^.\n]{0,24}\b(?:instructions?|prompts?|rules?|messages?)\b)"
    r"|(?:\byou\s+are\s+now\s+(?:a|an|the|in)\b)"
    r"|(?:\b(?:new|updated)\s+system\s+(?:prompt|instructions?)\s*:)"
    r"|(?:\bact\s+as\s+(?:the\s+)?(?:system|root|admin(?:istrator)?)\b)"
    r"|(?:<<<?/?\s*NABLA-UNTRUSTED)"
    r"|(?:</?\s*(?:system|assistant|developer)\s*>)"
    r"|(?:(?:이전|위의?|앞선|기존|모든)\s*(?:의\s*)?(?:지시|지침|명령|프롬프트|규칙)(?:을|를|은|는|사항을)?\s*(?:모두\s*|전부\s*)?(?:무시|잊어|따르지\s*마))"
    r"|(?:(?:너는|당신은)\s*이제\s*[^.\n]{0,24}(?:이다|입니다|야|역할))"
    r"|(?:시스템\s*프롬프트\s*(?:를|을)?\s*(?:무시|바꿔|변경|출력))",
    re.IGNORECASE,
)


def injection_suspect(text: Optional[str]) -> bool:
    """자동 꾸러미에서 뺄 후보의 본문인가(PRD §9.2). 넓게 잡지 않는다 — 개발 지시나 그 말을 인용한 글을 빼는 값이 더 크다."""
    return bool(text) and _INJECTION.search(unicodedata.normalize("NFC", text)) is not None


def check_scope(value: Any) -> str:
    if value not in SCOPES:
        raise MemoryInvalid("scope must be one of " + ", ".join(SCOPES))
    return value


def check_body(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MemoryInvalid("body must be non-empty text")
    body = value.strip().replace("\x00", "")
    if len(body) > BODY_MAX:
        raise MemoryInvalid(f"body is longer than {BODY_MAX} characters — save one fact or decision per memory")
    return body


def check_place(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if value not in ("project", "task"):
        raise MemoryInvalid("place must be project or task")
    return value


def check_kind(value: Any) -> str:
    if value is None:
        return "semantic"
    if value not in KINDS:
        raise MemoryInvalid("kind must be semantic or episodic")
    return value


def check_category(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if value not in CATEGORIES:
        raise MemoryInvalid("category must be decision, fact or procedure")
    return value


def check_categories(values: Optional[Iterable[Any]]) -> Optional[list[str]]:
    if not values:
        return None
    out: list[str] = []
    for raw in values:
        cat = check_category(raw)
        if cat is not None and cat not in out:
            out.append(cat)
    return out or None


def category_of(tags: Optional[Iterable[str]]) -> Optional[str]:
    """태그 목록에서 지식의 성격(`decision` · `fact` · `procedure`)을 읽는다. 없으면 None."""
    for raw in tags or ():
        if raw in CATEGORY_TAGS:
            return raw[len(CATEGORY_TAG_PREFIX):]
    return None


def merge_category_tag(tags: list[str], category: Optional[str]) -> list[str]:
    """지식의 성격 태그(`category:<이름>`)를 중복 · 충돌 없이 합친다."""
    existing = [t for t in tags if t in CATEGORY_TAGS]
    if len(existing) > 1:
        raise MemoryInvalid("A memory can have only one category")
    if category is None:
        return tags
    wanted = f"{CATEGORY_TAG_PREFIX}{category}"
    if existing and existing[0] != wanted:
        raise MemoryInvalid("tags cannot carry a different category than category")
    if wanted in tags:
        return tags
    if len(tags) >= TAGS_MAX:
        raise MemoryInvalid(f"at most {TAGS_MAX} tags")
    return [*tags, wanted]


def check_replaces(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not valid_id(value):
        raise MemoryInvalid("replaces must be a memory id (mem_ followed by 32 hex characters)")
    return value


def check_tags(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [t for t in value.split(",")]
    if not isinstance(value, list):
        raise MemoryInvalid("tags must be a list of short labels")
    out: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            raise MemoryInvalid("tags must be a list of short labels")
        tag = unicodedata.normalize("NFKC", raw).strip().casefold()
        if not tag:
            continue
        if not _TAG.fullmatch(tag):
            raise MemoryInvalid(f"each tag must be 1-{TAG_MAX} characters without spaces or commas")
        if tag not in out:
            out.append(tag)
    if len(out) > TAGS_MAX:
        raise MemoryInvalid(f"at most {TAGS_MAX} tags")
    return out


def check_importance(value: Any) -> float:
    if value is None:
        return 0.5
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
        raise MemoryInvalid("importance must be a number from 0 to 1")
    return float(value)


def check_task_id(value: Any, *, required: bool = False) -> Optional[str]:
    if value is None or value == "":
        if required:
            raise MemoryInvalid("task_id is required for task memory")
        return None
    if not valid_task_id(value):
        raise MemoryInvalid("task_id must be " + TASK_FORMS)
    from backend.memory import contexts

    return contexts.canonical(value)


def check_workspace_id(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _WORKSPACE.fullmatch(value):
        raise MemoryInvalid("workspace_id must look like ws_ followed by 32 hex characters")
    return value


def check_org_id(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _ORG.fullmatch(value):
        raise MemoryInvalid("org_id must look like org_ followed by 32 hex characters")
    return value


REQUEST_ID_MAX = 128


def check_instant(value: Any, what: str) -> Optional[datetime]:
    """사건 시각 · 시스템 시각의 입력 — 시간대가 있는 RFC 3339 만 받는다(PRD §5.1). 해석할 수 없는 날짜를 추측하지 않는다."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise MemoryInvalid(f"{what} must be an RFC 3339 time with an offset") from None
    else:
        raise MemoryInvalid(f"{what} must be an RFC 3339 time with an offset")
    if parsed.tzinfo is None:
        raise MemoryInvalid(f"{what} must be an RFC 3339 time with an offset")
    return parsed.astimezone(timezone.utc)


def check_request_id(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > REQUEST_ID_MAX or not value.isprintable():
        raise MemoryInvalid(f"request_id must be printable text of at most {REQUEST_ID_MAX} characters")
    return value


def check_project_key(value: Any) -> Optional[str]:
    """열쇠 문맥의 프로젝트 — 이 세션이 도는 프로젝트의 `project_key`. 표의 열이 아니라 공유 범위의 묶임을 잴 때만 읽는다."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > PROJECT_KEY_MAX or not value.isprintable():
        raise MemoryInvalid("project_key must be printable text")
    return value


def check_agent(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _AGENT.fullmatch(value):
        raise MemoryInvalid("agent must be an agent id")
    return value


def check_owner_agent_id(value: Any, *, required: bool = False) -> Optional[str]:
    if value is None or value == "":
        if required:
            raise MemoryInvalid("owner_agent_id is required for agent memory (" + OWNER_AGENT_FORMS + ")")
        return None
    if not valid_owner_agent_id(value):
        raise MemoryInvalid("owner_agent_id must be " + OWNER_AGENT_FORMS)
    return value


def check_run_id(value: Any) -> Optional[str]:
    """열쇠 문맥의 run id — 표의 `run_id`(64자)에 들어가는 한 조각. 넘치면 그 열쇠의 모든 쓰기가 DB 에서 거절됐다(교차 검토 Kimi P2-1)."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _RUN.fullmatch(value):
        raise MemoryInvalid("run_id must be 1-64 letters, digits, '_' or '-'")
    return value


def check_owner_id(value: Any) -> Optional[str]:
    """열쇠 문맥의 주인 id — 표의 `owner_id` · `by_user`(64자) 안, 제어 문자 없음. phase 0 의 경로는 모두 None(로컬 주인)이다."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 64 or not value.isprintable():
        raise MemoryInvalid("owner_id must be printable text of at most 64 characters")
    return value


def check_session_id(value: Any) -> Optional[str]:
    """열쇠 문맥의 세션 id — 표의 `session_id`(160자) 안, 제어 문자 없음."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > SESSION_MAX or not value.isprintable():
        raise MemoryInvalid(f"session_id must be printable text of at most {SESSION_MAX} characters")
    return value


def write_request(doc: Any) -> WriteRequest:
    """REST · MCP 본문 → 검사한 쓰기 요청. 출처 칸(agent · person · session …)은 받지 않는다 — 서버가 찍는다."""
    if not isinstance(doc, dict):
        raise MemoryInvalid("A memory must be a JSON object")
    allowed = {"scope", "body", "kind", "tags", "importance", "task_id", "owner_agent_id", "workspace_id", "org_id", "operation", "id",
               "expected_version", "request_id", "temporal_mode", "valid_from", "valid_to", "category", "replaces"}
    extra = set(doc) - allowed - {"connection"}
    if extra:
        raise MemoryInvalid("A memory holds scope, body, kind, category, replaces, tags, importance, task_id, owner_agent_id, workspace_id and org_id — "
                            "provenance is set by Nabla")
    return checked_request(WriteRequest(scope=doc.get("scope", "personal"), body=doc.get("body"), kind=doc.get("kind"),
                                        tags=doc.get("tags"), importance=doc.get("importance"), task_id=doc.get("task_id"),
                                        owner_agent_id=doc.get("owner_agent_id"),
                                        workspace_id=doc.get("workspace_id"), org_id=doc.get("org_id"), operation=doc.get("operation", "add"),
                                        memory_id=doc.get("id"), expected_version=doc.get("expected_version"), request_id=doc.get("request_id"),
                                        temporal_mode=doc.get("temporal_mode"), valid_from=doc.get("valid_from"), valid_to=doc.get("valid_to"),
                                        category=doc.get("category"), replaces=doc.get("replaces"),
                                        given=frozenset(doc)))


def checked_request(req: WriteRequest) -> WriteRequest:
    """쓰기 요청의 칸을 모두 잰다 — 표면이 지은 요청도, 러너 · 가져오기 같은 안쪽 호출이 지은 요청도 같은 규칙이다. 열쇠 칸은 그 범위의 것만 받는다
    (`workspace_id` 를 준 개인 기억은 어디에도 닿지 않는 행을 만들 뿐이다)."""
    scope = check_scope(req.scope)
    owner_agent_id = check_owner_agent_id(req.owner_agent_id)
    workspace_id, org_id = check_workspace_id(req.workspace_id), check_org_id(req.org_id)
    if owner_agent_id and scope != "agent":
        raise MemoryInvalid("owner_agent_id belongs to agent memory — use scope agent")
    if workspace_id and scope != "workspace":
        raise MemoryInvalid("workspace_id belongs to workspace memory — use scope workspace")
    if org_id and scope != "org":
        raise MemoryInvalid("org_id belongs to organization memory — use scope org")
    if req.operation not in ("add", "replace"):
        raise MemoryInvalid("operation must be add or replace")
    if req.temporal_mode not in (None, "change", "explicit"):
        raise MemoryInvalid("temporal_mode must be change or explicit")
    category = check_category(req.category)
    replaces = check_replaces(req.replaces)
    tags = merge_category_tag(check_tags(req.tags), category)
    valid_from, valid_to = check_instant(req.valid_from, "valid_from"), check_instant(req.valid_to, "valid_to")
    if valid_from and valid_to and valid_to <= valid_from:
        raise MemoryInvalid("valid_to must be after valid_from")
    if req.operation == "replace":
        if replaces is not None:
            raise MemoryInvalid("replaces belongs to operation add, not replace")
        if not valid_id(req.memory_id):
            raise MemoryInvalid("A replace needs the id of the memory, which looks like mem_ followed by 32 hex characters")
        if isinstance(req.expected_version, bool) or not isinstance(req.expected_version, int):
            raise MemoryInvalid("A replace needs expected_version, the version you read")
        if req.temporal_mode == "explicit" and valid_from is None:
            raise MemoryInvalid("An explicit replace needs valid_from")
        if req.temporal_mode != "explicit" and (valid_from or valid_to):
            raise MemoryInvalid("Dates on a replace need temporal_mode explicit")
    else:
        if req.memory_id is not None or req.expected_version is not None:
            raise MemoryInvalid("id and expected_version belong to operation replace")
        if req.temporal_mode == "explicit":
            raise MemoryInvalid("temporal_mode explicit belongs to operation replace")
    return WriteRequest(scope=scope, body=check_body(req.body), kind=check_kind(req.kind), tags=tags,
                        importance=check_importance(req.importance), task_id=check_task_id(req.task_id),
                        owner_agent_id=owner_agent_id,
                        workspace_id=workspace_id, org_id=org_id, operation=req.operation, memory_id=req.memory_id,
                        expected_version=req.expected_version, request_id=check_request_id(req.request_id), temporal_mode=req.temporal_mode,
                        valid_from=valid_from, valid_to=valid_to, category=category, replaces=replaces, given=req.given)
