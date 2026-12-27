"""채팅 TUI 의 순수한 부분 — 대상(엔진이 돌리는 에이전트 · 워크플로), 명령 목록, 엔진 스레드의 본문 · 읽기, Del 의 계획 카드 글, 옛 대화, 이벤트 한 줄, 기억.

화면(textual)과 떨어져 있어 그대로 잴 수 있다. 에이전트 대화는 채팅 엔진 스레드다(D651 3단계): TUI 는 Nabla 의 주인 라우트(`/api/engine/threads*`,
`backend/engine_threads_api.py`)를 부르고, 같은 대화가 웹 Chat 사이드바에도 선다. 상대 목록은 엔진이 돌릴 수 있는 에이전트다(`GET /api/engine/targets` - 기본
Claude Code · Codex 와 그 계정, Use in chat 이 켜진 특화 에이전트, Del). 워크플로(`/workflows`)는 엔진 없이 Nabla 의 팀 run 이다. 옛 대화(`runs/chat/sessions`)는
읽기만 한다(`old_chat`, 설계 §8 결정 7).

기본 에이전트(Claude Code · Codex 의 계정)의 모델 · 강도 고르기는 카탈로그(`GET /api/registry/models`)를 읽는다 - 카탈로그 서브모델이 엔진의 모델 슬러그다(계약 6a).
고르지 않은 칸의 해석(`resolved_default`)은 서버 `default_model.resolve` · 웹 `lib/chatModel.js` 의 `resolvedDefault` 와 같은 규칙이다(교차 시험으로 묶여 있다) -
고르지 않은 대화도 Nabla 의 다른 화면이 그 에이전트의 기본이라고 말하는 모델로 연다. 특화 에이전트와 Del 은 엔진이 모델 · 강도를 묶는다(D650 · D652).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

AGENT, WORKFLOW = "agent", "workflow"
PLATFORM_IDS = ("del",)                    # 설계 어시스턴트는 Del 하나다(D136)
LEGACY_TARGETS = {"nabla": "del"}           # config/cli.json · 옛 대화가 기억한 옛 대상

#: 엔진 대상의 종류(`GET /api/engine/targets` 의 `kind`) - 설계 어시스턴트 · 특화 에이전트 · 팀(리더의 줄)는 엔진이 모델 · 강도를 묶고, 기본 에이전트는 TUI 가 고른다
ASSISTANT, SPECIALIZED, TEAM, BASIC = "assistant", "specialized", "team", "basic"
#: 엔진 드라이버의 보이는 이름(대상 줄의 설명)
DRIVER_NAMES = {"claudeAgent": "Claude Code", "codex": "Codex", "localModel": "Local model"}


# ── 명령 ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Command:
    name: str
    help: str
    aliases: tuple[str, ...] = ()
    args: str = ""


COMMANDS: tuple[Command, ...] = (
    Command("workflows", "run a team from Agent Teams — every prompt runs it", ("w", "teams", "squads")),     # `squads`: 단계 전환 중에 지원하는 옛 별칭
    Command("agents", "talk to one agent in the chat engine (Del, a chat agent, Claude Code or Codex)", ("a",)),
    Command("new", "start a new conversation with the same agent", ("n",)),
    Command("sessions", "open one of your terminal conversations, or read an older chat", ("resume", "s")),
    Command("model", "pick the model a new conversation starts with", (), "[name]"),
    Command("effort", "pick the reasoning effort a new conversation starts with", (), "[level]"),
    Command("permission", "pick what the agent may do in a new conversation", ("perm",), "[level]"),
    Command("folder", "set the working folder (a git repo) for chats and runs", ("cd",), "[path]"),
    Command("attach", "attach a file — use the Chat tab for now", (), "<path>"),
    Command("runs", "recent runs — open one to see its summary"),
    Command("approve", "approve the waiting request, gate or plan", ("y",), "[note]"),
    Command("reject", "decline the waiting request, gate or plan", (), "[note]"),
    Command("stop", "stop the running turn"),
    Command("copy", "copy the last answer to the clipboard"),
    Command("web", "open the web app"),
    Command("status", "server, chat engine, agent, folder and conversation"),
    Command("clear", "clear the screen (the conversation is kept)"),
    Command("help", "commands and keys", ("?",)),
    Command("exit", "quit", ("quit", "q")),
)
_BY_NAME: dict[str, Command] = {}
for _c in COMMANDS:
    _BY_NAME[_c.name] = _c
    for _a in _c.aliases:
        _BY_NAME[_a] = _c


def parse_command(text: str) -> Optional[tuple[str, str]]:
    """`/name arg…` → (정식 이름, 인자). 명령이 아니거나 모르는 이름이면 None."""
    s = (text or "").strip()
    if not s.startswith("/") or s.startswith("//"):
        return None
    head, _, arg = s[1:].partition(" ")
    cmd = _BY_NAME.get(head.lower())
    return (cmd.name, arg.strip()) if cmd else None


def match_commands(prefix: str) -> list[Command]:
    """입력 머리(`/wo`) → 맞는 명령들. 이름이 앞에서 맞는 것을 먼저, 그다음 별칭·도움말에 든 것."""
    p = (prefix or "").lstrip("/").strip().lower()
    if " " in p:
        return []
    head = [c for c in COMMANDS if c.name.startswith(p) or any(a.startswith(p) for a in c.aliases)]
    if head or len(p) < 2:
        return head
    # 이름이 안 맞으면 도움말의 낱말 머리로(`/team` → workflows) — 한 글자로는 거의 전부가 걸려서 두 글자부터
    return [c for c in COMMANDS if any(w.startswith(p) for w in c.help.lower().replace("—", " ").split())]


# ── 대상 ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Target:
    """대화 상대 — 엔진이 돌리는 에이전트 하나(설계 어시스턴트 포함) 또는 워크플로(Team 의 팀).

    에이전트의 `role` 은 엔진 대상의 종류(assistant · specialized · basic)이고, `bound_model` · `bound_effort` · `ceiling` 은 엔진이 그 대상에 거는 것
    (`GET /api/engine/targets` 의 줄)이다. 로스터의 칸(`engine_*` · `harness_*` · `model_source`)은 기본 에이전트의 /model · /effort 가 카탈로그를 읽는 열쇠다."""
    kind: str
    id: str
    name: str
    platform: bool = False                 # 설계 어시스턴트(Del)
    detail: str = ""                       # 에이전트는 드라이버 · 모델, 워크플로는 노드 수
    available: Optional[bool] = None       # None = 아직 모름 · False 는 `reason` 이 까닭이다
    reason: str = ""
    engine_model: Optional[str] = None     # 로스터의 engine.model_id — /model·/effort 의 목록 열쇠
    workspace_policy: Optional[str] = None  # 팀 policy.workspace — required 면 /folder 가 먼저다
    nodes: int = 0
    engine_submodel: Optional[str] = None  # 로스터의 engine.submodel — 서브모델을 안 고르면 이것이 돈다
    engine_submodels: tuple[str, ...] = ()  # 로스터가 적은 서브모델 목록(있으면 /model 은 이것만 보인다)
    harness_mode: Optional[str] = None     # 로스터 파생 칸 effective_harness_mode — 강도 목록의 기준을 정한다
    harness_effort: Optional[str] = None   # 로스터 manifest 의 harness.effort — 강도를 안 고르면 이것이 실린다
    model_source: Optional[str] = None     # 로스터 engine.model_source — "cli" 면 카탈로그 기본을 싣지 않는다(CLI 자기 설정)
    enabled: bool = True
    role: str = ""                         # 엔진 대상의 종류 - assistant · specialized · basic(로스터만 읽은 대상은 빈 글)
    bound_model: Optional[str] = None      # 엔진이 그 대상에 거는 모델(특화 에이전트 · Del 은 묶인 모델, 기본 에이전트는 엔진의 기본)
    bound_label: Optional[str] = None      # 그 모델의 사람이 읽는 이름(이 PC 의 모델 · Del). 없으면 id 를 보인다
    bound_effort: Optional[str] = None
    ceiling: Optional[str] = None          # 엔진 런타임 모드의 상한(`runtimeModeCeiling`)

    @property
    def model_key(self) -> Optional[str]:
        """카탈로그(`/api/registry/models`) 열쇠 — engine.model_id, 없으면 에이전트 id(서버와 웹이 같은 순서로 찾는다)."""
        return self.engine_model or (self.id if self.kind == AGENT and not self.platform else None)

    @property
    def locked(self) -> bool:
        """엔진이 모델 · 강도를 묶는 대상인가 - 특화 에이전트와 Del(계약 6a: 묶인 강도 밖은 400 `effort_not_allowed`)."""
        return self.kind == AGENT and self.role in (ASSISTANT, SPECIALIZED, TEAM)

    @property
    def glyph(self) -> str:
        return "∇" if self.kind == AGENT else "⧉"

    def shown_model(self, model: Optional[str]) -> str:
        """화면에 쓰는 모델 이름 - 묶인 모델은 그 이름표로, 다른 모델은 id 그대로 보인다(Nabla Labs 의 id 는 사람이 읽을 수 없다)."""
        return (self.bound_label if self.bound_label and model == self.bound_model else model) or ""

    def key(self) -> dict[str, str]:
        return {"kind": self.kind, "id": self.id}


def agents_from(platform_list: Any, roster: Any, *, include_disabled: bool = False) -> list[Target]:
    """설계 어시스턴트(`platform_list`) 먼저, 그다음 로스터(같은 id 는 한 번) → 대상. 엔진 대상(`targets_from`)이 기본 에이전트의 로스터 칸을 여기서 읽는다 -
    TUI 는 Del 을 엔진 대상에서 받으므로 `platform_list` 를 비워 부른다(로스터를 읽는 다른 시험이 같은 꼴로 부른다)."""
    out: list[Target] = []
    seen: set[str] = set()
    for a in platform_list if isinstance(platform_list, list) else []:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        aid = str(a["id"])
        seen.add(aid)
        out.append(Target(AGENT, aid, str(a.get("name") or aid), platform=True,
                          detail=str(a.get("specialty") or "design assistant"), role=ASSISTANT))
    for a in roster if isinstance(roster, list) else []:
        if not include_disabled and isinstance(a, dict) and a.get("enabled") is False:
            continue
        if not isinstance(a, dict) or not a.get("id") or str(a["id"]) in seen:
            continue
        aid = str(a["id"])
        seen.add(aid)
        engine = a.get("engine") if isinstance(a.get("engine"), dict) else {}
        runtime = str(a.get("runtime") or "")
        detail = " · ".join(x for x in (runtime, str(engine.get("model_id") or "")) if x)
        subs = engine.get("submodels") if isinstance(engine.get("submodels"), list) else []
        harness = a.get("harness") if isinstance(a.get("harness"), dict) else {}
        out.append(Target(AGENT, aid, str(a.get("name") or aid), detail=detail,
                          engine_model=_text(engine.get("model_id")), engine_submodel=_text(engine.get("submodel")),
                          engine_submodels=tuple(s for s in subs if isinstance(s, str) and s),
                          harness_mode=_harness_mode(a), harness_effort=_text(harness.get("effort")),
                          model_source=_text(engine.get("model_source")), enabled=a.get("enabled") is not False))
    return out


def targets_from(rows: Any, roster: Any) -> list[Target]:
    """`GET /api/engine/targets` 의 줄 → 대상(서버의 순서 그대로 - Del · 특화 에이전트 · 기본 에이전트). 엔진에서 돌 수 없는 줄은 까닭과 함께 남긴다
    (`available` 거짓 - /agents 가 고를 수 없게 보인다). 기본 에이전트는 로스터의 칸(카탈로그 열쇠 · 서브모델 목록 · 하네스)을 얹는다."""
    by_id = {t.id: t for t in agents_from([], roster, include_disabled=True)}
    out: list[Target] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            continue
        kind = TEAM if row.get("kind") == "squad" else row.get("kind")
        role = kind if kind in (ASSISTANT, SPECIALIZED, TEAM, BASIC) else BASIC
        refusal = row.get("refusal") if isinstance(row.get("refusal"), dict) else None
        model, label, effort = _text(row.get("model")), _text(row.get("modelLabel")), _text(row.get("effort"))
        driver = DRIVER_NAMES.get(str(row.get("driver") or ""), str(row.get("driver") or ""))
        detail = "design assistant" if role == ASSISTANT else " · ".join(x for x in ("team" if role == TEAM else "", driver, label or model or "") if x)
        fields = {"platform": role == ASSISTANT, "detail": detail, "role": role, "bound_model": model, "bound_label": label, "bound_effort": effort,
                  "ceiling": _text(row.get("runtimeModeCeiling")),
                  "available": row.get("available") is not False and refusal is None,
                  "reason": str((refusal or {}).get("message") or "") if refusal else ""}
        base = by_id.get(str(row.get("rosterAgent") or "")) if role == BASIC else None
        name = str(row.get("name") or row["id"])
        if base is not None:
            out.append(replace(base, id=row["id"], name=name, **fields))
        else:
            out.append(Target(AGENT, row["id"], name, **fields))
    return out


def _harness_mode(agent: dict[str, Any]) -> str:
    """이 에이전트가 도는 하네스 모드 — 로스터 응답의 파생 칸(effective_harness_mode). 그 칸이 없는 응답이면 서버
    `roster.default_harness_mode` 와 같은 규칙으로 읽는다(manifest 값, 없으면 이 기계에서 스캔해 들인 것만 상속)."""
    for mode in (agent.get("effective_harness_mode"), agent.get("harness_mode")):
        if mode in ("isolated", "inherit"):
            return str(mode)
    return "inherit" if (agent.get("provenance") or {}).get("source") == "harness-catalog" else "isolated"


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def build_home_teams(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build 홈과 같은 팀 목록 — 숨김 그룹을 뺀다(BuildHome.jsx 의 필터, 웹 `groups.js` 의 `isHiddenGroup`). 출하 팀이 없어 그 밖의 줄은
    전부 사용자 팀이다. 숨김 그룹은 사본을 두지 않고 코어 정본 `storage._INTERNAL_GROUPS` 를 읽는다 — `storage` 는 무거워 함수 안에서 부른다."""
    from backend import storage

    return [r for r in rows or [] if (r.get("meta") or {}).get("group") not in storage._INTERNAL_GROUPS]


