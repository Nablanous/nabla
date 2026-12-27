"""Mock 어댑터 — CLI 없이 team_runner 를 결정론적으로 테스트한다.

각 노드의 output_contract/output_schema 에 맞는 그럴듯한 출력을 만든다. 특수 케이스:
  - 판정(output_schema 에 'verdict'): 1회차는 **부정 쪽**, 2회차부터 **종료 쪽**(루프 1회 유발). 열거 힌트
    (`pass|fail`·`retry|stop`)가 있으면 그 대안 안에서 고른다 — 종료 어휘는 `_TERMINAL` 이다.
  - 열거 힌트(`a|b`)가 붙은 다른 필드는 첫 대안(러너가 D116 으로 집합 밖 값을 parse_error 로 보므로)
  - 산문 노드의 역할 지시에 `<<표지>>` 가 있으면 2회차부터 답 마지막 줄에 그 표지를 단독으로 낸다(텍스트 술어 루프 종료)
  - leader(output_schema 에 'subtasks'): 1회차 분해(subtasks 2개) → 2회차 통합(final_answer)
  - worker 템플릿(output_schema 에 'result'): 받은 subtask 를 에코
  - 스웜의 계획(D765, `swarm_plan.plan_schema`): 조각 다섯 — 넷은 서로 독립이고 마지막 하나는 앞의 둘을 기다린다. 목표 확인(D808)에는 모두 이뤘다고 답한다
  - 설계 어시스턴트의 턴: 흉내는 공급자가 가진다. 기본 응답기는 이음매(`design_assistant.current()`)의 `mock_turn(spec, prompt)` 에,
    도구 턴(D125)은 `mock_tool_turn(prompt, spec, on_progress)` 에 먼저 묻고, None 이면(공급자가 없는 판 포함) 아래 일반 응답으로 간다 —
    격리 mock 인스턴스의 Chat → Team e2e 가 쓴다

테스트는 `scripted`(node_id → [raw, ...]) 로 노드별 응답을 완전히 지정할 수도 있다.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

from backend import design_assistant, swarm
from backend.aggregation import SCORE_MAX
from backend.executor.adapters.base import DEFAULT_PERMISSION, NETWORK_NA, Adapter, AdapterResult
from backend.executor.output_parser import enum_values

# 판정 열거의 **종료 쪽** 낱말 — 이것이 나오면 루프가 멈추는 쪽이다(pass·stop·approve·done·accept 계열).
_TERMINAL = frozenset({"pass", "passed", "stop", "approve", "approved", "done", "accept", "accepted"})
# 판정으로 읽히는 필드 이름 — 여기만 "1회차 부정 → 이후 종료" 를 따른다. 나머지 열거 필드는 첫 대안이다.
_VERDICT_KEYS = frozenset({"verdict", "decision", "judgement", "judgment"})
_MARKER = re.compile(r"<<[A-Za-z0-9_]+>>")


def _pick_enum(key: str, alts: list[str], idx: int) -> str:
    if key in _VERDICT_KEYS:
        terminal = [a for a in alts if a.lower() in _TERMINAL]
        negative = [a for a in alts if a.lower() not in _TERMINAL]
        if terminal and negative:
            return negative[0] if idx == 0 else terminal[0]
    return alts[0]


def _fill_schema(schema: dict[str, Any], node_id: str, idx: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, hint in schema.items():
        alts = enum_values(hint)
        if alts:
            out[key] = _pick_enum(key, alts, idx)
            continue
        h = str(hint).lower()
        if "list" in h:
            out[key] = [f"{key}-item"]
        elif "int" in h or "num" in h:
            out[key] = 1
        else:
            out[key] = f"{node_id}:{key}#{idx}"
    return out


def _aggregate_answer(node_spec: dict[str, Any]) -> str:
    """집계 노드(D563) — 살아 있는 후보를 다 만점으로 매기고 다음 단계로 간다. 되돌림은 scripted 로 잰다."""
    decl = node_spec["aggregate"]
    scores = {c["id"]: SCORE_MAX for c in decl["criteria"]}
    answer = {"scores": [{"candidate": name, "scores": scores, "why": "mock", "duplicate_of": ""} for name in node_spec["_live_candidates"]],
              "decision": "advance", "summary": "mock summary", "feedback": ""}
    if decl.get("mode") == "merge":
        answer["merged"] = "mock merged result"
    return json.dumps(answer, ensure_ascii=False)


def _is_conductor_schema(schema: dict[str, Any]) -> bool:
    """컴파일러가 지은 지휘자의 스키마인가 — 러너가 덧붙이는 `release`(D559, 값은 정확히 `["str"]`)를 빼면 `orchestration.conductor_schema` 와 값까지
    같아야 한다. 지휘자 칸을 품은 채 다른 칸(`next` 따위)을 더하거나 `release` 를 자기 계약으로 쓰는 고정 워크플로의 감독자는 아니다(교차 검토 7 · 8 ·
    9회차 P2 — 그 감독자의 분기 칸을 지웠다)."""
    from backend import orchestration

    call = schema.get("call")
    if not isinstance(call, dict):
        return False
    core = dict(schema)
    if core.get("release") == ["str"]:
        core.pop("release")
    return core == orchestration.conductor_schema(list(call))


def _conductor_answer(keys: list[str], idx: int, model_id: str) -> dict[str, Any]:
    plan = [("solo", keys[:1]), ("review", keys[1:2])][:max(1, min(2, len(keys)))]
    pattern, picked = plan[idx] if idx < len(plan) else ("finish", [])
    return {
        "pattern": pattern,
        "call": {k: k in picked for k in keys},
        "brief": {k: (f"mock brief for {k}" if k in picked else "") for k in keys},
        "reason": f"mock conductor round {idx + 1}",
        "answer": "" if picked else f"[{model_id}] mock final answer from the conductor",
    }


def _swarm_answer(schema: dict[str, Any]) -> Optional[dict[str, Any]]:
    """스웜의 엔진이 묻는 둘(D765) — 계획과 목표 확인. 일반 갈래가 채우면 조각 목록이 글 하나라 나눌 것이 없는 과제로 읽힌다. 엔진이 없는 판에는 이 물음이 오지 않는다."""
    if not swarm.available():
        return None
    from backend import swarm_plan

    if schema == swarm_plan.JUDGE_SCHEMA:
        return {"points": [{"n": n, "state": swarm.MET, "why": "mock check"} for n in range(1, swarm.MAX_DONE + 1)]}
    if set(schema) != set(swarm_plan.plan_schema(())):
        return None
    items = [{"id": f"part-{n}", "title": f"Part {n}", "task": f"mock piece {n} of the task", "accept": "", "needs": [], "worker": "", "kind": "", "size": "m"}
             for n in range(1, 5)]
    items.append({**items[0], "id": "part-5", "title": "Part 5", "task": "mock piece that builds on parts 1 and 2", "needs": ["part-1", "part-2"], "size": "s"})
    return {"approach": "mock plan: four independent parts and one that builds on two of them", "shared": "", "items": items, "merge": "", "answer": ""}


def default_responder(prompt: str, node_spec: dict[str, Any], idx: int, model_id: str) -> str:
    nid = node_spec.get("id", "node")
    contract = node_spec.get("output_contract", "prose")
    schema = node_spec.get("output_schema") or {}

    # 설계 턴 — 공급자의 흉내(없으면 None). 격리 mock 인스턴스에서 Chat → 계획 → 승인 → Team·Agents 를 모델 없이 잰다
    platform_answer = design_assistant.current().mock_turn(node_spec, prompt)
    if platform_answer is not None:
        return platform_answer

    if node_spec.get("_live_candidates") is not None:
        return _aggregate_answer(node_spec)

    if contract == "structured_json":
        # 동적 팀의 지휘자(D644) — 0회차 solo(첫 멤버) → 1회차 review(둘째 멤버) → finish. 셋째부터의 멤버는 부르지 않는다
        # (풀을 다 쓰지 않는 모습). 중첩된 `call` 칸은 아래 감독자 갈래의 `_fill_schema` 가 채우지 못해 아무도 부르지 않았다. 컴파일러가 지은 지휘자의
        # 스키마만 받는다 — `call` 칸이 객체인 고정 워크플로의 감독자는 아래 갈래로 간다(교차 검토 7회차 P2)
        if node_spec.get("dispatch") and _is_conductor_schema(schema):
            return json.dumps(_conductor_answer(list(schema["call"]), idx, model_id), ensure_ascii=False)
        # 감독자(D137): 선택지를 차례로 고른다 — 0회차 첫 담당 → 다음 담당 → … → 마지막 선택지(보통 done)에서 멈춘다.
        # 첫 대안만 고르면 mock 인스턴스의 감독자가 한 담당만 부르다 예산을 다 쓴다(담당을 바꾸는 모습을 볼 수 없다).
        if node_spec.get("dispatch"):
            obj = _fill_schema(schema, nid, idx)
            for key, hint in schema.items():
                alts = enum_values(hint)
                if alts:
                    obj[key] = alts[min(idx, len(alts) - 1)]
            return json.dumps(obj, ensure_ascii=False)

        if (swarm_answer := _swarm_answer(schema)) is not None:
            return json.dumps(swarm_answer, ensure_ascii=False)

        # 라우터(output_schema 에 'route', D33): 힌트 문자열의 첫 대안을 선택
        # (예: "question|simple_edit|precision" → question). 테스트는 scripted 로 지정.
        if "route" in schema:
            alts = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", str(schema.get("route") or ""))
            obj = _fill_schema(schema, nid, idx)
            obj["route"] = alts[0] if alts else "simple"
            obj["reason"] = "mock routing"
            return json.dumps(obj, ensure_ascii=False)

        # 판정: 1회차 부정 쪽 → 이후 종료 쪽. 열거 힌트가 없는 옛 스키마는 fail → pass.
        if "verdict" in schema:
            obj = _fill_schema(schema, nid, idx)
            alts = enum_values(schema.get("verdict"))
            verdict = _pick_enum("verdict", alts, idx) if alts else ("fail" if idx == 0 else "pass")
            obj["verdict"] = verdict
            if verdict.lower() in _TERMINAL:
                obj.update({"failed_items": [], "feedback": "mock: pass."})
            else:
                obj.update({"failed_items": ["numerical_check"],
                            "feedback": "mock: calculation is wrong — redo the arithmetic."})
            return json.dumps(obj, ensure_ascii=False)

        # leader: 1회차 분해 → 2회차 통합
        if "subtasks" in schema:
            if idx == 0:
                obj = {"subtasks": ["mock part A", "mock part B"], "final_answer": ""}
            else:
                obj = {"subtasks": [], "final_answer": f"[{model_id}] mock merged answer (call#{idx})"}
            return json.dumps(obj, ensure_ascii=False)

        # worker 템플릿 등 일반 structured
        obj = _fill_schema(schema, nid, idx)
        if "result" in obj:
            obj["result"] = f"[{model_id}] {nid} mock result (call#{idx})"
        return json.dumps(obj, ensure_ascii=False)

    # prose — 역할 지시가 `<<표지>>` 를 답 마지막 줄에 내라고 하면(텍스트 술어 루프, D15·S6) 2회차부터 낸다.
    # 그래야 mock 실행의 텍스트 술어 루프가 상한 전에 끝난다(판정 열거의 "1회차 부정 → 이후 종료" 와 같은 규칙).
    text = f"[{model_id}] {nid} prose answer (call#{idx})."
    marker = _MARKER.search(str(node_spec.get("role_prompt") or ""))
    if marker and idx >= 1:
        text += "\n" + marker.group(0)
    return text


# Trace E2E 전용(D588) — (기다릴 초, 진행 조각). 생각 → 읽기와 결과 → 1초 넘는 모델 틈 → 셸과 결과. 길이는 러너가 받은 시각으로 계산된다
_TRACE_STEPS = (
    (0.6, {"kind": "think", "text": "Plan: read the notes, then run the check.\n\nThe check prints one word."}),
    (0.0, {"kind": "tool", "tool": "Read", "target": "notes.txt", "call_id": "trace-read"}),
    (0.3, {"kind": "result", "call_id": "trace-read", "ok": True, "text": "alpha\nbeta\ngamma", "lines": 3}),
    (1.3, {"kind": "tool", "tool": "Bash", "target": "echo nabla-check", "desc": "Print the check word", "call_id": "trace-bash"}),
    (1.8, {"kind": "result", "call_id": "trace-bash", "ok": True, "text": "nabla-check", "lines": 1, "exit_code": 0}),
)


async def _trace_steps(on_progress: Callable[[dict], None], nid: Any) -> None:
    for wait, event in _TRACE_STEPS:
        if wait:
            await asyncio.sleep(wait)
        try:
            on_progress({**event, "node": nid})
        except Exception:  # noqa: BLE001 — 표시 콜백이 mock 을 죽이면 안 된다
            pass


class MockAdapter(Adapter):
    # 모형 자신은 네트워크를 쓰지 않는다. ⚠️ 러너는 수준을 **모델 엔트리의 어댑터**에서 읽는다(`adapters.network_enforcement`) — mock 인스턴스에서도 엔트리가 가리키는
    # 벤더의 수준이 기록되고 안내가 난다(권한의 `permission_enforcement` 와 같다). 이 선언은 MockAdapter 를 엔트리로 직접 가리키는 시험의 값일 뿐이다(D403)
    network_levels = NETWORK_NA

    def __init__(
        self,
        model_entry: dict[str, Any],
        *,
        responder: Optional[Callable[..., str]] = None,
        scripted: Optional[dict[str, list[str]]] = None,
        fail_nodes: Optional[set[str]] = None,
        hang_nodes: Optional[set[str]] = None,
    ):
        super().__init__(model_entry)
        self._responder = responder or default_responder
        self._scripted = scripted or {}
        self._fail_nodes = fail_nodes or set()
        self._hang_nodes = hang_nodes or set()
        self._counts: dict[str, int] = {}

    async def call(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        resume_token: Optional[str] = None,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> AdapterResult:
        self.last_system_prompt = system_prompt  # 테스트 검증용 — mock 은 실제로는 무시
        # 인스턴스 id(worker#0) 는 베이스(worker)로 카운트/스크립트 매칭
        nid = node_spec.get("id", "node")
        base = nid.split("#", 1)[0]
        idx = self._counts.get(base, 0)
        self._counts[base] = idx + 1

        # 승인 카드 E2E 전용 표지. 실제 어댑터와 서비스에는 이 분기가 없다.
        approve = node_spec.get("_approval_request")
        if os.environ.get("NABLA_MOCK") and "#approval-tool" in prompt and approve:
            action = {"source": "mcp", "tool": "delete_file", "server": "mock-files",
                      "paths": [str(workspace_dir / "preview.txt")], "annotations": {"destructiveHint": True},
                      "arguments": {"path": str(workspace_dir / "preview.txt")}}
            if on_progress:
                on_progress({"kind": "tool", "tool": "delete_file", "target": str(workspace_dir / "preview.txt")[:120],
                             "detail": action, "action": action})
            decision = await approve(action)
            if decision.get("state") != "allowed":
                return AdapterResult(text="", duration=0, ok=False, error="permission_denied")

        # Trace E2E 전용 표지(D588) — 생각 · 도구 · 결과를 시각 차이를 두고 낸다. 실제 어댑터와 서비스에는 이 분기가 없다
        if os.environ.get("NABLA_MOCK") and "#trace-steps" in prompt and on_progress:
            await _trace_steps(on_progress, nid)

        # 화면 관전용 지연(S2, 2026-09-04). 응답이 0.001초면 노드가 `running` 에 머무는 시간이 한
        # 프레임보다 짧아 React 가 running·done 을 한 번에 커밋한다 — Playwright 가 타일의
        # `data-state="running"` 을 볼 수 없다. `NABLA_MOCK=1` backend 를 띄울 때 초 단위로 준다.
        # env 가 없으면 0 이라 pytest 의 mock 실행 시간은 그대로다.
        delay = float(os.environ.get("NABLA_MOCK_DELAY", "0") or 0)
        if delay > 0:
            await asyncio.sleep(delay)

        if base in self._hang_nodes:
            await asyncio.sleep((timeout or 1) + 5)  # 타임아웃 유발용

        if base in self._fail_nodes:
            return AdapterResult(text="", duration=0.0, ok=False, error="mock forced failure", raw="")

        # 모델 폴리백 테스트용 submodel 마커 — 활성 model_ref 의 submodel 이 아래 값이면
        # 노드/프롬프트와 무관하게 결정론적 실패(주 모델만 실패시키는 시나리오 가능)
        sub = (node_spec.get("model") or {}).get("submodel")
        if sub == "quota-fail":
            return AdapterResult(text="", duration=0.0, ok=False, error="429 rate limit exceeded", raw="")
        if sub == "always-fail":
            return AdapterResult(text="", duration=0.0, ok=False, error="mock forced failure", raw="")

        if base in self._scripted:
            seq = self._scripted[base]
            text = seq[min(idx, len(seq) - 1)]
        else:
            # 도구로 짓는 설계 턴(D125) — 공급자의 흉내(표지가 있을 때만, 없으면 None). 기본 응답기를 갈아끼운 테스트는 건드리지 않는다
            built = (await design_assistant.current().mock_tool_turn(prompt, node_spec, on_progress)
                     if self._responder is default_responder else None)
            text = built if built is not None else self._responder(prompt, node_spec, idx, self.model_id)

        # 관전 모드(S3, 2026-09-04) — 지연을 켠 mock 인스턴스는 답을 `node_output` 조각으로도
        # 한 번 흘린다. 그래야 도는 노드의 대화에 글자가 보인다. env 가 없는 pytest 경로는
        # 그대로다 — `test_review3_output_once` 가 세는 조각 수가 안 바뀐다.
        if delay > 0 and on_progress is not None:
            try:
                on_progress({"kind": "text", "text": text, "node": nid})
            except Exception:  # noqa: BLE001 — 표시 콜백이 mock 을 죽이면 안 된다
                pass

        tokens = {"input": len(prompt) // 4, "output": len(text) // 4, "total": (len(prompt) + len(text)) // 4}
        return AdapterResult(text=text, duration=0.001, tokens=tokens, raw=text, ok=True)
