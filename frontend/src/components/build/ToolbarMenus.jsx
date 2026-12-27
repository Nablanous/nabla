// Build 툴바의 작은 팝오버 부품 - 더보기 메뉴(`⋯`)와 단축키 창(D118 R1 - StructureEditor 에서 옮겼다, UI3 에서 `?` 팝오버를 창으로 바꿨다).
//
// 팝오버는 Esc 로 닫는다(useEscape 스택 - 맨 위 한 겹). 옛 판은 Esc 를 받지 않아 팝오버가 열린 채 캔버스 선택 해제만 됐다(V2-F-12). 닫으면 포커스를 연 버튼으로
// 돌려준다. 의미: 더보기는 menu/menuitem(위 · 아래 · Home · End 로 오간다), 단축키는 읽을거리라 공용 Modal(dialog)이다 - 옛 `?` 팝오버는 마우스가
// 떠나면 닫혀서 읽던 중에 사라졌다(B18).
import { useEffect, useRef, useState } from 'react'
import { IconPlus, IconUndo, IconRedo, IconSettings, IconHistory, IconTidy, IconFork, IconSave, IconUpload, IconKeyboard, IconMore } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import Kbd from '../Kbd.jsx'
import Modal, { ModalHeader } from '../Modal.jsx'
import { useEscape } from '../../lib/useEscape.js'
import { shortcutLabel } from '../../lib/shortcuts.js'

// 팝오버 하나의 여닫이 - 열리면 안쪽 첫 대상에 포커스, Esc·닫기면 연 버튼으로 되돌린다.
// firstSelector - null 이면 열 때 포커스를 옮기지 않는다(부른 쪽이 직접 정한다: 팀 고르기는 고른 항목으로).
// returnTo - 트리거가 화면에 없는 때(좁은 툴바가 Add 를 `⋯` 로 접은 때)의 포커스 되돌림 자리. 트리거가 있으면 트리거가 먼저다.
export function usePopover(firstSelector = 'button, input, [tabindex]:not([tabindex="-1"])', { returnTo = null } = {}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef(null)
  const panelRef = useRef(null)
  const close = (refocus = true) => { setOpen(false); if (refocus) (triggerRef.current || returnTo?.current)?.focus() }
  useEscape(() => close(), { enabled: open })
  useEffect(() => { if (open && firstSelector) panelRef.current?.querySelector(firstSelector)?.focus() }, [open])  // eslint-disable-line react-hooks/exhaustive-deps
  return { open, setOpen, close, triggerRef, panelRef }
}

// 메뉴 항목 하나(공용 `.menu-item`, D662 3) - 꺼진 항목은 disabled 가 아니라 aria-disabled 다(포커스는 받고 누르면 아무 일도 없다: 화살표로 오가다 멈추지 않고,
// 까닭을 툴팁이 말한다). 꺼진 모양(64%)은 부품이 aria-disabled 로 그린다.
function Item({ icon: Icon = null, hint = '', disabled = false, onSelect, children, ...rest }) {
  return (
    <button type="button" role="menuitem" aria-disabled={disabled || undefined} onClick={() => { if (!disabled) onSelect() }}
      className="menu-item" {...rest}>
      {Icon ? <Icon size={16} className="text-dim" /> : <span className="w-4 shrink-0" />}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {hint && <span className="ml-3 shrink-0 text-xs text-dim">{hint}</span>}
    </button>
  )
}

const Separator = () => <div role="separator" className="menu-sep" />

