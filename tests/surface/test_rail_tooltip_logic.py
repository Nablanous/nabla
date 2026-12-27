"""레일 툴팁의 열고 닫는 판정과 자리 계산 - `frontend/src/lib/railTooltip.js` 를 node 로 불러 잰다(AF1, app-frame PRD §4.4 · §4.6).

레일(48px 아이콘 줄)의 모든 항목이 툴팁 상태 하나를 나눠 본다. 모듈은 순수라 시계도 타이머도 없다 - 러너가 (시각, 사건) 쌍을 차례로 먹여
단계마다 상태 · "받은 객체 그대로였는가" · `nextWake` 를 JSON 으로 돌려받고, 시험이 그 값을 읽는다. 러너는 상태를 **얼려서** 먹인다:
모듈이 받은 상태를 고치면 ES 모듈(strict)이 던져 러너가 죽고 시험이 빨개진다.

## 무엇을 잠그는가

- **열기**: 포인터가 항목에 300ms 머물러야 열린다(299 는 아니고 300 은 열린다). 앱을 연 직후의 첫 호버도 차갑다 - `lastClosed` 의 처음 값은
  0 이 아니라 null 이다(0 이면 `performance.now()` 가 500 미만인 첫 호버가 따뜻하게 읽혀 300ms 를 건너뛴다). 다른 툴팁이 닫힌 지 500ms 안이면
  바로 열리는데 경계는 엄격한 `<` 다(499 는 따뜻, 500 · 501 은 차갑다). 툴팁이 보이는 채로 옆 항목으로 옮기면 지연 없이 바뀐다.
  보이는 키보드 포커스(`:focus-visible`)는 즉시 열고, 마우스로 생긴 포커스는 열지 않는다.
- **닫기**: 포인터가 항목과 툴팁 둘 다에서 떠난 뒤 100ms(툴팁 위로 옮겨 가도 남는다 - WCAG 1.4.13), 포커스가 떠남은 즉시.
  Esc · 누름 · 창 스크롤 / 크기 바뀜 / 창 포커스 잃음은 접고, 접은 항목은 포인터와 포커스가 모두 떠나기 전에는 다시 안 뜬다.
  레일 팝오버가 열려 있는 동안은 어떤 툴팁도 안 뜬다.
- **시각**: 늦게 깨어난 타이머가 사건 뒤로 밀리지 않는다(만기 정리가 사건보다 먼저 돈다). 닫힌 시각은 깨어난 시각이 아니라 예약 시각이다.
- **같은 참조**: 아무것도 안 바뀐 사건은 받은 객체를 그대로 돌려준다(`useSyncExternalStore` 가 다시 그리지 않게). 받은 상태는 고치지 않는다.
- **자리**: 툴팁은 항목 오른쪽 레일 밖 6px(항목 [8, 40] 이면 left 54), 팝오버는 8px(56). 창 가장자리 8px 안으로 당기고, 오른쪽 끝에서는
  왼쪽으로 뒤집고, 팝오버는 트리거의 아래 끝에 맞춰 위로 자라며 창보다 크면 `maxHeight` 로 줄인다.
- **순수성**: 모듈은 React · DOM · 시계 · 타이머를 import 하지도 부르지도 않는다(Babel 로 코드만 읽는다 - 주석 속 낱말은 걸리지 않는다).
- **무작위 걸음**: 고정 시드로 만든 사건 열을 먹여 상태 칸 사이의 불변식(보이면 열기 예약이 없다, 접힌 항목이 다시 보이지 않는다 ...)과
  "예약 시각에 깨우면 정확히 그 일이 일어난다" 를 잰다.

양성 대조(러너가 빈 손으로 돌아오지 않았다)와 음성 대조(고장 낸 사본은 잡는다)를 함께 둔다.
node 가 없는 기계에서는 skip 이고 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 이면 실패다(`test_choice_nav_logic.py` 와 같다).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
MODULE = FRONTEND / "src" / "lib" / "railTooltip.js"

EXPORTS = sorted(["OPEN_DELAY", "WARM_MS", "CLOSE_DELAY", "RAIL_PAD", "TOOLTIP_GAP", "POPOVER_GAP", "EDGE",
                  "initialTooltipState", "tooltipStep", "nextWake", "placeBeside", "placePopover", "pinEdge"])
EDGE = 8
RAIL_GAP = 8 + 6        # RAIL_PAD + TOOLTIP_GAP
POPOVER_OFFSET = 8 + 8  # RAIL_PAD + POPOVER_GAP

EMPTY = {"shown": None, "hover": None, "tip": False, "focus": None, "pending": None, "closeAt": None,
         "lastClosed": None, "held": None, "blocked": False}

# 함수를 이름으로 부르고 값은 JSON 으로 돌려받는다($exports · $fresh 는 모듈 모양을 묻는 가짜 호출).
CALLS_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const run = ([name, args]) => {
  if (name === '$exports') return Object.keys(mod).sort()
  if (name === '$fresh') return mod.initialTooltipState() !== mod.initialTooltipState()
  const value = mod[name]
  return typeof value === 'function' ? value(...args) : value
}
process.stdout.write(JSON.stringify(calls.map((call) => run(call) ?? null)))
"""

# 사례마다 (시각, 사건) 쌍을 차례로 먹인다. 상태는 얼린다 - 모듈이 받은 상태를 고치면 strict 모드가 던진다.
PLAY_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, casesPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const cases = JSON.parse(readFileSync(casesPath, 'utf8'))
const freeze = (o) => {
  if (o && typeof o === 'object' && !Object.isFrozen(o)) { Object.freeze(o); Object.values(o).forEach(freeze) }
  return o
}
const play = ({ init, steps }) => {
  let state = freeze({ ...mod.initialTooltipState(), ...(init || {}) })
  return steps.map(([now, event]) => {
    const next = mod.tooltipStep(state, event, now)
    const same = next === state
    state = freeze(next)
    return { state, same, wake: mod.nextWake(state), frozen: Object.isFrozen(state) }
  })
}
process.stdout.write(JSON.stringify(cases.map(play)))
"""

# 고정 시드의 무작위 사건 열 - 타이머는 제때 깨우는 쪽(70%)과 건너뛰는 쪽을 섞어 흉내 낸다. 단계마다 불변식을 재고 위반을 모아 돌려준다.
FUZZ_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [modPath, seedsJson, stepsJson] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const seeds = JSON.parse(seedsJson)
const STEPS = Number(stepsJson)
const IDS = ['a', 'b', 'c']
const DTS = [0, 1, 5, 20, 50, 99, 100, 101, 250, 299, 300, 301, 499, 500, 501, 800, 2000]
const freeze = (o) => {
  if (o && typeof o === 'object' && !Object.isFrozen(o)) { Object.freeze(o); Object.values(o).forEach(freeze) }
  return o
}
const rng = (seed) => {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
const json = (x) => JSON.stringify(x)
const violations = []
const kinds = new Set()
let violationCount = 0
const cover = { steps: 0, openedOnTick: 0, openedOnEvent: 0, swapped: 0, closedOnTick: 0, closedOnEvent: 0, held: 0, blocked: 0, tip: 0, sameRef: 0, newRef: 0 }

function check(seed, prev, event, now, next) {
  const bad = (what) => {
    kinds.add(what)
    violationCount += 1
    if (violations.length < 6) violations.push({ seed, step: cover.steps, what, event, now, prev: json(prev), next: json(next) })
  }
  const n = next
  if (n.shown !== null && n.pending !== null) bad('shown with pending')
  if (n.shown === null && n.closeAt !== null) bad('closeAt without shown')
  if (n.blocked && (n.shown !== null || n.pending !== null || n.closeAt !== null)) bad('blocked but active')
  const isHeld = (id) => n.held !== null && n.held.includes(id)
  if (n.held !== null && (n.held.length === 0 || n.held.some((id) => id !== n.hover && id !== n.focus))) bad('stale held')
  if (n.shown !== null && isHeld(n.shown)) bad('held item is shown')
  if (n.pending !== null && !((n.pending.id === n.hover || n.pending.id === n.focus) && !isHeld(n.pending.id))) bad('pending without a holder')
  if (n.tip && n.shown === null) bad('tip without shown')
  // 이웃으로 바뀌는 걸음은 닫힘을 거치지 않는다 - 닫힌 시각이 안 움직이고 닫기 예약도 안 남는다(덮개가 이어진다, PRD §4.4)
  const closedBefore = prev.closeAt !== null && prev.closeAt <= now          // 예약 시각이 이미 지났다 - 늦은 타이머 탓에 옛 툴팁은 이 걸음 앞에서 이미 닫혔다
  // `remove` 는 예외다 - 사라진 항목의 카드는 항목과 함께 사라졌으니 닫힘을 거치는 것이 맞고, 포커스 항목이 이어받을 수 있다
  if (prev.shown !== null && n.shown !== null && prev.shown !== n.shown && !closedBefore && event.type !== 'remove' && (n.lastClosed !== prev.lastClosed || n.closeAt !== null)) bad('swap passed through a close')
  if (n.shown !== null && n.closeAt === null && !(n.hover === n.shown || n.tip || n.focus === n.shown)) bad('visible with no holder and no close reservation')
  if (!n.blocked && n.shown === null && n.pending === null) {
    for (const id of [n.hover, n.focus]) if (id !== null && !isHeld(id)) bad('holder with nothing shown or pending')
  }
  if (n.closeAt !== null && !(n.closeAt > now)) bad('closeAt not in the future')
  if (n.pending !== null && !(n.pending.at > now)) bad('pending not in the future')
  if (n.lastClosed !== null && !(n.lastClosed <= now)) bad('lastClosed in the future')
  if (prev.lastClosed !== null && (n.lastClosed === null || n.lastClosed < prev.lastClosed)) bad('lastClosed went back')
  if (n !== prev && json(n) === json(prev)) bad('new object for an unchanged state')
  if (json(mod.tooltipStep(prev, event, now)) !== json(n)) bad('not deterministic')
  if (mod.tooltipStep(n, { type: 'tick' }, now) !== n) bad('not settled at its own time')
  const wake = mod.nextWake(n)
  if (wake !== (n.pending ? n.pending.at : n.closeAt)) bad('nextWake disagrees with the reservations')
  if (wake !== null) {
    if (mod.tooltipStep(n, { type: 'tick' }, wake - 1) !== n) bad('woke before the wake time')
    const due = mod.tooltipStep(n, { type: 'tick' }, wake)
    if (due === n) bad('nothing happened at the wake time')
    else if (n.pending ? due.shown !== n.pending.id : (due.shown !== null || due.lastClosed !== n.closeAt)) bad('wrong transition at the wake time')
  }
  switch (event && event.type) {
    case 'pointerenter': if (n.hover !== event.id || n.tip !== false) bad('pointerenter'); break
    case 'pointerleave': if (n.hover !== (prev.hover === event.id ? null : prev.hover)) bad('pointerleave'); break
    case 'focus': if (n.focus !== (event.visible === true ? event.id : prev.focus)) bad('focus'); break
    case 'blur': if (n.focus !== (prev.focus === event.id ? null : prev.focus)) bad('blur'); break
    case 'dismiss': if (n.hover !== null || n.tip !== false || n.shown !== null || n.pending !== null) bad('dismiss'); break
    case 'popover': if (n.blocked !== event.open || (event.open && n.shown !== null)) bad('popover'); break
    case 'remove':
      if (n.hover === event.id || n.focus === event.id || n.shown === event.id || (n.pending !== null && n.pending.id === event.id)
        || (n.held !== null && n.held.includes(event.id))) bad('remove')
      break
    default: break
  }
  cover.steps += 1
  if (n === prev) cover.sameRef += 1
  else cover.newRef += 1
  const tick = event.type === 'tick'
  if (prev.shown === null && n.shown !== null) cover[tick ? 'openedOnTick' : 'openedOnEvent'] += 1
  if (prev.shown !== null && n.shown !== null && prev.shown !== n.shown) cover.swapped += 1
  if (prev.shown !== null && n.shown === null) cover[tick ? 'closedOnTick' : 'closedOnEvent'] += 1
  if (n.held !== null) cover.held += 1
  if (n.blocked) cover.blocked += 1
  if (n.tip) cover.tip += 1
}

for (const seed of seeds) {
  const rnd = rng(seed)
  const pick = (list) => list[Math.floor(rnd() * list.length)]
  const randomEvent = () => {
    const r = rnd()
    const id = pick(IDS)
    if (r < 0.22) return { type: 'pointerenter', id }
    if (r < 0.40) return { type: 'pointerleave', id }
    if (r < 0.46) return { type: 'tipenter' }
    if (r < 0.52) return { type: 'tipleave' }
    if (r < 0.60) return { type: 'focus', id, visible: rnd() < 0.7 }
    if (r < 0.68) return { type: 'blur', id }
    if (r < 0.74) return { type: 'escape' }
    if (r < 0.80) return { type: 'press', id }
    if (r < 0.84) return { type: 'dismiss' }
    if (r < 0.87) return { type: 'popover', open: rnd() < 0.25 }
    if (r < 0.90) return { type: 'tick' }
    if (r < 0.94) return { type: 'remove', id }
    return { type: 'noise' }
  }
  let state = freeze(mod.initialTooltipState())
  let now = 0
  const feed = (event) => {
    const prev = state
    const next = mod.tooltipStep(prev, event, now)
    state = freeze(next)
    check(seed, prev, event, now, next)
  }
  for (let i = 0; i < STEPS; i += 1) {
    const target = now + pick(DTS)
    const wake = mod.nextWake(state)
    if (wake !== null && wake <= target && rnd() < 0.7) {
      now = wake
      feed({ type: 'tick' })
    }
    now = target
    feed(randomEvent())
  }
}
process.stdout.write(JSON.stringify({ violationCount, kinds: [...kinds].sort(), violations, cover }))
"""

