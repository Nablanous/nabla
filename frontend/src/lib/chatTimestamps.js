// 메시지 시각은 브라우저의 달력 날짜로 읽는다(봇 대화 · Nabla network 의 줄, D654 - 대화 줄을 5분 묶음으로 나누던 Chat 화면의 규칙은 그 화면과 함께 걷었다).
// now 는 호출자가 주어 자정·연말·DST 경계도 같은 규칙으로 재현한다.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

function dateOf(value) {
  if (!(value instanceof Date) && typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return null
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? date : null
}

const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()

export function formatChatTimestamp(value, now) {
  const date = dateOf(value)
  const today = dateOf(now)
  if (!date || !today) return ''
  const time = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  if (sameDay(date, today)) return `Today ${time}`
  const yesterday = new Date(today)
  yesterday.setDate(yesterday.getDate() - 1)
  if (sameDay(date, yesterday)) return `Yesterday ${time}`
  const year = date.getFullYear() === today.getFullYear() ? '' : `, ${date.getFullYear()}`
  return `${MONTHS[date.getMonth()]} ${date.getDate()}${year}, ${time}`
}
