// 본인의 다른 컴퓨터에 묻는 화면의 공용 부품(D883) - 읽기 하나, 그리고 못 읽은 까닭 한 줄과 다시 할 일. Providers(OtherComputer.jsx)와 New agent 창(NewAgentDialog.jsx, D886)이 쓴다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { computerApi } from '../../../api.js'
import { connectSiblingHost } from '../../../lib/connectHosts.js'
import { needsConnecting } from '../../../lib/ownComputer.js'

const EVERY_MS = 60_000
const NOTHING = { id: null, data: null, error: null, reading: false }

/** 그 컴퓨터에 물은 것 하나 - `{ data, error, reading, load(opened) }`. 못 읽었으면 앞의 것을 두고 `error` 를 싣는다. `ask(그 컴퓨터의 길, opened)` 은 늘 같은 함수다.
 *  보이는 동안 1분마다, 그리고 창이 초점을 되찾을 때 조용히(`opened` 거짓) 다시 읽는다 */
export function useAskComputer(deviceId, visible, ask) {
  const [state, setState] = useState(NOTHING)
  const seq = useRef(0)
  const load = useCallback(async (opened = true) => {
    if (!deviceId) return
    const turn = ++seq.current
    const take = (next) => { if (turn === seq.current) setState((cur) => ({ ...(cur.id === deviceId ? cur : NOTHING), id: deviceId, ...next })) }
    take({ reading: true })
    try { take({ data: await ask(computerApi(deviceId), opened), error: null, reading: false }) } catch (error) { take({ error, reading: false }) }
  }, [deviceId, ask])
  useEffect(() => {
    if (!deviceId || !visible) return undefined
    load()
    const again = () => load(false)
    window.addEventListener('focus', again)
    const timer = setInterval(again, EVERY_MS)
    return () => { window.removeEventListener('focus', again); clearInterval(timer) }
  }, [deviceId, visible, load])
  return { ...(state.id === deviceId ? state : NOTHING), load }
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
