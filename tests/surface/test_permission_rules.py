"""실행 권한 파생 규칙 한 곳(backend/permissions.py) — 감사 S-8.

같은 규칙이 다섯 벌이었고 노드 대화의 것만 달랐다: `spec.permission or run.permission or "edits"` 라서 상속 노드
(D111: 명시 없으면 edits)를 `full` 로 올렸다 — 러너는 edits 로 돌렸고 그 값을 레코드에 남겼는데 안 읽었다.
"""
from __future__ import annotations

import asyncio

import pytest

from backend import node_chat, permissions
from backend.executor.adapters.base import AdapterResult


@pytest.mark.parametrize("permission, plan, want", [
    (None, False, "full"), (None, True, "plan"), ("edits", True, "edits"), ("plan", False, "plan"),
])
def test_from_request(permission, plan, want):
    assert permissions.from_request(permission, plan) == want


@pytest.mark.parametrize("bad", ["", "admin", "FULL"])
def test_unknown_values_are_refused_not_widened(bad):
    with pytest.raises(permissions.UnknownPermission):
        permissions.from_request(bad)


@pytest.mark.parametrize("run, want", [
    ({"permission": "edits", "plan_mode": True}, "edits"),     # permission 이 정본
    ({"plan_mode": True}, "plan"),                              # 옛 run — 키 부재와 false 는 다르다
    ({"plan_mode": False}, "full"),
    ({}, "full"),
])
def test_of_run(run, want):
    assert permissions.of_run(run) == want


@pytest.mark.parametrize("spec, run, want", [
    ({"harness_mode": "inherit"}, {"permission": "full"}, "edits"),                      # D111 기본 — full 로 안 올린다
    ({"harness_mode": "inherit"}, {"permission": "plan"}, "plan"),
    ({"harness_mode": "inherit", "permission": "full"}, {"permission": "edits"}, "full"),  # 노드 명시
    ({}, {"plan_mode": True}, "plan"),                                                   # 옛 계획 모드 run
    ({}, {"permission": "edits"}, "edits"),
    # plan run 은 천장이다(D119) — 명시한 쓰기 권한도 plan. 예전엔 노드 명시가 이겨 full·edits 로 말을 걸었다
    ({"permission": "full"}, {"permission": "plan"}, "plan"),
    ({"harness_mode": "inherit", "permission": "edits"}, {"plan_mode": True}, "plan"),   # 옛 계획 모드 run 도 같다
])
def test_for_node_chat(spec, run, want):
    assert permissions.for_node_chat(spec, run) == want


def test_node_chat_gives_an_inherit_node_what_the_runner_gave_it(tmp_path, monkeypatch):
    """감사 재현 그대로 — full run 의 상속 노드(러너는 D111 대로 edits 로 돌렸다)에 말을 걸면 어댑터가 받는 권한.

    레코드는 **러너가 실제로 쓰는 모양**이다 — `permission` 키가 없다(2차 감사 V2-S-6: 옛 테스트는 러너가 안 만드는 키를
    지어내 "레코드 우선" 갈래를 쟀다)."""
    from backend import storage

    monkeypatch.setattr(storage, "list_models", lambda: [{"id": "fake", "interface": "cli"}])
    seen: dict = {}

    class Fake:
        supports_session = False

        async def call(self, prompt, spec, ws, **kw):
            seen["permission"] = kw.get("permission")
            return AdapterResult(text="ok", duration=0.01, ok=True)

    run = {"run_id": "r1", "status": "completed", "permission": "full", "run_dir": str(tmp_path),
           "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": "fake"}, "harness_mode": "inherit",
                                              "role_prompt": "x"}]}},
           "node_executions": [{"node": "a", "model": "fake", "output_raw": "prev", "prompt_composed": "q"}]}
    out = asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True, adapter_factory=lambda e: Fake()))
    assert out["ok"] and seen["permission"] == "edits"

    # plan run 은 천장이다(D119) — full 을 명시한 노드에 말을 걸어도 plan 이다. 러너가 그 노드를 plan 으로 돌렸는데
    # 대화가 full 로 이어 가면 계획만 세우라고 시킨 run 의 노드가 대화 한 턴에 파일을 고친다.
    plan_run = {**run, "run_id": "r2", "permission": "plan",
                "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": "fake"}, "permission": "full",
                                                   "role_prompt": "x"}]}}}
    out = asyncio.run(node_chat._node_turn("r2", "a", "hi", run=plan_run, done=True, adapter_factory=lambda e: Fake()))
    assert out["ok"] and seen["permission"] == "plan"
