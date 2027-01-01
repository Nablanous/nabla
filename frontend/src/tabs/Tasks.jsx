// D900. Chat 안과 전체 화면에서 같은 목록을 쓴다. 방의 보드는 팀 확장이 있는 판에서만 더한다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { errorText } from '../lib/errorText.js'
import { extensionSlot } from '../lib/extensions.js'
import { unresolvedNotice } from '../lib/taskBoard.js'
import { taskKey, taskList } from '../lib/taskBoardList.js'
import { refreshTaskBoard, setTaskProject, useBoardSource, useTaskQuery } from '../lib/taskBoardStore.js'
import { Button, EmptyState, ErrorState, IconButton } from '../components/ui/index.js'
import CountTitle from '../components/CountTitle.jsx'
import { SkeletonLines } from '../components/Skeleton.jsx'
import { IconRefresh, IconTasks } from '../components/icons.jsx'
import TaskDetail from '../components/tasks/TaskDetail.jsx'
import TaskProjectIndex from '../components/tasks/TaskProjectIndex.jsx'
import TaskResultDialog from '../components/tasks/TaskResultDialog.jsx'
import TaskRow from '../components/tasks/TaskRow.jsx'
import { useTaskFaces } from '../components/tasks/useTaskFaces.js'
import { openBotChatInChat, openEnvironmentInChat, openInChat } from '../features/engine-chat/engineStatus.js'
import { openPlace } from '../features/engine-chat/placeOpener.js'

const readPersonal = () => api.taskBoard({ scope: 'personal' })
const PERSONAL_SCOPES = ['tasks', 'local']
const noBoards = () => ({ items: [], loaded: true, awayLoading: false })
const useTaskBoards = extensionSlot('team').useTaskBoards || noBoards

function Group({ phase, title, items, rowProps }) {
  const [expanded, setExpanded] = useState(false)
  if (!items.length) return null
  const limit = phase === 'working' ? 8 : 5
  return (
    <section data-testid="tasks-group" data-phase={phase} aria-label={title}>
      <div className="mb-1 px-2.5"><CountTitle count={items.length}>{title}</CountTitle></div>
      <ul>
        {(expanded ? items : items.slice(0, limit)).map(item => <TaskRow key={taskKey(item)} item={item} {...rowProps} />)}
      </ul>
      {items.length > limit && <Button size="sm" variant="ghost" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? 'Show less' : (items.length - limit) + ' more'}
      </Button>}
    </section>
  )
}

