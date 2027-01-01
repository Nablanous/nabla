// 방 목록(D766) - Workspace 의 왼쪽 열이다. 프로젝트 하나가 한 줄이고, 줄 끝의 수가 나를 기다리는 세션을, 도는 호가 도는 세션을, 굵은 이름이 안 본 일을 말한다(D786). 옛 `All projects` 표를 갈음한다.
//   · 머리 - 자리가 둘 이상이면 제목이 곧 전환기다(`team` 슬롯의 PlaceSwitcher). `+` 는 원클릭 만들기(D747), ⋯ 는 Create project 창의 다른 길이다. 컴퓨터가 둘 이상이면 그 고르기가 아래에 선다.
//   · 몸 - 조직의 보기(PlaceNav) · 더하는 일(ProjectJobs) · 거르기(FILTER_FROM 개부터) · 방 · 숨긴 프로젝트. 멤버는 등록부를 읽지 못하므로(403) 공유 프로젝트의 줄이다(D582).
//   · 바닥 - 조직이 아직 없는 주인의 만들기와 합류(PlaceFoot, D674).
// 읽은 값과 동작은 껍데기(Workspace.jsx)가 준다. 목록을 읽지 못했거나 비었을 때의 빈 화면(`blank`)도 껍데기가 짓고, 좁은 창에서만 여기에 선다(넓은 창은 캔버스다).
import { Fragment, useRef, useState } from 'react'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import ProjectFace from '../../components/ProjectFace.jsx'
import RunningArc from '../../components/RunningArc.jsx'
import { IconPlus } from '../../components/icons.jsx'
import SplitNavHeader from '../../components/layout/SplitNavHeader.jsx'
import Button from '../../components/ui/Button.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import HostSelector from '../../components/ui/HostSelector.jsx'
import { extensionSlot } from '../../lib/extensions.js'
import { FILTER_FROM, projectMatches, projectSourceHint } from '../../lib/projects.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { isComposingKey } from '../../lib/shortcuts.js'
import { addFromItems } from './CreateProjectButton.jsx'
import ProjectJobs from './ProjectJobs.jsx'
import { roomEnd } from './roomModel.js'

/** 방 한 줄 - 접근 이름은 프로젝트 이름 그대로이고 줄 끝의 표지와 안 본 일은 설명으로 읽힌다. `still` 은 그 컴퓨터에 닿지 못해 마지막 모습인 줄이다 - 도는 표지를 세우지 않는다 */
function RoomRow({ project, counts, current, unseen, still, onClick, testId }) {
  const end = still ? null : roomEnd(counts)
  return (
    <button type="button" className="nav-row room-row" aria-current={current ? 'page' : undefined} data-unseen={unseen || undefined} data-testid={testId} data-project-id={project.project_id}
      title={[project.name, projectSourceHint(project)].filter(Boolean).join(' · ')} aria-description={[end?.label, unseen && 'New activity'].filter(Boolean).join(', ') || undefined} onClick={onClick}>
      <ProjectFace id={project.project_id} name={project.name} />
      <span className="min-w-0 flex-1 truncate">{project.name}</span>
      {end && <span className="room-row-end" title={end.label} aria-hidden="true" data-testid="workspace-nav-state">{end.waiting || <RunningArc />}</span>}
    </button>
  )
}

function HiddenProjects({ rows, showing, onShow }) {
  return (
    <details className="room-hidden" data-testid="workspace-hidden">
      <summary>Hidden projects ({rows.length})</summary>
      <ul>
        {rows.map((p) => (
          <li key={p.project_id} data-testid="workspace-hidden-row" data-project-id={p.project_id}>
            <span className="min-w-0 flex-1 truncate" title={p.name}>{p.name}</span>
            <Button size="sm" busy={showing === p.project_id} disabled={!!showing} onClick={() => onShow(p)} aria-label={`Show ${p.name}`}>Show</Button>
          </li>
        ))}
      </ul>
    </details>
  )
}

/** `rows` 는 지금 자리의 방(등록부의 줄 또는 멤버의 공유 줄), `current` 는 캔버스에 연 방의 id, `isNew(id, 마지막 활동)` 은 안 본 일의 판정이다. `problem` 은 만들기 · 되살리기의 실패 한 줄,
 *  `lost` 는 좁은 창에서 그 자리의 컴퓨터에 닿지 못한다는 한 줄이다(넓은 창에서는 곁의 방이 말한다) */
