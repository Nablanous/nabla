"""Account dependency discovery, explicit rebinding, orphan recovery, and no-auto-switch tests."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from backend import (
    account_dependencies,
    agent_bindings,
    agent_specs,
    chat_engine,
    chat_engines,
    filelock,
    roster,
    run_prep,
    storage,
)
from backend.automations import authoring as routine_authoring
from backend.automations import store as routine_store
from backend.tui import model as tui_model


def _write_json(path: Path, doc: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Isolated Nabla root with multiple accounts across Claude Code and Codex."""
    root = tmp_path / "root"
    reg = root / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "automations").mkdir(parents=True)
    (root / "structures").mkdir(parents=True)
    (root / "config" / "agent-accounts").mkdir(parents=True)
    (root / "config" / "agent-bindings").mkdir(parents=True)

    _write_json(reg / "models.json", [
        {
            "id": "claude-code",
            "name": "Claude Code",
            "interface": "cli",
            "cli_type": "claude",
            "command": "claude",
            "agentic": True,
            "available": True,
            "submodels": ["claude-sonnet-4-5"],
            "default_submodel": "claude-sonnet-4-5",
            "cli": {"args": ["-p", "{prompt}"], "output": "text"},
        },
        {
            "id": "codex",
            "name": "Codex",
            "interface": "cli",
            "cli_type": "codex",
            "command": "codex",
            "agentic": True,
            "available": True,
            "submodels": ["gpt-5.2-codex"],
            "default_submodel": "gpt-5.2-codex",
            "cli": {"args": ["exec", "{prompt}"], "output": "text"},
        },
        {
            "id": "kimi",
            "name": "Kimi Code",
            "interface": "cli",
            "cli_type": "kimi",
            "command": "kimi",
            "agentic": True,
            "available": True,
            "submodels": ["kimi-k2"],
            "default_submodel": "kimi-k2",
            "cli": {"args": ["-p", "{prompt}"], "output": "text"},
        },
    ])

    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "isolated"))
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(roster, "_ADOPT_SKIP", True, raising=False)
    # Keep real driver, Use-in-Chat switch, and model checks while avoiding real CLI subprocess probes.
    monkeypatch.setattr(chat_engines, "setup_refusal", lambda doc: None)

    work_dir = tmp_path / "claude-work-dir"
    personal_dir = tmp_path / "claude-personal-dir"
    off_dir = tmp_path / "claude-off-dir"
    for d in (work_dir, personal_dir, off_dir):
        d.mkdir(parents=True)

    from backend.accounts import store as accounts

    _write_json(root / "config" / "agent-accounts" / "claude-work.json", {
        "id": "claude-work",
        "name": "Claude Code · Work",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(work_dir)}},
        "account": {"vendor": "claude", "label": "Work", "config_dir": str(work_dir),
                    "credentials_ref": accounts.credential_ref("claude", str(work_dir))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(root / "config" / "agent-accounts" / "claude-personal.json", {
        "id": "claude-personal",
        "name": "Claude Code · Personal",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(personal_dir)}},
        "account": {"vendor": "claude", "label": "Personal", "config_dir": str(personal_dir),
                    "credentials_ref": accounts.credential_ref("claude", str(personal_dir))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(root / "config" / "agent-accounts" / "claude-off.json", {
        "id": "claude-off",
        "name": "Claude Code · Disabled",
        "runtime": "cli",
        "surface": "headless",
        "enabled": False,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(off_dir)}},
        "account": {"vendor": "claude", "label": "Disabled", "config_dir": str(off_dir),
                    "credentials_ref": accounts.credential_ref("claude", str(off_dir))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(reg / "roster" / "codex-main.json", {
        "id": "codex-main",
        "name": "Codex",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "codex"},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })

    # 1. Studio agent (schema 2) bound to claude-work with an existing billing declaration
    _write_json(reg / "roster" / "code-reviewer.json", {
        "schema": roster.SPEC_VERSION,
        "revision": 1,
        "id": "code-reviewer",
        "name": "Code Reviewer",
        "runtime": "cli",
        "engine": {"model_id": "claude-code"},
        "harness": {"base_layer": "clean"},
        "source": "user",
        "provenance": {"source": "form", "origin": roster.STUDIO_ORIGIN, "made_as": "custom"},
    })
    agent_bindings.write("code-reviewer", "claude-work", billing="subscription")

    # 2. Specialized v1 Chat agent bound via engine-agents.json
    _write_json(reg / "roster" / "chat-helper.json", {
        "id": "chat-helper",
        "name": "Chat Helper",
        "runtime": "cli",
        "harness_mode": "inherit",
        "engine": {"model_id": "claude-code"},
        "source": "user",
        "provenance": {"source": "form", "made_as": "custom"},
    })
    chat_engine.write_setting("chat-helper", enabled=True, delegatable=False, base_agent="claude-work")

    # 3. Team with two direct nodes and a worker pool referencing claude-work
    _write_json(root / "structures" / "release-team.json", {
        "meta": {"id": "release-team", "name": "Release Team", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {
                    "id": "lead",
                    "kind": "agent",
                    "agent_ref": "claude-work",
                    "model": {"id": "claude-code", "submodel": "claude-sonnet-4-5"},
                    "role": {"title": "Release lead"},
                    "role_prompt": "Coordinate the release.",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"tasks": {"type": "array", "items": {"type": "string"}}}},
                },
                {
                    "id": "worker",
                    "kind": "agent",
                    "agent_ref": "claude-work",
                    "is_template": True,
                    "pool": ["claude-work", "codex-main"],
                    "role": {"title": "QA worker"},
                    "role_prompt": "Verify the release.",
                },
            ],
            "edges": [{"from": "lead", "to": "worker", "transfer": {"mode": "relay"}, "spawn": {"from_field": "tasks"}}],
            "final_output": "worker",
        },
        "policy": {"max_total_calls": 10},
    })

    # 4. Routine owned by claude-work
    _write_json(reg / "automations" / "daily-triage.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "daily-triage",
        "name": "Daily Triage",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "claude-work"},
        "trigger": {"kind": "schedule", "cron": "0 9 * * 1-5", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Review open pull requests and summarize blockers."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 10, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })

    # 5. Chat default pointing at claude-work
    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "claude-work"}})

    return root


