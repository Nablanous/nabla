"""호스트의 프로젝트 등록부. Git 조회만 하고 저장은 데이터 뿌리의 파일 하나에 모은다.

논리 프로젝트는 정규화한 원격 주소, 클론은 git common dir 로 구분한다. 이 모듈은
등록된 설정을 보존할 뿐 setup 실행, 원격 접근, worktree 생성이나 자동 찾기를 하지 않는다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from backend import atomic_io, filelock, read_scope, safepath, storage, workspace


class ProjectError(ValueError):
    """프로젝트 입력이나 등록 파일이 유효하지 않다."""


_SETTINGS = {
    "name", "remote", "default_branch", "fetch", "worktree_root", "setup", "setup_on",
    "limits", "hidden", "github_status", "pull_requests", "autonomy", "worktree_include", "brief",
}
# 프로젝트 화면 Overview 의 짧은 소개(D669) - 사람이 쓰고 사람이 읽는다. 에이전트의 프롬프트에는 넣지 않는다
BRIEF_MAX = 2000
_REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*\Z")
_HEX_ID = re.compile(r"[0-9a-f]{16}\Z")
_keys_seen: tuple[Path, tuple[int, int, int] | None, frozenset[str]] | None = None      # 등록부의 자리 · 지문 · 키(`project_keys`)
_shown: tuple[Path, tuple[int, int, int] | None, float, list[dict[str, Any]]] | None = None      # 등록부의 자리 · 지문 · 읽은 때 · 목록(`shown_projects`)
_SHOWN_RECHECK_SECONDS = 30.0


def _text(value: Any, field: str, *, limit: int = 1024) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ProjectError(f"{field} must be a nonempty string without control characters")
    return value.strip()


def _reject_network(raw: str) -> None:
    # resolve/is_dir 이전에 검사한다. UNC 해석만으로도 SMB 인증이 나갈 수 있다.
    if safepath.network_path(raw):
        raise ProjectError("Network (UNC) and WSL paths are not supported; choose a local folder")


def _local_path(raw: Any, *, absolute: bool = False) -> Path:
    if not isinstance(raw, (str, os.PathLike)):
        raise ProjectError("Path must be a nonempty local path")
    text = _text(os.fspath(raw), "Path", limit=32767)
    _reject_network(text)
    path = Path(text).expanduser()
    _reject_network(str(path))
    if absolute and not path.is_absolute():
        raise ProjectError("Path must be absolute")
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(path):
            raise ProjectError("Network (UNC) and WSL paths are not supported; choose a local folder")
    try:
        resolved = safepath._resolved(path)
    except (OSError, RuntimeError, ValueError):
        raise ProjectError("Could not resolve this local path") from None
    _reject_network(str(resolved))
    return resolved


def _path_key(raw: Any) -> str:
    return os.path.normcase(str(_local_path(raw)))


def normalize_remote(raw: str) -> str:
    """https/ssh/scp 주소를 자격·질의 없는 키로 만든다. GitHub 경로는 대소문자를 접는다."""
    text = _text(raw, "Remote URL", limit=32767)
    default_port = None
    try:
        if re.match(r"^[A-Za-z]:[/\\]", text) or text.startswith(("/", "\\", "./", "../")):
            return _path_key(text)
        if "://" in text:
            url = urlsplit(text)
            if url.scheme == "file":
                if url.hostname not in (None, "", "localhost"):
                    raise ProjectError("Network file remotes are not supported")
                local = unquote(url.path)
                if os.name == "nt" and re.match(r"^/[A-Za-z]:/", local):
                    local = local[1:]
                return _path_key(local)
            if url.scheme.lower() not in {"http", "https", "ssh", "git", "git+ssh"}:
                raise ProjectError("Unsupported remote URL scheme")
            default_port = {"http": 80, "https": 443, "ssh": 22, "git": 9418, "git+ssh": 22}[url.scheme.lower()]
            host, path, port = url.hostname, url.path, url.port
        else:
            # scp 형식의 사용자 부분도 식별자에 남기지 않는다.
            scp = re.fullmatch(r"(?:[^/@:\\]+@)?([^/@:\\]+):(.+)", text)
            if "@" not in text and re.match(r"^[^/:]+:[0-9]+/", text):
                url = urlsplit("//" + text)
                host, path, port = url.hostname, url.path, url.port
            elif scp:
                host, path, port = scp.group(1), scp.group(2), None
                path = path.split("?", 1)[0].split("#", 1)[0]
            elif "/" in text and not text.startswith("~"):
                url = urlsplit("//" + text)
                host, path, port = url.hostname, url.path, url.port
            else:
                return _path_key(text)
        if not host:
            raise ProjectError("Remote URL must contain a host and repository path")
        host = host.lower()
        if not re.fullmatch(r"[a-z0-9.-]+", host) or "@" in path or ":" in path:
            raise ProjectError("Remote URL must contain a valid host and repository path")
        path = path.strip("/")
        if path.lower().endswith(".git"):
            path = path[:-4]
        if not path or any(p in ("", ".", "..") for p in path.split("/")):
            raise ProjectError("Remote URL must contain a repository path")
        suffix = f":{port}" if port is not None and port != default_port else ""
        if host == "github.com":
            if len(path.split("/")) != 2:
                raise ProjectError("GitHub remotes must name an owner and repository")
            return f"{host}{suffix}/{path.lower()}"
        return f"{host}{suffix}/{path}"
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, ProjectError):
            raise
        # URL 파서의 오류에는 원래 주소나 사용자 정보가 섞일 수 있다.
        raise ProjectError("Remote URL is invalid") from None


def project_id(project_key: str) -> str:
    key = _text(project_key, "Project key", limit=32767)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _id_of(path_key: str) -> str:
    return hashlib.sha256(path_key.encode("utf-8")).hexdigest()[:16]


def repo_id(common_dir: str | Path) -> str:
    return _id_of(_path_key(common_dir))


def _git(path: Path, *args: str):
    try:
        return workspace._git(path, *args)
    except workspace.WorkspaceError as exc:
        raise ProjectError(str(exc)) from None
    except (OSError, subprocess.SubprocessError):
        raise ProjectError("Could not inspect this repository with git") from None


def _parse_git_path(path: Path, raw: str) -> Path:
    raw = raw.strip()
    if not raw:
        raise ProjectError("Could not identify this repository")
    _reject_network(raw)
    candidate = Path(raw)
    return _local_path(candidate if candidate.is_absolute() else path / candidate)


def _git_path(path: Path, flag: str) -> Path:
    result = _git(path, "rev-parse", flag)
    if result.returncode or not result.stdout.strip():
        raise ProjectError("Could not identify this repository")
    return _parse_git_path(path, result.stdout)


_DEFAULT_GIT = _git
_DEFAULT_GIT_PATH = _git_path
_DEFAULT_VALIDATE_WORKSPACE = workspace.validate_workspace_path
_DEFAULT_WORKSPACE_GIT = workspace._git


def _inspect_clone(raw: Any) -> dict[str, str]:
    path = _local_path(raw)
    if (_git is _DEFAULT_GIT and _git_path is _DEFAULT_GIT_PATH
            and workspace.validate_workspace_path is _DEFAULT_VALIDATE_WORKSPACE
            and workspace._git is _DEFAULT_WORKSPACE_GIT):
        try:
            resolved, extras = workspace.validate_and_rev_parse(
                str(path), "--show-toplevel", "--git-dir", "--git-common-dir",
            )
        except workspace.WorkspaceError as exc:
            raise ProjectError(str(exc)) from None
        except (OSError, subprocess.SubprocessError):
            raise ProjectError("Could not inspect this repository with git") from None
        if len(extras) == 3 and all(line.strip() for line in extras):
            top = _parse_git_path(resolved, extras[0])
            git_dir = _parse_git_path(resolved, extras[1])
            common = _parse_git_path(resolved, extras[2])
        else:
            top = _git_path(path, "--show-toplevel")
            git_dir = _git_path(path, "--git-dir")
            common = _git_path(path, "--git-common-dir")
    else:
        try:
            workspace.validate_workspace_path(str(path))
        except workspace.WorkspaceError as exc:
            raise ProjectError(str(exc)) from None
        except (OSError, subprocess.SubprocessError):
            raise ProjectError("Could not inspect this repository with git") from None
        top = _git_path(path, "--show-toplevel")
        git_dir = _git_path(path, "--git-dir")
        common = _git_path(path, "--git-common-dir")
    if _path_key(git_dir) != _path_key(common):
        raise ProjectError("Register the main checkout, not a linked worktree")
    return {"path": str(top), "common_dir": str(common), "repo_id": repo_id(common)}


def _remote_name(value: Any) -> str:
    name = _text(value, "Remote", limit=200)
    if not _REMOTE_NAME.fullmatch(name) or ".." in name or name.endswith("/"):
        raise ProjectError("Remote must be a valid git remote name")
    return name


def _ref(value: Any) -> str:
    ref = _text(value, "Base ref")
    if (ref.startswith(("-", "/", ".")) or ref.endswith(("/", ".")) or ".." in ref
            or "@{" in ref or "//" in ref or any(c.isspace() or c in "~^:?*[\\" for c in ref)
            or any(p.startswith(".") or p.endswith(".lock") for p in ref.split("/"))):
        raise ProjectError("Base ref must be a valid git ref")
    return ref


def _worktree_root(raw: Any) -> str:
    # resolve 뒤에는 입력 경로의 junction/symlink 흔적이 사라지므로 먼저 검사한다.
    if not isinstance(raw, (str, os.PathLike)):
        raise ProjectError("Worktree root must be an absolute local path")
    text = _text(os.fspath(raw), "Worktree root", limit=32767)
    _reject_network(text)
    path = Path(text).expanduser()
    _reject_network(str(path))
    if not path.is_absolute():
        raise ProjectError("Worktree root must be absolute")
    for ancestor in (*reversed(path.parents), path):
        if ancestor.is_symlink() or getattr(ancestor, "is_junction", lambda: False)():
            raise ProjectError("Worktree root and its parents must not be links")
    return str(_local_path(path, absolute=True))


def _settings(row: dict[str, Any]) -> None:
    row["name"] = _text(row.get("name"), "Project name", limit=200)
    row["remote"] = _remote_name(row.get("remote", "origin"))
    base = row.setdefault("default_branch", None)
    if base is not None:
        row["default_branch"] = _ref(base)
    for key, choices, default in (("fetch", {"before_create", "never"}, "before_create"),
                                  ("setup_on", {"writable", "always", "never"}, "writable"),
                                  ("pull_requests", {"all", "linked"}, "all")):
        value = row.setdefault(key, default)
        if not isinstance(value, str) or value not in choices:
            raise ProjectError(f"{key} must be one of: {', '.join(sorted(choices))}")
    for key in ("hidden", "github_status"):
        if type(row.setdefault(key, False)) is not bool:
            raise ProjectError(f"{key} must be a boolean")
    setup = row.setdefault("setup", [])
    if not isinstance(setup, list) or len(setup) > 5:
        raise ProjectError("setup must be a list of at most five commands")
    for command in setup:
        if not isinstance(command, dict) or set(command) - {"argv", "timeout_s"}:
            raise ProjectError("Each setup command must contain argv and an optional timeout_s")
        argv = command.get("argv")
        if not isinstance(argv, list) or not argv:
            raise ProjectError("Setup argv must be a nonempty list of strings")
        if any(not isinstance(a, str) or not a or "\0" in a for a in argv):
            raise ProjectError("Setup argv must contain nonempty strings without NUL characters")
        timeout = command.setdefault("timeout_s", 600)
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ProjectError("Setup timeout_s must be an integer from 1 to 1800")
    limits = row.setdefault("limits", {})
    if not isinstance(limits, dict):
        raise ProjectError("limits must be an object")
    for key, default in (("max_worktrees", 20), ("min_free_gb", 10)):
        value = limits.setdefault(key, default)
        if type(value) not in (int, float) or not 0 <= value < float("inf"):
            raise ProjectError(f"limits.{key} must be a nonnegative number")
        if key == "max_worktrees" and (type(value) is not int or value < 1):
            raise ProjectError("limits.max_worktrees must be a positive integer")
    autonomy = row.setdefault("autonomy", {})
    if not isinstance(autonomy, dict):
        raise ProjectError("autonomy must be an object")
    stage = autonomy.setdefault("stage", "N1")
    if not isinstance(stage, str) or stage not in {"N0", "N1", "N2", "N3", "N4"}:
        raise ProjectError("autonomy.stage must be N0, N1, N2, N3 or N4")
    if type(autonomy.setdefault("paused", False)) is not bool:
        raise ProjectError("autonomy.paused must be a boolean")
    include = row.setdefault("worktree_include", {})
    if not isinstance(include, dict):
        raise ProjectError("worktree_include must be an object")
    if type(include.setdefault("enabled", False)) is not bool:
        raise ProjectError("worktree_include.enabled must be a boolean")
    patterns = include.setdefault("patterns", [])
    if not isinstance(patterns, list) or any(not isinstance(p, str) or not p or "\0" in p for p in patterns):
        raise ProjectError("worktree_include.patterns must be a list of nonempty strings")
    root = row.setdefault("worktree_root", None)
    if root is not None:
        row["worktree_root"] = _worktree_root(root)
    brief = row.setdefault("brief", "")
    if (not isinstance(brief, str) or len(brief) > BRIEF_MAX
            or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in brief)):
        raise ProjectError(f"brief must be text of at most {BRIEF_MAX} characters")
    row["brief"] = brief.strip()


def _registry_path() -> Path:
    return storage.root() / "config" / "projects.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(atomic_io.read_text(path))
    except FileNotFoundError:
        return {"schema": 1, "projects": []}
    except (OSError, UnicodeError, ValueError):
        raise ProjectError("Project registry is unreadable; repair config/projects.json before changing it") from None
    if (not isinstance(doc, dict) or type(doc.get("schema")) is not int or doc["schema"] != 1
            or not isinstance(doc.get("projects"), list)):
        raise ProjectError("Project registry must use schema 1 with a projects list")
    keys = set()
    for row in doc["projects"]:
        if not isinstance(row, dict):
            raise ProjectError("Project registry contains an invalid project")
        key = _text(row.get("project_key"), "Project key", limit=32767)
        if key in keys or normalize_remote(key) != key:
            raise ProjectError("Project registry contains a duplicate or noncanonical project key")
        keys.add(key)
        if "managed" in row:
            managed = row["managed"]
            if (not isinstance(managed, dict) or managed.get("name_source") not in ("default", "prompt", "manual")
                    or type(managed.get("assignment_pending")) is not bool or "requested_org_id" not in managed
                    or managed["assignment_pending"] and not managed["requested_org_id"]):
                raise ProjectError("Invalid managed project settings")
        _settings(row)
        clones = row.get("clones")
        if not isinstance(clones, list) or not clones:
            raise ProjectError("Each project must contain at least one clone")
        ids = set()
        for clone in clones:
            if not isinstance(clone, dict):
                raise ProjectError("Project registry contains an invalid clone")
            clone["path"] = str(_local_path(clone.get("path"), absolute=True))
            common = clone.get("common_dir")
            if common is not None:
                common = clone["common_dir"] = str(_local_path(common, absolute=True))
            here = repo_id(Path(clone["path"]) / ".git") if common is None else _id_of(os.path.normcase(common))      # 방금 푼 자리다 - `repo_id` 는 디스크에서 다시 푼다
            rid = clone.setdefault("repo_id", here)
            if not isinstance(rid, str) or not _HEX_ID.fullmatch(rid) or rid in ids:
                raise ProjectError("Project registry contains an invalid or duplicate clone id")
            if common is not None and rid != here:
                raise ProjectError("Project registry contains an inconsistent clone id")
            ids.add(rid)
    return doc


def _view(row: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(row)
    result["project_id"] = project_id(result["project_key"])
    return result


def _merge(target: dict[str, Any], changes: dict[str, Any]) -> None:
    # 클론 추가도 설정 갱신과 같은 조각 병합이다. 생략한 중첩 칸을 기본값으로 되돌리지 않는다.
    if "managed" in target and "name" in changes:
        target["managed"]["name_source"] = "manual"
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def _find(doc: dict[str, Any], ref: str) -> dict[str, Any]:
    ref = _text(ref, "Project reference", limit=200)
    by_id = [p for p in doc["projects"] if project_id(p["project_key"]) == ref]
    matches = by_id or [p for p in doc["projects"] if p["name"] == ref]
    if not matches:
        raise ProjectError("Project not found; use nabla projects list")
    if len(matches) != 1:
        raise ProjectError("Project name is ambiguous; use its project_id")
    return matches[0]


def list_projects(*, include_hidden: bool = False) -> list[dict[str, Any]]:
    path = _registry_path()
    # 같은 요청 범위 안에서 파일 stat 이 그대로이면 `projects.json` 과 클론 경로 검증을 한 번만 돌린다(D927)
    doc = read_scope.once(("projects.read", str(path), _stamp(path)), lambda: _read(path))
    return [_view(p) for p in doc["projects"] if include_hidden or not p["hidden"]]


def project_keys() -> frozenset[str]:
    """모든 `project_key`(숨긴 프로젝트 포함). 파일이 그대로면 앞의 답이다 - `_read` 는 모든 클론의 폴더를 디스크에서 확인하므로, 조직의 문처럼 요청마다 몇 번씩 묻는 곳이
    그 길로 물으면 프로젝트 수만큼 느려진다. 폴더를 쓰는 곳은 이것이 아니라 `list_projects` · `get_project` 를 부른다."""
    global _keys_seen
    path = _registry_path()
    stamp = _stamp(path)
    seen = _keys_seen
    if stamp is not None and seen is not None and seen[:2] == (path, stamp):
        return seen[2]
    keys = frozenset(row["project_key"] for row in _read(path)["projects"])
    _keys_seen = (path, stamp, keys)
    return keys


def _stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None                          # 없거나 볼 수 없는 파일은 `_read` 가 답한다
    return info.st_mtime_ns, info.st_size, info.st_ino


def shown_projects() -> list[dict[str, Any]]:
    """`list_projects(include_hidden=True)` - 화면이 3초마다 되풀이하는 읽기(세션 상태 · 주인의 Task 보드)의 길이다(D827). 등록부가 그대로면 지난번 목록이고, 클론의 폴더가
    디스크에서 옮겨졌는지는 30초마다 다시 본다. 나눠 쓰는 목록이라 고치지 않는다. 폴더를 쓰거나 사람의 문을 가르는 곳은 `list_projects` 를 부른다."""
    global _shown
    path = _registry_path()
    stamp, now, seen = _stamp(path), time.monotonic(), _shown
    if stamp is not None and seen is not None and seen[:2] == (path, stamp) and now - seen[2] < _SHOWN_RECHECK_SECONDS:
        return seen[3]
    rows = list_projects(include_hidden=True)
    _shown = (path, stamp, now, rows)
    return rows


def get_project(ref: str) -> dict[str, Any]:
    return _view(_find(_read(_registry_path()), ref))


def key_for_path(path: str | Path) -> str | None:
    """그 폴더가 든 프로젝트의 `project_key`(없으면 None) — 그 폴더의 저장소가 등록된 클론의 것이다(같은 common dir, 하위 폴더 · linked worktree 포함). 숨긴 프로젝트도 찾는다.
    등록부는 바꾸지 않는다. 저장소 신원으로만 잰다 — 경로로 재면 등록된 클론 안에 든 다른 저장소(중첩 클론 · 다른 저장소의 worktree)가 바깥 프로젝트로 묶여 공유 기억이 다른 조직으로 샌다.
    저장소가 아닌 폴더는 프로젝트 없음(None)이다. 그러나 그 폴더나 그 위에 `.git` 이 있는데 git 이 신원을 답하지 못하면 "프로젝트 없음" 이 아니라 조회의 실패다(`ProjectError`, D599) —
    부르는 쪽(기억의 자리 판정 `policy.project_for`)이 그 세션을 Personal 로 읽지 않게 올린다."""
    raw = os.fspath(path)
    if "\0" in raw or safepath.network_path(raw):
        raise ProjectError("Network (UNC) and WSL paths are not supported; choose a local folder")
    doc = _read(_registry_path())
    if not doc["projects"]:
        return None
    candidate = Path(raw)
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(candidate):
            raise ProjectError("Network (UNC) and WSL paths are not supported; choose a local folder")
    try:
        repo = repo_id(_git_path(candidate, "--git-common-dir"))
    except (ProjectError, OSError, subprocess.SubprocessError):
        if _inside_git_tree(candidate):
            raise ProjectError("Could not look up the project of this folder with git") from None
        return None
    for project in doc["projects"]:
        if any(clone.get("repo_id") == repo for clone in project.get("clones") or []):
            return project["project_key"]
    return None


def _inside_git_tree(path: Path) -> bool:
    """그 폴더나 그 위 어딘가에 `.git` 이 있는가 — 있으면 git 의 실패는 "저장소가 아님" 이 아니라 조회의 실패다(D599). 잴 수 없으면 있는 쪽으로 본다(닫는 쪽)."""
    raw = os.fspath(path)
    if "\0" in raw or safepath.network_path(raw):
        return True
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(path):
            return True
    try:
        current = path.resolve()
        return any((folder / ".git").exists() for folder in (current, *current.parents))
    except (OSError, RuntimeError, ValueError):
        return True


def takes_worktree(folder: str) -> bool | None:
    """새 worktree 를 세울 수 있는 폴더인가. 저장소인데 지금 읽지 못하면 None 이다 - "아니다" 로 읽으면 worktree 에서 할 일이 사람의 폴더에서 돈다."""
    try:
        workspace.validate_workspace_path(folder)
    except workspace.NotARepository:
        return None if _inside_git_tree(Path(folder)) else False
    except workspace.WorkspaceError:
        return False
    except (OSError, subprocess.SubprocessError):
        return None
    return True


def _check_root(row: dict[str, Any], doc: dict[str, Any]) -> None:
    if row["worktree_root"] is None:
        return
    root = Path(row["worktree_root"])
    if root == Path(root.anchor) or _path_key(root) == _path_key(Path.home()):
        raise ProjectError("Worktree root cannot be a filesystem root or home folder")
    for ancestor in (*reversed(root.parents), root):
        if ancestor.is_symlink() or getattr(ancestor, "is_junction", lambda: False)():
            raise ProjectError("Worktree root and its parents must not be links")
    forbidden = [storage.root(), *(c["path"] for p in doc["projects"] for c in p["clones"]),
                 *(c["path"] for c in row["clones"])]
    for raw in forbidden:
        parent = _local_path(raw)
        if safepath.inside(parent, root):
            raise ProjectError("Worktree root must be outside Nabla data and registered clones")


def add_project(path: str | Path, *, name: str | None = None, default_branch: str | None = None,
                worktree_root: str | Path | None = None, setup: list[dict[str, Any]] | None = None,
                remote: str = "origin", **settings: Any) -> dict[str, Any]:
    """메인 체크아웃을 더한다. 같은 원격은 한 프로젝트로 모으고 기존 설정은 보존한다."""
    if set(settings) - _SETTINGS:
        raise ProjectError("Unknown project setting")
    remote = _remote_name(remote)
    clone = _inspect_clone(path)
    top = Path(clone["path"])
    remotes = _git(top, "remote")
    if remotes.returncode:
        raise ProjectError("Could not read repository remotes")
    if remotes.stdout.split():
        url = _git(top, "config", "--get", f"remote.{remote}.url")
        if url.returncode or not url.stdout.strip():
            raise ProjectError("Selected remote is not configured; choose an existing remote")
        raw_url = url.stdout.strip()
        # git 은 URL/SCP 가 아닌 원격 문자열을 체크아웃 상대 경로로 해석한다.
        is_scp = re.match(r"^(?:[^/@:\\]+@)?[^/:\\]+:", raw_url)
        if "://" not in raw_url and not is_scp and not Path(raw_url).is_absolute():
            raw_url = str(top / raw_url)
        key = normalize_remote(raw_url)
    else:
        key = _path_key(top)
    patch = copy.deepcopy(settings)
    for field, value in (("name", name), ("default_branch", default_branch),
                         ("worktree_root", worktree_root), ("setup", setup)):
        if value is not None:
            patch[field] = value
    registry = _registry_path()
    with filelock.exclusive(registry.with_suffix(".lock")):
        doc = _read(registry)
        existing = next((p for p in doc["projects"] if p["project_key"] == key), None)
        for project in doc["projects"]:
            if project["project_key"] != key and any(c["repo_id"] == clone["repo_id"] for c in project["clones"]):
                raise ProjectError("This clone is already registered with a different project key")
        if existing is None:
            row = {"project_key": key, "name": name or top.name, "remote": remote, "clones": [clone]}
            _merge(row, patch)
            _settings(row)
            doc["projects"].append(row)
        else:
            row = existing
            _merge(row, patch)
            _settings(row)
            if not any(c["repo_id"] == clone["repo_id"] for c in row["clones"]):
                row["clones"].append(clone)
        for project in doc["projects"]:
            _check_root(project, doc)
        atomic_io.write_json(registry, doc)
        return _view(row)


def register_managed(path: Path, org_id: str | None) -> dict[str, Any]:
    """방금 만든 독립 저장소만 등록한다. 일반 추가처럼 다른 원격이나 클론에 합치지 않는다."""
    clone = _inspect_clone(path)
    key = _path_key(path)
    if Path(clone["path"]) != path or Path(clone["common_dir"]) != path / ".git":
        raise ProjectError("Managed project must have its own repository")
    registry = _registry_path()
    with filelock.exclusive(registry.with_suffix(".lock")):
        doc = _read(registry)
        if any(p["project_key"] == key or any(c["repo_id"] == clone["repo_id"] for c in p["clones"])
               for p in doc["projects"]):
            raise ProjectError("Managed project already registered")
        row = {"project_key": key, "name": "Untitled project", "default_branch": "main", "clones": [clone],
               "fetch": "never", "github_status": False,
               "managed": {"name_source": "default", "requested_org_id": org_id, "assignment_pending": org_id is not None}}
        _settings(row)
        doc["projects"].append(row)
        for project in doc["projects"]:
            _check_root(project, doc)
        atomic_io.write_json(registry, doc)
        return _view(row)


def confirm_assignment(ref: str) -> dict[str, Any]:
    registry = _registry_path()
    with filelock.exclusive(registry.with_suffix(".lock")):
        doc = _read(registry)
        row = _find(doc, ref)
        row["managed"]["assignment_pending"] = False
        atomic_io.write_json(registry, doc)
        return _view(row)


def suggest_name(ref: str, prompt: Any) -> dict[str, Any]:
    """첫 제안만 채택한다. 수동 변경(기본 제목으로 되돌리기 포함)과 같은 잠금에서 판정한다."""
    if not isinstance(prompt, str) or len(prompt) > 100_000:
        raise ProjectError("first_prompt must be text of at most 100000 characters")
    title = " ".join("".join(c if c.isprintable() else " " for c in prompt).split())[:48].rstrip()
    if not title:
        raise ProjectError("first_prompt must contain text")
    registry = _registry_path()
    with filelock.exclusive(registry.with_suffix(".lock")):
        doc = _read(registry)
        row = _find(doc, ref)
        if row.get("managed", {}).get("name_source") == "default":
            row["name"] = title
            row["managed"]["name_source"] = "prompt"
            atomic_io.write_json(registry, doc)
        return _view(row)


def update_project(ref: str, changes: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(changes, dict) or set(changes) - _SETTINGS:
        raise ProjectError("Changes must contain editable project settings only")
    registry = _registry_path()
    with filelock.exclusive(registry.with_suffix(".lock")):
        doc = _read(registry)
        row = _find(doc, ref)
        _merge(row, changes)
        _settings(row)
        _check_root(row, doc)
        atomic_io.write_json(registry, doc)
        return _view(row)


def _resolve_base_details(
    project: dict[str, Any],
    *,
    base: str | None = None,
    clone: str | Path | dict[str, Any] | None = None,
    inspected: dict[str, str] | None = None,
) -> tuple[str, str, list[str] | None]:
    """요청 → 설정 → remote HEAD → 원격 없는 현재 브랜치 순서로 `(ref, commit_sha, remotes_or_None)` 를 돌려준다."""
    if (not isinstance(project, dict) or not isinstance(project.get("clones"), list) or not project["clones"]
            or any(not isinstance(c, dict) for c in project["clones"])):
        raise ProjectError("Project must contain a registered clone")
    clones = project["clones"]
    if clone is None:
        selected = clones[0]
    else:
        if not isinstance(clone, (str, os.PathLike, dict)):
            raise ProjectError("Clone must be a registered repo_id or path")
        selector = clone.get("repo_id") or clone.get("path") if isinstance(clone, dict) else os.fspath(clone)
        selected = next((c for c in clones if selector in (c.get("repo_id"), c.get("path"))), None)
        if selected is None:
            raise ProjectError("Clone is not registered in this project")
    if inspected is None:
        inspected = _inspect_clone(selected.get("path"))
    if selected.get("repo_id") and inspected["repo_id"] != selected["repo_id"]:
        raise ProjectError("Registered clone identity has changed; register the correct checkout")
    path = Path(inspected["path"])

    def checked(value: Any, remote_names: list[str] | None = None) -> tuple[str, str, list[str] | None]:
        ref = _ref(value)
        result = _git(path, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        if result.returncode:
            raise ProjectError("Base ref must name an existing commit")
        return ref, result.stdout.strip(), remote_names

    if base is not None:
        return checked(base)
    if project.get("default_branch") is not None:
        return checked(project["default_branch"])
    remotes = _git(path, "remote")
    if remotes.returncode:
        raise ProjectError("Could not read repository remotes")
    remote_names = [line for line in remotes.stdout.splitlines() if line]
    if not remote_names:
        current = _git(path, "symbolic-ref", "--quiet", "--short", "HEAD")
        if current.returncode == 0 and current.stdout.strip():
            return checked(current.stdout.strip(), remote_names)
    else:
        remote = _remote_name(project.get("remote", "origin"))
        head = _git(path, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD")
        ref = head.stdout.strip()
        if head.returncode == 0 and ref.startswith(f"refs/remotes/{remote}/") and not ref.endswith("/HEAD"):
            return checked(ref, remote_names)
    raise ProjectError("Set this project's default branch")


def resolve_base(project: dict[str, Any], *, base: str | None = None,
                 clone: str | Path | dict[str, Any] | None = None) -> str:
    """요청 → 설정 → remote HEAD → 원격 없는 현재 브랜치 순서로 기존 ref 를 고른다."""
    ref, _, _ = _resolve_base_details(project, base=base, clone=clone)
    return ref
