"""Core personal-assistant (PA) run confirmation and server-verified execution disclosure (D755, D763).

This module lives in open core (`backend/pa_confirmation.py`) so server routes and domain
services (`tasks`, `chat_operate`, `reports`, `connection_routines_api`, `handoff_packs_api`,
`engine_forward`) enforce single-use `confirmation_id` tokens and stamp verified runtime
`{agent, model, effort}` disclosures without importing optional private MCP packages (`D663`).

The question an assistant asks its person in its own chat is the only approval (D763): once it is
answered, or the owner chose "Don't ask", the work starts at once and nothing waits in Nabla.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, filelock, pa_questions, safepath, storage

PA_CONFIRMATION_TTL = 600  # 10 minutes — short-lived single-use pre-run confirmation token
CONFIRMATION_ID_PATTERN = r"^pac_[0-9a-f]{32}$"
CONFIRMATION_ID_RE = re.compile(CONFIRMATION_ID_PATTERN)
MAX_EXECUTION_NODES = 20
MAX_SUMMARY_FIELD_CHARS = 240

# Two answers are left (D763): the assistant asks its person first, or it does not ask. `supervised_session` and `auto`
# described approvals inside Nabla that no longer exist. They are still read (saved connections, an older Nabla on the
# other side of PC Home) and mean "ask first", so an update never lets an assistant do more than its owner chose.
ASK_FIRST = "supervised_strict"
DONT_ASK = "full_access"
PERMISSION_TIERS: tuple[str, ...] = (
    ASK_FIRST,
    "supervised_session",
    "auto",
    DONT_ASK,
)
DEFAULT_PERMISSION_TIER = ASK_FIRST
PERMISSION_TIER_LABELS: dict[str, str] = {
    ASK_FIRST: "Ask first",
    DONT_ASK: "Don't ask",
}
# `confirmed`: the person answered in the assistant's own chat. `full_access`: the owner chose "Don't ask".
ANSWERED_MODES = frozenset({"confirmed", DONT_ASK})
# What "Don't ask" covers is saved with it (`full_access_scope.work`). The switch before D763 promised chats only, so a connection
# saved then still asks before every other tool. Choosing "Don't ask" again saves `ALL_WORK`.
ALL_WORK = "all"
ACCESS_FULL = "full"
ACCESS_ASK = "ask"
ACCESS_KEEP = "keep"
UNASKED_BEFORE = frozenset({"chat_start", "chat_send", "agent_invoke", "update_routine"})

_UNVERIFIED_EXECUTION_VALUES = frozenset({"default", "unknown", "unavailable", "none", "unverified", "pending", "workflow_defined"})
_EPHEMERAL_HASH_KEYS = frozenset({
    "confirmation_id",
    "human_confirmed",
    "clientRequestId",
    "request_id",
    "idempotencyKey",
    "client",
    "base_revision",
})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _clean_str(value: Any) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _verified_runtime_value(value: Any) -> Optional[str]:
    cleaned = _clean_str(value)
    if cleaned is None or cleaned.lower() in _UNVERIFIED_EXECUTION_VALUES:
        return None
    return cleaned


def _append_unique(items: list[str], value: Optional[str]) -> None:
    if value and value not in items:
        items.append(value)


def _lookup_connection(conn_id: str) -> Optional[Mapping[str, Any]]:
    try:
        from backend import tasks

        doc = tasks.get_connection(conn_id)
        return doc if isinstance(doc, Mapping) else None
    except Exception:  # noqa: BLE001
        return None


def _extract_conn(caller: Any) -> Optional[Mapping[str, Any]]:
    if isinstance(caller, Mapping):
        return caller
    if isinstance(caller, str) and caller.strip():
        return _lookup_connection(caller.strip())
    return None


def is_personal_assistant(caller: Any, *, transport: Optional[str] = None) -> bool:
    """Return True if `caller` is classified as a connected personal assistant (D755).

    - Every `personal` connection is one (D763): it belongs to an agent that has its own chat with a person.
    - Missing/unreadable connection records fail closed (`True`) on `transport == "remote"`.
    - Explicit `personal_assistant: bool` on the connection overrides automatic classification.
    - Presence of `pa_auto_mode` never alters classification.
    """
    conn = _extract_conn(caller)
    if conn is None:
        return transport == "remote"
    if isinstance(conn.get("personal_assistant"), bool):
        return conn["personal_assistant"]
    return conn.get("kind") == "personal"


def valid_permission_tier(value: Any) -> bool:
    return isinstance(value, str) and value in PERMISSION_TIERS


def stored_tier(value: Any) -> str:
    """The word a connection keeps for an accepted one: only two are left, so an older word is saved as "ask first"."""
    return DONT_ASK if value == DONT_ASK else ASK_FIRST


def assistant_access(caller: Any, *, now: Optional[datetime] = None) -> Optional[str]:
    """D929. 옛 full_access 는 묻지 않기만 뜻한다. 새 선택과 옛 칸이 어긋나면 먼저 묻는다."""
    conn = _extract_conn(caller)
    if not conn or conn.get("revoked_at") or conn.get("personal_assistant") is False or conn.get("kind") not in (None, "personal"):
        return None
    choice = conn.get("assistant_access")
    if choice not in (ACCESS_FULL, ACCESS_ASK):
        return None
    from backend import research_connection

    if conn.get("id") in ("pc-home", "chat-engine") or research_connection.is_research_id(conn.get("id")):
        return None
    until = conn.get("full_access_expires_at")
    if (choice == ACCESS_FULL and conn.get("permission_tier") == DONT_ASK
            and conn.get("full_access_scope") == {"work": ALL_WORK}
            and (until is None or (_parse_iso(until) is not None and not is_full_access_expired(conn, now=now)))):
        return ACCESS_FULL
    return ACCESS_ASK


def access_fields(choice: str, expires: Optional[str] = None) -> dict[str, Any]:
    """새 선택을 모르는 판에도 묻는지와 기한은 전한다."""
    full = choice == ACCESS_FULL
    return {"assistant_access": choice, "permission_tier": DONT_ASK if full else ASK_FIRST,
            "full_access_scope": {"work": ALL_WORK} if full else None, "full_access_expires_at": expires if full else None}


def apply_pc_caller_policy(conn: dict[str, Any], payload: Any) -> dict[str, Any]:
    """짝지은 PC 의 서명된 응답에서만 읽는다. 비서가 보낸 인자는 쓰지 않는다."""
    policy = payload.get("caller_policy") if isinstance(payload, dict) else None
    if not isinstance(policy, dict) or not policy.get("override_tier_set") or not valid_permission_tier(policy.get("permission_tier")):
        return conn
    updated = {**conn, "permission_tier": policy["permission_tier"], "full_access_expires_at": policy.get("full_access_expires_at")}
    if "assistant_access" in policy:
        updated.update(assistant_access=policy["assistant_access"], full_access_scope=policy.get("full_access_scope"))
    return updated


def is_full_access_expired(caller: Any, *, now: Optional[datetime] = None) -> bool:
    """Return True when a connection's `full_access_expires_at` timestamp has passed."""
    conn = _extract_conn(caller)
    if not isinstance(conn, Mapping):
        return False
    exp = _parse_iso(conn.get("full_access_expires_at"))
    if exp is None:
        return False
    return (now or _now()) >= exp


def normalize_permission_tier(caller: Any, *, now: Optional[datetime] = None) -> str:
    """Return `ASK_FIRST` or `DONT_ASK`. Only a stored, unexpired `full_access` means "Don't ask"."""
    conn = _extract_conn(caller)
    if not isinstance(conn, Mapping) or conn.get("permission_tier") != DONT_ASK:
        return ASK_FIRST
    if conn.get("assistant_access") not in (None, ACCESS_KEEP) and assistant_access(conn, now=now) != ACCESS_FULL:
        return ASK_FIRST
    return ASK_FIRST if is_full_access_expired(conn, now=now) else DONT_ASK


def covers_all_work(caller: Any) -> bool:
    """True when the owner's "Don't ask" also covers tasks, team runs and coding threads, not chats alone."""
    conn = _extract_conn(caller)
    scope = conn.get("full_access_scope") if isinstance(conn, Mapping) else None
    return isinstance(scope, Mapping) and scope.get("work") == ALL_WORK


