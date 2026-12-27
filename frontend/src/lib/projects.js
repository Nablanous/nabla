// 프로젝트 목록 · Add project 창 · Chat 프로젝트 칩이 쓰는 순수 판정(D224).
//
// React · api.js · 브라우저 전역을 import 하지도 부르지도 않는다 - node 시험이 그대로 불러 표로 잠근다(tests/surface/test_traycer_extras_logic.py).
// 응답의 모양은 라우트(`backend/projects_api.py` · `backend/project_add.py`)가 정한다. 계약이 바뀌면 이 파일과 api.js 를 같은 커밋에서 고친다. 서버가 안 준 값은 지어내지 않는다 -
// 모르는 값은 null 이나 빈 문자열이고 화면이 `—` 로 그린다(R8).

const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key)
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const filled = (v) => typeof v === 'string' && v.trim() !== ''

/* ── 프로젝트 기록 ─────────────────────────────────────────────── */

// 봇 얼굴(agentFaces.js)의 색을 흰 글자가 읽히게 한 단 눌렀다
const LETTER_COLORS = ['#5f80b3', '#4a827f', '#68896a', '#6d7788', '#c06a50', '#bd7587', '#95698f', '#7a70b0']

/** 사진이 없는 프로젝트의 표지(D813) - 이름의 첫 글자와, 이름을 바꿔도 그대로인 색(id 에서 정한다) */
export function letterFace(id, name) {
  const text = String(name || '').normalize('NFC').trim()
  const letter = text.match(/[\p{L}\p{N}]\p{M}*/u)?.[0] || Array.from(text)[0] || '?'
  let seed = 0x811c9dc5                                                       // FNV-1a
  for (const char of String(id || text)) seed = Math.imul(seed ^ char.codePointAt(0), 0x01000193) >>> 0
  return { letter: letter.toUpperCase(), color: LETTER_COLORS[((seed ^ (seed >>> 16)) >>> 0) % LETTER_COLORS.length] }
}

/** 자율 단계 이름(workspace.prd.md §5.2) - 단계 코드는 서버의 `autonomy.stage` 가 정한다 */
export const STAGE_NAMES = Object.freeze({ N0: 'Observe', N1: 'Assist', N2: 'Fix', N3: 'Improve', N4: 'Build' })

/** 프로젝트의 루프를 멈춰 두었는가 - 서버가 `true` 라고 말한 것만 멈춤이다 */
export function isPaused(project) {
  return isObject(project) && isObject(project.autonomy) && project.autonomy.paused === true
}

/** `GET /api/projects` 의 응답 -> 화면이 쓸 수 있는 행. 맨 배열(서버 · `nabla projects list --json` 의 꼴)과 `{ projects }` 를 받는다.
 *  `project_id` · `name` 이 비지 않은 문자열인 행만 남기고, 모양을 모르면 null(읽기 실패로 다룬다). */
export function projectRows(doc) {
  const list = Array.isArray(doc) ? doc : isObject(doc) && Array.isArray(doc.projects) ? doc.projects : null
  if (!list) return null
  return list.filter((p) => isObject(p) && filled(p.project_id) && filled(p.name))
}

/** 열린 PR 수 - 0 이상의 정수만. 아니면 null(`—`) */
export function openPrs(project) {
  const n = isObject(project) ? project.open_prs : null
  return Number.isInteger(n) && n >= 0 ? n : null
}

/** 첫 클론의 경로 - 없으면 ''(`Copy path` 를 그리지 않는다) */
export function clonePath(project) {
  const clones = isObject(project) && Array.isArray(project.clones) ? project.clones : []
  const first = clones[0]
  return isObject(first) && filled(first.path) ? first.path : ''
}

/** 프로젝트가 사는 곳의 짧은 이름 - 원격 열쇠(`github.com/<owner>/<repo>` 같은 `<호스트>/<경로>`, 등록부가 원격 주소를 이렇게 접는다)면 호스트를 뗀
 *  `<owner>/<repo>`, 로컬 열쇠면 첫 클론 폴더의 이름 하나다. 경로 전체는 그리지 않는다(설계 메모 §2 - 경로는 `Copy path` 로만 낸다). 모르면 ''.
 *  `remote` 칸은 원격의 이름(`origin`)이라 쓰지 않는다 */
