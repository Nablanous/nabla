"""Chat 턴의 작업 기록(Trace, D588) — run 의 `events.ndjson` 를 **읽을 때** 단계로 접는다.

새 저장소가 없다. 러너가 사건마다 밀리초 UTC 시각(`ts`)과 함께 남기는 진행 조각(D533 의 `think` · `say` · `text` · `tool` · `write` ·
`result` · `status`)과 수명 사건(`node_start` · `node_end` · `permission_required` · `permission_resolved` …)이 원천이다. 화면 · HTTP ·
CLI 가 이 모듈 하나를 부르고(화면에는 계산 사본이 없다), 바깥 청중(MCP · 연결)은 본문을 뺀 꼴(`public`)만 받는다.

시각은 Nabla 가 사건을 **받은 때**다 — 모델 단계(생각 · 글 · 빈 시간)는 앞 경계에서 그 출력이 온 때까지, 도구 단계는 호출 조각에서 결과
조각까지, 승인은 요청에서 해결까지. 길이를 모르면 None 이고 0초와 다르다(WP07 설계 · `tracking.fold_spans` 의 규칙과 같다).
내는 꼴은 `docs/contracts/trace.md` 에 있다.
"""
from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import run_record

SCHEMA = 1
#: 모델 시간 · 시작 · 끝 단계를 세우는 빈 시간의 문턱(초) — 짧은 틈까지 줄로 세우면 목록이 길어진다(PRD §14 Q4)
GAP_SECONDS = 1.0
#: 가장 느린 단계의 수와 그 후보의 최소 길이
SLOWEST = 3
SLOW_MIN_SECONDS = 1.0
#: 한 줄 설명(대상 · 승인 요약 · 알림)의 상한 — 원문은 펼친 칸이 `target` 으로 따로 받는다
DETAIL_CHARS = 200
#: 세션 목록의 질문 한 줄
QUESTION_CHARS = 160
SESSION_LIMIT = 20
SESSION_LIMIT_MAX = 100
#: 한 run 에서 읽는 사건 줄의 상한 — 넘으면 `partial: true`(API 에이전트는 글 델타마다 사건 하나라 한 run 에 2만 줄이 넘기도 한다)
MAX_LINES = 400_000
#: 끝난 run 의 접은 결과를 쥐는 수(파일 크기 · 수정 시각이 열쇠다)
CACHE_MAX = 64

# 시각 없는 점으로 남기는 알림 사건 — 길이가 없다
_NOTE_EVENTS = {
    "model_fallback": lambda e: f"Switched model {e.get('from') or '?'} → {e.get('to') or '?'}"
                                + (f" ({e.get('reason')})" if e.get("reason") else ""),
    "session_downgrade": lambda e: "Started a new vendor session" + (f" · {e.get('model')}" if e.get("model") else ""),
    "network_notice": lambda e: str(e.get("note") or "Network notice"),
    "permission_notice": lambda e: str(e.get("note") or "Permission notice"),
}

# 어댑터 모듈 → 계열. 모델 항목에서 어댑터를 고르는 정본은 `adapters.adapter_target` 이고 여기서는 그 결과의 모듈 이름만 읽는다
_FAMILIES = {
    "claude_cli": "claude", "codex_cli": "codex", "kimi_cli": "kimi", "grok_cli": "grok", "antigravity_cli": "antigravity",
    "acp_cli": "acp", "external_cli": "external", "openai_compat": "api", "anthropic_api": "anthropic_api",
    "research_job": "research", "mock": "mock",
}
_FAMILY_NAMES = {
    "claude": "Claude Code", "codex": "Codex", "kimi": "Kimi Code", "grok": "Grok Build", "antigravity": "Antigravity",
    "anthropic_api": "Anthropic API", "research": "Research job", "mock": "Mock agent", "human": "Person", "function": "Function",
    "swarm": "Nabla swarm",
}
# 모델이 아닌 노드 — human 노드(D108)는 사람이 답하고 function 노드는 Nabla 가 코드를 돌리며, 스웜 노드(D765)는 계획 · 병합 · 일꾼을 제 이름의 호출로 돌린다. 러너가 `node_start` 의 model · transport 에 그 이름을 싣는다
_NON_MODEL = frozenset({"human", "function", "swarm"})
_NON_MODEL_LABELS = {"human": "A person answers this step", "function": "Nabla runs this step as a function",
                     "swarm": "Nabla hands this step out to its workers"}

# 생각의 출처(PRD §4.2, 2026-11-06 벤더 문서 · 공식 저장소로 확인) — 확인한 것만 raw · summary 이고, 확인하지 못한 것은 reported(하네스가 낸 대로),
# 생각을 내지 않는 계열은 none 이다. 지어내지 않는다: 모르는 계열은 unknown.
#   claude — Anthropic 은 날 생각을 주는 display 가 없다(요약 또는 생략). codex — exec 의 reasoning 항목은 요약이다.
#   grok — xAI 는 요약 또는 암호화만 준다. kimi — Kimi Code CLI 는 stream-json 에 생각을 쓰지 않는다(옛 kimi-cli 는 아래).
#   antigravity — 헤드리스 단계에 생각이 없다(토큰 수뿐). acp — `agent_thought_chunk` 는 에이전트가 정한다.
THINKING_SOURCES = {
    "claude": "summary", "codex": "summary", "grok": "summary", "kimi": "none", "antigravity": "none",
    "acp": "reported", "api": "reported", "anthropic_api": "none", "research": "none", "external": "none",
    "mock": "reported", "human": "none", "function": "none", "swarm": "none", "unknown": "unknown",
}
#: 옛 kimi-cli 는 API 의 `reasoning_content` 를 `{"type":"think","think":…}` 로 그대로 싣는다 — 날 것인지는 Moonshot 문서가 말하지 않는다
LEGACY_KIMI_COMMANDS = frozenset({"kimi-cli"})
#: API 계열의 공급자별 출처 — DeepSeek 은 `reasoning_content` 가 사고 사슬이라고 적고, Google(생각 요약) · OpenAI(날 reasoning 을 주지 않는다) ·
#: xAI(요약 · 암호화)는 요약이다. 그 밖(OpenRouter 류 끝점 · 로컬 · Sakana)은 위쪽 모델마다 달라 reported
API_THINKING = {"deepseek": "raw", "google": "summary", "openai": "summary", "xai": "summary"}
# 도구를 어떻게 알리는가 — calls_results(호출과 끝) · calls(호출만 — 길이를 모른다) · none
TOOL_COVERAGE = {
    "claude": "calls_results", "codex": "calls_results", "grok": "calls_results", "kimi": "calls_results",
    "antigravity": "calls_results", "acp": "calls_results", "api": "calls_results", "anthropic_api": "none",
    "research": "calls", "external": "none", "mock": "calls_results", "human": "none", "function": "none",
    "swarm": "none", "unknown": "unknown",
}

# 도구 이름 → 갈래. 화면의 표(`frontend/src/lib/chatStatus.js` 의 TOOL_CATEGORIES)를 그대로 옮겼다 — 순서가 우선순위다
_CATEGORY_RULES = (
    ("write", frozenset({"write", "writefile", "createfile", "appendfile"}), frozenset()),
    ("edit", frozenset({"edit", "multiedit", "notebookedit", "patch", "applypatch", "strreplace", "strreplaceeditor", "strreplacefile",
                        "filechange", "fileedit", "searchreplace", "replaceinfile", "insert"}), frozenset({"edit", "write", "patch"})),
    ("fetch", frozenset({"webfetch", "fetch", "fetchurl", "browse", "browser", "urlfetch", "httprequest", "httpget"}), frozenset()),
    ("web", frozenset({"websearch", "searchweb", "googlesearch"}), frozenset({"web"})),
    ("shell", frozenset({"bash", "bashoutput", "shell", "sh", "zsh", "powershell", "pwsh", "cmd", "exec", "execcommand", "execute",
                         "executecommand", "command", "commandexecution", "run", "runcommand", "runshellcommand", "runterminalcmd",
                         "shellcommand", "terminal", "killshell"}), frozenset({"bash", "shell"})),
    ("search", frozenset({"glob", "grep", "ripgrep", "rg", "find", "findfiles", "filesearch", "searchfiles", "searchfile", "searchcode",
                          "searchtext", "codebasesearch", "codesearch"}), frozenset({"glob", "grep"})),
    ("list", frozenset({"ls", "list", "listfiles", "listdir", "listdirectory", "tree"}), frozenset()),
    ("read", frozenset({"read", "readfile", "readfiles", "readmanyfiles", "notebookread", "view", "viewfile", "open", "openfile", "cat",
                        "getfilecontents"}), frozenset({"read"})),
    ("agent", frozenset({"task", "agent", "subagent", "spawnagent", "spawnsubagent", "dispatchagent", "collab", "delegate"}), frozenset()),
    ("todo", frozenset({"todowrite", "todoread", "todolist", "todo", "todos", "settodolist", "updateplan", "updatetodos"}),
     frozenset({"todo"})),
)
# MCP 도구 이름 — Claude 꼴 `mcp__서버__도구` 와 Codex 꼴 `서버.도구`
_MCP_NAMES = (re.compile(r"^mcp__(.+?)__(.+)$"), re.compile(r"^([A-Za-z0-9_-]+)\.([A-Za-z0-9_.-]+)$"))
# 바깥 꼴에 남기는 도구 이름 — 식별자 꼴만(자유 제목 · 경로가 든 ACP 제목은 `tool`)
_PUBLIC_TOOL = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,79}")
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _iso(stamp: Optional[datetime]) -> Optional[str]:
    if stamp is None:
        return None
    try:
        return stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (OverflowError, ValueError):      # 1년 1월 1일에 시간대가 붙은 시각처럼 UTC 로 옮길 수 없는 값 — 손상된 기록이다
        return None


