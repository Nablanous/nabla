// 에이전트 handoff 카드 — 요청자(Del · run 의 오케스트레이터)가 일을 Agent Hub 의 다른 에이전트에게 넘기자고 청한 기록 하나를 사람 앞에 둔다. 자리는 Inbox 다(D654).
//
//   · 사람의 결정은 둘이다: Approve(주) · Cancel(부). Approve 가 곧 실행이다 — 서버가 브라우저 세션을 확인한 뒤 그 에이전트를 터미널로 띄우고(`/api/agent-handoffs/{id}/approve`),
//     카드가 Chat 탭의 pane 트리에 그 터미널 칸을 놓은 뒤 그리로 간다(features/terminals, `onReveal` - 엔진 페이지 안의 Inbox 에서는 맨 위 셸의 pane 트리다,
//     terminalOpener.js · D660 5). 세션이 없으면 서버가 403 `needs: "session"` 을 내고 api.js 가 잠금 해제를 연다.
//   · 에이전트가 쓴 사유 · 과제는 바깥 글이다 — 글로만 그린다(마크다운 · 링크 없음). 카드에 보인 과제가 그대로 터미널에 간다.
//   · 폴더는 사람이 정한다: 요청자의 제안 → 새 스크래치 폴더 순으로 채우고 `Change` 로 바꾼다(서버가 git 작업 트리인지 다시 잰다).
//   · 근거(벤치마크 · Nabla 실측 · 순위 · 자기 지침 · 스킬)는 라우터가 만들 때 적은 기록이다. 승인 우회(`bypass`)는 굵은 경고 글로 보이고, 그 카드는 누르기 전까지
//     과제를 접지 않는다(긴 과제의 뒤쪽에 묻힌 지시를 보지 못한 채 승인하지 않게).
//   · 결정할 수 있는 동안은 시작 승인 창과 같은 조건 블록("Start this task with these settings?")이 선다 - 에이전트(특화 에이전트면 그 기반) · 모델 · 강도와
//     이 카드의 폴더 · 승인 줄. 터미널은 그 CLI 의 기본 모델 · 강도로 열린다.
//   · 대화 칸(`surface: chat`, D604)을 여는 요청은 승인하지 않는다 - 그 칸(side chat)은 Nabla 의 Chat 화면과 함께(D654), 서버의 칸과 중계는 D651 3단계에 걷었다.
//     카드는 그렇게 말하고 Cancel 만 내며, 이미 열렸던 칸은 끝난 것으로 보인다.
// 시험용 id: `handoff-card`(data-handoff · data-stage) · `-title` · `-from` · `-run` · `-reason` · `-evidence` · `-task` · `-task-toggle` · `-conditions-title` · `-folder` ·
// `-folder-change` · `-mode` · `-approve` · `-cancel` · `-show` · `-status` · `-error` · `-side-chat`, 조건 블록의 `start-*`(components/inbox/StartConditions.jsx).
import { useContext, useEffect, useMemo, useRef, useState } from 'react'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import FolderPicker from '../../components/FolderPicker.jsx'
import ErrorNote from '../../components/inbox/ErrorNote.jsx'
import StartConditions from '../../components/inbox/StartConditions.jsx'
import Notice from '../../components/Notice.jsx'
import { errorText } from '../../lib/errorText.js'
import { humanizeId } from '../../lib/format.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { handoffConditions } from '../../lib/startApproval.js'
import { TerminalOpener } from '../terminals/terminalOpener.js'
import { approveBody, evidenceChips, folderWord, opensSideChat, requesterName, stageOf, titleOf } from './handoffModel.js'
import { approveHandoff, cancelHandoff } from './handoffActions.js'

const TASK_LINES = 4