def test_discover_all_account_dependencies_without_mutating_state(world):
    before_binding = agent_bindings.get("code-reviewer")
    before_team = storage.get_structure("release-team")
    before_routine = routine_store.definition("daily-triage")
    before_settings = storage.app_settings()["chat_defaults"]

    report = account_dependencies.inspect_account("claude-work")

    assert report["account"]["id"] == "claude-work"
    assert report["account"]["exists"] is True
    assert report["total"] == 7
    assert report["counts"] == {
        "studio_agents": 2,
        "teams": 3,
        "routines": 1,
        "chat_defaults": 1,
    }

    by_ref = {item["ref_id"]: item for item in report["dependencies"]}
    assert set(by_ref) == {
        "studio_agent:code-reviewer",
        "chat_agent:chat-helper",
        "team_node:release-team:lead",
        "team_node:release-team:worker",
        "team_pool:release-team:worker:claude-work",
        "routine:daily-triage",
        "chat_default:agent",
    }

    # Replacement candidates exclude the source account and disabled accounts.
    rep_ids = [r["id"] for r in report["replacement_accounts"]]
    assert rep_ids == ["claude-personal", "codex-main"]
    assert "claude-work" not in rep_ids
    assert "claude-off" not in rep_ids

    # A Studio agent stays on its harness. A Chat agent can also move to another company, and the row says what it runs there.
    assert by_ref["studio_agent:code-reviewer"]["compatible_account_ids"] == ["claude-personal"]
    assert by_ref["chat_agent:chat-helper"]["compatible_account_ids"] == ["claude-personal", "codex-main"]
    assert by_ref["chat_agent:chat-helper"]["moves"] == {"codex-main": {"model": None, "label": None, "effort": None}}

    # Team nodes & Chat default accept both compatible enabled accounts.
    assert by_ref["team_node:release-team:lead"]["compatible_account_ids"] == ["claude-personal", "codex-main"]
    assert by_ref["chat_default:agent"]["compatible_account_ids"] == ["claude-personal", "codex-main"]

    # Inspection must not mutate any files (no-auto-switch).
    assert agent_bindings.get("code-reviewer") == before_binding
    assert storage.get_structure("release-team") == before_team
    assert routine_store.definition("daily-triage") == before_routine
    assert storage.app_settings()["chat_defaults"] == before_settings


def test_rebind_per_item_and_apply_across_all_dependency_types(world):
    result = account_dependencies.apply_rebind(
        [
            {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "team_node:release-team:lead", "action": "rebind", "target_account_id": "codex-main"},
            {"ref_id": "team_node:release-team:worker", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "team_pool:release-team:worker:claude-work", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "codex-main"},
        ],
        source_account_id="claude-work",
    )

    assert result["rebound_count"] == 7
    assert result["left_unbound_count"] == 0

    binding = agent_bindings.get("code-reviewer")
    assert binding == {"agent": "code-reviewer", "base_agent": "claude-personal", "billing": "subscription"}
    assert chat_engine.read_settings()["chat-helper"]["base_agent"] == "claude-personal"

    team = storage.get_structure("release-team")
    nodes = {n["id"]: n for n in team["graph"]["nodes"]}
    assert nodes["lead"]["agent_ref"] == "codex-main"
    assert "model" not in nodes["lead"]
    assert nodes["worker"]["agent_ref"] == "claude-personal"
    assert nodes["worker"]["pool"] == ["claude-personal", "codex-main"]

    routine = routine_store.definition("daily-triage")
    assert routine["owner"] == {"agent_id": "claude-personal"}
    assert routine["enabled"] is True

    assert storage.app_settings()["chat_defaults"]["mode"] == "agent"
    assert storage.app_settings()["chat_defaults"]["agent"] == "codex-main"

    assert account_dependencies.inspect_account("claude-work")["total"] == 0
    roster.delete_agent("claude-work")
    assert account_dependencies.inspect_orphans()["total"] == 0

    prep = run_prep.prepare_structure(storage.get_structure("release-team"))
    assert prep.ok, prep.errors


def test_leave_unbound_specialized_chat_agent_refuses_runtime_and_stays_orphaned(world):
    """P1-1: leaving a v1 specialized Chat agent unbound must never run on default CLI profile."""
    result = account_dependencies.apply_rebind(
        [
            {"ref_id": "studio_agent:code-reviewer", "action": "leave_unbound"},
            {"ref_id": "chat_agent:chat-helper", "action": "leave_unbound"},
        ],
        source_account_id="claude-work",
    )
    assert result["rebound_count"] == 0
    assert result["left_unbound_count"] == 2

    # Studio agent is cleanly unbound and refused at runtime.
    assert agent_bindings.get("code-reviewer") is None
    assert agent_specs.run_refusal(roster.get_agent("code-reviewer")) is not None

    # v1 specialized Chat agent is explicitly marked unbound and NEVER falls back to doc/default CLI profile.
    setting = chat_engine.read_settings()["chat-helper"]
    assert "base_agent" not in setting
    assert setting.get("base_agent_unbound") is True

    base, refusal = chat_engine._base_of(roster.get_agent("chat-helper"), setting)
    assert base is None
    assert refusal is not None and refusal["code"] == "unsupported_base"

    engine_item = next(item for item in chat_engine.engine_agents() if item.agent_id == "chat-helper")
    assert engine_item.refusal is not None and engine_item.refusal["code"] == "unsupported_base"
    assert engine_item.summary["homePath"] is None

    # Must remain discoverable in orphan inspection until explicitly rebound.
    orphans = {item["ref_id"]: item for item in account_dependencies.inspect_orphans()["dependencies"]}
    assert "chat_agent:chat-helper" in orphans
    assert orphans["chat_agent:chat-helper"]["status"] == "unbound"
    assert orphans["chat_agent:chat-helper"]["can_unbind"] is False
    assert "studio_agent:code-reviewer" in orphans
    assert orphans["studio_agent:code-reviewer"]["status"] == "unbound"

    # Rebinding explicitly clears base_agent_unbound and restores runtime resolution.
    account_dependencies.apply_rebind([
        {
            "ref_id": "chat_agent:chat-helper",
            "action": "rebind",
            "target_account_id": "claude-personal",
            "expected_account_id": None,
            "expected_status": "unbound",
        },
    ])
    rebound_setting = chat_engine.read_settings()["chat-helper"]
    assert rebound_setting["base_agent"] == "claude-personal"
    assert "base_agent_unbound" not in rebound_setting
    base_after, refusal_after = chat_engine._base_of(roster.get_agent("chat-helper"), rebound_setting)
    assert refusal_after is None
    assert base_after is not None and base_after["id"] == "claude-personal"


def test_leave_unbound_chat_default_never_falls_back_in_tui_startup(world):
    """P1-2: leaving Chat default unbound must keep TUI target unselected (None), never picking another agent."""
    result = account_dependencies.apply_rebind(
        [{"ref_id": "chat_default:agent", "action": "leave_unbound"}],
        source_account_id="claude-work",
    )
    assert result["left_unbound_count"] == 1

    cd = storage.app_settings()["chat_defaults"]
    assert cd["mode"] == "agent"
    assert cd["agent"] is None

    # Runtime startup selection in TUI must return None even when recent state, Del, and live agents exist.
    agents = [
        tui_model.Target(kind=tui_model.AGENT, id="del", name="Del", detail="", available=True, platform=True),
        tui_model.Target(kind=tui_model.AGENT, id="claude-personal", name="Claude Code · Personal", detail="", available=True),
        tui_model.Target(kind=tui_model.AGENT, id="codex-main", name="Codex", detail="", available=True),
    ]
    state = tui_model.CliState(target={"kind": tui_model.AGENT, "id": "claude-personal"})
    chosen = tui_model.default_target(storage.app_settings(), state, agents, [])
    assert chosen is None

    # Remains discoverable as unbound in orphan inspector, with can_unbind=False (already unbound).
    orphans = {item["ref_id"]: item for item in account_dependencies.inspect_orphans()["dependencies"]}
    assert "chat_default:agent" in orphans
    assert orphans["chat_default:agent"]["status"] == "unbound"
    assert orphans["chat_default:agent"]["can_unbind"] is False

    # Rebinding explicitly restores TUI startup target to the user's chosen account.
    account_dependencies.apply_rebind([
        {
            "ref_id": "chat_default:agent",
            "action": "rebind",
            "target_account_id": "codex-main",
            "expected_account_id": None,
            "expected_status": "unbound",
        },
    ])
    chosen_after = tui_model.default_target(storage.app_settings(), state, agents, [])
    assert chosen_after is not None and chosen_after.id == "codex-main"


