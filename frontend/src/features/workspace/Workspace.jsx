// Workspace 탭(id `project`) - 프로젝트 하나가 방 하나다(D766, workspace.prd.md 결정 6 · §7). 왼쪽이 방 목록(RoomNav)이고 그 옆이 연 방이다: 주인의 방(Room), 멤버의 방(`team` 슬롯의
// MemberRoom), 또는 조직의 보기(PlaceView). 옛 `All projects` 표와 프로젝트마다의 일곱 탭을 갈음한다.
//
// 화면이 읽는 것은 화면 모델 하나다(model.js - 등록부 · 자리 · 방 · 동작, 조직은 `team` 슬롯의 몫). 여기는 "지금 어느 방인가" 와 프로젝트를 만들고 숨기고 되살리는 일만 쥔다.
// 탭은 keep-alive 라 다른 탭으로 갔다 와도 이 상태가 남는다.
//   · 들어오면 이 자리에서 마지막에 보던 방이 바로 열린다(없으면 가장 최근에 일이 있던 방). 저절로 연 방은 포커스를 옮기지 않는다. 좁은 창은 한 칸씩이라 목록부터 보인다.
//   · App 이 올리는 `request`(`{ id, add, source?, join?, nonce }`) - Chat 의 `Create project`(nabla:open)가 한 프로젝트(id) 또는 Create project 창(add)을 연다. 다른 자리의 프로젝트면 자리도
//     옮긴다. `join` 은 사람이 누른 초대 링크다(D780) - Join 창이 그 초대를 보인다.
//   · 방금 더한 프로젝트는 목록이 따라오기 전에도 응답의 기록으로 연다. 기록이 없으면 목록이 올 때까지 `Opening project` 다.
//   · 연 방이 다시 읽은 목록에 없으면 숨긴 줄까지 다시 읽어 숨겼는지(다른 창 · CLI) 빠졌는지를 알리고 다음 방으로 옮긴다.
//   · 만들기는 창 없이 관리형 프로젝트 `Untitled project` 를 바로 짓고 그 방의 입력칸으로 간다(D747). 폴더 · Git URL · GitHub 는 ⋯ 가 Create project 창을 그 폼으로 연다.
//     조직을 고른 동안 만든 프로젝트는 그 조직에 든다(원클릭은 서버가 같은 요청에서, 창의 일은 끝난 뒤 `act.addToPlace` 가 넣는다).
//   · 숨기기는 되돌릴 수 있어 묻지 않는다 - 알림의 `Undo` 와 목록 아래의 `Hidden projects` 가 되살린다.
//   · 멤버(계정 세션)는 등록부가 없어(403) 공유 프로젝트의 줄로 방을 연다(D582). 그 자리나 그 줄이 사라지면 닫는다.
//   · 이 PC 에 없는 자리가 둘이다. 들어간 남의 팀(D780 - `place.joined`)은 멤버의 방이고, 본인의 다른 컴퓨터에 있는 조직(D885 - `place.own`)은 주인의 방이다(Room 의 `home`).
//     그 줄은 그 컴퓨터가 주고 이 PC 의 등록부 · 숨긴 프로젝트 · 만들기는 서지 않는다.
import { useEffect, useRef, useState } from 'react'
import { api, computerApi } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import CreateWithAgentDialog, { useAssistedCreateAvailable } from '../../components/CreateWithAgentDialog.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import Toast from '../../components/Toast.jsx'
import { IconFolder } from '../../components/icons.jsx'
import SplitView, { useWideSplit } from '../../components/layout/SplitView.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { errorText } from '../../lib/errorText.js'
import { extensionSlot } from '../../lib/extensions.js'
import { dismissProjectJob, dropProject, refreshProjects, useProjectJobs } from '../../lib/liveData.js'
import { projectRows } from '../../lib/projects.js'
import { readStored, writeStored } from '../../lib/storage.js'
import AddProjectDialog from './AddProjectDialog.jsx'
import CreateProjectButton from './CreateProjectButton.jsx'
import Room from './Room.jsx'
import RoomNav from './RoomNav.jsx'
import { forgetTargets } from './agentTargets.js'
import { forgetDrafts } from './drafts.js'
import { hostKey } from './hostApi.js'
import { managedRequestId, retrySameKey } from './managedProject.js'
import { useWorkspaceModel } from './model.js'
import { firstRoom } from './roomModel.js'
import { forgetChats } from './useProjectSources.js'
import { forgetRooms } from './useRoom.js'
import { useSeen } from './useSeen.js'

