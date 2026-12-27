// 스웜 화면(D765) — 위의 한 줄(지금 무엇을 하나 · 얼마나 끝났나 · 조작)과 지도, 그리고 누른 것의 옆 칸. 실행 기록(Runs)과 Studio 의 실행 화면이 같이 쓴다.
//
// 조작 단추는 이 서버가 돌리는 스웜일 때만 선다(`doc.live`) — 터미널에서 띄운 스웜은 그 터미널의 것이다. 조작의 결과는 서버의 다음 장부가 말한다(화면이 앞서가지 않는다).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import SwarmMap from './SwarmMap.jsx'
import SwarmPanel from './SwarmPanel.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import { useAsk } from '../AskBox.jsx'
import EmptyState from '../EmptyState.jsx'
import ErrorLine from '../ErrorLine.jsx'
import IconButton from '../IconButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import ProgressBar from '../ProgressBar.jsx'
import StateWord from '../StateWord.jsx'
import { IconCheck, IconListPlus, IconMinus, IconPause, IconPlay, IconPlus, IconUsers } from '../icons.jsx'
import { api } from '../../api.js'
import { askInChat, openInChat } from '../../features/engine-chat/engineStatus.js'
import { elapsedText } from '../../lib/chatStatus.js'
import { SWARM_LIMITS } from '../../lib/orchestration.js'
import { changesOf, countText, goalOf, heldSeat, isOver, leftOut, lostCount, many, nextAtOnce, phaseOf, pickNow, progressOf, reviewChanges, runningNow, swarmKey, swarmTick, toldAbove } from '../../lib/swarm.js'
import { useSecond, useSwarmDocs } from '../../lib/useSwarm.js'

function AddPieces({ onAdd, onClose, busy, error }) {
  const [text, setText] = useState('')
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean)
  return (
    <Modal onClose={onClose} label="Add pieces" size="md" padded boxTestId="swarm-add">
      <ModalHeader title="Add pieces" onClose={onClose} />
      <textarea className="input text-sm" rows={6} autoFocus value={text} onChange={(e) => setText(e.target.value)} aria-label="New pieces, one per line"
        placeholder="One piece per line" data-testid="swarm-add-text" />
      {error && <div className="mt-2"><ErrorLine text={error} testId="swarm-add-error" /></div>}
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn-primary btn-lg" disabled={!lines.length || busy} data-testid="swarm-add-go"
          onClick={async () => { if (await onAdd(lines)) onClose() }}>{lines.length > 1 ? `Add ${many(lines.length)} pieces` : 'Add piece'}</button>
      </ModalActions>
    </Modal>
  )
}

// 동시에 일할 수 — 정하지 않으면 자원이 정한다(Auto, D850). 줄이면 지금 도는 수 바로 아래에서 상한이 서고 `Auto` 로 거둔다.
// 누르는 대로 바로 보이고, 손이 멎으면 마지막 것 하나만 보낸다. 보내기 전에 화면을 떠나면 그때 보낸다
const SETTLE_MS = 350
const AUTO = 'auto'
function AtOnce({ max, running, control }) {
  const range = SWARM_LIMITS.max_workers
  const [want, setWant] = useState(null)
  const wait = useRef(null)                                 // { timer, send } — 아직 보내지 않은 것
  useEffect(() => () => { if (wait.current) { clearTimeout(wait.current.timer); wait.current.send() } }, [])
  const shown = want ?? max ?? AUTO
  const auto = shown === AUTO
  const ask = (next) => {
    setWant(next)
    clearTimeout(wait.current?.timer)
    const send = async () => {
      wait.current = null
      await control('scale', { max_workers: next })
      setWant((now) => (now === next ? null : now))
    }
    wait.current = { send, timer: setTimeout(send, SETTLE_MS) }
  }
  return (
    <span className="mr-1 inline-flex items-center gap-0.5 text-xs text-mut" title={auto ? 'As many agents as this computer and your accounts have room for' : 'The most agents that work at the same time'}>
      <IconUsers size={14} className="mr-1 text-dim" />
      <IconButton label="Fewer agents at once" icon={IconMinus} disabled={shown <= range[0]} onClick={() => ask(nextAtOnce(auto ? running : shown, false, range))} data-testid="swarm-fewer" />
      <span className="min-w-6 text-center tabular-nums text-ink" aria-live="polite" data-testid="swarm-max-workers">{auto ? 'Auto' : many(shown)}</span>
      <IconButton label="More agents at once" icon={IconPlus} disabled={auto || shown >= range[1]} onClick={() => ask(nextAtOnce(shown, true, range))} data-testid="swarm-more" />
      {!auto && <button type="button" className="link-btn-quiet ml-1" title="Remove the limit" onClick={() => ask(AUTO)} data-testid="swarm-auto">Auto</button>}
    </span>
  )
}

