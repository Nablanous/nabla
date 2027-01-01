// 사이드바 업데이트 카드와 계정 메뉴 표시의 판정(D489 · D576) - 셸이 미는 상태 하나를 화면의 말로 옮기는 순수 모듈 `frontend/src/lib/updateStatus.js` 를 node 로
// 잰다(React 도 브리지도 부르지 않는 모듈이라 `frontend/node_modules` 없이 돈다). 셸 쪽 전이는 `updater.test.mjs` · `update-flow.test.mjs` 가 잰다.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { test } from 'node:test'

import { UNREACHABLE, justUpdatedInfo, restingCount, restingText, updateBanner, updateDot, updateLine, updateNotes, updateShown, updateTag } from '../../frontend/src/lib/updateStatus.js'
import { updateGlyph, updateStatusText } from '../../frontend/src/lib/railStatus.js'

const status = (over) => ({ status: 'idle', current: '0.3.0', offered: null, progress: null, error: null, checkedAt: null, failedAt: null,
  disabled: false, restart: false, held: null, ...over })
const UPDATE = { label: 'Update and restart', kind: 'update' }
const REVIEW = { label: 'Review and restart', kind: 'review' }

test('the card exists only when there is an update to act on, and never in development builds or without a shell', () => {
  assert.equal(updateBanner(null), null)                                               // 브리지가 없는 웹 - 상태가 null
  assert.equal(updateBanner(status({ status: 'available', offered: '0.3.1', disabled: true })), null)
  for (const s of [status({}), status({ status: 'checking' }), status({ status: 'not-available' }),
    status({ status: 'error', error: 'sha512 checksum mismatch' })]) {
    assert.equal(updateBanner(s), null, s.status)                                      // 받을 판을 모르면 카드도 없다
  }
  for (const s of [status({ status: 'available', offered: '0.3.1' }), status({ status: 'downloading', offered: '0.3.1', progress: 3 }),
    status({ status: 'downloaded', offered: '0.3.1', progress: 100 }), status({ status: 'error', offered: '0.3.1', error: 'cut' }),
    status({ status: 'checking', offered: '0.3.1' })]) {
    assert.notEqual(updateBanner(s), null, s.status)
  }
})

test('a found update says Update available and offers Update and restart', () => {
  const card = updateBanner(status({ status: 'available', offered: '0.3.1' }))
  assert.deepEqual(card, { tone: 'info', title: 'Update available', detail: 'Nabla 0.3.1 · you have 0.3.0.', progress: null,
    restarting: false, action: UPDATE })
})

// 스스로 설치하지 않는 앱(서명 전의 맥 앱, D832) - 재시작하겠다고 약속하지 않는다. 요청은 같고(`update`) 셸이 내려받는 쪽을 연다
test('an app that cannot install by itself offers Download instead of a restart', () => {
  for (const s of ['available', 'checking']) {
    const card = updateBanner(status({ status: s, offered: '0.3.1', page: true }))
    assert.deepEqual([card.title, card.action], ['Update available', { label: 'Download', kind: 'update' }], s)
  }
})

test('a background check does not make the card blink: the version seen before stays offered while it runs', () => {
  const during = updateBanner(status({ status: 'checking', offered: '0.3.1' }))
  assert.deepEqual(during, updateBanner(status({ status: 'available', offered: '0.3.1' })))
  assert.equal(updateBanner(status({ status: 'checking', offered: null })), null)      // 처음 보는 확인에는 보일 것이 없다
  assert.equal(updateShown(status({ status: 'checking', offered: '0.3.1' })), true)
  assert.equal(updateDot(status({ status: 'checking', offered: '0.3.1' })), true)
  assert.equal(updateTag(status({ status: 'checking', offered: '0.3.1' })), '0.3.1')
})

test('while downloading the card shows progress, and a restart request replaces the button with the promise', () => {
  const plain = updateBanner(status({ status: 'downloading', offered: '0.3.1', progress: 42 }))
  assert.equal(plain.title, 'Downloading Nabla 0.3.1')
  assert.equal(plain.progress, 42)
  assert.equal(plain.detail, 'You can keep working.')
  assert.deepEqual(plain.action, UPDATE)                       // 창의 Download 로 받는 중이어도 카드에서 "받고 재시작" 으로 바꿀 수 있다
  const asked = updateBanner(status({ status: 'downloading', offered: '0.3.1', progress: 42, restart: true }))
  assert.equal(asked.title, 'Downloading Nabla 0.3.1')
  assert.equal(asked.detail, 'Nabla restarts when the download finishes.')
  assert.equal(asked.action, null)                             // 한 번 눌렀다 - 다시 누를 단추가 없다
  assert.equal(updateBanner(status({ status: 'downloading', offered: '0.3.1', progress: null })).progress, 0)
})

