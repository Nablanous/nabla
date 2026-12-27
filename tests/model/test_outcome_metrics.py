"""Outcome metrics tests (orchestration PRD §3.6, R5).

Verifies:
- 5-key `(agent, model, submodel, effort, task_kind)` cell computation (`first_review_clean`,
  `failure_rate`, `median_seconds`, `median_usd_per_task`), workflow cells (`fanout == "on"`),
  and 4-key `(agent, model, submodel, effort)` agent-wide summary.
- Provenance & confidence gates (`confidence == "exact"`, OR3 fields required,
  `mock_run: False`, 90-day window).
- Stopped executions (`status == "stopped"`) excluded from `failure_rate`,
  `median_seconds`, and `median_usd_per_task`.
- `n < 5` renders `"—"` in `display` and includes Wilson 95% confidence interval
  (`rate`, `lower`, `upper`, `n`).
- Self-reviews excluded (`peer_agent_id == agent_id` in PR layer and self-edges in run layer).
- Loop iterations where a node passes only on iteration > 1 after failing iteration 1
  count as a first-review failure (`passes=0, n=1`), not a pass.
- Multiple judges on the same artifact count only the earliest exact verdict once.
- Tasks judged in both a run review node and a PR review (`review.posted`) are deduplicated,
  and run-layer and PR-layer verdicts are never summed within the same cell.
- `outcome.verifier_verdict` is never read as a source for `first_review_clean`.
- Display-only (`routing_eligible: False`, `routing_mode == "display_only"`).
- Cache write and load (`runs/cache/outcomes.json`).
"""

from __future__ import annotations

import math
from typing import Any

from backend import outcomes

AS_OF = "2026-10-14T12:00:00Z"


def _make_exec(
    node_id: str,
    *,
    agent_id: str | None = "impl",
    model: str = "codex",
    submodel: str | None = "gpt-5.4",
    effort: str | None = "xhigh",
    task_kind: str | None = "coding",
    fanout: str = "off",
    confidence: str = "exact",
    answer_source: str = "stdout",
    status: str = "ok",
    duration_s: float = 10.0,
    cost_usd: float | None = 0.05,
    output_parsed: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "node_id": node_id,
        "node_type": "model",
        "agent_id": agent_id,
        "model": model,
        "submodel": submodel,
        "effort": effort,
        "task_kind": task_kind,
        "fanout": fanout,
        "confidence": confidence,
        "answer_source": answer_source,
        "status": status,
        "duration_s": duration_s,
        "cost_usd": cost_usd,
    }
    if output_parsed is not None:
        rec["output_parsed"] = output_parsed
    if error is not None:
        rec["error"] = error
    return rec


def _make_run(
    run_id: str,
    *,
    timestamp: str = "2026-10-10T10:00:00Z",
    mock_run: bool | None = False,
    nodes: list[dict[str, Any]] | None = None,
    edges: list[dict[str, Any]] | None = None,
    node_executions: list[dict[str, Any]] | None = None,
    call_executions: list[dict[str, Any]] | None = None,
    verifier_verdict: str | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "run_id": run_id,
        "timestamp": timestamp,
        "started_at": timestamp,
        "structure": {
            "meta": {"id": "test-team", "name": "Test Team"},
            "graph": {
                "nodes": nodes
                or [
                    {"id": "impl", "type": "model", "agent": "impl", "model": "codex", "task_kind": "coding"},
                    {"id": "rev", "type": "model", "agent": "reviewer", "model": "claude-code", "task_kind": "verification"},
                ],
                "edges": edges or [{"from": "impl", "to": "rev"}],
            },
        },
        "node_executions": node_executions or [],
    }
    if mock_run is not None:
        doc["mock_run"] = mock_run
    if call_executions is not None:
        doc["call_executions"] = call_executions
    if verifier_verdict is not None:
        doc["outcome"] = {"verifier_verdict": verifier_verdict}
    return doc