export function projectSource(project) {
  if (!isObject(project)) return ''
  const key = typeof project.project_key === 'string' ? project.project_key.trim() : ''
  // 원격 열쇠는 서버(`projects.normalize_remote`)의 꼴 `<호스트>[:<포트>]/<경로>` 다 - 호스트는 [a-z0-9.-](점이 없어도 된다), 경로에는 `@` · `:` · `\` 가 없다.
  // 로컬 열쇠(드라이브 · `/` · `\` 로 시작하는 경로)는 이 꼴에 맞지 않는다
  const remote = /^[a-z0-9.-]+(?::\d+)?\/([^\\@:]+)$/i.exec(key)
  if (remote) return remote[1].replace(/\/+$/, '').replace(/\.git$/i, '')
  const base = clonePath(project) || key
  if (/^[a-z]:[\\/]*$/i.test(base)) return ''  // 드라이브 뿌리(`c:` · `c:\`)는 이름이 아니다 - `repo:` 같은 폴더 이름은 그대로다
  const parts = base.split(/[\\/]+/).filter(Boolean)
  return parts.length ? parts[parts.length - 1] : ''
}

/** 거르기 칸을 세우는 프로젝트 수(t2067) - 이보다 적으면 한눈에 다 보인다 */
export const FILTER_FROM = 6

const fold = (text) => (typeof text === 'string' ? text : '').normalize('NFKC').toLowerCase().trim()

/** 프로젝트 거르기(t2067) - 화면에 보이는 것, 곧 이름이나 이름 아래에 곁들인 출처(`projectSourceHint` - 이름이 이미 레포를 말해 줄이 생략된 행은
 *  이름만)에 거르는 글이 들어 있는가. NFKC · 대소문자 무시 · 앞뒤 공백 무시이고 빈 글은 다 맞는다. 경로 전체 · id · 생략된 출처는 견주지 않는다 -
 *  화면에 없는 것으로 거르면 왜 맞았는지 보이지 않는다 */
export function projectMatches(project, query) {
  const needle = fold(query)
  if (!needle) return true
  if (!isObject(project)) return false
  return fold(project.name).includes(needle) || fold(projectSourceHint(project)).includes(needle)
}

// 이름 견주기의 낱말 - NFKC · 소문자, 글자 · 결합 부호 · 숫자가 아닌 것은 띄어쓰기 하나(결합 부호를 지우면 `कि` 와 `कु` 가 같아진다)
const words = (text) => (typeof text === 'string' ? text : '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim()

/** 이름 곁에 곁들일 출처 - 이름이 출처의 마지막 이름을 낱말 그대로 담으면 ''(대부분의 줄은 그대로다 - `api-server` · `Nabla platform`).
 *  낱말의 일부만 겹치면(`Build tools` 와 `ui`) 이름이 레포를 말하는 것이 아니다. 한 글자 · 엉뚱한 이름(한글 자판에서 친 `ㅁ`)도 어느 레포인지 알아보게 한다 */
export function projectSourceHint(project) {
  const source = projectSource(project)
  if (!source) return ''
  const tail = words(source.split('/').pop())
  const name = words(isObject(project) ? project.name : '')
  return tail && ` ${name} `.includes(` ${tail} `) ? '' : source
}

/* ── 마지막 활동(C12) ──────────────────────────────────────────── */

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const pad2 = (n) => String(n).padStart(2, '0')

// 숫자는 epoch 밀리초, 문자열은 ISO 다. 시차가 없는 꼴('2026-10-22T14:02:00')과 날짜만 있는 꼴('2026-10-22')은 지역 시각으로 읽는다
// (날짜만 있는 꼴을 `new Date` 에 맡기면 UTC 자정이라 시간대에 따라 하루 어긋난다)
function readTime(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? new Date(value) : null
  if (!filled(value)) return null
  const s = value.trim()
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s)
  const d = dateOnly ? new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3])) : new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

/** 같은 날 `Today 14:02`(24시간), 어제 `Yesterday`, 같은 해 `Oct 21`, 다른 해 `Oct 21, 2025`, 못 읽으면 `—`.
 *  `iso` 는 문자열만 받고(숫자 · null 은 못 읽은 값이다) `now` 는 숫자 또는 ISO 문자열이다 - 둘 다 지역 시각으로 잰다. 달 이름은 직접 가진 표다(로캘에 기대지 않는다). */
