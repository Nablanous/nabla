"""ACP 판 협상과 v1·v2 전송 모양의 차이(D135 · D711 U10) — 입출력 없는 순수 함수만 둔다.

채팅 엔진(`runtime/packages/effect-acp/src/client.ts`)과 같은 규칙이다. `initialize` 는 판 2 를 보내되 v1 칸
(`clientCapabilities` · `clientInfo`)과 v2 칸(`info` · `capabilities`)을 함께 싣고, 답의 **모양**으로 세대를 가른다 —
v1 에이전트 가운데 `protocolVersion: 2` 를 v1 모양으로 답하는 것이 있어(Antigravity) 숫자만으로는 못 가른다.
판 번호는 보낸 판 이하(1 · 2)만 받는다.

어댑터(`acp_cli.py`)는 v1 모양만 다룬다. v2 에이전트의 답 · 알림 · 요청은 여기서 v1 모양으로 바꾸고, 보내는 요청은 v2 모양으로 바꾼다.
바꾸는 것은 어댑터가 쓰는 칸뿐이다(세션 열기 · 다시 열기 · 설정 · 프롬프트 · 승인 · 인증).
"""
from __future__ import annotations

from typing import Any, Optional

#: 보내는 판. 받는 판은 1 부터 이것까지다.
PROTOCOL_VERSION = 2
OLDEST_VERSION = 1

#: 세대별 메서드 이름 — 다른 것은 같다
_METHODS = {
    1: {"authenticate": "authenticate"},
    2: {"authenticate": "auth/login"},
}


def method(generation: int, name: str) -> str:
    return _METHODS.get(generation, {}).get(name, name)


