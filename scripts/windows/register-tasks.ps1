# 작업 스케줄러에 등록 — systemd user unit 의 대체.
#
# 왜 서비스(sc create)가 아니라 스케줄러인가: 서비스는 사용자 세션 밖에서 돌아
# %USERPROFILE% 아래의 CLI 자격증명(~/.claude, ~/.codex 등)을 못 읽는다.
# nabla 는 구독 CLI 를 서브프로세스로 띄우므로 반드시 세션 안이어야 한다.
#
# 왜 powershell.exe 를 직접 Execute 에 두지 않는가 (2026-09-12 실측):
# 작업 스케줄러가 InteractiveToken 으로 콘솔 앱을 띄우면 Windows 의 기본 터미널 위임
# (DefTerm)이 호스트를 붙인다. 기본 터미널이 Windows Terminal 이면 `-WindowStyle Hidden`
# 이 무시되고 데스크탑에 터미널 창이 그대로 뜬다 — 서버가 죽고 다시 뜰 때마다 창이
# 떴다 꺼졌다 반복한다(WindowsTerminal.exe + OpenConsole.exe 가 svchost DefTerm 브로커의
# 자식으로 생성되는 것으로 확인). hidden-launch.vbs 를 거치면 GUI 서브시스템인 wscript 가
# 자식 콘솔을 SW_HIDE 로 만들어 창이 아예 생기지 않는다. 근거는 그 파일 주석에 있다.
#
# 재시작 정책: **1분 반복 트리거 + MultipleInstances=IgnoreNew** 조합이 keep-alive 다.
# 서버가 살아 있으면 새 인스턴스가 0x800710E0 으로 거부되고, 죽으면 1분 안에 다시 뜬다.
# RestartOnFailure(RestartCount)는 같은 일을 하는 두 번째 재시도라 실패가 길어질 때
# 재시도 폭풍이 된다 — 쓰지 않는다.
#
# `-IncludeEngine`(기본 꺼짐): 채팅 엔진의 상주판 `Nabla Chat Engine`(serve-engine.ps1 -Start, 포크의 빌드된 서버 127.0.0.1:43773)도 같은 트리거로
# 등록한다. 엔진은 포크 체크아웃이 깨끗하고 빌드가 있어야 뜨고(아니면 그 홈의 logs\serve-engine.log 에 까닭을 남기고 끝난다), 이미 돌고 있으면 1분 keep-alive 는
# 아무것도 하지 않는다. 상주 백엔드가 그 엔진을 보려면 데이터 뿌리의 `.env` 에 엔진 출처 두 줄이 있어야 한다(README 「환경변수」).
param([switch]$IncludeEngine)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

$launcher = Join-Path $here "hidden-launch.vbs"
if (-not (Test-Path $launcher)) { throw "hidden-launch.vbs 가 없다: $launcher" }

$tasks = @(
  @{ Name = "Nabla Backend";  Script = "$here\serve-backend.ps1"; Args = "" },
  @{ Name = "Nabla Frontend"; Script = "$here\serve-frontend.ps1"; Args = "" }
)
if ($IncludeEngine) { $tasks += @{ Name = "Nabla Chat Engine"; Script = "$here\serve-engine.ps1"; Args = " -Start" } }

foreach ($t in $tasks) {
  $inner  = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$($t.Script)`"$($t.Args)"
  $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//nologo //B `"$launcher`" $inner"

  $atLogon   = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
  # 죽으면 1분 안에 되살리는 keep-alive. 반복 기간을 **비워야** 무한 반복이다 — 유한 기간으로 만든 뒤 Duration 을 '' 로
  # 지운다. `[TimeSpan]::MaxValue`(P99999999DT23H59M59S)는 Windows 11 26200 이 "형식이 틀리거나 범위 밖"(0x80041318)으로
  # 거절해 등록 자체가 실패했다(2026-09-27 실측 — 그 전에 등록된 작업은 옛 빌드에서 들어간 것이다).
  $keepAlive = New-ScheduledTaskTrigger -Once -At (Get-Date) `
               -RepetitionInterval (New-TimeSpan -Minutes 1) `
               -RepetitionDuration (New-TimeSpan -Days 1)
  $keepAlive.Repetition.Duration = ''

  # ExecutionTimeLimit 0 = 무제한(기본 3일에서 끊기면 조용히 죽는다).
  # StopOnIdleEnd=false: 유휴 전환에 장시간 서버가 끊기지 않게 한다.
  $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
         -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
         -MultipleInstances IgnoreNew
  $set.IdleSettings.StopOnIdleEnd = $false

  Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger @($atLogon, $keepAlive) -Settings $set -Force | Out-Null
  "등록: $($t.Name)"
}
"`n이제 시작하려면: Start-ScheduledTask -TaskName $((@($tasks | ForEach-Object { "'$($_.Name)'" })) -join ',')"
