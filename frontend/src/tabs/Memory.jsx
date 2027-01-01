// 옛 Memory 탭의 화면 — WP02(D224)부터 탭이 아니라 Settings › Memory 절의 본문이다(SettingsPane 이 그린다). 경로는 그대로 두었다.
// Settings › Memory 에서는 저장 건수 요약과 `Search memories` · `Knowledge graph` 단추만 한 줄로 두고, 누르면 전용 창(Modal)이 검색 · 지식 그래프 · 목록을 연다.
// 이렇게 해서 아래의 자동 기억 · 임베딩 · core 블록 설정으로 바로 내려갈 수 있고, 캔버스 휠 줌과 설정 스크롤이 부딪히지 않는다.
// Agent Hub 의 에이전트별 기억 창(`agent` 지정)은 이미 모달 안이므로 곧장 목록 본문을 그린다.
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { useAsk } from '../components/AskBox.jsx'
import ActivityIndicator from '../components/ActivityIndicator.jsx'
import EmptyState from '../components/EmptyState.jsx'
import IconButton from '../components/IconButton.jsx'
import MemoryHistory from '../components/MemoryHistory.jsx'
import Modal, { ModalHeader } from '../components/Modal.jsx'
import Notice from '../components/Notice.jsx'
import SearchField from '../components/SearchField.jsx'
import SegTabs from '../components/SegTabs.jsx'
import MoreButton from '../components/layout/MoreButton.jsx'
import { IconCheck, IconDatabase, IconRefresh, IconSearch, IconTrash } from '../components/icons.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import { errorText } from '../lib/errorText.js'
import { fmtWhen } from '../lib/format.js'
import { fullWhen } from '../lib/fullWhen.js'
import { useLiveProjects, useLiveRegistry } from '../lib/liveData.js'
import { lastSeen, onForgetLastSeen } from '../lib/lastSeen.js'
import { memoryFilter, memoryKeyKind, memoryNature, memoryNatureFilter, memoryPlace, memoryScopeLabel, memoryStatusLabel, savedBy } from '../lib/memoryCopy.js'
import { SOURCE_TITLE, memorySource, readMemory, resolveMemorySource } from '../lib/memorySource.js'
import MemoryGraphPanel from '../features/memory/MemoryGraphPanel.jsx'
import ObsidianMemoryGraphPanel from '../features/memory/ObsidianMemoryGraphPanel.jsx'
import NotesFolder from '../features/memory/NotesFolder.jsx'
import { openTaskDetail } from '../lib/taskBoardNav.js'

const VIEW_OPTIONS = [
  { value: 'both', label: 'Split', title: 'Show knowledge graph and memory list together' },
  { value: 'graph', label: 'Graph', title: 'Focus on the interactive knowledge graph' },
  { value: 'list', label: 'List', title: 'Show the memory list only' },
]

// 기억이 놓인 자리(D770) - `project` · `task` 는 서버의 과제 범위를 둘로 가른 거름이다(lib/memoryCopy.js 의 memoryFilter)
const SCOPE_OPTIONS = [
  { value: '', label: 'All' },
  { value: 'personal', label: 'Personal', title: 'About you, in every project' },
  { value: 'project', label: 'Projects', title: 'Kept with one project' },
  { value: 'agent', label: 'Agents', title: 'Only the agent they belong to reads these' },
  { value: 'task', label: 'Tasks', title: 'Saved by one task, chat or team' },
]
// 한 에이전트의 기억 창에서는 그 에이전트만 읽는 기억이 `Private` 이다
const AGENT_SCOPE_OPTIONS = SCOPE_OPTIONS.map((o) => (o.value === 'agent' ? { ...o, label: 'Private', title: 'Only this agent reads these' } : o))
const KEY_WORD = { project: 'Same project', team: 'Same team', task: 'Same task' }
// 공유 범위(D543, Pro) - 상태 라우트가 `enabled` 라고 말한 설치에서만 필터에 선다
const TEAM_SCOPE_OPTIONS = [
  { value: 'workspace', label: 'Workspace', title: 'Memories shared with an organization workspace' },
  { value: 'org', label: 'Organization', title: 'Memories shared with an organization' },
]
// 지식의 성격 거름 - 앞의 셋은 서버의 `category`, 마지막은 `kind=episodic` 으로 간다
const NATURE_OPTIONS = [
  { value: '', label: 'Any kind' },
  { value: 'decision', label: 'Decisions' },
  { value: 'fact', label: 'Facts' },
  { value: 'procedure', label: 'How-tos' },
  { value: 'episodic', label: 'Events' },
]

