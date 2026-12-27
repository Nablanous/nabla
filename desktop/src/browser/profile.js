'use strict'
// 웹 탭의 프로필 폴더(D188 4 · D189 10) — 로그인 쿠키 · 저장소 · 캐시 · 탭 파일이 사는 자리를 이 계정 전용으로 준비한다. 자리는
// 백엔드 데이터 뿌리 밖의 형제(`layout.browserProfile`)이고, 상속을 끊은 DACL 로 이 계정 · SYSTEM · Administrators 에만 모든 권한을 준다
// (백엔드 `hostpath.acl_command` 와 같은 꼴). 이 기계의 `%LOCALAPPDATA%` 는 다른 로컬 계정 하나에 읽기를 물려준다(2026-10-16 실측) —
// 상속을 그대로 두면 그 계정이 쿠키 폴더를 읽는다.
//
// 새로 만들 때는 옆에 임시 이름으로 만들어 권한을 먼저 건 뒤 이름을 바꿔 넣는다 — 그 이름으로는 처음부터 좁힌 권한으로만 보인다. 이미
// 있으면 링크 · 정션 · 파일을 거절하고, 상속이 살아 있거나 남의 허락 ACE 가 있으면 다시 좁힌다. 판정은 `icacls /save` 가 내는 SDDL 로
// 한다 — 계정 이름은 현지화되지만 SDDL 의 SID 와 표지는 언어와 무관하다. 확인 한 번이 도구 둘을 띄워 수백 ms 라 비동기로 돈다(셸의 주
// 프로세스를 막지 않는다). 같은 OS 계정의 프로세스는 막지 못한다(D189 의 남는 한계). electron 을 import 하지 않는다 — 판정 함수
// (`daclProblems`)는 순수라 node 시험이 잰다.
const { execFile } = require('node:child_process')
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

// 이 계정 밖에서 허락을 받아도 되는 둘 — SYSTEM · Administrators(SDDL 의 별칭과 SID 두 꼴)
const TRUSTED = new Set(['SY', 'S-1-5-18', 'BA', 'S-1-5-32-544'])
// SDDL 이 SID 대신 쓰는 별칭 가운데 폴더에 붙을 만한 것 — icacls 의 `/remove` 는 별칭을 받지 않아 SID 로 바꿔 넘긴다. 표에 없는 별칭이
// 남으면 걷지 못한 것으로 보고 실패한다.
const ALIAS_SID = Object.freeze({
  WD: 'S-1-1-0', AU: 'S-1-5-11', BU: 'S-1-5-32-545', BG: 'S-1-5-32-546', PU: 'S-1-5-32-547', IU: 'S-1-5-4', NU: 'S-1-5-2',
  AN: 'S-1-5-7', CO: 'S-1-3-0', CG: 'S-1-3-1', OW: 'S-1-3-4', SU: 'S-1-5-6', LS: 'S-1-5-19', NS: 'S-1-5-20', RC: 'S-1-5-12',
  AC: 'S-1-15-2-1',
})

function failure(code) {
  return Object.assign(new Error(`the web tab profile is not usable (${code})`), { code })
}

function system32(exe) {
  const root = process.env.SystemRoot || process.env.windir
  return path.join(root && path.isAbsolute(root) ? root : 'C:\\Windows', 'System32', exe)
}

// 시스템 도구는 이름으로 찾지 않고 System32 의 전체 경로로 부른다(작업 폴더의 같은 이름 실행 파일을 부르지 않게). 종료 코드가 0 이면 출력.
function run(exe, args) {
  return new Promise((resolve) => {
    execFile(system32(exe), args, { windowsHide: true, timeout: 30_000, encoding: 'buffer' }, (err, stdout) => {
      resolve(err ? null : stdout)
    })
  })
}

async function currentSid() {
  const out = await run('whoami.exe', ['/user', '/fo', 'csv', '/nh'])
  const m = /"(S-1-[0-9-]+)"\s*$/m.exec(out ? out.toString('utf8') : '')
  return m ? m[1] : null
}

// SDDL 의 DACL 이 이 계정 전용인가 — 문제 목록(비었으면 전용이다).
//   'unreadable'      DACL 을 읽지 못했다
//   'inherits'        상속이 살아 있다(보호 표지 P 가 없다)
//   'inherited-ace'   상속된 ACE 가 남아 있다
//   'foreign:<SID>'   이 계정 · SYSTEM · Administrators 밖의 허락 ACE(SDDL 의 별칭 그대로 — WD 따위)
function daclProblems(sddl, sid) {
  const m = /D:([A-Z]*)((?:\([^)]*\))*)/.exec(String(sddl || ''))
  if (!m || !sid) return ['unreadable']
  const problems = []
  if (!m[1].includes('P')) problems.push('inherits')
  for (const ace of m[2].match(/\([^)]*\)/g) || []) {
    const [type, flags = '', , , , who = ''] = ace.slice(1, -1).split(';')
    if ((flags.match(/../g) || []).includes('ID') && !problems.includes('inherited-ace')) problems.push('inherited-ace')
    if (type !== 'D' && who !== sid && !TRUSTED.has(who)) problems.push(`foreign:${who}`)
  }
  return problems
}

