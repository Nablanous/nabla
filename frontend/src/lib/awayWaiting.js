// 본인의 다른 컴퓨터의 Inbox 기다림(D919) - App 의 레일 수(60초)와 Inbox 목록(15초)이 저장소 하나를 함께 쓴다.
import { useEffect, useSyncExternalStore } from 'react'
import { computerApi } from '../api.js'
import { useConnectHosts } from './connectHosts.js'
import { onPageShown, pageHidden } from './visiblePoll.js'
import {
  AWAY_WAITING_FAST_MS,
  AWAY_WAITING_SLOW_MS,
  EMPTY_AWAY_WAITING,
  awayOthersSummary,
  createAwayWaitingStore,
} from './awayWaitingCore.js'

export { AWAY_WAITING_FAST_MS, AWAY_WAITING_SLOW_MS, awayOthersSummary, createAwayWaitingStore }

const store = createAwayWaitingStore({
  fetchWaiting: (deviceId) => computerApi(deviceId).cards.waiting(),
  isHidden: pageHidden,
  onVisibilityChange: onPageShown,
})

const emptySnapshot = () => EMPTY_AWAY_WAITING
const countSnapshot = () => store.snapshot().count
const zeroCount = () => 0

/** 다른 컴퓨터의 기다림을 지금 다시 읽는다. `deviceId` 가 없으면 연결된 모든 컴퓨터를 읽는다. */
export const refreshAwayWaiting = (deviceId = null) => store.refresh(deviceId)

/** 답한 루틴 설정 요청을 목록과 수에서 바로 내리고 그 컴퓨터를 다시 읽는다. */
export const dropAwayRoutine = (deviceId, requestId) => store.dropRoutine(deviceId, requestId)

/** Inbox 화면이 쓰는 훅 - `active` 인 동안 15초마다, 그 밖에는 60초마다 읽는다. */
export function useAwayWaiting({ active = false, enabled = true } = {}) {
  const connect = useConnectHosts(enabled)
  useEffect(() => {
    store.syncHosts(enabled ? connect.hosts : [])
  }, [enabled, connect.hosts])
  useEffect(() => (enabled ? store.enter({ inbox: active }) : undefined), [enabled, active])
  const snap = useSyncExternalStore(store.subscribe, enabled ? store.snapshot : emptySnapshot, emptySnapshot)
  return { ...snap, refresh: refreshAwayWaiting, dropRoutine: dropAwayRoutine }
}

/** 레일의 Inbox 수에 더하는 다른 컴퓨터의 기다림 수 - 창이 보이는 동안 60초마다 읽고 수가 그대로면 다시 그리지 않는다. */
export function useAwayWaitingCount(enabled = true) {
  const connect = useConnectHosts(enabled)
  useEffect(() => {
    store.syncHosts(enabled ? connect.hosts : [])
  }, [enabled, connect.hosts])
  useEffect(() => (enabled ? store.enter({ inbox: false }) : undefined), [enabled])
  return useSyncExternalStore(store.subscribe, enabled ? countSnapshot : zeroCount, zeroCount)
}
