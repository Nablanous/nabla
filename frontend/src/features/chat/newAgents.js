// 새 에이전트 카드의 규칙 한 벌(계약 `runtime/docs/nabla/interface.md` 6절) - 얼굴 고르기 · 저장 · 저장한 것과의 대조. 이 PC 의 카드(chatBuilder.js)와 본인의 다른 컴퓨터의 대화에 선 카드
// (awayBuilder.js, D886)가 이것을 함께 쓴다. 다른 것은 어디에 묻는가뿐이다.
import { newFace } from '../../lib/agentFaces.js'
import { hostSource } from './hostSource.js'

// Agent Hub 의 만들기 코드가 딸려 오므로 카드가 부를 때 내려받는다 - Chat 의 첫 묶음에 싣지 않는다
export const loadDocs = () => import('./builderDocs.js')

const KEPT = 24                                          // 물은 것마다의 답을 몇 벌까지 들고 있는가

/** 물은 것마다의 답 - 최근 `most` 벌만 든다 */
export function answersTo(read, { most = KEPT, ...options } = {}) {
  const kept = new Map()
  return (ask) => {
    const key = JSON.stringify(ask)
    const source = kept.get(key) ?? hostSource(() => read(ask), options)
    kept.delete(key)
    kept.set(key, source)
    if (kept.size > most) kept.delete(kept.keys().next().value)
    return source
  }
}

/** 변경 카드가 본 판만 저장한다. 취소에는 판이 없고, 응답을 놓쳤을 때는 같은 카드의 영수증이 온다. */
export function agentChanges(send, changed) {
  return {
    preview: answersTo((plan) => send({ type: 'agent_changes', ...plan, action: 'preview' })),
    async decide(plan, versions) {
      const result = await send({ type: 'agent_changes', ...plan, action: versions ? 'accept' : 'dismiss', versions })
      if (result.status === 'applied') await changed?.()
      return result
    },
  }
}

/** 카드에 실린 전문 도구가 대화가 도는 컴퓨터에 있는가(D843) - 설치는 대화의 에이전트가 하므로, 없는 것이 있는 동안 `againMs` 마다 다시 보아 카드가 끝난 것을 스스로 알아챈다 */
export const programsThere = (read, againMs) => answersTo(async (ids) => (await read(ids)).tools, { every: (tools) => (tools?.some(({ here }) => !here) ? againMs : null) })

/** 새 에이전트들의 얼굴, 받은 차례로 - `others`(이미 있는 에이전트의 얼굴)와도 서로와도 갈린다. 카드가 보인 이 얼굴로 저장한다 */
export function newFaces(agents, others) {
  const taken = [...others]
  return agents.map((agent) => {
    const face = newFace(agent, taken)
    taken.push(face)
    return { profileIcon: face.icon, profileColor: face.color, profileHead: face.head }
  })
}

/**
 * 에이전트를 저장하고(`save`) 저장된 것이 카드의 계획 그대로인지 재는(`matches` - 읽기만 한다) 두 길.
 *   api     묻는 곳 - `api.js` 의 것과 이름도 답도 같다. 쓰는 것은 `rosterAgent` · `saveRosterAgent` · `agentSystemPrompt` · `engine.agents` · `engine.createAgent` · `skill` · `studioSkills.get` ·
 *           `studioTools.get` 이다
 *   models  그 컴퓨터의 모델 행들
 */