def effective_permission_tier(
    caller: Any,
    *,
    agent_id: Optional[str] = None,
    workspace_ref: Optional[str] = None,
    tool: str = "chat_start",
    now: Optional[datetime] = None,
) -> str:
    """Resolve the active permission tier for a specific tool, target agent and workspace.

    "Don't ask" can name agents or workspaces (`full_access_scope`): the assistant asks first for anything else.
    """
    tier = normalize_permission_tier(caller, now=now)
    if tier != DONT_ASK:
        return tier
    conn = _extract_conn(caller)
    if tool not in UNASKED_BEFORE and not covers_all_work(conn):
        return ASK_FIRST
    scope = conn.get("full_access_scope") if isinstance(conn, Mapping) else None
    if not isinstance(scope, Mapping):
        return tier
    scoped_agents = scope.get("agents")
    if isinstance(scoped_agents, list) and scoped_agents:
        clean_agent = _clean_str(agent_id)
        if clean_agent is None or clean_agent not in scoped_agents:
            return ASK_FIRST
    scoped_workspaces = scope.get("workspaces")
    if isinstance(scoped_workspaces, list) and scoped_workspaces:
        clean_ws = _clean_str(workspace_ref)
        if clean_ws is None or clean_ws not in scoped_workspaces:
            return ASK_FIRST
    return DONT_ASK


def tier_requires_confirmation(tier: str) -> bool:
    return tier != DONT_ASK


def is_auto_mode(caller: Any) -> bool:
    """Return True when the connection owner chose "Don't ask"."""
    return normalize_permission_tier(caller) == DONT_ASK


def answered(pa_conf: Any) -> bool:
    """Return True when the person already agreed: in the assistant's own chat, or once for everything (D763)."""
    return isinstance(pa_conf, Mapping) and pa_conf.get("mode") in ANSWERED_MODES


