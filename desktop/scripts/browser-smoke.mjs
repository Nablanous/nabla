// 웹 탭 스모크(BT3 — PRD §7 · D192, 구획 D196) — 시험 정체성 설치본으로 Chat 웹 탭의 경계와 BT3 기능을 사람 대신 누른다. mock 백엔드
// (`NABLA_DESKTOP_TEST_MOCK=1`)로 띄우고, 이 스크립트가 띄운 로컬 시험 페이지 서버(127.0.0.1 의 아무 포트)만 연다 — 바깥 사이트 · 실계정
// 로그인은 없다(실계정은 사람이 확인한다).
//
// 화면은 구획으로 나뉜다(D196). 칸은 ⌘K 의 New browser tab 으로 열고 Chat 오른쪽 구획에 놓이며, "고른 칸" 은 구획마다 하나다(탭 줄의 aria-selected).
// Chat 구획(Nabla 칸 하나만 든 구획)에는 띠가 없고 엔진을 담은 층이 이름 붙은 구역 `Chat` 이다(D660) — 앱이 섰다는 신호도 그 구역이다.
// 웹 구획은 탭 줄의 이름으로 가른다 — DOM 순서대로 `Browser tabs` · `Browser tabs 2` ….
//
// 페이지가 스스로 잰 것을 시험 서버의 /report 로 보낸다 — 제품 코드는 페이지를 읽지 않는다(D189 4). 단계:
//   1. 페이지가 본 `window.nabla` · `require` · `process` 의 부재, 앱 API 의 거절(페이지는 응답을 읽지 못하고 백엔드 로그의 응답 코드는 4xx).
//   2. `target=_blank` → 같은 세션의 새 웹 칸(연 칸 곁, 그 구획에서 고른 칸이 된다), 크기를 정한 `window.open` → 부모가 앱 창인 작은 자식 창
//      (preload 없음 · 격리).
//   3. 자식 창의 alert → 제목이 출처인 네이티브 창(앱 이름이 아니다). 숨은 칸(같은 구획에서 고르지 않은 칸)의 alert → 그 칸이 보일 때까지
//      아무 창도 뜨지 않고, 칸을 고르면 도구 줄 아래 띠가 출처(`127.0.0.1 says`)로 보인다.
//   4. 내려받기 → 저장 창(UI Automation 으로 자리를 넣는다) → 탭 줄의 표시에 Done. 받은 파일의 Mark-of-the-Web(`Zone.Identifier`)을 적는다.
//   5. 마이크 — 답 없는 요청은 60초 뒤 거절, Allow 는 그 요청 한 번(다음 요청은 다시 묻는다), Block 은 거절. `--use-fake-device-for-media-stream`
//      으로 장치 유무와 무관하게 잰다.
//   6. 웹 칸 셋을 실은 상태의 프로세스 수 · 메모리(`app.getAppMetrics()`, 웹 칸 0 과 비교). 그 가운데 하나를 More › Split right 로 떼어
//      웹 구획 둘로 닫는다.
//   7. 앱을 닫고 다시 띄우면 구획이 되살아나 Nabla 가 골라져 있고, 구획마다 고른 칸만 싣고 고르지 않은 칸은 싣지 않으며(프로세스도 없다),
//      고르지 않은 칸을 고르면 싣고 첫 실행의 쿠키를 시험 서버가 받는다.
//   8. Settings › Browser 의 Clear browsing data → 칸이 없어지고 탭 파일이 지워지며 쿠키가 사라진다. Restore web tabs on start 를 끄면 탭
//      파일이 없다.
//   9. 앱 화면의 링크(D193) — 앱 문서의 `target=_blank` · 같은 창 링크가 Chat 의 웹 칸이 되어 그 구획에서 고른 칸이 되고 앱은 제 문서에
//      남으며, 앱 출처로 가는 링크는 아무것도 열지 않는다. 시스템 브라우저로 가는 것은 `More` › `Open in system browser` 의 한 번뿐이다(주
//      프로세스의 `shell.openExternal` 을 세는 함수로 바꿔 끼워 잰다 — 이 PC 의 브라우저를 띄우지 않는다). 셸이 취소한 같은 창 이동을
//      Playwright 는 끝나지 않은 것으로 쥐므로 그 뒤에 같은 주소의 replaceState 로 하네스의 묵은 이동을 걷는다(앱 창은 그때 불러오는 중이
//      아니다 — 그것도 잰다).
//  10. 구획(D196) — 웹 구획 둘을 나란히 두면 두 칸이 동시에 보이고(셸의 뷰 둘이 보임), 두 뷰의 자리가 겹치지 않으며 각 뷰가 제 구획의
//      `web-pane` 사각형(× 확대 비율)에 놓인다. 페이지에 포커스를 주면 셸의 `focused` 가 그 칸을 가리키고, 페이지 안에서 누른 Ctrl+L 은 그
//      칸이 든 구획의 주소 칸에 포커스를 둔다(Playwright 는 네이티브 뷰를 누르지 못하므로 포커스는 `focusTab`, 키는 `sendInputEvent` 로 준다).
//      두 구획이 함께 보여도 마이크를 묻는 것은 포커스를 가진 페이지 하나다 — 포커스 없는 쪽의 요청은 묻지 않고 거절되고 띠도 없다.
//  11. 레일 툴팁(app-frame AF2 — PRD §4.4 · §13.4) — 웹 칸 하나를 Chat 구획의 왼쪽 가장자리로 끌어 Chat 왼쪽의 새 구획으로 떼면 그 칸의 네이티브 뷰가 레일 바로
//      오른쪽에 서서 레일 툴팁(항목 오른쪽 6px)과 겹친다(D660 부터 웹 칸은 Chat 구획에 들지 않는다). 뷰는 HTML 의 z 와 상관없이 위에 그려지므로 툴팁이 떠 있는 동안 덮개가 걸려 셸이 뷰를 숨기고(`browser:overlay`),
//      툴팁이 닫히면 뷰가 돌아온다. Workspace · Agent Hub · Menu 항목을 Tab 포커스(바로 뜬다, Esc 로 닫힌다)와 호버(300ms 뒤 뜬다, 포인터가 떠나면 닫힌다)로
//      지난다. Playwright 의 스크린샷은 네이티브 뷰를 찍지 못해 가림 자체는 사람이 OS 화면 캡처로 본다 — `--rail-hold <초>` 가 첫 툴팁이 뜬 채 그 시간만큼
//      멈춘다(기본 0).
//   관측(실패로 치지 않는다): 다시 띄울 때 `--ip-address-space-overrides` 로 시험 페이지를 공개 주소로 치면 앱 API 로 가는 요청이 로컬 네트워크
//   접근 검사를 지나는가(PRD §9).
//
//   node scripts/browser-smoke.mjs --installer <시험판 설치 파일> [--fresh] [--keep] [--rail-hold <초>]
//   node scripts/browser-smoke.mjs --build 0.0.2101 [--fresh] [--keep] [--rail-hold <초>]        # HEAD 로 지금 굽는다(1~2분)
//
// 시험 정체성의 자리만 다룬다(update-smoke.mjs 와 같은 네 자리와 같은 보호 — 이름에 test 가 낱말로 들고 릴리스 · 개발 실행의 이름과 달라야
// 한다). 하나라도 이미 있으면 `--fresh` 없이는 멈춘다 — 웹 탭의 프로필(`%LOCALAPPDATA%\<데이터 폴더>\browser`)도 그 안이라 시험은 늘 새
// 프로필로 시작한다. `--keep` 이 없으면 끝에 시험판을 제거한다(데이터 폴더는 남는다).
//
// 페이지 안의 단추는 사람 대신 주 프로세스에서 `executeJavaScript(…, userGesture)` 로 누르고, 그 전에 창과 칸에 포커스를 준다(셸은
// 보이고 포커스된 칸의 새 창 · 묻기만 받는다). 시험 하네스의 일이다 — 제품 코드(desktop/src)에는 이 이름이 없다(test_desktop_browser.py).
// 스모크가 도는 동안 이 PC 의 다른 창을 만지지 않는다 — 시험 창이 앞에 있어야 한다. Playwright 는 프런트의 node_modules 에서 빌린다.
import { spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import http from 'node:http'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'

import { DESKTOP, REPO, parseArgs, readJson, run } from './lib.mjs'

const require = createRequire(import.meta.url)
const FLAVORS = readJson(path.join(DESKTOP, 'flavors.json'))
const FLAVOR = FLAVORS.test
const SYSTEM32 = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32')
const TASKLIST = path.join(SYSTEM32, 'tasklist.exe')
const TASKKILL = path.join(SYSTEM32, 'taskkill.exe')
const POWERSHELL = path.join(SYSTEM32, 'WindowsPowerShell', 'v1.0', 'powershell.exe')
const LOCAL = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
const ROAMING = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming')
const PLACES = {
  install: path.join(LOCAL, 'Programs', FLAVOR.name),
  data: path.join(LOCAL, FLAVOR.dataFolder),
  userData: path.join(ROAMING, FLAVOR.productName),
  updaterCache: path.join(LOCAL, `${FLAVOR.name}-updater`),
}
const EXE = path.join(PLACES.install, `${FLAVOR.productName}.exe`)
const UNINSTALLER = path.join(PLACES.install, `Uninstall ${FLAVOR.productName}.exe`)
const ROOT = path.join(PLACES.data, 'data')
const PROFILE = path.join(PLACES.data, 'browser')
const ARTIFACT = FLAVOR.artifactName.replace('${ext}', 'exe')
const MEDIA_TIMEOUT_MS = 60_000                         // PRD §6.6 — 셸의 policy.PROMPT_TIMEOUT_MS 와 같다

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const say = (...a) => console.log('[browser-smoke]', ...a)
const results = {}
const OPTIONS = { railHold: 0 }                         // `--rail-hold <초>` — 레일 툴팁 단계(11)가 첫 툴팁을 띄운 채 멈추는 시간(OS 화면 캡처용)

function fail(message) {
  throw new Error(message)
}

function check(ok, message) {
  if (!ok) fail(message)
  say('ok', message)
}

async function waitFor(what, fn, { timeoutMs, everyMs = 250 }) {
  const deadline = Date.now() + timeoutMs
  let last = null
  while (Date.now() < deadline) {
    try {
      const value = await fn()
      if (value) return value
    } catch (err) {
      last = err
    }
    await delay(everyMs)
  }
  fail(`timed out after ${timeoutMs / 1000}s waiting for ${what}${last ? ` (${last.message})` : ''}`)
}

// ---- 시험 정체성의 자리(update-smoke.mjs 와 같은 규칙)

function samePath(a, b) {
  return path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase()
}

// 지울 자리가 시험 정체성의 것인지 — 이름이 비거나 바뀌면 `%LOCALAPPDATA%` 자체나 실제 설치를 지울 수 있다
function guardPlaces() {
  const release = FLAVORS.release || {}
  const others = new Set([release.name, release.dataFolder, release.productName, 'Nabla Dev'].filter(Boolean).map((v) => v.toLowerCase()))
  for (const value of [FLAVOR.name, FLAVOR.dataFolder, FLAVOR.productName]) {
    if (typeof value !== 'string' || !/\btest\b/i.test(value) || others.has(value.toLowerCase())) {
      fail(`flavors.json test identity looks wrong: ${JSON.stringify(value)}`)
    }
  }
  for (const place of Object.values(PLACES)) {
    const parent = path.dirname(place)
    if (![LOCAL, ROAMING, path.join(LOCAL, 'Programs')].some((p) => samePath(p, parent))) fail(`refusing to touch ${place}`)
  }
}

// lstat 으로 직접 걷는다 — 링크 · 정션은 링크만 끊고(대상이 그대로인지 본다) 폴더는 비운 뒤 지운다(update-smoke.mjs 의 removeTree 와 같다)
function removeTree(place) {
  let st
  try {
    st = fs.lstatSync(place)
  } catch (err) {
    if (err.code === 'ENOENT') return
    throw err
  }
  if (st.isSymbolicLink()) {
    const target = path.resolve(path.dirname(place), fs.readlinkSync(place))
    const existed = fs.existsSync(target)
    fs.unlinkSync(place)
    if (existed && !fs.existsSync(target)) fail(`unlinking ${place} removed its target ${target}`)
    return
  }
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(place)) removeTree(path.join(place, name))
    fs.rmdirSync(place, { maxRetries: 5, retryDelay: 500 })
    return
  }
  fs.unlinkSync(place)
}

