# 채팅 엔진 띄우개 둘(`serve-engine.ps1` 상주판 · `serve-engine-dev.ps1` 개발판)이 dot-source 하는 막이 셋 - 자식 환경의 빼기 규칙, 기록의 가리기, 라이브 설치본 경로 검사.
# 한 곳에 둔 까닭: 두 스크립트가 같은 규칙을 따로 들고 있다가 개발판만 `NODE_OPTIONS` 를 빼지 않는 식으로 갈라졌다(#663 교차 검토 R1).
# PowerShell 5.1 이다.

# ── 자식 환경 ───────────────────────────────────────────────────────────
# 자식이 물려받지 않는 이름(대소문자 없이). 이름을 하나씩 적는 목록은 새 도구 · 새 토큰이 생길 때마다 뒤처지므로(실제로 CLAUDE_CODE_MESSAGING_TOKEN ·
# ANTHROPIC_AUTH_TOKEN · ORCA_AGENT_LAUNCH_TOKEN 이 엔진에 갔다 - R1) 이 PC 의 도구들이 자격 · 세션 표지에 쓰는 **꼴**로 뺀다.
#   앞: NABLA_ · T3CODE_ · NABLAENGINE_(상주 · 라이브 설치본 · 엔진의 값), CLAUDE_ · ANTHROPIC_(띄운 에이전트 세션의 표지 · 자격), ORCA_(Orca 창의 훅 · 실행 토큰),
#       OP_SESSION_(1Password CLI 가 연 금고 세션)
#   뒤: _KEY · _TOKEN · _SECRET · _CREDENTIALS(흔한 자격 꼴 - `*_API_KEY` 는 `_KEY` 에 든다), PASSWORD(밑줄 없이 - `PGPASSWORD` 도), _PWD(`MYSQL_PWD`),
#       _PAT(`GITHUB_PAT` 같은 개인 접근 토큰), _AUTHTOKEN · _AUTH(npm 의 `npm_config__authToken` · `npm_config__auth`), _DSN(`SENTRY_DSN` - 사용자 정보에
#       열쇠를 싣는다), _CONNECTION_STRING(`AZURE_STORAGE_CONNECTION_STRING` 의 `AccountKey=`)
#   이름: CLAUDECODE · AI_AGENT(세션 표지), VITE_HTTP_URL · VITE_WS_URL(라이브 설치본의 출처), NODE_OPTIONS(사람이 둔 `--inspect` 로 이 PC 의 어떤
#       프로세스든 엔진에 붙어 비용 문을 건너뛴다), ELECTRON_RUN_AS_NODE, PWD · OLDPWD(띄운 셸의 폴더), DATABASE_URL, BW_SESSION(Bitwarden CLI 의 세션),
#       SSH_AUTH_SOCK · GPG_AGENT_INFO(ssh-agent · gpg-agent 의 열쇠를 쓰게 하는 소켓), DOCKER_AUTH_CONFIG(레지스트리 자격), GIT_CONFIG_PARAMETERS(`git -c` 가
#       싣는 설정 - `http.extraheader` 의 bearer 토큰일 수 있다)
#   값: 이름이 _URL · _URI 로 끝나고 값이 사용자 정보를 실은 주소(`scheme://user:pass@host`)면 뺀다(`REDIS_URL` 등의 비밀번호). 값을 감싼 따옴표(Windows 의
#       `set NAME="..."` 실수)는 벗기고 잰다
# 데스크톱 감독(`backend/chat_engine_supervisor.py` 의 STRIPPED_*)과 같은 규칙이다 - `tests/surface/test_chat_engine_supervisor.py` 가 같은 이름 · 값들에 두 구현을 돌려 맞댄다.
# 자격이 아닌 사람의 설정(PATH · CODEX_HOME 등)은 그대로 간다. 프록시(HTTP_PROXY · HTTPS_PROXY · ALL_PROXY)도 사용자 정보를 실었어도 둔다 - 엔진과 그 에이전트가
# 바깥에 닿는 길이라 빼면 프록시 뒤의 PC 에서 엔진이 아무것도 부르지 못한다(D659 2 「환경」이 이 한계를 적는다). 꼴에 걸려도 두는 이름은 둘이다 -
# CLAUDE_CODE_GIT_BASH_PATH(Windows 의 claude 가 Git Bash 를 찾는 사람의 설정)와 CLAUDE_CONFIG_DIR(기본 계정의 폴더 - 빼면 Agent Hub 는 그 폴더의 계정을,
# Chat 은 ~/.claude 의 다른 계정을 쓴다). 둘 다 자격이 아닌 경로이고 `cli_common.clean_env()` 도 둔다.
# Git 의 실행 중 설정은 두 꼴로 온다 - `GIT_CONFIG_PARAMETERS` 와 번호 붙은 `GIT_CONFIG_COUNT` · `GIT_CONFIG_KEY_<n>` · `GIT_CONFIG_VALUE_<n>`. 물려받은
# `http.extraHeader` 가 부모의 인증 머리를 엔진에 싣는다(#663 재검토 R6-A A3) - 한 가족으로 모두 뺀다(앞 꼴 둘 · 이름 둘)
$EngineEnvPrefixes = @('NABLA_', 'T3CODE_', 'NABLAENGINE_', 'CLAUDE_', 'ANTHROPIC_', 'ORCA_', 'OP_SESSION_', 'GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_')
$EngineEnvSuffixes = @('_KEY', '_TOKEN', '_SECRET', 'PASSWORD', '_CREDENTIALS', '_PWD', '_PAT', '_AUTHTOKEN', '_AUTH', '_DSN', '_CONNECTION_STRING')
$EngineEnvNames = @('CLAUDECODE', 'AI_AGENT', 'VITE_HTTP_URL', 'VITE_WS_URL', 'NODE_OPTIONS', 'ELECTRON_RUN_AS_NODE', 'PWD', 'OLDPWD',
                    'DATABASE_URL', 'BW_SESSION', 'SSH_AUTH_SOCK', 'GPG_AGENT_INFO', 'DOCKER_AUTH_CONFIG', 'GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT')
