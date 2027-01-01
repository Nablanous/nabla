"""팀 점검 셈(`backend/team_review.py`)의 단위 시험(D914).

시계는 `today` 로 고정한다. 아홉 가지 제안 규칙의 문턱 양쪽, 가려진 실행 번호 격리,
손자 위임 대화, 앞 기간 부재, 루틴 이력 절단, 엔진 꺼짐, mock run 제외, 서버 없는 `data_root` 실행을 잰다.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from backend import atomic_io, engine_usage, projects, team_review
from backend.automations import store as auto_store
from backend.chat_engine import EngineError

TODAY = date(2026, 12, 31)
DAY_NOW = "2026-12-30"
DAY_BEFORE = "2026-12-20"
_SPAN_SEQ = [0]


@pytest.fixture(autouse=True)
def _reset_engine_ledger() -> None:
    engine_usage._reset_for_tests()
    yield
    engine_usage._reset_for_tests()


def _seed_root(root: Path) -> None:
    (root / "registry" / "roster").mkdir(parents=True, exist_ok=True)
    (root / "registry" / "automations").mkdir(parents=True, exist_ok=True)
    (root / "structures").mkdir(parents=True, exist_ok=True)
    (root / "audit").mkdir(parents=True, exist_ok=True)
    (root / "runs").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(root / "registry" / "models.json", [
        {
            "id": "claude",
            "name": "Claude",
            "provider": "anthropic",
            "interface": "cli",
            "command": "claude",
            "cli_model": "claude-opus-5-6",
            "submodels": ["claude-opus-5-6"],
            "efforts": ["low", "medium", "high", "max"],
            "available": True,
        },
        {
            "id": "codex",
            "name": "Codex",
            "provider": "openai",
            "interface": "cli",
            "command": "codex",
            "cli_model": "gpt-5-4",
            "submodels": ["gpt-5-4"],
            "efforts": ["low", "medium", "high", "xhigh"],
            "available": True,
        },
    ])


def _write_agent(
    root: Path,
    agent_id: str,
    name: str,
    *,
    model_id: str = "codex",
    submodel: str = "gpt-5-4",
    effort: str = "high",
    description: str = "",
    agent_class: str = "custom",
) -> None:
    doc = {
        "id": agent_id,
        "name": name,
        "version": 1,
        "source": "user" if agent_class == "custom" else "builtin",
        "provenance": {"made_as": "custom" if agent_class == "custom" else "base"},
        "enabled": True,
        "runtime": "cli",
        "description": description,
        "engine": {"model_id": model_id, "submodel": submodel},
        "harness": {"effort": effort},
    }
    atomic_io.write_json(root / "registry" / "roster" / f"{agent_id}.json", doc)


def _write_team(root: Path, team_id: str, name: str, nodes: list[dict[str, Any]], *, conductor: str) -> None:
    doc = {
        "meta": {"id": team_id, "name": name, "version": 1, "status": "saved", "description": ""},
        "graph": {"nodes": nodes, "edges": [], "parallel_groups": [], "final_output": conductor},
        "policy": {"orchestration": {"mode": "dynamic", "conductor": conductor}},
    }
    atomic_io.write_json(root / "structures" / f"{team_id}.json", doc)


def _append_turn(
    root: Path,
    *,
    day: str = DAY_NOW,
    thread_id: str,
    parent_thread_id: str | None = None,
    agent_id: str | None = None,
    instance: str = "claudeAgent",
    driver: str = "claudeAgent",
    model: str = "claude-opus-5-6",
    effort: str | None = None,
    tokens: int | None = 1000,
    floor: bool = False,
    seconds: float | None = 360.0,
    status: str = "completed",
    run_id: str = "run:redacted:%3Amcp%<redacted>%3Adelegate-task%<redacted>",
    attempt_id: str = "attempt:redacted:%3Amcp%<redacted>%3Adelegate-task%<redacted>",
    project_id: str | None = None,
) -> None:
    _SPAN_SEQ[0] += 1
    payload: dict[str, Any] = {
        "transport": "engine",
        "span_id": f"{engine_usage.SPAN_PREFIX}{_SPAN_SEQ[0]:032x}",
        "instance": instance,
        "driver": driver,
        "model": model,
        "status": status,
        "usage_status": "partial" if floor else ("complete" if tokens is not None else "unavailable"),
        "thread_id": thread_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "subagent": parent_thread_id is not None,
    }
    if tokens is not None:
        payload["tokens_total"] = tokens
    if floor:
        payload["floor"] = True
    if seconds is not None:
        payload["seconds"] = seconds
    if effort is not None:
        payload["effort"] = effort
    if parent_thread_id is not None:
        payload["parent_thread_id"] = parent_thread_id
    if project_id is not None:
        payload["project_id"] = project_id
    row = {
        "ts": f"{day}T12:00:00Z",
        "kind": "usage.sample",
        "session_id": f"chat:{thread_id}",
        "connection": "chat-engine",
        "agent_id": agent_id,
        "payload": payload,
    }
    atomic_io.append_jsonl(root / "audit" / f"{day}.jsonl", row)


def _write_routine(
    root: Path,
    ident: str,
    name: str,
    team_id: str,
    events: list[dict[str, Any]],
    *,
    notify_when: str = "changed",
) -> None:
    definition = {
        "id": ident,
        "kind": "routine",
        "name": name,
        "runner": "team",
        "owner": {"team_id": team_id},
        "notify": {"when": notify_when},
    }
    atomic_io.write_json(root / "registry" / "automations" / f"{ident}.json", definition)
    atomic_io.write_json(root / "automation-state" / ident / "events.json", events)


def _basic_team(root: Path, team_id: str = "app_team", name: str = "Nabla App") -> None:
    _write_agent(root, "lead_app", "App lead", model_id="claude", submodel="claude-opus-5-6", effort="max")
    _write_agent(root, "ui_dev", "UI developer", model_id="codex", submodel="gpt-5-4", effort="high", description="Builds React UI code")
    _write_agent(root, "copywriter", "Copywriter", model_id="claude", submodel="claude-opus-5-6", effort="max", description="Writes product copy")
    _write_team(
        root,
        team_id,
        name,
        [
            {"id": "lead-app", "kind": "agent", "agent_ref": "lead_app", "role": {"title": "App lead"}, "role_prompt": "Coordinate team"},
            {"id": "ui-dev", "kind": "agent", "agent_ref": "ui_dev", "role": {"title": "UI developer"}, "role_prompt": "Implement UI code"},
            {"id": "copy", "kind": "agent", "agent_ref": "copywriter", "role": {"title": "Copywriter"}, "role_prompt": "Write prose"},
        ],
        conductor="lead-app",
    )


def _seed_enough(root: Path, team_id: str = "app_team", count: int = 20, *, lead_tokens: int = 1000, ui_tokens: int = 1000) -> str:
    lead_thread = f"thread-lead-{team_id}"
    for i in range(count // 2):
        _append_turn(
            root,
            thread_id=lead_thread,
            agent_id=f"squad--{team_id}",
            model="claude-opus-5-6",
            driver="claudeAgent",
            tokens=lead_tokens,
            seconds=180.0,
        )
    for i in range(count - count // 2):
        _append_turn(
            root,
            thread_id=f"thread-ui-{team_id}-{i}",
            parent_thread_id=lead_thread,
            agent_id="ui_dev",
            model="gpt-5-4",
            driver="codex",
            tokens=ui_tokens,
            seconds=180.0,
        )
    return lead_thread


def test_enough_threshold_and_unused_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """차례가 ENOUGH(20) 미만이면 제안은 비고, 20 이상이면 차례가 0인 멤버에게 unused 가 선다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    _seed_enough(tmp_path, count=19)
    under = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert under["now"]["turns"] == 19
    assert under["before"] is None
    assert under["changes"] == []

    # 한 차례 더해 20 이 되면 unused 가 선다
    _append_turn(tmp_path, thread_id="thread-ui-extra", parent_thread_id="thread-lead-app_team", agent_id="ui_dev", tokens=1000)
    at = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert at["now"]["turns"] == 20
    assert any(
        c == {"kind": "unused", "title": "Copywriter was not used", "fact": "0 of 20 turns", "target": {"type": "member", "id": "copy"}}
        for c in at["changes"]
    )

    # Copywriter 가 한 번 일하면 unused 는 사라진다
    _append_turn(tmp_path, thread_id="thread-copy-1", parent_thread_id="thread-lead-app_team", agent_id="copywriter", tokens=500)
    used = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "unused" for c in used["changes"])


