// 고른 노드 위에 뜨는 작은 줄(ui-overhaul B16) - Duplicate · Delete · `⋯`(오른쪽 클릭 메뉴). 복제는 예전에 오른쪽 클릭 메뉴와 단축키에만 있었다.
// ReactFlow 의 NodeToolbar 라 노드를 따라다니고 줌에 따라 커지지 않는다. 편집 캔버스에서 노드를 골랐을 때만 서고(부른 쪽이 조건을 건다), 손잡이는 노드의 좌우 변 가운데라
// 위쪽 가운데에 선 이 줄이 가리지 않는다. 박스로 고르는 동안은 부른 쪽이 감춘다(선택이 바뀔 때마다 줄이 깜빡이지 않게).
// 위쪽에 줄이 들어갈 자리(BAR_ROOM)가 없으면(맨 윗줄 노드) 노드 아래로 뒤집는다 - 캔버스 위 가장자리에서 잘리지 않게.
import { NodeToolbar, Position, useStore } from '@xyflow/react'
import IconButton from '../IconButton.jsx'
import { IconDuplicate, IconTrash, IconMore } from '../icons.jsx'
import { withShortcut } from '../../lib/shortcuts.js'

const OFFSET = 8
const BAR_ROOM = 48     // 노드 위에 필요한 화면 px: 줄 높이(~34) + 간격(OFFSET) + 여유

export default function SelectionBar({ ids, onDuplicate = null, onDelete, onMore }) {
  // 선택한 노드 가운데 가장 위의 화면 y - 줌과 이동을 곱해 읽는다. 불린 값만 돌려주므로 노드가 움직여도 뒤집힘이 바뀔 때만 다시 그린다.
  const flip = useStore((s) => {
    let top = Infinity
    for (const id of ids) {
      const n = s.nodeLookup.get(id)
      if (n) top = Math.min(top, n.internals.positionAbsolute.y)
    }
    return Number.isFinite(top) && top * s.transform[2] + s.transform[1] < BAR_ROOM
  })
  return (
    <NodeToolbar nodeId={ids} isVisible position={flip ? Position.Bottom : Position.Top} offset={OFFSET}
      className="nopan nodrag" role="toolbar" aria-label="Selection actions" data-testid="selection-bar">
      <div className="card flex items-center gap-0.5 p-0.5 shadow-popover">
        {onDuplicate && <IconButton label="Duplicate" title={withShortcut('Duplicate', 'mod+d')} icon={IconDuplicate} onClick={() => onDuplicate(ids)} data-testid="selection-duplicate" />}
        <IconButton label="Delete" icon={IconTrash} danger onClick={() => onDelete(ids)} data-testid="selection-delete" />
        <IconButton label="Node actions" icon={IconMore} onClick={onMore} aria-haspopup="menu" data-testid="selection-more" />
      </div>
    </NodeToolbar>
  )
}
