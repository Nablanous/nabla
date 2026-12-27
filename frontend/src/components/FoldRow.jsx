// 접고 펴는 설정 줄(D769) - 얼굴 · 이름 · 흐린 사실 하나 · 꺾쇠다. 누르면 그 줄의 것들(`children`)이 이름과 한 선에서 펼쳐진다(얼굴이 없는 줄은 왼쪽 끝이다). 펼침은 브라우저의 `<details>` 가 쥔다.
// `note` 는 접힌 채로도 보여야 하는 한 가지이고, 말할 것이 없으면 그리지 않는다. 좁으면 이름보다 `note` 가 먼저 줄어든다. `hint` 는 이름의 툴팁이다
import { IconChevronRight } from './icons.jsx'

export default function FoldRow({ lead = null, title, hint = null, note = null, titleTestId, children }) {
  return (
    <details>
      <summary className="settings-row settings-summary">
        {lead}
        <span className={`settings-row-title min-w-0 truncate ${note ? '' : 'flex-1'}`} title={hint || undefined} data-testid={titleTestId}>{title}</span>
        {note && <span className="settings-row-desc min-w-0 flex-1 truncate text-right">{note}</span>}
        <IconChevronRight size={14} className="settings-chevron" />
      </summary>
      <div className="settings-fold" data-lead={lead ? '' : undefined}>{children}</div>
    </details>
  )
}