def test_failing_threshold_and_ignores_interrupted_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """한 사람 5차례 이상 · 실패 25% 이상만 failing 이고 interrupted/cancelled 는 실패로 세지 않는다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    lead_thread = "thread-lead-fail"
    for _ in range(16):
        _append_turn(root=tmp_path, thread_id=lead_thread, agent_id="squad--app_team", tokens=100)
    # 5회 중 1회 실패(20% < 25%) + interrupted/cancelled 는 세지 않음 -> failing 안 섬
    for i, st in enumerate(["failed", "interrupted", "cancelled", "completed", "completed"]):
        _append_turn(root=tmp_path, thread_id=f"ui-{i}", parent_thread_id=lead_thread, agent_id="ui_dev", status=st, tokens=100)
    below = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "failing" for c in below["changes"])

    # 실패 한 번 더 -> 6회 중 2회(33.3% >= 25%) -> failing 섬
    _append_turn(root=tmp_path, thread_id="ui-fail-2", parent_thread_id=lead_thread, agent_id="ui_dev", status="failed", tokens=100)
    above = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert any(
        c == {"kind": "failing", "title": "UI developer often fails", "fact": "2 of 6 turns", "target": {"type": "agent", "id": "ui_dev"}}
        for c in above["changes"]
    )


def test_lead_alone_thresholds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """리더 외 멤버가 둘 이상이고 리더 토큰이 75% 이상일 때만 lead_alone 이 선다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    # 74% -> 서지 않음
    _seed_enough(tmp_path, count=20, lead_tokens=740, ui_tokens=260)
    below = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "lead_alone" for c in below["changes"])

    # 리더 토큰 추가해 75% 이상 -> 섬
    _append_turn(tmp_path, thread_id="thread-lead-app_team", agent_id="squad--app_team", tokens=2000)
    above = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    lead_changes = [c for c in above["changes"] if c["kind"] == "lead_alone"]
    assert len(lead_changes) == 1
    assert lead_changes[0]["title"] == "App lead does most of the work"
    assert lead_changes[0]["target"] == {"type": "member", "id": "lead-app"}

    # 리더 외 멤버가 하나뿐인 팀에서는 토큰이 95%여도 lead_alone 이 서지 않는다
    _write_team(
        tmp_path,
        "small_team",
        "Small Team",
        [
            {"id": "lead-s", "kind": "agent", "agent_ref": "lead_app", "role": {"title": "Lead"}},
            {"id": "only-m", "kind": "agent", "agent_ref": "ui_dev", "role": {"title": "Dev"}},
        ],
        conductor="lead-s",
    )
    _seed_enough(tmp_path, team_id="small_team", count=20, lead_tokens=950, ui_tokens=50)
    small = team_review.review("small_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "lead_alone" for c in small["changes"])


def test_helper_thresholds_and_excludes_builtin_harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """팀에 없는 특화 에이전트가 5차례 이상 · 맡긴 차례의 10% 이상일 때 helper 가 서고, 기본 하네스는 제외된다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    _write_agent(tmp_path, "sec_rev", "Security reviewer", model_id="codex", submodel="gpt-5-4", description="Reviews security")
    _write_agent(tmp_path, "claude_base", "Claude", model_id="claude", submodel="claude-opus-5-6", agent_class="builtin")
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    lead_thread = _seed_enough(tmp_path, count=20)
    # 4번 도움(< 5) -> 서지 않음
    for i in range(4):
        _append_turn(tmp_path, thread_id=f"sec-{i}", parent_thread_id=lead_thread, agent_id="sec_rev", tokens=100)
    # 기본 하네스가 6번 도와도 helper 제안은 서지 않음
    for i in range(6):
        _append_turn(tmp_path, thread_id=f"base-{i}", parent_thread_id=lead_thread, agent_id="claude_base", tokens=100)
    below = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "helper" for c in below["changes"])

    # 지운 에이전트가 6번 도왔어도 팀에 넣을 수 없으니 말하지 않는다
    for i in range(6):
        _append_turn(tmp_path, thread_id=f"gone-{i}", parent_thread_id=lead_thread, agent_id="gone_agent", tokens=100)
    gone = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert all(c["kind"] != "helper" for c in gone["changes"])

    # 5번째 도움 -> 5 / (10 + 5 + 6 + 6) = 18.5% >= 10% -> 섬
    _append_turn(tmp_path, thread_id="sec-4", parent_thread_id=lead_thread, agent_id="sec_rev", tokens=100)
    above = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert any(
        c == {"kind": "helper", "title": "Security reviewer is not in this team", "fact": "Helped 5 times", "target": {"type": "agent", "id": "sec_rev"}}
        for c in above["changes"]
    )


def test_overlapping_quiet_notify_when_and_truncated_routine_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """루틴의 overlapping/quiet 문턱, notify.when 예외, 1,000줄 절단 시 rounds=null 처리."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    _seed_enough(tmp_path, count=20)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    # 1) overlapping (5/25 = 20%) + quiet (4/10 = 40%) 둘 다 문턱에 걸림
    events: list[dict[str, Any]] = []
    for i in range(20):
        at = f"{DAY_NOW}T10:{i:02d}:00Z"
        events.append({"at": at, "event": "automation.fired", "round": f"r{i}"})
        if i < 10:
            events.append({"at": at, "event": "automation.completed", "result": "completed", "round": f"r{i}"})
            if i < 4:
                events.append({"at": at, "event": "notify.suppressed", "round": f"r{i}"})
        elif i == 10:
            events.append({"at": at, "event": "automation.completed", "result": "failed", "round": f"r{i}"})
    for i in range(5):
        events.append({"at": f"{DAY_NOW}T11:{i:02d}:00Z", "event": "automation.skipped", "reason": "overlap"})
    _write_routine(tmp_path, "rt_app", "Nabla App", "app_team", events)

    res = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert res["now"]["rounds"] == {"started": 20, "quiet": 4, "overlapped": 5, "failed": 1}
    assert any(
        c == {"kind": "overlapping", "title": "Nabla App starts before the last round ends", "fact": "5 of 25 rounds skipped", "target": {"type": "routine", "id": "rt_app"}}
        for c in res["changes"]
    )
    assert any(
        c == {"kind": "quiet", "title": "Nabla App often finds nothing", "fact": "4 of 10 rounds", "target": {"type": "routine", "id": "rt_app"}}
        for c in res["changes"]
    )

    # 2) notify.when == every_run 이면 quiet 는 None 이고 quiet 제안도 서지 않는다
    _write_routine(tmp_path, "rt_app", "Nabla App", "app_team", events, notify_when="every_run")
    every = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert every["now"]["rounds"]["quiet"] is None
    assert all(c["kind"] != "quiet" for c in every["changes"])

    # 3) 1,000줄이 모두 기간 시작(2026-12-25)보다 늦으면 절단된 이력이므로 rounds=None 이고, 비율로 정하는 제안은 남은 회차로 낸다
    truncated = [{"at": f"{DAY_NOW}T12:00:00Z", "event": "automation.fired", "round": f"t{i}"} for i in range(auto_store._EVENT_LIMIT)]
    _write_routine(tmp_path, "rt_app", "Nabla App", "app_team", truncated)
    cut = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert cut["now"]["rounds"] is None
    assert all(c["kind"] not in ("overlapping", "quiet") for c in cut["changes"])
    _write_routine(tmp_path, "rt_app", "Nabla App", "app_team", [*truncated[len(events):], *events])
    rated = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert rated["now"]["rounds"] is None
    assert [c["fact"] for c in rated["changes"] if c["kind"] == "quiet"] == ["4 of 10 rounds"]

    # 4) 1,000줄이지만 가장 오래된 줄이 기간 시작 이전(2026-12-24)이면 기간 전체가 남았으므로 센다
    full = [{"at": "2026-12-24T12:00:00Z", "event": "automation.fired", "round": "old"}] + truncated[:-1]
    _write_routine(tmp_path, "rt_app", "Nabla App", "app_team", full)
    intact = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    assert intact["now"]["rounds"] is not None and intact["now"]["rounds"]["started"] == auto_store._EVENT_LIMIT - 1


def test_stronger_cheaper_and_same_maker_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """설정 제안(stronger · cheaper · same_maker)과 문턱(70% 제작사 일치)을 확인한다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    _write_agent(tmp_path, "sec_rev", "Security reviewer", model_id="codex", submodel="gpt-5-4", effort="high", description="Security review and audit")

    again = pytest.importorskip("backend.selection.again")

    def fake_advise(about, *, role, model, effort, efforts, selection=None):
        if model == "gpt-5-4" and role == "member":
            return {"kind": "stronger", "effort": "xhigh", "points": 17.7}
        if model == "claude-opus-5-6" and role == "member":
            return {"kind": "cheaper", "effort": "medium", "times": 0.22}
        return None

    monkeypatch.setattr(again, "advise", fake_advise)

    lead_thread = "thread-lead-sel"
    for _ in range(5):
        _append_turn(tmp_path, thread_id=lead_thread, agent_id="squad--app_team", model="claude-opus-5-6", driver="claudeAgent", tokens=1000)
    # 빌더: OpenAI 8000(80%), Anthropic 2000(20%) -> OpenAI 70% 이상
    for i in range(8):
        _append_turn(tmp_path, thread_id=f"ui-{i}", parent_thread_id=lead_thread, agent_id="ui_dev", model="gpt-5-4", driver="codex", effort="low", tokens=1000)
    for i in range(2):
        _append_turn(tmp_path, thread_id=f"copy-{i}", parent_thread_id=lead_thread, agent_id="copywriter", model="claude-opus-5-6", driver="claudeAgent", effort="max", tokens=1000)
    # 검토자(도우미): OpenAI 5차례 -> same_maker 섬
    for i in range(5):
        _append_turn(tmp_path, thread_id=f"rev-{i}", parent_thread_id=lead_thread, agent_id="sec_rev", model="gpt-5-4", driver="codex", tokens=500)

    res = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path)
    kinds = [c["kind"] for c in res["changes"]]
    assert "stronger" in kinds and "same_maker" in kinds and "cheaper" in kinds
    # 우선순위 순서: stronger -> same_maker -> ... -> cheaper
    assert kinds.index("stronger") < kinds.index("same_maker") < kinds.index("cheaper")
    assert any(c["title"] == "UI developer could use more effort" and c["fact"] == "xhigh scores 17.7 points higher" for c in res["changes"])
    assert any(c["title"] == "Security reviewer checks its own maker's work" and c["fact"] == "OpenAI checks OpenAI" for c in res["changes"])
    assert any(c["title"] == "Copywriter could use less effort" and c["fact"] == "medium is as good for this work at 22% of the cost" for c in res["changes"])


def test_redacted_run_id_isolation_and_grandchild_delegation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """가려진 runId 가 같아도 다른 팀의 차례가 섞이지 않고, 손자 위임 대화는 부모를 따라 제 팀으로 센다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path, "team_a", "Team A")
    _basic_team(tmp_path, "team_b", "Team B")
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    shared_redacted = "run:thread:command%3Amcp%<redacted>%3Adelegate-task%<redacted>"
    _append_turn(tmp_path, thread_id="t-a-lead", agent_id="squad--team_a", tokens=1000, run_id=shared_redacted)
    _append_turn(tmp_path, thread_id="t-a-child", parent_thread_id="t-a-lead", agent_id="ui_dev", tokens=2000, run_id=shared_redacted)
    _append_turn(tmp_path, thread_id="t-a-grand", parent_thread_id="t-a-child", agent_id="copywriter", tokens=3000, run_id=shared_redacted)

    _append_turn(tmp_path, thread_id="t-b-lead", agent_id="squad--team_b", tokens=99000, run_id=shared_redacted)
    _append_turn(tmp_path, thread_id="t-b-child", parent_thread_id="t-b-lead", agent_id="ui_dev", tokens=88000, run_id=shared_redacted)

    rev_a = team_review.review("team_a", "7d", today=TODAY, data_root=tmp_path)
    rev_b = team_review.review("team_b", "7d", today=TODAY, data_root=tmp_path)
    assert rev_a["now"]["turns"] == 3 and rev_a["now"]["tokens"] == 6000
    assert rev_b["now"]["turns"] == 2 and rev_b["now"]["tokens"] == 187000