def test_rebind_rejects_leave_unbound_for_non_unbindable_items(world):
    """P2-6: leave_unbound must be rejected for teams, routines, and already-unbound items."""
    for ref_id in (
        "team_node:release-team:lead",
        "team_pool:release-team:worker:claude-work",
        "routine:daily-triage",
    ):
        with pytest.raises(account_dependencies.RebindError):
            account_dependencies.apply_rebind(
                [{"ref_id": ref_id, "action": "leave_unbound"}],
                source_account_id="claude-work",
            )

    # Unbind studio agent once, then attempting leave_unbound again must fail (no fake success).
    account_dependencies.apply_rebind(
        [{"ref_id": "studio_agent:code-reviewer", "action": "leave_unbound"}],
        source_account_id="claude-work",
    )
    with pytest.raises(account_dependencies.RebindError):
        account_dependencies.apply_rebind([
            {
                "ref_id": "studio_agent:code-reviewer",
                "action": "leave_unbound",
                "expected_account_id": None,
                "expected_status": "unbound",
            },
        ])


def test_rebind_batch_is_atomic_when_routine_is_running(world):
    """P1-3: if a routine in the batch is currently running, ZERO items in the batch are modified."""
    lock_path = routine_store.path("state", "daily-triage", "run.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(lock_path, timeout=1):
        with pytest.raises(account_dependencies.RebindConflictError, match="routine run to finish"):
            account_dependencies.apply_rebind(
                [
                    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-personal"},
                    {"ref_id": "team_node:release-team:lead", "action": "rebind", "target_account_id": "codex-main"},
                    {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
                    {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
                ],
                source_account_id="claude-work",
            )

    # Nothing was half-applied.
    assert agent_bindings.get("code-reviewer")["base_agent"] == "claude-work"
    nodes = {n["id"]: n for n in storage.get_structure("release-team")["graph"]["nodes"]}
    assert nodes["lead"]["agent_ref"] == "claude-work"
    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-work"
    assert routine_store.definition("daily-triage")["owner"] == {"agent_id": "claude-work"}


def test_rebind_batch_rolls_back_all_writes_on_mid_batch_failure(world, monkeypatch):
    """P1-3: if a write fails partway through committing, every prior write in the batch is rolled back."""
    def _boom(*args, **kwargs):
        raise OSError("simulated disk write failure")

    monkeypatch.setattr(routine_authoring, "_commit_update", _boom)

    with pytest.raises(OSError, match="simulated disk write failure"):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "team_node:release-team:lead", "action": "rebind", "target_account_id": "codex-main"},
                {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
            ],
            source_account_id="claude-work",
        )

    # Every earlier write was rolled back cleanly.
    assert agent_bindings.get("code-reviewer")["base_agent"] == "claude-work"
    assert chat_engine.read_settings()["chat-helper"]["base_agent"] == "claude-work"
    nodes = {n["id"]: n for n in storage.get_structure("release-team")["graph"]["nodes"]}
    assert nodes["lead"]["agent_ref"] == "claude-work"
    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-work"
    assert routine_store.definition("daily-triage")["owner"] == {"agent_id": "claude-work"}


def test_rebind_rejects_stale_or_concurrently_changed_assignment(world):
    """P1-4: if an item changed after inspection, rebind refuses with conflict and never overwrites."""
    # Simulate another window rebinding code-reviewer from claude-work to claude-personal.
    agent_bindings.write("code-reviewer", "claude-personal")

    # Add a third Claude account to try overwriting with.
    from backend.accounts import store as accounts
    third_dir = world.parent / "claude-third-dir"
    third_dir.mkdir(parents=True)
    _write_json(world / "config" / "agent-accounts" / "claude-third.json", {
        "id": "claude-third",
        "name": "Claude Code · Team",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(third_dir)}},
        "account": {"vendor": "claude", "label": "Team", "config_dir": str(third_dir),
                    "credentials_ref": accounts.credential_ref("claude", str(third_dir))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })

    # Stale submission expecting code-reviewer to still be on claude-work must fail with 409 conflict.
    with pytest.raises(account_dependencies.RebindConflictError):
        account_dependencies.apply_rebind(
            [
                {
                    "ref_id": "studio_agent:code-reviewer",
                    "action": "rebind",
                    "target_account_id": "claude-third",
                    "expected_account_id": "claude-work",
                    "expected_status": "bound",
                },
                {
                    "ref_id": "chat_default:agent",
                    "action": "rebind",
                    "target_account_id": "claude-third",
                    "expected_account_id": "claude-work",
                    "expected_status": "bound",
                },
            ],
            source_account_id="claude-work",
        )

    # Neither the concurrently updated item nor the other item in the batch was overwritten.
    assert agent_bindings.get("code-reviewer")["base_agent"] == "claude-personal"
    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-work"