def _span(start: Optional[datetime], end: Optional[datetime]) -> Optional[float]:
    """두 시각 사이의 초. 모르면 None 이고, 끝이 시작보다 앞이면(시계가 되돌아갔다) 0초가 아니라 모름이다(PRD §6.2)."""
    if start is None or end is None:
        return None
    seconds = (end - start).total_seconds()
    return round(seconds, 3) if seconds >= 0 else None


def _line(value: Any, limit: int = DETAIL_CHARS) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _count(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def mcp_name(raw: Any) -> Optional[tuple[str, str]]:
    """MCP 도구 이름 → (서버, 도구). 아니면 None."""
    name = str(raw or "")
    for pattern in _MCP_NAMES:
        match = pattern.match(name)
        if match:
            return match.group(1), match.group(2)
    return None


def tool_category(raw: Any, *, write: bool = False) -> str:
    """도구 이름 → `read` · `search` · `list` · `shell` · `edit` · `write` · `fetch` · `web` · `agent` · `todo` · `mcp` · `other`."""
    if mcp_name(raw):
        return "mcp"
    name = str(raw or "").strip()
    if "__" in name:
        name = name[name.rfind("__") + 2:] or name.replace("_", " ").strip()
    if re.fullmatch(r"[\w.-]+", name) and "." in name:
        name = name[name.rfind(".") + 1:] or name
    tokens = [t for t in re.split(r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower()) if t]
    squashed = "".join(tokens)
    base = next((category for category, names, lead in _CATEGORY_RULES
                 if squashed in names or (tokens and tokens[0] in lead)), "other")
    if write:
        return "write" if base == "write" else "edit"
    return base


def family_of(entry: Any, *, mock: bool = False) -> str:
    """모델 항목 → 계열. 어댑터 선택의 정본(`adapters.adapter_target`)이 고른 모듈 이름으로 가른다."""
    if mock:
        return "mock"
    if not isinstance(entry, dict):
        return "unknown"
    try:
        from backend.executor.adapters import adapter_target

        target = adapter_target(entry)
    except Exception:  # noqa: BLE001 — 계열 판정이 trace 읽기를 죽이지 않는다
        target = None
    module = (target or "").split(":", 1)[0].rsplit(".", 1)[-1]
    return _FAMILIES.get(module, "unknown")


_PROVIDER_NAMES = {"deepseek": "DeepSeek API", "openai": "OpenAI API", "google": "Gemini API", "xai": "xAI API",
                   "openrouter": "OpenRouter", "ollama": "Ollama", "sakana": "Sakana API", "moonshot": "Moonshot API"}


def _harness_name(family: str, entry: Any, model_id: Any) -> str:
    if family in _FAMILY_NAMES:
        return _FAMILY_NAMES[family]
    if family == "api" and isinstance(entry, dict) and str(entry.get("provider") or "").lower() in _PROVIDER_NAMES:
        return _PROVIDER_NAMES[str(entry["provider"]).lower()]
    if isinstance(entry, dict):
        for key in ("name", "label", "display_name"):
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                return _line(value, 60)
    return _line(model_id, 60) if model_id else "This agent"


def thinking_source(family: str, entry: Any) -> str:
    """계열(과 모델 항목의 명령 · 공급자) → 이 하네스가 주는 생각의 출처 — `raw` · `summary` · `reported` · `none` · `unknown`."""
    source = THINKING_SOURCES.get(family, "unknown")
    entry = entry if isinstance(entry, dict) else {}
    if family == "kimi" and str(entry.get("command") or "") in LEGACY_KIMI_COMMANDS:
        return "reported"
    if family == "api":
        return API_THINKING.get(str(entry.get("provider") or "").lower(), source)
    return source


def coverage_of(family: str, entry: Any, harness: str, *, transport: str = "headless",
                thoughts: Optional[list[str]] = None) -> dict[str, Any]:
    """턴 하나의 `coverage` — 이 하네스가 생각 · 도구를 어떻게 알리는지와, 이 턴에 실제로 무엇이 왔는지를 한 문장씩.
    `thoughts` 는 이 턴의 생각 단계 글들이다(빈 글은 벤더가 생각을 했다고만 알린 것 — Claude 5 계열의 생략)."""
    if transport == "pty":
        return {"thinking": "none", "thinking_label": f"{harness} does not report its thinking in a terminal turn",
                "tools": "none", "note": "Terminal turn — Nabla keeps the screen only, not each step"}
    if transport in _NON_MODEL:
        return {"thinking": "none", "thinking_label": _NON_MODEL_LABELS[transport], "tools": "none", "note": None}
    source = thinking_source(family, entry)
    thoughts = thoughts or []
    if any(text.strip() for text in thoughts):
        # 생각을 내지 않는다고 적힌 계열이 글을 냈으면 본 것이 이긴다 — 출처 칸과 문장이 서로 다르게 말하지 않게(검토 RM6)
        source = "reported" if source == "none" else source
        label = {
            "raw": f"Thinking as streamed by {harness}",
            "summary": f"Thinking summary — raw thinking is not provided by {harness}",
        }.get(source, f"Thinking as reported by {harness}")
    elif thoughts:
        label = f"{harness} sent its thinking without text"
    elif source == "none":
        label = f"{harness} does not report its thinking"
    elif source == "summary":
        label = f"No thinking summary in this turn — raw thinking is not provided by {harness}"
    elif source == "unknown":
        label = "Where this agent's thinking comes from is not known"
    else:
        label = f"{harness} reported no thinking for this turn"
    tools = TOOL_COVERAGE.get(family, "unknown")
    note = None
    if tools == "none":
        note = f"{harness} does not report tool steps"
    elif tools == "calls":
        note = f"{harness} reports progress but not when each step ends"
    return {"thinking": source, "thinking_label": label, "tools": tools, "note": note}


def _join_thought(parts: list[str]) -> str:
    """생각 조각 잇기 — 한쪽에 공백이 있으면 그대로, 둘 다 없으면 공백 하나(ACP 는 줄마다 · 옛 기록은 한 줄 발췌로 온다)."""
    out = ""
    for part in parts:
        if out and part and not out[-1].isspace() and not part[0].isspace():
            out += " "
        out += part
    return out.strip()


# 노드 시작 허락(러너의 `{"source": "node", "tool": "Start node", …}`)은 사람이 누른 카드와 같은 말로 적는다 — 카드의 표(`frontend/src/lib/inboxCopy.js` 의 NODE_START)와 같다.
# 경로(작업 폴더)를 적지 않는다: 카드도 시작을 권한으로 말하고, 폴더는 그 칸의 몫이다
_NODE_START = {"full": "Start with full access", "edits": "Start with permission to edit files", "plan": "Start in read-only mode"}


def _approval_detail(approval: Any) -> str:
    action = approval.get("action") if isinstance(approval, dict) and isinstance(approval.get("action"), dict) else {}
    if action.get("source") == "node":
        return _NODE_START.get(str(action.get("permission") or ""), "Start this agent")
    tool = str(action.get("tool") or "")

    def first(value: Any) -> Any:
        return value[0] if isinstance(value, (list, tuple)) and value else None     # 목록이 아닌 값(손상된 요약)은 건너뛴다

    what = action.get("command") or first(action.get("paths")) or first(action.get("urls")) or action.get("preview") or ""
    return _line(" ".join(part for part in (tool, str(what)) if part))


class _Turn:
    """(노드, 회차) 하나를 접는 상태. 단계는 받은 차례대로 쌓고, 경계(`boundary`)는 앞 단계가 끝난 때다."""

    def __init__(self, node: str, iteration: int, start: Optional[dict], at: Optional[datetime]):
        start = start or {}
        self.node, self.iteration = node, iteration
        self.agent_id = start.get("agent_id")
        self.model = start.get("model")
        self.transport = str(start.get("transport") or "headless")
        self.apart = start.get("stream")        # 이 호출의 말은 사건이 아니라 제 폴더에 있다(`run_record.Stream`)
        self.begun = bool(start)        # node_start 를 받았는가 — 그 전의 사건이 턴을 먼저 열 수 있다
        self.started = at
        self.ended: Optional[datetime] = None
        self.status: Optional[str] = None
        self.steps: list[dict[str, Any]] = []
        self.finished: Optional[tuple[bool, dict[str, Any]]] = None
        self.calls: dict[str, dict[str, Any]] = {}
        self.approvals: dict[str, dict[str, Any]] = {}
        self.boundary = at
        self.content = False            # 첫 내용(생각 · 글 · 도구)이 왔는가
        self.ready: Optional[datetime] = None   # 그 전에 CLI 가 준비됐다고 알린 때(`node_commands` · 첫 알림)
        self.last: Optional[datetime] = at
        self.gate_step: Optional[dict[str, Any]] = None   # 열린 사람 게이트(`approval_required`) — 해결 사건이 따로 없어 그 노드의 다음 사건이 끝이다
        self.switches: list[Any] = []                      # 노드 안의 모델 폴백 차례(첫 모델부터, `model_fallback`)

    def _new(self, kind: str, started: Optional[datetime], ended: Optional[datetime] = None, **fields: Any) -> dict[str, Any]:
        # `_model` — 그 단계를 낸 모델(폴백 뒤의 단계는 새 모델의 것이다). 밖으로 나가는 칸이 아니다
        step = {"kind": kind, "started": started, "ended": ended, "_model": self.model, **fields}
        self.steps.append(step)
        return step

    def _advance(self, at: Optional[datetime]) -> None:
        if at is not None and (self.boundary is None or at > self.boundary):
            self.boundary = at

    def _first_content(self, at: Optional[datetime]) -> None:
        if self.content:
            return
        self.content = True
        if self.ready is not None:
            self._fill_start()

    def _fill_start(self, until: Optional[datetime] = None) -> None:
        """CLI 가 준비를 알린 때까지가 시작이다 — 그 뒤부터가 모델 시간이다. 이미 자기 단계가 있는 구간(사람의 승인 대기, 승인을 묻기 전의 시작)은
        빼고 남은 구간만 시작 단계가 된다. 노드 시작 시각에서 한 덩어리로 잡으면 대기와 겹쳐 사람의 시간이 시작 · 대기 · 답에 세 번 센다.
        첫 내용과, 첫 내용 앞의 승인 요청이 부른다 — 덮인 구간을 빼고 재므로 두 번 불러도 겹치지 않는다. `until` 은 요청 시각이다: 기록 순서와
        시각이 어긋나 준비 알림이 요청보다 늦게 찍혀도 시작이 대기 안으로 들어가지 않게 그때에서 끊는다"""
        limit = self.ready if until is None or self.ready <= until else until
        covered = sorted((s["started"], s["ended"]) for s in self.steps
                         if s["started"] is not None and s["ended"] is not None and s["ended"] > s["started"])
        gaps, cursor = [], self.started
        for begin, end in covered:
            if cursor is not None and begin > cursor:
                gaps.append((cursor, begin))
            if cursor is None or end > cursor:
                cursor = end
        if cursor is not None:
            gaps.append((cursor, limit))
        made = False
        for begin, end in gaps:
            end = min(end, limit)
            if begin < end and (_span(begin, end) or 0) >= GAP_SECONDS:
                # 시간 순서를 지킨다 — 이미 쌓인 단계 가운데 이보다 늦게 시작한 것 앞에 둔다
                index = next((i for i, step in enumerate(self.steps) if step["started"] is not None and step["started"] >= begin),
                             len(self.steps))
                self.steps.insert(index, {"kind": "start", "started": begin, "ended": end})
                made = True
        if made:
            self._advance(limit)

    def begin(self, start: dict[str, Any], at: Optional[datetime]) -> None:
        """먼저 열린 턴(시작 사건 전에 온 사건)에 `node_start` 의 신원과 시각을 싣는다. 이미 시작한 턴이면 다시 시작했다는 알림이다."""
        if self.begun:
            self.note("Started again", at)
            return
        self.begun = True
        self.agent_id, self.model, self.apart = start.get("agent_id"), start.get("model"), start.get("stream")
        self.transport = str(start.get("transport") or "headless")
        if at is not None and (self.started is None or at < self.started or not self.steps):
            self.started = at
            if self.boundary is None or not self.content:
                self.boundary = at

    def touch(self, at: Optional[datetime]) -> None:
        if at is not None:
            self.last = at if self.last is None or at > self.last else self.last

    def words(self, kind: str, text: str, at: Optional[datetime], ev: dict[str, Any]) -> None:
        """생각(`thinking`)이나 말(`message`)의 조각 하나. 같은 블록(`block_id`)의 조각은 한 덩이로 잇고 통째로 온 글(`replace`)은 그 덩이를 간다 — 화면의 접기(`cliTranscript.js`)와 같다.
        블록을 말하지 않는 생각은 조각마다 한 덩이다."""
        self._first_content(at)
        step = self.steps[-1] if self.steps else None
        if step is None or step["kind"] != kind:
            step = self._new(kind, self.boundary, at, _parts=[], _blocks={}, _pieces=0)
        else:
            step["ended"] = at or step["ended"]
        parts, block = step["_parts"], ev.get("block_id")
        spot = step["_blocks"].setdefault(block, len(parts)) if isinstance(block, str) and block else len(parts)
        if spot == len(parts):
            parts.append(text)
        else:
            parts[spot] = text if ev.get("text_mode") == "replace" else parts[spot] + text
        step["_pieces"] += 1
        self._advance(at)

    def call(self, ev: dict[str, Any], at: Optional[datetime]) -> None:
        cid = ev.get("call_id") if isinstance(ev.get("call_id"), str) and ev.get("call_id") else None
        known = self.calls.get(cid) if cid else None
        if known is not None:
            # 같은 호출의 조각이 다시 왔다(Codex 의 파일 바꿈 · ACP 의 늦은 대상) — 칸만 채운다
            _merge_call(known, ev)
            return
        first = not self.content
        self._first_content(at)
        gap = _span(self.boundary, at)
        # 결과가 오지 않은 호출이 열려 있으면 그 사이가 도구인지 모델인지 모른다 — 이름을 붙이지 않는다(옛 기록 · 결과를 내지 않는 어댑터).
        # 승인이 열려 있으면 그 사이는 사람의 대기다(대기 단계가 따로 있다)
        unknown = any(s["kind"] == "tool" and s.get("result") is None and s["ended"] is None and s["started"] is not None
                      for s in self.steps) or self._waiting()
        if gap is not None and gap >= GAP_SECONDS and not unknown:
            # 하네스가 그 사이를 말하지 않은 모델 시간. 첫 내용 앞이면 CLI 기동과 첫 응답을 가르지 못한다 — 시작이다
            self._new("start" if first and self.ready is None else "model", self.boundary, at)
        step = self._new("tool", at, None, call_id=cid, write=ev.get("kind") == "write", tool="", target="", desc="",
                         input="", added=None, removed=None, result=None)
        _merge_call(step, ev)
        if cid:
            self.calls[cid] = step
        # 경계는 결과가 올 때 옮긴다 — 한 메시지의 병렬 호출은 같은 시각에 시작한다
        self._advance(at)

    def result(self, ev: dict[str, Any], at: Optional[datetime]) -> None:
        cid = ev.get("call_id") if isinstance(ev.get("call_id"), str) and ev.get("call_id") else None
        # id 없는 결과는 가장 늦게 열린 호출의 것이다 — 폴백으로 닫힌 호출(`orphaned`)은 이미 끝났다
        step = self.calls.get(cid) if cid else next((s for s in reversed(self.steps)
                                                     if s["kind"] == "tool" and s.get("result") is None and s["ended"] is None), None)
        if step is None:
            # 호출 조각 없이 온 결과 — 시작을 모른다
            step = self._new("tool", None, None, call_id=cid, write=False, tool="", target="", desc="", input="",
                             added=None, removed=None, result=None)
            if cid:
                self.calls[cid] = step
        step.pop("_display", None)
        first = step.get("result") is None
        prev = step.get("result") or {}
        step["result"] = {
            "ok": ev["ok"] if isinstance(ev.get("ok"), bool) else prev.get("ok"),
            "exit_code": ev["exit_code"] if isinstance(ev.get("exit_code"), int) and not isinstance(ev.get("exit_code"), bool)
            else prev.get("exit_code"),
            "lines": _count(ev.get("lines")) if _count(ev.get("lines")) is not None else prev.get("lines"),
            "text": str(ev["text"]) if ev.get("text") is not None else prev.get("text", ""),
        }
        if first:
            # 첫 결과가 끝이다 — Codex 의 계획처럼 같은 호출의 결과가 다시 오면 글만 바꾼다
            step["ended"] = at
            self._advance(at)

    def note(self, text: str, at: Optional[datetime], *, ready: bool = False) -> None:
        """알림 한 점. `ready` 는 어댑터의 `status`(CLI 가 붙었다는 첫 알림)일 때다 — 러너의 알림(폴백 · 권한 안내)은 준비 표지가 아니다."""
        text = _line(text)
        if not text:
            return
        if ready and not self.content and self.ready is None:
            self.ready = at
        self._new("note", at, at, text=text)

    def commands(self, at: Optional[datetime]) -> None:
        if not self.content and self.ready is None:
            self.ready = at

    def _waiting(self) -> bool:
        """사람의 결정을 기다리는 승인이 열려 있는가."""
        return any(s["kind"] == "approval" and s["ended"] is None and s["started"] is not None for s in self.steps)

    def _gap_before_wait(self, at: Optional[datetime]) -> None:
        """사람의 대기 앞, 하네스가 말하지 않은 1초 넘는 틈은 모델 시간이다(도구 호출 앞의 틈과 같은 규칙 — 첫 내용 앞이면 시작이다).
        열린 호출 · 대기가 있으면 이름을 붙이지 않는다. 첫 내용 앞인데 CLI 준비 알림이 왔으면 준비까지를 시작으로 먼저 채우고(`_fill_start`)
        그 뒤부터 요청까지를 모델 시간으로 둔다 — 첫 내용까지 미루면 준비 뒤의 틈이 이름 없이 사라지고(준비 2초 · 요청 4초면 2초, 교차 검토 P2),
        내용 없이 끝난 턴(거절)은 시작마저 잃는다. 시작이 1초가 안 돼 서지 않으면 경계가 그대로라 다음 단계가 그 조각을 품는다(생각 · 글과 같다).
        승인 요청과 사람의 게이트(`gate`)가 같이 쓴다. 폴백이 결과 없이 닫은 호출은 열린 호출이 아니다"""
        open_call = any(s["kind"] == "tool" and s.get("result") is None and s["ended"] is None and s["started"] is not None
                        for s in self.steps)
        if open_call or self._waiting():
            return
        kind = "model" if self.content else "start"
        if not self.content and self.ready is not None:
            if at is not None:
                self._fill_start(until=at)
            kind = "model"
        gap = _span(self.boundary, at)
        if gap is not None and gap >= GAP_SECONDS:
            self._new(kind, self.boundary, at)

    def _not_before_closed(self, at: Optional[datetime]) -> Optional[datetime]:
        """대기는 이미 닫힌 단계 안에서 시작하지 않는다 — 기록 순서보다 이른 시각이 찍힌 요청(시계가 되돌아갔다 · 다른 사건이 먼저 쓰였다)은
        닫힌 단계의 가장 늦은 끝으로 당긴다. 그대로 두면 앞의 모델 시간과 겹쳐 같은 초를 모델 시간과 대기에 두 번 센다(교차 검토 P2, d8903323:
        시작 0 · 준비 2 · 요청 A 4 · 허락 6 다음에 3초로 찍힌 요청 B 가 model [2,4] 와 겹쳤다. 호출보다 이르게 찍힌 호출 안의 승인도 같은 꼴이다).
        열린 단계(도는 호출 · 다른 대기)는 세지 않는다 — 호출 안의 승인은 그 호출과 겹치는 것이 맞다. 시각이 차례대로면 그대로다"""
        if at is None:
            return None
        closed = max((s["ended"] for s in self.steps if s["ended"] is not None), default=None)
        return closed if closed is not None and closed > at else at

    def approval_required(self, approval: Any, at: Optional[datetime]) -> None:
        ident = approval.get("id") if isinstance(approval, dict) else None
        at = self._not_before_closed(at)
        self._gap_before_wait(at)
        step = self._new("approval", at, None, status="pending", detail=_approval_detail(approval))
        if isinstance(ident, str) and ident:
            self.approvals[ident] = step

    def approval_resolved(self, approval: Any, at: Optional[datetime]) -> None:
        ident = approval.get("id") if isinstance(approval, dict) else None
        step = self.approvals.get(ident) if isinstance(ident, str) else None
        if step is None:
            step = self._new("approval", None, None, status="pending", detail=_approval_detail(approval))
        state = approval.get("state") if isinstance(approval, dict) else None
        step["status"] = str(state) if isinstance(state, str) and state else "resolved"
        step["ended"] = at
        # 대기는 사람의 시간이다 — 다음 생각 · 도구 · 꼬리 단계는 결정 뒤부터 잰다(노드 시작 허락 뒤의 첫 생각이 그 대기를 다시 세지 않게).
        # 호출 안의 승인이면 그 호출의 결과가 경계를 다시 옮긴다(도구 시간은 대기를 품는다)
        self._advance(at)

    def gate(self, ev: dict[str, Any], at: Optional[datetime]) -> None:
        """사람의 답을 기다리는 게이트 — human 노드(D108)와 엣지 게이트(D109)의 `approval_required`. 그 대기는 사람의 시간이라 승인 단계다
        (예전에는 길이 없는 알림이라 대기가 마무리 · 시작 단계에 들어가 모델 시간으로 셌다, 검토 RM4). 끝은 그 노드의 다음 사건이다(`close_gate`).
        그 앞의 말 없는 틈은 승인 요청과 같은 규칙이다(`_gap_before_wait`) — 시작 사건 전에 게이트가 턴을 열었으면 틈을 재지 않는다.
        거꾸로 찍힌 게이트도 이미 닫힌 단계 안에서 시작하지 않는다(`_not_before_closed`) — 앞 대기와 겹쳐 사람의 시간을 두 번 세지 않게."""
        self.close_gate(at)
        at = self._not_before_closed(at)
        if self.begun:
            self._gap_before_wait(at)
        self.gate_step = self._new("approval", at, None, status="pending", detail=_line(ev.get("prompt")) or "Waiting at a human gate")

    def close_gate(self, at: Optional[datetime]) -> None:
        step, self.gate_step = self.gate_step, None
        if step is not None and step["ended"] is None and at is not None:
            step["ended"], step["status"] = at, "resolved"
            self._advance(at)

    def fallback(self, ev: dict[str, Any], at: Optional[datetime], text: str) -> None:
        """한 노드 안에서 다른 모델로 넘어갔다(러너의 `_switch_model` — 노드 시작 사건은 다시 오지 않는다). 앞 모델이 남긴 열린 호출은 결과 없이
        닫고, 그 모델이 말없이 쓴 시간은 그 모델의 시간으로 두고, 그 뒤의 단계는 새 모델의 것이다 — 턴 전체를 첫 모델의 하네스로 적거나 넘어가는
        시간을 생각으로 세지 않게(검토 RM2)."""
        orphans = [step for step in self.steps if step["kind"] == "tool" and step.get("result") is None
                   and step["ended"] is None and step["started"] is not None]
        for step in orphans:
            step["ended"], step["orphaned"] = at, True
        gap = _span(self.boundary, at)
        # 열린 호출이 있었으면 그 사이는 그 호출의 시간이다(방금 닫았다) — 모델 시간을 따로 세우면 둘이 겹친다
        if gap is not None and gap >= GAP_SECONDS and not orphans and not self._waiting():
            self._new("model" if self.content else "start", self.boundary, at)
        self._advance(at)
        self.note(text, at)
        to = ev.get("to")
        if isinstance(to, str) and to:
            if not self.switches:
                self.switches.append(self.model)
            self.switches.append(to)
            self.model = to

    def end(self, ev: dict[str, Any], at: Optional[datetime]) -> None:
        self.close_gate(at)
        self.ended = at
        self.status = str(ev.get("status") or "") or None


def _merge_call(step: dict[str, Any], ev: dict[str, Any]) -> None:
    step.pop("_display", None)
    for key in ("tool", "desc"):
        value = _line(ev.get(key), 120)
        if value:
            step[key] = value
    for key in ("agent", "parent_id"):
        if isinstance(ev.get(key), str) and ev[key]:
            step[key] = ev[key]
    target = ev.get("target")
    if isinstance(target, str) and target.strip():
        step["target"] = target
    if ev.get("kind") in ("tool", "write") and isinstance(ev.get("text"), str) and ev["text"].strip():
        # API 에이전트는 대상 칸 없이 `text` 에 "도구 이름 + 가린 인자" 를 싣는다 — 호출의 글이지 결과가 아니다
        step["input"] = ev["text"]
    for key in ("added", "removed"):
        if _count(ev.get(key)) is not None:
            step[key] = _count(ev.get(key))
    step["write"] = step.get("write") or ev.get("kind") == "write"


class _Fold:
    """사건 → (노드, 회차)별 `_Turn` 과 run 의 머리. 사건은 받은 차례(파일 차례)대로 온다."""

    def __init__(self) -> None:
        self.turns: "OrderedDict[tuple[str, int], _Turn]" = OrderedDict()
        self.run_started: Optional[datetime] = None
        self.run_ended: Optional[datetime] = None
        self.run_status: Optional[str] = None
        self.first: Optional[datetime] = None
        self.v2: set[str] = set()       # node_output 을 낸 노드 — 옛 서버의 node_progress 는 그런 노드가 없을 때만 읽는다

    def _key(self, ev: dict[str, Any]) -> tuple[str, int]:
        node = str(ev.get("node") or "")
        iteration = ev.get("iteration")
        if isinstance(iteration, int) and not isinstance(iteration, bool) and iteration > 0:
            return node, iteration
        # 회차를 싣지 않는 사건(`model_fallback` · `session_downgrade`)은 그 노드에서 가장 늦게 열린 턴의 것이다 — 1로 두면 루프 둘째 회차의
        # 사건이 첫 회차에 붙고, 재개한 run(회차가 2부터)에는 시작 사건 없는 턴이 생겼다(검토 OC2)
        latest = next((key for key in reversed(self.turns) if key[0] == node), None)
        return latest or (node, 1)

    def _turn(self, ev: dict[str, Any], at: Optional[datetime]) -> _Turn:
        key = self._key(ev)
        turn = self.turns.get(key)
        if turn is None:
            turn = self.turns[key] = _Turn(key[0], key[1], None, at)
        turn.finished = None
        return turn

    def feed(self, ev: dict[str, Any]) -> None:
        kind = ev.get("event")
        at = _ts(ev.get("ts"))
        if at is not None and self.first is None:
            self.first = at
        if kind == "run_start":
            self.run_started = at
            return
        if kind == "run_end":
            self.run_ended, self.run_status = at, (str(ev.get("status")) if ev.get("status") else None)
            return
        if not ev.get("node"):
            return
        if kind == "node_start":
            key = (str(ev["node"]), ev.get("iteration") if isinstance(ev.get("iteration"), int) and ev.get("iteration") > 0 else 1)
            if key not in self.turns:
                self.turns[key] = _Turn(key[0], key[1], ev, at)
            else:
                # 엣지 게이트(D109)는 대상 노드가 시작하기 전에 묻는다 — 그 노드가 시작했으면 사람이 허락한 것이다
                self.turns[key].finished = None
                self.turns[key].close_gate(at)
                self.turns[key].begin(ev, at)
            return
        if kind in ("node_state", "node_skipped"):
            # 상태 전이(queued → running …)는 단계가 아니다 — 시작 사건보다 먼저 와 턴을 신원 없이 열지 않게 여기서 멈춘다.
            # 다만 사람을 기다리던 노드가 대기(`waiting`)를 벗어났거나 건너뛰어졌으면 그 게이트가 끝난 것이다
            known = self.turns.get(self._key(ev))
            if known is not None and not (kind == "node_state" and ev.get("state") == "waiting"):
                known.finished = None
                known.close_gate(at)
            return
        if kind == "node_progress" and str(ev["node"]) in self.v2:
            return
        if kind == "node_output":
            self.v2.add(str(ev["node"]))
        turn = self._turn(ev, at)
        turn.touch(at)
        if kind != "approval_required":
            turn.close_gate(at)          # 그 노드가 다시 움직였다 — 기다림은 끝났다
        if kind in ("node_output", "node_progress"):
            part = str(ev.get("kind") or "text")
            text = ev.get("text")
            if part == "think":
                # 빈 글도 단계다 — 벤더가 생각을 했다고만 알린 표지(어댑터의 `progress.thought_marker`)
                if isinstance(text, str):
                    turn.words("thinking", text, at, ev)
            elif part in ("say", "text"):
                if isinstance(text, str) and text:
                    turn.words("message", text, at, ev)
            elif part in ("tool", "write"):
                turn.call(ev, at)
            elif part == "result":
                turn.result(ev, at)
            elif part == "status":
                turn.note(text, at, ready=True)
        elif kind == "node_commands":
            turn.commands(at)
        elif kind == "permission_required":
            turn.approval_required(ev.get("approval"), at)
        elif kind == "permission_resolved":
            turn.approval_resolved(ev.get("approval"), at)
        elif kind == "node_end":
            turn.end(ev, at)
        elif kind == "approval_required":
            turn.gate(ev, at)
        elif kind == "model_fallback":
            turn.fallback(ev, at, _NOTE_EVENTS[kind](ev))
        elif kind in _NOTE_EVENTS:
            turn.note(_NOTE_EVENTS[kind](ev), at)


def _tool_title(step: dict[str, Any]) -> str:
    named = mcp_name(step.get("tool"))
    if named:
        return f"{named[0]}.{named[1]}"
    return step.get("tool") or "Tool"


_TITLES = {"start": "Starting", "thinking": "Thinking", "message": "Message", "model": "Model working",
           "approval": "Waiting for approval", "note": "Note", "answer": "Answer", "finish": "Finishing"}


def _finish_turn(turn: _Turn, *, live: bool, now: datetime, entries: dict[str, Any], mock: bool) -> dict[str, Any]:
    def identity(model: Any) -> tuple[Any, str, str]:
        entry = entries.get(str(model)) if model else None
        if turn.transport in _NON_MODEL:
            return entry, turn.transport, _FAMILY_NAMES[turn.transport]
        fam = family_of(entry, mock=mock)
        return entry, fam, _harness_name(fam, entry, model)

    # 폴백한 턴은 마지막 모델(답을 낸 모델)로 적는다. 생각 단계는 그 단계를 낸 모델의 출처를 단다
    entry, family, harness = identity(turn.model)
    sources: dict[Any, str] = {}
    for step in turn.steps:
        if step["kind"] == "thinking" and step.get("_model") not in sources:
            step_entry, step_family, _ = identity(step.get("_model"))
            sources[step.get("_model")] = thinking_source(step_family, step_entry)
        if step["kind"] == "thinking":
            step["_source"] = sources[step.get("_model")]
    thoughts = [_join_thought(s.get("_parts") or []) for s in turn.steps
                if s["kind"] == "thinking" and (not turn.switches or s.get("_model") == turn.model)]
    coverage = coverage_of(family, entry, harness, transport=turn.transport, thoughts=thoughts)
    if turn.switches and turn.switches[0] != turn.model:
        first = identity(turn.switches[0])[2]
        switched = f"Switched from {first} to {harness} during this turn; earlier steps came from {first}"
        coverage = {**coverage, "note": f"{coverage['note']} · {switched}" if coverage.get("note") else switched}
    ended = turn.ended
    running = ended is None and live
    status = turn.status or ("running" if running else "unknown")
    steps = list(turn.steps)  # 표시용 추정 단계는 다음 사건의 입력이 아니다.
    if turn.transport == "pty":
        # 터미널 턴은 화면 글뿐이다 — 시작 · 모델 · 끝 단계를 지어내지 않는다(승인 · 알림만 남는다)
        pass
    elif ended is not None:
        # 마지막 도구 · 생각 뒤의 글이 최종 답이다 — 끝난 턴만(도는 턴의 끝 글은 곁말일 수 있다). 실패한 턴의 글은 곁말로 둔다.
        # 자리로 고른다 — 같은 글의 두 줄을 내용 비교로 지우지 않게
        last_work = max((i for i, s in enumerate(steps) if s["kind"] not in ("message", "note")), default=-1)
        tail = [i for i in range(last_work + 1, len(steps)) if steps[i]["kind"] == "message"]
        if tail and status == "ok":
            text = "".join("".join(steps[i]["_parts"]) for i in tail)
            answer = {"kind": "answer", "started": steps[tail[0]]["started"], "ended": steps[tail[-1]]["ended"],
                      "chars": len(text.strip())}
            gone = set(tail)
            steps = [s for i, s in enumerate(steps) if i not in gone]
            steps.insert(tail[0], answer)     # 지운 자리는 모두 tail[0] 뒤라 그 앞의 차례는 그대로다
        if (_span(turn.boundary, ended) or 0) >= GAP_SECONDS and not any(
                s["kind"] in ("tool", "approval") and s["ended"] is None for s in steps):
            steps.append({"kind": "finish", "started": turn.boundary, "ended": ended})
    elif running:
        open_work = any(s["kind"] in ("tool", "approval") and s["ended"] is None for s in steps)
        if not open_work and (_span(turn.boundary, now) or 0) >= GAP_SECONDS:
            steps.append({"kind": "start" if not turn.content else "model", "started": turn.boundary, "ended": None})
    turn_end = ended or (now if running else turn.last)
    turn_seconds = _span(turn.started, turn_end)
    out_steps: list[dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        # 닫힌 단계는 비율만 시계에 따라 바뀐다. 글 조각 · 뒤늦은 도구 결과는 다시 그린다.
        key = (index, turn.started, step["ended"], step.get("status"), step.get("_source"), step.get("_pieces"))
        cached = step.get("_display")
        if cached and cached[0] == key:
            seconds = cached[1]["seconds"]
            share = round(min(1.0, seconds / turn_seconds), 4) if seconds is not None and turn_seconds else None
            out_steps.append({**cached[1], "share": share})
        else:
            rendered = _step_out(step, index, turn, coverage, running=running, now=now, turn_seconds=turn_seconds)
            if step["ended"] is not None:
                step["_display"] = (key, rendered)
            out_steps.append(rendered)
    # 하위 에이전트(D765)의 도구 단계에는 그를 띄운 호출의 단계 id 를 단다 — 호출이 이 턴에 없으면(잘린 기록) 달지 않는다
    called = {step["call_id"]: shown["id"] for step, shown in zip(steps, out_steps) if step.get("call_id")}
    for step, shown in zip(steps, out_steps):
        if called.get(step.get("parent_id")):
            shown["parent"] = called[step["parent_id"]]
    timed = [s for s in out_steps if s["kind"] != "note" and isinstance(s.get("seconds"), (int, float))
             and s["seconds"] >= SLOW_MIN_SECONDS]
    slowest = [s["id"] for s in sorted(timed, key=lambda s: (-s["seconds"], s["offset"] if s["offset"] is not None else 0))[:SLOWEST]]
    tools = [s for s in out_steps if s["kind"] == "tool"]

    def total(kinds: tuple[str, ...]) -> float:
        return round(sum(s["seconds"] for s in out_steps if s["kind"] in kinds and isinstance(s.get("seconds"), (int, float))), 3)

    return {
        "node": turn.node, "iteration": turn.iteration, "agent_id": turn.agent_id, "model": turn.model or None,
        "family": family, "harness": harness, "transport": turn.transport, "status": status,
        "started_at": _iso(turn.started), "ended_at": _iso(ended), "seconds": turn_seconds,
        "coverage": coverage,
        "totals": {"steps": len(out_steps), "thinking": sum(1 for s in out_steps if s["kind"] == "thinking"),
                   "tools": len(tools), "failed": sum(1 for s in tools if s["status"] == "failed"),
                   "model_seconds": total(("start", "thinking", "message", "model", "answer")),
                   "tool_seconds": total(("tool",)), "waiting_seconds": total(("approval",))},
        "slowest": slowest,
        "steps": out_steps,
    }


def _step_out(step: dict[str, Any], index: int, turn: _Turn, coverage: dict[str, Any], *, running: bool, now: datetime,
              turn_seconds: Optional[float]) -> dict[str, Any]:
    kind = step["kind"]
    started, ended = step.get("started"), step.get("ended")
    out: dict[str, Any] = {"id": f"s{index}", "kind": kind, "title": _TITLES.get(kind, kind.title()), "detail": "",
                           "category": None, "started_at": _iso(started), "ended_at": _iso(ended),
                           "offset": _span(turn.started, started) if started is not None else None}
    if ended is not None:
        seconds = _span(started, ended)
        status = "done"
    elif running and started is not None:
        seconds, status = _span(started, now), "running"
    else:
        seconds, status = None, "unknown"
    if kind == "tool":
        result = step.get("result")
        out["title"] = _tool_title(step)
        out["category"] = tool_category(step.get("tool"), write=bool(step.get("write")))
        target = step.get("target") or ""
        said = str(step.get("input") or "").strip()
        if not target.strip() and said:
            # 대상이 없는 호출(API 에이전트)은 조각의 글이 인자다 — 앞의 도구 이름은 제목에 이미 있다
            target = said[len(step["tool"]) + 1:].strip() if step.get("tool") and said.startswith(f"{step['tool']} ") else said
        out["detail"] = _line(target) or _line(step.get("desc"))
        out["target"] = target
        out["desc"] = step.get("desc") or ""
        if step.get("agent"):
            out["agent"] = step["agent"]
        if step.get("added") is not None or step.get("removed") is not None:
            out["changes"] = {"added": step.get("added") or 0, "removed": step.get("removed") or 0}
        if result is not None:
            ok = result.get("ok")
            if ok is None and result.get("exit_code") is not None:
                ok = result["exit_code"] == 0
            out["result"] = {"ok": ok, "exit_code": result.get("exit_code"), "lines": result.get("lines"),
                             "text": result.get("text") or ""}
            status = "failed" if ok is False else "ok" if ok is True else "done"
        elif step.get("orphaned"):
            # 모델이 바뀌며 결과 없이 남은 호출 — 그 모델이 손을 놓은 때까지는 쟀지만 끝이 어땠는지는 모른다
            status = "unknown"
        elif ended is None and not running:
            status = "unknown"
    elif kind == "thinking":
        text = _join_thought(step.get("_parts") or [])
        out["text"] = text
        # 글 없는 생각 — 벤더가 생각을 했다고만 알렸다(Claude 5 계열의 생략 · redacted). 걸린 시간은 보인다
        out["detail"] = _line(text) or "Text not provided"
        source = step.get("_source") or coverage.get("thinking")
        out["source"] = ("reported" if source == "none" else source) if text else "omitted"
        out["chars"] = len(text)
    elif kind == "message":
        text = "".join(step.get("_parts") or []).strip()
        out["text"] = text
        out["detail"] = _line(text)
        out["chars"] = len(text)
    elif kind == "answer":
        out["chars"] = step.get("chars") or 0
        out["detail"] = f"{out['chars']:,} characters"
    elif kind == "approval":
        out["detail"] = step.get("detail") or ""
        status = step.get("status") or status
        if ended is None:
            status = "pending" if running else "unknown"
    elif kind == "note":
        out["text"] = step.get("text") or ""
        out["detail"] = out["text"]
        seconds, status = None, "done"
    out["seconds"] = seconds
    out["status"] = status
    out["share"] = round(min(1.0, seconds / turn_seconds), 4) if seconds is not None and turn_seconds else None
    return out


def build(events: Iterable[dict[str, Any]], *, run: Optional[dict[str, Any]] = None, run_id: Optional[str] = None,
          entries: Optional[dict[str, Any]] = None, live: bool = False, now: Optional[datetime] = None,
          node: Optional[str] = None, partial: bool = False) -> dict[str, Any]:
    """사건(파일 차례) → §6.1 의 trace. 순수 함수다 — 시각은 `now`(없으면 지금), 모델 항목은 `entries`({id: 항목})로 받는다."""
    now = now or datetime.now(timezone.utc)
    fold = _Fold()
    for ev in events:
        if isinstance(ev, dict):
            fold.feed(ev)
    return _render(fold, run, run_id, entries or {}, live, now, node, partial)


def _render(fold, run, run_id, entries, live, now, node, partial):
    run = run if isinstance(run, dict) else {}
    mock = bool(run.get("mock_run"))
    turns = []
    for turn in fold.turns.values():
        if node is not None and turn.node != node:
            continue
        if turn.finished and turn.finished[0] == mock:
            turns.append(turn.finished[1])
        else:
            rendered = _finish_turn(turn, live=live, now=now, entries=entries, mock=mock)
            if turn.ended is not None:
                turn.finished = (mock, rendered)
            turns.append(rendered)
    started = fold.run_started or fold.first
    ended = fold.run_ended if not live else None
    status = "running" if live else (run.get("status") or fold.run_status or ("completed" if ended else "unknown"))
    return {
        "schema": SCHEMA, "run_id": run_id or run.get("run_id"), "chat_session_id": run.get("chat_session_id") or None,
        "status": status, "live": bool(live), "partial": bool(partial),
        "started_at": _iso(started), "ended_at": _iso(ended), "seconds": _span(started, ended or (now if live else None)),
        "generated_at": _iso(now), "turns": turns,
    }


# ── 읽기 ──────────────────────────────────────────────────────────────

def read_events(path: Path, *, limit: int = MAX_LINES) -> tuple[list[dict[str, Any]], bool]:
    """`events.ndjson` → (사건들, 상한에서 멈췄나). 줄바꿈으로 끝나지 않은 마지막 줄은 러너가 쓰는 중이라 읽지 않는다(`read_event_log` 와 같다)."""
    events: list[dict[str, Any]] = []
    try:
        handle = path.open("rb")
    except OSError:
        return events, False
    with handle:
        for count, raw in enumerate(handle):
            if count >= limit:
                return events, True
            if not raw.endswith(b"\n"):
                break
            try:
                ev = json.loads(raw)
            except (ValueError, RecursionError):      # 깨진 줄 · 끝없이 겹친 배열(손상된 기록)은 건너뛴다 — 한 줄이 읽기 전체를 죽이지 않게
                continue
            if isinstance(ev, dict):
                events.append(ev)
    return events, False


def run_folder(run_id: str) -> Optional[Path]:
    """run 폴더 — `storage.run_dir`(DB 색인 → 캐시 → 글롭), 없으면 도는 run(`run.json` 이 아직 없다)의 글롭."""
    from backend import storage

    if not storage.valid_run_id(run_id):
        return None
    found = storage.run_dir(run_id)
    if found is not None:
        return found
    hits = sorted(storage.runs_dir().glob(f"*/run_{run_id}"))
    return hits[-1] if hits else None


def _entries() -> dict[str, Any]:
    """모델 항목 {id: 항목} — 가용성 · 발견 계산이 없는 읽기(`storage.read_model_rows`). 못 읽으면 빈 표(계열은 unknown)."""
    try:
        from backend import storage

        return {str(row.get("id")): row for row in storage.read_model_rows() if isinstance(row, dict) and row.get("id")}
    except Exception:  # noqa: BLE001 — 계열 판정이 trace 읽기를 죽이지 않는다
        return {}


def _run_doc(folder: Path) -> dict[str, Any]:
    try:
        doc = run_record.read(folder / "run.json")
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


_cache: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
_cache_lock = threading.Lock()


class _TraceTail:
    """완결 줄까지만 접는다. 같은 파일에서 쓰던 줄은 다음 조회가 처음부터 받는다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.fold = _Fold()
        self.identity = None
        self.size = self.mtime = 0
        self.offset = self.lines = 0
        self.boundary = b""
        self.ended = False

    def advance(self, path: Path) -> bool:
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            self.reset()
            return False
        with stream:
            stat = os.fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime_ns", None))
            if (self.identity != identity or stat.st_size < self.offset
                    or (stat.st_size <= self.size and stat.st_mtime_ns != self.mtime)
                    or (self.offset and self._boundary(stream) != self.boundary)):
                self.reset()
            self.identity = identity
            self.size, self.mtime = stat.st_size, stat.st_mtime_ns
            stream.seek(self.offset)
            while self.lines < MAX_LINES and self.offset < stat.st_size:
                raw = stream.readline(stat.st_size - self.offset)
                if not raw.endswith(b"\n"):
                    break
                self.offset += len(raw)
                self.lines += 1
                try:
                    event = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict):
                    self.fold.feed(event)
                    if event.get("event") == "run_end":
                        self.ended = True
            self.boundary = self._boundary(stream)
            return self.lines >= MAX_LINES and self.offset < stat.st_size

    def _boundary(self, stream):
        stream.seek(0)
        head = stream.read(min(self.offset, 64))
        stream.seek(max(0, self.offset - 128))
        return head + stream.read(min(self.offset, 128))


_tails: OrderedDict[Path, _TraceTail] = OrderedDict()
_TAIL_LIMIT = 8


def _owner_done(run_id: str, folder: Path) -> bool:
    """`run.json` 이 아직 없는 run 이 이미 끝났는가 — `GET /api/runs/{id}/trace` 와 같은 함수(`run_manager._run_is_done`)로 묻는다.

    핸들 없이 묻는다(서버 밖의 `nabla trace` · 대화 목록): 소유 프로세스가 죽었거나 하트비트가 멎었으면 끝난 것이라 열린 노드는 `unknown` 이다(PRD §6.2).
    판정을 못 하면 파일만 본 옛 추정(도는 중)을 그대로 둔다. 도는 run 에서만 부르니 끝난 run 을 읽는 `nabla trace` 는 그 import 를 치르지 않는다."""
    try:
        from backend.run_manager import _run_is_done

        return bool(_run_is_done(run_id, folder, {}))
    except Exception:  # noqa: BLE001 — 판정이 막혀도 trace 를 못 읽게 하지 않는다
        return False


_FIRST_LAST = {"run_start": -1, "node_start": 0, "node_end": 2, "run_end": 3}


def _events_with_words(path: Path, node: str, turns: list[_Turn], heard: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """말을 따로 둔 노드 하나의 사건을 때의 차례로 — run 의 사건 가운데 그 노드의 것에 제 폴더의 말을 끼운다."""
    mine, events = json.dumps(node, ensure_ascii=False).encode("utf-8"), []
    try:
        with path.open("rb") as handle:
            for raw in handle:
                if raw.endswith(b"\n") and (mine in raw or b'"run_start"' in raw or b'"run_end"' in raw):
                    try:
                        ev = json.loads(raw)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(ev, dict) and (ev.get("node") == node or ev.get("event") in ("run_start", "run_end")):
                        events.append(ev)
    except OSError:
        pass
    ends = {ev.get("iteration"): ev.get("ts") for ev in events if ev.get("event") == "node_end"}
    for turn in turns:
        rows = heard[turn.apart] if turn.apart in heard else run_record.stream(path.parent, turn.apart)
        events += [{"event": "node_output", "node": node, "iteration": turn.iteration, "ts": ends.get(turn.iteration), **row} for row in rows]
    return sorted(events, key=lambda ev: (str(ev.get("ts") or ""), _FIRST_LAST.get(ev.get("event"), 1)))


def run_trace(run_id: str, *, folder: Optional[Path] = None, live: Optional[bool] = None, node: Optional[str] = None,
              audience: str = "owner", now: Optional[datetime] = None, heard: Optional[dict[str, list[dict[str, Any]]]] = None) -> Optional[dict[str, Any]]:
    """run 하나의 trace(§6.1). 없는 run 이면 None. `live` 를 모르면 `run.json` 이 없고 `run_end` 도 없는 run 을 도는 중으로 보되, 소유 프로세스가
    죽었으면(`_owner_done`) 아니다 — 세 표면(HTTP · 대화 목록 · `nabla trace`)이 같은 답이다.
    본문은 `audience="owner"` 에만 싣는다. 그 밖의 값(`connection` · 오타 · 새 청중)은 본문을 뺀 꼴(`public`)이다 — 실패하면 닫힌다."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        return None
    folder = folder or run_folder(run_id)
    if folder is None or not folder.is_dir():
        return None
    path = folder / "events.ndjson"
    doc = _run_doc(folder)
    key = None
    if live is not True and doc.get("status") and node is None:
        try:
            stat = path.stat()
            key = (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, str(doc.get("status")), bool(doc.get("mock_run")), str(doc.get("chat_session_id")))
        except OSError:
            key = None
    trace = None
    if key is not None:
        with _cache_lock:
            trace = _cache.get(key)
            if trace is not None:
                _cache.move_to_end(key)
    if trace is None:
        with _cache_lock:
            tail = _tails.get(path)
            if tail is None:
                tail = _tails[path] = _TraceTail()
            _tails.move_to_end(path)
            while len(_tails) > _TAIL_LIMIT:
                _tails.popitem(last=False)
        with tail.lock:
            try:
                partial = tail.advance(path)
            except OSError:
                partial = True
                key = None
            if live is None:
                live = not doc.get("status") and not tail.ended and not _owner_done(run_id, folder)
            trace = _render(tail.fold, doc, run_id, _entries(), bool(live), now or datetime.now(timezone.utc), node, partial)
            # 말을 따로 둔 호출은 노드 하나를 물을 때만 그 말까지 접는다 — run 전체를 물으면 파일이 수천이다. `heard` 는 도는 호출의 것이다
            apart = [turn for turn in tail.fold.turns.values() if turn.node == node and turn.apart] if node is not None else []
            if apart:
                trace = build(_events_with_words(path, node, apart, heard or {}), run=doc, run_id=run_id, entries=_entries(), live=bool(live),
                              now=now, node=node, partial=partial)
            if not trace["live"]:
                with _cache_lock:
                    if _tails.get(path) is tail:
                        _tails.pop(path)
                    if key is not None:
                        _cache[key] = trace
                        while len(_cache) > CACHE_MAX:
                            _cache.popitem(last=False)
    return trace if audience == "owner" else public(trace)


def _turn_summary(turns: list[dict[str, Any]]) -> dict[str, Any]:
    """run 의 노드 턴들 → 세션 줄 하나의 요약(대개 하나다 — 여러 노드면 합친다)."""
    first = turns[0] if turns else {}
    steps = [s for t in turns for s in t.get("steps", [])]
    by_id = {(t["node"], t["iteration"], s["id"]): s for t in turns for s in t.get("steps", [])}
    slow = sorted((by_id[(t["node"], t["iteration"], i)] for t in turns for i in t.get("slowest", [])),
                  key=lambda s: -(s.get("seconds") or 0))[:SLOWEST]
    keys = ("steps", "thinking", "tools", "failed", "model_seconds", "tool_seconds", "waiting_seconds")
    totals = {k: round(sum((t.get("totals") or {}).get(k) or 0 for t in turns), 3) for k in keys}
    for k in ("steps", "thinking", "tools", "failed"):
        totals[k] = int(totals[k])
    return {"family": first.get("family"), "harness": first.get("harness"), "coverage": first.get("coverage"),
            "totals": totals if steps or turns else {k: 0 for k in keys},
            "slowest": [{"title": s.get("title"), "detail": s.get("detail") or "", "kind": s.get("kind"),
                         "seconds": s.get("seconds")} for s in slow]}


def session_trace(sid: str, *, limit: int = SESSION_LIMIT, before: Optional[int] = None, audience: str = "owner",
                  live_runs: Optional[set[str]] = None) -> Optional[dict[str, Any]]:
    """Chat 대화 하나의 턴 목록(§6.3) — 대화 문서의 답 줄 `run_id` 를 따라 run 마다 접은 것의 요약. 없는 대화는 None.
    `before` 는 그 턴 번호보다 앞의 턴만(더 오래된 쪽 커서), `live_runs` 는 서버가 아는 도는 run id 들이다."""
    from backend import sessions

    if not sessions.valid_sid(sid):
        return None
    doc = sessions.load_doc(sid)
    if doc is None:
        return None
    limit = max(1, min(int(limit), SESSION_LIMIT_MAX))
    messages = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    rows = []
    question: Optional[dict[str, Any]] = None
    by_id = {m.get("id"): m for m in messages if isinstance(m, dict) and m.get("role") == "user" and m.get("id")}
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "user":
            question = message
            continue
        run_id = message.get("run_id")
        if message.get("role") != "assistant" or not isinstance(run_id, str) or not run_id:
            continue
        asked = by_id.get(message.get("reply_to")) or question
        rows.append((run_id, message, asked))
    numbered = list(enumerate(rows, start=1))
    if before is not None:
        numbered = [item for item in numbered if item[0] < before]
    page = numbered[-limit:]
    turns = []
    for number, (run_id, message, asked) in page:
        trace = run_trace(run_id, live=True if live_runs and run_id in live_runs else None)
        row: dict[str, Any] = {"turn": number, "run_id": run_id, "speaker": message.get("speaker"),
                               "asked_at": (asked or {}).get("timestamp"), "question": _line((asked or {}).get("text"), QUESTION_CHARS)}
        if trace is None:
            row.update({"status": "missing", "started_at": None, "seconds": None, "family": None, "harness": None,
                        "coverage": None, "totals": None, "slowest": []})
        else:
            row.update({"status": trace["status"], "started_at": trace["started_at"], "seconds": trace["seconds"],
                        **_turn_summary(trace["turns"])})
        turns.append(row)
    out = {"schema": SCHEMA, "session_id": sid, "title": doc.get("title") or "", "turns": turns,
           "before": page[0][0] if page and page[0][0] > 1 else None}
    return out if audience == "owner" else public_session(out)


# ── 바깥 꼴(본문 없음, PRD §6.4) ─────────────────────────────────────────

_PUBLIC_STEP = ("id", "kind", "category", "started_at", "ended_at", "offset", "seconds", "share", "status", "source", "chars")
_PUBLIC_TURN = ("node", "iteration", "agent_id", "model", "family", "harness", "transport", "status", "started_at", "ended_at",
                "seconds", "coverage", "totals", "slowest")


def _public_title(step: dict[str, Any]) -> str:
    if step.get("kind") != "tool":
        return _TITLES.get(str(step.get("kind")), "Step")
    title = str(step.get("title") or "")
    return title if _PUBLIC_TOOL.fullmatch(title) else "tool"


def public(trace: dict[str, Any]) -> dict[str, Any]:
    """본문을 뺀 trace — 대상 · 설명 · 생각 · 글 · 결과 글 · 바뀐 줄을 싣지 않는다. 도구 이름은 식별자 꼴만 남는다."""
    turns = []
    for turn in trace.get("turns") or []:
        steps = []
        for step in turn.get("steps") or []:
            row = {key: step.get(key) for key in _PUBLIC_STEP if key in step}
            row["title"] = _public_title(step)
            if isinstance(step.get("result"), dict):
                row["result"] = {key: step["result"].get(key) for key in ("ok", "exit_code", "lines")}
            steps.append(row)
        turns.append({**{key: turn.get(key) for key in _PUBLIC_TURN}, "steps": steps})
    return {**{key: trace.get(key) for key in ("schema", "run_id", "chat_session_id", "status", "live", "partial",
                                               "started_at", "ended_at", "seconds", "generated_at")}, "turns": turns}


def public_session(trace: dict[str, Any]) -> dict[str, Any]:
    """본문을 뺀 세션 목록 — 질문 · 대화 제목 · 가장 느린 단계의 설명을 싣지 않는다."""
    turns = []
    for row in trace.get("turns") or []:
        clean = {key: value for key, value in row.items() if key not in ("question", "slowest")}
        clean["slowest"] = [{"title": item["title"] if item.get("kind") != "tool" or _PUBLIC_TOOL.fullmatch(str(item.get("title") or ""))
                             else "tool", "kind": item.get("kind"), "seconds": item.get("seconds")} for item in row.get("slowest") or []]
        turns.append(clean)
    return {"schema": trace.get("schema"), "session_id": trace.get("session_id"), "turns": turns, "before": trace.get("before")}


# ── 글 출력(CLI) ────────────────────────────────────────────────────────

def seconds_text(seconds: Any) -> str:
    """9.2 → `9.2s`, 75 → `1m 15s`, 4000 → `1h 6m`. 모르면 `—`."""
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return "—"
    shown = f"{seconds:.1f}"
    if float(shown) < 60:                        # 보일 값으로 가른다 — 59.95초가 `60.0s` 로 나오지 않게(검토 RM7)
        return f"{shown}s"
    whole = int(round(seconds))
    if whole < 3600:
        return f"{whole // 60}m {whole % 60}s"
    return f"{whole // 3600}h {whole % 3600 // 60}m"


def _offset_text(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return "+?"
    # 소수 빼기로 자르면 4.6초가 `+0:04.5` 였다(부동소수 0.5999…) — 보일 값의 글자에서 초와 십분의 일을 나눈다
    whole, tenth = f"{seconds:.1f}".split(".")
    whole_seconds = int(whole)
    return f"+{whole_seconds // 60}:{whole_seconds % 60:02d}.{tenth}"


def _result_text(step: dict[str, Any]) -> str:
    result = step.get("result") or {}
    if step.get("kind") == "tool":
        if result.get("exit_code") not in (None, 0):
            return f"exit {result['exit_code']}"
        if step.get("status") == "failed":
            return "failed"
        if step.get("changes"):
            return f"+{step['changes']['added']} -{step['changes']['removed']}"
        return {"ok": "ok", "running": "running", "unknown": "no result"}.get(step.get("status"), "")
    if step.get("kind") == "approval":
        return str(step.get("status") or "")
    if step.get("status") == "running":
        return "running"
    return ""


def text_lines(trace: dict[str, Any]) -> list[str]:
    """`nabla trace <run_id>` 의 글 — 턴마다 머리 · 생각 출처 · 단계 줄 · 가장 느린 셋. 줄 머리에 `▸ ✓ ✗ ↺` 를 쓰지 않는다(불변식 6)."""
    head = f"Trace · run {trace.get('run_id')} · {trace.get('status')} · {seconds_text(trace.get('seconds'))}"
    lines = [head + (" · live" if trace.get("live") else "") + (" · partial" if trace.get("partial") else "")]
    for turn in trace.get("turns") or []:
        lines.append("")
        lines.append(f"{turn.get('harness')} · node {turn.get('node')}"
                     + (f" #{turn['iteration']}" if (turn.get("iteration") or 1) > 1 else "")
                     + f" · {turn.get('status')} · {seconds_text(turn.get('seconds'))}")
        coverage = turn.get("coverage") or {}
        lines.append(f"  {coverage.get('thinking_label') or ''}".rstrip())
        if coverage.get("note"):
            lines.append(f"  {coverage['note']}")
        slow = set(turn.get("slowest") or [])
        for step in turn.get("steps") or []:
            detail = _line(step.get("detail"), 60)
            mark = "  slow" if step.get("id") in slow else ""
            lines.append(f"  {_offset_text(step.get('offset')):>9}  {_line(step.get('title'), 22):<22} {detail:<60} "
                         f"{_result_text(step):<10} {seconds_text(step.get('seconds')):>8}{mark}".rstrip())
        if not turn.get("steps"):
            lines.append("  No steps were recorded for this turn")
        by_id = {step["id"]: step for step in turn.get("steps") or []}
        if slow:
            names = [f"{by_id[i]['title']} {seconds_text(by_id[i].get('seconds'))}" for i in turn["slowest"] if i in by_id]
            lines.append(f"  Slowest: {' · '.join(names)}")
    return lines


def session_lines(trace: dict[str, Any]) -> list[str]:
    """`nabla trace --session <sid>` 의 글 — 턴마다 한 줄."""
    lines = [f"Trace · chat {trace.get('session_id')} · {trace.get('title') or ''}".rstrip(" ·")]
    for row in trace.get("turns") or []:
        totals = row.get("totals") or {}
        slow = (row.get("slowest") or [None])[0]
        slow_text = f" · slowest {slow['title']} {seconds_text(slow.get('seconds'))}" if slow else ""
        lines.append(f"  #{row['turn']:<3} run {row['run_id']}  {row.get('harness') or '—'} · {row.get('status')} · "
                     f"{seconds_text(row.get('seconds'))} · {totals.get('steps', 0)} steps{slow_text}")
        if row.get("question"):
            lines.append(f"        {_line(row['question'], 100)}")
    if trace.get("before"):
        lines.append(f"  Older turns: nabla trace --session {trace.get('session_id')} --before {trace['before']}")
    return lines
