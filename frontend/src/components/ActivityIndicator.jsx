// 활동 표시(D118) — "지금 일하는 중" 을 한 줄 글로 말한다. 점 셋(활동 점)은 걷었다(ui-overhaul §6.5): 라벨 글자 위로 옅은 빛이
// 1.6초에 한 번 지나간다(`.shimmer-text`). 글은 곧바로 멈춘 채 보이고 빛은 1초 뒤부터 돈다 — 빠른 일에 깜빡이지 않는다.
//
// 색·움직임만으로 말하지 않는다 — 라벨이 같이 선다. 움직임 줄이기(prefers-reduced-motion)에서는 빛 없는 평범한 글이다(index.css).
// `live` 를 주면 스크린리더에 라벨이 바뀔 때마다 알린다(role=status) — 한 화면에 여러 개면 주 표시 하나에만 준다.
//   · tone — acc(기본)는 색을 더하지 않는다: 라벨은 호출부가 정한 글자색(대개 text-dim)을 따른다. 점 셋이 억양색을 맡던 때의 호출부들이
//     이미 글자색을 정해 두었으므로 기본 톤이 그것을 파랗게 덮지 않는다. 그 밖의 톤(blue · live · mut · warn)은 라벨의 글자색이 된다.
//   · 라벨이 없으면 화면 밖 읽기 전용 "Working" 과, 눈에 보이는 작은 뼈대 막대(글이 아닌 표시, 6px 높이에 2px 모서리 - 알약이 아니다, D710)가 선다.
//   · data-activity="label" — 보이는 라벨 글자의 시험용 표식(움직임 줄이기에서 animation-name 이 none 인지 잰다).
const TONE = { acc: '', blue: 'text-blue', live: 'text-live', mut: 'text-mut', warn: 'text-warn' }

export default function ActivityIndicator({ label = '', live = false, className = '', tone = 'acc' }) {
  const color = TONE[tone] ?? ''
  return (
    <span className={`inline-flex items-center gap-1.5 ${className}`}
      role={live ? 'status' : undefined} aria-live={live ? 'polite' : undefined}>
      {label ? (
        <span className={`shimmer-text ${color}`} data-activity="label">{label}</span>
      ) : (
        <>
          <span className="skeleton inline-block h-1.5 w-8 rounded-[2px] bg-line2" aria-hidden="true" />
          <span className="sr-only">Working</span>
        </>
      )}
    </span>
  )
}
