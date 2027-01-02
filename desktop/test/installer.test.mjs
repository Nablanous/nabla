// 설치 파일의 사용자 스크립트(assets/installer.nsh) - 옛 판을 지우지 못한 갱신이 옛 판 위에 새 판을 덮어 풀지 않게 resources 를 먼저 걷고, 쓰이는
// 중이라 걷지 못하면 설치를 멈춘다. 실제 굽기 · 설치는 여기서 돌지 않는다 - 스크립트의 글에서 갈래의 순서와 나가는 길을 잰다. electron-builder 의 템플릿이 깔려 있으면(desktop 의
// npm ci) 그 훅이 아직 옛 제거기와 새 판 풀기 사이에서 불리는지, 앱이 있는지 재는 $appExe 가 그 앞에서 정해지는지, 이 스크립트가 갈음하는 기본 판정과
// 이름으로 부르는 알림 글이 그대로인지 잰다.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import { once } from 'node:events'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const { configFor, ENGINE_RESOURCE } = require('../scripts/builder-config.cjs')

const DESKTOP = path.join(path.dirname(fileURLToPath(import.meta.url)), '..')
const IDENTITIES = ['release', 'test']
const SCRIPT = path.join(DESKTOP, 'assets', 'installer.nsh')
const code = fs.readFileSync(SCRIPT, 'utf8').split(/\r?\n/).filter((line) => !/^\s*;/.test(line)).join('\n')
const check = code.match(/^!macro customUnInstallCheck\n([\s\S]*?)^!macroend$/m)?.[1] ?? ''
const lines = check.split('\n').map((line) => line.trim()).filter(Boolean)

const RESOURCES = '$INSTDIR\\resources'
const INSTALLED = '${if} ${FileExists} "$appExe"'
const MOVE = `Rename "${RESOURCES}" "$R2"`
// 속성 조회 - 값은 $R3, Windows 의 마지막 오류는 스택으로 나와 $R4 가 받는다
const LOOKUP = `System::Call 'kernel32::GetFileAttributesW(w "${RESOURCES}") i .R3 ? e'`
const NO_NAME = 'StrCpy $R2 ""'

// `start` 줄이 여는 갈래(${if} · ${ifNot} · ${do})를 닫는 줄의 자리. ${elseif} · ${else} · ${andIf} 는 깊이를 바꾸지 않는다
function blockEnd(start) {
  let depth = 0
  for (let at = start; at < lines.length; at += 1) {
    if (/^\$\{(if|ifNot|do)\}/i.test(lines[at])) depth += 1
    else if (/^\$\{(endif|loop)\}/i.test(lines[at]) && --depth === 0) return at
  }
  return -1
}

// 앱이 깔린 폴더의 갈래와 그 안의 걷기 고리 - 고리 안은 한 번의 시도다
function clearing() {
  const installed = lines.indexOf(INSTALLED)
  const end = blockEnd(installed)
  const loop = lines.indexOf('${do}', installed)
  const loopEnd = blockEnd(loop)
  return { installed, end, loop, loopEnd, body: lines.slice(installed + 1, end), attempt: lines.slice(loop + 1, loopEnd), after: lines.slice(loopEnd + 1, end) }
}

function templates() {
  try {
    return path.join(path.dirname(require.resolve('app-builder-lib/package.json')), 'templates', 'nsis')
  } catch {
    return null
  }
}
const TEMPLATES = templates()

test('both identities build their installer with the update script', () => {
  for (const name of IDENTITIES) {
    assert.equal(path.resolve(DESKTOP, configFor(name).nsis.include), SCRIPT, name)
  }
})

