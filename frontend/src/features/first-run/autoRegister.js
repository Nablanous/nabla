// 앱이 열릴 때의 자동 등록(D498 — D151 1 개정) - React 도 api 도 모르는 순수 오케스트레이션과 작은 저장소.
//
// 하는 일은 한 번뿐이다: ① 등록 수를 읽고(before) ② `adopt-all` 을 부르고 ③ 들인 것이 있으면 로스터를 다시 읽는다(카드가 서고 찾는 중이 끝난다).
// ④ 알림은 `noticeFor` 가 정한다: 등록이 0 이던 뿌리(안내 카드)는 들인 편의 로그인 상태를 읽은 뒤에, 그 밖(토스트)은 응답만으로 곧바로 - 다시 읽기를 기다리지 않는다.
// 부르는 쪽(`useAutoRegister.js`)이 진짜 `api` · 공용 저장소를 꽂고, 시험(`test_first_run_auto_register_logic.py`)이
// 가짜를 꽂아 순서 · 한 번 · 조용한 실패를 노드로 잰다. 그래서 이 파일은 import 가 `./notice.js` 하나뿐이다.
//
// 신뢰 규칙은 D110 · D151 그대로다 - 모델을 부르지 않고 프로브도 하지 않으며 `confirm` 을 보내지 않는다(`adopt()` 는 인자가 없다). 사람 없이 도는 길이라
// 어느 단계가 실패해도 화면을 빨갛게 만들지 않고 조용히 넘어간다(사용자는 자기가 안 시킨 일의 오류를 볼 까닭이 없다). 손으로 Add 하는 길과 Rescan 은 그대로 열려 있다.
import { addedAgents, noticeFor, registeredCount } from './notice.js'

/** 들인 에이전트의 로그인 상태를 기다리는 시간 - 지나면 읽은 것만으로 안내를 낸다(상태 서버가 늦어도 안내가 갇히지 않는다). */
export const STATUS_WAIT_MS = 8000

const IDLE = Object.freeze({ looking: false, adopted: false, notice: null, dismissed: false, settledSeq: 0, firstRoot: null })

/**
 * @param {object} deps
 * @param {() => Promise<Array>}   deps.readRoster  등록 에이전트 목록을 읽는다(공용 저장소 - 도는 읽기에 합쳐진다). 못 읽으면 던진다.
 * @param {() => Promise<object>}  deps.adopt       `POST /api/registry/roster/adopt-all`. 인자도 본문도 없다(`confirm` 을 못 보낸다).
 * @param {() => Promise<void>}    deps.refresh     들인 뒤의 다시 읽기(force) - 카드가 바로 서게.
 * @param {(id: string) => Promise<object|null>} deps.readStatus  한 편의 상태(`logged_in`). 모델을 부르지 않는다.
 * @param {number} [deps.statusWaitMs]
 * @returns {{ start(): Promise<void>, dismiss(): void, getState(): object, subscribe(fn: Function): Function }}
 */
export function createAutoRegister(deps) {
  let state = IDLE
  let run = null
  const listeners = new Set()
  const set = (patch) => {
    state = { ...state, ...patch }
    // 한 구독자(화면의 한 곳)의 오류가 흐름도 다른 구독자도 막지 않게 가른다 - 앱이 열릴 때 도는 일은 어떤 경우에도 거절되지 않고 찾는 중이 남지 않는다
    listeners.forEach((fn) => { try { fn() } catch (error) { console.error('first-run: a subscriber threw', error) } })
  }
  // 찾는 중이 끝났다
  const settle = () => { if (state.looking) set({ looking: false }) }
  // 들인 것이 있어 로스터를 다시 읽는 일까지 끝났다 - 찾는 중도 함께 끝나고, 번호가 올라 Agents 탭이 스캔 표 · Setup 띠를 다시 읽는다.
  // 들인 것이 없으면 읽을 것도 없으니 이 길로 오지 않는다(번호가 그대로라 탭의 스캔은 되풀이되지 않는다)
  const settleAdded = () => set({ looking: false, settledSeq: state.settledSeq + 1 })

  const publish = (notice) => { if (notice.kind !== 'none') set({ notice }) }

  async function body() {
    let before = null
    try { before = registeredCount(await deps.readRoster()) } catch { before = null }
    set({ firstRoot: before === 0 })
    let out = null
    try { out = await deps.adopt() } catch { out = null }
    const added = addedAgents(out)
    if (!added.length) return
    set({ adopted: true })           // 첫 창은 여기서 찾은 것을 세운다 - 그 줄은 로스터가 아니라 설치 표를 읽는다
    // 카드가 서게 로스터를 다시 읽는다 - 끝나면 찾는 중도 끝난다(실패해도 카드는 다음 읽기에서 따라온다). 안내의 글은 이것을 기다리지 않는다:
    // 이 PC 에서는 다시 읽기가 모델 가용성을 새로 재느라 수 초 걸리고, 토스트는 6초 뒤 닫히므로 늦게 뜨면 놓친다.
    const reread = Promise.resolve().then(() => deps.refresh()).catch(() => { /* 조용히 */ }).then(settleAdded)
    if (before === 0) {
      // 등록이 0 이던 뿌리의 안내는 막힘 줄(로그인)이 들인 편의 상태를 읽어야 정해진다 - 다시 읽기가 끝난 뒤에 낸다
      const statuses = await readStatuses(deps, added)
      await reread
      publish(noticeFor(before, { ...out, statuses }))
    } else {
      // 토스트는 응답만으로 정해진다(로그인 줄이 없다) - 바로 알리고 다시 읽기는 뒤따른다. 등록 수를 못 읽었을 때(null)도 여기다
      publish(noticeFor(before, out))
      await reread
    }
  }

  async function execute() {
    set({ looking: true })           // await 앞에서 선다 - 빈 Agent Hub 에서 찾는 중을 바로 보인다
    try { await body() } catch { /* 자동으로 도는 길 - 조용히 */ } finally { settle() }
  }

  return {
    /** 앱 수명당 한 번 - 거듭 불러도 같은 약속을 돌려준다(StrictMode 의 이중 효과 · 창 안의 여러 마운트). 거절되지 않는다. */
    start() {
      if (!run) run = execute()
      return run
    },
    dismiss() { if (!state.dismissed) set({ dismissed: true }) },
    getState: () => state,
    subscribe(fn) {
      listeners.add(fn)
      return () => { listeners.delete(fn) }
    },
  }
}

// 들인 편마다 상태를 읽는다 - 일부가 늦거나 실패해도 읽은 것만 돌려준다(없는 것은 모름이지 막힘이 아니다, D110)
async function readStatuses(deps, agents) {
  const found = {}
  let timer
  const waited = new Promise((resolve) => { timer = setTimeout(resolve, deps.statusWaitMs ?? STATUS_WAIT_MS) })
  const all = Promise.all(agents.map((agent) => Promise.resolve()
    .then(() => deps.readStatus(agent.id))
    .then((status) => { found[agent.id] = status }, () => { /* 이 편은 모름 */ })))
  try { await Promise.race([all, waited]) } finally { clearTimeout(timer) }
  return { ...found }            // 늦게 오는 응답이 안내를 정한 뒤에 값을 바꾸지 못하게 복사한다
}
