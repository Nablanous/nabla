// Create project 창(D669 - 버튼과 창의 이름은 주인의 낱말 `Create project` 다, 옛 이름 Add project) — 레포를 프로젝트로 등록하는 네 길(D224).
//
// 첫 단계는 Chat 의 Sources 고르기와 같은 네 줄이다(D701 - 같은 제목 · 설명 · 아이콘, 차례도 같다): `New project` · `Local folder` · `Git URL` · `GitHub repository`.
// 줄을 누르면 그 길의 폼(둘째 단계)이고 머리의 Back 이 첫 단계로 돌아간다. `initialSource`(`'new' | 'local' | 'url' | 'github'`)를 받으면 첫 단계를 건너 그 폼에서 연다 -
// Chat 의 Sources 가 고른 길을 넘기는 자리다(설계 6.2). 그 길이 꺼져 있으면 첫 단계에서 연다. 네 길을 늘 보이되 **서버가 지원을 알린 길만** 켠다(GitHub 확인은 따로 한다).
// GitHub 길이 `gh` 가 없어 꺼졌으면 그 줄 끝에 `Setup Required` 가 서서 Settings › Projects & Git 을 연다. Git 이 없는 PC 에서는 네 길이 모두 꺼지고 받는 곳이 그 위에 선다.
// `Local folder` 는 폴더 창을 곧바로 연다 - 그 폼에서 먼저 할 일이 폴더 고르기 하나다. 받을 자리는 마지막에 고른 곳, 없으면 서버가 준 기본 자리(`location`)다.
// 꺼진 길은 흐리고 까닭을 툴팁에 두며, 서버가 준 까닭은 한 줄로도 보인다. 출처 라우트가 없는 판(404)에서는 목록 라우트가 답했으면 로컬만 켠다(lib/projects.js 의 addSources).
// 보내는 본문은 WP08 의 계약이다(설계 메모 §3.3) — `source` 와 절대 경로 `path`(클론 · 새로 만들기는 Location + Name 으로 지은 받을 자리)와 그 길의 칸.
// 어느 길이든 서버는 일(`job_id`)로 답하고 창은 **일 보기**로 바뀌어 진행을 보인다. 일이 끝나면 창이 닫히고 그 프로젝트가 열린다. `Close` 로 창만 닫으면
// 일은 서버에서 계속되어 Workspace 목록의 일 줄이 이어 보인다. 오류는 주 동작 위의 한 줄로 서버의 문장 그대로 보인다.
// 폴더 고르기는 FolderPicker 를 형제로 띄운다(이 창의 Tab 가두기 밖) — 프로젝트 폴더는 git 레포만, 받을 자리의 부모 폴더는 어느 폴더든 된다.
// 저장하지 않은 작업 보호(D492)에는 오르지 않는다 — 짧은 칸 몇 개의 창이고 FolderPicker 와 같은 급이다.
import { Fragment, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import FolderPicker, { folderName } from '../../components/FolderPicker.jsx'
import GitMissing, { useReturn } from '../../components/GitMissing.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import Switch, { submitOnEnter } from '../../components/Switch.jsx'
import { IconArrowLeft, IconFolder, IconFolderPlus, IconFork, IconGitBranch, IconLink } from '../../components/icons.jsx'
import Notice from '../../components/Notice.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { isConfigured } from '../engine-chat/engineChat.js'
import { useEngineStatus } from '../engine-chat/engineStatus.js'
import { cancelProjectJob, dismissProjectJob, trackProjectJob, useProjectJobs } from '../../lib/liveData.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { VERSION_REASON, addSources, destinationPath, folderNameProblem, isGithubUrl, jobLabel, jobLines,
  nameFromUrl, repoRows, repositoryProblem, urlProblem } from '../../lib/projects.js'

