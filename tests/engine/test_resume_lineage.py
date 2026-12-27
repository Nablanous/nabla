"""재개의 재개(A → B → C)는 B 가 A 에서 복원만 한 노드도 이어받는다 (D19).

예전 결함: `_init_resume` 이 바로 앞 run(B)의 `node_executions` 만 읽었다. B 가 A 에서 호출 없이 복원한 노드는 B 의
실행 기록에 없으므로 C 는 그 노드를 "다시 돌 노드"로 세고, 그 하류까지 전부 무효화해 처음부터 다시 돌렸다.
조상 기록은 새 run 이 복원했다고 적은 노드만 가져온다 — 새 run 이 다시 돌렸거나 무효화한 노드의 옛 출력은 되살리지 않는다.
"""
from __future__ import annotations

import json

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team


def _calls(out):
    return [(e["node"], e["status"]) for e in out["node_executions"]]


def _chain():
    return team([node("a"), node("b"), node("c"), node("d")],
                 [edge("a", "b"), edge("b", "c"), edge("c", "d")], "d")


def _write_run(root, doc):
    d = root / "2026-11-01" / f"run_{doc['run_id']}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "run.json").write_text(json.dumps(doc), encoding="utf-8")


def _ok(nid, text="old"):
    return {"node": nid, "status": "ok", "iteration": 1, "output_raw": f"{text} {nid}"}


def test_a_resume_of_a_resume_keeps_what_the_first_run_finished(tmp_path):
    s = _chain()
    out_a, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, fail_nodes={"c"}))
    assert out_a["status"] == "failed"
    out_b, _ = run(s, tmp_path, resume_from=out_a, factory=lambda e: MockAdapter(e, fail_nodes={"d"}))
    assert out_b["status"] == "failed"
    assert [n for n, _ in _calls(out_b)] == ["c", "d"]
    out_c, r_c = run(s, tmp_path, resume_from=out_b)
    assert out_c["status"] == "completed"
    assert _calls(out_c) == [("d", "ok")], "B 가 A 에서 복원한 a · b 가 C 에서 다시 돌았다"
    assert r_c._resume_skip == {"a", "b", "c"}
    assert {n: st["reason"] for n, st in out_c["node_states"].items() if st["state"] == "skipped"} == {
        "a": "resume", "b": "resume", "c": "resume"}
    assert out_c["resumed_from"] == out_b["run_id"]


def test_a_node_the_newer_run_reran_is_not_restored_from_an_older_ancestor(tmp_path):
    # A 는 셋 다 ok 로 적었지만 B 는 a 만 복원하고 b 를 다시 돌리다 실패했다 — A 의 b · c 는 옛 입력에 대한 출력이다
    _write_run(tmp_path, {"run_id": "aaaa00000001", "node_executions": [_ok("a"), _ok("b"), _ok("c")],
                          "node_states": {}})
    prev = {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
            "node_executions": [{"node": "b", "status": "failed", "iteration": 1, "output_raw": ""}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"},
                            "b": {"state": "failed", "reason": None}}}
    out, r = run(_chain(), tmp_path, resume_from=prev)
    assert r._resume_skip == {"a"}
    assert [n for n, _ in _calls(out)] == ["b", "c", "d"]
    assert out["status"] == "completed"


def test_a_restored_node_carries_through_several_ancestors(tmp_path):
    _write_run(tmp_path, {"run_id": "aaaa00000001", "node_executions": [_ok("a"), {"node": "b", "status": "failed"}],
                          "node_states": {}})
    _write_run(tmp_path, {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
                          "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
                          "node_states": {"a": {"state": "skipped", "reason": "resume"}}})
    prev = {"run_id": "cccc00000003", "resumed_from": "bbbb00000002",
            "node_executions": [_ok("c"), {"node": "d", "status": "failed"}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"},
                            "b": {"state": "skipped", "reason": "resume"}}}
    out, r = run(_chain(), tmp_path, resume_from=prev)
    assert r._resume_skip == {"a", "b", "c"}
    assert _calls(out) == [("d", "ok")]
    assert r.outputs["a"].text == "old a", "A 의 출력이 아니라 다른 것이 복원됐다"


