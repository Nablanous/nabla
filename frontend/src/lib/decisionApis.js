// D921. 회사 이름과 모델은 서버의 키 목록에서만 얻는다. 키의 다른 출처는 Decision에 쓰지 못한다.
import { api } from '../api.js'

export function decisionApis(keys) {
  return (keys || []).flatMap(({ decision, decisionConfigured }) =>
    decision?.provider && decision.model && decision.destination
      ? [{ provider: decision.provider, model: decision.model, destination: decision.destination, saved: decisionConfigured === true }]
      : [])
}

export async function readDecisionApis() {
  const [keys, today] = await Promise.all([api.apiKeys(), api.spendToday()])
  return today.decisions ? { providers: decisionApis(keys.keys), budget: today.decisions } : null
}

export const localDecisions = (access) => access?.via === 'session' && !access.remote
export const decisionSettings = () => { window.location.hash = 'settings/api-keys' }
