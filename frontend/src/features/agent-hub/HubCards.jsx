// Agent Hub 홈의 카드(D708 → D710 → D769) - 특화 에이전트 · Del · 개인 에이전트 · 팀이 같은 카드 하나를 쓴다. 테두리도 면도 없는 칸에 위에서 아래로 48px 얼굴,
// 두 줄까지의 이름, 흐린 한 줄(`subtitle`)이 선다. 하네스는 얼굴의 오른쪽 아래 작은 로고가 말하고(AgentAvatar) 한 줄은 모델이다. 장착한 도구는 상세가 보인다. 기본 공급자는 여기 없다 -
// Providers 가 보인다.
// 얼굴에는 점도 표지도 얹지 않는다 - 말할 상태(도는 중 · 승인 필요 · 로그아웃 · 검토)가 있으면 그 낱말(`state`)이 한 줄의 자리에 선다. 카드의 오른쪽 위에는 `⋯` 가 호버 · 포커스에만 선다(오른쪽 누름 · Shift+F10 도 같은 메뉴다).
// 칸 전체가 여는 단추 하나이고(단추 안에 단추를 두지 않는다) 얼굴 · 글 · `⋯` 는 그 위에 선다 - 상태 낱말과 `⋯` 는 보조기기가 읽고 키보드가 닿는다.
// 모양 · 재료는 index.css 의 `D769 hub cards` 가 쥔다. 카드는 바깥 표면이다 - 이름 · 툴팁(`titleAttr`)은 부르는 쪽이 바깥 이름(`agentOuterName`)으로 지어 넘긴다.
// 에이전트와 팀은 두 줄까지만 보이고 셋째 줄부터는 화살표 뒤에 있다(`HubGrid`) - 많이 만들어도 아래의 Personal Agents 가 첫 화면에 남는다.
import { useLayoutEffect, useRef } from 'react'
import IconButton from '../../components/IconButton.jsx'
import Skeleton from '../../components/Skeleton.jsx'
import StateWord from '../../components/StateWord.jsx'
import { readinessDot } from '../../lib/agentCard.js'
import { IconChevronDown, IconMore } from '../../components/icons.jsx'
import { useContextMenu } from '../../lib/useContextMenu.js'

export const HUB_CARD_GRID = 'hub-grid'

/** 접힌 묶음이 보이는 줄 수 */
const ROWS = 2

/** 얼굴의 한 변(px) - 에이전트 · 팀 · 개인 에이전트가 같다 */
export const HUB_FACE = 48

// 카드의 상태 `{ label, el }` - 준비됐으면 없다(null). 도는 중 · 사람을 기다림이 먼저이고, 그다음이 막힌 까닭이다. `label` 은 카드의 툴팁에도 선다.
// 아직 모르는 것(`Checking…` · `Not checked yet`)은 툴팁에만 있다 - 카드의 한 줄은 그대로 모델이다
export function cardState(id, status, act, readiness = undefined, account = null) {
  if (act === 'busy') return { label: 'Working', el: <StateWord tone="live">Working</StateWord> }
  if (act === 'waiting') return { label: 'Needs approval', el: <StateWord tone="waiting">Needs approval</StateWord> }
  const { state, label } = readinessDot(readiness !== undefined ? { readiness } : status, account)
  if (state === 'ready') return null
  return { label, el: state === 'unknown' ? null : <StateWord tone={state === 'failing' ? 'err' : 'warn'} data-testid={`agent-state-${id}`} data-state={state}>{label}</StateWord> }
}

