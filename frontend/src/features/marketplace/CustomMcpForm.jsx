// Custom MCP 창 - 카탈로그에 없는 MCP 서버를 직접 더한다: 명령(stdio: 명령 · 인자 · env) 또는 원격 주소(HTTP: URL · 머리). 더하는 자리는 이 창을 연 에이전트
// 하나뿐이다(D517 결정 7 - 연결은 에이전트마다 하고 여러 에이전트에 한 번에 더하지 않는다). 고르는 목록이 없고, `Agent` 구역은 그 에이전트와 이 이름의 앱이 이미
// 있는지(있으면 그 연결의 상태) · 그 에이전트의 경고를 보인다.
//
// **설정 값은 모두 비밀로 다루고, 비밀인지 고르는 칸은 없다**(agent-apps-gallery PRD §3.1 · §5.1 · §6.1 의 1). 명령 · 인자 하나하나 · env 값 · URL · 머리 값은 모두
// 가린 비제어 칸(`MaskedInput`)이다 - 값은 React 상태 · props 에 들지 않고 DOM 속성으로 직렬화되지 않으며(`outerHTML` 에 없다) 저장소 · URL · 콘솔 · 오류 문구로도 가지 않는다.
// 칸은 `fields`(열쇠 -> input)로만 닿고 값은 점검할 때와 보내는 순간에만 읽힌다. 서버가 정의 전체를 OS 키링의 한 칸에 두고 기록에는 서버가 지은 요약만 남기므로
// 화면도 넣은 값을 다시 보이지 않는다(고치려면 다시 넣는다). 보이는 칸은 앱 이름 · 설명 · env 이름 · 머리 이름뿐이다. 값을 무늬로 거르는 판정도 없다 -
// 무늬에 안 걸리는 불투명한 값(세션 열쇠 · 웹훅 경로)이 그 판정을 지나 새는 길이 됐다.
// 두 전송의 칸은 늘 같이 마운트돼 있고 고르지 않은 쪽은 `hidden` 이다: Command 와 HTTP 를 오가도 쓴 값이 남고, 점검 · 본문은 고른 쪽만 읽는다.
// 줄을 지우면 그 칸이 값과 함께 사라지고, 창을 닫으면 모두 사라진다.
//
// 저장하지 않은 작업 보호(useDirtyGuard)에는 오르지 않는다 - 그 등록 목록은 거버넌스 시험(소유 밖)이 고정으로 센다. 짧게 쓰고 닫는 창이다.
import { useId, useRef, useState } from 'react'
import { HarnessMark } from '../../components/AgentAvatar.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import StateWord from '../../components/StateWord.jsx'
import { IconPlus, IconX } from '../../components/icons.jsx'
import AgentFace from './AgentFace.jsx'
import MaskedInput from './MaskedInput.jsx'
import { VALUE_PROBLEMS, appsErrorLine, checkCustom, customBody, customId, customTarget, downloadsAtRuntime } from './catalogView.js'
import { addApp, refreshAgents } from './useApps.js'

let rowSeq = 0
const newRow = () => ({ id: ++rowSeq, name: '' })      // 줄의 상태는 id 와 보이는 이름뿐이다 - 값은 칸에만 있다

const TRANSPORTS = [{ value: 'stdio', label: 'Command' }, { value: 'http', label: 'HTTP' }]
const KIND = {
  arg: { noun: 'Argument', add: 'Add argument', placeholder: 'Argument' },
  env: { noun: 'Variable', name: 'Variable name', add: 'Add variable', placeholder: 'Value' },
  header: { noun: 'Header', name: 'Header name', add: 'Add header', placeholder: 'Value' },
}

function Field({ id, label, optional = false, problem = '', children }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-mut">{label}{optional && <span className="font-normal text-dim"> (optional)</span>}</label>
      {children}
      {problem && <p id={`${id}-problem`} role="alert" className="mt-1 text-xs text-err">{problem}</p>}
    </div>
  )
}

