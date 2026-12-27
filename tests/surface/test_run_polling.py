"""폴링 표면의 커서·증분(감사 S-16)과 이벤트 로그 읽기의 결함(감사 S-17).

- `/runs/{id}/events` 는 줄 번호 커서다. 예전엔 매 폴링이 0번째 줄부터 다시 셌고(O(전체)), 빈 파일에서 500 이 났고,
  깨진 줄을 건너뛰면 `next` 가 뒤처져 같은 이벤트를 다시 냈다. 쓰는 중인(줄바꿈 없는) 마지막 줄은 소비하면 안 된다.
- `/runs/{id}/events` 의 run id 는 글롭 패턴에 들어간다 — `*`·`?` 가 다른 run 의 폴더를 집으면 안 된다.
- `/runs/active` 는 핸들마다 본 데까지 기억하고 새 이벤트만 접는다.
- `GET /runs/{id}?since=` 는 도는 run 의 이벤트를 그 뒤만 준다(안 주면 예전처럼 전량).
"""
from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from starlette.testclient import TestClient

from backend import main as main_mod
from backend import run_manager, run_record, runs_api, storage, turn_trace


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path / "runs"


def _log(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as fh:
        for ln in lines:
            fh.write(ln.encode("utf-8"))


def _ev(name, **kw):
    return json.dumps({"event": name, **kw}) + "\n"


def test_run_detail_omits_host_paths_without_mutating_disk(runs):
    path = runs / "2026-10-10" / "run_private"
    path.mkdir(parents=True)
    doc = {"run_id": "private", "status": "completed", "run_dir": str(path),
           "events_file": str(path / "events.ndjson"), "totals": {"calls": 1}}
    record = path / "run.json"
    record.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    original = record.read_bytes()
    with TestClient(main_mod.create_app()) as client:
        result = client.get("/api/runs/private")
    assert result.status_code == 200
    assert result.json() == {"run_id": "private", "status": "completed", "totals": {"calls": 1}}
    assert record.read_bytes() == original
    assert storage.get_run("private") == doc


def test_websocket_result_omits_host_paths_without_mutating_handle(runs):
    app = main_mod.create_app()
    handle = run_manager.RunHandle("private")
    handle.result = {"run_id": "private", "status": "completed", "run_dir": str(runs / "private"),
                     "events_file": str(runs / "private" / "events.ndjson"), "totals": {"calls": 1}}
    original = dict(handle.result)
    handle.done.set()
    app.state.manager.handles["private"] = handle
    with TestClient(app) as client, client.websocket_connect("/api/runs/private/stream") as ws:
        result = ws.receive_json()
    assert result == {"event": "result", "run": {"run_id": "private", "status": "completed", "totals": {"calls": 1}}}
    assert handle.result == original


def test_a_failed_run_says_why_whichever_way_the_screen_reads_it(runs):
    """화면은 도는 run 을 소켓으로 지켜보고 끝난 run 은 읽어 온다 - 둘 다 Tasks 와 같은 한 줄을 싣는다. 디스크의 기록에는 적지 않는다."""
    path = runs / "2026-10-10" / "run_late"
    path.mkdir(parents=True)
    doc = {"run_id": "late", "status": "failed", "structure": {"graph": {"nodes": [{"id": "a", "agent_ref": "codex"}]}},
           "node_executions": [{"node": "a", "status": "timeout", "error": "timeout"}]}
    app = main_mod.create_app()
    handle = run_manager.RunHandle("late")
    handle.result = doc
    handle.done.set()
    app.state.manager.handles["late"] = handle
    with TestClient(app) as client:
        with client.websocket_connect("/api/runs/late/stream") as ws:
            watched = ws.receive_json()["run"]
        app.state.manager.handles.clear()
        (path / "run.json").write_text(json.dumps(doc), encoding="utf-8")
        read = client.get("/api/runs/late").json()
    assert watched == read == {**doc, "failure": "It ran out of time"}
    assert storage.get_run("late") == doc


def test_the_stream_sends_waiting_events_together_only_to_a_screen_that_asks(runs):
    """일꾼이 수백인 스웜은 사건을 초당 수백 개 낸다(D851) — 묻는 화면에는 모아 보내고, 묻지 않은 클라이언트에는 전처럼 하나씩 보낸다."""
    app = main_mod.create_app()
    handle = run_manager.RunHandle("busy")
    total = runs_api.STREAM_ROWS * 2 + 1
    handle.events = [{"event": "node_output", "n": n} for n in range(total)]
    handle.result = {"run_id": "busy", "status": "completed"}
    handle.done.set()
    app.state.manager.handles["busy"] = handle

    def frames(address):
        got = []
        with client.websocket_connect(address) as ws:
            while not got or got[-1]["event"] != "result":
                got.append(ws.receive_json())
        return got

    with TestClient(app) as client:
        together, alone = frames("/api/runs/busy/stream?batch=1"), frames("/api/runs/busy/stream")
    assert [frame["event"] for frame in together] == ["batch", "batch", "node_output", "result"]      # 하나뿐인 묶음은 그 사건 그대로다
    assert [event for frame in together[:-1] for event in frame.get("events", [frame])] == handle.events
    assert alone == [*handle.events, {"event": "result", "run": handle.result}] and together[-1] == alone[-1]


def test_a_run_of_thousands_of_calls_is_written_out_off_the_event_loop_and_only_announced_on_the_stream(runs, monkeypatch):
    """조각이 만 개인 run 의 기록은 십몇 MB 다(D851) — 옮겨 적는 동안 다른 요청이 멈추지 않고, 모아 받는 화면의 소켓에는 다 됐다는 말만 간다."""
    path = runs / "2026-10-10" / "run_huge"
    path.mkdir(parents=True)
    doc = {"run_id": "huge", "status": "completed", "run_dir": str(path), "events_file": str(path / "events.ndjson"),
           "node_executions": [{"node": f"w#{n}", "output_raw": f"답 {n}"} for n in range(run_record.LONG + 1)]}
    seen = {key: value for key, value in doc.items() if key not in ("run_dir", "events_file")}
    app = main_mod.create_app()
    handle = run_manager.RunHandle("huge")
    handle.result = doc
    handle.done.set()
    app.state.manager.handles["huge"] = handle
    on_loop, dumps = [], run_record.dumps

    def watched(value):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            on_loop.append(False)
        else:
            on_loop.append(True)
        return dumps(value)
    monkeypatch.setattr(run_record, "dumps", watched)
    with TestClient(app) as client:
        with client.websocket_connect("/api/runs/huge/stream?batch=1") as ws:
            assert ws.receive_json() == {"event": "result", "run_id": "huge"}
        with client.websocket_connect("/api/runs/huge/stream") as ws:
            assert ws.receive_json() == {"event": "result", "run": seen}
        held = client.get("/api/runs/huge")                             # 아직 서버가 쥐고 있을 때
        app.state.manager.handles.clear()
        (path / "run.json").write_text(dumps(doc), encoding="utf-8")
        kept = client.get("/api/runs/huge")                             # 파일에서 읽을 때
    for got in (held, kept):
        assert got.status_code == 200 and got.headers["content-type"] == "application/json" and got.json() == seen
    assert on_loop == [False, False]


def test_the_trace_of_thousands_of_calls_is_written_out_off_the_event_loop(runs, monkeypatch):
    path = runs / "2026-10-10" / "run_long"
    path.mkdir(parents=True)
    (path / "run.json").write_text(json.dumps({"run_id": "long", "status": "completed"}), encoding="utf-8")
    trace = {"schema": 1, "run_id": "long", "live": False, "turns": [{"node": f"w#{n}", "iteration": 1, "steps": [{"id": "s1", "text": f"말 {n}"}]} for n in range(run_record.LONG + 1)]}
    monkeypatch.setattr(turn_trace, "run_trace", lambda *a, **kw: trace)
    on_loop, dumps = [], run_record.dumps

    def watched(value):
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop()
            on_loop.append("here")
        return dumps(value)
    monkeypatch.setattr(run_record, "dumps", watched)
    with TestClient(main_mod.create_app()) as client:
        got = client.get("/api/runs/long/trace")
    assert got.status_code == 200 and got.headers["content-type"] == "application/json" and got.json() == trace and not on_loop


def test_the_full_text_of_a_call_is_read_from_its_own_folder_only(runs):
    path = runs / "2026-10-10" / "run_big"
    call = path / "nodes" / "012_w_p1"
    call.mkdir(parents=True)
    (call / "prompt.txt").write_text("보낸 글", encoding="utf-8")
    (path / "nodes" / "013_w_p2").mkdir()                               # 답도 프롬프트도 남기지 못한 호출
    (path / "prompt.txt").write_text("다른 자리의 글", encoding="utf-8")
    (path / "run.json").write_text(json.dumps({"run_id": "big", "status": "completed"}), encoding="utf-8")
    with TestClient(main_mod.create_app()) as client:
        assert client.get("/api/runs/big/texts/012_w_p1").json() == {"prompt": "보낸 글", "output": ""}
        (call / "output.txt").write_text("답 전부", encoding="utf-8")
        assert client.get("/api/runs/big/texts/012_w_p1").json() == {"prompt": "보낸 글", "output": "답 전부"}
        for address in ("big/texts/013_w_p2", "big/texts/014_none", "big/texts/%2e%2e", "big/texts/%2e", "big/texts/..%5c..%5crun_big", "none/texts/012_w_p1"):
            assert client.get(f"/api/runs/{address}").status_code == 404, address


def test_the_words_of_a_call_are_read_while_it_runs_and_afterwards(runs):
    """말을 따로 두는 호출(D851) — 도는 동안은 러너가 쥔 것을, 끝나면 그 호출의 폴더를 읽는다. 이어 읽는 쪽은 마지막에 받은 줄부터 다시 청한다 — 그 줄은 자란다."""
    path = runs / "2026-10-10" / "run_big"
    call = path / "nodes" / "012_w_p1"
    call.mkdir(parents=True)
    app = main_mod.create_app()
    handle = _live(app, "big")
    handle.runner.run_dir = str(path)
    kept = run_record.Stream("012_w_p1")
    handle.runner._streams = {"w#p1": kept}
    client = TestClient(app)

    def read(since, folder="012_w_p1"):
        got = client.get(f"/api/runs/big/texts/{folder}", params={"since": since})
        assert got.status_code == 200, got.text
        return got.json()
    assert read(0) == {"stream": [], "done": False}
    for text in ("하나", " 둘"):
        kept.add({"kind": "text", "text": text})
    assert read(0) == {"stream": [{"kind": "text", "text": "하나"}, {"kind": "text", "text": " 둘"}], "done": False}
    kept.add({"kind": "text", "text": " 셋"})
    kept.add({"kind": "tool", "tool": "Read"})
    assert read(1) == {"stream": [{"kind": "text", "text": " 둘 셋"}, {"kind": "tool", "tool": "Read"}], "done": False}
    assert read(9)["stream"] == [] and len(read(-1)["stream"]) == 3
    assert read(0, "013_w_p2") == {"stream": [], "done": True}

    handle.runner._streams.clear()
    (call / "stream.ndjson").write_text(kept.dumps(), encoding="utf-8")
    assert read(2) == {"stream": kept.rows, "done": True}               # 끝난 호출은 늘 전부다
    (call / "stream.ndjson").unlink()
    (call / "output.txt").write_text("답", encoding="utf-8")
    assert read(0) == {"stream": [{"kind": "text", "text": "답"}], "done": True}
    assert read(0, "%2e%2e") == {"stream": [], "done": True} and client.get("/api/runs/none/texts/x", params={"since": 0}).status_code == 404
    assert client.get("/api/runs/big/texts/012_w_p1", params={"since": "x"}).status_code == 422


# ── 이벤트 로그 읽기 ──────────────────────────────────────────────────
def test_missing_and_empty_logs_are_empty_not_errors(tmp_path):
    p = tmp_path / "events.ndjson"
    assert run_manager.read_event_log(p, 0, 10) == ([], 0)
    p.write_bytes(b"")
    assert run_manager.read_event_log(p, 0, 10) == ([], 0)
    assert run_manager.read_event_log(p, 5, 10) == ([], 5)            # 아직 자라지 않은 자리는 그대로


def test_broken_lines_advance_the_cursor(tmp_path):
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("a"), "{not json\n", _ev("b")])
    evs, nxt = run_manager.read_event_log(p, 0, 10)
    assert [e["event"] for e in evs] == ["a", "b"] and nxt == 3     # 예전엔 next=2 → 다음 폴링이 b 를 다시 냈다
    assert run_manager.read_event_log(p, nxt, 10) == ([], 3)


