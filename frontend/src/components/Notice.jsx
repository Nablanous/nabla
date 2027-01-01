// 안내의 뼈대 하나(D723) - 상자 · 띠 · 토스트 · 오류 줄이 모두 이 부품으로 선다. 겉모양은 index.css 의 `.notice` 한 곳이고, 쓰는 법은 docs/design-standard.md 에 있다.
// 보이는 것은 짧은 한 줄과 다음 동작뿐이다(D736). 보조 글과 원문은 늘 접힌 `Details` 안에 있다(ui/ErrorDetails.jsx).
//   · tone - info(기본) | ok | warn | err. 색은 아이콘에만 있다(오류는 제목도 빨강). err 는 role="alert", 나머지는 role="status" 다
//   · surface - box(기본, 본문 안) | strip(머리 아래 전폭) | float(오른쪽 아래 토스트) | plain(면 없는 한 줄)
//   · title - 사실 한 줄. 오류와 주의의 글에 든 기술 문구는 사람이 읽는 문장으로 바뀐다. detail - 서버 원문. children - 접을 보조 글(`detailsTestId` 가 그 자리). icon={false} - 아이콘을 그리지 않는다
//   · action - { label, onClick, testId, disabled, kind } 하나 또는 배열(kind 는 단추 모양: secondary 기본 · primary · danger). onClose - 있으면 오른쪽 끝에 `Dismiss` 가 선다
import IconButton from './IconButton.jsx'
import { IconAlertCircle, IconCheckCircle, IconErrorFill, IconInfo, IconX } from './icons.jsx'
import ErrorDetails from './ui/ErrorDetails.jsx'
import { plainErrorLine } from '../lib/plainText.js'

const TONES = {
  info: { Icon: IconInfo, name: 'Info' },
  ok: { Icon: IconCheckCircle, name: 'Done' },
  warn: { Icon: IconAlertCircle, name: 'Warning' },
  err: { Icon: IconErrorFill, name: 'Error' },
}

export default function Notice({ tone = 'info', surface = 'box', title = null, detail = '', children = null, action = null, onClose = null, icon = true,
                                 testId, detailsTestId, className = '', ...rest }) {
  const { Icon, name } = TONES[tone]
  const said = typeof title === 'string' && (tone === 'err' || tone === 'warn') ? title : ''
  const line = said ? plainErrorLine(said) : title
  const actions = action ? [].concat(action) : []
  return (
    <div role={tone === 'err' ? 'alert' : 'status'} data-testid={testId} data-tone={tone} data-surface={surface} className={`notice ${className}`} {...rest}>
      {icon && <span className="notice-icon" role="img" aria-label={name}><Icon size={16} /></span>}
      <div className="notice-text">
        {line && <div className="notice-title">{line}</div>}
        <ErrorDetails text={detail || said} line={line} testId={detailsTestId}>{children}</ErrorDetails>
      </div>
      {actions.length > 0 && (
        <div className="notice-actions">
          {actions.map((a, i) => (a.href ? (
            <a key={a.testId || i} href={a.href} target="_blank" rel="noopener noreferrer"
              className={`btn-${a.kind || 'secondary'} btn-sm`} onClick={a.onClick} data-testid={a.testId}>
              {a.label}
            </a>
          ) : (
            <button key={a.testId || i} type="button" className={`btn-${a.kind || 'secondary'} btn-sm`} disabled={a.disabled} onClick={a.onClick} data-testid={a.testId}>
              {a.label}
            </button>
          )))}
        </div>
      )}
      {onClose && <IconButton label="Dismiss" icon={IconX} onClick={onClose} />}
    </div>
  )
}
