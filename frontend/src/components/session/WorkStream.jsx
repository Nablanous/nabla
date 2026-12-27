// 에이전트가 한 일(D790) - 도는 동안은 `Working for 4m 14s` 아래에 마지막 몇 줄이 서고, 끝나면 `Worked for 48s` 한 줄로 접힌다. 한 줄은 그림 · 한 일 · 대상 · 결과이고(lib/workRows.js),
// 움직이는 것은 지금 하는 일 하나뿐이다. 하위 에이전트의 줄을 누르면 그 대화가 열린다.
import { useMemo, useState } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'
import HarnessLogo from '../HarnessLogo.jsx'
import Markdown from '../Markdown.jsx'
import { SentText } from '../ExecRecord.jsx'
import { IconChevronRight, IconFile, IconFolder, IconGlobe, IconPencil, IconPlug, IconSearch, IconTasks, IconTerminal, IconWrench } from '../icons.jsx'
import { elapsedText, workedText } from '../../lib/chatStatus.js'
import { many } from '../../lib/swarm.js'
import { useSecond } from '../../lib/useSwarm.js'
import { workBlocks, workRows } from '../../lib/workRows.js'

const ICON = { read: IconFile, list: IconFolder, search: IconSearch, fetch: IconGlobe, web: IconGlobe, shell: IconTerminal, edit: IconPencil, write: IconPencil, todo: IconTasks, mcp: IconPlug }
const SHOWN = 6                    // 도는 동안 보이는 마지막 줄 - 앞의 일은 `12 earlier steps` 뒤에 있다. 아직 도는 일은 앞에 있어도 보이고, 감출 것이 하나뿐이면 그냥 보인다
const CROWD = 40                   // 함께 도는 일이 이보다 많으면(천이 도는 스웜의 코디네이터, D851) 마지막 이만큼만 선다
const PAGE = 200                   // 펴면 한 번에 서는 줄 - 나머지는 눌러 이어 본다
const LONG_THOUGHT = 280

const secondsSince = (from, now) => (from == null ? null : Math.max(0, (now - from) / 1000))
const lastLine = (text) => (text || '').trimEnd().split('\n').pop().trim()

function Chevron({ open }) {
  return <IconChevronRight size={12} className={open ? 'work-chevron work-chevron-open' : 'work-chevron'} />
}

/** 접고 펴는 흐린 글 한 줄 - `Worked for 48s` · `12 earlier steps` */
function FoldLine({ open, onToggle, children, testId }) {
  return <button type="button" className="work-line" aria-expanded={open} onClick={onToggle} data-testid={testId}><span>{children}</span><Chevron open={open} /></button>
}

// 그 줄이 무엇을 받아 무엇을 냈나 - 줄에 다 보인 것은 다시 적지 않는다. 첫 칸이 대상이고, 대상이 없는 호출이면 상태뿐이라 넘긴 글을 쓴다
function detailOf(row) {
  const [name, value = ''] = row.detail.fields[0] || []
  const given = (name && name !== 'Result' && name !== 'Description' && name !== 'Changes' ? value : row.entry.input || '').trim()
  const { output } = row.detail
  return output || (given && given !== (row.code || row.target)) ? { given, output } : null
}

function ToolRow({ row, now, moving }) {
  const [open, setOpen] = useState(false)
  const Icon = ICON[row.icon] || IconWrench
  const detail = row.live ? null : detailOf(row)
  const took = row.live ? secondsSince(row.startedAt, now) : row.seconds
  const writing = moving ? lastLine(row.entry.preview?.text) : ''
  const Line = detail ? 'button' : 'div'
  return (
    <div className="work-item" data-testid="work-row" data-state={row.state} data-kind={row.icon}>
      <Line className="work-row" title={row.title || undefined} {...(detail && { type: 'button', 'aria-expanded': open, onClick: () => setOpen((o) => !o) })}>
        <Icon size={16} className="work-icon" />
        <span className="work-what">
          <span className={moving ? 'work-verb shimmer-text' : 'work-verb'}>{row.verb}</span>
          {row.target && <span className="work-target">{row.target}</span>}
          {row.code && <code className="work-code">{row.code}</code>}
        </span>
        <span className="work-end">
          <span className={row.state === 'failed' ? 'text-err' : undefined}>{row.result || (took >= 1 && elapsedText(took))}</span>
          {detail && <Chevron open={open} />}
        </span>
      </Line>
      {writing && <div className="work-out">{writing}</div>}
      {open && detail && (
        <div className="work-detail" data-testid="work-detail">
          {detail.given && <pre>{detail.given}</pre>}
          {detail.output && <pre data-output>{detail.output.text}</pre>}
          {detail.output?.more && <p>First {detail.output.shown} of {detail.output.total} lines</p>}
        </div>
      )}
    </div>
  )
}