def test_discovers_internal_nested_teams_and_indirect_dependents(world):
    """P2-7 & P2-8: internal/nested teams are discovered directly, and indirect dependents are shown separately."""
    # Internal nested team directly using claude-work
    _write_json(world / "structures" / "inner-helper.json", {
        "meta": {"id": "inner-helper", "name": "Inner Helper", "group": "Internal", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {
                    "id": "step",
                    "kind": "agent",
                    "agent_ref": "claude-work",
                    "role": {"title": "Internal worker"},
                    "role_prompt": "Help internally.",
                },
            ],
            "edges": [],
            "final_output": "step",
        },
        "policy": {"max_total_calls": 5},
    })
    # Outer team nesting inner-helper AND referencing Studio agent code-reviewer
    _write_json(world / "structures" / "outer-flow.json", {
        "meta": {"id": "outer-flow", "name": "Outer Flow", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {
                    "id": "review",
                    "kind": "agent",
                    "agent_ref": "code-reviewer",
                    "role": {"title": "Reviewer"},
                    "role_prompt": "Review changes.",
                },
                {
                    "id": "sub",
                    "kind": "org",
                    "org_ref": "inner-helper",
                    "role": {"title": "Nested stage"},
                },
            ],
            "edges": [{"from": "review", "to": "sub", "transfer": {"mode": "relay"}}],
            "final_output": "sub",
        },
        "policy": {"max_total_calls": 10},
    })
    # Routine using Studio agent code-reviewer (indirectly dependent on claude-work)
    _write_json(world / "registry" / "automations" / "review-routine.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "review-routine",
        "name": "Nightly Code Review",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "code-reviewer"},
        "trigger": {"kind": "schedule", "cron": "0 2 * * *", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Review commits."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 5, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })

    report = account_dependencies.inspect_account("claude-work")
    direct_refs = {d["ref_id"]: d for d in report["dependencies"]}
    indirect_refs = {d["ref_id"]: d for d in report["indirect_dependencies"]}

    # P2-7: internal team is discovered as a direct rebindable dependency
    assert "team_node:inner-helper:step" in direct_refs
    assert "Nested team" in direct_refs["team_node:inner-helper:step"]["context"]

    # P2-8: team and routine using Studio agent code-reviewer, plus outer team nesting inner-helper, are separated as indirect
    assert "indirect:team_node:outer-flow:review:code-reviewer" in indirect_refs
    assert indirect_refs["indirect:team_node:outer-flow:review:code-reviewer"]["via_name"] == "Code Reviewer"
    assert "indirect:nested_team:outer-flow:sub:inner-helper" in indirect_refs
    assert "indirect:routine:review-routine" in indirect_refs
    assert indirect_refs["indirect:routine:review-routine"]["via_name"] == "Code Reviewer"

    # Rebinding the internal team works cleanly
    res = account_dependencies.apply_rebind(
        [{"ref_id": "team_node:inner-helper:step", "action": "rebind", "target_account_id": "claude-personal"}],
        source_account_id="claude-work",
    )
    assert res["rebound_count"] == 1
    assert storage.get_structure("inner-helper")["graph"]["nodes"][0]["agent_ref"] == "claude-personal"


def test_chat_default_only_offers_and_accepts_chat_usable_accounts(world):
    """P2-9: Chat default must exclude accounts with Use in Chat off or without a Chat driver."""
    # Add a teams-only CLI (Kimi) that has no Chat engine driver.
    _write_json(world / "registry" / "roster" / "kimi-main.json", {
        "id": "kimi-main",
        "name": "Kimi Code",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "kimi"},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    # Turn Use in Chat OFF for codex-main.
    chat_engines.apply_account_switches({"codex": False})

    report = account_dependencies.inspect_account("claude-work")
    by_ref = {d["ref_id"]: d for d in report["dependencies"]}
    chat_compat = by_ref["chat_default:agent"]["compatible_account_ids"]
    assert chat_compat == ["claude-personal"]
    assert "codex-main" not in chat_compat
    assert "kimi-main" not in chat_compat

    # Backend also rejects trying to rebind chat_default to either non-Chat-usable account.
    for bad_target in ("codex-main", "kimi-main"):
        with pytest.raises(account_dependencies.RebindError):
            account_dependencies.apply_rebind(
                [{"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": bad_target}],
                source_account_id="claude-work",
            )


def test_duplicate_replacement_account_names_are_disambiguated_without_technical_text(world):
    """P2-10: accounts whose display names would collide must get unique, non-technical names."""
    from backend.accounts import store as accounts

    dir1 = world.parent / "claude-email-1"
    dir2 = world.parent / "claude-email-2"
    dir1.mkdir()
    dir2.mkdir()
    # Primary default account + two email-labeled accounts (emails must be stripped, leaving collisions).
    _write_json(world / "registry" / "roster" / "claude-default.json", {
        "id": "claude-default",
        "name": "Claude Code",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code"},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(world / "config" / "agent-accounts" / "claude-e1.json", {
        "id": "claude-e1",
        "name": "alice@example.com",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(dir1)}},
        "account": {"vendor": "claude", "label": "alice@example.com", "config_dir": str(dir1),
                    "credentials_ref": accounts.credential_ref("claude", str(dir1))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(world / "config" / "agent-accounts" / "claude-e2.json", {
        "id": "claude-e2",
        "name": "bob@example.com",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(dir2)}},
        "account": {"vendor": "claude", "label": "bob@example.com", "config_dir": str(dir2),
                    "credentials_ref": accounts.credential_ref("claude", str(dir2))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })

    report = account_dependencies.inspect_account("claude-work")
    names = [r["name"] for r in report["replacement_accounts"]]
    # Strictly unique display names, zero emails, zero raw IDs
    assert len(names) == len(set(names))
    for name in names:
        assert "@" not in name
        assert "claude-e1" not in name and "claude-e2" not in name and "claude-default" not in name


def test_a_routine_in_chat_moves_only_to_an_account_that_has_its_model(world):
    """보고서를 내는 Routine 은 읽기 전용을 거는 계정이면 되지만, Chat 에서 도는 것은 고른 모델이 그 계정에 있어야 한다(D823)."""
    path = world / "registry" / "automations" / "daily-triage.json"
    report = json.loads(path.read_text(encoding="utf-8"))

    def compatible():
        [row] = [each for each in account_dependencies.inspect_account("claude-work")["dependencies"] if each["kind"] == "routine"]
        return row["compatible_account_ids"]

    assert compatible() == ["claude-personal", "codex-main"]
    chat = {"permission": "edits", "conversation": "new", "worktree": False}
    _write_json(path, {**report, "schema": 2, "chat": chat, "limits": {"daily_runs": 10, "runtime_seconds": 3600}})
    assert compatible() == ["claude-personal", "codex-main"]
    chat["model"] = "claude-sonnet-4-5"
    _write_json(path, {**report, "schema": 2, "chat": chat, "limits": {"daily_runs": 10, "runtime_seconds": 3600}})
    assert compatible() == ["claude-personal"]

    def move(target):
        return account_dependencies.apply_rebind([{"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": target,
                                                   "expected_account_id": "claude-work"}], source_account_id="claude-work")

    with pytest.raises(account_dependencies.RebindError, match="cannot run this routine"):
        move("codex-main")
    move("claude-personal")
    moved = routine_store.definition("daily-triage")
    assert (moved["owner"], moved["chat"], moved["schema"], moved["enabled"]) == ({"agent_id": "claude-personal"}, chat, 2, True)


def test_a_screen_without_orphans_never_measures_the_accounts(world, monkeypatch):
    """고아가 없는 보통의 화면은 대신 쓸 계정을 재지 않는다 - 그 판정(로그인 · 계정 고유성)이 이 읽기 시간의 거의 전부였다."""
    measured = []
    monkeypatch.setattr(account_dependencies, "_chat_usable_ids", lambda agents: measured.append("chat") or {"claude-personal"})
    monkeypatch.setattr(account_dependencies, "_routine_accepts", lambda cand: measured.append("routine") or True)
    assert account_dependencies.inspect_orphans()["total"] == 0
    assert measured == []
    (world / "config" / "agent-accounts" / "claude-work.json").unlink()
    kinds = {item["kind"]: item for item in account_dependencies.inspect_orphans()["dependencies"]}
    assert {"routine", "chat_default", "team_node", "team_pool"} <= set(kinds)
    assert set(measured) == {"chat", "routine"} and measured.count("chat") == 1
    assert kinds["chat_default"]["compatible_account_ids"] == ["claude-personal"]


def test_orphan_discovery_and_partial_then_full_recovery_for_earlier_deletion(world):
    roster.delete_agent("claude-work")

    orphans = account_dependencies.inspect_orphans()
    by_ref = {item["ref_id"]: item for item in orphans["dependencies"]}
    assert set(by_ref) == {
        "studio_agent:code-reviewer",
        "chat_agent:chat-helper",
        "team_node:release-team:lead",
        "team_node:release-team:worker",
        "team_pool:release-team:worker:claude-work",
        "routine:daily-triage",
        "chat_default:agent",
    }
    assert by_ref["chat_default:agent"]["status"] == "unbound"
    assert by_ref["chat_default:agent"]["can_unbind"] is False
    assert by_ref["studio_agent:code-reviewer"]["status"] == "missing_account"

    partial = account_dependencies.apply_rebind([
        {
            "ref_id": "studio_agent:code-reviewer",
            "action": "rebind",
            "target_account_id": "claude-personal",
            "expected_account_id": "claude-work",
        },
        {
            "ref_id": "team_node:release-team:lead",
            "action": "rebind",
            "target_account_id": "claude-personal",
            "expected_account_id": "claude-work",
        },
    ])
    assert partial["rebound_count"] == 2

    remaining = {item["ref_id"] for item in account_dependencies.inspect_orphans()["dependencies"]}
    assert remaining == {
        "chat_agent:chat-helper",
        "team_node:release-team:worker",
        "team_pool:release-team:worker:claude-work",
        "routine:daily-triage",
        "chat_default:agent",
    }

    account_dependencies.apply_rebind([
        {"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal", "expected_account_id": "claude-work"},
        {"ref_id": "team_node:release-team:worker", "action": "rebind", "target_account_id": "claude-personal", "expected_account_id": "claude-work"},
        {"ref_id": "team_pool:release-team:worker:claude-work", "action": "rebind", "target_account_id": "claude-personal", "expected_account_id": "claude-work"},
        {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal", "expected_account_id": "claude-work"},
        {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal", "expected_account_id": None},
    ])
    assert account_dependencies.inspect_orphans()["total"] == 0
    assert run_prep.prepare_structure(storage.get_structure("release-team")).ok


@pytest.mark.parametrize("bad_decision", [
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind"},
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": None},
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": ""},
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-work"},
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "codex-main"},
    {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-off"},
    {"ref_id": "studio_agent:code-reviewer", "action": "auto"},
    {"ref_id": "studio_agent:code-reviewer", "action": "leave_unbound", "target_account_id": "claude-personal"},
])
def test_no_auto_switch_rejects_implicit_or_incompatible_rebind_atomically(world, bad_decision):
    with pytest.raises(account_dependencies.RebindError):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
                bad_decision,
            ],
            source_account_id="claude-work",
        )

    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-work"
    assert agent_bindings.get("code-reviewer")["base_agent"] == "claude-work"


def test_studio_agent_unbind_rollback_restores_billing_declaration(world, monkeypatch):
    """P1-1 (re-review): rolling back an unbound Studio agent must restore its original billing declaration."""
    assert agent_bindings.get("code-reviewer") == {
        "agent": "code-reviewer",
        "base_agent": "claude-work",
        "billing": "subscription",
    }

    def _fail_commit(*args, **kwargs):
        raise OSError("simulated failure after studio unbind")

    monkeypatch.setattr(routine_authoring, "_commit_update", _fail_commit)

    with pytest.raises(OSError, match="simulated failure after studio unbind"):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "studio_agent:code-reviewer", "action": "leave_unbound"},
                {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
            ],
            source_account_id="claude-work",
        )

    assert agent_bindings.get("code-reviewer") == {
        "agent": "code-reviewer",
        "base_agent": "claude-work",
        "billing": "subscription",
    }


