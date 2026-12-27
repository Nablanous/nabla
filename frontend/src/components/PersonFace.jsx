// 사람의 얼굴 - 머리글자 원(platform.md 2.3 의 `(P)(M)(Y)`). Person(features/workspace/model.js, platform.md 2.1)의 `face` 를 그린다: `{ initials, color }`.
// 색은 토큰 이름(acc · ok · warn · mut)이고 칸의 클래스로 옮긴다(Tailwind 가 글자 그대로 찾을 수 있게 표로 둔다). 얼굴은 장식이다 - 이름은 곁의 글이나 `title` 이 말한다.
// `PersonFaces` 는 겹친 줄(머리의 사람 줄)이고 넘치는 사람은 `+N` 하나로 접는다. 지금 여기 있는 사람(D780)은 또렷하고 나머지는 흐리다(`away`) - 얼굴 위에는 점도 표지도 얹지 않는다.
const TONES = {
  // 겹쳐 그리므로 면은 불투명하다(칩 · chip-info 처럼 색을 판의 면에 섞는다)
  acc: 'bg-[color-mix(in_srgb,var(--color-acc)_16%,var(--color-panel))] text-acc',
  ok: 'bg-[color-mix(in_srgb,var(--color-ok)_16%,var(--color-panel))] text-ok',
  warn: 'bg-[color-mix(in_srgb,var(--color-warn)_18%,var(--color-panel))] text-warn',
  mut: 'bg-panel2 text-mut',
}

export default function PersonFace({ person, size = 20, away = false, className = '' }) {
  const face = person && person.face ? person.face : { initials: '?', color: 'mut' }
  const tone = TONES[face.color] || TONES.mut
  return (
    <span aria-hidden="true" title={person?.name || undefined} data-testid="person-face" data-away={away || undefined}
      className={`person-face inline-flex shrink-0 items-center justify-center rounded-full font-semibold leading-none ring-2 ring-panel ${tone} ${className}`}
      style={{ width: size, height: size, fontSize: Math.max(9, Math.round(size * 0.42)) }}>
      {face.initials || '?'}
    </span>
  )
}

/** 겹친 얼굴 줄 - 앞의 `max` 명과 `+N`. 접근 이름은 사람들의 이름을 잇는다(`label`). 누가 있는지 아는 자리(`here` 가 하나라도 선 줄)에서만 나머지가 흐려진다 */
export function PersonFaces({ people = [], max = 3, size = 22, testId = 'person-faces' }) {
  const list = Array.isArray(people) ? people.filter(Boolean) : []
  if (!list.length) return null
  const shown = list.slice(0, max)
  const rest = list.length - shown.length
  const label = list.map((p) => (p.here ? `${p.name} (here now)` : p.name)).join(', ')
  const known = list.some((p) => p.here)
  return (
    <span role="img" aria-label={label} title={label} className="inline-flex items-center -space-x-0.5" data-testid={testId}>
      {shown.map((p) => <PersonFace key={p.id} person={p} size={size} away={known && !p.here} />)}
      {rest > 0 && (
        <span aria-hidden="true" className="inline-flex shrink-0 items-center justify-center rounded-full bg-panel2 text-mut ring-2 ring-panel tabular-nums"
          style={{ width: size, height: size, fontSize: Math.max(9, Math.round(size * 0.4)) }}>+{rest}</span>
      )}
    </span>
  )
}
