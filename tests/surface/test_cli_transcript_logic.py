"""Chat 의 CLI 꼴 기록(D533) — `frontend/src/lib/cliTranscript.js` 를 node 로 불러 사건 → 기록 → 줄을 표로 잰다.

로스터 에이전트의 단일 노드 턴은 그 에이전트 CLI 가 터미널에 그리는 꼴로 그린다(설계 chat-cli-parity §2 · §7). 꼴은 표(`STYLES`)이고 화면
(`components/chat/CliTranscript.jsx`)은 줄을 그리기만 하므로, 여기서 꼴마다 같은 한 턴(글 → 읽기 → 셸+결과 → 고치기 → 최종 글)이 사람 눈에
어떻게 읽히는지를 글로 잠근다(`screen` 이 줄을 터미널처럼 편다).

자리는 Chat 턴의 접힌 작업 덩이를 펼친 칸이다(D639) — 도는 동안은 흐르는 글을 빼고(답 칸이 그린다), 끝난 뒤에는 최종 답만 뺀다. 생각은 전문이고 빈 표지는 줄이 없다.

1. 접기 — 조각 잇기 · call_id 로 결과 잇기 · 같은 호출 겹침 접기 · id 없는 결과 · 옛 사건(새 칸 없음) · node_progress 중복 · MCP 이름.
2. 꼴마다의 줄 — 도는 동안과 끝난 뒤, 흐르는 글 · 최종 답 빼기.
3. 끝난 Claude 턴은 다시 접지 않는다 · Codex 의 Explored 묶음 · Grok 의 읽기 묶음과 생각 시간 · Antigravity 의 Explored 목록.
4. 결과 줄(넘친 줄 · 빈 출력 · 실패) · 도는 중 판정 · 옛 진행 줄 · 끝 줄이 없다 · 꼴 고르기 · 셸 감싸개 · 펼친 칸의 묶음(노드 하나 · 여럿).
5. liveState 의 결과 한 줄 — 타일 꼬리와 패널 줄이 날 출력이 아니다.

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import time

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
T = "cliTranscript.js"
LIVE = "liveState.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [libDir, callsPath] = process.argv.slice(2)
const mods = {}
const load = async (name) => (mods[name] ??= await import(pathToFileURL(`${libDir}/${name}`).href))
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const out = []
// 인자 "$<n>" 은 앞 호출 n 번의 결과다 — transcriptOf 의 기록을 cliRows 에 그대로 넘긴다
const ref = (v) => (typeof v === 'string' && /^\$\d+$/.test(v) ? out[Number(v.slice(1))] : v)
for (const [name, fn, args] of calls) out.push((await load(name))[fn](...args.map(ref)) ?? null)
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, ascii=False):
    """lib 모듈의 함수를 차례로 부른 결과 — calls 는 (모듈, 함수, [인자…]). 인자 "$n" 은 n 번째 호출의 결과.
    ascii — 인자를 ASCII 이스케이프로 적는다(짝 없는 대리 문자를 UTF-8 파일로 넘길 수 없다)."""
    node = _node()
    runner = tmp_path / "cli-transcript.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=ascii), encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB.as_posix(), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def rows_of(tmp_path, events, style, **opts):
    """사건 → 그 꼴의 줄."""
    return _js(tmp_path, (T, "transcriptOf", [events]), (T, "cliRows", ["$0", style, opts]))[1]


def screen(rows, pad=""):
    """줄 → 터미널처럼 읽히는 글. 펼쳐야 보이는 줄은 `[+n]`, 접은 요약은 `▸` 와 들여 쓴 안쪽 줄이다."""
    out = []
    for r in rows:
        if r["kind"] == "text":
            out.append(pad + (f"{r['glyph'] or ' '} " if r["gutter"] else "") + r["text"])
        elif r["kind"] == "think":
            out.append(pad + " ".join(x for x in (r["glyph"], r["label"], "[+]" if r["expand"] else r["text"]) if x))
        elif r["kind"] == "status":
            out.append(pad + " ".join(x for x in (r["glyph"], r["text"]) if x))
        elif r["kind"] == "summary":
            out.append(f"{pad}{r['glyph'] or ' '} {r['title']} ▸")
            out.extend(screen(r["rows"], pad + "    "))
        else:
            more = f" [+{len(r['expand'])}]" if r["expand"] else ""
            out.append(f"{pad}{r['glyph']} {r['title']}{r['args']}{more}")
            out.extend(f"{pad}  {line['lead'] or ' '} {line['text']}" for line in r["lines"])
    return out


# ── 사건 모양(러너가 내는 그대로 — 설계 §3) ─────────────────────────────────────
def at(seconds):
    return f"2026-10-30T00:00:{seconds:06.3f}Z"


def line_of_act(act):
    """activityOf 의 줄 셋(running · line · head) — 고른 실행(node · iteration)은 따로 잰다."""
    return {k: act[k] for k in ("running", "line", "head")} if act else act


def out(kind, s=None, **extra):
    ev = {"event": "node_output", "node": "agent", "iteration": 1, "kind": kind, **extra}
    if s is not None:
        ev["ts"] = at(s)
    return ev


START = {"event": "node_start", "node": "agent", "ts": at(0)}
FINAL = "Done. The check printed nabla-check."
# 한 턴 — 글 → 읽기 → 셸+결과 → 고치기 → 최종 글
TURN = [
    START,
    out("say", 1, text="I'll read the notes first.\n\n"),
    out("tool", 2, tool="Read", target="notes.txt", call_id="c1"),
    out("result", 3, call_id="c1", ok=True, text="alpha\nbeta\ngamma", lines=3),
    out("tool", 4, tool="Bash", target="echo nabla-check", desc="Print the check word", call_id="c2"),
    out("result", 5, call_id="c2", ok=True, text="nabla-check", lines=1, exit_code=0),
    out("write", 6, tool="Edit", target="src/app.js", call_id="c3", added=3, removed=1),
    out("result", 7, call_id="c3", ok=True, text="The file src/app.js has been updated.", lines=1),
    out("say", 8, text=FINAL + "\n\n"),
]


# ── 1. 접기 ─────────────────────────────────────────────────────────────────
def test_keyed_reasoning_deltas_and_final_snapshot_are_one_lossless_block(tmp_path):
    events = [START,
        out('think', 1, block_id='reason', text_mode='append', text='Checking '),
        out('think', 2, block_id='reason', text_mode='append', text='the parser.\n\nKeep the full detail.'),
        out('think', 3, block_id='reason', text_mode='replace', block_done=True,
            text='Checking the parser.\n\nKeep the full detail.'),
        out('think', 4, block_id='reason', text_mode='append', text='late duplicate')]
    [entries, activity] = _js(tmp_path, (T, 'transcriptOf', [events]), (T, 'activityOf', [events, 'codex']))
    assert len(entries) == 1 and entries[0]['text'] == 'Checking the parser.\n\nKeep the full detail.'
    assert 'Checking the parser.' in activity['line'] and 'full detail' not in activity['line']


def test_keyed_answer_snapshots_replace_without_repeating_the_live_answer(tmp_path):
    events = [out('say', 1, block_id='message', text_mode='replace', text='Hel'),
              out('say', 2, block_id='message', text_mode='replace', text='Hello'),
              out('say', 3, block_id='message', text_mode='replace', text='Hello', block_done=True),
              out('say', 4, block_id='message', text_mode='replace', text='Other node', node='other')]
    [text] = _js(tmp_path, (T, 'streamedTextOf', [events]))
    assert text == 'HelloOther node'


def test_tool_output_updates_preview_without_completing_the_call(tmp_path):
    base = [START, out('tool', 1, call_id='command', tool='shell', target='gh pr list'),
            out('tool_output', 2, call_id='command', text_mode='replace', text='first line', lines=1),
            out('tool_output', 3, call_id='command', text_mode='replace', text='first line\nsecond line', lines=2)]
    [entries, activity] = _js(tmp_path, (T, 'transcriptOf', [base]), (T, 'activityOf', [base, 'codex']))
    assert len(entries) == 1 and entries[0]['result'] is None
    assert entries[0]['preview']['text'] == 'first line\nsecond line' and activity['running'] is True
    final = base + [out('result', 4, call_id='command', ok=False, exit_code=1, text='check failed')]
    [entries, activity, rows] = _js(tmp_path, (T, 'transcriptOf', [final]), (T, 'activityOf', [final, 'codex']),
                                   (T, 'cliRows', ['$0', 'codex', {'live': True}]))
    assert entries[0]['result']['text'] == 'check failed' and activity['outcome'] == 'failed'
    assert activity['running'] is False and rows[0]['tone'] == 'err'


def test_pending_tool_is_not_claimed_running_and_unknown_result_is_not_success(tmp_path):
    events = [START, out('tool', 1, call_id='q', tool='shell', target='gh status', tool_status='pending')]
    [activity, rows] = _js(tmp_path, (T, 'activityOf', [events, 'codex']),
                         (T, 'transcriptOf', [events]), (T, 'cliRows', ['$1', 'codex', {'live': True}]))[::2]
    assert activity['pending'] is True and activity['running'] is False
    assert rows[0]['title'] == 'Queued command' and rows[0]['tone'] == 'none'
    unknown = events + [out('result', 2, call_id='q', text='Provider supplied no outcome')]
    assert rows_of(tmp_path, unknown, 'codex', live=True)[0]['tone'] == 'none'


def test_chunks_join_results_pair_by_call_id_and_repeats_fold_into_one_call(tmp_path):
    events = [
        START,
        out("say", text="A long answer "), out("say", text="arrives in "), out("text", text="chunks.\n\n"),
        out("tool", tool="Bash", target="", call_id="x1"),
        out("tool", tool="Bash", target="npm test", desc="Run the tests", call_id="x1"),     # 같은 호출이 다시 온다 — 한 줄
        out("tool", tool="Bash", target="", call_id="x1"),                                   # 빈 칸은 앞의 값을 지우지 않는다
        out("write", tool="patch", target="a.py, b.py", call_id="x2"),
        out("write", tool="patch", target="a.py, b.py", call_id="x2", added=4, removed=2),   # Codex 의 파일 바꿈 — 뒤의 칸이 이긴다
        out("result", call_id="x1", ok=False, text="1 failed", lines=40, exit_code=1),
        out("result", ok=True, text=""),                                                      # id 없는 결과는 결과 없는 가장 최근 호출의 것
        out("pty", text="\x1b[2Jscreen"), out("mystery", text="ignored"),
        out("status", text="  Conversation   compacted "),
    ]
    (entries,) = _js(tmp_path, (T, "transcriptOf", [events]))
    assert [e["kind"] for e in entries] == ["text", "tool", "tool", "status"]
    assert entries[0]["text"] == "A long answer arrives in chunks.\n\n"
    bash, patch = entries[1], entries[2]
    assert (bash["category"], bash["target"], bash["desc"], bash["call"]) == ("shell", "npm test", "Run the tests", "x1")
    assert bash["result"] == {"ok": False, "text": "1 failed", "lines": 40, "exitCode": 1}
    assert (patch["category"], patch["added"], patch["removed"], patch["write"]) == ("edit", 4, 2, True)
    assert patch["result"] == {"ok": True, "text": "", "lines": None, "exitCode": None}
    assert entries[3] == {"kind": "status", "text": "Conversation compacted"}


def test_old_events_without_the_new_fields_still_fold_and_draw(tmp_path):
    old = [START, out("think", text="hmm"), out("tool", tool="Read", target="a.md"), out("write", tool="Edit", target="a.md"),
           out("tool", tool="Bash", target="ls"), out("say", text="All set.")]
    entries, live, done = _js(tmp_path, (T, "transcriptOf", [old]), (T, "cliRows", ["$0", "claude", {"live": True}]),
                              (T, "cliRows", ["$0", "claude", {"finalText": "All set."}]))
    assert [(e["kind"], e.get("category"), e.get("result")) for e in entries] == [
        ("think", None, None), ("tool", "read", None), ("tool", "edit", None), ("tool", "shell", None), ("text", None, None)]
    # 결과를 내지 않는 어댑터 — 지나간 호출은 도는 중이 아니고, 마지막 호출도 글이 뒤에 오면 끝났다. 흐르는 글은 답 칸의 것이라 펼친 칸에 없다(D639)
    assert screen(live) == ["✻ hmm", "● Read(a.md)", "● Update(a.md)", "● Bash(ls)"]      # 일반적인 `Thinking…` 머리는 없다(D639)
    assert [r.get("tone") for r in live] == [None, "none", "none", "none"]
    assert screen(done) == ["✻ hmm", "● Read(a.md)", "● Update(a.md)", "● Bash(ls)"]
    assert [r.get("tone") for r in done] == [None, "none", "none", "none"]


def test_progress_events_count_only_when_the_node_has_no_v2_output(tmp_path):
    progress = {"event": "node_progress", "node": "agent", "kind": "tool", "tool": "Read", "target": "old.md"}
    both = [START, progress, out("tool", tool="Read", target="new.md")]
    only_old = [START, progress]
    a, b = _js(tmp_path, (T, "transcriptOf", [both]), (T, "transcriptOf", [only_old]))
    assert [e["target"] for e in a] == ["new.md"]
    assert [e["target"] for e in b] == ["old.md"]


def test_a_result_without_an_id_goes_to_the_latest_call_still_open(tmp_path):
    events = [START, out("tool", tool="Read", target="a"), out("tool", tool="Read", target="b"), out("tool", tool="Bash", target="ls"),
              out("result", text="listing"), out("result", text="b body")]
    (entries,) = _js(tmp_path, (T, "transcriptOf", [events]))
    assert [(e["target"], (e["result"] or {}).get("text")) for e in entries] == [("a", None), ("b", "b body"), ("ls", "listing")]


def test_an_orphan_result_becomes_its_own_call_and_exit_codes_decide_success(tmp_path):
    events = [START, out("result", call_id="todo-1", tool="todo_list", text="[x] read\n[ ] run"),
              out("tool", tool="Bash", target="false", call_id="z"), out("result", call_id="z", exit_code=2, text="")]
    (entries,) = _js(tmp_path, (T, "transcriptOf", [events]))
    assert [(e["category"], e["tool"]) for e in entries] == [("todo", "todo_list"), ("shell", "Bash")]
    assert entries[0]["result"]["text"] == "[x] read\n[ ] run"
    assert entries[1]["result"]["ok"] is False                       # ok 가 없어도 종료 코드가 말한다


def test_mcp_names_are_recognised_in_both_vendor_forms(tmp_path):
    events = [START, out("tool", tool="mcp__github__search_code", target="repo:x"), out("tool", tool="docs.lookup")]
    entries, claude, codex = _js(tmp_path, (T, "transcriptOf", [events]), (T, "cliRows", ["$0", "claude", {}]), (T, "cliRows", ["$0", "codex", {}]))
    assert [(e["category"], e["mcp"]) for e in entries] == [
        ("mcp", {"server": "github", "tool": "search_code"}), ("mcp", {"server": "docs", "tool": "lookup"})]
    assert screen(claude) == ["● github - search_code (MCP)(repo:x)", "● docs - lookup (MCP)"]
    assert screen(codex) == ["• Called github.search_code(repo:x)", "• Called docs.lookup"]


# ── 2. 꼴마다의 줄 ──────────────────────────────────────────────────────────
# 한 턴의 화면 전부(앞의 말 · 도구 · 최종 답). 펼친 칸은 도는 동안 흐르는 글(앞의 말 · 최종 답)을 빼고 — 답 칸이 그린다 —, 끝난 뒤에는 최종 답만 뺀다(D639)
EXPECTED = {
    "claude": ([
        "● I'll read the notes first.",
        "● Read(notes.txt)",
        "  ⎿ Read 3 lines",
        "● Bash(echo nabla-check)",
        "  ⎿ nabla-check",
        "● Update(src/app.js)",
        "  ⎿ Updated src/app.js with 3 additions and 1 removal",
        "● Done. The check printed nabla-check.",
    ], None),
    "codex": ([
        "• I'll read the notes first.",
        "• Explored",
        "  └ Read notes.txt",
        "• Ran echo nabla-check",
        "  └ nabla-check",
        "• Edited src/app.js (+3 -1)",
        "• Done. The check printed nabla-check.",
    ], None),
    "grok": ([
        "I'll read the notes first.",
        "♦ Read 1 file [+1]",
        "♦ Run Print the check word [+1]",
        "♦ Edit src/app.js [+1]",
        "Done. The check printed nabla-check.",
    ], None),
    "antigravity": ([
        "  I'll read the notes first.",
        "● Explored 1 file (notes.txt) [+1]",
        "● Ran (echo nabla-check) [+1]",
        "● Edited (src/app.js) [+1]",
        "  Done. The check printed nabla-check.",
    ], None),
    "generic": ([
        "I'll read the notes first.",
        "· Reading files notes.txt",
        "  ↳ alpha",
        "· Running a command echo nabla-check",
        "  ↳ nabla-check",
        "· Editing app.js",
        "  ↳ The file src/app.js has been updated.",
        "Done. The check printed nabla-check.",
    ], None),
}


@pytest.mark.parametrize("style", list(EXPECTED))
def test_each_style_draws_the_same_turn_the_way_its_cli_does(tmp_path, style):
    live_rows, done_rows = _js(tmp_path, (T, "transcriptOf", [TURN]), (T, "cliRows", ["$0", style, {"live": True}]),
                               (T, "cliRows", ["$0", style, {"finalText": FINAL}]))[1:]
    full, _ = EXPECTED[style]
    # 도는 동안 — 앞의 말과 흐르는 답 글은 답 칸이 그린다. 칸에는 도구 줄만
    assert screen(live_rows) == full[1:-1]
    assert all(r["kind"] != "text" for r in live_rows)
    # 끝나면 최종 답(마지막 도구 뒤의 글)만 빠진다 — 답 칸이 전문을 그린다. 앞의 말은 일로 남고, 이미 펼친 칸이라 다시 접지 않는다
    assert screen(done_rows) == full[:-1]
    assert all(r["tone"] == "ok" for r in done_rows if r["kind"] == "call")
    # 공용 꼴은 중립의 짧은 목록이다 — 도구 줄의 제목을 굵게 쓰지 않는다
    assert all(bool(r.get("plain")) == (style == "generic") for r in live_rows if r["kind"] == "call")


def test_the_final_text_stays_when_the_answer_is_empty_and_a_pure_text_turn_leaves_nothing(tmp_path):
    entries, kept, nothing, think_only = _js(
        tmp_path, (T, "transcriptOf", [TURN]), (T, "cliRows", ["$0", "codex", {"finalText": ""}]),
        (T, "cliRows", [[{"kind": "text", "text": "Just words."}], "codex", {"finalText": "Just words."}]),
        (T, "cliRows", [[{"kind": "think", "text": "plan", "seconds": 0.4}, {"kind": "text", "text": "Answer."}], "claude", {"finalText": "Answer."}]))
    assert screen(kept)[-1] == "• Done. The check printed nabla-check."     # 멈춘 턴 — 답이 비면 흘러온 글을 잃지 않는다
    assert nothing == []
    assert screen(think_only) == ["✻ plan"]                        # 도구가 없어도 생각은 일로 남는다


# ── 3. 꼴마다의 묶음 ────────────────────────────────────────────────────────
def test_claude_done_rows_stay_unfolded_and_keep_notices_in_place(tmp_path):
    """옛 판은 끝난 Claude 턴의 도구를 한 줄 요약으로 접었다 — 펼친 칸은 이미 펼친 것이라 다시 접지 않는다(D639)."""
    events = [START,
              out("tool", tool="Grep", target="TODO", call_id="1"), out("result", call_id="1", ok=True, text="Found 2 files"),
              out("tool", tool="Read", target="a.py", call_id="2"), out("tool", tool="Read", target="a.py", call_id="3"),
              out("tool", tool="Read", target="b.py", call_id="4"),
              out("tool", tool="WebFetch", target="https://example.invalid", call_id="5"),
              out("tool", tool="TodoWrite", call_id="6"), out("tool", tool="Task", target="x", desc="Find callers", call_id="7"),
              out("tool", tool="Bash", target="touch /locked/file", call_id="8"),
              out("result", call_id="8", ok=False, text="touch: cannot touch '/locked/file': Permission denied\nmore"),
              out("status", text="Conversation compacted")]
    rows = rows_of(tmp_path, events, "claude", finalText="ok")
    assert all(r["kind"] != "summary" for r in rows)
    lines = screen(rows)
    assert lines[:2] == ["● Search(pattern: \"TODO\")", "  ⎿ Found 2 files"]
    assert "● Fetch(https://example.invalid)" in lines and "● Update Todos" in lines and "● Task(Find callers)" in lines
    assert lines[-3:] == ["● Bash(touch /locked/file)", "  ⎿ Error: touch: cannot touch '/locked/file': Permission denied", "✻ Conversation compacted"]
    assert rows[-2]["tone"] == "err"                                           # 실패한 호출은 제 줄이 빨강이다


def test_codex_groups_consecutive_exploration_and_says_exploring_only_while_it_is_the_last_step(tmp_path):
    explore = [START, out("tool", tool="Read", target="notes.txt", call_id="r1"), out("tool", tool="grep", target="TODO", call_id="r2"),
               out("tool", tool="list_files", target="src", call_id="r3")]
    live = rows_of(tmp_path, explore, "codex", live=True)
    assert screen(live) == ["• Exploring", "  └ Read notes.txt", "    Search TODO", "    List src"]
    assert live[0]["tone"] == "run"
    after = explore + [out("result", call_id="r1", ok=True), out("result", call_id="r2", ok=True), out("result", call_id="r3", ok=True),
                       out("tool", tool="shell", target="bash -lc 'pytest -q'", call_id="s1")]
    rows = rows_of(tmp_path, after, "codex", live=True)
    assert screen(rows) == ["• Explored", "  └ Read notes.txt", "    Search TODO", "    List src", "• Running pytest -q"]
    assert [r["tone"] for r in rows] == ["ok", "run"]
    finished = rows_of(tmp_path, after[:-1], 'codex', live=True)
    assert finished[0]['title'] == 'Explored' and finished[0]['tone'] == 'ok'
    queued = rows_of(tmp_path, [START, out('tool', tool='Read', target='notes.txt', call_id='r1', tool_status='pending')], 'codex', live=True)
    assert queued[0]['title'] == 'Queued tool calls' and queued[0]['tone'] == 'none'


def test_codex_shell_output_shows_four_lines_then_counts_the_rest(tmp_path):
    output = "\n".join(f"line {n}" for n in range(1, 13))
    events = [START, out("tool", tool="shell", target="powershell.exe -NoProfile -Command \"Get-ChildItem\"", call_id="s"),
              out("result", call_id="s", ok=True, text=output, lines=30, exit_code=0),
              out("tool", tool="shell", target="cmd /c echo", call_id="e"), out("result", call_id="e", ok=True, text="", lines=0)]
    assert screen(rows_of(tmp_path, events, "codex", finalText="x")) == [
        "• Ran Get-ChildItem", "  └ line 1", "    line 2", "    line 3", "    line 4", "    … +26 lines",
        "• Ran echo", "  └ (no output)"]


def test_grok_folds_reads_and_times_the_thought(tmp_path):
    events = [START, out("think", 0.7, text="Check the notes"),
              out("tool", 1.0, tool="read_file", target="notes.txt", call_id="a"), out("tool", 1.1, tool="read_file", target="todo.md", call_id="b"),
              out("result", 1.2, call_id="a", ok=True, text="x"), out("think", 2.0, text="now run it")]
    live = rows_of(tmp_path, events, "grok", live=True)
    # 도는 동안의 마지막 생각도 펼친 칸에 선다(D639 이 옛 판의 숨김을 풀었다 — 그 자리를 말하던 진행 줄은 접힌 줄이 맡는다)
    # A later thought does not complete the second read: its native result is still missing.
    assert screen(live) == ["♦ Thought for 0.7s [+]", "♦ Reading 2 files [+2]", "♦ Thought for 0.8s [+]"]
    assert live[-1]["text"] == "now run it"
    assert live[0]["expand"] is True and live[0]["text"] == "Check the notes"
    reading = rows_of(tmp_path, events[:4], "grok", live=True)
    assert screen(reading)[-1] == "♦ Reading 2 files [+2]"
    done = rows_of(tmp_path, events + [out("say", 3.0, text="Ran.")], "grok", finalText="Ran.")
    assert screen(done) == ["♦ Thought for 0.7s [+]", "♦ Read 2 files [+2]", "♦ Thought for 0.8s [+]"]
    assert [line["text"] for line in done[1]["expand"]] == ["notes.txt", "todo.md"]
    untimed = rows_of(tmp_path, [{"event": "node_start", "node": "agent"}, out("think", text="no clock"), out("say", text="a")], "grok", finalText="a")
    assert screen(untimed) == ["♦ Thought [+]"]


def test_a_whole_thought_is_drawn_in_full_and_an_empty_marker_draws_nothing(tmp_path):
    """어댑터는 생각 블록 전부를 싣는다(D588) — 펼친 칸은 그 전문을 줄바꿈 그대로 그린다(D639 이 옛 200자 한 줄 발췌를 걷었다)."""
    long = "Read the failing test first.\n\n" + "Then trace the import chain " * 40
    events = [START, out("think", 0.5, text=long), out("say", 1.0, text="Fixed.")]
    (row,) = rows_of(tmp_path, events, "claude", live=True)
    assert row["kind"] == "think" and row["text"] == long.strip()
    assert "\n\n" in row["text"] and len(row["text"]) > 1000
    # 잇달아 온 생각 블록은 빈 줄로 잇는다 — 블록 하나가 사건 하나다
    (joined,) = rows_of(tmp_path, [START, out("think", 0.5, text="First block."), out("think", 0.6, text="Second block.")], "codex", live=True)
    assert joined["text"] == "First block.\n\nSecond block."
    # 글 없는 생각(벤더가 비워 보낸 표지)은 줄이 아니다 — 도는 동안에도 끝난 뒤에도
    assert rows_of(tmp_path, [START, out("think", 0.5, text=""), out("say", 1.0, text="ok")], "claude", live=True) == []
    assert rows_of(tmp_path, [START, out("think", 0.5, text="  "), out("say", 1.0, text="ok")], "grok", finalText="ok") == []


def test_grok_names_a_shell_call_by_its_description_and_hides_results_until_opened(tmp_path):
    events = [START, out("tool", tool="run_command", target="echo hi", desc="Say hi", call_id="1"),
              out("result", call_id="1", ok=True, text="hi", lines=1), out("tool", tool="web_search", target="nabla docs", call_id="2")]
    rows = rows_of(tmp_path, events, "grok", live=True)
    assert screen(rows) == ["♦ Run Say hi [+1]", "♦ Web search nabla docs"]
    assert rows[0]["lines"] == [] and [line["text"] for line in rows[0]["expand"]] == ["hi"]


def test_antigravity_lists_the_explored_files_by_name(tmp_path):
    reads = [START] + [out("tool", tool="view_file", target=f"C:\\repo\\src\\f{n}.js", call_id=f"v{n}") for n in range(1, 6)]
    rows = rows_of(tmp_path, reads, "antigravity", finalText="x")
    assert screen(rows) == ["● Explored 5 files (f1.js, f2.js, f3.js, …) [+5]"]
    one = rows_of(tmp_path, [START, out("tool", tool="view_file", target="notes.txt")], "antigravity", finalText="x")
    assert screen(one) == ["● Explored 1 file (notes.txt) [+1]"]


def test_a_failed_call_inside_a_group_keeps_its_reason(tmp_path):
    # Codex 3차 리뷰 — 묶음은 호출마다 대상만 남겨, 실패한 읽기의 까닭(결과 글)을 펼쳐도 볼 수 없었다
    events = [START, out("tool", tool="read_file", target="notes.txt", call_id="a"), out("result", call_id="a", ok=True, text="x"),
              out("tool", tool="read_file", target="missing.txt", call_id="b"),
              out("result", call_id="b", ok=False, text="File not found: missing.txt", lines=1)]
    grok = rows_of(tmp_path, events, "grok", finalText="x")
    assert screen(grok) == ["♦ Read 2 files [+3]"] and grok[0]["tone"] == "err"
    assert [(line["text"], line["tone"]) for line in grok[0]["expand"]] == [
        ("notes.txt", "dim"), ("missing.txt", "err"), ("File not found: missing.txt", "err")]
    one = rows_of(tmp_path, [START, *events[3:]], "antigravity", finalText="x")
    assert screen(one) == ["● Explored 1 file (missing.txt) [+2]"]
    assert [line["text"] for line in one[0]["expand"]] == ["missing.txt", "File not found: missing.txt"]
    assert screen(rows_of(tmp_path, events, "codex", finalText="x")) == [
        "• Explored", "  └ Read notes.txt", "    Read missing.txt", "    File not found: missing.txt"]


# ── 4. 결과 줄 · 도는 중 · 진행 줄 · 끝 줄 ─────────────────────────────────────
def test_claude_result_lines_follow_the_cli_wording(tmp_path):
    events = [START,
              out("tool", tool="Write", target="new.txt", call_id="w", added=1), out("result", call_id="w", ok=True),
              out("write", tool="MultiEdit", target="x.js", call_id="m", added=1, removed=0), out("result", call_id="m", ok=True),
              out("tool", tool="Bash", target="true", call_id="t"), out("result", call_id="t", ok=True, text="", lines=0),
              out("tool", tool="Bash", target="exit 3", call_id="f"), out("result", call_id="f", exit_code=3),
              out("tool", tool="Read", target="big.md", call_id="r")]
    rows = rows_of(tmp_path, events, "claude", live=True)
    assert screen(rows) == [
        "● Write(new.txt)", "  ⎿ Wrote 1 line to new.txt",
        "● Update(x.js)", "  ⎿ Updated x.js with 1 addition",
        "● Bash(true)", "  ⎿ (No content)",
        "● Bash(exit 3)", "  ⎿ Failed",
        "● Read(big.md)", "  ⎿ Running…"]
    assert [r["tone"] for r in rows] == ["ok", "ok", "ok", "err", "run"]
    assert rows[3]["lines"][0]["tone"] == "err"


def test_a_call_runs_only_while_live_and_only_if_its_adapter_reports_results(tmp_path):
    events = [START, out("tool", tool="Read", target="a", call_id="1"), out("tool", tool="Read", target="b", call_id="2"),
              out("tool", tool="Bash", target="ls")]
    live, done = _js(tmp_path, (T, "transcriptOf", [events]), (T, "cliRows", ["$0", "claude", {"live": True}]),
                     (T, "cliRows", ["$0", "claude", {"finalText": "x"}]))[1:]
    assert [r["tone"] for r in live] == ["run", "run", "run"]                 # 병렬 호출 둘(id 있음) + 마지막 호출
    assert [r["tone"] for r in done] == ["none", "none", "none"]              # 끝난 턴에 도는 줄은 없다
    assert "Running…" not in " ".join(screen(done))


def test_the_old_live_line_and_footer_are_gone_from_the_module():
    """도는 동안의 CLI 진행 줄 · 끝난 턴의 끝 줄 · Claude 의 한 줄 요약은 접힌 작업 줄(chatStatus 의 workLine)이 맡는다(D639) — 두 벌이 갈라지지 않게 옛 것은 없다."""
    source = (LIB / T).read_text(encoding="utf-8")
    for gone in ("export function liveStatusOf", "export function footerOf", "THINK_EXCERPT", "hideLive", "summaryText"):
        assert gone not in source, gone


def test_the_answer_sits_where_each_cli_puts_it(tmp_path):
    styles = ("claude", "codex", "grok", "antigravity", "generic")
    got = _js(tmp_path, *[(T, "answerOf", [s]) for s in styles])
    # 최종 답 — 그 CLI 의 글 블록 꼴(`● 답` · `• 답` · 머리표 없이 · 두 칸 들여 · 그대로)
    assert got == [{"glyph": "●", "gutter": True}, {"glyph": "•", "gutter": True}, {"glyph": "", "gutter": False},
                   {"glyph": "", "gutter": True}, {"glyph": "", "gutter": False}]


# ── 4''. 펼친 칸의 묶음(D639) ───────────────────────────────────────────────
def node_out(node, kind, s=None, **extra):
    return {**out(kind, s, **extra), "node": node}


def test_a_single_node_turn_is_one_group_without_a_head_and_an_empty_turn_has_none(tmp_path):
    single, live, empty, text_only = _js(
        tmp_path, (T, "workGroups", [TURN, {"style": "claude", "finalText": FINAL}]), (T, "workGroups", [TURN, {"style": "codex", "live": True}]),
        (T, "workGroups", [[START], {"style": "claude"}]),
        (T, "workGroups", [[START, out("say", 1, text="Only words."), out("think", 2, text="")], {"style": "claude", "finalText": "Only words.", "live": False}]))
    assert [g["key"] for g in single] == ["turn"] and single[0]["styleKey"] == "claude" and single[0]["live"] is False
    assert screen(single[0]["rows"])[0] == "● I'll read the notes first."
    assert live[0]["live"] is True and all(r["kind"] != "text" for r in live[0]["rows"])
    assert empty == [] and text_only == []                                    # 펼칠 것이 없으면 접힌 줄에 화살표가 없다
    # 모르는 꼴 이름은 공용 꼴이다
    (odd,) = _js(tmp_path, (T, "workGroups", [TURN, {"style": "toString", "finalText": FINAL}]))
    assert odd[0]["styleKey"] == "generic"
    # 답 앞뒤의 빈 생각 표지 — 최종 답만 빠지고 앞의 말은 남는다(답 뒤의 표지가 경계를 막지 않는다)
    edge = [START, out("say", 1, text="Looking."), out("think", 2, text=""), out("say", 3, text="Done."), out("think", 4, text="")]
    (kept,) = _js(tmp_path, (T, "workGroups", [edge, {"style": "codex", "finalText": "Done."}]))
    assert screen(kept[0]["rows"]) == ["• Looking."]


def test_several_nodes_group_in_first_output_order_with_their_own_style_and_live_state(tmp_path):
    events = [START, {"event": "node_start", "node": "plan"}, {"event": "node_start", "node": "code#2"},
              node_out("code#2", "tool", 1, tool="shell", target="pytest -q", call_id="k1"),
              node_out("plan", "think", 1.2, text="Split it."),
              node_out("code#2", "result", 1.4, call_id="k1", ok=True, text="3 passed", lines=1, exit_code=0),
              node_out("code#2", "say", 1.5, text="All green."),
              {"event": "node_end", "node": "code#2", "status": "ok", "output_preview": "All green."},
              node_out("plan", "tool", 2.0, tool="Read", target="plan.md", call_id="k2"),
              node_out("quiet", "say", 2.1, text="Nothing to show.")]
    (groups,) = _js(tmp_path, (T, "workGroups", [events, {"live": True, "style": "generic", "styles": {"code": "codex", "plan": "claude"},
                                                          "finals": {"code#2#1": "All green."}}]))
    # 처음 출력이 온 차례 — code#2 가 먼저, plan 이 뒤. 줄이 없는 노드(quiet)는 묶음이 없다
    assert [(g["node"], g["styleKey"], g["live"]) for g in groups] == [("code#2", "codex", False), ("plan", "claude", True)]
    assert screen(groups[0]["rows"]) == ["• Ran pytest -q", "  └ 3 passed"]           # 끝난 노드의 답 글(Steps 가 그린다)은 뺀다
    assert screen(groups[1]["rows"]) == ["✻ Split it.", "● Read(plan.md)", "  ⎿ Running…"]
    assert groups[1]["rows"][-1]["tone"] == "run"


def test_a_team_turn_whose_only_output_came_from_one_node_keeps_that_nodes_style_and_end(tmp_path):
    # 교차 검토 1차 P2 — 묶음이 하나면 노드마다의 꼴 · 끝남을 무시하고 턴의 꼴 · 턴의 live 로 그렸다
    events = [START, {"event": "node_start", "node": "code"},
              node_out("code", "tool", 1, tool="shell", target="pytest -q", call_id="k1"),
              {"event": "node_end", "node": "code", "status": "ok", "output_preview": "Tests ran."},
              {"event": "node_start", "node": "review"}]
    (groups,) = _js(tmp_path, (T, "workGroups", [events, {"live": True, "style": "generic", "styles": {"code": "codex"}}]))
    assert [(g["node"], g["styleKey"], g["live"]) for g in groups] == [("code", "codex", False)]
    assert screen(groups[0]["rows"]) == ["• Ran pytest -q"]                  # 끝난 노드의 결과 없는 호출은 `Running…` 이 아니다
    # 그 노드의 끝 글은 다른 자리에 보일 때만(finals) 뺀다 — 안 주면 칸에 남는다
    said = [*events[:3], node_out("code", "say", 2, text="Tests ran."), *events[3:]]
    kept, cut = _js(tmp_path, (T, "workGroups", [said, {"live": True, "styles": {"code": "codex"}}]),
                    (T, "workGroups", [said, {"live": True, "styles": {"code": "codex"}, "finals": {"code#1": "Tests ran."}}]))
    assert screen(kept[0]["rows"])[-1] == "• Tests ran." and screen(cut[0]["rows"]) == ["• Ran pytest -q"]


def test_each_line_of_a_grouped_row_carries_its_call_index(tmp_path):
    # 펼친 칸의 줄 상한(TurnWork.jsx)은 묶은 줄 안의 호출 수로 잰다 — 줄마다 그 호출의 차례(`call`)가 있고, 실패 까닭 줄은 그 호출의 차례다
    events = [START, out("tool", tool="read_file", target="a.txt", call_id="a"), out("result", call_id="a", ok=True, text="x"),
              out("tool", tool="read_file", target="b.txt", call_id="b"), out("result", call_id="b", ok=False, text="No such file", lines=1),
              out("tool", tool="read_file", target="c.txt", call_id="c"), out("result", call_id="c", ok=True, text="x")]
    codex = rows_of(tmp_path, events, "codex", finalText="x")
    assert [(line["text"], line["call"]) for line in codex[0]["lines"]] == [("Read a.txt", 0), ("Read b.txt", 1), ("No such file", 1), ("Read c.txt", 2)]
    grok = rows_of(tmp_path, events, "grok", finalText="x")
    assert [line["call"] for line in grok[0]["expand"]] == [0, 1, 1, 2]


def test_the_style_comes_from_the_harness_id(tmp_path):
    agents = [{"harness_id": "claude"}, {"harness_id": "codex"}, {"harness_id": "grok"}, {"harness_id": "antigravity"},
              {"harness_id": "kimi"}, {"harness_id": "claude-agent-teams"}, {"harness_id": None}, {}, None, {"harness_id": "toString"}]
    assert _js(tmp_path, *[(T, "styleKeyOf", [a]) for a in agents]) == [                # Claude Agent Teams 는 아래가 Claude Code 다
        "claude", "codex", "grok", "antigravity", "generic", "claude", "generic", "generic", "generic", "generic"]


SHELLS = [
    ("bash -lc 'echo nabla-check'", "echo nabla-check"),
    ('/bin/bash -lc "ls -la"', "ls -la"),
    ("zsh -c 'make'", "make"),
    ('"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoProfile -Command "echo nabla-check"', "echo nabla-check"),
    ("pwsh -c Get-Date", "Get-Date"),
    ('cmd.exe /d /s /c "dir /b"', "dir /b"),
    ("npm test", "npm test"),
    ("shellcheck run.sh", "shellcheck run.sh"),
    ("bashful --lc x", "bashful --lc x"),
]


def test_shell_wrappers_are_stripped_but_plain_commands_stay(tmp_path):
    events = [START] + [out("tool", tool="shell", target=cmd, call_id=f"s{n}") for n, (cmd, _) in enumerate(SHELLS)]
    rows = rows_of(tmp_path, events, "codex", finalText="x")
    assert [r["args"] for r in rows] == [f" {want}" for _, want in SHELLS]


# ── 4'. 노드 패널 — 회차마다의 기록과 도구 호출의 펼친 칸 ──────────────────────────
def test_node_rounds_keep_each_iteration_apart_and_skip_duplicated_progress(tmp_path):
    """루프의 두 회차는 글이 이어 붙지 않는다. 옛 서버가 복제한 node_progress 는 그 노드의 node_output 이 있으면 버린다."""
    def turn(ev, n):
        return {**ev, "iteration": n}
    events = [START, turn(out("say", 1, text="Round one draft.\n\n"), 1),
              turn(out("tool", 2, tool="Bash", target="pytest -q", call_id="c1"), 1),
              turn(out("result", 3, call_id="c1", ok=False, text="2 failed", lines=1, exit_code=1), 1),
              turn(out("say", 4, text="Round two fixes it.\n\n"), 2),
              {"event": "node_progress", "node": "agent", "iteration": 2, "kind": "text", "text": "duplicate of the v2 output"}]
    rounds, empty = _js(tmp_path, (T, "transcriptRounds", [events]), (T, "transcriptRounds", [None]))
    assert [(r["node"], r["iteration"]) for r in rounds] == [("agent", 1), ("agent", 2)] and empty == []
    assert [e["kind"] for e in rounds[0]["entries"]] == ["text", "tool"]
    assert rounds[0]["entries"][1]["result"]["exitCode"] == 1
    assert [e["text"] for e in rounds[1]["entries"]] == ["Round two fixes it.\n\n"]


def test_inner_nodes_of_one_panel_keep_their_order_by_node_and_round(tmp_path):
    """조직 블록의 안쪽 노드는 회차를 따로 센다 — writer 의 1 · 2회차 뒤에 온 reviewer 의 1회차가 writer 의 1회차 묶음으로 끌려가지 않는다."""
    def inner(node, n, text):
        return {**out("say", text=text), "node": node, "iteration": n}
    events = [inner("blk.writer", 1, "writer one\n\n"), inner("blk.writer", 2, "writer two\n\n"), inner("blk.reviewer", 1, "reviewer one\n\n")]
    [rounds] = _js(tmp_path, (T, "transcriptRounds", [events]))
    assert [(r["node"], r["iteration"], r["entries"][0]["text"]) for r in rounds] == [
        ("blk.writer", 1, "writer one\n\n"), ("blk.writer", 2, "writer two\n\n"), ("blk.reviewer", 1, "reviewer one\n\n")]


def test_only_the_group_of_the_latest_event_holds_an_id_less_running_call(tmp_path):
    """call_id 를 주지 않는 어댑터(API 에이전트)의 펼친 인스턴스가 번갈아 부른다 — 가장 최근 호출은 worker#1 의 둘째다(그 묶음이 `last`)."""
    def call(node, tool):
        return {**out("tool", tool=tool, text=f"{tool} {{\"step\": \"{node}\"}}"), "node": node}
    events = [call("worker#1", "read_file"), call("worker#2", "web_fetch"), call("worker#1", "write_file")]
    [rounds] = _js(tmp_path, (T, "transcriptRounds", [events]))
    assert [(r["node"], r["last"], [e["tool"] for e in r["entries"]]) for r in rounds] == [
        ("worker#1", True, ["read_file", "write_file"]), ("worker#2", False, ["web_fetch"])]


