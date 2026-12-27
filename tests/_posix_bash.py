"""`bash -n` 으로 구문을 재는 시험들이 쓸 bash 를 찾는다."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def posix_bash() -> str | None:
    """`bash -n` 을 돌릴 POSIX bash. Windows 에서는 Git for Windows 의 bash 만 쓴다 - System32 의 `bash.exe` 는 WSL 을 띄우고 `C:/` 경로를 읽지 못한다."""
    if sys.platform != "win32":
        return shutil.which("bash")
    git = shutil.which("git")
    if git is None:
        return None
    resolved = Path(git).resolve()
    for root in (resolved.parent.parent, resolved.parent.parent.parent):                # Git/cmd/git.exe · Git/mingw64/bin/git.exe
        candidate = root / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None
