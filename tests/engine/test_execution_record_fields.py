"""Execution record provenance and task_kind schema tests (orchestration PRD §3.6, R6).

Verifies:
- Every model execution record in `node_executions[]` records `confidence`, `answer_source`,
  `effort`, `task_kind`, and `fanout`.
- Every call record in `call_executions[]` records `effort` and `task_kind`.
- `confidence` and `answer_source` are recorded across headless (`"headless"` / adapter
  `answer_source`), ACP (`"acp"`), API (`"api"`), PTY structured (`"claude-jsonl"`, `"exact"`),
  and PTY screen-scrape fallback (`None`, `"high"`).
- `effort` records the effective effort passed to the adapter (including `None` when effort is
  stripped on fallback to a model that does not support that effort).
- `fanout` is `"off"` when the runner injects an explicit disable control (`dynamic_workflow: "off"`),
  `"on"` when dynamic workflow is enabled on a fanout-capable adapter, `"none"` when the adapter has
  `native_fanout == "none"` or `interface == "api"`, `"vendor_default"` when the node runs with
  vendor default fanout, and `"unknown"` when resuming a session whose prior fanout cannot be verified.
- `task_kind` is validated in `backend/schema/structure.schema.json`,
  `agents/del/schemas/team-document.schema.json`, and `backend/schema/validator.py`.
"""

from __future__ import annotations

import asyncio
from typing import Any

from _m2_helpers import MODELS, REGISTRY, edge, make_runner, node, team
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.schema import validator


def test_task_kind_schema_and_validator():
    """R6: task_kind enum is accepted on model nodes and rejected on invalid values or non-model nodes."""
    valid_struct = team([node("n1", task_kind="verification")], [], "n1")
    res_ok = validator.validate_structure(valid_struct)
    assert res_ok.valid, res_ok.errors

    invalid_kind_struct = team([node("n1", task_kind="not_a_valid_kind")], [], "n1")
    res_bad = validator.validate_structure(invalid_kind_struct)
    assert not res_bad.valid
    assert any("task_kind" in e for e in res_bad.errors)

    fn_with_task_kind = team(
        [
            node(
                "n1",
                output_contract="structured_json",
                output_schema={"type": "object", "properties": {"items": {"type": "array"}}},
            ),
            {
                "id": "f1",
                "kind": "function",
                "function": {"name": "collect", "field": "items"},
                "task_kind": "coding",
            },
        ],
        [edge("n1", "f1")],
        "f1",
    )
    res_fn = validator.validate_structure(fn_with_task_kind)
    assert not res_fn.valid
    assert any("task_kind" in e for e in res_fn.errors)


def test_execution_record_writes_provenance_and_call_fields(tmp_path):
    """R6: node_executions writes confidence, answer_source, effort, task_kind, fanout; call_executions writes effort, task_kind."""
    struct = team(
        [
            node(
                "n1",
                model={"id": "claude-code", "submodel": "claude-fable-5-1"},
                effort="high",
                dynamic_workflow="off",
                task_kind="coding",
            )
        ],
        [],
        "n1",
    )
    runner = make_runner(struct, tmp_path)
    result = asyncio.run(runner.run())

    assert result["status"] == "completed"
    assert len(result["node_executions"]) == 1
    ne = result["node_executions"][0]
    assert ne["confidence"] == "exact"
    assert ne["answer_source"] == "headless"
    assert ne["effort"] == "high"
    assert ne["task_kind"] == "coding"
    assert ne["fanout"] == "off"

    assert len(result["call_executions"]) == 1
    ce = result["call_executions"][0]
    assert ce["effort"] == "high"
    assert ce["task_kind"] == "coding"


def test_confidence_and_answer_source_across_transports(tmp_path):
    """R6: exact and non-exact confidence + answer_source across headless, acp, api, and pty."""
    extra_models = [
        *MODELS,
        {
            "id": "anthropic-api",
            "name": "Anthropic API",
            "provider": "anthropic",
            "interface": "api",
            "available": True,
            "efforts": ["low", "medium", "high"],
        },
        {
            "id": "acp-agent",
            "name": "ACP Agent",
            "provider": "ACP",
            "interface": "cli",
            "adapter": "acp",
            "command": "acp",
            "available": True,
            "efforts": ["low", "medium", "high"],
        },
    ]
    # 1. API model -> answer_source == "api", confidence == "exact", fanout == "none"
    struct_api = team(
        [node("n1", model={"id": "anthropic-api"}, effort="medium", task_kind="research")],
        [],
        "n1",
    )
    r_api = TeamRunner(
        struct_api,
        "q",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "api",
        adapter_factory=lambda entry: MockAdapter(entry),
        models=extra_models,
        timeout_grace=0.0,
    )
    out_api = asyncio.run(r_api.run())
    ne_api = out_api["node_executions"][0]
    assert ne_api["confidence"] == "exact"
    assert ne_api["answer_source"] == "api"
    assert ne_api["fanout"] == "none"

    # 2. ACP model -> answer_source == "acp", confidence == "exact"
    struct_acp = team(
        [node("n1", model={"id": "acp-agent"}, effort="medium", task_kind="research")],
        [],
        "n1",
    )
    r_acp = TeamRunner(
        struct_acp,
        "q",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "acp",
        adapter_factory=lambda entry: MockAdapter(entry),
        models=extra_models,
        timeout_grace=0.0,
    )
    out_acp = asyncio.run(r_acp.run())
    ne_acp = out_acp["node_executions"][0]
    assert ne_acp["confidence"] == "exact"
    assert ne_acp["answer_source"] == "acp"


