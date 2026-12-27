"""Database parity and migration tests for outcome metrics (orchestration PRD §3.6, R6).

Verifies:
- Migration `0004` adds `effort` and `task_kind` columns to `run_calls`.
- `db.index_run` populates `run_calls.effort` and `run_calls.task_kind` from `call_executions[]`
  (and fallback `node_executions[]`).
- `backend.outcomes.compute_outcomes` produces identical results in file mode (`runs_dir`) and
  SQLAlchemy DB mode (`session`).
"""

from __future__ import annotations
from _optional import needs_index_workspace

from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from backend import atomic_io, db, outcomes, storage

AS_OF = "2026-10-14T12:00:00Z"


@pytest.fixture
def outcomes_db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    url = f"sqlite:///{(tmp_path / 'outcomes.db').as_posix()}"
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    rev = db.upgrade()
    yield rev
    db.reset()


def _sample_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for i in range(6):
        run_id = f"db_or3_{i}"
        cost_call_1 = round(0.05 * (i + 1), 4)
        cost_call_2 = round(0.02 * (i + 1), 4)
        runs.append(
            {
                "run_id": run_id,
                "timestamp": f"2026-10-0{i + 1}T10:00:00Z",
                "started_at": f"2026-10-0{i + 1}T10:00:00Z",
                "completed_at": f"2026-10-0{i + 1}T10:01:00Z",
                "status": "completed",
                "mock_run": False,
                "structure": {
                    "meta": {"id": "team-or3", "name": "Team OR3"},
                    "graph": {
                        "nodes": [
                            {"id": "impl", "type": "model", "agent": "impl", "model": "codex", "task_kind": "coding"},
                            {"id": "rev", "type": "model", "agent": "reviewer", "model": "claude-code", "task_kind": "verification"},
                        ],
                        "edges": [{"from": "impl", "to": "rev"}],
                    },
                },
                "node_executions": [
                    {
                        "node_id": "impl",
                        "node_type": "model",
                        "agent_id": "impl",
                        "model": "codex",
                        "submodel": "gpt-5.4",
                        "effort": "xhigh",
                        "task_kind": "coding",
                        "fanout": "off",
                        "confidence": "exact",
                        "answer_source": "stdout",
                        "status": "error" if i == 5 else "ok",
                        "duration_s": float(10 * (i + 1)),
                        "cost_usd": round(cost_call_1 + cost_call_2, 4),
                    },
                    {
                        "node_id": "rev",
                        "node_type": "model",
                        "agent_id": "reviewer",
                        "model": "claude-code",
                        "submodel": "claude-fable-5-1",
                        "effort": "high",
                        "task_kind": "verification",
                        "fanout": "none",
                        "confidence": "exact",
                        "answer_source": "stdout",
                        "status": "ok",
                        "duration_s": 5.0,
                        "cost_usd": 0.01,
                        "output_parsed": {"verdict": "fail" if i == 4 else "pass"},
                    },
                    {
                        "node_id": "wf",
                        "node_type": "model",
                        "agent_id": "impl",
                        "model": "codex",
                        "submodel": "gpt-5.4",
                        "effort": "xhigh",
                        "task_kind": "coding",
                        "fanout": "on",
                        "confidence": "exact",
                        "answer_source": "stdout",
                        "status": "ok",
                        "duration_s": 25.0,
                        "cost_usd": 0.12,
                    },
                ],
                "call_executions": [
                    {
                        "seq": 0,
                        "node": "impl",
                        "agent": "impl",
                        "model": "codex",
                        "submodel": "gpt-5.4",
                        "effort": "xhigh",
                        "task_kind": "coding",
                        "transport": "headless",
                        "cost_usd": cost_call_1,
                        "seconds": float(5 * (i + 1)),
                        "status": "ok",
                    },
                    {
                        "seq": 1,
                        "node": "impl",
                        "agent": "impl",
                        "model": "codex",
                        "submodel": "gpt-5.4",
                        "effort": "xhigh",
                        "task_kind": "coding",
                        "transport": "headless",
                        "cost_usd": cost_call_2,
                        "seconds": float(5 * (i + 1)),
                        "status": "error" if i == 5 else "ok",
                    },
                    {
                        "seq": 2,
                        "node": "rev",
                        "agent": "reviewer",
                        "model": "claude-code",
                        "submodel": "claude-fable-5-1",
                        "effort": "high",
                        "task_kind": "verification",
                        "transport": "headless",
                        "cost_usd": 0.01,
                        "seconds": 5.0,
                        "status": "ok",
                    },
                    {
                        "seq": 3,
                        "node": "wf",
                        "agent": "impl",
                        "model": "codex",
                        "submodel": "gpt-5.4",
                        "effort": "xhigh",
                        "task_kind": "coding",
                        "transport": "headless",
                        "cost_usd": 0.12,
                        "seconds": 25.0,
                        "status": "ok",
                    },
                ],
            }
        )
    # Include a mock run to verify both file and DB modes exclude it identically
    runs.append(
        {
            "run_id": "db_or3_mock",
            "timestamp": "2026-10-08T10:00:00Z",
            "started_at": "2026-10-08T10:00:00Z",
            "status": "completed",
            "mock_run": True,
            "structure": {"meta": {"id": "team-or3", "name": "Team OR3"}, "graph": {"nodes": [], "edges": []}},
            "node_executions": [],
            "call_executions": [],
        }
    )
    return runs


