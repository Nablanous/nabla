# 채팅 엔진(D648)의 개발판 네 프로세스 - 포크 계약 `docs/nabla/interface.md` 2절의 토폴로지를 찍거나(기본 - 아무것도 띄우지 않는다) 띄운다(-Start).
#   Nabla 백엔드 127.0.0.1:8100  이 체크아웃의 `backend.serve`, 데이터 뿌리는 -DataRoot(시험용 뿌리 - 체크아웃 · 이 체크아웃 안은 거절, 새 뿌리는 registry · structures 를 복사한다)
#   Nabla 웹    127.0.0.1:5273  이 체크아웃의 Vite, `/api` 를 8100 으로 넘긴다
#   엔진 서버 127.0.0.1:43773 · 엔진 웹 127.0.0.1:43733  포크의 `vp run dev --home-dir <엔진 홈> --host 127.0.0.1 --port 43773 --no-auto-bootstrap-project-from-cwd`
#   하나가 둘을 띄운다. 마지막 인자는 dev runner 가 자기가 뜬 폴더(포크의 소스)를 프로젝트로 만들지 않게 한다 - 그 프로젝트의 스레드에서 에이전트가 엔진의 코드를
#   고치고 다시 읽혀 비용 문을 빼고 돌 수 있었다(M1 검증). 개발판은 여전히 작업 트리에서 다시 읽는다 - 상주는 빌드된 서버(`serve-engine.ps1`)로 띄운다
# 엔진의 환경 줄은 `nabla engine setup --server http://127.0.0.1:8100` 이 찍는 다섯(제어면 주소 · 연결 id · 열쇠 파일과 embed 비밀 파일의 경로 · 앱이 열리는 주소들)이다 - 열쇠 ·
# 비밀의 값은 읽지도 찍지도 않는다. 모든 프로세스는 띄운 셸의 자격 · 세션 표지 없이 뜬다 - `engine-guard.ps1` 의 꼴로 걷는다
# (물려받은 NABLA_*(NABLA_VAULT · NABLA_DATABASE_URL 포함) · T3CODE_* · NABLAENGINE_* · CLAUDE_* · ANTHROPIC_* · ORCA_* · OP_SESSION_*, _KEY · _TOKEN · _SECRET · PASSWORD ·
# _CREDENTIALS · _PWD · _PAT · _AUTHTOKEN · _AUTH · _DSN · _CONNECTION_STRING 로 끝나는 이름, 사용자 정보를 실은 _URL · _URI 값, CLAUDECODE · NODE_OPTIONS · SSH_AUTH_SOCK · GIT_CONFIG_PARAMETERS 같은 이름들 -
# 목록은 그 파일, 찍기가 그 문장을 보인다. 꼴에 걸려도 CLAUDE_CODE_GIT_BASH_PATH · CLAUDE_CONFIG_DIR 는 둔다 - 상주판 · 데스크톱 감독과 같은 규칙). 백엔드 · setup 은
# 키링 봉인(PYTHON_KEYRING_BACKEND=fail)으로 뜬다 - 주인의 OS 키링을 읽지 않는다. 엔진은 T3CODE_PORT_OFFSET=0 · NABLAENGINE_PORT_OFFSET=0 을
# 받는다(포크가 worktree 면 dev runner 가 그 경로로 포트를 밀어 엔진 웹이 43733 을 떠난다).
# 상주 포트(3773 · 13773 · 8000 · 5173)를 쓰게 되거나 어느 경로가 %USERPROFILE%\.t3(라이브 설치본) 안이거나 그리로 가면(경로의 어느 칸이든 junction ·
# 심볼릭 링크 · subst · 짧은 이름 - 운영체제가 푼 최종 자리로 잰다), 경로나 그 최종 자리가 드라이브 경로가 아니거나(UNC 공유 · `net use` 드라이브 ·
# 장치 경로), 있는 홈의 첫 두 칸에 링크(junction · 심볼릭 링크, 홈 밖에 다른 이름이 있는 하드 링크)가 있으면 시작하지 않는다.
# 띄운 프로세스는 찍힌 PID 로 끈다(taskkill /T /F /PID <pid> - 이름으로 죽이지 않는다). 출력은 <DataRoot>\logs\engine-dev-*.log 다 - 단계마다
# 두 출력을 기록 거르개(`engine-log-filter.ps1`)가 받아 짝짓기 토큰 · 그 주소 · QR 을 가린 뒤에만 쓴다(상주판과 같은 Hide-Credential).
# PowerShell 5.1 이다(`&&` · `??` 없음). 종료 코드 0 성공 · 1 setup 실패 · 2 거절.
param(
    [string]$DataRoot = '',
    [string]$EngineRepo = '',
    [string]$EngineHome = (Join-Path $env:USERPROFILE '.nabla-engine-dev'),
    [string]$EngineNode = '',
    [switch]$Start
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
# 포트는 이 표 한 곳에서 온다(명령줄 · 출처 · 상주 포트 검사). 엔진 웹의 포트는 포크의 dev runner 가 정한다(T3CODE_PORT_OFFSET=0 · NABLAENGINE_PORT_OFFSET=0 이면 43733) - 여기서는 비었는지만 잰다
$ports = [ordered]@{ 'Nabla backend' = 8100; 'Nabla web' = 5273; 'Engine server' = 43773; 'Engine web' = 43733 }
$resident = @(3773, 13773, 8000, 5173)
$backendPort, $webPort, $enginePort = $ports['Nabla backend'], $ports['Nabla web'], $ports['Engine server']
$control = "http://127.0.0.1:$backendPort"
$engineNames = @('NABLA_CONTROL_PLANE_URL', 'NABLA_CONNECTION_ID', 'NABLA_CONNECTION_KEY_FILE', 'NABLA_EMBED_SECRET_FILE', 'NABLA_APP_ORIGINS')
# 시험용 백엔드 · setup 은 주인의 OS 키링(앱 비밀 · provider 열쇠)을 읽지 않는다 - 허용 목록 밖의 백엔드라 app_secrets 가 거절한다(preview.ps1 의 기본 · 시험 봉인과 같다)
$sealedKeyring = 'keyring.backends.fail.Keyring'

function Stop-Refused([string]$why) { [Console]::Error.WriteLine("Refused: $why"); exit 2 }
# 자식 환경의 빼기 규칙(Test-Stripped · Remove-StrippedEnv)과 라이브 설치본 검사(Test-Inside · Get-LiveRefusal) - 상주판과 같은 한 벌이다
. "$PSScriptRoot\engine-guard.ps1"
function Format-Arg([string]$a) { if ($a -match '[\s&|<>^()]' -or $a -eq '') { return '"' + $a + '"' } return $a }

if (-not $DataRoot) { Stop-Refused 'give -DataRoot <a scratch data root outside every checkout>' }
if (-not $EngineRepo) { Stop-Refused 'give -EngineRepo <the chat engine fork checkout>' }
# 상대 경로는 PowerShell 의 위치에서 푼다(.NET 의 현재 폴더는 Set-Location 을 따르지 않는다)
$resolve = { param($p) if ($p) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($p) } else { $p } }
$DataRoot, $EngineRepo, $EngineHome, $EngineNode = @($DataRoot, $EngineRepo, $EngineHome, $EngineNode | ForEach-Object { & $resolve $_ })
foreach ($name in $ports.Keys) { if ($resident -contains $ports[$name]) { Stop-Refused "$name would use port $($ports[$name]), which belongs to the resident Nabla or the live T3 install" } }
$live = Join-Path $env:USERPROFILE '.t3'
foreach ($path in @($DataRoot, $EngineHome, $EngineRepo, $EngineNode) | Where-Object { $_ }) {
    if ($path -match '["%!]') { Stop-Refused "$path holds a character this script cannot pass safely" }
    # 글자로 먼저 잰다 - 라이브 설치본 안의 경로는 파일 시스템에 묻지도 않는다. 그다음 운영체제가 푼 최종 자리로 잰다(어느 칸의 링크든, 아직 없는 경로여도)
    $why = Get-LiveRefusal $path $live
    if ($why) { Stop-Refused $why }
}
# 있는 홈 안의 링크(첫 두 칸의 junction · 심볼릭 링크, 홈 밖에 다른 이름이 있는 하드 링크)도 거절한다 - 엔진은 `<home>\userdata` 에 DB 를 쓴다(engine-guard.ps1)
$why = Get-HomeLinkRefusal $EngineHome $live
if ($why) { Stop-Refused $why }
if ((Test-Inside $DataRoot $repo) -or (Test-Path -LiteralPath (Join-Path $DataRoot '.git'))) { Stop-Refused '-DataRoot must be a scratch folder, not a checkout or a folder inside this one' }
$python = Join-Path $repo '.venv\Scripts\python.exe'
$vite = Join-Path $repo 'frontend\node_modules\vite\dist\vite\bin\vite.js'
$vp = Join-Path $EngineRepo 'node_modules\.bin\vp.cmd'
$logFilter = Join-Path $PSScriptRoot 'engine-log-filter.ps1'
# 기록 거르개를 돌리는 Windows PowerShell 5.1 - $PSHOME 이 아니다(이 스크립트를 pwsh 7 로 띄우면 $PSHOME 에는 pwsh.exe 뿐이라 단계마다 파이프 끝이 없어 기록이 사라졌다)
function Get-FilterShell { return (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') }
foreach ($need in @($python, $vite, $vp, $logFilter, (Get-FilterShell))) { if (-not (Test-Path -LiteralPath $need)) { Stop-Refused "missing $need" } }
if ($EngineNode -and -not (Test-Path -LiteralPath (Join-Path $EngineNode 'node.exe'))) { Stop-Refused "no node.exe in -EngineNode $EngineNode" }

$logs = Join-Path $DataRoot 'logs'
$steps = @(
    @{ name = 'Nabla backend'; exe = $python; cwd = $repo; log = 'backend'
       argv = @('-X', 'utf8', '-B', '-m', 'backend.serve', '--port', "$backendPort", '--nabla-names', 'NABLA_ROOT,NABLA_ALLOWED_ORIGINS,NABLA_USAGE_POLL')
       env = @{ NABLA_ROOT = $DataRoot; NABLA_ALLOWED_ORIGINS = "http://127.0.0.1:$webPort,http://localhost:$webPort"; NABLA_USAGE_POLL = '0'
                PYTHON_KEYRING_BACKEND = $sealedKeyring } },
    @{ name = 'Nabla web'; exe = 'node'; cwd = (Join-Path $repo 'frontend'); log = 'web'
       argv = @($vite, '--host', '127.0.0.1', '--port', "$webPort", '--strictPort'); env = @{ NABLA_API_PROXY = $control } },
    # 포크의 dev runner 는 NABLAENGINE_PORT_OFFSET · NABLAENGINE_DEV_INSTANCE(옛 포크는 T3CODE_PORT_OFFSET · T3CODE_DEV_INSTANCE)가 없으면 git worktree 의 경로를 해시해 포트를 민다 - 물려받은 T3CODE_* · NABLAENGINE_* 는 벗기므로 둘 다 0 으로 박는다.
    # 아니면 -EngineRepo 가 worktree 일 때 엔진 웹이 43733(Nabla 의 embed 출처 `chat_engine.DEFAULT_WEB_ORIGIN`)이 아닌 곳에 떠 Chat 탭이 빈 출처를 연다
    @{ name = 'Engine server + web'; exe = $vp; cwd = $EngineRepo; log = 'engine'
       argv = @('run', 'dev', '--home-dir', $EngineHome, '--host', '127.0.0.1', '--port', "$enginePort", '--no-auto-bootstrap-project-from-cwd')
       env = @{ T3CODE_PORT_OFFSET = '0'; NABLAENGINE_PORT_OFFSET = '0' } }
)
if ($EngineNode) { $steps[2].env['PATH'] = $EngineNode + ';' + $env:PATH }
$setupArgs = @('-X', 'utf8', '-B', '-m', 'backend.cli', 'engine', 'setup', '--server', $control)

# 물려받은 이름을 벗긴 환경으로 띄운다. 로그를 파일로 받으려고 cmd 를 거치고, 그 PID 를 돌려준다(taskkill /T 가 그 아래를 함께 거둔다)
function Start-Step($step, [switch]$Capture) {
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true; $psi.WorkingDirectory = $step.cwd
    $line = (@($step.exe) + $step.argv | ForEach-Object { Format-Arg $_ }) -join ' '
    if ($Capture) {
        $psi.FileName = $step.exe; $psi.Arguments = (@($step.argv | ForEach-Object { Format-Arg $_ }) -join ' ')
        $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [Text.Encoding]::UTF8; $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
    } else {
        # 두 출력을 기록 거르개(engine-log-filter.ps1)로 넘긴다 - 그것이 짝짓기 자격을 가린 뒤에만 로그 파일에 쓴다(#663 R1 - 예전에는 그대로 파일로 보냈다)
        $filter = '"' + (Get-FilterShell) + '" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $logFilter + '" -Path "' +
                  (Join-Path $logs "engine-dev-$($step.log).log") + '"'
        $psi.FileName = $env:ComSpec; $psi.Arguments = '/d /s /c "' + $line + ' 2>&1 | ' + $filter + '"'
        # 오래 사는 cmd 가 이 스크립트의 출력 핸들을 물려받지 않게 한다 - 물려받으면 이 스크립트를 파이프로 받는 쪽(Tee-Object)이 끝나지 않는다. 출력은 위의 로그 파일로 간다
        $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    }
    Remove-StrippedEnv $psi
    foreach ($key in $step.env.Keys) { $psi.EnvironmentVariables[$key] = [string]$step.env[$key] }
    return [Diagnostics.Process]::Start($psi)
}

if (-not $Start) {
    'Chat engine dev topology - dry run, nothing started. Add -Start to start it.'
    "  data root:   $DataRoot$(if (-not (Test-Path -LiteralPath $DataRoot)) { ' (new - seeded with this checkout''s registry and structures)' })"
    "  engine home: $EngineHome"
    ''
    "[setup] $python $($setupArgs -join ' ')"
    "        env: NABLA_ROOT=<data root>  PYTHON_KEYRING_BACKEND=$sealedKeyring. Writes the chat-engine connection, its key file and the embed secret; prints the engine env lines below"
    foreach ($step in $steps) {
        ''
        "[$($step.name)] $((@($step.exe) + $step.argv | ForEach-Object { Format-Arg $_ }) -join ' ')"
        $set = @($step.env.Keys | Where-Object { $_ -ne 'PATH' } | Sort-Object | ForEach-Object { "$_=$($step.env[$_])" })
        if ($step -eq $steps[2]) { $set = @($engineNames | ForEach-Object { "$_=<from setup>" }) + @('T3CODE_PORT_OFFSET=0', 'NABLAENGINE_PORT_OFFSET=0') }
        if ($step.env.ContainsKey('PATH')) { $set += "PATH=$EngineNode;<inherited PATH>" }
        "        env: $($set -join '  ')"
    }
    ''
    Format-StrippedRule 'Every process starts'
    exit 0
}

foreach ($name in $ports.Keys) {
    if (Get-NetTCPConnection -State Listen -LocalPort $ports[$name] -ErrorAction SilentlyContinue) { Stop-Refused "port $($ports[$name]) ($name) is already in use" }
}
if (-not (Test-Path -LiteralPath $DataRoot)) {
    New-Item -ItemType Directory -Path $DataRoot | Out-Null
    foreach ($seed in @('registry', 'structures')) { Copy-Item -LiteralPath (Join-Path $repo $seed) -Destination $DataRoot -Recurse }
}
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$setup = Start-Step @{ exe = $python; cwd = $repo; argv = $setupArgs; env = @{ NABLA_ROOT = $DataRoot; PYTHON_KEYRING_BACKEND = $sealedKeyring } } -Capture
$out = $setup.StandardOutput.ReadToEnd(); $err = $setup.StandardError.ReadToEnd(); $setup.WaitForExit()
# setup 의 줄은 맥락을 붙이기 전에 가린다(#663 재검토 R6-A A4) - 이 창의 출력을 파일로 받는 사람도 있다
$err = (@(($err -split "`r?`n") | ForEach-Object { Hide-Credential $_ } | Where-Object { $null -ne $_ }) -join "`n")
if ($setup.ExitCode -ne 0) { [Console]::Error.WriteLine("nabla engine setup failed: $($err.Trim())"); exit 1 }
foreach ($row in ($out -split "`r?`n")) { if ($row -match '^(NABLA_[A-Z_]+)=(.+)$' -and $engineNames -contains $Matches[1]) { $steps[2].env[$Matches[1]] = $Matches[2] } }
foreach ($name in $engineNames) { if (-not $steps[2].env.ContainsKey($name)) { [Console]::Error.WriteLine("nabla engine setup did not print $name"); exit 1 } }
if ($steps[2].env['NABLA_CONTROL_PLANE_URL'] -ne $control) { Stop-Refused "the engine would call $($steps[2].env['NABLA_CONTROL_PLANE_URL']) instead of $control" }
foreach ($name in $engineNames) { "$name=$($steps[2].env[$name])" }
foreach ($step in $steps) {
    $proc = Start-Step $step
    '{0,-20} PID {1,-7} log {2}' -f $step.name, $proc.Id, (Join-Path $logs "engine-dev-$($step.log).log")
}
"Open http://127.0.0.1:$webPort. Stop each process with: taskkill /T /F /PID <pid>"
