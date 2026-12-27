// 연결 카드의 순수 모델(features/marketplace/connect/connectModel.js · lib/appRequests.js) - 화면 없이 node 에서 잰다. 서버의 요청 기록을 어떻게 읽는가(빠진 칸은 안전한 쪽으로) ·
// 어느 요청이 Inbox 에 그려지는가(대화 턴 아래 자리는 D654 에서 걷었다) · 요청이 어느 단계인가 · 로그인 주소를 열어도 되는가 · 키와 거절 본문의 꼴. 브라우저는 열지 않는다(`page` 를 쓰지 않는다).
import { test, expect } from '@playwright/test'
import { requestExpired, requestWaiting, waitingRequestCount } from '../src/lib/appRequests.js'
import * as m from '../src/features/marketplace/connect/connectModel.js'

const NOW = Date.parse('2026-10-24T12:00:00Z')
const HOUR = 3_600_000
const iso = (offset) => new Date(NOW + offset).toISOString()

// 서버 기록 하나(PRD §5.1) - 빠뜨린 칸을 시험이 고른다
const raw = (o = {}) => ({
  id: 'apr_1', agent_id: 'claude', app: 'notion', scopes: [], access: 'write', reason: '', origin: { kind: 'run', run_id: 'run-1', node: 'agent' },
  requested_by: 'agent:claude', state: 'pending', created_at: iso(-HOUR), expires_at: iso(23 * HOUR), ...o,
})
const row = (o = {}) => m.connectRow(raw(o))

test('waiting requests are the pending ones that have not expired and were not made by the person in the Apps tab', () => {
  expect(requestWaiting(raw(), NOW)).toBe(true)
  expect(requestWaiting(raw({ state: 'approved' }), NOW)).toBe(false)
  expect(requestWaiting(raw({ state: 'connected' }), NOW)).toBe(false)
  expect(requestWaiting(raw({ expires_at: iso(-1000) }), NOW)).toBe(false)
  // 시각을 읽을 수 없으면 사람이 볼 기회를 잃지 않는 쪽이다
  expect(requestWaiting(raw({ expires_at: 'soon' }), NOW)).toBe(true)
  expect(requestWaiting(raw({ expires_at: undefined }), NOW)).toBe(true)
  // 사람이 Apps 탭에서 `+ Add` 한 기록은 사람이 이미 한 일이다
  expect(requestWaiting(raw({ origin: { kind: 'apps_tab' } }), NOW)).toBe(false)
  expect(requestWaiting(null, NOW)).toBe(false)
  expect(requestWaiting('pending', NOW)).toBe(false)
  expect(requestExpired({ expires_at: iso(0) }, NOW)).toBe(true)
  expect(requestExpired({}, NOW)).toBe(false)
  expect(waitingRequestCount([raw(), raw({ id: 'b' }), raw({ id: 'c', state: 'denied' }), null, 7], NOW)).toBe(2)
  expect(waitingRequestCount(undefined, NOW)).toBe(0)
  expect(waitingRequestCount({ requests: [raw()] }, NOW)).toBe(0)
})

test('a request record is read safely: only access "read" is read-only, missing fields lean to the careful side', () => {
  expect(m.connectRow({})).toBeNull()
  expect(m.connectRow(null)).toBeNull()
  expect(m.connectRow({ id: 'x' })).toMatchObject({
    id: 'x', target: '', app: '', state: '', scopes: [], readOnly: false, reason: '', expiresAt: '', createdAt: '',
    origin: { kind: '', chatId: '', runId: '', node: '', connectionId: '' },
  })
  expect(row({ access: 'read', scopes: ['read'] })).toMatchObject({ readOnly: true, scopes: ['read'] })
  // 모르는 값 · 빠진 값은 읽기 전용으로 읽지 않는다 - 화면이 더 좁게 약속하는 일이 없다
  expect(row({ access: undefined }).readOnly).toBe(false)
  expect(row({ access: 'READ' }).readOnly).toBe(false)
  expect(row({ access: 'write' }).readOnly).toBe(false)
  expect(row({ scopes: ['a', 3, '', 'b'] }).scopes).toEqual(['a', 'b'])
  // 대상(앱이 켜질 에이전트)과 낸 쪽은 다른 칸이다
  expect(row({ agent_id: 'codex', requested_by: 'agent:claude' })).toMatchObject({ target: 'codex', requester: { kind: 'agent', id: 'claude' } })
  expect(row({ origin: { kind: 'connection', connection_id: 'dot-1' }, requested_by: 'connection:dot-1' }))
    .toMatchObject({ origin: { kind: 'connection', connectionId: 'dot-1' }, requester: { kind: 'connection', id: 'dot-1' } })
  expect(row({ origin: { kind: 'chat', chat_id: 'c-9' } }).origin).toMatchObject({ kind: 'chat', chatId: 'c-9' })
  // 목록은 배열이거나 { requests } 이고 그 밖은 비어 있다
  expect(m.connectRows({ requests: [raw(), { nope: 1 }] })).toHaveLength(1)
  expect(m.connectRows([raw()])).toHaveLength(1)
  expect(m.connectRows(null)).toEqual([])
  expect(m.connectRows('nope')).toEqual([])
})

