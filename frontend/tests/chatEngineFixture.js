// 진짜 Chat 화면(지은 앱에 든 채팅 엔진의 화면)을 엔진 없이 세우는 가짜 - 스펙 파일이 아니다. 앱과 화면은 진짜이고, 엔진의 HTTP 몇 줄과 소켓 하나만 여기서 답한다.
// 소켓의 글은 Effect RPC 의 JSON 꼴이다(`runtime/packages/client-runtime/src/rpc`). 값은 계약(`runtime/packages/contracts/src/orchestrationV2.ts`)의 글 꼴 그대로 적는다.
// 답하지 않은 부름은 붙잡아 둔다 - 아직 답하지 않은 서버와 같아서 화면이 되풀이해 묻지 않는다. 모델도 에이전트도 부르지 않는다.
import { readFileSync } from 'node:fs'
import { engineStatus } from './engineFixture.js'

const RUNTIME = '/api/runtime'
const ENVIRONMENT = 'environment-guide'
// 화면과 엔진의 판이 다르면 갱신하라는 줄이 선다 - 화면이 제 판으로 아는 값을 그대로 읽는다
const VERSION = JSON.parse(readFileSync(new URL('../../runtime/apps/web/package.json', import.meta.url), 'utf8')).version
const PROTOCOL = 2
const SCOPES = ['orchestration:read', 'orchestration:operate', 'settings:write', 'providers:manage', 'environment:maintain', 'preview:operate', 'diagnostics:read',
  'terminal:read', 'terminal:operate', 'source-control:write', 'filesystem:read', 'filesystem:write', 'relay:read', 'access:read']
export const FOLDER = 'C:/Projects/web-app'

const project = (id, title) => ({
  id, title, workspaceRoot: `C:/Projects/${title}`, repositoryIdentity: null, defaultModelSelection: null, scripts: [],
  createdAt: '2026-12-01T09:00:00.000Z', updatedAt: '2026-12-01T09:00:00.000Z',
})

const EFFORTS = [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'Extra high']]
/** 켜지고 로그인된 공급자 하나 - `models` 는 `[slug, 이름]` 이고 모델마다 노력 단계를 고를 수 있다 */
export const provider = (instanceId, driver, displayName, models) => ({
  instanceId, driver, displayName, enabled: true, installed: true, version: '1.0.0', status: 'ready', auth: { status: 'authenticated' }, checkedAt: '2026-12-01T09:00:00.000Z',
  models: models.map(([slug, name]) => ({
    slug, name, isCustom: false,
    capabilities: { optionDescriptors: [{ id: 'effort', label: 'Effort', type: 'select', role: 'reasoning', options: EFFORTS.map(([id, label]) => ({ id, label, ...(id === 'high' ? { isDefault: true } : {}) })) }] },
  })),
})

/** 사람이 만든 에이전트 하나 - `over` 에 `kind: 'team'` 을 주면 저장한 팀의 줄이다(계약 4.1) */
export const engineAgent = (agentId, name, { driver = 'claudeAgent', model = null, description = '', ...over } = {}) => ({
  agentId, instanceId: `nabla-${agentId}`, name, description, accentColor: null, baseDriver: driver, homePath: null, model, allowedModels: [], effort: null,
  runtimeModeCeiling: null, delegatable: true, enabled: true, builtIn: false, revision: 1, refusal: null, ...over,
})

const base = (thread, run, id, ordinal, at) => ({
  id, threadId: thread, runId: run, nodeId: null, providerThreadId: null, providerTurnId: null, nativeItemRef: null, parentItemId: null,
  ordinal, status: 'completed', title: null, startedAt: at, completedAt: at, updatedAt: at,
})