test('an install that goes on takes resources away first where the app is installed, and every layer, the engine included, lives there', () => {
  assert.ok(check, 'installer.nsh defines customUnInstallCheck')
  const judged = check.indexOf('${endif}')
  const installed = check.indexOf(INSTALLED)
  const move = check.indexOf(MOVE)
  assert.ok(judged > 0 && installed > judged, 'the clear is decided after the result of the old uninstaller is judged, outside its branches')
  const { installed: at, end, loop, loopEnd, body } = clearing()
  assert.ok(at >= 0 && end > at && loop > at && loopEnd > loop && loopEnd < end, `the clear is one loop inside the installed branch: ${[at, loop, loopEnd, end]}`)
  const touching = lines.flatMap((line, index) => (line.includes(RESOURCES) ? [index] : []))
  assert.ok(move > installed && touching.length === 2 && touching.every((index) => index > loop && index < loopEnd),
    'only a folder that holds the app loses its resources - a first install, even into a folder chosen with /D=, keeps the folder it found: ' +
    `resources is looked up and moved inside that loop and named nowhere else (${touching})`)
  assert.deepEqual(lines.slice(end + 1), ['ClearErrors'], 'the error flag is cleared only where the hook hands the install on, after the clear is over')
  assert.deepEqual([body.slice(1, 5), body.slice(-4)], [['Push $R1', 'Push $R2', 'Push $R3', 'Push $R4'], ['Pop $R4', 'Pop $R3', 'Pop $R2', 'Pop $R1']],
    'the hook hands back the registers it uses')
  assert.deepEqual([...new Set([...check.matchAll(/\$R(\d)/g)].map((found) => Number(found[1])))].sort(), [0, 1, 2, 3, 4],
    'the hook reads $R0 (the old uninstaller\'s exit code) and writes only the registers it saves')
  for (const to of [ENGINE_RESOURCE.to, ...IDENTITIES.flatMap((name) => configFor(name).extraResources.map((entry) => entry.to))]) {
    assert.ok(!path.isAbsolute(to) && !to.split(/[\\/]/).includes('..'), `${to} lands under resources`)
  }
})

test('the old resources are moved aside in one step and never deleted in place', () => {
  const { attempt, after } = clearing()
  // 제자리 RMDir /r 은 쓰이는 중인 파일을 만나면 지울 수 있는 것만 지우고 나머지를 남긴다 - 옛 조각이 새 판 곁에 남거나, 멈추면 반쯤 지워진 앱이 남는다
  assert.ok(!lines.some((line) => /^(RMDir|Delete)\b/.test(line) && line.includes(RESOURCES)), 'nothing deletes resources where it stands')
  const named = attempt.indexOf('GetTempFileName $R2 "$INSTDIR"')
  const move = attempt.indexOf(MOVE)
  assert.ok(named > 0 && attempt[named - 1] === 'ClearErrors' && move > named,
    'resources moves to a fresh name inside the install folder - the same volume, so the move is one rename - and the name is asked for with a clean error flag')
  // 옮기기의 성패는 옮기기 자신의 오류 깃발로 잰다 - 자리 표시 파일을 지운 Delete 의 깃발이 섞이지 않게 그 사이에서 한 번 더 내린다
  assert.deepEqual(attempt.slice(named + 1, move + 5),
    ['${ifNot} ${Errors}', 'Delete "$R2"', 'ClearErrors', MOVE, '${ifNot} ${Errors}', '${exitDo}', '${endif}', '${endif}'],
    'the move is tried only with a name to move to, the placeholder file of that name is removed first, and only a move without an error leaves the loop')
  // 지우는 것은 옮기기가 성공한 그 폴더뿐이다 - $R2 는 시도마다 비우고 시작하고, 옮기지 못한 시도 뒤에도 비운다
  const written = attempt.flatMap((line, at) => (/^(StrCpy|GetTempFileName|Pop) \$R2\b/.test(line) ? [at] : []))
  assert.deepEqual(written, [0, named, move + 5], '$R2 is written at the start of an attempt, when a name is asked for, and after a move that failed')
  assert.deepEqual([attempt[0], attempt[move + 5]], [NO_NAME, NO_NAME], 'an attempt that moved nothing leaves no name behind')
  assert.deepEqual(after.slice(0, 2), ['${if} $R2 != ""', 'RMDir /r "$R2"'], 'what is deleted is the folder that was moved aside, after the loop')
  assert.equal(lines.filter((line) => line.startsWith('RMDir')).length, 1, 'that is the only delete of a folder in the hook')
  assert.ok(!attempt.some((line) => line.startsWith('RMDir')), 'nothing is deleted while resources is still in place')
})