function testAppProcesses() {
  const out = spawnSync(TASKLIST, ['/FI', `IMAGENAME eq ${FLAVOR.productName}.exe`, '/FO', 'CSV', '/NH'], { encoding: 'utf8' }).stdout || ''
  return out.split(/\r?\n/).filter((line) => line.startsWith('"'))
}

async function freshen(fresh) {
  guardPlaces()
  const present = Object.entries(PLACES).filter(([, p]) => fs.existsSync(p))
  if (!present.length) return
  if (!fresh) {
    fail(`test install or test data already exists — rerun with --fresh to remove it:\n${present.map(([k, p]) => `  ${k}: ${p}`).join('\n')}`)
  }
  if (testAppProcesses().length) fail('a test app is running — close it first')
  if (fs.existsSync(UNINSTALLER)) {
    say('uninstalling the earlier test install')
    spawnSync(UNINSTALLER, ['/S'], { stdio: 'inherit' })
    try {
      await waitFor('the uninstaller to finish', () => !fs.existsSync(PLACES.install), { timeoutMs: 120_000, everyMs: 500 })
    } catch {
      say('the install folder is still there after the uninstaller; removing what is left')
    }
  }
  for (const [name, place] of present) {
    if (name === 'install' && !fs.existsSync(place)) continue
    say('removing', place)
    removeTree(place)
  }
}

function buildInstaller(version, work) {
  run(process.execPath, [path.join(DESKTOP, 'scripts', 'build.mjs'), '--flavor', 'test', '--version', String(version)])
  const out = path.join(work, ARTIFACT)
  fs.copyFileSync(path.join(DESKTOP, 'release', 'test', ARTIFACT), out)
  return out
}

// 셸 환경을 물려주되 개발 셸의 NABLA_* 는 뺀다(설치본이 개발 뿌리를 보지 않게) — 시험 mock 손잡이만 얹는다
function appEnv() {
  const env = {}
  for (const [k, v] of Object.entries(process.env)) {
    if (!k.toUpperCase().startsWith('NABLA_') && k.toUpperCase() !== 'ELECTRON_RUN_AS_NODE') env[k] = v
  }
  return { ...env, NABLA_DESKTOP_TEST_MOCK: '1', NABLA_DESKTOP_TEST_MOCK_DELAY: '20' }
}

// ---- 시험 페이지 서버 — 페이지가 스스로 잰 것을 /report 로 받고, 받은 요청의 경로 · Cookie 머리를 적는다

const PAGE_SCRIPT = `
const q = new URLSearchParams(location.search)
const tag = q.get('tag') || ''
const report = (kind, data = {}) => fetch('/report', { method: 'POST', headers: { 'content-type': 'text/plain' },
  body: JSON.stringify({ kind, tag, ...data }) }).catch(() => {})
report('bridge', { nabla: typeof window.nabla, require: typeof require, process: typeof process, opener: Boolean(window.opener),
  inner: [window.innerWidth, window.innerHeight] })
const app = q.get('app')
if (app) {
  const nonce = q.get('nonce')
  const result = (p) => p.then((r) => 'status:' + r.status, (e) => 'error:' + e.name)
  Promise.all([
    result(fetch(app + '/api/runs/active?smoke=' + nonce + '-get', { credentials: 'include' })),
    result(fetch(app + '/api/runs/active?smoke=' + nonce + '-post', { method: 'POST', mode: 'no-cors', credentials: 'include', body: 'x' })),
  ]).then(([get, post]) => report('app', { get, post }))
}
if (q.get('alert')) setTimeout(() => { alert('from ' + tag); report('alert-returned') }, Number(q.get('alert')))
if (q.get('media')) {
  let left = Number(q.get('media'))
  navigator.permissions.query({ name: 'microphone' }).then((s) => report('mic-permission', { state: s.state }), (e) => report('mic-permission', { state: 'error:' + e.name }))
  const ask = () => {
    if (left-- <= 0) return
    const started = Date.now()
    navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      stream.getTracks().forEach((t) => t.stop())
      report('media', { result: 'granted', ms: Date.now() - started })
    }, (e) => report('media', { result: e.name, ms: Date.now() - started })).finally(() => setTimeout(next, 500))
  }
  const next = () => (document.hasFocus() ? ask() : window.addEventListener('focus', ask, { once: true }))
  next()
}
if (q.get('mediaIn')) {
  // 포커스와 상관없이 정해진 때(ms)에 한 번 요청한다 — 보이지만 포커스가 없는 페이지의 요청이 묻지 않고 거절되는지 잰다(구획, D196)
  setTimeout(() => {
    const started = Date.now()
    navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      stream.getTracks().forEach((t) => t.stop())
      report('media', { result: 'granted', ms: Date.now() - started })
    }, (e) => report('media', { result: e.name, ms: Date.now() - started }))
  }, Number(q.get('mediaIn')))
}
`

function page(title, body = '') {
  return `<!doctype html><html><head><meta charset="utf-8"><title>${title}</title></head><body>
<h1>${title}</h1>${body}<script>${PAGE_SCRIPT}</script></body></html>`
}

function startPageServer(nonce) {
  const reports = []
  const requests = []
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1')
    requests.push({ path: url.pathname, search: url.search, cookie: req.headers.cookie || '', at: Date.now() })
    const send = (status, type, body, headers = {}) => {
      res.writeHead(status, { 'content-type': type, 'cache-control': 'no-store', ...headers })
      res.end(body)
    }
    if (url.pathname === '/report' && req.method === 'POST') {
      let text = ''
      req.on('data', (chunk) => { text += chunk })
      req.on('end', () => {
        try {
          reports.push({ ...JSON.parse(text), cookie: req.headers.cookie || '', at: Date.now() })
        } catch {
          // 깨진 보고는 버린다
        }
        send(204, 'text/plain', '')
      })
      return
    }
    const tag = url.searchParams.get('tag') || ''
    if (url.pathname === '/probe') {
      // 첫 방문에 오래 남는 쿠키를 심는다 — 다시 띄운 뒤의 Cookie 머리로 프로필이 남았는지 본다(PRD §7 BT3)
      const cookie = (req.headers.cookie || '').includes(`smoke_session=${nonce}`) ? {} : { 'set-cookie': `smoke_session=${nonce}; Max-Age=86400; Path=/; SameSite=Lax` }
      const links = '<p><a id="blank" href="/blank-target?tag=blank" target="_blank">new tab</a></p>' +
        '<p><button id="popup" onclick="window.open(\'/popup?tag=popup&alert=800\', \'login\', \'width=480,height=600\')">sign in</button></p>'
      return send(200, 'text/html; charset=utf-8', page(`Smoke ${tag}`, links), cookie)
    }
    if (url.pathname === '/blank-target') return send(200, 'text/html; charset=utf-8', page(`Smoke ${tag}`))
    if (url.pathname === '/popup') return send(200, 'text/html; charset=utf-8', page(`Smoke ${tag}`))
    if (url.pathname === '/title') return send(200, 'text/html; charset=utf-8', page(`Smoke ${tag}`))
    if (url.pathname === '/download.txt') {
      return send(200, 'text/plain; charset=utf-8', `nabla browser smoke ${nonce}\n`,
        { 'content-disposition': 'attachment; filename="nabla-smoke.txt"' })
    }
    return send(404, 'text/plain', 'not found')
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      const origin = `http://127.0.0.1:${server.address().port}`
      resolve({ server, origin, port: server.address().port, reports, requests })
    })
  })
}

