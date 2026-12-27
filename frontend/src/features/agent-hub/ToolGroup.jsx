// 에이전트 상세의 도구 묶음 한 벌(D662 4) - Apps(다리로 잇는 앱 · 에이전트 자기 설정의 앱) · MCP & plugins 가 같은 머리 줄과 줄 꼴을 쓴다.
//   · GroupHead - 묶음의 머리 줄: 펼침 단추(chevron, aria-expanded) · 아이콘 · 제목(h3) · 수 · 상태 칩 · 오른쪽 끝의 동작. 제목 글은 제목만이다(수 · 칩은 그 밖에 선다).
//   · ToolGroup - 머리 줄 + 몸. `card` 면 묶음 카드(`.settings-group`)이고, 아니면 바깥 카드 안의 한 칸이다(Apps 의 분류 구역). 접어도 몸은 마운트된 채 숨긴다 -
//     줄이 쥔 진행 중인 로그인 · 쓰기 잠금 · 고친 글이 접기 한 번에 사라지지 않게. 숨긴 몸은 `Shown` 으로
//     숨었다고 알린다 - 안의 가린 글(MCP 줄의 설정 폴더 경로 등)이 드러낸 메일을 접는 그 자리에서 거둔다(D703).
//   · ToolRowsSkeleton - 줄 꼴의 뼈대(28px 원 + 두 막대). 읽는 동안 같은 카드 안에 서서 줄이 와도 화면이 밀리지 않는다. `role=status` 와 무엇을 읽는지의 글을 든다.
// 상태 칩의 낱말 · 수는 부르는 쪽이 짓는다(MCP 는 harnessView 의 집계). 새 색 · 새 카드 · 새 로딩 표시를 만들지 않는다 -
// `.settings-group` · `.chip-*` · Skeleton 의 조합이다(ui-overhaul P8).
import { useId, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import Skeleton from '../../components/Skeleton.jsx'
import { IconChevronRight } from '../../components/icons.jsx'
import { Shown } from '../../lib/paneShown.js'

const CHIP = { ok: 'chip', warn: 'chip chip-warn', err: 'chip chip-err', info: 'chip chip-info', unknown: 'chip' }
const cx = (...parts) => parts.filter(Boolean).join(' ')

/** 묶음의 머리 줄. `open` · `onToggle` 이 있으면 펼침 단추가 앞에 서고(`controls` 는 몸의 id), 없으면 접히지 않는 묶음이다 */
export function GroupHead({ title, titleId = undefined, icon: Icon = null, count = null, chips = [], open = true, onToggle = null, controls = undefined,
  action = null, testId = undefined, countTestId = undefined }) {
  return (
    <div className="flex min-h-11 items-center gap-2 px-4 py-2" data-testid={testId}>
      {onToggle && (
        <IconButton label={title} title={open ? `Collapse ${title}` : `Expand ${title}`} icon={IconChevronRight} onClick={onToggle}
          aria-expanded={open} aria-controls={controls} className="-ml-1.5 shrink-0"
          iconProps={{ className: cx('transition-transform', open && 'rotate-90') }} />
      )}
      {Icon && <Icon size={16} className="shrink-0 text-mut" />}
      <h3 id={titleId} className="min-w-0 truncate text-sm font-medium text-ink">{title}</h3>
      {count !== null && <span className="shrink-0 text-sm text-dim tabular-nums" data-testid={countTestId}>{count}</span>}
      {(chips.length > 0 || action) && (
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {chips.map((c) => <span key={`${c.tone}-${c.text}`} className={CHIP[c.tone] || CHIP.unknown}>{c.text}</span>)}
          {action}
        </div>
      )}
    </div>
  )
}

/** 묶음 하나. `card` 면 묶음 카드, 아니면 바깥 카드 안의 칸. `collapsible` 이 거짓이면 펼침 단추가 없다. 나머지 data-* 는 뿌리에 단다 */
export default function ToolGroup({ title, icon = null, count = null, chips = [], action = null, card = true, collapsible = true, defaultOpen = true,
  testId = undefined, headTestId = undefined, countTestId = undefined, className = '', children, ...rest }) {
  const [open, setOpen] = useState(defaultOpen)
  const id = useId()
  return (
    <section className={cx(card && 'settings-group', className)} data-testid={testId} aria-labelledby={`${id}-title`} {...rest}>
      <GroupHead title={title} titleId={`${id}-title`} icon={icon} count={count} chips={chips} action={action} testId={headTestId} countTestId={countTestId}
        open={open} onToggle={collapsible ? () => setOpen((v) => !v) : null} controls={`${id}-body`} />
      <div id={`${id}-body`} className={open ? undefined : 'hidden'}><Shown when={open}>{children}</Shown></div>
    </section>
  )
}

/** 줄 꼴의 뼈대 - `rows` 줄. `label` 은 무엇을 읽는 중인지(스크린리더 글) */
export function ToolRowsSkeleton({ rows = 3, label, testId = undefined }) {
  const n = Math.max(1, Math.floor(rows) || 1)
  return (
    <div role="status" data-testid={testId} className="divide-y divide-line">
      <span className="sr-only">{label}</span>
      {Array.from({ length: n }, (_, i) => (
        <div key={i} className="flex items-center gap-3 px-4 py-3">
          <Skeleton circle width={28} />
          <div className="min-w-0 flex-1 space-y-1.5">
            <Skeleton className="h-3" width={`${40 - i * 5}%`} />
            <Skeleton className="h-3" width={`${70 - i * 8}%`} />
          </div>
        </div>
      ))}
    </div>
  )
}
