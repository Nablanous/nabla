"""Persistent Agent v2 Phase 4 — REST(`/api/handoffs*`) 및 CLI(`nabla handoffs`) 동등성 시험."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import (
    cli,
    handoff_cli,
    handoff_packs,
    reports,
    roster,
    storage,
    tasks,
)
from backend.main import create_app


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)

    tasks.put_connection("conn-req", {
        "kind": "local",
        "service": "other",
        "can": {"handoffs": True, "delegate": True},
        "allow": {"agents": ["codex-worker", "claude-worker"]},
    })
    tasks.put_connection("conn-alpha", {"kind": "personal", "service": "other", "can": {"handoffs": True}})
    tasks.put_connection("conn-beta", {"kind": "personal", "service": "other", "can": {"handoffs": True}})
    reports.put_agent("alpha", {"name": "Alpha", "service": "dot", "connection": "conn-alpha"}, now=reports.utc_now())
    reports.put_agent("beta", {"name": "Beta", "service": "hermes", "connection": "conn-beta"}, now=reports.utc_now())
    roster_dir = roster.roster_dir()
    roster_dir.mkdir(parents=True, exist_ok=True)
    for aid, name, mid in (("codex-worker", "Codex Worker", "codex"), ("claude-worker", "Claude Worker", "claude")):
        (roster_dir / f"{aid}.json").write_text(
            json.dumps({"id": aid, "name": name, "runtime": "cli", "engine": {"model_id": mid}}),
            encoding="utf-8",
        )

    app = create_app()
    token = os.environ["NABLA_API_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        yield SimpleNamespace(root=tmp_path, app=app, client=client, headers=headers)


def _seed_task(task_id: str, *, status: str = "completed", age_minutes: int = 0) -> dict:
    ts = (datetime.now(timezone.utc) - timedelta(minutes=age_minutes)).isoformat(timespec="seconds").replace("+00:00", "Z")
    doc = {
        "id": task_id,
        "status": status,
        "connection": "conn-req",
        "permission": "plan",
        "brief": {"task": "Deliver cross-assistant handoff pack", "context": "REST + CLI parity"},
        "manager": {"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        "manager_version": 1,
        "assignee": {"agent_id": "codex-worker"},
        "assignment_history": [{
            "at": ts,
            "role": "manager",
            "action": "assigned",
            "from": None,
            "to": {"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
            "by": {"kind": "human", "id": "owner"},
        }],
        "created_at": ts,
        "updated_at": ts,
        "runs": [],
    }
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    (tasks.tasks_dir() / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_owner_preview_matches_the_recipient_resolved_when_accepting(env):
    tid = "task_" + "e" * 32
    _seed_task(tid)
    body = {"request_id": "preview-via-connection", "handoff_type": "share_context", "ref": tid,
            "to": "conn-beta", "access": "write", "goal": "Update the checklist", "completed": [], "remaining": []}
    assert env.client.post("/api/handoffs", headers=env.headers, json=body).status_code == 200
    proposal = env.client.get("/api/handoffs?status=proposed", headers=env.headers).json()["handoffs"][0]
    assert proposal["share_target"] == {"kind": "personal_agent", "id": "beta"}
    assert proposal["access"] == "write"
    decided = env.client.post(f"/api/handoffs/{proposal['handoff_id']}/decide", headers=env.headers, json={"decision": "accept"})
    assert decided.json()["effect"]["participant_granted"] == {**proposal["share_target"], "access": "write"}
    assert not env.client.get("/api/handoffs?status=proposed", headers=env.headers).json()["handoffs"]


def test_rest_structured_handoffs_checkpoints_and_silence_flow(env):
    tid = "task_" + "a" * 32
    doc = _seed_task(tid, status="running", age_minutes=30)
    rev1 = tasks.manager_revision_of(doc)

    # Unauthenticated / invalid bearer request is rejected
    assert env.client.get("/api/handoffs", headers={"Authorization": "Bearer invalid"}).status_code == 401

    # Configure silence threshold and verify silent task appears
    cfg_res = env.client.put(
        "/api/handoffs/silence/config",
        json={"enabled": True, "threshold_seconds": 600},
        headers=env.headers,
    )
    assert cfg_res.status_code == 200
    assert cfg_res.json()["threshold_seconds"] == 600

    sil_res = env.client.get("/api/handoffs/silence", headers=env.headers)
    assert sil_res.status_code == 200
    alerts = sil_res.json()["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["ref"] == tid

    # Dismiss silence alert
    dis_res = env.client.post(f"/api/handoffs/silence/{tid}/dismiss", headers=env.headers)
    assert dis_res.status_code == 200
    assert env.client.get("/api/handoffs/silence", headers=env.headers).json()["alerts"] == []

    # Record a step checkpoint via REST
    cp_res = env.client.post(
        f"/api/handoffs/checkpoints/{tid}",
        json={
            "step": "step-1",
            "completed": ["Audited API routes"],
            "current_state": "Ready to transfer manager to Beta",
            "decisions": ["Keep handoffs pull-only"],
            "remaining": ["Finish verification"],
            "blockers": ["Waiting on review"],
            "open_questions": ["Keep threshold 600s?"],
            "model": "gpt-5.4",
            "request_id": "rest-cp-1",
        },
        headers=env.headers,
    )
    assert cp_res.status_code == 200
    assert cp_res.json()["checkpoint"]["step"] == "step-1"

    # List checkpoints via REST
    cp_list = env.client.get(f"/api/handoffs/checkpoints/{tid}", headers=env.headers)
    assert cp_list.status_code == 200
    assert len(cp_list.json()["checkpoints"]) == 1

    # Propose transfer_manager via REST
    sub_res = env.client.post(
        "/api/handoffs",
        json={
            "request_id": "rest-hof-1",
            "ref": tid,
            "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": "beta"},
            "base_manager_revision": rev1,
            "goal": "Transfer management to Beta",
            "completed": ["Audited API routes"],
            "remaining": ["Finish verification"],
        },
        headers=env.headers,
    )
    assert sub_res.status_code == 200
    hid = sub_res.json()["handoff_id"]
    assert sub_res.json()["status"] == "proposed"

    proposal = env.client.get("/api/handoffs?status=proposed", headers=env.headers).json()["handoffs"][0]
    assert proposal["current_manager"]["id"] == "alpha"
    assert proposal["target_manager"]["id"] == "beta"
    assert proposal["current_manager_revision"] == proposal["expected_manager_revision"] == rev1

    # Get one-click resume pack via REST
    pack_res = env.client.get(f"/api/handoffs/pack?ref={tid}", headers=env.headers)
    assert pack_res.status_code == 200
    tpack = pack_res.json()["task_pack"]
    assert tpack["read_only"] is True
    assert tpack["auto_executed"] is False
    assert tpack["manager"]["id"] == "alpha"
    assert tpack["latest_checkpoint"]["step"] == "step-1"
    assert len(tpack["active_handoffs"]) == 1

    # Cannot accept transfer while task is running -> 409
    bad_dec = env.client.post(
        f"/api/handoffs/{hid}/decide",
        json={"decision": "accept"},
        headers=env.headers,
    )
    assert bad_dec.status_code == 409

    # Mark task completed and accept transfer via REST
    cur = tasks.read_task(tid)
    cur["status"] = "completed"
    (tasks.tasks_dir() / f"{tid}.json").write_text(json.dumps(cur), encoding="utf-8")

    ok_dec = env.client.post(
        f"/api/handoffs/{hid}/decide",
        json={"decision": "accept", "note": "Approved in Inbox"},
        headers=env.headers,
    )
    assert ok_dec.status_code == 200
    assert ok_dec.json()["handoff"]["status"] == "accepted"
    assert tasks.manager_of(tasks.read_task(tid))["id"] == "beta"

    # List handoffs filtered by status=accepted
    list_res = env.client.get("/api/handoffs?status=accepted", headers=env.headers)
    assert list_res.status_code == 200
    assert any(h["handoff_id"] == hid for h in list_res.json()["handoffs"])


def test_cli_handoffs_parity_roundtrip(env, capsys):
    tid = "task_" + "b" * 32
    _seed_task(tid, status="completed", age_minutes=5)

    class _TestClientBridge:
        def get(self, path: str):
            r = env.client.get(path, headers=env.headers)
            assert r.status_code < 400, (path, r.status_code, r.text)
            return r.json()

        def post(self, path: str, body: dict | None = None):
            r = env.client.post(path, json=body or {}, headers=env.headers)
            assert r.status_code < 400, (path, r.status_code, r.text)
            return r.json()

        def put(self, path: str, body: dict | None = None):
            r = env.client.put(path, json=body or {}, headers=env.headers)
            assert r.status_code < 400, (path, r.status_code, r.text)
            return r.json()

        def close(self) -> None:
            pass

    bridge = _TestClientBridge()
    parser = argparse.ArgumentParser(prog="nabla")
    sub = parser.add_subparsers(dest="cmd", required=True)
    handoff_cli.add_parsers(sub)

    # 1. checkpoint add
    args = parser.parse_args([
        "handoffs", "checkpoint", "add", tid,
        "--step", "cli-step",
        "--state", "Recorded from CLI",
        "--completed", "Step A",
        "--remaining", "Step B",
        "--json",
    ])
    assert handoff_cli.main(args, client=bridge) == 0
    cp_out = json.loads(capsys.readouterr().out)
    assert cp_out["checkpoint"]["step"] == "cli-step"

    # 2. submit share_context with result_links and embedded checkpoint (REST/MCP/CLI parity including artifacts & actor)
    args = parser.parse_args([
        "handoffs", "submit",
        "--ref", tid,
        "--type", "share_context",
        "--target-agent", "personal_agent:beta",
        "--goal", "Share CLI context with Beta",
        "--completed", "Step A",
        "--remaining", "Step B",
        "--result-link", "Spec=https://example.com/spec",
        "--checkpoint-step", "cli-embed",
        "--checkpoint-state", "Embedded from CLI submit",
        "--checkpoint-artifact", "Design=https://example.com/design",
        "--checkpoint-decision", "Use file-backed store",
        "--checkpoint-actor", "agent:codex-worker:Codex Worker",
        "--checkpoint-model", "gpt-5.4",
        "--json",
    ])
    assert handoff_cli.main(args, client=bridge) == 0
    sub_out = json.loads(capsys.readouterr().out)
    hid = sub_out["handoff_id"]
    assert sub_out["status"] == "proposed"
    assert sub_out["checkpoint_id"].startswith("chk_")
    assert sub_out["result_links"][0]["url"] == "https://example.com/spec"

    # Also seed a second handoff from conn-alpha so --from-connection filtering is genuinely exercised on owner REST
    conn_alpha = tasks.get_connection("conn-alpha")
    alpha_h, _ = handoff_packs.submit_pack(conn_alpha, {
        "request_id": "alpha-from-filter-1",
        "ref": "chat-alpha-filter",
        "goal": "Alpha-only handoff",
        "completed": [],
        "remaining": [],
    })

    # 3. pack (one-click resume package + --from-connection filter on owner REST)
    args = parser.parse_args(["handoffs", "pack", "--ref", tid, "--from-connection", "owner", "--json"])
    assert handoff_cli.main(args, client=bridge) == 0
    pack_out = json.loads(capsys.readouterr().out)
    assert pack_out["task_pack"]["latest_checkpoint"]["step"] == "cli-embed"
    assert pack_out["task_pack"]["latest_checkpoint"]["artifacts"] == [{"title": "Design", "url": "https://example.com/design"}]
    assert pack_out["task_pack"]["latest_checkpoint"]["actor"] == {"kind": "agent", "id": "codex-worker", "name": "Codex Worker"}
    assert "Use file-backed store" in pack_out["resume_summary"]
    assert "Step B" in pack_out["resume_summary"]

    # Owner REST GET /api/handoffs/pack & /api/handoffs honor from_connection filter (P2-2)
    args = parser.parse_args(["handoffs", "pack", "--from-connection", "conn-alpha", "--json"])
    assert handoff_cli.main(args, client=bridge) == 0
    alpha_pack = json.loads(capsys.readouterr().out)
    assert [h["handoff_id"] for h in alpha_pack["handoffs"]] == [alpha_h["handoff_id"]]

    args = parser.parse_args(["handoffs", "list", "--from-connection", "conn-alpha", "--json"])
    assert handoff_cli.main(args, client=bridge) == 0
    alpha_list = json.loads(capsys.readouterr().out)
    assert [h["handoff_id"] for h in alpha_list["handoffs"]] == [alpha_h["handoff_id"]]

    # 4. decide --accept
    args = parser.parse_args(["handoffs", "decide", hid, "--accept", "--note", "LGTM", "--json"])
    assert handoff_cli.main(args, client=bridge) == 0
    dec_out = json.loads(capsys.readouterr().out)
    assert dec_out["handoff"]["status"] == "accepted"

    # 5. silence status
    args = parser.parse_args(["handoffs", "silence", "--json"])
    assert handoff_cli.main(args, client=bridge) == 0
    sil_out = json.loads(capsys.readouterr().out)
    assert "threshold_seconds" in sil_out