def test_a_line_still_being_written_is_not_consumed(tmp_path):
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("a"), '{"event": "b"'])                            # 러너가 아직 쓰는 중
    evs, nxt = run_manager.read_event_log(p, 0, 10)
    assert [e["event"] for e in evs] == ["a"] and nxt == 1
    _log(p, ["}\n"])
    evs, nxt = run_manager.read_event_log(p, nxt, 10)
    assert [e["event"] for e in evs] == ["b"] and nxt == 2


def test_limit_and_cursor_are_line_numbers(tmp_path):
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("e", i=i) for i in range(10)])
    got, since = [], 0
    for _ in range(4):
        evs, since = run_manager.read_event_log(p, since, 3)
        got += [e["i"] for e in evs]
    assert got == list(range(10)) and since == 10


def test_the_next_poll_seeks_instead_of_rescanning(tmp_path):
    """두 번째 폴링은 기억한 바이트 위치로 바로 간다 — 앞부분을 다시 읽지 않는다."""
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("e", i=i) for i in range(50)])
    _, nxt = run_manager.read_event_log(p, 0, 1000)
    assert run_manager._cursor_near(str(p), nxt) == (50, p.stat().st_size)
    # 앞부분을 같은 길이의 쓰레기로 덮어도(append-only 위반 흉내) 기억한 자리 뒤만 읽으므로 답이 맞다
    data = p.read_bytes()
    p.write_bytes(b"x" * (len(data) - 1) + b"\n")
    _log(p, [_ev("tail")])
    evs, nxt2 = run_manager.read_event_log(p, nxt, 1000)
    assert [e["event"] for e in evs] == ["tail"] and nxt2 == 51


