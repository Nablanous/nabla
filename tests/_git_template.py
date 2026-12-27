"""테스트용 Git 저장소 견본 캐시 — 워커 프로세스마다 한 번 `git init` · 첫 커밋을 만들고 시험 폴더로 복사한다.

Windows 에서 `git init` · `git config` · `git add` · `git commit` 을 시험마다 수천 번 띄우는 프로세스 생성 비용을
없애면서도, 각 시험은 완전히 격리된 자기만의 실제 Git 저장소(`tmp_path` 아래)를 받는다.
"""
from __future__ import annotations

import atexit
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

_LOCK = threading.Lock()
_BASE: Path | None = None
_TEMPLATES: dict[tuple, Path] = {}


def git_args(argv) -> list[str]:
    """`git -C <폴더> -c <설정> … <하위 명령> …` 에서 하위 명령부터의 인자 - 앞의 깃발이 몇 개든 같다."""
    rest = list(argv[1:])
    while rest[:1] in (["-C"], ["-c"]):
        rest = rest[2:]
    return rest


def template_root(prefix: str) -> Path:
    # cleanup을 등록해 워커 종료까지 견본을 유지하고 Windows의 읽기 전용 Git 객체도 지운다.
    folder = tempfile.TemporaryDirectory(prefix=prefix)
    atexit.register(folder.cleanup)
    return Path(folder.name)


def _base_dir() -> Path:
    global _BASE
    if _BASE is None:
        base = template_root("nabla-git-tpl-")
        (base / "gitconfig").write_text("", encoding="utf-8")
        (base / "empty-tpl").mkdir()
        _BASE = base
    return _BASE


def _clean_git_env(base: Path) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("GIT_") and k not in {"GCM_INTERACTIVE"}
    }
    env.update(
        GIT_CONFIG_GLOBAL=str(base / "gitconfig"),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TEMPLATE_DIR=str(base / "empty-tpl"),
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="never",
    )
    return env


def _run_git(cwd: Path, env: dict[str, str], *args: str) -> None:
    res = subprocess.run(
        ["git", "-C", str(cwd), "-c", "core.fsmonitor=false", *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")


def _template_path(key: tuple, build) -> Path:
    with _LOCK:
        cached = _TEMPLATES.get(key)
        if cached is not None and cached.exists():
            return cached
        base = _base_dir()
        digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:16]
        target = base / f"tpl-{digest}"
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True, exist_ok=True)
        build(target, _clean_git_env(base))
        _TEMPLATES[key] = target
        return target


def copy_empty_repo(
    dest: Path,
    *,
    branch: str = "main",
    config: tuple[tuple[str, str], ...] = (),
) -> Path:
    """빈 Git 저장소(`git init -b <branch>`) 견본을 `dest` 로 복사한다."""
    key = ("empty", branch, tuple(config))

    def build(target: Path, env: dict[str, str]) -> None:
        _run_git(target, env, "init", "-q", "--initial-branch", branch)
        (target / ".git" / "info").mkdir(parents=True, exist_ok=True)
        _run_git(target, env, "config", "core.trustctime", "false")
        _run_git(target, env, "config", "core.checkStat", "minimal")
        for k, v in config:
            _run_git(target, env, "config", k, v)

    tpl = _template_path(key, build)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tpl, dest, dirs_exist_ok=dest.exists())
    return dest


def copy_bare_repo(dest: Path, *, branch: str = "main") -> Path:
    """빈 bare Git 저장소(`git init --bare -b <branch>`) 견본을 `dest` 로 복사한다."""
    key = ("bare", branch)

    def build(target: Path, env: dict[str, str]) -> None:
        _run_git(target, env, "init", "-q", "--bare", "--initial-branch", branch)
        (target / "info").mkdir(parents=True, exist_ok=True)

    tpl = _template_path(key, build)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tpl, dest, dirs_exist_ok=dest.exists())
    return dest