test('the new version is extracted only once resources is gone: a move that failed is tried again, then the install stops', () => {
  const { body, attempt } = clearing()
  const lookup = attempt.indexOf(LOOKUP)
  const move = attempt.indexOf(MOVE)
  // 없다고 보는 것은 조회가 "그런 파일이 없다"(2) · "그런 경로가 없다"(3)로 실패했을 때뿐이다 - 다른 실패(권한 · 공유 위반)는 있을 수 있다는 뜻이라 옮겨 본다
  assert.deepEqual(attempt.slice(lookup, lookup + 8),
    [LOOKUP, 'Pop $R4', '${if} $R3 = -1', '${if} $R4 = 2', '${orIf} $R4 = 3', '${exitDo}', '${endif}', '${endif}'],
    'resources counts as absent only when the lookup itself says there is no such file or path')
  assert.ok(lookup === 1 && move > lookup + 8, 'every attempt asks first, then moves')
  assert.ok(!check.includes(`\${FileExists} "${RESOURCES}`), 'a lookup that fails for another reason is not read as absence')
  const exits = attempt.flatMap((line, at) => (line === '${exitDo}' ? [at] : []))
  assert.deepEqual(exits, [lookup + 5, move + 2], 'the loop has two ways out: resources is plainly absent, or the move succeeded')
  assert.ok(!body.some((line) => /^(Goto|Return|Abort)\b/i.test(line) || /^[\w.]+:$/.test(line)), 'no jump leaves the clear another way')
  assert.deepEqual(attempt.slice(move + 5), [
    NO_NAME,
    'IntOp $R1 $R1 + 1',
    '${if} $R1 < 5',
    'Sleep 1000',
    '${else}',
    'DetailPrint `The previous version\'s resources are still in use.`',
    '${ifNot} ${Silent}',
    '${andIf} ${Cmd} `MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Some ${PRODUCT_NAME} files are still in use.$\\r$\\nClose ${PRODUCT_NAME}, then click Retry." /SD IDCANCEL IDRETRY`',
    'StrCpy $R1 0',
    '${else}',
    'SetErrorLevel 2',
    'Quit',
    '${endif}',
    '${endif}',
  ], 'a failed move waits a second and tries again; the fifth failure asks Retry or Cancel when someone is there to answer (never under /S), ' +
    'Retry starts a new round, and anything else stops the install with the code the failed-uninstaller branch uses')
})

test('an old uninstaller that failed still stops the install before anything is cleared', () => {
  const failed = check.slice(check.indexOf('${elseif} $R0 != 0'), check.indexOf('${endif}'))
  assert.match(failed, /MessageBox MB_OK\|MB_ICONEXCLAMATION "\$\(uninstallFailed\): \$R0" \/SD IDOK\n/)
  assert.match(failed, /SetErrorLevel 2\s+Quit/)
  // NSIS 는 조용한 설치(/S)에서도 /SD 가 없는 알림 창을 띄우고 기다린다 - 물을 사람이 없는 갱신이 창에 멈추지 않게 모든 창이 조용한 답을 지닌다
  const boxes = lines.filter((line) => line.includes('MessageBox '))
  assert.equal(boxes.length, 2)
  assert.ok(boxes.every((line) => / \/SD ID(OK|CANCEL)\b/.test(line)), 'every message box has an answer for a silent install, so an unattended update never waits on one')
  assert.ok(check.indexOf('${if} ${Errors}') < check.indexOf('${elseif} $R0 != 0'), 'an uninstaller that could not be launched is judged first')
  assert.ok(check.indexOf('${endif}') < check.indexOf(MOVE), 'the judgement is over before resources is touched')
})