// 길마다 따로 쥐는 칸 - 길을 오가도 쓴 글이 남는다. `name` 은 `nameEdited` 가 참일 때만 사람의 글이고, 아니면 기본값(레포 이름 · 주소의 마지막 조각)이 따라온다.
// 새로 만들기의 `ghPrivate` 는 null 이면 서버가 알린 기본 공개 범위(대개 비공개)를 따른다
const BLANK = {
  local: { folder: '', name: '', nameEdited: false, branch: '', ghStatus: true },
  github: { query: '', repo: '', parent: '', name: '', nameEdited: false, branch: '', ghStatus: true },
  url: { url: '', parent: '', name: '', nameEdited: false, branch: '', ghStatus: true },
  new: { parent: '', name: '', nameEdited: false, branch: 'main', createGh: false, ghRepo: '', ghPrivate: null },
}
const SUBMIT = { local: 'Create project', github: 'Clone', url: 'Clone', new: 'Create' }
const SEARCH_DELAY_MS = 300
const NO_REPOS = { rows: [], loading: false, error: '' }
// 받을 자리의 부모 폴더 - 이 브라우저가 마지막으로 고른 곳을 다음 창의 기본값으로 둔다(보는 사람의 편의 값, 경로는 이 PC 의 것이다)
const LOCATION_KEY = 'nabla.workspace.location'

// 첫 단계의 네 줄 - Chat 의 Sources(엔진의 CommandPalette `buildAddProjectSourceGroups`)와 같은 제목 · 설명 · 차례다. GitHub 의 그림은 브랜드 표지가 아니라 갈래 아이콘이다
const PICK_ROWS = Object.freeze([
  { id: 'new', title: 'New project', description: 'Start a new Git repository from a name', icon: IconGitBranch },
  { id: 'local', title: 'Local folder', description: 'Browse a folder on disk', icon: IconFolderPlus },
  { id: 'url', title: 'Git URL', description: 'Clone from a remote URL', icon: IconLink },
  { id: 'github', title: 'GitHub repository', description: 'Clone GitHub owner/repo', icon: IconFork },
])
const PICK_IDS = PICK_ROWS.map((r) => r.id)
const titleOf = (id) => PICK_ROWS.find((r) => r.id === id)?.title || 'Create project'
// GitHub 길의 `Setup Required` - Settings 의 Projects & Git 절을 해시 깊은 연결로 연다(App 이 `#settings/<절>` 을 받는다)
const openGitSettings = () => { if (typeof window !== 'undefined') window.location.hash = '#settings/projects-git' }

const repoName = (full) => String(full || '').split('/').pop()
const optional = (v) => String(v ?? '').trim() || undefined      // 빈 칸은 본문에서 빠진다(JSON 직렬화가 undefined 를 버린다)

// 라벨은 왼쪽 열, 칸은 오른쪽 열
function Row({ id, label, children }) {
  return (
    <>
      <label id={`${id}-label`} htmlFor={id} className="text-sm text-mut pt-1">{label}</label>
      <div className="min-w-0">{children}</div>
    </>
  )
}

// 폴더를 고르는 칸 - 눌러서 FolderPicker 를 연다. 폴더 이름만 보이고 전체 경로는 툴팁이다. 접근 이름은 줄의 라벨과 지금 값을 함께 읽는다
// (`Folder Choose folder` · `Location nabla-wt2`) - `<label for>` 만 두면 단추의 이름이 라벨로 덮여 지금 고른 폴더가 들리지 않는다
function FolderButton({ id, value, onClick }) {
  return (
    <button id={id} type="button" onClick={onClick} title={value || undefined} aria-labelledby={`${id}-label ${id}-value`}
      className="input flex items-center gap-2 text-left">
      <IconFolder size={13} className="text-dim shrink-0" />
      <span id={`${id}-value`} className={`truncate ${value ? 'text-ink' : 'text-dim'}`}>{value ? folderName(value) : 'Choose folder'}</span>
    </button>
  )
}

// 칸 아래의 문제 한 줄 - 칸의 aria-describedby 가 가리킨다
function FieldProblem({ id, text }) {
  return text ? <p id={id} role="alert" className="mt-1.5 text-xs text-err">{text}</p> : null
}

