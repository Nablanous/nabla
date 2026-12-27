// 평가 상세의 접고 펴는 한 줄(D806) - 글 · 흐린 사실 하나 · 꺾쇠. 글이 길어도 사실은 남는다(설정 줄 FoldRow 는 사실이 먼저 줄어든다).
import { IconChevronRight } from '../../components/icons.jsx'

export default function EvalFold({ title, note = '', children, ...rest }) {
  return (
    <details className="eval-fold" {...rest}>
      <summary className="settings-row settings-summary">
        <span className="min-w-0 flex-1 truncate">{title}</span>
        {note && <span className="eval-fold-note">{note}</span>}
        <IconChevronRight size={14} className="settings-chevron" />
      </summary>
      <div className="eval-fold-body">{children}</div>
    </details>
  )
}
