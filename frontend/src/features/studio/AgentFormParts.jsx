// Studio › Agents 의 폼이 쓰는 줄들(D769) - 고르기 · 모델 · 앱 · 스킬 · 도구. 하네스마다 무엇이 있는지는 agentForm.js · dshForm.js 가 정하고 여기는 그리기만 한다.
import { useState } from 'react'
import HarnessLogo from '../../components/HarnessLogo.jsx'
import Switch, { SwitchRow } from '../../components/Switch.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { IconChevronDown, IconX } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'
import { resolver } from '../../lib/agentLogos.js'
import { useLiveMcpServers, useLiveSkills } from '../../lib/liveData.js'
import { outerLabel } from '../../lib/privateText.js'
import { MAX_AGENT_SKILLS, reasonText, skillByFile, skillLabel } from '../../lib/skills.js'
import { AddItem, AddTile, BoardRow, EquipmentGroup, EquipmentItem, EquipmentTile } from '../agent-hub/Equipment.jsx'
import EquipPickerDialog from '../agent-hub/EquipPickerDialog.jsx'
import { serverItem } from '../agent-hub/equipment.js'
import { SkillPickerDialog } from '../repository/SkillAttach.jsx'
import { modelLabel } from './agentForm.js'
import { Checked, FieldRow } from './EditorParts.jsx'

export const HarnessFace = ({ id, size }) => <span className="inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}><HarnessLogo agentRef={id} agent={{ id, harness_id: id }} size={size} /></span>

/** 어느 하네스에서 도는가 - 새 에이전트면 하네스를 고르는 화면으로 돌아갈 수 있다 */
export function RunsOn({ harness, onChange = null }) {
  const name = <><HarnessFace id={harness.id} size={18} /><span className="truncate">{harness.name}</span></>
  return (
    <div className="settings-row" data-testid="agent-harness">
      <span className="settings-row-title">Runs on</span>
      {onChange
        ? <button type="button" className="input input-pick max-w-72 shrink" onClick={onChange} aria-label={`Runs on ${harness.name}`} title="Change where it runs" data-testid="agent-harness-change">{name}<IconChevronDown size={14} /></button>
        : <span className="flex min-w-0 items-center gap-2 text-sm text-ink">{name}</span>}
    </div>
  )
}

/** `options` 의 하나 - `{ value, label, disabled, title }` */
export function ChoiceField({ title, value, options, onChange, testId }) {
  return (
    <FieldRow title={title}>
      <select className="input" value={value} onChange={(event) => onChange(event.target.value)} data-testid={testId}>
        {options.map((one) => <option key={one.value} value={one.value} disabled={one.disabled} title={one.title}>{one.label}</option>)}
      </select>
    </FieldRow>
  )
}

/** `hint` - 입력칸의 툴팁, 그 밖의 것은 입력칸으로 간다 */
export function TextField({ title, value, onChange, problem = '', hint, testId, ...input }) {
  return (
    <FieldRow title={title}>
      <Checked problem={problem}><input className="input" autoComplete="off" title={hint} value={value} onChange={(event) => onChange(event.target.value)} data-testid={testId} {...input} /></Checked>
    </FieldRow>
  )
}

const OTHER = 'other:'
/** 모델 - 아는 이름에서 고르거나(`models`) 직접 적는다. 비우면 하네스의 기본이다 */
export function ModelField({ value, models, onChange, problem = '' }) {
  const [typing, setTyping] = useState(() => Boolean(value) && !models.includes(value))
  if (models.length && !typing) {
    return (
      <ChoiceField title="Model" value={value} testId="agent-model" onChange={(next) => (next === OTHER ? setTyping(true) : onChange(next))}
        options={[{ value: '', label: 'Default' }, ...models.map((name) => ({ value: name, label: modelLabel(name) })), { value: OTHER, label: 'Other…' }]} />
    )
  }
  return (
    <FieldRow title="Model">
      <span className="flex items-start gap-1">
        <span className="min-w-0 flex-1">
          <Checked problem={problem}>
            <input className="input" placeholder="Default" autoComplete="off" spellCheck={false} autoFocus={typing && !value} value={value} onChange={(event) => onChange(event.target.value)} data-testid="agent-model-name" />
          </Checked>
        </span>
        {models.length > 0 && <IconButton label="Choose from the list" icon={IconX} size="md" onClick={() => { setTyping(false); onChange('') }} />}
      </span>
    </FieldRow>
  )
}

/** 지식 파일 하나(페르소나 · 판정 기준) - 파일이 없으면 줄도 없다 */
export function FileField({ title, files, value, onChange, testId }) {
  if (!files.length && !value) return null
  const names = value && !files.includes(value) ? [...files, value] : files
  return <ChoiceField title={title} value={value || ''} testId={testId} onChange={(next) => onChange(next || null)} options={[{ value: '', label: 'None' }, ...names.map((file) => ({ value: file, label: file.replace(/\.md$/, '') }))]} />
}

