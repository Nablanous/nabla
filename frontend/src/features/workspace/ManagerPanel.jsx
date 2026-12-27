// 이 프로젝트를 맡은 개인 에이전트(D813) - 방의 머리에 서는 얼굴(`ManagerButton`)과 누르면 오른쪽에 서는 칸이다.
//   · 채울 양식은 없다. 사람이 제 비서에게 말하면(`askText`) 비서가 맡는다고 적고 제 일정에 넣는다. 맡은 비서가 없으면 칸은 그 말 한 줄이다.
//   · 맡은 비서가 있으면 목표와 주기, 내가 남긴 말이 서고 바닥의 입력칸이 말을 남긴다. 목표를 바꾸는 것도 말이다. 단추는 멈추기와 놓기, 그리고 아직 읽기만 하는 비서에게 고치기를 여는 것뿐이다.
//   · 보고는 방의 흐름에 선다 - 여기서 되풀이하지 않는다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import IconButton from '../../components/IconButton.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import StateWord from '../../components/StateWord.jsx'
import Switch from '../../components/Switch.jsx'
import SenderFace from '../../components/inbox/SenderFace.jsx'
import { IconBot, IconCheck, IconCopy, IconPause, IconPlay } from '../../components/icons.jsx'
import Button from '../../components/ui/Button.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { saveCanEdit } from '../../lib/assistantAccess.js'
import { errorText } from '../../lib/errorText.js'
import { relTime } from '../../lib/format.js'
import { refreshProjects, useLivePersonalAgents } from '../../lib/liveData.js'
import { openProviders } from '../../lib/projectNav.js'
import { resolveThreadsToggle, threadsQuestion } from '../../lib/terminalScope.js'
import { PersonalFace } from '../agent-hub/PersonalLogo.jsx'
import { personalList, shownPersonal } from '../agent-hub/personalServices.js'
import { usePersonalConnections } from '../agent-hub/usePersonalConnections.js'
import MessageBox from './MessageBox.jsx'
import RoomPanel from './RoomPanel.jsx'
import { useDraft } from './drafts.js'
import { askText, cadenceText, managerState, managing, untilText } from './managerModel.js'

const NOTE_MAX = 2000
const NOTES_SHOWN = 3
const FACES_SHOWN = 6

const Face = ({ of: { service, name }, size }) => <SenderFace agent={{ service }} name={name} size={size} />

/** 머리의 얼굴 - 맡은 비서가 없으면 아이콘이다. 멈춤은 머리의 낱말이 이미 말하므로 여기서는 손볼 것만 말한다 */
export function ManagerButton({ manager, onOpen }) {
  if (!manager) return <IconButton label="Manager" icon={IconBot} size="md" onClick={onOpen} data-testid="room-manager" />
  const { assistant } = manager
  const state = manager.paused ? null : managerState(manager)
  return (
    <Button onClick={onOpen} title="Manager" aria-label={`Manager: ${[assistant.name, state?.label].filter(Boolean).join(', ')}`} data-testid="room-manager">
      <Face of={assistant} size={20} />
      <span className="max-w-40 truncate max-md:hidden">{assistant.name}</span>
      {state && <StateWord tone={state.tone} className="max-md:hidden" data-testid="room-manager-state">{state.label}</StateWord>}
    </Button>
  )
}

/** 비서에게 하는 말(`askText`)의 복사 - 개인 에이전트의 상세도 쓴다. `name` 은 프로젝트의 이름이다 */
export function CopyAsk({ name }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => { if (!copied) return undefined; const timer = setTimeout(() => setCopied(false), 1500); return () => clearTimeout(timer) }, [copied])
  return <IconButton label={copied ? 'Copied' : 'Copy'} icon={copied ? IconCheck : IconCopy} onClick={() => navigator.clipboard?.writeText(askText(name)).then(() => setCopied(true), () => {})} data-testid="manager-ask-copy" />
}

const AskLine = ({ name }) => (
  <div className="settings-row" data-testid="manager-ask"><span className="settings-row-title min-w-0 break-words select-all">{askText(name)}</span><CopyAsk name={name} /></div>
)

/** Coding threads 가 꺼진 비서 하나 - 켜면 맡을 수 있다 */
function SwitchedOff({ entry, busy, onTurnOn }) {
  const { name } = entry.card
  return (
    <div className="settings-row" data-testid="manager-threads-off">
      <span className="room-panel-who min-w-0 flex-1 text-sm"><PersonalFace entry={entry} size={20} /><span className="truncate">{name}</span></span>
      <Switch checked={false} disabled={busy} onChange={() => onTurnOn(entry)} aria-label={`Coding threads for ${name}`} />
    </div>
  )
}