/** `placeName` - 조직을 고른 동안 그 이름(첫 줄 `Adds to <조직>.` - 만든 프로젝트는 그 조직에 든다, D674). 비면 Personal 이다.
 *  `onStarted(jobId)` - 일이 섰다(부르는 쪽이 그 일의 목적지를 기억해 창을 닫은 뒤 끝나도 그 조직에 넣는다). `onAdded(project, jobId)` 의 둘째 값은 끝난 일의 id 다.
 *  `initialSource` - 처음 고를 길(`local` · `github` · `url` · `new`, Chat 작성창의 Sources 줄 - D697). 첫 단계를 건너 그 길의 폼에서 열고(D701), 그 길이 꺼져 있으면 첫 단계다 */
export default function AddProjectDialog({ listAvailable = false, placeName = '', initialSource = null, onClose, onAdded, onStarted = null }) {
  const uid = useId()
  const [sourcesDoc, setSourcesDoc] = useState(undefined)    // undefined = 읽는 중, null = 라우트가 없다 · 읽지 못했다
  // 고른 길 - null 이면 첫 단계(네 줄)다. `initialSource` 는 그 길의 폼에서 연다(꺼진 길이면 출처를 읽은 뒤 첫 단계로 물러난다)
  const [source, setSource] = useState(() => (PICK_IDS.includes(initialSource) ? initialSource : null))
  const [forms, setForms] = useState(BLANK)
  const [remembered] = useState(() => readStored(LOCATION_KEY, '') || '')
  const [picker, setPicker] = useState(null)                 // null | 'folder' | 'parent'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [jobId, setJobId] = useState(null)                   // 이 창이 띄워 쫓는 일 - 있으면 일 보기다
  const [repos, setRepos] = useState(NO_REPOS)
  const jobs = useProjectJobs()
  const job = jobId ? jobs.find((r) => r.job_id === jobId) || null : null

  // 예전 서버는 쿼리를 무시하고 처음부터 완전한 답을 준다. 두 번째 읽기가 실패해도 확인된 로컬 기능은 남긴다. 마지막에 부른 읽기의 답만 쓴다.
  const reading = useRef(0)
  const readSources = useCallback(async () => {
    const mine = ++reading.current
    const doc = await api.projectSources({ deferGithub: true }).catch(() => null)
    if (mine !== reading.current) return
    setSourcesDoc((old) => doc ?? old ?? null)
    if (doc?.github_pending !== true) return
    const full = await api.projectSources().catch(() => null)
    if (mine === reading.current) setSourcesDoc({ ...doc, github_pending: false,
      sources: { ...doc.sources, github: full?.sources?.github }, create_github: full?.create_github })
  }, [])
  useEffect(() => {
    readSources()
    return () => { reading.current += 1 }
  }, [readSources])
  const sources = useMemo(() => (sourcesDoc === undefined ? null : addSources(sourcesDoc, listAvailable)), [sourcesDoc, listAvailable])
  const githubPending = sourcesDoc?.github_pending === true
  const gitMissing = sourcesDoc?.git_ready === false
  useReturn(gitMissing, readSources)
  const suggested = typeof sourcesDoc?.location === 'string' ? sourcesDoc.location : ''
  const engine = useEngineStatus(!source && !!sources?.github.fromServer)
  const gitSettingsAvailable = engine.phase === 'ready' && isConfigured(engine.status)
  // 고른 길이 꺼져 있으면(넘겨받은 길을 이 판이 모른다 · 목록 라우트가 사라졌다) 첫 단계로 돌아간다
  useEffect(() => {
    if (source === 'github' && githubPending) return
    if (sources && source !== null && (gitMissing || !sources[source].available)) setSource(null)
  }, [sources, source, githubPending, gitMissing])

  // 고른 폴더가 없는 `Local folder` 는 폴더 창에서 시작한다. 고르지 않고 닫으면 폼이 그대로 있다
  const pickFolder = source === 'local' && !gitMissing && !!sources?.local.available && !forms.local.folder
  useEffect(() => { if (pickFolder) setPicker('folder') }, [pickFolder])

  // 폼은 사람이 채울 첫 칸에서 시작한다 - 받을 자리를 이미 아는 새 프로젝트는 이름이다(기본 자리는 출처와 함께 온다). 사람이 먼저 옮긴 포커스는 두고, 늦게 서는 GitHub 의 칸은 선 뒤에 준다
  const firstField = { local: 'folder', url: 'url', github: 'search', new: forms.new.parent || remembered || suggested ? 'name' : 'parent' }[source]
  useEffect(() => {
    if (!firstField || jobId || !sources) return
    const at = document.activeElement
    if (at === document.body || at?.getAttribute('role') === 'dialog') document.getElementById(`${uid}-${firstField}`)?.focus({ preventScroll: true })
  }, [source, !sources, jobId])  // eslint-disable-line react-hooks/exhaustive-deps

  // 일이 치워졌다(목록에서 Dismiss) - 고르기로 돌아간다. 일이 끝났다 - 만들어진 프로젝트를 열고 창을 닫는다(기록이 없으면 목록이 다음 읽기에 보인다)
  useEffect(() => { if (jobId && !job) setJobId(null) }, [jobId, job])
  useEffect(() => {
    if (!job || job.state !== 'done') return
    if (job.project) onAdded(job.project, job.job_id)
    else if (job.project_id) onAdded({ project_id: job.project_id }, job.job_id)
    else { dismissProjectJob(job.job_id); onClose() }
  }, [job && job.state])  // eslint-disable-line react-hooks/exhaustive-deps

  // GitHub 레포 찾기 - 300ms 쉬고 찾는다(글이 비면 바로 - 그 계정의 레포 전부다). 마지막 글의 응답만 쓴다. `gh` 를 못 쓰면 서버의 까닭 한 줄이다
  const query = forms.github.query
  const searching = source === 'github' && !!sources?.github.available && !job
  useEffect(() => {
    if (!searching) return undefined
    let stale = false
    setRepos((r) => ({ ...r, loading: true, error: '' }))
    const timer = setTimeout(() => {
      api.githubRepos(query).then((doc) => {
        if (stale) return
        const read = repoRows(doc)
        setRepos({ rows: read.rows, loading: false, error: read.available ? '' : read.reason })
      }).catch((e) => { if (!stale) setRepos({ rows: [], loading: false, error: e.message }) })
    }, query.trim() ? SEARCH_DELAY_MS : 0)
    return () => { stale = true; clearTimeout(timer) }
  }, [searching, query])

  const f = forms[source] || {}
  const patch = (next) => { setForms((all) => ({ ...all, [source]: { ...all[source], ...next } })); setError('') }
  const derivedName = source === 'github' ? repoName(f.repo) : source === 'url' ? nameFromUrl(f.url) : ''
  const name = f.nameEdited ? f.name : derivedName          // 사람이 한 번 고친 뒤에는 따라 바뀌지 않는다(비워도 기본값으로 되돌아가지 않는다)
  const parent = f.parent || remembered || suggested
  const destination = source === 'local' ? '' : destinationPath(parent, name)
  const ghAvailable = !!sources && sources.github.available
  const showGh = source === 'local' || source === 'github' ? ghAvailable : source === 'url' ? ghAvailable && isGithubUrl(f.url) : false
  const createGhAvailable = !!sources && sources.createGithub.available
  const createGh = source === 'new' && createGhAvailable && !!f.createGh
  const ghPrivate = f.ghPrivate === null || f.ghPrivate === undefined ? !sources || sources.privateByDefault : !!f.ghPrivate
  const urlHint = source === 'url' && f.url.trim() ? urlProblem(f.url) : ''
  const nameHint = source && source !== 'local' && name.trim() ? folderNameProblem(name) : ''
  const repoHint = createGh && f.ghRepo.trim() ? repositoryProblem(f.ghRepo) : ''

  const destinationReady = !!destination && !folderNameProblem(name)
  const ready = source === 'local' ? !!f.folder
    : source === 'github' ? !!f.repo && destinationReady
    : source === 'url' ? urlProblem(f.url) === '' && destinationReady
    : source === 'new' ? destinationReady && (!createGh || !repositoryProblem(f.ghRepo)) : false
  const canSubmit = ready && !busy && !!sources && sources[source].available

  // 본문(설계 메모 §3.3) - 빈 칸은 빠진다. `GitHub status` 는 사람이 끈 때만 `false` 로 싣는다 - 켜 둔 채면 서버가 정한다(GitHub 원격이고 `gh` 가
  // 로그인돼 있으면 켬, 이미 등록된 프로젝트는 그 값 그대로). 클론 · 새로 만들기는 `name` 을 싣지 않는다 - 폴더 이름은 이미 `path` 의 마지막 조각이고
  // 서버의 기본 이름도 그것이다. 실으면 같은 원격의 프로젝트가 이미 있을 때 그 프로젝트의 이름이 바뀐다(등록부가 설정을 병합한다)
  const body = () => {
    const gh = showGh && !f.ghStatus ? { github_status: false } : {}
    if (source === 'local') return { source, path: f.folder, name: optional(name), default_branch: optional(f.branch), ...gh }
    if (source === 'github') return { source, repository: f.repo, path: destination, default_branch: optional(f.branch), ...gh }
    if (source === 'url') return { source, url: f.url.trim(), path: destination, default_branch: optional(f.branch), ...gh }
    return {
      source, path: destination, default_branch: optional(f.branch) || 'main',
      ...(createGh ? { create_github: true, repository: f.ghRepo.trim(), visibility: ghPrivate ? 'private' : 'public' } : {}),
    }
  }

  // 응답이 일이면 쫓는다(어느 길이든 그렇다), 프로젝트 기록이면(일이 없는 서버) 바로 연다, 그 밖은 오류다
  const submit = async () => {
    if (!canSubmit) return
    setBusy(true); setError('')
    try {
      const res = await api.addProject(body())
      if (res && typeof res.job_id === 'string' && res.job_id) {
        trackProjectJob(res, name.trim() || folderName(f.folder || ''), { waitForLocal: source === 'new' && !createGh })
        setJobId(res.job_id)
        onStarted?.(res.job_id)
      } else if (res && typeof res.project_id === 'string' && res.project_id) onAdded(res)
      else setError('Unexpected response from the server')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const pickParent = (p) => { if (p) { patch({ parent: p }); writeStored(LOCATION_KEY, p) } setPicker(null) }

  const lines = job ? jobLines(job) : null
  const running = !!job && (job.state === 'running' || job.state === 'cancelling')
  const failed = !!job && job.state === 'failed'
  const pickedHidden = !!f.repo && !repos.rows.some((r) => r.name === f.repo)
  // 켜고 끄는 칸 - 스위치와 그 이름이 한 label 이다(D662 3 - 옛 체크 칸). 이름을 눌러도 켜진다
  const toggle = 'flex w-fit items-center gap-2 py-1.5 text-sm text-ink cursor-pointer select-none'

  return (
    <>
      <Modal onClose={onClose} label="Create project" boxTestId="add-project-dialog" size="md"
        className="max-w-[94vw] max-h-[88vh] overflow-hidden flex flex-col">
        <div className="px-5 pt-4 shrink-0 flex items-start gap-1.5">
          {source && !job && (
            <IconButton label="Back to sources" icon={IconArrowLeft} size="md" onClick={() => { setSource(null); setError('') }} data-testid="add-project-back" />
          )}
          <ModalHeader title={source && !job ? titleOf(source) : 'Create project'} onClose={onClose} className="min-w-0 flex-1" />
        </div>
        {placeName && <p className="px-5 pt-2 text-sm text-mut truncate" title={placeName} data-testid="add-project-place">Adds to {placeName}.</p>}

        {job ? (
          <>
            <div className="flex-1 min-h-0 overflow-y-auto px-5 py-5" data-testid="add-project-job">
              {running ? (
                <>
                  <p className="text-sm font-medium text-ink" data-testid="add-project-job-title">{lines.running}</p>
                  <div className="mt-3"><ActivityIndicator label={jobLabel(job)} className="text-sm text-mut" live /></div>
                  {job.notice && <ErrorState className="mt-2" title="Couldn't stop" detail={job.notice} />}
                </>
              ) : job.state === 'done' ? (
                <ActivityIndicator label="Opening project" className="text-sm text-mut" live />
              ) : (
                <Notice tone={failed ? 'err' : 'info'} surface="plain" title={failed ? lines.failed : lines.stopped} detailsTestId="add-project-job-cleanup">{job.cleanup}</Notice>
              )}
            </div>
            <ModalActions className="px-5 pb-4 shrink-0">
              {running ? (
                <button type="button" onClick={() => cancelProjectJob(job.job_id)} disabled={job.state === 'cancelling'} data-testid="add-project-job-stop"
                  aria-busy={job.state === 'cancelling'} className="btn-secondary" title="Stop this job and remove what it created">Stop</button>
              ) : (
                <button type="button" onClick={() => { dismissProjectJob(job.job_id); setJobId(null) }} className="btn-secondary" data-testid="add-project-job-back"
                  title="Go back to the form">Back</button>
              )}
              <button type="button" onClick={onClose} className="btn-secondary" data-testid="add-project-job-close"
                title={running ? 'Close this window — the job keeps going' : undefined}>Close</button>
            </ModalActions>
          </>
        ) : (
          <form className="flex-1 min-h-0 flex flex-col" onSubmit={(e) => { e.preventDefault(); submit() }}>
            <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-3">
              {gitMissing && <GitMissing />}
              {!source && (
                <div className="settings-group" role="list" aria-label="Sources" data-testid="add-project-sources">
                  {PICK_ROWS.map((row) => {
                    const cell = sources && !(row.id === 'github' && githubPending) ? sources[row.id] : null
                    const on = !!cell && cell.available && !gitMissing
                    const off = !!cell && !cell.available && !gitMissing          // 그 길만의 까닭으로 꺼졌다
                    const Icon = row.icon
                    // `gh` 가 없어 꺼진 GitHub - 서버가 까닭을 줬다. 줄은 꺼진 채 끝에 `Setup Required` 가 선다
                    const setup = row.id === 'github' && off && cell.fromServer
                    return (
                      <div key={row.id} role="listitem" className={`flex items-center gap-2 first:rounded-t-[inherit] last:rounded-b-[inherit] ${setup ? 'pr-3' : ''}`} data-testid={`add-project-source-${row.id}`} data-available={on ? 'true' : 'false'}>
                        <button type="button" disabled={!on} onClick={() => { setSource(row.id); setError('') }} title={off ? cell.reason : undefined}
                          className="flex min-w-0 flex-1 items-center gap-3 rounded-[inherit] px-4 py-3 text-left enabled:hover:bg-hover disabled:opacity-64 focus-visible:outline-offset-[-2px]">
                          <Icon size={16} className="shrink-0 text-mut" />
                          <span className="settings-row-text">
                            <span className="settings-row-title">{row.title}</span>
                            <span className="settings-row-desc">{off && cell.fromServer ? cell.reason : row.description}</span>
                          </span>
                        </button>
                        {setup && <button type="button" disabled={!gitSettingsAvailable} className="btn-secondary btn-sm shrink-0"
                          onClick={() => { if (!gitSettingsAvailable) return; onClose?.(); openGitSettings() }} data-testid="add-project-github-setup">Setup Required</button>}
                      </div>
                    )
                  })}
                </div>
              )}
              {!sources && <ActivityIndicator label="Checking available sources" className="text-sm text-dim" live />}
              {githubPending && !gitMissing && <ActivityIndicator label="Checking GitHub availability" className="text-sm text-dim" live />}
              {sources && !source && PICK_IDS.every((id) => !sources[id].available) && <p role="status" className="text-sm text-mut">{VERSION_REASON}</p>}

              {source && (
                <div className="grid grid-cols-[7.5rem_minmax(0,1fr)] items-start gap-x-3 gap-y-3 pt-1">
                  {source === 'local' && (
                    <>
                      <Row id={`${uid}-folder`} label="Folder">
                        <FolderButton id={`${uid}-folder`} value={f.folder} onClick={() => setPicker('folder')} />
                      </Row>
                      <Row id={`${uid}-name`} label="Name">
                        <input id={`${uid}-name`} className="input" value={name} placeholder={f.folder ? folderName(f.folder) : ''}
                          onChange={(e) => patch({ name: e.target.value, nameEdited: true })} autoComplete="off" />
                      </Row>
                    </>
                  )}

                  {source === 'github' && sources?.github.available && (
                    <Row id={`${uid}-search`} label="Repository">
                      <input id={`${uid}-search`} className="input" value={f.query} placeholder="Search your repositories" autoComplete="off"
                        onChange={(e) => patch({ query: e.target.value })}
                        onKeyDown={(e) => { if (e.key === 'Enter') e.preventDefault() }} />
                      {!(repos.error && repos.rows.length === 0) && (
                        <div role="radiogroup" aria-label="Repositories" data-testid="add-project-repos"
                          className="mt-1.5 max-h-44 overflow-y-auto rounded-md border border-line divide-y divide-line">
                          {repos.rows.map((r) => {
                            const on = r.name === f.repo
                            return (
                              <button key={r.name} type="button" role="radio" aria-checked={on} data-repo={r.name} onClick={() => patch({ repo: r.name })}
                                title={r.description || undefined}
                                className={`w-full text-left px-3 py-1.5 flex items-center gap-2 text-sm ${on ? 'bg-hover text-head' : 'text-mut hover:bg-hover hover:text-ink'}`}>
                                <span className="truncate">{r.name}</span>
                                {r.private && <span className="chip shrink-0">Private</span>}
                              </button>
                            )
                          })}
                          {repos.loading && repos.rows.length === 0 && (
                            <div className="px-3 py-2"><ActivityIndicator label="Searching" className="text-xs text-dim" /></div>
                          )}
                          {!repos.loading && repos.rows.length === 0 && (
                            <div className="px-3 py-2 text-xs text-dim">No repositories found</div>
                          )}
                        </div>
                      )}
                      {repos.error && <p role="alert" className="mt-1.5 text-xs text-err">{repos.error}</p>}
                      {pickedHidden && <p className="mt-1.5 text-xs text-mut truncate" data-testid="add-project-repo-picked">Selected: {f.repo}</p>}
                    </Row>
                  )}

                  {source === 'url' && (
                    <Row id={`${uid}-url`} label="URL">
                      <input id={`${uid}-url`} className="input" value={f.url} placeholder="https://github.com/owner/repo.git" autoComplete="off" spellCheck={false}
                        aria-invalid={urlHint ? true : undefined} aria-describedby={urlHint ? `${uid}-url-problem` : undefined}
                        onChange={(e) => patch({ url: e.target.value })} />
                      <FieldProblem id={`${uid}-url-problem`} text={urlHint} />
                    </Row>
                  )}

                  {source !== 'local' && (
                    <>
                      <Row id={`${uid}-parent`} label="Location">
                        <FolderButton id={`${uid}-parent`} value={parent} onClick={() => setPicker('parent')} />
                      </Row>
                      <Row id={`${uid}-name`} label="Name">
                        <input id={`${uid}-name`} className="input" value={name} autoComplete="off"
                          aria-invalid={nameHint ? true : undefined} aria-describedby={nameHint ? `${uid}-name-problem` : undefined}
                          onChange={(e) => patch({ name: e.target.value, nameEdited: true })} />
                        <FieldProblem id={`${uid}-name-problem`} text={nameHint} />
                        {destination && !nameHint && (
                          <p className="mt-1.5 text-xs font-mono text-dim wrap-anywhere" data-testid="add-project-preview">
                            {destination.split(/(?<=[\\/])/).map((part, i) => <Fragment key={i}>{part}<wbr /></Fragment>)}
                          </p>
                        )}
                      </Row>
                    </>
                  )}

                  <Row id={`${uid}-branch`} label="Default branch">
                    <input id={`${uid}-branch`} className="input" value={f.branch} placeholder={source === 'new' ? 'main' : 'Automatic'} autoComplete="off"
                      onChange={(e) => patch({ branch: e.target.value })} />
                  </Row>

                  {showGh && (
                    <>
                      <span aria-hidden="true" />
                      <label className={toggle} title="Use the GitHub CLI for pull requests and CI status">
                        <Switch checked={f.ghStatus} onChange={(on) => patch({ ghStatus: on })} onKeyDown={submitOnEnter} />
                        GitHub status
                      </label>
                    </>
                  )}

                  {source === 'new' && createGhAvailable && (
                    <>
                      <span aria-hidden="true" />
                      <label className={toggle} title="Also create the repository on GitHub with the GitHub CLI and push the first commit">
                        <Switch checked={!!f.createGh} onChange={(on) => patch({ createGh: on })} onKeyDown={submitOnEnter} />
                        Create GitHub repository
                      </label>
                      {createGh && (
                        <>
                          <Row id={`${uid}-gh-repo`} label="GitHub name">
                            <input id={`${uid}-gh-repo`} className="input" value={f.ghRepo} placeholder="owner/name" autoComplete="off" spellCheck={false}
                              aria-invalid={repoHint ? true : undefined} aria-describedby={repoHint ? `${uid}-gh-repo-problem` : undefined}
                              onChange={(e) => patch({ ghRepo: e.target.value })} />
                            <FieldProblem id={`${uid}-gh-repo-problem`} text={repoHint} />
                          </Row>
                          <span aria-hidden="true" />
                          <label className={toggle}>
                            <Switch checked={ghPrivate} onChange={(on) => patch({ ghPrivate: on })} onKeyDown={submitOnEnter} />
                            Private
                          </label>
                        </>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>

            <div className="shrink-0">
              {error && <div role="alert" className="px-5 pt-2.5 text-sm text-err" data-testid="add-project-error">{error}</div>}
              <ModalActions className="px-5 pb-4">
                <button type="button" onClick={onClose} className="btn-secondary" data-testid="add-project-cancel">Cancel</button>
                {source && (
                  <button type="submit" disabled={!canSubmit} aria-busy={busy} className="btn-primary btn-lg" data-testid="add-project-submit">
                    {SUBMIT[source] || SUBMIT.local}
                  </button>
                )}
              </ModalActions>
            </div>
          </form>
        )}
      </Modal>

      {/* 폴더 고르기는 이 창의 형제다 - 이 창의 Tab 가두기에 안 걸리고, 나중에 붙어 위에 선다. 둘 다 `allowScratch={false}`(스크래치는 프로젝트가 아니다) */}
      {picker === 'folder' && (
        <FolderPicker value={f.folder} title="Choose a project folder" hint="It has to be a git repository." allowScratch={false}
          onSelect={(p) => { if (p) patch({ folder: p }); setPicker(null) }} onClose={() => setPicker(null)} />
      )}
      {picker === 'parent' && (
        <FolderPicker value={f.parent || remembered} title="Choose where to put it" hint="" requireGit={false} allowScratch={false}
          onSelect={pickParent} onClose={() => setPicker(null)} />
      )}
    </>
  )
}
