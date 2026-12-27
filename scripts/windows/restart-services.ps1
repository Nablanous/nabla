# 상주 서버(:8000 uvicorn · :5173 vite)를 새 코드로 다시 띄운다 — 커밋·병합 뒤 한 번 돌린다(감사 T-2).
#
# 왜 `Stop-ScheduledTask; Start-ScheduledTask` 로는 안 되는가(2026-09-04 실측):
#   작업을 멈추면 wscript → powershell 사슬만 죽고, serve-*.ps1 이 Start-Process 로 띄운 uvicorn·vite 는 살아남는다.
#   그 상태로 Start-ScheduledTask 를 부르면 새 uvicorn 은 포트가 잡혀 있어 WinError 10048 로 바로 끝나고,
#   **옛 코드가 계속 /health 200 으로 답한다** — 재시작했다고 믿은 채 옛 서버를 검증하게 된다.
#   그래서 이 스크립트는 포트 주인을 직접 고른다.
#
# ## 도는 일을 먼저 본다(2차 감사 V2-S-3)
#   백엔드를 죽이는 것은 TerminateProcess 다 — 도는 run 은 run.json 을 못 쓰고, 터미널은 Job Object 때문에 같이 죽는다.
#   그래서 죽이기 전에 `/api/runs/active` 와 `/api/terminals` 와 `/api/engine/threads?active=1` 을 읽는다.
#   - 서버가 띄운 run 이나 열린 터미널, 감독하는 엔진의 Chat 차례가 있으면 **목록을 보여 주고 멈춘다**(종료 코드 2).
#   - `-Force` 면 run 마다 stop 을 보내 `stopped` 로 끝나기를 기다리고(최대 -StopWaitSeconds), 터미널을 닫은 뒤 진행한다.
#     그래도 남은 run 은 다음 기동이 `stopped` 로 닫아 재개할 수 있게 한다(backend/run_recovery.py).
#   - `nabla` CLI 가 띄운 run(`source=cli`)은 별개 프로세스라 서버 재시작과 무관하다 — 알리기만 한다.
#   - API 가 답하지 않으면 무엇이 도는지 모른다 — `-Force` 없이는 멈춘다.
#
# ## 무엇을 죽이나 — LISTEN 소유자 중 **이 레포의 것으로 확인되는 것만**
#   레포는 작업 스케줄러에 등록된 serve 스크립트의 위치에서 읽는다(없으면 이 스크립트의 레포). 워크트리에서 이 스크립트를
#   돌려도 상주 인스턴스(본 트리)를 고른다.
#   :8000  python(w).exe 이고 명령줄에 `uvicorn`·`backend.main:app` 이 있으며, 자기나 부모(venv 스텁)의 실행 파일·명령줄이
#          이 레포 안인 것. venv 의 python.exe 는 스텁이라 실제 인터프리터를 자식으로 띄운다 — 포트는 자식이 잡고 자식의
#          명령줄에는 레포 경로가 없다. 둘 다 거둔다(자식부터). 다른 프로젝트의 `backend.main:app` 은 건드리지 않는다.
#   :5173  node.exe 이고 명령줄에 `vite` 와 이 레포 경로가 있거나, 이 레포의 serve-frontend.ps1 아래에서 뜬 것(D758 앞의 런처는
#          `npm run dev` 를 거쳐 명령줄에 상대 경로만 남았다). `tailscale serve` 가 tailnet 주소의 5173 을 같이 잡고
#          있어서 포트만 보고 죽이면 tailscaled 를 죽인다 — 이름·명령줄로 거른다.
#   uvicorn 이 죽으면 그 Job Object(KILL_ON_JOB_CLOSE, D117)가 벤더 CLI·MCP 서버·터미널 자식을 같이 거둔다.
#
#   듣는 소켓을 잃은 서버(D791)는 포트로 보이지 않는다 - 프로세스는 살아 있어 keep-alive 도 새로 띄우지 않는다. 그래서 포트에 우리 것이 없으면
#   명령줄의 `--port` 로 한 번 더 찾는다. 그런 서버에는 무엇이 도는지 물을 수 없으므로 `-Force` 없이는 멈춘다.
#
# ## 채팅 엔진(D685 M2.5) — 백엔드 하나만 다시 띄운다
#   엔진 출처 두 줄(NABLA_ENGINE_SERVER_ORIGIN · NABLA_ENGINE_WEB_ORIGIN)을 `.env` 에 두지 않은 백엔드는 이 체크아웃의 내장 런타임을 스스로 감독한다.
#   그 엔진은 백엔드가 띄운 자식이고 엔진마다의 kill-on-close Job 과 수명 신호(stdin) 안에 있어, 백엔드를 죽이면 같이 끝나고 새 백엔드의 lifespan 이
#   같은 홈(~\.nabla-runtime\<뿌리 이름>-<해시>)으로 다시 띄운다. 그래서 엔진을 따로 끄거나 띄우지 않는다 - 끝에 그 엔진의 상태 한 줄만 찍는다.
#   그 대신 도는 일에 엔진의 Chat 차례(`/api/engine/threads?active=1` - 셸의 끝내기 물음과 같은 셈)를 더해, 차례가 돌거나 물음이 실패하면
#   `-Force` 없이는 멈춘다. 셈은 백엔드가 그 엔진을 감독할 때만이다(`/api/engine/status` 의 `managed`). serve-engine.ps1 로 따로 돌리는 엔진은
#   이 스크립트가 건드리지 않고, 백엔드를 다시 띄워도 끝나지 않으므로 그 차례로 막지도 않는다.
#
# ## 순서
#   1) 작업이 등록·활성인지 먼저 본다 — 없거나 비활성이면 **그 서비스만** 보고하고 건드리지 않는다(나머지는 계속).
#   2) 죽인 **옛 프로세스들이 사라지기를** 기다린다. 포트가 비기를 기다리지 않는다 — 1분 keep-alive 가 곧바로 새
#      인스턴스를 띄우면 포트는 새 프로세스가 잡고 있고, 그것은 실패가 아니다(예전의 거짓 "still held").
#   3) 작업이 아직 '실행 중'이 아니면 Start-ScheduledTask(IgnoreNew 라 실행 중이면 무시된다). Stop-ScheduledTask 는
#      부르지 않는다 — keep-alive 가 띄운 새 사슬을 끊을 수 있다.
#   4) 새 LISTEN 소유자의 CreationDate 가 죽인 뒤인지와 `/health`·`/` 응답으로 확인한다. 안 되면 종료 코드 1.
#
# 사용(저장소 루트에서):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\restart-services.ps1
#   ... -Only backend        # 또는 frontend
#   ... -DryRun              # 무엇을 멈추고 죽일지만 보여 준다(아무것도 바꾸지 않는다 — GET 만 보낸다)
#   ... -Force               # 도는 run·열린 터미널이 있어도 stop 을 보내고 진행한다
#   ... -StopOnly            # 죽이기만 한다(unregister-tasks.ps1 이 쓴다 — 비활성 작업도 죽인다)
param(
    [ValidateSet('both', 'backend', 'frontend')][string]$Only = 'both',
    [int]$TimeoutSeconds = 180,          # 프런트는 소스가 바뀌었으면 화면 묶음을 지은 뒤에 답한다(D758)
    [int]$StopWaitSeconds = 60,
    [switch]$DryRun,
    [switch]$StopOnly,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$api = 'http://127.0.0.1:8000'
$scriptRepo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

# @(...) 로 감싼다 — 한 개만 남으면 해시테이블 하나가 되어 foreach 가 그 안을 돌지 않게
$services = @(@(
    @{ Key = 'backend';  Task = 'Nabla Backend';  Port = 8000; Url = "$api/health" },
    @{ Key = 'frontend'; Task = 'Nabla Frontend'; Port = 5173; Url = 'http://127.0.0.1:5173/' }
) | Where-Object { $Only -eq 'both' -or $_.Key -eq $Only })

function Get-ProcessInfo([int]$ProcessId) {
    Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
}

# 등록된 작업의 serve 스크립트 → 그 레포의 뿌리. 못 읽으면 이 스크립트의 레포.
function Get-TaskRepo($Task) {
    if ($null -ne $Task) {
        foreach ($action in @($Task.Actions)) {
            $m = [regex]::Match([string]$action.Arguments, '-File\s+"([^"]+\.ps1)"')
            if ($m.Success) {
                $dir = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $m.Groups[1].Value))
                if ($dir -and (Test-Path -LiteralPath $dir)) { return (Resolve-Path -LiteralPath $dir).Path }
            }
        }
    }
    return $scriptRepo
}

