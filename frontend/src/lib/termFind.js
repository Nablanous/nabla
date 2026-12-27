// 터미널 출력 안 찾기의 순수 규칙(ux12-traycer-extras) — `@xterm/addon-search` 없이 xterm 코어의 버퍼 읽기로 한다(새 의존성 0, 사람 답: "xterm 코어로").
// 동작은 Traycer 의 `terminal-tile-find-adapter.ts` 와 Orca 의 `TerminalSearch.tsx`(둘 다 addon 을 쓴다)를 참고했다 — 코드는 옮기지 않았다.
//
// 두 경계를 직접 다뤄야 해서 순수 함수로 떼어 잰다:
//   · **줄바꿈(wrapped)** — 한 논리 줄이 화면 폭에서 꺾여 여러 버퍼 줄이 된다. 꺾인 줄은 이어서 찾아야 하고(`ijkl` 이 줄 끝과 다음 줄 처음에 걸쳐 있다),
//     찾은 자리는 `select(col, row, len)` 의 칸 수(`len`)로 줄을 넘어 흐른다.
//   · **넓은 글자** — 한글 · 한자는 2칸이라 문자 오프셋과 칸 오프셋이 다르다. 문자 → 칸 지도(`cells` · `ends`)를 줄마다 만들되, ASCII 만 든 줄은 지도 없이(항등) 둔다.
import { findTextMatches } from './findEngine.js'

/** `lines` = `[{ row, text, isWrapped, cells, ends }]`(버퍼 줄 순서) → 일치 `[{ row, col, len }]`.
 *  `row` 는 일치가 시작하는 버퍼 줄, `col` 은 그 줄의 시작 칸, `len` 은 차지하는 칸 수(줄을 넘으면 `cols` 폭으로 이어 센다).
 *  `cells[i]` / `ends[i]` 는 UTF-16 단위 i 가 시작 · 끝나는 칸(없으면 항등: i · i+1). `isWrapped` 인 줄은 앞 줄에 이어진다. */
export function findInLines(lines, query, { matchCase = false, cols = 80 } = {}) {
  if (typeof query !== 'string' || !query || !Array.isArray(lines) || !lines.length) return []
  const out = []
  let i = 0
  while (i < lines.length) {
    // 논리 줄 하나 — 첫 줄과 그 뒤에 이어진(isWrapped) 줄들
    let j = i + 1
    while (j < lines.length && lines[j] && lines[j].isWrapped) j += 1
    let text = ''
    const rowOf = []
    const cellOf = []
    const endOf = []
    for (let k = i; k < j; k += 1) {
      const line = lines[k]
      const t = line && typeof line.text === 'string' ? line.text : ''
      for (let u = 0; u < t.length; u += 1) {
        rowOf.push(line.row)
        cellOf.push(line.cells && Number.isFinite(line.cells[u]) ? line.cells[u] : u)
        endOf.push(line.ends && Number.isFinite(line.ends[u]) ? line.ends[u] : u + 1)
      }
      text += t
    }
    for (const m of findTextMatches(text, query, matchCase)) {
      const start = m.offset
      const last = m.offset + m.length - 1
      const row = rowOf[start]
      const col = cellOf[start]
      const endRow = rowOf[last]
      const endCell = endOf[last]
      const len = endRow === row ? endCell - col : (cols - col) + (endRow - row - 1) * cols + endCell
      out.push({ row, col, len })
    }
    i = j
  }
  return out
}

/** 버퍼(`term.buffer.active` 꼴: `length` · `getLine(i)`)를 `findInLines` 의 입력으로 읽는다. 다음 줄이 이어지는 줄은 오른쪽 공백을 지우지 않는다(꺾이는 자리의
 *  공백도 글자다). 넓을 수 있는 글자(ASCII 밖)가 든 줄만 `getCell` 로 칸 지도를 만든다 — 스크롤백 전체를 칸 단위로 읽지 않는다. */
export function readBufferLines(buffer) {
  const lines = []
  const n = buffer && Number.isInteger(buffer.length) ? buffer.length : 0
  for (let i = 0; i < n; i += 1) {
    const line = buffer.getLine(i)
    if (!line) continue
    const next = i + 1 < n ? buffer.getLine(i + 1) : null
    const continues = !!(next && next.isWrapped)
    const text = line.translateToString(!continues)
    const entry = { row: i, text, isWrapped: !!line.isWrapped, cells: null, ends: null }
    if (/[^\u0000-\u007f]/.test(text)) {
      const cells = []
      const ends = []
      for (let x = 0; x < line.length; x += 1) {
        const cell = line.getCell(x)
        if (!cell) break
        const width = cell.getWidth()
        if (width === 0) continue                      // 넓은 글자의 뒤 칸 — 글자는 앞 칸에서 한 번 센다
        const units = (cell.getChars() || ' ').length   // 빈 칸은 translateToString 이 공백 하나로 쓴다
        for (let u = 0; u < units; u += 1) { cells.push(x); ends.push(x + width) }
      }
      if (cells.length >= text.length) { entry.cells = cells; entry.ends = ends }   // 어긋나면(드문 결합 글자) 항등으로 둔다
    }
    lines.push(entry)
  }
  return lines
}
