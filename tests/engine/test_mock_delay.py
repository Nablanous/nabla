"""MockAdapter 의 `NABLA_MOCK_DELAY`(S2 build-home, 2026-09-04).

Playwright 의 팀 실행 시나리오는 `NABLA_MOCK=1` backend 를 다른 포트에 띄워 Run 을 누른다. mock 응답이
0.001초면 노드가 `running` 에 머무는 시간이 한 프레임보다 짧아 타일에서 관측이 안 되므로, env 로 초 단위
지연을 준다. 여기서 지키는 것은 둘 — env 가 없으면 **지연이 없다**(pytest 의 mock 실행 시간이 그대로다),
env 가 있으면 최소 그만큼 잔다. 앞의 것은 mock 이 **자려고 한 시간**으로 재고(`_asked_sleeps` — 벽시계 문턱은 바쁜 기계에서
흔들리고 짧은 누수를 못 잡는다), 뒤의 것은 하한이라 기계가 바빠도 틀리지 않으니 벽시계 그대로다.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from backend.executor.adapters.mock import MockAdapter

ENTRY = {"id": "mock-model"}
NODE = {"id": "n1", "output_contract": "prose"}


async def _timed_call(adapter: MockAdapter, tmp_path: Path, clock=time.perf_counter) -> float:
    t0 = clock()
    res = await adapter.call("hello", NODE, tmp_path)
    assert res.ok
    return clock() - t0


def _asked_sleeps(monkeypatch) -> list[float]:
    """`asyncio.sleep` 을 **요청만 적는** 가짜로 바꾼다 — 논리 시계(2026-09-27).

    "지연이 없다" 를 예전엔 벽시계 문턱(`elapsed < 0.2`)으로 쟀다. 기계가 바쁘면 지연이 없어도 0.2초를 넘겨 빨개지고, 문턱보다
    짧은 지연(예 기본값이 0.05 로 샌 것)은 초록으로 지나갔다. 여기서는 mock 이 잠들려고 한 시간을 그대로 센다 — 잠들지 않으니
    기계 부하와 무관하다. 0 은 양보일 뿐 지연이 아니라 세지 않는다.
    """
    asked: list[float] = []
    real_sleep = asyncio.sleep

    async def fake(delay, result=None):
        asked.append(delay)
        return await real_sleep(0, result)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return asked


def _call(tmp_path: Path) -> None:
    res = asyncio.run(MockAdapter(ENTRY).call("hello", NODE, tmp_path))
    assert res.ok


def test_no_env_means_no_delay(monkeypatch, tmp_path):
    monkeypatch.delenv("NABLA_MOCK_DELAY", raising=False)
    asked = _asked_sleeps(monkeypatch)
    _call(tmp_path)
    assert [d for d in asked if d] == [], f"env 없이 {asked} 만큼 자려 했다 — 지연이 새어 들어왔다"


def test_env_delay_is_honored(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_MOCK_DELAY", "0.15")
    # asyncio 는 타이머를 **자기 시계(monotonic)의 해상도만큼 일찍** 깨울 수 있다 — `_run_once` 가
    # `end_time = time() + clock_resolution` 보다 이른 타이머를 준비된 것으로 본다(Windows 3.12 는 GetTickCount64,
    # 15.625ms). 예전엔 벽시계(perf_counter)로 재고 고정 문턱 0.134 를 걸었는데, 두 시계의 알갱이가 겹치면 그 문턱
    # 아래로도 떨어질 수 있었다(2026-09-04 실측 최악 0.135s — 여유가 1ms 였다). 같은 시계로 재면 하한이 asyncio 의
    # 규칙 그대로 보장된다. 재는 것은 "지연이 들어갔는가" 이지 타이머 정밀도가 아니다.
    res = time.get_clock_info("monotonic").resolution
    elapsed = asyncio.run(_timed_call(MockAdapter(ENTRY), tmp_path, clock=time.monotonic))
    assert elapsed >= 0.15 - res - 1e-9, f"NABLA_MOCK_DELAY=0.15 인데 {elapsed:.4f}s 만에 돌아왔다(해상도 {res})"


def test_blank_env_is_zero(monkeypatch, tmp_path):
    """`NABLA_MOCK_DELAY=` 처럼 비워 둔 값은 0 이다 — float('') 로 죽지 않는다."""
    monkeypatch.setenv("NABLA_MOCK_DELAY", "")
    asked = _asked_sleeps(monkeypatch)
    _call(tmp_path)
    assert [d for d in asked if d] == []


def test_watch_mode_streams_the_answer_once(monkeypatch, tmp_path):
    """지연을 켠 관전 모드(S3 console-grid)에서만 답이 `node_output` 조각으로도 흐른다 — env 가 없으면 조각 0.

    headless 노드의 pane(xterm) 은 `node_output` 만 먹는다. mock 이 조각을 안 흘리면 Playwright 의 pane 이
    빈 채로 초록이 된다. 반대로 env 없는 pytest 경로에서 조각이 새면 `test_review3_output_once` 의 셈이 틀어진다.
    """
    async def go(on_progress):
        return await MockAdapter(ENTRY).call("hello", NODE, tmp_path, on_progress=on_progress)

    monkeypatch.setenv("NABLA_MOCK_DELAY", "0.01")
    seen: list[dict] = []
    res = asyncio.run(go(seen.append))
    assert res.ok
    assert [c["kind"] for c in seen] == ["text"] and seen[0]["text"] == res.text and seen[0]["node"] == "n1"
    monkeypatch.delenv("NABLA_MOCK_DELAY", raising=False)
    quiet: list[dict] = []
    asyncio.run(go(quiet.append))
    assert quiet == []
