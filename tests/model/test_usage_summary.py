"""Usage 화면의 한 벌(`backend/usage_summary.py`, D671) - run 원장 + 엔진의 턴 보고(계약 4.3b), 한 턴은 한 번.

run 재료는 `tests/_usage_api_cost.py` 의 지어낸 레지스트리 · 로스터다(모델 `acme-*`). 엔진 턴은 `engine_usage.record` 가 임시 데이터 뿌리의 감사 원장에 적은
줄이다 - 실제 엔진 · CLI 는 뜨지 않는다. 기준일은 `today=` 로 못 박고, 엔진 턴의 끝난 시각은 UTC 정오라 어느 시간대에서 읽어도 같은 날이다.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest

from backend import chat_engine, chat_engines, engine_threads, engine_usage, storage, usage_summary

from _chat_engine_world import saved_team
from _usage_api_cost import TODAY, call, make_world, tk, usd, write_run


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")     # 지어낸 팀을 이 저장소의 structures/ 에 쓰지 않는다
    engine_usage._reset_for_tests()
    folders = {"C:\\work\\web-app": "proj-web", "C:/work/web-app/sub": "proj-web"}
    monkeypatch.setattr(engine_usage, "project_key", lambda path: folders.get(path) if path else None)            # run 의 작업 폴더
    monkeypatch.setattr(engine_usage, "reported_project_key", lambda path: folders.get(path) if path else None)   # 엔진이 보고한 폴더
    monkeypatch.setattr(usage_summary, "_project_names", lambda: {"proj-web": "Web app"})
    yield root
    engine_usage._reset_for_tests()


def turn(n: int, *, agent=None, instance="claudeAgent", model="claude-sonnet-5-5", day=TODAY, main=(1000, 100), other=None,
         status="complete", subagents=False, path="C:\\work\\web-app", thread=None, parent=None, subagent=False) -> dict:
    tid = thread or f"thread-{n}"
    return {"threadId": tid, "runId": f"run:thread:{tid}:ordinal:1", "attemptId": None,
            "providerTurnId": f"provider-turn:{n}", "status": "completed", "startedAt": f"{day}T11:59:00Z",
            "completedAt": f"{day}T12:00:00Z", "instanceId": instance, "driver": "claudeAgent", "agentId": agent, "model": model,
            "turnTokenUsage": {"inputTokens": main[0], "outputTokens": main[1], "cachedInputTokens": 0, "cacheCreationTokens": None,
                               "reasoningTokens": None, "usageStatus": status, "models": None, "hasSubagents": subagents,
                               "otherUsage": {"inputTokens": other[0], "outputTokens": other[1]} if other else None},
            "workspacePath": path, "subagent": subagent, "parentThreadId": parent}


def report(root, body) -> dict:
    return engine_usage.record({"id": chat_engine.CONNECTION_ID}, body, data_root=root)


def summary(root, period="7d"):
    return usage_summary.summary(period, today=TODAY, data_root=root)


def row(out, dim, ident):
    return next(r for r in out["breakdown"][dim] if r["id"] == ident)


def test_an_empty_period_has_zero_turns_and_says_the_engine_has_not_reported(world):
    out = summary(world)
    assert out["engine"]["reporting"] is False
    assert out["totals"]["turns"] == 0 and out["totals"]["tokens"] is None
    assert all(rows == [] for rows in out["breakdown"].values())
    assert [d["date"] for d in out["days"]] == [f"2026-10-{d}" for d in range(15, 22)]


def test_an_engine_instance_nabla_has_no_name_for_reads_the_name_agent_hub_shows(world, monkeypatch):
    """플랫폼 N7 - Nabla 의 표에 없는 instance(엔진이 더한 `devReplay`)는 날 id 가 아니라 엔진 목록의 이름(Agent Hub 가 그리는 그것)이다. 모르는 instance 는 그 id."""
    listing = {"drivers": [{"driver": "claudeAgent", "displayName": "Claude", "defaultInstanceId": "claudeAgent", "secondAccounts": True},
                           {"driver": "acpRegistry", "displayName": "ACP Registry", "defaultInstanceId": None, "secondAccounts": False}],
               "instances": [{"instanceId": "devReplay", "driver": "acpRegistry", "kind": "added", "displayName": "Replay (dev)"}],
               "keepAwake": None, "runningKnown": True, "appliedRevision": "r1"}
    monkeypatch.setattr(engine_threads, "_call", lambda method, path, **kwargs: listing)
    assert chat_engines.read_engine()[0] is not None
    assert report(world, turn(1, instance="devReplay")) == {"recorded": True}
    assert report(world, turn(2, instance="work")) == {"recorded": True}
    out = summary(world)
    assert (row(out, "agent", "basic:devReplay")["name"], row(out, "agent", "basic:devReplay")["kind"]) == ("Replay (dev)", "chat")
    assert row(out, "agent", "basic:work")["name"] == "work"


def test_a_chat_row_names_the_agent_that_owns_the_account(world, monkeypatch):
    """Chat 에서 쓴 양은 그 계정으로 도는 설치된 에이전트의 것이기도 하다(`agent_id`) - 사용량 창이 그 에이전트의 줄에 더한다. 다른 연결의 엔진은 이 PC 의 에이전트가 아니다."""
    rows = {"codex_off": ("codex", False), "codex": ("codex", True), "codex_two": ("codex", True), "claude_work": ("hub-claude_work", True), "api_only": (None, True)}
    monkeypatch.setattr(chat_engines, "_accounts", lambda *, assess_setup=True: (
        {}, [], {aid: {"instanceId": instance, "live": live} for aid, (instance, live) in rows.items()}))
    for n, instance in enumerate(("codex", "hub-claude_work", "work"), start=1):
        assert report(world, turn(n, instance=instance)) == {"recorded": True}
    assert engine_usage.record({"id": "second-engine"}, turn(4, instance="codex"), data_root=world) == {"recorded": True}
    out = summary(world)
    assert row(out, "agent", "basic:codex")["agent_id"] == "codex" and row(out, "agent", "basic:codex")["turns"] == 1
    assert row(out, "agent", "basic:hub-claude_work")["agent_id"] == "claude_work"
    assert "agent_id" not in row(out, "agent", "basic:work") and "agent_id" not in row(out, "agent", "basic:codex@second-engine")


def test_a_deleted_agent_keeps_a_readable_name(world):
    """지운 에이전트의 쓰임은 남는다 - 이름은 id 의 낱말이다(Chat 과 Workspace 도 그렇게 읽는다)."""
    assert report(world, turn(1, agent="desk_helper", instance="nabla-desk_helper")) == {"recorded": True}
    assert row(summary(world), "agent", "desk_helper")["name"] == "Desk helper"


def test_a_teams_chat_is_counted_under_its_lead_and_team_and_a_deleted_team_falls_back(world):
    saved_team("repo_care", "저장소 관리팀", lead="alpha")
    for n, agent in enumerate(("squad--repo_care", "squad--old_checks"), start=1):
        assert report(world, turn(n, agent=agent, instance=f"nabla-{agent}")) == {"recorded": True}
    out = summary(world)
    assert (row(out, "agent", "alpha")["name"], row(out, "agent", "alpha")["turns"]) == ("Alpha", 1)
    assert row(out, "team", "repo_care")["name"] == "저장소 관리팀"
    assert row(out, "agent", "squad--old_checks")["name"] == "Old checks"          # 지운 팀
    assert row(out, "team", "old_checks")["name"] == "Old checks"


def test_a_read_with_many_second_account_turns_reads_the_roster_once(world, monkeypatch):
    """플랫폼 N7 수정 2 - 둘째 계정(`hub-*`)의 이름은 로스터의 계정 이름표다. 한 읽기가 턴마다 로스터 전체를 읽으면 30일 · 90일에 수십 초가 들었다 -
    이름은 읽기 하나에 instance 하나당 한 번 짓고, 로스터는 한 번만 읽는다."""
    reads = []
    second = {"instanceId": "hub-claude-team", "driver": "claudeAgent", "account": "second", "harness": None, "label": "team", "name": "Claude Code team"}
    def accounts(*, assess_setup=True):
        assert assess_setup is False
        reads.append(1)
        return {}, [second], {}

    monkeypatch.setattr(chat_engines, "_accounts", accounts)
    for n in range(1, 41):
        assert report(world, turn(n, instance="hub-claude-team")) == {"recorded": True}
    out = summary(world)
    assert row(out, "agent", "basic:hub-claude-team")["name"] == "Claude Code (team)"
    assert row(out, "agent", "basic:hub-claude-team")["turns"] == 40
    assert len(reads) == 1
    summary(world)
    assert len(reads) == 2                                                                    # 다음 읽기는 로스터를 다시 본다(바뀐 이름표를 읽는다)


def test_periods_are_local_calendar_days_including_today(world):
    assert usage_summary.window("today", today=TODAY)["days"] == ["2026-10-21"]
    assert len(usage_summary.window("90d", today=TODAY)["days"]) == 90
    with pytest.raises(ValueError):
        usage_summary.window("all", today=TODAY)


def test_a_chat_turn_counts_its_main_and_other_usage_once_and_never_has_a_cost(world):
    assert report(world, turn(1, main=(41230, 812), other=(52100, 1430), subagents=True)) == {"recorded": True}
    assert report(world, turn(1, main=(41230, 812), other=(52100, 1430), subagents=True)) == {"recorded": False}
    out = summary(world)
    expected = 41230 + 812 + 52100 + 1430
    assert out["engine"]["reporting"] is True
    assert (out["totals"]["turns"], out["totals"]["chat_turns"], out["totals"]["tokens"], out["totals"]["chat_tokens"]) == (1, 1, expected, expected)
    assert out["totals"]["cost_usd"] is None and out["totals"]["cost_reason"] == "subscription"
    claude = row(out, "agent", "basic:claudeAgent")
    assert (claude["name"], claude["kind"], claude["tokens"]) == ("Claude", "chat", expected)
    assert row(out, "model", "claude-sonnet-5-5")["turns"] == 1
    assert row(out, "project", "proj-web")["name"] == "Web app"
    assert row(out, "team", None)["kind"] == "none"
    today = out["days"][-1]
    assert (today["date"], today["chat_tokens"], today["run_tokens"]) == (str(TODAY), expected, 0)


def test_a_turn_whose_subagent_tokens_are_unknown_is_a_floor(world):
    report(world, turn(1, subagents=True))                      # hasSubagents 인데 otherUsage 가 없다
    report(world, turn(2, status="partial"))
    report(world, turn(3, main=(None, None), status="unavailable"))
    out = summary(world)
    assert out["totals"]["floor_turns"] == 2                    # 셀 수 없는 몫이 있는 두 턴
    assert out["totals"]["unknown_token_turns"] == 1            # 수를 하나도 모르는 턴은 0 이 아니라 모름이다
    assert out["totals"]["tokens"] == 2 * 1100


def test_runs_and_chat_share_one_screen_without_double_counting(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1_000_000, 100_000)), call("seat-cli", "seat", tk(100, 100))],
              structure={"meta": {"id": "review-team", "name": "Review team"}}, workspace={"path": "C:/work/web-app/sub"})
    report(world, turn(1, agent="alpha", main=(500, 50)))
    out = summary(world)
    totals = out["totals"]
    assert (totals["turns"], totals["run_turns"], totals["chat_turns"]) == (3, 2, 1)
    assert totals["tokens"] == 1_100_000 + 200 + 550 and totals["run_tokens"] == 1_100_200 and totals["chat_tokens"] == 550
    # API 비용은 종량 호출의 토큰 × 카탈로그 단가뿐이다 - 저장된 999 달러도, 구독 호출 · 엔진 턴도 들지 않는다
    assert totals["cost_usd"] == pytest.approx(usd(1_000_000, 100_000), abs=1e-9)
    alpha = row(out, "agent", "alpha")
    assert (alpha["turns"], alpha["chat_turns"], alpha["run_turns"]) == (2, 1, 1)
    assert alpha["cost_usd"] == pytest.approx(usd(1_000_000, 100_000), abs=1e-9)
    assert row(out, "agent", "seat")["cost_usd"] is None and row(out, "agent", "seat")["cost_reason"] == "subscription"
    team = row(out, "team", "review-team")
    assert (team["name"], team["turns"]) == ("Review team", 2)
    assert row(out, "team", None)["turns"] == 1                # 채팅 턴은 팀이 없다
    assert row(out, "project", "proj-web")["turns"] == 3        # run 의 작업 폴더와 엔진 턴의 폴더가 같은 프로젝트다
    assert sum(r["turns"] for r in out["breakdown"]["model"]) == totals["turns"]


def test_a_metered_call_the_catalog_cannot_price_is_unknown_not_zero(world):
    write_run(world, "r1", f"{TODAY}T12:00:00", [call("noprice-api", "beta", tk(7, 7))])
    beta = row(summary(world), "agent", "beta")
    assert beta["cost_usd"] is None and beta["cost_reason"] == "unpriced" and beta["unpriced_turns"] == 1


def test_mock_runs_and_turns_outside_the_period_are_left_out(world):
    write_run(world, "m", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(9, 9))], mock_run=True)
    write_run(world, "old", "2026-09-01T12:00:00", [call("acme-api", "alpha", tk(9, 9))])
    report(world, turn(1, day="2026-09-01"))
    out = summary(world)
    assert out["totals"]["turns"] == 0
    assert out["engine"]["reporting"] is True                 # 보고는 왔다 - 이 기간에 없을 뿐이다
    assert summary(world, "90d")["totals"]["turns"] == 2


def test_the_once_only_key_survives_a_restart(world):
    report(world, turn(1))
    engine_usage._reset_for_tests()                             # 프로세스가 새로 뜬 것처럼 기억을 비운다 - 원장에서 열쇠를 다시 모은다
    assert report(world, turn(1)) == {"recorded": False}
    assert summary(world)["totals"]["turns"] == 1


def test_a_failed_initial_read_is_retried_before_any_new_turn_is_written(world, monkeypatch):
    assert report(world, turn(1)) == {"recorded": True}
    engine_usage._reset_for_tests()
    day, = engine_usage._audit_files(world)
    earlier = day.with_name("2001-01-01.jsonl")
    earlier.write_bytes(_turn_line(2))
    original = Path.open
    attempts = []

    def flaky(path, *args, **kwargs):
        if path == day and args == ("rb",):
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError("busy")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", flaky)
    with pytest.raises(chat_engine.EngineError) as error:
        report(world, turn(1))
    assert (error.value.status, error.value.code) == (503, "not_recorded")
    assert report(world, turn(1)) == report(world, turn(2)) == {"recorded": False}
    assert len(attempts) == 2
    assert report(world, turn(3)) == {"recorded": True}
    assert len(engine_usage.rows(world)) == 3


def test_concurrent_retries_only_record_one_turn(world):
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(lambda _: report(world, turn(1)), range(8)))
    assert answers.count({"recorded": True}) == 1
    assert answers.count({"recorded": False}) == 7
    assert len(engine_usage.rows(world)) == 1


def _turn_line(n):
    doc = {"kind": engine_usage.KIND, "payload": {"transport": "engine", "span_id": engine_usage.span_of(f"provider-turn:{n}"),
           "tokens_total": n, "model": "질문", "completed_at": f"{TODAY}T12:00:00Z"}}
    return (json.dumps(doc, ensure_ascii=False) + "\n").encode()


def _day(root):
    folder = root / "audit"
    folder.mkdir(exist_ok=True)
    return folder / f"{TODAY}.jsonl"


def test_usage_summary_classifies_only_the_appended_lines_and_scans_once(world, monkeypatch):
    path = _day(world)
    path.write_bytes(b"{}\n" * 99_999 + _turn_line(1))
    assert summary(world)["totals"]["tokens"] == 1
    original = engine_usage._engine_row
    files = engine_usage._audit_files
    classified, scans = [], []

    def count(line):
        assert not engine_usage._lock.locked()
        classified.append(1)
        return original(line)

    monkeypatch.setattr(engine_usage, "_engine_row", count)
    monkeypatch.setattr(engine_usage, "_audit_files", lambda root: scans.append(root) or files(root))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert summary(world)["totals"]["tokens"] == 1 and not classified
    scans.clear()
    with path.open("ab") as stream:
        stream.write(b"".join(_turn_line(n) for n in range(2, 101)))
    _relay_line(world, usd=0.25, at=f"{TODAY}T12:00:00Z")
    out = summary(world)
    assert len(scans) == 1 and len(classified) == 100
    assert out["totals"]["tokens"] == 5050 and out["totals"]["relay_cost_usd"] == 0.25
    assert summary(world)["totals"] == out["totals"] and len(classified) == 100


def test_unchanged_usage_queries_read_zero_ledger_bytes(world, monkeypatch):
    import io

    path = _day(world)
    path.write_bytes(b"{}\n" * 10_000 + _turn_line(3))
    raw_reads = []
    original_open, original_stat = Path.open, Path.stat

    class MeteredFile(io.FileIO):
        def readinto(self, buf):
            count = super().readinto(buf)
            raw_reads.append(count)
            return count

    def metered_open(p, mode="r", *args, **kwargs):
        if p == path and mode == "rb":
            return io.BufferedReader(MeteredFile(p, "rb"))
        return original_open(p, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", metered_open)
    first = engine_usage.rows(world)
    assert len(first) == 1 and sum(raw_reads) >= path.stat().st_size
    raw_reads.clear()
    assert engine_usage.rows(world) == first
    assert sum(raw_reads) == 0

    # Windows 에서 경로와 열린 핸들의 ctime 이 다른 상황을 POSIX 에서도 재현한다.
    with original_open(path, "rb") as stream:
        handle_stat = os.fstat(stream.fileno())

    class PathStat:
        st_ctime_ns = handle_stat.st_ctime_ns + 1

        def __getattr__(self, name):
            return getattr(handle_stat, name)

    def different_ctime(p, *args, **kwargs):
        return PathStat() if p == path else original_stat(p, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", different_ctime)
    assert engine_usage.rows(world) == first
    assert sum(raw_reads) == 0


def test_usage_failed_append_read_keeps_the_previous_offset_and_rows_together(world, monkeypatch):
    path = _day(world)
    path.write_bytes(_turn_line(1))
    assert len(engine_usage.rows(world)) == 1
    with path.open("ab") as stream:
        stream.write(_turn_line(2) + _turn_line(3))
    original = engine_usage._engine_row

    def fail_on_last(line):
        if line == _turn_line(3):
            raise OSError("interrupted read")
        return original(line)

    with monkeypatch.context() as patch:
        patch.setattr(engine_usage, "_engine_row", fail_on_last)
        assert engine_usage.rows(world) == []
    assert [r["payload"]["tokens_total"] for r in engine_usage.rows(world)] == [1, 2, 3]


def test_usage_partial_utf8_and_unterminated_json_match_a_fresh_read(world):
    path = _day(world)
    line = _turn_line(2)
    split = line.index("질".encode()) + 1
    path.write_bytes(_turn_line(1) + line[:split])
    first = engine_usage.snapshot(world)
    assert len(first.engine) == 1
    for suffix, count in [(line[split:-1], 2), (b"\n", 2), (b"bad\n" + _turn_line(3), 3)]:
        with path.open("ab") as stream:
            stream.write(suffix)
        current = engine_usage.snapshot(world)
        assert len(current.engine) == count
        assert current == engine_usage.snapshot(world)
        engine_usage._reset_for_tests()
        assert current == engine_usage.snapshot(world)
    assert len(first.engine) == 1


@pytest.mark.parametrize("append_at", ["after_query", "before_query", "on_open"])
def test_usage_rechecks_a_same_size_rewrite_between_unchanged_boundaries(world, monkeypatch, append_at):
    path = _day(world)
    padding = b"{}\n" * 100
    original = padding + _turn_line(3) + padding
    changed = original.replace(b'"tokens_total": 3', b'"tokens_total": 9')
    path.write_bytes(original)

    def totals():
        return [r["payload"]["tokens_total"] for r in engine_usage.rows(world)]

    assert totals() == [3]
    before = path.stat()
    path.write_bytes(changed)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    assert os.path.samestat(before, path.stat()) and path.stat().st_size == before.st_size
    assert original[:256] == changed[:256] and original[-256:] == changed[-256:]
    if append_at == "after_query":
        assert totals() == [9]

    original_open = Path.open

    def append():
        with original_open(path, "ab") as stream:
            stream.write(_turn_line(7))

    def append_on_open(p, mode="r", *args, **kwargs):
        # 경로의 stat 과 열린 파일의 fstat 사이에 덧붙인 경우도 같은 결과여야 한다.
        if p == path and mode == "rb":
            append()
        return original_open(p, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        if append_at == "on_open":
            patch.setattr(Path, "open", append_on_open)
        else:
            append()
        appended = totals()
    engine_usage._reset_for_tests()
    assert appended == totals() == [9, 7]


def test_usage_rebuilds_on_truncation_regrowth_or_replacement_and_prunes_days(world):
    path = _day(world)
    path.write_bytes(_turn_line(1) + _turn_line(2))

    def totals():
        return [r["payload"]["tokens_total"] for r in engine_usage.rows(world)]

    assert totals() == [1, 2]
    path.write_bytes(_turn_line(3))
    assert totals() == [3]
    path.write_bytes(_turn_line(4) + _turn_line(5))
    assert totals() == [4, 5]
    replacement = path.with_suffix(".new")
    replacement.write_bytes(_turn_line(6) + _turn_line(7))
    old = path.stat()
    os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
    replacement.replace(path)
    assert totals() == [6, 7]
    path.unlink()
    assert totals() == []


def test_an_unpriced_call_names_its_real_reason(world):
    # 카탈로그에 단가가 있어도 추정 토큰뿐인 호출은 "단가 없음" 이 아니다 - 까닭별로 따로 센다
    write_run(world, "r1", f"{TODAY}T12:00:00", [
        call("acme-api", "beta", {"input": 8, "output": 2, "total": 10}, tokens_estimated=True),
        call("noprice-api", "beta", tk(7, 7)),
    ])
    beta = row(summary(world), "agent", "beta")
    assert beta["cost_reason"] == "unpriced" and beta["unpriced_turns"] == 2
    assert beta["unpriced_reasons"] == {"estimated": 1, "no_price": 1}


def test_project_keys_are_remembered_per_folder_and_evicted_one_at_a_time(tmp_path, monkeypatch):
    # 폴더가 상한보다 많아도 표를 통째로 비우지 않는다 - 비우면 요청마다 폴더 수만큼 git 이 다시 뜬다
    from backend import projects

    registry = tmp_path / "projects.json"
    registry.write_text("{}", encoding="utf-8")
    asked: list[str] = []
    monkeypatch.setattr(projects, "_registry_path", lambda: registry)
    monkeypatch.setattr(projects, "key_for_path", lambda path: asked.append(path) or "proj-" + path[-1])
    monkeypatch.setattr(engine_usage, "PROJECT_KEY_CACHE", 3)
    engine_usage._reset_for_tests()
    try:
        for folder in ("C:/w/a", "C:/w/b", "C:/w/c", "C:/w/a", "C:/w/d"):
            engine_usage.project_key(folder)
        assert asked == ["C:/w/a", "C:/w/b", "C:/w/c", "C:/w/d"]       # a 는 두 번째에 표에서 나왔다
        assert engine_usage.project_key("C:/w/a") == "proj-a" and len(asked) == 4   # 가장 오래 안 쓴 b 만 나갔다
        engine_usage.project_key("C:/w/b")
        assert asked[-1] == "C:/w/b"
        registry.write_text('{"projects": []}', encoding="utf-8")       # 등록부가 바뀌면 다시 잰다
        engine_usage.project_key("C:/w/a")
        assert asked[-1] == "C:/w/a" and len(asked) == 6
    finally:
        engine_usage._reset_for_tests()


def test_a_chat_turn_in_a_local_project_is_named_after_that_project(tmp_path, monkeypatch):
    """원격 없는 레포의 프로젝트 열쇠는 경로라 원장이 가린다(`<home>\…` · `<data>\…` · `<path>`) - 그래도 Project 줄은 그 프로젝트 이름이고, run 과 엔진 턴이
    한 줄이다. 위 시험들과 달리 `project_key` · `_project_names` 를 흉내 내지 않는다 - 진짜 git 레포를 진짜 등록부에 넣는다(합동 실행의 `Project` 줄, 2026-11-20)."""
    import subprocess

    from backend import audit, projects, storage

    root = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)                    # 등록부는 tmp_path/config/projects.json
    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    for name, value in (("GIT_CONFIG_GLOBAL", str(git_config)), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_TERMINAL_PROMPT", "0")):
        monkeypatch.setenv(name, value)
    repo = tmp_path / "work" / "proj-alpha"
    repo.mkdir(parents=True)
    for args in (("init", "--initial-branch", "main"),
                 ("-c", "user.name=Usage test", "-c", "user.email=usage@example.test", "-c", "commit.gpgsign=false",
                  "commit", "--allow-empty", "-m", "Initial")):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, timeout=30)
    project = projects.add_project(str(repo), name="Alpha")
    engine_usage._reset_for_tests()
    try:
        write_run(root, "r1", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(10, 5))], workspace={"path": str(repo)})
        assert report(root, turn(1, path=str(repo))) == {"recorded": True}
        audit.flush()
        written = [r for r in engine_usage.rows(root)]
        assert len(written) == 1 and written[0]["project_key"] != project["project_key"]    # 원장의 열쇠는 가려졌다 - 이 시험의 전제
        out = summary(root)
        assert [(r["id"], r["name"], r["turns"], r["chat_turns"]) for r in out["breakdown"]["project"]] == [
            (project["project_key"], "Alpha", 2, 1)]
    finally:
        engine_usage._reset_for_tests()


# ── Codex 위의 Del 은 중계로 값을 치른다(세 번째 독립 검토 1, D671 결정 11) ──────────────────────
def _relay_line(root, *, usd, at, model="openai/gpt-6-luna", status=200):
    """중계가 남기는 감사 줄의 꼴(`del_relay.record` - 종류 `del.relay`, 몸은 JSON 글) 그대로 그날의 감사 파일에 적는다. Del 은 공개판에 없어 이 시험은 꼴만 쓴다 -
    진짜 중계가 같은 줄을 남기는지는 `tests/surface/test_del_relay.py` 가 잰다."""
    import json

    detail = {"status": status, "code": None, "model": model, "seconds": 1.2, "tokensIn": 9000, "tokensOut": 400, "tokensCached": 0,
              "usd": usd, "tokensKnown": True, "tokensEstimated": False, "tokensBasis": None, "reservedUsd": 0.02, "ledgerId": "relay-" + "0" * 24}
    folder = root / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"ts": at, "kind": engine_usage.RELAY_KIND, "summary": f"Del model request ({status})", "agent": "del", "connection": "chat-engine",
           "detail": json.dumps(detail)}
    with (folder / f"{at[:10]}.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")


def test_del_s_relay_spend_is_its_real_cost_once_and_its_turns_are_not_subscription_turns(world):
    del_turn = {**turn(7, agent="del", instance="nabla-del", model="openrouter-luna", main=(9000, 400)), "driver": "codex"}
    assert report(world, del_turn) == {"recorded": True}
    assert report(world, turn(8, main=(1000, 100))) == {"recorded": True}               # Claude 의 구독 턴 하나는 그대로다
    _relay_line(world, usd=0.0123, at=f"{TODAY}T11:59:20Z")
    _relay_line(world, usd=0.0007, at=f"{TODAY}T11:59:50Z")
    _relay_line(world, usd=None, at=f"{TODAY}T11:59:55Z", status=403)                    # 몫을 적지 않은 옛 거절은 돈이 아니다
    out = summary(world)
    spent = 0.0123 + 0.0007
    totals = out["totals"]
    assert totals["cost_usd"] == pytest.approx(spent) and totals["relay_cost_usd"] == pytest.approx(spent)
    assert (totals["turns"], totals["chat_turns"], totals["relay_turns"]) == (2, 2, 1)   # 중계의 요청은 턴이 아니다
    assert totals["tokens"] == 9000 + 400 + 1000 + 100                                   # 토큰은 엔진의 보고가 한 번 센다
    del_row = row(out, "agent", "del")
    assert del_row["cost_usd"] == pytest.approx(spent) and del_row["turns"] == 1 and del_row["cost_reason"] is None
    assert row(out, "agent", "basic:claudeAgent")["cost_reason"] == "subscription"
    luna = row(out, "model", "openai/gpt-6-luna")                                         # 엔진이 Codex 쪽 이름으로 보고한 턴도 이 줄이다
    assert luna["turns"] == 1 and luna["cost_usd"] == pytest.approx(spent)
    assert "openrouter-luna" not in [r["id"] for r in out["breakdown"]["model"]]
    web = row(out, "project", "proj-web")
    assert web["turns"] == 2 and web["cost_usd"] is None and web["relay_turns"] == 1
    nowhere = row(out, "project", None)                                                   # 중계는 프로젝트를 모른다 - 그 돈은 No project 한 곳이다
    assert nowhere["cost_usd"] == pytest.approx(spent) and nowhere["turns"] == 0 and nowhere["relay_requests"] == 2
    assert row(out, "team", None)["cost_usd"] == pytest.approx(spent)
    day = next(d for d in out["days"] if d["date"] == TODAY.isoformat())
    assert day["cost_usd"] == pytest.approx(spent)
    for dim in ("agent", "model", "team", "project"):                                     # 갈래마다 그 돈은 한 번이다
        assert sum(r["relay_cost_usd"] or 0 for r in out["breakdown"][dim]) == pytest.approx(spent), dim


def test_a_del_project_row_without_its_spend_says_why_instead_of_subscription(world):
    del_turn = {**turn(9, agent="del", instance="nabla-del", model="openrouter-luna"), "driver": "codex"}
    assert report(world, del_turn) == {"recorded": True}
    out = summary(world)
    assert row(out, "project", "proj-web")["cost_reason"] == "relay" and out["totals"]["cost_reason"] == "relay"


def test_the_summary_says_whether_a_chat_engine_is_set_up_at_all(world, monkeypatch):
    """세 번째 독립 검토 6 - 엔진이 없는 판(공개판이거나 구성하지 않았다)의 Tokens 타일이 "Chat turns are not counted yet." 을 말하지 않게 서버가 그것을 싣는다."""
    from backend import engine_threads

    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert summary(world)["engine"] == {"reporting": False, "configured": False}
    monkeypatch.setattr(engine_threads, "configured", lambda: True)
    assert summary(world)["engine"] == {"reporting": False, "configured": True}
    monkeypatch.setattr(engine_threads, "configured", lambda: 1 / 0)
    assert summary(world)["engine"]["configured"] is False                                  # 잴 수 없으면 없다고 본다



def test_summary_skips_old_files_but_reads_runs_finished_after_their_folder_date(world, monkeypatch):
    from backend import usage_ledger

    old = write_run(world, "old-file", "2026-09-01T12:00:00", [call("acme-api", "alpha", tk(9, 9))])
    old_stamp = datetime.fromisoformat("2026-09-01T12:00:00").timestamp()
    os.utime(old, (old_stamp, old_stamp))

    late = write_run(world, "late", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(9, 9))])
    moved = old.parent.parent / late.parent.name
    late.parent.rename(moved)
    late_stamp = datetime.fromisoformat(f"{TODAY}T12:00:00").timestamp()
    os.utime(moved / "run.json", (late_stamp, late_stamp))
    opened = []
    actual_record = usage_ledger.record

    def record(path, st):
        opened.append(path)
        return actual_record(path, st)

    monkeypatch.setattr(usage_ledger, "record", record)
    assert summary(world)["totals"]["turns"] == 1
    assert opened == [str(moved / "run.json")]


def test_team_lead_and_delegated_members_count_under_lead_and_team_without_changing_totals(world, monkeypatch):
    """팀과의 대화는 에이전트 갈래에서 리드의 줄에, 팀 갈래에서 그 팀의 줄에 선다.
    멤버의 위임 차례(중첩 포함)는 에이전트 갈래에서 멤버의 줄에, 팀 갈래에서 그 팀의 줄에 선다. 합계와 날짜 막대는 그대로다."""
    from backend import atomic_io, roster, storage

    by_id = {a["id"]: dict(a) for a in roster.list_agents()}
    monkeypatch.setattr(roster, "get_agent", lambda aid: by_id.get(aid))

    saved_team("repo_care", "저장소 관리팀", lead="alpha")
    # 깨진 팀(노드 없음/그래프 깨짐)과 지운 팀은 리드를 찾지 못해 지금처럼 팀 이름의 줄에 남는다
    atomic_io.write_json(storage.structures_dir() / "broken_team.json", {"meta": {"id": "broken_team", "name": "깨진 팀"}, "graph": "not-a-graph"})

    lead_thread = "thread-lead-1"
    member_thread = "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Abeta-worker"
    nested_thread = "thread:delegated-task:command%3Amcp%3A66666666-7777-8888-9999-aaaaaaaaaaaa%3Adelegate-task%3Agamma-worker"
    orphan_thread = "thread:delegated-task:command%3Amcp%3Abbbbbbbb-cccc-dddd-eeee-ffffffffffff%3Adelegate-task%3Aorphan"
    cycle_a = "thread-cycle-a"
    cycle_b = "thread-cycle-b"
    self_cycle = "thread-self-cycle"

    # 팀 리드의 대화(2000+100), 리드의 직접 대화(300+20), 멤버 1단계(400+40), 멤버 2단계(500+50)
    assert report(world, turn(1, agent="squad--repo_care", instance="nabla-squad--repo_care", thread=lead_thread, main=(2000, 100))) == {"recorded": True}
    assert report(world, turn(2, agent="alpha", instance="nabla-alpha", thread="thread-alpha-direct", main=(300, 20))) == {"recorded": True}
    assert report(world, turn(3, agent="beta", instance="nabla-beta", thread=member_thread, parent=lead_thread, subagent=True, main=(400, 40))) == {"recorded": True}
    assert report(world, turn(4, agent="gamma", instance="nabla-gamma", thread=nested_thread, parent=member_thread, subagent=True, main=(500, 50))) == {"recorded": True}
    # 부모를 모르는 맡긴 차례 → 팀 없음
    assert report(world, turn(5, agent="seat", instance="nabla-seat", thread=orphan_thread, parent="thread-unknown-parent", subagent=True, main=(100, 10))) == {"recorded": True}
    # 고리(2노드 고리 · 자기 고리)가 있어도 끝나고 팀 없음
    assert report(world, turn(6, agent="beta", instance="nabla-beta", thread=cycle_a, parent=cycle_b, subagent=True, main=(50, 5))) == {"recorded": True}
    assert report(world, turn(7, agent="gamma", instance="nabla-gamma", thread=cycle_b, parent=cycle_a, subagent=True, main=(60, 6))) == {"recorded": True}
    assert report(world, turn(8, agent="seat", instance="nabla-seat", thread=self_cycle, parent=self_cycle, subagent=True, main=(70, 7))) == {"recorded": True}
    # 지운 팀과 깨진 팀
    assert report(world, turn(9, agent="squad--old_checks", instance="nabla-squad--old_checks", thread="thread-gone-team", main=(80, 8))) == {"recorded": True}
    assert report(world, turn(10, agent="squad--broken_team", instance="nabla-squad--broken_team", thread="thread-broken-team", main=(90, 9))) == {"recorded": True}
    # 같은 팀의 run 원장 기록도 같은 팀 줄에 합쳐진다
    write_run(world, "r-team", f"{TODAY}T12:00:00", [call("acme-api", "alpha", tk(1000, 100))],
              structure={"meta": {"id": "repo_care", "name": "저장소 관리팀"}})

    out = summary(world)
    expected_tokens = (2100 + 320 + 440 + 550 + 110 + 55 + 66 + 77 + 88 + 99) + 1100
    assert out["totals"]["turns"] == 11 and out["totals"]["tokens"] == expected_tokens
    assert out["days"][-1]["turns"] == 11 and out["days"][-1]["tokens"] == expected_tokens

    # 에이전트 갈래: repo_care 의 리드 몫이 alpha 줄에 합쳐지고, squad--repo_care 줄은 없다
    agent_ids = {r["id"] for r in out["breakdown"]["agent"]}
    assert "squad--repo_care" not in agent_ids
    alpha = row(out, "agent", "alpha")
    assert (alpha["name"], alpha["turns"], alpha["chat_turns"], alpha["run_turns"], alpha["tokens"]) == ("Alpha", 3, 2, 1, 2100 + 320 + 1100)
    assert row(out, "agent", "beta")["tokens"] == 440 + 55
    assert row(out, "agent", "gamma")["tokens"] == 550 + 66
    assert row(out, "agent", "seat")["tokens"] == 110 + 77
    assert row(out, "agent", "squad--old_checks")["name"] == "Old checks"
    assert row(out, "agent", "squad--broken_team")["name"] == "깨진 팀"
    assert sum(r["turns"] for r in out["breakdown"]["agent"]) == out["totals"]["turns"]
    assert sum(r["tokens"] for r in out["breakdown"]["agent"]) == expected_tokens

    # 팀 갈래: run + 리드 대화 + 멤버 1/2단계가 한 줄(id="repo_care"), 부모 없음/고리/직접 대화는 팀 없음
    team_row = row(out, "team", "repo_care")
    assert (team_row["name"], team_row["kind"], team_row["turns"], team_row["tokens"]) == ("저장소 관리팀", "team", 4, 2100 + 440 + 550 + 1100)
    assert row(out, "team", "broken_team")["name"] == "깨진 팀"
    assert row(out, "team", "old_checks")["name"] == "Old checks"
    no_team = row(out, "team", None)
    assert (no_team["kind"], no_team["turns"], no_team["tokens"]) == ("none", 5, 320 + 110 + 55 + 66 + 77)
    assert sum(r["turns"] for r in out["breakdown"]["team"]) == out["totals"]["turns"]
    assert sum(r["tokens"] for r in out["breakdown"]["team"]) == expected_tokens


def test_member_turn_today_still_finds_its_team_when_the_lead_ran_earlier(world, monkeypatch):
    """리드의 차례가 어제(조회 기간 밖)에 끝나고 오늘 맡긴 멤버의 차례가 끝나도 `today` 집계에서 팀을 찾는다."""
    from datetime import timedelta
    from backend import roster

    by_id = {a["id"]: dict(a) for a in roster.list_agents()}
    monkeypatch.setattr(roster, "get_agent", lambda aid: by_id.get(aid))
    saved_team("repo_care", "저장소 관리팀", lead="alpha")
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    assert report(world, turn(1, agent="squad--repo_care", instance="nabla-squad--repo_care",
                              thread="thread-lead-yesterday", day=yesterday, main=(1000, 100))) == {"recorded": True}
    assert report(world, turn(2, agent="beta", instance="nabla-beta",
                              thread="thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Abeta",
                              parent="thread-lead-yesterday", subagent=True, day=TODAY, main=(500, 50))) == {"recorded": True}
    out = summary(world, period="today")
    assert out["totals"]["turns"] == 1 and out["totals"]["tokens"] == 550
    assert row(out, "agent", "beta")["tokens"] == 550
    assert row(out, "team", "repo_care")["tokens"] == 550
    assert all(r["id"] is not None for r in out["breakdown"]["team"])
