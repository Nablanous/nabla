'use strict'
// 파일 로거(D145) — 창 앱의 console 은 어디에도 남지 않는다. electron-updater 의 로거 자리에도 이것을 꽂는다:
// 차등 다운로드 판정 줄(`Cannot download differentially…` · `To download … (…%)`)과 확인 결과 줄이 업데이트 관측의 근거다.
// 쓰기 실패는 삼킨다 — 로그 때문에 셸이 멈추면 안 된다.
const fs = require('node:fs')
const path = require('node:path')

const CAP = 5 * 1024 * 1024

// 직전 실행분은 `<이름>.history.log` 로 한 벌만 남긴다(상주 스크립트의 log-append 와 같은 규칙).
function rotate(file) {
  try {
    if (fs.statSync(file).size > CAP) fs.renameSync(file, file.replace(/\.log$/, '.history.log'))
  } catch {
    // 없는 파일 — 처음 실행
  }
}

function format(arg) {
  if (arg instanceof Error) return arg.stack || arg.message
  if (typeof arg === 'string') return arg
  try {
    return JSON.stringify(arg)
  } catch {
    return String(arg)
  }
}

function createLogger(file) {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true })
  } catch {
    // 아래 쓰기에서 다시 실패하면 그때 삼킨다
  }
  rotate(file)
  const write = (level, args) => {
    try {
      fs.appendFileSync(file, `${new Date().toISOString()} [${level}] ${args.map(format).join(' ')}\n`)
    } catch {
      // 디스크가 꽉 찼거나 잠겼다 — 셸은 계속 돈다
    }
  }
  return {
    file,
    info: (...args) => write('info', args),
    warn: (...args) => write('warn', args),
    error: (...args) => write('error', args),
    debug: (...args) => write('debug', args),
  }
}

module.exports = { createLogger, rotate }