// 더보기 메뉴 - 자주 안 쓰는 툴바 동작을 `⋯` 하나로 묶는다(PRD §8.5). 좁은 툴바(compact)에서는 Add 와 되돌리기 묶음도 여기로 접힌다.
//   · 항목을 고르면 메뉴를 닫고 포커스를 `⋯` 로 돌린 **뒤에** 동작을 부른다 - 그 안에서 창이 열리면 Modal 이 연 자리(`⋯`)를 기억해 닫을 때 거기로 돌려준다.
//   · buttonRef - 부모가 `⋯` 단추를 알아야 할 때(접힌 Add 메뉴가 닫히며 포커스를 돌려줄 자리)의 ref.
//   · exportWhyNot - 비어 있지 않으면 Export 는 꺼지고 이 글이 툴팁이다(한 번도 저장하지 않은 팀은 내보낼 저장본이 없다).
export function OverflowMenu({ compact = false, canUndo = false, canRedo = false, withRun = false, exportWhyNot = '', buttonRef = null,
                               onAddNode, onUndo, onRedo, onTeamSettings, onRunHistory, onTidy, onDuplicate, onSaveAs, onExport, onShortcuts }) {
  const { open, setOpen, close, triggerRef, panelRef } = usePopover('[role="menuitem"]')
  const choose = (fn) => () => { close(); fn() }
  const onKeyDown = (e) => {
    const items = [...(panelRef.current?.querySelectorAll('[role="menuitem"]') || [])]
    const i = items.indexOf(document.activeElement)
    const to = { ArrowDown: (i + 1) % items.length, ArrowUp: (i - 1 + items.length) % items.length, Home: 0, End: items.length - 1 }[e.key]
    if (to != null && items.length) { e.preventDefault(); items[to].focus() }
    else if (e.key === 'Tab') close(false)
  }
  const setTrigger = (el) => { triggerRef.current = el; if (buttonRef) buttonRef.current = el }
  return (
    <div className="relative">
      <IconButton ref={setTrigger} label="More actions" icon={IconMore} size="md" onClick={() => setOpen(!open)}
        data-testid="studio-more" aria-haspopup="menu" aria-expanded={open} />
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => setOpen(false)} />
          <div ref={panelRef} role="menu" aria-label="More actions" onKeyDown={onKeyDown}
            className="menu absolute right-0 top-full mt-1 z-dropdown w-64">
            {compact && (<>
              <Item icon={IconPlus} onSelect={choose(onAddNode)} data-testid="more-add-node">Add node…</Item>
              <Item icon={IconUndo} hint={shortcutLabel('mod+z')} disabled={!canUndo} onSelect={choose(onUndo)}>Undo</Item>
              <Item icon={IconRedo} hint={shortcutLabel('mod+shift+z')} disabled={!canRedo} onSelect={choose(onRedo)}>Redo</Item>
              <Separator />
            </>)}
            <Item icon={IconSettings} onSelect={choose(onTeamSettings)} title="Name, description, final output, parallel groups and policy">Team settings…</Item>
            {withRun && <Item icon={IconHistory} onSelect={choose(onRunHistory)} aria-controls="build-run-history"
              title="Browse this team's previous runs, outputs, and node details">Run history</Item>}
            {onTidy && <Item icon={IconTidy} onSelect={choose(onTidy)} title="Rearrange the nodes into clean columns">Tidy up</Item>}
            <Item icon={IconFork} onSelect={choose(onDuplicate)} title="Make a copy of this team under a new name">Duplicate</Item>
            <Item icon={IconSave} onSelect={choose(onSaveAs)} title="Save a copy under a name you choose; the original stays as it is">Save as…</Item>
            <Item icon={IconUpload} disabled={!!exportWhyNot} onSelect={choose(onExport)} data-testid="more-export"
              title={exportWhyNot || 'Download the saved version of this team as a file'}>Export team…</Item>
            <Separator />
            <Item icon={IconKeyboard} hint="?" onSelect={choose(onShortcuts)}>Keyboard shortcuts</Item>
          </div>
        </>
      )}
    </div>
  )
}

// 단축키 창 - 키 줄과 마우스 줄. 키는 이 판의 표기(shortcutLabel)로 쓴다. 닫으면 Modal 이 연 자리(`⋯`)로 포커스를 돌려준다.
const KEY_ROWS = [
  ['Undo', 'mod+z'], ['Redo', 'mod+shift+z'], ['Copy', 'mod+c'], ['Paste', 'mod+v'], ['Duplicate', 'mod+d'],
  ['Select all', 'mod+a'], ['Save', 'mod+s'], ['Delete the selection', 'delete'], ['Clear the selection', 'esc'],
]

// 키 칸은 공용 `Kbd`(`.kbd` - 둥근 네모 · UI 글꼴)다. 손으로 그린 고정폭 키 칸은 걷었다(D710 - 키는 코드가 아니다)
const Keys = ({ children }) => <Kbd>{children}</Kbd>

export function ShortcutsDialog({ onClose }) {
  return (
    <Modal onClose={onClose} label="Keyboard shortcuts" size="sm" padded testId="shortcuts-dialog">
      <ModalHeader title="Keyboard shortcuts" onClose={onClose} />
      <dl className="grid grid-cols-[1fr_auto] items-center gap-x-6 gap-y-1.5 text-sm" data-testid="shortcuts-keys">
        {KEY_ROWS.map(([name, combo]) => (
          <div key={name} className="contents">
            <dt className="text-ink">{name}</dt>
            <dd className="justify-self-end"><Keys>{shortcutLabel(combo)}</Keys></dd>
          </div>
        ))}
      </dl>
      <div className="mt-3 border-t border-line pt-3">
        <div className="group-label mb-1.5">Canvas</div>
        <dl className="grid grid-cols-[1fr_auto] items-center gap-x-6 gap-y-1.5 text-sm" data-testid="shortcuts-mouse">
          <dt className="text-ink">Move the canvas</dt>
          <dd className="justify-self-end"><Keys>{shortcutLabel('space')}</Keys> <span className="text-dim">+ drag</span></dd>
          <dt className="text-ink">Zoom</dt>
          <dd className="justify-self-end text-dim">Scroll</dd>
          <dt className="text-ink">Select several nodes</dt>
          <dd className="justify-self-end text-dim">Drag on empty space</dd>
          <dt className="text-ink">Add or remove one node</dt>
          <dd className="justify-self-end"><Keys>Shift</Keys> <span className="text-dim">+ click</span></dd>
          <dt className="text-ink">Node actions</dt>
          <dd className="justify-self-end text-dim">Right-click</dd>
        </dl>
      </div>
    </Modal>
  )
}