def node_count(row: dict[str, Any]) -> int:
    nodes = ((row.get("graph") or {}).get("nodes")) or []
    return len(nodes) if isinstance(nodes, list) else 0


def workflows_from(structures: Any) -> list[Target]:
    """Team 홈과 같은 팀 목록(숨김 그룹 제외) → 대상."""
    out: list[Target] = []
    for row in build_home_teams(structures if isinstance(structures, list) else []):
        meta = row.get("meta") or {}
        sid = meta.get("id")
        if not isinstance(sid, str) or not sid:
            continue
        policy = row.get("policy") if isinstance(row.get("policy"), dict) else {}
        n = node_count(row)
        out.append(Target(WORKFLOW, sid, str(meta.get("name") or sid), detail=f"{n} nodes", nodes=n,
                          workspace_policy=str(policy.get("workspace")) if policy.get("workspace") else None))
    return out


def model_label(model: Optional[dict[str, Any]], effort: Optional[str] = None) -> str:
    if not isinstance(model, dict):
        return ""
    base = str(model.get("submodel") or model.get("id") or "")
    return f"{base} · {effort}" if base and effort else base


# ── 모델·강도 고르기(/model · /effort - 기본 에이전트) ──────────────────────────
# 무엇을 고를 수 있는지는 카탈로그가 정한다 — 그 에이전트의 카탈로그 한 행(`GET /api/registry/models`, 가용성·강도를 얹은 목록)이다. 여기는 그 답을 읽어 고를 것을
# 보이고, 친 이름을 맞춘다. 새 서버가 얹는 키(default_effort · effort_aliases · effort_vendor_default)가 없는 옛 서버의 답도 그대로 읽는다.
CLEAR_WORDS = frozenset({"default", "auto", "own"})   # 고른 것을 지우는 말 — 정확히 맞는 이름을 먼저 본 뒤에 본다


