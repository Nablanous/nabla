// 실제 백엔드 로그인 스펙이 지우는 파일은 샌드박스 홈의 표지 하나다(`login-sandbox.js`). 그 삭제 앞의 안전 장치가 실제 자격 파일을 못 지우게 막는지 재는 시험 -
// 브라우저도 서버도 안 쓰고, 임시 폴더에 샌드박스와 "진짜 홈" 흉내를 직접 만들어 본다. 실제 사용자 홈 · 설정 폴더는 읽지도 쓰지도 않는다.
// Windows 전용 시험은 같은 폴더의 다른 철자(확장 경로 · 장치 경로 · 관리 공유 UNC · 8.3 짧은 이름 · 대소문자 · 끝의 점)를 흉내 낸다.
import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { SANDBOX_SENTINEL, resetSandboxMark, sandboxProblem } from './login-sandbox.js'

const WIN = process.platform === 'win32'
const made = []
function folder(prefix) {
  const dir = mkdtempSync(join(tmpdir(), prefix))
  made.push(dir)
  return dir
}
// 샌드박스 홈: 경로에 login-e2e 가 들고(기본), 표지가 있다. `.claude\.credentials.json` 표지는 시험이 필요하면 만든다.
function sandbox({ marker = true } = {}) {
  const dir = join(folder('login-e2e-guard-'), 'home')
  mkdirSync(dir, { recursive: true })
  if (marker) writeFileSync(join(dir, SANDBOX_SENTINEL), '')
  return dir
}
// 진짜 홈 흉내 - 자격 파일 하나가 든 폴더. 실제 사용자 폴더가 아니다. 이름에 login-e2e 를 넣어, 시험이 이름 규칙이 아니라 "실제 홈 제외" 규칙을 재게 한다.
function fakeRealHome() {
  const dir = folder('login-e2e-stand-in-real-home-')
  mkdirSync(join(dir, '.claude'), { recursive: true })
  writeFileSync(join(dir, '.claude', '.credentials.json'), '{"stand-in":"not a real credential"}')
  return dir
}
// 이름 · 표지 규칙을 다 통과하는 "실제 홈 흉내" - 별칭 시험이 오직 별칭 규칙만 재도록. 마지막 조각이 8자를 넘어 Windows 가 8.3 짧은 이름을 만든다.
function markedStandIn() {
  const home = join(folder('login-e2e-alias-'), 'stand-in-real-home')
  mkdirSync(join(home, '.claude'), { recursive: true })
  writeFileSync(join(home, SANDBOX_SENTINEL), '')
  const mark = join(home, '.claude', '.credentials.json')
  writeFileSync(mark, '{"stand-in":"synthetic only"}')
  return { home, mark }
}
const shortPathOf = (dir) => {
  try {
    const ps = join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    const cmd = `(New-Object -ComObject Scripting.FileSystemObject).GetFolder('${dir.replaceAll("'", "''")}').ShortPath`
    return execFileSync(ps, ['-NoProfile', '-NonInteractive', '-Command', cmd], { encoding: 'utf8', timeout: 30_000 }).trim()
  } catch {
    return ''
  }
}
const OFF = { realHomes: [], configDir: undefined }       // 이 프로세스의 실제 홈은 비교 대상에서 뺀다(시험이 사용자 환경에 기대지 않게)

test.afterAll(() => { for (const dir of made) rmSync(dir, { recursive: true, force: true }) })

test('an unset or unmarked or oddly named folder is not a sandbox', () => {
  expect(sandboxProblem('', OFF)).toContain('not set')
  expect(sandboxProblem(undefined, OFF)).toContain('not set')
  expect(sandboxProblem(join('relative', 'login-e2e', 'home'), OFF)).toContain('not an absolute path')
  const plain = join(folder('plain-'), 'home')
  mkdirSync(plain)
  writeFileSync(join(plain, SANDBOX_SENTINEL), '')
  expect(sandboxProblem(plain, OFF)).toContain('login-e2e')                     // 표지가 있어도 이름 규칙(가짜 스크립트의 안전 장치와 같다)이 먼저다
  expect(sandboxProblem(sandbox({ marker: false }), OFF)).toContain(SANDBOX_SENTINEL)
  expect(sandboxProblem(sandbox(), OFF)).toBe('')
})

test('the marker must be a regular file', () => {
  const home = sandbox({ marker: false })
  mkdirSync(join(home, SANDBOX_SENTINEL))                                          // 같은 이름의 폴더는 표지가 아니다
  mkdirSync(join(home, '.claude'))
  const mark = join(home, '.claude', '.credentials.json')
  writeFileSync(mark, '{}')
  expect(sandboxProblem(home, OFF)).toContain('not a regular file')
  expect(() => resetSandboxMark(home, OFF)).toThrow(/Refusing to touch files/)
  expect(existsSync(mark)).toBe(true)
})

