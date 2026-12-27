"""권한 상한을 채운 팀의 러너 — 스폰 인스턴스와 풀 담당이 템플릿의 상한을 어댑터까지 가져간다.

연결의 Task 가 팀을 맡기면 서버가 준비된(평탄화한) 노드 가운데 권한을 안 적은 것에 연결의 상한을 채운다(`tasks.cap_team_nodes`). 명시한 노드는 다노드
plan run 에서 네이티브 plan 을 받으므로(`permissions.native`) 어느 Task 권한으로 맡겨도 어댑터가 받는 권한은 Task 권한 이하다. 스폰 인스턴스는 템플릿
노드를 복사하고 풀 담당은 자리(템플릿)의 권한을 그대로 받으니(`TeamRunner._overlay_for`) 템플릿에 채운 값이 어댑터까지 닿는지는 러너로 잰다.
"""
from __future__ import annotations

import copy
import json
from typing import Optional

import pytest

from backend import tasks
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import edge, node, team
from _m2_helpers import run as _run
from _optional import needs_seed_roster


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 테스트도 실제 TUI 를 띄우지 않는다(pty 전송로로 새면 여기서 멈춘다)."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


@pytest.fixture
def adapter_permissions(monkeypatch):
    """러너가 어댑터에 넘긴 권한(노드 id → 호출마다의 권한). `MockAdapter.call` 을 감싸기만 한다 — 하위 클래스로 감싸면 러너의 mock 판정(어댑터
    **이름**)이 틀어져 풀 담당(codex · kimi)이 mock 이 아니라 실제 TUI 로 뜬다(AGENTS.md 「알려진 함정」)."""
    seen: dict[str, list[Optional[str]]] = {}
    original = MockAdapter.call

    async def spy(self, prompt, node_spec, workspace_dir, **kw):
        seen.setdefault(str(node_spec.get("id")), []).append(kw.get("permission"))
        return await original(self, prompt, node_spec, workspace_dir, **kw)

    monkeypatch.setattr(MockAdapter, "call", spy)
    return seen


LEAD = {"subtasks": "list", "final_answer": "str"}
MERGED = json.dumps({"subtasks": [], "final_answer": "merged"})


def _struct(**template) -> dict:
    """리더 하나와 풀 담당(codex · kimi)이 도는 일꾼 템플릿 — 어느 노드도 권한을 적지 않았다."""
    return team(
        [node("lead", output_contract="structured_json", output_schema=dict(LEAD)),
         node("worker", is_template=True, pool=["codex", "kimi"], **template)],
        [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
         edge("worker", "lead", max_iterations=1)],
        "lead")


def _capped(max_permission: str, **template) -> dict:
    """서버가 시작 때 하는 것과 같이 — 준비된 노드의 빈 권한 칸을 연결의 상한으로 채운 사본."""
    struct = copy.deepcopy(_struct(**template))
    tasks.cap_team_nodes(struct["graph"]["nodes"], max_permission)
    return struct


def _go(struct: dict, tmp_path, *, permission: str):
    """리더가 두 조각을 나눠 kimi 와 codex 에 하나씩 맡긴다. 로스터 담당의 기본 전송로는 pty 라 mock 이라도 headless 로 못 박는다."""
    lead = [json.dumps({"subtasks": [{"task": "a", "assignee": "kimi"}, {"task": "b", "assignee": "codex"}],
                        "final_answer": ""}), MERGED]
    return _run(struct, tmp_path, mock_headless=True, permission=permission,
                factory=lambda e: MockAdapter(e, scripted={"lead": lead}))


def _models(out) -> dict[str, str]:
    return {e["node"]: e["model"] for e in out["node_executions"] if e["node"].startswith("worker#")}


@needs_seed_roster
def test_without_a_cap_a_plan_run_gives_unmarked_nodes_the_adapters_broad_default(tmp_path, adapter_permissions):
    """상한을 채우기 전의 모양 — 다노드 plan run 에서 권한을 안 적은 노드는 `[계획 모드]` 꼬리만 받고 어댑터 플래그는 넓다."""
    out, _ = _go(_struct(), tmp_path, permission="plan")
    assert out["status"] == "completed"
    assert _models(out) == {"worker#0": "kimi", "worker#1": "codex"}
    # 리더는 모델을 직접 쓰는 노드라 격리 하네스로 도니 기본이 full 이고, 풀 담당(로스터가 들여온 데스크톱 에이전트)은 상속 하네스라 edits 다
    assert adapter_permissions == {"lead": ["full", "full"], "worker#0": ["edits"], "worker#1": ["edits"]}


def test_a_plan_cap_reaches_the_lead_and_every_pool_assignee(tmp_path, adapter_permissions):
    struct = _capped("plan")
    assert validate_structure(struct).errors == []
    assert {n["permission"] for n in struct["graph"]["nodes"]} == {"plan"}
    out, _ = _go(struct, tmp_path, permission="plan")
    assert out["status"] == "completed"
    # 담당이 정말 그 에이전트로 돌았다 — 템플릿의 상한이 담당을 입힌 인스턴스에도 남는다
    assert _models(out) == {"worker#0": "kimi", "worker#1": "codex"}
    assert adapter_permissions == {"lead": ["plan", "plan"], "worker#0": ["plan"], "worker#1": ["plan"]}


@pytest.mark.parametrize("cap, task_permission", [("plan", "plan"), ("edits", "plan"), ("edits", "edits")])
def test_the_adapter_never_gets_more_than_the_task_permission(tmp_path, adapter_permissions, cap, task_permission):
    """연결은 상한 이하의 Task 만 보낸다 — 상한이 edits 여도 plan Task 는 plan, edits Task 는 edits 로 돌고 어디에도 full 이 없다."""
    out, _ = _go(_capped(cap), tmp_path, permission=task_permission)
    assert out["status"] == "completed"
    assert _models(out) == {"worker#0": "kimi", "worker#1": "codex"}
    given = {p for calls in adapter_permissions.values() for p in calls}
    assert given == {task_permission}, adapter_permissions
    assert set(adapter_permissions) == {"lead", "worker#0", "worker#1"}


def test_an_explicit_lower_permission_is_kept_not_widened_to_the_cap(tmp_path, adapter_permissions):
    """일꾼 템플릿이 plan 을 명시했으면 상한이 edits 여도 그대로다 — 채우기는 빈 칸만 건드리고, 인스턴스는 템플릿의 값을 받는다."""
    struct = _capped("edits", permission="plan")
    by_id = {n["id"]: n for n in struct["graph"]["nodes"]}
    assert by_id["lead"]["permission"] == "edits" and by_id["worker"]["permission"] == "plan"
    out, _ = _go(struct, tmp_path, permission="edits")
    assert out["status"] == "completed"
    assert adapter_permissions == {"lead": ["edits", "edits"], "worker#0": ["plan"], "worker#1": ["plan"]}
