"""승인형 스킬+평가 제안 REST 표면 테스트 — Free 설치 허용, 브라우저 세션 필수(토큰 거절), 실제 영수증."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, eval_store, skill_store, storage
from backend.main import create_app
from _optional import has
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
    # 승인 정책이 Off 여도 approve/reject 는 브라우저 세션만 허용함을 검증한다
    monkeypatch.setattr(approval_policy, "load", lambda: {"mode": "none", "categories": {}, "rules": [], "timeout_sec": 60})
    return TestClient(create_app(), **LOCAL)


def _session(client: TestClient) -> dict[str, str]:
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def _payload(skill_name: str = "release_notes_writer", eval_id: str = "release_notes_format") -> dict:
    return {
        "skill": {
            "name": skill_name,
            "title": "Release Notes Writer",
            "description": "Write clear English release notes from merged PRs",
            "when_to_use": "When the user asks to draft release notes for a milestone",
            "tools": "git",
            "task": "Summarize user-visible changes as concise English bullets.",
            "procedure": "1. Collect merged PR summaries.\n2. Group by user impact.\n3. Verify no internal secrets appear.",
            "checks": "- Every bullet starts with '- '.\n- No secret tokens or internal paths appear.",
            "visibility": "public",
        },
        "evals": [
            {
                "schema_version": 1,
                "id": eval_id,
                "display_name": "Release notes bullet format",
                "description": "Checks that output contains a bullet list item.",
                "kind": "assertion",
                "applies_to": "node_output",
                "version": 0,
                "checks": [{"op": "contains", "target": "output", "expected": "- "}],
            }
        ],
    }


def test_free_install_skill_proposal_requires_browser_session_to_approve(client):
    # Free 설치(Pro/Del 라이선스 없음)에서도 제안 생성 · 조회 · 승인이 동작한다
    created = client.post("/api/skill-proposals", headers=TOKEN, json=_payload())
    assert created.status_code == 200, created.text
    prop = created.json()
    assert prop["status"] == "pending_approval"
    assert prop["validated"] is True
    assert prop["evals_defined"] == 1
    assert prop["evals_executed"] is False
    assert prop["approval_route"] == f"/api/skill-proposals/{prop['id']}/approve"
    assert prop["review_surface"] == "Studio › Skills"
    assert skill_store.load("release_notes_writer") is None
    assert eval_store.load("release_notes_format") is None

    listed = client.get("/api/skill-proposals", headers=TOKEN)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["proposals"]] == [prop["id"]]

    detail = client.get(f"/api/skill-proposals/{prop['id']}", headers=TOKEN)
    assert detail.status_code == 200 and detail.json()["id"] == prop["id"]

    # 승인 정책 Off 여도 Bearer 토큰만으로는 승인 · 거절 불가(403)
    decision = {"revision": prop["revision"], "proposal_hash": prop["proposal_hash"]}
    assert client.post(f"/api/skill-proposals/{prop['id']}/approve", headers=TOKEN, json=decision).status_code == 403
    assert client.post(f"/api/skill-proposals/{prop['id']}/reject", headers=TOKEN, json=decision).status_code == 403
    assert skill_store.load("release_notes_writer") is None

    # 브라우저 세션 + 잘못된 해시는 409
    sess = _session(client)
    bad = client.post(
        f"/api/skill-proposals/{prop['id']}/approve",
        headers=sess,
        json={"revision": prop["revision"], "proposal_hash": "f" * 64},
    )
    assert bad.status_code == 409

    # 브라우저 세션 + 일치하는 revision/hash -> 정본 등록 + 영수증 반환
    ok = client.post(f"/api/skill-proposals/{prop['id']}/approve", headers=sess, json=decision)
    assert ok.status_code == 200, ok.text
    done = ok.json()
    assert done["status"] == "registered"
    assert done["evals_executed"] is False
    assert done["receipt"]["skill"]["name"] == "release_notes_writer"
    assert done["receipt"]["evals"][0]["id"] == "release_notes_format"
    assert done["receipt"]["evals"][0]["version"] == 1

    # 실제 스킬 · 평가 API 에서도 조회된다
    assert client.get("/api/skills/release_notes_writer", headers=TOKEN).status_code == 200
    assert client.get("/api/evals/release_notes_format", headers=TOKEN).status_code == 200


def test_browser_session_reject_leaves_registry_clean(client):
    created = client.post("/api/skill-proposals", headers=TOKEN, json=_payload("rejected_skill", "rejected_eval"))
    assert created.status_code == 200
    prop = created.json()

    sess = _session(client)
    rej = client.post(
        f"/api/skill-proposals/{prop['id']}/reject",
        headers=sess,
        json={"revision": prop["revision"], "proposal_hash": prop["proposal_hash"], "reason": "Not reusable yet"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert skill_store.load("rejected_skill") is None
    assert eval_store.load("rejected_eval") is None


def test_skill_named_proposals_remains_readable_without_route_shadowing(client):
    # `proposals` 라는 이름의 실제 스킬이 새 제안 라우트에 가려지지 않고 그대로 읽힌다
    skill_store.create(skill_store.compose({
        "name": "proposals",
        "title": "Proposals Skill",
        "description": "Skill literally named proposals",
        "when_to_use": "When drafting proposals",
        "tools": "git",
        "task": "Draft a proposal.",
        "procedure": "1. Gather facts.\n2. Write proposal.",
        "checks": "- Includes clear scope.",
    }))
    got = client.get("/api/skills/proposals", headers=TOKEN)
    assert got.status_code == 200, got.text
    assert got.json()["name"] == "proposals"
    assert client.get("/api/skill-proposals", headers=TOKEN).status_code == 200


#: 공개판에 없는 라우트의 앞머리 → 그것을 싣는 모듈(D663)
CLOSED_ROUTES = {
    "/api/team-memory": "backend.memory.shared",
    "/api/labs": "backend.labs_api",
    "/api/service": "backend.insights_api",
}


def test_host_action_parity_rows_match_registered_routes_and_cli(client):
    import argparse
    from backend import action_parity, cli

    def _walk_routes(routes, prefix=""):
        for route in routes:
            inner = getattr(route, "original_router", None) or getattr(route, "router", None)
            children = getattr(inner, "routes", None) if inner is not None else getattr(route, "routes", None)
            if children:
                ctx = getattr(route, "include_context", None)
                yield from _walk_routes(children, prefix + (getattr(ctx, "prefix", "") or ""))
                continue
            path = prefix + (getattr(route, "path", "") or "")
            for method in (getattr(route, "methods", None) or ()):
                yield (method, path)

    app_routes = set(_walk_routes(client.app.routes))
    parser = cli._build_parser()

    by_id = {row.action_id for row in action_parity.HOST_ACTION_PARITY_ROWS}
    assert {"skill_proposal_propose", "skill_proposal_read", "skill_proposal_decide",
            "task_manager_assign", "agent_memory_manage", "agent_memory_share", "task_shared_context"} <= by_id
    for row in action_parity.HOST_ACTION_PARITY_ROWS:
        assert row.reason and row.reason.strip()
        for r in row.rest_routes:
            if any(r.path.startswith(prefix) and not has(module) for prefix, module in CLOSED_ROUTES.items()):
                continue
            assert (r.method, r.path) in app_routes, f"Missing route {r.method} {r.path}"
        for cmd in row.cli_commands:
            command_parser = parser
            for name in cmd:
                children = next((a for a in command_parser._actions if isinstance(a, argparse._SubParsersAction)), None)
                assert children is not None and name in children.choices, f"Missing CLI command {cmd}"
                command_parser = children.choices[name]