test('the real home and the real config folder are refused even when they look like a sandbox', () => {
  const home = sandbox()
  expect(sandboxProblem(home, { realHomes: [home], configDir: undefined })).toContain('real home')
  const sameTarget = sandbox()
  mkdirSync(join(sameTarget, '.claude'))
  expect(sandboxProblem(sameTarget, { realHomes: [], configDir: join(sameTarget, '.claude') })).toContain('real credentials')
})

test('a .claude folder that links outside the sandbox is refused and nothing is deleted', () => {
  const home = sandbox()
  const realHome = fakeRealHome()
  symlinkSync(join(realHome, '.claude'), join(home, '.claude'), 'junction')       // 샌드박스의 .claude 가 진짜 폴더를 가리킨다
  const real = join(realHome, '.claude', '.credentials.json')
  expect(sandboxProblem(home, OFF)).toContain('outside the sandbox')
  expect(() => resetSandboxMark(home, OFF)).toThrow(/Refusing to touch files/)
  expect(existsSync(real)).toBe(true)                                              // 진짜 쪽 파일은 그대로다
  // 링크를 풀면(샌드박스 안의 진짜 폴더) 지울 수 있다 - 규칙이 링크만 겨냥함을 확인한다
  const clean = sandbox()
  mkdirSync(join(clean, '.claude'))
  writeFileSync(join(clean, '.claude', '.credentials.json'), '{}')
  expect(resetSandboxMark(clean, OFF)).toContain('.credentials.json')
  expect(existsSync(join(clean, '.claude', '.credentials.json'))).toBe(false)
})

test('a sandbox that is really the stand-in real home through a link is refused', () => {
  const realHome = fakeRealHome()
  const parent = folder('login-e2e-link-')
  const home = join(parent, 'home')
  symlinkSync(realHome, home, 'junction')                                          // 이름은 login-e2e 인데 실제로는 진짜 홈
  writeFileSync(join(home, SANDBOX_SENTINEL), '')                                  // (표지를 심어도)
  expect(sandboxProblem(home, { realHomes: [realHome], configDir: undefined })).toContain('real home')
  expect(() => resetSandboxMark(home, { realHomes: [realHome], configDir: undefined })).toThrow(/Refusing to touch files/)
  expect(existsSync(join(realHome, '.claude', '.credentials.json'))).toBe(true)
})

test('a linked parent folder does not make a clean sandbox look like it escapes', () => {
  // 첫 실행에는 `.claude` 가 아직 없다. 아직 없는 경로를 링크 해석 없이 비교하면 임시 폴더가 링크인 환경에서 같은 곳이 다른 문자열이 되어 멀쩡한 샌드박스를 거절한다.
  const realParent = folder('login-e2e-real-')
  const viaLink = join(folder('link-holder-'), 'login-e2e-link')
  symlinkSync(realParent, viaLink, 'junction')
  const home = join(viaLink, 'home')
  mkdirSync(home)
  writeFileSync(join(home, SANDBOX_SENTINEL), '')
  expect(existsSync(join(home, '.claude'))).toBe(false)
  expect(sandboxProblem(home, OFF)).toBe('')
})

test('a link named like a sandbox that points to a plainly named folder is refused', () => {
  // 적은 철자에만 login-e2e 가 있고 실제 위치에는 없으면, 이름 규칙은 실제 위치를 지키지 못한다 - 정식 경로에도 같은 이름을 요구한다.
  const target = join(folder('plain-target-'), 'home')
  mkdirSync(target)
  writeFileSync(join(target, SANDBOX_SENTINEL), '')
  const viaLink = join(folder('link-holder-'), 'login-e2e-link')
  symlinkSync(join(target, '..'), viaLink, 'junction')
  const home = join(viaLink, 'home')
  expect(sandboxProblem(home, OFF)).toContain('has no login-e2e folder')
})

test('refusing happens before anything is removed', () => {
  const home = sandbox({ marker: false })
  mkdirSync(join(home, '.claude'))
  const mark = join(home, '.claude', '.credentials.json')
  writeFileSync(mark, '{}')
  expect(() => resetSandboxMark(home, OFF)).toThrow(/Refusing to touch files/)
  expect(existsSync(mark)).toBe(true)                                              // 표지 파일이 없는 폴더에서는 샌드박스 표지 파일조차 안 지운다
})