/** 대화 하나를 계약의 꼴로 짓는다. `turns` 는 `{ask, steps: [{type, …}], answer, seconds}` 이고 `minutes` 는 마지막 차례가 끝난 때다. 앞 차례는 오 분씩 먼저 끝났다 */
export function thread(id, title, { projectId = 'web-app', model, minutes = 5, turns = [], over = {}, requests = [], extra = [] } = {}) {
  const ended = (n) => Date.now() - (minutes + (turns.length - 1 - n) * 5) * 60_000
  const at = new Date(ended(turns.length - 1)).toISOString()
  const items = []
  const runs = []
  turns.forEach((turn, n) => {
    const run = `${id}-run-${n}`
    const steps = turn.steps || []
    const started = ended(n) - (turn.seconds ?? 48) * 1000
    // 걸린 시간은 차례의 첫 일과 마지막 일의 때로 센다 - 일은 그 사이에 고르게 놓는다
    const when = (k) => new Date(started + ((ended(n) - started) * k) / (steps.length + 1)).toISOString()
    const push = (item, k) => items.push({ ...base(id, run, `${run}-${items.length}`, items.length, when(k)), ...item })
    push({ type: 'user_message', messageId: `${run}-ask`, text: turn.ask, attachments: [], inputIntent: 'turn_start', createdBy: 'user', creationSource: 'web' }, 0)
    steps.forEach((step, k) => push(step, k + 1))
    if (turn.answer) push({ type: 'assistant_message', messageId: `${run}-answer`, text: turn.answer, streaming: false }, steps.length + 1)
    runs.push({
      id: run, threadId: id, ordinal: n + 1, providerInstanceId: model.instanceId, modelSelection: model, providerThreadId: null,
      userMessageId: `${run}-ask`, rootNodeId: null, activeAttemptId: null, status: 'completed', requestedAt: when(0),
      startedAt: when(0), completedAt: when(steps.length + 1), checkpointId: null, contextHandoffId: null,
    })
  })
  const shell = {
    id, projectId, title, providerInstanceId: model.instanceId, modelSelection: model, runtimeMode: 'full-access', interactionMode: 'default',
    branch: 'main', worktreePath: null, activeProviderThreadId: null, lineage: { rootThreadId: id, parentThreadId: null, relationshipToParent: null },
    forkedFrom: null, createdBy: 'user', creationSource: 'web', latestRunId: runs.at(-1)?.id ?? null, activeRunId: null,
    status: runs.length ? 'completed' : 'idle', pendingRuntimeRequest: null, latestVisibleMessage: null, latestUserMessageAt: at,
    hasActionableProposedPlan: false, itemCount: items.length, visibleItemCount: items.length, createdAt: at, updatedAt: at, archivedAt: null,
    settledOverride: null, settledAt: null, lastVisitedAt: at, deletedAt: null, ...over,
  }
  const all = [...items, ...extra.map((item, n) => ({ ...base(id, runs.at(-1)?.id ?? null, `${id}-extra-${n}`, items.length + n, at), ...item }))]
  return { shell, items: all, runs, requests }
}

const projection = ({ shell, items, runs, requests, subagents = [] }) => ({
  thread: {
    id: shell.id, projectId: shell.projectId, title: shell.title, providerInstanceId: shell.providerInstanceId, modelSelection: shell.modelSelection,
    runtimeMode: shell.runtimeMode, interactionMode: shell.interactionMode, branch: shell.branch, worktreePath: shell.worktreePath,
    activeProviderThreadId: null, lineage: shell.lineage, forkedFrom: null, createdBy: 'user', creationSource: 'web', createdAt: shell.createdAt,
    updatedAt: shell.updatedAt, archivedAt: null, settledOverride: shell.settledOverride, settledAt: shell.settledAt, lastVisitedAt: shell.lastVisitedAt, deletedAt: null,
  },
  runs, attempts: [], nodes: [], subagents, providerSessions: [], providerThreads: [], providerTurns: [], runtimeRequests: requests, messages: [], plans: [],
  turnItems: items, checkpointScopes: [], checkpoints: [], contextHandoffs: [], contextTransfers: [],
  visibleTurnItems: items.map((item, position) => ({ position, visibility: 'local', sourceThreadId: shell.id, sourceItemId: item.id, item })),
  updatedAt: shell.updatedAt,
})

/**
 * 엔진의 HTTP 와 소켓을 답한다. `threads` 는 `thread()` 의 줄, `agents` 는 계약 4.1 의 에이전트 줄이다. 답하지 않은 부름의 이름은 돌려주는 `held` 에, 모르는 HTTP 는 `missed` 에 남는다.
 */
