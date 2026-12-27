"""어댑터 능력 선언(A-13)으로 검증기가 "고른 것이 실제로 먹는가" 를 경고한다 — 2026-09-25 감사.

벤더를 섞는 팀에서 조용히 사라지던 선택 둘:
- 노드가 MCP 서버를 골랐는데 실행 어댑터가 노드 MCP 를 쓰지 않는다(codex·kimi …) → 도구 없이 돈다.
- 노드가 `plan`·`edits` 를 명시했는데 어댑터가 권한을 강제하지 못한다(`prompt-only`) → 프롬프트의 부탁일 뿐이다.

판정은 권한 단마다다(D130). kimi 는 plan 을 도구 허용 목록으로 걸게 됐고 edits 는 여전히 프롬프트뿐이다 — 어느 단도 못 거는
어댑터는 external(hermes 등)이 남았다.
"""
from __future__ import annotations

from _paths import REPO_ROOT
from backend.schema.validator import validate_structure

REGISTRY = REPO_ROOT / "registry"


def _team(node: dict) -> dict:
    return {
        "meta": {"id": "cap_probe", "name": "cap probe", "version": 1, "status": "draft"},
        "graph": {"nodes": [{"id": "n", "role_prompt": "answer", **node}], "edges": [], "final_output": "n"},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


def _warnings(node: dict) -> list[str]:
    res = validate_structure(_team(node), REGISTRY)
    assert res.valid, res.errors
    return res.warnings


def test_mcp_on_an_adapter_that_ignores_node_mcp_warns():
    ws = _warnings({"model": {"id": "codex"}, "mcp": ["fusion"]})
    assert any("does not use node MCP" in w for w in ws), ws


def test_mcp_on_claude_does_not_warn():
    ws = _warnings({"model": {"id": "claude-code"}, "mcp": ["fusion"]})
    assert not any("does not use node MCP" in w for w in ws), ws


def test_restricted_permission_on_a_prompt_only_adapter_warns():
    for perm in ("plan", "edits"):
        ws = _warnings({"model": {"id": "hermes"}, "permission": perm})
        assert any("only a request" in w for w in ws), (perm, ws)


def test_the_warning_follows_the_level_not_the_adapter():
    """kimi — plan 은 벤더가 걸고(경고 없음) edits 는 프롬프트의 부탁이다(경고)."""
    assert not any("only a request" in w for w in _warnings({"model": {"id": "kimi"}, "permission": "plan"}))
    assert any("only a request" in w for w in _warnings({"model": {"id": "kimi"}, "permission": "edits"}))


def test_restricted_permission_on_an_enforcing_adapter_does_not_warn():
    ws = _warnings({"model": {"id": "claude-code"}, "permission": "plan"})
    assert not any("only a request" in w for w in ws), ws


def test_full_permission_never_warns():
    ws = _warnings({"model": {"id": "kimi"}, "permission": "full"})
    assert not any("only a request" in w for w in ws), ws