const NO_ROWS = []
const COUNTS_WAIT_MS = 600
const LOST = 'This project is no longer registered'
const lastRoomKey = (person, placeId) => `nabla.workspace.room.${person || 'owner'}.${placeId || 'personal'}`

// 숨긴 프로젝트 - 공용 등록부 저장소(30초 읽기)는 보이는 것만 읽으므로 Workspace 가 보일 때 `?include_hidden=true` 로 따로 읽는다. 보이는 목록이 바뀔 때(숨기기 · 보이기 · 다른 곳의 변화)와
// `reload` 가 오를 때 다시 읽는다. 읽지 못하면 마지막 줄을 두고 `error` 에 문장을 단다 - 조용히 넘기면 숨긴 직후의 실패가 그 프로젝트를 되살릴 길까지 지운다(Cursor Bugbot)
function useHiddenProjects(active, visible, reload) {
  const [hidden, setHidden] = useState({ rows: NO_ROWS, error: '' })
  useEffect(() => {
    if (!active || !visible) return undefined
    let stale = false
    api.projects({ includeHidden: true })
      .then((doc) => { if (!stale) setHidden({ rows: (projectRows(doc) || NO_ROWS).filter((p) => p.hidden === true), error: '' }) })
      .catch((e) => { if (!stale) setHidden((h) => ({ rows: h.rows, error: (e && e.message) || String(e) })) })
    return () => { stale = true }
  }, [active, visible, reload])
  return hidden
}

// 앱은 덮개 아래에 그대로라 사람이 바뀌어도 이 화면이 산다. 다른 사람이 들어오면 앞사람의 방 · 조직 · 쓰던 글 없이 새로 선다. 로그아웃이나 세션 만료로 사람이 잠깐 비는 동안은 새로
// 세우지 않는다 - 같은 사람이 돌아오면 쓰던 방이 남아야 한다. 앞사람이 남긴 App 의 `request` 는 새 몸통이 다시 처리하지 않게 걷는다. 이 PC 의 주인(`guest` 가 '')은 첫 팀을 만들 때
// 비로소 사람 기록이 생긴다(D780) - 같은 사람이므로 이름만 받고 몸통은 그대로다(초대 창이 그 순간 열려 있다).
export default function Workspace({ person, guest = person, request = null, ...props }) {
  const [seen, setSeen] = useState({ person, body: person ?? '', left: null })
  if (person && person !== seen.person) setSeen(seen.person || guest ? { person, body: person, left: request } : { ...seen, person })
  return <WorkspaceBody key={seen.body} person={seen.person ?? ''} request={request === seen.left ? null : request} {...props} />
}