// 빈 목록의 까닭(D470) — 저장 자리(`/api/memory/status` 의 `storage`)와 기억이 쓰이는 길. 빈 화면에는 제목과 주 동작만 두므로(`EmptyState` 는 본문을
// 받지 않는다) 이 상자는 단추로 펼친다.
// 파일 경로는 늘 보이지 않는다(UI8 S65) — `Show location` 이 펼치고, 펼친 경로 옆 `Copy` 가 클립보드로 복사한다.
function WhyEmpty({ status }) {
  const storage = status?.storage
  const stored = typeof status?.entries === 'number' ? status.entries : 0
  const [showPath, setShowPath] = useState(false)
  const [copied, setCopied] = useState('')      // '' | 'copied' | 'failed' — 1.2초 동안 결과를 말한다
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  const copyPath = async () => {
    let next = 'copied'
    try { await navigator.clipboard.writeText(storage.path) } catch { next = 'failed' /* 클립보드 권한이 없거나 안전하지 않은 주소 */ }
    setCopied(next)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setCopied(''), 1200)
  }
  const where = storage?.backend === 'postgresql'
    ? 'PostgreSQL (the Nabla database)'
    : storage?.backend === 'sqlite'
      ? `a local SQLite database${storage.exists === false ? ' that is missing' : ''}`
      : null
  return (
    <div id="memory-empty-why" data-testid="memory-empty-why" className="text-xs text-mut space-y-1 max-w-lg mx-auto text-center -mt-4">
      {where && (
        <p>
          Stored in {where}
          {storage.path ? (
            <button type="button" className="btn-ghost btn-sm ml-1" data-testid="memory-show-location" aria-expanded={showPath}
              onClick={() => setShowPath((v) => !v)}>
              {showPath ? 'Hide location' : 'Show location'}
            </button>
          ) : null}
        </p>
      )}
      {where && storage.path && showPath && (
        <>
          <p className="flex items-center justify-center gap-2" data-testid="memory-location">
            <span className="font-mono break-all">{storage.path}</span>
            <button type="button" className="btn-ghost btn-sm shrink-0" data-testid="memory-copy-location" onClick={copyPath}>
              {copied === 'copied' ? 'Copied' : copied === 'failed' ? 'Copy failed' : 'Copy'}
            </button>
          </p>
          <p className="text-dim" data-testid="memory-location-note">
            SQLite database — view or edit entries in Nabla rather than opening the file directly.
          </p>
        </>
      )}
      {stored > 0 && <p>The store holds {stored} {stored === 1 ? 'entry' : 'entries'}, but none are active — retired entries are not listed.</p>}
      <p>Add a memory here, or let Nabla save finished runs and substantive chats automatically.</p>
    </div>
  )
}

