// 오류 한 줄(ui-overhaul C6 · S74 · D736) - 공용 `errorText` 가 낸 `{ line, detail }` 을 그린다. 한 줄이 다 말하지 못한 것만 접힌 `Details` 안에 선다.
// Inbox · 승인 카드 묶음이 같은 모양으로 쓴다.
//   · error — `{ line, detail }` (없으면 아무것도 그리지 않는다)
//   · testId — 알림 상자(role=alert) 전체, textTestId — 한 줄 글만(시험이 글을 정확히 재는 자리)
import ErrorDetails from '../ui/ErrorDetails.jsx'

export default function ErrorNote({ error, className = '', testId, textTestId }) {
  if (!error?.line) return null
  return (
    <div role="alert" data-testid={testId} className={`notice-text text-sm text-err ${className}`}>
      <p data-testid={textTestId}>{error.line}</p>
      <ErrorDetails text={error.detail} line={error.line} />
    </div>
  )
}
