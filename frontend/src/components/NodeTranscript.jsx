// 노드 패널의 출력 — 그 노드의 node_output 을 글 · 생각 · 도구 호출(+결과) · 알림으로 접는다(lib/cliTranscript.js 의 transcriptRounds, Chat 과 같은 접기).
// 도구 호출은 한 줄로 접혀 있고, 누르면 run 기록이 싣는 칸(대상 · 설명 · 바뀐 줄 · 결과 · 출력의 앞부분)을 펼친다(callDetail). 회차가 여럿이면 회차마다 머리를 둔다.
import { Fragment, useMemo, useState } from 'react'
import { callDetail, transcriptRounds } from '../lib/cliTranscript.js'
import { IconChevronRight } from './icons.jsx'
import RunningArc from './RunningArc.jsx'

function ToolCallRow({ call, running }) {
  const [open, setOpen] = useState(false)
  const d = callDetail(call, { running })
  return (
    <div className="my-0.5" data-testid="tool-call" data-state={d.state}>
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="w-full min-w-0 flex items-center gap-1.5 rounded-sm px-0.5 text-left font-mono text-xs hover:bg-hover">
        <IconChevronRight size={11} className={`shrink-0 text-dim transition-transform ${open ? 'rotate-90' : ''}`} />
        <span className="shrink-0 font-medium text-ink">{d.title}</span>
        {d.summary && <span className="min-w-0 truncate text-mut">{d.summary}</span>}
        {d.state === 'running' ? <RunningArc label={d.status} className="ml-auto" />
          : d.badge && <span className={`ml-auto shrink-0 ${d.state === 'failed' ? 'text-err' : 'text-dim'}`}>{d.badge}</span>}
      </button>
      {open && (
        <div className="mb-1.5 ml-5 mt-1 space-y-1 border-l border-line pl-2.5" data-testid="tool-call-detail">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
            {d.fields.map(([name, value]) => (
              <Fragment key={name}>
                <dt className="text-dim">{name}</dt>
                <dd className="min-w-0 whitespace-pre-wrap break-all font-mono text-mut">{value}</dd>
              </Fragment>
            ))}
          </dl>
          {d.output && (
            <>
              <pre data-testid="tool-call-output"
                className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded border border-line bg-bg/60 px-2 py-1 font-mono text-xs text-ink">{d.output.text}</pre>
              {d.output.more && <div className="text-xs text-dim">First {d.output.shown} of {d.output.total} lines — the run log keeps only the start of each result</div>}
            </>
          )}
        </div>
      )}
    </div>
  )
}

// 생각 한 덩이 — 생각 블록이 사건 하나라(D588) 8,000자까지 온다. 패널에는 Chat 의 CLI 꼴과 같은 200자만 두고 전문은 호버 · Trace 에서 본다
const THOUGHT_EXCERPT = 200
const excerpt = (text) => (text.length > THOUGHT_EXCERPT ? `${text.slice(0, THOUGHT_EXCERPT - 1).trimEnd()}…` : text)

function Entry({ entry, running }) {
  if (entry.kind === 'tool') return <ToolCallRow call={entry} running={running} />
  if (entry.kind === 'text') return <pre className="my-1 whitespace-pre-wrap font-mono text-xs leading-relaxed text-ink">{entry.text}</pre>
  if (entry.kind === 'think') {
    // 글 없는 생각 표지는 줄이 아니다 — 보일 것이 없고 일반적인 `Thinking` 낱말을 세우지 않는다(D639)
    if (!entry.text) return null
    const long = entry.text.length > THOUGHT_EXCERPT
    return <div className="text-xs italic text-dim" title={long ? entry.text : undefined}>{excerpt(entry.text)}</div>
  }
  return <div className="text-dim">{entry.text}</div>
}

// 도는 중인 호출은 그 노드가 아직 머무는 회차에만 있다(transcriptRounds 의 current) — 새 회차가 막 시작해 아직 출력이 없어도, 안쪽 노드 · 인스턴스가
// 서로 다른 회차에 있어도 앞 회차의 결과 없는 호출을 도는 중으로 그리지 않는다
export default function NodeTranscript({ events = [], live = false }) {
  const rounds = useMemo(() => transcriptRounds(events), [events])
  const many = rounds.length > 1
  const nodes = new Set(rounds.map((r) => r.node)).size > 1
  return rounds.map((round) => {
    const latest = live && round.current
    return (
      <div key={`${round.node}#${round.iteration}`} data-testid="node-transcript-round" data-node={round.node} data-iteration={round.iteration}>
        {many && <div className="mt-2 text-xs text-dim">{nodes ? `${round.node} · Round ${round.iteration}` : `Round ${round.iteration}`}</div>}
        {/* 결과가 없는 호출이 도는 중인가 — call_id 를 주는 어댑터는 결과를 낸다. id 를 주지 않는 기록(옛 서버 · API 에이전트)은 마지막 사건이 든 묶음의 끝 호출만 도는 중이다 */}
        {round.entries.map((entry, i) => (
          <Entry key={i} entry={entry} running={latest && entry.kind === 'tool' && !entry.result && (!!entry.call || (round.last && i === round.entries.length - 1))} />
        ))}
      </div>
    )
  })
}
