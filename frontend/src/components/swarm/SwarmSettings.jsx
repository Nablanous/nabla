// 스웜의 설정 칸(D765) — 새 스웜 창 · 팀 창 · Studio 의 팀 설정이 같은 칸을 쓴다. 적지 않은 숫자 칸은 비어 있고 기본값이 자리 글로 선다(동시 수와 조각 수의 기본은 Auto — 자원이 정한다, D850 · D852).
// 조각을 몇 번까지 다시 나눌지(`depth`)는 여기서는 켜고 끄기만 한다 — 수를 고르는 것은 CLI 와 API 다.
import { Num, Sel, Toggle } from '../inspector/fields.jsx'
import { SWARM_DEFAULTS, SWARM_LIMITS } from '../../lib/orchestration.js'

const NUMBERS = [['max_workers', 'Agents at once'], ['max_items', 'Pieces at most'], ['rounds', 'Rounds of planning'], ['attempts', 'Tries for each piece']]
const MODELS = [{ value: 'fit', label: 'Fit to the work' }, { value: 'own', label: "Each agent's own" }]
const RESULTS = [{ value: 'synthesize', label: 'One answer written from all of them' }, { value: 'collect', label: 'A list of every result' }]

const within = ([low, high], n) => (n === undefined || Number.isNaN(n) ? undefined : Math.min(high, Math.max(low, Math.round(n))))

/** `value` 는 적힌 칸들, `onChange(칸, 값)` 의 값이 undefined 면 기본값으로 돌아간다. `listed` 는 조각을 사람이 정했다는 뜻이다 — 계획이 없고 결과는 목록이 기본이다.
 *  `fits` 는 시작할 때 모델을 일에 맞출 수 있다는 뜻이다(저장하지 않는 스웜만 — 저장한 팀은 에이전트에 정해 둔 모델로 돈다). */
export default function SwarmSettings({ value = {}, onChange, defaults = SWARM_DEFAULTS, limits = SWARM_LIMITS, listed = false, fits = false }) {
  const merge = listed ? 'collect' : 'synthesize'
  return (
    <>
      <div className="grid grid-cols-2 gap-x-4">
        {NUMBERS.map(([key, label]) => {
          const range = limits[key] || SWARM_LIMITS[key]
          return (
            <label key={key} className="mb-2.5 block text-xs text-mut">{label}
              <Num value={value[key]} placeholder={String(defaults[key] ?? 'Auto')} min={range[0]} max={range[1]} disabled={listed && key === 'rounds'}
                onChange={(n) => onChange(key, within(range, n))} />
            </label>
          )
        })}
      </div>
      {fits && (
        <label className="mb-2.5 block text-xs text-mut">Models
          <Sel value={value.models || 'fit'} options={MODELS} onChange={(v) => onChange('models', v === 'fit' ? undefined : v)} data-testid="swarm-models" />
        </label>
      )}
      <label className="mb-2.5 block text-xs text-mut">Results
        <Sel value={value.merge || merge} options={RESULTS} onChange={(v) => onChange('merge', v === merge ? undefined : v)} />
      </label>
      <Toggle label="Agents can split a piece that is too large" value={(value.depth ?? defaults.depth) > 0} onChange={(on) => onChange('depth', on ? undefined : 0)} />
      <Toggle label="Another agent checks each result" value={(value.check ?? defaults.check) === 'peer'} onChange={(on) => onChange('check', on ? 'peer' : 'none')} />
      <Toggle label="Give a slow last piece to a second agent too" value={value.hedge ?? defaults.hedge} onChange={(on) => onChange('hedge', on)} />
    </>
  )
}
