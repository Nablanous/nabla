"""터미널에서 제자리로 도는 실행의 비용 문 (D320 HARD RULE · D842) - `nabla run` · `nabla resume` 과, `--here` 이거나 Nabla 가 꺼져 있을 때의 `nabla swarm run` · `nabla evals run`.

서버의 시작이 지나는 것과 **같은 문**(`spend_gate.admit`)이다. 종량 짝이 있으면 아무것도 시작하지 않고 Inbox 의 `Cost approvals` 에 승인 하나를 세운다. 사람이 브라우저에서 승인한 뒤
같은 명령을 다시 치면 그 승인의 최대 지출 안에서 돈다. 터미널에는 승인을 누를 자리가 없다 - 에이전트도 셸을 쥐므로 여기서 누를 수 있으면 승인이 아니다.

거절은 stderr 의 `✗` 한 줄과 종료 코드 2 다(`backend/cli.py` 의 `_execute`). 그 줄은 노드의 줄로 읽히지 않는다(불변식 6).
"""
from __future__ import annotations

from typing import Any, Optional

from backend import spend_gate

#: 이 길의 문 - 입구 대장(`spend_gate.ENTRANCES` 의 `run.terminal`)의 준비 상태가 읽는다
COST_DOOR = spend_gate.admit


class Refused(Exception):
    """시작하지 않는다 - 글은 터미널에 그대로 찍는 한 줄이다."""


class Door:
    """명령 하나의 비용 문. `check` 는 작업 폴더와 브랜치에 손대기 **앞**에서 묻고, `open` 은 러너를 돌리기 직전에 예약을 걸어 러너의 문맥(`RunSpend`)을 받고, `close` 는 run 이
    끝나면 정산해 남은 몫을 돌려준다. 셋 다 파일을 읽고 공식 로그인 상태를 물을 수 있어 스레드에서 부른다."""

    def __init__(self, **start: Any):
        self._start = start
        self._admitted: Any = None
        self._spend: Optional[spend_gate.RunSpend] = None

    def _ask(self, **phase: Any) -> Any:
        from backend.run_manager import RunRefused

        try:
            return COST_DOOR(**self._start, **phase)
        except RunRefused as exc:
            raise Refused(_line(exc)) from exc
        except Exception as exc:  # noqa: BLE001 — 장부나 승인을 읽고 쓰지 못했다. 얼마가 나갈지 모르는 채 시작하지 않는다
            raise Refused(f"Could not check what this run may spend ({type(exc).__name__}: {exc})") from exc

    def check(self) -> None:
        self._admitted = self._ask(phase="check")

    def open(self) -> Optional[spend_gate.RunSpend]:
        self._spend = self._ask(phase="start", admitted=self._admitted)
        return self._spend

    def close(self) -> None:
        """이 명령이 도중에 죽어 부르지 못하면 서버의 훑기(`spend_gate.sweep`)가 그 run 이 끝난 것을 보고 정산한다."""
        if self._spend is not None:
            self._spend.finish()


def _line(exc: Any) -> str:
    """서버가 화면에 보내는 문장 그대로다. 터미널에는 승인 카드가 없으므로 상한을 못 구하는 짝은 이름을 붙인다."""
    pair = exc.payload.get("pair")
    who = " · ".join(str(pair[k]) for k in ("agent_id", "harness", "model") if pair.get(k)) if isinstance(pair, dict) else ""
    return " ".join(f"{exc}{f' ({who})' if who else ''}".split())
