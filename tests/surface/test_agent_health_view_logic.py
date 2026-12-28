"""설치 · 갱신 창의 순수 판정(D519 · D526) — `frontend/src/lib/agentSetup.js` · `measureCap.js` 를 node 로 불러 잰다.

설치 창은 서버가 준 문장(`offer`)을 그대로 보이고, 끝난 뒤의 한 줄은 종료 코드와 전후의 `--version` 만으로 정한다.
Chat 의 답 아래 고칠 단추(`chatFix.js`)와 그 과금 창의 늦은 읽기 거르개(`latestRequest.js`)는 Nabla 의 Chat 화면과 함께 걷었다(D654).
그 단추의 창이 닫히면 Agent Hub 의 등록 직후 점검이 다시 재게 하던 신호(`agentStatusSignal.js`)도 보내는 쪽이 사라져 걷었다.
측정 창에 올릴 행은 목록의 행에서 카탈로그의 계산 칸만 뺀 것이고, 창은 종량 API 행에만 연다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
SETUP = LIB / "agentSetup.js"
MEASURE = LIB / "measureCap.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [calls_path] = process.argv.slice(2)
const calls = JSON.parse(readFileSync(calls_path, 'utf8'))
const mods = {}
const out = []
for (const [mod, fn, args] of calls) {
  mods[mod] ??= await import(pathToFileURL(mod).href)
  out.push(mods[mod][fn](...args) ?? null)
}
process.stdout.write(JSON.stringify(out))
"""


def _js(tmp_path, *calls):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    runner = tmp_path / "runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[str(m), fn, args] for m, fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


OFFER = {"harness_id": "codex", "name": "Codex", "install": "npm install -g @openai/codex", "update": "codex update", "guide": "https://x.invalid"}


# ── 설치 · 갱신 창 ──────────────────────────────────────────────────────────
def test_the_window_shows_the_servers_sentence_for_the_action_or_nothing(tmp_path):
    out = _js(tmp_path,
              (SETUP, "commandOf", [OFFER, "install"]), (SETUP, "commandOf", [OFFER, "update"]),
              (SETUP, "commandOf", [{**OFFER, "update": None}, "update"]), (SETUP, "commandOf", [{**OFFER, "update": "  "}, "update"]),
              (SETUP, "commandOf", [OFFER, "delete"]), (SETUP, "commandOf", [None, "install"]),
              (SETUP, "setupTitle", ["install", "Codex"]), (SETUP, "setupTitle", ["update", "Codex"]), (SETUP, "setupTitle", ["update", ""]))
    assert out == ["npm install -g @openai/codex", "codex update", None, None, None, None,
                   "Install Codex", "Update Codex", "Update this agent"]


def test_only_exit_code_0_is_a_success_and_the_versions_say_what_changed(tmp_path):
    out = _js(tmp_path,
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": 0, "before": "0.165.0", "after": "0.170.0", "name": "Codex"}]),
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": 0, "before": "0.165.0", "after": "0.165.0", "name": "Codex"}]),
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": 0, "name": "Codex"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 0, "after": "1.2.3", "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 0, "installed": True, "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 3, "after": "1.2.3", "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": None, "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": "0", "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": 0, "after": "0.170.0", "name": "Codex"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 0, "installed": False, "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 0, "name": "Devin"}]),
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": None, "before": "0.165.0", "after": "0.170.0", "name": "Codex"}]),
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": None, "before": "0.165.0", "after": "0.165.0", "name": "Codex"}]))
    assert out[0] == {"tone": "ok", "text": "Updated Codex: 0.165.0 → 0.170.0"}
    # 0 으로 끝났어도 판이 그대로면 최신을 확인한 것이 아니다 — Kimi 의 skip · 손으로 갱신하라는 안내도 0 으로 끝난다(PR #284 리뷰)
    assert out[1] == {"tone": "mut", "text": "Codex is still 0.165.0"}
    assert out[2] == {"tone": "mut", "text": "Couldn't confirm the update"}
    assert out[3] == {"tone": "ok", "text": "Devin 1.2.3 is installed"}
    assert out[4] == {"tone": "ok", "text": "Devin is installed"}
    assert out[5] == {"tone": "err", "text": "Couldn't install Devin"}  # 종료 코드는 줄에 없다
    assert out[6] == out[7] == out[10] == {"tone": "mut", "text": "Couldn't confirm the install"}   # 종료 코드도 판도 모르면 성공이라 하지 않는다(문자열 "0" 도 모르는 것이다)
    assert out[8] == {"tone": "mut", "text": "Codex is 0.170.0"}        # 앞의 판을 몰랐다
    assert out[9] == {"tone": "mut", "text": "Nabla can't find Devin yet"}
    assert out[11:] == out[:2]                                          # 세션을 잃어 종료 코드를 몰라도 다시 읽은 판이 말한다
    assert [o["tone"] for o in out].count("ok") == 4                    # 성공은 판이 바뀐 갱신과 다시 찾은 설치뿐이다
    for o in out:
        assert "!" not in o["text"] and "Please" not in o["text"]


