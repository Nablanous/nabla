"""작업 폴더 고르기(Chat · Run 시트) — 로컬 디렉터리 브라우저의 백엔드.

브라우저 앱은 로컬 경로를 손에 넣을 길이 없다(File System Access API 는 핸들만 준다).
그래서 목록·생성·git init 을 서버가 대신 한다. 단일 사용자·loopback(D86) 전제라 홈 밖도
연다 — 여기서 막는 것은 "폴더가 아닌 것" 뿐이고, 실행 시 검증은
`workspace.validate_workspace_path` 가 그대로 맡는다(홈 루트·파일시스템 루트·비 git 거부).

`is_git` 은 `.git` 항목의 존재로만 판정한다(worktree 는 `.git` 이 파일이다). 목록마다
`git rev-parse` 를 돌리면 폴더 하나에 수십 번 프로세스를 띄우게 된다.
"""
from __future__ import annotations

import logging
import os
import stat
import subprocess
from pathlib import Path
from typing import Any, Optional

from backend import _winexec, api_errors, projects, safepath, storage
from backend.workspace import GIT_MISSING, find_git

_log = logging.getLogger("nabla.folders")


class FolderError(ValueError):
    """사용자 입력 오류(400). 없는 경로는 FolderNotFound(404), 이미 있으면 FolderExists(409)."""


class FolderNotFound(FolderError):
    pass


class FolderExists(FolderError):
    pass


# Windows 가 폴더 이름에 못 쓰는 문자. POSIX 에서도 같은 규칙을 쓴다 — 한 폴더가 두 OS 를
# 오가면(WSL) 느슨한 쪽에서 만든 이름이 엄격한 쪽에서 안 열린다.
_NAME_BAD = set('<>:"/\\|?*')


def _is_network_path(text: str) -> bool:
    r"""UNC·장치 경로(`safepath.network_path`)인가. 역슬래시 둘로 시작하면 어디서나 거절한다. 슬래시가 섞인 꼴은 Windows 에서만 네트워크
    경로다 — POSIX 의 `//x` 는 평범한 경로다."""
    return text.strip().startswith("\\\\") or (os.name == "nt" and safepath.network_path(text))


def _resolve(raw: Optional[str]) -> Path:
    """비면 홈. 홈도 resolve 한다 — 비교 상대(`selectable`)가 resolve 된 경로라서.

    네트워크 경로는 **해석하기 전에** 거절한다(2차 감사 V2-S-9) — `resolve()`·`is_dir()` 만으로 Windows 가 그 호스트에
    SMB 로 붙고 NTLM 인증을 보낸다. 폴더 피커는 이 기계의 폴더만 연다.
    """
    if raw and _is_network_path(str(raw)):
        raise FolderError("Network (UNC) paths are not supported — pick a folder on this machine")
    p = Path(str(raw).strip()).expanduser() if raw and str(raw).strip() else Path.home()
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(p):
            raise FolderError("Network (UNC) paths are not supported — pick a folder on this machine")
    try:
        p = p.resolve(strict=False)
    except (OSError, RuntimeError):
        pass
    return p


def _is_git(p: Path) -> bool:
    try:
        return (p / ".git").exists()
    except OSError:
        return False


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith("."):
        return True
    if os.name == "nt":
        try:
            attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        except OSError:
            return False
        return bool(attrs & stat.FILE_ATTRIBUTE_HIDDEN)
    return False


def _roots() -> list[str]:
    """드라이브 목록(Windows) 또는 `/`. 부모가 없는 자리에서 다른 드라이브로 건너뛰는 용도."""
    if os.name == "nt":
        try:
            return list(os.listdrives())
        except (AttributeError, OSError):
            return ["C:\\"]
    return ["/"]


def list_dir(raw: Optional[str] = None, *, show_hidden: bool = False) -> dict[str, Any]:
    """`raw`(없으면 홈)의 하위 **폴더만** — 파일은 애초에 고르는 대상이 아니다."""
    p = _resolve(raw)
    if not p.is_dir():
        raise FolderNotFound(f"Not a directory: {p}")
    try:
        found = list(os.scandir(p))
    except PermissionError:
        raise FolderError(f"Permission denied: {p}")
    except OSError as e:
        raise FolderError(f"Could not read folder — {e}")
    entries: list[dict[str, Any]] = []
    for e in found:
        try:
            if not e.is_dir():
                continue
        except OSError:
            continue
        if not show_hidden and _hidden(e):
            continue
        ep = Path(e.path)
        entries.append({"name": e.name, "path": str(ep), "is_git": _is_git(ep)})
    entries.sort(key=lambda x: x["name"].lower())
    parent = p.parent if p.parent != p else None
    home = _resolve(None)
    return {
        "path": str(p),
        "name": p.name or str(p),
        "parent": str(parent) if parent else None,
        "is_git": _is_git(p),
        # 홈·루트는 실행 쪽이 거부한다 — 화면이 '여기는 안 된다' 를 먼저 말하게 한다
        "selectable": p != home and p != Path(p.anchor),
        "home": str(home),
        # git 이 없으면 `Initialize git here` 도 되지 않는다 - 화면이 누르기 전에 말하고 받는 곳을 준다
        "git_ready": find_git() is not None,
        "roots": _roots(),
        "entries": entries,
    }


def _check_name(name: str) -> str:
    n = (name or "").strip()
    if (not n or n in (".", "..") or len(n) > 100
            or any(c in _NAME_BAD for c in n) or any(ord(c) < 32 for c in n)):
        raise FolderError('Folder name must be 1-100 characters without / \\ : * ? " < > |')
    if n.endswith(".") or n.endswith(" "):   # Windows 가 조용히 잘라낸다
        raise FolderError("Folder name cannot end with a dot or a space")
    return n


