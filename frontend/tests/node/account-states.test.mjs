// 계정 상태 표(plan-inactive · refused · limit-reached · closed · last_ok · unknown …)가
// usageBar · accountFix · connectModel(Providers Usage · Accounts · 목록 상태) · agentCard 에서 같은 낱말과 단추로 서는지 잰다.
import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

import { BILLING_URL, PROBLEM_LABEL, accountProblem, billingUrl, failureLabel, rowState } from '../../src/lib/usageBar.js'
import { fixActions } from '../../src/features/accounts/accountFix.js'
import { accountState, accountsWord, usageLines } from '../../src/features/agent-hub/connect/connectModel.js'
import { readinessDot, statusWord } from '../../src/lib/agentCard.js'

const NOW = Date.parse('2026-10-24T12:00:00Z')
const MIN = 60_000
const HOUR = 60 * MIN
const at = (ms) => new Date(NOW + ms).toISOString()
const win = (label, percent, resetsInMs) => ({ id: label.toLowerCase(), label, percent, resets_at: at(resetsInMs) })

const CLAUDE_ROW = {
  id: 'claude',
  harness: 'claude',
  name: 'Claude',
  tool: 'Claude Code',
  blurb: 'Claude Code CLI',
  supported: true,
  installed: true,
  wsl: [],
  accountsSupported: true,
}

const SIGNED_IN = { installed: true, logged_in: true, email: 'user@example.test', login_available: true, readiness: { state: 'ready', reason: 'Signed in' } }

describe('usageBar account states and precedence', () => {
  it('names plan-inactive, refused and limit-reached across PROBLEM_LABEL, failureLabel, rowState and accountProblem', () => {
    assert.equal(PROBLEM_LABEL['plan-inactive'], 'Plan inactive')
    assert.equal(PROBLEM_LABEL.refused, 'Access refused')
    assert.equal(PROBLEM_LABEL['limit-reached'], 'Limit reached')
    assert.equal(BILLING_URL.claude, 'https://claude.ai/settings/billing')
    assert.equal(billingUrl('claude'), 'https://claude.ai/settings/billing')
    assert.equal(billingUrl('kimi'), null)

    const plan = { status: 'error', failure_kind: 'plan-inactive', windows: [] }
    assert.equal(failureLabel(plan, NOW), 'Plan inactive')
    assert.equal(rowState(plan, { now: NOW }).label, 'Plan inactive')
    const planProb = accountProblem(plan, { now: NOW })
    assert.equal(planProb.kind, 'plan-inactive')
    assert.equal(planProb.label, 'Plan inactive')
    assert.equal(planProb.hint, 'The plan may have ended, or a payment is past due. Signing in again does not change this')
    assert.deepEqual(planProb.fixes, ['billing', 'retry'])

    const refused = { status: 'error', failure_kind: 'refused', windows: [] }
    assert.equal(failureLabel(refused, NOW), 'Access refused')
    assert.equal(rowState(refused, { now: NOW }).label, 'Access refused')
    const refProb = accountProblem(refused, { now: NOW })
    assert.equal(refProb.kind, 'refused')
    assert.equal(refProb.label, 'Access refused')
    assert.equal(refProb.hint, 'The provider turned this account away. Check its plan, or sign in again')
    assert.deepEqual(refProb.fixes, ['billing', 'login', 'change-folder', 'retry'])

    const limit = { status: 'no_data', windows: [], closed: { why: 'limit', until: at(2 * HOUR + 15 * MIN) } }
    assert.equal(failureLabel(limit, NOW), 'Limit reached')
    assert.deepEqual(rowState(limit, { now: NOW }), { kind: 'error', label: 'Limit reached', note: null, reason: 'Resets in 2h 15m' })
    const limProb = accountProblem(limit, { now: NOW })
    assert.equal(limProb.kind, 'limit-reached')
    assert.equal(limProb.label, 'Limit reached')
    assert.equal(limProb.reason, 'Resets in 2h 15m')
    assert.deepEqual(limProb.fixes, [])
  })

  it('applies exact precedence between lookup failures and engine closed states', () => {
    // ok 상태면 closed.why === refused 는 무시한다
    const okRefused = { status: 'ok', windows: [win('Session', 20, 2 * HOUR)], closed: { why: 'refused', until: null } }
    assert.equal(accountProblem(okRefused, { now: NOW }), null)

    // no_auth · plan-inactive · 401 은 closed 보다 이긴다
    assert.equal(accountProblem({ status: 'no_auth', failure_kind: 'missing-credentials', closed: { why: 'refused', until: null } }, { now: NOW }).kind, 'not-connected')
    assert.equal(accountProblem({ status: 'error', failure_kind: 'plan-inactive', closed: { why: 'refused', until: null } }, { now: NOW }).kind, 'plan-inactive')
    assert.equal(accountProblem({ status: 'auth_expired', failure_kind: 'stale-token', closed: { why: 'refused', until: null } }, { now: NOW }).kind, 'login-expired')

    // closed.why === refused(because: plan 포함)는 네트워크/서버/429/no_data/unknown 및 일반 refused 보다 이긴다
    for (const base of [
      { status: 'error', failure_kind: 'network' },
      { status: 'error', failure_kind: 'server' },
      { status: 'error', failure_kind: 'rate-limited', retry_at: at(10 * MIN) },
      { status: 'no_data' },
      { status: 'unknown' },
      { status: 'error', failure_kind: 'refused' },
    ]) {
      assert.equal(accountProblem({ ...base, closed: { why: 'refused', until: null, because: 'plan' } }, { now: NOW }).kind, 'plan-inactive')
      assert.equal(accountProblem({ ...base, closed: { why: 'refused', until: null } }, { now: NOW }).kind, 'refused')
    }

    // closed.why === limit 이고 읽은 창이 없으면 ok/no_data/네트워크 실패에서도 Limit reached 다
    for (const base of [
      { status: 'ok', windows: [] },
      { status: 'no_data', windows: [] },
      { status: 'error', failure_kind: 'network', windows: [] },
    ]) {
      const p = accountProblem({ ...base, closed: { why: 'limit', until: at(45 * MIN) } }, { now: NOW })
      assert.equal(p.kind, 'limit-reached')
      assert.equal(p.reason, 'Resets in 45m')
    }
  })
})

