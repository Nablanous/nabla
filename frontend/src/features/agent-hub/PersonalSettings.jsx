// 개인 에이전트의 설정 한 묶음(D813). 무엇을 쓸 수 있는지는 고르지 않는다 - 이 PC 의 에이전트 · 팀 · 프로젝트를 모두 쓴다. 남는 것은 일을 시작하기 전에 묻는가(D763), 파일을 고쳐도 되는가,
// 그리고 이 PC 의 연결이면 켜 둔 도구(`Tools` 창)다. 예전에 사람이 범위를 좁혀 둔 에이전트에만 그 범위가 한 줄로 서고, `Allow all` 이 한 번에 푼다.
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

/** `connection` 은 이 PC 의 연결 문서, `pcCaller` 는 PC Home 으로 온 원격 앱의 줄(둘 중 하나다). `home` 은 원격 앱들이 함께 지나는 연결, `limits` 는 좁혀 둔 범위(서버가 센 수)다 */
export default function PersonalSettings({ name, connection = null, pcCaller = null, home = null, limits = null, isCloud = false, access = null, onChanged, onTools }) {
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