def test_pull_requests_deduplication_engine_off_and_before_period(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """병합 PR 중복 제거 · 해시 threadId 매칭 · 앞 기간 비교 · 엔진 꺼짐(null)을 확인한다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    pkey = "github.com/org/demo"
    pid = projects.project_id(pkey)
    clone_dir = tmp_path / "demo-repo"
    clone_dir.mkdir()
    atomic_io.write_json(tmp_path / "config" / "projects.json", {
        "schema": 1,
        "projects": [{
            "project_key": pkey,
            "name": "Demo",
            "hidden": False,
            "default_branch": None,
            "worktree_root": None,
            "setup": [],
            "clones": [{"path": str(clone_dir), "primary": True}],
        }],
    })

    raw_child = "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Aui"
    hashed_child = engine_usage._atom(raw_child)
    _append_turn(tmp_path, day=DAY_NOW, thread_id="t-lead", agent_id="squad--app_team", project_id=pid, tokens=1000)
    _append_turn(tmp_path, day=DAY_NOW, thread_id=hashed_child, parent_thread_id="t-lead", agent_id="ui_dev", project_id=pid, tokens=1000)
    _append_turn(tmp_path, day=DAY_BEFORE, thread_id="t-lead", agent_id="squad--app_team", project_id=pid, tokens=500)

    def reader(_proj: dict[str, Any]) -> dict[str, Any]:
        return {
            "state": "ok",
            "rows": [
                {
                    "threadId": "t-lead",
                    "mergedPullRequests": [
                        {"url": "https://github.com/org/repo/pull/1", "mergedAt": "2026-12-30T15:00:00Z"},
                        {"url": "https://github.com/org/repo/pull/0", "mergedAt": "2026-12-20T15:00:00Z"},
                    ],
                },
                {
                    "threadId": raw_child,
                    "mergedPullRequests": [
                        {"url": "https://github.com/org/repo/pull/1", "mergedAt": "2026-12-30T15:00:00Z"},  # 중복 URL
                        {"url": "https://github.com/org/repo/pull/2", "mergedAt": "2026-12-29T10:00:00Z"},
                    ],
                },
                {
                    "threadId": "unrelated-thread",
                    "mergedPullRequests": [{"url": "https://github.com/org/repo/pull/99", "mergedAt": "2026-12-30T15:00:00Z"}],
                },
            ],
            "archived": [
                {
                    "threadId": "t-lead",
                    "mergedPullRequests": [{"url": "https://github.com/org/repo/pull/3", "mergedAt": "2026-12-25T12:00:00Z"}],
                }
            ],
        }

    ok = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path, read_sessions=reader)
    assert ok["now"]["pull_requests"] == 3
    assert ok["before"] is not None and ok["before"]["pull_requests"] == 1 and ok["before"]["turns"] == 1

    off = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path, read_sessions=lambda _p: {"state": "off"})
    assert off["now"]["pull_requests"] is None

    def broken(_proj: dict[str, Any]) -> dict[str, Any]:
        raise EngineError(503, "unreachable", "Engine unreachable")

    err = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path, read_sessions=broken)
    assert err["now"]["pull_requests"] is None

    # 세션 목록에서 팀의 대화를 만나지 못하면 0 이 아니라 모름이다
    unseen = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path, read_sessions=lambda _p: {"state": "ok", "rows": [], "archived": []})
    assert unseen["now"]["pull_requests"] is None


def test_pull_requests_count_when_the_ledger_names_no_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """워크트리에서 돈 차례에는 프로젝트가 적히지 않는다 - 등록한 프로젝트의 세션에서 팀의 대화를 찾아 센다."""
    _seed_root(tmp_path)
    _basic_team(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))
    atomic_io.write_json(tmp_path / "config" / "projects.json", {
        "schema": 1,
        "projects": [
            {"project_key": f"github.com/org/{name}", "name": name, "hidden": False, "default_branch": None, "worktree_root": None, "setup": [],
             "clones": [{"path": str(tmp_path / name), "primary": True}]}
            for name in ("other", "demo")
        ],
    })
    _append_turn(tmp_path, thread_id="t-lead", agent_id="squad--app_team", tokens=1000)

    def reader(project: dict[str, Any]) -> dict[str, Any]:
        merged = [{"url": "https://github.com/org/demo/pull/7", "mergedAt": "2026-12-30T15:00:00Z"}]
        return {"state": "ok", "rows": [{"threadId": "t-lead", "mergedPullRequests": merged}] if project["name"] == "demo" else []}

    doc = team_review.review("app_team", "7d", today=TODAY, data_root=tmp_path, read_sessions=reader)
    assert doc["now"]["pull_requests"] == 1


def test_run_ledger_includes_real_runs_excludes_mock_and_uses_data_root_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """실제 run.json 은 합산하고 mock run 은 빼며, NABLA_ROOT 가 다른 빈 폴더여도 data_root 만으로 돌아야 한다."""
    other_root = tmp_path / "empty_env_root"
    other_root.mkdir()
    data_root = tmp_path / "real_data"
    _seed_root(data_root)
    _basic_team(data_root)
    monkeypatch.setenv("NABLA_ROOT", str(other_root))
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))

    real_run = {
        "run_id": "run_real_1",
        "timestamp": f"{DAY_NOW}T14:00:00Z",
        "status": "completed",
        "structure": {"meta": {"id": "app_team", "name": "Nabla App"}},
        "node_executions": [
            {
                "node_id": "ui-dev",
                "agent_id": "ui_dev",
                "model": "codex",
                "submodel": "gpt-5-4",
                "status": "ok",
                "seconds": 1800,
                "tokens": {"input": 4000, "output": 1000},
            }
        ],
    }
    mock_run = {
        "run_id": "run_mock_1",
        "timestamp": f"{DAY_NOW}T15:00:00Z",
        "status": "completed",
        "mock_run": True,
        "structure": {"meta": {"id": "app_team", "name": "Nabla App"}},
        "node_executions": [
            {
                "node_id": "ui-dev",
                "agent_ref": "ui_dev",
                "model_id": "codex",
                "status": "ok",
                "seconds": 7200,
                "tokens": {"input": 999999, "output": 1},
            }
        ],
    }
    atomic_io.write_json(data_root / "runs" / DAY_NOW / "run_real_1" / "run.json", real_run)
    atomic_io.write_json(data_root / "runs" / DAY_NOW / "run_mock_1" / "run.json", mock_run)

    res = team_review.review("app_team", "7d", today=TODAY, data_root=data_root)
    assert res["now"]["turns"] == 1
    assert res["now"]["tokens"] == 5000
    assert res["now"]["hours"] == 0.5
    ui = next(p for p in res["now"]["people"] if p["agent_id"] == "ui_dev")
    assert ui["turns"] == 1 and ui["tokens"] == 5000

    with pytest.raises(KeyError):
        team_review.review("missing_team", "7d", today=TODAY, data_root=data_root)
    with pytest.raises(ValueError):
        team_review.review("app_team", "90d", today=TODAY, data_root=data_root)
