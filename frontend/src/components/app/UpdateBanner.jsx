// 레일의 업데이트 항목과 그 팝오버 안의 카드(D489 · app-frame) - 새 판이 있으면 어느 탭에서나 항목이 서고, 누르면 오른쪽 팝오버에 `Update available` 카드와
// `Update and restart` 가 열린다(설치까지 누름이 항목 -> 단추 둘이다). 카드를 누르면 셸이 받고(진행률이 이 카드와 항목의 고리에 선다) 받기가 끝나면 이어서 설치를 시도한다.
// 서버 run 이나 터미널이 돌면 셸이 설치하지 않고 보류하며 카드는 `Review and restart` 로 바뀌어 업데이트 창(멈출 목록과 `Stop and update`)을 연다 -
// 멈추는 일은 목록을 본 사람의 확인 뒤에만 있다. 셸의 브리지가 없으면(브라우저로 연 웹) 상태가 null 이라 아무것도 그리지 않는다.
// 문구와 단추는 `updateBanner`(lib/desktopBridge.js)가 정하고, 항목의 그림(진행 고리 · 색)과 상태 글은 lib/railStatus.js 가 정한다.
// 셸의 전체 상태(`useDesktopUpdate`)를 구독하는 것은 이 부품(과 업데이트 창 · Menu 의 Update 항목)뿐이라 받는 동안 진행률이 바뀌어도 앱 전체가 다시 그리지 않는다.
import { useEffect, useRef, useState } from 'react'
import { IconArrowDownCircle, IconRefresh } from '../icons.jsx'
import ProgressBar from '../ProgressBar.jsx'
import { Button, Notice } from '../ui/index.js'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import { desktopActions, updateBanner, updateNotes, useDesktopUpdate } from '../../lib/desktopBridge.js'
import { ringArc, ringDash, ringLength, updateGlyph, updateStatusText, UPDATE_RING_GAP, UPDATE_RING_R } from '../../lib/railStatus.js'
import { usePopoverItem } from '../../lib/usePopoverItem.js'
import RailItem from './RailItem.jsx'
import RailPopover from './RailPopover.jsx'

const POPOVER_ID = 'update-popover'
const UPDATE_C = ringLength(UPDATE_RING_R)

/** 받는 동안은 `IconArrowDownCircle` 의 원 자체가 진행 고리다 - 바깥 고리를 하나 더 두르면 아이콘 원과 겹원(과녁)이 되고 바로 아래 사용률 고리와 같은 꼴로 읽힌다.
 *  20px 칸 안의 24 viewBox: 트랙 2px(`line2`) 위에 호(`ink`), 화살은 아이콘 그대로 단추의 글자색을 따른다. 0% 는 트랙만, 1% 부터 2px 눈금, 99% 는 2px 틈. */