# 코드만 읽는다(Babel 이 주석을 걷는다) - import · 동적 import · 시계 / 타이머 / DOM / React 전역 · Math.random 과 내보낸 이름.
PURITY_SCANNER = r"""
const fs = require('fs')
const [frontend, target] = process.argv.slice(2)
const req = (m) => require(require.resolve(m, { paths: [frontend] }))
const parser = req('@babel/parser')
const traverse = req('@babel/traverse').default
const FORBIDDEN = new Set(['Date', 'performance', 'setTimeout', 'setInterval', 'clearTimeout', 'clearInterval', 'requestAnimationFrame',
  'cancelAnimationFrame', 'queueMicrotask', 'window', 'document', 'navigator', 'globalThis', 'self', 'localStorage', 'sessionStorage',
  'React', 'process', 'crypto', 'require'])
const ast = parser.parse(fs.readFileSync(target, 'utf8'), { sourceType: 'module', plugins: ['jsx'] })
const out = { imports: [], dynamicImports: 0, globals: [], random: 0, exported: [], statements: ast.program.body.length }
traverse(ast, {
  enter(p) { if (p.node.type === 'Import' || p.node.type === 'ImportExpression') out.dynamicImports += 1 },
  ImportDeclaration(p) { out.imports.push(p.node.source.value) },
  ReferencedIdentifier(p) {
    const name = p.node.name
    if (FORBIDDEN.has(name) && !p.scope.hasBinding(name, true)) out.globals.push(name)
  },
  MemberExpression(p) {
    const { object, property, computed } = p.node
    const named = !computed && property.type === 'Identifier' && property.name === 'random'
    const quoted = computed && property.type === 'StringLiteral' && property.value === 'random'
    if (object.type === 'Identifier' && object.name === 'Math' && (named || quoted)) out.random += 1
  },
  ExportNamedDeclaration(p) {
    const d = p.node.declaration
    if (d && d.id) out.exported.push(d.id.name)
    if (d && d.declarations) for (const x of d.declarations) out.exported.push(x.id.name)
    for (const s of p.node.specifiers || []) out.exported.push(s.exported.name)
  },
})
out.exported.sort()
process.stdout.write(JSON.stringify(out))
"""


def _stop(message: str) -> None:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    stop(message)


def _node() -> str:
    node = shutil.which("node")
    if not node:
        _stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


def _babel() -> None:
    for tool in ("@babel/parser", "@babel/traverse"):
        if not (FRONTEND / "node_modules" / tool).is_dir():
            _stop(f"frontend/node_modules/{tool} 가 없다 - npm install 전의 체크아웃")


def _exec(tmp_path, name, source, *args, check=True):
    script = tmp_path / name
    script.write_text(source, encoding="utf-8")
    proc = subprocess.run([_node(), str(script), *map(str, args)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    if check:
        assert proc.returncode == 0, proc.stderr[-2000:]
    return proc


def _call(tmp_path, *calls, module=MODULE):
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls]), encoding="utf-8")
    return json.loads(_exec(tmp_path, "rail-calls.mjs", CALLS_RUNNER, module, data).stdout)


class Step:
    """러너가 돌려준 한 걸음 - 상태의 칸을 속성으로 읽는다(`step.shown`). same: 받은 객체 그대로였는가, wake: nextWake 의 값."""

    def __init__(self, raw):
        self.state = raw["state"]
        self.same = raw["same"]
        self.wake = raw["wake"]
        self.frozen = raw["frozen"]

    def __getattr__(self, name):
        try:
            return self.state[name]
        except KeyError:
            raise AttributeError(name) from None


def _cases(tmp_path, *cases, module=MODULE):
    """사례마다 걸음 목록(`[(시각, 사건), ...]`) 이거나 `{"init": {...}, "steps": [...]}`. 사례마다 `Step` 목록을 돌려준다."""
    payload = [case if isinstance(case, dict) else {"steps": case} for case in cases]
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(payload), encoding="utf-8")
    out = json.loads(_exec(tmp_path, "rail-play.mjs", PLAY_RUNNER, module, data).stdout)
    assert len(out) == len(payload)
    traces = []
    for case, raw in zip(payload, out):
        assert len(raw) == len(case["steps"]) > 0                       # 러너가 빈 손으로 돌아오지 않았다
        trace = [Step(r) for r in raw]
        assert all(set(s.state) == set(EMPTY) and s.frozen is True for s in trace)   # 아홉 칸이 다 있고 받은 상태는 얼려 있었다
        traces.append(trace)
    return traces


def _play(tmp_path, steps, init=None):
    return _cases(tmp_path, {"init": init or {}, "steps": steps})[0]


TICK = {"type": "tick"}
TIPENTER = {"type": "tipenter"}
TIPLEAVE = {"type": "tipleave"}
ESCAPE = {"type": "escape"}
DISMISS = {"type": "dismiss"}


def enter(item):
    return {"type": "pointerenter", "id": item}


def leave(item):
    return {"type": "pointerleave", "id": item}


def focus(item, visible=True):
    return {"type": "focus", "id": item, "visible": visible}


def blur(item):
    return {"type": "blur", "id": item}


def press(item):
    return {"type": "press", "id": item}


def remove(item):
    return {"type": "remove", "id": item}


def popover(open_):
    return {"type": "popover", "open": open_}


A_SHOWN = [(0, enter("a")), (300, TICK)]        # a 에 300ms 머물러 a 의 툴팁이 보인다


def _opens_at_once(step, item):
    assert step.shown == item and step.pending is None and step.closeAt is None and step.wake is None


def _waits(step, item, since):
    assert step.shown is None and step.pending == {"id": item, "at": since + 300} and step.wake == since + 300


# ── 러너 자체 ────────────────────────────────────────────────────────────────