def resolve_execution_from_agents_list(
    agents_payload: Optional[Mapping[str, Any]],
    agent_id: Optional[str],
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve `{agent, model, effort}` from a PC Home `chat_agents` response without local disk roster access."""
    picked_agent = _clean_str(agent_id)
    picked_model = _clean_str(model)
    picked_effort = _clean_str(effort)
    rows = agents_payload.get("agents") if isinstance(agents_payload, Mapping) else None
    if isinstance(rows, list) and picked_agent:
        row = next(
            (r for r in rows if isinstance(r, Mapping) and _clean_str(r.get("agent_id")) == picked_agent),
            None,
        )
        if isinstance(row, Mapping):
            if picked_model is None:
                picked_model = _clean_str(row.get("default_model"))
            models = row.get("models")
            if picked_effort is None and isinstance(models, list) and picked_model:
                model_entry = next(
                    (m for m in models if isinstance(m, Mapping) and _clean_str(m.get("model")) == picked_model),
                    None,
                )
                efforts = model_entry.get("efforts") if isinstance(model_entry, Mapping) else None
                if isinstance(efforts, list) and efforts:
                    default_eff = _clean_str(model_entry.get("default_effort")) if isinstance(model_entry, Mapping) else None
                    picked_effort = default_eff or ("medium" if "medium" in efforts else _clean_str(efforts[0]))
    return format_execution({
        "agent": picked_agent or "default",
        "model": picked_model or "default",
        "effort": picked_effort or "default",
    })


def _join_bounded(values: list[str], *, empty: str = "default", limit: int = MAX_SUMMARY_FIELD_CHARS) -> tuple[str, bool]:
    if not values:
        return empty, False
    full = ", ".join(values)
    if len(full) <= limit:
        return full, False
    kept: list[str] = []
    used = 0
    budget = max(32, limit - 28)
    for item in values:
        extra = len(item) + (2 if kept else 0)
        if kept and used + extra > budget:
            break
        kept.append(item)
        used += extra
    omitted = max(1, len(values) - len(kept))
    return f"{', '.join(kept)} (+{omitted} more, truncated)", True


def format_execution(execution: Mapping[str, Any], *, empty: str = "default") -> dict[str, Any]:
    """Normalize an execution mapping while preferring `submodel` over catalog `model` ID and keeping `nodes`."""
    agent = _clean_str(execution.get("agent")) or _clean_str(execution.get("agent_id")) or empty
    submodel = _clean_str(execution.get("submodel"))
    raw_model = _clean_str(execution.get("model"))
    if submodel and (raw_model is None or raw_model == _clean_str(execution.get("agent_id")) or "mode" in execution):
        model = submodel
    else:
        model = raw_model or submodel or empty
    effort = _clean_str(execution.get("effort")) or empty
    out: dict[str, Any] = {"agent": agent, "model": model, "effort": effort}
    raw_nodes = execution.get("nodes")
    if isinstance(raw_nodes, list) and raw_nodes:
        clean_nodes: list[dict[str, str]] = []
        for item in raw_nodes[:MAX_EXECUTION_NODES]:
            if not isinstance(item, Mapping):
                continue
            row: dict[str, str] = {
                "agent": _clean_str(item.get("agent")) or _clean_str(item.get("agent_id")) or empty,
                "model": _clean_str(item.get("submodel")) or _clean_str(item.get("model")) or empty,
                "effort": _clean_str(item.get("effort")) or empty,
            }
            node_id = _clean_str(item.get("node")) or _clean_str(item.get("id"))
            if node_id:
                row = {"node": node_id, **row}
            clean_nodes.append(row)
        if clean_nodes:
            out["nodes"] = clean_nodes
        total = execution.get("total_nodes") if isinstance(execution.get("total_nodes"), int) else len(raw_nodes)
        if execution.get("truncated") is True or len(raw_nodes) > MAX_EXECUTION_NODES:
            out["truncated"] = True
            out["total_nodes"] = max(total, len(raw_nodes))
    elif execution.get("truncated") is True:
        out["truncated"] = True
        if isinstance(execution.get("total_nodes"), int):
            out["total_nodes"] = execution["total_nodes"]
    if isinstance(execution.get("summary"), str) and execution["summary"].strip():
        out["summary"] = execution["summary"].strip()
    return out


def format_report_line(execution: Mapping[str, Any]) -> str:
    """Format the server-stamped disclosure summary line."""
    normalized = format_execution(execution)
    line = (
        f"Nabla execution: agent={normalized['agent']}, "
        f"model={normalized['model']}, effort={normalized['effort']}"
    )
    if normalized.get("truncated") is True and "truncated" not in line:
        total = normalized.get("total_nodes")
        suffix = f" (truncated; {total} nodes total)" if isinstance(total, int) else " (truncated)"
        line += suffix
    return line


def format_confirmation_questions(
    execution: Mapping[str, Any],
    *,
    workflow_name: Optional[str] = None,
) -> tuple[str, str]:
    """The English and Korean question for a tool that has no words of its own (`pa_questions`)."""
    if workflow_name:
        return pa_questions.workflow(workflow_name)
    return pa_questions.work(pa_questions.who(format_execution(execution)))


def _build_team_execution(
    node_rows: list[dict[str, str]],
    *,
    team_id: Optional[str] = None,
    empty_model: str = "default",
    empty_effort: str = "default",
) -> dict[str, Any]:
    agents: list[str] = []
    models: list[str] = []
    efforts: list[str] = []
    for row in node_rows:
        _append_unique(agents, _clean_str(row.get("agent")))
        _append_unique(models, _clean_str(row.get("model")))
        _append_unique(efforts, _clean_str(row.get("effort")))

    agents_joined, agents_cut = _join_bounded(agents, empty="default", limit=160)
    models_joined, models_cut = _join_bounded(models, empty=empty_model)
    efforts_joined, efforts_cut = _join_bounded(efforts, empty=empty_effort)

    if team_id:
        agent_str = f"team:{team_id} ({agents_joined})" if agents else f"team:{team_id}"
    else:
        agent_str = agents_joined

    total_nodes = len(node_rows)
    nodes_cut = total_nodes > MAX_EXECUTION_NODES
    is_truncated = agents_cut or models_cut or efforts_cut or nodes_cut

    out: dict[str, Any] = {
        "agent": agent_str,
        "model": models_joined,
        "effort": efforts_joined,
    }
    if team_id is not None or total_nodes > 1:
        out["nodes"] = [dict(r) for r in node_rows[:MAX_EXECUTION_NODES]]
        if is_truncated:
            out["truncated"] = True
            out["total_nodes"] = total_nodes
        out["summary"] = format_report_line(out)
    elif is_truncated:
        out["truncated"] = True
        out["total_nodes"] = total_nodes
    return out


# ── Runner-exact default model & effort resolution ────────────────────────────

def resolve_agent_defaults(
    agent_id: str,
    *,
    harness_mode: Optional[str] = None,
    transport: Optional[str] = None,
    submodel: Optional[str] = None,
    effort: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Resolve effective `(submodel, effort)` using the real runner's `default_model.resolve` rules."""
    try:
        from backend import default_model, roster

        doc = roster.get_agent(agent_id)
        if not isinstance(doc, Mapping):
            return _clean_str(submodel), _clean_str(effort)
        doc_dict = dict(doc)
        overlay = roster.node_overlay(doc_dict, harness_mode=harness_mode)
        effective_hmode = harness_mode if harness_mode in roster.HARNESS_MODES else overlay.get("harness_mode")
        effective_transport = transport if transport in ("headless", "pty") else overlay.get("transport", "headless")
        node_stub = {**overlay, "agent_ref": agent_id, "transport": effective_transport}
        catalog = default_model.raw_catalog()
        engine = doc_dict.get("engine") if isinstance(doc_dict.get("engine"), Mapping) else {}
        entry_id = _clean_str(engine.get("model_id")) or agent_id
        entry = catalog.get(entry_id) if entry_id else None
        carries = default_model.node_carries(node_stub, entry)

        picked_sub = _clean_str(submodel)
        picked_eff = _clean_str(effort)
        resolve_doc = doc_dict
        roster_sub = _clean_str(engine.get("submodel"))
        if picked_sub is not None and picked_eff is None and picked_sub != roster_sub:
            # Explicit model override without explicit effort must not inherit an old default's effort.
            harness_blk = dict(doc_dict.get("harness")) if isinstance(doc_dict.get("harness"), Mapping) else {}
            if "effort" in harness_blk:
                harness_blk.pop("effort", None)
                resolve_doc = {**doc_dict, "harness": harness_blk}

        info = default_model.resolve(
            entry,
            resolve_doc,
            harness_mode=effective_hmode,
            carries=carries,
            submodel=picked_sub,
            effort=picked_eff,
        )
        return _clean_str(info.get("submodel")), _clean_str(info.get("effort"))
    except Exception:  # noqa: BLE001
        return _clean_str(submodel), _clean_str(effort)


def resolve_agent_execution(
    agent_id: Optional[str],
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    harness_mode: Optional[str] = None,
    transport: Optional[str] = "headless",
    conn: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Resolve `{agent, model, effort}` for a single agent with path-appropriate harness mode."""
    picked_agent = _clean_str(agent_id)
    if picked_agent is None and isinstance(conn, Mapping):
        allowed = (conn.get("allow") or {}).get("agents") if isinstance(conn.get("allow"), Mapping) else None
        if isinstance(allowed, list):
            picked_agent = next((_clean_str(a) for a in allowed if _clean_str(a)), None)
    picked_model = _clean_str(model)
    picked_effort = _clean_str(effort)
    if picked_agent:
        sub, eff = resolve_agent_defaults(
            picked_agent,
            harness_mode=harness_mode,
            transport=transport,
            submodel=picked_model,
            effort=picked_effort,
        )
        picked_model = sub
        picked_effort = eff
    return format_execution({
        "agent": picked_agent or "default",
        "model": picked_model or "default",
        "effort": picked_effort or "default",
    })


def resolve_chat_session_execution(
    session_doc: Mapping[str, Any],
    *,
    agent_override: Optional[str] = None,
    model_override: Optional[str] = None,
    effort_override: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve effective `{agent, model, effort}` for an operated bot chat (`harness_mode='isolated'`)."""
    raw_agent = session_doc.get("agent")
    if isinstance(raw_agent, Mapping):
        sess_agent = _clean_str(raw_agent.get("agent_id")) or _clean_str(raw_agent.get("id"))
    else:
        sess_agent = _clean_str(raw_agent)

    raw_model = session_doc.get("model")
    if isinstance(raw_model, Mapping):
        sess_model = _clean_str(raw_model.get("submodel")) or _clean_str(raw_model.get("model"))
    else:
        sess_model = _clean_str(raw_model)

    sess_effort = _clean_str(session_doc.get("effort"))
    return resolve_agent_execution(
        _clean_str(agent_override) or sess_agent,
        model=_clean_str(model_override) or sess_model,
        effort=_clean_str(effort_override) or sess_effort,
        harness_mode="isolated",
        transport="headless",
    )


def resolve_task_execution(task_draft: dict[str, Any]) -> dict[str, Any]:
    """Resolve exact execution conditions for a task (`agent_id`, `team_id`, `plan_id`, `follow_up`, or `run_request`)
    using `task_cost.graph_for` and `task_conditions.view`."""
    from backend import task_conditions, task_cost

    graph = task_cost.graph_for(task_draft)
    cond = task_conditions.view(task_draft, graph)
    flat_nodes = {
        str(n.get("id")): n
        for n in (graph.get("nodes") or [])
        if isinstance(n, Mapping) and n.get("id") is not None
    }
    assignee = task_draft.get("assignee") if isinstance(task_draft.get("assignee"), Mapping) else {}
    team_id = _clean_str(assignee.get("team_id"))

    node_rows: list[dict[str, str]] = []
    for row in cond.get("nodes") or []:
        if not isinstance(row, Mapping):
            continue
        nid = _clean_str(row.get("id"))
        flat = flat_nodes.get(nid or "", {})
        aid = _clean_str(row.get("agent_id")) or _clean_str(flat.get("agent_ref"))
        sub = _clean_str(row.get("model"))
        eff = _clean_str(row.get("effort"))
        if aid and (sub is None or eff is None):
            hmode = _clean_str(flat.get("harness_mode"))
            trans = _clean_str(flat.get("transport")) or "headless"
            r_sub, r_eff = resolve_agent_defaults(
                aid,
                harness_mode=hmode,
                transport=trans,
                submodel=sub,
                effort=eff,
            )
            if sub is None:
                sub = r_sub
            if eff is None and "effort" not in flat:
                eff = r_eff
        entry_row: dict[str, str] = {
            "agent": aid or "default",
            "model": sub or "default",
            "effort": eff or "default",
        }
        if nid:
            entry_row = {"node": nid, **entry_row}
        node_rows.append(entry_row)

    if team_id is not None or len(node_rows) > 1:
        return _build_team_execution(node_rows, team_id=team_id)

    if len(node_rows) == 1:
        only = node_rows[0]
        return format_execution({
            "agent": only["agent"],
            "model": only["model"],
            "effort": only["effort"],
        })

    exec_blk = task_draft.get("execution") if isinstance(task_draft.get("execution"), Mapping) else {}
    pick = task_draft.get("pick") if isinstance(task_draft.get("pick"), Mapping) else {}
    aid = _clean_str(assignee.get("agent_id")) or _clean_str(exec_blk.get("agent_id"))
    sub = _clean_str(exec_blk.get("submodel")) or _clean_str(pick.get("model"))
    eff = _clean_str(exec_blk.get("effort")) or _clean_str(pick.get("effort"))
    return resolve_agent_execution(aid, model=sub, effort=eff)


def resolve_workflow_confirmation_execution(workflow_name: Optional[str]) -> dict[str, str]:
    """Build confirmation metadata for remote `engine_workflow` without looking up local gateway teams."""
    wf = _clean_str(workflow_name) or "unknown"
    label = wf if wf.startswith("workflow:") else f"workflow:{wf}"
    return {
        "agent": label,
        "model": "workflow_defined",
        "effort": "workflow_defined",
    }


def resolve_routine_execution(routine_doc: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve `{agent, model, effort}` for a routine definition (`owner.agent_id` or `owner.team_id`)."""
    owner = routine_doc.get("owner") if isinstance(routine_doc.get("owner"), Mapping) else {}
    team_id = _clean_str(owner.get("team_id"))
    if team_id:
        return resolve_task_execution({"assignee": {"team_id": team_id}, "permission": "plan"})
    agent_id = _clean_str(owner.get("agent_id"))
    chat = routine_doc.get("chat")
    if isinstance(chat, Mapping):       # A routine in Chat runs like the person's own chats, on the model it names (D823).
        return resolve_agent_execution(agent_id, model=chat.get("model"), effort=chat.get("effort"), harness_mode="inherit")
    return resolve_agent_execution(agent_id, harness_mode="isolated", transport="headless")


# ── Single-use `confirmation_id` store & verifier ─────────────────────────────

def _confirmations_dir() -> Path:
    return storage.root() / "inbox" / "pa-confirmations"


def _confirmation_lock():
    folder = _confirmations_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return filelock.exclusive(folder / ".lock")


def _confirmation_path(confirmation_id: Any) -> Optional[Path]:
    if not isinstance(confirmation_id, str) or not CONFIRMATION_ID_RE.fullmatch(confirmation_id):
        return None
    return safepath.child(_confirmations_dir(), confirmation_id, ".json")


def _normalize_for_hash(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_k, raw_v in value.items():
            k = str(raw_k)
            if k in _EPHEMERAL_HASH_KEYS or raw_v is None:
                continue
            if k == "squad_id":
                k = "team_id"
            elif k == "agent":
                # Normalize MCP `agent` alias onto canonical target ID when target isn't already present
                if "agent_id" not in value and "agentId" not in value:
                    k = "agent_id"
                else:
                    continue
            norm_v = _normalize_for_hash(raw_v)
            if norm_v in ("", [], {}):
                continue
            cleaned[k] = norm_v
        return {k: cleaned[k] for k in sorted(cleaned)}
    if isinstance(value, list):
        return [_normalize_for_hash(item) for item in value]
    if isinstance(value, str):
        return value.strip()
    if hasattr(value, "__dataclass_fields__"):
        from backend import bot_identity

        if isinstance(value, bot_identity.Claim):
            claim_map: dict[str, Any] = {}
            if value.id:
                claim_map["id"] = value.id
            if value.name:
                claim_map["name"] = value.name.strip()
            if value.avatar is None:
                claim_map["avatar"] = None
            elif value.avatar is not bot_identity.MISSING and isinstance(value.avatar, tuple) and len(value.avatar) == 2:
                claim_map["avatar_sha256"] = hashlib.sha256(value.avatar[1]).hexdigest()
            return claim_map
    return value


def canonical_args_hash(tool: str, args: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of semantic call arguments bound to `tool`."""
    payload = {"tool": tool, "args": _normalize_for_hash(args)}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _execution_signature(execution: Mapping[str, Any]) -> dict[str, Any]:
    norm = format_execution(execution)
    sig: dict[str, Any] = {
        "agent": norm["agent"],
        "model": norm["model"],
        "effort": norm["effort"],
    }
    if isinstance(norm.get("nodes"), list):
        sig["nodes"] = norm["nodes"]
    return sig


def _prune_expired_locked(now: datetime) -> None:
    folder = _confirmations_dir()
    if not folder.is_dir():
        return
    cutoff = now - timedelta(seconds=PA_CONFIRMATION_TTL * 2)
    for path in folder.glob("pac_*.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        exp = _parse_iso(raw.get("expires_at")) if isinstance(raw, Mapping) else None
        used = _parse_iso(raw.get("used_at")) if isinstance(raw, Mapping) else None
        if (exp is not None and exp <= now and used is None) or (used is not None and used <= cutoff):
            try:
                atomic_io.unlink(path, missing_ok=True)
            except OSError:
                pass


def issue_confirmation(
    *,
    conn_id: str,
    conn_since: Optional[str] = None,
    tool: str,
    args_hash: str,
    execution: Mapping[str, Any],
    ttl_seconds: int = PA_CONFIRMATION_TTL,
) -> dict[str, Any]:
    """Create and persist a single-use `confirmation_id` bound to connection, tool, args hash, and execution."""
    now = _now()
    expires = now + timedelta(seconds=max(1, int(ttl_seconds)))
    cid = "pac_" + secrets.token_hex(16)
    record: dict[str, Any] = {
        "confirmation_id": cid,
        "connection": conn_id,
        "connection_since": conn_since,
        "tool": tool,
        "args_hash": args_hash,
        "execution": _execution_signature(execution),
        "created_at": _iso(now),
        "expires_at": _iso(expires),
        "used_at": None,
    }
    with _confirmation_lock():
        _prune_expired_locked(now)
        path = _confirmation_path(cid)
        assert path is not None
        atomic_io.write_json(path, record)
    return record


def verify_and_consume_confirmation(
    *,
    confirmation_id: Any,
    conn_id: str,
    conn_since: Optional[str] = None,
    tool: str,
    args_hash: str,
    execution: Mapping[str, Any],
    request_id: Optional[str] = None,
) -> dict[str, Any]:
    """Atomically verify and consume a single-use `confirmation_id`, raising `tasks.TaskError` on mismatch.

    One yes belongs to one request: when an answer was lost, the same call with the same `request_id` may show its id again
    until the id expires. A tool passes `request_id` only when repeating that request starts nothing twice."""
    from backend import tasks

    if not isinstance(confirmation_id, str) or not CONFIRMATION_ID_RE.fullmatch(confirmation_id.strip()):
        raise tasks.Invalid(
            "Invalid confirmation_id format. Call once without confirmation_id to receive a confirmation_id, "
            "ask the human for approval, and retry with that confirmation_id"
        )
    cid = confirmation_id.strip()
    now = _now()
    with _confirmation_lock():
        path = _confirmation_path(cid)
        record: Optional[dict[str, Any]] = None
        if path is not None and path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    record = loaded
            except (OSError, ValueError):
                record = None
        if record is None or record.get("confirmation_id") != cid:
            raise tasks.Invalid(
                "Unknown or expired confirmation_id. Request a fresh confirmation_id and ask the human before retrying"
            )
        if record.get("connection") != conn_id or (
            record.get("connection_since") and conn_since and record.get("connection_since") != conn_since
        ):
            raise tasks.Forbidden("This confirmation_id belongs to a different connection")
        used_at = record.get("used_at")
        if used_at is not None and (request_id is None or record.get("used_for") != request_id):
            raise tasks.Conflict(
                "This confirmation_id has already been used. Ask the human again for a new confirmation_id"
            )
        exp = _parse_iso(record.get("expires_at"))
        if exp is None or now >= exp:
            atomic_io.unlink(path, missing_ok=True)
            raise tasks.Conflict(
                "This confirmation_id expired. Call again to receive a fresh confirmation_id and ask the human"
            )
        if record.get("tool") != tool or record.get("args_hash") != args_hash:
            raise tasks.Invalid(
                "This confirmation_id was issued for a different request, or the team changed since. "
                "Call again without confirmation_id and ask the human about the updated request"
            )
        expected_exec = record.get("execution") if isinstance(record.get("execution"), Mapping) else {}
        current_exec = _execution_signature(execution)
        if dict(expected_exec) != current_exec:
            atomic_io.unlink(path, missing_ok=True)
            raise tasks.Conflict(
                "The resolved agent, model or effort changed since confirmation was requested. "
                "Ask the human to confirm the updated settings"
            )
        confirmed_at = used_at or _iso(now)
        if used_at is None:
            record.update(used_at=confirmed_at, used_for=request_id)
            assert path is not None
            atomic_io.write_json(path, record)

    return {
        "mode": "confirmed",
        "confirmation_id": cid,
        "confirmed_at": confirmed_at,
        "execution": copy.deepcopy(format_execution(execution)),
    }


class PaRunDecision(dict):
    """Decision returned by `check_pa_run` / `build_confirmation_decision` supporting attribute and dict access."""

    def __init__(
        self,
        *,
        allowed: bool,
        confirmation_required: bool,
        status: str,
        is_personal_assistant: bool,
        auto_mode: bool,
        execution: dict[str, Any],
        report_line: str,
        confirmation_id: Optional[str] = None,
        expires_at: Optional[str] = None,
        pa_confirmation: Optional[dict[str, Any]] = None,
        question: Optional[str] = None,
        question_ko: Optional[str] = None,
        response: Optional[dict[str, Any]] = None,
    ) -> None:
        payload: dict[str, Any] = {
            "allowed": allowed,
            "confirmation_required": confirmation_required,
            "status": status,
            "is_personal_assistant": is_personal_assistant,
            "auto_mode": auto_mode,
            "execution": execution,
            "report_line": report_line,
        }
        if confirmation_id is not None:
            payload["confirmation_id"] = confirmation_id
        if expires_at is not None:
            payload["expires_at"] = expires_at
        if pa_confirmation is not None:
            payload["pa_confirmation"] = pa_confirmation
        if question is not None:
            payload["question"] = question
        if question_ko is not None:
            payload["question_ko"] = question_ko
        if response is not None:
            payload["response"] = response
        super().__init__(payload)

    @property
    def allowed(self) -> bool:
        return bool(self["allowed"])

    @property
    def confirmation_required(self) -> bool:
        return bool(self["confirmation_required"])

    @property
    def status(self) -> str:
        return str(self["status"])

    @property
    def is_personal_assistant(self) -> bool:
        return bool(self["is_personal_assistant"])

    @property
    def auto_mode(self) -> bool:
        return bool(self["auto_mode"])

    @property
    def execution(self) -> dict[str, Any]:
        return copy.deepcopy(self["execution"])

    @property
    def report_line(self) -> str:
        return str(self["report_line"])

    @property
    def confirmation_id(self) -> Optional[str]:
        val = self.get("confirmation_id")
        return str(val) if isinstance(val, str) else None

    @property
    def pa_confirmation(self) -> Optional[dict[str, Any]]:
        val = self.get("pa_confirmation")
        return copy.deepcopy(val) if isinstance(val, dict) else None

    @property
    def question(self) -> Optional[str]:
        return self.get("question")

    @property
    def question_ko(self) -> Optional[str]:
        return self.get("question_ko")

    @property
    def response(self) -> dict[str, Any]:
        return copy.deepcopy(self.get("response") or {})


class ConfirmationRequired(Exception):
    """Raised by server routes/services when a PA caller must ask the human and retry with `confirmation_id`."""

    def __init__(self, decision: PaRunDecision) -> None:
        super().__init__("Personal-assistant confirmation required")
        self.decision = decision

    @property
    def response(self) -> dict[str, Any]:
        return self.decision.response


def build_confirmation_decision(
    *,
    conn_id: str,
    conn_since: Optional[str] = None,
    tool: str,
    args_hash: str,
    execution: Optional[Mapping[str, Any]],
    workflow_name: Optional[str] = None,
    question: Optional[tuple[str, str]] = None,
    ttl_seconds: int = PA_CONFIRMATION_TTL,
) -> PaRunDecision:
    """Issue one question. `question` is `(English, Korean)` when the caller knows better words than the agent and model alone.

    `execution` is None for an action that starts no agent, such as a click in a web tab: the answer then names no agent."""
    exec_info = format_execution(execution or {})
    report_line = format_report_line(exec_info)
    issued = issue_confirmation(
        conn_id=conn_id,
        conn_since=conn_since,
        tool=tool,
        args_hash=args_hash,
        execution=exec_info,
        ttl_seconds=ttl_seconds,
    )
    cid = issued["confirmation_id"]
    expires_at = issued["expires_at"]
    asked, asked_ko = question or format_confirmation_questions(exec_info, workflow_name=workflow_name)
    response: dict[str, Any] = {
        "status": "confirmation_required",
        "confirmation_required": True,
        "started": False,
        "confirmation_id": cid,
        "expires_at": expires_at,
        **({
            "execution": exec_info,
            "agent": exec_info["agent"],
            "model": exec_info["model"],
            "effort": exec_info["effort"],
            "report_line": report_line,
        } if execution is not None else {}),
        "question": asked,
        "question_ko": asked_ko,
        "how_to_proceed": how_to_proceed(cid),
    }
    return PaRunDecision(
        allowed=False,
        confirmation_required=True,
        status="confirmation_required",
        is_personal_assistant=True,
        auto_mode=False,
        execution=exec_info,
        report_line=report_line,
        confirmation_id=cid,
        expires_at=expires_at,
        question=asked,
        question_ko=asked_ko,
        response=response,
    )


def how_to_proceed(confirmation_id: str) -> str:
    return (
        "Ask your person this question in your own chat with them. Only after they agree, call this tool again with the "
        f"exact same arguments and confirmation_id=\"{confirmation_id}\". It then starts at once: nothing waits in Nabla."
    )


def enforce_pa_gate(
    conn: Optional[Mapping[str, Any]],
    *,
    tool: str,
    args_for_hash: Mapping[str, Any],
    execution: Optional[Mapping[str, Any]],
    confirmation_id: Any = None,
    transport: Optional[str] = None,
    workflow_name: Optional[str] = None,
    agent_id: Optional[str] = None,
    workspace_ref: Optional[str] = None,
    question: Optional[tuple[str, str]] = None,
    always: bool = False,
    request_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Server-side PA consent enforcement.

    - Non-PA callers -> returns `None`.
    - "Don't ask" -> returns `{"mode": "full_access", "confirmed_at": ..., "execution": ...}`, unless `always` asks anyway.
    - "Ask first" without `confirmation_id` -> issues single-use token and raises `ConfirmationRequired`.
    - PA with `confirmation_id` -> verifies & consumes single-use token and returns `{"mode": "confirmed", ...}`.
    """
    if not is_personal_assistant(conn, transport=transport):
        return None
    exec_info = format_execution(execution or {})
    tier = effective_permission_tier(conn, agent_id=agent_id, workspace_ref=workspace_ref, tool=tool)
    if not always and not tier_requires_confirmation(tier):
        return {
            "mode": DONT_ASK,
            "permission_tier": tier,
            "confirmed_at": _iso(_now()),
            "execution": copy.deepcopy(exec_info),
        }
    conn_id = _clean_str(conn.get("id")) if isinstance(conn, Mapping) else None
    conn_id = conn_id or "remote-unknown"
    conn_since = _clean_str(conn.get("created_at")) if isinstance(conn, Mapping) else None
    args_hash = canonical_args_hash(tool, args_for_hash)
    if confirmation_id in (None, ""):
        raise ConfirmationRequired(
            build_confirmation_decision(
                conn_id=conn_id,
                conn_since=conn_since,
                tool=tool,
                args_hash=args_hash,
                execution=exec_info if execution is not None else None,
                workflow_name=workflow_name,
                question=question,
            )
        )
    return verify_and_consume_confirmation(
        confirmation_id=confirmation_id,
        conn_id=conn_id,
        conn_since=conn_since,
        tool=tool,
        args_hash=args_hash,
        execution=exec_info,
        request_id=request_id,
    )


def check_pa_run(
    caller: Any,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    agent: Optional[str] = None,
    human_confirmed: Any = False,
    *,
    confirmation_id: Any = None,
    tool: str = "pa_run",
    args_for_hash: Optional[Mapping[str, Any]] = None,
    transport: Optional[str] = None,
    team_id: Optional[str] = None,
    session_doc: Optional[Mapping[str, Any]] = None,
    harness_mode: Optional[str] = None,
    execution_override: Optional[Mapping[str, Any]] = None,
    workflow_name: Optional[str] = None,
    work: Any = None,
    always: bool = False,
) -> PaRunDecision:
    """Reusable one-line PA run check using single-use server-verified `confirmation_id` tokens. `always` asks on "Don't ask" too.
    `work` is what one agent is asked to do; it only plans.

    `human_confirmed` is accepted only for legacy parameter compatibility and NEVER starts a run by itself.
    """
    if human_confirmed not in (True, False, None):
        from backend import tasks

        raise tasks.Invalid("human_confirmed must be true or false when provided")

    conn = _extract_conn(caller)
    pa = is_personal_assistant(conn if conn is not None else caller, transport=transport)
    if isinstance(execution_override, Mapping):
        exec_info = format_execution(execution_override)
    elif isinstance(session_doc, Mapping):
        exec_info = resolve_chat_session_execution(
            session_doc,
            agent_override=agent,
            model_override=model,
            effort_override=effort,
        )
    elif _clean_str(team_id):
        exec_info = resolve_task_execution({"assignee": {"team_id": _clean_str(team_id)}, "permission": "plan"})
    else:
        exec_info = resolve_agent_execution(
            agent,
            model=model,
            effort=effort,
            harness_mode=harness_mode,
            conn=conn,
        )

    report_line = format_report_line(exec_info)
    if not pa:
        return PaRunDecision(
            allowed=True,
            confirmation_required=False,
            status="allowed",
            is_personal_assistant=False,
            auto_mode=False,
            execution=exec_info,
            report_line=report_line,
        )

    hash_input = args_for_hash if isinstance(args_for_hash, Mapping) else {
        "agent": agent,
        "model": model,
        "effort": effort,
        "team_id": team_id,
        "workflow": workflow_name,
    }
    try:
        pa_conf = enforce_pa_gate(
            conn,
            tool=tool,
            args_for_hash=hash_input,
            execution=exec_info,
            confirmation_id=confirmation_id,
            transport=transport,
            workflow_name=workflow_name,
            question=pa_questions.task(pa_questions.who(exec_info), None, work, "plan") if work else None,
            always=always,
        )
    except ConfirmationRequired as exc:
        return exc.decision

    return PaRunDecision(
        allowed=True,
        confirmation_required=False,
        status="allowed",
        is_personal_assistant=True,
        auto_mode=(pa_conf or {}).get("mode") == DONT_ASK,
        execution=exec_info,
        report_line=report_line,
        confirmation_id=(pa_conf or {}).get("confirmation_id"),
        pa_confirmation=pa_conf,
    )


# ── Runtime record extraction & server stamping ──────────────────────────────

def _load_run_doc(run_id: str) -> Optional[Mapping[str, Any]]:
    try:
        doc = storage.get_run(run_id)
        if doc is None and run_id.startswith("run_") and len(run_id) > 4:
            doc = storage.get_run(run_id[4:])
        return doc if isinstance(doc, Mapping) else None
    except Exception:  # noqa: BLE001
        return None


def _execution_from_run_doc(run_doc: Mapping[str, Any], *, team_hint: Optional[str] = None) -> Optional[dict[str, Any]]:
    struct = run_doc.get("structure") if isinstance(run_doc.get("structure"), Mapping) else {}
    graph = struct.get("graph") if isinstance(struct.get("graph"), Mapping) else {}
    nodes = [n for n in graph.get("nodes") or [] if isinstance(n, Mapping)]
    nodes_by_id = {str(n["id"]): n for n in nodes if n.get("id") is not None}
    meta = struct.get("meta") if isinstance(struct.get("meta"), Mapping) else {}
    struct_id = _clean_str(team_hint) or _clean_str(meta.get("id"))
    is_team = bool(
        team_hint
        or (struct_id and not struct_id.startswith(("single_", "agent_", "_")) and len(nodes) > 1)
    )

    calls = run_doc.get("call_executions")
    node_execs = run_doc.get("node_executions")
    status = _clean_str(run_doc.get("status"))

    node_rows: list[dict[str, str]] = []
    if isinstance(calls, list) and calls:
        for call in calls:
            if not isinstance(call, Mapping):
                continue
            nid = call.get("node") or call.get("node_id")
            node = nodes_by_id.get(str(nid), {}) if nid is not None else {}
            model_ref = node.get("model") if isinstance(node.get("model"), Mapping) else {}
            a = (
                _clean_str(call.get("agent_id"))
                or _clean_str(node.get("agent_ref"))
                or _clean_str(model_ref.get("id"))
            )
            # Keep explicit `null` distinct from missing legacy keys.
            if "submodel" in call:
                m = _clean_str(call.get("submodel")) or "default"
            else:
                m = _clean_str(call.get("model")) or _clean_str(model_ref.get("submodel"))
                if m is None and a:
                    m, _ = resolve_agent_defaults(a, harness_mode=_clean_str(node.get("harness_mode")))
                m = m or "default"

            if "effort" in call:
                e = _clean_str(call.get("effort")) or "none"
            else:
                e = _clean_str(node.get("effort"))
                if e is None and a and "effort" not in node:
                    _, e = resolve_agent_defaults(a, harness_mode=_clean_str(node.get("harness_mode")))
                e = e or "default"

            row: dict[str, str] = {"agent": a or "default", "model": m, "effort": e}
            if nid is not None and str(nid).strip():
                row = {"node": str(nid).strip(), **row}
            node_rows.append(row)
    elif status in ("running", "waiting", "pending") and not (isinstance(node_execs, list) and node_execs):
        pending_agents = [
            _clean_str(n.get("agent_ref")) or _clean_str((n.get("model") or {}).get("id"))
            for n in nodes
            if n.get("kind") not in ("function", "human")
        ]
        clean_agents = [a for a in pending_agents if a]
        if is_team and struct_id:
            agent_label = f"team:{struct_id} ({', '.join(clean_agents)})" if clean_agents else f"team:{struct_id}"
        else:
            agent_label = ", ".join(clean_agents) if clean_agents else (struct_id or "default")
        return {"agent": agent_label, "model": "pending", "effort": "pending"}
    else:
        for node in nodes:
            if node.get("kind") in ("function", "human"):
                continue
            nid = _clean_str(node.get("id"))
            model_ref = node.get("model") if isinstance(node.get("model"), Mapping) else {}
            a = _clean_str(node.get("agent_ref")) or _clean_str(model_ref.get("id"))
            m = _clean_str(model_ref.get("submodel"))
            if "effort" in node and node["effort"] is None:
                e: Optional[str] = "none"
            else:
                e = _clean_str(node.get("effort"))
            if a and (m is None or (e is None and "effort" not in node)):
                r_sub, r_eff = resolve_agent_defaults(
                    a,
                    harness_mode=_clean_str(node.get("harness_mode")),
                    transport=_clean_str(node.get("transport")),
                    submodel=m,
                    effort=e,
                )
                m = m or r_sub
                if e is None and "effort" not in node:
                    e = r_eff
            row = {"agent": a or "default", "model": m or "default", "effort": e or "default"}
            if nid:
                row = {"node": nid, **row}
            node_rows.append(row)

    if not node_rows and not struct_id:
        return None

    if is_team or len(node_rows) > 1:
        return _build_team_execution(node_rows, team_id=team_hint or struct_id)

    only = node_rows[0]
    return format_execution({
        "agent": only["agent"],
        "model": only["model"],
        "effort": only["effort"],
    })


def allowed_before(work: Any, execution: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """The person's earlier yes for this chat or task, or None. One yes covers every later message (D763) while the agent, model
    and effort are still the ones the person read. "default" names no value, so it never counts as a change: over PC Home a chat
    without a model of its own reads "default" on one side and the real model on the other."""
    prior = work.get("pa_confirmation") if isinstance(work, Mapping) else None
    if not isinstance(prior, Mapping) or prior.get("mode") != "confirmed":
        return None
    if isinstance(prior.get("execution"), Mapping):
        agreed, now = _execution_signature(prior["execution"]), _execution_signature(execution)
        if any(agreed[key] != now[key] and "default" not in (agreed[key], now[key]) for key in ("agent", "model", "effort")):
            return None
    return dict(prior)


def _agreed_execution(record: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """The agent, model and effort the person said yes to. The work starts with exactly these, so a run that has not called a
    model yet reports them instead of "pending" (D763)."""
    agreed = record.get("pa_confirmation")
    execution = agreed.get("execution") if isinstance(agreed, Mapping) else None
    return format_execution(execution) if isinstance(execution, Mapping) else None


def _task_has_runtime_runs(record: Any) -> bool:
    return isinstance(record, Mapping) and isinstance(record.get("runs"), list) and len(record["runs"]) > 0


def execution_from_record(
    record: Any,
    *,
    fallback: Optional[Mapping[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Extract normalized `{agent, model, effort}` (plus `nodes` for teams) from a run, task, or chat record."""
    if not isinstance(record, Mapping):
        return None

    # 1. Raw `run.json` record
    if "call_executions" in record or ("structure" in record and ("node_outputs" in record or "run_id" in record)):
        parsed = _execution_from_run_doc(record)
        if parsed is not None:
            return parsed

    # 2. Task record (`task_*`)
    if isinstance(record.get("assignee"), Mapping) or isinstance(record.get("runs"), list) or (
        isinstance(record.get("id"), str) and record["id"].startswith("task_")
    ):
        assignee = record.get("assignee") if isinstance(record.get("assignee"), Mapping) else {}
        team_id = _clean_str(assignee.get("team_id"))
        agent_id = _clean_str(assignee.get("agent_id"))

        runs = record.get("runs")
        if isinstance(runs, list) and runs:
            # Inspect ONLY the latest attempt (`runs[-1]`), never falling back to older attempts.
            latest = runs[-1] if isinstance(runs[-1], Mapping) else {}
            engine_blk = latest.get("engine") if isinstance(latest.get("engine"), Mapping) else None
            if engine_blk is not None:
                runner = record.get("runner") if isinstance(record.get("runner"), Mapping) else {}
                eng_agent = _clean_str(engine_blk.get("agent")) or _clean_str(runner.get("agent")) or agent_id or "default"
                eng_model = _clean_str(engine_blk.get("model")) or _clean_str(runner.get("model")) or "pending"
                eng_effort = _clean_str(engine_blk.get("effort")) or _clean_str(runner.get("effort")) or "default"
                return format_execution({"agent": eng_agent, "model": eng_model, "effort": eng_effort})
            rid = _clean_str(latest.get("run_id"))
            if rid:
                run_doc = _load_run_doc(rid)
                parsed = _execution_from_run_doc(run_doc, team_hint=team_id) if run_doc is not None else None
                if parsed is not None and parsed["model"] != "pending":
                    return parsed
                pending_agent = f"team:{team_id}" if team_id else (agent_id or "default")
                return _agreed_execution(record) or parsed or {"agent": pending_agent, "model": "pending", "effort": "pending"}

        agreed = _agreed_execution(record)
        if agreed is not None:
            return agreed

        try:
            return resolve_task_execution(dict(record))
        except Exception:  # noqa: BLE001
            pass

        exec_blk = record.get("execution") if isinstance(record.get("execution"), Mapping) else {}
        pick = record.get("pick") if isinstance(record.get("pick"), Mapping) else {}
        requested = record.get("requested") if isinstance(record.get("requested"), Mapping) else {}
        runner = record.get("runner") if isinstance(record.get("runner"), Mapping) else {}
        picked_agent = _clean_str(exec_blk.get("agent")) or _clean_str(exec_blk.get("agent_id")) or agent_id
        picked_model = (
            _clean_str(exec_blk.get("submodel"))
            or _clean_str(pick.get("model"))
            or _clean_str(requested.get("model"))
            or _clean_str(runner.get("model"))
            or _clean_str(exec_blk.get("model"))
        )
        picked_effort = (
            _clean_str(exec_blk.get("effort"))
            or _clean_str(pick.get("effort"))
            or _clean_str(requested.get("effort"))
            or _clean_str(runner.get("effort"))
        )
        if team_id or picked_agent or picked_model or picked_effort:
            return resolve_agent_execution(picked_agent, model=picked_model, effort=picked_effort)

    # 3. Operated chat session document or `bot_view` / `chat_list` row
    if "operator" in record or "session_id" in record or "waiting" in record or (
        "agent" in record and ("queue" in record or "messages" in record or "turns" in record)
    ):
        running = record.get("running")
        if isinstance(running, Mapping):
            run_id = _clean_str(running.get("run_id"))
            run_doc = _load_run_doc(run_id) if run_id else None
            parsed = _execution_from_run_doc(run_doc) if run_doc is not None else None
            if parsed is not None and parsed["model"] != "pending":
                return parsed
            agreed = _agreed_execution(record)
            if agreed is not None or parsed is not None:
                return agreed or parsed
            base = resolve_chat_session_execution(record)
            return {"agent": base["agent"], "model": "pending", "effort": "pending"}

        latest_run_id: Optional[str] = None
        if isinstance(record.get("messages"), list):
            for msg in reversed(record["messages"]):
                if isinstance(msg, Mapping) and _clean_str(msg.get("run_id")):
                    latest_run_id = _clean_str(msg["run_id"])
                    break
        if latest_run_id is not None:
            run_doc = _load_run_doc(latest_run_id)
            if run_doc is not None:
                parsed = _execution_from_run_doc(run_doc)
                if parsed is not None:
                    return parsed
            return {"agent": resolve_chat_session_execution(record)["agent"], "model": "pending", "effort": "pending"}

        return _agreed_execution(record) or resolve_chat_session_execution(record)

    # 4. Pre-stamped execution dict
    exec_blk = record.get("execution")
    if isinstance(exec_blk, Mapping) and any(k in exec_blk for k in ("agent", "agent_id", "model", "submodel", "effort")):
        return format_execution(exec_blk)

    if isinstance(fallback, Mapping):
        return format_execution(fallback)
    return None


def stamp_execution(
    result: Any,
    run: Any = None,
    *,
    caller: Any = None,
    transport: Optional[str] = None,
    fallback: Optional[Mapping[str, Any]] = None,
) -> Any:
    """Attach server-verified `execution` and `report_line` to a result for PA callers without clobbering keys."""
    if not isinstance(result, Mapping):
        return result
    if caller is not None and not is_personal_assistant(caller, transport=transport):
        return result

    existing_exec = result.get("execution") if isinstance(result.get("execution"), Mapping) else None
    exec_info = execution_from_record(run, fallback=fallback) if run is not None else None
    if exec_info is None and existing_exec is not None:
        exec_info = format_execution(existing_exec)
    if exec_info is None:
        exec_info = execution_from_record(result, fallback=fallback)
    if exec_info is None:
        exec_info = format_execution(fallback or {})

    has_authoritative_exec = (
        run is not None
        or exec_info.get("model") == "pending"
        or (existing_exec is not None and ("submodel" in existing_exec or "agent_id" in existing_exec or "team_id" in existing_exec))
    )
    if existing_exec is not None:
        if has_authoritative_exec:
            # Keep non-overlapping task routing keys (`mode`, `submodel`, `transport`, `custom_tag`, etc.)
            # while ensuring resolved PA disclosure fields (`agent`, `model` preferring `submodel`, `effort`, `nodes`) win.
            merged_exec: dict[str, Any] = {**existing_exec, **exec_info}
        else:
            # Preserve every existing non-None key on an already-stamped `result["execution"]` without overwriting.
            merged_exec = {**exec_info, **{k: v for k, v in existing_exec.items() if v is not None}}
    else:
        merged_exec = dict(exec_info)

    report_line = (
        result["report_line"]
        if (run is None and isinstance(result.get("report_line"), str) and result["report_line"].strip())
        else format_report_line(exec_info)
    )
    return {
        **result,
        "execution": merged_exec,
        "report_line": report_line,
    }


def linked_report_execution(
    conn_id: str,
    *,
    in_reply_to: Optional[Mapping[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Resolve verified execution metadata ONLY when `in_reply_to` points to a record owned by `conn_id`.

    Never scans all connection tasks/chats and never guesses from 'latest updated'.
    """
    if not isinstance(in_reply_to, Mapping) or len(in_reply_to) != 1:
        return None

    from backend import chat_operate, reports, tasks

    reply_task_id = _clean_str(in_reply_to.get("task_id"))
    if reply_task_id:
        task = tasks.read_task(reply_task_id)
        if isinstance(task, Mapping) and task.get("connection") == conn_id:
            return execution_from_record(task)
        return None

    reply_session_id = _clean_str(in_reply_to.get("session_id"))
    if reply_session_id:
        conn = tasks.get_connection(conn_id)
        if isinstance(conn, Mapping):
            try:
                doc = chat_operate.read_owned(reply_session_id, dict(conn))
                return execution_from_record(doc)
            except Exception:  # noqa: BLE001
                return None
        return None

    reply_run_id = _clean_str(in_reply_to.get("run_id"))
    if reply_run_id:
        run_doc = _load_run_doc(reply_run_id)
        origin = run_doc.get("origin") if isinstance(run_doc, Mapping) and isinstance(run_doc.get("origin"), Mapping) else {}
        if isinstance(run_doc, Mapping) and origin.get("connection") == conn_id:
            return execution_from_record(run_doc)
        return None

    reply_report_id = _clean_str(in_reply_to.get("report_id"))
    if reply_report_id:
        rep = reports.get_report(reply_report_id)
        if isinstance(rep, Mapping) and rep.get("connection") == conn_id and isinstance(rep.get("execution"), Mapping):
            return format_execution(rep["execution"])
        return None

    return None


# ── Verified workflow runtime stamping (`engine_workflow`) ───────────────────

def _verified_runtime_from_entries(entries: Iterable[Any]) -> tuple[list[str], list[str], list[str], list[dict[str, str]]]:
    agents: list[str] = []
    models: list[str] = []
    efforts: list[str] = []
    node_rows: list[dict[str, str]] = []
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        model_ref = item.get("model_ref") if isinstance(item.get("model_ref"), Mapping) else {}
        agent_val = _verified_runtime_value(item.get("agent_id")) or _verified_runtime_value(item.get("agent"))
        if "submodel" in item or "submodel" in model_ref:
            model_val = _verified_runtime_value(item.get("submodel")) or _verified_runtime_value(
                model_ref.get("submodel")
            )
        else:
            raw_model = item.get("model")
            if isinstance(raw_model, Mapping):
                model_val = _verified_runtime_value(raw_model.get("submodel")) or _verified_runtime_value(
                    raw_model.get("model")
                )
            else:
                model_val = _verified_runtime_value(raw_model)
        effort_val = _verified_runtime_value(item.get("effort"))
        _append_unique(agents, agent_val)
        _append_unique(models, model_val)
        _append_unique(efforts, effort_val)
        if agent_val or model_val or effort_val:
            nid = _clean_str(item.get("node")) or _clean_str(item.get("node_id")) or _clean_str(item.get("id"))
            row: dict[str, str] = {
                "agent": agent_val or "unavailable",
                "model": model_val or "unavailable",
                "effort": effort_val or "unavailable",
            }
            if nid:
                row = {"node": nid, **row}
            node_rows.append(row)
    return agents, models, efforts, node_rows


def _workflow_agent_label(wf_id: Optional[str], agents: list[str]) -> str:
    clean_wf = wf_id[len("workflow:"):] if (wf_id and wf_id.startswith("workflow:")) else wf_id
    if clean_wf and not clean_wf.startswith(("single_", "_")):
        return f"workflow:{clean_wf} ({', '.join(agents)})" if agents else f"workflow:{clean_wf}"
    if agents:
        return ", ".join(agents)
    if clean_wf:
        return f"workflow:{clean_wf}"
    return "unavailable"


def _verified_runtime_from_run_doc(
    run_doc: Mapping[str, Any],
    *,
    workflow_hint: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    calls = run_doc.get("call_executions")
    node_execs = run_doc.get("node_executions")
    if isinstance(calls, list) and calls:
        agents, models, efforts, node_rows = _verified_runtime_from_entries(calls)
    elif isinstance(node_execs, list) and node_execs:
        agents, models, efforts, node_rows = _verified_runtime_from_entries(node_execs)
    else:
        return None
    if not (agents or models or efforts):
        return None
    struct = run_doc.get("structure") if isinstance(run_doc.get("structure"), Mapping) else {}
    meta = struct.get("meta") if isinstance(struct.get("meta"), Mapping) else {}
    wf_id = _verified_runtime_value(workflow_hint) or _verified_runtime_value(meta.get("id"))
    out: dict[str, Any] = {
        "agent": _workflow_agent_label(wf_id, agents),
        "model": ", ".join(models) if models else "unavailable",
        "effort": ", ".join(efforts) if efforts else "unavailable",
    }
    if len(node_rows) > 1:
        out["nodes"] = node_rows[:MAX_EXECUTION_NODES]
        if len(node_rows) > MAX_EXECUTION_NODES:
            out["truncated"] = True
            out["total_nodes"] = len(node_rows)
    return out


def _load_verified_task_run_doc(task_id: str) -> tuple[Optional[Mapping[str, Any]], Optional[str]]:
    try:
        from backend import tasks

        task = tasks.read_task(task_id)
    except Exception:  # noqa: BLE001
        return None, None
    if not isinstance(task, Mapping):
        return None, None
    assignee = task.get("assignee") if isinstance(task.get("assignee"), Mapping) else {}
    team_id = _verified_runtime_value(assignee.get("team_id"))
    runs = task.get("runs")
    if isinstance(runs, list) and runs:
        latest = runs[-1] if isinstance(runs[-1], Mapping) else {}
        rid = _clean_str(latest.get("run_id"))
        if rid:
            run_doc = _load_run_doc(rid)
            if run_doc is not None:
                return run_doc, team_id
    return None, team_id


def verified_workflow_execution(
    result: Mapping[str, Any],
    *,
    workflow_hint: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """Extract verified runtime `{agent, model, effort}` for `engine_workflow` or mark unavailable."""
    wf_id = (
        _verified_runtime_value(result.get("workflow"))
        or _verified_runtime_value(result.get("team_id"))
        or _verified_runtime_value(result.get("teamId"))
        or _verified_runtime_value(workflow_hint)
    )

    for candidate_doc in (result, result.get("run")):
        if isinstance(candidate_doc, Mapping):
            parsed = _verified_runtime_from_run_doc(candidate_doc, workflow_hint=wf_id)
            if parsed is not None:
                verified = parsed["model"] != "unavailable" and parsed["effort"] != "unavailable"
                return parsed, verified

    for raw_ref in (result.get("executionId"), result.get("run_id"), result.get("runId")):
        ref = _clean_str(raw_ref)
        if not ref:
            continue
        if ref.startswith("task_"):
            task_run_doc, task_team = _load_verified_task_run_doc(ref)
            wf_id = wf_id or task_team
            if task_run_doc is not None:
                parsed = _verified_runtime_from_run_doc(task_run_doc, workflow_hint=wf_id)
                if parsed is not None:
                    verified = parsed["model"] != "unavailable" and parsed["effort"] != "unavailable"
                    return parsed, verified
            continue
        run_doc = _load_run_doc(ref)
        if run_doc is not None:
            parsed = _verified_runtime_from_run_doc(run_doc, workflow_hint=wf_id)
            if parsed is not None:
                verified = parsed["model"] != "unavailable" and parsed["effort"] != "unavailable"
                return parsed, verified

    for exec_key in ("runtime_execution", "execution"):
        exec_blk = result.get(exec_key)
        if isinstance(exec_blk, Mapping):
            v_agent = _verified_runtime_value(exec_blk.get("agent")) or _verified_runtime_value(
                exec_blk.get("agent_id")
            )
            v_model = _verified_runtime_value(exec_blk.get("submodel")) or _verified_runtime_value(
                exec_blk.get("model")
            )
            v_effort = _verified_runtime_value(exec_blk.get("effort"))
            if v_agent or v_model or v_effort:
                info: dict[str, Any] = {
                    "agent": v_agent or _workflow_agent_label(wf_id, []),
                    "model": v_model or "unavailable",
                    "effort": v_effort or "unavailable",
                }
                return info, (info["model"] != "unavailable" and info["effort"] != "unavailable")

    steps = result.get("steps")
    if isinstance(steps, list) and steps:
        s_agents, s_models, s_efforts, s_nodes = _verified_runtime_from_entries(steps)
        if s_agents or s_models or s_efforts:
            info = {
                "agent": _workflow_agent_label(wf_id, s_agents),
                "model": ", ".join(s_models) if s_models else "unavailable",
                "effort": ", ".join(s_efforts) if s_efforts else "unavailable",
            }
            if len(s_nodes) > 1:
                info["nodes"] = s_nodes[:MAX_EXECUTION_NODES]
            return info, (info["model"] != "unavailable" and info["effort"] != "unavailable")

    unavailable_info = {
        "agent": _workflow_agent_label(wf_id, []),
        "model": "unavailable",
        "effort": "unavailable",
    }
    return unavailable_info, False


def stamp_workflow_execution(
    result: Any,
    *,
    caller: Any = None,
    transport: Optional[str] = None,
    workflow_hint: Optional[str] = None,
) -> Any:
    """Attach verified runtime execution metadata (or explicit unavailable markers) to `engine_workflow` results."""
    if not isinstance(result, Mapping):
        return result
    if caller is not None and not is_personal_assistant(caller, transport=transport):
        return result
    exec_info, verified = verified_workflow_execution(result, workflow_hint=workflow_hint)
    base_line = format_report_line(exec_info)
    report_line = base_line if verified else f"{base_line} (verified runtime metadata unavailable)"
    return {
        **result,
        "execution": exec_info,
        "execution_verified": verified,
        "report_line": report_line,
    }


def sanitize_execution_for_mcp(raw_exec: Any) -> Optional[dict[str, Any]]:
    """Bound an `execution` dict for MCP wire views while preserving `nodes` and `truncated` metadata."""
    if not isinstance(raw_exec, Mapping):
        return None
    norm = format_execution(raw_exec)
    out: dict[str, Any] = {
        "agent": str(norm["agent"])[:MAX_SUMMARY_FIELD_CHARS],
        "model": str(norm["model"])[:MAX_SUMMARY_FIELD_CHARS],
        "effort": str(norm["effort"])[:MAX_SUMMARY_FIELD_CHARS],
    }
    if any(len(str(norm[k])) > MAX_SUMMARY_FIELD_CHARS for k in ("agent", "model", "effort")):
        out["truncated"] = True
    if isinstance(norm.get("nodes"), list):
        out["nodes"] = [
            {k: str(v)[:120] for k, v in item.items() if k in ("node", "agent", "model", "effort") and isinstance(v, str)}
            for item in norm["nodes"][:MAX_EXECUTION_NODES]
            if isinstance(item, Mapping)
        ]
    if norm.get("truncated") is True:
        out["truncated"] = True
    if isinstance(norm.get("total_nodes"), int):
        out["total_nodes"] = norm["total_nodes"]
    if isinstance(norm.get("summary"), str):
        out["summary"] = norm["summary"][:360]
    return out


def check_team_override_mismatch(
    team_id: Optional[str],
    resolved_exec: Mapping[str, Any],
    *,
    agent: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
) -> Optional[str]:
    """Return an actionable error message if caller-supplied `agent`/`model`/`effort` mismatches a team's saved nodes."""
    wanted_agent = _clean_str(agent)
    wanted_model = _clean_str(model)
    wanted_effort = _clean_str(effort)
    if not (wanted_agent or wanted_model or wanted_effort):
        return None
    base_agent = _clean_str(resolved_exec.get("agent")) or "default"
    base_model = _clean_str(resolved_exec.get("model")) or "default"
    base_effort = _clean_str(resolved_exec.get("effort")) or "default"
    sole_match = bool(team_id and wanted_agent and f"team:{team_id} ({wanted_agent})" == base_agent)
    if (
        (wanted_agent and wanted_agent != base_agent and not sole_match)
        or (wanted_model and wanted_model != base_model)
        or (wanted_effort and wanted_effort != base_effort)
    ):
        return (
            "A team run uses the agents, models and efforts saved on the team's nodes; "
            "update the draft with save_team to change them"
        )
    return None
