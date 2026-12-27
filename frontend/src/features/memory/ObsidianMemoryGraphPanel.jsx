// Obsidian 스타일 지식 그래프의 지연 진입점 — Settings › Memory 가 열릴 때 청크로 불러 초기 번들을 가볍게 유지한다.
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { lazyComponent } from '../../lib/lazyComponent.jsx'

const ObsidianMemoryGraph = lazyComponent(() => import('./ObsidianMemoryGraph.jsx'), {
  fallback: (
    <div className="settings-group overflow-hidden grid place-items-center bg-panel2" style={{ height: '296px' }}>
      <ActivityIndicator label="Loading knowledge graph" className="text-xs text-dim" />
    </div>
  ),
})

export default function ObsidianMemoryGraphPanel(props) {
  return <ObsidianMemoryGraph {...props} />
}
