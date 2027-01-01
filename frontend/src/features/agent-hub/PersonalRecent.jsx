// 개인 에이전트가 최근에 한 일(D813) - 대화 · Task · 메시지 · 보고를 때의 차례로 한 목록에 세운다. 줄은 종류의 작은 아이콘 · 제목 · 시각이고, 상태 낱말은 사람을 기다리거나 도는 동안만 시각의 자리에 선다.
// 한 일이 없으면 서지 않는다. 처음에는 앞의 몇 줄만 서고 `Show more` 가 편다.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api.js'
import StateWord from '../../components/StateWord.jsx'
import { IconChat, IconFile, IconTasks } from '../../components/icons.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { messageLines } from '../../lib/agentMessages.js'
import { displayName, humanizeId, relTime } from '../../lib/format.js'
import { taskStatusWord } from '../../lib/inboxCopy.js'
import { mailRows } from '../../lib/networkMail.js'
import { openProjectRoom } from '../../lib/projectNav.js'
import { projectSource } from '../../lib/projectReport.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import BotChatDialog from '../bot-chats/BotChatDialog.jsx'
import { NetworkThreadDialog } from '../bot-chats/NetworkMail.jsx'
import { openBotChatInChat } from '../engine-chat/engineStatus.js'
import AgentMessageLine from './AgentMessageLine.jsx'
import { BoardRow } from './Equipment.jsx'
import { isBotCaller } from './personalServices.js'

const SHOWN = 8
const READ_CHATS = 12        // 상태와 받은 메시지를 읽으려고 여는 대화 수
const OPEN_TASK = new Set(['requested', 'accepted', 'running', 'waiting'])

const rowsOf = (result, key) => {
  const value = result.status === 'fulfilled' ? result.value : null
  return Array.isArray(value) ? value : Array.isArray(value?.[key]) ? value[key] : []
}

/** 대화의 상태 낱말 `{tone, label}` - 사람을 기다리거나 도는 동안만 있고 나머지는 null 이다 */
function chatState(status) {
  if (status === 'pending_approval' || status === 'waiting') return { tone: 'warn', label: 'Waiting for you' }
  return status === 'queued' || status === 'running' || status === 'busy' ? { tone: 'live', label: 'Running' } : null
}

/** 한 일의 줄들 `[{key, kind, at, …}]`, 최근 것부터. 읽지 못한 것은 없는 것으로 둔다 - 하나가 실패해도 나머지는 선다 */
async function readRecent({ id, reportsAs, pcCaller, bot }) {
  const [sessions, tasks, reports, live, network, log] = await Promise.allSettled([
    api.chatSessions(), api.inboxTasks(), api.senderReports(`personal:${pcCaller ? `remote:${pcCaller.id}` : reportsAs}`), api.sessionState(), pcCaller ? null : api.networkActivity(id),
    pcCaller ? api.connect.pcHomeCallerActivity(pcCaller.id) : api.connectionActivity(id),
  ])
  if ([sessions, tasks, reports].every((result) => result.status === 'rejected')) throw sessions.reason
  // 대화마다 마지막으로 무엇이 돌았는가(에이전트 · 모델 · effort) - 줄의 툴팁이다. 최근 것부터 온다
  const ran = new Map()
  for (const item of rowsOf(log, 'items')) if (item?.session_id && !ran.has(item.session_id)) ran.set(item.session_id, item)
  const states = live.status === 'fulfilled' ? live.value?.sessions || {} : {}
  const chats = rowsOf(sessions, 'sessions').filter((chat) => (pcCaller
    ? (chat?.operator?.remote_caller_id === pcCaller.id || chat?.operator?.id === pcCaller.id) && (!bot || isBotCaller(chat.operator.caller, bot))
    : chat?.operator?.id === id || chat?.operator?.connection === id))
  const docs = await Promise.allSettled(chats.slice(0, READ_CHATS).map((chat) => api.chatSession(chat.id)))
  const docOf = (i) => (docs[i]?.status === 'fulfilled' ? docs[i].value : null)

  const out = chats.map((chat, i) => {
    const waiting = states[`chat:${chat.id}`]?.state
    const status = docOf(i)?.operated?.status || (waiting === 'Waiting' ? 'waiting' : waiting === 'Running' ? 'running' : '')
    return { key: `chat:${chat.id}`, kind: 'chat', at: chat.updated_at || '', title: chat.title || 'Untitled chat', state: chatState(status), chat: chat.id, ran: ran.get(chat.id) || null, agent: chat.agent || '' }
  })
  chats.slice(0, READ_CHATS).forEach((chat, i) => {
    for (const mail of mailRows(docOf(i)?.network)) out.push({ key: `mail:${chat.id}:${mail.id}`, kind: 'mail', at: mail.at || '', title: mail.name || mail.from || 'Agent', text: mail.text, chat: chat.id, from: mail.from, where: chat.title || '' })
  })
  // 이 연결이 Nabla network 에서 보내고 받은 메시지(D741) - 한 줄씩(`Sent message to …` · `Message from …`)
  if (network.status === 'fulfilled') for (const line of messageLines(network.value)) out.push({ key: `network:${line.key}`, kind: 'network', at: line.at || '', line })
  for (const task of rowsOf(tasks, 'tasks')) {
    if (task?.connection !== id && task?.origin?.connection !== id && task?.source_connection !== id) continue
    out.push({ key: `task:${task.id}`, kind: 'task', at: task.updated_at || task.created_at || '', title: task.title || task.task || task.id, task: task.id, word: OPEN_TASK.has(task.status) ? taskStatusWord(task) : '' })
  }
  // 원격 앱의 보고(맡은 프로젝트, D813)는 이 PC 의 PC Home 연결로 온다 - 보낸 이의 id 로 가르고, 한 연결을 나눠 쓰는 봇은 이름으로 가른다
  for (const report of rowsOf(reports, 'reports')) {
    const mine = pcCaller ? report?.personal_agent === `remote:${pcCaller.id}` && (!bot || report.source?.sender?.name === bot.name) : report?.connection === id || report?.personal_agent === id
    if (mine) out.push({ key: `report:${report.id}`, kind: 'report', at: report.received_at || report.created_at || '', title: report.title || report.id, project: projectSource(report)?.project_id || '' })
  }
  return out.sort((a, b) => b.at.localeCompare(a.at))
}

