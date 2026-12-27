# nabla 리스너 - 사무실 LAN 모드 :5173 (LAN 주소 하나, HTTPS) 또는 tailnet 모드 127.0.0.1:5443 (평문, `tailscale serve` 뒤) - 파일럿 동안 **손으로 띄운다**(작업 스케줄러에 등록하지 않는다).
# 앱의 dev 서버(serve-frontend.ps1, 127.0.0.1:5173)와 백엔드(serve-backend.ps1, 127.0.0.1:8000)는 그대로 두고, 이 리스너는 앱의 빌드된 화면(frontend/dist - 데스크톱 앱과 같은 묶음, D510)만 내면서 `/api` 만 루프백 8000 으로
# 넘긴다(frontend/vite.lan.config.js).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\serve-lan.ps1      # Ctrl+C 로 끈다
#
# 켜는 스위치와 설정은 레포(또는 NABLA_ROOT)의 `.env` 에 둔다 - 환경에 이미 있는 값이 이긴다(serve-backend.ps1 와 같은 규칙). 한 번에 한 모드다(`NABLA_LAN_MODE`):
#   LAN 모드(없거나 `lan`, LP1): NABLA_LAN_LISTENER=1 · NABLA_LAN_BIND=<LAN IPv4> · NABLA_LAN_HOSTNAMES=<PC 이름>,… · NABLA_LAN_ORIGINS=https://<PC 이름>:5173 · NABLA_LAN_CERT=<경로> · NABLA_LAN_KEY=<경로>
#   tailnet 모드(`tailnet`, LP2 · D482): NABLA_LAN_LISTENER=1 · NABLA_LAN_MODE=tailnet · NABLA_PUBLIC_ORIGIN=https://<pc>.<tailnet>.ts.net - LAN 모드의 다섯 줄이 남아 있으면 섞인 설정으로 거절한다.
# 인증서가 없거나 바인드가 0.0.0.0 이거나 스위치가 정확히 1 이 아니거나 모드 · 공개 출처가 틀리면 설정 검사(frontend/lan/settings.js)가 시작을 거절한다. 이 스크립트는 vite 에 --host · --port · TLS 인자를
# 넘기지 않는다.
#
# ⚠️ 방화벽 · 인증서 설치는 이 스크립트가 하지 않는다 - PC 주인이 직접 한다(docs/guide/development.md 「Office LAN pilot」). 아래 점검은 읽기만 하고 아무것도 바꾸지 않는다.
# ⚠️ tailnet 설정도 이 스크립트가 바꾸지 않는다 - tailnet 모드는 `tailscale serve status --json` 을 읽기만 하고, 켜고 끄는 명령은 PC 주인이 직접 친다.
# ⚠️ 백엔드에 리스너의 출처를 알리려면 백엔드를 이 설정으로 다시 띄워야 한다(restart-services.ps1 -Only backend) - serve-backend.ps1 이 같은 줄을 읽어 NABLA_ALLOWED_ORIGINS 에 덧붙인다.
# ⚠️ `$ErrorActionPreference = "Stop"` 과 `*>>` 를 쓰지 않는다 - PowerShell 5.1 은 네이티브 명령의 stderr 를 ErrorRecord 로 감싸 vite 의 첫 경고에 스크립트가 죽는다(serve-backend.ps1 참조).
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location "$repo\frontend"
New-Item -ItemType Directory -Force -Path "$repo\logs" | Out-Null

function Write-LanLog($message) {
  $line = "[{0}] {1}" -f (Get-Date -Format s), $message
  Add-Content "$repo\logs\lan.log" $line
  Write-Host $line
}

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

if ((Get-EnvSetting "NABLA_LAN_LISTENER") -ne "1") {
  Write-LanLog "off: NABLA_LAN_LISTENER is not exactly 1 - nothing was started (see docs/guide/development.md, Office LAN pilot)"
  exit 1
}

