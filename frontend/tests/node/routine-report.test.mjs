// Routine 의 소식(D868)의 순수 판정 - 다른 보고와 섞이지 않고, 까닭을 사람 말 한 줄로 말하고, 보고를 들고 Chat 으로 간다
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { MAX_PROMPT_DRAFT_LENGTH, openRequestAction } from '../../src/features/engine-chat/engineChat.js'
import { answerIn, askAbout, askedIn, routineSource, startProposal, troubleWords } from '../../src/lib/routineReport.js'
import { restingOf } from '../../src/lib/routineRows.js'
import { agentRoutineRows, hermesEventText } from '../../src/lib/routinesCopy.js'

const source = (more = {}) => ({ kind: 'routine', routine_id: 'tidy-up', routine: 'Tidy up', agent_id: 'claude', sender: 'Claude Code', ...more })

test('only a report of a routine reads as one', () => {
  assert.equal(routineSource({ source: source() }).routine, 'Tidy up')
  for (const other of [null, {}, { source: null }, { source: { kind: 'engine', thread_id: 't' } }, { source: { kind: 'project' } }]) assert.equal(routineSource(other), null)
})

test('a round without a result says why in one line', () => {
  assert.equal(troubleWords(null), '')
  assert.equal(troubleWords(source({ run_id: 'run-1' })), '')                         // 결과가 있는 소식이다
  assert.equal(troubleWords(source({ result: 'failed', reason: 'model_not_allowed', detail: 'Claude Code does not offer this model.' })), 'Claude Code does not offer this model')
  assert.equal(troubleWords(source({ result: 'failed', detail: 'Connection lost. Try again.' })), 'Connection lost. Try again.')
  const lines = [['skipped', 'project_missing'], ['skipped', 'agent_disabled'], ['failed', 'runtime_exceeded'], ['failed'], ['parse_error'], ['verification_failed'],
    ['aborted_budget'], ['hard_stop_blocked'], ['launch_failed'], ['skipped', 'a_reason_from_later']].map(([result, reason]) => troubleWords(source({ result, reason })))
  for (const line of lines) assert.match(line, /^[A-Z][^.]{8,80}$/)                   // 낱말 이름(`parse_error`)이 새지 않는다
  assert.ok(lines.every((line) => !line.includes('_')))
})

test('every reason a person must fix has words of its own', () => {
  const news = readFileSync(new URL('../../../backend/automations/news.py', import.meta.url), 'utf8')
  const reasons = [.../NEEDS_PERSON = frozenset\(\{([^}]+)\}\)/.exec(news)[1].matchAll(/'([a-z_]+)'/g)].map(([, reason]) => reason)
  assert.ok(reasons.length > 10)
  for (const reason of reasons) assert.notEqual(troubleWords(source({ result: 'skipped', reason })), "It couldn't start", reason)
})

test('the run of a routine reads as its task and its report', () => {
  const said = JSON.stringify({ report: { title: 'All 3 tests pass', body: 'Nothing to fix.', links: [] }, state: { failed: 0 } }, null, 2)
  const run = { query: 'Run the tests.\n\n지난 상태(자료): {}', origin: { automation_id: 'tidy-up', task: 'Run the tests.' }, final_output: said }
  assert.equal(askedIn(run), 'Run the tests.')
  assert.equal(answerIn(run), '**All 3 tests pass**\n\nNothing to fix.')
  assert.equal(answerIn({ ...run, final_output: `\`\`\`json\n${said}\n\`\`\`` }), '**All 3 tests pass**\n\nNothing to fix.')
  for (const text of ['Plain words.', '{"verdict": "pass"}', '{"report": "short"}', '']) assert.equal(answerIn({ ...run, final_output: text }), text)
  // 다른 실행과 이 칸이 없던 때의 기록은 적힌 그대로다
  assert.equal(answerIn({ final_output: said }), said)
  assert.equal(askedIn({ query: 'Ship it.' }), 'Ship it.')
  assert.equal(askedIn({ query: 'Old round.', origin: { automation_id: 'tidy-up' } }), 'Old round.')
  assert.equal(askedIn(null) + answerIn(undefined), '')
})

test('a report goes to Chat as a quote with room for the question', () => {
  const report = { title: 'Shipping time is unclear', body: 'The button says "Buy".\n\nThe days are only on the next page.\n', source: source() }
  assert.equal(askAbout(report), ['Report from Tidy up:', '', '> **Shipping time is unclear**', '>', '> The button says "Buy".', '>', '> The days are only on the next page.', '',
    'About this report:'].join('\n'))
})

