// 페이지의 alert · confirm · prompt(D192 — 제품 주인의 결정, 2026-10-16). 셸이 받아 둔 대화상자를 그 칸의 도구 줄 아래에 그린다 — 제목은
// 사이트의 출처("chatgpt.com says")라 Nabla 의 물음으로 읽히지 않는다(D189 11). 고른 칸의 것만 그리므로 숨은 칸이 띄운 것은 그 칸을 고를 때
// 나온다. 같은 출처의 둘째부터 "더 띄우지 않기" 칸이 붙는다(safeDialogs). Enter 는 OK, Esc 는 Cancel(alert 은 닫기)이다.
// 키는 나타날 때 한 번, 사람이 쓰는 pane(초점 pane)의 띠만 가져간다(takeFocus — D196). 다른 pane 의 띠는 그리기만 한다 — 채팅이나 다른
// 페이지에 쓰던 글(암호일 수 있다)이 이 사이트의 prompt 로 가고 Enter 가 그 사이트에 보내지 않게. 그 띠는 사람이 눌러 답한다.
import { useEffect, useRef, useState } from 'react'
import { browserCall } from './browserBridge.js'

// 요청한 프레임이 그 칸의 페이지와 다른 호스트면 끼워 넣은 페이지라고 말한다(Chrome 과 같은 꼴)
export function dialogHeading(dialog) {
  if (!dialog.host) return dialog.page ? `An embedded page on ${dialog.page} says` : 'This page says'
  if (dialog.page && dialog.page !== dialog.host) return `An embedded page at ${dialog.host} says`
  return `${dialog.host} says`
}

export default function PageDialog({ dialog, takeFocus = false }) {
  const [text, setText] = useState(dialog.defaultText || '')
  const [block, setBlock] = useState(false)
  const first = useRef(null)
  // 나타날 때의 takeFocus 만 본다 — 띠가 떠 있는 동안 그 pane 을 만져도(주소 칸을 누르는 등) 키를 끌어오지 않는다
  useEffect(() => {
    if (!takeFocus) return
    first.current?.focus()
    first.current?.select?.()
  }, [dialog.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const answer = (ok) => browserCall('dialog', dialog.id, { ok, text, block })
  const heading = dialogHeading(dialog)
  const onKeyDown = (event) => {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); answer(dialog.type === 'alert') }
    else if (event.key === 'Enter' && !event.shiftKey && event.target.tagName !== 'BUTTON') { event.preventDefault(); answer(true) }
  }
  return (
    <div role="alertdialog" aria-label={heading} aria-describedby={`page-dialog-${dialog.id}`} data-testid="page-dialog"
      onKeyDown={onKeyDown} className="shrink-0 px-4 py-3 space-y-2 bg-panel2">
      <div className="text-sm font-medium text-ink">{heading}</div>
      <div id={`page-dialog-${dialog.id}`} className="text-sm text-ink whitespace-pre-wrap break-words max-h-40 overflow-y-auto">{dialog.message}</div>
      {dialog.type === 'prompt' && (
        <input ref={first} aria-label={`Answer to ${heading}`} value={text} autoComplete="off" spellCheck={false}
          onChange={(event) => setText(event.target.value)}
          className="w-full bg-field border border-line2 rounded-md px-3 py-1.5 text-sm text-ink outline-none focus:border-acc" />
      )}
      <div className="flex items-center gap-2">
        {dialog.blockable && (
          <label className="flex items-center gap-2 text-xs text-mut cursor-pointer">
            <input type="checkbox" checked={block} onChange={(event) => setBlock(event.target.checked)} />
            Don&apos;t let this site show more dialogs
          </label>
        )}
        <div className="flex-1" />
        {dialog.type !== 'alert' && <button type="button" className="btn-secondary btn-sm" onClick={() => answer(false)}>Cancel</button>}
        <button type="button" ref={dialog.type === 'prompt' ? null : first} className="btn-secondary btn-sm" onClick={() => answer(true)}>OK</button>
      </div>
    </div>
  )
}
