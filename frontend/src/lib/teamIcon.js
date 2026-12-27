// 팀 아이콘의 자리(D739) - 멤버의 얼굴을 모아 앉혀 여럿이 함께 일하는 무리로 읽히게 한다. 그리기는 components/cards/TeamIcon.jsx 다.
// 자리는 100 단위 정사각에 [가운데 x, 가운데 y, 지름]이다. 40px 이상의 상자는 넷까지(하나 · 대각선 둘 · 삼각형 셋 · 2×2 넷) 앉히고, 자리끼리 닿지 않아 얼굴과 로고가 온전히 보인다.
// 그보다 작은 상자는 단체 사진이다(D855): 리드가 앞에 크게 서고 둘까지가 뒤에 선다. 여기서도 자리끼리 닿지 않는다 - 판도 도려낸 틈도 없이 모두 온전히 보인다. 24px 보다 작으면 리드와
// 한 명만 선다 - 셋째 얼굴은 알아볼 수 없게 작다. 앉지 못한 멤버는 그리지 않는다(`+n` 이 없다 - 온 수는 툴팁과 상세가 말한다). 자리마다 AgentAvatar 하나가 그 지름으로 선다.
import { outerLabel } from './privateText.js'

// 멤버 수(0 은 빈 팀 - 사람들 표지 하나)마다 한 줄이다. 줄보다 많은 멤버는 마지막 줄에 앉는다
const FULL = [
  [[50, 50, 76]],
  [[50, 50, 88]],
  [[29, 29, 58], [71, 71, 58]],
  [[50, 26, 47], [25.5, 73, 47], [74.5, 73, 47]],
  [[25.5, 26, 47], [74.5, 26, 47], [25.5, 74, 47], [74.5, 74, 47]],
]
const PHOTO = [
  [[50, 50, 100]],
  [[50, 50, 100]],
  [[31.5, 68.5, 63], [73, 27, 54]],
  [[50, 70, 60], [23, 23, 46], [77, 23, 46]],
]
// 넷까지 앉히는 가장 작은 상자와, 단체 사진에 셋이 서는 가장 작은 상자(px)
const FULL_FROM = 40
const TRIO_FROM = 24
// 단체 사진에서 로고가 서는 크기 - 로고에는 얼굴의 테두리가 없어 자리를 다 채우면 한 색 로고 셋이 한 덩어리로 붙어 보인다
const LOGO = 0.93

/**
 * 상자 size(px)에 멤버 count 명을 앉힌 자리 - 앞(리드)부터 `{ x, y, d, logo }`. x · y 는 자리의 왼쪽 위(px), d 는 지름, `logo` 는 얼굴이 로고인 에이전트의 로고가 서는 크기다.
 * 멤버가 없으면 빈 자리 하나다(그 얼굴은 그리는 쪽이 고른다).
 */
export function teamSeats(count, size) {
  const photo = size < FULL_FROM
  const table = photo ? PHOTO.slice(0, size < TRIO_FROM ? 3 : 4) : FULL
  return table[Math.max(0, Math.min(count, table.length - 1))].map(([cx, cy, share]) => {
    const d = (share * size) / 100
    return { x: (cx * size) / 100 - d / 2, y: (cy * size) / 100 - d / 2, d, logo: photo && count > 1 ? d * LOGO : d }
  })
}

// 이름은 접근 이름 · 툴팁(바깥 표면, D703)에 선다 - 역할 · 에이전트 이름에 든 주소는 걷고, 남는 글이 없으면 id 다
const nameOf = (m) => (typeof m === 'string' ? outerLabel(m) : outerLabel(m.name || m.id, m.id))

/** 아이콘의 접근 이름 · 툴팁 - 앉은 멤버(앞의 shown 명)의 이름을 읽고 앉지 못한 수를 덧붙인다(`Lead, Coder and 3 more`). 이름을 하나도 모르면 수만 말한다 */
export function teamIconLabel(members, shown) {
  const total = members.length
  if (!total) return ''
  const names = members.slice(0, Math.max(1, shown)).map(nameOf)
  if (!names.some(Boolean)) return `${total} agent${total === 1 ? '' : 's'}`
  const read = names.map((n) => n || 'Unnamed agent')
  const more = total - read.length
  if (more > 0) return `${read.join(', ')} and ${more} more`
  if (read.length === 1) return read[0]
  return `${read.slice(0, -1).join(', ')} and ${read[read.length - 1]}`
}