def life(event, node, n, **extra):
    return {"event": event, "node": node, "iteration": n, **extra}


def test_each_node_of_one_panel_counts_its_own_current_round(tmp_path):
    """펼친 인스턴스는 회차를 따로 센다 — worker#2 는 2회차로 넘어가 1회차가 지금이 아니고, 뒤늦게 1회차를 시작한 worker#1 이 그 번호를 되살리지 않는다."""
    def call(node, n, call_id):
        return {**out("tool", tool="Bash", target=f"{node} step", call_id=call_id), "node": node, "iteration": n}
    events = [life("node_start", "worker#2", 1), call("worker#2", 1, "c-left"), life("node_end", "worker#2", 1, status="ok"),
              life("node_start", "worker#2", 2), call("worker#2", 2, "c-open"),
              life("node_start", "worker#1", 1), call("worker#1", 1, "c-now")]
    [rounds] = _js(tmp_path, (T, "transcriptRounds", [events]))
    assert [(r["node"], r["iteration"], r["current"]) for r in rounds] == [
        ("worker#2", 1, False), ("worker#2", 2, True), ("worker#1", 1, True)]


def test_a_round_is_not_current_once_its_node_ends_or_waits(tmp_path):
    """조직 블록의 끝난 안쪽 노드(blk.a)와 사람을 기다리는 노드(blk.b)의 회차는 지금이 아니다. 수명 사건이 없는 노드(blk.c)는 마지막 출력 회차가 지금이다."""
    def say(node, n, text):
        return {**out("say", text=text), "node": node, "iteration": n}
    events = [life("node_start", "blk.a", 1), say("blk.a", 1, "a one\n\n"), life("node_end", "blk.a", 1, status="ok"),
              life("node_state", "blk.b", 1, state="running"), say("blk.b", 1, "b one\n\n"), life("node_state", "blk.b", 1, state="waiting"),
              say("blk.c", 1, "c one\n\n"), say("blk.c", 2, "c two\n\n")]
    [rounds] = _js(tmp_path, (T, "transcriptRounds", [events]))
    assert [(r["node"], r["iteration"], r["current"]) for r in rounds] == [
        ("blk.a", 1, False), ("blk.b", 1, False), ("blk.c", 1, False), ("blk.c", 2, True)]


