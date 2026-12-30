"""에이전트 handoff 요청 — 한 에이전트(요청자)가 사람에게 "이 일을 Agent Hub 의 다른 에이전트에게 넘겨 대화 옆 칸의 터미널에서 돌리자" 고 청한 기록.

요청은 **대기 기록 하나**일 뿐이다. 에이전트는 아무것도 띄우지 못한다 — 사람이 대화의 카드에서 브라우저 세션으로 Approve 를 눌러야
(`backend/agent_handoffs_api.py` 의 승인 라우트, `api_auth.require_session`) 서버가 그 에이전트를 사람이 여는 에이전트 터미널과 **같은 문**
(`terminal.api.open_terminal` 의 에이전트 갈래, D107)으로 띄우고, 화면은 그 세션을 Chat 옆 pane 의 터미널 칸으로 붙인다(BP1 pane 트리, D196).
화면 말의 handoff(엣지 `transfer` — AGENTS.md 어휘 표)와 다른 것이라 이름이 `agent_handoffs` 다.

넘겨받는 자리(`surface`)는 터미널(`terminal`) 하나다. 대화 옆 칸(`chat`, D604)과 그 중계는 Nabla 의 채팅 턴과 함께 걷었다(D651 3단계) - 새 요청은 그 칸을
받지 않고(400), 그 칸을 청한 옛 기록은 그대로 읽히되(`surface_of`) Approve 가 거절되고(`SIDE_CHAT_GONE`) Cancel 만 된다. 칸이 없는 옛 기록은 `terminal` 이다.

**기록** — `config/agent-handoffs/<id>.json`(데이터 뿌리, gitignore). 비밀이 놓일 칸이 없다.

- `id` — `hof_` + 16진 32자. `requested_by` — `agent:<에이전트 id>`(Del 은 `agent:del`) 또는 `person`(사람이 화면에서 직접 넘겼다 — 승인 단계 없이 바로 `started`).
  `origin` — `{"kind": "chat", "chat_id"}` 또는 `{"kind": "run", "run_id", "node"}`.
- `target` — 넘겨받을 Agent Hub 에이전트(로스터 id). 만들 때와 승인할 때 `launch_problem` 으로 두 번 잰다.
- `task` — 사람이 카드에서 읽고 승인하는 글이다. 터미널에는 이 글이 그대로 가고 앞에 고정 머리와 대상 에이전트의 역할 자산만 붙는다
  (`kickoff_prompt`). 제어 · 서식 문자(양방향 재정렬 · 폭 없는 문자 포함)는 거절한다 — 카드에 보인 글과 터미널이 받는 글이 같아야 하고,
  붙여넣기 괄호(`ESC[201~`)를 닫는 글이 TUI 의 키가 되면 안 된다.
- `task_kind` — `model_tasks.TASKS` 의 이름. 라우터(`assignment.recommend_route`)가 그 종류의 근거를 잰다.
- `reason` — 요청자가 쓴 짧은 사유(사람의 언어). 화면은 글로만 그린다.
- `cwd` — 요청자가 제안한 작업 폴더(없으면 null — 터미널의 스크래치 폴더). 사람은 승인 때 바꿀 수 있고 실제로 쓴 폴더는 `cwd_used` 다.
- `permission_mode` — `default`(그 CLI 자신의 승인 설정 그대로) · `bypass`(카탈로그의 승인 우회 플래그 — 화면이 경고 칩을 단다). 읽기 전용 ·
  자동 편집 같은 세분 단계는 대화형 터미널이 걸 길이 없어 받지 않는다(걸 수 없는 것을 걸었다고 하지 않는다).
- `route` — 만들 때 라우터가 낸 그 대상의 근거(순위 · 근거 층 · 벤치마크 · Nabla 실측 · `why`). 고르는 것은 요청자와 사람이고 이 칸은 기록이다.
- `surface` — `terminal`(위). 옛 대화 칸의 기록은 `chat` 이고 `report_back`(칸의 답을 요청자에게 돌려보낼지) · `side_chat`(열린 대화 칸의 세션 id)을 더 든다.
- `state` — `pending` → `starting`(사람이 눌렀고 띄우는 중) → `started`(`terminal_id`) · `failed`, 또는 `cancelled` · `expired`.
  `failed` 는 사람이 다시 누를 수 있다. 띄우는 도중 서버가 죽어 `starting` 에 남은 기록은 `STARTING_STALE_SEC` 뒤 읽을 때 `failed` 다.

**잠금** — 쓰기는 모두 데이터 뿌리의 파일 잠금 `config/agent-handoffs/handoffs.lock` 안이다. 터미널을 띄우는 일은 잠금 밖이다 — 잠금 안에서
`starting` 으로 바꾼 쪽 하나만 띄우므로 두 창 · 두 번 누름이 에이전트를 두 번 띄우지 않는다.
"""
from __future__ import annotations

import json
import re
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Union

from backend import agent_ids, atomic_io, audit, filelock, safepath

SCHEMA = 1
TTL_SEC = 24 * 60 * 60
STARTING_STALE_SEC = 120
PENDING_MAX = 5
TASK_MAX = 4000
REASON_MAX = 600
NOTE_MAX = 500
FAILURE_MAX = 300
CWD_MAX = 1024
AUDIT_TEXT_MAX = 200           # 감사에는 과제 · 사유의 앞 200 자만(앱 요청과 같다)
LIST_MAX = 200
KEEP_CLOSED_DAYS = 30          # 닫힌 기록 파일은 이만큼 지나면 쓰기 때 걷는다(감사 기록은 그대로다)
LOCK_TIMEOUT_SEC = 10

PENDING, STARTING, STARTED, FAILED, CANCELLED, EXPIRED = "pending", "starting", "started", "failed", "cancelled", "expired"
STATES = (PENDING, STARTING, STARTED, FAILED, CANCELLED, EXPIRED)
#: 사람이 Approve 를 누를 수 있는 상태 — 대기 · 띄우기 실패(Try again)
APPROVABLE = (PENDING, FAILED)
#: 사람이 Cancel 을 누를 수 있는 상태
CANCELLABLE = (PENDING, FAILED)
CLOSED_STATES = (STARTED, CANCELLED, EXPIRED, FAILED)

DEFAULT_MODE, BYPASS_MODE = "default", "bypass"
PERMISSION_MODES = (DEFAULT_MODE, BYPASS_MODE)
CHAT, TERMINAL = "chat", "terminal"            # `chat` 은 옛 기록의 대화 옆 칸(D604)이다 - 새 요청은 터미널뿐이다
PERSON = "person"
ORIGIN_KINDS = ("chat", "run")
#: 넘겨받을 수 없는 대상 — 설계 어시스턴트(Del, 옛 이름 nabla)는 터미널로 띄우는 에이전트가 아니다(코어 이름표의 어시스턴트 꼬리표)
_PLATFORM_IDS = agent_ids.ASSISTANT_TAGS

