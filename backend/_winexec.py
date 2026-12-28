r"""Windows 에서 npm `.cmd` shim 을 cmd.exe 없이 직접 호출하도록 argv 를 편다.

`shutil.which("grok")` 은 `grok.CMD` 를 준다(npm 전역 설치본). 그런데 `.cmd` 를
`CreateProcess` 로 띄우면 실행 주체가 **cmd.exe** 가 되고, cmd.exe 의 명령줄 파서는
**인자 안의 줄바꿈에서 명령줄을 끊고 그 뒤를 전부 버린다.** 에러도 0 이 아닌 종료코드도
없다 — 조용히 잘린 채로 성공한다.

2026-08-18 실측 (`fakegrok.cmd` 에 `["-p", "You are Nabla.\n\n...", "--reasoning-effort", "high"]`):

    ARGC= 2
      [1] '-p'
      [2] 'You are Nabla.'          ← 프롬프트가 첫 줄에서 잘리고
                                      --reasoning-effort high 는 통째로 사라졌다

nabla 에서 이게 닿는 자리는 프롬프트를 **argv 로** 넘기는 `.cmd` 설치본 전부다 — grok(npm),
opencode·dsh(external 어댑터, npm), 그리고 PATH 순서에 따라 hermes 의 `~/.local/bin/hermes.cmd`.
grok 은 `-p <preamble_prompt(...)>` 가 항상 여러 줄이고, `--rules _WORKFLOW_RULES`(8줄)는 그보다
**앞**에 붙으므로 dynamic workflow 가 켜지면 `-p` 와 프롬프트가 통째로 날아가 빈 요청으로 돈다.
codex 는 프롬프트를 stdin(`-`)으로 보내 잘림은 없지만 같은 shim 이라 같이 펴진다. claude·kimi·agy 는
`.EXE` 라 cmd.exe 를 안 거친다.

해법은 shim 이 실제로 부르는 것을 그대로 부르는 것이다. shim 의 모양은 둘을 안다.

    ... || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@xai-official\grok\bin\grok" %*
    "%dp0%\node_modules\opencode-ai\bin\opencode.exe"   %*

앞의 것(npm 의 node 스크립트형)은 `[node.exe, <스크립트>, *나머지]` 로, 뒤의 것(따옴표 토큰 하나가
실행 파일인 형 — opencode 의 npm 설치본, hermes 의 수제 shim)은 `[<대상>.exe, *나머지]` 로 편다.
`CreateProcess` 가 직접 만드는 명령줄은 `CommandLineToArgvW` 가 파싱하므로 따옴표 안의 줄바꿈이
살아남는다(실측: 위와 같은 6개 인자가 줄바꿈까지 온전히 도착).

⚠️ 못 펴는 shim 이면 **조용히 폴백하지 않는다.** cmd.exe 는 줄바꿈에서 자르는 것만이 아니라
`"`·`&`·`|`·`<`·`>`·`^` 를 명령 문법으로, `%NAME%`·`!NAME!` 을 환경변수로 다시 해석한다.
`subprocess.list2cmdline` 의 `\"` 이스케이프를 cmd.exe 는 모르므로, 프롬프트 속 `" & <명령>` 이
**Nabla 권한의 명령 실행**이 되고 `%NABLA_DATABASE_URL%` 같은 이름은 값으로 바뀌어 벤더에 실린다
(2026-09-25 동형 shim 으로 재현). 그래서 그런 문자가 인자에 하나라도 있으면 `UnsafeShimError` 를
올린다 — 잘리거나 변조된 프롬프트로 도는 것보다, 남의 명령이 도는 것보다 실패가 낫다.
"""

from __future__ import annotations

import functools
import os
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

WINDOWS = os.name == "nt"