def test_the_runner_hands_back_real_states_and_a_state_writing_module_is_caught(tmp_path):
    """양성 대조: 러너는 실제 상태를 돌려받는다(빈 목록으로 조용히 통과하지 않는다). 음성 대조: 받은 상태를 고치는 모듈은
    얼린 상태 앞에서 던진다 - 그래서 이 파일의 "입력을 고치지 않는다" 단언에 이빨이 있다."""
    first, second = _play(tmp_path, [(5, enter("a")), (305, TICK)])
    assert first.state == {**EMPTY, "hover": "a", "pending": {"id": "a", "at": 305}} and first.wake == 305
    assert second.state == {**EMPTY, "hover": "a", "shown": "a"} and second.wake is None

    writer = tmp_path / "writer.js"
    writer.write_text("export const initialTooltipState = () => ({ shown: null, hover: null, tip: false, focus: null, pending: null, closeAt: null, "
                      "lastClosed: null, held: null, blocked: false })\n"
                      "export const tooltipStep = (state, event) => { state.hover = event.id ?? null; return state }\n"
                      "export const nextWake = () => null\n", encoding="utf-8")
    data = tmp_path / "writer-cases.json"
    data.write_text(json.dumps([{"steps": [[0, enter("a")]]}]), encoding="utf-8")
    proc = _exec(tmp_path, "rail-play.mjs", PLAY_RUNNER, writer, data, check=False)
    assert proc.returncode != 0 and "TypeError" in proc.stderr


# ── 열기 ─────────────────────────────────────────────────────────────────────

def test_a_cold_hover_opens_after_exactly_300ms(tmp_path):
    """차가운 열기 - 항목에 들어가면 300ms 뒤의 열기 예약이 선다(`nextWake` 도 그 시각). 299 에서는 아무 일도 없고(같은 참조) 300 에서 연다.
    만기는 사건 종류를 가리지 않는다: 300 에 오는 아무 사건이나 먼저 연다."""
    t = 1000
    entered, early, due = _play(tmp_path, [(t, enter("a")), (t + 299, TICK), (t + 300, TICK)])
    assert entered.shown is None and entered.hover == "a" and not entered.same
    assert entered.pending == {"id": "a", "at": t + 300} and entered.wake == t + 300
    assert early.same and early.shown is None and early.wake == t + 300
    assert not due.same and due.shown == "a" and due.pending is None and due.wake is None

    before, after = _cases(tmp_path,
                           [(0, enter("a")), (299, focus("b", visible=False))],
                           [(0, enter("a")), (300, focus("b", visible=False))])
    assert before[1].same and before[1].shown is None
    assert not after[1].same and after[1].shown == "a" and after[1].pending is None


def test_the_first_hover_after_launch_is_cold(tmp_path):
    """앱을 연 직후의 첫 호버도 차갑다 - `lastClosed` 의 처음 값은 0 이 아니라 null 이다. now = 0 · 100 에서 들어가도 바로 열리지 않는다.
    대조: 처음 값이 0 이었다면 now = 100 의 첫 호버는 따뜻하게 읽혀 바로 열렸을 것이다."""
    (idle,) = _play(tmp_path, [(0, TICK)])
    assert idle.same and idle.state == EMPTY and idle.lastClosed is None
    (fresh,) = _call(tmp_path, ("$fresh", []))
    assert fresh is True                                             # 부를 때마다 새 객체다

    at0, at100, zero = _cases(tmp_path,
                              [(0, enter("a"))],
                              [(100, enter("a"))],
                              {"init": {"lastClosed": 0}, "steps": [(100, enter("a"))]})
    _waits(at0[0], "a", 0)
    _waits(at100[0], "a", 100)
    _opens_at_once(zero[0], "a")                                     # 0 이었다면 열렸다 - 그래서 null 이다


def test_a_neighbour_opens_at_once_only_within_500ms_of_a_close(tmp_path):
    """따뜻한 열기 - 다른 레일 툴팁이 닫힌 뒤 499ms 에는 옆 항목이 바로(0ms) 열리고 500 · 501ms 에는 차갑다(엄격한 `<`).
    닫는 틱이 늦어(또는 안 와서) 사건이 먼저 와도 닫힌 시각은 예약 시각이다 - 그래서 같은 경계가 선다."""
    prelude = [(0, enter("a")), (300, TICK), (1000, leave("a")), (1100, TICK)]       # a 의 툴팁이 1100 에 닫혔다
    gaps = (0, 499, 500, 501)
    ticked = [prelude + [(1100 + gap, enter("b"))] for gap in gaps]
    late = [prelude[:3] + [(1100 + gap, enter("b"))] for gap in (499, 500, 501)]     # 닫는 틱이 오지 않는다
    out = _cases(tmp_path, *ticked, *late)

    for gap, trace in zip(gaps, out[:4]):
        closed, step = trace[3], trace[4]
        assert closed.shown is None and closed.lastClosed == 1100 and closed.closeAt is None
        if gap < 500:
            _opens_at_once(step, "b")
        else:
            _waits(step, "b", 1100 + gap)
    for gap, trace in zip((499, 500, 501), out[4:]):
        step = trace[3]
        assert step.lastClosed == 1100                               # 깨어난 시각(1100 + gap)이 아니라 예약 시각
        if gap < 500:
            _opens_at_once(step, "b")
        else:
            _waits(step, "b", 1100 + gap)


def test_a_close_at_time_zero_still_counts_as_a_close(tmp_path):
    """`lastClosed` 의 0 은 "닫힌 적 없음"(null)이 아니다 - 시각 0 에 닫힌 툴팁 뒤의 옆 항목은 따뜻하게 바로 열린다(거짓 판정으로 0 을 없음으로 읽지 않는다).
    같은 까닭으로 닫기 예약이 시각 0 이어도 `nextWake` 가 그것을 돌려준다."""
    (zero,) = _cases(tmp_path, [(0, focus("a")), (0, blur("a")), (100, enter("b"))])
    assert zero[1].shown is None and zero[1].lastClosed == 0
    _opens_at_once(zero[2], "b")

    wakes = _call(tmp_path,
                  ("nextWake", [{"pending": {"id": "a", "at": 0}, "closeAt": None}]),
                  ("nextWake", [{"pending": None, "closeAt": 0}]),
                  ("nextWake", [{"pending": {"id": "a", "at": 7}, "closeAt": None}]),
                  ("nextWake", [{"pending": None, "closeAt": 9}]),
                  ("nextWake", [{"pending": None, "closeAt": None}]),
                  ("nextWake", [{}]))
    assert wakes == [0, 0, 7, 9, None, None]                          # 예약이 있는 쪽의 시각, 둘 다 없으면 null


def test_moving_to_a_neighbour_while_a_tooltip_is_visible_swaps_without_delay(tmp_path):
    """훑는 중 - 보이는 툴팁이 있는 채로(떠난 뒤 100ms 안에, 또는 떠남 없이) 다른 항목에 들어가면 지연 없이 바뀌고 열기 예약은 서지 않는다."""
    gaps = (0, 50, 99)
    cases = [A_SHOWN + [(1000, leave("a")), (1000 + gap, enter("b"))] for gap in gaps]
    direct = A_SHOWN + [(1000, enter("b"))]                          # leave 없이 곧바로 옮겨 간다
    sweep = A_SHOWN + [(1000, leave("a")), (1010, enter("b")), (1020, leave("b")), (1030, enter("c")),
                       (1040, leave("c")), (1050, enter("d")), (1060, leave("d")), (1159, TICK), (1160, TICK)]
    out = _cases(tmp_path, *cases, direct, sweep)

    for trace in out[:3]:
        assert trace[2].closeAt == 1100                              # 떠남이 닫기 예약을 세웠다가
        _opens_at_once(trace[3], "b")                                # 옆 항목이 그것을 취소하고 바로 바뀐다
    _opens_at_once(out[3][2], "b")
    trace = out[4]
    for step, item in zip((trace[3], trace[5], trace[7]), "bcd"):
        _opens_at_once(step, item)
    assert all(step.pending is None for step in trace[2:])           # 훑는 동안(a 가 보인 뒤) 기다림이 한 번도 없다
    assert trace[8].closeAt == 1160 and trace[9].same and trace[9].shown == "d"
    assert trace[10].shown is None and trace[10].lastClosed == 1160


def test_a_neighbour_swap_never_passes_through_a_close(tmp_path):
    """이웃 항목으로 옮기면 닫힘을 거치지 않고 대상만 바뀐다(PRD §4.4 · §13.3) - 툴팁이 보이는 채로 `shown` 이 곧바로 다른 항목이 되고, 그 걸음들에서
    `shown` 은 한 번도 null 이 아니며 닫힌 시각(`lastClosed`)도 기록되지 않고 닫기 예약도 남지 않는다. 웹 뷰를 가리는 덮개가 툴팁이 떠 있는 동안 이어진다는 말이
    이 성질이다(부품은 덮개를 보이는 카드의 마운트에 건다 - 상태가 닫힘을 거치면 덮개도 거친다). 포인터가 옮기든 툴팁 위에서 옮기든 포커스가 이어받든 같다."""
    sweep = A_SHOWN + [(1000, leave("a")), (1010, enter("b")), (1020, leave("b")), (1030, enter("c")), (1040, leave("c")), (1050, enter("d"))]
    direct = A_SHOWN + [(1000, enter("b")), (1010, enter("c"))]                             # leave 없이 곧바로
    from_tip = A_SHOWN + [(1000, leave("a")), (1020, TIPENTER), (1500, TIPLEAVE), (1510, enter("b"))]   # 툴팁 위에 있다 떠난 직후 옆 항목으로
    to_focus = A_SHOWN + [(1000, focus("b")), (1010, leave("a"))]                           # 포인터가 떠나면 포커스 항목이 이어받는다
    out = _cases(tmp_path, sweep, direct, from_tip, to_focus)
    seen = [[step.shown for step in trace[1:]] for trace in out]                            # 0 은 열기 예약 - a 가 보인 뒤부터
    assert seen == [["a", "a", "b", "b", "c", "c", "d"], ["a", "b", "c"], ["a", "a", "a", "a", "b"], ["a", "a", "b"]]
    for trace in out:
        assert all(step.shown is not None for step in trace[1:])
        assert all(step.lastClosed is None for step in trace)                               # 닫힘이 한 번도 기록되지 않았다
        for before, after in zip(trace[1:], trace[2:]):
            if before.shown != after.shown:
                assert after.closeAt is None and after.pending is None and after.wake is None, after.state     # 바뀐 걸음은 예약을 남기지 않는다


