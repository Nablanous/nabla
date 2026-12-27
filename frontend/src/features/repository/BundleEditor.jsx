// 번들 편집기(D179 · D769) - 상세와 같은 틀에서 고친다. 담은 것은 타일이고, 더하면 라이브러리의 지금 판이 사본으로 들어온다. 타일을 누르면 그 사본의 편집기가 자리를 대신하고
// 끝내면(Done) 이 초안에 들어온다 - 저장은 번들 하나로 한다. 새로 쓰는 구성원은 끝낼 때 타일이 되므로 그만둔 빈 글이 남지 않는다. id · 판 · 꼬리표는 접힌 Advanced 에 있다.
import { useLayoutEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import PickDialog from '../../components/PickDialog.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconBook, IconClipboardCheck, IconPlus } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { EXT, memberStem } from '../../lib/bundleFolders.js'
import { memberOf } from '../../lib/bundleMembers.js'
import { freeId } from '../../lib/freeId.js'
import { refreshEvals, refreshSkills, useLiveBundles, useLiveEvals, useLiveSkills } from '../../lib/liveData.js'
import { onlySkills } from '../../lib/skills.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { AddItem, BoardRow, EquipmentGroup, EquipmentItem } from '../agent-hub/Equipment.jsx'
import { FieldRow, HeadFields, SaveRow } from '../studio/EditorParts.jsx'
import BundleConnections, { buildMcpServers, initConnections } from './BundleConnections.jsx'
import BundleRiskDialog from './BundleRiskDialog.jsx'
import EvalEditor from './EvalEditor.jsx'
import { libraryMemberBody } from './libraryCopy.js'
import SkillEditor from './SkillEditor.jsx'

const empty = {
  schema_version: 1,
  name: '',
  displayName: '',
  version: '1.0.0',
  revision: 0,
  description: '',
  skills: [],
  evals: [],
  mcpServers: {},
  config: {},
  tags: [],
  visibility: 'public',
}
const NOUN = { skills: ['skill', 'skills'], evals: ['eval', 'evals'] }
const clean = (path) => path.replace(/^\.\//, '')
const stemOf = (path) => clean(path).split('/').at(-1).replace(/\.(md|json)$/, '')
const blankEval = (id) => ({ schema_version: 1, id, display_name: id, description: '', kind: 'assertion', applies_to: 'node_output', version: 0, checks: [], visibility: 'public' })

function evalOf(body, stem) {
  try {
    const doc = typeof body === 'string' ? JSON.parse(body) : body
    if (doc && typeof doc === 'object') return doc
  } catch { /* 읽지 못한 정의는 빈 검사로 연다 */ }
  return blankEval(stem)
}
/** 갓 쓴 구성원의 id - 스킬은 머리의 이름, 평가는 정의의 id 다 */
const idOf = (kind, body) => (kind === 'skills' ? /^name:\s*["']?([^"'\r\n]+?)["']?\s*$/m.exec(body)?.[1] : JSON.parse(body).id) || ''

/** 더할 것 고르기 - 라이브러리의 스킬이나 평가 하나. 이미 담은 것은 체크가 선다 */
function MemberPicker({ kind, held, onPick, onNew, onClose }) {
  const skills = useLiveSkills(kind === 'skills')
  const evals = useLiveEvals(kind === 'evals')
  const failed = kind === 'skills' ? !skills.skills && skills.error : !evals.rows && evals.error
  const rows = kind === 'skills'
    ? onlySkills(skills.skills)?.map((row) => ({ key: row.name, name: row.title || row.name, about: row.description, face: <ToolIcon name="skill" />, block: row.too_large ? 'Too large to copy' : '',
      text: [row.name, row.title, row.description, ...(row.tags || [])].join(' '), testId: `pick-skill-${row.name}` }))
    : evals.rows?.map((row) => ({ key: row.id, name: row.display_name || row.id, about: row.description, face: <ToolIcon name="eval" />, block: row.readable === false ? "Couldn't read this eval" : '',
      text: [row.id, row.display_name, row.description, ...(row.tags || [])].join(' '), testId: `pick-eval-${row.id}` }))
  const [one, many] = NOUN[kind]
  const fresh = <Button icon={IconPlus} onClick={onNew} data-testid="bundle-member-new">New {one}</Button>
  return (
    <PickDialog title={`Add ${one}`} noun={NOUN[kind]} testId="bundle-member-picker" rows={failed ? [] : rows?.map((row) => ({ ...row, held: held.has(memberStem(row.key)) })) ?? null}
      error={failed ? studioError(failed, { doing: `load the ${many}` }) : null} onRetry={() => (kind === 'skills' ? refreshSkills : refreshEvals)(true).catch(() => {})}
      emptyIcon={kind === 'skills' ? IconBook : IconClipboardCheck} emptyTitle={`No ${many} in the library`} emptyAction={fresh}
      footer={rows?.length > 0 && <div className="border-t border-line px-3 py-2">{fresh}</div>} onPick={(row) => onPick(row.key)} onClose={onClose} />
  )
}

export default function BundleEditor({ initial = null, onSaved, onCancel, onBack = null }) {
  // 편집 시작 시점의 번들 스냅샷(base_version · manifest.revision 포함)을 저장까지 고정한다 - 다른 탭이 v2 를 저장해도 v1 입력값에 v2 버전을 실어 덮어쓰지 않는다
  const [base] = useState(() => initial)
  const initManifest = base?.manifest || empty
  const [bundleName, setBundleName] = useState(() => base?.display_name || initManifest.displayName || initManifest.name || '')
  const [bundleId, setBundleId] = useState(() => initManifest.name || '')
  const [idTouched, setIdTouched] = useState(() => Boolean(initManifest.name))
  const [version, setVersion] = useState(() => initManifest.version || '1.0.0')
  const [description, setDescription] = useState(() => initManifest.description || '')
  const [tagsText, setTagsText] = useState(() => (initManifest.tags || []).join(', '))
  const [visibility, setVisibility] = useState(() => initManifest.visibility || 'public')
  const [paths, setPaths] = useState(() => ({ skills: initManifest.skills || [], evals: initManifest.evals || [] }))
  const [connections, setConnections] = useState(() => initConnections(initManifest.mcpServers))
  const [budgetText, setBudgetText] = useState(() => (initManifest.config?.skill_budget_chars != null ? String(initManifest.config.skill_budget_chars) : ''))
  const [members, setMembers] = useState(() => base?.members || {})
  const [editing, setEditing] = useState(null)    // { kind, path(새로 쓰는 것은 null), initial }
  const [picking, setPicking] = useState(null)    // skills · evals
  const [tried, setTried] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [review, setReview] = useState(null)
  const library = useLiveBundles(true)
  const alive = useRef(true)
  useLayoutEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const buildManifest = () => {
    const tags = tagsText.split(',').map((s) => s.trim()).filter(Boolean)
    const config = { ...(initManifest.config || {}) }
    if (budgetText !== '' && Number.isFinite(Number(budgetText))) config.skill_budget_chars = Number(budgetText)
    else delete config.skill_budget_chars
    const doc = {
      ...initManifest,
      schema_version: 1,
      name: bundleId.trim(),
      version: version.trim(),
      revision: initManifest.revision ?? 0,
      description: description.trim(),
      skills: paths.skills,
      evals: paths.evals,
      mcpServers: buildMcpServers(connections),
      config,
      visibility,
    }
    if (bundleName.trim() && (Object.hasOwn(initManifest, 'displayName') || bundleName.trim() !== initManifest.name)) doc.displayName = bundleName.trim()
    else delete doc.displayName
    if (tags.length) doc.tags = tags
    else delete doc.tags
    return doc
  }

  const snapshot = JSON.stringify([bundleName, bundleId, version, description, tagsText, visibility, paths, connections, budgetText, members])
  // 열 때의 값 - 지금 값과 다르면 저장하지 않은 묶음 편집이다(떠남 보호, D492). 저장은 위험 검토 창이 사람의 확인을 받을 수 있어 Save 를 내지 않는다(Discard / Cancel).
  const [opened] = useState(() => snapshot)
  useDirtyGuard({ label: `Skills · ${base ? 'Bundle' : 'New bundle'}`, dirty: snapshot !== opened })

  const rename = (value) => {
    setBundleName(value)
    if (!base?.manifest?.name && !idTouched) setBundleId(value.trim() ? freeId(value, (library.rows || []).map((row) => row.id), { fallback: 'bundle', join: '-' }) : '')
  }
  const put = (kind, path, body) => {
    setPaths((now) => (now[kind].some((value) => clean(value) === path) ? now : { ...now, [kind]: [...now[kind], `./${path}`] }))
    setMembers((now) => ({ ...now, [path]: body }))
  }
  const copy = async (kind, source) => {
    setPicking(null); setBusy(true); setError('')
    try {
      const stem = memberStem(source)
      const body = await libraryMemberBody(kind, source, stem)
      if (alive.current) put(kind, `${kind}/${stem}.${EXT[kind]}`, body)
    } catch (err) { if (alive.current) setError(studioError(err, { doing: 'add it' })) } finally { if (alive.current) setBusy(false) }
  }
  const open = async (kind, path) => {
    const body = members[clean(path)]
    const stem = stemOf(path)
    if (kind === 'evals') { setEditing({ kind, path: clean(path), initial: { definition: evalOf(body, stem), base_version: 0 } }); return }
    setBusy(true)
    const read = await api.previewSkill({ content: body }).catch(() => null)
    if (!alive.current) return
    setBusy(false)
    setEditing({ kind, path: clean(path), initial: { name: stem, title: memberOf(path, body).title, content: body, fields: read?.fields, form_ok: !!read?.form_ok } })
  }
  const remove = (kind, path) => {
    setPaths((now) => ({ ...now, [kind]: now[kind].filter((value) => clean(value) !== clean(path)) }))
    setMembers((now) => Object.fromEntries(Object.entries(now).filter(([key]) => key !== clean(path))))
  }
  // 구성원 편집기의 Done - 새 구성원은 이때 제 이름의 파일이 된다. 던진 까닭은 그 편집기가 그 자리에 보인다
  const commit = (body) => {
    const { kind, path } = editing
    if (!path) {
      const id = idOf(kind, body)
      if (!/^[a-z0-9_]{1,64}$/.test(id)) throw new Error('Give it a name first')
      if (Object.hasOwn(members, `${kind}/${id}.${EXT[kind]}`)) throw new Error(`This bundle already has ${id}`)
      put(kind, `${kind}/${id}.${EXT[kind]}`, body)
    } else put(kind, path, body)
    setEditing(null)
  }

  const persist = async (confirmed = null) => {
    if (!alive.current) return
    setBusy(true); setError('')
    try {
      const payload = {
        manifest: buildManifest(),
        members,
        ...(base ? { base_version: base.base_version } : {}),
        ...(confirmed ? { confirmed_mcp_hash: confirmed } : {}),
      }
      const row = await api.saveRepositoryBundle(base?.id, JSON.stringify(payload))
      if (alive.current) onSaved(row)
    } catch (err) {
      if (alive.current) setError(studioError(err, { doing: 'save the bundle' }))
    } finally {
      if (alive.current) setBusy(false)
    }
  }
  const save = async () => {
    setTried(true); setError('')
    if (!bundleName.trim()) return
    const parsed = buildManifest()
    if (!paths.skills.length && !paths.evals.length) { setError({ line: 'Add a skill or an eval first', detail: '' }); return }      // 서버만 든 번들은 저장되지 않는다(repository_bundle.schema.json)
    setBusy(true)
    let row = null
    try { row = await api.previewRepositoryBundle({ manifest: parsed, members }) } catch (err) { if (alive.current) setError(studioError(err, { doing: 'save the bundle' })) }
    if (!alive.current) return
    setBusy(false)
    if (!row) return
    if (Object.keys(parsed.mcpServers).length && (!base || base.mcp_hash !== row.mcp_hash)) setReview(row)
    else await persist()
  }

  if (editing) {
    const taken = paths[editing.kind].map(stemOf)
    const Editor = editing.kind === 'skills' ? SkillEditor : EvalEditor
    return (
      <div className="flex min-h-0 flex-1 flex-col" data-testid="bundle-editor">
        <Editor key={editing.path || `new-${editing.kind}`} initial={editing.initial} taken={taken} onCommit={commit} onCancel={() => setEditing(null)} />
      </div>
    )
  }
  const heading = base ? 'Edit bundle' : 'New bundle'
  const group = (kind, title) => (
    <EquipmentGroup title={title} testId={`bundle-edit-${kind}`}>
      {paths[kind].map((path) => {
        const member = memberOf(path, members[clean(path)])
        return (
          <EquipmentItem key={path} item={{ key: member.path, id: member.path, name: member.title, icon: member.kind }} title={`Edit ${member.title}`} busy={busy}
            onClick={() => open(kind, path)} onRemove={() => remove(kind, path)} removeLabel={`Remove ${member.title}`} data-member={member.path} />
        )
      })}
      <AddItem label={`Add ${NOUN[kind][0]}`} onClick={() => setPicking(kind)} disabled={busy} aria-haspopup="dialog" data-testid={`bundle-add-${kind}`} />
    </EquipmentGroup>
  )
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="bundle-editor">
      <DetailFrame outerTitle={bundleName || heading} aria-label={heading} onBack={onBack} backLabel="Back to the list" mark="bundle"
        fields={<HeadFields nameLabel="Bundle name" nameMax={120} name={bundleName} about={description} aboutMax={1000} aboutPlaceholder="What is it for?" autoFocus={!base}
          problems={{ name: tried && !bundleName.trim() ? 'Name the bundle' : '' }} onName={rename} onAbout={setDescription} />}>
        <div className="settings-group">
          {group('skills', 'Skills')}
          {group('evals', 'Evals')}
          <BoardRow title="MCP" text testId="bundle-edit-mcp"><BundleConnections rows={connections} onChange={setConnections} /></BoardRow>
        </div>
        <CollapsibleGroup title="Advanced" testId="bundle-editor-advanced">
          <FieldRow title="Version"><input className="input" aria-label="Version" maxLength={32} value={version} onChange={(event) => setVersion(event.target.value)} /></FieldRow>
          <FieldRow title="Tags"><input className="input" aria-label="Tags" placeholder="writing, numbers" value={tagsText} onChange={(event) => setTagsText(event.target.value)} /></FieldRow>
          <FieldRow title="Context budget">
            <input className="input" type="number" min={256} max={24000} aria-label="Context budget" title="The most characters its skills add to a run" placeholder="24000" value={budgetText} onChange={(event) => setBudgetText(event.target.value)} />
          </FieldRow>
          <FieldRow title="Bundle ID">
            <input className="input font-mono" aria-label="Bundle ID" maxLength={64} spellCheck={false} disabled={Boolean(base?.manifest?.name)} value={bundleId}
              onChange={(event) => { setBundleId(event.target.value); setIdTouched(true) }} />
          </FieldRow>
          <SwitchRow title="Keep internal" tip="People you share this Nabla with don't see it" checked={visibility === 'internal'} onChange={(on) => setVisibility(on ? 'internal' : 'public')} />
        </CollapsibleGroup>
        <StudioError error={error} surface="card" />
        <SaveRow busy={busy} label={base ? 'Save' : 'Create'} onCancel={onCancel} onSave={save} testId="bundle-save" />
      </DetailFrame>
      {picking && (
        <MemberPicker kind={picking} held={new Set(paths[picking].map(stemOf))} onClose={() => setPicking(null)} onPick={(source) => copy(picking, source)}
          onNew={() => { setPicking(null); setEditing({ kind: picking, path: null, initial: null }) }} />
      )}
      {review && <BundleRiskDialog row={review} action="save" onDone={(yes) => { const digest = review.mcp_hash; setReview(null); if (yes) persist(digest) }} />}
    </div>
  )
}