// 줄 목록 - 인자는 가린 칸 하나, env · 머리는 보이는 이름 칸 + 가린 값 칸이다. 값 칸은 `field(열쇠)` 가 준 ref 로만 닿는다
function Rows({ kind, rows, setRows, field, problems = {}, onInput }) {
  const k = KIND[kind]
  const rename = (id, name) => setRows((cur) => cur.map((r) => (r.id === id ? { ...r, name } : r)))
  // 마지막 줄을 지우면 새 빈 줄이 선다 - id 가 바뀌어 옛 칸은 값과 함께 사라진다
  const drop = (id) => setRows((cur) => (cur.length > 1 ? cur.filter((r) => r.id !== id) : [newRow()]))
  return (
    <div className="space-y-2" data-testid={`custom-${kind}-rows`}>
      {rows.map((row, i) => (
        <div key={row.id} data-testid={`custom-${kind}-row`}>
          <div className="flex items-center gap-2">
            {k.name && (
              <input className="input w-[34%] min-w-0" placeholder={k.name} aria-label={`${k.noun} ${i + 1} name`} value={row.name}
                autoComplete="off" spellCheck={false} onChange={(e) => rename(row.id, e.target.value)} />
            )}
            <MaskedInput inputRef={field(`${kind}:${row.id}`)} className="flex-1" placeholder={k.placeholder}
              label={k.name ? `${k.noun} ${i + 1} value` : `${k.noun} ${i + 1}`} onInput={onInput} />
            <IconButton label={`Remove ${k.noun.toLowerCase()} ${i + 1}`} icon={IconX} onClick={() => drop(row.id)} />
          </div>
          {problems[row.id] && <p role="alert" className="mt-1 text-xs text-err">{problems[row.id]}</p>}
        </div>
      ))}
      <button type="button" className="btn-ghost btn-sm" onClick={() => setRows((cur) => [...cur, newRow()])}><IconPlus size={14} /> {k.add}</button>
    </div>
  )
}

/**
 * agent - 이 창을 연 에이전트의 Apps 기록(`agentRow`) - 더하는 자리는 이 하나다. stale - 그 기록을 다시 읽지 못했을 때의 오류(이미 읽은 것이 낡았을 수 있다), 아니면 null.
 */
