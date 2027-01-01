// 업데이트 창(D148) — 계정 메뉴의 Update 와 Settings 가 연다(D576). 상태는 셸이 밀어 주는 그대로(lib/desktopBridge.js) 보이고, 설치 전에는 도는
// 일을 넷으로 나눠 보인다: 멈출 서버 run · 멈추지 않는 CLI run · 닫힐 터미널 · 끊길 채팅 엔진의 차례(위임 Task · 터미널 대화, D659 - run 목록에 없다).
// 다시 뜬 뒤 스스로 이어지는 대화(`engine.resumes`, D903)는 끊길 일이 아니라 한 줄로 그 수만 말하고, 설치를 붙잡지도 단추를 붉게 하지도 않는다.
// 서버가 확인하지 못한 엔진의 차례(Chat 탭에서 직접 연 대화 등, D659 7)는 그 수를 말하고 끊길 일로 센다 - 셸은 그 수 이상을 본 확인만 받는다.
// 설치를 누르면 목록을 다시 읽어 보인 것과 다르면 갱신해 한 번 더 묻고, 셸에는 사람이 본 목록(id)을 넘긴다 — 셸은 다시 세어 그 밖의 일이 돌면 보류하고({held}),
// 셀 수 없거나 run 이 시간 안에 멈추지 않으면 취소하고 사유를 돌려준다. 읽지 못하면(엔진이 답하지 않은 것도) "아무것도 안 돈다" 고 하지 않는다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import ActivityIndicator from './ActivityIndicator.jsx'
import ProgressBar from './ProgressBar.jsx'
import { Button, ErrorState, Modal, ModalActions, ModalHeader } from './ui/index.js'
import { desktopActions, justUpdatedInfo, restingCount, restingText, updateLine, updateNotes, useDesktopUpdate } from '../lib/desktopBridge.js'

// 도는 일 — 셸이 설치 직전에 같은 세 경로로 다시 센다(서버 run 은 `source` 가 cli 가 아닌 것). 하나라도 못 읽으면 {failed: true}.
async function readWork() {
  try {
    const [runs, terminals, engine] = await Promise.all([api.activeRuns(), api.terminals(), api.activeEngineTurns()])
    const list = Array.isArray(runs) ? runs : []
    const goesOn = (row) => row.engine?.resumes === true
    return {
      failed: false,
      serverRuns: list.filter((r) => r.source !== 'cli'),
      cliRuns: list.filter((r) => r.source === 'cli'),
      terminals: Array.isArray(terminals) ? terminals : [],
      engineTurns: engine.threads.filter((row) => !goesOn(row)),
      pauses: engine.threads.filter(goesOn).length,
      unchecked: engine.unchecked,
    }
  } catch {
    return { failed: true, serverRuns: [], cliRuns: [], terminals: [], engineTurns: [], pauses: 0, unchecked: 0 }
  }
}

// 엔진의 차례 열쇠 — 셸(`desktop/src/backend.js` 의 engineTurnKey)과 같은 식이다: 스레드와 그 차례의 run
const engineTurnKey = (row) => `${row.threadId}#${row.engine?.activeRunId || row.engine?.latestRunId || ''}`

const seenOf = (work) => ({ runs: work.serverRuns.map((r) => r.run_id), terminals: work.terminals.map((t) => t.id),
  engine: work.engineTurns.map(engineTurnKey), unchecked: work.unchecked })
const sameSeen = (a, b) => {
  const key = (s) => JSON.stringify([[...s.runs].sort(), [...s.terminals].sort(), [...s.engine].sort(), s.unchecked])
  return key(a) === key(b)
}

// 목록의 한 줄은 이름이다 - id(run · 터미널 · 스레드)는 화면에 적지 않는다(D736)
const runLabel = (r) => r.structure_name || 'Team run'
const TURN_WORD = { task: 'task', routine: 'routine' }
const turnLabel = (t) => [t.target?.name, TURN_WORD[t.caller?.kind] || 'terminal chat'].filter(Boolean).join(' · ')

function WorkList({ title, items, testId }) {
  const shown = items.slice(0, 6)
  return (
    <div className="space-y-1" data-testid={testId}>
      <div className="text-xs text-mut">{title}</div>
      <ul className="text-sm text-ink space-y-0.5">
        {shown.map((item, i) => <li key={i} className="truncate">{item}</li>)}
        {items.length > shown.length && <li className="text-dim">and {items.length - shown.length} more</li>}
      </ul>
    </div>
  )
}

function ReleaseNotesList({ title, notes, testId }) {
  if (!notes.length) return null
  return (
    <div className="space-y-1.5 border-t border-line pt-3" data-testid={testId}>
      <div className="text-xs font-medium text-mut">{title}</div>
      <ul className="max-h-80 overflow-y-auto space-y-1 text-sm text-ink leading-relaxed list-disc pl-4">
        {notes.map((item, i) => <li key={i} className="break-words">{item}</li>)}
      </ul>
    </div>
  )
}