def test_a_switch_is_done_only_when_the_new_program_answers(tmp_path):
    """갈아타기(D862) - 앞뒤의 판은 옮겨 갈 CLI 의 것이다. 명령이 0 으로 끝난 것만으로는 됐다고 하지 않는다."""
    offer = {**OFFER, "switch": "cursor-agent update --channel grok"}
    said = [{"exitCode": 0, "after": "2.0.25"}, {"exitCode": 0, "before": "1.0.116", "after": "2.0.25"}, {"exitCode": 0, "before": "1.0.116", "after": "1.0.116"},
            {"exitCode": 0, "installed": True}, {"exitCode": 0, "installed": False}, {"exitCode": 1, "after": "2.0.25"}, {"exitCode": None, "after": "2.0.25"}]
    out = _js(tmp_path, (SETUP, "commandOf", [offer, "switch"]), (SETUP, "commandOf", [OFFER, "switch"]), (SETUP, "setupTitle", ["switch", "Grok Build"]),
              *[(SETUP, "setupOutcome", [{"action": "switch", "name": "Grok Build", **facts}]) for facts in said])
    ready = {"tone": "ok", "text": "Grok Build 2.0.25 is ready"}
    assert out == [offer["switch"], None, "Switch to Grok Build", ready, ready, {"tone": "mut", "text": "Grok Build is still 1.0.116"},
                   {"tone": "mut", "text": "Couldn't confirm the switch"}, {"tone": "mut", "text": "Nabla can't find Grok Build yet"},
                   {"tone": "err", "text": "Couldn't switch to Grok Build"}, ready]


def test_a_nameless_outcome_reads_as_a_sentence(tmp_path):
    out = _js(tmp_path,
              (SETUP, "setupOutcome", [{"action": "update", "exitCode": 0, "before": "1", "after": "1"}]),
              (SETUP, "setupOutcome", [{"action": "install", "exitCode": 0, "installed": False}]))
    assert [o["text"] for o in out] == ["The agent is still 1", "Nabla can't find the agent yet"]


# ── 측정 창 ──
def test_the_measurement_entry_drops_only_catalog_fields_and_follows_the_agents_model(tmp_path):
    """목록의 행은 카탈로그가 채운 `catalog` · `endpoint` 를 들고 있어 그대로 보내면 연결 시험의 검증이 거절한다 — 그 둘만 뺀다(D526).
    비용 짝의 모델이 채팅과 같아야 측정 행이 그 채팅에 맞으므로, 에이전트가 고른 서브모델이 행의 목록에 있으면 그것을 잰다."""
    row = {"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat", "model": "deepseek-flash", "api_key_env": "DEEPSEEK_API_KEY"},
           "submodels": ["deepseek-flash", "deepseek-v4-pro"], "catalog": {"combos": {}}, "endpoint": {"base_url": "https://x.invalid"}, "pricing": {"x": 1}}
    cli = {"id": "grok", "interface": "cli", "command": "grok"}
    ours = {"id": "dsh-acp", "interface": "cli", "command": "dsh", "acp": {"family": "dsh"}, "cli_model": "d/flash", "submodels": ["d/flash", "d/pro"], "catalog": {"combos": {}}}
    agent = {"id": "deepseek-v4-flash", "engine": {"model_id": "deepseek-api", "submodel": "deepseek-flash"}}
    out = _js(tmp_path,
              (MEASURE, "measureEntry", [agent, [cli, row]]),
              (MEASURE, "measureEntry", [{**agent, "engine": {"model_id": "deepseek-api", "submodel": "deepseek-v4-pro"}}, {"models": [row]}]),
              (MEASURE, "measureEntry", [{**agent, "engine": {"model_id": "deepseek-api", "submodel": "not-listed"}}, [row]]),
              (MEASURE, "measureEntry", [{"engine": {"model_id": "grok"}}, [cli]]),
              (MEASURE, "measureEntry", [{"engine": {"model_id": "gone"}}, [row]]),
              (MEASURE, "measureEntry", [None, None]),
              (MEASURE, "measureEntry", [agent, [row], "deepseek-v4-pro-max"]),
              (MEASURE, "measureEntry", [agent, [row], "  "]),
              (MEASURE, "measurable", [{"agent_id": "x", "measure": [{"model": "d/flash", "name": None, "measured": True}]}]), (MEASURE, "measurable", [{"agent_id": "x", "measure": []}]),
              (MEASURE, "measurable", [{"agent_id": "x", "billing": {"class": "metered", "basis": "api_row"}}]), (MEASURE, "measurable", [None]),
              *((MEASURE, "measureEntry", [{"engine": {"model_id": "dsh-acp", **chosen}}, [ours], wanted])
                for chosen, wanted in (({}, None), ({"submodel": "d/pro"}, None), ({"submodel": "d/pro"}, "d/flash"), ({"submodel": "gone"}, None))))
    assert "catalog" not in out[0] and "endpoint" not in out[0]
    assert out[0]["pricing"] == {"x": 1} and out[0]["api"]["model"] == "deepseek-flash" and out[0]["id"] == "deepseek-api"
    assert out[1]["api"]["model"] == "deepseek-v4-pro" and out[1]["api"]["api_key_env"] == "DEEPSEEK_API_KEY"
    assert out[2]["api"]["model"] == "deepseek-flash"                     # 행이 모르는 서브모델로 바꾸지 않는다
    assert out[3:6] == [None, None, None]
    assert out[6]["api"]["model"] == "deepseek-v4-pro-max"                # 거절된 턴의 비용 짝 모델은 행의 목록에 없어도 그대로 잰다(서버가 그 행으로 계산한 이름이다)
    assert out[7]["api"]["model"] == "deepseek-flash"                     # 빈 값은 없는 것과 같다
    assert out[8:12] == [True, False, False, False]                       # 서버가 잴 모델을 싣지 않은 행에는 누름 없는 시험도 보내지 않는다(구독 · 로컬이면 서버가 곧바로 부른다)
    # 제 프로그램으로 도는 에이전트(DeepSeek, D880)의 모델은 `cli_model` 자리에 간다 - 목록이 고른 모델이 에이전트의 것보다 먼저다
    assert [entry["cli_model"] for entry in out[12:]] == ["d/flash", "d/pro", "d/flash", "d/flash"]
    assert all("catalog" not in entry and entry["acp"] == {"family": "dsh"} for entry in out[12:])


