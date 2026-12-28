// 본인의 다른 컴퓨터에 에이전트를 만들고, 이미 있는 것이 그것인지 보는 길(D886) - 그 컴퓨터의 대화에 선 카드(awayBuilder.js)와 Agent Hub 의 New agent 창(NewAgentDialog.jsx)이 함께
// 쓴다. 문은 그 컴퓨터에 있고(backend/away_agents.py), 못 한 까닭을 가르는 규칙은 awayDoor.js 다.
import { computerApi } from '../../api.js'
import { freeId } from '../../lib/freeId.js'
import { reading, sending } from './awayDoor.js'
import { agentSaves, loadDocs } from './newAgents.js'

const TRIES = 5
const ID_MAX = 28                                        // 서버의 상한(32자)에서 번호가 붙을 자리를 뺀 것
const NOT_MADE = 'Nothing was made on that computer'

/** 그 컴퓨터에 있는 그 에이전트 하나를 `api.js` 와 같은 이름으로 - 한 번 물은 것으로 모두 답한다. 글은 같다고 들은 것만 계획의 글로 채우므로, 다른 것은 견줄 때 비어 있다 */
export function savedThere(computer, docs, plan) {
  const texts = docs.plannedTexts(plan)
  const { instructions, ...named } = texts.agent
  let asked = null
  const found = () => (asked ??= computer.checkAgent({ id: plan.id, ...texts }).catch(reading).then(({ agent, row, same }) => {
    const told = same.agent ? named : {}
    return { agent: { ...agent, ...told }, row: row && { ...row, ...told }, same }
  }))
  const skill = async (name) => ((await found()).same.skills[name] ? texts.skills[name] : { fields: {} })
  return {
    rosterAgent: async () => (await found()).agent,
    agentSystemPrompt: async () => ({ text: (await found()).same.agent ? instructions : '' }),
    saveRosterAgent: async (agent) => ({ id: (await computer.createAgent('api', agent).catch(sending)).agentId }),
    engine: {
      agents: async () => ({ agents: [(await found()).row].filter(Boolean) }),
      createAgent: (agent) => computer.createAgent('engine', agent).catch(sending),
    },
    skill,
    studioSkills: { get: skill },
    studioTools: { get: async (id) => {
      const { tools } = (await found()).same
      return { ...(tools[id] ? texts.tools[id] : {}), attachedAgentIds: Object.hasOwn(tools, id) ? [plan.id] : [] }
    } },
  }
}

/** 이름에서 짓는 id - 서버가 짓는 것(`agent_specs.id_from_name`)과 같은 글자다. 쓸 글자가 없는 이름은 `agent` 다 */
const idOf = (name, taken) => freeId(name.normalize('NFKD').replace(/\p{M}/gu, '').replace(/^[^a-z]+/i, ''), taken, { fallback: 'agent', max: ID_MAX })

/**
 * New agent 창이 그 컴퓨터(Connect 의 `device_id`)에 만드는 두 길. 답은 만든 에이전트의 id 다. id 를 여기서 지어 함께 보내므로, 답을 놓치면 그 id 가 거기 있는지를 보면 된다.
 * 그마저 볼 수 없으면 오류에 보낸 것(`doubt`)을 싣는다 - 다시 만들지 않고 `look` 으로 확인부터 한다.
 */
export function agentsThere(deviceId) {
  const computer = computerApi(deviceId)

  /** 보낸 그대로의 에이전트가 거기 있는가 - 없거나 다른 것이면 null */
  async function made(body) {
    try {
      const docs = await loadDocs()
      return (await agentSaves({ api: savedThere(computer, docs, body) }).registeredAs(docs, body))?.agentId ?? null
    } catch (error) {
      throw Object.assign(error, { doubt: body })
    }
  }

  return {
    async look(body) {
      const id = await made(body)
      if (id === null) throw new Error(NOT_MADE)
      return id
    },
    /** `agent` - `specializedBody` 의 본문 · `taken` - 거기서 이미 쓰는 것으로 아는 id 들. 모르던 것과 겹치면 다음 id 로 다시 보낸다 */
    async create(agent, taken = []) {
      const used = [...taken]
      for (;;) {
        const body = { id: idOf(agent.name, used), ...agent }
        try {
          return (await computer.createAgent('engine', body).catch(sending)).agentId
        } catch (error) {
          const named = error.body?.error?.code === 'conflict'
          if (error.unreached || (error.status < 500 && !named)) throw error       // 문이나 그 컴퓨터가 거절했다 - 아무것도 만들지 않았다
          const id = await made(body)                                              // id 가 겹쳤거나 답을 듣지 못했다 - 이것이 거기 있는지 본다
          if (id !== null) return id
          if (!named) throw error.status ? error : new Error(NOT_MADE)
          if (used.push(body.id) === taken.length + TRIES) throw error
        }
      }
    },
  }
}
