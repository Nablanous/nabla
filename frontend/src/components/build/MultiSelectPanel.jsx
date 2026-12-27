// 여러 노드를 골랐을 때의 인스펙터 - 정렬 · 고르게 놓기 · 복사 · 삭제(D118 R1 - StructureEditor 에서 옮겼다, 동작 불변).
// 머리는 `3 nodes selected` 와 Clear, 그 아래는 고른 노드의 얼굴 줄이다(이름은 툴팁 - 날 id 는 어디에도 보이지 않는다, B22). 정렬 단추는 글자 대신 맞추는 **축**을 그린
// 아이콘 묶음이다(B15): 옛 `↕ Center` · `↔ Middle` 은 글리프와 낱말만으로 어느 축인지 갈리지 않았다.
// 블록이 전부 같은 크기(정사각)가 되면서 '왼쪽 맞춤'이 실제로 변이 맞는 정렬이 됐다 -
// 가변폭 카드였을 땐 x 를 맞춰도 오른쪽 변이 들쭉날쭉해 정렬 도구가 의미가 없었다.
import { IconCopy, IconTrash, IconAlignLeft, IconAlignCenterV, IconAlignRight, IconAlignTop, IconAlignCenterH, IconAlignBottom,
  IconDistributeH, IconDistributeV } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import NodeFace from '../canvas/NodeFace.jsx'
import { roleTitle } from '../../lib/chatStatus.js'
import { rosterById } from '../../lib/nodeFamily.js'
import { withShortcut } from '../../lib/shortcuts.js'

// [onAlign 모드, 아이콘, 이름] - 모드는 StructureEditor.alignNodes 의 것(cx = 가운데 x 를 맞춘다: 세로 축 위로 모은다)
const ALIGN = [
  ['left', IconAlignLeft, 'Align left edges'], ['cx', IconAlignCenterV, 'Align vertical centers'], ['right', IconAlignRight, 'Align right edges'],
  ['top', IconAlignTop, 'Align top edges'], ['cy', IconAlignCenterH, 'Align horizontal centers'], ['bottom', IconAlignBottom, 'Align bottom edges'],
]
const DISTRIBUTE = [['x', IconDistributeH, 'Even horizontal spacing'], ['y', IconDistributeV, 'Even vertical spacing']]

export function MultiSelectPanel({ ids, nodes = [], roster = [], onCopy, onDelete, onClear, onAlign, onDistribute }) {
  const agentBy = rosterById(roster)
  const count = ids.length
  return (
    <div className="p-4 space-y-3" data-testid="multi-select">
      <div className="flex items-center justify-between">
        <span className="text-base font-medium text-ink">{count} nodes selected</span>
        <button onClick={onClear} className="btn-ghost btn-sm">Clear</button>
      </div>

      <ul className="flex flex-wrap gap-1.5" aria-label="Selected nodes" data-testid="multi-select-faces">
        {nodes.map((n) => {
          const title = roleTitle(n, roster)
          return (
            <li key={n.id} title={title} className="inline-flex">
              <NodeFace node={n} agent={agentBy[n.agent_ref] || null} size={24} />
              <span className="sr-only">{title}</span>
            </li>
          )
        })}
      </ul>

      <div className="space-y-1.5">
        <div className="group-label">Align</div>
        <div className="flex flex-wrap gap-2">
          <div className="btn-group" role="group" aria-label="Align">
            {ALIGN.map(([mode, Icon, name]) => (
              <IconButton key={mode} label={name} icon={Icon} size="md" onClick={() => onAlign(mode)} data-testid={`align-${mode}`} />
            ))}
          </div>
          {count >= 3 && (
            <div className="btn-group" role="group" aria-label="Distribute">
              {DISTRIBUTE.map(([axis, Icon, name]) => (
                <IconButton key={axis} label={name} icon={Icon} size="md" onClick={() => onDistribute(axis)} data-testid={`distribute-${axis}`} />
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-1.5 border-t border-line pt-3">
        <button onClick={onCopy} className="btn-secondary" title={withShortcut('Copy', 'mod+c')}>
          <IconCopy size={14} /> Copy
        </button>
        <button onClick={onDelete} className="btn-danger">
          <IconTrash size={14} /> Delete {count} nodes
        </button>
      </div>
    </div>
  )
}
