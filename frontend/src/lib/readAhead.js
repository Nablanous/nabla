// 한가한 시간 읽어두기(D927) - 첫 화면이 선 뒤 브라우저가 한가할 때 다른 탭 코드와 첫 답을 하나씩 미리 읽는다.
// 로그인 확인 · 모델 호출 · 과금 호출 · 끊긴 컴퓨터 연결은 절대 시작하지 않는다.
import { api, computerApi, requestsOpen } from '../api.js'
import { extensionSlot } from './extensions.js'
import { lastSeen, onForgetLastSeen } from './lastSeen.js'
import { readFirst } from './liveData.js'
import { readOrganizations } from './organizations.js'
import { storedUnder } from './storage.js'
import { prefetchAgentStatuses } from './useAgentStatus.js'
import { DEFAULT_COOLDOWN_MS, DEFAULT_INITIAL_DELAY_MS, buildReadAheadSteps, createReadAheadController } from './readAheadPlan.js'

const LAST_ROOM_PREFIX = 'nabla.workspace.room.'

function scheduleIdle(cb) {
  if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
    return { kind: 'idle', id: window.requestIdleCallback(() => cb(), { timeout: 2_000 }) }
  }
  return { kind: 'timer', id: setTimeout(cb, 80) }
}

function cancelIdle(handle) {
  if (!handle) return
  if (handle.kind === 'idle' && typeof window !== 'undefined' && typeof window.cancelIdleCallback === 'function') {
    window.cancelIdleCallback(handle.id)
  } else if (handle.kind === 'timer') {
    clearTimeout(handle.id)
  }
}

// 누르고 쓰고 굴리는 동안은 그 일이 먼저다
const USER_EVENTS = ['pointerdown', 'keydown', 'wheel', 'touchmove']
function bindUserAction(onAction) {
  if (typeof window === 'undefined') return () => {}
  const options = { capture: true, passive: true }
  for (const type of USER_EVENTS) window.addEventListener(type, onAction, options)
  return () => { for (const type of USER_EVENTS) window.removeEventListener(type, onAction, options) }
}

function bindVisibility(onChange) {
  if (typeof document === 'undefined') return () => {}
  document.addEventListener('visibilitychange', onChange)
  return () => document.removeEventListener('visibilitychange', onChange)
}

/** 로컬 저장소에서 이 컴퓨터의 마지막 방 id 를 찾는다(개인 자리 우선, 없으면 첫 기록) */
function findLocalLastRoom() {
  const entries = storedUnder(LAST_ROOM_PREFIX)
  let fallback = ''
  for (const [key, value] of Object.entries(entries)) {
    if (!value || key.includes('.own:') || key.includes('.joined:')) continue
    if (key.endsWith('.personal')) return value
    if (!fallback) fallback = value
  }
  return fallback
}

/** 로컬 저장소에서 특정 본인 컴퓨터(`own:<deviceId>/<orgId>`)의 마지막 방을 찾는다 */
function findRemoteLastRoom(deviceId) {
  const entries = storedUnder(LAST_ROOM_PREFIX)
  const marker = `.own:${deviceId}/`
  for (const [key, value] of Object.entries(entries)) {
    const idx = key.indexOf(marker)
    if (idx < 0 || !value) continue
    const orgId = key.slice(idx + marker.length)
    if (orgId) return { orgId, roomId: value }
  }
  return null
}

let screens = []

