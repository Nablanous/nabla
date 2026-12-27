"""같은 주인의 믿는 에이전트의 인수인계(D741) — 연결이 낸 구조화 인수인계가 Inbox 의 Accept 없이 바로 적용되는 길을 진짜 앱(`create_app()`) 위에서 잰다.

지키는 것: 정책이 꺼졌거나 · 받는 쪽이 같은 구역의 믿는 자리가 아니거나 · 보낸 연결이 그 Task 를 맡고 있지 않거나 · 주인이 낸 제안이면 적용하지 않는다(주인이
Inbox 에서 정한다). 적용은 사람의 Accept 와 같은 길(`decide_handoff_async`)이라 도는 Task 의 409 · 관리 책임 revision CAS · 감사 줄이 그대로다. 실행 인계는
비서가 제 사람에게 묻고, 답을 받으면 새 담당이 곧바로 일한다(D763). 답 없이 온 인계(비서가 아닌 연결)는 자식 Task 가 시작 승인을 기다린다. 받는 쪽은 `respond_handoff` 로
이어받거나 거절하고, 보낸 쪽은 언제든 거둔다.
"""
from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import agent_trust, audit, connection_keys, handoff_packs, reports, roster, storage, tasks
from backend.main import RunManager, create_app

TID = "task_" + "1" * 32
OTHER = "task_" + "2" * 32
CONNS = ("conn-alpha", "conn-beta", "conn-gamma", "conn-outsider", "conn-tb")


def human() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def audit_rows(root, kind):
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [{**row, "detail": json.loads(row["detail"]) if isinstance(row.get("detail"), str) else row.get("detail")}
            for row in rows if row["kind"] == kind]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)
    started: list = []

    def fake_start(self, struct, query, mode, **kwargs):
        started.append(kwargs.get("run_id"))
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", fake_start)
    # 실행 인계의 자식 Task 는 원 Task 의 연결로 만든다 - 위임할 수 있는 로컬 연결(개인 비서 연결은 위임하지 않는다)이어야 사람의 Accept 도 정책도 적용한다
    tasks.put_connection("conn-req", {"kind": "local", "service": "other", "can": {"handoffs": True, "delegate": True},
                                      "allow": {"agents": ["codex-worker", "claude-worker"], "max_permission": "plan"}})
    for cid in ("conn-alpha", "conn-beta", "conn-outsider"):
        tasks.put_connection(cid, {"kind": "personal", "service": "other", "can": {"handoffs": True}})
    tasks.put_connection("conn-gamma", {"kind": "personal", "service": "other", "can": {"handoffs": False, "report": True}})
    tasks.put_connection("conn-tb", {"kind": "personal", "service": "other", "tenant": "tenant-b", "can": {"handoffs": True}})
    for aid, name, conn in (("alpha", "Alpha", "conn-alpha"), ("beta", "Beta", "conn-beta"), ("gamma", "Gamma", "conn-gamma"),
                            ("tb", "Tenant B", "conn-tb")):
        reports.put_agent(aid, {"name": name, "service": "other", "connection": conn}, now=reports.utc_now())
    roster_dir = roster.roster_dir()
    roster_dir.mkdir(parents=True, exist_ok=True)
    for agent_id, name, model in (("codex-worker", "Codex Worker", "codex"), ("claude-worker", "Claude Worker", "claude")):
        (roster_dir / f"{agent_id}.json").write_text(
            json.dumps({"id": agent_id, "name": name, "runtime": "cli", "engine": {"model_id": model}}), encoding="utf-8")
    with TestClient(create_app()) as client:
        keys = {}
        for cid in CONNS:
            res = client.post(f"/api/connections/{cid}/key", headers=human())
            assert res.status_code == 200, res.text
            keys[cid] = res.json()["key"]
        yield SimpleNamespace(client=client, keys=keys, root=tmp_path, started=started)


def make_task(tid=TID, *, status="completed", manager="alpha", participants=None, connection="conn-alpha") -> str:
    now = "2026-12-12T09:00:00Z"
    who = {"kind": "personal_agent", "id": manager, "name": manager.title()}
    doc = {"id": tid, "status": status, "connection": connection, "permission": "plan",
           "brief": {"task": "Ship the release notes", "context": "Trusted handoff test"},
           "manager": who, "manager_version": 1, "assignee": {"agent_id": "codex-worker"},
           "assignment_history": [{"at": now, "role": "manager", "action": "assigned", "from": None, "to": who,
                                   "by": {"kind": "human", "id": "owner"}}],
           "created_at": now, "updated_at": now, "runs": []}
    if participants is not None:
        doc["participants"] = participants
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    (tasks.tasks_dir() / f"{tid}.json").write_text(json.dumps(doc), encoding="utf-8")
    return tasks.manager_revision_of(doc)