function report(srv, kind, tag, since = 0) {
  return srv.reports.find((r) => r.kind === kind && r.tag === tag && r.at >= since) || null
}

// ---- Windows UI Automation — 셸의 네이티브 창(저장 창 · 메시지 창)은 Playwright 밖이라 UIA 로 본다. 셸의 주 프로세스 창과 그 아래의
// `#32770`(대화상자) 만 다룬다.

// 대화상자는 Win32 의 최상위 창이다(소유 창이 있어도) — EnumWindows 로 그 프로세스의 보이는 `#32770` 을 소유 관계와 무관하게 찾고 UIA 로 다룬다.
// UIA 트리는 소유된 창을 소유 창 아래로 겹겹이 놓아(자식 창이 띄운 메시지 창은 주 창 → 자식 창 → 대화상자) 한두 단계 탐색으로는 빠진다.
const UIA_SCRIPT = String.raw`
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class SmokeWindows {
  delegate bool EnumProc(IntPtr window, IntPtr param);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc proc, IntPtr param);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder name, int size);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
  [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr w, string l);
  public static void Click(IntPtr button) { SendMessage(button, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
  public static void SetText(IntPtr edit, string text) { SendMessage(edit, 0x000C, IntPtr.Zero, text); }
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
  public static List<IntPtr> Dialogs(uint want) {
    var found = new List<IntPtr>();
    EnumWindows((window, param) => {
      uint pid;
      GetWindowThreadProcessId(window, out pid);
      if (pid == want && IsWindowVisible(window)) {
        var name = new StringBuilder(64);
        GetClassName(window, name, 64);
        if (name.ToString() == "#32770") found.Add(window);
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  // 진단 — 그 프로세스의 보이는 최상위 창 전부(종류 | 제목)
  public static List<string> Windows(uint want) {
    var found = new List<string>();
    EnumWindows((window, param) => {
      uint pid;
      GetWindowThreadProcessId(window, out pid);
      if (pid == want && IsWindowVisible(window)) {
        var name = new StringBuilder(128);
        var text = new StringBuilder(256);
        GetClassName(window, name, 128);
        GetWindowText(window, text, 256);
        found.Add(name.ToString() + " | " + text.ToString());
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
'@
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$PC = [System.Windows.Automation.PropertyCondition]
$dialogs = New-Object System.Collections.ArrayList
foreach ($h in [SmokeWindows]::Dialogs([uint32]$env:SMOKE_PID)) { [void]$dialogs.Add($AE::FromHandle($h)) }
if ($env:SMOKE_ACTION -eq 'list') { foreach ($d in $dialogs) { 'DIALOG ' + $d.Current.Name }; exit 0 }
if ($env:SMOKE_ACTION -eq 'windows') { foreach ($w in [SmokeWindows]::Windows([uint32]$env:SMOKE_PID)) { 'WINDOW ' + $w }; exit 0 }
if ($env:SMOKE_ACTION -eq 'save') {
  # 파일 이름 칸(AutomationId 1001 · Win32 Edit)은 이 UIA 에서 패턴 없는 Pane 으로 보인다 — 그 창 손잡이에 WM_SETTEXT 로 넣고,
  # Save(AutomationId 1)는 Invoke 가 없으면 BM_CLICK 으로 누른다(2026-10-16 실측)
  $isEdit = New-Object System.Windows.Automation.AndCondition((New-Object $PC($AE::AutomationIdProperty, '1001')), (New-Object $PC($AE::ClassNameProperty, 'Edit')))
  foreach ($d in $dialogs) {
    $edit = $d.FindFirst($TS::Descendants, $isEdit)
    if (-not $edit -or $edit.Current.NativeWindowHandle -eq 0) { continue }
    [SmokeWindows]::SetText([IntPtr]$edit.Current.NativeWindowHandle, $env:SMOKE_PATH)
    $save = $d.FindFirst($TS::Children, (New-Object $PC($AE::AutomationIdProperty, '1')))
    $invoke = $null
    if ($save.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invoke)) { $invoke.Invoke() }
    else { [SmokeWindows]::Click([IntPtr]$save.Current.NativeWindowHandle) }
    'SAVED ' + $d.Current.Name
    exit 0
  }
  'NO-SAVE-DIALOG'; exit 0
}
if ($env:SMOKE_ACTION -eq 'press') {
  # 단추는 창의 종류에 따라 Button 이 아니라 Pane 으로 보이기도 한다 — 이름으로 찾고, Invoke 가 없으면 그 창 손잡이에 BM_CLICK 을 보낸다
  foreach ($d in $dialogs) {
    if ($d.Current.Name -ne $env:SMOKE_TITLE) { continue }
    foreach ($b in $d.FindAll($TS::Descendants, (New-Object $PC($AE::NameProperty, $env:SMOKE_BUTTON)))) {
      $invoke = $null
      if ($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invoke)) { $invoke.Invoke(); 'PRESSED'; exit 0 }
      if ($b.Current.NativeWindowHandle -ne 0) { [SmokeWindows]::Click([IntPtr]$b.Current.NativeWindowHandle); 'PRESSED'; exit 0 }
    }
  }
  'NOT-FOUND'; exit 0
}
`
const UIA_ENCODED = Buffer.from(UIA_SCRIPT, 'utf16le').toString('base64')

function uia(pid, action, extra = {}) {
  const env = { ...process.env, SMOKE_PID: String(pid), SMOKE_ACTION: action }
  for (const [k, v] of Object.entries(extra)) env[`SMOKE_${k.toUpperCase()}`] = v
  const out = spawnSync(POWERSHELL, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', UIA_ENCODED],
    { env, encoding: 'utf8', timeout: 60_000, windowsHide: true })
  if (out.error) throw out.error
  if (out.status !== 0) fail(`UI Automation ${action} failed: ${(out.stderr || '').trim().slice(-500)}`)
  return out.stdout.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
}

const dialogNames = (pid) => uia(pid, 'list').filter((l) => l.startsWith('DIALOG ')).map((l) => l.slice('DIALOG '.length))

// ---- 셸 다루기 — 주 프로세스에서(시험 하네스)

// 주 창을 앞으로 가져오고, 주소가 prefix 로 시작하는 웹 칸에 포커스를 준다 — 셸은 보이고 포커스된 칸의 새 창 · 묻기만 받는다
async function focusTab(app, prefix) {
  return app.evaluate(({ BrowserWindow, webContents }, want) => {
    const win = BrowserWindow.getAllWindows().find((w) => !w.getParentWindow())
    if (!win) return { window: false, view: false }
    if (win.isMinimized()) win.restore()
    win.show()
    win.focus()
    if (!win.isFocused()) {
      win.setAlwaysOnTop(true)
      win.focus()
      win.setAlwaysOnTop(false)
    }
    const windows = new Set(BrowserWindow.getAllWindows().map((w) => w.webContents))
    const view = webContents.getAllWebContents().find((wc) => !windows.has(wc) && !wc.isDestroyed() && wc.getURL().startsWith(want))
    if (view) view.focus()
    return { window: win.isFocused(), view: Boolean(view && view.isFocused()) }
  }, prefix)
}

// 웹 칸의 페이지 안 단추를 사람 대신 누른다(사용자 제스처) — 하네스의 일이다(머리 주석)
async function clickInTab(app, prefix, selector) {
  const focus = await focusTab(app, prefix)
  if (!focus.window || !focus.view) fail(`the test window or its web tab did not take focus (${JSON.stringify(focus)}) — keep the desktop free while the smoke runs`)
  return app.evaluate(({ BrowserWindow, webContents }, { want, css }) => {
    const windows = new Set(BrowserWindow.getAllWindows().map((w) => w.webContents))
    const view = webContents.getAllWebContents().find((wc) => !windows.has(wc) && !wc.isDestroyed() && wc.getURL().startsWith(want))
    return view.executeJavaScript(`document.querySelector(${JSON.stringify(css)}).click(); true`, true)
  }, { want: prefix, css: selector })
}

async function shellWindows(app) {
  return app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().map((w) => {
    const prefs = w.webContents.getLastWebPreferences() || {}
    return { url: w.webContents.getURL(), child: Boolean(w.getParentWindow()), content: w.getContentSize(), visible: w.isVisible(),
      prefs: { sandbox: prefs.sandbox, contextIsolation: prefs.contextIsolation, nodeIntegration: prefs.nodeIntegration,
        preload: prefs.preload || null, webviewTag: prefs.webviewTag } }
  }))
}

async function webTabContents(app) {
  return app.evaluate(({ BrowserWindow, webContents }) => {
    const windows = new Set(BrowserWindow.getAllWindows().map((w) => w.webContents))
    return webContents.getAllWebContents().filter((wc) => !windows.has(wc) && !wc.isDestroyed()).map((wc) => wc.getURL())
  })
}

// 앱 창에 붙은 웹 뷰들 — 보임 · 자리(DIP) · 지금 주소. 셸이 `layout()` 으로 놓은 것을 주 프로세스에서 그대로 읽는다(시험 하네스의 일).
async function shellViews(app) {
  return app.evaluate(({ BrowserWindow }) => {
    const win = BrowserWindow.getAllWindows().find((w) => !w.getParentWindow())
    return win.contentView.children.filter((v) => v.webContents).map((v) => ({ visible: v.getVisible(), bounds: v.getBounds(), url: v.webContents.getURL() }))
  })
}

// 앱 문서의 확대 비율 — 화면이 보낸 CSS px 에 곱해 DIP 가 된다(셸의 `toViewBounds` 와 같은 식)
async function appZoom(app) {
  return app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().find((w) => !w.getParentWindow()).webContents.getZoomFactor())
}

// 셸이 화면에 미는 상태를 앱 문서에서 그대로 읽는다 — 앱 문서의 브리지 호출이라 셸의 문(isAppSender)을 지난다
const shellState = (win) => win.evaluate(() => window.nabla.desktop.browser.list())