@dataclass(frozen=True)
class ModelInfo:
    """카탈로그 한 행에서 /model·/effort 가 읽는 것."""
    id: str
    submodels: tuple[str, ...] = ()
    efforts: tuple[str, ...] = ()
    submodel_efforts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    running_default: str = ""       # 서브모델을 안 적은 노드가 실제로 쓰는 모델(api 는 api.model, 그 밖은 cli_model)
    aliases: dict[str, str] = field(default_factory=dict)   # 벤더가 다른 값으로 받는 이름(DeepSeek medium → high)
    vendor_default: str = ""        # 강도를 안 보내면 벤더가 쓰는 값
    labels: dict[str, str] = field(default_factory=dict)
    retired: tuple[str, ...] = ()   # 은퇴한 서브모델(카탈로그 retiring 의 음수)
    # 강도 축의 동적 워크플로 이름(claude ultracode 등) — Nabla 실행기의 실행 방식이라 엔진 대화에는 고르지 않는다. 벤더의 추론 단계 그대로인 이름
    # (`native` — Codex 의 ultra)은 여기 오지 않는다: 엔진도 받는 단계다
    dynamic_effort: str = ""
    default_submodel: str = ""      # 카탈로그 기본(상속 에이전트가 안 고르면 서버의 평탄화가 싣는다) — 이름 속 강도는 쪼갠 꼴
    default_effort: str = ""        # 그 기본 서브모델과 짝인 강도
    billing: tuple[str, ...] = ()   # 과금 표시(billing_notes)가 붙은 서브모델
    interface: str = "cli"

    def label(self, slug: str) -> str:
        """서브모델 표시명 — 웹 `submodelLabel` 과 같다(라벨이 대소문자만 다르면 slug 그대로)."""
        lab = self.labels.get(slug)
        return lab if isinstance(lab, str) and lab.lower() != slug.lower() else slug


def _names(value: Any) -> tuple[str, ...]:
    return tuple(x for x in value if isinstance(x, str) and x) if isinstance(value, list) else ()


def model_info(entry: Any) -> Optional[ModelInfo]:
    """카탈로그 행 → ModelInfo. 모양이 틀리면 None."""
    if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
        return None
    per = entry.get("submodel_efforts") if isinstance(entry.get("submodel_efforts"), dict) else {}
    api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    running = api.get("model") if entry.get("interface") == "api" else entry.get("cli_model")
    aliases = entry.get("effort_aliases") if isinstance(entry.get("effort_aliases"), dict) else {}
    labels = entry.get("submodel_labels") if isinstance(entry.get("submodel_labels"), dict) else {}
    retiring = entry.get("retiring") if isinstance(entry.get("retiring"), dict) else {}
    dw = entry.get("dynamic_workflow") if isinstance(entry.get("dynamic_workflow"), dict) else {}
    dsub, deff = _catalog_default(entry)
    notes = entry.get("billing_notes") if isinstance(entry.get("billing_notes"), dict) else {}
    return ModelInfo(
        id=entry["id"], submodels=_names(entry.get("submodels")), efforts=_names(entry.get("efforts")),
        submodel_efforts={k: _names(v) for k, v in per.items() if isinstance(k, str) and isinstance(v, list)},
        running_default=running if isinstance(running, str) else "",
        aliases={k: v for k, v in aliases.items() if isinstance(k, str) and isinstance(v, str)},
        vendor_default=_text(entry.get("effort_vendor_default")) or "",
        labels={k: v for k, v in labels.items() if isinstance(k, str) and isinstance(v, str)},
        retired=tuple(k for k, v in retiring.items() if isinstance(v, (int, float)) and v < 0),
        dynamic_effort=(str(dw.get("effort")) if isinstance(dw.get("effort"), str) and dw.get("axis") != "toggle"
                        and not dw.get("native") else ""),
        default_submodel=dsub, default_effort=deff,
        billing=tuple(k for k, v in notes.items() if isinstance(k, str) and isinstance(v, str) and v.strip()),
        interface="api" if entry.get("interface") == "api" else "cli")


_EFFORT_SUFFIX = re.compile(r"^(?P<base>.+?)\s*\((?P<eff>XHigh|High|Medium|Low)\)$", re.IGNORECASE)


def _split_effort_suffix(name: str) -> tuple[str, str]:
    """`Gemini 3.6 Flash (High)` → (`Gemini 3.6 Flash`, `high`) — 서버 `single.split_effort_suffix` · 웹 `splitEffortSuffix` 와 같다."""
    m = _EFFORT_SUFFIX.match(name.strip())
    return (m.group("base").strip(), m.group("eff").lower()) if m else (name.strip(), "")


def _catalog_default(entry: dict[str, Any]) -> tuple[str, str]:
    """카탈로그 기본 (서브모델, 강도) — 서버 `default_model.catalog_default` 와 같다."""
    sub = entry.get("default_submodel")
    if not isinstance(sub, str) or not sub.strip():
        return "", ""
    base, named = _split_effort_suffix(sub)
    eff = entry.get("default_effort")
    return base, (eff.strip() if isinstance(eff, str) and eff.strip() else named)


def submodel_choices(info: Optional[ModelInfo], listed: tuple[str, ...] = ()) -> list[str]:
    """/model 의 후보 — 로스터가 목록을 적었으면(engine.submodels) 그것, 아니면 카탈로그 목록(웹과 같다).
    `agent-default` 하나뿐인 목록은 "에이전트가 스스로 고른다" 는 표지라 후보가 없다. 은퇴한 모델은 뺀다."""
    subs = list(listed) or (list(info.submodels) if info is not None else [])
    if subs == ["agent-default"]:
        return []
    retired = set(info.retired) if info is not None else set()
    return [s for s in dict.fromkeys(subs) if s not in retired]


def effort_basis(info: Optional[ModelInfo], submodel: Optional[str], *, engine_submodel: Optional[str] = None,
                 harness_mode: Optional[str] = None) -> str:
    """강도 목록을 읽을 서브모델 — 서버(`backend/single.py` 의 effort_basis)·웹(`lib/chatModel.js`)과 같은 규칙 하나다.

    고른 서브모델, 없으면 에이전트의 engine.submodel, 없으면 **격리 모드에서만** 카탈로그가 실제로 돌리는 기본(api 는
    api.model, 그 밖은 cli_model). 상속 모드는 서브모델을 안 적으면 `--model` 없이 벤더 자기 설정으로 돌기 때문에 기본을
    짐작하지 않는다(빈 값 = 행 전체의 목록). 목록의 첫 서브모델로 떨어지지 않는다 — 기본 모델이 첫 항목과 다른 벤더가 있다.
    """
    if submodel:
        return submodel
    if engine_submodel:
        return engine_submodel
    if harness_mode == "isolated" and info is not None:
        return info.running_default
    return ""


