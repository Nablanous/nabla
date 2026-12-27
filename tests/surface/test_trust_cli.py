"""`nabla trust show | set` 과 `nabla handoffs submit | respond`(D741) — 명령 자체(`cli.main`)가 진짜 서버 앱을 부른다. 전송만 시험이 잇는다(`cli_api.Client`).

켜기(넓히기)는 브라우저 세션만이라 CLI 의 토큰으로는 끄기만 된다 - 서버의 문장이 그대로 보이고 종료 코드는 1 이다. 인수인계의 답은 REST · MCP 와 같은 꼴이다.
"""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from _paths import REPO_ROOT
from backend import agent_trust, cli, cli_api, reports, storage, tasks
from backend.main import RunManager, create_app

TID = "task_" + "3" * 32


@pytest.fixture
def world(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")                      # `nabla` 는 데이터 뿌리의 registry 를 먼저 확인한다
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)
    monkeypatch.setattr(RunManager, "start", lambda self, *a, **kw: (kw["reservation"].release(), kw["run_id"])[1])
    for cid in ("conn-alpha", "conn-beta"):
        tasks.put_connection(cid, {"kind": "personal", "service": "other", "can": {"handoffs": True}})
    for aid, conn in (("alpha", "conn-alpha"), ("beta", "conn-beta")):
        reports.put_agent(aid, {"name": aid.title(), "service": "other", "connection": conn}, now=reports.utc_now())
    with TestClient(create_app()) as client:
        real = cli_api.Client
        monkeypatch.setattr(cli_api, "Client", lambda *a, **kw: real("http://testserver", transport=client._transport))
        yield SimpleNamespace(client=client, root=tmp_path)


def nabla(capsys, *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def make_task(status="completed") -> str:
    now = "2026-12-12T09:00:00Z"
    who = {"kind": "personal_agent", "id": "alpha", "name": "Alpha"}
    doc = {"id": TID, "status": status, "connection": "conn-alpha", "permission": "plan",
           "brief": {"task": "Write the changelog", "context": "CLI test"}, "manager": who, "manager_version": 1,
           "assignment_history": [{"at": now, "role": "manager", "action": "assigned", "from": None, "to": who,
                                   "by": {"kind": "human", "id": "owner"}}],
           "created_at": now, "updated_at": now, "runs": []}
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    (tasks.tasks_dir() / f"{TID}.json").write_text(json.dumps(doc), encoding="utf-8")
    return tasks.manager_revision_of(doc)


def test_trust_show_and_set_and_turning_on_needs_the_browser(world, capsys):
    code, out, _ = nabla(capsys, "trust", "show")
    assert code == 0
    assert out.splitlines() == ["Trusted assistants of the same owner", "  Hand off without asking: always on", "  Message each other: on"]
    code, out, _ = nabla(capsys, "trust", "set", "--messages", "off")
    assert code == 0 and "  Message each other: off" in out and "  Hand off without asking: always on" in out
    assert agent_trust.policy()["open_messages"] is False
    code, out, err = nabla(capsys, "trust", "set", "--messages", "on")
    assert code == 1 and out == "" and agent_trust.TRUST_SESSION_ONLY in err
    assert agent_trust.policy()["open_messages"] is False
    code, out, _ = nabla(capsys, "trust", "show", "--json")
    doc = json.loads(out)
    assert code == 0 and doc["open_messages"] is False and doc["auto_handoffs"] is True and doc["scope"] == "same_owner"
    code, _, err = nabla(capsys, "trust", "set")
    assert code == 2 and "--messages on|off" in err
    # 인계는 D750 로 늘 켜짐이라 고치는 낱말이 없다
    with pytest.raises(SystemExit) as gone:
        nabla(capsys, "trust", "set", "--handoffs", "off")
    assert gone.value.code == 2 and agent_trust.policy()["auto_handoffs"] is True


def test_handoffs_submit_says_applied_and_respond_answers_as_the_connection(world, capsys):
    rev = make_task()
    # 예전 판이 저장한 `auto_handoffs: false` 는 인계를 붙잡지 않는다(D750)
    policy = world.root / "config" / "agent-trust.json"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text(json.dumps({"schema": 1, "auto_handoffs": False, "open_messages": True}), encoding="utf-8")
    code, out, err = nabla(capsys, "handoffs", "submit", "--connection", "conn-alpha", "--request-id", "cli-t-1", "--type", "transfer_manager",
                           "--ref", TID, "--target-manager", "personal_agent:beta", "--base-manager-revision", rev, "--goal", "Beta takes over")
    assert code == 0, err
    assert out.startswith("Applied hpk_") and "(transfer_manager · accepted)" in out
    assert tasks.read_task(TID)["manager"]["id"] == "beta"
    # 정책 파일을 읽지 못하면(fail-closed) 제안으로 남고 까닭이 한 줄 붙는다 - 받는 쪽의 결정도 주인에게 넘어간다
    policy.write_text("{", encoding="utf-8")
    rev2 = tasks.manager_revision_of(tasks.read_task(TID))
    code, out, _ = nabla(capsys, "handoffs", "submit", "--connection", "conn-beta", "--request-id", "cli-t-2", "--type", "transfer_manager",
                         "--ref", TID, "--target-manager", "personal_agent:alpha", "--base-manager-revision", rev2, "--goal", "Back to Alpha", "--json")
    proposed = json.loads(out)
    assert code == 0 and proposed["status"] == "proposed" and proposed["auto_apply"]["reason"] == agent_trust.MANUAL
    hid = proposed["handoff_id"]
    code, _, err = nabla(capsys, "handoffs", "respond", hid, "--accept", "--connection", "conn-alpha")
    assert code == 1 and "Your owner decides this handoff in Nabla" in err
    # 보낸 쪽은 언제든 거둔다
    code, out, _ = nabla(capsys, "handoffs", "respond", hid, "--cancel", "--connection", "conn-beta")
    assert code == 0 and out.strip() == f"{hid}: cancelled"
    code, _, err = nabla(capsys, "handoffs", "respond", hid, "--decline", "--connection", "conn-alpha")
    assert code == 1
