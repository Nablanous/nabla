import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  ASSISTED_CREATE_KINDS,
  ASSISTED_CREATE_SPEC,
  buildAssistedCreatePrompt,
  isAssistedCreateAvailable,
  isAssistedCreateKind,
  openAssistedCreateInChat,
  registerAssistedCreateOpener,
  subscribeAssistedCreate,
} from '../../src/features/chat/assistedCreateHandoff.js'
import { MAX_PROMPT_DRAFT_LENGTH, openRequestAction } from '../../src/features/engine-chat/engineChat.js'
import {
  cancelActiveBuildRequest,
  cancelOpenRequest,
  openRequestSignal,
  requestOpenPromptDraft,
  settleOpenRequest,
} from '../../src/features/engine-chat/openRequest.js'

describe('assistedCreateHandoff', () => {
  it('supports all six creation kinds and builds tailored prompts', () => {
    assert.deepEqual(ASSISTED_CREATE_KINDS, ['routine', 'agent', 'team', 'skill', 'eval', 'project'])
    for (const kind of ASSISTED_CREATE_KINDS) {
      assert.equal(isAssistedCreateKind(kind), true)
      assert.equal(ASSISTED_CREATE_SPEC[kind].examples.length, 3)
      assert.match(ASSISTED_CREATE_SPEC[kind].ask, /^What .+\?$/)                    // one question, nothing around it (D749)
      const blankPrompt = buildAssistedCreatePrompt(kind)
      const ideaPrompt = buildAssistedCreatePrompt(kind, 'Daily PR summary')
      assert.ok(blankPrompt.length > 20)
      assert.ok(ideaPrompt.includes('Daily PR summary'))
    }
    assert.equal(isAssistedCreateKind('unknown'), false)
    assert.equal(buildAssistedCreatePrompt('unknown', 'test'), '')

    // Team prompts explicitly direct the agent to pop up the interactive member picker in Chat.
    const teamPrompt = buildAssistedCreatePrompt('team', 'Release QA team')
    assert.ok(teamPrompt.includes('agentPicker: true'))
    assert.ok(teamPrompt.includes('nabla_build_team'))

    // Routine & agent prompts carry optional owner/base context without control chars.
    const routinePrompt = buildAssistedCreatePrompt('routine', 'Check CI\x00 daily', {
      ownerId: 'code_reviewer',
      ownerName: 'Code reviewer',
    })
    assert.ok(routinePrompt.includes('Check CI daily'))
    assert.ok(routinePrompt.includes('Code reviewer (code_reviewer)'))
    assert.ok(!routinePrompt.includes('\x00'))

    const teamRoutinePrompt = buildAssistedCreatePrompt('routine', '', { runner: 'team' })
    assert.ok(teamRoutinePrompt.includes('Agent Team routine'))

    const agentPrompt = buildAssistedCreatePrompt('agent', 'SQL helper', { baseAgentName: 'Claude Code' })
    assert.ok(agentPrompt.includes('Claude Code'))

    // Evals are proposed as a test the person starts; an edition that can't run them still gets the eval.
    const evalPrompt = buildAssistedCreatePrompt('eval', 'Bookkeeping questions')
    for (const name of ['nabla_evals_search', 'build_tests', 'nabla_build_test', 'nabla_build_evals']) assert.ok(evalPrompt.includes(name))
    // From a saved eval the draft names it, and asks only who is tested.
    const testPrompt = buildAssistedCreatePrompt('eval', '', { evalId: 'ledger_sums', evalName: 'Ledger\nsums' })
    assert.ok(testPrompt.includes('Ledger sums (ledger_sums)'))
    assert.ok(testPrompt.includes('nabla_build_test'))
    assert.ok(!testPrompt.includes('nabla_build_evals'))
    assert.ok(buildAssistedCreatePrompt('eval', '', { evalId: 'ledger_sums' }).includes('Eval ledger_sums (ledger_sums)'))
    // From an agent's page, when a newer model is out, the draft names the agent and both models.
    const upgradePrompt = buildAssistedCreatePrompt('eval', '', { agentId: 'fixer', agentName: 'Bug\nFixer', from: 'Opus 8', to: 'Opus 9', model: 'opus-9' })
    assert.match(upgradePrompt, /my agent Bug Fixer \(fixer\) on Opus 9 before I move it from Opus 8\./)
    assert.match(upgradePrompt, /build_tests.*nabla_build_test.*the model opus-9\.$/)
  })

  it('tracks opener registration, notifies subscribers, and surfaces plain failures', async () => {
    assert.equal(isAssistedCreateAvailable(), false)
    const unavailable = await openAssistedCreateInChat('routine', 'Weekday check')
    assert.equal(unavailable.ok, false)
    assert.equal(unavailable.reason, 'unavailable')

    let events = 0
    const unsub = subscribeAssistedCreate(() => { events += 1 })
    const received = []
    const unregister = registerAssistedCreateOpener(async (draft) => {
      received.push(draft)
      if (draft.kind === 'project') return { ok: false, reason: 'no_project' }
      if (draft.kind === 'skill') throw new Error('boom')
      return { ok: true, draftId: 'draft-1' }
    })

    try {
      assert.equal(isAssistedCreateAvailable(), true)
      assert.equal(events, 1)

      const ok = await openAssistedCreateInChat('team', 'Docs review')
      assert.equal(ok.ok, true)
      assert.equal(ok.draftId, 'draft-1')
      assert.equal(received.length, 1)
      assert.equal(received[0].kind, 'team')
      assert.ok(received[0].prompt.includes('Docs review'))

      const noProject = await openAssistedCreateInChat('project', 'My repo')
      assert.equal(noProject.ok, false)
      assert.equal(noProject.reason, 'no_project')
      assert.equal(noProject.title, 'Add a project first')

      const failed = await openAssistedCreateInChat('skill', 'Check tests')
      assert.equal(failed.ok, false)
      assert.equal(failed.reason, 'failed')
    } finally {
      unregister()
      unsub()
    }
    assert.equal(isAssistedCreateAvailable(), false)
    assert.equal(events, 2)
  })
})