def test_five_key_cell_and_four_key_summary_computation():
    """R5: 5-key cell metrics and 4-key summary for executions with and without task_kind."""
    docs = []
    durations = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
    costs = [0.10, 0.20, 0.30, 0.40, 0.50, 0.60]
    for i in range(6):
        status = "error" if i == 5 else "ok"
        verdict = "fail" if i == 4 else "pass"
        execs = [
            _make_exec(
                "impl",
                agent_id="impl",
                model="codex",
                submodel="gpt-5.4",
                effort="xhigh",
                task_kind="coding",
                fanout="off",
                status=status,
                duration_s=durations[i],
                cost_usd=costs[i],
            ),
            _make_exec(
                "rev",
                agent_id="reviewer",
                model="claude-code",
                submodel="claude-fable-5-1",
                effort="high",
                task_kind="verification",
                fanout="none",
                status="ok",
                duration_s=5.0,
                cost_usd=0.02,
                output_parsed={"verdict": verdict},
            ),
        ]
        # Add one execution without task_kind to verify it enters 4-key summary only
        if i == 0:
            execs.append(
                _make_exec(
                    "helper",
                    agent_id="impl",
                    model="codex",
                    submodel="gpt-5.4",
                    effort="xhigh",
                    task_kind=None,
                    fanout="off",
                    status="ok",
                    duration_s=15.0,
                    cost_usd=0.05,
                )
            )
        docs.append(_make_run(f"r{i}", node_executions=execs))

    report = outcomes.compute_outcomes_from_docs(docs, as_of=AS_OF)
    assert report["routing_eligible"] is False
    assert report["routing_mode"] == "display_only"

    cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert cell is not None
    assert cell["routing_eligible"] is False
    assert cell["n_executions"] == 6

    # first_review_clean: 5 passes out of 6
    frc = cell["first_review_clean"]
    assert frc["n"] == 6
    assert frc["passes"] == 5
    assert frc["layer"] == "run"
    assert math.isclose(frc["rate"], 5 / 6, abs_tol=1e-4)
    assert 0.0 < frc["lower"] < frc["rate"] < frc["upper"] <= 1.0
    assert frc["display"] == "83.3%"

    # failure_rate: 1 failure out of 6
    fr = cell["failure_rate"]
    assert fr["n"] == 6
    assert fr["failures"] == 1
    assert math.isclose(fr["rate"], 1 / 6, abs_tol=1e-4)
    assert fr["display"] == "16.7%"

    # median_seconds: median of [10, 20, 30, 40, 50, 60] = 35.0
    ms = cell["median_seconds"]
    assert ms["n"] == 6
    assert math.isclose(ms["value"], 35.0, abs_tol=1e-4)
    assert ms["p90_seconds"] == 55.0
    assert ms["display"] == "35.00s"

    # median_usd_per_task: median of [0.10..0.60] = 0.35
    mu = cell["median_usd_per_task"]
    assert mu["n"] == 6
    assert math.isclose(mu["value"], 0.35, abs_tol=1e-6)
    assert mu["measured_share"] == 1.0
    assert mu["display"] == "$0.3500"

    # 4-key summary includes the 6 coding executions + 1 task_kind=None execution = 7
    summary = report["agent_summaries"].get(outcomes.summary_key_str(("impl", "codex", "gpt-5.4", "xhigh")))
    assert summary is not None
    assert summary["n_executions"] == 7
    assert summary["routing_eligible"] is False


def test_confidence_filter_excludes_inferred_and_unknown():
    """R5: Only confidence == 'exact' is counted; 'inferred' and 'unknown' are excluded."""
    docs = [
        _make_run(
            "r_exact",
            node_executions=[
                _make_exec("impl", confidence="exact", answer_source="stdout", status="ok"),
            ],
        ),
        _make_run(
            "r_inferred",
            node_executions=[
                _make_exec(
                    "impl",
                    confidence="inferred",
                    answer_source="worktree_salvage",
                    status="error",
                ),
            ],
        ),
        _make_run(
            "r_unknown",
            node_executions=[
                _make_exec(
                    "impl",
                    confidence="unknown",
                    answer_source="pty_salvage",
                    status="error",
                ),
            ],
        ),
    ]
    report = outcomes.compute_outcomes_from_docs(docs, as_of=AS_OF)
    assert report["counts"]["excluded_non_exact_executions"] == 2
    cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert cell is not None
    assert cell["n_executions"] == 1
    assert cell["failure_rate"]["n"] == 1
    assert cell["failure_rate"]["failures"] == 0