def test_a_shrunk_log_drops_the_cached_cursor(tmp_path):
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("e", i=i) for i in range(5)])
    _, nxt = run_manager.read_event_log(p, 0, 100)
    p.write_bytes(_ev("only").encode())                              # 캐시한 위치보다 짧아졌다
    evs, _ = run_manager.read_event_log(p, 0, 100)
    assert [e["event"] for e in evs] == ["only"]


def test_events_route_on_an_empty_log_is_200(runs):
    d = runs / "2026-01-01" / "run_abc123"
    d.mkdir(parents=True)
    (d / "events.ndjson").write_bytes(b"")
    r = TestClient(main_mod.create_app()).get("/api/runs/abc123/events")
    assert r.status_code == 200 and r.json()["events"] == [] and r.json()["next"] == 0 and r.json()["has_more"] is False


def test_read_event_log_page_distinguishes_exact_page_eof_from_more_lines(tmp_path):
    p = tmp_path / "events.ndjson"
    assert run_manager.read_event_log_page(p, 0, 10) == ([], 0, False)
    assert run_manager.read_event_log_page(p, 0, 0) == ([], 0, False)

    # 정확히 limit 줄로 끝나는 파일 — has_more 는 False(불필요한 빈 왕복 없음)
    _log(p, [_ev("e", i=i) for i in range(4)])
    evs, nxt, more = run_manager.read_event_log_page(p, 0, 4)
    assert [e["i"] for e in evs] == [0, 1, 2, 3] and nxt == 4 and more is False

    # 뒤에 아직 쓰는 중인(개행 없는) 줄만 있으면 has_more 는 False
    _log(p, ['{"event": "partial"'])
    evs, nxt, more = run_manager.read_event_log_page(p, 0, 4)
    assert [e["i"] for e in evs] == [0, 1, 2, 3] and nxt == 4 and more is False

    # 줄이 완결되면 has_more 는 True
    _log(p, ["}\n"])
    evs, nxt, more = run_manager.read_event_log_page(p, 0, 4)
    assert [e["i"] for e in evs] == [0, 1, 2, 3] and nxt == 4 and more is True
    evs2, nxt2, more2 = run_manager.read_event_log_page(p, nxt, 4)
    assert [e["event"] for e in evs2] == ["partial"] and nxt2 == 5 and more2 is False