function AgentRow({ row, now, moving, agent, agentOf, onOpen }) {
  const took = row.live ? secondsSince(row.startedAt, now) : row.seconds
  return (
    <div className="work-item" data-testid="work-row" data-state={row.state} data-kind="agent">
      <button type="button" className="work-row" onClick={() => onOpen(row)}>
        <span className="work-icon">{row.open ? <AgentAvatar agent={agentOf?.(row.agentRef)} agentRef={row.agentRef} size={16} /> : <HarnessLogo agent={agent} size={16} />}</span>
        <span className="work-what">
          <span className={moving ? 'work-verb shimmer-text' : 'work-verb'}>{row.verb}</span>
          <span className="work-target">{row.target}</span>
        </span>
        <span className="work-end">
          <span className={row.result ? 'text-err' : undefined}>{row.result || (took >= 1 && elapsedText(took))}</span>
          <IconChevronRight size={12} />
        </span>
      </button>
    </div>
  )
}

function Thought({ text }) {
  const [open, setOpen] = useState(false)
  const long = text.length > LONG_THOUGHT || text.split('\n').length > 3
  return (
    <div className="work-think" data-testid="work-thought">
      <p data-clamp={(long && !open) || undefined}>{text}</p>
      {long && <button type="button" className="work-more" onClick={() => setOpen((o) => !o)}>{open ? 'Show less' : 'Show more'}</button>}
    </div>
  )
}

function Looks({ block, ...rest }) {
  const [open, setOpen] = useState(false)
  const Icon = ICON[block.icon]
  return (
    <div className="work-item" data-testid="work-looks">
      <button type="button" className="work-row" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Icon size={16} className="work-icon" />
        <span className="work-what"><span className="work-verb">{block.verb}</span></span>
        <span className="work-end"><span /><Chevron open={open} /></span>
      </button>
      {open && <div className="work-inside">{block.rows.map((row) => <ToolRow key={row.key} row={row} {...rest} />)}</div>}
    </div>
  )
}

function Block({ block, moving, now, agent, agentOf, onOpen }) {
  if (block.kind === 'looks') return <Looks block={block} now={now} />
  if (block.kind === 'agent') return <AgentRow row={block} now={now} moving={moving} agent={agent} agentOf={agentOf} onOpen={onOpen} />
  if (block.kind === 'tool') return <ToolRow row={block} now={now} moving={moving} />
  if (block.kind === 'think') return <Thought text={block.text} />
  return block.kind === 'text' ? <div className="work-said"><Markdown>{block.text}</Markdown></div> : <p className="work-status">{block.text}</p>
}

/** `work` 는 기록 항목들, `live` 는 아직 도는가, `sent` 는 보낸 그대로의 글이다. `crew` 는 스웜의 코디네이터가 맡긴 세션들의 줄이다(crewRows). `onOpen(row)` 은 그 에이전트의 대화를 연다.
 *  `writing` 이면 이 아래에서 답이 쓰이는 중이라 여기에는 움직이는 것이 없다 */
export default function WorkStream({ work, crew = null, live = false, startedAt = null, seconds = null, sent = '', agent = null, agentOf = null, onOpen, writing = false }) {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState(PAGE)
  const now = useSecond(live)
  const rows = useMemo(() => [...workRows(work, { live }), ...(crew || [])], [work, crew, live])
  const blocks = useMemo(() => workBlocks(rows), [rows])
  const moving = live && !writing ? rows.findLast((row) => row.live)?.key : null
  const draw = (block) => <Block key={block.key} block={block} moving={block.key === moving} now={now} agent={agent} agentOf={agentOf} onOpen={onOpen} />
  const rest = blocks.length - page
  const further = rest > 0 && <button type="button" className="work-more" onClick={() => setPage((n) => n + PAGE)} data-testid="work-further">Show {many(Math.min(rest, PAGE))} {live ? 'earlier' : 'more'}</button>
  if (live) {
    const passed = secondsSince(startedAt, now)
    const shown = blocks.filter((block, i) => block.live || i >= blocks.length - SHOWN).slice(-CROWD)
    const earlier = blocks.length - shown.length
    return (
      <div className="work" data-testid="work" data-live="true">
        <div className="work-line"><span className={moving || writing ? undefined : 'shimmer-text'}>{passed >= 1 ? `Working for ${elapsedText(passed)}` : 'Working'}</span></div>
        {earlier > 1 && <FoldLine open={open} onToggle={() => setOpen((o) => !o)} testId="work-earlier">{many(earlier)} earlier steps</FoldLine>}
        {open && further}
        {(open || earlier === 1 ? blocks.slice(-page) : shown).map(draw)}
      </div>
    )
  }
  if (!blocks.length && !sent) return null
  return (
    <div className="work" data-testid="work">
      <FoldLine open={open} onToggle={() => setOpen((o) => !o)} testId="work-toggle">{seconds == null ? 'Steps' : workedText(seconds)}</FoldLine>
      {open && <>{sent && <SentText text={sent} testId="session-sent" className="work-sent" maxH="max-h-80" />}{blocks.slice(0, page).map(draw)}{further}</>}
    </div>
  )
}