def set_status(tid, status):
    doc = tasks.read_task(tid)
    doc["status"] = status
    (tasks.tasks_dir() / f"{tid}.json").write_text(json.dumps(doc), encoding="utf-8")


def transfer(rev, *, to="beta", request_id="t-1", tid=TID):
    return {"request_id": request_id, "ref": tid, "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": to}, "base_manager_revision": rev,
            "goal": f"{to.title()} takes over the release notes", "completed": ["Drafted the notes"], "remaining": ["Publish them"]}


def submit(world, conn, body):
    return world.client.post(f"/api/connections/{conn}/handoffs", headers={connection_keys.HEADER: world.keys[conn]}, json=body)


def respond(world, conn, hid, decision, note=None):
    body = {"decision": decision, **({"note": note} if note else {})}
    return world.client.post(f"/api/connections/{conn}/handoffs/{hid}/respond", headers={connection_keys.HEADER: world.keys[conn]}, json=body)


def status_of(hid):
    return handoff_packs.owner_get_pack(handoff_id=hid)["handoff"]["status"]


def unreadable_policy(world):
    """정책 파일을 못 읽는 꼴로 둔다 - 인계는 D750 로 늘 켜짐이고, 믿는 짝 사이의 인계가 주인을 기다리는 정책 판은 이것(fail-closed)뿐이다."""
    path = world.root / "config" / "agent-trust.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{", encoding="utf-8")


# ── 바로 적용 ────────────────────────────────────────────────────────────────────────────────
def test_a_trusted_transfer_applies_at_once_through_the_inbox_path_with_full_audit(world):
    rev = make_task()
    res = submit(world, "conn-alpha", transfer(rev))
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["status"] == "accepted" and out["auto_applied"] is True
    assert out["auto_apply"] == {"applied": True, "note": handoff_packs.AUTO_APPLIED_NOTE}
    assert out["effect"]["manager"]["id"] == "beta" and out["effect"]["previous_manager"]["id"] == "alpha"
    doc = tasks.read_task(TID)
    assert doc["manager"]["id"] == "beta" and tasks.manager_revision_of(doc) != rev
    last = tasks.assignment_history_of(doc)[-1]
    assert last["by"] == {"kind": "system", "id": agent_trust.POLICY_ACTOR} and last["handoff_id"] == out["handoff_id"]
    # 감사는 사람의 Accept 와 같은 줄이고, 자동이라는 표지와 낸 연결이 붙는다
    submitted = audit_rows(world.root, "handoff_pack_submitted")
    accepted = audit_rows(world.root, "handoff_pack_accepted")
    assert len(submitted) == 1 and len(accepted) == 1
    assert accepted[0]["actor"] == {"type": "system", "id": agent_trust.POLICY_ACTOR}
    assert accepted[0]["detail"]["auto"] is True and accepted[0]["detail"]["submitted_by"] == "conn-alpha"
    assert accepted[0]["detail"]["policy"] == agent_trust.POLICY_NAME and accepted[0]["detail"]["handoff_id"] == out["handoff_id"]
    # 같은 요청을 다시 보내면 처음 제안이 돌아오고 두 번 적용하지 않는다
    again = submit(world, "conn-alpha", transfer(rev))
    assert again.status_code == 200 and again.json()["handoff_id"] == out["handoff_id"] and "auto_apply" not in again.json()


