"""목록 라우트의 되풀이 읽기 줄이기 - 줄인 뒤에도 같은 답을 내고, 바뀐 데이터는 바로 보인다."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import (agent_profiles, availability, harness_catalog, profile_sources, read_scope, roster, roster_api, run_notes, session_state, sessions,
                     storage, task_board, usage, usage_ledger)


def test_once_reads_every_time_outside_a_scope():
    calls = []
    assert read_scope.once("k", lambda: calls.append(1) or len(calls)) == 1
    assert read_scope.once("k", lambda: calls.append(1) or len(calls)) == 2


def test_once_reads_one_time_per_key_inside_a_scope():
    calls = []
    with read_scope.scope():
        first = read_scope.once("k", lambda: calls.append("k") or object())
        assert read_scope.once("k", lambda: calls.append("k") or object()) is first
        read_scope.once("other", lambda: calls.append("other"))
    assert calls == ["k", "other"]


def test_a_nested_scope_shares_the_outer_memo_and_nothing_survives_the_outer_scope():
    calls = []
    with read_scope.scope():
        read_scope.once("k", lambda: calls.append(1))
        with read_scope.scope():
            read_scope.once("k", lambda: calls.append(2))
        read_scope.once("k", lambda: calls.append(3))
    read_scope.once("k", lambda: calls.append(4))
    assert calls == [1, 4]


def test_a_failed_read_is_not_remembered():
    def boom():
        raise OSError("gone")

    with read_scope.scope():
        with pytest.raises(OSError):
            read_scope.once("k", boom)
        assert read_scope.once("k", lambda: "read") == "read"


def test_threads_that_ask_together_share_a_read_that_started_after_they_asked():
    started, release, reads, got = threading.Event(), threading.Event(), [], {}

    def read():
        reads.append(len(reads) + 1)
        if len(reads) == 1:
            started.set()
            release.wait(5)
        return reads[-1]

    def ask(name):
        got[name] = read_scope.together("k", read)

    first = threading.Thread(target=ask, args=("first",))
    first.start()
    assert started.wait(5)
    later = [threading.Thread(target=ask, args=(name,)) for name in ("a", "b", "c")]
    for thread in later:
        thread.start()
    while read_scope._next.get("k") is None:         # 셋 가운데 하나가 다음 읽기의 줄에 섰다
        time.sleep(0.001)
    time.sleep(0.05)
    release.set()
    for thread in (first, *later):
        thread.join(5)
    assert got == {"first": 1, "a": 2, "b": 2, "c": 2}, "the running read had begun before they asked, so they wait for the next one"
    assert read_scope.together("k", read) == 3, "nothing is remembered afterwards"


def test_a_failed_shared_read_is_tried_again_by_those_who_waited():
    inside, waiting, calls = threading.Event(), threading.Event(), []

    def read():
        calls.append(threading.current_thread().name)
        if len(calls) == 1:
            inside.set()
            waiting.wait(5)
            raise OSError("locked")
        return "read"

    failed, got = [], []

    def first():
        try:
            read_scope.together("k2", read)
        except OSError as exc:
            failed.append(str(exc))

    with read_scope._guard:                          # 둘이 같은 읽기를 기다리게 줄을 먼저 세운다
        turn = read_scope._turns.setdefault("k2", threading.Lock())
    turn.acquire()
    one = threading.Thread(target=first, name="one")
    one.start()
    while read_scope._next.get("k2") is None:
        time.sleep(0.001)
    two = threading.Thread(target=lambda: got.append(read_scope.together("k2", read)), name="two")
    two.start()
    time.sleep(0.05)
    turn.release()
    assert inside.wait(5)
    waiting.set()
    one.join(5)
    two.join(5)
    assert failed == ["locked"] and got == ["read"] and calls == ["one", "two"]


def test_a_lane_runs_waiting_reads_in_order_in_one_scope():
    lane, reads, order = read_scope.Lane("test-lane"), [], []

    def read(tag):
        def body():
            order.append((tag, threading.current_thread().name))
            if tag == "broken":
                raise ValueError("no")
            return tag, read_scope.once("shared", lambda: reads.append(1) or len(reads))
        return body

    async def ask():
        release = threading.Event()
        holding = asyncio.create_task(lane.run(lambda: release.wait(5)))
        await asyncio.sleep(0.05)
        waiting = [asyncio.create_task(lane.run(read(tag))) for tag in ("a", "broken", "gone", "b")]
        await asyncio.sleep(0)
        waiting[2].cancel()
        release.set()
        assert await holding is True
        first = await asyncio.gather(*waiting, return_exceptions=True)
        return first, await lane.run(read("later"))

    (a, broken, gone, b), later = asyncio.run(ask())
    assert a == ("a", 1) and b == ("b", 1) and isinstance(broken, ValueError) and isinstance(gone, asyncio.CancelledError)
    assert later == ("later", 2), "a read that is asked for later gets a new scope"
    assert order == [(tag, "test-lane") for tag in ("a", "broken", "b", "later")]


def test_a_lane_that_cannot_start_a_thread_tells_all_who_wait_and_goes_on_later(monkeypatch):
    """꽉 찬 PC 는 스레드를 더 만들지 못한다. 그 한 번 때문에 줄이 멈춘 채로 남으면 에이전트 상태가 다시는 오지 않는다."""
    lane = read_scope.Lane("test-lane")

    async def ask():
        behind = asyncio.get_running_loop().create_future()

        class Full(threading.Thread):
            def start(self):
                with lane._guard:                        # 그 사이에 줄을 선 다른 요청
                    lane._waiting.append((lambda: "behind", behind.get_loop(), behind))
                raise RuntimeError("can't start new thread")

        with monkeypatch.context() as patch:
            patch.setattr(read_scope.threading, "Thread", Full)
            told = await asyncio.wait_for(asyncio.gather(lane.run(lambda: "first"), behind, return_exceptions=True), 5)
        return told, await asyncio.wait_for(lane.run(lambda: "later"), 5)

    told, later = asyncio.run(ask())
    assert [str(answer) for answer in told] == ["can't start new thread"] * 2 and later == "later"


def test_only_agents_that_answer_from_this_pc_wait_in_the_screen_lane():
    """HTTP 편의 준비 점은 이 PC 의 모델 서버에 묻느라 몇 초를 기다릴 수 있다 - 줄에 서면 뒤에 선 편이 모두 기다린다."""
    async def where(runtime):
        return await roster_api._screen_read({"id": "a", "runtime": runtime}, lambda: threading.current_thread().name)

    assert asyncio.run(where("cli")) == "nabla-screen-reads"
    assert all(asyncio.run(where(runtime)) != "nabla-screen-reads" for runtime in roster.HTTP_RUNTIMES)


def test_shared_profiles_are_not_changed_by_the_lists_made_from_them(monkeypatch):
    """로스터 · 모델 · 프로필이 한 번 지은 프로필을 나눠 쓴다 - 추천과 판 번호를 얹는 쪽은 새 문서에 얹는다."""
    agents = [{"id": name, "name": name, "runtime": "cli", "engine": {"model_id": name}} for name in ("one", "two")]
    snap = agent_profiles.snapshot_data(agents=agents, models=[], usage_snapshot={}, benchmarks=[], domain_benchmarks={}, servers=[], outcomes={}, source_caches={})
    cores = agent_profiles._cores(snap)
    before = json.dumps(cores, sort_keys=True, default=str)
    monkeypatch.setattr(agent_profiles, "_current", lambda: (snap, cores))
    first, again = agent_profiles.list_profiles(), agent_profiles.list_profiles()
    assert [p["agent_id"] for p in first] == ["one", "two"] and all(p["provenance"]["rev"] for p in first) and first == again
    assert first == agent_profiles.list_profiles(snapshot=snap)
    agent_profiles.export_doc("owner")
    agent_profiles.recommendations()
    assert json.dumps(cores, sort_keys=True, default=str) == before


def test_scopes_of_two_threads_do_not_share_a_memo():
    gate = threading.Barrier(2)
    seen = []

    def body(tag):
        with read_scope.scope():
            gate.wait(timeout=5)
            seen.append(read_scope.once("k", lambda: tag))

    threads = [threading.Thread(target=body, args=(tag,)) for tag in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert sorted(seen) == ["a", "b"]


def test_scoped_keeps_the_name_and_the_scope_ends_with_the_call():
    @read_scope.scoped
    def named():
        return read_scope.once("k", object)

    assert named.__name__ == "named"
    assert named() is not named()


def _models_file(root: Path, rows: list[dict]) -> None:
    (root / "registry").mkdir(parents=True, exist_ok=True)
    (root / "registry" / "models.json").write_text(json.dumps(rows), encoding="utf-8")


@pytest.fixture
def rooted(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def test_list_models_reads_again_outside_a_scope_and_once_inside(rooted):
    _models_file(rooted, [{"id": "one", "interface": "api", "api": {"format": "openai"}}])
    assert [m["id"] for m in storage.list_models()] == ["one"]
    _models_file(rooted, [{"id": "two", "interface": "api", "api": {"format": "openai"}}])
    assert [m["id"] for m in storage.list_models()] == ["two"]
    with read_scope.scope():
        inside = storage.list_models()
        _models_file(rooted, [{"id": "three", "interface": "api", "api": {"format": "openai"}}])
        assert storage.list_models() is inside
    assert [m["id"] for m in storage.list_models()] == ["three"]


def test_usage_snapshot_runs_once_in_a_scope_and_a_refresh_is_never_shared(unsealed_usage_snapshot, monkeypatch):
    calls = []
    monkeypatch.setattr(usage, "_snapshot", lambda refresh, cached_only: calls.append((refresh, cached_only)) or {"n": len(calls)})
    with read_scope.scope():
        first = usage.snapshot()
        assert usage.snapshot() is first
        assert usage.snapshot(cached_only=True) is not first
        assert usage.snapshot(refresh=True) is not first
        assert usage.snapshot(refresh=True)["n"] == 4
    usage.snapshot()
    assert calls == [(False, False), (False, True), (True, False), (True, False), (False, False)]


def test_installed_path_asks_once_per_command_in_a_scope(monkeypatch):
    asked = []
    monkeypatch.setattr(harness_catalog.hostpath, "resolve_exe", lambda cmd: cmd)
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda cmd: asked.append(cmd) or f"/bin/{cmd}")
    with read_scope.scope():
        assert harness_catalog.installed_path("claude") == "/bin/claude"
        assert harness_catalog.installed_path("claude") == "/bin/claude"
        assert harness_catalog.installed_path("codex") == "/bin/codex"
    harness_catalog.installed_path("claude")
    assert asked == ["claude", "codex", "claude"]


ROWS = [{"name": "Model One", "slug": "model-one", "output_tps": 10}, {"name": "Model Two", "slug": "model-two", "output_tps": 20}]


def test_match_submodel_builds_one_index_for_the_same_rows(monkeypatch):
    built = []
    real = profile_sources.pr.Index

    class Counting(real):
        def __init__(self, *args, **kwargs):
            built.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(profile_sources.pr, "Index", Counting)
    profile_sources._indexes.clear()
    rows = [dict(r) for r in ROWS]
    assert profile_sources.match_submodel("model-one", rows, aliases={})["row"] is rows[0]
    assert profile_sources.match_submodel("model-two", rows, aliases={})["row"] is rows[1]
    assert profile_sources.match_submodel("model-one", list(rows), aliases={})["row"] is rows[0]
    assert len(built) == 1


def test_match_submodel_answers_from_the_rows_it_was_given(monkeypatch):
    profile_sources._indexes.clear()
    old = [dict(r) for r in ROWS]
    new = [{**r, "output_tps": r["output_tps"] + 1} for r in ROWS]
    assert profile_sources.match_submodel("model-one", old, aliases={})["row"]["output_tps"] == 10
    assert profile_sources.match_submodel("model-one", new, aliases={})["row"]["output_tps"] == 11
    assert profile_sources.match_submodel("model-one", old, aliases={"model-one": "model-two"})["row"]["output_tps"] == 20
    assert profile_sources.match_submodel("model-one", old, aliases={})["row"]["output_tps"] == 10


def test_the_index_memo_stays_small():
    profile_sources._indexes.clear()
    for n in range(profile_sources._INDEX_KEEP + 5):
        profile_sources.match_submodel("model-one", [dict(r) for r in ROWS], aliases={"x": str(n)})
    assert len(profile_sources._indexes) == profile_sources._INDEX_KEEP


def _aliases_file(root: Path, doc: dict) -> Path:
    path = root / "registry" / "benchmark_aliases.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_load_aliases_reads_a_changed_file_and_a_new_root(rooted, tmp_path_factory, monkeypatch):
    path = _aliases_file(rooted, {"aliases": {"a": "one"}})
    assert profile_sources.load_aliases() == ({"a": "one"}, True)
    assert profile_sources.load_aliases() == ({"a": "one"}, True)
    path.write_text(json.dumps({"aliases": {"a": "two", "b": "three"}}), encoding="utf-8")
    assert profile_sources.load_aliases() == ({"a": "two", "b": "three"}, True)
    other = tmp_path_factory.mktemp("other")
    monkeypatch.setenv("NABLA_ROOT", str(other))
    assert profile_sources.load_aliases() == ({}, False)
    _aliases_file(other, {"aliases": {"c": "four"}})
    assert profile_sources.load_aliases() == ({"c": "four"}, True)


def test_load_aliases_says_so_when_the_file_breaks(rooted):
    path = _aliases_file(rooted, {"aliases": {"a": "one"}})
    assert profile_sources.load_aliases()[1] is True
    path.write_text("{ not json", encoding="utf-8")
    assert profile_sources.load_aliases() == ({}, False)


def test_the_benchmark_cache_is_parsed_again_only_when_a_file_changes(rooted):
    profile_sources._shared_docs.clear()
    path = profile_sources.cache_path("epoch")
    path.parent.mkdir(parents=True, exist_ok=True)
    assert profile_sources.shared_cache("epoch") is None
    path.write_text(json.dumps({"models": ROWS}), encoding="utf-8")
    first = profile_sources.shared_cache("epoch")
    assert first == profile_sources.load_cache("epoch") and profile_sources.shared_cache("epoch") is first
    path.write_text(json.dumps({"models": ROWS[:1]}), encoding="utf-8")
    assert len(profile_sources.shared_cache("epoch")["models"]) == 1
    path.write_text("{ not json", encoding="utf-8")
    assert profile_sources.shared_cache("epoch") is None
    assert profile_sources.shared_cache("unknown") is profile_sources.load_cache("unknown") is None
    profile_sources.clear_runtime_state()
    assert not profile_sources._shared_docs


def test_the_benchmark_cache_follows_the_older_file_until_its_own_exists(rooted):
    """`aa` 는 전용 캐시가 없으면 `aa_bench` 의 파일을 읽는다 - 어느 쪽이 바뀌어도 새 답이다."""
    profile_sources._shared_docs.clear()
    assert profile_sources.shared_cache("aa") is None
    older = profile_sources.aa_bench.cache_path()
    older.parent.mkdir(parents=True, exist_ok=True)
    older.write_text(json.dumps({"fetched_at": "2026-12-01T00:00:00+00:00", "models": [{"name": "Old", "slug": "old"}]}), encoding="utf-8")
    assert profile_sources.shared_cache("aa") == profile_sources.load_cache("aa")
    assert [m["name"] for m in profile_sources.shared_cache("aa")["models"]] == ["Old"]
    path = profile_sources.cache_path("aa")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"models": ROWS}), encoding="utf-8")
    assert profile_sources.shared_cache("aa")["models"] == ROWS


def test_aliases_are_read_once_per_request(rooted, monkeypatch):
    path = _aliases_file(rooted, {"aliases": {"other": "model-one"}})
    reads = []
    real = profile_sources.load_aliases
    monkeypatch.setattr(profile_sources, "load_aliases", lambda source_id=None: reads.append(source_id) or real(source_id))
    rows = [dict(r) for r in ROWS]
    with read_scope.scope():
        assert [profile_sources.match_submodel("other", rows)["row"]["name"] for _ in range(3)] == ["Model One"] * 3
        assert reads == [None]
    path.write_text(json.dumps({"aliases": {"other": "model-two", "more": "model-one"}}), encoding="utf-8")   # 크기도 다르다 - 시각의 눈금이 굵은 파일시스템
    assert profile_sources.match_submodel("other", rows)["row"]["name"] == "Model Two"


def _run(root: Path, day: str, run_id: str, **fields) -> Path:
    path = root / "runs" / day / f"run_{run_id}" / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"run_id": run_id, "status": "completed", "timestamp": "2026-11-02T00:00:00Z", **fields}), encoding="utf-8")
    return path


def test_the_run_scan_finds_what_the_glob_finds(rooted):
    _run(rooted, "2026-11-01", "aaa")
    _run(rooted, "2026-11-02", "bbb")
    (rooted / "runs" / "2026-11-02" / "run_unfinished").mkdir()
    (rooted / "runs" / "2026-11-02" / "other_dir").mkdir()
    (rooted / "runs" / "2026-11-02" / "other_dir" / "run.json").write_text("{}", encoding="utf-8")
    (rooted / "runs" / "note.txt").write_text("x", encoding="utf-8")
    runs = rooted / "runs"
    assert sorted(storage.iter_run_json(runs)) == sorted(runs.glob("*/run_*/run.json"))
    assert sorted(p.parent.name for p in storage._iter_run_files()) == ["run_aaa", "run_bbb"]


def test_the_run_scan_treats_letter_case_the_way_the_glob_does(rooted):
    """Windows 의 glob 은 `RUN_x` 도 찾고 리눅스의 glob 은 찾지 않는다 - 스캔은 어느 쪽에서든 glob 과 같다."""
    folder = _run(rooted, "2026-11-02", "aaa").parent.with_name("RUN_bbb")
    folder.mkdir()
    (folder / "run.json").write_text("{}", encoding="utf-8")
    runs = rooted / "runs"
    assert sorted(storage.iter_run_json(runs)) == sorted(runs.glob("*/run_*/run.json"))


def test_the_run_scan_of_a_missing_folder_is_empty(tmp_path):
    assert list(storage.iter_run_json(tmp_path / "nowhere")) == []


def test_one_unreadable_entry_does_not_empty_the_run_scan(rooted, monkeypatch):
    _run(rooted, "2026-11-01", "aaa")
    _run(rooted, "2026-11-02", "bbb")

    class Entry:
        def __init__(self, entry):
            self.entry = entry
            self.name = entry.name
            self.path = entry.path

        def is_dir(self):
            if self.name == "2026-11-01":
                raise PermissionError(self.name)
            return self.entry.is_dir()

    real = os.scandir

    class Scan:
        def __init__(self, path):
            self.scan = real(path)

        def __enter__(self):
            return (Entry(e) for e in self.scan)

        def __exit__(self, *exc):
            self.scan.close()

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "scandir", Scan)
        assert [p.parent.name for p in storage.iter_run_json(rooted / "runs")] == ["run_bbb"]


def test_usage_ledger_sees_the_same_files_through_the_scan(rooted):
    _run(rooted, "2026-11-02", "ccc")
    path = rooted / "runs" / "2026-11-02" / "run_ccc" / "run.json"
    assert [(key, st.st_size) for key, st in usage_ledger._run_files()] == [(str(path), path.stat().st_size)]


LONG_AGO = time.time() - 40 * 86_400


@pytest.fixture
def old_day(rooted, monkeypatch):
    """지난 날짜의 폴더 - 끝난 지 오랜 실행 둘과 아직 끝나지 않은 하나. `ids()` 는 훑은 실행, `measured` 는 그때 파일을 잰 실행이다."""
    day, measured, real = rooted / "runs" / "2026-11-02", [], storage._stat_of
    monkeypatch.setattr(storage, "_days", {})
    monkeypatch.setattr(storage, "_runs_cache", {})
    monkeypatch.setattr(storage, "_stat_of", lambda path: measured.append(storage._run_id_of(path)) or real(path))
    for run_id in ("aaa", "bbb"):
        os.utime(_run(rooted, day.name, run_id, status="completed"), (LONG_AGO, LONG_AGO))
    (day / "run_late").mkdir()
    os.utime(day, (LONG_AGO, LONG_AGO))

    def ids() -> list[str]:
        measured.clear()
        return sorted(storage._run_id_of(key) for key, _ in storage.iter_run_stats(rooted / "runs"))
    assert ids() == ["aaa", "bbb"] and sorted(measured) == ["aaa", "bbb", "late"]
    return SimpleNamespace(day=day, ids=ids, measured=measured, rating=lambda: {row["run_id"]: row["rating"] for row in storage.list_runs()}["aaa"])


def test_runs_that_ended_long_ago_are_not_measured_again(old_day, rooted):
    """화면들이 몇 초마다 실행 폴더를 훑는다(D827) - 지난 날짜의 끝난 실행은 다시 재지 않는다. 늦게 끝난 것 · 새로 생긴 것 · 지워진 것은 바로 보인다."""
    assert old_day.ids() == ["aaa", "bbb"] and old_day.measured == ["late"]
    _run(rooted, old_day.day.name, "late")                                         # 폴더의 시각은 그대로다
    os.utime(old_day.day, (LONG_AGO, LONG_AGO))
    assert old_day.ids() == ["aaa", "bbb", "late"] and old_day.measured == ["late"]
    _run(rooted, old_day.day.name, "copied")
    assert old_day.ids() == ["aaa", "bbb", "copied", "late"]
    storage.delete_run("bbb")
    assert old_day.ids() == ["aaa", "copied", "late"]


def test_a_rating_shows_at_once_also_from_another_process(old_day, monkeypatch):
    assert old_day.rating() is None
    days, rows = dict(storage._days), dict(storage._runs_cache)
    storage.set_rating("aaa", 5, None)
    assert old_day.rating() == 5
    monkeypatch.setattr(storage, "_days", days)                                    # `nabla rate` 는 다른 프로세스다 - 서버의 기억은 그대로 남는다
    monkeypatch.setattr(storage, "_runs_cache", rows)
    assert old_day.rating() == 5


def test_a_run_file_changed_by_hand_is_seen_within_half_a_minute(old_day, rooted, monkeypatch):
    assert old_day.rating() is None
    os.utime(_run(rooted, old_day.day.name, "aaa", rating=4), (LONG_AGO + 60, LONG_AGO + 60))      # 폴더의 시각은 그대로다
    assert old_day.rating() is None
    monkeypatch.setattr(storage, "_DAY_RECHECK_NS", 0)
    assert old_day.rating() == 4


def test_todays_runs_are_measured_every_time(old_day, rooted):
    """폴더의 시각을 고치지 않는 파일 시스템(FAT)에서도 오늘의 새 실행은 바로 보인다."""
    today = rooted / "runs" / time.strftime("%Y-%m-%d")
    os.utime(_run(rooted, today.name, "now"), (LONG_AGO, LONG_AGO))
    os.utime(today, (LONG_AGO, LONG_AGO))
    assert old_day.ids() == old_day.ids() == ["aaa", "bbb", "now"] and "now" in old_day.measured


def test_a_finished_run_is_parsed_once_for_every_reader(rooted, monkeypatch):
    """실행 목록 · 전적 · Usage 장부 · 대화의 실행 · Task 보드 - 누가 먼저 읽든 파일은 한 번만 풀리고, 각자의 답은 저 혼자 풀 때와 같다."""
    for at in range(4):
        _run(rooted, "2026-11-02", f"r{at}", status="completed", timestamp=f"2026-11-02T1{at}:00:00Z", rating=at, chat_session_id=f"chat-{at}",
             structure={"meta": {"id": "team", "group": "generated"}}, totals={"calls": 2, "seconds": 3},
             call_executions=[{"agent_id": "codex", "model": "gpt", "status": "ok", "tokens": {"input": 10, "output": 1, "total": 11}, "seconds": 1}])
    (rooted / "runs" / "2026-11-02" / "run_list").mkdir()
    (rooted / "runs" / "2026-11-02" / "run_list" / "run.json").write_text("[1]", encoding="utf-8")
    files = list(storage.iter_run_stats(rooted / "runs"))
    readers = {
        "runs": storage.list_runs, "stats": storage._aggregate_stats_by_structure, "ledger": lambda: usage_ledger.aggregate([]),
        "chats": lambda: [session_state._run_chat(key, st) for key, st in files], "board": lambda: task_board._scan_runs(rooted)}

    def forget():
        for cache in (storage._runs_cache, storage._stats_cache, usage_ledger._cache, session_state._run_chat_cache, task_board._view_cache):
            cache.clear()

    alone = {}
    with monkeypatch.context() as patch:
        patch.setattr(run_notes, "_takers", [])
        for name, read in readers.items():
            forget()
            alone[name] = read()
    assert len(alone["runs"]) == len(alone["board"]) == 4 and alone["stats"]["team"]["runs"] == 4 and ("r3", "chat-3") in alone["chats"]
    real, parsed = json.loads, []
    monkeypatch.setattr(json, "loads", lambda text: parsed.append(text) or real(text))
    for first in readers:
        forget()
        parsed.clear()
        assert {name: readers[name]() for name in sorted(readers, key=lambda name: name != first)} == alone
        assert len([text for text in parsed if '"structure"' in text]) == 4, f"{first} read first"


def test_a_run_is_answered_even_when_another_list_forgets_it_at_that_moment(rooted, monkeypatch):
    """목록은 저에게 보이지 않는 실행을 기억에서 지운다 - 막 생긴 실행은 그 목록에 없어, 다른 요청이 읽는 바로 그때 지워질 수 있다."""
    class Forgets(dict):
        def __setitem__(self, key, value):
            pass

    for name in ("_runs_cache", "_stats_cache"):
        monkeypatch.setattr(storage, name, Forgets())
    _run(rooted, "2026-11-02", "r0", status="completed", timestamp="2026-11-02T10:00:00Z", structure={"meta": {"id": "team", "group": "generated"}},
         call_executions=[{"agent_id": "codex", "model": "gpt", "status": "ok", "tokens": {"input": 10, "output": 1, "total": 11}, "seconds": 1}])
    assert [run["run_id"] for run in storage.list_runs()] == ["r0"]
    assert storage._aggregate_stats_by_structure()["team"]["runs"] == 1


@pytest.fixture
def teams(rooted, monkeypatch):
    """팀 파일을 쓰는 `put`, 목록의 이름들 `names()`, 그때 풀린 파일 `read`."""
    read, real = [], storage._structure_file
    monkeypatch.setattr(storage, "_listed_teams", {})
    monkeypatch.setattr(storage, "_structure_file", lambda path: read.append(path.stem) or real(path))

    def put(team_id: str, name: str, *, ago: float = 60, folder: str = "") -> Path:
        path = rooted / "structures" / folder / f"{team_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"meta": {"id": team_id, "name": name, "version": 1}, "graph": {"nodes": [{"id": "n", "kind": "agent"}], "edges": []}}), encoding="utf-8")
        os.utime(path, (time.time() - ago,) * 2)
        return path

    def names() -> list[str]:
        read.clear()
        return [row["meta"]["name"] for row in storage.list_structures()]
    return SimpleNamespace(put=put, names=names, read=read)


def test_an_unchanged_team_file_is_read_once_and_every_change_shows(teams, rooted):
    """화면마다 3초에 한 번 부르는 팀 목록은 그대로인 파일을 다시 풀지 않는다(D827). 고친 팀 · 새 팀 · 지운 팀 · 새 실행은 바로 보인다."""
    one, _two = teams.put("one", "One"), teams.put("two", "Two")
    assert teams.names() == ["One", "Two"] and teams.read == ["one", "two"]
    assert teams.names() == ["One", "Two"] and teams.read == []
    versions = {row["meta"]["id"]: row["base_version"] for row in storage.list_structures()}
    teams.put("one", "Uno", ago=59)
    assert teams.names() == ["Two", "Uno"] and teams.read == ["one"]
    assert storage.list_structures()[1]["base_version"] not in versions.values()
    teams.put("new", "New", ago=0)                                                 # 방금 바뀐 파일은 다음에도 다시 읽는다 - 시계 눈금 하나 안에 또 바뀔 수 있다
    assert teams.names() == teams.names() == ["New", "Two", "Uno"] and teams.read == ["new"]
    one.unlink()
    assert teams.names() == ["New", "Two"] and str(one) not in storage._listed_teams
    _run(rooted, "2026-11-02", "r0", status="completed", rating=4, structure={"meta": {"id": "two"}})
    assert storage.list_structures()[1]["meta"]["stats"]["runs"] == 1


def test_a_saved_team_covers_its_generated_twin_and_a_busy_file_comes_back(teams, monkeypatch):
    teams.put("one", "Generated", folder="generated")
    saved = teams.put("one", "Saved")
    assert teams.names() == ["Saved"] == teams.names()
    saved.unlink()
    assert teams.names() == ["Generated"]
    teams.put("one", "Saved again")
    with monkeypatch.context() as patch:                                           # 저장하는 순간의 Windows 는 읽기를 거절한다
        patch.setattr(storage, "_read_json", lambda path: (_ for _ in ()).throw(PermissionError(path)))
        assert teams.names() == ["Generated"]
    assert teams.names() == ["Saved again"]


def test_a_caller_that_fills_in_a_listed_team_does_not_change_the_next_list(teams):
    teams.put("one", "One")
    row = storage.list_structures()[0]
    row["meta"]["name"], row["source"], row["meta"]["stats"]["runs"] = "Changed", "changed", 99
    again = storage.list_structures()[0]
    assert (again["meta"]["name"], again["source"], again["meta"]["stats"]["runs"]) == ("One", "saved", 0)


def test_session_state_sees_a_run_change_on_the_next_read(rooted):
    session_state._doc_cache.clear()
    path = _run(rooted, "2026-11-02", "ddd", status="running")
    assert session_state._read_run(path)["status"] == "running"
    _run(rooted, "2026-11-02", "ddd", status="failed-with-longer-status")
    assert session_state._read_run(path)["status"] == "failed-with-longer-status"


def test_session_state_parses_an_unchanged_document_once(rooted, monkeypatch):
    session_state._doc_cache.clear()
    path = _run(rooted, "2026-11-02", "eee")
    parsed = []
    real = session_state.json.loads
    monkeypatch.setattr(session_state.json, "loads", lambda text: parsed.append(1) or real(text))
    first = session_state._read_run(path)
    assert session_state._read_run(path) is first
    assert len(parsed) == 1


def test_the_document_memo_is_bounded(tmp_path, monkeypatch):
    session_state._doc_cache.clear()
    monkeypatch.setattr(session_state, "_DOC_CACHE_MAX", 3)
    for n in range(10):
        path = tmp_path / f"{n}.json"
        path.write_text("{}", encoding="utf-8")
        session_state._read_run(path)
    assert len(session_state._doc_cache) <= 3


def test_a_broken_document_raises_like_a_plain_read(tmp_path):
    session_state._doc_cache.clear()
    path = tmp_path / "broken.json"
    path.write_text("{ nope", encoding="utf-8")
    with pytest.raises(ValueError):
        session_state._read_chat(path)
    with pytest.raises(OSError):
        session_state._read_chat(tmp_path / "absent.json")


def test_the_cached_views_hold_only_what_the_snapshot_reads(rooted):
    session_state._doc_cache.clear()
    run = _run(rooted, "2026-11-02", "ggg", events=["x" * 1000], result={"final_output": "y" * 1000}, workspace="w", origin="chat")
    assert set(session_state._read_run(run)) <= set(session_state._RUN_FIELDS)
    assert session_state._read_run(run)["workspace"] == "w"
    chat = sessions.sessions_dir() / "s.json"
    chat.write_text(json.dumps({"id": "s", "title": "t" * 500, "turns": 2, "workspace": "w", "updated_at": "u", "messages": [
        {"role": "assistant", "text": "z" * 1000, "run_id": "ggg"}, {"role": "user", "text": ""}, "not a dict"]}), encoding="utf-8")
    view = session_state._read_chat(chat)
    assert view == {"id": "s", "turns": 2, "workspace": "w", "updated_at": "u", "messages": [
        {"role": "assistant", "run_id": "ggg", "text": True}, {"role": "user", "run_id": None, "text": False}]}


def test_a_snapshot_from_the_cached_views_matches_one_from_the_full_documents(rooted, monkeypatch):
    _run(rooted, "2026-11-02", "hhh", chat_session_id="chat-1", workspace="w", origin="chat", node_states={"n": {"state": "ok"}})
    (sessions.sessions_dir() / "chat-1.json").write_text(json.dumps(
        {"id": "chat-1", "turns": 1, "updated_at": "2026-11-02T00:00:01Z", "workspace": "w",
         "messages": [{"role": "assistant", "text": "hi", "run_id": "hhh"}]}), encoding="utf-8")
    session_state._doc_cache.clear()
    viewed = session_state.snapshot()
    assert "chat:chat-1" in viewed["sessions"] and "run:hhh" in viewed["sessions"]
    assert session_state.snapshot()["sessions"] == viewed["sessions"]
    session_state._doc_cache.clear()
    monkeypatch.setattr(session_state, "_run_view", lambda doc: doc)
    monkeypatch.setattr(session_state, "_chat_view", lambda doc: doc)
    assert session_state.snapshot()["sessions"] == viewed["sessions"]


def test_list_docs_takes_a_reader_and_still_skips_broken_files(rooted):
    folder = sessions.sessions_dir()
    (folder / "good.json").write_text(json.dumps({"id": "good"}), encoding="utf-8")
    (folder / "broken.json").write_text("{ nope", encoding="utf-8")
    assert [d["id"] for d in sessions.list_docs()] == ["good"]
    seen = []

    def reader(path):
        seen.append(path.name)
        return json.loads(path.read_text(encoding="utf-8"))

    assert [d["id"] for d in sessions.list_docs(read=reader)] == ["good"]
    assert sorted(seen) == ["broken.json", "good.json"]


def test_storage_root_prefers_the_env_and_falls_back_to_the_code_tree(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    assert storage.root() == tmp_path
    monkeypatch.delenv("NABLA_ROOT")
    assert storage.root() == Path(storage.__file__).resolve().parents[1]


def test_the_roster_route_lists_models_once(rooted, monkeypatch):
    from backend import main as backend_main  # noqa: F401 - 라우트 등록
    from backend import roster
    from backend.registry_api import registry_roster

    _models_file(rooted, [{"id": "alpha", "interface": "api", "api": {"format": "openai", "model": "alpha-1"}}])
    (rooted / "registry" / "roster").mkdir()
    for aid in ("one", "two", "three"):
        (rooted / "registry" / "roster" / f"{aid}.json").write_text(json.dumps(
            {"id": aid, "name": aid, "runtime": "http", "engine": {"model_id": "alpha"}}), encoding="utf-8")
    assert len(roster.list_agents()) == 3
    reads = []
    real = availability.enrich_models
    monkeypatch.setattr(availability, "enrich_models", lambda rows: reads.append(1) or real(rows))
    assert sorted(row["id"] for row in registry_roster()) == ["one", "three", "two"]
    assert len(reads) == 1


def test_scoped_routes_answer_through_fastapi(rooted, monkeypatch):
    """범위를 여는 라우트가 FastAPI 시그니처 판독을 깨지 않는다 - `Request` 주석이 쿼리로 읽히면 422 다."""
    monkeypatch.setenv("NABLA_API_TOKEN", "x" * 32)
    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + "x" * 32
        client.headers["Host"] = "127.0.0.1"
        for path in ("/api/registry/models", "/api/registry/roster", "/api/registry/profiles", "/api/spend/agents"):
            assert client.get(path).status_code == 200, path


def test_files_are_read_with_their_own_stat_between_changes(rooted):
    """같은 크기로 고쳐 써도 수정 시각이 달라지면 다시 읽는다."""
    session_state._doc_cache.clear()
    path = _run(rooted, "2026-11-02", "fff", status="aaaa")
    assert session_state._read_run(path)["status"] == "aaaa"
    stamp = path.stat()
    path.write_text(path.read_text(encoding="utf-8").replace("aaaa", "bbbb"), encoding="utf-8")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000))
    assert session_state._read_run(path)["status"] == "bbbb"
