// 본인의 다른 컴퓨터에 있는 에이전트와 팀의 얼굴(D888 · D919 · D927) - 방 · Tasks · Routines · Inbox · Agent Hub 가 한 기억(`lastSeen`, `computer:<id>:agent-hub`)을 함께 쓴다.
//   · 이 PC 의 로스터와 사진은 보지 않는다. id 가 같아도 다른 에이전트일 수 있다.
//   · 화면은 얼굴을 기다리지 않는다. 아직 모르거나 꺼져 있거나 옛 판이면 조용한 표지이고, 다시 읽지 못하면 앞의 얼굴을 둔다.
//   · 컴퓨터마다 한 번 읽고, 줄마다 읽거나 되풀이해 읽지 않는다. 로그아웃 · 계정 전환 · 승인 상실 때 함께 잊는다.
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { computerApi } from '../../api.js'
import { computerHubKey, hubFaces, normalizeRemoteHub } from '../../lib/hubFaces.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { needsConnecting } from '../../lib/ownComputer.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'

const EVERY_MS = 5 * 60_000
const EMPTY_MAP = Object.freeze(new Map())
const UNKNOWN = Object.freeze({ agents: EMPTY_MAP, pictures: EMPTY_MAP, teams: EMPTY_MAP, teamsById: EMPTY_MAP, teamNames: EMPTY_MAP })

const attempted = new Map()          // deviceId → 마지막 시도 시각(실패한 컴퓨터를 되풀이해 묻지 않는다)
const teamNamesByDevice = new Map()  // deviceId → Map(teamId → teamName)
const snapshots = new Map()          // deviceId → { hub, names, faces }
const nameListeners = new Map()      // deviceId → Set<fn>

function emitDevice(deviceId) {
  const set = nameListeners.get(deviceId)
  if (!set) return
  for (const fn of [...set]) fn()
}

function clearDevice(deviceId) {
  if (!deviceId) return
  attempted.delete(deviceId)
  teamNamesByDevice.delete(deviceId)
  snapshots.delete(deviceId)
  emitDevice(deviceId)
}

function clearAll() {
  attempted.clear()
  teamNamesByDevice.clear()
  snapshots.clear()
  for (const id of [...nameListeners.keys()]) emitDevice(id)
}

onForgetLastSeen((ev) => {
  if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'remote')) {
    clearAll()
  } else if (ev.type === 'scope' && ev.scope?.startsWith('computer:')) {
    clearDevice(ev.scope.slice('computer:'.length))
  } else if (ev.type === 'key' && ev.key?.startsWith('computer:') && ev.key.endsWith(':agent-hub')) {
    clearDevice(ev.key.slice('computer:'.length, -':agent-hub'.length))
  }
})

/** Routines · 루틴 설정 요청에서 알게 된 팀 `id → name` 을 메모리에 얹는다(Inbox 목록 줄이 같은 팀 얼굴을 찾게 한다). */
export function rememberRemoteTeamNames(deviceId, teams) {
  if (!deviceId || !Array.isArray(teams) || !teams.length) return
  const prev = teamNamesByDevice.get(deviceId)
  let next = null
  for (const row of teams) {
    const id = typeof row?.meta?.id === 'string' ? row.meta.id : typeof row?.id === 'string' ? row.id : ''
    const name = typeof row?.meta?.name === 'string' ? row.meta.name.trim() : typeof row?.name === 'string' ? row.name.trim() : ''
    if (!id || !name || prev?.get(id) === name) continue
    if (!next) next = new Map(prev || [])
    next.set(id, name)
  }
  if (!next) return
  teamNamesByDevice.set(deviceId, next)
  emitDevice(deviceId)
}

function snapshotFor(deviceId) {
  if (!deviceId) return UNKNOWN
  const hub = lastSeen.peek(computerHubKey(deviceId)) || null
  const names = teamNamesByDevice.get(deviceId) || EMPTY_MAP
  if (!hub && names === EMPTY_MAP) return UNKNOWN
  const prev = snapshots.get(deviceId)
  if (prev && prev.hub === hub && prev.names === names) return prev.faces
  const base = hub ? hubFaces(hub) : UNKNOWN
  const faces = Object.freeze({
    agents: base.agents,
    pictures: base.pictures,
    teams: base.teams,
    teamsById: base.teamsById,
    teamNames: names,
  })
  snapshots.set(deviceId, { hub, names, faces })
  return faces
}

async function read(deviceId) {
  const key = computerHubKey(deviceId)
  if (!key) return
  const now = Date.now()
  if (now - (attempted.get(deviceId) ?? -Infinity) < EVERY_MS) return
  if (lastSeen.has(key) && now - lastSeen.updatedAt(key) < EVERY_MS) {
    attempted.set(deviceId, lastSeen.updatedAt(key))
    return
  }
  attempted.set(deviceId, now)
  try {
    await lastSeen.read(key, async () => normalizeRemoteHub(await computerApi(deviceId).agentHub()), {
      scopes: ['remote', `computer:${deviceId}`],
      maxAgeMs: EVERY_MS,
      shouldDrop: (error) => (needsConnecting(error?.code) ? `computer:${deviceId}` : false),
    })
  } catch { /* 닿지 못하는 까닭은 화면이 말한다 */ }
}

export function forgetFacesThere() {
  clearAll()
  for (const key of lastSeen.keys()) {
    if (key.startsWith('computer:') && key.endsWith(':agent-hub')) lastSeen.forgetKey(key)
  }
}

/** 그 컴퓨터의 얼굴 `{agents, pictures, teams, teamsById, teamNames}`(hubFaces.js). `deviceId` 가 없으면 이 PC 라 묻지 않는다. `active` 는 화면이 보이고 그 컴퓨터에 닿는 동안이다 */
export function useFacesThere(deviceId, active) {
  useEffect(() => (deviceId && active ? pollWhileVisible(() => read(deviceId), EVERY_MS) : undefined), [deviceId, active])
  const subscribe = useCallback((fn) => {
    if (!deviceId) return () => {}
    const offHub = lastSeen.subscribe(computerHubKey(deviceId), fn)
    let set = nameListeners.get(deviceId)
    if (!set) {
      set = new Set()
      nameListeners.set(deviceId, set)
    }
    set.add(fn)
    return () => {
      offHub()
      set.delete(fn)
      if (!set.size) nameListeners.delete(deviceId)
    }
  }, [deviceId])
  const faces = () => snapshotFor(deviceId)
  return useSyncExternalStore(subscribe, faces, faces)
}
