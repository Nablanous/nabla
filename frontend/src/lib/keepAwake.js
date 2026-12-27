// 절전 방지의 상태는 셸이 쥔다. Settings 와 사이드바는 같은 스냅숏을 읽고, 앱의 구독 한 자리만 활동을 셸에 보낸다.
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { useKeepAwakeActivity } from './liveData.js'

const bridge = () => typeof window !== 'undefined' ? window.nabla?.desktop?.keepAwake : null
const store = { state: null, bound: false, seq: 0, listeners: new Set() }

function emit(state) {
  if (!state || typeof state.supported !== 'boolean' || typeof state.enabled !== 'boolean' || typeof state.active !== 'boolean') return
  if (store.state?.supported === state.supported && store.state.enabled === state.enabled && store.state.active === state.active) return
  store.state = { supported: state.supported, enabled: state.enabled, active: state.active }
  for (const listener of store.listeners) listener()
}

function call(method, value) {
  const target = bridge()
  if (!target || typeof target[method] !== 'function') return Promise.resolve(null)
  const seq = ++store.seq
  return Promise.resolve().then(() => target[method](value)).then((state) => {
    // 셸의 밀기나 뒤에 보낸 요청보다 늦은 응답은 최신 상태를 되돌리지 않는다.
    if (seq === store.seq) emit(state)
    return state
  })
}

function subscribe(listener) {
  store.listeners.add(listener)
  const target = bridge()
  if (target && !store.bound) {
    store.bound = true
    target.onState((state) => { store.seq += 1; emit(state) })
    call('getState').catch(() => {})
  }
  return () => store.listeners.delete(listener)
}

export function useKeepAwake() {
  return useSyncExternalStore(subscribe, () => store.state, () => null)
}

export const setKeepAwakeEnabled = (enabled) => call('setEnabled', enabled)

// App 에서 한 번만 부른다. 같은 공용 활동 주기에서 최소화된 창도 읽으며, 웹이나 개발 셸은 추가 읽기가 없다.
export function useKeepAwakeController() {
  const state = useKeepAwake()
  const supported = state?.supported === true
  const watching = supported && state.enabled
  const working = useKeepAwakeActivity(watching)
  useEffect(() => {
    if (supported) call('setWorking', watching && working).catch(() => {})
  }, [supported, watching, working])
  useEffect(() => () => { call('setWorking', false).catch(() => {}) }, [])
  // Power 스위치를 Chat 엔진에 비춘다(D672, 포크 계약 4.8 의 `keepAwake`) - 엔진이 그 값을 자기 `keepAwakeWhileAgentsWork` 로 옮겨 스위치가 하나다.
  // 셸이 스위치를 쥔 판(데스크톱)에서만, 처음과 바뀔 때 한 번 보낸다. 못 보내도 다음에 바뀔 때 다시 보낸다 - 엔진은 그때까지 제 값을 둔다
  const enabled = supported ? state.enabled === true : null
  useEffect(() => {
    if (enabled !== null) api.engine.setKeepAwake(enabled).catch(() => {})
  }, [enabled])
}