def test_read_event_log_page_handles_corrupt_lines_across_page_boundary(tmp_path):
    p = tmp_path / "events.ndjson"
    _log(p, [_ev("e", i=0), _ev("e", i=1), "{corrupt\n", _ev("e", i=2)])
    evs1, nxt1, more1 = run_manager.read_event_log_page(p, 0, 2)
    assert [e["i"] for e in evs1] == [0, 1] and nxt1 == 2 and more1 is True
    evs2, nxt2, more2 = run_manager.read_event_log_page(p, nxt1, 2)
    assert [e["i"] for e in evs2] == [2] and nxt2 == 4 and more2 is False

    # 깨진 줄만으로 끝나는 꼬리도 커서를 끝까지 전진시키고 has_more=False 로 닫는다
    p2 = tmp_path / "tail_corrupt.ndjson"
    _log(p2, [_ev("e", i=0), "{broken\n"])
    evs1, nxt1, more1 = run_manager.read_event_log_page(p2, 0, 1)
    assert [e["i"] for e in evs1] == [0] and nxt1 == 1 and more1 is True
    evs2, nxt2, more2 = run_manager.read_event_log_page(p2, nxt1, 1)
    assert evs2 == [] and nxt2 == 2 and more2 is False


def test_finished_run_events_over_2000_pages_to_completion_in_order(runs):
    """끝난 run(done=True)이라도 2,000건 넘는 로그가 has_more 로 끝까지 누락 없이 이어진다(UI-1)."""
    d = runs / "2026-12-03" / "run_bigrun01"
    total = 4505
    _log(d / "events.ndjson", [_ev("node_output", seq=i) for i in range(total)])
    (d / "run.json").write_text(json.dumps({"run_id": "bigrun01", "status": "completed"}), encoding="utf-8")

    c = TestClient(main_mod.create_app())
    collected: list[int] = []
    since = 0
    pages = 0
    while True:
        resp = c.get("/api/runs/bigrun01/events", params={"since": since})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        pages += 1
        assert body["done"] is True
        collected.extend(ev["seq"] for ev in body["events"])
        since = body["next"]
        if not body["has_more"]:
            break
        assert pages < 10
    assert pages == 3                                       # 2000 + 2000 + 505
    assert since == total
    assert collected == list(range(total))


