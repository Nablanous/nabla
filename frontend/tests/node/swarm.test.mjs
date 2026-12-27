// 스웜의 화면 말과 셈(D765) — 장부 문서를 지도 · 패널이 쓰는 꼴로 고르는 순수 함수들.
import assert from 'node:assert/strict'
import test from 'node:test'

import {
  attemptMark, billingAsks, canCancel, canRetry, cardNodeOf, changesOf, countText, defaultWorkers, deskOf, goalOf, hasSwarm, heldSeat, keepWorkers, laneNote, leftOut, lostCount, mainSession, mergeOf, nextAtOnce, partsOf, phaseOf, pickExists, pickNow, pieceState, pointState, progressOf, queueOf,
  doubtsOf, doubtsTitle, layOver, quotaOf, reviewChanges, runningNow, said, sessionById, sessionsBySeat, sessionsOf, sessionsOfItem, sessionsOfSeat, sessionState, sessionTime, suggestRequest, swarmNodeIds, swarmRequest,
  splitSession, swarmShare, taskBody, swarmTick, treeOf, toldAbove,
} from '../../src/lib/swarm.js'
import { ranBy, ranLabel } from '../../src/lib/swarmLabels.js'

const item = (id, order, state, attempts = []) => ({ id, order, title: id, state, attempts, needs: [], done_by: null })
const run = (n, kind, worker, started_at, more = {}) => ({ n, kind, worker, instance: `${worker}#x${n}`, lane: worker, started_at, state: 'running', ...more })

test('a run has a swarm when its team, its record or its events say so', () => {
  const team = { graph: { nodes: [{ id: 'coordinator', swarm: { workers: ['a'] } }, { id: 'a', is_template: true }] } }
  assert.deepEqual(swarmNodeIds(team), ['coordinator'])
  assert.equal(hasSwarm(team), true)
  assert.equal(hasSwarm(null, { swarms: [{ node: 'coordinator' }] }), true)
  assert.equal(hasSwarm(null, null, [{ event: 'node_start' }, { event: 'swarm', node: 'x' }]), true)
  assert.equal(hasSwarm({ graph: { nodes: [{ id: 'a' }, { id: 'b', swarm: null }] } }, {}, [{ event: 'node_start' }]), false)
})

test('a finished swarm says where its changes are, and hands them to a chat as a diff', () => {
  const code = { branch: 'nabla/r1/coordinator', base: 'a'.repeat(40), commit: 'b'.repeat(40), conflicts: [] }
  assert.deepEqual(changesOf({ phase: 'done', code }), { branch: code.branch, base: code.base, commit: code.commit })
  assert.deepEqual(changesOf({ phase: 'stopped', code })?.branch, code.branch)
  for (const none of [{ phase: 'working', code }, { phase: 'done', code: { ...code, commit: code.base } }, { phase: 'done', code: null }, null]) assert.equal(changesOf(none), null)
  const draft = reviewChanges(changesOf({ phase: 'done', code }), 'C:\\work\\shop')
  assert.match(draft, /in C:\\work\\shop\. .* on the branch nabla\/r1\/coordinator,/)
  assert.ok(draft.includes(`\ngit diff ${'a'.repeat(12)} ${'b'.repeat(12)}\n`) && draft.endsWith('When I agree, apply that diff to the folder.'))
})

test('the phase says what is going on, and a swarm cut off with its run says what cut it', () => {
  assert.deepEqual(phaseOf({ phase: 'planning' }), { label: 'Splitting the work', tone: 'live' })
  assert.deepEqual(phaseOf({ phase: 'waiting' }), { label: 'Waiting for memory', tone: 'live' })
  assert.deepEqual(phaseOf({ phase: 'working', paused: true }), { label: 'Paused', tone: 'warn' })
  assert.deepEqual(phaseOf({ phase: 'working', finishing: true }), { label: 'Wrapping up', tone: 'live' })
  assert.deepEqual(phaseOf({ phase: 'done', paused: true }), { label: 'Done', tone: 'ok' })
  assert.deepEqual(phaseOf({ phase: 'working' }, { runDone: true }), { label: 'Stopped', tone: 'idle' })
  assert.deepEqual(phaseOf({ phase: 'stopped' }, { runDone: true, cut: true }), { label: 'Interrupted', tone: 'warn' })
  assert.deepEqual(phaseOf({ phase: 'done' }, { runDone: true, cut: true }), { label: 'Done', tone: 'ok' })
})