test('electron-builder calls the hook between removing the old version and extracting the new one', { skip: !TEMPLATES && 'app-builder-lib is not installed (npm ci in desktop)' }, () => {
  const section = fs.readFileSync(path.join(TEMPLATES, 'installSection.nsh'), 'utf8')
  const order = ['StrCpy $appExe "$INSTDIR\\${APP_EXECUTABLE_FILENAME}"', '!insertmacro uninstallOldVersion SHELL_CONTEXT',
    '!insertmacro handleUninstallResult SHELL_CONTEXT', '!insertmacro installApplicationFiles']
    .map((line) => section.indexOf(line))
  assert.ok(order.every((at, index) => at >= 0 && (index === 0 || at > order[index - 1])), `installSection.nsh order changed: ${order}`)
  const util = fs.readFileSync(path.join(TEMPLATES, 'include', 'installUtil.nsh'), 'utf8')
  const handler = util.match(/^Function handleUninstallResult\r?\n[\s\S]*?^FunctionEnd/m)?.[0] ?? ''
  assert.match(handler, /"SHELL_CONTEXT"\s+!ifmacrodef customUnInstallCheck\s+!insertmacro customUnInstallCheck\s+Return/)
  // installer.nsh 가 되풀이하는 기본 판정(app-builder-lib 26.17.0) - 바뀌었으면 새 판정을 읽고 installer.nsh 와 이 값을 함께 맞춘다
  const normalized = handler.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).join('\n')
  assert.equal(crypto.createHash('sha256').update(normalized).digest('hex'), '850017017a18a4ebc778ff4cdab2ec39d31a230d328082bb451743e16132533a',
    'electron-builder changed handleUninstallResult, the judgement installer.nsh restates')
  // 스크립트가 템플릿에서 이름으로 빌려 쓰는 것 - 알림 글(언어 문자열)과 제품 이름. 사라지면 굽기가 NSIS 오류 · 경고로 멈춘다
  const messages = fs.readFileSync(path.join(TEMPLATES, 'messages.yml'), 'utf8')
  const borrowed = [...new Set([...check.matchAll(/\$\((\w+)\)/g)].map((found) => found[1]))]
  assert.deepEqual(borrowed, ['uninstallFailed'])
  for (const name of borrowed) {
    assert.match(messages, new RegExp(`^${name}:$`, 'm'), `electron-builder no longer ships the ${name} message installer.nsh shows`)
  }
  assert.deepEqual([...new Set([...check.matchAll(/\$\{([A-Z_]+)\}/g)].map((found) => found[1]))], ['PRODUCT_NAME'])
  assert.match(fs.readFileSync(path.join(TEMPLATES, 'common.nsh'), 'utf8'), /^Name "\$\{PRODUCT_NAME\}"/m,
    'the templates no longer name the product with the PRODUCT_NAME define installer.nsh shows')
})

// 앱 묶음의 풀기와 설치 마무리(D875). 상류는 풀기를 갈음하는 자리를 주지 않아 installer.nsh 가 앱이 떠 있는지 재는 훅에서 풀기 매크로를 바꿔 놓는다 - 상류가 차례나 그 매크로들을
// 바꾸면 여기서 멈춘다. 바뀐 상류를 읽고 unpack.nsh · installer.nsh 와 아래의 값을 함께 맞춘다
const macro = (text, name) => text.replace(/\r\n/g, '\n').match(new RegExp(`^!macro ${name}\\b.*\\n([\\s\\S]*?)^!macroend`, 'm'))?.[1] ?? ''
const trimmed = (text) => text.split('\n').map((line) => line.trim()).filter(Boolean)
const digest = (text) => crypto.createHash('sha256').update(trimmed(text).join('\n')).digest('hex')

test('FIND_PROCESS follows electron-builder except for counting a single CIM result',
  { skip: !TEMPLATES && 'app-builder-lib is not installed (npm ci in desktop)' }, () => {
    const upstream = fs.readFileSync(path.join(TEMPLATES, 'include', 'allowOnlyOneInstallerInstance.nsh'), 'utf8')
    const find = macro(upstream, 'FIND_PROCESS')
    assert.equal(digest(find), 'd66e949e529295fe2776bfdb0b377b11145efa9a9d0ec49868f82439b60632ba',
      'electron-builder changed FIND_PROCESS, which installer.nsh replaces')
    assert.deepEqual(trimmed(macro(code, 'FIND_PROCESS')), trimmed(find.replace('((Get-CimInstance', '(@(Get-CimInstance')))
    const hook = trimmed(macro(code, 'customCheckAppRunning'))
    const replace = hook.indexOf('!macroundef FIND_PROCESS')
    assert.ok(replace >= 0 && replace < hook.indexOf('!insertmacro _CHECK_APP_RUNNING'))
    assert.equal(hook[replace + 1], '!include "${NABLA_SCRIPTS}\\installer.nsh"')
  })