function WorkspaceBody({ person, active = true, request = null, onOpenChat = null, onOpenSettings = null, onOpenAutomations = null, onPlace = null }) {
  const { MemberRoom, PlaceView, PlaceGate, TeamDialogs, ProjectDialog, forget } = extensionSlot('team')
  const wide = useWideSplit()
  const [front, setFront] = useState('list')          // 좁은 창에 서는 칸 - 'list' | 'detail'
  const onCanvas = wide || front === 'detail'
  const [opened, setOpened] = useState(null)          // 연 방 {id, record} - `record` 는 목록이 따라오기 전의 기록이거나 멤버의 공유 줄이다
  const [enter, setEnter] = useState({ n: 0, to: null })    // 들어오며 포커스를 받을 곳(useEntryFocus)
  const [follow, setFollow] = useState('')            // 자리를 이 프로젝트의 것으로 옮긴다(바깥에서 연 프로젝트)
  const [settling, setSettling] = useState('')        // 목록을 다시 읽는 중인 프로젝트 id - 그동안 목록에 없어도 빠진 것이 아니다
  const [hiding, setHiding] = useState([])            // 숨기기를 보내고 답을 기다리는 프로젝트 id 들
  const [showing, setShowing] = useState('')          // 되살리기를 보낸 프로젝트 id
  const [hiddenReload, setHiddenReload] = useState(0)
  const [adding, setAdding] = useState(false)         // Create project 창 - false | true | 고른 길(`'new' | 'local' | 'url' | 'github'` - 그 폼에서 연다, D701)
  const [describing, setDescribing] = useState(false) // 에이전트에게 설명해 만드는 창
  const [creating, setCreating] = useState(false)     // 원클릭 만들기를 보내고 답을 기다린다 - 그동안 다시 눌리지 않는다
  const [problem, setProblem] = useState(null)        // 만들기 · 되살리기의 실패 한 줄 {title, detail, onRetry}
  const [toast, setToast] = useState(null)            // {message, action}
  const [toNav, setToNav] = useState(0)               // 목록의 지금 줄로 포커스를 보낸 횟수
  const navRef = useRef(null)

  const model = useWorkspaceModel({
    active, rooms: true, listing: wide || front === 'list', onPlaceGone: (name) => setToast({ message: `${name} is no longer available` }), onChoosePlace: () => setProblem(null),
  })
  const { projects: live, switcher, can, tree } = model
  const { place } = switcher
  const jobs = useProjectJobs()
  const assisted = useAssistedCreateAvailable()
  const away = place.joined || place.own || null      // 이 PC 에 없는 자리 - 이 PC 의 등록부는 그 방들을 모른다
  const registry = live.available === true && !away
  const all = live.projects || NO_ROWS
  const member = !!away || (live.available === false && !!switcher.shared)
  const loading = (!away && !live.loaded) || !switcher.settled || (member && !place.gate && switcher.shared.rows === null && !switcher.shared.error)
  const rooms = registry ? all.filter((p) => place.holds(p.project_id)) : (member && switcher.shared.rows) || NO_ROWS
  // 조직 목록이 곧 올 때는 개인 목록을 먼저 그렸다가 조직 프로젝트를 빼며 줄이 뛰지 않게 잠깐 기다린다(조직 응답이 오래 멈추면 0.8초 뒤 그대로 보인다)
  const [switcherWaited, setSwitcherWaited] = useState(false)
  useEffect(() => {
    if (switcher.settled) { setSwitcherWaited(false); return undefined }
    const timer = setTimeout(() => setSwitcherWaited(true), 800)
    return () => clearTimeout(timer)
  }, [switcher.settled])
  const navLoading = loading && (!rooms.length || (!switcher.settled && !switcherWaited))
  const hidden = useHiddenProjects(active && registry, live.projects, hiddenReload)
  const view = (PlaceView && model.ui?.view) || ''    // 캔버스에 선 조직의 보기 - 없으면 방이다

  // 지금 자리의 이름을 레일의 Workspace 툴팁 둘째 줄로 올린다(D669) - 자리가 없는 판(조직 없음 · Free · 공개판)은 '' 이고 App 이 `Personal` 로 채운다
  const placeName = place.own ? `${place.name} on ${place.own.computer}` : place.name
  useEffect(() => { onPlace?.(placeName) }, [placeName])  // eslint-disable-line react-hooks/exhaustive-deps
  // 이 몸통이 내려간다 = 다른 사람이 들어왔다. 앞사람이 읽은 것과 쓰던 글을 버린다
  useEffect(() => () => { forgetRooms(); forgetChats(); forgetTargets(); forgetDrafts(); forget() }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  // 연 방의 기록 - 목록의 줄, 없으면 응답이 준 기록, 그것도 없으면 목록에서 마지막으로 본 모습이다(빠졌는지 묻는 동안 방이 깜빡이지 않게)
  const listed = useRef(null)
  // 바깥에서 이 PC 의 프로젝트를 열었는데 아직 이 PC 에 없는 자리에 서 있다 - 같은 저장소면 그 자리에도 id 가 같은 방이 있다. 이 PC 의 자리로 옮길 때까지 그 방을 보이지 않는다
  const moving = !!away && !!opened && opened.id === follow
  const row = (opened && !moving && (registry ? all : rooms).find((p) => p.project_id === opened.id)) || null
  if (row) listed.current = row
  const known = opened && listed.current?.project_id === opened.id ? listed.current : null
  const folder = member ? row && { ...row, org_id: away ? away.organization_id : place.id } : row || known || opened?.record || null
  const child = tree?.children.find((p) => p.id === opened?.child && p.parent_id === folder?.project_id)
  const record = child ? { ...folder, ...child, project_id: child.id, brief: child.goal, folder } : folder
  useEffect(() => {
    if (opened?.child && !tree?.loading && !child) setOpened((p) => p && { ...p, child: null })
  }, [opened?.child, tree?.loading, child])
  const lost = registry && !!opened && !row && (!!known || !opened.record) && settling !== opened.id && !hiding.includes(opened.id)
  const sharedLost = !!opened && (away ? opened.id !== follow : live.available === false && switcher.settled) && (!switcher.shared || (Array.isArray(switcher.shared.rows) && !row))

  const latest = useRef({})
  latest.current = { opened, rooms, activity: live.sessions?.projects, wide }
  const say = (message, action = null) => setToast({ message, action })
  const show = (id, { given = null, child = null, board = null, to = wide ? 'composer' : 'title' } = {}) => {
    if (given) listed.current = null
    setOpened((now) => (now?.id === id && now.child === child && !given ? now : { id, child, record: given }))
    setEnter((e) => ({ n: e.n + 1, to, board })); setFront('detail'); setProblem(null)
    model.ui?.setView('')
  }
  // 연 방이 사라졌다 - 다음 방으로 옮긴다. 포커스가 그 방과 함께 사라졌으면 목록의 지금 줄이 받는다
  const moveOn = (gone) => {
    const { opened: at, rooms: list, activity, wide: both } = latest.current
    if (at?.id !== gone) return
    const next = both ? firstRoom(list.filter((p) => p.project_id !== gone), { activity }) : null
    setOpened(next && { id: next, record: null }); setEnter((e) => ({ n: e.n + 1, to: null })); setFront('list'); setToNav((n) => n + 1)
  }
  // 자리가 바뀌었다(골랐다 · 조직을 만들었다 · 고른 조직이 사라졌다) - 그 자리에 없는 방은 닫고, 그 자리에서 마지막에 보던 방이 이어 열린다. 조직의 첫 답이 오기 전에 사람이 먼저 연 방은
  // 닫지 않고 자리가 그 방을 따라간다. 이 PC 에 없는 자리에서 돌아올 때는 이 PC 의 등록부에 있는 방만 남긴다 - `Personal` 은 모르는 id 도 제 것이라 답한다. 그리기 전에 정한다 - 앞자리의 방이
  // 새 자리의 것으로 한 번이라도 서면 엉뚱한 PC 에 그 방을 묻는다
  const [placed, setPlaced] = useState(place)
  if (placed.id !== place.id) {
    setPlaced(place)
    if (placed.joined || placed.own) listed.current = null          // 그 컴퓨터의 줄이다
    if (opened && opened.id !== follow && !(place.holds(opened.id) && (!(placed.joined || placed.own) || all.some((p) => p.project_id === opened.id)))) {
      if (placed.id) { setOpened(null); setEnter((e) => ({ n: e.n + 1, to: null })) } else setFollow(opened.id)
    }
  }
  const back = () => { setFront('list'); setToNav((n) => n + 1) }
  useEffect(() => {
    const at = document.activeElement
    if (toNav && active && (!at || at === document.body || !at.checkVisibility())) (navRef.current?.querySelector('[aria-current="page"]') || navRef.current?.querySelector('button'))?.focus()
  }, [toNav])  // eslint-disable-line react-hooks/exhaustive-deps

  // 저절로 여는 방 - 하위 프로젝트 목록(tree.loading)을 기다리지 않고 기억한 방부터 곧바로 연다(D927).
  // 기억해 둔 방이 하위 프로젝트였으면 하위 목록이 도착한 직후, 사람이 다른 방을 누르기 전에만 그 하위 방으로 맞춘다.
  const memory = lastRoomKey(person, place.id)
  const free = active && !opened && !loading && onCanvas
  const saved = free ? readStored(memory, '') : ''
  const remembered = tree?.children.find((p) => p.id === saved)
  const last = remembered?.parent_id || saved
  const unsure = free && registry && !live.sessions && rooms.length > 1 && !rooms.some((p) => p.project_id === last)
  const [waited, setWaited] = useState(false)
  useEffect(() => {
    if (!unsure) return undefined
    const timer = setTimeout(() => setWaited(true), COUNTS_WAIT_MS)
    return () => clearTimeout(timer)
  }, [unsure])
  const auto = free && (!unsure || waited) ? firstRoom(rooms.filter((p) => !hiding.includes(p.project_id)), { last, activity: live.sessions?.projects }) : null
  const pendingSub = tree?.loading && saved && !rooms.some((p) => p.project_id === saved) ? saved : null
  useEffect(() => {
    if (auto) setOpened({ id: auto, child: auto === last ? remembered?.id : null, record: null, autoFor: pendingSub })
  }, [auto, last, remembered?.id, pendingSub])
  const reconcileChild = opened?.autoFor && tree && !tree.loading
    ? tree.children.find((p) => p.id === opened.autoFor && rooms.some((r) => r.project_id === p.parent_id))
    : null
  useEffect(() => {
    if (reconcileChild) {
      setOpened({ id: reconcileChild.parent_id, child: reconcileChild.id, record: null })
    } else if (opened?.autoFor && tree && !tree.loading) {
      setOpened((cur) => (cur?.autoFor ? { ...cur, autoFor: null } : cur))
    }
  }, [reconcileChild, opened?.autoFor, tree?.loading])
  const inPlace = !!opened && !moving && rooms.some((p) => p.project_id === opened.id)
  useEffect(() => {
    if (inPlace && !tree?.loading && !reconcileChild) writeStored(memory, child?.id || opened.id)
  }, [inPlace, memory, opened?.id, child?.id, tree?.loading, reconcileChild])
  useEffect(() => { if (sharedLost) moveOn(opened.id) }, [sharedLost])  // eslint-disable-line react-hooks/exhaustive-deps

  // 바깥에서 온 요청 - 만드는 창이 먼저, 아니면 그 프로젝트. 등록부가 없는 판(404) · 못 읽는 자격(403)이면 열 길이 없다
  useEffect(() => {
    if (!request) return
    if (request.join) { if (can.join) model.ui.open('join', { link: request.join }); return }
    if (request.add) { if (live.available !== false) setAdding(typeof request.source === 'string' && request.source ? request.source : true) } else if (request.id) { show(request.id); setFollow(request.id) }
  }, [request])  // eslint-disable-line react-hooks/exhaustive-deps
  // Tasks 에서 온 요청은 지정된 컴퓨터의 방 목록과 하위 프로젝트가 도착한 뒤 한 번만 연다.
  const handledBoard = useRef(null)
  useEffect(() => {
    const board = request?.board
    if (!active || !board || handledBoard.current === board) return
    if (place.id !== board.place) {
      if (switcher.places.some(p => p.id === board.place)) model.choosePlace(board.place)
      return
    }
    if (loading || tree?.loading) return
    const { id, parent } = board.project
    handledBoard.current = board
    show(parent || id, { child: parent ? id : null, to: 'title', board })
  }, [active, request, place.id, switcher.places, loading, tree?.loading])  // eslint-disable-line react-hooks/exhaustive-deps
  // 이 PC 의 등록부에 없는 것(숨겼다 · 빠졌다)도 이 PC 의 자리로 돌아온다 - 거기서 그 말을 한다(아래 `lost`)
  const here = !!follow && all.some((p) => p.project_id === follow)
  const followed = !!follow && switcher.settled && (here || (moving && live.loaded && live.available === true))
  useEffect(() => {
    if (!followed) return
    if (here) setFollow('')
    if (!place.holds(follow)) model.choosePlace(model.projectPlace(follow)?.id || model.places[0]?.id)
  }, [followed])  // eslint-disable-line react-hooks/exhaustive-deps

  const settle = (id, force = true) => { setSettling(id); refreshProjects(force).then(() => setSettling((s) => (s === id ? '' : s))) }
  // 연 방이 목록에 없다 - 숨긴 줄까지 다시 읽는다. 등록되어 있고 보이는 것이면 목록이 늦었을 뿐이다
  useEffect(() => {
    if (!lost) return
    const { id } = opened
    setSettling(id)
    const leave = (text) => { setSettling((s) => (s === id ? '' : s)); if (latest.current.opened?.id === id) { say(text); moveOn(id) } }
    api.projects({ includeHidden: true }).then((doc) => {
      const found = (projectRows(doc) || NO_ROWS).find((p) => p.project_id === id)
      if (!found || found.hidden === true) { leave(found ? `${found.name} is hidden` : LOST); return }
      if (latest.current.opened?.id === id) { listed.current = null; setOpened({ id, record: found }) }
      settle(id)
    }, () => leave(LOST))
  }, [lost])  // eslint-disable-line react-hooks/exhaustive-deps

  // 조직을 고른 동안 창이 만든 프로젝트는 그 조직에 넣는다(D674 - 허브는 배정 라우트). 목적지는 일을 띄울 때 정한다(일 id → 자리, `targets`) - 창을 닫은 뒤 일이 끝나도 아래 효과가
  // 그 조직에 넣는다. 창이 열려 있으면 창의 효과(자식)가 먼저 돌아 onAdded 가 그 목적지를 가져간다
  const targets = useRef(new Map())
  const orgTarget = () => (model.place?.kind === 'organization' && model.act.addToPlace ? { id: model.place.id, name: model.place.name } : null)
  const assign = (projectId, target) => {
    if (target) model.act.addToPlace(projectId, target.id).catch(() => say({ text: `Could not add it to ${target.name}. It stays in Personal.`, tone: 'err' }))
  }
  const onStarted = (jobId) => { const target = orgTarget(); if (target) targets.current.set(jobId, target) }
  useEffect(() => {
    for (const job of jobs) {
      if (!targets.current.has(job.job_id) || job.state === 'running' || job.state === 'cancelling') continue
      const target = targets.current.get(job.job_id)
      targets.current.delete(job.job_id)
      const id = job.state === 'done' ? (job.project?.project_id || job.project_id) : ''
      if (id) { assign(id, target); refreshProjects(true) }
    }
  }, [jobs])  // eslint-disable-line react-hooks/exhaustive-deps
  const onAdded = (project, jobId = '') => {
    const id = project.project_id
    setAdding(false)
    show(id, { given: typeof project.name === 'string' ? project : null })
    if (away) setFollow(id)          // 이 PC 에 없는 자리에는 만들지 못한다 - 이 PC 의 자리로 돌아온다
    assign(id, jobId ? targets.current.get(jobId) || null : orgTarget())
    if (jobId) targets.current.delete(jobId)
    settle(id, !jobId)          // 끝난 일은 저장소가 이미 새 읽기를 시작했다 - 직접 등록한 응답만 새로 읽는다
    for (const job of jobs) if (job.project_id === id) dismissProjectJob(job.job_id)
  }

  // 원클릭 관리형 프로젝트(D747). 조직 배정은 서버가 같은 요청에서 한다 - 거절이면 아무것도 만들어지지 않았다. 답을 모르는 실패(연결 끊김 · 5xx) 뒤의 다시 누르기는 같은 열쇠다 -
  // 서버가 같은 프로젝트를 돌려주어 둘이 생기지 않는다. 자리(조직)가 바뀌면 새 열쇠다
  const managedKey = useRef(null)
  const createManaged = async () => {
    if (creating) return
    const orgId = orgTarget()?.id || ''
    const key = managedKey.current?.orgId === orgId ? managedKey.current.key : managedRequestId()
    managedKey.current = { key, orgId }
    setCreating(true); setProblem(null)
    try {
      const project = (await api.createManagedProject(key, orgId))?.project
      if (typeof project?.project_id !== 'string' || !project.project_id) throw new Error('Nabla did not return the new project.')
      managedKey.current = null
      show(project.project_id, { given: project, to: 'composer' })
      settle(project.project_id)
      if (orgId) switcher.reload?.()
    } catch (e) {
      if (!retrySameKey(e)) managedKey.current = null
      const { line, detail } = errorText(e, { doing: 'create the project' })
      setProblem({ title: line, detail, onRetry: () => retry.current() })
    } finally {
      setCreating(false)
    }
  }
  const retry = useRef(null)
  retry.current = createManaged
  const create = () => { if (assisted && all.length > 0) setDescribing(true); else createManaged() }

  // 되살린다 - 그 사이 등록에서 빠졌으면(404 - 다른 창 · CLI) 숨긴 줄을 다시 읽어 걷는다
  const reveal = async (project) => {
    const id = project.project_id
    setShowing(id); setProblem(null); setToast(null)
    try {
      await api.updateProject(id, { hidden: false })
      show(id, { given: { ...project, hidden: false } })
      setFollow(id); settle(id)
    } catch (e) {
      if (e.status === 404) { setHiddenReload((n) => n + 1); say(`${project.name} is no longer registered`) }
      else { const { line, detail } = errorText(e, { doing: `show ${project.name}` }); setProblem({ title: line, detail }) }
    } finally {
      setShowing('')
    }
  }
  // 숨긴다. 답을 기다리는 사이 다른 방으로 옮겼으면 그 방을 닫지 않고, 실패도 그 방의 한 줄이 아니라 알림으로 말한다. 성공하면 다시 읽기를 기다리지 않고 그 줄을 등록부 저장소에서 뺀다 -
  // 다시 읽기가 실패하면 낡은 줄이 남아 다시 열 수 있었다(Codex 6차 검토)
  const hide = async (project) => {
    const id = project.project_id
    setHiding((ids) => [...ids, id])
    try {
      await api.updateProject(id, { hidden: true })
      moveOn(id)
      dropProject(id)
      refreshProjects(true)
      say(`${project.name} is hidden`, { label: 'Undo', onClick: () => reveal(project) })
    } catch (e) {
      if (latest.current.opened?.id === id) throw e
      say({ text: errorText(e, { doing: `hide ${project.name}` }).line, tone: 'err' })
    } finally {
      setHiding((ids) => ids.filter((one) => one !== id))
    }
  }

  const watching = active && onCanvas && !view && !!record
  const seenId = (id) => (place.own ? hostKey(computerApi(place.own.deviceId), id) : id)          // 같은 저장소의 프로젝트는 두 컴퓨터에서 id 가 같다
  const { news, isNew } = useSeen(person, record ? seenId(record.project_id) : '', watching)

  // 방이 하나도 없을 때의 빈 화면 - 넓은 창은 캔버스, 좁은 창은 목록에 선다
  const adds = jobs.some((job) => job.state === 'running' || job.state === 'cancelling')
  const blank = loading || rooms.length > 0 ? null
    : place.gate ? PlaceGate && <PlaceGate key={place.id} model={model} onOpenSettings={onOpenSettings} />
    : registry ? !adds && (
      <EmptyState className="m-auto" icon={IconFolder} title={place.workspace ? `No projects in ${place.workspace} yet` : 'No projects yet'} testId="workspace-empty"
        action={can.addProject ? <CreateProjectButton busy={creating} onCreate={create} onAddFrom={setAdding} testId="workspace-empty-create" menuTestId="workspace-empty-add-more" /> : undefined} />
    ) : member ? Array.isArray(switcher.shared.rows) && <EmptyState className="m-auto" icon={IconFolder} title={`No projects in ${place.workspace} yet`} testId="workspace-shared-empty" />
      : live.denied ? <EmptyState className="m-auto" icon={IconFolder} title="Only the owner of this computer can open projects" testId="workspace-denied" />
        : live.available === false ? <EmptyState className="m-auto" icon={IconFolder} title="Projects aren't available on this version" testId="workspace-unavailable" />
          : live.error ? <ErrorState page title="Couldn't load projects" detail={live.error} onRetry={() => refreshProjects(true)} testId="workspace-error" /> : null
  const atBlank = wide && !view && !opened && !!blank     // 실패 한 줄은 누른 단추 곁에 선다

  const roomProps = { project: record, active: watching, enter, news, onBack: wide ? null : back }
  const canvas = view ? <PlaceView key={view} model={model} view={view} enter={enter} />
    : record && place.own ? <Room key={`${place.id}/${record.project_id}`} home={place.own} lost={place.lost} {...roomProps} model={model} />
    : record && member ? MemberRoom && <MemberRoom key={`${place.id}/${record.project_id}`} joined={away} tree={tree} {...roomProps} />
      : record ? <Room key={record.project_id} {...roomProps} model={model} hiding={hiding.includes(record.project_id)} onHide={() => hide(record)} onOpenChat={onOpenChat} onOpenAutomations={onOpenAutomations} />
        : opened ? <div className="flex-1 flex items-center justify-center"><ActivityIndicator label="Opening project" className="text-sm text-dim" live /></div>
          : <>{atBlank && problem && <ErrorState className="px-5 pt-4" {...problem} testId="workspace-notice" />}{wide && blank}</>
  const nav = (
    <RoomNav model={model} navRef={navRef} rows={rooms} member={member} loading={navLoading} current={view || moving ? '' : child?.id || opened?.id || ''} parent={opened?.id} isNew={(id, at) => isNew(seenId(id), at)} jobs={jobs} hidden={{ rows: hidden.rows.filter((p) => place.holds(p.project_id)), error: away ? '' : hidden.error }}
      showing={showing} creating={creating} problem={atBlank ? null : problem} lost={wide || place.gate ? '' : place.lost} blank={wide ? null : blank} onOpen={(p) => p.parent_id ? show(p.parent_id, { child: p.id }) : show(p.project_id)} onCreate={create} onAddFrom={setAdding} onShow={reveal}
      onView={(id) => { model.ui.setView(id); setFront('detail'); setEnter((e) => ({ n: e.n + 1, to: wide ? null : 'title' })) }}
      onRetry={() => refreshProjects(true)} onRetryHidden={() => setHiddenReload((n) => n + 1)} />
  )
  return (
    <div className="h-full min-h-0" data-testid="workspace-tab">
      <SplitView nav={nav} pane={front} onBack={view ? back : null} navLabel="Workspace">{canvas}</SplitView>
      {describing && (
        <CreateWithAgentDialog kind="project" onClose={() => setDescribing(false)} onManual={() => setAdding(true)}
          secondaryAction={{ label: 'Quick empty project', testId: 'assisted-create-empty-project', onClick: () => { createManaged() } }} />
      )}
      {adding && (
        <AddProjectDialog listAvailable={registry} initialSource={typeof adding === 'string' ? adding : null} placeName={model.place?.kind === 'organization' ? model.place.name : ''} onClose={() => setAdding(false)}
          onAdded={onAdded} onStarted={onStarted} />
      )}
      {tree?.askEl}
      {tree?.dialog && ProjectDialog && <ProjectDialog key={place.id} tree={tree} folders={rooms}
        onShow={(id, child) => show(id, { child, to: 'composer' })} />}
      {TeamDialogs && <TeamDialogs model={model} onOpenSettings={onOpenSettings} />}
      <Toast message={toast?.message} action={toast?.action} onClose={() => setToast(null)} />
    </div>
  )
}
