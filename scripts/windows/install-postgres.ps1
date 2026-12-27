# PostgreSQL 을 **관리자 권한 없이** 사용자 범위에 설치한다(D114).
#
# EDB 의 공식 바이너리 zip(설치기와 같은 빌드)을 사용자 프로필에 풀고 initdb 한 뒤, 이 레포의
# backend·frontend 와 같은 방식(작업 스케줄러 로그온 트리거)으로 상주시킨다. winget 의 EDB 설치기는
# UAC 승인이 필요해 무인 셸에서 취소되었다(2026-09-12 실측, 0x800704c7). 서비스가 아니라 로그온
# 작업인 이유도 같다 — 서비스 등록(`pg_ctl register`)은 관리자 권한이 필요하다.
#
# 되돌리기: `Unregister-ScheduledTask -TaskName "Nabla Postgres"` 뒤 $Root 폴더를 지운다.
#
# 사용:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-postgres.ps1 `
#       -SuperPasswordFile <postgres 비밀번호가 한 줄 든 파일> -Sha256 <EDB 가 공개한 zip 의 SHA256>
# 비밀번호는 인자·명령줄에 두지 않는다(프로세스 목록에 남는다) — 파일로 받고 initdb 의 --pwfile 로 넘긴다. 설치가 끝나면
# 그 파일을 지운다(스크립트가 마지막에 알린다 — 지우는 것은 사람 몫이다).
#
# 무결성(2차 감사): 받은 zip 의 SHA256 을 **기본으로 검증한다.** `-Sha256` 이 없으면 받은 파일의 해시를 보여 주고 멈춘다 —
# EDB 페이지의 값과 맞춰 본 뒤 `-Sha256` 으로 다시 돌린다. 검증 없이 설치하려면 `-SkipHashCheck`(크게 경고한다).
# zip 은 매번 **새 임시 파일**로 받고 끝나면 지운다 — 예전엔 %TEMP% 의 예측 가능한 이름을 재사용해서, 누가 그 자리에
# 놓아 둔 파일을 검증 없이 풀 수 있었다. 풀기 중간에 실패해도 임시 폴더를 남기지 않는다.
#
# 등록 형태는 실제로 돌고 있는 작업과 backend·frontend 작업에 맞춘다(감사 T-9): wscript + hidden-launch.vbs 로 띄우고
# (콘솔 창을 닫으면 Ctrl+C 로 postgres 가 죽던 DefTerm 사고, scripts/windows/README.md) 로그온 트리거에 1분 반복
# 트리거를 더한다(그 사고 뒤 3시간 18분 동안 아무도 되살리지 않았다 — keep-alive 가 없었다).
# ⚠️ keep-alive 가 있으므로 유지보수로 postgres 를 멈출 때는 먼저 `Disable-ScheduledTask -TaskName "Nabla Postgres"`.
param(
    [string]$Version = "17.11-3",
    [string]$Root = "$env:USERPROFILE\pgsql",
    [int]$Port = 5432,
    [Parameter(Mandatory = $true)][string]$SuperPasswordFile,
    [string]$TaskName = "Nabla Postgres",
    [string]$Sha256 = "",
    [switch]$SkipHashCheck
)
$ErrorActionPreference = "Stop"
$major = $Version.Split(".")[0]
$bin = Join-Path $Root "$major\bin"
$data = Join-Path $Root "data$major"
$url = "https://get.enterprisedb.com/postgresql/postgresql-$Version-windows-x64-binaries.zip"

