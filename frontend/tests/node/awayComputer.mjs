// 카드가 묻는 본인의 다른 컴퓨터(D886) - `api.js` 는 진짜이고 `fetch` 만 그 컴퓨터를 흉내 낸다. away-builder · away-cards · new-agent-there 의 세 시험이 함께 쓴다. 이 컴퓨터에 묻는 요청이 하나라도 나가면 떨어진다.
import assert from 'node:assert/strict'
import path from 'node:path'
import { build } from 'esbuild'

const STUBS = {
  placeOpener: 'export const subscribeChatShown = () => () => {}, chatShownNow = () => true, openPlace = () => true',
  appConnections: 'export const appConnections = { catalog: { current: () => globalThis.__apps, subscribe: () => () => {} } }',
  runtimePairing: 'export const connectPairing = () => ({})',
  native: 'export const startNativeRuntime = (host) => ({ host })',
}
const MODULES = ['agentsThere', 'awayBuilder', 'awayRoutines', 'runtimeHost']

async function load() {
  const { outputFiles: [out] } = await build({
    stdin: { contents: MODULES.map((name) => `export * from '../../src/features/chat/${name}.js'`).join(';'), resolveDir: import.meta.dirname },
    bundle: true, format: 'esm', platform: 'node', write: false, jsx: 'automatic',
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}' }, banner: { js: 'const emptyGlob = () => ({});' },
    plugins: [{
      name: 'stubs',
      setup(b) {
        b.onResolve({ filter: /\/(placeOpener|appConnections|runtimePairing)\.js$|web\/native$/ }, (args) => ({ path: path.basename(args.path, '.js'), namespace: 'stub' }))
        b.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path: id }) => ({ contents: STUBS[id] }))
      },
    }],
  })
  return import(`data:text/javascript;base64,${Buffer.from(out.text).toString('base64')}`)
}
export const { agentsThere, awayBuilder, awayRoutines, provideRuntimeBuilder, provideRuntimeRoutines, setRuntimeComputers, startRuntime } = await load()

/** 문의 거절 - 아무것도 하지 않았다 */
export const DOOR = { computer_offline: [503, 'That computer is off or not connected'], client_not_approved: [403, "That computer hasn't approved this one"], remote_access_needed: [403, 'Allow Remote access for this computer there first'],
  update_needed: [409, 'Update Nabla on that computer to do this from here'], not_connected: [409, 'Connect to that computer first'], unreachable: [502, 'Could not reach that computer'], busy: [429, 'Try again in a moment'] }
/** 답을 듣지 못했다 - 했을 수 있다 */
export const LOST = { connection_lost: [502, 'The connection was lost, so check that computer before you try again'], computer_slow: [504, 'That computer took too long'], computer_failed: [502, 'That computer could not answer'],
  answer_too_large: [502, 'The answer was too large'] }
export const said = (table, code) => [table[code][0], { code, detail: table[code][1] }]
/** 답이 없는 셋 - 문이 그렇게 말했거나, 요청이 끊겼거나, 이 앱이 터졌다 */
export const UNHEARD = [...Object.keys(LOST).map((code) => [code, said(LOST, code)]), ['no answer', null], ['this app failed', [500, { detail: 'boom' }]]]

/** 물은 것 `[길, 본문?]` 들, 차례로 */
export const asked = []
let answers = {}
let count = 0
/** 새 컴퓨터 하나의 이름 - `there` 는 `{ 'GET new-agents': [상태, 본문] | (본문) => … }` 이고, 고치면 다음 물음부터 그렇게 답한다 */
export function computer(there) {
  answers = there
  return `laptop-${count += 1}`
}
/** 시험마다 새로 - 물은 것을 비우고 `fetch` 를 그 컴퓨터로 */
export function fresh() {
  asked.length = 0
  globalThis.__apps = null
  globalThis.fetch = async (url, { method = 'GET', body } = {}) => {
    const at = String(url).match(/^\/api\/computers\/laptop-\d+\/api\/(.*)$/)
    assert.ok(at, `asked this computer: ${url}`)
    const key = `${method} ${at[1]}`
    asked.push(body ? [key, JSON.parse(body)] : [key])
    let answer = answers[key]
    if (typeof answer === 'function') answer = await answer(body && JSON.parse(body))
    if (!answer) throw new TypeError('Failed to fetch')
    return new Response(JSON.stringify(answer[1]), { status: answer[0], headers: { 'content-type': 'application/json' } })
  }
}
export const read = async (source) => {
  const stop = source.subscribe(() => {})
  while (!['ready', 'failed'].includes(source.current().phase)) await new Promise((resolve) => setImmediate(resolve))
  stop()
  return source.current()
}
export const failure = (promise) => promise.then(() => assert.fail('it was done'), ({ message, cause, unreached }) => ({ message, cause, unreached }))