# 레포 **안**인가 — 끝에 구분자를 붙여 비교한다(`C:\x\nabla` 가 `C:\x\nabla-wt\...` 와 맞지 않게)
function Test-UnderRepo([string]$Text, [string]$Repo) {
    if (-not $Text) { return $false }
    $t = $Text.Replace('/', '\')
    $r = $Repo.TrimEnd('\') + '\'
    return $t.IndexOf($r, [StringComparison]::OrdinalIgnoreCase) -ge 0
}

function Test-OurProcess($Proc, [string]$Key, [string]$Repo) {
    if ($null -eq $Proc) { return $false }
    $name = [string]$Proc.Name
    $cmd = [string]$Proc.CommandLine
    if ($Key -eq 'backend') {
        if (-not (($name -match '^pythonw?\.exe$') -and ($cmd -match 'uvicorn') -and ($cmd -match 'backend\.main:app'))) {
            return $false
        }
        if ((Test-UnderRepo $Proc.ExecutablePath $Repo) -or (Test-UnderRepo $cmd $Repo)) { return $true }
        $parent = Get-ProcessInfo ([int]$Proc.ParentProcessId)       # venv 스텁 → 실제 인터프리터
        return ($null -ne $parent) -and ((Test-UnderRepo $parent.ExecutablePath $Repo) -or
                                         (Test-UnderRepo ([string]$parent.CommandLine) $Repo))
    }
    if (($name -ine 'node.exe') -or ($cmd -notmatch 'vite')) { return $false }
    if (Test-UnderRepo $cmd $Repo) { return $true }
    $cur = $Proc
    for ($depth = 0; $depth -lt 6; $depth++) {
        $parent = Get-ProcessInfo ([int]$cur.ParentProcessId)
        if ($null -eq $parent -or $parent.CreationDate -gt $cur.CreationDate) { return $false }       # 끝난 부모의 번호를 다른 프로세스가 물려받았다
        $parentCmd = [string]$parent.CommandLine
        if (($parentCmd -match 'serve-frontend\.ps1') -and (Test-UnderRepo $parentCmd $Repo)) { return $true }
        $cur = $parent
    }
    return $false
}

# 포트의 LISTEN 소유자 PID. Get-NetTCPConnection 은 일부 환경(2026-10-26 실측: 이 PC)에서 netstat 에 보이는
# 127.0.0.1 LISTEN 을 하나도 돌려주지 않는다 — 그러면 "no running ... of this repo" 로 끝나고 옛 서버가 계속 돈다.
# 비었으면 netstat -ano 로 다시 찾는다.
function Get-ListenOwners([int]$Port) {
    $ids = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
             Select-Object -ExpandProperty OwningProcess -Unique)
    if ($ids.Count -gt 0) { return $ids }
    $found = @()
    foreach ($line in @(netstat -ano -p TCP 2>$null) + @(netstat -ano -p TCPv6 2>$null)) {
        $m = [regex]::Match([string]$line, '^\s*TCP\s+\S*:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$')
        if ($m.Success -and [int]$m.Groups[1].Value -eq $Port) { $found += [int]$m.Groups[2].Value }
    }
    return @($found | Select-Object -Unique)
}

# 포트의 LISTEN 소유자 중 우리 것
# 포트의 LISTEN 소유자 중 우리 것 — 남의 것(tailscaled·다른 레포)은 이름만 알리고 건드리지 않는다
function Get-OurListeners($Svc, [switch]$Quiet) {
    $owners = @(Get-ListenOwners $Svc.Port)
    $ours = @()
    foreach ($ownerId in $owners) {
        $p = Get-ProcessInfo $ownerId
        if (Test-OurProcess $p $Svc.Key $Svc.Repo) {
            $ours += $p
        } elseif (-not $Quiet -and $null -ne $p) {
            Write-Host ("  keep   pid {0,-6} {1} (also listens on :{2}, not this repo's)" -f $p.ProcessId, $p.Name, $Svc.Port)
        }
    }
    return ,$ours
}

# 이 포트로 띄웠지만 듣지 않는 우리 서버 - 듣는 소켓을 잃었거나(D791) 아직 뜨는 중이다. 스텁과 자식이 모두 맞으므로 자식만 돌려준다(조상은 Get-KillList 가 잇는다)
function Get-DeafServers($Svc) {
    $port = '--port\s+' + $Svc.Port + '(\s|$)'
    $all = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%.exe' OR Name = 'node.exe'" |
             Where-Object { ([string]$_.CommandLine -match $port) -and (Test-OurProcess $_ $Svc.Key $Svc.Repo) })
    $parents = @($all | ForEach-Object { [int]$_.ParentProcessId })
    return ,@($all | Where-Object { $parents -notcontains [int]$_.ProcessId })
}

