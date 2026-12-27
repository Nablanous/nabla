# nabla 백엔드 :8000 — WSL 의 nabla-backend.service 를 그대로 옮긴 것.
# 인자·환경변수를 유닛과 같게 유지한다(다르면 CORS 나 바인딩이 조용히 갈린다).
#
# ⚠️ `$ErrorActionPreference = "Stop"` 과 `*>>` 를 쓰지 않는다. PowerShell 5.1 은 네이티브
# 명령의 stderr 를 ErrorRecord 로 감싸는데, uvicorn 은 **시작 배너를 stderr 로** 낸다 —
# 그 조합이면 서버가 뜨자마자 스크립트가 종료 오류로 죽는다(2026-08-20 실측: 작업이
# 결과 1 로 즉시 끝났다). Start-Process 로 파일에 직접 흘려보낸다.
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo

# tailnet 신원 신뢰(D180)는 기본 꺼짐이고 기계마다 레포 `.env`(gitignore)의 `NABLA_TRUST_TAILSCALE=1` 한 줄로 켠다. 백엔드는 그 줄을
# 기동 때 직접 읽는다(`backend/env.py` — 셸에 이미 있는 값이 이기고, 없으면 `NABLA_ROOT` 또는 레포의 `.env` 에서 그 이름의 첫 줄).
# 여기서는 같은 규칙으로 읽어 정확히 `1` 일 때만 `--no-proxy-headers` 를 붙인다 — 빼면 uvicorn 의 proxy headers 가 루프백 상대를
# tailscale 이 붙인 X-Forwarded-For 로 바꿔 신뢰가 닫힌 채 남는다. 끈 기계에 늘 붙이지 않는 것은 HTTPS 를 끝내는 프록시의
# X-Forwarded-Proto 가 세션 쿠키의 Secure 를 정하기 때문이다(`auth_api`). 두 해석이 어긋나도 열리는 쪽은 없다 — 스크립트만 켜면
# 프록시 헤더를 안 믿을 뿐이고, 백엔드만 켜면 신뢰가 닫힌 채 경고를 남긴다. 줄은 CR · LF 로만 나눈다(파이썬 splitlines 는 U+2028 류에서도
# 나눈다 — 키 값에 섞인 그런 글자로는 이 인자가 켜지지 않게 둔다).
$trustTailnet = $env:NABLA_TRUST_TAILSCALE
if ($null -eq $trustTailnet) {
  $dataRoot = if ($env:NABLA_ROOT) { $env:NABLA_ROOT } else { $repo }
  $dotenv = Join-Path $dataRoot ".env"
  if (Test-Path -LiteralPath $dotenv -PathType Leaf) {
    foreach ($line in @(Get-Content -LiteralPath $dotenv -Encoding UTF8)) {
      $key, $value = $line.Trim() -split "=", 2
      if ($null -ne $value -and $key.Trim() -eq "NABLA_TRUST_TAILSCALE") {
        $trustTailnet = $value.Trim().Trim('"').Trim("'")
        break
      }
    }
  }
}
# 사무실 LAN 리스너(LAN 파일럿 LP1 - 손으로 띄우는 `serve-lan.ps1`)는 기본 꺼짐이고 같은 규칙으로 켠다: 환경, 없으면 레포(또는 NABLA_ROOT)의 `.env` 에서 그 이름의 첫 줄.
# 정확히 `1` 일 때만 리스너의 공유 출처를 아래 허용 출처 뒤에 덧붙인다 - 백엔드의 Origin 가드와 WS 출처 검사가 리스너가 내는 화면을 받아들이게 하려는 것뿐이다. 한 번에 한 모드다(`NABLA_LAN_MODE`):
#   - LAN 모드(없거나 정확히 `lan`): `NABLA_LAN_ORIGINS`(쉼표 구분, `https://<호스트>` 만).
#   - tailnet 모드(정확히 `tailnet`, LP2 · D482): `NABLA_PUBLIC_ORIGIN` 하나 - 백엔드의 `ingress.public_origin` 과 같게 앞뒤 공백 · 끝의 `/` 를 걷고 소문자로 접은 값이
#     `https://<호스트>`(포트 · 경로 · 질의 없음)일 때만. 그 밖의 모드 값은 아무것도 덧붙이지 않는다(리스너가 그 값으로는 뜨지 않는다).
# 바인드 인자는 바꾸지 않는다(백엔드는 늘 127.0.0.1:8000 - 밖에 열리는 것은 리스너 하나다).
function Get-EnvSetting($name) {
  $value = [Environment]::GetEnvironmentVariable($name)
  if ($null -ne $value) { return $value }
  $dataRoot = if ($env:NABLA_ROOT) { $env:NABLA_ROOT } else { $repo }
  $dotenv = Join-Path $dataRoot ".env"
  if (Test-Path -LiteralPath $dotenv -PathType Leaf) {
    foreach ($line in @(Get-Content -LiteralPath $dotenv -Encoding UTF8)) {
      $key, $rest = $line.Trim() -split "=", 2
      if ($null -ne $rest -and $key.Trim() -eq $name) { return $rest.Trim().Trim('"').Trim("'") }
    }
  }
  return $null
}
# 다른 기기에서 이 화면을 여는 출처(이 PC 의 tailnet 이름 등)는 기계마다 다르므로 이 스크립트에 적지 않는다 - 같은 규칙으로 `NABLA_ALLOWED_ORIGINS`
# (쉼표 구분, 예: `http://<pc>:5173,http://<pc>.<tailnet>.ts.net:5173`)를 읽는다. tailscale serve 가 tailnet 5173 을 127.0.0.1:5173 으로 프록시하고 /api 는
# Vite 가 다시 :8000 으로 넘기므로, 그 이름이 없으면 그 기기에서 화면은 떠도 쓰기가 전부 403 이다. 없으면 아무것도 넘기지 않는다 - 백엔드의 기본 dev 출처
# (http://localhost:5173 · http://127.0.0.1:5173)만 남아 이 PC 의 브라우저는 그대로다. 주소를 여기 다시 적지 마라: 이 스크립트를 쓰는 모든 기계에서 그 주소가 열리고,
# 공개될 레포에 이 PC 의 이름이 실린다(출하 위생 검사가 이 폴더도 훑는다).
$allowedOrigins = @(([string](Get-EnvSetting "NABLA_ALLOWED_ORIGINS")) -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$lanSwitch = Get-EnvSetting "NABLA_LAN_LISTENER"
$lanMode = Get-EnvSetting "NABLA_LAN_MODE"
$sharedOrigins = @()
if ($lanSwitch -eq "1" -and $lanMode -ceq "tailnet") {
  $publicRaw = Get-EnvSetting "NABLA_PUBLIC_ORIGIN"
  if ($publicRaw) {
    $publicOrigin = $publicRaw.Trim().TrimEnd("/").ToLowerInvariant()
    if ($publicOrigin.Length -le 260 -and $publicOrigin -cmatch '^https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\z') {
      $sharedOrigins = @($publicOrigin)
    }
  }
} elseif ($lanSwitch -eq "1" -and (-not $lanMode -or $lanMode -ceq "lan")) {
  $lanRaw = Get-EnvSetting "NABLA_LAN_ORIGINS"
  if ($lanRaw) {
    $sharedOrigins = @($lanRaw -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^https://[^/\s]+$' })
  }
}
$allowedOrigins += $sharedOrigins
if ($allowedOrigins.Count -gt 0) { $env:NABLA_ALLOWED_ORIGINS = $allowedOrigins -join "," }
$uvicornArgs = @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000")
if ($trustTailnet -eq "1") { $uvicornArgs += "--no-proxy-headers" }
# 이 서버의 자기 주소(`backend/self_address.py`) — claude 승인 훅 · 기억 다리 · 터미널 턴 훅이 여기로 돌아온다. 없으면 서버가 그 기능들을 닫는다
# (다른 서버로 짐작하지 않는다). 셸에 다른 값이 있어도 바인드한 포트로 덮는다
$env:NABLA_API_BASE = "http://127.0.0.1:8000"

New-Item -ItemType Directory -Force -Path "$repo\logs" | Out-Null
$python = "$repo\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
  # venv 가 없으면 Start-Process 가 조용히 실패하고 keep-alive 가 1분마다 같은 실패를 되풀이한다 — 이유를 남기고 끝낸다
  "[{0}] cannot start: {1} not found (create the venv first)" -f (Get-Date -Format s), $python | Add-Content "$repo\logs\backend.log"
  exit 1
}
"[{0}] start (repo={1})" -f (Get-Date -Format s), $repo | Add-Content "$repo\logs\backend.log"

# 직전 실행의 출력을 누적 로그(*.history.log)에 덧붙인다 — Start-Process 의 리다이렉트는 매번 새 파일이라
# keep-alive 가 다시 띄울 때마다 직전 크래시의 stderr 가 지워졌다(감사 T-9).
. "$PSScriptRoot\log-append.ps1"
Save-PreviousRunLog "$repo\logs\backend.out.log"
Save-PreviousRunLog "$repo\logs\backend.err.log"

# -Wait 로 이 스크립트가 살아 있어야 작업 스케줄러가 '실행 중'으로 본다(재시작 정책이 걸린다).
# 이 사슬(wscript → powershell → venv 스텁 python → python)을 작업 중지로는 못 끊는다 — 재시작은
# restart-services.ps1 로 한다(포트 주인을 골라 죽인 뒤 Start-ScheduledTask).
Start-Process -FilePath $python `
  -ArgumentList $uvicornArgs `
  -NoNewWindow -Wait `
  -RedirectStandardOutput "$repo\logs\backend.out.log" `
  -RedirectStandardError  "$repo\logs\backend.err.log"
