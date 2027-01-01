// Inbox 의 왼쪽 목록(D900) - 사람의 답을 기다리는 것(`Needs you`), 보낸 이마다 한 줄인 소식(`News`), 맨 아래에 답할 것이 아닌 것(이미 허락한 돈 · Del 이 고친 것)이다.
// 줄은 얼굴 · 이름 · 사실 하나고(D764), 고른 것은 부르는 쪽(tabs/Inbox.jsx)이 쥔다.
import { newsLine, senderName } from '../../lib/inboxNews.js'
import { fmtRowTime } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import AppLogo from '../../features/marketplace/AppLogo.jsx'
import AgentAvatar, { OtherPictures } from '../AgentAvatar.jsx'
import { AssistantPicture } from '../../features/agent-hub/PersonalLogo.jsx'
import BotFace from '../BotFace.jsx'
import TeamIcon from '../cards/TeamIcon.jsx'
import { IconClipboardCheck, IconGauge, IconGitBranch, IconHistory } from '../icons.jsx'
import ListRow, { moveListFocus } from '../layout/ListRow.jsx'
import { WhoFace } from './HandoffTakeoverCards.jsx'
import SenderFace, { ReportFace } from './SenderFace.jsx'

const FACE = 24
const EMPTY_PICTURES = new Map()
const ICONS = { cost: IconGauge, guard: IconGitBranch, check: IconClipboardCheck, budgets: IconGauge, changes: IconHistory }

function IconFace({ name }) {
  const Icon = ICONS[name]
  return <span className="inline-flex size-6 items-center justify-center text-mut"><Icon size={18} /></span>
}

/** `face` 는 lib/needsYou.js 의 줄이 준다 - 로스터의 에이전트 · 팀이면 `{agent_id}` · `{team_id}` 고, 모르면 중립 얼굴이다 */
function NeedFace({ face = {} }) {
  const { Face, icon, app, chat, who, name, remote } = face
  if (remote) {
    return (
      <OtherPictures.Provider value={EMPTY_PICTURES}>
        {face.team_id ? <TeamIcon members={[]} size={FACE} /> : <AgentAvatar agentRef={face.agent_id || null} size={FACE} />}
      </OtherPictures.Provider>
    )
  }
  if (Face) return <Face size={FACE} />
  if (icon) return <IconFace name={icon} />
  if (app) return <AppLogo id={app} name={name} size={FACE} />
  if (face.assistant) return <AssistantPicture assistant={face.assistant} size={FACE} />
  if (chat) return <BotFace face={chat} size={FACE} />
  if (who) return <WhoFace who={who} />
  if ('person' in face) return <SenderFace agent={face.person} name={name} size={FACE} />
  if ('initials' in face) return <span className="inline-flex size-6 items-center justify-center rounded-full border border-line bg-panel2 text-2xs font-medium text-ink" aria-hidden="true">{face.initials || '?'}</span>
  return <SenderFace assignee={face} rosterAgentId={face.agent_id} size={FACE} />
}

function Group({ label, count = null, children }) {
  return (
    <section aria-label={label} className="pb-3">
      <h2 className="group-label px-2.5 py-1.5">{label}{count > 0 && <span className="ml-1.5 font-normal tabular-nums text-dim">{count}</span>}</h2>
      {children}
    </section>
  )
}

/** 서버는 팀 실행 요청의 최근 것만 준다 - 나머지가 있다고 말한다 */
const restOf = ({ read, total }) => (total <= read ? '' : read ? `Showing the latest ${read} of ${total} team runs` : `Refresh to load ${total === 1 ? 'the team run' : 'the team runs'}`)

/** `current` 는 고른 요청이나 `quiet` 줄의 열쇠, `sender` 는 연 소식을 보낸 이다 - 둘 가운데 하나만 있다 */
export default function InboxList({ requests, news, agents, current, sender, onRequest, onNews, className = '' }) {
  const waiting = requests.rows.filter((row) => row.open)
  const rest = restOf(requests.runs)
  const awayNotes = requests.awayNotes || []
  const quiet = requests.quiet.filter(({ key, count }) => count > 0 || key === current)
  return (
    <nav aria-label="Inbox" className={`overflow-y-auto px-2 py-2 ${className}`} onKeyDown={moveListFocus} data-testid="inbox-list">
      {(waiting.length > 0 || rest || awayNotes.length > 0) && (
        <Group label="Needs you" count={waiting.length}>
          {waiting.map((row) => (
            <ListRow key={row.key} testId="need-row" data-key={row.key} data-kind={row.kind} face={<NeedFace face={row.face} />} title={row.title} meta={row.who} titleAttr={row.title}
              trail={<span className="font-medium text-ink">{row.act}</span>} current={row.key === current} onClick={() => onRequest(row.key)} />
          ))}
          {rest && <p className="px-2.5 py-1 text-xs text-dim" data-testid="run-requests-truncated">{rest}</p>}
          {awayNotes.map((note) => (
            <p key={note.key} className="px-2.5 py-1 text-xs text-dim" role={note.testId === 'away-status-row' ? 'status' : undefined}
              data-testid={note.testId} data-device-id={note.deviceId} data-kind={note.kind} title={note.detail || undefined}>
              {note.text}
            </p>
          ))}
        </Group>
      )}
      {news.length > 0 && (
        <Group label="News">
          {news.map((report) => {
            const line = newsLine(report)
            const unread = report.state === 'unread'
            return (
              <ListRow key={report.sender.id} testId="news-row" data-report-id={report.id} data-sender={report.sender.id} data-state={report.state}
                face={<ReportFace report={report} agent={agents.find((one) => one.id === report.personal_agent)} size={FACE} />}
                title={<span className={unread ? 'font-semibold' : undefined}>{senderName(report)}{unread && <span className="sr-only">, unread</span>}</span>}
                meta={line} titleAttr={`${line}\n${fullWhen(report.received_at)}`} trail={fmtRowTime(report.received_at)}
                current={report.sender.id === sender} onClick={() => onNews(report)} />
            )
          })}
        </Group>
      )}
      {quiet.map(({ key, title, count }) => (
        <ListRow key={key} testId="inbox-quiet-row" data-key={key} face={<IconFace name={key} />} title={title} trail={count || null} current={key === current} onClick={() => onRequest(key)} />
      ))}
    </nav>
  )
}