test('Windows PowerShell 5.1 detects zero, one and two processes under the install folder',
  { skip: process.platform !== 'win32' }, async () => {
    const command = macro(code, 'FIND_PROCESS').match(/-C "([^"]+)"/)?.[1]
    assert.ok(command?.includes('$INSTDIR'))
    const env = { SystemRoot: process.env.SystemRoot }
    const system = path.join(env.SystemRoot, 'System32')
    const powershell = path.join(system, 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'installer process-'))
    const exe = path.join(dir, 'holder.exe')
    const children = []
    try {
      fs.copyFileSync(path.join(system, 'cmd.exe'), exe)
      // NSIS 가 넘기는 대로 달러 기호와 설치 경로만 풀고, 조회 오류는 '없음'(1)과 구별한다.
      const probe = command.replaceAll('$$', '$').replace('$INSTDIR', () => dir.replaceAll("'", "''"))
      const script = `if ($PSVersionTable.PSVersion.ToString(2) -ne '5.1') { exit 2 }
        $ErrorActionPreference = 'Stop'
        try { ${probe} } catch { Write-Output $_; exit 3 }`
      const results = []
      for (let count = 0; count <= 2; count++) {
        if (count) {
          // /D 로 AutoRun 을 끄고 표준 입력을 기다린다. 자식 프로세스를 더 띄우지 않는다.
          const child = spawn(exe, ['/D', '/Q', '/K'], { env, windowsHide: true, stdio: ['pipe', 'ignore', 'ignore'] })
          await once(child, 'spawn')
          children.push(child)
        }
        const run = spawnSync(powershell, ['-NoProfile', '-NonInteractive', '-C', script],
          { env, windowsHide: true, encoding: 'utf8', timeout: 30000 })
        if (run.error) throw run.error
        assert.ok([0, 1].includes(run.status) && !run.stderr, `PowerShell exited ${run.status}: ${run.stdout}${run.stderr}`)
        assert.ok(children.every((child) => child.exitCode === null && child.signalCode === null))
        results.push(run.status)
      }
      assert.deepEqual(results, [1, 0, 0], 'FIND_PROCESS exit codes for 0, 1, 2 processes')
    } finally {
      await Promise.all(children.map(async (child) => {
        if (child.exitCode !== null || child.signalCode !== null) return
        const exited = once(child, 'exit')
        child.kill()
        await exited
      }))
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 })
    }
  })

test('the app package is unpacked by our macro, and the installation is finished before the app starts',
  { skip: !TEMPLATES && 'app-builder-lib is not installed (npm ci in desktop)' }, () => {
    const section = fs.readFileSync(path.join(TEMPLATES, 'installSection.nsh'), 'utf8')
    const order = ['!include installer.nsh', '!insertmacro CHECK_APP_RUNNING', '!insertmacro installApplicationFiles', '!insertmacro registryAddInstallInfo',
      '!insertmacro customInstall', '!insertmacro doStartApp'].map((line) => section.indexOf(line))
    assert.ok(order.every((at, index) => at >= 0 && (index === 0 || at > order[index - 1])), `installSection.nsh order changed: ${order}`)

    const theirs = (name) => fs.readFileSync(path.join(TEMPLATES, 'include', name), 'utf8')
    assert.equal(digest(macro(theirs('extractAppPackage.nsh'), 'extractUsing7za')), 'cea23c173e75297ae4cb4f02915eb779b981642748ffaa8425925cf440eb18a3',
      'electron-builder changed extractUsing7za, which assets/unpack.nsh replaces')
    const running = macro(theirs('allowOnlyOneInstallerInstance.nsh'), 'CHECK_APP_RUNNING')
    assert.equal(digest(running), '33ae6de9ca91447930802a9a40350f339119f7d602ba734edd1d5b232104fe76', 'electron-builder changed CHECK_APP_RUNNING, whose default branch installer.nsh restates')
    const usual = trimmed(running.slice(running.indexOf('!else'), running.indexOf('!endif'))).slice(1)
    assert.deepEqual(trimmed(macro(code, 'customCheckAppRunning')).slice(-usual.length), usual)
  })

