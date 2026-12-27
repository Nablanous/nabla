"""패키지 HTTP의 인증·원문·첨부 CAS와 읽기 전용 외부 도서관 경계를 시험한다."""
import json

import pytest
from fastapi.testclient import TestClient

from backend import atomic_io, eval_store, repository_edit, roster, storage, tasks
from backend.main import create_app
from backend import repository_bundle_store as bundles
from tests.model.test_repository_bundle_store import definition, members
from _teams import solo
from _optional import needs

pytestmark = pytest.mark.human_api


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


def agent(aid="tester"):
    return {"id": aid, "name": "Tester", "runtime": "cli", "engine": {"command": "synthetic", "args": ["{prompt}"]},
            "source": "user", "harness": {}}


def evaluation(eid="answer_check"):
    return {"schema_version": 1, "id": eid, "display_name": "Answer check", "description": "Check output", "kind": "assertion",
            "checks": [{"op": "contains", "target": "output", "expected": "answer"}], "applies_to": "node_output", "version": 0}


def test_crud_install_toggle_export_import_and_separate_delete(client):
    body = {"manifest": definition(), "members": members()}
    assert client.post("/api/repository-bundles/preview", json=body).json()["base_version"] == 0
    assert client.post("/api/repository-bundles", json=body).json()["base_version"] == 1
    assert client.post("/api/repository-bundles", json=body).status_code == 409
    row = client.post("/api/repository-bundles/quality-kit/install", json={"base_version": 1}).json()
    assert row["installed"] and row["enabled"]
    payload = bundles.load("quality-kit")
    assert client.put("/api/repository-bundles/quality-kit", json={**payload, "base_version": 1}).json()["base_version"] == 2
    assert client.put("/api/repository-bundles/quality-kit", json={**payload, "base_version": 1}).status_code == 409
    row = client.get("/api/repository-bundles/quality-kit").json()
    row = client.put("/api/repository-bundles/quality-kit/enabled", json={"enabled": False, "base_version": 2,
                    "installation_version": row["installation_version"]}).json()
    assert not row["enabled"]
    assert client.get("/api/repository-bundles/quality-kit/export?base_version=2").status_code == 405
    raw = client.post("/api/repository-bundles/quality-kit/export?base_version=2").content
    assert client.post("/api/repository-bundles/import", files={"file": ("package.zip", raw)}, data={"preview": "true"}).json()["unchanged"]
    assert client.delete("/api/repository-bundles/quality-kit?base_version=2").status_code == 409
    assert client.delete(f"/api/repository-bundles/quality-kit/installation?base_version=2&installation_version={row['installation_version']}").json()["installed"] is False
    assert client.delete("/api/repository-bundles/quality-kit?base_version=2").status_code == 200


@pytest.mark.parametrize("raw", ['{"manifest":{},"manifest":{}}', '{"manifest":{},"members":{},"typo":1}', '{"manifest":{"revision":NaN},"members":{}}'])
def test_duplicate_unknown_and_nonfinite_body_are_rejected(client, raw):
    assert client.post("/api/repository-bundles/preview", content=raw).status_code == 400


def test_pure_preview_does_not_create_lifecycle_records(client, tmp_path):
    before = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    assert client.post("/api/repository-bundles/preview", json={"manifest": definition(), "members": members()}).status_code == 200
    assert sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*")) == before


def test_agent_attachment_patches_server_body_and_rejects_old_full_saves(client):
    original = client.post("/api/registry/roster", json=agent()).json()
    eval_store.save(evaluation(), create=True)
    edited = client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": original["base_version"],
                        "field": "evals", "value": "answer_check"}).json()
    assert edited["harness"]["evals"] == ["answer_check"]
    assert edited["engine"] == original["engine"]
    assert client.post("/api/registry/roster", json={**agent(), "name": "Old body"}).status_code == 409
    assert client.post("/api/registry/roster", json={**original, "name": "Stale body"}).status_code == 409
    assert client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": original["base_version"],
                       "field": "evals", "value": "answer_check", "remove": True}).status_code == 409
    current = client.get("/api/registry/roster/tester").json()
    assert current["base_version"] == edited["base_version"]
    assert client.post("/api/registry/roster", json={**current, "name": "Current body"}).status_code == 200
    assert roster.get_agent("tester")["harness"]["evals"] == ["answer_check"]
    assert "base_version" not in roster.get_agent("tester")


def test_new_document_with_refs_requires_explicit_new_baseline(client):
    eval_store.save(evaluation(), create=True)
    body = {**agent(), "harness": {"evals": ["answer_check"]}}
    assert client.post("/api/registry/roster", json=body).status_code == 409
    assert client.post("/api/registry/roster", json={**body, "base_version": repository_edit.NEW_DOCUMENT_VERSION}).status_code == 200