def test_a_stored_off_from_an_older_build_does_not_hold_a_trusted_transfer_back(world):
    # D750 - 인계는 늘 켜짐이다. 예전 판이 저장한 `auto_handoffs: false` 는 읽는 자리에서 무시하고 원본에는 그대로 둔다
    path = world.root / "config" / "agent-trust.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "auto_handoffs": False, "open_messages": True}), encoding="utf-8")
    assert world.client.get("/api/agent-trust", headers=human()).json()["auto_handoffs"] is True
    rev = make_task()
    out = submit(world, "conn-alpha", transfer(rev)).json()
    assert out["status"] == "accepted" and out["auto_applied"] is True
    assert tasks.read_task(TID)["manager"]["id"] == "beta"
    assert json.loads(path.read_text(encoding="utf-8"))["auto_handoffs"] is False
    assert len(audit_rows(world.root, "handoff_pack_accepted")) == 1
    # 이어받은 쪽은 곧바로 재개 꾸러미를 읽는다
    pack = world.client.get("/api/connections/conn-beta/handoffs", params={"ref": TID}, headers={connection_keys.HEADER: world.keys["conn-beta"]})
    assert pack.status_code == 200, pack.text
    assert pack.json()["task_pack"]["manager"]["id"] == "beta"
    assert world.started == []


def test_a_running_task_is_not_interrupted_and_the_recipient_takes_over_after_the_run(world):
    rev = make_task(status="running")
    out = submit(world, "conn-alpha", transfer(rev)).json()
    assert out["status"] == "proposed" and out["auto_apply"]["applied"] is False
    assert out["auto_apply"]["reason"] == agent_trust.TASK_RUNNING
    assert tasks.read_task(TID)["manager"]["id"] == "alpha" and status_of(out["handoff_id"]) == "proposed"
    deferred = audit_rows(world.root, "handoff_pack_auto_deferred")
    assert [r["detail"]["reason"] for r in deferred] == [agent_trust.TASK_RUNNING]
    assert deferred[0]["actor"] == {"type": "system", "id": agent_trust.POLICY_ACTOR}
    assert audit_rows(world.root, "handoff_pack_accepted") == []
    # 받는 쪽이 지금 받아들여도 409 그대로다(사람의 Accept 와 같다)
    busy = respond(world, "conn-beta", out["handoff_id"], "accept")
    assert busy.status_code == 409, busy.text
    assert status_of(out["handoff_id"]) == "proposed"
    # run 이 끝나면 받는 쪽이 이어받는다 - 행위자는 그 연결이다
    set_status(TID, "completed")
    took = respond(world, "conn-beta", out["handoff_id"], "accept")
    assert took.status_code == 200, took.text
    view = took.json()["handoff"]
    assert view["status"] == "accepted" and view["decided_via"] == "recipient"
    doc = tasks.read_task(TID)
    assert doc["manager"]["id"] == "beta"
    assert tasks.assignment_history_of(doc)[-1]["by"] == {"kind": "connection", "id": "conn-beta"}
    accepted = audit_rows(world.root, "handoff_pack_accepted")
    assert [r["actor"] for r in accepted] == [{"type": "connection", "id": "conn-beta"}]
    assert accepted[0]["detail"]["via"] == "recipient"


def test_a_stale_manager_revision_is_never_overwritten(world):
    rev = make_task()
    # 제출 때 낡은 revision 은 지금처럼 409 와 지금 revision 이다
    stale = submit(world, "conn-alpha", transfer("9" * 16, request_id="t-stale"))
    assert stale.status_code == 409 and stale.json()["manager_revision"] == rev
    # 제출과 적용 사이에 관리 책임이 바뀌면(경합) 적용하지 않고 제안으로 남긴다
    view, created = handoff_packs.submit_pack(tasks.get_connection("conn-alpha"), transfer(rev, request_id="t-race"))
    assert created and view["status"] == "proposed"
    doc = tasks.read_task(TID)
    doc["manager_version"] = 2
    (tasks.tasks_dir() / f"{TID}.json").write_text(json.dumps(doc), encoding="utf-8")
    moved = tasks.manager_revision_of(tasks.read_task(TID))
    assert moved != rev
    out = asyncio.run(handoff_packs.auto_apply_async(view, tasks.get_connection("conn-alpha")))
    assert out["auto_apply"]["applied"] is False and out["auto_apply"]["reason"] == agent_trust.STALE_REVISION
    assert out["auto_apply"]["manager_revision"] == moved
    assert status_of(view["handoff_id"]) == "proposed" and tasks.read_task(TID)["manager"]["id"] == "alpha"
    assert [r["detail"]["reason"] for r in audit_rows(world.root, "handoff_pack_auto_deferred")] == [agent_trust.STALE_REVISION]