def allowed_efforts(info: Optional[ModelInfo], basis: str) -> list[str]:
    """그 서브모델이 받는 강도 — `submodel_efforts` 에 열쇠가 있으면 빈 목록이라도 그것, 없으면 행의 `efforts`."""
    if info is None:
        return []
    if basis and basis in info.submodel_efforts:
        return list(info.submodel_efforts[basis])
    return list(info.efforts)


def engine_efforts(info: Optional[ModelInfo], basis: str) -> list[str]:
    """엔진 대화에서 고를 수 있는 강도 — 그 서브모델의 강도 가운데 동적 워크플로 이름(claude 의 ultracode 등)을 뺀 것. 그것은 Nabla 실행기의 실행 방식이지
    모델의 추론 단계가 아니라 엔진은 400 `effort_not_allowed` 로 거절한다(계약 6a)."""
    levels = allowed_efforts(info, basis)
    dynamic = info.dynamic_effort if info is not None else ""
    return [e for e in levels if not dynamic or e != dynamic]


def visible_efforts(levels: list[str], aliases: dict[str, str], current: Optional[str] = None) -> list[str]:
    """고르는 목록 — 다른 값으로 도는 별칭(DeepSeek medium·xhigh → high)은 숨긴다. 지금 고른 값이 별칭이면 그것만 남긴다."""
    return [e for e in levels if e not in aliases or e == current]


def resolved_default(info: Optional[ModelInfo], target: Target, submodel: Optional[str] = None,
                     effort: Optional[str] = None) -> dict[str, Any]:
    """고르지 않은 칸이 실제로 무엇으로 도는가 — 서버 `default_model.resolve` · 웹 `resolvedDefault` 의 사본(교차 시험으로 묶여 있다).

    고른 값 > 로스터(engine.submodel · harness.effort) > 상속이고 표지(model_source "cli")가 없으면 카탈로그 기본 > 격리면 카탈로그가
    돌리는 모델 > 없음. 강도 기본은 도는 서브모델이 카탈로그 기본과 같을 때만. TUI 는 이 값을 새 엔진 대화의 모델 · 강도로 싣는다(`thread_body`).
    반환 `{submodel, model_from, effort, effort_from}`(모르면 빈 글, 출처 none)."""
    isolated = target.harness_mode != "inherit"
    dsub, deff = ("", "") if (info is None or isolated or target.model_source == "cli") else (info.default_submodel, info.default_effort)
    if submodel:
        sub, model_from = submodel, "picked"
    elif target.engine_submodel:
        sub, model_from = target.engine_submodel, "agent"
    elif isolated:
        sub = _split_effort_suffix(info.running_default)[0] if info is not None and info.running_default else ""
        model_from = "running" if sub else "none"
    elif dsub:
        sub, model_from = dsub, "catalog"
    else:
        sub, model_from = "", "none"
    if effort:
        eff, effort_from = effort, "picked"
    elif target.harness_effort:
        eff, effort_from = target.harness_effort, "agent"
    elif deff and sub == dsub:
        eff, effort_from = deff, "catalog"
    else:
        eff, effort_from = "", "none"
    return {"submodel": sub, "model_from": model_from, "effort": eff, "effort_from": effort_from}


#: 고르지 않은 칸의 출처 한 마디 — 웹 칩 툴팁(`lib/chatModel.js` 의 `fromTitle`)과 같은 말이다(교차 시험으로 묶여 있다)
FROM_NOTE = {"agent": "set in Agent Hub", "catalog": "from the catalog — change it in Agent Hub",
             "running": "isolated run — the catalog model"}


def agent_submodel(info: Optional[ModelInfo], target: Target) -> Optional[str]:
    """아무것도 안 골랐을 때 도는 서브모델(모르면 None) — `effort_basis(engine_submodel=…)` 자리에 넘긴다."""
    return resolved_default(info, target)["submodel"] or None


def own_label(info: Optional[ModelInfo]) -> str:
    """아무것도 안 실릴 때의 글 — 웹 `ownLabel` 과 같다."""
    return "Model's own setting" if info is not None and info.interface == "api" else "CLI's own setting"


def first_model_label(info: Optional[ModelInfo], target: Target) -> str:
    """/model 첫 줄(고르지 않음)의 이름 — 웹 모델 메뉴의 첫 줄(`firstModelLabel`)과 같다."""
    sub = resolved_default(info, target)["submodel"]
    return f"Agent's setting ({info.label(sub) if info is not None else sub})" if sub else own_label(info)


def own_effort_label(target: Target, info: Optional[ModelInfo], submodel: Optional[str] = None) -> str:
    """/effort 첫 줄(강도를 안 고른 것)의 이름 — 그 대화가 실제로 도는 강도를 말한다(고른 서브모델 기준). 로스터의 강도
    (harness.effort)와 카탈로그 기본 짝이 이름이 되고, 아무것도 안 실리면 CLI 자기 설정(벤더 기본을 알면 그 값을 붙인다).
    웹의 강도 칩 첫 줄(`lib/chatModel.js` 의 firstEffortLabel)과 같은 이름이다."""
    eff = resolved_default(info, target, submodel=submodel)["effort"]
    if eff:
        return f"Agent's setting ({eff})"
    if info is not None and info.vendor_default:
        return f"{own_label(info)} ({info.vendor_default})"
    return own_label(info)


def _gone_for_good(info: ModelInfo, target: Target, sub: str) -> bool:
    """고를 수 없는 서브모델이 다시 올 수 없는가 — 은퇴했거나 로스터가 적은 목록 밖이다. 카탈로그 목록에만 없는 것은 다시
    온다: `/api/registry/models` 의 목록은 발견(Anthropic 목록 조회·codex 캐시)에 따라 늘고 준다."""
    return sub in info.retired or bool(target.engine_submodels and sub not in target.engine_submodels)


