"""PR D 결정론적 픽스처 기반 Skill Eval Runner REST 표면 테스트."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import eval_store, skill_store, storage
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "evals").mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(), **LOCAL)


def test_skill_eval_runner_rest_routes_run_list_and_read_artifacts(client):
    skill_store.create(skill_store.compose({
        "name": "checklist_skill",
        "title": "Checklist Skill",
        "description": "Emits a PR checklist",
        "when_to_use": "When checking a PR",
        "tools": "git",
        "task": "Print checklist header and result.",
        "procedure": "1. Read diff.\n2. Print checklist.",
        "checks": "- Includes Checklist heading.",
    }))
    eval_store.save({
        "schema_version": 1,
        "id": "checklist_heading",
        "display_name": "Checklist Heading",
        "description": "Checks output contains Checklist",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [{"op": "contains", "target": "output", "expected": "Checklist"}],
    }, create=True)

    run1 = client.post(
        "/api/skills/checklist_skill/eval-runs",
        headers=TOKEN,
        json={"eval_ids": ["checklist_heading"], "fixtures": [{"id": "ok_1", "output": "## Checklist\n- Tests passed"}]},
    )
    assert run1.status_code == 200, run1.text
    doc1 = run1.json()
    assert doc1["execution_mode"] == "fixture_only"
    assert doc1["real_model"] is False
    assert doc1["skill_validated"] is True
    assert doc1["evals_defined"] == 1
    assert doc1["evals_executed"] == 1
    assert doc1["overall_status"] == "passed"

    run2 = client.post(
        "/api/skills/checklist_skill/eval-runs",
        headers=TOKEN,
        json={"eval_ids": ["checklist_heading"], "fixtures": [{"id": "bad_1", "output": "No heading"}]},
    )
    assert run2.status_code == 200
    doc2 = run2.json()
    assert doc2["overall_status"] == "failed"
    assert doc2["run_id"] != doc1["run_id"]

    listed = client.get("/api/skills/checklist_skill/eval-runs", headers=TOKEN)
    assert listed.status_code == 200
    assert {r["run_id"] for r in listed.json()["runs"]} == {doc1["run_id"], doc2["run_id"]}

    fetched = client.get(f"/api/skills/checklist_skill/eval-runs/{doc1['run_id']}", headers=TOKEN)
    assert fetched.status_code == 200
    assert fetched.json()["overall_status"] == "passed"

    # 닫힌 스키마 위반은 400
    bad = client.post(
        "/api/skills/checklist_skill/eval-runs",
        headers=TOKEN,
        json={"eval_ids": ["checklist_heading"], "fixtures": [{"id": "c1", "output": "x"}], "extra": 1},
    )
    assert bad.status_code == 400

    # 스킬 범위 격리: 다른 스킬 이름으로 조회하면 404, 잘못된 run_id 는 400, 없는 스킬/평가는 404
    assert client.get(f"/api/skills/other_skill/eval-runs/{doc1['run_id']}", headers=TOKEN).status_code == 404
    assert client.get("/api/skills/checklist_skill/eval-runs/not-a-run-id", headers=TOKEN).status_code == 400
    assert client.post(
        "/api/skills/no_such_skill/eval-runs",
        headers=TOKEN,
        json={"eval_ids": ["checklist_heading"], "fixtures": [{"id": "c1", "output": "x"}]},
    ).status_code == 404
    assert client.post(
        "/api/skills/checklist_skill/eval-runs",
        headers=TOKEN,
        json={"eval_ids": ["no_such_eval"], "fixtures": [{"id": "c1", "output": "x"}]},
    ).status_code == 404


def test_skill_eval_runner_routes_deny_unauthenticated(client):
    skill_store.create(skill_store.compose({
        "name": "guarded_skill",
        "title": "Guarded Skill",
        "description": "Tests HOST auth boundary",
        "when_to_use": "When verifying route auth",
        "tools": "git",
        "task": "Return READY.",
        "procedure": "1. Return READY.",
        "checks": "- Output is READY.",
    }))
    eval_store.save({
        "schema_version": 1,
        "id": "guarded_eval",
        "display_name": "Guarded Eval",
        "description": "Exact READY",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "READY", "method": "exact"},
    }, create=True)
    payload = {"eval_ids": ["guarded_eval"], "fixtures": [{"id": "c1", "output": "READY"}]}
    sample_run_id = "ser_" + "a" * 32

    # Unauthenticated requests -> 401 on all three endpoints
    assert client.get("/api/skills/guarded_skill/eval-runs").status_code == 401
    assert client.post("/api/skills/guarded_skill/eval-runs", json=payload).status_code == 401
    assert client.get(f"/api/skills/guarded_skill/eval-runs/{sample_run_id}").status_code == 401


def test_skill_eval_runner_host_action_parity_declaration(client):
    from backend import action_parity

    by_id = {row.action_id: row for row in action_parity.HOST_ACTION_PARITY_ROWS}
    assert {"skill_eval_run", "skill_eval_runs_read"} <= set(by_id)
    run_row = by_id["skill_eval_run"]
    read_row = by_id["skill_eval_runs_read"]
    assert run_row.mcp_tools == () and (run_row.reason or "").strip()
    assert read_row.mcp_tools == () and (read_row.reason or "").strip()
    assert {(r.method, r.path) for r in run_row.rest_routes} == {("POST", "/api/skills/{name}/eval-runs")}
    assert {(r.method, r.path) for r in read_row.rest_routes} == {
        ("GET", "/api/skills/{name}/eval-runs"),
        ("GET", "/api/skills/{name}/eval-runs/{run_id}"),
    }
    assert run_row.cli_commands == (("skills", "eval-run"),)
    assert read_row.cli_commands == (("skills", "eval-runs"),)
