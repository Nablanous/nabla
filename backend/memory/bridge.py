"""노드의 기억 다리를 띄우는 진입 파일(D175) — `python -I <이 파일의 절대 경로> --agent-session --server <URL>`.

`python -m backend.mcp.task_server` 로 띄우면 파이썬이 현재 폴더를 `sys.path` 맨 앞에 둔다. 벤더 CLI 는 다리를 노드의 작업 폴더에서
띄우므로 그 폴더에 `backend` 패키지가 있으면(흔한 이름이다) Nabla 의 것 대신 그것을 불러온다 — 기억 열쇠와 실제 `NABLA_ROOT` 를 받은
프로세스에서 인증 · 범위 검사가 시작되기도 전에 작업 폴더의 코드가 돈다(교차 검토 Codex P1-1 · Cursor 보안 검토, 2026-10-13).

그래서 러너는 이 파일을 격리 모드(`-I`)로 띄운다(`keys.bridge_server`) — 현재 폴더도 스크립트 폴더도 경로에 넣지 않고 `PYTHON*` 환경변수와
사용자 site-packages 를 무시한다. 이 파일은 표준 라이브러리만 읽고, Nabla 의 뿌리(이 파일에서 두 단계 위)를 경로 맨 앞에 박은 뒤 서버
모듈을 `-m` 과 같은 방식(`runpy`)으로 돌린다. 데스크톱 설치본의 인터프리터는 `._pth` 로 이미 격리돼 있고 그 파일의 앱 경로가 같은 뿌리다(D145).
"""
import runpy
import sys
from pathlib import Path

#: Nabla 의 뿌리 — `backend` 패키지가 든 폴더
ROOT = Path(__file__).resolve().parents[2]
MODULE = "backend.mcp.task_server"


def main() -> None:
    sys.path.insert(0, str(ROOT))
    runpy.run_module(MODULE, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
