# 되돌리기 — 등록 해제. WSL 로 돌아가려면 그 뒤에
#   systemctl --user enable --now nabla-backend nabla-frontend
# 둘을 동시에 켜지 말 것(같은 볼트 → 큐레이터 둘, runs/memory 갈라짐).
#
# 순서가 중요하다(2차 감사 스크립트 판독):
#   1) Disable-ScheduledTask — 1분 keep-alive 가 **먼저 멈춰야** 한다. 예전엔 서버를 죽이고 등록을 푸는 사이에 keep-alive 가
#      새 인스턴스를 띄워, 등록이 풀린 뒤 아무도 거두지 않는 고아 서버가 남을 수 있었다.
#   2) restart-services.ps1 -StopOnly — 작업 중지(Stop-ScheduledTask)는 wscript → powershell 사슬만 끊고 Start-Process 로 뜬
#      uvicorn·vite 는 남긴다(감사 T-9). 포트 주인을 이 레포의 것만 골라 거둔다. 도는 run·열린 터미널이 있으면 멈추고
#      알린다 — 그래도 진행하려면 -Force(run 마다 stop 을 보낸 뒤 진행한다).
#   3) Unregister-ScheduledTask.
param([switch]$Force)
$ErrorActionPreference = "Continue"
$names = "Nabla Backend", "Nabla Frontend"
foreach ($n in $names) {
  Disable-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue | Out-Null
}
& (Join-Path $PSScriptRoot "restart-services.ps1") -StopOnly -Force:$Force
if ($LASTEXITCODE -eq 2) {
  foreach ($n in $names) { Enable-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue | Out-Null }
  "not unregistered: the backend is busy (see above) — the tasks were re-enabled; pass -Force to go ahead"
  exit 2
}
foreach ($n in $names) {
  Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
  "unregistered: $n"
}
