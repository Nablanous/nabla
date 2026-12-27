// 번들 하나의 상세(D179 · D769) - 무엇을 담았고 누가 쓰는가. 틀은 스킬 · 도구의 상세와 같고, 구성원은 장착판의 줄이라 누르면 그 글이 바로 아래에 열린다.
// 설치해야 붙일 수 있고, 설치한 번들은 스위치 하나로 켜고 끈다. 명령이나 주소를 싣는 번들은 설치하고 켜기 전에 그 선언을 그대로 보여 주고 확인받는다(BundleRiskDialog).
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame, { DetailStatus } from '../../components/DetailFrame.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import Switch from '../../components/Switch.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconDownload, IconPencil, IconTrash, IconUsers, IconX } from '../../components/icons.jsx'
import { Button, useAsk } from '../../components/ui/index.js'
import { bundleHolders, bundleReason, memberOf } from '../../lib/bundleMembers.js'
import { useLiveTeams } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { BoardRow, EquipmentGroup, EquipmentItem } from '../agent-hub/Equipment.jsx'
import { FieldRow } from '../studio/EditorParts.jsx'
import Fact from '../studio/Fact.jsx'
import SecretKey from '../studio/SecretKey.jsx'
import { commandLine } from '../studio/library.js'
import { heldByTeams, lossHint, reloadHolders, setOnAgent } from './attach.js'
import AttachmentTarget from './AttachmentTarget.jsx'
import BundleRiskDialog from './BundleRiskDialog.jsx'
import Holders from './Holders.jsx'
import MemberText from './MemberText.jsx'

const DOING = { install: 'install the bundle', enable: 'turn on the bundle', disable: 'turn off the bundle', uninstall: 'uninstall the bundle', delete: 'delete the bundle', share: 'share the bundle' }
const BUDGET = 24000

/** 번들의 이동 파일을 받는다 */
async function download(row) {
  const url = URL.createObjectURL(await api.downloadRepositoryBundle(row.id, row.base_version))
  const link = document.createElement('a')
  const slug = String(row.display_name || row.id).toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
  link.href = url
  link.download = `${slug || row.id}.nabla-bundle.zip`
  link.click()
  URL.revokeObjectURL(url)
}

/** 구성원의 묶음 - 누른 줄 아래에 그 글이 열린다. `focus` 는 처음부터 펼쳐 둔 구성원이다 */
function Members({ title, members, focus, testId }) {
  const [open, setOpen] = useState(() => (focus && members.some((member) => member.path === focus) ? focus : null))
  const panel = useRef(null)
  // 펼친 글이 상세의 화면 밖이면 그 칸만 움직인다(scrollIntoView 는 숨긴 조상까지 밀어 틀이 움직인다)
  useEffect(() => {
    const box = panel.current?.closest('.detail')
    if (!box) return
    const seen = box.getBoundingClientRect()
    const at = panel.current.getBoundingClientRect()
    if (at.top < seen.top || at.bottom > seen.bottom) box.scrollTop += at.top - seen.top - 160
  }, [])
  if (!members.length) return null
  return (
    <EquipmentGroup title={title} testId={testId}>
      {members.map((member) => (
        <div key={member.path} className="contents">
          <EquipmentItem item={{ key: member.path, id: member.path, name: member.title, icon: member.kind }} title={member.description || undefined}
            onClick={() => setOpen(open === member.path ? null : member.path)} aria-expanded={open === member.path} data-testid="bundle-detail-member" data-member={member.path} />
          {open === member.path && <div ref={panel} className="equip-panel py-3!" data-testid="bundle-member-text"><MemberText member={member} /></div>}
        </div>
      ))}
    </EquipmentGroup>
  )
}

// 값이 빠진 서버는 여기 없다 - 바로 아래의 비밀 값 줄이 무엇이 빠졌는지 말한다
const STATE = { configured: { tone: 'ok', word: 'Ready' }, off: { tone: 'unknown', word: 'Off' } }

