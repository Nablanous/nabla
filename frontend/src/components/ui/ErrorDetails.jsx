// 한 줄 뒤에 접어 두는 자리(D736) - 실패와 안내는 짧은 한 줄과 다음 동작만 보이고 나머지는 여기 있다. 사람이 읽는 까닭이 먼저 서고, 기계가 낸 원문은
// 그 안에서 한 번 더 접힌다(`Original message`). 더 말할 것이 없으면 아무것도 그리지 않는다.
//   · text - 원문(`errorText` 의 `detail`) 또는 미리 그린 원문 노드. line - 이미 보이는 한 줄(같은 말을 두 번 하지 않는다). children - 함께 접을 글
import { useState } from 'react'
import { isTechnicalText, plainErrorText } from '../../lib/plainText.js'

const SUMMARY = 'link-btn-quiet w-fit list-none select-none [&::-webkit-details-marker]:hidden'
const words = (text) => (typeof text === 'string' ? text : '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

function OriginalMessage({ text }) {
  const [copied, setCopied] = useState('Copy')
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied('Copied') } catch { setCopied('Copy failed') }
  }
  return (
    <details>
      <summary className={SUMMARY}>Original message</summary>
      <pre className="my-1 max-h-48 overflow-auto font-mono whitespace-pre-wrap break-words">{text}</pre>
      {typeof text === 'string' && <button type="button" className="btn-secondary btn-sm" aria-live="polite" onClick={copy}>{copied}</button>}
    </details>
  )
}

/** 한 줄이 아직 하지 않은 말. 없으면 null */
export function detailsOf(text, line) {
  if (!text) return null
  if (typeof text !== 'string') return <OriginalMessage text={text} />
  const full = text.trim()
  const source = full.replace(/^HTTP \d{3}(?: · |$)/, '')
  const said = plainErrorText(source, '') || plainErrorText(full, '')
  const more = words(line).includes(words(said)) ? '' : said
  const technical = isTechnicalText(source)
  if (!more && !technical) return null
  return <>{more && <p className="whitespace-pre-wrap break-words">{more}</p>}{technical && <OriginalMessage text={text} />}</>
}

export default function ErrorDetails({ text = '', line = '', children = null, testId }) {
  const more = detailsOf(text, line)
  if (!more && !children) return null
  return (
    <details className="notice-detail" data-testid={testId}>
      <summary className={SUMMARY}>Details</summary>
      {more}
      {children && <div>{children}</div>}
    </details>
  )
}