test('a finished swarm does not say again what the head of the page already said', () => {
  const said = { word: 'Completed', seconds: 235 }
  assert.deepEqual(toldAbove(said, { label: 'Done', seconds: 234 }), { word: true, took: true })
  assert.deepEqual(toldAbove(said, { label: 'Finished', seconds: 234 }), { word: false, took: true })       // the goal was not fully met
  assert.deepEqual(toldAbove({ word: 'Interrupted', seconds: 60 }, { label: 'Interrupted', seconds: NaN }), { word: true, took: false })
  assert.deepEqual(toldAbove({ word: 'Failed', seconds: 700 }, { label: 'Done', seconds: 234 }), { word: false, took: false })   // one step of a longer run
  assert.deepEqual(toldAbove(null, { label: 'Done', seconds: 234 }), { word: false, took: false })
})

test('what is left of a finished swarm is not in a queue any more', () => {
  assert.equal(pieceState({ state: 'ready' }).word, 'In the queue')
  assert.deepEqual(pieceState({ state: 'ready' }, true), { word: 'Not finished', tone: 'idle' })
  assert.equal(pieceState({ state: 'waiting' }, true).word, 'Not finished')
  assert.equal(pieceState({ state: 'blocked' }, true).word, 'Blocked')
  assert.deepEqual(pieceState({ state: 'done' }, true), { word: 'Done', tone: 'ok' })
})

test('progress counts every closed piece, and is unknown before the split', () => {
  assert.deepEqual(progressOf({ phase: 'working', counts: { done: 3, failed: 1, blocked: 1, cancelled: 1, running: 2, total: 12 } }), { settled: 6, total: 12, value: 0.5 })
  assert.equal(progressOf({ phase: 'planning', counts: { total: 0 } }).value, null)
  assert.equal(progressOf({ phase: 'failed', counts: { total: 0 } }).value, 1)
  assert.equal(countText({ done: 3, running: 2, failed: 1, blocked: 1, cancelled: 0, total: 9 }), '3 of 9 pieces')
  assert.equal(countText({ done: 1, total: 1 }), '1 of 1 piece')
  assert.equal(countText({ total: 0 }), '')
  assert.deepEqual([swarmShare([{ counts: { done: 3, total: 24 } }]), swarmShare([{ counts: { total: 0 } }]), swarmShare(undefined)], ['3/24', null, null])
  assert.equal(taskBody('Check the routes', 'Check the routes.\n\nRead the code first.'), 'Read the code first.')
  assert.equal(taskBody('Check the routes', 'Check the routes'), '')
  assert.equal(taskBody('Check', 'Check the routes'), 'Check the routes')
  assert.deepEqual([lostCount({ failed: 1, blocked: 1 }), lostCount({ cancelled: 3 }), lostCount(null)], [2, 0, 0])
})

test('a map that comes again carries only what changed, and lies over the one before', () => {
  const at = (doc, id) => doc.items.find((i) => i.id === id)
  const first = [{ node: 'c', iteration: 1, phase: 'working', counts: { total: 3 }, items: [item('a', 1, 'running'), item('b', 2, 'ready'), item('c', 3, 'waiting')] }]
  const [now] = layOver(first, [{ node: 'c', iteration: 1, phase: 'merging', partial: true, counts: { total: 4 }, items: [item('d', 4, 'ready'), item('a', 1, 'done')] }])
  assert.deepEqual([now.phase, now.counts.total, now.items.map((i) => [i.id, i.state])], ['merging', 4, [['a', 'done'], ['b', 'ready'], ['c', 'waiting'], ['d', 'ready']]])
  assert.equal(at(now, 'b'), at(first[0], 'b'), 'a piece that did not change is the very same one')
  // 새 조각이 가운데 차례로 들어와도 제자리에 선다
  assert.deepEqual(layOver(first, [{ node: 'c', iteration: 1, partial: true, items: [item('x', 1.5, 'ready')] }])[0].items.map((i) => i.id), ['a', 'x', 'b', 'c'])
  assert.equal(layOver(first, [{ node: 'c', iteration: 1, partial: true, items: [] }])[0].items, first[0].items)
  // 전부가 든 답은 앞의 것과 상관없고, 얹을 지도가 없는 답이면 다시 받아야 한다
  assert.deepEqual(layOver(first, [{ node: 'c', iteration: 1, partial: false, items: [item('z', 1, 'ready')] }])[0].items.map((i) => i.id), ['z'])
  assert.deepEqual(layOver(null, first), first)
  assert.equal(layOver(null, [{ node: 'c', iteration: 1, partial: true, items: [] }]), null)
  assert.equal(layOver(first, [{ node: 'c', iteration: 2, partial: true, items: [] }]), null)
  assert.deepEqual([layOver(first, []), layOver(undefined, undefined)], [[], []])
})