def test_disabled_bundles_remain_attached_and_protected(client):
    original = client.post("/api/registry/roster", json=agent()).json()
    bundles.save(definition(), members(), create=True)
    row = bundles.install("quality-kit", base_version=1)
    attached = client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": original["base_version"],
                          "field": "repository_bundles", "value": "quality-kit"}).json()
    row = bundles.set_enabled("quality-kit", enabled=False, base_version=1, installation_version=row["installation_version"])
    assert roster.get_agent("tester")["harness"]["repository_bundles"] == ["quality-kit"]
    assert client.delete(f"/api/repository-bundles/quality-kit/installation?base_version=1&installation_version={row['installation_version']}").status_code == 409
    assert client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": attached["base_version"],
                       "field": "repository_bundles", "value": "quality-kit", "remove": True}).status_code == 200


def test_draft_or_missing_eval_and_uninstalled_bundle_cannot_be_attached(client):
    doc = client.post("/api/registry/roster", json=agent()).json()
    eval_store.save(evaluation("draft_check") | {"checks": []}, create=True)
    for value in ("missing", "draft_check"):
        assert client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": doc["base_version"],
                           "field": "evals", "value": value}).status_code == 400
    assert client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": doc["base_version"],
                       "field": "repository_bundles", "value": "missing-kit"}).status_code == 409
    assert roster.get_agent("tester")["harness"] == {}


def test_external_library_hides_whole_mixed_bundle_with_private_member(client):
    tasks.put_connection("reader", {"kind": "personal", "can": {"library": True}})
    bundles.save(definition(), members(), create=True)
    assert client.get("/api/library?connection=reader&item_type=bundle").json()["items"][0]["id"] == "quality-kit"
    response = client.get("/api/library/bundle/quality-kit?connection=reader").json()
    assert set(response["members"]) == {"skills/clear_writing.md", "evals/answer_check.json"}
    payload = bundles.load("quality-kit")
    payload["manifest"]["visibility"] = "internal"
    bundles.save(**payload, base_version=1)
    assert client.get("/api/library?connection=reader&item_type=bundle").json()["items"] == []
    assert client.get("/api/library/bundle/quality-kit?connection=reader").status_code == 404
    assert client.get("/api/library?connection=reader&item_type=bundle").status_code == 200


@needs("backend.mcp")
def test_mcp_confirmation_is_exact_and_policy_off_keeps_token_path(client):
    manifest = definition(mcpServers={"docs": {"transport": "stdio", "command": "python"}})
    body = {"manifest": manifest, "members": members()}
    assert client.post("/api/repository-bundles", json=body).status_code == 409
    assert client.post("/api/repository-bundles", json={**body, "confirmed_mcp_hash": "a" * 64}).status_code == 409
    assert client.post("/api/repository-bundles", json={**body, "confirmed_mcp_hash": bundles.mcp_hash(manifest)}).status_code == 200


def test_team_node_attachment_preserves_other_fields_and_requires_baseline(client):
    team = solo()
    original = client.post("/api/structures", json=team).json()
    eval_store.save(evaluation(), create=True)
    response = client.post(f"/api/structures/{team['meta']['id']}/repository-attachments", json={
        "base_version": original["base_version"], "node_id": "solver", "field": "evals", "value": "answer_check"})
    assert response.status_code == 200, response.text
    edited = response.json()
    assert edited["graph"]["nodes"][0]["evals"] == ["answer_check"]
    assert edited["policy"] == team["policy"]
    assert client.post("/api/structures", json=team).status_code == 409
    assert client.post("/api/structures", json=original).status_code == 409
    assert client.get(f"/api/structures/{team['meta']['id']}").json()["base_version"] == edited["base_version"]
    assert client.post("/api/structures/validate", json=edited).json()["valid"]
    assert "base_version" not in storage.get_structure(team["meta"]["id"])
    # 상세가 누가 쓰는지 말한다(번들의 `references` 와 같은 모양) - 화면은 지우기를 청하기 전에 이것으로 어느 팀에서 떼는지 말한다. 저장하는 정의에는 없다
    row = client.get("/api/evals/answer_check").json()
    assert row["references"] == [{"item_type": "node", "id": "solver", "team_id": team["meta"]["id"]}]
    assert client.get("/api/evals").json()["evals"][0].keys() == row.keys() - {"references"}
    assert "references" not in eval_store.load("answer_check")
    assert client.delete("/api/evals/answer_check?base_version=1").status_code == 409


def test_evals_and_bundles_cannot_be_attached_to_human_or_function_nodes(client):
    from backend.schema.validator import validate_structure

    for kind in ("human", "function"):
        team = solo()
        node = team["graph"]["nodes"][0]
        node["kind"] = kind
        node["evals"] = ["answer_check"]
        result = validate_structure(team, registry_dir=storage.registry_dir())
        assert not result.valid


def test_stale_probe_result_does_not_erase_new_attachments(client):
    from backend.harness_probe import _record_failure

    client.post("/api/registry/roster", json=agent())
    old = roster.get_agent("tester")
    old["base_version"] = repository_edit.version_of(old)
    eval_store.save(evaluation(), create=True)
    client.post("/api/registry/roster/tester/repository-attachments", json={"base_version": old["base_version"],
                "field": "evals", "value": "answer_check"})
    with pytest.raises(repository_edit.DocumentConflict):
        _record_failure(old, {"reason": "Synthetic failure"})
    assert roster.get_agent("tester")["harness"]["evals"] == ["answer_check"]
