# serve-*.ps1 이 dot-source 한다 — 직전 실행의 stdout/stderr 파일을 누적 로그(`*.history.log`)에 **덧붙인다**(감사 T-9).
#
# Start-Process 의 -RedirectStandardOutput/-RedirectStandardError 는 파일을 매번 새로 만든다(덧붙이기 옵션이 없다).
# 그래서 1분 keep-alive 가 서버를 다시 띄울 때마다 **직전 크래시의 stderr 가 지워졌다.** 기동 직전에 옛 파일을 누적 로그
# 끝에 바이트 그대로 붙이고, 새 실행은 예전처럼 `*.out.log`·`*.err.log` 에 쓴다(보던 자리는 그대로다).
#
# 한 번만 붙인다(2차 감사): 옛 파일을 **먼저 옮긴 뒤**(이름 바꾸기) 옮긴 것을 붙이고 지운다. 예전엔 복사만 해서, 옛 서버가
# 고아로 살아 로그를 쥐고 있으면 keep-alive 가 1분마다 같은 내용을 다시 붙였다. 쥐고 있는 파일은 이름을 못 바꾸므로
# 그때는 건너뛴다 — 그 서버가 끝난 뒤의 기동이 붙인다. 붙이다 실패한 조각(`*.saving-*`)은 다음 기동이 먼저 마저 붙인다.
# 누적 로그는 상한을 넘으면 뒤쪽 절반만 남긴다 — 크래시 루프가 디스크를 채우지 않게.
#
# 이 함수는 절대 던지지 않는다 — 로그 보존 실패가 서버 기동을 막으면 안 된다(serve 스크립트가 ErrorActionPreference
# 를 Stop 으로 두지 않는 이유와 같다).
function Save-PreviousRunLog([string]$Path, [long]$CapBytes = 20MB) {
    try {
        # `backend.out.log` → `backend.out.history.log`. ChangeExtension(…, $null) 는 쓰지 않는다 — PowerShell 이 $null 을 빈
        # 문자열로 넘겨 `backend.out..history.log` 가 됐다(한 번도 돌지 않은 채 발견).
        $history = if ($Path -match '\.log$') { $Path -replace '\.log$', '.history.log' } else { "$Path.history.log" }
        $pieces = @(Get-ChildItem -LiteralPath (Split-Path -Parent $Path) -Filter ((Split-Path -Leaf $Path) + '.saving-*') -ErrorAction SilentlyContinue |
                    Sort-Object Name | ForEach-Object { $_.FullName })
        if ((Test-Path -LiteralPath $Path) -and (Get-Item -LiteralPath $Path).Length -gt 0) {
            $piece = "$Path.saving-{0:yyyyMMddHHmmssfff}" -f (Get-Date)
            try {
                Move-Item -LiteralPath $Path -Destination $piece -ErrorAction Stop
                $pieces += $piece
            } catch {
                # 아직 누가 쥐고 있다(고아 서버) — 이번엔 건너뛴다. 복사하면 다음 기동이 같은 내용을 또 붙인다.
            }
        }
        foreach ($p in $pieces) {
            $item = Get-Item -LiteralPath $p
            $header = [Text.Encoding]::UTF8.GetBytes(
                ("`r`n----- previous run (last write {0:s}), saved {1:s} -----`r`n" -f $item.LastWriteTime, (Get-Date)))
            $bytes = [IO.File]::ReadAllBytes($p)
            $fs = [IO.File]::Open($history, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::Read)
            try {
                $fs.Write($header, 0, $header.Length)
                $fs.Write($bytes, 0, $bytes.Length)
            } finally {
                $fs.Dispose()
            }
            Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
        }
        if ((Test-Path -LiteralPath $history) -and (Get-Item -LiteralPath $history).Length -gt $CapBytes) {
            $all = [IO.File]::ReadAllBytes($history)
            $keep = [int]($CapBytes / 2)
            $tail = New-Object byte[] $keep
            [Array]::Copy($all, $all.Length - $keep, $tail, 0, $keep)
            [IO.File]::WriteAllBytes($history, $tail)
        }
    } catch {
        # 보존 실패는 삼킨다 — 남긴 조각은 다음 기동이 마저 붙인다
    }
}
