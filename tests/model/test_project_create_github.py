"""원격 저장소 생성은 가짜 gh로만 검증하고 Git 작업은 임시 로컬 저장소로 한정한다."""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import project_add, projects


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    config = tmp_path / "gitconfig"
    config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    original_which = project_add.shutil.which
    monkeypatch.setattr(project_add.shutil, "which", lambda cmd, *a, **k:
                        "synthetic-gh" if cmd == "gh" else original_which(cmd, *a, **k))

    async def available():
        return {"available": True, "reason": None}

    monkeypatch.setattr(project_add, "github_status", available)
    spawn = asyncio.create_subprocess_exec

    async def local_git_only(*argv, **kwargs):
        assert Path(str(argv[0])).stem.lower() == "git", "A test tried to launch a real GitHub CLI"
        assert not {"clone", "push", "fetch", "pull", "ls-remote", "submodule"}.intersection(map(str, argv))
        return await spawn(*argv, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", local_git_only)


@pytest.fixture
async def manager():
    instance = project_add.ProjectAddManager()
    try:
        yield instance
    finally:
        await instance.close()


async def finished(manager, job_id):
    async with asyncio.timeout(60):
        while True:
            job = manager.get(job_id)
            if job["status"] in {"completed", "failed", "cancelled"}:
                return job
            await asyncio.sleep(0.01)


def creation(tmp_path, **extra):
    return {"source": "new", "path": str(tmp_path / "created"), "create_github": True,
            "repository": "sample/created", **extra}


def fake_create(monkeypatch, *, fail=False, timed_out=False, entered=None, release=None):
    real = project_add._run_command
    calls = []

    async def run(args, *, cwd, **kwargs):
        if args[0] != "gh":
            return await real(args, cwd=cwd, **kwargs)
        assert args[:3] == ["gh", "repo", "create"]
        assert "--source" in args and "--remote" in args and "--push" in args
        calls.append(list(args))
        if entered is not None:
            entered.set()
            await release.wait()
        if fail or timed_out:
            return SimpleNamespace(returncode=1 if fail else 0, timed_out=timed_out,
                                   stdout="synthetic-private-output", stderr="synthetic-private-output")
        # 원격 추가만 한다. push나 GitHub 네트워크 요청은 실행하지 않는다.
        remote = args[args.index("--remote") + 1]
        await real(project_add._git_args("remote", "add", remote, "https://github.com/" + args[3] + ".git"), cwd=cwd)
        return SimpleNamespace(returncode=0, timed_out=False, stdout="", stderr="")

    monkeypatch.setattr(project_add, "_run_command", run)
    return calls


@pytest.mark.parametrize("options,visibility,branch,remote", [
    ({}, "private", "main", "origin"),
    ({"visibility": "public", "default_branch": "dev/start"}, "public", "dev/start", "origin"),
    ({"settings": {"remote": "upstream"}}, "private", "main", "upstream"),
])
async def test_approved_creation_initializes_pushes_and_registers_without_network(manager, monkeypatch, tmp_path, options, visibility, branch, remote):
    calls = fake_create(monkeypatch)
    job = await finished(manager, (await manager.start(creation(tmp_path, **options), allow_external=True))["job_id"])
    assert job["status"] == "completed", job
    assert len(calls) == 1 and ("--" + visibility) in calls[0]
    assert calls[0][calls[0].index("--remote") + 1] == remote
    assert job["external_repository"] == {"repository": "sample/created", "visibility": visibility, "state": "created"}
    assert job["project"]["project_key"] == "github.com/sample/created"
    assert job["project"]["default_branch"] == branch
    assert job["project"]["remote"] == remote
    assert job["project"]["github_status"] is True
    assert projects.list_projects() == [job["project"]]
    git = subprocess.run(["git", "-C", job["path"], "rev-list", "--count", "HEAD"],
                         capture_output=True, text=True, timeout=30)
    assert git.returncode == 0 and git.stdout.strip() == "1"


@pytest.mark.parametrize("fail,timed_out", [(True, False), (False, True)])
async def test_failed_creation_preserves_uncertain_remote_metadata_and_cleans_only_local_job(manager, monkeypatch, tmp_path, fail, timed_out):
    calls = fake_create(monkeypatch, fail=fail, timed_out=timed_out)
    job = await finished(manager, (await manager.start(creation(tmp_path), allow_external=True))["job_id"])
    assert job["status"] == "failed" and len(calls) == 1
    assert job["external_repository"]["state"] == "unknown"
    assert "check GitHub" in job["error"] and "synthetic-private-output" not in json.dumps(job)
    assert not Path(job["path"]).exists() and projects.list_projects() == []


@pytest.mark.parametrize("patch", [{"source": "local"}, {"source": "url"}, {"source": "github"},
                                    {"visibility": "internal"}, {"repository": "--bad/name"}])
async def test_creation_validation_precedes_side_effects(manager, tmp_path, patch):
    with pytest.raises(project_add.ProjectAddError):
        await manager.start(creation(tmp_path, **patch), allow_external=True)
    assert not (tmp_path / "created").exists() and projects.list_projects() == []


async def test_creation_requires_trusted_proof_not_a_payload_field(manager, tmp_path):
    with pytest.raises(project_add.ProjectAddError, match="browser session"):
        await manager.start(creation(tmp_path, allow_external=True))
    assert not (tmp_path / "created").exists()


async def test_unavailable_login_fails_before_creating_a_folder(manager, monkeypatch, tmp_path):
    async def unavailable():
        return {"available": False, "reason": "Synthetic CLI is signed out"}

    monkeypatch.setattr(project_add, "github_status", unavailable)
    with pytest.raises(project_add.ProjectAddError, match="authenticated"):
        await manager.start(creation(tmp_path), allow_external=True)
    assert not (tmp_path / "created").exists()


async def test_registration_failure_keeps_created_remote_metadata_and_never_deletes_remote(manager, monkeypatch, tmp_path):
    calls = fake_create(monkeypatch)

    def fail_registration(*args, **kwargs):
        raise projects.ProjectError("synthetic registry failure")

    monkeypatch.setattr(projects, "add_project", fail_registration)
    job = await finished(manager, (await manager.start(creation(tmp_path), allow_external=True))["job_id"])
    assert job["status"] == "failed" and job["external_repository"]["state"] == "created"
    assert "check GitHub" in job["error"]
    assert len(calls) == 1 and calls[0][:3] == ["gh", "repo", "create"]
    assert not Path(job["path"]).exists() and projects.list_projects() == []


async def test_cancel_request_disconnect_cannot_interrupt_started_external_creation(manager, monkeypatch, tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = fake_create(monkeypatch, entered=entered, release=release)
    accepted = await manager.start(creation(tmp_path), allow_external=True)
    try:
        await asyncio.wait_for(entered.wait(), timeout=60)
        cancellation = asyncio.create_task(manager.cancel(accepted["job_id"]))
        await asyncio.sleep(0)
        assert not cancellation.done()
        cancellation.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancellation
        release.set()
        job = await finished(manager, accepted["job_id"])
        assert job["status"] == "completed" and len(calls) == 1
        assert Path(job["path"]).is_dir() and projects.list_projects() == [job["project"]]
    finally:
        release.set()
