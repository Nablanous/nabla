// 등록 직후의 CLI 점검 한 줄 — 방금 들인 에이전트가 깔렸는지 · 로그인됐는지를 그 자리에서 재서 보인다. 재기는 서버의 공식 상태 명령이라(`fresh`) 모델을 부르지 않는다.
// 판정의 글과 다음 동작은 lib/agentHealth.js 다. 설치는 이 자리의 설치 카드가 하고, 닫으면 다시 잰다. 로그인(`onLogin`)과 에이전트 화면(`onOpen`)은 부른 쪽이 연다.
// 시험용 id: `agent-health`(data-state) · `-title` · `-action` · `-details`.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { healthOf } from '../../lib/agentHealth.js'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StateWord from '../../components/StateWord.jsx'
import { Button } from '../../components/ui/index.js'
import InstallCard from './connect/InstallCard.jsx'

const TONE = { ready: 'ok', blocked: 'warn', unknown: 'unknown' }
const LABEL = { login: 'Sign in', install: 'Install', key: 'Add key', open: 'Open agent', check: 'Check again' }

export default function AgentHealthCheck({ agentId, name = '', onLogin, onOpen }) {
  const [status, setStatus] = useState()                  // undefined 는 재는 중, null 은 읽지 못함이다
  const [installing, setInstalling] = useState(false)
  const seq = useRef(0)
  const check = useCallback(() => {
    const mine = ++seq.current
    setStatus(undefined); setInstalling(false)
    api.agentStatus(agentId, true).catch(() => null).then((next) => { if (mine === seq.current) setStatus(next) })
  }, [agentId])
  useEffect(() => { check(); return () => { seq.current += 1 } }, [check])
  if (status === undefined) {
    return <div role="status" data-testid="agent-health" data-state="checking" className="px-4 pb-2"><StateWord tone="live">Checking {name || 'this agent'}</StateWord></div>
  }
  if (installing) return <InstallCard harnessId={status.setup.harness_id} name={name} onClose={check} />
  const health = healthOf(status)
  const run = { login: onLogin, install: () => setInstalling(true), key: onOpen, open: onOpen, check }
  return (
    <div data-testid="agent-health" data-state={health.state} className="px-4 pb-2 flex items-center gap-1.5 flex-wrap text-xs">
      <StateWord tone={TONE[health.state]} role="status" data-testid="agent-health-title">{health.title}</StateWord>
      <Button size="sm" onClick={run[health.action]} data-testid="agent-health-action">{LABEL[health.action]}</Button>
      {/* 서버의 상태 문장에는 계정 메일이 들 수 있다(D703) */}
      {health.detail && (
        <details className="basis-full text-mut" data-testid="agent-health-details">
          <summary className="cursor-pointer select-none hover:text-ink">Details</summary>
          <PrivateInline text={health.detail} />
        </details>
      )}
    </div>
  )
}