#: 콘솔 앱을 서브프로세스로 띄울 때 콘솔 창이 생기는 것을 막는 플래그.
#: 안 넘기면 Windows 가 기본 터미널 위임(DefTerm)으로 창을 만들고 포그라운드까지
#: 가져간다 — 2026-09-12 실측: `agy models` 프로브가 약 16분마다 콘솔 창을 띄우고
#: 작업 중인 창의 초점을 빼앗았다. 서버가 숨은 콘솔에서 돌더라도 자식은 그 상태를
#: 물려받지 않으므로, 창이 필요 없는 호출은 모두 이 플래그를 넘겨야 한다.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if WINDOWS else 0
#: 콘솔 창도 숨은 콘솔(`CONIN$`)도 만들지 않는 플래그(`DETACHED_PROCESS`).
#: 제어 터미널이 없어야 하는 호출(`cli_common.run_sync` 의 `console=False`)에 쓴다 —
#: `CREATE_NO_WINDOW` 는 숨은 콘솔이 살아 있어 `CONIN$` 을 열 수 있으므로, `agy -p /usage` 가 미인증 시
#: 대화형 OAuth 와 브라우저를 띄우는 원인이 됐다. `DETACHED_PROCESS` 와 `CREATE_NO_WINDOW` 는 상호 배타다.
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) if WINDOWS else 0
_SHIM_SUFFIXES = {".cmd", ".bat"}
# 따옴표 토큰 하나짜리 shim 이 곧바로 부를 수 있는 대상 — `CreateProcess` 가 직접 띄우는 실행 파일만.
# `.cmd` 를 가리키는 shim 사슬은 펴지 않는다(다시 cmd.exe 다).
_DIRECT_TARGETS = {".exe", ".com"}
#: cmd.exe 가 명령줄에서 다시 해석하는 문자 — 못 펴는 shim 에 이것이 든 인자를 넘기지 않는다.
#: `!` 는 지연 확장이 켜진 기계(`/V:ON`·레지스트리)에서만 뜻을 갖지만 알 수 없으므로 같이 막는다.
UNSAFE_FOR_CMD = frozenset('"%&|<>^!\r\n')

# `SET "_prog=%dp0%\node.exe"` / `SET _prog=node` 양쪽
_PROG_SET = re.compile(r'^\s*SET\s+"?_prog=([^"\r\n]+)"?', re.I | re.M)

# 펴도 뜻이 그대로인 shim 줄(V2-A-1) — npm 의 두 템플릿(node 스크립트형·exe 형)과 수제 shim 의 머리·주석. 이 밖의 줄이
# 하나라도 있으면 **펴지 않는다**: 펴면 그 줄이 하던 일이 사라진다. 2차 감사가 잡은 것이 둘이다 — `set "CLAUDE_CONFIG_DIR=…"`
# 로 계정을 고르는 shim(이 기계의 `~/.local/bin/claude2.cmd`)을 펴면 다른 계정으로 돌고, `"<exe>" -B %*` 의 고정 인자가
# 빠진다. 허용하는 SET 은 npm 템플릿의 셋(`dp0`·`_prog`·`PATHEXT`)뿐이다.
_SAFE_SHIM_LINE = re.compile(
    r"""^(?:
        echo\s+off
      | goto\s+\w+ | :\w+ | exit\s+/b
      | set\s+dp0=%~dp0
      | set\s+"?_prog=[^"\r\n]*"?
      | set\s+pathext=%pathext:;\.js;=;%
      | setlocal | endlocal
      | call\s+:\w+
      | if\s+exist\s+"[^"]*"\s*\(
      | \)\s*else\s*\(
      | \)
      | (?:rem|::)(?:\s.*)?
    )$""", re.I | re.X)
# 실행 줄 — 따옴표 토큰 뒤 곧바로 `%*`(사이에 고정 인자 없음). node 스크립트형은 npm 템플릿의 머리를 앞에 둘 수 있다.
_NPM_EXEC = re.compile(
    r'^(?:endlocal\s*&\s*goto\s+#_undefined_#\s+2>nul\s*\|\|\s*title\s+%comspec%\s*&\s*)?"([^"]*)"\s+"([^"]*)"\s+%\*$',
    re.I)
_DIRECT_EXEC = re.compile(r'^"([^"]*)"\s+%\*$')

