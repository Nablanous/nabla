// Studio › Skills 의 첫 보기(D157 · D769) — 범용 스킬 저장소. 누가 쓰는지와 상관없이 한 벌이고 에이전트 · 노드는 여기 있는 편을 붙인다. 파일이 정본이다 — 목록 · 꼬리표는
// 서버가 파일에서 읽는다. 왼쪽 목록은 폴더 · 파일 꼴이다(D611): 번들은 폴더, 스킬은 파일이고, 파일을 폴더에 끌어 놓거나 행의 폴더 단추로 번들에 넣는다(사본이 들어가고
// 라이브러리 스킬은 그대로 남는다, D179). 확장이 낸 읽기 전용 묶음(dev 판에서는 Del 의 스킬, D557)은 접히는 폴더 하나로 선다(아래 `repositoryGroups()`).
// 오른쪽은 고른 편의 상세나 편집기이고, 고른 것이 없으면 첫 스킬이 열려 있다. 승인을 기다리는 제안이 있으면 그것이 먼저다. Studio 도구의 파일은 Tools 보기의 것이라 여기 서지 않는다.
// 목록과 ⋯(Import · New bundle)는 사이드바의 자리(`listTarget` · `headerTarget`)로 옮겨 그린다 - 만들기는 그 머리의 `+` 하나다(Repository.jsx).
// 스펙이 `aside` · `main` 을 전역으로 찾으므로 이 보기는 그 둘을 그리지 않는다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api.js'
import CreateWithAgentDialog, { useAssistedCreateAvailable } from '../../components/CreateWithAgentDialog.jsx'
import { DetailPending } from '../../components/DetailFrame.jsx'
import Toast from '../../components/Toast.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconFolder, IconUpload } from '../../components/icons.jsx'
import { Button, useAsk } from '../../components/ui/index.js'
import { extensionSlot } from '../../lib/extensions.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { refreshBundles, refreshEvals, refreshSkills, useLiveSkills } from '../../lib/liveData.js'
import { groupSkillRef, matchesSkill, onlySkills, reasonText } from '../../lib/skills.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { studioError } from '../../lib/studioError.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { isAssistedCreateAvailable } from '../chat/assistedCreateHandoff.js'
import { heldByTeams, lossHint, reloadHolders, setOnAgent } from './attach.js'
import BundleEditor from './BundleEditor.jsx'
import BundlePane from './BundlePane.jsx'
import LibraryStart from './LibraryStart.jsx'
import RepositoryList, { NoMatches } from './RepositoryList.jsx'
import RepositoryTree from './RepositoryTree.jsx'
import ShelfNotes from './ShelfNotes.jsx'
import SkillDetail from './SkillDetail.jsx'
import SkillEditor from './SkillEditor.jsx'
import SkillImportDialog from './SkillImportDialog.jsx'
import SkillProposalsPanel, { SkillProposalsRow, useSkillProposals } from './SkillProposalsPanel.jsx'
import { useBundleShelf } from './useBundleShelf.js'

const SKILL_KEY = 'nabla.repository.skill'
// 줄 끝의 표지는 초안(Draft)뿐이다. 공유에서 빠지는 편(Internal)은 상세가 말한다
const asFile = (skill) => ({ key: skill.name, name: skill.name, label: skill.title || skill.name, meta: skill.description, tooltip: skill.description,
  badges: skill.draft ? <span title={(skill.reasons || []).map(reasonText).join('\n')}>Draft</span> : null })

// ── 읽기 전용 묶음 제공자(C1-34) ─────────────────────────────────
// 확장 등록기의 `assistant.repository`(lib/extensions.js)가 낸다 - dev 판에서는 Del 의 스킬 묶음(D557, features/del/extension.jsx)이고, 이 보기는 Del 을 이름으로 모른다.
// 제공자: `useGroup(active)` → `{group, loaded}`(group 은 `{id, name, source, read_only, skills}` 또는 null, `loaded` 는 읽기가 끝났는가 - 성공이든 실패든) ·
// `readSkill(key)` → 묶음 열쇠(`<묶음 id>:<이름>`, lib/skills.js 의 `groupSkillRef`) 한 편의 상세 약속(그 상세는 `read_only` · `group`(묶음 이름) · `path` 를 싣는다) · `Face` - 묶음의 얼굴.
// 제공자가 없는 판은 아래 기본값이다 - 묶음이 없고 읽을 것도 없으니 처음부터 끝난 것이다. 폴더를 그리지 않고 Repository 를 열 때 묶음 읽기(`/api/platform-agents`)도 없다.
// 슬롯 값은 앱이 뜰 때 등록기가 한 번 정하고 바꾸는 것은 시험의 `registerExtensions` 뿐이다 - 그래서 `useGroup` 은 빌드마다 고정된 함수 하나다(조건부 훅이 아니다)
const NO_GROUP = Object.freeze({ group: null, loaded: true })
const NO_GROUPS = Object.freeze({ useGroup: () => NO_GROUP, readSkill: () => null, Face: null })