def test_a_blur_of_an_item_that_never_held_focus_does_not_cut_the_100ms_grace(tmp_path):
    """포커스를 쥔 항목이 떠날 때만 지연 없이 닫는다 - 키보드 포커스를 쥔 적 없는 항목의 blur(마우스로 누른 포커스가 옮겨 가는 것 같은)는 포인터가 툴팁으로
    건너가는 100ms 유예를 자르지 않고 상태도 바꾸지 않는다. 포커스를 쥔 항목의 blur 는 계속 그 자리에서 닫는다(아래 `test_keyboard_focus_...`)."""
    grace, unrelated = _cases(tmp_path,
                              A_SHOWN + [(1000, leave("a")), (1050, blur("a")), (1060, TIPENTER)],
                              A_SHOWN + [(400, focus("b")), (1000, leave("a")), (1050, blur("zzz"))])
    assert grace[2].closeAt == 1100
    assert grace[3].same and grace[3].shown == "a" and grace[3].closeAt == 1100             # a 는 포커스를 쥔 적이 없다 - 유예가 그대로다
    assert grace[4].shown == "a" and grace[4].closeAt is None and grace[4].tip is True      # 그래서 포인터가 툴팁에 닿을 수 있다
    assert unrelated[3].shown == "b" and unrelated[3].focus == "b"
    assert unrelated[4].same and unrelated[4].shown == "b"                                  # 다른 항목의 blur 는 아무 일도 아니다


def test_keyboard_focus_opens_at_once_and_blur_closes_at_once(tmp_path):
    """보이는 키보드 포커스(`:focus-visible`)는 기다리지 않고 열고, 포커스가 떠남도 기다리지 않고 닫는다.
    마우스로 생긴 포커스(`visible: false`)와 `visible` 이 없는 사건은 아무 일도 없다. 포인터가 있으면 포커스는 포인터에 진다."""
    keyboard, mouse, absent, blurred, both, wins, hovered = _cases(
        tmp_path,
        [(0, focus("a"))],
        [(0, focus("a", visible=False))],
        [(0, {"type": "focus", "id": "a"})],
        [(10, focus("a")), (80, blur("a"))],
        A_SHOWN + [(400, focus("a")), (500, leave("a")), (600, blur("a"))],
        A_SHOWN + [(400, focus("b")), (500, leave("a"))],
        A_SHOWN + [(400, focus("a")), (500, blur("a"))],
    )
    assert keyboard[0].focus == "a"
    _opens_at_once(keyboard[0], "a")
    assert mouse[0].same and mouse[0].shown is None and mouse[0].focus is None
    assert absent[0].same
    assert blurred[0].shown == "a" and blurred[1].shown is None and blurred[1].focus is None
    assert blurred[1].closeAt is None and blurred[1].lastClosed == 80 and blurred[1].wake is None      # 예약 없이 그 자리에서
    assert both[3].shown == "a" and both[3].closeAt is None             # 포인터가 떠나도 포커스가 붙든다
    assert both[4].shown is None and both[4].lastClosed == 600 and both[4].closeAt is None
    assert wins[2].shown == "a" and wins[2].focus == "b"               # 포인터가 있는 동안은 a
    _opens_at_once(wins[3], "b")                                       # 포인터가 떠나면 포커스 항목으로 바로 바뀐다
    assert hovered[3].shown == "a" and hovered[3].focus is None and hovered[3].lastClosed is None   # 포인터가 남아 있으면 포커스만 떠난다


# ── 닫기 ─────────────────────────────────────────────────────────────────────

def test_leaving_closes_after_100ms_and_coming_back_cancels_it(tmp_path):
    """떠남은 100ms 뒤 - 떠난 직후 닫기 예약이 서고 99 에서는 열려 있고 100 에서 닫힌다(닫힌 시각이 `lastClosed`). 그 사이 같은 항목에 다시 들어오면 취소된다.
    이미 예약이 있으면 다른 사건이 와도 그 시각 그대로다(닫힘이 밀리지 않는다)."""
    t = 1000
    trace = _play(tmp_path, A_SHOWN + [(t, leave("a")), (t + 99, TICK), (t + 100, TICK)])
    left, early, due = trace[2:]
    assert left.shown == "a" and left.hover is None and left.closeAt == t + 100 and left.wake == t + 100 and left.pending is None
    assert early.same and early.shown == "a"
    assert due.shown is None and due.closeAt is None and due.lastClosed == t + 100 and due.wake is None

    back, kept = _cases(tmp_path,
                        A_SHOWN + [(t, leave("a")), (t + 50, enter("a")), (t + 100, TICK), (t + 5000, TICK)],
                        A_SHOWN + [(t, leave("a")), (t + 50, TIPLEAVE), (t + 99, TICK), (t + 100, TICK)])
    assert back[3].shown == "a" and back[3].closeAt is None and back[3].wake is None and not back[3].same
    assert back[4].same and back[5].same and back[5].shown == "a"
    assert kept[3].same and kept[3].closeAt == t + 100               # 다른 사건이 예약을 늘리지 않는다
    assert kept[4].shown == "a" and kept[5].shown is None and kept[5].lastClosed == t + 100


def test_the_pointer_can_travel_onto_the_tooltip(tmp_path):
    """툴팁 위로 옮겨도 남는다(WCAG 1.4.13) - 떠난 뒤 100ms 안의 `tipenter` 는 닫기 예약을 취소하고 `tipleave` 후 100ms 뒤에 닫힌다.
    툴팁이 보이지 않는 동안 오는 `tipenter` 는 무시된다. 툴팁에서 항목으로 돌아가면 그대로 남고, 옆 항목으로 가면 바로 바뀐다."""
    t = 1000
    over, idle, waiting, home, away = _cases(
        tmp_path,
        A_SHOWN + [(t, leave("a")), (t + 60, TIPENTER), (t + 100, TICK), (t + 3000, TICK), (t + 3000, TIPLEAVE), (t + 3099, TICK), (t + 3100, TICK)],
        [(0, TIPENTER)],
        [(0, enter("a")), (100, TIPENTER)],
        A_SHOWN + [(t, leave("a")), (t + 60, TIPENTER), (t + 500, TIPLEAVE), (t + 550, enter("a")), (t + 1000, TICK)],
        A_SHOWN + [(t, leave("a")), (t + 60, TIPENTER), (t + 500, TIPLEAVE), (t + 501, enter("b"))],
    )
    entered = over[3]
    assert entered.tip is True and entered.closeAt is None and entered.shown == "a" and entered.wake is None
    assert over[4].same and over[5].same and over[5].shown == "a"
    left = over[6]
    assert left.tip is False and left.shown == "a" and left.closeAt == t + 3100 and left.wake == t + 3100
    assert over[7].same
    assert over[8].shown is None and over[8].tip is False and over[8].lastClosed == t + 3100

    assert idle[0].same and idle[0].tip is False                    # 보이지 않는 동안의 tipenter
    assert waiting[1].same and waiting[1].pending == {"id": "a", "at": 300} and waiting[1].tip is False

    assert home[5].shown == "a" and home[5].tip is False and home[5].closeAt is None and home[6].same
    _opens_at_once(away[5], "b")


def test_escape_closes_and_keeps_the_item_closed_until_pointer_and_focus_leave(tmp_path):
    """Esc - 보이면 그 자리에서 닫고(`lastClosed` 가 그 시각) 안 보이면 아무 일도 없다(같은 참조, 열기 예약도 건드리지 않는다).
    Esc 로 닫은 항목은 포인터가 계속 있어도 다시 안 열린다 - 포인터가 떠난 뒤 다시 들어오면 열린다. 포커스 항목도 같다."""
    pointer, idle, waiting, keyboard = _cases(
        tmp_path,
        A_SHOWN + [(1000, ESCAPE), (2000, TICK), (3000, enter("a")), (4000, leave("a")), (5000, enter("a")), (5300, TICK)],
        [(0, ESCAPE)],
        [(0, enter("a")), (100, ESCAPE), (300, TICK)],
        [(0, focus("a")), (100, ESCAPE), (200, TICK), (300, blur("a")), (400, focus("a"))],
    )
    esc, tick, again, left, back, reopened = pointer[2:]
    assert not esc.same and esc.shown is None and esc.hover == "a" and esc.held == ["a"] and esc.lastClosed == 1000
    assert esc.pending is None and esc.closeAt is None and esc.wake is None
    assert tick.same and again.same                                   # 포인터가 계속 있어도 다시 안 열린다
    assert not left.same and left.held is None and left.hover is None and left.shown is None and left.wake is None
    _waits(back, "a", 5000)                                           # 떠났다 다시 들어오면 (차갑게) 열린다
    assert reopened.shown == "a" and reopened.held is None

    assert idle[0].same                                               # 안 보이면 아무 일도 없다
    assert waiting[1].same and waiting[1].pending == {"id": "a", "at": 300}      # 열기 예약은 그대로 선다
    assert waiting[2].shown == "a"

    assert keyboard[0].shown == "a" and keyboard[0].focus == "a"
    shut = keyboard[1]
    assert shut.shown is None and shut.held == ["a"] and shut.focus == "a" and shut.lastClosed == 100
    assert keyboard[2].same                                           # 포커스가 남아 있는 동안 다시 안 열린다
    assert keyboard[3].held is None and keyboard[3].focus is None and keyboard[3].shown is None
    _opens_at_once(keyboard[4], "a")                                  # 포커스가 떠났다 돌아오면 바로 열린다


