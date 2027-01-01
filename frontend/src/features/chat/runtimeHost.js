// Chat 의 네이티브 런타임(D685 Milestone 3 - 계약 `runtime/docs/nabla/interface.md` 6절 「Native host API」)을 Nabla 에 잇는 호스트다 - 모듈 수준 저장소(Provider 없음).
// 런타임 묶음(`@nabla-engine/web/native`)은 처음 쓸 때 동적으로 읽는다 - 앱의 첫 묶음에 싣지 않는다(tests/governance/test_app_code_split.py). 레일의 Chat
// 항목에 포인터나 초점이 오면 미리 읽는다(`preloadRuntime`). 런타임은 문서마다 한 번 선다 - 세션 하나 · WebSocket 하나를 Chat · Inbox · Tasks · Settings · Agent Hub 가 함께 쓴다.
// 호스트가 런타임에 내주는 값(`{current, subscribe}`): 칠한 테마(`<html data-theme>`), 런타임 사이드바의 Inbox 수와 Tasks 점(chatViews.js 의 수), GitHub 으로 프로젝트를
// 더할 수 있는가, 등록부의 프로젝트(이름과 폴더), 조직 구역과 조직 메시지 표(Pro 확장이 놓는다), 데스크톱 숨긴 제목 줄의 여백. 런타임이 Nabla 에 청하는 것: 자리 열기(`openPlace` - 닫힌 목록을 한 번 더
// 잰다), 지금 보이는 Inbox · Tasks(`onView`), 로그인 표(`embed` - `POST /api/engine/embed`, 런타임이 처음과 세션이 끊긴 뒤에만 청한다). 틀 · 창 사이의 글은 없다.
import { api } from '../../api.js'
import { SECTION_IDS } from '../../components/settings/sections.js'
import { setEngineView, subscribeViewCounts, viewCountsNow } from '../engine-chat/chatViews.js'
import { projectCreatedPayload, readOpenMessage, viewsBadges } from '../engine-chat/engineChat.js'
import { openPlace } from '../engine-chat/placeOpener.js'
import { connectPairing } from './runtimePairing.js'

/** 런타임의 화면과 그 화면이 연 떠 있는 층 - runtime/apps/web/src/nabla/native/mode.ts 의 `NATIVE_RUNTIME_SCOPE` 와 같은 표다 */
export const RUNTIME_SCOPE = '[data-nabla-runtime], [data-base-ui-portal]'
/** 런타임 안에 선 Nabla 의 보기(Inbox · Tasks · 동료 세션) - 그 안의 키는 Nabla 의 것이다 */
const NABLA_VIEW_SCOPE = '[data-nabla-view]'

/** 그 자리가 런타임의 화면 안인가(그 안에 선 Nabla 의 보기는 아니다) - 그 안의 ⌘K 는 런타임의 팔레트를 연다 */
export function insideRuntime(target) {
  return !!target && typeof target.closest === 'function' && target.closest(RUNTIME_SCOPE) !== null && target.closest(NABLA_VIEW_SCOPE) === null
}

function store(initial, same = Object.is) {
  let value = initial
  const listeners = new Set()
  return {
    current: () => value,
    subscribe: (fn) => { listeners.add(fn); return () => listeners.delete(fn) },
    set: (next) => {
      if (same(next, value)) return
      value = next
      for (const fn of [...listeners]) fn()
    },
  }
}

const NO_TITLEBAR = Object.freeze({ active: false, insetRight: 0, height: 0 })
const sameTitlebar = (a, b) => a.active === b.active && a.insetRight === b.insetRight && a.height === b.height
const projectSources = store(null)
const projects = store(null)
const orgs = store(null)
const orgMessages = store(null)
const sameJson = (a, b) => JSON.stringify(a) === JSON.stringify(b)
const assistantThreads = store([], sameJson)
export const setAssistantThreads = (ids) => assistantThreads.set(ids)
const orgOffers = store([], sameJson)
let connectOrgs = null
export const botChats = store([])
const channels = store(null, sameJson)
const computers = store([], sameJson)
const titlebar = store(NO_TITLEBAR, sameTitlebar)

const paintedTheme = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')
const theme = {
  current: paintedTheme,
  // lib/theme.js 의 System 은 OS 밝기가 바뀔 때 이 속성만 다시 칠하므로, 고른 값이 아니라 속성을 본다
  subscribe: (fn) => {
    const observer = new MutationObserver(fn)
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => observer.disconnect()
  },
}

let badgesFor = null
let badgesValue = null
const badges = {
  current: () => {
    const counts = viewCountsNow()
    if (counts !== badgesFor) {
      badgesFor = counts
      badgesValue = viewsBadges(counts)
    }
    return badgesValue
  },
  subscribe: subscribeViewCounts,
}

