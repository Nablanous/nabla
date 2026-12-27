"""프로젝트 소스 추가의 부작용·폴더 소유권·취소를 임시 Git 레포로 검증한다."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import project_add, projects


@pytest.fixture(autouse=True)
def _isolated_project_registry(monkeypatch, tmp_path):
    """등록소와 Git 설정을 밀폐하고 모든 비로컬 프로세스를 거절한다."""
    data_root = tmp_path / "data"
    data_root.mkdir()
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("", encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    spawn = asyncio.create_subprocess_exec

    async def local_git_only(*argv, **kwargs):
        assert Path(str(argv[0])).stem.lower() == "git", "A test tried to launch a real non-Git CLI"
        assert kwargs.get("shell") in (None, False)
        assert not any("://" in str(arg) or str(arg).startswith("git@") for arg in argv), \
            "A test tried to reach a network remote"
        return await spawn(*argv, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", local_git_only)
    return data_root / "config" / "projects.json"


@pytest.fixture
async def manager():
    instance = project_add.ProjectAddManager()
    try:
        yield instance
    finally:
        await instance.close()


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "-c", "core.fsmonitor=false", "-c", "init.templateDir=", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def make_repo(tmp_path):
    def make(name="repo", *, commit=True):
        path = tmp_path / name
        path.mkdir()
        _git(path, "init", "--initial-branch", "main")
        if commit:
            (path / "tracked.txt").write_text("local fixture\n", encoding="utf-8")
            _git(path, "add", "tracked.txt")
            _git(path, "-c", "user.name=Project test", "-c", "user.email=project@example.test",
                 "-c", "commit.gpgsign=false", "commit", "-m", "Initial")
        return path
    return make


async def _finished(manager, job_id, *, snapshots=None):
    async with asyncio.timeout(60):
        while True:
            job = manager.get(job_id)
            if snapshots is not None:
                snapshots.append(job)
            if job["status"] in {"completed", "failed", "cancelled"}:
                return job
            await asyncio.sleep(0.01)


async def test_local_registration_is_idempotent_and_does_not_modify_checkout(manager, make_repo):
    repo = make_repo()
    before = _git(repo, "rev-parse", "HEAD")
    payload = {"source": "local", "path": str(repo), "name": "Local project"}
    first = await _finished(manager, (await manager.start(payload))["job_id"])
    again = await _finished(manager, (await manager.start({"source": "local", "path": str(repo)}))["job_id"])
    assert first["status"] == again["status"] == "completed", (first, again)
    assert first["project"] == again["project"]
    assert projects.list_projects() == [first["project"]]
    assert len(first["project"]["clones"]) == 1
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


async def test_existing_project_keeps_omitted_and_nested_settings(manager, make_repo):
    repo = make_repo()
    initial = projects.add_project(
        str(repo), name="Keep name", default_branch="main", github_status=True,
        limits={"max_worktrees": 20, "min_free_gb": 25}, autonomy={"stage": "N3", "paused": False},
    )
    job = await _finished(manager, (await manager.start({
        "source": "local", "path": str(repo),
        "settings": {"limits": {"max_worktrees": 3}, "autonomy": {"paused": True}},
    }))["job_id"])
    assert job["status"] == "completed", job
    project = job["project"]
    assert project["project_id"] == initial["project_id"]
    assert project["name"] == "Keep name" and project["default_branch"] == "main"
    assert project["github_status"] is True
    assert project["limits"] == {"max_worktrees": 3, "min_free_gb": 25}
    assert project["autonomy"] == {"stage": "N3", "paused": True}


async def test_existing_local_checkout_can_be_registered_when_it_is_the_data_root(manager, make_repo, monkeypatch):
    repo = make_repo()
    head = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("NABLA_ROOT", str(repo))
    job = await _finished(manager, (await manager.start({
        "source": "local", "path": str(repo), "github_status": False,
    }))["job_id"])
    assert job["status"] == "completed", job
    assert Path(job["project"]["clones"][0]["path"]) == repo
    assert projects.list_projects() == [job["project"]]
    assert _git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("source", ["new", "local"])
async def test_initialization_inside_data_root_is_rejected(manager, tmp_path, source):
    target = tmp_path / "data" / "no-write"
    if source == "local":
        target.mkdir()
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": source, "path": str(target), "initialize": True})
    assert not (target / ".git").exists() and projects.list_projects() == []


@pytest.mark.parametrize("existing_empty", [False, True])
async def test_clone_folder_remote_into_new_or_existing_empty_target(manager, make_repo, tmp_path, existing_empty):
    remote = make_repo("remote")
    target = tmp_path / "cloned repo"
    if existing_empty:
        target.mkdir()
    job = await _finished(manager, (await manager.start({
        "source": "url", "url": str(remote), "path": str(target), "name": "Clone",
    }))["job_id"])
    assert job["status"] == "completed", job
    assert job["progress"] == 100 and job["stage"] == "completed"
    assert (target / "tracked.txt").read_text(encoding="utf-8") == "local fixture\n"
    assert _git(target, "rev-parse", "HEAD") == _git(remote, "rev-parse", "HEAD")
    assert Path(job["project"]["clones"][0]["path"]) == target
    assert projects.list_projects() == [job["project"]]


async def test_new_local_repository_needs_no_remote_or_registry_prefetch(manager, tmp_path, monkeypatch):
    commands = []
    run = project_add._run_command
    list_projects = projects.list_projects
    reads = []

    async def record(args, **kwargs):
        commands.append(args)
        return await run(args, **kwargs)

    def record_list(*args, **kwargs):
        reads.append(kwargs)
        return list_projects(*args, **kwargs)

    monkeypatch.setattr(project_add, "_run_command", record)
    monkeypatch.setattr(projects, "list_projects", record_list)
    accepted = await manager.start({"source": "new", "path": str(tmp_path / "fresh")})
    job = await _finished(manager, accepted["job_id"])
    assert job["status"] == "completed", job
    assert len(commands) == 2 and "init" in commands[0] and "commit" in commands[1]
    assert reads == []
    assert projects.get_project(job["project"]["project_id"]) == job["project"]
    assert job["project"]["default_branch"] == "main"
    assert not job["project"]["github_status"]


async def test_new_repository_has_initial_commit_and_requested_branch(manager, tmp_path):
    target = tmp_path / "new project"
    job = await _finished(manager, (await manager.start({
        "source": "new", "path": str(target), "name": "New project",
        "default_branch": "feature/start", "initialize": True, "github_status": True,
    }))["job_id"])
    assert job["status"] == "completed", job
    assert _git(target, "symbolic-ref", "--short", "HEAD") == "feature/start"
    assert _git(target, "rev-list", "--count", "HEAD") == "1"
    assert _git(target, "status", "--porcelain") == ""
    assert job["project"]["default_branch"] == "feature/start"
    assert job["project"]["github_status"] is True
    assert projects.resolve_base(job["project"]) == "feature/start"
    assert _git(target, "remote") == ""


async def test_local_non_git_folder_needs_explicit_initialize(manager, tmp_path):
    target = tmp_path / "local-folder"
    target.mkdir()
    marker = target / "notes.txt"
    marker.write_text("existing work\n", encoding="utf-8")
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "local", "path": str(target), "initialize": False})
    assert not (target / ".git").exists()
    job = await _finished(manager, (await manager.start({
        "source": "local", "path": str(target), "initialize": True,
    }))["job_id"])
    assert job["status"] == "completed", job
    assert (target / ".git").is_dir()
    assert marker.read_text(encoding="utf-8") == "existing work\n"
    assert _git(target, "rev-list", "--count", "HEAD") == "1"
    assert projects.resolve_base(job["project"])


@pytest.mark.parametrize("source", ["local", "github", "url", "new"])
async def test_external_creation_requires_trusted_approval_before_any_work(manager, tmp_path, source):
    target = tmp_path / "never-created"
    with pytest.raises(project_add.ProjectAddError, match="(?i)(deferred|creation|approval)"):
        await manager.start({"source": source, "path": str(target), "create_github": True})
    assert not target.exists() and projects.list_projects() == []


@pytest.mark.parametrize("url", [
    "--upload-pack=do-not-run", "-c core.sshCommand=do-not-run", "ext::do-not-run",
    "file://server/share/repo", "ftp://example.invalid/repo", "hg::https://example.invalid/repo",
    "https://example.invalid/repo\n--upload-pack=do-not-run",
])
async def test_dangerous_url_transports_and_options_fail_before_work(manager, tmp_path, url):
    target = tmp_path / "never-created"
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "url", "url": url, "path": str(target)})
    assert not target.exists() and projects.list_projects() == []


@pytest.mark.parametrize("url", [
    "https://synthetic-user:synthetic-pass@example.invalid/owner/repo.git",
    "https://example.invalid/owner/repo.git?access_token=synthetic-pass",
    "ssh://synthetic-user:synthetic-pass@example.invalid/owner/repo.git",
])
async def test_credential_bearing_urls_are_rejected_without_echo(manager, tmp_path, url):
    target = tmp_path / "never-created"
    with pytest.raises(project_add.ProjectAddError) as error:
        await manager.start({"source": "url", "url": url, "path": str(target)})
    assert "synthetic-user" not in str(error.value) and "synthetic-pass" not in str(error.value)
    assert not target.exists() and projects.list_projects() == []


@pytest.mark.parametrize("branch", ["--help", "../main", "main\nother", "bad.lock", "main:other", "feature//start"])
async def test_invalid_branch_cannot_create_target(manager, tmp_path, branch):
    target = tmp_path / "never-created"
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "new", "path": str(target), "default_branch": branch})
    assert not target.exists() and projects.list_projects() == []


@pytest.mark.parametrize("payload", [
    {"source": "unknown"}, {"source": "new", "path": "relative/repo"},
    {"source": "url", "url": ""}, {"source": "github", "repository": "--help"},
    {"source": "github", "repository": "owner/repo/extra"},
])
async def test_invalid_source_payloads_have_no_side_effects(manager, tmp_path, payload):
    body = {"path": str(tmp_path / "never-created"), **payload}
    with pytest.raises(project_add.ProjectAddError):
        await manager.start(body)
    assert projects.list_projects() == []


@pytest.mark.parametrize("raw", [
    r"\\server\share\repo", "//server/share/repo", r"\\?\UNC\server\share\repo",
    r"\\wsl.localhost\Ubuntu\home\example\repo", r"\\wsl$\Ubuntu\home\example\repo",
])
async def test_unc_targets_are_rejected_before_resolution(manager, monkeypatch, raw):
    resolve = Path.resolve

    def no_network_resolution(path, *args, **kwargs):
        assert not str(path).startswith(("\\\\", "//")), "UNC path reached filesystem resolution"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", no_network_resolution)
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "new", "path": raw})
    assert projects.list_projects() == []


async def test_linked_worktree_cannot_be_added(manager, make_repo, tmp_path):
    repo = make_repo()
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-b", "linked-branch", str(linked))
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "local", "path": str(linked)})
    assert projects.list_projects() == []
    assert _git(linked, "rev-parse", "HEAD") == _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("kind", ["is_symlink", "is_junction"])
async def test_reparse_target_ancestors_are_rejected_before_creation(manager, tmp_path, monkeypatch, kind):
    parent = tmp_path / "reparse-parent"
    parent.mkdir()
    target = parent / "never-created"
    original = getattr(Path, kind, lambda self: False)

    def marked(path):
        return path == parent or original(path)

    monkeypatch.setattr(Path, kind, marked, raising=False)
    with pytest.raises(project_add.ProjectAddError):
        await manager.start({"source": "new", "path": str(target)})
    assert not target.exists() and list(parent.iterdir()) == []


@pytest.mark.parametrize("source", ["new", "url"])
async def test_nonempty_target_is_never_touched(manager, make_repo, tmp_path, source):
    remote = make_repo("remote")
    target = tmp_path / "occupied"
    target.mkdir()
    sentinel = target / "keep.txt"
    sentinel.write_bytes(b"must survive\x00\xff")
    payload = {"source": source, "path": str(target)}
    if source == "url":
        payload["url"] = str(remote)
    with pytest.raises(project_add.ProjectAddError):
        await manager.start(payload)
    assert sentinel.read_bytes() == b"must survive\x00\xff"
    assert list(target.iterdir()) == [sentinel]
    assert projects.list_projects() == []


@pytest.mark.parametrize("existing_empty", [False, True])
async def test_clone_failure_cleans_only_job_owned_target(manager, tmp_path, existing_empty):
    not_a_repo = tmp_path / "not-a-repository"
    not_a_repo.mkdir()
    keep = not_a_repo / "keep.txt"
    keep.write_text("source must survive", encoding="utf-8")
    target = tmp_path / "failed-clone"
    if existing_empty:
        target.mkdir()
    job = await _finished(manager, (await manager.start({
        "source": "url", "url": str(not_a_repo), "path": str(target),
    }))["job_id"])
    assert job["status"] == "failed" and job["error"], job
    assert projects.list_projects() == []
    assert target.is_dir() if existing_empty else not target.exists()
    if existing_empty:
        assert list(target.iterdir()) == []
    assert keep.read_text(encoding="utf-8") == "source must survive"


async def test_queued_cancel_never_registers_and_completed_cancel_preserves_project(manager, make_repo):
    repo = make_repo()
    pending = await manager.start({"source": "local", "path": str(repo)})
    cancelled = await manager.cancel(pending["job_id"])
    assert cancelled["status"] == "cancelled", cancelled
    assert projects.list_projects() == []
    completed = await _finished(manager, (await manager.start({"source": "local", "path": str(repo)}))["job_id"])
    assert completed["status"] == "completed", completed
    assert await manager.cancel(completed["job_id"]) == completed
    assert projects.list_projects() == [completed["project"]]


async def test_job_snapshots_are_independent_monotone_and_safe(manager, tmp_path):
    payload = {"source": "new", "path": str(tmp_path / "new"), "settings": {"limits": {"max_worktrees": 4}}}
    accepted = await manager.start(payload)
    job_id = accepted["job_id"]
    original = copy.deepcopy(accepted)
    accepted["progress"] = -100
    payload["settings"]["limits"]["max_worktrees"] = 999
    assert manager.get(job_id) == original
    snapshots = [original]
    job = await _finished(manager, job_id, snapshots=snapshots)
    assert job["status"] == "completed", job
    assert job["project"]["limits"]["max_worktrees"] == 4
    assert all(0 <= item["progress"] <= 100 for item in snapshots)
    assert [item["progress"] for item in snapshots] == sorted(item["progress"] for item in snapshots)
    assert all(item["status"] in {"queued", "running", "completed"} for item in snapshots)
    assert all(set(item) >= {"job_id", "source", "path", "status", "stage", "progress", "project", "error", "cleanup"}
               for item in snapshots)
    assert not set(job) & {"process", "task", "stdout", "stderr", "env", "payload"}
    assert json.loads(json.dumps(job)) == job
    job["project"]["name"] = "Modified copy"
    assert manager.get(job_id)["project"]["name"] != "Modified copy"


async def test_clone_progress_never_moves_backwards_or_exceeds_bounds(manager, tmp_path, monkeypatch):
    remote = tmp_path / "local-remote"
    remote.mkdir()
    snapshots = []
    accepted = None

    async def fake_clone(args, *, cwd, timeout=30, on_stderr_line=None):
        assert "clone" in args and on_stderr_line is not None
        for line in ("Receiving objects: 80%", "Resolving deltas: 20%", "Receiving objects: 150%"):
            on_stderr_line(line)
            snapshots.append(manager.get(accepted["job_id"]))
        return SimpleNamespace(returncode=1, stdout="", stderr="synthetic failure", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", fake_clone)
    accepted = await manager.start({"source": "url", "url": str(remote), "path": str(tmp_path / "clone")})
    job = await _finished(manager, accepted["job_id"])
    assert job["status"] == "failed", job
    assert len(snapshots) == 3
    values = [snapshot["progress"] for snapshot in snapshots]
    assert all(0 <= value <= 100 for value in values) and values == sorted(values)
    assert all(snapshot["stage"] == "cloning" for snapshot in snapshots)


async def test_unknown_jobs_raise_key_error(manager):
    with pytest.raises(KeyError):
        manager.get("missing")
    with pytest.raises(KeyError):
        await manager.cancel("missing")


async def test_remote_without_head_never_infers_a_feature_branch(manager, make_repo):
    repo = make_repo()
    _git(repo, "checkout", "-b", "feature/work")
    _git(repo, "remote", "add", "origin", "https://github.com/sample/without-head.git")
    accepted = await manager.start({"source": "local", "path": str(repo), "github_status": False})
    job = await _finished(manager, accepted["job_id"])
    assert job["status"] == "failed" and "default branch" in job["error"]
    assert _git(repo, "symbolic-ref", "--short", "HEAD") == "feature/work"
    assert (repo / ".git").is_dir() and projects.list_projects() == []


async def test_bare_repository_is_not_reinitialized_when_local_init_is_confirmed(manager, tmp_path):
    bare = tmp_path / "bare.git"
    bare.mkdir()
    _git(bare, "init", "--bare")
    before = {str(path.relative_to(bare)): path.read_bytes() for path in bare.rglob("*") if path.is_file()}
    with pytest.raises(project_add.ProjectAddError, match="bare repository"):
        await manager.start({"source": "local", "path": str(bare), "initialize": True})
    after = {str(path.relative_to(bare)): path.read_bytes() for path in bare.rglob("*") if path.is_file()}
    assert after == before and not (bare / ".git").exists()
    assert projects.list_projects() == []


@pytest.mark.parametrize("existing_empty", [False, True])
@pytest.mark.parametrize("source", ["url", "github"])
async def test_cancel_during_clone_never_registers(manager, tmp_path, monkeypatch, existing_empty, source):
    target = tmp_path / "cancelled-clone"
    if existing_empty:
        target.mkdir()
    remote = tmp_path / "local-remote"
    remote.mkdir()
    entered = asyncio.Event()
    release = asyncio.Event()
    registered = []
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))

    async def blocked_clone(args, *, cwd, timeout=30, on_stderr_line=None):
        assert "clone" in args
        target.mkdir(exist_ok=True)
        (target / ".git").mkdir()
        entered.set()
        await release.wait()
        return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)

    def must_not_register(*args, **kwargs):
        registered.append(args)
        pytest.fail("A cancelled clone reached project registration")

    monkeypatch.setattr(project_add, "_run_command", blocked_clone)
    monkeypatch.setattr(projects, "add_project", must_not_register)
    payload = {"source": source, "path": str(target), "github_status": False}
    payload.update({"url": str(remote)} if source == "url" else {"repository": "sample/tools"})
    accepted = await manager.start(payload)
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        cancelled = await asyncio.wait_for(manager.cancel(accepted["job_id"]), timeout=5)
        assert cancelled["status"] == "cancelled", cancelled
        assert not registered and projects.list_projects() == []
        assert target.is_dir() if existing_empty else not target.exists()
    finally:
        release.set()


async def test_github_status_and_repository_discovery_use_fake_gh_only(monkeypatch):
    calls = []
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))

    async def fake_gh(args, *, cwd, timeout=30, on_stderr_line=None):
        assert "gh" in Path(str(args[0])).stem
        calls.append(list(args))
        if "auth" in args:
            return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)
        assert "repo" in args and "list" in args
        return SimpleNamespace(returncode=0, stdout=json.dumps([
            {"nameWithOwner": "sample/tools", "description": "Example tools", "isPrivate": True},
            {"nameWithOwner": "sample/docs", "description": "Documentation", "isPrivate": False},
        ]), stderr="", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", fake_gh)
    status = await project_add.github_status()
    assert status["available"] is True and not status["reason"]
    discovered = await project_add.github_repositories(query="tools", owner="sample")
    assert discovered["available"] is True and not discovered["reason"]
    assert discovered["repositories"] == [
        {"repository": "sample/tools", "description": "Example tools", "private": True},
    ]
    assert any("list" in call for call in calls)
    assert all("create" not in call and "login" not in call and "token" not in call for call in calls)


async def test_missing_gh_degrades_to_unavailable_without_process(monkeypatch):
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: None if command == "gh" else which(command))

    async def must_not_spawn(*args, **kwargs):
        pytest.fail("GitHub discovery spawned a process when gh is unavailable")

    monkeypatch.setattr(project_add, "_run_command", must_not_spawn)
    status = await project_add.github_status()
    discovered = await project_add.github_repositories()
    assert status["available"] is False and status["reason"]
    assert discovered["available"] is False and discovered["reason"]
    assert discovered["repositories"] == []


@pytest.mark.parametrize("timed_out,returncode,stdout", [
    (False, 1, ""), (True, 1, ""), (False, 0, "not-json"),
])
async def test_failed_gh_discovery_does_not_echo_raw_process_output(monkeypatch, timed_out, returncode, stdout):
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))

    async def fake_gh(args, *, cwd, timeout=30, on_stderr_line=None):
        if "auth" in args:
            return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)
        return SimpleNamespace(returncode=returncode, stdout=stdout,
                               stderr="synthetic-private-process-output", timed_out=timed_out)

    monkeypatch.setattr(project_add, "_run_command", fake_gh)
    result = await project_add.github_repositories()
    assert result["available"] is False and result["reason"]
    assert result["repositories"] == []
    assert "synthetic-private-process-output" not in json.dumps(result)


@pytest.mark.parametrize("source", ["github", "url"])
async def test_github_clone_status_opt_out_skips_optional_gh_calls(manager, tmp_path, monkeypatch, make_repo, source):
    template = make_repo("template")
    target = tmp_path / "github-clone"
    calls = []
    run_command = project_add._run_command
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))

    async def fake_clone(args, *, cwd, timeout=30, on_stderr_line=None):
        calls.append(list(args))
        if "clone" not in args:
            assert Path(str(args[0])).stem.lower() == "git"
            return await run_command(args, cwd=cwd, timeout=timeout, on_stderr_line=on_stderr_line)
        assert Path(str(args[0])).stem.lower() == ("gh" if source == "github" else "git")
        if source == "github":
            assert args[1:3] == ["repo", "clone"]
        shutil.copytree(template, target, dirs_exist_ok=True)
        _git(target, "remote", "add", "origin", "https://github.com/sample/tools.git")
        return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", fake_clone)
    payload = {"source": source, "path": str(target), "github_status": False, "default_branch": "main"}
    payload.update({"repository": "sample/tools"} if source == "github" else
                   {"url": "https://github.com/sample/tools.git"})
    job = await _finished(manager, (await manager.start(payload))["job_id"])
    assert job["status"] == "completed", job
    assert job["project"]["project_key"] == "github.com/sample/tools"
    assert job["project"]["github_status"] is False
    gh_calls = [call for call in calls if Path(str(call[0])).stem.lower() == "gh"]
    assert len(gh_calls) == (1 if source == "github" else 0)
    assert all(call[1:3] == ["repo", "clone"] for call in gh_calls)


async def test_github_source_with_missing_cli_cannot_start_clone(manager, tmp_path, monkeypatch):
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: None if command == "gh" else which(command))

    async def must_not_spawn(*args, **kwargs):
        pytest.fail("GitHub clone spawned a process without gh")

    monkeypatch.setattr(project_add, "_run_command", must_not_spawn)
    target = tmp_path / "missing-gh"
    try:
        accepted = await manager.start({
            "source": "github", "repository": "sample/tools", "path": str(target), "github_status": False,
        })
    except project_add.ProjectAddError:
        pass
    else:
        failed = await _finished(manager, accepted["job_id"])
        assert failed["status"] == "failed" and failed["error"], failed
    assert projects.list_projects() == [] and not target.exists()


async def test_github_clone_does_not_persist_temporary_git_settings(manager, tmp_path, monkeypatch, make_repo):
    remote = make_repo("clone-source")
    target = tmp_path / "github-clone"
    run_command = project_add._run_command
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))

    async def forward_clone(args, *, cwd, **kwargs):
        if args[0] == "gh":
            assert args[1:3] == ["repo", "clone"]
            # gh가 전달받은 gitflags를 그대로 실제 git clone에 넘긴다.
            flags = args[args.index("--") + 1:]
            args = ["git", "-c", "protocol.file.allow=always", "clone", *flags, "--", str(remote), args[4]]
        return await run_command(args, cwd=cwd, **kwargs)

    monkeypatch.setattr(project_add, "_run_command", forward_clone)
    job = await _finished(manager, (await manager.start({
        "source": "github", "repository": "sample/tools", "path": str(target), "github_status": False,
    }))["job_id"])
    assert job["status"] == "completed", job
    config = _git(target, "config", "--local", "--list").lower()
    for setting in ("core.hookspath", "core.fsmonitor", "submodule.recurse",
                    "protocol.ext.allow", "protocol.file.allow"):
        assert setting + "=" not in config
    hooks = target / ".git" / "hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    result = await run_command([
        "git", "-c", "user.name=Project test", "-c", "user.email=project@example.test",
        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Blocked by installed hook",
    ], cwd=target)
    assert result.returncode == 1
    assert _git(target, "rev-parse", "HEAD") == _git(remote, "rev-parse", "HEAD")


@pytest.mark.parametrize("existing_empty", [False, True])
async def test_failed_gh_clone_preserves_existing_folder_and_sanitizes_error(manager, tmp_path, monkeypatch, existing_empty):
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command: "fake-gh" if command == "gh" else which(command))
    target = tmp_path / "failed-gh-clone"
    if existing_empty:
        target.mkdir()

    async def fail_clone(args, *, cwd, timeout=30, on_stderr_line=None):
        assert args[1:3] == ["repo", "clone"]
        (target / "partial.txt").write_text("partial", encoding="utf-8")
        return SimpleNamespace(returncode=1, stdout="", stderr="synthetic-private-output", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", fail_clone)
    job = await _finished(manager, (await manager.start({
        "source": "github", "repository": "sample/tools", "path": str(target), "github_status": False,
    }))["job_id"])
    assert job["status"] == "failed" and job["error"], job
    assert "synthetic-private-output" not in json.dumps(job)
    assert target.is_dir() if existing_empty else not target.exists()
    assert projects.list_projects() == []


async def test_new_project_stores_setup_without_running_and_disables_git_hooks(manager, tmp_path, monkeypatch):
    calls = []
    run_command = project_add._run_command

    async def recorded(args, *, cwd, timeout=30, on_stderr_line=None):
        assert Path(str(args[0])).stem.lower() == "git"
        calls.append(list(args))
        return await run_command(args, cwd=cwd, timeout=timeout, on_stderr_line=on_stderr_line)

    monkeypatch.setattr(project_add, "_run_command", recorded)
    setup = [{"argv": ["must-not-execute", "synthetic-argument"], "timeout_s": 5}]
    job = await _finished(manager, (await manager.start({
        "source": "new", "path": str(tmp_path / "safe-new"), "github_status": False,
        "settings": {"setup": setup},
    }))["job_id"])
    assert job["status"] == "completed", job
    assert job["project"]["setup"] == setup
    assert calls and all(f"core.hooksPath={os.devnull}" in call and "core.fsmonitor=false" in call for call in calls)
    assert any("init" in call and "--template=" in call for call in calls)
    assert any("commit" in call and "--no-verify" in call and "--no-gpg-sign" in call for call in calls)


async def test_command_environment_drops_injected_git_config_without_shell(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong-repo"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.sshCommand")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "must-not-execute")
    monkeypatch.setenv("GIT_SSH_COMMAND", "must-not-execute")
    observed = []

    async def fake_run_cli(args, **kwargs):
        observed.append(list(args))
        assert isinstance(args, list) and not kwargs.get("shell", False)
        assert kwargs["process_group"] is True
        env = kwargs["env"]
        assert env.get("GIT_CONFIG_GLOBAL") == os.devnull
        assert env.get("GIT_CONFIG_NOSYSTEM") == "1"
        assert env.get("GIT_TERMINAL_PROMPT") == "0"
        assert env.get("GIT_SSH_COMMAND") == "ssh -oBatchMode=yes -oStrictHostKeyChecking=yes"
        assert env.get("GIT_SSH_VARIANT") == "ssh"
        assert not any(key in env for key in (
            "GIT_DIR", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
        ))
        return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)

    monkeypatch.setattr(project_add.cli_common, "run_cli", fake_run_cli)
    await project_add._run_command(["git", "status", "--porcelain"], cwd=tmp_path)
    assert observed == [["git", "status", "--porcelain"]]
