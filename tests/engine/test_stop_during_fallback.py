"""폴백 후보를 부르는 도중의 사용자 중지는 중지다 — 실패도, 완료도 아니다 (E-2, D116).

주 모델이 실패해 `fallback_models` 로 넘어간 뒤 정지하면, 예전엔 그 결과를 '후보 실패' 로 보고 다음 후보를 찾았고
후보가 없으면 노드를 failed 로 돌렸다. on_node_failure 가 skip 이고 그 노드가 마지막이면 run 이 completed(종료 코드 0)
로 끝났다 — 정지가 완료로 기록되는 길이었다.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import make_runner, node, team


class HangOnFallback(MockAdapter):
    started: list[str] = []

    async def call(self, prompt, node_spec, ws, **kw):
        mid = (node_spec.get("model") or {}).get("id")
        type(self).started.append(mid)
        if mid == "codex":
            await asyncio.Event().wait()          # 정지로 취소될 때까지
        return await super().call(prompt, node_spec, ws, **kw)


def _team(policy: str, fallbacks: list[dict]) -> dict:
    return team([node("a", model={"id": "claude-code", "submodel": "always-fail"}, fallback_models=fallbacks)],
                [], "a", policy={"on_node_failure": policy})


async def _run_and_stop_in_fallback(s, tmp_path):
    r = make_runner(s, tmp_path, factory=lambda e: HangOnFallback(e))
    task = asyncio.create_task(r.run())
    for _ in range(500):
        if "codex" in HangOnFallback.started:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    r.request_stop()
    return await asyncio.wait_for(task, timeout=10)


@pytest.mark.parametrize("policy", ["skip", "abort"])
def test_a_stop_during_the_last_fallback_is_a_stop(tmp_path, policy):
    HangOnFallback.started = []
    out = asyncio.run(_run_and_stop_in_fallback(_team(policy, [{"id": "codex"}]), tmp_path))
    assert out["status"] == "stopped", "정지가 completed/failed 로 기록됐다"
    ex = out["node_executions"][-1]
    assert ex["status"] == "stopped"
    assert out["node_states"]["a"]["state"] == "stopped"


def test_a_stop_during_a_fallback_does_not_try_the_next_candidate(tmp_path):
    HangOnFallback.started = []
    s = _team("skip", [{"id": "codex"}, {"id": "claude-code", "submodel": "claude-sonnet-5"}])
    out = asyncio.run(_run_and_stop_in_fallback(s, tmp_path))
    assert out["status"] == "stopped"
    assert HangOnFallback.started == ["claude-code", "codex"], "정지 뒤에 다음 폴백 후보를 불렀다"
    assert [f["to"] for f in out["model_fallbacks"]] == ["codex"]