// 런타임의 `/nabla/*` 페이지와 옆 칸에 놓을 Nabla 의 보기 - RuntimeChat 이 처음 읽힐 때 채운다(`provideRuntimeViews`). 런타임은 그릴 때마다 읽는다
const views = { inbox: null, tasks: null, team: null, botChat: null, channel: null, channelHead: null, agentIcon: null, agentMark: null, assistantIcon: null, teamIcon: null, teamRun: null, assistantWork: null, threadRequests: null }
// 채팅 안의 빌더 카드가 읽고 저장하는 길 - RuntimeChat 이 놓는다(`provideRuntimeBuilder`). `builderThere(deviceId)` 는 본인의 다른 컴퓨터에서 도는 대화의 것이다(D886)
let builder = null
let builderThere = null
let devices = new Map()                                  // 엔진의 id -> Connect 의 기기 - 그 컴퓨터로 가는 길은 Nabla 만 안다
// 채팅에서 부탁한 팀 실행을 대화의 카드가 따라가는 길(D790) - RuntimeChat 이 놓는다(`provideRuntimeTeamRuns`)
let teamRuns = null
// 채팅에서 저장한 Routine 을 대화의 카드가 따라가고 켜는 길 - RuntimeChat 이 놓는다(`provideRuntimeRoutines`). `routinesThere(deviceId)` 는 본인의 다른 컴퓨터의 것이다(D886)
let routines = null
let routinesThere = null
let reports = null
// 프로젝트가 스스로 시작하는 것과 사람의 답을 카드가 읽고 적는 길(D890) - RuntimeChat 이 놓는다(`provideRuntimeFolderTrust`)
let folderTrust = null
// 런타임이 청한 자리를 셸의 입구보다 먼저 받는 손잡이 - Chat 칸이 Sources 줄의 Create project 창을 그 칸 위에 연다(D697)
let placeHandler = null
// 이 문서가 데스크톱의 작은 창인가(D841) - 런타임이 대화 목록과 제 머리를 그리지 않고, 다른 대화의 알림과 에이전트의 브라우저는 본 창에 맡긴다
let quick = false

/** 그 대화가 도는 컴퓨터로 가는 길 - 이 앱이 닿을 수 있는 본인의 컴퓨터가 아니면 null */
function wayTo(environmentId, there) {
  const deviceId = devices.get(environmentId)
  return (deviceId && there?.(deviceId)) || null
}

const host = Object.freeze({
  theme,
  badges,
  projectSources,
  projects,
  orgs,
  orgMessages,
  orgOffers,
  assistantThreads,
  connectOrgs: (id) => { void connectOrgs?.(id) },
  botChats,
  channels,
  computers,
  titlebar,
  views,
  get builder() { return builder },
  builderFor: (environmentId) => wayTo(environmentId, builderThere),
  get teamRuns() { return teamRuns },
  get reports() { return reports },
  get routines() { return routines },
  routinesFor: (environmentId) => wayTo(environmentId, routinesThere),
  get folderTrust() { return folderTrust },
  get quick() { return quick },
  openPlace: (place, onRecovered) => {
    const checked = readOpenMessage({ ...place, type: 'nabla:open' }, SECTION_IDS)
    if (!checked || (checked.environmentId && !computers.current().some((one) => one.environmentId === checked.environmentId))) return false
    if (placeHandler?.(checked)) return true
    return openPlace(checked, onRecovered)
  },
  onView: (view) => setEngineView(view),
  embed: () => api.engine.embed(),
})

/** Nabla 의 보기들(`{inbox, tasks, team, …}` - React 부품)을 놓는다 */
export function provideRuntimeViews(next) {
  Object.assign(views, next)
}

/** 빌더 카드의 길(chatBuilder.js)과 다른 컴퓨터의 것(awayBuilder.js)을 놓는다 */
export function provideRuntimeBuilder(next, there = null) {
  builder = next
  builderThere = there
}

/** 팀 실행 카드의 길(teamRuns.js)을 놓는다 */
export function provideRuntimeTeamRuns(next) {
  teamRuns = next
}

/** Routine 카드의 길(routineCards.js)과 다른 컴퓨터의 것(awayRoutines.js)을 놓는다 */
export function provideRuntimeRoutines(next, there = null) {
  routines = next
  routinesThere = there
}

export function provideRuntimeReports(next) {
  reports = next
}

/** 프로젝트가 스스로 시작하는 것을 묻는 카드의 길(folderTrust.js)을 놓는다 */
export function provideRuntimeFolderTrust(next) {
  folderTrust = next
}

/** 셸의 입구보다 먼저 자리를 받는 함수(참을 돌려주면 받았다)를 건다 - 걷는 함수를 돌려준다 */
export function setRuntimePlaceHandler(fn) {
  placeHandler = typeof fn === 'function' ? fn : null
  return () => { if (placeHandler === fn) placeHandler = null }
}

/** 이 문서는 작은 창이다 - 런타임을 띄우기 전에 부른다(features/quick-window/QuickApp.jsx) */
export const setRuntimeQuick = () => { quick = true }

/** 작은 창이 본 창에 청한 자리를 연다 - 런타임의 청과 같은 닫힌 목록으로 잰다 */
export const openNablaPlace = (place) => host.openPlace(place)

