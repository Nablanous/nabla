// 빈 상태(D118) — "여기에 아직 아무것도 없다" 를 한 모양으로. 아이콘 하나 · 제목 한 줄 · 다음 할 일(단추).
// 설명 문단은 받지 않는다 — 빈 화면에는 제목과 주 동작만 둔다(2026-10-05 사용자 요청). 본문 prop 을 다시 열지 마라:
// `tests/governance/test_empty_state_rule.py` 가 서명과 호출부를 잰다.
// 동작은 `.empty-action` 틀에 담긴다 — 빈 화면의 동작은 큰 단추(32px)다(ui-overhaul §6.1). 크기 변수만 바꾸므로 호출부 클래스는 그대로다
// (호출부가 `btn-sm` 을 직접 주면 그 크기를 지킨다). 아이콘(`icon`)은 icons.jsx 의 것 하나이고 판도 테두리도 없이 흐린 단색으로 선다(D769) - 레일의 그 화면과 같은 아이콘을 쓴다.
export default function EmptyState({ icon: Icon = null, title = '', action = null, className = '', testId }) {
  return (
    <div className={`flex flex-col items-center justify-center text-center gap-2 p-8 ${className}`} data-testid={testId}>
      {Icon && <Icon size={28} strokeWidth={1.5} className="mb-1 text-dim" />}
      {title && <div className="text-base font-medium text-ink text-balance">{title}</div>}
      {action && <div className="empty-action mt-2">{action}</div>}
    </div>
  )
}