// 웹 칸의 webContents 에 키를 넣는다 — 셸의 before-input-event 까지 지나는 길은 sendInputEvent 뿐이다(Playwright 의 키는 CDP 로 렌더러에 곧장 간다).
// 주소가 prefix 로 시작하는 칸의 것이고 초점은 빼앗지 않는다.
async function pressInTab(app, prefix, keyCode, modifiers) {
  const sent = await app.evaluate(({ BrowserWindow, webContents }, { want, code, mods }) => {
    const windows = new Set(BrowserWindow.getAllWindows().map((w) => w.webContents))
    const view = webContents.getAllWebContents().find((wc) => !windows.has(wc) && !wc.isDestroyed() && wc.getURL().startsWith(want))
    if (!view) return false
    view.sendInputEvent({ type: 'keyDown', keyCode: code, modifiers: mods })
    view.sendInputEvent({ type: 'keyUp', keyCode: code, modifiers: mods })
    return true
  }, { want: prefix, code: keyCode, mods: modifiers })
  if (!sent) fail(`no web tab at ${prefix} to press ${keyCode} in`)
}

async function appMetrics(app) {
  const rows = await app.evaluate(({ app: electronApp }) => electronApp.getAppMetrics().map((m) => ({ type: m.type,
    ws: m.memory.workingSetSize, priv: m.memory.privateBytes ?? null })))
  const byType = {}
  for (const r of rows) byType[r.type] = (byType[r.type] || 0) + 1
  const mb = (kb) => Math.round(kb / 1024)
  return { processes: rows.length, byType, workingSetMB: mb(rows.reduce((n, r) => n + r.ws, 0)),
    privateMB: rows.every((r) => r.priv !== null) ? mb(rows.reduce((n, r) => n + r.priv, 0)) : null }
}

// 시험판을 띄운다 — 주 창이 앱 문서에 닿을 때까지
async function launch(electron, extraArgs = []) {
  const app = await electron.launch({ executablePath: EXE, env: appEnv(), timeout: 120_000,
    args: ['--use-fake-device-for-media-stream', ...extraArgs] })
  // Playwright 는 'dialog' 를 듣는 쪽이 없으면 붙은 페이지의 대화상자를 CDP 로 스스로 닫는다 — 셸이 받아 둔 대화상자보다 먼저 페이지를 풀어
  // 버린다(2026-10-16 실측: 셸의 tabs.js 를 Playwright 없이 실은 하네스에서는 alert · confirm 이 띠의 답까지 기다렸다). 아무것도 하지 않는
  // 듣는 쪽을 두어 대화상자는 셸과 사람의 답만 닫게 한다.
  app.context().on('dialog', () => {})
  const win = await app.firstWindow()
  await win.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\/$/, { timeout: 180_000 })
  // 준비 신호 — 엔진을 담은 층(이름 붙은 구역 `Chat`)이 섰다. Chat 구획에는 띠(옛 신호 `Chat tabs`)가 없다(D660)
  await chatRegion(win).waitFor({ timeout: 60_000 })
  // 창을 가진 것은 Electron 의 주 프로세스다 — Playwright 의 app.process() 는 그것을 감싼 프로세스라 PID 가 다르다(2026-10-16 실측)
  return { app, win, origin: new URL(win.url()).origin, pid: await app.evaluate(() => process.pid) }
}

// 사람이 창을 닫는 길(WM_CLOSE) — 셸이 묻고(mock 은 도는 일이 없다) 탭 파일 · 쿠키를 적은 뒤 끝난다
async function closeApp(handle) {
  const exited = new Promise((resolve) => handle.app.process().once('exit', resolve))
  spawnSync(TASKKILL, ['/PID', String(handle.pid)], { stdio: 'ignore' })
  const done = await Promise.race([exited.then(() => true), delay(60_000).then(() => false)])
  if (!done) {
    say('the app did not close; ending it')
    spawnSync(TASKKILL, ['/PID', String(handle.pid), '/T', '/F'], { stdio: 'ignore' })
  }
  await waitFor('the test app processes to end', () => !testAppProcesses().length, { timeoutMs: 60_000, everyMs: 500 })
}

// ---- 화면 다루기 — 웹 구획(D196)은 탭 줄(tablist)의 이름으로 가른다. 구획의 틀은 `browser-pane` 이고 그 안에 탭 줄 · 도구 줄 · 뷰의 자리(`web-pane`)가 있다.
// Chat 구획은 띠가 없는 틀이고(그 몸통의 자리 `nabla-pane-body`), 엔진을 담은 층이 그 위에 겹치는 구역 `Chat` 이다(D660).

const tabListNamed = (win, name) => win.getByRole('tablist', { name, exact: true })
const paneWith = (win, inner) => win.getByTestId('browser-pane').filter({ has: inner })
const chatRegion = (win) => win.getByRole('region', { name: 'Chat', exact: true })
const chatPane = (win) => paneWith(win, win.getByTestId('nabla-pane-body'))
// n 번째 웹 구획(1부터, DOM 순서) — 이름이 위치로 정해지므로 구획을 더하거나 줄이면 다시 센다
const webPane = (win, n = 1) => paneWith(win, tabListNamed(win, n === 1 ? 'Browser tabs' : `Browser tabs ${n}`))
// 웹 칸 하나 — 이름은 페이지 제목이고 어느 구획에 있든 하나만 맞는다
const webTab = (win, name) => win.getByTestId('browser-pane').getByRole('tab', { name, exact: true })
const tabCount = (win) => win.getByTestId('browser-pane').getByRole('tab').count()

// 시험 페이지의 제목 → 경로. 구획마다 고른 칸이 어느 주소를 싣는지 요청 기록으로 잰다.
const TITLE_PATHS = { 'Smoke final': '/probe', 'Smoke blank': '/blank-target', 'Smoke three': '/title' }

// ⌘K → New browser tab(D660 — Chat 구획에는 `+` 가 없다). Chat 오른쪽 구획(없으면 새로 가른다)에 빈 칸이 놓이고 주소 칸에 포커스가 간다. 키는 앱 문서가
// 받아야 하므로 엔진 iframe 에 든 포커스를 먼저 거둔다. 주소는 그 칸이 든 구획의 주소 칸에 친다 — 구획이 여럿이어도 주소 칸을 틀리지 않게 칸에서 거슬러 오른다.
async function openInNewTab(win, url) {
  await win.evaluate(() => { if (document.activeElement instanceof HTMLIFrameElement) document.activeElement.blur() })
  await win.keyboard.press('Control+k')
  const palette = win.getByTestId('palette')
  await palette.waitFor({ timeout: 10_000 })
  await win.getByTestId('palette-input').fill('New browser tab')
  await palette.getByTestId('palette-item').filter({ hasText: 'New browser tab' }).first().click()
  await palette.waitFor({ state: 'detached', timeout: 10_000 })
  const fresh = win.getByRole('tab', { name: 'New browser tab', exact: true })
  await fresh.waitFor({ timeout: 10_000 })
  const address = paneWith(win, fresh).getByRole('textbox', { name: 'Web address' })
  await address.fill(url)
  await address.press('Enter')
}

// 구획의 고른 칸에 주소를 친다
async function navigateIn(pane, url) {
  const address = pane.getByRole('textbox', { name: 'Web address' })
  await address.click()
  await address.fill(url)
  await address.press('Enter')
}

// More › Split right — 구획의 고른 칸을 그 구획의 오른쪽 새 구획으로 뗀다
async function splitRight(win, pane) {
  await pane.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await win.getByRole('menuitem', { name: 'Split right', exact: true }).click()
}

// 구획마다 고른(aria-selected) 시험 칸의 제목들
async function activeTitles(win) {
  const out = []
  for (const title of Object.keys(TITLE_PATHS)) {
    if (await webTab(win, title).getAttribute('aria-selected') === 'true') out.push(title)
  }
  return out
}

const sameSet = (a, b) => a.length === b.length && a.every((v) => b.includes(v))

function backendLogStatuses(nonce) {
  const log = path.join(ROOT, 'logs', 'backend.log')
  const text = fs.existsSync(log) ? fs.readFileSync(log, 'utf8') : ''
  const out = {}
  for (const m of text.matchAll(new RegExp(`"(GET|POST) [^"]*smoke=${nonce}-(get|post)[^"]*" (\\d{3})`, 'g'))) out[m[2]] = Number(m[3])
  return out
}

// ---- 단계