// ── Windows 별칭: 같은 폴더의 다른 철자는 이름 비교를 빠져나간다 (리뷰 라운드 2 R2-P2-1) ──────────────────────
test.describe('Windows spellings of the excluded home', () => {
  test.skip(!WIN, 'these spellings only exist on Windows')

  test('extended-length, device and UNC spellings are refused by their form alone', () => {
    const { home, mark } = markedStandIn()
    const opts = { realHomes: [home], configDir: undefined }
    const rest = home.slice(2)                                                      // "C:" 뒤
    const spellings = [
      `\\\\?\\${home}`,                                                             // 확장 경로
      `\\\\.\\${home}`,                                                             // 장치 경로
      `\\\\localhost\\${home[0]}$${rest}`,                                           // 같은 디스크의 관리 공유
      `//localhost/${home[0]}$${rest.replaceAll('\\', '/')}`,
    ]
    for (const alias of spellings) {
      expect(sandboxProblem(alias, opts), alias).toContain('UNC, device or extended-length')
      expect(() => resetSandboxMark(alias, opts), alias).toThrow(/Refusing to touch files/)
      expect(existsSync(mark), alias).toBe(true)                                    // 진짜(흉내) 자격 파일은 그대로다
    }
  })

  test('an 8.3 short-name spelling of the excluded home or config folder is refused', () => {
    const { home, mark } = markedStandIn()
    const short = shortPathOf(home)
    test.skip(!short || short.toLowerCase() === home.toLowerCase(), 'this volume made no 8.3 short name for the fixture')
    // 후보가 별칭인 경우: 같은 폴더를 마지막 조각만 짧은 이름으로 적어 와도 같은 폴더다(상위 폴더 이름은 그대로라 이름 규칙은 통과하고, 제외 규칙만 거절할 수 있다)
    const alias = join(dirname(home), basename(short))
    expect(alias.toLowerCase()).not.toBe(home.toLowerCase())
    expect(sandboxProblem(alias, { realHomes: [home], configDir: undefined })).toContain('real home')
    expect(() => resetSandboxMark(alias, { realHomes: [home], configDir: undefined })).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
    // 제외 목록이 별칭인 경우: 실제 홈 · 설정 폴더를 짧은 이름으로 적어도 같은 폴더다
    expect(sandboxProblem(home, { realHomes: [short], configDir: undefined })).toContain('real home')
    expect(sandboxProblem(home, { realHomes: [], configDir: join(short, '.claude') })).toContain('real credentials')
    expect(() => resetSandboxMark(home, { realHomes: [], configDir: join(short, '.claude') })).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
  })

  test('an extended-length spelling of the excluded config folder is still the same folder', () => {
    const { home, mark } = markedStandIn()
    expect(sandboxProblem(home, { realHomes: [], configDir: `\\\\?\\${join(home, '.claude')}` })).toContain('real credentials')
    expect(sandboxProblem(home, { realHomes: [`\\\\?\\${home}`], configDir: undefined })).toContain('real home')
    expect(() => resetSandboxMark(home, { realHomes: [], configDir: `\\\\?\\${join(home, '.claude')}` })).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
  })

  // 네이티브 realpath 는 localhost 관리 공유(UNC)로 적은 **제외 항목**의 철자를 그대로 두므로(후보의 드라이브 경로와 문자열이 다르다), 이 경우를 거절하는 것은 폴더 식별자 비교(볼륨 + 파일 번호)뿐이다.
  // 식별자 비교만 지우면 위의 시험은 모두 통과하므로 이 둘이 그것을 따로 잡는다(3라운드 리뷰 R3-P2-1).
  const adminShare = (home) => `\\\\localhost\\${home[0]}$${home.slice(2)}`

  test('an excluded home written as a localhost UNC share is still the same folder', () => {
    const { home, mark } = markedStandIn()
    const unc = adminShare(home)
    test.skip(!existsSync(unc), 'the administrative share of this disk is not available on this machine')
    const opts = { realHomes: [unc], configDir: undefined }
    expect(sandboxProblem(home, opts)).toContain('real home')
    expect(() => resetSandboxMark(home, opts)).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
  })

  test('an excluded config folder written as a localhost UNC share is still the same folder', () => {
    const { home, mark } = markedStandIn()
    const unc = adminShare(home)
    test.skip(!existsSync(unc), 'the administrative share of this disk is not available on this machine')
    const opts = { realHomes: [], configDir: join(unc, '.claude') }
    expect(sandboxProblem(home, opts)).toContain('real credentials')
    expect(() => resetSandboxMark(home, opts)).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
  })

  test('a different letter case and a trailing dot or space are the same folder to Windows and are refused', () => {
    const { home, mark } = markedStandIn()
    const opts = { realHomes: [home], configDir: undefined }
    const upper = join(dirname(home), basename(home).toUpperCase())                  // 마지막 조각의 대소문자만 다르다(상위 폴더 이름은 그대로라 이름 규칙은 통과한다)
    expect(upper).not.toBe(home)
    expect(sandboxProblem(upper, opts)).toContain('real home')
    for (const alias of [`${home}.`, `${home} `]) {
      expect(sandboxProblem(alias, opts), JSON.stringify(alias)).toContain('ending in a dot or space')
    }
    expect(() => resetSandboxMark(upper, opts)).toThrow(/Refusing to touch files/)
    expect(existsSync(mark)).toBe(true)
  })
})
