// 상주 런처가 뜰 때마다 부르는 짓기(D758, scripts/build-if-changed.mjs) - 지어낸 git 저장소에서 진짜 git 으로 잰다. 짓기만 가짜다.
import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { buildIfChanged, sourceStamp } from '../../scripts/build-if-changed.mjs'

function checkout(t, { git = true } = {}) {
  const repo = mkdtempSync(path.join(tmpdir(), 'nabla-build-'))
  t.after(() => rmSync(repo, { recursive: true, force: true }))
  const write = (file, text) => { mkdirSync(path.dirname(path.join(repo, file)), { recursive: true }); writeFileSync(path.join(repo, file), text) }
  const run = (...args) => execFileSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'core.hooksPath=', '-c', 'commit.gpgsign=false', ...args], { stdio: 'ignore' })
  write('.gitignore', 'node_modules/\nfrontend/dist/\n')
  write('frontend/src/main.jsx', 'one')
  write('runtime/apps/web/main.tsx', 'one')
  write('backend/main.py', 'one')
  const commit = () => { run('add', '-A'); run('commit', '-q', '-m', 'x') }
  if (git) { run('init', '-q'); commit() }
  let builds = 0
  // Vite 처럼 `dist` 를 비우고 새로 쓴다
  const start = ({ code = 0, during } = {}) => buildIfChanged({ repo, say: () => {}, build: () => {
    builds += 1
    if (code !== 0) return code
    rmSync(path.join(repo, 'frontend/dist'), { recursive: true, force: true })
    write('frontend/dist/index.html', 'built')
    during?.()
    return 0
  } })
  const built = (options) => { const before = builds; assert.equal(start(options), options?.code ?? 0); return builds > before }
  return { repo, write, commit, built }
}

test('the frontend is built once and again only after its own sources change', (t) => {
  const { repo, write, commit, built } = checkout(t)
  assert.equal(built(), true)
  assert.equal(built(), false, 'nothing changed')

  write('backend/main.py', 'two')
  commit()
  assert.equal(built(), false, 'the backend is not in the bundle')

  for (const file of ['frontend/src/main.jsx', 'runtime/apps/web/main.tsx']) {
    write(file, 'two')
    assert.equal(built(), true, `an edit that is not committed yet: ${file}`)
    assert.equal(built(), false)
    write(file, 'three')
    assert.equal(built(), true, `a second edit of the same file: ${file}`)
  }
  write('frontend/src/New.jsx', 'new')
  assert.equal(built(), true, 'a file git does not know yet')
  rmSync(path.join(repo, 'frontend/src/New.jsx'))
  assert.equal(built(), true, 'a removed file')
  write('frontend/node_modules/.package-lock.json', '{}')
  assert.equal(built(), true, 'packages were installed')
  assert.equal(built(), false)
})

test('a bundle built by hand, a failed build and sources that changed while building are built again', (t) => {
  const { repo, write, built } = checkout(t)
  assert.equal(built(), true)
  rmSync(path.join(repo, 'frontend/dist'), { recursive: true })
  write('frontend/dist/index.html', 'by hand')
  assert.equal(built(), true, 'an emptied dist carries no stamp')

  write('frontend/src/main.jsx', 'broken')
  assert.equal(built({ code: 1 }), true)
  assert.equal(existsSync(path.join(repo, 'frontend/dist/index.html')), true, 'the last good bundle stays')
  assert.equal(built(), true)

  write('frontend/src/main.jsx', 'four')
  assert.equal(built({ during: () => write('frontend/src/main.jsx', 'five') }), true)
  assert.equal(built(), true, 'the bundle holds the older text')
  assert.equal(built(), false)
})

test('called as a command it runs Vite of its own checkout, also through a link to that checkout', (t) => {
  const { repo, write } = checkout(t, { git: false })
  mkdirSync(path.join(repo, 'frontend/scripts'), { recursive: true })
  copyFileSync(fileURLToPath(new URL('../../scripts/build-if-changed.mjs', import.meta.url)), path.join(repo, 'frontend/scripts/build-if-changed.mjs'))
  const log = path.join(repo, 'calls.txt')
  write('frontend/node_modules/vite/dist/vite/bin/vite.js', `require('fs').appendFileSync(${JSON.stringify(log)}, process.argv.slice(2).join(' ') + '\\n'); process.exit(3)`)
  const link = `${repo}-link`
  symlinkSync(repo, link, 'junction')
  t.after(() => rmSync(link, { force: true, recursive: false }))
  for (const from of [repo, link]) {
    const { status } = spawnSync(process.execPath, [path.join(from, 'frontend/scripts/build-if-changed.mjs')], { stdio: 'ignore' })
    assert.equal(status, 3, 'the exit code of the build is its own')
  }
  assert.equal(readFileSync(log, 'utf8'), 'build\nbuild\n')
})

test('without git the sources cannot be named, so every start builds', (t) => {
  const { repo, built } = checkout(t, { git: false })
  assert.equal(sourceStamp(repo), null)
  assert.equal(built(), true)
  assert.equal(built(), true)
})