def test_fanout_separation_and_pre_or3_exclusion():
    """R5: fanout='on' goes to workflow_cells; vendor_default/unknown to summary only; pre-OR3 excluded."""
    pre_or3_exec = {
        "node_id": "impl",
        "node_type": "model",
        "agent_id": "impl",
        "model": "codex",
        "submodel": "gpt-5.4",
        "status": "ok",
        "duration_s": 12.0,
    }
    docs = [
        _make_run("r_off", node_executions=[_make_exec("impl", fanout="off")]),
        _make_run("r_none", node_executions=[_make_exec("impl", fanout="none")]),
        _make_run("r_on", node_executions=[_make_exec("impl", fanout="on")]),
        _make_run("r_vd", node_executions=[_make_exec("impl", fanout="vendor_default")]),
        _make_run("r_unk", node_executions=[_make_exec("impl", fanout="unknown")]),
        _make_run("r_pre_or3", node_executions=[pre_or3_exec]),
    ]
    report = outcomes.compute_outcomes_from_docs(docs, as_of=AS_OF)
    assert report["counts"]["excluded_pre_or3_executions"] == 1

    normal_cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
        workflow=False,
    )
    wf_cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
        workflow=True,
    )
    summary = report["agent_summaries"].get(outcomes.summary_key_str(("impl", "codex", "gpt-5.4", "xhigh")))
    assert normal_cell is not None and normal_cell["n_executions"] == 2
    assert wf_cell is not None and wf_cell["n_executions"] == 1
    assert summary is not None and summary["n_executions"] == 5


def test_mock_run_unknown_mock_window_and_stopped_exclusions():
    """R5: mock_run:true, missing mock_run, >90d runs, and status=='stopped' are excluded."""
    docs = [
        _make_run("r_mock", mock_run=True, node_executions=[_make_exec("impl")]),
        _make_run("r_unk_mock", mock_run=None, node_executions=[_make_exec("impl")]),
        _make_run(
            "r_old",
            timestamp="2026-06-01T00:00:00Z",
            mock_run=False,
            node_executions=[_make_exec("impl")],
        ),
        _make_run(
            "r_stopped_and_ok",
            timestamp="2026-10-12T00:00:00Z",
            mock_run=False,
            node_executions=[
                _make_exec("impl", status="stopped", duration_s=999.0, cost_usd=99.0),
                _make_exec("rev", status="ok", duration_s=8.0, cost_usd=0.04, task_kind="verification"),
            ],
        ),
    ]
    report = outcomes.compute_outcomes_from_docs(docs, as_of=AS_OF)
    assert report["counts"]["excluded_mock_runs"] == 1
    assert report["counts"]["excluded_unknown_mock_runs"] == 1
    assert report["counts"]["excluded_window_runs"] == 1
    assert report["counts"]["eligible_runs"] == 1

    # The stopped `impl` execution is excluded from failure_rate, median_seconds, median_usd_per_task
    impl_cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert impl_cell is not None
    assert impl_cell["n_executions"] == 0
    assert impl_cell["failure_rate"]["n"] == 0
    assert impl_cell["median_seconds"]["n"] == 0
    assert impl_cell["median_usd_per_task"]["n"] == 0


def test_under_five_samples_renders_dash_and_wilson_ci():
    """R5: Cells with n < 5 return '—' display and Wilson 95% CI."""
    docs = [
        _make_run(
            f"r{i}",
            node_executions=[
                _make_exec("impl", duration_s=12.0, cost_usd=0.05),
                _make_exec("rev", output_parsed={"verdict": "pass"}, task_kind="verification"),
            ],
        )
        for i in range(4)
    ]
    report = outcomes.compute_outcomes_from_docs(docs, as_of=AS_OF)
    cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert cell is not None
    frc = cell["first_review_clean"]
    assert frc["n"] == 4
    assert frc["rate"] == 1.0
    assert frc["lower"] is not None and 0.5 < frc["lower"] < 1.0
    assert frc["upper"] == 1.0
    assert frc["display"] == "—"
    assert cell["failure_rate"]["display"] == "—"
    assert cell["median_seconds"]["display"] == "—"
    assert cell["median_usd_per_task"]["display"] == "—"