/** `state` - 한 줄을 대신하는 상태(StateWord 나 단추) · `label` - 이름만으로 갈리지 않는 카드의 접근 이름(없으면 이름이다) · `quiet` - 아직 이어지지 않은 것이라 흐리게 선다 */
export function HubCard({ face, title, subtitle = '', state = null, label = title, titleAttr, highlight = false, quiet = false, onClick, menuItems = null,
  menuLabel = 'More actions', testId, buttonTestId, className = '', ...rest }) {
  const items = Array.isArray(menuItems) && menuItems.length ? menuItems : null
  const menu = useContextMenu(items)
  return (
    <div data-testid={testId} data-quiet={quiet || undefined} {...rest} {...(items ? menu.rowProps(items) : {})}
      className={`hub-card${highlight ? ' outline-2 outline-blue outline-offset-2' : ''}${className ? ` ${className}` : ''}`}>
      {/* 여는 단추가 칸의 첫 자식이다 - 스펙이 `.agent-card button` 의 첫째로 찾고, 얼굴의 들림 · 누름이 `.hub-card:has(> .hub-card-open …)` 로 이 단추를 본다 */}
      <button type="button" onClick={onClick} aria-label={label} title={titleAttr || title} data-testid={buttonTestId} data-list-row-trigger className="hub-card-open" />
      <span className="hub-card-stage">
        <span className="hub-card-face" aria-hidden="true">{face}</span>
      </span>
      {/* 이름의 쓰기 방향은 이름이 정한다(`dir="auto"`) - 오른쪽에서 쓰는 이름의 말줄임이 제 끝에 선다. 두 줄로 꺾일 때 ` · ` 의 점이 첫 줄 끝에 매달리지 않게
          점 뒤 칸을 끊지 않는 칸으로 그려 점이 다음 줄을 연다(보이는 글만 - 접근 이름 · 툴팁은 그대로다) */}
      <span className="hub-card-label" aria-hidden="true" dir="auto">{typeof title === 'string' ? title.replace(/ · /g, ' ·\u00a0') : title}</span>
      {/* 한 줄은 누름을 칸에 넘긴다 - 누르는 것(`Review`)만 제가 받는다(`pointer-events-auto`) */}
      {state ? <span className="hub-card-sub" data-testid="hub-card-state">{state}</span>
        : subtitle && <span className="hub-card-sub" aria-hidden="true" data-testid="hub-card-subtitle"><span className="truncate">{subtitle}</span></span>}
      {items && (
        <span className="hub-card-more">
          {/* 메뉴는 단추의 왼쪽 끝에 맞춘다 - 오른쪽 끝을 맞추면 왼쪽 이웃 · 레일 위로 뻗는다 */}
          <IconButton label={menuLabel} icon={IconMore} {...menu.buttonProps(items, 'card', { align: 'start' })} />
        </span>
      )}
      {menu.element}
    </div>
  )
}

/**
 * 접히는 카드 격자(에이전트 · 팀) - 두 줄이 넘으면 나머지는 아래 화살표가 편다. `whole` 이면 접지 않는다(찾는 중 - 찾은 것은 모두 보인다).
 * `open` - 사람이 편 것(true) · 접은 것(false) · 누르지 않은 것(undefined). 누르지 않은 묶음은 `keep`(카드의 `data-hub-item` - 방금 닫은 보기)이 접힌 줄에 있을 때만 펴 둔다.
 * 한 줄의 카드 수는 폭이 정하므로 격자에서 잰다. 부르는 쪽이 `columns` 를 쥐어, 홈을 떠났다 돌아와도 첫 그림부터 같은 자리에서 접힌다
 */
export function HubGrid({ cards, what, columns, onColumns, open, onOpen, keep = null, whole = false, testId }) {
  const grid = useRef(null)
  const folding = useRef(false)
  useLayoutEffect(() => {
    const el = grid.current
    // 가려진 탭에서는 칸을 셀 수 없다(폭 0) - 보이게 되면 다시 불린다
    const measure = () => { if (el.clientWidth) onColumns(getComputedStyle(el).gridTemplateColumns.split(' ').length) }
    measure()
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [onColumns])
  const limit = columns * ROWS
  const folds = !whole && limit > 0 && cards.length > limit
  const shown = open ?? cards.slice(limit).some((card) => keep && card.props['data-hub-item'] === keep)
  // 긴 묶음의 끝에서 접으면 위의 줄이 빠진다 - 접힌 묶음이 화면 밖에 남지 않게 그 머리를 보인다
  useLayoutEffect(() => {
    if (!folding.current) return
    folding.current = false
    grid.current.closest('section')?.scrollIntoView({ block: 'nearest' })
  })
  const left = cards.length - limit
  return (
    <div className="flex flex-col">
      <div ref={grid} className={HUB_CARD_GRID} data-testid={testId}>{folds && !shown ? cards.slice(0, limit) : cards}</div>
      {folds && (
        <button type="button" className="btn-secondary btn-solo mt-1 self-center" aria-expanded={shown} aria-label={shown ? 'Show less' : `${left} more ${what}`} data-testid={`${testId}-more`}
          onClick={() => { folding.current = shown; onOpen(!shown) }}>
          <IconChevronDown size={16} className={shown ? 'rotate-180' : ''} />
          <span>{shown ? 'Show less' : `${left} more`}</span>
        </button>
      )}
    </div>
  )
}

/** 카드 격자가 읽는 동안의 뼈대 - 카드와 같은 칸(얼굴 자리 · 이름 자리) */
export function HubCardSkeletons({ count = 6, label = 'Loading agents', testId = 'agents-loading' }) {
  return (
    <div role="status" className={HUB_CARD_GRID} data-testid={testId}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="hub-card">
          <Skeleton className="hub-card-skeleton" />
          <Skeleton className="hub-card-skeleton-label" />
        </div>
      ))}
    </div>
  )
}
