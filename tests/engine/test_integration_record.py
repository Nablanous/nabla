"""run 끝의 통합 기록(D619) - 노드 worktree 들의 병합 시험(`integration.merge`)과 노드가 보고한 시험 결과(`integration.tests`).

임시 레포에서 실제 `git worktree add` · `git merge-tree` 를 돈다. 앞 절은 `backend.integration_check` 를 직접, 뒤 절은 실제 러너(mock 어댑터가 노드의 cwd 에
파일을 쓴다)로 run.json 에 기록이 서고 Tasks 상세(`task_board._code`)가 그것을 읽는 데까지 잰다. 병합 시험은 ref · 노드의 색인 · 작업 트리를 바꾸지 않는다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from backend import integration_check, task_board
from backend.workspace import add_worktree, prepare_workspace

from _m2_helpers import edge, node, run, team


def git(path: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    git(r.parent, "init", "-q", str(r))
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    (r / "app.py").write_text("def answer():\n    return 1\n", encoding="utf-8")
    (r / "notes.md").write_text("notes\n", encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


def worktrees(repo: Path, tmp_path: Path, *nodes: str) -> tuple[dict[str, str], dict[str, str]]:
    paths, bases = {}, {}
    for nid in nodes:
        wt = add_worktree(repo, tmp_path / "run", "r1", nid)
        paths[nid] = str(wt)
        bases[nid] = git(wt, "rev-parse", "HEAD").strip()
    return paths, bases


def state_of(repo: Path, wts: dict[str, str]) -> tuple:
    """ref · 각 worktree 의 색인 · 작업 트리 상태 - 병합 시험 전후가 같아야 한다."""
    return (git(repo, "for-each-ref"), git(repo, "worktree", "list", "--porcelain"),
            tuple(git(Path(p), "status", "--porcelain", "--untracked-files=all") for p in wts.values()),
            tuple(git(Path(p), "ls-files", "-s") for p in wts.values()))


def test_two_worktrees_that_change_the_same_lines_record_the_conflict_without_touching_the_repo(repo, tmp_path):
    wts, bases = worktrees(repo, tmp_path, "builder", "fixer")
    Path(wts["builder"], "app.py").write_text("def answer():\n    return 2\n", encoding="utf-8")          # 커밋하지 않은 변경
    fixer = Path(wts["fixer"])
    (fixer / "app.py").write_text("def answer():\n    return 3\n", encoding="utf-8")
    git(fixer, "commit", "-qam", "fixer's change")                                                      # 커밋한 변경
    before = state_of(repo, wts)
    merge = integration_check.merge_check(repo, wts, bases, ["builder", "fixer"])
    assert merge == {"state": "conflicts", "conflicts": ["app.py"], "nodes": ["builder", "fixer"],
                     "pairs": [{"node": "fixer", "with": ["builder"], "files": ["app.py"]}]}
    assert state_of(repo, wts) == before


def test_changes_to_different_files_merge_clean_including_new_and_deleted_files(repo, tmp_path):
    wts, bases = worktrees(repo, tmp_path, "a", "b", "c")
    Path(wts["a"], "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    Path(wts["b"], "tests_new.py").write_text("def test_answer():\n    assert True\n", encoding="utf-8")   # 추적 안 되는 새 파일
    Path(wts["c"], "notes.md").unlink()                                                                   # 지움
    before = state_of(repo, wts)
    merge = integration_check.merge_check(repo, wts, bases, ["a", "b", "c"])
    assert merge == {"state": "clean", "conflicts": [], "nodes": ["a", "b", "c"], "pairs": []}
    assert state_of(repo, wts) == before


def test_a_conflicting_node_is_left_out_and_the_next_one_is_still_checked(repo, tmp_path):
    wts, bases = worktrees(repo, tmp_path, "a", "b", "c")
    Path(wts["a"], "app.py").write_text("def answer():\n    return 2\n", encoding="utf-8")
    Path(wts["b"], "app.py").write_text("def answer():\n    return 3\n", encoding="utf-8")
    Path(wts["c"], "notes.md").write_text("notes\nmore\n", encoding="utf-8")
    merge = integration_check.merge_check(repo, wts, bases, ["a", "b", "c"])
    assert merge["state"] == "conflicts" and merge["conflicts"] == ["app.py"]
    assert merge["pairs"] == [{"node": "b", "with": ["a"], "files": ["app.py"]}]                       # c 는 a 와 깨끗이 합쳐졌다


def test_fewer_than_two_changed_worktrees_is_nothing_to_integrate(repo, tmp_path):
    wts, bases = worktrees(repo, tmp_path, "a", "b")
    assert integration_check.merge_check(repo, wts, bases, ["a", "b"]) is None                           # 아무도 안 바꿨다
    Path(wts["a"], "app.py").write_text("x\n", encoding="utf-8")
    assert integration_check.merge_check(repo, wts, bases, ["a", "b"]) is None                           # 하나만 바꿨다
    assert integration_check.merge_check(repo, {"a": wts["a"], "gone": str(tmp_path / "nope")}, bases, ["a", "gone"]) is None


def test_a_broken_checkout_says_it_was_not_checked(repo, tmp_path):
    wts, bases = worktrees(repo, tmp_path, "a", "b")
    Path(wts["a"], "app.py").write_text("x\n", encoding="utf-8")
    Path(wts["b"], "notes.md").write_text("y\n", encoding="utf-8")
    not_git = tmp_path / "plain"
    not_git.mkdir()
    merge = integration_check.merge_check(not_git, wts, bases, ["a", "b"])                               # 합칠 저장소가 git 이 아니다
    assert merge == {"state": "not_checked", "conflicts": [], "reason": "git_failed"}


def test_test_results_come_from_what_nodes_reported_and_the_last_run_of_each_node_counts():
    executions = [
        {"node": "tester", "output_parsed": {"tests": {"state": "failed", "failed": ["test_old"]}}},
        {"node": "tester", "output_parsed": {"tests": {"state": "failed", "failed": ["test_login", "test_login", " "]}}},
        {"node": "e2e", "output_parsed": {"tests": {"state": "passed", "failed": []}}},
        {"node": "writer", "output_parsed": {"text": "no tests here"}},
        {"node": "odd", "output_parsed": {"tests": {"state": "flaky"}}},
        {"node": "prose", "output_parsed": "tests failed"},
    ]
    assert integration_check.tests_from(executions) == {"state": "failed", "failed": ["test_login"], "nodes": ["tester", "e2e"]}
    assert integration_check.tests_from(executions[2:3]) == {"state": "passed", "failed": [], "nodes": ["e2e"]}
    assert integration_check.tests_from(executions[3:]) is None
    assert integration_check.record(repo=None, worktrees={}, bases={}, order=[], executions=executions[3:]) is None


# ── 실제 러너 ────────────────────────────────────────────────────────────────
def _writer(edits: dict[str, tuple[str, str]], reports: dict[str, dict] | None = None):
    """노드 id → (파일, 내용) 을 그 노드의 cwd 에 쓰는 mock 어댑터. `reports` 는 노드가 JSON 으로 낼 시험 결과다."""
    from backend.executor.adapters.base import AdapterResult
    from backend.executor.adapters.mock import MockAdapter

    class Writer(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            nid = node_spec["id"]
            if nid in edits:
                name, body = edits[nid]
                Path(workspace_dir, name).write_text(body, encoding="utf-8")
            if reports and nid in reports:
                text = json.dumps({"summary": "ran the tests", "tests": reports[nid]})
                return AdapterResult(text=text, duration=0.001, raw=text, ok=True)
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    return lambda entry: Writer(entry)


def test_a_team_whose_worktree_nodes_clash_writes_the_conflict_into_run_json_and_the_task_detail_shows_it(repo, tmp_path):
    a = node("builder", workspace={"mode": "worktree"})
    b = node("fixer", workspace={"mode": "worktree"})
    c = node("tester", output_contract="structured_json")
    s = team([a, b, c], [edge("builder", "tester"), edge("fixer", "tester")], "tester", policy={"workspace": "optional"})
    prepare_workspace(repo, "r1", branch=False)
    factory = _writer({"builder": ("app.py", "def answer():\n    return 2\n"), "fixer": ("app.py", "def answer():\n    return 3\n")},
                      {"tester": {"state": "failed", "failed": ["test_answer"]}})
    out, _ = run(s, tmp_path / "runs", factory=factory, workspace=repo)
    assert out["status"] == "completed"
    merge = out["integration"]["merge"]
    assert merge["state"] == "conflicts" and merge["conflicts"] == ["app.py"] and merge["nodes"] == ["builder", "fixer"]
    assert out["integration"]["tests"] == {"state": "failed", "failed": ["test_answer"], "nodes": ["tester"]}
    on_disk = json.loads(Path(out["run_dir"], "run.json").read_text(encoding="utf-8"))
    assert on_disk["integration"] == out["integration"]
    code = task_board._code(on_disk, [])                    # Tasks 상세의 Code (b) 칸 - 소비자가 이 기록을 그대로 읽는다
    assert code is not None and code["integration"]["merge"]["conflicts"] == ["app.py"]
    assert code["integration"]["tests"]["failed"] == ["test_answer"]


def test_a_run_without_worktrees_or_reports_has_no_integration_key(repo, tmp_path):
    s = team([node("solo")], [], "solo", policy={"workspace": "optional"})
    prepare_workspace(repo, "r2", branch=False)
    out, _ = run(s, tmp_path / "runs", factory=_writer({}), workspace=repo)
    assert out["status"] == "completed" and "integration" not in out