export default function HandoffCard({ row, now = Date.now(), onOpenRun = null, onReveal = null }) {
  const { roster, models } = useLiveRegistry()
  // 터미널 칸을 여는 길 - 이 창의 pane 트리, 엔진 페이지 안의 화면에서는 맨 위 셸(features/terminals/terminalOpener.js)
  const terminals = useContext(TerminalOpener)
  const agents = useMemo(() => roster || [], [roster])
  const agent = useMemo(() => agents.find((a) => a.id === row.target) || null, [agents, row.target])
  const nameOf = (id) => agents.find((a) => a.id === id)?.name || humanizeId(id)
  const name = agent?.name || humanizeId(row.target)
  const stage = stageOf(row, now)
  const [picked, setPicked] = useState(null)      // null — 기본(제안), '' — 새 스크래치 폴더
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [moreTask, setMoreTask] = useState(false)
  const statusRef = useRef(null)
  const acted = useRef(false)
  const lastStage = useRef(stage)
  // 사람의 동작 뒤에 단계가 바뀌면 누른 단추가 사라지므로 새 상태 줄이 초점을 받는다(키보드 · 화면 낭독기 사용자가 자리를 잃지 않게)
  useEffect(() => {
    if (lastStage.current === stage) return
    lastStage.current = stage
    if (acted.current && statusRef.current) statusRef.current.focus({ preventScroll: true })
  }, [stage])

  const decidable = stage === 'pending' || stage === 'failed'
  const sideChat = opensSideChat(row)
  const approvable = decidable && !sideChat
  const fromRun = row.originKind === 'run'
  const folder = picked ?? (row.cwdUsed || row.cwd || '')
  const from = requesterName(row, nameOf)
  const evidence = evidenceChips(row.route)
  const conditions = handoffConditions(name, agent, agents, null, models ?? [])
  // 승인 우회는 그 CLI 자신의 승인이라는 두 번째 관문이 없다 — 누르기 전의 카드는 과제를 접지 않고 전부 보인다
  const wholeTask = approvable && row.mode === 'bypass'
  const longTask = !wholeTask && (row.task.split('\n').length > TASK_LINES || row.task.length > 320)
  // 폴더(사람이 바꿀 수 있다) · 승인 줄 - 결정할 수 있는 동안은 조건 블록의 아래 줄로, 그 뒤에는 그대로 혼자 선다
  const cardRows = <>
    <dt className="text-mut">Folder</dt>
    <dd className="text-ink min-w-0 flex items-center gap-2">
      <span className="font-mono break-all" data-testid="handoff-card-folder" title={folder || undefined}>{folderWord(folder)}</span>
      {approvable && (
        <button type="button" className="link-btn-quiet shrink-0" disabled={busy}
          onClick={() => setPicking(true)} data-testid="handoff-card-folder-change">Change</button>
      )}
    </dd>
    <dt className="text-mut">Approvals</dt>
    <dd className="text-ink" data-testid="handoff-card-mode">
      {sideChat ? 'A chat beside the conversation'
        : row.mode === 'bypass'
          ? <span className="font-medium text-warn" title="The agent starts with its approval-bypass setting and edits files without asking">No approvals</span>
          : "The agent's own approval settings"}
    </dd>
  </>

  // 칸은 Chat 탭의 pane 트리에 선다 - 카드는 Inbox 에 있으므로 칸을 놓은 뒤 그 자리로 간다(`onReveal`)
  const openPane = (terminal) => {
    terminals.open({ sessionId: terminal.id, title: name, agent, agentId: row.target, handoffId: row.id,
      permissionMode: row.mode, cwd: terminal.cwd || row.cwdUsed || '' })
    onReveal?.()
  }
  const act = async (work, doing) => {
    if (busy) return
    acted.current = true
    setBusy(true); setError(null)
    try {
      return await work()
    } catch (e) {
      setError(errorText(e, { doing }))
      return null
    } finally {
      setBusy(false)
    }
  }
  const approve = async () => {
    const out = await act(() => approveHandoff(row.id, approveBody(folder)), `start ${name}`)
    if (out?.terminal?.id) openPane(out.terminal)
  }
  const cancel = () => act(() => cancelHandoff(row.id), 'cancel the handoff')
  const open = row.terminal?.alive ? terminals.isOpen(row.terminal.id) : false

  return (
    <article className={`card p-4 text-sm space-y-3${decidable ? ' card-raised' : ''}`} data-testid="handoff-card" data-handoff={row.id} data-stage={stage}
      data-surface={sideChat ? 'chat' : 'terminal'} aria-label={`Handoff to ${name}`}>
      <header className="flex items-start gap-3">
        <AgentAvatar agent={agent} agentRef={row.target} size={36} />
        <div className="min-w-0 flex-1">
          <h3 className="font-medium text-ink break-words" data-testid="handoff-card-title">{titleOf(stage, name)}</h3>
          <div className="mt-0.5 flex items-center gap-1.5 flex-wrap text-xs text-mut">
            <span data-testid="handoff-card-from">{[from && `Asked by ${from}${fromRun ? ' in a run' : ' in a chat'}`, row.taskKind].filter(Boolean).join(' · ')}</span>
            {fromRun && row.runId && onOpenRun && (
              <button type="button" className="link-btn-quiet" onClick={() => onOpenRun(row.runId)}
                data-testid="handoff-card-run">Open run</button>
            )}
          </div>
        </div>
      </header>

      {row.reason && (
        <div>
          <p className="text-xs text-mut">Why</p>
          <p className="mt-0.5 whitespace-pre-wrap break-words border-l-2 border-line3 pl-3 text-ink" data-testid="handoff-card-reason">{row.reason}</p>
        </div>
      )}

      {evidence.length > 0 && (
        <ul className="flex flex-wrap gap-x-2 text-xs text-mut" data-testid="handoff-card-evidence" aria-label="Evidence">
          {evidence.map((item, at) => (
            <li key={`${item.kind}-${at}`} title={item.title} data-kind={item.kind}>
              {at > 0 && <span aria-hidden="true" className="mr-2">·</span>}{item.text}
            </li>
          ))}
        </ul>
      )}

      <div>
        <p className="text-xs text-mut">Task</p>
        <p className={`mt-0.5 whitespace-pre-wrap break-words text-ink ${longTask && !moreTask ? 'line-clamp-4' : ''}`} data-testid="handoff-card-task">{row.task}</p>
        {longTask && (
          <button type="button" className="mt-1 text-xs text-mut hover:text-ink" aria-expanded={moreTask} onClick={() => setMoreTask((o) => !o)}
            data-testid="handoff-card-task-toggle">{moreTask ? 'Show less' : 'Show the whole task'}</button>
        )}
      </div>

      {approvable ? (
        <div className="space-y-1.5">
          <h4 className="text-xs font-medium text-ink" data-testid="handoff-card-conditions-title">Start this task with these settings?</h4>
          <StartConditions conditions={conditions} className="text-xs">{cardRows}</StartConditions>
        </div>
      ) : <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">{cardRows}</dl>}

      {decidable && sideChat && (
        <p className="text-mut" data-testid="handoff-card-side-chat">
          <span>This handoff would open a side chat, which Nabla no longer has.</span>{' '}
          <span>Cancel it, then ask again in Chat if you still want it.</span>
        </p>
      )}
      {decidable && (
        <div className="flex items-center gap-2 pt-0.5">
          {approvable && (
            <button type="button" className="btn-primary" disabled={busy} aria-busy={busy || undefined} onClick={approve}
              data-testid="handoff-card-approve">{stage === 'failed' ? 'Try again' : 'Approve'}</button>
          )}
          <button type="button" className="btn-secondary" disabled={busy} onClick={cancel} data-testid="handoff-card-cancel">Cancel</button>
        </div>
      )}
      {stage === 'failed' && row.failure && (
        <Notice ref={statusRef} tabIndex={-1} tone="err" surface="plain" className="outline-none" title={row.failure} testId="handoff-card-status" />
      )}
      {stage === 'starting' && (
        <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="handoff-card-status">Opening a terminal in Chat</p>
      )}
      {stage === 'running' && (
        <div className="flex items-center gap-2 flex-wrap">
          <p ref={statusRef} tabIndex={-1} role="status" className="text-ink outline-none" data-testid="handoff-card-status">
            {open ? 'It is running in a terminal in Chat.' : 'It is running in a terminal on this computer.'}
          </p>
          <button type="button" className="btn-secondary btn-sm" onClick={() => openPane(row.terminal)} data-testid="handoff-card-show">Show terminal</button>
        </div>
      )}
      {stage === 'ended' && (
        <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="handoff-card-status">
          {sideChat ? 'It was handed to a side chat, which Nabla no longer has.' : 'The terminal has closed.'}</p>
      )}
      {stage === 'cancelled' && <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="handoff-card-status">Nothing was started.</p>}
      {stage === 'expired' && (
        <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="handoff-card-status">Ask {from || 'the agent'} again if you still want it.</p>
      )}

      <ErrorNote error={error} testId="handoff-card-error" />

      {picking && (
        <FolderPicker value={folder} title={`Choose where ${name} works`}
          hint="Pick a git repository or a new scratch folder"
          onSelect={(path) => { setPicked(path || ''); setPicking(false) }} onClose={() => setPicking(false)} />
      )}
    </article>
  )
}
