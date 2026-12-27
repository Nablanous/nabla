import test from 'node:test'
import assert from 'node:assert/strict'

import {
  URGENCY,
  chatSessionKey,
  runSessionKey,
  terminalSessionKey,
  externalSessionKey,
  seenSince,
  evaluateSessionState,
  mostUrgentState,
  rollupWorktrees,
  rollupProjects,
  sessionDotProps,
  sessionRowDot,
  sessionOf,
  worktreeOf,
  projectOf,
  sessionStateSignature,
} from './model.js'

test('key helpers format canonical session keys', () => {
  assert.equal(chatSessionKey('s1'), 'chat:s1')
  assert.equal(chatSessionKey(''), null)
  assert.equal(runSessionKey('r1'), 'run:r1')
  assert.equal(runSessionKey('r1', 'n1'), 'run:r1/n1')
  assert.equal(terminalSessionKey('t1'), 'term:t1')
  assert.equal(externalSessionKey('local', 'k1'), 'ext:local/k1')
  assert.equal(externalSessionKey('local', ''), null)
})

test('evaluateSessionState follows all 9 rows of M2 precedence table', () => {
  // 1. approvalPending wins over runActive
  const r1 = evaluateSessionState({
    approvalPending: true,
    approvalReason: 'shell_command',
    runWaiting: true,
    screenWaiting: true,
    runActive: true,
    hookWorking: true,
    runStatus: 'completed',
    completedAt: '2026-10-22T01:00:00Z',
    worktreeId: 'wt1',
  })
  assert.equal(r1.state, 'Waiting')
  assert.equal(r1.evidence, 'approval')
  assert.equal(r1.reason, 'shell_command')

  // 2. runWaiting wins over screenWaiting and runActive
  const r2 = evaluateSessionState({
    runWaiting: true,
    runWaitingReason: 'gate',
    screenWaiting: true,
    runActive: true,
  })
  assert.equal(r2.state, 'Waiting')
  assert.equal(r2.evidence, 'run')
  assert.equal(r2.reason, 'gate')

  // 3. screenWaiting wins over runActive and hookWorking, and never sets Done
  const r3 = evaluateSessionState({
    screenWaiting: true,
    runActive: true,
    hookWorking: true,
  })
  assert.equal(r3.state, 'Waiting')
  assert.equal(r3.evidence, 'screen')
  assert.equal(r3.reason, 'terminal_prompt')

  // 4. runActive -> Running (evidence: run)
  const r4 = evaluateSessionState({
    runActive: true,
    hookWorking: true,
    runStatus: 'completed',
  })
  assert.equal(r4.state, 'Running')
  assert.equal(r4.evidence, 'run')

  // 5. hookWorking -> Running (evidence: hook)
  const r5 = evaluateSessionState({
    hookWorking: true,
    runStatus: 'completed',
  })
  assert.equal(r5.state, 'Running')
  assert.equal(r5.evidence, 'hook')

  // 6. completed and unseen -> Done + unread=true; once seen -> state=null, unread=false
  const r6Unseen = evaluateSessionState({
    runStatus: 'completed',
    completedAt: '2026-10-22T02:00:00Z',
    seenAt: '2026-10-22T01:00:00Z',
  })
  assert.equal(r6Unseen.state, 'Done')
  assert.equal(r6Unseen.unread, true)
  assert.equal(r6Unseen.evidence, 'run')

  const r6Seen = evaluateSessionState({
    runStatus: 'completed',
    completedAt: '2026-10-22T02:00:00Z',
    seenAt: '2026-10-22T02:00:00Z',
  })
  assert.equal(r6Seen.state, null)
  assert.equal(r6Seen.unread, false)
  assert.equal(r6Seen.evidence, 'none')

  // 7. failed statuses persist even after seen
  const r7Seen = evaluateSessionState({
    runStatus: 'verification_failed',
    completedAt: '2026-10-22T02:00:00Z',
    seenAt: '2026-10-22T03:00:00Z',
  })
  assert.equal(r7Seen.state, 'Failed')
  assert.equal(r7Seen.unread, false)
  assert.equal(r7Seen.evidence, 'run')
  assert.equal(r7Seen.reason, 'verification_failed')

  // 8. stopped -> Stopped
  const r8 = evaluateSessionState({ runStatus: 'stopped' })
  assert.equal(r8.state, 'Stopped')
  assert.equal(r8.evidence, 'run')

  // 9. no evidence -> null state (Unknown on hover)
  const r9 = evaluateSessionState({})
  assert.equal(r9.state, null)
  assert.equal(r9.unread, false)
  assert.equal(r9.evidence, 'none')
  assert.equal(seenSince('2026-10-22T02:00:00Z', '2026-10-22T01:00:00Z', false), true)
  assert.equal(seenSince('2026-10-22T02:00:00Z', '2026-10-22T01:00:00Z', true), false)
})

test('a previous completed turn never hides the latest failed or stopped run', () => {
  for (const status of ['failed', 'timeout', 'aborted_budget', 'verification_failed', 'stopped']) {
    const row = evaluateSessionState({ runStatus: status, hasCompletedTurn: true, markedUnread: true })
    assert.equal(row.state, status === 'stopped' ? 'Stopped' : 'Failed')
    assert.equal(row.unread, true)
  }
})

