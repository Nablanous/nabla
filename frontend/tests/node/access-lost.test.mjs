// Permission-loss & access-version contract unit tests (src/lib/accessLost.js).
import assert from 'node:assert/strict'
import test, { describe, beforeEach } from 'node:test'
import {
  ACCESS_LOST_EVENT,
  ACCESS_VERSION_EVENT,
  currentAccessVersion,
  isAccessLostError,
  isScopedAccessLost,
  notifyAccessLost,
  resetAccessVersion,
  trackAccessVersion,
} from '../../src/lib/accessLost.js'

describe('accessLost helpers', () => {
  beforeEach(() => {
    resetAccessVersion()
  })

  test('isAccessLostError distinguishes explicit access loss from transient errors', () => {
    assert.equal(isAccessLostError(null), false)
    assert.equal(isAccessLostError({ status: 500, message: 'boom' }), false)
    assert.equal(isAccessLostError({ status: 503, code: 'unavailable' }), false)
    assert.equal(isAccessLostError({ status: 403, code: 'forbidden' }), false)

    assert.equal(isAccessLostError({ status: 401 }), true)
    assert.equal(isAccessLostError({ status: 403, accessLost: true }), true)
    assert.equal(isAccessLostError({ status: 404, body: { access_lost: true } }), true)
    assert.equal(isAccessLostError({ status: 403, code: 'access_lost' }), true)
    assert.equal(isAccessLostError({ status: 403, code: 'viewer_only' }), true)
    assert.equal(isAccessLostError({ status: 403, code: 'role_reduced' }), true)
    assert.equal(isAccessLostError({ status: 403, body: { refused: 'not_a_member' } }), true)
  })

  test('isScopedAccessLost treats 403 and 404 on scoped routes as access loss but not 500/503', () => {
    assert.equal(isScopedAccessLost({ status: 403 }), true)
    assert.equal(isScopedAccessLost({ status: 404 }), true)
    assert.equal(isScopedAccessLost({ status: 401 }), true)
    assert.equal(isScopedAccessLost({ status: 503, code: 'unavailable' }), false)
    assert.equal(isScopedAccessLost({ status: 500 }), false)
    assert.equal(isScopedAccessLost(new Error('network down')), false)
  })

  test('trackAccessVersion records version and emits ACCESS_VERSION_EVENT on transitions', () => {
    const events = []
    const prevWindow = globalThis.window
    globalThis.window = {
      dispatchEvent(ev) {
        events.push(ev)
      },
    }
    try {
      assert.equal(currentAccessVersion(), '')
      assert.equal(trackAccessVersion('v1'), 'v1')
      assert.equal(currentAccessVersion(), 'v1')
      // Initial observation should not fire a transition event.
      assert.equal(events.length, 0)

      // Same version again does not emit.
      assert.equal(trackAccessVersion('v1'), 'v1')
      assert.equal(events.length, 0)

      // Version change emits ACCESS_VERSION_EVENT with previous and current.
      assert.equal(trackAccessVersion('v2'), 'v2')
      assert.equal(events.length, 1)
      assert.equal(events[0].type, ACCESS_VERSION_EVENT)
      assert.deepEqual(events[0].detail, { previous: 'v1', current: 'v2' })

      // notifyAccessLost emits ACCESS_LOST_EVENT with detail.
      notifyAccessLost({ scope: 'project', projectId: 'p1', reason: 'access_lost' })
      assert.equal(events.length, 2)
      assert.equal(events[1].type, ACCESS_LOST_EVENT)
      assert.deepEqual(events[1].detail, { scope: 'project', projectId: 'p1', reason: 'access_lost' })
    } finally {
      if (prevWindow === undefined) delete globalThis.window
      else globalThis.window = prevWindow
    }
  })
})