function buildBrowserSteps() {
  let cachedRosterIds = []
  let cachedLocalOrgs = []

  const codeSteps = [
    ...screens.map((screen, i) => ({ name: `code:screen:${i}`, run: () => screen.preload() })),
    {
      name: 'code:hub-extras',
      run: async () => {
        const mod = await import('../features/agent-hub/AgentHub.jsx')
        const loaders = typeof mod.preloadHubExtras === 'function' ? mod.preloadHubExtras() : []
        return loaders.map((load, i) => ({ phase: 'code', name: `code:hub-extra:${i}`, run: () => load() }))
      },
    },
    {
      name: 'code:settings-sections',
      run: async () => {
        const mod = await import('../components/settings/SettingsPane.jsx')
        const loaders = typeof mod.preloadSettingsChunks === 'function' ? mod.preloadSettingsChunks() : []
        return loaders.map((load, i) => ({ phase: 'code', name: `code:settings:${i}`, run: () => load() }))
      },
    },
  ]

  const teamAhead = extensionSlot('team')?.readAhead || null

  const localSteps = [
    {
      name: 'local:registry',
      run: async () => {
        const reg = await readFirst.registry()
        cachedRosterIds = Array.isArray(reg?.roster) ? reg.roster.map((a) => a.id).filter(Boolean) : []
      },
    },
    {
      // cachedOnly: true, opened: false -> 로그인 확인을 시작하지 않고 캐시된 상태만 읽어 둔다(D927)
      name: 'local:agent-statuses',
      run: () => (cachedRosterIds.length ? prefetchAgentStatuses(cachedRosterIds) : Promise.resolve()),
    },
    { name: 'local:projects', run: readFirst.projects },
    {
      name: 'local:last-room',
      run: async () => {
        const roomId = findLocalLastRoom()
        if (!roomId) return
        const { prefetchProjectRoom } = await import('../features/workspace/useRoom.js')
        await prefetchProjectRoom(api, roomId)
      },
    },
    {
      name: 'local:organizations',
      run: async () => {
        const { doc } = await readOrganizations({ maxAgeMs: DEFAULT_COOLDOWN_MS })
        cachedLocalOrgs = Array.isArray(doc?.organizations) ? doc.organizations : []
      },
    },
    {
      name: 'local:subprojects',
      run: async () => {
        const firstOrg = cachedLocalOrgs[0]
        if (!firstOrg?.id) return
        await lastSeen.read(`subprojects:${firstOrg.id}`, async () => {
          const doc = await api.workspaceProjects(firstOrg.id)
          const rows = (doc.projects || []).filter((p) => p.parent_id)
          return { key: firstOrg.id, rows, version: doc.projects_version, counts: doc.counts, supported: !!doc.projects_version || rows.length > 0, error: null }
        }, { scopes: ['org', `org:${firstOrg.id}`], maxAgeMs: DEFAULT_COOLDOWN_MS })
      },
    },
    { name: 'local:teams', run: readFirst.teams },
    {
      name: 'local:ready-teams',
      run: () => lastSeen.read('hub:ready-teams', () => api.readyTeams().then(({ teams = [] }) => teams.filter((t) => !t.team)), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }),
    },
    { name: 'local:routines', run: readFirst.routines },
    { name: 'local:runs', run: () => lastSeen.read('runs:list:all', () => api.runs(), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:runs-summary', run: () => lastSeen.read('runs:summary', () => api.runsSummary(), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:audit', run: readFirst.activity },
    { name: 'local:tasks-personal', run: () => lastSeen.read('tasks:personal', () => api.taskBoard({ scope: 'personal' }), { scopes: ['tasks', 'local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    ...(teamAhead?.warmLocalTaskBoards ? [{ name: 'local:tasks-boards', run: () => teamAhead.warmLocalTaskBoards() }] : []),
    { name: 'local:skills', run: readFirst.skills },
    { name: 'local:memory-status', run: () => lastSeen.read('settings:memory-status', () => api.memoryStatus(), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:memory-settings', run: () => lastSeen.read('settings:memory-settings', () => api.memorySettings(), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:memory-embeddings', run: () => lastSeen.read('settings:memory-embeddings', () => api.memoryEmbeddings(), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:memory-core-blocks', run: () => lastSeen.read('settings:memory-core-blocks', () => api.memoryCoreBlocks().then((d) => (Array.isArray(d?.blocks) ? d.blocks : [])), { scopes: ['local'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    { name: 'local:team-memory-scopes', run: () => lastSeen.read('settings:team-memory-scopes', () => api.teamMemoryScopes(), { scopes: ['org'], maxAgeMs: DEFAULT_COOLDOWN_MS }) },
    // 마지막 단계: 이미 이어진 본인 다른 컴퓨터를 확인해 조직 목록 · 마지막 방 · Agent Hub · Routines 를 하나씩 읽는다(끊긴 컴퓨터에는 절대 연결하지 않는다)
    {
      name: 'remote:discover',
      run: async () => {
        const { refreshConnectHosts } = await import('./connectHosts.js')
        const snap = await refreshConnectHosts()
        if (!snap?.signedIn) return []
        const account = snap.status?.account?.user_id || ''
        const connected = (snap.hosts || []).filter((h) => h && !h.isSelf && h.connected === true && h.deviceId)
        if (!connected.length) return []
        return buildReadAheadSteps({
          remoteHosts: connected,
          remoteStepsForHost: (host) => {
            const id = host.deviceId
            const scopes = ['remote', `computer:${id}`]
            return [
              {
                name: `remote:${id}:orgs`,
                run: async () => {
                  if (teamAhead?.warmOwnOrganizations && account) {
                    await teamAhead.warmOwnOrganizations(account, id)
                  }
                },
              },
              {
                name: `remote:${id}:last-room`,
                run: async () => {
                  const last = findRemoteLastRoom(id)
                  if (!last) return
                  if (teamAhead?.warmOwnOrgProjects) {
                    await teamAhead.warmOwnOrgProjects(id, last.orgId)
                  }
                  const { prefetchProjectRoom } = await import('../features/workspace/useRoom.js')
                  await prefetchProjectRoom(computerApi(id), last.roomId)
                },
              },
              {
                name: `remote:${id}:agent-hub`,
                run: async () => {
                  const { readRemoteHub } = await import('../features/agent-hub/OtherHub.jsx')
                  await lastSeen.read(`computer:${id}:agent-hub`, () => readRemoteHub(computerApi(id)), { scopes, maxAgeMs: DEFAULT_COOLDOWN_MS })
                },
              },
              {
                name: `remote:${id}:routines`,
                run: async () => {
                  const { readRemoteRoutines } = await import('../components/automations/OtherRoutines.jsx')
                  await lastSeen.read(`computer:${id}:routines`, () => readRemoteRoutines(computerApi(id)), { scopes, maxAgeMs: DEFAULT_COOLDOWN_MS })
                },
              },
            ]
          },
        })
      },
    },
  ]

  return buildReadAheadSteps({ codeSteps, localSteps })
}

const controller = createReadAheadController({
  resolveSteps: buildBrowserSteps,
  scheduleIdle,
  cancelIdle,
  isHidden: () => typeof document !== 'undefined' && document.visibilityState === 'hidden',
  isAllowed: () => requestsOpen(),
  onVisibilityChange: bindVisibility,
  onUserAction: bindUserAction,
  cooldownMs: DEFAULT_COOLDOWN_MS,
  initialDelayMs: DEFAULT_INITIAL_DELAY_MS,
})

// 로그아웃 · 사용자 전환 때 진행 중인 읽어두기를 멈추고 쿨다운도 비운다(D927)
onForgetLastSeen((ev) => {
  if (ev.type === 'all') controller.reset()
})

/** 첫 화면이 선 뒤 한가한 시간에 다른 화면(`ahead`, `preload()` 가 있는 부품)의 코드와 첫 답을 차례로 미리 읽는다(D927). 멈추는 함수를 돌려준다. */
export function startReadAhead(ahead = []) {
  screens = ahead
  return controller.start()
}
