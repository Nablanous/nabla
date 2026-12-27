"""등록 클론에서 worktree 를 만들고 준비 증거와 교차 프로세스 임대를 관리하며, 잃을 것이 없을 때만 지운다.

실제 worktree 나 브랜치는 만들기 · 준비가 실패해도 보존한다. 두 원장 사이에 중단되더라도 준비
증거가 없으면 시작을 막으며, 소유자의 종료가 확인된 줄만 복구한다. 지우기(`remove_worktree`, WP21)는
Nabla 가 만든 worktree 와 그 로컬 브랜치만 다룬다. 하드 스톱 해제는 해당 루틴의 검증된 worktree 에서 미커밋 변경까지 지운다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend import api_errors, atomic_io, audit, filelock, hostpath, procinfo, projects, safepath, storage, workspace, worktree_setup
from backend.executor.adapters.cli_common import clean_env, run_sync

_log = logging.getLogger("nabla.worktrees")

_STATES = ("creating", "active", "idle", "setup_failed")
_READY = ("ok", "not_needed")
_OPERATIONS = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD",
               "BISECT_LOG", "sequencer", "index.lock", "HEAD.lock")
_SHA = re.compile(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?\Z")


class WorktreeError(ValueError):
    """호출 표면에 그대로 전달할 worktree 거절."""

    def __init__(self, message: str, *, worktree_id: str | None = None, status_code: int = 409):
        super().__init__(message)
        self.worktree_id = worktree_id
        self.status_code = status_code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _no_links(path: Path, *, reject_reparse: bool = False) -> None:
    for ancestor in (*reversed(path.parents), path):
        if ancestor.is_symlink() or getattr(ancestor, "is_junction", lambda: False)():
            raise WorktreeError("Worktree paths and their parents must not be links")
        if reject_reparse:
            try:
                attributes = getattr(ancestor.lstat(), "st_file_attributes", 0)
            except FileNotFoundError:
                continue
            if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise WorktreeError("Routine worktree paths and their parents must not be reparse points")


def _local(raw: Any) -> Path:
    try:
        if not isinstance(raw, (str, os.PathLike)):
            raise WorktreeError("Worktree path must be an absolute local path")
        text = os.fspath(raw)
        projects._reject_network(text)
        path = Path(text).expanduser()
        if not path.is_absolute():
            raise WorktreeError("Worktree path must be absolute")
        _no_links(path)
        return projects._local_path(path, absolute=True)
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc)) from None
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, WorktreeError):
            raise
        raise WorktreeError("Could not resolve this local worktree path") from None


def _key(raw: Any) -> str:
    return os.path.normcase(str(_local(raw)))


def _config(name: str) -> Path:
    path = storage.root() / "config" / name
    _no_links(path)
    return path


@contextmanager
def _locked():
    with filelock.exclusive(_config("worktrees.lock")):
        yield


def _read(name: str, field: str) -> dict:
    path = _config(name)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": 1, field: {}}
    except (OSError, ValueError, UnicodeError) as exc:
        _log.warning("worktree registry unreadable (file=config/%s): %s", name, api_errors.redact_log_text(str(exc)))
        raise WorktreeError("Worktree registry is unreadable. Check workspace settings.") from None
    if (not isinstance(doc, dict) or type(doc.get("schema")) is not int or doc["schema"] != 1
            or not isinstance(doc.get(field), dict)):
        _log.warning("worktree registry invalid schema (file=config/%s, field=%s)", name, field)
        raise WorktreeError("Worktree registry has an invalid format.")
    for key, row in doc[field].items():
        if not isinstance(key, str) or not isinstance(row, dict):
            _log.warning("worktree registry invalid record (file=config/%s)", name)
            raise WorktreeError("Worktree registry contains an invalid record.")
        if field == "worktrees":
            if not safepath.plain_name(key) or safepath.node_id_problem(key):
                raise WorktreeError("Worktree registry contains an invalid id")
            _local(row.get("path"))
            if row.get("worktree_id", key) != key:
                raise WorktreeError("Worktree registry contains an inconsistent id")
    return doc


def _load() -> tuple[dict, dict]:
    return _read("worktrees.json", "worktrees"), _read("worktree-leases.json", "leases")


def _save(ledger: dict, leases: dict) -> None:
    # 원장을 먼저 쓴다. 두 번째 쓰기 전에 죽으면 row.owner 로만 복구하며 시작은 닫힌다.
    atomic_io.write_json(_config("worktrees.json"), ledger)
    atomic_io.write_json(_config("worktree-leases.json"), leases)


def _row(ledger: dict, worktree_id: str) -> dict:
    if not isinstance(worktree_id, str) or worktree_id not in ledger["worktrees"]:
        raise WorktreeError("Worktree not found", worktree_id=worktree_id, status_code=404)
    return ledger["worktrees"][worktree_id]


def _view(worktree_id: str, row: dict) -> dict:
    result = copy.deepcopy(row)
    result["worktree_id"] = worktree_id
    result.setdefault("warnings", [])
    result.setdefault("progress", [])
    result["missing"] = not Path(row["path"]).is_dir()
    return result


def _project(ref: str) -> dict:
    try:
        return projects.get_project(ref)
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc), status_code=404 if str(exc).startswith("Project not found") else 409) from None


def _clone(project: dict, selector: str | None = None) -> dict:
    clones = project["clones"]
    if selector is None:
        selected = clones[0]
    else:
        selected = next((c for c in clones if selector in (c["repo_id"], c["path"])), None)
        if selected is None:
            raise WorktreeError("Clone must be a registered repo_id or checkout path")
    path = _local(selected["path"])
    try:
        actual = projects._inspect_clone(path)
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc)) from None
    if (actual["repo_id"] != selected["repo_id"] or _key(actual["path"]) != _key(path)
            or selected.get("common_dir") and _key(actual["common_dir"]) != _key(selected["common_dir"])):
        raise WorktreeError("Registered clone identity has changed; register the correct checkout")
    return actual


def _git(path: Path, *args: str, timeout: float = 30):
    env = clean_env()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        return run_sync(["git", "-C", str(path), *workspace.own_git(*args), *args],
                        timeout=timeout, env=env)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        # git 의 원문 오류에는 remote URL 과 사용자 정보가 들어갈 수 있으므로 비밀을 가려 로그에만 남긴다.
        _log.warning(
            "worktree git command failed (op=%s, %s): %s",
            args[0] if args else "",
            type(exc).__name__,
            api_errors.redact_log_text(str(exc)),
        )
        raise WorktreeError("Could not complete the worktree Git operation") from None


def _worktree_list(clone: dict) -> list[dict]:
    result = _git(Path(clone["path"]), "worktree", "list", "--porcelain", "-z")
    if result.returncode:
        raise WorktreeError("Could not inspect registered clone worktrees")
    rows: list[dict] = []
    row: dict = {}
    for part in result.stdout.split("\0"):
        if not part:
            if row:
                rows.append(row)
                row = {}
            continue
        key, _, value = part.partition(" ")
        if key == "worktree":
            value = str(_local(value))
        row[key] = value if value else True
    if row:
        rows.append(row)
    return rows


def _root(project: dict, clone: dict, *, clone_entries_out: list[dict] | None = None) -> Path:
    checkout = Path(clone["path"])
    root = _local(project.get("worktree_root") or checkout.parent / (checkout.name + "-worktrees"))
    if root == Path(root.anchor) or _key(root) == _key(Path.home()):
        raise WorktreeError("Worktree root cannot be a filesystem root or home folder")
    forbidden = [storage.root(), *hostpath.known_scratch_roots()]          # 스크래치는 만들지 않고 이름만 견준다(D613)
    try:
        registered = projects.list_projects(include_hidden=True)
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc)) from None
    for registered_project in registered:
        for registered_clone in registered_project["clones"]:
            is_self = (registered_project["project_id"] == project["project_id"]
                       and registered_clone["repo_id"] == clone["repo_id"])
            checked = clone if is_self else _clone(registered_project, registered_clone["repo_id"])
            entries = _worktree_list(checked)
            if is_self and clone_entries_out is not None:
                clone_entries_out.extend(entries)
            forbidden.extend(Path(r["worktree"]) for r in entries if r.get("worktree"))
            forbidden.append(Path(checked["common_dir"]))
    if any(safepath.inside(_local(parent), root) for parent in forbidden):
        raise WorktreeError("Worktree root must be outside Nabla data, scratch folders and registered checkouts")
    if root.exists() and not root.is_dir():
        raise WorktreeError("Worktree root must be a directory")
    return root


_DEFAULT_PROJECTS_RESOLVE_BASE = projects.resolve_base


def _base_with_remotes(project: dict, clone: dict, requested: str | None, warnings: list[str]) -> tuple[dict, list[str] | None]:
    pre_sha: str | None = None
    remote_names: list[str] | None = None
    try:
        if (projects.resolve_base is _DEFAULT_PROJECTS_RESOLVE_BASE
                and _git is _DEFAULT_GIT
                and projects._git is projects._DEFAULT_GIT):
            ref, pre_sha, remote_names = projects._resolve_base_details(
                project, base=requested, clone=clone["repo_id"], inspected=clone,
            )
        else:
            ref = projects.resolve_base(project, base=requested, clone=clone["repo_id"])
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc)) from None
    path = Path(clone["path"])
    fetched = False
    fetch_attempted = False
    if project.get("fetch", "before_create") == "before_create":
        if remote_names is None:
            remotes = _git(path, "remote")
            if remotes.returncode:
                raise WorktreeError("Could not inspect repository remotes")
            remote_names = [line for line in remotes.stdout.splitlines() if line]
        remote = project.get("remote", "origin")
        if remote in remote_names:
            # fetch 의 출발점도 등록한 기본 브랜치다. SHA 는 fetch 이후 한 번만 고정한다.
            source = project.get("default_branch") or ref
            for prefix in (f"refs/remotes/{remote}/", f"{remote}/", "refs/heads/"):
                if source.startswith(prefix):
                    source = source[len(prefix):]
                    break
            # 접두를 벗긴 원격 ref도 옵션이 될 수 있다. 그런 이름은 fetch 없이 로컬 커밋으로 폴백한다.
            if not remote.startswith("-") and not source.startswith("-"):
                fetch_attempted = True
                try:
                    fetched = _git(path, "fetch", "--no-tags", "--end-of-options", remote, source, timeout=60).returncode == 0
                except WorktreeError:
                    fetched = False
            if not fetched:
                warnings.append("Could not fetch the project base; using the last available local commit")
    if not fetch_attempted and pre_sha is not None and _SHA.fullmatch(pre_sha):
        sha = pre_sha
    else:
        resolved = _git(path, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        sha = resolved.stdout.strip()
        if resolved.returncode or not _SHA.fullmatch(sha):
            raise WorktreeError("Project base must name an existing commit")
    return {"ref": ref, "sha": sha, "fetched": fetched}, remote_names


def _base(project: dict, clone: dict, requested: str | None, warnings: list[str]) -> dict:
    record, _ = _base_with_remotes(project, clone, requested, warnings)
    return record


def _branch(project: dict, clone: dict, branch: str, base: dict, ledger: dict, *, remotes: list[str] | None = None) -> str:
    if (not isinstance(branch, str) or len(branch) > 240 or branch != branch.strip()
            or len(branch.split("/")) != 2 or any(not p for p in branch.split("/"))):
        raise WorktreeError("Branch must use topic/short-name")
    parts = branch.split("/")
    if any(safepath.node_id_problem(p) for p in parts):
        raise WorktreeError("Branch contains an invalid path component")
    lowered = branch.lower()
    remote = project.get("remote", "origin")
    protected = {"main", "master", "head"}
    for value in (project.get("default_branch"), base["ref"]):
        if value:
            for prefix in (f"refs/remotes/{remote}/", f"{remote}/", "refs/heads/"):
                if value.startswith(prefix):
                    value = value[len(prefix):]
                    break
            protected.add(value.lower())
    if (lowered in protected or parts[0].lower() in {"main", "master", "head", "stage", "deploy"}
            or lowered.startswith("nabla/run")):
        raise WorktreeError("Branch name is reserved for a protected branch or another run")
    path = Path(clone["path"])
    checked = _git(path, "check-ref-format", "--branch", branch)
    if checked.returncode:
        raise WorktreeError("Branch must be a valid Git branch name")
    refs = _git(path, "for-each-ref", "--format=%(refname)", "refs/heads/", "refs/remotes/")
    if refs.returncode:
        raise WorktreeError("Could not inspect branch collisions")
    ref_lines = refs.stdout.splitlines()
    if any(ref.startswith("refs/remotes/") for ref in ref_lines):
        if remotes is not None and _git is _DEFAULT_GIT:
            remote_names = sorted(remotes, key=len, reverse=True)
        else:
            remotes_res = _git(path, "remote")
            if remotes_res.returncode:
                raise WorktreeError("Could not inspect branch collisions")
            remote_names = sorted(remotes_res.stdout.splitlines(), key=len, reverse=True)
    else:
        remote_names = []
    for ref in ref_lines:
        if ref.startswith("refs/heads/"):
            existing = ref[len("refs/heads/"):]
        elif ref.startswith("refs/remotes/"):
            tail = ref[len("refs/remotes/"):]
            owner = next((name for name in remote_names if tail.startswith(name + "/")), None)
            existing = tail[len(owner) + 1:] if owner else tail.partition("/")[2]
        else:
            continue
        left, right = existing.lower(), lowered
        if left == right or left.startswith(right + "/") or right.startswith(left + "/"):
            raise WorktreeError("Branch already exists locally or on a remote")
    if any(r.get("repo_id") == clone["repo_id"] and str(r.get("branch") or "").lower() == lowered
           for r in ledger["worktrees"].values()):
        raise WorktreeError("Branch is already reserved by another Nabla worktree")
    return branch


def _limits(project: dict, root: Path, ledger: dict) -> None:
    limits = project.get("limits", {})
    maximum = limits.get("max_worktrees", 20)
    count = sum(r.get("project_id") == project["project_id"] and r.get("state") in _STATES
                for r in ledger["worktrees"].values())
    if count >= maximum:
        raise WorktreeError(f"This project has {count} Nabla worktrees; remove finished ones first")
    existing = root
    while not existing.exists():
        existing = existing.parent
    if shutil.disk_usage(existing).free < limits.get("min_free_gb", 10) * 1024 ** 3:
        raise WorktreeError("Not enough free disk space to create a worktree")


def _identity_alive(identity: Any) -> bool | None:
    if not isinstance(identity, dict):
        return None
    return procinfo.alive(identity.get("pid"), identity.get("started_at"), identity.get("platform"))


def _record_clone(row: dict) -> tuple[dict, dict]:
    project = _project(row["project_id"])
    return project, _clone(project, row["repo_id"])


_DEFAULT_GIT = _git


def _member(
    row: dict,
    *,
    clone: dict | None = None,
    entries: list[dict] | None = None,
    head_out: list[str] | None = None,
    ops_out: list[str] | None = None,
) -> bool:
    if clone is None:
        _, clone = _record_clone(row)
    target = _key(row["path"])
    worktree_entries = _worktree_list(clone) if entries is None else entries
    listed = next((r for r in worktree_entries if _key(r["worktree"]) == target
                   and not r.get("bare") and not r.get("prunable")), None)
    if listed is None:
        return False
    if bool(listed.get("detached")) != bool(row.get("detached")):
        return False
    if row.get("branch") and listed.get("branch") != "refs/heads/" + row["branch"]:
        return False
    cwd = Path(row["path"])
    top_raw = common_raw = ""
    if _git is _DEFAULT_GIT:
        flags = ["--show-toplevel", "--git-common-dir"]
        if ops_out is not None:
            for operation in _OPERATIONS:
                flags.extend(("--git-path", operation))
        if head_out is not None:
            flags.append("HEAD")
        expected = 2 + (len(_OPERATIONS) if ops_out is not None else 0) + (1 if head_out is not None else 0)
        both = _git(cwd, "rev-parse", *flags)
        if both.returncode == 0:
            lines = [line.strip() for line in both.stdout.splitlines()]
            if len(lines) == expected and all(lines):
                top_raw, common_raw = lines[0], lines[1]
                pos = 2
                if ops_out is not None:
                    ops_out.extend(lines[pos:pos + len(_OPERATIONS)])
                    pos += len(_OPERATIONS)
                if head_out is not None:
                    head_out.append(lines[pos])
        elif expected > 2:
            # HEAD 가 없거나 옵션 조합이 실패한 경우 기본 2플래그로 폴백한다
            both = _git(cwd, "rev-parse", "--show-toplevel", "--git-common-dir")
            if both.returncode:
                return False
            lines = [line.strip() for line in both.stdout.splitlines()]
            if len(lines) == 2 and all(lines):
                top_raw, common_raw = lines[0], lines[1]
        else:
            return False
    if not top_raw:
        top = _git(cwd, "rev-parse", "--show-toplevel")
        common = _git(cwd, "rev-parse", "--git-common-dir")
        if top.returncode or common.returncode or not top.stdout.strip() or not common.stdout.strip():
            return False
        top_raw, common_raw = top.stdout.strip(), common.stdout.strip()
    common_path = Path(common_raw)
    if not common_path.is_absolute():
        common_path = cwd / common_path
    return _key(top_raw) == target and _key(common_path) == _key(clone["common_dir"])


def _setup_status(row: dict) -> Any:
    setup = row.get("setup")
    status = setup.get("status") if isinstance(setup, dict) else None
    return status if isinstance(status, str) else None


def _recover_row(ledger: dict, worktree_id: str) -> None:
    row = ledger["worktrees"].get(worktree_id)
    if row is None:
        return
    status = _setup_status(row)
    if row.get("state") == "creating":
        clone = None
        entries = None
        try:
            _, clone = _record_clone(row)
            entries = _worktree_list(clone)
            known = any(_key(item["worktree"]) == _key(row["path"]) for item in entries)
        except WorktreeError:
            known = None
        if known is False and not Path(row["path"]).exists():
            del ledger["worktrees"][worktree_id]
            return
        valid = False
        if known is True and status == "not_needed":
            try:
                cwd = Path(row["path"])
                head = _git(cwd, "rev-parse", "HEAD")
                valid = (_member(row, clone=clone, entries=entries)
                         and head.returncode == 0 and head.stdout.strip() == (row.get("base") or {}).get("sha"))
                if row.get("branch"):
                    upstream = _git(cwd, "config", "--get", f"branch.{row['branch']}.remote")
                    valid = valid and upstream.returncode in (0, 1) and not upstream.stdout.strip()
            except WorktreeError:
                valid = False
        if valid:
            row["state"] = "idle"
        else:
            row["state"] = "setup_failed"
            row["setup"] = {**(row.get("setup") if isinstance(row.get("setup"), dict) else {}),
                            "status": "interrupted", "reason": "creation_interrupted"}
    elif status == "pending" or status not in _READY:
        row["state"] = "setup_failed"
        # 소유자가 적은 실패(`_fail` 이 끝나지 않은 준비 때문에 임대를 남긴 경우)는 그 사유를 지킨다. `leftover_processes` 는 회수 뒤에도 다시 준비하지 않는다.
        if status not in ("failed", "interrupted"):
            row["setup"] = {**(row.get("setup") if isinstance(row.get("setup"), dict) else {}),
                            "status": "interrupted", "reason": "setup_interrupted"}
    elif row.get("state") == "active":
        row["state"] = "idle"
    row.pop("owner", None)


def _recover_locked(ledger: dict, leases: dict, *, only_key: str | None = None) -> None:
    for key, lease in list(leases["leases"].items()):
        if only_key is not None and key != only_key:
            continue
        if _identity_alive(lease.get("owner")) is not False:
            continue
        worktree_id = lease.get("worktree_id")
        candidate = ledger["worktrees"].get(worktree_id) if isinstance(worktree_id, str) else None
        if candidate is None or _key(candidate["path"]) != key:
            worktree_id = next((wid for wid, r in ledger["worktrees"].items() if _key(r["path"]) == key), None)
            candidate = ledger["worktrees"].get(worktree_id)
        # 두 원장 사이에 중단된 새 소유자의 기록은 옛 임대의 신원으로 닫지 않는다.
        if (candidate and candidate.get("owner") is not None and candidate.get("owner") != lease.get("owner")
                and _identity_alive(candidate["owner"]) is not False):
            continue
        # POSIX 의 준비 명령은 소유자가 죽어도 남는다. 끝났다고 확인한 뒤에만 다른 준비나 run 에 넘긴다.
        setup = worktree_setup.stop_orphan(lease.get("setup_process"))
        if setup == "running":
            continue
        _recover_row(ledger, worktree_id)
        del leases["leases"][key]
        detail = {"worktree_id": worktree_id}
        if "setup_process" in lease:
            detail["setup_process"] = setup
        audit.record("worktree.lease_reclaimed", "Reclaimed a worktree lease after its owner exited",
                     detail=detail, data_root=storage.root())
    # 원장 쓰기 뒤 임대 쓰기 전에 죽은 창도 신원이 확인된 때만 닫는다.
    for wid, row in list(ledger["worktrees"].items()):
        key = _key(row["path"])
        if only_key is not None and key != only_key:
            continue
        if key not in leases["leases"] and _identity_alive(row.get("owner")) is False:
            _recover_row(ledger, wid)


def recover() -> None:
    """기동과 재점유가 같은 판정을 쓴다. 모르는 소유자와 아직 도는 준비 명령의 임대는 그대로 둔다."""
    with _locked():
        ledger, leases = _load()
        _recover_locked(ledger, leases)
        _save(ledger, leases)


def list_worktrees(project_ref: str | None = None) -> list[dict]:
    try:
        selected = [_project(project_ref)] if project_ref is not None else projects.list_projects(include_hidden=True)
    except projects.ProjectError as exc:
        raise WorktreeError(str(exc)) from None
    project_id = selected[0]["project_id"] if project_ref is not None else None
    with _locked():
        ledger, leases = _load()
        rows = [_view(wid, row) for wid, row in ledger["worktrees"].items()
                if project_id is None or row.get("project_id") == project_id]
        for row in rows:
            row.update(managed=True, git=None, lease=copy.deepcopy(leases["leases"].get(_key(row["path"]))))
    by_path = {_key(row["path"]): row for row in rows}
    for project in selected:
        for registered in project["clones"]:
            try:
                clone = _clone(project, registered["repo_id"])
                entries = _worktree_list(clone)
            except WorktreeError:
                for row in rows:
                    if row.get("repo_id") == registered["repo_id"]:
                        row["warnings"].append("Could not inspect this worktree's registered clone")
                continue
            for entry in entries:
                key = _key(entry["worktree"])
                if key == _key(clone["path"]):
                    continue
                row = by_path.get(key)
                if row is None:
                    # 장부 밖의 작업 트리는 관측만 한다. 이 id 로 준비·임대를 얻을 수 없다.
                    identity = hashlib.sha256((clone["repo_id"] + "\0" + key).encode("utf-8")).hexdigest()[:16]
                    row = {"worktree_id": "external_" + identity, "path": entry["worktree"],
                           "project_id": project["project_id"], "repo_id": clone["repo_id"],
                           "branch": str(entry.get("branch", "")).removeprefix("refs/heads/") or None,
                           "detached": bool(entry.get("detached")), "managed": False, "state": "external",
                           "setup": None, "warnings": [], "progress": [], "lease": copy.deepcopy(leases["leases"].get(key))}
                    rows.append(row)
                    by_path[key] = row
                row["git"] = copy.deepcopy(entry)
                row["missing"] = bool(entry.get("prunable")) or not Path(entry["worktree"]).is_dir()
    for row in rows:
        if row["managed"] and row.get("git") is None:
            row["missing"] = True
    return rows


def get_worktree(id: str) -> dict:
    with _locked():
        ledger, _ = _load()
        return _view(id, _row(ledger, id))


def _ready(row: dict, worktree_id: str) -> None:
    if _setup_status(row) not in _READY:
        raise WorktreeError("Worktree setup has not completed; retry setup before starting a run", worktree_id=worktree_id)
    if row.get("state") not in ("idle", "active"):
        raise WorktreeError("Worktree is not ready to start a run", worktree_id=worktree_id)


def assert_ready(worktree_id: str) -> dict:
    with _locked():
        ledger, leases = _load()
        row = _row(ledger, worktree_id)
        _recover_locked(ledger, leases, only_key=_key(row["path"]))
        _save(ledger, leases)
        row = _row(ledger, worktree_id)
        _ready(row, worktree_id)
        if not _member(row):
            raise WorktreeError("Worktree is missing or no longer belongs to its registered clone", worktree_id=worktree_id)
        return _view(worktree_id, row)


def _lease(row: dict, worktree_id: str, owner_id: str, purpose: str) -> dict:
    return {"worktree_id": worktree_id, "owner_id": owner_id, "run_id": owner_id,
            "purpose": purpose, "owner": procinfo.self_identity("worktree"), "acquired_at": _now()}


def _validate_owner(owner_id: str) -> None:
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 240 or any(ord(c) < 32 for c in owner_id):
        raise WorktreeError("Worktree lease owner must be a nonempty identifier")


def _take(ledger: dict, leases: dict, worktree_id: str, owner_id: str, purpose: str) -> tuple[dict, str]:
    row = _row(ledger, worktree_id)
    key = _key(row["path"])
    _recover_locked(ledger, leases, only_key=key)
    # 다음 준비 검사에서 거절되더라도 회수한 임대와 interrupted 증거는 잃지 않는다.
    _save(ledger, leases)
    row = _row(ledger, worktree_id)
    if key in leases["leases"]:
        raise WorktreeError("Worktree is already in use by a run or setup operation", worktree_id=worktree_id)
    if purpose == "run":
        _ready(row, worktree_id)
    if not _member(row):
        raise WorktreeError("Worktree is missing or no longer belongs to its registered clone", worktree_id=worktree_id)
    leases["leases"][key] = _lease(row, worktree_id, owner_id, purpose)
    return row, key


def acquire(worktree_id, owner_id, *, purpose="run") -> dict:
    _validate_owner(owner_id)
    if purpose not in {"run", "setup"}:
        raise WorktreeError("Worktree lease purpose must be run or setup", worktree_id=worktree_id)
    with _locked():
        ledger, leases = _load()
        row, _ = _take(ledger, leases, worktree_id, owner_id, purpose)
        if purpose == "run":
            _ready(row, worktree_id)
            row.update(state="active", last_run_id=owner_id)
        else:
            _retry_allowed(row, worktree_id)
            row.setdefault("setup", {}).update(status="pending")
        row["owner"] = procinfo.self_identity("worktree")
        _save(ledger, leases)
        return _view(worktree_id, row)


def _owns(lease: dict | None, owner_id: str) -> bool:
    if lease is None or lease.get("owner_id", lease.get("run_id")) != owner_id:
        return False
    owner = lease.get("owner") or {}
    return owner == procinfo.self_identity("worktree")


def release(worktree_id, owner_id) -> None:
    _validate_owner(owner_id)
    with _locked():
        ledger, leases = _load()
        row = _row(ledger, worktree_id)
        key = _key(row["path"])
        lease = leases["leases"].get(key)
        if lease is None:
            return
        if not _owns(lease, owner_id):
            raise WorktreeError("Worktree lease belongs to another owner", worktree_id=worktree_id)
        if _setup_status(row) == "pending":
            row.update(state="setup_failed")
            row["setup"].update(status="interrupted", reason="setup_interrupted")
        elif row.get("state") == "active":
            row["state"] = "idle"
        row.pop("owner", None)
        del leases["leases"][key]
        _save(ledger, leases)


def _event(row: dict, stage: str, status: str) -> dict:
    event = {"stage": stage, "status": status, "at": _now()}
    row.setdefault("progress", []).append(event)
    return event


def _notify(progress: Callable | None, *events: dict) -> None:
    if progress is not None:
        for event in events:
            progress(copy.deepcopy(event))


def _append_event(worktree_id: str, stage: str, status: str, progress: Callable | None) -> None:
    with _locked():
        ledger, leases = _load()
        event = _event(_row(ledger, worktree_id), stage, status)
        _save(ledger, leases)
    _notify(progress, event)


def _fail(worktree_id: str, owner_id: str, exc: BaseException, *, stage: str,
          progress: Callable | None = None) -> None:
    with _locked():
        ledger, leases = _load()
        row = _row(ledger, worktree_id)
        key = _key(row["path"])
        lease = leases["leases"].get(key)
        if not _owns(lease, owner_id):
            return
        result = copy.deepcopy(exc.result) if isinstance(exc, worktree_setup.SetupError) else {
            "status": "failed" if isinstance(exc, Exception) else "interrupted",
            "reason": "creation_failed" if stage == "Worktree" else "setup_interrupted"}
        row.update(state="setup_failed", setup={**(row.get("setup") or {}), **result})
        event = _event(row, stage, "failed")
        # 기록된 준비 명령이 끝났다고 확인한 뒤에만 임대를 놓는다. 정리마저 중단됐거나 트리를 끝내지 못했으면 그 명령이 아직 checkout 을
        # 바꿀 수 있어, 그 기록이 든 임대를 이 소유자 이름으로 남겨 다른 준비 · run 을 막는다. 소유자가 끝난 뒤 복구가 판정한다(`stop_orphan`).
        if worktree_setup.ended(lease.get("setup_process")):
            row.pop("owner", None)
            del leases["leases"][key]
        _save(ledger, leases)
    try:
        _notify(progress, event)
    except Exception:
        pass  # 표시 실패가 이미 확정한 실패 증거를 가리지 않는다.


@contextmanager
def _setup_launch(worktree_id: str, owner_id: str):
    """준비 명령을 띄우는 동안 임대 잠금을 쥐고, 띄운 프로세스의 신원을 같은 잠금 안에서 그 임대에 적는다."""
    with _locked():
        ledger, leases = _load()
        lease = leases["leases"].get(_key(_row(ledger, worktree_id)["path"]))
        if not _owns(lease, owner_id):
            raise WorktreeError("Worktree setup lease has changed", worktree_id=worktree_id)

        def note(process: dict) -> None:
            lease["setup_process"] = process
            # 원장은 바뀌지 않는다. 이 쓰기가 끝나야 준비가 등록 argv 를 시작한다(`worktree_setup._GATE`).
            atomic_io.write_json(_config("worktree-leases.json"), leases)

        yield note


def _finish(worktree_id: str, owner_id: str, project: dict, progress: Callable | None) -> dict:
    row = get_worktree(worktree_id)
    steps = worktree_setup.commands(project, detached=row["detached"])
    if steps:
        _append_event(worktree_id, "Setup", "started", progress)
    result = worktree_setup.run(project, row, launch=lambda: _setup_launch(worktree_id, owner_id))
    with _locked():
        ledger, leases = _load()
        row = _row(ledger, worktree_id)
        key = _key(row["path"])
        if not _owns(leases["leases"].get(key), owner_id):
            raise WorktreeError("Worktree setup lease has changed", worktree_id=worktree_id)
        row.update(setup=result, state="active")
        events = [_event(row, "Setup", "completed" if steps else "skipped"),
                  _event(row, "Files", "deferred"), _event(row, "Session", "deferred")]
        # 독립 만들기는 run 을 시작하지 않는다. 성공 증거와 idle 을 같은 쓰기로 확정한다.
        row["state"] = "idle"
        row.pop("owner", None)
        del leases["leases"][key]
        _save(ledger, leases)
        view = _view(worktree_id, row)
    _notify(progress, *events)
    return view


def create_worktree(project_ref: str, *, branch: str | None = None, base: str | None = None,
                    detached: bool = False, clone: str | None = None, progress: Callable | None = None,
                    connection: str | None = None) -> dict:
    """`connection` 은 이 worktree 를 MCP 로 만든 연결의 id(D629) — 원장의 `created_by.connection` 에 적힌다. 사람 · CLI 가 만들면 None 이다."""
    if type(detached) is not bool:
        raise WorktreeError("detached must be a boolean")
    if detached and branch is not None:
        raise WorktreeError("Detached worktrees cannot have a branch")
    worktree_id = "wt_" + uuid.uuid4().hex[:16]
    owner_id = "create:" + worktree_id
    project = _project(project_ref)
    selected = _clone(project, clone)
    steps = worktree_setup.commands(project, detached=detached)
    with _locked():
        ledger, leases = _load()
        _recover_locked(ledger, leases)
        root = _root(project, selected)
        warnings: list[str] = []
        base_record, remote_names = _base_with_remotes(project, selected, base, warnings)
        selected_branch = None if detached else _branch(
            project, selected, branch if branch is not None else "feat/task-" + worktree_id[3:],
            base_record, ledger, remotes=remote_names,
        )
        segment = selected_branch.rsplit("/", 1)[-1] if selected_branch else "task-" + worktree_id[3:]
        target = root / segment
        if not safepath.plain_name(segment) or safepath.node_id_problem(segment) or not safepath.inside(root, target):
            raise WorktreeError("Worktree path must be a single component inside its root")
        _no_links(target)
        if target.exists() or any(_key(r["path"]) == _key(target) for r in ledger["worktrees"].values()):
            raise WorktreeError("Worktree path already exists or is reserved")
        _limits(project, root, ledger)
        row = {"worktree_id": worktree_id, "path": str(target), "project_id": project["project_id"],
               "repo_id": selected["repo_id"], "project_key": project["project_key"],
               "branch": selected_branch, "detached": detached, "base": base_record, "created_at": _now(),
               "created_by": {"kind": "worktree", "run_id": None, "task_id": None, "connection": connection},
               "state": "creating", "last_run_id": None, "leftover": None,
               "setup": {"status": "pending" if steps else "not_needed", "argv_sha256": worktree_setup.argv_sha256(steps)},
               "warnings": warnings, "progress": [], "owner": procinfo.self_identity("worktree")}
        event = _event(row, "Worktree", "started")
        ledger["worktrees"][worktree_id] = row
        leases["leases"][_key(target)] = _lease(row, worktree_id, owner_id, "setup")
        _save(ledger, leases)
    stage = "Worktree"
    try:
        _notify(progress, event)
        with _locked():
            ledger, leases = _load()
            row = _row(ledger, worktree_id)
            if not _owns(leases["leases"].get(_key(target)), owner_id):
                raise WorktreeError("Worktree creation lease has changed", worktree_id=worktree_id)
            # 임대 기록 뒤의 바꿔치기도 git 을 부르기 직전에 다시 검사한다.
            selected = _clone(project, selected["repo_id"])
            if _key(_root(project, selected)) != _key(root) or target.exists():
                raise WorktreeError("Worktree destination changed while creating it")
            root.mkdir(parents=True, exist_ok=True)
            _no_links(target)
            args = ["worktree", "add"]
            args += ["--detach"] if detached else ["--no-track", "-b", selected_branch]
            result = _git(Path(selected["path"]), *args, str(target), base_record["sha"], timeout=120)
            head_out: list[str] = []
            if result.returncode or not _member(row, clone=selected, head_out=head_out):
                raise WorktreeError("Could not create the new worktree; any partial checkout has been preserved")
            if head_out:
                head_sha = head_out[0]
            else:
                head = _git(target, "rev-parse", "HEAD")
                if head.returncode:
                    raise WorktreeError("New worktree HEAD does not match its fixed base commit")
                head_sha = head.stdout.strip()
            if head_sha != base_record["sha"]:
                raise WorktreeError("New worktree HEAD does not match its fixed base commit")
            if selected_branch:
                upstream = _git(target, "config", "--get", f"branch.{selected_branch}.remote")
                if upstream.returncode not in (0, 1) or upstream.stdout.strip():
                    raise WorktreeError("New worktree unexpectedly tracks an upstream; it is not ready to use")
            event = _event(row, "Worktree", "completed")
            _save(ledger, leases)
        audit.record("worktree.created", "Created a project worktree", detail={"worktree_id": worktree_id,
                     "project_id": project["project_id"], "detached": detached},
                     data_root=storage.root(), workspace=target)
        _notify(progress, event)
        stage = "Setup"
        return _finish(worktree_id, owner_id, project, progress)
    except BaseException as exc:
        _fail(worktree_id, owner_id, exc, stage=stage, progress=progress)
        if isinstance(exc, Exception):
            if isinstance(exc, (WorktreeError, worktree_setup.SetupError)):
                message = api_errors.safe_api_detail(
                    exc, fallback="Could not prepare the new worktree",
                    logger=_log, context=f"worktree {worktree_id} ({stage})",
                )
            else:
                _log.warning("worktree %s failed in %s (%s): %s", worktree_id, stage, type(exc).__name__, api_errors.redact_log_text(str(exc)))
                message = "Could not prepare the new worktree"
            raise WorktreeError(message, worktree_id=worktree_id) from None
        raise


def _retry_allowed(row: dict, worktree_id: str) -> None:
    if (row.get("setup") or {}).get("reason") == "leftover_processes":
        # 끝냈다고 확인하지 못한 준비 프로세스가 아직 이 checkout 을 바꿀 수 있다.
        raise WorktreeError("Setup left processes that could not be stopped; create a new worktree", worktree_id=worktree_id)
    if (row.get("detached") is not False or row.get("state") != "setup_failed"
            or _setup_status(row) not in {"failed", "interrupted"}
            or (row.get("setup") or {}).get("reason") == "creation_failed"
            or row.get("last_run_id") is not None):
        raise WorktreeError("Setup can only be retried for an unused writable worktree whose initial setup failed", worktree_id=worktree_id)
    cwd = _local(row["path"])
    ops_paths: list[str] | None = None
    if _git is _DEFAULT_GIT:
        args = [arg for operation in _OPERATIONS for arg in ("--git-path", operation)]
        combined = _git(cwd, "rev-parse", *args, "HEAD")
        lines = [line.strip() for line in combined.stdout.splitlines()] if combined.returncode == 0 else []
        if len(lines) == len(_OPERATIONS) + 1 and all(lines):
            ops_paths = lines[:len(_OPERATIONS)]
            head_sha = lines[-1]
        else:
            head = _git(cwd, "rev-parse", "HEAD")
            if head.returncode:
                raise WorktreeError("Worktree HEAD changed; create a new worktree to run setup", worktree_id=worktree_id)
            head_sha = head.stdout.strip()
    else:
        head = _git(cwd, "rev-parse", "HEAD")
        if head.returncode:
            raise WorktreeError("Worktree HEAD changed; create a new worktree to run setup", worktree_id=worktree_id)
        head_sha = head.stdout.strip()
    if head_sha != (row.get("base") or {}).get("sha"):
        raise WorktreeError("Worktree HEAD changed; create a new worktree to run setup", worktree_id=worktree_id)
    dirty = _git(cwd, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if dirty.returncode or dirty.stdout:
        raise WorktreeError("Worktree has changes; create a new worktree to run setup", worktree_id=worktree_id)
    if ops_paths is not None:
        for raw in ops_paths:
            path = Path(raw)
            if (path if path.is_absolute() else cwd / path).exists():
                raise WorktreeError("Worktree has a Git operation in progress", worktree_id=worktree_id)
    else:
        _no_operation(cwd, worktree_id)


def _no_operation(cwd: Path, worktree_id: str) -> None:
    """병합 · rebase · cherry-pick · revert · bisect 가 그 checkout 에서 진행 중이거나 Git 잠금이 남았으면 거절한다."""
    if _git is _DEFAULT_GIT:
        args = [arg for operation in _OPERATIONS for arg in ("--git-path", operation)]
        result = _git(cwd, "rev-parse", *args)
        if result.returncode:
            raise WorktreeError("Could not inspect worktree Git operations", worktree_id=worktree_id)
        lines = [line.strip() for line in result.stdout.splitlines()]
        if len(lines) == len(_OPERATIONS) and all(lines):
            for raw in lines:
                path = Path(raw)
                if (path if path.is_absolute() else cwd / path).exists():
                    raise WorktreeError("Worktree has a Git operation in progress", worktree_id=worktree_id)
            return
    for operation in _OPERATIONS:
        result = _git(cwd, "rev-parse", "--git-path", operation)
        if result.returncode or not result.stdout.strip():
            raise WorktreeError("Could not inspect worktree Git operations", worktree_id=worktree_id)
        path = Path(result.stdout.strip())
        if (path if path.is_absolute() else cwd / path).exists():
            raise WorktreeError("Worktree has a Git operation in progress", worktree_id=worktree_id)


def retry_setup(worktree_id: str, *, progress: Callable | None = None) -> dict:
    owner_id = "setup:" + uuid.uuid4().hex
    with _locked():
        ledger, leases = _load()
        row, _ = _take(ledger, leases, worktree_id, owner_id, "setup")
        _retry_allowed(row, worktree_id)
        project, _ = _record_clone(row)
        steps = worktree_setup.commands(project, detached=False)
        row["setup"] = {"status": "pending", "argv_sha256": worktree_setup.argv_sha256(steps)}
        row["owner"] = procinfo.self_identity("worktree")
        _save(ledger, leases)
    try:
        return _finish(worktree_id, owner_id, project, progress)
    except BaseException as exc:
        _fail(worktree_id, owner_id, exc, stage="Setup", progress=progress)
        if isinstance(exc, Exception):
            if isinstance(exc, (WorktreeError, worktree_setup.SetupError)):
                message = api_errors.safe_api_detail(
                    exc, fallback="Could not prepare the worktree",
                    logger=_log, context=f"worktree retry setup {worktree_id}",
                )
            else:
                _log.warning("worktree %s retry setup failed (%s): %s", worktree_id, type(exc).__name__, api_errors.redact_log_text(str(exc)))
                message = "Could not prepare the worktree"
            raise WorktreeError(message, worktree_id=worktree_id) from None
        raise


# ── 지우기(WP21) ──────────────────────────────────────────────────────────────────────────────────────────
_REMOVE_TIMEOUT = 600          # 큰 무시 폴더(`node_modules` · `.venv`)를 지우는 시간까지 기다린다
_KEPT_TOPICS = {"main", "master", "head", "stage", "deploy"}


def _is_junction(entry: os.DirEntry) -> bool:
    check = getattr(entry, "is_junction", None)          # 3.12 부터. 3.11 의 Windows 는 재분석 지점 속성으로 잰다
    if check is not None:
        return check()
    attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and entry.is_dir(follow_symlinks=False)


def _folder_link(entry: os.DirEntry, base: Path) -> bool:
    """Git 이 지우다가 따라 들어갈 수 있는 폴더 링크인가. Windows 는 junction 과 디렉터리 심볼릭 링크 모두(끊긴 것도), POSIX 는 밖을 가리키는 것만."""
    if os.name == "nt":
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        return _is_junction(entry) or (entry.is_symlink() and bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY))
    return entry.is_symlink() and os.path.isdir(entry.path) and not safepath.inside(base, Path(entry.path))


def _linked_folder(root: Path, *, protect_git: bool = False) -> str | None:
    """worktree 안의 폴더 링크(junction · 디렉터리 심볼릭 링크)의 상대 경로, 없으면 None. 링크 안으로는 들어가지 않는다.

    Git for Windows 의 `git worktree remove` 는 무시 폴더 속 junction 을 따라 들어가 대상의 내용을 지운다(2.53 에서 실측) - 대상이 worktree 밖이면
    남의 파일이 사라지고, 안이어도 지우기가 "Directory not empty" 로 반쯤 남는다. POSIX 의 Git 은 링크를 따라가지 않지만 밖을 가리키는 링크는 같은
    까닭으로 거절한다."""
    base = Path(os.path.realpath(root))
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as found:
                entries = list(found)
            for entry in entries:
                if protect_git and folder != root and entry.name.casefold() == ".git":
                    raise WorktreeError("Worktree contains a nested Git checkout")
                if entry.is_symlink() or _is_junction(entry):
                    if _folder_link(entry, base):
                        return os.path.relpath(entry.path, root)
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
        except OSError:
            raise WorktreeError("Could not inspect every folder in this worktree") from None
    return None


def _branch_tip(clone: Path, branch: str) -> str | None:
    result = _git(clone, "rev-parse", "--verify", "--quiet", "--end-of-options", f"refs/heads/{branch}^{{commit}}")
    sha = result.stdout.strip()
    if result.returncode == 0 and _SHA.fullmatch(sha):
        return sha
    if result.returncode == 1 and not sha:
        return None
    raise WorktreeError("Could not inspect the worktree's branch")


def _unpushed(clone: Path, tip: str, base: Any) -> int:
    """`tip` 에서 닿는 커밋 가운데 원격 추적 ref 에도, worktree 를 만든 기준 커밋에도 없는 것의 수 - 지우면 잃는 커밋이다."""
    if _git is _DEFAULT_GIT and isinstance(base, str) and tip == base and _SHA.fullmatch(base):
        return 0
    args = ["rev-list", "--count", tip, "--not", "--remotes"]
    if isinstance(base, str) and _SHA.fullmatch(base):
        args.append(base)
    result = _git(clone, *args)
    count = result.stdout.strip()
    if result.returncode or not count.isdigit():
        raise WorktreeError("Could not inspect the worktree's commits")
    return int(count)


def _branch_kept(project: dict, branch: str) -> bool:
    """Nabla 가 만드는 꼴(`topic/short-name`)이 아니거나 기본 · 보호 · run 브랜치 이름이면 지우지 않는다(원장을 손으로 고친 경우의 방어)."""
    parts = branch.split("/")
    default = str(project.get("default_branch") or "").removeprefix("refs/heads/")
    lowered = branch.lower()
    return (len(parts) != 2 or parts[0].lower() in _KEPT_TOPICS or lowered == default.lower()
            or lowered.startswith("nabla/run"))


def _checked_out(entries: list[dict], branch: str, path: Path) -> bool:
    """이 worktree 밖의 checkout 이 그 브랜치를 쥐고 있는가."""
    return any(_key(entry["worktree"]) != _key(path) and entry.get("branch") == "refs/heads/" + branch for entry in entries)


def _inside_here(path: Path, place: Path) -> bool:
    try:
        return safepath.inside(path, place)
    except OSError:
        return False


def _removal_plan(worktree_id: str, row: dict, *, discard: bool = False) -> dict:
    """지우기 전에 잃을 것을 잰다. 하나라도 있으면 아무것도 바꾸지 않고 까닭과 함께 거절한다."""
    project, clone = _record_clone(row)
    clone_path = Path(clone["path"])
    if discard:
        _no_links(Path(row["path"]), reject_reparse=True)
    path = _local(row["path"])
    entries: list[dict] = []
    if discard:
        root = _root(project, clone, clone_entries_out=entries)
        expected = root / row["branch"].rsplit("/", 1)[-1]
        if path != expected:
            raise WorktreeError("Routine worktree is outside its current configured destination", worktree_id=worktree_id)
    if not entries:
        entries = _worktree_list(clone)
    if _key(path) == _key(clone_path) or (entries and _key(entries[0]["worktree"]) == _key(path)):
        raise WorktreeError("The project's main checkout is never removed", worktree_id=worktree_id)
    if _inside_here(path, storage.root()) or _inside_here(path, Path(__file__).resolve().parents[1]):   # 데이터 뿌리 · 코드 뿌리
        raise WorktreeError("Nabla is running from this worktree, so it cannot remove it", worktree_id=worktree_id)
    try:
        current = Path.cwd()
    except OSError:
        current = None
    if current is not None and _inside_here(path, current):
        raise WorktreeError("The current folder is inside this worktree; run the removal from another folder", worktree_id=worktree_id)
    listed = next((entry for entry in entries if _key(entry["worktree"]) == _key(path)), None)
    if listed is not None and listed.get("locked"):
        raise WorktreeError("Worktree is locked in Git; unlock it with git worktree unlock first", worktree_id=worktree_id)
    branch = row.get("branch") or None
    branch_sha = _branch_tip(clone_path, branch) if branch else None
    head = None
    if path.exists():
        ops_out: list[str] = []
        if listed is None or not _member(row, clone=clone, entries=entries, ops_out=ops_out):
            raise WorktreeError("The worktree folder no longer matches its record, so Nabla leaves it in place; move or delete "
                                "the folder yourself, then remove the worktree again", worktree_id=worktree_id)
        dirty = _git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        if dirty.returncode:
            raise WorktreeError("Could not inspect worktree changes", worktree_id=worktree_id)
        if dirty.stdout and not discard:
            raise WorktreeError("Worktree has uncommitted changes or untracked files; commit, move or delete them first",
                                worktree_id=worktree_id)
        if ops_out:
            for raw in ops_out:
                op_path = Path(raw)
                if (op_path if op_path.is_absolute() else path / op_path).exists():
                    raise WorktreeError("Worktree has a Git operation in progress", worktree_id=worktree_id)
        else:
            _no_operation(path, worktree_id)
        # 상태 · 진행 중 작업 검사를 지난 뒤 최신 HEAD 를 다시 확인한다(detached worktree 외부 커밋 유실 방지).
        resolved = _git(path, "rev-parse", "--verify", "HEAD")
        head = resolved.stdout.strip()
        if resolved.returncode or not _SHA.fullmatch(head):
            raise WorktreeError("Could not inspect the worktree's commits", worktree_id=worktree_id)
        if discard:
            # Git 의 강제 제거는 하위 모듈까지 지울 수 있어 초기화 여부에 관계없이 차단한다.
            index = _git(path, "ls-files", "--stage", "-z")
            if index.returncode or any(entry.startswith("160000 ") for entry in index.stdout.split("\0")):
                raise WorktreeError("Cannot discard a routine worktree with submodules", worktree_id=worktree_id)
        link = _linked_folder(path, protect_git=True) if discard else _linked_folder(path)
        if link is not None:
            raise WorktreeError(f"Worktree contains a folder link ({link}); delete the link first, because Git would also "
                                "delete the files it points to", worktree_id=worktree_id)
    elif listed is not None and _SHA.fullmatch(str(listed.get("HEAD") or "")):
        head = listed["HEAD"]                              # 폴더는 사라졌지만 Git 이 기억하는 HEAD 의 커밋도 잃을 수 있다
    base = (row.get("base") or {}).get("sha")
    if discard and path.exists() and (head != base or branch_sha != base):
        raise WorktreeError("Routine worktree no longer points to its original commit", worktree_id=worktree_id)
    for tip in sorted({sha for sha in (head, branch_sha) if sha}):
        count = _unpushed(clone_path, tip, base)
        if count:
            raise WorktreeError(f"Worktree has commits that are not on a remote ({count}); push them first", worktree_id=worktree_id)
    keep = None
    if branch_sha is not None:
        if _branch_kept(project, branch):
            keep = f"Kept the branch {branch}: Nabla only deletes the topic branches it creates"
        elif _checked_out(entries, branch, path):
            keep = f"Kept the branch {branch}: another checkout has it checked out"
    return {"project_id": project["project_id"], "clone": clone, "path": path, "listed": listed is not None,
            "branch": branch, "branch_sha": branch_sha, "keep": keep, "discard": discard}


def _remove_checkout(worktree_id: str, plan: dict) -> list[str]:
    """검증된 폴더와 Git 의 관리 기록을 함께 지운다."""
    path = plan["path"]
    if not plan["listed"]:
        return []
    args = ["worktree", "remove"]
    if plan["discard"]:
        _no_links(path, reject_reparse=True)
        args.append("--force")
    _git(Path(plan["clone"]["path"]), *args, str(path), timeout=_REMOVE_TIMEOUT)
    if any(_key(entry["worktree"]) == _key(path) for entry in _worktree_list(plan["clone"])):
        raise WorktreeError("Git could not remove the worktree; close programs that use its files and try again "
                            "(a worktree with submodules is not removed)", worktree_id=worktree_id)
    if path.exists():
        reason = "Some files in the worktree folder could not be deleted; close programs that use them and delete the folder"
        if plan["discard"]:
            raise WorktreeError(reason, worktree_id=worktree_id)
        return [reason]
    return []


def _delete_branch(plan: dict, warnings: list[str]) -> bool:
    """잰 커밋을 그대로 가리키고 다른 checkout 이 쥐지 않았을 때만 로컬 브랜치를 지운다(`update-ref -d <ref> <old>`). 원격 브랜치는 그대로다."""
    clone, branch = Path(plan["clone"]["path"]), plan["branch"]
    try:
        if _checked_out(_worktree_list(plan["clone"]), branch, plan["path"]):
            warnings.append(f"Kept the branch {branch}: another checkout has it checked out")
            return False
        if _git(clone, "update-ref", "-d", f"refs/heads/{branch}", plan["branch_sha"]).returncode:
            warnings.append(f"Kept the branch {branch}: it moved while the worktree was being removed")
            return False
    except WorktreeError:
        warnings.append(f"Could not delete the branch {branch}; delete it with git")
        return False
    try:
        # `git branch -D` 처럼 브랜치 설정(`git push -u` 가 남긴 upstream)도 걷는다. 남으면 같은 이름의 새 worktree 가 upstream 검사에서 거절된다.
        names = _git(clone, "config", "--local", "--name-only", "--get-regexp", r"^branch\.")
        if (names.returncode == 0 and any(name.startswith(f"branch.{branch}.") for name in names.stdout.splitlines())
                and _git(clone, "config", "--local", "--remove-section", f"branch.{branch}").returncode):
            warnings.append(f"Deleted the branch {branch} but could not clear its Git settings")
    except WorktreeError:
        warnings.append(f"Deleted the branch {branch} but could not clear its Git settings")
    return True


def _drop_lease(worktree_id: str, owner_id: str) -> None:
    with _locked():
        ledger, leases = _load()
        row = ledger["worktrees"].get(worktree_id)
        key = _key(row["path"]) if row is not None else None
        if key is not None and _owns(leases["leases"].get(key), owner_id):
            del leases["leases"][key]
            _save(ledger, leases)


def remove_worktree(worktree_id: str) -> dict:
    """Nabla 가 만든 worktree 와 그 로컬 브랜치를 지운다(WP21). REST(`DELETE /api/worktrees/{worktree_id}`)와 `nabla worktrees remove` 가 같이 부른다.

    잃을 것이 있으면 아무것도 지우지 않고 까닭과 함께 거절한다 - 커밋 안 한 변경과 추적 안 되는 파일, 원격에 없는 커밋, 진행 중인 Git 작업,
    다른 run · 준비 · 지우기의 임대, 메인 체크아웃, Git 이 따라 들어갈 폴더 링크(`_linked_folder`). 무시 파일(빌드 산출물 · 로컬 설정)은 Git 의 깨끗함 판정에
    들지 않아 폴더와 함께 지워진다. 원격 브랜치는 지우지 않는다. 검사와 지우기는 `remove:` 임대를 쥔 채 잠금 밖에서 돌아(큰 폴더를 지우는
    동안 원장을 막지 않는다) 그 사이에 run 이나 준비가 이 worktree 를 잡지 못한다. 그 소유자가 죽으면 임대는 다른 임대처럼 복구가 거둔다."""
    return _remove_worktree(worktree_id)


def discard_routine_worktree(worktree_id: str, *, project_id: str, branch: str, run_id: str) -> dict:
    """사람이 하드 스톱 행을 해제할 때 그 행이 가리키는 실행의 격리 worktree 만 정리한다."""
    if (not isinstance(project_id, str) or not project_id
            or not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{12}", run_id)
            or not isinstance(branch, str)
            or not re.fullmatch(r"routine/[a-z0-9-]{1,32}-[0-9]{8}-[0-9]{6}-" + run_id[:6], branch)):
        raise WorktreeError("Invalid routine worktree reference", worktree_id=worktree_id)
    return _remove_worktree(worktree_id, routine=(project_id, branch, run_id))


def _remove_worktree(worktree_id: str, *, routine: tuple[str, str, str] | None = None) -> dict:
    if isinstance(worktree_id, str) and worktree_id.startswith("external_"):
        raise WorktreeError("Only worktrees that Nabla created can be removed; remove this one with git", worktree_id=worktree_id)
    owner_id = "remove:" + uuid.uuid4().hex
    with _locked():
        ledger, leases = _load()
        row = _row(ledger, worktree_id)
        key = _key(row["path"])
        _recover_locked(ledger, leases, only_key=key)
        _save(ledger, leases)
        row = _row(ledger, worktree_id)
        if routine is not None:
            project_id, branch, run_id = routine
            created_by = row.get("created_by") or {}
            if (row.get("project_id") != project_id or row.get("branch") != branch or row.get("detached")
                    or created_by.get("kind") != "worktree" or created_by.get("connection") is not None
                    or row.get("last_run_id") not in (None, run_id)):
                raise WorktreeError("Worktree does not belong to this routine run", worktree_id=worktree_id)
        if key in leases["leases"] or row.get("owner") is not None:
            raise WorktreeError("Worktree is in use by a run, setup or removal; try again when it has finished", worktree_id=worktree_id)
        leases["leases"][key] = _lease(row, worktree_id, owner_id, "remove")
        _save(ledger, leases)
        row = copy.deepcopy(row)
    try:
        plan = _removal_plan(worktree_id, row, discard=True) if routine is not None else _removal_plan(worktree_id, row)
        warnings = _remove_checkout(worktree_id, plan)
        deleted = False
        with _locked():
            ledger, leases = _load()
            if plan["branch_sha"] is not None:
                if plan["keep"]:
                    warnings.append(plan["keep"])
                else:
                    deleted = _delete_branch(plan, warnings)
            ledger["worktrees"].pop(worktree_id, None)
            if _owns(leases["leases"].get(key), owner_id):
                del leases["leases"][key]
            _save(ledger, leases)
    except BaseException as exc:
        try:
            _drop_lease(worktree_id, owner_id)
        except Exception:
            pass  # 놓지 못한 임대는 이 프로세스가 끝난 뒤 복구가 거둔다. 원래의 거절 까닭을 가리지 않는다.
        if isinstance(exc, WorktreeError) and exc.worktree_id is None:
            raise WorktreeError(str(exc), worktree_id=worktree_id, status_code=exc.status_code) from None
        raise
    audit.record("worktree.removed", "Removed a project worktree",
                 detail={"worktree_id": worktree_id, "project_id": row.get("project_id"),
                         "detached": bool(row.get("detached")), "branch_deleted": deleted},
                 data_root=storage.root(), workspace=Path(row["path"]))
    return {"worktree_id": worktree_id, "path": row["path"], "project_id": row.get("project_id"), "repo_id": row.get("repo_id"),
            "branch": plan["branch"], "detached": bool(row.get("detached")), "removed": True, "branch_deleted": deleted,
            "warnings": warnings}
