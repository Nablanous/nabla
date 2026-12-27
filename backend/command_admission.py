"""저장된 선언이 정한 명령을 띄우기 전에 읽는 앱 기본 문 - 서버를 띄우는 쪽이 거는 마지막 방어선이다 (모델 호출 입구를 닫은 채 뜨는 빌드가 쓴다).

`auth_probe`(로그인 상태 확인)와 `models_command`(모델 목록 새로 고침)는 모델 엔트리에 **선언된 argv** 를 그대로 띄운다. 엔트리는 `POST /api/registry/models` 폼으로
사용자가 등록할 수 있고 폼은 모르는 키를 그대로 통과시키므로(`storage._model_defaults`), 선언은 읽기 요청(`GET /api/registry/models` · 상태 조회 · 모델 목록 예열)이나
`Refresh models` 한 번에 실행된다. 첫 토큰이 엔트리의 `command` 와 같아야 한다는 검사(`model_refresh.list_decl`)는 나머지 인자가 무엇이든 막지 못한다 -
`claude -p "..."` 는 첫 토큰이 `claude` 인 목록 명령이다.

`ADMISSION` 이 없으면(공개 앱 기본) 아무것도 하지 않는다 - 지금과 같다. 있으면 띄우기 직전에 `ADMISSION(argv, source)` 를 부르고, 거절은 `OSError` 로 던진다 -
두 호출자(`availability._run_auth_probe` · `model_refresh._run_list_command`)가 모두 `OSError` 를 "못 물어봤다" / "목록 명령 실패" 로 접는다.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

#: `(argv, 출처)` -> None. 출처는 `auth_probe` 또는 `models_command`. 거절하려면 `OSError` 를 던진다.
ADMISSION: Optional[Callable[[Sequence[str], str], None]] = None


def admit(argv: Sequence[str], source: str) -> None:
    """선언된 명령을 띄우기 직전에 부른다. 문이 없으면 아무 일도 하지 않는다."""
    gate = ADMISSION
    if gate is not None:
        gate(list(argv), source)