export default function RoomNav({ model, navRef, rows, member, loading, current, parent, isNew, jobs, hidden, showing, creating, problem = null, lost = '', blank = null, onOpen, onView, onCreate, onAddFrom, onShow, onRetry, onRetryHidden }) {
  const { PlaceSwitcher, PlaceNav, PlaceFoot, ChildRow, DeletedProjects } = extensionSlot('team')
  const { projects: live, places, place, switcher, tree } = model
  const canAdd = model.can.addProject === true
  // 등록부 라우트가 없는 판(404 - 옛 서버)에는 조직도 세우지 않는다 - 프로젝트가 없는 Workspace 에 조직을 만들 까닭이 없다
  const team = live.available !== false || !!live.denied
  const away = !!(place.joined || place.own)          // 이 PC 에 없는 자리(D780 · D885) - 이 PC 의 진행 중인 일과 등록부의 실패는 그 자리의 일이 아니다
  const [filter, setFilter] = useState('')
  const filterRef = useRef(null)
  const menu = useContextMenu()
  const target = rows.find((p) => p.project_id === parent) || rows[0]
  const addHere = tree?.writable && target
  const options = addHere && [
    { id: 'child', label: `Project in ${target.name}`, onSelect: () => tree.command('create', target) },
    canAdd && { id: 'folder', label: 'New folder project', onSelect: onCreate },
  ].filter(Boolean)
  const children = tree?.children || []
  const filtering = rows.length + children.length >= FILTER_FROM
  const matches = (p) => !filtering || !filter || projectMatches(p, filter)
  const below = (p) => children.filter((c) => c.parent_id === p.project_id && (matches(p) || matches(c)))
  const shown = rows.filter((p) => matches(p) || below(p).length)
  const counts = { ...live.sessions?.projects, ...tree?.counts }
  return (
    <>
      <SplitNavHeader title={team && PlaceSwitcher && places.length > 1 ? <PlaceSwitcher model={model} /> : place.workspace || 'Workspace'}
        actions={canAdd || addHere ? [{ id: 'add', label: 'Add project', icon: IconPlus, onClick: addHere ? menu.buttonProps(options).onClick : onCreate, disabled: creating || tree?.loading, testId: 'workspace-nav-add', title: addHere ? 'Add project' : 'Create an empty project and start it with a prompt' }] : []}
        menu={canAdd ? addFromItems(onAddFrom, 'workspace-nav-add-more') : null} menuLabel="More ways to add a project" menuTestId="workspace-nav-add-more" />
      {menu.element}
      <nav ref={navRef} aria-label="Projects" className="split-nav-body" data-testid="workspace-nav">
        {team && !place.joined && model.chooseComputer && (
          <HostSelector heading="Computer" value={place.own?.deviceId || ''} onChange={(_, host) => model.chooseComputer(host)}
            connectOnSelect={false} compact hideIfSingle className="room-nav-host" testId="workspace-host-selector" />
        )}
        {team && PlaceNav && <PlaceNav model={model} onView={onView} />}
        {tree?.failure && <ErrorState short title={tree.failure.line} detail={tree.failure.detail} />}
        {tree?.error && <ErrorState short title={tree.error.line} detail={tree.error.detail} onRetry={tree.reload} />}
        {problem && <ErrorState className="room-note" {...problem} testId="workspace-notice" />}
        {!away && <ProjectJobs jobs={jobs} />}
        {!away && live.available === true && live.error && <ErrorState className="room-note" title="Couldn't load projects" detail={live.error} onRetry={onRetry} testId="workspace-error" />}
        {member && switcher.shared?.error && <ErrorState className="room-note" title="Couldn't load shared projects" detail={switcher.shared.error} onRetry={switcher.shared.retry} testId="workspace-shared-error" />}
        {lost && <p role="status" className="room-note text-xs text-mut" data-testid="workspace-lost">{lost}</p>}
        {loading ? (
          <SkeletonLines rows={5} label="Loading projects" className="room-note" testId="workspace-loading" />
        ) : (
          <>
            {/* Esc 는 지울 글이 있을 때만 받고, 입력기의 조합 취소(한글 · 일본어)는 입력기의 몫이다 */}
            {filtering && (
              <input ref={filterRef} type="search" className="input room-filter" value={filter} onChange={(e) => setFilter(e.target.value)} maxLength={200} autoComplete="off" spellCheck={false}
                onKeyDown={(e) => { if (e.key === 'Escape' && filter && !isComposingKey(e)) { e.preventDefault(); e.stopPropagation(); setFilter('') } }}
                aria-label="Filter projects" placeholder="Filter projects" data-testid="workspace-filter" />
            )}
            {shown.map((p) => (
              <Fragment key={p.project_id}>
                <RoomRow project={p} counts={counts[p.project_id]} current={current === p.project_id} unseen={isNew(p.project_id, counts[p.project_id]?.lastActivityAt)} still={!!place.lost}
                  onClick={() => onOpen(p)} testId={member ? 'workspace-nav-shared-row' : 'workspace-nav-row'} />
                {ChildRow && below(p).map((row) => <ChildRow key={row.id} tree={tree} row={row} current={current === row.id}
                  counts={!place.lost && counts[row.id]} onClick={() => onOpen(row)} />)}
              </Fragment>
            ))}
            {/* 하위 프로젝트만 읽는 동안에는 위 폴더 줄이 아래로 밀렸다가 튀어 오르지 않게 뼈대를 목록 아래에 둔다 */}
            {tree?.loading && <SkeletonLines rows={5} label="Loading projects" className="room-note" testId="workspace-loading" />}
            {rows.length > 0 && shown.length === 0 && (
              <div role="status" className="room-note flex items-center gap-2 text-sm text-mut" data-testid="workspace-filter-empty">
                <span className="min-w-0 flex-1 truncate">No projects match “{filter.trim()}”</span>
                {/* 지우면 이 단추가 사라진다 - 초점을 거르기 칸으로 돌려 바로 다음 글을 친다 */}
                <Button size="sm" onClick={() => { setFilter(''); filterRef.current?.focus() }}>Clear filter</Button>
              </div>
            )}
            {blank}
            {hidden.error && <ErrorState className="room-note" title="Couldn't load hidden projects" detail={hidden.error} onRetry={onRetryHidden} testId="workspace-hidden-error" />}
            {hidden.rows.length > 0 && <HiddenProjects rows={hidden.rows} showing={showing} onShow={onShow} />}
            {DeletedProjects && tree?.deleted.length > 0 && <DeletedProjects tree={tree} folders={rows} />}
          </>
        )}
      </nav>
      {team && PlaceFoot && <PlaceFoot model={model} />}
    </>
  )
}
