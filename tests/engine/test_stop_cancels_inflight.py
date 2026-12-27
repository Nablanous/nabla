"""중지(request_stop)가 **진행 중인 호출까지** 끊는가.

예전 계약은 '플래그만 세우고 다음 호출 직전에 멈춘다' 였다. 그런데 웹·CLI 채팅의 기본
경로인 단일 모델 턴은 노드가 하나라 '다음 호출'이 없다 — 중지 버튼과 Ctrl-C 가 구조적으로
아무것도 못 멈췄다. 여기서 잠그는 것:

1. 노드 1개짜리 실행도 중지 요청 즉시 끝난다(어댑터가 아직 응답 중이어도).
2. 중지된 실행은 status='stopped' — 'failed'(모델 오류)로 오기록되지 않는다.
3. 중지 후에는 재시도도 모델 폴백도 하지 않는다(중지했는데 다른 모델로 또 과금).
4. 병렬 그룹도 형제 호출까지 함께 끊긴다(고아 인플라이트 없음).
5. 중지가 아닌 상위 취소(서버 종료 등)는 여전히 전파된다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _models import load_models


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


class SlowAdapter(Adapter):
    """응답에 오래 걸리는 어댑터. 취소되면 cancelled 를 남긴다(고아 여부 검증용)."""

    started = 0
    cancelled = 0
    finished = 0

    def __init__(self, model_entry, *, seconds: float = 30.0):
        super().__init__(model_entry)
        self.seconds = seconds

    async def call(self, prompt, node_spec, workspace_dir, **kw) -> AdapterResult:
        SlowAdapter.started += 1
        try:
            await asyncio.sleep(self.seconds)
        except asyncio.CancelledError:
            SlowAdapter.cancelled += 1
            raise
        SlowAdapter.finished += 1
        return AdapterResult(text="늦은 답", duration=self.seconds, ok=True)


@pytest.fixture(autouse=True)
def _reset_counts():
    SlowAdapter.started = SlowAdapter.cancelled = SlowAdapter.finished = 0
    yield


def _struct(nodes: list[str], *, parallel: bool = False) -> dict:
    return {
        "meta": {"id": "stoptest", "name": "stoptest", "status": "testing"},
        "graph": {
            "nodes": [{"id": n, "model": {"id": "claude-code"}, "role_prompt": "일해라",
                       "output_contract": "prose", "retries": 2}
                      for n in nodes],
            "edges": [],
            **({"parallel_groups": [{"id": "g", "nodes": nodes}]} if parallel else {}),
            "final_output": nodes[0],
        },
        "policy": {},
    }


async def _until(pred, timeout: float = 10.0) -> None:
    """고정 대기 대신 조건을 기다린다. 예전엔 0.25초 뒤면 호출이 시작됐다고 가정했는데, 부하(전체 스위트·느린 디스크)
    에서 형제 셋이 다 시작하기 전에 중지가 가면 `started == 3`·`cancelled == 3` 이 드물게 깨졌다."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() > end:
            raise AssertionError("condition never became true")
        await asyncio.sleep(0.01)


async def _run_and_stop(struct, tmp_path, *, started: int = 1, seconds: float = 30.0):
    runner = TeamRunner(
        struct, "질문",
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: SlowAdapter(e, seconds=seconds),
        models=MODELS, timeout_grace=0.0,
    )
    task = asyncio.create_task(runner.run())
    # 중지는 **진행 중인** 호출을 끊는지 재는 것이다 — 호출이 실제로 시작된 뒤에 보낸다
    await _until(lambda: SlowAdapter.started >= started)
    runner.request_stop()
    return await asyncio.wait_for(task, timeout=10)


def test_single_node_turn_stops_immediately(tmp_path):
    """노드 1개(= 채팅 단일 모델 턴)도 중지된다. 30초 호출을 기다리지 않는다."""
    loop_start = asyncio.new_event_loop()
    try:
        run = loop_start.run_until_complete(_run_and_stop(_struct(["solver"]), tmp_path))
    finally:
        loop_start.close()
    assert run["status"] == "stopped", run["status"]
    assert SlowAdapter.started == 1
    assert SlowAdapter.cancelled == 1      # 진행 중이던 호출이 실제로 끊겼다
    assert SlowAdapter.finished == 0       # 30초를 기다리지 않았다


def test_stop_does_not_retry_or_fall_back(tmp_path):
    """중지는 '실패'가 아니다 — retries·fallback_models 로 다시 호출하면 안 된다."""
    struct = _struct(["solver"])
    struct["graph"]["nodes"][0]["fallback_models"] = [{"id": "codex"}]
    loop = asyncio.new_event_loop()
    try:
        run = loop.run_until_complete(_run_and_stop(struct, tmp_path))
    finally:
        loop.close()
    assert run["status"] == "stopped"
    assert SlowAdapter.started == 1, "중지 후 재시도·폴백으로 다시 호출됨"
    assert not run.get("model_fallbacks")


def test_parallel_group_siblings_are_cancelled(tmp_path):
    """병렬 형제도 함께 끊긴다 — run.json 확정 뒤 도는 고아 호출이 없어야 한다."""
    loop = asyncio.new_event_loop()
    try:
        run = loop.run_until_complete(
            _run_and_stop(_struct(["a", "b", "c"], parallel=True), tmp_path, started=3))
    finally:
        loop.close()
    assert run["status"] == "stopped"
    assert SlowAdapter.started == 3
    assert SlowAdapter.cancelled == 3
    assert SlowAdapter.finished == 0


def test_outer_cancel_still_propagates(tmp_path):
    """중지가 아닌 상위 취소(서버 종료 등)는 삼키지 않는다."""
    async def go():
        runner = TeamRunner(
            _struct(["solver"]), "질문",
            registry_dir=REGISTRY, runs_root=tmp_path,
            adapter_factory=lambda e: SlowAdapter(e, seconds=30.0),
            models=MODELS, timeout_grace=0.0,
        )
        task = asyncio.create_task(runner.run())
        await _until(lambda: SlowAdapter.started >= 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(go())
    finally:
        loop.close()


def test_stop_before_call_skips_it(tmp_path):
    """중지 후 시작하려던 호출은 아예 태우지 않는다(중지했는데 새 과금)."""
    runner = TeamRunner(
        _struct(["solver"]), "질문",
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: SlowAdapter(e, seconds=30.0),
        models=MODELS, timeout_grace=0.0,
    )
    runner.request_stop()
    loop = asyncio.new_event_loop()
    try:
        run = loop.run_until_complete(runner.run())
    finally:
        loop.close()
    assert run["status"] == "stopped"
    assert SlowAdapter.started == 0
