// 방의 입력칸(D766) - 글을 보내면 이 프로젝트에 새 세션이 열리고 그 세션이 흐름의 맨 아래에 선다. 방을 떠나지 않는다(D747 의 컴포저와 옛 New session 창을 갈음한다).
//   · 팀의 방에서는(D780 - `onSay`) 맨 앞의 고르기가 누구에게 보내는가다: `People` 은 이 방의 사람들에게 하는 말이고 에이전트는 그 에이전트의 새 세션이다. 말은 기다리지 않고 곧바로 흐름에 서며
//     나머지 고르기는 걷힌다. 방마다 마지막에 고른 쪽을 기억한다 - 고른 적이 없으면 이 PC 의 주인은 에이전트, 초대받은 사람은 People 이다. 에이전트를 부를 수 없는 사람에게는 고르기 없이 글칸만 선다.
//     People 에게 하는 말에서는 `@` 로 비서를 부른다(D911 - `assistants`, 이 PC 의 주인에게만 있다).
//   · 상대 - Chat 이 돌릴 수 있는 에이전트다(agentTargets.js - 방이 그려진 뒤 한 번 읽고, 낡았으면 글칸에 포커스가 오거나 고르기를 열 때 다시 읽는다). 마지막에 고른 상대를 기억하고, 쓸 수 없는 줄은 까닭과 함께 흐려진다.
//   · 자리 - Project folder(프로젝트의 첫 클론) · New worktree(엔진이 그 레포에 새 worktree 를 짓는다).
//   · 조직 프로젝트에서 공유 세션을 열 수 있으면(`canShare`) 누가 보는지를 고른다 - Only me(Chat 의 내 세션) · Everyone here(공유 세션 - 그 에이전트가 해도 되는 일을 함께 고른다).
//     멤버는 공유 세션만 연다(`onStart` 가 없다). 못 도는 조합의 까닭은 서버(`GET /api/shared-sessions/agents`)가 말한다.
//   · 조직 프로젝트면 `Working on` 이 무엇을 맡았는지 적는 칸(`team` 슬롯의 ClaimField)을 편다. 그 칸의 `gate` 가 시작 전에 겹침을 묻고 시작한 뒤 그 세션에 적는다.
//   · 계정이 바뀌었으면(409 `account_changed`) 보내지 않고 상대를 다시 고르게 한다. 답을 모르는 실패는 내 세션이든 공유 세션이든 같은 열쇠로 다시 보낸다(useSessionRequest).
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import AgentsHeaderMenu from '../../components/AgentsHeaderMenu.jsx'
import Skeleton, { useHold } from '../../components/Skeleton.jsx'
import { IconCheck, IconUsers } from '../../components/icons.jsx'
import Button from '../../components/ui/Button.jsx'
import { extensionSlot } from '../../lib/extensions.js'
import { plainErrorLine } from '../../lib/plainText.js'
import { TeamFace } from './AgentFace.jsx'
import MessageBox, { Unconfirmed } from './MessageBox.jsx'
import TargetLogo from './TargetLogo.jsx'
import { firstTarget, lastAgent, lastTo, notSetUp, recipientGroups, recipientNote, rememberAgent, rememberTo, usable, useChatTargets } from './agentTargets.js'
import { useDraft } from './drafts.js'
import { hostKey, useHomeComputer, useHostApi } from './hostApi.js'
import { useSessionRequest } from './model.js'

const WHERE = [{ value: 'root', label: 'Project folder' }, { value: 'worktree', label: 'New worktree' }]
const SEEN_BY = [{ value: 'private', label: 'Only me' }, { value: 'shared', label: 'Everyone here' }]
const MAY = [{ value: 'plan', label: 'Plan only' }, { value: 'edits', label: 'Edit files' }]
const NO_SHARED_AGENTS = 'No agents available for shared sessions.'
const CHANGED = 'The account changed. Select an agent again to continue.'
const NONE = []

const check = (on) => <IconCheck size={14} className={on ? 'text-ink' : 'invisible'} />