test('the stage comes from the server state, and a pending request past its expiry is expired', () => {
  const stage = (o) => m.stageOf(row(o), NOW)
  expect(stage({ state: 'pending' })).toBe('pending')
  expect(stage({ state: 'pending', expires_at: iso(-1) })).toBe('expired')
  expect(stage({ state: 'approved' })).toBe('signing-in')
  expect(stage({ state: 'connected' })).toBe('connected')
  expect(stage({ state: 'failed' })).toBe('failed')
  expect(stage({ state: 'denied' })).toBe('denied')
  expect(stage({ state: 'expired' })).toBe('expired')
  expect(stage({ state: 'cancelled' })).toBe('cancelled')
  expect(stage({ state: 'something-new' })).toBe('unknown')
  expect(['pending', 'signing-in', 'failed'].every(m.isOpenStage)).toBe(true)
  expect(['connected', 'denied', 'expired', 'cancelled', 'unknown'].some(m.isOpenStage)).toBe(false)
  expect(row({ state: 'something-new' }).label).toBe('Something new')          // 모르는 단계의 카드는 서버의 상태 이름을 사람 말로 보인다
})

test('the Inbox shows requests with something left for the person to do, never the ones from the Apps tab', () => {
  const rows = [
    row({ id: 'p', state: 'pending' }), row({ id: 's', state: 'approved' }), row({ id: 'f', state: 'failed' }),
    row({ id: 'c', state: 'connected' }), row({ id: 'd', state: 'denied' }), row({ id: 'x', state: 'pending', expires_at: iso(-5) }),
    row({ id: 'tab', state: 'approved', origin: { kind: 'apps_tab' } }),
    row({ id: 'dot', state: 'pending', origin: { kind: 'connection', connection_id: 'dot' }, requested_by: 'connection:dot' }),
  ]
  expect(m.inboxRequests(rows, NOW).map((r) => r.id).sort()).toEqual(['dot', 'f', 'p', 's'])
})

test('the access line is fixed to Read-only for a read-only call, otherwise the asked scopes, the app default or Default access', () => {
  const app = { defaultScopes: [], readOnly: false }
  expect(m.scopeSummary(row({ access: 'read', scopes: ['read'] }), app)).toBe('Read-only')
  // 읽기 전용 호출이 쓰기 범위를 청해도(서버가 고정하겠지만) 화면은 약속을 넓히지 않는다
  expect(m.scopeSummary(row({ access: 'read', scopes: ['read', 'write'] }), app)).toBe('Read-only')
  expect(m.scopeSummary(row({ scopes: ['read', 'write'] }), app)).toBe('Read, Write')
  expect(m.scopeSummary(row({ scopes: ['https://www.googleapis.com/auth/drive.readonly'] }), app)).toBe('drive.readonly')
  expect(m.scopeSummary(row({ scopes: ['search:read.public'] }), app)).toBe('search:read.public')
  expect(m.scopeSummary(row(), { defaultScopes: [], readOnly: true })).toBe('Read-only')
  expect(m.scopeSummary(row(), { defaultScopes: ['read'], readOnly: true })).toBe('read')
  expect(m.scopeSummary(row(), app)).toBe('Default access')
  expect(m.scopeSummary(row(), null)).toBe('Default access')
})