test('what is picked out of a map is found again without walking all of it', () => {
  const doc = { items: [{ ...item('p', 1, 'done', [run(1, 'work', 'a', 1, { state: 'failed' }), run(2, 'work', 'b', 3, { state: 'ok' })]), done_by: 'b#x2' }, item('q', 2, 'running', [run(1, 'work', 'a', 2, { instance: 'a#y1' })])] }
  assert.deepEqual(sessionsOf(doc).map((s) => s.start), [1, 2, 3])
  assert.equal(sessionsOf(doc), sessionsOf(doc))
  for (const s of sessionsOf(doc)) assert.equal(sessionById(doc, s.id), s)
  assert.deepEqual([sessionById(doc, 'run:nobody@1'), sessionById(null, 'x'), sessionsOf(null), sessionsOfItem(doc, 'nothing')], [null, null, [], []])
  assert.deepEqual(sessionsOfItem(doc, 'p').map((s) => [s.seat, s.kept]), [['a', false], ['b', true]])
  assert.deepEqual([...sessionsBySeat(doc)].map(([id, rows]) => [id, rows.map((s) => s.item.id)]), [['a', ['p', 'q']], ['b', ['p']]])
  assert.deepEqual(sessionsOfSeat(doc, 'a').map((s) => s.item.id), ['q', 'p'])                   // 새것부터
  assert.deepEqual(sessionsBySeat(doc).get('a').map((s) => s.item.id), ['p', 'q'], 'and the list it came from stays in order')
})

test('the queue holds what has no tile: not started, back in line, or never handed out', () => {
  const doc = { items: [item('late', 3, 'waiting'), item('next', 2, 'ready'), item('again', 1, 'ready', [run(1, 'work', 'a', 1, { state: 'limited' })]),
    item('gone', 4, 'cancelled'), item('ran', 5, 'running', [run(1, 'work', 'a', 2)]), item('lost', 6, 'failed', [run(1, 'work', 'a', 3, { state: 'failed' })])] }
  assert.deepEqual(queueOf(doc).map((i) => i.id), ['again', 'next', 'late', 'gone'])
})

// 조각 하나를 나눈 스웜 — 부분 하나는 끝났고, 하나는 다시 나뉘어 도는 중이다
const part = (id, order, state, parent, attempts = []) => ({ ...item(id, order, state, attempts), parent })
const asks = (id, seat, at, more = {}) => ({ n: 1, kind: 'split', worker: seat, instance: `${seat}#${id}`, lane: seat, started_at: at, ended_at: at + 5, state: 'ok', reason: null, ...more })
const splitDoc = (over = {}) => ({ phase: 'working', seats: [{ id: 'a' }, { id: 'b' }], items: [item('big', 1, 'waiting', [asks('big', 'a', 1)]), item('small', 2, 'ready'),
  part('big-1', 3, 'done', 'big', [run(1, 'work', 'b', 7, { state: 'ok', ended_at: 9 })]), part('big-2', 4, 'waiting', 'big', [asks('big-2', 'b', 9)]), part('big-2-1', 5, 'running', 'big-2', [run(1, 'work', 'a', 15)])], ...over })

