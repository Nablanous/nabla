// Tasks(D590 · D597) - 사람이 에이전트 하나와 Agent Team 에 맡긴 일을 한곳에서 빠르게 본다. 탭 id `tasks` 는 레일 밖의 탭이다(D660 - 엔진 사이드바의 `Tasks` 줄이 연다.
// D654 에서 레일의 주 탭이었고, 그 전의 문은 Nabla 채팅의 대화 기록 판 머리의 Tasks 칩이었다).
// 본문은 머리(범위 `Personal` · `Organization` + 조직 고르기) · 두 묶음(`In progress` · `Done`)의 줄 목록(`.list-row`, D701)이다. 에이전트의 일과 팀의 일이 한 목록이고 줄마다 맡은 쪽의 이름이 선다.
// 범위는 서버가 정한다(프로젝트의 조직 배정 - Free 면 조직이 없다). 배정을 모르는 일은 어느 범위에도 넣지 않고 그 수만 한 줄로 말한다. 본문 왼쪽 칸이 지금 범위의
// 프로젝트 목록(TaskProjectIndex - 옛 자리는 대화 기록 판의 아래)이고 고른 프로젝트만 본문이 보인다. 줄을 누르거나 다른 화면(Team 상세 › Tasks · Inbox)이 상세를 열면 본문이 그 일의 상세다(`selected` - App 이 쥔다).
// 묶음 · 상태 · 귀속 · 범위는 서버(`GET /api/task-board`)가 정하고 이 화면은 그 값을 그린다. 읽기는 보이는 동안만 4초마다다(`lib/taskBoardStore.js`).
// 이 PC 에서 앱을 연 멤버(`member`, D601)는 같은 화면의 읽기 전용 판이다 - 레일의 주 탭으로 열리고, 범위는 Organization 하나(그 사람이 Workspace 멤버인 조직의 일 -
// 서버가 거른다), 프로젝트 목록 칸 · 결과 창 · 다시 돌리기 · Runs · Team · Inbox 로 가는 단추가 없다. 부르는 길은 보드의 읽기 둘과 멤버 거름 표 안의 읽기뿐이다.
// 일의 대화를 Chat 에서 여는 단추(`Open chat`)는 Nabla 의 채팅 화면과 함께 걷었다(D654) - 그 일의 run 은 `Open run` 이 Runs 에서 연다.
// 주인의 Tasks 는 런타임의 `/nabla/tasks` 페이지 안의 보기이고(`embedded`, D660 5 - features/chat/ChatViews.jsx) 머리(제목 · Refresh)가 없다 - 런타임 페이지의 머리 줄이
// 그 자리다. 런타임이 서지 않은 판의 전체 화면과 멤버의 판은 머리가 런타임의 머리 줄과 같은 52px 다(D662 3).
import { useEffect, useMemo, useState } from 'react'
import { errorText } from '../lib/errorText.js'
import { NO_PROJECT, SCOPE_OPTIONS, bySavedTeam, doneSummary, organizationBlank, scopeOrganizations, splitByProgress, unresolvedNotice, whereLine } from '../lib/taskBoard.js'
import { refreshTaskBoard, resetTaskBoard, setTaskProject, setTaskQuery, useTaskBoard, useTaskProject, useTaskQuery } from '../lib/taskBoardStore.js'
import EmptyState from '../components/EmptyState.jsx'
import IconButton from '../components/IconButton.jsx'
import SegTabs from '../components/SegTabs.jsx'
import UpgradePlanButton from '../components/UpgradePlanButton.jsx'
import { SkeletonLines } from '../components/Skeleton.jsx'
import ErrorLine from '../components/ErrorLine.jsx'
import SplitNavHeader from '../components/layout/SplitNavHeader.jsx'
import SplitView from '../components/layout/SplitView.jsx'
import { IconRefresh, IconTasks } from '../components/icons.jsx'
import TaskDetail from '../components/tasks/TaskDetail.jsx'
import TaskProjectIndex from '../components/tasks/TaskProjectIndex.jsx'
import TaskResultDialog from '../components/tasks/TaskResultDialog.jsx'
import TaskRow from '../components/tasks/TaskRow.jsx'
import { useTaskFaces } from '../components/tasks/useTaskFaces.js'
import { openPlace } from '../features/engine-chat/placeOpener.js'

const GROUP_EMPTY = { in_progress: 'Nothing in progress right now.', done: 'Nothing finished yet.' }
const MEMBER_BLANK = { title: 'Ask the owner to add you to an organization', next: null }
const NEXT = {
  all: ['Show all', () => setTaskProject('all')],
  retry: ['Retry', () => refreshTaskBoard()],
  workspace: ['Open Workspace', () => openPlace({ place: 'workspace' })],
  agents: ['Open Agent Hub', () => openPlace({ place: 'agents' })],
}

function EmptyTasks({ title, next }) {
  const [label, go] = NEXT[next] || []
  return (
    <EmptyState title={title} icon={IconTasks} testId="tasks-empty"
      action={next === 'upgrade' ? <UpgradePlanButton small={false} testId="tasks-upgrade-plan" />
        : label && <button type="button" className="btn-secondary" onClick={go}>{label}</button>} />
  )
}

