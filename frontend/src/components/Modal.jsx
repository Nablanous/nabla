// 모달 껍데기(D118) — 배경 · 대화상자 · Esc · 포커스를 한 자리에서.
//
// 옛 화면에는 모달이 열 벌 가까이 있었고 껍데기를 각자 그렸다: Esc 를 useEscape 스택으로 받는 것과 window 리스너로
// 받는 것이 섞여(후자는 같은 Esc 가 Chat 의 "Esc = 실행 중지" 까지 흘렀다), role="dialog" 는 셋뿐이었고, 포커스를
// 가두지도 되돌리지도 않았다(D118 감사 F-9). 여기서는
//   · Esc — useEscape 스택(맨 위 한 겹만 닫는다). `escapeWhen` 이 거짓을 주면 이번 Esc 는 지나간다(터미널 안 입력).
//     `onEscape` 를 주면 Esc 는 그것을 부른다(창 안의 한 줄 입력만 접는 경우 — FolderPicker 의 새 폴더 행).
//   · 포커스 — 열릴 때 안에 포커스가 없으면 대화상자로, 닫히면 연 자리(열던 순간의 activeElement)로 되돌린다.
//   · Tab — 대화상자 안에서 돈다.
//   · 배경 클릭 — `closeOnBackdrop` 이 참일 때만 닫는다.
// testid 는 스펙이 찾는 자리에 둔다: 배경(`testId`) 또는 대화상자(`boxTestId`). `boxId` 는 대화상자의 id 다(연 단추의 aria-controls 가 가리킨다).
//   · portal — 참이면 document.body 에 붙인다. 다른 창 **안의** 부품이 여는 창(게이트 전문 보기)이 쓴다: 제자리에
//     그리면 안쪽 창의 DOM 이 바깥 대화상자 안에 들어가 바깥 Tab 가두기가 안쪽 버튼까지 센다. 기본은 제자리다 —
//     스펙이 컨테이너 안에서 대화상자를 찾는 자리가 있어 기존 창의 DOM 위치는 바꾸지 않는다.
// 겉(ui-overhaul §6.7) — 껍데기의 동작은 위 그대로이고 겉만 고르게 한다. 둘 다 호출부가 줄 때만 적용된다(안 주면 지금 모양 그대로):
//   · size — 'sm' | 'md' | 'lg' 는 폭 420 · 560 · 720px(`max-w-full` 포함).
//   · padded — 대화상자 안쪽 여백 20px.
// 겉(D197) — 배경막은 불투명 어두운 막(`bg-scrim/60`, 흐림 없음)이고, 대화상자는 12px 모서리(`rounded-2xl`)다.
// 같이 쓰는 작은 부품 둘(이름 있는 내보내기, 쓰는 창만 가져간다):
//   · ModalHeader — 제목 한 줄(15px 600, 다섯 낱말 이하로 짧게)과 onClose 가 있을 때의 닫기 아이콘 단추(이름은 `closeLabel`, 기본 Close). 창 안에서 한 겹 들어간 화면은
//     `onBack` 이 제목 앞에 돌아가는 단추를 세운다(이름은 `backLabel`). 안쪽이 따로 굴러가는 창은 `flush`(자기 여백 + 아래 선),
//     제목과 닫기 사이의 덧글 · 단추는 children 이다.
//   · ModalActions — 아래 단추 줄. 오른쪽 정렬, 순서는 보조 → 주. **창의 주 동작은 `btn-lg`(32px)** 이고 옆의 보조 단추는 index.css 의 규칙이 같은 높이로 맞춘다(바닥 띠 없이 평평하다).
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useEscape } from '../lib/useEscape.js'
import { useInsidePopover } from '../lib/popoverScope.js'
import { IconArrowLeft, IconX } from './icons.jsx'
import IconButton from './IconButton.jsx'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
// tabindex=-1 인 칸(고르지 않은 세그먼트 칸 · 모델 목록 토글)은 Tab 이 닿는 자리가 아니다 - 처음 · 마지막으로 세면 맨 끝 칸이 그런 칸일 때 돌아 나오기가 깨진다. 지금 포커스가 있는 칸은 예외다.
// `inert` 조상 안의 칸도 뺀다(D640) - 브라우저가 그 칸에 포커스를 주지 않으므로 마지막 칸으로 세면 Shift+Tab 이 갈 곳을 잃고 Tab 이 창 밖으로 샌다
// (로그인 카드의 접힌 터미널은 화면 밖에 제 크기로 깔린 채 inert 다 - offsetParent 로는 걸러지지 않는다)
const focusablesIn = (el) => (el ? [...el.querySelectorAll(FOCUSABLE)].filter((x) => !x.closest('[inert]')
  && ((x.tabIndex >= 0 && x.offsetParent !== null) || x === document.activeElement)) : [])
// 폭 셋 — Tailwind 가 소스에서 클래스 이름을 찾으므로 완성된 문자열로 적는다
const SIZES = { sm: 'w-[420px] max-w-full', md: 'w-[560px] max-w-full', lg: 'w-[720px] max-w-full' }

