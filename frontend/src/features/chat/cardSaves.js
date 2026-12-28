// 카드가 저장하고 시작하는 규칙 한 벌(계약 `runtime/docs/nabla/interface.md` 6절) - 못 한 까닭을 카드의 말로 바꾸기, 시작한 것(스웜 D808 · 시험 D806)을 따라가고 움직이기. 이 PC 의 카드
// (chatBuilder.js)와 본인의 다른 컴퓨터의 대화에 선 카드(awayBuilder.js, D886)가 함께 쓴다. 다른 것은 어디에 묻는가뿐이다.
import { errorText } from '../../lib/errorText.js'
import { hostSource } from './hostSource.js'
import { loadDocs } from './newAgents.js'

const refused = (status) => status < 500

/** `ms` 동안 들고 있는 답 하나 - 못 읽은 것은 들지 않고, `forget()` 다음의 물음은 새로 읽는다 */
export function keptFor(ms, read) {
  let kept = null
  const answer = () => {
    if (kept === null || Date.now() - kept.at > ms) {
      const asked = { at: Date.now(), read: read() }
      asked.read.catch(() => { if (kept === asked) kept = null })
      kept = asked
    }
    return kept.read
  }
  return Object.assign(answer, { forget: () => { kept = null } })
}

/** 카드가 보일 실패 한 줄. 까닭(`cause`)은 에이전트가 계획을 고쳐야 풀리는 거절(`fixable`)에 싣는다 - 같은 것이 되풀이되면 카드가 그것을 에이전트에게 넘긴다. 그 컴퓨터에 닿지 못한 것
 *  (`unreached`, D886)은 고칠 계획이 없으므로 까닭을 사람에게만 보인다 */
export function undone(error, doing, fixable = refused) {
  if (error?.unreached) return Object.assign(new Error(errorText(null, { doing }).line, { cause: error.cause }), { unreached: true })
  return new Error(errorText(error, { doing }).line, { cause: fixable(error?.status) ? error.message : undefined })
}

/** 저장 하나 - `request(docs, 것, …)` 를 하고 `refresh` 로 목록을 새로 읽는다. 목록을 못 읽어도 저장은 된 것이다 */
export const saving = (verb, request, refresh = async () => {}) => async (thing, ...rest) => {
  let result
  try {
    result = await request(await loadDocs(), thing, ...rest)
  } catch (error) {
    throw undone(error, `${verb} ${thing.title ?? thing.name}`)
  }
  await refresh(true).catch(() => {})
  return result
}

/**
 * 카드 하나(`{ thread, item }`)가 시작한 스웜이나 시험 - 시작한 뒤의 읽기 · 이어 하기 · 멈춤은 둘이 같다.
 *   page     그 카드의 한 장(`GET /api/engine/swarms` 의 꼴)
 *   models   그 컴퓨터의 모델 행들 - 시험의 채점표만 이름을 부른다
 *   againMs  도는 동안 진행을 다시 묻는 간격
 */
export function cardRuns({ page, models, againMs }) {
  const looks = new Map()
  function look({ thread, item }) {
    const key = `${thread} ${item}`
    if (!looks.has(key)) {
      looks.set(key, hostSource(async () => {
        const [docs, answer] = await Promise.all([loadDocs(), page({ thread, item })])
        return docs.swarmLook(answer, answer.run?.test ? await models() : [])
      }, { every: (now) => (now?.run?.status === 'running' ? againMs : null) }))
    }
    return looks.get(key)
  }
  /** 움직이고 카드의 진행을 새로 읽는다. 비용 승인을 기다리면 null 이다 */
  async function moving(card, doing, send, fixable = [400]) {
    let runId
    try {
      runId = await send()
    } catch (error) {
      if (error?.code === 'needs_cost_approval') return null
      const failure = undone(error, doing, (status) => fixable.includes(status))
      // 답을 듣지 못했으면 되었을 수 있다 - 카드가 스스로 알아챈다
      if (!refused(error?.status) && !failure.unreached) void look(card).refresh()
      throw failure
    }
    await look(card).refresh()
    return runId
  }
  return { look, moving }
}
