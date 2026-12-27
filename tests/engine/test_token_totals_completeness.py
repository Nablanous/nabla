"""`totals.tokens` 옆에 토큰을 못 받은 호출 수와 완전성 표지를 싣는다 (R-4, 실모델 run 82b3d2feaf65).

PTY·일부 CLI 노드는 토큰 `{}` 를 준다. 합계가 API 노드만 더한 값인데도 정확한 수처럼 보였다(여섯 호출 중 다섯이 `{}`).
tokens 의 기존 모양(`input`·`output`·`total`)은 그대로 두고 추가 필드로만 얹는다.
"""
from __future__ import annotations

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team


def test_all_calls_with_tokens_are_complete(tmp_path):
    out, _ = run(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path)
    t = out["totals"]
    assert set(t["tokens"]) == {"input", "output", "total"}
    assert t["tokens_unknown_calls"] == 0 and t["tokens_complete"] is True


def test_calls_without_tokens_are_counted_and_the_total_is_marked_incomplete(tmp_path):
    class NoTokensForA(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "a":
                return AdapterResult(text="pty-like answer", duration=0.0, tokens={}, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    out, _ = run(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path,
                 factory=lambda e: NoTokensForA(e))
    t = out["totals"]
    assert t["tokens_unknown_calls"] == 1 and t["tokens_complete"] is False
    assert t["tokens"]["total"] > 0, "아는 호출의 합은 그대로 더한다"
