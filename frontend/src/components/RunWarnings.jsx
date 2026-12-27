// run.json 의 `warnings`(D470) — 끝난 run 이 사람에게 알려야 하는 일. 건너뛴 기억 단계(`memory_skipped`), 집계에서 빠진 작업자(`aggregate_candidate_failed`),
// 공유 폴더 때문에 하나씩 돈 병렬 그룹(`parallel_serialized`, D563)이다. 항목은 `{kind, node, reason}` 이고 사유는 사람이 읽는 한 줄로 접힌 곳에 둔다.
// 옛 기록에는 이 칸이 없다 — 없으면 그리지 않는다. 모르는 kind 도 그리지 않는다.
// Runs 상세 · Chat 답변 칸 · 실행 요약(Team · Studio)이 같은 상자를 쓴다. 시작 때의 경고(`RepositoryWarnings` — 번들 충돌)와는 다른 자리다.
import Notice from './Notice.jsx'
import { humanizeId } from '../lib/format.js'
import { plainErrorLine } from '../lib/plainText.js'

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`

const TITLES = {
  memory_skipped: (n) => `Memory skipped on ${plural(n, 'node')}`,
  aggregate_candidate_failed: (n) => `${plural(n, 'worker')} left out of the comparison`,
  parallel_serialized: (n) => `${plural(n, 'parallel group')} ran one at a time`,
}

const runNotes = (run) =>
  (Array.isArray(run?.warnings) ? run.warnings : []).filter((w) => w && TITLES[w.kind] && w.node)

function Note({ kind, items, max }) {
  return (
    <Notice tone="warn" title={TITLES[kind](new Set(items.map((w) => w.node)).size)}>
      {items.slice(0, max).map((w, i) => (
        <div key={i}>{humanizeId(w.node)} · {plainErrorLine(String(w.reason || ''))}</div>
      ))}
      {items.length > max && <div>and {items.length - max} more</div>}
    </Notice>
  )
}

export default function RunWarnings({ run, max = 4, className = '' }) {
  const items = runNotes(run)
  if (!items.length) return null
  return (
    <div data-testid="run-warnings" className={`space-y-2 ${className}`}>
      {[...new Set(items.map((w) => w.kind))].map((kind) => (
        <Note key={kind} kind={kind} items={items.filter((w) => w.kind === kind)} max={max} />
      ))}
    </div>
  )
}
