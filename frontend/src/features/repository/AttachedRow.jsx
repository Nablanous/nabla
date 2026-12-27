// 붙인 것 한 줄(D157 · D179 · D769) - 아이콘 · 이름 · 흐린 상태 낱말 · 떼기. 입력 폼과 캔버스 인스펙터처럼 좁은 칸이 쓴다(에이전트 상세는 장착판이다).
import ToolIcon from '../../components/ToolIcon.jsx'
import { IconX } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'

/** `face` - 종류의 아이콘(`icon`) 대신 설 얼굴(앱의 아이콘) · `onOpen` 이 있으면 이름이 그것을 여는 단추다 · `onRemove` 가 없으면 읽기 전용이다 · `children` - 이름 아래의 줄(번들의 연결) */
export default function AttachedRow({ icon, face = null, name, word = '', title, onOpen = null, onRemove = null, busy = false, children = null, ...rest }) {
  return (
    <div className="attached-row" title={title || undefined} {...rest}>
      {face || <ToolIcon name={icon} className="text-mut" />}
      <div className="min-w-0 flex-1">
        {onOpen
          ? <button type="button" className="attached-open" onClick={onOpen}>{name}</button>
          : <span className="block truncate">{name}</span>}
        {children}
      </div>
      {word && <span className="shrink-0 text-xs text-dim">{word}</span>}
      {onRemove && <IconButton label={`Detach ${name}`} icon={IconX} disabled={busy} onClick={onRemove} />}
    </div>
  )
}