function Controls({ doc, control, busy, onAdd, onFinish }) {
  const wrapping = doc.finishing || doc.phase === 'merging' || doc.phase === 'judging'
  if (wrapping || doc.phase === 'waiting') return null        // 아직 시작하지 않았다 — 나눈 것이 없어 고칠 것도 없다
  return (
    <div className="flex shrink-0 items-center gap-1" data-testid="swarm-controls">
      <AtOnce max={doc.limits?.max_workers} running={runningNow(doc)} control={control} />
      <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={onAdd} data-testid="swarm-add-open"><IconListPlus size={14} />Add pieces</button>
      <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => control(doc.paused ? 'resume' : 'pause')} data-testid="swarm-pause"
        title={doc.paused ? 'Hand out pieces again' : 'Let running agents finish, start no new ones'}>{doc.paused ? <><IconPlay size={14} />Continue</> : <><IconPause size={14} />Pause</>}</button>
      <button type="button" className="btn-secondary btn-sm" disabled={busy || !doc.counts?.done} onClick={onFinish} data-testid="swarm-finish"
        title="Stop what is left and merge the results so far"><IconCheck size={14} />Finish now</button>
    </div>
  )
}

// 일꾼은 제 사본에서 고치고 합친 것은 스웜의 브랜치에 남는다 - 사용자의 폴더는 그대로라, 어디 있는지 말하고 보고 들이는 일을 Chat 에 잇는다. 대화가 시작한 스웜이면 그 대화다
function Changes({ changes, run }) {
  const [asking, setAsking] = useState(false)
  const [problem, setProblem] = useState(false)
  const chat = run?.origin?.kind === 'chat_thread' ? run.origin.thread : null
  const folder = run?.workspace?.path
  const review = async () => {
    setAsking(true); setProblem(false)
    const { ok } = await askInChat(reviewChanges(changes, folder), folder)
    setAsking(false); setProblem(!ok)
  }
  return (
    <div className="px-4 pb-2" data-testid="swarm-changes">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-mut">
        <span className="min-w-0 break-all">Changes are on the branch <span className="font-mono text-xs text-ink">{changes.branch}</span></span>
        {chat ? <button type="button" className="btn-secondary btn-sm" onClick={() => openInChat(chat)}>Open chat</button>
          : folder && <button type="button" className="btn-secondary btn-sm" disabled={asking} onClick={review}>Review in Chat</button>}
      </div>
      {problem && <ErrorLine text="Couldn't open Chat" />}
    </div>
  )
}

