// 방(D766) - 프로젝트 하나의 화면이다. 머리 아래에 흐름(RoomTimeline)과 입력칸(RoomComposer)이 서고, 더 볼 것은 오른쪽 칸 하나에 선다: 세션 · 공유 세션 · 사람 · worktree · 활동 ·
// 보관한 세션 · 맡은 개인 에이전트와 그 보고(D813) · 설정. 옛 화면의 일곱 탭과 숫자 네 칸을 갈음한다 - 방에 들어오면 무엇이 도는지, 누가 나를 기다리는지, 마지막에 무엇이라 답했는지가 한 줄기로 보인다.
//   · 읽는 것 - 이 프로젝트의 엔진 세션(모델의 `room` - 바뀔 때만 온다), 팀의 방이면 사람들의 말 · 공유 세션 · 지금 있는 사람(`team` 슬롯의 useTeamRoom - 역시 바뀔 때만 온다), 옛 대화
//     (useProjectSources). 나머지는 그 칸이 서 있는 동안만 읽는다.
//   · 옆 칸 - 한 번에 하나이고 ⋯ 에서 같은 것을 다시 고르면 닫힌다. 세션 칸은 스스로 닫히지 않는다: 흐름에서 빠져도 마지막 모습이 남고, 사람이 여기서 그 세션을 보관했을 때만 닫는다.
//   · 쓰는 동작은 모델의 `act` 로 간다. 멈추기는 흐름이 곧 말하므로 알림이 없고, 보관은 되돌릴 수 있게 알림에 Undo 를 단다. 실패는 머리 밑의 한 줄이다.
//   · 첫 프롬프트로 연 세션이고 이름이 아직 `Untitled project` 면 그 글로 제목을 제안한다(D747 - 사람이 고친 이름은 덮지 않는다).
//   · 창과 알림(봇 대화 · Toast)은 `.room` 밖에 그린다 - 크기를 재는 칸(container)이라 그 안의 `position: fixed` 가 창이 아니라 방에 맞춰질 수 있다.
//   · 본인의 다른 컴퓨터에 있는 조직의 방(`home`, D885)도 이 방이다. 방의 모든 읽기와 쓰기가 그 컴퓨터로 가고(`HostApi`), 세션은 그 컴퓨터의 Chat 에서 열린다. 폴더 · worktree ·
//     이름과 사진 · 숨기기 · 초대 · 맡은 개인 에이전트처럼 그 컴퓨터 앞에서 하는 일은 서지 않는다.
import { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import EmptyState from '../../components/EmptyState.jsx'
import ProjectFace from '../../components/ProjectFace.jsx'
import Toast from '../../components/Toast.jsx'
import { IconActivity, IconBot, IconChat, IconCopy, IconEyeOff, IconFolder, IconGitBranch, IconHistory, IconSettings } from '../../components/icons.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { errorText } from '../../lib/errorText.js'
import { extensionSlot } from '../../lib/extensions.js'
import { useFeature } from '../../lib/features.js'
import { refreshProjects, useLiveRegistry, useLiveSessionState } from '../../lib/liveData.js'
import { agentDisplayName } from '../../lib/nodeFamily.js'
import { listAvatars } from '../../lib/operatedChat.js'
import { engineOut, sessionKey } from '../../lib/projectSessions.js'
import { clonePath, isPaused, lastChatRun, projectChats, projectCheckouts } from '../../lib/projects.js'
import { RunNavigation } from '../../lib/runNavigation.js'
import BotChatDialog from '../bot-chats/BotChatDialog.jsx'
import { canOpenInChatThread, openEnvironmentInChat, openInChat } from '../engine-chat/engineStatus.js'
import ArchivedSessions from './ArchivedSessions.jsx'
import HomeHost from './HomeHost.jsx'
import ManagerPanel, { ManagerButton } from './ManagerPanel.jsx'
import ProjectActivity from './ProjectActivity.jsx'
import ProjectPicture from './ProjectPicture.jsx'
import ProjectSettings from './ProjectSettings.jsx'
import ProjectTasks from './ProjectTasks.jsx'
import ProjectTitle from './ProjectTitle.jsx'
import ProjectWorktrees from './ProjectWorktrees.jsx'
import ReportPanel from './ReportPanel.jsx'
import RoomComposer from './RoomComposer.jsx'
import RoomWork from './RoomWork.jsx'
import RoomHead from './RoomHead.jsx'
import RoomPanel from './RoomPanel.jsx'
import RoomTimeline from './RoomTimeline.jsx'
import RoomViews from './RoomViews.jsx'
import SessionPanel from './SessionPanel.jsx'
import { useFacesThere } from './facesThere.js'
import { outOfReach, unreachedText, useHomeComputer } from './hostApi.js'
import { wantsPromptTitle } from './managedProject.js'
import { OLDER_MESSAGES, facesOf, roomFlow } from './roomModel.js'
import { useFirstPrompts } from './drafts.js'
import { useEntryFocus } from './useEntryFocus.js'
import { useProjectManager } from './useManagers.js'
import { useProjectSources } from './useProjectSources.js'

const DEL_IDS = new Set(['del', 'nabla'])      // Del 의 옛 id 와 지금 id - 로스터에 없는 설계 어시스턴트다
const PANELS = { worktrees: 'Worktrees', activity: 'Activity', archived: 'Archived sessions', settings: 'Project settings' }
const NONE = []
const isEngine = (row) => row.source === 'chat' || row.source === 'task'

/** `home` 은 이 방이 본인의 다른 컴퓨터에 있을 때 그 컴퓨터와 조직이다(`place.own`). `model` 은 Workspace 의 화면 모델(model.js). `enter` 는 들어오며 포커스를 받을 곳
 *  `{n, to: 'title' | 'composer' | null}`(useEntryFocus), `news` 는 이 방을 못 본 동안 `{since, until}` 이다. `lost` 는 목록이 그 컴퓨터에 닿지 못한다고 아는 한 줄이다(`place.lost`). `onHide()` 는 숨기기의 끝을 주고 실패하면 던진다. `onOpenChat()` 은 Chat 탭으로
 *  간다(Chat 이 서지 않았을 때의 다음 걸음). `onBack` 은 방 목록이 곁에 없을 때만 준다 */
export default function Room({ home = null, ...props }) {
  return (
    <HomeHost home={home} active={props.active !== false && !props.lost}><RoomBody {...props} /></HomeHost>
  )
}

function RoomBody({ project, model, active = true, lost = '', enter = null, news = null, hiding = false, onBack = null, onHide, onOpenChat = null, onOpenAutomations = null }) {
  const { useTeamRoom, SharedSessionPanel, sessionTitle, RoomPeople, TaskBoard, ProjectShare } = extensionSlot('team')
  const openRun = useContext(RunNavigation)
  const home = useHomeComputer()
  const roomId = project.project_id
  const projectId = project.parent_id || roomId
  const child = !!project.parent_id
  const tree = model.tree
  const [view, setView] = useState('channel')
  const [panel, setPanel] = useState(null)              // null | {kind: 'session', row, reply} | {kind: 'shared', sid} | {kind: 'report', row, reply} | {kind: 'people' | 'manager' | 'worktrees' | 'activity' | 'archived' | 'settings'}
  useEffect(() => {
    if (enter?.board?.project.id !== roomId) return
    const sid = enter.board.shared
    setView(sid ? 'channel' : 'tasks')
    setPanel(sid ? { kind: 'shared', sid } : null)
  }, [enter, roomId])
  const [focus, setFocus] = useState(0)                 // 입력칸으로 포커스를 보낸 횟수
  const [jump, setJump] = useState(0)
  const [botChat, setBotChat] = useState(null)
  const [busy, setBusy] = useState([])                  // 보낸 일의 답을 기다리는 세션 id 들
  const [dropped, setDropped] = useState([])            // 방금 여기서 보관한 세션의 열쇠들 - 서버의 다음 답에서도 빠지면 잊는다
  const [failed, setFailed] = useState(null)            // 머리 밑의 한 줄 {title, detail}
  const [toast, setToast] = useState(null)              // {message, action}
  const close = () => setPanel(null)
  const toggle = (kind) => setPanel((p) => (p?.kind === kind ? null : { kind }))

  const main = home ? '' : clonePath(project)
  const orgId = home ? home.organization_id : model.projectPlace(projectId)?.id || null
  const treesShown = panel?.kind === 'worktrees'
  const scope = orgId && tree && { orgId, child: child ? roomId : null, key: `${orgId}/${roomId}/${tree.version || ''}` }
  const room = model.room(projectId, active, scope)
  const shared = useTeamRoom(orgId, roomId, active, undefined, tree)
  const you = home ? shared.people?.find((p) => p.isYou)?.id || '' : model.you          // 그 컴퓨터가 아는 나의 id 다
  const sources = useProjectSources(project.folder || project, active && !home && !child, treesShown)
  // 개인 에이전트는 Nabla 의 원격 MCP 로 붙는다 - 그것이 없는 설치에는 맡기는 자리도 없다(Agent Hub 의 Personal Agents 와 같은 문)
  const personalOn = useFeature('mcp') && !home && !child
  const reports = home ? NONE : room.reports
  const managed = useProjectManager(projectId, active && personalOn, room.status === 'ok' ? reports.at(-1)?.id || '' : null)
  const engine = room.engine?.state || ''
  const out = engineOut(engine, home?.computer)
  const canStart = (!!main || !!home) && engine !== 'off'
  const toComposer = () => setFocus((n) => n + 1)
  const composes = canStart || shared.canShare || shared.canSay
  const titleRef = useEntryFocus(enter, composes ? toComposer : null)
  // 엔진이 없다는 답이 뒤늦게 와서 입력칸이 포커스를 지닌 채 걷히면 제목이 받는다
  useEffect(() => { if (!composes && enter?.to && document.activeElement === document.body) titleRef.current?.focus({ preventScroll: true }) }, [composes])  // eslint-disable-line react-hooks/exhaustive-deps
  const checkouts = useMemo(() => projectCheckouts(project, sources.trees.rows || []), [project, sources.trees.rows])
  // 옛 대화의 상태는 그런 대화가 이 방에 있을 때만 읽는다(3초마다 묻는 읽기다)
  const [hasChats, setHasChats] = useState(false)
  const snapshot = useLiveSessionState(active && (hasChats || treesShown))
  const chats = useMemo(() => (home || child ? NONE : projectChats({ chats: sources.chats.rows || [], checkouts, snapshot, projectId })), [home, child, sources.chats.rows, checkouts, snapshot, projectId])
  useEffect(() => { setHasChats(chats.length > 0) }, [chats.length])

  const { roster } = useLiveRegistry()
  const there = useFacesThere(home?.deviceId, false)       // 읽기는 HomeHost 의 몫이다
  const faceOf = useMemo(() => (home ? facesOf([...there.agents.values()], null, there.teams) : facesOf(roster, listAvatars(sources.chats.rows))), [home, there, roster, sources.chats.rows])
  const drawn = useRef([])
  const flow = useMemo(() => {
    const agentName = (id) => (DEL_IDS.has(id) ? 'Del' : agentDisplayName((roster || []).find((a) => a.id === id), id))
    drawn.current = roomFlow({ roomId: roomId, projects: tree?.children, engine: room.rows, shared: shared.sessions || [], said: shared.said, reports, chats, sharedTitle: sessionTitle, agentName, you }, drawn.current)
    return drawn.current
  }, [room.rows, reports, shared.sessions, shared.said, chats, roster, you, roomId, tree?.children])  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (dropped.length) setDropped((keys) => { const left = keys.filter((key) => flow.some((row) => sessionKey(row) === key)); return left.length === keys.length ? keys : left })
  }, [flow, dropped])

  // 칸에 연 세션 - 흐름의 지금 줄, 빠졌으면 마지막으로 본 줄
  const lastRow = useRef(null)
  const picked = panel?.kind === 'session' ? panel.row : null
  const found = picked && flow.find((row) => isEngine(row) && row.id === picked.id)
  if (found) lastRow.current = found
  const openRow = found || (picked && lastRow.current?.id === picked.id ? lastRow.current : picked)

  const fail = (e, doing) => { const { line, detail } = errorText(e, { doing }); setFailed({ title: line, detail }) }
  const act = async (row, doing, work) => {
    setBusy((ids) => [...ids, row.id]); setFailed(null)
    try { await work(); return true } catch (e) { fail(e, doing); return false } finally { setBusy((ids) => ids.filter((id) => id !== row.id)); room.refresh() }
  }
  // 옛 Nabla 대화는 마지막 run 을 Runs 에서 연다(D654)
  const openLegacy = async (chatId) => {
    setFailed(null)
    try {
      const run = lastChatRun(await api.chatSession(chatId))
      if (run && openRun) openRun(run)
      else setToast({ message: 'This chat has no run to open in Runs.' })
    } catch (e) { fail(e, 'open this chat') }
  }
  const select = (row) => {
    if (isEngine(row)) setPanel({ kind: 'session', row })
    else if (row.source === 'shared') setPanel({ kind: 'shared', sid: row.id })
    else if (row.source === 'report') setPanel({ kind: 'report', row })
    else if (row.source === 'bot') setBotChat(row.id)
    else openLegacy(row.id)
  }
  const openThread = (threadId) => (home ? openEnvironmentInChat(home.environmentId, { label: home.computer, threadId }) : openInChat(threadId))
  const open = (row) => { if (isEngine(row)) openThread(row.id); else select(row) }
  const stop = (row) => act(row, 'stop this session', () => model.act.stop(projectId, row.id))
  const restore = (row) => { setToast(null); setDropped([]); return act(row, 'restore this session', () => model.act.restore(projectId, row.id)) }
  const archive = async (row) => {
    if (!(await act(row, 'archive this session', () => model.act.archive(projectId, row.id)))) return
    setDropped((keys) => [...keys, sessionKey(row)])
    setPanel((p) => (p?.kind === 'session' && p.row.id === row.id ? null : p))
    setToast({ message: `Archived ${row.title}`, action: { label: 'Undo', onClick: () => restore(row) } })
  }
  const send = async (row, text, key) => {
    const receipt = await model.act.message(projectId, row.id, text, key)
    room.refresh()
    return receipt
  }
  const on = {
    select, open, stop, archive, move: tree?.move(project), reply: (row) => setPanel((p) => ({ kind: row.source === 'report' ? 'report' : 'session', row, reply: (p?.reply || 0) + 1 })),
    unsay: (row) => shared.unsay(row.id), resend: (row) => shared.resend(row.id), discard: (row) => shared.discard(row.id),
  }

  // 새 세션 - 열리는 화면 없이 흐름의 맨 아래에 선다. 포커스는 입력칸에 남아 다음 일을 이어 맡길 수 있다. 사람들에게 하는 말도 같다
  const [prompts, rememberPrompt] = useFirstPrompts(flow)
  const sent = () => setJump((n) => n + 1)
  const suggestTitle = (text, address) => {
    rememberPrompt(text, address)
    if (text && !child && !home && wantsPromptTitle(project)) api.suggestProjectName(projectId, text).then(() => refreshProjects(true)).catch(() => {})
  }
  const openShared = (sid, claim = null) => {
    if (!sid) return false
    if (Array.isArray(shared.sessions) && !shared.sessions.some((s) => s.id === sid)) shared.upsert({ id: sid, title: claim?.holder?.session_title || 'Shared session' })
    setPanel({ kind: 'shared', sid })
    shared.retry()
    return true
  }

  const hide = () => { setFailed(null); return onHide().catch((e) => fail(e, `hide ${project.name}`)) }
  const openFolder = () => api.openProjectFolder(projectId).catch((e) => fail(e, 'open the folder'))
  const copyPath = () => navigator.clipboard.writeText(main).then(() => setToast({ message: 'Path copied' }), () => setToast({ message: { text: 'Allow clipboard access to copy the path', tone: 'err' } }))
  const menu = [
    main && { id: 'folder', label: 'Open folder', icon: IconFolder, onSelect: openFolder, testId: 'project-open-folder' },
    main && { id: 'copy', label: 'Copy path', icon: IconCopy, onSelect: copyPath, testId: 'project-copy-path' },
    main && { type: 'separator', id: 'views' },
    managed.known && { id: 'manager', label: 'Manager', icon: IconBot, onSelect: () => toggle('manager'), testId: 'project-open-manager' },
    main && !child && { id: 'worktrees', label: PANELS.worktrees, icon: IconGitBranch, onSelect: () => toggle('worktrees'), testId: 'project-open-worktrees' },
    { id: 'activity', label: PANELS.activity, icon: IconActivity, onSelect: () => toggle('activity'), testId: 'project-open-activity' },
    { id: 'archived', label: PANELS.archived, icon: IconHistory, onSelect: () => toggle('archived'), testId: 'project-open-archived' },
    !home && !child && { id: 'settings', label: PANELS.settings, icon: IconSettings, onSelect: () => toggle('settings'), testId: 'project-open-settings' },
    !home && !child && { type: 'separator', id: 'leave' },
    !home && !child && { id: 'hide', label: hiding ? 'Hiding…' : 'Hide project', icon: IconEyeOff, disabled: hiding, title: 'Hide it from the list. It stays registered.', onSelect: hide, testId: 'project-hide' },
  ]

  // 그 컴퓨터에 닿지 못하는 동안은 읽기마다의 실패 대신 한 줄이다. 마지막 모습은 그대로 서되 누가 있는지는 모른다. 방의 읽기가 아직 답하지 않았어도 목록이 먼저 알면 그렇게 말하고, 방이
  // 답을 들었는데 목록이 아직 모르면 곧바로 다시 묻게 한다
  const away = !!home && (!!lost || outOfReach(room.code) || shared.offline)
  const people = away && shared.people ? shared.people.map((p) => ({ ...p, here: false })) : shared.people
  const heard = room.status === 'ok' && !room.code
  useEffect(() => { if (home && lost && heard) model.act.askAgain() }, [lost, heard])  // eslint-disable-line react-hooks/exhaustive-deps
  const problems = [
    room.error && !away && { key: 'sessions', title: "Couldn't load sessions", detail: room.error, onRetry: room.refresh },
    engine === 'error' && { key: 'engine', title: "Couldn't load Chat sessions", detail: room.engine.message || '', onRetry: room.refresh },
    sources.chats.error && { key: 'chats', title: "Couldn't load older chats", detail: sources.chats.error, onRetry: sources.retry },
    sources.trees.error && !treesShown && { key: 'worktrees', title: "Couldn't load worktrees", detail: sources.trees.error, onRetry: sources.retry },
    shared.error && !away && { key: 'shared', title: orgId ? "Couldn't load messages" : "Couldn't load shared sessions", detail: shared.error, onRetry: shared.retry },
  ].filter(Boolean)

  // Chat 이 없고 보일 것도 없으면 그 한 가지가 화면이다 - 그 밖에는 입력칸 위의 한 줄이다
  const outOnly = !!out && !flow.length && !shared.canShare && !shared.canSay
  const channel = (
    <>
      <RoomTimeline prompts={prompts} roomId={roomId} active={active && view === 'channel'} tree={tree} label={`${orgId ? 'Messages and sessions' : 'Sessions'} in ${project.name}`} rows={flow} loading={room.status === 'loading'} still={away} older={room.truncated ? 'Older sessions are in Chat' : shared.truncated ? OLDER_MESSAGES : ''} faceOf={faceOf} busy={busy} dropped={dropped} orgId={orgId} projectId={projectId}
        selectedKey={openRow ? sessionKey(openRow) : panel?.kind === 'shared' ? `shared:${panel.sid}` : panel?.kind === 'report' ? sessionKey(panel.row) : null} news={news} jumpKey={jump || null} on={on}>
        {room.status === 'ok' && (outOnly
          ? <EmptyState className="m-auto" icon={IconChat} title={out} testId="room-empty" action={onOpenChat && !home && <button type="button" className="btn-primary" onClick={() => onOpenChat()} data-testid="room-open-chat">Open Chat</button>} />
          : <EmptyState className="m-auto" icon={IconChat} title={shared.canSay ? 'Start the conversation' : composes ? 'Start with a prompt' : 'No sessions yet'} testId="room-empty" />)}
      </RoomTimeline>
      <div className="room-foot">
        {out && !outOnly && <p role="status" className="room-line" data-testid="room-engine">{`${out}, so its sessions don't show here.`}</p>}
        {!main && !home && <p className="room-line" data-testid="room-no-folder">This project has no folder on this computer.</p>}
        {composes && (
          <RoomComposer projectId={roomId} folderId={projectId} teamAgent={child && project.team?.agent_id} projectName={project.name} orgId={orgId} canShare={shared.canShare} shareReady={!orgId || shared.status !== 'loading'} engineReady={room.status !== 'loading'} warm={engine === 'ok'} focusKey={focus || null} offline={away}
            onStart={canStart ? (body, key) => model.act.createSession(projectId, body, key, scope) : null} onStarted={() => { sent(); room.refresh() }}
            onShared={(detail, { navigated }) => { shared.upsert(detail); if (!navigated) sent() }} onSay={shared.canSay ? (text, called) => { shared.say(text, called); sent() } : null} assistants={shared.assistants} onFirstPrompt={suggestTitle}
            claims={orgId ? { onOpenThread: (tid) => Boolean(tid && openThread(tid)), canOpenThread: canOpenInChatThread, onOpenShared: openShared } : null} />
        )}
        {/* 입력칸에서 Shift+Tab 은 이전처럼 흐름의 마지막 말로 간다. */}
        {!away && <RoomWork rows={flow} faceOf={faceOf} onSelect={select} />}
      </div>
    </>
  )
  const startSession = () => { setView('channel'); toComposer() }
  const onTasks = active && view === 'tasks'
  const tasks = orgId && TaskBoard
    ? <TaskBoard model={model} project={project} placeId={orgId} active={onTasks && !away} still={away} member={!!home} onOpenThread={openThread} onOpenShared={openShared} onNewSession={canStart ? startSession : null} />
    : <ProjectTasks projectId={projectId} active={onTasks} />

  const chatStates = useMemo(() => {
    const by = new Map()
    for (const { checkout, session } of chats) if (checkout && session) by.set(checkout.key, [...(by.get(checkout.key) || []), session.state])
    return by
  }, [chats])
  const kind = panel?.kind
  const bodies = {
    worktrees: () => <ProjectWorktrees checkouts={checkouts} chatStates={chatStates} loading={sources.trees.rows === null && !sources.trees.error} error={sources.trees.error} onRetry={sources.retry} snapshot={snapshot} />,
    activity: () => <ProjectActivity model={model} scope={scope} projectId={projectId} active={active} />,
    archived: () => <ArchivedSessions model={model} scope={scope} onMove={on.move} projectId={projectId} active={active} busy={busy} faceOf={faceOf} onSelect={select} onOpen={open} onRestore={restore} />,
    settings: () => <ProjectSettings project={project} hiding={hiding} onSaved={() => refreshProjects(true)} onOpenAutomations={onOpenAutomations} />,
  }

  return (
    <div className="flex flex-col h-full min-h-0" data-testid="project-view" data-project-id={roomId} data-computer={home?.deviceId}>
      <RoomHead rows={flow} faceOf={faceOf} face={home || child ? <ProjectFace id={roomId} name={project.name} size={24} /> : <ProjectPicture project={project} onError={fail} />}
        title={home || child ? <h1 ref={titleRef} tabIndex={-1} className="pane-title truncate min-w-0" aria-current="page">{child ? <span className="truncate" title={project.name}>{project.name}</span> : project.name}</h1> : <ProjectTitle project={project} titleRef={titleRef} />} topic={typeof project.brief === 'string' ? project.brief.trim() : ''} paused={isPaused(project)}
        people={orgId && RoomPeople && managed.settled ? people || (home ? null : model.peopleOf(projectId)) : null} onPeople={() => toggle('people')} view={view} onView={setView} menu={menu} onBack={onBack}>
        {managed.known && <ManagerButton manager={managed.manager} onOpen={() => toggle('manager')} />}
        {ProjectShare && !home && !child && <ProjectShare model={model} project={project} />}
      </RoomHead>
      {away && <p role="status" className="room-line px-5" data-testid="room-offline">{room.code === 'computer_offline' ? unreachedText({ ...home, off: true }) : lost || unreachedText(home)}</p>}
      {failed && <ErrorState className="px-5 pt-3" {...failed} testId="project-error" />}
      {room.status === 'access_lost' ? <ErrorState page title="You can't open this project anymore" detail={room.error} testId="room-lost" /> : (
        <>
          {problems.map(({ key, ...line }) => <ErrorState key={key} className="px-5 pt-3" {...line} testId={`room-${key}-error`} />)}
          <div className="room" data-panel={kind}>
            <RoomViews view={view} channel={channel} tasks={tasks} />
            {kind === 'session' && (
              <SessionPanel key={openRow.id} projectId={projectId} row={openRow} face={faceOf(openRow)} faceOf={faceOf} sessions={flow} active={active} still={away} toSession={(row) => model.toSession(row, projectId)} busy={busy.includes(openRow.id)}
                replyKey={panel.reply || null} orgId={orgId} onClose={close} onOpen={open} onStop={stop} onArchive={archive} onRestore={restore} onSend={send} />
            )}
            {kind === 'shared' && SharedSessionPanel && (
              <SharedSessionPanel key={panel.sid} sid={panel.sid} you={you} faceOf={faceOf} active={active} still={away} onSummary={shared.upsert} onGone={() => { close(); shared.retry() }} onClose={close} />
            )}
            {kind === 'report' && <ReportPanel key={panel.row.id} row={panel.row} face={faceOf(panel.row)} active={active} replyKey={panel.reply || null} onClose={close} />}
            {kind === 'manager' && managed.known && <ManagerPanel key="manager" project={project} manager={managed.manager} active={active} onChanged={managed.refresh} onClose={close} />}
            {kind === 'people' && RoomPeople && orgId && <RoomPeople key="people" people={people} active={active} onClose={close} />}
            {bodies[kind] && <RoomPanel key={kind} title={PANELS[kind]} active={active} onClose={close} testId={`${kind}-panel`}>{bodies[kind]()}</RoomPanel>}
          </div>
        </>
      )}
      {botChat && <BotChatDialog sid={botChat} onClose={() => { setBotChat(null); sources.retry() }} onChanged={sources.retry} />}
      <Toast message={toast?.message} action={toast?.action} onClose={() => setToast(null)} />
    </div>
  )
}
