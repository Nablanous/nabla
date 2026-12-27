"""실제 임시 Git 레포로 worktree 생성의 격리·추적·복구 경계를 검증한다."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from _git_template import copy_repo, git_args
from backend import atomic_io, filelock, hostpath, procinfo, projects, worktrees


@pytest.fixture(autouse=True)
def isolated_worktrees(monkeypatch, tmp_path):
    """사용자 홈·Git 전역 설정·실제 데이터 뿌리를 시험에서 분리한다."""
    root = tmp_path / "data"
    root.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    global_config = tmp_path / "gitconfig"
    global_config.write_text("", encoding="utf-8")
    template = tmp_path / "git-template"
    template.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template))
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("GCM_INTERACTIVE", "never")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return root


def _git_result(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), "-c", "core.fsmonitor=false", *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )


def _git(path, *args):
    result = _git_result(path, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def make_repo(tmp_path):
    def make(name="repo"):
        return copy_repo(
            tmp_path / name,
            branch="main",
            files={
                "tracked.txt": b"base content\n",
                ".gitignore": "node_modules/\n.venv/\nsetup-result.json\n",
            },
            message="Initial",
            author=("Worktree test", "worktree@example.test"),
        )
    return make


def _register(repo, **settings):
    settings.setdefault("fetch", "never")
    settings.setdefault("limits", {"max_worktrees": 20, "min_free_gb": 0})
    return projects.add_project(str(repo), **settings)


def _is_add(argv):
    return isinstance(argv, (list, tuple)) and "worktree" in argv and "add" in argv


def _ledger(root):
    return root / "config" / "worktrees.json"


def _change_row(root, worktree_id, **changes):
    path = _ledger(root)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["worktrees"][worktree_id].update(copy.deepcopy(changes))
    atomic_io.write_json(path, doc)


def _tamper_project_root(root, worktree_root):
    """등록 뒤 디스크나 호스트 설정이 바뀌어도 만들기에서 다시 거절해야 한다."""
    path = root / "config" / "projects.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["projects"][0]["worktree_root"] = str(worktree_root)
    atomic_io.write_json(path, doc)


def _link_directory(target, link):
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_create_uses_no_track_and_fixed_sha_without_touching_main(make_repo, monkeypatch, isolated_worktrees):
    repo = make_repo("한글 project")
    project = _register(repo)
    base_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "tracked.txt").write_bytes(b"human unfinished\r\n\x00content")
    (repo / "untracked.txt").write_bytes(b"human untracked")
    before = (_git(repo, "rev-parse", "HEAD"), _git(repo, "symbolic-ref", "HEAD"),
              (repo / "tracked.txt").read_bytes(), (repo / ".git" / "index").read_bytes(),
              _git(repo, "status", "--porcelain=v1", "--untracked-files=all"))
    run = worktrees.run_sync
    additions = []

    def spy(argv, **kwargs):
        if _is_add(argv):
            additions.append(list(argv))
        return run(argv, **kwargs)

    monkeypatch.setattr(worktrees, "run_sync", spy)
    progress = []
    row = worktrees.create_worktree(project["project_id"], branch="topic/isolated", progress=progress.append)

    assert len(additions) == 1
    argv = additions[0]
    assert "--no-track" in argv
    assert argv[-1] == base_sha
    assert argv[argv.index("-b") + 1] == "topic/isolated"
    path = Path(row["path"])
    assert path.parent == repo.parent / f"{repo.name}-worktrees"
    assert path.name == "isolated"
    assert row["base"]["sha"] == base_sha
    assert _git(path, "rev-parse", "HEAD") == base_sha
    assert _git_result(path, "config", "--get", "branch.topic/isolated.remote").returncode == 1
    assert _git_result(path, "rev-parse", "--abbrev-ref", "@{upstream}").returncode != 0
    assert row["state"] == "idle"
    assert row["setup"]["status"] == "not_needed"
    assert row["warnings"] == []
    phases = [(event["stage"], event["status"]) for event in progress]
    assert ("Worktree", "started") in phases and ("Worktree", "completed") in phases
    assert ("Files", "deferred") in phases and ("Session", "deferred") in phases
    assert all(event["at"] for event in progress)
    assert row["progress"] == progress
    after = (_git(repo, "rev-parse", "HEAD"), _git(repo, "symbolic-ref", "HEAD"),
             (repo / "tracked.txt").read_bytes(), (repo / ".git" / "index").read_bytes(),
             _git(repo, "status", "--porcelain=v1", "--untracked-files=all"))
    assert after == before
    assert (repo / "untracked.txt").read_bytes() == b"human untracked"
    assert not (isolated_worktrees / "runs").exists()
    assert worktrees.get_worktree(row["worktree_id"])["state"] == "idle"
    worktrees.acquire(row["worktree_id"], "probe")
    worktrees.release(row["worktree_id"], "probe")


def test_remote_ref_control_proves_no_track_prevents_automatic_upstream(make_repo, tmp_path):
    """SHA로 만드는 시험만으로는 --no-track 제거 변이를 잡을 수 없다."""
    repo = make_repo()
    remote = make_repo("remote")
    _git(repo, "remote", "add", "origin", str(remote))
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", sha)
    _git(repo, "config", "branch.autoSetupMerge", "true")
    _git(repo, "worktree", "add", "-b", "control/tracked", str(tmp_path / "tracked"), "origin/main")
    _git(repo, "worktree", "add", "--no-track", "-b", "control/untracked", str(tmp_path / "untracked"), "origin/main")
    assert _git(repo, "config", "--get", "branch.control/tracked.remote") == "origin"
    assert _git_result(repo, "config", "--get", "branch.control/untracked.remote").returncode == 1


def test_default_name_and_detached_snapshot_have_no_upstream(make_repo, monkeypatch):
    repo = make_repo()
    project = _register(repo)
    run = worktrees.run_sync
    additions = []

    def spy(argv, **kwargs):
        if _is_add(argv):
            additions.append(list(argv))
        return run(argv, **kwargs)

    monkeypatch.setattr(worktrees, "run_sync", spy)
    writable = worktrees.create_worktree(project["project_id"])
    detached = worktrees.create_worktree(project["project_id"], detached=True)
    assert writable["branch"] and _git(repo, "check-ref-format", "--branch", writable["branch"])
    assert _git_result(repo, "config", "--get", f"branch.{writable['branch']}.remote").returncode == 1
    assert Path(writable["path"]).name == writable["branch"].split("/")[-1]
    assert detached["detached"] is True
    assert detached.get("branch") is None
    assert "--detach" in additions[1] and "-b" not in additions[1]
    assert additions[1][-1] == detached["base"]["sha"]
    assert _git_result(detached["path"], "symbolic-ref", "--quiet", "HEAD").returncode != 0
    assert detached["setup"]["status"] == "not_needed"
    assert detached["state"] == "idle"


def test_upstream_postcheck_refuses_even_if_git_created_the_worktree(make_repo, monkeypatch):
    repo = make_repo()
    project = _register(repo)
    run = worktrees.run_sync
    injected = []

    def inject_upstream(argv, **kwargs):
        result = run(argv, **kwargs)
        if _is_add(argv) and result.returncode == 0:
            branch = argv[argv.index("-b") + 1]
            _git(repo, "config", f"branch.{branch}.remote", "origin")
            injected.append(branch)
        return result

    monkeypatch.setattr(worktrees, "run_sync", inject_upstream)
    with pytest.raises(worktrees.WorktreeError) as caught:
        worktrees.create_worktree(project["project_id"], branch="topic/unexpected-upstream")
    assert injected == ["topic/unexpected-upstream"]
    with pytest.raises(worktrees.WorktreeError):
        worktrees.assert_ready(caught.value.worktree_id)


@pytest.mark.parametrize("branch", [
    "main", "master", "HEAD", "stage/platform", "stage/landing", "deploy/platform", "deploy/landing",
    "nabla/run_someone_else", "../escape", "topic/../escape", "-option", "topic/bad name", "topic/name.lock",
    "topic/name\\escape", "topic/name?", "topic/name@{1}", "topic/CON", "",
])
def test_protected_and_invalid_branch_names_are_refused(make_repo, branch):
    repo = make_repo()
    project = _register(repo)
    before = _git(repo, "worktree", "list", "--porcelain")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch=branch)
    assert _git(repo, "worktree", "list", "--porcelain") == before
    assert not [row for row in worktrees.list_worktrees() if row.get("managed", True)]


def test_custom_default_branch_is_also_protected(make_repo):
    repo = make_repo()
    _git(repo, "branch", "release")
    project = _register(repo, default_branch="release")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch="release")


@pytest.mark.parametrize("collision", ["local", "remote", "path"])
def test_existing_branch_or_destination_is_never_overwritten(make_repo, tmp_path, collision):
    repo = make_repo()
    root = tmp_path / "worktrees"
    project = _register(repo, worktree_root=root)
    sha = _git(repo, "rev-parse", "HEAD")
    if collision == "local":
        _git(repo, "branch", "topic/collision")
    elif collision == "remote":
        _git(repo, "update-ref", "refs/remotes/origin/topic/collision", sha)
    else:
        destination = root / "collision"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"must survive")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch="topic/collision")
    assert len(_git(repo, "worktree", "list", "--porcelain").split("worktree ")) == 2
    if collision == "path":
        assert (root / "collision" / "keep.txt").read_bytes() == b"must survive"


@pytest.mark.parametrize("place", ["data", "runs", "scratch", "clone", "other_clone", "linked", "home", "drive"])
def test_runtime_root_recheck_rejects_host_and_checkout_boundaries(make_repo, tmp_path, monkeypatch, isolated_worktrees, place):
    repo = make_repo()
    project = _register(repo)
    if place in {"data", "runs"}:
        root = isolated_worktrees / ("runs/worktrees" if place == "runs" else "worktrees")
    elif place == "scratch":
        scratch = tmp_path / "scratch"
        monkeypatch.setattr(hostpath, "scratch_root", lambda: scratch)
        monkeypatch.setattr(hostpath, "_ROOT", [scratch])                         # 금지 목록은 정한 뿌리의 이름만 쓴다(D613)
        root = scratch / "worktrees"
    elif place == "clone":
        root = repo / "worktrees"
    elif place == "other_clone":
        other = make_repo("other")
        _register(other)
        root = other / "worktrees"
    elif place == "linked":
        linked = tmp_path / "human-worktree"
        _git(repo, "worktree", "add", "-b", "human", str(linked))
        root = linked / "nested"
    elif place == "home":
        root = Path.home()
    else:
        root = Path(tmp_path.anchor)
    _tamper_project_root(isolated_worktrees, root)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch="topic/refused")
    assert not [row for row in worktrees.list_worktrees() if row.get("managed", True)]


@pytest.mark.parametrize("nested", [False, True])
def test_runtime_link_root_recheck_includes_windows_junctions(make_repo, tmp_path, isolated_worktrees, nested):
    repo = make_repo()
    link = tmp_path / "root-link"
    root = link / "nested" if nested else link
    project = _register(repo, worktree_root=root)
    target = tmp_path / "target"
    target.mkdir()
    _link_directory(target, link)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch="topic/refused")
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("raw", [r"\\host\share\trees", r"\\?\UNC\host\share\trees", r"\\wsl.localhost\Ubuntu\trees", "//host/share/trees"])
def test_network_root_is_refused_before_resolution(make_repo, monkeypatch, isolated_worktrees, raw):
    repo = make_repo()
    project = _register(repo)
    _tamper_project_root(isolated_worktrees, raw)
    resolve = Path.resolve

    def guarded(path, *args, **kwargs):
        assert not str(path).startswith(("\\\\", "//")), "Network path reached resolution"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", guarded)
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"])


def test_project_limit_retains_existing_worktree(make_repo, isolated_worktrees):
    repo = make_repo()
    project = _register(repo, limits={"max_worktrees": 1, "min_free_gb": 0})
    first = worktrees.create_worktree(project["project_id"], branch="topic/first")
    for state in ("idle", "setup_failed", "creating", "active"):
        _change_row(isolated_worktrees, first["worktree_id"], state=state)
        with pytest.raises(worktrees.WorktreeError):
            worktrees.create_worktree(project["project_id"], branch="topic/second")
    assert Path(first["path"]).is_dir()
    assert len(worktrees.list_worktrees(project["project_id"])) == 1


def test_insufficient_space_refuses_before_git_worktree_add(make_repo, monkeypatch):
    repo = make_repo()
    project = _register(repo, limits={"max_worktrees": 20, "min_free_gb": 10})
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(total=100 * 2**30, used=91 * 2**30, free=9 * 2**30))
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], branch="topic/no-space")
    assert _git_result(repo, "show-ref", "--verify", "refs/heads/topic/no-space").returncode != 0
    assert not [row for row in worktrees.list_worktrees() if row.get("managed", True)]


def test_fetch_failure_warns_and_uses_last_known_commit(make_repo, monkeypatch):
    repo = make_repo()
    remote = make_repo("local-remote")
    _git(repo, "remote", "add", "origin", str(remote))
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", sha)
    project = _register(repo, default_branch="origin/main", fetch="before_create")
    run = worktrees.run_sync
    fetches = []

    def fail_fetch(argv, **kwargs):
        if isinstance(argv, (list, tuple)) and "fetch" in argv:
            fetches.append((list(argv), kwargs))
            return subprocess.CompletedProcess(argv, 1, "", "Artificial fetch failure")
        return run(argv, **kwargs)

    monkeypatch.setattr(worktrees, "run_sync", fail_fetch)
    row = worktrees.create_worktree(project["project_id"], branch="topic/cached")
    assert len(fetches) == 1
    argv = fetches[0][0]
    assert argv[argv.index("fetch"):] == ["fetch", "--no-tags", "--end-of-options", "origin", "main"]
    assert fetches[0][1]["timeout"] == 60
    assert fetches[0][1]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert fetches[0][1]["env"]["GCM_INTERACTIVE"] == "never"
    assert row["base"]["sha"] == sha and row["base"]["fetched"] is False
    assert row["warnings"] and "fetch" in " ".join(map(str, row["warnings"])).lower()
    assert _git(row["path"], "rev-parse", "HEAD") == sha


def test_remote_head_cannot_turn_a_local_fetch_into_a_command(make_repo, tmp_path):
    """원격이 정한 HEAD를 기본값으로 써도 fetch가 그 이름을 명령으로 실행하지 않는다."""
    remote = make_repo("local-remote")
    sha = _git(remote, "rev-parse", "HEAD")
    source = "--upload-pack=touch${IFS}fetch-option-marker"
    _git(remote, "update-ref", f"refs/heads/{source}", sha)
    _git(remote, "symbolic-ref", "HEAD", f"refs/heads/{source}")
    repo = tmp_path / "clone"
    _git(tmp_path, "clone", "--", str(remote), str(repo))
    marker = repo / "fetch-option-marker"
    assert not marker.exists()
    assert _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD") == f"refs/remotes/origin/{source}"
    project = projects.add_project(str(repo))
    assert project["default_branch"] is None and project["fetch"] == "before_create"

    row = worktrees.create_worktree(project["project_id"])

    assert not marker.exists(), "Remote HEAD was executed as a Git fetch option"
    assert row["state"] == "idle"
    assert row["base"] == {"ref": f"refs/remotes/origin/{source}", "sha": sha, "fetched": False}
    assert row["warnings"] == ["Could not fetch the project base; using the last available local commit"]
    assert _git(row["path"], "rev-parse", "HEAD") == sha


@pytest.mark.parametrize("remote,ref", [
    ("origin", "origin/--upload-pack=command"),
    ("origin", "refs/remotes/origin/--upload-pack=command"),
    ("origin", "refs/heads/--upload-pack=command"),
    ("-origin", "main"),
])
def test_option_shaped_fetch_inputs_are_never_fetched(monkeypatch, tmp_path, remote, ref):
    sha = "a" * 40
    calls = []

    def git(path, *args, **kwargs):
        calls.append(args)
        if args == ("remote",):
            return subprocess.CompletedProcess(args, 0, remote + "\n", "")
        assert args[0] == "rev-parse", "Option-shaped input reached Git fetch"
        return subprocess.CompletedProcess(args, 0, sha + "\n", "")

    monkeypatch.setattr(projects, "resolve_base", lambda *args, **kwargs: ref)
    monkeypatch.setattr(worktrees, "_git", git)
    warnings = []

    base = worktrees._base({"remote": remote}, {"path": str(tmp_path), "repo_id": "test-clone"}, None, warnings)

    assert all(args[0] != "fetch" for args in calls)
    assert base == {"ref": ref, "sha": sha, "fetched": False}
    assert warnings == ["Could not fetch the project base; using the last available local commit"]


def test_same_clone_creations_serialize_at_the_file_lock(make_repo, monkeypatch):
    """첫 git add를 장벽에 두어 두 번째 만들기가 같은 파일 잠금을 지나게 한다."""
    repo = make_repo()
    project = _register(repo)
    first_add = threading.Event()
    second_lock = threading.Event()
    original_lock = filelock.exclusive
    run = worktrees.run_sync
    additions = []

    @contextmanager
    def observed_lock(path, *args, **kwargs):
        if threading.current_thread().name.endswith("_1") and "worktree" in Path(path).name:
            second_lock.set()
        with original_lock(path, *args, **kwargs):
            yield

    def paused_add(argv, **kwargs):
        if _is_add(argv):
            branch = argv[argv.index("-b") + 1]
            additions.append(branch)
            if branch == "topic/first":
                first_add.set()
                assert second_lock.wait(60), "Second creation did not attempt the shared worktree lock"
                assert additions == ["topic/first"]
        return run(argv, **kwargs)

    monkeypatch.setattr(filelock, "exclusive", observed_lock)
    monkeypatch.setattr(worktrees, "run_sync", paused_add)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="worktree-create") as pool:
        first = pool.submit(worktrees.create_worktree, project["project_id"], branch="topic/first")
        assert first_add.wait(60)
        second = pool.submit(worktrees.create_worktree, project["project_id"], branch="topic/second")
        rows = [first.result(timeout=180), second.result(timeout=180)]
    assert additions == ["topic/first", "topic/second"]
    assert len({row["worktree_id"] for row in rows}) == 2
    assert {row["worktree_id"] for row in worktrees.list_worktrees()} == {row["worktree_id"] for row in rows}


@pytest.mark.parametrize("state,status,wanted_state,wanted_status", [
    ("creating", "pending", "setup_failed", "interrupted"),
    ("creating", "not_needed", "idle", "not_needed"),
    ("setup_failed", "pending", "setup_failed", "interrupted"),
    ("active", "ok", "idle", "ok"),
])
@pytest.mark.parametrize("entry", ["startup", "reclaim"])
def test_confirmed_dead_owner_recovers_ledger_on_both_paths(make_repo, monkeypatch, isolated_worktrees, state, status, wanted_state, wanted_status, entry):
    repo = make_repo()
    project = _register(repo)
    row = worktrees.create_worktree(project["project_id"], branch="topic/interrupted")
    wid = row["worktree_id"]
    worktrees.acquire(wid, "old-owner")
    _change_row(isolated_worktrees, wid, state=state, setup={"status": status})
    monkeypatch.setattr(procinfo, "alive", lambda *args, **kwargs: False)
    if entry == "startup":
        worktrees.recover()
    else:
        if wanted_status == "interrupted":
            with pytest.raises(worktrees.WorktreeError):
                worktrees.acquire(wid, "new-owner")
        else:
            worktrees.acquire(wid, "new-owner")
            worktrees.release(wid, "new-owner")
    recovered = worktrees.get_worktree(wid)
    assert recovered["state"] == wanted_state
    assert recovered["setup"]["status"] == wanted_status
    assert Path(row["path"]).is_dir()
    if wanted_status == "interrupted":
        with pytest.raises(worktrees.WorktreeError):
            worktrees.assert_ready(wid)


@pytest.mark.parametrize("alive", [True, None])
def test_live_or_unknown_owner_is_never_recovered_or_reclaimed(make_repo, monkeypatch, isolated_worktrees, alive):
    repo = make_repo()
    project = _register(repo)
    row = worktrees.create_worktree(project["project_id"], branch="topic/owned")
    wid = row["worktree_id"]
    worktrees.acquire(wid, "old-owner")
    _change_row(isolated_worktrees, wid, state="creating", setup={"status": "pending"})
    before = _ledger(isolated_worktrees).read_bytes()
    lease_path = isolated_worktrees / "config" / "worktree-leases.json"
    leases = lease_path.read_bytes()
    monkeypatch.setattr(procinfo, "alive", lambda *args, **kwargs: alive)
    worktrees.recover()
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "new-owner")
    assert _ledger(isolated_worktrees).read_bytes() == before
    assert lease_path.read_bytes() == leases


def test_releasing_a_different_owner_cannot_release_the_lease(make_repo):
    project = _register(make_repo())
    row = worktrees.create_worktree(project["project_id"], branch="topic/owned")
    wid = row["worktree_id"]
    worktrees.acquire(wid, "owner")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.release(wid, "other-owner")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(wid, "third-owner")
    worktrees.release(wid, "owner")
    worktrees.acquire(wid, "third-owner")
    worktrees.release(wid, "third-owner")


def test_explicit_base_and_clone_select_the_recorded_checkout(make_repo):
    first = make_repo("first-clone")
    second = make_repo("second-clone")
    for repo in (first, second):
        _git(repo, "remote", "add", "origin", "https://example.test/team/project.git")
    (second / "tracked.txt").write_text("second clone release\n", encoding="utf-8")
    _git(second, "add", "tracked.txt")
    _git(second, "-c", "user.name=Worktree test", "-c", "user.email=worktree@example.test",
         "-c", "commit.gpgsign=false", "commit", "-m", "Second clone release")
    _git(second, "branch", "release")
    _register(first, default_branch="main")
    project = _register(second)
    clone = next(clone for clone in project["clones"] if Path(clone["path"]) == second)
    row = worktrees.create_worktree(project["project_id"], clone=clone["repo_id"], base="release", branch="topic/chosen")
    assert row["repo_id"] == clone["repo_id"]
    assert row["base"]["sha"] == _git(second, "rev-parse", "release")
    assert row["base"]["ref"] == "release"
    assert (Path(row["path"]) / "tracked.txt").read_text(encoding="utf-8") == "second clone release\n"
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create_worktree(project["project_id"], clone="not-registered", branch="topic/refused")


def test_list_observes_external_linked_worktrees_without_managing_them(make_repo, tmp_path):
    repo = make_repo()
    project = _register(repo)
    external = tmp_path / "human-worktree"
    _git(repo, "worktree", "add", "-b", "human/owned", str(external))
    before = _git(repo, "worktree", "list", "--porcelain")
    rows = worktrees.list_worktrees(project["project_id"])
    row, = rows
    assert Path(row["path"]) == external and row["managed"] is False
    assert row["state"] == "external" and row["setup"] is None
    with pytest.raises(worktrees.WorktreeError):
        worktrees.retry_setup(row["worktree_id"])
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(row["worktree_id"], "must-not-manage")
    assert _git(repo, "worktree", "list", "--porcelain") == before


def test_death_before_git_add_removes_only_uncreated_ledger_entry(make_repo, monkeypatch, isolated_worktrees):
    project = _register(make_repo())

    class Interrupted(BaseException):
        pass

    def progress(event):
        if (event["stage"], event["status"]) == ("Worktree", "started"):
            raise Interrupted()

    with monkeypatch.context() as patch:
        patch.setattr(worktrees, "_fail", lambda *args, **kwargs: None)
        with pytest.raises(Interrupted):
            worktrees.create_worktree(project["project_id"], branch="topic/not-created", progress=progress)
    row, = worktrees.list_worktrees()
    assert row["state"] == "creating" and not Path(row["path"]).exists()
    monkeypatch.setattr(procinfo, "alive", lambda *args, **kwargs: False)
    worktrees.recover()
    assert worktrees.list_worktrees() == []
    assert json.loads(_ledger(isolated_worktrees).read_text(encoding="utf-8"))["worktrees"] == {}
    assert not Path(row["path"]).exists()


@pytest.mark.parametrize("failure_mode", ["nonzero", "timeout"])
def test_failed_fetch_that_partially_updates_ref_re_resolves_base_sha(make_repo, tmp_path, monkeypatch, failure_mode):
    """fetch 를 시도했다면 실패 · 타임아웃 뒤에도 fetch 이전 SHA 를 재사용하지 않고 `<ref>^{commit}` 을 다시 조회한다."""
    repo = make_repo()
    remote = tmp_path / f"remote-{failure_mode}.git"
    _git(tmp_path, "init", "--bare", "--initial-branch=main", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-u", "origin", "main")
    old_sha = _git(repo, "rev-parse", "refs/remotes/origin/main")

    # 원격 추적 ref 가 fetch 도중 부분 갱신될 새 커밋을 준비(로컬 main 은 old_sha 그대로)
    new_sha = _git(
        repo,
        "-c", "user.name=Worktree test",
        "-c", "user.email=worktree@example.test",
        "-c", "commit.gpgsign=false",
        "commit-tree", "-p", old_sha, "-m", "Partial fetch tip", f"{old_sha}^{{tree}}",
    )
    project = _register(repo, default_branch="origin/main", fetch="before_create")

    real_run_sync = worktrees.run_sync
    fetch_seen = False

    def failing_fetch(argv, *args, **kwargs):
        nonlocal fetch_seen
        if git_args(argv)[:1] == ["fetch"]:
            fetch_seen = True
            _git(repo, "update-ref", "refs/remotes/origin/main", new_sha)
            if failure_mode == "timeout":
                raise subprocess.TimeoutExpired(argv, 60)
            return subprocess.CompletedProcess(argv, 1, "", "fatal: partial fetch failed")
        return real_run_sync(argv, *args, **kwargs)

    # `_git` · `projects.resolve_base` 정체성을 유지한 채 `run_sync` 만 감싸 기본 빠른 경로를 직접 검증한다.
    monkeypatch.setattr(worktrees, "run_sync", failing_fetch)
    row = worktrees.create_worktree(project["project_id"], branch=f"topic/partial-{failure_mode}")
    assert fetch_seen
    assert row["base"]["fetched"] is False
    assert any("Could not fetch the project base" in w for w in row["warnings"])
    assert row["base"]["sha"] == new_sha and new_sha != old_sha
    assert _git(Path(row["path"]), "rev-parse", "HEAD") == new_sha