export default function Modal({
  onClose, label, children, className = '', z = 'z-modal', align = 'center', closeOnBackdrop = true,
  escapeWhen = null, onEscape = null, testId, boxTestId, boxId, backdropClassName = 'bg-scrim/60', portal = false,
  inertBackground = false, size = null, padded = false,
}) {
  const boxRef = useRef(null)
  const outerRef = useRef(null)
  // 레일 팝오버의 몸통이 연 창이면 그 팝오버의 안쪽이다(배경 포함) - 창 안을 누르거나 포커스가 가도 팝오버가 닫히지 않는다. 팝오버 밖에서는 아무 일도 없다
  useInsidePopover(outerRef)
  // 연 자리 — 첫 렌더에서 잡는다(자식 effect 가 먼저 안쪽으로 포커스를 옮기기 전)
  const [opener] = useState(() => (typeof document !== 'undefined' ? document.activeElement : null))
  const mountedRef = useRef(false)
  useEscape(onEscape || onClose, { when: escapeWhen })
  useEffect(() => {
    mountedRef.current = true
    const box = boxRef.current
    if (box && !box.contains(document.activeElement)) box.focus({ preventScroll: true })
    return () => {
      mountedRef.current = false
      // 되돌리기는 한 틱 뒤에, 포커스가 갈 곳을 잃었을 때만 한다.
      //  · 바로 되돌리면 Enter 로 닫힌 상자의 같은 키 입력(keypress)이 되돌아간 버튼을 눌러 창이 다시 열린다
      //    (버튼이 연 이름 상자를 Enter 로 닫을 때 — Playwright 실측).
      //  · 그 사이 다른 창(연달아 묻는 상자)이 포커스를 가져갔으면 뺏지 않는다.
      //  · 창이 아직 떠 있으면(개발 서버의 StrictMode 가 마운트하자마자 이 정리를 흉내 내고 효과를 다시 돌렸다) 되돌리지 않는다 — 그 타이머가 창 안의
      //    단추가 막 비활성이 된 틈에 떨어지면 포커스를 창 밖의 연 자리로 빼앗았다(Add agent 에서 Enter 로 들일 때, D534)
      setTimeout(() => {
        if (mountedRef.current) return
        const at = document.activeElement
        if (at && at !== document.body && at !== document.documentElement) return
        if (opener && typeof opener.focus === 'function' && document.contains(opener)) {
          try { opener.focus({ preventScroll: true }) } catch { /* 이미 사라진 자리 */ }
        }
      }, 0)
    }
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!inertBackground || !portal) return undefined
    // 포털로 열린 다른 창도 배경이다. 나중에 붙는 포털까지 비활성화하고 앞 상태를 복원한다.
    const previous = new Map()
    const disable = () => {
      for (const node of document.body.children) {
        if (node.contains(boxRef.current) || previous.has(node)) continue
        previous.set(node, node.inert)
        node.inert = true
      }
    }
    disable()
    const observer = new MutationObserver(disable)
    observer.observe(document.body, { childList: true })
    return () => {
      observer.disconnect()
      for (const [node, inert] of previous) node.inert = inert
    }
  }, [inertBackground, portal])

  const onKeyDown = (e) => {
    if (e.key !== 'Tab' || e.defaultPrevented) return
    const items = focusablesIn(boxRef.current)
    if (!items.length) { e.preventDefault(); return }
    const first = items[0]
    const last = items[items.length - 1]
    const at = document.activeElement
    if (e.shiftKey && (at === first || at === boxRef.current)) { e.preventDefault(); last.focus() }
    else if (!e.shiftKey && at === last) { e.preventDefault(); first.focus() }
  }

  // 여백 유틸을 겹쳐 쓰지 않는다 - 늦게 들어오는 Chat 엔진의 스타일시트에도 `.p-4` 가 있어 `pt-[10vh]` 를 덮고 창이 뛰었다
  const place = align === 'top' ? 'items-start px-4 pb-4 pt-[10vh]' : 'items-center p-4'
  const node = (
    <div ref={outerRef} className={`fixed inset-0 ${z} flex ${place} justify-center ${backdropClassName}`} data-testid={testId}
      onMouseDown={(e) => { if (closeOnBackdrop && e.target === e.currentTarget) onClose() }}>
      <div ref={boxRef} id={boxId} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1} onKeyDown={onKeyDown}
        data-testid={boxTestId}
        className={`card rounded-2xl shadow-modal outline-none ${size ? SIZES[size] || '' : ''} ${padded ? 'p-5' : ''} ${className}`}>
        {children}
      </div>
    </div>
  )
  return portal && typeof document !== 'undefined' ? createPortal(node, document.body) : node
}

// 창 머리 — 제목은 짧게(다섯 낱말 이하). onClose 를 주면 오른쪽에 닫기 아이콘 단추가 선다. `padded` 창은 그대로, 안쪽이 굴러가는 창은 `flush` 다.
export function ModalHeader({ title, onClose, closeLabel = 'Close', closeDisabled = false, onBack = null, backLabel = 'Back', flush = false, children = null, className = '' }) {
  return (
    <div className={`flex items-center gap-3 ${flush ? 'px-5 py-3' : 'mb-4'} ${className}`}>
      {onBack && <IconButton label={backLabel} icon={IconArrowLeft} size="md" onClick={onBack} className="-ml-1.5 -mr-1.5 shrink-0" data-testid="modal-back" />}
      <h2 className="min-w-0 flex-1 truncate text-base font-medium text-ink" title={typeof title === 'string' ? title : undefined}>{title}</h2>
      {children}
      {onClose && <IconButton label={closeLabel} icon={IconX} size="md" disabled={closeDisabled} onClick={onClose} className="shrink-0" />}
    </div>
  )
}

// 창 아래 단추 줄 — 오른쪽 정렬, 순서는 보조 → 주. 주 동작은 `btn-lg` 로 그린다.
export function ModalActions({ children, className = '' }) {
  return <div className={`flex items-center justify-end gap-2 mt-4 ${className}`}>{children}</div>
}
