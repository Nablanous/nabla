// 개인 에이전트가 Nabla 에 닿는 길의 사실들 - 상세의 ⋯ 가 여는 창이다. 서비스 · 계정 · 돌리는 에이전트 · 연결 id · 붙는 주소나 명령이고, 사람이 손으로 더한 폴더가 있으면 거두는 단추와 함께 선다.
import { useState } from 'react'
import { api } from '../../api.js'
import { Row } from '../../components/AgentDetail.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import PrivateText, { PrivateInline } from '../../components/PrivateText.jsx'
import { IconCheck, IconCopy, IconX } from '../../components/icons.jsx'
import { useLiveProjects } from '../../lib/liveData.js'
import { clonePath } from '../../lib/projects.js'
import { useSave } from './useSave.js'

// 값 + 복사 - 주소 · 명령(비밀이 아니다)
function CopyValue({ value, label, testId }) {
  const [done, setDone] = useState(false)
  const copy = () => navigator.clipboard?.writeText(value).then(() => { setDone(true); setTimeout(() => setDone(false), 1400) }, () => {})
  return (
    <span className="inline-flex min-w-0 max-w-full items-center gap-1">
      <span className="min-w-0 break-all" data-testid={testId}>{value}</span>
      <IconButton label={done ? 'Copied' : `Copy ${label}`} icon={done ? IconCheck : IconCopy} onClick={copy} />
    </span>
  )
}

const keyOf = (path) => String(path || '').trim().replace(/[\\/]+/g, '/').replace(/\/+$/, '').toLowerCase()

/** 등록된 프로젝트가 아닌, 사람이 손으로 더한 폴더들 - 거두기만 한다. 새 폴더는 Workspace 의 프로젝트로 더한다 */
function Folders({ roots, onRemove }) {
  const { projects } = useLiveProjects()
  const { busy, error, save } = useSave()
  if (!projects) return null
  const known = new Set(projects.map((project) => keyOf(clonePath(project))))
  const added = roots.filter((root) => root?.name && root.path && !known.has(keyOf(root.path)))
  if (!added.length) return null
  return (
    <div className="settings-row flex-wrap" data-testid="personal-agent-folders">
      <span className="settings-row-title">Extra folders</span>
      <span className="flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1 text-sm text-mut">
        {added.map((root) => (
          <span key={root.name} className="inline-flex min-w-0 items-center gap-1" title={root.path}>
            <span className="truncate">{root.name}</span>
            <IconButton label={`Remove ${root.name}`} icon={IconX} disabled={!!busy} onClick={() => save(root.name, 'remove this folder', () => onRemove(root))} data-testid={`personal-folder-remove-${root.name}`} />
          </span>
        ))}
      </span>
      {error && <p role="alert" className="w-full text-sm text-err">{error}</p>}
    </div>
  )
}

/** `runsOn` 은 돌리는 에이전트의 자리(누르면 그 상세), `sharedWith` 는 한 연결을 나눠 쓰는 봇의 이름들, `url` 은 공개 주소이고 없으면 `command` 다. `home` 이 있으면 폴더는 원격 앱들이 함께 지나는 연결의 것이다 */
export default function PersonalConnectionInfo({ id, service, account = '', email = '', runsOn = null, sharedWith = [], url = '', command = '', roots = [], home = false, onChanged, onClose, children }) {
  const drop = async (root) => {
    if (home) await api.connect.updatePcHomeWorkspaces({ workspace_roots: roots.filter((one) => one.name !== root.name) })
    else {
      const doc = await api.connection(id)
      await api.putConnection(id, { ...doc, allow: { ...(doc.allow || {}), workspace_roots: (doc.allow?.workspace_roots || []).filter((one) => one?.name !== root.name) } })
    }
    await onChanged?.()
  }
  return (
    <Modal onClose={onClose} label="Connection details" size="md" padded portal className="max-h-[85vh] overflow-y-auto" boxTestId="personal-connection-info">
      <ModalHeader title="Connection details" onClose={onClose} />
      <div className="settings-group">
        <Row k="Service" v={service} testId="personal-agent-service" />
        <Row k="Account" testId="personal-agent-account" v={account ? <PrivateInline text={account} /> : null} />
        {email && <Row k="Nabla account" testId="personal-agent-nabla-account" v={<PrivateText value={email} wrap />} />}
        <Row k="Runs on" v={runsOn} />
        <Row k="Same access as" v={sharedWith.join(', ')} testId="personal-agent-same-access" />
        <Row k="Connection ID" mono v={id} testId="personal-agent-connection-id" />
        {url && <Row k="MCP URL" v={<CopyValue value={url} label="MCP URL" testId="personal-agent-mcp-url" />} />}
        {command && <Row k="MCP command" mono v={<CopyValue value={command} label="MCP command" testId="personal-agent-mcp-command" />} />}
        <Folders roots={roots} onRemove={drop} />
      </div>
      {children}
    </Modal>
  )
}