const ICON = { chat: IconChat, mail: IconChat, network: IconChat, task: IconTasks, report: IconFile }

/** `facts` 는 툴팁이 잇는 사실이다(답한 에이전트 · 모델 · 강도, 또는 그 말이 선 자리) */
function Line({ row, onOpen, facts }) {
  const Icon = ICON[row.kind]
  if (row.kind === 'network') return <div className="equip-line" data-testid="personal-recent-row" data-kind="network"><Icon size={16} className="shrink-0" /><div className="min-w-0 flex-1"><AgentMessageLine line={row.line} /></div></div>
  const Tag = onOpen ? 'button' : 'div'
  return (
    <Tag type={onOpen ? 'button' : undefined} className="equip-line" onClick={onOpen || undefined} title={facts.join(' · ') || undefined} data-testid="personal-recent-row" data-kind={row.kind}>
      <Icon size={16} className="shrink-0" />
      <span className="min-w-0 flex-1 truncate"><PrivateInline text={row.title} />{row.text && <span className="ml-2 text-mut">{row.text}</span>}</span>
      {row.state ? <StateWord tone={row.state.tone} className="shrink-0">{row.state.label}</StateWord>
        : <span className="equip-word">{row.word || (row.at ? relTime(row.at) : '')}</span>}
    </Tag>
  )
}

/** `id` 는 이 PC 의 연결 id(원격 앱이면 그 앱의 id), `reportsAs` 는 그 연결에 묶인 비서의 id(보고에 적히는 보낸 이), `pcCaller` 는 PC Home 으로 온 원격 앱의 줄, `bot` 은 그 연결을 나눠 쓰는 봇이다 */
export default function PersonalRecent({ id, reportsAs = id, pcCaller = null, bot = null, roster = [], active = true }) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)
  const [all, setAll] = useState(false)
  const [chat, setChat] = useState(null)
  const [thread, setThread] = useState(null)
  const callerId = pcCaller?.id || null
  const load = useCallback(() => {
    setError(null)
    return readRecent({ id, reportsAs, pcCaller, bot }).then(setRows, (e) => setError({ line: "Couldn't load recent work", detail: e?.message }))
  }, [id, reportsAs, callerId, bot?.id])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (active) load() }, [active, load])

  const agentName = (agent) => (!agent || agent === 'default' ? '' : displayName(roster.find((one) => one?.id === agent)?.name || '') || humanizeId(agent))
  const openerOf = (row) => {
    if (row.kind === 'chat') return () => { if (!openBotChatInChat(row.chat)) setChat(row.chat) }
    if (row.kind === 'mail') return row.from ? () => setThread({ sid: row.chat, withAddress: row.from }) : null
    if (row.kind === 'task') return () => openTaskDetail(row.task)
    return row.project ? () => openProjectRoom(row.project) : null
  }
  const factsOf = (row) => {
    if (row.kind === 'chat') return [agentName(row.ran?.agent || row.agent), row.ran?.model, row.ran?.effort].filter((word) => word && word !== 'default')
    return row.kind === 'mail' && row.where ? [`In ${row.where}`] : []
  }
  if (error) return <div className="settings-group px-4 py-3"><StudioError error={error} onRetry={load} /></div>
  if (!rows?.length) return null
  const shown = all ? rows : rows.slice(0, SHOWN)
  return (
    <div className="settings-group" data-testid="personal-agent-recent">
      <BoardRow title="Recent">
        {shown.map((row) => <div key={row.key} className="equip-item"><Line row={row} onOpen={openerOf(row)} facts={factsOf(row)} /></div>)}
        {rows.length > shown.length && <button type="button" className="equip-line" data-add="" onClick={() => setAll(true)} data-testid="personal-recent-more">Show {rows.length - shown.length} more</button>}
      </BoardRow>
      {chat && <BotChatDialog sid={chat} onClose={() => { setChat(null); load() }} onChanged={load} />}
      {thread && <NetworkThreadDialog sid={thread.sid} withAddress={thread.withAddress} onClose={() => setThread(null)} />}
    </div>
  )
}