export function activityLabel(iso, now = Date.now()) {
  const at = typeof iso === 'string' ? readTime(iso) : null
  if (!at) return '—'
  const ref = readTime(now) || new Date()
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate())
  // 지역 자정끼리의 차를 일 수로 반올림한다 - 서머타임이 있는 날(23 · 25시간)도 하루로 센다
  const days = Math.round((midnight(ref) - midnight(at)) / 86400000)
  if (days === 0) return `Today ${pad2(at.getHours())}:${pad2(at.getMinutes())}`
  if (days === 1) return 'Yesterday'
  const day = `${MONTHS[at.getMonth()]} ${at.getDate()}`
  return at.getFullYear() === ref.getFullYear() ? day : `${day}, ${at.getFullYear()}`
}

/* ── Add project 창의 길 ───────────────────────────────────────── */

/** 이 판이 모르는 길 · 라우트가 없는 길의 까닭(설계 메모 §3.6) */
export const VERSION_REASON = 'Not available on this version'

/** 창의 네 길 - 순서가 곧 세그먼트 순서이고 켜진 첫 길이 처음 고른 길이다. `id` 는 `POST /api/projects` 의 `source` 값 그대로다 */
export const SOURCES = Object.freeze([
  Object.freeze({ id: 'local', label: 'Open local folder' }),
  Object.freeze({ id: 'github', label: 'Clone from GitHub' }),
  Object.freeze({ id: 'url', label: 'Clone from URL' }),
  Object.freeze({ id: 'new', label: 'Create new' }),
])

// 한 길의 칸 - 서버가 `available: true` 라고 한 것만 켜짐이다(껐다 · 빠졌다 · 모른다는 꺼짐). 까닭은 꺼진 칸에만 있고,
// 서버가 문장을 줬으면 `fromServer` 다(화면은 서버가 준 까닭만 세그먼트 아래에 한 줄로 보인다)
function sourceCell(entry) {
  if (isObject(entry) && entry.available === true) return { available: true, reason: '', fromServer: false }
  const reason = isObject(entry) && filled(entry.reason) ? entry.reason.trim() : ''
  return reason ? { available: false, reason, fromServer: true } : { available: false, reason: VERSION_REASON, fromServer: false }
}

/** `GET /api/projects/sources` 의 응답(§3.2) -> `{ local, github, url, new, createGithub, privateByDefault }`.
 *  `createGithub` 은 새 레포를 GitHub 에도 만드는 능력(응답 최상위의 `create_github`)이고, `privateByDefault` 는 그 기본 공개 범위가 비공개인가다
 *  (서버가 `default_visibility: "public"` 이라고 할 때만 거짓). `doc` 이 null(출처 라우트가 404 거나 읽지 못했다)이면 §3.6 이다 - 목록 라우트가
 *  답했으면(`listAvailable`) 로컬만 켜고 나머지는 이 판이 모르는 길이다. `sources` 칸이 없는 이상한 응답도 같게 읽는다. */
export function addSources(doc, listAvailable) {
  const off = () => ({ available: false, reason: VERSION_REASON, fromServer: false })
  const server = isObject(doc) && isObject(doc.sources) ? doc.sources : null
  if (!server) {
    return {
      local: listAvailable ? { available: true, reason: '', fromServer: false } : off(),
      github: off(), url: off(), new: off(), createGithub: off(), privateByDefault: true,
    }
  }
  const create = isObject(doc.create_github) ? doc.create_github : null
  return {
    local: sourceCell(server.local),
    github: sourceCell(server.github),
    url: sourceCell(server.url),
    new: sourceCell(server.new),
    createGithub: sourceCell(create),
    privateByDefault: !(create && create.default_visibility === 'public'),
  }
}

/** 켜진 첫 길의 id(`SOURCES` 순서) - 하나도 없으면 null */
export function firstAvailable(sources) {
  if (!isObject(sources)) return null
  const hit = SOURCES.find((s) => isObject(sources[s.id]) && sources[s.id].available === true)
  return hit ? hit.id : null
}