export function JustUpdatedDialog({ notice, onClose }) {
  return (
    <Modal onClose={onClose} closeOnBackdrop label="Updated" testId="just-updated-dialog" size="md" padded
      className="max-w-[92vw] max-h-[calc(100vh-2rem)] flex flex-col">
      <ModalHeader title={`Updated to Nabla ${notice.to}`} onClose={onClose} className="shrink-0" />
      <div className="min-h-0 flex-1 overflow-y-auto space-y-3 text-sm">
        {notice.from && notice.from !== notice.to && (
          <p className="text-mut leading-relaxed">Updated from {notice.from} to {notice.to}.</p>
        )}
        {notice.notes.length > 0
          ? <ReleaseNotesList title="What's new" notes={notice.notes} testId="just-updated-notes" />
          : <p className="text-mut leading-relaxed">Nabla is up to date.</p>}
      </div>
      <ModalActions className="shrink-0">
        <button type="button" className="btn-primary btn-lg" onClick={onClose}>Got it</button>
      </ModalActions>
    </Modal>
  )
}

export function JustUpdatedNotice({ blocked }) {
  const s = useDesktopUpdate()
  const notice = blocked ? null : justUpdatedInfo(s)
  if (!notice) return null
  return <JustUpdatedDialog notice={notice} onClose={() => { desktopActions.dismissJustUpdated().catch(() => {}) }} />
}