// 다 구운 설치 파일을 다시 열어 보는 스크립트는 상류의 매크로를 싣지 않고 빈 것을 세워 둔다(unpack-check.nsi). 훅이 새로 바꾸거나 부르는 매크로가 거기 없으면 굽기가 다 된
// 설치 파일을 지우고 멈춘다 - 그 굽기는 출시 때만 돌므로 여기서 먼저 잰다
test('the script that reopens a built installer has every macro the running-app hook replaces or calls', () => {
  const script = fs.readFileSync(path.join(DESKTOP, 'scripts', 'unpack-check.nsi'), 'utf8').replace(/\r\n/g, '\n')
  const hookAt = script.indexOf('!insertmacro customCheckAppRunning')
  assert.ok(hookAt > 0, 'unpack-check.nsi calls the hook')
  const needed = [...new Set([...macro(code, 'customCheckAppRunning').matchAll(/^\s*!(?:macroundef|insertmacro) (\w+)/gm)].map((found) => found[1]))]
  assert.ok(needed.includes('FIND_PROCESS') && needed.includes('extractUsing7za') && needed.includes('_CHECK_APP_RUNNING'), `read the hook: ${needed}`)
  const defined = new Set([...script.slice(0, hookAt).matchAll(/^!macro (\w+)/gm)].map((found) => found[1]))
  assert.deepEqual(needed.filter((name) => !defined.has(name)), [], 'macros unpack-check.nsi does not define before it calls the hook')
})

test('an unpacked app counts as whole only with the file that is packed last', () => {
  const { ORDER } = require('../src/finish.js')
  const unpack = fs.readFileSync(path.join(DESKTOP, 'assets', 'unpack.nsh'), 'utf8')
  const extract = unpack.indexOf('Nsis7z::Extract')
  const whole = unpack.indexOf(`\${ifNot} \${FileExists} "$R0\\\${NABLA_UNPACKING}\\resources\\${ORDER}"`)
  const move = unpack.indexOf('Rename "$R0\\${NABLA_UNPACKING}\\$R2" "$R0\\$R2"')
  assert.ok(extract > 0 && whole > extract && move > whole, `unpack, then look for the order, then move: ${[extract, whole, move]}`)
  assert.match(macro(code, 'customInstall'), /nsExec::Exec \/TIMEOUT=\d+ `"\$INSTDIR\\resources\\python\\python\.exe" -X utf8 -B "\$INSTDIR\\resources\\app\\backend\\install_finish\.py" finish "\$INSTDIR\\resources"`/)
})