# Cursor의 공식 2026.10.01 Windows 로더. 내용이 달라지면 펴지 않는다. 계정 전환 SET 등을 버리는 일을 막는다.
_CURSOR_CMD = '''@echo off
setlocal enabledelayedexpansion
set "CURSOR_INVOKED_AS=%~nx0"
set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%\\cursor-agent.ps1" %*'''
_CURSOR_PS_SHA = "11169ef90694ac10c60e685761b25be5848f92d44cfe5ee6a89010ed5735eff7"
_CURSOR_BOOTSTRAP = "process.env.CURSOR_INVOKED_AS=process.argv[1];process.argv.splice(1,1);process.execArgv.length=0;require(process.argv[1]);"


def _cursor_unwrap(shim: Path, text: str, args: list[str]) -> list[str] | None:
    """알려진 .cmd·.ps1 두 파일을 확인한 뒤 번들 Node를 직접 띄운다. 프롬프트는 셸을 거치지 않는다."""
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().lower().startswith("rem ")]
    if shim.name.lower() != "cursor-agent.cmd" or "\n".join(lines) != _CURSOR_CMD:
        return None
    try:
        loader = (shim.parent / "cursor-agent.ps1").read_text(encoding="utf-8")
        if hashlib.sha256(loader.encode()).hexdigest() != _CURSOR_PS_SHA:
            return None
        root = shim.parent
        if not (root / "node.exe").is_file():
            versions = sorted(p for p in (root / "versions").iterdir() if p.is_dir() and re.fullmatch(
                r"\d{4}\.\d{1,2}\.\d{1,2}(?:-\d{2}-\d{2}-\d{2})?-[a-f0-9]+", p.name))
            # 로더와 같은 날짜 정렬. 같은 날짜면 이름 순서의 첫 항목을 유지한다.
            root = max(versions, key=lambda p: tuple(map(int, p.name.split("-")[0].split("."))))
        node, entry = root / "node.exe", root / "index.js"
        if node.is_file() and entry.is_file():
            return [str(node), "-e", _CURSOR_BOOTSTRAP, shim.name, str(entry), *args[1:]]
    except (OSError, ValueError):
        pass
    return None


class UnsafeShimError(RuntimeError):
    """cmd.exe 를 거쳐야 하는데 인자에 cmd.exe 가 다시 해석할 문자가 있는 상태(잘림·변조·명령 실행)."""


def _expand(token: str, shim_dir: Path) -> str:
    r"""shim 안의 `%dp0%` / `%~dp0` 를 실제 폴더로 편다.

    `%dp0%` 는 끝에 역슬래시가 붙어 있고 shim 은 그 뒤에 또 `\` 를 쓰므로 `a\\b` 가
    나온다. `normpath` 가 이걸 접으면서 UNC 선행 `\\` 는 보존한다.
    """
    t = token.replace("%~dp0", str(shim_dir) + "\\").replace("%dp0%", str(shim_dir) + "\\")
    return os.path.normpath(t) if "%" not in t else t


def _resolve_prog(text: str, shim_dir: Path, node: str | None = None) -> str | None:
    """shim 이 `IF EXIST` 로 고르는 인터프리터를 같은 순서로 고른다. `node` 는 PATH 에 아무것도 없을 때만 쓴다."""
    for raw in (m.group(1).strip() for m in _PROG_SET.finditer(text)):
        cand = _expand(raw, shim_dir)
        if Path(cand).is_file():
            return cand
    for raw in (m.group(1).strip() for m in _PROG_SET.finditer(text)):
        if (found := shutil.which(_expand(raw, shim_dir))):
            return found
    return shutil.which("node") or node