describe('fixActions with billing link', () => {
  it('offers Open billing + Retry (and never Login) for Claude plan-inactive, and omits billing for vendors without a URL', () => {
    const planProb = accountProblem({ status: 'error', failure_kind: 'plan-inactive', windows: [] }, { now: NOW })
    const claude = fixActions({ problem: planProb, vendor: 'claude', loggedIn: true, loginAvailable: true, relinkable: true })
    assert.deepEqual(claude, { billing: true, billingUrl: 'https://claude.ai/settings/billing', login: false, loginLabel: 'Sign in', changeFolder: false, retry: true })

    // loggedIn 을 아직 몰라도 plan-inactive 는 로그인 단추를 달지 않는다
    const claudeUnknown = fixActions({ problem: planProb, vendor: 'claude', loggedIn: null, loginAvailable: true, relinkable: true })
    assert.equal(claudeUnknown.login, false)
    assert.equal(claudeUnknown.billing, true)

    const kimi = fixActions({ problem: planProb, vendor: 'kimi', loggedIn: true, loginAvailable: true, relinkable: true })
    assert.equal(kimi.billing, false)
    assert.equal(kimi.billingUrl, null)
    assert.equal(kimi.login, false)
    assert.equal(kimi.retry, true)

    const refProb = accountProblem({ status: 'error', failure_kind: 'refused', windows: [] }, { now: NOW })
    const claudeRef = fixActions({ problem: refProb, vendor: 'claude', loggedIn: true, loginAvailable: true, relinkable: true })
    assert.deepEqual(claudeRef, { billing: true, billingUrl: 'https://claude.ai/settings/billing', login: true, loginLabel: 'Sign in again', changeFolder: true, retry: true })
  })
})

