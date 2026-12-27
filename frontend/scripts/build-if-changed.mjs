// 화면 묶음(`dist`)이 지금의 소스로 지은 것이 아닐 때만 다시 짓는다(D758) - 상주 런처(scripts/windows/serve-frontend.ps1)가 뜰 때마다 부른다. 바뀐 것이 없으면 1초 안에 끝난다.
// 묶음에 드는 소스는 `frontend/` 와 엔진 웹이 든 `runtime/` 둘이다. 그 표는 커밋된 나무의 해시 · 아직 커밋하지 않은 파일의 내용 · 깔린 꾸러미의 잠금 사본으로 내고, 지은 뒤 `dist` 안에
// 적는다 - Vite 는 새로 짓기 전에 `dist` 를 비우므로 손으로 지었거나 짓다 만 묶음에는 표가 없고, 그러면 다시 짓는다. git 이 없는 사본은 표를 낼 수 없어 늘 짓는다.
import { execFileSync, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const SOURCES = ['frontend', 'runtime']
const INSTALLED = ['frontend/node_modules/.package-lock.json', 'runtime/node_modules/.pnpm/lock.yaml']
const STAMP = '.nabla-build'

const read = (file) => { try { return readFileSync(file) } catch { return null } }

/** 묶음에 드는 소스의 표 - 같은 표면 같은 묶음이다. 낼 수 없으면 null */
export function sourceStamp(repo) {
  const git = (...args) => execFileSync('git', ['--no-optional-locks', '-C', repo, ...args], { encoding: 'utf8', maxBuffer: 64 << 20, stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true })
  try {
    const hash = createHash('sha256').update(git('rev-parse', ...SOURCES.map((dir) => `HEAD:${dir}`)))
    const changed = git('status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all', '--', ...SOURCES).split('\0').filter(Boolean)
    for (const line of changed) hash.update(`\0${line}\0`).update(read(path.join(repo, line.slice(3))) ?? 'gone')
    for (const file of INSTALLED) hash.update(`\0${file}\0`).update(read(path.join(repo, file)) ?? 'none')
    return hash.digest('hex')
  } catch {
    return null
  }
}

/** 필요하면 짓고 종료 코드를 낸다. `build` 는 짓고 종료 코드를 돌려주는 함수다 */
export function buildIfChanged({ repo, build, say = console.log }) {
  const dist = path.join(repo, 'frontend', 'dist')
  const stamp = sourceStamp(repo)
  if (stamp && read(path.join(dist, STAMP))?.toString() === stamp && existsSync(path.join(dist, 'index.html'))) {
    say('the built frontend matches the sources')
    return 0
  }
  const code = build()
  // 짓는 사이에 소스가 바뀌었으면 표를 적지 않는다 - 다음에 뜰 때 다시 짓는다
  if (code === 0 && stamp && stamp === sourceStamp(repo)) writeFileSync(path.join(dist, STAMP), stamp)
  return code
}

// 명령으로 불렸는가 - Node 는 모듈의 자리를 링크를 푼 경로로 대므로, 정션 너머의 체크아웃에서 불러도 같은 파일인지 푼 경로로 견준다
const real = (file) => { try { return realpathSync.native(file) } catch { return null } }
if (process.argv[1] && real(process.argv[1]) === real(fileURLToPath(import.meta.url))) {
  const frontend = fileURLToPath(new URL('..', import.meta.url))
  const vite = path.join(frontend, 'node_modules', 'vite', 'dist', 'vite', 'bin', 'vite.js')
  process.exitCode = buildIfChanged({
    repo: path.dirname(path.resolve(frontend)),
    build: () => spawnSync(process.execPath, [vite, 'build'], { cwd: frontend, stdio: 'inherit', windowsHide: true }).status ?? 1,
  })
}
