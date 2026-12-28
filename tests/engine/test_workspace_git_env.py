"""Nabla 가 사용자 레포에서 띄우는 git 의 환경(D146) — 서버 환경을 통째로 물려주지 않고, 레포 설정의 fsmonitor 명령도 훅(D820)도 돌리지 않는다.

예전엔 `workspace._git` · `folders.git_init` 이 env 를 주지 않아 `.env` 의 키 · DB URL 이 git 과 그 자식에 실렸고, 레포의
`.git/config` 가 `core.fsmonitor` 로 걸어 둔 명령을 `git status` 가 그 환경 그대로 실행했다(S15 검토가 실측).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend import folders, hostpath, workspace


def _capture(monkeypatch, module) -> dict:
    seen: dict = {}

    def fake_run(argv, **kw):
        seen.update(argv=list(argv), env=kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    return seen


def test_workspace_git_runs_with_the_clean_environment_and_no_fsmonitor(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_PROBE_VENDOR_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    seen = _capture(monkeypatch, workspace)
    workspace._git(tmp_path, "status", "--porcelain")
    assert seen["argv"][:5] == ["git", "-C", str(tmp_path), "-c", "core.fsmonitor=false"]
    assert seen["env"] is not None
    assert "NABLA_PROBE_VENDOR_API_KEY" not in seen["env"] and "NABLA_DATABASE_URL" not in seen["env"]


def test_git_init_runs_with_the_clean_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_PROBE_VENDOR_API_KEY", "sk-should-not-leak")
    monkeypatch.setattr(workspace.shutil, "which", lambda name: "git")
    seen = _capture(monkeypatch, folders)
    assert folders.git_init(tmp_path) is None
    assert seen["argv"] == ["git", "init", "-q"] and "NABLA_PROBE_VENDOR_API_KEY" not in seen["env"]


def test_a_missing_git_is_a_refusal_and_an_os_error(monkeypatch, tmp_path):
    """S19 — `_git` 은 실행 파일 없음(FileNotFoundError)을 `GitMissing` 으로 바꾼다. 거절 갈래(`WorkspaceError` — 서버 400 · CLI 종료
    2)와 OSError 갈래(예약 키의 경로 폴백 · 러너의 diff 증거 `except (OSError, SubprocessError)`)가 둘 다 그대로 받는다. argv 첫 칸은
    맨 이름 `git` 그대로고, 다른 OSError(권한 등)는 바꾸지 않는다."""
    seen: list[list[str]] = []

    def no_git(argv, **kw):
        seen.append(list(argv))
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(workspace.subprocess, "run", no_git)
    with pytest.raises(workspace.WorkspaceError, match="needs git"):
        workspace._git(tmp_path, "status", "--porcelain")
    with pytest.raises(OSError):
        workspace._git(tmp_path, "status", "--porcelain")
    assert seen and all(argv[0] == "git" for argv in seen)
    assert workspace.reservation_key(tmp_path) == os.path.normcase(str(tmp_path.resolve()))
    with pytest.raises((OSError, subprocess.SubprocessError)) as info:
        workspace.workspace_diff(tmp_path)
    assert isinstance(info.value, workspace.GitMissing)

    def denied(argv, **kw):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(workspace.subprocess, "run", denied)
    with pytest.raises(PermissionError) as other:
        workspace._git(tmp_path, "status")
    assert not isinstance(other.value, workspace.GitMissing)


def test_git_init_without_git_uses_the_same_words(monkeypatch, tmp_path):
    """폴더 API 의 `git init` 도 실행 쪽 거절과 같은 머리(`workspace.GIT_MISSING`)를 낸다(S19)."""
    monkeypatch.setattr(workspace.shutil, "which", lambda name: None)
    assert folders.git_init(tmp_path) == workspace.GIT_MISSING


# ── 앱을 켠 채 git 을 깔았다(S19 검토 B1) ──────────────────────────────────────
def _git_installed_on_second_read(monkeypatch, tmp_path) -> tuple[str, list[int]]:
    """셸 스위치를 켜고(conftest 는 지운다) PATH 를 git 없는 폴더 하나로 심는다(끝에 되돌아간다). 가짜 리더는 두 번째 읽기부터 사용자
    PATH 에 git 폴더를 싣는다 — 그 사이 사용자가 git 을 깔았다. (git 폴더, 읽은 기록)을 돌려준다."""
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    base, git_dir = str(tmp_path / "bin"), str(tmp_path / "Git" / "cmd")
    monkeypatch.setenv("PATH", base)
    reads: list[int] = []

    def read():
        reads.append(1)
        return [base], ([git_dir] if len(reads) > 1 else [])

    monkeypatch.setattr(hostpath, "read_persisted_path", read)
    return git_dir, reads


def _on_path(folder: str) -> bool:
    return folder in os.environ.get("PATH", "").split(";")


def test_a_git_installed_while_the_app_runs_is_found_on_the_next_call(monkeypatch, tmp_path):
    """거절 문구가 "install git, then try again" 인데 거절이 나는 길은 저장된 PATH 를 다시 읽지 않아, git 을 깔고 다시 보내도 같은
    거절이었다. `_git` 은 실행 파일이 없으면 한 번 다시 읽고, 바뀌었으면 **같은 argv**(맨 이름 `git`)로 한 번만 더 부른다 — env 는
    새로 지어 다시 읽은 PATH 가 git 에도 간다. 바뀐 것이 없으면 다시 부르지 않고 거절이다. 찾은 뒤에는 다시 읽지 않는다."""
    git_dir, reads = _git_installed_on_second_read(monkeypatch, tmp_path)
    seen: list[tuple[list[str], dict]] = []

    def run(argv, **kw):
        seen.append((list(argv), kw.get("env")))
        if not _on_path(git_dir):
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(workspace.subprocess, "run", run)
    with pytest.raises(workspace.GitMissing):
        workspace._git(tmp_path, "status", "--porcelain")
    assert len(reads) == 1 and len(seen) == 1                             # 다시 읽었고, 바뀐 것이 없어 다시 부르지 않았다
    assert workspace._git(tmp_path, "status", "--porcelain").returncode == 0
    assert len(reads) == 2 and len(seen) == 3
    (failed, _), (retried, retry_env) = seen[1], seen[2]
    assert retried == failed and retried[:5] == ["git", "-C", str(tmp_path), "-c", "core.fsmonitor=false"]
    assert git_dir in next(v for k, v in retry_env.items() if k.upper() == "PATH").split(";")
    workspace._git(tmp_path, "status")
    assert len(reads) == 2 and len(seen) == 4                             # 성공 경로는 다시 읽지 않는다


def test_a_path_another_thread_just_reread_is_tried_again(monkeypatch, tmp_path):
    """이 실패와 이 스레드의 다시 읽기 사이에 다른 스레드(Setup 띠 · 스캔)가 먼저 다시 읽었으면 이 스레드의 다시 읽기는 "바뀐 것 없음"
    이다. 그래도 실패한 그때의 PATH 와 지금 PATH 가 다르면 한 번 더 부른다 — 거절하면 git 이 있는데도 400 이다."""
    git_dir, _ = _git_installed_on_second_read(monkeypatch, tmp_path)
    assert hostpath.refresh_path() == {"changed": False, "added": 0}      # 첫 읽기 — 아직 없다
    seen: list[list[str]] = []

    def run(argv, **kw):
        seen.append(list(argv))
        if not _on_path(git_dir):
            assert hostpath.refresh_path()["changed"]                      # 다른 스레드의 다시 읽기가 이 실패 직후에 끝났다
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(workspace.subprocess, "run", run)
    assert workspace._git(tmp_path, "status").returncode == 0
    assert len(seen) == 2 and seen[0] == seen[1]


def test_git_init_finds_a_git_installed_while_the_app_runs(monkeypatch, tmp_path):
    """폴더 API 의 `git init` 도 같은 규칙이다 — `which` 가 git 을 못 찾으면 저장된 PATH 를 한 번 다시 읽고 다시 찾는다. 첫 읽기에는
    아직 없어 같은 문구, 깐 뒤의 읽기에서 찾은 경로로 `git init` 을 부른다. `which` 는 이 프로세스의 PATH 를 보는 가짜다."""
    git_dir, reads = _git_installed_on_second_read(monkeypatch, tmp_path)
    git_exe = str(Path(git_dir) / "git.exe")
    monkeypatch.setattr(workspace.shutil, "which", lambda name: git_exe if name == "git" and _on_path(git_dir) else None)
    assert folders.git_init(tmp_path) == workspace.GIT_MISSING
    assert len(reads) == 1
    seen = _capture(monkeypatch, folders)
    assert folders.git_init(tmp_path) is None
    assert len(reads) == 2 and seen["argv"] == [git_exe, "init", "-q"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_repo_fsmonitor_command_does_not_run(tmp_path):
    """실제 git 으로 — 레포 설정의 fsmonitor 명령이 `status` 에서 돌지 않는다."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    marker = tmp_path / "fsmonitor-ran"
    hook = f'"{sys.executable}" -c "open(r\'{marker}\', \'w\').close()"'
    subprocess.run(["git", "-C", str(repo), "config", "core.fsmonitor", hook], check=True)
    r = workspace._git(repo, "status", "--porcelain")
    assert r.returncode == 0, r.stderr
    assert not marker.exists()


