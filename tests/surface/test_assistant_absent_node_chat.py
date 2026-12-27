"""설계 어시스턴트가 없는 설치(`design_assistant.NO_ASSISTANT`)에서 꼬리표가 있는 옛 run 의 노드 대화 - 비용 문 앞에서 409 다(C1-14 의 노드 대화 몫).

공개판에는 설계 어시스턴트의 모듈이 없다. 그 설치에서 옛 run(`platform_agent` 꼬리표)의 노드에 말을 거는 길은 이음매의 `check_resume(run, "node_chat")` 이
비용 문보다 먼저 409 로 닫는다 - 노드 대화의 문(`spend_gate.node_chat_door`)과 시작 문(`spend_gate.admit`)의 스파이가 한 번도 불리지 않는다. 꼬리표가 없는
같은 run 은 같은 길로 노드 대화의 문까지 간다(스파이가 살아 있다는 대조). 꼬리표는 불투명 값이라 옛 이름도 같다(불변식 5). 웹 재개 몫은
`test_assistant_absent.py` 가 잰다.

이 파일은 설계 어시스턴트의 모듈을 import 하지 않는다 - 어시스턴트가 빠진 판에서도 돈다. 시험마다 이음매의 공급자를 시험 전의 것으로 되돌린다.
"""
from __future__ import annotations

import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import design_assistant as seam
from backend import single, spend_gate, storage
from backend.main import create_app
from _paths import REPO_ROOT

RUN_ID = "abcdef123456"
REFUSED_BY_SPY = "refused_by_spy"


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
def doors(monkeypatch):
    """비용 문 둘의 스파이 - 부른 횟수를 센다. 시작 문은 진짜 판정으로 넘기고(앱이 만들어질 때 쥐므로 앱보다 먼저 바꾼다), 노드 대화의 문은 거절로 답해 어댑터를
    부르지 않게 한다."""
    calls = {"admit": 0, "node_chat_door": 0}
    real_admit = spend_gate.admit

    def admit(**kwargs):
        calls["admit"] += 1
        return real_admit(**kwargs)

    def node_chat_door(**_kwargs):
        calls["node_chat_door"] += 1
        return {"action": "refused", "code": REFUSED_BY_SPY, "status": 403, "message": "The spy closed the door", "payload": {}}

    monkeypatch.setattr(spend_gate, "admit", admit)
    monkeypatch.setattr(spend_gate, "node_chat_door", node_chat_door)
    return calls


@pytest.fixture
def world(tmp_path, monkeypatch):
    """registry 사본 · mock 위의 끝난(failed) run 하나 - `plant(tag)` 가 그 run.json 을 쓴다."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    struct = single.solo_structure("claude-code")
    folder = tmp_path / "runs" / "2026-11-04" / f"run_{RUN_ID}"

    def plant(tag):
        folder.mkdir(parents=True, exist_ok=True)
        doc = {"run_id": RUN_ID, "status": "failed", "structure": struct, "query": "design a reviewer", "mode": "chat", "source": "chat"}
        (folder / "run.json").write_text(json.dumps({**doc, "platform_agent": tag} if tag else doc), encoding="utf-8")
        return (folder / "run.json").read_bytes()

    class World:
        node = struct["graph"]["nodes"][0]["id"]

    World.folder, World.plant = folder, staticmethod(plant)
    return World


async def _talk(node):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        return await client.post(f"/api/runs/{RUN_ID}/nodes/{node}/chat", json={"message": "explain"})


@pytest.mark.parametrize("tag", ["del", "nabla"])
async def test_talking_to_a_node_of_a_tagged_run_without_an_assistant_is_409_before_the_cost_gate(absent, doors, world, tag):
    before = world.plant(tag)
    response = await _talk(world.node)
    assert response.status_code == 409 and response.json()["detail"] == seam.NO_RESUME
    assert doors == {"admit": 0, "node_chat_door": 0}
    assert not (world.folder / "events.ndjson").exists()                  # 대화 이벤트도 남기지 않았다
    assert (world.folder / "run.json").read_bytes() == before            # 옛 run 은 다시 쓰지 않는다(불변식 5)


async def test_the_same_run_without_a_tag_reaches_the_node_chat_gate(absent, doors, world):
    """대조 - 꼬리표만 뺀 같은 run 은 어시스턴트가 없어도 노드 대화가 대화의 문을 지난다(스파이가 살아 있다)."""
    world.plant(None)
    talked = await _talk(world.node)
    assert talked.status_code == 200, talked.text
    assert talked.json()["ok"] is False and talked.json()["error"] == REFUSED_BY_SPY and doors["node_chat_door"] == 1
