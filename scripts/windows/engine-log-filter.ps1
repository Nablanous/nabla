# 채팅 엔진 개발판(`serve-engine-dev.ps1`)의 단계마다 붙는 기록 거르개 - stdin 으로 받은 줄을 짝짓기 자격을 가린 뒤에만 -Path 의 파일에 쓴다.
# 개발판은 단계를 `cmd /c "<단계> 2>&1 | powershell -File engine-log-filter.ps1 -Path <로그>"` 로 띄운다 - 예전에는 단계의 두 출력을 그대로 로그 파일로
# 보냈다(#663 R1 - 개발판의 dev runner 가 찍는 엔진의 짝짓기 토큰은 24시간이다). 가리기는 상주판과 같은 `engine-guard.ps1` 의 Hide-Credential 이다.
# 단계가 끝나 파이프가 닫히면 끝난다. 그 cmd 를 `taskkill /T` 로 끄면 이 프로세스도 함께 끝난다. PowerShell 5.1 이다.
param([Parameter(Mandatory = $true)][string]$Path)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\engine-guard.ps1"
$utf8 = New-Object Text.UTF8Encoding($false)
$reader = New-Object IO.StreamReader([Console]::OpenStandardInput(), $utf8)
$writer = New-Object IO.StreamWriter((New-Object IO.FileStream($Path, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)), $utf8)
$writer.AutoFlush = $true
# 시작 묶음(`engine-guard.ps1` 의 $StartupBlockLines · $StartupBlockSeconds) - 첫 줄들을 쥐었다가 묶음 전체에서 토큰을 먼저 알아본 뒤 쓴다(#663 재검토 R6-A A4).
# 이름표 줄보다 먼저 같은 값을 찍은 줄도 가린다. 묶음이 차거나 시간이 지나거나 입력이 끝나면 쓴다 - 시간을 재려고 읽기를 1초씩 기다린다
$held = New-Object 'System.Collections.Generic.List[string]'
$holdUntil = [DateTime]::UtcNow.AddSeconds($StartupBlockSeconds)
$holding = $true
function Write-Shown([string]$line) { $shown = Hide-Credential $line; if ($null -ne $shown) { $writer.WriteLine($shown) } }
function Write-Held {
    if (-not $script:holding) { return }
    $script:holding = $false
    Find-Credential $held.ToArray()
    foreach ($line in $held) { Write-Shown $line }
    $held.Clear()
}
try {
    $task = $reader.ReadLineAsync()
    while ($true) {
        if ($holding -and ($held.Count -ge $StartupBlockLines -or [DateTime]::UtcNow -ge $holdUntil)) { Write-Held }
        if (-not $task.Wait(1000)) { continue }
        $line = $task.Result
        if ($null -eq $line) { break }
        if ($holding) { $held.Add($line) } else { Write-Shown $line }
        $task = $reader.ReadLineAsync()
    }
} finally {
    try { Write-Held } catch { }
    $writer.Dispose()
}