def test_routine_rollback_leaves_no_definition_or_event_history_on_post_write_error(world, monkeypatch):
    """P1-2 (re-review): routine rollback restores definition, state, and events.json even on post-write exceptions."""
    # Seed a second routine so we can test both post-write exception inside _commit_update and multi-routine rollback.
    _write_json(world / "registry" / "automations" / "second-triage.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "second-triage",
        "name": "Second Triage",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "claude-work"},
        "trigger": {"kind": "schedule", "cron": "0 10 * * 1-5", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Summarize nightly issues."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 10, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })
    events_first = routine_store.path("state", "daily-triage", "events.json")
    events_second = routine_store.path("state", "second-triage", "events.json")
    routine_store.event("daily-triage", "2026-01-01T00:00:00+00:00", "automation.created")
    initial_first_events = events_first.read_bytes()
    assert not events_second.exists()

    real_commit = routine_authoring._commit_update
    calls = {"n": 0}

    def _commit_then_fail_on_second(ident, doc, current, *, by, now, **kwargs):
        calls["n"] += 1
        result = real_commit(ident, doc, current, by=by, now=now, **kwargs)
        if calls["n"] == 2:
            # Failure AFTER second-triage wrote BOTH its definition AND its automation.changed event.
            raise RuntimeError("simulated post-write error")
        return result

    monkeypatch.setattr(routine_authoring, "_commit_update", _commit_then_fail_on_second)

    with pytest.raises(RuntimeError, match="simulated post-write error"):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "routine:second-triage", "action": "rebind", "target_account_id": "claude-personal"},
            ],
            source_account_id="claude-work",
        )

    assert routine_store.definition("daily-triage")["owner"] == {"agent_id": "claude-work"}
    assert routine_store.definition("second-triage")["owner"] == {"agent_id": "claude-work"}
    assert events_first.read_bytes() == initial_first_events
    assert not events_second.exists()


