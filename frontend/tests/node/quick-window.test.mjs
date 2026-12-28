// 작은 창(D841) - 셸이 연 문서인가, 다시 떴을 때 새 대화로 갈지 보던 대화를 이을지, 걸지 못한 키의 글, 본 창에 청하는 자리의 꼴.
import assert from 'node:assert/strict'
import test from 'node:test'
import { SECTION_IDS } from '../../src/components/settings/sections.js'
import { readOpenMessage } from '../../src/features/engine-chat/engineChat.js'
import { FRESH_AFTER_MS, heldKey, isQuickWindow, onReturn, quickShell } from '../../src/features/quick-window/quickWindow.js'

const AT_REST = { running: false }
const AT_WORK = { running: true }

test('only the address the desktop app opens is the quick window', () => {
  assert.equal(isQuickWindow('?window=quick'), true)
  assert.equal(isQuickWindow('?tab=chat&window=quick'), true)
  assert.equal(isQuickWindow('?window=main'), false)
  assert.equal(isQuickWindow(''), false)
  assert.equal(quickShell(), null)
})

test('a window left alone for long begins a new conversation, unless there is something to see', () => {
  const back = (awayMs, chat, leftRunning = false, unsent = false) => onReturn({ awayMs, chat, leftRunning, unsent })
  assert.equal(back(FRESH_AFTER_MS, AT_REST), 'new')
  assert.equal(back(FRESH_AFTER_MS - 1, AT_REST), 'focus')
  assert.equal(back(FRESH_AFTER_MS, AT_WORK), 'focus')            // 아직 일하는 중이다
  assert.equal(back(FRESH_AFTER_MS, AT_REST, true), 'focus')      // 그 사이 끝났다 - 답을 아직 못 봤다
  assert.equal(back(FRESH_AFTER_MS, AT_REST, false, true), 'focus') // 쓰다 만 글이 눈앞에서 사라지지 않는다
  assert.equal(back(FRESH_AFTER_MS, null), 'focus')               // 이미 새 대화다
})

test('a key another app holds is named as the person sees it', () => {
  const choices = [{ value: 'Control+Shift+Space', label: 'Ctrl+Shift+Space' }]
  assert.equal(heldKey({ shortcut: null, choices, taken: false }), '')
  assert.equal(heldKey({ shortcut: 'Control+Shift+Space', choices, taken: false }), '')
  assert.equal(heldKey({ shortcut: 'Control+Shift+Space', choices, taken: true }), 'Ctrl+Shift+Space')
  assert.equal(heldKey({ shortcut: null, choices, taken: false, refused: 'Control+Shift+Space' }), 'Ctrl+Shift+Space')
  assert.equal(heldKey(null), '')
})

test('a place the quick window asks for passes the main window’s check unchanged', () => {
  const asked = [
    { place: 'settings', section: 'connect' },
    { place: 'agents', agentId: 'codex' },
    { place: 'agents', agentId: 'codex', signIn: true },
    { place: 'agents', agentId: 'codex', signIn: true, environmentId: 'e-2' },
    { place: 'agents', agentId: 'codex', update: true },
    { place: 'workspace', action: 'create-project', source: 'github' },
    { place: 'usage' },
  ]
  for (const place of asked) {
    const checked = readOpenMessage({ ...place, type: 'nabla:open' }, SECTION_IDS)
    assert.deepEqual(checked, place)
    assert.deepEqual(readOpenMessage({ ...checked, type: 'nabla:open' }, SECTION_IDS), place)
  }
})