def test_an_api_agent_call_unfolds_its_recorded_arguments(tmp_path):
    """API 에이전트는 대상 없이 `text` 에 "도구 이름 + 가린 인자" 를 싣고 결과를 내지 않는다 — 펼친 칸은 그 인자를 Input 으로 보인다."""
    events = [START, out("tool", 1, tool="web_fetch", text='web_fetch {"url": "https://example.com/docs"}')]
    calls = [e for e in _js(tmp_path, (T, "transcriptOf", [events]))[0] if e["kind"] == "tool"]
    [detail] = _js(tmp_path, (T, "callDetail", [calls[0]]))
    assert detail["fields"] == [["Input", '{"url": "https://example.com/docs"}'], ["Result", "No result recorded"]]
    assert (detail["title"], detail["summary"], detail["state"]) == ("web_fetch", '{"url": "https://example.com/docs"}', "none")


def test_the_unfolded_command_keeps_the_recorded_spacing(tmp_path):
    """줄 머리는 공백을 편 명령이고, 펼친 칸은 기록된 원문이다 — 따옴표 안의 두 칸 공백과 줄바꿈은 명령의 뜻이다."""
    target = "bash -lc 'printf \"%s\\n\" \"a  b\"\n echo done'"
    events = [START, out("tool", 1, tool="Bash", target=target, call_id="c1"), out("result", 2, call_id="c1", ok=True, text="a  b\ndone", lines=2)]
    calls = [e for e in _js(tmp_path, (T, "transcriptOf", [events]))[0] if e["kind"] == "tool"]
    [detail] = _js(tmp_path, (T, "callDetail", [calls[0]]))
    assert detail["fields"][:2] == [["Command", "printf \"%s\\n\" \"a  b\"\n echo done"], ["As run", target]]
    assert detail["summary"] == "printf \"%s\\n\" \"a b\" echo done"
    rows = rows_of(tmp_path, events, "codex", finalText="x")
    assert rows[0]["args"] == " printf \"%s\\n\" \"a b\" echo done"            # Chat 의 줄은 종전처럼 편 명령이다