test('a split piece is under way through its parts, and stands right above them', () => {
  const doc = splitDoc()
  assert.deepEqual(treeOf(doc).map(({ item: i, deep }) => [i.id, deep]), [['big', 0], ['big-1', 1], ['big-2', 1], ['big-2-1', 2], ['small', 0]])
  assert.deepEqual([partsOf(doc, 'big').map((i) => i.id), partsOf(doc, 'small'), treeOf({ items: [part('x', 1, 'done', 'gone')] }).length], [['big-1', 'big-2'], [], 1])
  assert.deepEqual(queueOf(doc).map((i) => i.id), ['small'], 'a piece that waits for its parts is not in line')
  assert.deepEqual([pieceState(doc.items[0], false, doc), pieceState(doc.items[3], false, doc).word], [{ word: '1 of 2 parts done', tone: 'live' }, '0 of 1 parts done'])
  assert.deepEqual([pieceState(doc.items[0], true, doc).word, pieceState({ ...doc.items[0], state: 'ready' }, false, doc).word], ['Not finished', 'In the queue'])
  assert.deepEqual(pickNow(doc, { type: 'piece', id: 'big' }), { type: 'piece', id: 'big' })
})

test('a piece whose parts are only joined is read from the session that split it', () => {
  const [big] = splitDoc().items
  const [refused, split] = sessionsOfItem({ items: [{ ...big, state: 'done', done_by: null, attempts: [asks('big', 'b', 1, { reason: 'it named 40 parts' }), asks('big', 'a', 10, { n: 2 })] }] }, 'big')
  assert.deepEqual([refused.kept, split.kept, split.mark, sessionState(split).word], [false, true, 'Split', 'Split'])
  const [asked] = sessionsOfItem(splitDoc(), 'big')
  assert.equal(asked.kept, false)                              // 부분들이 끝나기 전에는 아직 결과가 없다
})

test('the session that split its piece says so, and the one that comes after puts the parts together', () => {
  const [big] = splitDoc().items
  const later = run(2, 'work', 'a', 30, { state: 'ok', instance: 'a#big', ended_at: 40 })
  const doc = splitDoc({ items: [{ ...big, state: 'done', done_by: 'a#big', attempts: [asks('big', 'a', 1), run(2, 'digest', 'a', 20, { state: 'ok' }), { ...later, n: 3 }] }] })
  const [split, summary, whole] = sessionsOfItem(doc, 'big')
  assert.deepEqual([split.mark, sessionState(split), summary.mark, whole.mark, whole.kept, split.kept], ['Split', { word: 'Split', tone: 'ok' }, 'Summary', 'Combine', true, false])
  assert.deepEqual([splitSession(doc, 'big').id, mainSession(doc, 'big').id, splitSession(splitDoc(), 'small'), mainSession(splitDoc(), 'small')], [split.id, whole.id, null, null])
  // 받아 주지 못한 청은 나뉜 것이 아니다 — 같은 조각을 이어서 한다
  const refused = { items: [item('big', 1, 'running', [asks('big', 'a', 1, { reason: 'it named 3 parts and this swarm can take 2 more' }), run(2, 'work', 'a', 9)])] }
  const [no, again] = sessionsOfItem(refused, 'big')
  assert.deepEqual([no.mark, sessionState(no).tone, again.mark, splitSession(refused, 'big')], ['Not split', 'idle', '', null])
})

test('a try is named by what it is for', () => {
  assert.deepEqual([['work', 1], ['work', 2], ['work', 4], ['hedge', 1], ['check', 1], ['resolve', 1]].map(([k, n]) => attemptMark(k, n)),
    ['', '2nd try', '4th try', 'Backup', 'Check', 'Merge fix'])
  const doc = { items: [item('p', 1, 'running', [run(1, 'work', 'a', 1, { state: 'failed' }), run(2, 'check', 'b', 2, { state: 'ok' }), run(3, 'work', 'b', 3)])] }
  assert.deepEqual(sessionsOf(doc).map((s) => s.mark), ['', 'Check', '2nd try'])       // 확인은 시도 수에 들지 않는다
  const back = { items: [{ ...doc.items[0], attempts: doc.items[0].attempts.map((a) => (a.n === 2 ? { ...a, reason: 'no source given' } : a)) }] }
  assert.deepEqual(sessionsOf(back).map((s) => s.mark), ['', 'Sent back', '2nd try'])
})

