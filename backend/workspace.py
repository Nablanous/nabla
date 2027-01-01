"""공유 워크스페이스(D16) — git 안전장치.

워크스페이스는 반드시 git repo 여야 한다. 실행 전 상태 스냅샷 + 자동 브랜치
`nabla/run_<id>` 생성(옵트아웃 가능), 실행 후 diff 기록. CLI 권한 플래그는
격리 모드와 동일(bypass) — 헤드리스에서 권한 거부는 테스트 실행형 업무를 깨므로,
복구 가능성은 git 브랜치가 담당한다.

git 자체가 없는 기계에서는 작업 폴더를 쓰는 run · 채팅 턴이 거절 한 줄(`GIT_MISSING_REFUSAL`)로 끝난다(S19). 거절하기 전에
저장된 PATH 를 한 번 다시 읽으므로 앱을 켠 채 깐 git 은 다음 턴이 찾는다.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from backend import _winexec, safepath


class WorkspaceError(ValueError):
    pass


# git 이 없을 때의 거절 한 줄(S19) — 서버는 이 글자 그대로 400 의 `detail` 로, CLI 는 `✗ …` 줄 · 종료 코드 2 로 낸다. 폴더 API 의
# `git init` 도 같은 머리(`GIT_MISSING`)를 쓴다.
GIT_MISSING = "git is not installed (or not on PATH)"
GIT_MISSING_REFUSAL = f"This folder needs git, but {GIT_MISSING} — install git, then try again"


def find_git() -> Optional[str]:
    """git 실행 파일의 자리, 없으면 None. PATH 에 없으면 저장된 PATH 를 한 번 다시 읽고 다시 찾는다(`hostpath.refresh_path` — 셸 스위치가 있을 때만) —
    앱을 켠 채 깐 git 을 다음 물음이 찾는다."""
    found = shutil.which("git")
    if found:
        return found
    from backend import hostpath      # 지역 import — 성공 경로는 다시 읽지 않는다

    hostpath.refresh_path()
    return shutil.which("git")


class NotARepository(WorkspaceError):
    """git 이 그 폴더를 작업 트리로 읽지 못했다 - 저장소가 아니거나, 저장소인데 지금 읽지 못했다."""


class GitMissing(WorkspaceError, FileNotFoundError):
    """git 실행 파일이 없다 — 거절이면서(WorkspaceError → 400 · CLI 종료 코드 2) OSError 다(예약 키 · 러너의 diff 증거가 그대로 받는다)."""


#: 훅 자리로 주는 값(D820) — 폴더가 아니라 이 파일의 절대 경로라 그 아래에는 누구도 아무것도 둘 수 없다. 상대 이름이면 git 이 작업 폴더 안에서 찾는다.
NO_HOOKS = os.path.abspath(__file__)


def own_git(*args: str) -> list[str]:
    """사용자 레포에서 Nabla 가 스스로 부르는 git 의 공통 깃발 — 레포나 에이전트가 걸어 둔 명령이 딸려 돌지 않는다.

    fsmonitor(D146)와 훅(D820)을 끈다. 훅 자리(`core.hooksPath`)가 husky 처럼 레포 안이면 훅은 작업 폴더의 파일이다: 파일만 고칠 수 있는 에이전트가 그것을 써
    두면 턴이 끝난 뒤의 `status` 하나가 그 파일을 서버의 권한으로 돌렸다. 새 worktree 를 세우는 일만 사람이 만들 때와 같게 둔다(D438 — 훅으로 준비를 하는 레포가 있다)."""
    flags = ["-c", "core.fsmonitor=false"]
    return flags if args[:2] == ("worktree", "add") else [*flags, "-c", f"core.hooksPath={NO_HOOKS}"]


def _git(path: Path, *args: str) -> subprocess.CompletedProcess:
    # 사용자 레포에서 도는 Nabla 자신의 git(D146) — 환경은 자식 위생(`clean_env`)을 지나고 fsmonitor 와 훅은 끈다(`own_git`). 레포의 `.git/config` 가
    # `core.fsmonitor` 로 명령을 걸어 두면 `status` 가 그것을 실행하는데, 예전엔 서버 환경(`.env` 의 키 · DB URL)을 통째로 물려받았다.
    # 실행 파일이 없으면(FileNotFoundError) 저장된 PATH 를 한 번 다시 읽는다(S19, 셸 스위치가 있을 때만 — 거절 문구가 "install git,
    # then try again" 인데 앱을 켠 채 깔고 다시 보낸 턴이 같은 거절을 받았다). PATH 가 바뀌었으면(이 실패 뒤 다른 스레드가 먼저 다시 읽은
    # 경우 포함) 같은 argv 로 한 번만 더 부르고, 그래도 없으면 `GitMissing` 이다 — 예전엔 traceback · 500 이었다. argv 첫 칸은 맨 이름
    # `git` 그대로다: `resolve_exe` 로 바꾸면 `.cmd` shim 이 cmd.exe 를 지난다. 시간 초과 · 다른 OSError 는 그대로 올린다.
    from backend.executor.adapters.cli_common import clean_env

    # -C 뒤에는 로컬 절대 경로 한 칸만 둔다. 상대 이름이 - 로 시작해도 옵션으로 읽힐 수 없다.
    raw_path = os.fspath(path)
    if "\0" in raw_path or safepath.network_path(raw_path):
        raise WorkspaceError("Choose a workspace on this computer")
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(path):
            raise WorkspaceError("Choose a workspace on this computer")
    argv = ["git", "-C", str(path.absolute()), *own_git(*args), *args]

    def run() -> subprocess.CompletedProcess:
        # env 는 부를 때마다 짓는다 — 다시 읽은 PATH 가 git 과 그 자식에게도 간다
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                              env=clean_env(), creationflags=_winexec.NO_WINDOW)

    searched = os.environ.get("PATH")
    try:
        return run()
    except FileNotFoundError:
        pass
    from backend import hostpath      # 지역 import — 성공 경로는 다시 읽지 않는다

    if hostpath.refresh_path()["changed"] or os.environ.get("PATH") != searched:
        try:
            return run()
        except FileNotFoundError:
            pass
    raise GitMissing(GIT_MISSING_REFUSAL) from None


def validate_and_rev_parse(raw: str, *extra_flags: str) -> tuple[Path, list[str]]:
    """존재하는 디렉토리 + git repo + 광범위 경로(홈 루트·파일시스템 루트)·Nabla 내부 저장소 거부, 추가 `rev-parse` 플래그 결과를 함께 돌려준다."""
    from backend import storage

    text = os.fspath(raw)
    if "\0" in text or safepath.network_path(text):
        raise WorkspaceError("Network (UNC) and WSL paths are not supported; choose a local folder")
    candidate = Path(text).expanduser()
    if safepath.network_path(str(candidate)):
        raise WorkspaceError("Network (UNC) and WSL paths are not supported; choose a local folder")
    if os.name == "nt":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(candidate):
            raise WorkspaceError("Network (UNC) and WSL paths are not supported; choose a local folder")
    p = candidate.resolve()
    if not p.is_dir():
        raise WorkspaceError(f"Workspace path is not a directory: {p}")
    if p == Path.home() or p == Path(p.anchor):
        raise WorkspaceError("Home root / filesystem root cannot be used as a workspace")
    nabla_root = storage.root().resolve()
    for internal in ("config", "runs", "inbox"):
        protected_dir = (nabla_root / internal).resolve()
        if p == protected_dir or p.is_relative_to(protected_dir):
            raise WorkspaceError("Nabla internal config/run/inbox storage cannot be used as a workspace")
    r = _git(p, "rev-parse", "--is-inside-work-tree", *extra_flags)
    lines = r.stdout.splitlines()
    if r.returncode != 0 or not lines or lines[0].strip() != "true" or (not extra_flags and len(lines) != 1):
        raise NotARepository(
            f"Workspace must be a git repo (recovery safeguard): {p} — run `git init` and retry"
        )
    return p, lines[1:]


def validate_workspace_path(raw: str) -> Path:
    """존재하는 디렉토리 + git repo + 광범위 경로(홈 루트·파일시스템 루트) 거부."""
    p, _ = validate_and_rev_parse(raw)
    return p


def reservation_key(path: Path) -> str:
    """동시 실행 예약의 키 — 그 경로가 속한 **git 작업 트리의 뿌리**(`rev-parse --show-toplevel`, 2차 감사 V2-S-4).

    같은 레포의 루트와 하위 폴더는 같은 키다 — 둘 중 하나의 `git checkout -b` 가 다른 쪽 run 의 브랜치를 바꾸기 때문이다.
    worktree 는 자기 HEAD 를 가진 별개의 작업 트리라 다른 키다. git 이 아니면(정책상 오지 않지만) 경로 그대로다.
    비교가 표기에 흔들리지 않게 해석한 뒤 `normcase`(Windows 는 소문자)로 정규화한다.
    """
    root = Path(path)
    try:
        r = _git(root, "rev-parse", "--show-toplevel")
        if r.returncode == 0 and r.stdout.strip():
            root = Path(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        root = root.resolve()
    except OSError:
        pass
    return os.path.normcase(str(root))


# Nabla 자기 체크아웃(D625) - run 이 그 작업 트리의 브랜치를 바꾸지 않는다. 상주 서버는 그 체크아웃의 코드로 돌고 그 아래에 데이터를 두므로,
# 거기서 `git checkout -b nabla/run_<id>` 를 하면 도는 서버의 코드와 그 자리를 함께 쓰는 다른 세션이 run 의 브랜치 위로 옮겨진다
# (2026-11-11 09:46 KST, 메인 체크아웃이 run 넷의 브랜치로 차례로 바뀌었다). 그 저장소의 다른 worktree 는 예전처럼 run 브랜치를 받는다.
PROTECTED_CHECKOUT = "nabla_checkout"
PROTECTED_NOTE = ("This folder is the checkout Nabla itself runs from, so the run did not switch its branch. "
                  "Use a worktree of the repository to keep the run on its own branch")


_CODE_ROOT = Path(__file__).resolve().parents[1]


def _code_root() -> Path:
    """이 프로세스가 도는 코드의 자리 - `backend/` 의 부모."""
    return _CODE_ROOT


def _norm(path: Path) -> str:
    try:
        path = path.resolve()
    except OSError:
        pass
    return os.path.normcase(str(path))


_DEFAULT_GIT = _git
_CHECKOUT_CACHE_LOCK = threading.Lock()
_CHECKOUT_CACHE: dict[tuple[str, Any], frozenset[str]] = {}


def _git_marker_stamp(anchor: Path) -> Any:
    """`anchor` 또는 조상에서 처음 만나는 `.git` 의 stat 지문(없으면 None) — 프로세스 생애 동안 git 스폰을 반복하지 않는다."""
    cur = anchor
    while True:
        marker = cur / ".git"
        try:
            st = marker.lstat()
            return (os.path.normcase(str(marker)), st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            pass
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _checkout_roots(anchor: Path) -> set[str]:
    """`anchor` 가 든 git 작업 트리의 뿌리와 그 저장소의 메인 worktree 뿌리(정규화). git 이 아니거나 읽지 못하면 빈 집합."""
    use_cache = _git is _DEFAULT_GIT
    cache_key = None
    if use_cache:
        cache_key = (_norm(anchor), _git_marker_stamp(anchor))
        with _CHECKOUT_CACHE_LOCK:
            hit = _CHECKOUT_CACHE.get(cache_key)
        if hit is not None:
            return set(hit)
    try:
        r = _git(anchor, "rev-parse", "--show-toplevel", "--git-common-dir")
    except (OSError, subprocess.SubprocessError):
        return set()
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    if r.returncode != 0 or len(lines) < 2:
        # git 실패(예: safe.directory 미설정·일시 오류)는 캐시하지 않는다.
        return set()
    out = {_norm(Path(lines[0]))}
    common = Path(lines[1])
    if not common.is_absolute():
        common = Path(anchor) / common
    if common.name == ".git":                 # 맨 저장소(bare)에는 메인 worktree 가 없다
        out.add(_norm(common.parent))
    if use_cache and cache_key is not None:
        with _CHECKOUT_CACHE_LOCK:
            if len(_CHECKOUT_CACHE) > 64:
                _CHECKOUT_CACHE.clear()
            _CHECKOUT_CACHE[cache_key] = frozenset(out)
    return out


def protected_checkouts() -> set[str]:
    """run 이 브랜치를 바꾸지 않는 작업 트리들 - 이 프로세스의 코드 뿌리와 데이터 뿌리(`storage.root`)가 든 작업 트리, 그리고 각 저장소의 메인 worktree.
    격리 인스턴스(임시 데이터 뿌리 · worktree 의 코드)도 그 저장소의 메인 체크아웃과 자기 코드 checkout 을 지킨다."""
    from backend import storage

    roots: set[str] = set()
    for anchor in (_code_root(), storage.root()):
        try:
            if Path(anchor).is_dir():
                roots |= _checkout_roots(Path(anchor))
        except OSError:
            continue
    return roots


def is_protected_checkout(path: Path) -> bool:
    """`path` 가 든 작업 트리가 Nabla 자기 체크아웃인가(`protected_checkouts`). 판정할 수 없으면 거짓(git 이 아닌 폴더는 브랜치도 없다)."""
    try:
        r = _git(path, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return False
    top = r.stdout.strip()
    return r.returncode == 0 and bool(top) and _norm(Path(top)) in protected_checkouts()


def _snapshot_toplevel_and_branch(path: Path) -> tuple[Optional[str], Optional[str]]:
    """단일 `git rev-parse` 호출로 `(toplevel, before_branch)` 를 읽는다(빈 레포는 개별 호출로 폴백)."""
    if _git is _DEFAULT_GIT:
        r = _git(path, "rev-parse", "--show-toplevel", "--abbrev-ref", "HEAD")
        if r.returncode == 0:
            lines = [ln.strip() for ln in r.stdout.splitlines()]
            if len(lines) >= 2:
                return lines[0] or None, lines[1] or None
    before_branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or None
    return None, before_branch


def prepare_workspace(path: Path, run_id: str, *, branch: bool = True) -> dict[str, Any]:
    """실행 전 스냅샷 + (기본) 자동 브랜치 생성. 반환값은 run.json 에 기록할 메타.

    작업 폴더가 Nabla 자기 체크아웃이면(D625, `is_protected_checkout`) 브랜치를 만들지 않고 `run_branch_skipped` · `branch_note` 로 그 까닭을 적는다 -
    run 은 그 폴더에서 그대로 돈다(권한은 사람이 고른 그대로다)."""
    if _git is _DEFAULT_GIT:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_tb = pool.submit(_snapshot_toplevel_and_branch, path)
            f_sha = pool.submit(_git, path, "rev-parse", "--short", "HEAD")
            f_status = pool.submit(_git, path, "--no-optional-locks", "status", "--porcelain")
            toplevel, before_branch = f_tb.result()
            sha_res = f_sha.result()
            head = (sha_res.stdout.strip() or None) if sha_res.returncode == 0 else None
            status_res = f_status.result()
    else:
        toplevel, before_branch = _snapshot_toplevel_and_branch(path)
        head = _git(path, "rev-parse", "--short", "HEAD").stdout.strip() or None
        status_res = _git(path, "status", "--porcelain")
    dirty = [ln for ln in status_res.stdout.splitlines() if ln.strip()]
    meta: dict[str, Any] = {
        "path": str(path),
        "branch_before": before_branch,
        "head_before": head,
        "dirty_files_before": len(dirty),
        "run_branch": None,
    }
    # 격리 한계(D20): 워크스페이스가 홈 트리 아래면 claude CLI 가 cwd 조상 탐색으로
    # ~/.claude/CLAUDE.md(개인 컨텍스트)를 로드할 수 있다 — 프롬프트의 격리 헤더가 완화책.
    if Path.home() in path.parents and (Path.home() / ".claude" / "CLAUDE.md").is_file():
        meta["context_leak_warning"] = (
            "Workspace sits under the home directory, so a personal ~/.claude/CLAUDE.md may "
            "be injected into the CLI (automatic ancestor lookup). The isolation header tells "
            "the model to ignore it, but that is not a hard block."
        )
    if branch and head:
        protected = (_norm(Path(toplevel)) in protected_checkouts()) if toplevel else is_protected_checkout(path)
        if protected:
            meta["run_branch_skipped"] = PROTECTED_CHECKOUT
            meta["branch_note"] = PROTECTED_NOTE
        else:  # 커밋이 하나도 없는 repo 는 브랜치 생성 불가 → 스냅샷만
            run_branch = f"nabla/run_{run_id}"
            r = _git(path, "checkout", "-b", run_branch)
            if r.returncode == 0:
                meta["run_branch"] = run_branch
            else:
                meta["branch_error"] = (r.stderr or r.stdout).strip()[:200]
    return meta


WORKTREE_HASH_STEM_LENGTH = 23


def _worktree_safe_name(node_id: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_" else "_" for c in node_id) or "node"
    if cleaned == node_id and len(cleaned) <= 48:
        return cleaned
    # 일반 노드(`cleaned == node_id`)에는 `.` 이 올 수 없으므로 `.` + 해시 접미사로 이름 공간을 완전히 분리한다.
    digest = hashlib.sha1(node_id.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    stem = cleaned[:WORKTREE_HASH_STEM_LENGTH]
    # 긴 스폰 이름을 자를 때도 인스턴스 번호는 남겨 첫 heartbeat 전에 해시 한 번으로 복원한다.
    _, sep, index = node_id.rpartition("#")
    if sep and index.isascii() and index.isdigit() and len(cleaned) > len(stem):
        return f"{stem}.{index}.{digest}"
    return f"{stem}.{digest}"


def _legacy_worktree_name(safe: str) -> str:
    parts = safe.split(".")
    return f"{parts[0]}.{parts[2]}" if len(parts) == 3 else safe


def add_worktree(repo: Path, run_dir: Path, run_id: str, node_id: str) -> Path:
    """노드별 git worktree(D108) — `<run_dir>/worktrees/<node>` 에 `nabla/<run_id>/<node>` 브랜치로.

    같은 레포를 여러 에이전트가 동시에 고치면 파일이 엉킨다(Claude Team·Traycer 가 전부
    worktree 로 가른 이유). 브랜치는 run 의 현재 HEAD 에서 갈라진다 — 이미 `nabla/run_<id>`
    브랜치 위라면 그 위에서 갈라진다. **병합은 안 한다.** 사람이 본 뒤 정한다.
    이미 있으면 그대로 돌려준다(루프 회차 간 재사용).
    """
    safe = _worktree_safe_name(node_id)
    dest = Path(run_dir) / "worktrees" / safe
    legacy = _legacy_worktree_name(safe)
    if legacy != safe and not dest.exists() and (dest.parent / legacy).is_dir():
        return dest.parent / legacy
    if dest.is_dir():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    branch = f"nabla/{run_id}/{safe}"
    try:
        r = _git(repo, "worktree", "add", "-b", branch, str(dest))
        if r.returncode != 0:
            # 브랜치가 이미 있으면(재개) 그 브랜치로 붙인다
            r = _git(repo, "worktree", "add", str(dest), branch)
    except GitMissing:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkspaceError(f"git worktree add failed for '{node_id}': {exc}") from exc
    if r.returncode != 0:
        raise WorkspaceError(f"git worktree add failed for '{node_id}': "
                             + (r.stderr or r.stdout).strip()[:300])
    return dest


def setup_run_workspace(
    struct: dict[str, Any],
    workspace_arg: Optional[str],
    run_id: str,
    *,
    branch: bool = True,
    resume: bool = False,
) -> tuple[Optional[Path], Optional[dict[str, Any]]]:
    """D16 공통 시퀀스 — 서버(create/resume)·CLI 3중복 제거(감사 수정 D21).

    policy.workspace 확인 → 경로 검증 → (신규면) git 스냅샷+브랜치 / (재개면) 재사용 메타.
    위반은 WorkspaceError — 호출측이 400/exit 2 로 변환만 한다.

    서버는 이 둘을 **갈라서** 부른다(`check_run_workspace` → 작업 공간 예약 → `open_run_workspace`, 감사 S-7) — 이미 다른 run
    이 도는 레포에서 `git checkout -b` 부터 하고 그 뒤에 409 를 내면 첫 run 의 발밑 브랜치가 이미 바뀐 뒤다. CLI 는 서버의
    예약을 볼 수 없으므로 한 번에 부른다.
    """
    path = check_run_workspace(struct, workspace_arg)
    return path, open_run_workspace(struct, path, run_id, branch=branch, resume=resume)


def check_run_workspace(struct: dict[str, Any], workspace_arg: Optional[str]) -> Optional[Path]:
    """policy.workspace 확인 + 경로 검증만 — 레포를 **바꾸지 않는다**(브랜치는 `open_run_workspace`)."""
    policy = (struct.get("policy") or {}).get("workspace", "none")
    if workspace_arg:
        if policy == "none":
            raise WorkspaceError("This structure does not use a workspace (policy.workspace=none)")
        if safepath.network_path(workspace_arg):          # 풀기 전에 - 풀기만 해도 Windows 가 그 서버에 로그인을 보낸다(D438)
            raise WorkspaceError("Network (UNC) and WSL paths are not supported; choose a local folder")
        return validate_workspace_path(workspace_arg)
    if policy == "required":
        raise WorkspaceError("This structure needs a workspace path (policy.workspace=required)")
    return None


def open_run_workspace(struct: dict[str, Any], path: Optional[Path], run_id: str, *, branch: bool = True,
                       resume: bool = False) -> Optional[dict[str, Any]]:
    """(신규면) git 스냅샷+브랜치 / (재개면) 재사용 메타. 작업 공간이 없으면 None. 폴더를 그대로 두는 스웜은 브랜치도 옮기지 않는다 — 옮기면 사용자만 빈 브랜치에 남는다."""
    if path is None:
        return None
    if resume:
        return {"path": str(path), "resumed": True}  # 이미 run 브랜치 위 — 새 브랜치 없음
    from backend import swarm

    return prepare_workspace(path, run_id, branch=branch and not swarm.keeps_your_folder(struct))


def workspace_diff(path: Path) -> dict[str, Any]:
    """실행 후 변경 요약 — run.json 의 workspace 메타에 병합."""
    status_res = _git(path, "status", "--porcelain")
    status = [ln for ln in status_res.stdout.splitlines() if ln.strip()]
    if _git is _DEFAULT_GIT and status_res.returncode == 0 and not status:
        stat = ""
    else:
        stat = _git(path, "diff", "--no-ext-diff", "--no-textconv", "--stat", "HEAD").stdout.strip()
    return {
        "changed_files": [ln[3:].strip() for ln in status][:100],
        "diff_stat": stat[-2000:] if stat else "",
    }