def test_an_ancestry_cycle_stops_without_looping(tmp_path):
    _write_run(tmp_path, {"run_id": "aaaa00000001", "resumed_from": "bbbb00000002",
                          "node_executions": [_ok("a")],
                          "node_states": {"a": {"state": "skipped", "reason": "resume"}}})
    prev = {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
            "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"}}}
    out, r = run(_chain(), tmp_path, resume_from=prev)
    assert r._resume_skip == {"a", "b"}
    assert out["status"] == "completed"


def test_a_missing_or_unreadable_ancestor_reruns_what_it_cannot_prove(tmp_path):
    bad = tmp_path / "2026-11-01" / "run_aaaa00000001"
    bad.mkdir(parents=True)
    (bad / "run.json").write_text("{not json", encoding="utf-8")
    for parent in ("aaaa00000001", "zzzz99999999", "../escape", None):
        prev = {"run_id": "bbbb00000002", "resumed_from": parent,
                "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
                "node_states": {"a": {"state": "skipped", "reason": "resume"}}}
        out, r = run(_chain(), tmp_path, resume_from=prev)
        # a 의 출력을 증명할 기록이 없다 — a 가 다시 돌고 그 하류도 다시 돈다
        assert "a" not in r._resume_skip
        assert [n for n, _ in _calls(out)] == ["a", "b", "c", "d"]
    assert (bad / "run.json").read_text(encoding="utf-8") == "{not json", "조상 파일을 고쳐 썼다(불변식 5)"


def test_a_legacy_run_without_node_states_does_not_reach_further_back(tmp_path):
    _write_run(tmp_path, {"run_id": "aaaa00000001", "node_executions": [_ok("a")]})
    prev = {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
            "node_executions": [_ok("b"), {"node": "c", "status": "failed"}]}
    out, r = run(_chain(), tmp_path, resume_from=prev)
    assert "a" not in r._resume_skip
    assert [n for n, _ in _calls(out)] == ["a", "b", "c", "d"]


def test_corrupt_ancestor_node_executions_type_does_not_crash_resume(tmp_path):
    _write_run(tmp_path, {"run_id": "aaaa00000001", "node_executions": 12345, "node_states": {}})
    prev = {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
            "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"}}}
    out, r = run(_chain(), tmp_path, resume_from=prev)
    assert "a" not in r._resume_skip
    assert [n for n, _ in _calls(out)] == ["a", "b", "c", "d"]
    assert out["status"] == "completed"


def test_ancestor_outside_runs_root_via_link_is_ignored(tmp_path):
    outside_root = tmp_path / "outside"
    outside_run = outside_root / "run_aaaa00000001"
    outside_run.mkdir(parents=True)
    (outside_run / "run.json").write_text(
        json.dumps({"run_id": "aaaa00000001", "node_executions": [_ok("a", "escaped")], "node_states": {}}),
        encoding="utf-8",
    )
    runs_root = tmp_path / "runs"
    link_parent = runs_root / "2026-11-01"
    link_parent.mkdir(parents=True)
    link_target = link_parent / "run_aaaa00000001"
    import os
    import sys
    try:
        os.symlink(outside_run, link_target, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        import _winapi
        _winapi.CreateJunction(str(outside_run), str(link_target))

    prev = {"run_id": "bbbb00000002", "resumed_from": "aaaa00000001",
            "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"}}}
    out, r = run(_chain(), runs_root, resume_from=prev)
    assert "a" not in r._resume_skip
    assert [n for n, _ in _calls(out)] == ["a", "b", "c", "d"]


