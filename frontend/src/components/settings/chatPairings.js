// 기기 짝짓기의 상태(D684 · D725) - Settings › Computers 와 첫 실행 창이 같이 쓴다. 어느 쪽에서 이었든 같은 시계 · 같은 짝짓기 하나다.
import { onConnectSignOut } from '../../api.js'
import { isEnvironmentId } from '../../features/engine-chat/engineChat.js'
import { chatErrorReason } from './connectErrors.js'

// Open in Chat 이 Chat 에 넘길 PC 의 환경 id(D684). 꼴이 아니거나 이 PC 자신의 id 면 '' 라 단추를 내지 않는다 - 그 id 로는 Chat 이 다른 PC 를 열 수 없다
export const openableEnvironment = (environmentId, ownEnvironmentId) =>
  isEnvironmentId(environmentId) && environmentId !== ownEnvironmentId ? environmentId : ''

// 기기마다 Chat 짝짓기가 어디까지 왔는지(D684) - 화면 밖에 두어 Settings 를 다시 열어도 남는다. Open in Chat 은 짝짓기가 성공한 id 로만
// 연다 - 기기 목록의 id 는 Chat 이 그 PC 를 아는지 말해 주지 않는다. 기기 id → { request, via, status, at, environmentId?, detail? }
//   · via - 'connect'(Relay 연결) | 'code'(Direct 짝짓기 코드). status - 'connecting'(연결의 답을 기다린다) | 'pairing' | 'paired' | 'failed'
//   · `at` 과 끊기 · 지우기 · 로그아웃의 시각은 한 시계로 잰다 - 기기를 모른 채 떠난 코드 교환이 그 사이 일을 알아본다
export const chatPairings = (() => {
  let entries = {}
  let clock = 0
  let signedOutAt = 0
  const forgotten = new Map()   // 기기 id → 끊거나 지운 시각
  const listeners = new Set()
  const set = (next) => {
    entries = next
    for (const fn of [...listeners]) fn()
  }
  const remove = (deviceId) => {
    const { [deviceId]: removed, ...rest } = entries
    set(rest)
  }
  return {
    read: () => entries,
    subscribe(fn) {
      listeners.add(fn)
      return () => listeners.delete(fn)
    },
    now: () => clock,
    // 그 기기의 짝짓기를 연다. `since` 뒤에 그 기기를 끊었거나 지웠거나 로그아웃했거나 더 새 짝짓기가 열렸으면 열지 않고 null
    begin(deviceId, via, since = clock) {
      if (Math.max(signedOutAt, forgotten.get(deviceId) || 0, entries[deviceId]?.at || 0) > since) return null
      const request = {}
      set({ ...entries, [deviceId]: { request, via, status: 'connecting', at: ++clock } })
      return request
    },
    // 연결이 끝나 Chat 에 짝짓기를 보낸다 - 그 기기가 아직 이 요청을 기다릴 때만
    advance(deviceId, request) {
      const entry = entries[deviceId]
      if (!request || entry?.request !== request || entry.status !== 'connecting') return false
      set({ ...entries, [deviceId]: { ...entry, status: 'pairing' } })
      return true
    },
    // 그 기기가 아직 이 요청을 기다릴 때만 답을 남긴다 - 끊기 · 지우기 · 로그아웃 · 새 시도 뒤에 온 답은 버린다
    settle(deviceId, request, outcome) {
      const entry = entries[deviceId]
      if (entry?.request !== request || entry.status !== 'pairing') return false
      set({ ...entries, [deviceId]: { ...entry, ...outcome } })
      return true
    },
    // 연결하지 못하고 끝난 요청(실패 · 승인 대기 · 취소)을 걷는다. Chat 에 보낸 뒤의 짝짓기는 그대로 둔다
    drop(deviceId, request) {
      const entry = entries[deviceId]
      if (request && entry?.request === request && entry.status === 'connecting') remove(deviceId)
    },
    forget(deviceId) {
      forgotten.set(deviceId, ++clock)
      if (Object.hasOwn(entries, deviceId)) remove(deviceId)
    },
    // 로그아웃은 기다리던 짝짓기를 짝짓지 않은 채 끝내고 Relay 로 짝지은 것을 잊는다(그 연결은 끊긴다). 코드로 짝지은 Direct 연결과 실패는 남는다
    signOut() {
      signedOutAt = ++clock
      const next = {}
      for (const [id, entry] of Object.entries(entries)) {
        if (entry.status === 'failed' || (entry.status === 'paired' && entry.via === 'code')) next[id] = entry
        else if (entry.status === 'pairing') next[id] = { ...entry, status: 'failed', detail: chatErrorReason('signed_out') }
      }
      set(next)
    },
  }
})()

