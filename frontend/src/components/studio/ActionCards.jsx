// 누르면 곧 그 길로 가는 타일(D532) - Advanced agent setup 의 길 다섯이 쓴다. 고른 상태가 남지 않으므로 라디오가 아니라 단추다(고른 뒤에 폼이 따라오는 제공자
// 고르기는 ChoiceCards). 보이는 것은 아이콘과 제목뿐이고(D579) 모양은 하네스 고르기와 같은 로고 타일이다(D769, `.logo-tile`). 한 줄 설명은 호버 툴팁(title)이고
// 화면 밖 글로 aria-describedby 에 남아 읽힌다. focusValue 를 주면 그려질 때 그 타일에 포커스를 둔다 - 다음 단계에서 Back 으로 돌아왔을 때 고른 자리를 다시 잡는다.
import { useEffect, useId, useRef } from 'react'

export default function ActionCards({ label, options, onChoose, testIdPrefix, focusValue = null }) {
  const group = useId()
  const refs = useRef({})
  useEffect(() => { if (focusValue) refs.current[focusValue]?.focus() }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div role="group" aria-label={label} className="logo-tiles">
      {options.map((o) => {
        const titleId = `${group}-t-${o.value}`
        const hintId = `${group}-h-${o.value}`
        const Icon = o.icon
        return (
          <button key={o.value} type="button" ref={(el) => { refs.current[o.value] = el }} onClick={() => onChoose(o.value)}
            aria-labelledby={titleId} aria-describedby={o.hint ? hintId : undefined} title={o.hint || undefined}
            data-testid={testIdPrefix ? `${testIdPrefix}-${o.value}` : undefined} className="logo-tile">
            <Icon size={24} className="text-mut" />
            <span id={titleId}>{o.title}</span>
            {o.hint ? <span id={hintId} className="sr-only">{o.hint}</span> : null}
          </button>
        )
      })}
    </div>
  )
}
