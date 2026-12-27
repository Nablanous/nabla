"""Claude PTY 노드의 폴더 신뢰 — Nabla 가 만든 스크래치에서만 신뢰 창을 건너뛰게 한다 (D450).

claude 는 처음 보는 폴더마다 신뢰 창(`Quick safety check: Is this a project you created or one you trust? … Yes, I trust this
folder`)을 띄우고, 그 창은 argv 로 준 프롬프트까지 가로막는다 — 타이핑 가드(`_dialog_on_screen`)는 타이핑 모드에서만 돌아 닿지 않고,
노드는 창이 열린 채 기다리다 실패한다. 예전에는 스크래치 뿌리를 사용자가 한 번 신뢰해 둔 것에 기댔으나(D111) 새 설치 · 새 기계 ·
계정별 뿌리(D147)에서는 성립하지 않는다.

신뢰는 claude 의 설정 파일이 아니라 **환경변수**로 준다: `CLAUDE_CODE_SANDBOXED=1`. 2.1.302 의 claude 는 이 변수가 있으면 작업 폴더 신뢰
검사를 참으로 읽어 창을 띄우지 않는다(합성 설정 + 가짜 자격으로 실제 TUI 를 띄워 화면을 읽어 확인했다 — 변수가 없으면 창이 뜨고 있으면
바로 메인 화면이다). 그래서 설정 폴더를 바꾸지 않고, 사용자의 설정 · 자격 · 대화 기록을 읽지도 쓰지도 않으며, 정리할 것이 없다.
(실행별 `CLAUDE_CONFIG_DIR` 사본에 그 폴더만 신뢰로 적는 길은 쓰지 않는다 — 2.1.302 의 코드를 읽어 본 바로는 claude 가 자격 파일을 임시 파일 +
이름 바꾸기로 써서 링크로 공유한 자격이 첫 갱신 때 끊기고, 쓰기 잠금도 설정 폴더마다 따로 잡아 개인 세션과 어긋난다. 닫힌 PR #36 이 그 길이었다.)

⚠️ 이 변수는 문서화되지 않은 호스트용 신호("신뢰 경계는 바깥의 샌드박스다")다. 이 모듈이 지키는 경계는 둘이다.
- Nabla 가 만든 노드 작업 폴더(스크래치 뿌리 **아래**)만 — 사용자가 고른 폴더(D16)도 뿌리 자신도 아니다.
- 그 폴더나 조상(스크래치 안)에 프로젝트 쪽 Claude 설정(`.mcp.json`, `.claude/settings*.json`)이 있으면 주지 않는다 — 신뢰는 그 MCP 서버 ·
  훅을 함께 켜므로 Nabla 가 비워 만든 폴더가 아니면 사람의 결정이다.
변수가 효력을 잃는 판(그 변수를 모르는 claude)에서는 창이 다시 뜨고, 노드는 종전처럼 `pty: waiting on a dialog` 로 멈춘다 — 더 나빠지지 않는다.
"""
from __future__ import annotations

import os
from pathlib import Path

from backend import hostpath

#: claude 가 "신뢰 경계는 바깥에 있다" 로 읽는 환경변수 — 작업 폴더 신뢰 검사만 참이 된다(2.1.302 에서 확인).
TRUST_ENV = "CLAUDE_CODE_SANDBOXED"
#: 프로젝트 쪽 설정 — 있으면 사람이 폴더를 신뢰할지 정한다(MCP 서버 · 훅이 같이 켜진다).
_PROJECT_CONFIG = (".mcp.json", ".claude/settings.json", ".claude/settings.local.json")


def is_scratch(cwd: Path) -> bool:
    """Nabla 가 만든 노드 작업 폴더(스크래치 뿌리 **아래**)인가 — 사용자가 고른 폴더(D16)도, 뿌리 자신도 아니다."""
    try:
        return bool(Path(cwd).resolve().relative_to(Path(hostpath.scratch_root()).resolve()).parts)
    except (OSError, ValueError, TypeError):
        return False


def has_project_config(cwd: Path) -> bool:
    """스크래치 조상에 프로젝트 쪽 Claude 설정이 있나. 내용을 읽어 추측하지 않고 있는지만 본다(깨진 링크도 있는 것이다)."""
    root = Path(hostpath.scratch_root()).resolve()
    here = Path(cwd).resolve()
    for directory in (here, *here.parents):
        for name in _PROJECT_CONFIG:
            candidate = directory / name
            if candidate.exists() or candidate.is_symlink():
                return True
        if directory == root:
            break
    return False


def without_trust_env(env: dict[str, str], *, fold_case: bool | None = None) -> dict[str, str]:
    """`env` 에서 신뢰 표지를 모든 표기로 뺀 사본 — 부모가 물려준 값이 이번 호출의 판정을 가리지 못하게 한다.

    Windows 의 환경변수 이름은 대소문자를 가리지 않아 `claude_code_sandboxed` 도 같은 변수다(호출자가 준 env 나 카탈로그 행의 env 에
    소문자로 적혀 오면 자식은 그것을 읽는다). POSIX 에서는 이름이 정확히 같을 때만 같은 변수다. 입력은 건드리지 않는다."""
    fold = (os.name == "nt") if fold_case is None else fold_case
    return {k: v for k, v in env.items() if not (k == TRUST_ENV or (fold and k.upper() == TRUST_ENV))}


def claude_trust_env(cwd: Path) -> dict[str, str]:
    """`cwd` 에서 띄우는 claude 의 env 에 얹을 신뢰 표지 — Nabla 스크래치이고 프로젝트 쪽 설정이 없을 때만 `{TRUST_ENV: "1"}`, 아니면 `{}`."""
    if is_scratch(cwd) and not has_project_config(cwd):
        return {TRUST_ENV: "1"}
    return {}
