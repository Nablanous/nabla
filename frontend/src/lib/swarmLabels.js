// 스웜 화면의 모델 이름(D765) — 서버가 준 `모델:세부모델` 한 줄을 다른 화면과 같은 말(lib/chatStatus.js)로 옮긴다.
import { effortName, modelLabelOf } from './chatStatus.js'
import { defaultModelName } from './format.js'

/** `claude-code:claude-opus-5-5` → `['claude-code', 'claude-opus-5-5']`. 모델을 안 정한 에이전트는 빈 값이다. */
export function modelParts(value) {
  const text = typeof value === 'string' ? value : ''
  const at = text.indexOf(':')
  return at < 0 ? [text, ''] : [text.slice(0, at), text.slice(at + 1)]
}

export const modelName = (value, models) => {
  const [id, submodel] = modelParts(value)
  return id ? modelLabelOf(models || [], id, submodel || defaultModelName((models || []).find((m) => m?.id === id)) || undefined) : ''
}

/** 자리 카드의 둘째 줄 — `Claude Opus 5.5 · High`. 모르면 `Default model`. */
export const swarmModelLabel = (seat, models) => [modelName(seat?.model, models) || 'Default model', effortName(seat?.effort)].filter(Boolean).join(' · ')

/** 그 자리가 일에 맞춘 모델 · 강도(D803)로 돌 때의 이름. `ran` 은 세션이나 추천의 `{ submodel, effort }` 이고, 정한 모델이 없으면 자리의 것 그대로다. */
export const ranLabel = (seat, ran, models) => swarmModelLabel(ran?.submodel ? { model: `${modelParts(seat?.model)[0]}:${ran.submodel}`, effort: ran.effort } : seat, models)

/** 끝난 스웜에서 그 자리의 세션들이 돈 모델 — 하나면 그 이름, 여럿이면 몇 가지인지, 맡은 조각이 없었으면 `No pieces`. */
export function ranBy(seat, sessions, models) {
  const names = new Set((sessions || []).map((s) => ranLabel(seat, s, models)))
  return names.size > 1 ? `${names.size} models` : [...names][0] || 'No pieces'
}