$EngineEnvUrlSuffixes = @('_URL', '_URI')
$EngineEnvUserinfoUrl = '^[A-Za-z][A-Za-z0-9+.\-]*://[^/?#@\s]*@'
$EngineEnvKept = @('CLAUDE_CODE_GIT_BASH_PATH', 'CLAUDE_CONFIG_DIR')
function Test-Stripped([string]$name, [string]$value = '') {
    if ($EngineEnvKept -contains $name) { return $false }
    foreach ($p in $EngineEnvPrefixes) { if ($name.StartsWith($p, [StringComparison]::OrdinalIgnoreCase)) { return $true } }
    foreach ($s in $EngineEnvSuffixes) { if ($name.EndsWith($s, [StringComparison]::OrdinalIgnoreCase)) { return $true } }
    if ($EngineEnvNames -contains $name) { return $true }
    if (-not $value) { return $false }
    foreach ($s in $EngineEnvUrlSuffixes) {
        # 공백 · 감싼 따옴표를 벗긴 뒤 잰다 - 감독의 `value.strip().strip("\"'").strip()` 과 같다
        if ($name.EndsWith($s, [StringComparison]::OrdinalIgnoreCase)) { return [regex]::IsMatch($value.Trim().Trim([char[]]@([char]'"', [char]"'")).Trim(), $EngineEnvUserinfoUrl) }
    }
    return $false
}
# 찍기(dry run)가 보이는 영어 문장 - 위 목록에서 짓는다(목록과 문장이 갈라지지 않게). $who 는 문장의 주어다
function Format-StrippedRule([string]$who) {
    $join = { param($items) $list = @($items); if ($list.Count -lt 2) { return ($list -join '') } (($list[0..($list.Count - 2)]) -join ', ') + ' and ' + $list[-1] }
    $or = { param($items) $list = @($items); (($list[0..($list.Count - 2)]) -join ', ') + ' or ' + $list[-1] }
    return ("$who without the inherited {0} variables, any name ending in {1}, a value of a name ending in {2} that carries a user name or password " +
            '(scheme://user:pass@host), and {3}. {4} (where Claude Code finds Git Bash and its account folder) are passed on.') -f (& $join @($EngineEnvPrefixes | ForEach-Object { "$_*" })),
           (& $or $EngineEnvSuffixes), (& $or $EngineEnvUrlSuffixes), (& $join $EngineEnvNames), (& $join $EngineEnvKept)
}
# 띄울 프로세스의 환경에서 그 이름들을 걷는다 - 그 뒤에 부른 쪽이 자기 이름(엔진의 넷 · 키링 봉인 등)을 얹는다
function Remove-StrippedEnv($psi) {
    foreach ($name in @($psi.EnvironmentVariables.Keys)) {
        if (Test-Stripped $name ([string]$psi.EnvironmentVariables[$name])) { $psi.EnvironmentVariables.Remove($name) }
    }
}

