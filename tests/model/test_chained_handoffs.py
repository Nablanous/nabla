"""담당 인계 사슬 A → B → C (D741 · 감사 B04 P1) — 모든 시각이 같은 초여도 사슬은 언제나 지금 담당을 넘기고, 시작 승인을 기다리는 담당은 하나다.

옛 길의 두 구멍을 잰다: (1) 승인 대기가 아니라 이미 끝난 Task 를 넘기면 넘긴 곳(`handed_off_to`)을 남기지 않았고, (2) 사슬의 지금 Task 를
갱신 시각 → id 내림차순으로 골랐다. 인계마다 뿌리의 배정 이력이 늘어 뿌리의 갱신 시각이 새 자식의 만든 시각과 같은 초가 되므로, 해시 id 가 큰 뿌리가
동점을 이겨 앞 담당(A)이 다시 골렸고 두 번째 인계가 A 아래에 자식을 하나 더 달아 B 와 함께 시작 승인이 둘 기다렸다. 자동 적용(D741)은 한 초 안에
사슬을 잇는다. 그래서 뿌리 id 를 해시의 가장 큰 값(`task_fff…`)으로 두고 시계를 한 초에 묶는다 - 옛 길이면 이 시험이 빨개진다. 모델 호출 0.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import re

import pytest

from backend import handoff_packs, roster, storage, tasks

SECOND = "2026-12-12T09:00:00Z"
ROOT = "task_" + "f" * 32
AGENTS = (("codex-worker", "codex"), ("claude-worker", "claude"), ("kimi-worker", "codex"))


class _NoStart:
    """실행 인계는 아무것도 돌리지 않는다 - 부르면 시험이 깨진다."""

    async def start_run(self, *args, **kwargs):
        raise AssertionError("a handoff must never start a run")

    def view(self, run_id):
        return None

    def run_state(self, run_id):
        return None


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)
    monkeypatch.setattr(tasks, "_now", lambda: SECOND)           # 사슬 전체가 한 초 안에서 일어난다
    tasks.put_connection("conn-req", {"kind": "local", "service": "other", "can": {"handoffs": True, "delegate": True},
                                      "allow": {"agents": [a for a, _ in AGENTS], "max_permission": "plan"}})
    folder = roster.roster_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for agent_id, model in AGENTS:
        (folder / f"{agent_id}.json").write_text(json.dumps({"id": agent_id, "name": agent_id.replace("-", " ").title(), "runtime": "cli",
                                                             "engine": {"model_id": model}}), encoding="utf-8")
    return tmp_path


def _root(status="completed"):
    doc = {"schema": 1, "id": ROOT, "connection": "conn-req", "service": "other", "request_id": "req-root", "assignee": {"agent_id": "codex-worker"},
           "brief": {"task": "Ship the parser", "context": "", "completion_criteria": []}, "workspace_ref": None, "workspace": None,
           "permission": "plan", "origin": None, "source": {"kind": "chat"}, "parent_task": None,
           "approval": {"state": "approved" if status != "requested" else "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
           "runs": [], "status": status, "result": {"summary": "", "run_status": status}, "created_at": SECOND, "updated_at": SECOND}
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    (tasks.tasks_dir() / f"{ROOT}.json").write_text(json.dumps(doc), encoding="utf-8")


def _snapshot():
    return {p.name: p.read_bytes() for p in sorted(tasks.tasks_dir().glob("task_*.json"))}


def _hand_off(service, target: str) -> dict:
    """주인이 낸 실행 인계 제안을 Inbox 의 Accept 와 같은 길로 받아들인다 - 제안은 사슬의 아무 Task 가 아니라 뿌리를 가리킨다."""
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": f"req-{target}", "ref": ROOT, "handoff_type": "hand_off_execution",
        "target_executor": {"kind": "agent", "id": target},
        "goal": "Keep the parser moving", "completed": ["Parser draft"], "remaining": ["Tests"]})
    res = asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept", task_service=service))
    assert res["handoff"]["status"] == "accepted", res
    return res["effect"]


@pytest.mark.parametrize("first_status", ["completed", "requested"])
def test_a_same_second_chain_always_hands_off_the_current_task_and_leaves_one_waiting_approval(world, first_status):
    """A(끝남 또는 승인 대기) → B → C → D 가 같은 초에 일어나도 매번 지금 담당을 넘기고, 넘긴 Task 마다 넘긴 곳이 남으며, 시작 승인은 마지막 하나만 기다린다."""
    _root(first_status)
    service = tasks.TaskService(_NoStart())

    first = _hand_off(service, "claude-worker")
    b = first["handed_off_task_id"]
    second = _hand_off(service, "kimi-worker")
    c = second["handed_off_task_id"]
    assert (first["from_task_id"], second["from_task_id"]) == (ROOT, b)          # 두 번째 인계는 뿌리가 아니라 B 를 넘겼다

    root, bdoc, cdoc = (tasks.read_task(t) for t in (ROOT, b, c))
    assert root["handed_off_to"] == b and root["status"] == ("completed" if first_status == "completed" else "withdrawn")
    assert bdoc["handed_off_to"] == c and bdoc["status"] == "withdrawn" and bdoc["parent_task"] == ROOT
    assert cdoc["parent_task"] == b and cdoc["status"] == "requested" and cdoc["start_approval"] is True
    assert cdoc["assignee"] == {"agent_id": "kimi-worker"}

    chain = tasks._chain_tasks(ROOT)
    assert {t["created_at"] for t in chain} == {SECOND} and {t["updated_at"] for t in chain} == {SECOND}     # 정말 한 초다
    assert [t["id"] for t in chain if tasks._pending(t)] == [c]                     # 시작 승인을 기다리는 담당은 하나
    for order in itertools.permutations(chain):                                     # 파일을 읽은 차례와 상관없다
        assert handoff_packs._current_task_in_chain(ROOT, list(order))["id"] == c
    history = [e for e in tasks.assignment_history_of(root) if e.get("role") == "assignee"]
    assert [e["task_id"] for e in history] == [b, c]

    # 처음 담당에게 되돌려 넘겨도(A 의 에이전트) 지금 담당 C 에서 넘기고, 여전히 하나만 기다린다
    third = _hand_off(service, "codex-worker")
    d = third["handed_off_task_id"]
    assert third["from_task_id"] == c and tasks.read_task(c)["handed_off_to"] == d
    assert [t["id"] for t in tasks._chain_tasks(ROOT) if tasks._pending(t)] == [d]
    from backend.memory.models import Caller

    pack = handoff_packs.build_task_pack(ROOT, caller=Caller(kind="human"), include_checkpoints=False, include_memory=False)
    assert pack["task"]["task_id"] == d and (pack["executor"] or {}).get("id") == "codex-worker", pack          # 이어받기 꾸러미도 지금 담당을 가리킨다


def test_a_finished_task_records_its_handoff_and_cannot_be_handed_off_or_continued_twice(world):
    """끝난 Task 는 상태를 그대로 두고 넘긴 곳을 남긴다. 같은 인계를 다시 보내면 같은 자식이고, 다른 담당에게 다시 넘기거나 후속을 달면 409 - 아무것도 쓰지 않는다."""
    _root("completed")
    service = tasks.TaskService(_NoStart())
    to_claude = {"assignee": {"kind": "agent", "id": "claude-worker"}}
    out = asyncio.run(service.hand_off(ROOT, to_claude))
    b = out["task"]["id"]
    assert out["from"]["handed_off_to"] == b and out["from"]["status"] == "completed"
    assert asyncio.run(service.hand_off(ROOT, to_claude))["task"]["id"] == b       # 다시 보내도 같은 자식 하나
    before = _snapshot()
    assert len(before) == 2
    with pytest.raises(tasks.Conflict, match=re.escape(tasks.ALREADY_HANDED_OFF)):
        asyncio.run(service.hand_off(ROOT, {"assignee": {"kind": "agent", "id": "kimi-worker"}}))
    with pytest.raises(tasks.Conflict, match=re.escape(tasks.HANDED_OFF_NO_FOLLOW_UP)):
        asyncio.run(service.follow_up(ROOT, {"connection": "conn-req", "request_id": "f-1", "message": "Continue"}))
    assert _snapshot() == before


def test_an_old_handoff_record_is_backfilled_when_the_same_handoff_is_sent_again(world):
    """이 칸을 남기지 않던 때의 기록(끝난 부모 · 인계 자식 · 부모에 `handed_off_to` 없음) - 같은 인계를 다시 보내면 새 자식 없이 칸만 채운다."""
    _root("completed")
    service = tasks.TaskService(_NoStart())
    out = asyncio.run(service.hand_off(ROOT, {"assignee": {"kind": "agent", "id": "claude-worker"}}))
    b = out["task"]["id"]
    legacy = tasks.read_task(ROOT)
    legacy.pop("handed_off_to")
    (tasks.tasks_dir() / f"{ROOT}.json").write_text(json.dumps(legacy), encoding="utf-8")
    assert handoff_packs._current_task_in_chain(ROOT, tasks._chain_tasks(ROOT))["id"] == b          # 칸이 없어도 인계 자식으로 읽는다
    again = asyncio.run(service.hand_off(ROOT, {"assignee": {"kind": "agent", "id": "claude-worker"}}))
    assert again["task"]["id"] == b and tasks.read_task(ROOT)["handed_off_to"] == b and len(_snapshot()) == 2


def test_the_current_task_follows_the_chain_not_the_clock_or_the_id():
    """보드와 같은 차례(만든 시각 → 깊이 → 갱신 시각 → id)에서 넘긴 Task 를 건너뛴 마지막. 뿌리의 갱신 시각이 늦어도 · id 가 커도 · 옛 기록이어도 같다."""
    a = {"id": ROOT, "parent_task": None, "request_id": "req-root", "status": "completed", "created_at": SECOND, "updated_at": SECOND}
    b = {"id": "task_" + "0" * 32, "parent_task": ROOT, "request_id": tasks.HANDOFF_REQUEST_PREFIX + "1" * 32, "status": "withdrawn",
         "created_at": SECOND, "updated_at": SECOND}
    c = {"id": "task_" + "8" * 32, "parent_task": b["id"], "request_id": tasks.HANDOFF_REQUEST_PREFIX + "2" * 32, "status": "requested",
         "created_at": SECOND, "updated_at": SECOND}
    for order in itertools.permutations([a, b, c]):                              # `handed_off_to` 가 하나도 없는 옛 기록
        assert handoff_packs._current_task_in_chain(ROOT, list(order))["id"] == c["id"]
    later_root = {**a, "updated_at": "2026-12-12T09:00:07Z"}                     # 인계가 뿌리의 이력을 늘려 뿌리만 늦게 고쳐졌다
    for order in itertools.permutations([later_root, b, c]):
        assert handoff_packs._current_task_in_chain(ROOT, list(order))["id"] == c["id"]
    follow = {"id": "task_" + "1" * 32, "parent_task": ROOT, "request_id": "req-follow", "status": "requested",
              "created_at": SECOND, "updated_at": SECOND}                         # 같은 초의 후속(인계가 아니다) - 더 깊은 쪽이 지금 Task
    assert handoff_packs._current_task_in_chain(ROOT, [follow, later_root])["id"] == follow["id"]
    marked = [{**a, "handed_off_to": b["id"]}, {**b, "handed_off_to": c["id"]}, c]
    chain = list(marked)
    assert handoff_packs._current_task_in_chain(ROOT, chain)["id"] == c["id"] and chain == marked     # 받은 목록을 고치지 않는다