def git_init(p: Path) -> Optional[str]:
    """`git init -q`. 성공이면 None, 실패면 사람에게 보여 줄 한 줄. git 이 없을 때의 글자는 실행 쪽 거절과 같은 머리다(S19).

    PATH 에서 git 을 못 찾으면 저장된 PATH 를 한 번 다시 읽는다(`workspace.find_git`) — 앱을 켠 채 git 을 깐 뒤의 새 폴더 · `git init` 이 같은
    문구를 받지 않게(실행 쪽 `workspace._git` 과 같은 규칙)."""
    git = find_git()
    if not git:
        return GIT_MISSING
    from backend.executor.adapters.cli_common import clean_env

    try:
        r = subprocess.run([git, "init", "-q"], cwd=str(p), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, env=clean_env(), creationflags=_winexec.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "Git took too long to initialize this folder."
    except OSError as e:
        _log.warning("git init did not start (%s): %s", type(e).__name__, api_errors.redact_log_text(str(e)))
        return "Nabla couldn't start Git in this folder."
    if r.returncode != 0:
        _log.warning("git init failed (exit %s): %s", r.returncode, api_errors.redact_log_text((r.stderr or r.stdout).strip()))
        return "Git couldn't initialize this folder. Check its permissions and Git settings."
    return None


def create_dir(parent_raw: str, name: str, *, init_git: bool = True) -> dict[str, Any]:
    """새 폴더 + (기본) git init. 실행 쪽이 git 만 받으니 만들면서 같이 한다."""
    parent = _resolve(parent_raw)
    if not parent.is_dir():
        raise FolderNotFound(f"Not a directory: {parent}")
    n = _check_name(name)
    dest = parent / n
    if dest.exists():
        raise FolderExists(f"Already exists: {dest}")
    try:
        dest.mkdir()
    except PermissionError:
        raise FolderError(f"Permission denied: {dest}")
    except OSError as e:
        _log.warning("could not create a folder (%s): %s", type(e).__name__, api_errors.redact_log_text(str(e)))
        raise FolderError("Could not create this folder. Check its name and the available space.") from None
    warning = git_init(dest) if init_git else None
    out: dict[str, Any] = {"name": n, "path": str(dest), "is_git": _is_git(dest)}
    if warning:
        out["warning"] = warning
    return out


def init_git_here(raw: str) -> dict[str, Any]:
    """이미 있는 폴더를 git 저장소로. 홈·루트는 실행 쪽과 같은 이유로 거부한다."""
    p = _resolve(raw)
    if not p.is_dir():
        raise FolderNotFound(f"Not a directory: {p}")
    if p == _resolve(None) or p == Path(p.anchor):
        raise FolderError("Home root / filesystem root cannot be a workspace")
    if _is_git(p):
        return {"path": str(p), "is_git": True}
    err = git_init(p)
    if err:
        raise FolderError(err)
    return {"path": str(p), "is_git": _is_git(p)}


def recent_workspaces(limit: int = 8) -> list[dict[str, Any]]:
    """최근 run 이 쓴 작업 폴더 — 아직 있는 것만, 최신순, 경로 중복 제거."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in storage.list_runs():
        ws = row.get("workspace")
        if not ws:
            continue
        p = Path(ws)
        key = str(p).lower() if os.name == "nt" else str(p)
        if key in seen:
            continue
        seen.add(key)
        if not p.is_dir():
            continue
        out.append({"name": p.name or str(p), "path": str(p), "is_git": _is_git(p),
                    "last_used": row.get("timestamp")})
        if len(out) >= limit:
            break
    return out


def registered_projects() -> list[dict[str, Any]]:
    """등록한 프로젝트(`config/projects.json`, `projects.list_projects()`)를 폴더 제안 목록으로 돌려준다 - 프로젝트마다 한 줄.

    제안일 뿐이라 등록부를 못 읽으면 조용히 빈 목록이다. 줄의 폴더는 그 프로젝트의 클론 중 git 저장소로 남은 첫 번째, 없으면 폴더가 남은
    첫 번째, 모두 없으면 첫 번째(죽은 항목)다 - 첫 클론의 `.git` 만 사라졌을 때 쓸 수 있는 둘째 클론을 놓치지 않는다.
    `is_git` 은 `.git` 항목 하나만 본다 - 프로세스를 띄우지 않는다(외부 `orca` 도 부르지 않는다). 등록부가 UNC · WSL 경로를 받지 않으므로
    (`projects._reject_network`) `wsl` 은 늘 False 다 - 화면(`FolderPicker`)이 읽는 모양 `{name, path, is_git, wsl, exists}` 만 지킨다.
    """
    try:
        rows = projects.list_projects()
    except (projects.ProjectError, OSError):
        return []
    out: list[dict[str, Any]] = []
    for proj in rows:
        paths = [str(c.get("path") or "").strip() for c in proj.get("clones") or [] if isinstance(c, dict)]
        clones = [(p, Path(p)) for p in paths if p]
        if not clones:
            continue
        path, folder = (next((c for c in clones if _is_git(c[1])), None)
                        or next((c for c in clones if c[1].is_dir()), None)
                        or clones[0])
        exists = folder.is_dir()
        out.append({
            "name": str(proj.get("name") or folder.name or path),
            "path": path,
            "is_git": exists and _is_git(folder),
            "wsl": False,
            "exists": exists,
        })
    return out
