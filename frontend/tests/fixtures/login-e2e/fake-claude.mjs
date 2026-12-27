// agent-login-terminal-real.spec.js 의 가짜 `claude`(D474 · D640) - 실제 Claude Code 의 `claude auth login` 이 이 PC 에서 찍는 꼴을 흉내 낸다(2026-11-13 실측):
// 승인 페이지 주소 한 줄(claude.com/cai/oauth/authorize, 질의 값은 꾸민 것) 뒤 `Paste code here if prompted > ` 물음. 코드를 한 줄 읽으면 샌드박스 홈에
// 로그인 표지 하나를 쓰고 0 으로 끝난다. 끝나기 전에 창 없는 도우미(명령줄에 `login-e2e-helper`)를 하나 띄워 둔다 - 진짜 CLI 가 남길 수 있는 자손 자리다.
//
// 안전 장치: 홈(USERPROFILE · HOME)의 경로에 `login-e2e` 가 없거나 표지 파일 `.nabla-login-e2e-sandbox` 가 일반 파일로 없으면 아무것도 쓰지 않고 2 로 끝난다.
// 그 밖의 인자(`--version` 등)는 판 한 줄만 찍는다. 브라우저는 띄우지 않는다.
import { spawn } from 'node:child_process'
import { lstatSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { randomBytes } from 'node:crypto'

const args = process.argv.slice(2)
const home = process.env.USERPROFILE || process.env.HOME || ''
const inSandbox = () => {
  if (!home.split(/[\\/]/).some((part) => part.includes('login-e2e'))) return false
  try { return lstatSync(join(home, '.nabla-login-e2e-sandbox')).isFile() } catch { return false }
}

if (args[0] !== 'auth' || args[1] !== 'login') {
  process.stdout.write('0.0.0 (login-e2e fake)\n')
  process.exit(0)
}
if (!inSandbox()) {
  process.stdout.write('refusing: this fake only runs inside a login-e2e sandbox home\n')
  process.exit(2)
}
spawn(process.execPath, ['-e', 'setTimeout(() => {}, 600000)', 'login-e2e-helper'], { stdio: 'ignore', windowsHide: true })
const state = `login-e2e-${randomBytes(6).toString('hex')}`
process.stdout.write('Opening browser to sign in…\r\n')
process.stdout.write(`If the browser didn't open, visit: https://claude.com/cai/oauth/authorize?code=true&client_id=login-e2e&response_type=code&state=${state}\r\n`)
process.stdout.write('Paste code here if prompted > ')
const rl = createInterface({ input: process.stdin })
rl.once('line', (line) => {
  const code = String(line || '').trim()
  if (!code) { process.stdout.write('\r\nNo code\r\n'); process.exit(1) }
  const dir = join(home, '.claude')
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, ['.credentials', 'json'].join('.')), JSON.stringify({ fake: 'login-e2e' }))
  process.stdout.write('\r\nLogin successful.\r\n')
  process.exit(0)
})