# 화면 · 에이전트가 읽는 문장(영어 한 줄, 요청의 값을 되비추지 않는다)
NOT_FOUND = "Handoff request not found"
DECIDED = "This handoff was already decided"
SUPERSEDED = "A newer approval of this handoff is starting it; this earlier start was set aside"
EXPIRED_TEXT = "This handoff request expired. Ask the agent again"
BUSY = "Handoff requests are busy. Try again"
#: 옛 대화 옆 칸(D604) 요청의 Approve 거절 - 화면의 카드도 같은 말을 한다(`features/agent-handoff/HandoffCard.jsx`)
SIDE_CHAT_GONE = "This handoff would open a side chat, which Nabla no longer has. Cancel it, then ask again in Chat if you still want it"
TOO_MANY = (f"This requester already has {PENDING_MAX} handoffs waiting for a person. "
            "Wait for a decision, then ask again")

_HANDOFF_ID = re.compile(r"^hof_[0-9a-f]{32}$")
_AGENT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")            # 로스터 id 와 같은 꼴(roster._ID_RE)
_CHAT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")  # 대화 세션 id(sessions._SID_RE)
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")     # storage.valid_run_id 와 같은 꼴
_SESSION_TAIL = re.compile(r"^[A-Za-z0-9_-]{0,16}$")
_FAILURE_CODE = re.compile(r"[^a-z0-9_]")

# 첫 프롬프트의 고정 머리 — 모델이 읽는 글이라 한국어다. 과제 글이 맨 앞 글자를 쥐지 못하게 늘 이 절이 먼저다: CLI 가 맨 앞의 `-`(옵션) ·
# `/`(슬래시 명령) · `!`(셸 모드) · `#`(기억 쓰기)를 따로 읽는다
HANDOFF_ROLE = ("너는 Nabla 의 Agent Hub 에 등록된 에이전트이고, 사용자가 Nabla Chat 에서 승인한 handoff 로 아래 과제를 넘겨받았다. "
                "이 터미널의 작업 폴더에서 과제를 수행한다. 사용자가 이 터미널을 보고 있고 언제든 직접 말을 걸 수 있다.")
# run 이 청한 handoff(D568)의 머리 — 사람은 Inbox 의 카드에서 승인했고, 청한 run 은 이 터미널의 답을 받지 않는다
HANDOFF_ROLE_RUN = ("너는 Nabla 의 Agent Hub 에 등록된 에이전트이고, Nabla 의 팀 실행(run)이 청하고 사용자가 Inbox 에서 승인한 handoff 로 아래 과제를 넘겨받았다. "
                    "이 터미널의 작업 폴더에서 과제를 수행한다. 청한 run 은 이 터미널의 답을 받지 않는다. 사용자가 이 터미널을 보고 언제든 직접 말을 걸 수 있다.")

RootLike = Union[Path, str, None]


class HandoffError(ValueError):
    """요청을 만들거나 바꿀 수 없다 — 문장은 영어 한 줄이고 입력값을 싣지 않는다. `status` 는 HTTP 상태다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── 뿌리 · 경로 · 시각 ───────────────────────────────────────────────────────

def _root(root: RootLike) -> Path:
    if root is not None:
        return Path(root)
    from backend import storage   # 부를 때만 — storage 는 DB 층까지 끌어온다

    return Path(storage.root())


def _dir(base: Path) -> Path:
    return base / "config" / "agent-handoffs"


def _lock_path(base: Path) -> Path:
    return _dir(base) / "handoffs.lock"


def _file(base: Path, handoff_id: Any) -> Optional[Path]:
    """기록 파일 — id 가 꼴에 맞고 해석된 경로가 기록 폴더 안일 때만."""
    if not isinstance(handoff_id, str) or not _HANDOFF_ID.fullmatch(handoff_id):
        return None
    return safepath.child(_dir(base), handoff_id, ".json")


def _now(now: Optional[datetime] = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


@contextmanager
def _locked(base: Path) -> Iterator[None]:
    """기록 폴더의 쓰기 잠금 — 못 잡으면 409 `BUSY`. 잡은 뒤 안에서 난 `TimeoutError` 는 그대로 올라간다."""
    held = False
    try:
        with filelock.exclusive(_lock_path(base), timeout=LOCK_TIMEOUT_SEC):
            held = True
            yield
    except TimeoutError:
        if held:
            raise
        raise HandoffError(BUSY, 409) from None


# ── 글 검사 ──────────────────────────────────────────────────────────────────

def _plain(text: str) -> bool:
    """사람이 그대로 읽는 글인가 — 줄바꿈 · 탭 밖의 제어 문자(C0 · DEL · C1), 서식 문자(양방향 재정렬 · 폭 없는 문자), 짝 없는 서로게이트가 없다."""
    return all(ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs") for ch in text)


def clean_task(value: Any) -> str:
    """과제 글 — 앞뒤 공백을 걷고 줄바꿈을 `\\n` 으로 맞춘 글. 비었거나 길거나 제어 · 서식 문자가 있으면 `HandoffError`."""
    if not isinstance(value, str):
        raise HandoffError("task must be text")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise HandoffError("Write the task the other agent should do")
    if len(text) > TASK_MAX:
        raise HandoffError(f"Keep the task under {TASK_MAX} characters")
    if not _plain(text):
        raise HandoffError("The task must be plain text without control or formatting characters")
    return text


def clean_reason(value: Any) -> str:
    """사유 — 카드의 'why' 한두 문장. 비었거나 길거나 제어 · 서식 문자가 있으면 `HandoffError`."""
    if not isinstance(value, str) or not value.strip():
        raise HandoffError("Say in a sentence or two why this agent should take the task")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > REASON_MAX:
        raise HandoffError(f"Keep the reason under {REASON_MAX} characters")
    if not _plain(text):
        raise HandoffError("The reason must be plain text without control or formatting characters")
    return text


def note_text(note: Any) -> str:
    """Cancel 의 메모 — 사람이 쓴 글이고 `NOTE_MAX` 자 안의 글만 받는다."""
    if note is None:
        return ""
    if not isinstance(note, str) or len(note.strip()) > NOTE_MAX or not _plain(note):
        raise HandoffError(f"The note must be plain text under {NOTE_MAX} characters")
    return note.strip()


def task_kind_of(value: Any) -> str:
    """과제 종류 이름 → 정본 이름(`model_tasks.TASKS`). 모르면 `HandoffError`."""
    from backend import model_tasks

    task = model_tasks.resolve_task(value)
    if task is None:
        raise HandoffError("task_kind must be one of: " + ", ".join(model_tasks.TASKS))
    return task.name


def permission_of(value: Any) -> str:
    """권한 모드 — 없으면 `default`. 모르는 값은 거절한다(조용히 넓은 쪽으로 떨어지지 않는다)."""
    if value is None:
        return DEFAULT_MODE
    if value not in PERMISSION_MODES:
        raise HandoffError("permission_mode must be 'default' or 'bypass'")
    return value


def _network_path(text: str) -> bool:
    # 해석(`resolve` · `is_dir`)하기 전에 거른다 — UNC 를 해석하는 것만으로 SMB 인증이 나갈 수 있다(`projects._reject_network` 와 같은 판정)
    return text[:2] in ("\\\\", "//", "\\/", "/\\")


def resolve_cwd(value: Any) -> Optional[str]:
    """작업 폴더 — 없으면 None(터미널의 스크래치). 있으면 로컬 절대 경로의 git 작업 트리여야 한다(Chat 의 작업 폴더와 같은
    `workspace.validate_workspace_path` — 홈 · 드라이브 뿌리 거절, 복구는 git 이 맡는다). git 을 부르므로 이벤트 루프 밖에서 부른다."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or len(value) > CWD_MAX or not _plain(value) or "\n" in value or "\t" in value:
        raise HandoffError("cwd must be a local folder path")
    text = value.strip()
    if _network_path(text):
        raise HandoffError("Network folders are not supported; choose a local folder")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise HandoffError("cwd must be an absolute folder path")
    from backend import workspace

    try:
        return str(workspace.validate_workspace_path(str(path)))
    except workspace.WorkspaceError as exc:
        raise HandoffError(str(exc)) from None
    except OSError:
        raise HandoffError("Could not read this folder") from None


