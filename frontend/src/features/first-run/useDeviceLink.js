// 첫 실행의 기기 연결 - 로그인 · 이 PC 열기 · 코드 교환이 Settings › Computers 와 같은 길이다. 여기서는 첫 실행이 묻는 것만 쥔다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { connectApi } from '../../api.js'
import { reopenSignInPage, signInToNablaAccount } from '../../lib/connectAccount.js'
import { announceDevicesChanged, chatPairings, pairRedeemed } from '../../components/settings/chatPairings.js'
import { connectError } from '../../components/settings/connectErrors.js'
import { pairConnectDevice } from '../chat/runtimeHost.js'

const IDLE = Object.freeze({ busy: false, waiting: false, error: null })

export function useDeviceLink(enabled) {
  const [status, setStatus] = useState(undefined)   // undefined 는 읽는 중, null 은 못 읽었다
  const [auth, setAuth] = useState(IDLE)
  const [host, setHost] = useState(IDLE)
  const flow = useRef(null)
  const statusRef = useRef(null)
  const show = useCallback((next) => { statusRef.current = next; setStatus(next) }, [])

  const read = useCallback(async () => {
    const next = await connectApi.getStatus().catch(() => null)
    show(next && typeof next === 'object' ? next : null)
  }, [show])
  useEffect(() => { if (enabled) read() }, [enabled, read])
  useEffect(() => () => { if (flow.current) flow.current.cancelled = true }, [])

  const cancelSignIn = useCallback(() => {
    if (flow.current) flow.current.cancelled = true
    flow.current = null
    setAuth(IDLE)
  }, [])

  // 로그인이 끝났으면 true. 새로 시작하면(`Open page`) 앞선 대기는 새 대기의 답을 받는다 - 로그인 뒤에 하려던 일이 그대로 이어지게
  const signIn = useCallback(() => {
    const before = flow.current
    const mine = { cancelled: false, attempt: null, next: null }
    if (before) before.cancelled = true
    flow.current = mine
    setAuth({ busy: true, waiting: false, error: null })
    const wait = async () => {
      try {
        const ok = await signInToNablaAccount({
          cancelled: () => mine.cancelled,
          onWaiting: (attempt) => { mine.attempt = attempt; setAuth({ busy: true, waiting: true, error: null }) },
        })
        if (mine.cancelled) return mine.next || false
        if (ok) await read()
        if (!mine.cancelled) setAuth(IDLE)
        return ok
      } catch (err) {
        if (mine.cancelled) return mine.next || false
        setAuth({ busy: false, waiting: false, error: { title: "Couldn't sign in", detail: err.message } })
        return false
      }
    }
    const done = wait()
    if (before) before.next = done
    return done
  }, [read])

  const reopen = useCallback(() => {
    if (flow.current?.attempt) return reopenSignInPage(flow.current.attempt, { startFresh: signIn })
    return undefined
  }, [signIn])

  const turnOn = useCallback(async () => {
    setHost({ busy: true, error: null })
    try {
      show(await connectApi.updateSettings({ host_enabled: true }))
      setHost(IDLE)
      announceDevicesChanged()
    } catch (err) {
      setHost({ busy: false, error: connectError("Couldn't allow connections", err) })
    }
  }, [show])

  const pairInChat = useCallback((result, { via, since, live }) => pairRedeemed(result, {
    via, since, live, pairDevice: pairConnectDevice, ownEnvironmentId: statusRef.current?.this_device?.engine_environment_id,
  }), [])

  // 로그인을 막 마친 흐름 안에서도 부를 수 있게 렌더의 값이 아니라 방금 읽은 상태를 본다
  const accountName = useCallback(() => statusRef.current?.account?.name || '', [])

  const signedIn = Boolean(status?.signed_in)
  return useMemo(() => ({
    api: connectApi,
    phase: status === undefined ? 'reading' : status === null ? 'failed' : 'ready',
    retry: read,
    email: status?.account?.email || '',
    accountName,
    account: { signedIn, ...auth, signIn, cancel: cancelSignIn, reopen },
    host: { on: Boolean(status?.this_device?.host_enabled), ...host, turnOn },
    now: chatPairings.now,
    pairInChat,
    changed: announceDevicesChanged,
  }), [status, signedIn, auth, host, read, signIn, cancelSignIn, reopen, turnOn, pairInChat, accountName])
}