test('expiry lines count down and say Expired once the time has passed', () => {
  expect(m.expiryLine(iso(23 * HOUR + 12 * 60_000), NOW)).toBe('Expires in 23 h 12 min')
  expect(m.expiryLine(iso(45 * 60_000), NOW)).toBe('Expires in 45 min')
  expect(m.expiryLine(iso(30_000), NOW)).toBe('Expires in under a minute')
  expect(m.expiryLine(iso(0), NOW)).toBe('Expired')
  expect(m.expiryLine(iso(-HOUR), NOW)).toBe('Expired')
  expect(m.expiryLine('', NOW)).toBeNull()
  expect(m.expiryLine('not a date', NOW)).toBeNull()
  expect(m.expiryLine(undefined, NOW)).toBeNull()
})

test('the agent reason is folded when long and cut by characters, not by code units', () => {
  expect(m.reasonView('  I need to read your pages.  ')).toEqual({ text: 'I need to read your pages.', more: false, long: false })
  expect(m.reasonView(undefined)).toEqual({ text: '', more: false, long: false })
  const long = 'x'.repeat(m.REASON_PREVIEW + 50)
  const folded = m.reasonView(long)
  expect(folded.more).toBe(true)
  expect(folded.long).toBe(true)
  expect(folded.text).toBe(`${'x'.repeat(m.REASON_PREVIEW)}…`)
  expect(m.reasonView(long, true)).toEqual({ text: long, more: false, long: true })
  // 글자 쌍(이모지)을 가르지 않는다
  const emoji = '😀'.repeat(m.REASON_PREVIEW + 5)
  const cut = m.reasonView(emoji).text
  expect([...cut].length).toBe(m.REASON_PREVIEW + 1)
  expect(cut.endsWith('…')).toBe(true)
  expect(cut).not.toMatch(/[\ud800-\udbff](?![\udc00-\udfff])/)
})

test('who asked: an agent, a personal connection, the person, or unknown', () => {
  const names = { agentName: (id) => `A:${id}`, connectionName: (id) => `C:${id}` }
  expect(m.requesterLine(row({ agent_id: 'claude', requested_by: 'agent:claude' }), names)).toEqual({ name: 'A:claude', self: true })
  expect(m.requesterLine(row({ agent_id: 'codex', requested_by: 'agent:claude' }), names)).toEqual({ name: 'A:claude', self: false })
  expect(m.requesterLine(row({ origin: { kind: 'connection', connection_id: 'dot-1' }, requested_by: 'connection:dot-1' }), names)).toEqual({ name: 'C:dot-1', self: false })
  expect(m.requesterLine(row({ origin: { kind: 'apps_tab' }, requested_by: 'session' }), names)).toEqual({ name: 'You', self: false })
  expect(m.requesterLine(row({ requested_by: 'weird:thing' }), names)).toEqual({ name: '', self: false })
  expect(m.originWords({ kind: 'chat' })).toBe('in a chat')
  expect(m.originWords({ kind: 'run' })).toBe('in a run')
  expect(m.originWords({ kind: 'connection' })).toBe('')
})

test('a sign-in address opens only over https, without user info', () => {
  expect(m.signInUrl('https://auth.example.test/authorize?state=abc&code_challenge=zzz')).toBe('https://auth.example.test/authorize?state=abc&code_challenge=zzz')
  expect(m.signInUrl('http://127.0.0.1:5000/authorize?state=abc')).toBe('')
  expect(m.signInUrl('http://localhost:5000/a')).toBe('')
  expect(m.signInUrl('http://[::1]:5000/a')).toBe('')
  for (const bad of ['javascript:alert(1)', 'data:text/html,<b>x</b>', 'file:///C:/x', 'http://evil.example.test/a', 'https://user:pw@auth.example.test/a',
    'https://@auth.example.test/a', '//auth.example.test/a', 'auth.example.test/a', '', null, undefined, 7, {}]) {
    expect(m.signInUrl(bad), String(bad)).toBe('')
  }
})

