"""실제 임시 Git 레포로 worktree 지우기(WP21)가 잃을 것이 있으면 거절하고, 없을 때만 폴더 · 로컬 브랜치 · 원장 줄을 지우는지 잰다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from _git_template import copy_bare_repo, copy_repo, git_args
from backend import audit, projects, worktrees


@pytest.fixture(autouse=True)
def isolated_worktrees(monkeypatch, tmp_path):
    """사용자 홈 · Git 전역 설정 · 실제 데이터 뿌리를 시험에서 분리한다."""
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
        ["git", "-C", str(path), "-c", "core.fsmonitor=false", "-c", "user.name=Worktree test",
         "-c", "user.email=worktree@example.test", "-c", "commit.gpgsign=false", *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )


def _git(path, *args):
    result = _git_result(path, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    return copy_repo(
        tmp_path / "repo",
        branch="main",
        files={
            "tracked.txt": b"base content\n",
            ".gitignore": "node_modules/\n.venv/\n",
        },
        message="Initial",
        author=("Worktree test", "worktree@example.test"),
    )


@pytest.fixture
def project(repo):
    return projects.add_project(str(repo), fetch="never", limits={"max_worktrees": 20, "min_free_gb": 0})


def _create(project, branch="feat/remove-me", **kwargs):
    return worktrees.create_worktree(project["project_id"], branch=None if kwargs.get("detached") else branch, **kwargs)


def _has_branch(repo, branch):
    return _git_result(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0


def _listed(repo):
    return [line[len("worktree "):] for line in _git(repo, "worktree", "list", "--porcelain").splitlines()
            if line.startswith("worktree ")]


def _ledger(root):
    path = root / "config" / "worktrees.json"
    return json.loads(path.read_text(encoding="utf-8"))["worktrees"]


def _leases(root):
    path = root / "config" / "worktree-leases.json"
    return json.loads(path.read_text(encoding="utf-8"))["leases"] if path.exists() else {}


def _commit(path, name="change.txt", text="work\n"):
    (Path(path) / name).write_text(text, encoding="utf-8")
    _git(path, "add", name)
    _git(path, "commit", "-m", f"Add {name}")


def _link_directory(target, link):
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _with_remote(repo, tmp_path):
    """만든 뒤에 원격을 붙인다 - 원격이 있으면 기준 브랜치 설정이 필요해 만들기의 기준 해석이 달라진다."""
    remote = copy_bare_repo(tmp_path / "remote.git", branch="main")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "origin", "main")
    return remote


def _assert_kept(repo, record, isolated_worktrees, branch="feat/remove-me"):
    """거절은 아무것도 지우지 않고 지우기의 임대도 남기지 않는다."""
    assert Path(record["path"]).is_dir()
    assert _has_branch(repo, branch)
    assert record["worktree_id"] in _ledger(isolated_worktrees)
    assert _leases(isolated_worktrees) == {}


def test_remove_deletes_the_folder_branch_and_record_and_leaves_the_main_checkout(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    before = (_git(repo, "rev-parse", "HEAD"), _git(repo, "symbolic-ref", "HEAD"), (repo / "tracked.txt").read_bytes(),
              _git(repo, "status", "--porcelain=v1", "--untracked-files=all"))
    events = []
    real = audit.record
    monkeypatch.setattr(audit, "record", lambda kind, summary, **kw: events.append((kind, kw.get("detail"))) or real(kind, summary, **kw))
    result = worktrees.remove_worktree(record["worktree_id"])
    assert result == {"worktree_id": record["worktree_id"], "path": record["path"], "project_id": project["project_id"],
                      "repo_id": record["repo_id"], "branch": "feat/remove-me", "detached": False, "removed": True,
                      "branch_deleted": True, "warnings": []}
    assert not Path(record["path"]).exists()
    assert not _has_branch(repo, "feat/remove-me")
    assert len(_listed(repo)) == 1
    assert _ledger(isolated_worktrees) == {} and _leases(isolated_worktrees) == {}
    assert worktrees.list_worktrees(project["project_id"]) == []
    assert (_git(repo, "rev-parse", "HEAD"), _git(repo, "symbolic-ref", "HEAD"), (repo / "tracked.txt").read_bytes(),
            _git(repo, "status", "--porcelain=v1", "--untracked-files=all")) == before
    # `worktree.created` 와 같은 꼴(`audit.record`)로 남는다.
    assert ("worktree.removed", {"worktree_id": record["worktree_id"], "project_id": project["project_id"],
                                 "detached": False, "branch_deleted": True}) in events
    assert audit.flush()
    rows = [json.loads(line) for path in sorted((isolated_worktrees / "audit").glob("*.jsonl"))
            for line in path.read_bytes().splitlines()]
    assert [row["kind"] for row in rows if row["kind"].startswith("worktree.")] == ["worktree.created", "worktree.removed"]


def test_removing_frees_a_place_under_the_project_limit(repo, isolated_worktrees):
    project = projects.add_project(str(repo), fetch="never", limits={"max_worktrees": 1, "min_free_gb": 0})
    first = _create(project, "feat/first")
    with pytest.raises(worktrees.WorktreeError, match="remove finished ones first"):
        _create(project, "feat/second")
    worktrees.remove_worktree(first["worktree_id"])
    assert _create(project, "feat/second")["state"] == "idle"


@pytest.mark.parametrize("change", ["tracked", "staged", "untracked"])
def test_uncommitted_changes_are_refused_and_nothing_is_removed(repo, project, isolated_worktrees, change):
    record = _create(project)
    path = Path(record["path"])
    if change == "tracked":
        (path / "tracked.txt").write_bytes(b"unfinished\n")
    elif change == "staged":
        (path / "staged.txt").write_bytes(b"staged\n")
        _git(path, "add", "staged.txt")
    else:
        (path / "notes.txt").write_bytes(b"untracked\n")
    with pytest.raises(worktrees.WorktreeError, match="uncommitted changes or untracked files") as caught:
        worktrees.remove_worktree(record["worktree_id"])
    assert caught.value.worktree_id == record["worktree_id"] and caught.value.status_code == 409
    _assert_kept(repo, record, isolated_worktrees)


def test_ignored_files_do_not_block_removal_and_go_with_the_folder(repo, project, isolated_worktrees):
    """무시 파일(빌드 산출물 · 로컬 설정)은 Git 의 깨끗함 판정에 들지 않는다 - 가이드가 그렇게 알린다."""
    record = _create(project)
    (Path(record["path"]) / "node_modules" / "pkg").mkdir(parents=True)
    (Path(record["path"]) / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1\n", encoding="utf-8")
    assert worktrees.remove_worktree(record["worktree_id"])["removed"]
    assert not Path(record["path"]).exists()


def test_commits_that_are_not_on_a_remote_are_refused_until_pushed(repo, project, isolated_worktrees, tmp_path):
    record = _create(project)
    path = Path(record["path"])
    remote = _with_remote(repo, tmp_path)
    _commit(path)
    with pytest.raises(worktrees.WorktreeError, match=r"not on a remote \(1\)"):
        worktrees.remove_worktree(record["worktree_id"])
    _assert_kept(repo, record, isolated_worktrees)
    _git(path, "push", "-u", "origin", "feat/remove-me")
    assert _git(repo, "config", "--get", "branch.feat/remove-me.remote") == "origin"
    result = worktrees.remove_worktree(record["worktree_id"])
    assert result["branch_deleted"] and result["warnings"] == []
    assert not _has_branch(repo, "feat/remove-me")
    # 원격 브랜치는 그대로다. 로컬 브랜치의 설정(`push -u` 의 upstream)은 `git branch -D` 처럼 걷는다.
    assert _git(remote, "rev-parse", "--verify", "refs/heads/feat/remove-me")
    assert _git_result(repo, "config", "--get", "branch.feat/remove-me.remote").returncode == 1


def test_commits_without_any_remote_are_refused(repo, project, isolated_worktrees):
    record = _create(project)
    _commit(record["path"])
    with pytest.raises(worktrees.WorktreeError, match=r"not on a remote \(1\)"):
        worktrees.remove_worktree(record["worktree_id"])
    _assert_kept(repo, record, isolated_worktrees)


def test_a_detached_snapshot_with_new_commits_is_refused_and_a_clean_one_is_removed(repo, project, isolated_worktrees):
    snapshot = _create(project, detached=True)
    _commit(snapshot["path"])
    with pytest.raises(worktrees.WorktreeError, match="not on a remote"):
        worktrees.remove_worktree(snapshot["worktree_id"])
    assert Path(snapshot["path"]).is_dir()
    clean = _create(project, detached=True)
    result = worktrees.remove_worktree(clean["worktree_id"])
    assert result["branch"] is None and result["detached"] and not result["branch_deleted"]
    assert not Path(clean["path"]).exists()


def test_a_run_lease_refuses_removal_until_it_is_released(repo, project, isolated_worktrees):
    record = _create(project)
    worktrees.acquire(record["worktree_id"], "run_a", purpose="run")
    with pytest.raises(worktrees.WorktreeError, match="in use by a run, setup or removal"):
        worktrees.remove_worktree(record["worktree_id"])
    assert Path(record["path"]).is_dir() and record["worktree_id"] in _ledger(isolated_worktrees)
    assert [lease["owner_id"] for lease in _leases(isolated_worktrees).values()] == ["run_a"]
    worktrees.release(record["worktree_id"], "run_a")
    assert worktrees.remove_worktree(record["worktree_id"])["removed"]


def test_a_second_removal_while_the_first_holds_its_lease_is_refused(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    nested = []
    checkout = worktrees._remove_checkout

    def interleaved(worktree_id, plan):
        with pytest.raises(worktrees.WorktreeError, match="in use") as caught:
            worktrees.remove_worktree(worktree_id)
        nested.append(str(caught.value))
        return checkout(worktree_id, plan)

    monkeypatch.setattr(worktrees, "_remove_checkout", interleaved)
    assert worktrees.remove_worktree(record["worktree_id"])["removed"]
    assert len(nested) == 1


def test_the_main_checkout_is_never_removed(repo, project, isolated_worktrees):
    record = _create(project)
    path = isolated_worktrees / "config" / "worktrees.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["worktrees"][record["worktree_id"]].update(path=str(repo), branch="main")
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(worktrees.WorktreeError, match="main checkout is never removed"):
        worktrees.remove_worktree(record["worktree_id"])
    assert (repo / "tracked.txt").is_file() and _has_branch(repo, "main")
    assert _leases(isolated_worktrees) == {}


def test_a_checkout_created_outside_nabla_is_not_removed(repo, project, tmp_path):
    outside = tmp_path / "by-hand"
    _git(repo, "worktree", "add", "-b", "feat/by-hand", str(outside))
    [external] = [row for row in worktrees.list_worktrees(project["project_id"]) if not row["managed"]]
    with pytest.raises(worktrees.WorktreeError, match="Only worktrees that Nabla created"):
        worktrees.remove_worktree(external["worktree_id"])
    with pytest.raises(worktrees.WorktreeError, match="Worktree not found") as caught:
        worktrees.remove_worktree("wt_0000000000000000")
    assert caught.value.status_code == 404
    assert outside.is_dir() and _has_branch(repo, "feat/by-hand")


@pytest.mark.parametrize("routine", [False, True], ids=["ordinary", "routine-discard"])
def test_a_link_to_a_folder_outside_the_worktree_is_refused_so_its_files_survive(repo, project, isolated_worktrees, tmp_path, routine):
    """Git for Windows 의 `worktree remove` 는 무시 폴더 속 junction 을 따라가 대상의 내용을 지운다 - 지우기 전에 거절한다."""
    project_id = project["project_id"]
    if routine:
        run_id = "a1b2c3d4e5f6"
        branch = "routine/verify-20261127-010203-a1b2c3"
        record = worktrees.create_worktree(project_id, branch=branch)
        def remove():
            return worktrees.discard_routine_worktree(record["worktree_id"], project_id=project_id, branch=branch, run_id=run_id)
    else:
        record = _create(project)
        def remove():
            return worktrees.remove_worktree(record["worktree_id"])
    path = Path(record["path"])
    precious = tmp_path / "shared-deps"
    precious.mkdir()
    (precious / "keep.txt").write_text("keep\n", encoding="utf-8")
    (path / "node_modules").mkdir()
    link = path / "node_modules" / "shared"
    _link_directory(precious, link)
    if routine:
        (path / "agent-edit.txt").write_text("uncommitted\n", encoding="utf-8")
    with pytest.raises(worktrees.WorktreeError, match="contains a folder link") as caught:
        remove()
    assert os.path.join("node_modules", "shared") in str(caught.value)
    assert (precious / "keep.txt").read_text(encoding="utf-8") == "keep\n"
    _assert_kept(repo, record, isolated_worktrees, branch=record["branch"])
    os.rmdir(link) if os.name == "nt" else link.unlink()
    assert remove()["removed"]
    assert (precious / "keep.txt").read_text(encoding="utf-8") == "keep\n"


def test_a_link_that_stays_inside_the_worktree_blocks_removal_only_on_windows(repo, project, isolated_worktrees):
    """Windows 의 Git 은 안쪽 junction 도 따라가 지우기가 "Directory not empty" 로 반쯤 남는다(2.53 실측). POSIX 의 Git 은 링크를 따라가지 않는다."""
    record = _create(project)
    path = Path(record["path"])
    store = path / "node_modules" / ".store" / "pkg"
    store.mkdir(parents=True)
    (store / "index.js").write_text("module.exports = 1\n", encoding="utf-8")
    _link_directory(store, path / "node_modules" / "pkg")
    if os.name == "nt":
        with pytest.raises(worktrees.WorktreeError, match="contains a folder link"):
            worktrees.remove_worktree(record["worktree_id"])
        assert (store / "index.js").is_file()
        _assert_kept(repo, record, isolated_worktrees)
    else:
        assert worktrees.remove_worktree(record["worktree_id"])["removed"]
        assert not path.exists()


def test_a_folder_deleted_by_hand_still_removes_its_record_and_branch(repo, project, isolated_worktrees):
    record = _create(project)
    shutil.rmtree(record["path"])
    result = worktrees.remove_worktree(record["worktree_id"])
    assert result["branch_deleted"] and result["warnings"] == []
    assert not _has_branch(repo, "feat/remove-me") and len(_listed(repo)) == 1
    assert _ledger(isolated_worktrees) == {}


def test_a_folder_deleted_by_hand_with_unpushed_commits_keeps_the_branch(repo, project, isolated_worktrees):
    record = _create(project)
    _commit(record["path"])
    shutil.rmtree(record["path"])
    with pytest.raises(worktrees.WorktreeError, match="not on a remote"):
        worktrees.remove_worktree(record["worktree_id"])
    assert _has_branch(repo, "feat/remove-me") and record["worktree_id"] in _ledger(isolated_worktrees)


def test_a_branch_checked_out_in_another_checkout_is_kept(repo, project, isolated_worktrees):
    record = _create(project)
    shutil.rmtree(record["path"])
    _git(repo, "worktree", "prune")
    _git(repo, "checkout", "feat/remove-me")
    result = worktrees.remove_worktree(record["worktree_id"])
    assert not result["branch_deleted"]
    assert result["warnings"] == ["Kept the branch feat/remove-me: another checkout has it checked out"]
    assert _git(repo, "symbolic-ref", "HEAD") == "refs/heads/feat/remove-me"
    assert _ledger(isolated_worktrees) == {}


def test_a_folder_that_no_longer_matches_its_record_is_left_in_place(repo, project, isolated_worktrees):
    record = _create(project)
    _git(record["path"], "switch", "-c", "feat/switched")
    with pytest.raises(worktrees.WorktreeError, match="no longer matches its record"):
        worktrees.remove_worktree(record["worktree_id"])
    assert Path(record["path"]).is_dir() and _has_branch(repo, "feat/remove-me")
    assert record["worktree_id"] in _ledger(isolated_worktrees) and _leases(isolated_worktrees) == {}


def test_a_git_locked_worktree_and_an_operation_in_progress_are_refused(repo, project, isolated_worktrees):
    record = _create(project)
    path = Path(record["path"])
    _git(repo, "worktree", "lock", str(path))
    with pytest.raises(worktrees.WorktreeError, match="locked in Git"):
        worktrees.remove_worktree(record["worktree_id"])
    _git(repo, "worktree", "unlock", str(path))
    merge_head = Path(_git(path, "rev-parse", "--git-path", "MERGE_HEAD"))
    merge_head = merge_head if merge_head.is_absolute() else path / merge_head
    merge_head.write_text(_git(path, "rev-parse", "HEAD") + "\n", encoding="utf-8")
    with pytest.raises(worktrees.WorktreeError, match="Git operation in progress"):
        worktrees.remove_worktree(record["worktree_id"])
    _assert_kept(repo, record, isolated_worktrees)


def test_removal_from_inside_the_worktree_is_refused(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    monkeypatch.chdir(record["path"])
    with pytest.raises(worktrees.WorktreeError, match="current folder is inside this worktree"):
        worktrees.remove_worktree(record["worktree_id"])
    monkeypatch.chdir(repo.parent)
    _assert_kept(repo, record, isolated_worktrees)


def test_a_worktree_that_holds_the_nabla_data_root_is_not_removed(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    inner = Path(record["path"]) / ".venv" / "nabla-data"
    shutil.copytree(isolated_worktrees, inner)
    monkeypatch.setenv("NABLA_ROOT", str(inner))
    with pytest.raises(worktrees.WorktreeError, match="Nabla is running from this worktree"):
        worktrees.remove_worktree(record["worktree_id"])
    assert Path(record["path"]).is_dir() and _has_branch(repo, "feat/remove-me")
    assert record["worktree_id"] in _ledger(inner) and _leases(inner) == {}


def test_git_failing_to_remove_keeps_the_record_branch_and_releases_the_lease(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    git = worktrees._git

    def refusing(path, *args, **kwargs):
        if args[:2] == ("worktree", "remove"):
            return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: in use")
        return git(path, *args, **kwargs)

    monkeypatch.setattr(worktrees, "_git", refusing)
    with pytest.raises(worktrees.WorktreeError, match="Git could not remove the worktree"):
        worktrees.remove_worktree(record["worktree_id"])
    _assert_kept(repo, record, isolated_worktrees)


def test_files_git_could_not_delete_are_reported_after_git_forgets_the_worktree(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    git = worktrees._git

    def leaves_a_file(path, *args, **kwargs):
        result = git(path, *args, **kwargs)
        if args[:2] == ("worktree", "remove"):
            Path(record["path"]).mkdir()
            (Path(record["path"]) / "in-use.log").write_text("held by a program\n", encoding="utf-8")
        return result

    monkeypatch.setattr(worktrees, "_git", leaves_a_file)
    result = worktrees.remove_worktree(record["worktree_id"])
    assert result["branch_deleted"] and result["warnings"] == [
        "Some files in the worktree folder could not be deleted; close programs that use them and delete the folder"]
    assert _ledger(isolated_worktrees) == {} and len(_listed(repo)) == 1


def test_a_branch_that_moved_after_the_check_is_kept(repo, project, isolated_worktrees, monkeypatch):
    record = _create(project)
    checkout = worktrees._remove_checkout

    def moved(worktree_id, plan):
        warnings = checkout(worktree_id, plan)
        _git(repo, "update-ref", "refs/heads/feat/remove-me", _git(repo, "commit-tree", "-m", "late", "HEAD^{tree}"))
        return warnings

    monkeypatch.setattr(worktrees, "_remove_checkout", moved)
    result = worktrees.remove_worktree(record["worktree_id"])
    assert not result["branch_deleted"]
    assert result["warnings"] == ["Kept the branch feat/remove-me: it moved while the worktree was being removed"]
    assert _has_branch(repo, "feat/remove-me") and _ledger(isolated_worktrees) == {}


@pytest.mark.parametrize("branch,kept", [("feat/x", False), ("fix/a.b", False), ("main", True), ("feature", True),
                                         ("a/b/c", True), ("stage/x", True), ("deploy/x", True), ("nabla/run_1", True),
                                         ("topic/trunk", True)])
def test_only_topic_branches_nabla_creates_are_deleted(branch, kept):
    assert worktrees._branch_kept({"default_branch": "topic/trunk"}, branch) is kept


def test_detached_head_moved_during_status_check_is_rechecked_and_refused(repo, project, isolated_worktrees, monkeypatch):
    """지우기 전 HEAD 확인은 반드시 `git status` 이후에 수행한다 — 그 사이 외부 커밋이 들어온 detached worktree 의 커밋을 잃지 않는다."""
    record = worktrees.create_worktree(project["project_id"], detached=True)
    wt_path = Path(record["path"])
    real_run_sync = worktrees.run_sync
    seen: list[tuple[str, ...]] = []
    committed = False

    def racing_run_sync(argv, *args, **kwargs):
        nonlocal committed
        res = real_run_sync(argv, *args, **kwargs)
        if len(argv) >= 5 and Path(argv[2]) == wt_path:
            asked = tuple(git_args(argv))
            seen.append(asked)
            if not committed and asked[:1] == ("status",):
                committed = True
                _commit(wt_path, "late-detached.txt", "do not lose\n")
        return res

    # `_git` 은 교체하지 않고 `run_sync` 만 감싸 실제 기본 빠른 경로(`_git is _DEFAULT_GIT`)에서 순서를 검증한다.
    monkeypatch.setattr(worktrees, "run_sync", racing_run_sync)
    with pytest.raises(worktrees.WorktreeError, match="commits that are not on a remote"):
        worktrees.remove_worktree(record["worktree_id"])
    assert committed
    status_idx = next(i for i, a in enumerate(seen) if a[:1] == ("status",))
    head_indices = [i for i, a in enumerate(seen) if a == ("rev-parse", "--verify", "HEAD")]
    assert head_indices and head_indices[-1] > status_idx, seen
    assert (wt_path / "late-detached.txt").read_text(encoding="utf-8") == "do not lose\n"
    assert record["worktree_id"] in _ledger(isolated_worktrees) and _leases(isolated_worktrees) == {}
