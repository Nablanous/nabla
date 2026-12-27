# nabla 프런트 :5173 — WSL 의 nabla-frontend.service 를 그대로 옮긴 것.
# 백엔드 스크립트와 같은 이유로 ErrorActionPreference=Stop 과 *>> 를 안 쓴다(위 주석 참조).
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location "$repo\frontend"

# 설정은 환경, 없으면 레포(또는 NABLA_ROOT)의 `.env` 에서 그 이름의 첫 줄을 읽는다 - serve-backend.ps1 · serve-lan.ps1 과 글자까지 같은 함수다.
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

# 다른 기기에서 이 dev 서버를 여는 Host 이름(이 PC 의 tailnet 이름 등)은 기계마다 다르므로 이 스크립트에 적지 않는다 - `NABLA_ALLOWED_HOSTS`
# (쉼표 구분, 예: `<pc>,<pc>.<tailnet>.ts.net`)를 위 규칙으로 읽어 vite.config.js 에 넘긴다. 없으면 넘기지 않는다 - vite 의 기본(localhost 전용)이라
# 이 PC 의 브라우저는 그대로다. 백엔드도 `.env` 의 같은 줄을 자기 Host 허용 목록으로 읽는다(같은 이름들이다).
$allowedHosts = Get-EnvSetting "NABLA_ALLOWED_HOSTS"
if ($allowedHosts) { $env:NABLA_ALLOWED_HOSTS = $allowedHosts }

New-Item -ItemType Directory -Force -Path "$repo\logs" | Out-Null
# 의존성이 없거나 일부만 남았으면 Vite 의 CLI 가 없어 즉시 실패하거나 화면 모듈의 변환이 깨진다(React 플러그인이 모든 화면 모듈을 넘기는 oxc-transform-react 없음 —
# 2026-10-18 실측: worktree 를 지울 때 그 안의 node_modules junction 을 따라가 main 의 패키지가 지워졌다). keep-alive 가
# 1분마다 같은 실패를 되풀이하지 않도록 무엇이 빠졌는지 남기고 끝낸다.
$required = @(
  "node_modules\vite\dist\vite\bin\vite.js",
  "node_modules\oxc-transform-react\package.json"
)
$missing = @($required | Where-Object { -not (Test-Path -LiteralPath "$repo\frontend\$_") })
if ($missing.Count -gt 0) {
  "[{0}] cannot start: frontend dependencies are missing or incomplete ({1}). Run 'npm ci' in frontend. If a worktree was deleted recently, it may have followed a node_modules junction into this checkout." -f (Get-Date -Format s), ($missing -join ", ") | Add-Content "$repo\logs\frontend.log"
  exit 1
}
# 화면은 Chat 의 네이티브 런타임(엔진 웹의 소스, D685 M3)을 함께 변환한다 - 그 꾸러미는 포크의 pnpm 작업 공간이 깐다. 라우터 플러그인이 없으면 설정이 조용히
# 그것을 빼고 런타임의 길이 깨지므로, 둘 다 있어야 띄운다. 설치는 여기서 하지 않는다(keep-alive 가 1분마다 다시 부른다).
$runtimeRequired = @(
  "apps\web\node_modules\@tanstack\react-router\package.json",
  "apps\web\node_modules\@tanstack\router-plugin\package.json"
)
$runtimeMissing = @($runtimeRequired | Where-Object { -not (Test-Path -LiteralPath "$repo\runtime\$_") })
if ($runtimeMissing.Count -gt 0) {
  "[{0}] cannot start: the chat engine web's packages are missing ({1}). Run 'pnpm -C runtime install --filter @nabla-engine/web... --frozen-lockfile' in the repository." -f (Get-Date -Format s), ($runtimeMissing -join ", ") | Add-Content "$repo\logs\frontend.log"
  exit 1
}
"[{0}] start" -f (Get-Date -Format s) | Add-Content "$repo\logs\frontend.log"

# 직전 실행의 출력을 누적 로그(*.history.log)에 덧붙인다 — Start-Process 의 리다이렉트는 매번 새 파일이다(감사 T-9)
. "$PSScriptRoot\log-append.ps1"
Save-PreviousRunLog "$repo\logs\frontend.out.log"
Save-PreviousRunLog "$repo\logs\frontend.err.log"

# 화면은 빌드한 묶음으로 낸다(D758) - 소스가 지난 빌드와 다를 때만 `frontend/dist` 를 다시 짓고(frontend/scripts/build-if-changed.mjs), 개발 서버와 같은 주소 · 같은 `/api`
# 프록시 · 같은 Host 허용 목록(`vite preview` 는 개발 서버의 `proxy` · `allowedHosts` 를 그대로 쓴다)으로 낸다. 개발 서버는 화면을 열 때마다 모듈 2,300개를 하나씩 보내고
# 메모리를 2GB 쓴다. 대신 소스를 고친 뒤에는 다시 띄워야(`restart-services.ps1`) 화면에 보인다 - 고치는 즉시 보려면 `NABLA_FRONTEND_PREVIEW=0`(환경, 없으면 위 규칙의 `.env`)으로
# 개발 서버를 띄운다. 빌드가 실패하면 그 까닭을 남기고 개발 서버로 띄운다(화면이 안 뜨는 것보다 낫다). 다른 띄우개가 짓는 중이면 물러난다 - 둘이 같은 `dist` 에
# 함께 쓰거나, 먼저 뜬 개발 서버가 그 띄우개의 포트를 잡지 않게.
# Vite 는 전체 경로로 부른다 - restart-services.ps1 이 명령줄에 든 이 레포의 경로로 우리 것을 알아본다(`npm run` 을 거치면 상대 경로만 남는다).
$viteArgs = @(('"{0}"' -f "$repo\frontend\node_modules\vite\dist\vite\bin\vite.js"))
if ((Get-EnvSetting "NABLA_FRONTEND_PREVIEW") -ne "0") {
  $building = $null
  try { $building = [IO.File]::Open("$repo\logs\frontend.build.lock", "OpenOrCreate", "Write", "None") } catch { }
  if ($null -eq $building) {
    "[{0}] cannot start: another start of this frontend is building it" -f (Get-Date -Format s) | Add-Content "$repo\logs\frontend.log"
    exit 1
  }
  $code = "not started"
  $build = Start-Process -FilePath "node" -ArgumentList "scripts\build-if-changed.mjs" -NoNewWindow -PassThru `
    -RedirectStandardOutput "$repo\logs\frontend.build.out.log" `
    -RedirectStandardError  "$repo\logs\frontend.build.err.log"
  if ($build) {
    $null = $build.Handle          # 핸들을 쥐어야 끝난 뒤 ExitCode 가 남는다(PS 5.1)
    $build.WaitForExit()
    $code = $build.ExitCode
  }
  $building.Dispose()
  if ($code -eq 0 -and (Test-Path -LiteralPath "$repo\frontend\dist\index.html" -PathType Leaf)) {
    "[{0}] serving the built frontend (vite preview)" -f (Get-Date -Format s) | Add-Content "$repo\logs\frontend.log"
    $viteArgs += "preview"
  } else {
    "[{0}] frontend build failed (exit {1}); serving the dev server instead. See logs\frontend.build.err.log" -f (Get-Date -Format s), $code | Add-Content "$repo\logs\frontend.log"
  }
}

$viteArgs += "--host","127.0.0.1","--port","5173","--strictPort"
Start-Process -FilePath "node" -ArgumentList $viteArgs `
  -NoNewWindow -Wait `
  -RedirectStandardOutput "$repo\logs\frontend.out.log" `
  -RedirectStandardError  "$repo\logs\frontend.err.log"