function Bar({ docs, doc, run, onDoc, onPick, control, busy, error, onAdd, onFinish, runDone, actions, said }) {
  const over = isOver(doc) || runDone
  const now = useSecond(!over)
  const phase = phaseOf(doc, { runDone, cut: !!run?.recovered })
  const progress = progressOf(doc)
  const lost = lostCount(doc.counts)
  const left = leftOut(doc)
  const goal = goalOf(doc)
  const took = doc.started_at ? (doc.ended_at ?? (over ? null : now / 1000)) : null
  const told = toldAbove(said, { label: phase.label, seconds: took - doc.started_at })
  const line = over ? null : doc.limits?.line               // 지금 몇이 돌고 무엇이 더 늘지 못하게 붙잡나 — 말은 서버가 짓는다(`swarm_view.running`)
  const holder = line && heldSeat(doc)                      // 한 계정이 붙잡고 있으면 그 계정의 칸으로 간다
  const trouble = error || (doc.phase === 'failed' ? doc.error : null)      // 방금 한 조작이 안 됐거나, 스웜이 답을 못 냈다
  const changes = changesOf(doc)
  return (
    <div className="shrink-0" data-testid="swarm-bar" data-phase={doc.phase}>
      <div className="flex min-h-11 flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-2">
        {docs.length > 1 && (
          <select className="input w-auto max-w-56" aria-label="Which swarm" value={swarmKey(doc)} onChange={(e) => onDoc(e.target.value)}>
            {docs.map((d) => <option key={swarmKey(d)} value={swarmKey(d)}>{d.title || d.node}{d.iteration > 1 ? ` · round ${d.iteration}` : ''}</option>)}
          </select>
        )}
        {!told.word && <StateWord tone={phase.tone} className="text-sm font-medium" data-testid="swarm-phase" data-phase={doc.phase}>{phase.label}</StateWord>}
        <span className="flex min-w-0 items-center gap-3 text-xs text-mut tabular-nums">
          {!over && <ProgressBar value={progress.value} label="Pieces finished" className="w-28" testId="swarm-progress" />}
          <span className="truncate" data-testid="swarm-counts">{countText(doc.counts)}</span>
          {lost > 0 && <span className="shrink-0 text-err" data-testid="swarm-lost">{many(lost)} failed</span>}
          {left && <button type="button" className="link-btn-quiet shrink-0" title={left.limit ? `This swarm takes up to ${many(left.limit)} pieces` : undefined} onClick={() => onPick({ type: 'desk', tab: 'overview' })} data-testid="swarm-left">{many(left.count)} left out</button>}
          {goal?.text && <button type="button" className="link-btn-quiet shrink-0" onClick={() => onPick({ type: 'merge', tab: 'overview' })} data-testid="swarm-goal">{goal.text}</button>}
          {line && (holder
            ? <button type="button" className="link-btn-quiet min-w-0 truncate" title={line} onClick={() => onPick({ type: 'seat', id: holder.id, tab: 'overview' })} data-testid="swarm-held">{line}</button>
            : <span className="truncate" title={line} data-testid="swarm-held">{line}</span>)}
        </span>
        <span className="flex-1" />
        {doc.live && !over && <Controls doc={doc} control={control} busy={busy} onAdd={onAdd} onFinish={onFinish} />}
        {took && !told.took && <span className="shrink-0 text-xs text-dim tabular-nums" data-testid="swarm-elapsed">{elapsedText(took - doc.started_at)}</span>}
        {actions && <span className="ml-auto flex shrink-0 items-center gap-2">{actions}</span>}
      </div>
      {trouble && <div className="px-4 pb-2"><ErrorLine text={trouble} testId={error ? 'swarm-control-error' : 'swarm-failure'} /></div>}
      {changes && <Changes changes={changes} run={run} />}
    </div>
  )
}

/** `actions` 는 이 지도를 놓은 화면의 단추들(보기 전환 · Stop) — 맨 윗줄의 오른쪽 끝에 선다. `header` 는 지도 왼쪽 위의 한 줄이다.
 *  `said` 는 이 화면의 머리가 이미 말한 끝난 run 의 `{ word, seconds }` 다 — 같은 말은 되풀이하지 않는다(`toldAbove`). */
