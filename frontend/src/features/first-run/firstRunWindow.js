export const CLOSED = Object.freeze({ open: false })
const OPEN = Object.freeze({ open: true })

const NEXT = { open: OPEN, done: CLOSED, skip: CLOSED }
const RECORDS = { done: 'completed', skip: 'skipped' }
const DECIDE_MS = 4000

export const reduce = (state, event) => NEXT[event?.type] || state

export const recordFor = (state, event) => (state?.open ? RECORDS[event?.type] || null : null)

export const shouldAutoOpen = ({ firstRoot, record }) => firstRoot === true && record?.auto_open === true

/** 머리의 두 문장 `[밝은 글, 흐린 글]` - `settled` 는 이 PC 를 다 찾아봤는가, `checking` 은 로그인을 아직 확인하는가, `found` 와 `ready` 는 찾은 에이전트와 쓸 수 있는 에이전트의 수,
 *  `finished` 는 물은 것에 다 답했는가 */
export function headline({ settled = false, checking = false, found = 0, ready = 0, finished = false }) {
  const agents = `${ready} ${ready === 1 ? 'agent' : 'agents'} ready.`
  if (finished) return ["You're set.", ready > 0 ? agents : 'Add agents any time in Agent Hub.']
  if (ready > 0) return ['Welcome to Nabla.', agents]
  if (!settled || checking) return ['Welcome to Nabla.', 'Finding your agents.']
  return ['Welcome to Nabla.', found > 0 ? 'Connect an agent to start.' : 'Install an agent to start.']
}

export function createFirstRunWindow(deps) {
  let state = CLOSED
  let asked = false
  let settle
  const settled = new Promise((done) => { settle = done })
  const listeners = new Set()

  const dispatch = (event) => {
    const record = recordFor(state, event)
    const next = reduce(state, event)
    if (next === state) return
    state = next
    listeners.forEach((fn) => { try { fn() } catch (error) { console.error('first-run: a subscriber threw', error) } })
    if (record) Promise.resolve().then(() => deps.saveRecord(record)).catch((error) => console.error('first-run: the choice was not saved', error))
  }

  return {
    getState: () => state,
    subscribe(fn) {
      listeners.add(fn)
      return () => { listeners.delete(fn) }
    },
    open: () => dispatch({ type: 'open' }),
    done: () => dispatch({ type: 'done' }),
    skip: () => dispatch({ type: 'skip' }),
    async autoOpen({ firstRoot }) {
      if (firstRoot === false) settle()
      if (asked || firstRoot !== true) return false
      asked = true
      let record = null
      try { record = await deps.readRecord() } catch { record = null }
      const opens = shouldAutoOpen({ firstRoot, record }) && !state.open
      if (opens) dispatch({ type: 'open' })
      settle()
      return opens
    },
    /** 창이 스스로 설지 정해지면 끝난다 - 끝내 모르면 `ms` 뒤에 끝난다 */
    decided: (ms = DECIDE_MS) => Promise.race([settled, new Promise((done) => { setTimeout(done, ms) })]),
  }
}