export default function Tasks({ active, selected, onSelect, onOpenRun, onOpenTeam, onOpenInbox, onWorkspace, member = false, embedded = false }) {
  const { project, revision } = useTaskQuery()
  const [earlier, setEarlier] = useState(false)
  const [resultFor, setResultFor] = useState(null)
  const viewing = active && !selected
  const personal = useBoardSource(viewing && !member, readPersonal, 4000, revision, '', { cacheKey: 'tasks:personal', scopes: PERSONAL_SCOPES })
  const boards = useTaskBoards(viewing, member, revision, earlier, project)
  const items = [...boards.items, ...(member ? [] : personal.items || [])]
  const { agentOf, teamOf } = useTaskFaces(active && !member, items)
  const now = Date.now()
  const list = taskList(items, project, now)
  const ready = (member || personal.loaded) && boards.loaded
  const unresolved = !member && unresolvedNotice(personal.facets)
  const error = boards.error || personal.error
  const problem = error && errorText(error, { doing: 'load the tasks' })
  const more = list.earlier.length > 0 || boards.older
  const empty = !list.projects.length && !more
  useEffect(() => {
    if (viewing && ready && !boards.awayLoading && !error && !boards.skipped && !list.selected && project) setTaskProject('')
  }, [viewing, ready, boards.awayLoading, error, boards.skipped, list.selected, project])

  if (active && selected) {
    return <TaskDetail key={selected} taskRef={selected} member={member} onBack={() => onSelect(null)} agentOf={agentOf} teamOf={teamOf}
      {...(!member && { onOpenRun, onOpenTeam, onOpenInbox })} />
  }
  const onOpen = item => {
    const { home, address } = item
    if (item.source === 'chat' && openBotChatInChat(item.links?.chat_id)) return
    if (!home && !['session', 'todo'].includes(item.source)) return onSelect(item.ref)
    if (address?.startsWith('thread:')) {
      const threadId = address.slice(7)
      if (home ? openEnvironmentInChat(home.environmentId, { label: home.computer, threadId }) : openInChat(threadId)) return
    }
    onWorkspace({ project: item.project, place: home?.id || item.project.org, shared: address?.startsWith('shared:') ? address.slice(7) : null })
  }
  const rowProps = { agentOf, active, onOpen, onOpenResult: setResultFor, now, member, multiple: !list.selected && list.projects.length > 1 }
  const controls = (
    <>
      <TaskProjectIndex projects={list.projects} selected={list.selected} />
      {member ? <span className="shrink-0 text-xs text-mut" data-testid="tasks-member-line">Read only</span>
        : <Button className="ml-auto" size="sm" variant="ghost" data-testid="tasks-open-runs" onClick={() => openPlace({ place: 'runs' })}>Open Runs</Button>}
    </>
  )
  return (
    <div className="canvas @container h-full" data-testid="tasks-tab" data-member={member || undefined}
      data-embedded={embedded || undefined} data-active={embedded ? String(active === true) : undefined}>
      {!embedded && <header className="pane-header">
        <h1 className="pane-title">Tasks</h1>
        <div className="flex min-w-0 flex-1 items-center gap-2">{controls}</div>
        <IconButton label="Refresh tasks" title="Refresh tasks" icon={IconRefresh} onClick={refreshTaskBoard} />
      </header>}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-8" data-testid="tasks-board">
        <div className="canvas-column">
          {embedded && <div className="sticky top-0 z-10 -mb-7 flex items-center gap-2 bg-bg py-3" data-testid="tasks-controls">{controls}</div>}
          {problem && <ErrorState short title={problem.line} detail={problem.detail} onRetry={refreshTaskBoard} testId="tasks-error" />}
          {!!boards.skipped && <ErrorState short title={boards.skipped === 1 ? "Couldn't load one project" : "Couldn't load " + boards.skipped + " projects"} onRetry={refreshTaskBoard} />}
          {(boards.truncated || personal.truncated) && <p className="text-xs text-mut">Some tasks are not shown</p>}
          {unresolved && <p className="text-xs text-mut" data-testid="tasks-unresolved">{unresolved}</p>}
          {!ready && !items.length ? <SkeletonLines rows={4} label="Loading tasks" testId="tasks-loading" />
            : empty ? (boards.awayLoading ? <SkeletonLines rows={4} label="Loading tasks" testId="tasks-loading" />
              : !problem && !boards.skipped && <EmptyState title="No tasks yet" icon={IconTasks} testId="tasks-empty"
                action={<Button onClick={() => onWorkspace()}>Open Workspace</Button>} />)
              : <div key={list.selected} className="space-y-6" data-testid="tasks-groups">
                <Group phase="working" title="Working" items={list.working} rowProps={rowProps} />
                <Group phase="todo" title="To do" items={list.todo} rowProps={rowProps} />
                <Group phase="done" title="Done today" items={list.done} rowProps={rowProps} />
                {more && <Button variant="ghost" size="sm" aria-expanded={earlier} onClick={() => setEarlier(!earlier)}>
                  {earlier ? 'Hide earlier' : 'Show earlier'}
                </Button>}
                {earlier && <Group phase="earlier" title="Earlier" items={list.earlier} rowProps={rowProps} />}
              </div>}
        </div>
      </div>
      {!member && resultFor && <TaskResultDialog item={resultFor} onClose={() => setResultFor(null)} onOpenRun={onOpenRun} onOpenChat={openBotChatInChat} />}
    </div>
  )
}