# 의존성이 빠졌으면 무엇이 빠졌는지 남기고 끝낸다(serve-frontend.ps1 와 같은 점검).
$required = @("node_modules\vite\dist\vite\bin\vite.js", "node_modules\oxc-transform-react\package.json")
$missing = @($required | Where-Object { -not (Test-Path -LiteralPath "$repo\frontend\$_") })
if ($missing.Count -gt 0) {
  Write-LanLog ("cannot start: frontend dependencies are missing or incomplete ({0}). Run 'npm ci' in frontend." -f ($missing -join ", "))
  exit 1
}

# 설정을 이 프로세스의 환경으로 올린다 - vite.lan.config.js 가 환경에서 읽는다(검증도 거기서 한다). 값은 로그에 싣지 않는다.
# tailnet 모드에서도 LAN 모드의 다섯 줄을 올린다 - 남아 있으면 설정 검사가 섞인 설정으로 알아보고 거절하게.
foreach ($name in @("NABLA_LAN_LISTENER", "NABLA_LAN_MODE", "NABLA_PUBLIC_ORIGIN", "NABLA_LAN_BIND", "NABLA_LAN_HOSTNAMES", "NABLA_LAN_ORIGINS", "NABLA_LAN_CERT", "NABLA_LAN_KEY")) {
  $value = Get-EnvSetting $name
  # 인증서 · 키의 상대 경로는 데이터 폴더(NABLA_ROOT, 없으면 레포) 기준이다 - 설정 검사는 절대 경로만 받는다(작업 폴더가 frontend 라서).
  if ($value -and ($name -eq "NABLA_LAN_CERT" -or $name -eq "NABLA_LAN_KEY") -and -not [System.IO.Path]::IsPathRooted($value)) {
    $dataRoot = if ($env:NABLA_ROOT) { $env:NABLA_ROOT } else { $repo }
    $value = [System.IO.Path]::GetFullPath((Join-Path $dataRoot $value))
  }
  if ($null -ne $value) { Set-Item -Path "Env:$name" -Value $value }
}

. "$PSScriptRoot\log-append.ps1"
Save-PreviousRunLog "$repo\logs\lan.check.err.log"
Save-PreviousRunLog "$repo\logs\lan.out.log"
Save-PreviousRunLog "$repo\logs\lan.err.log"
Save-PreviousRunLog "$repo\logs\lan.build.out.log"
Save-PreviousRunLog "$repo\logs\lan.build.err.log"

