import assert from 'node:assert/strict'
import test from 'node:test'
import { relTime } from '../../src/lib/format.js'
import { NO_CONTACT, contactInfo, latestContact, personalCard, serviceOfName } from '../../src/lib/personalAgent.js'
import {
  LAMP,
  connectPhase,
  contactWord,
  hostedContactOf,
  lampOf,
  lastContactOf,
  matchingCallerContact,
  pcHomeCallerEntries,
  personalEntries,
} from '../../src/features/agent-hub/personalServices.js'
import { BOTS, botCanCall, botRows } from '../../src/features/agent-hub/connect/connectModel.js'
import { MCP_QUICK_APPS, VERIFY_CONNECT_MESSAGE, mcpHandoffAction } from '../../src/components/mcp/mcpApps.js'

const NOW = Date.parse('2026-10-20T10:00:00Z')
const T_5M = '2026-10-20T09:55:00Z'
const T_2H = '2026-10-20T08:00:00Z'
const T_1D = '2026-10-19T10:00:00Z'

test('only whole assistant titles and service labels identify an app', () => {
  for (const [name, service] of [
    ['Meta Muse 1', 'muse'], ['Claude Duet 23', 'claude-duet'], ['Grok Bot', 'grok-bot'],
    ['ChatGPT dot 1', 'dot'], ['ChatGPT 1', 'chatgpt'], ['Claude 1', 'claude'], ['Gemini 1', 'gemini'],
    ['  gemini SPARK  ', 'spark'], ['Cursor', 'cursor'], ['Dots', 'dot'], ['Duet', 'claude-duet'], ['Muse', 'muse'],
  ]) assert.equal(serviceOfName(name), service, name)
  for (const name of ['Nablanous PM', 'Other service', 'Muse fan', 'My Muse', 'Muse1', 'Claude 1 2', '', null, undefined]) {
    assert.equal(serviceOfName(name), null, name)
  }
})

test('relTime and contactInfo format relative last contact using injected clock', () => {
  assert.equal(relTime(T_5M, NOW), '5m ago')
  assert.equal(relTime(T_2H, NOW), '2h ago')
  assert.equal(relTime(T_1D, NOW), '1d ago')
  assert.equal(contactInfo(T_5M, NOW).text, 'Last contact 5m ago')
  assert.equal(contactInfo(T_5M, NOW).contacted, true)
  assert.equal(contactInfo(null, NOW).text, NO_CONTACT)
  assert.equal(contactInfo('not-a-date', NOW).contacted, false)
  assert.equal(contactWord(T_2H, NOW), 'Last contact 2h ago')
  assert.equal(contactWord(null, NOW), 'No contact yet')
})

test('latestContact chooses the newest valid ISO timestamp', () => {
  assert.equal(latestContact(null, 'bad', T_2H, T_5M, T_1D), T_5M)
  assert.equal(latestContact(null, undefined, ''), null)
})

