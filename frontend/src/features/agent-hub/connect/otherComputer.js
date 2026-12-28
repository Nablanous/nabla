// 본인의 다른 컴퓨터의 제공자 목록(D883)의 순수 판정 - 그 컴퓨터가 준 계정(`GET …/api/provider-accounts`)을 제공자마다 묶고, 이 PC 의 목록(connectModel.js)과 같은 낱말로 읽는다.
// React 도 fetch 도 부르지 않는다(노드 시험이 표로 잰다 - tests/node/other-computer.test.mjs).
//
// 확인하지 못한 것을 됐다고 말하지 않는다: 그 컴퓨터가 확인한 로그인만 `Signed in` 이고, 로그인을 알 수 없는 CLI 는 `Installed` 다.
import { SUBSCRIPTIONS, accountTitle, accountsWord, signedInAs } from './connectModel.js'

const plan = (harness) => SUBSCRIPTIONS.find((s) => s.harness === harness && harness) || null

/** 계정 하나의 `{ said, meta, out, again }` - `said` 는 왼쪽 줄이 모으는 짧은 상태, `out` 은 켜 둔 계정이 로그아웃됐다, `again` 은 로그인된 채다 */
function reading({ harness, enabled, status }) {
  const st = status || {}
  const ready = plan(harness)?.ready
  const say = (word, { tone = 'unknown', calm = false, meta = word } = {}) => ({ said: { word, tone, calm }, meta, out: false, again: false })
  if (!enabled) return say('Off')
  if (st.installed === false) return say('Not installed')
  if (st.uniqueness_verified === false || st.checking === true) return say('Checking sign-in', { calm: true })
  if (st.duplicate_of) return say('Already connected', { tone: 'warn' })
  if (st.logged_in === true) return { ...say(ready || 'Signed in', { tone: 'ok', calm: true, meta: ready || signedInAs(st) }), again: true }
  if (st.logged_in === false) return { ...say(st.key === 'missing' ? 'Key missing' : 'Signed out', { tone: 'warn' }), out: true }
  return say('Installed', { calm: true })
}

/**
 * 계정 줄 하나 - `computer` 는 그 컴퓨터의 이름이다.
 *   button  Sign in 단추 · menu ⋯ 안의 로그인(이미 로그인됐거나 확인할 수 없는 계정) · signsOut 로그인된 채일 수 있고, 시작하면 그 계정이 먼저 로그아웃된다(사람에게 묻고 시작한다)
 *   여기서 끝낼 수 없는 로그인(`sign_in` 이 없다)은 단추 대신 어디서 하는지를 말한다
 */
function accountLine(account, computer) {
  const { said, meta, out, again } = reading(account)
  const can = Boolean(account.sign_in) && account.enabled && account.status?.installed !== false && !account.status?.duplicate_of
  return {
    id: account.id, said, on: account.enabled, title: accountTitle({ title: account.title || account.name, distro: account.wsl }),
    meta: out && !can ? `${meta} · Sign in on ${computer}` : meta,
    button: can && out ? 'Sign in' : null,
    menu: can && !out ? (again ? 'Sign in again' : 'Sign in') : null,
    signsOut: can && !out && account.sign_in.signs_out === true,
  }
}

/** 제공자마다 하나 `{ id, harness, name, brief, off, lines }` - 구독의 차례, 그 뒤는 그 컴퓨터가 준 차례다. 하네스를 모르는 등록은 저마다 하나다 */
export function otherProviders(accounts, computer) {
  const groups = new Map()
  for (const account of accounts) {
    const id = account.harness || `agent:${account.id}`
    if (!groups.has(id)) groups.set(id, [])
    groups.get(id).push(account)
  }
  const order = (harness) => { const at = SUBSCRIPTIONS.findIndex((s) => s.harness === harness); return at < 0 ? SUBSCRIPTIONS.length : at }
  return [...groups].map(([id, list]) => {
    const { harness } = list[0]
    // 계정이 아닌 등록이 먼저다 - 이 PC 의 목록도 그 차례다
    const lines = [...list].sort((a, b) => Number(a.account) - Number(b.account)).map((account) => accountLine(account, computer))
    return { id, harness, name: plan(harness)?.name || list[0].name, brief: accountsWord(lines), off: lines.every((line) => !line.on), lines }
  }).sort((a, b) => order(a.harness) - order(b.harness))
}

/** 다시 물으면 될 수 있는 실패인가 - 연결이 잠깐 끊겼거나 그 컴퓨터가 바쁘다. 그 컴퓨터가 거절한 것은 되묻지 않는다 */
export const passing = (error) => !error?.status || ['connection_lost', 'unreachable', 'computer_offline', 'computer_slow', 'busy'].includes(error.code)

/** 로그인 하나의 번호 - 사람이 누를 때마다 새로 짓는다. `crypto.randomUUID` 는 https 와 localhost 에만 있어, 같은 네트워크의 http 로 연 화면에서도 되는 것을 쓴다 */
export const newAttempt = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('')
