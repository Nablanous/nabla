// Chat 의 에이전트가 저장한 Routine(D823)의 카드가 따라가는 값과 그 카드의 두 단추. 값은 lib/chatRoutine.js 가 접고 그리는 쪽은 Chat 의 런타임이다(runtimeHost.js 의 `routines`).
// 켜기와 지금 실행은 사람이 카드에서 누른 것만 온다 - 에이전트의 도구에는 이 길이 없다(계약 4.10). 보는 카드가 있고 Chat 이 보이는 동안만 읽고, 대화가 도는 컴퓨터에 없는 Routine 은 다시 읽지 않는다.
// 본인의 다른 컴퓨터에서 도는 대화의 것은 awayRoutines.js 다(D886) - 규칙(`routinesOf`)과 값(`valueOf`)은 하나이고 묻는 곳만 다르다.
import { api } from '../../api.js'
import { chatRoutine, chatSetup } from '../../lib/chatRoutine.js'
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
export function valueOf(row, names) {
  return { now: chatRoutine(row, cardNames(names)), consent: row.definition.consent }
}

function cardNames({ roster = [], models, teams = [], projects = [] }) {
  const agentOf = (agentId) => roster.find((agent) => agent.id === agentId)
  const driverOf = (agentId) => {
    const harness = agentOf(agentId)?.harness_id
    return harness ? DRIVER[harness] || harness : null
  }
  const modelOf = (agentId, chat) => [chat.model && friendlyModelLabel(modelChoicesFor(models, agentOf(agentId)).entry, chat.model), effortName(chat.effort)].filter(Boolean).join(' · ')
  return { roster, teams, projects, driverOf, modelOf }
}

async function readHere(id) {
  const { routines } = await api.routines()
  const [row] = agentRoutineRows(routines.filter((definition) => definition.id === id))
  if (!row) return null
  return valueOf(row, await namesHere([row]))
}

async function namesHere(rows) {
  const [registry, teams, projects] = await Promise.all([
    refreshRegistry().catch(() => null),
    rows.some((row) => row.owner.kind === 'team') ? refreshTeams().catch(() => null) : null,
    rows.some((row) => row.definition.project_id) ? refreshProjects().catch(() => null) : null,
  ])
  return { roster: registry?.roster, models: registry?.models, teams: teams?.rows, projects: projects?.projects }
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
      return source.current().data.now.running ? { status: 'running' } : null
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
      const answer = await press(id, 'start this routine', start, (now) => now?.running)
      const { tone, text } = runNotice(answer)
      if (tone === 'err' || answer?.status === 'skipped') throw new Error(text)
    },
  })
}

/** 이 컴퓨터의 대화의 것 */
const savedCards = routinesOf({
  read: readHere, pace: PACE,
  on: async (id, seen) => { await commitAgentRoutine(id, await api.enableRoutine(id, true, undefined, seen)) },
  start: (id, seen) => api.runRoutine(id, undefined, seen),
})

// 도구의 답은 위치만 가리키며 승인할 값은 세션으로 다시 읽는다(D894 · D918).
async function review(read, id, routineId, threadId, set) {
  const { view, names: readNames } = await read(id, set)
  if (!view || view.id !== id || view.kind !== 'routine' || view.thread_id !== threadId || view.after?.id !== routineId) return null
  if (view.state !== 'pending') return { display: { state: view.state }, ...(view.state === 'applied' && view.after ? { after: view.after } : {}) }
  const [after] = agentRoutineRows([view.after])
  const [before] = agentRoutineRows([view.before])
  if (!after || (view.change === 'create' ? view.before !== null : view.change !== 'update' || before?.id !== routineId)) return null
  const names = cardNames(typeof readNames === 'function' ? await readNames(before ? [before, after] : [after]) : readNames)
  const problem = view.problem ? errorText(Object.assign(new Error(view.problem), { status: 409 })).line : null
  if (!problem && (typeof view.mark !== 'string' || !view.mark)) return null
  return {
    mark: view.mark, asked: view.asked_mark ?? view.mark, set,
    display: { state: 'pending', ...chatSetup(before, after, view.raises, names, problem ? null : view.choices), problem, warnings: view.warnings ?? [] },
  }
}

function offered(choices, key, value) {
  const field = key === 'runtime_seconds' ? choices?.time_limit : key === 'permission' && choices?.permission
  return field?.options?.some((option) => option.value === value)
}

/**
 * 한 컴퓨터의 Routine 설정 요청 카드(D894 · D918) - 읽기와 결정의 규칙은 이 컴퓨터와 다른 컴퓨터가 같다.
 *   read(id, set)       `{ view, names }` - `names` 는 이름 목록이거나 대기 중인 줄을 받아 읽는 함수다
 *   approve(id, seen, set) · decline(id)   사람이 누른 결정
 *   applied(routineId, after)              승인 뒤 이 컴퓨터의 목록을 맞춘다(다른 컴퓨터에는 없다)
 */
