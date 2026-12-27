// 채팅에서 부탁한 팀 실행(D655)을 대화의 카드와 그 옆 칸이 같이 읽는 곳(D790). 보는 곳이 있고 Chat 이 화면에 있는 동안만 읽고, 끝난 것은 다시 읽지 않는다.
// 카드의 값은 lib/chatTeamRun.js 가 접고, 그리는 쪽은 Chat 의 런타임이다(runtimeHost.js 의 `teamRuns`).
import { api } from '../../api.js'
import { agentPicture, picturedAgent } from '../../lib/agentPictures.js'
import { chatTeamRun, teamRunId } from '../../lib/chatTeamRun.js'
import { refreshRegistry, registry } from '../../lib/liveData.js'
import { reviewStart } from '../../lib/taskBoardNav.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import { chatShownNow, subscribeChatShown } from '../engine-chat/placeOpener.js'

const REQUEST_MS = 3000
const RUN_MS = 1500
const CLOSED = new Set(['rejected', 'withdrawn', 'completed', 'failed', 'stopped'])

// 이 컴퓨터에 없는 것(다른 컴퓨터의 스레드가 부탁했다 · 기록을 지웠다)은 null 이다. 그 밖의 실패는 다음 차례에 다시 읽는다
const orNull = (error) => { if (error.status === 404) return null; throw error }

/** 되풀이해 읽는 값 하나 - `read(앞의 값)` 이 다음 값을 준다. 아직 못 읽었으면 undefined 이고, `over(값)` 이 참이면 더 읽지 않는다 */
function followed(read, over, every) {
  let value
  let stop = null
  let offShown = null
  const watchers = new Set()
  const pull = async () => {
    const next = await read(value)
    if (next === value) return
    value = next
    follow()
    for (const fn of [...watchers]) fn()
  }
  function follow() {
    if (watchers.size && chatShownNow() && !(value !== undefined && over(value))) stop ??= pollWhileVisible(pull, every)
    else { stop?.(); stop = null }
  }
  return {
    current: () => value,
    subscribe: (fn) => {
      watchers.add(fn)
      offShown ??= subscribeChatShown(follow)
      follow()
      return () => {
        watchers.delete(fn)
        if (watchers.size) return
        offShown?.()
        offShown = null
        follow()
      }
    },
  }
}

const kept = (make) => {
  const known = new Map()
  return (id) => { if (!known.has(id)) known.set(id, make(id)); return known.get(id) }
}

/** 실행 하나의 기록 `{detail, events, live}` - 도는 동안은 새 사건만 이어 읽고, 끝나면 남은 기록이 `detail` 이 된다. 지워진 실행은 null 이다 */
export const runRecord = kept((id) => followed(async (before) => {
  const events = before?.events || []
  const got = await api.run(id, events.length).catch(orNull)
  if (!got) return null
  if (got.status !== 'running') return { detail: got, events, live: false }
  const tail = got.events || []
  const { node_states: states, next = tail.length } = got
  return { detail: { run_id: id, status: 'running', next, ...(states && { node_states: states }) }, live: true, events: next - tail.length === events.length ? events.concat(tail) : tail }
}, (record) => !record?.live, RUN_MS))

const requested = kept((id) => followed(() => api.taskDetail(id).catch(orNull), (task) => !task || CLOSED.has(task.status), REQUEST_MS))

// 이름 뒤에 서는 하네스 - 얼굴을 든 특화 에이전트만이다(기본 에이전트의 얼굴은 이미 그 로고다). 엔진의 드라이버 이름으로 말한다
const DRIVER = { claude: 'claudeAgent' }
const driverOf = (id) => { const harness = agentPicture(id) && picturedAgent(id)?.harness_id; return harness ? DRIVER[harness] || harness : null }

/** 부탁 하나의 카드 값 - 아직 모르면 undefined, 이 컴퓨터의 부탁이 아니면 null, 그 밖은 `chatTeamRun` 의 꼴이다 */
const card = kept((id) => {
  const request = requested(id)
  let seen = []
  let value
  const current = () => {
    const task = request.current()
    const run = teamRunId(task)
    const now = [task, run ? runRecord(run).current() : null, registry.current().roster]
    if (now.some((part, i) => part !== seen[i])) {
      seen = now
      value = task ? chatTeamRun(task, now[1] || null, { roster: now[2] || [], driverOf }) : task
    }
    return value
  }
  const subscribe = (fn) => {
    let run = null
    let offRun = null
    const follow = () => {
      const next = teamRunId(request.current())
      if (next === run) return
      offRun?.()
      run = next
      offRun = run ? runRecord(run).subscribe(fn) : null
    }
    const offRequest = request.subscribe(() => { follow(); fn() })
    const offRegistry = registry.subscribe(fn)
    follow()
    refreshRegistry().catch(() => {})
    return () => { offRequest(); offRegistry(); offRun?.() }
  }
  return { current, subscribe }
})

/** Chat 의 런타임에 내주는 것 - 부탁 하나를 따라가는 길과, 기다리는 부탁의 승인 창을 여는 길 */
export const teamRuns = Object.freeze({ follow: card, review: reviewStart })
