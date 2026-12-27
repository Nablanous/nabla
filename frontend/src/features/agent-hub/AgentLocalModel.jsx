// 에이전트 상세의 Model 묶음 - 이 PC 의 모델로 도는 에이전트의 것이다(D768). 모델을 바꿔도 이름 · 지시문 · 스킬 · 도구 · 권한은 그대로다: Nabla Labs 에서 다시 학습한
// 모델은 새 모델이라 여기서 갈아 끼운다. 지금 찾지 못하는 모델은 그 이름 그대로 서고, 다른 모델로 몰래 바꾸지 않는다(D720).
// `Effort` 는 그 모델이 알아듣는 단계가 있을 때만 선다.
import { useId, useState } from 'react'
import { api } from '../../api.js'
import StudioError from '../../components/studio/StudioError.jsx'
import { refreshRegistry } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import LocalModelSelect from './connect/LocalModelSelect.jsx'
import { canBeAgent, modelName } from './connect/localModels.js'

/** `models` - 지금 찾은 이 PC 의 모델 · `current` - 그 가운데 이 에이전트의 것(없으면 아직 읽는 중이거나 찾지 못했다) · `name` - 그 모델의 저장해 둔 이름 · `effort` · `onEffort(단계)` ·
 *  `busy` - 상세가 저장하는 중 · `onChanged()` - 모델이 바뀌었다 */
export default function AgentLocalModel({ agentId, models, current, name, effort, onEffort, busy = false, onChanged }) {
  const [saving, setSaving] = useState(null)           // 옮겨 가는 중인 모델의 이름표
  const [failed, setFailed] = useState(null)
  const modelField = useId()
  const effortField = useId()
  const pick = async (ref) => {
    setSaving(ref)
    setFailed(null)
    try {
      await api.engine.setAgent(agentId, { localModel: ref })
      await Promise.all([refreshEngineAgents(), refreshRegistry(true)])
      onChanged()
    } catch (e) {
      setFailed(studioError(e, { doing: 'change the model' }))
    } finally {
      setSaving(null)
    }
  }
  const efforts = current?.efforts || []
  const locked = busy || saving !== null
  return (
    <>
      <div className="settings-row">
        <label htmlFor={modelField} className="settings-row-title shrink-0">Model</label>
        <LocalModelSelect id={modelField} className="input w-full max-w-[260px]" models={models.filter(canBeAgent)} value={saving || current?.ref || ''}
          missing={current ? modelName(current) : name} forAgent disabled={locked} onChange={pick} data-testid="agent-local-model" />
      </div>
      {(efforts.length > 0 || effort) && (
        <div className="settings-row">
          <label htmlFor={effortField} className="settings-row-title shrink-0">Effort</label>
          <select id={effortField} className="input w-full max-w-[260px]" value={effort} disabled={locked} onChange={(event) => onEffort(event.target.value)} data-testid="agent-local-effort">
            <option value="">Default</option>
            {[...(effort && !efforts.includes(effort) ? [effort] : []), ...efforts].map((level) => <option key={level} value={level}>{level}</option>)}
          </select>
        </div>
      )}
      <StudioError error={failed} className="px-4 py-3" />
    </>
  )
}