def unwrap(args: list[str], *, node: str | None = None) -> list[str] | None:
    """`.cmd`/`.bat` shim 을 펴서 cmd.exe 를 뺀 argv 로. 못 펴면 None. `node` 는 PATH 에 node 가 없는 PC 에서 대신 쓸 인터프리터다(D880).

    - 따옴표 토큰 둘(npm 의 node 스크립트형): `[인터프리터, 스크립트, *나머지]`
    - 따옴표 토큰 하나가 실재하는 `.exe`/`.com`(opencode npm 설치본·hermes 수제 shim): `[대상, *나머지]`

    **shim 의 나머지 줄이 전부 알려진 템플릿 줄일 때만 편다**(`_SAFE_SHIM_LINE`, V2-A-1). 다른 변수의 SET·고정 인자·
    `cd`·외부 스크립트 호출이 있는 shim 은 펴면 뜻이 바뀌므로 None — `resolve` 가 fail-closed 로 처리한다.
    """
    shim = Path(args[0])
    if shim.suffix.lower() not in _SHIM_SUFFIXES:
        return None
    try:
        text = shim.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if (cursor := _cursor_unwrap(shim, text, args)) is not None:
        return cursor
    exec_lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.endswith("%*"):
            exec_lines.append(line)
            continue
        if not _SAFE_SHIM_LINE.match(line.lstrip("@").strip()):
            return None
    for line in exec_lines:
        line = line.lstrip("@").strip()
        if (m := _NPM_EXEC.match(line)) is not None:
            prog_tok, script_tok = m.group(1), m.group(2)
            prog = (_resolve_prog(text, shim.parent, node) if "_prog" in prog_tok
                    else shutil.which(_expand(prog_tok, shim.parent)))
            script = _expand(script_tok, shim.parent)
            if prog and Path(script).exists():
                return [prog, script, *args[1:]]
        elif (m := _DIRECT_EXEC.match(line)) is not None:
            target = _expand(m.group(1), shim.parent)
            if Path(target).suffix.lower() in _DIRECT_TARGETS and Path(target).is_file():
                return [target, *args[1:]]
    return None


# ── 호출 단위 프로세스 트리(E-4, D117) ─────────────────────────────────────
# Windows 에서 자식은 부모가 죽어도, 부모를 TerminateProcess 해도 안 죽는다. `run_cli` 의 회수는 직계 자식만
# 죽였으므로 타임아웃·정지 뒤에도 에이전트가 띄운 도구·서버(런타임이 스스로 정리하지 않는 경우 — Python 계열
# CLI 가 그렇다)가 남아 워크스페이스를 계속 만지고 파이프를 쥐었다(2026-09-25 모형 프로세스로 재현).
# 그래서 호출마다 Job Object 를 하나 만들어 직계 자식을 넣는다 — 그 뒤에 생기는 자손은 부모 링크가 끊겨도
# 잡 소속이 남는다. 타임아웃·취소 때만 잡을 통째로 끝내고, 정상 종료 때는 핸들만 닫는다(에이전트가 일부러
# 남긴 백그라운드 프로세스를 성공한 호출이 죽이지 않는다). KILL_ON_JOB_CLOSE 는 **걸지 않는다** — 그건
# Nabla 프로세스 자체가 죽을 때의 몫이고, 서버 기동 때 거는 프로세스 전역 잡이 맡는다.
# 예외는 프로젝트 준비 명령(WP09, `worktree_setup`)이다. 일시정지로 띄워 kill-on-close 잡에 넣고 신원을 적은 뒤에 깨우며,
# 단계가 끝나면 남은 트리까지 끝낸다 — 전역 잡이 없는 소유자가 죽어도 준비가 다음 준비 · run 과 겹치지 않게 한다.
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
#: `resume` 전에는 자식의 코드가 한 줄도 돌지 않는다 — 잡에 넣고 신원을 적은 뒤에 깨운다.
CREATE_SUSPENDED = 0x00000004
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_THREAD_SUSPEND_RESUME = 0x0002
_PROCESS_SUSPEND_RESUME = 0x0800
_TH32CS_SNAPTHREAD = 0x00000004
_JOB_BASIC_ACCOUNTING = 1
_JOB_BASIC_LIMITS = 2
_JOB_LIMIT_PRIORITY_CLASS = 0x00000020
_JOB_PROCESS_ID_LIST = 3
_JOB_MEMORY_USAGE = 28                        # JobObjectMemoryUsageInformation(Windows 10 부터)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_IMAGE_SUBSYSTEM_WINDOWS_GUI = 2
_RESUME_FAILED = 0xFFFFFFFF
_K32 = None
_STRUCTS = None


