"""plan run 은 천장이다 (D119 — D116 열린 정책 a 를 닫는다).

예전엔 D108(노드 권한이 run 을 이긴다)이 plan run 에서도 이겨서, `edits`·`full` 을 명시한 노드가 `[계획 모드]` 꼬리와
`[산출물 폴더]` 안내("여기 써라")를 한 프롬프트에 같이 받았고 어댑터에는 쓰기 권한이 갔다 — 계획만 세우라고 시킨 run 이 파일을
고쳤다. 지금은 run 이 plan 이면 명시한 노드도 plan 으로 돈다(네이티브 plan). edits·full run 에서는 노드 값이 그대로 이긴다.

여기서 잠그는 것:
  - 다노드 plan run 의 edits·full 명시 노드 → 어댑터 플래그 plan · 꼬리는 [계획 모드] 하나(산출물 폴더·편집 모드 없음)
  - 명시 없는 형제는 D28 그대로(다노드는 네이티브 기본값 + 꼬리) — 이 결정이 바꾸지 않는 자리
  - 단일 노드 plan run 의 full 명시 노드 → 네이티브 plan
  - 상속 PTY 노드가 full 을 명시해도 plan run 이면 승인 우회(yolo) 없이 뜬다
  - edits·full run 에서는 D108 그대로
  - 규칙 표 전수: plan run 이면 명시 노드는 plan, 어느 run 에서도 명시한 값보다 넓어지지 않는다
"""
from __future__ import annotations

import itertools

import pytest

from backend import permissions
from backend.executor import team_runner
from backend.executor.adapters.base import PERMISSIONS
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import MODELS, edge, make_runner, node, run, team

_RANK = {"plan": 0, "edits": 1, "full": 2}


class Seen(MockAdapter):
    """어댑터가 받은 권한 플래그와 프롬프트를 노드별로 모은다."""

    def __init__(self, entry, seen):
        super().__init__(entry)
        self._seen = seen

    async def call(self, prompt, node_spec, ws, **kw):
        self._seen.setdefault(node_spec["id"], []).append((kw.get("permission"), prompt))
        return await super().call(prompt, node_spec, ws, **kw)


def _run(struct, tmp_path, permission):
    seen: dict = {}
    out, _ = run(struct, tmp_path, factory=lambda e: Seen(e, seen), permission=permission)
    return out, seen


@pytest.mark.parametrize("asked", ["edits", "full"])
def test_a_node_that_names_a_write_permission_runs_as_plan_in_a_plan_run(tmp_path, asked):
    out, seen = _run(team([node("a", permission=asked), node("b")], [edge("a", "b")], "b"), tmp_path, "plan")
    assert out["status"] == "completed"
    (flag, prompt), = seen["a"]
    assert flag == "plan", f"plan run 에서 {asked} 를 명시한 노드에 쓰기 권한이 갔다"
    assert "[계획 모드]" in prompt
    assert "[산출물 폴더]" not in prompt, "계획 꼬리와 산출물 폴더 안내가 한 프롬프트에 섞였다"
    assert "[편집 모드]" not in prompt
    # 명시 없는 형제는 D28 그대로 — 다노드는 네이티브 plan 을 안 걸고 꼬리로 통일한다(이 결정이 바꾸지 않는 자리)
    (flag_b, prompt_b), = seen["b"]
    assert flag_b == "full" and "[계획 모드]" in prompt_b and "[산출물 폴더]" not in prompt_b


def test_a_single_node_that_names_full_gets_native_plan(tmp_path):
    out, seen = _run(team([node("solo", permission="full")], [], "solo"), tmp_path, "plan")
    assert out["status"] == "completed" and out["permission"] == "plan" and out["plan_mode"] is True
    (flag, prompt), = seen["solo"]
    assert flag == "plan"
    assert "[계획 모드]" in prompt and "[산출물 폴더]" not in prompt


@pytest.mark.parametrize("run_perm, asked, want", [
    ("edits", "full", "full"), ("edits", "plan", "plan"), ("full", "edits", "edits"), ("full", "plan", "plan"),
])
def test_edits_and_full_runs_keep_the_node_override(tmp_path, run_perm, asked, want):
    """D108 은 edits·full run 에서 그대로다 — 예외는 plan run 하나뿐이다."""
    out, seen = _run(team([node("a", permission=asked), node("b")], [edge("a", "b")], "b"), tmp_path, run_perm)
    assert out["status"] == "completed"
    (flag, prompt), = seen["a"]
    assert flag == want
    assert ("[산출물 폴더]" in prompt) is (want != "plan")


def test_an_inherit_pty_node_that_names_full_launches_without_yolo_in_a_plan_run(tmp_path, monkeypatch):
    """승인 우회 플래그는 노드 권한이 full 일 때만 선다(D109) — plan run 의 천장이 PTY 까지 닿아야 한다. 예전엔 명시한 full 이
    이겨 plan run 에서도 TUI 가 `--dangerously-skip-permissions` 로 떴다."""
    row = {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv",
           "yolo": ["--dangerously-skip-permissions"], "env": None}
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: row)
    pty = node("a", permission="full", transport="pty", harness_mode="inherit")
    entry = next(m for m in MODELS if m["id"] == "claude-code")

    def session(permission):
        r = make_runner(team([pty, node("b")], [edge("a", "b")], "b"), tmp_path / permission,
                        permission=permission, pty_yolo=True, mock_headless=False)
        return r._session_for("a", pty, entry, MockAdapter(entry))

    assert session("full").yolo is True, "full run 의 full 노드는 종전대로 우회 플래그로 뜬다"
    assert session("plan").yolo is False


@pytest.mark.parametrize("asked, harness, run_perm, single", list(itertools.product(
    (None, *PERMISSIONS), (None, "inherit"), PERMISSIONS, (True, False))))
def test_the_rule_table(asked, harness, run_perm, single):
    spec = {k: v for k, v in (("permission", asked), ("harness_mode", harness)) if v is not None}
    flag = permissions.native(spec, run_perm, single_model=single)
    granted = permissions.granted(spec, run_perm)
    if run_perm == "plan":
        assert granted == "plan", "plan run 은 천장이다 — 허락받은 권한은 언제나 plan"
        if asked is not None:
            assert flag == "plan", "권한을 명시한 노드는 plan run 에서 네이티브 plan 을 받는다"
    elif asked is not None:
        assert flag == granted == asked, "edits·full run 에서는 노드 값이 이긴다(D108)"
    if asked is not None:
        assert _RANK[flag] <= _RANK[asked], "명시한 값보다 넓어졌다"
    if harness == "inherit" and asked is None:
        assert _RANK[flag] <= _RANK["edits"], "상속 노드의 기본은 edits 보다 넓지 않다(D111)"
    # 노드 대화는 단일 호출 — 허락받은 권한이 곧 플래그다
    assert permissions.for_node_chat(spec, {"permission": run_perm}) == granted


def test_the_runner_asks_the_one_rule():
    """러너의 노드 권한은 `backend/permissions.py` 한 벌을 부른다 — 러너와 노드 대화가 갈라지지 않게."""
    import inspect

    src = inspect.getsource(team_runner.TeamRunner._node_permission)
    assert "permissions.native" in src