# ── 대상 ─────────────────────────────────────────────────────────────────────

def _target_check(agent_id: Any) -> tuple[Optional[str], dict[str, Any], Optional[str]]:
    """(띄울 수 없는 까닭 또는 None, 그 에이전트의 하네스 카탈로그 행, 권한 상한) — `launch_problem` 과 후보 목록이 한 번의 판정을 나눠 쓴다.
    로스터에서 정의를 읽어 `_definition_check` 에 넘긴다."""
    if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
        return "Name an agent from Agent Hub by its ID", {}, None
    if agent_id in _PLATFORM_IDS:
        return "The design assistant cannot take a handoff — pick an agent from Agent Hub", {}, None
    from backend import roster

    doc = roster.get_agent(agent_id)
    if doc is None:
        return "This agent is not registered in Agent Hub", {}, None
    return _definition_check(doc)


def _definition_check(doc: dict[str, Any], row: Optional[dict[str, Any]] = None
                      ) -> tuple[Optional[str], dict[str, Any], Optional[str]]:
    """정의 하나에 대한 판정 — (까닭 또는 None, 카탈로그 행, 권한 상한). 정의를 다시 읽지 않는다. `row` 를 주면(띄우는 문이 실행에 쓸 행) 그 행을
    그대로 쓴다 — 승인의 판정 갈고리(`admission`)가 띄우는 문이 읽은 바로 그 정의 · 행에 같은 규칙을 거는 길이다. 행을 받아도 규칙은 하나도
    빠지지 않는다(터미널 자격의 런타임 판정 `roster.has_terminal` 도 같은 정의로 잰다).

    러너가 에이전트를 돌기 전에 재는 판정을 터미널 앞에서도 잰다(`agent_specs.run_refusal` · `roster.permission_ceiling`). 대화형 터미널 문
    (`inject.launch_argv`)은 과제와 승인 우회 플래그만 싣고, 프로필의 칸(도구 규칙 · 훅 · 플러그인 · 하위 에이전트 · clean 바닥 · 덮어쓰는 지침 …)과
    읽기 전용 상한을 걸 길이 없다. 그래서 Builder Studio 프로필과 `plan` 상한은 받지 않는다 — 조용히 기반처럼 띄우지 않는다(`run_refusal` 과 같은 뜻)."""
    from backend import agent_specs, roster
    from backend.terminal import inject

    if doc.get("enabled") is False:
        return "This agent is turned off in Agent Hub", {}, None
    # 프로필은 실행 판정(버전 확인까지 갈 수 있다)보다 먼저 거른다 — 지나더라도 터미널이 그 프로필을 싣지 못한다
    if roster.is_custom_spec(doc):
        return "This agent is a Studio profile, and a terminal cannot apply a profile yet", {}, None
    why = agent_specs.run_refusal(doc)          # 옛 편은 꼴 판정만 — 손으로 단 v2 칸(상한 · 도구 규칙 …)을 버리고 띄우지 않는다
    if why:
        return f"This agent cannot run right now: {why}", {}, None
    ceiling = roster.permission_ceiling(doc)    # 판정과 따로 읽는다 — 러너도 상한은 꼴과 무관하게 얹는다
    if ceiling == "plan":
        return "This agent is limited to planning without edits, which a terminal cannot enforce", {}, ceiling
    entry = roster.model_entry(doc) or {}
    if roster.on_custom_endpoint(entry):
        return "This agent runs through a custom endpoint, which has no terminal of its own", {}, ceiling
    # 터미널 자격(런타임이 cli · dsh 이고 카탈로그의 `launch` 행이 있다)은 행을 받았어도 이 정의로 잰다 — 띄우는 문은 런타임을 보지 않는
    # `harness_row_for` 로 행을 찾으므로, 그 행만 믿으면 HTTP 런타임(openai_compat …)으로 바뀐 정의가 id 로 이어진 벤더 CLI 로 뜬다
    cmd = roster.command_of(doc)
    if not roster.has_terminal(doc, entry, cmd):
        return "This agent has no terminal to open on this computer", {}, ceiling
    if row is None:
        row = roster.harness_row(doc, entry, cmd) or {}
    elif not row.get("launch"):
        return "This agent has no terminal to open on this computer", {}, ceiling
    if inject.needs_typing(row.get("inject")):
        return ("This agent takes its first task by typing after it starts; handoffs open only agents that take the task at start",
                row, ceiling)
    return None, row, ceiling


def _modes(row: dict[str, Any], ceiling: Optional[str]) -> list[str]:
    """그 에이전트가 handoff 로 받는 권한 모드. `default` 는 Nabla 가 플래그를 더하지 않고 그 CLI 가 고치기 · 명령마다 사람에게 묻는 모드라
    `edits` 상한 안이다. `bypass` 는 카탈로그 행에 승인 우회 플래그가 있고 상한이 없거나 `full` 일 때만이다."""
    return [DEFAULT_MODE, *([BYPASS_MODE] if row.get("yolo") and ceiling in (None, "full") else [])]


def surface_of(doc: dict[str, Any]) -> str:
    """기록의 받는 자리 — 칸이 없는 옛 기록은 터미널이다(불변식 5 와 같은 `.get` 폴백)."""
    return CHAT if doc.get("surface") == CHAT else TERMINAL