describe('Providers Usage never drops an enabled account across the full state table', () => {
  const cases = [
    ['ok', { vendor: 'claude', status: 'ok', windows: [win('Session', 35, 3 * HOUR)] }, { hasWindows: true, label: null }],
    ['last-ok', { vendor: 'claude', status: 'error', failure_kind: 'server', windows: [], last_ok: { windows: [win('Session', 40, 2 * HOUR)], as_of: at(-12 * MIN) } }, { hasWindows: true, fromLastOk: true, stale: true, note: 'Showing data from 12m ago' }],
    ['all-reset', { vendor: 'claude', status: 'ok', windows: [win('Session', 100, -5 * MIN)], cache_age_seconds: 360 }, { hasWindows: false, label: 'Unknown, last read 6m ago' }],
    ['no-auth', { vendor: 'claude', status: 'no_auth', failure_kind: 'missing-credentials', windows: [] }, { hasWindows: false, label: 'Not connected' }],
    ['auth-expired', { vendor: 'claude', status: 'auth_expired', failure_kind: 'stale-token', windows: [] }, { hasWindows: false, label: 'Login expired' }],
    ['plan-inactive', { vendor: 'claude', status: 'error', failure_kind: 'plan-inactive', windows: [] }, { hasWindows: false, label: 'Plan inactive' }],
    ['refused', { vendor: 'claude', status: 'error', failure_kind: 'refused', windows: [] }, { hasWindows: false, label: 'Access refused' }],
    ['network', { vendor: 'claude', status: 'error', failure_kind: 'network', windows: [] }, { hasWindows: false, label: 'Usage unavailable', reason: 'Network error' }],
    ['server', { vendor: 'claude', status: 'error', failure_kind: 'server', windows: [] }, { hasWindows: false, label: 'Usage unavailable', reason: 'Server error' }],
    ['rate-limited', { vendor: 'claude', status: 'error', failure_kind: 'rate-limited', retry_at: at(12 * MIN + 30_000), windows: [] }, { hasWindows: false, label: 'Usage unavailable', reason: 'Next check in 12m' }],
    ['no-data', { vendor: 'claude', status: 'no_data', windows: [] }, { hasWindows: false, label: 'No usage data yet' }],
    ['unknown-grok', { vendor: 'grok', status: 'unknown', windows: [], note: 'No documented account quota' }, { hasWindows: false, label: 'Quota unknown', tip: 'No documented account quota' }],
    ['closed-refused', { vendor: 'claude', status: 'no_data', windows: [], closed: { why: 'refused', until: null } }, { hasWindows: false, label: 'Access refused' }],
    ['closed-refused-plan', { vendor: 'claude', status: 'no_data', windows: [], closed: { why: 'refused', until: null, because: 'plan' } }, { hasWindows: false, label: 'Plan inactive' }],
    ['closed-limit', { vendor: 'claude', status: 'no_data', windows: [], closed: { why: 'limit', until: at(3 * HOUR) } }, { hasWindows: false, label: 'Limit reached', reason: 'Resets in 3h' }],
  ]

  it('returns N rows for N enabled accounts and excludes disabled accounts and API-key registrations without an account row', () => {
    const accounts = [
      ...cases.map(([id]) => ({ id, title: `Account ${id}`, enabled: true })),
      { id: 'disabled-acct', title: 'Disabled', enabled: false },
      { id: 'api-key-agent', title: 'API key only', enabled: true },
    ]
    const snapshot = {
      agents: [
        ...cases.map(([id]) => ({ id, account_id: `acct:${id}` })),
        { id: 'disabled-acct', account_id: 'acct:disabled-acct' },
        { id: 'api-key-agent', account_id: null },
      ],
      accounts: [
        ...cases.map(([id, doc]) => ({ id: `acct:${id}`, ...doc })),
        { id: 'acct:disabled-acct', vendor: 'claude', status: 'error', failure_kind: 'plan-inactive', windows: [] },
      ],
    }

    const lines = usageLines(accounts, snapshot, NOW)
    assert.equal(lines.length, cases.length)
    assert.deepEqual(lines.map((l) => l.id), cases.map(([id]) => id))

    for (let i = 0; i < cases.length; i++) {
      const [id, , want] = cases[i]
      const got = lines[i]
      assert.equal(got.windows.length > 0, want.hasWindows, id)
      if ('label' in want) assert.equal(got.label, want.label, id)
      if ('fromLastOk' in want) assert.equal(got.fromLastOk, want.fromLastOk, id)
      if ('stale' in want) assert.equal(got.stale, want.stale, id)
      if ('note' in want) assert.equal(got.note, want.note, id)
      if ('reason' in want) assert.equal(got.reason, want.reason, id)
      if ('tip' in want) assert.equal(got.tip, want.tip, id)
    }
  })
})