// 손으로 연 설치 프로그램도 0.7.12 이상인 떠 있는 앱을 곱게 닫는다(D903). 제거기에는 넣지 않고, 앱 안의 갱신(${isUpdated})과 0.7.12 앞의 판에서는 돌지 않으며,
// 코드 3(사람이 닫지 않기로 함)이면 설치를 멈추고, 그 밖에는 상류의 두 줄(IS_POWERSHELL_AVAILABLE · _CHECK_APP_RUNNING)로 이어 간다.
test('customCheckAppRunning asks an installed 0.7.12+ app to close before the upstream running-app check, and only in the installer', () => {
  const hook = trimmed(macro(code, 'customCheckAppRunning'))
  const callAt = hook.indexOf('!insertmacro closeAppForInstall')
  const psAt = hook.indexOf('!insertmacro IS_POWERSHELL_AVAILABLE')
  const upstreamAt = hook.indexOf('!insertmacro _CHECK_APP_RUNNING')
  assert.ok(callAt > 0 && psAt === callAt + 2 && upstreamAt === psAt + 1,
    `closeAppForInstall stands inside !ifndef BUILD_UNINSTALLER immediately before the two upstream lines: ${JSON.stringify(hook)}`)
  assert.equal(hook[callAt - 1], '!ifndef BUILD_UNINSTALLER')
  assert.equal(hook[callAt + 1], '!endif')

  const close = macro(code, 'closeAppForInstall')
  assert.ok(close, 'installer.nsh defines closeAppForInstall')
  assert.match(code, /!ifndef BUILD_UNINSTALLER\n!macro closeAppForInstall\b[\s\S]*?!macroend\n!endif/, 'closeAppForInstall is excluded from the uninstaller')
  const closeLines = trimmed(close)
  assert.ok(closeLines.includes('${ifNot} ${isUpdated}'), 'skips when the in-app updater launched the installer')
  assert.ok(closeLines.includes('GetDLLVersion "$INSTDIR\\${APP_EXECUTABLE_FILENAME}" $R1 $R2'), 'reads the installed executable version')
  // LogicLib 는 a or b and c 를 (a or b) and c 로 읽으므로 major · minor · patch 갈래를 나눈다
  assert.ok(!closeLines.some((line) => /^\$\{orIf\}/.test(line)), 'never mixes LogicLib orIf/andIf precedence in the version check')
  assert.ok(closeLines.includes('${if} $R3 > 0') && closeLines.includes('${elseif} $R4 > 7') && closeLines.includes('${elseif} $R4 = 7') && closeLines.includes('${if} $R5 >= 12'),
    'runs only for versions >= 0.7.12')
  assert.ok(closeLines.includes('SendMessage $0 ${WM_SETTEXT} 0 "STR:Waiting for ${PRODUCT_NAME} to finish..."'), 'updates the banner text while waiting')
  assert.ok(closeLines.includes('SendMessage $0 ${WM_SETTEXT} 0 "STR:$(installing)"'), 'restores the banner text afterwards')
  assert.ok(closeLines.includes('ExecWait \'"$INSTDIR\\${APP_EXECUTABLE_FILENAME}" --close-for-install\' $R0'), 'waits on --close-for-install')
  const quitIdx = closeLines.indexOf('${if} $R0 = 3')
  assert.ok(quitIdx > 0 && closeLines.slice(quitIdx, quitIdx + 12).includes('Quit'), 'exit code 3 stops the installer with Quit')
  assert.equal(closeLines.at(-1), 'ClearErrors', 'clears the error flag when handing on')
  const pushed = closeLines.filter((line) => line.startsWith('Push ')).map((line) => line.slice(5))
  const popped = closeLines.slice(-1 - pushed.length, -1)
  assert.ok(pushed.length >= 6, `saves its registers: ${pushed}`)
  assert.deepEqual(popped, pushed.map((reg) => `Pop ${reg}`).reverse(), 'restores every saved register in reverse order')
  for (const reg of new Set([...close.matchAll(/\$([0-9]|R[0-9])/g)].map((m) => `$${m[1]}`))) {
    assert.ok(pushed.includes(reg), `register ${reg} is written without being saved`)
  }
})

test('electron-builder still provides the banner lines, installing label and executable name that closeAppForInstall uses',
  { skip: !TEMPLATES && 'app-builder-lib is not installed (npm ci in desktop)' }, () => {
    const section = fs.readFileSync(path.join(TEMPLATES, 'installSection.nsh'), 'utf8')
    for (const line of [
      'FindWindow $0 "#32770" "" $hwndparent',
      'FindWindow $0 "#32770" "" $hwndparent $0',
      'GetDlgItem $0 $0 1000',
      'SendMessage $0 ${WM_SETTEXT} 0 "STR:$(installing)"',
    ]) {
      assert.ok(section.includes(line), `installSection.nsh changed: missing ${line}`)
    }
    const messages = fs.readFileSync(path.join(TEMPLATES, 'messages.yml'), 'utf8')
    assert.match(messages, /^installing:$/m)
    const common = fs.readFileSync(path.join(TEMPLATES, 'common.nsh'), 'utf8')
    assert.match(common, /^!define APP_EXECUTABLE_FILENAME /m)
  })