def not_an_assistant(conn_id: str) -> None:
    """주인이 "비서가 아니다" 라고 적은 연결 - 물을 대화가 없어서, 맡긴 일은 주인의 시작 승인을 기다린다."""
    tasks.put_connection(conn_id, {**tasks.get_connection(conn_id), "personal_assistant": False})


EXECUTION = {"request_id": "x-1", "ref": TID, "handoff_type": "hand_off_execution", "target_executor": {"kind": "agent", "id": "claude-worker"},
             "goal": "Run the final checks", "completed": ["Wrote it"], "remaining": ["Check it"]}


def test_an_assistant_asks_before_it_hands_the_work_over_and_then_the_new_agent_starts_at_once(world):
    make_task(connection="conn-req")
    asked = submit(world, "conn-alpha", EXECUTION).json()
    assert asked["status"] == "confirmation_required" and asked["question"] == 'May I hand this task over to Claude Worker? Task: "Run the final checks".', asked
    assert tasks.read_task(TID)["status"] == "completed" and "handed_off_to" not in tasks.read_task(TID) and world.started == []

    out = submit(world, "conn-alpha", {**EXECUTION, "confirmation_id": asked["confirmation_id"]}).json()
    assert out["status"] == "accepted" and out["auto_apply"] == {"applied": True, "note": handoff_packs.HANDED_OFF_NOTES[True]}, out
    assert out["effect"]["auto_executed"] is True and out["effect"]["start_approval"] is False
    child = tasks.read_task(out["effect"]["handed_off_task_id"])
    assert child["status"] == "running" and child["parent_task"] == TID and child["assignee"] == {"agent_id": "claude-worker"}
    assert [entry["run_id"] for entry in child["runs"]] == world.started and len(world.started) == 1


@pytest.mark.parametrize(("status", "note"), [(409, handoff_packs.HANDED_OFF_NOTES[False]), (429, handoff_packs.HANDED_OFF_QUEUED)])
def test_a_hand_over_whose_start_is_refused_keeps_the_work_waiting(world, monkeypatch, status, note):
    """폴더가 쓰이는 중이면 까닭과 함께 주인을 기다리고, 이 PC 가 바쁘면(429) 자리가 나기를 기다린다 - 허락은 이미 받았다."""
    def refuse(self, struct, query, mode, **kwargs):
        kwargs["reservation"].release()
        raise HTTPException(status, "Not now")

    monkeypatch.setattr(RunManager, "start", refuse)
    make_task(connection="conn-req")
    asked = submit(world, "conn-alpha", EXECUTION).json()
    out = submit(world, "conn-alpha", {**EXECUTION, "confirmation_id": asked["confirmation_id"]}).json()
    assert out["status"] == "accepted" and out["auto_apply"]["note"] == note, out
    child = tasks.read_task(out["effect"]["handed_off_task_id"])
    assert child["status"] == "requested" and child["runs"] == [] and out["effect"]["start_approval"] is (status == 409)
    assert tasks.waits_for_room(child) is (status == 429) and child.get("start_error", {}).get("status") == (409 if status == 409 else None)


def test_work_handed_over_whose_start_was_refused_still_waits_after_a_restart(world, monkeypatch):
    """원 Task 는 이미 넘어갔다 - 다시 켤 때 자식 Task 를 닫으면 그 일이 아무에게도 남지 않는다."""
    def refuse(self, struct, query, mode, **kwargs):
        kwargs["reservation"].release()
        raise HTTPException(409, "Not now")

    monkeypatch.setattr(RunManager, "start", refuse)
    make_task(connection="conn-req")
    asked = submit(world, "conn-alpha", EXECUTION).json()
    out = submit(world, "conn-alpha", {**EXECUTION, "confirmation_id": asked["confirmation_id"]}).json()
    world.client.portal.call(world.client.app.state.manager.task_service.resume_room_waits)
    child = tasks.read_task(out["effect"]["handed_off_task_id"])
    assert (child["status"], child["approval"]["state"]) == ("requested", "pending") and tasks.read_task(TID)["handed_off_to"] == child["id"]