test('a downloaded update is ready, then restarting, and a held or cancelled install asks to be reviewed', () => {
  const ready = updateBanner(status({ status: 'downloaded', offered: '0.3.1', progress: 100 }))
  assert.deepEqual([ready.title, ready.detail, ready.action], ['Update ready', 'Nabla 0.3.1 is downloaded.', UPDATE])
  const restarting = updateBanner(status({ status: 'downloaded', offered: '0.3.1', progress: 100, restart: true }))
  assert.deepEqual([restarting.title, restarting.restarting, restarting.action], ['Restarting Nabla', true, null])
  assert.equal(restarting.detail, 'Closing to install Nabla 0.3.1…')
  const held = updateBanner(status({ status: 'downloaded', offered: '0.3.1', progress: 100, held: { runs: 1, terminals: 2 } }))
  assert.deepEqual([held.title, held.tone, held.action], ['Update ready', 'warn', REVIEW])
  assert.equal(held.detail, '1 run in progress and 2 terminals open. Review what will stop before restarting.')
  const cancelled = updateBanner(status({ status: 'downloaded', offered: '0.3.1', progress: 100, error: 'The running work did not stop.' }))
  assert.deepEqual([cancelled.detail, cancelled.action], ['The running work did not stop.', REVIEW])
})

test('a hold names what is running in plain words, and a malformed count never breaks the card', () => {
  const detail = (held) => updateBanner(status({ status: 'downloaded', offered: '0.3.1', held })).detail
  assert.equal(detail({ runs: 1, terminals: 0 }), '1 run is in progress. Review what will stop before restarting.')
  assert.equal(detail({ runs: 3, terminals: 0 }), '3 runs are in progress. Review what will stop before restarting.')
  assert.equal(detail({ runs: 0, terminals: 1 }), '1 terminal is open. Review what will stop before restarting.')
  assert.equal(detail({ runs: 0, terminals: 4 }), '4 terminals are open. Review what will stop before restarting.')
  assert.equal(detail({ runs: 2, terminals: 1 }), '2 runs in progress and 1 terminal open. Review what will stop before restarting.')
  assert.equal(detail({ runs: 0, terminals: 0, engine: 1, unchecked: 0 }), '1 chat reply is in progress. Review what will stop before restarting.')
  assert.equal(detail({ runs: 1, terminals: 2, engine: 3 }), '1 run in progress, 2 terminals open and 3 chat replies in progress. Review what will stop before restarting.')
  assert.equal(detail({ runs: 'x', terminals: null }), 'Something is still running. Review what will stop before restarting.')
})

test('a failed download shows the reason and Try again, which asks for the same one-click update', () => {
  const card = updateBanner(status({ status: 'error', offered: '0.3.1', error: 'The download stalled. Try again.' }))
  assert.deepEqual(card, { tone: 'err', title: 'Update failed', detail: 'The download stalled. Try again.', progress: null,
    restarting: false, action: { label: 'Try again', kind: 'update' } })
  assert.equal(updateBanner(status({ status: 'error', offered: '0.3.1', error: null })).detail, 'The update failed.')
})

test('the card, the account dot, the Update item and the Settings line agree with each other', () => {
  const statuses = ['idle', 'checking', 'available', 'not-available', 'downloading', 'downloaded', 'error']
  for (const state of statuses) for (const offered of [null, '0.3.1']) for (const restart of [false, true]) {
    for (const held of [null, { runs: 1, terminals: 0 }]) for (const resting of [null, { waiting: 2 }]) {
      for (const error of [null, 'boom']) for (const disabled of [false, true]) {
        const s = status({ status: state, offered, restart, held, resting, error, disabled, progress: state === 'downloading' ? 10 : null })
        const card = updateBanner(s)
        const shown = updateShown(s)
        const label = JSON.stringify({ state, offered, restart, held, resting, error, disabled })
        assert.equal(card !== null, shown, label)                                          // 카드와 Update 항목은 같은 때 보인다
        if (updateDot(s)) assert.ok(shown, label)                                          // 점은 보일 때의 부분집합이다
        assert.equal(typeof updateLine(s), 'string', label)
        if (!card) continue
        assert.ok(card.title && card.detail, label)
        assert.ok(['info', 'warn', 'err'].includes(card.tone), label)
        assert.ok(card.progress === null || (card.progress >= 0 && card.progress <= 100), label)
        if (card.action === null) assert.ok(s.restart, `only a pending request has no button: ${label}`)
        if (card.restarting && !card.resting) assert.equal(card.action, null, label)
      }
    }
  }
})

