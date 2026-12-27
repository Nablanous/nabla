"""`version.git_commit` 의 HEAD 읽기 - git 프로세스를 띄우지 않고 `.git` 의 파일을 직접 읽는다(보통 체크아웃 · worktree · 낱개 참조 · `packed-refs`).
모르는 꼴(reftable · 깨진 참조)은 `git rev-parse` 에 묻는다 - 그 길은 `test_health_identity.py` 가 잰다."""
from __future__ import annotations

import subprocess

import pytest

from backend import version

SHA_A = "0123456789abcdef0123456789abcdef01234567"
SHA_B = "89abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def fresh_commit(monkeypatch):
    version.git_commit.cache_clear()
    monkeypatch.setattr(version.subprocess, "run", lambda *a, **k: pytest.fail("git was run"))
    yield
    version.git_commit.cache_clear()


def _checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(version, "PYPROJECT", tmp_path / "pyproject.toml")
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    return git


def test_a_loose_branch_ref_is_read_without_git(tmp_path, monkeypatch):
    git = _checkout(tmp_path, monkeypatch)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    (git / "refs" / "heads" / "main").write_text(SHA_A + "\n", encoding="ascii")
    assert version.git_commit() == SHA_A[:8]


def test_a_packed_ref_and_a_detached_head_are_read_without_git(tmp_path, monkeypatch):
    git = _checkout(tmp_path, monkeypatch)
    (git / "HEAD").write_text("ref: refs/heads/topic/x\n", encoding="ascii")
    (git / "packed-refs").write_text(f"# pack-refs with: peeled fully-peeled sorted\n{SHA_B} refs/heads/other\n^{SHA_A}\n"
                                     f"{SHA_A} refs/heads/topic/x\n", encoding="ascii")
    assert version.git_commit() == SHA_A[:8]
    version.git_commit.cache_clear()
    (git / "HEAD").write_text(SHA_B + "\n", encoding="ascii")
    assert version.git_commit() == SHA_B[:8]


def test_a_worktree_reads_its_own_head_and_the_shared_refs(tmp_path, monkeypatch):
    common = tmp_path / "main" / ".git"
    (common / "refs" / "heads").mkdir(parents=True)
    (common / "refs" / "heads" / "feature").write_text(SHA_B + "\n", encoding="ascii")
    own = common / "worktrees" / "wt"
    own.mkdir(parents=True)
    (own / "HEAD").write_text("ref: refs/heads/feature\n", encoding="ascii")
    (own / "commondir").write_text("../..\n", encoding="ascii")
    tree = tmp_path / "wt"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {own}\n", encoding="utf-8")
    monkeypatch.setattr(version, "PYPROJECT", tree / "pyproject.toml")
    assert version.git_commit() == SHA_B[:8]


@pytest.mark.parametrize("head", [
    "ref: refs/heads/.invalid\n",
    "ref: refs/heads/missing\n",
    "not a ref\n",
    "ref: ../../outside\n",
    "ref: refs/heads\\..\\..\\outside\n",
    "ref: refs/C:/outside\n",
    "ref: refs/heads/main.lock\n",
])
def test_an_unknown_head_asks_git(tmp_path, monkeypatch, head):
    git = _checkout(tmp_path, monkeypatch)
    (tmp_path / "outside").write_text(SHA_B + "\n", encoding="ascii")
    (git / "HEAD").write_text(head, encoding="ascii")
    asked = []

    def run(argv, **kwargs):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0, SHA_A[:8] + "\n", "")

    monkeypatch.setattr(version.subprocess, "run", run)
    assert version.git_commit() == SHA_A[:8] and asked == [["git", "rev-parse", "--short=8", "HEAD"]]


def test_a_symlink_loop_falls_back_to_git(tmp_path, monkeypatch):
    """Python 3.12 의 `Path.resolve()` 가 심볼릭 링크 순환으로 `RuntimeError` 를 올려도 `git rev-parse` 폴백으로 넘긴다."""
    from pathlib import Path

    git = _checkout(tmp_path, monkeypatch)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    real_resolve = Path.resolve

    def looped_resolve(self, *args, **kwargs):
        if self.name == "main":
            raise RuntimeError("Symlink loop from main")
        return real_resolve(self, *args, **kwargs)

    asked = []
    monkeypatch.setattr(Path, "resolve", looped_resolve)
    monkeypatch.setattr(
        version.subprocess,
        "run",
        lambda argv, **kwargs: asked.append(argv) or subprocess.CompletedProcess(argv, 0, SHA_A[:8] + "\n", ""),
    )
    assert version.git_commit() == SHA_A[:8] and asked == [["git", "rev-parse", "--short=8", "HEAD"]]
