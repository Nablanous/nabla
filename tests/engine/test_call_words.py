"""호출마다 따로 두는 말(D851) — `run_record.Stream` 에 접은 말이 사건으로 흘린 말과 같은 뜻인지, 러너가 그것을 어디에 적고 언제 놓는지, 작업 기록이 도는 동안과 끝난 뒤에 무엇을 읽는지.

호출이 많은 스웜의 호출만 이렇게 한다. 어느 호출이 그런지 정하는 것은 `test_swarm_records.py` 가 재고, 여기서는 블록에 `_apart` 를 붙여 부른다.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from backend import node_card, run_record, turn_trace
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import events_of, make_runner, node, team
from _paths import REPO_ROOT

T0 = datetime(2026, 12, 25, 3, 0, 0, tzinfo=timezone.utc)


def at(n: float) -> str:
    return (T0 + timedelta(seconds=n)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def kept(rows):
    held = run_record.Stream("001_w")
    for row in rows:
        held.add(dict(row))
    return held.rows


def say(text, **more):
    return {"kind": "text", "text": text, **more}


# ── 접기 ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("before, after, joined", [
    (say("하나"), say(" 둘"), say("하나 둘")),
    ({"kind": "say", "text": "a"}, {"kind": "say", "text": "b"}, {"kind": "say", "text": "ab"}),
    (say("a", parent_id="1:t"), say("b", parent_id="1:t"), say("ab", parent_id="1:t")),
    (say("a", block_id="1:b", text_mode="append"), say("b", block_id="1:b", text_mode="append"), say("ab", block_id="1:b", text_mode="append")),
    (say("a", block_id="1:b", text_mode="append"), say("b", block_id="1:b", text_mode="append", block_done=True), say("ab", block_id="1:b", text_mode="append", block_done=True)),
    (say("a", block_id="1:b", text_mode="append"), say("whole", block_id="1:b", text_mode="replace"), say("whole", block_id="1:b", text_mode="replace")),
    (say("whole", block_id="1:b", text_mode="replace"), say(" more", block_id="1:b", text_mode="append"), say("whole more", block_id="1:b", text_mode="replace")),
    ({"kind": "think", "text": "a", "block_id": "1:b", "text_mode": "append"}, {"kind": "think", "text": "b", "block_id": "1:b", "text_mode": "append"},
     {"kind": "think", "text": "ab", "block_id": "1:b", "text_mode": "append"}),
    ({"kind": "tool_output", "call_id": "1:c", "text": "x\n", "text_mode": "append"}, {"kind": "tool_output", "call_id": "1:c", "text": "y\n", "text_mode": "append"},
     {"kind": "tool_output", "call_id": "1:c", "text": "x\ny\n", "text_mode": "append"})])
def test_words_that_follow_each_other_become_one_row(before, after, joined):
    """첫 조각은 제 줄로 남고(언제 시작했나) 그다음부터 한 줄이 자란다(마지막 말이 온 때)."""
    assert kept([{"ts": at(0), **before}, {"ts": at(1), **before}, {"ts": at(2), **after}]) == [{"ts": at(0), **before}, {"ts": at(2), **joined}]


@pytest.mark.parametrize("before, after", [
    ({"kind": "think", "text": "a"}, {"kind": "think", "text": "b"}),                                          # 생각은 하나가 한 줄이다
    (say("a"), {"kind": "say", "text": "b"}), (say("a"), say("b", parent_id="1:t")), (say("a", parent_id="1:t"), say("b", parent_id="1:u")),
    (say("a", block_id="1:b", text_mode="append"), say("b", block_id="1:c", text_mode="append")),
    (say("a", block_id="1:b", text_mode="append", block_done=True), say("b", block_id="1:b", text_mode="append")),
    (say("a"), say("b", block_id="1:b", text_mode="append")), (say("a", block_id="1:b", text_mode="append"), say("b", block_id="1:b")),
    ({"kind": "tool", "tool": "Read", "call_id": "1:c"}, {"kind": "tool", "tool": "Read", "call_id": "1:c"}),
    ({"kind": "tool_output", "call_id": "1:c", "text": "x", "text_mode": "append"}, {"kind": "tool_output", "call_id": "1:d", "text": "y", "text_mode": "append"}),
    (say("a" * run_record.ROW), say("b"))])
def test_rows_of_different_things_stay_apart(before, after):
    rows = [{"ts": at(0), **say("첫 말. ")}, {"ts": at(1), **before}, {"ts": at(2), **after}]
    assert kept(rows) == rows


def test_the_first_piece_of_each_run_of_words_never_grows():
    """생각이 언제 시작했는지, 첫 말이 언제 왔는지는 그 줄의 시각이 말한다."""
    think = {"kind": "think", "block_id": "1:t", "text_mode": "append"}
    rows = [say("하나"), say(" 둘"), say(" 셋"), {**think, "text": "가"}, {**think, "text": "나"}, {**think, "text": "다"}, say("넷"), say(" 다섯"), say(" 여섯")]
    assert [row["text"] for row in kept(rows)] == ["하나", " 둘 셋", "가", "나다", "넷", " 다섯 여섯"]


def some_rows(rng, count):
    """CLI 와 API 가 내는 조각들 — 차례와 겹침은 아무렇게나다. 덩이를 통째로 가는 조각(`replace`)도 있다."""
    rows = []
    for n in range(count):
        kind = rng.choice(["text"] * 5 + ["say", "say", "think", "tool", "result", "tool_output", "block", "block", "block", "status"])
        row = {"kind": kind, "text": rng.choice(["가", "나다 ", "x\n", " ", "end."])}
        mode = {"text_mode": rng.choice(["append"] * 3 + ["replace"])}
        if kind == "block":
            what = rng.choice(["text", "say", "think"])
            row.update(kind=what, block_id=f"1:{'t' if what == 'think' else 'b'}{rng.randrange(2)}", **mode, **({"block_done": True} if rng.random() < 0.1 else {}))
        elif kind == "tool":
            row = {"kind": "tool", "tool": "Read", "target": "a.py", "call_id": f"1:{rng.randrange(4)}"}
        elif kind in ("result", "tool_output"):
            row.update(call_id=f"1:{rng.randrange(4)}", **({"ok": True} if kind == "result" else mode))
        if rng.random() < 0.15:
            row["parent_id"] = "1:sub"
        rows += [{"ts": at(1 + n * 0.25 + again * 0.05), **row} for again in range(rng.choice([1, 1, 3]))]
    return rows


def test_joined_words_read_the_same_in_the_work_log():
    rng = random.Random(3)
    for turn in range(200):
        rows = some_rows(rng, rng.randrange(1, 60))
        head, tail = {"event": "node_start", "node": "w", "iteration": 1, "ts": at(0), "model": "claude-code"}, {"event": "node_end", "node": "w", "iteration": 1, "status": "ok", "ts": at(99)}
        single, joined = (turn_trace.build([head, *({"event": "node_output", "node": "w", "iteration": 1, **row} for row in some), tail], now=T0) for some in (rows, kept(rows)))
        assert joined == single, turn


SCREEN = """
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const { transcriptOf } = await import(pathToFileURL(process.argv[2]).href)
process.stdout.write(JSON.stringify(JSON.parse(readFileSync(process.argv[3], 'utf8')).map((events) => transcriptOf(events))))
"""


def test_joined_words_read_the_same_on_the_screen(tmp_path):
    """화면의 접기(`cliTranscript.transcriptOf`)를 node 로 부른다 — 글, 생각한 시간, 도구가 돈 시간, 하위 에이전트의 자리까지 낱낱의 조각으로 읽은 것과 같다."""
    if not (js := shutil.which("node")):
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node 가 PATH 에 없다")
    rng = random.Random(4)
    turns = [some_rows(rng, rng.randrange(1, 60)) for _ in range(300)]
    script, data = tmp_path / "screen.mjs", tmp_path / "turns.json"
    script.write_text(SCREEN, encoding="utf-8")
    data.write_text(json.dumps([[{"event": "node_output", "node": "w", "iteration": 1, **row} for row in rows] for turn in turns for rows in (turn, kept(turn))]), encoding="utf-8")
    ran = subprocess.run([js, str(script), str(REPO_ROOT / "frontend/src/lib/cliTranscript.js"), str(data)], capture_output=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stderr[-2000:]
    read = json.loads(ran.stdout)
    assert sum(len(kept(turn)) for turn in turns) < sum(map(len, turns)) * 0.9                       # 정말 이은 줄들이다
    for n in range(len(turns)):
        assert read[2 * n + 1] == read[2 * n], n


def test_a_call_that_only_said_its_answer_needs_no_second_copy():
    held = run_record.Stream("001_w")
    for word in ("답은 ", "이것", "이다.\n"):
        held.add(say(word))
    assert held.only_said("답은 이것이다.") and not held.only_said("답은 저것이다.")
    held.add({"kind": "tool", "tool": "Read"})
    assert not held.only_said("답은 이것이다.")
    held = run_record.Stream("001_w")
    held.add(say("답", parent_id="1:t"))                                 # 하위 에이전트의 말은 답이 아니다
    assert not held.only_said("답")


def test_the_words_of_a_finished_call_come_from_its_own_folder(tmp_path):
    call = tmp_path / "nodes" / "003_w"
    call.mkdir(parents=True)
    assert run_record.stream(tmp_path, "003_w") == []                      # 말을 남기지 못한 호출
    (call / "output.txt").write_text("답", encoding="utf-8")
    assert run_record.stream(tmp_path, "003_w") == [{"kind": "text", "text": "답"}]
    (call / "stream.ndjson").write_text('{"kind": "text", "text": "a\\u2028b"}\n[1]\nbroken\n{"kind": "tool", "tool": "Read"}\n{"kind": "te', encoding="utf-8")
    assert run_record.stream(tmp_path, "003_w") == [{"kind": "text", "text": "a\u2028b"}, {"kind": "tool", "tool": "Read"}]
    for folder in ("..", "../nodes/003_w", "none", "", None):
        assert run_record.stream(tmp_path, folder) == []


# ── 러너 ─────────────────────────────────────────────────────────────────
SAID = [{"kind": "text", "text": "먼저 "}, {"kind": "text", "text": "본다. "}, {"kind": "think", "text": "어디부터"}, {"kind": "think", "text": "차례대로"},
        {"kind": "tool", "tool": "Read", "target": "a.py", "call_id": "c1"}, {"kind": "result", "call_id": "c1", "ok": True, "text": "코드", "lines": 1},
        {"kind": "tool", "tool": "Agent", "target": "Look", "call_id": "t1", "agent": "Explore", "task": "찾아라"},
        {"kind": "text", "text": "찾", "parent_id": "t1"}, {"kind": "text", "text": "는 중", "parent_id": "t1"}, {"kind": "text", "text": "이다", "parent_id": "t1"}, {"kind": "result", "call_id": "t1", "ok": True, "text": "찾음"},
        {"kind": "text", "text": "고", "block_id": "b", "text_mode": "append"}, {"kind": "text", "text": "쳤다", "block_id": "b", "text_mode": "append", "block_done": True}]


def talker(said=SAID, answer="끝났다", then=None):
    """말을 흘리고 답하는 어댑터."""
    class Talker(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, *, on_progress=None, **kw):
            for event in said:
                on_progress(dict(event))
                await asyncio.sleep(0)
            if then is not None and (got := await then(on_progress)) is not None:
                return got
            return AdapterResult(text=answer, duration=0.01, tokens={"input": 1, "output": 1}, raw=answer, ok=True)
    Talker.__name__ = "MockAdapter"
    return Talker


def plain(value):
    """이 run 의 이름과 시각(과 시각의 셈)을 뺀 것."""
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items() if key not in ("run_id", "id", "share", "slowest") and not key.endswith("_at") and "second" not in key and "offset" not in key}
    return [plain(item) for item in value] if isinstance(value, list) else value


def trace_of(r, **kw):
    return turn_trace.run_trace(r.run_id, folder=r.run_dir, node="w", **kw)


def one(tmp_path, adapter, *, apart=True, **more):
    r = make_runner(team([node("w", **({"_apart": True} if apart else {}), **more)], [], "w"), tmp_path, factory=adapter)
    return r, asyncio.run(asyncio.wait_for(r.run(), 60))


def test_a_call_with_its_own_words_leaves_the_same_work_log(tmp_path):
    usual, before = one(tmp_path / "a", talker(), apart=False)
    r, after = one(tmp_path / "b", talker())
    assert before["status"] == after["status"] == "completed" and after["final_output"] == before["final_output"]
    assert [e["event"] for e in events_of(r)] == [e["event"] for e in events_of(usual) if e["event"] != "node_output"]
    start = next(e for e in events_of(r) if e["event"] == "node_start")
    folder = r.run_dir / "nodes" / start["stream"]
    assert "stream" not in next(e for e in events_of(usual) if e["event"] == "node_start") and (folder / "output.txt").read_text(encoding="utf-8").strip() == "끝났다"
    assert not list(usual.run_dir.glob("nodes/*/stream.ndjson"))
    rows = [json.loads(line) for line in (folder / "stream.ndjson").read_text(encoding="utf-8").splitlines()]
    assert [(row["kind"], row.get("text")) for row in rows if row["kind"] not in ("tool", "result")] == [
        ("text", "먼저 "), ("text", "본다. "), ("think", "어디부터"), ("think", "차례대로"), ("text", "찾"), ("text", "는 중이다"), ("text", "고"), ("text", "쳤다")]
    assert all("node" not in row and "iteration" not in row and row["ts"] for row in rows) and not r._streams

    want, got = trace_of(usual), trace_of(r)
    assert plain(got) == plain(want) and got["status"] == "completed" and len(got["turns"][0]["steps"]) > 4
    whole = turn_trace.run_trace(r.run_id, folder=r.run_dir)                       # run 전체를 물으면 호출마다의 파일을 열지 않는다
    assert [turn["node"] for turn in whole["turns"]] == ["w"] and whole["turns"][0]["status"] == want["turns"][0]["status"]


def test_the_words_of_a_running_call_can_be_read_and_are_let_go_afterwards(tmp_path):
    seen = {}

    async def look(on_progress):
        heard = run_record.heard(r, node="w")
        (folder, rows), = heard.items()
        assert run_record.heard(r, folder=folder) == heard and run_record.heard(r, node="x") == run_record.heard(r, folder="x") == {}
        seen["rows"], seen["trace"] = [row.get("text") for row in rows], trace_of(r, live=True, heard=heard)
        seen["card"] = node_card.live_view(r, "w")["heard"] == heard
        on_progress({"kind": "text", "text": " 더 말한다"})
        assert [row.get("text") for row in rows] == seen["rows"] and run_record.heard(r, node="w")[folder][-1]["text"] == " 더 말한다"      # 건넨 목록은 그때의 것이다
    r = make_runner(team([node("w", _apart=True)], [], "w"), tmp_path, factory=talker(then=look))
    assert asyncio.run(asyncio.wait_for(r.run(), 60))["status"] == "completed"
    assert seen["card"] and "쳤다" in seen["rows"] and seen["trace"]["live"] is True
    said = json.dumps(seen["trace"], ensure_ascii=False)
    assert "먼저 본다." in said and "Explore" in said and run_record.heard(r, node="w") == {}


@pytest.mark.parametrize("how", ["fails", "breaks", "stopped"])
def test_a_call_that_ended_badly_keeps_what_it_said(tmp_path, how):
    async def then(on_progress):
        if how == "fails":
            return AdapterResult(text="", duration=0.0, ok=False, error="mock forced failure", raw="")
        if how == "breaks":
            raise RuntimeError("broken")
        r.request_stop()
        await asyncio.sleep(30)
    r = make_runner(team([node("w", _apart=True)], [], "w"), tmp_path, factory=talker(then=then))
    assert asyncio.run(asyncio.wait_for(r.run(), 60))["status"] != "completed"
    left = list(r.run_dir.glob("nodes/*/stream.ndjson"))
    assert len(left) == 1 and "는 중이다" in left[0].read_text(encoding="utf-8") and not r._streams
    assert "찾는 중이다" in json.dumps(trace_of(r), ensure_ascii=False)


def test_a_call_that_only_answered_leaves_no_file_of_words(tmp_path):
    r, _ = one(tmp_path, talker([say("끝"), say("났"), say("다")]))
    assert not list(r.run_dir.glob("nodes/*/stream.ndjson"))
    folder = next(e for e in events_of(r) if e["event"] == "node_start")["stream"]
    assert run_record.stream(r.run_dir, folder) == [{"kind": "text", "text": "끝났다"}]
    assert [(step["kind"], step["chars"]) for step in trace_of(r)["turns"][0]["steps"]] == [("answer", 3)]


def test_an_agents_own_file_of_that_name_does_not_replace_the_words(tmp_path):
    class Writer(talker()):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            (workspace_dir / "stream.ndjson").write_text("the agent's own", encoding="utf-8")
            return await super().call(prompt, node_spec, workspace_dir, **kw)
    Writer.__name__ = "MockAdapter"
    r = make_runner(team([node("w", _apart=True)], [], "w"), tmp_path, factory=Writer)
    r.many = True                                                          # 말을 따로 두는 run 은 늘 블록이 많다
    assert asyncio.run(asyncio.wait_for(r.run(), 60))["status"] == "completed"
    folder = r.run_dir / "nodes" / next(e for e in events_of(r) if e["event"] == "node_start")["stream"]
    assert "는 중이다" in (folder / "stream.ndjson").read_text(encoding="utf-8")
    assert (folder / "agent-stream.ndjson").read_text(encoding="utf-8") == "the agent's own"