def reconcile_pick(info: Optional[ModelInfo], target: Target,
                   pref: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """config/cli.json 에 기억한 선택을 지금 카탈로그에 맞춘다 → (새 대화에 실을 선택, 빼는 것을 말하는 조각들).

    지금 고를 수 없는 서브모델(목록에 없거나 은퇴)을 빼고, 그 뒤의 기준(effort_basis)이 받지 않는 강도를 뺀다. 기억은 낡는다 - 카탈로그와 하네스 모드가
    바뀐다. 낡은 값을 그대로 보내면 엔진이 대화를 400 으로 거절한다. 카탈로그 행이 없으면 판정할 근거가 없어 그대로 둔다.
    여기서 빼는 것은 이번 본문이다 — 기억에서 지울 것은 `lasting_pick` 이 따로 정한다(다시 올 수 없는 것만). 그래서 말도 둘로 가른다: 다시 올 수 없는
    서브모델은 "dropped", 지금 목록에만 없는 것과 강도는 "not sent"."""
    out = dict(pref)
    if info is None:
        return out, []
    said: list[str] = []
    model = out.get("model") if isinstance(out.get("model"), dict) else None
    sub = model.get("submodel") if model is not None and isinstance(model.get("submodel"), str) else ""
    if sub and sub not in submodel_choices(info, target.engine_submodels):
        out["model"] = None
        said.append(f"model {info.label(sub)} " + ("dropped: no longer offered" if _gone_for_good(info, target, sub)
                                                    else "not sent: not in the current list"))
        sub = ""
    effort = out.get("effort")
    basis = effort_basis(info, sub or None, engine_submodel=agent_submodel(info, target), harness_mode=target.harness_mode)
    levels = engine_efforts(info, basis)
    if effort and effort not in levels:
        out["effort"] = None
        where = info.label(basis) if basis else "this model"
        said.append(f"effort {effort} not sent: " + (f"{where} has no {effort}" if levels
                                                     else f"{where} takes no reasoning effort"))
    return out, said


def lasting_pick(info: Optional[ModelInfo], target: Target, pref: dict[str, Any]) -> dict[str, Any]:
    """기억(config/cli.json)에 남길 선택 — `reconcile_pick` 이 이번에 뺀 것 가운데 다시 올 수 없는 서브모델(은퇴 · 로스터 목록 밖)만 지운다.
    지금 카탈로그 목록에 없는 서브모델과 강도는 그대로 둔다 — 목록은 발견에 따라 바뀐다."""
    out = dict(pref)
    model = out.get("model") if isinstance(out.get("model"), dict) else None
    sub = model.get("submodel") if model is not None and isinstance(model.get("submodel"), str) else ""
    if info is not None and sub and sub not in submodel_choices(info, target.engine_submodels) \
            and _gone_for_good(info, target, sub):
        out["model"] = None
    return out


@dataclass(frozen=True)
class Choice:
    """골라 보기 창 한 줄이자 친 이름을 맞출 대상."""
    key: str
    label: str
    submodel: str = ""
    agent: str = ""
    disabled: bool = False
    reason: str = ""

    def names(self) -> tuple[str, ...]:
        out = [self.label, self.submodel] + ([f"{self.agent}:{self.submodel}"] if self.agent else [])
        return tuple(" ".join(n.split()).lower() for n in out if n)


@dataclass(frozen=True)
class Match:
    """친 이름을 맞춘 결과 — 하나(hit) · 지우기(clear) · 여럿(ambiguous) · 없음(셋 다 비었다)."""
    hit: Any = None
    clear: bool = False
    ambiguous: tuple[Any, ...] = ()


def _narrow(hits: list[Choice]) -> Match:
    """한 단계에서 맞은 것들 — 가용한 것이 하나면 그것, 여럿이면 그것들. 가용한 것이 없을 때만 막힌 줄을 돌려준다(이유를 말하게)."""
    live = [c for c in hits if not c.disabled]
    if len(live) == 1:
        return Match(hit=live[0])
    if live:
        return Match(ambiguous=tuple(live))
    return Match(hit=hits[0]) if len(hits) == 1 else Match(ambiguous=tuple(hits))


def match_choice(query: str, choices: list[Choice]) -> Match:
    """친 이름 → 고를 것. 대소문자를 가리지 않고 정확히 > 유일한 머리 > 유일한 부분 순서로 이름 · 서브모델을 본다. 한 단계에서 여럿이 맞으면 거기서
    멈추고 후보를 돌려준다. `default`·`auto`·`own` 은 정확히 맞는 이름이 없을 때 고른 것을 지운다."""
    q = " ".join((query or "").split()).lower()
    if not q:
        return Match()
    tests = ((lambda n: n == q), (lambda n: n.startswith(q)), (lambda n: q in n))
    for i, test in enumerate(tests):
        hits = [c for c in choices if any(test(n) for n in c.names())]
        if hits:
            return _narrow(hits)
        if i == 0 and q in CLEAR_WORDS:
            return Match(clear=True)
    return Match()


def match_effort(query: str, levels: list[str], aliases: Optional[dict[str, str]] = None) -> Match:
    """친 강도 → 이름 하나. 받는 이름 전부(별칭 포함 — 별칭은 받되 목록에는 안 보인다)에서 정확히 > 유일한 머리.
    `none` 은 진짜 강도다(생각을 끈다). `default`·`auto`·`own` 은 정확히 맞는 이름이 없을 때 고른 강도를 지운다.
    `aliases` 는 여기서 맞추는 데 쓰지 않는다 — 부르는 쪽이 오류 문장에 보이는 목록과 "runs as" 한 줄을 만든다."""
    q = (query or "").strip().lower()
    if not q:
        return Match()
    exact = [e for e in levels if e.lower() == q]
    if exact:
        return Match(hit=exact[0])
    if q in CLEAR_WORDS:
        return Match(clear=True)
    head = [e for e in levels if e.lower().startswith(q)]
    if len(head) == 1:
        return Match(hit=head[0])
    return Match(ambiguous=tuple(head))


# ── 권한(/permission) - 새 엔진 대화의 런타임 모드 ─────────────────────────────
#: Nabla 권한 → 엔진 런타임 모드(계약 4.1 · 설계 §4.6, `chat_engine.CEILING_MODES` 와 같은 표 - 시험이 묶는다). plan 은 Claude 의 plan 대화 모드를 같이 건다
PERMISSION_MODES = {"plan": "approval-required", "research": "approval-required", "edits": "auto-accept-edits", "full": "full-access"}
PERMISSIONS = tuple(PERMISSION_MODES)
#: 엔진 런타임 모드의 차례(`chat_engine.RUNTIME_MODES`) - 대상의 상한(`runtimeModeCeiling`) 위 모드는 엔진이 깎지 않고 400 으로 거절한다
RUNTIME_MODES = ("approval-required", "auto-accept-edits", "auto", "full-access")
#: 고르지 않은 대화의 권한 - 엔진의 가장 좁은 모드(owner 결정 2026-10-29, `engine_threads_api.DEFAULT_PERMISSION` 과 같다 - 엔진의 프로젝트 기본을 따르지 않는다)
DEFAULT_PERMISSION = "research"
PERMISSION_NOTES = {"plan": "plans first and asks before it acts", "research": "asks before it runs a command or edits a file",
                    "edits": "edits files on its own and asks before commands", "full": "runs commands and edits without asking"}


def permissions_within(ceiling: Optional[str]) -> list[str]:
    """그 대상에 걸 수 있는 권한 - 상한(`runtimeModeCeiling`)이 없으면 넷 다, 있으면 그 모드 아래의 것만(상한 위는 엔진이 거절한다)."""
    if ceiling not in RUNTIME_MODES:
        return list(PERMISSIONS)
    top = RUNTIME_MODES.index(ceiling)
    return [p for p in PERMISSIONS if RUNTIME_MODES.index(PERMISSION_MODES[p]) <= top]


# ── 엔진 스레드의 본문(Nabla 의 주인 라우트 `POST /api/engine/threads*`) ─────────────
#: 기다리는 계획을 승인한 뒤 Del 에게 보내는 말 - Del 의 엔진 지침(`del_assistant.ENGINE_NOTE`)이 "사람이 승인했다고 하면 `request_plan_approval` 을 다시 불러
#: approved 인지 확인한 뒤 짓는다" 고 정했다. 사람의 말풍선에 보이는 글이라 영어다
BUILD_REQUEST = "I approved the plan in Nabla. Build it."


def workspace_of(folder: Optional[str]) -> dict[str, Any]:
    """새 대화의 작업 폴더 - 고른 폴더(`{path}`), 없으면 엔진의 Scratch 폴더(`{scratch: true}`)."""
    return {"path": folder} if isinstance(folder, str) and folder.strip() else {"scratch": True}


def thread_body(target: Target, text: str, *, folder: Optional[str], permission: Optional[str] = None,
                model: Optional[str] = None, effort: Optional[str] = None) -> dict[str, Any]:
    """새 대화(`POST /api/engine/threads`)의 본문 - `{agent, workspace, text, permission?, model?, effort?}`. 제목은 서버가 첫 줄로 짓는다.
    권한을 고르지 않았으면 싣지 않는다(서버의 기본이 가장 좁은 모드다). 특화 에이전트 · Del 은 엔진이 모델 · 강도를 묶으므로 싣지 않는다."""
    body: dict[str, Any] = {"agent": target.id, "workspace": workspace_of(folder), "text": text}
    if permission:
        body["permission"] = permission
    if not target.locked:
        if model:
            body["model"] = model
        if effort:
            body["effort"] = effort
    return body


# ── 채팅 엔진의 준비(설계 §5.9 - 엔진이 없으면 첫 화면이 준비 안내를 보이고 /workflows 는 그대로 된다) ──────────
#: 엔진을 띄우는 명령 - 체크아웃 뿌리의 PowerShell 에서 쓰인 그대로 돈다. 두 띄우개는 `-Start` 없이는 찍기만 하고 개발판은 `-DataRoot` · `-EngineRepo` 없이
#: 거절한다. tests/model/test_cli_chat_model.py 가 스크립트와 그 param 에 맞댄다(웹 Chat 탭의 준비 안내는 D685 M3 에 걷혀 이 안내가 남은 하나다)
PS_FILE = "powershell -NoProfile -ExecutionPolicy Bypass -File "
ENGINE_START = PS_FILE + r".\scripts\windows\serve-engine.ps1 -Start"
ENGINE_START_DEV = (PS_FILE + r".\scripts\windows\serve-engine-dev.ps1 -DataRoot $env:USERPROFILE\nabla-dev-data "
                    r"-EngineRepo .\runtime -Start")
SETUP_HINT = (f"Run `nabla engine setup` once, then start the engine in PowerShell from the Nabla folder: {ENGINE_START} "
              f"(for development: {ENGINE_START_DEV}). /workflows runs teams without it.")
START_HINT = (f"Start it in PowerShell from the Nabla folder: {ENGINE_START} (for development: {ENGINE_START_DEV}), "
              "then /agents. /workflows runs teams without it.")


def engine_problem(status: Any) -> Optional[tuple[str, str]]:
    """`GET /api/engine/status` → (무엇이 문제인가, 고치는 법) - 준비됐거나 모르면(옛 서버 · 못 읽음) None 이다. 사람이 읽는 영어다."""
    if not isinstance(status, dict) or not status:
        return None
    if status.get("configured") is False:
        problems = [p for p in status.get("problems") or [] if isinstance(p, str) and p.strip()]
        why = f" ({' '.join(problems[0].split())[:160]})" if problems else ""
        return f"The chat engine isn't set up on this computer{why}, and agent chats run in it.", SETUP_HINT
    if status.get("reachable") is False:
        return "The chat engine isn't running, and agent chats run in it.", START_HINT
    return None


# ── 엔진 스레드 읽기 ───────────────────────────────────────────────────────
#: 엔진 run 의 끝 낱말(계약 6a) - 그 밖(preparing · queued · starting · running · waiting)은 아직 돈다
RUN_DONE = frozenset({"completed", "failed", "rolled_back", "interrupted", "cancelled"})
RUN_FAILED = frozenset({"failed", "rolled_back"})
RUN_STOPPED = frozenset({"interrupted", "cancelled"})
#: 항목(turn item)의 끝 낱말 - 끝난 항목은 다시 읽지 않는다(`ThreadReader` 의 자리)
ITEM_DONE = frozenset({"completed", "failed", "cancelled", "interrupted"})
READ_LIMIT = 100                 # 한 번 읽기의 항목 수(계약 6a 의 상한)
READ_CHARS = 20_000              # 항목 하나의 글 상한(계약 6a 의 상한)


class ThreadReader:
    """엔진 스레드의 시간선을 자리(`position`) 순서로 모은다. 끝난 항목까지 이어진 자리가 `cursor` 이고 다음 읽기는 그 뒤부터다(`afterPosition`) -
    아직 도는 항목(흘러 들어오는 답)은 끝날 때까지 다시 읽어 그 글을 갈아 끼운다."""

    def __init__(self, cursor: int = -1):
        self.cursor = cursor
        self.items: dict[int, dict[str, Any]] = {}

    def apply(self, items: Any) -> bool:
        """읽은 항목들을 얹는다 → 무엇이 바뀌었나. `cursor` 는 처음으로 끝나지 않은 항목 앞까지만 나간다. 자리 사이의 빈 번호는 그대로 건넌다 - 엔진은
        고른 보기(`view`)에 드는 항목만 싣고, 한 번 읽기는 `cursor` 뒤의 이어진 쪽이다."""
        changed = False
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("position"), int) or isinstance(item.get("position"), bool):
                continue
            if self.items.get(item["position"]) != item:
                self.items[item["position"]] = item
                changed = True
        for position in sorted(p for p in self.items if p > self.cursor):
            if self.items[position].get("status") not in ITEM_DONE:
                break
            self.cursor = position
        return changed

    def of_run(self, run_id: Optional[str]) -> list[dict[str, Any]]:
        return [self.items[p] for p in sorted(self.items) if run_id and self.items[p].get("runId") == run_id]

    def answer(self, run_id: Optional[str]) -> str:
        """그 run 의 어시스턴트 글 - 메시지가 여럿이면 빈 줄로 잇는다."""
        texts = [str(item.get("text") or "") for item in self.of_run(run_id) if item.get("type") == "assistant_message"]
        return "\n\n".join(t for t in texts if t.strip())

    def activity(self, run_id: Optional[str]) -> str:
        """그 run 에서 지금 도는 일 한 줄(생각 · 도구) - 메시지가 아닌 마지막 항목이 아직 돌 때만."""
        for item in reversed(self.of_run(run_id)):
            kind = str(item.get("type") or "")
            if kind in ("user_message", "assistant_message"):
                continue
            if item.get("status") in ITEM_DONE:
                return ""
            text = " ".join(str(item.get("text") or "").split())
            verb = "thinking" if kind == "reasoning" else kind.replace("_", " ")
            return f"{verb}  {text[:90]}".rstrip()
        return ""

    def messages(self) -> list[dict[str, Any]]:
        """대화의 말 - 사람의 말과 어시스턴트의 말만, 자리 순서로(다시 연 대화를 그린다)."""
        return [self.items[p] for p in sorted(self.items) if self.items[p].get("type") in ("user_message", "assistant_message")]


