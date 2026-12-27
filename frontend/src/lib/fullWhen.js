// 시각의 전체 꼴(UI8) — 칸에는 `Today 14:02` · `Oct 21` 같은 사람 말(`fmtWhen`)이 서고, 정확한 날짜 · 시각은 툴팁(title)으로만 둔다.
// 읽을 수 없는 값은 undefined 라 title 이 아예 붙지 않는다(`Invalid Date` 가 툴팁에 뜨지 않는다). 브라우저 시간대의 로캘 표기다.
export const fullWhen = (iso) => {
  const d = new Date(iso)
  return iso && !Number.isNaN(d.getTime()) ? d.toLocaleString() : undefined
}