def test_non_string_output_raw_in_ancestor_skips_restore_and_reruns(tmp_path):
    for bad_raw in (123, None):
        runs_root = tmp_path / ("int" if bad_raw is not None else "null")
        _write_run(
            runs_root,
            {
                "run_id": "aaaa00000001",
                "node_executions": [{"node": "a", "status": "ok", "iteration": 1, "output_raw": bad_raw}],
                "node_states": {},
            },
        )
        prev = {
            "run_id": "bbbb00000002",
            "resumed_from": "aaaa00000001",
            "node_executions": [_ok("b"), {"node": "c", "status": "failed"}],
            "node_states": {"a": {"state": "skipped", "reason": "resume"}},
        }
        out, r = run(_chain(), runs_root, resume_from=prev)
        assert "a" not in r._resume_skip
        assert [n for n, _ in _calls(out)] == ["a", "b", "c", "d"]
        assert out["status"] == "completed"


def test_invalid_iteration_in_parallel_group_ancestor_reruns_group(tmp_path):
    s = team(
        [node("p1"), node("p2"), node("after")],
        [edge("p1", "after"), edge("p2", "after")],
        "after",
        groups=[{"id": "g1", "nodes": ["p1", "p2"], "rounds": 1}],
    )
    for idx, bad_iter in enumerate(("invalid", 1.5, float("inf"), True, "9" * 4301)):
        runs_root = tmp_path / f"case_{idx}"
        _write_run(
            runs_root,
            {
                "run_id": "aaaa00000001",
                "node_executions": [
                    {"node": "p1", "status": "ok", "iteration": bad_iter, "output_raw": "old p1"},
                    _ok("p2"),
                ],
                "node_states": {},
            },
        )
        prev = {
            "run_id": "bbbb00000002",
            "resumed_from": "aaaa00000001",
            "node_executions": [{"node": "after", "status": "failed", "iteration": 1, "output_raw": ""}],
            "node_states": {
                "p1": {"state": "skipped", "reason": "resume"},
                "p2": {"state": "skipped", "reason": "resume"},
            },
        }
        out, r = run(s, runs_root, resume_from=prev)
        assert "p1" not in r._resume_skip and "p2" not in r._resume_skip
        assert set(n for n, _ in _calls(out)) == {"p1", "p2", "after"}
        assert out["status"] == "completed"


