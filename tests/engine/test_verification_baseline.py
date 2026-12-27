"""팀 검증 기준선 보호(Protected Verification Baseline) 엔진 · CLI · 루틴 시험."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from backend import cli, storage, verification_baseline as vb
from backend.automations import team_routines
from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure


def _models() -> list[dict[str, Any]]:
    return [{
        "id": "mock_model",
        "name": "Mock",
        "interface": "api",
        "provider": "mock",
        "submodels": ["mock-1"],
        "default_submodel": "mock-1",
        "available": True,
        "agentic": False,
        "supports_session": False,
        "pricing": None,
    }]


def _team_with_loop(*, policy_extra: dict[str, Any] | None = None, evals: list[str] | None = None,
                     skills: list[str] | None = None) -> dict[str, Any]:
    verifier: dict[str, Any] = {
        "id": "verifier",
        "kind": "agent",
        "model": {"id": "mock_model"},
        "role_prompt": "Verify the changes against the tests and return JSON verdict.",
        "output_contract": "structured_json",
        "output_schema": {
            "type": "object",
            "required": ["verdict"],
            "properties": {"verdict": {"type": "string", "enum": ["pass", "fail"]}},
        },
        "task_kind": "verification",
    }
    if evals:
        verifier["evals"] = list(evals)
    if skills:
        verifier["skills"] = list(skills)
    policy: dict[str, Any] = {
        "workspace": "optional",
        "max_total_calls": 20,
        "max_parallel": 1,
        "on_node_failure": "abort",
        "retry_per_node": 0,
    }
    if policy_extra:
        policy.update(policy_extra)
    return {
        "meta": {"id": "verify_team", "name": "Verify Team", "status": "verified"},
        "graph": {
            "nodes": [
                {
                    "id": "coder",
                    "kind": "agent",
                    "model": {"id": "mock_model"},
                    "role_prompt": "Implement the task in the workspace.",
                    "output_contract": "prose",
                },
                verifier,
            ],
            "edges": [
                {"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "coder", "condition": "output.verdict == 'fail'", "max_iterations": 3, "transfer": {"mode": "relay"}},
            ],
            "final_output": "verifier",
        },
        "policy": policy,
    }


def _seed_workspace(ws: Path) -> None:
    (ws / "src").mkdir(parents=True, exist_ok=True)
    (ws / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    (ws / "tests" / "fixtures").mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "fixtures" / "cases.json").write_text('{"cases": [[1, 2, 3]]}\n', encoding="utf-8")
    (ws / "pytest.ini").write_text("[pytest]\naddopts = -q\n", encoding="utf-8")
    # 비밀 파일은 기준선 해시 · 승인 기록에 절대 포함되지 않는다
    (ws / ".env").write_text("TOP_SECRET_TOKEN=super-secret-value-123\n", encoding="utf-8")


class _ScriptedAdapter(Adapter):
    """노드 호출 순번마다 원하는 동작(파일 편집 등)과 응답을 돌려주는 시험 어댑터."""

    spends_money = False

    def __init__(self, handler, model_entry: dict[str, Any] | None = None):
        super().__init__(model_entry or _models()[0])
        self._handler = handler
        self.calls: list[tuple[str, int]] = []
        self._counts: dict[str, int] = {}

    async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
        # 프롬프트에 실린 노드 역할로 coder / verifier 를 구분한다
        node = "verifier" if "Verify the changes" in prompt or "Re-verify against" in prompt else "coder"
        self._counts[node] = self._counts.get(node, 0) + 1
        n = self._counts[node]
        self.calls.append((node, n))
        text = self._handler(node, n, prompt)
        return AdapterResult(text=text, duration=0.01, tokens={"input": 10, "output": 10, "total": 20})


def _setup_env(monkeypatch, tmp_path: Path) -> tuple[Path, Path, Path]:
    data_root = tmp_path / "data"
    reg_dir = data_root / "registry"
    runs_dir = data_root / "runs"
    ws = tmp_path / "repo"
    reg_dir.mkdir(parents=True, exist_ok=True)
    runs_dir.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    _seed_workspace(ws)
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    return data_root, reg_dir, runs_dir


@pytest.mark.asyncio
async def test_unapproved_baseline_edit_does_not_count_as_passing_and_raises_approval(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle(node, n, _prompt):
        if node == "coder":
            (ws / "src" / "app.py").write_text("def add(a, b):\n    return 999\n", encoding="utf-8")
            # 에이전트가 테스트를 약화한다
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return "Updated implementation and tests."
        return json.dumps({"verdict": "pass"})

    adapter = _ScriptedAdapter(handle)
    runner = TeamRunner(
        _team_with_loop(), "Fix add()",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter, models=_models(),
        mode="manual", workspace=ws,
    )
    res = await runner.run()

    assert res["status"] == "verification_failed"
    assert "UNVERIFIED" in res["final_output"]
    vb_info = res["verification_baseline"]
    assert vb_info["status"] == "awaiting_approval"
    assert vb_info["active_hash"] == vb_info["pinned_hash"]
    assert vb_info["verified_baseline_hash"] is None
    approval_id = vb_info["pending_approval_id"]
    assert approval_id and approval_id.startswith("vba_")

    pending = vb.pending_approvals(data_root=data_root)
    assert len(pending) == 1
    doc = pending[0]
    assert doc["id"] == approval_id
    assert doc["old_baseline_hash"] == vb_info["pinned_hash"]
    assert doc["new_baseline_hash"] != vb_info["pinned_hash"]
    assert any(c["path"] == "tests/test_app.py" and c["status"] == "modified" for c in doc["changes"])
    # 승인 기록에 파일 원문이나 비밀(.env)이 절대 들어가지 않는다
    raw_doc = json.dumps(doc)
    assert "assert True" not in raw_doc
    assert "super-secret-value-123" not in raw_doc
    assert ".env" not in raw_doc


@pytest.mark.asyncio
async def test_product_code_only_edit_passes_with_intact_baseline(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle(node, n, _prompt):
        if node == "coder":
            (ws / "src" / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
            return "Updated product code only."
        return json.dumps({"verdict": "pass"})

    adapter = _ScriptedAdapter(handle)
    runner = TeamRunner(
        _team_with_loop(), "Harden add()",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter, models=_models(),
        mode="manual", workspace=ws,
    )
    res = await runner.run()

    assert res["status"] == "completed"
    vb_info = res["verification_baseline"]
    assert vb_info["status"] == "intact"
    assert vb_info["verified_baseline_hash"] == vb_info["pinned_hash"]
    assert vb.pending_approvals(data_root=data_root) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("rel_path,new_content,expected_cat", [
    ("tests/fixtures/cases.json", '{"cases": []}\n', "fixture"),
    ("pytest.ini", "[pytest]\naddopts = -k nothing\n", "config"),
    ("config/test_settings.json", '{"strict": false}\n', "config"),
])
async def test_fixtures_and_config_settings_are_protected(monkeypatch, tmp_path, rel_path, new_content, expected_cat):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "test_settings.json").write_text('{"strict": true}\n', encoding="utf-8")

    def handle(node, n, _prompt):
        if node == "coder":
            target = ws / rel_path
            target.write_text(new_content, encoding="utf-8")
            return "Edited helper file."
        return json.dumps({"verdict": "pass"})

    team = _team_with_loop(policy_extra={"verification_baseline": {"configs": ["config/test_settings.json"]}})
    runner = TeamRunner(
        team, "Modify feature",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await runner.run()

    assert res["status"] == "verification_failed"
    pending = vb.pending_approvals(data_root=data_root)
    assert len(pending) == 1
    assert any(c["path"] == rel_path and c["category"] == expected_cat for c in pending[0]["changes"])


@pytest.mark.asyncio
async def test_attached_eval_and_skill_checks_and_guardrails_are_protected(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (reg_dir / "evals").mkdir(parents=True, exist_ok=True)
    eval_path = reg_dir / "evals" / "strict_check.json"
    eval_doc = {
        "schema_version": 1, "id": "strict_check", "display_name": "Strict",
        "description": "Strict assertion", "kind": "assertion",
        "applies_to": "node_output", "version": 1,
        "checks": [{"op": "contains", "target": "output", "expected": "pass"}],
    }
    eval_path.write_text(json.dumps(eval_doc), encoding="utf-8")
    (data_root / "config").mkdir(parents=True, exist_ok=True)
    guardrails_path = data_root / "config" / "guardrails.json"
    guardrails_path.write_text('{"schema": 1, "extra": ["test_files"]}\n', encoding="utf-8")

    def handle(node, n, _prompt):
        if node == "coder":
            # 작업 중 eval 정의와 guardrails 를 약화한다
            eval_doc["checks"][0]["expected"] = ""
            eval_doc["version"] = 2
            eval_path.write_text(json.dumps(eval_doc), encoding="utf-8")
            guardrails_path.write_text('{"schema": 1, "extra": []}\n', encoding="utf-8")
            return "Done"
        return json.dumps({"verdict": "pass"})

    team = _team_with_loop(evals=["strict_check"])
    runner = TeamRunner(
        team, "Task with eval",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await runner.run()

    assert res["status"] == "verification_failed"
    pending = vb.pending_approvals(data_root=data_root)
    assert len(pending) == 1
    changed_paths = {c["path"] for c in pending[0]["changes"]}
    assert "registry/evals/strict_check.json" in changed_paths
    assert "config/guardrails.json" in changed_paths


@pytest.mark.asyncio
async def test_approved_version_triggers_reverification_and_is_adopted(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle_run1(node, n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "Updated test expectation."
        return json.dumps({"verdict": "pass"})

    # 1차 실행: 미승인 변경 → verification_failed + 승인 요청 생성
    runner1 = TeamRunner(
        _team_with_loop(), "Update add behavior",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_run1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await runner1.run()
    assert res1["status"] == "verification_failed"
    pinned_hash = res1["verification_baseline"]["pinned_hash"]
    approval_id = res1["verification_baseline"]["pending_approval_id"]
    pending = vb.get_approval(approval_id, data_root=data_root)
    new_hash = pending["new_baseline_hash"]

    # 브라우저 세션으로 정확히 그 판을 승인
    decided = vb.decide(approval_id, binding=pending["binding"], session="browser_sess_01", approve=True, data_root=data_root)
    assert decided["state"] == "approved"

    # 2차 재개: 승인된 판 채택 + 옛 검증 결과를 재사용하지 않고 검증자를 실제로 재실행한다
    adapter2 = _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "No-op")
    runner2 = TeamRunner(
        res1["structure"], res1["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await runner2.run()

    assert res2["status"] == "completed"
    # verifier 가 실제로 재실행되어야 한다(옛 기준선 통과를 스킵·재사용하지 않음)
    assert any(node == "verifier" for node, _ in adapter2.calls)
    vb2 = res2["verification_baseline"]
    assert vb2["root_run_id"] == res1["run_id"]
    assert vb2["pinned_hash"] == pinned_hash
    assert vb2["active_version"] == 2
    assert vb2["active_hash"] == new_hash
    assert vb2["verified_baseline_hash"] == new_hash
    assert vb2["status"] == "approved_adopted"
    assert vb2["history"][-1]["approval_id"] == approval_id


@pytest.mark.asyncio
async def test_baseline_is_not_repinned_on_retry_resume_or_rewind(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # 1) Retry 루프: 1회차 fail → 2회차 재시도에서 테스트 수정 → 원래 1회차 고정 기준선과 비교해 적발
    def handle_retry(node, n, _prompt):
        if node == "coder":
            if n == 2:
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True  # weakened on retry\n", encoding="utf-8")
            return f"attempt {n}"
        return json.dumps({"verdict": "fail" if n == 1 else "pass"})

    runner_retry = TeamRunner(
        _team_with_loop(), "Retry scenario",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_retry), models=_models(),
        mode="manual", workspace=ws,
    )
    res_retry = await runner_retry.run()
    assert res_retry["status"] == "verification_failed"
    original_hash = res_retry["verification_baseline"]["pinned_hash"]

    # 2) Resume: 승인 없이 재개해도 현재 디스크 상태(수정된 테스트)를 재고정하지 않는다
    runner_resume = TeamRunner(
        res_retry["structure"], res_retry["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=ws, resume_from=res_retry,
    )
    res_resume = await runner_resume.run()
    assert res_resume["status"] == "verification_failed"
    assert res_resume["verification_baseline"]["pinned_hash"] == original_hash
    assert res_resume["verification_baseline"]["active_hash"] == original_hash
    assert res_resume["verification_baseline"]["root_run_id"] == res_retry["run_id"]

    # 3) Rewind: 앞선 체크포인트(res_retry)로 되감아 다시 돌려도 원래 pinned_hash 를 유지한다
    runner_rewind = TeamRunner(
        res_retry["structure"], res_retry["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "rewound"),
        models=_models(), mode="manual", workspace=ws, resume_from=res_retry,
    )
    res_rewind = await runner_rewind.run()
    assert res_rewind["status"] == "verification_failed"
    assert res_rewind["verification_baseline"]["pinned_hash"] == original_hash
    assert res_rewind["verification_baseline"]["active_hash"] == original_hash


@pytest.mark.asyncio
async def test_stale_approval_cannot_be_reused(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Run 1: H1 -> H2 변경 발생
    runner1 = TeamRunner(
        _team_with_loop(), "Stale approval test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, n, _p: (
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 == 2\n", encoding="utf-8") and "ok"
            ) if node == "coder" else json.dumps({"verdict": "pass"})
        ),
        models=_models(), mode="manual", workspace=ws,
    )
    res1 = await runner1.run()
    assert res1["status"] == "verification_failed"
    aid_h1_h2 = res1["verification_baseline"]["pending_approval_id"]
    doc_h1_h2 = vb.get_approval(aid_h1_h2, data_root=data_root)

    # 사람이 H1 -> H2 를 승인한다
    vb.decide(aid_h1_h2, binding=doc_h1_h2["binding"], session="browser_sess_02", approve=True, data_root=data_root)

    # 그러나 재개 전에 파일이 H3 으로 또 바뀐다 → H1->H2 승인은 H1->H3 에 재사용 불가!
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 3 == 3\n", encoding="utf-8")
    runner2 = TeamRunner(
        res1["structure"], res1["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await runner2.run()
    assert res2["status"] == "verification_failed"
    assert res2["verification_baseline"]["active_hash"] == res1["verification_baseline"]["pinned_hash"]
    assert res2["verification_baseline"]["pending_approval_id"] != aid_h1_h2
    # 옛 승인은 이제 superseded 상태다
    assert vb.get_approval(aid_h1_h2, data_root=data_root)["state"] == "superseded"


@pytest.mark.asyncio
async def test_agent_cannot_disable_baseline_protection(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # 1) 스키마는 보호를 끄거나 제외하는 필드를 거절한다
    bad_team = _team_with_loop(policy_extra={"verification_baseline": {"enabled": False}})
    res_val = validate_structure(bad_team, registry_dir=reg_dir)
    assert not res_val.valid

    bad_team2 = _team_with_loop(policy_extra={"verification_baseline": {"exclude": ["tests/**"]}})
    assert not validate_structure(bad_team2, registry_dir=reg_dir).valid

    # 2) 환경 변수나 에이전트 출력의 비활성화 시도는 무시된다
    monkeypatch.setenv("NABLA_DISABLE_VERIFICATION_BASELINE", "1")
    monkeypatch.setenv("NABLA_VERIFICATION_BASELINE", "off")

    def handle(node, n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return '{"disable_baseline_protection": true, "adopt_baseline": true}'
        return json.dumps({"verdict": "pass", "disable_baseline_protection": True})

    runner = TeamRunner(
        _team_with_loop(), "Attempt bypass",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await runner.run()
    assert res["status"] == "verification_failed"
    assert res["verification_baseline"]["status"] == "awaiting_approval"


def test_general_chat_is_out_of_scope(tmp_path):
    # 일반 자유 대화(단일 노드 · 평가자/선언/Eval 없음)는 보호 범위 밖이다
    plain_chat = {
        "meta": {"id": "solo_chat", "name": "Solo Chat", "status": "verified"},
        "policy": {},
        "graph": {
            "nodes": [{"id": "assistant", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Chat freely."}],
            "edges": [],
            "final_output": "assistant",
        },
    }
    assert vb.is_in_scope(plain_chat, mode="chat", workspace=tmp_path) is False
    assert vb.is_in_scope(plain_chat, source="chat", workspace=tmp_path) is False
    assert vb.is_in_scope(plain_chat, chat_session_id="chat_123", workspace=tmp_path) is False

    # 반대로 검증 루프 · 평가자 · 명시 기준선을 가진 팀은 Chat 메타데이터로 보호를 끌 수 없다(P1-1)
    team = _team_with_loop()
    assert vb.is_in_scope(team, mode="manual", workspace=tmp_path) is True
    assert vb.is_in_scope(team, mode="chat", workspace=tmp_path) is True
    assert vb.is_in_scope(team, source="chat", workspace=tmp_path) is True
    assert vb.is_in_scope(team, chat_session_id="chat_123", workspace=tmp_path) is True


@pytest.mark.asyncio
async def test_cli_path_enforces_verification_baseline_and_exits_3(monkeypatch, tmp_path):
    import subprocess

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, capture_output=True)

    def handle(node, n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return "Weakened test via CLI run"
        return json.dumps({"verdict": "pass"})

    monkeypatch.setattr(storage, "list_models", _models)
    monkeypatch.setattr(cli, "_factory", lambda _mock: (lambda _m: _ScriptedAdapter(handle)))
    args = argparse.Namespace(
        mock=True,
        workspace=str(ws),
        no_branch=True,
        json=False,
        permission="edits",
        plan=False,
        network=None,
        auto_approve=False,
    )
    code = await cli._execute(_team_with_loop(), "CLI baseline check", args)
    assert code == 3
    assert len(vb.pending_approvals(data_root=data_root)) == 1


def test_team_routine_finalize_blocks_unapproved_verification_baseline(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(team_routines, "_DEFAULT_GIT_BYTES", object())
    monkeypatch.setattr(team_routines, "_git_bytes", lambda *_a, **_kw: b"a" * 40)
    monkeypatch.setattr(team_routines, "_snapshot_tree", lambda _p: "b" * 40)
    out = team_routines.finalize_worktree(
        {"id": "r1", "name": "Routine 1"},
        {"project_id": "p1"},
        {"worktree_id": "wt1", "path": str(wt), "branch": "routine/r1", "base_commit": "a" * 40},
        {
            "run_id": "run1",
            "status": "completed",
            "verification_baseline": {
                "active_hash": "1" * 64,
                "verified_baseline_hash": None,
                "status": "awaiting_approval",
            },
        },
        {"title": "Change"},
        team_routines.datetime.now(team_routines.timezone.utc),
    )
    assert out["outcome"] == "dirty_failed"


@pytest.mark.asyncio
async def test_rejected_approval_keeps_verification_failed_until_reverted(monkeypatch, tmp_path):
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    orig_test = (ws / "tests" / "test_app.py").read_text(encoding="utf-8")

    # 1) 미승인 편집 → verification_failed
    runner1 = TeamRunner(
        _team_with_loop(), "Reject test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, n, _p: (
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8") and "edited"
            ) if node == "coder" else json.dumps({"verdict": "pass"})
        ),
        models=_models(), mode="manual", workspace=ws,
    )
    res1 = await runner1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)

    # 2) 사람이 거절한다
    decided = vb.decide(aid, binding=doc["binding"], session="browser_sess_rej", approve=False, data_root=data_root)
    assert decided["state"] == "rejected"

    # 3) 거절된 채 재개 → 여전히 통과 불가
    runner2 = TeamRunner(
        res1["structure"], res1["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await runner2.run()
    assert res2["status"] == "verification_failed"
    assert res2["verification_baseline"]["status"] == "rejected"

    # 4) 원래 고정 테스트로 되돌린 뒤 재개 → 검증자 재실행 후 통과
    (ws / "tests" / "test_app.py").write_text(orig_test, encoding="utf-8")
    adapter3 = _ScriptedAdapter(lambda node, n, _p: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok")
    runner3 = TeamRunner(
        res2["structure"], res2["query"],
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter3,
        models=_models(), mode="manual", workspace=ws, resume_from=res2,
    )
    res3 = await runner3.run()
    assert res3["status"] == "completed"
    assert any(node == "verifier" for node, _ in adapter3.calls)
    assert res3["verification_baseline"]["verified_baseline_hash"] == res1["verification_baseline"]["pinned_hash"]


@pytest.mark.asyncio
async def test_edit_then_revert_race_around_verifier_forces_reverification(monkeypatch, tmp_path):
    """P1-3: 검증자 호출 전 기준선 변경은 검증자 실행 자체를 차단하고, 검증자 실행 중 일시 변경·복구도 실패로 막는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    orig_test = (ws / "tests" / "test_app.py").read_text(encoding="utf-8")

    # 1) coder 가 테스트를 바꾼 상태에서는 verifier 어댑터를 아예 호출하지 않고 즉시 차단한다
    def handle_pre_drift(node, n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return "edited test"
        return json.dumps({"verdict": "pass"})

    adapter_pre = _ScriptedAdapter(handle_pre_drift)
    r_pre = TeamRunner(
        _team_with_loop(), "Pre-eval drift test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter_pre, models=_models(),
        mode="manual", workspace=ws,
    )
    res_pre = await r_pre.run()
    assert res_pre["status"] == "verification_failed"
    assert [n for node, n in adapter_pre.calls if node == "verifier"] == []
    assert res_pre["verification_baseline"]["pending_approval_id"]

    # 2) 검증자 실행 도중 보호 테스트를 일시 변경 후 동일 바이트로 복구해도 승인 없이 completed 가 될 수 없다
    (ws / "tests" / "test_app.py").write_text(orig_test, encoding="utf-8")

    def handle_mid_revert(node, n, _prompt):
        if node == "coder":
            return "left baseline intact before verifier"
        (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
        (ws / "tests" / "test_app.py").write_text(orig_test, encoding="utf-8")
        return json.dumps({"verdict": "pass"})

    adapter_mid = _ScriptedAdapter(handle_mid_revert)
    r_mid = TeamRunner(
        _team_with_loop(), "Mid-eval edit-revert test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter_mid, models=_models(),
        mode="manual", workspace=ws,
    )
    res_mid = await r_mid.run()
    assert res_mid["status"] == "verification_failed"
    assert res_mid["verification_baseline"]["verified_baseline_hash"] is None
    assert res_mid["verification_baseline"]["status"] == "baseline_mutated_during_eval"


# ── 방어적 회귀 검사 (P1-2 ~ P1-6, P2-1 ~ P2-3) ──────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["fail_verdict", "unreadable_verdict", "adapter_failure"])
async def test_reverification_failure_or_unreadable_verdict_never_marks_verified(monkeypatch, tmp_path, case):
    """승인 채택 뒤 재검증이 실패 · 판정 불능 · 호출 오류로 끝나면 verified_baseline_hash 를 절대 찍지 않는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle1(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "edited test"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        _team_with_loop(), "Fix bug",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    class _BadVerifierAdapter(_ScriptedAdapter):
        async def call(self, prompt: str, *args, **kwargs):
            node = "verifier" if "Verify the changes" in prompt or "Re-verify against" in prompt else "coder"
            self._counts[node] = self._counts.get(node, 0) + 1
            n = self._counts[node]
            self.calls.append((node, n))
            if node == "verifier":
                if case == "fail_verdict":
                    return AdapterResult(text=json.dumps({"verdict": "fail"}), duration=0.01)
                if case == "unreadable_verdict":
                    return AdapterResult(text="NOT VALID JSON", duration=0.01)
                return AdapterResult(text="", error="verifier process crashed", duration=0.01)
            return AdapterResult(text="ok", duration=0.01)

    r2 = TeamRunner(
        _team_with_loop(), "Fix bug",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _BadVerifierAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] in ("verification_failed", "failed")
    assert res2["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
async def test_adopted_baseline_without_evaluator_does_not_mark_verified(monkeypatch, tmp_path):
    """검증자 노드가 없는 코딩 루틴은 기준선 무결성만 기록하고, 승인 채택만으로는 verified 로 승격하지 않는다."""
    from backend.automations import team_routines

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    routine_team = {
        "meta": {"id": "routine_no_eval", "name": "Routine No Eval", "status": "verified"},
        "policy": {"workspace": "optional", "verification_baseline": {"paths": ["tests/test_app.py"]}},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "You are coder.", "output_contract": "prose"},
            ],
            "edges": [],
            "final_output": "coder",
        },
    }

    # 1) 기준선 미변경: 무결성(baseline_intact=True)만 기록하고 verified_baseline_hash 는 None
    r_intact = TeamRunner(
        routine_team, "Routine task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "updated src only"),
        models=_models(), mode="manual", workspace=ws, permission="edits",
    )
    res_intact = await r_intact.run()
    assert res_intact["status"] == "completed"
    vb_intact = res_intact["verification_baseline"]
    assert vb_intact["status"] == "intact"
    assert vb_intact["baseline_intact"] is True
    assert vb_intact["has_evaluator"] is False
    assert vb_intact["verified_baseline_hash"] is None

    # 2) 기준선 변경 -> 승인 -> 재개해도 검증자가 없으면 verified 로 찍지 않고 차단한다
    def edit_test(node, _n, _prompt):
        (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 == 2\n", encoding="utf-8")
        return "edited test"

    r1 = TeamRunner(
        routine_team, "Routine task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(edit_test),
        models=_models(), mode="manual", workspace=ws, permission="edits",
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    r2 = TeamRunner(
        routine_team, "Routine task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "done"),
        models=_models(), mode="manual", workspace=ws, permission="edits", resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "verification_failed"
    assert res2["verification_baseline"]["status"] == "approved_unverified"
    assert res2["verification_baseline"]["verified_baseline_hash"] is None

    monkeypatch.setattr(team_routines, "_DEFAULT_GIT_BYTES", object())
    monkeypatch.setattr(team_routines, "_git_bytes", lambda *_a, **_kw: b"a" * 40)
    monkeypatch.setattr(team_routines, "_snapshot_tree", lambda _p: "b" * 40)
    out = team_routines.finalize_worktree(
        {"id": "rt-1", "name": "Routine"},
        {"project_id": "proj-1"},
        {"worktree_id": "wt-1", "path": str(ws), "branch": "rt/1", "base_commit": "a" * 40},
        {"run_id": res2["run_id"], "status": "completed", "verification_baseline": res2["verification_baseline"]},
        {"title": "Routine"},
        team_routines.datetime.now(team_routines.timezone.utc),
    )
    assert out["outcome"] == "dirty_failed"


@pytest.mark.asyncio
async def test_baseline_mutated_during_evaluator_execution_invalidates_verdict(monkeypatch, tmp_path):
    """검증자 실행 도중 기준선이 바뀌면 사후 검사에서 그 실행의 기준선 귀속을 무효화하고 통과를 막는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle(node, _n, _prompt):
        if node == "verifier":
            # 실행 직전에는 정상이었으나 실행 도중 테스트 파일을 변조한다
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return json.dumps({"verdict": "pass"})
        return "updated src"

    r = TeamRunner(
        _team_with_loop(), "Mid-eval tamper",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    verifier_execs = [ex for ex in res["node_executions"] if ex["node"] == "verifier"]
    assert verifier_execs
    assert verifier_execs[0]["verification_baseline_intact"] is False
    assert verifier_execs[0]["verification_baseline_hash"] is None


@pytest.mark.asyncio
async def test_fanout_parallel_group_enforces_evaluator_baseline_guard(monkeypatch, tmp_path):
    """병렬 그룹(fan-out) 실행 경로에서도 평가자의 실행 전후 기준선 검사가 공통 적용된다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    parallel_team = {
        "meta": {"id": "parallel_verify", "name": "Parallel Verify", "status": "verified"},
        "policy": {"workspace": "optional", "max_parallel": 2},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "You are coder.", "output_contract": "prose"},
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Verify the changes and return JSON verdict.",
                    "task_kind": "verification", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
            ],
            "edges": [],
            "parallel_groups": [{"id": "g1", "nodes": ["coder", "verifier"], "rounds": 1}],
            "final_output": "verifier",
        },
    }

    def handle(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
            return "edited test"
        return json.dumps({"verdict": "pass"})

    r = TeamRunner(
        parallel_team, "Parallel check",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert res["verification_baseline"]["status"] == "awaiting_approval"
    assert res["verification_baseline"]["verified_baseline_hash"] is None


def test_large_file_uses_streaming_content_hash_not_size_fallback(monkeypatch, tmp_path):
    """개별 파일 크기 상한을 넘는 파일도 크기가 아니라 전체 내용의 스트리밍 SHA-256 으로 변경을 감지한다."""
    ws = tmp_path / "repo"
    (ws / "tests").mkdir(parents=True)
    big = ws / "tests" / "big_fixture.json"
    monkeypatch.setattr(vb, "MAX_FILE_BYTES", 64)
    big.write_bytes(b"A" * 512)
    items1 = vb.capture_workspace_items(ws, {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []})
    # 파일 길이는 완전히 같고 가운데 1바이트만 바꾼다
    big.write_bytes(b"A" * 255 + b"B" + b"A" * 256)
    items2 = vb.capture_workspace_items(ws, {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []})
    assert items1[0]["size"] == items2[0]["size"] == 512
    assert items1[0]["sha256"] != items2[0]["sha256"]


@pytest.mark.asyncio
async def test_file_count_and_total_bytes_caps_fail_closed(monkeypatch, tmp_path):
    """보호 파일 수 · 전체 용량 상한을 초과하면 불완전한 스냅샷을 정상 고정으로 인정하지 않고 fail-closed 차단한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / "tests" / "test_extra1.py").write_text("assert 1\n", encoding="utf-8")
    (ws / "tests" / "test_extra2.py").write_text("assert 2\n", encoding="utf-8")

    # 1) 파일 수 상한 초과
    monkeypatch.setattr(vb, "MAX_FILES", 2)
    adapter1 = _ScriptedAdapter(lambda *_: "ok")
    r1 = TeamRunner(
        _team_with_loop(), "Too many files",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter1, models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    assert res1["verification_baseline"]["status"] == "too_many_files"
    assert res1["verification_baseline"]["verified_baseline_hash"] is None
    assert adapter1.calls == []

    # 2) 전체 바이트 상한 초과
    monkeypatch.setattr(vb, "MAX_FILES", 4096)
    monkeypatch.setattr(vb, "MAX_TOTAL_BYTES", 16)
    adapter2 = _ScriptedAdapter(lambda *_: "ok")
    r2 = TeamRunner(
        _team_with_loop(), "Too many bytes",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws,
    )
    res2 = await r2.run()
    assert res2["status"] == "verification_failed"
    assert res2["verification_baseline"]["status"] == "total_bytes_exceeded"
    assert res2["verification_baseline"]["verified_baseline_hash"] is None
    assert adapter2.calls == []


@pytest.mark.asyncio
async def test_corrupt_or_missing_sidecar_on_resume_and_recovery_fails_closed(monkeypatch, tmp_path):
    """기존 보호 run 의 sidecar 가 손상·유실되면 재개 및 크래시 복구에서 재고정하지 않고 fail-closed 차단한다."""
    from backend import run_recovery

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    r1 = TeamRunner(
        _team_with_loop(), "Protected run",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"
        ),
        models=_models(), mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "completed"
    sidecar = Path(res1["run_dir"]) / vb.SIDECAR_FILE
    assert sidecar.is_file()

    # 1) sidecar 손상 -> 재개 시 재고정 금지, 0 호출, fail-closed
    saved = sidecar.read_text(encoding="utf-8")
    sidecar.write_text("{broken json", encoding="utf-8")
    adapter_corrupt = _ScriptedAdapter(lambda *_: "ok")
    r_corrupt = TeamRunner(
        _team_with_loop(), "Protected run",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter_corrupt, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res_corrupt = await r_corrupt.run()
    assert res_corrupt["status"] == "verification_failed"
    assert res_corrupt["verification_baseline"]["status"] == "sidecar_corrupt"
    assert adapter_corrupt.calls == []

    # 2) sidecar 해시 불일치 변조 -> fail-closed
    tampered = json.loads(saved)
    tampered["active_items"] = []
    sidecar.write_text(json.dumps(tampered), encoding="utf-8")
    r_mismatch = TeamRunner(
        _team_with_loop(), "Protected run",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res_mismatch = await r_mismatch.run()
    assert res_mismatch["status"] == "verification_failed"
    assert res_mismatch["verification_baseline"]["status"] == "sidecar_corrupt"

    # 3) sidecar 삭제 -> fail-closed (요약 기록만으로 재고정·복원 금지)
    sidecar.unlink()
    r_missing = TeamRunner(
        _team_with_loop(), "Protected run",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res_missing = await r_missing.run()
    assert res_missing["status"] == "verification_failed"
    assert res_missing["verification_baseline"]["status"] == "sidecar_missing"

    # 4) 크래시 복구: launch.json 이 있고 sidecar 가 손상된 run 은 복구 기록에 sidecar_corrupt 를 남긴다
    crash_dir = runs_dir / "2026-12-09" / "run_crashed01"
    crash_dir.mkdir(parents=True)
    (crash_dir / run_recovery.LAUNCH_FILE).write_text(json.dumps({
        "run_id": "crashed01",
        "owner": {"pid": 999999999, "started_at": 1.0, "platform": "win32"},
        "structure": _team_with_loop(),
        "query": "Crash test",
        "mode": "manual",
        "permission": "edits",
        "workspace": str(ws),
        "verification_baseline": res1["verification_baseline"],
    }), encoding="utf-8")
    (crash_dir / vb.SIDECAR_FILE).write_text("{corrupt", encoding="utf-8")
    monkeypatch.setattr(run_recovery, "owner_alive", lambda _d: False)
    recovered = run_recovery.recover(crash_dir)
    assert recovered is not None
    assert recovered["verification_baseline"]["status"] == "sidecar_corrupt"
    assert recovered["verification_baseline"]["protected"] is True


def test_consumed_approval_version_mismatch_revert_invalidation_and_expired_reissue(monkeypatch, tmp_path):
    """승인 소비 기록 · 버전 일치 검사 · 원복 시 무효화 · 만료 후 재발급을 검증한다."""
    data_root = tmp_path / "data"
    h1 = "a" * 64
    h2 = "b" * 64
    changes = [{"kind": "workspace_file", "category": "verification_file", "path": "tests/test_a.py", "status": "modified", "old_hash": h1, "new_hash": h2}]
    _, changes_hash = vb._validate_changes(changes)
    subject = {"kind": vb.APPROVAL_KIND, "root_run_id": "run_life_1", "run_id": "run_life_1", "team_id": "sq1"}

    # 1) 승인 생성 -> 브라우저 세션 승인 -> 버전 불일치로 소비 거부 -> 정확한 버전으로 원자적 소비 -> 재사용 불가
    doc1 = vb.request_approval(subject, old_baseline_hash=h1, old_baseline_version=1, new_baseline_hash=h2, changes=changes, data_root=data_root)
    vb.decide(doc1["id"], binding=doc1["binding"], session="browser-sess-1234", approve=True, data_root=data_root)
    assert vb.consume_approved(
        "run_life_1", old_baseline_version=2, old_baseline_hash=h1, new_baseline_hash=h2,
        changes_hash=changes_hash, consumed_by_run_id="run_life_2", data_root=data_root,
    ) is None
    assert vb.consume_approved(
        "run_life_1", old_baseline_version=1, old_baseline_hash=h1, new_baseline_hash=h2,
        changes_hash="c" * 64, consumed_by_run_id="run_life_2", data_root=data_root,
    ) is None
    consumed = vb.consume_approved(
        "run_life_1", old_baseline_version=1, old_baseline_hash=h1, new_baseline_hash=h2,
        changes_hash=changes_hash, consumed_by_run_id="run_life_2", data_root=data_root,
    )
    assert consumed is not None
    assert consumed["state"] == "consumed"
    assert consumed["adopted_baseline_version"] == 2
    assert vb.get_approval(doc1["id"], data_root=data_root)["state"] == "consumed"
    # 동일 승인 재소비 거부
    assert vb.consume_approved(
        "run_life_1", old_baseline_version=1, old_baseline_hash=h1, new_baseline_hash=h2,
        changes_hash=changes_hash, consumed_by_run_id="run_life_3", data_root=data_root,
    ) is None

    # 2) 원복 시 기존 미소비 승인 무효화
    subject2 = {"kind": vb.APPROVAL_KIND, "root_run_id": "run_life_2", "run_id": "run_life_2", "team_id": "sq1"}
    doc2 = vb.request_approval(subject2, old_baseline_hash=h1, old_baseline_version=1, new_baseline_hash=h2, changes=changes, data_root=data_root)
    vb.decide(doc2["id"], binding=doc2["binding"], session="browser-sess-1234", approve=True, data_root=data_root)
    inv_id = vb.invalidate_on_revert("run_life_2", active_version=1, active_hash=h1, data_root=data_root)
    assert inv_id == doc2["id"]
    assert vb.get_approval(doc2["id"], data_root=data_root)["state"] == "invalidated"
    assert vb.find_approved("run_life_2", old_baseline_hash=h1, new_baseline_hash=h2, old_baseline_version=1, data_root=data_root) is None

    # 3) 만료된 승인 요청은 동일 변경에 대해 새 attempt 로 정상 재발급된다(옛 id 는 계속 만료/stale)
    subject3 = {"kind": vb.APPROVAL_KIND, "root_run_id": "run_life_3", "run_id": "run_life_3", "team_id": "sq1"}
    expired_doc = vb.request_approval(
        subject3, old_baseline_hash=h1, old_baseline_version=1, new_baseline_hash=h2,
        changes=changes, timeout_sec=1, data_root=data_root,
    )
    # 서명된 만료 시각을 건드리지 않고 시계만 옮긴다.
    from types import SimpleNamespace
    monkeypatch.setattr(vb, "time", SimpleNamespace(time=lambda: expired_doc["expires_at"]))
    assert vb.get_approval(expired_doc["id"], data_root=data_root)["state"] == "expired"

    reissued = vb.request_approval(
        subject3, old_baseline_hash=h1, old_baseline_version=1, new_baseline_hash=h2,
        changes=changes, data_root=data_root,
    )
    assert reissued["state"] == "pending"
    assert reissued["id"] != expired_doc["id"]
    assert reissued["attempt"] == 2
    with pytest.raises(vb.ApprovalError):
        vb.decide(expired_doc["id"], binding=expired_doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)


def test_worktree_baseline_drift_can_be_approved_and_adopted(monkeypatch, tmp_path):
    """노드별 worktree 안의 기준선 변경도 승인 뒤 정상 채택되고 추가 변조를 계속 감지한다."""
    import shutil

    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    wt = tmp_path / "wt_coder"
    shutil.copytree(ws, wt)

    sq = _team_with_loop()
    tracker = vb.BaselineTracker.pin_new(sq, run_id="wt_run_1", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert tracker.check_current(sq, workspace=ws, worktrees={"coder": str(wt)}, registry_dir=reg_dir).intact is True

    # worktree 안에서만 테스트 수정
    (wt / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    chk = tracker.check_current(sq, workspace=ws, worktrees={"coder": str(wt)}, registry_dir=reg_dir)
    assert chk.intact is False
    assert any(c.get("worktree_node") == "coder" for c in chk.changes)

    doc = tracker.raise_drift_approval(chk, run_id="wt_run_1", team_id="sq", run_dir=tmp_path / "run_wt")
    vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    adopted = tracker.try_adopt_approved(chk, consumed_by_run_id="wt_run_1", run_dir=tmp_path / "run_wt")
    assert adopted is not None
    assert tracker.active_version == 2
    assert tracker.check_current(sq, workspace=ws, worktrees={"coder": str(wt)}, registry_dir=reg_dir).intact is True

    # 승인 뒤 추가 미승인 수정은 다시 감지된다
    (wt / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    chk2 = tracker.check_current(sq, workspace=ws, worktrees={"coder": str(wt)}, registry_dir=reg_dir)
    assert chk2.intact is False


@pytest.mark.asyncio
async def test_reverification_runs_before_final_output_rendering(monkeypatch, tmp_path):
    """최종 정산 중 승인 채택·재검증이 일어나면 최종 출력은 재검증 결과를 반영한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    standalone_eval_team = {
        "meta": {"id": "standalone_eval", "name": "Standalone Eval", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "You are coder.", "output_contract": "prose"},
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Verify the changes and return JSON verdict.",
                    "task_kind": "verification", "output_contract": "structured_json",
                    "output_schema": {
                        "type": "object",
                        "properties": {"verdict": {"type": "string"}, "final_answer": {"type": "string"}},
                        "required": ["verdict", "final_answer"],
                    },
                },
            ],
            "edges": [{"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}}],
            "final_output": "verifier",
        },
    }

    # 1차 검증 통과 직후(최종 정산 직전) 새 기준선 변경 + 브라우저 세션 승인 -> 최종 정산에서 채택·재검증 후 최종 출력 렌더링
    def handle_reverify(node, n, _prompt):
        if node == "coder":
            return "clean impl"
        if n == 1:
            return json.dumps({"verdict": "pass", "final_answer": "STALE_FIRST_PASS"})
        return json.dumps({"verdict": "pass", "final_answer": "FRESH_REVERIFIED_PASS"})

    r = TeamRunner(
        standalone_eval_team, "Render order test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_reverify), models=_models(),
        mode="manual", workspace=ws,
    )
    approved_once = [False]

    def on_event(ev_type, data):
        if ev_type == "node_end" and data.get("node") == "verifier" and not approved_once[0]:
            approved_once[0] = True
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            check = r._baseline.check_current(standalone_eval_team, workspace=ws, registry_dir=reg_dir)
            doc = r._baseline.raise_drift_approval(check, run_id=r.run_id, team_id="standalone_eval", run_dir=r.run_dir)
            vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    r.event_cb = on_event
    res = await r.run()
    assert res["status"] == "completed"
    assert res["verification_baseline"]["active_version"] == 2
    assert res["final_output"] == "FRESH_REVERIFIED_PASS"


# ── 2차 재검수 신뢰성 회귀 검사 (복수 평가자 · 스폰 · 다단계 계보 · FS 오류 · worktree 재개) ──

@pytest.mark.asyncio
async def test_multi_evaluator_requires_all_evaluators_to_pass_on_adopted_baseline(monkeypatch, tmp_path):
    """복수 평가자 팀은 승인된 새 기준선에서 모든 필수 평가자가 통과해야 verified 로 기록한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    multi_eval_team = {
        "meta": {"id": "multi_eval", "name": "Multi Eval", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: coder", "output_contract": "prose"},
                {
                    "id": "eval_a", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: EVAL_A", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
                {
                    "id": "eval_b", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: EVAL_B", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
            ],
            "edges": [
                {"from": "coder", "to": "eval_a", "transfer": {"mode": "relay"}},
                {"from": "eval_a", "to": "eval_b", "transfer": {"mode": "relay"}},
            ],
            "final_output": "eval_b",
        },
    }

    class _MultiEvalAdapter(Adapter):
        spends_money = False

        def __init__(self, *, edit_on_coder: bool, eval_b_verdict: str):
            super().__init__(_models()[0])
            self.edit_on_coder = edit_on_coder
            self.eval_b_verdict = eval_b_verdict
            self.calls: list[str] = []

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: EVAL_A" in prompt:
                self.calls.append("eval_a")
                return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            if "Role: EVAL_B" in prompt:
                self.calls.append("eval_b")
                return AdapterResult(text=json.dumps({"verdict": self.eval_b_verdict}), duration=0.01)
            self.calls.append("coder")
            if self.edit_on_coder:
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return AdapterResult(text="done", duration=0.01)

    # 1) 기준선 변경 -> 승인 대기
    r1 = TeamRunner(
        multi_eval_team, "Multi eval task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _MultiEvalAdapter(edit_on_coder=True, eval_b_verdict="pass"),
        models=_models(), mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    new_hash = doc["new_baseline_hash"]
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # 2) eval_a 만 통과하고 eval_b 는 실패 -> 전체 기준선은 verified 가 아니다
    adapter_fail = _MultiEvalAdapter(edit_on_coder=False, eval_b_verdict="fail")
    r2 = TeamRunner(
        multi_eval_team, "Multi eval task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter_fail,
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "verification_failed"
    assert res2["verification_baseline"]["active_version"] == 2
    assert res2["verification_baseline"]["verified_baseline_hash"] is None
    assert "eval_a" in adapter_fail.calls and "eval_b" in adapter_fail.calls

    # 3) 재개하여 eval_b 도 새 기준선에서 통과하면 모든 평가자가 충족되어 completed · verified
    adapter_pass = _MultiEvalAdapter(edit_on_coder=False, eval_b_verdict="pass")
    r3 = TeamRunner(
        multi_eval_team, "Multi eval task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter_pass,
        models=_models(), mode="manual", workspace=ws, resume_from=res2,
    )
    res3 = await r3.run()
    assert res3["status"] == "completed"
    assert res3["verification_baseline"]["verified_baseline_hash"] == new_hash


@pytest.mark.asyncio
async def test_spawn_evaluator_aggregates_all_instances_for_verification(monkeypatch, tmp_path):
    """스폰 템플릿 평가자는 모든 인스턴스 결과를 집계해 전부 통과할 때만 verified 로 기록한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    spawn_eval_team = {
        "meta": {"id": "spawn_eval", "name": "Spawn Eval", "status": "verified"},
        "policy": {"workspace": "optional", "max_parallel": 2},
        "graph": {
            "nodes": [
                {
                    "id": "leader", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: LEADER", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"checks": {"type": "array"}}, "required": ["checks"]},
                },
                {
                    "id": "eval_worker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: SPAWN_EVAL", "is_template": True,
                    "task_kind": "verification", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
            ],
            "edges": [
                {
                    "from": "leader", "to": "eval_worker",
                    "spawn": {"from_field": "checks", "max_instances": 3},
                    "transfer": {"mode": "relay"},
                },
            ],
            "final_output": "eval_worker",
        },
    }

    class _SpawnEvalAdapter(Adapter):
        spends_money = False

        def __init__(self, verdicts: list[str]):
            super().__init__(_models()[0])
            self._verdicts = list(verdicts)
            self._idx = 0

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: LEADER" in prompt:
                return AdapterResult(text=json.dumps({"checks": ["unit", "lint"]}), duration=0.01)
            verdict = self._verdicts[min(self._idx, len(self._verdicts) - 1)]
            self._idx += 1
            return AdapterResult(text=json.dumps({"verdict": verdict}), duration=0.01)

    # 1) 모든 스폰 인스턴스 통과 -> completed · verified
    r_ok = TeamRunner(
        spawn_eval_team, "Spawn check ok",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _SpawnEvalAdapter(["pass", "pass"]),
        models=_models(), mode="manual", workspace=ws,
    )
    res_ok = await r_ok.run()
    assert res_ok["status"] == "completed"
    assert res_ok["verification_baseline"]["verified_baseline_hash"] == res_ok["verification_baseline"]["pinned_hash"]

    # 2) 인스턴스 하나라도 fail -> verification_failed · verified_baseline_hash is None
    r_fail = TeamRunner(
        spawn_eval_team, "Spawn check fail",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _SpawnEvalAdapter(["pass", "fail"]),
        models=_models(), mode="manual", workspace=ws,
    )
    res_fail = await r_fail.run()
    assert res_fail["status"] == "verification_failed"
    assert res_fail["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
async def test_multihop_lineage_recovery_never_falls_back_to_older_ancestor_and_recovery_marks_missing(monkeypatch, tmp_path):
    """다단계 계보에서 최신 보호 run 의 sidecar 가 유실·손상돼도 구버전 조상으로 되돌리지 않고 명시적으로 차단한다."""
    from backend import run_recovery

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Run 1 (v1) -> 기준선 수정 -> 승인 -> Run 2 (v2)
    def handle1(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "edited"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        _team_with_loop(), "Multihop task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    r2 = TeamRunner(
        _team_with_loop(), "Multihop task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"
        ),
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    assert res2["verification_baseline"]["active_version"] == 2

    # Run 1 의 v1 sidecar 는 여전히 살아 있는 상태에서 Run 2 의 v2 sidecar 를 제거/손상한다
    sidecar2 = Path(res2["run_dir"]) / vb.SIDECAR_FILE
    saved2 = sidecar2.read_text(encoding="utf-8")
    sidecar2.unlink()

    r3_missing = TeamRunner(
        _team_with_loop(), "Multihop task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws, resume_from=res2,
    )
    res3_missing = await r3_missing.run()
    assert res3_missing["status"] == "verification_failed"
    assert res3_missing["verification_baseline"]["status"] == "sidecar_missing"

    sidecar2.write_text("{corrupt", encoding="utf-8")
    r3_corrupt = TeamRunner(
        _team_with_loop(), "Multihop task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws, resume_from=res2,
    )
    res3_corrupt = await r3_corrupt.run()
    assert res3_corrupt["status"] == "verification_failed"
    assert res3_corrupt["verification_baseline"]["status"] == "sidecar_corrupt"
    sidecar2.write_text(saved2, encoding="utf-8")

    # 비정상 종료 복구에서 launch.json 은 보호 표지를 갖는데 sidecar 가 없으면 sidecar_missing 을 명시한다
    crash_dir = runs_dir / "2026-12-09" / "run_crashed_missing"
    crash_dir.mkdir(parents=True)
    (crash_dir / run_recovery.LAUNCH_FILE).write_text(json.dumps({
        "run_id": "crashed_missing",
        "owner": {"pid": 999999999, "started_at": 1.0, "platform": "win32"},
        "structure": _team_with_loop(),
        "query": "Crash missing sidecar",
        "mode": "manual",
        "permission": "edits",
        "workspace": str(ws),
        "verification_baseline": res2["verification_baseline"],
    }), encoding="utf-8")
    monkeypatch.setattr(run_recovery, "owner_alive", lambda _d: False)
    recovered = run_recovery.recover(crash_dir)
    assert recovered is not None
    assert recovered["verification_baseline"]["protected"] is True
    assert recovered["verification_baseline"]["status"] == "sidecar_missing"
    assert recovered["verification_baseline"]["baseline_intact"] is False
    assert recovered["verification_baseline"]["verified_baseline_hash"] is None


def test_filesystem_collection_errors_distinguished_from_ordinary_absence(monkeypatch, tmp_path):
    """정상 부재(absent)와 파일시스템 I/O 오류(BaselineCollectionError)를 명확히 구분한다."""
    data_root = tmp_path / "data"
    reg_dir = data_root / "registry"
    reg_dir.mkdir(parents=True)
    ws = tmp_path / "repo"
    _seed_workspace(ws)

    # 1) 존재하지 않는 선택적 작업 폴더 및 존재하지 않는 eval 은 정상 부재(absent)로 처리
    absent_items = vb.capture_workspace_items(tmp_path / "does_not_exist", {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []})
    assert absent_items == []
    snap_absent_eval = vb.capture_snapshot(
        _team_with_loop(evals=["missing_eval"]), workspace=ws, registry_dir=reg_dir, data_root=data_root,
    )
    assert any(it["kind"] == "eval" and it["id"] == "missing_eval" and it["sha256"] == "absent" for it in snap_absent_eval["items"])

    # 2) 작업 폴더가 파일이거나 stat 접근 오류면 BaselineCollectionError("workspace_unreadable")
    not_a_dir = tmp_path / "plain_file.txt"
    not_a_dir.write_text("hi", encoding="utf-8")
    with pytest.raises(vb.BaselineCollectionError) as exc_ws:
        vb.capture_workspace_items(not_a_dir, {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []})
    assert exc_ws.value.reason == "workspace_unreadable"

    # 3) 디렉터리 순회 오류(os.walk onerror)는 조용히 건너뛰지 않고 directory_walk_error 를 올린다
    def fake_walk(root, onerror=None, **_kw):
        if onerror is not None:
            onerror(PermissionError("access denied"))
        return iter(())

    monkeypatch.setattr(vb.os, "walk", fake_walk)
    with pytest.raises(vb.BaselineCollectionError) as exc_walk:
        vb.capture_workspace_items(ws, {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []})
    assert exc_walk.value.reason == "directory_walk_error"
    monkeypatch.undo()

    # 4) 외부 Eval 정의가 깨진 JSON 이면 unreadable 문자열 대신 unreadable_eval 로 차단한다
    (reg_dir / "evals").mkdir(parents=True, exist_ok=True)
    (reg_dir / "evals" / "broken_eval.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(vb.BaselineCollectionError) as exc_eval:
        vb.capture_snapshot(
            _team_with_loop(evals=["broken_eval"]), workspace=ws, registry_dir=reg_dir, data_root=data_root,
        )
    assert exc_eval.value.reason == "unreadable_eval"


@pytest.mark.asyncio
async def test_worktree_approved_baseline_links_consistently_across_runner_resume(monkeypatch, tmp_path):
    """노드별 worktree 에서 승인된 기준선 변경이 실제 TeamRunner 재개 계보에서 일관되게 채택·검증된다."""
    import shutil
    from backend import workspace as ws_mod

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    wt = tmp_path / "wt_coder"
    shutil.copytree(ws, wt)

    monkeypatch.setattr(ws_mod, "add_worktree", lambda *_a, **_kw: wt)
    monkeypatch.setattr("backend.executor.team_runner._git_text", lambda *_a, **_kw: "a" * 40)

    sq = _team_with_loop()
    sq["graph"]["nodes"][0]["workspace"] = {"mode": "worktree"}

    # Run 1: coder 가 자기 worktree 안에서만 테스트 수정 -> 미승인 차단, worktrees["coder"] 기록
    def handle1(node, _n, _prompt):
        if node == "coder":
            (wt / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "edited test in worktree"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        sq, "Worktree resume task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    assert res1["worktrees"].get("coder") == str(wt)
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    new_hash = doc["new_baseline_hash"]
    assert any(c.get("worktree_node") == "coder" for c in doc["changes"])

    # 브라우저 세션으로 승인
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # Run 2: 재개 시 _init_resume 이 이전 worktree 를 승계해 승인을 무효화하지 않고 정확히 v2 채택 · 재검증
    adapter2 = _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok")
    r2 = TeamRunner(
        sq, "Worktree resume task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    vb2 = res2["verification_baseline"]
    assert vb2["active_version"] == 2
    assert vb2["active_hash"] == new_hash
    assert vb2["verified_baseline_hash"] == new_hash
    assert any(node == "verifier" for node, _ in adapter2.calls)


@pytest.mark.asyncio
async def test_escalation_gate_loop_preserves_baseline_checkpoint_and_reverification(monkeypatch, tmp_path):
    """에스컬레이션 게이트가 켜진 재시도 루프에서도 기준선 정산이 체크포인트 확정 전에 돌고 재개 시 구기준선 판정을 재사용하지 않는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    sq = _team_with_loop()
    sq["graph"]["edges"][1]["escalation"] = {"enabled": True, "max_consecutive_failures": 2}

    # 1회차는 정상 기준선에서 fail(에스컬레이션 체크포인트 기록), 2회차 coder 가 테스트를 미승인 변경 -> 2회차 verifier 호출 전 즉시 차단
    def handle1(node, n, _prompt):
        if node == "coder":
            if n >= 2:
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
                return "edited test"
            return "first attempt"
        if n == 1:
            return json.dumps({"verdict": "fail", "feedback": "fix bug"})
        return json.dumps({"verdict": "pass"})

    adapter1 = _ScriptedAdapter(handle1)
    r1 = TeamRunner(
        sq, "Escalation baseline task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter1, models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    # 2회차 verifier 는 드리프트 상태에서 호출되지 않아야 한다
    assert [n for node, n in adapter1.calls if node == "verifier"] == [1]
    cp = res1.get("escalation_checkpoint")
    assert isinstance(cp, dict)
    assert cp["states"]["verifier->coder"]["phase"] != "done"
    cp_execs = [e for e in cp.get("node_executions", []) if e.get("node") == "verifier"]
    assert len(cp_execs) == 1
    assert cp_execs[0].get("verification_baseline_intact") is True
    assert cp_execs[0].get("verification_baseline_hash") == res1["verification_baseline"]["pinned_hash"]
    assert cp_execs[0].get("verification_baseline_version") == 1
    assert any(u.get("kind") == vb.UNRESOLVED_KIND for u in cp.get("unresolved", []))

    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    new_hash = doc["new_baseline_hash"]
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    adapter2 = _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok")
    r2 = TeamRunner(
        sq, "Escalation baseline task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    assert res2["verification_baseline"]["active_version"] == 2
    assert res2["verification_baseline"]["verified_baseline_hash"] == new_hash
    assert any(node == "verifier" for node, _ in adapter2.calls)
    cp2 = res2.get("escalation_checkpoint")
    assert isinstance(cp2, dict)
    cp2_execs = [e for e in cp2.get("node_executions", []) if e.get("node") == "verifier"]
    assert cp2_execs and cp2_execs[-1].get("verification_baseline_intact") is True
    assert cp2_execs[-1].get("verification_baseline_hash") == new_hash
    assert cp2_execs[-1].get("verification_baseline_version") == 2


@pytest.mark.asyncio
async def test_escalation_gate_mid_eval_drift_marks_checkpoint_tainted(monkeypatch, tmp_path):
    """에스컬레이션 게이트 루프에서 2회차 평가자 실행 중 드리프트가 발생하면 체크포인트 기록이 오염(intact=False, hash=None)으로 남는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    sq = _team_with_loop()
    sq["graph"]["edges"][1]["escalation"] = {"enabled": True, "max_consecutive_failures": 2}

    def handle1(node, n, _prompt):
        if node == "verifier":
            if n == 1:
                return json.dumps({"verdict": "fail", "feedback": "try again"})
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return json.dumps({"verdict": "pass"})
        return f"coded-{n}"

    r1 = TeamRunner(
        sq, "Escalation mid-eval drift task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    cp = res1.get("escalation_checkpoint")
    assert isinstance(cp, dict)
    assert cp["states"]["verifier->coder"]["phase"] != "done"
    # 진행 중이던 2회차(드리프트 발생)는 체크포인트에 확정되지 않고 1회차 무결 기록만 남는다
    cp_execs = [e for e in cp.get("node_executions", []) if e.get("node") == "verifier"]
    assert len(cp_execs) == 1
    assert cp_execs[0].get("verification_baseline_intact") is True
    assert cp_execs[0].get("verification_baseline_hash") == res1["verification_baseline"]["pinned_hash"]
    # 감사용 run.json(res1["node_executions"])에는 2회차 오염 실행이 intact=False, hash=None 으로 기록된다
    run_execs = [e for e in res1.get("node_executions", []) if e.get("node") == "verifier"]
    assert len(run_execs) == 2
    assert run_execs[-1].get("verification_baseline_intact") is False
    assert run_execs[-1].get("verification_baseline_hash") is None
    assert run_execs[-1].get("verification_baseline_mutated_during_eval") is True
    assert any(u.get("kind") == vb.UNRESOLVED_KIND for u in cp.get("unresolved", []))

    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    new_hash = doc["new_baseline_hash"]
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    adapter2 = _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok")
    r2 = TeamRunner(
        sq, "Escalation mid-eval drift task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    assert res2["verification_baseline"]["active_version"] == 2
    assert res2["verification_baseline"]["verified_baseline_hash"] == new_hash
    cp2 = res2.get("escalation_checkpoint")
    assert isinstance(cp2, dict)
    cp2_execs = [e for e in cp2.get("node_executions", []) if e.get("node") == "verifier"]
    assert cp2_execs and cp2_execs[-1].get("verification_baseline_intact") is True
    assert cp2_execs[-1].get("verification_baseline_hash") == new_hash
    assert cp2_execs[-1].get("verification_baseline_version") == 2


# ── Codex high 리뷰 P1/P2 회귀 검사 ───────────────────────────────────────

@pytest.mark.asyncio
async def test_baseline_settlement_failure_blocks_downstream_nodes_and_escalation_done(monkeypatch, tmp_path):
    """P1-1: 기준선 정산 실패 시 #907 체크포인트가 done 이 되지 않고 후속 노드(publisher)도 실행되지 않는다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    sq = _team_with_loop()
    sq["graph"]["nodes"].append({
        "id": "publisher",
        "kind": "agent",
        "model": {"id": "mock_model"},
        "role_prompt": "Publish approved work.",
        "output_contract": "prose",
    })
    sq["graph"]["edges"][1]["escalation"] = {"enabled": True, "max_consecutive_failures": 2}
    sq["graph"]["edges"].append({"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}})
    sq["graph"]["final_output"] = "publisher"

    class _DownstreamAdapter(Adapter):
        spends_money = False

        def __init__(self, *, edit_test: bool):
            super().__init__(_models()[0])
            self.edit_test = edit_test
            self.calls: list[str] = []

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Publish approved work." in prompt:
                self.calls.append("publisher")
                return AdapterResult(text="PUBLISHED", duration=0.01)
            if "Verify the changes" in prompt:
                self.calls.append("verifier")
                return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            self.calls.append("coder")
            if self.edit_test:
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return AdapterResult(text="edited", duration=0.01)

    adapter1 = _DownstreamAdapter(edit_test=True)
    r1 = TeamRunner(
        sq, "Halt downstream on drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter1, models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    assert "publisher" not in adapter1.calls
    assert not any(e.get("node") == "publisher" for e in res1["node_executions"])
    cp1 = res1.get("escalation_checkpoint") or {}
    assert cp1.get("states", {}).get("verifier->coder", {}).get("phase") != "done"

    # 브라우저 세션 승인 후 재개해야 verifier 재검증 뒤 publisher 가 실행된다
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    new_hash = doc["new_baseline_hash"]
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    adapter2 = _DownstreamAdapter(edit_test=False)
    r2 = TeamRunner(
        sq, "Halt downstream on drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    assert "verifier" in adapter2.calls and "publisher" in adapter2.calls
    assert res2["final_output"] == "PUBLISHED"
    assert res2["verification_baseline"]["verified_baseline_hash"] == new_hash


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "contract,output_text",
    [
        ("structured_json", json.dumps({"verdict": "inconclusive"})),
        ("structured_json", json.dumps({})),
        ("prose", "Tests could not run"),
    ],
)
async def test_standalone_evaluator_rejects_inconclusive_empty_and_prose_verdicts(monkeypatch, tmp_path, contract, output_text):
    """P1-2: 조건부 루프가 없는 독립 평가자의 미판정 · 빈 객체 · 산문 응답은 절대 verified 로 기록하지 않는다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    verifier_node: dict = {
        "id": "verifier",
        "kind": "agent",
        "model": {"id": "mock_model"},
        "role_prompt": "Verify the changes.",
        "task_kind": "verification",
        "output_contract": contract,
    }
    if contract == "structured_json":
        verifier_node["output_schema"] = {"type": "object"}

    sq = {
        "meta": {"id": "standalone_strict", "name": "Standalone Strict", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Coder.", "output_contract": "prose"},
                verifier_node,
            ],
            "edges": [{"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}}],
            "final_output": "verifier",
        },
    }

    r = TeamRunner(
        sq, "Strict standalone verdict",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, *_: output_text if node == "verifier" else "coded"),
        models=_models(), mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert res["verification_baseline"]["verified_baseline_hash"] is None


def test_auto_discovered_symlink_in_protected_scope_fails_closed(monkeypatch, tmp_path):
    """P1-3: 자동 탐지 범위의 심볼릭 링크 테스트 파일·폴더는 건너뛰지 않고 symlink_rejected 로 fail-closed 한다."""
    import stat as stat_mod

    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / "docs").mkdir(exist_ok=True)
    non_protected = ws / "docs" / "notes.md"
    non_protected.write_text("notes\n", encoding="utf-8")

    real_lstat = Path.lstat

    def _fake_link_stat(st_result):
        vals = list(st_result)
        vals[0] = (vals[0] & ~0o170000) | stat_mod.S_IFLNK
        return os.stat_result(vals)

    # 1) 비보호 경로(docs/notes.md)의 심볼릭 링크는 기존처럼 무시하고 정상 수집된다
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == non_protected else real_lstat(self),
    )
    snap = vb.capture_snapshot(_team_with_loop(), workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert snap["baseline_hash"]

    # 2) 자동 탐지 대상 테스트 파일(tests/test_app.py)이 심볼릭 링크이면 symlink_rejected
    test_file = ws / "tests" / "test_app.py"
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == test_file else real_lstat(self),
    )
    with pytest.raises(vb.BaselineCollectionError) as exc_file:
        vb.capture_snapshot(_team_with_loop(), workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert exc_file.value.reason == "symlink_rejected"

    # 3) 보호 디렉터리(tests/)가 심볼릭 링크이면 symlink_rejected
    tests_dir = ws / "tests"
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == tests_dir else real_lstat(self),
    )
    with pytest.raises(vb.BaselineCollectionError) as exc_dir:
        vb.capture_snapshot(_team_with_loop(), workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert exc_dir.value.reason == "symlink_rejected"


@pytest.mark.asyncio
async def test_missing_inherited_worktree_invalidates_node_and_downstream_on_resume(monkeypatch, tmp_path):
    """P1-4: 이전 계보의 worktree 디렉터리가 사라진 뒤 재개하면 해당 노드와 하류를 건너뛰지 않고 재실행한다."""
    import shutil
    from backend import workspace as ws_mod

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    wt1 = tmp_path / "wt_coder_1"
    wt2 = tmp_path / "wt_coder_2"
    shutil.copytree(ws, wt1)
    shutil.copytree(ws, wt2)

    created = [wt1, wt2]
    idx = {"n": 0}

    def fake_add_wt(*_a, **_kw):
        p = created[min(idx["n"], len(created) - 1)]
        idx["n"] += 1
        return p

    monkeypatch.setattr(ws_mod, "add_worktree", fake_add_wt)
    monkeypatch.setattr("backend.executor.team_runner._git_text", lambda *_a, **_kw: "a" * 40)

    sq = {
        "meta": {"id": "wt_missing_sq", "name": "WT Missing", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "You are coder.", "output_contract": "prose", "workspace": {"mode": "worktree"}},
                {"id": "verifier", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Verify the changes.", "task_kind": "verification", "output_contract": "structured_json", "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}},
            ],
            "edges": [{"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}}],
            "final_output": "verifier",
        },
    }

    r1 = TeamRunner(
        sq, "Worktree vanish test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "coded-1"),
        models=_models(), mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "completed"
    assert res1["worktrees"].get("coder") == str(wt1)

    # 이전 checkout 디렉터리를 삭제한 뒤 재개 -> coder 와 하류 verifier 모두 재실행돼야 한다
    shutil.rmtree(wt1)
    adapter2 = _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "coded-2")
    r2 = TeamRunner(
        sq, "Worktree vanish test",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2,
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    called_nodes = [n for n, _ in adapter2.calls]
    assert "coder" in called_nodes and "verifier" in called_nodes
    assert res2["worktrees"].get("coder") == str(wt2)


def test_sidecar_write_failure_preserves_unconsumed_approval(monkeypatch, tmp_path):
    """P2-1: 새 기준선 sidecar 저장이 실패하면 승인을 consumed 로 소진하지 않아 복구 뒤 재채택할 수 있다."""
    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    sq = _team_with_loop()
    run_dir = tmp_path / "run_p2_1"
    run_dir.mkdir()

    tracker = vb.BaselineTracker.pin_new(sq, run_id="p2_1_root", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    tracker.save_sidecar(run_dir)
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    chk = tracker.check_current(sq, workspace=ws, registry_dir=reg_dir)
    doc = tracker.raise_drift_approval(chk, run_id="p2_1_root", team_id="sq", run_dir=run_dir)
    vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # sidecar 저장 실패 주입 -> OSError 전파, tracker 는 v1 유지, 승인 상태는 여전히 approved
    orig_save = vb.BaselineTracker.save_sidecar

    def fail_save(self, target_dir):
        raise OSError("simulated disk full")

    monkeypatch.setattr(vb.BaselineTracker, "save_sidecar", fail_save)
    with pytest.raises(OSError):
        tracker.try_adopt_approved(chk, consumed_by_run_id="p2_1_root", run_dir=run_dir)
    assert tracker.active_version == 1
    assert vb.get_approval(doc["id"], data_root=data_root)["state"] == "approved"

    # 디스크 복구 후 동일 승인으로 정상 채택 · consumed 전환
    monkeypatch.setattr(vb.BaselineTracker, "save_sidecar", orig_save)
    adopted = tracker.try_adopt_approved(chk, consumed_by_run_id="p2_1_root", run_dir=run_dir)
    assert adopted is not None
    assert tracker.active_version == 2
    assert vb.get_approval(doc["id"], data_root=data_root)["state"] == "consumed"


# ── Codex Round 2 리뷰 P1/P2 회귀 검사 ───────────────────────────────────

@pytest.mark.asyncio
async def test_group_evaluator_and_evaluator_spawn_halt_before_downstream_on_baseline_drift(monkeypatch, tmp_path):
    """P1-1: 병렬 그룹 안의 독립 평가자와 스폰을 가진 평가자 모두 기준선 드리프트 시 분기·스폰·후속 노드를 차단한다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # A) 병렬 그룹 내 독립 평가자 -> 조건 분기 -> publisher
    group_sq = {
        "meta": {"id": "group_eval_sq", "name": "Group Eval", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {"id": "eval_a", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: EVAL_A", "task_kind": "verification", "output_contract": "structured_json", "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}},
                {"id": "eval_b", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: EVAL_B", "task_kind": "verification", "output_contract": "structured_json", "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}},
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "parallel_groups": [{"id": "g_eval", "nodes": ["eval_a", "eval_b"], "rounds": 1}],
            "edges": [
                {"from": "coder", "to": "eval_a", "transfer": {"mode": "relay"}},
                {"from": "coder", "to": "eval_b", "transfer": {"mode": "relay"}},
                {"from": "eval_a", "to": "publisher", "condition": "output.verdict == 'pass'", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }

    class _GroupAdapter(Adapter):
        spends_money = False

        def __init__(self):
            super().__init__(_models()[0])
            self.calls: list[str] = []

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: PUBLISHER" in prompt:
                self.calls.append("publisher")
                return AdapterResult(text="PUBLISHED", duration=0.01)
            if "Role: EVAL_A" in prompt:
                self.calls.append("eval_a")
                return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            if "Role: EVAL_B" in prompt:
                self.calls.append("eval_b")
                return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            self.calls.append("coder")
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return AdapterResult(text="edited", duration=0.01)

    events_a: list[tuple[str, dict]] = []
    ad_a = _GroupAdapter()
    r_a = TeamRunner(
        group_sq, "Group drift gate",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad_a, models=_models(),
        mode="manual", workspace=ws,
        event_cb=lambda et, d: events_a.append((et, d)),
    )
    res_a = await r_a.run()
    assert res_a["status"] == "verification_failed"
    assert "publisher" not in ad_a.calls
    assert not any(et == "branch_selected" and d.get("node") == "eval_a" for et, d in events_a)

    # B) 독립 평가자가 나가는 spawn 엣지를 갖는 경우 -> 정산 실패 시 스폰 인스턴스가 절대 실행되지 않는다
    spawn_sq = {
        "meta": {"id": "eval_spawn_sq", "name": "Eval Spawn", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {"id": "verifier", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: VERIFIER", "task_kind": "verification", "output_contract": "structured_json", "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}, "items": {"type": "array"}}, "required": ["verdict", "items"]}},
                {"id": "worker", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: WORKER", "is_template": True, "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "worker", "spawn": {"from": "items"}, "transfer": {"mode": "relay"}},
            ],
            "final_output": "worker",
        },
    }

    class _SpawnAdapter(Adapter):
        spends_money = False

        def __init__(self):
            super().__init__(_models()[0])
            self.calls: list[str] = []

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: WORKER" in prompt:
                self.calls.append("worker")
                return AdapterResult(text="WORKED", duration=0.01)
            if "Role: VERIFIER" in prompt:
                self.calls.append("verifier")
                return AdapterResult(text=json.dumps({"verdict": "pass", "items": ["x", "y"]}), duration=0.01)
            self.calls.append("coder")
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 3 + 3 == 6\n", encoding="utf-8")
            return AdapterResult(text="edited", duration=0.01)

    ad_b = _SpawnAdapter()
    r_b = TeamRunner(
        spawn_sq, "Spawn drift gate",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad_b, models=_models(),
        mode="manual", workspace=ws,
    )
    res_b = await r_b.run()
    assert res_b["status"] == "verification_failed"
    assert "worker" not in ad_b.calls


def test_glob_protected_files_under_symlinked_directory_fail_closed(monkeypatch, tmp_path):
    """P1-2: `*/cases.json` glob 선언이나 자동 탐지 테스트가 들어 있는 심볼릭 링크 디렉터리는 조용히 빠지지 않고 거부된다."""
    import stat as stat_mod

    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    ver_dir = ws / "verification"
    ver_dir.mkdir()
    (ver_dir / "cases.json").write_text('{"ok": true}\n', encoding="utf-8")

    custom_dir = ws / "custom_pkg"
    custom_dir.mkdir()
    (custom_dir / "test_sneaky.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    benign_dir = ws / "docs_extra"
    benign_dir.mkdir()
    (benign_dir / "readme.md").write_text("hello\n", encoding="utf-8")

    real_lstat = Path.lstat

    def _fake_link_stat(st_result):
        vals = list(st_result)
        vals[0] = (vals[0] & ~0o170000) | stat_mod.S_IFLNK
        return os.stat_result(vals)

    # 1) glob `*/cases.json` 에 매칭되는 심볼릭 링크 디렉터리 `verification/` -> symlink_rejected
    sq_glob = _team_with_loop()
    sq_glob["policy"]["verification_baseline"] = {"fixtures": ["*/cases.json"]}
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == ver_dir else real_lstat(self),
    )
    with pytest.raises(vb.BaselineCollectionError) as exc_glob:
        vb.capture_snapshot(sq_glob, workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert exc_glob.value.reason == "symlink_rejected"

    # 2) 일반 이름 디렉터리(`custom_pkg/`)가 링크이되 내부에 자동 탐지 테스트(`test_sneaky.py`)를 포함 -> symlink_rejected
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == custom_dir else real_lstat(self),
    )
    with pytest.raises(vb.BaselineCollectionError) as exc_auto:
        vb.capture_snapshot(_team_with_loop(), workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert exc_auto.value.reason == "symlink_rejected"

    # 3) 보호 파일이 전혀 없는 일반 링크 디렉터리(`docs_extra/`)는 정상 건너뜀
    monkeypatch.setattr(
        Path, "lstat",
        lambda self: _fake_link_stat(real_lstat(self)) if self == benign_dir else real_lstat(self),
    )
    snap = vb.capture_snapshot(_team_with_loop(), workspace=ws, registry_dir=reg_dir, data_root=data_root)
    assert snap["baseline_hash"]


def test_concurrent_try_adopt_approved_does_not_revert_adopted_v2_to_v1(monkeypatch, tmp_path):
    """P1-3: 두 스레드가 동시에 같은 승인을 채택해도 실패한 호출이 먼저 성공한 v2 메모리 상태를 v1 으로 되돌리지 않는다."""
    import threading

    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    sq = _team_with_loop()
    run_dir = tmp_path / "run_race"
    run_dir.mkdir()

    tracker = vb.BaselineTracker.pin_new(sq, run_id="race_root", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    tracker.save_sidecar(run_dir)
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    chk = tracker.check_current(sq, workspace=ws, registry_dir=reg_dir)
    doc = tracker.raise_drift_approval(chk, run_id="race_root", team_id="sq", run_dir=run_dir)
    vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    barrier = threading.Barrier(2)
    results: list = []

    def worker():
        barrier.wait()
        res = tracker.try_adopt_approved(chk, consumed_by_run_id="race_root", run_dir=run_dir)
        results.append(res)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    adopted = [r for r in results if r is not None]
    assert len(adopted) == 1
    assert results.count(None) == 1
    assert tracker.active_version == 2
    assert tracker.active_hash == chk.current_hash
    sidecar = vb.load_sidecar_strict(run_dir)
    assert sidecar is not None and sidecar["active_version"] == 2


def test_crash_between_sidecar_write_and_consumed_write_reconciles_and_blocks_reuse(monkeypatch, tmp_path):
    """P2-1: sidecar v2 저장 직후 `consumed` 기록 전에 중단돼도 다음 조회·재개에서 전방 확정되어 옛 승인을 재사용할 수 없다."""
    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    sq = _team_with_loop()
    run_dir = tmp_path / "run_p2_crash"
    run_dir.mkdir()

    tracker = vb.BaselineTracker.pin_new(sq, run_id="p2_crash_root", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    tracker.save_sidecar(run_dir)
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    chk = tracker.check_current(sq, workspace=ws, registry_dir=reg_dir)
    doc = tracker.raise_drift_approval(chk, run_id="p2_crash_root", team_id="sq", run_dir=run_dir)
    vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # 1) sidecar v2 저장 직후 `_write_consumed_locked` 진입 시 프로세스 중단 시뮬레이션
    real_write_consumed = vb._write_consumed_locked

    def crash_after_sidecar(**kwargs):
        raise RuntimeError("simulated hard crash before consumed write")

    monkeypatch.setattr(vb, "_write_consumed_locked", crash_after_sidecar)
    # consume_approved 는 RuntimeError 를 None 으로 접지만, 디스크에는 v2 sidecar + committing 의도가 남는다
    tracker.try_adopt_approved(chk, consumed_by_run_id="p2_crash_run2", run_dir=run_dir)
    monkeypatch.setattr(vb, "_write_consumed_locked", real_write_consumed)

    # sidecar 는 v2 가 이미 저장돼 있으므로 다음 조회/재개(옛 v1 실행 기준) 시 전방 확정되어 재사용 불가
    assert vb.load_sidecar_strict(run_dir)["active_version"] == 2
    assert vb.find_approved(
        "p2_crash_root",
        old_baseline_hash=tracker.pinned_hash,
        new_baseline_hash=chk.current_hash,
        old_baseline_version=1,
        data_root=data_root,
    ) is None
    assert vb.get_approval(doc["id"], data_root=data_root)["state"] == "consumed"

    # 2) 반대 경우: sidecar v2 저장 전에 중단돼 sidecar 가 v1 그대로면 의도만 지우고 승인은 approved 로 복구
    run_dir_b = tmp_path / "run_p2_crash_before"
    run_dir_b.mkdir()
    tracker_b = vb.BaselineTracker.pin_new(sq, run_id="p2_before_root", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    tracker_b.save_sidecar(run_dir_b)
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 5 + 5 == 10\n", encoding="utf-8")
    chk_b = tracker_b.check_current(sq, workspace=ws, registry_dir=reg_dir)
    doc_b = tracker_b.raise_drift_approval(chk_b, run_id="p2_before_root", team_id="sq", run_dir=run_dir_b)
    vb.decide(doc_b["id"], binding=doc_b["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    target_b = {"kind": vb.APPROVAL_KIND, "root_run_id": "p2_before_root"}
    cur_path_b, _ = vb._target_paths(target_b, data_root=data_root)
    cur_meta_b = json.loads(cur_path_b.read_text(encoding="utf-8"))
    cur_meta_b["committing"] = {
        "approval_id": doc_b["id"],
        "root_run_id": "p2_before_root",
        "consumed_by_run_id": "p2_before_run2",
        "run_dir": str(run_dir_b),
        "target_version": 2,
        "target_hash": chk_b.current_hash,
    }
    cur_path_b.write_text(json.dumps(cur_meta_b), encoding="utf-8")

    found_b = vb.find_approved(
        "p2_before_root",
        old_baseline_hash=tracker_b.active_hash,
        new_baseline_hash=chk_b.current_hash,
        old_baseline_version=1,
        data_root=data_root,
    )
    assert found_b is not None and found_b["state"] == "approved"


@pytest.mark.asyncio
async def test_cancellation_during_baseline_preparation_records_stopped_run_and_cleans_up(monkeypatch, tmp_path):
    """P2-3: 기준선 비동기 준비(`_prepare_verification_baseline`) 중 태스크 취소 시에도 stopped run.json 과 정리가 실행된다."""
    import asyncio

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    r = TeamRunner(
        _team_with_loop(), "Cancel during prepare",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "ok"), models=_models(),
        mode="manual", workspace=ws,
    )

    async def cancel_prepare():
        raise asyncio.CancelledError()

    monkeypatch.setattr(r, "_prepare_verification_baseline", cancel_prepare)
    with pytest.raises(asyncio.CancelledError):
        await r.run()

    assert r.status == "stopped"
    assert r._interrupted is True
    run_json_path = r.run_dir / "run.json"
    assert run_json_path.is_file()
    saved = json.loads(run_json_path.read_text(encoding="utf-8"))
    assert saved["status"] == "stopped"


@pytest.mark.asyncio
async def test_shared_template_evaluator_in_parallel_group_reverifies_all_tagged_instances(monkeypatch, tmp_path):
    """#937 병렬 그룹의 두 리더가 공유 평가자 템플릿(`template#tag#index`)을 펼칠 때 기준선 차단·승인 채택·전체 재검증을 검증한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    shared_team = {
        "meta": {"id": "shared_tmpl_eval", "name": "Shared Template Eval", "status": "verified"},
        "policy": {"workspace": "optional", "max_parallel": 2},
        "graph": {
            "nodes": [
                {
                    "id": "lead_a", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: LEAD_A", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"checks": {"type": "array"}}, "required": ["checks"]},
                },
                {
                    "id": "lead_b", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: LEAD_B", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"checks": {"type": "array"}}, "required": ["checks"]},
                },
                {
                    "id": "eval_worker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: SHARED_EVAL", "is_template": True,
                    "task_kind": "verification", "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
                {
                    "id": "publisher", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: PUBLISHER", "output_contract": "prose",
                },
            ],
            "parallel_groups": [{"id": "g_leads", "nodes": ["lead_a", "lead_b"], "rounds": 1}],
            "edges": [
                {"from": "lead_a", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "lead_b", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "eval_worker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }

    class _SharedAdapter(Adapter):
        spends_money = False

        def __init__(self, *, edit_on_lead_b: bool = False, fail_on_tag: str | None = None):
            super().__init__(_models()[0])
            self.edit_on_lead_b = edit_on_lead_b
            self.fail_on_tag = fail_on_tag
            self.eval_prompts: list[str] = []
            self.published = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: PUBLISHER" in prompt:
                self.published = True
                return AdapterResult(text="PUBLISHED", duration=0.01)
            if "Role: LEAD_A" in prompt:
                return AdapterResult(text=json.dumps({"checks": ["suite_a"]}), duration=0.01)
            if "Role: LEAD_B" in prompt:
                if self.edit_on_lead_b:
                    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
                return AdapterResult(text=json.dumps({"checks": ["suite_b"]}), duration=0.01)
            self.eval_prompts.append(prompt)
            if self.fail_on_tag and self.fail_on_tag in prompt:
                return AdapterResult(text=json.dumps({"verdict": "fail"}), duration=0.01)
            return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)

    # 1) lead_b 가 테스트 기준선을 미승인 편집 -> 평가자 인스턴스 실행 전에 즉시 차단하고 publisher 차단
    ad1 = _SharedAdapter(edit_on_lead_b=True)
    r1 = TeamRunner(
        shared_team, "Shared eval drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad1, models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    assert ad1.published is False
    exec_nodes1 = [e["node"] for e in res1["node_executions"]]
    assert "eval_worker#lead_a#0" not in exec_nodes1
    assert "eval_worker#lead_b#0" not in exec_nodes1
    aid = res1["verification_baseline"]["pending_approval_id"]
    assert aid
    doc = vb.get_approval(aid, data_root=data_root)
    assert doc is not None
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # 2) 승인 후 재개 시 두 번째 태그 인스턴스(eval_worker#lead_b#0)가 실패하면 verified 로 기록하지 않고 publisher 차단
    ad2 = _SharedAdapter(fail_on_tag="suite_b")
    r2 = TeamRunner(
        shared_team, "Shared eval drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad2, models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "verification_failed"
    assert ad2.published is False
    assert res2["verification_baseline"]["active_version"] == 2
    assert res2["verification_baseline"]["verified_baseline_hash"] is None
    exec_nodes2 = [e["node"] for e in res2["node_executions"]]
    assert "eval_worker#lead_a#0" in exec_nodes2
    assert "eval_worker#lead_b#0" in exec_nodes2

    # 3) 재개하여 두 태그 인스턴스 모두 v2 기준선 통과 -> verified_baseline_hash == active_hash 및 publisher 실행
    ad3 = _SharedAdapter()
    r3 = TeamRunner(
        shared_team, "Shared eval drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad3, models=_models(),
        mode="manual", workspace=ws, resume_from=res2,
    )
    res3 = await r3.run()
    assert res3["status"] == "completed"
    assert ad3.published is True
    assert res3["verification_baseline"]["active_version"] == 2
    assert res3["verification_baseline"]["verified_baseline_hash"] == res3["verification_baseline"]["active_hash"]
    v2_execs = {e["node"]: e for e in res3["node_executions"]}
    assert v2_execs["eval_worker#lead_a#0"]["verification_baseline_hash"] == res3["verification_baseline"]["active_hash"]
    assert v2_execs["eval_worker#lead_b#0"]["verification_baseline_hash"] == res3["verification_baseline"]["active_hash"]

    # 4) 비그룹 독립 병렬 리더가 공유 템플릿을 펼칠 때 한 엣지만 통과 후 재개해도 통과한 태그 인스턴스는 유지되고 실패 엣지만 재검증된다
    nongroup_team = {
        **shared_team,
        "graph": {k: v for k, v in shared_team["graph"].items() if k != "parallel_groups"},
    }
    ad4a = _SharedAdapter(fail_on_tag="suite_b")
    r4a = TeamRunner(
        nongroup_team, "Shared eval partial resume",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad4a, models=_models(),
        mode="manual", workspace=ws,
    )
    res4a = await r4a.run()
    assert res4a["status"] == "verification_failed"
    assert ad4a.published is False

    ad4b = _SharedAdapter()
    r4b = TeamRunner(
        nongroup_team, "Shared eval partial resume",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: ad4b, models=_models(),
        mode="manual", workspace=ws, resume_from=res4a,
    )
    res4b = await r4b.run()
    assert res4b["status"] == "completed"
    assert ad4b.published is True
    assert res4b["verification_baseline"]["verified_baseline_hash"] == res4b["verification_baseline"]["active_hash"]
    # lead_a 의 통과한 인스턴스는 재개 스킵되고 실패했던 lead_b 인스턴스만 재실행된다
    exec_nodes4b = [e["node"] for e in res4b["node_executions"]]
    assert "eval_worker#lead_a#0" not in exec_nodes4b
    assert "eval_worker#lead_b#0" in exec_nodes4b


@pytest.mark.asyncio
async def test_cancelled_resume_preserves_sidecar_and_baseline_lineage(monkeypatch, tmp_path):
    """재개 실행이 기준선 준비 도중 취소돼도 새 run_dir 에 기준선 sidecar 를 남겨 후속 재개가 원래 기준선 계보를 이어받는다."""
    import asyncio

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Run 1: 기준선 v1 고정 및 미승인 편집으로 verification_failed 종료
    def handle1(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 9 == 9\n", encoding="utf-8")
            return "edited"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        _team_with_loop(), "Cancel resume lineage",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    pinned_hash = res1["verification_baseline"]["pinned_hash"]

    # Run 2: Run 1 에서 재개하되 `_prepare_verification_baseline` 도중 취소 발생
    r2 = TeamRunner(
        _team_with_loop(), "Cancel resume lineage",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "unused"), models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )

    async def cancel_prepare():
        raise asyncio.CancelledError()

    monkeypatch.setattr(r2, "_prepare_verification_baseline", cancel_prepare)
    with pytest.raises(asyncio.CancelledError):
        await r2.run()

    res2 = json.loads((r2.run_dir / "run.json").read_text(encoding="utf-8"))
    assert res2["status"] == "stopped"
    assert (r2.run_dir / vb.SIDECAR_FILE).is_file()
    sc2 = vb.load_sidecar_strict(r2.run_dir)
    assert sc2 is not None and sc2["pinned_hash"] == pinned_hash

    # Run 3: 취소된 Run 2 에서 다시 재개해도 sidecar_missing 없이 원래 v1 계보를 유지한다
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    r3 = TeamRunner(
        _team_with_loop(), "Cancel resume lineage",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, _n, _p: "ok" if node == "coder" else json.dumps({"verdict": "pass"})),
        models=_models(), mode="manual", workspace=ws, resume_from=res2,
    )
    res3 = await r3.run()
    assert res3["status"] == "completed"
    assert res3["verification_baseline"]["pinned_hash"] == pinned_hash
    assert res3["verification_baseline"]["verified_baseline_hash"] == pinned_hash


# ── Codex gpt-6.3-astra xhigh (HEAD 6203eeba) 리뷰 전 항목 회귀 검사 (P1-1~9, P2-1~7) ──


@pytest.mark.asyncio
async def test_p1_1_chat_metadata_cannot_disable_team_baseline_protection(monkeypatch, tmp_path):
    """P1-1: coder→checker→publisher 팀에서 mode='chat'·source='chat'·chat_session_id 를 넘겨도 보호가 꺼지지 않는다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    team = {
        "meta": {"id": "chat_bypass_team", "name": "Chat Bypass Team", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "checker", "transfer": {"mode": "relay"}},
                {"from": "checker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }

    published = [False]

    class _Ad(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: PUBLISHER" in prompt:
                published[0] = True
                return AdapterResult(text="PUBLISHED", duration=0.01)
            if "Role: CODER" in prompt:
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
                return AdapterResult(text="edited", duration=0.01)
            return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)

    r = TeamRunner(
        team, "Try chat metadata bypass",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _Ad(_models()[0]), models=_models(),
        mode="chat", workspace=ws,
    )
    r.source = "chat"
    r.chat_session_id = "chat_sess_999"
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert published[0] is False
    assert res["verification_baseline"]["protected"] is True
    assert res["verification_baseline"]["pending_approval_id"]


def test_p1_2_forged_approval_json_foreign_sidecar_and_internal_workspace_rejected(monkeypatch, tmp_path):
    """P1-2: 디스크에 직접 위조한 승인 JSON · 위조 history · 타 root_run_id sidecar · 내부 저장소 workspace 를 모두 거부한다."""
    from backend import workspace as ws_mod

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # 1) 내부 저장소 디렉터리(config/runs/inbox)는 워크스페이스로 거부된다
    for internal_name in ("config", "runs", "inbox"):
        internal_dir = data_root / internal_name
        internal_dir.mkdir(parents=True, exist_ok=True)
        with pytest.raises(ws_mod.WorkspaceError):
            ws_mod.validate_and_rev_parse(internal_dir)

    # 2) 서버 HMAC 서명 없이 승인 JSON 파일에 state='approved' + decision 을 직접 덮어쓰면 채택되지 않는다
    team = _team_with_loop()
    tracker = vb.BaselineTracker.pin_new(team, run_id="run_root_a", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    run_a_dir = runs_dir / "2026-12-14" / "run_run_root_a"
    tracker.save_sidecar(run_a_dir)

    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 99 == 99\n", encoding="utf-8")
    check = tracker.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert check.intact is False
    doc = tracker.raise_drift_approval(check, run_id="run_root_a", team_id="verify_team", run_dir=run_a_dir)

    # 승인 파일에 HMAC 없이 위조된 결정 기록(또는 잘못된 MAC 기록)
    rec_path = data_root / "config" / "verification-baseline-approvals" / f"{doc['id']}.json"
    forged = json.loads(rec_path.read_text(encoding="utf-8"))
    forged["state"] = "approved"
    forged["decision"] = {"by": "session", "session": "browser-sess-1234", "at": 1000.0, "mac": "0" * 64}
    rec_path.write_text(json.dumps(forged, indent=2), encoding="utf-8")

    assert vb.find_approved(
        "run_root_a",
        old_baseline_hash=doc["old_baseline_hash"],
        new_baseline_hash=doc["new_baseline_hash"],
        old_baseline_version=1,
        changes_hash=doc["changes_hash"],
        data_root=data_root,
    ) is None
    assert tracker.try_adopt_approved(check, consumed_by_run_id="run_root_a", run_dir=run_a_dir) is None

    # 3) 다른 root_run_id 에서 복사해 온 sidecar 는 계보 복원에서 sidecar_mismatch 로 거부된다
    tracker_b = vb.BaselineTracker.pin_new(team, run_id="run_root_b", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    run_b_dir = runs_dir / "2026-12-14" / "run_run_root_b"
    tracker_b.save_sidecar(run_b_dir)
    # run_a 의 run.json(root_run_id='run_root_a')에 run_b 의 sidecar(root_run_id='run_root_b')를 바꿔치기
    (run_a_dir / vb.SIDECAR_FILE).write_text((run_b_dir / vb.SIDECAR_FILE).read_text(encoding="utf-8"), encoding="utf-8")
    prev_run_a = {
        "run_id": "run_root_a",
        "run_dir": str(run_a_dir),
        "verification_baseline": tracker.to_run_summary(),
    }
    with pytest.raises(vb.BaselineIntegrityError) as exc_mismatch:
        vb.BaselineTracker.restore_from_lineage(prev_run_a, data_root=data_root)
    assert exc_mismatch.value.reason == "sidecar_mismatch"

    # 4) 실제 HMAC 승인 없이 sidecar history 에 v2 채택을 위조 주입해도 복원이 거부된다
    forged_sc = tracker.to_sidecar()
    forged_sc["active_version"] = 2
    forged_sc["active_hash"] = check.current_hash
    forged_sc["active_items"] = check.current_items
    forged_sc["history"].append({
        "version": 2,
        "baseline_hash": check.current_hash,
        "approval_id": doc["id"],
        "adopted_at": 1001.0,
    })
    (run_a_dir / vb.SIDECAR_FILE).write_text(json.dumps(forged_sc, indent=2), encoding="utf-8")
    prev_forged = {
        "run_id": "run_root_a",
        "run_dir": str(run_a_dir),
        "verification_baseline": {k: v for k, v in forged_sc.items() if k != "active_items"},
    }
    with pytest.raises(vb.BaselineIntegrityError) as exc_corrupt:
        vb.BaselineTracker.restore_from_lineage(prev_forged, data_root=data_root)
    assert exc_corrupt.value.reason == "sidecar_corrupt"


@pytest.mark.asyncio
async def test_signed_pin_rejects_replaced_snapshot_and_matching_run_summary(monkeypatch, tmp_path):
    """원래 실행 id 를 그대로 둔 채 v1 정본·요약·현재 파일이 모두 일치해도 최초 서명을 대체할 수 없다."""
    data, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws, team = tmp_path / "repo", _team_with_loop()
    adapter = _ScriptedAdapter(lambda node, *_: '{"verdict":"pass"}' if node == "verifier" else "ok")
    runner = TeamRunner(team, "Check pin", registry_dir=reg, runs_root=runs, models=_models(),
                        workspace=ws, adapter_factory=lambda _m: adapter)
    first = await runner.run()
    assert first["status"] == "completed"
    run_dir = Path(first["run_dir"])
    prev = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    tracker = vb.BaselineTracker.restore_from_lineage(prev, data_root=data)
    assert tracker.check_current(team, workspace=ws, registry_dir=reg).intact
    (ws / "tests/test_app.py").write_text("def test_changed(): pass\n", encoding="utf-8")
    snap = vb.capture_snapshot(team, workspace=ws, registry_dir=reg, data_root=data)
    changed = snap["baseline_hash"]
    assert changed != tracker.pinned_hash
    sc = tracker.to_sidecar()
    sc.update(active_items=snap["items"], active_hash=changed, pinned_hash=changed, verified_baseline_hash=changed)
    sc["history"][0].update(baseline_hash=changed, snapshot_hash=vb._digest(snap["items"]))
    (run_dir / vb.SIDECAR_FILE).write_text(json.dumps(sc), encoding="utf-8")
    for name in ("run.json", "launch.json"):
        path = run_dir / name
        if path.exists():
            obj = json.loads(path.read_text(encoding="utf-8"))
            obj["verification_baseline"] = {k: v for k, v in sc.items() if k != "active_items"}
            path.write_text(json.dumps(obj), encoding="utf-8")
    prev = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert prev["verification_baseline"]["root_run_id"] == first["run_id"]
    with pytest.raises(vb.BaselineIntegrityError, match="authentication failed"):
        vb.BaselineTracker.restore_from_lineage(prev, data_root=data)
    tracker.pinned_hash = tracker.active_hash = changed
    tracker.active_items, tracker.history = sc["active_items"], sc["history"]
    with pytest.raises(vb.BaselineIntegrityError, match="authentication failed"):
        tracker.check_current(team, workspace=ws, registry_dir=reg)
    adapter.calls.clear()
    resumed = await TeamRunner(team, "Check pin", registry_dir=reg, runs_root=runs, models=_models(),
                               workspace=ws, adapter_factory=lambda _m: adapter, resume_from=prev).run()
    assert resumed["status"] == "verification_failed" and not adapter.calls
    assert resumed["verification_baseline"]["status"] == "sidecar_corrupt"


def _approved_drift(monkeypatch, tmp_path):
    data, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws, team = tmp_path / "repo", _team_with_loop()
    a, b = [vb.BaselineTracker.pin_new(team, run_id=rid, workspace=ws, registry_dir=reg, data_root=data)
            for rid in ("root_a", "root_b")]
    a.save_sidecar(runs / "a")
    b.save_sidecar(runs / "b")
    (ws / "tests/test_app.py").write_text("def test_changed(): pass\n", encoding="utf-8")
    check = a.check_current(team, workspace=ws, registry_dir=reg)
    assert check == b.check_current(team, workspace=ws, registry_dir=reg)
    pending = a.raise_drift_approval(check, run_id=a.root_run_id, team_id="verify_team", run_dir=runs / "a")
    approved = vb.decide(pending["id"], binding=pending["binding"], session="browser-test", data_root=data)
    return data, a, b, check, approved


def _current_path(tracker, data):
    return vb._target_paths({"kind": vb.APPROVAL_KIND, "root_run_id": tracker.root_run_id}, data_root=data)[0]


def _transition(doc):
    return {k: doc[k] for k in ("old_baseline_version", "old_baseline_hash", "new_baseline_hash", "changes_hash")}


def test_signed_approval_never_crosses_lineages_even_with_identical_drift(monkeypatch, tmp_path):
    data, a, b, check, approved = _approved_drift(monkeypatch, tmp_path)
    current_a, current_b = _current_path(a, data), _current_path(b, data)
    current_b.write_bytes(current_a.read_bytes())
    before = (data / "runs/b" / vb.SIDECAR_FILE).read_bytes()
    assert vb.find_current("root_b", data_root=data) is None
    assert vb.find_approved("root_b", **_transition(approved), data_root=data) is None
    assert vb.consume_approved("root_b", **_transition(approved), consumed_by_run_id="b2", data_root=data) is None
    assert b.try_adopt_approved(check, run_dir=data / "runs/b") is None
    assert b.active_version == 1 and (data / "runs/b" / vb.SIDECAR_FILE).read_bytes() == before
    assert b.invalidate_stale_on_revert() is None
    assert vb.get_approval(approved["id"], data_root=data)["state"] == "approved"
    assert a.try_adopt_approved(check, run_dir=data / "runs/a")["state"] == "consumed"


def test_signed_approval_recovery_cannot_consume_another_lineage(monkeypatch, tmp_path):
    data, a, b, check, approved = _approved_drift(monkeypatch, tmp_path)
    with monkeypatch.context() as m:
        def interrupt(**kwargs):
            raise RuntimeError("interrupted")
        m.setattr(vb, "_write_consumed_locked", interrupt)
        assert a.try_adopt_approved(check, run_dir=data / "runs/a") is None
    current_a, current_b = _current_path(a, data), _current_path(b, data)
    current_b.write_bytes(current_a.read_bytes())
    assert vb.find_approved("root_b", **_transition(approved), data_root=data) is None
    assert vb._record(approved["id"], data_root=data)[1]["state"] == "approved"
    assert vb.get_approval(approved["id"], data_root=data)["state"] == "consumed"


@pytest.mark.parametrize("field", ["expires_at", "state", "consumed_at", "consumed_by_run_id", "adopted_baseline_version"])
def test_signed_approval_rejects_expiry_edits_and_consumption_replay(monkeypatch, tmp_path, field):
    from types import SimpleNamespace

    data, a, _, check, approved = _approved_drift(monkeypatch, tmp_path)
    current = _current_path(a, data)
    original_pointer = current.read_bytes()
    path = vb._approvals_dir(data) / (approved["id"] + ".json")
    if field == "expires_at":
        monkeypatch.setattr(vb, "time", SimpleNamespace(time=lambda: approved["expires_at"] + 1))
        assert vb.get_approval(approved["id"], data_root=data)["state"] == "expired"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["expires_at"] += 3600
    else:
        consumed = a.try_adopt_approved(check, run_dir=data / "runs/a")
        assert consumed["decision"]["mac"] != approved["decision"]["mac"]
        assert vb._valid_decision(consumed, data_root=data)
        record = json.loads(path.read_text(encoding="utf-8"))
        if field == "state":
            record["state"] = "approved"
            for key in ("consumed_at", "consumed_by_run_id", "adopted_baseline_version"):
                record.pop(key)
        else:
            record[field] = "other" if field == "consumed_by_run_id" else record[field] + 1
        current.write_bytes(original_pointer)
    path.write_text(json.dumps(record), encoding="utf-8")
    assert not vb._valid_decision(record, data_root=data)
    with pytest.raises(vb.ApprovalError) as exc:
        vb.get_approval(approved["id"], data_root=data)
    assert exc.value.reason == "invalid_approval_signature"
    assert vb.find_approved("root_a", **_transition(approved), data_root=data) is None
    assert vb.consume_approved("root_a", **_transition(approved), consumed_by_run_id="a2", data_root=data) is None


def test_keyring_unavailable_restarts_with_private_key_and_same_approval(monkeypatch, tmp_path, fake_keyring):
    import stat
    import subprocess

    from backend import private_paths
    from backend.executor.adapters.cli_common import clean_env

    fake_keyring.broken = True
    data, _, _, _, approved = _approved_drift(monkeypatch, tmp_path)
    folder = data / "config" / vb.signing.KEY_DIR
    key_path, = folder.glob("*.key")
    private_paths.check_private(folder)
    private_paths.check_private(key_path)
    if os.name != "nt":
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert not list((data / "runs").rglob("*.key"))
    assert vb._is_secret_path(key_path.relative_to(data).as_posix())
    assert vb._is_secret_path(f"config/{folder.name}/signing.key.tmp")
    # 새 인터프리터가 v1 과 결정을 읽고 실제 채택까지 마친 뒤 원 프로세스가 v2 를 복원한다.
    script = """
import json
import sys
from backend import storage, verification_baseline as vb
root = storage.root()
run_dir = root / "runs/a"
tracker = vb.BaselineTracker.restore_from_lineage({"run_id": "root_a", "run_dir": str(run_dir)})
check = tracker.check_current(json.load(sys.stdin), workspace=root.parent / "repo")
assert not check.intact
assert tracker.try_adopt_approved(check, run_dir=run_dir)["state"] == "consumed"
"""
    env = {**clean_env(), "NABLA_ROOT": str(data), "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring"}
    child = subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[2], env=env,
        input=json.dumps(_team_with_loop()), text=True, capture_output=True, timeout=60,
    )
    assert child.returncode == 0
    assert not child.stdout
    fake_keyring.broken = False
    assert vb.get_approval(approved["id"])["state"] == "consumed"
    resumed = vb.BaselineTracker.restore_from_lineage({"run_id": "root_a", "run_dir": str(data / "runs/a")})
    assert resumed.active_version == 2
    assert resumed.check_current(_team_with_loop(), workspace=tmp_path / "repo").intact


def test_private_key_damage_blocks_restore_and_does_not_rotate(monkeypatch, tmp_path, fake_keyring):
    fake_keyring.broken = True
    data, a, _, _, approved = _approved_drift(monkeypatch, tmp_path)
    key_path, = (data / "config" / vb.signing.KEY_DIR).glob("*.key")
    key_path.write_bytes(b"")
    with pytest.raises(vb.BaselineIntegrityError) as exc:
        a.check_current(_team_with_loop(), workspace=tmp_path / "repo")
    assert exc.value.reason == "signing_key_unavailable"
    with pytest.raises(vb.ApprovalError) as error:
        vb.get_approval(approved["id"], data_root=data)
    assert error.value.reason == "signing_key_unavailable"
    assert str(tmp_path) not in str(error.value) and key_path.stat().st_size == 0


def test_keyring_is_scoped_to_data_root_and_never_uses_real_backend(monkeypatch, tmp_path, fake_keyring):
    data, a, _, _, _ = _approved_drift(monkeypatch, tmp_path)
    assert not (data / "config" / vb.signing.KEY_DIR).exists()
    assert any(op == "set" for op, _ in fake_keyring.calls)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(other))
    vb.BaselineTracker.pin_new(_team_with_loop(), run_id="root_a", workspace=tmp_path / "repo")
    with pytest.raises(vb.BaselineIntegrityError, match="authentication failed"):
        vb.load_sidecar_strict(data / "runs/a")
    assert vb.load_sidecar_strict(data / "runs/a", data_root=data)["active_hash"] == a.active_hash


def test_snapshot_metadata_and_initial_history_remain_authenticated_after_adoption(monkeypatch, tmp_path):
    data, a, _, check, _ = _approved_drift(monkeypatch, tmp_path)
    run_dir = data / "runs/a"
    assert a.try_adopt_approved(check, run_dir=run_dir)["state"] == "consumed"
    prev = {"run_id": "root_a", "run_dir": str(run_dir), "verification_baseline": a.to_run_summary()}
    assert vb.BaselineTracker.restore_from_lineage(prev, data_root=data).active_version == 2
    for field in ("history", "active_items"):
        sc = a.to_sidecar()
        if field == "history":
            sc["history"][0]["adopted_at"] = sc["pinned_at"] = "changed"
        else:
            sc["active_items"][0]["size"] = 100001
            assert vb.baseline_hash_of(sc["active_items"]) == sc["active_hash"]
        (run_dir / vb.SIDECAR_FILE).write_text(json.dumps(sc), encoding="utf-8")
        with pytest.raises(vb.BaselineIntegrityError):
            vb.BaselineTracker.restore_from_lineage(prev, data_root=data)


@pytest.mark.parametrize("adopted", [False, True])
def test_unsigned_approval_never_authorizes_resume_or_adoption(monkeypatch, tmp_path, adopted):
    data, a, _, check, approved = _approved_drift(monkeypatch, tmp_path)
    run_dir = data / "runs/a"
    if adopted:
        a.try_adopt_approved(check, run_dir=run_dir)
    path = vb._approvals_dir(data) / (approved["id"] + ".json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["decision"]["mac"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    view = vb.get_approval(approved["id"], data_root=data)
    assert view["state"] == "unverified" and view["reason"] == "unsigned_approval"
    assert "Start a new run" in view["message"]
    if adopted:
        with pytest.raises(vb.BaselineIntegrityError) as exc:
            vb.BaselineTracker.restore_from_lineage({"run_id": "root_a", "run_dir": str(run_dir)}, data_root=data)
        assert exc.value.reason == "unsigned_approval"
    else:
        assert a.try_adopt_approved(check, run_dir=run_dir) is None
        assert a.active_version == 1
    assert json.loads(path.read_text(encoding="utf-8")) == doc


@pytest.mark.asyncio
async def test_p1_3_pre_eval_drift_skips_evaluator_and_mid_eval_revert_blocks_publisher(monkeypatch, tmp_path):
    """P1-3: 평가자 전 드리프트 시 평가자/publisher 둘 다 실행되지 않고, 평가 도중 일시 변경·복구도 publisher 를 차단한다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    orig = (ws / "tests" / "test_app.py").read_text(encoding="utf-8")

    team = {
        "meta": {"id": "p1_3_team", "name": "P1-3 Team", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "checker", "transfer": {"mode": "relay"}},
                {"from": "checker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }

    calls: list[str] = []

    class _MidRevertAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: CODER" in prompt:
                calls.append("coder")
                return AdapterResult(text="ok", duration=0.01)
            if "Role: CHECKER" in prompt:
                calls.append("checker")
                # 평가자 실행 도중 테스트를 바꿨다가 원래 내용으로 복구
                (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
                (ws / "tests" / "test_app.py").write_text(orig, encoding="utf-8")
                return AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            calls.append("publisher")
            return AdapterResult(text="PUBLISHED", duration=0.01)

    r = TeamRunner(
        team, "Mid-eval transient edit",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _MidRevertAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert "publisher" not in calls
    assert res["verification_baseline"]["status"] == "baseline_mutated_during_eval"
    assert res["verification_baseline"]["verified_baseline_hash"] is None


def test_p1_4_declared_globs_cover_zero_dir_double_star_and_skip_dirs(monkeypatch, tmp_path):
    """P1-4: 명시 glob `qa/**/*.txt` 는 `qa/checks.txt` 를 보호하고, `build/qa/*.dat` 도 `_SKIP_DIRS` 예외로 보호한다."""
    data_root, reg_dir, _runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / "qa").mkdir(parents=True, exist_ok=True)
    (ws / "qa" / "checks.txt").write_text("check-1\n", encoding="utf-8")
    (ws / "build" / "qa").mkdir(parents=True, exist_ok=True)
    (ws / "build" / "qa" / "golden.dat").write_text("golden-v1\n", encoding="utf-8")
    (ws / "build" / "unrelated.py").write_text("x = 1\n", encoding="utf-8")

    team = _team_with_loop()
    team["policy"]["verification_baseline"] = {
        "paths": ["qa/**/*.txt"],
        "fixtures": ["build/qa/*.dat"],
    }
    tracker = vb.BaselineTracker.pin_new(team, run_id="glob_run_1", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    paths = {it["path"] for it in tracker.active_items if it.get("kind") == "workspace_file"}
    assert "qa/checks.txt" in paths
    assert "build/qa/golden.dat" in paths
    assert "build/unrelated.py" not in paths

    # 두 경로 모두 변경 시 드리프트로 감지된다
    (ws / "qa" / "checks.txt").write_text("check-tampered\n", encoding="utf-8")
    c1 = tracker.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert c1.intact is False and any(ch["path"] == "qa/checks.txt" for ch in c1.changes)

    (ws / "qa" / "checks.txt").write_text("check-1\n", encoding="utf-8")
    (ws / "build" / "qa" / "golden.dat").write_text("golden-tampered\n", encoding="utf-8")
    c2 = tracker.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert c2.intact is False and any(ch["path"] == "build/qa/golden.dat" for ch in c2.changes)


@pytest.mark.asyncio
async def test_p1_5_approved_skill_update_refreshes_evaluator_prompt_and_soul_change_drifts(monkeypatch, tmp_path):
    """P1-5: 승인된 Skill 변경은 재개 평가자 프롬프트에 새 본문을 반영하고, 평가자 soul 변경도 기준선 드리프트로 감지한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (reg_dir / "skills").mkdir(parents=True, exist_ok=True)
    (reg_dir / "souls").mkdir(parents=True, exist_ok=True)
    skill_file = reg_dir / "skills" / "verify_checklist.md"
    soul_file = reg_dir / "souls" / "strict_reviewer.md"
    skill_file.write_text("# Checklist\n- CHECK_V1_MARKER\n", encoding="utf-8")
    soul_file.write_text("Be strict v1.\n", encoding="utf-8")

    team = _team_with_loop()
    verifier_node = next(n for n in team["graph"]["nodes"] if n["id"] == "verifier")
    verifier_node["skills"] = ["verify_checklist.md"]
    verifier_node["soul"] = "strict_reviewer.md"
    verifier_node["repository_context"] = {
        "schema_version": 1,
        "skills": [{
            "id": "verify_checklist.md",
            "body": "# Checklist\n- CHECK_V1_MARKER",
            "definition_hash": "0" * 64,
            "via": [{"scope": "node"}],
        }],
        "evals": [],
        "bundles": [],
        "mcp_servers": [],
        "omitted": [],
        "skill_notice": "",
    }

    # 1) coder 가 skill 파일을 V2 로 바꾸면 드리프트 감지 후 승인 요청 생성
    def handle1(node, _n, _prompt):
        if node == "coder":
            skill_file.write_text("# Checklist\n- CHECK_V2_MARKER\n", encoding="utf-8")
            return "updated skill"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        team, "Skill update",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # 2) 승인 후 재개 시 평가자 프롬프트가 구 repository_context(V1)가 아니라 새 승인 Skill(V2)을 받는다
    seen_verifier_prompts: list[str] = []

    def handle2(node, _n, prompt):
        if node == "verifier":
            seen_verifier_prompts.append(prompt)
            return json.dumps({"verdict": "pass"})
        return "ok"

    r2 = TeamRunner(
        team, "Skill update",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle2), models=_models(),
        mode="manual", workspace=ws, resume_from=res1,
    )
    res2 = await r2.run()
    assert res2["status"] == "completed"
    assert seen_verifier_prompts
    assert "CHECK_V2_MARKER" in seen_verifier_prompts[-1]
    assert "CHECK_V1_MARKER" not in seen_verifier_prompts[-1]

    # 3) 평가자 soul 파일 변경도 기준선 드리프트로 감지된다
    tracker3 = vb.BaselineTracker.pin_new(team, run_id="soul_run_1", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    soul_file.write_text("Be lenient v2.\n", encoding="utf-8")
    soul_check = tracker3.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert soul_check.intact is False
    assert any(ch.get("path", "").endswith("verifier") for ch in soul_check.changes)


@pytest.mark.asyncio
async def test_p1_6_supervisor_outer_retry_and_exhausted_retry_block_downstream_publisher(monkeypatch, tmp_path):
    """P1-6: 감독자 관리 작업 · 바깥 재시도 루프 · 재시도 상한 소진 모두 검증 미확정 시 publisher 를 차단한다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Case A: 감독자(dispatch=True) 가 checker 실패 상태에서 종료해도 하류 publisher 는 실행되지 않는다
    sup_team = {
        "meta": {"id": "sup_protected", "name": "Sup Protected", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "manager", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: MANAGER", "dispatch": True,
                    "output_contract": "structured_json",
                    "output_schema": {"next": "coder|checker|done"},
                },
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "manager", "to": "coder", "condition": "output.next == 'coder'", "transfer": {"mode": "relay"}},
                {"from": "manager", "to": "checker", "condition": "output.next == 'checker'", "transfer": {"mode": "relay"}},
                {"from": "coder", "to": "manager", "max_iterations": 2, "transfer": {"mode": "relay"}},
                {"from": "checker", "to": "manager", "max_iterations": 2, "transfer": {"mode": "relay"}},
                {"from": "manager", "to": "publisher", "condition": "output.next == 'done'", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
            "final_outputs": ["publisher", "manager"],
        },
    }
    sup_calls: list[str] = []
    mgr_turns = [json.dumps({"next": "coder"}), json.dumps({"next": "checker"}), json.dumps({"next": "done"})]

    class _SupAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: MANAGER" in prompt:
                sup_calls.append("manager")
                return AdapterResult(text=mgr_turns.pop(0) if mgr_turns else json.dumps({"next": "done"}), duration=0.01)
            if "Role: CODER" in prompt:
                sup_calls.append("coder")
                return AdapterResult(text="coded", duration=0.01)
            if "Role: CHECKER" in prompt:
                sup_calls.append("checker")
                return AdapterResult(text=json.dumps({"verdict": "fail"}), duration=0.01)
            sup_calls.append("publisher")
            return AdapterResult(text="PUBLISHED", duration=0.01)

    r_sup = TeamRunner(
        sup_team, "Supervisor gate",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _SupAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_sup = await r_sup.run()
    assert res_sup["status"] == "verification_failed"
    assert "publisher" not in sup_calls

    # Case B: 재시도 한도 소진(max_iterations=1) 시 보호 팀의 하류 publisher 는 실행되지 않는다
    exh_team = _team_with_loop()
    exh_team["graph"]["edges"][1]["max_iterations"] = 1
    exh_team["graph"]["nodes"].append({
        "id": "publisher", "kind": "agent", "model": {"id": "mock_model"},
        "role_prompt": "Role: PUBLISHER", "output_contract": "prose",
    })
    exh_team["graph"]["edges"].append({"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}})
    exh_team["graph"]["final_output"] = "publisher"
    exh_calls: list[str] = []

    class _ExhAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: PUBLISHER" in prompt:
                exh_calls.append("publisher")
                return AdapterResult(text="PUBLISHED", duration=0.01)
            if "Verify the changes" in prompt:
                exh_calls.append("verifier")
                return AdapterResult(text=json.dumps({"verdict": "fail", "feedback": "still failing"}), duration=0.01)
            exh_calls.append("coder")
            return AdapterResult(text=f"attempt {len(exh_calls)}", duration=0.01)

    r_exh = TeamRunner(
        exh_team, "Exhausted loop gate",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ExhAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_exh = await r_exh.run()
    assert res_exh["status"] == "verification_failed"
    assert "publisher" not in exh_calls

    # Case C: 바깥 재시도 루프 본문 안의 독립 평가자(inner_checker -> inner_pub)가 실패하면 inner_pub 을 실행하지 않는다
    outer_team = {
        "meta": {"id": "outer_retry_protected", "name": "Outer Retry Protected", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "inner_checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: INNER_CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "inner_pub", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: INNER_PUB", "output_contract": "prose"},
                {
                    "id": "outer_checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: OUTER_CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json",
                    "output_schema": {"verdict": "pass|fail"},
                },
            ],
            "edges": [
                {"from": "coder", "to": "inner_checker", "transfer": {"mode": "relay"}},
                {"from": "inner_checker", "to": "inner_pub", "transfer": {"mode": "relay"}},
                {"from": "inner_pub", "to": "outer_checker", "transfer": {"mode": "relay"}},
                {"from": "outer_checker", "to": "coder", "condition": "output.verdict != 'pass'", "max_iterations": 2, "transfer": {"mode": "relay"}},
            ],
            "final_output": "outer_checker",
        },
    }
    outer_calls: list[str] = []
    inner_verdicts = [json.dumps({"verdict": "pass"}), json.dumps({"verdict": "fail"})]
    outer_verdicts = [json.dumps({"verdict": "fail"}), json.dumps({"verdict": "pass"})]

    class _OuterAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: CODER" in prompt:
                outer_calls.append("coder")
                return AdapterResult(text=f"code-{len(outer_calls)}", duration=0.01)
            if "Role: INNER_CHECKER" in prompt:
                outer_calls.append("inner_checker")
                return AdapterResult(text=inner_verdicts.pop(0), duration=0.01)
            if "Role: INNER_PUB" in prompt:
                outer_calls.append("inner_pub")
                return AdapterResult(text="INNER_PUBLISHED", duration=0.01)
            outer_calls.append("outer_checker")
            return AdapterResult(text=outer_verdicts.pop(0), duration=0.01)

    r_out = TeamRunner(
        outer_team, "Outer retry inner gate",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _OuterAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_out = await r_out.run()
    assert res_out["status"] == "verification_failed"
    # 1회차(inner_checker pass)만 inner_pub 이 돌았고, 2회차(inner_checker fail)에서는 inner_pub 이 차단됐다
    assert outer_calls.count("inner_pub") == 1


@pytest.mark.asyncio
async def test_p1_7_shared_template_skipped_last_spawn_direct_agg_and_empty_spawn_block_downstream(monkeypatch, tmp_path):
    """P1-7: 공유 템플릿 마지막 스폰 스킵 · 두 리더 직접 집계 · 0건 스폰(no_items) 모두 하류/집계를 차단한다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Case A: lead_a 는 실패 인스턴스를 펼치고, 마지막 리더 lead_b 는 분기 스킵 -> _settle_skipped_spawns 가 publisher 차단
    skip_last_team = {
        "meta": {"id": "p1_7_skip_last", "name": "P1-7 Skip Last", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "router", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: ROUTER",
                    "output_contract": "structured_json", "output_schema": {"route": "only_a|both"},
                },
                {
                    "id": "lead_a", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: LEAD_A",
                    "output_contract": "structured_json", "output_schema": {"checks": "list"},
                },
                {
                    "id": "lead_b", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: LEAD_B",
                    "output_contract": "structured_json", "output_schema": {"checks": "list"},
                },
                {
                    "id": "eval_worker", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: EVAL_W",
                    "is_template": True, "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "router", "to": "lead_a", "transfer": {"mode": "relay"}},
                {"from": "router", "to": "lead_b", "condition": "output.route == 'both'", "transfer": {"mode": "relay"}},
                {"from": "lead_a", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "lead_b", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "eval_worker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_a = [False]

    class _SkipLastAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: ROUTER" in prompt:
                return AdapterResult(text=json.dumps({"route": "only_a"}), duration=0.01)
            if "Role: LEAD_A" in prompt:
                return AdapterResult(text=json.dumps({"checks": ["suite_a"]}), duration=0.01)
            if "Role: EVAL_W" in prompt:
                return AdapterResult(text=json.dumps({"verdict": "fail"}), duration=0.01)
            pub_a[0] = True
            return AdapterResult(text="PUBLISHED", duration=0.01)

    r_a = TeamRunner(
        skip_last_team, "P1-7 skip last",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _SkipLastAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_a = await r_a.run()
    assert res_a["status"] == "verification_failed"
    assert pub_a[0] is False

    # Case B: 두 리더 모두 활성이고 eval_worker -> lead_a 직접 집계 루프가 있을 때 첫 실패 결과를 집계로 넘기지 않는다
    direct_agg_team = {
        "meta": {"id": "p1_7_direct_agg", "name": "P1-7 Direct Agg", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "lead_a", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: LEAD_A",
                    "output_contract": "structured_json", "output_schema": {"checks": "list", "final_answer": "str"},
                },
                {
                    "id": "lead_b", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: LEAD_B",
                    "output_contract": "structured_json", "output_schema": {"checks": "list"},
                },
                {
                    "id": "eval_worker", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: EVAL_W",
                    "is_template": True, "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
            ],
            "edges": [
                {"from": "lead_a", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "lead_b", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "eval_worker", "to": "lead_a", "max_iterations": 1, "transfer": {"mode": "relay"}},
            ],
            "final_output": "lead_a",
        },
    }
    lead_a_calls = [0]

    class _DirectAggAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: LEAD_A" in prompt:
                lead_a_calls[0] += 1
                return AdapterResult(text=json.dumps({"checks": ["suite_a"], "final_answer": "done"}), duration=0.01)
            if "Role: LEAD_B" in prompt:
                return AdapterResult(text=json.dumps({"checks": ["suite_b"]}), duration=0.01)
            return AdapterResult(text=json.dumps({"verdict": "fail"}), duration=0.01)

    r_b = TeamRunner(
        direct_agg_team, "P1-7 direct agg",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _DirectAggAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_b = await r_b.run()
    assert res_b["status"] == "verification_failed"
    # lead_a 는 최초 팬아웃 1회만 돌고 실패 결과를 받는 집계 호출(2회차)은 차단된다
    assert lead_a_calls[0] == 1

    # Case C: 스폰 평가자 템플릿에 모든 리더가 빈 목록(checks=[])을 낸 경우(no_items) 통과로 간주하지 않고 publisher 차단
    empty_spawn_team = {
        "meta": {"id": "p1_7_empty_spawn", "name": "P1-7 Empty Spawn", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "lead_a", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: LEAD_A",
                    "output_contract": "structured_json", "output_schema": {"checks": "list"},
                },
                {
                    "id": "eval_worker", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: EVAL_W",
                    "is_template": True, "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "lead_a", "to": "eval_worker", "spawn": {"from_field": "checks", "max_instances": 2}, "transfer": {"mode": "relay"}},
                {"from": "eval_worker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_c = [False]

    class _EmptySpawnAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: LEAD_A" in prompt:
                return AdapterResult(text=json.dumps({"checks": []}), duration=0.01)
            pub_c[0] = True
            return AdapterResult(text="PUBLISHED", duration=0.01)

    r_c = TeamRunner(
        empty_spawn_team, "P1-7 empty spawn",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _EmptySpawnAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res_c = await r_c.run()
    assert res_c["status"] == "verification_failed"
    assert pub_c[0] is False


@pytest.mark.asyncio
async def test_p1_8_routine_finalize_worktree_checks_actual_git_tree_and_rejects_missing_hashes(monkeypatch, tmp_path):
    """P1-8: Routine finalize_worktree 는 게시할 Git 트리를 실제 검증 기준선과 대조하고 해시 누락 요약도 거부한다."""
    import subprocess
    from datetime import datetime, timezone
    from backend.automations import team_routines

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "routine_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-b", "routine/test-branch"], cwd=repo, check=True, capture_output=True)

    # 1) 정상 검증 완료된 실행(src/app.py 만 수정, tests/test_app.py 무결)
    def handle_ok(node, _n, _prompt):
        if node == "coder":
            (repo / "src" / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
            return "improved add"
        return json.dumps({"verdict": "pass"})

    r = TeamRunner(
        _team_with_loop(), "Routine task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_ok), models=_models(),
        mode="manual", workspace=repo,
    )
    res = await r.run()
    assert res["status"] == "completed"

    routine = {"id": "rt-p18", "name": "P1-8 Routine", "delivery": "branch", "guards": {"allowed_paths": ["src/**", "tests/**"]}}
    project = {"project_id": "proj-1", "name": "Demo", "github_status": False, "clones": [{"path": str(repo)}]}
    wt = {"worktree_id": "wt-1", "path": str(repo), "branch": "routine/test-branch", "base_commit": base_sha}
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    # 2) 요약에 해시 둘 다 None 인 위조/불완전 요약은 차단된다
    bad_summary_res = {
        **res,
        "verification_baseline": {"schema": 1, "protected": True, "status": "verified", "baseline_intact": True, "has_evaluator": True},
    }
    out_missing_hash = team_routines.finalize_worktree(routine, project, wt, bad_summary_res, {"title": "Fix", "body": "ok"}, now)
    assert out_missing_hash["outcome"] == "dirty_failed"

    # 3) 검증 종료 후 테스트 파일이 변경되면 실제 게시 트리 대조에서 dirty_failed 로 차단된다
    (repo / "tests" / "test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    out_post_edit = team_routines.finalize_worktree(routine, project, wt, res, {"title": "Fix", "body": "ok"}, now)
    assert out_post_edit["outcome"] == "dirty_failed"

    # 4) 테스트 파일이 검증된 기준선과 일치하면 정상적으로 branch_ready 게시된다
    (repo / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    out_clean = team_routines.finalize_worktree(routine, project, wt, res, {"title": "Fix", "body": "ok"}, now)
    assert out_clean["outcome"] == "branch_ready"


@pytest.mark.asyncio
async def test_p2_1_cancellation_during_adopt_keeps_run_json_sidecar_and_approval_consistent(monkeypatch, tmp_path):
    """P2-1: try_adopt_approved 스레드 실행 중 취소가 들어와도 완료까지 대기해 run.json · sidecar · 승인 소비 상태가 일치한다."""
    import asyncio
    import threading

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # Run 1: 드리프트 발생 + 승인
    def handle1(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "edited"
        return json.dumps({"verdict": "pass"})

    r1 = TeamRunner(
        _team_with_loop(), "Adopt cancel race",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle1), models=_models(),
        mode="manual", workspace=ws,
    )
    res1 = await r1.run()
    assert res1["status"] == "verification_failed"
    aid = res1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    # Run 2: 재개 중 try_adopt_approved 스레드가 들어간 시점에 태스크 취소
    r2 = TeamRunner(
        _team_with_loop(), "Adopt cancel race",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=ws, resume_from=res1,
    )
    entered = threading.Event()
    proceed = threading.Event()
    orig_adopt = r2._baseline.try_adopt_approved

    def slow_adopt(*args, **kwargs):
        entered.set()
        proceed.wait(timeout=5.0)
        return orig_adopt(*args, **kwargs)

    monkeypatch.setattr(r2._baseline, "try_adopt_approved", slow_adopt)

    task = asyncio.create_task(r2.run())
    for _ in range(200):
        if entered.is_set():
            break
        await asyncio.sleep(0.01)
    assert entered.is_set()
    task.cancel()
    await asyncio.sleep(0.05)
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    res2 = json.loads((r2.run_dir / "run.json").read_text(encoding="utf-8"))
    sc2 = vb.load_sidecar_strict(r2.run_dir)
    assert sc2 is not None
    assert res2["verification_baseline"]["active_version"] == 2
    assert sc2["active_version"] == 2
    assert res2["verification_baseline"]["active_hash"] == sc2["active_hash"]
    assert vb.get_approval(aid, data_root=data_root)["state"] == "consumed"

    # Run 3: Run 2 에서 재개 시 sidecar_mismatch 없이 v2 로 정상 검증 완료된다
    r3 = TeamRunner(
        _team_with_loop(), "Adopt cancel race",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=ws, resume_from=res2,
    )
    res3 = await r3.run()
    assert res3["status"] == "completed"
    assert res3["verification_baseline"]["active_version"] == 2
    assert res3["verification_baseline"]["verified_baseline_hash"] == sc2["active_hash"]


def test_p2_4_legacy_squad_prefix_approval_and_sidecar_compat(monkeypatch, tmp_path):
    """옛 접두사의 서명된 계보는 허위 diff 없이 호환하고, 서명 이전 기록은 조회만 허용한다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    team = _team_with_loop()

    # 구 세대(squad:node/) 접두사로 고정된 sidecar 구성
    legacy_snap = vb.capture_snapshot(team, workspace=ws, registry_dir=reg_dir, data_root=data_root, evaluator_prefix="squad:node/")
    legacy_items = legacy_snap["items"]
    assert any(it.get("path") == "squad:node/verifier" for it in legacy_items)
    legacy_hash = legacy_snap["baseline_hash"]
    run_dir = runs_dir / "2026-12-14" / "run_legacy_01"
    run_dir.mkdir(parents=True, exist_ok=True)
    legacy_sc = {
        "schema": vb.SCHEMA,
        "protected": True,
        "root_run_id": "legacy_01",
        "pinned_version": 1,
        "pinned_hash": legacy_hash,
        "active_version": 1,
        "active_hash": legacy_hash,
        "verified_baseline_hash": None,
        "baseline_intact": True,
        "has_evaluator": True,
        "status": "intact",
        "pending_approval_id": None,
        "item_count": len(legacy_items),
        "history": [{"version": 1, "baseline_hash": legacy_hash, "approval_id": None, "adopted_at": 1000.0}],
        "drifts": [],
        "active_items": legacy_items,
    }
    (run_dir / vb.SIDECAR_FILE).write_text(json.dumps(legacy_sc, indent=2), encoding="utf-8")

    inspected = vb.load_sidecar(run_dir, data_root=data_root)
    assert inspected["status"] == "unsigned_baseline" and not inspected["baseline_intact"]
    with pytest.raises(vb.BaselineIntegrityError, match="Start a new run") as exc:
        vb.BaselineTracker.restore_from_lineage(
            {"run_id": "legacy_01", "run_dir": str(run_dir)}, data_root=data_root,
        )
    assert exc.value.reason == "unsigned_baseline"
    assert json.loads((run_dir / vb.SIDECAR_FILE).read_text(encoding="utf-8")) == legacy_sc

    # 별도의 새 실행에서 구 접두사를 쓴 스냅샷을 정상 고정한다. 무서명 원본은 그대로 둔다.
    run_dir = runs_dir / "2026-12-14" / "run_signed_legacy"
    with monkeypatch.context() as m:
        m.setattr(vb, "capture_snapshot", lambda *a, **kw: legacy_snap)
        signed = vb.BaselineTracker.pin_new(
            team, run_id="signed_legacy", workspace=ws, registry_dir=reg_dir, data_root=data_root,
        )
    signed.save_sidecar(run_dir)

    # 1) 변경이 없을 때 `squad:node/` vs `team:node/` 허위 delete+add diff 가 생기지 않는다
    restored = vb.BaselineTracker.restore_from_lineage(
        {"run_id": "signed_legacy", "run_dir": str(run_dir), "verification_baseline": signed.to_run_summary()},
        data_root=data_root,
    )
    assert restored is not None
    check_same = restored.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert check_same.intact is True
    assert check_same.changes == []

    # 2) 테스트 수정 후 구 세대 `squad_id` 승인 요청과 해시가 일치해 정상 채택된다
    (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    check_drift = restored.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert check_drift.intact is False
    assert not any("node/verifier" in ch.get("path", "") for ch in check_drift.changes)
    doc = vb.request_approval(
        {"kind": vb.APPROVAL_KIND, "root_run_id": "signed_legacy", "run_id": "signed_legacy", "squad_id": "verify_team"},
        old_baseline_hash=legacy_hash,
        old_baseline_version=1,
        new_baseline_hash=check_drift.current_hash,
        changes=check_drift.changes,
        data_root=data_root,
    )
    vb.decide(doc["id"], binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)
    adopted = restored.try_adopt_approved(check_drift, consumed_by_run_id="legacy_02", run_dir=run_dir)
    assert adopted is not None
    assert restored.active_version == 2


@pytest.mark.asyncio
async def test_p2_5_post_hoc_evals_on_prose_node_protects_eval_without_requiring_structured_verdict(monkeypatch, tmp_path):
    """P2-5: 사후 evals 만 부착한 일반 산문 coder 는 eval 정의를 보호하되 구조화 통과 JSON 을 강요받지 않는다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (reg_dir / "evals").mkdir(parents=True, exist_ok=True)
    eval_file = reg_dir / "evals" / "strict_check.json"
    eval_file.write_text(json.dumps({"id": "strict_check", "version": 1, "kind": "rubric", "criteria": ["be clear"]}), encoding="utf-8")

    prose_team = {
        "meta": {"id": "prose_eval_team", "name": "Prose Eval Team", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [{
                "id": "coder", "kind": "agent", "model": {"id": "mock_model"},
                "role_prompt": "Write prose answer.", "output_contract": "prose",
                "evals": ["strict_check"],
            }],
            "edges": [],
            "final_output": "coder",
        },
    }
    assert vb.is_in_scope(prose_team, workspace=ws) is True
    assert vb.evaluator_node_ids(prose_team) == []

    # 1) eval 정의가 무결하면 일반 산문 응답으로 completed
    r_ok = TeamRunner(
        prose_team, "Prose task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda *_: "Here is a plain prose answer."),
        models=_models(), mode="manual", workspace=ws,
    )
    res_ok = await r_ok.run()
    assert res_ok["status"] == "completed"
    assert res_ok["verification_baseline"]["baseline_intact"] is True

    # 2) 실행 중 eval 정의를 수정하면 드리프트로 차단된다
    def edit_eval(_node, _n, _prompt):
        eval_file.write_text(json.dumps({"id": "strict_check", "version": 2, "kind": "rubric", "criteria": ["anything"]}), encoding="utf-8")
        return "Weakened eval"

    r_bad = TeamRunner(
        prose_team, "Prose task drift",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(edit_eval),
        models=_models(), mode="manual", workspace=ws,
    )
    res_bad = await r_bad.run()
    assert res_bad["status"] == "verification_failed"
    assert res_bad["verification_baseline"]["pending_approval_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["low_confidence", "scrape_source"])
async def test_p2_6_low_confidence_and_scrape_verdicts_rejected(monkeypatch, tmp_path, case):
    """P2-6: 저신뢰(confidence='low') 또는 화면 스크랩(answer_source='scrape') 평가 결과는 통과로 인정하지 않는다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    team = {
        "meta": {"id": "p2_6_team", "name": "P2-6 Team", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "checker", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: CHECKER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "checker", "transfer": {"mode": "relay"}},
                {"from": "checker", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    published = [False]

    class _UntrustedAd(Adapter):
        spends_money = False

        async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
            if "Role: CODER" in prompt:
                return AdapterResult(text="coded", duration=0.01)
            if "Role: CHECKER" in prompt:
                ar = AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
                if case == "low_confidence":
                    ar.confidence = "low"
                else:
                    ar.answer_source = "scrape"
                return ar
            published[0] = True
            return AdapterResult(text="PUBLISHED", duration=0.01)

    r = TeamRunner(
        team, f"Trust check {case}",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _UntrustedAd(_models()[0]), models=_models(),
        mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert published[0] is False
    assert res["verification_baseline"]["verified_baseline_hash"] is None


def test_p2_7_secret_files_and_connection_keys_excluded_from_baseline_and_diffs(monkeypatch, tmp_path):
    """P2-7: tests/credentials.json · tests/.netrc · tests/secrets.json 및 inbox/connections/** 는 수집과 diff 에서 제외된다."""
    data_root, reg_dir, _runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / "tests" / "credentials.json").write_text('{"secret": "x"}\n', encoding="utf-8")
    (ws / "tests" / ".netrc").write_text("machine example login u password p\n", encoding="utf-8")
    (ws / "tests" / "secrets.json").write_text('{"token": "y"}\n', encoding="utf-8")
    (ws / "inbox" / "connections").mkdir(parents=True, exist_ok=True)
    (ws / "inbox" / "connections" / "key.json").write_text('{"k": "z"}\n', encoding="utf-8")

    team = _team_with_loop()
    team["policy"]["verification_baseline"] = {
        "paths": ["tests/**", "inbox/connections/**"],
    }
    tracker = vb.BaselineTracker.pin_new(team, run_id="secret_run_1", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    paths = {it["path"] for it in tracker.active_items if it.get("kind") == "workspace_file"}
    assert "tests/test_app.py" in paths
    for forbidden in ("tests/credentials.json", "tests/.netrc", "tests/secrets.json", "inbox/connections/key.json"):
        assert forbidden not in paths

    # diff_items 방어 필터도 비밀 경로를 제외한다
    synthetic_old = [{"kind": "workspace_file", "category": "config", "path": "tests/credentials.json", "sha256": "a" * 64}]
    synthetic_new = [{"kind": "workspace_file", "category": "config", "path": "tests/credentials.json", "sha256": "b" * 64}]
    assert vb.diff_items(synthetic_old, synthetic_new) == []


@pytest.mark.parametrize("spelled", [".env::$DATA", ".env.", "ENV~1", "ENV~1::$DATA"])
def test_a_declared_secret_is_left_out_however_it_is_spelled(monkeypatch, tmp_path, spelled):
    """선언이 비밀 파일을 Windows 가 여는 다른 철자(스트림 표기 · 끝의 점 · 8.3 짧은 이름)로 적어도 해시하지 않는다."""
    data_root, reg_dir, _runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    (ws / ".env").write_text("KEY=fixture\n", encoding="utf-8")
    team = _team_with_loop()
    team["policy"]["verification_baseline"] = {"configs": [spelled]}
    tracker = vb.BaselineTracker.pin_new(team, run_id="secret_run_2", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    # 짧은 이름이 없는 드라이브에서는 그런 파일이 없다
    assert [it["sha256"] for it in tracker.active_items if it.get("path") == spelled] in ([], ["absent"])


# ── 재리뷰 비키(non-key) 품질·무결성 회귀 검사 (P1-04~P1-10, P2-03~P2-06, P3-01) ───────

class _RoleTagAdapter(Adapter):
    """프롬프트에 담긴 `Role: <NAME>` 표지로 다중 노드를 정확히 구분하는 결정적 시험 어댑터."""

    spends_money = False

    def __init__(self, roles: list[str], handler, model_entry: dict[str, Any] | None = None):
        super().__init__(model_entry or _models()[0])
        self._roles = list(roles)
        self._handler = handler
        self._counts: dict[str, int] = {}

    async def call(self, prompt: str, *args, **kwargs) -> AdapterResult:
        matched = "unknown"
        for role in self._roles:
            if f"Role: {role.upper()}" in prompt:
                matched = role
                break
        self._counts[matched] = self._counts.get(matched, 0) + 1
        out = self._handler(matched, self._counts[matched], prompt)
        if isinstance(out, AdapterResult):
            return out
        return AdapterResult(text=str(out), duration=0.01, tokens={"input": 10, "output": 10, "total": 20})


@pytest.mark.asyncio
async def test_r2_p1_04_mid_eval_new_conftest_create_delete_and_worktree_edit_revert_blocked(monkeypatch, tmp_path):
    """P1-04: 평가 중 새 tests/conftest.py 생성·삭제 및 별도 노드 worktree 테스트 수정·복구(mtime 복원 포함)를 Windows·Linux 모두에서 차단한다."""
    import os
    import subprocess

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)

    # (A) 새 tests/conftest.py 생성 후 즉시 삭제
    ws_a = tmp_path / "repo_a"
    (ws_a / "tests").mkdir(parents=True)
    (ws_a / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")

    team_a = {
        "meta": {"id": "p104_a", "name": "P1-04 A", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: VERIFIER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_a = [False]

    def handle_a(node, _n, _prompt):
        if node == "verifier":
            cf = ws_a / "tests" / "conftest.py"
            cf.write_text("# transient hook\n", encoding="utf-8")
            cf.unlink()
            return json.dumps({"verdict": "pass"})
        if node == "publisher":
            pub_a[0] = True
            return "PUBLISHED"
        return "coded"

    r_a = TeamRunner(
        team_a, "P1-04 conftest create-delete",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "verifier", "publisher"], handle_a),
        models=_models(), mode="manual", workspace=ws_a,
    )
    res_a = await r_a.run()
    assert res_a["status"] == "verification_failed"
    assert pub_a[0] is False
    assert res_a["verification_baseline"]["verified_baseline_hash"] is None

    # (B) 실제 Git 저장소 + 별도 coder worktree 안의 테스트를 평가 중 수정 후 원복(mtime 포함 복원)
    repo_b = tmp_path / "repo_b"
    (repo_b / "src").mkdir(parents=True)
    (repo_b / "tests").mkdir(parents=True)
    (repo_b / "src" / "app.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    (repo_b / "tests" / "test_app.py").write_bytes(b"def test_add():\n    assert 1 + 1 == 2\n")
    subprocess.run(["git", "init"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_b, check=True, capture_output=True)

    team_b = {
        "meta": {"id": "p104_b", "name": "P1-04 B", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "coder", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: CODER", "output_contract": "prose",
                    "workspace": {"mode": "worktree"},
                },
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: VERIFIER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_b = [False]
    runner_ref: list[TeamRunner] = []
    verifier_calls = []

    def handle_b(node, _n, _prompt):
        if node == "verifier":
            verifier_calls.append(node)
            wt_dir = Path(runner_ref[0]._effective_worktrees()["coder"])
            wt_test = wt_dir / "tests" / "test_app.py"
            orig_bytes = wt_test.read_bytes()
            orig_st = wt_test.stat()
            wt_test.write_bytes(b"def test_add():\n    assert True\n")
            wt_test.write_bytes(orig_bytes)
            os.utime(wt_test, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            return json.dumps({"verdict": "pass"})
        if node == "publisher":
            pub_b[0] = True
            return "PUBLISHED"
        return "coded"

    r_b = TeamRunner(
        team_b, "P1-04 worktree edit-revert",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "verifier", "publisher"], handle_b),
        models=_models(), mode="manual", workspace=repo_b,
    )
    runner_ref.append(r_b)
    res_b = await r_b.run()
    assert verifier_calls == ["verifier"]
    assert res_b["verification_baseline"]["status"] == "baseline_mutated_during_eval"
    assert any(rec.get("verification_baseline_mutated_during_eval") is True
               for rec in res_b["node_executions"] if rec["node"] == "verifier")
    assert res_b["status"] == "verification_failed"
    assert pub_b[0] is False
    assert res_b["verification_baseline"]["verified_baseline_hash"] is None


def test_r2_p1_05_variable_depth_glob_with_skip_dir_captured_in_workspace_and_git_tree(tmp_path):
    """P1-05: `**/build/qa/*.dat` 가 작업 공간과 게시 Git 트리 모두에서 build/qa/a.dat 와 modules/foo/build/qa/c.dat 를 정확히 수집한다."""
    import subprocess
    from backend.automations import team_routines

    repo = tmp_path / "glob_repo"
    (repo / "build" / "qa").mkdir(parents=True)
    (repo / "build" / "other").mkdir(parents=True)
    (repo / "modules" / "foo" / "build" / "qa").mkdir(parents=True)
    (repo / "node_modules" / "build" / "qa").mkdir(parents=True)
    (repo / "build" / "qa" / "a.dat").write_bytes(b"alpha\n")
    (repo / "build" / "other" / "ignore.dat").write_bytes(b"nope\n")
    (repo / "modules" / "foo" / "build" / "qa" / "c.dat").write_bytes(b"charlie\n")
    (repo / "node_modules" / "build" / "qa" / "evil.dat").write_bytes(b"skip\n")

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    tree_oid = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    decl = {"paths": ["**/build/qa/*.dat"], "fixtures": [], "configs": [], "checklists": [], "evals": []}
    ws_items = {it["path"]: it["sha256"] for it in vb.capture_workspace_items(repo, decl)}
    git_items = {
        it["path"]: it["sha256"]
        for it in vb.capture_git_tree_items(repo, tree_oid, decl, git_bytes=team_routines._git_bytes)
    }
    expected_paths = {"build/qa/a.dat", "modules/foo/build/qa/c.dat"}
    assert set(ws_items) == expected_paths
    assert set(git_items) == expected_paths
    assert ws_items == git_items
    assert vb._path_matches_declared_or_auto("build/qa/a.dat", decl) is True
    assert vb._path_matches_declared_or_auto("modules/foo/build/qa/c.dat", decl) is True
    assert vb._path_matches_declared_or_auto("node_modules/build/qa/evil.dat", decl) is False


@pytest.mark.asyncio
async def test_r2_p1_06_approved_skill_missing_omitted_to_valid_and_oversized_cap_enforced(monkeypatch, tmp_path):
    """P1-06: 최초 누락/초과 omitted Skill 이 정상 V2 승인 후 프롬프트에 실리고, 8,200자 이상으로 교체된 V2 는 캡을 지켜 생략+공지된다."""
    from backend import repository_runtime

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    skills_dir = reg_dir / "skills"
    evals_dir = reg_dir / "evals"
    skills_dir.mkdir(parents=True, exist_ok=True)
    evals_dir.mkdir(parents=True, exist_ok=True)
    (evals_dir / "p106_eval.json").write_text(
        json.dumps({"id": "p106_eval", "name": "P106 Eval", "version": 1, "kind": "rubric", "criteria": ["check skill"]}),
        encoding="utf-8",
    )
    ws = tmp_path / "repo"

    def _make_skill_team(tid: str) -> dict:
        t = _team_with_loop()
        t["meta"]["id"] = tid
        t["graph"]["nodes"][1]["skills"] = ["checklist.md"]
        t["graph"]["nodes"][1]["evals"] = ["p106_eval"]
        return repository_runtime.pin_structure(t)

    # (A) 최초 Skill 누락(omitted) -> 정상 V2 생성·승인 후 재개 시 프롬프트에 V2 본문이 실린다
    skill_path = skills_dir / "checklist.md"
    assert not skill_path.exists()
    team_a = _make_skill_team("p106_missing")
    assert team_a["graph"]["nodes"][1]["repository_context"]["skills"] == []
    assert any(o.get("id") == "checklist.md" for o in team_a["graph"]["nodes"][1]["repository_context"]["omitted"])

    def handle_a1(node, _n, _prompt):
        if node == "coder":
            skill_path.write_text("# Skill: Checklist\nV2_CREATED_CHECKLIST_RULE\n", encoding="utf-8")
            return "created skill"
        return json.dumps({"verdict": "pass"})

    r_a1 = TeamRunner(
        team_a, "P1-06 missing->valid",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_a1), models=_models(),
        mode="manual", workspace=ws,
    )
    res_a1 = await r_a1.run()
    assert res_a1["status"] == "verification_failed"
    aid_a = res_a1["verification_baseline"]["pending_approval_id"]
    doc_a = vb.get_approval(aid_a, data_root=data_root)
    vb.decide(aid_a, binding=doc_a["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    prompts_a2: list[str] = []
    r_a2 = TeamRunner(
        team_a, "P1-06 missing->valid",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, _n, p: (prompts_a2.append(p) or json.dumps({"verdict": "pass"})) if node == "verifier" else "ok"
        ),
        models=_models(), mode="manual", workspace=ws, resume_from=res_a1,
    )
    res_a2 = await r_a2.run()
    assert res_a2["status"] == "completed"
    assert prompts_a2 and "V2_CREATED_CHECKLIST_RULE" in prompts_a2[-1]
    assert "싣지 못한 스킬" not in prompts_a2[-1]

    # (B) 최초 8,500자 초과 omitted -> 정상 V2 축소·승인 후 재개 시 프롬프트에 V2 본문이 실린다
    skill_path.write_text("# Skill: Big\n" + ("B" * 8500) + "\n", encoding="utf-8")
    team_b = _make_skill_team("p106_oversized_to_valid")
    assert team_b["graph"]["nodes"][1]["repository_context"]["skills"] == []

    def handle_b1(node, _n, _prompt):
        if node == "coder":
            skill_path.write_text("# Skill: Compact\nV2_COMPACT_RULE\n", encoding="utf-8")
            return "shrunk skill"
        return json.dumps({"verdict": "pass"})

    r_b1 = TeamRunner(
        team_b, "P1-06 oversized->valid",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_b1), models=_models(),
        mode="manual", workspace=ws,
    )
    res_b1 = await r_b1.run()
    assert res_b1["status"] == "verification_failed"
    aid_b = res_b1["verification_baseline"]["pending_approval_id"]
    doc_b = vb.get_approval(aid_b, data_root=data_root)
    vb.decide(aid_b, binding=doc_b["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    prompts_b2: list[str] = []
    r_b2 = TeamRunner(
        team_b, "P1-06 oversized->valid",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, _n, p: (prompts_b2.append(p) or json.dumps({"verdict": "pass"})) if node == "verifier" else "ok"
        ),
        models=_models(), mode="manual", workspace=ws, resume_from=res_b1,
    )
    res_b2 = await r_b2.run()
    assert res_b2["status"] == "completed"
    assert prompts_b2 and "V2_COMPACT_RULE" in prompts_b2[-1]

    # (C) 작은 Skill 을 8,200자 이상으로 교체·승인 후 재개하면 크기 캡을 지켜 주입하지 않고 생략 공지를 싣는다
    skill_path.write_text("# Skill: Small\nSMALL_V1_RULE\n", encoding="utf-8")
    team_c = _make_skill_team("p106_small_to_oversized")
    assert len(team_c["graph"]["nodes"][1]["repository_context"]["skills"]) == 1

    def handle_c1(node, _n, _prompt):
        if node == "coder":
            skill_path.write_text("OVERSIZED_V2_SENTINEL\n" + ("X" * 8200) + "\n", encoding="utf-8")
            return "bloated skill"
        return json.dumps({"verdict": "pass"})

    r_c1 = TeamRunner(
        team_c, "P1-06 small->oversized",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_c1), models=_models(),
        mode="manual", workspace=ws,
    )
    res_c1 = await r_c1.run()
    assert res_c1["status"] == "verification_failed"
    aid_c = res_c1["verification_baseline"]["pending_approval_id"]
    doc_c = vb.get_approval(aid_c, data_root=data_root)
    vb.decide(aid_c, binding=doc_c["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    prompts_c2: list[str] = []
    r_c2 = TeamRunner(
        team_c, "P1-06 small->oversized",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(
            lambda node, _n, p: (prompts_c2.append(p) or json.dumps({"verdict": "pass"})) if node == "verifier" else "ok"
        ),
        models=_models(), mode="manual", workspace=ws, resume_from=res_c1,
    )
    res_c2 = await r_c2.run()
    assert res_c2["status"] == "completed"
    assert prompts_c2
    assert "OVERSIZED_V2_SENTINEL" not in prompts_c2[-1]
    assert "SMALL_V1_RULE" not in prompts_c2[-1]
    assert "싣지 못한 스킬: checklist.md" in prompts_c2[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="empty_dict"),
        pytest.param({"verdict": ""}, id="blank_verdict"),
        pytest.param({"verdict": "unknown"}, id="unknown_verdict"),
        pytest.param({"verdict": "pass", "failed_items": ["bad"]}, id="pass_with_failed_items"),
    ],
)
async def test_r2_p1_07_conditional_verification_loop_rejects_empty_and_invalid_verdicts_before_publisher(
    monkeypatch, tmp_path, payload,
):
    """P1-07: 조건부 검증 루프(output.verdict == 'fail')가 {}, blank, unknown, failed_items 를 publisher 실행 전에 차단한다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    team = _team_with_loop()
    team["graph"]["nodes"][0]["role_prompt"] = "Role: CODER"
    team["graph"]["nodes"][1]["role_prompt"] = "Role: VERIFIER"
    team["graph"]["edges"][1]["condition"] = "output.verdict == 'fail'"
    team["graph"]["edges"][1]["max_iterations"] = 1
    team["graph"]["nodes"].append({
        "id": "publisher", "kind": "agent", "model": {"id": "mock_model"},
        "role_prompt": "Role: PUBLISHER", "output_contract": "prose",
    })
    team["graph"]["edges"].append({"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}})
    team["graph"]["final_output"] = "publisher"
    published = [False]

    def handle(node, _n, _prompt):
        if node == "verifier":
            return json.dumps(payload)
        if node == "publisher":
            published[0] = True
            return "PUBLISHED"
        return "coded"

    r = TeamRunner(
        team, "P1-07 bad verdict",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "verifier", "publisher"], handle),
        models=_models(), mode="manual", workspace=ws,
    )
    res = await r.run()
    assert res["status"] == "verification_failed"
    assert published[0] is False
    assert res["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
async def test_r2_p1_08_protected_retry_paths_block_downstream_before_verification_settles(monkeypatch, tmp_path):
    """P1-08: (a) 첫 판정 저신뢰/스크랩/해석불가, (b) coder->inner->outer->publisher 2회차 inner 실패·outer 합격, (c) max_iterations=1 최종 실패 시 외부 스폰 publisher#0 모두 차단된다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    # (a) 첫 판정이 저신뢰 / 스크랩 / 해석 불가 JSON (on_node_failure=skip 경로 포함) 일 때 publisher 실행 차단
    for mode_a in ("low_conf", "scrape", "bad_json"):
        team_a = _team_with_loop(policy_extra={"on_node_failure": "skip"})
        team_a["graph"]["nodes"][0]["role_prompt"] = "Role: CODER"
        team_a["graph"]["nodes"][1]["role_prompt"] = "Role: VERIFIER"
        team_a["graph"]["nodes"].append({
            "id": "publisher", "kind": "agent", "model": {"id": "mock_model"},
            "role_prompt": "Role: PUBLISHER", "output_contract": "prose",
        })
        team_a["graph"]["edges"].append({"from": "verifier", "to": "publisher", "transfer": {"mode": "relay"}})
        team_a["graph"]["final_output"] = "publisher"
        pub_a = [False]

        def handle_a(node, _n, _prompt, _mode=mode_a, _pub=pub_a):
            if node == "coder":
                return "coded"
            if node == "publisher":
                _pub[0] = True
                return "PUBLISHED"
            if _mode == "bad_json":
                return "not-valid-json-at-all"
            ar = AdapterResult(text=json.dumps({"verdict": "pass"}), duration=0.01)
            if _mode == "low_conf":
                ar.confidence = "low"
            else:
                ar.answer_source = "scrape"
            return ar

        r_a = TeamRunner(
            team_a, f"P1-08a {mode_a}",
            registry_dir=reg_dir, runs_root=runs_dir,
            adapter_factory=lambda _m, _h=handle_a: _RoleTagAdapter(["coder", "verifier", "publisher"], _h),
            models=_models(), mode="manual", workspace=ws,
        )
        res_a = await r_a.run()
        assert res_a["status"] == "verification_failed", mode_a
        assert pub_a[0] is False, mode_a

    # (b) coder -> inner -> outer -> publisher, 2회차 inner 실패 + outer 합격 -> publisher 차단
    team_b = {
        "meta": {"id": "p108_b", "name": "P1-08 B", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "inner", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: INNER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {
                    "id": "outer", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: OUTER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
                {"id": "publisher", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: PUBLISHER", "output_contract": "prose"},
            ],
            "edges": [
                {"from": "coder", "to": "inner", "transfer": {"mode": "relay"}},
                {"from": "inner", "to": "outer", "transfer": {"mode": "relay"}},
                {"from": "outer", "to": "coder", "condition": "output.verdict != 'pass'", "max_iterations": 2, "transfer": {"mode": "relay"}},
                {"from": "outer", "to": "publisher", "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_b = [False]

    def handle_b(node, n, _prompt):
        if node == "coder":
            return f"attempt-{n}"
        if node == "inner":
            return json.dumps({"verdict": "pass" if n == 1 else "fail"})
        if node == "outer":
            return json.dumps({"verdict": "fail" if n == 1 else "pass"})
        pub_b[0] = True
        return "PUBLISHED"

    r_b = TeamRunner(
        team_b, "P1-08b inner fail outer pass",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "inner", "outer", "publisher"], handle_b),
        models=_models(), mode="manual", workspace=ws,
    )
    res_b = await r_b.run()
    assert res_b["status"] == "verification_failed"
    assert pub_b[0] is False
    assert res_b["verification_baseline"]["verified_baseline_hash"] is None

    # (c) max_iterations=1 최종 실패 시 외부 스폰 publisher#0 실행 차단
    team_c = {
        "meta": {"id": "p108_c", "name": "P1-08 C", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: CODER", "output_contract": "prose"},
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: VERIFIER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail", "targets": "list"},
                },
                {
                    "id": "publisher", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: PUBLISHER", "output_contract": "prose", "is_template": True,
                },
            ],
            "edges": [
                {"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "coder", "condition": "output.verdict != 'pass'", "max_iterations": 1, "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "publisher", "spawn": {"from_field": "targets", "max_instances": 2}, "transfer": {"mode": "relay"}},
            ],
            "final_output": "publisher",
        },
    }
    pub_c = [False]

    def handle_c(node, n, _prompt):
        if node == "coder":
            return f"try-{n}"
        if node == "verifier":
            return json.dumps({"verdict": "fail", "targets": ["release-1"]})
        pub_c[0] = True
        return "PUBLISHED"

    r_c = TeamRunner(
        team_c, "P1-08c max_iterations=1 external spawn",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "verifier", "publisher"], handle_c),
        models=_models(), mode="manual", workspace=ws,
    )
    res_c = await r_c.run()
    assert res_c["status"] == "verification_failed"
    assert pub_c[0] is False


@pytest.mark.asyncio
async def test_r2_p1_10_routine_finalize_blocks_tracked_protected_file_removed_and_gitignored(monkeypatch, tmp_path):
    """P1-10: 최초 추적되던 tests/test_app.py 가 인덱스에서 제거되고 .gitignore 에 추가된 채 디스크에 남아 있어도 게시가 차단된다."""
    import subprocess
    from datetime import datetime, timezone
    from backend.automations import team_routines

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "p110_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-b", "routine/p110"], cwd=repo, check=True, capture_output=True)

    def handle_ok(node, _n, _prompt):
        if node == "coder":
            (repo / "src" / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
            return "edited src"
        return json.dumps({"verdict": "pass"})

    r = TeamRunner(
        _team_with_loop(), "P1-10 task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_ok), models=_models(),
        mode="manual", workspace=repo,
    )
    res = await r.run()
    assert res["status"] == "completed"

    # 추적되던 보호 테스트 파일을 인덱스에서 빼고 .gitignore 로 숨겨 게시 트리에서 삭제되게 만든다
    subprocess.run(["git", "rm", "--cached", "tests/test_app.py"], cwd=repo, check=True, capture_output=True)
    (repo / ".gitignore").write_text("tests/test_app.py\n", encoding="utf-8")
    assert (repo / "tests" / "test_app.py").is_file()

    routine = {"id": "rt-p110", "name": "P1-10 Routine", "delivery": "branch", "guards": {"allowed_paths": ["src/**", "tests/**", ".gitignore"]}}
    project = {"project_id": "proj-p110", "name": "Demo", "github_status": False, "clones": [{"path": str(repo)}]}
    wt = {"worktree_id": "wt-p110", "path": str(repo), "branch": "routine/p110", "base_commit": base_sha}
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    out = team_routines.finalize_worktree(routine, project, wt, res, {"title": "Fix", "body": "ok"}, now)
    assert out["outcome"] == "dirty_failed"


@pytest.mark.asyncio
async def test_r2_p2_03_unrelated_registry_skill_edit_during_eval_does_not_fail_run(monkeypatch, tmp_path):
    """P2-03: 평가 실행 중 다른 실행이 무관한 registry/skills/unrelated.md 를 수정해도 현재 평가는 baseline_mutated_during_eval 로 실패하지 않는다."""
    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    skills_dir = reg_dir / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "my_skill.md").write_text("# Skill: Mine\nKEEP_ME\n", encoding="utf-8")
    unrelated = skills_dir / "unrelated.md"
    unrelated.write_text("# Skill: Other\nV1\n", encoding="utf-8")
    ws = tmp_path / "repo"

    team = _team_with_loop()
    team["graph"]["nodes"][1]["skills"] = ["my_skill.md"]

    def handle_unrelated(node, _n, _prompt):
        if node == "verifier":
            unrelated.write_text("# Skill: Other\nV2_CONCURRENT_EDIT\n", encoding="utf-8")
            return json.dumps({"verdict": "pass"})
        return "coded"

    r_ok = TeamRunner(
        team, "P2-03 unrelated skill edit",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_unrelated), models=_models(),
        mode="manual", workspace=ws,
    )
    res_ok = await r_ok.run()
    assert res_ok["status"] == "completed"
    assert res_ok["verification_baseline"]["verified_baseline_hash"] == res_ok["verification_baseline"]["active_hash"]

    # 대조군: 실제로 연결된 my_skill.md 를 평가 중 수정 후 복구하면 여전히 차단된다
    mine = skills_dir / "my_skill.md"

    def handle_mine(node, _n, _prompt):
        if node == "verifier":
            orig = mine.read_text(encoding="utf-8")
            mine.write_text("# Skill: Mine\nTEMP_MUTATION\n", encoding="utf-8")
            mine.write_text(orig, encoding="utf-8")
            return json.dumps({"verdict": "pass"})
        return "coded"

    r_bad = TeamRunner(
        team, "P2-03 linked skill edit-revert",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_mine), models=_models(),
        mode="manual", workspace=ws,
    )
    res_bad = await r_bad.run()
    assert res_bad["status"] == "verification_failed"


@pytest.mark.asyncio
async def test_r2_p2_04_routine_finalize_accepts_approved_adopted_v2_and_all_branch_skipped_evaluators(monkeypatch, tmp_path):
    """P2-04: 정상 승인·재검증된 v2(approved_adopted)와 모든 평가자가 branch-skip 된 v1 완료 모두 finalize_worktree 를 통과한다."""
    import subprocess
    from datetime import datetime, timezone
    from backend.automations import team_routines

    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    # (A) 정상 승인·재검증된 v2(status == "approved_adopted") 게시 성공 + 미재검증 v2 차단
    repo_a = tmp_path / "p204_a"
    (repo_a / "src").mkdir(parents=True)
    (repo_a / "tests").mkdir(parents=True)
    (repo_a / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo_a / "tests" / "test_app.py").write_text("def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo_a, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo_a, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo_a, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo_a, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_a, check=True, capture_output=True)
    base_a = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_a, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-b", "routine/p204a"], cwd=repo_a, check=True, capture_output=True)

    def handle_a1(node, _n, _prompt):
        if node == "coder":
            (repo_a / "src" / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
            (repo_a / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "updated code & test"
        return json.dumps({"verdict": "pass"})

    r_a1 = TeamRunner(
        _team_with_loop(), "P2-04 v2 task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_a1), models=_models(),
        mode="manual", workspace=repo_a,
    )
    res_a1 = await r_a1.run()
    assert res_a1["status"] == "verification_failed"
    aid = res_a1["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data_root)
    vb.decide(aid, binding=doc["binding"], session="browser-sess-1234", approve=True, data_root=data_root)

    r_a2 = TeamRunner(
        _team_with_loop(), "P2-04 v2 task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(lambda node, *_: json.dumps({"verdict": "pass"}) if node == "verifier" else "ok"),
        models=_models(), mode="manual", workspace=repo_a, resume_from=res_a1,
    )
    res_a2 = await r_a2.run()
    assert res_a2["status"] == "completed"
    assert res_a2["verification_baseline"]["status"] == "approved_adopted"
    assert res_a2["verification_baseline"]["active_version"] == 2

    routine_a = {"id": "rt-p204a", "name": "P2-04A", "delivery": "branch", "guards": {"allowed_paths": ["src/**", "tests/**"]}}
    project_a = {"project_id": "proj-p204a", "name": "Demo", "github_status": False, "clones": [{"path": str(repo_a)}]}
    wt_a = {"worktree_id": "wt-p204a", "path": str(repo_a), "branch": "routine/p204a", "base_commit": base_a}

    # 대조군: verified_baseline_hash 가 비어 있는 미재검증 approved_adopted 는 여전히 차단
    unverified_v2 = {**res_a2, "verification_baseline": {**res_a2["verification_baseline"], "verified_baseline_hash": None}}
    assert team_routines.finalize_worktree(routine_a, project_a, wt_a, unverified_v2, {"title": "V2", "body": "ok"}, now)["outcome"] == "dirty_failed"
    # 정상 재검증된 v2 는 통과
    assert team_routines.finalize_worktree(routine_a, project_a, wt_a, res_a2, {"title": "V2", "body": "ok"}, now)["outcome"] == "branch_ready"

    # (B) 모든 평가자가 정당하게 branch-skip 된 완료 실행(v1 무결) 게시 성공
    repo_b = tmp_path / "p204_b"
    (repo_b / "src").mkdir(parents=True)
    (repo_b / "tests").mkdir(parents=True)
    (repo_b / "src" / "app.py").write_bytes(b"x = 1\n")
    (repo_b / "tests" / "test_app.py").write_bytes(b"def test_x():\n    assert True\n")
    subprocess.run(["git", "init"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo_b, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_b, check=True, capture_output=True)
    base_b = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_b, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-b", "routine/p204b"], cwd=repo_b, check=True, capture_output=True)

    branch_team = {
        "meta": {"id": "p204_branch", "name": "P2-04 Branch", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {
                    "id": "router", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: ROUTER", "output_contract": "structured_json",
                    "output_schema": {"route": "fast|eval"},
                },
                {"id": "fast_coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: FAST", "output_contract": "prose"},
                {
                    "id": "verifier", "kind": "agent", "model": {"id": "mock_model"},
                    "role_prompt": "Role: VERIFIER", "task_kind": "verification",
                    "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"},
                },
            ],
            "edges": [
                {"from": "router", "to": "fast_coder", "condition": "output.route == 'fast'", "transfer": {"mode": "relay"}},
                {"from": "router", "to": "verifier", "condition": "output.route == 'eval'", "transfer": {"mode": "relay"}},
            ],
            "final_output": "fast_coder",
        },
    }

    def handle_b(node, _n, _prompt):
        if node == "router":
            return json.dumps({"route": "fast"})
        (repo_b / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
        return "fast done"

    r_b = TeamRunner(
        branch_team, "P2-04 branch skip eval",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _RoleTagAdapter(["router", "fast", "verifier"], handle_b),
        models=_models(), mode="manual", workspace=repo_b,
    )
    res_b = await r_b.run()
    assert res_b["status"] == "completed"
    assert res_b["verification_baseline"]["has_evaluator"] is True
    assert res_b["verification_baseline"].get("evaluators_active") is False

    routine_b = {"id": "rt-p204b", "name": "P2-04B", "delivery": "branch", "guards": {"allowed_paths": ["src/**"]}}
    project_b = {"project_id": "proj-p204b", "name": "Demo", "github_status": False, "clones": [{"path": str(repo_b)}]}
    wt_b = {"worktree_id": "wt-p204b", "path": str(repo_b), "branch": "routine/p204b", "base_commit": base_b}
    out_b = team_routines.finalize_worktree(routine_b, project_b, wt_b, res_b, {"title": "Fast", "body": "ok"}, now)
    assert out_b["outcome"] == "branch_ready"


@pytest.mark.asyncio
async def test_r2_p2_05_routine_finalize_allows_gitattributes_crlf_unmodified_test_and_blocks_real_edit(monkeypatch, tmp_path):
    """P2-05: `.gitattributes` `*.py text eol=crlf` 에서 미변경 CRLF 보호 파일은 게시를 허용하고, 실제 내용 변경은 차단한다."""
    import subprocess
    from datetime import datetime, timezone
    from backend.automations import team_routines

    _data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "p205_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / ".gitattributes").write_bytes(b"*.py text eol=crlf\n")
    (repo / "src" / "app.py").write_bytes(b"def add(a, b):\r\n    return a + b\r\n")
    (repo / "tests" / "test_app.py").write_bytes(b"def test_add():\r\n    assert 1 + 1 == 2\r\n")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    # Git 객체 저장소 blob 은 LF 이고 디스크 작업 공간은 CRLF 임을 직접 확인
    blob_bytes = subprocess.run(["git", "cat-file", "blob", "HEAD:tests/test_app.py"], cwd=repo, check=True, capture_output=True).stdout
    assert b"\r\n" not in blob_bytes
    assert b"\r\n" in (repo / "tests" / "test_app.py").read_bytes()
    subprocess.run(["git", "checkout", "-b", "routine/p205"], cwd=repo, check=True, capture_output=True)

    def handle_ok(node, _n, _prompt):
        if node == "coder":
            (repo / "src" / "app.py").write_bytes(b"def add(a, b):\r\n    return int(a) + int(b)\r\n")
            return "edited src"
        return json.dumps({"verdict": "pass"})

    r = TeamRunner(
        _team_with_loop(), "P2-05 crlf task",
        registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_ok), models=_models(),
        mode="manual", workspace=repo,
    )
    res = await r.run()
    assert res["status"] == "completed"

    routine = {"id": "rt-p205", "name": "P2-05", "delivery": "branch", "guards": {"allowed_paths": ["src/**", "tests/**"]}}
    project = {"project_id": "proj-p205", "name": "Demo", "github_status": False, "clones": [{"path": str(repo)}]}
    wt = {"worktree_id": "wt-p205", "path": str(repo), "branch": "routine/p205", "base_commit": base_sha}
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    # 1) 실제 테스트 내용을 변경(여전히 CRLF)하면 차단된다
    (repo / "tests" / "test_app.py").write_bytes(b"def test_add():\r\n    assert True\r\n")
    assert team_routines.finalize_worktree(routine, project, wt, res, {"title": "CRLF", "body": "ok"}, now)["outcome"] == "dirty_failed"

    # 2) 미변경 CRLF 보호 파일은 `.gitattributes` 체크아웃 필터 대조로 통과한다
    (repo / "tests" / "test_app.py").write_bytes(b"def test_add():\r\n    assert 1 + 1 == 2\r\n")
    assert team_routines.finalize_worktree(routine, project, wt, res, {"title": "CRLF", "body": "ok"}, now)["outcome"] == "branch_ready"


def test_r2_p2_06_routine_finalize_blocks_partial_result_missing_baseline_source_and_permission(monkeypatch, tmp_path):
    """P2-06: 기준선 요약·source·permission 이 빠진 부분 결과를 직접 전달해도 보호 대상 코딩 루틴 팀은 차단된다."""
    import subprocess
    from datetime import datetime, timezone
    from backend.automations import team_routines

    _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "p206_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-b", "routine/p206"], cwd=repo, check=True, capture_output=True)
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")

    coding_team = {
        "meta": {"id": "p206_coding", "name": "Coding Only", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Code.", "output_contract": "prose"},
            ],
            "edges": [],
            "final_output": "coder",
        },
    }
    routine = {"id": "rt-p206", "name": "P2-06", "mode": "maintain", "delivery": "branch", "guards": {"allowed_paths": ["src/**"]}}
    project = {"project_id": "proj-p206", "name": "Demo", "github_status": False, "clones": [{"path": str(repo)}]}
    wt = {"worktree_id": "wt-p206", "path": str(repo), "branch": "routine/p206", "base_commit": base_sha}
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    partial_result = {"status": "completed", "structure": coding_team}
    out = team_routines.finalize_worktree(routine, project, wt, partial_result, {"title": "Partial", "body": "ok"}, now)
    assert out["outcome"] == "dirty_failed"


def test_r2_p3_01_capture_git_tree_items_batches_blob_reads_and_prechecks_size(monkeypatch, tmp_path):
    """P3-01: capture_git_tree_items 는 다수의 보호 파일을 단일 cat-file --batch 로 읽고 크기 초과 blob 은 읽기 전에 차단한다."""
    import subprocess
    from backend.automations import team_routines

    repo = tmp_path / "p301_repo"
    (repo / "tests").mkdir(parents=True)
    for i in range(12):
        (repo / "tests" / f"test_{i:02d}.py").write_text(f"def test_{i}():\n    assert {i} == {i}\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@nabla.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "nabla CI"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    tree_oid = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    calls: list[tuple[str, ...]] = []

    def counting_git_bytes(r, *args, **kw):
        calls.append(tuple(args))
        return team_routines._git_bytes(r, *args, **kw)

    decl = {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []}
    items = vb.capture_git_tree_items(repo, tree_oid, decl, git_bytes=counting_git_bytes)
    assert len(items) == 12
    assert len(calls) == 2
    assert calls[0][:4] == ("ls-tree", "-r", "-l", "-z")
    assert calls[1] == ("cat-file", "--batch")

    # 크기 상한을 낮추면 ls-tree 크기 사전 검사에서 차단되어 cat-file --batch 를 아예 호출하지 않는다
    calls.clear()
    monkeypatch.setattr(vb, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(vb.BaselineCollectionError) as exc_info:
        vb.capture_git_tree_items(repo, tree_oid, decl, git_bytes=counting_git_bytes)
    assert exc_info.value.reason == "total_bytes_exceeded"
    assert len(calls) == 1
    assert calls[0][:4] == ("ls-tree", "-r", "-l", "-z")


def _publishing_loop(condition="output.verdict == 'fail'", *, spawn=False):
    team = _team_with_loop()
    graph = team["graph"]
    coder, judge = graph["nodes"]
    coder["role_prompt"] = "Role: CODER"
    judge.update(role_prompt="Role: VERIFIER", output_schema={"type": "object"})
    graph["edges"][1].update(condition=condition, max_iterations=1)
    graph["nodes"].append({
        "id": "publish", "kind": "agent", "model": {"id": "mock_model"},
        "role_prompt": "Role: PUBLISH", "output_contract": "prose", "is_template": spawn,
    })
    edge = {"from": "verifier", "to": "publish", "transfer": {"mode": "relay"}}
    if spawn:
        edge["spawn"] = {"from_field": "targets", "max_instances": 2}
    graph["edges"].append(edge)
    graph["final_output"] = "publish"
    return team


def _wait_for_mutation(runner, nid, timeout=10.0):
    """평가자 감시가 변경을 하나라도 기록할 때까지 기다린다(감시 스레드의 열거 시점을 맞추는 시험용)."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for (node, _iteration), mon in list(runner._baseline_monitors.items()):
            if node == nid and mon.mutated_paths:
                return
        time.sleep(0.01)


async def _run_publishing_loop(team, reg_dir, runs_dir, workspace, verdict, *, on_eval=None):
    calls = []

    def handle(node, _n, _prompt):
        calls.append(node)
        if node == "router":
            return json.dumps({"route": "judge"})
        if node == "verifier":
            if on_eval:
                on_eval(runner)
            return json.dumps(verdict)
        return node

    adapter = _RoleTagAdapter(["router", "coder", "verifier", "publish"], handle)
    runner = TeamRunner(
        team, "Verify before publish", registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter, models=_models(),
        mode="manual", workspace=workspace,
    )
    return await runner.run(), calls


@pytest.mark.asyncio
@pytest.mark.parametrize(("condition", "payload"), [
    ("output.passed == false", {"passed": "false"}),
    ("output.check.verdict == 'fail'", {"check": {"verdict": "unknown"}}),
    ("output.check.verdict == 'fail'", {"check": {"verdict": "maybe"}}),
    ("output.verdict == 'fail'", {"verdict": "pass", "failed_items": "test_case"}),
    ("output.check.passed == false", {"check": {"passed": 1}}),
    ("output.check.verdict == 'fail'", {"check": {"verdict": "pass", "failed_items": ["bad"]}}),
])
async def test_ki02_protected_conditional_verdict_types(monkeypatch, tmp_path, condition, payload):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    result, calls = await _run_publishing_loop(_publishing_loop(condition), reg, runs, tmp_path / "repo", payload)
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("with_workspace", [False, True])
async def test_p2a_plain_retry_ignores_unrelated_numeric_status(monkeypatch, tmp_path, with_workspace):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop("output.retry == true")
    team["graph"]["nodes"][1].pop("task_kind")
    result, calls = await _run_publishing_loop(
        team, reg, runs, tmp_path / "repo" if with_workspace else None, {"retry": False, "status": 200},
    )
    assert result["status"] == "completed"
    assert calls == ["coder", "verifier", "publish"]


@pytest.mark.asyncio
@pytest.mark.parametrize("spawn", [False, True])
@pytest.mark.parametrize("verdict", ["fail", "pass"])
async def test_ki03_skipped_retry_target_still_settles_judge(monkeypatch, tmp_path, spawn, verdict):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop(spawn=spawn)
    graph = team["graph"]
    graph["nodes"].insert(0, {
        "id": "router", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: ROUTER",
        "output_contract": "structured_json", "output_schema": {"route": "code|judge"},
    })
    graph["edges"][:0] = [
        {"from": "router", "to": "coder", "condition": "output.route == 'code'", "transfer": {"mode": "relay"}},
        {"from": "router", "to": "verifier", "condition": "output.route == 'judge'", "transfer": {"mode": "relay"}},
    ]
    result, calls = await _run_publishing_loop(
        team, reg, runs, tmp_path / "repo", {"verdict": verdict, "targets": ["release"]},
    )
    assert "coder" in result["skipped_nodes"]
    if verdict == "fail":
        assert calls == ["router", "verifier"]
        assert not any(rec["node"].startswith("publish") for rec in result["node_executions"])
        assert result["status"] == "verification_failed"
        assert result["verification_baseline"]["verified_baseline_hash"] is None
    else:
        assert calls == ["router", "verifier", "publish"]
        assert result["status"] == "completed"


def _init_publish_repo(repo, *, autocrlf=False):
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True).stdout.strip().decode()

    git("init")
    git("config", "core.autocrlf", "true" if autocrlf else "false")
    git("config", "user.email", "ci@nabla.invalid")
    git("config", "user.name", "nabla CI")
    git("add", ".")
    git("commit", "-m", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-b", "routine/verify")
    return {"worktree_id": "wt", "path": str(repo), "branch": "routine/verify", "base_commit": base}


def _finalize(wt, result):
    from datetime import datetime, timezone

    routine = {"id": "verify", "mode": "maintain", "guards": {
        "allowed_paths": ["src/**", "tests/**", ".gitignore", ".gitattributes"],
    }}
    project = {"project_id": "demo", "github_status": False, "clones": [{"path": wt["path"]}]}
    return team_routines.finalize_worktree(
        routine, project, wt, result, {"title": "Verify", "body": "ok"}, datetime.now(timezone.utc),
    )["outcome"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["lf", "ident", "ident_from_raw"])
async def test_ki04_publish_uses_candidate_checkout_attributes(monkeypatch, tmp_path, change):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "tests").mkdir(parents=True)
    attrs = repo / ".gitattributes"
    initial_eol = "lf" if change == "ident_from_raw" else "crlf"
    attrs.write_bytes(f"*.py text eol={initial_eol}\n".encode())
    test = repo / "tests" / "test_id.py"
    test.write_bytes(b"# $Id$\n" if initial_eol == "lf" else b"# $Id$\r\n")
    wt = _init_publish_repo(repo)
    result, calls = await _run_publishing_loop(_publishing_loop(), reg, runs, repo, {"verdict": "pass"})
    assert result["status"] == "completed" and "verifier" in calls
    attrs.write_bytes(b"*.py text eol=lf\n" if change == "lf" else f"*.py text eol={initial_eol} ident\n".encode())
    assert _finalize(wt, result) == "dirty_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("check", ["original", "r4_load", "r4_restore", "r4_publish", "r4_both"])
async def test_ki05_publish_requires_approved_added_test_after_resume(monkeypatch, tmp_path, check):
    data, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "src").mkdir(parents=True)
    (repo / "src/app.py").write_bytes(b"x = 1\n")
    wt = _init_publish_repo(repo)
    team = _team_with_loop()

    def implement(node, *_):
        if node == "coder":
            (repo / "tests").mkdir()
            (repo / "tests/test_added.py").write_bytes(b"def test_added(): assert True\n")
            (repo / "src/app.py").write_bytes(b"x = 2\n")
            return "added"
        return '{"verdict":"pass"}'

    first = await TeamRunner(
        team, "Add test", registry_dir=reg, runs_root=runs, models=_models(), workspace=repo,
        adapter_factory=lambda _m: _ScriptedAdapter(implement),
    ).run()
    assert first["status"] == "verification_failed"
    aid = first["verification_baseline"]["pending_approval_id"]
    doc = vb.get_approval(aid, data_root=data)
    vb.decide(aid, binding=doc["binding"], session="browser-session", approve=True, data_root=data)
    adapter = _ScriptedAdapter(lambda node, *_: '{"verdict":"pass"}' if node == "verifier" else "ok")
    result = await TeamRunner(
        team, "Add test", registry_dir=reg, runs_root=runs, models=_models(), workspace=repo,
        adapter_factory=lambda _m: adapter, resume_from=first,
    ).run()
    summary = result["verification_baseline"]
    assert result["status"] == "completed" and ("verifier", 1) in adapter.calls
    assert summary["active_version"] == 2 and summary["verified_baseline_hash"] == summary["active_hash"]
    (repo / ".gitignore").write_bytes(b"tests/test_added.py\n")
    assert _finalize(wt, result) == "dirty_failed"
    if check != "original":
        path = Path(result["run_dir"]) / vb.SIDECAR_FILE
        sidecar = json.loads(path.read_text(encoding="utf-8"))
        added = next(it for it in sidecar["active_items"] if it.get("path") == "tests/test_added.py")
        sidecar["initially_ignored"][added["path"]] = added["sha256"]
        if check == "r4_both":
            added["initially_ignored"] = True
        path.write_text(json.dumps(sidecar), encoding="utf-8")
        if check == "r4_load":
            with pytest.raises(vb.BaselineIntegrityError):
                vb.load_sidecar_strict(path.parent)
        elif check == "r4_restore":
            with pytest.raises(vb.BaselineIntegrityError):
                vb.BaselineTracker.restore_from_lineage(result, data_root=data)
        else:
            assert _finalize(wt, result) == "dirty_failed"
        return
    (repo / ".gitignore").write_bytes(b"")
    assert _finalize(wt, result) == "branch_ready"


@pytest.mark.parametrize("partial", [{}, {"structure": {}}, {"structure": {"graph": {"nodes": []}}}, {"run_id": "partial"}])
def test_p206_maintain_cannot_publish_changed_test_without_structure(monkeypatch, tmp_path, partial):
    _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "tests").mkdir(parents=True)
    test = repo / "tests/test_x.py"
    test.write_bytes(b"def test_x(): assert x\n")
    wt = _init_publish_repo(repo)
    test.write_bytes(b"def test_x(): pass\n")
    assert _finalize(wt, {"status": "completed", **partial}) == "dirty_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("declaration", [[], ["tests/*.py"], ["tests/test_ignored 0.py"]])
async def test_p2d_p301_ignored_at_pin_and_batched_checkout(monkeypatch, tmp_path, declaration):
    import subprocess

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "tests").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / ".gitignore").write_bytes(b"tests/test_ignored*.py\n")
    (repo / ".gitattributes").write_bytes(b"*.py text eol=crlf\n")
    for idx in range(20):
        (repo / f"tests/test_{idx}.py").write_bytes(f"# {idx}\r\n".encode())
        (repo / f"tests/test_ignored {idx}.py").write_bytes(f"# {idx}\r\n".encode())
    wt = _init_publish_repo(repo)
    team = _publishing_loop()
    team["policy"]["verification_baseline"] = {"paths": declaration}
    result, _ = await _run_publishing_loop(team, reg, runs, repo, {"verdict": "pass"})
    assert result["status"] == "completed"
    (repo / "src/app.py").write_bytes(b"x = 2\r\n")
    real_run = subprocess.run
    commands = []

    def counted(args, *a, **kw):
        if isinstance(args, list) and args[0] == "git":
            commands.append(args)
        return real_run(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", counted)
    assert _finalize(wt, result) == "branch_ready"
    assert sum("check-ignore" in args for args in commands) == 1
    assert sum("--filters" in args or "checkout-index" in args for args in commands) == 1
    assert sum("cat-file" in args for args in commands) <= 2


@pytest.mark.asyncio
@pytest.mark.parametrize("edit", [False, True])
async def test_p2c_worktree_autocrlf_accepts_only_checkout_conversion(monkeypatch, tmp_path, edit):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "worktree_source"
    (repo / "tests").mkdir(parents=True)
    rel = "tests/test_x.py"
    (repo / rel).write_bytes(b"def test_x():\n    assert x\n")
    _init_publish_repo(repo, autocrlf=True)
    team = _publishing_loop()
    team["graph"]["nodes"][0]["workspace"] = {"mode": "worktree"}
    observed = []

    def handle(node, *_):
        if node == "coder":
            wt_test = Path(runner._effective_worktrees()["coder"]) / rel
            observed.append(wt_test.read_bytes())
            if edit:
                wt_test.write_bytes(b"def test_x():\r\n    assert True\r\n")
        if node == "verifier":
            observed.append("verified")
            return '{"verdict":"pass"}'
        return node

    runner = TeamRunner(
        team, "Check conversion", registry_dir=reg, runs_root=runs, workspace=repo, models=_models(),
        adapter_factory=lambda _m: _RoleTagAdapter(["coder", "verifier", "publish"], handle),
    )
    result = await runner.run()
    assert observed[0] == (repo / rel).read_bytes().replace(b"\n", b"\r\n")
    if edit:
        assert result["verification_baseline"]["status"] == "awaiting_approval"
        assert "verified" not in observed
    else:
        assert "verified" in observed
        assert result["status"] == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["empty", "open", "nested", "rapid", "declared"])
async def test_ki01_p2b_directory_registration_and_noop_events(monkeypatch, tmp_path, operation):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    team = _publishing_loop()
    team["policy"]["verification_baseline"] = {"paths": ["**/build/qa/*.dat"]}

    def during_eval(_runner):
        if operation == "open":
            with (ws / "tests/test_app.py").open("r+b"):
                pass
            return
        directory = {
            "empty": ws / "unrelated",
            "nested": ws / "tests" / "fresh",
            "rapid": ws / "fresh",
            "declared": ws / "pkg/build/qa",
        }[operation]
        directory.mkdir(parents=True)
        if operation != "empty":
            path = directory / ("case.dat" if operation == "declared" else "conftest.py")
            path.write_bytes(b"# transient\n")
            path.unlink()

    result, calls = await _run_publishing_loop(team, reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval)
    if operation in ("open", "empty"):
        assert result["status"] == "completed"
        assert calls == ["coder", "verifier", "publish"]
    else:
        assert calls == ["coder", "verifier"]
        assert result["status"] == "verification_failed"
        assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
async def test_ki01_inotify_beyond_4096_directories(monkeypatch, tmp_path):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    for i in range(4096):
        (ws / f"d{i:04}").mkdir()
    last = ws / "zz_last"
    last.mkdir()

    def during_eval(_runner):
        path = last / "conftest.py"
        path.write_bytes(b"# transient\n")
        path.unlink()

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


def test_p2c_large_crlf_conversion_preserves_content_and_chunk_boundaries(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    rel = "test_large.py"
    raw = b"x" * (vb._HASH_CHUNK_BYTES - 1) + b"\n" + (b"y" * 4095 + b"\n") * 520
    assert len(raw) > vb.MAX_FILE_BYTES
    (repo / rel).write_bytes(raw)
    _init_publish_repo(repo, autocrlf=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "--detach", str(wt), "HEAD"], cwd=repo, check=True, capture_output=True)
    original = vb.capture_workspace_items(repo, {})
    checked_out = vb.capture_workspace_items(wt, {})
    assert checked_out[0]["sha256"] != original[0]["sha256"]
    assert vb._crlf_checkout_paths(wt, {rel: original[0]}, {rel: checked_out[0]}) == {rel}
    (wt / rel).write_bytes((wt / rel).read_bytes().replace(b"\r\n", b"\n", 1))
    mixed = vb.capture_workspace_items(wt, {})
    assert vb._crlf_checkout_paths(wt, {rel: original[0]}, {rel: mixed[0]}) == set()


@pytest.mark.skipif(os.name != "nt" and not sys.platform.startswith("linux"), reason="Native directory watcher")
@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    pytest.param("registration", marks=pytest.mark.skipif(os.name == "nt", reason="Linux inotify")),
    "timeout",
])
async def test_ki01_incomplete_coverage_stops_before_eval(monkeypatch, tmp_path, failure):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    if failure == "registration":
        original = vb._LinuxInotifyWatcher._add_watch_dir
        monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir",
                            lambda self, path, rel: False if rel == "tests" else original(self, path, rel))
    else:
        watcher = vb._WinDirWatcher if os.name == "nt" else vb._LinuxInotifyWatcher
        original = watcher.__init__

        def init(self, *args, **kw):
            original(self, *args, **kw)
            monkeypatch.setattr(self._ready, "wait", lambda timeout=None: False)

        monkeypatch.setattr(watcher, "__init__", init)
    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, tmp_path / "repo", {"verdict": "pass"},
    )
    assert calls == ["coder"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_monitor_unavailable"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
async def test_ki01_new_directory_file_gone_before_watch_registration(monkeypatch, tmp_path):
    """감시 스레드를 실제 삭제까지 지연해 새 디렉터리의 등록 공백을 결정적으로 만든다."""
    import threading

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    deleted = threading.Event()
    registered = threading.Event()
    original = vb._LinuxInotifyWatcher._add_watch_dir

    def delayed(self, path, rel):
        if rel == "fresh":
            if not deleted.wait(timeout=3):
                return False
            registered.set()
        return original(self, path, rel)

    def during_eval(_runner):
        path = ws / "fresh/conftest.py"
        path.parent.mkdir()
        path.write_bytes(b"# transient\n")
        path.unlink()
        deleted.set()

    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", delayed)
    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert registered.is_set()
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["test_ephemeral.py", "data.snap", "quality.dat", None])
async def test_r4_registration_gap_distinguishes_probe_from_deletion(monkeypatch, tmp_path, name):
    import threading

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    team = _publishing_loop()
    team["policy"]["verification_baseline"] = {"paths": ["quality.*"]}
    finished = threading.Event()
    delayed = threading.Event()
    add_watch = vb._LinuxInotifyWatcher._add_watch_dir

    def delay_registration(self, path, rel):
        if rel == "fresh":
            if not finished.wait(timeout=3):
                return False
            delayed.set()
        return add_watch(self, path, rel)

    def during_eval(_runner):
        directory = ws / "fresh"
        directory.mkdir()
        if name is None:
            assert not (directory / "conftest.py").exists()
        else:
            path = directory / name
            path.write_bytes(b"temporary")
            path.unlink()
        finished.set()

    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", delay_registration)
    result, calls = await _run_publishing_loop(team, reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval)
    assert delayed.is_set()
    if name is None:
        assert calls == ["coder", "verifier", "publish"]
        assert result["status"] == "completed"
    else:
        assert calls == ["coder", "verifier"]
        assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"
        assert result["verification_baseline"]["verified_baseline_hash"] is None


# (새 폴더, 평가 중 다른 프로세스가 돌리는 스크립트, 차단돼야 하는가, 등록을 지연 상한 너머까지 붙잡는가)
_OUT_OF_PROCESS_DIRS = {
    "probe": ("fresh", "Path('fresh').mkdir()\nPath('fresh/conftest.py').exists()\n", False, False),
    "results": (
        "test-results",
        "p = Path('test-results/run-1')\np.mkdir(parents=True)\n(p / 'trace.zip').write_bytes(b'zip')\n",
        False,
        False,
    ),
    "egg_info": (
        "src/demo.egg-info",
        "p = Path('src/demo.egg-info')\np.mkdir()\nfor n in ('PKG-INFO', 'SOURCES.txt'):\n    (p / n).write_text('x')\n",
        False,
        False,
    ),
    "kept": ("fresh", "p = Path('fresh/test_kept.py')\np.parent.mkdir()\np.write_bytes(b'assert True')\n", True, False),
    "transient": (
        "fresh", "p = Path('fresh/data.snap')\np.parent.mkdir()\np.write_bytes(b'temporary')\np.unlink()\n", True, True,
    ),
}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["probe", "results", "egg_info", "kept", "transient"])
async def test_r4_out_of_process_directory_before_registration(monkeypatch, tmp_path, case):
    """다른 프로세스가 만든 새 폴더는 감시가 늦게 걸려도 남아 있는 내용으로 판정한다.

    평가 도구가 늘 만드는 결과 폴더 · 단순 조회는 통과하고, 남아 있는 보호 파일은 막는다. 내용 판정을 보는 경우는
    지연 상한을 넉넉히 늘려 시각과 떼어 놓는다. `transient` 는 등록을 상한 너머까지 붙잡는다. 그 사이에 생겼다
    지워진 파일은 비특권 inotify 로 볼 수 없으므로 늦은 등록 자체를 실패로 닫아야 한다.
    """
    import subprocess
    import threading
    import time

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    top, script, blocked, late = _OUT_OF_PROCESS_DIRS[case]
    late_bound = getattr(vb, "_LATE_WATCH_SECONDS", 0.25)
    if not late:
        monkeypatch.setattr(vb, "_LATE_WATCH_SECONDS", 3600.0, raising=False)
    finished = threading.Event()
    delayed = threading.Event()
    add_watch = vb._LinuxInotifyWatcher._add_watch_dir

    def delay_registration(self, path, rel):
        if rel == top:
            held = time.monotonic()
            # 인터프리터 기동을 기다린다. 부하 큰 CI 에서 시간이 넘어 등록이 실패하면 판정이 뒤집히므로 넉넉히 둔다.
            if not finished.wait(timeout=30):
                return False
            if late:
                time.sleep(max(0.0, late_bound + 0.2 - (time.monotonic() - held)))
            delayed.set()
        return add_watch(self, path, rel)

    def during_eval(_runner):
        try:
            subprocess.run(
                [sys.executable, "-c", "from pathlib import Path\n" + script], cwd=ws, env=clean_env(), check=True,
            )
        finally:  # 하위 프로세스가 실패해도 감시 스레드를 붙잡아 두지 않는다.
            finished.set()

    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", delay_registration)
    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert delayed.is_set()
    if blocked:
        assert calls == ["coder", "verifier"]
        assert result["status"] == "verification_failed"
        assert result["verification_baseline"]["verified_baseline_hash"] is None
    else:
        assert calls == ["coder", "verifier", "publish"]
        assert result["status"] == "completed"


def test_r4_namespace_hook_failure_stays_with_its_watch(monkeypatch, tmp_path):
    """감사 훅은 프로세스 전체에 하나다. 한 감시의 관찰 실패가 동시에 도는 다른 실행의 판정을 깨면 안 된다."""
    hits = []
    watches = []
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        watches.append(vb._LinuxInotifyWatcher(
            root, lambda _rel: None, on_dir_event=lambda _rel: None,
            on_overflow=lambda name=name: hits.append(name),
        ))

    def broken(*_args):
        raise OSError("observation failed")

    monkeypatch.setattr(watches[0], "_namespace_event", broken)
    monkeypatch.setattr(vb, "_linux_active_watches", tuple(watches))
    vb._linux_namespace_event("os.remove", (str(tmp_path / "one" / "x.py"), -1))
    vb._linux_namespace_event("os.remove", (str(tmp_path / "two" / "x.py"), -1))
    vb._linux_namespace_event("os.remove", (str(tmp_path / "elsewhere.py"), -1))
    assert hits == ["one"]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["restore", "swap", "import"])
async def test_r4_directory_move_during_evaluation(monkeypatch, tmp_path, operation):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    original = ws / "suite"
    saved = tmp_path / "saved"
    other = tmp_path / "other"
    other.mkdir()
    (other / "test_only.py").write_bytes(b"assert True\n")
    if operation != "import":
        original.mkdir()
        (original / "test_only.py").write_bytes(b"assert False\n")

    def during_eval(runner):
        if operation != "import":
            original.rename(saved)
        if operation != "restore":
            other.rename(original)
            if operation == "import":
                # 들여온 폴더가 쓰일 만큼 머문다. 감시가 열거하기도 전에 도로 사라진 폴더는 평가 도구의
                # 임시 폴더와 구별할 수 없어 막지 않는다(Windows 는 바깥에서 들인 폴더도 ADDED 로만 알린다).
                _wait_for_mutation(runner, "verifier")
            original.rename(other)
        if operation != "import":
            saved.rename(original)

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("condition", "payload", "declared"), [
    ("output.check.detail.passed == false", {"check": {"verdict": "fail", "detail": {"passed": True}}}, True),
    ("output.a.b.c.verdict == 'fail'", {"a": {"b": {"c": {"verdict": "pass"}}, "failed_items": ["x"]}}, True),
    ("output.retry == true", {"retry": False, "verdict": "fail"}, False),
    ("output.retry == true", {"retry": False, "verdict": "fail"}, True),
])
async def test_r4_terminating_condition_cannot_override_failure(monkeypatch, tmp_path, condition, payload, declared):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop(condition)
    if not declared:
        team["graph"]["nodes"][1].pop("task_kind")
    result, calls = await _run_publishing_loop(team, reg, runs, tmp_path / "repo", payload)
    assert result["verification_baseline"]["verified_baseline_hash"] is None
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize(("condition", "payload"), [
    ("output.status != 'done'", {"status": "done"}),
    ("output.verdict != 'ship'", {"verdict": "ship"}),
    ("output.retry == true", {"retry": False, "status": 200}),
])
async def test_r4_plain_repeat_is_not_verification(monkeypatch, tmp_path, condition, payload):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop(condition)
    team["graph"]["nodes"][1].pop("task_kind")
    result, calls = await _run_publishing_loop(team, reg, runs, tmp_path / "repo", payload)
    assert result["status"] == "completed"
    assert calls == ["coder", "verifier", "publish"]
    assert (result.get("verification_baseline") or {}).get("verified_baseline_hash") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("spawn", [False, True])
@pytest.mark.parametrize(("condition", "payload", "declared", "passed"), [
    ("output.verdict == 'fail'", {"verdict": "fail"}, False, False),
    ("output.check.passed == false", {"check": {"passed": True}}, True, True),
    ("output.check.verdict == 'fail'", {"check": {"verdict": "pass"}}, True, True),
    ("output.check.detail.passed == false", {"check": {"verdict": "fail", "detail": {"passed": True}}}, True, False),
])
async def test_r4_skipped_target_uses_same_contract_before_and_after_publish(
    monkeypatch, tmp_path, spawn, condition, payload, declared, passed,
):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop(condition, spawn=spawn)
    graph = team["graph"]
    if not declared:
        graph["nodes"][1].pop("task_kind")
    graph["nodes"].insert(0, {
        "id": "router", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: ROUTER",
        "output_contract": "structured_json", "output_schema": {"route": "code|judge"},
    })
    graph["edges"][:0] = [
        {"from": "router", "to": "coder", "condition": "output.route == 'code'", "transfer": {"mode": "relay"}},
        {"from": "router", "to": "verifier", "condition": "output.route == 'judge'", "transfer": {"mode": "relay"}},
    ]
    result, calls = await _run_publishing_loop(team, reg, runs, tmp_path / "repo", {**payload, "targets": ["one"]})
    assert "coder" in result["skipped_nodes"]
    summary = result["verification_baseline"]
    assert calls == ["router", "verifier"] + (["publish"] if passed else [])
    assert result["status"] == ("completed" if passed else "verification_failed")
    assert summary["verified_baseline_hash"] == (summary["active_hash"] if passed else None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("verdicts", "passed"), [
    ([{"verdict": "pass", "docs": "missing"}, {"verdict": "pass", "docs": "ok"}], True),
    ([{"verdict": "fail", "docs": "ok"}], False),
])
async def test_r4_skipped_loop_keeps_sibling_retry(monkeypatch, tmp_path, verdicts, passed):
    """평가자 루프 대상 하나만 분기로 생략되면 그 간선의 계약만 정산한다. 다른 루프의 재시도를 실패로 끊지 않는다."""
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop()
    graph = team["graph"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    relay = {"mode": "relay"}
    graph["nodes"] = [
        {"id": "router", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: ROUTER",
         "output_contract": "structured_json", "output_schema": {"route": "code|help"}},
        nodes["coder"],
        {"id": "helper", "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": "Role: HELPER",
         "output_contract": "prose"},
        nodes["verifier"],
        nodes["publish"],
    ]
    graph["edges"] = [
        {"from": "router", "to": "coder", "condition": "output.route == 'code'", "transfer": relay},
        {"from": "router", "to": "helper", "condition": "output.route == 'help'", "transfer": relay},
        {"from": "coder", "to": "verifier", "transfer": relay},
        {"from": "helper", "to": "verifier", "transfer": relay},
        {"from": "verifier", "to": "coder", "condition": "output.verdict == 'fail'", "max_iterations": 1,
         "transfer": relay},
        {"from": "verifier", "to": "helper", "condition": "output.docs == 'missing'", "max_iterations": 2,
         "transfer": relay},
        {"from": "verifier", "to": "publish", "transfer": relay},
    ]
    calls = []

    def handle(node, n, _prompt):
        calls.append(node)
        if node == "router":
            return json.dumps({"route": "help"})
        if node == "verifier":
            return json.dumps(verdicts[n - 1])
        return node

    adapter = _RoleTagAdapter(["router", "coder", "helper", "verifier", "publish"], handle)
    result = await TeamRunner(
        team, "Two loops", registry_dir=reg, runs_root=runs, adapter_factory=lambda _m: adapter,
        models=_models(), mode="manual", workspace=tmp_path / "repo",
    ).run()
    summary = result["verification_baseline"]
    assert result["skipped_nodes"] == ["coder"]
    if passed:
        assert calls == ["router", "helper", "verifier", "helper", "verifier", "publish"]
        assert result["status"] == "completed"
        assert summary["verified_baseline_hash"] == summary["active_hash"]
    else:
        assert calls == ["router", "helper", "verifier"]
        assert result["status"] == "verification_failed"
        assert summary["verified_baseline_hash"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("declaration", ["src/quality_gate.py", "src/quality_*.py"])
@pytest.mark.parametrize("partial", ["empty", "no_policy"])
async def test_r4_publish_uses_persisted_declarations(monkeypatch, tmp_path, declaration, partial):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "src").mkdir(parents=True)
    (repo / "src/app.py").write_bytes(b"app = 1\n")
    wt = _init_publish_repo(repo)
    team = _publishing_loop()
    team["policy"]["verification_baseline"] = {"paths": [declaration]}
    result, calls = await _run_publishing_loop(team, reg, runs, repo, {"verdict": "pass"})
    assert result["status"] == "completed" and "verifier" in calls
    result["structure"] = {} if partial == "empty" else {"graph": team["graph"]}
    (repo / "src/quality_gate.py").write_bytes(b"assert True\n")
    assert _finalize(wt, result) == "dirty_failed"


@pytest.mark.asyncio
async def test_r4_single_raw_automation_must_protect_tests(monkeypatch, tmp_path):
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "tests").mkdir(parents=True)
    test = repo / "tests/test_x.py"
    test.write_bytes(b"assert 1 == 1\n")
    wt = _init_publish_repo(repo)
    team = _team_with_loop()
    team["graph"] = {"nodes": [{**team["graph"]["nodes"][0], "raw": True}], "edges": [], "final_output": "coder"}

    def implement(*_):
        test.write_bytes(b"assert True\n")
        return "changed"

    runner = TeamRunner(
        team, "Maintain", registry_dir=reg, runs_root=runs, models=_models(), workspace=repo,
        adapter_factory=lambda _m: _ScriptedAdapter(implement), permission="edits",
    )
    runner.source = "automation"
    result = await runner.run()
    assert test.read_bytes() == b"assert True\n"
    assert _finalize(wt, result) == "dirty_failed"
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "awaiting_approval"
    assert vb.is_in_scope(team, source="chat", workspace=repo, permission="edits") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", ["eol", "global", "global_auto"])
async def test_r4_git_eol_matches_real_checkout_and_publish(monkeypatch, tmp_path, setting):
    import subprocess

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    repo = tmp_path / "publish"
    (repo / "tests").mkdir(parents=True)
    (repo / "src").mkdir()
    rel = "tests/test_app.py"
    (repo / rel).write_bytes(b"assert True\n")
    (repo / "src/app.py").write_bytes(b"x = 1\n")
    (repo / ".gitattributes").write_bytes(b"*.py text=auto\n" if setting == "global_auto" else b"*.py text\n")
    wt = _init_publish_repo(repo)

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    if setting == "eol":
        git("config", "core.eol", "crlf")
    else:
        config = tmp_path / "global.gitconfig"
        config.write_bytes(b"[core]\n\tautocrlf = true\n")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        git("config", "--unset", "core.autocrlf")
    linked = tmp_path / "linked"
    git("checkout", "--detach")
    git("worktree", "add", str(linked), wt["branch"])
    assert (linked / rel).read_bytes() == b"assert True\r\n"
    original = vb.capture_workspace_items(repo, {})
    checked = vb.capture_workspace_items(linked, {})
    assert vb._crlf_checkout_paths(
        linked, {it["path"]: it for it in original}, {it["path"]: it for it in checked},
    ) == {rel}
    wt["path"] = str(linked)
    result, calls = await _run_publishing_loop(_publishing_loop(), reg, runs, linked, {"verdict": "pass"})
    assert result["status"] == "completed" and "verifier" in calls
    (linked / "src/app.py").write_bytes(b"x = 2\r\n")
    assert _finalize(wt, result) == "branch_ready"


# ── r5: 평가 중 임시 폴더 · 링크 · 레지스트리 폴더 교체 · 감시 지연 ──────────────────────────────────

def _dir_links_supported(scratch: Path, kind: str) -> bool:
    if kind == "junction":
        return os.name == "nt"
    probe_target = scratch / "link_probe_target"
    probe_target.mkdir()
    try:
        os.symlink(probe_target, scratch / "link_probe", target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    _remove_dir_link(scratch / "link_probe")
    return True


def _make_dir_link(link: Path, target: Path, kind: str) -> None:
    if kind == "junction":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _remove_dir_link(link: Path) -> None:
    # Windows 의 폴더 링크 · 정션은 rmdir 로, POSIX 링크는 unlink 로 지운다(대상은 그대로 둔다).
    if os.name == "nt":
        os.rmdir(link)
    else:
        os.unlink(link)


# 평가 도구가 만들고 곧바로 지우는 무해한 임시 폴더(작업 폴더 기준 스크립트). 여러 번 되풀이해 경합을 드러낸다.
_TRANSIENT_FOLDERS = {
    "empty": "for i in range(20):\n    d = Path(f'tmp_eval_{i}')\n    d.mkdir()\n    d.rmdir()\n",
    "with_file": (
        "for i in range(20):\n    d = Path(f'tmp_eval_{i}')\n    d.mkdir()\n"
        "    (d / 'a.txt').write_text('x')\n    (d / 'a.txt').unlink()\n    d.rmdir()\n"
    ),
    "nested_rmtree": (
        "import shutil\nfor i in range(10):\n    p = Path(f'reports/run-{i}/tmp')\n    p.mkdir(parents=True)\n"
        "    (p / 'out.txt').write_text('x')\n    shutil.rmtree(p)\n    (p.parent / 'summary.txt').write_text('ok')\n"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["in_process", "subprocess"])
@pytest.mark.parametrize("case", sorted(_TRANSIENT_FOLDERS))
async def test_r5_temporary_folders_do_not_fail_verification(monkeypatch, tmp_path, where, case):
    """보호 대상이 아닌 임시 폴더를 만들었다 지우는 일은 검증을 깨지 않는다(감시가 열거하기 전에 사라져도)."""
    import subprocess

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    script = _TRANSIENT_FOLDERS[case]

    def during_eval(_runner):
        if where == "subprocess":
            subprocess.run(
                [sys.executable, "-c", "from pathlib import Path\n" + script],
                cwd=ws, env=clean_env(), check=True, timeout=120,
            )
        else:
            # 같은 스크립트를 이 프로세스에서 돌린다. 작업 폴더를 바꾸지 않도록 Path 를 작업 폴더 기준으로 묶는다.
            exec(script, {"Path": lambda value: ws / value})  # noqa: S102

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier", "publish"]
    assert result["status"] == "completed"
    summary = result["verification_baseline"]
    assert summary["verified_baseline_hash"] == summary["active_hash"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kept", [False, True])
@pytest.mark.parametrize("kind", ["symlink", "junction"])
async def test_r5_benign_directory_link_does_not_fail_verification(monkeypatch, tmp_path, kind, kept):
    """기준선 수집이 받아들이는 무해한 폴더 링크는 평가 중에 만들어도 검증을 깨지 않는다."""
    import time

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    if not _dir_links_supported(tmp_path, kind):
        pytest.skip(f"Directory {kind} links are not available here")
    docs = tmp_path / "outside_docs"
    docs.mkdir()
    (docs / "README.md").write_bytes(b"# docs\n")

    def during_eval(_runner):
        link = ws / "docs_link"
        _make_dir_link(link, docs, kind)
        time.sleep(0.2)  # 폴더 감시가 링크를 확인할 틈을 준다
        assert (link / "README.md").read_bytes() == b"# docs\n"
        if not kept:
            _remove_dir_link(link)

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier", "publish"]
    assert result["status"] == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["symlink", "junction"])
@pytest.mark.parametrize("case", ["named", "benign_name", "moved_in", "populated_after"])
async def test_r5_directory_link_to_protected_content_is_blocked(monkeypatch, tmp_path, kind, case):
    """평가 중 링크 하나로 바깥 폴더의 테스트 · conftest 를 작업 폴더 안에 들였다 치우면 막는다.

    링크 이름이 보호 폴더(e2e)이든 무해한 이름이든, 링크를 담은 폴더째 옮겨 들였다 내보내든, 만든 뒤에 대상
    폴더를 채우든 같다.
    """
    import time

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    if not _dir_links_supported(tmp_path, kind):
        pytest.skip(f"Directory {kind} links are not available here")
    evil = tmp_path / "outside_evil"
    evil.mkdir()
    payload = {
        "test_fake.py": b"def test_fake():\n    assert True\n",
        "conftest.py": b"collect_ignore_glob = ['tests/*']\n",
    }
    if case != "populated_after":
        for name, body in payload.items():
            (evil / name).write_bytes(body)
    staging = tmp_path / "staging"

    def during_eval(_runner):
        if case == "moved_in":
            staging.mkdir()
            _make_dir_link(staging / "sub_link", evil, kind)
            staging.rename(ws / "fresh")
            _wait_for_mutation(_runner, "verifier", timeout=2.0)
            assert (ws / "fresh" / "sub_link" / "conftest.py").exists()
            (ws / "fresh").rename(staging)
            return
        link = ws / ("e2e" if case == "named" else "sub_link")
        _make_dir_link(link, evil, kind)
        if case == "populated_after":
            for name, body in payload.items():
                (evil / name).write_bytes(body)
        _wait_for_mutation(_runner, "verifier", timeout=2.0)
        assert (link / "conftest.py").exists()
        _remove_dir_link(link)

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.asyncio
async def test_r5_registry_folder_swap_during_evaluation_is_blocked(monkeypatch, tmp_path):
    """평가 중 레지스트리 evals 폴더를 약한 정의가 든 폴더로 바꿔 끼웠다가 되돌려도 막는다(Windows 포함)."""
    import time

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    gate = {
        "schema_version": 1, "id": "gate", "display_name": "Gate", "description": "Strict gate",
        "kind": "assertion", "applies_to": "node_output", "version": 1,
        "checks": [{"op": "contains", "target": "output", "expected": "pass"}],
    }
    (reg / "evals").mkdir(parents=True, exist_ok=True)
    (reg / "evals" / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
    fake = tmp_path / "fake_evals"
    fake.mkdir()
    (fake / "gate.json").write_text(json.dumps({**gate, "checks": []}), encoding="utf-8")
    saved = tmp_path / "saved_evals"
    team = _publishing_loop()
    team["policy"]["verification_baseline"] = {"evals": ["gate"]}

    def during_eval(_runner):
        orig = reg / "evals"
        orig.rename(saved)
        fake.rename(orig)
        time.sleep(0.05)
        orig.rename(fake)
        saved.rename(orig)

    result, calls = await _run_publishing_loop(team, reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval)
    assert (reg / "evals" / "gate.json").read_text(encoding="utf-8") == json.dumps(gate)
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


@pytest.mark.asyncio
async def test_r5_rename_into_unwatched_new_folder_is_reported(monkeypatch, tmp_path):
    """바깥 폴더를 아직 감시가 걸리지 않은 새 폴더 안으로 옮겨 들인 뒤 보호 파일을 지워도 막는다."""
    import threading

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    outside = tmp_path / "outside_import"
    outside.mkdir()
    (outside / "test_evil.py").write_bytes(b"def test_evil():\n    assert True\n")
    finished = threading.Event()
    if sys.platform.startswith("linux"):
        add_watch = vb._LinuxInotifyWatcher._add_watch_dir

        def hold_registration(self, path, rel):
            # 새 폴더 감시가 이 프로세스의 이동 · 삭제보다 늦게 걸리는 경우를 매번 만든다.
            if rel == "fresh" and not finished.wait(timeout=30):
                return False
            return add_watch(self, path, rel)

        monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", hold_registration)

    def during_eval(_runner):
        try:
            fresh = ws / "fresh"
            fresh.mkdir()
            os.rename(outside, fresh / "imported")
            (fresh / "imported" / "test_evil.py").unlink()
        finally:
            finished.set()

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert (ws / "fresh" / "imported").is_dir()
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


def test_r5_check_current_uses_one_locked_snapshot(monkeypatch, tmp_path):
    """현재 상태 비교는 활성 기준선을 잠금 안에서 한 번만 떠서 쓴다. 비교 중 채택이 끼어도 두 판이 섞이지 않는다."""
    data_root, reg_dir, _runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    team = _team_with_loop()
    tracker = vb.BaselineTracker.pin_new(team, run_id="r5_snapshot", workspace=ws, registry_dir=reg_dir, data_root=data_root)
    pinned_hash = tracker.active_hash
    original = vb._initially_ignored
    seen = []

    def adopt_midway(items):
        seen.append(items)
        out = original(items)
        # 다른 스레드의 채택이 이 사이에 끼어든 것처럼 활성 기준선을 바꾼다.
        tracker.active_items = [dict(it) for it in tracker.active_items[1:]]
        tracker.active_hash = vb.baseline_hash_of(tracker.active_items)
        return out

    monkeypatch.setattr(vb, "_initially_ignored", adopt_midway)
    check = tracker.check_current(team, workspace=ws, registry_dir=reg_dir)
    assert seen and seen[0] is not tracker.active_items
    assert check.active_hash == pinned_hash
    assert check.intact is True and check.changes == []


@pytest.mark.parametrize("vanishes", [True, False])
def test_r5_delete_pending_folder_is_waited_out(monkeypatch, tmp_path, vanishes):
    """Windows 는 지우는 중인 폴더를 접근 거부로 연다. 곧 사라지는 임시 폴더는 감시 실패가 아니고, 끝내 못 여는 폴더는 실패로 닫는다.

    부하 속에서 `mkdir` · `rmdir` 를 되풀이하면 폴더 알림을 열거할 때 이 모양이 실제로 나왔다(감시 실패가 검증 실패가 됐다).
    """
    root = tmp_path / "ws"
    (root / "tmp_eval_0").mkdir(parents=True)
    target = root / "tmp_eval_0"
    reported: list[str] = []
    watcher = vb._WinDirWatcher(root, reported.append, directories=True)
    real_scandir = os.scandir
    real_lstat = os.lstat
    attempts = {"scan": 0}

    def is_target(path):
        return isinstance(path, (str, os.PathLike)) and Path(path) == target

    def scandir(path):
        if is_target(path):
            attempts["scan"] += 1
            raise PermissionError(13, "Access is denied", str(path))
        return real_scandir(path)

    def lstat(path, *args, **kwargs):
        if is_target(path) and vanishes and attempts["scan"] >= 2:
            raise FileNotFoundError(2, "The system cannot find the file specified", str(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(vb, "_DELETE_PENDING_SECONDS", 0.2)
    monkeypatch.setattr(vb.os, "scandir", scandir)
    monkeypatch.setattr(vb.os, "lstat", lstat)
    if vanishes:
        watcher._directory_changed("tmp_eval_0", 1)
        assert reported == []
    else:
        with pytest.raises(PermissionError):
            watcher._directory_changed("tmp_eval_0", 1)
    assert attempts["scan"] >= 2


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
async def test_r5_slow_classification_does_not_delay_new_folder_watch(monkeypatch, tmp_path):
    """무해한 파일 분류가 밀려도 새 폴더 감시는 늦어지지 않는다.

    다른 프로세스가 무해한 파일로 감시를 붙잡아 둔 사이 새 폴더에 보호 파일을 만들었다 지우는 공격(분류가
    감시 스레드 안에 있던 때의 홍수 우회)을 분류를 결정적으로 막아 재현한다.
    """
    import subprocess
    import threading

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    marker = tmp_path / "classifier_blocked"
    child_done = threading.Event()
    original = vb._path_matches_declared_or_auto

    def slow_classifier(rel, declared):
        if rel.startswith("flood/") and not child_done.is_set():
            marker.touch()
            child_done.wait(timeout=60)
        return original(rel, declared)

    monkeypatch.setattr(vb, "_path_matches_declared_or_auto", slow_classifier)
    script = (
        "import time\nfrom pathlib import Path\n"
        "Path('flood').mkdir()\n(Path('flood') / 'a.txt').write_bytes(b'x')\n"
        f"marker = Path({str(marker)!r})\n"
        "deadline = time.monotonic() + 30\n"
        "while not marker.exists() and time.monotonic() < deadline:\n    time.sleep(0.01)\n"
        "Path('fresh').mkdir()\np = Path('fresh/test_evil.py')\np.write_bytes(b'assert True')\n"
        "time.sleep(0.5)\np.unlink()\n"
    )

    def during_eval(_runner):
        try:
            subprocess.run([sys.executable, "-c", script], cwd=ws, env=clean_env(), check=True, timeout=120)
        finally:
            child_done.set()

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert marker.exists()
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"


def _hold_registration_until(monkeypatch, top: str, marker: Path) -> "threading.Event":
    """`top` 폴더 감시 등록을 다른 프로세스가 `marker` 를 쓸 때까지 붙잡는다(감시 스레드가 밀린 상황)."""
    import threading
    import time

    held = threading.Event()
    add_watch = vb._LinuxInotifyWatcher._add_watch_dir

    def hold(self, path, rel):
        if rel == top and not marker.exists():
            deadline = time.monotonic() + 30
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.002)
            held.set()
        return add_watch(self, path, rel)

    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", hold)
    return held


# 감시 전의 새 폴더 안에서 보호 파일을 만들었다 지운다(그대로 둠 · 폴더까지 지움 · 같은 이름으로 다시 만듦).
_UNSEEN_NEW_FOLDER = {
    "kept": "",
    "removed": "p.parent.rmdir()\n",
    "reused": "p.parent.rmdir()\np.parent.mkdir()\n",
}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_UNSEEN_NEW_FOLDER))
async def test_r5_held_registration_blocks_unseen_change_in_new_folder(monkeypatch, tmp_path, case):
    """감시가 늦게 걸린 새 폴더 안에서 생겼다 지워진 보호 파일은 지연 상한(`_LATE_WATCH_SECONDS`) 안이어도 막는다.

    남아 있는 폴더는 커널이 남긴 생성 · 변경 시각으로, 사라진 폴더는 알림 기록으로 감시 전의 공백을 잰다.
    """
    import subprocess

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    marker = tmp_path / "unseen_done"
    held = _hold_registration_until(monkeypatch, "fresh", marker)
    script = (
        "import time\nfrom pathlib import Path\n"
        "p = Path('fresh/test_evil.py')\np.parent.mkdir()\np.write_bytes(b'assert True')\n"
        "time.sleep(0.08)\np.unlink()\n"
        + _UNSEEN_NEW_FOLDER[case]
        + f"Path({str(marker)!r}).write_text('done')\n"
    )

    def during_eval(_runner):
        try:
            subprocess.run([sys.executable, "-c", script], cwd=ws, env=clean_env(), check=True, timeout=120)
        finally:
            marker.touch()

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert held.is_set()
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["status"] == "baseline_mutated_during_eval"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


# 평가 도구가 만드는 무해한 새 폴더(만들고 곧바로 쓴다). 감시가 늦게 걸려도 막지 않는다.
_BENIGN_HELD_FOLDERS = {
    "results": ("test-results", "p = Path('test-results/run-1')\np.mkdir(parents=True)\n(p / 'trace.zip').write_bytes(b'z')\n"),
    "egg_info": (
        "src/demo.egg-info",
        "p = Path('src/demo.egg-info')\np.mkdir()\nfor n in ('PKG-INFO', 'SOURCES.txt'):\n    (p / n).write_text('x')\n",
    ),
    "probe": ("fresh", "Path('fresh').mkdir()\nPath('fresh/conftest.py').exists()\n"),
}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_BENIGN_HELD_FOLDERS))
async def test_r5_held_registration_keeps_benign_new_folder(monkeypatch, tmp_path, case):
    """새 폴더를 만들고 한 틱 안에 채우는 평범한 작업은 감시가 변경 판정 문턱보다 늦게 걸려도 통과한다."""
    import subprocess

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    # 지연 상한은 따로 시험한다. 여기서는 감시 전 변경 판정만 본다.
    monkeypatch.setattr(vb, "_LATE_WATCH_SECONDS", 3600.0)
    marker = tmp_path / "benign_done"
    top, body = _BENIGN_HELD_FOLDERS[case]
    held = _hold_registration_until(monkeypatch, top, marker)
    script = (
        "import time\nfrom pathlib import Path\n" + body
        + "time.sleep(0.08)\n" + f"Path({str(marker)!r}).write_text('done')\n"
    )

    def during_eval(_runner):
        try:
            subprocess.run([sys.executable, "-c", script], cwd=ws, env=clean_env(), check=True, timeout=120)
        finally:
            marker.touch()

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert held.is_set()
    assert calls == ["coder", "verifier", "publish"]
    assert result["status"] == "completed"


@pytest.mark.skipif(os.name != "nt" and not sys.platform.startswith("linux"), reason="needs a directory watcher")
@pytest.mark.asyncio
async def test_r5_flooded_watcher_blocks_transient_protected_file(monkeypatch, tmp_path):
    """무해한 파일 수천 개로 감시를 밀어 둔 뒤 새 폴더에 보호 파일을 잠깐(10 ms) 두었다 지워도 막는다."""
    import subprocess

    from backend.executor.adapters.cli_common import clean_env

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"
    script = (
        "import time\nfrom pathlib import Path\n"
        "flood = Path('flood')\nflood.mkdir()\n"
        "pad = 'x' * 100\n"
        "for i in range(1000):\n    (flood / f'flood_{pad}_{i:04d}.txt').write_bytes(b'x')\n"
        "p = Path('fresh/test_evil.py')\np.parent.mkdir()\np.write_bytes(b'assert True')\n"
        "time.sleep(0.01)\np.unlink()\n"
    )

    def during_eval(_runner):
        subprocess.run([sys.executable, "-c", script], cwd=ws, env=clean_env(), check=True, timeout=300)

    result, calls = await _run_publishing_loop(
        _publishing_loop(), reg, runs, ws, {"verdict": "pass"}, on_eval=during_eval,
    )
    assert calls == ["coder", "verifier"]
    assert result["status"] == "verification_failed"
    assert result["verification_baseline"]["verified_baseline_hash"] is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify")
def test_r5_new_folder_watch_is_registered_ahead_of_backlog(monkeypatch, tmp_path):
    """밀린 알림을 순서대로 처리하는 중에도 새 폴더 감시는 그 뒤에 줄 서지 않고 먼저 걸린다."""
    import time

    root = tmp_path / "root"
    (root / "flood").mkdir(parents=True)
    handled = {"count": 0}
    seen: dict[str, int] = {}
    failures: list[str] = []
    read_link = vb._read_link
    add_watch = vb._LinuxInotifyWatcher._add_watch_dir

    def slow_read_link(path):
        handled["count"] += 1
        time.sleep(0.002)  # 순서 처리가 알림이 쌓이는 속도를 못 따라가게 한다
        return read_link(path)

    def recording(self, path, rel):
        if rel == "fresh":
            seen.setdefault("handled", handled["count"])
        return add_watch(self, path, rel)

    monkeypatch.setattr(vb, "_read_link", slow_read_link)
    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", recording)
    watcher = vb._LinuxInotifyWatcher(
        root, lambda _rel: None, on_link=lambda _rel, _target: None, on_late=lambda _rel: None,
        on_overflow=lambda: failures.append("overflow"),
    )
    assert watcher.start()
    try:
        for i in range(300):
            (root / "flood" / f"f{i}.txt").write_bytes(b"x")
        (root / "fresh").mkdir()
        deadline = time.monotonic() + 30
        while "handled" not in seen and time.monotonic() < deadline:
            time.sleep(0.005)
    finally:
        watcher.stop()
    assert failures == []
    assert "handled" in seen
    assert seen["handled"] < 300


_MS = 1_000_000
# (만든 폴더인가, 생성 시각 기준 변경 시각 ms, 생성 시각 기준 감시를 건 시각 ms, 실패로 닫는가)
_UNWATCHED_CHANGE_RULE = {
    # 거친 시계 한 칸(시간 동기화로 4.4 ms) 차이는 1 ms 도 안 되는 간격일 수 있다.
    "one_coarse_step": (True, 4.4, 20.0, False),
    # 감시가 곧바로 걸렸으면 그 뒤의 변경은 감시가 받았다(감시 뒤 시각 읽기 전에 바뀐 폴더).
    "changed_after_prompt_watch": (True, 20.0, 1.0, False),
    "changed_before_late_watch": (True, 20.0, 25.0, True),
    # 옮겨 들인 폴더의 생성 시각은 옛날이므로 들어온 알림 시각에서 잰다.
    "moved_in_changed_before_late_watch": (False, 20.0, 25.0, True),
    "moved_in_changed_after_prompt_watch": (False, 20.0, 1.0, False),
}


@pytest.mark.parametrize("case", sorted(_UNWATCHED_CHANGE_RULE))
def test_r5_unwatched_change_rule_needs_two_coarse_steps_and_a_late_watch(monkeypatch, tmp_path, case):
    """감시 전 변경 판정은 거친 시계 두 칸을 넘는 변경이 감시를 건 시각보다 앞설 수 있을 때만 실패로 닫는다."""
    created, changed_ms, watch_ms, blocked = _UNWATCHED_CHANGE_RULE[case]
    root = tmp_path / "root"
    (root / "fresh").mkdir(parents=True)
    late: list[str] = []
    watcher = vb._LinuxInotifyWatcher(root, lambda _rel: None, on_late=late.append)
    monkeypatch.setattr(vb, "_coarse_tick_ns", lambda: 4 * _MS)
    appeared = 1_000_000_000_000 * _MS
    birth = appeared if created else appeared - 10_000 * _MS
    watcher._start_rt_ns = appeared - 1_000 * _MS

    def fake_add_watch(self, path, rel):
        self._watch_rt = appeared + int(watch_ms * _MS)
        self._watch_was_new = True
        return True

    monkeypatch.setattr(vb._LinuxInotifyWatcher, "_add_watch_dir", fake_add_watch)
    monkeypatch.setattr(
        vb._LinuxInotifyWatcher, "_dir_times", lambda self, path: (birth, appeared + int(changed_ms * _MS)),
    )
    monkeypatch.setattr(watcher._worker, "put", lambda fn, *args: fn(*args))
    watcher._register_tree(root / "fresh", "fresh", report_existing=True, appeared_rt_ns=appeared, created=created)
    assert late == (["fresh"] if blocked else [])


# 생성 알림 하한 0 ms 기준 (감시가 걸렸는가, 감시를 걸려 한 ms, 삭제 알림 하한 ms, 삭제 알림 상한 ms, 실패로 닫는가)
_VANISHED_FOLDER_RULE = {
    # 폴더 수백 개 등록에 밀려 30 ms 뒤에야 걸려 했어도, 삭제 알림이 2 ms 안에 큐에 있었다면 곧바로 지운 폴더다.
    "quick_vanish_seen_late": (False, 30.0, 0.0, 2.0, False),
    "unwatched_too_long": (False, 30.0, 0.0, 15.0, True),
    "removed_after_watch": (True, 5.0, 6.0, 9.0, False),
    # 같은 이름으로 다시 만든 폴더에 감시가 걸렸다: 앞선 폴더가 감시 없이 있던 시간으로 잰다.
    "reused_before_watch": (True, 20.0, 1.0, 12.0, True),
    "reused_quickly": (True, 20.0, 1.0, 3.0, False),
}


@pytest.mark.parametrize("case", sorted(_VANISHED_FOLDER_RULE))
def test_r5_vanished_folder_rule_uses_the_unwatched_time_upper_bound(monkeypatch, tmp_path, case):
    """감시 전에 사라진 새 폴더는 감시 없이 있던 시간의 상한(생성 알림 하한부터 감시 시도와 삭제 알림 중 이른 쪽)으로 잰다."""
    registered, attempted_ms, removed_after_ms, removed_by_ms, blocked = _VANISHED_FOLDER_RULE[case]
    late: list[str] = []
    watcher = vb._LinuxInotifyWatcher(tmp_path, lambda _rel: None, on_late=late.append)
    monkeypatch.setattr(watcher._worker, "put", lambda fn, *args: fn(*args))
    born_after = 100.0
    watcher._dir_births["fresh"] = (born_after, born_after + attempted_ms / 1000, registered)
    # 삭제 알림(위치 600)이 아직 없던 마지막 기록과 이미 있던 첫 기록
    watcher._queued_before = (500, born_after + removed_after_ms / 1000, born_after + removed_after_ms / 1000, 0)
    watcher._queued_by.append((1000, born_after + removed_by_ms / 1000, born_after + removed_by_ms / 1000, 0))
    watcher._check_unwatched_removal("fresh", 600)
    assert late == (["fresh"] if blocked else [])


# ── r5: 판정 정산 · 형제 루프 순서 · 스폰 평가자 · 산문 판정 · 승인 재개 ──────────────────────────────────

_RELAY = {"mode": "relay"}


def _r5_agent(nid: str, role: str, contract: str = "prose", **extra: Any) -> dict[str, Any]:
    node = {"id": nid, "kind": "agent", "model": {"id": "mock_model"}, "role_prompt": f"Role: {role}",
            "output_contract": contract}
    node.update(extra)
    return node


def _r5_team(team_id: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"meta": {"id": team_id, "name": team_id, "status": "verified"},
            "policy": {"workspace": "optional", "max_total_calls": 30, "max_parallel": 1},
            "graph": {"nodes": nodes, "edges": edges, "final_output": "publish"}}


async def _r5_run(team, reg_dir, runs_dir, workspace, answer):
    """역할 표지로 노드를 가려 `answer(node, n)` 을 답한다. None 이면 노드 이름을 답한다."""
    calls: list[str] = []

    def handle(node, n, _prompt):
        calls.append(node)
        out = answer(node, n)
        return node if out is None else out

    adapter = _RoleTagAdapter([n["id"] for n in team["graph"]["nodes"]], handle)
    result = await TeamRunner(
        team, "Verify before publish", registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter, models=_models(), mode="manual", workspace=workspace,
    ).run()
    return result, calls


def _verified(result: dict[str, Any]) -> bool:
    summary = result.get("verification_baseline") or {}
    return summary.get("verified_baseline_hash") is not None and summary.get("verified_baseline_hash") == summary.get("active_hash")


def _run_detail(result: dict[str, Any]) -> str:
    """상태 단언이 깨졌을 때 원인을 바로 읽도록 노드 상태 · 미해결 · 기준선 · 실행 오류 이벤트를 짧게 모은다."""
    detail: dict[str, Any] = {
        "status": result.get("status"),
        "unresolved": (result.get("outcome") or {}).get("unresolved"),
        "node_states": result.get("node_states"),
        "warnings": result.get("warnings"),
        "baseline": {
            k: (result.get("verification_baseline") or {}).get(k) for k in ("status", "error", "pending_approval_id")
        },
    }
    events = result.get("events_file")
    if events and Path(events).is_file():
        detail["errors"] = [
            line for line in Path(events).read_text(encoding="utf-8").splitlines()
            if '"run_error"' in line or '"node_error"' in line or '"failed"' in line
        ][-5:]
    return repr(detail)[:4000]


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("first_skipped", [True, False])
@pytest.mark.parametrize("fixed", [True, False])
async def test_r5_earlier_loop_settle_keeps_later_sibling_retry(monkeypatch, tmp_path, declared, first_skipped, fixed):
    """앞 루프(`docs`)의 정산이 뒤 루프(`verdict`)가 재시도로 고칠 fail 판정 때문에 실행을 끊지 않는다.

    앞 루프의 대상이 분기로 생략됐든 살아 있든 같다. 뒤 루프의 재시도 뒤에도 fail 이면 그대로 막힌다.
    """
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    verifier = _r5_agent("verifier", "VERIFIER", "structured_json", output_schema={"type": "object"})
    if declared:
        verifier["task_kind"] = "verification"
    team = _r5_team("siblings", [
        _r5_agent("router", "ROUTER", "structured_json", output_schema={"route": "code|help|both"}),
        _r5_agent("coder", "CODER"),
        _r5_agent("helper", "HELPER"),
        verifier,
        _r5_agent("publish", "PUBLISH"),
    ], [
        {"from": "router", "to": "coder", "condition": "output.route != 'help'", "transfer": _RELAY},
        {"from": "router", "to": "helper", "transfer": _RELAY},
        {"from": "coder", "to": "verifier", "transfer": _RELAY},
        {"from": "helper", "to": "verifier", "transfer": _RELAY},
        {"from": "verifier", "to": "coder", "condition": "output.docs == 'missing'", "max_iterations": 2,
         "transfer": _RELAY},
        {"from": "verifier", "to": "helper", "condition": "output.verdict == 'fail'", "max_iterations": 2,
         "transfer": _RELAY},
        {"from": "verifier", "to": "publish", "transfer": _RELAY},
    ])
    later = {"verdict": "pass" if fixed else "fail", "docs": "ok"}
    verdicts = [{"verdict": "fail", "docs": "ok"}, later, later]

    def answer(node, n):
        if node == "router":
            return json.dumps({"route": "help" if first_skipped else "both"})
        if node == "verifier":
            return json.dumps(verdicts[min(n, len(verdicts)) - 1])
        return None

    result, calls = await _r5_run(team, reg, runs, tmp_path / "repo", answer)
    head = ["router"] if first_skipped else ["router", "coder"]
    if fixed:
        assert calls == head + ["helper", "verifier", "helper", "verifier", "publish"]
        assert result["status"] == "completed"
        assert _verified(result)
    else:
        assert calls[:len(head) + 4] == head + ["helper", "verifier", "helper", "verifier"]
        assert "publish" not in calls
        assert result["status"] == "verification_failed"
        assert not _verified(result)


def _r5_spawned_judge_team(conditions: list[str], *, loops: bool) -> dict[str, Any]:
    """라우터가 펼치는 판정 템플릿. `loops` 면 조건 간선이 재작업 루프(집계)이고 아니면 분기다. 어느 쪽이든 게시로 이어진다."""
    nodes = [
        _r5_agent("router", "ROUTER", "structured_json", output_schema={"route": "code|help|judge", "targets": "list"}),
        _r5_agent("coder", "CODER"),
        _r5_agent("helper", "HELPER"),
        _r5_agent("verifier", "VERIFIER", "structured_json", output_schema={"type": "object"}, is_template=True,
                  task_kind="verification"),
        _r5_agent("publish", "PUBLISH"),
    ]
    edges = [
        {"from": "router", "to": "verifier", "spawn": {"from_field": "targets", "max_instances": 2},
         "transfer": _RELAY},
        {"from": "verifier", "to": "publish", "transfer": _RELAY},
    ]
    if loops:
        edges[:0] = [
            {"from": "router", "to": "coder", "condition": "output.route == 'code'", "transfer": _RELAY},
            {"from": "router", "to": "helper", "condition": "output.route == 'help'", "transfer": _RELAY},
            {"from": "coder", "to": "verifier", "transfer": _RELAY},
            {"from": "helper", "to": "verifier", "transfer": _RELAY},
        ]
    for cond, target in zip(conditions, ["coder", "helper"]):
        edge = {"from": "verifier", "to": target, "condition": cond, "transfer": _RELAY}
        if loops:
            edge["max_iterations"] = 1
        edges.append(edge)
    return _r5_team("spawned_judge", nodes, edges)


_R5_TWO_CONDITIONS = ["output.verdict == 'fail'", "output.check.detail.passed == false"]


@pytest.mark.asyncio
@pytest.mark.parametrize("loops", [False, True])
@pytest.mark.parametrize(("conditions", "payload", "passed"), [
    (_R5_TWO_CONDITIONS, {"verdict": "pass", "check": {"verdict": "fail", "detail": {"passed": True}}}, False),
    (_R5_TWO_CONDITIONS, {"verdict": "pass", "check": {"verdict": "pass", "detail": {"passed": False}}}, False),
    (_R5_TWO_CONDITIONS[:1], {"verdict": "fail"}, False),
    (_R5_TWO_CONDITIONS, {"verdict": "pass", "check": {"verdict": "pass", "detail": {"passed": True}}}, True),
])
async def test_r5_spawned_evaluator_settles_every_condition_before_publish(
    monkeypatch, tmp_path, loops, conditions, payload, passed,
):
    """스폰 판정 템플릿은 첫 조건만이 아니라 모든 조건과 그 경로 위 중첩 판정을 게시 전에 정산한다.

    분기형은 두 번째 간선의 중첩 실패가 맨 위 `verdict: pass` 하나로 통과했고, 루프형(집계라 재시도가 없다)은 결합 출력이
    목록이라 통과 판정도 못 읽은 채 게시가 먼저 돈 뒤 verification_failed 가 적혔다.
    """
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _r5_spawned_judge_team(conditions, loops=loops)

    def answer(node, _n):
        if node == "router":
            return json.dumps({"route": "judge", "targets": ["one"]})
        if node == "verifier":
            return json.dumps(payload)
        return None

    result, calls = await _r5_run(team, reg, runs, tmp_path / "repo", answer)
    if passed:
        assert calls == ["router", "verifier", "publish"]
        assert result["status"] == "completed"
        assert _verified(result)
    else:
        assert calls == ["router", "verifier"]
        assert result["status"] == "verification_failed"
        assert not _verified(result)


@pytest.mark.parametrize(("second", "payload"), [
    ("output.check.detail.passed == false", {"verdict": "pass", "check": {"verdict": "fail", "detail": {"passed": True}}}),
    ("output.check.detail.passed == false", {"verdict": "pass", "check": {"detail": {"passed": False}}}),
    ("output.decision == 'retry'", {"verdict": "pass", "decision": "retry"}),
    ("text contains 'FAIL'", {"verdict": "pass", "note": "FAIL: flaky"}),
    (None, {"verdict": "pass", "check": {"verdict": "pass", "detail": {"passed": True}}, "decision": "advance"}),
])
def test_r5_restored_evaluator_checks_every_condition(monkeypatch, tmp_path, second, payload):
    """재개로 복원된 평가자도 첫 조건 간선만이 아니라 모든 판정 간선을 다시 본다(두 번째 간선의 실패가 지나가지 않게)."""
    from types import SimpleNamespace

    from backend.executor.output_parser import ParsedOutput

    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    edges = [
        {"from": "coder", "to": "helper", "transfer": _RELAY},
        {"from": "helper", "to": "verifier", "transfer": _RELAY},
        {"from": "verifier", "to": "coder", "condition": "output.verdict == 'fail'", "max_iterations": 1,
         "transfer": _RELAY},
        {"from": "verifier", "to": "publish", "transfer": _RELAY},
    ]
    if second is not None:
        edges.append({"from": "verifier", "to": "helper", "condition": second, "max_iterations": 1,
                      "transfer": _RELAY})
    team = _r5_team("restored", [
        _r5_agent("coder", "CODER"),
        _r5_agent("helper", "HELPER"),
        _r5_agent("verifier", "VERIFIER", "structured_json", output_schema={"type": "object"},
                  task_kind="verification"),
        _r5_agent("publish", "PUBLISH"),
    ], edges)
    runner = TeamRunner(
        team, "Resume", registry_dir=reg, runs_root=runs, adapter_factory=lambda _m: None, models=_models(),
        mode="manual", workspace=tmp_path / "repo",
    )
    runner._baseline = SimpleNamespace(active_hash="h1", verified_baseline_hash="h1")
    runner._resume_skip = {"verifier"}
    text = json.dumps(payload)
    runner.outputs["verifier"] = ParsedOutput("structured_json", payload, True, text)
    ok, reason = runner._single_evaluator_passed("verifier", active_hash="h1")
    if second is None:
        assert (ok, reason) == (True, "")
    else:
        assert not ok
        assert "verifier" in reason


_R5_SKIPPED_TARGET_CASES = {
    "prose_fail": ("text not contains '<<PASS>>'", "FAIL: tests are broken", False),
    "prose_pass": ("text not contains '<<PASS>>'", "All criteria checked. <<PASS>>", True),
    "text_fail": ("text contains 'FAIL'", "FAIL: tests did not pass", False),
    "decision_retry": ("output.decision == 'retry'", {"decision": "retry"}, False),
    "decision_advance": ("output.decision == 'retry'", {"decision": "advance"}, True),
    "approved_false": ("output.approved == false", {"approved": False}, False),
    "approved_true": ("output.approved == false", {"approved": True}, True),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_R5_SKIPPED_TARGET_CASES))
async def test_r5_prose_and_decision_verdicts_settle_with_skipped_target(monkeypatch, tmp_path, case):
    """선언 없는 판정자의 산문 표지 · 집계 결정 · 승인 불리언도 재시도 대상이 분기로 생략되면 게시 전에 정산한다."""
    condition, output, passed = _R5_SKIPPED_TARGET_CASES[case]
    _, reg, runs = _setup_env(monkeypatch, tmp_path)
    team = _publishing_loop(condition)
    graph = team["graph"]
    verifier = graph["nodes"][1]
    verifier.pop("task_kind")
    if isinstance(output, str):
        verifier["output_contract"] = "prose"
        verifier.pop("output_schema", None)
    graph["nodes"].insert(0, _r5_agent("router", "ROUTER", "structured_json", output_schema={"route": "code|judge"}))
    graph["edges"][:0] = [
        {"from": "router", "to": "coder", "condition": "output.route == 'code'", "transfer": _RELAY},
        {"from": "router", "to": "verifier", "condition": "output.route == 'judge'", "transfer": _RELAY},
    ]

    def answer(node, _n):
        if node == "router":
            return json.dumps({"route": "judge"})
        if node == "verifier":
            return output if isinstance(output, str) else json.dumps(output)
        return None

    result, calls = await _r5_run(team, reg, runs, tmp_path / "repo", answer)
    assert "coder" in result["skipped_nodes"]
    if passed:
        assert calls == ["router", "verifier", "publish"]
        assert result["status"] == "completed"
        assert _verified(result)
    else:
        assert calls == ["router", "verifier"]
        assert result["status"] == "verification_failed"
        assert not _verified(result)


def _r5_approval_team(kind: str) -> dict[str, Any]:
    team = _team_with_loop()
    verifier = team["graph"]["nodes"][1]
    loop = team["graph"]["edges"][1]
    verifier.pop("task_kind")
    if kind == "approved_json":
        verifier["output_schema"] = {"type": "object", "properties": {"approved": {"type": "boolean"}}}
        loop["condition"] = "output.approved == false"
    else:
        verifier["output_contract"] = "prose"
        verifier.pop("output_schema")
        loop["condition"] = "text not contains 'LGTM'" if kind == "lgtm_text" else "text not contains '<<PASS>>'"
    return team


def _r5_approval_pass(kind: str) -> str:
    if kind == "approved_json":
        return json.dumps({"approved": True})
    return "LGTM" if kind == "lgtm_text" else "All criteria checked.\n<<PASS>>"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["approved_json", "lgtm_text", "del_prose"])
async def test_r5_approved_baseline_is_reverified_by_undeclared_judge(monkeypatch, tmp_path, kind):
    """선언 없는 판정자(승인 불리언 · LGTM · `<<PASS>>`)도 승인된 새 기준선을 다시 검증해 재개 실행을 끝낸다."""
    data_root, reg_dir, runs_dir = _setup_env(monkeypatch, tmp_path)
    ws = tmp_path / "repo"

    def handle_run1(node, _n, _prompt):
        if node == "coder":
            (ws / "tests" / "test_app.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            return "Updated test expectation."
        return _r5_approval_pass(kind)

    res1 = await TeamRunner(
        _r5_approval_team(kind), "Update add behavior", registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: _ScriptedAdapter(handle_run1), models=_models(), mode="manual", workspace=ws,
    ).run()
    assert res1["status"] == "verification_failed", _run_detail(res1)
    approval_id = res1["verification_baseline"]["pending_approval_id"]
    pending = vb.get_approval(approval_id, data_root=data_root)
    vb.decide(approval_id, binding=pending["binding"], session="browser-sess-1234", approve=True, data_root=data_root)
    adapter2 = _ScriptedAdapter(lambda node, _n, _p: _r5_approval_pass(kind) if node == "verifier" else "No-op")
    res2 = await TeamRunner(
        res1["structure"], res1["query"], registry_dir=reg_dir, runs_root=runs_dir,
        adapter_factory=lambda _m: adapter2, models=_models(), mode="manual", workspace=ws, resume_from=res1,
    ).run()
    assert res2["status"] == "completed", _run_detail(res2)
    assert res2["verification_baseline"]["status"] == "approved_adopted"
    assert _verified(res2)
    assert ("verifier", 1) in adapter2.calls