def test_events_route_checks_done_before_reading_log_to_avoid_completion_race(runs, monkeypatch):
    """읽기 직후에 run 이 종료되는 경합에서도 done=False 로 답해 다음 폴링이 끝 이벤트를 회수한다."""
    d = runs / "2026-12-03" / "run_racerun1"
    _log(d / "events.ndjson", [_ev("run_start", seq=0)])
    app = main_mod.create_app()
    handle = run_manager.RunHandle("racerun1")
    handle.run_dir = d
    app.state.manager.handles["racerun1"] = handle

    real_read = run_manager.read_event_log_page

    def read_then_finish(path, since, limit):
        evs, nxt, more = real_read(path, since, limit)
        _log(path, [_ev("run_end", seq=1)])
        handle.done.set()
        return evs, nxt, more

    from backend import runs_api

    monkeypatch.setattr(runs_api, "read_event_log_page", read_then_finish)
    c = TestClient(app)
    first = c.get("/api/runs/racerun1/events", params={"since": 0}).json()
    assert first["done"] is False and [e["seq"] for e in first["events"]] == [0]
    second = c.get("/api/runs/racerun1/events", params={"since": first["next"]}).json()
    assert second["done"] is True and second["has_more"] is False and [e["seq"] for e in second["events"]] == [1]


@pytest.mark.parametrize("rid", ["%2A", "abc12%3F", "abc%5B1%5D23"])        # `*` · `?` · `[1]`
def test_glob_metacharacters_do_not_pick_another_run(runs, rid):
    d = runs / "2026-01-01" / "run_abc123"
    _log(d / "events.ndjson", [_ev("secret")])
    c = TestClient(main_mod.create_app())
    assert c.get("/api/runs/abc123/events").status_code == 200
    assert c.get(f"/api/runs/{rid}/events").status_code == 404


def test_valid_run_id_rule():
    assert storage.valid_run_id("0123456789ab") and storage.valid_run_id("r1")
    for bad in ("", "*", "a?b", "a[b]", "a/b", "a\\b", "..", ".x", "a" * 65, None, 12):
        assert not storage.valid_run_id(bad), bad


# ── /runs/active 증분 접기 · GET /runs/{id}?since= ─────────────────────
class _Runner:
    def __init__(self):
        self.structure = {"meta": {"id": "s", "name": "S"},
                          "graph": {"nodes": [{"id": "a", "agent_ref": "claude"}, {"id": "b", "agent_ref": "codex"},
                                              {"id": "c"}]}}
        self.node_states = {"a": {"state": "done"}, "b": {"state": "running"}}
        self.mode, self.query, self.call_count = "manual", "q", 1
        self.run_dir = "unused"


def _live(app, rid="r1"):
    h = run_manager.RunHandle(rid)
    h.runner = _Runner()
    app.state.manager.handles[rid] = h
    return h


