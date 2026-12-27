// 답 칸의 오류 한 줄(ui-overhaul C6 · D736) — 무엇이 안 됐나를 한 줄로 말하고 다음 동작을 붙인다. 나머지는 `Details` 안에 접힌다(ui/ErrorDetails.jsx).
// 요청이 서버에 닿지 못한 거절(`msg.error`)과 끝난 답을 못 읽은 실패(`Couldn't load the result — …`)가 같은 모양이다.
//   · text — 한 줄(공용 `errorText` 의 `line`). `Error:` 접두를 붙이지 않는다
//   · raw — 서버 원문(`errorText` 의 `detail`). 한 줄이 다 말하지 못했을 때만 `Details` 단추가 펼친다(`chat-error-details`)
//   · hint — 거절의 까닭이 모델 · 강도일 때 한 줄 아래 붙는 할 일. onHint 가 있으면 눌러 Agents 를 연다
//   · onRetry — 같은 질문을 새 턴으로 다시 보낸다 / 읽기를 다시 한다
import { useId, useState } from 'react'
import { IconErrorFill } from './icons.jsx'
import { detailsOf } from './ui/ErrorDetails.jsx'
import { plainErrorLine } from '../lib/plainText.js'

export default function ErrorLine({ text, raw = '', hint = '', onHint = null, onRetry = null, lead = null, extra = null,
                                    textTestId = 'chat-error-text', testId = undefined }) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()
  const line = typeof text === 'string' ? plainErrorLine(text) : text
  const more = detailsOf(raw || text, line)
  return (
    <div role="alert" data-testid={testId} className="flex items-start gap-2 text-sm text-err">
      <IconErrorFill size={16} className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-x-2 gap-y-1 flex-wrap">
          {lead}
          <span data-testid={textTestId} className="min-w-0 break-words">{line}</span>
          {extra}
          {hint && (onHint ? (
            <button type="button" data-testid="chat-error-hint" onClick={onHint}
              className="link-btn">{hint}</button>
          ) : <span data-testid="chat-error-hint" className="text-mut">{hint}</span>)}
          {onRetry && <button type="button" className="btn-secondary btn-sm" onClick={onRetry}>Retry</button>}
          {more && (
            <button type="button" aria-expanded={open} aria-controls={detailsId} onClick={() => setOpen((o) => !o)}
              className="link-btn-quiet text-xs">Details</button>
          )}
        </div>
        {more && open && <div id={detailsId} data-testid="chat-error-details" className="notice-detail mt-1">{more}</div>}
      </div>
    </div>
  )
}