export default function SwarmView({ runId, events = [], runDetail = null, live = false, roster = [], models = [], paused = false, actions = null, header = null, said = null }) {
  const { docs, done, error, reload } = useSwarmDocs(runId, { live, tick: swarmTick(events), paused })
  const [which, setWhich] = useState(null)
  const [pick, setPick] = useState(null)
  const [tab, setTab] = useState('overview')
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(null)
  const { askConfirm, askEl } = useAsk()
  // 고른 스웜이 없으면 지금 도는 것, 도는 것이 없으면 마지막 것
  const doc = useMemo(() => (docs || []).find((d) => swarmKey(d) === which) || (docs || []).find((d) => !isOver(d)) || (docs || [])[(docs || []).length - 1] || null, [docs, which])
  const key = doc ? swarmKey(doc) : null
  useEffect(() => { setPick(null); setFailed(null) }, [runId, key])
  useEffect(() => { setWhich(null) }, [runId])

  const choose = useCallback((next) => {
    setPick(next)
    if (next?.tab) setTab(next.tab)
  }, [])
  const act = async (work) => {
    setBusy(true); setFailed(null)
    try { await work(); return true }
    catch (e) { setFailed(e.message); return false }
    finally { await reload(); setBusy(false) }
  }
  const control = useCallback((action, body = {}) => act(() => api.controlSwarm(runId, { action, node: doc?.node, ...body })), [runId, doc?.node])  // eslint-disable-line react-hooks/exhaustive-deps
  const setAccount = useCallback((account, atOnce) => act(() => api.setSwarmAccount(account, atOnce)), [runId])  // eslint-disable-line react-hooks/exhaustive-deps
  const finish = async () => {
    const left = (doc.counts?.total || 0) - progressOf(doc).settled
    if (await askConfirm('Finish now?', { hint: left ? `${many(left)} unfinished ${left === 1 ? 'piece is' : 'pieces are'} dropped.` : '', confirmLabel: 'Finish and merge' })) control('finish')
  }

  const shown = useMemo(() => pickNow(doc, pick), [doc, pick])

  if (!doc) return (
    <div className="flex h-full min-h-0 flex-col bg-bg">
      {actions && <div className="flex min-h-11 shrink-0 items-center justify-end gap-2 px-4 py-2">{actions}</div>}
      {error && !docs ? <div className="p-5"><ErrorLine text="Couldn't load the swarm" raw={error.message} onRetry={reload} /></div>
        : docs && !live ? <EmptyState className="min-h-0 flex-1" title="No swarm was recorded for this run" testId="swarm-empty" />
          : <div className="flex min-h-0 flex-1 items-center justify-center"><ActivityIndicator label="Getting the swarm ready" className="text-sm text-dim" live /></div>}
    </div>
  )
  return (
    <div className="flex h-full min-h-0 flex-col bg-bg" data-testid="swarm-view">
      <Bar docs={docs} doc={doc} run={runDetail} onDoc={setWhich} onPick={choose} control={control} busy={busy} error={adding ? null : failed} onAdd={() => { setFailed(null); setAdding(true) }} onFinish={finish} runDone={done} actions={actions} said={said} />
      <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1"><SwarmMap key={`${runId}:${key}`} doc={doc} roster={roster} models={models} pick={shown} onPick={choose} runDone={done} header={header} /></div>
        {shown && (
          <div className="w-[38%] min-w-[22.5rem] max-w-[27rem] shrink-0 border-l border-line">
            <SwarmPanel runId={runId} doc={doc} pick={shown} onPick={choose} onClose={() => setPick(null)} tab={tab} onTab={setTab} events={events} runDetail={runDetail}
              live={live} runDone={done} roster={roster} models={models} control={control} onAccount={setAccount} busy={busy} />
          </div>
        )}
      </div>
      {adding && <AddPieces busy={busy} error={failed} onClose={() => { setFailed(null); setAdding(false) }} onAdd={(lines) => control('add', { items: lines })} />}
      {askEl}
    </div>
  )
}
