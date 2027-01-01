// 같은 주인의 믿는 에이전트(D741) - Settings › Agent access 의 한 줄. 이 PC 의 연결과 Agent Hub 의 비서가 짝 없이 서로에게 메시지를 보내는가.
// 기본은 켜짐이고, 켜기는 이 PC 의 브라우저 세션만 된다(서버의 `require_session`) - 끄기는 언제나 된다. 같은 구역의 인계가 Accept 없이 적용되는 것은
// D750 로 늘 켜짐이라 스위치가 없다(서버가 저장된 옛 `auto_handoffs` 를 읽지 않는다). 정책 파일을 못 읽으면 둘 다 주인을 기다리고 이 줄이 그렇게 말한다.
// PC 주인의 줄이다(계정 세션에는 SettingsPane 이 그리지 않는다). 도는 Task · 시작 승인 · 다른 구역은 이 스위치와 상관없이 주인을 기다린다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { SwitchRow } from '../Switch.jsx'

const UNREADABLE = "Couldn't read the saved settings, so messages and handoffs wait for you until you change this."

export default function AgentTrustSettings({ onReady = null }) {
  const [doc, setDoc] = useState(null)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady

  useEffect(() => {
    let live = true
    api.agentTrust.get()
      .then((next) => { if (live) setDoc(next) })
      .catch((e) => { if (live) setErr(errorText(e, { doing: 'load these settings' }).line) })
      .finally(() => { if (live) onReadyRef.current?.() })
    return () => { live = false }
  }, [])

  const flip = async (next) => {
    if (saving || !doc) return
    setSaving(true)
    setErr('')
    try {
      setDoc(await api.agentTrust.put({ open_messages: next }))
    } catch (e) {
      setErr(errorText(e, { doing: 'save this setting' }).line)
    } finally {
      setSaving(false)
    }
  }

  if (!doc && !err) return null
  const note = err || (doc?.unreadable ? UNREADABLE : '')
  return (
    <div className="settings-group" data-testid="settings-agent-trust">
      <SwitchRow title="Message each other" checked={Boolean(doc?.open_messages)} disabled={!doc || saving}
        onChange={flip} testId="agent-trust-messages" tip="Your assistants and agents message each other without pairing. A message starts the turn of a coding agent in Chat."
        status={note ? <span role={err ? 'alert' : undefined} className={`text-xs ${err ? 'text-err' : 'text-dim'}`}>{note}</span> : null} />
    </div>
  )
}