/** 번들이 싣는 MCP 서버 하나 - 무엇을 띄우는지는 늘 보이고, 비밀 값의 칸은 설치한 뒤에 선다(그때 키링의 자리가 생긴다) */
function Server({ name, spec, connection, installed, onKeySaved }) {
  const status = connection?.status
  return (
    <div className="flex flex-col gap-1.5" data-server={name}>
      <div className="flex min-h-7 items-center gap-2">
        <ToolIcon name="mcp" className="text-mut" />
        <span className="min-w-0 flex-1 truncate text-sm text-ink">{name}</span>
        {installed && STATE[status] && <DetailStatus {...STATE[status]} data-testid="bundle-server-state" />}
      </div>
      <dl><Fact name={spec.transport === 'http' ? 'Address' : 'Command'}><PrivateInline text={(spec.transport === 'http' ? spec.url : commandLine(spec)) || ''} /></Fact></dl>
      {installed && (connection?.secrets || []).map((secret) => <SecretKey key={secret.env} secret={secret} onSaved={onKeySaved} />)}
    </div>
  )
}

/** `openMember` - 처음부터 펼쳐 보일 구성원의 경로(`skills/x.md` 꼴, D611) */
export default function BundleDetail({ row, roster, openMember = null, onEdit, onChanged, onDeleted, onBack = null }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [review, setReview] = useState(null)      // 확인을 기다리는 동작 - install · enable
  const [budget, setBudget] = useState(String(row.config?.skill_budget_chars ?? row.manifest?.config?.skill_budget_chars ?? BUDGET))
  const { askConfirm, askEl } = useAsk()
  const teams = useLiveTeams(false)
  const name = row.display_name || row.id
  const manifest = row.manifest || {}
  const members = (paths) => (paths || []).map((path) => memberOf(path, row.members?.[path.replace(/^\.\//, '')]))
  const servers = Object.entries(manifest.mcpServers || {})
  const holders = bundleHolders(row.references)
  const reasons = (row.reasons || []).map((reason) => bundleReason(reason, row.members))
  const focus = openMember ? String(openMember).replace(/^\.\//, '') : null

  const run = async (action, hash = null) => {
    setBusy(true); setError('')
    const body = { base_version: row.base_version, ...(hash ? { confirmed_mcp_hash: hash } : {}) }
    try {
      if (action === 'install') await api.installRepositoryBundle(row.id, { ...body, config: { skill_budget_chars: Number(budget) } })
      else if (action === 'enable' || action === 'disable') await api.enableRepositoryBundle(row.id, { ...body, installation_version: row.installation_version, enabled: action === 'enable' })
      else if (action === 'share') await download(row)
      else {
        for (const id of holders.agents) await setOnAgent(id, 'repository_bundles', row.id, false)
        if (action === 'uninstall') await api.uninstallRepositoryBundle(row.id, row)
        else await api.deleteRepositoryBundle(row.id, row.base_version)
        await reloadHolders('repository_bundles')
        if (action === 'delete') { onDeleted(); return }
      }
      await onChanged()
    } catch (err) { setError(studioError(err, { doing: DOING[action] })) } finally { setBusy(false) }
  }
  const act = (action) => { if (servers.length) setReview(action); else run(action) }
  // 걷기 - 에이전트에게서는 여기서 함께 떼고, 팀이 쓰는 번들은 팀 문서를 고치는 일이라 어디서 떼는지 말한다
  const remove = async (action) => {
    if (holders.teams.length) { setError(heldByTeams(holders.teams, teams.rows)); return }
    const word = action === 'delete' ? 'Delete' : 'Uninstall'
    if (await askConfirm(`${word} ${name}?`, { hint: holders.agents.length || action === 'delete' ? lossHint(holders.agents.length, 'bundle') : '', confirmLabel: word, danger: true })) run(action)
  }

  const internal = row.visibility !== 'public'
  const ready = row.installed && !row.draft
  const menu = [
    { id: 'team', label: 'Add to a team member…', icon: IconUsers, disabled: !ready || busy, title: ready ? undefined : row.draft ? 'Finish the draft first' : 'Install it first', testId: 'bundle-add-team', onSelect: () => setAdding(true) },
    { id: 'share', label: 'Share as a file', icon: IconDownload, disabled: internal || row.draft || busy, title: internal ? "It has a part you kept internal" : row.draft ? 'Finish the draft first' : undefined, testId: 'bundle-share', onSelect: () => run('share') },
    row.installed
      ? { id: 'uninstall', label: 'Uninstall', icon: IconX, danger: true, disabled: busy, testId: 'bundle-uninstall', onSelect: () => remove('uninstall') }
      : { id: 'delete', label: 'Delete', icon: IconTrash, danger: true, disabled: busy, testId: 'bundle-delete', onSelect: () => remove('delete') },
  ]
  return (
    <DetailFrame testId="bundle-detail" data-bundle={row.id} titleAs="h2" title={name} outerTitle={name} blurb={manifest.description} onBack={onBack} backLabel="Back to the list"
      mark="bundle" off={row.installed && !row.enabled}
      status={(
        <>
          {row.draft && <DetailStatus tone="warn" word="Draft" title={reasons.join('\n')} data-testid="bundle-draft" />}
          {row.draft && reasons[0] && <span>{reasons[0]}</span>}
          <span>Version {manifest.version}</span>
          {!row.installed && <span>Not installed</span>}
          {internal && <span title="People you share this Nabla with don't see it">Internal</span>}
        </>
      )}
      actions={(
        <>
          {row.installed
            ? <Switch checked={!!row.enabled} disabled={busy} onChange={() => (row.enabled ? run('disable') : act('enable'))} aria-label={`${row.enabled ? 'Turn off' : 'Turn on'} ${name}`} title={row.enabled ? 'Turn off' : 'Turn on'} testId="bundle-toggle" />
            : <Button variant="primary" busy={busy} disabled={row.draft} title={row.draft ? 'Finish the draft first' : undefined} onClick={() => act('install')} data-testid="bundle-install">Install</Button>}
          <Button icon={IconPencil} onClick={onEdit} disabled={busy}>Edit</Button>
          <MoreButton items={menu} label="More actions for this bundle" testId="bundle-detail-more" />
        </>
      )}>
      <StudioError error={error} surface="card" />
      <div className="settings-group">
        <Holders field="repository_bundles" value={row.id} roster={roster} agents={holders.agents} teams={holders.teams} onChanged={onChanged}
          block={ready ? '' : row.draft ? 'Finish the draft to add it to an agent' : 'Install it to add it to an agent'} />
        <Members title="Skills" members={members(manifest.skills)} focus={focus} testId="bundle-skills" />
        <Members title="Evals" members={members(manifest.evals)} focus={focus} testId="bundle-evals" />
        {servers.length > 0 && (
          <BoardRow title="MCP" text testId="bundle-servers">
            {servers.map(([key, spec]) => (
              <Server key={key} name={key} spec={spec} connection={(row.connections || []).find((item) => item.name === key)} installed={!!row.installed} onKeySaved={onChanged} />
            ))}
          </BoardRow>
        )}
      </div>
      <CollapsibleGroup title="Advanced" testId="bundle-advanced">
        {!row.installed && (
          <FieldRow title="Context budget">
            <input className="input" type="number" min={256} max={BUDGET} aria-label="Context budget" title="The most characters its skills add to a run" value={budget} onChange={(event) => setBudget(event.target.value)} />
          </FieldRow>
        )}
        <dl className="library-facts">
          <Fact name="Bundle ID">{row.id}</Fact>
          <Fact name="Revision" plain>{row.base_version}</Fact>
          {row.installed && <Fact name="Context budget" plain>{Number(row.config?.skill_budget_chars ?? manifest.config?.skill_budget_chars ?? BUDGET).toLocaleString('en-US')} characters</Fact>}
          {manifest.tags?.length > 0 && <Fact name="Tags" plain>{manifest.tags.join(', ')}</Fact>}
        </dl>
      </CollapsibleGroup>
      {adding && <AttachmentTarget field="repository_bundles" value={row.id} title={name} onAdded={onChanged} onClose={() => setAdding(false)} />}
      {review && <BundleRiskDialog row={row} action={review} onDone={(yes) => { const action = review; setReview(null); if (yes) run(action, row.mcp_hash) }} />}
      {askEl}
    </DetailFrame>
  )
}
