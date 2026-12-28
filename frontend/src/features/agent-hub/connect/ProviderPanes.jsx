// Providers 의 두 칸(D760 → D769) - Studio 의 도서관과 같은 틀이다: 왼쪽은 이 PC 에 이어진 공급자의 목록, 오른쪽은 고른 하나의 상세(DetailFrame)나 더하기 칸 · Advanced 다.
// 무엇이 어디에 서는지는 ConnectSettings 가 `entries` 로 정하고 여기는 그리기와 초점만 맡는다.
//   · 왼쪽 줄은 로고와 이름이다. 낱말은 사람이 알아야 할 때(로그아웃 · 꺼짐 …)만 줄 끝에 서고, 별일 없다는 낱말은 툴팁과 읽기 이름에 있다. 오른쪽 누름은 켜고 끄기와 상세의 ⋯ 와 같은 메뉴다.
//   · 켜기 스위치와 다음 할 일은 상세의 머리에 있다. 아직 잇지 않은 것은 목록에 세우지 않고 `Add provider` 의 타일로 모은다.
//   · 열린 칸(도는 로그인 · 설치, 쓰던 키)이 있는 상세는 다른 것을 보는 동안에도 숨긴 채 남긴다(`keep`) - 다시 서면 로그인이 처음부터 시작한다. 한 번 연 Advanced 도 그렇다(쓰던 폼).
import { useEffect, useRef, useState } from 'react'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import DetailFrame from '../../../components/DetailFrame.jsx'
import IconButton from '../../../components/IconButton.jsx'
import LogoTiles from '../../../components/LogoTiles.jsx'
import { moveListFocus } from '../../../components/layout/ListRow.jsx'
import MoreButton from '../../../components/layout/MoreButton.jsx'
import NavRow from '../../../components/layout/NavRow.jsx'
import SplitView, { useWideSplit } from '../../../components/layout/SplitView.jsx'
import { IconArrowLeft, IconChevronRight, IconPlus, IconSettings } from '../../../components/icons.jsx'
import { Shown } from '../../../lib/paneShown.js'
import { useContextMenu } from '../../../lib/useContextMenu.js'
import { ProviderFacts, ProviderSwitch } from './ConnectParts.jsx'

export const ADD = 'add'
export const ADVANCED = 'advanced'
/** 상세 머리의 로고 한 변(px) */
export const PROVIDER_FACE = 72
const GROUP = { subs: 'Coding agents', more: 'More coding agents', keys: 'API keys', bots: 'Personal agents', others: 'Other providers', local: 'On this computer' }
const TILE_GROUPS = ['subs', 'more', 'bots', 'keys', 'local']

function PickRow({ entry, current, onPick }) {
  const { brief } = entry
  const { flip, menu: more } = entry.quick || entry
  const items = [
    flip && { id: 'flip', label: flip.on ? 'Turn off' : 'Turn on', disabled: flip.busy, onSelect: () => flip.set(!flip.on) },
    ...(flip && more?.length ? [{ type: 'sep' }] : []),
    ...(more || []),
  ].filter(Boolean)
  const menu = useContextMenu(items)
  return (
    <div className="list-row provider-pick" data-testid={`connect-pick-${entry.id}`} data-agent-id={entry.agentId || undefined} data-off={entry.off || undefined}
      aria-current={current ? 'true' : undefined} {...(items.length ? menu.rowProps(items) : {})}>
      <button type="button" onClick={() => onPick(entry.id)} aria-current={current ? 'true' : undefined} title={[entry.name, brief.word].filter(Boolean).join(' - ')} data-list-row-trigger
        className="flex min-w-0 flex-1 items-center gap-2.5 self-stretch rounded-[inherit] text-left">
        {entry.logo(24)}
        <span className="list-row-title min-w-0 flex-1">{entry.name}</span>
        {brief.word && (
          <span className={brief.calm ? 'list-row-meta sr-only' : `list-row-meta provider-word${brief.tone === 'warn' ? ' text-ink' : ''}`}>{brief.word}</span>
        )}
      </button>
      {menu.element}
    </div>
  )
}