describe('Providers Usage reads the shapes the server sends', () => {
  const weekly = (percent) => ({ status: 'ok', windows: [win('Weekly', percent, 30 * HOUR)] })
  const snapshot = {
    agents: [
      { id: 'claude', provider_id: 'claude', account_id: 'claude' },
      { id: 'claude-lost', provider_id: 'claude', account_id: null },
      { id: 'claude-wsl', provider_id: null, account_id: null },
      { id: 'agy', provider_id: 'antigravity', account_id: null },
      { id: 'grok', provider_id: 'grok', account_id: null },
      { id: 'codex', provider_id: 'codex', account_id: 'codex' },
      { id: 'kimi', provider_id: 'kimi', account_id: 'kimi' },
      { id: 'openrouter', provider_id: null, account_id: null },
    ],
    accounts: [
      { id: 'claude', vendor: 'claude', ...weekly(61) },
      { id: 'antigravity', vendor: 'antigravity', ...weekly(44) },
      { id: 'grok', vendor: 'grok', status: 'unknown', windows: [] },
      { id: 'codex', vendor: 'codex', status: 'no_data', windows: [] },
      { id: 'kimi', vendor: 'kimi', status: 'no_auth', failure_kind: 'missing-credentials', windows: [] },
    ],
  }
  const lines = (...accounts) => usageLines(accounts.map((a) => ({ title: a.id, enabled: true, ...a })), snapshot, NOW)

  it('finds the one sign-in of a provider that has no account number', () => {
    assert.deepEqual(lines({ id: 'agy', state: 'connected' }).map((l) => [l.accountId, l.windows[0].percent]), [['antigravity', 44]])
    assert.equal(lines({ id: 'grok', state: 'connected' })[0].label, 'Quota unknown')
    assert.deepEqual(lines({ id: 'openrouter' }), [])
  })

  it('names every listed account and never lends it the numbers of another one', () => {
    const got = lines({ id: 'claude', listed: true, state: 'connected' }, { id: 'claude-lost', listed: true, state: 'connected' },
      { id: 'claude-wsl', listed: true, state: 'connected' }, { id: 'just-added', listed: true, state: 'checking' })
    assert.deepEqual(got.map((l) => [l.id, l.windows[0]?.percent ?? null, l.label]),
      [['claude', 61, null], ['claude-lost', null, 'Quota unknown'], ['claude-wsl', null, 'Quota unknown'], ['just-added', null, 'No usage data yet']])
  })

  it('stays away from a provider that is signed out, unless it has something to show', () => {
    assert.deepEqual(lines({ id: 'codex', listed: true, state: 'signed-out' }), [])
    assert.deepEqual(lines({ id: 'kimi', listed: true, state: 'checking' }), [])
    assert.equal(lines({ id: 'claude', listed: true, state: 'signed-out' }).length, 1)
    assert.equal(lines({ id: 'claude', listed: true, state: 'connected' }, { id: 'kimi', listed: true, state: 'signed-out' }).length, 2)
  })

  it('treats an account that only rested as unread, not as signed out', () => {
    const rested = { id: 'claude', vendor: 'claude', status: 'no_data', failure_kind: 'idle-token', windows: [] }
    assert.equal(accountProblem(rested, { now: NOW }), null)
    assert.deepEqual(statusWord(SIGNED_IN, rested, { now: NOW }), { word: 'Ready', tone: 'ok' })
    const [line] = usageLines([{ id: 'claude', title: 'Claude Code', enabled: true, listed: true, state: 'connected' }],
      { agents: snapshot.agents, accounts: [rested] }, NOW)
    assert.deepEqual([line.label, line.tip, line.problem], ['No usage data yet', 'Updates the next time this account runs', null])
    // 막 기한이 지났으면 앞 값이 나이와 함께 남는다
    const [kept] = usageLines([{ id: 'claude', title: 'Claude Code', enabled: true, listed: true, state: 'connected' }],
      { agents: snapshot.agents, accounts: [{ ...rested, last_ok: { windows: [win('Weekly', 61, 30 * HOUR)], as_of: at(-12 * MIN) } }] }, NOW)
    assert.deepEqual([kept.windows[0].percent, kept.fromLastOk, kept.note, kept.problem], [61, true, 'Showing data from 12m ago', null])
  })
})

