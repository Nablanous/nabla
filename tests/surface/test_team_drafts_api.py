"""연결 초안 팀 라우트 `/api/connections/{id}/teams*`(orchestration PRD §13, AM1) — 연결 확인, 검증 · 저장 · 목록 · 읽기, 저장 거절의 객체
`detail`, 문자열 거절의 상태 코드, 템플릿 라우트가 없는 것.

registry 사본 · tmp 데이터 뿌리 위의 진짜 앱을 Bearer 토큰으로 부른다(MCP 다리와 같은 자격). 모델 · CLI 는 뜨지 않는다.
"""
from __future__ import annotations

import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage, tasks
from backend.main import create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

CONN = "pm"


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    return tmp_path


@pytest.fixture
async def api(root):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        yield client


def _conn(conn_id=CONN, *, drafts=True, kind="local", agents=("claude", "codex")):
    body = {"kind": kind, "service": "claude", "allow": {"agents": list(agents), "max_permission": "edits"}}
    if drafts:
        body["can"] = {"team_drafts": True}
    return tasks.put_connection(conn_id, body)


def _team(name="Writer and reviewer"):
    return {"meta": {"name": name},
            "graph": {"nodes": [
                {"id": "writer", "agent_ref": "claude", "role_prompt": "Write it."},
                {"id": "reviewer", "agent_ref": "codex", "role_prompt": "Review it.", "output_contract": "structured_json",
                 "output_schema": {"verdict": "pass|fail", "feedback": "str"}}],
                "edges": [{"from": "writer", "to": "reviewer", "transfer": {"mode": "relay"}},
                          {"from": "reviewer", "to": "writer", "transfer": {"mode": "relay"},
                           "condition": "output.verdict != 'pass'", "max_iterations": 2}],
                "final_output": "writer"},
            "policy": {}}


async def test_every_route_checks_the_connection_first(api):
    _conn("off", drafts=False)
    _conn("gone")
    tasks.revoke_connection("gone")
    _conn("svc", drafts=False, kind="service")
    calls = [("GET", "/teams", None), ("GET", "/teams/x", None), ("POST", "/teams/validate", {"team": _team()}),
             ("POST", "/teams", {"request_id": "r", "team": _team()})]
    for conn_id, status, words in (("nobody", 404, "Connection not found"), ("off", 403, "cannot draft teams"),
                                   ("gone", 403, "revoked"), ("svc", 403, "cannot draft teams")):
        for method, tail, body in calls:
            r = await api.request(method, f"/api/connections/{conn_id}{tail}", json=body)
            assert r.status_code == status and words in r.json()["detail"], (conn_id, method, tail, r.text)
    assert not (storage.structures_dir()).exists() or list(storage.structures_dir().glob("*.json")) == []


@needs_seed_roster
async def test_validate_answers_200_with_the_problem_list_and_writes_nothing(api, root):
    _conn()
    bad = _team()
    bad["graph"]["nodes"][0]["permission"] = "full"
    r = await api.post(f"/api/connections/{CONN}/teams/validate", json={"team": bad})
    body = r.json()
    assert r.status_code == 200 and body["valid"] is False and body["team"] is None
    assert body["errors"][0]["code"] == "full_permission" and body["errors"][0]["fix"]
    assert body["next"] == "Fix the problems and call validate_team again"
    good = await api.post(f"/api/connections/{CONN}/teams/validate", json={"team": _team()})
    assert good.status_code == 200 and good.json()["valid"] is True and good.json()["next"].startswith("Call save_team")
    assert not (root / "structures").exists() or list((root / "structures").glob("*.json")) == []
    for wrong in ([], {"team": _team(), "extra": 1}, "text"):
        r = await api.post(f"/api/connections/{CONN}/teams/validate", json=wrong)
        assert r.status_code == 400 and r.json()["detail"] == "The body holds team"


