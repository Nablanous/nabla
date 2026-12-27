from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

FIRST_RUN = REPO_ROOT / "frontend" / "src" / "features" / "first-run"
MODULE = FIRST_RUN / "firstRunWindow.js"
EN_DASH = chr(0x2013)

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, scenarioPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const sc = JSON.parse(readFileSync(scenarioPath, 'utf8'))
let reads = 0
const saves = []
const win = mod.createFirstRunWindow({
  readRecord: async () => { reads += 1; if (sc.record === 'throw') throw new Error('boom'); return sc.record },
  saveRecord: async (state) => { saves.push(state); if (sc.save === 'throw') throw new Error('boom') },
})
if (sc.throwingListener) win.subscribe(() => { throw new Error('listener boom') })
let notified = 0
win.subscribe(() => { notified += 1 })
const steps = []
for (const op of sc.ops) {
  const [name, arg] = op.split(':')
  let returned = null
  if (name === 'auto') returned = await win.autoOpen({ firstRoot: arg === 'true' })
  else win[name]()
  await new Promise((resolve) => setTimeout(resolve, 0))
  steps.push({ op, returned, state: win.getState() })
}
const pure = {
  shouldAutoOpen: sc.decide ? sc.decide.map((c) => mod.shouldAutoOpen(c)) : [],
  reduceUnknown: mod.reduce(mod.CLOSED, { type: 'teleport' }) === mod.CLOSED,
  recordForClosed: mod.recordFor(mod.CLOSED, { type: 'done' }),
  headlines: (sc.headlines || []).map((c) => mod.headline(c)),
}
process.stdout.write(JSON.stringify({ steps, reads, saves, notified, pure }))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(tmp_path, *, record, ops, save="ok", throwing_listener=False, decide=None, headlines=None):
    scenario = {"record": record, "ops": ops, "save": save, "throwingListener": throwing_listener, "decide": decide, "headlines": headlines}
    runner = tmp_path / "first-run-window.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "scenario.json"
    data.write_text(json.dumps(scenario, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


NEW = {"state": "new", "at": None, "auto_open": True}


def _opened(out):
    return [s["state"]["open"] for s in out["steps"]]


def test_a_fresh_root_asks_the_record_once_and_opens(tmp_path):
    out = _run(tmp_path, record=NEW, ops=["auto:true", "auto:true"])
    assert out["reads"] == 1
    assert [s["returned"] for s in out["steps"]] == [True, False]
    assert _opened(out) == [True, True]
    assert out["saves"] == []


def test_a_root_that_already_had_agents_never_reads_the_record_or_opens(tmp_path):
    out = _run(tmp_path, record=NEW, ops=["auto:false", "auto:false"])
    assert out["reads"] == 0 and out["saves"] == []
    assert _opened(out) == [False, False]


@pytest.mark.parametrize("record", [
    pytest.param("throw", id="unreadable"),
    pytest.param({"state": "completed", "at": "2026-12-01T00:00:00Z", "auto_open": False}, id="completed"),
    pytest.param({"state": "skipped", "at": "2026-12-01T00:00:00Z", "auto_open": False}, id="skipped"),
    pytest.param({"state": "new", "at": None, "auto_open": False}, id="used-before"),
    pytest.param(None, id="no-answer"),
])
def test_no_window_when_the_record_does_not_ask_for_one(tmp_path, record):
    out = _run(tmp_path, record=record, ops=["auto:true", "auto:true"])
    assert out["reads"] == 1
    assert _opened(out) == [False, False]
    assert out["saves"] == []


def test_auto_open_needs_both_a_fresh_root_and_a_record_that_asks(tmp_path):
    cases = [
        {"firstRoot": True, "record": NEW},
        {"firstRoot": False, "record": NEW},
        {"firstRoot": None, "record": NEW},
        {"firstRoot": True, "record": None},
        {"firstRoot": True, "record": {"auto_open": "yes"}},
    ]
    out = _run(tmp_path, record=NEW, ops=[], decide=cases)
    assert out["pure"]["shouldAutoOpen"] == [True, False, False, False, False]
    assert out["pure"]["reduceUnknown"] is True
    assert out["pure"]["recordForClosed"] is None


@pytest.mark.parametrize("ops,saved", [
    pytest.param(["auto:true", "done", "done"], "completed", id="start"),
    pytest.param(["auto:true", "skip", "skip"], "skipped", id="skip"),
])
def test_leaving_records_the_choice_once_and_closes(tmp_path, ops, saved):
    out = _run(tmp_path, record=NEW, ops=ops)
    assert _opened(out) == [True, False, False]
    assert out["saves"] == [saved]
    assert out["notified"] == 2


def test_a_failed_write_still_closes_and_never_throws(tmp_path):
    out = _run(tmp_path, record=NEW, save="throw", ops=["auto:true", "done"])
    assert _opened(out)[-1] is False
    assert out["saves"] == ["completed"]


def test_settings_reopens_it_and_writes_only_what_the_person_picks(tmp_path):
    out = _run(tmp_path, record=NEW, ops=["open", "open", "skip", "open", "done"])
    assert _opened(out) == [True, True, False, True, False]
    assert out["saves"] == ["skipped", "completed"]
    assert out["reads"] == 0


def test_a_window_opened_from_settings_is_not_reopened_by_the_late_auto_check(tmp_path):
    out = _run(tmp_path, record=NEW, ops=["open", "auto:true"])
    assert [s["returned"] for s in out["steps"]] == [None, False]
    assert _opened(out) == [True, True]


def test_a_closed_window_ignores_done_and_skip(tmp_path):
    out = _run(tmp_path, record=NEW, ops=["done", "skip"])
    assert _opened(out) == [False, False]
    assert out["saves"] == [] and out["notified"] == 0


def test_a_subscriber_that_throws_never_breaks_the_window(tmp_path):
    out = _run(tmp_path, record=NEW, throwing_listener=True, ops=["auto:true", "done"])
    assert _opened(out)[-1] is False and out["saves"] == ["completed"]


def test_the_headline_says_what_is_left_and_never_asks_for_a_sign_in_it_is_still_checking(tmp_path):
    cases = {
        "searching": ({}, ["Welcome to Nabla.", "Finding your agents."]),
        "checking sign-in": ({"settled": True, "checking": True, "found": 2}, ["Welcome to Nabla.", "Finding your agents."]),
        "none connected": ({"settled": True, "found": 2}, ["Welcome to Nabla.", "Connect an agent to start."]),
        "none installed": ({"settled": True}, ["Welcome to Nabla.", "Install an agent to start."]),
        "one ready while others are checked": ({"checking": True, "found": 2, "ready": 1}, ["Welcome to Nabla.", "1 agent ready."]),
        "all answered": ({"settled": True, "found": 3, "ready": 2, "finished": True}, ["You're set.", "2 agents ready."]),
        "only another computer": ({"settled": True, "finished": True}, ["You're set.", "Add agents any time in Agent Hub."]),
    }
    out = _run(tmp_path, record=NEW, ops=[], headlines=[given for given, _ in cases.values()])
    assert dict(zip(cases, out["pure"]["headlines"])) == {name: said for name, (_, said) in cases.items()}


def test_what_waits_for_the_guide_goes_on_once_it_is_known_whether_it_opens(tmp_path):
    """앱을 켠 초대 링크(D780)는 안내가 먼저 설지 정해질 때까지 기다린다 - 안내가 뜬 뒤에 알리고, 끝내 모르면 정한 시간 뒤에 간다."""
    runner = tmp_path / "decided.mjs"
    runner.write_text(f"""
import {{ createFirstRunWindow }} from {json.dumps(MODULE.as_uri())}
const make = (readRecord) => createFirstRunWindow({{ readRecord, saveRecord: async () => {{}} }})
const settles = async (win, act, ms = 60000) => {{
  let done = false
  const waiting = win.decided(ms).then(() => {{ done = win.getState().open ? 'open' : 'closed' }})
  await new Promise((r) => setTimeout(r, 0))
  const before = done
  await act(win)
  await Promise.race([waiting, new Promise((r) => setTimeout(r, 40))])
  return [before, done]
}}
const NEW = {{ state: 'new', at: null, auto_open: true }}
process.stdout.write(JSON.stringify({{
  old: await settles(make(async () => NEW), (w) => w.autoOpen({{ firstRoot: false }})),
  unknown: await settles(make(async () => NEW), (w) => w.autoOpen({{ firstRoot: null }})),
  fresh: await settles(make(async () => NEW), (w) => w.autoOpen({{ firstRoot: true }})),
  done: await settles(make(async () => ({{ state: 'completed', at: 'x', auto_open: false }})), (w) => w.autoOpen({{ firstRoot: true }})),
  unread: await settles(make(async () => {{ throw new Error('x') }}), (w) => w.autoOpen({{ firstRoot: true }})),
  late: await settles(make(async () => NEW), async () => {{}}, 10),
}}))
process.exit(0)
""", encoding="utf-8")
    done = subprocess.run([_node(), str(runner)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"old": [False, "closed"], "unknown": [False, False], "fresh": [False, "open"], "done": [False, "closed"],
                                       "unread": [False, "closed"], "late": [False, "closed"]}


def test_the_state_machine_is_pure_and_the_first_run_files_have_no_en_dash():
    text = MODULE.read_text(encoding="utf-8")
    assert len(text) > 200
    assert re.findall(r"^import .* from '([^']+)'", text, re.M) == []
    for path in sorted(FIRST_RUN.iterdir()):
        if path.suffix in {".js", ".jsx"}:
            assert EN_DASH not in path.read_text(encoding="utf-8"), f"{path.name} 에 en dash 가 있다"