test('a result that was used without passing its check does not look like the others', () => {
  const used = (id, checked) => ({ ...item(id, 1, 'done', [run(1, 'work', id, 1, { state: 'ok' })]), done_by: `${id}#x1`, checked })
  const doc = { items: [used('a', 'pass'), used('b', 'fail'), used('c', 'skipped'), used('d', null)] }
  assert.deepEqual(doc.items.map((i) => pieceState(i)).map((s) => [s.word, s.tone]), [['Done', 'ok'], ['Check failed', 'warn'], ['Not checked', 'warn'], ['Done', 'ok']])
  assert.deepEqual(sessionsOf(doc).map((s) => [s.mark, sessionState(s).word, sessionState(s).tone]), [['', 'Done', 'ok'], ['Check failed', 'Done', 'warn'], ['Not checked', 'Done', 'warn'], ['', 'Done', 'ok']])
  assert.deepEqual(doubtsOf(doc).map((i) => i.id), ['b', 'c'])
  assert.equal(doubtsTitle(doubtsOf(doc)), 'Used without passing a check')
  const graded = { items: [used('a', 'right'), used('b', 'wrong'), used('c', 'unsure')] }        // 시험의 조각은 채점을 말한다
  assert.deepEqual(graded.items.map((i) => pieceState(i).word), ['Done', 'Wrong answer', 'Not graded'])
  assert.deepEqual([doubtsOf(graded).length, doubtsTitle(doubtsOf(graded))], [2, 'Not right'])
  assert.equal(pieceState({ state: 'running', checked: 'fail' }).word, 'Working')      // 다시 하는 중이면 앞 확인의 말을 하지 않는다
})

test('an account says how much is left and why it holds back', () => {
  assert.deepEqual(quotaOf({ remaining: 41.4 }), { percent: 41.4, text: '41% left' })
  assert.deepEqual(quotaOf({ metered: true, remaining: null }), { percent: null, text: 'Pay per use' })
  assert.deepEqual(quotaOf({ remaining: null }), { percent: null, text: 'Usage unknown' })
  assert.equal(laneNote({ state: 'open' }), null)
  assert.equal(laneNote({ state: 'cooling', reopens_at: 1030 }, 1_000_000).text, 'Rate limited · back in 30s')
  assert.equal(laneNote({ state: 'closed', reason: 'usage limit' }).text, 'Usage limit')
  assert.deepEqual([0, 3].map((active) => laneNote({ state: 'closed', reason: 'left out', aside: true, active })), [{ tone: 'idle', text: 'Left out' }, { tone: 'idle', text: 'Left out · 3 still finishing' }])
  assert.equal(laneNote({ state: 'cooling', reason: 'not answering', reopens_at: 1015 }, 1_000_000).text, 'Not answering · trying again in 15s')
  assert.equal(laneNote({ state: 'closed', reason: 'not answering', reopens_at: 2800 }, 1_000_000).text, 'Not answering')
  assert.deepEqual([said('ran out of time'), said(' '), said(null)], ['Ran out of time', '', ''])
})

test('the merge card follows the swarm', () => {
  const counts = { done: 5, total: 6 }
  assert.equal(mergeOf({ phase: 'working', counts, calls: [] }).state, 'idle')
  const merging = mergeOf({ phase: 'merging', counts, calls: [{ kind: 'plan', instance: 'c#plan' }, { kind: 'merge', instance: 'c#merge', state: 'running' }] })
  assert.deepEqual([merging.state, merging.line, merging.call.instance], ['running', 'Combining 5 results', 'c#merge'])
  assert.equal(mergeOf({ phase: 'done', counts, calls: [] }).line, 'Collected 5 results')
  assert.equal(mergeOf({ phase: 'working', counts, calls: [] }, { runDone: true }).state, 'stopped')
  assert.deepEqual(deskOf({ phase: 'planning', counts: { total: 0 } }), { state: 'running', line: 'Splitting the work' })
  assert.deepEqual(deskOf({ phase: 'waiting', counts: { total: 0 } }), { state: 'running', line: 'Waiting for memory' })
  assert.deepEqual(deskOf({ phase: 'working', round: 2, counts, calls: [] }), { state: 'done', line: 'Split into 6 pieces · round 2' })
})

