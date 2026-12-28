// 줄 안의 설치 · 갱신 · 갈아타기(D862) 카드(D699 1 - 명세 3.4). 옛 설치 창(SetupPane)과 셸 타이핑 창(1180x760)을 줄 안의 `.inline-panel` 로 옮겼다 - Providers 의 구독 줄,
// 에이전트 상세의 설치 띠, 도구가 빠졌다는 띠(dsh)가 같은 카드를 쓴다.
// 단계: ready(Run install · Official guide · 접힌 Command - 갈아타기와 하나만 잇는 창은 펼쳐 둔다) → running(움직이는 막대 · Show terminal output · Cancel) → done(무엇이 됐나 한 줄 - 첫 실행의 줄은 같은 자리에
// 다음 할 일 `Sign in` 을 세운다, 스스로 로그인하지 않는다) · failed(무엇이 안 됐나 한 줄 · Retry · 접힌 출력). 문장은 서버의 고정 표에서만 오고(`/api/agent-catalog/{id}/version` 의 `offer`) 실행도 서버가 그 표로 한다
// (`/api/agent-catalog/{id}/setup`) - 이 카드는 행 id 와 동작만 보낸다. 사람이 `Run install` 을 누르는 것이 동의다(D699 1 이 S12 의 "Enter 는 사람" 을 이 단추로 바꿨다).
// 문장 전문은 누르기 전에 Command 를, 출력은 Show terminal output 을 한 번 누르면 보인다.
// 끝의 한 줄은 종료 코드와 다시 읽은 판이 정한다(lib/agentSetup.js) - 확인한 것만 됐다고 하고, 나머지는 중립의 한 줄과 판을 다시 읽는 `Check again` 이다.
// 셸에 타이핑만 하는 길(`typed` - WSL 배포판의 unix 문장 · dsh 처럼 고정 표 밖의 설치)은 옛 규칙 그대로다: 터미널을 펴서 문장을 쳐 두고 Enter 는 사람이 누른다.
// 카드를 내리면(Cancel · 줄이 다른 단계로 감) 도는 명령도 끝난다 - TerminalView 가 자기가 연 세션을 거둔다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import TerminalView from '../../../components/TerminalView.jsx'
import StudioError from '../../../components/studio/StudioError.jsx'
import { Button } from '../../../components/ui/index.js'
import { commandOf, setupOutcome, setupTitle } from '../../../lib/agentSetup.js'
import { studioError } from '../../../lib/studioError.js'
import { CopyField } from './ConnectParts.jsx'

const REFUSALS = [400, 403, 404]     // 서버가 이 문장을 돌리지 않기로 했다 - 다시 보내도 같은 답이다
const WORDS = {
  install: { doing: 'install', running: 'Installing', run: 'Run install' },
  update: { doing: 'update', running: 'Updating', run: 'Run update' },
  switch: { doing: 'switch to', running: 'Switching to', run: 'Switch' },
}

/**
 * `harnessId` - 하네스 카탈로그 행 id(고정 표의 열쇠) · `name` - 도구 이름(갈아타기는 옮겨 갈 도구다) · `action` - install | update | switch ·
 * `typed` - 셸에 쳐 둘 길 `{ command, installerId?, distro?, type? }`(서버 실행이 아니라 사람이 Enter) · `website` - 공식 안내 ·
 * `known` - 부모가 이미 읽은 문장 `{ command, docs, note }`와 그때의 판 `was`(갈아타기 - 설치 표가 싣는다) · `checkId` - 끝난 뒤 판을 읽을 행(갈아타기는 옮겨 갈 CLI 다) · `heading` - 제목을 따로 지을 때 ·
 * `next` - 다 깔린 뒤 `Done` 대신 설 부모의 단추(그 줄의 다음 할 일) · `begin` - 사람이 다른 자리(Chat 의 연결 카드)에서 보고 누른 문장. 서버의 문장이 그것이면 곧바로 돌리고, 다르면 기다린다 ·
 * `unfolded` - 문장을 처음부터 펴 둔다(에이전트가 권한 설치라 사람이 읽고 누르게) ·
 * `onStarted()` - 명령이 돌기 시작했다 · `onDone()` - 끝났다(부모가 목록을 다시 읽는다) · `onRunning(참 | 거짓)` - 지금 카드를 내리면 도는 명령이 끊기는가 · `onClose()` - 카드를 내린다
 */
