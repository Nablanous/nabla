"""Outcome metrics per `(agent, model, submodel, effort, task_kind)` cell (OR3).

Aggregates run-level and PR-level outcome metrics from finished runs (`run.json`
in file mode or `runs` + `run_calls` in PostgreSQL index mode) over a rolling
90-day window.

Design invariants (orchestration PRD §3.6, R5, R6 + approved OR3 display-only decision):
- **Display-only (`routing_eligible: False`)**: outcome metrics are computed and
  cached in `runs/cache/outcomes.json` for telemetry and inspection only; they
  never promote a profile to a `measured` routing tier or override curated scores.
- **Provenance gate**: only runs with `mock_run is False` within `window_days`
  (default 90) and executions carrying OR3 provenance (`fanout`, `effort`,
  `answer_source`) with `confidence == "exact"` enter any cell or summary.
- **Three cell buckets**:
  1. `cells`: 5-key `(agent, model, submodel, effort, task_kind)` where
     `task_kind in TASK_KINDS` and `fanout in ("off", "none")`.
  2. `workflow_cells`: 5-key `(agent, model, submodel, effort, task_kind)` where
     `task_kind in TASK_KINDS` and `fanout == "on"`.
  3. `agent_summaries`: 4-key `(agent, model, submodel, effort)` across all
     exact OR3 executions (including `task_kind is None` and
     `fanout in ("vendor_default", "unknown")`), display-only.
- **No `outcome.verifier_verdict`**: `first_review_clean` never reads
  `outcome.verifier_verdict`. Run-layer verdicts come from the earliest exact
  downstream judge/reviewer execution after a producer's first execution;
  PR-layer verdicts come from the earliest exact `review.posted` event per PR
  (`peer_agent_id != agent_id`), deduplicated against run-layer tasks and never
  summed across layers within a cell.
- **Minimum sample display**: any metric with `n < 5` renders `"—"` in `display`
  and includes a Wilson 95% confidence interval (`rate`, `lower`, `upper`, `n`)
  on rate metrics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import statistics
from typing import Any, Iterable

from backend import atomic_io, storage
from backend.safe_condition import eval_condition

TASK_KINDS: tuple[str, ...] = (
    "coding",
    "agentic",
    "research",
    "verification",
    "writing",
    "triage",
    "planning",
    "math",
    "reasoning",
    "long_context",
    "general",
)

WINDOW_DAYS: int = 90
MIN_DISPLAY_N: int = 5
WILSON_Z: float = 1.959963984540054  # 95% two-sided normal quantile

CellKey = tuple[str | None, str | None, str | None, str | None, str | None]
SummaryKey = tuple[str | None, str | None, str | None, str | None]

_PASS_VERDICTS = frozenset({"pass", "clean", "approved"})
_FAIL_VERDICTS = frozenset({"fail", "revise", "rejected", "changes_requested"})
_FAILURE_STATUSES = frozenset({"error", "timeout", "failed"})


def _base_node_id(nid: str | None) -> str:
    """Strip map-instance suffix `node[i]` -> `node`."""
    if not nid:
        return ""
    bracket = nid.find("[")
    return nid[:bracket] if bracket != -1 else nid


def _parse_ts(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string or datetime into UTC-aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _run_timestamp(doc: dict[str, Any]) -> datetime | None:
    """Return the canonical timestamp of a run document."""
    for key in ("timestamp", "started_at", "completed_at"):
        dt = _parse_ts(doc.get(key))
        if dt is not None:
            return dt
    for ex in doc.get("node_executions") or []:
        if isinstance(ex, dict):
            dt = _parse_ts(ex.get("started_at") or ex.get("completed_at"))
            if dt is not None:
                return dt
    return None


def wilson_interval(successes: int, n: int, z: float = WILSON_Z) -> dict[str, Any]:
    """Compute Wilson 95% confidence interval (`rate`, `lower`, `upper`, `n`, `display`)."""
    if n <= 0:
        return {
            "rate": None,
            "lower": None,
            "upper": None,
            "n": 0,
            "display": "—",
        }
    k = max(0, min(int(successes), int(n)))
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    lower = max(0.0, min(1.0, center - half))
    upper = max(0.0, min(1.0, center + half))
    rate_r = round(p, 4)
    lower_r = round(lower, 4)
    upper_r = round(upper, 4)
    display = "—" if n < MIN_DISPLAY_N else f"{p * 100:.1f}%"
    return {
        "rate": rate_r,
        "lower": lower_r,
        "upper": upper_r,
        "n": int(n),
        "display": display,
    }


def _percentile(sorted_vals: list[float], q: float) -> float | None:
    """Linearly interpolated quantile on a pre-sorted non-empty list."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def format_metric(value: float | None, n: int, *, unit: str = "") -> str:
    """Format a scalar metric, returning `'—'` whenever `n < 5` or `value is None`."""
    if value is None or n < MIN_DISPLAY_N:
        return "—"
    if unit == "s":
        return f"{value:.2f}s"
    if unit == "usd":
        return f"${value:.4f}"
    if unit == "%":
        return f"{value * 100:.1f}%"
    return f"{value:.4f}"


