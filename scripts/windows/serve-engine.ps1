# 채팅 엔진(D648)의 상주판 - 포크의 **빌드된** 서버(`apps\server\dist\bin.mjs serve`)를 127.0.0.1:43773 에 띄운다. 빌드된 서버는 자기 웹(SPA)을 같은 출처로
# 내므로 상주 Nabla 백엔드의 엔진 출처 둘(NABLA_ENGINE_SERVER_ORIGIN · NABLA_ENGINE_WEB_ORIGIN)은 둘 다 http://127.0.0.1:43773 이다(데이터 뿌리의 `.env` 에 둔다 -
# `scripts/windows/README.md`). 개발판(`serve-engine-dev.ps1`)과 달리 `vp run dev` 를 쓰지 않는다: 개발판은 포크의 작업 트리에서 다시 읽어 들이므로 그 트리를
# 고칠 수 있는 누구든(에이전트 포함) 엔진을 다른 코드로 다시 띄울 수 있다(M1 검증의 지적).
#   엔진 체크아웃(`-EngineRepo`)을 주지 않으면 이 모노레포의 `runtime\`(D685 M2.5)이고, 그 폴더가 엔진 체크아웃(`package.json` 과 `apps\server\package.json`
#   이 있는 폴더)이 아닐 때만 예전 자리(%USERPROFILE%\nabla-chat-engine)다.
#   커밋되지 않은 변경은 그 체크아웃 아래만 센다(모노레포의 다른 폴더를 고친 것은 엔진의 코드가 아니다). 두 엔진 출처 줄을 `.env` 에 두지 않은 백엔드는 이 스크립트 없이
#   스스로 내장 런타임을 띄운다(`backend/chat_engine_supervisor.py` 의 `builtin_config`) - 이 스크립트는 엔진을 따로 돌리는 판의 길이다.
#   기본은 찍기만 한다(아무것도 띄우지 않고 쓰지 않는다 - `-WhatIf` 도 같다). `-Start` 는 띄우고 엔진이 끝날 때까지 이 창에 머문다(작업 스케줄러가 '실행 중'으로
#   보게 - `register-tasks.ps1 -IncludeEngine`). `-Stop` 은 이 인자로 띄운 엔진만 끈다 - 그 포트의 LISTEN 주인의 실행 파일이 node.exe 이고 실행 파일 칸 뒤의 인자 전체가 이
#   스크립트가 지을 것(빌드 · 홈 · 포트)과 같을 때다. node 의 자리는 따지지 않는다(툴체인을 올린 뒤에도 돌던 엔진은 제 것이다). 같은 빌드를 다른 홈으로 돌리는 엔진은 남이다(`-Start` 도 그것을 '이미 돎'으로 보지 않고 거절한다). 끄기 직전에 그
#   프로세스를 열어 쥐고(쥔 동안 PID 가 다른 프로세스에 가지 않는다) 다시 읽어 같은 시각에 뜬 같은 명령줄일 때만 트리째 끈다.
# 거절(종료 코드 2): 포트가 3773 · 13773(라이브 T3 설치본) · 8000 · 5173(상주 Nabla)이거나, 어느 경로가 %USERPROFILE%\.t3 안이거나 그리로 가거나(경로의 어느 칸이든
#   junction · 심볼릭 링크 · subst · 짧은 이름 - 운영체제가 푼 최종 자리로 잰다, `engine-guard.ps1`), 경로나 그 최종 자리가 드라이브 경로가 아니거나(UNC 공유 ·
#   `net use` 드라이브 · 장치 경로), 있는 홈의 첫 두 칸에 링크(junction · 심볼릭 링크, 홈 밖에 다른 이름이 있는 하드 링크)가 있거나, 포크의 작업 트리에
#   커밋되지 않은 변경이 있거나(`-AllowDirty` 로만 넘긴다 - 에이전트가 고친 트리를 그대로 띄우지 않게), 빌드가 없거나, node 가 포크가 고정한 판(package.json
#   `engines.node`)이 아니거나, 그 포트를 남이 쥐고 있을 때. 이 스크립트가 이 인자로 띄울 엔진(같은 빌드 · 홈 · 포트)이 이미 돌고 있으면 `-Start` 는 아무것도 하지 않고 0 으로 끝난다(1분
#   keep-alive - 그 엔진의 node 가 고정된 판의 자리가 아니면 경고만 남긴다).
# 엔진의 환경 줄은 `nabla engine setup --no-repair --server <제어면>` 이 상주 데이터 뿌리에 대해 찍는 다섯(제어면 주소 · 연결 id · 열쇠 파일과 embed 비밀 파일의 경로 · 앱이 열리는 주소들)이다 -
#   경로만 읽고 열쇠 · 비밀의 값은 읽지도 찍지도 않는다. 이 setup 은 사람 없이 돈다(작업 스케줄러) - 그래서 `--no-repair` 다: 없는 연결과 그 첫 열쇠는 짓지만, 사람이
#   끈 연결(능력 `chat_engine`)을 다시 켜거나 거둔 열쇠를 새로 내지 않고 거절한다(setup 의 종료 코드 3). 이 스크립트는 그것을 거절(2)로 기록 파일에 남기고 엔진을
#   띄우지 않는다 - 다시 여는 것은 사람이 손으로 돌리는 `nabla engine setup` 이다. setup 이 바꾼 것(stderr 의 `✓` 줄)도 기록 파일에 남긴다.
#   setup 과 엔진은 키링 봉인(PYTHON_KEYRING_BACKEND=fail)으로 뜬다 - 엔진이 띄우는 Nabla venv 의 stdio 서버도
#   그 값을 물려받는다. 상주 백엔드 자신은 이 스크립트가 띄우지 않는다. setup · node 판 조회 · 엔진은 띄운 셸의 자격 · 세션 표지 없이 뜬다 - `engine-guard.ps1` 의 꼴로
#   걷는다(물려받은 NABLA_* · T3CODE_* · NABLAENGINE_* · CLAUDE_* · ANTHROPIC_* · ORCA_* · OP_SESSION_*, _KEY · _TOKEN · _SECRET · PASSWORD · _CREDENTIALS · _PWD · _PAT ·
#   _AUTHTOKEN · _AUTH · _DSN · _CONNECTION_STRING 로 끝나는 이름, 사용자 정보를 실은 _URL · _URI 값, CLAUDECODE · NODE_OPTIONS · SSH_AUTH_SOCK · GIT_CONFIG_PARAMETERS 같은 이름들 - 목록은 그 파일, 찍기가
#   그 문장을 보인다. 꼴에 걸려도 CLAUDE_CODE_GIT_BASH_PATH · CLAUDE_CONFIG_DIR 는 둔다 - 데스크톱 감독과 같은 규칙, D659 S6). NODE_OPTIONS 를 빼는 까닭:
#   사람이 다른 도구를 위해 둔 `--inspect` 가 엔진에 실리면 이 PC 의 어떤 프로세스든 그 디버거로 붙어 비용 문을 건너뛸 수 있다.
# `serve` 는 embed 비밀 파일(NABLA_EMBED_SECRET_FILE)을 받으면 시작 짝짓기 토큰을 만들지 않는다(포크 계약 6). 그 전의 빌드는 한 번 쓰는 관리자 짝짓기 토큰(5분)과
#   그 주소 · QR 을 찍으므로, 이 스크립트가 stdout · stderr 를 한 줄씩 받아 그것들을 가린 뒤에만 로그(<엔진 홈>\logs\engine.out.log · engine.err.log)에
#   쓴다(겹 막이 - 가리기는 `engine-guard.ps1` 의 Hide-Credential). 이 스크립트의 줄(serve-engine.log)도 같은 가리기를 거친다(직전 실행은 *.history.log 에 남는다).
# PowerShell 5.1 이다(`&&` · `??` 없음). 종료 코드 0 성공(찍기 · 이미 돎 · 껐음) · 1 setup 실패나 엔진의 비정상 종료 · 2 거절(사람이 끈 연결 · 거둔 열쇠 포함).
# `-WhatIf` 는 평범한 스위치다(CmdletBinding 의 것이 아니다 - 그것은 모듈을 읽을 때의 별칭 만들기까지 "What if" 로 찍는다).
param(
    [string]$EngineRepo = '',
    [string]$EngineHome = (Join-Path $env:USERPROFILE '.nabla-engine'),
    [string]$EngineNode = '',
    [string]$DataRoot = '',
    [string]$ControlPlane = 'http://127.0.0.1:8000',
    [int]$Port = 43773,
    [string]$FrameAncestors = 'http://127.0.0.1:5173 http://localhost:5173',
    [switch]$AllowDirty,
    [switch]$Start,
    [switch]$Stop,
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
# 엔진 체크아웃의 표지 - 뿌리와 서버의 package.json 둘. 공개판에도 실리는 파일이다(포크 계약 `docs/nabla/interface.md` 는 공개판에 없다 - oss_manifest)
function Test-EngineCheckout([string]$dir) {
    return (Test-Path -LiteralPath (Join-Path $dir 'package.json') -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $dir 'apps\server\package.json') -PathType Leaf)
}
if (-not $EngineRepo) {
    $monorepoRuntime = Join-Path $repo 'runtime'
    $EngineRepo = if (Test-EngineCheckout $monorepoRuntime) { $monorepoRuntime } else { Join-Path $env:USERPROFILE 'nabla-chat-engine' }
}
# 상주 포트 - 라이브 T3 설치본(3773 · 13773)과 상주 Nabla(8000 · 5173)의 것. 엔진은 어느 것도 쓰지 않는다
$resident = @(3773, 13773, 8000, 5173)
$engineNames = @('NABLA_CONTROL_PLANE_URL', 'NABLA_CONNECTION_ID', 'NABLA_CONNECTION_KEY_FILE', 'NABLA_EMBED_SECRET_FILE', 'NABLA_APP_ORIGINS')
# setup 과 엔진(과 엔진이 띄우는 Nabla venv 의 서버)은 주인의 OS 키링을 읽지 않는다 - preview.ps1 · serve-engine-dev.ps1 의 봉인과 같다
$sealedKeyring = 'keyring.backends.fail.Keyring'
$dry = (-not ($Start -or $Stop)) -or $WhatIf
if ($Start -and $Stop) { [Console]::Error.WriteLine('Refused: give -Start or -Stop, not both'); exit 2 }
$script:logFile = $null

