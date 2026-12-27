// run 결과가 "초록 Completed" 로만 보이지 않게 하는 두 표지 — 검증 미통과(`outcome.unresolved`)와 토큰 합계의
// 완전성(`totals.tokens_unknown_calls`·`tokens_complete`, 분야 09). Chat·Runs·Build 가 이 한 벌을 쓴다(V2-F-2·V2-F-5).
//
// 미해결 문구는 CLI(`backend/cli.py` 의 `_unresolved_lines`)와 같은 영문이다 — 터미널과 화면이 같은 말을 해야 한 run 을
// 두 곳에서 본 사람이 같은 사건으로 읽는다. 표제는 `kind` 로 가른다: gate(사람이 거절한 인계가 재검증을 못 넘었다) ·
// branch(판정을 못 읽어 닫힌 분기) · dispatch(감독자 루프가 예산 소진·정체로 끝났다, D137) · 없음(루프 검증 미통과).
import { fmtTokens } from './format.js'

export const unresolvedList = (run) => {
  const u = run?.outcome?.unresolved
  return Array.isArray(u) ? u : []
}

export function unresolvedTitle(u) {
  if (u?.kind === 'gate') return 'Handoff rejected'
  if (u?.kind === 'branch') return 'Branch not taken'
  if (u?.kind === 'dispatch') return 'Dispatch not finished'
  return 'Verification not passed'
}

// 진단 꼬리 — 기법마다 키가 다르다(failed_items 목록·문자열, 없으면 gap). CLI 와 같은 우선순위·길이.
function tail(u) {
  const items = u?.failed_items
  if (Array.isArray(items) && items.length) return ' · ' + items.slice(0, 3).map(String).join(' / ')
  if (typeof items === 'string' && items.trim()) return ' · ' + items
  const gap = String(u?.gap ?? '').trim()
  return gap ? ' · ' + gap.slice(0, 160) : ''
}

export function unresolvedDetail(u) {
  if (u?.kind === 'gate') {
    return `'${u.target}' was not run: the reworked handoff from '${u.checker}' did not pass re-verification${tail(u)}`
  }
  if (u?.kind === 'branch') return `'${u.checker}' verdict could not be read${tail(u)}`
  if (u?.kind === 'dispatch') return `'${u.checker}' was still picking workers after ${u.iterations} round(s)${tail(u)}`
  const rounds = u?.max_iterations != null ? `${u?.iterations}/${u.max_iterations}` : `${u?.iterations}`
  return `'${u?.checker}' verdict unresolved after ${rounds} rework rounds (last verdict=${u?.last_verdict || '?'})${tail(u)}`
}

// 한 줄 — "Handoff rejected — 'b' was not run: …"
export const unresolvedLine = (u) => `${unresolvedTitle(u)} — ${unresolvedDetail(u)}`

// 목록의 머리 — 종류가 하나면 그 표제, 섞였으면 "Unresolved"
export function unresolvedHeading(list) {
  const titles = [...new Set(list.map(unresolvedTitle))]
  return titles.length === 1 ? titles[0] : 'Unresolved'
}

// 토큰을 못 받은 호출 수. run 문서(totals)와 목록 요약(tokens_unknown_calls) 둘 다 받는다.
// `tokens_complete === false` 인데 수가 없으면 -1(미상 호출이 있다는 것만 안다). 완전하거나 옛 기록이면 0.
export function unknownCalls(totalsOrSummary) {
  const n = totalsOrSummary?.tokens_unknown_calls
  if (Number.isInteger(n) && n > 0) return n
  return totalsOrSummary?.tokens_complete === false ? -1 : 0
}

// 토큰 합계 표기. 못 받은 호출이 있으면 합계는 하한이다 — "≥12.3k tokens · 2 calls unknown".
// 정확한 수처럼 보이던 부분 합(API 노드만 더한 값)을 그대로 두지 않는다(분야 09). 하나도 못 받았으면 하한이 0 이라 할 말이 없다 — 모른다고만 한다.
export function tokenText(total, unknown = 0) {
  const t = Number(total) > 0 ? fmtTokens(total) : null
  if (unknown !== 0) {
    if (!t) return 'Tokens unknown'
    const calls = unknown > 0 ? `${unknown} call${unknown === 1 ? '' : 's'} unknown` : 'some calls unknown'
    return `≥${t} tokens · ${calls}`
  }
  return t ? `${t} tokens` : null
}

// 목록 칸처럼 짧은 자리 — "≥12.3k". 하나도 못 받았으면 빈 값이다
export function tokenShort(total, unknown = 0) {
  const t = fmtTokens(total)
  if (unknown !== 0) return Number(total) > 0 ? `≥${t}` : null
  return t
}