test('the account menu and Settings words follow the same request', () => {
  const asked = status({ status: 'downloading', offered: '0.3.1', progress: 7, restart: true })
  assert.equal(updateLine(asked), 'Downloading Nabla 0.3.1 · 7% · restarts when it finishes')
  assert.equal(updateLine(status({ status: 'downloading', offered: '0.3.1', progress: 7 })), 'Downloading Nabla 0.3.1 · 7%')
  assert.equal(updateLine(status({ status: 'downloaded', offered: '0.3.1', restart: true })), 'Restarting Nabla to install 0.3.1')
  assert.equal(updateLine(status({ status: 'downloaded', offered: '0.3.1' })), 'Nabla 0.3.1 is ready to install')
  assert.equal(updateTag(asked), '7%')
  assert.equal(updateLine(null), 'Update status unknown')
  assert.equal(updateLine(status({ disabled: true })), 'Updates are off in development builds')
})

test('the offline sentence is the one the shell writes', () => {
  const shell = fs.readFileSync(new URL('../src/updater.js', import.meta.url), 'utf8')
  const offline = /const OFFLINE = '([^']+)'/.exec(shell)
  assert.ok(offline, 'updater.js names its offline sentence')
  assert.equal(UNREACHABLE, offline[1])
})

test('updateNotes and justUpdatedInfo sanitize and shape release highlights for the UI', () => {
  assert.deepEqual(updateNotes(null), [])
  const s = status({ status: 'available', offered: '0.4.1', releaseNotes: [' First ', '', 42, 'Second', 'Third', 'Fourth'] })
  assert.deepEqual(updateNotes(s), ['First', 'Second', 'Third', 'Fourth'])
  assert.deepEqual(updateNotes(s, 3), ['First', 'Second', 'Third'])
  assert.deepEqual(updateNotes(s, 0), [])

  assert.equal(justUpdatedInfo(null), null)
  assert.equal(justUpdatedInfo(status({ justUpdated: null })), null)
  assert.equal(justUpdatedInfo(status({ disabled: true, justUpdated: { from: '0.4.0', to: '0.4.1', notes: ['x'] } })), null)
  assert.equal(justUpdatedInfo(status({ justUpdated: { from: '0.4.0', to: '   ', notes: ['x'] } })), null)
  assert.deepEqual(justUpdatedInfo(status({ justUpdated: { from: '0.4.0', to: '0.4.1', notes: [' Added notes ', '', null] } })),
    { from: '0.4.0', to: '0.4.1', notes: ['Added notes'] })
})

test('while chats are finishing a step the card says Finishing up with Restart now and Cancel and uses the restarting ring', () => {
  const two = status({ status: 'downloaded', offered: '0.4.0', progress: 100, restart: true, resting: { waiting: 2 } })
  const card = updateBanner(two)
  assert.deepEqual(card, {
    tone: 'info',
    title: 'Finishing up',
    detail: '2 chats are finishing a step. Nabla restarts after that, in 90 seconds at most.',
    progress: null,
    restarting: true,
    resting: { waiting: 2 },
    action: { label: 'Restart now', kind: 'restart-now' },
    secondaryAction: { label: 'Cancel', kind: 'cancel-restart' },
  })
  assert.deepEqual(updateGlyph(card), { mode: 'restarting', progress: null, tone: null })
  assert.equal(updateStatusText(card), '2 chats are finishing a step. Nabla restarts after that, in 90 seconds at most.')
  assert.equal(updateLine(two), 'Finishing up')

  // 하나일 때는 단수형이고, 대화창(restart: false)에서 시작한 설치에서도 같은 카드를 만든다
  const one = status({ status: 'downloaded', offered: '0.4.0', progress: 100, restart: false, resting: { waiting: 1 } })
  assert.equal(updateBanner(one).title, 'Finishing up')
  assert.equal(updateBanner(one).detail, '1 chat is finishing a step. Nabla restarts after that, in 90 seconds at most.')
  assert.equal(restingCount(one), 1)
  assert.equal(restingText(1), '1 chat is finishing a step. Nabla restarts after that, in 90 seconds at most.')

  // waiting 0 이나 옛 셸(resting 없음)은 평소와 같다
  const zero = status({ status: 'downloaded', offered: '0.4.0', progress: 100, restart: true, resting: { waiting: 0 } })
  assert.equal(updateBanner(zero).title, 'Restarting Nabla')
  const oldShell = { status: 'downloaded', current: '0.3.0', offered: '0.4.0', progress: 100, error: null, checkedAt: null, failedAt: null, disabled: false, restart: false, held: null }
  assert.equal(restingCount(oldShell), 0)
  assert.equal(updateBanner(oldShell).title, 'Update ready')
})