# ── 기록의 가리기 ───────────────────────────────────────────────────────
# 엔진이 찍을 수 있는 한 번 쓰는 짝짓기 자격 - 토큰 줄 · 그 값이 든 줄(짝짓기 주소 · 앱 링크) · `token=` 값 · QR 줄(블록 글자뿐인 줄)을 가린다. 띄우개 둘이
# 파일에 쓰는 모든 출력이 이것을 거친다(상주판의 engine.out.log · engine.err.log · serve-engine.log, 개발판의 engine-dev-*.log - `engine-log-filter.ps1`).
# 데스크톱 감독의 가리개(`chat_engine_supervisor.Redactor`)와 같은 규칙이다 - `tests/surface/test_chat_engine_supervisor.py` 가 같은 줄에 두 구현을 돌린다.
# 한 실행 안에서 본 토큰 값은 기억해 뒤의 줄(다른 출력의 줄도)에서 다시 가린다.
# 줄을 먼저 고른다(#663 재검토 R6-A A4): ANSI 이스케이프(색 · 커서 - `cli_common.ANSI_RE` 와 같은 ECMA-48 꼴)를 벗기고, 이름표(`token:` · `pairing url:` · `app link:`)는
# 줄 머리가 아니어도 알아본다 - 시각 · 수준 · 띄우개의 맥락(`nabla engine setup failed: `)이 앞에 붙은 줄도 이름표 뒤를 가린다. 이름표 앞은 글자 · 숫자가 아니어야 한다
# (`mytoken:` 은 아니다). 기억하는 값은 줄 머리의 `token:` 값(예전 규칙 그대로, 길이와 상관없이)과 줄 가운데의 `token:` 값 가운데 8자 이상인 것이다 - 가운데의
# 짧은 값(`token: ok`)까지 기억하면 뒤의 모든 줄에서 그 글자가 지워진다. 그 줄 자신은 길이와 상관없이 가린다
$ansiEscape = '\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])'
$qrRow = '^[\s\u2580\u2584\u2588]*[\u2580\u2584\u2588][\s\u2580\u2584\u2588]*$'
$secretLabel = '(?i)(^|[^A-Za-z0-9])((?:token|pairing ?url|app link)\s*:\s*)\S.*$'
$tokenLabel = '(?i)(^|[^A-Za-z0-9])token\s*:\s*(\S+)'
$seenSecrets = New-Object 'System.Collections.Generic.List[string]'
function Hide-Credential([string]$line) {
    $line = $line -replace $ansiEscape, ''
    if ($line -match $qrRow) { return $null }
    # 줄의 모든 `token:` 이름표를 본다(R7-A F5) - 앞의 짧은 진단 이름표가 뒤의 짝짓기 알림을 가리지 않게. 짧은 값의 규칙은 이름표마다 따로 선다
    $atStart = $line -match '(?i)^\s*token\s*:'
    $index = 0
    foreach ($found in [regex]::Matches($line, $tokenLabel)) {
        $value = $found.Groups[2].Value
        if ((($index -eq 0 -and $atStart) -or $value.Length -ge 8) -and -not $seenSecrets.Contains($value)) { $seenSecrets.Add($value) }
        $index++
    }
    foreach ($value in $seenSecrets) { $line = $line.Replace($value, '<hidden>') }
    $line = $line -replace $secretLabel, '$1$2<hidden>'
    return ($line -replace '(?i)([#?&]token=)[^&\s"''<>]+', '$1<hidden>')
}
# 시작 묶음 - 띄우개는 엔진이 막 뜬 뒤의 줄을 이 수(또는 이 초)까지 쥐었다가 한꺼번에 쓴다. 쓰기 전에 묶음의 모든 줄에서 토큰을 먼저 알아보므로(`Find-Credential`)
# 이름표 줄보다 먼저 온 같은 값(다른 출력의 줄 포함)도 가린다(#663 재검토 R6-A A4). 묶음 뒤의 줄은 오는 대로 쓴다
$StartupBlockLines = 200
$StartupBlockSeconds = 10
function Find-Credential([string[]]$lines) { foreach ($line in $lines) { $null = Hide-Credential $line } }

