// 오류 한 줄(ui-overhaul C6 · S74 · D736) - 공용 `errorText` 가 낸 `{ line, detail }` 을 그린다. 한 줄이 다 말하지 못한 것만 접힌 `Details` 안에 선다.
// Inbox · 승인 카드 묶음이 같은 모양으로 쓴다.
//   · error — `{ line, detail }` (없으면 아무것도 그리지 않는다)
//   · testId — 알림 상자(role=alert) 전체, textTestId — 한 줄 글만(시험이 글을 정확히 재는 자리)
import { createContext, useContext, useLayoutEffect } from 'react'
import ErrorDetails from '../ui/ErrorDetails.jsx'

/** Inbox 가 준다 - 부르면 지금 선 카드가 목록에서 빠져도 서 있고, 돌려받은 함수를 부르면 놓는다 */
export const KeepCard = createContext(null)

/** 사람의 답이 받아들여지지 않은 까닭 - 다른 쪽이 먼저 닫아 요청이 목록에서 빠져도, 카드는 이 까닭과 함께 사람이 다른 것을 고를 때까지 선다 */
export function DecisionError({ error, ...rest }) {
  const keep = useContext(KeepCard)
  const line = error?.line
  useLayoutEffect(() => (line ? keep?.() : undefined), [line, keep])
  return <ErrorNote error={error} {...rest} />
}

export default function ErrorNote({ error, className = '', testId, textTestId }) {
  if (!error?.line) return null
  return (
    <div role="alert" data-testid={testId} className={`notice-text text-sm text-err ${className}`}>
      <p data-testid={textTestId}>{error.line}</p>
      <ErrorDetails text={error.detail} line={error.line} />
    </div>
  )
}