# 0) 설정 검사 - 인증서가 없거나 바인드가 0.0.0.0 이거나 호스트 이름 · 출처 · 모드가 맞지 않으면 빌드 전에 이유 한 줄과 함께 거절한다(같은 검사를 설정 파일이 한 번 더 한다).
$check = Start-Process -FilePath "node" -ArgumentList "lan\check.mjs" -NoNewWindow -Wait -PassThru `
  -RedirectStandardError "$repo\logs\lan.check.err.log"
if ($check.ExitCode -ne 0) {
  $why = @(Get-Content -LiteralPath "$repo\logs\lan.check.err.log" -ErrorAction SilentlyContinue | Where-Object { $_ })
  Write-LanLog ("refused to start: {0}" -f $(if ($why.Count -gt 0) { $why[0] } else { "the LAN listener settings are not valid" }))
  exit 1
}
# 설정 검사를 지났으므로 NABLA_LAN_MODE 는 없거나 정확히 lan · tailnet 이고, tailnet 이면 NABLA_PUBLIC_ORIGIN 은 https://<pc>.<tailnet>.ts.net 꼴이다.
$tailnetMode = $env:NABLA_LAN_MODE -ceq "tailnet"

# 읽기 전용 점검 - 켜기 전에 PC 주인이 알아야 할 것만 말한다. 아무것도 바꾸지 않고, 실패해도(권한 · cmdlet 없음) 조용히 넘어간다.
# 방화벽 규칙은 이 리스너를 실제로 띄울 node.exe 의 것만, 필터(프로토콜 · 로컬 포트 · 프로필 · 상대 주소)까지 보고 5173 을 제한 없이 받아 주는 규칙에만 경고한다 -
# 안내서대로 TCP 5173 · Private · 사무실 서브넷으로 좁힌 규칙이나 다른 node.exe 의 규칙은 경고하지 않는다.
function Test-PortListCovers($list, [int]$port) {
  foreach ($item in @($list)) {
    foreach ($part in ([string]$item -split ",")) {
      $text = $part.Trim()
      if ($text -eq "Any") { return $true }
      $low = 0
      $high = 0
      $ends = $text -split "-"
      if ($ends.Count -eq 1 -and [int]::TryParse($ends[0], [ref]$low)) {
        if ($low -eq $port) { return $true }
      } elseif ($ends.Count -eq 2 -and [int]::TryParse($ends[0], [ref]$low) -and [int]::TryParse($ends[1], [ref]$high)) {
        if ($low -le $port -and $port -le $high) { return $true }
      }
    }
  }
  return $false
}

function Test-OpenListenerRule($rule, $portFilter, $addressFilter, $profileName, [int]$listenPort) {
  if ($rule.Enabled -ne "True" -or $rule.Direction -ne "Inbound" -or $rule.Action -ne "Allow") { return $false }
  if (@("Any", "TCP", "6") -notcontains [string]$portFilter.Protocol) { return $false }
  if (-not (Test-PortListCovers $portFilter.LocalPort $listenPort)) { return $false }
  $ruleProfile = [string]$rule.Profile
  if ($profileName -and $ruleProfile -notmatch "Any" -and $ruleProfile -notmatch $profileName) { return $false }
  return (@($addressFilter.RemoteAddress | ForEach-Object { [string]$_ }) -contains "Any")
}

function Get-FirewallProfileName($category) {
  if ([string]$category -eq "DomainAuthenticated") { return "Domain" }
  return [string]$category
}

function Test-ProgramIs($program, [string]$path) {
  if (-not $program) { return $false }
  return ([Environment]::ExpandEnvironmentVariables([string]$program) -ieq $path)
}

# 이 리스너를 띄울 node.exe - PATH 의 첫 `node` (아래의 빌드 · 리스너가 이 node 로 Vite 를 띄운다)
function Get-NodePath {
  return (Get-Command node -ErrorAction Stop | Select-Object -First 1).Source
}

# 켜기 전에 말할 문장들(없으면 빈 배열). 점검마다 따로 실패해도(권한 · cmdlet 없음) 그 점검만 조용히 넘어간다.
# 시험(tests/governance/test_lan_listener_config.py)이 cmdlet 을 가짜 함수로 바꿔 이 함수를 통째로 돌린다 - 실제 방화벽을 건드리지 않는다.
function Get-LanAdvice([string]$bind, [int]$listenPort) {
  $advice = @()
  $profileName = $null
  try {
    $address = Get-NetIPAddress -IPAddress $bind -ErrorAction Stop
    $network = Get-NetConnectionProfile -InterfaceIndex $address.InterfaceIndex -ErrorAction Stop
    $profileName = Get-FirewallProfileName $network.NetworkCategory
    if ($network.NetworkCategory -ne "Private") {
      $advice += ("warning: the network of {0} is '{1}', not Private. Do not open port {2} to the office until it is Private (docs: firewall step 1)." -f $bind, $network.NetworkCategory, $listenPort)
    }
  } catch { }
  try {
    $nodePath = Get-NodePath
    $nodeFilters = @(Get-NetFirewallApplicationFilter -ErrorAction Stop | Where-Object { Test-ProgramIs $_.Program $nodePath })
    $openRules = @()
    foreach ($rule in @($nodeFilters | Get-NetFirewallRule -ErrorAction Stop)) {
      if (Test-OpenListenerRule $rule ($rule | Get-NetFirewallPortFilter) ($rule | Get-NetFirewallAddressFilter) $profileName $listenPort) { $openRules += $rule }
    }
    if ($openRules.Count -gt 0) {
      $advice += ("warning: the enabled inbound allow rule '{0}' (profile {1}) for {2} covers TCP port {3} from any address, so this listener is reachable from every network that rule covers as soon as it starts. Narrow or disable it (docs: firewall step 3)." -f $openRules[0].DisplayName, $openRules[0].Profile, $nodePath, $listenPort)
    }
  } catch { }
  return $advice
}

# ── tailnet 모드의 읽기 전용 점검(LP2, D482) ──────────────────────────────────────────────────────────────────────────
# `tailscale serve status --json` 을 한 번 읽기만 한다 - 레포의 어떤 코드도 tailnet 설정을 바꾸지 않는다(tests/governance/test_lan_listener_config.py 가 레포 전체를 훑어 잰다).
# 읽은 것은 Tailscale 의 serve 설정(`ipn.ServeConfig` - 배경 설정과, 창에서 `--bg` 없이 돌고 있는 명령의 전경 설정 `Foreground`)이다. Funnel 이 켜진 자리(`AllowFunnel`)가 어디든 하나라도
# 있으면 시작을 거절한다. 이 리스너를 가리키는 https:443 처리기가 없거나, 그 밖의 처리기(예: 옛 :5173 -> 127.0.0.1:5173)가 있으면 경고하고 PC 주인이 칠 명령을 보여 준다.
# 읽지 못하면(tailscale 없음 · 오류 · 응답 없음 · JSON 아님) 경고하고 계속한다 - Funnel 을 거쳐 온 요청은 리스너가 요청째 거절한다(tailscaled 가 붙이는 Funnel 표지 머리).
# 명령은 한 줄에 하나씩, 줄 끝에 따로 낸다 - 스크립트의 Funnel 명령 줄은 정해진 꼴만 쓸 수 있고 설정을 통째로 지우는 명령은 안내하지 않는다(tests/governance/test_mcp_remote_exposure.py).
# 시험이 `Get-TailscalePath` 를 가짜 명령으로 바꿔 이 점검을 통째로 돌린다 - 실제 tailnet 은 읽지도 바꾸지도 않는다.
function Get-TailnetServeCommand {
  return "tailscale serve --bg --https=443 http://127.0.0.1:5443"
}

# 이 PC 의 tailscale CLI - PATH 의 첫 실행 파일, 없으면 Program Files 의 기본 설치 자리. 없으면 $null.
function Get-TailscalePath {
  $found = Get-Command tailscale -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($found -and $found.Source) { return $found.Source }
  foreach ($root in @($env:ProgramW6432, $env:ProgramFiles)) {
    if (-not $root) { continue }
    $installed = Join-Path $root "Tailscale\tailscale.exe"
    if (Test-Path -LiteralPath $installed -PathType Leaf) { return $installed }
  }
  return $null
}

# 프로세스 시작만 나눈다 - 시간 상한 시험은 이 자리에 가짜 프로세스를 넣어 OS 의 시작 속도와 무관하게 대기 · 종료를 잰다.
function Start-TailscaleStatusProcess($info) {
  return [System.Diagnostics.Process]::Start($info)
}

# 읽기 인자 셋(serve status --json)으로 한 번 돌려 표준 출력을 받는다 - @{ ok = $true; text } 또는 @{ ok = $false; why }. 기다림에 상한을 두고(기본 20초) 넘기면 그 프로세스만 끝낸다.
function Read-TailscaleServeStatus([string]$tailscale) {
  $timeout = if ($script:TailscaleStatusTimeoutMs) { [int]$script:TailscaleStatusTimeoutMs } else { 20000 }
  $info = New-Object System.Diagnostics.ProcessStartInfo
  $info.FileName = $tailscale
  $info.Arguments = "serve status --json"
  $info.UseShellExecute = $false
  $info.CreateNoWindow = $true
  $info.RedirectStandardOutput = $true
  $info.RedirectStandardError = $true
  $info.StandardOutputEncoding = New-Object System.Text.UTF8Encoding $false
  try {
    $process = Start-TailscaleStatusProcess $info
  } catch {
    return @{ ok = $false; why = "tailscale could not be started" }
  }
  $stdout = $process.StandardOutput.ReadToEndAsync()
  $null = $process.StandardError.ReadToEndAsync()
  if (-not $process.WaitForExit($timeout)) {
    try { $process.Kill() } catch { }
    $seconds = ([math]::Round($timeout / 1000, 1)).ToString([System.Globalization.CultureInfo]::InvariantCulture)     # Culture-independent decimal formatting, for example 1.5.
    return @{ ok = $false; why = ("tailscale did not answer within {0} seconds" -f $seconds) }
  }
  $process.WaitForExit()
  if ($process.ExitCode -ne 0) { return @{ ok = $false; why = ("tailscale ended with exit code {0}; is Tailscale running?" -f $process.ExitCode) } }
  return @{ ok = $true; text = $stdout.Result }
}

# 설정에서 읽은 글자(이름 · 경로 · 대상)를 로그 한 줄에 실을 꼴로 - 출력 가능한 ASCII 만 남기고(나머지는 ?) 120자에서 자른다. 줄바꿈 · 제어 문자가 로그 줄을 쪼개지 못하게.
function Format-ServeText($value) {
  $text = [regex]::Replace([string]$value, '[^\x20-\x7e]', '?')
  if ($text.Length -gt 120) { $text = $text.Substring(0, 117) + "..." }
  return $text
}

# 다른 처리기의 URL 은 scheme · host · port 만 쓴다. userinfo · 경로 · query · fragment 는 비밀을 담을 수 있고, 해석 못 한 값은 통째로 버린다.
function Format-ServeProxy([string]$value) {
  $uri = $null
  if (-not [Uri]::TryCreate($value, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -notin @("http", "https") -or -not $uri.Host) {
    return "a proxy target (address omitted)"
  }
  $port = if ($uri.IsDefaultPort) { "" } else { ":{0}" -f $uri.Port }
  return (Format-ServeText ("{0}://{1}{2}" -f $uri.Scheme, $uri.Host, $port))
}

# ConvertFrom-Json 이 낸 객체의 칸들(Name · Value) - Go 의 맵을 객체로 읽으므로 칸 이름이 곧 열쇠다. 객체가 아니면 빈 목록.
function Get-JsonEntries($object) {
  if ($object -isnot [System.Management.Automation.PSCustomObject]) { return @() }
  return @($object.PSObject.Properties | ForEach-Object { [pscustomobject]@{ Name = [string]$_.Name; Value = $_.Value } })
}

# 처리기 하나를 끄는 명령 - 켤 때의 플래그 + off(Tailscale KB 1242). 포트 · 경로가 안전한 꼴이 아니면 $null(명령을 지어 보이지 않는다).
function Get-ServeOffCommand([string]$scheme, [string]$port, [string]$mount) {
  if ($port -notmatch '^\d{1,5}\z') { return $null }
  $flags = "--{0}={1}" -f $scheme, $port
  if ($mount -ne "/") {
    if ($mount -notmatch '^/[A-Za-z0-9._~/-]*\z') { return $null }
    $flags += " --set-path=$mount"
  }
  return "tailscale serve $flags off"
}

# 설정을 읽지 못했을 때 - 시작은 막지 않고 PC 주인이 직접 볼 것을 말한다.
function Get-UncheckedAdvice([string]$why, [string]$publicHost) {
  $lines = @()
  $lines += ("warning: the Tailscale serve settings were not checked ({0}). Check them yourself before colleagues connect. Funnel must be off:" -f $why)
  $lines += "  tailscale funnel status"
  $lines += ("and https://{0} must be served by this listener; if it is not, run this once:" -f $publicHost)
  $lines += ("  " + (Get-TailnetServeCommand))
  return $lines
}

# 읽은 serve 설정(JSON 글) -> @{ refuse = <시작을 막는 문장들>; advice = <경고 문장들> }. 순수 함수다 - 시험이 여러 설정을 그대로 먹인다.
function Get-TailnetServeVerdict([string]$json, [string]$publicHost) {
  $target = "http://127.0.0.1:5443"
  $unreadable = "its output was not the JSON this check reads"
  try {
    if (-not $json.Trim()) { throw "empty" }
    $config = $json | ConvertFrom-Json -ErrorAction Stop
  } catch {
    return @{ refuse = @(); advice = @(Get-UncheckedAdvice $unreadable $publicHost) }
  }
  if ($null -ne $config -and $config -isnot [System.Management.Automation.PSCustomObject]) {
    return @{ refuse = @(); advice = @(Get-UncheckedAdvice $unreadable $publicHost) }
  }
  # 배경 설정과 전경 설정들(안쪽까지 네 겹) - Tailscale 의 `ServeConfig.IsFunnelOn` 이 보는 범위다.
  $configs = New-Object System.Collections.ArrayList
  [void]$configs.Add(@{ config = $config; foreground = $false; depth = 0 })
  for ($at = 0; $at -lt $configs.Count; $at++) {
    if ($configs[$at].depth -ge 4) { continue }
    foreach ($entry in @(Get-JsonEntries $configs[$at].config.Foreground)) {
      [void]$configs.Add(@{ config = $entry.Value; foreground = $true; depth = $configs[$at].depth + 1 })
    }
  }
  $funnel = @()
  $ours = @()
  $elsewhere = @()
  $others = @()
  foreach ($item in $configs) {
    $part = $item.config
    foreach ($entry in @(Get-JsonEntries $part.AllowFunnel)) {
      if ($entry.Value -isnot [bool] -or $entry.Value) { $funnel += @{ where = (Format-ServeText $entry.Name); foreground = $item.foreground } }     # 참 · 거짓이 아닌 낯선 값도 켜진 것으로 본다(닫히는 쪽)
    }
    $tcp = @{}
    foreach ($entry in @(Get-JsonEntries $part.TCP)) {
      $tcp[$entry.Name] = $entry.Value
      $forward = [string]$entry.Value.TCPForward
      if ($forward) {
        $flag = if ([string]$entry.Value.TerminateTLS) { "tls-terminated-tcp" } else { "tcp" }
        $others += @{ what = ("TCP port {0} -> {1}" -f (Format-ServeText $entry.Name), (Format-ServeText $forward)); off = (Get-ServeOffCommand $flag $entry.Name "/"); foreground = $item.foreground }
      }
    }
    foreach ($entry in @(Get-JsonEntries $part.Web)) {
      $hostPort = $entry.Name
      $cut = $hostPort.LastIndexOf(":")
      $name = if ($cut -gt 0) { $hostPort.Substring(0, $cut) } else { $hostPort }
      $port = if ($cut -gt 0) { $hostPort.Substring($cut + 1) } else { "" }
      $portHandler = $tcp[$port]
      $https = $null -ne $portHandler -and $portHandler.HTTPS -eq $true
      $scheme = if (-not $https -and $null -ne $portHandler -and $portHandler.HTTP -eq $true) { "http" } else { "https" }
      foreach ($mount in @(Get-JsonEntries $entry.Value.Handlers)) {
        $handler = $mount.Value
        $proxy = [string]$handler.Proxy
        if ($https -and $port -eq "443" -and $mount.Name -eq "/" -and ($proxy -eq $target -or $proxy -eq "$target/")) {
          if ($name -ieq $publicHost) {
            $ours += @{ foreground = $item.foreground; appCaps = ($null -ne $handler.AcceptAppCaps -and @($handler.AcceptAppCaps).Count -gt 0) }
          } else {
            $elsewhere += (Format-ServeText $name)
          }
          continue
        }
        $what = if ($proxy) { Format-ServeProxy $proxy } elseif ($handler.Path) { "files on this computer" } elseif ($handler.Text) { "a fixed text" } elseif ($handler.Redirect) { "a redirect" } else { "a handler" }
        $where = "{0}://{1}{2}" -f $scheme, (Format-ServeText $hostPort), (Format-ServeText $mount.Name)
        $others += @{ what = ("{0} -> {1}" -f $where, $what); off = (Get-ServeOffCommand $scheme $port $mount.Name); foreground = $item.foreground }
      }
    }
    foreach ($entry in @(Get-JsonEntries $part.Services)) {
      $others += @{ what = ("the Tailscale Service {0}" -f (Format-ServeText $entry.Name)); off = $null; foreground = $item.foreground }
    }
  }

  $refuse = @()
  $advice = @()
  if ($funnel.Count -gt 0) {
    # Funnel 이 받는 포트는 443 · 8443 · 10000 셋뿐이다(Tailscale KB 1311) - 셋은 끄는 명령을 글자 그대로 보이고, 그 밖의 값은 문장으로만 말한다.
    $listed = @($funnel | ForEach-Object { $_.where } | Sort-Object -Unique)
    $ports = @($funnel | Where-Object { -not $_.foreground } | ForEach-Object { ($_.where -split ":")[-1] } | Sort-Object -Unique)
    $refuse += ("refused to start: Funnel is on in Tailscale ({0}). This listener is for your tailnet only, and Funnel publishes a port to the whole internet." -f ($listed -join ", "))
    if (@($funnel | Where-Object { $_.foreground }).Count -gt 0) {
      $refuse += "Funnel started by a command in another window stops when that command stops."
    }
    $offs = @()
    if ($ports -contains "443") {
      $offs += "  tailscale funnel --https=443 off"
    }
    if ($ports -contains "8443") {
      $offs += "  tailscale funnel --https=8443 off"
    }
    if ($ports -contains "10000") {
      $offs += "  tailscale funnel --https=10000 off"
    }
    if ($offs.Count -gt 0) {
      $refuse += "Turn Funnel off with the same flags you used to turn it on, followed by off:"
      $refuse += $offs
    }
    if (@($ports | Where-Object { @("443", "8443", "10000") -notcontains $_ }).Count -gt 0) {
      $refuse += "For any other port listed, use the flags you used to turn it on, followed by off."
    }
    if ($ports -contains "8443" -or $ports -contains "10000") {
      $refuse += "Funnel on 8443 or 10000 is usually the remote MCP gateway (nabla mcp serve-remote); turning it off stops that gateway until you turn it on again."
    }
    if ($ports -contains "443") {
      $refuse += "Then serve this listener on port 443 for your tailnet only:"
      $refuse += ("  " + (Get-TailnetServeCommand))
    }
    $refuse += "Check that nothing is left before you start this listener again:"
    $refuse += "  tailscale funnel status"
  }
  if ($ours.Count -eq 0) {
    if ($elsewhere.Count -gt 0) {
      $named = @($elsewhere | Sort-Object -Unique | ForEach-Object { "https://$_" }) -join ", "
      $advice += ("warning: Tailscale sends {0} to this listener, but NABLA_PUBLIC_ORIGIN is https://{1} and the listener answers only that name. Set NABLA_PUBLIC_ORIGIN to the address Tailscale serves, then restart the server and this listener." -f $named, $publicHost)
    } else {
      $advice += ("warning: no Tailscale serve handler sends https://{0} to this listener yet, so colleagues cannot reach it. Run this once on this computer (it stays on after a restart):" -f $publicHost)
      $advice += ("  " + (Get-TailnetServeCommand))
    }
  } else {
    if (@($ours | Where-Object { -not $_.foreground }).Count -eq 0) {
      $advice += "note: the handler that sends this listener its requests runs in the foreground of another window and stops with that command. To keep it on, run:"
      $advice += ("  " + (Get-TailnetServeCommand))
    }
    if (@($ours | Where-Object { $_.appCaps }).Count -gt 0) {
      $advice += "warning: the handler for this listener forwards Tailscale app capabilities, and the listener refuses those requests. Turn it on again without them:"
      $advice += ("  " + (Get-TailnetServeCommand))
    }
  }
  foreach ($other in $others) {
    $why = if ($other.what -match '127\.0\.0\.1:(?:5173|8000)(?:/|$)') { " That reaches Nabla's dev server or backend without this listener's checks." } else { "" }
    if ($other.foreground) {
      $advice += ("warning: a command running in another window also serves {0}.{1} It stops when that command stops." -f $other.what, $why)
    } elseif ($other.off) {
      $advice += ("warning: Tailscale also serves {0}.{1} If you no longer need it, turn it off:" -f $other.what, $why)
      $advice += ("  " + $other.off)
    } else {
      $advice += ("warning: Tailscale also serves {0}.{1} If you no longer need it, turn it off with the flags you used to turn it on, followed by off." -f $other.what, $why)
    }
  }
  return @{ refuse = $refuse; advice = $advice }
}

# tailnet 모드의 점검 전체 - CLI 찾기 -> 읽기 -> 판정. 시험이 `Get-TailscalePath` 만 가짜로 바꿔 통째로 돈다.
function Get-TailnetAdvice([string]$publicHost) {
  $tailscale = Get-TailscalePath
  if (-not $tailscale) { return @{ refuse = @(); advice = @(Get-UncheckedAdvice "tailscale was not found on this computer" $publicHost) } }
  $status = Read-TailscaleServeStatus $tailscale
  if (-not $status.ok) { return @{ refuse = @(); advice = @(Get-UncheckedAdvice $status.why $publicHost) } }
  return (Get-TailnetServeVerdict $status.text $publicHost)
}

if ($tailnetMode) {
  # 방화벽 점검은 이 모드에서 하지 않는다 - 리스너는 루프백(127.0.0.1:5443)이라 LAN 포트가 없다.
  $publicHost = $env:NABLA_PUBLIC_ORIGIN.Trim().TrimEnd("/").ToLowerInvariant() -replace '^https://', ''
  $verdict = Get-TailnetAdvice $publicHost
  $refusal = @($verdict.refuse | Where-Object { $_ })
  foreach ($line in $refusal) { Write-LanLog $line }
  foreach ($line in @($verdict.advice | Where-Object { $_ })) { Write-LanLog $line }
  if ($refusal.Count -gt 0) { exit 1 }
} else {
  foreach ($line in @(Get-LanAdvice $env:NABLA_LAN_BIND 5173)) { Write-LanLog $line }
}

# 1) 빌드된 화면 - dev 서버가 아니라 이것만 리스너가 낸다. 리스너만의 빌드는 없다: 앱의 설정(vite.config.js)으로 데스크톱 앱이 싣는 것과 같은 frontend\dist 를
#    짓고 리스너는 그것을 낸다(D510 - 다른 기기의 owner 가 보는 화면은 이 PC 의 앱과 같은 묶음이다).
Write-LanLog "building the screen into frontend\dist (the same app build the desktop ships) ..."
$build = Start-Process -FilePath (Get-NodePath) `
  -ArgumentList "node_modules\vite\dist\vite\bin\vite.js", "build" `
  -NoNewWindow -Wait -PassThru `
  -RedirectStandardOutput "$repo\logs\lan.build.out.log" `
  -RedirectStandardError "$repo\logs\lan.build.err.log"
if ($build.ExitCode -ne 0) {
  Write-LanLog "build failed (exit code $($build.ExitCode)); see logs\lan.build.err.log"
  exit 1
}

# 2) 리스너. 바인드 · 포트 · TLS 는 설정이 정한다(LAN 모드 5173 의 HTTPS, tailnet 모드 127.0.0.1:5443 의 평문 - 둘 다 strictPort) - 설정이 틀리면 설정 검사가 던져 서버가 뜨지 않는다.
if ($tailnetMode) {
  Write-LanLog ("starting the tailnet listener on http://127.0.0.1:5443 for https://{0} (logs: logs\lan.out.log, logs\lan.err.log). Ctrl+C stops it." -f $publicHost)
} else {
  Write-LanLog ("starting the LAN listener on https://{0}:5173 (logs: logs\lan.out.log, logs\lan.err.log). Ctrl+C stops it." -f $env:NABLA_LAN_BIND)
}
$listener = Start-Process -FilePath (Get-NodePath) `
  -ArgumentList "node_modules\vite\dist\vite\bin\vite.js", "preview", "--config", "vite.lan.config.js" `
  -NoNewWindow -Wait -PassThru `
  -RedirectStandardOutput "$repo\logs\lan.out.log" `
  -RedirectStandardError "$repo\logs\lan.err.log"
if ($listener.ExitCode -ne 0) {
  Write-LanLog "the listener stopped with exit code $($listener.ExitCode); see logs\lan.err.log (a refusal to start says why in its first lines)"
  exit 1
}
Write-LanLog "the listener stopped"