test('a goal is counted once somebody checked it, and a swarm that left some of it open is not simply done', () => {
  const goal = (...states) => states.map((state, i) => ({ text: `point ${i + 1}`, state, why: '' }))
  assert.equal(goalOf({ phase: 'done', goal: [] }), null)
  assert.deepEqual([goalOf({ phase: 'working', goal: goal('unchecked', 'unchecked') }).text, goalOf({ phase: 'stopped', goal: goal('unchecked') }).text], ['', 'Goal not checked'])
  assert.deepEqual([goalOf({ phase: 'working', goal: goal('met', 'unmet', 'unsure') }).text, goalOf({ phase: 'done', goal: goal('met') }).text], ['1 of 3 goals met', '1 of 1 goal met'])
  assert.deepEqual([phaseOf({ phase: 'done', goal: goal('met', 'met') }), phaseOf({ phase: 'done', goal: goal('met', 'unmet') })], [{ label: 'Done', tone: 'ok' }, { label: 'Finished', tone: 'warn' }])
  assert.deepEqual(['met', 'unmet', 'unsure', 'unchecked'].map((state) => pointState({ state }).word), ['Met', 'Not met', 'Not sure', 'Not checked'])

  const counts = { done: 5, total: 6 }
  const calls = [{ kind: 'plan', instance: 'c#plan', state: 'ok' }, { kind: 'merge', instance: 'c#merge', state: 'ok' }, { kind: 'judge', instance: 'c#judge', state: 'running' }]
  const judging = { phase: 'judging', counts, calls, goal: goal('unchecked') }
  assert.deepEqual([phaseOf(judging).label, mergeOf(judging).line, mergeOf(judging).state, mergeOf(judging).call.instance], ['Checking the goal', 'Checking the goal', 'running', 'c#judge'])
  assert.deepEqual(mergeOf(judging).calls.map((c) => c.kind), ['merge'], 'the check is no part of the merge')
  assert.equal(deskOf(judging).state, 'done')
  const mending = { ...judging, node: 'c', goal: goal('met', 'unmet'), calls: [...calls.map((c) => ({ ...c, state: 'ok' })), { kind: 'mend', instance: 'c#mend', state: 'running' }] }
  assert.deepEqual(deskOf(mending), { state: 'running', line: 'Planning the next round' })
  assert.deepEqual([mergeOf(mending).state, mergeOf(mending).line, mergeOf(mending).call.instance], ['idle', '1 of 2 goals met', 'c#judge'])
  assert.equal(cardNodeOf(mending, { type: 'desk' }), 'c#mend')
  assert.equal(mergeOf({ ...mending, phase: 'done' }).call.instance, 'c#merge')
})

test('what is picked on the map names the node whose card opens', () => {
  const doc = { node: 'coordinator', phase: 'done', counts: { done: 1, total: 1 }, seats: [{ id: 'a' }], items: [item('p', 1, 'done', [run(1, 'work', 'a', 1, { state: 'ok' })])],
    calls: [{ kind: 'plan', instance: 'coordinator#plan' }, { kind: 'plan', instance: 'coordinator#plan#2' }, { kind: 'merge', instance: 'coordinator#merge' }] }
  assert.equal(cardNodeOf(doc, { type: 'session', id: 'run:a#x1@1', instance: 'a#x1' }), 'a#x1')
  assert.equal(cardNodeOf(doc, { type: 'desk' }), 'coordinator#plan#2')
  assert.equal(cardNodeOf(doc, { type: 'merge' }), 'coordinator#merge')
  assert.equal(cardNodeOf(doc, { type: 'piece', id: 'p' }), null)
  assert.equal(pickExists(doc, { type: 'session', id: 'run:a#x1@1' }), true)
  assert.equal(pickExists(doc, { type: 'session', id: 'run:a#x1@2' }), false)
  assert.equal(pickExists(doc, { type: 'seat', id: 'zed' }), false)
})

