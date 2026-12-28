"""어댑터 팩토리 — model_entry → Adapter 인스턴스."""
from __future__ import annotations

from typing import Any, Optional

from backend import harness_acp
from backend.executor.adapters.base import Adapter, AdapterResult

# 키 = 엔트리의 `adapter` (없으면 `command`). 벤더 전용 어댑터는 command 이름을 그대로 쓰고,
# 사용자가 등록한 외부 에이전트는 `"adapter": "external"` 로 범용 어댑터를 지목한다(D62). ACP 를 말하는 에이전트는
# `"adapter": "acp"` 다(D135) — argv 로 한 번 묻는 대신 ACP 서버로 띄워 세션을 연다.
_CLI_ADAPTERS = {
    "external": "backend.executor.adapters.external_cli:ExternalCLIAdapter",
    "acp": "backend.executor.adapters.acp_cli:AcpCLIAdapter",
    "claude": "backend.executor.adapters.claude_cli:ClaudeCLIAdapter",
    "codex": "backend.executor.adapters.codex_cli:CodexCLIAdapter",
    # 신형 standalone Kimi Code CLI(`kimi`)가 정식 — registry 도 이쪽을 가리킨다.
    # 구 python CLI(`kimi-cli`) 명령도 같은 어댑터로 매핑해 둔다(하위호환).
    "kimi-cli": "backend.executor.adapters.kimi_cli:KimiCLIAdapter",
    "kimi": "backend.executor.adapters.kimi_cli:KimiCLIAdapter",
    "grok": "backend.executor.adapters.grok_cli:GrokCLIAdapter",
    "agy": "backend.executor.adapters.antigravity_cli:AntigravityCLIAdapter",
}
#: `acp` 가운데 Nabla 가 스스로 띄우는 하네스(D880) - 행이 적는 이름이 아니라 `adapter_target` 이 명령으로 고르므로 위의 표에 없다
_HARNESS_ACP = "backend.executor.adapters.acp_cli:HarnessAcpAdapter"

# api.format → 어댑터. openai_compat 하나로 DeepSeek/Ollama/Gemini API/OpenAI 커버, anthropic 은 Messages API(S13).
# 아래 둘은 작업형(D134) — 맡기고 묻고 읽는다. 벤더의 조사 에이전트는 Chat Completions 계층으로 닿지 않는다.
_API_ADAPTERS = {
    "openai_compat": "backend.executor.adapters.openai_compat:OpenAICompatAdapter",
    "anthropic": "backend.executor.adapters.anthropic_api:AnthropicAdapter",
    "gemini_interactions": "backend.executor.adapters.research_job:ResearchJobAdapter",
    "openai_responses": "backend.executor.adapters.research_job:ResearchJobAdapter",
}


class NoAdapter(ValueError):
    """이 엔트리를 돌릴 어댑터가 없다. 까닭 한 줄(`detail`)은 화면에 그대로 낸다."""

    def __init__(self, message: str):
        super().__init__(message)
        self.detail = message


def _load(path: str):
    mod, cls = path.split(":")
    import importlib

    return getattr(importlib.import_module(mod), cls)


def adapter_target(model_entry: dict[str, Any]) -> Optional[str]:
    """이 엔트리를 실행할 어댑터 경로(없으면 None).

    ⚠️ availability 가 "어댑터 구현됨?" 을 판정할 때 **이 함수를 쓴다**. 예전엔 availability.py
    가 지원 목록을 따로 하드코딩해 두 곳이 갈렸고, 한쪽만 고치면 엔트리가 등록은 되는데
    "CLI 어댑터 미구현"으로 픽커에서 조용히 사라졌다(2026-08-02 실측). 단일 출처로 묶는다.
    """
    iface = model_entry.get("interface", "cli")
    # 손으로 고친 `models.json` 행의 목록 · 객체 값은 열쇠가 아니다(표에 넣으면 `TypeError` 로 모델 목록 · 로스터 목록 전체가 죽는다)
    if iface == "cli":
        if harness_acp.of_entry(model_entry) is not None:
            return _HARNESS_ACP
        key = model_entry.get("adapter") or model_entry.get("command")
        return _CLI_ADAPTERS.get(key) if isinstance(key, str) else None
    if iface == "api":
        api = model_entry.get("api")
        fmt = api.get("format") if isinstance(api, dict) else None
        return _API_ADAPTERS.get(fmt) if isinstance(fmt, str) else None
    return None