def test_a_call_unfolds_into_what_the_run_log_recorded(tmp_path):
    """펼친 칸은 기록이 싣는 그대로다 — 셸 감싸개를 벗긴 명령과 친 그대로의 명령, 설명, 바뀐 줄 수, 결과, 출력의 앞부분과 전체 줄 수."""
    head = "\n".join(f"line {n}" for n in range(1, 13))
    events = [START,
              out("tool", 1, tool="Bash", target="bash -lc 'npm test -- --watch=false'", desc="Run the unit tests", call_id="c1"),
              out("result", 2, call_id="c1", ok=False, text=head, lines=40, exit_code=1),
              out("write", 3, tool="Edit", target="src/app.js", call_id="c2", added=3, removed=1),
              out("result", 4, call_id="c2", ok=True, text="The file src/app.js has been updated.", lines=1),
              out("tool", 5, tool="mcp__nabla__list_runs", target="", call_id="c3"),
              out("tool", 6, tool="Read", target="notes.txt", call_id="c4"),
              out("result", 7, call_id="c4", text="alpha", lines=1)]
    calls = [e for e in _js(tmp_path, (T, "transcriptOf", [events]))[0] if e["kind"] == "tool"]
    shell, edit, mcp, read, junk = _js(tmp_path, *[(T, "callDetail", [c]) for c in calls], (T, "callDetail", [None]))
    assert (shell["state"], shell["title"], shell["badge"]) == ("failed", "Bash", "failed")
    assert shell["summary"] == "npm test -- --watch=false"
    assert shell["fields"] == [["Command", "npm test -- --watch=false"], ["As run", "bash -lc 'npm test -- --watch=false'"],
                               ["Description", "Run the unit tests"], ["Result", "Failed"]]
    assert shell["output"] == {"text": head, "shown": 12, "total": 40, "more": True}
    assert (edit["state"], edit["badge"]) == ("ok", "+3 -1")
    assert edit["fields"] == [["File", "src/app.js"], ["Changes", "+3 -1"], ["Result", "Succeeded"]]
    assert edit["output"] == {"text": "The file src/app.js has been updated.", "shown": 1, "total": 1, "more": False}
    assert (mcp["title"], mcp["state"], mcp["fields"], mcp["output"]) == ("nabla.list_runs", "none", [["Result", "No result recorded"]], None)
    assert (read["state"], read["status"], read["badge"]) == ("done", "Finished", "1 line")
    assert (junk["title"], junk["state"], junk["summary"]) == ("Tool", "none", "")


def test_an_open_call_runs_only_while_the_node_runs(tmp_path):
    call = {"kind": "tool", "call": "1:c1", "tool": "Bash", "target": "sleep 5", "category": "shell", "result": None, "mcp": None}
    running, idle = _js(tmp_path, (T, "callDetail", [call, {"running": True}]), (T, "callDetail", [call]))
    assert (running["state"], running["status"], running["badge"]) == ("running", "Running", "")
    assert running["fields"] == [["Command", "sleep 5"], ["Result", "Running"]]
    assert idle["state"] == "none"


# ── 5. liveState 의 결과 한 줄 ──────────────────────────────────────────────
def test_a_result_is_one_short_line_in_tiles_and_panels_not_raw_output(tmp_path):
    events = [START, out("tool", tool="Bash", target="ls"), out("result", ok=True, text="\nfirst line of output\nsecond\nthird", lines=3),
              out("say", text="After the tool.")]
    folded, tail_only, failed, unknown = _js(
        tmp_path, (LIVE, "foldNodeLive", [events, None, "agent"]), (LIVE, "outputTail", [events[2]]),
        (LIVE, "outputTail", [out("result", ok=False, text="")]), (LIVE, "outputTail", [out("mystery", text="  odd   kind ")]))
    assert [(s["kind"], s["text"]) for s in folded["outputs"]] == [
        ("tool", "⚙ Bash"), ("result", "↳ first line of output"), ("text", "After the tool.")]
    assert tail_only == "↳ first line of output"
    assert failed == "↳ failed"
    assert unknown == "odd kind"                                              # 모르는 종류는 종전처럼 글 한 줄


# ── 4'''. 접힌 줄의 지금 하는 일(D639 · 2026-11-13 20:13 KST 지시) ──────────────────
def test_the_folded_line_shows_the_latest_real_cli_line_never_a_generic_word(tmp_path):
    """도는 도구는 그 CLI 꼴의 호출 줄(running), 끝난 도구는 호출 줄과 첫 결과 줄, 생각은 그 글의 마지막 줄, 터미널 조각은 마지막 줄(ANSI 를 벗긴다).
    글 없는 생각 표지 · 흐르는 글만 있으면 보일 줄이 없다(null — 화면은 `Working…` · `Answering…`). 공용 꼴은 사람 말 동사 대신 날 도구 이름이다."""
    running = [START, out("say", 1, text="I'll check."), out("tool", 2, tool="Bash", target="npm test", call_id="c1")]
    finished = [START, out("tool", 1, tool="Read", target="notes.txt", call_id="c1"),
                out("result", 2, call_id="c1", ok=True, text="a\nb", lines=263), out("think", 3, text="")]
    thought = [START, out("think", 1, text="**Planning**\n\nRead the notes,\nthen run the check.")]
    pty = [START, {"event": "node_output", "node": "agent", "iteration": 1, "kind": "pty",
                   "text": "\x1b[32mok\x1b[0m first\r\n\x1b]0;title\x07\x1b[1mBuilding 3 of 9\x1b[0m\r\n\x07"}]
    marker = [START, out("think", 1, text="")]
    words = [START, out("say", 1, text="Only words.")]
    long_target = "x" * 400
    calls = [(T, "activityOf", [running, "claude"]), (T, "activityOf", [running, "codex"]), (T, "activityOf", [running, "generic"]),
             (T, "activityOf", [finished, "claude"]), (T, "activityOf", [thought, "claude"]), (T, "activityOf", [thought, "codex"]),
             (T, "activityOf", [pty, "claude"]), (T, "activityOf", [marker, "claude"]), (T, "activityOf", [words, "claude"]),
             (T, "activityOf", [[START], "claude"]),
             (T, "activityOf", [[START, out("tool", 1, tool="Bash", target=long_target, call_id="c9")], "claude"])]
    got = _js(tmp_path, *calls)
    assert line_of_act(got[0]) == {"running": True, "line": "● Bash(npm test)", "head": "● Bash(npm test)"}
    assert line_of_act(got[1]) == {"running": True, "line": "• Running npm test", "head": "• Running npm test"}
    assert line_of_act(got[2]) == {"running": True, "line": "· Bash npm test", "head": "· Bash npm test"}      # `Running a command` 가 아니다
    assert line_of_act(got[3]) == {"running": False, "line": "● Read(notes.txt)  ⎿ Read 263 lines", "head": "● Read(notes.txt)"}
    assert got[4]["line"] == "✻ Planning" and got[5]["line"] == "• Planning"
    assert line_of_act(got[6]) == {"running": False, "line": "Building 3 of 9", "head": ""}                  # ANSI · OSC · 벨을 벗긴 마지막 줄
    assert got[7] is None and got[8] is None and got[9] is None
    assert len(got[10]["line"]) <= 160 and got[10]["line"].endswith("…")
    assert not any("Thinking" in (g or {}).get("line", "") for g in got)


# ── 교차 검토 2차(Codex, head 08a68b61) — 지금 도는 실행 · 결과가 온 차례 · 한 함수의 씻기 ──────────────────
def team_out(node, kind, s=None, **extra):
    return {**out(kind, s, **extra), "node": node}


def test_a_call_left_by_a_finished_node_is_not_running_while_another_node_works(tmp_path):
    """검토자 시나리오 그대로 — A 가 결과 없는 호출을 남기고 끝나고 B 가 조용히 시작한다. 접힌 줄은 A 의 옛 호출에 `Running` 을 붙이지 않고,
    다른 실행이 지금 도는 동안에는 끝난 실행의 줄을 지금 하는 일로 보이지 않는다(팀 줄 `Second is working` 만). 사이의 빈틈 · 멈춘 노드 · 루프의 앞 회차도 같다."""
    a_left = [{"event": "node_start", "node": "first", "iteration": 1, "ts": at(0)},
              team_out("first", "tool", 1, tool="Bash", target="old-command", call_id="k1"),
              {"event": "node_end", "node": "first", "iteration": 1, "status": "ok", "ts": at(2)}]
    b_silent = [*a_left, {"event": "node_start", "node": "second", "iteration": 1, "ts": at(3)}]
    stopped = [*a_left[:2], {"event": "node_end", "node": "first", "iteration": 1, "status": "stopped", "ts": at(2)}]
    loop = [{"event": "node_start", "node": "agent", "iteration": 1, "ts": at(0)}, out("tool", 1, tool="Bash", target="round-one", call_id="k1"),
            {"event": "node_end", "node": "agent", "iteration": 1, "status": "ok", "ts": at(2)},
            {"event": "node_start", "node": "agent", "iteration": 2, "ts": at(3)}]
    silent, gap, halted, next_round = _js(tmp_path, (T, "activityOf", [b_silent, "claude"]), (T, "activityOf", [a_left, "claude"]),
                                          (T, "activityOf", [stopped, "claude"]), (T, "activityOf", [loop, "claude"]))
    assert silent is None                                                     # 화면은 `Second is working · 2 of 2` 만
    assert line_of_act(gap) == {"running": False, "line": "● Bash(old-command)", "head": "● Bash(old-command)"}
    assert (gap["node"], gap["iteration"]) == ("first", 1)   # 다음 노드 전의 빈틈 — 마지막 줄, Running 아님
    assert halted["running"] is False
    assert next_round is None                                                 # 같은 노드의 다음 회차가 조용히 돈다


def test_the_latest_activity_follows_the_order_results_arrived_in(tmp_path):
    """검토자 시나리오 그대로 — 병렬 호출 A · B 가 차례로 시작하고 B 가 먼저 성공한 뒤 A 가 실패한다. 결과가 온 차례로 A 의 실패가 가장 최근이다.
    둘 이상 도는 동안은 가장 최근에 시작한 것이 `Running`, 하나가 끝나도 다른 하나가 돌면 도는 쪽이 `Running` 이다(도구가 도는 동안은 Running — t2218)."""
    a = out("tool", 1, tool="Bash", target="npm test", call_id="a")
    b = out("tool", 1.1, tool="Read", target="notes.txt", call_id="b")
    b_ok = out("result", 1.5, call_id="b", ok=True, text="x", lines=3)
    a_fail = out("result", 2, call_id="a", ok=False, text="1 failing", exit_code=1)
    both, b_done, all_done = _js(tmp_path, (T, "activityOf", [[START, a, b], "claude"]), (T, "activityOf", [[START, a, b, b_ok], "claude"]),
                                 (T, "activityOf", [[START, a, b, b_ok, a_fail], "claude"]))
    assert line_of_act(both) == {"running": True, "line": "● Read(notes.txt)", "head": "● Read(notes.txt)"}
    assert line_of_act(b_done) == {"running": True, "line": "● Bash(npm test)", "head": "● Bash(npm test)"}
    assert all_done["running"] is False and all_done["line"] == "● Bash(npm test)  ⎿ Error: 1 failing"


def test_every_activity_source_is_cleaned_in_one_place_before_it_is_clipped_or_spoken(tmp_path):
    """도구 머리 · 결과 · 알림 · 생각 · 터미널 조각 — 모든 갈래가 같은 씻기를 지난다: ANSI · OSC 이스케이프, C0 · C1 제어 문자, 양방향 서식 제어(U+202A~202E,
    U+2066~2069, LRM · RLM · ALM)와 폭 없는 글자를 벗기고, 벗긴 뒤 보이는 글자가 없는 줄은 활동이 아니다(다음 후보로). 한글 · 한자 · 이모지(ZWJ 가족 이모지 포함)는 그대로다."""
    esc = "\x1b[31m"
    rlo = "\u202e"
    tool = [START, out("tool", 1, tool="Bash", target=f"{esc}echo{rlo} hi\x07\x1b]0;t\x07", call_id="c1")]
    result = [*tool, out("result", 2, call_id="c1", ok=True, text=f"{esc}ok\u2066 done\x1b[0m\x9b2K", lines=1)]
    status = [START, out("status", 1, text=f"\x1b]8;;http://x\x07Context {rlo}compacted\x1b]8;;\x07\x00")]
    invisible_status = [START, out("think", 1, text="Earlier thought."), out("status", 2, text="\u200b\u202e\u2066\u200f \ufeff")]
    invisible_tail = [START, out("think", 1, text="Plan the fix.\n\u200b\u202a\u2069")]
    pty = [START, {"event": "node_output", "node": "agent", "iteration": 1, "kind": "pty", "text": f"Building {rlo}3 of 9\u200b\r\n\u2067\u200c\r\n"}]
    human = [START, out("think", 1, text="한글 계획 · 中文 · 👨\u200d👩\u200d👧 ✅")]
    got = _js(tmp_path, *[(T, "activityOf", [ev, "claude"]) for ev in (tool, result, status, invisible_status, invisible_tail, pty, human)])
    bad = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
    for g in got:
        assert g and not bad.search(g["line"]) and not bad.search(g["head"])
    assert got[0]["line"] == "● Bash(echo hi)"
    assert got[1]["line"] == "● Bash(echo hi)  ⎿ ok done2K"                 # 8비트 CSI(0x9B) 는 열이 아니다 — 그 한 글자만 벗긴다(4차)
    assert got[2]["line"] == "✻ Context compacted"
    assert got[3]["line"] == "✻ Earlier thought."                          # 보이지 않는 알림은 건너뛰고 앞의 생각
    assert got[4]["line"] == "✻ Plan the fix."                             # 보이지 않는 마지막 줄은 건너뛰고 그 앞 줄
    assert got[5]["line"] == "Building 3 of 9"
    assert got[6]["line"] == "✻ 한글 계획 · 中文 · 👨\u200d👩\u200d👧 ✅"      # ZWJ 는 이모지를 잇는 글자라 남긴다


def test_cleaning_stays_linear_on_a_one_megabyte_line(tmp_path):
    """1 MB 한 줄(이스케이프 · 양방향 문자 · 닫히지 않은 OSC 가 섞임)도 역추적 없이 지나간다 — 접힌 줄은 160자다."""
    big = ("\x1b]0;" + "a" * 1000 + "\x1b[1m" + "\u202e" + "b" * 1000) * 500 + "\x1b]2;unterminated" + "c" * 200_000
    events = [START, {"event": "node_output", "node": "agent", "iteration": 1, "kind": "pty", "text": big},
              out("tool", 2, tool="Bash", target=big, call_id="c1")]
    started = time.perf_counter()
    first, second = _js(tmp_path, (T, "activityOf", [events[:2], "claude"]), (T, "activityOf", [events, "claude"]))
    assert time.perf_counter() - started < 10                                 # node 기동을 넣은 상한 — 역추적이면 분 단위다
    assert len(first["line"]) <= 160 and len(second["line"]) <= 160


def test_the_open_panel_rows_carry_no_escapes_or_direction_overrides(tmp_path):
    """펼친 칸도 같은 씻기를 쓴다(터미널은 이스케이프를 찍지 않고, 양방향 덮어쓰기는 파일 이름을 거꾸로 보이게 해 무엇을 건드렸는지 속인다).
    줄바꿈 · 들여쓰기 · 한글은 그대로다."""
    events = [START, out("tool", 1, tool="Bash", target="cat \u202etxt.exe", call_id="c1"),
              out("result", 2, call_id="c1", ok=True, text="\x1b[32mline one\x1b[0m\n  두 번째 줄\u2066", lines=2),
              out("think", 3, text="Check \x1b[1mthis\x1b[0m\nthen \u202ethat"), out("status", 4, text="\x07Compacted\u200f")]
    rows = rows_of(tmp_path, events, "claude", finalText="")
    text = json.dumps(rows, ensure_ascii=False)
    assert "\x1b" not in text and "\u202e" not in text and "\u2066" not in text and "\x07" not in text and "\u200f" not in text
    call, think, status = rows
    assert call["args"] == "(cat txt.exe)" and [l["text"] for l in call["lines"]] == ["line one", "  두 번째 줄"]
    assert think["text"] == "Check this\nthen that" and status["text"] == "Compacted"


# ── 교차 검토 3차(Codex, head 09a30593) — 실행과 머리말이 한 출처 · 상태 기계 씻기 · 씻은 뒤 자르기 · 글자 경계 ──────────────
# 날 제어 · 숨은 글자는 이 파일에 글자로 두지 않는다 — \xNN 이나 chr() 로만 적는다(test_no_raw_invisible_chars)
TT = "terminalText.js"
ZWSP, ZWJ = chr(0x200B), chr(0x200D)
STRING_MAX = 64 * 1024