export default function UpdateDialog({ onClose }) {
  const s = useDesktopUpdate()
  const status = s ? s.status : null
  const [work, setWork] = useState(null)          // 받아 둔 판일 때만 읽는다
  const [phase, setPhase] = useState('idle')      // idle | reading | installing | closing
  const [note, setNote] = useState(null)          // 셸이 돌려준 보류 · 취소 사유, 목록이 바뀌었다는 안내
  const [restBusy, setRestBusy] = useState(false) // 쉬기 중 Restart now · Cancel 요청의 짧은 틈

  const refresh = () => readWork().then((w) => { setWork(w); return w })
  useEffect(() => { if (status === 'downloaded') refresh() }, [status])  // eslint-disable-line react-hooks/exhaustive-deps

  const waitingChats = restingCount(s)
  const resting = status === 'downloaded' && waitingChats > 0
  const stops = work && !work.failed ? work.serverRuns.length + work.terminals.length + work.engineTurns.length + work.unchecked : 0
  const settled = phase === 'idle'
  const canClose = settled && !resting
  // 사이드바 카드의 `Update and restart` 가 셸에서 설치를 시도하는 중이다(D489) - 이 창의 설치 단추가 그 시도와 겹쳐 눌리지 않게 한다
  const restarting = status === 'downloaded' && s.restart === true

  const restartNow = async () => {
    setRestBusy(true)
    try {
      await desktopActions.restartNow()
    } catch {
      // 결과는 셸의 상태와 설치 응답이 말한다
    } finally {
      setRestBusy(false)
    }
  }

  const cancelRestart = async () => {
    setRestBusy(true)
    try {
      await desktopActions.cancelRestart()
    } catch {
      // 결과는 셸의 상태와 설치 응답이 말한다
    } finally {
      setRestBusy(false)
    }
  }

  const install = async () => {
    setNote(null)
    setPhase('reading')
    // 누르는 순간 다시 읽는다 — 창을 연 뒤에 새로 돈 일을 사람이 보지 않은 채 멈추지 않게
    const fresh = await readWork()
    if (fresh.failed) { setWork(fresh); setPhase('idle'); return }
    if (!work || work.failed || !sameSeen(seenOf(fresh), seenOf(work))) {
      setWork(fresh)
      setPhase('idle')
      setNote('What is running changed. Review the list and try again.')
      return
    }
    setPhase('installing')
    let out
    try {
      out = await desktopActions.install(seenOf(fresh))
    } catch (e) {
      out = { ok: false, reason: e?.message || String(e) }
    }
    if (out && out.ok) { setPhase('closing'); return }
    setPhase('idle')
    if (out && out.cancelled) {
      refresh()
      return
    }
    if (out && out.held) {
      setNote('Something started running after this list was shown. Review it and try again.')
      refresh()
      return
    }
    setNote((out && out.reason) || 'The update could not be installed.')
  }

  const title = resting ? 'Finishing up'
    : status === 'available' ? `Nabla ${s.offered} is available`
    : status === 'downloading' ? `Downloading Nabla ${s.offered}`
    : status === 'downloaded' ? `Nabla ${s.offered} is ready to install`
    : 'Updates'
  // 안내는 받아 둔 판일 때만 — 셸이 설치 파일을 잃어 오류로 바꾸면 그 오류 한 줄이 같은 말을 한다
  const reason = status === 'downloaded' && !resting ? (note || s.error) : null
  const notes = !resting && ['available', 'downloading', 'downloaded'].includes(status) ? updateNotes(s) : []

  return (
    <Modal onClose={canClose ? onClose : () => {}} closeOnBackdrop={canClose} label="Update" testId="update-dialog" size="md" padded
      className="max-w-[92vw] max-h-[calc(100vh-2rem)] flex flex-col">
      <ModalHeader title={title} onClose={canClose ? onClose : null} className="shrink-0" />

      <div className="min-h-0 flex-1 overflow-y-auto space-y-3 text-sm">
        {resting && (
          <p role="status" className="text-mut leading-relaxed" data-testid="update-dialog-resting">
            {restingText(waitingChats)}
          </p>
        )}

        {status === 'available' && (
          <p className="text-mut leading-relaxed">
            You have {s.current}
          </p>
        )}

        {status === 'downloading' && (
          <div className="space-y-1.5">
            <ProgressBar value={(s.progress || 0) / 100} label="Download progress" />
            <div className="text-xs text-dim tabular-nums">
              {s.progress || 0}% · {s.restart ? 'Nabla restarts when the download finishes' : 'you can close this and keep working'}
            </div>
          </div>
        )}

        {status === 'downloaded' && !resting && (
          <>
            <p className="text-mut leading-relaxed">Nabla closes, installs {s.offered} and opens again.</p>
            {work === null && <ActivityIndicator label="Checking running work" className="text-sm text-dim" />}
            {work && work.failed && (
              <ErrorState title="Could not check what is running" testId="update-work-unknown" />
            )}
            {work && !work.failed && stops === 0 && work.pauses === 0 && work.cliRuns.length === 0 && <p className="text-dim">Nothing is running.</p>}
            {work && !work.failed && work.serverRuns.length > 0 && (
              <WorkList title="Runs that will stop (you can resume them after the update)" testId="update-stop-runs"
                items={work.serverRuns.map(runLabel)} />
            )}
            {work && !work.failed && work.terminals.length > 0 && (
              <WorkList title="Terminals that will close" testId="update-close-terminals"
                items={work.terminals.map((t) => t.label || 'Terminal')} />
            )}
            {work && !work.failed && work.engineTurns.length > 0 && (
              <WorkList title="Chat replies that will be interrupted" testId="update-engine-turns"
                items={work.engineTurns.map(turnLabel)} />
            )}
            {work && !work.failed && work.unchecked > 0 && (
              <p className="text-mut" data-testid="update-engine-unchecked">Updating may interrupt a reply in Chat.</p>
            )}
            {work && !work.failed && work.pauses > 0 && (
              <p className="text-mut" data-testid="update-chats-pause">
                {work.pauses === 1 ? '1 chat pauses and goes on after the update.' : `${work.pauses} chats pause and go on after the update.`}
              </p>
            )}
            {work && !work.failed && work.cliRuns.length > 0 && (
              <WorkList title="Runs started from the CLI keep running" testId="update-cli-runs"
                items={work.cliRuns.map(runLabel)} />
            )}
          </>
        )}

        {status === 'error' && <ErrorState title="The update failed" detail={s.error} />}

        {notes.length > 0 && <ReleaseNotesList title={`What's new in Nabla ${s.offered}`} notes={notes} testId="update-release-notes" />}

        {!['available', 'downloading', 'downloaded', 'error'].includes(status) && <p className="text-mut">{updateLine(s)}</p>}

        {reason && <ErrorState title={reason} />}
        {!resting && (phase === 'reading' || phase === 'installing') && (
          <ActivityIndicator live label={phase === 'reading' ? 'Checking running work…' : stops ? 'Stopping running work…' : 'Preparing to install…'}
            className="text-sm text-dim" />
        )}
        {!resting && (phase === 'closing' || restarting) && <p role="status" className="text-mut">Closing Nabla to install the update…</p>}
      </div>

      {/* 단추 줄은 보조 → 주 차례다(창의 규칙, D701) - 주 동작은 `btn-lg`, 도는 일을 멈추는 설치는 `btn-danger btn-lg` */}
      <ModalActions className="shrink-0">
        {resting ? (
          <>
            <Button variant="secondary" disabled={restBusy} onClick={cancelRestart}>Cancel</Button>
            <Button variant="primary" size="lg" disabled={restBusy} onClick={restartNow}>Restart now</Button>
          </>
        ) : (
          <>
            {settled && (
              <button className="btn-secondary" onClick={onClose}>
                {status === 'downloading' ? 'Hide' : ['available', 'downloaded'].includes(status) ? 'Later' : 'Close'}
              </button>
            )}
            {status === 'downloaded' && work && work.failed && (
              <button className="btn-secondary" onClick={() => { setWork(null); refresh() }} disabled={!settled}>Check again</button>
            )}
            {status === 'available' && (
              <button className="btn-primary btn-lg" onClick={() => { desktopActions.download().catch(() => {}) }}>Download</button>
            )}
            {status === 'error' && s.offered && (
              <button className="btn-primary btn-lg" onClick={() => { desktopActions.download().catch(() => {}) }}>Try again</button>
            )}
            {status === 'downloaded' && (
              <button className={stops ? 'btn-danger btn-lg' : 'btn-primary btn-lg'} onClick={install}
                disabled={!settled || restarting || work === null || work.failed}>
                {stops ? 'Stop and update' : 'Restart and update'}
              </button>
            )}
          </>
        )}
      </ModalActions>
    </Modal>
  )
}