def chat_problem(agent_id: Any) -> Optional[str]:
    """이 에이전트에게 대화 칸을 열 수 없었을 까닭(영어 한 줄), 열 수 있으면 None - 후보 목록의 `side_chat` 칸만 이것을 읽는다(Del 도구 `handoff_candidates` 의 결과 꼴,
    대화 칸 자체는 D651 3단계에 걷었다). 터미널과 달리 뜬 뒤 타이핑하는 CLI(kimi · hermes)도 받는다.
    Agent Hub 에 등록됨 · 켜짐 · Del 이 아님 · 러너의 실행 판정을 지남 · Chat 이 돌릴 수 있음(`chat_permissions` 의 자기 설정 칸 — 어떤 칸도 못 거는 에이전트는 Chat 에서 막힌다)."""
    if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
        return "Name an agent from Agent Hub by its ID"
    if agent_id in _PLATFORM_IDS:
        return "The design assistant cannot take a handoff — pick an agent from Agent Hub"
    from backend import agent_specs, chat_permissions, roster

    doc = roster.get_agent(agent_id)
    if doc is None:
        return "This agent is not registered in Agent Hub"
    if doc.get("enabled") is False:
        return "This agent is turned off in Agent Hub"
    why = agent_specs.run_refusal(doc)
    if why:
        return f"This agent cannot run right now: {why}"
    cell = ((chat_permissions.attach([doc])[0].get("chat_permissions") or {}).get("modes") or {}).get(chat_permissions.AGENT) or {}
    return None if cell.get("available") else str(cell.get("note") or "This agent can't run in Chat")



def launch_problem(agent_id: Any, permission_mode: str = DEFAULT_MODE) -> Optional[str]:
    """이 에이전트를 handoff 로 띄울 수 없는 까닭(영어 한 줄), 띄울 수 있으면 None.

    Agent Hub 에 등록됨 · 켜짐 · 설계 어시스턴트가 아님 · Builder Studio 프로필이 아님 · 러너의 실행 판정을 지남 · `plan` 상한이 아님 · 사용자 정의
    끝점이 아님 · 카탈로그의 `launch` 행이 있음(화면의 Terminal 단추와 같은 `roster.has_terminal`) · 과제를 **띄울 때** 받음 — 뜬 뒤 타이핑하는
    CLI(`inject.needs_typing`)는 받지 않는다: 첫 화면이 신뢰 · 승인 대화상자면 과제의 Enter 가 그 기본값을 확정해 사람의 결정을 넘긴다(러너가
    `_dialog_on_screen` 으로 막는 그 사고다). `bypass` 는 `_modes` 가 허락할 때만이다. 마지막 판정은 띄우는 문(`open_terminal`)이 다시 한다."""
    problem, row, ceiling = _target_check(agent_id)
    return problem or _mode_problem(permission_mode, row, ceiling)


def _mode_problem(permission_mode: str, row: dict[str, Any], ceiling: Optional[str]) -> Optional[str]:
    if permission_mode == BYPASS_MODE and BYPASS_MODE not in _modes(row, ceiling):
        if ceiling not in (None, "full"):
            return "This agent's permission limit does not allow running without approvals; hand it off with its own approvals"
        return "This agent has no approval-bypass setting; hand it off with its own approvals"
    return None


def admission(permission_mode: str) -> Callable[[dict[str, Any], dict[str, Any]], Optional[str]]:
    """띄우는 문(`terminal.api.launch_terminal`)에 넘기는 판정 갈고리 — 그 문이 **실행에 쓸 바로 그** 정의와 카탈로그 행으로 `launch_problem` 과
    같은 규칙을 잰다. 승인이 미리 잰 정의와 문이 다시 읽은 정의가 다를 수 있어서다(그 사이 상한 · 실행 거절이 바뀌면 바뀐 쪽으로 뜰 수 있었다)."""
    def admit(doc: dict[str, Any], row: dict[str, Any]) -> Optional[str]:
        problem, launcher, ceiling = _definition_check(doc, row)
        return problem or _mode_problem(permission_mode, launcher, ceiling)

    return admit


def prompt_problem(target: str, prompt: str, *, bypass: bool, cwd: Optional[str] = None) -> Optional[str]:
    """첫 프롬프트가 그 CLI 의 명령줄에 들어가지 않으면 사람이 읽을 까닭, 들어가면 None. 대화형 터미널은 과제를 argv 로 받으므로 Windows 의
    명령줄 한도가 상한이다 — 띄우기 전에 잰다(띄운 뒤의 막연한 실패 대신). 띄우는 문과 같은 인자를 터미널이 실제로 띄우는 꼴로 잰다(#386).
    작업 폴더(`cwd`)의 설정을 빼고 띄울 수 없는 에이전트도 여기서 걸러, 사람이 그 프로젝트를 믿은 뒤 같은 카드를 다시 누를 수 있다(D890)."""
    from backend import agent_specs, folder_trust, roster
    from backend.terminal import api as terminal_api
    from backend.terminal import session as term

    problem, row, _ceiling = _target_check(target)
    if problem:
        return problem
    try:
        # 터미널의 id 는 띄울 때 정해진다 - 여기서는 길이가 같은 자리 글이면 된다
        doc = roster.get_agent(target) or {}
        argv = terminal_api.agent_argv(doc, row, prompt, yolo=bypass, sid="0" * 12, handoff=True)
        env = terminal_api.agent_env(row, agent_specs.execution_base(doc)[0] or {})
        argv, _ = terminal_api.asked_by_agent(doc, row, argv, env, Path(cwd) if cwd else None)
    except folder_trust.FolderTrustError as exc:
        return exc.detail
    except ValueError:
        return "This agent has no terminal to open on this computer"
    if term.command_line_problem(argv) is None:
        return None
    return "The task with this agent's instructions and skills is too long to pass to its terminal. Shorten the task"


def kickoff_prompt(target: str, task: str, origin: Optional[dict[str, Any]] = None) -> str:
    """터미널이 받는 첫 프롬프트 — 고정 머리(`HANDOFF_ROLE`, run 이 청했으면 `HANDOFF_ROLE_RUN`) → 대상 에이전트의 역할 자산(지침 soul · 에이전트 스킬, 러너와 같은
    `prompt_composer.compose_role_context` 와 `roster.node_overlay`) → 과제. 격리 머리는 뺀다 — 대화형 터미널은 사람의 하네스 그대로 돈다(D111 상속).
    분야 특화 하네스(지침 + 스킬)를 고른 이유가 터미널 안에서도 살아 있게 하려는 것이다."""
    from backend import roster, storage
    from backend.executor.prompt_composer import compose_role_context

    doc = roster.get_agent(target) or {"id": target}
    role = HANDOFF_ROLE_RUN if (origin or {}).get("kind") == "run" else HANDOFF_ROLE
    node = {**roster.node_overlay(doc), "role_prompt": role}
    head = compose_role_context(node, registry_dir=storage.registry_dir(), include_isolation_header=False)
    return head.rstrip() + "\n\n## 과제 (Task)\n" + task + "\n"


