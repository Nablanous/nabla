// 실제 백엔드 로그인 스펙(agent-login-terminal-real.spec.js)이 지우는 파일은 **샌드박스 홈의 표지 하나**뿐이다. 그 한 번의 삭제가 진짜 자격 파일을 지우지 않게,
// 지우기 직전마다 이 모듈이 샌드박스임을 증명한다. 환경 변수 하나가 틀리거나, `.claude` 가 링크로 실제 폴더를 가리키거나, 실제 홈의 **다른 철자**(Windows 의
// 확장 경로 `\\?\` · 관리 공유 UNC · 8.3 짧은 이름 · 대소문자 · 끝의 점)로 와도 거절하고, 확인하지 못하면 지우지 않는다(fail closed).
import { lstatSync, realpathSync, rmSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import { basename, dirname, isAbsolute, join, resolve, sep } from 'node:path'

// 격리 인스턴스를 만든 쪽이 샌드박스 홈에 놓는 빈 **일반 파일**(폴더 · 링크는 안 된다). 실제 홈에는 없다.
export const SANDBOX_SENTINEL = '.nabla-login-e2e-sandbox'

const WIN = process.platform === 'win32'
const norm = (p) => (WIN ? p.toLowerCase() : p)
const hasSandboxName = (p) => p.split(sep).some((part) => part.includes('login-e2e'))
const isInside = (child, root) => norm(child).startsWith(norm(root) + sep)

// 읽거나 풀지 못해 판정할 수 없다는 뜻 - 호출부는 이것을 "샌드박스가 아니다" 로 읽는다.
class Unverifiable extends Error {}

// 철자만으로 믿을 수 없는 경로. 샌드박스 홈은 일반 로컬 절대 경로여야 하고, Windows 가 같은 폴더의 다른 이름으로 풀어 주는 철자는 받지 않는다.
function spellingProblem(p) {
  if (typeof p !== 'string' || !p) return 'is empty'
  if (p.includes('\0')) return 'contains a NUL character'
  if (!isAbsolute(p)) return 'is not an absolute path'
  if (!WIN) return ''
  if (/^[\\/]{2}/.test(p)) return 'is a UNC, device or extended-length path (use a plain drive path)'
  if (!/^[A-Za-z]:[\\/]/.test(p)) return 'is not a plain drive path'
  if (p.slice(2).includes(':')) return 'has a stream or drive marker after the drive letter'
  if (p.split(/[\\/]+/).some((seg) => seg !== '.' && seg !== '..' && /[. ]$/.test(seg))) return 'has a folder name ending in a dot or space (Windows strips it)'
  return ''
}

// 링크 · 8.3 이름 · 대소문자를 운영체제가 정한 정식 경로로 푼다. 아직 없는 경로(첫 실행의 `.claude`)는 존재하는 가장 깊은 조상을 풀고 나머지를 붙인다.
// 없다는 오류(ENOENT · ENOTDIR)가 아닌 다른 오류(권한 · 순환 링크 ...)는 건너뛰지 않고 판정 불가로 올린다.
function canon(p) {
  const full = resolve(p)
  try {
    return realpathSync.native(full)
  } catch (e) {
    if (e.code !== 'ENOENT' && e.code !== 'ENOTDIR') throw new Unverifiable(`cannot resolve ${full} (${e.code || e.message})`)
  }
  const parent = dirname(full)
  if (parent === full) throw new Unverifiable(`no existing parent for ${full}`)
  return join(canon(parent), basename(full))
}

// 같은 폴더인지는 이름이 아니라 (볼륨, 파일 번호)로도 본다 - 어떤 철자로 와도 같은 폴더는 같은 번호다. 없는 경로는 null.
function identity(p) {
  let st
  try {
    st = statSync(p, { bigint: true })
  } catch (e) {
    if (e.code === 'ENOENT' || e.code === 'ENOTDIR') return null
    throw new Unverifiable(`cannot stat ${p} (${e.code || e.message})`)
  }
  if (st.ino === 0n) throw new Unverifiable(`${p} has no stable file identity on this file system`)
  return `${st.dev}:${st.ino}`
}

// 샌드박스가 아닌 까닭을 돌려준다(맞으면 ''). 규칙:
//   · 홈은 일반 로컬 절대 경로다(UNC · 장치 · 확장 경로 · 점/공백으로 끝나는 이름 · 스트림 표지는 철자만으로 거절)
//   · 경로에 `login-e2e` 가 든 폴더 이름이 있다 - 적은 철자와 정식 경로 둘 다(가짜 로그인 스크립트의 안전 장치와 같은 규칙)
//   · 표지가 **일반 파일**로 있다
//   · 이 사용자의 실제 홈이 아니다 · `.claude` 가 실제 자격 폴더(홈의 `.claude` 또는 CLAUDE_CONFIG_DIR)가 아니다 - 정식 경로와 폴더 식별자 둘 다로 비교한다
//   · `.claude` 폴더가 링크나 정션으로 샌드박스 밖을 가리키지 않는다
//   · 위 어느 것이든 읽거나 풀지 못하면 거절한다
// `realHomes` · `configDir` 는 시험이 실제 홈 후보를 바꿔 끼울 수 있게 뺐다(기본은 이 프로세스의 것).
export function sandboxProblem(home, { realHomes = [homedir(), process.env.USERPROFILE, process.env.HOME], configDir = process.env.CLAUDE_CONFIG_DIR } = {}) {
  if (!home) return 'NABLA_E2E_FAKE_CLAUDE_HOME is not set'
  const spelled = spellingProblem(home)
  if (spelled) return `${home} ${spelled}`
  const dir = resolve(home)
  if (!hasSandboxName(dir)) return `${dir} has no login-e2e folder in its path`
  try {
    const sentinel = join(dir, SANDBOX_SENTINEL)
    let mark = null
    try {
      mark = lstatSync(sentinel)
    } catch (e) {
      if (e.code !== 'ENOENT' && e.code !== 'ENOTDIR') throw new Unverifiable(`cannot inspect ${sentinel} (${e.code || e.message})`)
    }
    if (!mark) return `${dir} has no ${SANDBOX_SENTINEL} marker (the isolated-instance setup creates it)`
    if (!mark.isFile()) return `${sentinel} is not a regular file`

    const root = canon(dir)
    if (!hasSandboxName(root)) return `${dir} resolves to ${root}, which has no login-e2e folder in its path`
    const rootId = identity(root)
    const homes = realHomes.filter(Boolean)
    for (const h of homes) {
      const hc = canon(h)
      if (norm(hc) === norm(root) || (rootId && rootId === identity(hc))) return `${dir} is the real home folder`
    }

    const folder = join(dir, '.claude')
    const folderCanon = canon(folder)
    if (!isInside(folderCanon, root)) return `${folder} resolves outside the sandbox`
    const folderId = identity(folderCanon)
    for (const f of [...homes.map((h) => join(h, '.claude')), ...(configDir ? [configDir] : [])]) {
      const fc = canon(f)
      if (norm(fc) === norm(folderCanon) || (folderId && folderId === identity(fc))) return `${folder} is the real credentials folder`
    }
    return ''
  } catch (e) {
    return `could not verify the sandbox (${e.message || e.code})`
  }
}

// 샌드박스 홈의 로그인 표지를 지운다 - 샌드박스가 아니면 **아무것도 지우지 않고** 던진다. 이 스펙에서 파일을 지우는 곳은 여기 하나다.
// 확인한 정식 경로를 지운다(적은 철자가 아니라).
export function resetSandboxMark(home, options) {
  const problem = sandboxProblem(home, options)
  if (problem) throw new Error(`Refusing to touch files: NABLA_E2E_FAKE_CLAUDE_HOME is not an isolated sign-in sandbox - ${problem}`)
  const mark = join(canon(resolve(home)), '.claude', '.credentials.json')
  rmSync(mark, { force: true })
  return mark
}