@needs_index_workspace
def test_run_calls_effort_and_task_kind_indexed_and_file_db_parity(outcomes_db):
    """R6: migration 0004 indexes effort & task_kind on run_calls and file/DB outcomes match identically."""
    from backend import db, storage

    assert outcomes_db == db.head_revision()         # 0004 위에 뒤 판이 얹혀도 그 판의 열은 그대로다
    runs_dir = storage.runs_dir()
    sample_docs = _sample_runs()

    for doc in sample_docs:
        rfile = runs_dir / doc["timestamp"][:10] / f"run_{doc['run_id']}" / "run.json"
        atomic_io.write_json(rfile, doc)
        assert db.index_run_file(rfile) == "indexed"

    with Session(db.engine()) as session:
        rows = session.execute(
            sa.select(db.run_calls).where(db.run_calls.c.run_id == "db_or3_0").order_by(db.run_calls.c.seq)
        ).mappings().all()
        assert len(rows) == 4
        assert rows[0]["effort"] == "xhigh"
        assert rows[0]["task_kind"] == "coding"
        assert rows[2]["effort"] == "high"
        assert rows[2]["task_kind"] == "verification"

        events = [
            {
                "kind": "review.posted",
                "ref": "PR-99",
                "ts": "2026-10-12T00:00:00Z",
                "confidence": "exact",
                "agent_id": "pr-only-agent",
                "peer_agent_id": "reviewer",
                "model": "codex",
                "submodel": "gpt-5.4",
                "effort": "high",
                "task_kind": "coding",
                "fanout": "off",
                "verdict": "approved",
            }
        ]

        file_report = outcomes.compute_outcomes(runs_dir=runs_dir, events=events, as_of=AS_OF)
        db_report = outcomes.compute_outcomes(session=session, events=events, as_of=AS_OF)

    assert db_report == file_report
    impl_cell = outcomes.get_cell(
        db_report,
        agent="impl",
        model="codex",
        submodel="gpt-5.4",
        effort="xhigh",
        task_kind="coding",
    )
    assert impl_cell is not None
    # Each task sums two calls: (0.05 + 0.02) * (i + 1) = 0.07 * (i + 1) for i in 0..5 -> median is 0.07 * 3.5 = 0.245
    assert impl_cell["median_usd_per_task"]["value"] == 0.245
    assert impl_cell["median_usd_per_task"]["measured_share"] == 1.0