def test_chat_default_rebind_serializes_with_concurrent_settings_writer(world, monkeypatch):
    """P1-3 (re-review): chat_default check and write share storage._SETTINGS_LOCK with save_app_settings."""
    import threading

    writer_started = threading.Event()
    writer_finished = threading.Event()
    writer_ran_during_rebind = {"value": False}

    def _concurrent_settings_writer():
        writer_started.set()
        storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "codex-main"}})
        writer_finished.set()

    real_write = agent_bindings.write
    thread_ref: dict[str, threading.Thread] = {}

    def _spy_binding_write(aid, base_agent, *args, **kwargs):
        # Mid-rebind (after chat_default precondition passed, before chat_default write),
        # launch a concurrent save_app_settings call (same path as PUT /api/settings).
        t = threading.Thread(target=_concurrent_settings_writer)
        thread_ref["t"] = t
        t.start()
        assert writer_started.wait(timeout=2)
        # Because apply_rebind holds storage._SETTINGS_LOCK across Phase 1 + Phase 2,
        # the concurrent save_app_settings MUST stay blocked until apply_rebind completes.
        writer_ran_during_rebind["value"] = writer_finished.wait(timeout=0.15)
        return real_write(aid, base_agent, *args, **kwargs)

    monkeypatch.setattr(agent_bindings, "write", _spy_binding_write)

    res = account_dependencies.apply_rebind(
        [
            {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
        ],
        source_account_id="claude-work",
    )
    assert res["rebound_count"] == 2
    assert writer_ran_during_rebind["value"] is False
    thread_ref["t"].join(timeout=5)
    assert writer_finished.is_set()

    # And when save_app_settings already changed chat_defaults beforehand, rebind sees it under lock and raises 409.
    with pytest.raises(account_dependencies.RebindConflictError):
        account_dependencies.apply_rebind(
            [
                {
                    "ref_id": "chat_default:agent",
                    "action": "rebind",
                    "target_account_id": "claude-personal",
                    "expected_account_id": "claude-work",
                },
            ],
            source_account_id="claude-work",
        )
    assert storage.app_settings()["chat_defaults"]["agent"] == "codex-main"


def test_roster_delete_rollback_preserves_base_agent_unbound(world, monkeypatch):
    """P1-4 (re-review): failed delete_agent restore must preserve base_agent_unbound on v1 specialized Chat agents."""
    from backend import chat_yolo

    account_dependencies.apply_rebind(
        [{"ref_id": "chat_agent:chat-helper", "action": "leave_unbound"}],
        source_account_id="claude-work",
    )
    assert chat_engine.read_settings()["chat-helper"].get("base_agent_unbound") is True

    # Fail after chat_engine.forget_setting("chat-helper") has cleared the row so _restore_sidecars() must restore it.
    monkeypatch.setattr(chat_yolo, "forget", lambda _aid: (_ for _ in ()).throw(OSError("simulated yolo failure")))

    with pytest.raises(roster.AgentNotDeleted):
        roster.delete_agent("chat-helper")

    restored = chat_engine.read_settings().get("chat-helper")
    assert restored is not None
    assert restored.get("base_agent_unbound") is True
    assert "base_agent" not in restored

    # Must still refuse runtime fallback to default CLI profile and stay in orphan discovery.
    base, refusal = chat_engine._base_of(roster.get_agent("chat-helper"), restored)
    assert base is None
    assert refusal is not None and refusal["code"] == "unsupported_base"
    orphans = {item["ref_id"]: item for item in account_dependencies.inspect_orphans()["dependencies"]}
    assert "chat_agent:chat-helper" in orphans
    assert orphans["chat_agent:chat-helper"]["status"] == "unbound"


def test_indirect_dependents_include_chat_default_pointing_at_affected_specialized_agent(world):
    """P2-5 (re-review): Chat default targeting an affected Studio or specialized Chat agent appears as indirect."""
    # 1. Chat default points to Studio agent code-reviewer (which is bound to claude-work).
    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "code-reviewer"}})
    report = account_dependencies.inspect_account("claude-work")
    indirect = {d["ref_id"]: d for d in report["indirect_dependencies"]}
    assert "indirect:chat_default:code-reviewer" in indirect
    assert indirect["indirect:chat_default:code-reviewer"]["kind"] == "chat_default"
    assert indirect["indirect:chat_default:code-reviewer"]["via_name"] == "Code Reviewer"

    # 2. Chat default points to v1 specialized Chat agent chat-helper (bound to claude-work).
    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "chat-helper"}})
    report_v1 = account_dependencies.inspect_account("claude-work")
    indirect_v1 = {d["ref_id"]: d for d in report_v1["indirect_dependencies"]}
    assert "indirect:chat_default:chat-helper" in indirect_v1
    assert indirect_v1["indirect:chat_default:chat-helper"]["kind"] == "chat_default"
    assert indirect_v1["indirect:chat_default:chat-helper"]["via_name"] == "Chat Helper"

    # 3. Also surfaces in orphan inspection after claude-work is deleted.
    roster.delete_agent("claude-work")
    orphan_indirect = {d["ref_id"]: d for d in account_dependencies.inspect_orphans()["indirect_dependencies"]}
    assert "indirect:chat_default:chat-helper" in orphan_indirect


def test_routine_rollback_preserves_concurrent_alert_history_while_removing_own_entries(world, monkeypatch):
    """P1 (re-review #2): rolling back a routine must undo only this batch's automation.changed entry
    and preserve concurrently appended notification events (e.g. alert.sent)."""
    _write_json(world / "registry" / "automations" / "second-triage.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "second-triage",
        "name": "Second Triage",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "claude-work"},
        "trigger": {"kind": "schedule", "cron": "0 10 * * 1-5", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Summarize nightly issues."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 10, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })

    events_first = routine_store.path("state", "daily-triage", "events.json")
    events_second = routine_store.path("state", "second-triage", "events.json")
    routine_store.event("daily-triage", "2026-01-01T00:00:00+00:00", "automation.created")

    real_commit = routine_authoring._commit_update
    calls = {"n": 0}

    threads = []

    def start_alert(ident, at):
        started, finished = threading.Event(), threading.Event()
        def append():
            started.set()
            routine_store.event(ident, at, "alert.sent", channel="nabla")
            finished.set()
        thread = threading.Thread(target=append, daemon=True)
        threads.append((thread, finished))
        thread.start()
        assert started.wait(2)
        assert not finished.wait(0.1), "history writer escaped the batch lock"

    def _commit_with_concurrent_alert(ident, doc, current, *, by, now, **kwargs):
        calls["n"] += 1
        result = real_commit(ident, doc, current, by=by, now=now, **kwargs)
        if calls["n"] == 1:
            # Concurrent notification delivery appends alert.sent under events.lock after routine #1 committed.
            start_alert("daily-triage", "2026-01-01T00:01:00+00:00")
        else:
            # Concurrent notification delivery also appends alert.sent on routine #2 right before failure.
            start_alert("second-triage", "2026-01-01T00:01:01+00:00")
            raise RuntimeError("simulated post-write error with concurrent alert")
        return result

    monkeypatch.setattr(routine_authoring, "_commit_update", _commit_with_concurrent_alert)

    with pytest.raises(RuntimeError, match="simulated post-write error with concurrent alert"):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "routine:second-triage", "action": "rebind", "target_account_id": "claude-personal"},
            ],
            source_account_id="claude-work",
        )

    for thread, finished in threads:
        thread.join(3)
        assert finished.is_set()

    # Routine definitions are restored exactly to claude-work.
    assert routine_store.definition("daily-triage")["owner"] == {"agent_id": "claude-work"}
    assert routine_store.definition("second-triage")["owner"] == {"agent_id": "claude-work"}

    # Transaction's own automation.changed entries are gone, while concurrent alert.sent entries survive.
    first_events = routine_store.read(events_first, [])
    second_events = routine_store.read(events_second, [])
    assert first_events == [
        {"at": "2026-01-01T00:00:00+00:00", "event": "automation.created"},
        {"at": "2026-01-01T00:01:00+00:00", "event": "alert.sent", "channel": "nabla"},
    ]
    assert second_events == [
        {"at": "2026-01-01T00:01:01+00:00", "event": "alert.sent", "channel": "nabla"},
    ]


