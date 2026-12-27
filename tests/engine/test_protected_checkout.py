"""run 은 Nabla 자기 체크아웃의 브랜치를 바꾸지 않는다(D625) - 2026-11-11 09:46 KST, run 넷이 메인 체크아웃을 `nabla/run_*` 로 차례로 바꾼 사고의 회귀 시험.

임시 레포 · 실제 `git worktree add` 로 잰다(이 저장소의 체크아웃은 건드리지 않는다). "자기 체크아웃" 은 이 프로세스의 코드 뿌리와 데이터 뿌리가 든 작업 트리,
그리고 각 저장소의 메인 worktree 다 - 그 저장소의 다른 worktree 와 상관없는 저장소는 예전처럼 run 브랜치를 받는다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from backend import storage, workspace

from _surface_helpers import client_for, make_surface_app, until_done


def git(path: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """메인 체크아웃 하나(`main`)와 그 linked worktree 하나(`linked`)."""
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "dev")
    git(main, "config", "user.email", "t@t")
    git(main, "config", "user.name", "t")
    (main / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (main / "backend").mkdir()
    (main / "backend" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "init")
    git(main, "worktree", "add", "-q", "-b", "feature", str(tmp_path / "linked"))
    return main


@pytest.fixture
def anchors(monkeypatch, tmp_path):
    """코드 뿌리 · 데이터 뿌리를 시험이 정한다 - 기본은 둘 다 git 밖이다."""
    plain = tmp_path / "plain"
    plain.mkdir()
    state = {"code": plain, "data": plain}
    monkeypatch.setattr(workspace, "_code_root", lambda: state["code"])
    monkeypatch.setattr(storage, "root", lambda: state["data"])
    return state


def branch_of(path: Path) -> str:
    return git(path, "rev-parse", "--abbrev-ref", "HEAD")


def run_branches(path: Path) -> str:
    return git(path, "branch", "--list", "nabla/run_*")


def test_a_run_in_the_checkout_nabla_runs_from_does_not_switch_its_branch(repo, anchors):
    anchors["code"] = repo
    meta = workspace.prepare_workspace(repo, "r1")
    assert branch_of(repo) == "dev" and run_branches(repo) == ""
    assert meta["run_branch"] is None and meta["run_branch_skipped"] == workspace.PROTECTED_CHECKOUT
    assert meta["branch_note"] == workspace.PROTECTED_NOTE and meta["branch_before"] == "dev"
    # 하위 폴더도 같은 작업 트리다
    workspace.prepare_workspace(repo / "backend", "r2")
    assert branch_of(repo) == "dev" and run_branches(repo) == ""


def test_a_worktree_of_nabla_protects_the_main_checkout_and_itself_but_other_worktrees_still_branch(repo, anchors, tmp_path):
    linked = tmp_path / "linked"
    anchors["code"] = linked                                       # 격리 인스턴스 - 코드는 worktree 에서 돈다
    workspace.prepare_workspace(repo, "r1")
    assert branch_of(repo) == "dev" and run_branches(repo) == ""   # 그 저장소의 메인 체크아웃은 지킨다
    workspace.prepare_workspace(linked, "r2")
    assert branch_of(linked) == "feature"                           # 자기 코드의 체크아웃도 지킨다
    other = tmp_path / "other-wt"
    git(repo, "worktree", "add", "-q", "-b", "scratch", str(other))
    meta = workspace.prepare_workspace(other, "r3")
    assert meta["run_branch"] == "nabla/run_r3" and branch_of(other) == "nabla/run_r3"
    assert "run_branch_skipped" not in meta


def test_the_data_root_checkout_is_protected_too(repo, anchors):
    anchors["data"] = repo / "backend"                              # 데이터 뿌리가 저장소 안 - 상주 서버의 꼴
    workspace.prepare_workspace(repo, "r1")
    assert branch_of(repo) == "dev" and run_branches(repo) == ""


def test_an_unrelated_repository_still_gets_its_run_branch_and_no_branch_means_no_branch(repo, anchors, tmp_path):
    meta = workspace.prepare_workspace(repo, "r1")                  # 코드 · 데이터 뿌리가 git 밖 - 사용자 레포
    assert meta["run_branch"] == "nabla/run_r1" and branch_of(repo) == "nabla/run_r1"
    git(repo, "checkout", "-q", "dev")
    anchors["code"] = repo
    meta = workspace.prepare_workspace(repo, "r2", branch=False)    # 옵트아웃은 까닭 칸 없이 그대로
    assert meta["run_branch"] is None and "run_branch_skipped" not in meta
    assert workspace.is_protected_checkout(tmp_path / "plain") is False


@pytest.mark.human_api
async def test_a_team_run_on_the_nabla_checkout_finishes_without_moving_its_head(repo, tmp_path, monkeypatch):
    app = make_surface_app(tmp_path / "data", monkeypatch)
    monkeypatch.setattr(workspace, "_code_root", lambda: repo)
    team = {"meta": {"id": "solo", "name": "solo", "version": 1, "status": "draft"},
             "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "look"}], "edges": [], "parallel_groups": [], "final_output": "a"},
             "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0, "workspace": "optional"}}
    before = (git(repo, "rev-parse", "HEAD"), branch_of(repo))
    async with client_for(app) as c:
        started = await c.post("/api/runs", json={"query": "q", "structure": team, "workspace": str(repo)})
        assert started.status_code == 200, started.text
        final = await until_done(c, started.json()["run_id"])
    assert final["status"] == "completed"
    assert (git(repo, "rev-parse", "HEAD"), branch_of(repo)) == before and run_branches(repo) == ""
    meta = final["workspace"]
    assert meta["run_branch"] is None and meta["run_branch_skipped"] == workspace.PROTECTED_CHECKOUT
    on_disk = json.loads(next((tmp_path / "data" / "runs").rglob("run.json")).read_text(encoding="utf-8"))
    assert on_disk["workspace"]["branch_note"] == workspace.PROTECTED_NOTE
