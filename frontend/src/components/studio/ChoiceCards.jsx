// 고르는 타일 줄 - API 제공자 고르기의 라디오 그룹(UI5, PRD 9.3). 누르면 곧 그 길로 가는 카드(Studio 첫 화면 · Create an agent 의 길)는 ActionCards 다(D532).
// 타일 하나가 라디오 하나다(role="radio" · aria-checked). 테두리 없이 그림과 이름뿐이고 고른 것만 누른 단추와 같은 채움이다(D769, `.choice-tile`).
// Tab 은 고른 타일 하나에만 서고(roving tabIndex) 방향키는 포커스와 선택을 함께 옮긴다(WAI-ARIA 라디오 그룹) - 판정은 순수 함수(lib/choiceNav.js).
import { useRef } from 'react'
import { nextChoice, tabStop } from '../../lib/choiceNav.js'

/** `options` - `{ value, title, icon }`. 단추의 시험 id 는 `testIdPrefix` 뒤에 값을 붙인 것이다 */
export default function ChoiceCards({ label, value, onChange, options, testIdPrefix, className = 'grid grid-cols-2 gap-1' }) {
  const refs = useRef({})
  const values = options.map((o) => o.value)
  const stop = tabStop(values, value)

  const onKeyDown = (e) => {
    const next = nextChoice(values, value, e.key)
    if (next == null) return
    e.preventDefault()
    onChange(next)
    refs.current[next]?.focus()
  }

  return (
    <div role="radiogroup" aria-label={label} className={className} onKeyDown={onKeyDown}>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={o.value === value} className="choice-tile"
          ref={(el) => { refs.current[o.value] = el }}
          tabIndex={o.value === stop ? 0 : -1}
          data-testid={testIdPrefix ? `${testIdPrefix}-${o.value}` : undefined}
          onClick={() => onChange(o.value)}>
          {o.icon ? <span className="inline-flex size-5 shrink-0 items-center justify-center text-mut" aria-hidden="true">{o.icon}</span> : null}
          <span className="truncate">{o.title}</span>
        </button>
      ))}
    </div>
  )
}