/** Repository 의 읽기 전용 묶음 제공자 — 확장이 낸 것, 없으면 아무 묶음도 내지 않는 기본값 */
export function repositoryGroups() {
  return extensionSlot('assistant')?.repository || NO_GROUPS
}

export default function Skills({ active = true, roster = [], selectedItem = null, selectedNonce = 0, resetNonce = 0, listTarget = null, headerTarget = null, newNonce = 0, confirmLeave = null,
  onOpenDetail = null, onReturnToList = null, onBack = null }) {
  const lib = useLiveSkills(active)
  const [gone, setGone] = useState(null)          // 방금 지운 편 - 목록이 다시 올 때까지 이것을 첫 스킬로 열지 않는다
  const skills = useMemo(() => onlySkills(lib.skills)?.filter((skill) => skill.name !== gone) ?? null, [lib.skills, gone])
  useEffect(() => setGone(null), [lib.skills])
  // 만들기 · 가져오기의 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)에게는 도서관이 읽기 전용이다 - 손잡이를 그리지 않는다(문은 서버다).
  // 확장의 읽기 전용 묶음(Del 의 것, D557)은 그 세션에게 닫힌 길이라 거름이 보내지 않고 "묶음 없음" 으로 끝난다(제공자가 403 을 그렇게 읽는다)
  const writable = useRouteOpen('POST', '/api/skills')
  const proposalsOpen = useRouteOpen('GET', '/api/skill-proposals')
  const canDecide = useRouteOpen('POST', '/api/skill-proposals/_/approve')
  const proposals = useSkillProposals({ active, open: proposalsOpen, onApproved: (result, left) => proposalApproved(result, left) })
  const groups = repositoryGroups()
  const useGroup = groups.useGroup
  const { group, loaded: groupSettled } = useGroup(active)
  const [q, setQ] = useState('')
  const [tag, setTag] = useState('')
  const [sel, setSel] = useState(() => selectedItem || readStored(SKILL_KEY))
  const [focus, setFocus] = useState(null)
  const [converted, setConverted] = useState(null)
  const [retry, setRetry] = useState(0)
  const [mode, setMode] = useState('view')        // view · new · edit · new-bundle
  const [detail, setDetail] = useState(null)      // { name, data } 또는 { name, error }
  const [problem, setProblem] = useState(null)    // 지우지 못한 까닭 - 그 상세에 선다
  const [importing, setImporting] = useState(false)
  const [initialTask, setInitialTask] = useState('')
  const [draftKey, setDraftKey] = useState(0)
  const [toast, setToast] = useState(null)
  const [assistedSkill, setAssistedSkill] = useState(false)   // Chat 에 맡기는 만들기 창(CreateWithAgentDialog)
  const { askConfirm, askEl } = useAsk()
  const shelf = useBundleShelf({ kind: 'skills', active, query: q, tag, blank: Boolean(selectedItem), onPlaced: setToast })
  const shown = useMemo(() => (skills || []).filter((s) => matchesSkill(s, q, tag)), [skills, q, tag])
  const groupShown = useMemo(() => (group?.skills || []).filter((s) => matchesSkill(s, q, tag)), [group, q, tag])
  const reviewing = mode === 'view' && !shelf.picked && !sel && proposals.rows.length > 0
  // 고른 편이 없으면 첫 스킬이 열려 있다 - 사람이 고르기 전에는 기억하지 않는다
  const shownName = sel || (!shelf.picked && !reviewing && proposals.settled ? skills?.[0]?.name || null : null)
  const skillCacheKey = shownName ? `studio:skill:${shownName}` : ''
  const current = detail && detail.name === shownName
    ? detail
    : (skillCacheKey && lastSeen.has(skillCacheKey) ? { name: shownName, data: lastSeen.peek(skillCacheKey) } : null)

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setDetail(null)
  }), [])

  const remember = (name) => { setSel(name); writeStored(SKILL_KEY, name) }
  const toView = () => { setMode('view'); setFocus(null); setConverted(null); setProblem(null) }
  useEffect(() => { if (selectedItem) { setSel(selectedItem); shelf.pick(null, { remember: false }); toView() } }, [selectedItem, selectedNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  const startNewManual = (task = '') => {
    setInitialTask(task)
    shelf.pick(null); setFocus(null); setConverted(null); setProblem(null); setDraftKey((k) => k + 1); setMode('new'); onOpenDetail?.()
  }
  const cancelNewSkill = async () => {
    if (initialTask && confirmLeave && !(await confirmLeave())) return
    toView()
    onReturnToList?.()
  }
  // 사이드바 머리의 `+`(하나뿐인 만들기) - 아래 `startNew` 처럼 Chat 에 맡기는 창(CreateWithAgentDialog)을 먼저 띄우고, 그 문이 없으면 빈 편집기를 연다.
  // 떠남 확인은 `+` 를 그린 Repository 가 이미 물었다
  useEffect(() => {
    if (!newNonce) return
    if (isAssistedCreateAvailable()) setAssistedSkill(true)
    else startNewManual()
  }, [newNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (resetNonce) toView() }, [resetNonce])

  // 고른 편이 사라졌으면(지운 뒤 · 다른 곳에서 지움) 고름을 푼다
  useEffect(() => {
    if (mode !== 'view' || !skills || !sel) return
    if ([...skills, ...(group?.skills || [])].some((s) => s.name === sel)) return
    if (groupSkillRef(sel) && !groupSettled) return       // 묶음이 아직 안 왔다 - 저장된 `del:x` 는 사라진 것이 아니다
    remember(null)
  }, [skills, group, groupSettled, sel, mode])

  // 상세 — 열린 편이 바뀌거나 목록을 다시 읽으면(탭에 돌아옴 · 저장 — 붙인 곳이 바뀌었을 수 있다) 기억한 답을 먼저 보이고 뒤에서 다시 읽는다(D927)
  useEffect(() => {
    if (!active || !shownName || mode === 'edit') return undefined
    const read = () => (groupSkillRef(shownName) ? groups.readSkill(shownName) : api.skill(shownName))
    if (groupSkillRef(shownName) && typeof groups.readSkill !== 'function') return undefined
    let stale = false
    const key = `studio:skill:${shownName}`
    lastSeen.read(key, () => {
      const p = read()
      return p || Promise.reject(new Error('unavailable'))
    }, { scopes: ['local'], force: true })
      .then((data) => { if (!stale) setDetail({ name: shownName, data }) })
      .catch((err) => { if (!stale && err?.message !== 'unavailable') setDetail({ name: shownName, error: studioError(err, { doing: 'open the skill' }) }) })
    return () => { stale = true }
  }, [active, shownName, skills, retry, mode])  // eslint-disable-line react-hooks/exhaustive-deps

  // 마지막 제안까지 결정했으면 볼 것이 없다 - 좁은 창은 목록으로 돌아간다
  const wasReviewing = useRef(false)
  useEffect(() => {
    if (wasReviewing.current && !reviewing && mode === 'view' && !sel && !shelf.picked) onReturnToList?.()
    wasReviewing.current = reviewing
  }, [reviewing])  // eslint-disable-line react-hooks/exhaustive-deps

  const choose = async (name) => {
    if (name && name === shownName && !shelf.picked && mode === 'edit') { onOpenDetail?.(); return }
    if ((name !== shownName || Boolean(shelf.picked) || mode !== 'view') && confirmLeave && !(await confirmLeave())) return
    shelf.pick(null); remember(name); toView(); onOpenDetail?.()
  }
  const assistedCreate = useAssistedCreateAvailable()
  const startNew = async () => {
    if (confirmLeave && !(await confirmLeave())) return
    if (assistedCreate) setAssistedSkill(true)
    else startNewManual()
  }
  const startBundle = async () => {
    if (confirmLeave && !(await confirmLeave())) return
    shelf.pick(null); setProblem(null); setDraftKey((k) => k + 1); setMode('new-bundle'); onOpenDetail?.()
  }
  const openBundle = async (id, path = null, { force = false } = {}) => {
    if (!force && shelf.picked?.id === id && (shelf.picked.path ?? null) === (path ?? null) && mode === 'view') { onOpenDetail?.(); return }
    if (!force && confirmLeave && !(await confirmLeave())) return
    shelf.pick({ id, path }); toView(); onOpenDetail?.()
  }
  const openProposals = async () => {
    if (mode !== 'view' && confirmLeave && !(await confirmLeave())) return
    shelf.pick(null); remember(null); toView(); onOpenDetail?.()
  }

  // 저장 뒤 - 목록을 다시 읽고 그 스킬의 상세로 돌아간다. 편집기는 이 일이 끝날 때까지 잠긴 채 기다린다(SkillEditor 의 save). 목록을 읽는 사이 사람이 그 편집기를
  // 떠났으면(취소 · 다른 스킬 · 새 스킬 · 번들) 저장했다고만 알리고 지금 자리를 그대로 둔다 - 옛 판은 늦게 끝나도 묻지 않고 상세로 돌려, 그사이 연 편집기가 닫히며
  // 쓰던 글이 사라졌다. `stillOpen` 은 저장을 부른 그 편집기가 아직 화면에 있는지를 답한다(같은 스킬을 다시 연 편집기는 다른 편집기다).
  const saved = async (skill, stillOpen = () => true) => {
    await refreshSkills(true).catch(() => {})
    setToast(`Saved ${skill.title || skill.name}${skill.draft ? ' as a draft' : ''}`)
    if (!stillOpen()) return
    setDetail({ name: skill.name, data: skill }); remember(skill.name); toView()
  }
  const bundleSaved = async (row) => {
    await refreshBundles(true).catch(() => {})
    openBundle(row.id, null, { force: true })
    setToast(`Saved ${row.display_name || row.id}`)
  }

  // 지우기 - 에이전트에게서는 여기서 함께 떼고, 팀이 쓰는 스킬은 팀 문서를 고치는 일이라 지우지 않고 어디서 떼는지 말한다
  const remove = async (skill) => {
    const title = skill.title || skill.name
    const teams = skill.used_by?.teams || []
    const agents = skill.used_by?.agents || []
    if (teams.length) { setProblem(heldByTeams(teams)); onOpenDetail?.(); return }
    if (!(await askConfirm(`Delete ${title}?`, { hint: lossHint(agents.length, 'skill'), confirmLabel: 'Delete', danger: true }))) return
    setProblem(null)
    try {
      for (const agent of agents) await setOnAgent(agent.id, 'skills', skill.file, false)
      await api.deleteSkill(skill.name)
      setGone(skill.name); remember(null); setDetail(null); onReturnToList?.()
      setToast(`Deleted ${title}`)
    } catch (err) { setProblem(studioError(err, { doing: 'delete the skill' })) }
    await reloadHolders('skills')
  }

  const imported = async (names) => {
    await refreshSkills(true).catch(() => {})
    choose(names[0])
  }
  // 승인한 스킬은 볼 제안이 더 없을 때 바로 열린다 - 남았으면 읽던 자리를 지킨다
  const proposalApproved = async (result, left) => {
    await Promise.allSettled([refreshSkills(true), refreshEvals(true)])
    const made = result?.receipt?.skill?.name
    const evals = (result?.receipt?.evals || []).length
    if (made && !left) choose(made)
    setToast(`Added ${result?.skill?.title || made || 'the skill'}${evals ? ` with ${evals} ${evals === 1 ? 'eval' : 'evals'}` : ''}`)
  }

  const fix = async (line) => {
    try {
      setFocus(line.focus)
      setConverted(line.action === 'Convert' ? { ...current.data, ...await api.previewSkill({ base: shownName, legacy_form: true }) } : null)
      remember(shownName)
      setMode('edit')
    } catch (err) { setToast({ text: studioError(err, { doing: 'open the editor' }).line, tone: 'err' }) }
  }

  const start = skills?.length === 0 && mode === 'view' && !shelf.picked && !sel && !reviewing && groupSettled && proposals.settled
  // 볼 스킬이 없을 때의 화면 - 넓은 창은 캔버스에, 목록만 보이는 좁은 창은 목록 칸에 선다
  const lead = skills === null
    ? <DetailPending label="Loading skills" error={lib.error && studioError(lib.error, { doing: 'load the skills' })} onRetry={() => refreshSkills(true).catch(() => {})} />
    : start && (
      <LibraryStart icon="skill" title="No skills yet" testId="skills-empty">
        {writable && <Button variant="primary" size="lg" onClick={startNew}>New skill</Button>}
      </LibraryStart>
    )
  const tags = useMemo(() => [...new Set([...(skills || []).flatMap((s) => s.tags || []), ...shelf.folders.flatMap((folder) => folder.tags)])].sort(), [skills, shelf.folders])
  const some = (skills || []).length + (group?.skills.length || 0) + shelf.folders.length > 0
  const Face = groups.Face
  const more = [
    { id: 'import', label: 'Import…', icon: IconUpload, testId: 'skill-import-open', onSelect: () => setImporting(true) },
    ...(shelf.canCreate ? [{ id: 'new-bundle', label: 'New bundle', icon: IconFolder, testId: 'skill-new-bundle', onSelect: startBundle }] : []),
  ]
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {headerTarget && createPortal(writable
        ? <MoreButton items={more} label="More skill actions" testId="skill-more" />
        : <span className="shrink-0 text-xs text-dim" data-testid="skills-read-only" title="Only this Nabla's owner can add or change skills">Read only</span>,
      headerTarget)}
      <RepositoryList target={listTarget} testId="skill-list-column"
        search={some ? { value: q, onChange: setQ, label: 'Search skills', tags, tag, onTag: setTag, tagLabel: 'Tag' } : null}>
        <SkillProposalsRow state={proposals} active={reviewing} onOpen={openProposals} />
        <ShelfNotes shelf={shelf} testId="skill-bundles-error" />
        <div data-testid="skill-list">
          <RepositoryTree kind="skills" files={shown.map(asFile)} folders={shelf.shown} everyFolder={shelf.folders} filterKey={q.trim() || tag ? `${q.trim()}\u0000${tag}` : ''}
            selected={shelf.selected || (shownName && ['view', 'edit'].includes(mode) ? { type: 'file', name: shownName } : null)}
            group={group ? { id: group.id, name: group.name, face: Face && <Face size={20} />, files: groupShown.map(asFile) } : null}
            onChooseFile={choose} onChooseBundle={openBundle} canPlace={shelf.canPlace} onPlace={shelf.place} pending={shelf.pending}
            fileTestId={(file) => `skill-row-${file.name}`} />
          {some && !shown.length && !groupShown.length && !shelf.shown.length && <NoMatches onClear={() => { setQ(''); setTag('') }} />}
        </div>
        {onBack && lead}
      </RepositoryList>

      {mode === 'new' ? <SkillEditor key={`new-${draftKey}`} initialTask={initialTask} taken={(lib.skills || []).map((s) => s.name)} onSaved={saved} onCancel={cancelNewSkill} onBack={onBack} />
        : mode === 'new-bundle' ? <BundleEditor key={`new-bundle-${draftKey}`} onSaved={bundleSaved} onCancel={() => { toView(); onReturnToList?.() }} onBack={onBack} />
        : mode === 'edit' && current?.data ? <SkillEditor key={`edit-${shownName}`} initial={converted || current.data} focus={focus} onSaved={saved} onCancel={toView} onBack={onBack} />
        : shelf.picked ? <BundlePane id={shelf.picked.id} member={shelf.picked.path} version={shelf.version} active={active} roster={roster} resetNonce={resetNonce} onBack={onBack}
            onDeleted={() => { shelf.pick(null); onReturnToList?.() }} />
        : reviewing ? <SkillProposalsPanel state={proposals} canDecide={canDecide} onBack={onBack} />
        : lead || (current?.data ? (
          <SkillDetail skill={current.data} roster={roster} problem={problem} onEdit={() => { setConverted(null); setFocus(null); remember(shownName); setMode('edit') }} onFix={fix}
            onDelete={() => remove(current.data)} onBack={onBack} />
        ) : <DetailPending label="Loading skill" error={current?.error} onRetry={() => setRetry((n) => n + 1)} onBack={onBack} />)}

      {assistedSkill && <CreateWithAgentDialog kind="skill" portal onClose={() => setAssistedSkill(false)} onManual={startNewManual} />}
      {importing && <SkillImportDialog onClose={() => setImporting(false)} onImported={imported} />}
      {askEl}
      {toast && <Toast message={toast} onClose={() => setToast(null)} />}
    </div>
  )
}