def _kernel32():
    """kernel32 의 잡 API(ctypes, 새 의존성 없음). 시그니처를 명시해 64비트 핸들이 잘리지 않게 한다."""
    global _K32
    if _K32 is None:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.OpenProcess.restype = wintypes.HANDLE
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.TerminateJobObject.restype = wintypes.BOOL
        k.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                ctypes.c_void_p)
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.Thread32First.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        k.Thread32First.restype = wintypes.BOOL
        k.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        k.Thread32Next.restype = wintypes.BOOL
        k.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.OpenThread.restype = wintypes.HANDLE
        k.ResumeThread.argtypes = (wintypes.HANDLE,)
        k.ResumeThread.restype = wintypes.DWORD
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.CloseHandle.restype = wintypes.BOOL
        k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.TerminateProcess.restype = wintypes.BOOL
        k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        k.IsProcessInJob.restype = wintypes.BOOL
        _K32 = k
    return _K32


def _structs():
    """스레드 목록의 항목, 잡의 회계 정보, 잡의 기본 한도(winnt.h · tlhelp32.h 의 구조체)."""
    global _STRUCTS
    if _STRUCTS is None:
        import ctypes
        from ctypes import wintypes

        class ThreadEntry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                        ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG),
                        ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]

        class JobAccounting(ctypes.Structure):
            _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                        ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                        ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                        ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

        class JobLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        _STRUCTS = ThreadEntry, JobAccounting, JobLimits
    return _STRUCTS


@functools.lru_cache(maxsize=None)
def _id_list(size: int):
    """잡 안의 프로세스 id 를 `size` 개 받는 구조체. 크기마다 한 번만 만든다 - ctypes 는 만든 자료형을 끝까지 붙잡을 수 있다(D797)."""
    import ctypes
    from ctypes import wintypes

    class IdList(ctypes.Structure):
        _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * size)]

    return IdList


def _resume_process(pid: int) -> bool:
    """프로세스째 깨운다 - `ntdll` 의 `NtResumeProcess` 한 번. 문서에 없는 호출이라 없거나 거절하면 False 이고, 부른 쪽이 문서에 있는 길로 다시 깨운다."""
    import ctypes
    from ctypes import wintypes

    try:
        wake = ctypes.WinDLL("ntdll").NtResumeProcess
    except (OSError, AttributeError):
        return False
    wake.argtypes, wake.restype = (wintypes.HANDLE,), wintypes.LONG
    k = _kernel32()
    proc = k.OpenProcess(_PROCESS_SUSPEND_RESUME, False, pid)
    if not proc:
        return False
    try:
        return wake(proc) >= 0                       # NTSTATUS - 음수가 실패다
    finally:
        k.CloseHandle(proc)


def resume(pid) -> bool:
    """`CREATE_SUSPENDED` 로 띄운 프로세스의 스레드를 깨운다. 하나라도 깨웠으면 True, 못 깨웠으면 False. 스레드 목록은 이 기계의 모든 스레드(수천)를
    파이썬에서 하나씩 넘겨야 해 0.1초가 걸린다 - 프로세스째 깨우지 못할 때만 훑는다."""
    if not WINDOWS or not pid:
        return False
    try:
        import ctypes

        if _resume_process(int(pid)):
            return True
        k = _kernel32()
        snapshot = k.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return False
        try:
            entry = _structs()[0]()
            entry.dwSize = ctypes.sizeof(entry)
            resumed = False
            more = k.Thread32First(snapshot, ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == int(pid):
                    thread = k.OpenThread(_THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                    if thread:
                        try:
                            resumed = k.ResumeThread(thread) != _RESUME_FAILED or resumed
                        finally:
                            k.CloseHandle(thread)
                more = k.Thread32Next(snapshot, ctypes.byref(entry))
            return resumed
        finally:
            k.CloseHandle(snapshot)
    except (OSError, AttributeError, TypeError, ValueError):
        return False


def _subsystem_of(proc) -> "int | None":
    """열린 프로세스 핸들의 실행 파일이 어느 서브시스템인가(PE 옵션 헤더의 Subsystem — 2 창, 3 콘솔). 잴 수 없으면 None."""
    import ctypes
    from ctypes import wintypes

    buf = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buf))
    if not _kernel32().QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)):
        return None
    try:
        with open(buf.value, "rb") as f:
            dos = f.read(64)
            if len(dos) < 64 or dos[:2] != b"MZ":
                return None
            f.seek(int.from_bytes(dos[0x3C:0x40], "little"))
            head = f.read(24 + 70)                     # PE 서명 4 + COFF 헤더 20 + 옵션 헤더 앞부분 — Subsystem 은 옵션 헤더 68 번째 바이트(PE32 · PE32+ 같다)
    except OSError:
        return None
    if len(head) < 24 + 70 or head[:4] != b"PE\0\0":
        return None
    return int.from_bytes(head[24 + 68:24 + 70], "little")


