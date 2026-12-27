"""`nabla run` · `nabla resume` 의 실행 뒤 작업 폴더 diff 가 실패해도 stdout 의 run.json 과 종료 코드는 그대로다(불변식 6).

run 이 끝난 뒤 변경 요약을 뜨는 `workspace_diff` 는 git 을 띄운다 - 30초 시간 초과(`subprocess.TimeoutExpired`)나 OS 오류가 날 수 있다.
그 호출이 예외 처리 밖에 있던 때는 방금 끝난 run 의 `--json` 출력이 통째로 사라지고 traceback · 종료 1 이 났다. 종료 코드가 run 의 결과가
아니라 diff 의 사고를 말하게 되므로, 완료된 run(0)과 멈춘 run(1)을 둘 다 잰다. 진짜 git 은 띄우지 않는다 - 작업 폴더 준비와 diff 를 바꿔 끼운다.
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from backend import cli, storage, workspace

# `tests/surface/test_cli_contract.py` 와 같은 rocket-designer 의 정규식 - 실패 안내 줄이 노드 줄로 읽히지 않는지 본다
_RE_NODE_START = re.compile(r"^▸\s+(\S+)\s+(?:시작|start)\b")
_RE_NODE_END = re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)")
_RE_LOOP = re.compile(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")

FAILURES = {
    "timeout": lambda: subprocess.TimeoutExpired(cmd=["git", "status", "--porcelain"], timeout=30),
    "os_error": lambda: PermissionError(13, "Access is denied"),
    "other": lambda: RuntimeError("git answered with something unexpected"),
}


def _solo() -> dict:
    return {"meta": {"id": "ws", "name": "ws", "status": "draft"},
            "graph": {"nodes": [{"id": "solver", "model": {"id": "claude-code"}, "role_prompt": "do"}],
                      "edges": [], "final_output": "solver"},
            "policy": {"workspace": "optional"}}


def _gated() -> dict:
    return {"meta": {"id": "gated", "name": "gated", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "plan"},
                                {"id": "gate", "kind": "human", "prompt": "ok?"},
                                {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "do"}],
                      "edges": [{"from": "planner", "to": "gate", "transfer": {"mode": "relay"}},
                                {"from": "gate", "to": "impl", "transfer": {"mode": "relay"}}],
                      "parallel_groups": [], "final_output": "impl"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0, "workspace": "optional"}}


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    folder = tmp_path / "work"
    folder.mkdir()

    def setup(struct, workspace_arg, run_id, *, branch=True, resume=False):
        # git 저장소 검증 · 브랜치 생성 없이 그 폴더를 작업 폴더로 준다 - 재개는 진짜 함수와 같은 메타다
        return folder, ({"path": str(folder), "resumed": True} if resume else {"path": str(folder), "run_branch": None})

    monkeypatch.setattr(workspace, "setup_run_workspace", setup)
    return tmp_path


def _write(tmp_path, struct) -> str:
    path = tmp_path / "team.json"
    path.write_text(json.dumps(struct, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _break_diff(monkeypatch, kind: str) -> list:
    """run 이 끝난 뒤의 diff 만 실패하게 한다 - 도는 동안 노드가 뜨는 diff 는 빈 요약으로 답한다(그쪽은 러너가 따로 접는다)."""
    from backend.executor.team_runner import TeamRunner

    calls: list = []
    state = {"finished": False}
    real_run = TeamRunner.run

    async def run(self):
        state["finished"] = False
        try:
            return await real_run(self)
        finally:
            state["finished"] = True

    def diff(path):
        if not state["finished"]:
            return {"changed_files": [], "diff_stat": ""}
        calls.append(path)
        raise FAILURES[kind]()

    monkeypatch.setattr(TeamRunner, "run", run)
    monkeypatch.setattr(workspace, "workspace_diff", diff)
    return calls


def _assert_no_crash(err: str) -> list[str]:
    lines = err.splitlines()
    assert "Traceback" not in err, err
    notes = [ln for ln in lines if ln.startswith("⚠ Could not read the workspace changes")]
    assert len(notes) == 1, lines
    # 안내 줄은 노드 줄 · 루프 줄로 읽히지 않는다(동결된 stderr 계약)
    assert not any(rx.match(notes[0]) for rx in (_RE_NODE_START, _RE_NODE_END, _RE_LOOP))
    return lines


@pytest.mark.parametrize("kind", sorted(FAILURES))
def test_a_failed_workspace_diff_keeps_the_json_and_exit_code_of_a_completed_run(isolated, capsys, monkeypatch, kind):
    calls = _break_diff(monkeypatch, kind)
    code = cli.main(["run", _write(isolated, _solo()), "q", "--mock", "--json", "--workspace", str(isolated / "work"), "--no-branch"])
    out = capsys.readouterr()
    assert code == 0, out.err
    assert calls, "the post-run diff was never asked for"
    lines = _assert_no_crash(out.err)
    assert any(_RE_NODE_END.match(ln) and _RE_NODE_END.match(ln).group(2) == "ok" for ln in lines), lines
    run = json.loads(out.out)
    assert run["run_id"] and run["schema"] == 2 and run["status"] == "completed"
    # 변경 요약은 지어내지 않는다 - 서버(`local_exec_host`)와 같은 `diff_error` 한 칸이고, 준비 단계의 메타는 그대로다
    ws = run["workspace"]
    assert ws["path"] == str(isolated / "work")
    assert ws["diff_error"].startswith(type(FAILURES[kind]()).__name__ + ":") and len(ws["diff_error"]) <= 300
    assert "changed_files" not in ws and "diff_stat" not in ws
    # 디스크의 run.json 도 같은 것을 든다
    assert storage.get_run(run["run_id"])["workspace"] == ws


def test_a_failed_workspace_diff_keeps_the_exit_code_of_a_stopped_run_and_of_its_resume(isolated, capsys, monkeypatch):
    """멈춘 run 은 종료 1 · `stopped` 그대로이고, 그 run 을 잇는 `nabla resume --json` 도 diff 가 또 실패해도 종료 0 · `completed` 다."""
    _break_diff(monkeypatch, "timeout")
    code = cli.main(["run", _write(isolated, _gated()), "q", "--mock", "--json", "--workspace", str(isolated / "work"), "--no-branch"])
    out = capsys.readouterr()
    assert code == 1, out.err
    _assert_no_crash(out.err)
    stopped = json.loads(out.out)
    assert stopped["status"] == "stopped" and stopped["workspace"]["diff_error"].startswith("TimeoutExpired:")

    code = cli.main(["resume", stopped["run_id"], "--mock", "--json", "--auto-approve"])
    out = capsys.readouterr()
    assert code == 0, out.err
    _assert_no_crash(out.err)
    resumed = json.loads(out.out)
    assert resumed["status"] == "completed"
    assert resumed["workspace"]["path"] == str(isolated / "work") and resumed["workspace"]["resumed"] is True
    assert resumed["workspace"]["diff_error"].startswith("TimeoutExpired:")


def test_a_working_workspace_diff_is_recorded_as_before(isolated, capsys, monkeypatch):
    """성공 경로는 그대로다 - 변경 요약 두 칸이 서고 `diff_error` 는 없다."""
    monkeypatch.setattr(workspace, "workspace_diff", lambda path: {"changed_files": ["a.py"], "diff_stat": " a.py | 1 +"})
    code = cli.main(["run", _write(isolated, _solo()), "q", "--mock", "--json", "--workspace", str(isolated / "work"), "--no-branch"])
    out = capsys.readouterr()
    assert code == 0, out.err
    run = json.loads(out.out)
    assert run["workspace"] == {"path": str(isolated / "work"), "run_branch": None, "changed_files": ["a.py"], "diff_stat": " a.py | 1 +"}
    assert "📄 Changed files: a.py" in out.err.splitlines()
    assert "⚠" not in out.err
