import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { plainOutputLine, plainRunReason, stepDetail, stepTitle } from '../../src/lib/teamRunCard.js'

describe('teamRunCard helpers', () => {
  test('stepTitle humanizes raw IDs and spawned worker instances cleanly', () => {
    assert.equal(stepTitle({ id: 'draft_plan' }), 'Draft Plan')
    assert.equal(stepTitle({ id: 'draft_plan', role: { title: 'draft_plan' } }), 'Draft Plan')
    assert.equal(stepTitle({ id: 'research', role: { title: 'Research notes' } }), 'Research notes')
    assert.equal(
      stepTitle({ id: 'block.worker#0', role: { title: 'Research · block.worker#0' } }, { id: 'block.worker', role: { title: 'Research' } }),
      'Research 1',
    )
    assert.equal(
      stepTitle({ id: 'block.worker#1' }, { id: 'block.worker', role: { title: 'Research' } }),
      'Research 2',
    )
    assert.equal(stepTitle({ id: 'block.worker#auto' }, { id: 'block.worker', role: { title: 'Research' } }), 'Research Auto')
  })

  test('plainRunReason maps known codes and strips exit codes, IDs, paths, and jargon', () => {
    assert.equal(plainRunReason('timeout', 'failed'), 'Timed out')
    assert.equal(plainRunReason('parse_error', 'failed'), 'Invalid response')
    assert.equal(plainRunReason('aborted_budget', 'failed'), 'Budget limit reached')
    assert.equal(plainRunReason('verification_failed', 'failed'), "Checks didn't pass")
    assert.equal(plainRunReason('rejected', 'stopped'), 'Rejected')
    assert.equal(plainRunReason('usage_limited', 'usage_limited'), '')
    assert.equal(plainRunReason('interrupted', 'stopped'), '')
    assert.equal(plainRunReason('awaiting_input', 'waiting'), '')
    for (const bad of [
      'codex exited with code 1',
      'claude exited with status 137',
      'Process returned code 2',
      'Non-zero exit from subprocess',
      'run_abc12345 failed',
      'Failed in C:\\Users\\dev\\repo\\app.js',
      'HTTP 502 from upstream',
      'TypeError: cannot read property',
      'draft_plan timed out',
      'NABLA_API_TOKEN missing',
      '{"error":"bad"}',
      'Failed',
    ]) {
      assert.equal(plainRunReason(bad, 'failed'), '', `should hide: ${bad}`)
    }
    assert.equal(plainRunReason('Could not reach the remote repository', 'failed'), 'Could not reach the remote repository')
  })

  test('plainOutputLine keeps clean progress summaries and drops tool/error noise', () => {
    assert.equal(plainOutputLine('Collected 12 commits since v0.4.8.'), 'Collected 12 commits since v0.4.8.')
    assert.equal(plainOutputLine('↳ Verified 4 changelog entries.'), 'Verified 4 changelog entries.')
    assert.equal(plainOutputLine('⚙ read_file'), '')
    assert.equal(plainOutputLine('✎ src/index.js'), '')
    assert.equal(plainOutputLine('… thinking'), '')
    assert.equal(plainOutputLine('codex exited with code 1'), '')
    assert.equal(plainOutputLine('{"status":"ok"}'), '')
  })

  test('stepDetail avoids redundant hints and exposes only meaningful lines', () => {
    assert.equal(stepDetail({ state: 'idle', outputs: [] }, { effState: 'idle', live: true }), '')
    assert.equal(stepDetail({ state: 'skipped', outputs: [] }, { effState: 'skipped', live: false }), '')
    assert.equal(stepDetail({ state: 'done', tail: '', outputs: [] }, { effState: 'done', live: false }), '')
    assert.equal(
      stepDetail({ state: 'done', tail: 'Collected 12 commits since v0.4.8.' }, { effState: 'done', live: false }),
      'Collected 12 commits since v0.4.8.',
    )
    assert.equal(
      stepDetail({ state: 'running', awaitingOutput: true, tail: '' }, { effState: 'running', live: true }),
      'Waiting for first output',
    )
    assert.equal(
      stepDetail({ state: 'failed', reason: 'codex exited with code 1', tail: 'codex exited with code 1' }, { effState: 'failed', live: false }),
      '',
    )
    assert.equal(
      stepDetail({ state: 'failed', reason: 'timeout', tail: '' }, { effState: 'failed', live: false }),
      'Timed out',
    )
    assert.equal(
      stepDetail({ state: 'waiting', prompt: 'Confirm the release notes look accurate.' }, { effState: 'waiting', live: true }),
      'Confirm the release notes look accurate.',
    )
    assert.equal(
      stepDetail({ state: 'done', handoffNeeded: true, tail: '' }, { effState: 'done', live: false }),
      'Needs follow-up',
    )
  })
})