/* ── 주소 · 이름 · 받을 자리 ───────────────────────────────────── */

const URL_ENTER = 'Enter a repository URL'
const URL_CREDENTIALS = 'Remove the user name or token from the URL'
const URL_QUERY = 'Remove the query or fragment from the URL'
const URL_OPTION = "A repository URL can't start with -"
const URL_SCHEME = 'Use an https, ssh or git URL'
const SCHEMES = new Set(['https', 'http', 'ssh', 'git', 'git+ssh', 'file'])
const SCHEME_FORM = /^([a-z][a-z0-9+.-]*):\/\/([^/?#\s]*)/i      // scheme://authority
const SCP_FORM = /^git@[A-Za-z0-9.-]+:\S+$/                       // git@host:path - 서버가 받는 scp 꼴은 git 사용자뿐이다
const LOCAL_PATH = /^(?:[A-Za-z]:[\\/]|\/(?!\/))/                 // C:\… · /… - 서버는 절대 로컬 경로도 원격으로 받는다

/** 클론 주소의 문제 한 줄 - 문제가 없으면 ''. 판정의 정본은 서버(`project_add._remote`)이고 이쪽은 사람이 보내기 전에 알아채게 하는 것이다.
 *  비밀이 주소에 실려 설정에 남지 않게 자격(https 의 사용자 정보 · 비밀번호 · ssh 의 `git` 밖의 사용자)과 질의 · 조각 · 옵션 꼴은 여기서도 막고,
 *  호스트 · 경로의 꼴은 서버의 문장에 맡긴다. */
export function urlProblem(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  if (!s) return URL_ENTER
  if (s.startsWith('-')) return URL_OPTION
  const url = SCHEME_FORM.exec(s)
  if (url) {
    const scheme = url[1].toLowerCase()
    const at = url[2].lastIndexOf('@')
    if (at >= 0 && (url[2].slice(0, at) !== 'git' || (scheme !== 'ssh' && scheme !== 'git+ssh'))) return URL_CREDENTIALS
    if (/[?#]/.test(s)) return URL_QUERY
    if (!SCHEMES.has(scheme)) return URL_SCHEME
    return scheme === 'file' || url[2].slice(at + 1) ? '' : URL_ENTER      // 호스트가 없는 `https://` 는 아직 다 치지 않은 것이다
  }
  if (/[?#]/.test(s)) return URL_QUERY
  return SCP_FORM.test(s) || LOCAL_PATH.test(s) ? '' : URL_SCHEME
}

/** 받을 폴더 이름의 기본값 - 주소 경로의 마지막 조각에서 `.git` 을 뺀 것(`git@host:owner/repo.git` 꼴과 절대 로컬 경로도). 경로가 없으면 '' */
export function nameFromUrl(text) {
  const s = (typeof text === 'string' ? text.trim() : '').replace(/[?#].*$/, '')
  const url = /^[a-z][a-z0-9+.-]*:\/\/[^/]*(.*)$/i.exec(s)
  const scp = url ? null : /^[^\s/:@]+@[^\s/:@]+:(.*)$/.exec(s)
  const path = url ? url[1] : scp ? scp[1] : LOCAL_PATH.test(s) ? s : ''
  const last = path.split(/[\\/]/).filter(Boolean).pop() || ''
  return last.replace(/\.git$/i, '')
}

/** 호스트가 정확히 `github.com` 인 https · ssh · scp 꼴 주소인가(`github.com.example` 는 아니다). `GitHub status` 칸을 보일지 정한다 */
export function isGithubUrl(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  const url = /^([a-z][a-z0-9+.-]*):\/\/([^/?#\s]*)/i.exec(s)
  let host = ''
  if (url) {
    const scheme = url[1].toLowerCase()
    if (scheme === 'https' || scheme === 'ssh') host = url[2].slice(url[2].lastIndexOf('@') + 1).replace(/:\d*$/, '')
  } else {
    const scp = /^[^\s/:@]+@([^\s/:@]+):/.exec(s)
    host = scp ? scp[1] : ''
  }
  return host.toLowerCase() === 'github.com'
}

const FOLDER_CHARS = /[\\/:*?"<>|\u0000-\u001f]/
const RESERVED_NAME = /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$/i

/** 새 폴더 이름(클론 · 새로 만들기의 `Name` - 받을 자리의 마지막 조각이다)의 문제 한 줄 - 없으면 ''.
 *  Windows 가 못 쓰는 이름을 서버보다 먼저 알린다(서버도 거절한다). */
export function folderNameProblem(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  if (!s) return 'Enter a name'
  if (s === '.' || s === '..' || FOLDER_CHARS.test(s)) return 'Use a name without \\ / : * ? " < > |'
  if (s.endsWith('.')) return "A name can't end with a dot"
  if (RESERVED_NAME.test(s)) return 'Windows reserves this name'
  return ''
}

const REPOSITORY = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}$/

/** 새로 만들 GitHub 레포 이름(`owner/name`)의 문제 한 줄 - 없으면 ''. 서버(`project_add._REPOSITORY`)와 같은 꼴이다 */
export function repositoryProblem(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  if (!s) return 'Enter owner/name'
  const name = s.split('/')[1]
  return REPOSITORY.test(s) && name !== '.' && name !== '..' ? '' : 'Use owner/name, for example octo/my-project'
}

/** 받을 자리 - 부모 폴더 + 새 폴더 이름(`POST /api/projects` 의 `path`). 부모가 쓰는 구분자를 따른다(드라이브 문자 꼴은 `\`). 둘 중 하나가 비면 '' */
export function destinationPath(parent, name) {
  const p = typeof parent === 'string' ? parent.trim().replace(/[\\/]+$/, '') : ''
  const n = typeof name === 'string' ? name.trim() : ''
  if (!p || !n) return ''
  return `${p}${p.includes('\\') || /^[A-Za-z]:/.test(p) ? '\\' : '/'}${n}`
}

/** `GET /api/projects/github/repositories` 의 응답(§3.5) -> `{ available, reason, rows: [{ name, description, private }] }`.
 *  `available: false` 는 이 PC 의 `gh` 가 없거나 로그인돼 있지 않거나 목록을 못 읽었다는 서버의 말이고 까닭 한 줄이 붙는다. 모양을 모르면 못 읽은 것이다. */
export function repoRows(doc) {
  const failed = (reason) => ({ available: false, reason, rows: [] })
  if (!isObject(doc)) return failed('Could not list GitHub repositories')
  if (doc.available === false) return failed(filled(doc.reason) ? doc.reason.trim() : 'Could not list GitHub repositories')
  const list = Array.isArray(doc.repositories) ? doc.repositories : []
  const rows = list.filter((r) => isObject(r) && filled(r.repository))
    .map((r) => ({ name: r.repository, description: typeof r.description === 'string' ? r.description : '', private: r.private === true }))
  return { available: true, reason: '', rows }
}

/* ── 등록 · 받기 · 만들기 일 ───────────────────────────────────── */

// 서버의 상태(`status`) -> 화면의 상태. 줄 서기(`queued`)도 도는 중이다. 모르는 값도 도는 중으로 읽는다(끝났다고 지어내지 않는다)
const JOB_STATES = { queued: 'running', running: 'running', completed: 'done', failed: 'failed', cancelled: 'cancelled' }
const STAGE_WORDS = { queued: 'Starting', cloning: 'Downloading', initializing: 'Setting up', creating_github: 'Creating on GitHub', registering: 'Registering' }

/** 일(§3.4 - `POST /api/projects` · `GET /api/projects/jobs/{id}` · `DELETE /api/projects/jobs/{id}` 가 같은 꼴로 준다) ->
 *  `{ state, step, progress, project, project_id, error, cleanup }`. `progress` 는 서버의 0 ~ 100 을 그 범위로 접고(없으면 null),
 *  끝난 일의 `project` 는 등록부 기록 그대로다(없으면 null). `cleanup` 은 실패 · 멈춤 뒤 그 일이 만든 폴더를 어떻게 했는지의 서버 문장이다. */
export function jobView(doc) {
  const d = isObject(doc) ? doc : {}
  const project = isObject(d.project) && filled(d.project.project_id) && filled(d.project.name) ? d.project : null
  return {
    state: typeof d.status === 'string' && own(JOB_STATES, d.status) ? JOB_STATES[d.status] : 'running',
    step: typeof d.stage === 'string' ? d.stage : '',
    progress: typeof d.progress === 'number' && Number.isFinite(d.progress) ? Math.min(100, Math.max(0, d.progress)) : null,
    project,
    project_id: project ? project.project_id : '',
    error: filled(d.error) ? d.error.trim() : '',
    cleanup: filled(d.cleanup) ? d.cleanup.trim() : '',
  }
}

/** 일의 진행 글 - `Downloading · 42%` · `Registering · 90%` · `Starting` · `Working`(모르는 단계). 비율은 0 과 100 사이일 때만 붙인다.
 *  멈추는 중인 지역 상태(`cancelling`)는 `Stopping` 이다. */
export function jobLabel(job) {
  const j = isObject(job) ? job : {}
  if (j.state === 'cancelling') return 'Stopping'
  const word = typeof j.step === 'string' && own(STAGE_WORDS, j.step) ? STAGE_WORDS[j.step] : 'Working'
  const p = typeof j.progress === 'number' && Number.isFinite(j.progress) ? Math.round(j.progress) : null
  return p !== null && p > 0 && p < 100 ? `${word} · ${p}%` : word
}

// 길마다 일을 말하는 동사 - 로컬 폴더는 더하기, GitHub · URL 은 받기, 새로 만들기는 만들기다(모르는 길은 받기로 읽는다)
const JOB_VERBS = {
  local: ['Adding', 'adding', 'add'], github: ['Cloning', 'cloning', 'clone'],
  url: ['Cloning', 'cloning', 'clone'], new: ['Creating', 'creating', 'create'],
}

/** 일 하나를 말하는 글 셋 - Workspace 목록의 일 줄과 Add project 창의 일 보기가 같은 문장을 쓴다 */
export function jobLines(job) {
  const j = isObject(job) ? job : {}
  const [doing, done, verb] = typeof j.source === 'string' && own(JOB_VERBS, j.source) ? JOB_VERBS[j.source] : JOB_VERBS.url
  const name = typeof j.name === 'string' ? j.name.trim() : ''
  const tail = name ? ` ${name}` : ''
  return {
    running: `${doing}${tail}`,
    stopped: `Stopped ${done}${tail}`,
    failed: `Could not ${verb}${tail}${filled(j.error) ? ` — ${j.error.trim()}` : ''}`,
  }
}

/* ── 체크아웃 · 대화(프로젝트 화면의 Chats · Worktrees) ─────────── */

/** 경로를 견주는 열쇠 - 구분자는 `/` 하나로, 끝의 `/` 는 뗀다. 드라이브 문자 꼴(Windows)만 대소문자를 접는다(서버의 `os.path.normcase` 가 Windows 에서만 접는다). 비면 '' */
export function pathKey(path) {
  if (!filled(path)) return ''
  const s = path.trim().replace(/[\\/]+/g, '/')
  const trimmed = /^[A-Za-z]:\/$/.test(s) || s === '/' ? s : s.replace(/\/+$/, '')
  return /^[A-Za-z]:/.test(trimmed) ? trimmed.toLowerCase() : trimmed
}

const insideKey = (parent, child) => child === parent || child.startsWith(parent.endsWith('/') ? parent : `${parent}/`)
const lastSegment = (path) => String(path).split(/[\\/]/).filter(Boolean).pop() || String(path)
const byText = (a, b) => (a < b ? -1 : a > b ? 1 : 0)

/** 프로젝트의 체크아웃 - 등록된 클론(`main`)이 먼저이고, 그다음 `GET /api/projects/{id}/worktrees` 의 줄(Nabla 가 만든 것과 git 이 아는 바깥 것)이 브랜치 이름 순이다.
 *  줄 `{ key, path, name, branch, main, managed, missing, state, worktreeId }` - `worktreeId` 는 세션 상태(WP22)의 worktree 열쇠다(클론은 `repo_id`).
 *  경로가 없는 줄과 같은 경로의 두 번째 줄은 버린다. */
export function projectCheckouts(project, worktrees) {
  const out = []
  const seen = new Set()
  const add = (row) => { if (row.key && !seen.has(row.key)) { seen.add(row.key); out.push(row) } }
  const clones = isObject(project) && Array.isArray(project.clones) ? project.clones : []
  for (const c of clones) {
    if (!isObject(c) || !filled(c.path)) continue
    add({ key: pathKey(c.path), path: c.path, name: lastSegment(c.path), branch: '', main: true, managed: false, missing: false, state: '',
      worktreeId: filled(c.repo_id) ? c.repo_id : '' })
  }
  const linked = (Array.isArray(worktrees) ? worktrees : []).filter((w) => isObject(w) && filled(w.path)).map((w) => ({
    key: pathKey(w.path), path: w.path, name: lastSegment(w.path), branch: filled(w.branch) ? w.branch.trim() : '', main: false,
    managed: w.managed === true, missing: w.missing === true, state: filled(w.state) ? w.state : '', worktreeId: filled(w.worktree_id) ? w.worktree_id : '',
  }))
  linked.sort((a, b) => byText((a.branch || a.name).toLowerCase(), (b.branch || b.name).toLowerCase()))
  linked.forEach(add)
  return out
}

/** 경로가 든 체크아웃 - 가장 깊은 것(바깥 worktree 가 클론 안에 있어도 그 worktree 다). 없으면 null */
export function checkoutFor(checkouts, path) {
  const key = pathKey(path)
  if (!key) return null
  let best = null
  for (const c of Array.isArray(checkouts) ? checkouts : []) {
    if (isObject(c) && filled(c.key) && insideKey(c.key, key) && (!best || c.key.length > best.key.length)) best = c
  }
  return best
}

/** 시각(ISO · 시차 없는 지역 시각 · 날짜만 · epoch 밀리초)을 epoch 밀리초로 - 못 읽으면 null. 읽는 규칙은 `activityLabel` 과 같다 */
export const timeOf = (value) => { const d = readTime(value); return d ? d.getTime() : null }

/** 이 프로젝트의 대화 - `GET /api/chat/sessions` 의 요약 가운데 작업 폴더가 프로젝트의 체크아웃 안이거나, 세션 상태(WP22)가 이 프로젝트의 worktree 로 읽은 것.
 *  서버의 세션 상태는 git 을 부르지 않아 바깥 worktree(git 이 아는 것)를 모른다 - 그래서 체크아웃 목록의 경로도 함께 본다.
 *  줄 `{ id, title, agent, updatedAt, workspace, structure, checkout, session }` - `checkout` 은 그 폴더의 체크아웃(모르면 null), `session` 은 세션 상태의 줄(없으면 null).
 *  `workspace`(작업 폴더, 없으면 '') · `structure`(팀 대화의 팀, 없으면 '')는 그 줄의 사실이다. 최근 것이 먼저다. */
export function projectChats({ chats, checkouts, snapshot, projectId } = {}) {
  const sessions = isObject(snapshot) && isObject(snapshot.sessions) ? snapshot.sessions : {}
  const trees = isObject(snapshot) && isObject(snapshot.worktrees) ? snapshot.worktrees : {}
  const out = []
  for (const c of Array.isArray(chats) ? chats : []) {
    if (!isObject(c) || !filled(c.id)) continue
    const key = `chat:${c.id}`
    const session = own(sessions, key) && isObject(sessions[key]) ? sessions[key] : null
    const tree = session && filled(session.worktree_id) && own(trees, session.worktree_id) ? trees[session.worktree_id] : null
    const checkout = checkoutFor(checkouts, c.workspace)
    if (!checkout && !(filled(projectId) && isObject(tree) && tree.project_id === projectId)) continue
    out.push({ id: c.id, title: typeof c.title === 'string' ? c.title.trim() : '', agent: filled(c.agent) ? c.agent : '',
      updatedAt: filled(c.updated_at) ? c.updated_at : '', workspace: filled(c.workspace) ? c.workspace : '', structure: filled(c.structure) ? c.structure : '',
      checkout, session,
      // 봇 대화(D587)의 연 쪽 - 줄의 메타 앞에 그 봇의 이름이 선다(D596). 사람의 대화에는 없다. 얼굴은 그 연결에 묶인 개인 에이전트의 서비스로 고른다(D593)
      ...(isObject(c.operator) ? { operator: c.operator, ...(filled(c.agent_service) ? { agent_service: c.agent_service } : {}) } : {}) })
  }
  return out.sort((a, b) => (timeOf(b.updatedAt) ?? -Infinity) - (timeOf(a.updatedAt) ?? -Infinity))
}

/** 프로젝트의 마지막 활동(ISO) - 세션 상태(WP22)가 이 프로젝트의 worktree 로 읽은 세션들의 `since` 가운데 가장 늦은 것. 없으면 null(`—`) */
export function lastActivityAt(snapshot, projectId) {
  if (!filled(projectId) || !isObject(snapshot) || !isObject(snapshot.sessions) || !isObject(snapshot.worktrees)) return null
  let best = null
  let bestAt = -Infinity
  for (const row of Object.values(snapshot.sessions)) {
    if (!isObject(row) || !filled(row.worktree_id) || !filled(row.since)) continue
    const tree = own(snapshot.worktrees, row.worktree_id) ? snapshot.worktrees[row.worktree_id] : null
    const at = isObject(tree) && tree.project_id === projectId ? timeOf(row.since) : null
    if (at !== null && at > bestAt) { best = row.since; bestAt = at }
  }
  return best
}

/* ── Project settings 창 ────────────────────────────────────────── */

/** GitHub 원격의 프로젝트인가 - 등록부가 GitHub 주소를 `github.com/<owner>/<repo>` 열쇠로 접는다. `GitHub status` 칸을 보일지 정한다 */
export function isGithubProject(project) {
  return isObject(project) && typeof project.project_key === 'string' && project.project_key.startsWith('github.com/')
}

/** 이름 칸의 문제 한 줄 - 없으면 ''. 서버(`projects._text`)와 같은 상한이다 */
export function projectNameProblem(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  if (!s) return 'Enter a name'
  if (s.length > 200) return 'Use at most 200 characters'
  return /[\u0000-\u001f\u007f]/.test(s) ? 'Remove the control characters' : ''
}

/** `PATCH /api/projects/{id}` 의 본문 - 고친 칸만 싣는다. 이름과 소개는 다듬고, 기본 브랜치는 비우면 null(자동 - 원격의 기본 브랜치)이다. 바뀐 것이 없으면 빈 객체 */
export function settingsChanges(project, form) {
  const p = isObject(project) ? project : {}
  const f = isObject(form) ? form : {}
  const out = {}
  const name = typeof f.name === 'string' ? f.name.trim() : ''
  if (name && name !== p.name) out.name = name
  if (typeof f.brief === 'string' && f.brief.trim() !== (typeof p.brief === 'string' ? p.brief : '')) out.brief = f.brief.trim()
  const branch = typeof f.branch === 'string' ? f.branch.trim() : ''
  const current = filled(p.default_branch) ? p.default_branch : null
  if ((branch || null) !== current) out.default_branch = branch || null
  if (typeof f.githubStatus === 'boolean' && f.githubStatus !== (p.github_status === true)) out.github_status = f.githubStatus
  const curAutonomy = isObject(p.autonomy) ? p.autonomy : {}
  const curStage = typeof curAutonomy.stage === 'string' && own(STAGE_NAMES, curAutonomy.stage) ? curAutonomy.stage : 'N1'
  const curPaused = curAutonomy.paused === true
  const nextStage = typeof f.autonomyStage === 'string' && own(STAGE_NAMES, f.autonomyStage) ? f.autonomyStage : curStage
  const nextPaused = typeof f.autonomyPaused === 'boolean' ? f.autonomyPaused : curPaused
  if (nextStage !== curStage || nextPaused !== curPaused) {
    out.autonomy = { stage: nextStage, paused: nextPaused }
  }
  return out
}

/** 옛 Nabla 대화 문서의 마지막 run id - 답 줄의 `run_id` 가운데 마지막이다. Workspace 의 옛 대화 줄이 그 run 을 Runs 에서 연다(D654 - 불변식 5 의 `runs/` 대화 기록은
 *  읽기만 한다). 없으면 '' */
export function lastChatRun(doc) {
  const rows = isObject(doc) && Array.isArray(doc.messages) ? doc.messages : []
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const m = rows[i]
    if (isObject(m) && filled(m.run_id)) return m.run_id
  }
  return ''
}