def lifecycle(event, node, iteration=1, **extra):
    return {"event": event, "node": node, "iteration": iteration, **extra}


def team_graph(*ids):
    titles = {"a": "Alpha", "b": "Beta", "c": "Gamma"}
    return {"id": "s", "graph": {"nodes": [{"id": n, "kind": "agent", "role": {"title": titles[n]}} for n in ids], "edges": []}}


def test_the_activity_and_the_team_caption_name_the_same_execution(tmp_path):
    """검토자 시나리오 그대로와 그 이웃 — 활동은 지금 도는 실행 전체에서 고르고, 고른 실행(노드 · 회차)을 함께 돌려줘 팀 머리말이 그 노드를 쓴다.
    규칙: 지금 도는 실행들 어디서든 결과를 기다리는 호출이 있으면 그 가운데 가장 최근에 움직인 것이 `Running`(실행을 가리지 않는다 — 도구가 도는 동안은
    Running, t2218). 없으면 지금 도는 실행 가운데 가장 최근에 말한 것의 가장 최근 활동. 마지막으로 말한 실행이 끝났으면 아직 도는 다른 실행으로 물러난다."""
    a_cmd = team_out("a", "tool", 1, tool="Bash", target="A-command", call_id="a1")
    b_cmd = team_out("b", "tool", 2, tool="Bash", target="B-command", call_id="b1")
    two, three = team_graph("a", "b"), team_graph("a", "b", "c")
    starts = [lifecycle("node_start", "a"), lifecycle("node_start", "b")]
    cases = [
        # (사건, 구조, 고른 노드, 회차, Running, 줄, 머리말)
        ([*starts, a_cmd, b_cmd, team_out("a", "think", 3, text="Checking A.")], two, "b", 1, True, "● Bash(B-command)", "Beta is working · 2 of 2"),
        ([*starts, a_cmd, b_cmd, team_out("b", "result", 3, call_id="b1", ok=True, text="ok", lines=1), lifecycle("node_end", "b", status="ok")],
         two, "a", 1, True, "● Bash(A-command)", "Alpha is working · 2 of 2"),
        ([*starts, lifecycle("node_start", "c"), a_cmd, b_cmd, team_out("c", "think", 3, text="Gamma thought."), lifecycle("node_end", "c", status="ok")],
         three, "b", 1, True, "● Bash(B-command)", "Beta is working · 3 of 3"),
        ([lifecycle("node_start", "a"), team_out("a", "tool", 1, tool="Bash", target="round-one", call_id="r1"), lifecycle("node_end", "a", status="ok"),
          lifecycle("node_start", "a", 2), lifecycle("node_start", "b"), b_cmd], three, "b", 1, True, "● Bash(B-command)", "Beta is working · 2 of 3"),
        ([*starts, b_cmd, a_cmd, team_out("a", "result", 3, call_id="a1", ok=True, text="done", lines=1)], two, "b", 1, True,
         "● Bash(B-command)", "Beta is working · 2 of 2"),
        ([*starts, b_cmd, a_cmd, team_out("b", "result", 3, call_id="b1", ok=True, text="ok", lines=1),
          team_out("a", "result", 4, call_id="a1", ok=True, text="done", lines=1)], two, "a", 1, False, "● Bash(A-command)  ⎿ done", "Alpha is working · 2 of 2"),
    ]
    acts = _js(tmp_path, *[(T, "activityOf", [events, "claude"]) for events, *_ in cases])
    lines = _js(tmp_path, *[("chatStatus.js", "workLine", [{"events": events, "structure": graph, "activity": act, "seconds": 5}])
                            for (events, graph, *_), act in zip(cases, acts)])
    for (events, graph, node, iteration, running, line, caption), act, work in zip(cases, acts, lines):
        assert (act["node"], act["iteration"], act["running"], act["line"]) == (node, iteration, running, line)
        command = re.search(r"Bash\(([^)]+)\)", line).group(1) if running else ""
        expected_detail = f"Running {command}" if running else f"Ran {act['target']}" if act.get('outcome') == 'completed' else line.removeprefix("● ")
        assert work["text"] == caption and work["detail"] == expected_detail
    # 지금 도는 실행이 하나도 말하지 않았다 — 활동이 없고 머리말은 가장 최근에 시작한 노드
    silent = [lifecycle("node_start", "a"), a_cmd, lifecycle("node_end", "a", status="ok"), lifecycle("node_start", "b")]
    (act,) = _js(tmp_path, (T, "activityOf", [silent, "claude"]))
    (work,) = _js(tmp_path, ("chatStatus.js", "workLine", [{"events": silent, "structure": two, "activity": act, "seconds": 5}]))
    assert act is None and work["text"] == "Beta is working · 2 of 2" and work["detail"] == ""


SEQS = {  # 이름 → (머리, 내용, 끝) — 읽는 열은 ESC 로 시작하는 7비트 열뿐이다(4차: U+0080~009F 는 열의 머리가 아니라 그 한 글자만 벗긴다)
    "CSI": ("\x1b[", "31;1", "m"),
    "OSC BEL": ("\x1b]", "0;HIDDEN", "\x07"), "OSC ST": ("\x1b]", "8;;HIDDEN", "\x1b\\"), "OSC ST 1-char": ("\x1b]", "0;HIDDEN", "\x9c"),
    "DCS": ("\x1bP", "qHIDDEN", "\x1b\\"), "SOS": ("\x1bX", "HIDDEN", "\x1b\\"),
    "PM": ("\x1b^", "HIDDEN", "\x1b\\"), "APC": ("\x1b_", "HIDDEN", "\x1b\\"),
}


def pty(text):
    return {"event": "node_output", "node": "agent", "iteration": 1, "kind": "pty", "text": text}


def test_control_sequences_never_leak_their_body_whole_cut_split_or_endless(tmp_path):
    """열 종류 × {온전함, 덩이 끝에서 잘림, 두 덩이에 걸침, 끝이 영영 안 옴} — 접힌 줄에 열의 내용 · 조각이 없다. 두 덩이에 걸친 열은 앞 덩이의 상태를
    이어 받아 끝까지 버리고 줄은 이어 붙인 줄과 같다(4차 — 화면 줄). 끝이 안 오는 문자열 열은 줄 끝 또는 STRING_LIMIT 에서 포기하고 보통 글로
    돌아온다(이미 지난 내용은 내지 않는다). CSI 의 끝없는 경우는 성질 시험 「한 번의 호출 안의 상한」 이 잰다."""
    calls, want = [], []
    for name, (head, body, end) in SEQS.items():
        calls += [(T, "activityOf", [[START, pty(f"before{head}{body}{end}after")], "claude"]),
                  (T, "activityOf", [[START, pty(f"shown\r\nbefore{head}{body}")], "claude"]),
                  (T, "activityOf", [[START, pty(f"before{head}{body[:2]}"), pty(f"{body[2:]}{end}after")], "claude"])]
        want += [(name, "whole", "beforeafter"), (name, "cut", "before"), (name, "split", "beforeafter")]
        if not name.startswith("CSI"):
            calls.append((T, "activityOf", [[START, pty(f"before{head}SECRET{body}"), pty("h" * STRING_MAX + "\r\nlater")], "claude"]))
            want.append((name, "endless", "later"))
            calls.append((T, "activityOf", [[START, pty(f"before{head}SECRET"), pty("STILL\nlater")], "claude"]))
            want.append((name, "newline", "later"))
    got = _js(tmp_path, *calls)
    assert [(n, mode, g and g["line"]) for (n, mode, _), g in zip(want, got)] == want
    assert not any(g and ("HIDDEN" in g["line"] or "SECRET" in g["line"] or "31;1" in g["line"]) for g in got)


def test_the_reviewer_inputs_hide_whole_string_controls_in_the_line_and_the_panel(tmp_path):
    """3차 검토자의 7비트 입력 — 머리만 벗기면 `HIDDEN` 이 드러났다. 알림 · 도구 대상 · 결과 · 생각 어디에 와도 접힌 줄과 펼친 칸에 없다.
    백스페이스는 앞 글자 묶음 하나를 지운다(5차의 줄 모형 — 덮어쓰지 않는다). (3차의 8비트 입력 `\x9d0;HIDDEN\x9c` 는 4차 판단으로 `0;HIDDEN` 이
    보인다 — C1 은 열의 머리가 아니다.)"""
    inputs = ["\x1b]0;HIDDEN\x07", "\x1bPHIDDEN\x1b\\", "\x1b_HIDDEN\x1b\\", "\x1b^HIDDEN\x1b\\"]
    direct = _js(tmp_path, *[(TT, "printable", [s]) for s in inputs], (TT, "printable", ["abc\x08\x08X"]),
                 (TT, "printable", ["progress\x08\x08\x08\x08\x08\x08\x08\x08DONE"]))
    assert direct == ["", "", "", "", "aX", "DONE"]
    calls = []
    for s in inputs:
        events = [START, out("think", 1, text=f"Plan {s}it."), out("status", 2, text=f"Context {s}compacted"),
                  out("tool", 3, tool="Bash", target=f"echo {s}ok", call_id="c1"), out("result", 4, call_id="c1", ok=True, text=f"done{s}", lines=1)]
        calls += [(T, "activityOf", [events, "claude"]), (T, "transcriptOf", [events]), (T, "cliRows", [f"${len(calls) + 1}", "claude", {}])]
    got = _js(tmp_path, *calls)
    shown = [g for k, g in enumerate(got) if k % 3 != 1]                       # 접힌 줄과 펼친 칸의 줄
    assert "HIDDEN" not in json.dumps(shown) and "0;" not in json.dumps(shown)
    assert all("HIDDEN" in got[k][2]["raw"] for k in range(1, len(got), 3))    # 기록된 명령(raw)은 원문 — Runs 의 노드 패널(callDetail)만 쓴다
    assert all("HIDDEN" not in json.dumps({**e, "raw": ""}) for k in range(1, len(got), 3) for e in got[k])
    assert got[0]["line"] == "● Bash(echo ok)  ⎿ done"
    assert [r.get("text") or f"{r.get('title')}{r.get('args')}" for r in got[2]] == ["Plan it.", "Context compacted", "Bash(echo ok)"]


def test_tool_arguments_are_cleaned_before_any_clipping(tmp_path):
    """원천 칸을 씻고 → 꼴을 짓고 → 마지막에 한 번 자른다. 이스케이프 40개 · 폭 없는 글자 200개가 인자 예산을 먹어 실제 명령이 사라지던 것(`● Bash([31…)`)."""
    esc = [START, out("tool", 1, tool="Bash", target="\x1b[31m" * 40 + "echo actual", call_id="c1")]
    zw = [START, out("tool", 1, tool="Bash", target=ZWSP * 200 + "echo zero", call_id="c1"),
          out("result", 2, call_id="c1", ok=True, text=ZWSP * 300 + "ok", lines=1)]
    a, b = _js(tmp_path, (T, "activityOf", [esc, "claude"]), (T, "activityOf", [zw, "claude"]))
    assert a["line"] == "● Bash(echo actual)" and b["line"] == "● Bash(echo zero)  ⎿ ok"
    assert rows_of(tmp_path, esc, "claude", finalText="")[0]["args"] == "(echo actual)"


def test_clipping_keeps_characters_and_emoji_clusters_whole(tmp_path):
    """UTF-16 단위로 자르면 보충 문자가 갈렸다(`x` 158개 + 😀 → 짝 없는 대리 문자). 글자 묶음 경계에서 자르고 상한(160)은 그대로다.
    입력에 원래 짝 없는 대리 문자가 있으면 U+FFFD 다."""
    emoji = chr(0x1F600)
    family = chr(0x1F468) + ZWJ + chr(0x1F469) + ZWJ + chr(0x1F467)
    got = _js(tmp_path, (T, "activityOf", [[START, pty("x" * 158 + emoji + "xx")], "claude"]),
              (T, "activityOf", [[START, pty("x" * 155 + family + "tail")], "claude"]),
              (T, "activityOf", [[START, pty("x" * 150 + family + "tail" * 5)], "claude"]))
    lone = re.compile("[" + chr(0xD800) + "-" + chr(0xDFFF) + "]")
    assert got[0]["line"] == "x" * 158 + "…" and got[1]["line"] == "x" * 155 + "…"
    assert got[2]["line"] == "x" * 150 + family + "t…"
    assert not any(lone.search(g["line"]) for g in got)
    (broken,) = _js(tmp_path, (T, "activityOf", [[START, out("tool", 1, tool="Bash", target="a" + chr(0xD83D) + "b", call_id="c1")], "claude"]),
                    ascii=True)
    assert broken["line"] == "● Bash(a" + chr(0xFFFD) + "b)"


def test_the_state_machine_stays_linear_on_a_megabyte_of_hostile_controls(tmp_path):
    """1 MB 안팎의 적대적 입력(문자열 열 · 끝없는 CSI · ESC 홍수 · 숨은 글자 홍수 · 끝없는 문자열 열) — 한 번 앞으로만 읽는다."""
    floods = [("\x1b]0;HIDDEN" + "y" * 1000 + "\x07" + "z" * 1000) * 500, "\x1b[" + "1;" * 500_000 + "m", ("\x1b" * 1000 + "a") * 1000,
              (ZWSP + chr(0x202E)) * 500_000 + "end", "\x1b]" + "p" * 1_000_000]
    started = time.perf_counter()
    got = _js(tmp_path, *[(TT, "printable", [f]) for f in floods])
    assert time.perf_counter() - started < 10                                 # node 기동을 넣은 상한 — 역추적이면 분 단위다
    assert "HIDDEN" not in got[0] and got[3] == "end"
    assert got[1] == chr(0x2026) + ("1;" * 500_000)[128:] + "m"                # 끝없는 CSI 는 SEQUENCE_LIMIT 에서 포기한다
    assert got[4] == chr(0x2026) + "p" * (1_000_000 - 4096)                   # 끝없는 문자열 열은 STRING_LIMIT 에서 포기한다


# ── 교차 검토 4차(Codex, head 32bb503e) — 성질 시험 둘을 먼저 세운다 ───────────────────────────────────────────
# 무작위 입력은 씨앗을 고정해 결정적이다. 날 제어 · 숨은 글자 · 짝 없는 대리 문자는 chr() 로만 짓고, 실패한 입력은 ascii() 로 찍는다
STRING_LIMIT = 4096
SEQUENCE_LIMIT = 128
GAVE_UP = chr(0x2026)
HIGH, LOW = chr(0xD83D), chr(0xDE00)


def utf16_units(s):
    """파이썬 글(코드 포인트) → UTF-16 코드 단위 하나씩의 글자 목록 — 대리 쌍 한가운데에서도 가를 수 있게."""
    raw = s.encode("utf-16-le", "surrogatepass")
    return [chr(int.from_bytes(raw[k:k + 2], "little")) for k in range(0, len(raw), 2)]


# 흐름의 낱조각 — 보통 글 · 한글 · 이모지(대리 쌍) · 가족 이모지(ZWJ) · 결합 문자 · 이음 글자 · 양방향 · 폭 없는 글자 · C1 · C0 ·
# 줄바꿈 · 캐리지 리턴 · 백스페이스 · 탭 · 7비트 제어 열(온전 · 머리만 · 끝만) · CAN · 대리 쌍 앞쪽 반(뒤에 보통 글이 오게)
TOKENS = ["ab", "x", " ", "가나", "中", chr(0x1F600), chr(0x1F468) + chr(0x200D) + chr(0x1F469), "e" + chr(0x301), chr(0x200D), chr(0x200C),
          chr(0x202E), chr(0x200B), chr(0xFEFF), chr(0x9D), chr(0x85), "\x07", "\x00", "\n", "\r", "\x08", "\t", "\x1b[31m", "\x1b[", "1;2",
          "m", "\x1b]0;title\x07", "\x1b]", "\x1b\\", "\x1bPq#1\x1b\\", "\x1b_apc\x1b\\", "\x1b", "\x18", "\x1b(B", HIGH + "z", "done"]


def random_streams(seed, count, size):
    rng = random.Random(seed)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(3, size))) for _ in range(count)]