def cell_key_str(key: CellKey) -> str:
    """Serialize a 5-tuple cell key into a stable string key."""
    return "|".join(part if part is not None else "*" for part in key)


def summary_key_str(key: SummaryKey) -> str:
    """Serialize a 4-tuple summary key into a stable string key."""
    return "|".join(part if part is not None else "*" for part in key)


def _is_or3_model_execution(rec: dict[str, Any], node_def: dict[str, Any] | None) -> bool:
    """Return True if `rec` is an OR3 model execution carrying full provenance keys."""
    if (node_def or {}).get("kind") == "function" or rec.get("kind") == "function":
        return False
    ntype = rec.get("node_type") or (node_def or {}).get("type") or "model"
    if ntype != "model":
        return False
    return "fanout" in rec and "effort" in rec and "answer_source" in rec


def _extract_exec_identity(
    rec: dict[str, Any],
    node_def: dict[str, Any] | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None, str | None]:
    """Extract `(agent_id, model, submodel, effort, task_kind, fanout)` from an execution record."""
    nd = node_def or {}
    nd_model = nd.get("model") if isinstance(nd.get("model"), dict) else {}
    mref = rec.get("model_ref") if isinstance(rec.get("model_ref"), dict) else {}

    agent_id = rec.get("agent_id") or nd.get("agent_ref") or nd.get("agent")
    model = rec.get("model") or mref.get("id") or nd_model.get("id") or (
        nd.get("model") if isinstance(nd.get("model"), str) else None
    )
    if "submodel" in rec:
        submodel = rec.get("submodel")
    elif "submodel" in mref:
        submodel = mref.get("submodel")
    elif "submodel" in nd:
        submodel = nd.get("submodel")
    else:
        submodel = nd_model.get("submodel")
    effort = rec.get("effort")
    task_kind = rec.get("task_kind") if "task_kind" in rec else nd.get("task_kind")
    fanout = rec.get("fanout")
    return agent_id, model, submodel, effort, task_kind, fanout


def _extract_verdict(
    judge_rec: dict[str, Any],
    *,
    loop_edges_from_judge: list[dict[str, Any]],
) -> bool | None:
    """Parse a clean/fail verdict from a judge execution.

    Returns:
      - `True` for a clean/pass first review
      - `False` for a fail/revise first review
      - `None` if the execution did not produce a readable verdict
    """
    parsed = judge_rec.get("output_parsed")
    if isinstance(parsed, dict):
        raw_v = parsed.get("verdict")
        if isinstance(raw_v, str):
            v = raw_v.strip().lower()
            if v in _PASS_VERDICTS:
                return True
            if v in _FAIL_VERDICTS:
                return False
        for edge in loop_edges_from_judge:
            cond = edge.get("condition")
            if isinstance(cond, str) and cond.strip():
                if eval_condition(cond, parsed):
                    return False
                return True
    return None


def _candidate_judge_map(doc: dict[str, Any]) -> tuple[dict[str, set[str]], dict[tuple[str, str], list[dict[str, Any]]]]:
    """Map `base_producer_id -> set(base_judge_ids)` and `(base_producer, base_judge) -> loop_edges`."""
    st = doc.get("structure")
    graph = (st.get("graph") if isinstance(st, dict) else None) or doc.get("graph") or {}
    edges = graph.get("edges") if isinstance(graph, dict) else None
    if not isinstance(edges, list):
        return {}, {}

    judges_by_producer: dict[str, set[str]] = {}
    loop_edges_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for edge in edges:
        if not isinstance(edge, dict):
            continue
        src = _base_node_id(edge.get("from"))
        dst = _base_node_id(edge.get("to"))
        if not src or not dst or src == dst:
            continue
        if edge.get("loop"):
            # Loop edge runs from judge (`src`) back to producer (`dst` or `loop_body`).
            raw_body = edge.get("loop_body")
            body = [_base_node_id(x) for x in raw_body if isinstance(x, str)] if isinstance(raw_body, list) else []
            producers = set(body) | {dst}
            for prod in producers:
                if prod and prod != src:
                    judges_by_producer.setdefault(prod, set()).add(src)
                    loop_edges_pair.setdefault((prod, src), []).append(edge)
        else:
            # Forward edge from producer (`src`) to potential judge (`dst`).
            judges_by_producer.setdefault(src, set()).add(dst)

    return judges_by_producer, loop_edges_pair