@needs_seed_roster
async def test_saving_then_listing_and_reading_a_draft(api):
    _conn()
    r = await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "save-1", "team": _team()})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["saved"] and saved["created"] and saved["status"] == "draft" and saved["next"].startswith("Call delegate_task")
    again = await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "save-1", "team": _team()})
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["team_id"] == saved["team_id"]
    listed = (await api.get(f"/api/connections/{CONN}/teams")).json()
    assert [(t["team_id"], t["source"], t["delegable"]) for t in listed["teams"]] == [(saved["team_id"], "draft", True)]
    assert listed["drafts"]["count"] == 1
    one = (await api.get(f"/api/connections/{CONN}/teams/{saved['team_id']}")).json()
    assert one["source"] == "draft" and one["base_version"] == saved["base_version"]
    assert one["team"]["graph"]["nodes"][0]["role_prompt"] == "Write it."
    # 같은 팀을 사람의 팀 목록에서도 본다 — 보통의 Draft 팀이다
    people = (await api.get(f"/api/structures/{saved['team_id']}")).json()
    assert people["meta"]["status"] == "draft"


@needs_seed_roster
async def test_a_rule_rejection_is_400_with_an_object_detail(api, root):
    _conn()
    bad = _team()
    del bad["graph"]["edges"][1]["max_iterations"]
    r = await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "save-bad", "team": bad})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert isinstance(detail, dict) and set(detail) == {"message", "errors", "warnings", "normalized", "next"}
    assert [e["code"] for e in detail["errors"]] == ["loop_unbounded"]
    assert detail["errors"][0]["where"] == {"edge": "reviewer->writer"}
    assert not (root / "structures").exists() or list((root / "structures").glob("*.json")) == []


@pytest.mark.parametrize("body, status, words", [
    ({"team": {}}, 400, "request_id must be"),
    ({"request_id": "has space", "team": {}}, 400, "request_id must be"),
    ({"request_id": "r", "team": {}, "team_id": "t"}, 400, "base_version is required"),
    ({"request_id": "r", "team": {}, "base_version": "0" * 64}, 400, "base_version goes with team_id"),
    ({"request_id": "r", "team": {}, "team_id": "t", "base_version": "0" * 64}, 404, "Team not found"),
    ({"request_id": "r", "team": {}, "secret": 1}, 400, "The body holds"),
])
async def test_other_refusals_are_plain_string_details(api, body, status, words):
    _conn()
    r = await api.post(f"/api/connections/{CONN}/teams", json=body)
    assert r.status_code == status and isinstance(r.json()["detail"], str) and words in r.json()["detail"], r.text


@needs_seed_roster
async def test_a_reused_request_id_and_a_stale_base_version_are_409(api):
    _conn()
    first = (await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "s1", "team": _team()})).json()
    r = await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "s1", "team": _team("Other")})
    assert r.status_code == 409 and "request_id was already used" in r.json()["detail"]
    upd = {"request_id": "s2", "team": _team("v2"), "team_id": first["team_id"], "base_version": first["base_version"]}
    assert (await api.post(f"/api/connections/{CONN}/teams", json=upd)).status_code == 200
    stale = {"request_id": "s3", "team": _team("v3"), "team_id": first["team_id"], "base_version": first["base_version"]}
    r = await api.post(f"/api/connections/{CONN}/teams", json=stale)
    assert r.status_code == 409 and "changed since you read it" in r.json()["detail"]


@needs_seed_roster
async def test_another_connections_draft_is_not_found(api):
    _conn()
    _conn("other")
    saved = (await api.post(f"/api/connections/{CONN}/teams", json={"request_id": "s1", "team": _team()})).json()
    r = await api.get(f"/api/connections/other/teams/{saved['team_id']}")
    assert r.status_code == 404 and r.json()["detail"] == "Team not found"
    assert (await api.get("/api/connections/other/teams")).json()["teams"] == []


async def test_there_are_no_template_routes(api):
    """시작 템플릿은 싣지 않는다(owner 결정, 2026-10-16) — 템플릿 라우트가 없다."""
    _conn()
    assert (await api.get(f"/api/connections/{CONN}/team-templates")).status_code in (404, 405)
    assert (await api.post(f"/api/connections/{CONN}/team-templates/planner-worker-pool", json={})).status_code in (404, 405)
