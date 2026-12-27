"""Windows 가 이름만 받은 프로그램을 지금 폴더에서 찾지 않게 한다(D821).

`CreateProcess` · `shutil.which` · cmd.exe · Node 의 `spawn` 은 PATH 보다 지금 폴더를 먼저 본다. 남이 준 폴더에 `git.exe` 나 `claude.cmd` 가 들어 있으면 그 폴더에서 부른 `git` 이
그 파일이 된다. 환경 변수 하나가 넷을 모두 끈다 - Windows 는 값을 보지 않고 비어 있지 않은지만 본다.

`backend/__init__.py` 가 부르므로 서버 · CLI · MCP 서버가 모두 켜고 뜬다. Nabla 가 띄우는 에이전트도 물려받는다 - npm 으로 깐 에이전트의 `.cmd` 가 안에서 `node` 를 이름으로 부른다.
사람의 셸과 사람이 적은 준비 명령은 받지 않는다(`without`): cmd.exe 에서 폴더의 `build.bat` 을 `build` 로 부르는 것은 그 사람의 습관이다. 엔진은
`runtime/apps/server/src/nabla/programLookup.ts` 가 같은 이름과 값으로 켠다.
"""
from __future__ import annotations

import os
from typing import Mapping

NAME = "NoDefaultCurrentDirectoryInExePath"
#: Nabla 가 켰다는 표지 - 사람이 스스로 켜 둔 것(다른 값)은 그 사람의 셸에도 남는다
OURS = "nabla"


def install() -> None:
    if not os.environ.get(NAME):
        os.environ[NAME] = OURS


def without(env: Mapping[str, str]) -> dict[str, str]:
    """Nabla 가 켠 스위치만 뺀 사본. Windows 의 이름은 대소문자를 가리지 않는다."""
    return {name: value for name, value in env.items() if value != OURS or name.upper() != NAME.upper()}