test('personalCard derives lastContactAt from last_contact_at, contact option, and last_report_at', () => {
  const base = { id: 'grok-ops', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', last_report_at: null }
  const none = personalCard(base, { now: NOW })
  assert.equal(none.lastContactAt, null)
  assert.equal(none.contact.text, 'No contact yet')

  const fromTool = personalCard({ ...base, last_contact_at: T_5M }, { now: NOW })
  assert.equal(fromTool.lastContactAt, T_5M)
  assert.equal(fromTool.contact.text, 'Last contact 5m ago')
  assert.equal(fromTool.last.text, 'No reports yet')

  const fromConnMap = personalCard({ ...base, last_report_at: T_2H }, { contact: T_5M, now: NOW })
  assert.equal(fromConnMap.lastContactAt, T_5M)
  assert.equal(fromConnMap.contact.text, 'Last contact 5m ago')
})

test('lampOf never reports Connected before actual contact', () => {
  assert.deepEqual(lampOf('connected', true, null, false), LAMP.waiting)
  assert.deepEqual(lampOf('connected', false, null, false), LAMP.waiting)
  assert.deepEqual(lampOf('connected', true, null, true), LAMP.on)
  assert.deepEqual(lampOf('connected', true, { reconnect: true }, true), { on: false, tone: 'warn', label: 'Reconnect required' })
  assert.deepEqual(lampOf('not_connected', true, null, true), LAMP.off)
})

test('connectPhase waits for first call and switches to connected only after contact', () => {
  assert.equal(connectPhase({ state: 'not_connected', lastContactAt: null, started: false }), 'idle')
  assert.equal(connectPhase({ state: 'not_connected', lastContactAt: null, started: true }), 'waiting')
  assert.equal(connectPhase({ state: 'connected', lastContactAt: null, started: false }), 'waiting')
  assert.equal(connectPhase({ state: 'connected', lastContactAt: T_5M, started: false }), 'connected')
  assert.equal(connectPhase({ state: 'not_connected', lastContactAt: T_5M, hosted: true, started: true }), 'connected')
  assert.equal(connectPhase({ state: 'revoked', lastContactAt: T_5M, revoked: true }), 'revoked')
  assert.equal(connectPhase({ state: 'connected', lastContactAt: T_5M, reconnect: true }), 'reconnect')
  assert.equal(connectPhase({ state: 'connected', lastContactAt: T_5M, reconnect: true, started: true }), 'waiting')
})

test('an old call does not make a connection that cannot call now Connected', () => {
  for (const state of ['not_connected', 'not_registered', 'reporting_off', 'no_tenant', 'no_sign_in', 'no_key', 'unavailable', 'unknown']) {
    assert.equal(connectPhase({ state, lastContactAt: T_1D }), 'idle', state)
    assert.equal(connectPhase({ state, lastContactAt: T_1D, started: true }), 'waiting', state)
    assert.equal(connectPhase({ state, lastContactAt: T_5M, hosted: true }), 'connected', state)
  }
  // 호스팅 주소로 부른 봇만 이 PC 의 연결과 상관없이 센다
  const service = { id: 'grok-bot', connection: 'grok-bot' }
  const live = { contacts: { 'grok-bot': T_5M }, pcHomeCallers: [] }
  assert.equal(hostedContactOf({ service, live, matchService: true }), null)
  assert.equal(hostedContactOf({ service, live: { ...live, pcHomeCallers: [{ id: 'seat-g', service: 'grok-bot', last_seen_at: T_2H }] }, matchService: true }), T_2H)
})

test('a bot row counts the contact of its connection only while that connection can call', () => {
  const conn = { id: 'grok-bot', kind: 'personal', service: 'grok-bot', tenant: 'grok-bot' }
  const grok = (over, keys = {}, ready = ['grok-bot']) => botRows([{ ...conn, ...over }], keys, { configured: true, oauth_connections: ready }).find((row) => row.id === 'grok-bot')
  assert.equal(botCanCall(grok({})), true)
  assert.equal(botCanCall(grok({}, { 'grok-bot': { issued_at: T_1D } }, [])), true)
  assert.equal(botCanCall(grok({}, {}, [])), false)
  assert.equal(botCanCall(grok({ revoked_at: T_2H }, { 'grok-bot': { issued_at: T_1D } })), false)
  assert.equal(botCanCall(botRows([], {}, null).find((row) => row.id === 'grok-bot')), false)
  assert.equal(botCanCall(botRows([{ id: 'mine', kind: 'personal' }], {}, null).find((row) => row.id === 'conn:mine')), true)
})

test('matchingCallerContact and lastContactOf merge local contacts, overview, and PC Home callers', () => {
  const callers = [
    { id: 'seat-d', service: 'claude', last_seen_at: T_2H, bots: [] },
    { id: 'seat-g', service: 'grok-bot', last_seen_at: T_1D, bots: [{ id: 'pm', name: 'PM', last_seen_at: T_5M }] },
    { id: 'seat-c', service: 'chatgpt', last_seen_at: T_2H, bots: [] },
  ]
  assert.equal(matchingCallerContact('claude-duet', callers), T_2H)
  assert.equal(matchingCallerContact('grok-bot', callers), T_5M)
  assert.equal(matchingCallerContact('dot', callers), T_2H)
  assert.equal(matchingCallerContact('muse', callers), null)

  const live = { contacts: { 'grok-bot': T_2H }, pcHomeCallers: callers }
  assert.equal(lastContactOf({ service: { id: 'grok-bot', connection: 'grok-bot' }, live }), T_2H)
  assert.equal(lastContactOf({ service: { id: 'grok-bot', connection: 'grok-bot' }, live, matchService: true }), T_5M)
  assert.equal(lastContactOf({ pcCaller: callers[1], bot: callers[1].bots[0] }), T_5M)
  assert.equal(lastContactOf({ pcCaller: callers[1] }), T_1D)
})

test('personalEntries and pcHomeCallerEntries require contact for lamp.on', () => {
  const conn = { id: 'grok-bot', kind: 'personal', service: 'grok-bot', tenant: 'grok-bot', can: { report: true }, revoked_at: null }
  const row = { id: 'grok-ops', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', registered: true, last_report_at: null, last_contact_at: null }
  const liveNoContact = { connections: { 'grok-bot': conn }, keys: {}, contacts: {}, remote: { configured: true, oauth_connections: ['grok-bot'] } }
  const [noContact] = personalEntries([row], liveNoContact)
  assert.equal(noContact.card.state, 'connected')
  assert.equal(noContact.card.lamp.on, false)
  assert.equal(noContact.card.lamp.label, 'No contact yet')
  assert.equal(noContact.card.lastContactAt, null)

  const [withContact] = personalEntries([row], { ...liveNoContact, contacts: { 'grok-bot': T_5M } })
  assert.equal(withContact.card.lamp.on, true)
  assert.equal(withContact.card.lamp.label, 'Connected')
  assert.equal(withContact.card.lastContactAt, T_5M)

  const [callerSilent, callerSeen] = pcHomeCallerEntries([
    { id: 'c1', name: 'Dots 1', service: 'chatgpt', last_seen_at: null },
    { id: 'c2', name: 'Duet 1', service: 'claude-duet', last_seen_at: T_5M },
  ])
  assert.equal(callerSilent.card.lamp.on, false)
  assert.equal(callerSilent.card.lamp.label, 'No contact yet')
  assert.equal(callerSeen.card.lamp.on, true)
  assert.equal(callerSeen.card.lamp.label, 'Connected')
  assert.equal(callerSeen.card.lastContactAt, T_5M)
})

test('ChatGPT and Dots show plugin installation, sign-in and the plans OpenAI lists', () => {
  const chatgpt = MCP_QUICK_APPS.find((app) => app.id === 'chatgpt')
  const dots = BOTS.find((bot) => bot.id === 'dot')
  assert.match(chatgpt.steps.join(' '), /Create as a plugin.*Install.*Sign in with Google/)
  assert.match(dots.steps.join(' '), /Create it as a plugin.*install.*sign in with Google/)
  for (const note of [chatgpt.steps.join(' '), dots.warn]) {
    assert.match(note, /OpenAI lists.*Business.*Enterprise.*Edu.*web/)
  }
})

test('Gemini quick connect and the bot card require History on', () => {
  const gemini = MCP_QUICK_APPS.find((app) => app.id === 'gemini')
  assert.match(gemini.steps[1], /History on/)
  assert.match(BOTS.find((bot) => bot.id === 'gemini').warn, /History on/)
})

test('connect guidance asks every assistant for a one-time verification call and not continuous watching', () => {
  assert.match(VERIFY_CONNECT_MESSAGE, /workspace_overview/)
  for (const id of ['grok-bot', 'muse']) {
    const app = MCP_QUICK_APPS.find((entry) => entry.id === id)
    const action = mcpHandoffAction(app, 'https://mcp.nablanous.com/mcp')
    assert.match(action.copy.text, /workspace_overview/)
    assert.doesNotMatch(action.copy.text, /schedule|every hour|keep watching/i)
  }
  for (const id of ['claude', 'claude-duet', 'chatgpt', 'gemini', 'other']) {
    const app = MCP_QUICK_APPS.find((entry) => entry.id === id)
    assert.match(app.steps.at(-1), /^Ask .+ to call Nabla once to confirm\.$/, id)
  }
})