# 이 함수는 던지지 않는다 - 기록 한 줄이 종료 코드를 바꾸면 안 된다. 같은 파일을 두 띄우개가 함께 쓴다: `-Stop` 이 엔진을 끈 바로 그때 돌던 `-Start` 도
# 엔진의 끝을 적는다. 예전에는 Get-Content -Tail 과 Add-Content 가 서로의 핸들에 막혀(공유 위반) trap 으로 가 엔진을 끈 `-Stop` 이 1 로 끝났다(감사 B/P3 -
# 시험이 -n 4 에서 일곱에 셋 실패). 이제 쓰는 쪽은 파일을 하나씩만 연다(FileShare.Read - 읽는 사람은 막지 않는다): 마지막 줄을 읽고 덧붙이기까지 한 핸들로 하고,
# 남이 쥐고 있으면 0.1초씩 10초까지 다시 연다. 그래도 못 쓰면 그 줄을 버린다
function Write-Log([string]$text) {
    if (-not $script:logFile) { return }
    try {
        # 이 파일에 쓰는 글도 가린다 - setup 의 stderr · 오류 문장이 실을 수 있는 짝짓기 자격(Hide-Credential - engine-guard.ps1)
        if (Get-Command Hide-Credential -ErrorAction SilentlyContinue) { $text = Hide-Credential $text; if ($null -eq $text) { return } }
        $entry = [Text.Encoding]::UTF8.GetBytes(('[{0:yyyy-MM-ddTHH:mm:ss}] {1}' -f (Get-Date), $text) + "`r`n")
        for ($attempt = 1; $true; $attempt++) {
            $fs = $null
            try {
                $fs = [IO.File]::Open($script:logFile, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::Read)
            } catch [IO.IOException] {
                # 공유 위반(32) · 잠금 위반(33)만 다시 연다 - 없는 폴더 같은 다른 실패는 기다려도 낫지 않는다
                if ((($_.Exception.HResult -band 0xFFFF) -notin @(32, 33)) -or $attempt -ge 100) { return }
                Start-Sleep -Milliseconds 100
                continue
            }
            try {
                # 같은 거절이 1분 keep-alive 마다 쌓이지 않게 - 마지막 줄과 글이 같으면 다시 쓰지 않는다(머리의 시각 '[...] ' 은 22자다)
                $take = [int][Math]::Min($fs.Length, 8192)
                if ($take -gt 0) {
                    $buffer = New-Object byte[] $take
                    $null = $fs.Seek(-$take, [IO.SeekOrigin]::End)
                    $read = 0
                    while ($read -lt $take) { $n = $fs.Read($buffer, $read, $take - $read); if ($n -le 0) { break }; $read += $n }
                    $last = @(([Text.Encoding]::UTF8.GetString($buffer, 0, $read) -split "`r?`n") | Where-Object { $_ }) | Select-Object -Last 1
                    if ($last -and $last.Length -gt 22 -and $last.Substring(22) -ceq $text) { return }
                }
                $null = $fs.Seek(0, [IO.SeekOrigin]::End)
                $fs.Write($entry, 0, $entry.Length)
            } finally { $fs.Dispose() }
            return
        }
    } catch {
        # 기록하지 못한 한 줄은 버린다 - 그 실패로 trap 에 가면 끈 엔진 · 띄운 엔진의 종료 코드가 거짓이 된다
    }
}
function Stop-Refused([string]$why) { [Console]::Error.WriteLine("Refused: $why"); Write-Log "refused: $why"; exit 2 }
# 예상하지 못한 실패도 기록 파일에 남긴다 - 작업 스케줄러에서 띄우면 그 파일 말고는 볼 자리가 없다
trap { [Console]::Error.WriteLine("Error: $_"); Write-Log "error: $_"; exit 1 }
# 자식 환경의 빼기 규칙(Test-Stripped · Remove-StrippedEnv), 기록의 가리기(Hide-Credential), 라이브 설치본 검사(Test-Inside · Get-LiveRefusal) - 개발판과 같은 한 벌이다
. "$PSScriptRoot\engine-guard.ps1"
# CreateProcess 의 인자 규칙으로 감싼다 - 따옴표는 경로에서 미리 거절하고, 닫는 따옴표 앞의 역슬래시는 두 배로 한다
function Format-Arg([string]$a) {
    if ($a -ne '' -and $a -notmatch '\s') { return $a }
    return '"' + ($a -replace '(\\+)$', '$1$1') + '"'
}
function New-StartInfo([string]$exe, [string[]]$argv, [string]$cwd) {
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = $exe; $psi.Arguments = (@($argv | ForEach-Object { Format-Arg $_ }) -join ' ')
    $psi.WorkingDirectory = $cwd; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.Encoding]::UTF8; $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
    return $psi
}
# .NET 이 그 시작 정보로 짓는 명령줄(실행 파일을 따옴표로 감싸고 인자를 잇는다) - 띄운 엔진의 Win32_Process.CommandLine 이 바로 이 글이다
function Get-EngineCommandLine([string]$exe, [string[]]$argv) {
    return '"' + $exe + '" ' + (@($argv | ForEach-Object { Format-Arg $_ }) -join ' ')
}
# 명령줄에서 실행 파일 칸을 뺀 인자들 - Win32_Process.CommandLine 은 '"<실행 파일>" <인자>' 꼴이다(남이 띄웠으면 따옴표 없이 '<실행 파일> <인자>')
function Get-CommandArgs([string]$line) {
    $m = [regex]::Match($line.Trim(), '^(?:"[^"]*"|\S+)\s*(.*)$')
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return ''
}
# 이 스크립트가 이 인자로 띄울 엔진인가 - 실행 파일이 node.exe 이고 그 뒤의 인자 전체(빌드 · 홈 · 포트가 다 든다)가 같아야 한다. 빌드 경로가 명령줄 어딘가에
# 있을 뿐인 프로세스, 같은 빌드를 다른 홈으로 돌리는 엔진은 남이다. node 의 **자리**는 따지지 않는다 - 툴체인을 올린 뒤(새 node 폴더)나 PATH shim 으로 뜬
# 제 엔진을 남으로 보면 keep-alive 의 -Start 가 1분마다 거절하고 -Stop 도 끄지 못했다(#663 재검토). 다른 홈의 엔진을 막는 것은 인자다
function Test-OwnEngine($proc, [string]$exe, [string]$line) {
    if (-not $proc) { return $false }
    if ([IO.Path]::GetFileName([string]$proc.ExecutablePath) -ine 'node.exe') { return $false }
    return (Get-CommandArgs ([string]$proc.CommandLine)) -ieq (Get-CommandArgs $line)
}
# 짧게 끝나는 명령(git · node --version · setup)을 돌려 두 출력을 받는다 - PowerShell 5.1 이 네이티브 stderr 를 오류로 바꾸지 않게 직접 띄운다
function Invoke-Captured($psi) {
    try {
        $proc = [Diagnostics.Process]::Start($psi)
    } catch {
        # 실행 파일을 못 찾으면(작업 스케줄러의 PATH 에 git 이 없을 때 등) 실패한 명령으로 돌려준다 - 부른 쪽이 거절 까닭을 적는다
        return [pscustomobject]@{ Code = -1; Out = ''; Err = $_.Exception.Message }
    }
    $err = $proc.StandardError.ReadToEndAsync()
    $out = $proc.StandardOutput.ReadToEnd()
    $proc.WaitForExit()
    return [pscustomobject]@{ Code = $proc.ExitCode; Out = $out; Err = $err.Result }
}
# 포트의 LISTEN 주인 PID - Get-NetTCPConnection 이 비면 netstat 으로 다시 찾는다(restart-services.ps1 과 같은 까닭)
function Get-ListenOwners([int]$port) {
    $ids = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
    if ($ids.Count -gt 0) { return $ids }
    $found = @()
    foreach ($line in @(netstat -ano -p TCP 2>$null) + @(netstat -ano -p TCPv6 2>$null)) {
        $m = [regex]::Match([string]$line, '^\s*TCP\s+\S*:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$')
        if ($m.Success -and [int]$m.Groups[1].Value -eq $port) { $found += [int]$m.Groups[2].Value }
    }
    return @($found | Select-Object -Unique)
}

