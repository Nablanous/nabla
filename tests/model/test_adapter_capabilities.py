"""어댑터 능력 선언 — 프롬프트 채널·MCP 소비·권한 강제 (A-13).

혼합 팀에서 "이 역할을 어느 벤더에 둘 수 있나" 가 이 세 축으로 갈린다. 2026-09-25 감사: 노드의 `mcp` 는
claude·openai_compat 만 소비하고 나머지는 **경고 없이** 버렸다. 판정 함수는 `platform_agents._supports_mcp` 에만
있었고 검증기에는 없었다. 여기서 선언을 표로 잠그고, 두 번째 벌과 어긋나지 않는지도 본다.
"""
from __future__ import annotations

import sys

import pytest

from _models import load_models
from backend.executor.adapters import adapter_capabilities
from backend.executor.adapters.base import PERMISSION_ENFORCEMENT, PROMPT_CHANNELS
from _optional import needs

WIN = sys.platform == "win32"


@pytest.mark.parametrize("entry,channel,mcp,perm", [
    ({"id": "claude-code", "command": "claude"}, "stdin", True, "enforced"),
    ({"id": "codex", "command": "codex"}, "stdin", False, "partial" if WIN else "enforced"),
    ({"id": "kimi", "command": "kimi"}, "argv", False, "partial"),      # plan 은 도구 허용 목록, edits 는 꼬리뿐(D130)
    ({"id": "grok-cli", "command": "grok"}, "argv", False, "enforced"),
    ({"id": "antigravity", "command": "agy"}, "argv", False, "partial"),
    ({"id": "hermes", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"]}},
     "argv", False, "prompt-only"),
    ({"id": "x", "adapter": "external", "command": "x", "cli": {"args": [], "stdin": True}},
     "stdin", False, "prompt-only"),
    ({"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}}, "http", True, "n/a"),
    ({"id": "claude-api", "interface": "api", "api": {"format": "anthropic"}}, "http", False, "n/a"),
])
def test_each_adapter_declares_its_three_axes(entry, channel, mcp, perm):
    caps = adapter_capabilities(entry)
    assert caps == {"prompt_channel": channel, "consumes_mcp": mcp, "enforces_permission": perm}
    assert caps["prompt_channel"] in PROMPT_CHANNELS and caps["enforces_permission"] in PERMISSION_ENFORCEMENT


def test_an_entry_without_an_adapter_has_no_capabilities():
    assert adapter_capabilities({"id": "x", "command": "no-such-cli"}) is None
    assert adapter_capabilities({"id": "y", "interface": "api", "api": {"format": "nope"}}) is None


def test_every_catalog_entry_resolves():
    """카탈로그의 모든 엔트리가 선언을 낸다 — 검증기가 읽을 때 None 으로 빠지는 것이 없게."""
    entries = load_models()
    missing = [e["id"] for e in entries if adapter_capabilities(e) is None]
    assert missing == []


@needs("backend.platform_agents")
def test_platform_agents_mcp_rule_agrees_with_the_declarations():
    """`platform_agents._supports_mcp` 는 같은 사실의 두 번째 벌이다 — 갈리면 한쪽만 고친 것이다."""
    from backend import platform_agents

    entries = load_models()
    for e in entries:
        assert platform_agents._supports_mcp(e) == bool(adapter_capabilities(e)["consumes_mcp"]), e["id"]
