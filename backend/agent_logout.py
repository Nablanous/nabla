"""앱 안 Sign out - Providers 의 구독 · 계정 줄이 그 등록의 공식 로그아웃 하위 명령을 한 번 돌린다(`POST /api/registry/roster/{agent_id}/logout`).

로그인(`agent_login`)은 사람이 답하는 PTY 세션이지만 로그아웃은 묻는 것 없이 끝나는 짧은 명령이라 공식 상태 명령(`accounts.identity`)과 같은
`run_sync` 로 돌린다 - 창 없음, stdin 없음, 출력은 메모리의 파이프로만 받고 읽지 않고 버린다. 규칙은 로그인과 같다.

1. argv 는 고정 표(`agent_installers.LOGOUT_COMMANDS`)뿐이다. manifest 의 command · args 와 요청 본문은 쓰지 않고 셸을 거치지 않는다 - 네이티브 실행 파일이거나
   `_winexec.unwrap` 이 편 shim 만 띄운다(`_direct`). 로그인의 cmd.exe 물러남은 여기 없다.
2. env 는 `clean_env()` 에 그 등록의 검증된 계정 폴더만 더한다(`agent_login.profile_env`) - 다른 계정 폴더나 기본 프로필을 지우지 않게. 서버 환경에서 물려받은
   프로필 값과 작업 폴더(홈)도 절대 로컬 경로여야 한다(`agent_login.local_path`).
3. 자격 파일은 열지 않는다. 자격을 지우는 것은 벤더 CLI 의 일이다.
4. 끝나면 성공 여부와 상관없이 그 등록의 선언 프로브 · 공식 상태 캐시를 비운다(`agent_login.auth_changed`) - 다음 상태 조회가 CLI 에 다시 묻는다.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from backend import _winexec, agent_login, api_errors, harness_catalog, hostpath

_log = logging.getLogger("nabla.agent_logout")

# 로그아웃 명령의 상한(초) - 공식 상태 명령(`identity._TIMEOUT`)과 같다. 넘기면 `run_sync` 가 프로세스 트리를 끝낸다
TIMEOUT = 15.0


def _direct(argv: list[str]) -> list[str]:
    """cmd.exe 없이 띄울 argv. 못 펴는 `.cmd` · `.bat` 은 `run_sync` 가 cmd.exe 로 띄우고, 그 shim 은 프로필 env 를 바꿔 다른 계정을 로그아웃시킬 수 있어 거절한다.
    편 결과도 다시 shim 이면 거절하고, Windows 에서는 `.exe` · `.com` 만 띄운다."""
    if Path(argv[0]).suffix.lower() in _winexec._SHIM_SUFFIXES:
        argv = _winexec.unwrap(argv) or []
    suffix = Path(argv[0]).suffix.lower() if argv else ""
    if not argv or suffix in _winexec._SHIM_SUFFIXES or (_winexec.WINDOWS and suffix not in _winexec._DIRECT_TARGETS):
        raise ValueError("This agent's CLI is installed as a command script Nabla cannot open directly, so sign out in a terminal instead")
    return argv


def logout(doc: dict) -> None:
    """그 등록의 공식 로그아웃 하위 명령을 한 번 돌린다. 블로킹이다(라우트는 스레드에서 부른다). 못 돌렸거나 0 이 아닌 종료 코드면 ValueError 다."""
    from backend.executor.adapters.cli_common import run_sync

    selected = agent_login.logout_command_for(doc)
    if not selected:
        raise ValueError("No documented local sign-out command is available for this agent")
    vendor, fixed = selected
    hostpath.refresh_path()
    path = harness_catalog.installed_path(fixed[0])
    if not path:
        raise ValueError("Install this agent's official CLI before signing out")
    argv = _direct([path, *fixed[1:]])
    cwd = Path.home()
    if not agent_login.local_path(str(cwd)):
        raise ValueError("Sign-out needs a local home folder (a network drive, or a link to a network share, is not supported)")
    env = agent_login.profile_env(doc, vendor)
    try:
        code = run_sync(argv, timeout=TIMEOUT, env=env, cwd=cwd).returncode
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        _log.warning(
            "agent sign-out command could not run (agent_id=%s, %s): %s",
            doc.get("id"), type(exc).__name__, api_errors.redact_log_text(str(exc)),
        )
        raise ValueError("Could not sign out. Try again.") from None
    finally:
        agent_login.auth_changed(str(doc.get("id") or ""), vendor, env)
    if code != 0:
        _log.warning("agent sign-out command failed (agent_id=%s, exit_code=%s)", doc.get("id"), code)
        raise ValueError("Could not sign out. Try again.")
