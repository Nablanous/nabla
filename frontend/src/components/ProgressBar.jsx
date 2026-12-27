// 막대(progress) — 끝이 있는 긴 일(설치 · 클론)의 진행(ui-overhaul §6.5). 모양은 index.css 의 `.progress`(2px 트랙 + 자식 `<i>` 가 채움)다.
// 로딩 표시는 셋뿐이고 섞지 않는다 — 한 줄 진행은 글 빛(ActivityIndicator), 목록의 첫 그림은 Skeleton, 끝이 있는 긴 일이 이 막대다.
//   · value — 비율 0..1(벗어나면 잘라 낸다). 끝을 모르면 null: 짧은 조각이 오가고(너비는 CSS 가 쥔다) aria-valuenow 는 달지 않는다.
//   · label — 필수. 무엇이 진행 중인지(`Installing Codex`)를 말하는 접근 이름이다 — 이름 없는 progressbar 는 읽히지 않는다.
//   · className — 너비 · 여백 같은 배치(`mt-2` 등). 높이는 2px 로 고정이다.
export default function ProgressBar({ value = null, label, className = '', testId }) {
  const ratio = value == null ? NaN : Number(value)
  const known = Number.isFinite(ratio)
  const pct = known ? Math.round(Math.min(1, Math.max(0, ratio)) * 100) : 0
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? pct : undefined}
      data-indeterminate={known ? undefined : ''} data-testid={testId} className={`progress ${className}`}>
      <i style={known ? { width: `${pct}%` } : undefined} />
    </div>
  )
}