def intercepts_all_tools(model_entry: dict[str, Any], permission: str) -> bool:
    """로컬 행동 전부를 승인 콜백으로 볼 수 있는가. 모르는 어댑터는 보지 못한다고 본다."""
    if model_entry.get("interface", "cli") == "api":
        # MCP 전량을 판정하는 API와 로컬 도구가 없는 API만 명시적으로 믿는다.
        return adapter_target(model_entry) in {
            "backend.executor.adapters.openai_compat:OpenAICompatAdapter",
            "backend.executor.adapters.anthropic_api:AnthropicAdapter",
            "backend.executor.adapters.research_job:ResearchJobAdapter",
        }
    if harness_acp.of_entry(model_entry) is not None:
        return False            # 팀의 한 걸음 안에서는 아무것도 묻지 않는다(D880) - 행이 묻는다고 적어도 믿지 않는다
    if model_entry.get("interface", "cli") == "cli" and (model_entry.get("adapter") or model_entry.get("command")) == "acp":
        return ((model_entry.get("acp") or {}).get("asks_all_tools") or {}).get(permission) is True
    if adapter_target(model_entry) == "backend.executor.adapters.claude_cli:ClaudeCLIAdapter":
        return True
    return False


def adapter_capabilities(model_entry: dict[str, Any]) -> Optional[dict[str, Any]]:
    """이 엔트리를 실행할 어댑터의 능력 선언(A-13) — `{prompt_channel, consumes_mcp, enforces_permission}`.

    어댑터를 **만들지 않는다**(클래스만 읽는다). 어댑터가 없는 엔트리는 None. 검증기가 "이 노드는 MCP 를 골랐는데
    그 에이전트가 안 쓴다"·"argv 로 프롬프트를 넘기는 에이전트에 긴 인계가 들어간다" 를 말할 때 읽는 자리다 —
    벤더 목록을 다른 모듈에 다시 적지 않는다(`platform_agents._supports_mcp` 가 그 두 번째 벌이다).
    """
    target = adapter_target(model_entry)
    if target is None:
        return None
    return _load(target).capabilities_for(model_entry)


def switches_model_on_resume(model_entry: dict[str, Any]) -> bool:
    """이 엔트리의 재개한 벤더 세션이 다른 모델로 이어지는가(D535). 어댑터가 없으면 거짓이다. 어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    if target is None:
        return False
    return _load(target).switches_model_on_resume(model_entry)


def bundle_mcp_transports(model_entry: dict[str, Any]) -> tuple[str, ...]:
    """부착 전에 권한·격리와 전송을 보장하는 Bundle MCP 전송로. 모델을 만들거나 호출하지 않는다."""
    target = adapter_target(model_entry)
    if target is None:
        return ()
    cls = _load(target)
    if not cls.guards_plan_for(model_entry):
        return ()
    return cls.bundle_mcp_transports


def permission_enforcement(model_entry: dict[str, Any], permission: str) -> Optional[str]:
    """이 엔트리의 어댑터가 권한 단 하나(`full`·`edits`·`plan`)를 어떻게 거는가(D130) — `enforced`·`partial`·
    `prompt-only`·`n/a`. 어댑터가 없으면 None. 능력 선언의 `enforces_permission` 은 어댑터 전체의 요약이고, 단마다
    갈리는 어댑터(kimi·Windows 의 codex)는 여기서 단의 값을 낸다. 에이전트마다 갈리는 어댑터(acp, D135)는 엔트리를 읽는다."""
    target = adapter_target(model_entry)
    if target is None:
        return None
    return _load(target).permission_enforcement_for(model_entry, permission)


def network_enforcement(model_entry: dict[str, Any], permission: str, network: bool) -> Optional[str]:
    """이 엔트리의 어댑터가 노드의 네트워크 요청(True=허용 · False=차단)을 어댑터 단 `permission` 에서 어떻게 거는가(D403) —
    `enforced`·`partial`·`prompt-only`·`n/a`. 어댑터가 없으면 None. 어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    if target is None:
        return None
    return _load(target).network_enforcement(model_entry, permission, network)


