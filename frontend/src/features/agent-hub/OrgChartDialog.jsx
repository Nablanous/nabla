import { IconUsers } from '../../components/icons.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import { displayName } from '../../lib/format.js'
import OrgChart from './OrgChart.jsx'

// 팀의 조직도 창 - 제목 아래 메타 줄(수 · 모양)은 없다. 노드가 그 팀을 말한다
export default function OrgChartDialog({ s, agents = null, teams = null, onClose }) {
  const graph = s.graph || {}
  const name = displayName(s.meta.name)
  const title = `${name} org chart`
  return <Modal size="lg" padded label={title} onClose={onClose} boxTestId="org-chart-dialog" className="max-h-[86vh] flex flex-col">
    <ModalHeader title={title} onClose={onClose} />
    <div className="min-h-0 overflow-auto">
      {graph.nodes?.length ? <OrgChart graph={graph} agents={agents} teams={teams} /> : <EmptyState icon={IconUsers} title="No nodes yet" />}
    </div>
  </Modal>
}