function UpdateGlyph({ glyph }) {
  if (glyph.mode === 'idle') return <span className={`inline-flex ${glyph.tone === 'err' ? 'text-err' : 'text-ink'}`} data-testid="update-icon" data-tone={glyph.tone}><IconArrowDownCircle size={20} /></span>
  const arc = glyph.mode === 'restarting' ? { kind: 'full', length: UPDATE_C } : ringArc(glyph.progress, UPDATE_C, UPDATE_RING_GAP)
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true" data-testid="update-ring" data-mode={glyph.mode} data-progress={glyph.progress ?? undefined}>
      <circle cx="12" cy="12" r={UPDATE_RING_R} stroke="currentColor" strokeWidth="2.4" className="text-line2" />
      {arc.kind === 'full' ? <circle cx="12" cy="12" r={UPDATE_RING_R} stroke="currentColor" strokeWidth="2.4" className="text-ink" /> : null}
      {arc.kind === 'arc' ? (
        <circle cx="12" cy="12" r={UPDATE_RING_R} stroke="currentColor" strokeWidth="2.4" transform="rotate(-90 12 12)"
          strokeDasharray={ringDash(arc.length, UPDATE_C)} className="text-ink transition-[stroke-dasharray]" />
      ) : null}
      <path d="M12 8v8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="m8 12 4 4 4-4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/** 팝오버 안의 카드. 첫 포커스는 `Update and restart` 단추가 아니라 카드 자신이다 - 키보드로 열자마자 Enter 한 번이 재시작을 걸면 안 된다.
 *  자식의 effect 가 RailPopover 의 effect 보다 먼저 돌아 안에 포커스가 이미 있으므로 RailPopover 는 그것을 그대로 둔다. */
function UpdateCard({ view, notes, busy, onPress, onSecondary, onNotes }) {
  const ref = useRef(null)
  useEffect(() => { if (ref.current) ref.current.focus({ preventScroll: true }) }, [])
  const { action, secondaryAction } = view
  const preview = !view.restarting && view.tone !== 'err' ? notes.slice(0, 3) : []
  return (
    <section ref={ref} tabIndex={-1} aria-labelledby="update-banner-title" data-testid="update-banner" className="w-72 max-w-full p-3 space-y-3 outline-none">
      <Notice surface="plain" tone={view.tone} icon={view.tone !== 'info'} title={<span id="update-banner-title">{view.title}</span>} detail={view.tone !== 'info' && view.detail} />
      {view.resting && <p className="text-xs text-mut leading-relaxed" data-testid="update-banner-resting">{view.detail}</p>}
      {preview.length > 0 && (
        <div className="space-y-1.5 text-xs text-mut" data-testid="update-banner-notes">
          <ul aria-label="What&apos;s new" className="space-y-1 list-disc pl-4">
            {preview.map((item, i) => <li key={i}><span className="line-clamp-2 break-words">{item}</span></li>)}
          </ul>
          <button type="button" onClick={onNotes} className="link-btn">See all changes</button>
        </div>
      )}
      {view.progress !== null && <ProgressBar value={view.progress / 100} label="Download progress" testId="update-banner-progress" />}
      {action && secondaryAction ? (
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" data-testid="update-banner-cancel" onClick={onSecondary} disabled={busy}>
            {secondaryAction.label}
          </Button>
          <Button variant="primary" data-testid="update-banner-action" onClick={onPress} disabled={busy}>
            {action.label}
          </Button>
        </div>
      ) : action ? (
        // 홀로 선 동작(D742 2) - 설치를 거는 주 동작은 앞 아이콘을 들고(실패 뒤의 `Try again` 은 다시 하기), 업데이트 창을 여는 `Review and restart` 는 흐린 보조 동작이다
        <Button variant={action.kind === 'review' ? 'secondary' : 'primary'} solo icon={action.kind === 'review' ? null : view.tone === 'err' ? IconRefresh : IconArrowDownCircle}
          className="w-full" data-testid="update-banner-action" onClick={onPress} disabled={busy}>
          {action.label}
        </Button>
      ) : null}
    </section>
  )
}

/** `popover` / `onPopover` 는 App 의 팝오버 값 하나 · `onReview` 는 보류된 설치의 업데이트 창 열기(Menu 의 Update 와 같은 창). */
export default function UpdateBanner({ popover, onPopover, onReview }) {
  const s = useDesktopUpdate()
  const [busy, setBusy] = useState(false)       // 요청을 보낸 직후 셸의 상태가 도착하기 전의 짧은 틈 - 두 번 눌리지 않게
  const btn = useRef(null)
  const view = updateBanner(s)
  const notes = updateNotes(s)
  const { open, shown, toggle, close } = usePopoverItem('update', popover, onPopover, { has: !!view })
  if (!shown || !view) return null
  const glyph = updateGlyph(view)
  const openReview = () => {
    // 창을 여는 동작 - 팝오버를 닫고 트리거에 먼저 포커스를 준 뒤 연다(창은 연 순간의 activeElement 로 포커스를 돌려준다)
    onPopover(null)
    if (btn.current) btn.current.focus()
    onReview()
  }
  const press = async () => {
    if (view.action.kind === 'review') {
      openReview()
      return
    }
    setBusy(true)
    try {
      if (view.action.kind === 'restart-now') await desktopActions.restartNow()
      else await desktopActions.updateAndRestart()
    } catch {
      // 받기 · 설치의 실패는 셸이 상태(error)로 말한다 - 여기서 다시 말하지 않는다
    } finally {
      setBusy(false)
    }
  }
  const secondary = async () => {
    if (!view.secondaryAction) return
    setBusy(true)
    try {
      if (view.secondaryAction.kind === 'cancel-restart') await desktopActions.cancelRestart()
    } catch {
      // 취소의 결과는 셸의 상태가 말한다
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <RailItem label={view.title} testId="update-banner-trigger" status={updateStatusText(view)}
        expanded={open} controls={POPOVER_ID} buttonRef={btn} onClick={toggle} occludes={occludesWebView}>
        <UpdateGlyph glyph={glyph} />
      </RailItem>
      <RailPopover open={open} anchor={btn} label={view.title} id={POPOVER_ID} onClose={close}>
        <UpdateCard view={view} notes={notes} busy={busy} onPress={press} onSecondary={secondary} onNotes={openReview} />
      </RailPopover>
    </>
  )
}
