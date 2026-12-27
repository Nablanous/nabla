"""노드별 git worktree (D108 · M2) — 임시 레포에서 실제 `git worktree add` 를 돈다."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from backend.workspace import WorkspaceError, add_worktree, prepare_workspace

from _m2_helpers import edge, node, run, team


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "-C", str(r), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(r), "config", "user.name", "t"], check=True)
    (r / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(r), "commit", "-qm", "init"], check=True)
    return r


def test_add_worktree_creates_branch_and_dir(repo: Path, tmp_path: Path):
    run_dir = tmp_path / "run"
    wt = add_worktree(repo, run_dir, "abc123", "coder")
    assert wt.is_dir() and (wt / ".git").exists() and (wt / "README.md").is_file()
    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list", "nabla/abc123/coder"],
                              capture_output=True, text=True).stdout
    assert "nabla/abc123/coder" in branches
    assert add_worktree(repo, run_dir, "abc123", "coder") == wt      # 멱등


def test_add_worktree_refuses_non_repo(tmp_path: Path):
    with pytest.raises(WorkspaceError):
        add_worktree(tmp_path, tmp_path / "run", "x", "n")


def test_worktree_nodes_get_their_own_cwd_and_run_in_parallel(repo: Path, tmp_path: Path):
    seen_cwd: dict[str, str] = {}
    from backend.executor.adapters.mock import MockAdapter

    class Spy(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            seen_cwd[node_spec["id"]] = str(workspace_dir)
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    a = node("a", workspace={"mode": "worktree"})
    b = node("b", workspace={"mode": "worktree"})
    c = node("c")                                     # 공유 폴더
    s = team([a, b, c], [edge("a", "c"), edge("b", "c")], "c", policy={"workspace": "optional"})
    prepare_workspace(repo, "r1", branch=False)
    out, r = run(s, tmp_path / "runs", factory=lambda e: Spy(e), workspace=repo)
    assert out["status"] == "completed"
    assert set(out["worktrees"]) == {"a", "b"}
    assert Path(seen_cwd["a"]) == Path(out["worktrees"]["a"])
    assert Path(seen_cwd["b"]) == Path(out["worktrees"]["b"])
    assert Path(seen_cwd["c"]) == repo
    assert r._sem_for("a") is r._wt_sem and r._sem_for("c") is r.sem
    assert r.sem._value == 1                          # 공유 폴더는 여전히 순차(D16)
