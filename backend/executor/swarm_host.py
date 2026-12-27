"""러너가 스웜(D765)을 품는 자리 — `TeamRunner` 가 물려받는다.

스웜의 일은 `swarm_engine.SwarmEngine` 이 하고, 러너가 아는 것은 여기 넷뿐이다: 어느 노드의 엔진이 지금 도는가 · 어느 호출을 엔진이 부렸는가 · 스웜 노드를 어떻게
시작하는가 · run.json 에 무엇을 적는가. 상태는 처음 읽을 때 생긴다 — 스웜이 없는 run 은 빈 칸도 갖지 않는다. 시험(D806)도 여기서 시작한다 — 그때는 호출마다 받는 문제가 다르다(`_questions`).
엔진이 없는 판(D807)에서는 검증이 스웜을 먼저 거절하므로 이 자리에 오지 않는다.
"""
from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING, Any, Callable, Optional

from backend import optional_modules, swarm

if TYPE_CHECKING:
    from backend import run_record
    from backend.executor.output_parser import ParsedOutput

SPOKEN = frozenset({"text", "say", "think", "tool", "write"})       # 모델이 낸 것 — 명령 목록이나 대기 표지는 말이 아니다


class SwarmHost:
    @cached_property
    def _swarms(self) -> dict[str, Any]:
        """지금 도는 엔진(노드 id → `SwarmEngine`) — 사람의 조작과 화면이 닿는 곳이다."""
        return {}

    @cached_property
    def _swarm_managed(self) -> set[str]:
        """엔진이 부린 호출의 인스턴스 id — 실패를 어디로 다시 보낼지는 엔진이 정하므로 러너의 재시도 · run 의 한도 판정에서 뺀다."""
        return set()

    @cached_property
    def _first_words(self) -> dict[str, Callable[[], None]]:
        """엔진이 부린 호출(인스턴스 id)에서 모델이 말을 시작하면 한 번 부를 것 — 그 계정이 이 호출을 받아 줬다는 뜻이다(D850)."""
        return {}

    @cached_property
    def _streams(self) -> dict[str, "run_record.Stream"]:
        """말을 따로 두는 호출(D851, 인스턴스 id)이 지금까지 흘린 말 — 호출이 끝나면 그 호출의 폴더에 적고 여기서 뺀다."""
        return {}

    def _heard(self, nid: str, kind: str) -> None:
        if kind in SPOKEN and (tell := self._first_words.pop(nid, None)) is not None:
            tell()

    @cached_property
    def _questions(self) -> dict[str, str]:
        """시험을 치르는 호출(인스턴스 id)이 받은 문제 — 그 호출에는 run 의 질문 대신 이것이 과제이고, 기억은 싣지 않는다."""
        return {}

    async def _run_swarm(self, node: dict[str, Any], iteration: int, input_context: str, task_notes: Optional[list[str]],
                         aggregation_from: Optional[str], aggregation_inputs: Optional[dict[str, str]]) -> "ParsedOutput":
        """스웜 노드 한 번 — 이 노드 하나가 일을 나눠 일꾼들에게 맡기고 합친다. 일꾼 · 코디네이터의 호출은 저마다 `_run_node` 로 다시 들어온다."""
        spec = swarm.spec_of(node)
        engine = optional_modules.lazy("backend.evaluation.engine").ExamEngine if spec is not None and spec.exam else optional_modules.lazy("backend.executor.swarm_engine").SwarmEngine
        return await engine(self, node, iteration, input_context, task_notes,
                            aggregation_from=aggregation_from, aggregation_inputs=aggregation_inputs).run()

    def _wake_swarms(self) -> None:
        """자리가 나기를 기다리던 엔진을 깨운다 — 중지가 그 기다림 뒤에 걸리지 않게."""
        for engine in list(self._swarms.values()):
            engine.wake()

    def _swarm_summaries(self) -> list[dict[str, Any]]:
        """run.json 의 `swarms` 칸 — 끝난 스웜은 실행 기록에서, 도는 스웜은 엔진에서 읽는다."""
        done = [ex["swarm"] for ex in self.node_executions if isinstance(ex.get("swarm"), dict)]      # type: ignore[attr-defined]
        return done + [{**engine.summary(), "path": str(engine.record_file)} for engine in self._swarms.values()]
