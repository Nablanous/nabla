// Chat 의 연결 카드(D880 - 계약 6절 `nabla_build_provider`)의 순수 판정 - 에이전트가 부른 이름의 공급자를 찾고, Providers 화면과 같은 판정(connectModel.js)으로 남은 한 걸음을 고른다.
// node 시험: frontend/tests/node/connect-card.test.mjs
import { moreAgentRows, providerRowState, subscriptionRows } from './connectModel.js'

const nameKey = (name) => String(name ?? '').toLowerCase().replace(/[^a-z0-9]/g, '')

/** 이을 수 있는 것(`GET /api/engine/agents` 의 `connectable`) 가운데 그 이름의 줄. 엔진의 도구(`buildTools.ts`)처럼 영문자와 숫자만 견준다 -
 *  그런 글자가 없는 이름(`딥시크`)은 아무것도 고르지 않는다 */
export function providerNamed(connectable, name) {
  const wanted = nameKey(name)
  return (wanted && connectable.find((row) => [row.id, row.name, ...(row.also || []), row.agentId].some((known) => nameKey(known) === wanted))) || null
}

/** 그 하네스의 Providers 줄 - 구독 표의 줄이거나 그 밖의 에이전트 줄이다. 어느 쪽도 없으면 null */
export const providerRow = (harness, catalog, roster) => [...subscriptionRows(catalog, roster), ...moreAgentRows(catalog, roster, { off: true })]
  .find((row) => row.harness === harness) || null

/** 줄의 단추 종류(connectModel.js)를 카드와 창이 같이 쓰는 걸음의 이름으로 */
export const stepName = (kind) => (kind === 'hermes-connect' ? 'connect' : kind)

/** 이어지기까지 남은 첫 걸음 - `install` · `key` · `signin` · `connect` · `turn-on` · `add`. Nabla 의 창에서 할 일이 없으면 null 이다. `refusal` 은 Chat 이 그 에이전트를 거절한 까닭이다 */
export function stepLeft(row, { status, keySaved = false, refusal = null } = {}) {
  if (!row) return null
  if (!row.supported) return row.installed ? 'add' : 'install'            // 구독 표 밖의 에이전트 - 로그인은 그 CLI 가 제 화면에서 한다
  const view = providerRowState(row, status, { loaded: !row.agentId || status !== undefined, keySaved })
  if (view.action) return stepName(view.action.kind)
  if (view.on === false) return 'turn-on'
  if (view.state !== 'connected') return null
  return { disabled: 'turn-on', signed_out: 'signin' }[refusal?.code] || null     // CLI 는 되는데 Chat 의 제 스위치나 제 로그인이 남았다
}

const DO_THERE = { not_installed: 'Install it on that computer', key_missing: 'Add its key on that computer', disabled: 'Turn it on from that computer' }

/** 본인의 다른 컴퓨터에서 이어지기까지 남은 것 `{step, why}`(D886) - 로그인만 여기서 하는 걸음이고, 나머지는 그 컴퓨터 앞에서 할 일을 말한다. `status` 는 그 컴퓨터가 말한 설치와 로그인이다 */
export function leftThere({ found, refusal = null, why = '', status = {} }) {
  if (!found.agentId) return { step: null, why: 'Set it up on that computer' }
  if (status.installed === false) return { step: null, why: DO_THERE.not_installed }
  if (status.logged_in === false || refusal?.code === 'signed_out') return { step: 'signin', why: null }
  return { step: null, why: DO_THERE[refusal?.code] || why || null }
}