def test_escape_on_a_focused_item_does_not_revive_an_item_dismissed_under_the_pointer(tmp_path):
    """접힌 항목은 둘 이상일 수 있다 - 클릭으로 접은 항목(b) 위에 포인터가 남은 채 키보드로 다른 항목(a)에 포커스하면 a 의 툴팁이 뜨고, 그것을 Esc 로 접으면
    **아무 툴팁도 안 뜬다**(b 가 되살아나지 않는다). 접힌 목록은 각 항목의 포인터와 포커스가 떠나는 대로 하나씩 풀린다."""
    trace = _play(tmp_path, [(0, enter("b")), (300, TICK), (400, press("b")), (500, focus("a")), (600, ESCAPE), (700, TICK),
                             (800, leave("b")), (900, blur("a")), (1700, enter("b"))])
    entered, shown, pressed, focused, escaped, quiet, left_b, blurred, back = trace
    assert pressed.shown is None and pressed.held == ["b"] and pressed.hover == "b"
    _opens_at_once(focused, "a")                                      # b 는 접혀 있으니 포커스 항목이 뜬다
    assert focused.held == ["b"]
    assert escaped.shown is None and escaped.held == ["b", "a"] and escaped.lastClosed == 600
    assert escaped.pending is None and escaped.closeAt is None and escaped.wake is None    # b 가 바로 뜨지도, 뜰 예약이 서지도 않는다
    assert quiet.same
    assert left_b.held == ["a"] and left_b.shown is None              # 포인터가 b 를 떠나면 b 만 풀린다
    assert blurred.held is None and blurred.shown is None             # 포커스가 a 를 떠나면 a 도 풀린다
    _waits(back, "b", 1700)                                              # 풀린 b 는 다시 들어오면 (차갑게) 열린다


def test_escape_dismisses_the_focus_tooltip_too_so_nothing_pops_up_in_its_place(tmp_path):
    """포인터가 올린 툴팁(x)을 Esc 로 접을 때 키보드 포커스 항목(y)이 있으면 y 도 함께 접힌다 - 안 그러면 Esc 로 닫는 순간 다른 툴팁이 대신 뜬다.
    접힌 y 는 포커스가 떠난 뒤 다시 포커스할 때 뜬다."""
    shown, esc, quiet, left, away, back = _play(tmp_path, [(0, focus("y")), (10, enter("x")), (400, ESCAPE), (500, TICK), (600, leave("x")), (700, blur("y")), (2000, focus("y"))])[1:]
    assert shown.shown == "x" and shown.focus == "y" and shown.held is None               # (포인터 x 가 포커스 y 를 이겨 x 가 뜬다)
    assert esc.shown is None and esc.held == ["x", "y"] and esc.pending is None and esc.wake is None and esc.lastClosed == 400
    assert quiet.same
    assert left.held == ["y"] and left.shown is None                  # 포인터가 x 를 떠나도 y 는 포커스가 있는 동안 접혀 있다
    assert away.held is None and away.shown is None
    _opens_at_once(back, "y")


def test_a_press_closes_cancels_the_open_and_keeps_the_item_closed(tmp_path):
    """누름 - 보이는 툴팁은 닫히고, 예약 중이던 열기는 취소되며, 포인터가 그 항목에 머무는 동안 다시 안 열린다(떠났다 돌아오면 열린다).
    키보드 포커스 항목을 눌러도(Enter 의 클릭) 같다."""
    shown, waiting, keyboard = _cases(
        tmp_path,
        A_SHOWN + [(1000, press("a")), (2000, TICK), (3000, leave("a")), (4000, enter("a")), (4300, TICK)],
        [(0, enter("a")), (100, press("a")), (300, TICK), (10000, TICK)],
        [(0, focus("a")), (100, press("a")), (200, TICK), (300, blur("a")), (400, focus("a"))],
    )
    pressed, tick, left, back, reopened = shown[2:]
    assert not pressed.same and pressed.shown is None and pressed.held == ["a"] and pressed.lastClosed == 1000
    assert pressed.pending is None and pressed.closeAt is None and pressed.hover == "a" and pressed.wake is None
    assert tick.same
    assert left.held is None and left.shown is None
    _waits(back, "a", 4000)
    assert reopened.shown == "a"

    pending = waiting[1]
    assert pending.pending is None and pending.held == ["a"] and pending.shown is None and pending.wake is None
    assert waiting[2].same and waiting[3].same and waiting[3].shown is None      # 예약이 취소되어 시각이 지나도 안 열린다

    assert keyboard[1].shown is None and keyboard[1].held == ["a"] and keyboard[1].lastClosed == 100
    assert keyboard[2].same and keyboard[3].held is None
    _opens_at_once(keyboard[4], "a")


def test_a_keyboard_press_also_closes_the_tooltip_of_the_item_under_the_pointer(tmp_path):
    """키보드로 누른 항목(Enter · Space 의 클릭)과 포인터가 올라간 항목이 다르면 포인터 밑 항목의 툴팁도 접힌다(AF1 리뷰 P2). 안 접으면 방금 닫힌 그 툴팁이
    따뜻한 열기로 바로 되살아난다. 포커스 a(보임) -> 포인터 b(바뀜) -> a 를 키보드로 누름: b 의 툴팁이 닫히고 a 와 b 가 함께 접히며, 포인터가 b 를 떠났다
    돌아오면 다시 차갑게 열린다(a 는 포커스가 남아 접혀 있다). 마우스 누름(눌린 항목 = 포인터 항목)은 지금처럼 하나만 접힌다."""
    focused, swapped, pressed, tick, later, left, back, reopened = _play(tmp_path, [
        (0, focus("a")), (100, enter("b")), (200, press("a")), (300, TICK), (5000, TICK), (6000, leave("b")), (6100, enter("b")), (6400, TICK),
    ])
    _opens_at_once(focused, "a")
    assert swapped.shown == "b" and swapped.hover == "b" and swapped.focus == "a"
    assert pressed.shown is None and pressed.held == ["a", "b"] and pressed.pending is None and pressed.closeAt is None
    assert pressed.wake is None and pressed.lastClosed == 200
    assert tick.same and later.same and later.shown is None            # 따뜻한 열기로도 되살아나지 않는다
    assert left.held == ["a"] and left.shown is None
    _waits(back, "b", 6100)
    assert reopened.shown == "b"

    mouse = _play(tmp_path, [(0, enter("b")), (300, TICK), (400, press("b"))])[2]
    assert mouse.shown is None and mouse.held == ["b"]


def test_removing_an_item_clears_everything_that_pointed_at_it(tmp_path):
    """항목이 DOM 에서 사라지면(`remove`) 그 항목을 가리키던 칸을 전부 지운다(AF1 리뷰 P2) - 사라진 항목이 그린 카드도 함께 사라져 `tipleave` 가 안 오므로,
    남기면 보이는 툴팁이 영영 안 닫힌다. 보임(툴팁 위의 포인터 포함) / 열기 예약 / 포커스 / 접힘 / 다른 항목 / 쉬는 상태를 갈라 잰다."""
    over_card, waiting, focused, held, other, idle, hover_other = _cases(
        tmp_path,
        A_SHOWN + [(1000, leave("a")), (1050, TIPENTER), (1100, remove("a")), (1200, TICK), (1300, enter("b")), (1700, TICK)],
        [(0, enter("a")), (100, remove("a")), (300, TICK), (400, enter("b"))],
        [(0, focus("a")), (100, remove("a")), (200, TICK)],
        [(0, enter("a")), (300, TICK), (400, press("a")), (500, remove("a")), (1000, enter("a"))],
        A_SHOWN + [(1000, remove("zzz"))],
        [(0, remove("a"))],
        [(0, focus("a")), (100, enter("b")), (200, remove("b"))],
    )
    assert over_card[3].tip is True and over_card[3].shown == "a"
    gone = over_card[4]
    assert gone.shown is None and gone.tip is False and gone.hover is None and gone.focus is None and gone.held is None
    assert gone.pending is None and gone.closeAt is None and gone.wake is None and gone.lastClosed == 1100   # 닫힌 시각이 따뜻함의 기준이 된다
    assert over_card[5].same
    _opens_at_once(over_card[6], "b")                  # 닫힌 지 200ms - 따뜻하다
    assert over_card[6].tip is False

    assert waiting[1].pending is None and waiting[1].hover is None and waiting[1].shown is None and waiting[1].wake is None
    assert waiting[2].same and waiting[2].shown is None                  # 예약이 취소되어 시각이 지나도 안 열린다
    _waits(waiting[3], "b", 400)                       # 보이던 적이 없어 닫힌 시각이 없다 - 다음 호버는 차갑다

    assert focused[0].shown == "a" and focused[1].shown is None and focused[1].focus is None and focused[1].lastClosed == 100
    assert focused[2].same

    assert held[2].held == ["a"] and held[3].held is None and held[3].hover is None and held[3].shown is None
    _waits(held[4], "a", 1000)                         # 접힘이 풀려 새 항목이 처음부터 센다(닫힌 지 600ms - 차갑다)

    assert other[2].same and other[2].shown == "a"     # 남의 id 는 아무것도 안 건드린다
    assert idle[0].same

    # 포커스 a 가 쥔 툴팁이 b(포인터)로 바뀐 뒤 b 가 사라지면 포커스 a 가 바로 이어받는다(a 는 포커스가 있다)
    assert hover_other[1].shown == "b"
    _opens_at_once(hover_other[2], "a")


def test_dismiss_closes_clears_the_pointer_and_holds_a_focused_item(tmp_path):
    """창 스크롤 · 크기 바뀜 · 창이 포커스를 잃음(`dismiss`) - 보이던 툴팁이 닫히고(툴팁 위의 포인터도) `hover` 가 지워지며 열기 예약이 취소된다.
    키보드 포커스가 남은 항목은 바로 다시 안 뜬다. 쉬는 상태의 `dismiss` 는 같은 참조다. 그 뒤의 새 호버는 처음부터 다시 센다."""
    plain, over_tip, kept_focus, pending, idle = _cases(
        tmp_path,
        A_SHOWN + [(1000, DISMISS), (2000, enter("a"))],
        A_SHOWN + [(1000, leave("a")), (1050, TIPENTER), (1500, DISMISS)],
        [(0, focus("a")), (100, DISMISS), (200, TICK)],
        [(0, enter("a")), (100, DISMISS), (300, TICK)],
        [(0, DISMISS)],
    )
    gone = plain[2]
    assert gone.shown is None and gone.hover is None and gone.tip is False and gone.held is None
    assert gone.pending is None and gone.closeAt is None and gone.lastClosed == 1000 and gone.wake is None
    _waits(plain[3], "a", 2000)

    assert over_tip[3].tip is True
    assert over_tip[4].shown is None and over_tip[4].tip is False and over_tip[4].lastClosed == 1500

    assert kept_focus[1].shown is None and kept_focus[1].focus == "a" and kept_focus[1].held == ["a"]
    assert kept_focus[2].same                                          # 포커스 항목이 바로 다시 뜨지 않는다

    assert pending[1].pending is None and pending[1].hover is None and pending[1].shown is None
    assert pending[2].same and pending[2].shown is None
    assert idle[0].same


