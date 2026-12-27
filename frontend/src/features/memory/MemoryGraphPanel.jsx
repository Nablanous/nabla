// 기억 그래프의 진입점 - Memory 목록(tabs/Memory.jsx)의 줄이 `Links` 를 고르면 그 줄 아래에 선다. 캔버스(xyflow)가 든 MemoryGraph.jsx 는
// 여기서 처음 열 때만 지연 청크로 읽는다 - Settings › Memory 를 열기만 하는 사람은 그 꾸러미를 받지 않는다.
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { lazyComponent } from '../../lib/lazyComponent.jsx'

const MemoryGraph = lazyComponent(() => import('./MemoryGraph.jsx'), {
  fallback: <ActivityIndicator label="Loading links" className="text-xs text-dim" />,
})

export default function MemoryGraphPanel({ id, onClose }) {
  return <MemoryGraph rootId={id} onClose={onClose} />
}