/** 입력칸 줄의 고르기 하나 - 단추의 글이 지금 값이고 누르면 고를 것이 펴진다. `options` 는 `{value, label, why?}` 이고 `why` 가 있으면 그 까닭과 함께 흐려진다 */
function Pick({ label, value, options, onChange, disabled, testId }) {
  const now = options.find((o) => o.value === value)
  return (
    <AgentsHeaderMenu variant="secondary" size="sm" align="left" label={now?.label || label} aria-label={`${label}: ${now?.label || 'not set'}`} menuLabel={label} disabled={disabled} testId={testId}
      items={options.map((o) => ({ id: o.value, label: o.label, checked: o.value === value, leading: check(o.value === value), disabled: !!o.why, title: o.why || undefined,
        testId: `${testId}-item`, onSelect: () => { if (o.value !== value) onChange(o.value) } }))} />
  )
}

/** 공유 세션을 맡길 수 있는 에이전트 `{rows, error}` 와 과금 분류(이 PC 의 주인만) - 공유 세션을 고른 동안만 읽는다 */
function useSharedAgents(wanted, owner) {
  const { agentOptions, billingClasses } = extensionSlot('team')
  const host = useHostApi()
  const [state, setState] = useState({ rows: null, error: '', billing: null })
  const [attempt, setAttempt] = useState(0)
  const reading = useRef(null)                          // 목록이 오기 전에 보내면 이 읽기를 기다린다
  useEffect(() => {
    if (!wanted) return undefined
    let stale = false
    reading.current = host.sharedSessionAgents().then((doc) => agentOptions(doc) || [])
    reading.current.then((rows) => { if (!stale) setState((s) => ({ ...s, rows, error: '' })) })
      .catch((e) => { if (!stale) setState((s) => ({ ...s, rows: s.rows || [], error: (e && e.message) || String(e) })) })
    if (owner && !host.at) api.spendAgents().then((doc) => { if (!stale) setState((s) => ({ ...s, billing: billingClasses(doc) })) }).catch(() => {})
    return () => { stale = true }
  }, [host, wanted, owner, attempt])  // eslint-disable-line react-hooks/exhaustive-deps
  return { ...state, reading, retry: () => setAttempt((n) => n + 1) }
}

/** `onStart(body, key)` 는 엔진 세션을 여는 모델의 동작(없으면 멤버 - 공유 세션만 연다), `onStarted(answer)` · `onShared(detail, {navigated})` 는 만들어진 뒤다.
 *  `onSay(글, 부른 비서들의 id)` 는 이 방의 사람들에게 하는 말이다(D780 - 기다리지 않는다. 없으면 말할 수 없는 방이다). `offline` 이면 상대의 PC 가 꺼져 있어 보내지 못한다 - 쓰던 글은 그대로 남는다.
 *  `onFirstPrompt(글, 주소)` 은 그 첫 글이다(제목 제안). `claims` 는 조직 프로젝트의 맡은 일 칸이 여는 길 `{onOpenThread, canOpenThread, onOpenShared}` 이고 없으면 그 칸이 없다.
 *  `warm` 이 참이 되면(방이 그려졌고 Chat 이 답한다) 상대 목록을 미리 읽어 누구에게 맡기는지 처음부터 보인다 */
