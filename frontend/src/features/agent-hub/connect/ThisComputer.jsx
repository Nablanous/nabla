// `This computer` 한 줄(D760) - 클라우드의 봇(Grok Bot · Muse · Duet · dot)에게 이 PC 가 열려 있는가. 봇의 Google 로그인 화면은 그때 온라인인 이 PC 만 고르게 하고(D756)
// 고르지 못한 봇은 호스팅된 Nabla 에만 닿는다. 그래서 연결 단추보다 위에 서서 먼저 말하고, 닫혀 있으면 여는 곳(Settings › Computers)으로 보낸다.
// Providers 의 상세와 개인 에이전트의 연결 창(PersonalConnect)이 함께 쓴다. 이 PC 가 게이트웨이의 호스트면 봇이 이 PC 로 바로 오므로 부르는 쪽이 그리지 않는다.
// 줄이 보이는 동안 다시 읽는다 - Settings 에서 켜거나 봇에서 로그인을 마친 것이 누르지 않아도 여기에 선다(로컬 서버만 읽는다).
import { useContext, useEffect, useState } from 'react'
import { api } from '../../../api.js'
import { askAnswer, keepAnswer } from '../../../lib/lastAnswers.js'
import { PaneShown } from '../../../lib/paneShown.js'
import { useLastAnswer } from '../../../lib/useLastAnswer.js'
import { pollWhileVisible } from '../../../lib/visiblePoll.js'
import StateWord from '../../../components/StateWord.jsx'
import { pcReach } from './connectModel.js'

const ANSWER = 'connect-status'
const POLL_MS = 10_000
const LINE = {
  linked: 'Bots that use the same Google account can work here.',
  ready: 'Sign in with the same Google account and leave this computer ticked.',
  waiting: 'Not online yet. Your bot can only pick a computer that is online.',
  off: 'Turn this on first, so your bot can work on this computer.',
}

/** `onLeave()` - 설정으로 떠나기 직전(연 창을 닫는 자리) */
export default function ThisComputer({ onLeave = null, className = 'settings-row' }) {
  const visible = useContext(PaneShown)
  const { value: status, show, drop } = useLastAnswer(ANSWER)      // GET /api/connect/status
  const [read, setRead] = useState(false)
  useEffect(() => {
    if (!visible) return undefined
    let live = true
    const stop = pollWhileVisible(async () => {
      const asked = askAnswer()
      const next = await api.connect.getStatus().catch(() => null)
      keepAnswer(ANSWER, next, asked)
      if (!live) return
      if (next) show(next)
      else drop()
      setRead(true)
    }, POLL_MS)
    return () => { live = false; stop() }
  }, [visible, show, drop])

  const reach = pcReach(status)
  const open = reach === 'linked' || reach === 'ready'
  const setUp = () => { onLeave?.(); window.location.hash = '#settings/connect' }
  return (
    <div className={className} data-testid="connect-this-computer" data-reach={reach || undefined}>
      <div className="settings-row-text">
        <div className="settings-row-title">This computer</div>
        <div className="settings-row-desc">{reach ? LINE[reach] : read ? 'Status unavailable' : 'Checking'}</div>
      </div>
      {open ? <StateWord>{reach === 'linked' ? 'Connected' : 'Ready'}</StateWord>
        : (reach || read) && <button type="button" className="btn-secondary btn-sm" onClick={setUp} data-testid="connect-this-computer-setup">Set up</button>}
    </div>
  )
}
