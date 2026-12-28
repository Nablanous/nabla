// 공급자 하나를 잇는 창(D880) - Chat 의 연결 카드에서 사람이 누르면 Chat 칸(RuntimeChat.jsx) 위에 선다. 설치 · 로그인 · 키 · 켜기는 Providers 화면의 부품(ConnectSettings)이 한다.
// 이어졌는지는 서버와 엔진이 정한다(readProvider.jsx `providerNow`): 창에서 할 일이 다 끝나면 묻기 시작해, 이어졌다는 답이 오면 스스로 닫히며 그 에이전트의 id 를 돌려준다. 아직이면 까닭을
// 말하며 기다린다(로그인과 첫 시작은 확인하는 데 몇 초가 걸린다). 사람이 닫으면 null 이고, 도는 설치를 끊게 될 때만 먼저 묻는다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { useAsk } from '../../../components/AskBox.jsx'
import Modal, { ModalHeader } from '../../../components/Modal.jsx'
import { Notice } from '../../../components/ui/index.js'
import ConnectSettings from './ConnectSettings.jsx'
import { providerNow } from './readProvider.jsx'

const PARTS = ['subscriptions', 'others']
const SETTLING_EVERY = 1500
const STUCK_EVERY = 5000

/** `provider` - 카드가 보인 한 벌(readProvider.jsx) · `onDone(에이전트 id | null)` */
export default function ConnectProviderWindow({ provider, onDone }) {
  const title = `Connect ${provider.name}`
  const [ready, setReady] = useState(false)
  const [why, setWhy] = useState('')
  const [round, setRound] = useState(0)          // `Check again` 을 누른 횟수
  const installing = useRef(false)
  const { askConfirm, askEl } = useAsk()

  useEffect(() => {
    if (!ready) return undefined
    let live = true
    let timer
    let asked = false
    const ask = async () => {
      const { found, works, why: said } = await providerNow(provider.id).catch(() => ({}))
      if (!live) return
      if (works) { onDone(found.agentId); return }
      if (found?.agentId && !asked) {
        // 처음 한 번은 지금 다시 해 보게 한다 - 앞서 실패한 까닭을 고친 뒤에도 그대로 말하지 않는다
        asked = true
        await api.agentStatus(found.agentId, true).catch(() => {})
        if (live) void ask()
        return
      }
      setWhy(said || '')
      timer = setTimeout(ask, said ? STUCK_EVERY : SETTLING_EVERY)
    }
    setWhy('')
    void ask()
    return () => { live = false; clearTimeout(timer) }
  }, [ready, round])  // eslint-disable-line react-hooks/exhaustive-deps

  const close = async () => {
    if (installing.current && !(await askConfirm(`Stop installing ${provider.name}?`, { confirmLabel: 'Stop', cancelLabel: 'Keep installing', danger: true }))) return
    onDone(null)
  }
  // 터미널 안의 Esc 는 그 프로그램의 것이다
  return (
    <Modal onClose={close} label={title} size="md" padded portal closeOnBackdrop={false} escapeWhen={() => !document.activeElement?.closest('.xterm')} boxTestId="connect-provider">
      <ModalHeader title={title} onClose={close} />
      <ConnectSettings parts={PARTS} title={null} testId="connect-provider-steps" only={provider} onReady={setReady} onInstalling={(on) => { installing.current = on }} />
      {ready && (
        <div className="mt-3" data-testid="connect-provider-checking">
          {why ? <Notice tone="warn" surface="plain" title={why} action={{ label: 'Check again', testId: 'connect-provider-check', onClick: () => setRound((n) => n + 1) }} /> : <ActivityIndicator label="Checking that it works" live className="text-sm text-dim" />}
        </div>
      )}
      {askEl}
    </Modal>
  )
}