export function SkillsRow({ files, onChange, onOpenSkills = null }) {
  const library = useLiveSkills(true)
  const [picking, setPicking] = useState(false)
  return (
    <>
      <EquipmentGroup title="Skills" onOpen={onOpenSkills} testId="agent-skills">
        {files.map((file) => {
          const skill = skillByFile(library.skills, file)
          const missing = library.skills !== null && !skill
          return (
            <EquipmentItem key={file} item={{ key: `skill:${file}`, name: skillLabel(skill, file), icon: 'skill' }} word={missing ? 'missing' : skill?.draft ? 'draft' : ''}
              title={missing ? 'Not in the skill library' : skill?.draft ? reasonText(skill.reasons[0]) : skill?.description} onRemove={() => onChange(files.filter((one) => one !== file))} />
          )
        })}
        {files.length < MAX_AGENT_SKILLS && <AddItem label="Add skill" onClick={() => setPicking(true)} aria-haspopup="dialog" data-testid="agent-skills-add" />}
      </EquipmentGroup>
      {picking && (
        <SkillPickerDialog attached={files} max={MAX_AGENT_SKILLS} onClose={() => setPicking(false)} onOpenSkills={onOpenSkills} onPick={(file) => { setPicking(false); onChange([...files, file]) }} />
      )}
    </>
  )
}

/** `servers` - 이 하네스에 붙일 수 있는 MCP 서버 `[{ id, enabled, secret_env }]` · `value` - 붙인 id 들 */
export function AppsRow({ servers, value, onChange, onManage = null }) {
  const library = useLiveMcpServers(true)
  const [picking, setPicking] = useState(false)
  const nameOf = (id) => outerLabel(library.rows?.find((row) => row.id === id)?.name || id, id)
  const rows = servers.map((server) => ({
    key: `mcp:${server.id}`, kind: 'mcp', id: server.id, name: nameOf(server.id), description: server.secret_env?.length ? 'Needs a key' : '', block: server.enabled === false ? 'Turned off' : null,
    text: `${server.id} ${nameOf(server.id)}`.toLowerCase(),
  }))
  return (
    <>
      <EquipmentGroup title="Apps" faces onOpen={onManage} testId="agent-apps">
        {value.map((id) => {
          const item = serverItem(`mcp:${id}`, id, nameOf(id), resolver.serverApp)
          return <EquipmentTile key={id} item={item} title={item.title} onRemove={() => onChange(value.filter((one) => one !== id))} />
        })}
        <AddTile label="Add app" onClick={() => setPicking(true)} aria-haspopup="dialog" data-testid="agent-apps-add" />
      </EquipmentGroup>
      {picking && (
        <EquipPickerDialog kind="mcp" library={{ rows, error: null }} rows={rows} attached={new Set(value.map((id) => `mcp:${id}`))} onClose={() => setPicking(false)} onMake={onManage}
          onPick={(row) => { setPicking(false); onChange([...value, row.id]) }} />
      )}
    </>
  )
}

/** 하네스가 가진 도구의 격자 - 줄의 꼴은 agentForm.js 의 `kitRows` 다. `onChange(설정에 얹을 조각)` */
export function Kit({ rows, onChange }) {
  return (
    <div className="kit">
      {rows.map((row) => (
        <label key={row.key} className="kit-row" data-tool={row.key} data-off={(row.options ? row.value === 'deny' || row.value === 'disabled' : !row.on) || undefined}
          title={row.locked || (row.title && row.title !== row.name ? row.title : undefined)}>
          {row.icon && <ToolIcon name={row.icon} />}
          <span className="kit-name">{row.name}</span>
          {row.options ? (
            <select className="input kit-select" aria-label={row.name} data-set={row.value && row.value !== 'default' ? '' : undefined} value={row.value} onChange={(event) => onChange(row.turn(event.target.value))}>
              {row.options.map((one) => <option key={one.value} value={one.value}>{one.label}</option>)}
            </select>
          ) : <Switch checked={row.on} disabled={Boolean(row.locked)} onChange={(next) => onChange(row.turn(next))} aria-label={row.name} />}
        </label>
      ))}
    </div>
  )
}

/** 켜고 끄는 설정 - 한 줄에 하나다. 줄의 꼴은 `Kit` 과 같다 */
export const SwitchRows = ({ rows, onChange }) => rows.map((row) => (
  <SwitchRow key={row.key} title={row.name} tip={row.locked || (row.title !== row.name ? row.title : undefined)} checked={row.on} disabled={Boolean(row.locked)} onChange={(next) => onChange(row.turn(next))} testId={`agent-${row.key}`} />
))

export const KitRow = ({ title = 'Tools', rows, onChange }) => (rows.length ? <BoardRow title={title} testId="agent-kit"><Kit rows={rows} onChange={onChange} /></BoardRow> : null)