def copy_repo(
    dest: Path,
    *,
    branch: str = "main",
    files: dict[str, bytes | str] | None = None,
    message: str = "Initial",
    author: tuple[str, str] = ("Test", "test@example.invalid"),
    config: tuple[tuple[str, str], ...] = (),
    allow_empty: bool = False,
) -> Path:
    """첫 커밋이 끝난 Git 저장소 견본을 `dest` 로 복사한다."""
    norm_files = tuple(
        sorted(
            (name, data.encode("utf-8") if isinstance(data, str) else bytes(data))
            for name, data in (files or {}).items()
        )
    )
    key = ("committed", branch, norm_files, message, author, tuple(config), allow_empty)

    def build(target: Path, env: dict[str, str]) -> None:
        _run_git(target, env, "init", "-q", "--initial-branch", branch)
        (target / ".git" / "info").mkdir(parents=True, exist_ok=True)
        _run_git(target, env, "config", "core.trustctime", "false")
        _run_git(target, env, "config", "core.checkStat", "minimal")
        for k, v in config:
            _run_git(target, env, "config", k, v)
        for name, data in norm_files:
            file_path = target / name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(data)
        if norm_files:
            _run_git(target, env, "add", ".")
        commit_args = [
            "-c", f"user.name={author[0]}",
            "-c", f"user.email={author[1]}",
            "-c", "commit.gpgsign=false",
            "commit", "-q",
        ]
        if allow_empty or not norm_files:
            commit_args.append("--allow-empty")
        commit_args.extend(["-m", message])
        _run_git(target, env, *commit_args)

    tpl = _template_path(key, build)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tpl, dest, dirs_exist_ok=dest.exists())
    return dest


def copy_repo_with_remote(
    dest_repo: Path,
    dest_bare: Path,
    *,
    branch: str = "main",
    remote: str = "origin",
    files: dict[str, bytes | str] | None = None,
    message: str = "Initial",
    author: tuple[str, str] = ("Test", "test@example.invalid"),
    config: tuple[tuple[str, str], ...] = (),
    allow_empty: bool = False,
) -> tuple[Path, Path]:
    """첫 커밋 · 로컬 bare 원격 · 첫 push(`-u`)까지 끝낸 `(repo, bare)` 견본 쌍을 복사하고 원격 URL 을 새 `dest_bare` 로 바꾼다."""
    norm_files = tuple(
        sorted(
            (name, data.encode("utf-8") if isinstance(data, str) else bytes(data))
            for name, data in (files or {}).items()
        )
    )
    key = ("with_remote", branch, remote, norm_files, message, author, tuple(config), allow_empty)

    def build(target: Path, env: dict[str, str]) -> None:
        tpl_repo = target / "repo"
        tpl_bare = target / "bare.git"
        tpl_repo.mkdir()
        tpl_bare.mkdir()
        _run_git(tpl_bare, env, "init", "-q", "--bare", "--initial-branch", branch)
        (tpl_bare / "info").mkdir(parents=True, exist_ok=True)
        _run_git(tpl_repo, env, "init", "-q", "--initial-branch", branch)
        (tpl_repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
        _run_git(tpl_repo, env, "config", "core.trustctime", "false")
        _run_git(tpl_repo, env, "config", "core.checkStat", "minimal")
        for k, v in config:
            _run_git(tpl_repo, env, "config", k, v)
        for name, data in norm_files:
            file_path = tpl_repo / name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(data)
        if norm_files:
            _run_git(tpl_repo, env, "add", ".")
        commit_args = [
            "-c", f"user.name={author[0]}",
            "-c", f"user.email={author[1]}",
            "-c", "commit.gpgsign=false",
            "commit", "-q",
        ]
        if allow_empty or not norm_files:
            commit_args.append("--allow-empty")
        commit_args.extend(["-m", message])
        _run_git(tpl_repo, env, *commit_args)
        _run_git(tpl_repo, env, "remote", "add", remote, tpl_bare.as_posix())
        _run_git(tpl_repo, env, "push", "-q", "-u", remote, branch)

    tpl = _template_path(key, build)
    dest_repo = Path(dest_repo)
    dest_bare = Path(dest_bare)
    dest_repo.parent.mkdir(parents=True, exist_ok=True)
    dest_bare.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tpl / "bare.git", dest_bare, dirs_exist_ok=dest_bare.exists())
    shutil.copytree(tpl / "repo", dest_repo, dirs_exist_ok=dest_repo.exists())
    cfg_path = dest_repo / ".git" / "config"
    old_url = (tpl / "bare.git").as_posix()
    new_url = dest_bare.as_posix()
    cfg_text = cfg_path.read_text(encoding="utf-8")
    pattern = re.compile(r"(^\s*url\s*=\s*)" + re.escape(old_url) + r"(\s*$)", re.MULTILINE)
    rewritten, count = pattern.subn(lambda m: f"{m.group(1)}{new_url}{m.group(2)}", cfg_text)
    assert count == 1, f"expected 1 remote url rewrite for {remote!r}, got {count}"
    cfg_path.write_text(rewritten, encoding="utf-8", newline="\n")
    return dest_repo, dest_bare
