// Settings › Connection keys(D491) - MCP 로 Nabla 에 붙는 연결 하나하나와, 연결마다 능력을 켜고 끄는 스위치. 일을 시작하기 전에 묻는가(D763)도 여기서 고른다.
//
// 지금까지 연결 · 열쇠는 CLI(`nabla connections …`)와 API 로만 다뤘고 화면에는 읽기 전용 Personal agents 구역뿐이었다. 터미널 범위는 이 PC 에서 코드를 돌리는 문이라 사람이 **무엇이 켜졌는지
// 보고 직접 켜는** 자리가 필요하다 - 여기가 그 자리다. 스위치는 기본 꺼짐이고, 켤 때는 무엇이 열리는지 말하는 확인 상자를 한 번 지난다. 끌 때는 확인이 없다(닫는 쪽은 늘 바로 된다).
// 저장은 **누르는 순간 서버에서 다시 읽은** 연결 문서의 `can.terminal` 만 고쳐 `PUT` 한다(서버가 그 꼴을 받는다) - 서버의 `PUT` 은 문서 전체를 갈아 끼우고 판 검사가 없어서, 목록을 읽은 뒤
// CLI · 다른 창에서 바뀐 다른 능력 · 허용 목록을 이 화면의 낡은 사본으로 되돌리면 안 된다. 사람 확인(`require_human`)은 서버가 한다: 승인 정책이 켜져 있으면 브라우저 세션만 되고, 이 화면은
// 브라우저 세션이다. 열린 터미널은 끄는 것으로 죽지 않는다 - 열쇠의 문만 닫히고, 열린 터미널은 사이드바에서 사람이 직접 닫는다.
// 열쇠 원문은 어디에도 없다: 발급 · 회전은 CLI 의 일이고 여기서는 열쇠가 있는지와 언제 발급됐는지만 보인다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import FoldRow from '../../components/FoldRow.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import Switch from '../../components/Switch.jsx'
import { nameFromId } from '../../lib/format.js'
import { IconKey, IconX } from '../../components/icons.jsx'
import { ConnectLogo } from '../agent-hub/connect/ConnectParts.jsx'
import { messagesAvailable, messagesOn, messagesQuestion, pairQuestion, pairedIds, peersOf, resolveMessagesToggle, resolvePeers } from '../../lib/networkMail.js'
import { DONT_ASK, DONT_ASK_CHATS, START_CHOICES, dontAskQuestion, saveStartMode, startChoices, startMode } from '../../lib/assistantStart.js'
import { AGENTS_DESCRIPTION, SCOPE_NAMES, agentsAvailable, agentsOn, agentsQuestion, resolveAgentsToggle,
  browserOn, browserQuestion, chatsAvailable, chatsOn, chatsQuestion, devLoopAvailable, devLoopOn, devLoopQuestion, enableQuestion, keyText,
  resolveBrowserToggle, resolveChatsToggle, resolveDevLoopToggle, resolveThreadsToggle, resolveToggle, terminalAvailable, terminalOn,
  threadsAvailable, threadsOn, threadsQuestion } from '../../lib/terminalScope.js'

const NOT_SAVED = "Couldn't save the change"
const UNASKED = new Set([DONT_ASK, DONT_ASK_CHATS])
// 연결 한 줄의 능력 스위치들 - 켤 때만 무엇이 열리는지 묻고 끄는 것은 바로 된다. 이 연결이 켤 수 없는 능력에는 스위치가 없다.
//   Messages(D592) 짝 · 같은 주인의 에이전트와 메시지 · Chats(D587) Chat 대화를 열고 이어 시킨다 · Coding threads(D761) Chat 의 스레드를 보고 열고 보낸다 ·
//   Projects(D629) 프로젝트를 읽고 더하고 worktree 를 만든다 · Web tabs(D554) · Terminals(D491)
const SCOPES = [
  { key: 'messages', testId: 'messages', can: messagesAvailable, on: messagesOn, question: messagesQuestion, resolve: resolveMessagesToggle, confirm: 'Allow messages' },
  { key: 'chat_operate', testId: 'chats', can: chatsAvailable, on: chatsOn, question: chatsQuestion, resolve: resolveChatsToggle, confirm: 'Allow chats' },
  { key: 'agents', testId: 'agents', can: agentsAvailable, on: agentsOn, question: agentsQuestion, resolve: resolveAgentsToggle, confirm: 'Allow agents', desc: AGENTS_DESCRIPTION },
  { key: 'threads', testId: 'threads', can: threadsAvailable, on: threadsOn, question: threadsQuestion, resolve: resolveThreadsToggle, confirm: 'Allow threads' },
  { key: 'dev_loop', testId: 'dev-loop', can: devLoopAvailable, on: devLoopOn, question: devLoopQuestion, resolve: resolveDevLoopToggle, confirm: 'Allow projects' },
  { key: 'browser', testId: 'browser', can: terminalAvailable, on: browserOn, question: browserQuestion, resolve: resolveBrowserToggle, confirm: 'Allow web tabs' },
  { key: 'terminal', testId: 'terminal', can: terminalAvailable, on: terminalOn, question: enableQuestion, resolve: resolveToggle, confirm: 'Allow terminals' },
]

