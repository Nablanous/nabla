// 본인의 다른 컴퓨터에 묻는 화면의 공용 부품(D883 · D927) - 읽기 하나, 그리고 못 읽은 까닭 한 줄과 다시 할 일.
// Providers(OtherComputer.jsx) · New agent 창(NewAgentDialog.jsx, D886) · OtherHub.jsx 가 쓴다. 마지막 답은 `lastSeen` 메모리에 둔다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { computerApi } from '../../../api.js'
import { connectSiblingHost } from '../../../lib/connectHosts.js'
import { lastSeen, onForgetLastSeen } from '../../../lib/lastSeen.js'
import { needsConnecting } from '../../../lib/ownComputer.js'
import { intervalWhileVisible } from '../../../lib/visiblePoll.js'

const EVERY_MS = 60_000
const NOTHING = { id: null, data: null, error: null, reading: false }

const cacheKeyFor = (deviceId, kind) => (deviceId && kind ? `computer:${deviceId}:${kind}` : '')
const scopesFor = (deviceId) => ['remote', `computer:${deviceId}`]
const initialFor = (deviceId, kind) => {
  const key = cacheKeyFor(deviceId, kind)
  if (!key || !lastSeen.has(key)) return NOTHING
  return { id: deviceId, data: lastSeen.peek(key), error: null, reading: false }
}

/** 그 컴퓨터에 물은 것 하나 - `{ data, error, reading, load(opened) }`. 다시 열면 기억한 답을 바로 내고 뒤에서 새로 읽는다(D927).
 *  `kind` 는 물은 것의 이름이고 기억의 열쇠가 된다. 못 읽었으면 열려 있는 화면에는 앞의 것을 두고 `error` 를 싣되, 승인을 잃었으면 저장소는 즉시 비워 다시 열 때 옛 답이 안 남게 한다. */
export function useAskComputer(deviceId, visible, ask, kind) {
  const cacheKey = cacheKeyFor(deviceId, kind)
  const [state, setState] = useState(() => initialFor(deviceId, kind))
  const seq = useRef(0)

  // 저장소가 비워지거나(로그아웃 · 계정 전환) 다른 자리에서 새 답이 들어오면(읽어두기 · 수정 패치) 맞춘다(D927)
  useEffect(() => {
    if (!cacheKey) return undefined
    const unsubKey = lastSeen.subscribe(cacheKey, () => {
      if (!lastSeen.has(cacheKey)) return
      const next = lastSeen.peek(cacheKey)
      setState((cur) => (cur.id === deviceId && Object.is(cur.data, next)
        ? cur
        : { ...(cur.id === deviceId ? cur : NOTHING), id: deviceId, data: next }))
    })
    const unsubForget = onForgetLastSeen((ev) => {
      if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'remote')) {
        seq.current += 1
        setState(NOTHING)
      }
    })
    return () => { unsubKey(); unsubForget() }
  }, [cacheKey, deviceId])

  const load = useCallback(async (opened = true, { force = true } = {}) => {
    if (!deviceId) return
    const turn = ++seq.current
    const key = cacheKeyFor(deviceId, kind)
    const take = (next) => {
      if (turn === seq.current) {
        setState((cur) => {
          const base = cur.id === deviceId ? cur : initialFor(deviceId, kind)
          return { ...base, id: deviceId, ...next }
        })
      }
    }
    take({ reading: true })
    try {
      const data = await lastSeen.read(key, () => ask(computerApi(deviceId), opened), {
        scopes: scopesFor(deviceId),
        force,
        shouldDrop: (error) => (needsConnecting(error?.code) ? `computer:${deviceId}` : false),
      })
      take({ data, error: null, reading: false })
    } catch (error) {
      take({ error, reading: false })
    }
  }, [deviceId, ask, kind])

  useEffect(() => {
    if (!deviceId || !visible) return undefined
    // 첫 진입은 같은 키의 진행 중인 읽어두기가 있으면 합류하고, 아니면 곧바로 새로 읽는다(D927)
    void load(true, { force: false })
    const again = () => { void load(false, { force: true }) }
    window.addEventListener('focus', again)
    const stop = intervalWhileVisible(again, EVERY_MS)
    return () => { window.removeEventListener('focus', again); stop() }
  }, [deviceId, visible, load])

  const current = state.id === deviceId ? state : initialFor(deviceId, kind)
  return { ...current, load }
}

/** 못 읽은 까닭 한 줄과 다시 할 일 `{ line, action }`, 읽었으면 null - 이음이 까닭이면(`needsConnecting`) 다시 잇고, 나머지는 다시 묻는다 */
export function useAskTrouble(host, { error, load }) {
  const [linking, setLinking] = useState('')            // 다시 잇는 중에 할 말 - 풀렸거나 다른 컴퓨터를 고르면 지운다
  useEffect(() => { if (!error) setLinking('') }, [error])
  const link = async () => {
    setLinking('Connecting…')
    const got = await connectSiblingHost(host, { select: false })
    setLinking(got.status === 'approval_required' ? `Approve ${got.verificationCode || 'this computer'} on ${host.label}, then connect again` : got.status === 'connected' ? '' : got.error)
    if (got.status === 'connected') load()
  }
  if (!error) return null
  return needsConnecting(error.code) ? { line: linking || error.message, action: { label: 'Connect', onClick: link } } : { line: error.message, action: { label: 'Retry', onClick: () => load() } }
}
