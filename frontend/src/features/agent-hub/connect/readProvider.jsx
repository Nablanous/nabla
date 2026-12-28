// Chat 의 연결 카드가 보이는 한 벌(계약 6절의 `ProviderLook`) - Providers 화면이 읽는 라우트를 읽는다. 카드가 처음 부를 때 내려받는다(chat/chatBuilder.js).
// 이어졌는지는 서버의 한 줄(`connectable`)과 엔진이 스스로 시작해 본 확인이 정하고, 이어진 것은 더 읽지 않는다. 키는 저장됐는지만 읽는다 - 값은 어느 답에도 없다.
import { api } from '../../../api.js'
import { askAnswer, keepAnswer } from '../../../lib/lastAnswers.js'
import { refreshRegistry } from '../../../lib/liveData.js'
import { hasEmail } from '../../../lib/privateText.js'
import { chatStarts } from '../chatEngines.js'
import { leftThere, providerNamed, providerRow, stepLeft } from './connectCard.js'
import { SUBSCRIPTIONS } from './connectModel.js'
import { ConnectLogo } from './ConnectParts.jsx'

const IN_CHAT = ['chat', 'chat_only']
// 까닭이 되지 않는 거절 - 앞의 둘은 스스로 풀리고, 셋째는 Chat 에 없는 하네스라는 말뿐이라 무엇이 남았는지 말하지 않는다
const NO_REASON = ['account_unverified', 'engine_starting', 'unsupported_base']

// 다시 읽어도 같은 부품이라 로고가 새로 서지 않는다
const icons = new Map()
function iconOf(harness) {
  if (!icons.has(harness)) icons.set(harness, ({ size }) => <ConnectLogo harness={harness} size={size} />)
  return icons.get(harness)
}

/** 이 창이 곧 열린다 - 같은 답으로 줄이 선 채 열리게 둔다(lastAnswers.js) */
async function keeping(name, read) {
  const asked = askAnswer()
  const answer = await read
  keepAnswer(name, answer, asked)
  return answer
}

/** 그 이름의 줄과 지금 도는지 `{found, refusal, works, why}` - `works` 가 거짓인데 `why` 도 비면 아직 할 일이 남았거나 확인하는 중이다. 서버는 남은 일이 없다는 것까지만 안다:
 *  깔렸고 키도 있는데 시작하지 못하는 PC 가 있어, Chat 에서 도는 것은 엔진이 시작해 본 뒤에야 이어진 것이다. `listed` 와 `engines` 는 묻는 곳이다 */
export async function providerNow(name, { listed = api.engine.agents, engines = api.engine.engines } = {}) {
  const { agents = [], installed = [], connectable = [] } = await listed()
  const found = providerNamed(connectable, name)
  const refusal = (found?.agentId && [...installed, ...agents].find(({ agentId }) => agentId === found.agentId)?.refusal) || null
  if (!found?.connected) return { found, refusal, works: false, why: refusal && !NO_REASON.includes(refusal.code) ? refusal.message : '' }
  return { found, refusal, ...(IN_CHAT.includes(found.worksIn) ? chatStarts(await engines(), found.agentId) : { works: true, why: '' }) }
}

/** 카드가 그리는 한 벌 - 남은 걸음은 아직 비어 있다 */
function lookOf(name, { found, works, why }) {
  if (!found) throw new Error(`Nabla can't connect ${name}`)
  const { id, agentId, worksIn } = found
  return { id, name: SUBSCRIPTIONS.find((row) => row.harness === id)?.name || found.name, icon: iconOf(id), worksIn, agentId, connected: works,
    step: null, why: why || null, command: null, guide: null, note: null }
}

/** 본인의 다른 컴퓨터에 그 공급자가 이어졌는가(D886). `there` 는 그 컴퓨터의 답이다 - 여기서 하는 걸음은 로그인뿐이고(D883), 나머지는 그 컴퓨터 앞에서 할 일을 한 줄로 말한다 */
export async function readProviderThere(name, there) {
  const now = await providerNow(name, { listed: () => there, engines: () => there.engines })
  const look = lookOf(name, now)
  const { step, why } = now.found.connected ? look : leftThere({ ...now, status: there.statuses[look.agentId] })
  return { ...look, step, why: why && !hasEmail(why) ? why : null }
}

export async function readProvider(name) {
  const now = await providerNow(name)
  const look = lookOf(name, now)
  const { found: { id, connected }, refusal } = now
  if (connected) return look
  const [catalog, { roster }, { keys }] = await Promise.all([keeping('agent-catalog', api.agentCatalog()), refreshRegistry(), keeping('api-keys', api.apiKeys())])
  const row = providerRow(id, catalog, roster)
  const step = stepLeft(row, {
    status: row?.agentId ? await api.agentStatus(row.agentId).catch(() => null) : undefined,
    keySaved: Boolean(row?.key && keys?.some((key) => key.env === row.key && key.configured)),
    refusal,
  })
  if (step !== 'install') return { ...look, step, why: step ? null : look.why }
  // 이 PC 의 명령이 없고 WSL 의 것만 있으면 창이 그 배포판의 셸에 쳐 둔다
  const typed = row.typed || (row.install?.wsl ? row.install : null)
  const offer = typed ? null : (await api.agentVersion(id)).offer
  return { ...look, step, why: null, command: typed?.command || offer?.install || null, guide: offer?.guide || row.website || null, note: offer?.note || null }
}