test('a piece picked in the queue becomes its session once the work starts, and follows the try whose answer was used', () => {
  const at = (state, attempts = [], done_by = null) => ({ seats: [], items: [{ ...item('p', 1, state, attempts), done_by }] })
  const piece = { type: 'piece', id: 'p' }
  assert.equal(pickNow(at('ready'), piece), piece)
  assert.equal(pickNow(at('ready', [run(1, 'work', 'a', 1, { state: 'failed' })]), piece), piece)        // 다시 줄 섰다
  assert.equal(pickNow(at('cancelled'), piece), piece)                                                   // 한 번도 맡기지 않았다
  assert.deepEqual(pickNow(at('running', [run(1, 'work', 'a', 1)]), piece), { type: 'session', id: 'run:a#x1@1', instance: 'a#x1', item: 'p' })
  assert.equal(pickNow(at('running', [run(1, 'work', 'a', 1), run(2, 'hedge', 'b', 2)]), piece).instance, 'a#x1')      // 예비가 떠도 보던 것을 둔다
  assert.equal(pickNow(at('done', [run(1, 'work', 'a', 1, { state: 'cancelled' }), run(2, 'hedge', 'b', 2, { state: 'ok' })], 'b#x2'), piece).instance, 'b#x2')
  assert.equal(pickNow({ items: [] }, piece), null)
})

test('pieces over the limit are counted, not dropped in silence', () => {
  assert.equal(leftOut({ spec: { max_items: null }, limits: { max_items: 90 }, overflow: [{ title: 'c' }] }).limit, 90)      // 스스로 정한 수는 지금의 한계가 말한다(D852)
  assert.equal(leftOut({ overflow: [] }), null)
  assert.deepEqual(leftOut({ spec: { max_items: 2 }, overflow: [{ title: 'c', reason: 'over the limit of 2 pieces' }, { reason: 'x' }] }), { count: 2, titles: ['c', 'Untitled piece'], limit: 2 })
})

test('only an open piece can be cancelled and only one without a result can run again', () => {
  assert.equal(canRetry({ state: 'failed' }, { finishing: true }), false)
  assert.deepEqual(['waiting', 'ready', 'running', 'done', 'failed', 'blocked', 'cancelled'].map((s) => [canCancel({ state: s }), canRetry({ state: s })]),
    [[true, false], [true, false], [true, false], [false, false], [false, true], [false, true], [false, true]])
})

test('a session tells its measured time, or the time so far', () => {
  assert.equal(sessionTime({ start: 100, end: 118.7, seconds: 18.7 }), '18s')
  assert.equal(sessionTime({ start: 100, end: null, seconds: null }, 175_000), '1m 15s')
})

test('a limit starts just under what runs now, steps wider as it grows and stays in range', () => {
  const range = [1, 1000]
  assert.deepEqual([1000, 600, 500, 199, 101, 100, 97, 20, 2, 1, 0].map((n) => nextAtOnce(n, false, range)), [900, 500, 475, 175, 100, 95, 95, 19, 1, 1, 1])
  assert.deepEqual([1, 19, 20, 97, 100, 499, 500, 1000].map((n) => nextAtOnce(n, true, range)), [2, 20, 25, 100, 125, 500, 600, 1000])
  assert.deepEqual([{ phase: 'working', limits: { active: 41 } }, { phase: 'working', limits: {} }, { phase: 'planning', limits: { active: 0 } }].map(runningNow), [41, 0, 16])
})

test('an account that holds the swarm back opens the agent that uses it', () => {
  const seats = [{ id: 'codex', lane: 'openai' }, { id: 'claude', lane: 'anthropic' }, { id: 'reviewer', lane: 'anthropic' }]
  assert.equal(heldSeat({ seats, limits: { lane: 'anthropic' } }).id, 'claude')
  assert.deepEqual([heldSeat({ seats, limits: { lane: null } }), heldSeat({ seats, limits: { lane: 'gone' } }), heldSeat({ seats })], [null, null, null])
})