# ── 읽기 ─────────────────────────────────────────────────────────────────────

def _load(path: Path) -> Optional[dict[str, Any]]:
    """기록 파일 하나 — 꼴이 맞는 것만(못 읽거나 이름과 id 가 다르면 없는 것으로 본다)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("id") != path.stem or not _HANDOFF_ID.fullmatch(str(doc.get("id"))):
        return None
    if doc.get("state") not in STATES or not isinstance(doc.get("target"), str) or not isinstance(doc.get("task"), str):
        return None
    return doc


def _all(base: Path) -> list[dict[str, Any]]:
    folder = _dir(base)
    if not folder.is_dir():
        return []
    out = []
    for path in folder.glob("hof_*.json"):
        if path.is_symlink() or not safepath.inside(folder, path):
            continue
        doc = _load(path)
        if doc is not None:
            out.append(doc)
    return out


def _write(base: Path, doc: dict[str, Any]) -> None:
    path = _file(base, doc["id"])
    if path is None:
        raise HandoffError(NOT_FOUND, 404)
    atomic_io.write_json(path, doc)


def _audit(kind: str, summary: str, doc: dict[str, Any], base: Path, **extra: Any) -> None:
    detail = {"handoff": doc["id"], "target": doc["target"], "requested_by": doc.get("requested_by"),
              "origin": (doc.get("origin") or {}).get("kind"), "task_kind": doc.get("task_kind"),
              "permission_mode": doc.get("permission_mode"), **extra}
    if kind == "agent_handoff.request":
        detail["task"] = str(doc.get("task") or "")[:AUDIT_TEXT_MAX]
        detail["reason"] = str(doc.get("reason") or "")[:AUDIT_TEXT_MAX]
    audit.record(kind, summary, detail=detail, data_root=base)


def _settle(base: Path, doc: dict[str, Any], now: datetime) -> dict[str, Any]:
    """기한이 지난 대기 · 실패 기록을 `expired` 로, 띄우다 멈춘 기록을 `failed` 로 닫는다(잠금 안에서 부른다). 바뀌지 않으면 그대로 돌려준다.
    실패한 기록도 `Try again` 으로 다시 승인되므로 승인할 수 있는 창(`TTL_SEC`)은 대기 기록과 같다 — 며칠 묵은 요청이 다시 눌리지 않게."""
    state = doc.get("state")
    if state in (PENDING, FAILED):
        expires = _parse_time(doc.get("expires_at"))
        if expires is None or now <= expires:
            return doc
        closed = {**doc, "state": EXPIRED, "updated_at": _stamp(now)}
        _write(base, closed)
        _audit("agent_handoff.expire", "Agent handoff expired", closed, base)
        return closed
    if state == STARTING:
        began = _parse_time(doc.get("decided_at")) or _parse_time(doc.get("updated_at"))
        if began is None or now - began <= timedelta(seconds=STARTING_STALE_SEC):
            return doc
        failed = {**doc, "state": FAILED, "failure": "interrupted", "failure_text": "The start was interrupted. Try again",
                  "updated_at": _stamp(now)}
        _write(base, failed)
        _audit("agent_handoff.fail", "Agent handoff start was interrupted", failed, base, failure="interrupted")
        return failed
    return doc


def get(handoff_id: Any, *, root: RootLike = None, now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """기록 하나 — 없으면 None. 기한이 지난 대기 기록은 읽으면서 닫는다."""
    base = _root(root)
    path = _file(base, handoff_id)
    if path is None or not path.is_file():
        return None
    with _locked(base):
        doc = _load(path)
        return None if doc is None else _settle(base, doc, _now(now))


def list_handoffs(*, chat_id: Optional[str] = None, states: Optional[Iterable[str]] = None, target: Optional[str] = None,
                  origin_kind: Optional[str] = None, limit: int = LIST_MAX, root: RootLike = None,
                  now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """기록 목록 — 새것부터. 기한이 지난 대기 기록은 읽으면서 닫고 그 뒤에 거른다. `origin_kind` 는 출처의 종류(`chat` · `run`)로 거른다 —
    run 이 청한 기록은 Inbox 가 읽는다(D568)."""
    if origin_kind is not None and origin_kind not in ORIGIN_KINDS:
        raise HandoffError("origin must be chat or run")
    base = _root(root)
    wanted = None if states is None else {s for s in states if s in STATES}
    with _locked(base):
        moment = _now(now)          # 시각은 잠금을 잡은 뒤에 읽는다 — 기다리는 사이에 지난 기한을 놓치지 않게(`_change` 와 같다)
        docs = [_settle(base, doc, moment) for doc in _all(base)]
    picked = [doc for doc in docs
              if (wanted is None or doc.get("state") in wanted)
              and (target is None or doc.get("target") == target)
              and (chat_id is None or (doc.get("origin") or {}).get("chat_id") == chat_id)
              and (origin_kind is None or (doc.get("origin") or {}).get("kind") == origin_kind)]
    picked.sort(key=lambda d: (str(d.get("created_at") or ""), d["id"]), reverse=True)
    return picked[:max(0, min(int(limit), LIST_MAX))]


def view(doc: dict[str, Any]) -> dict[str, Any]:
    """화면에 보내는 꼴 — 기록 그대로에 띄운 터미널이 지금 살아 있는지(`terminal`)를 더한다. 대장(메모리)만 읽는다."""
    out = dict(doc)
    sid = doc.get("terminal_id")
    if isinstance(sid, str) and sid:
        from backend.terminal import registry as term_registry

        session = term_registry.get(sid)
        out["terminal"] = {"id": sid, "alive": bool(session is not None and getattr(session, "alive", False))}
    return out


# ── 만들기 ───────────────────────────────────────────────────────────────────

def _origin(value: Any) -> dict[str, Any]:
    """출처 — 종류마다 정해진 칸만(그 밖의 칸 · 틀린 꼴은 거절)."""
    if not isinstance(value, dict) or value.get("kind") not in ORIGIN_KINDS:
        raise HandoffError("origin must be a chat or a run")
    fields = {"chat": {"kind", "chat_id"}, "run": {"kind", "run_id", "node"}}[value["kind"]]
    if set(value) != fields:
        raise HandoffError("origin has fields this kind does not take")
    if value["kind"] == "chat" and not (isinstance(value["chat_id"], str) and _CHAT_ID.fullmatch(value["chat_id"])):
        raise HandoffError("origin.chat_id is not a chat ID")
    if value["kind"] == "run":
        if not (isinstance(value["run_id"], str) and _RUN_ID.fullmatch(value["run_id"])):
            raise HandoffError("origin.run_id is not a run ID")
        if not isinstance(value["node"], str) or not value["node"] or len(value["node"]) > 128 \
                or safepath.node_id_problem(value["node"]) is not None:
            raise HandoffError("origin.node is not a node ID")
    return dict(value)


def _requester(value: Any) -> str:
    if value == PERSON:
        return PERSON
    kind, _, ident = value.partition(":") if isinstance(value, str) else ("", "", "")
    if kind != "agent" or not _AGENT_ID.fullmatch(ident):
        raise HandoffError("requested_by must be agent:<agent id>")
    return value


def _prune(base: Path, docs: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """오래된 닫힌 기록 파일을 걷는다 — 대기 · 띄우는 중인 기록은 그대로다. 남은 목록을 돌려준다."""
    cutoff = now - timedelta(days=KEEP_CLOSED_DAYS)
    kept = []
    for doc in docs:
        changed = _parse_time(doc.get("updated_at")) or _parse_time(doc.get("created_at"))
        if doc.get("state") in CLOSED_STATES and changed is not None and changed < cutoff:
            path = _file(base, doc["id"])
            if path is not None:
                try:
                    atomic_io.unlink(path, missing_ok=True)
                    continue
                except OSError:
                    pass
        kept.append(doc)
    return kept


def create(*, requested_by: Any, origin: Any, target: Any, task: Any, task_kind: Any, reason: Any, cwd: Optional[str] = None,
           permission_mode: Any = DEFAULT_MODE, route: Optional[dict[str, Any]] = None, surface: str = TERMINAL,
           root: RootLike = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """대기 기록 하나를 만든다 — `{"handoff": 기록, "merged": 같은 대기 기록이 이미 있었나}`.

    대상의 자격(`launch_problem`) · 폴더(`resolve_cwd` — 정규화한 경로를 넘긴다) · 라우터의 근거는 부르는 쪽(Del 도구)이 먼저 잰다. 여기서는
    꼴 · 합치기 · 상한만 본다. 같은 (요청자, 출처, 대상, 과제, 권한 모드, 폴더)의 대기 기록은 하나다 — 모드나 폴더가 다르면 다른 요청이다(좁은
    모드로 다시 청한 것이 넓은 모드의 대기 기록으로 합쳐져 돌아오지 않게). 기록은 만든 뒤 상태만 바뀐다. 거절은 `HandoffError`.

    사람이 직접 넘긴 기록(`requested_by: person`)에는 과제 종류 · 사유가 없다 — 고른 것도 그 까닭도 사람이 안다. 받는 자리는 터미널뿐이다 — 대화 옆 칸(`chat`)은
    D651 3단계에 걷었다."""
    who = _requester(requested_by)
    where = _origin(origin)
    if not isinstance(target, str) or not _AGENT_ID.fullmatch(target) or target in _PLATFORM_IDS:
        raise HandoffError("target must be the ID of an agent in Agent Hub")
    if surface != TERMINAL:
        raise HandoffError("surface must be 'terminal'")
    text = clean_task(task)
    kind = None if who == PERSON else task_kind_of(task_kind)
    why = "" if who == PERSON else clean_reason(reason)
    mode = permission_of(permission_mode)
    if cwd is not None and (not isinstance(cwd, str) or not cwd or len(cwd) > CWD_MAX):
        raise HandoffError("cwd must be a local folder path")
    base = _root(root)
    with _locked(base):
        moment = _now(now)
        docs = _prune(base, [_settle(base, doc, moment) for doc in _all(base)], moment)
        waiting = [d for d in docs if d.get("state") == PENDING and d.get("requested_by") == who]
        same = next((d for d in waiting if d.get("target") == target and d.get("origin") == where and d.get("task") == text
                     and d.get("permission_mode") == mode and d.get("cwd") == cwd and surface_of(d) == surface), None)
        if same is not None:
            return {"handoff": same, "merged": True}
        if len(waiting) >= PENDING_MAX:
            raise HandoffError(TOO_MANY, 429)
        doc = {"schema": SCHEMA, "id": "hof_" + uuid.uuid4().hex, "requested_by": who, "origin": where, "target": target,
               "task": text, "task_kind": kind, "reason": why, "cwd": cwd, "permission_mode": mode,
               "route": route if isinstance(route, dict) else None, "surface": surface, "state": PENDING,
               "created_at": _stamp(moment), "expires_at": _stamp(moment + timedelta(seconds=TTL_SEC)), "updated_at": _stamp(moment)}
        _write(base, doc)
    _audit("agent_handoff.request", "Agent handoff requested", doc, base)
    return {"handoff": doc, "merged": False}


NO_TARGET = "No agent in Agent Hub can take this task right now. Tell the person what is missing"


def file_request(*, requested_by: str, origin: dict[str, Any], agent_id: Any, task: Any, task_kind: Any, reason: Any, cwd: Any = None,
                 permission_mode: Any = None, skills: Any = None, surface: str = TERMINAL,
                 root: RootLike = None) -> dict[str, Any]:
    """에이전트가 청하는 handoff 한 건 — 글 검사 · 폴더 · 라우터의 후보 · 대상 고르기 · 대상 판정을 지나 대기 기록을 만든다(`create` 의 결과).
    Del 의 도구(`platform_tools` 의 `request_handoff`)와 run 의 다리(`mcp/app_server` 의 `request_handoff`, D568)가 같은 길을 쓴다. 거절은 `HandoffError` 이고
    문장은 모델에게 그대로 간다. `agent_id` 가 비면 라우터의 순서에서 터미널을 띄울 수 있는 첫 에이전트다(`surface` 는 터미널뿐이다). 꼭 있어야 할 스킬(`skills`)을 댔으면 이름을 댄
    대상도 그 거름을 지난 줄이어야 한다 — 이름으로 거름을 건너뛰지 않는다. 이 함수는 git · 프로필 파일을 읽으므로 이벤트 루프 밖에서 부른다."""
    kind = task_kind_of(task_kind)
    text = clean_task(task)
    why = clean_reason(reason)
    mode = permission_of(permission_mode)
    folder = resolve_cwd(cwd)
    if surface != TERMINAL:
        raise HandoffError("surface must be 'terminal'")
    found = candidates(kind, skills=skills)
    if agent_id is None or agent_id == "":
        # 승인 우회를 청했으면 그 모드를 받는 첫 줄이다 — 순위 1위가 우회 플래그가 없다고 요청 전체를 거절하지 않는다
        takes = (lambda row: True) if mode == DEFAULT_MODE else (lambda row: mode in (row.get("permission_modes") or []))
        top = next((row for row in found["candidates"] if row["handoff"] == "ok" and takes(row)), None)
        if top is None:
            raise HandoffError(NO_TARGET)
        target, pick = top["agent_id"], "routed"
    else:
        target, pick = agent_id, "named"
        need = found.get("skills") or []
        if need and not any(row.get("agent_id") == target for row in found.get("candidates") or []):
            why_not = next((row.get("reason") for row in found.get("unavailable") or [] if row.get("agent_id") == target), None)
            raise HandoffError(f"{str(target)[:40]} is not among the agents with the required skills ({', '.join(need)})"
                               + (f": {why_not}" if why_not else "") + ". Name an agent that handoff_candidates lists for these skills")
    problem = launch_problem(target, mode)
    if problem:
        raise HandoffError(problem)
    return create(requested_by=requested_by, origin=origin, target=target, task=text, task_kind=kind, reason=why, cwd=folder,
                  permission_mode=mode, route=evidence_for(found, target, pick=pick), surface=surface, root=root)


# ── 결정 ─────────────────────────────────────────────────────────────────────

def _tail(session: Any) -> str:
    """승인한 세션의 꼬리(8 자) — 기록에는 세션 열쇠 전체를 싣지 않는다."""
    text = str(session or "")[:8]
    return text if _SESSION_TAIL.fullmatch(text) else ""


def _change(handoff_id: Any, allowed: tuple[str, ...], change, *, root: RootLike, now: Optional[datetime]) -> dict[str, Any]:
    """잠금 안에서 다시 읽고(기한 판정 포함) 허락된 상태일 때만 바꾼다. 시각도 잠금을 잡은 뒤에 읽는다 — 기한 직전에 들어와 잠금을 기다린
    Approve 가 기한이 지난 뒤에 `starting` 으로 바꾸지 않게."""
    base = _root(root)
    path = _file(base, handoff_id)
    if path is None or not path.is_file():
        raise HandoffError(NOT_FOUND, 404)
    with _locked(base):
        moment = _now(now)
        doc = _load(path)
        if doc is None:
            raise HandoffError(NOT_FOUND, 404)
        doc = _settle(base, doc, moment)
        if doc["state"] == EXPIRED:
            raise HandoffError(EXPIRED_TEXT, 409)
        if doc["state"] not in allowed:
            raise HandoffError(DECIDED, 409)
        updated = change(dict(doc), moment)
        updated["updated_at"] = _stamp(moment)
        _write(base, updated)
    return updated


def begin_start(handoff_id: Any, *, session: str, cwd: Optional[str], root: RootLike = None,
                now: Optional[datetime] = None) -> dict[str, Any]:
    """사람의 Approve — 대기 · 실패한 기록을 `starting` 으로 바꾸고 그 기록을 돌려준다. 이 문을 지난 쪽 하나만 터미널을 띄운다.

    세션 확인은 라우트가(`api_auth.require_session`), 대상 · 폴더 검증은 라우트가 이 문 **앞에서** 한다(`cwd` 는 `resolve_cwd` 를 지난 값).
    승인마다 새 시작 시도 id(`attempt`)를 적고, 띄운 결과는 그 id 를 쥔 `finish_start` 가 적는다."""
    attempt = uuid.uuid4().hex

    def change(doc: dict[str, Any], moment: datetime) -> dict[str, Any]:
        for key in ("failure", "failure_text", "terminal_id", "started_at"):
            doc.pop(key, None)
        doc.update(state=STARTING, attempt=attempt, decided_at=_stamp(moment), decided_by=_tail(session), cwd_used=cwd)
        return doc

    doc = _change(handoff_id, APPROVABLE, change, root=root, now=now)
    _audit("agent_handoff.approve", "Agent handoff approved", doc, _root(root), cwd=doc.get("cwd_used"),
           decided_by=doc.get("decided_by"), attempt=attempt)
    return doc


def finish_start(handoff_id: Any, *, attempt: str, terminal_id: Optional[str] = None, failure: Optional[str] = None,
                 failure_text: str = "", root: RootLike = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """띄운 결과 — `starting` 기록을 `started`(터미널 id) 또는 `failed`(짧은 사유 코드 · 한 줄)로. 그 사이 다른 결정이 났거나, 이 결과가 지금의
    시작 시도(`attempt`)의 것이 아니면 `HandoffError` 다 — 120 초를 넘겨 `interrupted` 로 닫힌 뒤 다시 승인된 기록에 늦게 끝난 옛 시도의
    터미널 · 실패가 덮이지 않게(부른 쪽은 그 옛 터미널을 닫는다)."""
    if (terminal_id is None) == (failure is None):
        raise ValueError("finish_start takes one of terminal_id or failure")

    def change(doc: dict[str, Any], moment: datetime) -> dict[str, Any]:
        if doc.get("attempt") != attempt:
            raise HandoffError(SUPERSEDED, 409)
        if terminal_id is not None:
            doc.update(state=STARTED, terminal_id=str(terminal_id), started_at=_stamp(moment))
        else:
            text = "".join(ch for ch in str(failure_text or "") if ch.isprintable())[:FAILURE_MAX]
            doc.update(state=FAILED, failure=_FAILURE_CODE.sub("_", str(failure).lower())[:40], failure_text=text)
        return doc

    doc = _change(handoff_id, (STARTING,), change, root=root, now=now)
    if terminal_id is not None:
        _audit("agent_handoff.start", "Agent handoff started in a terminal", doc, _root(root), terminal=doc["terminal_id"],
               cwd=doc.get("cwd_used"), attempt=attempt)
    else:
        _audit("agent_handoff.fail", "Agent handoff could not start", doc, _root(root), failure=doc.get("failure"),
               attempt=attempt)
    return doc


def cancel(handoff_id: Any, *, by: dict[str, Any], note: Any = "", root: RootLike = None,
           now: Optional[datetime] = None) -> dict[str, Any]:
    """사람의 Cancel — 대기 · 실패한 기록을 `cancelled` 로. 메모(`note`)는 사람이 쓴 글이고 글로만 그린다."""
    text = note_text(note)
    proof = by if isinstance(by, dict) else {}

    def change(doc: dict[str, Any], moment: datetime) -> dict[str, Any]:
        doc.update(state=CANCELLED, decided_at=_stamp(moment),
                   decided_by=_tail(proof.get("session")) or str(proof.get("by") or "")[:8])
        if text:
            doc["note"] = text
        return doc

    doc = _change(handoff_id, CANCELLABLE, change, root=root, now=now)
    _audit("agent_handoff.cancel", "Agent handoff cancelled", doc, _root(root))
    return doc


# ── 라우팅 근거 — 기존 라우터를 그대로 부른다 ───────────────────────────────────
# 새 라우터를 짓지 않는다. 순위는 `assignment.recommend_route`(과제 종류별 공개 벤치마크, 정책이 켜면 Nabla 실측이 덮는다 — `measured_overrides_public`)가
# 내고, 전문성은 프로필의 에이전트 청중 투영(`agent_profiles.project` — 설명 · 선언 과제 · 공개 스킬 · 지침 유무, 지침 본문과 비공개 스킬 이름은 없다)이
# 낸다. 여기서 하는 일은 라우터의 칸(에이전트 · 모델 · 강도 · 계정)을 에이전트마다 가장 높은 하나로 접고 handoff 자격을 붙이는 것뿐이다 — 종합 점수는
# 만들지 않는다(D142). 둘 사이의 판단(비슷한 순위면 분야 지침 · 스킬을 든 쪽)은 요청자(Del)가 하고 사람이 카드에서 승인한다.

WHY_MAX = 3
SKILLS_MAX = 6


def _skill_names(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise HandoffError("skills must be a list of skill names")
    return [v.strip()[:64] for v in value if v.strip()][:SKILLS_MAX]


def _evidence(cand: dict[str, Any]) -> dict[str, Any]:
    """라우터 후보 한 줄 → 기록 · 도구가 싣는 근거(값만, 계정 칸 없음). 못 잰 것은 None 이다 — 0 이 아니다."""
    bench = None
    if cand.get("score") is not None:
        bench = {"metric": cand.get("metric"), "score": cand.get("score"), "source": cand.get("source"), "as_of": cand.get("as_of")}
    seen = cand.get("outcomes") if isinstance(cand.get("outcomes"), dict) else {}
    outcomes = None
    if int(seen.get("n") or 0) > 0:
        clean = seen.get("first_review_clean") if isinstance(seen.get("first_review_clean"), dict) else {}
        outcomes = {"n": int(seen["n"]), "state": seen.get("state"), "first_review_clean": clean.get("rate")}
    return {"rank": cand.get("rank"), "tier": cand.get("tier"), "model": cand.get("model_id"), "effort": cand.get("effort"),
            "benchmark": bench, "outcomes": outcomes, "why": [str(w)[:240] for w in (cand.get("why") or [])][:WHY_MAX]}


def _card(profile: dict[str, Any], task_kind: str) -> dict[str, Any]:
    """전문성 카드 — 에이전트 청중으로 투영한 프로필의 persona · skills 구역에서만 읽는다."""
    from backend import agent_profiles

    try:
        shown = agent_profiles.project(profile, "agent", sections=["persona", "skills"])
    except ValueError:
        shown = {}
    persona = shown.get("persona") if isinstance(shown.get("persona"), dict) else {}
    skills = shown.get("skills") if isinstance(shown.get("skills"), dict) else {}
    kinds = [str(k) for k in (persona.get("declared_task_kinds") or []) if isinstance(k, str)][:8]
    return {"summary": str(persona.get("summary") or "")[:240], "task_kinds": kinds, "declares_task": task_kind in kinds,
            "instructions": bool(persona.get("private_instructions")),
            "skills": [str(s) for s in (skills.get("agent_skills") or []) if isinstance(s, str)][:SKILLS_MAX],
            "hidden_skills": int(skills.get("hidden_count") or 0)}


def candidates(task_kind: Any, *, skills: Any = None) -> dict[str, Any]:
    """넘길 수 있는 에이전트 후보 — 라우터의 순서 그대로, 에이전트마다 한 줄(`rank` 는 그 줄들 사이의 자리). 줄마다 근거(`_evidence`) · 전문성
    카드(`_card`) · handoff 자격(`handoff`: `"ok"` 또는 못 띄우는 까닭) · 받을 수 있는 권한 모드(`_modes`)가 실린다. 라우터가 뺀 에이전트는 `unavailable` 에 까닭과 함께 둔다.
    `skills` 를 주면 그 스킬을 모두 단 에이전트만 남긴다(라우터의 `needs.skills`)."""
    from backend import agent_profiles, assignment, roster

    kind = task_kind_of(task_kind)
    need = _skill_names(skills)
    snap = agent_profiles.snapshot_data()
    try:
        route = assignment.recommend_route(kind, audience="agent", needs={"skills": need} if need else None,
                                           snapshot=snap, persist_cache=False)
    except ValueError as exc:
        raise HandoffError(str(exc)[:200]) from None
    cards = {str(p.get("agent_id")): p for p in agent_profiles.list_profiles(snapshot=snap) if isinstance(p, dict)}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cand in route.get("candidates") or []:
        aid = str(cand.get("agent_id") or "")
        if not aid or aid in seen or aid in _PLATFORM_IDS:
            continue
        seen.add(aid)
        doc = roster.get_agent(aid) or {}
        problem, launcher, ceiling = _target_check(aid)
        rows.append({"agent_id": aid, "name": str(doc.get("name") or aid)[:80], **_evidence(cand),
                     "specialty": _card(cards[aid], kind) if aid in cards else None,
                     "handoff": problem or "ok", "side_chat": chat_problem(aid) or "ok",
                     "permission_modes": [] if problem else _modes(launcher, ceiling)})
    # 순위는 접은 목록에서 다시 센다 — 라우터의 칸 순위(모델 · 강도마다)를 그대로 두면 분모(에이전트 수)와 다른 집합이라 "#4 of 3" 이 된다
    for place, row in enumerate(rows, 1):
        row["rank"] = place
    unavailable: list[dict[str, Any]] = []
    for row in route.get("excluded") or []:
        aid = str((row or {}).get("agent_id") or "")
        if not aid or aid in seen or aid in _PLATFORM_IDS:
            continue
        seen.add(aid)
        unavailable.append({"agent_id": aid, "reason": str(row.get("detail") or row.get("reason") or "not eligible")[:200]})
    return {"task_kind": kind, "metric": route.get("metric"), "source": route.get("source"), "skills": need,
            "candidates": rows, "unavailable": unavailable}


def evidence_for(found: dict[str, Any], target: str, *, pick: str) -> dict[str, Any]:
    """`candidates` 의 결과에서 고른 대상의 근거 — 기록의 `route` 칸. 라우터가 순위를 매기지 않은 대상이면 그 까닭만 남는다."""
    row = next((r for r in found.get("candidates") or [] if r.get("agent_id") == target), None)
    base = {"pick": pick, "task_kind": found.get("task_kind"), "ranked": len(found.get("candidates") or [])}
    if row is None:
        why = next((r.get("reason") for r in found.get("unavailable") or [] if r.get("agent_id") == target), None)
        return {**base, "unranked": why or "The router has no ranking for this agent"}
    keep = ("rank", "tier", "model", "effort", "benchmark", "outcomes", "why", "specialty")
    return {**base, **{k: row.get(k) for k in keep}}
