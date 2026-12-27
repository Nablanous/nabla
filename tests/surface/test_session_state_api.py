"""세션 상태 · 미읽음 표지와 worktree/project 롤업 REST 표면 시험(WP22, D169)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from _paths import REPO_ROOT
from backend import api_auth, projects, session_state, sessions, storage
from backend.main import create_app
from backend.run_manager import RunHandle
from backend.terminal import registry as term_registry


@pytest.fixture
def env_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    token = api_auth.ensure_token(tmp_path)
    app = create_app()
    return app, token, tmp_path


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_session_state_endpoints_require_authentication(env_app) -> None:
    app, token, _ = env_app
    with TestClient(app) as client:
        # Invalid Bearer token is rejected with 401; external Origin without token is rejected (401/403)
        bad_token_get = client.get("/api/session-state", headers={"Authorization": "Bearer wrong-token"})
        assert bad_token_get.status_code == 401

        bad_token_post = client.post(
            "/api/session-state/seen",
            json={"key": "chat:s1"},
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert bad_token_post.status_code == 401

        unauth_origin = client.get("/api/session-state", headers={"Origin": "https://evil.example"})
        assert unauth_origin.status_code in (401, 403)

        auth_get = client.get("/api/session-state", headers=_auth_headers(token))
        assert auth_get.status_code == 200
        body = auth_get.json()
        assert set(body.keys()) == {"sessions", "worktrees", "projects"}


def test_acceptance_1_and_2_completed_turn_done_seen_and_mark_unread(env_app) -> None:
    app, token, tmp_path = env_app
    headers = _auth_headers(token)

    run_dir = tmp_path / "runs" / "2026-10-22" / "run_done1"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(
        json.dumps({
            "run_id": "done1",
            "status": "completed",
            "timestamp": "2026-10-22T06:00:00+00:00",
        }),
        encoding="utf-8",
    )
    sessions.save_doc({
        "id": "chat1",
        "title": "Completed Chat",
        "updated_at": "2026-10-22T06:00:00+00:00",
        "messages": [
            {"role": "user", "text": "Run check"},
            {"role": "assistant", "text": "All good", "run_id": "done1"},
        ],
    })

    with TestClient(app) as client:
        # Acceptance #1: Finished turn not yet viewed shows state="Done", unread=True
        r0 = client.get("/api/session-state", headers=headers)
        assert r0.status_code == 200
        sessions_map = r0.json()["sessions"]
        assert sessions_map["chat:chat1"]["state"] == "Done"
        assert sessions_map["chat:chat1"]["unread"] is True
        assert sessions_map["run:done1"]["state"] == "Done"
        assert sessions_map["run:done1"]["unread"] is True

        # Opening the session calls POST /api/session-state/seen {"key": "chat:chat1"} -> clears Done
        r_seen = client.post("/api/session-state/seen", json={"key": "chat:chat1"}, headers=headers)
        assert r_seen.status_code == 200
        seen_body = r_seen.json()
        assert seen_body["ok"] is True
        assert seen_body["state"] is None
        assert seen_body["unread"] is False

        r1 = client.get("/api/session-state", headers=headers)
        assert r1.status_code == 200
        assert r1.json()["sessions"]["chat:chat1"]["state"] is None
        assert r1.json()["sessions"]["chat:chat1"]["unread"] is False
        assert r1.json()["sessions"]["run:done1"]["state"] is None
        assert r1.json()["sessions"]["run:done1"]["unread"] is False

        # Acceptance #2: Mark unread restores unread marker and persists across subsequent reads
        r_unread = client.post(
            "/api/session-state/seen",
            json={"key": "chat:chat1", "unread": True},
            headers=headers,
        )
        assert r_unread.status_code == 200
        unread_body = r_unread.json()
        assert unread_body["ok"] is True
        assert unread_body["unread"] is True
        assert unread_body["state"] == "Done"

        r2 = client.get("/api/session-state", headers=headers)
        assert r2.status_code == 200
        assert r2.json()["sessions"]["chat:chat1"]["state"] == "Done"
        assert r2.json()["sessions"]["chat:chat1"]["unread"] is True


def test_acceptance_3_worktree_and_project_rollup_precedence(env_app, monkeypatch) -> None:
    app, token, tmp_path = env_app
    headers = _auth_headers(token)

    ws_a = tmp_path / "repos" / "wt_alpha"
    ws_b = tmp_path / "repos" / "wt_beta"
    ws_a.mkdir(parents=True, exist_ok=True)
    ws_b.mkdir(parents=True, exist_ok=True)

    # WP05 작성기를 거친 원장에는 project_id 가 없고 클론 common_dir 가 들어간다.
    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    for ws in (ws_a, ws_b):
        for args in (("init", "--initial-branch", "main"),
                     ("remote", "add", "origin", "https://github.com/acme/alpha.git")):
            subprocess.run(["git", "-C", str(ws), *args], check=True, capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        project = projects.add_project(ws, name="alpha", default_branch="main", hidden=True)
    pid = project["project_id"]
    wt_a, wt_b = (clone["repo_id"] for clone in project["clones"])
    stored = json.loads((tmp_path / "config" / "projects.json").read_text(encoding="utf-8"))
    assert "project_id" not in stored["projects"][0]

    project_reads = []
    list_projects = projects.list_projects

    def read_projects(*, include_hidden=False):
        project_reads.append(include_hidden)
        return list_projects(include_hidden=include_hidden)

    monkeypatch.setattr(projects, "list_projects", read_projects)

    # Run 1 in ws_a: completed (Done + unread)
    r1_dir = tmp_path / "runs" / "2026-10-22" / "run_a_done"
    r1_dir.mkdir(parents=True, exist_ok=True)
    (r1_dir / "run.json").write_text(
        json.dumps({
            "run_id": "a_done",
            "status": "completed",
            "timestamp": "2026-10-22T07:00:00+00:00",
            "workspace": str(ws_a),
        }),
        encoding="utf-8",
    )

    # Run 2 in ws_a: failed (Failed > Done in ws_a)
    r2_dir = tmp_path / "runs" / "2026-10-22" / "run_a_fail"
    r2_dir.mkdir(parents=True, exist_ok=True)
    (r2_dir / "run.json").write_text(
        json.dumps({
            "run_id": "a_fail",
            "status": "failed",
            "timestamp": "2026-10-22T07:05:00+00:00",
            "workspace": str(ws_a),
        }),
        encoding="utf-8",
    )

    # Run 3 in ws_b: waiting on a node gate (Waiting > Failed at project level)
    r3_dir = tmp_path / "runs" / "2026-10-22" / "run_b_wait"
    r3_dir.mkdir(parents=True, exist_ok=True)
    (r3_dir / "run.json").write_text(
        json.dumps({
            "run_id": "b_wait",
            "status": "running",
            "timestamp": "2026-10-22T07:10:00+00:00",
            "workspace": str(ws_b),
            "node_states": {"n1": {"state": "waiting", "reason": "awaiting_gate"}},
        }),
        encoding="utf-8",
    )

    with TestClient(app) as client:
        project_reads.clear()
        resp = client.get("/api/session-state", headers=headers)
        assert resp.status_code == 200
        data = resp.json()

        assert project_reads == [True]
        assert data["worktrees"][wt_a] == {
            "state": "Failed",
            "unread": True,
            "project_id": pid,
        }
        assert data["worktrees"][wt_b] == {
            "state": "Waiting",
            "unread": False,
            "project_id": pid,
        }
        assert data["projects"][pid] == {
            "state": "Waiting",
            "unread": True,
        }
        # 명시 root 경로는 같은 원장을 직접 읽으며 기본 등록소 조회를 다시 부르지 않는다.
        explicit = session_state.snapshot(root=tmp_path)
        assert explicit["worktrees"] == data["worktrees"]
        assert explicit["projects"] == data["projects"]
        assert project_reads == [True]


def test_acceptance_4_terminal_screen_waiting_hook_running_and_never_done(env_app, monkeypatch: pytest.MonkeyPatch) -> None:
    app, token, tmp_path = env_app
    headers = _auth_headers(token)
    closed_reasons = []

    def close_terminal(*, reason="closed"):
        closed_reasons.append(reason)

    fake_terms = {
        "t_dialog": SimpleNamespace(
            id="t_dialog",
            alive=True,
            login=None,
            run_id=None,
            cols=120,
            rows=32,
            turn="idle",
            cwd=str(tmp_path),
            started_at=1_760_000_000.0,
            buffer=lambda: "Do you trust the files in this folder?\r\n❯ Yes, I trust this folder\r\n",
            close=close_terminal,
        ),
        "t_hook": SimpleNamespace(
            id="t_hook",
            alive=True,
            login=None,
            run_id=None,
            cols=120,
            rows=32,
            turn="working",
            cwd=str(tmp_path),
            started_at=1_760_000_010.0,
            buffer=lambda: "Thinking...\r\n",
            close=close_terminal,
        ),
        "t_idle": SimpleNamespace(
            id="t_idle",
            alive=True,
            login=None,
            run_id=None,
            cols=120,
            rows=32,
            turn="idle",
            cwd=str(tmp_path),
            started_at=1_760_000_020.0,
            buffer=lambda: "Build finished.\r\nPS C:\\repo> ",
            close=close_terminal,
        ),
    }
    monkeypatch.setattr(term_registry, "_by_id", fake_terms)

    with TestClient(app) as client:
        resp = client.get("/api/session-state", headers=headers)
        assert resp.status_code == 200
        sessions_map = resp.json()["sessions"]

        assert sessions_map["term:t_dialog"]["state"] == "Waiting"
        assert sessions_map["term:t_dialog"]["evidence"] == "screen"

        assert sessions_map["term:t_hook"]["state"] == "Running"
        assert sessions_map["term:t_hook"]["evidence"] == "hook"

        assert sessions_map["term:t_idle"]["state"] is None
        assert sessions_map["term:t_idle"]["state"] != "Done"
        assert sessions_map["term:t_idle"]["unread"] is False
        assert sessions_map["term:t_idle"]["evidence"] == "none"

    assert closed_reasons == ["closed"] * 3


def test_post_seen_validation_rejects_bad_keys_and_non_bool_unread(env_app) -> None:
    app, token, _ = env_app
    headers = _auth_headers(token)

    with TestClient(app) as client:
        bad_key = client.post("/api/session-state/seen", json={"key": "invalid_key"}, headers=headers)
        assert bad_key.status_code == 400

        bad_unread = client.post(
            "/api/session-state/seen",
            json={"key": "chat:s1", "unread": "yes"},
            headers=headers,
        )
        assert bad_unread.status_code == 400


@pytest.mark.parametrize(
    ("status", "state", "unread"),
    [("requested", "Waiting", False), ("waiting", "Waiting", False), ("running", "Running", False),
     ("completed", "Done", True), ("failed", "Failed", True), ("withdrawn", "Stopped", False)],
)
def test_external_task_records_are_projected_and_can_be_marked_seen(env_app, status, state, unread) -> None:
    app, token, root = env_app
    task_dir = root / "inbox" / "tasks"
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "task_external.json").write_text(json.dumps({
        "id": "task_external", "connection": "fixture", "status": status,
        "created_at": "2026-10-22T08:00:00Z", "updated_at": "2026-10-22T08:05:00Z",
        "workspace": str(root / "workspace"),
    }), encoding="utf-8")

    with TestClient(app) as client:
        response = client.get("/api/session-state", headers=_auth_headers(token))
        assert response.status_code == 200
        row = response.json()["sessions"]["ext:fixture/task_external"]
        assert row["state"] == state
        assert row["unread"] is unread
        assert row["worktree_id"] is not None
        if status == "waiting":
            assert row["evidence"] == "run"
            assert row["reason"] == "waiting"
        if status == "completed":
            seen = client.post("/api/session-state/seen", json={"key": "ext:fixture/task_external"},
                               headers=_auth_headers(token))
            assert seen.status_code == 200
            assert seen.json()["unread"] is False
            assert seen.json()["state"] is None


def test_cli_heartbeat_node_waiting_is_projected(env_app) -> None:
    app, token, root = env_app
    run_dir = root / "runs" / "2026-10-22" / "run_cli_wait"
    run_dir.mkdir(parents=True, exist_ok=True)
    # 실제 TeamRunner 하트비트는 node_states 대신 nodes 에 상태를 싣는다.
    (run_dir / "live.json").write_text(json.dumps({
        "run_id": "cli_wait", "workspace": str(root / "workspace"),
        "nodes": {"review": {"state": "waiting", "reason": "awaiting_gate"}},
        "waiting": ["review"],
    }), encoding="utf-8")
    with TestClient(app) as client:
        response = client.get("/api/session-state", headers=_auth_headers(token))
        assert response.status_code == 200
        row = response.json()["sessions"]["run:cli_wait"]
        assert row["state"] == "Waiting"
        assert row["evidence"] == "run"
        assert row["reason"] == "awaiting_gate"


def test_mark_unread_keeps_failed_chat_failed_after_an_earlier_answer(env_app) -> None:
    app, token, root = env_app
    run_dir = root / "runs" / "2026-10-22" / "run_failed_latest"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps({
        "run_id": "failed_latest", "status": "failed",
        "timestamp": "2026-10-22T09:00:00Z",
    }), encoding="utf-8")
    sessions.save_doc({"id": "failed_chat", "messages": [
        {"role": "user", "text": "Earlier question"},
        {"role": "assistant", "text": "Earlier successful answer", "run_id": "older_success"},
    ]})
    handle = RunHandle("failed_latest")
    handle.runner = SimpleNamespace(chat_session_id="failed_chat")
    handle.result = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    handle.done.set()
    app.state.manager.handles[handle.run_id] = handle
    with TestClient(app) as client:
        response = client.post("/api/session-state/seen", json={"key": "chat:failed_chat", "unread": True},
                               headers=_auth_headers(token))
        assert response.status_code == 200
        assert response.json()["state"] == "Failed"
        assert response.json()["unread"] is True


@pytest.mark.parametrize(("status", "state", "unread"), [
    ("completed", "Done", True), ("failed", "Failed", True), ("stopped", "Stopped", False),
])
@pytest.mark.parametrize("handle_order", [
    ("new_turn",), ("old_turn", "new_turn"), ("new_turn", "old_turn"),
], ids=["after-restart", "old-handle-first", "new-handle-first"])
def test_continued_chat_uses_latest_handle_instead_of_old_saved_messages(
    env_app, status, state, unread, handle_order,
) -> None:
    app, token, root = env_app
    old = {"run_id": "old_turn", "status": "completed", "timestamp": "2026-10-22T10:30:00+09:00"}
    new = {"run_id": "new_turn", "status": status, "timestamp": "2026-10-22T02:00:00Z"}
    # 옛 run.json 에는 연결 칸이 없고 재시작 전 성공 턴만 messages 에 남는다.
    for run in (old, new):
        run_dir = root / "runs" / "2026-10-22" / f"run_{run['run_id']}"
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(json.dumps(run), encoding="utf-8")
    sessions.save_doc({"id": "continued", "messages": [
        {"role": "assistant", "text": "Earlier answer", "run_id": old["run_id"]},
    ]})
    session_state.mark_seen("chat:continued", root=root, now="2026-10-22T01:45:00Z")
    handles = []
    for run_id in handle_order:
        run = new if run_id == new["run_id"] else old
        handle = RunHandle(run["run_id"])
        handle.runner = SimpleNamespace(chat_session_id="continued")
        handle.result = run
        handle.done.set()
        handles.append(handle)
    app.state.manager.handles = {h.run_id: h for h in handles}

    with TestClient(app) as client:
        response = client.get("/api/session-state", headers=_auth_headers(token))
        assert response.status_code == 200
        row = response.json()["sessions"]["chat:continued"]
        assert row["since"] == new["timestamp"]
        assert row["state"] == state
        assert row["unread"] is unread


def test_session_state_routes_stay_host_only_for_account_sessions() -> None:
    # 채팅 · run · 터미널의 상태와 호스트 데이터 `config/seen.json` 이다 — 계정 세션(Owner · Editor · Viewer)에는 닫힌다(MP2b 능력 표)
    from backend import route_capabilities as capabilities

    for key in (("GET", "/api/session-state"), ("POST", "/api/session-state/seen")):
        assert capabilities.ROUTE_CAPABILITIES[key].capability == "host", key
        for role in ("owner", "editor", "viewer"):
            assert not capabilities.account_route_allowed((*key, {}), role), (key, role)


def test_seen_write_refuses_invalid_document_without_replacing_it(env_app):
    app, token, root = env_app
    path = session_state.seen_path(root)
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b'{"seen": {"chat:old": "previous"}, "unread": []}')
    original = path.read_bytes()
    with TestClient(app) as client:
        response = client.post("/api/session-state/seen", json={"key": "chat:new"}, headers=_auth_headers(token))
    assert response.status_code == 503
    assert path.read_bytes() == original
