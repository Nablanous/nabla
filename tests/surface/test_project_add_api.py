"""프로젝트 추가 HTTP 계약을 격리된 라우터와 로컬 Git 레포로 검증한다."""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import JSONResponse
from backend.api_auth import HumanRequired
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io, project_add, projects, projects_api


@pytest.fixture(autouse=True)
def _isolated_projects(monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("", encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(data))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))

    async def unavailable():
        return {"available": False, "reason": "GitHub CLI is not available"}

    monkeypatch.setattr(project_add, "github_status", unavailable)


@pytest.fixture
async def api():
    # 실제 인증은 아래 앱 시험에서 잰다. 격리 라우터에는 이미 확인된 사람의 상태만 준다.
    app = FastAPI()
    app.include_router(projects_api.router, prefix="/api")

    @app.middleware("http")
    async def synthetic_session(request, call_next):
        request.state.nabla_auth = {"kind": "session", "session": "synthetic-session"}
        return await call_next(request)

    manager = project_add.ProjectAddManager()
    app.state.project_add_manager = manager
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            yield client, app
    finally:
        await manager.close()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "local repo"
    path.mkdir()
    result = subprocess.run(
        ["git", "-C", str(path), "-c", "core.fsmonitor=false", "-c", "init.templateDir=",
         "init", "--initial-branch", "main"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return path


async def _finished(client, job_id):
    async with asyncio.timeout(60):
        while True:
            response = await client.get(f"/api/projects/jobs/{job_id}")
            assert response.status_code == 200, response.text
            job = response.json()
            if job["status"] in {"completed", "failed", "cancelled"}:
                return job
            await asyncio.sleep(0.01)


async def test_managed_retry_and_first_prompt_never_overwrite_a_manual_title(api, tmp_path):
    client, _ = api
    body = {"source": "managed", "request_id": "a" * 32}
    first, second = await asyncio.gather(*(client.post("/api/projects", json=body) for _ in range(2)))
    assert first.status_code == second.status_code == 200
    project = first.json()["project"]
    assert second.json()["project"] == project
    assert projects.list_projects() == [project]
    root = tmp_path / "data" / "managed-projects"
    assert list(root.iterdir()) == [root / body["request_id"]]
    assert Path(project["clones"][0]["path"]) == root / body["request_id"]
    assert (root / body["request_id"] / ".git" / "refs" / "heads" / "main").exists()
    assert project["name"] == "Untitled project"
    url = "/api/projects/" + project["project_id"]
    suggested = (await client.patch(url, json={"first_prompt": "  Build   a calendar  "})).json()
    assert suggested["name"] == "Build a calendar" and suggested["managed"]["name_source"] == "prompt"
    assert (await client.patch(url, json={"first_prompt": "Next"})).json() == suggested
    for title in ("Calendar", "Untitled project"):
        manual = (await client.patch(url, json={"name": title})).json()
        assert manual["name"] == title and manual["managed"]["name_source"] == "manual"
        assert (await client.patch(url, json={"first_prompt": "Late reply"})).json() == manual
        assert (await client.post("/api/projects", json=body)).json()["project"] == manual
    assert (await client.patch(url, json={"managed": {"name_source": "default"}})).status_code == 400


async def test_managed_destination_is_not_a_general_data_folder_exception(api, tmp_path):
    client, _ = api
    data = tmp_path / "data"
    key = "b" * 32
    for folder in (data / "config" / key, data / "managed-projects" / key):
        for body in ({"source": "new", "path": str(folder)},
                     {"source": "managed", "request_id": key, "path": str(folder)}):
            assert (await client.post("/api/projects", json=body)).status_code == 400
    for key in ("../config", "..\\config", "b" * 32 + "/..", None):
        assert (await client.post("/api/projects", json={"source": "managed", "request_id": key})).status_code == 400
    assert not (data / "managed-projects").exists()
    assert projects.list_projects() == []


@pytest.mark.parametrize("leaf", [False, True])
async def test_managed_rejects_linked_root_or_destination(api, tmp_path, leaf):
    client, _ = api
    key = "c" * 32
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "data" / "managed-projects"
    if leaf:
        link.mkdir()
        link /= key
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    response = await client.post("/api/projects", json={"source": "managed", "request_id": key})
    assert response.status_code == 400
    assert not list(outside.iterdir()) and projects.list_projects() == []


async def test_local_add_job_list_read_and_settings_patch(api, repo):
    client, app = api
    assert (await client.get("/api/projects")).json() == []
    response = await client.post("/api/projects", json={
        "source": "local", "path": str(repo), "name": "Local project", "github_status": False,
    })
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["source"] == "local" and accepted["job_id"]
    job = await _finished(client, accepted["job_id"])
    assert job["status"] == "completed", job
    project = job["project"]
    project_id = project["project_id"]
    assert project["name"] == "Local project"
    assert (await client.get("/api/projects")).json() == [project]
    assert (await client.get(f"/api/projects/{project_id}")).json() == project
    assert app.state.project_add_manager.get(job["job_id"]) == job

    updated = await client.patch(f"/api/projects/{project_id}", json={
        "name": "Renamed", "github_status": True, "limits": {"max_worktrees": 3},
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Renamed"
    assert updated.json()["github_status"] is True
    assert updated.json()["limits"]["max_worktrees"] == 3
    assert updated.json()["clones"] == project["clones"]
    hidden = await client.patch(f"/api/projects/{project_id}", json={"hidden": True})
    assert hidden.status_code == 200
    assert (await client.get("/api/projects")).json() == []
    assert (await client.get("/api/projects?include_hidden=true")).json() == [hidden.json()]


async def test_job_and_project_missing_are_404(api):
    client, _ = api
    for method, url in (
        ("get", "/api/projects/jobs/unknown"),
        ("delete", "/api/projects/jobs/unknown"),
        ("get", "/api/projects/0000000000000000"),
        ("patch", "/api/projects/0000000000000000"),
    ):
        kwargs = {"json": {"name": "Missing"}} if method == "patch" else {}
        response = await client.request(method, url, **kwargs)
        assert response.status_code == 404, response.text


async def test_settings_identity_cannot_be_patched(api, repo):
    client, _ = api
    project = projects.add_project(str(repo))
    response = await client.patch(f"/api/projects/{project['project_id']}",
                                  json={"project_key": "replacement", "clones": []})
    assert response.status_code == 400
    assert projects.get_project(project["project_id"]) == project


@pytest.mark.no_api_auth
@pytest.mark.parametrize("mode", ["none", "all"])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("field", ["setup", "worktree_root"])
async def test_project_execution_settings_require_a_real_browser_session(
        monkeypatch, tmp_path, repo, mode, method, field):
    from backend.main import create_app

    settings = ({"setup": [{"argv": ["synthetic-setup-command"], "timeout_s": 30}]}
                if field == "setup" else {"worktree_root": str(tmp_path / "worktrees")})
    before = projects.add_project(str(repo)) if method == "PATCH" else None
    route = f"/api/projects/{before['project_id']}" if before else "/api/projects"
    payload = settings if before else {"source": "local", "path": str(repo), "settings": settings}
    app = create_app()
    manager = app.state.project_add_manager
    calls = []
    original_start, original_update = manager.start, projects.update_project

    async def observed_start(*args, **kwargs):
        calls.append("start")
        return await original_start(*args, **kwargs)

    def observed_update(*args, **kwargs):
        calls.append("update")
        return original_update(*args, **kwargs)

    monkeypatch.setattr(manager, "start", observed_start)
    monkeypatch.setattr(projects, "update_project", observed_update)
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            token = "nabla-test-api-token-0123456789abcdefghijklm"
            denied = await client.request(method, route, headers={"Authorization": "Bearer " + token},
                                          json=payload)
            assert denied.status_code == 403, denied.text
            assert denied.json()["needs"] == "session"
            assert calls == []
            assert projects.list_projects() == ([before] if before else [])
            assert (await client.post("/api/auth/login", json={"token": token})).status_code == 200
            accepted = await client.request(method, route, json=payload)
            assert accepted.status_code == (200 if before else 202), accepted.text
            if before:
                saved = accepted.json()
            else:
                job = await _finished(client, accepted.json()["job_id"])
                assert job["status"] == "completed", job
                saved = job["project"]
            assert saved[field] == settings[field]
            assert projects.get_project(saved["project_id"])[field] == settings[field]
            assert calls == (["update"] if before else ["start"])
    finally:
        await manager.close()


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.parametrize("field", ["setup", "worktree_root"])
async def test_project_execution_settings_reject_connection_keys_before_writes(monkeypatch, method, field):
    app = FastAPI()
    app.include_router(projects_api.router, prefix="/api")

    @app.exception_handler(HumanRequired)
    async def human_required(request, exc):
        return JSONResponse({"needs": exc.needs}, status_code=exc.status)

    @app.middleware("http")
    async def synthetic_connection(request, call_next):
        request.state.nabla_auth = {"kind": "connection"}
        return await call_next(request)

    calls = []

    class ObservedManager:
        async def start(self, payload):
            calls.append("start")
            return {"job_id": "synthetic-job", "status": "queued"}

    def observed_update(*args):
        calls.append("update")
        return {}

    app.state.project_add_manager = ObservedManager()
    monkeypatch.setattr(projects, "update_project", observed_update)
    settings = {field: [] if field == "setup" else None}
    payload = {"source": "local", "settings": settings} if method == "POST" else settings
    route = "/api/projects" if method == "POST" else "/api/projects/0000000000000000"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as client:
        denied = await client.request(method, route, json=payload)
    assert denied.status_code == 403 and denied.json()["needs"] == "session", denied.text
    assert calls == []


async def test_sources_advertise_backend_support_and_github_availability(api):
    client, _ = api
    response = await client.get("/api/projects/sources")
    assert response.status_code == 200
    data = response.json()
    assert set(data["sources"]) == {"local", "github", "url", "new"}
    for source in ("local", "url", "new"):
        assert data["sources"][source]["available"] is True
    assert data["sources"]["github"]["available"] is False
    assert data["sources"]["github"]["reason"]
    assert data["create_github"]["available"] is False
    assert data["create_github"]["reason"]
    assert data["git_ready"] is True
    assert Path(data["location"]) == Path.home() / project_add.DEFAULT_FOLDER
    assert not Path(data["location"]).exists()                                     # 읽기만으로 폴더를 만들지 않는다


@pytest.mark.parametrize("body", [
    {"source": "new"}, {"source": "local"}, {"source": "url", "url": "https://github.com/octo/site.git"},
    {"source": "managed", "request_id": "e" * 32}])
async def test_a_computer_without_git_says_so_and_leaves_nothing_behind(api, repo, tmp_path, monkeypatch, body):
    client, _ = api
    monkeypatch.setattr(project_add.workspace, "find_git", lambda: None)
    assert (await client.get("/api/projects/sources?defer_github=true")).json()["git_ready"] is False
    target = {"local": {"path": str(repo)}, "managed": {}}.get(body["source"], {"path": str(tmp_path / "wanted")})
    refused = await client.post("/api/projects", json={**body, **target})
    assert refused.status_code == 400 and refused.json()["detail"] == project_add.GIT_NEEDED
    assert not (tmp_path / "wanted").exists() and not (tmp_path / "data" / "managed-projects").exists()
    assert projects.list_projects() == []


async def test_local_sources_and_creation_do_not_wait_for_github(api, tmp_path, monkeypatch):
    client, _ = api
    checking = asyncio.Event()
    release = asyncio.Event()
    probes = 0

    async def slow_github():
        nonlocal probes
        probes += 1
        checking.set()
        await release.wait()
        return {"available": True, "reason": None}

    monkeypatch.setattr(project_add, "github_status", slow_github)
    full = asyncio.create_task(client.get("/api/projects/sources"))
    try:
        async with asyncio.timeout(10):
            await checking.wait()
            quick = (await client.get("/api/projects/sources?defer_github=true")).json()
            assert quick["github_pending"] is True
            for source in ("new", "local", "url"):
                assert quick["sources"][source]["available"] is True
            assert quick["sources"]["github"]["available"] is False
            assert quick["create_github"]["available"] is False
            accepted = await client.post("/api/projects", json={"source": "new", "path": str(tmp_path / "new")})
            assert accepted.status_code == 202
            job_id = accepted.json()["job_id"]
            job = await _finished(client, job_id)
            assert job["status"] == "completed", job
            assert not job["project"]["github_status"]
            assert not full.done() and probes == 1
    finally:
        release.set()
        result = (await full).json()
    assert result["sources"]["github"]["available"] and result["create_github"]["available"]
    assert result["create_github"]["default_visibility"] == "private"


async def test_job_wait_is_bounded_and_does_not_cancel_creation(api, tmp_path, monkeypatch):
    client, _ = api
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause_init(*args, **kwargs):
        entered.set()
        await release.wait()
        raise project_add.ProjectAddError("Initialization failed")

    monkeypatch.setattr(project_add, "_run_command", pause_init)
    accepted = await client.post("/api/projects", json={"source": "new", "path": str(tmp_path / "new")})
    path = "/api/projects/jobs/" + accepted.json()["job_id"]
    async with asyncio.timeout(10):
        await entered.wait()
        assert (await client.get(path + "?wait_ms=1")).json()["status"] == "running"
        assert (await client.get(path + "?wait_ms=999999")).status_code == 422
        assert (await client.get("/api/projects/jobs/missing?wait_ms=1000")).status_code == 404
        waiting = asyncio.create_task(client.get(path + "?wait_ms=1000"))
        await asyncio.sleep(0)
        assert (await client.get(path)).json()["status"] == "running"
        release.set()
        result = (await waiting).json()
        assert result["status"] == "failed" and result["error"] == "Initialization failed"
        assert not (tmp_path / "new").exists()
        assert (await client.get(path)).json() == result


@pytest.mark.parametrize("kind", [None, "token", "session", "connection", "tailnet"])
async def test_external_creation_requires_a_browser_session_before_manager(monkeypatch, tmp_path, kind):
    app = FastAPI()
    app.include_router(projects_api.router, prefix="/api")

    @app.exception_handler(HumanRequired)
    async def human_required(request, exc):
        return JSONResponse({"detail": "Browser session required", "needs": exc.needs}, status_code=exc.status)

    @app.middleware("http")
    async def synthetic_auth(request, call_next):
        request.state.nabla_auth = {"kind": kind, "session": "synthetic-session"} if kind else {}
        return await call_next(request)

    calls = []

    class ApprovedManager:
        async def start(self, payload, *, allow_external=False):
            assert kind == "session" and allow_external is True
            calls.append(payload)
            return {"job_id": "synthetic-job", "status": "queued"}

    app.state.project_add_manager = ApprovedManager()
    target = tmp_path / "must-not-exist"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as client:
        response = await client.post("/api/projects", json={
            "source": "new", "path": str(target), "create_github": True, "repository": "sample/created",
        })
    assert response.status_code == (202 if kind == "session" else 403)
    assert bool(calls) == (kind == "session")
    if kind != "session":
        assert response.json()["needs"] == "session"
    assert not target.exists() and projects.list_projects() == []


async def test_github_discovery_passes_query_and_owner_without_starting_a_job(api, monkeypatch):
    client, _ = api
    calls = []
    expected = {"available": True, "reason": None, "repositories": [
        {"repository": "sample/tools", "description": "Example tools", "private": True},
    ]}

    async def discover(query="", owner=None):
        calls.append((query, owner))
        return expected

    monkeypatch.setattr(project_add, "github_repositories", discover)
    response = await client.get("/api/projects/github/repositories", params={"q": "tools", "owner": "sample"})
    assert response.status_code == 200 and response.json() == expected
    assert calls == [("tools", "sample")]
    assert projects.list_projects() == []


async def test_github_discovery_validation_errors_are_400(api, monkeypatch):
    client, _ = api

    async def invalid(query="", owner=None):
        raise project_add.ProjectAddError("Invalid GitHub owner")

    monkeypatch.setattr(project_add, "github_repositories", invalid)
    response = await client.get("/api/projects/github/repositories", params={"owner": "--help"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid GitHub owner"


async def test_bad_inputs_are_400_without_echoing_url_userinfo(api, tmp_path):
    client, _ = api
    target = tmp_path / "never-created"
    # 문자열은 합성 표식이다. 실제 자격 파일이나 로그인 상태는 읽지 않는다.
    userinfo = "synthetic-user:synthetic-pass"
    response = await client.post("/api/projects", json={
        "source": "url", "path": str(target),
        "url": f"https://{userinfo}@example.invalid/owner/repo.git",
    })
    assert response.status_code == 400, response.text
    assert all(part not in response.text for part in userinfo.split(":"))
    assert not target.exists() and projects.list_projects() == []


async def test_cancel_completed_job_does_not_unregister_project(api, repo):
    client, _ = api
    response = await client.post("/api/projects", json={"source": "local", "path": str(repo)})
    job = await _finished(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    cancelled = await client.delete(f"/api/projects/jobs/{job['job_id']}")
    assert cancelled.status_code == 200 and cancelled.json() == job
    assert projects.list_projects() == [job["project"]]
    assert (repo / ".git").is_dir()


def test_production_apps_have_separate_managers_and_close_them(monkeypatch):
    from backend import main

    closed = []
    original = project_add.ProjectAddManager

    class TrackingManager(original):
        async def close(self):
            closed.append(self)
            await super().close()

    monkeypatch.setattr(project_add, "ProjectAddManager", TrackingManager)
    first, second = main.create_app(), main.create_app()
    assert first.state.project_add_manager is not second.state.project_add_manager
    for app in (first, second):
        with TestClient(app) as client:
            response = client.get("/api/projects")
            assert response.status_code == 200 and response.json() == []
            sources = client.get("/api/projects/sources")
            assert sources.status_code == 200
            assert sources.json()["create_github"]["available"] is False
    assert closed == [first.state.project_add_manager, second.state.project_add_manager]


@pytest.mark.no_api_auth
def test_production_routes_use_existing_authentication():
    from backend.main import create_app

    with TestClient(create_app()) as client:
        for method, route, kwargs in (
            ("get", "/api/projects", {}),
            ("post", "/api/projects", {"json": {"source": "new", "path": "unused"}}),
            ("get", "/api/projects/sources", {}),
            ("get", "/api/projects/github/repositories", {}),
            ("get", "/api/projects/jobs/missing", {}),
            ("delete", "/api/projects/jobs/missing", {}),
            ("get", "/api/projects/0000000000000000", {}),
            ("patch", "/api/projects/0000000000000000", {"json": {"name": "Unused"}}),
        ):
            response = client.request(method, route, **kwargs)
            assert response.status_code == 401, (route, response.text)