def run_of(view: Any, run_id: Optional[str]) -> Optional[dict[str, Any]]:
    """`ThreadView.runs` 에서 그 run - 없으면 None(엔진은 새로운 run 부터 몇 개만 싣는다)."""
    runs = view.get("runs") if isinstance(view, dict) else None
    return next((r for r in runs if isinstance(r, dict) and r.get("runId") == run_id), None) if isinstance(runs, list) and run_id else None


def pending_requests(view: Any) -> list[dict[str, Any]]:
    """`ThreadView.pendingRequests` 가운데 꼴이 맞는 것."""
    rows = view.get("pendingRequests") if isinstance(view, dict) else None
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("requestId"), str) and r["requestId"]] if isinstance(rows, list) else []


def run_meta(run: Optional[dict[str, Any]], seconds: Optional[float] = None, model: Optional[str] = None) -> str:
    """끝난 엔진 run → `completed · 4.2s · claude-sonnet-5-5 · turn 3`(있는 것만)."""
    run = run if isinstance(run, dict) else {}
    parts = [str(run.get("status") or "?")]
    if isinstance(seconds, (int, float)):
        parts.append(f"{seconds:.1f}s")
    if model:
        parts.append(model)
    if isinstance(run.get("ordinal"), int) and not isinstance(run.get("ordinal"), bool):
        parts.append(f"turn {run['ordinal']}")
    return " · ".join(parts)


def thread_agent(row: Any) -> Optional[str]:
    """Nabla 의 스레드 기록 한 줄(`engine_threads.summary`) → 그 대화의 상대 id(특화 에이전트 · Del 은 agentId, 기본 에이전트는 로스터 id)."""
    target = row.get("target") if isinstance(row, dict) and isinstance(row.get("target"), dict) else {}
    agent = target.get("agentId") or target.get("rosterAgent")
    return agent if isinstance(agent, str) and agent else None