def test_runs_active_folds_only_new_events(runs):
    app = main_mod.create_app()
    h = _live(app)
    h.events += [{"event": "node_start", "node": "a", "model": "m1", "iteration": 1},
                 {"event": "node_output", "node": "a", "chunk": "x" * 10},
                 {"event": "node_end", "node": "a", "model": "m1", "output_preview": "said  a\nthing", "status": "ok"},
                 {"event": "node_start", "node": "b", "model": "m2", "iteration": 1}]
    c = TestClient(app)
    run = next(r for r in c.get("/api/runs/active").json()["runs"] if r["run_id"] == "r1")
    assert run["active_nodes"] == [{"node": "b", "model": "m2", "iteration": 1, "agent_id": "codex"}]
    assert run["busy_agents"] == ["codex"] and run["done_nodes"] == 1
    assert run["says"] == [{"node": "a", "model": "m1", "agent_id": "claude", "text": "said a thing", "status": "ok"}]
    assert h.activity._seen == 4

    h.events += [{"event": "node_end", "node": "b", "model": "m2", "output_preview": "b", "status": "ok"},
                 {"event": "node_start", "node": "a", "model": "m1", "iteration": 2}]
    run = next(r for r in c.get("/api/runs/active").json()["runs"] if r["run_id"] == "r1")
    assert [a["node"] for a in run["active_nodes"]] == ["a"] and run["active_nodes"][0]["iteration"] == 2
    assert run["done_nodes"] == 2 and [s["node"] for s in run["says"]] == ["a", "b"]
    assert h.activity._seen == 6


def test_runs_active_of_a_huge_swarm_names_the_graph_and_who_waits(runs):
    """조각이 수천인 스웜도 열린 화면마다 3초에 한 번 읽는다(D851) — 조각 전부의 상태가 아니라 그래프의 노드와 사람을 기다리는 것만 싣는다. 일하는 에이전트는 빠뜨리지 않는다."""
    app = main_mod.create_app()
    h = _live(app)
    pieces = [f"b#piece-{n}" for n in range(runs_api.STATES_SHOWN + 100)]
    h.runner.node_states.update({p: {"state": "running", "agent_id": "codex"} for p in pieces})
    h.runner.node_states["b#asks"] = {"state": "waiting", "reason": "awaiting_input", "agent_id": "codex"}
    h.events += [{"event": "node_start", "node": p, "model": "m2", "iteration": 1} for p in pieces]
    run = next(r for r in TestClient(app).get("/api/runs/active").json()["runs"] if r["run_id"] == "r1")
    assert set(run["nodes"]) == {"a", "b", "b#asks"} and run["waiting"] == ["b#asks"]
    assert run["active_count"] == len(pieces) and len(run["active_nodes"]) == runs_api.STATES_SHOWN
    assert run["busy_agents"] == ["codex"]
    assert len(h.runner.node_states) == len(pieces) + 3         # 러너의 것은 그대로다


def test_says_keep_only_the_last_four():
    fold = run_manager.ActivityFold()
    evs = [{"event": "node_end", "node": f"n{i}", "output_preview": str(i)} for i in range(7)]
    _, done, says = fold.advance(evs)
    assert done == 7 and [s["text"] for s in says] == ["3", "4", "5", "6"]


def test_get_run_since_returns_only_the_tail(runs):
    app = main_mod.create_app()
    h = _live(app)
    h.events += [{"event": "e", "i": i} for i in range(5)]
    c = TestClient(app)
    full = c.get("/api/runs/r1").json()
    assert full["status"] == "running" and len(full["events"]) == 5 and full["next"] == 5   # 안 주면 전량(예전 그대로)
    tail = c.get("/api/runs/r1", params={"since": 3}).json()
    assert [e["i"] for e in tail["events"]] == [3, 4] and tail["next"] == 5
    assert c.get("/api/runs/r1", params={"since": 9}).json()["events"] == []


def test_finished_event_log_retries_transient_io_at_same_cursor(runs, monkeypatch):
    folder = runs / "2026-01-01" / "run_abc123"
    folder.mkdir(parents=True)
    log = folder / "events.ndjson"
    _log(log, [_ev("start"), _ev("run_end")])
    client = TestClient(main_mod.create_app())
    original = type(log).open

    def busy(path, *args, **kwargs):
        if path == log:
            raise PermissionError
        return original(path, *args, **kwargs)

    url = "/api/runs/abc123/events?since=1"
    with monkeypatch.context() as patch:
        patch.setattr(type(log), "open", busy)
        failed = client.get(url)
        assert failed.status_code == 503 and failed.headers["Retry-After"] == "2"
    assert client.get(url).json()["events"][0]["event"] == "run_end"
