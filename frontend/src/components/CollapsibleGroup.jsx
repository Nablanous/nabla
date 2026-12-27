// 접히는 설정 묶음(D698) - `.settings-group` 상자 하나의 머리 줄(`summary`)이 제목 · 수 · 꺾쇠를 들고 누르면 펼친다. 본문은 묶음의 줄들이고 줄 사이 선은 묶음이 긋는다.
// 펼침은 브라우저의 `<details>` 가 쥔다 - 다시 떠도 펼친 채로 두려면 `onToggle` 로 받은 값을 `defaultOpen` 으로 돌려준다
import { IconChevronRight } from './icons.jsx'

export default function CollapsibleGroup({ title, count = null, defaultOpen = false, testId, className = '', onToggle, children }) {
  return (
    <details className={className ? `settings-group ${className}` : 'settings-group'} open={defaultOpen || undefined} data-testid={testId} onToggle={onToggle}>
      <summary className="settings-row settings-summary">
        <span className="settings-row-title min-w-0 flex-1 truncate">
          {title}
          {count != null && <span className="ml-1.5 font-normal tabular-nums text-dim">{count}</span>}
        </span>
        <IconChevronRight size={14} className="settings-chevron" />
      </summary>
      {children}
    </details>
  )
}