export function agentSaves({ api, models }) {
  const savedRoster = (id) => api.rosterAgent(id).catch((error) => {
    if (error?.status === 404) return null
    throw error
  })

  // 응답을 놓친 등록의 확인과 409 재시도는 같은 계획 대조를 쓴다. 확인은 읽기만 한다.
  async function apiPlan(docs, agent, model) {
    const doc = docs.apiAgentDoc(agent, model, await models())
    const wantedPrompt = String(agent.instructions || '').trim()
    const newSkills = (agent.newSkills ?? []).map(docs.newSkillFields)
    return { doc, newSkills, wantedPrompt }
  }

  async function matchesSkills(docs, skills) {
    for (const { icon, ...skill } of skills ?? []) {
      if (!docs.holds((await api.skill(skill.name)).fields, skill)) return false
      if (icon && (await api.studioSkills.get(skill.name)).icon !== icon) return false
    }
    return true
  }

  async function matchesApiAgent(docs, existing, { doc, newSkills, wantedPrompt }) {
    if (!docs.sameApiAgent(existing, doc)) return false
    const prompt = await api.agentSystemPrompt(doc.id)
    return String(prompt?.text || '').trim() === wantedPrompt && matchesSkills(docs, newSkills)
  }

  async function saveApiAgent(docs, agent, model) {
    const plan = await apiPlan(docs, agent, model)
    const { doc, newSkills, wantedPrompt } = plan
    const existing = await savedRoster(doc.id)
    if (!existing) {
      const saved = await api.saveRosterAgent({ ...doc, studio: { newSkills, instructions: wantedPrompt } })
      if (saved?.id !== doc.id) throw new Error("Couldn't verify the new agent")
    } else if (!await matchesApiAgent(docs, existing, plan)) {
      throw Object.assign(new Error('That name is already taken.'), { status: 409 })
    }
  }

  async function matchingEngineAgent(docs, planned, roster) {
    const [{ agents }, { text }] = await Promise.all([api.engine.agents(), api.agentSystemPrompt(planned.id)])
    const registered = agents.find(({ agentId }) => agentId === planned.id)
    // 빌더가 지은 글틀은 에이전트에 적히고, 따로 저장한 도구는 그 도구에 붙은 에이전트가 적힌다
    const named = planned.studioToolIds ?? []
    const listed = named.filter((id) => roster.studioToolIds?.includes(id))
    if (!docs.sameEngineAgent(registered, roster, text, { ...planned, studioToolIds: listed })) return null
    for (const id of named.filter((id) => !listed.includes(id))) {
      if (!(await api.studioTools.get(id)).attachedAgentIds.includes(planned.id)) return null
    }
    if (!await matchesSkills(docs, planned.newSkills)) return null
    for (const tool of planned.newTools ?? []) {
      const existing = await api.studioTools.get(tool.id)
      if (!docs.holds(existing, tool) || !existing.attachedAgentIds.includes(planned.id)) return null
    }
    for (const tool of planned.studioTools ?? []) {
      const existing = (await api.skill('studio_tool_' + tool.id)).fields
      if (existing.title !== tool.title || existing.description !== tool.description || existing.procedure !== tool.template.trim()) return null
    }
    return registered
  }

  /** 보낸 본문(`planned`) 그대로 등록된 에이전트의 엔진 줄 - 없거나 다른 것이면 null */
  async function registeredAs(docs, planned) {
    const roster = await savedRoster(planned.id)
    return roster && matchingEngineAgent(docs, planned, roster)
  }

  return {
    registeredAs,
    async matches(docs, agent, model) {
      if (model.kind !== 'api') return !!await registeredAs(docs, docs.agentBody(agent, model))
      const roster = await savedRoster(agent.id)
      return !!roster && matchesApiAgent(docs, roster, await apiPlan(docs, agent, model))
    },
    async save(docs, agent, model, onRegistered) {
      if (model?.kind === 'api') {
        await saveApiAgent(docs, agent, model)
        onRegistered?.()
        return { agentId: agent.id, instanceId: null, defaultProjectId: null, chatAvailable: false }
      }
      const planned = docs.agentBody(agent, model)
      let registered
      try {
        registered = await api.engine.createAgent(planned)
      } catch (error) {
        if (error.status !== 409) throw error
        registered = await api.rosterAgent(planned.id)
          .then((roster) => matchingEngineAgent(docs, planned, roster))
          .catch(() => null)
        if (!registered) throw error
      }
      if (registered?.agentId !== planned.id) throw new Error("Couldn't verify the new agent")
      onRegistered?.()
      return {
        agentId: registered.agentId,
        instanceId: registered.instanceId ?? null,
        defaultProjectId: null,
        chatAvailable: registered.enabled === true && !registered.refusal,
      }
    },
  }
}