# ── 1) 인자와 경로 ─────────────────────────────────────────────────────
# 상대 경로는 PowerShell 의 위치에서 푼다(.NET 의 현재 폴더는 Set-Location 을 따르지 않는다)
$resolve = { param($p) if ($p) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($p) } else { $p } }
$EngineRepo, $EngineHome, $EngineNode = @($EngineRepo, $EngineHome, $EngineNode | ForEach-Object { & $resolve $_ })
# 데이터 뿌리는 상주 백엔드와 같은 규칙이다(serve-backend.ps1): NABLA_ROOT, 없으면 이 체크아웃
if (-not $DataRoot) { $DataRoot = if ($env:NABLA_ROOT) { $env:NABLA_ROOT } else { $repo } }
$DataRoot = & $resolve $DataRoot
if ($Port -lt 1 -or $Port -gt 65535) { Stop-Refused "port $Port is not a TCP port" }
if ($resident -contains $Port) { Stop-Refused "port $Port belongs to the live T3 install or the resident Nabla" }
if ($ControlPlane -notmatch '^http://(127\.0\.0\.1|localhost|\[::1\]):\d{1,5}/?$') { Stop-Refused "-ControlPlane must be a loopback origin such as http://127.0.0.1:8000" }
if ($FrameAncestors -match '[";,]') { Stop-Refused '-FrameAncestors takes space-separated origins only' }
$live = Join-Path $env:USERPROFILE '.t3'
foreach ($path in @($EngineHome, $EngineRepo, $EngineNode, $DataRoot) | Where-Object { $_ }) {
    if ($path.Contains('"')) { Stop-Refused "$path holds a quote, which this script cannot pass safely" }
    # 글자로 먼저 잰다 - 라이브 설치본 안의 경로는 파일 시스템에 묻지도 않는다. 그다음 운영체제가 푼 최종 자리로 잰다(어느 칸의 링크든, 아직 없는 홈이어도)
    $why = Get-LiveRefusal $path $live
    if ($why) { Stop-Refused $why }
}
# 있는 홈 안의 링크(첫 두 칸의 junction · 심볼릭 링크, 홈 밖에 다른 이름이 있는 하드 링크)도 거절한다 - 엔진은 `<home>\userdata` 에 DB 를 쓴다(engine-guard.ps1)
$why = Get-HomeLinkRefusal $EngineHome $live
if ($why) { Stop-Refused $why }
$logs = Join-Path $EngineHome 'logs'
# 띄우는 실행만 기록 파일을 둔다(작업 스케줄러에서는 그것이 거절을 볼 유일한 자리다). 찍기 · -Stop 은 홈을 만들지 않는다
if ($Start -and -not $dry) {
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    $script:logFile = Join-Path $logs 'serve-engine.log'
}