describe('prompt-draft openRequest + openRequestAction', () => {
  it('validates multiline prompt drafts and rejects empty, control-char, or oversized text', () => {
    const now = 1_700_000_000_000
    const good = openRequestAction(
      { kind: 'prompt-draft', prompt: '  Line 1\r\nLine 2  ', draftKind: 'team', at: now },
      now,
    )
    assert.deepEqual(good, { kind: 'prompt-draft', prompt: 'Line 1\nLine 2', draftKind: 'team' })

    // The folder a prompt is about goes along; one that is no line of text is left out, not the prompt
    const { request } = requestOpenPromptDraft({ prompt: 'About this report:', folder: ' C:\\work\\shop ' }, now)
    assert.deepEqual(openRequestAction(request, now), { kind: 'prompt-draft', prompt: 'About this report:', folder: 'C:\\work\\shop' })
    assert.deepEqual(openRequestAction({ kind: 'prompt-draft', prompt: 'Hi', folder: 'a\nb', at: now }, now), { kind: 'prompt-draft', prompt: 'Hi' })
    cancelOpenRequest(request)

    assert.equal(openRequestAction({ kind: 'prompt-draft', prompt: '   ', at: now }, now), null)
    assert.equal(openRequestAction({ kind: 'prompt-draft', prompt: 'bad\x07bell', at: now }, now), null)
    assert.equal(openRequestAction({ kind: 'prompt-draft', prompt: 'a'.repeat(MAX_PROMPT_DRAFT_LENGTH + 1), at: now }, now), null)
    assert.equal(
      openRequestAction({ kind: 'prompt-draft', prompt: 'stale', at: now - 130_000 }, now),
      null,
    )
  })

  it('tracks in-flight prompt-draft lifecycle, settlement, and cancellation', async () => {
    const first = requestOpenPromptDraft({ kind: 'routine', prompt: 'Make a weekday routine' })
    assert.equal(openRequestSignal(first.request).aborted, false)

    // A newer request aborts the previous prompt-draft cleanly.
    const second = requestOpenPromptDraft({ kind: 'team', prompt: 'Make a review team' })
    assert.equal(openRequestSignal(first.request).aborted, true)
    assert.deepEqual(await first.done, { ok: false, reason: 'cancelled' })

    // Settling succeeds cleanly.
    settleOpenRequest(second.request, { ok: true, draftId: 'draft-team' })
    assert.deepEqual(await second.done, { ok: true, draftId: 'draft-team' })

    // cancelActiveBuildRequest cancels pending prompt drafts too.
    const third = requestOpenPromptDraft({ kind: 'skill', prompt: 'Make a check skill' })
    cancelActiveBuildRequest('chat_unavailable')
    assert.equal(openRequestSignal(third.request).aborted, true)
    assert.deepEqual(await third.done, { ok: false, reason: 'chat_unavailable' })

    const fourth = requestOpenPromptDraft({ kind: 'agent', prompt: 'Make a reviewer' })
    cancelOpenRequest(fourth.request, 'cancelled')
    assert.deepEqual(await fourth.done, { ok: false, reason: 'cancelled' })
  })
})