def test_property_a_any_chunking_of_a_pty_stream_draws_what_the_joined_stream_draws(tmp_path):
    """성질 가 — 어떤 흐름이든 덩이를 어떻게 가르든(한 코드 단위씩, 두 덩이의 모든 가름, 세 덩이의 가름, 대리 쌍 · 글자 묶음 · 제어 열
    한가운데 포함) 맺은 줄과 지금 줄이 이어 붙인 흐름과 같다. 검토자 입력(`npm te` | `st`, `abc` | `\\b\\bX`)이 이 성질의 사례다.
    줄을 읽는 규칙은 5차의 줄 모형이다(`abc\\b\\bX` 는 `aX` — 백스페이스는 앞 글자 묶음을 지운다)."""
    rng = random.Random(4552)
    cases, splits = [], []
    for stream in random_streams(552, 60, 10):
        units = utf16_units(stream)
        n = len(units)
        cuts = [[k] for k in range(1, n)] + [sorted(rng.sample(range(1, n), 2)) for _ in range(20) if n > 3] + [list(range(1, n))]
        for cut in cuts:
            edges = [0, *cut, n]
            splits.append((stream, ["".join(units[a:b]) for a, b in zip(edges, edges[1:])]))
        cases.append(stream)
    whole = _js(tmp_path, *[(T, "ptyLines", [["".join(utf16_units(s))]]) for s in cases], ascii=True)
    expected = dict(zip(cases, whole))
    got = _js(tmp_path, *[(T, "ptyLines", [chunks]) for _, chunks in splits], ascii=True)
    bad = [(ascii(chunks), g, expected[s]) for (s, chunks), g in zip(splits, got) if g != expected[s]]
    assert not bad, bad[:3]
    assert len(splits) > 1500                                                 # 잰 가름의 수 — 시험이 비지 않았다
    # 검토자의 입력 그대로(이어 붙이면 `npm test` · `aX`)와 접힌 줄로 이은 길
    reviewer = _js(tmp_path, (T, "ptyLines", [["npm te", "st"]]), (T, "ptyLines", [["abc", "\x08\x08X"]]),
                   (T, "activityOf", [[START, pty("npm te"), pty("st")], "claude"]),
                   (T, "activityOf", [[START, pty("x" + HIGH), pty(LOW + "y"), pty(chr(0x200D) + chr(0x1F469))], "claude"]), ascii=True)
    assert reviewer[0]["line"] == "npm test" and reviewer[1]["line"] == "aX" and reviewer[2]["line"] == "npm test"
    assert reviewer[3]["line"] == "x" + chr(0x1F600) + "y" + chr(0x200D) + chr(0x1F469)   # 갈린 대리 쌍 · 덩이 머리의 ZWJ 를 잇는다


def visible(s):
    """보이는 글자 — 제어 · 양방향 서식 · 폭 없는 글자 · 이음 글자를 뺀 나머지(짝 없는 대리 문자는 U+FFFD 로 본다)."""
    drop = re.compile("[\x00-\x1f\x7f-\x9f" + chr(0x061C) + chr(0x200B) + "-" + chr(0x200F) + chr(0x202A) + "-" + chr(0x202E)
                      + chr(0x2060) + "-" + chr(0x2069) + chr(0xFEFF) + "]")
    return re.sub("[" + chr(0xD800) + "-" + chr(0xDFFF) + "]", chr(0xFFFD), drop.sub("", s))


def test_property_b_text_without_esc_keeps_every_visible_character(tmp_path):
    """성질 나 — ESC 가 없는 입력에서는 보이는 글자가 하나도 사라지지 않는다(벗겨지는 것은 제어 · 양방향 서식 · 폭 없는 글자뿐이고 그 뒤의 글은
    남는다). 백스페이스 · 캐리지 리턴은 줄 모형이 글자를 지우거나 줄을 새로 시작하므로 뺀다(성질 다가 잰다). 홀로 선 C1(U+009D 등)은 그 한 글자만
    벗긴다 — 검토자 입력 그대로."""
    pool = [t for t in TOKENS if "\x1b" not in t and t not in ("\x08", "\r")] + ["file not found", "FAIL 10 tests", chr(0x9B), chr(0x90), HIGH + "q"]
    rng = random.Random(9552)
    inputs = ["".join(rng.choice(pool) for _ in range(rng.randint(1, 40))) for _ in range(300)]
    inputs += ["prefix" + chr(0x9D) + "file not found\nFAIL 10 tests", "prefix" + chr(0x9D) + "z" * (1 << 20), chr(0x9D) + "0;HIDDEN" + chr(0x9C)]
    got = _js(tmp_path, *[(TT, "printable", [s]) for s in inputs], ascii=True)
    bad = [(ascii(s)[:120], ascii(g)[:120]) for s, g in zip(inputs, got) if visible(g) != visible(s)]
    assert not bad, bad[:3]
    assert got[-3] == "prefixfile not found\nFAIL 10 tests" and len(got[-2]) == 6 + (1 << 20) and got[-1] == "0;HIDDEN"


def test_property_b_one_open_sequence_swallows_a_bounded_amount_even_in_one_call(tmp_path):
    """ESC 가 있어도 끝나지 않는 열 하나가 삼키는 보이는 글에는 한 번의 호출 안에서도 상한이 있다 — 문자열 제어 열은 줄 끝 또는 STRING_LIMIT,
    CSI · ESC 중간 바이트는 SEQUENCE_LIMIT. 포기한 자리에는 말줄임 한 글자를 둔다."""
    rng = random.Random(1552)
    heads = ["\x1b]", "\x1bP", "\x1bX", "\x1b^", "\x1b_"]
    calls, bounds = [], []
    for k in range(40):
        head = rng.choice(heads)
        body = "".join(rng.choice("abcdefgh가나") for _ in range(rng.randint(1, 9000)))
        newline = rng.random() < 0.5
        if newline:
            at = rng.randint(0, len(body))
            body = body[:at] + "\n" + body[at:]
        calls.append((TT, "printable", ["start" + head + body]))
        bounds.append((body, min(STRING_LIMIT, body.index("\n")) if newline else STRING_LIMIT))
    got = _js(tmp_path, *calls)
    for (body, bound), g in zip(bounds, got):
        assert g.startswith("start")
        assert len(visible(body)) - len(visible(g[5:]).replace(GAVE_UP, "")) <= bound
    exact = _js(tmp_path, (TT, "printable", ["x\x1b]" + "y" * 10000 + "\nafter"]), (TT, "printable", ["x\x1b]0;title\nnext"]),
                (TT, "printable", ["a\x1b[" + "1" * 200 + "mb"]), (TT, "printable", ["a\x1b]0;open"]))
    assert exact == ["x" + GAVE_UP + "y" * (10000 - STRING_LIMIT) + "\nafter", "x" + GAVE_UP + "\nnext",
                     "a" + GAVE_UP + "1" * (200 - SEQUENCE_LIMIT) + "mb", "a" + GAVE_UP]


def test_clipping_falls_back_to_code_points_without_a_segmenter(tmp_path):
    """Intl.Segmenter 가 없는 환경(segmenter null)의 물러남 길 — 코드 포인트 경계에서 자르고 대리 쌍을 가르지 않는다."""
    emoji = chr(0x1F600)
    got = _js(tmp_path, (TT, "clipText", ["x" * 158 + emoji + "xx", 160, None]), (TT, "clipText", ["x" * 159 + emoji, 160, None]),
              (TT, "clipText", ["short", 160, None]))
    assert got == ["x" * 158 + GAVE_UP, "x" * 159 + GAVE_UP, "short"]


def test_a_team_turn_reads_out_the_activity_it_shows(tmp_path):
    """검토자 시나리오 — Beta 가 고른 채 활동이 `Bash(b-command)` 에서 `Read(next.txt)` 로 바뀌면 읽어 주는 글도 바뀐다(머리말 + 한 에이전트 턴과
    같은 글 — 도는 도구는 호출 머리)."""
    events = [lifecycle("node_start", "a"), lifecycle("node_start", "b")]
    graph = team_graph("a", "b", "c")
    running = {"running": True, "line": "● Bash(b-command)", "head": "● Bash(b-command)", "node": "b", "iteration": 1}
    step = {"running": False, "line": "● Read(next.txt)  ⎿ Read 3 lines", "head": "● Read(next.txt)", "node": "b", "iteration": 1}
    first, second, none = _js(tmp_path, *[("chatStatus.js", "workLine", [{"events": events, "structure": graph, "activity": act, "seconds": 5}])
                                          for act in (running, step, None)])
    assert first["spoken"] == "Beta is working · 2 of 3 · Running Bash(b-command)"
    assert second["spoken"] == "Beta is working · 2 of 3 · Read(next.txt)  ⎿ Read 3 lines"
    assert none["spoken"] == "Beta is working · 2 of 3"


# 실제 Claude Code 세션(2026-11-13, Plan 모드, claude-sonnet-5-5)의 사건 꼴 그대로 — 폴더 이름만 `C:\work` 로 바꾸고 결과 글은 줄였다. 빈 생각 표지가
# 먼저 오고, call_id 는 `1:toolu_…`, 결과는 줄 번호가 붙은 글과 `lines` 다. PR #552 의 실측 표가 이 사건들에서 나왔다.
REAL_CLAUDE = [
    {"event": "node_start", "node": "agent", "iteration": 1, "model": "claude-code", "agent_id": "claude", "transport": "headless", "permission": "plan",
     "granted": "plan", "network": None, "ts": "2026-11-13T12:03:06.021Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "think", "text": "", "ts": "2026-11-13T12:03:15.485Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "tool", "tool": "Read", "target": "C:\\work\\notes.txt",
     "call_id": "1:toolu_013vWMML3wDPiVbsRZjjDUa3", "ts": "2026-11-13T12:03:15.800Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "result", "text": "1\tRelease notes for the demo project.\n2\tThe check word is nabla-check.",
     "call_id": "1:toolu_013vWMML3wDPiVbsRZjjDUa3", "lines": 4, "ok": True, "ts": "2026-11-13T12:03:15.812Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "tool", "tool": "Read", "target": "C:\\work\\data.csv",
     "call_id": "1:toolu_01Hpdpv3q9uzrVtsrvpvrsuV", "ts": "2026-11-13T12:03:16.040Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "result", "text": "1\tname,count\n2\talpha,3",
     "call_id": "1:toolu_01Hpdpv3q9uzrVtsrvpvrsuV", "lines": 5, "ok": True, "ts": "2026-11-13T12:03:16.054Z"},
    {"event": "node_output", "node": "agent", "iteration": 1, "kind": "say", "text": "Read both files; here is the plan.", "ts": "2026-11-13T12:03:27.114Z"},
    {"event": "node_end", "node": "agent", "iteration": 1, "status": "ok", "calls": 1, "model": "claude-code", "seconds": 21.471,
     "output_preview": "Read both files; here is the plan.", "ts": "2026-11-13T12:03:27.670Z"},
]


def test_a_real_claude_code_turn_folds_and_opens_the_way_the_browser_showed_it(tmp_path):
    """실측의 접힌 줄 차례(빈 생각 → `Running` 의 호출 줄 → 호출과 결과 → 다음 호출)와 끝난 뒤 펼친 칸(호출 둘과 결과 요약, 최종 답 없음)을 잠근다."""
    ev = REAL_CLAUDE
    marker, running, done_one, after = _js(tmp_path, (T, "activityOf", [ev[:2], "claude"]), (T, "activityOf", [ev[:3], "claude"]),
                                           (T, "activityOf", [ev[:4], "claude"]), (T, "activityOf", [ev[:6], "claude"]))
    assert marker is None                                                     # 빈 생각 표지만 — 화면은 `Working…`
    assert line_of_act(running) == {"running": True, "line": "● Read(C:\\work\\notes.txt)", "head": "● Read(C:\\work\\notes.txt)"}
    assert done_one["running"] is False and done_one["line"] == "● Read(C:\\work\\notes.txt)  ⎿ Read 4 lines"
    assert after["line"] == "● Read(C:\\work\\data.csv)  ⎿ Read 5 lines"
    (groups,) = _js(tmp_path, (T, "workGroups", [ev, {"style": "claude", "finalText": "Read both files; here is the plan."}]))
    assert screen(groups[0]["rows"]) == ["● Read(C:\\work\\notes.txt)", "  ⎿ Read 4 lines", "● Read(C:\\work\\data.csv)", "  ⎿ Read 5 lines"]


def test_the_folded_line_follows_the_node_that_spoke_last_with_its_own_style(tmp_path):
    events = [START, {"event": "node_start", "node": "code#2"},
              {**out("tool", 1, tool="Read", target="a.md", call_id="k1"), "node": "plan"},
              {**out("tool", 2, tool="shell", target="pytest -q", call_id="k2"), "node": "code#2"}]
    (act,) = _js(tmp_path, (T, "activityOf", [events, "generic", {"code": "codex", "plan": "claude"}]))
    assert act["running"] is True and act["line"].startswith("•")                              # 펼친 인스턴스는 원형(code)의 꼴


# ── 교차 검토 5차(Codex, head b23960a0) — 터미널 화면이 아니라 줄 모형 · 사건을 한 번만 읽기 ───────────────────────────
# 줄 모형(D639 결정 12): 줄바꿈은 줄을 맺고, 캐리지 리턴은 그 줄을 새로 시작하고(CRLF 와 끝의 CR 은 그 줄을 남긴다), 백스페이스는 앞 글자 묶음
# 하나를 지우고, 커서 이동 · 지우기 CSI 는 버린다. 칸 · 열 · 커서를 세지 않는다
FAMILY = chr(0x1F468) + ZWJ + chr(0x1F469)
LINE_MODEL = [  # (입력, 그 줄) — 검토자 입력 그대로와 그 이웃
    ("Downloading 100%\r\x1b[2KDone", "Done"), ("Downloading 100%\r\x1b[KDone", "Done"), ("Downloading 100%\r\x1b[0KDone", "Done"),
    ("Downloading 100%\r\x1b[1KDone", "Done"), ("Downloading 100%\x1b[2K\rDone", "Done"),
    # 줄 머리로 가는 커서 명령은 버린다 — 지난 글과 섞어 지어내지 않고 쓴 차례대로 잇는다
    ("Downloading 100%\x1b[GDone", "Downloading 100%Done"), ("Downloading 100%\x1b[1GDone", "Downloading 100%Done"),
    ("Downloading 100%\x1b[5GDone", "Downloading 100%Done"), ("Downloading 100%\x1b[3CDone", "Downloading 100%Done"),
    ("Downloading 100%\x1b[3DDone", "Downloading 100%Done"),
    # 결합 글자 · 넓은 글자 · 탭 · ZWJ 이모지 — 칸을 세지 않는다
    ("e" + chr(0x301) + "x\rA", "A"), ("A" + chr(0x4F60) + "BC\x08\x08\x08X", "AX"), ("abc\tX\x08\x08Y", "abcY"),
    ("e" + chr(0x301) + "\x08X", "X"), ("x" + FAMILY + "\x08Y", "xY"),
    ("abc\x08\x08X", "aX"), ("progress" + "\x08" * 8 + "DONE", "DONE"), ("10%\r20%", "20%"), ("50%\r", "50%"), ("abc\r\x08X", "X"),
]


def test_the_folded_line_and_the_panel_read_text_with_the_line_model(tmp_path):
    """검토자 입력 그대로 — 한 번에 온 글(printable), 한 덩이 · 한 코드 단위씩 온 터미널 흐름(ptyLines), 접힌 줄(activityOf), 펼친 칸의 결과 줄이 모두
    같은 줄이다. `Doneloading 100%` 같은 섞인 글을 지어내지 않는다. CRLF 는 그 줄을 맺고 끝의 CR 은 그 줄을 남긴다."""
    calls = []
    for s, _ in LINE_MODEL:
        events = [START, out("tool", 1, tool="Bash", target="run", call_id="c1"), out("result", 2, call_id="c1", ok=True, text=s, lines=1)]
        calls += [(TT, "printable", [s]), (T, "ptyLines", [[s]]), (T, "ptyLines", [utf16_units(s)]), (T, "activityOf", [[START, pty(s)], "claude"]),
                  (T, "workGroups", [events, {"style": "claude"}])]
    got = _js(tmp_path, *calls, ascii=True)
    for k, (s, want) in enumerate(LINE_MODEL):
        printed, whole, units, act, groups = got[5 * k:5 * k + 5]
        panel = groups[0]["rows"][0]["lines"][0]["text"]
        assert (printed, whole["line"], units["line"], act["line"], panel) == (want,) * 5, ascii(s)
    crlf = _js(tmp_path, (TT, "printable", ["line\r\nnext\r\n"]), (T, "ptyLines", [["line\r", "\nnext\r\n"]]))
    assert crlf[0] == "line\nnext\n" and crlf[1]["lines"] == ["line", "next", ""] and crlf[1]["line"] == "next"


