import { useEffect, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import ErrorBoundary from '../../components/ErrorBoundary.jsx'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { connectAppsWindow } from '../../lib/openConnectApps.js'
import { Shown } from '../../lib/paneShown.js'
import { openStep } from './openStep.js'

const ConnectAppsWindow = lazyComponent(() => import('./ConnectAppsWindow.jsx'))
const ConnectStep = lazyComponent(() => import('./ConnectStep.jsx'))

export default function ConnectAppsHost() {
  const asked = useSyncExternalStore(connectAppsWindow.subscribe, connectAppsWindow.current)
  const step = useSyncExternalStore(openStep.subscribe, openStep.current)
  const [shown, setShown] = useState(null)
  useEffect(() => {
    if (asked) ConnectStep.preload()
    // 여는 단추가 든 창이 함께 닫히기도 한다. 그 창이 초점을 돌려준 뒤에 그려야 이 창이 닫힐 때 돌아갈 자리가 남는다
    const timer = setTimeout(() => setShown(asked))
    return () => clearTimeout(timer)
  }, [asked])
  return createPortal(
    <>
      {shown && (
        <div hidden={!!step}><Shown when={!step}>
          <ErrorBoundary label="Connect Apps" overlay onClose={connectAppsWindow.close}>
            <ConnectAppsWindow {...shown} onClose={connectAppsWindow.close} />
          </ErrorBoundary>
        </Shown></div>
      )}
      {step && (
        <ErrorBoundary key={step.id} label="Connect apps" overlay onClose={() => step.done()}>
          <ConnectStep {...step} />
        </ErrorBoundary>
      )}
    </>,
    document.body,
  )
}