test('a long report is cut to what the composer takes', () => {
  for (const body of ['x'.repeat(20_000), '\u001b[1mone line\u001b[0m\r\n'.repeat(2_000)]) {
    const prompt = askAbout({ title: 'T'.repeat(200), body, source: source({ routine: 'R'.repeat(120) }) })
    assert.ok(prompt.length <= MAX_PROMPT_DRAFT_LENGTH && prompt.endsWith('…\n\nAbout this report:'), String(prompt.length))
    assert.equal(openRequestAction({ kind: 'prompt-draft', prompt, at: Date.now() }).prompt, prompt)
  }
})

test('a proposal goes to Chat with its whole specification', () => {
  const item = { title: 'Show the shipping cost', summary: 'Buyers see it too late.', spec: 'Add one line.\r\n\n**Done when** the tests pass.' }
  assert.equal(startProposal(item, 'Weekly shop ideas'), ['Do this proposal from Weekly shop ideas:', '**Show the shipping cost**', 'Buyers see it too late.',
    'Add one line.', '**Done when** the tests pass.'].join('\n\n'))
  // 사람이 승인한 명세가 이기고, 명세가 요약뿐이면 한 번만 적는다
  assert.match(startProposal({ ...item, approved_spec: 'Add two lines.' }, 'R'), /two lines\.$/)
  assert.equal(startProposal({ title: 'T', summary: 'Same.', spec: 'Same.' }, 'R').match(/Same\./g).length, 1)
  // 장부가 받는 가장 긴 제안도 잘리지 않는다
  const longest = startProposal({ title: 'T'.repeat(160), summary: 's'.repeat(4_000), spec: `${'x'.repeat(7_999)}!` }, 'R'.repeat(120))
  assert.ok(longest.endsWith('x!'))
  assert.equal(openRequestAction({ kind: 'prompt-draft', prompt: longest, at: Date.now() }).prompt, longest)
})

test('the composer takes what Nabla fills in', () => {
  const engine = readFileSync(new URL('../../../runtime/apps/web/src/nabla/openBuildDraft.ts', import.meta.url), 'utf8')
  assert.equal(Number(/MAX_PROMPT_DRAFT_LENGTH = ([\d_]+)/.exec(engine)[1].replaceAll('_', '')), MAX_PROMPT_DRAFT_LENGTH)
})

test('restingOf reads only enabled routines with a future rest time', () => {
  const now = Date.parse('2027-01-01T02:00:00Z')
  const until = '2027-01-01T05:00:00Z'
  assert.deepEqual(restingOf({ enabled: true, rest: { until, reason: '  Quota resets at 14:00  ' } }, { now }), {
    until,
    reason: 'Quota resets at 14:00',
  })
  assert.equal(restingOf({ enabled: false, rest: { until, reason: 'Off' } }, { now }), null)
  assert.equal(restingOf({ enabled: true, rest: { until: '2027-01-01T02:00:00Z', reason: 'Now' } }, { now }), null)
  assert.equal(restingOf({ enabled: true, rest: { until: '2027-01-01T01:59:59Z', reason: 'Past' } }, { now }), null)
  for (const other of [null, {}, { enabled: true }, { enabled: true, rest: { until: 'not-a-date', reason: 'Bad' } }]) {
    assert.equal(restingOf(other, { now }), null)
  }

  const [row] = agentRoutineRows([{
    id: 'tidy-up', name: 'Tidy up', kind: 'routine', runner: 'agent', enabled: true,
    owner: { agent_id: 'claude' }, trigger: { kind: 'schedule', every_minutes: 30, timezone: 'UTC' },
    status: { next_run: until, rest: { until, reason: 'Waiting for reply', by: 'claude', at: '2027-01-01T01:30:00Z' } },
  }])
  assert.deepEqual(row.rest, { until, reason: 'Waiting for reply' })
  assert.equal(hermesEventText({ event: 'automation.resting', reason: 'Waiting for reply' }), 'Resting · Waiting for reply')
  assert.equal(hermesEventText({ event: 'automation.rest_ended', reason: 'turn' }), 'Rest ended · new chat turn')
  assert.equal(hermesEventText({ event: 'automation.rest_ended', reason: 'todo' }), 'Rest ended · to-do changed')
})
