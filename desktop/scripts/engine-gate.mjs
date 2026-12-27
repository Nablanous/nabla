// 정체성 하나의 엔진 빗장을 찍는다(D665) — release.yml 의 engine 잡이 이 답으로 엔진 층을 구울지 정하고, 후보 잡이 그 층을 받을지 정한다.
//
//   node desktop/scripts/engine-gate.mjs [--flavor release]
//
// 답은 builder-config 의 engineGate 다 — electron-builder 설정과 build.mjs 가 쓰는 것과 같은 함수라 같은 커밋이면 세 자리의 답이 갈라지지 않는다.
// GitHub Actions 에서는 `GITHUB_OUTPUT` 에 `ships=true|false` 를 쓴다. 닫혀 있어도 0 으로 끝난다 — 엔진 없는 릴리스판도 서는 굽기다(공개 엔진 저장소와 열린 엔진 꾸러미를 기다리는 동안).
import fs from 'node:fs'
import { createRequire } from 'node:module'

import { parseArgs } from './lib.mjs'

const require = createRequire(import.meta.url)
const { engineGate } = require('./builder-config.cjs')

function main() {
  const args = parseArgs(process.argv.slice(2), { flavor: 'release' }, ['flavor'])
  if (typeof args.flavor !== 'string') throw new Error('--flavor needs a name')
  const gate = engineGate(args.flavor)
  if (gate.ships) console.log(`the ${args.flavor} installer carries the chat engine`)
  else console.log(`the ${args.flavor} installer carries no chat engine:\n${gate.reasons.map((r) => `  - ${r}`).join('\n')}`)
  if (process.env.GITHUB_OUTPUT) fs.appendFileSync(process.env.GITHUB_OUTPUT, `ships=${gate.ships ? 'true' : 'false'}\n`)
}

try {
  main()
} catch (err) {
  console.error(err.message || err)
  process.exit(1)
}