function isResearchConnection(conn) {
  return Boolean(conn?.can?.research_scan === true || String(conn?.id || '').startsWith('research-scan-'))
}

export default function ConnectionKeys({ askConfirm, onReady = null }) {
  const [rows, setRows] = useState(null)        // null = 읽는 중 · [{conn, key}]
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')          // 저장 중인 연결 id
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  const load = () => {
    setErr('')
    return api.connections().then(async ({ connections: list = [] }) => {
      const live = list.filter((c) => c && typeof c.id === 'string' && !c.revoked_at)
      // 열쇠 상태는 발급 · 회전 시각뿐이다(원문 · 해시는 오지 않는다). 못 읽은 연결은 '열쇠 없음' 으로 보이게 둔다 - 연결 목록 자체는 막지 않는다
      const keys = await Promise.all(live.map((c) => api.connectionKey(c.id).then((r) => r.key).catch(() => null)))
      setRows(live.map((conn, i) => ({ conn, key: keys[i] })))
    }).catch(() => setErr("Couldn't load connections")).finally(() => onReadyRef.current?.())
  }
  useEffect(() => { load() }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  // 스위치는 모두 같은 길이다 - 켤 때 묻고, 저장 직전에 다시 읽어 그 능력 칸만 고친다
  const toggle = async (row, scope) => {
    const id = row.conn.id
    const on = !scope.on(row.conn)
    if (on) {
      const q = scope.question(label(id), row.conn)
      if (!(await askConfirm(q.title, { hint: q.hint, confirmLabel: scope.confirm, danger: true }))) return
    }
    setBusy(id); setErr('')
    try {
      // 확인 상자를 기다리는 동안에도 문서는 바뀔 수 있다 - 저장 직전에 다시 읽고 터미널 칸만 고친다
      const plan = scope.resolve(await api.connection(id), on)
      const saved = plan.skip ? plan.doc : await api.putConnection(id, plan.doc)
      setRows((all) => all.map((r) => (r.conn.id === id ? { ...r, conn: saved } : r)))
    } catch { setErr(NOT_SAVED) }
    finally { setBusy('') }
  }

  // 짝(D592) - 어느 한쪽 문서에 적히면 두 방향이다. 저장 직전에 다시 읽어 `allow.message_peers` 한 칸만 고친다.
  // 짓기는 이 연결의 문서에만 적는다(두 연결이 서로의 대화 제목을 보게 되므로 한 번 묻는다). 풀기는 적힌 쪽 문서 모두에서 지운다 - 한쪽만 지우면 짝이 남는다
  const savePeers = async (id, change) => {
    const plan = resolvePeers(await api.connection(id), change)
    return plan.skip ? plan.doc : api.putConnection(id, plan.doc)
  }
  const pair = async (row, peer) => {
    const id = row.conn.id
    const q = pairQuestion(label(id), label(peer))
    if (!(await askConfirm(q.title, { hint: q.hint, confirmLabel: 'Pair them' }))) return
    setBusy(id); setErr('')
    try {
      const saved = await savePeers(id, { add: [peer] })
      setRows((all) => all.map((r) => (r.conn.id === id ? { ...r, conn: saved } : r)))
    } catch { setErr(NOT_SAVED) }
    finally { setBusy('') }
  }
  const unpair = async (row, peer) => {
    const id = row.conn.id
    setBusy(id); setErr('')
    try {
      const saved = {}
      const other = rows.find((r) => r.conn.id === peer)?.conn
      if (peersOf(row.conn).includes(peer)) saved[id] = await savePeers(id, { remove: [peer] })
      if (other && peersOf(other).includes(id)) saved[peer] = await savePeers(peer, { remove: [id] })
      setRows((all) => all.map((r) => (saved[r.conn.id] ? { ...r, conn: saved[r.conn.id] } : r)))
    } catch { setErr(NOT_SAVED) }
    finally { setBusy('') }
  }

  // 일을 시작하기 전에 묻는가(D763, lib/assistantStart.js) - 묻지 않기를 고를 때만 한 번 확인한다
  const chooseStart = async (row, mode) => {
    const id = row.conn.id
    if (mode === DONT_ASK) {
      const q = dontAskQuestion(label(id))
      if (!(await askConfirm(q.title, { hint: q.hint, confirmLabel: q.confirmLabel, danger: true }))) return
    }
    setBusy(id); setErr('')
    try {
      const saved = await saveStartMode(api, row.conn, mode)
      setRows((all) => all.map((r) => (r.conn.id === id ? { ...r, conn: saved } : r)))
    } catch { setErr(NOT_SAVED) }
    finally { setBusy('') }
  }

  const ids = rows?.map(({ conn }) => conn.id) || []
  const label = (id) => nameFromId(id, ids)
  return (
    <section className="space-y-3" data-testid="connection-keys" aria-label="Connection keys">
      <div className="flex items-center gap-1.5">
        <h3 className="text-base font-medium text-ink">Connection keys</h3>
        <InfoTip label="Connection keys" text="Grant access only to trusted connections. Turning access off leaves existing sessions open." />
      </div>
      {err && <p role="alert" className="text-sm text-err">{err} <button className="btn-secondary btn-sm" onClick={load}>Retry</button></p>}
      {!rows && !err && <ActivityIndicator label="Loading connections" className="text-sm text-dim" />}
      {rows && rows.length === 0 && (
        <div className="settings-group"><p className="settings-row text-sm text-mut" data-testid="connection-keys-empty">No connections</p></div>
      )}
      {rows && rows.length > 0 && (
        <ul className="settings-group" data-testid="connection-list">
          {rows.map((row) => {
            const { conn } = row
            const paired = pairedIds(conn, rows.map((r) => r.conn))
            const scopes = SCOPES.filter((scope) => scope.can(conn))
            const start = isResearchConnection(conn) || conn.kind === 'service' ? null : startMode(conn)
            const flip = { row, disabled: busy === conn.id }
            return (
              // 접힌 줄은 이름과 이 연결에 열어 준 것만 보인다 - 묻지 않고 시작하는 연결이면 그 말이 먼저다. 서비스 · 종류는 이름의 툴팁이다
              <li key={conn.id} data-testid="connection-row" data-connection={conn.id}>
                <FoldRow lead={<ConnectLogo service={conn.service} icon={IconKey} size={24} />} title={label(conn.id)} titleTestId="connection-name"
                  hint={`${nameFromId(conn.service || 'other')} · ${nameFromId(conn.kind || 'local')}`}
                  note={[UNASKED.has(start) && START_CHOICES[start].label, ...scopes.filter((scope) => scope.on(conn)).map((scope) => SCOPE_NAMES[scope.key])].filter(Boolean).join(', ')}>
                  {start && (
                    <label className="settings-row">
                      <span className="settings-row-title">Before starting work</span>
                      <select className="input w-auto" value={start} disabled={busy === conn.id} data-testid="start-mode"
                        aria-label={`Before ${label(conn.id)} starts work`} title={START_CHOICES[start].title} onChange={(e) => chooseStart(row, e.target.value)}>
                        {startChoices(conn).map((id) => <option key={id} value={id}>{START_CHOICES[id].label}</option>)}
                      </select>
                    </label>
                  )}
                  {scopes.map((scope) => (
                    <SwitchLine key={scope.key} {...flip} title={SCOPE_NAMES[scope.key]} desc={scope.desc} label={`${SCOPE_NAMES[scope.key]} for ${label(conn.id)}`}
                      testId={`${scope.testId}-scope-toggle`} on={scope.on(conn)} onChange={() => toggle(row, scope)} />
                  ))}
                  {messagesOn(conn) && <Peers row={row} rows={rows} paired={paired} label={label} busy={busy === conn.id} pair={pair} unpair={unpair} />}
                  <p className="settings-row settings-row-desc" data-testid="connection-key-status">{keyText(row.key)}</p>
                </FoldRow>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function SwitchLine({ title, desc, label, on, disabled, testId, onChange }) {
  return (
    <label className="settings-row cursor-pointer">
      <span className="settings-row-title" title={desc}>{title}</span>
      <Switch checked={on} disabled={disabled} aria-label={label} testId={testId} data-on={on ? 'true' : 'false'} onChange={onChange} />
    </label>
  )
}

// 이 연결이 메시지를 주고받는 짝(D592) - 이름마다 풀기 단추가 붙고, 더할 수 있는 연결이 남았으면 고르는 칸이 끝에 선다
function Peers({ row, rows, paired, label, busy, pair, unpair }) {
  const { conn } = row
  const options = rows.map((r) => r.conn).filter((peer) => peer.id !== conn.id && messagesAvailable(peer) && !paired.includes(peer.id)).map((peer) => peer.id)
  return (
    <div className="settings-row flex-wrap" data-testid="message-peers">
      {paired.length > 0 && <span className="settings-row-title">Paired with</span>}
      <span className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
        {paired.map((peer) => (
          <span key={peer} className="inline-flex items-center gap-1 text-sm text-ink" data-testid="message-peer" data-peer={peer}>
            {label(peer)}
            <button type="button" className="icon-btn" disabled={busy} aria-label={`Unpair ${label(conn.id)} and ${label(peer)}`}
              title={`Unpair ${label(conn.id)} and ${label(peer)}`} data-testid="message-peer-remove" onClick={() => unpair(row, peer)}>
              <IconX size={12} />
            </button>
          </span>
        ))}
        {options.length > 0 && (
          <select className="input w-auto" value="" disabled={busy} aria-label={`Pair ${label(conn.id)} with another connection`}
            data-testid="message-peer-add" onChange={(e) => { if (e.target.value) pair(row, e.target.value) }}>
            <option value="">Pair with…</option>
            {options.map((id) => <option key={id} value={id}>{label(id)}</option>)}
          </select>
        )}
      </span>
    </div>
  )
}
