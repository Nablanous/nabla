// 본인의 다른 컴퓨터에 있는 에이전트와 팀의 얼굴(D888) - 그 컴퓨터의 방과 공유 세션이 한 벌을 함께 쓴다. 정본은 그 컴퓨터의 Agent Hub 목록이다.
//   · 이 PC 의 로스터와 사진은 보지 않는다. id 가 같아도 다른 에이전트일 수 있다.
//   · 방은 얼굴을 기다리지 않는다. 아직 모르면 하네스의 로고이고, 다시 읽지 못하면 앞의 얼굴이다.
//   · 이 창에만 두고, 로그아웃하거나 계정이 바뀌면 잊는다(useOwnPlaces.js).
import { useEffect, useSyncExternalStore } from 'react'
import { computerApi } from '../../api.js'
import { hubFaces } from '../../lib/hubFaces.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'

const EVERY_MS = 5 * 60_000
const UNKNOWN = Object.freeze({ agents: new Map(), pictures: new Map(), teams: new Map() })

let known = new Map()             // deviceId → { at, faces }
let generation = 0
const pending = new Map()
const listeners = new Set()
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const publish = (next) => { known = next; for (const fn of listeners) fn() }

async function read(deviceId) {
  const from = generation
  if (pending.get(deviceId) === from || Date.now() - (known.get(deviceId)?.at ?? -Infinity) < EVERY_MS) return
  pending.set(deviceId, from)
  try {
    const hub = await computerApi(deviceId).agentHub()
    if (from !== generation || !Array.isArray(hub?.agents) || !Array.isArray(hub.teams)) return
    publish(new Map(known).set(deviceId, { at: Date.now(), faces: hubFaces(hub) }))
  } catch { /* 닿지 못하는 까닭은 방이 말한다 */ } finally {
    if (pending.get(deviceId) === from) pending.delete(deviceId)
  }
}

export function forgetFacesThere() {
  generation += 1
  if (known.size) publish(new Map())
}

/** 그 컴퓨터의 얼굴 `{agents, pictures, teams}`(hubFaces.js). `deviceId` 가 없으면 이 PC 의 방이라 묻지 않는다. `active` 는 화면이 보이고 그 컴퓨터에 닿는 동안이다 */
export function useFacesThere(deviceId, active) {
  useEffect(() => (deviceId && active ? pollWhileVisible(() => read(deviceId), EVERY_MS) : undefined), [deviceId, active])
  const faces = () => known.get(deviceId)?.faces || UNKNOWN
  return useSyncExternalStore(subscribe, faces, faces)
}
