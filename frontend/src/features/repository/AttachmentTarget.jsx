// 팀원 하나에게 붙이기(D177 · D769) - 팀을 고르고 그 팀원을 고른다. 에이전트에는 상세의 Agents 줄이 붙인다(Holders.jsx).
// 쓰기 직전에 읽은 팀의 판으로 서버의 부분 패치를 저장한다.
import { useContext, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { IconUsers } from '../../components/icons.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, EmptyState, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import { displayName, humanizeId } from '../../lib/format.js'
import { refreshTeams, useLiveTeams } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { reloadHolders } from './attach.js'
import { RepositoryNavigation } from './navigation.js'

export default function AttachmentTarget({ field, value, title, onClose, onAdded = null }) {
  const navigate = useContext(RepositoryNavigation)
  const teams = useLiveTeams(true)
  const [team, setTeam] = useState('')
  const [node, setNode] = useState('')
  const [doc, setDoc] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [again, setAgain] = useState(0)
  useEffect(() => {
    setDoc(null); setNode(''); setError('')
    if (!team) return undefined
    let stale = false
    api.structure(team).then((read) => { if (!stale) setDoc(read) })
      .catch((err) => { if (!stale) setError({ ...studioError(err, { doing: 'open the team' }), retry: () => setAgain((n) => n + 1) }) })
    return () => { stale = true }
  }, [team, again])
  const members = (doc?.graph?.nodes || []).filter((row) => (row.kind || 'agent') === 'agent')
  const add = async () => {
    setBusy(true); setError('')
    try {
      await api.patchTeamAttachment(team, { field, value, node_id: node, base_version: doc.base_version })
      await Promise.allSettled([refreshTeams(true), reloadHolders(field)])
      onAdded?.(); onClose()
    } catch (err) { setError(studioError(err, { doing: 'add it' })); setBusy(false) }
  }
  const none = teams.rows?.length === 0
  return (
    <Modal portal onClose={onClose} label="Add to a team member" size="sm" padded boxTestId="team-member-picker">
      <ModalHeader title={`Add ${title}`} />
      {none ? (
        <EmptyState icon={IconUsers} title="No teams yet" action={navigate && <Button variant="primary" onClick={() => { onClose(); navigate('org') }}>Open Agent Teams</Button>} />
      ) : (
        <div className="flex flex-col gap-3">
          <select autoFocus className="input input-lg" aria-label="Team" value={team} onChange={(event) => setTeam(event.target.value)}>
            <option value="">Choose a team</option>
            {(teams.rows || []).map((row) => <option key={row.meta.id} value={row.meta.id}>{displayName(row.meta.name) || row.meta.id}</option>)}
          </select>
          <select className="input input-lg" aria-label="Team member" value={node} disabled={!members.length} onChange={(event) => setNode(event.target.value)}>
            <option value="">Choose a member</option>
            {members.map((row) => <option key={row.id} value={row.id}>{row.role?.title || row.label || humanizeId(row.id)}</option>)}
          </select>
        </div>
      )}
      <StudioError error={error || (teams.error && !teams.rows && studioError(teams.error, { doing: 'load the teams' }))} onRetry={error?.retry || (() => refreshTeams(true).catch(() => {}))} className="mt-3" />
      <ModalActions>
        <Button size="lg" onClick={onClose} disabled={busy}>Cancel</Button>
        {!none && <Button size="lg" variant="primary" onClick={add} disabled={!node || !doc} busy={busy}>Add</Button>}
      </ModalActions>
    </Modal>
  )
}