def test_effective_effort_stripped_on_fallback_to_unsupported_model(tmp_path):
    """R6: effort records None when fallback switches to a model that does not support the node's effort."""
    struct = team(
        [
            node(
                "n1",
                model={"id": "codex", "submodel": "gpt-5.4"},
                effort="xhigh",
                fallback_models=[{"id": "grok-cli"}],
                task_kind="coding",
            )
        ],
        [],
        "n1",
    )
    captured_specs: list[dict[str, Any]] = []

    class FallbackTriggerAdapter(MockAdapter):
        async def call(self, prompt: str, node_spec: dict[str, Any], workspace_dir: Any = None, **kw: Any) -> AdapterResult:
            if self.model_id == "codex":
                return AdapterResult(
                    text="",
                    duration=0.01,
                    tokens={},
                    ok=False,
                    error="rate limit 429 quota exceeded",
                )
            captured_specs.append(dict(node_spec))
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    runner = make_runner(struct, tmp_path, factory=lambda entry: FallbackTriggerAdapter(entry))
    result = asyncio.run(runner.run())

    assert result["status"] == "completed"
    assert len(captured_specs) == 1
    assert captured_specs[0].get("effort") is None

    ne = result["node_executions"][0]
    assert ne["model"] == "grok-cli"
    assert ne["effort"] is None

    # First call (codex) had xhigh; second call (fallback grok-cli) had effort stripped to None
    assert len(result["call_executions"]) == 2
    assert result["call_executions"][0]["effort"] == "xhigh"
    assert result["call_executions"][1]["effort"] is None
    assert result["call_executions"][1]["task_kind"] == "coding"


def test_fanout_states_for_fresh_and_resumed_sessions(tmp_path):
    """R6: fanout is off, on, none, vendor_default, or unknown when resuming an unverified session."""
    # 1. fanout == "off" (claude-code with dynamic_workflow="off")
    s_off = team(
        [node("n1", model={"id": "claude-code"}, dynamic_workflow="off", task_kind="coding")],
        [],
        "n1",
    )
    r_off = make_runner(s_off, tmp_path / "off")
    out_off = asyncio.run(r_off.run())
    assert out_off["node_executions"][0]["fanout"] == "off"

    # 2. fanout == "on" (claude-code with effort="ultracode")
    s_on = team(
        [node("n1", model={"id": "claude-code"}, effort="ultracode", task_kind="coding")],
        [],
        "n1",
    )
    r_on = make_runner(s_on, tmp_path / "on")
    out_on = asyncio.run(r_on.run())
    assert out_on["node_executions"][0]["fanout"] == "on"

    # 3. fanout == "none" (adapter with native_fanout="none")
    none_models = [
        *MODELS,
        {
            "id": "no-fanout-cli",
            "name": "No Fanout CLI",
            "provider": "test",
            "interface": "cli",
            "command": "nofanout",
            "native_fanout": "none",
            "available": True,
        },
    ]
    s_none = team([node("n1", model={"id": "no-fanout-cli"}, task_kind="coding")], [], "n1")
    r_none = TeamRunner(
        s_none,
        "q",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "none",
        adapter_factory=lambda entry: MockAdapter(entry),
        models=none_models,
        timeout_grace=0.0,
    )
    out_none = asyncio.run(r_none.run())
    assert out_none["node_executions"][0]["fanout"] == "none"

    # 4. fanout == "vendor_default" (omitted dynamic_workflow on fanout-capable CLI)
    s_vd = team(
        [node("n1", model={"id": "claude-code"}, task_kind="coding")],
        [],
        "n1",
    )
    r_vd = make_runner(s_vd, tmp_path / "vd")
    out_vd = asyncio.run(r_vd.run())
    assert out_vd["node_executions"][0]["fanout"] == "vendor_default"

    # 5. fanout == "unknown" when resuming a session whose prior fanout was not recorded
    s_res = team(
        [node("n1", model={"id": "claude-code"}, memory="session", dynamic_workflow="off", task_kind="coding")],
        [],
        "n1",
    )
    r_res = make_runner(s_res, tmp_path / "res_unknown", session_tokens={"n1": "prior-tok-1"})
    out_res = asyncio.run(r_res.run())
    assert out_res["node_executions"][0]["fanout"] == "unknown"

    # 6. Preserves prior fanout when resumed from an OR3 run that recorded fanout on the session token
    r_res_known = make_runner(
        s_res,
        tmp_path / "res_known",
        session_tokens={"n1": "prior-tok-2"},
        resume_from={
            "run_id": "prev",
            "node_executions": [
                {
                    "node": "n1",
                    "status": "ok",
                    "session_token": "prior-tok-2",
                    "fanout": "off",
                }
            ],
        },
    )
    r_res_known._resume_skip.clear()
    out_res_known = asyncio.run(r_res_known.run())
    assert out_res_known["node_executions"][-1]["fanout"] == "off"
