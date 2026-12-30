"""어댑터 공통 인터페이스.

모든 모델 호출(CLI·향후 API)은 이 인터페이스 뒤로 추상화된다. graph_runner 는
어댑터의 구체 종류를 모른 채 `call()` 만 부른다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from backend.executor.failure import (
    COST_BOUND_UNAVAILABLE as COST_BOUND_UNAVAILABLE,
    COST_REFUSALS as COST_REFUSALS,
    DIALOG_ERROR as DIALOG_ERROR,
    FEEDBACK_ERROR as FEEDBACK_ERROR,
    NEEDS_COST_APPROVAL as NEEDS_COST_APPROVAL,
    SPEND_LIMIT_PREFIX as SPEND_LIMIT_PREFIX,
    FailureClass,
    classify_failure,
    cost_refusal_code as cost_refusal_code,
    human_cli_error as human_cli_error,
    is_auth_error as is_auth_error,
    is_cost_refusal as is_cost_refusal,
    is_dialog_error as is_dialog_error,
    is_feedback_error as is_feedback_error,
    is_no_retry_error as is_no_retry_error,
    is_quota_error as is_quota_error,
)


# ── 실행 권한 축(D80) ────────────────────────────────────────────────
# 에이전트가 파일·명령에 대해 갖는 권한. Claude Code 의 Shift+Tab 3단과 같은 구조이고,
# CLI 채팅이 그 순환을 그대로 노출한다. **단일 축이다** — 예전엔 `plan_mode: bool` 하나라
# '전부 허용'과 '계획만' 사이의 가운데 단이 아예 없었다.
#   full  = 전부 허용(헤드리스 기본, 지금까지의 동작)
#   edits = 작업 폴더 안 편집만 자동 승인 · 샌드박스 밖 명령/네트워크 차단
#   plan  = 읽기 전용, 변경 금지
# 각 어댑터의 네이티브 플래그는 어댑터 안에 있다(CLI 마다 이름이 다르다 — 2026-08-04 실측).
# 파일을 못 만지는 어댑터(API·mock)는 전부 무시하고, 프롬프트 꼬리만 graph_runner 가 붙인다.
PERMISSIONS = ("full", "edits", "plan")
DEFAULT_PERMISSION = "full"


def normalize_permission(value: Any) -> str:
    """모르는 값은 조용히 기본값으로 — 권한은 **막는 쪽으로 틀리는 게 낫지만**, 여기서
    임의 문자열을 통과시키면 어댑터가 `--permission-mode <쓰레기>` 로 죽는다. 호출부
    검증(CLI/API)이 1차이고 이건 최후 방어선이다."""
    return value if value in PERMISSIONS else DEFAULT_PERMISSION


# ── 조사 모드 · 네트워크(D400 · D402) ─────────────────────────────────
# `PERMISSIONS` 는 **어댑터가 아는 세 단**이다 — 조사 모드(`research`)는 그 위의 단이라 어댑터에는 `plan` 으로 내려간다
# (`backend/permissions.py` 의 `adapter_level`). 어댑터가 모르는 값을 받아 조용히 넓어지는 길(kimi 의 도구 목록·agy 의 `--mode`·
# 번들 MCP 가 모두 `plan` 일 때만 좁힌다)을 처음부터 없앤다. 조사 모드의 나머지 둘은 러너가 이 호출의 노드 사본에 싣는 비공개 키다:
#   `_research` — 이 plan 은 조사 모드의 것이다(결과를 내라고 시킨다). 이 표지를 읽는 어댑터만 plan 의 '계획 편향'을 피한다
#                 (claude — 네이티브 plan 모드는 ExitPlanMode 흐름을 시킨다). 표지를 못 읽으면 plan 그대로다 — 좁은 쪽으로 틀린다.
#   `_network`  — 이 노드의 네트워크 요청(True=허용 · False=차단). 키가 없으면 정해지지 않은 것 — 어댑터는 종전대로 돈다.
# 저장되는 구조·run 기록의 노드에는 없다(호출용 사본에만 있다).
NETWORK_KEY = "_network"
RESEARCH_KEY = "_research"


def network_of(node_spec: dict[str, Any]) -> Optional[bool]:
    """러너가 싣은 이 호출의 네트워크 요청 — True·False, 정해지지 않았으면 None(어댑터의 종전 동작)."""
    value = node_spec.get(NETWORK_KEY)
    return value if isinstance(value, bool) else None


def research_of(node_spec: dict[str, Any]) -> bool:
    """이 호출이 조사 모드의 것인가 — 어댑터에는 `plan` 으로 내려오고 이 표지가 붙는다."""
    return node_spec.get(RESEARCH_KEY) is True


def engine_hint(node_spec: dict[str, Any], key: str) -> Any:
    """로스터 manifest 의 `engine.<key>`(headless·stream·resume) — 세션 층이 `_engine` 으로 실어 준다.

    **실측된 값이 벤더 기본값을 이긴다.** M1 의 프로브가 manifest 에 적은 argv 가 있으면 어댑터는
    자기 추정 대신 그것을 쓴다. 없으면 None — 어댑터의 기본(벤더 문서·실측)으로 간다.
    """
    eng = node_spec.get("_engine") if isinstance(node_spec.get("_engine"), dict) else {}
    val = eng.get(key)
    return val if isinstance(val, dict) else None


#: argv 템플릿의 자리표시(`{prompt}`·`{session}`·`{cwd}`·`{model}`·`{effort}`·…).
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def placeholders_in(template_arg: str, values: dict[str, Any]) -> list[str]:
    """템플릿 인자 **원문**에 든 자리표시 중 `values` 가 아는 이름들(등장 순)."""
    return [m.group(1) for m in PLACEHOLDER_RE.finditer(template_arg) if m.group(1) in values]


def substitute_placeholders(template_arg: str, values: dict[str, Any]) -> str:
    """템플릿 인자 하나를 **한 번에** 치환한다 — 넣은 값 안의 `{…}` 는 다시 훑지 않는다.

    예전 구현은 키마다 `str.replace` 를 차례로 돌려, 먼저 넣은 값(프롬프트) 안의 `{model}`·`{session}` 까지
    자리표시로 읽었다 — f-string·Jinja 가 든 핸드오프를 받은 external 노드가 "substitution failed" 로 죽거나
    프롬프트가 조용히 바뀌었다(A-9, 2026-09-25 재현). 모르는 이름의 `{…}` 는 그대로 둔다.
    """
    return PLACEHOLDER_RE.sub(
        lambda m: str(values.get(m.group(1)) or "") if m.group(1) in values else m.group(0),
        template_arg)


def fill_args(template: Any, values: dict[str, Optional[str]], *,
              drop_empty: tuple[str, ...] = ()) -> Optional[list[str]]:
    """`{session}`·`{prompt}`·`{cwd}` 자리표시가 든 argv 템플릿 치환 — 값이 없는 자리가 있으면 None.

    `drop_empty` 에 든 키는 값이 비어 있어도 실패가 아니다: 그 자리표시 **하나로 된** 인자는
    통째로 빠지고, 바로 앞의 옵션 플래그(`-p`·`-z` 처럼 `-` 로 시작하는 인자)도 같이 빠진다 —
    어댑터가 그 값을 자기 방식(stdin·프리앰블 `-p`)으로 넣기 때문이다. 이게 없던 동안
    manifest 의 재개 템플릿(`exec resume {session} {prompt}`)이 `{prompt}` 자리를 "" 로
    채우는 어댑터에서 **통째로 None** 이 되어 실측된 재개가 한 번도 적용되지 않았다
    (검토 루프 1 #1). 값이 문자열로 있으면 그대로 치환한다 — 한 번에(`substitute_placeholders`).
    """
    if not isinstance(template, list) or not template:
        return None
    out: list[str] = []
    for raw in template:
        s = str(raw)
        keys = placeholders_in(s, values)
        empty = [k for k in keys if not values.get(k)]
        if any(k not in drop_empty for k in empty):
            return None
        if empty and len(keys) == 1 and s == "{" + keys[0] + "}":
            # 값 자리표시가 옵션의 값이었다면 그 옵션 플래그도 같이 뺀다(`-p {prompt}` → 없음)
            if out and out[-1].startswith("-") and out[-1] != "-":
                out.pop()
            continue
        out.append(substitute_placeholders(s, values) if keys else s)
    return out


#: PTY 로 친 프롬프트가 에이전트에 닿은 흔적이 없을 때의 오류 머리(`executor.sessions.PtySession`, D116 보강 2026-09-27).
#: 재시도 금지 목록에 넣지 않는다 — 부팅이 덜 끝난 TUI 에 글자가 먹힌 경우라면 같은 터미널에 다시 치는 것이 맞는 복구다.
UNREACHED_ERROR = "pty: the prompt never reached the agent"


#: 실측 여부를 가르는 토큰 수 키 — `cached`·`requests` 만으로는 계량이 아니다(usage_ledger 의 판정과 같은 셋)
TOKEN_COUNT_KEYS = ("input", "output", "total")


def has_token_counts(tokens: Any) -> bool:
    """input·output·total 중 하나라도 수(bool 제외)면 실측이 있다. 0 도 수다 — 벤더가 0 이라고 말한 것이다."""
    if not isinstance(tokens, dict):
        return False
    return any(isinstance(tokens.get(k), (int, float)) and not isinstance(tokens.get(k), bool)
               for k in TOKEN_COUNT_KEYS)


@dataclass
class AdapterResult:
    """한 번의 모델 호출 결과."""

    text: str                                   # 모델의 최종 응답 텍스트
    duration: float                             # 소요 시간(초)
    tokens: dict[str, Any] = field(default_factory=dict)  # {input, output, total, cached, requests} best-effort
    tokens_estimated: bool = False              # True = 실측 불가(어댑터가 토큰을 못 주는 CLI)
    cost_usd: Optional[float] = None            # 어댑터 자체 보고 비용(claude total_cost_usd 등) - 진단 값이다. 러너는 이것을 비용으로 쓰지 않고 `reported_cost_usd` 로만 남긴다
    raw: str = ""                               # 원본 stdout/stderr (디버깅용)
    ok: bool = True                             # 성공 여부
    error: Optional[str] = None                 # 실패 사유
    session_token: Optional[str] = None         # 세션 이어가기용 토큰(memory:session)
    # 벤더가 **스스로 보고한** 실행 사실(D130) — 노드 안에서 벌어진 일 가운데 답에 안 실리는 것. 있는 것만 싣는다:
    #   subagents {spawned, completed, failed, refused, max_depth}  자식 세션(claude subagent_stats · codex collab_tool_call)
    #   models {<이름>: {input, output, cost_usd}}                    한 호출이 모델을 둘 이상 썼을 때(자식·보조 모델)
    #   answered_by <이름>                                            부른 모델과 다른 모델이 답했을 때(원래 이름이 참조에 없으면 requested_model도)
    #   permission_denials [{tool}]                                   권한 천장에 걸려 거부된 호출
    #   web_searches <수>                                              벤더 내장 웹 검색 횟수
    # 러너는 해석하지 않고 기록에 옮긴다(`node_executions[].native`). 벤더가 말하지 않은 것을 0 으로 채우지 않는다.
    native: dict[str, Any] = field(default_factory=dict)
    # 진단용 구조화 메타데이터(R07) — 화면 문구(`error`)와 분리해 종료 코드 · 원문을 보존한다(`compare=False` 로 기존 동등성 유지).
    exit_code: Optional[int] = field(default=None, compare=False)
    raw_error: Optional[str] = field(default=None, compare=False)

    failure_class: FailureClass | None = field(init=False, default=None)
    retryable: bool | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        if not self.ok:
            source = self.raw_error if self.raw_error is not None else self.error
            self.failure_class, self.retryable = classify_failure(source)
        # 토큰이 비어 있으면 "실측 0" 이 아니라 "실측 없음" 이다.
        # 이걸 안 걸면 토큰을 못 주는 CLI(codex·kimi·grok 은 상황에 따라 빈 dict 를 준다)의
        # 호출이 measured 로 계상돼 비용 집계가 0 을 권위 있는 값처럼 보고한다.
        # antigravity 만 명시적으로 True 를 세팅하고 있었고(어댑터 1곳), 나머지는 구멍이었다.
        # 키만 있고 값이 전부 None 인 dict(usage 없는 grok·external json)도 같은 "실측 없음"이다(A-17).
        if not has_token_counts(self.tokens):
            self.tokens_estimated = True

    def to_log(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "duration": self.duration,
            "tokens": self.tokens,
            "ok": self.ok,
            "error": self.error,
        }


class AgentSession:
    """노드 하나가 소유하는 **살아 있는 세션** (D108 · M2).

    어댑터 `call()` 은 1회 호출이다. 팀 실행에서 노드는 루프 회차 사이에 자기 직전 발언을
    기억해야 하고(`session_scope: node`), 같은 에이전트를 쓰는 노드끼리 대화를 나눌 수도
    있어야 한다(`session_scope: run`). 그 수명을 이 객체가 든다 — 첫 `send()` 가 시작이고
    이후 `send()` 는 재개(`token`)다. 구현은 `backend/executor/sessions.py`
    (`HeadlessSession` = 어댑터 위에 얹은 재개 토큰, `PtySession` = 살아 있는 터미널).

    `on_output` 은 도는 **동안**의 조각을 받는다 — `{"kind": text|tool|write|think|say|pty|tool_output|result, ...}`.
    `block_id` 가 있는 글은 `text_mode: append|replace` 로 같은 블록을 잇거나 바꾸고 `block_done` 으로 끝난다.
    `tool_output` 은 아직 도는 호출의 제한된 출력 미리보기이고, `result` 만 호출을 마친다.
    러너가 이것을 `node_output` 이벤트로 바꾼다. 동기 콜백이다(스트림 리더 안에서 불린다).
    """

    token: Optional[str] = None
    capabilities: dict[str, bool] = {"stream": False, "resume": False, "pty": False}

    async def send(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_output: Optional[Callable[[dict], None]] = None,
        use_session: bool = False,
        images: Optional[list[Any]] = None,
    ) -> AdapterResult:
        """`images` 는 요청 본문에 실을 그림(`inline_images.InlineImage`, D585)이다 — 그림 칸을 짓는 어댑터(`Adapter.inline_images`)에만 넘어가고 나머지는 버린다."""
        raise NotImplementedError

    def close(self) -> None:
        """세션이 든 것을 회수한다(터미널 프로세스 등). 몇 번 불려도 안전해야 한다."""
        return None


def tell_status(on_progress: Optional[Callable[[dict], None]], node_spec: dict[str, Any], text: Optional[str]) -> None:
    """run 페이지에 알림 한 줄. 들을 곳이나 할 말이 없으면 아무 일도 없다."""
    if on_progress is not None and text:
        on_progress({"kind": "status", "text": text, "node": node_spec.get("id")})


#: 프롬프트가 벤더에 닿는 길(`Adapter.prompt_channel`). argv 는 Windows 명령줄 한도(32,766자)를 탄다(A-4).
PROMPT_CHANNELS = ("stdin", "argv", "http")
#: 권한 다이얼 강제 수준(`Adapter.enforces_permission`). enforced = 세 단 모두 벤더 플래그로 강제 ·
#: partial = 일부 단만(예: Windows codex 의 edits, 늘 권한 우회를 켜는 agy) · prompt-only = 프롬프트 꼬리뿐 ·
#: n/a = 파일·명령을 못 만지는 어댑터(API).
PERMISSION_ENFORCEMENT = ("enforced", "partial", "prompt-only", "n/a")
#: 네트워크 도구가 없는 어댑터(API · mock)의 `network_levels` — 걸 것이 없다(D403)
NETWORK_NA: dict[str, dict[str, str]] = {"read": {"allow": "n/a", "deny": "n/a"}, "write": {"allow": "n/a", "deny": "n/a"}}


class Adapter:
    """어댑터 베이스 클래스.

    서브클래스는 `call()` 을 구현한다. 인스턴스는 하나의 모델(models.json 엔트리)에
    대응한다.

    **능력 선언**(A-13) — 벤더마다 다른 세 축을 클래스 속성으로 적는다. 검증기·화면·세션 층이 어댑터를
    만들지 않고 읽는다(`adapters.adapter_capabilities`). 혼합 팀에서 "이 역할을 어느 벤더에 둘 수 있나" 가
    여기서 갈린다 — 노드의 `mcp` 는 소비하는 어댑터에서만 뜻을 갖고, 긴 인계는 argv 채널에서 한도에 걸린다.
    """

    #: "stdin" | "argv" | "http" — PROMPT_CHANNELS
    prompt_channel: str = "argv"
    #: 노드의 `mcp` 선택을 실제로 쓰는가(선언 주입 또는 툴 루프). False 면 그 선택은 무시된다.
    consumes_mcp: bool = False
    bundle_mcp_transports: tuple[str, ...] = ()
    #: PERMISSION_ENFORCEMENT 중 하나
    enforces_permission: str = "prompt-only"
    #: 단마다 강제 수준이 갈리는 어댑터만 적는다(D130) — `{full|edits|plan: PERMISSION_ENFORCEMENT}`. 없는 단은
    #: `enforces_permission` 이다. kimi 는 plan 을 도구 허용 목록으로 걸지만 edits 는 프롬프트 꼬리뿐이라 한 낱말로는
    #: "plan 은 믿어도 되는가" 에 답하지 못한다.
    permission_levels: dict[str, str] = {}
    #: 노드의 네트워크 요청(`network`, D402)을 벤더 장치로 어디까지 거는가(D403) — `{read|write: {allow|deny: PERMISSION_ENFORCEMENT}}`.
    #: read = 읽기 전용 단(plan · research), write = edits · full. enforced = 벤더 플래그·도구 목록·샌드박스가 그 상태를 지킨다 ·
    #: partial = 차단은 벤더의 웹 도구만 막고 에이전트가 돌리는 명령의 네트워크는 못 막는다 / 허용은 에이전트 자기 도구·샌드박스에 달렸다 ·
    #: prompt-only = 프롬프트 꼬리뿐 · n/a = 네트워크 도구가 없는 어댑터(API). 적지 않은 칸은 prompt-only 다 — 걸었다고 믿게 두지 않는다.
    #: Windows 의 codex 처럼 플랫폼에 따라 갈리는 어댑터는 `network_enforcement` 를 덮어쓴다.
    network_levels: dict[str, dict[str, str]] = {}
    #: 네이티브 팬아웃(벤더가 자기 안에서 띄우는 자식 에이전트)에 이 어댑터가 걸 수 있는 것(D130) — `off`(끈다)와
    #: 상한 이름(`max_concurrent`·`max_depth`). 빈 튜플이면 노드의 `dynamic_workflow: "off"`·`fanout_limits` 는 부탁도
    #: 못 된다(보낼 자리가 없다) — 검증기가 그것을 말한다.
    fanout_controls: tuple[str, ...] = ()
    #: 호출 하나가 몇 분에서 몇십 분 도는 **작업**인가(D134). 참이면 "한 번 불러 보는" 자리(등록 전 연결 테스트)와 설계
    #: 대화의 자동 배정이 이 어댑터를 부르지 않는다 — 짧은 질문 하나가 과금되는 조사 작업이 된다.
    long_running: bool = False
    #: 격리 모드(불변식 7)에서 자식이 사용자의 홈·프로필(개인 지침·설정·MCP·스킬)을 읽지 않는가. 벤더 어댑터는 자기 격리
    #: 홈을 주고 API 어댑터는 읽을 홈이 없다. 거짓이면 격리 모드도 사용자의 홈으로 돈다(외부 에이전트). 엔트리마다 갈리는
    #: 어댑터(ACP)는 `isolates_for` 를 덮어쓴다.
    isolates_home: bool = True
    #: 상속 모드의 raw 노드(시스템 지시 · 역할이 없다)에서 프롬프트를 **글자 그대로 메시지 맨 앞에** CLI 에 넘기는가(D533). 참이어야
    #: Chat 의 `/` 명령을 그 CLI 에 글 그대로 보낸다 — 그 CLI 가 헤드리스에서 명령을 펼치는지는 하네스 행의 `cli` 줄이 말한다.
    passes_slash_commands: bool = False
    #: 앞 턴의 재개 열쇠와 **다른 모델**을 한 호출에 실으면 벤더가 같은 세션(같은 기록)을 새 모델로 잇는가(D535). 실측한 어댑터만 참이다 —
    #: 거짓이면 옛 Chat 은 모델을 바꾼 첫 턴에 새 세션을 열고 저장된 대화를 프롬프트로 다시 실었다(D535 - 그 판정은 Nabla 의 채팅 턴과 함께 D651 3단계에
    #: 걷혔고 이 선언은 어댑터의 사실로 남는다). 엔트리마다 갈리는
    #: 어댑터(다른 벤더의 끝점으로 향한 행을 받는 claude)는 `switches_model_on_resume` 을 덮어쓴다.
    resume_switches_model: bool = False
    #: Chat 첨부 가운데 그림을 요청 본문의 벤더 그림 칸에 실어 보내는가(D585). 참인 어댑터만 세션 층이 `images=`(`inline_images.InlineImage` 목록)를
    #: 넘긴다 — 파일 도구가 없는 API 어댑터의 첨부 길이다. CLI 어댑터는 첨부를 작업 폴더에서 자기 도구로 열므로 거짓이다. 그 호출의 모델이 그림을 읽는지는
    #: 카탈로그의 `images` 가 따로 말한다(`inline_images.takes_images`).
    inline_images: bool = False

    def __init__(self, model_entry: dict[str, Any]):
        self.model_entry = model_entry
        self.model_id = model_entry.get("id", "unknown")
        self.supports_session = bool(model_entry.get("supports_session", False))

    def _report_answering_model(self, on_progress: Optional[Callable[[dict], None]], node_spec: dict[str, Any], native: dict[str, Any]) -> None:
        """답이 정해진 뒤 한 번만 알린다. 별칭이나 기본값이면 기록의 모델 참조만으로는 부른 이름을 알 수 없다."""
        if actual := native.get("answered_by"):
            selected = (node_spec.get("model") or {}).get("submodel")
            requested = native.get("requested_model") or selected or self.model_entry.get("cli_model")
            if not selected:
                native["requested_model"] = requested
            labels = self.model_entry.get("submodel_labels") or {}
            tell_status(on_progress, node_spec, f"{labels.get(actual) or actual} answered instead of {labels.get(requested) or requested}")

    @classmethod
    def capabilities_for(cls, model_entry: dict[str, Any]) -> dict[str, Any]:
        """이 엔트리로 만들 어댑터의 능력 선언 — 인스턴스를 만들지 않는다. 엔트리에 따라 갈리는 어댑터
        (external 의 `cli.stdin`)는 덮어쓴다."""
        return {"prompt_channel": cls.prompt_channel, "consumes_mcp": cls.consumes_mcp,
                "enforces_permission": cls.enforces_permission}

    @classmethod
    def permission_enforcement(cls, permission: str) -> str:
        """이 권한 단을 어댑터가 어떻게 거는가 — 단마다 적은 값이 있으면 그것, 없으면 어댑터 전체의 선언."""
        level = cls.permission_levels.get(permission)
        return level if level in PERMISSION_ENFORCEMENT else cls.enforces_permission

    @classmethod
    def permission_enforcement_for(cls, model_entry: dict[str, Any], permission: str) -> str:
        """같은 질문을 엔트리까지 보고 답한다 — 에이전트마다 수준이 갈리는 어댑터(acp, D135)가 덮어쓴다."""
        return cls.permission_enforcement(permission)

    @classmethod
    def network_enforcement(cls, model_entry: dict[str, Any], permission: str, network: bool) -> str:
        """노드의 네트워크 요청(`network` — True=허용 · False=차단)을 이 어댑터가 `permission`(어댑터 단: full·edits·plan)에서 어떻게
        거는가(D403) — `network_levels`. 이 값이 `enforced` 가 아니면 러너가 run 기록과 CLI 에 안내를 남긴다(걸었다고 믿게 두지 않는다)."""
        group = "read" if permission == "plan" else "write"
        level = (cls.network_levels.get(group) or {}).get("allow" if network else "deny")
        return level if level in PERMISSION_ENFORCEMENT else "prompt-only"

    @classmethod
    def resume_keeps_tool_policy(cls, node_spec: dict[str, Any]) -> bool:
        """재개한 세션이 이번 호출의 도구 정책(웹 도구 · 읽기 전용 허용 목록)을 다시 받는가 - 대부분의 어댑터는 호출마다 플래그로 건다(True).
        세션을 만들 때 도구를 묶는 어댑터(kimi 의 상속 모드 - `--agent-file` 은 `-S` 와 같이 못 쓴다)는 False 라서, 이 run 밖에서 심은 세션을 이으면 이번 요청의
        도구 제한이 닿지 않는다(D406). 러너가 run 기록 · 안내의 수준을 그만큼 낮춰 적는다."""
        return True

    def takes_lookup(self, node_spec: dict[str, Any]) -> bool:
        """이 호출에 기억을 찾는 도구를 붙일 수 있는가(D799) — 러너가 그 도구를 주는 어댑터에만 묻는다. 깔린 CLI 의 판이나 모델에 따라 갈리는 어댑터가 덮어쓴다(파일 ·
        하위 프로세스를 만질 수 있어 이벤트 루프 밖에서 부른다)."""
        return True

    @classmethod
    def switches_model_on_resume(cls, model_entry: dict[str, Any]) -> bool:
        """이 엔트리의 재개한 세션이 다른 모델로 이어지는가(`resume_switches_model`, D535)."""
        return cls.resume_switches_model

    @classmethod
    def isolates_for(cls, model_entry: dict[str, Any]) -> bool:
        """격리 모드가 이 엔트리의 자식을 사용자의 홈·프로필에서 정말 떼어 내는가(`isolates_home`)."""
        return cls.isolates_home

    @classmethod
    def guards_plan_for(cls, model_entry: dict[str, Any]) -> bool:
        """사람 없이 맡기는 읽기 전용 턴(설계 대화의 자동 배정)을 이 엔트리에 줘도 되는가 — plan 을 어댑터가 스스로 걸고
        (프롬프트로만 부탁하는 것이 아니다) 격리 모드가 정말 격리한다. 어댑터 전체의 `partial`(agy — `--mode plan` 에 권한
        우회가 늘 같이 붙는다. 막히는지는 다시 잴 일이다)은 받는다. 권한이 에이전트의 질문에 달린 어댑터(acp)는 덮어쓴다."""
        return (cls.permission_enforcement_for(model_entry, "plan") in ("enforced", "partial", "n/a")
                and cls.isolates_for(model_entry))

    async def call(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        resume_token: Optional[str] = None,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> AdapterResult:
        """합성된 프롬프트로 모델을 호출한다.

        Args:
            prompt: prompt_composer 가 합성한 전체 프롬프트.
            node_spec: 노드 스펙 dict(모델·output_contract 등 참조용).
            workspace_dir: 이 노드의 작업 폴더(cwd). 격리 폴더 또는 공유 워크스페이스(D16).
            resume_token: 세션 이어가기 토큰(있으면). 미지원 어댑터는 무시.
            timeout: 초 단위 타임아웃. **None = 무제한**(노드 `timeout_seconds: null`).
                어댑터는 이 값을 `or 300.0` 같은 기본값으로 되살리지 마라 — 그러면
                "끝날 때까지"가 조용히 5분으로 줄어든다.
            artifacts_dir: 로그·부산물(codex -o 등)을 쓸 폴더. None 이면 workspace_dir
                (격리 모드의 기존 동작). 공유 워크스페이스에선 반드시 분리해 repo 오염 방지.
            shared_workspace: cwd 가 사용자 repo(공유 작업 폴더)임을 표시.
            context_md: 노드 role 컨텍스트(MD). CLI 어댑터는 자기 네이티브 경로
                (CLAUDE.md/AGENTS.md — per-node 격리 설정 dir)에 써서 주입.
            permission: 실행 권한(D80, D28 확장) — `PERMISSIONS` 중 하나.
                full=전부 허용 · edits=편집만(샌드박스 유지) · plan=읽기 전용.
                파일 조작 불가 어댑터(API/mock)는 무시.
            system_prompt: Nabla 정체성 등 system 레벨 지시. 사용자 프롬프트는 불변.
                claude=--append-system-prompt · openai=system 메시지 · codex=입력 프리앰블.
        """
        raise NotImplementedError