/** 타일의 묶음 하나 - 어디서 도는지(`where`)는 타일마다 다르면 이름 아래에, 모두 같으면 제목 아래에 한 번 선다. 수가 많은 묶음(`more`)은 작은 타일이다.
 *  `inRows` - 줄로 된 목록(첫 설정)의 끝에 이어 설 때 제목과 로고를 그 줄에 맞춘다 */
export function TileGroup({ id, entries, onPick, inRows = false }) {
  const small = id === 'more'
  const same = entries.every((entry) => entry.where === entries[0].where) ? entries[0].where : ''
  return (
    <section className={`flex flex-col gap-1 ${inRows ? '-mx-2.5 items-start pt-5' : 'w-full items-center'}`} aria-label={GROUP[id]}>
      <h3 className={`text-xs font-medium text-mut ${inRows ? 'px-2.5' : ''}`}>{GROUP[id]}</h3>
      {same && <p className={`text-xs text-dim ${inRows ? 'px-2.5' : ''}`}>{same}</p>}
      <LogoTiles small={small} start={inRows} onPick={onPick} testId="connect-tile"
        items={entries.map((entry) => ({ id: entry.id, name: entry.name, logo: entry.logo(small ? 24 : 40), note: same ? '' : entry.where, title: entry.blurb }))} />
    </section>
  )
}

function AddPane({ entries, onPick, back }) {
  const groups = TILE_GROUPS.map((id) => [id, entries.filter((entry) => !entry.listed && entry.group === id)]).filter(([, list]) => list.length)
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="connect-add-pane">
      {back.onBack && <div className="pane-header detail-bar"><IconButton label={back.backLabel} icon={IconArrowLeft} size="md" onClick={back.onBack} data-testid={back.backTestId} /></div>}
      <div className="starters min-h-0 flex-1">
        <h2 className="text-lg font-medium text-ink outline-none" tabIndex={-1}>Add provider</h2>
        {groups.map(([id, list]) => <TileGroup key={id} id={id} entries={list} onPick={onPick} />)}
      </div>
    </div>
  )
}

function Detail({ entry, back }) {
  if (entry.pane) return entry.pane(back)
  const { state, links } = entry
  const board = (entry.board || []).filter(Boolean)
  return (
    <DetailFrame testId={entry.testId} data-agent-id={entry.agentId || undefined} titleAs="h2" title={entry.name} outerTitle={entry.name} face={entry.logo(PROVIDER_FACE)} blurb={entry.about} {...back}
      status={state?.lines.length > 0 && <ProviderFacts tone={state.tone} lines={state.lines} testId={`${entry.testId}-meta`} />}
      actions={<>{entry.action}{entry.flip && <ProviderSwitch flip={entry.flip} />}<MoreButton items={entry.menu} label={`More actions for ${entry.name}`} /></>}>
      {entry.body}
      {board.length > 0 && <div className="settings-group">{board}</div>}
      {links?.length > 0 && (
        <div className="settings-group">
          {links.map((link) => (
            <button key={link.id} type="button" className="settings-row settings-summary" onClick={link.onSelect} aria-label={`Open ${link.label.toLowerCase()} for ${entry.name}`} data-testid={link.testId}>
              <span className="settings-row-title">{link.label}</span><IconChevronRight size={14} className="settings-chevron" />
            </button>
          ))}
        </div>
      )}
    </DetailFrame>
  )
}

/**
 * `entries` - 왼쪽에 서는 차례의 목록이다. 하나는 `{ id, group, listed, name, blurb, where, logo(size), brief: { word, tone, calm }, off, flip, menu, quick, testId, agentId, about, state: { tone, lines }, action, body, board, links, pane(back) }` 이고
 *   listed 가 참이면 왼쪽 줄, 거짓이면 더하기 칸의 타일이다. pane 을 주면 상세 전체가 그것이다(로컬 모델). quick - 상세의 머리에는 없고 왼쪽 줄의 오른쪽 누름에만 서는 `{ flip, menu }`(하나뿐인 계정의 것이다).
 * `advanced` - Advanced 의 내용 · `ready` - 목록에 설 것을 모두 읽었다(아니면 맨 위에 `Checking` 이 선다) · `current` - 고른 id(`ADD` · `ADVANCED`, null 은 아직 없다) ·
 * `keep` - 숨긴 채 남길 상세의 id 들 · `view` - 좁은 창에서 보일 칸('list' | 'detail') · `onPick(id)` · `onBack()` · `adds` - 맨 위의 Add provider(본인의 다른 컴퓨터의 목록에는 없다)
 */