def test_an_open_popover_blocks_every_tooltip(tmp_path):
    """레일 팝오버 - 열리면 보이던 툴팁이 닫히고 열기 예약이 취소되며, 열려 있는 동안은 들어가도 포커스가 와도 안 뜬다.
    닫으면 들어가 있는 항목은 차갑게 다시 시작하고, 보이는 키보드 포커스는 즉시 연다. 이미 열렸거나 닫혀 있는 팝오버 사건은 같은 참조다."""
    during, focus_only, hover_only, waiting, repeat = _cases(
        tmp_path,
        A_SHOWN + [(1000, popover(True)), (1100, enter("b")), (1200, focus("c")), (9000, TICK), (10000, popover(False))],
        A_SHOWN + [(1000, popover(True)), (1050, leave("a")), (1200, focus("c")), (2000, popover(False))],
        A_SHOWN + [(1000, popover(True)), (1100, enter("b")), (2000, popover(False)), (2300, TICK)],
        [(0, enter("a")), (100, popover(True)), (300, TICK), (400, popover(False))],
        [(0, popover(True)), (10, popover(True)), (20, popover(False)), (30, popover(False))],
    )
    opened = during[2]
    assert opened.shown is None and opened.blocked is True and opened.hover == "a" and opened.lastClosed == 1000
    assert opened.pending is None and opened.closeAt is None and opened.wake is None
    for step in during[3:6]:                                          # b 에 들어가고 c 에 포커스가 오고 9000 이 되어도 안 뜬다
        assert step.shown is None and step.pending is None and step.wake is None
    assert during[3].hover == "b" and during[4].focus == "c" and during[5].same
    cold = during[6]                                                  # 닫으면 들어가 있는 b 가 (lastClosed 1000 에서 9000 이 지나) 차갑게 시작한다
    assert cold.blocked is False
    _waits(cold, "b", 10000)

    _opens_at_once(focus_only[5], "c")                                # 포인터 없이 포커스만 있으면 닫는 순간 바로 열린다
    _waits(hover_only[4], "b", 2000)
    assert hover_only[5].shown == "b"

    assert waiting[1].pending is None and waiting[1].blocked is True and waiting[1].wake is None   # 열기 예약이 취소된다
    assert waiting[2].same and waiting[2].shown is None
    _waits(waiting[3], "a", 400)                                      # 닫으면 들어가 있는 a 가 처음부터 센다
    assert repeat[1].same and repeat[3].same                         # 이미 열렸거나 닫혀 있다
    assert not repeat[2].same and repeat[2].blocked is False


# ── 같은 참조 · 시각 ─────────────────────────────────────────────────────────

def test_unchanged_states_return_the_same_object_and_inputs_are_never_written(tmp_path):
    """상태가 안 바뀌는 사건(안 보일 때의 Esc, 모르는 type, 비어 있거나 이름 없는 사건, 이미 맞는 tick, 마우스 포커스, 열려 있지 않은 팝오버를 닫는 사건,
    보이지 않을 때의 tipenter, 호버 아닌 항목의 leave / blur)은 받은 객체를 그대로 돌려준다. 바뀐 사건은 새 객체다.
    모르는 type 도 만기 정리는 한다. 러너가 얼린 상태로 먹이므로 입력을 고치는 길이 있으면 이 시험이 던진다."""
    quiet = [
        [(0, TICK)], [(0, ESCAPE)], [(0, {"type": "bogus"})], [(0, None)], [(0, {})], [(0, focus("a", visible=False))],
        [(0, popover(False))], [(0, TIPENTER)], [(0, TIPLEAVE)], [(0, leave("a"))], [(0, blur("a"))],
        [(0, enter("a")), (50, enter("a"))],                         # 같은 항목에 또 들어온 사건
        [(0, enter("a")), (100, TICK)],                               # 예약 시각 전의 tick
        A_SHOWN + [(400, TICK)],                                      # 이미 맞는 tick
        [(0, enter("a")), (100, {"type": "bogus"})],                  # 만기 전의 모르는 type
    ]
    out = _cases(tmp_path, *quiet)
    for steps, trace in zip(quiet, out):
        assert trace[-1].same, steps
    assert not out[11][0].same and not out[12][0].same               # 앞 단계는 바뀐 사건이라 새 객체

    expired = _play(tmp_path, [(0, enter("a")), (300, {"type": "bogus"})])
    assert expired[1].shown == "a" and expired[1].pending is None and not expired[1].same     # 모르는 type 이어도 만기는 정리한다


def test_a_late_leave_from_the_old_item_keeps_the_new_hover(tmp_path):
    """늦게 온 leave - hover 가 B 인데 A 의 pointerleave 가 오면 B 의 hover 가 지워지지 않는다(상태가 바뀌지 않는다)."""
    trace = _play(tmp_path, A_SHOWN + [(1000, enter("b")), (1010, leave("a")), (1020, leave("b"))])
    swapped, late, real = trace[2:]
    _opens_at_once(swapped, "b")
    assert swapped.hover == "b"
    assert late.same and late.hover == "b" and late.shown == "b" and late.closeAt is None
    assert real.hover is None and real.closeAt == 1120 and real.wake == 1120


def test_due_reservations_run_before_the_event(tmp_path):
    """만기 정리가 사건보다 먼저 돈다 - 열기 예약(300) 뒤 350 에 leave 가 오면 먼저 열린 뒤(300 에 열렸다고 본다) 닫기 예약이 450 이다.
    경계는 양쪽: 299 의 leave 는 열린 적이 없다(예약이 취소될 뿐), 300 의 leave 는 열린 뒤 닫기 예약 400.
    닫기 예약의 만기도 같다 - 사건이 늦게 와도 닫힌 시각은 예약 시각이고, 그 시각이 따뜻함의 기준이다."""
    late, before, exact = _cases(tmp_path,
                                 [(0, enter("a")), (350, leave("a")), (449, TICK), (450, TICK)],
                                 [(0, enter("a")), (299, leave("a"))],
                                 [(0, enter("a")), (300, leave("a"))])
    left = late[1]
    assert left.shown == "a" and left.pending is None and left.closeAt == 450 and left.lastClosed is None and left.wake == 450
    assert late[2].same and late[3].shown is None and late[3].lastClosed == 450

    assert before[1].shown is None and before[1].pending is None and before[1].closeAt is None and before[1].wake is None
    assert exact[1].shown == "a" and exact[1].closeAt == 400

    warm, cold = _cases(tmp_path,
                        A_SHOWN + [(1000, leave("a")), (1150, enter("b"))],     # 닫기 예약(1100)이 지난 뒤 50ms 에 온 사건
                        A_SHOWN + [(1000, leave("a")), (1700, enter("b"))])     # 600ms 뒤에 온 사건 - 예약 시각 기준으로는 500 을 넘었다
    _opens_at_once(warm[3], "b")
    assert warm[3].lastClosed == 1100
    _waits(cold[3], "b", 1700)
    assert cold[3].lastClosed == 1100


def test_a_pending_open_keeps_its_clock_until_the_target_changes(tmp_path):
    """열기 예약의 시계는 되감지 않는다 - 같은 항목을 이미 기다리는 중이면 어떤 사건이 와도 예약 시각 그대로고, 대상이 바뀔 때만 새로 센다.
    바뀐 칸이 예약뿐인 경우도 새 객체로 돌려준다(같은 참조 판정이 예약 칸을 건너뛰지 않는다)."""
    same, moved = _cases(tmp_path,
                         [(0, enter("a")), (100, enter("a")), (150, focus("b", visible=False)), (200, TIPLEAVE), (300, TICK)],
                         [(0, enter("a")), (100, enter("b")), (300, TICK), (399, TICK), (400, TICK)])
    assert all(step.pending == {"id": "a", "at": 300} for step in same[:4])
    assert same[1].same and same[2].same and same[3].same
    assert same[4].shown == "a"
    assert moved[1].pending == {"id": "b", "at": 400} and moved[1].hover == "b" and moved[1].wake == 400
    assert moved[2].same and moved[3].same and moved[2].shown is None
    assert moved[4].shown == "b"

    # 예약만 낡은 상태(다른 칸은 다 맞다) - 대상이 다르면 새 객체로 고치고, 대상이 같으면 시계를 그대로 두며 받은 객체를 돌려준다
    stale, kept = _cases(tmp_path,
                         {"init": {"hover": "a", "pending": {"id": "zzz", "at": 5000}}, "steps": [(0, TICK)]},
                         {"init": {"hover": "a", "pending": {"id": "a", "at": 5000}}, "steps": [(0, TICK)]})
    assert not stale[0].same and stale[0].pending == {"id": "a", "at": 300} and stale[0].wake == 300
    assert kept[0].same and kept[0].pending == {"id": "a", "at": 5000} and kept[0].wake == 5000


# ── 자리 계산 ────────────────────────────────────────────────────────────────

def rect(left, top, width=32, height=32):
    return {"left": left, "top": top, "right": left + width, "bottom": top + height}


def box(width, height):
    return {"width": width, "height": height}


VIEW = box(1440, 900)


