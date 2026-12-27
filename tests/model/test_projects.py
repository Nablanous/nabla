"""프로젝트 등록의 정체·호스트 경계·파일 정본 계약을 임시 Git 레포로 검증한다."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from backend import atomic_io, filelock, projects, workspace
from backend.memory import policy
from backend.memory.models import MemoryUnavailable

from _git_template import copy_empty_repo, copy_repo


@pytest.fixture(autouse=True)
def _isolated_project_registry(monkeypatch, tmp_path):
    """실 사용자 설정·레포·Git 전역 설정을 읽지 않는다."""
    data_root = tmp_path / "data"
    data_root.mkdir()
    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    return data_root / "config" / "projects.json"


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "-c", "core.fsmonitor=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def make_repo(tmp_path):
    def make(name="repo", *, remote=None, branch="main", commit=True):
        path = tmp_path / name
        if commit:
            copy_repo(path, branch=branch, message="Initial", author=("Project test", "project@example.test"), allow_empty=True)
        else:
            copy_empty_repo(path, branch=branch)
        if remote is not None:
            _git(path, "remote", "add", "origin", str(remote))
        return path
    return make


def _read_store(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("remote", [
    "https://github.com/Someone/Nabla.git",
    "https://GITHUB.COM/SOMEONE/NABLA",
    "https://github.com/Someone/Nabla.git/",
    "ssh://git@github.com/Someone/Nabla.git",
    "ssh://git@github.com:22/Someone/Nabla.git",
    "git@github.com:Someone/Nabla.git",
    "git@GITHUB.COM:SOMEONE/NABLA.GIT",
    "github.com/Someone/Nabla",
])
def test_github_remote_forms_have_one_project_key(remote):
    assert projects.normalize_remote(remote) == "github.com/someone/nabla"


def test_nonstandard_remote_port_is_part_of_the_project_identity():
    key = projects.normalize_remote("ssh://git@github.com:2222/Someone/Nabla.git")
    assert key == "github.com:2222/someone/nabla"
    assert projects.project_id(key) != projects.project_id("github.com/someone/nabla")


@pytest.mark.parametrize("scheme,default_port,other_port", [
    ("https", 443, 22), ("http", 80, 443), ("ssh", 22, 443), ("git", 9418, 443),
])
def test_only_the_current_protocol_default_port_is_removed(scheme, default_port, other_port):
    plain = projects.normalize_remote(f"{scheme}://code.example/Owner/Repo.git")
    default = projects.normalize_remote(f"{scheme}://code.example:{default_port}/Owner/Repo.git")
    different = projects.normalize_remote(f"{scheme}://code.example:{other_port}/Owner/Repo.git")
    assert plain == default == "code.example/Owner/Repo"
    assert different == f"code.example:{other_port}/Owner/Repo"
    assert projects.normalize_remote(different) == different
    assert projects.project_id(different) != projects.project_id(default)


@pytest.mark.parametrize("remote", [
    "", None, "https://github.com/owner", "https://github.com/owner/repo/extra",
    "https://github.com:invalid/owner/repo", "ftp://github.com/owner/repo",
])
def test_invalid_remote_identifiers_raise_project_errors(remote):
    with pytest.raises(projects.ProjectError):
        projects.normalize_remote(remote)


def test_project_id_is_the_canonical_key_sha256_prefix():
    key = "github.com/someone/nabla"
    assert projects.project_id(key) == hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    assert re.fullmatch(r"[0-9a-f]{16}", projects.project_id(key))


def test_local_path_key_and_id_round_trip(make_repo, _isolated_project_registry):
    repo = make_repo("한글 repo")
    project = projects.add_project(str(repo), name="Local project")
    key = os.path.normcase(str(repo.resolve()))

    assert project["project_key"] == key
    assert project["project_id"] == projects.project_id(key)
    assert projects.get_project(project["project_id"])["project_key"] == key
    assert projects.get_project("Local project")["project_id"] == project["project_id"]
    assert _read_store(_isolated_project_registry)["schema"] == 1
    assert projects.list_projects() == [project]


def test_empty_registry_does_not_create_a_file(_isolated_project_registry):
    assert projects.list_projects() == []
    assert not _isolated_project_registry.exists()
    with pytest.raises(projects.ProjectError):
        projects.get_project("missing")
    assert not _isolated_project_registry.exists()


def test_same_remote_clones_share_project_but_have_distinct_repo_ids(make_repo):
    first = make_repo("clone-one", remote="https://github.com/Someone/Nabla.git")
    second = make_repo("clone-two", remote="git@github.com:someone/nabla.git")
    initial = projects.add_project(str(first), name="Nabla")
    merged = projects.add_project(str(second))

    assert merged["project_id"] == initial["project_id"]
    assert merged["name"] == "Nabla"
    assert len(projects.list_projects()) == 1
    assert {Path(clone["path"]) for clone in merged["clones"]} == {first, second}
    ids = {clone["repo_id"] for clone in merged["clones"]}
    assert len(ids) == 2
    assert all(re.fullmatch(r"[0-9a-f]{16}", value) for value in ids)
    assert ids == {projects.repo_id(first / ".git"), projects.repo_id(second / ".git")}


@pytest.mark.parametrize("relative", ["../remote.git", "remote.git", "nested/remote.git"])
def test_relative_local_remote_is_resolved_from_its_checkout(make_repo, relative):
    repo = make_repo(remote=relative)
    project = projects.add_project(str(repo))
    assert project["project_key"] == os.path.normcase(str((repo / relative).resolve()))


def test_adding_another_clone_merges_partial_nested_settings(make_repo):
    first = make_repo("clone-one", remote="https://github.com/Owner/Repo.git")
    second = make_repo("clone-two", remote="git@github.com:owner/repo.git")
    initial = projects.add_project(
        str(first), limits={"max_worktrees": 20, "min_free_gb": 100},
        autonomy={"stage": "N3", "paused": False},
        worktree_include={"enabled": False, "patterns": ["config/example.json"]},
    )
    merged = projects.add_project(
        str(second), limits={"max_worktrees": 5}, autonomy={"paused": True},
        worktree_include={"enabled": True},
    )
    assert merged["project_id"] == initial["project_id"]
    assert len(merged["clones"]) == 2
    assert merged["limits"] == {"max_worktrees": 5, "min_free_gb": 100}
    assert merged["autonomy"] == {"stage": "N3", "paused": True}
    assert merged["worktree_include"] == {"enabled": True, "patterns": ["config/example.json"]}


def test_repo_id_uses_normalized_git_common_dir(make_repo):
    repo = make_repo()
    common_dir = repo / ".git"
    expected = hashlib.sha256(os.path.normcase(str(common_dir.resolve())).encode("utf-8")).hexdigest()[:16]
    assert projects.repo_id(common_dir) == expected
    assert projects.repo_id(common_dir / ".") == expected
    if os.name == "nt":
        assert projects.repo_id(str(common_dir).upper()) == expected


def test_adding_same_clone_twice_is_idempotent(make_repo):
    repo = make_repo()
    first = projects.add_project(str(repo), name="Local")
    again = projects.add_project(str(repo / "."))
    assert again == first
    assert len(again["clones"]) == 1


def test_subfolder_registration_uses_main_checkout_identity(make_repo):
    repo = make_repo()
    subfolder = repo / "source"
    subfolder.mkdir()
    project = projects.add_project(str(subfolder))
    assert project["project_key"] == os.path.normcase(str(repo.resolve()))
    assert Path(project["clones"][0]["path"]) == repo
    assert projects.add_project(str(repo))["clones"] == project["clones"]


def test_ambiguous_names_require_the_opaque_project_id(make_repo):
    first = projects.add_project(str(make_repo("one")), name="Shared name")
    second = projects.add_project(str(make_repo("two")), name="Shared name")
    with pytest.raises(projects.ProjectError, match="(?i)ambiguous"):
        projects.get_project("Shared name")
    assert projects.get_project(first["project_id"])["project_key"] == first["project_key"]
    assert projects.get_project(second["project_id"])["project_key"] == second["project_key"]


def test_hidden_project_round_trip_does_not_delete_it(make_repo):
    repo = make_repo(remote="https://github.com/Owner/Repo.git")
    project = projects.add_project(str(repo), name="Example")
    hidden = projects.update_project(project["project_id"], {"hidden": True})
    assert hidden["hidden"] is True
    assert projects.list_projects() == []
    assert projects.list_projects(include_hidden=True) == [hidden]
    assert projects.get_project(project["project_id"])["project_key"] == "github.com/owner/repo"
    restored = projects.update_project(project["project_id"], {"hidden": False})
    assert projects.list_projects() == [restored]


def test_local_path_project_can_be_hidden_by_opaque_id(make_repo):
    project = projects.add_project(str(make_repo()), name="Local")
    projects.update_project(project["project_id"], {"hidden": True})
    assert projects.list_projects() == []
    assert projects.get_project(project["project_id"])["hidden"] is True


def test_missing_project_cannot_be_updated(make_repo, _isolated_project_registry):
    projects.add_project(str(make_repo()), name="Known")
    before = _isolated_project_registry.read_bytes()
    with pytest.raises(projects.ProjectError):
        projects.update_project("missing", {"hidden": True})
    assert _isolated_project_registry.read_bytes() == before


def test_base_request_precedes_project_and_remote_defaults(make_repo):
    repo = make_repo(remote="https://github.com/Owner/Repo.git")
    _git(repo, "branch", "release")
    _git(repo, "branch", "requested")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    project = projects.add_project(str(repo), default_branch="release")
    assert projects.resolve_base(project, base="requested") == "requested"
    assert projects.resolve_base(project) == "release"


def test_base_uses_remote_head_when_no_project_default(make_repo):
    repo = make_repo(remote="https://github.com/Owner/Repo.git")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    _git(repo, "checkout", "-b", "unrelated-feature")
    project = projects.add_project(str(repo))
    assert projects.resolve_base(project) == "refs/remotes/origin/main"


def test_base_uses_configured_remote_instead_of_origin(make_repo):
    repo = make_repo()
    _git(repo, "remote", "add", "upstream", "https://github.com/Owner/Repo.git")
    _git(repo, "update-ref", "refs/remotes/upstream/main", "HEAD")
    _git(repo, "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/main")
    project = projects.add_project(str(repo), remote="upstream")
    assert projects.resolve_base(project) == "refs/remotes/upstream/main"


def test_base_uses_current_branch_only_when_there_are_no_remotes(make_repo):
    repo = make_repo(branch="local-default")
    project = projects.add_project(str(repo))
    assert projects.resolve_base(project) == "local-default"


@pytest.mark.parametrize("configured_remote", ["origin", "missing"])
def test_remote_without_default_never_falls_back_to_current_head(make_repo, configured_remote):
    repo = make_repo(remote="https://github.com/Owner/Repo.git")
    _git(repo, "checkout", "-b", "human-working-branch")
    project = projects.add_project(str(repo))
    if configured_remote != "origin":
        project = projects.update_project(project["project_id"], {"remote": configured_remote})
    with pytest.raises(projects.ProjectError, match="Set this project's default branch"):
        projects.resolve_base(project)


def test_local_detached_head_has_no_implicit_base(make_repo):
    repo = make_repo()
    _git(repo, "checkout", "--detach")
    project = projects.add_project(str(repo))
    with pytest.raises(projects.ProjectError):
        projects.resolve_base(project)
    assert projects.resolve_base(project, base="main") == "main"


def test_unborn_local_branch_has_no_commit_to_use_as_base(make_repo):
    repo = make_repo(commit=False)
    project = projects.add_project(str(repo))
    with pytest.raises(projects.ProjectError):
        projects.resolve_base(project)


@pytest.mark.parametrize("base", ["--help", "main\nother", "../main", "missing-branch"])
def test_invalid_or_missing_base_is_rejected(make_repo, base):
    project = projects.add_project(str(make_repo()))
    with pytest.raises(projects.ProjectError):
        projects.resolve_base(project, base=base)


@pytest.mark.parametrize("raw", [
    r"\\server\share\repo",
    "//server/share/repo",
    r"\\?\UNC\server\share\repo",
    r"\\wsl.localhost\Ubuntu\home\example\repo",
    r"\\wsl$\Ubuntu\home\example\repo",
])
def test_network_and_wsl_clone_paths_are_rejected_before_resolution(monkeypatch, raw):
    resolve = Path.resolve

    def checked_resolve(path, *args, **kwargs):
        assert not str(path).startswith(("\\\\", "//")), "Network path reached filesystem resolution"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", checked_resolve)
    with pytest.raises(projects.ProjectError):
        projects.add_project(raw)


@pytest.mark.parametrize("raw", [r"\\server\share\worktrees", r"\\wsl$\Ubuntu\worktrees"])
def test_worktree_root_network_paths_are_rejected_before_resolution(make_repo, monkeypatch, raw):
    repo = make_repo()
    resolve = Path.resolve

    def checked_resolve(path, *args, **kwargs):
        assert not str(path).startswith(("\\\\", "//")), "Network root reached filesystem resolution"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", checked_resolve)
    with pytest.raises(projects.ProjectError):
        projects.add_project(str(repo), worktree_root=raw)


def test_linked_worktree_cannot_be_registered_as_a_clone(make_repo, tmp_path):
    repo = make_repo()
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-b", "linked-branch", str(linked))
    with pytest.raises(projects.ProjectError, match="(?i)(linked|main|checkout)"):
        projects.add_project(str(linked))
    assert projects.list_projects() == []


def test_non_git_folder_and_missing_folder_are_rejected(tmp_path):
    folder = tmp_path / "not-git"
    folder.mkdir()
    for path in (folder, tmp_path / "missing"):
        with pytest.raises(projects.ProjectError):
            projects.add_project(str(path))
    assert projects.list_projects() == []


def test_home_and_filesystem_roots_are_rejected_before_git(monkeypatch, tmp_path):
    home = Path.home()
    home.mkdir()

    def no_git(*args, **kwargs):
        pytest.fail("Broad host paths must be rejected before Git is called")

    monkeypatch.setattr(workspace, "_git", no_git)
    for path in (home, Path(tmp_path.anchor)):
        with pytest.raises(projects.ProjectError):
            projects.add_project(str(path))


@pytest.mark.parametrize("inside", ["clone", "data"])
def test_worktree_root_must_be_outside_clone_and_data_root(make_repo, _isolated_project_registry, inside):
    repo = make_repo()
    root = repo / "worktrees" if inside == "clone" else _isolated_project_registry.parent.parent / "worktrees"
    with pytest.raises(projects.ProjectError):
        projects.add_project(str(repo), worktree_root=str(root))
    assert projects.list_projects() == []


def test_worktree_root_link_ancestor_is_rejected_before_descendant_probes(make_repo, monkeypatch, tmp_path):
    repo = make_repo()
    target = tmp_path / "link-target"
    target.mkdir()
    link = tmp_path / "worktrees-link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    real_resolve = Path.resolve
    real_symlink = Path.is_symlink
    real_junction = getattr(Path, "is_junction", None)

    def reject_descendant(path):
        assert link not in path.parents, "A descendant was probed before its linked ancestor was rejected"

    def guarded_resolve(path, *args, **kwargs):
        reject_descendant(path)
        return real_resolve(path, *args, **kwargs)

    def guarded_symlink(path):
        reject_descendant(path)
        return real_symlink(path)

    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    monkeypatch.setattr(Path, "is_symlink", guarded_symlink)
    if real_junction is not None:
        def guarded_junction(path):
            reject_descendant(path)
            return real_junction(path)

        monkeypatch.setattr(Path, "is_junction", guarded_junction)
    with pytest.raises(projects.ProjectError, match="(?i)link"):
        projects.add_project(str(repo), worktree_root=str(link / "nested" / "worktrees"))


def test_project_settings_are_preserved_by_unrelated_updates(make_repo, tmp_path, _isolated_project_registry):
    repo = make_repo()
    setup = [{"argv": ["npm", "ci", "--prefix", "frontend"], "timeout_s": 120}]
    original_setup = copy.deepcopy(setup)
    project = projects.add_project(
        str(repo), name="프로젝트", default_branch="main", worktree_root=str(tmp_path / "worktrees"),
        setup=setup, github_status=True, pull_requests="linked",
        autonomy={"stage": "N1", "paused": True},
        worktree_include={"enabled": False, "patterns": ["config/example.json"]},
    )
    assert setup == original_setup
    changed = projects.update_project(project["project_id"], {"hidden": True})
    for field in ("setup", "default_branch", "worktree_root", "github_status", "pull_requests", "autonomy", "worktree_include"):
        assert changed[field] == project[field]
    assert changed["github_status"] is True
    assert changed["pull_requests"] == "linked"
    assert changed["autonomy"] == {"stage": "N1", "paused": True}
    assert changed["worktree_include"] == {"enabled": False, "patterns": ["config/example.json"]}
    raw = _isolated_project_registry.read_bytes()
    assert b"\r\n" not in raw
    assert "프로젝트" in raw.decode("utf-8")


def test_settings_defaults_leave_external_observation_and_file_copy_off(make_repo):
    project = projects.add_project(str(make_repo()))
    assert project["github_status"] is False
    assert project["pull_requests"] == "all"
    assert project["autonomy"] == {"stage": "N1", "paused": False}
    assert project["worktree_include"] == {"enabled": False, "patterns": []}


@pytest.mark.parametrize("settings", [
    {"github_status": "false"},
    {"pull_requests": False},
    {"autonomy": []},
    {"worktree_include": {"patterns": [None]}},
    {"setup": [{"argv": ["must-not-run"], "timeout_s": 1801}]},
    {"setup": [{"argv": ["must-not-run"]}] * 6},
])
def test_invalid_settings_cannot_be_saved_during_registration(make_repo, settings, _isolated_project_registry):
    with pytest.raises(projects.ProjectError):
        projects.add_project(str(make_repo()), **settings)
    assert not _isolated_project_registry.exists()


@pytest.mark.parametrize("change", [
    {"hidden": "false"},
    {"github_status": 1},
    {"pull_requests": True},
    {"pull_requests": "unknown"},
    {"autonomy": {"stage": "N99", "paused": False}},
    {"autonomy": {"stage": "N1", "paused": "false"}},
    {"worktree_include": {"enabled": "false", "patterns": []}},
    {"worktree_include": {"enabled": True, "patterns": "config/example.json"}},
    {"setup": "npm ci"},
    {"setup": [{"argv": "npm ci", "timeout_s": 20}]},
    {"setup": [{"argv": [], "timeout_s": 20}]},
    {"setup": [{"argv": ["npm", 2], "timeout_s": 20}]},
    {"setup": [{"argv": ["npm"], "timeout_s": True}]},
    {"setup": [{"argv": ["npm"], "timeout_s": 0}]},
    {"fetch": "always"},
    {"limits": {"max_worktrees": True, "min_free_gb": 10}},
    {"project_key": "github.com/another/repo"},
    {"clones": []},
    {"unexpected": True},
])
def test_invalid_settings_update_is_rejected_without_partial_write(make_repo, _isolated_project_registry, change):
    project = projects.add_project(str(make_repo()), name="Original")
    before = _isolated_project_registry.read_bytes()
    with pytest.raises(projects.ProjectError):
        projects.update_project(project["project_id"], {"name": "Must not persist", **change})
    assert _isolated_project_registry.read_bytes() == before


@pytest.mark.parametrize("raw", [
    b"\xff", b"{", b"[]", b"null", b'{}', b'{"schema":2,"projects":[]}',
    b'{"schema":1,"projects":{}}', b'{"schema":1,"projects":[42]}',
])
def test_corrupt_registry_is_never_replaced_by_add_or_update(make_repo, _isolated_project_registry, raw):
    repo = make_repo()
    path = _isolated_project_registry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    for action in (
        projects.list_projects,
        lambda: projects.add_project(str(repo)),
        lambda: projects.update_project("anything", {"hidden": True}),
    ):
        with pytest.raises(projects.ProjectError):
            action()
        assert path.read_bytes() == raw


def test_mutation_reads_and_writes_under_one_filelock_and_uses_atomic_io(make_repo, monkeypatch, _isolated_project_registry):
    project = projects.add_project(str(make_repo()))
    real_exclusive = filelock.exclusive
    real_open = Path.open
    real_write = atomic_io.write_json
    state = threading.local()
    observed_writes = []

    @contextmanager
    def observed_exclusive(path, *args, **kwargs):
        with real_exclusive(path, *args, **kwargs):
            state.depth = getattr(state, "depth", 0) + 1
            try:
                yield
            finally:
                state.depth -= 1

    def observed_open(path, mode="r", *args, **kwargs):
        if path == _isolated_project_registry and "r" in mode:
            state.last_read_was_locked = getattr(state, "depth", 0) > 0
        return real_open(path, mode, *args, **kwargs)

    def observed_write(path, doc, *args, **kwargs):
        if Path(path) == _isolated_project_registry:
            assert getattr(state, "depth", 0) > 0, "Write is outside the project registry lock"
            assert getattr(state, "last_read_was_locked", False), "Read-modify-write read is outside the lock"
            observed_writes.append(copy.deepcopy(doc))
        return real_write(path, doc, *args, **kwargs)

    monkeypatch.setattr(filelock, "exclusive", observed_exclusive)
    monkeypatch.setattr(Path, "open", observed_open)
    monkeypatch.setattr(atomic_io, "write_json", observed_write)
    projects.update_project(project["project_id"], {"github_status": True})
    assert len(observed_writes) == 1
    assert observed_writes[0]["projects"][0]["github_status"] is True


def test_concurrent_settings_updates_preserve_each_others_fields(make_repo):
    project = projects.add_project(str(make_repo()))
    changes = [{"github_status": True}, {"pull_requests": "linked"}, {"hidden": True}]
    ready = threading.Barrier(len(changes))

    def update(change):
        ready.wait(timeout=10)
        return projects.update_project(project["project_id"], change)

    with ThreadPoolExecutor(max_workers=len(changes)) as pool:
        futures = [pool.submit(update, change) for change in changes]
        for future in futures:
            future.result(timeout=15)
    current = projects.get_project(project["project_id"])
    assert all(current[key] == value for change in changes for key, value in change.items())


def test_readers_and_settings_updates_do_not_reprobe_git(make_repo, monkeypatch):
    project = projects.add_project(str(make_repo()))

    def no_git(*args, **kwargs):
        pytest.fail("Registry reads and settings writes must not call Git")

    monkeypatch.setattr(workspace, "_git", no_git)
    assert projects.list_projects() == [project]
    assert projects.get_project(project["project_id"]) == project
    changed = projects.update_project(project["project_id"], {"github_status": True})
    assert changed["github_status"] is True


def test_project_keys_follow_the_file_without_opening_every_folder(make_repo, monkeypatch, _isolated_project_registry):
    """조직의 문이 요청마다 묻는 키 - 파일이 그대로면 폴더를 다시 확인하지 않고, 바뀌면 곧바로 다시 읽는다."""
    assert projects.project_keys() == frozenset()
    first = projects.add_project(make_repo("one"), name="One")
    second = projects.add_project(make_repo("two"), name="Two")
    both = {first["project_key"], second["project_key"]}
    projects.update_project(second["project_id"], {"hidden": True})
    assert projects.project_keys() == both                                     # 숨긴 프로젝트도 배정은 남는다
    with monkeypatch.context() as patched:
        patched.setattr(projects, "_read", lambda _path: pytest.fail("the file did not change"))
        assert projects.project_keys() == both

    doc = _read_store(_isolated_project_registry)
    atomic_io.write_json(_isolated_project_registry, {**doc, "projects": doc["projects"][:1]})          # 다른 프로세스가 고쳤다
    assert projects.project_keys() == {first["project_key"]}
    _isolated_project_registry.write_text("{", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(projects.ProjectError):
            projects.project_keys()
    atomic_io.write_json(_isolated_project_registry, doc)
    assert projects.project_keys() == both
    _isolated_project_registry.unlink()
    assert projects.project_keys() == frozenset()


def test_the_shown_projects_follow_the_file_and_look_at_the_folders_now_and_then(make_repo, monkeypatch, _isolated_project_registry):
    """화면이 3초마다 되풀이하는 목록(D827) - 파일이 그대로면 폴더를 다시 확인하지 않고, 바뀌면 곧바로 다시 읽는다. 옮겨진 폴더는 30초 안에 다시 본다."""
    every = lambda: projects.list_projects(include_hidden=True)
    assert projects.shown_projects() == every() == []
    projects.add_project(make_repo("one"), name="One")
    hidden = projects.add_project(make_repo("two"), name="Two")
    projects.update_project(hidden["project_id"], {"hidden": True})
    assert projects.shown_projects() == every() and len(every()) == 2
    reads, real = [], projects._read
    monkeypatch.setattr(projects, "_read", lambda path: reads.append(1) or real(path))
    projects.shown_projects()
    assert reads == []
    monkeypatch.setattr(projects, "_SHOWN_RECHECK_SECONDS", 0.0)
    projects.shown_projects()
    assert reads == [1]
    monkeypatch.setattr(projects, "_SHOWN_RECHECK_SECONDS", 30.0)
    _isolated_project_registry.write_text("{", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(projects.ProjectError):
            projects.shown_projects()


def test_failed_atomic_replace_preserves_previous_registry(make_repo, monkeypatch, _isolated_project_registry):
    project = projects.add_project(str(make_repo()))
    before = _isolated_project_registry.read_bytes()

    def refuse_replace(*args, **kwargs):
        raise OSError("Synthetic replace failure")

    monkeypatch.setattr(atomic_io, "replace", refuse_replace)
    with pytest.raises((OSError, projects.ProjectError)):
        projects.update_project(project["project_id"], {"github_status": True})
    assert _isolated_project_registry.read_bytes() == before
    assert not list(_isolated_project_registry.parent.glob("projects.json.*.tmp"))


def test_registry_operations_never_call_orca_fetch_or_setup(make_repo, monkeypatch, tmp_path):
    repo = make_repo()
    untracked = repo / "human-work.txt"
    untracked.write_text("Work in progress\n", encoding="utf-8")
    head_before = (repo / ".git" / "HEAD").read_bytes()
    files_before = {path.name: path.read_bytes() for path in repo.iterdir() if path.is_file()}
    real_run = subprocess.run
    calls = []

    def observed_run(argv, *args, **kwargs):
        assert isinstance(argv, (list, tuple)), "Project operations must use argv, not a shell"
        executable = Path(str(argv[0])).stem.lower()
        assert executable == "git", "Project registration must not invoke Orca or setup"
        assert "fetch" not in argv
        assert "clone" not in argv
        assert not {"checkout", "switch", "reset", "clean", "commit", "push", "merge", "rebase"}.intersection(argv)
        assert "worktree" not in argv or "add" not in argv
        assert not kwargs.get("shell", False)
        calls.append(list(argv))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", observed_run)
    project = projects.add_project(
        str(repo), setup=[{"argv": ["must-not-run", "argument"], "timeout_s": 10}],
        worktree_root=str(tmp_path / "future-worktrees"),
    )
    projects.list_projects()
    projects.get_project(project["project_id"])
    projects.update_project(project["project_id"], {"hidden": True})
    assert projects.resolve_base(project) == "main"
    assert calls
    assert not (tmp_path / "future-worktrees").exists()
    assert (repo / ".git" / "HEAD").read_bytes() == head_before
    assert {path.name: path.read_bytes() for path in repo.iterdir() if path.is_file()} == files_before


def test_key_for_path_finds_the_project_of_a_folder_a_subfolder_or_a_linked_worktree(make_repo, tmp_path):
    """팀 기억의 묶임(D543) — run 의 작업 폴더가 어느 프로젝트의 것인가. 등록부는 바꾸지 않는다."""
    repo = make_repo()
    other = make_repo("other")
    project = projects.add_project(repo)
    assert projects.key_for_path(repo) == project["project_key"]
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)
    assert projects.key_for_path(sub) == project["project_key"]
    worktree = tmp_path / "linked"
    _git(repo, "worktree", "add", "-b", "side", str(worktree))
    assert projects.key_for_path(worktree) == project["project_key"]
    assert projects.key_for_path(other) is None                              # 등록되지 않은 저장소
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    assert projects.key_for_path(plain) is None
    assert projects.key_for_path(str(repo) + "-sibling") is None             # 이름이 앞부분만 같은 옆 폴더는 그 프로젝트가 아니다
    before = projects.list_projects(include_hidden=True)
    projects.key_for_path(sub)
    assert projects.list_projects(include_hidden=True) == before


def test_key_for_path_goes_by_the_repository_not_the_enclosing_folder(make_repo, tmp_path, monkeypatch):
    """바깥 프로젝트 폴더 안에 든 다른 저장소는 바깥 프로젝트의 것이 아니다 — 묶이면 공유 기억이 다른 조직으로 샌다(D543). 등록 순서와 상관없다."""
    outer_repo = make_repo("outer")
    (outer_repo / "vendor").mkdir()
    inner_repo = make_repo("outer/vendor/inner")
    stray = make_repo("outer/vendor/stray")
    outer = projects.add_project(outer_repo)
    inner = projects.add_project(inner_repo)
    assert projects.key_for_path(outer_repo) == outer["project_key"]
    assert projects.key_for_path(outer_repo / "vendor") == outer["project_key"]    # 바깥 저장소의 하위 폴더
    assert projects.key_for_path(inner_repo) == inner["project_key"]
    assert projects.key_for_path(stray) is None                                    # 등록되지 않은 저장소는 어느 프로젝트의 것도 아니다
    worktree = outer_repo / "vendor" / "inner-side"
    _git(inner_repo, "worktree", "add", "-b", "side", str(worktree))
    assert projects.key_for_path(worktree) == inner["project_key"]                 # 다른 저장소의 linked worktree


@pytest.mark.parametrize("failure", [projects.ProjectError("Could not identify this repository"), OSError("git is gone"),
                                     subprocess.TimeoutExpired("git", 30)], ids=["not_identified", "os_error", "timeout"])
def test_key_for_path_closes_when_the_repository_cannot_be_confirmed(make_repo, tmp_path, monkeypatch, failure):
    """Acme 클론 안에 Globex 의 linked worktree 가 있을 때 — git 조회가 실패해도 Acme 로 묶지 않는다. 묶으면 Globex 에이전트가 Acme 의 공유 기억을 읽고 쓴다(D543).
    그렇다고 "프로젝트 없음" 도 아니다(D599): 저장소 안의 조회 실패는 실패로 올라가고, 러너는 그 세션을 Personal 로 읽지 않고 그 노드의 기억을 건너뛴다."""
    acme_repo, globex_repo = make_repo("acme"), make_repo("globex")
    acme, globex = projects.add_project(acme_repo), projects.add_project(globex_repo)
    worktree = acme_repo / "globex-side"
    _git(globex_repo, "worktree", "add", "-b", "side", str(worktree))
    assert projects.key_for_path(worktree) == globex["project_key"] and projects.key_for_path(acme_repo) == acme["project_key"]

    def broken(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(projects, "_git_path", broken)
    for folder in (worktree, acme_repo, acme_repo / "src"):
        with pytest.raises(projects.ProjectError):                                 # 어느 프로젝트로도 묶지 않고, 프로젝트 없음으로도 답하지 않는다
            projects.key_for_path(folder)
    assert policy.project_for(worktree) is None                                    # 회사에 배정된 프로젝트가 없는 설치는 등록부를 읽지도 않는다(D787)
    monkeypatch.setattr(policy, "_org_places", lambda: {globex["project_key"]: "ws_" + "2" * 32})
    with pytest.raises(MemoryUnavailable):                                         # 러너가 열쇠에 싣는 값 — 자리를 모르니 그 노드는 기억 없이 간다
        policy.project_for(worktree)
    plain = tmp_path / "plain-folder"
    plain.mkdir()
    assert projects.key_for_path(plain) is None                                    # 저장소 밖의 폴더는 실패가 아니라 프로젝트 없음이다(`.git` 이 위에도 없다)


def test_a_plain_folder_inside_a_clone_is_not_bound_when_git_cannot_answer(make_repo, tmp_path):
    """git 저장소가 아닌 폴더는 경로로 재지 않는다 — 등록된 클론의 폴더였던 자리에 `.git` 이 없어져도 그 프로젝트로 묶지 않는다."""
    repo = make_repo()
    projects.add_project(repo)
    (repo / ".git").rename(repo / "no-longer-git")
    assert projects.key_for_path(repo) is None


def test_key_for_path_is_none_when_nothing_is_registered(tmp_path):
    assert projects.key_for_path(tmp_path) is None