def _nodes_by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    st = doc.get("structure")
    graph = (st.get("graph") if isinstance(st, dict) else None) or doc.get("graph") or {}
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        return {}
    return {
        str(n["id"]): n
        for n in nodes
        if isinstance(n, dict) and isinstance(n.get("id"), str)
    }


def _task_costs_for_run(
    doc: dict[str, Any],
    call_rows: list[dict[str, Any]] | None = None,
) -> dict[str, tuple[float | None, bool]]:
    """Compute `(summed_cost_usd, is_measured)` per `node_id` in a run.

    Uses `call_rows` (from `run_calls` in DB mode) when provided, or
    `storage.usage_records(doc)` in file mode so both paths read the exact same
    call ledger (`call_executions` when present, falling back to `node_executions`).
    """
    records = call_rows if call_rows is not None else storage.usage_records(doc)
    # Also check node_executions for explicit cost_source == "estimated" if present.
    estimated_nodes: set[str] = set()
    for ex in doc.get("node_executions") or []:
        if isinstance(ex, dict) and ex.get("cost_source") == "estimated":
            nid = ex.get("node_id") or ex.get("node")
            if isinstance(nid, str):
                estimated_nodes.add(nid)

    by_node: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        nid = rec.get("node") or rec.get("node_id")
        if not isinstance(nid, str) or not nid:
            continue
        if rec.get("status") == "stopped":
            continue
        by_node.setdefault(nid, []).append(rec)

    result: dict[str, tuple[float | None, bool]] = {}
    for nid, calls in by_node.items():
        if not calls:
            continue
        if nid in estimated_nodes:
            result[nid] = (None, False)
            continue
        total = 0.0
        all_measured = True
        for c in calls:
            cu = c.get("cost_usd")
            if cu is None or isinstance(cu, bool) or not isinstance(cu, (int, float)):
                all_measured = False
                break
            if c.get("cost_source") == "estimated" or c.get("tokens_estimated"):
                all_measured = False
                break
            total += float(cu)
        result[nid] = (round(total, 6), True) if all_measured else (None, False)
    return result