export default function CustomMcpForm({ agent, stale = null, onClose, onAdded }) {
  const uid = useId()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [transport, setTransport] = useState('stdio')
  const [args, setArgs] = useState(() => [newRow()])
  const [env, setEnv] = useState(() => [newRow()])
  const [headers, setHeaders] = useState(() => [newRow()])
  const [downloads, setDownloads] = useState(false)      // 명령이 실행 때 내려받을 수 있는가 - 명령 칸의 입력에서 판정하고 참 · 거짓만 둔다
  const [attempted, setAttempted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [, setTick] = useState(0)
  const fields = useRef(new Map())                       // 열쇠(`command` · `url` · `arg:<줄>` · `env:<줄>` · `header:<줄>`) -> 가린 칸

  const id = customId(name)
  // 이름이 곧 앱 id 다 - 그 에이전트에 같은 id 의 앱이 이미 있으면(`added`) 더하지 않는다(서버도 409 로 거절한다)
  const target = customTarget(id, agent)
  const ready = target.status === 'ready'

  // 칸이 붙으면 표에 넣고 떨어지면(줄을 지움 · 창을 닫음) 뺀다
  const field = (key) => (el) => { if (el) fields.current.set(key, el); else fields.current.delete(key) }
  const valueOf = (key) => fields.current.get(key)?.value ?? ''
  // 고른 전송의 칸만 읽어 지은 폼 - 점검과 본문에 넘기고 어디에도 두지 않는다
  const readForm = () => (transport === 'stdio'
    ? { name, description, transport, command: valueOf('command'), args: args.map((r) => valueOf(`arg:${r.id}`)),
        env: env.map((r) => ({ id: r.id, name: r.name, value: valueOf(`env:${r.id}`) })) }
    : { name, description, transport, url: valueOf('url'), headers: headers.map((r) => ({ id: r.id, name: r.name, value: valueOf(`header:${r.id}`) })) })
  // 점검은 그릴 때마다 칸에서 값을 읽어 돌리고, 값을 되풀이하지 않는 고정 문구만 쓴다(옛 hasSecret 이 DOM 을 읽던 길과 같다). 값은 이 렌더의 지역 값으로 잠깐 있을 뿐
  // 상태 · props 에 들지 않는다. 가린 칸은 비제어라 React 가 입력을 모른다 - 입력마다 `bump` 가 다시 그려 문구가 지금 칸을 따른다(칸이 붙기 전의 첫 그림은 빈 값으로 읽는다)
  const check = checkCustom(readForm())
  const bump = () => setTick((n) => n + 1)
  // 빈 칸을 처음부터 빨갛게 칠하지 않는다 - 칸의 문제는 첫 제출을 시도한 뒤에 보인다. 줄은 이름 규칙(글자 · 겹침)이 바로 보이고 값에 기대는 문제가 시도 뒤에 보인다
  const fieldProblem = (message) => (attempted ? message : '')
  const rowProblems = (map) => Object.fromEntries(Object.entries(map).map(([key, message]) => [key, attempted || !VALUE_PROBLEMS.includes(message) ? message : '']))

  const submit = async () => {
    if (busy) return
    setAttempted(true)
    const form = readForm()
    if (!checkCustom(form).ok || !ready) return
    setBusy(true); setError('')
    try {
      await addApp(customBody(form, [agent.id]))
      onAdded()
    } catch (e) {
      setError(appsErrorLine(e, `add ${name.trim() || 'this app'}`))
      setBusy(false)
    }
  }

  return (
    <Modal portal onClose={onClose} label="Custom MCP" size="lg" padded boxTestId="custom-mcp-form" className="max-h-[90vh] flex flex-col">
      <ModalHeader title="Custom MCP" onClose={onClose} />
      <form className="flex min-h-0 flex-1 flex-col" onSubmit={(e) => { e.preventDefault(); submit() }} noValidate>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
          <Field id={`${uid}-name`} label="Name" problem={fieldProblem(check.name)}>
            <input id={`${uid}-name`} className="input" value={name} autoComplete="off" spellCheck={false} onChange={(e) => setName(e.target.value)}
              aria-invalid={!!fieldProblem(check.name)} aria-describedby={`${uid}-name-problem`} />
          </Field>
          <Field id={`${uid}-description`} label="Description" optional>
            <input id={`${uid}-description`} className="input" value={description} autoComplete="off" onChange={(e) => setDescription(e.target.value)} />
          </Field>

          <div>
            <p className="mb-1 text-xs font-medium text-mut">Connection</p>
            <SegTabs value={transport} onChange={setTransport} options={TRANSPORTS} label="Connection type" testId="custom-transport" />
          </div>

          <div className="space-y-4" hidden={transport !== 'stdio'} data-testid="custom-stdio">
            <Field id={`${uid}-command`} label="Command" problem={fieldProblem(check.command)}>
              <MaskedInput id={`${uid}-command`} inputRef={field('command')} invalid={!!fieldProblem(check.command)} describedBy={`${uid}-command-problem`}
                onInput={(e) => { setDownloads(downloadsAtRuntime(e.currentTarget.value)); bump() }} />
            </Field>
            {downloads && (
              <p className="text-xs text-mut" role="status" data-testid="custom-download-warning">This command may download software when it runs</p>
            )}
            <div>
              <p className="mb-1 text-xs font-medium text-mut">Arguments<span className="font-normal text-dim"> (optional)</span></p>
              <Rows kind="arg" rows={args} setRows={setArgs} field={field} onInput={bump} />
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-mut">Environment</p>
              <Rows kind="env" rows={env} setRows={setEnv} field={field} problems={rowProblems(check.env)} onInput={bump} />
            </div>
          </div>
          <div className="space-y-4" hidden={transport !== 'http'} data-testid="custom-http">
            <Field id={`${uid}-url`} label="URL" problem={fieldProblem(check.url)}>
              <MaskedInput id={`${uid}-url`} inputRef={field('url')} invalid={!!fieldProblem(check.url)} describedBy={`${uid}-url-problem`} onInput={bump} />
            </Field>
            <div>
              <p className="mb-1 text-xs font-medium text-mut">Headers</p>
              <Rows kind="header" rows={headers} setRows={setHeaders} field={field} problems={rowProblems(check.headers)} onInput={bump} />
            </div>
          </div>

          <section data-testid="custom-agent">
            <h3 className="mb-2 text-xs font-medium text-mut">Agent</h3>
            {stale && (
              <div className="mb-2 flex items-start gap-3" role="status" data-testid="custom-agent-stale">
                <p className="min-w-0 flex-1 text-xs text-mut">{appsErrorLine(stale, "refresh this agent's apps")} This may be out of date.</p>
                <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => refreshAgents(true)} data-testid="custom-agent-retry">Try again</button>
              </div>
            )}
            <div className="flex h-11 items-center gap-3 rounded-md border border-line px-3" data-testid="custom-agent-row" data-agent={agent.id} data-status={target.status}>
              <AgentFace id={agent.id} size={24} />
              <span className="flex min-w-0 flex-1 items-center gap-1.5 text-sm text-ink"><span className="truncate">{agent.name}</span><HarnessMark agentRef={agent.id} /></span>
              {target.state && (
                <StateWord tone={target.state.tone} className="shrink-0" data-testid="custom-agent-state">{target.state.label}</StateWord>
              )}
              {target.status === 'blocked' && <span className="min-w-0 max-w-[55%] truncate text-xs text-mut" title={target.reason}>{target.reason}</span>}
            </div>
            {target.status === 'added' && <p className="mt-1 text-xs text-mut" data-testid="custom-agent-added">An app with this name is already on {agent.name}</p>}
            {agent.warnings.length > 0 && (
              <ul className="mt-2 space-y-1" data-testid="custom-agent-warnings">
                {agent.warnings.map((w) => (
                  <li key={w} className="text-xs text-mut">{w}</li>
                ))}
              </ul>
            )}
          </section>
        </div>
        {error && <p role="alert" className="mt-3 text-xs text-err" data-testid="custom-error">{error}</p>}
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn-primary btn-lg" disabled={!ready || busy} aria-busy={busy} data-testid="custom-confirm">Add to {agent.name}</button>
        </ModalActions>
      </form>
    </Modal>
  )
}
