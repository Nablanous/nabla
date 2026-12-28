"""Apps 가 에이전트마다 닿는 길 - 러너(어댑터 · 하네스)마다 앱 다리를 호출마다 넘기는 하네스 고유 수단과 그 실측 한 곳(D513).

앱 다리(`mcp/app_server.py`)는 비밀 없는 stdio MCP 선언 하나다. 그것을 그 에이전트가 스스로 붙이는 방식은 하네스마다 다르다 — Claude Code 는
호출의 `--mcp-config` 파일, Codex 는 호출의 `-c mcp_servers.*` 덮어쓰기, ACP 로 도는 에이전트는 `session/new` 의 `mcpServers` 다(사람의 전역 설정과
작업 폴더의 `.mcp.json` 은 쓰지 않는다 - D500 O2). 그 수단이 없는 러너(인쇄 모드의 Kimi · Grok · Hermes · OpenCode, Antigravity, API 에이전트)는 앱을
받지 못한다. 이 모듈은 그 사실을 러너 단위의 표 하나로 두고 `app_connections.reachable` 이 읽는다.

D500 의 첫 판은 이 판정을 D195 행렬의 MCP 칸(지금 CLI 판에서 실측 `applied`)에 맡겼는데, 그 칸은 에이전트 프로필의 칸이라 어느 하네스도 재지
않았고 범위 밖 하네스(Hermes · Grok · API)는 칸이 없다. 그래서 2026-10-28 까지 모든 에이전트가 `Not verified on this version yet` 또는
`Not available for this agent's runner` 로 막혀 Apps 의 Add 가 아무 데도 닿지 않았다. 여기의 판정은 다르다: 러너에 전달 코드가 있고 실제 CLI 로
잰 실측이 통과했으면 닿는다. 실측의 CLI 판은 기록이고 켜짐 조건이 아니다 — 호출별 MCP 수단은 각 CLI 의 공개 인터페이스라 판마다 다시 재지 않는다.
어긋나면 그 러너의 줄을 `blocked` 로 바꾸고 까닭을 적는다. 실측 방법과 결과 표는 docs/research/apps-connect-matrix-2026-10-28.md 에 있다.

`status`:
  verified  실제 CLI 의 headless 호출에서 다리가 떠 도구 목록을 내고 앱 도구 호출이 성공했다.
  attached  실제 CLI 가 다리를 띄워 도구 목록까지 받았다(모델 호출은 하지 않았다 - 약관 · 종량 비용). 닿는 것으로 본다.
  blocked   이 러너는 앱을 호출마다 받을 수단이 없거나, 받아도 모델에게 닿지 않는 것을 실측으로 봤다(`reason` 이 화면에 그대로 뜨는 영어 한 줄이다).
            Grok 의 ACP 는 다리를 띄우고 도구 목록을 받았지만 실제 run 에서 모델이 앱 도구를 보지 못했다 - 조용히 실패하게 두지 않고 막는다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

VERIFIED = "verified"
ATTACHED = "attached"
BLOCKED = "blocked"
REACHES = (VERIFIED, ATTACHED)

CHECKED_ON = "2026-10-28"
ACP_DOCS = "https://agentclientprotocol.com/protocol/session-setup"

#: 표에 없는 ACP 에이전트(사람이 직접 등록한 ACP 서버) - ACP 는 stdio MCP 서버를 모든 에이전트가 받도록 정한다. 닿는 것으로 보되 잰 적이 없다고 알린다
UNCHECKED_ACP = "Apps were not checked with this agent's ACP server yet"
#: 표에 없는 러너
NO_RUNNER = "Not available for this agent's runner"

# 러너 id -> 줄. 화면 · API 에 내보내는 칸(`public`)은 id · name · method · status · checked · cli · result 다. `checked` 가 없는 줄은 `CHECKED_ON` 에 쟀다.
RUNNERS: dict[str, dict[str, Any]] = {
    "claude": {
        "name": "Claude Code", "status": VERIFIED,
        "method": "--mcp-config <call folder>/mcp.json for each call (--strict-mcp-config in a clean run)",
        "source_url": "https://code.claude.com/docs/en/cli-reference",
        "cli": "2.1.312", "result": "Listed and called app tools in a headless run",
    },
    "codex": {
        "name": "Codex", "status": VERIFIED,
        "method": "-c mcp_servers.nabla-apps.* overrides for each call",
        "source_url": "https://learn.chatgpt.com/docs/developer-commands",
        "cli": "0.164.0", "result": "Listed and called app tools in a headless run",
    },
    "acp:grok": {
        "name": "Grok Build (ACP)", "status": BLOCKED,
        "reason": "Grok Build doesn't pass app tools to its model yet",
        "method": "mcpServers in ACP session/new: Grok 1.0.13 started the bridge and listed its tools, but in a real run its model saw only "
                  "request_app_connect (see the matrix)",
    },
    "acp:opencode": {
        "name": "OpenCode (ACP)", "status": VERIFIED,
        "method": "mcpServers in ACP session/new for each session",
        "source_url": ACP_DOCS,
        "cli": "1.19.2", "result": "Listed and called app tools in a headless run",
    },
    "acp:kimi": {
        "name": "Kimi Code (ACP)", "status": ATTACHED,
        "method": "mcpServers in ACP session/new for each session",
        "source_url": ACP_DOCS,
        "cli": "2.2.0", "result": "Started the app bridge and listed its tools; no model call (Kimi limits subscriptions to interactive use)",
    },
    "acp:hermes": {
        "name": "Hermes (ACP)", "status": ATTACHED,
        "method": "mcpServers in ACP session/new for each session",
        "source_url": ACP_DOCS,
        "cli": "0.20.2", "result": "Started the app bridge and listed its tools; no model call (its provider here is a metered API)",
    },
    # 모델 서버만 이 PC 의 가짜다(D880). 그 서버가 받은 요청에 앱 도구의 이름이 있었다 - 위의 Grok 처럼 다리만 뜨고 모델은 못 보는 것이 아니다
    "acp:dsh": {
        "name": "DeepSeek (ACP)", "status": VERIFIED, "checked": "2026-12-28",
        "method": "mcpServers in ACP session/new for each session",
        "source_url": ACP_DOCS,
        "cli": "0.3.0-rc.5", "result": "Listed and called app tools in a headless run",
    },
    "kimi": {
        "name": "Kimi Code", "status": BLOCKED,
        "reason": "Apps reach Kimi Code through ACP. This agent runs it in print mode",
        "method": "None per call: print mode reads MCP servers only from your mcp.json files, which Nabla doesn't edit",
    },
    "grok": {
        "name": "Grok Build", "status": BLOCKED,
        "reason": "Apps reach Grok Build through ACP. This agent runs it in print mode",
        "method": "None per call: print mode reads MCP servers only from Grok Build's own configuration, which Nabla doesn't edit",
    },
    "external:hermes": {
        "name": "Hermes", "status": BLOCKED,
        "reason": "Apps reach Hermes through ACP. This agent runs it in print mode",
        "method": "None per call: print mode reads MCP servers only from Hermes's config.yaml, which Nabla doesn't edit",
    },
    "external:opencode": {
        "name": "OpenCode", "status": BLOCKED,
        "reason": "Apps reach OpenCode through ACP. This agent runs it in print mode",
        "method": "None wired yet: OPENCODE_CONFIG_CONTENT could carry it per call (see the matrix)",
    },
    "antigravity": {
        "name": "Antigravity", "status": BLOCKED,
        "reason": "Antigravity's terms don't allow apps to drive it on a consumer plan",
        "method": "Not offered (terms)",
    },
    "api:openai_compat": {
        "name": "API agent", "status": BLOCKED,
        "reason": "Apps don't reach API agents yet",
        "method": "None wired yet: Nabla hosts these agents' MCP tools itself and doesn't open the app bridge there",
    },
    "api:anthropic": {
        "name": "API agent", "status": BLOCKED,
        "reason": "Apps don't reach API agents yet",
        "method": "None wired yet",
    },
}

#: 엔진 Chat 의 길(D661) - 특화 에이전트의 오버레이가 싣는 Nabla 의 앱 중계(`nabla-apps`, `backend/chat_engine_apps.py`)가 엔진의 기반 드라이버마다 닿는 수단.
#: 위 표는 Nabla 실행기의 호출마다의 길이고 이 표는 엔진 세션의 길이다. 실측(D661 6)은 통합 단계의 실제 CLI 턴이 한다 - 재기 전에는 `checked` 가 None 이고 화면은
#: `Chat (not yet measured)` 를 단다. 재면 그 날 · CLI 판 · 결과를 이 줄과 D661 에 같이 적는다(어긋나면 그 줄을 지우고 Chat 을 막는다).
#: 2026-11-18 실측 - 개발 판의 실제 엔진에서 Claude · Codex 기반 모두 approval-required 스레드의 Filesystem `list_directory` 한 번(D661 「실측」, frontend/tests/engine-live.spec.js)
#: 2026-12-28 실측 - 격리한 시험 앱에서 실제 `dsh` 로(모델 서버만 이 PC 의 가짜다). 거절하면 부르지 않고 허락하면 한 번 부른다(D661 「실측(6) - DeepSeek」)
CHAT: dict[str, dict[str, Any]] = {
    "claudeAgent": {
        "name": "Chat (Claude Code)", "checked": "2026-11-18", "cli": "2.1.327",
        "result": "Listed the app tools and called one in a Supervised chat turn; the approval card came before the call",
        "method": "nabla-apps relay in the agent's session, beside the chat engine's own tools (strict MCP config)",
    },
    "codex": {
        "name": "Chat (Codex)", "checked": "2026-11-18", "cli": "0.169.1",
        "result": "Listed the app tools and called one in a Supervised chat turn; the approval card came before the call",
        "method": "nabla-apps relay as the conversation's mcp_servers.nabla-apps config",
    },
    # `acpRegistry` 는 드라이버 하나를 여러 하네스가 나눠 쓴다 - 열쇠가 하네스까지다(`chat_key`)
    "acpRegistry:dsh": {
        "name": "Chat (DeepSeek)", "checked": "2026-12-28", "cli": "0.3.0-rc.5",
        "result": "Listed the app tools and called one in a Supervised chat turn; the approval card came before the call",
        "method": "nabla-apps relay in ACP session/new mcpServers, beside the chat engine's own tools",
    },
}

_ADAPTERS = {
    "backend.executor.adapters.claude_cli:ClaudeCLIAdapter": "claude",
    "backend.executor.adapters.codex_cli:CodexCLIAdapter": "codex",
    "backend.executor.adapters.kimi_cli:KimiCLIAdapter": "kimi",
    "backend.executor.adapters.grok_cli:GrokCLIAdapter": "grok",
    "backend.executor.adapters.antigravity_cli:AntigravityCLIAdapter": "antigravity",
    "backend.executor.adapters.openai_compat:OpenAICompatAdapter": "api:openai_compat",
    "backend.executor.adapters.anthropic_api:AnthropicAdapter": "api:anthropic",
}
ACP = "backend.executor.adapters.acp_cli:AcpCLIAdapter"
HARNESS_ACP = "backend.executor.adapters.acp_cli:HarnessAcpAdapter"        # Nabla 가 제 표로 띄우는 하네스(DeepSeek, D880) - 다리를 받는 길은 다른 ACP 와 같다
EXTERNAL = "backend.executor.adapters.external_cli:ExternalCLIAdapter"


def command_name(command: Any) -> str:
    """명령의 파일 이름 - 경로 · 실행 확장자를 뗀 소문자(`roster.is_hermes_command` 와 같은 정규화). 하네스 행 id(`opencode`)는 그대로 나온다.
    카탈로그에 조인되지 않은 사람의 등록은 하네스 자리에 명령 원문(Windows 의 절대 경로 `C:/Tools/grok.exe` 따위)이 오므로 러너 id 를 짓기 전에 늘 이것을 지난다 - 원문 그대로
    쓰면 `acp:c:/tools/grok.exe` 같은 모르는 러너가 되어 막힌 러너(`acp:grok`)를 비껴간다(PR #269 리뷰 c2db2a53 P2)."""
    if not isinstance(command, str) or not command.strip():
        return ""
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", command.strip().replace("\\", "/").rsplit("/", 1)[-1].lower())


def runner_id(entry: dict[str, Any], target: Optional[str], harness: str = "") -> Optional[str]:
    """모델 엔트리와 어댑터 경로(`adapters.adapter_target`)와 하네스 행 id 로 러너 id 를 짓는다. 어댑터가 없으면 None.

    ACP 와 외부 어댑터는 하네스마다 다른 러너다 - 가족(`acp.family`)이 먼저이고, 없으면 하네스 행 id, 그것도 없으면 명령 이름이다."""
    if not target:
        return None
    command = (entry or {}).get("command")
    if target in (ACP, HARNESS_ACP):
        name = command_name(((entry or {}).get("acp") or {}).get("family")) or command_name(harness) or command_name(command)
        return f"acp:{name}" if name else "acp:"
    if target == EXTERNAL:
        name = command_name(harness) or command_name(command)
        return f"external:{name}" if name else "external:"
    return _ADAPTERS.get(target)


def verdict(entry: dict[str, Any], target: Optional[str], harness: str = "") -> dict[str, Any]:
    """이 러너에 앱이 닿는가 - `{reachable, reason, warning, runner}`. 표에 없는 ACP 러너는 닿되 `warning` 이 붙는다."""
    rid = runner_id(entry, target, harness)
    row = RUNNERS.get(rid or "")
    if row is None:
        if rid is not None and rid.startswith("acp:"):
            return {"reachable": True, "reason": None, "warning": UNCHECKED_ACP, "runner": rid}
        return {"reachable": False, "reason": NO_RUNNER, "warning": None, "runner": rid}
    if row["status"] in REACHES:
        return {"reachable": True, "reason": None, "warning": None, "runner": rid}
    return {"reachable": False, "reason": row.get("reason") or NO_RUNNER, "warning": None, "runner": rid}


def public(rid: Optional[str]) -> Optional[dict[str, Any]]:
    """화면에 내보내는 러너 줄 - 표에 없으면 None. 출처 주소와 실측 결과는 사람이 읽는 영어 글이다."""
    row = RUNNERS.get(rid or "")
    if row is None:
        return None
    out = {"id": rid, "name": row["name"], "method": row["method"], "status": row["status"]}
    if row["status"] in REACHES:
        out.update(checked=row.get("checked", CHECKED_ON), cli=row.get("cli"), result=row.get("result"), source_url=row.get("source_url"))
    return out


def chat_key(row: dict[str, Any]) -> Optional[str]:
    """엔진 목록의 줄(계약 4.1) → `CHAT` 의 열쇠. 드라이버 하나를 여러 하네스가 나눠 쓰는 줄은 하네스마다 다른 길이다."""
    driver, harness = row.get("baseDriver"), row.get("harness")
    return f"{driver}:{harness}" if harness else driver


def chat_public(driver: Optional[str]) -> Optional[dict[str, Any]]:
    """화면에 내보내는 엔진 Chat 의 길 한 줄(`CHAT`) - `chat_key` 가 낸 열쇠의 줄이 없으면 None. `measured` 는 실측이 있는가다(D661 6)."""
    row = CHAT.get(driver or "")
    if row is None:
        return None
    return {"id": f"chat:{driver}", "name": row["name"], "method": row["method"], "measured": row["checked"] is not None,
            "checked": row["checked"], "cli": row["cli"], "result": row["result"]}