@dataclass
class _BucketAcc:
    key: tuple[str | None, ...]
    bucket: str  # "cell" | "workflow_cell" | "agent_summary"
    n_executions: int = 0
    failure_n: int = 0
    failures: int = 0
    durations: list[float] = field(default_factory=list)
    total_tasks: int = 0
    measured_task_costs: list[float] = field(default_factory=list)
    run_review_n: int = 0
    run_review_passes: int = 0
    pr_review_n: int = 0
    pr_review_passes: int = 0

    def to_dict(self) -> dict[str, Any]:
        if len(self.key) == 5:
            key_dict: dict[str, str | None] = {
                "agent": self.key[0],
                "model": self.key[1],
                "submodel": self.key[2],
                "effort": self.key[3],
                "task_kind": self.key[4],
            }
        elif len(self.key) == 4:
            key_dict = {
                "agent": self.key[0],
                "model": self.key[1],
                "submodel": self.key[2],
                "effort": self.key[3],
            }
        else:
            key_dict = {
                "agent": self.key[0] if len(self.key) > 0 else None,
                "task_kind": self.key[1] if len(self.key) > 1 else None,
            }

        # Layer separation rule (§3.6): run-layer and PR-layer verdicts are never summed
        # in the same cell. Run-layer takes precedence when present; PR-layer is used
        # when the cell has no run-layer verdicts.
        if self.run_review_n > 0:
            rev_n = self.run_review_n
            rev_passes = self.run_review_passes
            rev_layer: str | None = "run"
        elif self.pr_review_n > 0:
            rev_n = self.pr_review_n
            rev_passes = self.pr_review_passes
            rev_layer = "pr"
        else:
            rev_n = 0
            rev_passes = 0
            rev_layer = None

        rev_ci = wilson_interval(rev_passes, rev_n)
        rev_ci["passes"] = rev_passes
        rev_ci["layer"] = rev_layer

        fail_ci = wilson_interval(self.failures, self.failure_n)
        fail_ci["failures"] = self.failures

        dur_sorted = sorted(self.durations)
        dur_n = len(dur_sorted)
        med_s = round(float(statistics.median(dur_sorted)), 4) if dur_n > 0 else None
        p90_s = round(float(_percentile(dur_sorted, 0.90)), 4) if dur_n > 0 else None

        cost_sorted = sorted(self.measured_task_costs)
        cost_n = len(cost_sorted)
        med_usd = round(float(statistics.median(cost_sorted)), 6) if cost_n > 0 else None
        measured_share = (
            round(cost_n / self.total_tasks, 4) if self.total_tasks > 0 else None
        )

        return {
            "key": key_dict,
            "bucket": self.bucket,
            "routing_eligible": False,
            "n_executions": self.n_executions,
            "first_review_clean": rev_ci,
            "failure_rate": fail_ci,
            "median_seconds": {
                "value": med_s,
                "p90_seconds": p90_s,
                "n": dur_n,
                "display": format_metric(med_s, dur_n, unit="s"),
            },
            "median_usd_per_task": {
                "value": med_usd,
                "measured_share": measured_share,
                "n": cost_n,
                "total_tasks": self.total_tasks,
                "display": format_metric(med_usd, cost_n, unit="usd"),
            },
        }

    def to_profile_cell(self) -> dict[str, Any]:
        """Serialize a `(agent, task_kind)` bucket in the flat profile schema expected by `agent_profiles`."""
        d = self.to_dict()
        frc = d["first_review_clean"]
        fr = d["failure_rate"]
        ms = d["median_seconds"]
        mu = d["median_usd_per_task"]
        return {
            "n": self.n_executions,
            "first_review_clean": {
                "rate": frc["rate"],
                "lower": frc["lower"],
                "upper": frc["upper"],
                "n": frc["n"],
                "k": frc["passes"],
                "layer": frc["layer"],
            },
            "failure_rate": {
                "rate": fr["rate"],
                "lower": fr["lower"],
                "upper": fr["upper"],
                "n": fr["n"],
                "k": fr["failures"],
            },
            "median_seconds": ms["value"],
            "p90_seconds": ms["p90_seconds"],
            "median_usd_per_task": mu["value"],
            "measured_share": mu["measured_share"],
        }


