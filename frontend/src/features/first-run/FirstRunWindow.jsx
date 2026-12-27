// 처음 여는 화면 - 한 페이지에서 위에서 아래로 답한다(이 PC 의 에이전트 → 다른 컴퓨터 → 프로젝트). 앞의 것이 정해져야 다음 칸이 그 아래에 서서, 선 것은 움직이지 않는다.
// 무엇이든 건너뛸 수 있다 - 끝내는 단추는 하나이고, 쓸 에이전트가 생기면 Skip 이 Start 가 된다.
import { useCallback, useEffect, useRef, useState } from 'react'
import Modal from '../../components/Modal.jsx'
import NablaMark from '../../components/brand/NablaMark.jsx'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { useLasting } from '../../components/settings/connectTime.js'
import { Button } from '../../components/ui/index.js'
import ConnectSettings from '../agent-hub/connect/ConnectSettings.jsx'
import { useDesktopTitlebar } from '../../lib/desktopTitlebar.js'
import DevicesStep from './DevicesStep.jsx'
import ProjectStep from './ProjectStep.jsx'
import { headline } from './firstRunWindow.js'
import { useDeviceLink } from './useDeviceLink.js'

const CONNECT_PARTS = ['subscriptions', 'local', 'others']
const LOOKING = Object.freeze({ settled: false, checking: true, found: 0, ready: 0 })
// 로그인을 확인할 수 없는 에이전트가 있어도 머리가 끝없이 찾는 중이라고 하지 않는다
const CHECK_MS = 10_000

function Step({ label, later = false, children }) {
  return (
    <section className={`first-run-step ${later ? 'enter-fade' : ''}`} aria-label={label}>
      <h2 className="first-run-label">{label}</h2>
      <div className="min-w-0">{children}</div>
    </section>
  )
}

/** `onDone` · `onSkip` 은 `{computer, project}` 를 받는다 - 여기서 이은 다른 컴퓨터와 고른 프로젝트(없으면 null). 건너뛰어도 고른 것은 열린다 */
export default function FirstRunWindow({ looking = false, onDone, onSkip }) {
  const titlebar = useDesktopTitlebar()
  const headingRef = useRef(null)
  useEffect(() => { headingRef.current?.focus({ preventScroll: true }) }, [])
  const [agents, setAgents] = useState(LOOKING)
  // 한 번 다 찾았으면 다시 훑는 동안에도 다음 칸은 선 채다
  const noteAgents = useCallback((next) => setAgents((cur) => ({ ...next, settled: cur.settled || next.settled })), [])
  const [devicesDone, setDevicesDone] = useState(false)
  const [projectShown, setProjectShown] = useState(false)
  const noteDevices = useCallback((answered) => { setDevicesDone(answered); if (answered) setProjectShown(true) }, [])
  const [computer, setComputer] = useState(null)
  const [project, setProject] = useState(null)
  const [adding, setAdding] = useState(false)
  const link = useDeviceLink(agents.settled)

  const usable = agents.ready > 0 || Boolean(computer)
  const skip = () => onSkip({ computer, project })
  const unsure = useLasting(agents.settled && agents.checking, CHECK_MS)
  const [bright, muted] = headline({ ...agents, checking: agents.checking && !unsure, finished: usable && devicesDone })
  return (
    <Modal portal label="Welcome to Nabla" onClose={skip} closeOnBackdrop={false} align="top" size="lg"
      backdropClassName="signin-stage first-run-stage overflow-y-auto" className="first-run-box" testId="first-run" boxTestId="first-run-window">
      {titlebar.mode && <div className="desktop-drag fixed inset-x-0 top-0" style={{ height: titlebar.height }} aria-hidden="true" />}
      <header className="flex flex-col gap-4 pb-8">
        <NablaMark size={24} decorative className="block text-head" />
        <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-normal tracking-tight text-dim outline-none!" data-testid="first-run-title">
          <span className="text-head">{bright}</span> <span aria-live="polite">{muted}</span>
        </h1>
      </header>
      <Step label="Agents">
        <div className="first-run-list">
          {looking ? <ActivityIndicator label="Looking for agents" live className="text-sm text-dim" />
            : <ConnectSettings parts={CONNECT_PARTS} detectedOnly title={null} testId="first-run-agents" onSummary={noteAgents} />}
        </div>
      </Step>
      {agents.settled && <Step later label="Devices"><DevicesStep link={link} onAnswered={noteDevices} onComputer={setComputer} /></Step>}
      {projectShown && <Step later label="Project"><ProjectStep project={project} onProject={setProject} onAdding={setAdding} /></Step>}
      <div className="first-run-actions" data-testid="first-run-actions">
        {usable ? <Button variant="primary" size="lg" busy={adding} onClick={() => onDone({ computer, project })} data-testid="first-run-done">Start</Button>
          : <Button variant="secondary" size="lg" busy={adding} onClick={skip} data-testid="first-run-skip">Skip for now</Button>}
      </div>
    </Modal>
  )
}
