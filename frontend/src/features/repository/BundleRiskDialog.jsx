// 번들이 싣는 MCP 선언을 설치 · 켜기 · 저장 · 가져오기 전에 그대로 보여 주고 확인받는 창(D179). 승인 해시는 서버가 판정한다. 처음 초점은 Cancel 에 있다.
import RepositoryMcpDeclaration from '../../components/RepositoryMcpDeclaration.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import BundleMembers from './BundleMembers.jsx'

const VERB = { enable: 'turn on' }

export default function BundleRiskDialog({ row, action, onDone, busy = false, error = null }) {
  return (
    <Modal portal closeOnBackdrop={false} onClose={() => { if (!busy) onDone(false) }} label="Review Bundle MCP" size="md" className="max-w-[94vw] max-h-[86vh] flex flex-col">
      <ModalHeader flush title="Review Bundle MCP" />
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <p className="mb-3 text-sm text-mut">This bundle runs these commands and opens these addresses on this computer.</p>
        <RepositoryMcpDeclaration servers={row?.manifest?.mcpServers} />
        {action === 'import' && <BundleMembers members={row?.members} />}
        <StudioError error={error} className="mt-3" />
      </div>
      <ModalActions className="mt-0! border-t border-line px-5 py-3">
        <Button autoFocus size="lg" disabled={busy} onClick={() => onDone(false)}>Cancel</Button>
        <Button size="lg" variant="primary" busy={busy} onClick={() => onDone(true)}>Allow and {VERB[action] || action}</Button>
      </ModalActions>
    </Modal>
  )
}