// onLeave — 카드의 `Open in Tasks` 로 다른 화면을 연 뒤 부른다(Settings 창이 자기를 닫는다). 없으면 부르지 않는다
// agent — 에이전트 상세의 Memory 보기(WP10)가 그 에이전트 id(쉼표로 여럿 - Chat 의 계정까지)를 주면 그 에이전트가 쓴 기억과 그 에이전트만 읽는 기억만 읽는다
// (기억 검색 API 의 `agent` 거름). 비면 전체(Settings› Memory).
function MemoryBrowser({
  active = true,
  agent = '',
  onLeave = null,
  initialViewMode = 'both',
  autoFocusSearch = false,
  onStatusChange = null,
  onViewModeChange = null,
  openNode = null,          // 지식 그래프에서 들어간 점 { id, … } - 창의 머리가 이름과 돌아가는 단추를 세우므로 창이 쥔다
  onOpenNode = null,
  testId = undefined,
}) {
  const [status, setStatus] = useState(null)
  const [showWhy, setShowWhy] = useState(false)
  const [results, setResults] = useState([])
  const [scope, setScope] = useState('')
  const [nature, setNature] = useState('')
  const [q, setQ] = useState('')
  const [tagFilter, setTagFilter] = useState('')
  const [only, setOnly] = useState(null)              // 한 프로젝트 · 팀 · 일의 기억만 보기 { key, name }
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState(null)               // { line, detail } — 한 줄은 공용 errorText, 서버 원문은 접힌 Details(S74)
  const { askConfirm, askEl } = useAsk()        // 지우기의 확인 창(D701 - 옛 판은 줄 안의 Confirm · Keep 이었다)
  const [openHistory, setOpenHistory] = useState(null)
  const [openGraph, setOpenGraph] = useState(null)    // 링크 그래프(D716)를 펼친 줄 - 그래프 화면은 features/memory/ 가 맡는다
  const [viewMode, setViewModeState] = useState(initialViewMode)    // both(지식 그래프 + 목록) | graph | list
  const [graphVersion, setGraphVersion] = useState(0)
  const [openEntry, setOpenEntry] = useState(null)    // 들어간 기억이 지금 읽어 둔 목록에 없을 때 따로 읽은 온전한 글
  const [stay, setStay] = useState(0)                 // 그래프에서 들어갈 때의 높이 - 창이 줄었다 늘었다 하지 않는다
  const rootRef = useRef(null)
  const [adding, setAdding] = useState(false)
  const [draftBody, setDraftBody] = useState('')
  const [draftTags, setDraftTags] = useState('')
  const [draftPlace, setDraftPlace] = useState('')    // '' 는 Personal, 아니면 `project:<id>`
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(null)        // 고치는 줄 { id, version, body, saving, changed, failed }
  const projects = useLiveProjects(active && adding).projects || []
  const searchInputRef = useRef(null)
  const setViewMode = (next) => {
    setViewModeState(next)
    if (onViewModeChange) onViewModeChange(next)
  }
  useEffect(() => {
    if (active && autoFocusSearch) searchInputRef.current?.focus({ preventScroll: true })
  }, [active, autoFocusSearch])
  // `Open in Tasks` 의 차례(교차 검토 P2) - 누르면 그 기억을 한 번 읽고 나서 연다. 그 사이 화면이 닫히거나 숨거나 다른 카드를 누르면 늦게 온 답은 버린다
  // (새 화면 · 새로 연 Settings 를 덮지 않는다). 읽지 못하면 창을 닫지 않고 그 카드에 까닭을 한 줄 둔다 - 같은 단추가 다시 시도한다
  const sourceSeq = useRef(0)
  const [sourcePending, setSourcePending] = useState(null)
  const [sourceFailed, setSourceFailed] = useState(null)   // { id, why: 'read' | 'none' }
  useEffect(() => () => { sourceSeq.current += 1 }, [])     // 사라질 때는 차례만 넘긴다(상태를 바꾸지 않는다)
  // 숨을 때(Agent Hub 의 Memory 보기는 남은 채 숨는다) 차례를 넘기고 기다림 표시도 걷는다 - 버린 답은 그것을 걷지 않는다(교차 검토 2회차 P3)
  useEffect(() => {
    if (active) return
    sourceSeq.current += 1
    setSourcePending(null)
  }, [active])
  const openSource = async (m) => {
    const seq = ++sourceSeq.current
    setSourcePending(m.id)
    setSourceFailed(null)
    let work = null
    try {
      work = await resolveMemorySource(m)
    } catch {
      if (seq === sourceSeq.current) {
        setSourcePending(null)
        setSourceFailed({ id: m.id, why: 'read' })
      }
      return
    }
    if (seq !== sourceSeq.current) return
    setSourcePending(null)
    if (!work) {
      setSourceFailed({ id: m.id, why: 'none' })            // 연결이 쓴 기억인데 어느 일에서도 쓰이지 않았다
      return
    }
    openTaskDetail(work.ref)
    if (onLeave) onLeave()
  }
  // "Saved by …" 의 이름은 이미 읽어 둔 로스터에서 찾는다 — 새 요청은 없다. 못 찾으면 중립 문장(`Saved by an agent`)
  const roster = useLiveRegistry().roster
  const agentName = (id) => (Array.isArray(roster) ? roster.find((a) => a?.id === id)?.name : '') || ''

  // 그래프 경로는 성격을 받지 않으므로 그래프 단독 보기에서는 성격 거름을 숨기고 뺀다
  const activeNature = viewMode === 'graph' ? '' : nature

  const load = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true)
    setErr(null)
    try {
      // 상태는 검색이 실패해도 읽는다(D470) — 저장소를 못 열면 검색은 503 이고, `Promise.all` 은 그때 상태까지 버려 "열 수 없다" 는 까닭이 화면에 못 닿았다
      const [stR, srR] = await Promise.allSettled([
        api.memoryStatus(),
        api.memorySearch({
          q: q.trim(),
          ...memoryFilter(scope),
          ...memoryNatureFilter(activeNature),
          tags: tagFilter,
          task_id: only?.key || '',
          agent,
          limit: 50,
        }),
      ])
      const st = stR.status === 'fulfilled' ? stR.value : null
      if (st && typeof st === 'object' && !Array.isArray(st)) {
        setStatus(st)
        if (onStatusChange) onStatusChange(st)
      }
      if (srR.status === 'rejected') throw srR.reason
      const sr = srR.value
      const rows = Array.isArray(sr?.results) ? sr.results : []
      setResults(rows)
    } catch (e) {
      setErr(errorText(e, { doing: 'load the memories' }))
    } finally {
      if (!silent) setLoading(false)
    }
  }, [q, scope, activeNature, tagFilter, only?.key, agent])

  useEffect(() => {
    if (!active) return
    const t = setTimeout(() => { load() }, q.trim() ? 120 : 0)
    return () => clearTimeout(t)
  }, [active, load, q])

  // 그래프는 240건까지 그리고 긴 글을 자른다 - 들어간 기억이 목록에 없으면 그 하나를 읽는다. 읽지 못해도 그래프가 아는 글은 보인다
  const openId = openNode?.id || null
  useEffect(() => {
    if (!openId || openId.startsWith('concept:') || results.some((m) => m.id === openId)) return undefined
    let live = true
    readMemory(openId).then((doc) => { if (live) setOpenEntry(doc) }).catch(() => {})
    return () => { live = false }
  }, [openId, results])
  const enterNode = useCallback((node) => {
    const root = rootRef.current
    if (node && root) setStay((h) => (openId ? h : Math.min(root.offsetHeight, root.parentElement?.clientHeight || Infinity)))
    onOpenNode?.(node)
  }, [openId, onOpenNode])
  const opened = (node) => results.find((m) => m.id === node.id) || (openEntry?.id === node.id ? { ...node, ...openEntry } : node)

  const handleDelete = async (id) => {
    setErr(null)
    try {
      await api.deleteMemory(id)
      setResults((prev) => prev.filter((m) => m.id !== id))
      if (openId === id) enterNode(null)
      setGraphVersion((v) => v + 1)
      api.memoryStatus().then((st) => {
        if (st && typeof st === 'object' && !Array.isArray(st)) {
          setStatus(st)
          if (onStatusChange) onStatusChange(st)
        }
      }).catch(() => {})
    } catch (e) {
      setErr(errorText(e, { doing: 'delete the memory' }))
    }
  }
  // 사람이 후보를 확인한다 - 확인한 기억은 저절로 사라지지 않고 에이전트가 고치지 못한다
  const confirmMemory = async (m) => {
    setErr(null)
    try {
      const saved = await api.setMemoryStatus(m.id, 'confirmed')
      const confirmed = (row) => (row?.id === m.id ? { ...row, status: saved?.status || 'confirmed', version: saved?.version ?? row.version } : row)
      setResults((prev) => prev.map(confirmed))
      setOpenEntry(confirmed)
      setGraphVersion((v) => v + 1)
    } catch (e) {
      setErr(errorText(e, { doing: 'confirm the memory' }))
    }
  }
  const saveEdit = async (e) => {
    e.preventDefault()
    const { id, version } = editing
    const body = editing.body.trim()
    if (!body || editing.saving) return
    setEditing((now) => ({ ...now, saving: true, changed: false, failed: '' }))
    try {
      await api.replaceMemory({ id, version, body })
      setEditing(null)
      setGraphVersion((v) => v + 1)
      await load({ silent: true })
    } catch (ex) {
      // 고치는 사이 다른 쪽이 바꿨으면 지금 글을 위에 보이고, 다시 저장하면 이 글이 이긴다
      const current = ex?.status === 409 ? ex.body?.current_version : null
      if (current != null) await load({ silent: true })
      setEditing((now) => (now?.id === id ? { ...now, saving: false, ...(current != null ? { version: current, changed: true } : { failed: errorText(ex, { doing: 'save the memory' }).line }) } : now))
    }
  }
  const askDelete = async (m) => {
    const preview = String(m.body || '').slice(0, 120)
    if (await askConfirm('Delete this memory?', { hint: preview, confirmLabel: 'Delete memory', danger: true })) handleDelete(m.id)
  }

  const handleCreate = async (e) => {
    e?.preventDefault?.()
    const body = draftBody.trim()
    if (!body || saving) return
    setSaving(true)
    setErr(null)
    const tags = Array.from(new Set(
      draftTags.split(/[\s,]+/).map((t) => t.replace(/^#+/, '').trim().toLowerCase()).filter(Boolean),
    )).slice(0, 16)
    try {
      await api.createMemory({ ...(draftPlace ? { scope: 'task', task_id: draftPlace } : { scope: 'personal' }), body, tags })
      setDraftBody('')
      setDraftTags('')
      setAdding(false)
      setGraphVersion((v) => v + 1)
      await load({ silent: true })
    } catch (ex) {
      setErr(errorText(ex, { doing: 'save the memory' }))
    } finally {
      setSaving(false)
    }
  }

  const clearFilters = () => {
    setQ('')
    setScope('')
    setNature('')
    setTagFilter('')
    setOnly(null)
  }

  const hasFilters = Boolean(q.trim() || scope || activeNature || tagFilter || only)
  const scopeOptions = agent ? AGENT_SCOPE_OPTIONS : SCOPE_OPTIONS
  // 빈 화면이 "열 수 없다" 를 직접 말하는가(D470) — 그럴 때만 빨간 띠를 또 띄우지 않는다. 필터가 켜져 있어도 그렇고, 결과가 남아 있으면 띠와 Retry 가
  // 말한다 - 장애가 가려지면 안 된다(교차 검토 P2)
  const explained = status?.available === false && !loading && results.length === 0

  // 기억 하나의 카드 - 목록의 줄이고, 그래프에서 들어간 기억(`inside`)의 글이다. 들어간 화면은 이어진 기억 · 개념을 카드 아래에 따로 보이므로
  // 태그와 `Links` 를, 볼 목록이 없으므로 같은 자리의 거름을 뺀다
  const memoryCard = (m, inside = false) => {
    const key = m.scope === 'task' ? m.task_id : ''
    const kind = memoryKeyKind(key)
    const where = memoryPlace(m, agentName)
    const by = savedBy(m, agentName)
    // 거름이 이미 말한 자리와, 자리의 이름을 되풀이하는 쓴 쪽은 쓰지 않는다
    const showWhere = inside || !scope || where !== memoryScopeLabel(scope)
    const showBy = !showWhere || by !== `Saved by ${where}`
    // 이 기억이 쓰인 일(Tasks 의 상세) - 사람이 후보를 확정하기 전에 맥락을 본다. Del 의 것 · 사람이 따로 쓴 것은 없다(lib/memorySource.js)
    const source = memorySource(m)
    // 줄의 동작은 ⋯ 하나에 모은다(D701) - 확인 · 고치기 · 같은 자리의 기억만 보기 · 변경 기록 · 지우기(확인 창). 메타 글은 자리(프로젝트 · 팀 · 에이전트의 이름)와 쓴 쪽이고
    // 날짜는 오른쪽 끝이다. 종류 · 상태는 툴팁이다. 다만 확인 전(inferred) · 은퇴한 기억은 상태를 흐린 낱말로도 보인다 -
    // 에이전트가 짐작한 기억인지는 사람이 믿기 전에 알아야 한다. 확인한 기억(평소)은 낱말이 없다
    const actions = [
      ...(m.status === 'inferred' ? [{ id: 'confirm', label: 'Confirm', testId: 'memory-confirm', onSelect: () => confirmMemory(m) }] : []),
      // 잠근 팀 기억(D785)의 글은 Team memory 에서 풀어야 고친다
      ...(m.version != null && !m.locked ? [{ id: 'edit', label: 'Edit', testId: 'memory-edit',
        onSelect: () => setEditing({ id: m.id, version: m.version, body: m.body || '', saving: false, changed: false, failed: '' }) }] : []),
      ...(key && !inside ? [{ id: 'same-task', label: KEY_WORD[kind], icon: only?.key === key ? IconCheck : undefined, testId: 'memory-same-task',
        onSelect: () => {
          setScope(kind === 'project' ? 'project' : 'task')
          setOnly(only?.key === key ? null : { key, name: kind === 'task' ? 'This task only' : where })
        } }] : []),
      ...(status?.tiers?.temporal ? [{ id: 'history', label: openHistory === m.id ? 'Hide history' : 'History', testId: 'memory-history-toggle',
        onSelect: () => setOpenHistory((v) => (v === m.id ? null : m.id)) }] : []),
      ...(inside ? [] : [{ id: 'links', label: openGraph === m.id ? 'Hide links' : 'Links', testId: 'memory-graph-toggle',
        onSelect: () => setOpenGraph((v) => (v === m.id ? null : m.id)) }]),
      { type: 'sep' },
      { id: 'delete', label: 'Delete memory', icon: IconTrash, danger: true, testId: 'memory-delete', onSelect: () => askDelete(m) },
    ]
    const natureLabel = memoryNature(m)
    const meta = [natureLabel, m.status ? memoryStatusLabel(m.status) : ''].filter(Boolean).join(' · ')
    // 꼬리의 말들 - 성격이 첫 말로 서고, 사이의 점은 따로 서서 양쪽이 같은 틈이며 맨 앞에는 서지 않는다
    const tail = [
      natureLabel && <span key="nature" className="truncate" data-testid="memory-nature">{natureLabel}</span>,
      showWhere && <span key="place" className="truncate" data-testid="memory-place" title={showBy ? undefined : meta || undefined}>{where}</span>,
      showBy && <span key="by" className="truncate" data-testid="memory-saved-by" title={meta || undefined}>{by}</span>,
      m.status && m.status !== 'confirmed' && <span key="status" data-testid="memory-status">{memoryStatusLabel(m.status)}</span>,
      m.locked && <span key="locked" data-testid="memory-locked" title={`Agents see only “${m.locked.name}” and ask before reading the text`}>Locked</span>,
    ].filter(Boolean)
    return (
      <div
        key={m.id}
        data-testid="memory-card"
        data-memory-id={m.id}
        data-memory-scope={m.scope}
        className="memory-card flex flex-col gap-1.5 px-4 py-3"
      >
        <div className="flex items-start gap-3">
          {editing?.id === m.id ? (
            <form onSubmit={saveEdit} className="min-w-0 flex-1 space-y-2" data-testid="memory-edit-form">
              {editing.changed && <p role="alert" className="whitespace-pre-wrap break-words text-xs text-mut" data-testid="memory-edit-changed">Changed meanwhile: {m.body}</p>}
              <textarea aria-label="Edit memory" data-testid="memory-edit-body" rows={3} maxLength={4000} autoFocus value={editing.body} readOnly={editing.saving}
                onChange={(e) => setEditing({ ...editing, body: e.target.value })} className="inp w-full text-sm" />
              {editing.failed && <p role="alert" className="text-xs text-err">{editing.failed}</p>}
              <div className="flex justify-end gap-2">
                <button type="button" className="btn-secondary btn-sm" disabled={editing.saving} onClick={() => setEditing(null)}>Cancel</button>
                <button type="submit" className="btn-primary btn-sm" data-testid="memory-edit-save" disabled={editing.saving || !editing.body.trim()}>
                  {editing.saving ? 'Saving…' : 'Save'}
                </button>
              </div>
            </form>
          ) : (
            <>
              <div className="min-w-0 flex-1 text-sm text-ink whitespace-pre-wrap break-words">{m.body}</div>
              <MoreButton items={actions} label="Memory actions" testId="memory-actions" />
            </>
          )}
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-dim">
          {tail.map((part, i) => <Fragment key={part.key}>{i > 0 && <span aria-hidden="true">·</span>}{part}</Fragment>)}
          {!inside && Array.isArray(m.tags) && m.tags.filter((tag) => !String(tag).startsWith('category:')).map((tag) => (
            <button
              key={tag}
              type="button"
              onClick={() => setTagFilter(tagFilter === tag ? '' : tag)}
              aria-pressed={tagFilter === tag}
              className={`hover:text-ink ${tagFilter === tag ? 'font-medium text-ink' : 'text-mut'}`}
              title={`Filter by #${tag}`}
            >
              #{tag}
            </button>
          ))}
          <span className="ml-auto flex items-center gap-2">
            {source && (
              <button type="button" className="btn-ghost btn-sm -my-1.5" data-testid="memory-open-source" data-ref={source.ref || undefined} title={SOURCE_TITLE}
                aria-busy={sourcePending === m.id ? 'true' : undefined} onClick={() => openSource(m)}>
                Open in Tasks
              </button>
            )}
            {m.updated_at && (
              <span className="tabular-nums" title={fullWhen(m.updated_at)}>{fmtWhen(m.updated_at) || String(m.updated_at).slice(0, 16)}</span>
            )}
          </span>
        </div>

        {openHistory === m.id && <MemoryHistory id={m.id} load={api.memoryHistory} />}
        {!inside && openGraph === m.id && <MemoryGraphPanel id={m.id} onClose={() => setOpenGraph(null)} />}

        {sourceFailed?.id === m.id && (
          sourceFailed.why === 'none' ? (
            <p role="status" className="text-xs text-mut" data-testid="memory-open-source-none">
              This memory wasn't saved in a task, a chat or a run.
            </p>
          ) : (
            <p role="alert" className="text-xs text-err" data-testid="memory-open-source-error">
              Couldn't find the work this memory came from
            </p>
          )
        )}
      </div>
    )
  }

  const showGraph = !agent && viewMode !== 'list'
  const inside = Boolean(openId) && showGraph && results.length > 0
  return (
    <div ref={rootRef} className="space-y-3" style={inside && stay ? { minHeight: stay } : undefined} data-testid={testId}>
      {!inside && <div className="flex items-center gap-3 flex-wrap">
        <div role="group" aria-label="Memory scope" className="max-w-full overflow-x-auto" data-testid="memory-scope-filter">
          <SegTabs
            size="sm"
            value={scope}
            onChange={(next) => {
              setScope(next)
              if (next) setOnly(null)
            }}
            options={status?.scopes?.workspace === 'enabled' ? [...scopeOptions, ...TEAM_SCOPE_OPTIONS] : scopeOptions}
          />
        </div>
        {viewMode !== 'graph' && (
          <select
            aria-label="Memory kind"
            data-testid="memory-nature-filter"
            value={nature}
            onChange={(e) => setNature(e.target.value)}
            className="input w-auto max-w-full"
          >
            {NATURE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        )}
        <SearchField className="w-full sm:ml-auto sm:w-auto sm:min-w-40 sm:max-w-56 sm:flex-1" label="Search memories" placeholder="Search memories" data-testid="memory-search-input" inputRef={searchInputRef} value={q} onChange={setQ} />
        {!agent && status?.available !== false && (
          <>
            <div role="group" aria-label="Memory view" data-testid="memory-view-mode">
              <SegTabs size="sm" value={viewMode} onChange={setViewMode} options={VIEW_OPTIONS} />
            </div>
            <button type="button" className="btn-secondary btn-sm" data-testid="memory-add-toggle" aria-expanded={adding}
              onClick={() => {
                setDraftPlace(memoryKeyKind(only?.key) === 'project' ? only.key : '')
                setAdding((v) => !v)
              }}>
              {adding ? 'Cancel' : 'Add memory'}
            </button>
          </>
        )}
        <IconButton label="Refresh" title="Reload memories" icon={IconRefresh} size="md" onClick={() => { setGraphVersion((v) => v + 1); load() }} disabled={loading} />
      </div>}

      {adding && !agent && !inside && (
        <form onSubmit={handleCreate} className="card p-3 space-y-2" data-testid="memory-add-form">
          <textarea
            aria-label="New memory"
            data-testid="memory-add-body"
            rows={2}
            maxLength={4000}
            value={draftBody}
            readOnly={saving}
            onChange={(e) => setDraftBody(e.target.value)}
            placeholder="One lasting fact, preference, or decision. Keep passwords and keys out of memory."
            className="inp w-full text-xs"
          />
          <div className="flex items-center gap-2 flex-wrap">
            {projects.length > 0 && (
              <select aria-label="Keep in" data-testid="memory-add-place" value={draftPlace} disabled={saving} onChange={(e) => setDraftPlace(e.target.value)} className="inp max-w-48 py-1 text-xs">
                <option value="">Personal</option>
                {projects.map((p) => <option key={p.project_id} value={`project:${p.project_id}`}>{p.name}</option>)}
              </select>
            )}
            <input
              type="text"
              aria-label="Memory tags"
              data-testid="memory-add-tags"
              value={draftTags}
              readOnly={saving}
              onChange={(e) => setDraftTags(e.target.value)}
              placeholder="Tags (optional, comma-separated)"
              className="inp flex-1 min-w-40 py-1 text-xs"
            />
            <button type="submit" className="btn-secondary btn-sm" data-testid="memory-add-save" disabled={saving || !draftBody.trim()}>
              {saving ? 'Saving…' : 'Save memory'}
            </button>
          </div>
        </form>
      )}

      <div className="space-y-4">
        {!inside && (tagFilter || only) && (
          <div className="flex items-center gap-2 flex-wrap text-xs">
            {tagFilter && (
              <button type="button" onClick={() => setTagFilter('')} className="chip-button" aria-pressed="true">
                #{tagFilter} ×
              </button>
            )}
            {only && (
              <button type="button" onClick={() => setOnly(null)} className="chip-button" aria-pressed="true" data-testid="memory-only">
                {only.name} ×
              </button>
            )}
            <button type="button" onClick={clearFilters} className="btn-ghost btn-sm">
              Reset filters
            </button>
          </div>
        )}

        {/* 저장소를 못 열면 검색이 503 으로 실패하지만, 아래 화면이 그것을 직접 말할 때는 띠로 또 띄우지 않는다(D470). */}
        {err && !explained && (
          <Notice tone="err" testId="memory-error" detailsTestId="memory-error-details" title={err.line} detail={err.detail} action={{ label: 'Retry', onClick: () => load() }} />
        )}

        {loading && results.length === 0 ? (
          <ActivityIndicator label="Loading memories" className="text-xs text-dim" />
        ) : explained ? (
          // 저장소가 열리지 않으면 필터와 상관없이 그것이 먼저다 — 검색이 못 도는데 "일치하는 기억이 없다" 고 말하면 거짓이다(교차 검토 P2)
          <ErrorState page title="Memory is not available" detail={status.reason} onRetry={() => load()} testId="memory-unavailable" />
        ) : results.length === 0 ? (
          <>
            <EmptyState
              icon={IconDatabase}
              testId="memory-empty"
              title={hasFilters
                ? 'No matching memories'
                : (typeof status?.entries === 'number' && status.entries > 0) ? 'No active memories' : 'No memories yet'}
              action={hasFilters
                ? <button type="button" className="btn-secondary btn-sm" onClick={clearFilters}>Clear filters</button>
                : (
                  <button type="button" className="btn-secondary btn-sm" data-testid="memory-empty-toggle"
                    aria-expanded={showWhy} onClick={() => setShowWhy((v) => !v)}>
                    {showWhy ? 'Hide details' : 'Why is this empty?'}
                  </button>
                )}
            />
            {!hasFilters && showWhy && <WhyEmpty status={status} />}
          </>
        ) : (
          <>
            {showGraph && (
              <ObsidianMemoryGraphPanel
                {...memoryFilter(scope)}
                q={q}
                tagFilter={tagFilter}
                agent={agent}
                fallbackMemories={results}
                refreshKey={graphVersion}
                height={viewMode === 'graph' ? 520 : 256}
                openId={openId}
                onOpen={enterNode}
                renderMemory={(node) => memoryCard(opened(node), true)}
              />
            )}
            {viewMode !== 'graph' && !inside && (
              <div className="settings-group" data-testid="memory-list">
                {results.map((m) => memoryCard(m))}
              </div>
            )}
          </>
        )}
      </div>
      {askEl}
    </div>
  )
}

function launcherSummary(status, loading) {
  if (loading && !status) return 'Checking memory store…'
  if (status?.available === false) return 'Memory is not available'
  if (typeof status?.entries === 'number') {
    if (status.entries === 0) return 'No memories stored yet'
    return `${status.entries} ${status.entries === 1 ? 'memory' : 'memories'} stored`
  }
  return ''
}

export default function Memory({ active = true, agent = '', onLeave = null, onReady = null, children = null }) {
  const [status, setStatus] = useState(() => (!agent && lastSeen.has('settings:memory-status') ? lastSeen.peek('settings:memory-status') : null))
  const [statusLoading, setStatusLoading] = useState(() => !agent && active && !lastSeen.has('settings:memory-status'))
  const [statusReady, setStatusReady] = useState(() => Boolean(agent) || lastSeen.has('settings:memory-status'))
  const [notesReady, setNotesReady] = useState(() => Boolean(agent) || lastSeen.has('settings:memory-settings'))
  const [modalInitialView, setModalInitialView] = useState(null) // null | 'list' | 'graph'
  const [modalView, setModalView] = useState('list')
  const [openNode, setOpenNode] = useState(null)                 // 지식 그래프에서 들어간 점
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) {
      setStatus(null)
    }
  }), [])

  useEffect(() => {
    if (agent || !active) return undefined
    let live = true
    if (!lastSeen.has('settings:memory-status')) setStatusLoading(true)
    lastSeen.read('settings:memory-status', () => api.memoryStatus(), { scopes: ['local'], force: false })
      .then((st) => {
        if (live && st && typeof st === 'object' && !Array.isArray(st)) setStatus(st)
      })
      .catch(() => {})
      .finally(() => {
        if (!live) return
        setStatusLoading(false)
        setStatusReady(true)
      })
    return () => { live = false }
  }, [active, agent])

  useEffect(() => {
    if (statusReady && notesReady) onReadyRef.current?.()
  }, [statusReady, notesReady])

  useEffect(() => {
    if (active) return
    setModalInitialView(null)
    setOpenNode(null)
  }, [active])

  if (agent) {
    return <MemoryBrowser active={active} agent={agent} onLeave={onLeave} initialViewMode="list" testId="settings-memory-browser" />
  }

  const openModal = (initial) => {
    setModalView(initial)
    setModalInitialView(initial)
  }
  const closeModal = () => {
    setModalInitialView(null)
    setOpenNode(null)
  }
  const modalTitle = modalView === 'graph' ? 'Knowledge graph' : 'Memories'
  const headTitle = !openNode ? modalTitle : openNode.node_type === 'concept' ? `#${openNode.label}` : 'Memory'
  const summary = launcherSummary(status, statusLoading)

  return (
    <div data-testid="settings-memory-browser">
      <div className="settings-group" data-testid="settings-memory-launcher">
        <div className="settings-row">
          <span className="settings-row-text">
            <span className="settings-row-title">Saved memories</span>
            {summary && <span className="settings-row-desc" data-testid="memory-launcher-summary">{summary}</span>}
          </span>
          <div className="flex items-center gap-2 flex-wrap shrink-0">
            <button
              type="button"
              className="btn-secondary btn-sm inline-flex items-center gap-1.5"
              data-testid="memory-open-search"
              onClick={() => openModal('list')}
            >
              <IconSearch size={12} />
              Search memories
            </button>
            <button
              type="button"
              className="btn-secondary btn-sm"
              data-testid="memory-open-graph"
              onClick={() => openModal('graph')}
            >
              Knowledge graph
            </button>
          </div>
        </div>
        <NotesFolder active={active} onReady={() => setNotesReady(true)} />
        {children}
      </div>

      {modalInitialView !== null && active && (
        <Modal
          onClose={closeModal}
          label={modalTitle}
          padded
          portal
          align="top"
          boxTestId="memory-browser-modal"
          className="w-[920px] max-w-[calc(100vw-2rem)] max-h-[calc(90vh-1rem)] flex flex-col"
        >
          <ModalHeader title={headTitle} onClose={closeModal} onBack={openNode ? () => setOpenNode(null) : null} backLabel="Back to graph" />
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <MemoryBrowser
              active={active}
              initialViewMode={modalInitialView}
              autoFocusSearch={modalInitialView === 'list'}
              onStatusChange={(st) => {
                setStatus(st)
                if (st && typeof st === 'object' && !Array.isArray(st)) lastSeen.set('settings:memory-status', st, { scopes: ['local'] })
              }}
              onViewModeChange={setModalView}
              openNode={openNode}
              onOpenNode={setOpenNode}
              onLeave={() => {
                closeModal()
                if (onLeave) onLeave()
              }}
            />
          </div>
        </Modal>
      )}
    </div>
  )
}
