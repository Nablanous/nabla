// 찾기 막대가 쓰는 작은 순수 규칙(ux12-traycer-extras) — 다음/이전 순환 · 개수 문구. 지금 쓰는 쪽은 터미널 찾기(components/TerminalFind.jsx)다.
// 대화 검색 · 대화 안 찾기(강조 분할 · 팔레트의 찾기 사건)는 Nabla 의 Chat 화면과 함께 걷었다(D654).

/** 다음 · 이전으로 한 칸 — 끝에서 처음으로 돌아간다. 일치가 없으면 -1, 현재가 없을 때(-1)는 다음이면 처음, 이전이면 마지막. */
export function stepIndex(index, count, dir) {
  if (!(count > 0)) return -1
  if (!(index >= 0)) return dir < 0 ? count - 1 : 0
  return (((index + (dir < 0 ? -1 : 1)) % count) + count) % count
}

/** 찾기 막대의 개수 문구 — 빈 검색어는 빈 글, 일치가 없으면 `No matches`, 있으면 `2/5`. */
export function countLabel(index, count, query) {
  const q = typeof query === 'string' ? query : ''
  if (!q.trim()) return ''
  if (!(count > 0)) return 'No matches'
  return `${Math.max(0, index) + 1}/${count}`
}