export async function stubChatEngine(page, { threads = [], providers = [], agents = [], projects = ['web-app'], settings = {}, answers = {} } = {}) {
  const seen = { held: [], missed: [] }
  const descriptor = {
    environmentId: ENVIRONMENT, label: 'Home PC', platform: { os: 'windows', arch: 'x64' }, serverVersion: VERSION, orchestrationProtocolVersion: PROTOCOL,
    // 화면이 보고 단추를 세우는 것만 진짜 엔진(`runtime/apps/server/src/environment/ServerEnvironment.ts`)의 값으로 적는다
    capabilities: {
      repositoryIdentity: true, attachmentUploads: true, questionAttachments: true, fileAttachments: { maxUploadBytes: 50 * 1024 * 1024 }, pullRequests: true, sideChats: true,
      threadSettlement: true, threadSnooze: true, threadPinning: true, threadStop: true, threadForceStop: true, threadVisitedTracking: true, threadPullRequests: true,
    },
  }
  const auth = { policy: 'loopback-browser', bootstrapMethods: ['one-time-token'], sessionMethods: ['browser-session-cookie'], sessionCookieName: 'nabla_engine_session' }
  const config = {
    environment: descriptor, auth, cwd: FOLDER, keybindingsConfigPath: 'C:/Nabla/keybindings.json', keybindings: [], issues: [], providers, availableEditors: [],
    observability: { logsDirectoryPath: 'C:/Nabla/logs', localTracingEnabled: false, otlpTracesEnabled: false, otlpMetricsEnabled: false }, settings,
    threadSnapshotPagination: true, threadResumeCompletionMarker: true, shellResumeCompletionMarker: true,
  }
  const live = {
    'orchestration.subscribeShell': () => [
      { kind: 'snapshot', snapshot: { schemaVersion: 1, snapshotSequence: 1, projects: projects.map((name) => project(name, name)), threads: threads.map((t) => t.shell), archivedThreads: [] } },
      { kind: 'synchronized' },
    ],
    'orchestration.subscribeThread': ({ threadId }) => {
      const found = threads.find((t) => t.shell.id === threadId)
      return found ? [{ kind: 'snapshot', snapshotSequence: 1, projection: projection(found) }, { kind: 'synchronized' }] : null
    },
    subscribeServerConfig: () => [{ version: 1, type: 'snapshot', config }],
    subscribeTerminalMetadata: () => [{ type: 'snapshot', terminals: [] }],
    'nabla.subscribeAgents': () => [{ revision: 'r1', agents }],
    ...answers.live,
  }
  const once = {
    // 새 대화는 폴더의 설정 파일(nabla-project.json)을 읽은 뒤에 열린다 - 없는 파일로 답한다
    'projects.readFile': ({ relativePath }) => ({ relativePath, contents: '', byteLength: 0, truncated: false, exists: false }),
    'server.getConfig': () => config, 'server.probe': () => ({}), ...answers.once,
  }
  await page.route((url) => url.pathname === '/api/engine/status', (route) => route.fulfill({ json: engineStatus() }))
  await page.route((url) => url.pathname === '/api/engine/embed', (route) => route.fulfill({ json: { url: `${RUNTIME}/#token=guide` } }))
  await page.route((url) => url.pathname.startsWith(`${RUNTIME}/`), (route) => {
    const path = new URL(route.request().url()).pathname.slice(RUNTIME.length)
    if (path === '/.well-known/nabla-engine/environment') return route.fulfill({ json: descriptor })
    if (path === '/api/auth/session') return route.fulfill({ json: { authenticated: true, auth, scopes: SCOPES, sessionMethod: 'browser-session-cookie', expiresAt: '2099-01-01T00:00:00.000Z' } })
    seen.missed.push(`${route.request().method()} ${path}`)
    return route.fulfill({ status: 404, json: {} })
  })
  await page.routeWebSocket((url) => url.pathname === `${RUNTIME}/ws`, (ws) => {
    const send = (message) => ws.send(JSON.stringify(message))
    ws.onMessage((raw) => {
      for (const message of [JSON.parse(raw)].flat()) {
        if (message._tag === 'Ping') send({ _tag: 'Pong' })
        if (message._tag !== 'Request') continue
        const { id: requestId, tag, payload } = message
        if (live[tag]) {
          const values = live[tag](payload || {})
          if (values && tag === 'orchestration.subscribeThread') {
            let snapshotSequence = 1
            seen.refreshThread = (chat) => send({ _tag: 'Chunk', requestId, values: [
              { kind: 'snapshot', snapshotSequence: ++snapshotSequence, projection: projection(chat) },
              { kind: 'synchronized' },
            ] })
          }
          if (values) send({ _tag: 'Chunk', requestId, values })
          else seen.held.push(tag)
        } else if (once[tag]) send({ _tag: 'Exit', requestId, exit: { _tag: 'Success', value: once[tag](payload || {}) } })
        else seen.held.push(tag)
      }
    })
  })
  return seen
}