# ── 2) 포크 체크아웃 · 빌드 · node ────────────────────────────────────
$bin = Join-Path $EngineRepo 'apps\server\dist\bin.mjs'
$client = Join-Path $EngineRepo 'apps\server\dist\client\index.html'
if (-not (Test-EngineCheckout $EngineRepo)) { Stop-Refused "$EngineRepo is not the chat engine fork checkout" }
$git = Invoke-Captured (New-StartInfo 'git' @('-C', $EngineRepo, 'status', '--porcelain', '--untracked-files=normal', '--', '.') $EngineRepo)
$dirty = @(($git.Out -split "`r?`n") | Where-Object { $_ })
$head = (Invoke-Captured (New-StartInfo 'git' @('-C', $EngineRepo, 'log', '-1', '--format=%h') $EngineRepo)).Out.Trim()
if (-not $AllowDirty) {
    if ($git.Code -ne 0) { Stop-Refused "cannot read the git status of $EngineRepo (pass -AllowDirty to skip the check)" }
    if ($dirty.Count -gt 0) { Stop-Refused "$EngineRepo has uncommitted changes ($(@($dirty | Select-Object -First 3) -join '; ')$(if ($dirty.Count -gt 3) { '; ...' })). Commit or discard them, or pass -AllowDirty" }
}
$serverPkg = '@nabla-engine/server'
$serverPkgPath = Join-Path $EngineRepo 'apps\server\package.json'
if (Test-Path -LiteralPath $serverPkgPath) {
    try {
        $pkgName = [string]((Get-Content -LiteralPath $serverPkgPath -Raw -Encoding UTF8 | ConvertFrom-Json).name)
        if ($pkgName) { $serverPkg = $pkgName }
    } catch { }
}
foreach ($need in @($bin, $client)) {
    if (-not (Test-Path -LiteralPath $need)) { Stop-Refused "missing $need - build first: pnpm exec vp run --filter $serverPkg build (docs\nabla\README.md in the fork)" }
}
$warnings = @()
$builtAt = (Get-Item -LiteralPath $bin).LastWriteTimeUtc
# 빌드 뒤에 엔진의 코드(apps · packages · scripts · 의존성)를 바꾼 커밋이 있으면 그 빌드는 지금 커밋이 아니다 - 거절하지 않고 알린다
$since = '--since=' + $builtAt.ToString('yyyy-MM-ddTHH:mm:ssZ')
$newer = (Invoke-Captured (New-StartInfo 'git' @('-C', $EngineRepo, 'log', '-1', '--format=%h', $since, '--', 'apps', 'packages', 'scripts', 'package.json', 'pnpm-lock.yaml') $EngineRepo)).Out.Trim()
if ($newer) { $warnings += "commit $newer changed the engine after this build ($($builtAt.ToLocalTime().ToString('s'))); rebuild, then restart the engine" }
$pinned = [string]((Get-Content -LiteralPath (Join-Path $EngineRepo 'package.json') -Raw -Encoding UTF8 | ConvertFrom-Json).engines.node)
if ($pinned -notmatch '^\d+\.\d+\.\d+$') { Stop-Refused "$EngineRepo\package.json does not pin one Node version (engines.node)" }
if (-not $EngineNode) {
    $toolchain = Join-Path $env:USERPROFILE ".nabla-toolchain\node-v$pinned-win-x64"
    $EngineNode = if (Test-Path -LiteralPath (Join-Path $toolchain 'node.exe')) { $toolchain } else { '' }
}
$node = if ($EngineNode) { Join-Path $EngineNode 'node.exe' } else { [string](Get-Command node.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
if (-not $node -or -not (Test-Path -LiteralPath $node)) { Stop-Refused "no node.exe (give -EngineNode <folder of Node $pinned>)" }
# 판 조회도 엔진과 같은 환경으로 한다 - 물려받은 NODE_OPTIONS(`--inspect` · `--require`)가 조회에서 돌거나 조회를 깨지 않게
$psi = New-StartInfo $node @('--version') $EngineRepo
Remove-StrippedEnv $psi
$nodeVersion = (Invoke-Captured $psi).Out.Trim()
if ($nodeVersion -ne "v$pinned") { Stop-Refused "the fork pins Node $pinned (package.json engines), but $node is $nodeVersion" }

# ── 3) Nabla 쪽 - setup 을 돌릴 venv 와 데이터 뿌리 ─────────────────────
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { Stop-Refused "missing $python (create the venv first)" }
if (-not (Test-Path -LiteralPath (Join-Path $DataRoot 'registry'))) { Stop-Refused "$DataRoot is not a Nabla data root (no registry folder)" }
$setupArgs = @('-X', 'utf8', '-B', '-m', 'backend.cli', 'engine', 'setup', '--no-repair', '--server', $ControlPlane.TrimEnd('/'))
# `nabla engine setup --no-repair` 의 거절 - 사람이 끈 연결 · 거둔 열쇠(`backend/chat_engine_cli.py` 의 EXIT_REFUSED)
$setupRefused = 3
$engineArgs = @($bin, 'serve', '--base-dir', $EngineHome, '--host', '127.0.0.1', '--port', "$Port")
$engineLine = Get-EngineCommandLine $node $engineArgs

# ── 4) 그 포트 ─────────────────────────────────────────────────────────
# 이 인자로 띄울 엔진이면(node.exe 가 이 인자 그대로 - 빌드 · 홈 · 포트) 그 프로세스, 남의 것이면 거절
$running = $null
foreach ($ownerId in @(Get-ListenOwners $Port)) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ownerId" -ErrorAction SilentlyContinue
    if (Test-OwnEngine $proc $node $engineLine) {
        $running = $proc
    } else {
        $who = if ($proc) { "$($proc.Name) (pid $ownerId)" } else { "pid $ownerId" }
        Stop-Refused "port $Port is held by $who, which is not the engine this script would start with these arguments (the same build, home and port)"
    }
}

if ($Stop) {
    if (-not $running) { 'No engine started with these arguments is listening on port {0}.' -f $Port; exit 0 }
    if ($dry) { 'Would stop the engine: pid {0} ({1})' -f $running.ProcessId, ([string]$running.CommandLine).Trim(); exit 0 }
    # 끄기 직전에 그 프로세스를 열어 쥔다 - 쥔 동안 이 PID 는 다른 프로세스에 가지 않는다. 그다음 다시 읽어 같은 시각에 뜬 같은 엔진일 때만 끈다
    # (위에서 잰 엔진이 그 사이 끝나고 PID 가 다른 프로세스에 갔으면 그것을 끄지 않는다)
    $held = $null
    try { $held = [Diagnostics.Process]::GetProcessById([int]$running.ProcessId); $null = $held.Handle } catch { Stop-Refused "the engine (pid $($running.ProcessId)) cannot be opened any more; nothing was stopped" }
    try {
        $again = Get-CimInstance Win32_Process -Filter "ProcessId = $($running.ProcessId)" -ErrorAction SilentlyContinue
        if (-not (Test-OwnEngine $again $node $engineLine) -or ($again.CreationDate -ne $running.CreationDate)) {
            Stop-Refused "pid $($running.ProcessId) is no longer the engine it was a moment ago; nothing was stopped"
        }
        & taskkill.exe /T /F /PID $running.ProcessId | Out-Null
    } finally { $held.Dispose() }
    if (Test-Path -LiteralPath $logs) { $script:logFile = Join-Path $logs 'serve-engine.log'; Write-Log "stopped the engine (pid $($running.ProcessId))" }
    'Stopped the engine (pid {0}).' -f $running.ProcessId
    exit 0
}

if ($dry) {
    'Chat engine (resident) - dry run, nothing started. Add -Start to start it.'
    "  fork:        $EngineRepo @ $(if ($head) { $head } else { '?' }) ($(if ($dirty.Count -gt 0) { "$($dirty.Count) uncommitted change(s), allowed by -AllowDirty" } else { 'clean' }))"
    "  build:       $bin (built $($builtAt.ToLocalTime().ToString('s')))"
    "  node:        $node ($nodeVersion)"
    "  engine home: $EngineHome"
    "  data root:   $DataRoot"
    "  logs:        $logs\engine.out.log, engine.err.log and serve-engine.log (a pairing token, if the build prints one, is masked in all three)"
    if ($running) { "  running:     pid $($running.ProcessId) already listens on port $Port - -Start would leave it as it is" }
    foreach ($w in $warnings) { "  warning:     $w" }
    ''
    "[setup] $python $($setupArgs -join ' ')"
    "        env: NABLA_ROOT=<data root>  PYTHON_KEYRING_BACKEND=$sealedKeyring. Writes the chat-engine connection, its key file and the embed secret if missing; the script reads only the printed engine lines (paths and the address)"
    "        never turns a switched-off chat-engine connection back on or issues a key after a revoke: it refuses, and the engine does not start until you run nabla engine setup yourself"
    ''
    "[engine] $node $((@($engineArgs | ForEach-Object { Format-Arg $_ })) -join ' ')"
    "        cwd: $EngineHome"
    "        env: $((@($engineNames | ForEach-Object { "$_=<from setup>" })) -join '  ')  NABLA_FRAME_ANCESTORS=$FrameAncestors  PYTHON_KEYRING_BACKEND=$sealedKeyring  PATH=$(Split-Path -Parent $node);<inherited PATH>"
    ''
    Format-StrippedRule 'The setup step, the node version check and the engine start'
    "The resident Nabla backend reaches it with NABLA_ENGINE_SERVER_ORIGIN=http://127.0.0.1:$Port and NABLA_ENGINE_WEB_ORIGIN=http://127.0.0.1:$Port in $DataRoot\.env, then restart-services.ps1 -Only backend."
    'Without those two lines the backend starts the built-in runtime by itself, and this script is not needed.'
    exit 0
}

if ($running) {
    'The engine this script would start with these arguments already listens on port {0} (pid {1}).' -f $Port, $running.ProcessId
    # 툴체인을 올린 뒤에도 돌던 엔진은 제 것이다 - 끄지 않고 알리기만 한다(-Stop 하면 keep-alive 가 고정된 node 로 다시 띄운다)
    if ([string]$running.ExecutablePath -ine $node) {
        $note = "the running engine (pid $($running.ProcessId)) uses $($running.ExecutablePath), not $node; run serve-engine.ps1 -Stop to restart it on the pinned Node"
        Write-Log "warning: $note"; [Console]::Error.WriteLine("Warning: $note")
    }
    exit 0
}
foreach ($w in $warnings) { Write-Log "warning: $w"; [Console]::Error.WriteLine("Warning: $w") }

# ── 5) setup - 상주 데이터 뿌리에 연결 · 열쇠 파일 · embed 비밀이 있게 하고 엔진의 환경 줄 다섯을 받는다 ──
$psi = New-StartInfo $python $setupArgs $repo
# setup 도 엔진과 같은 빼기 규칙으로 뜬다 - 물려받은 NABLA_EMBED_SECRET_FILE · NABLA_CONNECTION_KEY_FILE · NABLA_DATABASE_URL 이 있으면 setup 이 그 셸의 자리에
# 열쇠 · 비밀을 읽고 쓰고 그 경로를 엔진의 환경 줄로 찍는다(#663 R1). 데이터 뿌리와 키링 봉인만 그 뒤에 얹는다
Remove-StrippedEnv $psi
$psi.EnvironmentVariables['NABLA_ROOT'] = $DataRoot
$psi.EnvironmentVariables['PYTHON_KEYRING_BACKEND'] = $sealedKeyring
$setup = Invoke-Captured $psi
# setup 의 줄은 이 스크립트가 맥락(`nabla engine setup failed: ` 등)을 붙이기 **전에** 가린다(#663 재검토 R6-A A4) - 붙인 뒤에는 이름표가 줄 머리에 있지 않다
$setupNotes = @(($setup.Err -split "`r?`n") | Where-Object { $_.Trim() } | ForEach-Object { Hide-Credential $_ } | Where-Object { $null -ne $_ })
$why = $setupNotes | Select-Object -Last 1
# 사람이 끈 연결 · 거둔 열쇠는 실패가 아니라 거절이다 - keep-alive 가 1분마다 다시 와도 기록은 한 줄이고(Write-Log), 사람이 setup 을 손으로 돌릴 때까지 띄우지 않는다
if ($setup.Code -eq $setupRefused) { Stop-Refused "nabla engine setup did not reopen the chat engine connection: $why" }
if ($setup.Code -ne 0) {
    Write-Log "nabla engine setup failed: $why"
    [Console]::Error.WriteLine("nabla engine setup failed: $why"); exit 1
}
# setup 이 사람 없이 바꾼 것(처음 만든 연결 · 되살린 열쇠 파일 · embed 비밀)은 기록 파일에 남긴다 - 아무것도 바꾸지 않은 setup 은 stderr 가 비어 기록이 없다
foreach ($note in $setupNotes) { if ($note.TrimStart().StartsWith([string][char]0x2713)) { Write-Log "nabla engine setup: $($note.Trim())" } }
$envLines = @{}
foreach ($row in ($setup.Out -split "`r?`n")) { if ($row -match '^(NABLA_[A-Z_]+)=(.+)$' -and $engineNames -contains $Matches[1]) { $envLines[$Matches[1]] = $Matches[2].Trim() } }
foreach ($name in $engineNames) { if (-not $envLines.ContainsKey($name)) { Write-Log "nabla engine setup did not print $name"; [Console]::Error.WriteLine("nabla engine setup did not print $name"); exit 1 } }
if ($envLines['NABLA_CONTROL_PLANE_URL'].TrimEnd('/') -ne $ControlPlane.TrimEnd('/')) { Stop-Refused "the engine would call $($envLines['NABLA_CONTROL_PLANE_URL']) instead of $ControlPlane" }

# ── 6) 엔진 ─────────────────────────────────────────────────────────────
$psi = New-StartInfo $node $engineArgs $EngineHome
Remove-StrippedEnv $psi
foreach ($name in $engineNames) { $psi.EnvironmentVariables[$name] = $envLines[$name] }
$psi.EnvironmentVariables['NABLA_FRAME_ANCESTORS'] = $FrameAncestors
$psi.EnvironmentVariables['PYTHON_KEYRING_BACKEND'] = $sealedKeyring
$psi.EnvironmentVariables['PATH'] = (Split-Path -Parent $node) + ';' + $psi.EnvironmentVariables['PATH']

. "$PSScriptRoot\log-append.ps1"
$outLog = Join-Path $logs 'engine.out.log'; $errLog = Join-Path $logs 'engine.err.log'
Save-PreviousRunLog $outLog
Save-PreviousRunLog $errLog
$engine = [Diagnostics.Process]::Start($psi)
$started = "started the engine: pid $($engine.Id), port $Port, fork $EngineRepo @ $(if ($head) { $head } else { '?' }), node $nodeVersion, home $EngineHome"
Write-Log $started
$started
"Stop it with: scripts\windows\serve-engine.ps1 -Stop (or taskkill /T /F /PID $($engine.Id))"
# 두 출력 모두 한 줄씩 받아 가린 뒤에만 쓴다(#663 R1 - 예전에는 stderr 를 그대로 engine.err.log 에 베꼈다). 한 스레드에서 두 줄 읽기를 함께 걸어 두고
# 먼저 온 것부터 쓴다 - 한쪽을 기다리는 동안 다른 쪽의 파이프가 차서 엔진이 멈추지 않고, 가리기(Hide-Credential)가 본 토큰을 두 출력이 함께 쓴다
$utf8 = New-Object Text.UTF8Encoding($false)
$sinks = @(
    @{ reader = $engine.StandardOutput; file = (New-Object IO.StreamWriter((New-Object IO.FileStream($outLog, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)), $utf8)) },
    @{ reader = $engine.StandardError; file = (New-Object IO.StreamWriter((New-Object IO.FileStream($errLog, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)), $utf8)) }
)
foreach ($sink in $sinks) { $sink.file.AutoFlush = $true; $sink.task = $sink.reader.ReadLineAsync() }
$readFailed = $null
# 시작 묶음(`engine-guard.ps1` 의 $StartupBlockLines · $StartupBlockSeconds) - 두 출력의 첫 줄들을 쥐었다가 묶음 전체에서 토큰을 먼저 알아본 뒤 쓴다(#663 재검토 R6-A A4).
# 한 출력이 이름표 줄보다 먼저 같은 값을 찍어도 가린다. 묶음이 차거나 시간이 지나거나 두 출력이 끝나면(또는 이 스크립트가 멈추면) 쓴다
$held = New-Object 'System.Collections.Generic.List[object]'
$holdUntil = [DateTime]::UtcNow.AddSeconds($StartupBlockSeconds)
$holding = $true
function Write-Held {
    if (-not $script:holding) { return }
    $script:holding = $false
    Find-Credential @($held | ForEach-Object { $_.line })
    foreach ($item in $held) { $shown = Hide-Credential $item.line; if ($null -ne $shown) { $item.sink.file.WriteLine($shown) } }
    $held.Clear()
}
try {
    while ($true) {
        if ($holding -and ($held.Count -ge $StartupBlockLines -or [DateTime]::UtcNow -ge $holdUntil)) { Write-Held }
        $open = @($sinks | Where-Object { $_.task })
        if ($open.Count -eq 0) { break }
        # 1초마다 돌아온다 - Ctrl+C 가 그 사이에 이 스크립트를 멈출 수 있게
        if ([Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]@($open | ForEach-Object { $_.task }), 1000) -lt 0) { continue }
        foreach ($sink in $open) {
            if (-not $sink.task.IsCompleted) { continue }
            # null 만 그 출력의 끝이다. 읽기가 실패하면(파이프 오류) 그 출력을 더 읽지 않는 채로 엔진을 두지 않는다 - 차오른 파이프에 엔진이 멈춘 채 이 창이
            # 다른 출력만 기다린다. 까닭을 적고 고리를 떠나면 아래 finally 가 엔진을 끝낸다(예전 CopyToAsync 의 실패도 엔진을 끝냈다)
            if ($sink.task.IsFaulted -or $sink.task.IsCanceled) {
                $readFailed = if ($sink.task.Exception) { $sink.task.Exception.GetBaseException().Message } else { 'the read was cancelled' }
                break
            }
            $line = $sink.task.Result
            if ($null -eq $line) { $sink.task = $null; continue }
            if ($holding) { $held.Add(@{ sink = $sink; line = $line }) }
            else { $shown = Hide-Credential $line; if ($null -ne $shown) { $sink.file.WriteLine($shown) } }
            $sink.task = $sink.reader.ReadLineAsync()
        }
        if ($readFailed) { break }
    }
    if ($readFailed) {
        Write-Log "error: reading the engine's output failed ($readFailed); stopping the engine"
        [Console]::Error.WriteLine("Error: reading the engine's output failed ($readFailed); stopping the engine")
    } else {
        # 두 출력이 끝났어도 엔진은 살아 있을 수 있다 - 쥔 시작 묶음을 엔진이 끝나기 전에 쓴다(R7-A F6 - 전에는 엔진이 끝날 때까지 기록이 비었다)
        Write-Held
        $engine.WaitForExit()
    }
} finally {
    # Ctrl+C 로 이 스크립트를 멈추면 엔진도 같이 끈다(작업 스케줄러가 이 사슬을 죽이면 여기를 지나지 않는다 - 그때는 -Stop)
    if (-not $engine.HasExited) { & taskkill.exe /T /F /PID $engine.Id | Out-Null }
    try { Write-Held } catch { }                                 # 쥔 줄을 쓰지 못해도 파일은 닫는다
    foreach ($sink in $sinks) { $sink.file.Dispose() }
}
if ($readFailed) { exit 1 }
Write-Log "the engine exited with code $($engine.ExitCode)"
exit $(if ($engine.ExitCode -eq 0) { 0 } else { 1 })
