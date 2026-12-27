// 관리형 프로젝트의 화면 쪽 판정(D747) - Workspace 의 원클릭 만들기 · 첫 프롬프트 제목 · 머리의 이름 바꾸기가 같이 쓴다.
// 서버 계약(PR #978): `POST /api/projects` `{source: 'managed', request_id, org_id?}` → 200 `{project}`. `request_id` 는 소문자 16진 32자이고 같은 키를 다시 보내면
// 같은 프로젝트를 돌려준다(조직 배정이 남았으면 그것만 다시 한다). 그래서 답을 잃은 실패 · 503 · 5xx 뒤의 다시 보내기만 같은 키를 쓰고, 4xx(키 · 자리 · 권한의 거절)
// 뒤에는 새 키로 시작한다. 기록의 `managed.name_source` 는 `default`(Untitled project) · `prompt`(첫 프롬프트가 지은 이름) · `manual`(사람이 고친 이름)이다.
// `PATCH /api/projects/{id}` `{first_prompt}` 은 서버가 `default` 일 때만 이름을 바꾸지만, 화면도 그때만 보낸다 - 사람이 고친 이름을 덮지 않는 약속을 두 곳이 지킨다.

export const UNTITLED = 'Untitled project'
const NAME_SOURCES = new Set(['default', 'prompt', 'manual'])
const HEX = '0123456789abcdef'

/** 원클릭 만들기의 요청 열쇠 - 소문자 16진 32자(16바이트 난수). `source` 는 시험이 주는 대역이다(`getRandomValues` 하나만 쓴다) */
export function managedRequestId(source = globalThis.crypto) {
  const bytes = new Uint8Array(16)
  source.getRandomValues(bytes)
  let out = ''
  for (const b of bytes) out += HEX[b >> 4] + HEX[b & 15]
  return out
}

const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

/** 등록부 기록이 관리형 프로젝트인가 - 서버가 `managed` 칸을 싣는다 */
export const isManaged = (project) => isObject(project) && isObject(project.managed)

/** 이름의 출처(`default` · `prompt` · `manual`) - 관리형이 아니거나 모르는 값이면 null */
export function nameSource(project) {
  const value = isManaged(project) ? project.managed.name_source : null
  return NAME_SOURCES.has(value) ? value : null
}

/** 첫 프롬프트로 이름을 제안할 때인가 - 아직 `Untitled project` 그대로인 관리형 프로젝트뿐이다 */
export const wantsPromptTitle = (project) => nameSource(project) === 'default'

/** 조직 배정이 끝나지 않았다(서버가 같은 키의 다시 보내기로 마저 한다) - 그동안은 초대 링크를 만들 수 없다 */
export const assignmentPending = (project) => isManaged(project) && project.managed.assignment_pending === true

/** 만들기의 실패가 같은 키로 다시 보낼 실패인가 - 답을 잃었다(상태 없음) · 503 · 그 밖의 5xx. 4xx 는 같은 키로 보내도 같은 답이다 */
export const retrySameKey = (error) => !(error && Number.isInteger(error.status) && error.status > 0 && error.status < 500)

/** 이름 칸의 글 - 앞뒤 빈칸을 걷는다. 비었으면 빈 글(바꾸지 않는다) */
export const cleanName = (text) => (typeof text === 'string' ? text.trim() : '')

/** 이름을 바꿀 때인가 - 비지 않았고 지금 이름과 다르다 */
export const nameChanged = (text, current) => {
  const next = cleanName(text)
  return next !== '' && next !== (typeof current === 'string' ? current : '')
}

// 머리 · 목록의 `Create project` 곁 메뉴가 여는 다른 길 - Create project 창의 그 길 폼으로 바로 연다(창의 `initialSource`). 꺼진 길은 창이 까닭과 함께 첫 단계로 연다
export const ADD_FROM = Object.freeze([
  Object.freeze({ id: 'new', label: 'New project…', title: 'Start a new Git repository from a name' }),
  Object.freeze({ id: 'local', label: 'Local folder…', title: 'Add a repository that is already on this computer' }),
  Object.freeze({ id: 'url', label: 'Git URL…', title: 'Clone a repository from a URL' }),
  Object.freeze({ id: 'github', label: 'GitHub repository…', title: 'Clone one of your GitHub repositories' }),
])
