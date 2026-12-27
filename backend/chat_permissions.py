"""Chat 입력창의 권한 모드(D520) — 대화마다 고르는 다섯 칸을 실행 권한 단(D80 · D400)에 잇고, 그 단이 그 에이전트에서 정말 걸리는가를
서버 한 곳에서 판정한다. 화면(`frontend/src/lib/chatPermission.js`)은 이 판정을 그리기만 한다 — 같은 규칙을 화면에서 다시 지으면 두 벌이 되어 갈라진다.

칸 → 요청(옛 Chat 입력창의 채팅 턴. 그 입구는 D651 3단계에 걷혔고 노드 하나 run 이 `agent.strict_permission` 과 run 의 `permission` 을 받는다 — Approve everything 은
옛 run 의 재개만 잇는다)(고르지 않은 대화는 그 에이전트가 거는 가장 좁은 칸 — `default_mode`, owner 결정 2026-10-29. 사람이 `Start chats with Full access` 를 켠
에이전트는 Full access 다 — `backend/chat_yolo.py`):

| 칸 | 요청 | 뜻 |
|---|---|---|
| Approve everything | `approval: "all"` | 이 턴의 모든 행동이 사람 승인을 기다린다 — 노드는 아래 자기 설정의 단으로 돈다 |
| Read-only | `permission: research` | 읽고 답한다 · 아무것도 바꾸지 않는다 · 네트워크 기본 차단(D400 · D402) |
| Plan | `permission: plan` | 읽고 계획을 낸다 · 아무것도 바꾸지 않는다 |
| Auto-edit | `permission: edits` | 작업 폴더의 편집은 묻지 않는다 · 나머지는 벤더의 제한 그대로 |
| Full access | `permission: full` | 묻지 않고 편집 · 명령 |
| Agent's own settings | (`strict_permission` 만) | 지금 동작 그대로 — run 은 full, 상속 에이전트의 노드는 edits(D111), 상한(D195)이 그 위다. 어떤 칸도 못 거는 에이전트에서는 막는다 |

벤더 플래그는 어댑터 안에 있다(D80 — `claude_cli._PERM_ARGS` · `codex_cli._perm_args` · `grok_cli._PERM_MODE` …). 여기서 다시 적지 않는다 — 여기는 그
어댑터가 그 단을 **얼마나** 거는가(`adapters.permission_enforcement` 와 노드 조건의 낮춤 `permissions.permission_level`)를 화면의 말로 옮긴다.

- `enforced` — 고를 수 있다.
- `partial` — 고를 수 있고 못 거는 부분을 한 줄로 말한다(`note`). 다만 공식 문서로는 막히는 것이 없는 단(agy 의 plan · edits — 늘 붙는 always-proceed 플래그가 모든
  모드에서 쓰기 · 명령을 승인한다)은 Chat 에서 막는다(`_CHAT_PROMPT_ONLY`).
- `prompt-only` · `n/a` · 모름 — 고를 수 없다(`note` 가 까닭이다). 프롬프트의 부탁을 모드라고 부르지 않는다.
- 에이전트의 권한 상한(D195)보다 넓은 단 — 고를 수 없다. 러너가 상한으로 좁혀 돌리므로 고른 이름과 다르게 돈다.

화면의 판정은 로스터 응답의 캐시라 낡을 수 있다 — 그래서 입력창의 턴(`strict_permission`)은 시작 직전에 서버가 평탄화가 끝난 노드로 다시 잰다(`enforce`):
주 모델이 못 걸면 400, 그 단을 못 걸거나 주 모델보다 덜 거는 폴백 후보는 그 턴의 노드에서 뺀다(쿼터에서 갈아탄 후보가 제한을 조용히 풀지 않게 — `_keeps`). 입력창이 아닌 부름(Build 노드
패널의 솔로 호출 · 위임 Task 의 노드 하나 run — 둘 다 권한을 싣는다)은 종전 그대로다 — 실제로 받은 수준은 run 기록의 `permission_enforcement` 가 적고,
Read-only 는 러너의 안내(`permission_notice`)도 말한다.

판정의 노드는 Chat 이 실제로 띄우는 즉석 solo 노드다 — 전송로는 늘 headless 이고(`runs_api._agent_solo_structure`) 하네스 모드는 에이전트의 기본이며(Chat 은
`harness_mode` 를 싣지 않는다) MCP 는 에이전트가 든 것이다(`roster.node_overlay`). 상속 모드(D111)는 사용자의 설정이 Nabla 의 플래그와 같이 돌아 읽기 전용이
`partial` 로 내려간다(`permissions.permission_level`). edits 에도 같은 말을 단다 — 사용자의 허용 규칙이 edits 보다 넓을 수 있다(기록의 수준은 바꾸지 않는다).
조사 모드(Read-only)의 네트워크 기본 차단을 벤더 스위치로 못 거는 에이전트에는 그 사실을 한 줄 더한다(`permissions.network_decision`).

`chat_permissions` 칸은 `GET /api/registry/roster`(와 단건)의 응답에만 있는 파생 칸이다(`roster.DERIVED_KEYS` · `repository_edit._DERIVED` 가 저장에서 벗긴다).
얹는 자리는 두 라우트가 이미 부르는 `agent_profiles.attach_roster_eligibility` 다 — 자격 칸과 같은 모델 행을 한 번 읽어 쓰고, 라우트 함수 자체(하드 스톱 대장이
지문을 잡는 자리)는 건드리지 않는다.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from backend import chat_yolo, permissions, roster, storage
from backend.executor.adapters import adapter_target, intercepts_all_tools, permission_enforcement
from backend.executor.adapters.isolation import INHERIT, harness_mode_of

#: 요청의 `permission` 으로 가는 단 — 러너의 권한 축(D80 · D400) 그대로다
CHAT_LEVELS = (permissions.RESEARCH, "plan", "edits", "full")
#: Approve everything(owner 결정 2026-10-29) — 권한 단이 아니라 이 턴의 승인 정책을 모든 행동으로 좁히는 칸이다(요청의 `approval: "all"`)
APPROVE = "approve"
#: 화면이 고르는 칸 — 가장 좁은 것부터다. 새 대화의 기본은 이 순서에서 그 에이전트가 거는 첫 칸이다(`chatPermission.defaultMode`). 에이전트 자기 설정 칸
#: (`agent` — 단도 승인도 싣지 않는다)은 이 다섯의 판정에서 나온다(`own_settings`)
CHAT_MODES = (APPROVE, *CHAT_LEVELS)
#: 그 에이전트 자기 설정 칸 — 요청에 단도 승인도 싣지 않는다(입력창은 `strict_permission` 만 실어 서버가 `enforce_own` 으로 다시 잰다)
AGENT = "agent"
#: 화면의 칸 이름 — 까닭 문구가 칸을 부를 때 쓴다. 화면의 이름(`frontend/src/lib/chatPermission.js` 의 `MODES`)과 글자까지 같다(시험이 잰다)
LABELS = {APPROVE: "Approve everything", permissions.RESEARCH: "Read-only", "plan": "Plan", "edits": "Auto-edit", "full": "Full access"}
#: 사람 없이 도는 조사 모드 run(Del 이 지은 Routine, D538)이 남기는 값 — 입력창의 칸이 아니라서 로스터 판정(`for_agent`)에는 없다. 재개 · 복구는 시작 때와
#: 같은 판정(`enforce_unattended`)을 다시 한다
UNATTENDED = "unattended"
#: 재개 계보를 끝까지 확인하지 못한 조사 모드 run 이 남기는 값 — 사람 없이 돌았는지 모르므로 재개마다 노드별 읽기 전용을 건다(`enforce_research_nodes`)
UNVERIFIED = "unverified"
#: run.json 에 남는 `chat_permission` 의 값 — 입력창이 고른 칸과 사람 없이 도는 run 의 표지다. 재개가 그 값으로 다시 잰다(`recheck`)
MODE_VALUES = (*CHAT_MODES, AGENT, UNATTENDED, UNVERIFIED)
#: 단과 Approve everything 을 함께 실은 요청 · 기록의 거절 문구(PR #285 8차 리뷰 — 턴 라우트와 재개가 같은 말을 쓴다)
COMBINED = "Approve everything can't be combined with a permission mode."

# 사용자 대면 문구(영어). 고를 수 없는 까닭과 덜 걸리는 부분 — 화면은 이 글을 그대로 보인다.
_NA = "This agent can't edit files or run commands, so there is nothing to limit."
_NO_MODE = "This agent has no {label} mode that Nabla can switch on. It runs with its own settings."
_MCP = "{label} can't be enforced: the MCP servers this agent uses are not limited."
_UNKNOWN = "Nabla can't tell how this agent applies permissions."
_BY_TIER = "This node picks its model by tier when it runs, so Nabla can't tell how it applies permissions."
_BY_POOL = "This node picks an agent from its pool when it runs, so Nabla can't tell how it applies permissions."
_CEILING = "This agent is limited to {label} in Studio."
_INHERIT = "Your own settings for this agent, like MCP servers and allow rules, still apply."
_FULL_PARTIAL = "This agent may still hold back some actions itself."
_NET_PROMPT = "Web access is turned off only by asking in the prompt."

_FALLBACK = "Fallback models that can't keep this mode as fully are skipped."
_TERMINAL = "A terminal session can't take Nabla's permission flags."
_APPROVE_OFF = "This agent can't ask before each action, so Nabla can't hold every step for approval."
_OWN_OFF = "Nabla can't enforce any mode for this agent, so it can't run in Chat."
_RESUME = "A resumed session keeps the tools it started with, and this agent can't change them."
_RESUME_NEW = "Each turn starts a new session, because a resumed one keeps its old tools."

# 어댑터가 `partial` 로 선언한 단의 까닭 — (어댑터 클래스, 어댑터 단). 단의 수준은 어댑터가 선언하고(`permission_levels` · `enforces_permission`)
# 이 표는 까닭만 말한다. 단이 None 이면 그 어댑터의 모든 단이다. 어댑터가 partial 이라고 하는데 이 표에 없으면 일반 문구다(`_partial_note`).
_ADAPTER_PARTIAL = {
    # Windows 의 workspace-write 샌드박스는 셸 프로세스 생성 자체를 막아 edits 를 danger-full-access 로 돌린다(`codex_cli._perm_args`, 2026-09-03 실측)
    ("CodexCLIAdapter", "edits"): "On Windows its sandbox blocks commands, so Codex runs this mode without the sandbox.",
    # ACP 는 에이전트가 물을 때만 `decide` 가 거절할 수 있다(D135) — 묻지 않는 도구는 막지 못한다
    ("AcpCLIAdapter", None): "Nabla can refuse only the actions this agent asks about.",
}

# Chat 에서는 고르지 못하게 하는 (어댑터 클래스, 어댑터 단) — 어댑터의 선언은 partial 이지만(Build 의 기록 · 검증기는 그 선언을 그대로 읽는다) 공식 문서로는
# 막히는 것이 없는 단이다. agy 는 늘 `--dangerously-skip-permissions` 와 같이 돈다 — 공식 문서(antigravity.google CLI headless · modes, 2026-10-29 읽음): 그 플래그는
# "approves all tool calls, including file writes and command execution"(always-proceed)이고 실행 모드보다 앞서며, plan 은 프롬프트에 `/plan` 접두를 붙이는 모드다.
# 어댑터의 2026-08 실측(plan 이 편집을 막았다)은 문서가 받쳐 주지 않는다 — 실제 차단을 다시 재기 전에는 프롬프트의 부탁으로 친다(PR #285 리뷰).
_CHAT_PROMPT_ONLY = {
    ("AntigravityCLIAdapter", "plan"): "Antigravity runs here with --dangerously-skip-permissions, which approves file writes and commands in every mode.",
    ("AntigravityCLIAdapter", "edits"): "Antigravity runs here with --dangerously-skip-permissions, which approves file writes and commands in every mode.",
}


#: 그 에이전트 전체에 걸린 경고 — 입력창의 권한 메뉴와 에이전트 화면이 같은 글을 그린다. Chat 은 위 표로 그 칸을 막지만 사람이 왜 그 칸이 없는지를 메뉴를 열기 전에 알아야 한다.
_WARNINGS = {"AntigravityCLIAdapter": "Plan mode isn't enforced on Antigravity. It runs with --dangerously-skip-permissions, so it can write files and run commands in every mode."}


class Refused(ValueError):
    """고른 단을 이 run 의 에이전트가 걸지 못한다 — 라우트가 400 으로 옮긴다(`runs_api` 의 노드 하나 run · 재개). 글은 화면의 까닭 문구다."""


def _off(note: str) -> dict[str, Any]:
    return {"available": False, "enforcement": None, "note": note}


def chat_node(doc: dict[str, Any]) -> dict[str, Any]:
    """이 에이전트와의 Chat 턴이 도는 즉석 solo 노드 — 판정에 드는 칸만(하네스 모드 · 전송로 · 에이전트가 든 MCP)."""
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    node: dict[str, Any] = {"id": "agent", "harness_mode": roster.default_harness_mode(doc), "transport": "headless"}
    if harness.get("mcp"):
        node["mcp"] = list(harness["mcp"])
    return node


def default_level(doc: dict[str, Any]) -> str:
    """요청이 권한을 싣지 않을 때(Default) 그 노드가 허락받는 단 — 러너와 같은 규칙(`permissions.from_request` · `permissions.granted`)이다."""
    return permissions.granted(chat_node(doc), permissions.from_request(None), ceiling=roster.permission_ceiling(doc))


def _adapter_class(entry: dict[str, Any]) -> Optional[str]:
    target = adapter_target(entry)
    return target.split(":", 1)[1] if target else None


def _partial_note(entry: dict[str, Any], native: str, level: str) -> str:
    if level == "full":
        return _FULL_PARTIAL
    cls = _adapter_class(entry)
    return _ADAPTER_PARTIAL.get((cls, native)) or _ADAPTER_PARTIAL.get((cls, None)) or f"{LABELS[level]} is only partly enforced by this agent."


def _network_note(node: dict[str, Any], native: str, entry: dict[str, Any]) -> Optional[str]:
    """조사 모드의 네트워크 기본 차단(D402)을 벤더 스위치로 하나도 못 거는 에이전트면 그 한 줄 — 러너가 기록에 적는 결정(`permissions.network_decision`)과
    같은 함수다. 덜 걸리는 것(`partial`)은 따로 말하지 않는다: 그 까닭(상속 모드 · 에이전트의 승인 요청)은 읽기 전용의 덧말이 이미 말한다."""
    decision = permissions.network_decision(node, None, permissions.RESEARCH, native, entry, run_permission=permissions.RESEARCH)
    return _NET_PROMPT if decision.requested is False and decision.enforcement == "prompt-only" else None


def judge_node(node: dict[str, Any], entry: Optional[dict[str, Any]], level: str, ceiling: Optional[str] = None, *,
               resumed: bool = False) -> dict[str, Any]:
    """노드 하나 · 모델 행 하나에서 한 단의 판정 — `{available, enforcement, note}`. `node` 는 그 턴의 노드(하네스 모드 · 전송로 · MCP)이고 `enforcement` 는
    러너가 그 노드의 기록에 적을 수준과 같다(`TeamRunner._permission_level` — 어댑터의 선언 `permission_enforcement`, PTY 터미널이면 `prompt-only`, 그다음
    `permissions.permission_level` 의 낮춤). `resumed` 는 그 턴이 앞 턴의 세션을 잇는가다 — 재개한 세션에 도구 정책을 못 거는 어댑터(kimi 상속 모드)의 읽기 전용은
    프롬프트의 부탁이 된다(D406). 로스터의 판정(`judge`)과 턴 직전의 집행(`enforce`)이 같은 함수다."""
    return _judge(node, entry, level, ceiling, resumed=resumed)[0]


def _judge(node: dict[str, Any], entry: Optional[dict[str, Any]], level: str, ceiling: Optional[str] = None, *,
           resumed: bool = False, run_permission: Optional[str] = None) -> tuple[dict[str, Any], list[str]]:
    """`judge_node` 의 몸 — (판정, 덧말 조각). 조각은 판정의 `note` 를 이룬 한계 하나하나다(고를 수 없으면 빈 목록). 폴백 후보가 주 모델보다 덜 거는지를
    조각으로 견준다(`_keeps`)."""
    if level == APPROVE:
        return _judge_approval(node, entry, ceiling, run_permission)
    if _actionless(node, entry):
        return _off(_NA), []            # 제한할 행동이 없다 — 상한이 있어도 그 까닭이 먼저다
    if permissions.within(level, ceiling) != level:
        return _off(_CEILING.format(label=LABELS.get(str(ceiling), str(ceiling)))), []
    if not isinstance(entry, dict):
        return _off(_UNKNOWN), []
    node = {**node, "permission": level}
    native = permissions.native(node, level, single_model=True, ceiling=ceiling)
    terminal = (node.get("transport") or "headless") == "pty"
    if terminal:
        declared: Optional[str] = "prompt-only"     # 터미널 세션은 사용자 자신의 TUI 설정으로 뜬다 — 플래그를 못 싣는다(`TeamRunner._permission_enforcement`)
    else:
        try:
            declared = permission_enforcement(entry, native)
        except Exception:  # noqa: BLE001 — 능력을 못 읽었으면 걸린다고 하지 않는다
            declared = None
    enforcement, reason = permissions.permission_level(declared, node, native, entry, resumed=resumed)
    label = LABELS[level]
    if terminal:
        return _off(_TERMINAL), []
    closed = _CHAT_PROMPT_ONLY.get((_adapter_class(entry), native)) if enforcement in ("enforced", "partial") else None
    if closed:
        return _off(closed), []
    if enforcement == "n/a":
        return _off(_NA), []
    if enforcement == "prompt-only":
        if reason == "resume":
            return _off(_RESUME), []
        return _off(_MCP.format(label=label) if reason == "mcp" else _NO_MODE.format(label=label)), []
    if enforcement not in ("enforced", "partial"):
        return _off(_UNKNOWN), []
    notes: list[str] = []
    if enforcement == "partial" and reason != "inherit":
        notes.append(_partial_note(entry, native, level))
    if harness_mode_of(node) == INHERIT and level != "full":
        notes.append(_INHERIT)
    if level == permissions.RESEARCH:
        net = _network_note(node, native, entry)
        if net:
            notes.append(net)
    return {"available": True, "enforcement": enforcement, "note": " ".join(notes) or None}, notes


def _actionless(node: dict[str, Any], entry: Optional[dict[str, Any]]) -> bool:
    """제한할 행동이 없는 에이전트인가 — 파일도 명령도 못 다루고(어댑터가 `full` 을 `n/a` 로 선언 — API) 노드 MCP 도 없다. 안내 문구로 가리지 않는다
    (PR #285 7차 리뷰 — 상한이 있는 API 에이전트는 넓은 단의 까닭이 상한 문구로 바뀌어 문구 비교가 틀렸다). 능력을 못 읽었으면 행동이 있다고 본다."""
    if not isinstance(entry, dict) or node.get("mcp"):
        return False
    try:
        return permission_enforcement(entry, "full") == "n/a"
    except Exception:  # noqa: BLE001 — 능력을 못 읽었으면 행동이 없다고 하지 않는다
        return False


def _judge_approval(node: dict[str, Any], entry: Optional[dict[str, Any]],
                    ceiling: Optional[str] = None, run_permission: Optional[str] = None) -> tuple[dict[str, Any], list[str]]:
    """Approve everything 의 판정 — 그 노드가 도는 단에서 모든 행동이 Nabla 의 승인 대기열에 오는가. 러너와 같은 함수(`adapters.intercepts_all_tools`)로 잰다:
    그것이 거짓인 실행체에는 러너가 노드 시작만 묻고 그 뒤의 행동은 묻지 않는다(`TeamRunner._invoke`) — 그런 실행체에서 이 칸을 열면 시작을 한 번 허락한 뒤의
    행동이 승인 없이 돈다(PR #285 5차 리뷰). 그래서 headless Claude(승인 훅이 모든 도구 사용을 묻는다)와, 그 단에서 모든 행동 전에 묻는다고 잰 ACP 엔트리
    (`acp.asks_all_tools`)만 고를 수 있다. 권한 단을 넓히지 않으므로 노드는 그 run 이 실제로 도는 단(`run_permission` 에서 낸 `permissions.granted` — 상한 포함)으로
    돌고, 그 단으로 잰다. 터미널(PTY)은 승인 훅을 못 건다(러너는 headless 에만 건다). 재개는 상관없다 — 훅 · 권한 요청은 호출마다 걸린다.

    `run_permission` 은 러너에 넘어가는 run 권한이다 — 턴 직전이면 요청의 실효 권한(라우트의 `permission`, 옛 `plan` 칸 포함), 재개면 저장된 실효 권한
    (`permissions.of_run` — 재개가 새 run 에 넘기는 값)이다. 주지 않으면(로스터의 판정 — 입력창의 Approve everything 은 권한을 싣지 않는다) 요청에 권한이 없을
    때의 단이다. 판정한 단과 실제로 도는 단이 같아야 한다(PR #285 9차 리뷰 — 판정을 늘 요청에 권한이 없을 때의 단으로 하자, `plan: true` 를 실은 턴은 full 로
    판정받고 plan 으로 돌았다)."""
    if not isinstance(entry, dict):
        return _off(_UNKNOWN), []
    if (node.get("transport") or "headless") == "pty":
        return _off(_TERMINAL), []
    if _actionless(node, entry):
        # 파일도 명령도 못 다루는 에이전트(API · 노드 MCP 없음)에는 승인할 행동이 없다 — 단들과 같은 까닭을 단다
        return _off(_NA), []
    level = permissions.granted(node, run_permission or permissions.from_request(None), ceiling=ceiling)
    native = permissions.native({**node, "permission": level}, level, single_model=True, ceiling=ceiling)
    try:
        every = intercepts_all_tools(entry, native)
    except Exception:  # noqa: BLE001 — 못 읽었으면 묻는다고 하지 않는다
        every = False
    if not every:
        return _off(_APPROVE_OFF), []
    return {"available": True, "enforcement": "enforced", "note": None}, []


def _fallback_refs(source: dict[str, Any]) -> list[Any]:
    refs = source.get("fallback_models") if isinstance(source, dict) else None
    return list(refs) if isinstance(refs, list) else []


#: 강제 수준의 세기 — 제한하는 단에서 폴백 후보가 주 모델보다 덜 거는지를 이것으로 견준다
_STRENGTH = {"partial": 1, "enforced": 2}


def _keeps(node: dict[str, Any], ref: Any, by_id: dict[str, dict[str, Any]], level: str, ceiling: Optional[str],
           primary: tuple[dict[str, Any], list[str]], run_permission: Optional[str] = None) -> bool:
    """폴백 후보 하나가 그 단을 주 모델만큼 거는가 — `primary` 는 주 모델의 (판정, 덧말 조각)이다. id 로 고른 후보만 잰다: 티어로 고르는 후보(`{tier}`)는 어느
    모델이 될지 미리 모르므로 못 거는 것으로 친다.

    제한하는 단(Read-only · Plan · Auto-edit)에서는 고를 수 있는 것만으로 모자란다 — 강제 수준이 주 모델보다 낮지 않고(`enforced` > `partial`) 화면이 그 칸에 말한
    덧말 밖의 새 한계(덧말 조각)가 없어야 남는다. 러너가 쿼터 · 실패에서 그 후보로 갈아타면 사람이 고르며 읽은 제한이 실행 도중 약해지기 때문이다(PR #285 3차 리뷰 —
    Plan 을 다 거는 격리 codex 의 폴백으로 묻는 것만 거절하는 hermes-acp 가 남았다. 수준이 같아도 Read-only 의 웹 차단을 프롬프트로만 하는 kimi-acp 같은 후보는
    덧말 조각이 늘어 빠진다). Full access 에는 약해질 제한이 없어 고를 수 있으면 남긴다 — 그 단의 `partial` 은 에이전트가 스스로 덜 할 수 있다는 뜻이다."""
    mid = ref.get("id") if isinstance(ref, dict) else None
    if not mid:
        return False
    cell, notes = _judge(node, by_id.get(str(mid)), level, ceiling, run_permission=run_permission)
    if not cell["available"]:
        return False
    if level == "full":
        return True
    first, first_notes = primary
    return (_STRENGTH.get(str(cell["enforcement"]), 0) >= _STRENGTH.get(str(first["enforcement"]), 0)
            and set(notes) <= set(first_notes))


def judge(doc: dict[str, Any], entry: Optional[dict[str, Any]], level: str,
          rows: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """로스터 편 하나에서 한 단의 판정. 그 에이전트의 폴백 후보(`harness.fallback_models`) 가운데 그 단을 못 걸거나 주 모델보다 덜 거는 것이 있으면 덧말을 단다
    — 그 턴에서 빠진다(`_keeps` · `enforce`). 앞 턴의 세션을 이으면 그 단을 못 지키는 칸(재개한 세션이 처음 묶인 도구를 지키는 에이전트의 읽기 전용 단)은
    `resume: false` 를 단다 — 입력창은 그 칸에서 재개 열쇠를 싣지 않고 앞 대화를 프롬프트로 보낸다(`chatPermission.permissionResumes`), 서버는 그래도 열쇠를 실은
    엄격한 턴을 거절한다(`enforce`)."""
    ceiling = roster.permission_ceiling(doc)
    node = chat_node(doc)
    primary = _judge(node, entry, level, ceiling)
    cell = primary[0]
    if not cell["available"]:
        return cell
    if not judge_node(node, entry, level, ceiling, resumed=True)["available"]:
        cell = {**cell, "resume": False, "note": " ".join(filter(None, [cell["note"], _RESUME_NEW]))}
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    refs = _fallback_refs(harness)
    if refs and rows is not None and not all(_keeps(node, ref, rows, level, ceiling, primary) for ref in refs):
        cell = {**cell, "note": " ".join(filter(None, [cell["note"], _FALLBACK]))}
    return cell


def own_settings(modes: dict[str, dict[str, Any]], actionless: bool = False) -> dict[str, Any]:
    """그 에이전트 자기 설정 칸(`agent`)의 판정 — 다섯 칸 가운데 하나라도 걸면 고를 수 있다(무엇을 걸 수 있는지 아는 에이전트를 사람이 넓게 쓰는 칸이다).
    하나도 못 걸 때, 네 단이 모두 "제한할 것이 없다"(`n/a` — 파일 · 명령 · 노드 MCP 가 없다)면 고를 수 있다(제한할 행동이 없다). 그 밖(외부 명령처럼 행동은
    하는데 Nabla 가 걸 장치가 없다 · 판정 못 함)은 막는다 — owner 결정(2026-10-29): 어떤 모드도 못 거는 에이전트는 Chat 에서 막힌다(PR #285 5차 리뷰 — 이
    칸이 늘 열려 있어 그런 에이전트의 막힘이 풀렸다)."""
    if actionless or any((modes.get(mode) or {}).get("available") for mode in CHAT_MODES):
        return {"available": True, "enforcement": None, "note": None}
    return _off(_OWN_OFF)


def default_mode(modes: dict[str, dict[str, Any]], actionless: bool = False, *, yolo: bool = False, own_first: bool = False) -> str:
    """고르지 않은 대화가 서는 칸(owner 결정 2026-10-29) — 그 에이전트가 거는 가장 좁은 칸(`CHAT_MODES` 순서). 하나도 못 걸 때, 네 단이 모두 "제한할 것이 없다"
    (`n/a` — 파일도 명령도 못 다루고 노드 MCP 도 없다)면 자기 설정이다(승인할 행동이 없다). 그 밖(외부 명령처럼 행동은 하는데 Nabla 가 걸 장치가 없다)은 막힌 채의
    Approve everything 이다 — 사람이 다른 칸이나 자기 설정을 고를 때까지 보내지 않는다.

    `yolo` — 사람이 켠 스위치(`chat_yolo`). Full access 를 걸 수 있을 때만 그 칸이고, 상한(D195) 등으로 닫혀 있으면 위 규칙 그대로다(스위치가 상한을 넘지 않는다).
    `own_first` — Full 이 카탈로그의 승인 우회 플래그를 더해야 열리는 에이전트(외부 CLI). 걸 수 있는 칸이 Full 하나뿐이어도 자기 설정이 더 좁으므로 그 칸으로 선다 —
    사람이 고르지 않았는데 우회 플래그가 실리지 않게 한다. agy 는 해당 없다: 그 어댑터는 늘 승인 우회로 돌아 자기 설정이 Full 과 같으므로 Full 이라고 그대로 말한다."""
    if yolo and (modes.get("full") or {}).get("available"):
        return "full"
    for mode in CHAT_MODES:
        if (modes.get(mode) or {}).get("available"):
            return AGENT if mode == "full" and own_first and (modes.get(AGENT) or {}).get("available") else mode
    return AGENT if actionless else APPROVE


def for_agent(doc: dict[str, Any], entry: Optional[dict[str, Any]],
              rows: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """`{default, default_mode, yolo, warning, modes: {칸: {available, enforcement, note, resume?}}}` — 화면의 고르기 메뉴가 그대로 그린다. `rows` 는 모델 행(id → 행) —
    폴백 후보를 잴 때 쓴다. `default` 는 아무것도 싣지 않을 때 러너가 주는 단(자기 설정 칸의 설명), `default_mode` 는 고르지 않은 대화가 서는 칸이다. `yolo` 는 사람이 켠
    스위치(`chat_yolo`), `warning` 은 그 에이전트 전체에 걸린 경고 한 줄(`_WARNINGS` — 없으면 None)이다. `resume` 칸은 재개하면 그 칸을 못 지킬 때만 있다(`false`).
    `modes` 에는 자기 설정 칸(`agent` — `own_settings`)도 있다."""
    modes = {mode: judge(doc, entry, mode, rows) for mode in CHAT_MODES}
    actionless = _actionless(chat_node(doc), entry)
    modes[AGENT] = own_settings(modes, actionless)
    yolo = chat_yolo.enabled(doc.get("id"))
    cls = _adapter_class(entry) if isinstance(entry, dict) else None
    return {"default": default_level(doc), "default_mode": default_mode(modes, actionless, yolo=yolo, own_first=cls == "ExternalCLIAdapter"),
            "yolo": yolo, "warning": _WARNINGS.get(cls), "modes": modes}


def enforce(struct: dict[str, Any], level: str, *, ceiling: Optional[str], models: list[dict[str, Any]],
            resumed: bool = False, run_permission: Optional[str] = None) -> list[str]:
    """Chat 입력창이 고른 단(`strict_permission`)을 그 턴의 즉석 solo 노드에 건다 — 그 턴이 실행할 구조(`struct`, 로스터 턴은 평탄화가 끝난 것)와 실행이 쓸
    모델 목록으로 다시 잰다.

    화면의 판정은 로스터 응답의 캐시라 낡을 수 있다(로스터 · 카탈로그가 바뀌었다) — 그래서 턴 직전에 같은 함수(`judge_node`)로 다시 잰다(PR #285 리뷰).
    노드의 전송로(PTY 터미널은 플래그를 못 싣는다)와 재개(`resumed` — 요청이 앞 턴의 재개 열쇠를 실었다)도 러너와 같은 규칙으로 잰다(PR #285 2차 리뷰).
    주 모델이 그 단을 못 걸면 `Refused`(라우트가 400). 못 걸거나 주 모델보다 덜 거는 폴백 후보는 노드에서 뺀다(`_keeps`) — 러너가 쿼터 · 실패에서 그 후보로
    갈아타면 고른 제한이 실행 도중 약해진다. 폴백은 세션째 새로 열므로(`TeamRunner._switch_model`) 재개 없이 잰다. 돌려주는 값은 뺀 후보의 id(티어 후보는
    `tier:<이름>`)다. Approve everything 은 `run_permission`(러너에 넘어가는 run 권한)의 단에서 주 모델과 폴백 후보를 잰다(`_judge_approval`)."""
    node, by_id, entry = _turn(struct, models)
    primary = _judge(node, entry, level, ceiling, resumed=resumed, run_permission=run_permission)
    cell = primary[0]
    if not cell["available"]:
        raise Refused(cell["note"] or _UNKNOWN)
    return _filter_fallbacks(node, lambda fb: _keeps(node, fb, by_id, level, ceiling, primary, run_permission))


def _filter_fallbacks(node: dict[str, Any], keeps) -> list[str]:
    """그 턴의 노드에서 `keeps` 가 거짓인 폴백 후보를 뺀다 — 돌려주는 값은 뺀 후보의 id(티어 후보는 `tier:<이름>`)다."""
    kept: list[Any] = []
    dropped: list[str] = []
    for fb in _fallback_refs(node):
        if keeps(fb):
            kept.append(fb)
        else:
            dropped.append(str(fb.get("id") or f"tier:{fb.get('tier')}") if isinstance(fb, dict) else str(fb))
    if dropped:
        node["fallback_models"] = kept
    return dropped


def unattended_refusal(doc: dict[str, Any], rows: dict[str, dict[str, Any]]) -> Optional[str]:
    """이 에이전트에 Del 의 Routine(D538)을 맡길 수 없는 까닭 — 사람 없이 조사 모드로 도는 run 의 읽기 전용을 벤더 장치로 못 건다(화면의 글). 걸리거나
    제한할 행동이 없으면 None. 판정은 입력창의 Read-only 와 같은 함수(`judge_node`)이고 단은 러너가 그 노드에 줄 단이다(상한(D195)이 plan 이면 plan — 둘 다
    읽기 전용이다). 계획 · 저장의 검사이고, 실행 직전에는 `enforce_unattended` 가 평탄화가 끝난 노드로 다시 잰다. `rows` 는 모델 행(id → 행)이다."""
    node = chat_node(doc)
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    entry = rows.get(str(engine.get("model_id")))
    if _actionless(node, entry):
        return None
    ceiling = roster.permission_ceiling(doc)
    cell = judge_node(node, entry, permissions.granted(node, permissions.RESEARCH, ceiling=ceiling), ceiling)
    return None if cell["available"] else cell["note"] or _UNKNOWN


def enforce_unattended(struct: dict[str, Any], *, models: list[dict[str, Any]]) -> list[str]:
    """사람 없이 도는 조사 모드 run(Del 이 지은 Routine, D538)의 읽기 전용을 그 run 의 노드에 건다 — 입력창의 Read-only 와 같은 판정(`enforce`)이다.
    다른 것은 둘이다. 단은 러너가 그 노드에 줄 단이다(`permissions.granted`). 제한할 행동이 없는 에이전트는 막지 않는다 — 그때도 폴백 후보는 행동이 없거나
    그 단을 걸어야 남는다(쿼터에서 갈아탄 후보가 쓰기 · 명령을 묻지 않고 돌지 않게). 못 걸면 `Refused`, 돌려주는 값은 뺀 후보의 id 다."""
    node, by_id, entry = _turn(struct, models)
    return _hold_read_only(node, by_id, entry, turn_ceiling(struct))


def enforce_research_nodes(struct: dict[str, Any], *, models: list[dict[str, Any]]) -> list[str]:
    """재개 계보를 확인하지 못한 조사 모드 run(`unverified`)을 이을 때 노드마다 읽기 전용을 건다 — 사람 없이 돌았는지 모르므로 조사 모드가 약속한 읽기 전용을
    벤더 장치로 지키게 하되, Routine 의 한 노드 판정(`enforce_unattended`)은 걸지 않는다(보통의 다노드 조사 팀이 막히지 않게 — PR #311 Codex 4 · 6차
    리뷰). 모델을 부르지 않는 노드(사람 · 결정론 함수 — 러너의 `_run_node_body` 와 같은 가름)는 건너뛴다. 티어로 모델을 고르는 노드는 어느 모델이 돌지 미리
    모르므로 못 거는 것으로 친다(폴백 후보의 `_keeps` 와 같은 규칙). 풀(D138)이 있는 워커 템플릿도 같다 — 러너가 하위작업마다 풀 담당의 모델 · 폴백 · MCP 를
    갈아 입히므로(`TeamRunner._assign`) 템플릿의 판정은 실제로 돌 담당을 말하지 않는다(7차 리뷰). 담당마다 고정 사본(`repository_pool_overlays`)으로 다시 재지
    않는다 — 표지 없는 옛 기록에는 그 사본이 없을 수 있고, 여기서 러너의 입히기를 다시 지으면 두 벌이 되어 갈라진다. 못 거는 노드가 있으면 그 노드 id 를 단
    `Refused`, 못 거는 폴백 후보는 그 노드에서 뺀다."""
    from backend import functions
    from backend.executor.model_resolver import with_virtual_models

    by_id = {str(m["id"]): m for m in with_virtual_models(struct, models) if isinstance(m, dict) and m.get("id")}
    dropped: list[str] = []
    for node in [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]:
        if node.get("kind") == "human" or functions.is_function(node):
            continue
        ref = node.get("model") if isinstance(node.get("model"), dict) else {}
        doc = roster.get_agent(str(node["agent_ref"])) if node.get("agent_ref") else None
        try:
            if node.get("pool"):
                raise Refused(_BY_POOL)
            if not ref.get("id"):
                raise Refused(_BY_TIER)
            dropped += _hold_read_only(node, by_id, by_id.get(str(ref["id"])), roster.permission_ceiling(doc) if isinstance(doc, dict) else None)
        except Refused as exc:
            raise Refused(f"Node '{node.get('id')}': {exc}") from None
    return dropped


def _hold_read_only(node: dict[str, Any], by_id: dict[str, dict[str, Any]], entry: Optional[dict[str, Any]], ceiling: Optional[str]) -> list[str]:
    """노드 하나에 조사 모드의 읽기 전용을 건다 — 입력창의 Read-only 와 같은 판정이고, 단은 러너가 그 노드에 줄 단(`permissions.granted`)이다. 제한할
    행동이 없는 노드는 막지 않는다 — 그때도 폴백 후보는 행동이 없거나 그 단을 걸어야 남는다. 못 걸면 `Refused`, 돌려주는 값은 뺀 후보의 id 다."""
    level = permissions.granted(node, permissions.RESEARCH, ceiling=ceiling)
    if _actionless(node, entry):
        def keeps(fb: Any) -> bool:
            row = by_id.get(str(fb.get("id"))) if isinstance(fb, dict) and fb.get("id") else None
            return row is not None and (_actionless(node, row) or judge_node(node, row, level, ceiling)["available"])

        return _filter_fallbacks(node, keeps)
    primary = _judge(node, entry, level, ceiling)
    if not primary[0]["available"]:
        raise Refused(primary[0]["note"] or _UNKNOWN)
    return _filter_fallbacks(node, lambda fb: _keeps(node, fb, by_id, level, ceiling, primary))


def _turn(struct: dict[str, Any], models: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, dict[str, Any]], Optional[dict[str, Any]]]:
    """그 턴의 노드 하나 · 모델 행(id → 행, 가상 행 포함) · 주 모델의 행 — `enforce` · `enforce_own` 이 같이 쓴다."""
    from backend.executor.model_resolver import with_virtual_models

    nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    if len(nodes) != 1:
        raise Refused("A permission mode applies to a chat with one agent.")
    node = nodes[0]
    by_id = {str(m["id"]): m for m in with_virtual_models(struct, models) if isinstance(m, dict) and m.get("id")}
    ref = node.get("model") if isinstance(node.get("model"), dict) else {}
    return node, by_id, by_id.get(str(ref.get("id")))


def attachment_refusal(struct: dict[str, Any], paths: list[Any], models: list[dict[str, Any]], *, name: str) -> Optional[str]:
    """Chat 첨부를 그 턴의 상대가 읽을 수 있는가(D585) — 못 읽으면 까닭, 읽으면 None. 파일 도구나 노드 MCP 가 있는 상대는 지금처럼 작업 폴더로 받는다.
    행동이 없는 상대(API — `_actionless`)는 그 모델이 그림을 받으면(`inline_images.takes_images`) PNG · JPEG 그림만, 아니면 어떤 첨부도 받지 못한다.
    화면의 막힘(`sendBlock`)과 같은 규칙을 서버가 다시 잰다 — 화면의 판정은 로스터 응답의 캐시라 낡을 수 있다. 노드가 하나가 아닌 구조는 재지 않는다."""
    from backend import inline_images

    nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    if len(nodes) != 1:
        return None
    node, _by_id, entry = _turn(struct, models)
    if not _actionless(node, entry):
        return None
    if inline_images.takes_images(entry, node.get("model") if isinstance(node.get("model"), dict) else None):
        return inline_images.refusal(paths, name)
    return f"{name} can't open attached files. Remove them to send."


def enforce_own(struct: dict[str, Any], *, ceiling: Optional[str], models: list[dict[str, Any]]) -> None:
    """입력창의 자기 설정 칸(`strict_permission` 만 실은 턴)을 그 턴의 노드로 다시 잰다 — 그 에이전트가 다섯 칸 가운데 하나도 못 걸고 제한할 행동은 있으면
    `Refused`(라우트가 400). 화면은 로스터 판정의 같은 칸(`own_settings`)으로 이미 막지만 그 판정은 캐시라 낡을 수 있다(PR #285 5차 리뷰). 폴백은 재지 않는다 —
    이 칸은 어떤 제한도 약속하지 않는다."""
    node, _, entry = _turn(struct, models)
    cell = own_settings({mode: judge_node(node, entry, mode, ceiling) for mode in CHAT_MODES}, _actionless(node, entry))
    if not cell["available"]:
        raise Refused(cell["note"] or _OWN_OFF)


def turn_ceiling(struct: dict[str, Any]) -> Optional[str]:
    """그 턴의 노드가 가리키는 에이전트의 권한 상한(D195) — 로스터에 없으면 None(모델만 고른 턴 · 지운 에이전트)."""
    nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    ref = nodes[0].get("agent_ref") if len(nodes) == 1 else None
    doc = roster.get_agent(str(ref)) if ref else None
    return roster.permission_ceiling(doc) if isinstance(doc, dict) else None


#: 재개 계보(`resumed_from`)를 따라 올라가는 상한 — 고리 · 끝없는 사슬에서 멈춘다
_LINEAGE_MAX = 32


def recorded_mode(run: dict[str, Any], *, lookup: Optional[Callable[[str], Optional[dict[str, Any]]]] = None) -> Optional[str]:
    """run 기록이 재개 · 복구에서 다시 잴 칸 — `chat_permission` 그대로다. 그 칸이 없어도 Del 이 지은 Routine 의 회차(D538 — 사람 없이 도는 조사 모드)면
    `unattended` 로 읽는다. 표지를 남기기 전에 저장된 회차가 검사를 건너뛰지 않게 한다(PR #311 Codex 3차 리뷰).

    Routine 의 회차라는 근거는 실효 권한 research 와, 서버만 적는 기록 — 스케줄러의 `origin.automation_id` 나 그 회차를 이은 재개 계보(`resumed_from`)의
    앞 기록 — 다. 표지를 남기기 전의 머리가 재개한 기록은 웹 재개가 `origin` 을 잇지 않아 둘 다 없으므로 계보를 따라 올라간다(5차 리뷰). `source` 는 근거가
    아니다 — `POST /api/runs` 의 클라이언트가 정할 수 있다(4차 리뷰). Hermes 가져오기의 회차는 plan 으로 돌아 여기에 들지 않는다. `lookup` 은 run id →
    기록(기본 `storage.get_run`)이다."""
    mode = run.get("chat_permission")
    if mode is not None or permissions.of_run(run) != permissions.RESEARCH:
        return mode
    return {_ROUTINE: UNATTENDED, _UNKNOWN_LINEAGE: UNVERIFIED}.get(_lineage(run, lookup or storage.get_run))


#: 재개 계보 판정의 셋 — Routine 의 근거를 찾았다 · 끝까지 읽혔고 근거가 없다(보통 run) · 끝까지 확인하지 못했다
_ROUTINE, _PLAIN, _UNKNOWN_LINEAGE = "routine", "plain", "unknown"


def _lineage(run: dict[str, Any], lookup: Callable[[str], Optional[dict[str, Any]]]) -> str:
    """그 기록과 재개 계보의 앞 기록에서 Routine 의 근거(스케줄러가 적은 `origin.automation_id` 나 표지)를 찾는다. 계보를 끝까지 확인하지 못하면 — 앞 기록이
    없거나 · 못 읽거나 · `resumed_from` 이 잘못된 꼴이거나 · 고리이거나 · 상한(32단)을 넘거나 · 앞 기록이 `unverified` 를 달았으면 — 보통 run 으로 열지 않고
    `_UNKNOWN_LINEAGE` 다(PR #311 Codex 6차 리뷰 — 앞 기록 하나를 지우거나 고치면 재검사가 빠졌다). Chat 의 칸을 단 앞 기록은 확인된 보통 run 이다."""
    node: Any = run
    seen: set[str] = set()
    for hops in range(_LINEAGE_MAX + 1):
        if not isinstance(node, dict):
            return _UNKNOWN_LINEAGE
        mark = node.get("chat_permission")
        if mark is not None:
            return _ROUTINE if mark == UNATTENDED else _UNKNOWN_LINEAGE if mark == UNVERIFIED else _PLAIN
        origin = node.get("origin") if isinstance(node.get("origin"), dict) else {}
        if isinstance(origin.get("automation_id"), str) and origin["automation_id"]:
            return _ROUTINE
        parent = node.get("resumed_from")
        if parent is None:
            return _PLAIN
        if not isinstance(parent, str) or not parent or parent in seen or hops == _LINEAGE_MAX:
            return _UNKNOWN_LINEAGE
        seen.add(parent)
        try:
            node = lookup(parent)
        except Exception:  # noqa: BLE001 — 앞 기록을 못 읽으면 계보를 확인하지 못했다
            return _UNKNOWN_LINEAGE
    return _UNKNOWN_LINEAGE


def carried(run: dict[str, Any]) -> dict[str, Any]:
    """재개 · 복구가 새 기록으로 잇는 Chat 의 칸(PR #285 5 · 6차 리뷰) — Approve everything(`approval_mode: "all"`), 입력창이 고른 칸(`chat_permission`),
    대화 id(`chat_session_id`), `/` 명령 턴(`cli_command: true`, D533), 앞 대화의 글자 수(`replay_chars`, D535), 기억 주인(`memory_owner`, D580). 웹 재개(`runs_api.resume_run`) · CLI 재개
    (`cli._execute`) · 강제 종료 복구(`run_recovery`)가 같은 함수로 잇는다 — 한 길이라도 빠뜨리면 그 길을 거친 run 을 다시 재개할 때 재검사와 승인 좁힘이 사라지고,
    명령 턴은 패스스루의 환경 꼬리가 명령의 인자로 붙는다. 고른 칸은 모르는 값도 그대로 잇는다(다음 재개의 `recheck` 가 거절한다 — 버리면 재검사가 통째로 빠진다).
    대화 id 는 세션 id 꼴일 때만 잇는다(감사의 대화 칸이 빌 뿐 넓어지지 않는다). 명령 턴은 기록이 `true` 일 때만 잇는다. 앞 대화의 글자 수는 재개한 run 의 질문이
    그대로라 argv 어댑터가 같은 범위만 줄이게 잇는다(러너가 질문과 다시 맞춰 본다, `TeamRunner._replay_text`)."""
    from backend import sessions

    out: dict[str, Any] = {}
    if run.get("approval_mode") == "all":
        out["approval_mode"] = "all"
    if run.get("cli_command") is True:
        out["cli_command"] = True
    mode = recorded_mode(run)
    if isinstance(mode, str) and mode:
        out["chat_permission"] = mode
    chat = run.get("chat_session_id")
    if isinstance(chat, str) and sessions.valid_sid(chat):
        out["chat_session_id"] = chat
    replay = run.get("replay_chars")
    if isinstance(replay, int) and not isinstance(replay, bool) and replay > 0:
        out["replay_chars"] = replay
    # 기억 주인(D580) — 잇지 않으면 다른 사람의 run 을 재개한 턴이 로컬 주인의 개인 기억을 읽고 쓴다. 꼴이 틀린 값도 그대로 잇는다 — 버리면 로컬 주인으로
    # 넓어지므로 시작(`RunManager._start` 의 `check_owner_id`)이 거절하게 둔다
    owner = run.get("memory_owner")
    if owner is not None and owner != "":
        out["memory_owner"] = owner
    return out


def recheck(run: dict[str, Any], struct: dict[str, Any], models: list[dict[str, Any]]) -> list[str]:
    """재개 직전의 집행(PR #285 5차 리뷰) — 입력창이 고른 칸으로 시작한 run(run.json 의 `chat_permission`)을 이을 때, 시작 때와 같은 판정을 지금의 어댑터 ·
    카탈로그 · 상한으로 다시 한다. 그 사이 어댑터나 엔트리의 강제 수준이 바뀌었으면 시작에서라면 거절됐을 조합이 재개에서 돌기 때문이다. 못 걸면 `Refused`,
    못 거는 폴백 후보는 `struct` 의 노드에서 뺀다(돌려주는 값). 재개는 앞 run 의 벤더 세션을 잇지 않으므로(`TeamRunner._init_resume`) 재개 없이 잰다.
    그 칸이 없는 run(옛 run · 입력창이 아닌 시작)은 종전 그대로다(불변식 5 — `.get` 폴백).

    단과 Approve everything 을 함께 실은 기록은 어댑터와 무관하게 잇지 않는다(`COMBINED`) — 칸이 단이거나(8차 리뷰), 칸이 approve 여도 저장된 실효 권한
    (`permissions.of_run` — 재개가 새 run 에 넘기는 값)이 권한을 싣지 않은 요청의 단이 아니다(10차 리뷰 — 옛 `plan` 칸 · `plan_mode` 기록). 턴 라우트가 그
    조합을 400 으로 받지 않으므로 그런 기록은 그 규칙 전에 생긴 것이다. 칸은 `recorded_mode` 로 읽는다(표지 없는 Routine 회차도 `unattended`)."""
    mode = recorded_mode(run)
    approve = run.get("approval_mode") == "all"
    if mode is None and not approve:
        return []
    if mode is not None and mode not in MODE_VALUES:
        raise Refused(_UNKNOWN)
    approves = approve or mode == APPROVE
    if approves and (mode in CHAT_LEVELS or permissions.of_run(run) != permissions.from_request(None)):
        # 단과 Approve everything 을 함께 실은 기록 — 그 단에서 모든 행동을 묻는 실행체(Claude 등)라도 잇지 않는다. 규칙은 한 칸이다(PR #285 8 · 10차 리뷰)
        raise Refused(COMBINED)
    ceiling = turn_ceiling(struct)
    dropped: list[str] = []
    # 승인 모드와 칸은 따로 잰다(PR #285 7차 리뷰) — 칸만 다시 재면 승인 쪽이 빠진다
    if approves:
        # 재개가 새 run 에 넘기는 권한(`permissions.of_run` — 저장된 실효 권한)의 단에서 잰다(PR #285 9차 리뷰 — 옛 `plan` 칸으로 시작한 run 은 plan 으로 돈다)
        dropped += enforce(struct, APPROVE, ceiling=ceiling, models=models, run_permission=permissions.of_run(run))
    if mode in CHAT_LEVELS:
        dropped += enforce(struct, mode, ceiling=ceiling, models=models)
    elif mode == AGENT:
        enforce_own(struct, ceiling=ceiling, models=models)
    elif mode == UNATTENDED:
        # Routine 의 회차 — 그 사이 모델이 always-proceed 로 바뀌었으면 스케줄러라면 건너뛸 run 이 재개에서 돈다(PR #311 Codex 2차 리뷰)
        dropped += enforce_unattended(struct, models=models)
    elif mode == UNVERIFIED:
        # 재개 계보를 확인하지 못한 조사 모드 run — Routine 인지 모르므로 노드마다 읽기 전용을 건다(6차 리뷰)
        dropped += enforce_research_nodes(struct, models=models)
    return dropped


def entry_for(doc: dict[str, Any], rows: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    """이 에이전트가 도는 모델 행 — `engine.model_id`, 없으면 에이전트 id 의 행, 그것도 없으면 launch 선언만으로 들인 에이전트의 가상 행(D153).
    러너의 해석(`roster.node_overlay` 의 `model.id` → `model_resolver.with_virtual_models`)과 같은 순서다."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    mid = engine.get("model_id") or doc.get("id")
    return rows.get(str(mid)) or roster.virtual_model_entry(doc)


def attach_one(item: dict[str, Any], rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """로스터 응답 행 하나에 `chat_permissions` 파생 칸을 얹은 사본 — 저장본에는 없다(`roster.DERIVED_KEYS`). `rows` 는 부르는 쪽이 한 번 읽은 모델 행
    (id → 행)이다. 계산이 실패하면 칸 없이 그대로 돌려준다 — 로스터 조회를 막지 않고, 화면은 칸이 없는 에이전트의 모드 고르기를 막는다."""
    try:
        return {**item, "chat_permissions": for_agent(item, entry_for(item, rows), rows)}
    except Exception:  # noqa: BLE001 — 판정 실패가 로스터 조회를 막으면 안 된다
        return item


def attach(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`attach_one` 을 여럿에 — 모델 행을 직접 한 번 읽는다(가용성 계산 · `.env` 가 없는 읽기, `storage.read_model_rows`). 로스터 라우트는 자격 칸과
    같은 행을 쓰려고 `agent_profiles.attach_roster_eligibility` 를 지난다."""
    if not items:
        return items
    try:
        rows = {str(m["id"]): m for m in storage.read_model_rows() if m.get("id")}
    except Exception:  # noqa: BLE001 — 목록을 못 읽으면 칸 없이 간다
        return items
    return [attach_one(item, rows) if isinstance(item, dict) and item.get("id") else item for item in items]