def test_real_git_worktree_is_reused_and_changes_propagated_across_resume(tmp_path):
    """일반(비보호) 팀에서 실제 git worktree 가 재개 시 새 폴더로 갈라지지 않고 작업 내용과 변경 요약이 이어진다."""
    import asyncio
    import subprocess
    from pathlib import Path
    from backend.executor.adapters.base import Adapter, AdapterResult
    from backend.executor.team_runner import TeamRunner

    repo = tmp_path / "repo"
    repo.mkdir()
    git_env = {**__import__("os").environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    (repo / "src").mkdir()
    (repo / "src" / "hello.txt").write_text("v0\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, env=git_env, check=True, capture_output=True)

    # 보호 대상(평가자/루프/verification_baseline)이 전혀 없는 일반 2노드 팀
    s = {
        "meta": {"id": "plain_wt_team", "name": "Plain WT Team", "status": "verified"},
        "policy": {"workspace": "optional", "on_node_failure": "abort", "retry_per_node": 0, "max_parallel": 1},
        "graph": {
            "nodes": [
                {
                    "id": "worker", "kind": "agent", "model": {"id": "mock"},
                    "role_prompt": "Role: WORKER", "output_contract": "prose",
                    "workspace": {"mode": "worktree"},
                },
                {
                    "id": "summarizer", "kind": "agent", "model": {"id": "mock"},
                    "role_prompt": "Role: SUMMARIZER", "output_contract": "prose",
                },
            ],
            "edges": [{"from": "worker", "to": "summarizer", "transfer": {"mode": "relay"}}],
            "final_output": "summarizer",
        },
    }
    models = [{"id": "mock", "name": "Mock", "interface": "api", "provider": "mock",
               "submodels": ["m"], "default_submodel": "m", "available": True,
               "agentic": False, "supports_session": False, "pricing": None}]

    class _WtAdapter(Adapter):
        spends_money = False

        def __init__(self, handler):
            super().__init__(models[0])
            self._handler = handler
            self.seen: list[tuple[str, str, str]] = []

        async def call(self, prompt: str, node_spec, workspace_dir: Path, **_kw) -> AdapterResult:
            who = str(node_spec.get("id") or "")
            self.seen.append((who, str(workspace_dir or ""), prompt))
            return self._handler(who, Path(workspace_dir) if workspace_dir else None, prompt)

    runs_root = tmp_path / "runs"
    reg_dir = tmp_path / "reg"
    reg_dir.mkdir()

    # 1) Case A: worker 가 실제 git worktree 에서 파일을 고치고 성공, summarizer 실패 -> 재개 시 worktree 경로와 git diff 가 하류에 이어진다
    def h1(who, cwd, _prompt):
        if who == "worker":
            (cwd / "src" / "hello.txt").write_text("v1 from worktree\n", encoding="utf-8")
            return AdapterResult(text="worker done", duration=0.01)
        return AdapterResult(text="", status="failed", error="summarizer transient failure", duration=0.01)

    a1 = _WtAdapter(h1)
    r1 = TeamRunner(s, "Worktree continuity", registry_dir=reg_dir, runs_root=runs_root,
                    adapter_factory=lambda _m: a1, models=models, mode="manual", workspace=repo)
    res1 = asyncio.run(r1.run())
    assert res1["status"] == "failed"
    assert res1.get("verification_baseline") is None
    wt1 = res1["worktrees"]["worker"]
    assert Path(wt1).is_dir() and Path(wt1).resolve() != repo.resolve()

    a2 = _WtAdapter(lambda _who, _cwd, _p: AdapterResult(text="summary ok", duration=0.01))
    r2 = TeamRunner(s, "Worktree continuity", registry_dir=reg_dir, runs_root=runs_root,
                    adapter_factory=lambda _m: a2, models=models, mode="manual", workspace=repo, resume_from=res1)
    res2 = asyncio.run(r2.run())
    assert res2["status"] == "completed"
    assert res2["worktrees"]["worker"] == wt1
    assert [who for who, _, _ in a2.seen] == ["summarizer"]
    summ_prompt = a2.seen[0][2]
    assert "src/hello.txt" in summ_prompt and wt1 in summ_prompt

    # 2) Case B: worker 가 실제 worktree 에 중간 산출물을 남기고 실패 -> 재개 시 새 worktree 를 만들지 않고 기존 worktree 를 재사용한다
    def h_fail_worker(who, cwd, _prompt):
        if who == "worker":
            (cwd / "src" / "part1.txt").write_text("partial work\n", encoding="utf-8")
            return AdapterResult(text="", status="failed", error="worker crashed mid-task", duration=0.01)
        return AdapterResult(text="ok", duration=0.01)

    a3 = _WtAdapter(h_fail_worker)
    r3 = TeamRunner(s, "Worker rerun continuity", registry_dir=reg_dir, runs_root=runs_root,
                    adapter_factory=lambda _m: a3, models=models, mode="manual", workspace=repo)
    res3 = asyncio.run(r3.run())
    assert res3["status"] == "failed"
    wt3 = res3["worktrees"]["worker"]
    assert (Path(wt3) / "src" / "part1.txt").is_file()

    seen_part1 = {"exists": False}

    def h_resume_worker(who, cwd, _prompt):
        if who == "worker":
            seen_part1["exists"] = (cwd / "src" / "part1.txt").is_file()
            return AdapterResult(text="worker finished", duration=0.01)
        return AdapterResult(text="summary ok", duration=0.01)

    a4 = _WtAdapter(h_resume_worker)
    r4 = TeamRunner(s, "Worker rerun continuity", registry_dir=reg_dir, runs_root=runs_root,
                    adapter_factory=lambda _m: a4, models=models, mode="manual", workspace=repo, resume_from=res3)
    res4 = asyncio.run(r4.run())
    assert res4["status"] == "completed"
    assert res4["worktrees"]["worker"] == wt3
    worker_calls = [cwd for who, cwd, _ in a4.seen if who == "worker"]
    assert worker_calls == [wt3]
    assert seen_part1["exists"] is True
