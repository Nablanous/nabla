// Chat 의 에이전트가 저장한 Routine(D823)의 카드가 따라가는 값과 그 카드의 두 단추. 값은 lib/chatRoutine.js 가 접고 그리는 쪽은 Chat 의 런타임이다(runtimeHost.js 의 `routines`).
// 켜기와 지금 실행은 사람이 카드에서 누른 것만 온다 - 에이전트의 도구에는 이 길이 없다(계약 4.10). 보는 카드가 있고 Chat 이 보이는 동안만 읽고, 대화가 도는 컴퓨터에 없는 Routine 은 다시 읽지 않는다.
// 본인의 다른 컴퓨터에서 도는 대화의 것은 awayRoutines.js 다(D886) - 규칙(`routinesOf`)과 값(`valueOf`)은 하나이고 묻는 곳만 다르다.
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

const PACE = { look: 10_000, running: 3_000 }

// 하네스를 엔진의 드라이버 이름으로 - 얼굴이 없는 에이전트(기본 에이전트)는 그 로고로 선다
const DRIVER = { claude: 'claudeAgent' }

/** 한 줄을 카드의 값 `now` 와, 켜는 것이 허락하는 것의 지문 `consent` 로 - 이름을 못 읽은 것은 id 로 서므로 카드를 막지 않는다 */
export function valueOf(row, { roster = [], models, teams = [], projects = [] }) {
  const agentOf = (agentId) => roster.find((agent) => agent.id === agentId)
  const driverOf = (agentId) => {
    const harness = agentOf(agentId)?.harness_id
    return harness ? DRIVER[harness] || harness : null
  }
  const modelOf = (agentId, chat) => [chat.model && friendlyModelLabel(modelChoicesFor(models, agentOf(agentId)).entry, chat.model), effortName(chat.effort)].filter(Boolean).join(' · ')
  return { now: chatRoutine(row, { roster, teams, projects, driverOf, modelOf }), consent: row.definition.consent }
}

async function readHere(id) {
  const { routines } = await api.routines()
  const [row] = agentRoutineRows(routines.filter((definition) => definition.id === id))
  if (!row) return null
  const [registry, teams, projects] = await Promise.all([
    refreshRegistry().catch(() => null),
    row.owner.kind === 'team' ? refreshTeams().catch(() => null) : null,
    row.definition.project_id ? refreshProjects().catch(() => null) : null,
  ])
  return valueOf(row, { roster: registry?.roster, models: registry?.models, teams: teams?.rows, projects: projects?.projects })
}

/** 답을 듣지 못한 것인가 - 거절이면 하지 않은 것이고, 아니면 했을 수 있다 */
const unheard = (error) => !error.unreached && !(error.status < 500)

/**
 * 한 컴퓨터의 Routine 카드 - Routine 하나를 따라가는 길과 카드의 두 단추.
 *   read(id)        카드의 값(`valueOf`), 그 컴퓨터에 없으면 null
 *   on · start(id, seen)  사람이 누른 것 - `seen` 은 카드에 서 있던 것의 지문이다
 *   pace            다시 읽는 간격
 */
export function routinesOf({ read, on, start, pace }) {
  const cards = new Map()
  function card(id) {
    if (!cards.has(id)) {
      let seen = null
      const source = hostSource(async () => {
        const next = await read(id)
        if (JSON.stringify(next) !== JSON.stringify(seen)) seen = next      // 같은 값이면 앞의 것을 그대로 준다 - 카드를 다시 그리지 않는다
        return seen
      }, { every: (read) => (read === null ? null : read.now.running ? pace.running : pace.look) })
      cards.set(id, { source, follow: { current: () => source.current().data?.now ?? null, subscribe: source.subscribe } })
    }
    return cards.get(id)
  }
  /** 사람이 누른 것 하나 - 카드에 서 있던 것의 지문을 함께 보낸다. 그사이 에이전트가 하는 일을 바꿨으면 서버가 거절하고(D823), 다시 읽은 새 내용이 카드에 선다. 답을 듣지 못했는데 다시 읽어 보니
   *  된 것이면(`did`) 된 것이다 */
  async function press(id, doing, send, did) {
    const { source } = card(id)
    let answer = null
    try {
      answer = await send(id, source.current().data?.consent)
    } catch (error) {
      await source.refresh()
      if (!unheard(error) || !did(source.current().data?.now)) throw new Error(errorText(error, { doing }).line)
    }
    await source.refresh()
    return answer
  }
  return Object.freeze({
    follow: (id) => card(id).follow,
    /** 왜 읽지 못했는가 - 그 컴퓨터에 닿지 못하면 카드가 한 줄로 말한다 */
    trouble: (id) => card(id).source.current().error?.cause ?? null,
    turnOn: async (id) => { await press(id, 'turn on this routine', on, (now) => now?.on) },
    run: async (id) => {
      const { tone, text } = runNotice(await press(id, 'start this routine', start, (now) => now?.running))
      if (tone === 'err') throw new Error(text)
    },
  })
}

/** 이 컴퓨터의 대화의 것 */
export const routineCards = routinesOf({
  read: readHere, pace: PACE,
  on: async (id, seen) => { await commitAgentRoutine(id, await api.enableRoutine(id, true, undefined, seen)) },
  start: (id, seen) => api.runRoutine(id, undefined, seen),
})