def test_hand_overs_without_a_question_share_the_limit_of_unfinished_tasks(world):
    make_task(connection="conn-req")
    tasks.set_connection_permission_tier("conn-alpha", "full_access")
    for n in range(tasks.START_APPROVALS_PENDING_MAX):
        make_task("task_" + f"{n + 3:x}" * 32, status="running", connection="conn-req")
        tasks._patch("task_" + f"{n + 3:x}" * 32, lambda cur: cur.update(pa_confirmation={"mode": "full_access"}))
    refused = submit(world, "conn-alpha", EXECUTION)
    assert (refused.status_code, refused.json()["detail"]) == (429, tasks.UNASKED_TASKS_FULL)
    assert world.started == [] and "handed_off_to" not in tasks.read_task(TID)
    set_status("task_" + "3" * 32, "completed")                   # 막힌 인계는 아무것도 남기지 않아서 같은 요청이 그대로 다시 간다
    out = submit(world, "conn-alpha", EXECUTION).json()
    assert out["status"] == "accepted" and len(world.started) == 1, out


def test_a_hand_over_without_an_answer_applies_but_the_child_task_waits_for_start_approval(world):
    make_task(connection="conn-req")
    not_an_assistant("conn-alpha")
    out = submit(world, "conn-alpha", EXECUTION).json()
    assert out["status"] == "accepted" and out["auto_apply"] == {"applied": True, "note": handoff_packs.HANDED_OFF_NOTES[False]}, out
    assert out["effect"]["auto_executed"] is False and out["effect"]["start_approval"] is True
    child = tasks.read_task(out["effect"]["handed_off_task_id"])
    assert child["status"] == "requested" and child["start_approval"] is True and child["parent_task"] == TID
    assert child["assignee"] == {"agent_id": "claude-worker"}
    assert world.started == []


def test_auto_applied_handoffs_chained_in_one_second_move_the_current_task_and_leave_one_waiting_approval(world, monkeypatch):
    """자동 적용은 한 초 안에 A → B → C 를 잇는다(감사 B04 P1). 뿌리 id 가 해시의 가장 큰 값이어도 두 번째 인계는 B 를 넘기고, 시작 승인은 C 하나만 기다린다."""
    root = "task_" + "f" * 32
    make_task(root, connection="conn-req")
    not_an_assistant("conn-alpha")
    monkeypatch.setattr(tasks, "_now", lambda: "2026-12-12T09:00:00Z")

    def execution(request_id, agent):
        res = submit(world, "conn-alpha", {"request_id": request_id, "ref": root, "handoff_type": "hand_off_execution",
                                           "target_executor": {"kind": "agent", "id": agent},
                                           "goal": "Run the final checks", "completed": ["Wrote it"], "remaining": ["Check it"]})
        assert res.status_code == 200, res.text
        out = res.json()
        assert out["status"] == "accepted" and out["auto_apply"]["applied"] is True, out
        return out["effect"]

    first = execution("c-1", "claude-worker")
    second = execution("c-2", "codex-worker")                     # 처음 담당(A 의 에이전트)에게 되돌려도 B 에서 넘긴다
    b, c = first["handed_off_task_id"], second["handed_off_task_id"]
    assert (first["from_task_id"], second["from_task_id"]) == (root, b)
    assert tasks.read_task(root)["handed_off_to"] == b and tasks.read_task(root)["status"] == "completed"
    assert tasks.read_task(b)["handed_off_to"] == c and tasks.read_task(b)["status"] == "withdrawn"
    assert [t["id"] for t in tasks._chain_tasks(root) if tasks._pending(t)] == [c]
    assert world.started == []
    accepted = [row for row in audit_rows(world.root, "handoff_pack_accepted") if row["detail"].get("auto")]
    assert len(accepted) == 2 and all(row["actor"] == {"type": "system", "id": agent_trust.POLICY_ACTOR} for row in accepted)


def test_a_handoff_that_names_no_agent_is_for_the_owner(world):
    """받는 연결도 대상도 없는 제안은 에이전트 사이의 인계가 아니라 주인에게 온 것이다 - 정책이 켜져도 Inbox 에 남고, 보낸 쪽은 거둘 수 있다."""
    make_task(connection="conn-req")
    out = submit(world, "conn-alpha", {"request_id": "n-1", "ref": TID, "goal": "Where the release notes stand",
                                       "completed": ["Drafted the notes"], "remaining": ["Publish them"]}).json()
    assert out["status"] == "proposed" and out["auto_apply"] == {"applied": False, "reason": agent_trust.FOR_OWNER,
                                                                 "note": handoff_packs.AUTO_WAIT_NOTES[agent_trust.FOR_OWNER]}, out
    bare = submit(world, "conn-alpha", {"request_id": "n-2", "goal": "A note with no task", "completed": [], "remaining": []}).json()
    assert bare["status"] == "proposed" and bare["auto_apply"]["reason"] == agent_trust.FOR_OWNER, bare
    withdrawn = respond(world, "conn-alpha", out["handoff_id"], "cancel")
    assert withdrawn.status_code == 200 and withdrawn.json()["handoff"]["status"] == "cancelled", withdrawn.text
    assert audit_rows(world.root, "handoff_pack_accepted") == []


