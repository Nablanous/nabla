'use strict'
// 설치 마무리의 뒷일(D875) — 설치 파일은 이 PC 에서 다시 만들 수 있는 것(바이트코드 꾸러미, 미리 압축한 화면)을 싣지 않고, 설치 프로그램이 끝에 만든다
// (`backend/install_finish.py`, `assets/installer.nsh` 의 customInstall). 그 일이 끊겼으면(전원이 꺼졌다 · 백신이 막았다) 지시서 `finish.json` 이 남아 있다.
// 그때만 백엔드를 띄우기 전에 마저 한다. 못 해도 띄운다 - 앱은 재료만으로 돌고 느릴 뿐이다. 앱이 설치 폴더에 쓰지 못하는 PC 에서 켤 때마다 다시 기다리지 않게 판마다
// 세 번까지만 해 본다. 지시서가 없는 보통의 시작은 파일 하나가 있는지 볼 뿐이다.
// electron 을 import 하지 않는 모듈이라 node 시험(`desktop/test/finish.test.mjs`)이 잰다.
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const ORDER = 'finish.json'            // `backend/install_finish.py` 의 ORDER 와 같다
const TRIES = 3
const TIMEOUT_MS = 120_000

function triesOf(note, version) {
  try {
    const seen = JSON.parse(fs.readFileSync(note, 'utf8'))
    return seen.version === version && Number.isInteger(seen.tries) ? seen.tries : 0
  } catch {
    return 0
  }
}

// 할 마무리가 남았는가 — 부르는 쪽은 참일 때만 기다린다(보통의 시작에서 백엔드를 띄우는 일이 한 박자도 밀리지 않게)
function unfinished({ resources, note, version }) {
  return fs.existsSync(path.join(resources, ORDER)) && triesOf(note, version) < TRIES
}

// 남은 마무리를 하고 했는지 돌려준다. 거절하지 않는다
async function finishInstall({ resources, python, note, version, log, run = spawn, timeoutMs = TIMEOUT_MS }) {
  if (!unfinished({ resources, note, version })) return false
  const tries = triesOf(note, version)
  const started = Date.now()
  let said = ''
  try {
    fs.writeFileSync(note, JSON.stringify({ version, tries: tries + 1 }) + '\n')
    log.info('finishing the installation', { try: tries + 1 })
    const script = path.join(resources, 'app', 'backend', 'install_finish.py')
    const how = await new Promise((resolve) => {
      const child = run(python, ['-X', 'utf8', '-B', script, 'finish', resources], { cwd: resources, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
      const late = setTimeout(() => child.kill(), timeoutMs)
      const hear = (chunk) => { said = (said + chunk).slice(-2000) }
      child.stdout.on('data', hear)
      child.stderr.on('data', hear)
      child.on('error', (err) => { clearTimeout(late); resolve(err.message) })
      child.on('close', (code, signal) => { clearTimeout(late); resolve(code ?? signal) })
    })
    if (how !== 0) throw new Error(`it ended with ${how}`)
    log.info('installation finished', { ms: Date.now() - started })
    return true
  } catch (err) {
    log.warn('the installation is not finished; Nabla starts without it', { why: err.message, said, ms: Date.now() - started })
    return false
  }
}

module.exports = { finishInstall, unfinished, ORDER, TRIES }