# ── 라이브 설치본 경로 ──────────────────────────────────────────────────
function Test-Inside([string]$path, [string]$root) {
    $p = [IO.Path]::GetFullPath($path).TrimEnd('\'); $r = [IO.Path]::GetFullPath($root).TrimEnd('\')
    return ($p -ieq $r) -or $p.StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)
}
# 한 경로가 실제로 가는 자리는 운영체제에게 묻는다(GetFinalPathNameByHandle) - 마지막 칸만 보면 부모 폴더의 junction · 심볼릭 링크, subst 드라이브,
# 8.3 짧은 이름(`T3~1`)이 라이브 설치본을 다른 글자로 가리켜 지나간다(R1).
if (-not ('NablaEngineGuard.FinalPath' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;
namespace NablaEngineGuard {
    public static class FinalPath {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern uint GetFinalPathNameByHandleW(SafeFileHandle handle, StringBuilder path, uint size, uint flags);
        // 있는 파일 · 폴더의 최종 경로(링크를 모두 따라간 자리). 열 수 없거나(가리키는 곳이 없는 링크 등) 드라이브 글자가 없는 볼륨이면 null
        public static string Of(string path) {
            // 읽기 권한 없이(속성만) 연다 - 폴더는 FILE_FLAG_BACKUP_SEMANTICS 가 있어야 열린다. 링크는 따라간다
            using (SafeFileHandle handle = CreateFileW(path, 0, 7, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero)) {
                if (handle.IsInvalid) { return null; }
                StringBuilder buffer = new StringBuilder(1024);
                uint size = GetFinalPathNameByHandleW(handle, buffer, (uint)buffer.Capacity, 0);
                if (size >= buffer.Capacity) {
                    buffer = new StringBuilder((int)size + 1);
                    size = GetFinalPathNameByHandleW(handle, buffer, (uint)buffer.Capacity, 0);
                }
                if (size == 0 || size >= buffer.Capacity) { return null; }
                string final = buffer.ToString(0, (int)size);
                if (final.StartsWith(@"\\?\UNC\")) { return @"\\" + final.Substring(8); }
                if (final.StartsWith(@"\\?\")) { return final.Substring(4); }
                return final;
            }
        }
        [StructLayout(LayoutKind.Sequential)]
        struct FileInfo {
            public uint Attributes, CreatedLow, CreatedHigh, AccessedLow, AccessedHigh, WrittenLow, WrittenHigh, Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileInfo info);
        // 파일 하나를 가리키는 이름(하드 링크)의 수. 링크는 따라가지 않는다(FILE_FLAG_OPEN_REPARSE_POINT). 열 수 없으면 -1
        public static int Links(string path) {
            using (SafeFileHandle handle = CreateFileW(path, 0, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero)) {
                if (handle.IsInvalid) { return -1; }
                FileInfo info;
                if (!GetFileInformationByHandle(handle, out info)) { return -1; }
                return (int)info.Links;
            }
        }
        // 파일 자체의 정체(볼륨 일련번호 + 파일 번호) - 같은 파일의 하드 링크는 모두 같은 값이다. 링크는 따라가지 않는다. 열 수 없으면 null
        public static string Identity(string path) {
            using (SafeFileHandle handle = CreateFileW(path, 0, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero)) {
                if (handle.IsInvalid) { return null; }
                FileInfo info;
                if (!GetFileInformationByHandle(handle, out info)) { return null; }
                return info.Volume.ToString("x8") + ":" + info.IndexHigh.ToString("x8") + info.IndexLow.ToString("x8");
            }
        }
    }
}
'@
}
# 네 경로는 이 PC 의 드라이브 경로(`C:\...`)여야 한다. UNC 공유(`\\localhost\C$\...`) · `net use` 로 이은 드라이브 · 장치 경로(`\\?\` · `\\.\`)는 같은 폴더를
# 다른 글자로 부르고, 운영체제가 푼 최종 자리도 UNC 라 드라이브 경로인 설치본과 맞대어 잴 수 없다(#663 재검토)
function Test-DrivePath([string]$path) { return $path -match '^[A-Za-z]:\\' }
# 가장 가까운 있는 조상의 최종 경로에 아직 없는 나머지 칸을 붙인다(없는 칸에는 링크가 있을 수 없다). 풀 수 없으면 $null - 부른 쪽이 거절한다
function Resolve-FinalPath([string]$path) {
    $full = [IO.Path]::GetFullPath($path)
    if ($full.Length -gt ([IO.Path]::GetPathRoot($full)).Length) { $full = $full.TrimEnd('\') }
    $rest = @()
    $cur = $full
    while ($cur) {
        # 그 칸이 있는가 - 링크 자신의 속성을 읽으므로 가리키는 곳이 없는 링크도 '있음'이고, 그때는 아래 Of 가 null 이다
        $exists = $true
        try { [IO.File]::GetAttributes($cur) | Out-Null } catch { $exists = $false }
        if ($exists) {
            $real = [NablaEngineGuard.FinalPath]::Of($cur)
            if (-not $real) { return $null }
            foreach ($part in $rest) { $real = [IO.Path]::Combine($real, $part) }
            return $real
        }
        $rest = @([IO.Path]::GetFileName($cur)) + $rest
        $cur = [IO.Path]::GetDirectoryName($cur)
    }
    # 드라이브조차 없다(이어지지 않은 네트워크 드라이브 등) - 나중에 이어지면 어디로 갈지 모른다
    return $null
}
# 경로가 라이브 설치본(`<live>`) 안이거나 그리로 갈 수 있으면 거절 까닭, 아니면 $null. 글자로 먼저 잰다 - 그 안의 경로는 파일 시스템에 묻지도 않는다.
# 그다음 드라이브 경로인지, 그리고 경로와 설치본 둘 다의 최종 자리로 잰다(설치본 쪽도 링크 · 짧은 이름으로 불릴 수 있다)
function Get-LiveRefusal([string]$path, [string]$live) {
    if (Test-Inside $path $live) { return "$path is inside the live T3 install folder ($live)" }
    $notLocal = 'a UNC share, a mapped network drive and a device path can name the live T3 install folder ({0}) in other letters' -f $live
    if (-not (Test-DrivePath ([IO.Path]::GetFullPath($path)))) { return "$path is not a local drive path such as C:\...; $notLocal" }
    $real = Resolve-FinalPath $path
    if (-not $real) { return "cannot tell where $path leads (a link on the way points nowhere, or its drive is not there), so it may reach the live T3 install folder ($live)" }
    if (-not (Test-DrivePath $real)) { return "$path is not a local drive path: it leads to $real; $notLocal" }
    $liveReal = Resolve-FinalPath $live
    if (-not $liveReal) { return "cannot tell where the live T3 install folder ($live) leads" }
    foreach ($root in @($live, $liveReal)) {
        if (Test-Inside $real $root) { return "$path leads into the live T3 install folder ($live) through a link ($real)" }
    }
    return $null
}
# 있는 엔진 홈의 첫 두 칸(엔진이 DB · 설정 · 기록을 두는 `<home>\userdata\*` · `<home>\logs\*`)에 링크가 있으면 거절 까닭, 아니면 $null.
# 네 경로를 풀어도 홈 **안의** junction · 심볼릭 링크(재해석 지점 모두)나 홈 밖에 다른 이름이 있는 하드 링크는 엔진의 쓰기를 홈 밖 - 라이브 설치본의 DB 일 수도
# 있다 - 으로 보낸다(#663 재검토). 재해석 지점은 가리키는 곳을 따지지 않고 거절한다 - 엔진 홈은 엔진만 쓰는 폴더라 그런 링크가 있을 까닭이 없다.
# 하드 링크는 그 파일의 이름을 홈의 첫 세 칸에서 모두 찾으면 엔진 자신의 것이다 - 포크는 파일을 임시 이름으로 다 쓴 뒤 하드 링크로 내놓고 임시 이름을 지우므로
# (`userdata\.environment-id-*` → `userdata\environment-id`, `userdata\.v2-import-<pid>-*\snapshot.sqlite` → `userdata\statev2.sqlite`), 그 사이에 엔진이
# 끝나면 이름이 둘인 파일이 남는다. 그것을 거절하면 엔진 자신의 정리(다음 시작의 removeAbandonedCopies)가 돌기 전에 매번 멈췄다(감사 B/P3). 홈 안에서 다 찾지
# 못한 이름은 홈 밖에 있다고 보고 거절한다(넷째 칸부터는 찾지 않으므로 그 이름이 홈 안 더 깊은 곳에 있어도 거절이다 - 닫힌 쪽). 더 깊은 칸(worktree 안의
# node_modules 등)의 링크는 보지 않는다. 열 수 없는 폴더는 링크가 있는지 모르는 자리라 그 자리를 대며 거절한다(감독의 `unreadable` 과 같다)
function Get-HomeLinkRefusal([string]$dir, [string]$live) {
    if (-not [IO.Directory]::Exists($dir)) { return $null }
    $reparse = [IO.FileAttributes]::ReparsePoint
    $unreadable = { param($path) "cannot read $path in the engine home, so Nabla cannot tell whether it holds a link that sends the engine's writes to another folder such as the live T3 install folder ($live). Make that folder readable or choose another -EngineHome" }
    # 링크가 아닌 폴더들 안의 칸(배열 하나) - 열 수 없는 폴더가 있으면 그 자리(문자열)를 돌려준다. 링크 폴더는 열지 않는다(부른 쪽이 이미 거절한다)
    $open = { param($entries)
        $out = New-Object 'System.Collections.Generic.List[IO.FileSystemInfo]'
        foreach ($e in @($entries)) {
            if (($e -isnot [IO.DirectoryInfo]) -or ($e.Attributes -band $reparse)) { continue }
            try { $out.AddRange($e.GetFileSystemInfos()) } catch { return [string]$e.FullName }
        }
        return ,$out.ToArray()
    }
    try { $top = @(([IO.DirectoryInfo]::new($dir)).GetFileSystemInfos()) } catch { return (& $unreadable $dir) }
    # 둘째 칸은 링크가 아닌 폴더 안만 연다 - 링크 폴더는 아래에서 거절이다
    $inner = & $open $top
    if ($inner -is [string]) { return (& $unreadable $inner) }
    $third = $null
    foreach ($entry in @($top) + @($inner)) {
        $path = $entry.FullName
        if ($entry.Attributes -band $reparse) {
            return "$dir holds a link: $path is a junction or symbolic link, so the engine's writes there may reach another folder such as the live T3 install folder ($live). Remove that link (this removes only the link, not what it points to) or choose another -EngineHome"
        }
        if ($entry -is [IO.DirectoryInfo]) { continue }
        $links = [NablaEngineGuard.FinalPath]::Links($path)
        $id = if ($links -gt 1) { [NablaEngineGuard.FinalPath]::Identity($path) } else { '' }
        if ($links -lt 1 -or $null -eq $id) { return "cannot tell whether $path in the engine home is a link, so the engine's writes there may reach the live T3 install folder ($live)" }
        if ($links -eq 1) { continue }
        # 이름이 둘 이상이다 - 홈의 첫 세 칸에서 같은 파일의 이름을 센다(셋째 칸은 처음 필요할 때 한 번 연다)
        if ($null -eq $third) {
            $third = & $open $inner
            if ($third -is [string]) { return (& $unreadable $third) }
        }
        $names = @(@($top) + @($inner) + @($third) | Where-Object { ($_ -isnot [IO.DirectoryInfo]) -and -not ($_.Attributes -band $reparse) -and
                                                                     ([NablaEngineGuard.FinalPath]::Identity($_.FullName) -ceq $id) }).Count
        if ($names -ge $links) { continue }
        return "$dir holds a link: $path is a hard link whose other name Nabla could not find in the first three levels of the engine home, so the engine's writes to it may change a file outside the home, such as the live T3 install's database ($live). Delete $path (this removes only that name; the file under its other name stays) or choose another -EngineHome"
    }
    return $null
}