export default function ProviderPanes({ entries, advanced = null, ready, current, keep = [], view, onPick, onBack, adds = true }) {
  const wide = useWideSplit()
  const list = useRef(null)
  const canvas = useRef(null)
  const moved = useRef(false)
  const [opened, setOpened] = useState(false)          // Advanced 를 연 적이 있다
  const mine = entries.filter((entry) => entry.listed)
  const picked = entries.find((entry) => entry.id === current) || null
  const tile = Boolean(picked && !picked.listed)
  const pick = (id) => { moved.current = true; if (id === ADVANCED) setOpened(true); onPick(id) }
  // 타일에서 온 상세는 더하기 칸으로, 좁은 창의 나머지는 목록으로 돌아간다
  const toList = !wide && mine.length > 0 ? { onBack: () => { moved.current = true; onBack() }, backLabel: 'Your providers', backTestId: 'connect-list-back' } : {}
  const back = tile ? { onBack: () => pick(ADD), backLabel: 'Add provider', backTestId: 'connect-add-back' } : toList

  // 누른 것이 걷혔으면(타일 · 뒤로 단추, 좁은 창에서 숨은 목록) 초점을 새로 선 칸의 제목이나 고른 줄로 옮긴다. 남아 있는 초점(넓은 창의 줄, 방금 열린 키 칸)은 두고 간다
  useEffect(() => {
    if (!moved.current) return
    moved.current = false
    const held = document.activeElement
    if (held && held !== document.body && held.getClientRects().length) return
    const target = !wide && view === 'list' ? list.current?.querySelector('[aria-current][data-list-row-trigger]')
      : canvas.current?.querySelector(':scope > :not([hidden]) h2[tabindex="-1"]')
    target?.focus()
  }, [current, view])  // eslint-disable-line react-hooks/exhaustive-deps

  const nav = (
    <>
      <nav ref={list} className="split-nav-body pt-2" aria-label="Your providers" data-testid="connect-list" onKeyDown={moveListFocus}>
        {ready ? adds && (
          <button type="button" className="list-row provider-pick" onClick={() => pick(ADD)} aria-current={current === ADD || tile ? 'true' : undefined} data-list-row-trigger data-testid="connect-add">
            <span className="provider-add-face"><IconPlus size={16} /></span>
            <span className="list-row-title">Add provider</span>
          </button>
        ) : <div className="list-row provider-pick pointer-events-none" data-testid="connect-checking"><ActivityIndicator label="Checking" className="text-sm text-dim" /></div>}
        {mine.flatMap((entry, at) => [
          entry.group !== mine[at - 1]?.group && <h3 key={`group:${entry.group}`} className="group-label">{GROUP[entry.group]}</h3>,
          <PickRow key={entry.id} entry={entry} current={entry.id === current} onPick={pick} />,
        ])}
      </nav>
      {advanced && (
        <div className="split-nav-foot"><NavRow icon={IconSettings} label="Advanced" current={current === ADVANCED} onClick={() => pick(ADVANCED)} testId="agent-hub-advanced" /></div>
      )}
    </>
  )
  return (
    <SplitView underHead nav={nav} pane={view} testId="connect-panes">
      <div ref={canvas} className="min-h-0 flex-1" data-testid="connect-detail">
        {current === ADD && <AddPane entries={entries} onPick={pick} back={toList} />}
        {entries.filter((entry) => entry.id === current || keep.includes(entry.id)).map((entry) => (
          <div key={entry.id} className="provider-body" hidden={entry.id !== current}>
            <Shown when={entry.id === current}><Detail entry={entry} back={back} /></Shown>
          </div>
        ))}
        {advanced && (opened || current === ADVANCED) && (
          <div className="provider-body" hidden={current !== ADVANCED}>
            <Shown when={current === ADVANCED}><DetailFrame testId="connect-advanced" titleAs="h2" title="Advanced" outerTitle="Advanced" {...toList}>{advanced}</DetailFrame></Shown>
          </div>
        )}
      </div>
    </SplitView>
  )
}