def test_the_per_node_diff_runs_clean_without_external_diff_tools(monkeypatch, tmp_path):
    """worktree 모드에서 노드마다 도는 `git diff` — 같은 env 위생, fsmonitor 끄기, 레포 설정의 외부 diff · textconv 끄기."""
    from backend.executor import team_runner

    monkeypatch.setenv("NABLA_PROBE_VENDOR_API_KEY", "sk-should-not-leak")
    calls: list = []

    def fake_run(argv, **kw):
        calls.append((list(argv), kw.get("env")))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(team_runner.subprocess, "run", fake_run)
    team_runner._worktree_changes(tmp_path, "abc123")
    diffs = [argv for argv, _ in calls if "diff" in argv]
    assert diffs and all(a[3:5] == ["-c", "core.fsmonitor=false"] for a, _ in calls)
    assert all("--no-ext-diff" in a and "--no-textconv" in a for a in diffs)
    assert all(env is not None and "NABLA_PROBE_VENDOR_API_KEY" not in env for _, env in calls)


# ── 훅(D820) ─────────────────────────────────────────────────────────────
def _git(path: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _repo(path: Path) -> Path:
    path.mkdir()
    for name in ("a.txt", "b.txt"):
        (path / name).write_text(f"{name}\n", encoding="utf-8", newline="\n")
    _git(path, "init", "-q", "-b", "main")
    for key, value in {"user.email": "t@example.com", "user.name": "T", "core.autocrlf": "false"}.items():
        _git(path, "config", key, value)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _plant(folder: Path, mark: Path) -> None:
    """git 이 `folder` 를 훅 자리로 읽으면 `mark` 에 돈 훅의 이름이 남는다."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("post-checkout", "post-index-change", "reference-transaction"):
        (folder / name).write_text(f"#!/bin/sh\necho {name} >> '{mark.as_posix()}'\n", encoding="utf-8", newline="\n")
        (folder / name).chmod(0o755)


def _before_a_run(ws: Path) -> None:
    assert workspace.prepare_workspace(ws, "abc")["run_branch"] == "nabla/run_abc"


def _after_a_run(ws: Path) -> None:
    assert "a.txt" in workspace.workspace_diff(ws)["changed_files"]


def _what_a_node_changed(ws: Path) -> None:
    from backend.executor import team_runner

    assert "a.txt" in team_runner._worktree_changes(ws, None)


def _whether_the_work_merges(ws: Path) -> None:
    from backend import integration_check

    assert integration_check.snapshot(ws, index_dir=ws.parent) != _git(ws, "rev-parse", "HEAD")


def _a_worktrees_state(ws: Path) -> None:
    from backend import worktrees

    assert "a.txt" in worktrees._git(ws, "status", "--porcelain").stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.parametrize("ask", [_before_a_run, _after_a_run, _what_a_node_changed, _whether_the_work_merges, _a_worktrees_state])
def test_a_file_an_agent_wrote_never_runs_as_a_hook(tmp_path, ask):
    """husky 는 훅 자리를 저장소 안(`.husky/_`)에 둔다. 거기에 파일을 써 두기만 하면 턴 앞뒤로 Nabla 가 부르는 git 이 그것을 에이전트의 울타리 밖에서 돌렸다."""
    ws, mark = _repo(tmp_path / "ws"), tmp_path / "ran.txt"
    _git(ws, "config", "core.hooksPath", ".husky/_")
    _plant(ws / ".husky" / "_", mark)
    (ws / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    (ws / "b.txt").write_text("b.txt\n", encoding="utf-8", newline="\n")       # 같은 내용을 다시 썼다 - git 이 색인을 고쳐 적는다
    ask(ws)
    assert not mark.exists(), mark.read_text(encoding="utf-8").split()


def test_nothing_can_be_put_where_git_looks_for_hooks():
    place = Path(workspace.NO_HOOKS)
    assert place.is_absolute() and place.is_file()              # 파일 아래에는 아무것도 둘 수 없다


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_new_worktree_still_runs_the_persons_own_hooks(tmp_path):
    """새 worktree 는 사람이 만들 때와 같다(D438) - 훅으로 준비를 하는 저장소가 있다."""
    ws, mark = _repo(tmp_path / "ws"), tmp_path / "ran.txt"
    _plant(ws / ".git" / "hooks", mark)
    workspace.add_worktree(ws, tmp_path / "run", "abc", "node")
    assert "post-checkout" in mark.read_text(encoding="utf-8").split()


def test_git_passes_option_like_folder_names_as_one_absolute_argument(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = _capture(monkeypatch, workspace)
    workspace._git(Path("-work folder"), "status")
    assert seen["argv"][:3] == ["git", "-C", str(tmp_path / "-work folder")]
    with pytest.raises(workspace.WorkspaceError):
        workspace._git(Path("//server/share"), "status")
