import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

import { moveViewHost, pickActiveSlot, resolvePortalActive } from './sharedViewPortal.logic.js'

function fakeNode(name, { scrollTop = 0, scrollLeft = 0 } = {}) {
  const children = []
  const node = {
    name,
    parentNode: null,
    children,
    scrollTop,
    scrollLeft,
    isConnected: true,
    getRootNode() { return root },
    appendChild(child) {
      if (child.parentNode) {
        const idx = child.parentNode.children.indexOf(child)
        if (idx >= 0) child.parentNode.children.splice(idx, 1)
      }
      child.parentNode = this
      this.children.push(child)
      return child
    },
    contains(target) {
      if (target === this) return true
      return this.children.some((c) => c.contains(target))
    },
    querySelectorAll() {
      const out = []
      const walk = (n) => {
        for (const c of n.children) { out.push(c); walk(c) }
      }
      walk(this)
      return out
    },
  }
  return node
}
const root = { name: 'document' }

describe('sharedViewPortal (D927 Inbox/Tasks handover)', () => {
  it('picks active standalone slot while Chat is not ready, then hands over to active embedded slot', () => {
    const standalone = { id: 's1', embedded: false, active: true, seq: 1 }
    assert.equal(pickActiveSlot([standalone]), standalone)

    // Embedded slot mounts inactive while user is still on standalone Inbox: no jump.
    const embeddedInactive = { id: 's2', embedded: true, active: false, seq: 2 }
    assert.equal(pickActiveSlot([standalone, embeddedInactive]), standalone)

    // User opens Inbox inside Chat once Chat is ready: embedded slot wins.
    const standaloneHidden = { id: 's1', embedded: false, active: false, seq: 1 }
    const embeddedActive = { id: 's2', embedded: true, active: true, seq: 3 }
    assert.equal(pickActiveSlot([standaloneHidden, embeddedActive]), embeddedActive)

    // Both hidden: most recently active slot holds the DOM host.
    const embeddedHidden = { id: 's2', embedded: true, active: false, seq: 3 }
    assert.equal(pickActiveSlot([standaloneHidden, embeddedHidden]), embeddedHidden)
  })

  it('keeps active true across the standalone-to-chat handover frame so view state is not reset', () => {
    const gapState = { everMounted: true, embedded: false, active: false }
    assert.equal(resolvePortalActive(gapState, true), true)
    assert.equal(resolvePortalActive(gapState, false), false)
    assert.equal(resolvePortalActive({ everMounted: false, embedded: false, active: false }, true), false)
  })

  it('reparents DOM host with appendChild fallback while preserving focus, selection, and scroll', () => {
    const standaloneSlot = fakeNode('standalone-slot')
    const chatSlot = fakeNode('chat-slot')
    const host = fakeNode('host')
    const scroller = fakeNode('scroller', { scrollTop: 240, scrollLeft: 12 })
    let focused = false
    let selectionSet = null
    const input = Object.assign(fakeNode('input'), {
      selectionStart: 4,
      selectionEnd: 9,
      selectionDirection: 'forward',
      focus() { focused = true; doc.activeElement = input },
      setSelectionRange(start, end, direction) { selectionSet = { start, end, direction } },
    })
    host.appendChild(scroller)
    scroller.appendChild(input)
    standaloneSlot.appendChild(host)

    // Simulate appendChild clearing focus & resetting scroll like real browsers do.
    const origAppend = chatSlot.appendChild.bind(chatSlot)
    chatSlot.appendChild = (child) => {
      doc.activeElement = null
      scroller.scrollTop = 0
      scroller.scrollLeft = 0
      return origAppend(child)
    }

    const doc = { activeElement: input }
    assert.equal(moveViewHost(host, chatSlot, doc), true)
    assert.equal(host.parentNode, chatSlot)
    assert.equal(standaloneSlot.children.length, 0)
    assert.equal(scroller.scrollTop, 240)
    assert.equal(scroller.scrollLeft, 12)
    assert.equal(focused, true)
    assert.deepEqual(selectionSet, { start: 4, end: 9, direction: 'forward' })
  })

  it('uses atomic moveBefore when supported by target container', () => {
    const standaloneSlot = fakeNode('standalone-slot')
    const chatSlot = fakeNode('chat-slot')
    const host = fakeNode('host')
    standaloneSlot.appendChild(host)

    let moveBeforeCalled = 0
    chatSlot.moveBefore = (child, before) => {
      moveBeforeCalled += 1
      assert.equal(before, null)
      chatSlot.appendChild(child)
    }

    assert.equal(moveViewHost(host, chatSlot, { activeElement: null }), true)
    assert.equal(moveBeforeCalled, 1)
    assert.equal(host.parentNode, chatSlot)
    // Repeating on same parent is a no-op.
    assert.equal(moveViewHost(host, chatSlot, { activeElement: null }), false)
    assert.equal(moveBeforeCalled, 1)
  })
})