# ── 주인이 정하는 길 ─────────────────────────────────────────────────────────────────────────
def test_untrusted_targets_non_holders_owner_proposals_and_the_off_switch_wait_for_the_owner(world):
    rev = make_task(participants=[{"kind": "personal_agent", "id": "beta", "access": "read"}])
    # 받는 쪽이 인수인계를 켜지 않은 연결의 에이전트다
    gamma = submit(world, "conn-alpha", transfer(rev, to="gamma", request_id="g-1")).json()
    assert gamma["status"] == "proposed" and gamma["auto_apply"]["reason"] == agent_trust.UNTRUSTED
    handoff_packs_cancel = asyncio.run(handoff_packs.decide_handoff_async(gamma["handoff_id"], "cancel"))
    assert handoff_packs_cancel["handoff"]["status"] == "cancelled"
    # 읽기 참여자는 넘기지 못한다 - 맥락 공유를 내도 주인이 정한다
    shared = submit(world, "conn-beta", {"request_id": "s-1", "ref": TID, "handoff_type": "share_context", "to": "conn-outsider",
                                         "goal": "Context for the outsider", "completed": [], "remaining": []})
    assert shared.status_code == 200, shared.text
    assert shared.json()["status"] == "proposed" and shared.json()["auto_apply"]["reason"] == agent_trust.NOT_HOLDER
    # 주인이 낸 제안은 정책이 적용하지 않는다(주인이 이미 정한 사람이다)
    owner = world.client.post("/api/handoffs", headers=human(), json=transfer(rev, request_id="o-1"))
    assert owner.status_code == 200, owner.text
    assert owner.json()["status"] == "proposed" and "auto_apply" not in owner.json()
    asyncio.run(handoff_packs.decide_handoff_async(owner.json()["handoff_id"], "cancel"))
    # 정책 파일을 읽지 못하면(fail-closed) 같은 주인의 믿는 에이전트끼리도 Inbox 다 - 인계가 늘 켜진 뒤(D750) 주인을 기다리는 유일한 정책 판이다
    unreadable_policy(world)
    off = submit(world, "conn-alpha", transfer(rev, request_id="m-1")).json()
    assert off["status"] == "proposed" and off["auto_apply"]["reason"] == agent_trust.MANUAL
    assert tasks.read_task(TID)["manager"]["id"] == "alpha"
    assert audit_rows(world.root, "handoff_pack_accepted") == []


def test_another_tenant_is_never_trusted(world):
    rev = make_task()
    # 다른 구역의 연결은 받는 이(`to`)가 될 수 없다
    cross = submit(world, "conn-alpha", {"request_id": "c-1", "ref": TID, "handoff_type": "share_context", "to": "conn-tb",
                                         "goal": "Context across tenants", "completed": [], "remaining": []})
    assert cross.status_code == 403, cross.text
    # 판정 자체도 구역이 다르면 믿지 않는다 - 다른 구역에 묶인 대상 · 다른 구역에서 온 기록
    alpha = tasks.get_connection("conn-alpha")
    view, _ = handoff_packs.submit_pack(alpha, transfer(rev, request_id="c-2"))
    hid = view["handoff_id"]
    located = handoff_packs._find_pack_folder(hid)
    doc = handoff_packs._DEFAULT_PROVIDER._read(located[1])
    assert agent_trust.handoff_block(doc, alpha) is None
    assert agent_trust.handoff_block({**doc, "target_manager": {"kind": "personal_agent", "id": "tb"}}, alpha) == agent_trust.UNTRUSTED
    assert agent_trust.handoff_block({**doc, "tenant": "tenant-b"}, alpha) == agent_trust.UNTRUSTED
    assert agent_trust.handoff_block({**doc, "to": "conn-tb", "to_since": tasks.get_connection("conn-tb")["created_at"]}, alpha) == agent_trust.UNTRUSTED
    tb = tasks.get_connection("conn-tb")
    assert agent_trust.handoff_block({**doc, "from_connection": "conn-tb", "from_since": tb["created_at"], "tenant": "tenant-b"},
                                     tb) == agent_trust.UNTRUSTED                  # 로컬 Task 의 대상은 다른 구역의 자리가 아니다
    # 같은 구역이라도 철회 · 능력 꺼짐 · 다시 만든 연결은 믿지 않는다
    tasks.set_connection_access("conn-beta", handoffs=False)
    assert agent_trust.handoff_block(doc, alpha) == agent_trust.UNTRUSTED
    tasks.set_connection_access("conn-beta", handoffs=True)
    assert agent_trust.handoff_block(doc, alpha) is None
    assert agent_trust.handoff_block({**doc, "from_since": "1999-01-01T00:00:00Z"}, alpha) == agent_trust.UNTRUSTED


