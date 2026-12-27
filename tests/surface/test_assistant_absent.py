"""설계 어시스턴트가 없는 설치(`design_assistant.NO_ASSISTANT`)에서 꼬리표가 있는 옛 run 의 웹 재개 - 비용 문 앞에서 409 다(C1-14 의 웹 재개 몫).

공개판에는 설계 어시스턴트의 모듈이 없다. 그 설치에서 옛 run(`platform_agent` 꼬리표)을 잇는 웹 재개는 이음매의 `check_resume(run, "api")` 이 비용 문보다
먼저 409 로 닫는다 - 시작 문(`spend_gate.admit`, 앱이 `app.state.run_admission` 으로 쥔다)의 스파이가 한 번도 불리지 않고 run 이 시작되지 않는다. 꼬리표가
없는 같은 run 은 같은 길로 시작 문까지 간다(스파이가 살아 있다는 대조). 꼬리표는 불투명 값이라 옛 이름도 같다(불변식 5). 노드 대화 몫은
`test_assistant_absent_node_chat.py` 가 잰다.

이 파일은 설계 어시스턴트의 모듈을 import 하지 않는다 - 어시스턴트가 빠진 판에서도 돈다. 시험마다 이음매의 공급자를 시험 전의 것으로 되돌린다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import design_assistant as seam
from backend import single, spend_gate, storage
from backend.main import RunManager, create_app
from _paths import REPO_ROOT

RUN_ID = "abcdef123456"


@pytest.fixture
def absent():
    """이음매가 어시스턴트 없음을 고른 설치. 먼저 지금 공급자를 한 번 고르게 해(어시스턴트가 있는 판이면 그 import 가 스스로 붙는다) 시험 도중에 덮이지 않게 하고,
    끝에서 그 공급자를 다시 붙인다."""
    original = seam.current()
    seam.register(seam.NO_ASSISTANT)
    try:
        yield seam.NO_ASSISTANT
    finally:
        seam.register(original)
    assert seam.current() is original


@pytest.fixture
def admits(monkeypatch):
    """시작 문의 스파이 - 부른 횟수를 세고 진짜 판정으로 넘긴다. 앱이 만들어질 때 문 함수를 쥐므로 앱보다 먼저 바꾼다."""
    calls = {"admit": 0}
    real_admit = spend_gate.admit

    def admit(**kwargs):
        calls["admit"] += 1
        return real_admit(**kwargs)

    monkeypatch.setattr(spend_gate, "admit", admit)
    return calls


@pytest.fixture
def world(tmp_path, monkeypatch):
    """registry 사본 · mock · 시작 가로채기 위의 끝난(failed) run 하나 - `plant(tag)` 가 그 run.json 을 쓴다."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "kwargs": kwargs})
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    struct = single.solo_structure("claude-code")
    folder = tmp_path / "runs" / "2026-11-04" / f"run_{RUN_ID}"

    def plant(tag):
        folder.mkdir(parents=True, exist_ok=True)
        doc = {"run_id": RUN_ID, "status": "failed", "structure": struct, "query": "design a reviewer", "mode": "chat", "source": "chat"}
        (folder / "run.json").write_text(json.dumps({**doc, "platform_agent": tag} if tag else doc), encoding="utf-8")
        return (folder / "run.json").read_bytes()

    class World:
        pass

    World.started, World.folder, World.plant = started, folder, staticmethod(plant)
    return World


async def _resume():
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.post(f"/api/runs/{RUN_ID}/resume")


@pytest.mark.parametrize("tag", ["del", "nabla"])
async def test_resuming_a_tagged_run_without_an_assistant_is_409_before_the_cost_gate(absent, admits, world, tag):
    before = world.plant(tag)
    response = await _resume()
    assert response.status_code == 409 and response.json()["detail"] == seam.NO_RESUME
    assert admits == {"admit": 0} and world.started == []
    assert (world.folder / "run.json").read_bytes() == before            # 옛 run 은 다시 쓰지 않는다(불변식 5)


async def test_the_same_run_without_a_tag_reaches_the_start_gate(absent, admits, world):
    """대조 - 꼬리표만 뺀 같은 run 은 어시스턴트가 없어도 재개가 시작 문을 지나 시작된다(스파이가 살아 있다)."""
    world.plant(None)
    resumed = await _resume()
    assert resumed.status_code == 200, resumed.text
    assert admits["admit"] == 1 and len(world.started) == 1
