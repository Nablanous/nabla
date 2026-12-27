// 도는 중의 호(D786) - 낱말을 둘 수 없는 자리에서 지금 일하고 있다고 말하는 그림은 앱 전체에 이것 하나다: 옅은 고리 위를 짧은 호가 돈다(움직임 줄이기면 그 모양으로 멈춰 선다).
// 낱말이 서면 호 대신 낱말 위로 빛이 지나간다(StateWord). 다른 상태에는 그림이 없다 - 낱말이나 수가 말한다. 곁의 글이 뜻을 말하면 `label` 을 비우고, 호만 서는 자리는 이름을 준다.
export default function RunningArc({ label = '', size = 11, className = '' }) {
  return (
    <svg className={`running-arc shrink-0 motion-safe:animate-spin ${className}`.trim()} width={size} height={size} viewBox="0 0 16 16" fill="none"
      role={label ? 'img' : undefined} aria-label={label || undefined} aria-hidden={label ? undefined : 'true'}>
      <path d="M8 2.5a5.5 5.5 0 1 1 0 11a5.5 5.5 0 1 1 0-11" stroke="var(--color-mut)" strokeOpacity="0.22" strokeWidth="1.75" />
      <path d="M8 2.5A5.5 5.5 0 0 1 13.5 8" stroke="var(--color-ink)" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  )
}