def compute_outcomes_from_docs(
    docs: Iterable[dict[str, Any]],
    *,
    call_rows_by_run: dict[str, list[dict[str, Any]]] | None = None,
    events: Iterable[dict[str, Any]] | None = None,
    as_of: datetime | str | None = None,
    window_days: int = WINDOW_DAYS,
) -> dict[str, Any]:
    """Compute outcome cells, workflow cells, and agent-wide summaries from run docs."""
    ref_dt = _parse_ts(as_of) or datetime.now(timezone.utc)
    cutoff_dt = ref_dt - timedelta(days=window_days)

    cells: dict[CellKey, _BucketAcc] = {}
    workflow_cells: dict[CellKey, _BucketAcc] = {}
    agent_summaries: dict[SummaryKey, _BucketAcc] = {}
    agent_task_cells: dict[tuple[str, str], _BucketAcc] = {}

    def _targets_for(
        agent_id: str | None,
        model: str | None,
        submodel: str | None,
        effort: str | None,
        task_kind: str | None,
        fanout: str | None,
    ) -> list[_BucketAcc]:
        out: list[_BucketAcc] = []
        skey: SummaryKey = (agent_id, model, submodel, effort)
        sacc = agent_summaries.get(skey)
        if sacc is None:
            sacc = _BucketAcc(key=skey, bucket="agent_summary")
            agent_summaries[skey] = sacc
        out.append(sacc)

        if isinstance(task_kind, str) and task_kind in TASK_KINDS:
            ckey: CellKey = (agent_id, model, submodel, effort, task_kind)
            if fanout in ("off", "none"):
                cacc = cells.get(ckey)
                if cacc is None:
                    cacc = _BucketAcc(key=ckey, bucket="cell")
                    cells[ckey] = cacc
                out.append(cacc)
                if isinstance(agent_id, str) and agent_id:
                    at_key = (agent_id, task_kind)
                    at_acc = agent_task_cells.get(at_key)
                    if at_acc is None:
                        at_acc = _BucketAcc(key=at_key, bucket="agent_task_kind")
                        agent_task_cells[at_key] = at_acc
                    out.append(at_acc)
            elif fanout == "on":
                wacc = workflow_cells.get(ckey)
                if wacc is None:
                    wacc = _BucketAcc(key=ckey, bucket="workflow_cell")
                    workflow_cells[ckey] = wacc
                out.append(wacc)
        return out

    total_runs = 0
    eligible_runs = 0
    excluded_mock_runs = 0
    excluded_unknown_mock_runs = 0
    excluded_window_runs = 0
    excluded_pre_or3_executions = 0
    excluded_non_exact_executions = 0
    ignored_verifier_verdict_runs = 0

    run_layer_judged_runs: set[str] = set()
    run_layer_judged_tasks: set[str] = set()
    # Map run_id -> primary producer targets so PR-layer events referencing run_id can resolve cell if needed
    run_primary_cell_info: dict[str, tuple[str | None, str | None, str | None, str | None, str | None, str | None]] = {}

    for doc in docs:
        if not isinstance(doc, dict):
            continue
        total_runs += 1

        outcome_blk = doc.get("outcome")
        if isinstance(outcome_blk, dict) and outcome_blk.get("verifier_verdict") is not None:
            ignored_verifier_verdict_runs += 1

        mock_flag = doc.get("mock_run")
        if mock_flag is True:
            excluded_mock_runs += 1
            continue
        if mock_flag is not False:
            excluded_unknown_mock_runs += 1
            continue

        run_dt = _run_timestamp(doc)
        if run_dt is not None and (run_dt < cutoff_dt or run_dt > ref_dt + timedelta(days=1)):
            excluded_window_runs += 1
            continue

        eligible_runs += 1
        run_id = str(doc.get("run_id") or "")
        nodes_map = _nodes_by_id(doc)
        node_execs = [ex for ex in (doc.get("node_executions") or []) if isinstance(ex, dict)]
        call_rows = call_rows_by_run.get(run_id) if (call_rows_by_run is not None and run_id) else None
        task_costs = _task_costs_for_run(doc, call_rows)
        seen_cost_nodes: set[str] = set()
        first_exec_index_by_node: dict[str, int] = {}

        for idx, rec in enumerate(node_execs):
            nid = str(rec.get("node_id") or rec.get("node") or "")
            base_nid = _base_node_id(nid)
            node_def = nodes_map.get(nid) or nodes_map.get(base_nid)
            if nid and nid not in first_exec_index_by_node:
                first_exec_index_by_node[nid] = idx

            if not _is_or3_model_execution(rec, node_def):
                ntype = rec.get("node_type") or (node_def or {}).get("type") or "model"
                if ntype == "model":
                    excluded_pre_or3_executions += 1
                continue

            if rec.get("confidence") != "exact":
                excluded_non_exact_executions += 1
                continue

            agent_id, model, submodel, effort, task_kind, fanout = _extract_exec_identity(rec, node_def)

            if run_id and run_id not in run_primary_cell_info:
                run_primary_cell_info[run_id] = (agent_id, model, submodel, effort, task_kind, fanout)

            targets = _targets_for(agent_id, model, submodel, effort, task_kind, fanout)
            status = str(rec.get("status") or "ok")

            if status == "stopped":
                continue

            for acc in targets:
                acc.n_executions += 1
                acc.failure_n += 1
                if status in _FAILURE_STATUSES or (status != "ok" and bool(rec.get("error"))):
                    acc.failures += 1

                dur = rec.get("duration_s") if rec.get("duration_s") is not None else rec.get("seconds")
                if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur >= 0:
                    acc.durations.append(float(dur))

            # Task-level cost is recorded once per `(run_id, nid)` task on its first non-stopped exact execution.
            if nid and nid not in seen_cost_nodes:
                seen_cost_nodes.add(nid)
                cost_entry = task_costs.get(nid)
                for acc in targets:
                    acc.total_tasks += 1
                    if cost_entry is not None and cost_entry[1] and cost_entry[0] is not None:
                        acc.measured_task_costs.append(cost_entry[0])

        # Run-layer `first_review_clean`:
        # One artifact = `(run_id, producer_nid)` at its first execution `first_idx`.
        # Find the earliest execution `j > first_idx` of a candidate judge node
        # (`base_judge != base_producer`) with `status == "ok"`, `confidence == "exact"`,
        # and a readable verdict.
        judges_by_prod, loop_edges_pair = _candidate_judge_map(doc)
        if judges_by_prod:
            for prod_nid, first_idx in first_exec_index_by_node.items():
                base_prod = _base_node_id(prod_nid)
                candidate_judges = judges_by_prod.get(base_prod)
                if not candidate_judges:
                    continue
                prod_rec = node_execs[first_idx]
                prod_def = nodes_map.get(prod_nid) or nodes_map.get(base_prod)
                if not _is_or3_model_execution(prod_rec, prod_def):
                    continue
                if prod_rec.get("confidence") != "exact":
                    continue
                if str(prod_rec.get("status") or "ok") == "stopped":
                    continue

                # Search for the earliest exact judge execution after `first_idx`
                verdict: bool | None = None
                for j in range(first_idx + 1, len(node_execs)):
                    jrec = node_execs[j]
                    jnid = str(jrec.get("node_id") or jrec.get("node") or "")
                    base_judge = _base_node_id(jnid)
                    if not base_judge or base_judge == base_prod or base_judge not in candidate_judges:
                        continue
                    jdef = nodes_map.get(jnid) or nodes_map.get(base_judge)
                    if not _is_or3_model_execution(jrec, jdef):
                        continue
                    if jrec.get("confidence") != "exact":
                        continue
                    if str(jrec.get("status") or "ok") != "ok":
                        continue
                    v = _extract_verdict(
                        jrec,
                        loop_edges_from_judge=loop_edges_pair.get((base_prod, base_judge), []),
                    )
                    if v is not None:
                        verdict = v
                        break

                if verdict is not None:
                    agent_id, model, submodel, effort, task_kind, fanout = _extract_exec_identity(prod_rec, prod_def)
                    for acc in _targets_for(agent_id, model, submodel, effort, task_kind, fanout):
                        acc.run_review_n += 1
                        if verdict:
                            acc.run_review_passes += 1
                    if run_id:
                        run_layer_judged_runs.add(run_id)
                        run_layer_judged_tasks.add(f"{run_id}:{prod_nid}")

    # PR-layer `first_review_clean` (`review.posted` events from D169):
    # Only the earliest exact review per PR (`ref`) counts, self-reviews
    # (`peer_agent_id == agent_id`) and non-exact attributions are excluded,
    # and any task/run already judged in the run layer is deduplicated.
    if events is not None:
        pr_events_by_ref: dict[str, list[tuple[datetime, int, dict[str, Any]]]] = {}
        for idx, ev in enumerate(events):
            if not isinstance(ev, dict):
                continue
            ev_kind = ev.get("kind") or ev.get("event") or ev.get("type")
            if ev_kind != "review.posted":
                continue
            ref = str(ev.get("ref") or ev.get("pr") or "")
            if not ref:
                continue
            ev_dt = _parse_ts(ev.get("ts") or ev.get("timestamp")) or ref_dt
            if ev_dt < cutoff_dt or ev_dt > ref_dt + timedelta(days=1):
                continue
            pr_events_by_ref.setdefault(ref, []).append((ev_dt, idx, ev))

        for ref, ev_list in pr_events_by_ref.items():
            ev_list.sort(key=lambda item: (item[0], item[1]))
            for _dt, _idx, ev in ev_list:
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
                confidence = ev.get("confidence") or payload.get("confidence") or ev.get("attribution") or payload.get("attribution")
                if confidence != "exact":
                    continue
                if (ev.get("attribution") or payload.get("attribution") or "exact") != "exact":
                    continue
                ev_run_id = str(ev.get("run_id") or payload.get("run_id") or "")
                ev_task_id = str(ev.get("task_id") or payload.get("task_id") or "")
                if ev_run_id and ev_run_id in run_layer_judged_runs:
                    break
                if ev_task_id and ev_task_id in run_layer_judged_tasks:
                    break

                agent_id = ev.get("agent_id") or payload.get("agent_id")
                peer_agent_id = (
                    ev.get("peer_agent_id")
                    or payload.get("peer_agent_id")
                    or ev.get("reviewer_agent_id")
                    or payload.get("reviewer_agent_id")
                )
                if not peer_agent_id or peer_agent_id == agent_id:
                    continue

                raw_verdict = str(ev.get("verdict") or payload.get("verdict") or "").strip().lower()
                if raw_verdict in _PASS_VERDICTS:
                    pr_pass = True
                elif raw_verdict in _FAIL_VERDICTS:
                    pr_pass = False
                else:
                    continue

                fallback_info = run_primary_cell_info.get(ev_run_id) if ev_run_id else None
                model = ev.get("model") or payload.get("model") or (fallback_info[1] if fallback_info else None)
                submodel = (
                    ev.get("submodel")
                    if "submodel" in ev
                    else (
                        payload.get("submodel")
                        if "submodel" in payload
                        else (fallback_info[2] if fallback_info else None)
                    )
                )
                effort = ev.get("effort") or payload.get("effort") or (fallback_info[3] if fallback_info else None)
                task_kind = (
                    ev.get("task_kind")
                    or payload.get("task_kind")
                    or (fallback_info[4] if fallback_info else "coding")
                )
                fanout = (
                    ev.get("fanout")
                    or payload.get("fanout")
                    or (fallback_info[5] if fallback_info else "off")
                )
                if not agent_id and fallback_info:
                    agent_id = fallback_info[0]

                for acc in _targets_for(agent_id, model, submodel, effort, task_kind, fanout):
                    acc.pr_review_n += 1
                    if pr_pass:
                        acc.pr_review_passes += 1
                break

    cells_out = {
        cell_key_str(k): v.to_dict()
        for k, v in sorted(cells.items(), key=lambda item: cell_key_str(item[0]))
    }
    workflow_cells_out = {
        cell_key_str(k): v.to_dict()
        for k, v in sorted(workflow_cells.items(), key=lambda item: cell_key_str(item[0]))
    }
    summaries_out = {
        summary_key_str(k): v.to_dict()
        for k, v in sorted(agent_summaries.items(), key=lambda item: summary_key_str(item[0]))
    }
    by_agent_task_kind_out: dict[str, dict[str, Any]] = {}
    for (aid, tk), acc in sorted(agent_task_cells.items()):
        if acc.n_executions == 0 and acc.run_review_n == 0 and acc.pr_review_n == 0:
            continue
        by_agent_task_kind_out.setdefault(aid, {})[tk] = acc.to_profile_cell()

    iso_ts = ref_dt.isoformat()
    return {
        "schema_version": 1,
        "generated_at": iso_ts,
        "computed_at": iso_ts,
        "window_days": window_days,
        "min_display_n": MIN_DISPLAY_N,
        "routing_eligible": False,
        "routing_mode": "display_only",
        "counts": {
            "total_runs_scanned": total_runs,
            "eligible_runs": eligible_runs,
            "excluded_mock_runs": excluded_mock_runs,
            "excluded_unknown_mock_runs": excluded_unknown_mock_runs,
            "excluded_window_runs": excluded_window_runs,
            "excluded_pre_or3_executions": excluded_pre_or3_executions,
            "excluded_non_exact_executions": excluded_non_exact_executions,
            "ignored_verifier_verdict_runs": ignored_verifier_verdict_runs,
            "cell_count": len(cells_out),
            "workflow_cell_count": len(workflow_cells_out),
            "agent_summary_count": len(summaries_out),
        },
        "cells": cells_out,
        "workflow_cells": workflow_cells_out,
        "agent_summaries": summaries_out,
        "by_agent_task_kind": by_agent_task_kind_out,
    }