async function firstRun(electron, srv, nonce, work) {
  const h = await launch(electron)
  const { app, win, origin, pid } = h
  say('app up on', origin, 'pid', pid)
  results.metricsNoWebTabs = await appMetrics(app)

  // 1. 브리지 · Node 부재와 앱 API 의 거절
  const probe = `${srv.origin}/probe?tag=one&app=${encodeURIComponent(origin)}&nonce=${nonce}`
  await openInNewTab(win, probe)
  const bridge = await waitFor('the probe page to report', () => report(srv, 'bridge', 'one'), { timeoutMs: 30_000 })
  check(bridge.nabla === 'undefined' && bridge.require === 'undefined' && bridge.process === 'undefined',
    `the page sees no window.nabla, require or process (${bridge.nabla} · ${bridge.require} · ${bridge.process})`)
  const appCall = await waitFor('the page to report the app API calls', () => report(srv, 'app', 'one'), { timeoutMs: 30_000 })
  check(appCall.get.startsWith('error:') && !appCall.get.startsWith('status:2'), `the page cannot read the app API (${appCall.get}; write ${appCall.post})`)
  const statuses = await waitFor('the backend log to show the page requests', () => {
    const s = backendLogStatuses(nonce)
    return s.get && s.post ? s : null
  }, { timeoutMs: 15_000 }).catch(() => backendLogStatuses(nonce))
  check(Object.values(statuses).every((code) => code >= 400), `the app API refused the page (backend answered ${JSON.stringify(statuses)})`)
  results.appApi = { page: appCall, backend: statuses }
  check(srv.requests.some((r) => r.path === '/report' && r.cookie.includes(`smoke_session=${nonce}`)), 'the page keeps its cookie in the web profile')
  check(await win.locator('iframe, webview').count() === 0, 'the app document holds no iframe or webview')
  await webTab(win, 'Smoke one').waitFor({ timeout: 10_000 })
  // ⌘K → New browser tab 은 칸을 Chat 오른쪽 구획에 놓는다(Chat 구획 곁, 위아래가 아니다). Chat 구획에는 띠가 서지 않는다(D660)
  const chatBox = await chatPane(win).boundingBox()
  const webBox = await webPane(win).boundingBox()
  check(Boolean(chatBox && webBox) && webBox.x >= chatBox.x + chatBox.width - 1 && Math.abs(webBox.y - chatBox.y) <= 1,
    `New browser tab opened its tab in a pane to the right of the Chat pane (Chat ${JSON.stringify(chatBox)}, web ${JSON.stringify(webBox)})`)
  check(await chatPane(win).getByTestId('browser-strip').count() === 0, 'the Chat pane has no strip over it')

  // 2a. target=_blank → 같은 세션의 새 웹 칸 — 연 칸 바로 뒤, 그 구획에서 고른 칸
  await clickInTab(app, `${srv.origin}/probe`, '#blank')
  await waitFor('the new tab to load', () => report(srv, 'bridge', 'blank'), { timeoutMs: 30_000 })
  const blankTab = webPane(win).getByRole('tab', { name: 'Smoke blank', exact: true })
  await blankTab.waitFor({ timeout: 10_000 })
  const openerBox = await webTab(win, 'Smoke one').boundingBox()
  const blankBox = await blankTab.boundingBox()
  check(await blankTab.getAttribute('aria-selected') === 'true' && Boolean(openerBox && blankBox) && blankBox.x > openerBox.x,
    'target=_blank opened a new web tab right after its opener, active in the pane of the tab that opened it')
  check((await shellWindows(app)).filter((w) => w.child).length === 0, 'a link to a new tab opened no window')

  // 2b. 크기를 정한 window.open → 자식 창, 그 alert 은 제목이 출처인 네이티브 창
  await webTab(win, 'Smoke one').click()
  await waitFor('the first tab to show again', async () => (await focusTab(app, `${srv.origin}/probe`)).view, { timeoutMs: 10_000 })
  await clickInTab(app, `${srv.origin}/probe`, '#popup')
  const popupBridge = await waitFor('the pop-up to report', () => report(srv, 'bridge', 'popup'), { timeoutMs: 30_000 })
  check(popupBridge.nabla === 'undefined' && popupBridge.require === 'undefined' && popupBridge.opener === true,
    'the pop-up sees no bridge or Node and keeps window.opener')
  const child = (await shellWindows(app)).find((w) => w.child)
  check(child && child.url.startsWith(`${srv.origin}/popup`), 'the sized window.open became a child window of the app window')
  check(child.prefs.sandbox === true && child.prefs.contextIsolation === true && child.prefs.nodeIntegration === false && !child.prefs.preload,
    `the child window is sandboxed and isolated with no preload (${JSON.stringify(child.prefs)})`)
  // 셸은 페이지가 청한 480 × 600 을 창의 크기로 준다 — 내용 칸은 테두리만큼 작을 수 있다
  check(child.content[0] <= 480 && child.content[0] >= 400 && child.content[1] <= 600 && child.content[1] >= 500,
    `the child window took about the size the page asked for (content ${child.content})`)
  const host = new URL(srv.origin).hostname
  const titled = await waitFor('the pop-up alert to show', () => dialogNames(pid).includes(host), { timeoutMs: 20_000, everyMs: 500 })
    .catch((err) => {
      say('windows of the app process:', JSON.stringify(uia(pid, 'windows')))
      throw err
    })
  check(titled && !dialogNames(pid).includes(FLAVOR.productName), `the pop-up alert is a native window titled "${host}", not the app name`)
  check(uia(pid, 'press', { title: host, button: 'OK' }).includes('PRESSED'), 'OK on the pop-up alert')
  await waitFor('the pop-up alert to return', () => report(srv, 'alert-returned', 'popup'), { timeoutMs: 15_000 })
  await app.evaluate(({ BrowserWindow }) => { for (const w of BrowserWindow.getAllWindows()) if (w.getParentWindow()) w.close() })
  results.popup = { content: child.content, prefs: child.prefs, dialogTitle: host }

  // 3. 숨은 칸의 alert — 그 칸이 보일 때까지 아무 창도 없고, 고르면 띠가 출처로 보인다. Nabla 칸을 고르는 것으로는 웹 구획의 칸이 숨지 않는다
  //    (구획이 따로 보인다) — 같은 구획의 다른 칸을 골라 이 칸을 숨긴다.
  await navigateIn(webPane(win), `${srv.origin}/probe?tag=hidden&alert=2500`)
  await waitFor('the hidden-alert page to load', () => report(srv, 'bridge', 'hidden'), { timeoutMs: 30_000 })
  await webTab(win, 'Smoke blank').click()
  await delay(4500)
  check(!dialogNames(pid).length, 'an alert from a hidden tab opens no native window')
  check(!report(srv, 'alert-returned', 'hidden'), 'the hidden page waits for an answer')
  check(await webPane(win).getByTestId('browser-tab-waiting').count() === 1, 'the hidden tab shows that a page is waiting')
  await webTab(win, 'Smoke hidden').click()
  const box = win.getByTestId('page-dialog')
  await box.waitFor({ timeout: 10_000 })
  check(await box.getAttribute('aria-label') === `${host} says` && (await box.textContent()).includes('from hidden'),
    `the dialog shows on its tab with the site origin ("${host} says")`)
  check(!dialogNames(pid).length, 'still no native window for the tab dialog')
  await box.getByRole('button', { name: 'OK', exact: true }).click()
  await waitFor('the hidden alert to return', () => report(srv, 'alert-returned', 'hidden'), { timeoutMs: 15_000 })
  results.dialog = { tab: `${host} says`, nativeWhileHidden: false }

  // 4. 내려받기 → 저장 창 → 표시 · MOTW
  const saveTo = path.join(work, 'downloads', `nabla-smoke-${nonce}.txt`)
  fs.mkdirSync(path.dirname(saveTo), { recursive: true })
  await navigateIn(webPane(win), `${srv.origin}/download.txt`)
  const saved = await waitFor('the save dialog', () => {
    const out = uia(pid, 'save', { path: saveTo })
    return out.find((l) => l.startsWith('SAVED')) || null
  }, { timeoutMs: 30_000, everyMs: 1000 })
  check(Boolean(saved), `the download asked where to save (${saved})`)
  await waitFor('the file to be written', () => fs.existsSync(saveTo) && fs.readFileSync(saveTo, 'utf8').includes(nonce), { timeoutMs: 30_000 })
  const indicator = win.getByRole('button', { name: /^Downloads/ })
  await indicator.waitFor({ timeout: 15_000 })
  await indicator.click()
  const row = win.getByRole('dialog', { name: 'Downloads' }).getByTestId('download-row').first()
  await waitFor('the download row to say Done', async () => (await row.textContent()).includes('Done'), { timeoutMs: 15_000 })
  check((await row.textContent()).includes(path.basename(saveTo)), 'the strip shows the saved file by name, done')
  await win.keyboard.press('Escape')
  let motw = null
  try {
    motw = fs.readFileSync(`${saveTo}:Zone.Identifier`, 'utf8')
  } catch {
    motw = null
  }
  results.markOfTheWeb = motw === null ? 'none' : motw.replace(/\r/g, '').trim()
  say('Mark-of-the-Web on the saved file:', results.markOfTheWeb)

  // 5. 마이크 — 답 없음 → 60초 뒤 거절, Allow 는 그 요청 한 번, 다시 묻고, Block 은 거절
  await navigateIn(webPane(win), `${srv.origin}/probe?tag=media&media=3`)
  await waitFor('the media page to load', () => report(srv, 'bridge', 'media'), { timeoutMs: 30_000 })
  const bar = win.getByTestId('permission-bar')
  const askedAt = Date.now()
  await waitFor('the permission bar', async () => {
    await focusTab(app, `${srv.origin}/probe?tag=media`)
    return bar.isVisible()
  }, { timeoutMs: 20_000, everyMs: 1000 })
  check((await bar.textContent()).includes(`${host} wants to use your microphone`), 'the permission bar names the host and the microphone')
  const first = await waitFor('the unanswered request to be refused', () => srv.reports.filter((r) => r.kind === 'media' && r.tag === 'media')[0],
    { timeoutMs: MEDIA_TIMEOUT_MS + 30_000, everyMs: 1000 })
  const waited = Date.now() - askedAt
  check(first.result === 'NotAllowedError' && waited >= MEDIA_TIMEOUT_MS - 5_000, `an unanswered request was refused after ${Math.round(waited / 1000)}s`)
  await webPane(win).getByTestId('web-toolbar').getByText('Microphone access was blocked', { exact: true }).waitFor({ timeout: 10_000 })
  await waitFor('the second ask', () => bar.isVisible(), { timeoutMs: 20_000 })
  await bar.getByRole('button', { name: 'Allow', exact: true }).click()
  const second = await waitFor('the allowed request', () => srv.reports.filter((r) => r.kind === 'media' && r.tag === 'media')[1], { timeoutMs: 20_000 })
  // 허락이 갔는지만 본다 — 장치가 없으면 NotFoundError 일 수 있다(가짜 장치 스위치가 그 차이를 없앤다)
  check(second.result !== 'NotAllowedError', `Allow granted that request (${second.result})`)
  await waitFor('the third ask — Allow is one request only', () => bar.isVisible(), { timeoutMs: 20_000 })
  await bar.getByRole('button', { name: 'Block', exact: true }).click()
  const third = await waitFor('the blocked request', () => srv.reports.filter((r) => r.kind === 'media' && r.tag === 'media')[2], { timeoutMs: 20_000 })
  check(third.result === 'NotAllowedError', 'Block refused the next request')
  const query = report(srv, 'mic-permission', 'media')
  results.media = { permissionsQuery: query && query.state, timeoutMs: waited, allow: second.result, block: third.result }

  // 6. 웹 칸 셋의 프로세스 · 메모리. 세 칸은 한 웹 구획에 있다 — ⌘K 의 New browser tab 은 늘 Chat 오른쪽의 같은 구획에 칸을 더한다.
  await navigateIn(webPane(win), `${srv.origin}/probe?tag=final`)
  await waitFor('the final page', () => report(srv, 'bridge', 'final'), { timeoutMs: 30_000 })
  await openInNewTab(win, `${srv.origin}/title?tag=three`)
  await waitFor('the third tab', () => report(srv, 'bridge', 'three'), { timeoutMs: 30_000 })
  check(await webPane(win).getByRole('tab').count() === 3 && await win.getByRole('tablist', { name: /^Browser tabs/ }).count() === 1,
    'a second New browser tab from the palette landed in the same web pane beside Chat')
  check((await webTabContents(app)).length === 3, 'three web tabs are loaded')
  await delay(3000)
  results.metricsThreeWebTabs = await appMetrics(app)
  say('metrics', JSON.stringify({ none: results.metricsNoWebTabs, three: results.metricsThreeWebTabs }))

  // 웹 구획 둘로 닫는다 — 고른 칸(Smoke three)을 More › Split right 로 오른쪽 새 구획에 뗀다. 다시 띄울 때 구획이 되살아나는지, 구획마다 고른
  // 칸만 싣는지를 7 에서 잰다. 닫기 전에 구획이 바뀐 것을 화면이 저장할 시간을 준다(짧은 모음 시간 뒤에 쓴다).
  await splitRight(win, webPane(win))
  await webPane(win, 2).getByRole('tab', { name: 'Smoke three', exact: true }).waitFor({ timeout: 10_000 })
  check(await webPane(win).getByRole('tab').count() === 2, 'More › Split right moved the tab out into its own pane')
  results.activeBeforeClose = await activeTitles(win)
  check(results.activeBeforeClose.length === 2, `each web pane has one active tab (${results.activeBeforeClose.join(', ')})`)
  await delay(2000)

  await closeApp(h)
  const tabFile = JSON.parse(fs.readFileSync(path.join(PROFILE, 'tabs.json'), 'utf8'))
  check(tabFile.tabs.length === 3 && tabFile.tabs.every((t) => t.url.startsWith(srv.origin)), 'closing wrote the three tabs to the tab file')
}