/** 맡은 비서가 없을 때 - 맡을 수 있는 비서의 얼굴과 할 말 한 줄. 붙은 비서가 없으면 Providers 로 간다 */
function Ask({ project, active }) {
  const personal = useLivePersonalAgents(active)
  const live = usePersonalConnections(active)
  const { askConfirm, askEl } = useAsk()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  if (!live.loaded) return <SkeletonLines rows={3} label="Loading your personal agents" />
  if (!live.connections && !live.pcHomeCallers.length) return <ErrorState title="Couldn't load your personal agents" onRetry={live.refresh} testId="manager-panel-error" />
  const all = shownPersonal(personalList(personal.rows, live, Array.isArray(personal.rows) && !personal.error))
  const by = (kind) => all.filter((entry) => managing(entry, live.connections) === kind)
  const [ready, off] = [by('ready'), by('off')]
  const turnOn = async (entry) => {
    const { title, hint } = threadsQuestion(entry.card.name)
    if (!(await askConfirm(title, { hint, confirmLabel: 'Allow threads', danger: true }))) return
    setBusy(true); setProblem(null)
    try {
      const { skip, doc } = resolveThreadsToggle(await api.connection(entry.key), true)
      if (!skip) await api.putConnection(entry.key, doc)
      await live.refresh()
    } catch (e) { setProblem(errorText(e, { doing: 'turn on coding threads' })) } finally { setBusy(false) }
  }
  if (!ready.length && !off.length) {
    return <EmptyState className="h-full" icon={IconBot} title="No personal agents yet" testId="manager-nobody" action={<Button variant="primary" onClick={openProviders} data-testid="manager-providers">Providers</Button>} />
  }
  return (
    <div className="room-ask" data-testid="manager-ask-box">
      {ready.length > 0 && (
        <>
          <ul className="room-ask-faces" aria-label="Personal agents">
            {ready.slice(0, FACES_SHOWN).map((entry) => <li key={entry.key} title={entry.card.name}><PersonalFace entry={entry} size={36} /><span className="sr-only">{entry.card.name}</span></li>)}
          </ul>
          <p className="text-base font-medium text-ink">Tell {ready.length === 1 ? ready[0].card.name : 'any of them'}</p>
          <div className="settings-group w-full text-left"><AskLine name={project.name} /></div>
        </>
      )}
      {!ready.length && (
        <>
          <p className="text-base font-medium text-ink">Turn on coding threads</p>
          <div className="settings-group w-full text-left">{off.map((entry) => <SwitchedOff key={entry.key} entry={entry} busy={busy} onTurnOn={turnOn} />)}</div>
        </>
      )}
      {problem && <ErrorState className="w-full text-left" title={problem.line} detail={problem.detail} testId="manager-panel-error" />}
      {askEl}
    </div>
  )
}

const Fact = ({ label, children, testId }) => <div data-testid={testId}><dt>{label}</dt><dd className="break-words text-sm text-ink">{children}</dd></div>

/** 남긴 말의 마지막 몇 개 - 비서가 아직 읽지 않은 것은 그렇게 적는다 */
function Notes({ notes }) {
  if (!notes.length) return null
  return (
    <ul className="room-turns mt-6" aria-label="Your messages" data-testid="manager-notes">
      {notes.slice(-NOTES_SHOWN).map((note) => (
        <li key={`${note.at}:${note.text}`} className="room-turn">
          <p className="room-asked">{note.text}</p>
          <span className="room-turn-meta self-end"><time dateTime={note.at} title={new Date(note.at).toLocaleString()}>{relTime(note.at)}</time>{!note.read && ' · Not read yet'}</span>
        </li>
      ))}
    </ul>
  )
}