export const setRuntimeProjectSources = (state) => projectSources.set(state)
/** 등록부의 프로젝트(`chatProjects` 의 꼴) - 아직 읽지 못했으면 null */
export const setRuntimeProjects = (rows) => projects.set(rows ?? null)
export const setRuntimeOrgs = (payload) => orgs.set(payload ?? null)
export const setRuntimeOrgMessages = (payload) => orgMessages.set(payload ?? null)
/** 한 번 더 이어야 조직을 보여 주는 본인의 다른 컴퓨터 `[{ id, computer, busy, said }]` 와, 목록의 그 줄에서 누르는 Connect */
export function setRuntimeOrgOffers(rows, connect) {
  connectOrgs = connect
  orgOffers.set(rows)
}
/** 본인의 다른 컴퓨터 `[{ environmentId, deviceId, name, connected }]` - Chat 이 그 컴퓨터의 로그인을 청하고(D883) 거기서 도는 대화의 카드를 누를 수 있다(D886). 런타임에는 이름과 엔진의 id 만 준다 */
export function setRuntimeComputers(rows) {
  // 데이터 폴더를 옮긴 컴퓨터 둘은 같은 엔진 id 를 말한다 - 지금 이어진 것이 하나뿐이면 그것이고, 아니면 어느 쪽인지 알 수 없어 둘 다 뺀다
  const known = rows.filter((row) => rows.every((other) => other === row || other.environmentId !== row.environmentId || (row.connected && !other.connected)))
  devices = new Map(known.map(({ environmentId, deviceId }) => [environmentId, deviceId]))
  computers.set(known.map(({ environmentId, name }) => ({ environmentId, name })))
}
/** 조직 프로젝트의 채널(D910) `[{ id, name, organization, unread }]` - 목록에 서는 차례다. 아직 모르면 null 이고, 그 동안 런타임이 이 브라우저가 기억하는 줄을 보인다(D783) */
export const setRuntimeChannels = (rows) => channels.set(rows)
export const setRuntimeBotChats = (payload) => botChats.set(Array.isArray(payload) ? payload : [])
export const setRuntimeTitlebar = (next) => titlebar.set(next?.active ? { active: true, insetRight: next.insetRight, height: next.height } : NO_TITLEBAR)

let loading = null
/** 런타임 묶음을 읽는다 - 한 번 읽은 묶음을 다시 쓰고, 읽지 못했으면 다음 부름이 다시 읽는다 */
export function loadRuntime() {
  if (!loading) {
    loading = import('@nabla-engine/web/native')
    loading.catch(() => { loading = null })
  }
  return loading
}

/** 레일의 Chat 항목에 포인터나 초점이 오면 미리 읽는다 - 실패는 삼킨다(Chat 칸이 열 때 말한다) */
export function preloadRuntime() {
  loadRuntime().catch(() => {})
}

let handle = null
/** 런타임을 띄운다 - 문서마다 한 번이고 손잡이로 풀린다 */
export async function startRuntime() {
  const native = await loadRuntime()
  handle ??= native.startNativeRuntime(host)
  return handle
}

/** 이 브라우저가 기억하는 목록과 설정으로 먼저 그릴 Chat 의 화면(D783) - 엔진에는 아무것도 묻지 않는다. 기억이 모자라면 null 이고, 그때는 엔진이 답한 뒤에 그린다 */
export const earlyRuntimeView = () => startRuntime()
  .then(async (runtime) => ((await runtime.early()) ? (await loadRuntime()).RuntimeView : null))

/** 로그인과 Chat 의 첫 읽기까지 마친 런타임의 손잡이 - 아직 서지 못하면 거절한다 */
export const readyRuntime = () => startRuntime().then((runtime) => runtime.ready().then(() => runtime))

/** 이 PC 의 프로젝트로 Chat 의 새 초안을 연다 - 엔진이 모르는 폴더면 런타임이 제 프로젝트로 더한다. 런타임이 받지 않는 꼴이면 아무 일도 없다 */
export function openProjectInChat({ project_id: id, path }) {
  const payload = projectCreatedPayload(id, path)
  if (payload) readyRuntime().then((runtime) => runtime.openProject(payload), () => {})
}

/** 세션을 다시 확인하고(엔진이 잊었으면 새 표로) 다시 로그인한 런타임의 손잡이 - Chat · Settings 의 Retry 가 부르고, 함께 눌러도 시도는 하나다 */
export const reconnectRuntime = () => startRuntime().then((runtime) => runtime.reconnect().then(() => runtime))

/** 한 칸의 시도 - 첫 시도는 로그인만, 그 뒤(Retry · 다시 묻기)는 다시 로그인한다 */
export const runtimeForAttempt = (attempt) => (attempt === 0 ? readyRuntime() : reconnectRuntime())

/** 이미 띄운 런타임의 손잡이, 아니면 null */
export const runtimeHandleNow = () => handle

const pairing = connectPairing({ runtime: readyRuntime })
/** Settings › Computers 의 기기 짝짓기 · 풀기(D684 · #757) - 런타임의 답으로 풀리는 약속이다 */
export const pairConnectDevice = pairing.pair
export const unpairConnectDevice = pairing.unpair
export const onConnectResult = pairing.onResult
