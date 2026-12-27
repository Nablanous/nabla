// 토스트 — 사람이 시키지 않았는데 무언가 일어났을 때 그 사실만 말한다 (D110).
//
// 자리를 새로 만든 이유는 기존 것이 전부 **지역 상태**이기 때문이다 — `StructureEditor` 의
// `flash` 는 그 편집기 안에서만 살고, `AddAgentPanel` 의 `addMsg` 는 그 행 아래에 붙는다.
// 자동 등록은 사용자가 누른 버튼이 없어서 붙을 행도 없다.
//
// ⚠️ 조용히 지나가지 않는다. 앱이 로스터를 스스로 바꿨으면 그것은 알려야 하는 일이다 —
// 다음에 켰을 때 "내가 언제 이걸 추가했지" 가 되면 자동화가 아니라 사고다.
//
// 자리는 오른쪽 아래에서 컨트롤을 가리지 않는 가장 가까운 빈자리다(D701 · `lib/toastSpot.js`). 모양은 공용 안내(`Notice`)의 float 이고 글은 세 줄까지 선다(D723). `message` 는 글이거나 `{ text, tone }` 이고 실패는 `tone: 'err'` 다. 선택 동작 단추 하나
// (`action: { label, onClick }`, 예 View)는 닫기 앞에 서고, 동작이 끝난 뒤 닫을지는 호출부가 정한다. 6초 뒤 닫힘 · 닫기 단추 · Esc.
// **Esc 는 키보드 포커스가 토스트 안에 있을 때만 닫는다** — window 리스너를 달지 않는다: 다른 자리의 Esc 는 도는 채팅을 멈춘다(Chat 의 Esc = 중지, d118-ui 스펙).
import { useEffect, useLayoutEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { useBrowserToastHost } from '../features/browser/browserBridge.js'
import { plainErrorLine } from '../lib/plainText.js'
import { keepClear } from '../lib/toastSpot.js'
import Notice from './Notice.jsx'

export default function Toast({ message, onClose, ms = 6000, action = null }) {
  const browserHost = useBrowserToastHost()
  const { text: said, tone } = message?.text === undefined ? { text: message, tone: 'info' } : message
  const loud = tone === 'err' || tone === 'warn'
  const text = loud && typeof said === 'string' ? plainErrorLine(said) : said
  // onClose 는 ref 로 읽는다 — deps 에 두면 부모가 렌더마다 새 함수를 줄 때(Agents 는 활동 폴링으로 3초마다 렌더)
  // 6초 타이머가 계속 처음부터 다시 돌아 토스트가 영영 안 사라졌다(D118 감사 F-14).
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    if (!message || !ms) return
    const t = setTimeout(() => closeRef.current && closeRef.current(), ms)
    return () => clearTimeout(t)
  }, [message, ms])

  const box = useRef(null)
  const floats = Boolean(text) && !browserHost
  useLayoutEffect(() => (floats ? keepClear(box.current) : undefined), [floats])

  if (!text) return null
  // 포커스가 토스트 안(동작 · 닫기 단추)에 있을 때 키 이벤트가 이 요소로 올라온다 — 그때만 닫고 Esc 가 더 번지지 않게 막는다
  const onKeyDown = (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented) return
    e.preventDefault()
    e.stopPropagation()
    if (closeRef.current) closeRef.current()
  }
  const place = browserHost ? 'relative mx-2' : 'fixed bottom-5 right-5 max-w-[min(25rem,calc(100vw-2.5rem))]'
  const node = (
    <Notice ref={box} surface="float" tone={loud ? tone : 'info'} icon={loud} testId="toast" onKeyDown={onKeyDown} onClose={onClose} action={action}
      className={`z-toast enter-fade ${place}`}
      title={<span className={browserHost ? 'line-clamp-1' : 'line-clamp-3'} title={typeof text === 'string' ? text : undefined}>{text}</span>} />
  )
  return browserHost ? createPortal(node, browserHost) : node
}
