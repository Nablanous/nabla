"""프로젝트를 가져오는 앱별 작업 관리자. 등록 정본과 설정 병합은 WP05가 맡는다."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from backend import filelock, projects, safepath, storage, workspace
from backend.executor.adapters import cli_common


class ProjectAddError(ValueError):
    """가져오기 요청을 안전하게 처리할 수 없다."""


#: git 이 없는 PC 의 거절 한 줄 - 네 길이 모두 git 저장소를 짓거나 읽는다
GIT_NEEDED = "Git isn't installed. Install Git, then try again."
#: 새 프로젝트와 클론을 받을 기본 자리(홈 아래). 사람이 다른 곳을 고르면 화면이 그곳을 기억한다
DEFAULT_FOLDER = "nabla-projects"


_FIELDS = {"source", "path", "url", "repository", "visibility", "name", "default_branch",
           "github_status", "settings", "initialize", "create_github"}
_TERMINAL = {"completed", "failed", "cancelled"}
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z")
_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\Z")


def _text(value: Any, label: str, limit: int = 1024) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ProjectAddError(f"{label} must be a nonempty string without control characters")
    return value.strip()


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _chain(path: Path) -> dict[Path, tuple[int, int]]:
    """resolve 전에 reparse 지점을 거절하고 기존 조상의 신원을 기억한다."""
    result = {}
    for ancestor in (*reversed(path.parents), path):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            continue
        if (_linked(info) or ancestor.is_symlink()
                or getattr(ancestor, "is_junction", lambda: False)()):
            raise ProjectAddError("Folder and its parents must not be symlinks or junctions")
        if not stat.S_ISDIR(info.st_mode):
            raise ProjectAddError("Folder and its parents must be directories")
        result[ancestor] = _identity(info)
    return result


def _local_path(raw: Any, *, destination: bool = True) -> Path:
    text = _text(raw, "Path", 32767)
    # UNC 검사는 lstat/resolve보다 먼저다. 주소를 푸는 것만으로 SMB 인증이 나갈 수 있다.
    if (text[:2] in ("\\\\", "//", "\\/", "/\\")
            or re.match(r"^/mnt/[A-Za-z](?:/|$)", text)
            or text.lower().startswith("wsl:")):
        raise ProjectAddError("Network (UNC) and WSL paths are not supported; choose a local folder")
    path = Path(text)
    if not path.is_absolute() or ".." in path.parts:
        raise ProjectAddError("Path must be an absolute local path without parent traversal")
    if os.name == "nt" and any(
        ":" in part or part.endswith((" ", ".")) or safepath.reserved_device_name(part)
        or any(c in part for c in '<>"|?*') for part in path.parts[1:]
    ):
        raise ProjectAddError("Path contains an unsupported Windows folder name")
    try:
        _chain(path)
        resolved = safepath._resolved(path)
        _chain(resolved)
        if (resolved == Path(resolved.anchor) or resolved == safepath._resolved(Path.home())
                or destination and safepath.inside(storage.root(), resolved)):
            raise ProjectAddError("Project folder cannot be a filesystem root, home folder, or Nabla data folder")
        return resolved
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, ProjectAddError):
            raise
        raise ProjectAddError("Could not inspect this local folder safely") from None


def _remote(raw: Any) -> tuple[str, bool]:
    """자격을 가진 주소를 거절한다. 원래 문자열은 공개 작업 자료에 보관하지 않는다."""
    text = _text(raw, "Repository URL", 8192)
    if text.startswith("-") or "?" in text or "#" in text:
        raise ProjectAddError("Repository URL must not contain options, credentials, queries, or fragments")
    try:
        if Path(text).is_absolute() or re.match(r"^[A-Za-z]:[/\\]", text) or text.startswith("\\"):
            return str(_local_path(text, destination=False)), True
        if any(c.isspace() for c in text):
            raise ProjectAddError("Repository URL must not contain whitespace")
        if "\\" in text:
            raise ProjectAddError("Repository URL is invalid")
        if text.lower().startswith("file:"):
            parsed = urlsplit(text)
            if (parsed.netloc not in ("", "localhost") or parsed.query or parsed.fragment
                    or parsed.username is not None):
                raise ProjectAddError("Only local file repository URLs are supported")
            local = unquote(parsed.path)
            if os.name == "nt" and re.match(r"^/[A-Za-z]:/", local):
                local = local[1:]
            return str(_local_path(local, destination=False)), True
        if "://" in text:
            parsed = urlsplit(text)
            if parsed.scheme not in {"https", "http", "ssh", "git", "git+ssh"}:
                raise ProjectAddError("Unsupported repository URL transport")
            if (parsed.password is not None or parsed.username is not None
                    and (parsed.scheme not in {"ssh", "git+ssh"} or unquote(parsed.username) != "git")):
                raise ProjectAddError("Repository URL must not contain credentials; SSH may use the git user")
            host = parsed.hostname
            parsed.port  # 파서의 잘못된 포트도 원문 없는 오류로 접는다.
            remote_path = unquote(parsed.path)
        else:
            scp = re.fullmatch(r"git@([A-Za-z0-9.-]+):(.+)", text)
            if scp is None:
                raise ProjectAddError("Repository URL must use HTTPS, SSH, git, or an absolute local path")
            host, remote_path = scp.group(1), unquote(scp.group(2))
        if (not host or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host)
                or any(c in remote_path for c in "?#@:\\")
                or remote_path.lstrip("/").startswith("-")
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in remote_path)):
            raise ProjectAddError("Repository URL must contain a valid host and repository path")
        projects.normalize_remote(text)
        return text, False
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, ProjectAddError):
            raise
        raise ProjectAddError("Repository URL is invalid") from None


def _command_env() -> dict[str, str]:
    env = cli_common.clean_env()
    # 실행기의 작업 폴더/설정 주입은 새 레포까지 따라가면 안 된다. 사용자 설정 파일도 읽지 않는다.
    for key in list(env):
        if key.upper().startswith("GIT_"):
            env.pop(key)
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GIT_SSH_COMMAND="ssh -oBatchMode=yes -oStrictHostKeyChecking=yes", GIT_SSH_VARIANT="ssh",
               GCM_INTERACTIVE="never", GH_PROMPT_DISABLED="1")
    return env


async def _run_command(args: list[str], *, cwd: Path, timeout: float = 30,
                       on_stderr_line=None):
    """시험에서 바꾸는 유일한 외부 명령 문. 취소/시간 초과는 공통 실행기가 자손까지 회수한다."""
    return await cli_common.run_cli(args, cwd=cwd, env=_command_env(), timeout=timeout,
                                    on_stderr_line=on_stderr_line, process_group=True)


def _git_args(*args: str) -> list[str]:
    return ["git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "submodule.recurse=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args]


def default_location() -> str | None:
    """받을 자리를 아직 고르지 않은 사람의 기본값. 쓸 수 없는 홈(네트워크 드라이브 · 링크)이면 None 이다 - 그때는 사람이 고른다."""
    try:
        return str(_local_path(str(Path.home() / DEFAULT_FOLDER)))
    except (ProjectAddError, OSError, RuntimeError):
        return None


async def github_status() -> dict[str, Any]:
    if await asyncio.to_thread(shutil.which, "gh") is None:
        return {"available": False, "reason": "GitHub CLI is not installed or is unavailable"}
    try:
        result = await _run_command(["gh", "auth", "status"], cwd=Path.home(), timeout=15)
        if result.returncode == 0 and not getattr(result, "timed_out", False):
            return {"available": True, "reason": None}
        return {"available": False, "reason": "GitHub CLI is not authenticated or is unavailable"}
    except (OSError, RuntimeError, ValueError):
        return {"available": False, "reason": "GitHub CLI is not installed or is unavailable"}


async def github_repositories(query: str = "", owner: str | None = None) -> dict[str, Any]:
    if not isinstance(query, str) or len(query) > 200 or any(ord(c) < 32 for c in query):
        raise ProjectAddError("Repository query must be text without control characters")
    if owner is not None and (not isinstance(owner, str) or not _OWNER.fullmatch(owner)):
        raise ProjectAddError("GitHub owner is invalid")
    status = await github_status()
    if not status["available"]:
        return {**status, "repositories": []}
    args = ["gh", "repo", "list", *([owner] if owner else []), "--limit", "100", "--json",
            "nameWithOwner,description,isPrivate"]
    try:
        result = await _run_command(args, cwd=Path.home(), timeout=30)
        if result.returncode or getattr(result, "timed_out", False):
            raise ValueError
        rows = json.loads(result.stdout)
        if not isinstance(rows, list):
            raise ValueError
        repositories = []
        for row in rows[:100]:
            if not isinstance(row, dict):
                continue
            name = row.get("nameWithOwner")
            description = row.get("description") or ""
            if (not isinstance(name, str) or not _REPOSITORY.fullmatch(name)
                    or not isinstance(description, str) or type(row.get("isPrivate")) is not bool):
                continue
            if query.casefold() in f"{name} {description}".casefold():
                repositories.append({"repository": name, "description": description[:2000],
                                     "private": row["isPrivate"]})
        return {"available": True, "reason": None, "repositories": repositories}
    except (OSError, RuntimeError, ValueError):
        return {"available": False, "reason": "Could not list GitHub repositories", "repositories": []}


@dataclass
class _Plan:
    source: str
    path: Path
    settings: dict[str, Any]
    remote: str | None = None
    local_remote: bool = False
    initialize: bool = False
    create_github: bool = False
    repository: str | None = None
    visibility: str = "private"
    ancestors: dict[Path, tuple[int, int]] = field(default_factory=dict)
    created: tuple[int, int] | None = None
    created_parents: list[tuple[Path, tuple[int, int]]] = field(default_factory=list)
    github_available: bool = False


def _validate(payload: dict) -> _Plan:
    if not isinstance(payload, dict):
        raise ProjectAddError("Project request must be an object")
    if set(payload) - _FIELDS:
        raise ProjectAddError("Unknown project request field")
    for key in ("initialize", "github_status", "create_github"):
        if key in payload and type(payload[key]) is not bool:
            raise ProjectAddError(f"{key} must be a boolean")
    source = payload.get("source")
    if not isinstance(source, str) or source not in {"local", "github", "url", "new"}:
        raise ProjectAddError("Source must be local, github, url, or new")
    create_github = payload.get("create_github", False)
    if create_github and source != "new":
        raise ProjectAddError("GitHub repository creation is only supported for new repositories")
    visibility = payload.get("visibility", "private")
    if not isinstance(visibility, str) or visibility not in {"private", "public"}:
        raise ProjectAddError("GitHub visibility must be private or public")
    if "visibility" in payload and not create_github:
        raise ProjectAddError("Visibility is only supported when creating a GitHub repository")
    settings = payload.get("settings", {})
    if not isinstance(settings, dict) or set(settings) - projects._SETTINGS:
        raise ProjectAddError("Settings must contain editable project settings only")
    settings = copy.deepcopy(settings)
    for key in ("name", "default_branch", "github_status"):
        if key in payload:
            settings[key] = payload[key]
    try:
        validated = copy.deepcopy(settings)
        validated.setdefault("name", "Project")
        projects._settings(validated)
        for key in {"name", "remote", "default_branch", "worktree_root"} & settings.keys():
            settings[key] = validated[key]
    except (projects.ProjectError, TypeError):
        raise ProjectAddError("Project settings are invalid") from None
    remote, local_remote, repository = None, False, None
    if source == "github" or create_github:
        repository = payload.get("repository")
        if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
                or repository.split("/")[1] in {".", ".."}):
            raise ProjectAddError("GitHub repository must be owner/name")
        if source == "github":
            remote = f"https://github.com/{repository}.git"
    elif source == "url":
        remote, local_remote = _remote(payload.get("url"))
    if ("url" in payload and source != "url") or ("repository" in payload and source != "github" and not create_github):
        raise ProjectAddError("Repository source fields do not match the selected source")
    path = _local_path(payload.get("path"), destination=source != "local")
    plan = _Plan(source, path, settings, remote, local_remote, bool(payload.get("initialize")),
                 create_github=create_github, repository=repository, visibility=visibility)
    plan.ancestors = _chain(path)
    exists = path in plan.ancestors
    if source == "local":
        if not exists:
            raise ProjectAddError("Local project folder does not exist")
        has_git = _git_directory(path)
        if not has_git and not plan.initialize:
            raise ProjectAddError("Folder is not a Git repository; confirm initialization before adding it")
        plan.initialize = not has_git
        if plan.initialize:
            _local_path(str(path))
    else:
        if exists and any(path.iterdir()):
            raise ProjectAddError("Destination must be a new or empty directory")
        if payload.get("initialize") and source != "new":
            raise ProjectAddError("initialize is only supported for a local folder")
        plan.initialize = source == "new"
    if settings.get("worktree_root") is not None:
        try:
            row = {"worktree_root": settings["worktree_root"], "clones": [{"path": str(path)}]}
            doc = {"projects": projects.list_projects(include_hidden=True)}
            projects._check_root(row, doc)
        except projects.ProjectError:
            raise ProjectAddError("Worktree root must be outside Nabla data and registered clones") from None
    return plan


def _verify(plan: _Plan) -> None:
    current = _chain(plan.path)
    if any(current.get(path) != identity for path, identity in plan.ancestors.items()):
        raise ProjectAddError("Project folder or an ancestor changed while the job was running")
    _git_directory(plan.path)


def _git_directory(path: Path) -> bool:
    git = path / ".git"
    try:
        info = git.lstat()
    except FileNotFoundError:
        return False
    if (_linked(info) or git.is_symlink() or getattr(git, "is_junction", lambda: False)()
            or not stat.S_ISDIR(info.st_mode)):
        raise ProjectAddError("Register the main checkout, not a linked worktree or .git file")
    return True


def _managed_path(request_id: str) -> Path:
    """유일한 데이터 폴더 예외. 클라이언트 경로를 받지 않고 resolve 전후에 조상과 정확한 위치를 검사한다."""
    if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise ProjectAddError("request_id must be 32 lowercase hexadecimal characters")
    root = storage.root()
    path = _local_path(str(root / "managed-projects" / request_id), destination=False)
    if path != safepath._resolved(root) / "managed-projects" / request_id or not safepath.inside(root, path):
        raise ProjectAddError("Invalid managed project folder")
    return path


def managed_project(request_id: str, org_id: str | None, assign: Callable[[dict], None] | None) -> dict[str, Any]:
    """같은 키의 생성부터 조직 배정 확인까지 직렬화한다. 등록 뒤 실패하면 폴더와 보정할 배정을 남긴다."""
    path = _managed_path(request_id)
    with filelock.exclusive(storage.root() / "config" / "managed-projects.lock"):
        plan = _Plan("managed", path, {}, ancestors=_chain(path))
        _verify(plan)
        key = os.path.normcase(str(path))
        row = next((p for p in projects.list_projects(include_hidden=True) if p["project_key"] == key), None)
        if row is None:
            if path in plan.ancestors:
                raise ProjectAddError("Managed project folder already exists")
            if workspace.find_git() is None:
                raise ProjectAddError(GIT_NEEDED)
            try:
                _prepare(plan)
                for args in (("init", "--template=", "--initial-branch", "main", "."),
                             ("-c", "user.name=Nabla", "-c", "user.email=nabla@localhost",
                              "commit", "--allow-empty", "--no-gpg-sign", "-m", "Initial commit")):
                    _verify(plan)
                    subprocess.run(["git", *args], cwd=path, env=_command_env(), check=True, timeout=30,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                _verify(plan)
                row = projects.register_managed(path, org_id)
            except Exception:
                _cleanup(plan)
                raise
        elif ("managed" not in row or Path(row["clones"][0]["path"]) != path or not _git_directory(path)):
            raise ProjectAddError("Invalid managed project folder")
        if row["managed"]["requested_org_id"] != org_id:
            raise projects.ProjectError("This request_id belongs to another project scope")
        if row["managed"]["assignment_pending"]:
            if assign is None:
                raise projects.ProjectError("Missing project assignment")
            assign(row)
            row = projects.confirm_assignment(row["project_id"])
        return row


def _prepare(plan: _Plan) -> None:
    _verify(plan)
    if plan.path in plan.ancestors:
        if any(plan.path.iterdir()):
            raise ProjectAddError("Destination must remain an empty directory")
        return
    missing = []
    current = plan.path
    while current not in plan.ancestors:
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        _verify(plan)
        directory.mkdir()  # exist_ok=False: 예약 뒤 남이 만든 폴더를 내 것으로 삼지 않는다.
        info = directory.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ProjectAddError("Destination changed while it was being created")
        identity = _identity(info)
        plan.ancestors[directory] = identity
        if directory == plan.path:
            plan.created = identity
        else:
            plan.created_parents.append((directory, identity))


def _cleanup(plan: _Plan) -> str | None:
    """이 작업이 만든 폴더만 신원을 대조해 지운다. reparse/교체가 있으면 전부 보존한다."""
    if plan.created is None:
        return ("Existing folder preserved; remove any partial repository files manually"
                if plan.path in plan.ancestors else None)
    try:
        _verify(plan)
        entries: list[tuple[Path, os.stat_result]] = []
        directories: dict[Path, tuple[int, int]] = {plan.path: plan.created}

        def collect(directory: Path) -> None:
            for child in directory.iterdir():
                info = child.lstat()
                if _linked(info) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise ProjectAddError("Unverified entry")
                entries.append((child, info))
                if stat.S_ISDIR(info.st_mode):
                    directories[child] = _identity(info)
                    collect(child)

        def verified_entry(child: Path, expected: os.stat_result) -> os.stat_result:
            now = child.lstat()
            if _linked(now) or _identity(now) != _identity(expected):
                raise ProjectAddError("Changed entry")
            # 전체 디렉터리를 다시 훑지 않고 이 항목의 조상만 삭제 직전에 대조한다.
            ancestor = child.parent
            while True:
                info = ancestor.lstat()
                if (_linked(info) or not stat.S_ISDIR(info.st_mode)
                        or _identity(info) != directories.get(ancestor)):
                    raise ProjectAddError("Changed ancestor")
                if ancestor == plan.path:
                    return now
                ancestor = ancestor.parent

        collect(plan.path)
        previous_parent = None
        for child, info in reversed(entries):
            if child.parent != previous_parent:
                # 작업 폴더 바깥의 경계는 디렉터리마다 확인한다.
                _verify(plan)
                previous_parent = child.parent
            verified_entry(child, info)
            if stat.S_ISDIR(info.st_mode):
                child.rmdir()
            else:
                try:
                    child.unlink()
                except PermissionError:
                    # Git 객체는 Windows에서 읽기 전용이다. 소유권을 재검증한 파일만 쓰기 비트를 연다.
                    now = verified_entry(child, info)
                    child.chmod(stat.S_IMODE(now.st_mode) | stat.S_IWRITE)
                    child.unlink()
        _verify(plan)
        plan.path.rmdir()
        for parent, identity in reversed(plan.created_parents):
            if not _linked(parent.lstat()) and _identity(parent.lstat()) == identity:
                try:
                    parent.rmdir()  # 새 사용자 파일이 있으면 남긴다.
                except OSError:
                    break
        return "Job-created folder removed"
    except (OSError, RuntimeError, ValueError):
        return "Folder preserved because safe cleanup could not be verified; remove partial files manually"


class ProjectAddManager:
    """한 앱의 유한한 작업 기록과 목적지 예약. 실제 데이터는 WP05 등록소에만 쓴다."""

    def __init__(self, *, max_jobs: int = 100):
        if type(max_jobs) is not int or max_jobs < 1:
            raise ValueError("max_jobs must be a positive integer")
        self._max_jobs = max_jobs
        self._jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._reserved: dict[str, Path] = {}
        self._writing: set[str] = set()
        self._closed = False

    async def start(self, payload: dict, *, allow_external: bool = False) -> dict:
        if isinstance(payload, dict) and payload.get("create_github") is True and allow_external is not True:
            raise ProjectAddError("GitHub repository creation requires an approved browser session")
        try:
            plan = await asyncio.to_thread(_validate, payload)
        except (OSError, RuntimeError):
            raise ProjectAddError("Could not inspect this local folder safely") from None
        if self._closed:
            raise ProjectAddError("Project add manager is closed")
        if await asyncio.to_thread(workspace.find_git) is None:
            raise ProjectAddError(GIT_NEEDED)
        if plan.source == "local" and plan.initialize:
            # bare 저장소는 .git 폴더가 없어도 Git 저장소다. 확인된 초기화 요청도 기존 저장소를 다시 쓰면 안 된다.
            try:
                probe = await _run_command(_git_args("rev-parse", "--is-bare-repository"), cwd=plan.path)
            except (OSError, RuntimeError, ValueError):
                raise ProjectAddError("Could not inspect the existing folder with Git") from None
            if getattr(probe, "timed_out", False):
                raise ProjectAddError("Could not inspect the existing folder with Git")
            if probe.returncode == 0 and probe.stdout.strip() == "true":
                raise ProjectAddError("Register a main checkout, not a bare repository")
            if self._closed:
                raise ProjectAddError("Project add manager is closed")
        if plan.source == "github" or plan.create_github:
            if await asyncio.to_thread(shutil.which, "gh") is None:
                raise ProjectAddError("GitHub CLI is not installed or is unavailable")
            if plan.create_github or plan.settings.get("github_status") is not False:
                available = await github_status()
                if not available["available"]:
                    raise ProjectAddError("GitHub CLI is not authenticated or is unavailable")
                plan.github_available = True
            if self._closed:
                raise ProjectAddError("Project add manager is closed")
        _verify(plan)
        # 두 경로는 이미 정규화했다. 예약 비교 중에는 바뀐 경로를 resolve해 링크를 따라가지 않는다.
        if any(path == plan.path or path in plan.path.parents or plan.path in path.parents
               for path in self._reserved.values()):
            raise ProjectAddError("A project job already reserved this destination")
        if sum(job["status"] not in _TERMINAL for job in self._jobs.values()) >= self._max_jobs:
            raise ProjectAddError("Too many project jobs are running")
        while len(self._jobs) >= self._max_jobs:
            old = next(key for key, job in self._jobs.items() if job["status"] in _TERMINAL)
            del self._jobs[old]
        job_id = uuid4().hex
        self._jobs[job_id] = {"job_id": job_id, "source": plan.source, "path": str(plan.path),
                              "status": "queued", "stage": "queued", "progress": 0,
                              "project": None, "error": None, "cleanup": None, "external_repository": None}
        self._reserved[job_id] = plan.path
        self._tasks[job_id] = asyncio.create_task(self._run(job_id, plan))
        return self.get(job_id)

    def get(self, job_id: str) -> dict:
        return copy.deepcopy(self._jobs[job_id])

    async def wait(self, job_id: str, *, timeout: float) -> dict:
        """기한 안에 끝나면 즉시, 아니면 현재 상태를 준다. 조회가 끊겨도 작업은 계속된다."""
        job = self._jobs[job_id]
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait({task}, timeout=timeout)
        return copy.deepcopy(job)

    def _stage(self, job_id: str, stage: str, progress: int) -> None:
        job = self._jobs[job_id]
        job.update(stage=stage, progress=max(job["progress"], min(100, progress)))

    async def cancel(self, job_id: str) -> dict:
        job = self._jobs[job_id]
        task = self._tasks.get(job_id)
        if job["status"] not in _TERMINAL and task is not None:
            # 등록 쓰기는 끝까지 기다린다. 완료된 등록을 취소로 표시하고 폴더를 지우면 안 된다.
            if job_id not in self._writing:
                task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
            if job["status"] not in _TERMINAL:
                job.update(status="cancelled", stage="cancelled")
            self._tasks.pop(job_id, None)
            self._reserved.pop(job_id, None)
        return self.get(job_id)

    async def close(self) -> None:
        self._closed = True
        await asyncio.gather(*(self.cancel(key) for key in list(self._tasks)), return_exceptions=True)

    async def _git(self, plan: _Plan, *args: str, timeout: float = 30,
                   on_stderr_line=None):
        _verify(plan)
        result = await _run_command(_git_args(*args), cwd=plan.path, timeout=timeout,
                                    on_stderr_line=on_stderr_line)
        if result.returncode or getattr(result, "timed_out", False):
            raise ProjectAddError("Git operation failed; check repository access and try again")
        return result

    async def _registration_settings(self, plan: _Plan) -> dict:
        settings = copy.deepcopy(plan.settings)
        # 빈 폴더에서 방금 초기화한 레포는 브랜치를 이미 정했고 원격이 없다. 등록부 병합과
        # 실제 체크아웃 · 원격 검사는 그대로 projects.add_project 에서 한 번 한다.
        if plan.source == "new" and not plan.create_github:
            return settings
        remote_name = settings.get("remote", "origin")
        result = await self._git(plan, "config", "--get", f"remote.{remote_name}.url") if plan.remote else None
        raw_remote = result.stdout.strip() if result is not None else None
        if raw_remote is None:
            result = await _run_command(_git_args("config", "--get", f"remote.{remote_name}.url"),
                                        cwd=plan.path)
            if result.returncode == 0:
                raw_remote = result.stdout.strip()
        try:
            key = projects.normalize_remote(raw_remote) if raw_remote else os.path.normcase(str(plan.path))
            rows = await asyncio.to_thread(projects.list_projects, include_hidden=True)
            existing = next((row for row in rows if row["project_key"] == key), None)
        except projects.ProjectError:
            raise ProjectAddError("Could not inspect the project registry or repository remote") from None
        if existing is None:
            if settings.get("default_branch") is None:
                # clone의 원격 HEAD는 로컬 refs만 읽는다. ls-remote/fetch는 하지 않는다.
                args = ("symbolic-ref", "--quiet", f"refs/remotes/{remote_name}/HEAD") if raw_remote else (
                    "symbolic-ref", "--quiet", "--short", "HEAD")
                branch = await _run_command(_git_args(*args), cwd=plan.path)
                if branch.returncode:
                    raise ProjectAddError("Set this project's default branch")
                ref = branch.stdout.strip()
                if raw_remote:
                    if not ref.startswith(f"refs/remotes/{remote_name}/"):
                        raise ProjectAddError("Set this project's default branch")
                    ref = ref[len(f"refs/remotes/{remote_name}/"):]
                try:
                    settings["default_branch"] = projects._ref(ref)
                except projects.ProjectError:
                    raise ProjectAddError("Set this project's default branch") from None
            if "github_status" not in settings:
                host, separator, _ = key.partition("/")
                is_github = bool(separator) and host == "github.com"
                settings["github_status"] = bool(is_github and (
                    plan.github_available or (await github_status())["available"]))
        return settings

    async def _register(self, job_id: str, plan: _Plan) -> dict:
        _verify(plan)
        if not _git_directory(plan.path):
            raise ProjectAddError("Register the main checkout, not a linked worktree or .git file")
        settings = await self._registration_settings(plan)
        _verify(plan)
        # 한 번 시작한 파일 쓰기는 취소가 가로채지 않는다. 앱 닫기도 그 결과를 기다린다.
        self._writing.add(job_id)
        registration = asyncio.create_task(asyncio.to_thread(projects.add_project, str(plan.path), **settings))
        try:
            return await asyncio.shield(registration)
        except asyncio.CancelledError:
            return await registration
        except projects.ProjectError:
            raise ProjectAddError("Could not register this project; check its settings and repository") from None

    async def _run(self, job_id: str, plan: _Plan) -> None:
        job = self._jobs[job_id]
        try:
            job["status"] = "running"
            if plan.source != "local":
                _prepare(plan)
            _verify(plan)
            if plan.remote is not None:
                self._stage(job_id, "cloning", 5)

                def progress(line: str) -> None:
                    match = re.search(r"(\d{1,3})%", line)
                    if match:
                        self._stage(job_id, "cloning", 5 + min(100, int(match.group(1))) * 75 // 100)

                if plan.source == "github":
                    repository = plan.remote[len("https://github.com/"):-len(".git")]
                    args = ["gh", "repo", "clone", repository, str(plan.path), "--no-upstream", "--", "--progress",
                            "--no-hardlinks", "--no-recurse-submodules", "--template="]
                    result = await _run_command(args, cwd=plan.path, timeout=600, on_stderr_line=progress)
                    if result.returncode or getattr(result, "timed_out", False):
                        raise ProjectAddError("GitHub clone failed; check repository access and try again")
                else:
                    transport = ["-c", "protocol.ext.allow=never", "-c", "protocol.file.allow="
                                 + ("always" if plan.local_remote else "never")]
                    await self._git(plan, *transport, "clone", "--progress", "--no-hardlinks",
                                    "--no-recurse-submodules", "--template=",
                                    "--", plan.remote, str(plan.path), timeout=600, on_stderr_line=progress)
            elif plan.initialize:
                self._stage(job_id, "initializing", 10)
                branch = plan.settings.get("default_branch") or "main"
                await self._git(plan, "init", "--template=", "--initial-branch", branch, ".")
                await self._git(plan, "-c", "user.name=Nabla", "-c", "user.email=nabla@localhost",
                                "-c", "commit.gpgsign=false", "commit", "--allow-empty", "--no-verify",
                                "--no-gpg-sign", "-m", "Initial commit")
                plan.settings["default_branch"] = branch
            if plan.create_github:
                self._stage(job_id, "creating_github", 80)
                # 바깥 쓰기가 시작되면 취소도 결과와 등록을 기다린다. 원격 저장소는 자동으로 지우지 않는다.
                self._writing.add(job_id)
                job["external_repository"] = {"repository": plan.repository, "visibility": plan.visibility,
                                               "state": "unknown"}
                try:
                    result = await _run_command(
                        ["gh", "repo", "create", plan.repository, "--" + plan.visibility,
                         "--source", str(plan.path), "--remote", plan.settings.get("remote", "origin"), "--push"],
                        cwd=plan.path, timeout=120)
                except (OSError, RuntimeError, ValueError):
                    raise ProjectAddError("GitHub repository creation failed; check GitHub before retrying") from None
                if result.returncode or getattr(result, "timed_out", False):
                    raise ProjectAddError("GitHub repository creation failed; check GitHub before retrying")
                job["external_repository"]["state"] = "created"
            self._stage(job_id, "registering", 90)
            project = await self._register(job_id, plan)
            job.update(status="completed", stage="completed", progress=100, project=project)
        except asyncio.CancelledError:
            # 정리도 쓰기 단계다. 다른 취소가 스레드보다 먼저 예약을 풀지 못하게 한다.
            self._writing.add(job_id)
            cleanup = await asyncio.to_thread(_cleanup, plan)
            job.update(status="cancelled", stage="cancelled", cleanup=cleanup)
        except Exception as exc:
            # 외부 예외/출력/주소는 기록하지 않는다. 우리 오류도 정해진 문장만 들어온다.
            error = str(exc) if isinstance(exc, ProjectAddError) else "Could not add project; check the folder and repository"
            if job["external_repository"] is not None and "check GitHub" not in error:
                error += "; check GitHub before retrying"
            self._writing.add(job_id)
            cleanup = await asyncio.to_thread(_cleanup, plan)
            job.update(status="failed", stage="failed", error=error, cleanup=cleanup)
        finally:
            self._writing.discard(job_id)
            self._reserved.pop(job_id, None)
            self._tasks.pop(job_id, None)
