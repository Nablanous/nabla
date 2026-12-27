'use strict'
// 절전 방지는 설치본이 일하는 동안에만 잡는다. 화면은 Running · Waiting 세션의 합성값 하나를 보내고,
// 네이티브 차단기의 소유권과 수명은 셸에 둔다. 화면을 끄는 일은 막지 않는다.
const CHANNELS = Object.freeze({
  get: 'keep-awake:get',
  enabled: 'keep-awake:enabled',
  working: 'keep-awake:working',
  state: 'keep-awake:state',
})

function requireBoolean(value, field) {
  if (typeof value !== 'boolean') throw new TypeError(`${field} must be a boolean`)
  return value
}

function createKeepAwake({ powerSaveBlocker, supported = false, readEnabled = () => true, writeEnabled = () => {}, onState = () => {} }) {
  const available = supported === true
  let enabled = available ? readEnabled() !== false : true
  let working = false
  let blockerId = null
  let disposed = false

  const getState = () => ({ supported: available, enabled, active: blockerId !== null })

  function reconcile() {
    const needed = available && enabled && working && !disposed
    if (needed && blockerId === null) {
      blockerId = powerSaveBlocker.start('prevent-app-suspension')
    } else if (!needed && blockerId !== null) {
      powerSaveBlocker.stop(blockerId)
      blockerId = null
    }
  }

  function changed(before) {
    reconcile()
    const state = getState()
    if (before.enabled !== state.enabled || before.active !== state.active) onState(state)
    return state
  }

  function setEnabled(value) {
    requireBoolean(value, 'enabled')
    const before = getState()
    if (available && !disposed && value !== enabled) {
      writeEnabled(value)                          // 저장하지 못하면 화면에도 바뀐 것으로 보이지 않는다
      enabled = value
    }
    return changed(before)
  }

  function setWorking(value) {
    requireBoolean(value, 'working')
    const before = getState()
    working = !disposed && value
    return changed(before)
  }

  function reset() {
    return setWorking(false)
  }

  function dispose() {
    disposed = true
    return reset()
  }

  return { getState, setEnabled, setWorking, reset, dispose }
}

// 앱의 최상위 문서만 이 IPC 를 쓴다. 웹 칸과 하위 프레임에는 제어권이 없다.
function createKeepAwakeBridge({ ipcMain, isAppSender, pushState = () => {}, canWork = () => true, ...options }) {
  const controller = createKeepAwake({ ...options, onState: (state) => pushState(CHANNELS.state, state) })
  const guard = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  const booleanField = (payload, field) => {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) || Object.keys(payload).length !== 1 || !Object.hasOwn(payload, field)) {
      throw new TypeError(`Expected only ${field}`)
    }
    return requireBoolean(payload[field], field)
  }
  ipcMain.handle(CHANNELS.get, guard((payload) => {
    if (payload !== undefined) throw new TypeError('No payload is expected')
    return controller.getState()
  }))
  ipcMain.handle(CHANNELS.enabled, guard((payload) => controller.setEnabled(booleanField(payload, 'enabled'))))
  ipcMain.handle(CHANNELS.working, guard((payload) => {
    const working = booleanField(payload, 'working')
    return controller.setWorking(working && canWork())
  }))
  return controller
}

module.exports = { CHANNELS, createKeepAwake, createKeepAwakeBridge }