# ── 받는 쪽 · 보낸 쪽의 결정 ───────────────────────────────────────────────────────────────────
def test_respond_lets_the_recipient_decide_and_the_sender_withdraw_and_nobody_else(world):
    rev = make_task(status="running")
    hid = submit(world, "conn-alpha", transfer(rev)).json()["handoff_id"]
    set_status(TID, "completed")
    # 남은 받지 못한다 - 보이지 않거나(404) 받는 쪽이 아니다(403)
    assert respond(world, "conn-outsider", hid, "accept").status_code in (403, 404)
    assert respond(world, "conn-tb", hid, "accept").status_code == 404
    # 보낸 쪽은 받아들이지 못하고, 받는 쪽은 거두지 못한다
    assert respond(world, "conn-alpha", hid, "accept").status_code == 403
    assert respond(world, "conn-beta", hid, "cancel").status_code == 403
    # 정책 파일을 읽지 못하면 받는 쪽의 결정은 주인에게 넘어간다
    unreadable_policy(world)
    owner_decides = respond(world, "conn-beta", hid, "accept")
    assert owner_decides.status_code == 403 and owner_decides.json()["detail"] == handoff_packs.OWNER_DECIDES
    (world.root / "config" / "agent-trust.json").unlink()
    # 받는 쪽의 거절
    declined = respond(world, "conn-beta", hid, "decline", note="Not this week")
    assert declined.status_code == 200, declined.text
    assert declined.json()["handoff"]["status"] == "declined" and declined.json()["handoff"]["decided_via"] == "recipient"
    assert respond(world, "conn-beta", hid, "accept").status_code == 409                 # 끝난 제안은 다시 정하지 않는다
    # 보낸 쪽은 언제든 거둔다
    hid2 = handoff_packs.submit_pack(tasks.get_connection("conn-alpha"), transfer(rev, request_id="t-2"))[0]["handoff_id"]
    withdrawn = respond(world, "conn-alpha", hid2, "cancel")
    assert withdrawn.status_code == 200 and withdrawn.json()["handoff"]["decided_via"] == "submitter"
    assert [r["actor"] for r in audit_rows(world.root, "handoff_pack_declined")] == [{"type": "connection", "id": "conn-beta"}]
    assert [r["actor"] for r in audit_rows(world.root, "handoff_pack_cancelled")] == [{"type": "connection", "id": "conn-alpha"}]
    # 보낸 쪽이 Task 를 더 맡지 않으면 받는 쪽도 받아들이지 못한다(주인이 정한다)
    hid3 = handoff_packs.submit_pack(tasks.get_connection("conn-alpha"), transfer(rev, request_id="t-3"))[0]["handoff_id"]
    doc = tasks.read_task(TID)
    doc["manager"] = {"kind": "personal_agent", "id": "gamma", "name": "Gamma"}
    (tasks.tasks_dir() / f"{TID}.json").write_text(json.dumps(doc), encoding="utf-8")
    lost = respond(world, "conn-beta", hid3, "accept")
    assert lost.status_code == 403 and lost.json()["detail"] == handoff_packs.OWNER_DECIDES
    # 몸은 decision 과 note 뿐이다
    bad = world.client.post(f"/api/connections/conn-beta/handoffs/{hid3}/respond", headers={connection_keys.HEADER: world.keys["conn-beta"]},
                            json={"decision": "accept", "base_manager_revision": rev})
    assert bad.status_code == 400