def initialize_params(client_info: dict[str, str]) -> dict[str, Any]:
    """`initialize` 요청 — 어느 세대의 에이전트든 읽을 수 있게 두 세대의 칸을 함께 싣는다. 파일 · 터미널 창은 광고하지 않는다."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        "clientInfo": dict(client_info),
        "info": dict(client_info),
        "capabilities": {},
    }


def negotiate(init: dict[str, Any]) -> tuple[int, dict[str, Any]] | str:
    """`initialize` 응답 → (세대, v1 모양 응답). 받을 수 없는 판이면 오류 문구."""
    version = init.get("protocolVersion")
    if not isinstance(version, int) or isinstance(version, bool) or not OLDEST_VERSION <= version <= PROTOCOL_VERSION:
        return (f"acp: the agent speaks protocol version {version!r}, "
                f"this adapter speaks {OLDEST_VERSION} to {PROTOCOL_VERSION}")
    if "info" in init:
        return 2, _v1_initialize(init)
    return 1, init


def _v1_initialize(init: dict[str, Any]) -> dict[str, Any]:
    caps = init.get("capabilities") if isinstance(init.get("capabilities"), dict) else {}
    session = caps.get("session") if isinstance(caps.get("session"), dict) else None
    mcp = (session or {}).get("mcp") if isinstance((session or {}).get("mcp"), dict) else {}
    agent_caps: dict[str, Any] = {
        # v2 에는 `session/load` 가 없다 — 다시 열기는 `session/resume` 뿐이다
        "loadSession": False,
        "mcpCapabilities": {"http": mcp.get("http") is not None, "sse": False},
    }
    if session is not None:
        agent_caps["sessionCapabilities"] = {"resume": {}}
    out: dict[str, Any] = {"protocolVersion": init["protocolVersion"],
                           "agentInfo": init.get("info") if isinstance(init.get("info"), dict) else {},
                           "agentCapabilities": agent_caps}
    if isinstance(init.get("authMethods"), list):
        out["authMethods"] = [_v1_auth_method(m) for m in init["authMethods"] if isinstance(m, dict)]
    if isinstance(init.get("_meta"), dict):
        out["_meta"] = init["_meta"]
    return out


def _v1_auth_method(raw: dict[str, Any]) -> dict[str, Any]:
    out = {"id": raw.get("methodId"), "name": raw.get("name")}
    if raw.get("type") is not None:
        out["type"] = raw["type"]
    return out


def pick_auth_method(methods: Any, preferred: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """`auth_required` 뒤에 부를 인증 방법 → (방법 id, 못 부르는 까닭). 엔진의 `selectAcpAgentAuthMethod` 와 같다.

    엔트리가 방법을 정했으면(`acp.auth_method`) 그것만 쓴다. 아니면 에이전트가 스스로 끝내는 방법(`type` 이 없거나 `agent`) 중
    첫째다. 환경 변수 · 터미널 방법은 사람이 없는 노드 실행에서 끝날 수 없어 부르지 않는다. 고를 것이 없으면 (None, None) —
    원래의 `auth_required` 로 실패한다."""
    listed = [m for m in methods if isinstance(m, dict)] if isinstance(methods, list) else None
    wanted = (preferred or "").strip()
    if wanted:
        chosen = next((m for m in listed or [] if m.get("id") == wanted), None)
        if listed is not None and chosen is None:
            return None, f"the agent did not offer the sign-in method '{wanted}'"
    else:
        chosen = next((m for m in listed or [] if m.get("type") in (None, "agent")), None)
    if chosen is not None and chosen.get("type") not in (None, "agent"):
        return None, f"the sign-in method '{chosen.get('id')}' needs {chosen['type']} sign-in, which a node run cannot do"
    method_id = (chosen or {}).get("id") or wanted
    return (str(method_id) if method_id else None), None


# ── 보내는 요청(v2) ───────────────────────────────────────────────────
def mcp_servers(generation: int, servers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """v2 의 MCP 서버는 `type` 으로 갈린다 — v1 의 stdio 항목(`type` 없음)에 `type: stdio` 를 단다."""
    if generation < 2:
        return servers
    return [server if "type" in server else {"type": "stdio", **server} for server in servers]


def config_option_params(generation: int, params: dict[str, Any]) -> dict[str, Any]:
    return {**params, "type": "id"} if generation >= 2 else params


# ── 받는 것(v2 → v1) ──────────────────────────────────────────────────
def session_reply(generation: int, reply: dict[str, Any]) -> dict[str, Any]:
    """세션 열기 · 설정 응답의 `configOptions` — v2 는 `configId`, v1 은 `id`."""
    if generation < 2 or not isinstance(reply.get("configOptions"), list):
        return reply
    options = []
    for option in reply["configOptions"]:
        if isinstance(option, dict) and "configId" in option:
            option = {("id" if k == "configId" else k): v for k, v in option.items()}
        options.append(option)
    return {**reply, "configOptions": options}


def session_update(generation: int, update: dict[str, Any], tools: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """`session/update` 의 몸 하나를 v1 모양으로. `tools` 는 이미 본 도구 호출(toolCallId → 합친 칸)이다.

    v2 에는 `tool_call` 이 없고 처음 보는 `tool_call_update` 가 호출의 시작이다. 도구 내용은 `tool_call_content_chunk` 로 이어 붙고,
    한 번에 오는 메시지(`agent_message` · `agent_thought`)는 내용 블록의 목록이다."""
    if generation < 2:
        return update
    kind = update.get("sessionUpdate")
    if kind == "tool_call_update" and update.get("toolCallId") not in tools:
        return {**update, "sessionUpdate": "tool_call"}
    if kind == "tool_call_content_chunk":
        known = tools.get(update.get("toolCallId")) or {}
        content = known.get("content") if isinstance(known.get("content"), list) else []
        chunk = update.get("content")
        return {"sessionUpdate": "tool_call_update", "toolCallId": update.get("toolCallId"),
                "content": [*content, *([chunk] if isinstance(chunk, dict) else [])]}
    if kind in ("agent_message", "agent_thought"):
        blocks = update.get("content") if isinstance(update.get("content"), list) else []
        text = "".join(b["text"] for b in blocks
                       if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
        return {**update, "sessionUpdate": kind + "_chunk", "content": {"type": "text", "text": text}}
    return update


def prompt_completion(update: dict[str, Any]) -> Optional[dict[str, Any]]:
    """v2 의 턴 끝 — `session/prompt` 의 응답은 접수일 뿐이고 끝은 `state_update` 의 `idle` 이 알린다. 그것이면 v1 의 프롬프트 응답 모양."""
    if update.get("sessionUpdate") != "state_update" or update.get("state") != "idle":
        return None
    done: dict[str, Any] = {"stopReason": update.get("stopReason") or "end_turn"}
    for key in ("usage", "_meta"):
        if isinstance(update.get(key), dict):
            done[key] = update[key]
    return done


def permission_request(generation: int, params: dict[str, Any], ordinal: int) -> dict[str, Any]:
    """v2 의 승인 요청은 대상을 `subject` 로 싣는다 — v1 의 `toolCall` 로 옮긴다. 도구 호출이 아닌 대상(명령)은 `execute` 다."""
    if generation < 2 or isinstance(params.get("toolCall"), dict):
        return params
    subject = params.get("subject") if isinstance(params.get("subject"), dict) else {}
    if subject.get("type") == "tool_call" and isinstance(subject.get("toolCall"), dict):
        call = dict(subject["toolCall"])
    else:
        tool_id = subject.get("toolCallId") if subject.get("type") == "command" else None
        call = {"toolCallId": tool_id if isinstance(tool_id, str) else f"permission-{ordinal}",
                "title": params.get("title"), "kind": "execute" if subject.get("type") == "command" else "other"}
    return {**params, "toolCall": call}
