// Chat 의 에이전트가 저장한 Routine(D823)의 카드가 따라가는 값과 그 카드의 두 단추. 값은 lib/chatRoutine.js 가 접고 그리는 쪽은 Chat 의 런타임이다(runtimeHost.js 의 `routines`).
// 켜기와 지금 실행은 사람이 카드에서 누른 것만 온다 - 에이전트의 도구에는 이 길이 없다(계약 4.10). 보는 카드가 있고 Chat 이 보이는 동안만 읽고, 이 컴퓨터에 없는 Routine 은 다시 읽지 않는다.
import { api } from '../../api.js'
import { chatRoutine } from '../../lib/chatRoutine.js'
import { effortName } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { friendlyModelLabel } from '../../lib/format.js'
import { commitAgentRoutine, refreshProjects, refreshRegistry, refreshTeams } from '../../lib/liveData.js'
import { runNotice } from '../../lib/routineRows.js'
import { agentRoutineRows } from '../../lib/routinesCopy.js'
import { modelChoicesFor } from '../agent-hub/engineAgent.js'
import { hostSource } from './hostSource.js'

const LOOK_AGAIN_MS = 10_000
const WHILE_RUNNING_MS = 3_000

// 하네스를 엔진의 드라이버 이름으로 - 얼굴이 없는 에이전트(기본 에이전트)는 그 로고로 선다
const DRIVER = { claude: 'claudeAgent' }

/** 그 Routine 의 카드 값 `now` 와 켜는 것이 허락하는 것의 지문 `consent` - 이 컴퓨터에 없으면(다른 컴퓨터의 대화 · 지웠다) null 이다. 이름을 못 읽은 것은 id 로 서므로 카드를 막지 않는다 */
async function read(id) {
  const { routines } = await api.routines()
  const [row] = agentRoutineRows(routines.filter((definition) => definition.id === id))
  if (!row) return null
  const [registry, teams, projects] = await Promise.all([
    refreshRegistry().catch(() => null),
    row.owner.kind === 'team' ? refreshTeams().catch(() => null) : null,
    row.definition.project_id ? refreshProjects().catch(() => null) : null,
  ])
  const roster = registry?.roster || []
  const driverOf = (agentId) => {
    const harness = roster.find((agent) => agent.id === agentId)?.harness_id
    return harness ? DRIVER[harness] || harness : null
  }
  const modelOf = (agentId, chat) => [
    chat.model && friendlyModelLabel(modelChoicesFor(registry?.models, roster.find((agent) => agent.id === agentId)).entry, chat.model),
    effortName(chat.effort),
  ].filter(Boolean).join(' · ')
  return { now: chatRoutine(row, { roster, teams: teams?.rows || [], projects: projects?.projects || [], driverOf, modelOf }), consent: row.definition.consent }
}

const cards = new Map()
function card(id) {
  if (!cards.has(id)) {
    let seen = null
    const source = hostSource(async () => {
      const next = await read(id)
      if (JSON.stringify(next) !== JSON.stringify(seen)) seen = next      // 같은 값이면 앞의 것을 그대로 준다 - 카드를 다시 그리지 않는다
      return seen
    }, { every: (read) => (read === null ? null : read.now.running ? WHILE_RUNNING_MS : LOOK_AGAIN_MS) })
    cards.set(id, { source, follow: { current: () => source.current().data?.now ?? null, subscribe: source.subscribe } })
  }
  return cards.get(id)
}

/** 사람이 누른 것 하나 - 카드에 서 있던 것의 지문을 함께 보낸다. 그사이 에이전트가 하는 일을 바꿨으면 서버가 거절하고(D823), 다시 읽은 새 내용이 카드에 선다 */
async function press(id, doing, request) {
  const { source } = card(id)
  try { return await request(source.current().data?.consent) }
  catch (error) {
    await source.refresh()
    throw new Error(errorText(error, { doing }).line)
  }
}

async function turnOn(id) {
  const saved = await press(id, 'turn on this routine', (seen) => api.enableRoutine(id, true, undefined, seen))
  await Promise.all([commitAgentRoutine(id, saved), card(id).source.refresh()])
}

async function run(id) {
  const { tone, text } = runNotice(await press(id, 'start this routine', (seen) => api.runRoutine(id, undefined, seen)))
  if (tone === 'err') throw new Error(text)
  await card(id).source.refresh()
}

/** Chat 의 런타임에 내주는 것 - Routine 하나를 따라가는 길과 카드의 두 단추 */
export const routineCards = Object.freeze({ follow: (id) => card(id).follow, turnOn, run })