export function setupsOf({ read: load, approve, decline, applied, pace = PACE }) {
  const setups = new Map()
  return function setup(id, routineId, threadId) {
    const key = JSON.stringify([id, routineId, threadId])
    if (setups.has(key)) return setups.get(key)
    const read = (set) => review(load, id, routineId, threadId, set)
    // 다른 곳에서 권한 상한 등을 바꾸면 앞서 고른 값으로는 요청 자체를 읽을 수 없다.
    // 원래 요청에서 아직 허용하는 값만 다시 얹고, 바뀐 내용을 새로 검토하게 한다.
    async function reread(set) {
      try {
        return await read(set)
      } catch (error) {
        if (!set || error.status !== 422) throw error
      }
      const base = await read()
      const kept = Object.entries(set).filter(([key, value]) => offered(base?.display.choices, key, value))
      return kept.length && kept.length < Object.keys(set).length ? read(Object.fromEntries(kept)) : base
    }
    let choosing
    let settled
    let busy = false
    let reviewed      // 마지막으로 화면에 서 있던 검토. 읽기가 실패해 카드가 내려가도 그사이 바뀐 것을 알아본다
    const source = hostSource(async () => {
      if (settled) return settled
      const shown = source.current().data
      if (shown?.display.state === 'pending') reviewed = shown
      const attempt = choosing
      let next
      try {
        next = attempt ? await read(attempt.set) : await reread(reviewed?.set)
        if (attempt && !next) throw new Error('Cannot review these settings')
      } catch (error) {
        // 고르다 거절되면 마지막으로 본 값과 지문을 한 벌로 남긴다.
        if (attempt) {
          attempt.error = new Error(errorText(error).line)
          return shown
        }
        next = {
          display: { state: error.status === 403 ? 'local' : 'failed' },
          ...(error.unreached && typeof error.cause === 'string' ? { trouble: error.cause } : {}),
        }
      }
      // 내가 고른 값이 아니라 요청이나, 고른 값에 딸린 주의 글이 바뀌었을 때만 다시 검토한다.
      if (next?.display.state === 'pending') {
        next.display.revision = reviewed
          ? reviewed.display.revision + Number(reviewed.asked !== next.asked || (!attempt && (reviewed.set !== next.set || reviewed.mark !== next.mark)))
          : 0
      }
      return JSON.stringify(shown) === JSON.stringify(next) ? shown : next
    }, { every: (data) => data?.display.state === 'pending' ? pace.look : null })

    // 읽기가 끝나기 전에 또 고르면 아직 화면에 서지 않은 값에도 이어 붙인다.
    // readStore 는 맨 나중에 떠난 답만 놓는다. 그 답이 놓일 때까지 결정은 막는다.
    async function choose(patch) {
      const shown = source.current().data
      const choices = shown?.display.choices
      const fields = Object.keys(patch)
      if (busy || !fields.length || !fields.every((key) => offered(choices, key, patch[key]))) {
        throw new Error('Cannot use these settings')
      }
      const attempt = { set: { ...(choosing?.set ?? shown.set), ...patch } }
      choosing = attempt
      try {
        await source.refresh()
        if (choosing === attempt && attempt.error) throw attempt.error
      } finally {
        if (choosing === attempt) choosing = undefined
      }
    }

    // 지금 화면에 서 있는 객체와 같은 답의 지문만 보낸다. 다시 읽는 사이 바뀐 값에는 예전 누름을 쓰지 않는다.
    async function decide(display, choice) {
      const review = source.current().data
      if (choosing) throw new Error('Waiting for the new settings')
      if (busy || review?.display !== display || display?.state !== 'pending') throw Object.assign(new Error('The settings changed'), { changed: true })
      if (choice !== 'decline' && (choice !== 'approve' || display.problem || !review.mark)) throw new Error('Cannot approve this request')
      busy = true
      const wanted = choice === 'approve' ? 'applied' : 'declined'
      try {
        const answer = choice === 'approve' ? await approve(id, review.mark, review.set) : await decline(id)
        settled = { display: { state: answer.state } }
        if (answer.state === 'applied') applied?.(routineId, answer.after)
      } catch (error) {
        await source.refresh()
        const current = source.current().data
        if (unheard(error) && current?.display.state === wanted) {
          settled = { display: { state: wanted } }
          if (wanted === 'applied') applied?.(routineId, current.after)
          return
        }
        // 422 는 고른 값이 그사이 막힌 것이다. 카드에는 이미 다시 읽은 내용이 서 있다.
        const changed = (error.status === 409 || error.status === 422) && review.mark !== current?.mark
        throw Object.assign(new Error(errorText(error).line), { changed })
      } finally {
        if (settled) await source.refresh()
        busy = false
      }
    }
    const card = Object.freeze({
      current: () => source.current().data?.display ?? (source.current().phase === 'ready' ? null : undefined),
      trouble: () => source.current().data?.trouble ?? null,
      subscribe: source.subscribe, retry: source.retry, choose, decide,
    })
    setups.set(key, card)
    return card
  }
}

const setup = setupsOf({
  read: async (id, set) => ({ view: await api.setupRequest(id, set), names: namesHere }),
  approve: (id, seen, set) => api.approveSetup(id, seen, set),
  decline: (id) => api.declineSetup(id),
  applied: (routineId, after) => { void commitAgentRoutine(routineId, after) },
  pace: PACE,
})

export const routineCards = Object.freeze({ ...savedCards, setup })
