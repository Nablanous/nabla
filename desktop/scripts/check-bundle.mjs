// 스테이징한 화면 묶음을 포크의 두 검사로 잰다 - stage-app 이 따로 띄운다(checkBundle).
//   node check-bundle.mjs <frontend 폴더> <runtime 폴더> <묶음 폴더>
// 1) 재명명 검사(D224, `rebrand/check.ts` 의 `checkBundle`) - 상류 이름 · 표지가 남지 않는다.
// 2) 지킨 파일(D666, `public-tree.ts` 의 `bundleKeptFindings`) - pdf.js 의 Liberation Sans 1.07.4 네 파일과 LICENSE_LIBERATION 이 그 바이트 그대로 있고,
//    그 이름을 단 다른 글꼴은 허용한 OFL 판뿐이다. 둘 다 `.br` 을 푼 글로 읽는다.
// 검사는 포크의 TypeScript 라 화면을 빌드한 Vite 의 모듈 실행기(runnerImport)로 들인다 - 이 Node 에 형식 벗기기가 없어도 돈다.
// 프로세스를 나누는 까닭: Vite · oxc-parser 의 네이티브 애드온은 프로세스가 끝날 때까지 잠겨 Windows 에서는 그 사이 아카이브한 트리를 지우지 못한다.
import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const [frontend, runtime, dist] = process.argv.slice(2)
if (!frontend || !runtime || !dist) {
  console.error('usage: node check-bundle.mjs <frontend folder> <runtime folder> <bundle folder>')
  process.exit(2)
}
const vite = await import(pathToFileURL(createRequire(path.join(frontend, 'package.json')).resolve('vite')).href)
const load = async (rel) => (await vite.runnerImport(path.join(runtime, 'scripts', 'nabla', ...rel.split('/')))).module

const names = (await load('rebrand/check.ts')).checkBundle(dist)
const kept = (await load('public-tree.ts')).bundleKeptFindings(dist)
for (const line of names.failures.slice(0, 50)) console.error(`  ${line}`)
for (const line of kept.slice(0, 50)) console.error(`  ${line}`)
if (!names.ok) console.error(`rebrand check failed: the screen bundle carries upstream names or marks (${names.failures.length} hit(s))`)
if (kept.length) console.error(`kept-file check failed: the screen bundle does not ship the D666 files as their package does (${kept.length} finding(s))`)
if (!names.ok || kept.length) process.exit(1)
console.log(`screen bundle rebrand check passed: ${names.notes.join('; ')}`)
console.log('screen bundle kept-file check passed: the pdf.js Liberation Sans 1.07.4 files and LICENSE_LIBERATION ship unmodified (D666)')
