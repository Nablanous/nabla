// 이 PC 의 연결이 켜고 끄는 도구의 창(D813) - 개인 에이전트의 설정이 연다. 능력마다 이름과 스위치 한 줄이고(personalCapabilities.js), Messages 를 켠 연결에는 말을 주고받을 짝이 그 아래에 선다.
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StateWord from '../../components/StateWord.jsx'
import Switch from '../../components/Switch.jsx'
import { IconX } from '../../components/icons.jsx'
import { displayName, nameFromId } from '../../lib/format.js'
import { useLivePersonalAgents } from '../../lib/liveData.js'
import { messagesAvailable, messagesOn, pairQuestion, pairedIds, peersOf, resolvePeers } from '../../lib/networkMail.js'
import { capabilitiesOf, enableAsk, switched } from './personalCapabilities.js'
import { useSave } from './useSave.js'

/** `all` 은 이 PC 의 연결 문서 전부다(짝을 고른다) */
export default function PersonalTools({ name, connection, all = [], isCloud = false, access = null, onChanged, onClose, facts = false }) {
  const { busy, error, save } = useSave(onChanged)
  const { askConfirm, askEl } = useAsk()
  const { rows: agents } = useLivePersonalAgents()
  const nameOf = (id) => displayName(agents?.find((agent) => agent?.connection === id)?.name || '') || nameFromId(id)
  const mutate = (what, change) => save(what, 'save the change', async () => {
    const { skip, doc } = change(await api.connection(connection.id))
    if (!skip) await api.putConnection(connection.id, doc)
  })
  const toggle = async (cap) => {
    const on = connection.can?.[cap.key] !== true
    const question = on ? enableAsk(cap, name, connection) : null
    if (question && !(await askConfirm(question.title, { hint: question.hint, confirmLabel: cap.confirm || 'Enable', danger: true }))) return
    await mutate(cap.key, (fresh) => switched(cap, fresh, on))
  }

  const paired = messagesOn(connection) ? pairedIds(connection, all) : []
  const others = messagesOn(connection) ? all.filter((other) => other && other.id !== connection.id && !other.revoked_at && messagesAvailable(other) && !paired.includes(other.id)).map((other) => other.id).sort() : []
  const pair = async (peer) => {
    const { title, hint } = pairQuestion(name, nameOf(peer))
    if (await askConfirm(title, { hint, confirmLabel: 'Pair them' })) await mutate('peers', (fresh) => resolvePeers(fresh, { add: [peer] }))
  }
  // 짝은 어느 한쪽 문서에만 적혀도 짝이다 - 적힌 쪽마다 지운다
  const unpair = (peer) => save('peers', 'unpair these connections', async () => {
    for (const [id, gone] of [[connection.id, peer], [peer, connection.id]]) {
      const doc = all.find((one) => one?.id === id)
      if (!doc || !peersOf(doc).includes(gone)) continue
      const plan = resolvePeers(await api.connection(id), { remove: [gone] })
      if (!plan.skip) await api.putConnection(id, plan.doc)
    }
  })

  const contents = (
    <>
      {error && <p role="alert" className="mb-3 text-sm text-err"><PrivateInline text={error} /></p>}
      <div className="settings-group min-h-0 overflow-y-auto">
        {(!facts || isCloud) && capabilitiesOf(connection, isCloud, access).map((cap) => (
          <div key={cap.key} className="settings-row" data-testid={`personal-cap-${cap.key}`}>
            <span className="settings-row-title min-w-0" title={cap.state.desc}>{cap.label}</span>
            <span className="flex shrink-0 items-center gap-2">
              {cap.state.label && <StateWord tone={cap.state.tone}>{cap.state.label}</StateWord>}
              {!facts && <Switch checked={connection.can?.[cap.key] === true} disabled={!!busy} aria-label={`${cap.label} for ${name}`} testId={`personal-cap-toggle-${cap.key}`} onChange={() => toggle(cap)} />}
            </span>
          </div>
        ))}
        {paired.length + others.length > 0 && (
          <div className="settings-row flex-wrap" data-testid="personal-agent-message-peers">
            <span className="settings-row-title">Message peers</span>
            <span className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-sm">
              {paired.map((peer) => (
                <span key={peer} className="inline-flex items-center gap-1" data-testid={`personal-peer-${peer}`}>
                  {nameOf(peer)}<IconButton label={`Unpair ${name} and ${nameOf(peer)}`} icon={IconX} disabled={!!busy} onClick={() => unpair(peer)} />
                </span>
              ))}
              {others.length > 0 && (
                <select className="input w-auto" value="" disabled={!!busy} aria-label={`Pair ${name} with another connection`} data-testid="personal-peer-add" onChange={(event) => { if (event.target.value) pair(event.target.value) }}>
                  <option value="">Pair with…</option>
                  {others.map((id) => <option key={id} value={id}>{nameOf(id)}</option>)}
                </select>
              )}
            </span>
          </div>
        )}
      </div>
      {askEl}
    </>
  )
  if (facts) return contents
  return (
    <Modal onClose={onClose} label="Tools" size="sm" padded portal className="flex max-h-[85vh] flex-col" boxTestId="personal-tools">
      <ModalHeader title="Tools" onClose={onClose} />
      {contents}
    </Modal>
  )
}