function Managed({ project, manager, active, onChanged, onClose }) {
  const { assistant, report } = manager
  const [busy, setBusy] = useState('')                  // '' | 'pause' | 'remove' | 'edits' | 'note'
  const [problem, setProblem] = useState(null)
  const [text, setText] = useDraft(`manager:${manager.project_id}`)
  const [sent, setSent] = useState(false)
  const { askConfirm, askEl } = useAsk()
  const act = async (what, doing, work) => {
    setBusy(what); setProblem(null)
    try { await work(); return true } catch (e) { setProblem(errorText(e, { doing })); return false } finally { setBusy(''); onChanged() }
  }
  const pause = () => act('pause', manager.paused ? 'resume the work' : 'pause the work', () => api.updateProject(manager.project_id, { autonomy: { paused: !manager.paused } }).then(() => refreshProjects(true)))
  const allowEdits = () => act('edits', 'allow edits', () => saveCanEdit(api, { [assistant.kind]: assistant.id }, true))
  const remove = async () => {
    const sure = await askConfirm(`Remove ${assistant.name} as manager?`, { hint: 'Its reports and threads stay.', confirmLabel: 'Remove', danger: true })
    if (sure) await act('remove', 'remove the manager', () => api.removeProjectManager(manager.project_id))
  }
  const send = async () => {
    if (await act('note', 'send this', () => api.noteProjectManager(manager.project_id, text.trim()))) { setText(''); setSent(true) }
  }
  const state = managerState(manager)
  const again = !assistant.connected || report.late
  const long = text.length > NOTE_MAX
  return (
    <>
      <RoomPanel title="Manager" active={active} onClose={onClose} testId="manager-panel"
        sub={(
          <>
            <span className="room-panel-who"><Face of={assistant} size={20} />{assistant.name}</span>
            {state && <StateWord tone={state.tone} data-testid="manager-state">{state.label}</StateWord>}
            <span title={manager.last_check_at ? new Date(manager.last_check_at).toLocaleString() : undefined} data-testid="manager-checked">{manager.last_check_at ? `Checked ${relTime(manager.last_check_at)}` : 'Not checked yet'}</span>
          </>
        )}
        actions={(
          <>
            <Button size="sm" icon={manager.paused ? IconPlay : IconPause} disabled={!!busy} onClick={pause} data-testid="manager-pause">{manager.paused ? 'Resume' : 'Pause'}</Button>
            <Button size="sm" disabled={!!busy} onClick={remove} data-testid="manager-remove">Remove</Button>
          </>
        )}
        foot={(
          <MessageBox label={`Message to ${assistant.name}`} placeholder={`Tell ${assistant.name}`} value={text} busy={busy === 'note'} ready={!long && !busy} testId="manager-note"
            onChange={(value) => { setText(value); setSent(false) }} onSend={send}
            note={long ? <span role="alert" className="text-xs text-err">Keep it under {NOTE_MAX.toLocaleString('en-US')} characters</span>
              : sent ? <span role="status" className="text-xs text-mut" data-testid="manager-note-sent">{assistant.name} reads it at its next check</span> : null} />
        )}>
        {problem && <ErrorState className="mb-4" title={problem.line} detail={problem.detail} testId="manager-panel-error" />}
        {again && (
          <div className="mb-5" data-testid="manager-again">
            <p className="mb-2 text-sm text-ink">Tell {assistant.name} again</p>
            <div className="settings-group"><AskLine name={project.name} /></div>
          </div>
        )}
        <dl className="session-fields">
          <Fact label="Goal" testId="manager-goal"><span className="whitespace-pre-wrap">{manager.goal}</span></Fact>
          <Fact label="Checks">{cadenceText(manager.check)}</Fact>
          <Fact label="Reports" testId="manager-reports">{cadenceText(report.every, report.at)}
            {!manager.paused && !report.late && report.due_at && <span className="text-dim" title={new Date(report.due_at).toLocaleString()}> · next {untilText(report.due_at)}</span>}
          </Fact>
          {!assistant.edits && (
            <Fact label="Files" testId="manager-files">
              <span className="flex items-center justify-between gap-2">Read only<Button size="sm" disabled={!!busy} onClick={allowEdits} data-testid="manager-allow-edits">Allow edits</Button></span>
            </Fact>
          )}
        </dl>
        <Notes notes={manager.notes} />
      </RoomPanel>
      {askEl}
    </>
  )
}

/** `manager` 가 null 이면 아직 맡은 비서가 없다. `onChanged()` 는 멈추거나 놓거나 말을 남긴 뒤 다시 읽는다 */
export default function ManagerPanel({ project, manager, active = true, onChanged, onClose }) {
  if (manager) return <Managed project={project} manager={manager} active={active} onChanged={onChanged} onClose={onClose} />
  return <RoomPanel title="Manager" active={active} onClose={onClose} testId="manager-panel"><Ask project={project} active={active} /></RoomPanel>
}