def test_loop_fail_then_pass_counts_as_first_review_failure_and_multi_judge_once():
    """R5: Loop pass on iteration 2 after failing iteration 1 is a first-review failure; multi-judge counts earliest once."""
    nodes = [
        {"id": "impl", "type": "model", "agent": "impl", "model": "codex", "task_kind": "coding"},
        {"id": "rev1", "type": "model", "agent": "reviewer1", "model": "claude-code", "task_kind": "verification"},
        {"id": "rev2", "type": "model", "agent": "reviewer2", "model": "gemini-cli", "task_kind": "verification"},
    ]
    edges = [
        {"from": "impl", "to": "rev1"},
        {"from": "impl", "to": "rev2"},
        {"from": "rev1", "to": "impl", "loop": True, "max_iterations": 2, "condition": "verdict == 'fail'"},
    ]
    execs = [
        # Iteration 1: impl produces, rev1 fails, rev2 passes later
        _make_exec("impl", agent_id="impl"),
        _make_exec("rev1", agent_id="reviewer1", model="claude-code", task_kind="verification", output_parsed={"verdict": "fail"}),
        _make_exec("rev2", agent_id="reviewer2", model="gemini-cli", task_kind="verification", output_parsed={"verdict": "pass"}),
        # Iteration 2: impl revises, rev1 passes
        _make_exec("impl", agent_id="impl"),
        _make_exec("rev1", agent_id="reviewer1", model="claude-code", task_kind="verification", output_parsed={"verdict": "pass"}),
    ]
    doc = _make_run("r_loop", nodes=nodes, edges=edges, node_executions=execs)
    report = outcomes.compute_outcomes_from_docs([doc], as_of=AS_OF)
    cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert cell is not None
    # Earliest judge after impl's first execution is rev1 with 'fail' -> n=1, passes=0
    assert cell["first_review_clean"]["n"] == 1
    assert cell["first_review_clean"]["passes"] == 0
    assert cell["first_review_clean"]["rate"] == 0.0