export default function RoomComposer({ projectId, folderId = projectId, teamAgent, projectName = '', orgId = null, canShare = false, shareReady = true, engineReady = true, warm = false, focusKey = null, offline = false, onStart = null, onStarted, onShared, onSay = null, assistants = NONE, onFirstPrompt = () => {}, claims = null }) {
  const { ClaimField, agentGroups, billingNote } = extensionSlot('team')
  const host = useHostApi()
  const computer = useHomeComputer()?.computer || ''    // 이 방이 본인의 다른 컴퓨터에 있으면 그 이름
  const owner = !!onStart
  const asks = owner || canShare                        // 에이전트를 부를 수 있다
  const [last] = useState(() => lastTo(host, projectId))
  const [to, setTo] = useState(last.to || '')
  const people = !!onSay && (!asks || (to || (owner ? 'agent' : 'people')) === 'people')
  const [text, setText] = useDraft(hostKey(host, `room:${projectId}`))
  const [wanted, setWanted] = useState(warm || !!focusKey)      // 상대 목록을 읽을 때가 왔다
  const [kind, setKind] = useState('private')
  const [where, setWhere] = useState('root')
  const [picked, setPicked] = useState(last.shared ? '' : last.id || '')              // 사람이 고른 상대 - 비었으면 마지막에 고른 것이나 첫 상대(firstTarget)다
  const [reselect, setReselect] = useState(false)       // 계정이 바뀌어 사람이 다시 골라야 한다
  const [sharedPick, setSharedPick] = useState(last.shared ? last.id : '')
  const [permission, setPermission] = useState('plan')
  const [claiming, setClaiming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const request = useSessionRequest()
  const gate = useRef(null)
  const remembered = useMemo(() => lastAgent(host), [host])
  const shared = canShare && (!owner || kind === 'shared')
  const targets = useChatTargets(wanted && owner && !shared)
  const team = useSharedAgents(shared && wanted, owner)
  useEffect(() => { if (warm || focusKey) setWanted(true) }, [warm, focusKey])
  const touch = () => { setWanted(true); if (owner && !shared) targets.freshen() }
  const edit = () => { request.reset(); setError('') }

  // 상대 - 사람이 고른 것이 지금 쓸 수 없게 됐으면 다른 것으로 바꿔 시작하지 않는다
  const targetIn = (list) => {
    const open = list.filter(usable)
    if (picked) return open.find((t) => t.id === picked) || null
    return reselect ? null : open.find((t) => t.id === teamAgent) || open.find((t) => t.id === remembered?.id) || firstTarget(open)
  }
  const target = targetIn(targets.rows || [])
  const none = targets.rows !== null && !targets.rows.some(usable)
  const agent = target || (targets.rows === null && !reselect && remembered?.name ? remembered : null)

  // 공유 세션의 상대 - 두 단이 다 막힌 에이전트는 고를 수 없다. 고른 단이 막혔으면 열린 단으로 내려간다
  const blocked = (row) => MAY.every((m) => !!row.permissions[m.value])
  const mates = team.rows || []
  const mateIn = (rows) => rows.find((row) => row.id === sharedPick) || rows.find((row) => !blocked(row)) || null
  const levelOf = (row) => [permission, ...MAY.map((m) => m.value)].find((v) => !row?.permissions[v]) || permission
  const mate = mateIn(mates)
  const level = levelOf(mate)
  const refused = mate?.permissions[level] || ''

  const send = async (retry = request.uncertain, called = NONE) => {
    const prompt = text.trim()
    if (people) { onSay(prompt, called); setText(''); return }
    setBusy(true); setError('')
    try {
      const claim = claiming ? gate.current : null
      if (claim?.before && !(await claim.before())) return
      // 클레임 저장의 실패는 이미 만든 세션을 막지 않는다
      const settle = async (address) => { try { return await claim?.after?.({ address }) } catch { return null } }
      if (shared) {
        const chosen = team.rows === null ? mateIn(await team.reading.current || []) : mate
        if (!chosen || chosen.permissions[levelOf(chosen)]) return
        const body = { project_id: folderId, ...(folderId !== projectId ? { child: projectId } : {}), agent_id: chosen.id, text: prompt, permission: levelOf(chosen) }
        const detail = await request.run(retry, (key) => host.createSharedSession({ ...body, request_id: key }), 'id')
        onFirstPrompt(prompt, 'shared:' + detail.id)
        const after = await settle(`shared:${detail.id}`)
        onShared(detail, { navigated: after?.navigated === true })
      } else {
        const chosen = targets.rows === null ? targetIn(await targets.reload()) : target
        if (!chosen) return
        const answer = await request.run(retry, (key) => onStart({ agent: { id: chosen.id, accountVersion: chosen.accountVersion }, where, text: prompt }, key), 'threadId')
        rememberAgent(host, chosen)
        onFirstPrompt(prompt, 'thread:' + answer.threadId)
        await settle(`thread:${answer.threadId}`)
        onStarted(answer)
      }
      setText(''); setClaiming(false)
    } catch (e) {
      if (!shared && e?.code === 'account_changed') {
        await targets.reload()
        setPicked(''); setReselect(true); setError(CHANGED)
      } else setError(!shared && notSetUp(e, !!computer) ? `Chat is not set up on ${computer || 'this computer'}.` : (e && e.message) || String(e))
    } finally {
      setBusy(false)
    }
  }

  const turnTo = (next, id) => { if (!orgId) return; setTo(next); rememberTo(host, projectId, next, id, shared) }
  const loading = [{ id: 'loading', label: 'Loading agents', disabled: true }]
  const logo = (t) => {
    if (t.kind !== 'team') return t.kind === 'specialized' ? <AgentAvatar agentRef={t.id} size={16} /> : <TargetLogo target={t} />
    return <TeamFace teamId={t.teamId} name={t.name} size={20} />
  }
  const chatItems = targets.rows === null ? loading : targets.rows.map((t) => ({
    id: t.id, kind: t.kind, leadName: t.leadName, label: t.name, checked: !people && t.id === target?.id, disabled: !usable(t), title: t.refusal?.message ? plainErrorLine(t.refusal.message) : [t.providerName, t.accountName].filter(Boolean).join(' · ') || undefined,
    leading: logo(t), testId: 'room-agent-item', onSelect: () => { edit(); setPicked(t.id); setReselect(false); rememberAgent(host, t); turnTo('agent', t.id) },
  }))
  const mateItem = (row) => ({
    id: row.id, label: row.name, checked: !people && row.id === mate?.id, disabled: blocked(row), title: blocked(row) ? row.permissions.plan : undefined,
    leading: <AgentAvatar agentRef={row.id} size={16} />, testId: 'room-agent-item', onSelect: () => { edit(); setSharedPick(row.id); turnTo('agent', row.id) },
  })
  const peopleItem = onSay ? (
    { id: 'people', kind: 'people', label: projectName ? 'Everyone in ' + projectName : 'Everyone here', checked: people, leading: <IconUsers size={16} />, testId: 'room-people-item', onSelect: () => { setError(''); turnTo('people') } }
  ) : null
  const groups = agentGroups(mates, team.billing)
  // 조직의 방은 아래에서 Teams · Agents · People 로 나눈다. 그 밖의 방에서는 과금 묶음의 머리가 선다(D612)
  const mateItems = team.rows === null ? loading : !groups ? mates.map(mateItem)
    : groups.flatMap((g) => [...(!orgId && groups.length > 1 ? [{ type: 'heading', id: g.key, label: g.label }] : []), ...g.agents.map(mateItem)])
  const items = shared ? mateItems : chatItems
  const recipients = !orgId ? items : recipientGroups(items, peopleItem).flatMap(({ name, rows }) => [
    { type: 'heading', id: name, label: name },
    ...rows.map((item) => item === loading[0] ? item : {
      ...item,
      label: <span className="min-w-0 flex-1 text-left">
        <span className="block truncate" title={item.label}>{item.label}</span>
        <span className="block truncate text-xs text-mut" title={recipientNote(item)}>{recipientNote(item)}</span>
      </span>,
      trailing: check(item.checked),
    }),
  ])
  const face = shared ? mate && <AgentAvatar agentRef={mate.id} size={16} /> : agent && logo(agent)
  const name = people ? 'People' : (shared ? mate?.name : agent?.name) || (reselect ? 'Select an agent' : 'Agent')
  const wantsTargets = wanted || warm || !!focusKey
  // 상대의 이름은 방을 읽고 목록을 읽은 뒤에 온다 - 그만큼 기다려 이름이 바뀌며 옆 단추를 밀지 않게 한다
  const picksReady = useHold(shareReady && (people || (shared ? team.rows !== null : (engineReady && (!wantsTargets || targets.rows !== null || !!agent)))), 2500)
  const cost = shared && owner && mate && team.billing ? billingNote(team.billing.get(mate.id)) : ''

  const retryLine = (line, again, testId) => (
    <span className="flex items-center gap-2 text-xs text-mut"><span className="min-w-0 flex-1" data-testid={testId}>{line}</span><Button variant="ghost" size="sm" onClick={again}>Retry</Button></span>
  )
  const note = people ? null : request.uncertain ? <Unconfirmed line="Couldn't confirm the session started" again="Create another session" busy={busy} onAgain={() => send(false)} />
    : error ? <span role="alert" className="text-xs text-err" data-testid="room-composer-error">{error}</span>
    : !shared && none ? retryLine(targets.error || (computer ? `Connect an agent on ${computer} to start a session.` : 'Connect an agent in Agent Hub to start a session.'), targets.reload, 'room-no-agents')
      : shared && team.rows && !mates.some((row) => !blocked(row)) ? retryLine(team.error || NO_SHARED_AGENTS, team.retry, 'room-no-agents')
        : cost ? <span className="text-xs text-dim" data-testid="room-billing">{cost}</span> : null

  return (
    <div className="room-composer">
      {claiming && !people && ClaimField && (
        <ClaimField orgId={orgId} projectId={folderId} disabled={busy} gate={gate} onOpenThread={claims?.onOpenThread || null} canOpenThread={claims?.canOpenThread || null}
          onOpenShared={claims?.onOpenShared || null} onClose={() => setClaiming(false)} />
      )}
      <MessageBox label={people ? `Message people in ${projectName || 'this project'}` : `New session in ${projectName || 'this project'}`} placeholder={!people ? 'Ask an agent to work here' : assistants.length ? 'Message people here or @ an assistant' : 'Message people here'}
        value={text} busy={busy} focusKey={focusKey} testId="room-composer" retry={!people && request.uncertain ? 'Opens the session if it already started' : ''}
        ready={!offline && (people || (shared ? team.rows === null || (!!mate && !refused) : targets.rows === null ? !reselect : !!target))}
        onFocus={touch} onChange={(next) => { edit(); setWanted(true); setText(next) }} onSend={(called) => send(undefined, called)} assistants={people ? assistants : NONE} note={note}
        bar={asks && (picksReady ? (
          <>
            <AgentsHeaderMenu variant="secondary" size="sm" align="left" aria-label={`${onSay ? 'Send to' : 'Agent'}: ${name}`} menuLabel={onSay ? 'Send to' : 'Agent'} disabled={busy} testId="room-agent"
              onOpenChange={(open) => { if (open) touch() }} long={!!orgId} items={recipients}
              label={<>{orgId && 'To'}{people ? <IconUsers size={16} /> : face}<span className="composer-pick">{name}</span></>} />
            {!people && !shared && <Pick label="Where" value={where} options={WHERE} onChange={(next) => { edit(); setWhere(next) }} disabled={busy} testId="room-where" />}
            {!people && shared && <Pick label="The agent may" value={level} options={MAY.map((m) => ({ ...m, why: mate?.permissions[m.value] || '' }))} onChange={(next) => { edit(); setPermission(next) }} disabled={busy} testId="room-permission" />}
            {!people && owner && canShare && <Pick label="Who can see it" value={kind} options={SEEN_BY} onChange={(next) => { edit(); setKind(next) }} disabled={busy} testId="room-audience" />}
            {!people && orgId && ClaimField && claims && <Button size="sm" aria-expanded={claiming} disabled={busy} onClick={() => setClaiming((on) => !on)} data-testid="room-claim">Working on</Button>}
          </>
        ) : (
          <span className="inline-flex h-7 items-center" aria-hidden="true"><Skeleton className="h-5 w-36 rounded-md" /></span>
        ))} />
    </div>
  )
}
