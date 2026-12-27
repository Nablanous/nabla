// 개인 에이전트의 이름 · 앱 · 계정 이름표를 고치는 창 - 상세의 ⋯ 가 연다. 다시 연결하지 않아도 바로 바뀐다. 한 연결을 나눠 쓰는 봇(D775)의 이름은 봇이 대므로 이름 칸이 없다.
// 사진은 여기 없다 - 상세 머리의 얼굴이 연다(PersonalPicture).
import { useState } from 'react'
import { api } from '../../api.js'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { Button } from '../../components/ui/index.js'
import { useSave } from './useSave.js'

const SERVICES = Object.freeze([
  { id: 'claude-duet', label: 'Duet' },
  { id: 'claude', label: 'Claude' },
  { id: 'cursor', label: 'Cursor' },
  { id: 'grok-bot', label: 'Grok Bot' },
  { id: 'dot', label: 'Dots' },
  { id: 'chatgpt', label: 'ChatGPT' },
  { id: 'muse', label: 'Muse' },
  { id: 'gemini', label: 'Gemini' },
  { id: 'hermes', label: 'Hermes' },
  { id: 'other', label: 'Other service' },
])

/** `name` 은 지금 이름(정하지 않았으면 ''), `caller` 는 PC Home 으로 온 원격 앱의 id 이고 없으면 이 PC 의 연결(`connection`)이다. `onSaved()` 는 저장한 뒤 다시 읽는다 */
export default function PersonalIdentity({ name, service, label, caller = null, connection = null, bot = false, onSaved, onClose }) {
  const { busy, error, save } = useSave(onSaved)
  const [draft, setDraft] = useState({ name, service: SERVICES.some((one) => one.id === service) ? service : 'other', label })
  const set = (key) => (event) => setDraft((old) => ({ ...old, [key]: event.target.value }))
  const submit = async (event) => {
    event.preventDefault()
    const [named, labeled] = [draft.name, draft.label].map((text) => text.trim() || null)
    // 원격 앱에는 바꾼 것만 보낸다 - Nabla 가 지은 이름(`Claude Duet 1`)이나 스스로 알아본 앱이 주인이 정한 것으로 굳지 않게
    const changed = {
      ...(draft.service !== service && { service: draft.service }), ...(labeled !== (label || null) && { account_label: labeled }),
      ...(!bot && named !== (name || null) && { name: named }),
    }
    if (caller && !Object.keys(changed).length) { onClose(); return }
    const work = caller
      ? () => api.connect.updatePcHomeCaller(caller, changed)
      : () => api.putConnectionIdentity(connection, { service: draft.service, account_label: labeled, name: named })
    if (await save('identity', 'save the change', work)) onClose()
  }
  const title = bot ? 'Edit account' : 'Edit name and account'
  return (
    <Modal onClose={onClose} label={title} size="sm" padded portal boxTestId="personal-agent-identity">
      <ModalHeader title={title} onClose={onClose} />
      <form onSubmit={submit} className="space-y-4">
        {!bot && (
          <label className="block text-sm text-ink">Name
            <input className="input mt-1 block w-full" value={draft.name} maxLength={80} onChange={set('name')} data-testid="personal-identity-name" />
          </label>
        )}
        <label className="block text-sm text-ink">App
          <select className="input mt-1 block w-full" value={draft.service} onChange={set('service')} data-testid="personal-identity-service">
            {SERVICES.map((one) => <option key={one.id} value={one.id}>{one.label}</option>)}
          </select>
        </label>
        <label className="block text-sm text-ink">Account
          <input className="input mt-1 block w-full" value={draft.label} maxLength={80} placeholder="Personal, Work" onChange={set('label')} data-testid="personal-identity-label" />
        </label>
        {error && <p role="alert" className="text-sm text-err"><PrivateInline text={error} /></p>}
        <ModalActions>
          <Button variant="secondary" disabled={!!busy} onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" size="lg" disabled={!!busy} data-testid="personal-identity-save">Save</Button>
        </ModalActions>
      </form>
    </Modal>
  )
}
