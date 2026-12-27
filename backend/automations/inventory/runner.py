"""스파이크의 읽기 허용 목록. 실행 파일을 고정하고 자식 환경을 정제한다."""
from __future__ import annotations

import ntpath
import os
import re
import time
from dataclasses import dataclass

from backend.executor.adapters.cli_common import clean_env, run_sync

UNIT_RE = re.compile(r'^[A-Za-z0-9@_.:\\-]+\.(timer|service)$')
DISTRO_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')

# 사용자 글을 보간하지 않는다. Microsoft 아래는 속성·상태를 읽기 전에 제외한다.
TASK_QUERY = r"""$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new();
@(Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' } | ForEach-Object {
 $t=$_; $i=Get-ScheduledTaskInfo -InputObject $t;
 [pscustomobject]@{name=$t.TaskName; path=$t.TaskPath; author=$t.Author; state=[string]$t.State;
 actions=@($t.Actions | ForEach-Object { @{execute=$_.Execute; arguments=$_.Arguments} });
 triggers=@($t.Triggers | ForEach-Object { @{type=$_.CimClass.CimClassName; start=$_.StartBoundary; interval=$_.Repetition.Interval} });
 next_run=if($i.NextRunTime.Year -gt 2000){$i.NextRunTime.ToUniversalTime().ToString('o')}else{$null};
 last_run=if($i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToUniversalTime().ToString('o')}else{$null}; result=$i.LastTaskResult}
}) | ConvertTo-Json -Depth 8 -Compress"""

STARTUP_QUERY = r"""$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new();
$s=New-Object -ComObject WScript.Shell;
@(Get-ChildItem -LiteralPath ([Environment]::GetFolderPath('Startup')) -Filter '*.lnk' -File | ForEach-Object {
 [pscustomobject]@{name=$_.Name; target=$s.CreateShortcut($_.FullName).TargetPath}
}) | ConvertTo-Json -Compress"""


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str


def wsl_lines(text: str) -> list[str]:
    """wsl.exe 의 UTF-16LE 목록 출력에서 NUL·BOM 을 벗기고 빈 줄을 뺀 줄 목록."""
    cleaned = (text or '').replace('\x00', '').replace('\ufeff', '')
    return [ln.strip() for ln in cleaned.splitlines() if ln.strip()]


def pinned(head):
    base = ntpath.join(os.environ.get('SystemRoot') or r'C:\Windows', 'System32')
    return ntpath.join(base, 'WindowsPowerShell/v1.0/powershell.exe' if head == 'powershell' else 'wsl.exe')


def is_readonly(argv):
    if not argv or not all(isinstance(a, str) for a in argv):
        return False
    head = ntpath.basename(argv[0]).lower().removesuffix('.exe')
    if head not in ('powershell', 'wsl'):
        return False
    if '/' in argv[0] or '\\' in argv[0]:
        if ntpath.normcase(ntpath.normpath(argv[0])) != ntpath.normcase(ntpath.normpath(pinned(head))):
            return False
    args = argv[1:]
    if head == 'powershell':
        return args in (['-NoProfile', '-NonInteractive', '-Command', TASK_QUERY],
                        ['-NoProfile', '-NonInteractive', '-Command', STARTUP_QUERY])
    if args in (['-l', '--running', '-q'], ['--list', '--running', '--quiet'], ['--list', '--quiet']):
        return True
    if len(args) < 4 or args[0] != '-d' or not DISTRO_RE.fullmatch(args[1]) or args[2] != '--exec':
        return False
    inner = args[3:]
    if inner == ['crontab', '-l']:
        return True
    if len(inner) in (3, 4) and inner[:2] == ['python3', '-c'] and (len(inner) == 3 or inner[3] == '--inventory-status'):
        from backend.hermes_import.discovery import probe_source
        return inner[2] == probe_source()
    if len(inner) < 3 or inner[:2] != ['systemctl', '--user']:
        return False
    if inner[2] not in ('list-timers', 'list-units', 'show'):
        return False
    flags = {'--all', '--no-pager', '--output=json', '--type=service', '--type=timer', '--plain', '--no-legend'}
    rest = inner[3:]
    if inner[2] == 'show':
        from .sources.wsl import SHOW_PROPS
        return len(rest) >= 4 and rest[:3] == ['-p', SHOW_PROPS, '--no-pager'] and all(UNIT_RE.fullmatch(u) for u in rest[3:])
    return all(a in flags for a in rest)


def run_readonly(argv, timeout=15, env=None, *, allow_stopped=False):
    if not is_readonly(argv):
        raise PermissionError('Inventory command is not on the read-only allowlist')
    head = ntpath.basename(argv[0]).lower().removesuffix('.exe')
    command = [pinned(head), *argv[1:]]
    deadline = time.monotonic() + timeout
    # WSL은 exec 바로 전에 실행 중 목록을 다시 확인한다. 원자적 OS API가 없어 경쟁의 틈은 남는다.
    if head == 'wsl' and '-d' in argv and not allow_stopped:
        running = run_sync([pinned('wsl'), '--list', '--running', '--quiet'], timeout=min(timeout, 5), env=clean_env())
        if running.returncode or argv[2] not in wsl_lines(running.stdout):
            raise RuntimeError('Distribution is no longer running')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Inventory command deadline reached')
    result = run_sync(command, timeout=remaining, env=clean_env())
    return CommandResult(command, result.returncode, result.stdout, result.stderr)


run_readonly.checks_running = True  # type: ignore[attr-defined]