# ── Del 의 계획(엔진의 계획 승인 길 `/api/engine/design/plans*`, D652) ─────────────
#: 새 에이전트 계획이 말하는 설정 범위(D657) - Del 이 새로 짓는 에이전트는 주인의 CLI 설정 · 훅 · MCP 서버로 돌고 승인이 그 기본을 덮으므로 카드가 말한다.
#: 웹 계획 카드(`frontend/src/features/design-plan/PlanCard.jsx`) · Rust 터미널(`rust/nabla-cli/src/tui/model.rs`)과 같은 글이다 - 승인 표면마다 같은 말을 해야 사람이
#: 같은 것을 승인한다(`tests/surface/test_design_plan_card_markup.py` 가 셋을 맞춰 본다). 사람이 읽는 글이라 영어다
HARNESS_LINES = ("Uses your CLI settings",)
#: Claude Code 기반의 특화 세션만 채팅 엔진에서 주인의 사용자 설정 없이 돈다(D657 4). 둘째 줄이 무엇이 빠지는지다 - 웹은 접힌 Details 에 두고, 접는 자리가 없는
#: 터미널은 승인 전에 그대로 보인다
HARNESS_LINES_NOT_IN_CHAT = ("Uses your CLI settings, except in Chat",
                             "In Chat it runs without your user-level Claude Code settings, hooks, plugins and MCP servers.")


def listed(value: Any) -> list[Any]:
    """계획의 목록 칸(열린 질문 등) - 빈 글 · 불린을 뺀 글과 수."""
    if not isinstance(value, list):
        return []
    return [v for v in value
            if (isinstance(v, str) and v.strip()) or (isinstance(v, (int, float)) and not isinstance(v, bool))]


def plan_target(plan: Any) -> dict[str, Any]:
    """계획이 가리키는 저장 대상(D125) — `{"mode": "create"|"update", "id": str|None}`. 서버의 판정(`platform_agents.plan_target`)과 같은 읽기다 — 카드는
    이것으로 "무엇을 덮어쓰는 승인인가" 를 보인다."""
    raw = plan.get("target") if isinstance(plan, dict) else None
    if not isinstance(raw, dict):
        return {"mode": "create", "id": None}
    mode = "update" if raw.get("mode") == "update" else "create"
    ident = raw.get("id") if isinstance(raw.get("id"), str) and raw["id"].strip() else None
    return {"mode": mode, "id": ident}


def harness_lines(plan: Any) -> tuple[str, ...]:
    """새 에이전트 계획의 설정 범위 - 에이전트가 아닌 계획과 고치는 계획(모드를 옮기지 않는다, `platform_agents.agent_harness_mode`)은 비었다. 기반은 첫 단계의
    모델 행이다(웹 카드와 같은 읽기)."""
    if not isinstance(plan, dict) or plan.get("kind") != "agent" or plan_target(plan)["mode"] == "update":
        return ()
    steps = [step for step in plan.get("steps") or [] if isinstance(step, dict)] if isinstance(plan.get("steps"), list) else []
    base = str(steps[0].get("model_id") or "") if steps else ""
    return HARNESS_LINES_NOT_IN_CHAT if base == "claude-code" else HARNESS_LINES


def plan_row_for(rows: Any, thread_id: Optional[str]) -> Optional[dict[str, Any]]:
    """`GET /api/engine/design/plans` 의 줄 가운데 이 대화의 것 - 사람의 승인을 기다리는 계획(판 · 지문이 있다)만. 승인은 사람이 본 그 판 · 지문에 묶인다."""
    for row in rows if isinstance(rows, list) and thread_id else []:
        if (isinstance(row, dict) and row.get("threadId") == thread_id and isinstance(row.get("plan"), dict)
                and isinstance(row.get("revision"), int) and isinstance(row.get("planHash"), str) and row["planHash"]):
            return row
    return None


# ── 옛 대화(읽기만 - 설계 §8 결정 7) ─────────────────────────────────────────
def old_chat_rows(rows: Any) -> list[dict[str, Any]]:
    """`GET /api/chat/sessions` 의 줄 가운데 주인의 옛 대화 - 봇 대화(`operator`, D587)는 Inbox 의 Bot chats 가 자리다."""
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] and not r.get("operator")] \
        if isinstance(rows, list) else []


def old_chat(doc: Any) -> list[dict[str, Any]]:
    """옛 대화 문서(`GET /api/chat/sessions/{sid}`) → 그릴 줄 `{role, text, speaker, run_id, relayed}`. messages 가 없으면 history(질문 · 답 쌍)다. 옛 Nabla
    어시스턴트의 대화(`agent`·화자 `nabla`)는 Del 로 읽는다(D136). 사람이 쓰지 않은 질문(옆 대화가 돌려보낸 중계 글, D556)은 `relayed` 에 보낸 쪽이 있다."""
    doc = doc if isinstance(doc, dict) else {}

    def current(ident: Any) -> Optional[str]:
        return LEGACY_TARGETS.get(ident, ident) if isinstance(ident, str) and ident else None

    fallback = current(doc.get("agent")) or (f"team:{doc['structure']}" if isinstance(doc.get("structure"), str) and doc["structure"] else None)
    out: list[dict[str, Any]] = []
    for m in doc.get("messages") or []:
        if not isinstance(m, dict) or not isinstance(m.get("text"), str) or m.get("role") not in ("user", "assistant"):
            continue
        if m["role"] == "user":
            sender = m.get("speaker") if isinstance(m.get("speaker"), str) else ""
            out.append({"role": "user", "text": m["text"], "speaker": None, "run_id": None, "relayed": sender.split(":", 1)[-1] if sender else ""})
        else:
            out.append({"role": "assistant", "text": m["text"], "speaker": current(m.get("speaker")) or fallback,
                        "run_id": m.get("run_id") if isinstance(m.get("run_id"), str) else None, "relayed": ""})
    if not out:
        for pair in doc.get("history") or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                out.append({"role": "user", "text": str(pair[0]), "speaker": None, "run_id": None, "relayed": ""})
                out.append({"role": "assistant", "text": str(pair[1]), "speaker": fallback, "run_id": None, "relayed": ""})
    return out


def speaker_name(speaker: Optional[str], agents: list[Target]) -> str:
    for t in agents:
        if t.id == speaker:
            return t.name
    if speaker and speaker.startswith(("team:", "squad:")):
        return speaker.split(":", 1)[1]
    return speaker or "Agent"


def resume_token_from(run: Any) -> Optional[str]:
    """끝난 Nabla run → 다음 턴의 재개 열쇠(solo 노드 기록의 마지막 session_token, 없으면 None). TUI 는 엔진 스레드라 더 쓰지 않는다 - Nabla 실행기에 남은
    위임 Task 의 같은 규칙(`tasks.session_token_of`)과 맞춰 보는 시험(`tests/surface/test_tasks_api.py`)이 읽는다. 그 시험이 걷히면 같이 걷는다."""
    execs = run.get("node_executions") if isinstance(run, dict) else None
    if not isinstance(execs, list) or not execs:
        return None
    tok = execs[-1].get("session_token") if isinstance(execs[-1], dict) else None
    return tok if isinstance(tok, str) and tok else None