def test_self_reviews_deduplication_and_verifier_verdict_ignored(tmp_path):
    """R5: Self-reviews excluded; run+PR reviews deduplicated; outcome.verifier_verdict never used; cache roundtrip."""
    # Run 1 has NO downstream review node, but has outcome.verifier_verdict = "pass"
    doc_verifier_only = _make_run(
        "r_verifier_only",
        nodes=[{"id": "impl", "type": "model", "agent": "impl", "model": "codex", "task_kind": "coding"}],
        edges=[],
        node_executions=[_make_exec("impl", agent_id="impl")],
        verifier_verdict="pass",
    )
    # Run 2 has a run-layer review pass AND a PR review event for the same run_id
    doc_both_layers = _make_run(
        "r_both",
        node_executions=[
            _make_exec("impl", agent_id="impl"),
            _make_exec("rev", agent_id="reviewer", model="claude-code", task_kind="verification", output_parsed={"verdict": "pass"}),
        ],
    )
    events = [
        # Self-review on PR-1 (peer_agent_id == agent_id) -> excluded
        {
            "kind": "review.posted",
            "ref": "PR-1",
            "ts": "2026-10-11T00:00:00Z",
            "confidence": "exact",
            "agent_id": "solo-dev",
            "peer_agent_id": "solo-dev",
            "model": "codex",
            "submodel": "gpt-5.4",
            "effort": "xhigh",
            "task_kind": "coding",
            "fanout": "off",
            "verdict": "clean",
        },
        # Duplicate PR review for r_both -> deduplicated against run layer
        {
            "kind": "review.posted",
            "ref": "PR-2",
            "run_id": "r_both",
            "ts": "2026-10-11T01:00:00Z",
            "confidence": "exact",
            "agent_id": "impl",
            "peer_agent_id": "reviewer",
            "model": "codex",
            "submodel": "gpt-5.4",
            "effort": "xhigh",
            "task_kind": "coding",
            "fanout": "off",
            "verdict": "changes_requested",
        },
        # Valid PR-only cell (two reviews on same PR-3: earliest is changes_requested, later is clean)
        {
            "kind": "review.posted",
            "ref": "PR-3",
            "ts": "2026-10-11T02:00:00Z",
            "confidence": "exact",
            "agent_id": "pr-author",
            "peer_agent_id": "reviewer",
            "model": "claude-code",
            "submodel": "claude-fable-5-1",
            "effort": "high",
            "task_kind": "coding",
            "fanout": "off",
            "verdict": "changes_requested",
        },
        {
            "kind": "review.posted",
            "ref": "PR-3",
            "ts": "2026-10-11T03:00:00Z",
            "confidence": "exact",
            "agent_id": "pr-author",
            "peer_agent_id": "reviewer",
            "model": "claude-code",
            "submodel": "claude-fable-5-1",
            "effort": "high",
            "task_kind": "coding",
            "fanout": "off",
            "verdict": "clean",
        },
    ]

    report = outcomes.compute_outcomes_from_docs(
        [doc_verifier_only, doc_both_layers],
        events=events,
        as_of=AS_OF,
    )
    assert report["counts"]["ignored_verifier_verdict_runs"] == 1

    # impl cell has 2 runs (r_verifier_only and r_both), but only 1 review (from r_both run layer;
    # r_verifier_only's verifier_verdict was ignored, and PR-2 was deduplicated).
    impl_cell = outcomes.get_cell(
        report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert impl_cell is not None
    assert impl_cell["first_review_clean"]["n"] == 1
    assert impl_cell["first_review_clean"]["passes"] == 1
    assert impl_cell["first_review_clean"]["layer"] == "run"

    # solo-dev self-review was excluded
    solo_cell = outcomes.get_cell(
        report,
        agent="solo-dev",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert solo_cell is None

    # pr-author cell recorded earliest PR-3 review (changes_requested -> passes=0, n=1, layer="pr")
    pr_cell = outcomes.get_cell(
        report,
        agent="pr-author",
        model="claude-code",
        submodel="claude-fable-5-1",
        effort="high",
        task_kind="coding",
    )
    assert pr_cell is not None
    assert pr_cell["first_review_clean"]["n"] == 1
    assert pr_cell["first_review_clean"]["passes"] == 0
    assert pr_cell["first_review_clean"]["layer"] == "pr"

    # Cache round-trip
    cache_file = tmp_path / "runs" / "cache" / "outcomes.json"
    from backend import atomic_io

    for rdoc in (doc_verifier_only, doc_both_layers):
        rdir = tmp_path / "runs" / f"run_{rdoc['run_id']}"
        atomic_io.write_json(rdir / "run.json", rdoc)

    cached = outcomes.refresh_outcomes_cache(
        runs_dir=tmp_path / "runs",
        cache_path=cache_file,
        events=events,
        as_of=AS_OF,
    )
    loaded = outcomes.load_outcomes_cache(cache_file)
    assert loaded == cached


def test_dated_and_flat_runs_dir_layouts(tmp_path):
    """File-mode outcomes discovery finds both `<date>/run_<id>/run.json` and flat `run_<id>/run.json`."""
    from backend import atomic_io

    runs_dir = tmp_path / "runs"
    dated_doc = _make_run(
        "dated_1",
        timestamp="2026-10-12T10:00:00Z",
        node_executions=[
            _make_exec(
                "impl",
                agent_id="dated-dev",
                model="codex",
                submodel="gpt-5.4",
                effort="xhigh",
                task_kind="coding",
                fanout="off",
                cost_usd=0.20,
                duration_s=18.0,
            ),
            _make_exec(
                "rev",
                agent_id="reviewer",
                model="claude-code",
                submodel="claude-fable-5-1",
                effort="high",
                task_kind="verification",
                fanout="off",
                output_parsed={"verdict": "pass"},
            ),
        ],
    )
    flat_doc = _make_run(
        "flat_1",
        timestamp="2026-10-13T10:00:00Z",
        node_executions=[
            _make_exec(
                "impl",
                agent_id="dated-dev",
                model="codex",
                submodel="gpt-5.4",
                effort="xhigh",
                task_kind="coding",
                fanout="off",
                cost_usd=0.30,
                duration_s=22.0,
            ),
            _make_exec(
                "rev",
                agent_id="reviewer",
                model="claude-code",
                submodel="claude-fable-5-1",
                effort="high",
                task_kind="verification",
                fanout="off",
                output_parsed={"verdict": "fail"},
            ),
        ],
    )
    archived_doc = _make_run(
        "archived_1",
        timestamp="2026-10-13T11:00:00Z",
        node_executions=[
            _make_exec(
                "impl",
                agent_id="dated-dev",
                model="codex",
                submodel="gpt-5.4",
                effort="xhigh",
                task_kind="coding",
                fanout="off",
                cost_usd=9.99,
                duration_s=99.0,
            )
        ],
    )

    atomic_io.write_json(runs_dir / "2026-10-12" / "run_dated_1" / "run.json", dated_doc)
    atomic_io.write_json(runs_dir / "run_flat_1" / "run.json", flat_doc)
    atomic_io.write_json(runs_dir / "_archive" / "run_archived_1" / "run.json", archived_doc)

    report = outcomes.compute_outcomes(runs_dir=runs_dir, as_of=AS_OF)
    cell = outcomes.get_cell(
        report,
        agent="dated-dev",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert cell is not None
    assert cell["failure_rate"]["n"] == 2
    assert cell["first_review_clean"]["n"] == 2
    assert cell["first_review_clean"]["passes"] == 1
    assert cell["median_seconds"]["value"] == 20.0
    assert cell["median_usd_per_task"]["value"] == 0.25


