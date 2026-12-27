"""검증 기준선 승인 API(브라우저 세션 전용 · 바인딩 · 낡음/만료 차단) 표면 시험."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, verification_baseline as vb
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
OLD_HASH = "1" * 64
NEW_HASH = "2" * 64
THIRD_HASH = "3" * 64


def _subject(root_run_id: str = "run_root_01", run_id: str = "run_root_01", team_id: str = "verify_team") -> dict:
    return {
        "kind": "verification_baseline",
        "root_run_id": root_run_id,
        "run_id": run_id,
        "team_id": team_id,
    }


def _changes(path: str = "tests/test_app.py") -> list[dict]:
    return [{
        "kind": "workspace_file",
        "category": "verification_file",
        "path": path,
        "status": "modified",
        "old_hash": "a" * 64,
        "new_hash": "b" * 64,
    }]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_API_TOKEN", TOKEN)
    (tmp_path / "registry").mkdir(parents=True, exist_ok=True)
    wall = [1000.0]
    monkeypatch.setattr(vb, "time", SimpleNamespace(time=lambda: wall[0]))
    return wall


@pytest.fixture
def client(store):
    with TestClient(create_app()) as c:
        yield c


def _person(client: TestClient) -> dict[str, str]:
    auth = client.app.state.api_auth
    code, raw = auth.login(TOKEN, "Verification-baseline test")
    assert code == 200
    return {"Cookie": f"{auth.cookie_name}={raw}"}


def test_only_browser_session_can_approve_or_reject_even_when_policy_is_none(client):
    approval_policy.save({**approval_policy.DEFAULT, "mode": "none"}, proof={"by": "session", "session": "test0001", "at": 1000.0})
    created = vb.request_approval(
        _subject(),
        old_baseline_hash=OLD_HASH,
        old_baseline_version=1,
        new_baseline_hash=NEW_HASH,
        changes=_changes(),
    )

    # Bearer 토큰으로는 승인 · 거절 모두 거절된다(브라우저 세션 전용)
    for suffix in ("approve", "reject"):
        denied = client.post(
            f"/api/verification-baseline-approvals/{created['id']}/{suffix}",
            headers=BEARER,
            json={"binding": created["binding"]},
        )
        assert denied.status_code == 403

    # HTTP 로 직접 승인 요청을 생성하는 경로는 존재하지 않는다
    assert client.post("/api/verification-baseline-approvals", headers=BEARER, json={}).status_code in (404, 405)

    # 목록 · 상세 조회는 호스트 토큰으로 가능
    listed = client.get("/api/verification-baseline-approvals", headers=BEARER)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [created["id"]]
    assert "mac" not in listed.json()[0]
    got = client.get(f"/api/verification-baseline-approvals/{created['id']}", headers=BEARER)
    assert got.status_code == 200
    assert got.json()["id"] == created["id"]

    # 브라우저 세션으로는 승인 가능
    headers = _person(client)
    ok = client.post(
        f"/api/verification-baseline-approvals/{created['id']}/approve",
        headers=headers,
        json={"binding": created["binding"]},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["state"] == "approved"
    assert body["decision"]["by"] == "session"
    assert set(body["decision"]) == {"by", "at"}
    assert client.get(f"/api/verification-baseline-approvals/{created['id']}", headers=BEARER).json() == body
    assert client.get("/api/verification-baseline-approvals", headers=BEARER).json() == []


@pytest.mark.parametrize("state", ["pending", "approved", "legacy_signature"])
def test_unsigned_records_are_inspectable_but_not_actionable(client, state):
    headers = _person(client)
    pending = vb.request_approval(
        _subject(), old_baseline_hash=OLD_HASH, old_baseline_version=1,
        new_baseline_hash=NEW_HASH, changes=_changes(),
    )
    url = f"/api/verification-baseline-approvals/{pending['id']}"
    if state != "pending":
        assert client.post(url + "/approve", headers=headers, json={"binding": pending["binding"]}).status_code == 200
    path = vb._approvals_dir() / (pending["id"] + ".json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if state == "legacy_signature":
        doc.pop("auth_version")
    else:
        doc.get("decision", doc).pop("mac")
    path.write_text(json.dumps(doc), encoding="utf-8")
    view = client.get(url, headers=BEARER)
    assert view.status_code == 200
    assert view.json()["state"] == "unverified" and view.json()["reason"] == "unsigned_approval"
    assert "binding" not in view.json() and "decision" not in view.json()
    assert client.get("/api/verification-baseline-approvals", headers=BEARER).json() == []
    for action in ("approve", "reject"):
        denied = client.post(url + "/" + action, headers=headers, json={"binding": pending["binding"]})
        assert denied.status_code == 409
        assert denied.json()["detail"]["reason"] == "unsigned_approval"
        assert "Start a new run" in denied.json()["detail"]["message"]
    assert json.loads(path.read_text(encoding="utf-8")) == doc


def test_wrong_binding_and_superseded_and_expired_approvals_are_rejected(client, store):
    headers = _person(client)
    first = vb.request_approval(
        _subject(),
        old_baseline_hash=OLD_HASH,
        old_baseline_version=1,
        new_baseline_hash=NEW_HASH,
        changes=_changes(),
    )

    # 잘못된 binding 은 409 stale
    wrong = client.post(
        f"/api/verification-baseline-approvals/{first['id']}/approve",
        headers=headers,
        json={"binding": "f" * 64},
    )
    assert wrong.status_code == 409
    assert wrong.json()["detail"]["reason"] == "stale"

    # 새 변경(H1 -> H3)이 올라오면 앞 요청(H1 -> H2)은 superseded 되어 승인 불가
    second = vb.request_approval(
        _subject(),
        old_baseline_hash=OLD_HASH,
        old_baseline_version=1,
        new_baseline_hash=THIRD_HASH,
        changes=_changes("tests/test_other.py"),
    )
    superseded = client.post(
        f"/api/verification-baseline-approvals/{first['id']}/approve",
        headers=headers,
        json={"binding": first["binding"]},
    )
    assert superseded.status_code == 409
    assert superseded.json()["detail"]["reason"] == "stale"

    # 만료된 요청은 승인 불가
    store[0] = 1000.0 + 7200.0
    expired = client.post(
        f"/api/verification-baseline-approvals/{second['id']}/approve",
        headers=headers,
        json={"binding": second["binding"]},
    )
    assert expired.status_code == 409
    assert expired.json()["detail"]["reason"] == "expired"


def test_p3_verification_baseline_routes_registered_in_host_action_parity():
    """P3: 검증 기준선 승인 API 4개 라우트가 HOST_ACTION_PARITY_ROWS 에 human_only 로 등록되어 있다."""
    from backend import action_parity

    row = next(
        (r for r in action_parity.HOST_ACTION_PARITY_ROWS if r.action_id == "verification_baseline_approvals"),
        None,
    )
    assert row is not None
    assert row.human_only is True
    assert bool((row.reason or "").strip())
    registered = {(r.method, r.path) for r in row.rest_routes}
    assert registered == {
        ("GET", "/api/verification-baseline-approvals"),
        ("GET", "/api/verification-baseline-approvals/{approval_id}"),
        ("POST", "/api/verification-baseline-approvals/{approval_id}/approve"),
        ("POST", "/api/verification-baseline-approvals/{approval_id}/reject"),
    }