# 죽일 목록 — 리스너(없으면 듣지 않는 우리 서버)와, 같은 규칙에 맞는 조상(venv 스텁). 자식이 먼저 온다.
function Get-KillList($Svc) {
    $list = @()
    $servers = Get-OurListeners $Svc
    if ($servers.Count -eq 0) { $servers = Get-DeafServers $Svc }
    foreach ($p in $servers) {
        $cur = $p
        $guard = 0
        while ($null -ne $cur -and $guard -lt 4) {
            if ($list.ProcessId -notcontains $cur.ProcessId) { $list += $cur }
            $parent = Get-ProcessInfo ([int]$cur.ParentProcessId)
            if (-not (Test-OurProcess $parent $Svc.Key $Svc.Repo)) { break }
            $cur = $parent
            $guard++
        }
    }
    return ,$list
}

function Wait-Until([scriptblock]$Condition, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Condition) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return [bool](& $Condition)
}

function Test-Responds($Svc) {
    try {
        if ($Svc.Key -eq 'backend') {
            $r = Invoke-RestMethod -Uri $Svc.Url -TimeoutSec 5
            return [bool]$r.ok
        }
        $r = Invoke-WebRequest -Uri $Svc.Url -UseBasicParsing -TimeoutSec 5
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

# 서버가 띄운 도는 run·열린 터미널·CLI run. API 가 답하지 않으면 Known=$false.
# 토큰은 이 실행에서 한 번만 읽는다 - 도는 일을 묻는 첫 물음이 머리를 짓고, 뒤의 물음(정지 · 엔진 차례 · 다시 띄운 뒤의 엔진 상태)은 그 머리를 다시 쓴다
$script:ApiHeaders = $null
function Get-ApiHeaders {
    if ($script:ApiHeaders) { return $script:ApiHeaders }
    $token = $env:NABLA_API_TOKEN
    if (-not $token) {
        $tokenFile = Join-Path $backend[0].Repo 'config\api-token'
        if (-not (Test-Path -LiteralPath $tokenFile)) { throw 'Cannot read running work: no Nabla API token file' }
        $token = [IO.File]::ReadAllText($tokenFile).Trim()
    }
    if ($token.Length -lt 24) { throw 'Cannot read running work: Nabla API token must contain at least 24 characters' }
    $script:ApiHeaders = @{ Authorization = 'Bearer ' + $token }
    return $script:ApiHeaders
}

# 백엔드가 감독하는 엔진에서 도는 Chat 차례(D659 · D685 M2.5) - 백엔드를 끄면 그 엔진도 같이 끝나 차례가 끊긴다. 셈은 셸의 끝내기 물음
# (`desktop/src/backend.js` 의 countWork)과 같다: 200 과 `threads` 목록이 온 답만 읽고(그 밖은 모름), 백엔드가 감독하지 않는 엔진이 답하지 않으면
# (`unowned`) 끊길 차례가 없고, 엔진이 없으면(`off`) 확인 못 한 차례도 없다. 켜진 엔진이 `unchecked` 를 말하지 않으면 하나로 본다.
# 먼저 `/api/engine/status` 의 `managed` 로 이 백엔드가 그 엔진을 감독하는지 본다 - 사람이 따로 띄운 엔진(`managed` 가 null)은 백엔드를 다시 띄워도
# 끝나지 않으므로 그 차례로 막지 않는다. 상태를 못 읽으면 감독한다고 보고 센다(닫힌 쪽)
function Get-EngineWork {
    try {
        $status = Invoke-RestMethod -Uri "$api/api/engine/status" -Headers (Get-ApiHeaders) -TimeoutSec 5
        if ($null -ne $status -and $null -ne $status.PSObject.Properties['managed'] -and $null -eq $status.managed) {
            return [pscustomobject]@{ Known = $true; Turns = @(); Unchecked = 0; Error = $null }
        }
    } catch {
    }
    try {
        $said = Invoke-RestMethod -Uri "$api/api/engine/threads?active=1" -Headers (Get-ApiHeaders) -TimeoutSec 10
    } catch {
        return [pscustomobject]@{ Known = $false; Turns = @(); Unchecked = 0; Error = $_.Exception.Message }
    }
    if ($null -eq $said -or $null -eq $said.PSObject.Properties['threads'] -or $said.threads -isnot [array]) {
        return [pscustomobject]@{ Known = $false; Turns = @(); Unchecked = 0; Error = 'the answer had no threads list' }
    }
    $unowned = $said.engine -eq 'unowned'
    $turns = if ($unowned) { @() } else { @($said.threads) }
    $unchecked = 1
    if ($unowned -or $said.engine -eq 'off') {
        $unchecked = 0
    } elseif ($said.unchecked -is [ValueType] -and [string]$said.unchecked -match '^\d+$') {
        $unchecked = [int]$said.unchecked
    }
    return [pscustomobject]@{ Known = $true; Turns = $turns; Unchecked = $unchecked; Error = $null }
}

# 다시 띄우면 끊기는 Chat 차례가 있는가 - 도는 차례 · 확인 못 한 차례가 있거나 물음이 실패했으면(모름) 그렇다
function Test-EngineBusy($engine) {
    return (-not $engine.Known) -or (@($engine.Turns).Count -gt 0) -or ($engine.Unchecked -gt 0)
}

function Get-BusyWork {
    try {
        $headers = Get-ApiHeaders
        $active = Invoke-RestMethod -Uri "$api/api/runs/active" -Headers $headers -TimeoutSec 5
        $terms = Invoke-RestMethod -Uri "$api/api/terminals" -Headers $headers -TimeoutSec 5
    } catch {
        return [pscustomobject]@{ Known = $false; Runs = @(); Cli = @(); Terminals = @(); Error = $_.Exception.Message }
    }
    $all = @($active.runs)
    return [pscustomobject]@{
        Known     = $true
        Runs      = @($all | Where-Object { $_.source -ne 'cli' })
        Cli       = @($all | Where-Object { $_.source -eq 'cli' })
        Terminals = @(@($terms.terminals) | Where-Object { $_.alive })
        Error     = $null
    }
}

# 새 백엔드가 감독하는 채팅 엔진의 상태 한 줄 - 엔진은 배경에서 뜨므로 'starting' 도 정상이다. 앞의 물음이 지은 머리만 쓴다(토큰 파일을 다시 읽지 않는다).
# 못 읽으면 그 까닭만 알린다(종료 코드는 바꾸지 않는다)
function Show-EngineState {
    if (-not $script:ApiHeaders) {
        Write-Host "  chat engine: status not read (this restart read no API token)" -ForegroundColor Yellow
        return
    }
    try {
        $status = Invoke-RestMethod -Uri "$api/api/engine/status" -Headers $script:ApiHeaders -TimeoutSec 5
    } catch {
        Write-Host "  chat engine: status unreadable ($($_.Exception.Message))" -ForegroundColor Yellow
        return
    }
    if ($null -eq $status.managed) {
        Write-Host "  chat engine: not supervised by this backend (an engine you run yourself, or none)"
    } else {
        Write-Host "  chat engine: $($status.managed.state) (supervised by the backend, restarted with it)"
    }
}

function Show-Run($r) {
    $name = if ($r.structure_name) { $r.structure_name } else { $r.structure_id }
    $nodes = @($r.active_nodes | ForEach-Object { $_.node }) -join ', '
    Write-Host ("    run {0}  {1}  nodes: {2}  query: {3}" -f $r.run_id, $name, $nodes, ([string]$r.query).Trim())
}

# ── 1) 작업과 레포 ─────────────────────────────────────────────────────
foreach ($svc in $services) {
    $task = Get-ScheduledTask -TaskName $svc.Task -ErrorAction SilentlyContinue
    $svc.TaskObj = $task
    $svc.Repo = Get-TaskRepo $task
    $svc.Skip = $null
    if ($null -eq $task) {
        $svc.Skip = "scheduled task '$($svc.Task)' is not registered (scripts\windows\register-tasks.ps1)"
    } elseif ($task.State -eq 'Disabled' -and -not $StopOnly) {
        $svc.Skip = "scheduled task '$($svc.Task)' is disabled — enable it, or it cannot be started again"
    }
}

# ── 2) 도는 일 ────────────────────────────────────────────────────────
$backend = @($services | Where-Object { $_.Key -eq 'backend' -and -not $_.Skip })
if ($backend.Count -gt 0) {
    $busy = Get-BusyWork
    if (-not $busy.Known) {
        $listens = (Get-OurListeners $backend[0] -Quiet).Count -gt 0
        if ($listens -or (Get-DeafServers $backend[0]).Count -gt 0) {
            Write-Host "!! could not read running work from $api ($($busy.Error))" -ForegroundColor Yellow
            if (-not $listens) { Write-Host "   the backend is running but does not listen on :$($backend[0].Port) (still starting, or stuck)" -ForegroundColor Yellow }
            if (-not $Force -and -not $DryRun) {
                Write-Host "   refusing to kill a backend whose runs are unknown — pass -Force to go ahead" -ForegroundColor Red
                exit 2
            }
        }
    } else {
        foreach ($r in $busy.Cli) {
            Write-Host "   (a nabla CLI run is going — separate process, not affected by this restart)"
            Show-Run $r
        }
        $engine = Get-EngineWork
        $engineBusy = Test-EngineBusy $engine
        if ($busy.Runs.Count -gt 0 -or $busy.Terminals.Count -gt 0 -or $engineBusy) {
            Write-Host "!! the backend is busy — restarting kills this work:" -ForegroundColor Yellow
            foreach ($r in $busy.Runs) { Show-Run $r }
            foreach ($t in $busy.Terminals) {
                Write-Host ("    terminal {0}  {1}  run: {2}" -f $t.id, $t.label, $t.run_id)
            }
            foreach ($turn in $engine.Turns) {
                Write-Host ("    chat turn  thread {0}  {1}" -f $turn.threadId, $turn.title)
            }
            if ($engine.Unchecked -gt 0) { Write-Host "    chat turns Nabla could not check: $($engine.Unchecked)" }
            if (-not $engine.Known) { Write-Host "    chat turns: unknown ($($engine.Error))" }
            if ($DryRun) {
                Write-Host "   dry run: with -Force each run would get a stop request first and the terminals would be closed"
            } elseif (-not $Force) {
                Write-Host "   refusing to restart — wait for them, stop them in the UI, or pass -Force" -ForegroundColor Red
                exit 2
            } else {
                $ids = @($busy.Runs | ForEach-Object { $_.run_id })
                foreach ($id in $ids) {
                    try {
                        Invoke-RestMethod -Method Post -Uri "$api/api/runs/$id/stop" -Headers (Get-ApiHeaders) -ContentType 'application/json' -Body '{}' -TimeoutSec 10 | Out-Null
                        Write-Host "   stop requested: $id"
                    } catch {
                        Write-Host "   stop request failed for ${id}: $($_.Exception.Message)" -ForegroundColor Yellow
                    }
                }
                if ($ids.Count -gt 0) {
                    $stopped = Wait-Until {
                        $now = Get-BusyWork
                        $now.Known -and (@($now.Runs | Where-Object { $ids -contains $_.run_id }).Count -eq 0)
                    } $StopWaitSeconds
                    if ($stopped) {
                        Write-Host "   runs stopped (run.json says stopped — they can be resumed)"
                    } else {
                        Write-Host "   runs did not stop within ${StopWaitSeconds}s — the next start closes them as stopped" -ForegroundColor Yellow
                    }
                }
                if ($busy.Terminals.Count -gt 0) {
                    try {
                        Invoke-RestMethod -Method Post -Uri "$api/api/terminals/close-all" -Headers (Get-ApiHeaders) -ContentType 'application/json' -Body '{}' -TimeoutSec 10 | Out-Null
                        Write-Host "   terminals closed"
                    } catch {
                        Write-Host "   closing terminals failed: $($_.Exception.Message)" -ForegroundColor Yellow
                    }
                }
                if ($engineBusy) {
                    Write-Host "   the chat turns stop with the supervised engine; the new backend starts the engine again" -ForegroundColor Yellow
                }
            }
        }
    }
}

# ── 3) 서비스마다 ─────────────────────────────────────────────────────
$failed = @()
$skipped = @()
foreach ($svc in $services) {
    Write-Host ("== {0} (:{1}, task '{2}', repo {3})" -f $svc.Key, $svc.Port, $svc.Task, $svc.Repo)
    if ($svc.Skip) {
        Write-Host "  skipped: $($svc.Skip)" -ForegroundColor Yellow
        $skipped += $svc.Key
        continue
    }
    try {
        $kill = Get-KillList $svc
        if ($kill.Count -eq 0) {
            Write-Host "  no running $($svc.Key) of this repo on :$($svc.Port)"
        }
        foreach ($p in $kill) {
            Write-Host ("  {0} pid {1,-6} started {2:s}  {3}" -f $(if ($DryRun) { 'would stop' } else { 'stop  ' }),
                        $p.ProcessId, $p.CreationDate, ([string]$p.CommandLine).Trim())
        }
        if ($DryRun) { continue }

        $killedAt = Get-Date
        $oldIds = @($kill | ForEach-Object { [int]$_.ProcessId })
        foreach ($id in $oldIds) {
            Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        }
        # 옛 프로세스가 사라지기를 기다린다 — 포트가 비기를 기다리면 keep-alive 가 띄운 새 인스턴스를 "still held" 로 오판한다
        $gone = Wait-Until { @(Get-Process -Id $oldIds -ErrorAction SilentlyContinue).Count -eq 0 } 20
        if (-not $gone) {
            Write-Host "  old $($svc.Key) process(es) are still alive: $($oldIds -join ', ')" -ForegroundColor Red
            $failed += $svc.Key
            continue
        }
        if ($StopOnly) {
            Write-Host "  stopped"
            continue
        }

        $fresh = {
            $now = Get-OurListeners $svc -Quiet
            ($now.Count -gt 0) -and (@($now | Where-Object { $_.CreationDate -ge $killedAt }).Count -eq $now.Count)
        }
        # 작업 사슬(wscript → powershell)이 풀리거나 keep-alive 가 이미 새 인스턴스를 띄울 때까지
        Wait-Until { ((Get-ScheduledTask -TaskName $svc.Task).State -ne 'Running') -or (& $fresh) } 20 | Out-Null
        if (-not (& $fresh) -and (Get-ScheduledTask -TaskName $svc.Task).State -ne 'Running') {
            try {
                Start-ScheduledTask -TaskName $svc.Task
            } catch {
                if ((Get-ScheduledTask -TaskName $svc.Task).State -ne 'Running') { throw }
            }
        }
        $ok = Wait-Until { (& $fresh) -and (Test-Responds $svc) } $TimeoutSeconds
        foreach ($p in (Get-OurListeners $svc -Quiet)) {
            Write-Host ("  now    pid {0,-6} started {1:s}" -f $p.ProcessId, $p.CreationDate)
        }
        if ($ok) {
            Write-Host "  ok: new process answers $($svc.Url)" -ForegroundColor Green
            if ($svc.Key -eq 'backend') { Show-EngineState }
        } else {
            Write-Host "  not verified within ${TimeoutSeconds}s: no fresh $($svc.Key) answering $($svc.Url) (see logs\$($svc.Key)*.log)" -ForegroundColor Red
            $failed += $svc.Key
        }
    } catch {
        Write-Host "  failed: $($_.Exception.Message)" -ForegroundColor Red
        $failed += $svc.Key
    }
}

if ($DryRun) { Write-Host "dry run: nothing was stopped, killed or started"; exit 0 }
if ($skipped.Count -gt 0) { Write-Host ("not handled: " + ($skipped -join ', ')) -ForegroundColor Yellow }
if ($failed.Count -gt 0) { Write-Host ("failed: " + ($failed -join ', ')) -ForegroundColor Red; exit 1 }
if ($skipped.Count -gt 0) { exit 1 }
exit 0