test('the approve answer says how to sign in: a provider window, a key or client dialog, nothing left to do, or nothing we can use', () => {
  const asked = { id: 'apr_1' }
  expect(m.signInStart({ request: asked, sign_in: { kind: 'oauth', url: 'https://auth.example.test/a?state=s' } }))
    .toEqual({ kind: 'oauth', url: 'https://auth.example.test/a?state=s', requestId: 'apr_1' })
  expect(m.signInStart({ request: asked, sign_in: { kind: 'key' } })).toEqual({ kind: 'key', requestId: 'apr_1' })
  expect(m.signInStart({ request: asked, sign_in: { kind: 'client' } })).toEqual({ kind: 'client', requestId: 'apr_1' })
  expect(m.signInStart({ request: asked, sign_in: { kind: 'values' } })).toEqual({ kind: 'values', requestId: 'apr_1' })
  // `null` 은 로그인할 것이 없어 이미 연결됐다는 뜻이다 - 실패가 아니다
  expect(m.signInStart({ request: asked, sign_in: null })).toEqual({ kind: 'connected', requestId: 'apr_1' })
  expect(m.signInStart({ sign_in: { kind: 'key' } })).toEqual({ kind: 'key', requestId: '' })
  // 열 수 없는 주소 · 모르는 종류 · 빠진 칸은 null - 호출한 쪽이 한 줄로 알린다
  expect(m.signInStart({ sign_in: { kind: 'oauth', url: 'javascript:alert(1)' } })).toBeNull()
  expect(m.signInStart({ sign_in: { kind: 'oauth' } })).toBeNull()
  expect(m.signInStart({ sign_in: { kind: 'password' } })).toBeNull()
  expect(m.signInStart({ sign_in: 'key' })).toBeNull()
  expect(m.signInStart({})).toBeNull()
  expect(m.signInStart({ request: asked })).toBeNull()
  expect(m.signInStart(null)).toBeNull()
  expect(m.signInStart('oauth')).toBeNull()
})

test('the key and the client credentials go in the body only, and a denial carries its note only when there is one', () => {
  // 키: `value`, 그리고 서버가 그 요청을 닫게 하는 `request_id`(없으면 싣지 않는다)
  expect(m.keyBody('sk-synthetic-123', 'apr_1')).toEqual({ value: 'sk-synthetic-123', request_id: 'apr_1' })
  expect(m.keyBody('sk-synthetic-123')).toEqual({ value: 'sk-synthetic-123' })
  expect(m.keyBody('sk-synthetic-123', '')).toEqual({ value: 'sk-synthetic-123' })
  expect(m.clientBody('client-id-1', 'client-secret-1')).toEqual({ client_id: 'client-id-1', client_secret: 'client-secret-1' })
  expect(m.clientBody('client-id-1', '')).toEqual({ client_id: 'client-id-1' })
  expect(m.denyBody('')).toEqual({})
  expect(m.denyBody('   ')).toEqual({})
  expect(m.denyBody(undefined)).toEqual({})
  expect(m.denyBody('  Not for this task  ')).toEqual({ note: 'Not for this task' })
  expect(m.denyBody('y'.repeat(m.DENY_CHARS + 40)).note).toHaveLength(m.DENY_CHARS)
})

test('a failed sign-in explains itself in plain words, and an unknown code gets the general line', () => {
  expect(m.failureLine('access_denied', 'Notion')).toBe('Access to Notion was refused on its sign-in page.')
  expect(m.failureLine('state_expired', 'Notion')).toBe('The sign-in to Notion took too long.')
  expect(m.failureLine('no_client', 'Slack')).toBe('Slack needs its sign-in client set up first.')
  expect(m.failureLine('something_new', 'Notion')).toBe('Something went wrong while signing in to Notion.')
  expect(m.failureLine('', 'Notion')).toBe('Something went wrong while signing in to Notion.')
  expect(m.failureLine(undefined, 'Notion')).toBe('Something went wrong while signing in to Notion.')
  // 객체의 기본 속성 이름이 사유 코드로 와도 표에 걸리지 않는다
  expect(m.failureLine('constructor', 'Notion')).toBe('Something went wrong while signing in to Notion.')
  expect(row({ state: 'failed', failure: 'access_denied' }).failure).toBe('access_denied')
  expect(row({ state: 'failed' }).failure).toBe('')
})