def test_routine_rollback_restores_cap_evicted_events_and_keeps_concurrent_alerts(world, monkeypatch):
    """P1-a (re-review #3): at the 1,000-entry events cap, rollback restores pre-existing entries
    pushed out by this transaction while preserving concurrently appended alert.sent entries."""
    _write_json(world / "registry" / "automations" / "second-triage.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "second-triage",
        "name": "Second Triage",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "claude-work"},
        "trigger": {"kind": "schedule", "cron": "0 10 * * 1-5", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Summarize nightly issues."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 10, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })

    events_first = routine_store.path("state", "daily-triage", "events.json")
    events_second = routine_store.path("state", "second-triage", "events.json")
    seed_first = [{"at": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00", "event": "seed", "seq": i} for i in range(1000)]
    seed_second = [{"at": f"2026-01-02T00:{i // 60:02d}:{i % 60:02d}+00:00", "event": "seed", "seq": i} for i in range(1000)]
    _write_json(events_first, seed_first)
    _write_json(events_second, seed_second)

    real_commit = routine_authoring._commit_update
    calls = {"n": 0}
    alert_ev = {"at": "2026-01-03T00:00:00+00:00", "event": "alert.sent", "channel": "nabla"}

    started, finished = threading.Event(), threading.Event()
    def append_alert():
        started.set()
        routine_store.event("daily-triage", alert_ev["at"], "alert.sent", channel="nabla")
        finished.set()
    alert_writer = threading.Thread(target=append_alert, daemon=True)

    def _commit_at_cap(ident, doc, current, *, by, now, **kwargs):
        calls["n"] += 1
        result = real_commit(ident, doc, current, by=by, now=now, **kwargs)
        if calls["n"] == 1:
            # Concurrent alert arrives after rebind event pushed seq 0 out (alert pushes seq 1 out).
            alert_writer.start()
            assert started.wait(2)
            assert not finished.wait(0.1)
        else:
            # No concurrent alert on second-triage; failure after rebind event pushed seq 0 out.
            raise RuntimeError("simulated cap rollback failure")
        return result

    monkeypatch.setattr(routine_authoring, "_commit_update", _commit_at_cap)

    with pytest.raises(RuntimeError, match="simulated cap rollback failure"):
        account_dependencies.apply_rebind(
            [
                {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
                {"ref_id": "routine:second-triage", "action": "rebind", "target_account_id": "claude-personal"},
            ],
            source_account_id="claude-work",
        )

    assert routine_store.definition("daily-triage")["owner"] == {"agent_id": "claude-work"}
    assert routine_store.definition("second-triage")["owner"] == {"agent_id": "claude-work"}

    alert_writer.join(3)
    assert finished.is_set()
    first_after = routine_store.read(events_first, [])
    second_after = routine_store.read(events_second, [])
    # daily-triage: seq 1 (evicted by the rebind event) is restored; concurrent alert survives; 1,000 entries total.
    assert len(first_after) == 1000
    assert first_after == [*seed_first[1:], alert_ev]
    # second-triage: all 1,000 original entries restored verbatim, including seq 0.
    assert len(second_after) == 1000
    assert second_after == seed_second


def test_unbound_specialized_agent_is_refused_in_team_and_solo_run_prep(world):
    """P1-b (re-review #3): leaving a v1 specialized agent unbound must refuse normal/team run preparation too."""
    account_dependencies.apply_rebind(
        [{"ref_id": "chat_agent:chat-helper", "action": "leave_unbound"}],
        source_account_id="claude-work",
    )

    doc = roster.get_agent("chat-helper")
    refusal = agent_specs.run_refusal(doc)
    assert refusal is not None and "Needs an account" in refusal

    # Direct node referencing the unbound specialized agent must fail run preparation.
    direct_team = {
        "meta": {"id": "solo-helper", "name": "Solo Helper", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "n1", "kind": "agent", "agent_ref": "chat-helper", "role_prompt": "Assist."},
            ],
            "edges": [],
            "final_output": "n1",
        },
        "policy": {"max_total_calls": 5},
    }
    prep_direct = run_prep.prepare_structure(direct_team)
    assert not prep_direct.ok
    assert any("Needs an account" in e for e in prep_direct.errors)

    # Worker pool containing the unbound specialized agent must also fail run preparation.
    pool_team = {
        "meta": {"id": "pool-helper", "name": "Pool Helper", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {
                    "id": "lead",
                    "kind": "agent",
                    "agent_ref": "claude-personal",
                    "role_prompt": "Split tasks.",
                    "output_contract": "structured_json",
                    "output_schema": {"type": "object", "properties": {"tasks": {"type": "array", "items": {"type": "string"}}}},
                },
                {
                    "id": "worker",
                    "kind": "agent",
                    "agent_ref": "claude-personal",
                    "is_template": True,
                    "pool": ["chat-helper", "claude-personal"],
                    "role_prompt": "Execute task.",
                },
            ],
            "edges": [{"from": "lead", "to": "worker", "transfer": {"mode": "relay"}, "spawn": {"from_field": "tasks"}}],
            "final_output": "worker",
        },
        "policy": {"max_total_calls": 5},
    }
    prep_pool = run_prep.prepare_structure(pool_team)
    assert not prep_pool.ok
    assert any("Needs an account" in e for e in prep_pool.errors)

    # Rebinding restores run preparation cleanly.
    account_dependencies.apply_rebind([
        {
            "ref_id": "chat_agent:chat-helper",
            "action": "rebind",
            "target_account_id": "claude-personal",
            "expected_account_id": None,
            "expected_status": "unbound",
        },
    ])
    assert agent_specs.run_refusal(roster.get_agent("chat-helper")) is None
    assert run_prep.prepare_structure(direct_team).ok
    assert run_prep.prepare_structure(pool_team).ok


def _single_for_binding(aid="chat-helper"):
    from backend.runs_api import _agent_solo_structure

    return _agent_solo_structure(aid, roster.get_agent(aid), transport="headless")


@pytest.mark.parametrize("path", ["solo", "nested", "routine", "resume", "studio"])
def test_rebound_specialized_account_reaches_actual_headless_adapter(world, monkeypatch, path):
    """Use a real runner/session, replacing only the external CLI call with an observing adapter."""
    import asyncio
    from backend.automations.scheduler import _agent_structure
    from backend.executor.adapters.mock import MockAdapter
    from backend.executor.team_runner import TeamRunner

    monkeypatch.setenv("NABLA_MOCK", "1")
    aid = "code-reviewer" if path == "studio" else "chat-helper"
    # Studio's external capability gate is unrelated to this account-routing test.
    if path == "studio":
        monkeypatch.setattr(agent_specs, "gate_refusals", lambda *a, **kw: [])
    struct = _single_for_binding(aid)
    if path == "nested":
        struct["meta"]["id"] = "inner-helper"
        _write_json(world / "structures" / "inner-helper.json", struct)
        struct = {"meta": {"id": "outer-helper", "name": "Outer", "status": "draft"},
                  "graph": {"nodes": [{"id": "nested", "kind": "org", "org_ref": "inner-helper"}],
                            "edges": [], "final_output": "nested"}, "policy": {"max_total_calls": 5}}
    elif path == "routine":
        struct = _agent_structure("daily-triage", {**routine_store.definition("daily-triage"),
                                  "owner": {"agent_id": aid}}, {"max_calls": 1, "runtime_seconds": 30})
    prior = run_prep.prepare_structure(struct)
    assert prior.ok, prior.errors
    ref = f"studio_agent:{aid}" if path == "studio" else f"chat_agent:{aid}"
    result = account_dependencies.apply_rebind(
        [{"ref_id": ref, "action": "rebind", "target_account_id": "claude-personal"}],
        source_account_id="claude-work",
    )
    assert result["rebound_count"] == 1
    prepared = run_prep.prepare_structure(prior.structure if path == "resume" else struct, snapshot=path == "resume")
    assert prepared.ok, prepared.errors
    calls = []

    class ObservedAdapter(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kwargs):
            calls.append(node_spec["_account"]["config_dir"])
            return await super().call(prompt, node_spec, workspace_dir, **kwargs)

    def factory(entry):
        return ObservedAdapter(entry, scripted={"agent": [json.dumps({"report": {"title": "ok", "body": "ok", "links": []}, "state": {}})]})

    runner = TeamRunner(prepared.structure, "Test assignment", registry_dir=storage.registry_dir(),
                         runs_root=world / "runs", adapter_factory=factory, models=storage.list_models(),
                         resume_from={"run_id": "previous", "structure": prior.structure, "node_executions": []} if path == "resume" else None)
    outcome = asyncio.run(runner.run())
    assert outcome["status"] == "completed", outcome.get("error")
    assert calls == [str(world.parent / "claude-personal-dir")]


@pytest.mark.parametrize("aid,ref", [("chat-helper", "chat_agent:chat-helper"), ("code-reviewer", "studio_agent:code-reviewer")])
def test_snapshot_refuses_live_unbinding_without_reflattening(world, monkeypatch, aid, ref):
    monkeypatch.setattr(agent_specs, "gate_refusals", lambda *a, **kw: [])
    direct = run_prep.prepare_structure(_single_for_binding(aid))
    assert direct.ok, direct.errors
    pool = storage.get_structure("release-team")
    pool["graph"]["nodes"][1]["pool"] = [aid]
    pooled = run_prep.prepare_structure(pool)
    assert pooled.ok, pooled.errors
    account_dependencies.apply_rebind([{"ref_id": ref, "action": "leave_unbound"}], source_account_id="claude-work")
    for snapshot in (direct.structure, pooled.structure):
        before = json.dumps(snapshot, sort_keys=True)
        prepared = run_prep.prepare_structure(snapshot, snapshot=True)
        assert not prepared.ok and "Needs an account" in prepared.detail()
        assert json.dumps(snapshot, sort_keys=True) == before


@pytest.mark.parametrize("operation", ["rebind", "delete"])
def test_account_mutation_and_routine_edit_share_real_definition_repository_lock_order(world, monkeypatch, operation):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from backend import registry_api, repository_edit

    # The first thread holds the actual definition file lock while its transform prepares a team
    # (like team_routines.team_problem). The second must wait without owning Repository/Settings.
    editor_entered, other_waiting = threading.Event(), threading.Event()
    monkeypatch.setattr(filelock, "_TIMEOUT_SEC", 3.0)
    monkeypatch.setattr(repository_edit, "_LOCK_TIMEOUT", 3.0)
    real_lock = routine_store.definitions_lock

    @contextmanager
    def observed_lock():
        if threading.current_thread().name.startswith("mutation"):
            other_waiting.set()
        with real_lock():
            yield

    monkeypatch.setattr(routine_store, "definitions_lock", observed_lock)

    def transform(current, now):
        editor_entered.set()
        assert other_waiting.wait(2)
        # This is the real Repository lock, not a mocked lock ordering check.
        prepared = run_prep.prepare_structure(_single_for_binding())
        assert prepared.ok, prepared.errors
        edited = routine_authoring.editable(current)
        edited["name"] = "Concurrent routine edit"
        return edited, None

    def mutate():
        if operation == "delete":
            return registry_api.remove_roster_agent("claude-off", check_dependents=True, skip_ref=[])
        return account_dependencies.apply_rebind([
            {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
        ], source_account_id="claude-work")

    with ThreadPoolExecutor(1, thread_name_prefix="routine") as editor, ThreadPoolExecutor(1, thread_name_prefix="mutation") as mutator:
        future = editor.submit(routine_authoring.update_with, "daily-triage", transform)
        assert editor_entered.wait(2)
        changed = mutator.submit(mutate)
        assert future.result(timeout=6)[0]["name"] == "Concurrent routine edit"
        assert changed.result(timeout=6)
    final = routine_store.definition("daily-triage")
    assert final["name"] == "Concurrent routine edit"
    if operation == "rebind":
        assert final["owner"] == {"agent_id": "claude-personal"}
        assert storage.app_settings()["chat_defaults"]["agent"] == "claude-personal"


def test_history_write_failure_rolls_back_entire_batch_including_raw_history(world, monkeypatch):
    routine_store.event("daily-triage", "2026-01-01T00:00:00+00:00", "original")
    paths = [agent_bindings.path("code-reviewer"), chat_engine.settings_path(),
             storage._settings_path(), routine_store.path("definition", "daily-triage"),
             routine_store.path("state", "daily-triage", "events.json")]
    before = [p.read_bytes() for p in paths]
    real_event = routine_store.event

    def fail_after_append(*args, **kwargs):
        real_event(*args, **kwargs)
        raise OSError("history write failed after append")

    monkeypatch.setattr(routine_store, "event", fail_after_append)
    with pytest.raises(OSError, match="history write failed"):
        account_dependencies.apply_rebind([
            {"ref_id": "studio_agent:code-reviewer", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
        ], source_account_id="claude-work")
    assert [p.read_bytes() for p in paths] == before


def test_rebound_account_is_selected_by_preflight_and_pty_session(world, monkeypatch):
    from backend import availability
    from backend.executor import team_runner
    from backend.executor.adapters.mock import MockAdapter

    account_dependencies.apply_rebind(
        [{"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal"}],
        source_account_id="claude-work",
    )
    struct = run_prep.prepare_structure(_single_for_binding()).structure
    node = struct["graph"]["nodes"][0]
    entry = {**roster.model_entry(roster.get_agent("chat-helper")), "model_disabled": False}
    seen = []
    def check_cli(_entry, account_doc):
        seen.append(account_doc["id"])
        return True, "available"
    monkeypatch.setattr(availability, "_check_cli", check_cli)
    assert not availability.unavailable_models_in(struct, [entry])
    assert seen == ["claude-personal"]

    node.update(transport="pty", harness_mode="inherit")
    row_refs = []
    def row_for(aid, _entry):
        row_refs.append(aid)
        return {"id": "claude", "launch": ["claude"], "name": "Claude", "env": {}}
    monkeypatch.setattr(team_runner, "harness_row_for", row_for)
    runner = team_runner.TeamRunner(struct, "test", registry_dir=storage.registry_dir(),
                                      runs_root=world / "runs", adapter_factory=MockAdapter,
                                      models=[entry], mock_headless=False)
    session = runner._session_for(node["id"], node, entry, MockAdapter(entry))
    assert session.manifest["id"] == "claude-personal"
    assert row_refs == ["claude-personal"]
    # A different-provider model must not turn the selected account into an implicit default login.
    with pytest.raises(ValueError, match="assigned account"):
        agent_specs.execution_manifest(roster.get_agent("chat-helper"), roster.model_entry(roster.get_agent("codex-main")))
    account_dependencies.apply_rebind(
        [{"ref_id": "chat_agent:chat-helper", "action": "leave_unbound"}], source_account_id="claude-personal")
    with pytest.raises(ValueError, match="Needs an account"):
        runner._session_for(node["id"], node, entry, MockAdapter(entry))


def test_engine_settings_rollback_preserves_concurrent_writer(world, monkeypatch):
    started, finished = threading.Event(), threading.Event()
    def writer():
        started.set()
        chat_engine.write_setting("chat-helper", delegatable=True)
        finished.set()
    thread = threading.Thread(target=writer, daemon=True)

    def fail_routine(*args, **kwargs):
        thread.start()
        assert started.wait(2)
        assert not finished.wait(0.1)
        raise RuntimeError("rollback")

    monkeypatch.setattr(routine_authoring, "_commit_update", fail_routine)
    with pytest.raises(RuntimeError, match="rollback"):
        account_dependencies.apply_rebind([
            {"ref_id": "chat_agent:chat-helper", "action": "rebind", "target_account_id": "claude-personal"},
            {"ref_id": "routine:daily-triage", "action": "rebind", "target_account_id": "claude-personal"},
        ], source_account_id="claude-work")
    thread.join(3)
    assert finished.is_set()
    assert chat_engine.read_settings()["chat-helper"] == {"enabled": True, "delegatable": True, "base_agent": "claude-work"}