test('the start request carries only what differs from the server defaults', () => {
  const survey = { coordinator: 'codex', defaults: { max_workers: null, max_items: 60, check: 'none', hedge: true }, workers: [] }
  assert.deepEqual(swarmRequest({ agents: ['a', 'b'], coordinator: '', settings: { max_workers: undefined, max_items: 60, check: 'peer', merge: '', hedge: true, models: undefined } }, survey), { agents: ['a', 'b'], check: 'peer' })
  // 사람이 고른 코디네이터는 서버의 기본과 같아도 싣는다 - 서버는 일을 보고 다른 에이전트를 고를 수 있다
  assert.deepEqual(swarmRequest({ agents: ['a'], coordinator: 'codex', settings: { max_workers: 4, hedge: false, models: 'own' } }, survey), { agents: ['a'], coordinator: 'codex', max_workers: 4, hedge: false, models: 'own' })
  assert.deepEqual(suggestRequest({ task: '  fix it ', agents: ['a'], coordinator: '', items: [] }), { task: 'fix it', agents: ['a'] })
  assert.deepEqual(suggestRequest({ task: '', agents: ['a'], coordinator: 'b', items: ['x'], models: 'own' }), { task: '', agents: ['a'], coordinator: 'b', items: ['x'], models: 'own' })
  assert.deepEqual(defaultWorkers([{ id: 'a', usable: true, default: true }, { id: 'b', usable: false, default: true }, { id: 'c', usable: true, default: false }]), ['a'])
})

test('an answered bill adds the agent that can work now and leaves the picks of the person alone', () => {
  const row = (id, usable, more = {}) => ({ id, name: id.toUpperCase(), usable, default: usable, ...more })
  const before = [row('a', true), row('b', true), row('c', false, { ask: 'c' }), row('c-made', false, { ask: 'c' }), row('d', false)]
  assert.deepEqual(billingAsks(before), [{ agent_id: 'c', name: 'C' }])                     // 같은 계정은 한 번만 묻는다
  assert.deepEqual(billingAsks([row('made', false, { ask: 'gone' })]), [{ agent_id: 'gone', name: 'gone' }])
  assert.deepEqual(billingAsks([row('rare', false, { ask: 'rare', held: 'Picked only when you name this model' })]), [])      // 답해도 스스로 끼지 않는다
  const after = [row('a', true), row('b', true), row('c', true), row('c-made', true, { default: false }), row('d', false)]
  assert.deepEqual(keepWorkers(['b'], before, after), ['b', 'c'])                           // 사람이 뺀 a 는 다시 들지 않는다
  assert.deepEqual(keepWorkers(['a', 'b'], before, [row('a', false), row('b', true)]), ['b'])
})

test('a session is named by the model and effort it really ran on, not by its seat', () => {
  const doc = { items: [item('p', 1, 'running', [run(1, 'work', 'a', 1, { state: 'failed', submodel: 'claude-sonnet-5-6', effort: 'low' }), run(2, 'work', 'a', 2)])] }
  const [first, again] = sessionsOf(doc)
  const seat = { model: 'claude-code:claude-opus-5-5', effort: 'high' }
  const models = [{ id: 'claude-code', submodel_labels: { 'claude-sonnet-5-6': 'Claude Sonnet 5.6', 'claude-opus-5-5': 'Claude Opus 5.5' } }]
  assert.deepEqual([first.submodel, first.effort, again.submodel, again.effort], ['claude-sonnet-5-6', 'low', null, null])
  assert.equal(ranLabel(seat, first, models), 'Claude Sonnet 5.6 · Low')
  assert.deepEqual([ranLabel(seat, again, models), ranLabel(seat, null, models)], ['Claude Opus 5.5 · High', 'Claude Opus 5.5 · High'])
  assert.equal(ranLabel(seat, { submodel: 'claude-sonnet-5-6', effort: null }, models), 'Claude Sonnet 5.6')      // 강도를 받지 않는 모델은 이름만이다
  // 끝난 스웜의 지도는 자리마다 한 줄이다 - 한 가지로 돌았으면 그 이름, 여럿이면 그 수
  assert.deepEqual([ranBy(seat, [first], models), ranBy(seat, [again, again], models), ranBy(seat, [first, again], models)], ['Claude Sonnet 5.6 · Low', 'Claude Opus 5.5 · High', '2 models'])
  assert.deepEqual([ranBy(seat, [], models), ranBy(seat, undefined, models)], ['No pieces', 'No pieces'])
})

test('only events that change the map ask for a new one', () => {
  assert.equal(swarmTick([{ event: 'node_output' }, { event: 'swarm' }, { event: 'node_state' }, { event: 'node_progress' }, { event: 'node_end' }]), 3)
})
