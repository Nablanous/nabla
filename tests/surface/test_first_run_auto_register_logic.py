"""앱이 열릴 때의 자동 등록(D498) 오케스트레이션 - `frontend/src/features/first-run/autoRegister.js` 를 node 로 불러 가짜 `api` 를 꽂고 잰다.

잠그는 것: ① 순서 - 등록 수 읽기 → adopt-all → 들인 것이 있을 때만 다시 읽기. 알림은 두 갈래다: 토스트(이미 에이전트가 있거나 등록 수를 모를 때)는 응답 즉시 - 다시 읽기도 상태 읽기도 기다리지 않고,
첫 실행 안내(등록이 0 이던 뿌리)는 들인 편의 상태를 읽고 다시 읽기가 끝난 뒤에 선다. ② 앱 수명당 한 번(거듭 시작해도 같은 약속, deps 는 한 번씩만).
③ 조용한 실패 - 어느 단계가 던져도 약속은 풀리고 안내도 오류도 없다. ④ `looking` 은 await 앞에서 서고 다시 읽기 뒤에 끝난다(Chat 의 빈 화면이 번쩍이지 않게). 첫 창은 그 앞의 `adopted` 를 읽는다.
⑤ 신뢰 규칙(D110 · D151) - `adopt()` 는 인자 없이 불리고(`confirm` 을 못 보낸다) 진짜 훅도 인자 없이 `api.adoptAllAgents()` 를 부른다. ⑥ 늦은 상태 응답이 안내를 가두지 않는다.
판정 그 자체(`noticeFor` · 문구)는 `test_first_run_notice_logic.py` 의 몫이다. 시험마다 `createAutoRegister` 로 새 저장소를 만들므로 서로 새지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

FIRST_RUN = REPO_ROOT / "frontend" / "src" / "features" / "first-run"
MODULE = FIRST_RUN / "autoRegister.js"
HOOK = FIRST_RUN / "useAutoRegister.js"
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다

# 시나리오(JSON)를 가짜 deps 로 풀어 한 번 돌리고 로그 · 상태 순서를 낸다.
#   roster · adopt · refresh - 값 또는 'throw'(refresh 는 'slow' 도 - 80ms 뒤에 끝난다).  statuses - id → 값 | null | 'throw' | 'hang'.  statusWaitMs - 기다림 상한(짧게).
#   dismiss - 참이면 끝난 뒤 닫기를 두 번 부른다.  startTwice - 거듭 시작해 같은 약속인지 본다.  throwingListener - 안내가 서면 던지는 구독자를 하나 더 둔다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, scenarioPath] = process.argv.slice(2)
const { createAutoRegister } = await import(pathToFileURL(modPath).href)
const sc = JSON.parse(readFileSync(scenarioPath, 'utf8'))
const log = []
let flow = null
let firstRootAtAdopt = 'unset'
const boom = () => { throw new Error('boom') }
const deps = {
  readRoster: async () => { log.push('readRoster'); if (sc.roster === 'throw') boom(); return sc.roster },
  adopt: async (...args) => {
    log.push(args.length ? 'adopt:with-args' : 'adopt')
    firstRootAtAdopt = flow.getState().firstRoot
    if (sc.adopt === 'throw') boom()
    return sc.adopt
  },
  refresh: async () => {
    log.push('refresh')
    if (sc.refresh === 'throw') boom()
    if (sc.refresh === 'slow') await new Promise((resolve) => setTimeout(resolve, 80))
  },
  readStatus: (id) => {
    log.push('status:' + id)
    const s = (sc.statuses || {})[id]
    if (s === 'throw') return Promise.reject(new Error('boom'))
    if (s === 'hang') return new Promise(() => {})
    return Promise.resolve(s === undefined ? null : s)
  },
  statusWaitMs: sc.statusWaitMs ?? 40,
}
flow = createAutoRegister(deps)
const dropThrowing = sc.throwingListener ? flow.subscribe(() => { if (flow.getState().notice) throw new Error('listener boom') }) : () => {}
const seen = []
let calls = 0
const unsubscribe = flow.subscribe(() => { calls += 1; const s = flow.getState(); seen.push({ looking: s.looking, adopted: s.adopted, notice: s.notice ? s.notice.kind : null, dismissed: s.dismissed, settledSeq: s.settledSeq, firstRoot: s.firstRoot }) })
const first = flow.start()
const initial = flow.getState()
const second = sc.startTwice ? flow.start() : first
await first
const result = { log, same: first === second, initialLooking: initial.looking, final: flow.getState(), seen, firstRootAtAdopt }
dropThrowing()                       // 러너 자신의 뒤 호출(dismiss)이 던지는 구독자에 걸리지 않게 - 흐름이 끝난 뒤에 뗀다
if (sc.dismiss) {
  const before = calls
  flow.dismiss(); flow.dismiss()
  result.afterDismiss = flow.getState()
  result.dismissNotifications = calls - before
}
unsubscribe()
const beforeUnsub = calls
flow.dismiss()
result.notifiedAfterUnsubscribe = calls - beforeUnsub
process.stdout.write(JSON.stringify(result))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(tmp_path, **scenario):
    runner = tmp_path / "auto-register.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "scenario.json"
    data.write_text(json.dumps(scenario, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _agent(id_, name=None, model=None):
    return {"id": id_, "name": name or id_, "engine": {"model_id": model or id_}}


THREE = [_agent("claude", "Claude Code"), _agent("codex", "Codex"), _agent("kimi", "Kimi")]


# ── 첫 실행: 등록이 0 이던 뿌리 ─────────────────────────────────────────────────────────

def test_an_empty_root_reads_before_adopting_rereads_then_reads_the_added_statuses_and_ends_with_a_notice(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "skipped": [], "errors": [], "disabled_models": ["kimi"]},
               statuses={"claude": {"logged_in": True}, "codex": None, "kimi": {"logged_in": False}})
    log = out["log"]
    assert log[:3] == ["readRoster", "adopt", "refresh"]                           # 순서: 등록 수 → 들이기 → 다시 읽기
    assert sorted(log[3:]) == ["status:claude", "status:codex", "status:kimi"]      # 들인 편 전부, 다시 읽은 뒤에만
    assert log.count("adopt") == 1 and "adopt:with-args" not in log               # 인자 없이 한 번 - confirm 을 못 보낸다
    notice = out["final"]["notice"]
    assert notice["kind"] == "notice"                                             # 등록이 0 이던 뿌리
    assert [a["id"] for a in notice["added"]] == ["claude", "codex", "kimi"]
    assert [a["id"] for a in notice["needsSignIn"]] == ["kimi"]                    # false 만 막힘 - null 은 모름
    assert [a["id"] for a in notice["needsReview"]] == ["kimi"]                    # 꺼진 채 들어온 선언
    assert out["final"]["looking"] is False and out["final"]["dismissed"] is False


def test_looking_stands_before_the_first_await_and_ends_after_the_reread_then_the_notice_arrives(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, statuses={"claude": {"logged_in": True}})
    assert out["initialLooking"] is True                                          # start() 의 첫 await 앞에서 이미 서 있다
    assert out["seen"][0]["looking"] is True
    assert [(s["looking"], s["adopted"], s["notice"], s["settledSeq"], s["firstRoot"]) for s in out["seen"]] == [
        (True, False, None, 0, None), (True, False, None, 0, True), (True, True, None, 0, True),      # 들인 것은 다시 읽기 앞에서 알린다
        (False, True, None, 1, True), (False, True, "notice", 1, True)]


def test_a_root_that_already_has_agents_gets_a_toast_and_an_unknown_count_is_never_called_a_first_run(tmp_path):
    known = _run(tmp_path, roster=[_agent("claude"), _agent("codex")], adopt={"added": [_agent("gemini", "Gemini CLI")], "disabled_models": []})
    assert known["final"]["notice"]["kind"] == "toast"
    unknown = _run(tmp_path, roster="throw", adopt={"added": [_agent("gemini", "Gemini CLI")], "disabled_models": []})
    assert unknown["log"][:2] == ["readRoster", "adopt"]                          # 등록 수를 못 읽어도 들이기는 한다
    assert unknown["final"]["notice"]["kind"] == "toast"                          # 첫 실행이라고 단정하지 않는다


def test_a_toast_is_told_at_once_and_never_waits_for_the_reread_or_reads_a_status(tmp_path):
    # 이 PC 에서는 다시 읽기가 모델 가용성을 새로 재느라 수 초 걸리고 토스트는 6초 뒤 닫힌다 - 응답만으로 정해지는 토스트가 그것을 기다리면 놓친다(roster-trust 스펙이 처음 잡았다)
    out = _run(tmp_path, roster=[_agent("claude")], adopt={"added": [_agent("gemini", "Gemini CLI")], "disabled_models": []}, refresh="slow")
    assert [(s["looking"], s["notice"], s["settledSeq"], s["firstRoot"]) for s in out["seen"]] == [
        (True, None, 0, None), (True, None, 0, False), (True, None, 0, False), (True, "toast", 0, False), (False, "toast", 1, False)]
    assert not any(entry.startswith("status:") for entry in out["log"])           # 토스트에는 로그인 줄이 없다 - 상태를 읽을 까닭이 없다


def test_the_first_run_notice_waits_for_the_reread_so_the_cards_are_there_when_it_appears(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, refresh="slow", statuses={"kimi": {"logged_in": False}})
    assert [(s["looking"], s["notice"], s["settledSeq"], s["firstRoot"]) for s in out["seen"]] == [
        (True, None, 0, None), (True, None, 0, True), (True, None, 0, True), (False, None, 1, True), (False, "notice", 1, True)]
    assert [a["id"] for a in out["final"]["notice"]["needsSignIn"]] == ["kimi"]


def test_the_built_in_design_assistant_is_never_counted(tmp_path):
    only_del = _run(tmp_path, roster=[], adopt={"added": [{"id": "del", "name": "Del", "platform_agent": True}], "disabled_models": []})
    assert only_del["final"]["notice"] is None and "refresh" not in only_del["log"]
    counted = _run(tmp_path, roster=[{"id": "del", "platform_agent": True}], adopt={"added": THREE, "disabled_models": []})
    assert counted["final"]["notice"]["kind"] == "notice"                         # Del 만 있는 로스터는 비어 있는 것과 같다


@pytest.mark.parametrize(("roster", "first_root"), [
    pytest.param([], True, id="empty"),
    pytest.param([{"id": "del", "platform_agent": True}], True, id="only-the-design-assistant"),
    pytest.param([_agent("claude")], False, id="has-agents"),
    pytest.param("throw", False, id="count-unreadable"),
])
def test_first_root_is_told_before_adopting_so_the_first_run_window_can_open_while_the_search_runs(tmp_path, roster, first_root):
    out = _run(tmp_path, roster=roster, adopt={"added": [], "disabled_models": []})
    assert out["firstRootAtAdopt"] is first_root
    assert out["final"]["firstRoot"] is first_root


# ── 말할 것이 없을 때와 실패 ────────────────────────────────────────────────────────────

def test_nothing_added_says_nothing_rereads_nothing_and_reads_no_status(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": [], "skipped": [{"id": "claude", "status": "in_roster"}], "errors": [], "disabled_models": []})
    assert out["log"] == ["readRoster", "adopt"]                                  # 들인 것이 없으면 다시 읽지도 상태를 읽지도 않는다
    assert out["final"]["notice"] is None and out["final"]["looking"] is False
    assert out["final"]["settledSeq"] == 0                                        # 들인 것이 없으면 번호도 그대로 - Agents 탭이 스캔 · Setup 을 되풀이해 읽지 않는다


@pytest.mark.parametrize("scenario", [
    {"roster": [], "adopt": "throw"},                                             # 서버가 거절했다 - 조용히
    {"roster": "throw", "adopt": "throw"},                                        # 서버가 내려갔다
    {"roster": [], "adopt": None},                                                # 모양이 틀린 응답
    {"roster": [], "adopt": {"added": "claude"}},
])
def test_a_failed_or_odd_adopt_never_raises_and_never_leaves_the_app_looking(tmp_path, scenario):
    out = _run(tmp_path, **scenario)                                              # 러너가 끝까지 도는 것(= 약속이 거절되지 않았다)부터가 단언이다
    assert out["final"]["notice"] is None
    assert out["final"]["looking"] is False and out["final"]["settledSeq"] == 0   # 무엇이 들어왔는지 모르면 읽을 근거가 없다 - 번호도 그대로
    assert "refresh" not in out["log"] and not any(e.startswith("status:") for e in out["log"])


def test_a_subscriber_that_throws_never_rejects_the_flow_or_leaves_the_app_looking(tmp_path):
    # 구독자(화면의 한 곳)가 던져도 앱이 열릴 때 도는 일은 거절되지 않는다 - 처리되지 않은 거절도, 영원히 남는 `Looking for agents` 도 없다(본문 전체를 감싼 가드가 잰다)
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, throwingListener=True)
    assert out["final"]["looking"] is False and out["final"]["notice"]["kind"] == "notice"       # 상태는 구독자보다 먼저 바뀌어 있다
    toast = _run(tmp_path, roster=[_agent("claude")], adopt={"added": [_agent("gemini")], "disabled_models": []}, throwingListener=True, refresh="slow")
    assert toast["final"]["looking"] is False and toast["final"]["settledSeq"] == 1             # 토스트가 던진 뒤에도 다시 읽기를 기다려 찾는 중이 끝난다


def test_a_failed_reread_still_ends_looking_and_still_builds_the_notice(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, refresh="throw")
    assert out["final"]["notice"]["kind"] == "notice" and out["final"]["looking"] is False
    assert out["final"]["settledSeq"] == 1                                        # 다시 읽기가 실패해도 서버는 바뀌었다 - 탭의 스캔 표는 다시 읽는다


def test_a_failing_or_hanging_status_read_is_unknown_not_blocked_and_never_holds_the_notice(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, statusWaitMs=40,
               statuses={"claude": "throw", "codex": "hang", "kimi": {"logged_in": False}})
    notice = out["final"]["notice"]
    assert notice["kind"] == "notice"                                             # 늦은 응답을 기다리느라 안내가 갇히지 않는다
    assert [a["id"] for a in notice["needsSignIn"]] == ["kimi"]                    # 읽은 것만으로 정한다 - 던진 것 · 멈춘 것은 모름


# ── 한 번 · 닫기 ────────────────────────────────────────────────────────────────────────

def test_starting_twice_is_one_run_with_one_of_each_call(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, startTwice=True)
    assert out["same"] is True                                                    # StrictMode 의 이중 효과 · 창 안의 여러 마운트
    assert out["log"].count("readRoster") == 1 and out["log"].count("adopt") == 1 and out["log"].count("refresh") == 1


def test_dismiss_is_idempotent_notifies_once_and_unsubscribed_listeners_hear_nothing(tmp_path):
    out = _run(tmp_path, roster=[], adopt={"added": THREE, "disabled_models": []}, dismiss=True)
    assert out["afterDismiss"]["dismissed"] is True and out["afterDismiss"]["notice"]["kind"] == "notice"
    assert out["dismissNotifications"] == 1                                       # 두 번 닫아도 한 번만 알린다
    assert out["notifiedAfterUnsubscribe"] == 0


# ── 소스 규칙 ───────────────────────────────────────────────────────────────────────────

def test_the_real_hook_calls_adopt_all_without_arguments_so_confirm_can_never_go_out():
    text = HOOK.read_text(encoding="utf-8")
    assert len(text) > 200                                                        # 빈 입력을 조용히 통과시키지 않는다
    assert re.search(r"adoptAllAgents\(\s*\)", text), "adopt-all 은 인자 없이 불려야 한다 - 자동 길은 confirm 을 보내지 않는다(D110 · D151)"
    assert not re.search(r"adoptAllAgents\(\s*[^)\s]", text)


def test_the_orchestration_module_imports_only_the_pure_notice_module_and_has_no_en_dash():
    text = MODULE.read_text(encoding="utf-8")
    assert len(text) > 200
    imports = re.findall(r"^import .* from '([^']+)'", text, re.M)
    assert imports == ["./notice.js"]                                             # React · api · 공용 저장소를 모른다 - 그래서 node 가 부른다
    for path in (MODULE, HOOK):
        assert EN_DASH not in path.read_text(encoding="utf-8"), f"{path.name} 에 en dash 가 있다"
