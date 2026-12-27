// 설치 표는 Providers 와 Advanced 가 같은 스냅숏을 읽는다. 포커스 반환은 진행 중인 읽기에 합치고,
// 설치/등록 또는 명시적 Rescan 뒤의 읽기는 그 전에 시작한 답을 무효로 한다.
// 다시 연 화면은 마지막 스냅숏으로 곧바로 서고(`kept`) 새 스냅숏을 뒤에서 읽는다 - 그동안 `phase` 는 `checking` 이다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import { askAnswer, keepAnswer, lastAnswer } from '../../../lib/lastAnswers.js'

const ANSWER = 'agent-catalog'
let reading = 0                                        // 지금 떠 있는 설치 표 읽기의 수

const read = (refresh) => {
  reading += 1
  return api.agentCatalog(refresh).finally(() => { reading -= 1 })
}

/** 아직 답이 없고 묻는 중도 아니면 설치 표를 한 번 읽어 둔다 - Agent Hub 가 부르면 Providers 가 처음부터 줄이 선 채로 열린다. 열린 화면은 그래도 새로 훑는다. */
export function primeCatalog() {
  if (reading || lastAnswer(ANSWER)) return
  const asked = askAnswer()
  read(false).then((data) => keepAnswer(ANSWER, data, asked), () => {})
}

export function useCatalog(enabled = true, visible = true) {
  const [catalog, setCatalog] = useState(() => lastAnswer(ANSWER))
  const [phase, setPhase] = useState('checking')
  const [error, setError] = useState(null)
  const [explicitPending, setExplicitPending] = useState(false)
  const [lastRefresh, setLastRefresh] = useState(null)
  const [refreshStarted, setRefreshStarted] = useState(false)
  const [checkedAt, setCheckedAt] = useState(null)     // 이 화면이 새 스냅숏을 받은 때(ms) - 앞 화면의 답으로 섰으면 아직 null 이다
  const seq = useRef(0)
  const revision = useRef(0)
  const pending = useRef(null)
  const mounted = useRef(true)
  const opened = useRef(false)

  // 현재 조회의 성공이나 실패가 화면에 반영됐으면 true, 더 새 조회에 밀렸으면 false를 돌려준다.
  const load = useCallback((refresh = true, { source = 'explicit', beforeRead = null } = {}) => {
    if (!mounted.current) return Promise.resolve(false)
    const manual = source === 'explicit'
    const background = !manual && source !== 'install'
    const active = pending.current
    if ((active?.registration && !beforeRead) || (active?.manual && source === 'install')) {
      if (background || !active.reading) return active.read
      // 등록 뒤의 조회가 이미 시작됐다면 그 결과를 받은 뒤 설치 완료를 다시 확인한다.
      active.followup ||= active.read.then(() => load(refresh, { source }))
      return active.followup
    }
    if (background && active && (source === 'focus' || !active.background)) return active.read
    const mark = ++seq.current
    revision.current += 1
    if (source !== 'initial') setRefreshStarted(true)
    setPhase('checking')
    setError(null)
    setExplicitPending(manual)
    // 수동 등록이 끝나기 전에도 앞선 백그라운드 응답은 화면을 바꾸지 못한다.
    const job = { background, manual, registration: Boolean(beforeRead), reading: false, asked: 0 }
    const readCatalog = () => {
      job.reading = true
      job.asked = askAnswer()
      return read(refresh)
    }
    const request = beforeRead ? Promise.resolve().then(beforeRead).then(readCatalog, readCatalog) : readCatalog()
    const settled = request.then((data) => {
      keepAnswer(ANSWER, data, job.asked)              // 화면을 닫은 뒤에 온 답도 다음에 열 때 쓴다
      if (mark !== seq.current) return false
      revision.current += 1
      setCatalog(data)
      setCheckedAt(Date.now())
      setPhase('ready')
      return true
    }).catch((err) => {
      if (mark !== seq.current) return false
      revision.current += 1
      setError(err)
      setPhase('unknown')
      return true
    }).finally(() => {
      if (mark !== seq.current) return
      pending.current = null
      setExplicitPending(false)
      if (source !== 'initial') setLastRefresh({ source })
    })
    job.read = settled
    pending.current = job
    return settled
  }, [])

  // 쓰기 시작 뒤 조회가 시작·정착했거나 다른 쓰기가 시작됐으면 옛 스냅숏을 버리고 호출자가 다시 읽는다.
  const beginWrite = useCallback(() => {
    const mark = ++revision.current
    const asked = askAnswer()
    return (data) => {
      keepAnswer(ANSWER, data, asked)
      if (!mounted.current || mark !== revision.current || pending.current?.registration) return false
      revision.current += 1
      seq.current += 1
      pending.current = null
      setExplicitPending(false)
      setCatalog(data)
      setCheckedAt(Date.now())
      setPhase('ready')
      setError(null)
      return true
    }
  }, [])

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; ++seq.current; ++revision.current; pending.current = null }
  }, [])
  useEffect(() => {
    if (!enabled || !visible) return
    load(true, { source: opened.current ? 'return' : 'initial' })
    opened.current = true
    const focus = () => load(true, { source: 'focus' })
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [enabled, visible, load])

  const kept = catalog !== null && phase === 'checking' && !refreshStarted
  return { catalog, kept, phase, error, load, beginWrite, explicitPending, lastRefresh, refreshStarted, checkedAt }
}