def resume_keeps_tool_policy(model_entry: dict[str, Any], node_spec: dict[str, Any]) -> bool:
    """이 엔트리의 어댑터가 **재개한 세션**에도 이번 호출의 도구 정책을 거는가(`Adapter.resume_keeps_tool_policy`, D406). 어댑터를 모르면 True - 그때의 수준은
    이미 `prompt-only` 라서 더 낮출 것이 없다. 어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    if target is None:
        return True
    return bool(_load(target).resume_keeps_tool_policy(node_spec))


def fanout_controls(model_entry: dict[str, Any]) -> tuple[str, ...]:
    """이 엔트리의 어댑터가 네이티브 팬아웃에 걸 수 있는 것(D130) — `off`·`max_concurrent`·`max_depth` 가운데.
    어댑터가 없거나 걸 수 있는 것이 없으면 빈 튜플."""
    target = adapter_target(model_entry)
    if target is None:
        return ()
    return tuple(_load(target).fanout_controls)


def passes_slash_commands(model_entry: dict[str, Any]) -> bool:
    """이 엔트리의 어댑터가 Chat 의 `/` 명령을 CLI 에 글 그대로 넘기는가(D533, `Adapter.passes_slash_commands`). 어댑터가 없으면 거짓.
    어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    return bool(target is not None and _load(target).passes_slash_commands)


def inline_images(model_entry: dict[str, Any]) -> bool:
    """이 엔트리의 어댑터가 그림을 요청 본문에 실어 보내는가(D585, `Adapter.inline_images`). 어댑터가 없으면 거짓. 어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    return bool(target is not None and _load(target).inline_images)


def is_long_running(model_entry: dict[str, Any]) -> bool:
    """이 엔트리의 호출 하나가 몇 분에서 몇십 분 도는 작업인가(D134, `Adapter.long_running`). 어댑터가 없으면 거짓."""
    target = adapter_target(model_entry)
    return bool(target is not None and _load(target).long_running)


def guards_plan(model_entry: dict[str, Any]) -> bool:
    """사람 없이 맡기는 읽기 전용 턴을 이 엔트리에 줘도 되는가(`Adapter.guards_plan_for`) — plan 을 어댑터가 스스로 걸고
    격리 모드가 사용자의 홈·프로필을 정말 떼어 낸다(`isolates_for`). 설계 대화의 자동 배정이 읽는다. 어댑터가 없으면 거짓."""
    target = adapter_target(model_entry)
    return bool(target is not None and _load(target).guards_plan_for(model_entry))


def isolates_home(model_entry: dict[str, Any]) -> bool:
    """격리 모드가 이 엔트리의 실행을 사용자의 홈 · 프로필에서 떼어 내는가(`Adapter.isolates_for`). 어댑터가 없으면 거짓. 어댑터를 만들지 않는다(클래스만 읽는다)."""
    target = adapter_target(model_entry)
    return bool(target is not None and _load(target).isolates_for(model_entry))


def build_adapter(model_entry: dict[str, Any]) -> Adapter:
    """models.json 엔트리에서 어댑터를 만든다."""
    iface = model_entry.get("interface", "cli")
    target = adapter_target(model_entry)
    if target is not None:
        return _load(target)(model_entry)
    if iface == "cli":
        raise NoAdapter(
            f"Unsupported CLI command: {model_entry.get('adapter') or model_entry.get('command')}")
    if iface == "api":
        fmt = (model_entry.get("api") or {}).get("format")
        raise NotImplementedError(f"API adapter not implemented (format: {fmt})")
    raise NoAdapter(f"Unknown interface: {iface}")


__all__ = ["Adapter", "AdapterResult", "NoAdapter", "adapter_capabilities", "adapter_target", "build_adapter",
           "fanout_controls", "guards_plan", "intercepts_all_tools", "is_long_running", "isolates_home", "passes_slash_commands",
           "permission_enforcement"]