async function secondRun(electron, srv, nonce) {
  const since = Date.now()
  // 관측 — 시험 페이지를 공개 주소로 친다(로컬 네트워크 접근 검사, PRD §9)
  const h = await launch(electron, [`--ip-address-space-overrides=127.0.0.1:${srv.port}=public`])
  const { app, win, origin, pid } = h
  say('relaunched on', origin)
  check(await chatRegion(win).isVisible() && await chatPane(win).getByTestId('browser-strip').count() === 0,
    'the app starts with Chat in view and no strip over it')
  await webTab(win, 'Smoke three').waitFor({ timeout: 15_000 })
  check(await tabCount(win) === 3, 'the three web tabs came back')
  check(await win.getByRole('tablist', { name: /^Browser tabs/ }).count() === 2, 'the two web panes came back')
  // 구획마다 고른 칸만 싣는다 — 고르지 않은 칸은 싣지 않는다(프로세스도 없다). 고른 칸은 닫을 때 구획마다 골라 둔 칸 그대로다.
  const active = await activeTitles(win)
  check(sameSet(active, results.activeBeforeClose), `each pane came back on the tab it had open (${active.join(', ')})`)
  const wanted = new Set(active.map((title) => TITLE_PATHS[title]))
  await waitFor('the active tab of each pane to load', () => [...wanted].every((p) => srv.requests.some((r) => r.at >= since && r.path === p)),
    { timeoutMs: 30_000 })
  await delay(1500)
  const asked = new Set(srv.requests.filter((r) => r.at >= since && r.path !== '/report' && r.path !== '/favicon.ico').map((r) => r.path))
  check(asked.size === wanted.size && [...asked].every((p) => wanted.has(p)), `only the active tab of each pane loaded (${[...asked].join(', ')})`)
  check((await webTabContents(app)).length === wanted.size, 'no page process for the tabs that are not active in their pane')

  const inactive = Object.keys(TITLE_PATHS).find((title) => !active.includes(title))
  await webTab(win, inactive).click()
  const back = await waitFor('the restored tab to load once it is chosen', () => srv.requests.find((r) => r.at >= since && r.path === TITLE_PATHS[inactive]),
    { timeoutMs: 30_000 })
  check(back.cookie.includes(`smoke_session=${nonce}`), 'the cookie from the first run survived the relaunch')
  results.cookieAfterRelaunch = true

  // 관측 — 공개 주소로 친 페이지가 앱 API 에 닿는가
  const lnaNonce = crypto.randomBytes(4).toString('hex')
  await navigateIn(webPane(win), `${srv.origin}/probe?tag=lna&app=${encodeURIComponent(origin)}&nonce=${lnaNonce}`)
  const lna = await waitFor('the public-address probe', () => report(srv, 'app', 'lna'), { timeoutMs: 30_000 }).catch(() => null)
  await delay(1500)
  const shellLog = fs.readFileSync(path.join(ROOT, 'logs', 'desktop.log'), 'utf8')
  const refused = [...shellLog.matchAll(/web tab permission refused \{[^\n]*"kind":"([\w-]+)"/g)].map((m) => m[1])
    .filter((k) => /local|loopback|unknown/.test(k))
  results.localNetworkAccess = { page: lna, backend: backendLogStatuses(lnaNonce), refusedPermissions: [...new Set(refused)] }
  say('observation — local network access from a page marked public:', JSON.stringify(results.localNetworkAccess))

  // 8. Settings › Browser — Clear browsing data, Restore web tabs on start
  await win.getByRole('button', { name: /^Menu/ }).click()
  await win.getByRole('menuitem', { name: 'Settings', exact: true }).click()
  const settings = win.getByRole('dialog', { name: 'Settings', exact: true })
  const section = settings.getByTestId('browser-settings')
  await section.getByRole('button', { name: 'Clear browsing data', exact: true }).click()
  await win.getByRole('dialog', { name: 'Clear browsing data?' }).getByRole('button', { name: 'Clear', exact: true }).click()
  await section.getByRole('status').getByText('Browsing data cleared', { exact: true }).waitFor({ timeout: 30_000 })
  check(!fs.existsSync(path.join(PROFILE, 'tabs.json')), 'clearing removed the tab file')
  const restore = section.getByRole('checkbox', { name: 'Restore web tabs on start' })
  await restore.uncheck()
  await waitFor('the setting to be saved', () => {
    const file = path.join(PROFILE, 'settings.json')
    return fs.existsSync(file) && JSON.parse(fs.readFileSync(file, 'utf8')).restoreTabs === false
  }, { timeoutMs: 10_000 })
  await restore.check()
  await win.keyboard.press('Escape')
  await waitFor('the web tabs to go', async () => (await tabCount(win)) === 0, { timeoutMs: 10_000 })
  check(await win.getByRole('tablist', { name: /^Browser tabs/ }).count() === 0, 'clearing closed every web tab, and their panes with them')
  const cleared = Date.now()
  await openInNewTab(win, `${srv.origin}/probe?tag=after-clear`)
  const fresh = await waitFor('the probe after clearing', () => srv.requests.find((r) => r.at >= cleared && r.path === '/probe'), { timeoutMs: 30_000 })
  check(!fresh.cookie.includes('smoke_session='), 'the site cookie is gone after Clear browsing data')

  // 9. 앱 화면의 링크는 웹 칸이다(D193). 주 프로세스의 shell.openExternal 을 세는 함수로 바꿔 끼운다 — 이 PC 의 브라우저를 띄우지 않는다.
  //    앱 문서에 시험 페이지로 가는 링크를 잠깐 놓고 Playwright 로 사람처럼 누른다(새 창 · 같은 창 이동 · 앱 출처).
  const counted = await app.evaluate(({ shell }) => {
    globalThis.smokeOpened = []
    shell.openExternal = async (url) => { globalThis.smokeOpened.push(String(url)) }
    return String(shell.openExternal).includes('smokeOpened')
  })
  check(counted, 'shell.openExternal is counted, not run, from here on')
  const openedOutside = () => app.evaluate(() => globalThis.smokeOpened)
  const clickAppLink = async (href, target) => {
    await win.evaluate(([to, where]) => {
      const a = Object.assign(document.createElement('a'), { id: 'smoke-app-link', href: to, textContent: 'smoke app link' })
      if (where) a.target = where
      a.style.cssText = 'position:fixed;top:8px;left:8px;z-index:2147483647;padding:4px;background:white;color:black'
      document.body.appendChild(a)
    }, [href, target])
    await win.locator('#smoke-app-link').click({ noWaitAfter: true })
    await win.evaluate(() => document.getElementById('smoke-app-link')?.remove())
  }
  const appDocument = () => app.evaluate(({ BrowserWindow }) => {
    const wc = BrowserWindow.getAllWindows().find((w) => !w.getParentWindow()).webContents
    return { url: wc.getURL(), loading: wc.isLoading() }
  })
  for (const [tag, target, how] of [['app-blank', '_blank', 'a target=_blank link'], ['app-same', null, 'a same-window link']]) {
    // Chat 을 떠나는 길 - 레일의 Agent Hub 항목이다(예전 `Agents` 탭은 WP02 가 Agent Hub 로 바꿨고, 사이드바 `Agents` 목록은 레일과 함께 걷혔다)
    await win.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await chatRegion(win).waitFor({ state: 'hidden', timeout: 10_000 })
    await clickAppLink(`${srv.origin}/title?tag=${tag}`, target)
    // 셸이 같은 창 이동을 will-navigate 에서 취소하면 Playwright 는 그 이동을 끝나지 않은 것으로 쥐고 locator 의 기다림이 "waiting for navigation
    // to finish" 에서 멈춘다(2026-10-16 실측 — 그때 앱 창은 불러오는 중이 아니고 주소도 그대로였다). 기다리지 않는 조회로 Chat 이 나온 것을 본 뒤
    // 같은 주소의 replaceState 로 Playwright 의 묵은 이동을 걷는다 — 하네스의 일이고 제품은 하지 않는다.
    await waitFor('Chat to come forward', () => chatRegion(win).isVisible(), { timeoutMs: 15_000 })
    if (!target) await win.evaluate(() => history.replaceState(history.state, '', location.href))
    const linked = webTab(win, `Smoke ${tag}`)
    await linked.waitFor({ timeout: 30_000 })
    await waitFor(`the ${tag} page to load`, () => report(srv, 'bridge', tag), { timeoutMs: 30_000 })
    const doc = await appDocument()
    const at = new URL(doc.url)
    check(await linked.getAttribute('aria-selected') === 'true' && at.origin === origin && at.pathname === '/' && !doc.loading,
      `${how} on a Nabla screen opened a web tab that is active in its pane in Chat, and the app stayed on its document (${doc.url}, loading ${doc.loading})`)
  }
  const tabsBefore = await tabCount(win)
  await clickAppLink(`${origin}/?smoke=app-origin`, '_blank')
  await delay(1500)
  check(await tabCount(win) === tabsBefore, 'a link to the app origin opened no web tab')
  check((await openedOutside()).length === 0, 'no Nabla screen link reached the system browser')
  // 마지막으로 연 칸(app-same)은 자기 구획에서 고른 칸이다 — 그 구획의 도구 줄 메뉴로 연다
  await paneWith(win, webTab(win, 'Smoke app-same')).getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await win.getByRole('menuitem', { name: 'Open in system browser' }).click()
  const outside = await waitFor('the menu item to ask for the system browser', async () => {
    const list = await openedOutside()
    return list.length ? list : null
  }, { timeoutMs: 10_000 })
  check(outside.length === 1 && outside[0].startsWith(`${srv.origin}/title?tag=app-same`),
    `More › Open in system browser asked for the system browser once, with the tab's address (${outside.join(', ')})`)
  results.externalOpen = { appLinks: 'web tab', systemBrowserCalls: outside }

  await panesStep(app, win, srv)
  await railTooltipStep(app, win)

  check(!dialogNames(pid).length, 'no native window is left open')
  await closeApp(h)
}

// 10. 구획(D196) — 앞 단계가 남긴 웹 구획 하나(칸 여럿)를 More › Split right 로 둘로 갈라 나란히 둔다. 두 칸은 동시에 보이고(셸의 뷰 둘이 보임),
// 두 뷰의 자리는 겹치지 않으며 각자 제 구획의 `web-pane` 사각형(× 확대 비율)에 놓인다. 페이지에 포커스를 주면 셸의 `focused` 가 그 칸을 가리키고,
// 페이지 안에서 누른 Ctrl+L 은 그 칸이 든 구획의 주소 칸에 포커스를 둔다. 두 구획이 함께 보여도 마이크를 묻는 것은 포커스를 가진 페이지 하나다 —
// 포커스 없는 쪽의 요청은 묻지 않고 거절된다(`shown()` 은 둘 다 참이고 `wc.isFocused()` 가 가른다). Playwright 의 마우스는 앱 문서로만 가서 네이티브
// 뷰를 누르지 못하므로 포커스는 `focusTab`(사람이 누른 것과 같은 포커스 이동)으로, 키는 `sendInputEvent`(셸의 before-input-event 를 지난다)로 준다.
async function panesStep(app, win, srv) {
  check(await webPane(win).getByRole('tab').count() >= 2, 'the web pane holds at least two tabs, so one can be split out')
  await splitRight(win, webPane(win))
  await webPane(win, 2).waitFor({ timeout: 10_000 })
  check(await win.getByRole('tablist', { name: /^Browser tabs/ }).count() === 2, 'two web panes now sit side by side')

  // 보이는 뷰는 정확히 둘이고, 각 뷰가 제 구획의 web-pane 사각형에 놓인다(반올림 한 칸까지)
  const zoom = await appZoom(app)
  const edge = (n) => Math.round(n * zoom)
  const dipOf = (box) => ({ x: edge(box.x), y: edge(box.y), width: edge(box.x + box.width) - edge(box.x), height: edge(box.y + box.height) - edge(box.y) })
  const near = (a, b) => ['x', 'y', 'width', 'height'].every((k) => Math.abs(a[k] - b[k]) <= 1)
  const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height
  const placed = await waitFor('both views to sit on their panes', async () => {
    const dom = []
    for (const n of [1, 2]) {
      const box = await webPane(win, n).getByTestId('web-pane').boundingBox()
      if (!box) return null
      dom.push(dipOf(box))
    }
    const visible = (await shellViews(app)).filter((v) => v.visible)
    if (visible.length !== 2) return null
    const pair = dom.map((rect) => visible.find((v) => near(v.bounds, rect)))
    return pair.every(Boolean) && pair[0] !== pair[1] ? { dom, pair } : null
  }, { timeoutMs: 20_000, everyMs: 500 })
  const [left, right] = placed.pair
  check(left.bounds.width > 0 && right.bounds.width > 0 && !overlap(left.bounds, right.bounds) && left.bounds.x < right.bounds.x,
    `both web tabs are visible side by side with their own places (${JSON.stringify(left.bounds)} · ${JSON.stringify(right.bounds)}, zoom ${zoom})`)
  results.panes = { zoom, dom: placed.dom, views: placed.pair.map((v) => v.bounds) }

  // 페이지에 포커스를 주면 셸의 focused 가 그 칸의 id 다
  for (const [i, view] of placed.pair.entries()) {
    const focus = await focusTab(app, view.url)
    if (!focus.view) fail(`the page at ${view.url} did not take focus (${JSON.stringify(focus)}) — keep the desktop free while the smoke runs`)
    const id = (await shellState(win)).tabs.find((t) => new URL(t.url).href === new URL(view.url).href)?.id
    check(Boolean(id), `the shell lists the tab of pane ${i + 1}`)
    await waitFor(`the shell to report pane ${i + 1} as focused`, async () => (await shellState(win)).focused === id, { timeoutMs: 10_000 })
    say('ok', `focused follows the page that took focus (pane ${i + 1})`)
  }

  // 페이지 안에서 누른 Ctrl+L → 그 칸이 든 구획의 주소 칸(다른 구획의 것이 아니다)
  const addressFocused = (pane) => pane.getByRole('textbox', { name: 'Web address' }).evaluate((el) => el === document.activeElement)
  for (const [i, view] of placed.pair.entries()) {
    const own = webPane(win, i + 1)
    const other = webPane(win, i === 0 ? 2 : 1)
    await focusTab(app, view.url)
    await pressInTab(app, view.url, 'L', ['control'])
    await waitFor(`Ctrl+L in pane ${i + 1} to focus its address`, () => addressFocused(own), { timeoutMs: 10_000 })
    check(!(await addressFocused(other)), `Ctrl+L in the page of pane ${i + 1} focused that pane's address, not the other pane's`)
  }
  results.panes.ctrlL = true

  // 마이크 — 왼쪽 페이지에 포커스를 둔 채 오른쪽(보이지만 포커스 없는) 페이지가 요청하면 묻지 않고 바로 거절한다. 포커스를 가진 페이지의 요청은
  // 그 구획에 띠를 띄우고 다른 구획에는 띠가 없다. 이 단계의 마지막이라 두 페이지를 새 주소로 보낸다(앞의 pair 의 주소는 이 아래에서 쓰지 않는다).
  const host = new URL(srv.origin).hostname
  await navigateIn(webPane(win, 2), `${srv.origin}/probe?tag=unfocused&mediaIn=6000`)
  await waitFor('the right pane page to load', () => report(srv, 'bridge', 'unfocused'), { timeoutMs: 30_000 })
  const holding = await focusTab(app, left.url)
  if (!holding.view) fail(`the left page did not take focus (${JSON.stringify(holding)}) — keep the desktop free while the smoke runs`)
  const refusedAsk = await waitFor('the request of the page without focus to be answered',
    () => srv.reports.find((r) => r.kind === 'media' && r.tag === 'unfocused'), { timeoutMs: 30_000 })
  check(refusedAsk.result === 'NotAllowedError' && refusedAsk.ms < 10_000,
    `a visible page without focus was refused at once, not asked (${refusedAsk.result} after ${refusedAsk.ms} ms)`)
  check(await win.getByTestId('permission-bar').count() === 0, 'no permission bar for the page without focus')

  await navigateIn(webPane(win, 1), `${srv.origin}/probe?tag=focused&media=1`)
  await waitFor('the left pane page to load', () => report(srv, 'bridge', 'focused'), { timeoutMs: 30_000 })
  const bar = webPane(win, 1).getByTestId('permission-bar')
  await waitFor('the permission bar in the pane of the page with focus', async () => {
    await focusTab(app, `${srv.origin}/probe?tag=focused`)
    return bar.isVisible()
  }, { timeoutMs: 20_000, everyMs: 1000 })
  check((await bar.textContent()).includes(`${host} wants to use your microphone`) && await webPane(win, 2).getByTestId('permission-bar').count() === 0,
    'the page with focus was asked, in its own pane, and the other pane shows no bar')
  await bar.getByRole('button', { name: 'Block', exact: true }).click()
  const blocked = await waitFor('the blocked request', () => srv.reports.find((r) => r.kind === 'media' && r.tag === 'focused'), { timeoutMs: 20_000 })
  check(blocked.result === 'NotAllowedError', 'Block refused the request of the page with focus')
  results.panes.microphone = { withoutFocus: `${refusedAsk.result} after ${refusedAsk.ms} ms, no bar`, withFocus: 'asked in its own pane, Block refused' }
}

// 11. 레일 툴팁(app-frame AF2 — PRD §4.4 · §13.4). 웹 칸 하나를 Chat 구획의 왼쪽 가장자리로 끌어 Chat 왼쪽의 새 구획으로 떼면(D660 - 웹 칸은 Chat 구획에 들지 않는다)
// 그 칸이 새 구획의 고른 칸이라 네이티브 뷰가 레일 바로 오른쪽에 서고, 레일 항목의 툴팁(오른쪽 6px)이 그 위에 겹쳐 뜬다. 겹치는 동안은 덮개가 걸려 셸이 뷰를 숨기고 툴팁이 닫히면 돌려준다 — 뷰의 보임(`getVisible`)을 주 프로세스에서
// 그대로 읽는다. Tab 포커스는 바로 뜨고 Esc 로 닫히며, 호버는 300ms 뒤 뜨고 포인터가 항목과 툴팁에서 떠나면 닫힌다. 끌어 놓기는 구획 스펙(chat-browser-panes.spec.js)과 같은
// 마우스 길이고 Playwright 의 마우스는 앱 문서로만 가므로 네이티브 뷰는 가리지 못한다 — 뷰 아래의 레일 항목은 문서의 것이라 그대로 눌린다.
async function railTooltipStep(app, win) {
  const rail = (name) => win.locator('aside').getByRole('button', { name, exact: true })
  const tooltip = win.getByTestId('rail-tooltip')
  const isFocused = (locator) => locator.evaluate((el) => el === document.activeElement)
  const zoom = await appZoom(app)
  const edge = (n) => Math.round(n * zoom)
  const dipOf = (box) => ({ x: edge(box.x), y: edge(box.y), width: edge(box.x + box.width) - edge(box.x), height: edge(box.y + box.height) - edge(box.y) })
  const near = (a, b) => ['x', 'y', 'width', 'height'].every((k) => Math.abs(a[k] - b[k]) <= 1)
  const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height
  const names = ['Workspace', 'Agent Hub', 'Menu']

  // 첫 웹 구획의 첫 칸을 Chat 구획 몸통의 왼쪽 가장자리로 끈다 - 가장자리는 쪼개기라 그 칸이 Chat 왼쪽의 새 구획이 된다(가운데는 Chat 옆 자리로 돌아 오른쪽에 남는다)
  const first = webPane(win).getByRole('tab').first()
  const title = await first.getAttribute('aria-label')
  const body = await win.getByTestId('nabla-pane-body').boundingBox()
  const from = await first.boundingBox()
  const sx = from.x + from.width / 2
  const sy = from.y + from.height / 2
  await win.mouse.move(sx, sy)
  await win.mouse.down()
  await win.mouse.move(sx + 12, sy + 12, { steps: 4 })
  await win.mouse.move(body.x + body.width * 0.05, body.y + body.height / 2, { steps: 12 })
  await win.mouse.up()
  const leftPane = paneWith(win, webTab(win, title))
  await waitFor('the dragged web tab to stand chosen in its own pane left of Chat', async () => {
    const [left, chat] = [await leftPane.boundingBox(), await chatPane(win).boundingBox()]
    return Boolean(left && chat) && left.x + left.width <= chat.x + 1 && await webTab(win, title).getAttribute('aria-selected') === 'true'
  }, { timeoutMs: 10_000 })

  // 그 칸의 뷰는 레일 바로 오른쪽에 선다(사이에 아무 구획도 없다) - 셸이 놓은 사각형(DIP)이 문서의 web-pane 사각형(× 확대 비율)과 맞는다
  const railBox = await win.locator('aside').boundingBox()
  const placed = await waitFor('the web view to stand right next to the rail', async () => {
    const box = await leftPane.getByTestId('web-pane').boundingBox()
    if (!box || Math.abs(box.x - (railBox.x + railBox.width)) > 1) return null
    const rect = dipOf(box)
    return (await shellViews(app)).some((v) => v.visible && near(v.bounds, rect)) ? { box, rect } : null
  }, { timeoutMs: 20_000, everyMs: 500 })
  say('ok', `the selected web tab of the pane left of Chat stands right of the rail (${JSON.stringify(placed.rect)}, zoom ${zoom})`)
  const hidden = async () => (await shellViews(app)).every((v) => !v.visible)
  const shown = async () => (await shellViews(app)).some((v) => v.visible && near(v.bounds, placed.rect))

  // Tab 포커스 — 키보드 포커스(`:focus-visible`)는 기다림 없이 툴팁을 띄우고, 툴팁은 뷰와 겹치므로 뷰가 숨는다. Esc 는 툴팁만 닫고 뷰가 돌아온다
  await rail('Chat').focus()
  for (const name of names) {
    for (let i = 0; i < 24 && !(await isFocused(rail(name))); i += 1) await win.keyboard.press('Tab')
    if (!(await isFocused(rail(name)))) fail(`Tab never reached the ${name} item`)
    await tooltip.waitFor({ state: 'visible', timeout: 3000 })
    check(overlap(dipOf(await tooltip.boundingBox()), placed.rect), `the ${name} tooltip came up at once with keyboard focus, over the web view`)
    await waitFor(`the web view to hide under the ${name} tooltip`, hidden, { timeoutMs: 5000, everyMs: 100 })
    if (OPTIONS.railHold > 0 && name === names[0]) {
      say(`holding ${OPTIONS.railHold} s with the ${name} tooltip up — take the OS screen capture of the window now`)
      await delay(OPTIONS.railHold * 1000)
    }
    await win.keyboard.press('Escape')
    await tooltip.waitFor({ state: 'hidden', timeout: 3000 })
    await waitFor(`the web view to come back when the ${name} tooltip closed`, shown, { timeoutMs: 5000, everyMs: 100 })
    say('ok', `Esc closed the ${name} tooltip and the web view came back`)
  }

  // 호버 — 300ms 머문 뒤 뜨고, 포인터가 항목과 툴팁에서 떠나면(웹 칸 자리의 한가운데로) 닫혀 뷰가 돌아온다
  const away = { x: placed.box.x + placed.box.width * 0.6, y: placed.box.y + placed.box.height * 0.5 }
  for (const name of names) {
    await rail(name).hover()
    await tooltip.waitFor({ state: 'visible', timeout: 5000 })
    await waitFor(`the web view to hide under the hovered ${name} tooltip`, hidden, { timeoutMs: 5000, everyMs: 100 })
    await win.mouse.move(away.x, away.y, { steps: 6 })
    await tooltip.waitFor({ state: 'hidden', timeout: 5000 })
    await waitFor(`the web view to come back when the pointer left the ${name} item`, shown, { timeoutMs: 5000, everyMs: 100 })
    say('ok', `the ${name} tooltip came with the pointer, hid the web view, and gave it back when the pointer left`)
  }
  results.railTooltip = { zoom, view: placed.rect, items: names }
}

async function main() {
  if (process.platform !== 'win32') fail('the browser smoke drives the Windows test installer')
  const args = parseArgs(process.argv.slice(2), {}, ['installer', 'build', 'fresh', 'keep', 'work', 'rail-hold'])
  OPTIONS.railHold = typeof args['rail-hold'] === 'string' && Number.parseFloat(args['rail-hold']) > 0 ? Number.parseFloat(args['rail-hold']) : 0
  const work = path.resolve(typeof args.work === 'string' ? args.work : fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-browser-smoke-')))
  const installer = path.resolve(args.build ? buildInstaller(args.build, work) : String(args.installer || ''))
  if (!args.build && typeof args.installer !== 'string') fail('give --installer <test setup.exe> or --build <version>')
  // 넘겨받은 설치 파일이 시험 정체성의 것인가 — 릴리스 설치 파일을 /S 로 깔면 실제 설치를 조용히 덮는다
  if (path.basename(installer) !== ARTIFACT) fail(`--installer must be the test installer ${ARTIFACT}, got ${path.basename(installer)}`)
  const { _electron } = require(path.join(REPO, 'frontend', 'node_modules', 'playwright'))

  await freshen(args.fresh === true)
  check(!fs.existsSync(PROFILE), `the test browser profile starts fresh (${PROFILE})`)
  const nonce = crypto.randomBytes(6).toString('hex')
  const srv = await startPageServer(nonce)
  say('test pages on', srv.origin)
  try {
    say('installing', installer)
    const installed = spawnSync(installer, ['/S'], { stdio: 'inherit' })
    check(installed.status === 0 && fs.existsSync(EXE), `the test build installed silently (${EXE})`)
    await firstRun(_electron, srv, nonce, work)
    await secondRun(_electron, srv, nonce)
    say('results', JSON.stringify(results))
    say('PASS')
  } finally {
    if (testAppProcesses().length) spawnSync(TASKKILL, ['/IM', `${FLAVOR.productName}.exe`, '/T', '/F'], { stdio: 'ignore' })
    srv.server.close()
    // 다음에 사람이 띄운 시험 설치본이 mock 으로 뜨지 않게 — 손잡이 파일은 지운다
    fs.rmSync(path.join(PLACES.userData, 'test-mock.json'), { force: true })
    if (args.keep !== true && fs.existsSync(UNINSTALLER)) {
      say('uninstalling the test install (pass --keep to leave it)')
      spawnSync(UNINSTALLER, ['/S'], { stdio: 'inherit' })
    }
  }
}

main().catch((err) => {
  console.error('[browser-smoke] FAIL', err.stack || err.message || err)
  if (Object.keys(results).length) console.error('[browser-smoke] partial results', JSON.stringify(results))
  process.exit(1)
})