// 어느 자리의 로그아웃이든(이 화면 · Settings › Account · 계정 메뉴) 보내기 전에 듣는다 - 이 화면이 닫혀 있어도 그 앞에 떠난 연결 · 코드
// 교환의 늦은 답은 짝짓지 않는다
onConnectSignOut(() => chatPairings.signOut())

// 화면이 닫힌 뒤에 끝난 연결 · 짝짓기 - 그사이 다시 연 화면이 목록을 다시 읽어 그 PC 를 그린다
export const devicesChanged = new Set()
export const announceDevicesChanged = () => {
  for (const fn of [...devicesChanged]) fn()
}

// 이 모듈이 보내 답을 기다리는 짝짓기 - 환경 id → 수. 그 실패는 기기 줄 · Direct 줄이 알리므로 카드 줄(`onConnectResult`)은 다시 알리지 않는다
export const pairsSent = new Map()
export const hold = (counts, id) => counts.set(id, (counts.get(id) || 0) + 1)
export const release = (counts, id) => {
  const left = (counts.get(id) || 1) - 1
  if (left > 0) counts.set(id, left)
  else counts.delete(id)
}

// 기기 하나를 `chatPairings.begin` 이 연 요청으로 Chat 에 짝짓고 그 결과를 남긴다. `mine` 은 답이 아직 그 기기의 것이었는가 - 아니면 부른 쪽은
// 아무것도 알리지 않는다. 그 사이 끊기 · 지우기 · 로그아웃 · 취소 · 새 시도가 요청을 걷었으면 Chat 에 보내지도 않는다
export async function pairInChat(pairDevice, deviceId, request, details) {
  if (!chatPairings.advance(deviceId, request)) return { ok: false, mine: false }
  hold(pairsSent, details.environmentId)
  try {
    const paired = await pairDevice(details)
    const environmentId = paired?.environmentId || details.environmentId
    return { ok: true, mine: chatPairings.settle(deviceId, request, { status: 'paired', environmentId }) }
  } catch (err) {
    return { ok: false, error: err, mine: chatPairings.settle(deviceId, request, { status: 'failed', detail: chatErrorReason(err) }) }
  } finally {
    release(pairsSent, details.environmentId)
  }
}

/** 받아들여진 코드 · 링크의 답을 Chat 에 짝짓는다 - `{ignored: true}` 면 그사이 취소 · 로그아웃 · 끊기가 끼어들어 아무것도 알리지 않는다.
 *  `since` 는 코드를 보낸 때(`chatPairings.now()`), `live()` 는 부른 화면이 아직 이 시도를 기다리는가, `onLate()` 는 그 화면이 떠난 뒤 짝지어졌을 때다 */
export async function pairRedeemed(result, { via, since, live, pairDevice, ownEnvironmentId, onLate }) {
  const requestedEnvId = openableEnvironment(result?.environment_id, ownEnvironmentId)
  if (!result?.device_id || !requestedEnvId) {
    throw new Error('Chat could not open the paired computer.')
  }
  if (!live()) return { ignored: true }
  const request = chatPairings.begin(result.device_id, via, since)
  if (!request) return { ignored: true }
  const label = result.name || (via === 'code' ? 'Direct computer' : result.device_id)
  const outcome = await pairInChat(pairDevice, result.device_id, request, {
    proxyOrigin: result.proxy_origin,
    credential: result.credential,
    label,
    environmentId: requestedEnvId,
    ...(result.expires_at != null && result.expires_at !== '' ? { expiresAt: result.expires_at } : {}),
  })
  if (!live() || !outcome.mine) {
    if (outcome.ok && outcome.mine) onLate?.()
    return { ignored: true }
  }
  if (!outcome.ok) throw outcome.error || new Error('Could not pair in Chat.')
  const pairedEnvId = openableEnvironment(chatPairings.read()[result.device_id]?.environmentId || requestedEnvId, ownEnvironmentId)
  if (!pairedEnvId || pairedEnvId !== requestedEnvId) {
    chatPairings.forget(result.device_id)
    throw new Error('Chat paired a different computer than the one requested.')
  }
  return { ignored: false, environmentId: pairedEnvId, label }
}
