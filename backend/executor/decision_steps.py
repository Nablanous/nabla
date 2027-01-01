"""팀의 Decision 단계. 입력은 한 칸에만 넣고 경로에는 세 낱말만 남긴다."""
from __future__ import annotations

import asyncio
import hashlib
import json

from backend import atomic_io, decision_tools, permissions, studio_tools

CHECKPOINT = "decision-steps.json"


class Refused(ValueError):
    """실행 기록에 남겨도 되는 고정된 까닭만 담는다."""


def _check(node, spec):
    card = studio_tools.read(spec["tool"])
    if (card["operation"] != "decision" or node.get("agent_ref") not in card["attachedAgentIds"]
            or card["version"] != spec["version"]):
        raise Refused("decision_unavailable")
    question = card["decision"]
    if question["type"] == "choice" and spec.get("equals") in question["options"]:
        return
    if question["type"] != "predicate" or "equals" in spec:
        raise Refused("invalid_decision")


async def evaluate(runner, node, iteration, text):
    spec = node["decision"]
    if (runner.mock_headless or runner.memory_owner or getattr(runner, "platform_agent", None)
            or permissions.is_read_only(runner._node_granted(node)) or runner._network_request(node)[0] is False):
        raise Refused("decision_denied")
    try:
        await asyncio.to_thread(_check, node, spec)
        # 회차의 판정은 재개한 실행에도 이어진다. 글, 붙인 대상이나 도구가 바뀐 경우에만 다른 판정이다.
        source = [node["id"], iteration, node["agent_ref"], spec, text]
        key = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        previous = runner.decision_steps.get(key)
        if previous in ("yes", "no", "unsure"):
            return previous
        if previous is not None:
            raise Refused("decision_interrupted")
        # 저장된 답에는 새 전송 권한이 필요 없다. 새 요청은 승인 대기 전후로 출처를 확인한다.
        local = runner.local_cli_decisions and runner.mode == "cli" and not getattr(runner, "origin", None)
        if not (local or await asyncio.to_thread(runner._decision_origin)):
            raise Refused("decision_denied")
        permission = await runner._ask_permission(
            {"source": "node", "tool": "Start node", "permission": runner._node_permission(node),
             "arguments": {**runner._start_ask(node), "decision": spec["tool"]}}, node, iteration)
        if permission.get("state") != "allowed":
            raise Refused("permission_denied")
        if not local and not await asyncio.to_thread(runner._decision_origin):
            raise Refused("decision_denied")
        if key in runner.decision_steps:
            raise Refused("decision_interrupted")
        runner._charge()
        # 전송 중 죽으면 다시 청구하지 않는다. 다른 단계의 판정과 함께 원자적으로 쓴다.
        runner.decision_steps[key] = "evaluating"
        atomic_io.write_json(runner.run_dir / CHECKPOINT, runner.decision_steps)
        call = studio_tools.ToolCall(arguments={"input": text}, baseVersion=spec["version"])
        try:
            result = await asyncio.to_thread(studio_tools.call, spec["tool"], call, allow_decision=True,
                                             stop_requested=lambda: runner.stop_requested)
        except decision_tools.StoppedBeforeSend:
            from backend.executor.team_runner import STOPPED_ERROR, RunAborted

            # 전송하지 않은 이 회차만 되돌린다. 병렬 단계가 남긴 답은 보존한다.
            runner.call_count -= 1
            del runner.decision_steps[key]
            atomic_io.write_json(runner.run_dir / CHECKPOINT, runner.decision_steps)
            raise RunAborted(STOPPED_ERROR) from None
        answer = result["output"]
        route = "unsure" if answer["status"] == "unsure" else "yes" if answer["value"] == spec.get("equals", True) else "no"
        runner.decision_steps[key] = route
        atomic_io.write_json(runner.run_dir / CHECKPOINT, runner.decision_steps)
        return route
    except Refused:
        raise
    except decision_tools.Failure as exc:
        raise Refused(exc.detail["code"]) from None
    except (KeyError, ValueError, OSError, TimeoutError):
        raise Refused("decision_unavailable") from None
