// 비서는 Access 한 줄에서 고른다. 비서가 아닌 연결은 이 PC 의 앱 설정을 그대로 둔다(D929).
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import { IconChevronRight } from '../../components/icons.jsx'
import Button from '../../components/ui/Button.jsx'
import { allowAll, canEditFiles, limitsText, saveCanEdit } from '../../lib/assistantAccess.js'
import { DONT_ASK, START_CHOICES, dontAskQuestion, saveStartMode, startChoices, startMode } from '../../lib/assistantStart.js'
import { fmtClock } from '../../lib/format.js'
import { capabilitiesOf } from './personalCapabilities.js'
import { ACCESS_NOTICE, ASK_NOTICE, chooseAccess } from './AssistantAccess.jsx'
import { useSave } from './useSave.js'

const FOR = [[24, '24 hours'], [168, '7 days']]        // 그동안만 묻지 않는다

/** 일을 시작하기 전에 묻는가 - 묻지 않기의 기한도 같은 자리에서 고른다. `onChoose(고른 값, 시간)` */
function StartRow({ connection, start, until, busy, onChoose }) {
  const mode = startMode(connection, start)
  const timed = mode === DONT_ASK && until
  return (
    <label className="settings-row" data-testid="personal-agent-start">
      <span className="settings-row-title">Before starting work</span>
      <select className="input w-auto" value={timed ? 'until' : mode} disabled={busy} title={START_CHOICES[mode].title} data-testid="personal-start"
        onChange={(event) => { const [next, hours] = event.target.value.split(':'); if (next !== 'until') onChoose(next, hours ? Number(hours) : null) }}>
        {startChoices(connection, start).map((id) => <option key={id} value={id}>{START_CHOICES[id].label}</option>)}
        {timed && <option value="until">{`Don't ask until ${fmtClock(until)}`}</option>}
        {FOR.map(([hours, word]) => <option key={hours} value={`${DONT_ASK}:${hours}`}>{`Don't ask for ${word}`}</option>)}
      </select>
    </label>
  )
}

export default function PersonalSettings(props) {
  const { connection, pcCaller } = props
  if (!pcCaller && (!connection || connection.revoked_at)) return null
  if (!pcCaller && (connection.kind !== 'personal' || connection.personal_assistant === false)) return <ConnectionSettings {...props} />
  return <AccessRow {...props} />
}

function AccessRow({ name, connection, pcCaller, onChanged }) {
  const { busy, error, save } = useSave(onChanged)
  const { askConfirm, askEl } = useAsk()
  const doc = pcCaller || connection
  const start = startMode(connection, { caller: pcCaller })
  const legacy = !['full', 'ask'].includes(doc.assistant_access)
  const full = doc.assistant_access === 'full' && start === DONT_ASK
  const until = full && doc.full_access_expires_at
  const value = legacy ? 'legacy' : until ? 'until' : full ? 'full' : 'ask'
  const choose = async (option) => {
    const [access, hours] = option.split(':')
    if (access === 'full' && !full && !(await askConfirm('Give ' + name + ' full access?', {
      hint: ACCESS_NOTICE, confirmLabel: 'Give full access', danger: true,
    }))) return
    if (access === 'ask' && legacy && !(await askConfirm('Change ' + name + ' to Ask first?', {
      hint: ASK_NOTICE, confirmLabel: 'Use Ask first', danger: true,
    }))) return
    const target = (pcCaller ? 'remote:' : 'local:') + doc.id
    await save('access', 'save the change', () => chooseAccess({ target, access, hours: hours ? Number(hours) : null }))
  }
  return (
    <div className="settings-group" data-testid="personal-agent-settings">
      {error && <p role="alert" className="settings-row text-sm text-err" data-testid="personal-agent-settings-error"><PrivateInline text={error} /></p>}
      <label className="settings-row flex-wrap" data-testid="personal-agent-start">
        <span className="settings-row-title">Access</span>
        <select className="input w-auto max-w-full" value={value} disabled={!!busy || Boolean(connection?.tenant)} data-testid="personal-start"
          title={connection?.tenant ? 'Choose access when signing in' : full ? ACCESS_NOTICE : ASK_NOTICE} onChange={(event) => choose(event.target.value)}>
          {value === 'legacy' && <option value="legacy" disabled>{START_CHOICES[start].label} (limited)</option>}
          <option value="ask">Ask first</option>
          <option value="full">Full access</option>
          {until && <option value="until" disabled>Full access until {fmtClock(until)}</option>}
          {FOR.map(([hours, word]) => <option key={hours} value={'full:' + hours}>Full access for {word}</option>)}
        </select>
        {value === 'ask' && <span className="basis-full text-xs text-mut">After you say yes in chat, it can edit files and run commands on this PC for that job without asking again.</span>}
      </label>
      {askEl}
    </div>
  )
}

/** 일반 연결은 다음 판에서 바꾼다. */
function ConnectionSettings({ name, connection = null, pcCaller = null, home = null, limits = null, isCloud = false, access = null, onChanged, onTools }) {
  const { busy, error, save } = useSave(onChanged)
  const { askConfirm, askEl } = useAsk()
  if (!pcCaller && (!connection || connection.revoked_at)) return null
  const who = pcCaller ? { caller: pcCaller.id } : { connection: connection.id }
  const start = { caller: pcCaller, isCloud }
  const choose = async (next, hours) => {
    if (next === DONT_ASK && startMode(connection, start) !== DONT_ASK) {
      const { title, hint, confirmLabel } = dontAskQuestion(name)
      if (!(await askConfirm(title, { hint, confirmLabel, danger: true }))) return
    }
    await save('start', 'save the change', () => saveStartMode(api, connection, next, { ...start, hours }))
  }
  const narrow = limitsText(limits)
  const tools = pcCaller ? [] : capabilitiesOf(connection, isCloud, access)
  return (
    <div className="settings-group" data-testid="personal-agent-settings">
      {error && <p role="alert" className="settings-row text-sm text-err" data-testid="personal-agent-settings-error"><PrivateInline text={error} /></p>}
      {(pcCaller || connection.kind !== 'service') && <StartRow connection={connection} start={start} until={(pcCaller || connection).full_access_expires_at || ''} busy={!!busy} onChoose={choose} />}
      <SwitchRow title="Edit files" checked={canEditFiles({ caller: pcCaller, connection, home })} disabled={!!busy} testId="personal-can-edit"
        onChange={(on) => save('edits', 'save the change', () => saveCanEdit(api, who, on))} />
      {narrow && (
        <div className="settings-row" data-testid="personal-agent-limits">
          <span className="settings-row-title">Access</span>
          <span className="flex min-w-0 items-center gap-2 text-sm text-mut"><span className="min-w-0">{narrow}</span>
            <Button size="sm" className="-mr-2" disabled={!!busy} onClick={() => save('all', 'save the change', () => allowAll(api, who))} data-testid="personal-allow-all">Allow all</Button>
          </span>
        </div>
      )}
      {tools.length > 0 && (
        <button type="button" className="settings-row settings-summary" onClick={onTools} data-testid="personal-agent-tools">
          <span className="settings-row-title">Tools</span>
          <span className="flex items-center gap-1 text-sm text-mut">{tools.filter((cap) => connection.can?.[cap.key] === true).length} on<IconChevronRight size={14} className="settings-chevron" /></span>
        </button>
      )}
      {askEl}
    </div>
  )
}