if (-not (Test-Path (Join-Path $bin "postgres.exe"))) {
    $stamp = [guid]::NewGuid().ToString("N")
    $zip = Join-Path $env:TEMP "nabla-pgsql-$stamp.zip"
    $tmp = Join-Path $env:TEMP "nabla-pgsql-extract-$stamp"
    try {
        Write-Output "downloading $url"
        & curl.exe -L --fail --silent --show-error -o $zip $url
        if ($LASTEXITCODE -ne 0) { throw "download failed ($LASTEXITCODE)" }
        $actual = (Get-FileHash -Algorithm SHA256 -Path $zip).Hash
        if ($Sha256) {
            if ($actual -ne $Sha256.Trim().ToUpperInvariant()) {
                throw "SHA256 mismatch for $url (expected $Sha256, got $actual) - nothing was installed"
            }
            Write-Output "sha256 verified: $actual"
        } elseif ($SkipHashCheck) {
            Write-Warning "=================================================================="
            Write-Warning " INSTALLING POSTGRES BINARIES WITHOUT VERIFYING THEIR SHA256"
            Write-Warning " downloaded file hash: $actual"
            Write-Warning " compare it with the EDB download page before trusting this install"
            Write-Warning "=================================================================="
        } else {
            throw ("refusing to install unverified binaries. The downloaded zip's SHA256 is $actual - compare it " +
                   "with the checksum on the EDB download page, then run again with -Sha256 $actual " +
                   "(or -SkipHashCheck to accept the risk). Nothing was installed.")
        }
        Write-Output "extracting to $tmp"
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        New-Item -ItemType Directory -Force -Path $Root | Out-Null
        Move-Item -Path (Join-Path $tmp "pgsql") -Destination (Join-Path $Root $major)
    } finally {
        if (Test-Path -LiteralPath $tmp) { [System.IO.Directory]::Delete($tmp, $true) }
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    }
}
Write-Output ("binaries: " + (& (Join-Path $bin "postgres.exe") --version))

if (-not (Test-Path (Join-Path $data "PG_VERSION"))) {
    Write-Output "initdb $data"
    # UTF8 + C 로케일: 정렬이 바이트순이라 OS 로케일에 안 흔들리고, 한글도 그대로 저장된다.
    & (Join-Path $bin "initdb.exe") -D $data -U postgres --pwfile=$SuperPasswordFile -E UTF8 --locale=C -A scram-sha-256 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "initdb failed ($LASTEXITCODE)" }
    $conf = Join-Path $data "postgresql.conf"
    @(
        "",
        "# --- Nabla (scripts/windows/install-postgres.ps1) ---",
        "listen_addresses = '127.0.0.1'",
        "port = $Port",
        "logging_collector = on",
        "log_directory = 'log'",
        "log_filename = 'postgresql-%Y-%m-%d.log'",
        "log_rotation_age = 1d",
        "log_rotation_size = 0",
        "log_truncate_on_rotation = on"
    ) | Add-Content -Path $conf -Encoding ASCII
}

# 상주: 로그온 트리거 + 1분 keep-alive. hidden-launch.vbs 가 postgres.exe 를 숨은 콘솔로 띄우고 **기다린다** —
# 그래서 작업이 '실행 중'으로 보이고 MultipleInstances=IgnoreNew 가 살아 있는 동안의 반복 트리거를 버린다.
# postgres.exe 를 Execute 에 직접 두면 DefTerm 이 창을 붙이고, 그 창을 닫으면 postgres 가 죽는다(README).
$launcher = Join-Path $PSScriptRoot "hidden-launch.vbs"
if (-not (Test-Path $launcher)) { throw "hidden-launch.vbs not found: $launcher" }
$action = New-ScheduledTaskAction -Execute "wscript.exe" `
    -Argument "//nologo //B `"$launcher`" `"$(Join-Path $bin 'postgres.exe')`" -D `"$data`""
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# 죽으면 1분 안에 되살리는 keep-alive(backend·frontend 와 같은 규칙). 반복 기간을 비워야 무한 반복이다 — MaxValue 는
# Windows 11 26200 이 0x80041318 로 거절한다(register-tasks.ps1 주석, 2026-09-27 실측).
$keepAlive = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes 1) `
    -RepetitionDuration (New-TimeSpan -Days 1)
$keepAlive.Repetition.Duration = ''
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew -Hidden -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$settings.IdleSettings.StopOnIdleEnd = $false
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atLogon, $keepAlive) -Settings $settings `
    -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "task '$TaskName' registered and started"

# 준비될 때까지 기다린다(최대 30초)
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    & (Join-Path $bin "pg_isready.exe") -h 127.0.0.1 -p $Port | Out-Null
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
    Start-Sleep -Seconds 1
}
if (-not $ready) { throw "postgres did not become ready on 127.0.0.1:$Port" }
Write-Output "ready on 127.0.0.1:$Port (data=$data)"
Write-Warning "the superuser password is still in $SuperPasswordFile - delete that file now (Remove-Item -LiteralPath '$SuperPasswordFile')"