def test_a_string_control_left_open_after_its_inner_esc_still_shows_the_ellipsis(tmp_path):
    """끝나지 않은 문자열 제어 열이 열 안의 ESC 뒤(`stresc`)에서 끝나도 삼킨 자리를 말줄임으로 보인다. 닫힌 열 · 내용 없는 열은 말줄임이 없다."""
    got = _js(tmp_path, *[(TT, "printable", [s]) for s in ("abc\x1b]payload\x1b", "abc\x1b]payload", "abc\x1bPq#1\x1b", "abc\x1b_apc\x1b",
                                                        "abc\x1b]0;t\x1b\\", "abc\x1b]\x1b")])
    assert got == ["abc" + GAVE_UP, "abc" + GAVE_UP, "abc" + GAVE_UP, "abc" + GAVE_UP, "abc", "abc"]


# 성질 다의 낱조각 — 씻기 뒤의 글자 묶음이 정해진 것만(이웃과 묶음을 이루지 않는다). 값은 줄 모형이 보는 글자 묶음이다(벗겨지는 글자는 [])
CLUSTERS = {"ab": ["a", "b"], "x": ["x"], " ": [" "], "가나": ["가", "나"], "中": ["中"], chr(0x1F600): [chr(0x1F600)], FAMILY: [FAMILY],
            "e" + chr(0x301): ["e" + chr(0x301)], "\t": ["\t"], "done": list("done"), HIGH + "z": [chr(0xFFFD), "z"],
            chr(0x200B): [], chr(0x202E): [], chr(0xFEFF): [], chr(0x9D): [], chr(0x85): [], "\x07": [], "\x00": [],
            chr(0x1F1F0): [chr(0x1F1F0)], chr(0x1F1F7): [chr(0x1F1F7)]}           # 지역 표시 문자 — 잇달아 오면 앞에서부터 둘씩 국기 하나


def is_ri(cluster):
    return len(cluster) == 1 and 0x1F1E6 <= ord(cluster) <= 0x1F1FF


def line_model(tokens):
    """줄 모형의 참조 구현(D639 결정 12) — 줄바꿈은 줄을 맺고, 캐리지 리턴은 다음 글자가 올 때 줄을 비우고, 백스페이스는 앞 글자 묶음 하나를 지운다.
    홀로 남은 지역 표시 문자 뒤에 지역 표시 문자가 오면 둘이 국기 한 묶음이다."""
    lines, text, cr = [], [], False
    for t in tokens:
        if t == "\n":
            lines.append("".join(text))
            text, cr = [], False
        elif t == "\r":
            cr = True
        elif t == "\x08":
            if cr:
                text, cr = [], False
            if text:
                text.pop()
        elif CLUSTERS[t]:
            if cr:
                text, cr = [], False
            for cluster in CLUSTERS[t]:
                if is_ri(cluster) and text and is_ri(text[-1]):
                    text[-1] += cluster
                else:
                    text.append(cluster)
    return "\n".join([*lines, "".join(text)])


def test_property_c_text_follows_the_simple_line_model(tmp_path):
    """성질 다 — ESC 없는 아무 흐름이든 한 번에 온 글(printable)과 덩이로 나뉜 터미널 흐름(ptyLines)이 참조 줄 모형과 같은 줄을 낸다.
    캐리지 리턴 · 백스페이스 · 줄바꿈이 결합 문자 · 넓은 글자 · ZWJ 이모지 · 탭 · 벗겨지는 글자와 섞인다. 씨앗은 고정이다."""
    rng = random.Random(5552)
    pool = [*CLUSTERS, chr(0x1F1F0), chr(0x1F1F7), "\n", "\r", "\r", "\x08", "\x08", "\x08"]
    streams = [[rng.choice(pool) for _ in range(rng.randint(1, 30))] for _ in range(300)]
    calls = []
    for tokens in streams:
        units = utf16_units("".join(tokens))
        cut = sorted(rng.sample(range(len(units) + 1), 2))
        calls += [(TT, "printable", ["".join(tokens)]), (T, "ptyLines", [["".join(units[:cut[0]]), "".join(units[cut[0]:cut[1]]), "".join(units[cut[1]:])]])]
    got = _js(tmp_path, *calls, ascii=True)
    bad = []
    for k, tokens in enumerate(streams):
        want = line_model(tokens)
        cleaned = [re.sub(r"\s+", " ", line).strip() for line in want.split("\n")]
        if got[2 * k] != want or got[2 * k + 1]["lines"] != cleaned:
            bad.append((ascii("".join(tokens)), ascii(want), ascii(got[2 * k]), got[2 * k + 1]["lines"]))
    assert not bad, bad[:3]
    assert sum("\x08" in t or "\r" in t for t in streams) > 200                       # 지우기 · 새로 시작이 든 흐름이 대부분이다


def test_a_backspace_removes_exactly_one_cluster_however_long_the_line(tmp_path):
    """6차 — 백스페이스는 꼬리 창이 아니라 줄의 글자 묶음 열에서 마지막 하나를 지운다. 국기의 짝(지역 표시 문자의 홀짝)과 결합 문자가 긴 ZWJ 이모지도
    맞고, 줄이 한 번에 나눠 보는 길이(1,024 단위)보다 길어도 같다. 묶음 하나는 256 단위까지라 끝없는 결합 문자 열은 256 단위씩 지운다.
    한 번에 온 글 · 한 덩이 흐름 · 무작위로 가른 흐름이 같다."""
    def ri(n):
        return "".join(chr(0x1F1E6 + k % 26) for k in range(n))
    long_zwj = chr(0x1F468) + chr(0x301) * 70 + ZWJ + chr(0x1F469)
    cases = [("ab" + ri(33) + "\x08", "ab" + ri(32)), ("ab" + ri(32) + "\x08", "ab" + ri(30)),
             ("ab" + ri(601) + "\x08", "ab" + ri(600)), ("ab" + ri(600) + "\x08", "ab" + ri(598)),
             ("q" + long_zwj + "\x08", "q"), ("q" + "x" * 2000 + long_zwj + "\x08", "q" + "x" * 2000),
             ("e" + chr(0x301) * 300 + "\x08", "e" + chr(0x301) * 255), ("ab" + ri(33) + "\x08" * 3 + "Z", "ab" + ri(28) + "Z"),
             ("e" + chr(0x1D165) * 200 + "\x08", "e" + chr(0x1D165) * 128)]   # 256 단위 자리가 대리 쌍에 걸리면 그 쌍 뒤에서 가른다(257 단위)
    rng = random.Random(6552)
    calls = []
    for s, _ in cases:
        units = utf16_units(s)
        cuts = sorted(rng.sample(range(1, len(units)), 5))
        pieces = ["".join(units[a:b]) for a, b in zip([0, *cuts], [*cuts, len(units)])]
        calls += [(TT, "printable", [s]), (T, "ptyLines", [[s]]), (T, "ptyLines", [pieces])]
    got = _js(tmp_path, *calls, ascii=True)
    for k, (s, want) in enumerate(cases):
        assert (got[3 * k], got[3 * k + 1]["line"], got[3 * k + 2]["line"]) == (want,) * 3, ascii(s)[:80]


def test_the_give_up_mark_does_not_start_the_line_again(tmp_path):
    """6차 — 끝나지 않은 문자열 제어 열을 포기한 자리의 말줄임은 씻기가 지어낸 표지라, 캐리지 리턴 뒤에 와도 보이던 줄을 지우지 않는다. 그 뒤에 터미널이
    찍은 글자가 오면 줄 모형대로 줄을 새로 시작한다. 한 번에 온 글 · 터미널 흐름 · 접힌 줄 · 펼친 칸이 같다."""
    cut = "Building 3 of 9\r\x1b]0;title cut he"                                 # 러너가 결과를 400자에서 잘라 OSC 한가운데서 끝난 꼴
    events = [START, out("tool", 1, tool="Bash", target="make", call_id="c1"), out("result", 2, call_id="c1", ok=True, text=cut, lines=1)]
    printed, stream, act, groups, after, pending = _js(
        tmp_path, (TT, "printable", [cut]), (T, "ptyLines", [["Building 3 of 9\r\x1b]0;title\nnext"]]), (T, "activityOf", [events, "claude"]),
        (T, "workGroups", [events, {"style": "claude"}]), (TT, "printable", ["Building\r\x1b]0;t\nx\rDone"]),
        (TT, "printable", ["Building\r\x1b[" + "1" * 129 + "Done"]))
    assert printed == "Building 3 of 9" + GAVE_UP
    assert stream["lines"] == ["Building 3 of 9" + GAVE_UP, "next"]
    assert act["line"] == "● Bash(make)  ⎿ Building 3 of 9" + GAVE_UP
    assert groups[0]["rows"][0]["lines"][0]["text"] == "Building 3 of 9" + GAVE_UP
    assert after == "Building" + GAVE_UP + "\nDone"
    assert pending == "1Done"                     # 표지 뒤에도 캐리지 리턴은 기다린다 — 포기한 CSI 뒤의 글자가 줄을 새로 시작한다(7차)


def test_backspace_floods_stay_linear_and_long_lines_keep_whole_characters(tmp_path):
    """6차 — 백스페이스 홍수(끝없는 결합 문자 한 묶음 · 국기 20만 개 · 짧은 글과 지우기의 되풀이)도 한 번 앞으로만 읽는다. 터미널 흐름의 지금 줄을
    상한(끝쪽 4,096 단위)으로 자를 때 대리 쌍을 가르지 않는다 — 앞에 짝 잃은 반쪽이 남지 않는다."""
    floods = ["x" + chr(0x301) * 500_000 + "\x08" * 500_000, "".join(chr(0x1F1E6 + k % 26) for k in range(200_000)) + "\x08" * 100_000,
              ("ab" * 1000 + "\x08" * 500) * 200, "a" * 2_000_000 + "b\x08" * 200_000]           # 넷째 — 긴 한 줄에 붙이고 지우기(7차 N2)
    started = time.perf_counter()
    got = _js(tmp_path, *[(TT, "printable", [f]) for f in floods], ascii=True)
    assert time.perf_counter() - started < 10                                 # node 기동을 넣은 상한 — 줄 길이에 비례하면 분 단위다
    assert got == ["", "", "ab" * 750 * 200, "a" * 2_000_000]
    emoji = chr(0x1F600) * 5000
    units = utf16_units(emoji)
    whole, split = _js(tmp_path, (T, "ptyLines", [[emoji]]), (T, "ptyLines", [["".join(units[:4097]), "".join(units[4097:])]]), ascii=True)
    assert whole == split and chr(0xFFFD) not in whole["line"] and set(whole["line"]) == {chr(0x1F600)}


KSSA = chr(0x915) + chr(0x94D) + chr(0x937)                          # 데바나가리 결합 क्ष — 글자 묶음 하나, 세 단위


def test_cluster_counting_never_splits_a_surrogate_pair_at_a_window_or_cap_edge(tmp_path):
    """7차 N1 — 묶음을 세는 1,024 단위 조각의 끝이나 줄 상한 자르기가 대리 쌍 한가운데에 걸려도 묶음을 가르지 않는다. 앞쪽 반이 홀로 선 글자로 읽히면
    그 앞 경계가 잘못 굳어, 홀수 정렬의 국기가 반쪽이 되고 뒤의 짝이 밀렸다(피부색 · ZWJ 이모지도). 접힌 줄과 줄 상한 경계도 같다. 짝수 정렬은 대조군이다."""
    flag = chr(0x1F1E6) + chr(0x1F1E7)
    thumb = chr(0x1F44D) + chr(0x1F3FD)
    family = chr(0x1F468) + ZWJ + chr(0x1F469)
    cases = [("a" + flag * 300 + "\x08", "a" + flag * 299), ("a" * 1021 + flag + "\x08", "a" * 1021), ("a" * 1020 + family + "\x08", "a" * 1020),
             ("a" * 1021 + thumb + "\x08", "a" * 1021), ("a" * 1022 + flag + "\x08", "a" * 1022)]
    ri = [chr(0x1F1E6 + k % 26) for k in range(2100)]
    edges = [(T, "ptyLines", [["a" * 8190 + flag + "\x08"]]), (T, "ptyLines", [["a" * 8189 + flag + "\x08"]]),
             (T, "activityOf", [[START, pty("x" * 1021 + thumb), pty("\x08" * 1022 + "Done")], "claude"]),
             (T, "activityOf", [[START, pty("a" + flag * 300), pty("\x08" * 301 + "Done")], "claude"]),
             (T, "ptyLines", [["a" * 4096 + "".join(ri) + "\x08"]]),
             (T, "ptyLines", [["a" * 4096 + KSSA * 1400 + "\x08" * 1400 + "x"]]), (T, "ptyLines", [["a" * 4096 + KSSA * 1400 + "\x08" * 1399 + "x"]])]
    got = _js(tmp_path, *[(TT, "printable", [s]) for s, _ in cases], *[(T, "ptyLines", [[s]]) for s, _ in cases], *edges, ascii=True)
    n = len(cases)
    for k, (s, want) in enumerate(cases):
        assert (got[k], got[n + k]["line"]) == (want, want), ascii(s)[-40:]
    odd, even, thumbs, flags, paired, piece, kept = got[2 * n:]
    assert odd["line"] == "a" * 4093 and even["line"] == "a" * 4092      # 줄 상한(끝쪽 4,096 단위)이 국기 한가운데를 자른다 · 대조군
    assert thumbs["line"] == "Done" and flags["line"] == "Done"
    # 상한이 지역 표시 문자 줄의 첫 국기 한가운데를 자른다 — 남은 홀로 선 하나 뒤로도 짝은 원래 줄의 홀짝을 따르므로 백스페이스는 마지막 국기 하나를 지운다
    assert paired["line"] == "".join(ri[1:2098])
    # 8차 F1 — 상한이 데바나가리 결합(क्ष)의 첫 글자 뒤를 자른다. 남은 조각(비라마 + ष)은 글이 붙기 전까지 한 묶음이라 백스페이스가 통째로 지운다
    assert piece["line"] == "x" and kept["line"] == KSSA[1:] + "x"