class ProcessTree:
    """직계 자식과 그 자손을 담은 호출 단위 Job Object. Windows 밖에서는 만들어지지 않는다(`attach` 가 None)."""

    def __init__(self, handle):
        self._handle = handle

    @classmethod
    def attach(cls, pid, *, kill_on_close: bool = False, memory: int = 0, alone: bool = False) -> "ProcessTree | None":
        """방금 띄운 자식(pid)을 새 잡에 넣는다. 못 넣으면 None — 호출측은 `taskkill /T` 로 떨어진다.

        자식이 잡에 들어가기 전에 띄운 손자는 잡 밖이다. 실제 CLI 는 기동에 수십 ms 가 걸려 그 틈이 거의
        없고, 남는 틈은 `taskkill /T`(부모 링크로 트리를 찾는다)가 회수 때 같이 메운다. 일시정지로 띄운 자식에는 그 틈이 없다.

        `kill_on_close` 면 마지막 핸들이 닫힐 때 OS 가 잡 안의 프로세스를 모두 끝낸다. 핸들은 이 프로세스만 쥐므로
        이 프로세스가 어떻게 죽든(TerminateProcess 포함) 그 트리도 함께 끝난다. `memory`(바이트)와 `alone`(새 프로세스 금지)은 `kill_on_close` 와 함께만 쓴다.
        """
        if not WINDOWS or not pid:
            return None
        try:
            k = _kernel32()
            if kill_on_close:
                from backend import _winjob

                job = _winjob._create_kill_on_close_job(memory=memory, alone=alone)
            else:
                job = k.CreateJobObjectW(None, None)
            if not job:
                return None
            proc = k.OpenProcess(PROCESS_TERMINATE | PROCESS_SET_QUOTA, False, int(pid))
            try:
                ok = bool(proc) and bool(k.AssignProcessToJobObject(job, proc))
            finally:
                if proc:
                    k.CloseHandle(proc)
            if ok:
                return cls(job)
            k.CloseHandle(job)
        except (OSError, AttributeError, TypeError, ValueError):
            pass
        return None

    def terminate(self) -> bool:
        """잡 안의 프로세스 전부를 끝낸다. 끝냈으면 True."""
        if not self._handle:
            return False
        try:
            return bool(_kernel32().TerminateJobObject(self._handle, 1))
        except OSError:
            return False

    def pids(self) -> list[int]:
        """잡 안에 아직 있는 프로세스의 id. 잴 수 없으면 빈 목록."""
        if not self._handle:
            return []
        try:
            import ctypes

            size = 64
            while True:
                info = _id_list(size)()
                ok = _kernel32().QueryInformationJobObject(self._handle, _JOB_PROCESS_ID_LIST, ctypes.byref(info),
                                                           ctypes.sizeof(info), None)
                if info.assigned > size and size < 65536:
                    size = 1 << (int(info.assigned) + 16).bit_length()       # 다 못 담았다(ERROR_MORE_DATA) — 센 것보다 크게 다시
                    continue
                return [int(info.ids[i]) for i in range(info.listed)] if ok else []
        except (OSError, AttributeError, TypeError, ValueError):
            return []

    def end_console(self) -> int:
        """잡 안의 프로세스 가운데 창(GUI) 프로그램이 아닌 것을 모두 끝낸다. 끝낸 수.

        로그인 세션이 쓴다(D474 · D534) — 로그인 CLI 와 그 자손(콘솔 · 창 없는 도우미)은 하나도 남기지 않고, CLI 가 OAuth 를 열려고 띄운 브라우저처럼
        사람이 보는 창은 둔다. 브라우저가 먼저 떠 있지 않았으면 그 브라우저가 이 잡 안에서 뜨므로 잡을 통째로 끝내면 사람의 창이 같이 닫힌다.
        창 프로그램인지는 실행 파일의 PE 헤더(Subsystem)로 잰다 — 잴 수 없으면 콘솔로 보고 끝낸다."""
        if not self._handle:
            return 0
        ended = 0
        try:
            import ctypes
            from ctypes import wintypes

            k = _kernel32()
            for pid in self.pids():
                if pid == os.getpid():
                    continue
                proc = k.OpenProcess(PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not proc:
                    continue
                try:
                    # 목록을 읽은 뒤 그 프로세스가 끝나 PID 가 다른 프로세스에 갔을 수 있다 — 연 핸들이 지금도 이 잡 안을 가리킬 때만 끝낸다
                    # (핸들을 쥐는 동안에는 그 PID 가 다시 쓰이지 않는다)
                    inside = wintypes.BOOL(False)
                    if not (k.IsProcessInJob(proc, self._handle, ctypes.byref(inside)) and inside.value):
                        continue
                    if _subsystem_of(proc) != _IMAGE_SUBSYSTEM_WINDOWS_GUI and k.TerminateProcess(proc, 1):
                        ended += 1
                finally:
                    k.CloseHandle(proc)
        except (OSError, AttributeError, TypeError, ValueError):
            pass
        return ended

    def _accounting(self):
        if not self._handle:
            return None
        try:
            import ctypes

            info = _structs()[1]()
            ok = _kernel32().QueryInformationJobObject(self._handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(info),
                                                       ctypes.sizeof(info), None)
            return info if ok else None
        except (OSError, AttributeError, TypeError, ValueError):
            return None

    def active(self) -> "int | None":
        """잡 안에서 아직 끝나지 않은 프로세스의 수. 잴 수 없으면 None."""
        info = self._accounting()
        return None if info is None else int(info.ActiveProcesses)

    def cpu_seconds(self) -> "float | None":
        """이 잡의 프로세스들이 지금까지 쓴 CPU 시간(초) - 이미 끝난 것도 든다. 잴 수 없으면 None."""
        info = self._accounting()
        return None if info is None else (int(info.TotalUserTime) + int(info.TotalKernelTime)) / 1e7

    def step_back(self, back: bool) -> bool:
        """이 잡의 프로세스를 모두, 앞으로 뜰 것까지 "보통보다 낮음" 우선순위로 내리거나(참) 보통으로 되돌린다. 한도를 걸지 않은 잡에만 쓴다 - 걸려 있던 한도를 지운다."""
        if not self._handle:
            return False
        try:
            import ctypes

            info = _structs()[2](LimitFlags=_JOB_LIMIT_PRIORITY_CLASS, PriorityClass=BELOW_NORMAL_PRIORITY_CLASS if back else NORMAL_PRIORITY_CLASS)
            return bool(_kernel32().SetInformationJobObject(self._handle, _JOB_BASIC_LIMITS, ctypes.byref(info), ctypes.sizeof(info)))
        except (OSError, AttributeError, TypeError, ValueError):
            return False

    def memory(self) -> "tuple[int, int] | None":
        """이 잡의 프로세스들이 잡아 둔 메모리(커밋) - (지금, 가장 많았을 때) 바이트. 한도를 걸지 않은 잡에서도 재고, 나무가 다 끝난 뒤에도 가장 많았을 때를 안다. 잴 수 없으면 None."""
        if not self._handle:
            return None
        try:
            import ctypes

            info = (ctypes.c_ulonglong * 2)()                # JOBOBJECT_MEMORY_USAGE_INFORMATION {JobMemory, PeakJobMemoryUsed}
            if not _kernel32().QueryInformationJobObject(self._handle, _JOB_MEMORY_USAGE, ctypes.byref(info), ctypes.sizeof(info), None):
                return None
            return int(info[0]), int(info[1])
        except (OSError, AttributeError, TypeError, ValueError):
            return None

    def close(self) -> None:
        """핸들만 닫는다 — `kill_on_close` 로 만든 잡이 아니면 남은 프로세스는 그대로 산다. 몇 번 불려도 안전."""
        handle, self._handle = self._handle, None
        if handle:
            try:
                _kernel32().CloseHandle(handle)
            except OSError:
                pass


# ── 명령줄 길이 한도(A-4) ──────────────────────────────────────────────────
# `CreateProcess` 의 명령줄은 끝 NUL 포함 32,767 UTF-16 단위다(한국어는 글자당 1단위라 사실상 글자 수).
# 넘으면 `FileNotFoundError: [WinError 206] The filename or extension is too long` 이 나서 "설치 안 됨" 처럼
# 읽힌다(2026-09-25 실측: 32,600자 통과, 32,800자 실패). 프롬프트를 argv 로 넘기는 CLI(kimi·grok·agy·
# external)는 긴 채팅 이력·팬인 핸드오프에서 여기에 걸린다 — 실제 run 의 프롬프트가 이미 28,860자(agy)다.
# cmd.exe 를 거치면(못 펴는 shim) 8,191자다.
CMDLINE_MAX = 32766
CMD_EXE_MAX = 8190


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def command_line_problem(args: list[str], *, spare: int = 0) -> str | None:
    """이 argv 가 Windows 명령줄 한도를 넘으면 사람이 읽을 사유(무엇이 몇 자인지), 아니면 None. POSIX 는 None.
    `spare` 는 띄우는 쪽이 이 argv 밖에 더 넣는 글자 수다(가짜 터미널의 빈칸 하나)."""
    if not WINDOWS or not args:
        return None
    total = _utf16_len(subprocess.list2cmdline(args))
    via_cmd = Path(args[0]).suffix.lower() in _SHIM_SUFFIXES
    limit = (CMD_EXE_MAX if via_cmd else CMDLINE_MAX) - spare
    if total <= limit:
        return None
    longest = max(range(len(args)), key=lambda i: len(args[i]))
    route = " through cmd.exe" if via_cmd else ""
    return (f"Command line too long for Windows{route}: {total:,} characters (limit {limit:,}). "
            f"Argument #{longest} is {len(args[longest]):,} characters: this CLI takes the prompt as a "
            "command-line argument, so a prompt this long cannot be passed. Shorten the handoff or cap "
            "the incoming edges, or use an agent that reads the prompt from stdin (claude, codex, API).")


def unsafe_chars(args: list[str]) -> list[str]:
    """인자들에 든, cmd.exe 가 다시 해석할 문자(표시용으로 이스케이프한 목록). 없으면 빈 목록."""
    found = {c for a in args for c in a if c in UNSAFE_FOR_CMD}
    return sorted(c.encode("unicode_escape").decode("ascii") if c in "\r\n" else c for c in found)


def resolve(args: list[str]) -> list[str]:
    """실행 직전 argv 정규화. POSIX 에서는 항등이다.

    못 펴는 shim 은 cmd.exe 를 거칠 수밖에 없다 — 인자에 cmd.exe 가 다시 해석할 문자가 있으면
    **거부한다**(fail closed, 모듈 docstring). 없으면(고정 인자의 목록·버전 명령 등) 그대로 둔다.
    """
    if not WINDOWS or not args:
        return args
    if Path(args[0]).suffix.lower() not in _SHIM_SUFFIXES:
        return args
    if (unwrapped := unwrap(args)) is not None:
        return unwrapped
    bad = unsafe_chars(args[1:])
    if bad:
        raise UnsafeShimError(
            f"{args[0]} is a cmd shim that could not be unwrapped, and an argument contains "
            f"characters cmd.exe re-interprets ({' '.join(bad)}). Through cmd.exe the command "
            "line could be truncated, %VARIABLES% expanded, or text after & run as a command, "
            "so the call was refused."
        )
    return args
