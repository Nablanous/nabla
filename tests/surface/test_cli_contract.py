"""CLI stderr 동결 계약(불변식 6) — rocket-designer 의 정규식으로 mock 런의 stderr 를 판다.

새 이벤트(node_state·handoff·node_output·artifact·approval_required)가 stderr 계약을 깨지
않는지, `--auto-approve` 와 human 노드의 기본 정지가 종료 코드를 지키는지 잰다.
"""
from __future__ import annotations

import json
import re

import pytest

from backend import cli, storage

from _teams import pipeline

# `~/rocket-designer-winport/server/nabla_bridge.py` 의 정규식 — 글자까지 같다(2026-08-11 실측)
_RE_NODE_START = re.compile(r"^▸\s+(\S+)\s+(?:시작|start)\b")
_RE_NODE_END = re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)")
_RE_LOOP = re.compile(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")


@pytest.mark.parametrize(("argv", "text"), [
    (["--version"], "nabla "),
    (["--v"], "nabla "),
    (["--help"], "usage: nabla"),
    (["-h"], "usage: nabla"),
    (["--no-motion", "run", "--help"], "usage: nabla run"),
    (["memory", "graph", "--help"], "usage: nabla memory graph"),
])
def test_cli_information_needs_no_data_root(tmp_path, monkeypatch, capsys, argv, text):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(cli, "load_env", lambda: pytest.fail("unexpected initialization"))
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    result = capsys.readouterr()
    assert stop.value.code == 0 and result.out.startswith(text) and not result.err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("argv", [
    ["--he", "run"],
    ["--hel", "projects", "list"],
    ["-hh", "list"],
    ["--no-motion", "--h", "tasks"],
    ["--p", "-hhh", "memory"],
])
def test_abbreviated_root_help_lists_every_command_without_initialization(argv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_env", lambda: pytest.fail("unexpected initialization"))
    expected = cli._build_parser().format_help()
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    result = capsys.readouterr()
    assert stop.value.code == 0 and not result.err
    assert result.out == expected


def test_real_commands_still_require_the_registry_even_with_literal_help(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    for argv in (["list"], ["run", "sample", "--", "--help"], ["db", "status", "--help"]):
        assert cli.main(argv) == 2
        assert "registry not found" in capsys.readouterr().err


def test_cli_builds_only_the_selected_command(monkeypatch, capsys):
    monkeypatch.setitem(cli._COMMANDS, "memory", lambda sub: pytest.fail("unrelated parser built"))
    for argv in (["--version"], ["--no-motion", "projects", "list", "--help"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(argv)
        assert stop.value.code == 0
    assert "usage: nabla projects list" in capsys.readouterr().out


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    return tmp_path


def _write(tmp_path, struct):
    p = tmp_path / "team.json"
    p.write_text(json.dumps(struct, ensure_ascii=False), encoding="utf-8")
    return str(p)


def _pipeline():
    """검증 루프가 든 3노드 팀 — thinker → worker → verifier, 되돌림 verifier → worker(`output.verdict != 'pass'`).
    출하 프리셋은 없어졌다(2026-10-11). 같은 모양을 인라인으로 짓는다(`tests/_teams.py`, rubric 없음). mock 기본 응답에서 verifier
    가 1회차 fail · 2회차 pass 라 시작 줄 5 · 끝 줄 5 · 루프 줄 1 이 나온다."""
    team = pipeline()
    assert any(e.get("condition") and e.get("max_iterations") for e in team["graph"]["edges"]), "루프 엣지가 없다"
    return team


def test_stderr_lines_match_rocket_designer_regexes(isolated, capsys):
    code = cli.main(["run", _write(isolated, _pipeline()), "q", "--mock", "--json"])
    err = capsys.readouterr()
    assert code == 0, err.err
    lines = err.err.splitlines()
    starts = [ln for ln in lines if _RE_NODE_START.match(ln)]
    ends = [ln for ln in lines if _RE_NODE_END.match(ln)]
    loops = [ln for ln in lines if _RE_LOOP.match(ln)]
    assert len(starts) >= 3 and len(ends) >= 3 and loops, "\n".join(lines)
    # ✓/✗ 다음 토큰은 status 그 자체다 — 프리플라이트 `✗ Validation error:` 와 갈리는 계약
    for ln in ends:
        assert _RE_NODE_END.match(ln).group(2) in ("ok", "failed", "timeout", "parse_error", "stopped")
    # stdout 은 run.json 통째 — rocket-designer 가 그대로 파싱한다
    run = json.loads(err.out)
    assert run["run_id"] and run["schema"] == 2 and run["status"] == "completed"
    # 새 이벤트는 stderr 계약에 안 섞인다
    assert not any(ln.startswith(("node_state", "handoff", "node_output")) for ln in lines)


def test_a_workspace_without_git_is_a_refusal_line_not_a_node_line(isolated, capsys, monkeypatch):
    """S19 — git 이 없는 기계의 `nabla run --workspace` 는 traceback · 종료 1 이 아니라 이미 있는 사전 거절 갈래(`✗ …` 한 줄 · 종료
    2)로 끝난다. 그 줄의 둘째 낱말(`folder`)은 상태 어휘가 아니라 rocket-designer 의 노드 정규식에 걸리지 않고, stdout(run.json 자리)은
    비어 있다. 진짜 git 은 띄우지 않는다 — argv[0] 이 `git` 인 호출만 실행 파일 없음으로 바꾼다."""
    import subprocess

    from backend import workspace

    real = subprocess.run

    def no_git(argv, *args, **kwargs):
        if list(argv)[:1] == ["git"]:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(workspace.subprocess, "run", no_git)
    folder = isolated / "work"
    folder.mkdir()
    struct = {"meta": {"id": "ws", "name": "ws", "status": "draft"},
              "graph": {"nodes": [{"id": "solver", "model": {"id": "claude-code"}, "role_prompt": "do"}],
                        "edges": [], "final_output": "solver"},
              "policy": {"workspace": "optional"}}
    code = cli.main(["run", _write(isolated, struct), "q", "--mock", "--workspace", str(folder), "--json"])
    err = capsys.readouterr()
    assert code == 2, err.err
    assert err.out == ""
    lines = err.err.splitlines()
    assert f"✗ {workspace.GIT_MISSING_REFUSAL}" in lines
    assert not any(_RE_NODE_END.match(ln) or _RE_NODE_START.match(ln) for ln in lines), lines


@pytest.mark.parametrize("tag", ["del", "nabla"])
def test_resuming_an_assistant_run_without_an_assistant_is_a_refusal_line(isolated, capsys, monkeypatch, tag):
    """설계 어시스턴트가 없는 설치(`NO_ASSISTANT`, D647)의 `nabla resume` — 꼬리표(`platform_agent`)가 있는 옛 run 은 러너에 닿기 전에 이음매의
    거절 문구로 `✗ …` 한 줄 · 종료 2 다. 그 줄은 rocket-designer 의 노드 정규식에 걸리지 않고(불변식 6), stdout 은 비며, run.json 은 그대로다
    (불변식 5). 공급자는 기본값으로 바꿔 끼운다 — Del 모듈을 부르지 않는다."""
    from backend import design_assistant

    monkeypatch.setattr(design_assistant, "_impl", design_assistant.NO_ASSISTANT)
    started = []

    async def _execute(*args, **kwargs):
        started.append(args)
        return 0

    monkeypatch.setattr(cli, "_execute", _execute)
    run_id = "abcdef123456"
    folder = isolated / "runs" / "2026-11-04" / f"run_{run_id}"
    folder.mkdir(parents=True)
    struct = {"meta": {"id": "solo", "name": "solo", "status": "draft"},
              "graph": {"nodes": [{"id": "solo", "model": {"id": "claude-code"}, "role_prompt": "design"}], "edges": [], "final_output": "solo"}}
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "status": "failed", "structure": struct, "query": "design a reviewer",
                                                 "mode": "chat", "source": "chat", "platform_agent": tag}), encoding="utf-8")
    before = (folder / "run.json").read_bytes()
    code = cli.main(["resume", run_id])
    err = capsys.readouterr()
    assert code == 2, err.err
    assert err.out == "" and started == []
    lines = err.err.splitlines()
    assert f"✗ {design_assistant.NO_RESUME}" in lines, lines
    assert not any(rx.match(ln) for rx in (_RE_NODE_START, _RE_NODE_END, _RE_LOOP) for ln in lines), lines
    assert (folder / "run.json").read_bytes() == before


def _gated():
    return {
        "meta": {"id": "gated", "name": "gated", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "plan"},
                {"id": "gate", "kind": "human", "prompt": "ok?"},
                {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "do"},
            ],
            "edges": [
                {"from": "planner", "to": "gate", "transfer": {"mode": "relay"}},
                {"from": "gate", "to": "impl", "transfer": {"mode": "relay"}},
            ],
            "parallel_groups": [], "final_output": "impl",
        },
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


def test_human_node_stops_by_default_and_auto_approve_completes(isolated, capsys):
    path = _write(isolated, _gated())
    code = cli.main(["run", path, "q", "--mock", "--json"])
    err = capsys.readouterr()
    assert code == 1
    assert "awaiting input" in err.err
    assert json.loads(err.out)["status"] == "stopped"

    code2 = cli.main(["run", path, "q", "--mock", "--json", "--auto-approve"])
    err2 = capsys.readouterr()
    assert code2 == 0, err2.err
    run = json.loads(err2.out)
    assert run["status"] == "completed"
    assert any(_RE_NODE_END.match(ln) and "gate ok" in ln for ln in err2.err.splitlines())


def test_a_human_rejection_prints_an_ok_line_with_the_decision(isolated, capsys, monkeypatch):
    """사람의 거절은 결정이다(D121) — 노드 줄은 `✗ gate failed — rejected: …` 가 아니라 `✓ gate ok — rejected: …` 다.
    rocket-designer 정규식은 status 뒤 공백까지만 보므로 결정 꼬리가 계약을 깨지 않는다. 받아 가는 조건이 없는 거절이라 run 은
    stopped · 종료 코드 1 이다. CLI 의 사람 정책은 stop·auto_approve 둘뿐이라(거절할 길이 없다) 사람의 답을 바꿔 끼운다."""
    from backend.executor.team_runner import TeamRunner

    async def _reject(self, nid, iteration, ask, make_context, **extra):
        return False, "numbers wrong"

    monkeypatch.setattr(TeamRunner, "_await_human", _reject)
    code = cli.main(["run", _write(isolated, _gated()), "q", "--mock", "--json"])
    err = capsys.readouterr()
    assert code == 1
    line = next(ln for ln in err.err.splitlines() if ln.startswith(("✓ gate", "✗ gate")))
    m = _RE_NODE_END.match(line)
    assert m and m.group(1) == "gate" and m.group(2) == "ok", line
    assert line == "✓ gate ok — rejected: numbers wrong"
    run = json.loads(err.out)
    assert run["status"] == "stopped"
    assert run["node_states"]["gate"]["reason"] == "rejected"
    assert not any(e["node"] == "impl" for e in run["node_executions"])


def test_mock_decision_runs_the_yes_branch_without_a_tool(isolated, monkeypatch, capsys):
    from _m2_helpers import edge, node, registry_with_claude, team
    from backend import studio_tools

    def forbidden(*args, **kwargs):
        pytest.fail("mock must not read or call a saved tool")

    monkeypatch.setattr(studio_tools, "read", forbidden)
    monkeypatch.setattr(studio_tools, "call", forbidden)
    registry = registry_with_claude(isolated / "with-claude")
    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    spec = {"tool": "bug", "version": "a" * 64, "input": "query"}
    first = node("triage", agent_ref="claude", output_contract="structured_json", decision=spec)
    plan = team([first, node("fix")], [edge("triage", "fix", condition="output.route == 'yes'")], "fix")
    code = cli.main(["run", _write(isolated, plan), "q", "--mock", "--json"])
    result = capsys.readouterr()
    assert code == 0, result.err
    run = json.loads(result.out)
    check, fix = run["node_executions"]
    assert check["output_parsed"] == {"route": "yes"} and fix["node"] == "fix"
    assert check["decision"]["mock"] is True and not run.get("decision_steps")
