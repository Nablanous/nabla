param(
    [ValidateSet('backend', 'frontend')][string]$Component = 'backend',
    [int]$ApiPort = 8002,
    [int]$WebPort = 5175,
    [switch]$Mock,
    [switch]$RealKeyring
)

$ErrorActionPreference = 'Stop'
$previewRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$commonGit = git -C $previewRoot rev-parse --path-format=absolute --git-common-dir
if ($LASTEXITCODE -ne 0) { throw 'Cannot locate the repository dependencies.' }
$mainRoot = Split-Path $commonGit -Parent
$pythonExe = Join-Path $previewRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { $pythonExe = Join-Path $mainRoot '.venv\Scripts\python.exe' }

$env:NABLA_ROOT = $previewRoot
$env:NABLA_USAGE_HISTORY_ROOT = $mainRoot
$env:NABLA_API_BASE = "http://127.0.0.1:$ApiPort"
$env:NABLA_ALLOWED_ORIGINS = "http://localhost:$WebPort,http://127.0.0.1:$WebPort"
$env:NABLA_API_PROXY = "http://127.0.0.1:$ApiPort"
if ($Mock) {
    # 테스트 실행·세션은 매번 새 임시 저장소에 둔다. 소스와 의존성 경로는 유지한다.
    $mockRoot = Join-Path ([IO.Path]::GetTempPath()) ('nabla-preview-mock-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $mockRoot | Out-Null
    foreach ($seedDirectory in @('registry', 'structures')) {
        Copy-Item -LiteralPath (Join-Path $previewRoot $seedDirectory) -Destination $mockRoot -Recurse
    }
    $env:NABLA_ROOT = $mockRoot
    Remove-Item Env:NABLA_USAGE_HISTORY_ROOT -ErrorAction SilentlyContinue
    $env:NABLA_MOCK = '1'
    $env:NABLA_MOCK_DELAY = '0.4'
    # mock 실행은 이 PC 의 진짜 OS 키링(Credential Manager)에 쓰지 않는다 - 상세를 여는 스펙이 그 임시 뿌리 아래 에이전트 Nostr 신원(D589) · 앱 자격을 만들고,
    # 뿌리를 지운 뒤에도 키링에 남는다. app_secrets 는 이 백엔드를 거절해 "Secure storage is not available" 이 된다. 진짜 키링이 필요한 실행만 -RealKeyring 으로 켠다.
    if (-not $RealKeyring) { $env:PYTHON_KEYRING_BACKEND = 'keyring.backends.fail.Keyring' }
    Write-Host "Mock data root: $mockRoot"
} else {
    Remove-Item Env:NABLA_MOCK -ErrorAction SilentlyContinue
}

if ($Component -eq 'backend') {
    Set-Location -LiteralPath $previewRoot
    Write-Host ("Access token file: " + (Join-Path $env:NABLA_ROOT 'config\api-token'))
    Write-Host "Sign-in link: set NABLA_ROOT to that data root, then run nabla token --url --web http://localhost:$WebPort"
    & $pythonExe -m uvicorn backend.main:app --host 127.0.0.1 --port $ApiPort
} else {
    Set-Location -LiteralPath (Join-Path $previewRoot 'frontend')
    & node (Join-Path $previewRoot 'frontend\node_modules\vite\dist\vite\bin\vite.js') --host 127.0.0.1 --port $WebPort --strictPort
}
exit $LASTEXITCODE