test('mostUrgentState, rollupWorktrees, and rollupProjects follow urgency order', () => {
  assert.ok(URGENCY.Waiting > URGENCY.Failed)
  assert.ok(URGENCY.Failed > URGENCY.Running)
  assert.ok(URGENCY.Running > URGENCY.Done)
  assert.ok(URGENCY.Done > URGENCY.Stopped)

  assert.equal(mostUrgentState(['Stopped', 'Done', 'Running', 'Failed', 'Waiting']), 'Waiting')
  assert.equal(mostUrgentState(['Stopped', 'Done', 'Running', 'Failed']), 'Failed')
  assert.equal(mostUrgentState(['Stopped', 'Done', 'Running']), 'Running')
  assert.equal(mostUrgentState(['Stopped', 'Done']), 'Done')
  assert.equal(mostUrgentState(['Stopped', null]), 'Stopped')
  assert.equal(mostUrgentState([null]), null)

  const sessions = {
    'chat:1': { state: 'Done', unread: true, worktree_id: 'wt1', project_id: 'p1' },
    'run:1': { state: 'Running', unread: false, worktree_id: 'wt1', project_id: 'p1' },
    'term:1': { state: 'Waiting', unread: false, worktree_id: 'wt2', project_id: 'p1' },
  }
  const wts = rollupWorktrees(sessions, { wt1: { project_id: 'p1' }, wt2: { project_id: 'p1' }, wt3: { project_id: 'p2' } })
  assert.deepEqual(wts.wt1, { state: 'Running', unread: true, project_id: 'p1' })
  assert.deepEqual(wts.wt2, { state: 'Waiting', unread: false, project_id: 'p1' })
  assert.deepEqual(wts.wt3, { state: null, unread: false, project_id: 'p2' })

  const projs = rollupProjects(wts, ['p1', 'p2'])
  assert.deepEqual(projs.p1, { state: 'Waiting', unread: true })
  assert.deepEqual(projs.p2, { state: null, unread: false })
})

test('sessionDotProps, selectors, and sessionStateSignature', () => {
  assert.deepEqual(sessionDotProps(null), {
    tone: 'unknown',
    pulse: false,
    label: 'Unknown',
    title: 'Unknown',
    unread: false,
    visible: false,
  })

  const waitScreen = sessionDotProps({ state: 'Waiting', unread: false, evidence: 'screen' })
  assert.equal(waitScreen.tone, 'warn')
  assert.equal(waitScreen.title, 'Waiting')
  assert.equal(waitScreen.visible, true)

  const runHook = sessionDotProps({ state: 'Running', unread: false, evidence: 'hook' })
  assert.equal(runHook.tone, 'live')
  assert.equal(runHook.pulse, true)
  assert.equal(runHook.title, 'Running')

  const doneUnread = sessionDotProps({ state: 'Done', unread: true, evidence: 'run' })
  assert.equal(doneUnread.tone, 'ok')
  assert.equal(doneUnread.title, 'Done · Unread')
  assert.equal(doneUnread.visible, true)

  const failed = sessionDotProps({ state: 'Failed', unread: false, evidence: 'run', reason: 'timeout' })
  assert.equal(failed.tone, 'err')
  assert.equal(failed.title, 'Failed')

  const stopped = sessionDotProps({ state: 'Stopped', unread: false, evidence: 'run' })
  assert.equal(stopped.tone, 'off')
  assert.equal(stopped.title, 'Stopped')

  const manualUnread = sessionDotProps({ state: null, unread: true, evidence: 'none' })
  assert.equal(manualUnread.tone, 'ok')
  assert.equal(manualUnread.title, 'Unread')
  assert.equal(manualUnread.visible, true)

  const snap = {
    sessions: { 'chat:abc': { state: 'Done', unread: true, since: 't1', worktree_id: 'wt1', evidence: 'run', reason: null } },
    worktrees: { wt1: { state: 'Done', unread: true, project_id: 'p1' } },
    projects: { p1: { state: 'Done', unread: true } },
  }
  assert.equal(sessionOf(snap, 'abc').state, 'Done')
  assert.equal(sessionOf(snap, 'chat:abc').unread, true)
  assert.equal(worktreeOf(snap, 'wt1').state, 'Done')
  assert.equal(projectOf(snap, 'p1').unread, true)
  assert.ok(sessionStateSignature(snap).includes('chat:abc:Done:1'))
})

test('a chat history row marks only Waiting, Failed and Stopped, and never with a green dot', () => {
  for (const evidence of ['approval', 'run', 'screen']) {
    const dot = sessionRowDot({ state: 'Waiting', unread: false, evidence, reason: 'awaiting_permission' })
    assert.equal(dot.tone, 'warn', evidence)
  }
  assert.equal(sessionRowDot({ state: 'Failed', unread: true, evidence: 'run', reason: 'timeout' }).title, 'Failed')
  assert.equal(sessionRowDot({ state: 'Stopped', unread: false, evidence: 'run' }).tone, 'off')
  for (const state of ['Running', 'Done', null]) {
    for (const unread of [true, false]) assert.equal(sessionRowDot({ state, unread, evidence: 'run' }), null, `${state} unread=${unread}`)
  }
  assert.equal(sessionRowDot({ state: 'Running', unread: false, evidence: 'hook' }), null)
  assert.equal(sessionRowDot(null), null)
  assert.equal(sessionRowDot(undefined), null)
  for (const state of ['Waiting', 'Running', 'Done', 'Failed', 'Stopped', null]) {
    for (const evidence of ['approval', 'run', 'hook', 'screen', 'none']) {
      const tone = sessionRowDot({ state, unread: true, evidence })?.tone
      assert.ok(tone !== 'ok' && tone !== 'live', `${state}/${evidence} drew a green ${tone} dot`)
    }
  }
})