function Group({ phase, title, items, summary = '', rowProps }) {
  return (
    <section data-testid="tasks-group" data-phase={phase} aria-label={title} className="space-y-1">
      <h2 className="group-label flex items-baseline gap-1.5 px-2.5">
        <span>{title}</span>
        <span className="font-normal tabular-nums text-dim" data-testid="tasks-group-count">{items.length}</span>
        {summary && <span className="font-normal" data-testid="tasks-group-summary">· {summary}</span>}
      </h2>
      {items.length ? (
        <ul className="space-y-0.5">
          {items.map((item) => <TaskRow key={item.ref} item={item} {...rowProps} />)}
        </ul>
      ) : <p className="px-2.5 text-xs text-dim" data-testid="tasks-group-empty">{GROUP_EMPTY[phase]}</p>}
    </section>
  )
}

export default function Tasks({ active, selected = null, onSelect, onOpenRun, onOpenTeam, onOpenInbox, member = false, embedded = false }) {
  const query = useTaskQuery()
  // 멤버의 판은 범위가 Organization 하나다 - 보드가 처음 읽기 전에 거름을 그 범위로 둔다(이 effect 가 아래 보드 읽기보다 먼저 돈다 - 개인 범위를 한 번도 묻지 않는다)
  useEffect(() => { if (member && query.scope !== 'workspace') resetTaskBoard({ scope: 'workspace' }) }, [member])  // eslint-disable-line react-hooks/exhaustive-deps
  const board = useTaskBoard(active)
  const project = useTaskProject()
  const { agentOf, teamOf } = useTaskFaces(active, board.items)
  const [resultFor, setResultFor] = useState(null)
  const [pane, setPane] = useState('detail')     // 좁은 창(900px 아래)에서 보이는 칸 - 처음은 일 목록(캔버스)이다
  const inOrg = query.scope === 'workspace'
  const orgs = useMemo(() => scopeOrganizations(board.facets), [board.facets])
  const ready = board.loaded && board.current
  // 멤버에게 조직이 없으면(Workspace 에서 빠졌다) 주인의 안내(조직을 만들라는) 대신 그 사람이 할 수 있는 말이다
  const blank = inOrg && ready ? (member ? (orgs.length ? null : MEMBER_BLANK) : organizationBlank(board.facets)) : null
  // 고른 프로젝트가 있으면 본문은 그 프로젝트만이다 - 그 한 줄로 알리고 모두 보이게 하는 단추를 단다
  const rows = useMemo(() => (board.items || []).filter((it) => project === 'all' || ((it.project && it.project.id) || NO_PROJECT) === project),
    [board.items, project])
  const groups = useMemo(() => splitByProgress(rows), [rows])
  const projectName = project === 'all' ? '' : ((board.facets.projects || []).find((p) => p.id === project)?.name || (project === NO_PROJECT ? 'No project' : 'this project'))
  const empty = blank || (rows.length ? null
    : project !== 'all' ? { title: `No tasks in ${projectName}`, next: 'all' }
      : inOrg ? { title: 'No organization tasks yet', next: member ? null : 'workspace' } : { title: 'No tasks yet', next: 'agents' })
  const scopeLine = project !== 'all' && !(ready && empty)
  const unresolved = ready ? unresolvedNotice(board.facets) : ''
  const problem = board.error ? errorText(board.error, { doing: 'load the tasks' }) : null
  const showScope = inOrg && !query.org && orgs.length > 1
  // 고른 조직이 지워지면(다른 창 · 다른 사람) 그 거름이 남은 조직의 일까지 가린다 - 지금 판의 조직 목록에 없으면 거름을 푼다
  const goneOrg = ready && inOrg && !!query.org && !orgs.some((o) => o.id === query.org)
  useEffect(() => { if (goneOrg) setTaskQuery({ org: '' }) }, [goneOrg])
  if (active && selected) {
    return member
      ? <TaskDetail key={selected} member taskRef={selected} onBack={() => onSelect(null)} agentOf={agentOf} teamOf={teamOf} />
      : <TaskDetail key={selected} taskRef={selected} onBack={() => onSelect(null)} onOpenRun={onOpenRun}
        onOpenTeam={onOpenTeam} onOpenInbox={onOpenInbox} agentOf={agentOf} teamOf={teamOf} />
  }
  // 보이는 목록에 저장한 팀의 줄이 있으면 모든 줄의 얼굴 칸이 팀 이름이 들어갈 폭(72px)으로 같다(D600) - 없으면 줄이 지금 그대로다
  const wideFace = rows.some(bySavedTeam)
  const showWhere = rows.some((it) => whereLine(it, showScope))
  const rowProps = { agentOf, teamOf, onOpen: onSelect, onOpenResult: member ? null : setResultFor, showScope, showWhere, wideFace, member }
  // 머리 줄의 거름 - 범위(SegTabs) · 조직 고르기 · 잘린 목록 안내. 전체 화면은 머리(`.pane-header`) 하나에 제목 · 거름 · Refresh 가 함께 서고(D701 - 옛 판은 머리 아래 거름 줄이
  // 따로 있었다), 엔진 페이지 안(머리 없음)은 같은 거름이 캔버스 첫 줄이다
  const filters = (
    <>
      {member
        ? <span className="text-sm text-mut" data-testid="tasks-member-line">Your organization's tasks, read only</span>
        : <SegTabs value={query.scope} onChange={(v) => setTaskQuery({ scope: v })} options={SCOPE_OPTIONS} label="Task scope" testId="tasks-scope" size="sm" />}
      {inOrg && orgs.length > 1 && (
        <label className="flex items-center">
          <span className="sr-only">Organization</span>
          <select className="input w-52" value={query.org} data-testid="tasks-org-filter" onChange={(e) => setTaskQuery({ org: e.target.value })}>
            <option value="">All organizations</option>
            {orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select>
        </label>
      )}
      {inOrg && orgs.length === 1 && <span className="text-sm text-mut" data-testid="tasks-org-name">{orgs[0].name}</span>}
      {board.truncated && ready && <span className="text-xs text-dim">Showing the latest {board.items.length} of {board.total}</span>}
      {/* Runs 는 계정 메뉴의 보조 탭인데 아무도 로그인하지 않은 앱(`Continue offline`)에는 그 메뉴가 없다(D710) - 실행의 기록으로 가는 보이는 길을 여기에 둔다 */}
      {!member && (
        <button type="button" className="link-btn ml-auto text-sm" data-testid="tasks-open-runs" onClick={() => openPlace({ place: 'runs' })}>Open Runs</button>
      )}
    </>
  )
  const canvas = (
    <>
      {embedded
        ? <div className="flex shrink-0 flex-wrap items-center gap-2 px-5 pb-3 pt-3">{filters}</div>
        : <header className="pane-header flex-wrap">
          <h1 className="pane-title">Tasks</h1>
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">{filters}</div>
          <IconButton label="Refresh tasks" title="Refresh tasks" icon={IconRefresh} onClick={() => refreshTaskBoard()} />
        </header>}
      {/* 머리 아래의 줄들(범위 · 오류 · 못 푼 것)은 한 묶음이다 - 함께 서도 4px 틈이고, 머리(선 아래 8px) · 끼워 넣은 거르기 줄(그 줄의 아래 12px) 바로 아래에 선다 */}
      {(scopeLine || problem || unresolved) && (
        <div className={`shrink-0 space-y-1 px-5 ${embedded ? 'pb-2' : 'py-2'}`}>
          {scopeLine && (
            <p className="text-xs text-mut" data-testid="tasks-scope-line">
              Showing {projectName} · <button type="button" className="link-btn" onClick={() => setTaskProject('all')}>Show all</button>
            </p>
          )}
          {problem && <ErrorLine text={problem.line} raw={problem.detail} onRetry={() => refreshTaskBoard()} textTestId="tasks-error" />}
          {unresolved && <p className="text-xs text-mut" data-testid="tasks-unresolved">{unresolved}</p>}
        </div>
      )}
      <div className="flex-1 min-w-0 min-h-0 overflow-y-auto px-4 pb-8" data-testid="tasks-board">
        {!ready ? <SkeletonLines rows={4} className="max-w-xl px-2" label="Loading tasks" testId="tasks-loading" />
          : empty ? <EmptyTasks {...empty} /> : (
            <div className="space-y-6" data-testid="tasks-groups">
              <Group phase="in_progress" title="In progress" items={groups.active} rowProps={rowProps} />
              <Group phase="done" title="Done" items={groups.past} summary={doneSummary(groups.past)} rowProps={rowProps} />
            </div>
          )}
      </div>
    </>
  )
  // 주인의 판은 사이드바(프로젝트 목록 - `.nav-row` 와 수) 옆 캔버스다(D701 · SplitView). 좁은 창은 한 칸씩이고 프로젝트를 고르면 캔버스로 넘어간다. 멤버의 판은 캔버스 하나다
  return (
    <div className="h-full" data-testid="tasks-tab" data-scope={query.scope} data-member={member ? 'true' : undefined}
      data-embedded={embedded ? 'true' : undefined} data-active={embedded ? String(active === true) : undefined}>
      {member ? <div className="canvas h-full">{canvas}</div> : (
        <SplitView pane={pane} onBack={() => setPane('list')} backLabel="Back to projects" navLabel="Task projects"
          nav={<>
            <SplitNavHeader title="Projects" />
            <TaskProjectIndex active={active} onPicked={() => setPane('detail')} />
          </>}>
          {canvas}
        </SplitView>
      )}
      {/* 결과 창은 PC 주인의 것이다 - 멤버의 판은 그리지도 않는다(앞사람이 연 창의 글이 남아 있어도) */}
      {!member && resultFor && <TaskResultDialog item={resultFor} onClose={() => setResultFor(null)} onOpenRun={onOpenRun} />}
    </div>
  )
}