# ── 이벤트 한 줄(팀 run) ──────────────────────────────────────────────────
def event_line(e: dict[str, Any]) -> Optional[tuple[str, str, str]]:
    """팀 실행 이벤트 → (글리프, 글, 스타일 키) — `nabla run` 의 stderr 글리프와 같은 모양이지만 화면용이다(불변식 6 과 무관).

    스타일 키: accent · ok · err · warn · muted · dim.
    """
    kind = e.get("event")
    node = str(e.get("node") or "")
    if kind == "node_start":
        who = e.get("model_label") or e.get("model") or ""
        return "▸", f"{node}  {who}".rstrip(), "accent"
    if kind == "node_end":
        okay = e.get("status") == "ok"
        secs = e.get("seconds")
        tail = f"  {secs:.1f}s" if isinstance(secs, (int, float)) else ""
        err = " ".join(str(e.get("error") or "").split())
        if not okay and err:
            tail += f" — {err[:140]}"
        return ("✓" if okay else "✗"), f"{node} {e.get('status')}{tail}", ("ok" if okay else "err")
    if kind == "node_skipped":
        return "·", f"{node} skipped", "dim"
    if kind == "loop":
        return "↺", f"loop {e.get('edge')} #{e.get('iteration')}", "muted"
    if kind == "branch":
        return "⋔", f"{node} → {', '.join(e.get('taken') or []) or 'none'}", "muted"
    if kind == "model_fallback":
        return "⇄", f"{node} {e.get('from')} → {e.get('to')} ({e.get('reason')})", "warn"
    if kind == "approval_required":
        return "⚠", f"{node} is waiting for you", "warn"
    if kind in ("loop_exhausted", "budget_abort", "run_error"):
        detail = ", ".join(f"{k}={v}" for k, v in e.items() if k not in ("ts", "event"))
        return "⚠", f"{kind}: {detail}"[:200], "warn"
    if kind == "network_notice":
        # 벤더가 노드의 네트워크 요청을 완전히 걸지 못했다(D403) - `nabla run` 의 `⚠ <node> network …` 줄과 같은 말이다. /workflows 로 도는 조사 팀도 이 줄을 본다(D406)
        return "⚠", f"{node} network {'allowed' if e.get('requested') else 'denied'} — {e.get('note')}"[:200], "warn"
    if kind == "permission_notice":
        # 조사 모드의 읽기 전용을 에이전트가 완전히 걸지 못했다(D406) - `nabla run` 의 `⚠ <node> read-only …` 줄과 같다
        return "⚠", f"{node} read-only — {e.get('note')}"[:200], "warn"
    return None


def node_end_tail(e: dict[str, Any]) -> str:
    """끝난 노드 줄의 꼬리 — 성공은 `1.2s`, 실패는 `failed  3.0s — 까닭`."""
    okay = e.get("status") == "ok"
    parts = [] if okay else [str(e.get("status") or "failed")]
    secs = e.get("seconds")
    if isinstance(secs, (int, float)):
        parts.append(f"{secs:.1f}s")
    tail = "  ".join(parts)
    err = " ".join(str(e.get("error") or "").split())
    if not okay and err:
        tail += f" — {err[:140]}"
    return tail


def team_meta(run: dict[str, Any]) -> str:
    """끝난 팀 run → `completed · 3 calls · 4.2s · 15.1k tokens · run 17379a13`."""
    totals = run.get("totals") if isinstance(run.get("totals"), dict) else {}
    parts = [str(run.get("status") or "?")]
    calls = totals.get("calls")
    if isinstance(calls, int):
        parts.append(f"{calls} call" + ("" if calls == 1 else "s"))
    secs = totals.get("seconds")
    if isinstance(secs, (int, float)):
        parts.append(f"{secs:.1f}s")
    toks = totals.get("tokens")
    if isinstance(toks, dict):
        toks = toks.get("total") or (toks.get("input") or 0) + (toks.get("output") or 0)
    if isinstance(toks, (int, float)) and toks:
        parts.append(f"{toks / 1000:.1f}k tokens" if toks >= 1000 else f"{int(toks)} tokens")
    if run.get("run_id"):
        parts.append(f"run {str(run['run_id'])[:8]}")
    return " · ".join(parts)


# ── 기억(config/cli.json — 레포 로컬, gitignore) ──────────────────────────────
def _platform_key(agent_id: str) -> bool:
    return agent_id in PLATFORM_IDS or agent_id in LEGACY_TARGETS


@dataclass
class CliState:
    """마지막 대상·작업 폴더·기본 에이전트별 모델 선택. 웹 localStorage 의 CLI 판이다 — 사람이 고른 것만 남긴다.

    `models` 는 기본 에이전트의 것뿐이다 - 특화 에이전트와 Del 은 엔진이 모델을 묶는다. 그래서 설계 어시스턴트 id 는 읽을 때도 쓸 때도 거른다.
    """
    target: Optional[dict[str, str]] = None
    folder: Optional[str] = None
    models: dict[str, dict[str, Any]] = field(default_factory=dict)   # agent_id → {"model": {...}, "effort": str}
    recent: list[dict[str, str]] = field(default_factory=list)

    @staticmethod
    def path() -> Path:
        from backend import storage

        return storage.root() / "config" / "cli.json"

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "CliState":
        p = path or cls.path()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        target = raw.get("target") if isinstance(raw.get("target"), dict) else None
        if target and not (target.get("kind") in (AGENT, WORKFLOW) and isinstance(target.get("id"), str)):
            target = None
        models = {k: v for k, v in (raw.get("models") or {}).items() if isinstance(k, str) and isinstance(v, dict)
                  and not _platform_key(k)} if isinstance(raw.get("models"), dict) else {}
        recent = [r for r in (raw.get("recent") or []) if isinstance(r, dict) and r.get("kind") in (AGENT, WORKFLOW)
                  and isinstance(r.get("id"), str)][:8] if isinstance(raw.get("recent"), list) else []
        folder = raw.get("folder") if isinstance(raw.get("folder"), str) and raw.get("folder") else None
        return cls(target=target, folder=folder, models=models, recent=recent)

    def remember(self, target: Target) -> None:
        self.target = target.key()
        self.recent = [target.key()] + [r for r in self.recent if r != target.key()]
        self.recent = self.recent[:8]

    def save(self, path: Optional[Path] = None) -> None:
        p = path or self.path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            models = {k: v for k, v in self.models.items() if not _platform_key(k)}
            tmp.write_text(json.dumps({"target": self.target, "folder": self.folder, "models": models,
                                       "recent": self.recent}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass                     # 기억은 편의다 — 못 써도 대화는 계속된다


def default_target(settings: Any, state: CliState, agents: list[Target], workflows: list[Target]) -> Optional[Target]:
    """시작 대상: 설정 `chat_defaults.agent` → 마지막으로 쓴 대상(config/cli.json) → 설계 어시스턴트 Del → 엔진에서 돌 수 있는 첫 에이전트, 없으면 None.
    지금 엔진에서 돌 수 없는 에이전트(까닭이 붙은 줄)는 건너뛴다. 팀은 사람이 고른 것(마지막 대상)만이다 - 엔진이 꺼진 날 치는 말이 고르지 않은 팀을
    돌리지 않게. 옛 이름 `nabla`(D136 전의 팀 설계 어시스턴트)는 Del 로 읽는다.
    """
    by_key = {(t.kind, t.id): t for t in [*agents, *workflows]}
    usable = lambda t: t is not None and (t.kind == WORKFLOW or t.available is not False)  # noqa: E731
    chat = settings.get("chat_defaults") if isinstance(settings, dict) else None
    pref = chat.get("agent") if isinstance(chat, dict) else None
    pref = LEGACY_TARGETS.get(pref, pref) if isinstance(pref, str) else pref
    if isinstance(pref, str) and usable(by_key.get((AGENT, pref))):
        return by_key[(AGENT, pref)]
    # When an explicit Chat default account was left unbound or its account is gone/unavailable,
    # never switch silently to another account or agent — stay unselected until the user picks one.
    if isinstance(chat, dict) and chat.get("mode") == "agent":
        return None
    if state.target:
        kind, ident = state.target["kind"], state.target["id"]
        ident = LEGACY_TARGETS.get(ident, ident) if kind == AGENT else ident
        if usable(by_key.get((kind, ident))):
            return by_key[(kind, ident)]
    if usable(by_key.get((AGENT, "del"))):
        return by_key[(AGENT, "del")]
    live = [t for t in agents if t.available is not False]
    return live[0] if live else None
