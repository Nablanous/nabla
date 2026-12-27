// 장착한 것을 그리는 부품들(D769) - 상세의 장착판이고, 묶음마다 왼쪽에 이름, 오른쪽에 내용이 선다. 얼굴이 있는 것(앱 · 에이전트 · 팀)은 40px 얼굴과 그 아래 이름의 타일이고,
// 도구와 스킬은 작은 단색 아이콘과 이름의 한 줄이다. 무엇이 장착됐는지는 equipment.js 가 짓고, 붙이고 떼는 일은 묶음을 그리는 쪽(AgentAppsBar · AgentSkills · AgentTools)이 한다.
import IconButton from '../../components/IconButton.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { AppIconTile } from '../../components/ui/index.js'
import { IconChevronDown, IconChevronRight, IconPlus, IconX } from '../../components/icons.jsx'
import AppLogo from '../marketplace/AppLogo.jsx'

export const TILE = 40

/** 장착판의 한 줄 - 왼쪽에 이름, 오른쪽에 내용. 이름은 Studio 의 그 도서관을 여는 단추일 수 있다(`onOpen`). `faces` 는 내용이 얼굴의 타일, `text` 는 글 · 입력칸일 때다. `tip` - 이름 뒤의 ⓘ */
export function BoardRow({ title, tip = null, onOpen = null, openTestId, faces = false, text = false, testId, children, ...rest }) {
  return (
    <section className="equip-group" data-faces={faces || undefined} data-text={text || undefined} aria-label={title} data-testid={testId} {...rest}>
      <div className="equip-title">
        <h2>
          {onOpen
            ? <button type="button" className="equip-open" onClick={onOpen} title={`Manage ${title.toLowerCase()} in Studio`} data-testid={openTestId}>{title}<IconChevronRight size={12} /></button>
            : title}
        </h2>
        {tip}
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  )
}

/** 장착판의 묶음 하나. `faces` 면 타일(EquipmentTile · AddTile)의 격자, 아니면 줄(EquipmentItem · AddItem)의 격자다. `wide` 는 낱말이 곁에 서는 줄이라 칸이 넓다. `note` 는 그 아래의 한 줄(읽기 실패 따위) */
export function EquipmentGroup({ faces = false, wide = false, note = null, children, ...rest }) {
  return <BoardRow faces={faces} {...rest}><div className={faces ? 'equip-grid' : 'equip-list'} data-wide={wide || undefined}>{children}</div>{note}</BoardRow>
}

const Remove = ({ label, name, busy, onRemove }) => (
  <span className="equip-remove"><IconButton label={label || `Remove ${name}`} icon={IconX} disabled={busy} onClick={onRemove} /></span>
)

/** 얼굴이 있는 것 하나. `item.face` 가 없으면 앱이라 제 아이콘이 선다(`item.app` 이 없으면 Custom MCP 의 플러그다) · `problem` - 이름 아래에 서는 낱말 `{ tone, word, hint }`(AppIconTile) · `onRemove` 가 있으면 포인터 · 포커스에 떼기 단추가 선다. 그 밖의 속성은 누르는 타일로 간다 */
export function EquipmentTile({ item, problem = null, onClick = null, onRemove = null, removeLabel = '', busy = false, title, ...rest }) {
  return (
    <div className="equip-tile" data-equipment={item.key}>
      <AppIconTile name={item.name} icon={item.face || <AppLogo id={item.app} name={item.name} custom={!item.app} size={TILE} />} showName {...problem} onClick={onClick}
        {...(title ? { title } : {})} {...rest} />
      {onRemove && <Remove label={removeLabel} name={item.name} busy={busy} onRemove={onRemove} />}
    </div>
  )
}

/** 도구 · 스킬 · 서버 하나 - 작은 아이콘(또는 `item.face`)과 이름. `word` - 이름 뒤의 낱말(missing 따위) · 나머지는 EquipmentTile 과 같다 */
export function EquipmentItem({ item, word = '', onClick = null, onRemove = null, removeLabel = '', busy = false, title = '', ...rest }) {
  const Tag = onClick ? 'button' : 'span'
  return (
    <div className="equip-item" data-equipment={item.key}>
      <Tag type={onClick ? 'button' : undefined} className="equip-line" onClick={onClick || undefined} title={title || item.name} data-blocked={item.blocked || undefined} {...rest}>
        {item.face || <ToolIcon name={item.icon} />}
        <span className="truncate">{item.name}</span>
        {word && <span className="equip-word">{word}</span>}
      </Tag>
      {onRemove && <Remove label={removeLabel} name={item.name} busy={busy} onRemove={onRemove} />}
    </div>
  )
}

/** 다 그리지 않은 묶음의 끝 - 누르면 모두 편다 */
export function MoreItem({ count, ...rest }) {
  return <div className="equip-item"><button type="button" className="equip-line" data-add="" {...rest}><IconChevronDown size={16} /><span className="truncate">{count} more</span></button></div>
}

/** 묶음 끝의 더하기 - 줄의 묶음은 AddItem, 얼굴의 묶음은 AddTile 이다 */
export function AddItem({ label, word = 'Add', ...rest }) {
  return <div className="equip-item"><button type="button" className="equip-line" title={label} aria-label={label} data-add="" {...rest}><IconPlus size={16} /><span>{word}</span></button></div>
}

export function AddTile({ label, ...rest }) {
  return (
    <div className="equip-tile">
      <AppIconTile name="Add" icon={<span className="app-icon" data-ground="plain" style={{ width: TILE, height: TILE, borderRadius: TILE * 0.225 }}><IconPlus size={16} /></span>} showName
        title={label} aria-label={label} data-add="" {...rest} />
    </div>
  )
}