def test_place_beside_matches_the_hand_computed_cases(tmp_path):
    """툴팁 자리 - 기본은 항목 오른쪽(레일 오른쪽 끝에서 6px)·세로 가운데. 앵커 [8, 40] · 툴팁 120x24 · 창 1440x900 에서 left 54.
    창 네 가장자리(위 · 아래 · 왼쪽 · 오른쪽)에서 8px 안으로 당기고, 오른쪽이 넘치면 왼쪽으로 뒤집으며, 어느 쪽도 안 맞으면 오른쪽에서 당기기만 한다.
    맞고 안 맞는 경계는 양쪽 값으로 잰다."""
    narrow, tall = box(300, 400), box(300, 300)
    cases = {
        "rail default": (rect(8, 100), box(120, 24), VIEW, {"left": 54, "top": 104, "side": "right"}),
        "top edge pulls down": (rect(8, 0), box(120, 40), VIEW, {"left": 54, "top": 8, "side": "right"}),             # 가운데 맞춤 -4 -> 8
        "bottom edge pulls up": (rect(8, 868), box(120, 40), VIEW, {"left": 54, "top": 852, "side": "right"}),       # 864 -> 852
        "top edge exact": (rect(8, 4), box(120, 24), VIEW, {"left": 54, "top": 8, "side": "right"}),                  # 가운데 맞춤이 정확히 8
        "left edge pulls right": (rect(-60, 100), box(120, 24), VIEW, {"left": 8, "top": 104, "side": "right"}),      # -14 -> 8
        "right edge flips": (rect(1400, 100), box(120, 24), VIEW, {"left": 1266, "top": 104, "side": "left"}),
        "right still fits": (rect(1266, 100), box(120, 24), VIEW, {"left": 1312, "top": 104, "side": "right"}),       # 1298 + 14 = 1312 = 창 - 8 - 120
        "right one px over flips": (rect(1267, 100), box(120, 24), VIEW, {"left": 1133, "top": 104, "side": "left"}),  # 1313 > 1312
        "flip lands exactly on the edge": (rect(222, 100), box(200, 24), narrow, {"left": 8, "top": 104, "side": "left"}),
        "flip one px short keeps right": (rect(221, 100), box(200, 24), narrow, {"left": 92, "top": 104, "side": "right"}),   # 7 < 8 이라 못 뒤집는다
        "neither side fits": (rect(8, 100), box(150, 24), box(200, 900), {"left": 42, "top": 104, "side": "right"}),
        "wider than the window": (rect(8, 100), box(120, 24), box(100, 900), {"left": 8, "top": 104, "side": "right"}),
        "taller than the window": (rect(8, 100), box(120, 1000), VIEW, {"left": 54, "top": 8, "side": "right"}),
        "same height as the usable area": (rect(8, 100), box(120, 884), VIEW, {"left": 54, "top": 8, "side": "right"}),
        "fits in a short window": (rect(8, 100), box(120, 24), tall, {"left": 54, "top": 104, "side": "right"}),
    }
    out = _call(tmp_path, *[("placeBeside", [anchor, size, view]) for anchor, size, view, _ in cases.values()])
    assert len(out) == len(cases) and all(isinstance(r, dict) for r in out)          # 양성 대조: 값이 실제로 돌아왔다
    for (name, (_, _, _, want)), got in zip(cases.items(), out):
        assert got == want, name


def _close(a, b):
    return abs(a - b) < 1e-9


