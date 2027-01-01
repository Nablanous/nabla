// 승인 단추(D723) - 사람의 결정을 받는 줄. 주 동작(Approve · Allow)이 앞, 거절이 뒤이고 거절은 지우는 일이 아니라 보조 단추다. 보내는 동안 글이 `Approving…` 으로 바뀌고 두 단추 모두 눌리지 않는다.
//   · approve · reject - { label, onClick, disabled, busy, testId, title }. 없으면 그 단추를 그리지 않는다. children - 그 뒤에 서는 다른 동작
//   · also - 승인의 다른 갈래(예: 24시간 허락) 하나. 승인과 거절 사이의 보조 단추다
const progress = (label) => `${label.replace(/ once$/, '').replace(/e$/, '')}ing…`

function Choice({ variant, size, label, busy = false, busyLabel = '', disabled, onClick, testId, title }) {
  return (
    <button type="button" className={`btn-${variant}${size === 'sm' ? ' btn-sm' : ''}`} disabled={disabled} onClick={onClick} title={title} data-testid={testId}>
      {busy ? (busyLabel || progress(label)) : label}
    </button>
  )
}

export default function ApprovalActions({ approve = null, also = null, reject = null, size = 'md', className = '', children = null }) {
  const sending = Boolean(approve?.busy || also?.busy || reject?.busy)
  return (
    <div className={`flex flex-wrap items-center gap-2 ${className}`}>
      {approve && <Choice variant="primary" size={size} label="Approve" {...approve} disabled={sending || approve.disabled} />}
      {also && <Choice variant="secondary" size={size} label="Approve" {...also} disabled={sending || also.disabled} />}
      {reject && <Choice variant="secondary" size={size} label="Reject" {...reject} disabled={sending || reject.disabled} />}
      {children}
    </div>
  )
}