MEASURE_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [mod] = process.argv.slice(2)
const { openMeasurement } = await import(pathToFileURL(mod).href)
const row = { id: 'chips-api', interface: 'api', submodels: ['chips-1'], catalog: { combos: {} }, api: { format: 'openai_compat', model: 'chips-1' } }
const agent = { id: 'a', engine: { model_id: 'chips-api', submodel: 'chips-1' } }
const metered = { agents: [{ agent_id: 'a', measure: [{ model: 'chips-1', name: null, measured: false }] }] }
const fake = (agents, first) => {
  const calls = []
  return { calls, api: { spendAgents: async () => agents, rosterAgent: async () => agent, models: async () => [row],
    probeModel: async (entry) => { calls.push(entry); return first } } }
}
const win = { cost: { mode: 'measure' } }
const out = {}
{ const f = fake(metered, win); let live = true
  const p = openMeasurement({ api: f.api, agentId: 'a', alive: () => live }); live = false
  out.closed = { result: await p, posts: f.calls.length } }
{ const f = fake(metered, win)
  const r = await openMeasurement({ api: f.api, agentId: 'a', model: 'chips-pro' })
  out.open = { phase: r.phase, posts: f.calls.length, model: f.calls[0].api.model, catalog: 'catalog' in f.calls[0] } }
{ const f = fake({ agents: [{ agent_id: 'a', billing: { class: 'subscription', basis: 'declared' }, measure: [] }] }, win)
  const r = await openMeasurement({ api: f.api, agentId: 'a' })
  out.notMetered = { phase: r.phase, posts: f.calls.length } }
{ const f = fake(metered, { cost: { mode: 'general' } })
  out.already = (await openMeasurement({ api: f.api, agentId: 'a' })).phase }
{ const f = fake(metered, { ok: false, error: 'boom' })
  out.error = (await openMeasurement({ api: f.api, agentId: 'a' })).err.line }
process.stdout.write(JSON.stringify(out))
"""


def test_the_measurement_window_sends_nothing_once_closed_and_measures_the_refused_model(tmp_path):
    """PR #294 리뷰 P2 둘 — 정리된 창(StrictMode 의 첫 effect · 닫힌 창)은 누름 없는 시험도 보내지 않고, 열린 창은 거절된 턴의 모델을 한 번 잰다."""
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다")
    runner = tmp_path / "measure.mjs"
    runner.write_text(MEASURE_RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MEASURE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert out["closed"] == {"result": None, "posts": 0}
    assert out["open"] == {"phase": "window", "posts": 1, "model": "chips-pro", "catalog": False}
    assert out["notMetered"] == {"phase": "note", "posts": 0}
    assert out["already"] == "note" and out["error"] == "boom"
