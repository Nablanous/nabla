// 로컬 모델 고르기(D768) - 도구 창 · New agent 창 · 에이전트 상세가 같은 칸을 쓴다. 모델은 서버와 컴퓨터마다 묶인다(D811).
// 고른 모델을 지금 찾지 못하면(서버가 꺼졌다 · 지웠다) 고른 그대로 보이고 다시 고를 수는 없다. 다른 모델로 몰래 바꾸지 않는다(D720).
import { chatOnly, groupOf, modelName } from './localModels.js'

/** `value` - 고른 모델의 이름표(없으면 '') · `missing` - 고른 모델이 `models` 에 없을 때 보일 이름 · `forAgent` - 에이전트의 모델이다(도구를 부르지 못하는 모델은 이름 뒤에
 *  적는다) · `onChange(이름표)`. 나머지 속성은 `<select>` 로 간다 */
export default function LocalModelSelect({ models, value, missing = '', forAgent = false, onChange, className = 'input w-full', ...rest }) {
  const groups = [...new Set(models.map(groupOf))]
  return (
    <select {...rest} className={className} value={value} onChange={(event) => onChange(event.target.value)}>
      {!models.some((model) => model.ref === value) && (
        <option value={value} disabled>{missing || (value ? 'Model unavailable' : 'Choose a model')}</option>
      )}
      {groups.map((group) => (
        <optgroup key={group} label={group}>
          {models.filter((model) => groupOf(model) === group).map((model) => (
            <option key={model.ref} value={model.ref}>{modelName(model)}{forAgent && chatOnly(model) ? ' (chat only)' : ''}</option>
          ))}
        </optgroup>
      ))}
    </select>
  )
}