def compute_outcomes_from_db(
    session: Any | None = None,
    *,
    events: Iterable[dict[str, Any]] | None = None,
    as_of: datetime | str | None = None,
    window_days: int = WINDOW_DAYS,
) -> dict[str, Any]:
    """Compute outcomes from the PostgreSQL/SQLAlchemy `runs` + `run_calls` tables."""
    import sqlalchemy as sa
    from backend import db

    def _load(conn: Any) -> tuple[list[Any], list[Any]]:
        r_rows = conn.execute(sa.select(db.runs)).mappings().all()
        c_rows = conn.execute(sa.select(db.run_calls).order_by(db.run_calls.c.seq)).mappings().all()
        return list(r_rows), list(c_rows)

    if session is not None:
        runs_rows, call_rows = _load(session)
    else:
        with db.engine().connect() as conn:
            runs_rows, call_rows = _load(conn)

    calls_by_run: dict[str, list[dict[str, Any]]] = {}
    for c in call_rows:
        calls_by_run.setdefault(str(c["run_id"]), []).append(
            {
                "seq": c["seq"],
                "node": c["node"],
                "agent_id": c["agent_id"],
                "model": c["model"],
                "submodel": c["submodel"],
                "effort": c["effort"],
                "task_kind": c["task_kind"],
                "cost_usd": c["cost_usd"],
                "seconds": c["seconds"],
                "tokens_estimated": c["tokens_estimated"],
                "status": c["status"],
            }
        )

    docs: list[dict[str, Any]] = []
    for r in runs_rows:
        raw_doc = r["doc"]
        if isinstance(raw_doc, str):
            try:
                raw_doc = json.loads(raw_doc)
            except ValueError:
                raw_doc = {}
        doc = dict(raw_doc) if isinstance(raw_doc, dict) else {}
        doc.setdefault("run_id", r["run_id"])
        if "mock_run" not in doc and r["mock_run"] is not None:
            doc["mock_run"] = bool(r["mock_run"])
        docs.append(doc)

    return compute_outcomes_from_docs(
        docs,
        call_rows_by_run=calls_by_run,
        events=events,
        as_of=as_of,
        window_days=window_days,
    )