describe('Providers Accounts row and sidebar list words', () => {
  it('shows warn prefix and Open billing for plan-inactive, never a login button, and keeps unblocked rows unchanged', () => {
    const acct = { id: 'claude', enabled: true, main: true, distro: null }
    const okAccount = { id: 'claude', vendor: 'claude', status: 'ok', windows: [win('Session', 10, HOUR)] }
    const clean = accountState(CLAUDE_ROW, acct, SIGNED_IN, { loaded: true, catalogPhase: 'ready' }, okAccount)
    assert.equal(clean.block, null)
    assert.equal(clean.meta, 'Signed in as user@example.test')
    assert.equal(clean.action, null)
    assert.deepEqual(clean.said, { word: 'Signed in', tone: 'ok', calm: true })

    const planAcct = { id: 'claude', vendor: 'claude', status: 'error', failure_kind: 'plan-inactive', windows: [] }
    const blocked = accountState(CLAUDE_ROW, acct, SIGNED_IN, { loaded: true, catalogPhase: 'ready' }, planAcct)
    assert.equal(blocked.block.label, 'Plan inactive')
    assert.equal(blocked.meta, 'Signed in as user@example.test')
    assert.deepEqual(blocked.said, { word: 'Plan inactive', tone: 'warn', calm: false })
    assert.deepEqual(blocked.action, { kind: 'billing', label: 'Open billing', url: 'https://claude.ai/settings/billing', vendor: 'claude' })

    const expiredAcct = { id: 'claude', vendor: 'claude', status: 'auth_expired', failure_kind: 'stale-token', windows: [] }
    const expired = accountState(CLAUDE_ROW, acct, SIGNED_IN, { loaded: true, catalogPhase: 'ready' }, expiredAcct)
    assert.equal(expired.block.label, 'Login expired')
    assert.deepEqual(expired.action, { kind: 'signin', label: 'Sign in again' })

    // 왼쪽 목록의 짧은 상태: 하나뿐이면 Plan inactive, 둘 중 하나면 Account plan inactive
    assert.deepEqual(accountsWord([blocked]), { word: 'Plan inactive', tone: 'warn', calm: false })
    assert.deepEqual(accountsWord([blocked, clean]), { word: 'Account plan inactive', tone: 'warn', calm: false })
    assert.deepEqual(accountsWord([expired, clean]), { word: 'Account login expired', tone: 'warn', calm: false })
  })
})

describe('Agent Hub cards and detail statusWord / readinessDot', () => {
  it('never shows Ready when the underlying usage account is blocked', () => {
    assert.deepEqual(statusWord(SIGNED_IN, null), { word: 'Ready', tone: 'ok' })
    assert.deepEqual(statusWord(SIGNED_IN, { status: 'no_data', windows: [] }), { word: 'Ready', tone: 'ok' })
    assert.deepEqual(statusWord(SIGNED_IN, { status: 'error', failure_kind: 'network', windows: [] }), { word: 'Ready', tone: 'ok' })

    for (const [acct, label] of [
      [{ status: 'error', failure_kind: 'plan-inactive', windows: [] }, 'Plan inactive'],
      [{ status: 'error', failure_kind: 'refused', windows: [] }, 'Access refused'],
      [{ status: 'auth_expired', failure_kind: 'stale-token', windows: [] }, 'Login expired'],
      [{ status: 'no_data', windows: [], closed: { why: 'limit', until: at(HOUR) } }, 'Limit reached'],
    ]) {
      const w = statusWord(SIGNED_IN, acct, { now: NOW })
      assert.deepEqual(w, { word: label, tone: 'warn' })
      const dot = readinessDot(SIGNED_IN, acct, { now: NOW })
      assert.notEqual(dot.state, 'ready')
      assert.equal(dot.label, label)
    }
  })
})
