"""명시된 span의 접기는 행 순서와 무관하고 모르는 경계를 지어내지 않는다."""
import itertools
import json

import pytest

from backend import tracking


def row(ident, kind, stamp, span="turn:s:1", **payload):
    return {"event_id": ident, "kind": kind, "ts": stamp, "agent_id": "worker",
            "task_id": "task_a", "session_id": "s", "turn": 1,
            "summary": "original text must stay out", "detail": "original detail must stay out",
            "payload": {"span_id": span, "parent_span_id": "session:s", **payload}}


def test_span_start_end_fold_is_deterministic_for_every_input_permutation():
    rows = [
        row("start", "node_start", "2026-10-22T10:00:00.000Z"),
        row("end", "node_end", "2026-10-22T10:00:02.000Z", status="failed", error_kind="timeout"),
        row("usage", "usage.sample", "2026-10-22T10:00:01.500Z", span="usage:r:1",
            seconds=1, tokens_total=9, estimated=True),
        row("tool", "tool.call", "2026-10-22T10:00:01.000Z", span="tool:r:1"),
    ]
    expected = tracking.fold_spans(rows)
    assert all(tracking.fold_spans(permutation) == expected for permutation in itertools.permutations(rows))
    spans = {span["span_id"]: span for span in expected}
    turn = spans["turn:s:1"]
    assert turn["kind"] == "turn" and turn["parent_span_id"] == "session:s"
    assert turn["started_at"] == "2026-10-22T10:00:00.000Z"
    assert turn["ended_at"] == "2026-10-22T10:00:02.000Z" and turn["seconds"] == 2
    assert turn["status"] == "failed" and turn["error_kind"] == "timeout"
    assert spans["usage:r:1"]["kind"] == "usage"  # WP07이 LLM 호출을 관측한다.
    assert spans["usage:r:1"]["started_at"] == "2026-10-22T10:00:00.500Z"
    assert spans["usage:r:1"]["tokens_total"] == 9
    assert spans["tool:r:1"]["seconds"] == 0
    assert "original" not in json.dumps(expected)


def test_end_only_duration_point_unknown_start_and_missing_id():
    rows = [
        row("end", "turn.completed", "2026-10-22T00:00:01.000Z", seconds=2.5, status="ok"),
        row("unknown", "usage.sample", "2026-10-22T00:00:01.000Z", span="unknown"),
        {"kind": "turn.completed", "ts": "2026-10-22T00:00:01.000Z", "payload": {"seconds": 1}},
    ]
    result = {span["span_id"]: span for span in tracking.fold_spans(rows)}
    assert set(result) == {"turn:s:1", "unknown"}
    assert result["turn:s:1"]["started_at"] == "2026-10-21T23:59:58.500Z"
    assert result["turn:s:1"]["seconds"] == 2.5
    assert result["unknown"]["started_at"] is None and result["unknown"]["seconds"] is None


def test_explicit_start_wins_and_duplicate_tie_order_is_stable():
    first = row("same", "turn.completed", "2026-10-22T10:00:04.000Z", status="ok", seconds=1,
                started_at="2026-10-22T10:00:00.000Z")
    second = row("same", "turn.completed", "2026-10-22T10:00:04.000Z", status="failed", seconds=1,
                 started_at="2026-10-22T10:00:00.000Z")
    result = tracking.fold_spans([first, first, second])
    assert result == tracking.fold_spans([second, first, first])
    assert result[0]["started_at"] == "2026-10-22T10:00:00.000Z"
    assert result[0]["event_ids"] == ["same"] and result[0]["seconds"] == 1


def test_bad_times_duration_values_and_untrusted_shapes_do_not_break_fold():
    rows = [None, [], {"kind": [], "ts": "2026-10-22", "span_id": "bad"},
            row("bad-ts", "turn.completed", "invalid", span="bad-ts"),
            row("nan", "turn.completed", "2026-10-22T10:00:00.000Z", span="nan", seconds=float("nan")),
            row("inf", "turn.completed", "2026-10-22T10:00:00.000Z", span="inf", seconds=float("inf")),
            row("huge", "turn.completed", "2026-10-22T10:00:00.000Z", span="huge", seconds=1e308),
            row("bool", "turn.completed", "2026-10-22T10:00:00.000Z", span="bool", seconds=True)]
    result = {span["span_id"]: span for span in tracking.fold_spans(rows)}
    assert set(result) == {"nan", "inf", "huge", "bool"}
    assert all(span["started_at"] is None for span in result.values())
    assert result["nan"]["seconds"] is None and result["inf"]["seconds"] is None


@pytest.mark.parametrize("field", ["event_id", "agent_id", "peer_agent_id", "task_id", "session_id", "run_id", "node", "ref", "project_key"])
@pytest.mark.parametrize("malformed", [[], {}, True, 1])
def test_wrong_correlation_types_leave_following_span_intact(field, malformed):
    bad = row("bad", "turn.completed", "2026-10-22T10:00:00.000Z", span="bad")
    bad[field] = malformed
    good = row("good", "turn.completed", "2026-10-22T10:00:01.000Z", span="good", seconds=1)
    assert [span["span_id"] for span in tracking.fold_spans([bad, good])] == ["good"]


def test_huge_or_wrong_span_metadata_never_reaches_unsafe_serialization():
    bad = row("bad", "turn.completed", "2026-10-22T10:00:00.000Z", span="bad", seconds=10**5000,
              tokens_total=10**5000, tokens_in={}, tokens_out=[], parent_span_id={}, status={"bad": "shape"})
    good = row("good", "turn.completed", "2026-10-22T10:00:01.000Z", span="good", seconds=1)
    spans = {span["span_id"]: span for span in tracking.fold_spans([bad, good])}
    assert set(spans) == {"bad", "good"}
    assert spans["bad"]["parent_span_id"] is None and spans["bad"]["seconds"] is None
    assert spans["bad"].get("tokens_total") is None and spans["bad"]["status"] is None
    json.dumps(spans, allow_nan=False)