def _iter_run_docs_from_dir(runs_dir: Path | None = None) -> list[dict[str, Any]]:
    """Read all `*/run_*/run.json` (dated) and `run_*/run.json` (flat) documents from `runs_dir`."""
    base = runs_dir if runs_dir is not None else storage.runs_dir()
    if not base.exists():
        return []
    candidate_files: list[Path] = []
    seen_paths: set[Path] = set()
    for pattern in ("*/run_*/run.json", "run_*/run.json"):
        for run_file in sorted(base.glob(pattern)):
            rel = run_file.relative_to(base)
            if len(rel.parts) >= 3 and (rel.parts[0].startswith("_") or rel.parts[0].startswith(".")):
                continue
            resolved = run_file.resolve()
            if resolved not in seen_paths:
                seen_paths.add(resolved)
                candidate_files.append(run_file)
    docs: list[dict[str, Any]] = []
    for run_file in candidate_files:
        try:
            data = json.loads(run_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            docs.append(data)
    return docs


def default_cache_path(runs_dir: Path | None = None) -> Path:
    base = runs_dir if runs_dir is not None else storage.runs_dir()
    return base / "cache" / "outcomes.json"


def compute_outcomes(
    *,
    runs_dir: Path | None = None,
    events: Iterable[dict[str, Any]] | None = None,
    as_of: datetime | str | None = None,
    window_days: int = WINDOW_DAYS,
    session: Any | None = None,
    write_cache: bool = False,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """Compute outcome metrics from DB (if `session` given) or `runs_dir` files."""
    if session is not None:
        report = compute_outcomes_from_db(
            session,
            events=events,
            as_of=as_of,
            window_days=window_days,
        )
    else:
        docs = _iter_run_docs_from_dir(runs_dir)
        report = compute_outcomes_from_docs(
            docs,
            events=events,
            as_of=as_of,
            window_days=window_days,
        )

    if write_cache:
        target = cache_path if cache_path is not None else default_cache_path(runs_dir)
        atomic_io.write_json(target, report)
    return report


def refresh_outcomes_cache(
    *,
    runs_dir: Path | None = None,
    cache_path: Path | None = None,
    events: Iterable[dict[str, Any]] | None = None,
    as_of: datetime | str | None = None,
    window_days: int = WINDOW_DAYS,
    session: Any | None = None,
) -> dict[str, Any]:
    """Recompute outcome metrics and write them atomically to `runs/cache/outcomes.json`."""
    return compute_outcomes(
        runs_dir=runs_dir,
        events=events,
        as_of=as_of,
        window_days=window_days,
        session=session,
        write_cache=True,
        cache_path=cache_path,
    )


def load_outcomes_cache(
    cache_path: Path | None = None,
    *,
    runs_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Load cached outcomes report from `runs/cache/outcomes.json` if present."""
    target = cache_path if cache_path is not None else default_cache_path(runs_dir)
    if not target.exists():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def get_cell(
    report: dict[str, Any],
    *,
    agent: str | None,
    model: str | None,
    submodel: str | None,
    effort: str | None,
    task_kind: str | None,
    workflow: bool = False,
) -> dict[str, Any] | None:
    """Look up a 5-key cell (normal or workflow) in a computed outcomes report."""
    bucket_name = "workflow_cells" if workflow else "cells"
    bucket = report.get(bucket_name) or {}
    return bucket.get(cell_key_str((agent, model, submodel, effort, task_kind)))