LINE_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const lib = process.argv[2]
const { printable } = await import(pathToFileURL(`${lib}/terminalText.js`).href)
const { ptyLines } = await import(pathToFileURL(`${lib}/cliTranscript.js`).href)
let seed = Number(process.argv[3])
// mulberry32 — 32비트 정수 곱(Math.imul)이라 배정밀도에서 자리를 잃지 않는다(8차 F2)
const rnd = () => {
  seed = (seed + 0x6d2b79f5) >>> 0
  let t = Math.imul(seed ^ (seed >>> 15), seed | 1)
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296
}
const pick = (xs) => xs[Math.floor(rnd() * xs.length)]
const SEG = new Intl.Segmenter(undefined, { granularity: 'grapheme' })
const MAX = 256
const isLow = (c) => c >= 0xdc00 && c <= 0xdfff
const cp = (n) => String.fromCodePoint(n)
const letters = (n) => Array.from({ length: n }, () => pick('abcdefghij')).join('')
// 참조 줄 모형 — 코드 포인트마다 붙이고 그때마다 마지막 머리부터 묶음을 다시 센다(늦게 세기 · 1,024 조각 · 조각 목록 없이). 묶음이 256 단위를
// 넘으면 그 자리에서 가르고 거기서 다시 센다. 줄 상한은 글자 하나씩 읽을 때와 같은 자리(2·cap+1 단위)에서 끝쪽 cap 을 남긴다
function reference(stream, cap) {
  const lines = []
  let text = ''
  let starts = []
  let cr = false
  const recount = () => {
    let pos = starts.length ? starts.pop() : 0
    while (pos < text.length) {
      const offs = Array.from(SEG.segment(text.slice(pos)), (x) => pos + x.index)
      let next = text.length
      for (let k = 0; k < offs.length; k++) {
        const until = k + 1 < offs.length ? offs[k + 1] : text.length
        starts.push(offs[k])
        if (until - offs[k] > MAX) {
          next = offs[k] + MAX + (isLow(text.charCodeAt(offs[k] + MAX)) ? 1 : 0)
          break
        }
      }
      pos = next
    }
  }
  for (const ch of stream) {
    if (ch === '\n') { lines.push(text); text = ''; starts = []; cr = false; continue }
    if (ch === '\r') { cr = true; continue }
    if (cr) { text = ''; starts = []; cr = false }
    if (ch === '\b') { text = text.slice(0, starts.pop() ?? 0); continue }
    text += ch
    recount()
    if (text.length > 2 * cap) {
      let cut = cap + 1
      if (isLow(text.charCodeAt(cut))) cut += 1
      text = text.slice(cut)
      starts = [0, ...starts.filter((k) => k > cut).map((k) => k - cut)]
    }
  }
  return [...lines, text]
}
const TOKENS = [() => letters(pick([1, 2, 3, 50, 700, 1021, 1022, 1023])), () => cp(0x1F1E6 + Math.floor(rnd() * 26)), () => cp(0x1F1F0) + cp(0x1F1F7),
  () => cp(0x1F44D) + cp(0x1F3FB + Math.floor(rnd() * 5)), () => cp(0x1F468) + '\u200d' + cp(0x1F469) + '\u200d' + cp(0x1F467),
  () => 'e' + '\u0301'.repeat(1 + Math.floor(rnd() * 40)), () => 'e' + '\u0301'.repeat(300), () => '한', () => '\u1100\u1161\u11a8',
  () => '\u0915\u094d\u0937', () => '\u0915\u093f', () => cp(0x1F3F4) + cp(0xE0067) + cp(0xE0062) + cp(0xE007F),
  () => '\b'.repeat(1 + Math.floor(rnd() * 5)), () => '\b'.repeat(60), () => '\r', () => '\n',
  () => Array.from({ length: 1 + Math.floor(rnd() * 900) }, () => cp(0x1F1E6 + Math.floor(rnd() * 26))).join('')]
const WEIGHTS = [6, 3, 3, 2, 2, 2, 1, 2, 2, 2, 2, 1, 6, 1, 1, 1, 2]
const BAG = WEIGHTS.flatMap((w, k) => Array(w).fill(k))
const stream = () => {
  const target = 2000 + Math.floor(rnd() * 16000)
  let s = ''
  while (s.length < target) s += TOKENS[pick(BAG)]()
  return s
}
// 터미널 흐름의 줄은 접힌 줄이 쓰는 꼴로 정리돼 나온다(공백을 펴고, 보이는 글자가 없으면 빈 줄) — 참조 줄도 같이 정리한다
const clean = (line) => {
  const t = line.replace(/\s+/g, ' ').trim()
  return /^[\s\p{Cf}\p{M}]*$/u.test(t) ? '' : t
}
const bad = []
const seen = new Set()
let compared = 0
for (let n = 0; n < 40; n++) {
  const s = stream()
  seen.add(s)
  const units = s.length
  const cuts = Array.from({ length: 12 }, () => 1 + Math.floor(rnd() * (units - 1))).sort((a, b) => a - b)
  const chunks = [0, ...cuts].map((a, k) => s.slice(a, k < cuts.length ? cuts[k] : units))
  const whole = reference(s, Infinity).join('\n')
  const capped = reference(s, 4096)
  compared += 2
  if (printable(s) !== whole) bad.push({ n, how: 'printable', len: units })
  if (JSON.stringify(ptyLines(chunks).lines) !== JSON.stringify(capped.map(clean))) bad.push({ n, how: 'ptyLines', len: units })
}
process.stdout.write(JSON.stringify({ compared, bad, distinct: seen.size }))
"""


def test_property_d_long_lines_match_a_reference_that_recounts_every_character(tmp_path):
    """성질 라(7차) — 긴 줄(2천~1만 8천 단위)에서도 한 번에 온 글(printable)과 무작위로 가른 터미널 흐름(ptyLines, 줄 상한 4,096)이, 코드 포인트마다
    붙이고 그때마다 마지막 머리부터 묶음을 다시 세는 참조 모형과 같다. 낱조각은 홀짝이 섞인 길이의 글 · 국기와 홀로 선 지역 표시 문자 · 피부색 · ZWJ 가족 ·
    결합 문자(256 단위를 넘는 것 포함) · 한글 음절과 자모 · 데바나가리 결합 · 태그 문자 국기 · 백스페이스 무리 · 캐리지 리턴 · 줄바꿈이다. 씨앗은 고정이다."""
    node = _node()
    runner = tmp_path / "lines.mjs"
    runner.write_text(LINE_RUNNER, encoding="utf-8")
    for seed in (7552, 8552):
        proc = subprocess.run([node, str(runner), LIB.as_posix(), str(seed)], capture_output=True, text=True, encoding="utf-8", timeout=180)
        assert proc.returncode == 0, proc.stderr[-2000:]
        result = json.loads(proc.stdout)
        assert not result["bad"], result["bad"][:3]
        assert result["compared"] == 80 and result["distinct"] == 40              # 흐름 40개가 모두 다르다 — 난수기가 같은 고리를 돌지 않는다


def test_the_folded_line_follows_a_terminal_stream_only_while_it_is_the_latest_output(tmp_path):
    """터미널 조각 뒤에 도구가 오면 접힌 줄은 그 도구이고, 다시 조각이 오면 터미널 줄이다(실행의 마지막 출력이 고른다)."""
    term = [START, pty("Building 3 of 9\r\n")]
    tool = [*term, out("tool", 2, tool="Read", target="a.md", call_id="c1"), out("result", 3, call_id="c1", ok=True, text="x", lines=1)]
    back = [*tool, pty("Building 4 of 9\r\n")]
    got = _js(tmp_path, *[(T, "activityOf", [ev, "claude"]) for ev in (term, tool, back)])
    assert [g["line"] for g in got] == ["Building 3 of 9", "● Read(a.md)  ⎿ Read 1 line", "Building 4 of 9"]


READ_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(`${process.argv[2]}/cliTranscript.js`).href)
let seed = Number(process.argv[3])
// mulberry32 — 32비트 정수 곱(Math.imul)이라 배정밀도에서 자리를 잃지 않는다(8차 F2: 옛 선형 합동식은 곱이 2^53 을 넘어 같은 고리를 돌았다)
const rnd = () => {
  seed = (seed + 0x6d2b79f5) >>> 0
  let t = Math.imul(seed ^ (seed >>> 15), seed | 1)
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296
}
const pick = (xs) => xs[Math.floor(rnd() * xs.length)]
const NODES = ['a', 'b', 'c#2', 'old']
const PTY = ['Downloading 1', '0%\r\x1b[2K', 'Done\n', 'abc\b', '\x1b]0;t', 'itle\x07', 'x\r\n', '\x1b[3', '1m', 'e\u0301\b', '\ud83d', '\ude00 ok']
let ids = 0
let open = []
let legacy = -1                                                  // 이 자리 전까지 노드 old 는 옛 서버처럼 node_progress 만 낸다
function event(k, step) {
  const node = pick(NODES)
  const iteration = rnd() < 0.8 ? 1 : 2
  const ts = rnd() < 0.9 ? new Date(Date.UTC(2026, 10, 14) + k * 100).toISOString() : undefined
  const r = rnd()
  if (r < 0.12) return { event: pick(['node_start', 'node_end', 'node_state']), node, iteration, state: pick(['running', 'waiting']), ts }
  if (r < 0.13) return { event: 'run_end', ts }
  // 옛 서버 구간 뒤에도 가끔 node_progress 를 겹쳐 낸다 — node_output 이 있는 노드의 것은 버려야 한다
  const base = { event: node === 'old' && (step < legacy || rnd() < 0.15) ? 'node_progress' : 'node_output', node, iteration, ts }
  const kind = pick(['tool', 'tool', 'write', 'result', 'result', 'think', 'think', 'say', 'text', 'status', 'pty', 'pty'])
  if (kind === 'tool' || kind === 'write') {
    const id = rnd() < 0.7 ? `c${++ids}` : ''
    if (id) open.push(id)
    return { ...base, kind, tool: pick(['Bash', 'Read', 'Edit', 'mcp__s__t', 'Grep']), target: pick(['npm test', 'a.md', 'src/x.js', '']), call_id: id || undefined }
  }
  if (kind === 'result') {
    const id = rnd() < 0.85 && open.length ? open.splice(Math.floor(rnd() * open.length), 1)[0] : rnd() < 0.6 ? '' : `orphan${k}`
    return { ...base, kind, call_id: id || undefined, ok: pick([true, false, undefined]), text: pick(['ok', 'a\nb\nc\nd\ne', '10%\r20%', '']), lines: pick([1, 5, undefined]) }
  }
  if (kind === 'pty') return { ...base, kind, text: pick(PTY) }
  return { ...base, kind, text: pick(['', 'Plan **this**', 'words ', '\u202eflip', 'line\nnext']) }
}
const fresh = (xs) => JSON.parse(JSON.stringify(xs))
const reads = (evs) => JSON.stringify([m.activityOf(evs, 'claude', { b: 'codex' }), m.workGroups(evs, { live: true, style: 'grok', styles: { a: 'codex' } }),
  m.workGroups(evs, { style: 'codex', finalText: 'words ' }), m.transcriptRounds(evs), m.transcriptOf(evs)])
let compared = 0
const bad = []
const check = (evs, how) => {
  compared += 1
  const got = reads(evs)
  if (got !== reads(fresh(evs)) && bad.length < 3) bad.push({ how, n: evs.length, events: fresh(evs) })
}
for (let run = 0; run < 40; run++) {
  let evs = []
  const kept = []
  open = []
  legacy = rnd() < 0.5 ? Math.floor(rnd() * 40) : -1
  for (let step = 0; step < 40; step++) {
    const batch = Array.from({ length: 1 + Math.floor(rnd() * 4) }, (_, j) => event(step * 10 + j, step))
    evs = evs.concat(batch)                                      // useRun 처럼 — 앞 사건 객체는 그대로 두고 새 목록
    check(evs, 'append')
    if (rnd() < 0.3) check(evs.filter((e) => e.node === pick(NODES)), 'filtered')
    if (rnd() < 0.15 && kept.length) check(pick(kept), 'older')
    if (rnd() < 0.1 && evs.length > 2) {
      evs = [...evs.slice(0, -2), ...fresh(evs.slice(-2))]       // mergeRunEvents 처럼 — 뒤 사건이 새 객체로 바뀐다
      check(evs, 'replaced')
    }
    kept.push(evs)
  }
}
process.stdout.write(JSON.stringify({ compared, bad }))
"""


def test_a_resumed_reading_matches_reading_the_whole_turn_again(tmp_path):
    """사건을 한 번만 읽기(5차 P3) — 앞 사건 객체를 그대로 둔 채 이어 붙인 목록을 이어 읽은 결과가, 같은 사건을 새 객체로 처음부터 읽은 결과와 같다.
    여러 노드 · 회차 · 수명 사건 · 옛 node_progress(뒤에 같은 노드의 node_output 이 오면 처음부터 다시 읽는다) · id 없는 결과 · 터미널 조각 ·
    run 끝, 노드 패널의 거른 목록, 지난 목록을 다시 읽기, 뒤 사건이 새 객체로 바뀐 목록. 씨앗은 고정이다."""
    node = _node()
    runner = tmp_path / "read.mjs"
    runner.write_text(READ_RUNNER, encoding="utf-8")
    for seed in (5552, 6552):
        proc = subprocess.run([node, str(runner), LIB.as_posix(), str(seed)], capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 0, proc.stderr[-2000:]
        result = json.loads(proc.stdout)
        assert not result["bad"], json.dumps(result["bad"][0], ensure_ascii=True)[:3000]
        assert result["compared"] > 1800                                             # 잰 비교의 수 — 시험이 비지 않았다


COST_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(`${process.argv[2]}/cliTranscript.js`).href)
const ts = (k) => new Date(Date.UTC(2026, 10, 14) + k * 10).toISOString()
const KINDS = [
  (k) => ({ kind: 'tool', tool: 'Bash', target: `echo step-${k}`, call_id: `c${k}` }),
  (k) => ({ kind: 'result', call_id: `c${k - 1}`, ok: true, text: `line one of ${k}\nline two\nline three`, lines: 3, exit_code: 0 }),
  (k) => ({ kind: 'think', text: `Thinking about step ${k}, then the next one.` }),
  (k) => ({ kind: 'say', text: `Some words ${k}. ` }),
  (k) => ({ kind: 'status', text: `Status ${k}` }),
]
const event = (k) => ({ event: 'node_output', node: 'agent', iteration: 1, ts: ts(k), ...KINDS[k % 5](k) })
const median = (xs) => xs.sort((a, b) => a - b)[Math.floor(xs.length / 2)]
const out = {}
for (const [name, read] of [['activity', (e) => m.activityOf(e, 'claude')], ['groups', (e) => m.workGroups(e, { live: true, style: 'claude' })]]) {
  let evs = [{ event: 'node_start', node: 'agent', iteration: 1, ts: ts(0) }]
  for (let k = 1; k <= 50000; k++) evs.push(event(k))
  let t = performance.now()
  read(evs)
  const first = performance.now() - t
  const updates = []
  for (let r = 1; r <= 15; r++) {
    evs = evs.concat([event(50000 + r)])
    t = performance.now()
    read(evs)
    updates.push(performance.now() - t)
  }
  out[name] = { first, update: median(updates) }
}
process.stdout.write(JSON.stringify(out))
"""


def test_one_more_event_does_not_reread_the_whole_turn(tmp_path):
    """갱신 비용(5차 P3) — 사건 5만 개의 턴에 사건 하나를 더한 뒤의 읽기가 처음 읽기보다 훨씬 싸다(접힌 줄 · 펼친 칸 둘 다). 처음 읽기는 기록 전체를
    읽고, 갱신은 새 사건만 읽는다. 기계마다 속도가 달라 절대 시간이 아니라 같은 실행 안의 비로 잰다 — 비는 넉넉히 잡았다(실측은 PR 본문의 표)."""
    node = _node()
    runner = tmp_path / "cost.mjs"
    runner.write_text(COST_RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB.as_posix()], capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    cost = json.loads(proc.stdout)
    assert cost["activity"]["update"] * 50 < cost["activity"]["first"], cost
    assert cost["groups"]["update"] * 5 < cost["groups"]["first"], cost


def test_the_new_files_keep_the_repo_text_rules():
    """en dash(U+2013) 금지 · 줄 끝 LF — 이 묶음이 새로 쓴 파일이 지킨다. 읽은 파일 수와 글자 수의 하한을 먼저 잰다."""
    tests = REPO_ROOT / "frontend" / "tests"
    # Chat 의 답 칸(components/chat/CliTranscript.jsx · TurnWork.jsx · TurnStatus.jsx)과 그 스펙은 Nabla 의 Chat 화면과 함께 걷었다(D654) - 남는 것은 순수 모듈과
    # 그것을 쓰는 노드 기록 칸이다
    files = [LIB / T, LIB / "terminalText.js", LIB / "runNavigation.js", REPO_ROOT / "frontend" / "src" / "components" / "NodeTranscript.jsx"]
    en_dash = chr(0x2013)
    total = 0
    for path in files:
        raw = path.read_bytes()
        total += len(raw)
        assert b"\r\n" not in raw, f"{path.name}: CRLF"
        assert en_dash not in raw.decode("utf-8"), f"{path.name}: en-dash"
    assert len(files) == 4 and total > 20_000