def test_place_beside_keeps_every_anchor_inside_the_window(tmp_path):
    """앵커를 창 안 여러 위치로 훑으며(레일 · 가운데 · 오른쪽 끝, 위에서 아래까지, 창 셋 x 크기 셋) 성질을 잰다:
    결과는 늘 [8, 창 - 8 - 크기] 안(구간이 뒤집히면 8)이고, 세로는 앵커 가운데 맞춤을 그 안으로 당긴 값이며, 오른쪽이 맞으면 오른쪽이고,
    뒤집는 때는 오른쪽이 안 맞고 왼쪽이 맞을 때뿐이며, 어느 한쪽이라도 맞으면 앵커를 가리지 않는다."""
    calls, meta = [], []
    for view in (box(1440, 900), box(1000, 600), box(400, 300)):
        for size in (box(120, 24), box(240, 44), box(300, 500)):
            for x in (8, 100, view["width"] // 2, view["width"] - 60, view["width"] - 40):
                for y in range(0, view["height"] + 20, 13):
                    anchor = rect(x, y)
                    calls.append(("placeBeside", [anchor, size, view]))
                    meta.append((anchor, size, view))
    out = _call(tmp_path, *calls)
    assert len(out) == len(calls) > 2000
    flips = rights = 0
    for (anchor, size, view), got in zip(meta, out):
        w, h = size["width"], size["height"]
        hi_x, hi_y = view["width"] - EDGE - w, view["height"] - EDGE - h
        assert got["side"] in ("right", "left")
        assert EDGE <= got["left"] <= max(EDGE, hi_x) and EDGE <= got["top"] <= max(EDGE, hi_y), (anchor, size, view, got)
        ideal = (anchor["top"] + anchor["bottom"]) / 2 - h / 2
        assert _close(got["top"], min(max(ideal, EDGE), hi_y) if hi_y >= EDGE else EDGE), (anchor, size, view, got)
        right_fits = anchor["right"] + RAIL_GAP <= hi_x
        left_at = anchor["left"] - RAIL_GAP - w
        if right_fits:
            rights += 1
            assert got["side"] == "right" and _close(got["left"], max(EDGE, anchor["right"] + RAIL_GAP)), (anchor, size, view, got)
        elif left_at >= EDGE:
            flips += 1
            assert got["side"] == "left" and _close(got["left"], min(left_at, max(EDGE, hi_x))), (anchor, size, view, got)
        else:
            assert got["side"] == "right" and _close(got["left"], min(max(anchor["right"] + RAIL_GAP, EDGE), max(EDGE, hi_x))), (anchor, size, view, got)
        if right_fits or left_at >= EDGE:                             # 어느 쪽이든 맞으면 앵커를 가리지 않는다
            assert got["left"] >= anchor["right"] or got["left"] + w <= anchor["left"], (anchor, size, view, got)
    assert rights > 100 and flips > 50                                # 훑기가 두 갈래를 다 지났다


def test_place_popover_aligns_to_the_trigger_bottom_and_caps_the_height(tmp_path):
    """팝오버 자리 - 레일 오른쪽 8px(항목 [8, 40] 이면 left 56). 아래 묶음의 큰 팝오버는 트리거의 아래 끝에 맞춰 위로 자란다(top + 높이 == anchor.bottom).
    창보다 큰 팝오버는 maxHeight 가 창 높이 - 16 이고 top 이 8 이다. 위에 있는 트리거는 위 가장자리에서, 맨 아래 앵커는 아래 가장자리에서 당긴다.
    오른쪽 끝에서는 왼쪽으로 뒤집는다."""
    menu = rect(8, 860)                                               # 맨 아래 항목 - 아래 끝 892 = 창 - 8
    cases = {
        "menu": (menu, box(200, 160), VIEW, {"left": 56, "top": 732, "maxHeight": 884, "side": "right"}),
        "usage grows upward": (menu, box(384, 600), VIEW, {"left": 56, "top": 292, "maxHeight": 884, "side": "right"}),
        "exactly the usable height": (menu, box(384, 884), VIEW, {"left": 56, "top": 8, "maxHeight": 884, "side": "right"}),
        "taller than the window": (menu, box(384, 1000), VIEW, {"left": 56, "top": 8, "maxHeight": 884, "side": "right"}),
        "trigger higher up pulls down": (rect(8, 40), box(200, 160), VIEW, {"left": 56, "top": 8, "maxHeight": 884, "side": "right"}),   # 72 - 160 < 8
        "trigger below the bottom margin": (rect(8, 868), box(200, 160), VIEW, {"left": 56, "top": 732, "maxHeight": 884, "side": "right"}),  # 900 - 160 = 740 -> 732
        "right edge flips": (rect(1400, 860), box(200, 160), VIEW, {"left": 1184, "top": 732, "maxHeight": 884, "side": "left"}),
        "short window": (menu, box(200, 160), box(1440, 600), {"left": 56, "top": 432, "maxHeight": 584, "side": "right"}),
        "no room at all": (menu, box(200, 160), box(1440, 10), {"left": 56, "top": 8, "maxHeight": 0, "side": "right"}),
    }
    out = _call(tmp_path, *[("placePopover", [anchor, size, view]) for anchor, size, view, _ in cases.values()])
    assert len(out) == len(cases) and all(isinstance(r, dict) for r in out)
    for (name, (_, _, _, want)), got in zip(cases.items(), out):
        assert got == want, name
    assert out[0]["top"] + 160 == menu["bottom"] and out[1]["top"] + 600 == menu["bottom"]        # 아래 끝이 트리거의 아래 끝


def test_place_popover_keeps_every_anchor_inside_the_window(tmp_path):
    """팝오버를 앵커 여러 위치로 훑으며 성질을 잰다: maxHeight == max(0, 창 높이 - 16), 쓰는 높이 h = min(높이, maxHeight), top 은 [8, 창 - 8 - h] 안이고
    아래 끝(top + h)은 트리거의 아래 끝을 그 안으로 당긴 값이며, 가로는 툴팁과 같은 규칙에 간격만 16이다."""
    calls, meta = [], []
    for view in (box(1440, 900), box(1000, 600), box(400, 300)):
        for size in (box(200, 160), box(384, 520), box(240, 1000)):
            for x in (8, 100, view["width"] - 40):
                for y in range(0, view["height"] + 20, 13):
                    anchor = rect(x, y)
                    calls.append(("placePopover", [anchor, size, view]))
                    meta.append((anchor, size, view))
    out = _call(tmp_path, *calls)
    assert len(out) == len(calls) > 800
    for (anchor, size, view), got in zip(meta, out):
        w = size["width"]
        max_height = max(0, view["height"] - 2 * EDGE)
        h = min(size["height"], max_height)
        hi_x = view["width"] - EDGE - w
        assert got["maxHeight"] == max_height and got["side"] in ("right", "left")
        assert EDGE <= got["left"] <= max(EDGE, hi_x), (anchor, size, view, got)
        assert EDGE <= got["top"] and got["top"] + h <= view["height"] - EDGE, (anchor, size, view, got)
        assert _close(got["top"] + h, min(max(anchor["bottom"], EDGE + h), view["height"] - EDGE)), (anchor, size, view, got)
        if anchor["right"] + POPOVER_OFFSET <= hi_x:
            assert got["side"] == "right" and _close(got["left"], max(EDGE, anchor["right"] + POPOVER_OFFSET)), (anchor, size, view, got)



def test_pin_edge_pins_the_bottom_under_a_trigger_and_the_top_when_pulled_down(tmp_path):
    """고정한 끝(D576) - 트리거 아래 끝에 맞춘 팝오버는 아래 끝으로 고정하고 maxHeight 를 그 위의 자리로 묶는다. 위 가장자리로 당겨진 자리는 위 끝으로
    고정하고 maxHeight 는 그대로다. 지금 높이에서는 받은 자리 그대로다(bottom = 창 - top - h)."""
    menu = rect(8, 860)                                               # 아래 끝 892 = 창 - 8
    placed = _call(tmp_path, ("placePopover", [menu, box(200, 160), VIEW]), ("placePopover", [rect(8, 40), box(200, 160), VIEW]),
                   ("placePopover", [menu, box(384, 1000), VIEW]),
                   ("placePopover", [rect(8, 500), box(200, 160), VIEW]))
    sizes = [160, 160, 1000, 160]
    out = _call(tmp_path, *[("pinEdge", [place, h, VIEW]) for place, h in zip(placed, sizes)])
    assert out[0] == {"bottom": 8, "maxHeight": 884}                  # 메뉴: 아래 끝 892 고정, 위로 732 + 160 - 8 = 884 까지 자랄 자리
    assert out[1] == {"top": 8, "maxHeight": 884}                     # 위의 트리거: 위 끝 고정, 아래로 자란다
    assert out[2] == {"top": 8, "maxHeight": 884}                     # 창보다 큰 몸통: 위 끝에서 창 높이 - 16
    assert out[3] == {"bottom": 368, "maxHeight": 524}                # 가운데 트리거(아래 끝 532): 위 가장자리까지 532 - 8 만큼만 자란다


def test_pin_edge_keeps_the_box_inside_the_window_however_the_body_grows(tmp_path):
    """성질 - 앵커 · 크기 · 창을 훑어, 고정한 상자가 (1) 지금 높이에서 받은 자리 그대로이고 (2) 몸통이 그 maxHeight 까지 얼마로 자라든 다시 놓지 않아도
    [EDGE, 창 - EDGE] 안에 있다. 다시 놓기 전의 한 프레임이 창 밖에 그려지지 않는다는 뜻이다."""
    calls, meta = [], []
    for view in (box(1440, 900), box(1000, 600), box(400, 300), box(1280, 200)):
        for size in (box(200, 160), box(384, 520), box(240, 1000), box(330, 250)):
            for y in range(0, view["height"] + 20, 23):
                calls.append(("placePopover", [rect(8, y), size, view]))
                meta.append((size, view))
    placed = _call(tmp_path, *calls)
    pinned = _call(tmp_path, *[("pinEdge", [place, size["height"], view]) for place, (size, view) in zip(placed, meta)])
    assert len(pinned) == len(calls) > 300
    for place, (size, view), pin in zip(placed, meta, pinned):
        vh = view["height"]
        h = min(size["height"], place["maxHeight"])
        assert set(pin) in ({"top", "maxHeight"}, {"bottom", "maxHeight"}), pin
        assert pin["maxHeight"] <= place["maxHeight"] and h <= pin["maxHeight"], (place, size, view, pin)
        top_now = pin["top"] if "top" in pin else vh - pin["bottom"] - h
        assert _close(top_now, round(place["top"])), (place, size, view, pin)              # 지금은 받은 자리 그대로
        for grown in (h, (h + pin["maxHeight"]) / 2, pin["maxHeight"]):                   # 다시 놓기 전에 자란 몸통
            top = pin["top"] if "top" in pin else vh - pin["bottom"] - grown
            if vh >= 2 * EDGE:
                assert top >= EDGE - 1e-9 and top + grown <= vh - EDGE + 1e-9, (place, size, view, pin, grown)


# ── 상수 · 순수성 ────────────────────────────────────────────────────────────

def test_the_constants_and_the_export_surface_are_pinned(tmp_path):
    """상수를 바꾸면 빨개진다: OPEN_DELAY 300 · WARM_MS 500 · CLOSE_DELAY 100 · EDGE 8 · RAIL_PAD 8 · TOOLTIP_GAP 6 · POPOVER_GAP 8.
    내보내는 이름은 부품이 import 하는 것 그대로다(이름이 늘거나 줄면 부품이 깨진다)."""
    names = ("OPEN_DELAY", "WARM_MS", "CLOSE_DELAY", "EDGE", "RAIL_PAD", "TOOLTIP_GAP", "POPOVER_GAP")
    *values, exports = _call(tmp_path, *[(name, []) for name in names], ("$exports", []))
    assert dict(zip(names, values)) == {"OPEN_DELAY": 300, "WARM_MS": 500, "CLOSE_DELAY": 100, "EDGE": 8,
                                        "RAIL_PAD": 8, "TOOLTIP_GAP": 6, "POPOVER_GAP": 8}
    assert exports == EXPORTS


def _scan(tmp_path, source):
    _babel()
    target = source
    if isinstance(source, str):
        target = tmp_path / "scanned.js"
        target.write_text(source, encoding="utf-8")
    proc = _exec(tmp_path, "rail-purity.cjs", PURITY_SCANNER, FRONTEND, target)
    return json.loads(proc.stdout)


def test_the_module_reads_no_clock_and_touches_no_dom_react_or_timer(tmp_path):
    """모듈은 순수다 - import 가 하나도 없고(React 도 부품도 없다), 동적 import · 시계(`Date` `performance`) · 타이머 · DOM · `Math.random` 도 안 쓴다.
    노드가 `import()` 로 그대로 부를 수 있어야 하고 시각은 부르는 쪽이 넘긴다. 양성 대조: 읽은 코드가 비지 않았고 열세 이름이 내보내진다.
    음성 대조: 어긴 사본은 잡고, 주석에만 있는 낱말과 같은 이름의 지역 변수는 안 잡는다."""
    real = _scan(tmp_path, MODULE)
    assert real["statements"] >= 15 and real["exported"] == EXPORTS, real          # 코드가 실제로 읽혔다
    assert real["imports"] == [] and real["dynamicImports"] == 0 and real["globals"] == [] and real["random"] == 0, real

    broken = _scan(tmp_path, "import React from 'react'\n"
                             "export const a = () => Date.now() + performance.now()\n"
                             "export const b = (fn) => setTimeout(fn, 5)\n"
                             "export const c = () => document.body\n"
                             "export const d = () => Math.random()\n"
                             "export const e = () => import('./x.js')\n"
                             "export const f = () => Math['random']()\n")
    assert broken["imports"] == ["react"] and broken["dynamicImports"] == 1 and broken["random"] == 2
    assert {"Date", "performance", "setTimeout", "document"} <= set(broken["globals"])

    clean = _scan(tmp_path, "// Date.now() performance.now() setTimeout document Math.random() import x from 'y'\n"
                            "/* window.requestAnimationFrame */\n"
                            "const performance = 1\n"
                            "export const ok = () => performance + Math.min(1, 2)\n")
    assert clean["globals"] == [] and clean["random"] == 0 and clean["imports"] == [] and clean["exported"] == ["ok"]


# ── 무작위 걸음 ──────────────────────────────────────────────────────────────

SEEDS = [1, 2, 3, 7, 20261023]
FUZZ_STEPS = 3000
REQUIRED_COVERAGE = ("openedOnTick", "openedOnEvent", "swapped", "closedOnTick", "closedOnEvent", "held", "blocked", "tip", "sameRef", "newRef")


def _fuzz(tmp_path, module=MODULE):
    return json.loads(_exec(tmp_path, "rail-fuzz.mjs", FUZZ_RUNNER, module, json.dumps(SEEDS), FUZZ_STEPS).stdout)


def test_random_event_walks_keep_the_state_consistent(tmp_path):
    """무작위 걸음 - 고정 시드 다섯의 사건 열(포인터 · 툴팁 위 · 포커스 · Esc · 누름 · dismiss · 팝오버 · tick · 모르는 사건, 시각은 0 ~ 2000ms 씩 건너뛰고
    타이머는 제때 깨우거나 건너뛴다)을 먹여 단계마다 불변식을 잰다: 보이면 열기 예약이 없고, 안 보이면 닫기 예약이 없으며, 팝오버가 열려 있으면 아무것도 안 돌고,
    접힌 항목은 포인터나 포커스가 있는 동안만 접혀 있고 보이지 않으며, 예약은 앞날이고, 깨울 시각에 깨우면 정확히 그 일이 일어나고 그 전에는 아무 일도 없다.
    같은 입력은 같은 출력이고(결정적), 한 사건 뒤의 상태는 같은 시각의 tick 에 안 변한다(정착). 양성 대조: 걸음 수와 갈래 적중이 0 이 아니다.
    음성 대조: 늘 새 객체를 돌려주는 사본과 없는 포인터를 접힌 항목으로 만드는 사본은 위반으로 잡힌다."""
    result = _fuzz(tmp_path)
    assert result["violations"] == [] and result["violationCount"] == 0, result["violations"]
    cover = result["cover"]
    assert cover["steps"] >= len(SEEDS) * FUZZ_STEPS                   # 걸음이 실제로 돌았다
    assert all(cover[key] > 0 for key in REQUIRED_COVERAGE), cover       # 열림 · 바뀜 · 닫힘 · 접힘 · 막힘이 다 지나갔다

    link = MODULE.as_uri()
    copying = tmp_path / "copying.js"
    copying.write_text(f"import * as real from '{link}'\n"
                       "export const initialTooltipState = real.initialTooltipState\n"
                       "export const nextWake = real.nextWake\n"
                       "export const tooltipStep = (state, event, now) => ({ ...real.tooltipStep(state, event, now) })\n", encoding="utf-8")
    ghost = tmp_path / "ghost.js"
    ghost.write_text(f"import * as real from '{link}'\n"
                     "export const initialTooltipState = real.initialTooltipState\n"
                     "export const nextWake = real.nextWake\n"
                     "export const tooltipStep = (state, event, now) => {\n"
                     "  const next = real.tooltipStep(state, event, now)\n"
                     "  return event && event.type === 'escape' ? { ...next, held: ['ghost'] } : next\n"
                     "}\n", encoding="utf-8")
    assert "new object for an unchanged state" in _fuzz(tmp_path, copying)["kinds"]
    assert "stale held" in _fuzz(tmp_path, ghost)["kinds"]