// 그 폴더 하나의 DACL 을 SDDL 로 읽는다 — `icacls /save` 는 파일로만 내므로 임시 파일 하나를 쓰고 지운다(SID 와 권한뿐이다)
async function readDacl(dir) {
  const tmp = path.join(os.tmpdir(), `nabla-acl-${process.pid}-${crypto.randomBytes(4).toString('hex')}.txt`)
  try {
    if (!(await run('icacls.exe', [dir, '/save', tmp, '/Q']))) return null
    const text = (await fs.promises.readFile(tmp)).toString('utf16le').replace(/^\uFEFF/, '')
    return text.split(/\r?\n/).find((line) => line.startsWith('D:')) || null
  } catch {
    return null
  } finally {
    await fs.promises.rm(tmp, { force: true }).catch(() => {})
  }
}

// 상속을 끊고 이 계정 · SYSTEM · Administrators 에 모든 권한을 준다(하위 폴더 · 파일로 물려준다). 상속받던 ACE 는 이것으로 사라진다.
async function restrict(dir, sid) {
  return Boolean(await run('icacls.exe', [dir, '/inheritance:r', '/grant:r', `*${sid}:(OI)(CI)F`, '*S-1-5-18:(OI)(CI)F',
    '*S-1-5-32-544:(OI)(CI)F', '/Q']))
}

// 상속을 끊은 뒤에도 남은 남의 허락 ACE(누가 명시로 붙인 것)를 걷는다
async function removeForeign(dir, problems) {
  const sids = problems.filter((p) => p.startsWith('foreign:')).map((p) => p.slice('foreign:'.length))
    .map((who) => (who.startsWith('S-') ? who : ALIAS_SID[who] || null))
  if (!sids.length) return true
  if (sids.includes(null)) return false
  return Boolean(await run('icacls.exe', [dir, '/remove:g', ...sids.map((who) => `*${who}`), '/Q']))
}

async function makePrivate(dir, sid) {
  if (!daclProblems(await readDacl(dir), sid).length) return
  if (!(await restrict(dir, sid))) throw failure('profile-acl')
  let problems = daclProblems(await readDacl(dir), sid)
  if (problems.length && !(await removeForeign(dir, problems))) throw failure('profile-acl')
  problems = daclProblems(await readDacl(dir), sid)
  if (problems.length) throw failure('profile-acl')
}

async function lstatOrNull(target) {
  try {
    return await fs.promises.lstat(target)
  } catch (err) {
    if (err.code === 'ENOENT') return null
    throw err
  }
}

// 프로필 폴더를 이 계정 전용으로 준비하고 그 경로를 돌려준다. 못 하면 Error(code: 'profile-link' · 'profile-not-folder' ·
// 'profile-acl') — 부르는 쪽은 웹 칸을 열지 않는다(검증하지 못한 폴더에 로그인을 두지 않는다).
async function ensurePrivateProfile(dir) {
  if (process.platform !== 'win32') {
    await fs.promises.mkdir(dir, { recursive: true, mode: 0o700 })
    const st = await fs.promises.lstat(dir)
    if (st.isSymbolicLink()) throw failure('profile-link')
    if (!st.isDirectory()) throw failure('profile-not-folder')
    await fs.promises.chmod(dir, 0o700)
    return dir
  }
  const sid = await currentSid()
  if (!sid) throw failure('profile-acl')
  if (!(await lstatOrNull(dir))) {
    await fs.promises.mkdir(path.dirname(dir), { recursive: true })
    const fresh = `${dir}.new-${crypto.randomBytes(4).toString('hex')}`
    await fs.promises.mkdir(fresh)
    try {
      await makePrivate(fresh, sid)
      await fs.promises.rename(fresh, dir)
    } catch (err) {
      await fs.promises.rm(fresh, { recursive: true, force: true }).catch(() => {})
      if (!(await lstatOrNull(dir))) throw String(err.code || '').startsWith('profile-') ? err : failure('profile-acl')
    }
  }
  const st = await lstatOrNull(dir)
  if (!st) throw failure('profile-acl')
  if (st.isSymbolicLink()) throw failure('profile-link')
  if (!st.isDirectory()) throw failure('profile-not-folder')
  await makePrivate(dir, sid)
  return dir
}

module.exports = { ensurePrivateProfile, daclProblems, TRUSTED, ALIAS_SID }
