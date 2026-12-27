// 상태 한 낱말(D786) - 앞에 점이나 표지를 찍지 않는다. 낱말이 상태를 말하고 색 · 굵기 · 빛이 거든다:
//   실패는 붉은 글, 사람이 볼 일은 본문색의 중간 굵기, 도는 중은 빛이 지나가는 글(움직임 줄이기에서는 평범한 글), 그 밖은 흐린 글이다.
// `tone` 은 lib/statusStyle.js 의 `stateTone` 따위다. 낱말이 설 자리가 없는 곳(레일 · 목록 줄의 끝)은 기다리는 수나 도는 호(RunningArc.jsx)로 말한다.
const LOOK = { err: 'err', down: 'err', failed: 'err', warn: 'attention', waiting: 'attention', partial: 'attention', live: 'live' }

export default function StateWord({ tone = 'idle', className = '', children, ...rest }) {
  const look = LOOK[tone]
  return (
    <span className={`status-text ${className}`.trim()} data-look={look} {...rest}>
      <span className={look === 'live' ? 'shimmer-text min-w-0 truncate' : 'min-w-0 truncate'}>{children}</span>
    </span>
  )
}