export default function InstallCard({ harnessId = null, name = '', action = 'install', typed = null, known = null, was = null, checkId = harnessId, heading = '', website = null, next = null, begin = null, unfolded = false,
  onStarted = null, onDone = null, onRunning = null, onClose, testId = 'install-card' }) {
  const [phase, setPhase] = useState('ready')       // ready | running | done | checking(판을 다시 읽는 중) | failed
  const [offer, setOffer] = useState(typed ? { [action]: typed.command } : known ? { [action]: known.command, guide: known.docs, note: known.note } : undefined)
  const [lookup, setLookup] = useState(0)           // 문장을 다시 찾는 번호
  const [before, setBefore] = useState(was)
  const [outcome, setOutcome] = useState(null)
  const [state, setState] = useState('starting')
  const [info, setInfo] = useState(null)            // 열린 세션 - 없으면 명령이 시작하지 못했다
  const [err, setErr] = useState(null)              // Error 또는 터미널이 준 글 - 화면 문장은 아래 `problem` 이 정한다
  const [refused, setRefused] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [reconnectSignal, setReconnectSignal] = useState(0)   // 끊긴 스트림에 다시 붙는다(명령은 서버에서 계속 돈다 - 새로 열지 않는다)
  const [open, setOpen] = useState(false)
  const tool = String(name || '').trim() || 'this tool'
  const words = WORDS[action]
  const command = commandOf(offer, action)
  const guide = offer?.guide || website || null

  useEffect(() => {
    if (typed || known || !harnessId) return undefined
    let live = true
    api.agentVersion(harnessId)
      .then((v) => { if (live) { setOffer(v?.offer || null); setBefore(v?.version || null) } })
      .catch((e) => { if (live) { setOffer(null); setErr(e) } })
    return () => { live = false }
  }, [harnessId, typed, known, lookup])

  // 서버가 돌린 문장이 끝났다 - 종료 코드와 다시 읽은 판으로 한 줄을 정하고 부모에게 알린다. 연 세션이 서버에서 사라졌으면(lost) 종료 코드를 몰라 판만으로 정한다
  const lost = state === 'error' && info !== null
  const reading = !typed && (phase === 'checking' || (phase === 'running' && (state === 'exited' || lost)))
  useEffect(() => {
    if (!reading) return undefined
    let live = true
    const exitCode = info?.exit_code ?? null
    const settle = (found) => {
      if (!live) return
      const out = setupOutcome({ action, exitCode, before, after: found?.version || null, installed: found?.installed ?? null, name: tool })
      setOutcome(out)
      setPhase(out.tone === 'err' ? 'failed' : 'done')
      onDone?.()
    }
    if (exitCode) settle(null)
    else api.agentVersion(checkId).then(settle, () => settle(null))
    return () => { live = false }
  }, [reading])  // eslint-disable-line react-hooks/exhaustive-deps

  const find = () => { setErr(null); setOffer(undefined); setLookup((n) => n + 1) }
  const run = () => {
    setErr(null); setRefused(false); setInfo(null); setState('starting'); setOutcome(null); setOpen(Boolean(typed)); setReconnectSignal(0); setPhase('running')
    onStarted?.()
  }
  const began = useRef(false)
  useEffect(() => {
    if (!begin || began.current || typed || command !== begin) return
    began.current = true
    run()
  }, [command])  // eslint-disable-line react-hooks/exhaustive-deps
  const reconnect = () => { setErr(null); setReconnectSignal((n) => n + 1) }
  const again = () => { setAttempt((n) => n + 1); run() }
  const start = (size) => api.setupAgent(harnessId, action, size).catch((e) => { setRefused(REFUSALS.includes(e.status)); throw e })
  // 셸 길은 사람이 Enter 를 누른 뒤 무엇이 됐는지 Nabla 가 모른다 - 닫으면 부모가 다시 찾는다
  const finishTyped = () => { onDone?.(); onClose() }

  // 도는 동안은 터미널의 사정까지 가른다: unopened(열리지 않았다 - 볼 출력이 없다) · dropped(스트림이 끊겼다 - 명령은 계속 돈다) · lost(쳐 둔 셸이 사라졌다)
  const stage = phase !== 'running' || reading ? phase
    : state === 'error' ? (lost ? 'lost' : 'unopened') : state === 'disconnected' ? 'dropped' : 'running'
  const working = stage === 'running' || stage === 'dropped'
  useEffect(() => {
    onRunning?.(working)
    return () => onRunning?.(false)
  }, [working])  // eslint-disable-line react-hooks/exhaustive-deps
  const missing = stage === 'ready' && offer !== undefined && !command && !err
  const guideNext = guide && (missing || (stage === 'unopened' && refused))     // 다시 해도 안 되는 자리의 다음 행동은 공식 안내다
  const detailOf = (e) => (e ? studioError(e).detail : '')
  const problem = {
    ready: err && { error: studioError(err, { doing: `find the ${action} command` }), onRetry: find },
    unopened: { error: studioError(err, { doing: `${words.doing} ${tool}` }), onRetry: guideNext ? null : again },
    dropped: { error: { line: 'Lost the connection', detail: detailOf(err) } },
    lost: { error: { line: 'Lost the connection', detail: detailOf(err) }, onRetry: again },
    failed: { error: { line: outcome?.text }, onRetry: again },
  }[stage]
  const title = {
    ready: missing ? `No ${action} command for this computer` : heading || setupTitle(action, tool),
    running: `${words.running} ${tool}…`,
  }[stage] || outcome?.text
  const terminalOpen = phase !== 'ready' && open && stage !== 'unopened'
  const runLabel = typed?.distro ? `Install in WSL ${typed.distro}` : words.run
  return (
    <div className="inline-panel" data-testid={testId} data-phase={phase}>
      {problem
        ? <StudioError error={problem.error} onRetry={problem.onRetry} testId="install-error" />
        : <div className="text-sm font-medium text-ink" role="status" data-testid="install-title">{title}</div>}
      {stage === 'ready' && offer === undefined && <div className="text-xs text-dim">Checking…</div>}
      {(stage === 'ready' || stage === 'failed') && offer?.note && action === 'install' && <div className="text-xs text-warn" data-testid="install-warning">{offer.note}</div>}
      {/* 갈아타기의 조건(로그인 · 회사 플랜)은 안 됐을 때 고칠 것이기도 하다 */}
      {(stage === 'ready' || stage === 'failed') && offer?.note && action === 'switch' && <div className="text-xs text-dim" data-testid="install-note">{offer.note}</div>}
      {stage === 'running' && !typed && <div className="progress" data-indeterminate=""><i /></div>}
      <div className="flex min-h-7 items-center gap-2 flex-wrap">
        {stage === 'ready' && command && <Button variant="primary" size="sm" onClick={run} data-testid="install-run">{runLabel}</Button>}
        {guide && (guideNext || (stage === 'ready' && command)) && (
          <a href={guide} target="_blank" rel="noreferrer" className={guideNext ? 'btn-secondary btn-sm' : 'link-btn-quiet text-xs'} data-testid="install-guide">Official guide ↗</a>
        )}
        {stage === 'dropped' && <Button size="sm" onClick={reconnect} data-testid="install-reconnect">Reconnect</Button>}
        {outcome?.tone === 'mut' && (
          <Button size="sm" onClick={() => setPhase('checking')} busy={phase === 'checking'} data-testid="install-check">Check again</Button>
        )}
        {stage === 'done' && next ? next : stage === 'done' || stage === 'checking' || (typed && phase === 'running' && stage !== 'unopened')
          ? <Button size="sm" onClick={typed ? finishTyped : onClose} data-testid="install-done">Done</Button>
          : <Button variant="ghost" size="sm" onClick={onClose} data-testid="install-cancel">Cancel</Button>}
      </div>
      {stage === 'ready' && command && typed && <div className="text-xs text-dim">Press Enter in the terminal to run it.</div>}
      {stage === 'ready' && command && (
        <details open={action === 'switch' || unfolded}>
          <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink">Command</summary>
          <div className="mt-1.5"><CopyField text={command} label={`${action} command`} testId="install-command" /></div>
        </details>
      )}
      {phase !== 'ready' && stage !== 'unopened' && (
        <button type="button" onClick={() => setOpen(!terminalOpen)} aria-expanded={terminalOpen} data-testid="install-details"
          className="self-start text-xs text-mut hover:text-ink">
          {terminalOpen ? 'Hide terminal output' : 'Show terminal output'}
        </button>
      )}
      {phase !== 'ready' && (
        <div className={terminalOpen ? 'h-[220px] flex flex-col overflow-hidden rounded-lg bg-term' : 'fixed -left-[10000px] top-0 w-[780px] h-[360px] flex flex-col'}
          inert={!terminalOpen} aria-hidden={terminalOpen ? undefined : true} data-testid="install-terminal" data-open={String(terminalOpen)}>
          <TerminalView key={attempt} className="flex-1" reconnectSignal={reconnectSignal} onState={setState} onInfo={setInfo} onError={setErr}
            open={typed
              ? { shell: true, type: typed.type ?? (typed.installerId ? null : typed.command), installerId: typed.installerId || null, wslDistro: typed.distro || null,
                label: setupTitle(action, tool) }
              : { start }} />
        </div>
      )}
      {phase === 'failed' && terminalOpen && <div className="text-xs text-mut" data-testid="install-exit-note">{info?.exit_note}</div>}
    </div>
  )
}
