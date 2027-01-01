"""Account dependency discovery and explicit rebinding (prop-2026-12-08-3).

Before an account registration is removed or replaced, Nabla inspects every place
that points at that account and could fail run preparation or defaults:
  - Studio agents (schema 2 bindings in ``config/agent-bindings``)
  - Specialized Chat agents (v1 ``base_agent`` in ``config/engine-agents.json``)
  - Teams — including internal/nested teams (``graph.nodes[].agent_ref`` and ``graph.nodes[].pool``)
  - Routines (single-agent ``runner: "agent"`` ``owner.agent_id``)
  - Chat defaults (``registry/settings.json`` ``chat_defaults.agent``)

Indirect dependents (teams and routines relying on an affected Studio/specialized
agent or nested team) are discovered and returned separately so users can see the
full blast radius without conflating direct and indirect references.

Items already orphaned by an earlier deletion or left unbound are discovered through
the same model so users can recover without hand-editing files.

A specialized Chat agent can also move to an account of another company (D848). The row
then says which model it would run there, and the decision carries that model back.

Hard invariants:
  - This module NEVER selects, defaults to, or switches to a replacement account on
    its own. Every rebind requires an explicit ``target_account_id`` supplied by the
    user; leaving an item unbound never falls back to another account.
  - Every rebind batch is validated inside locks against live current state
    (concurrency precondition) and rolled back completely if any write fails.
"""
from __future__ import annotations

import copy
import functools
import logging
import re
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from backend import (
    agent_bindings,
    agent_ids,
    agent_moves,
    agent_specs,
    atomic_io,
    availability,
    chat_engine,
    chat_engines,
    filelock,
    harness_catalog,
    read_scope,
    repository_edit,
    roster,
    storage,
    task_conditions,
)
from backend.automations import authoring as routine_authoring
from backend.automations import chat_runs
from backend.automations import store as routine_store
from backend.schema.validator import validate_structure

_log = logging.getLogger("nabla.account_dependencies")

GROUP_ORDER = ("studio_agents", "teams", "routines", "chat_defaults")
ACTIONS = frozenset({"rebind", "leave_unbound"})
VALID_STATUSES = frozenset({"bound", "missing_account", "unbound"})
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_STALE_CONFLICT_MSG = "Some items changed while this window was open. Review the updated list and try again."


class RebindError(ValueError):
    """Invalid or incompatible account rebind request (maps to HTTP 400)."""


class RebindConflictError(ValueError):
    """Target store changed concurrently or cannot be updated right now (maps to HTTP 409)."""


# ── Human-friendly display helpers (no raw IDs, paths, or unmasked emails) ───
def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).strip()


def _safe_label(value: Any, fallback: str) -> str:
    text = _clean_text(value)
    if not text or _EMAIL_RE.search(text):
        return fallback
    return text


def _provider_name(doc: Optional[dict[str, Any]]) -> str:
    if not isinstance(doc, dict):
        return "Account"
    row = harness_catalog.row_for(doc.get("id"), roster.command_of(doc))
    if isinstance(row, dict) and _clean_text(row.get("name")):
        return _clean_text(row["name"])
    return _safe_label(doc.get("name"), "Account")


def _provider_id(doc: Optional[dict[str, Any]]) -> Optional[str]:
    if not isinstance(doc, dict):
        return None
    row = harness_catalog.row_for(doc.get("id"), roster.command_of(doc))
    if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
        return row["id"]
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    mid = engine.get("model_id")
    return mid if isinstance(mid, str) and mid else None


def _account_display_name(doc: dict[str, Any]) -> str:
    provider = _provider_name(doc)
    acct = doc.get("account") if isinstance(doc.get("account"), dict) else None
    raw_label = _clean_text(acct.get("label")) if acct else ""
    if raw_label and not _EMAIL_RE.search(raw_label):
        if raw_label.lower().startswith(provider.lower()):
            return raw_label
        return f"{provider} · {raw_label}"
    name = _safe_label(doc.get("name"), "")
    if name:
        return name
    return provider


def _account_label(doc: dict[str, Any]) -> str:
    from backend.accounts import names

    raw_label = _clean_text(names.given(doc))
    if raw_label and not _EMAIL_RE.search(raw_label):
        return raw_label
    return "Default"


def _is_primary_account(doc: dict[str, Any]) -> bool:
    """True for a provider's default/primary account registration (no explicit extra account metadata)."""
    if isinstance(doc.get("account"), dict):
        return False
    eng = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    env = eng.get("env") if isinstance(eng.get("env"), dict) else {}
    return not any(env.get(k) for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"))


def _team_display_name(struct: dict[str, Any]) -> str:
    meta = struct.get("meta") if isinstance(struct.get("meta"), dict) else {}
    return _safe_label(meta.get("name"), "Untitled team")


def _is_internal_team(struct: dict[str, Any]) -> bool:
    meta = struct.get("meta") if isinstance(struct.get("meta"), dict) else {}
    return meta.get("group") in storage._INTERNAL_GROUPS


def _node_context(node: dict[str, Any], *, unnamed_index: int, unnamed_total: int, pool: bool = False,
                  internal: bool = False) -> str:
    role = node.get("role") if isinstance(node.get("role"), dict) else {}
    title = _safe_label(role.get("title"), "")
    if title:
        base = f"{title} pool" if pool else title
    elif pool:
        base = "Worker pool" if unnamed_total <= 1 else f"Worker pool {unnamed_index}"
    else:
        base = "Agent step" if unnamed_total <= 1 else f"Agent step {unnamed_index}"
    return f"Nested team · {base}" if internal else base


def _validate_account_id(account_id: Any) -> str:
    if not isinstance(account_id, str) or not roster._ID_RE.fullmatch(account_id):
        raise ValueError("Invalid account identifier")
    return account_id


# ── Compatibility checks (reuse Nabla's real validation gates) ───────────────
def _base_candidates(all_agents: list[dict[str, Any]], *, exclude_account_id: Optional[str] = None,
                     preferred_provider: Optional[str] = None) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for doc in all_agents:
        aid = doc.get("id")
        if not isinstance(aid, str) or not aid or aid == exclude_account_id:
            continue
        if agent_ids.is_reserved(aid):
            continue
        if roster.agent_class(doc) != roster.BASE:
            continue
        if doc.get("enabled") is False:
            continue
        candidates.append(doc)

    def _sort_key(doc: dict[str, Any]) -> tuple[int, int, str, str]:
        pid = _provider_id(doc)
        same = 0 if (preferred_provider and pid == preferred_provider) else 1
        is_additional = 0 if _is_primary_account(doc) else 1
        return (same, is_additional, _account_display_name(doc).lower(), str(doc.get("id") or ""))

    candidates.sort(key=_sort_key)
    return candidates


def _build_replacement_views(candidates: list[dict[str, Any]], *, preferred_provider: Optional[str] = None) -> list[dict[str, Any]]:
    """Build replacement account views with strictly unique human-readable names (no raw IDs or emails)."""
    views: list[dict[str, Any]] = []
    base_names: list[str] = []
    for doc in candidates:
        pid = _provider_id(doc)
        name = _account_display_name(doc)
        base_names.append(name)
        views.append({
            "id": doc["id"],
            "name": name,
            "provider": _provider_name(doc),
            "label": _account_label(doc),
            "enabled": doc.get("enabled") is not False,
            "same_provider": bool(preferred_provider and pid == preferred_provider),
        })

    # Detect case-insensitive name collisions and disambiguate cleanly without technical text.
    buckets: dict[str, list[int]] = {}
    for idx, name in enumerate(base_names):
        buckets.setdefault(name.lower(), []).append(idx)

    used_lower: set[str] = {name.lower() for name, idxs in buckets.items() if len(idxs) == 1}
    for idxs in buckets.values():
        if len(idxs) <= 1:
            continue
        primary_idxs = [i for i in idxs if _is_primary_account(candidates[i])]
        single_primary = primary_idxs[0] if len(primary_idxs) == 1 else None
        slot = 1
        for i in idxs:
            base = base_names[i]
            has_sep = " · " in base
            if i == single_primary:
                candidate_name = f"{base} (Default)" if has_sep else f"{base} · Default"
                if candidate_name.lower() not in used_lower:
                    views[i]["name"] = candidate_name
                    views[i]["label"] = "Default"
                    used_lower.add(candidate_name.lower())
                    continue
            while True:
                if i != single_primary and single_primary is not None and slot == 1:
                    slot = 2
                candidate_name = f"{base} ({slot})" if has_sep else f"{base} · Account {slot}"
                slot += 1
                if candidate_name.lower() not in used_lower:
                    views[i]["name"] = candidate_name
                    views[i]["label"] = f"Account {slot - 1}"
                    used_lower.add(candidate_name.lower())
                    break
    return views


def _studio_agent_accepts(doc: dict[str, Any], cand: dict[str, Any]) -> bool:
    _, problems = agent_specs.check_binding(doc, cand["id"])
    return not problems


def _chat_agent_accepts(doc: dict[str, Any], cand: dict[str, Any]) -> bool:
    # Studio와 Chat 특화 편 모두 동일한 실행 하네스의 로컬 CLI 계정만 고른다.
    return _studio_agent_accepts(doc, cand)


class _ChatMoves:
    """특화 에이전트가 옮겨 갈 수 있는 계정들(D848). 같은 CLI 의 계정에서는 모델이 그대로이고, 다른 회사로 가면 거기서 돌 모델을 함께 말한다. 순위 자료와 모델 행은 한 번만 읽는다."""

    def __init__(self, settings: dict[str, dict[str, Any]]) -> None:
        self._settings, self._pick, self._rows = settings, agent_moves.Picker(), agent_moves.model_rows()

    def plan(self, doc: dict[str, Any], base_id: str, **model: Any) -> agent_moves.Move:
        setting = self._settings.get(doc["id"]) or {}
        return agent_moves.plan(chat_engine._build(doc, setting, self._rows), setting, base_id, pick=self._pick, rows=self._rows, **model)

    def of(self, doc: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any]:
        """목록의 두 칸 - `compatible_account_ids` 와, 모델이 바뀌는 계정마다의 `moves`(`{계정: {model, label, effort}}`)."""
        accounts: list[str] = []
        moves: dict[str, dict[str, Any]] = {}
        for cand in candidates:
            if not _chat_agent_accepts(doc, cand):
                try:
                    move = self.plan(doc, cand["id"])
                except chat_engine.EngineError:
                    continue
                row = self._rows.get(move.after["engine"]["model_id"]) or {}
                moves[cand["id"]] = {"model": move.model, "label": (row.get("submodel_labels") or {}).get(move.model), "effort": move.effort}
            accounts.append(cand["id"])
        return {"compatible_account_ids": accounts, **({"moves": moves} if moves else {})}


def _team_node_accepts(node: dict[str, Any], cand: dict[str, Any]) -> bool:
    if cand.get("enabled") is False or roster.agent_class(cand) != roster.BASE:
        return False
    engine = cand.get("engine") if isinstance(cand.get("engine"), dict) else {}
    if engine.get("wsl_distro") and (node.get("harness_mode") == "isolated" or (node.get("transport") or "headless") == "headless"):
        return False
    if cand.get("surface") == "pty" and not engine.get("headless") and (node.get("transport") or "headless") != "pty":
        return False
    return True


def _chat_usable_ids(all_agents: list[dict[str, Any]]) -> set[str]:
    """Return base account IDs that can genuinely run in Chat (driver, Use in Chat, setup, model)."""
    by_id = {a["id"]: a for a in all_agents if isinstance(a, dict) and isinstance(a.get("id"), str)}
    installed = {
        row["agentId"]: row
        for row in chat_engines.chat_installed()
        if isinstance(row, dict) and isinstance(row.get("agentId"), str)
    }
    usable: set[str] = set()
    for aid, row in installed.items():
        if row.get("refusal") is not None:
            continue
        doc = by_id.get(aid)
        if doc is None or doc.get("enabled") is False or roster.agent_class(doc) != roster.BASE:
            continue
        if chat_engine.basic_target(doc)["refusal"] is None:
            usable.add(aid)
    return usable


def _routine_accepts(cand: dict[str, Any], chat: Optional[dict[str, Any]] = None) -> bool:
    """A routine that runs in Chat needs an account that has its model and effort there."""
    if cand.get("enabled") is False or roster.agent_class(cand) != roster.BASE:
        return False
    if chat is None:
        return routine_authoring.agent_problem(cand["id"]) is None
    return chat_runs.agent_problem(cand["id"])[0] is None and task_conditions.pick_problem(cand["id"], chat) is None


def _read_all_structures() -> list[dict[str, Any]]:
    """Load every readable team structure, including internal/nested teams."""
    out: list[dict[str, Any]] = []
    for rec in storage._load_all_structures().values():
        struct = rec.get("struct") if isinstance(rec, dict) else None
        if isinstance(struct, dict) and storage.graph_readable(struct.get("graph")):
            out.append(struct)
    out.sort(key=lambda s: (_team_display_name(s).lower(), str((s.get("meta") or {}).get("id") or "")))
    return out


def _structure_record(sid: str) -> Optional[dict[str, Any]]:
    rec = storage._load_all_structures().get(sid)
    if not isinstance(rec, dict):
        return None
    struct = rec.get("struct")
    if not isinstance(struct, dict) or not storage.graph_readable(struct.get("graph")):
        return None
    return rec


def _empty_counts() -> dict[str, int]:
    return {group: 0 for group in GROUP_ORDER}


def _count_groups(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = _empty_counts()
    for item in items:
        group = item.get("group")
        if group in counts:
            counts[group] += 1
    return counts


# ── Reference ID encoding (opaque API identifiers, never rendered in UI) ─────
def _ref_studio_agent(agent_id: str) -> str:
    return f"studio_agent:{agent_id}"


def _ref_chat_agent(agent_id: str) -> str:
    return f"chat_agent:{agent_id}"


def _ref_team_node(team_id: str, node_id: str) -> str:
    return f"team_node:{team_id}:{node_id}"


def _ref_team_pool(team_id: str, node_id: str, member_id: str) -> str:
    return f"team_pool:{team_id}:{node_id}:{member_id}"


def _ref_routine(routine_id: str) -> str:
    return f"routine:{routine_id}"


REF_CHAT_DEFAULT = "chat_default:agent"


def _parse_ref_id(ref_id: Any) -> tuple[str, tuple[str, ...]]:
    if not isinstance(ref_id, str) or not ref_id:
        raise RebindError("Each decision must include a valid item reference")
    parts = ref_id.split(":")
    kind = parts[0]
    if kind == "studio_agent" and len(parts) == 2 and parts[1]:
        return kind, (parts[1],)
    if kind == "chat_agent" and len(parts) == 2 and parts[1]:
        return kind, (parts[1],)
    if kind == "team_node" and len(parts) == 3 and parts[1] and parts[2]:
        return kind, (parts[1], parts[2])
    if kind == "team_pool" and len(parts) == 4 and parts[1] and parts[2] and parts[3]:
        return kind, (parts[1], parts[2], parts[3])
    if kind == "routine" and len(parts) == 2 and parts[1]:
        return kind, (parts[1],)
    if ref_id == REF_CHAT_DEFAULT:
        return "chat_default", ("agent",)
    raise RebindError("Unknown dependency item reference")


# ── Indirect dependent discovery (teams/routines/chat_defaults relying on affected items) ─
def agent_dependents(agent_id: str, structures: list[dict], routines: list[dict]) -> list[dict]:
    """에이전트를 지우면 멈추는 팀(중첩 포함)과 루틴. 계정 이동 때와 같은 참조만 따라간다."""
    agent = {"kind": "chat_agent", "ref_id": _ref_chat_agent(agent_id), "name": agent_id}
    rows = _discover_indirect_dependents([agent], structures, routines)
    return [{"kind": row["kind"], "name": row["name"], "ref": row["ref_id"]} for row in rows]


def _discover_indirect_dependents(
    direct_dependencies: list[dict[str, Any]],
    structures: list[dict[str, Any]],
    routines: list[dict[str, Any]],
    chat_defaults: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Find teams, routines, and Chat defaults indirectly affected through affected Studio/Chat agents or nested teams."""
    affected_custom: dict[str, tuple[str, str]] = {}
    affected_teams: dict[str, tuple[str, str]] = {}

    for dep in direct_dependencies:
        kind = dep.get("kind")
        ref_id = dep.get("ref_id") or ""
        name = dep.get("name") or ""
        if kind in ("studio_agent", "chat_agent"):
            _, args = _parse_ref_id(ref_id)
            affected_custom[args[0]] = (ref_id, name)
        elif kind in ("team_node", "team_pool"):
            _, args = _parse_ref_id(ref_id)
            affected_teams.setdefault(args[0], (ref_id, name))

    indirect: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(item: dict[str, Any]) -> None:
        if item["ref_id"] not in seen:
            seen.add(item["ref_id"])
            indirect.append(item)

    # 1. Teams directly referencing an affected Studio or specialized Chat agent.
    if affected_custom:
        for struct in structures:
            sid = struct["meta"]["id"]
            sname = _team_display_name(struct)
            internal = _is_internal_team(struct)
            nodes = (struct.get("graph") or {}).get("nodes") or []
            for node in nodes:
                if not isinstance(node, dict) or not isinstance(node.get("id"), str):
                    continue
                nid = node["id"]
                ref = node.get("agent_ref")
                if isinstance(ref, str) and ref in affected_custom:
                    via_ref, via_name = affected_custom[ref]
                    step_label = _node_context(node, unnamed_index=1, unnamed_total=1, pool=False, internal=internal)
                    _add({
                        "ref_id": f"indirect:team_node:{sid}:{nid}:{ref}",
                        "kind": "team",
                        "name": sname,
                        "via_name": via_name,
                        "via_ref_id": via_ref,
                        "context": f"{step_label} · via {via_name}",
                    })
                    affected_teams.setdefault(sid, (via_ref, sname))
                pool = node.get("pool")
                if isinstance(pool, list):
                    for member in dict.fromkeys(pool):
                        if isinstance(member, str) and member in affected_custom:
                            via_ref, via_name = affected_custom[member]
                            step_label = _node_context(node, unnamed_index=1, unnamed_total=1, pool=True, internal=internal)
                            _add({
                                "ref_id": f"indirect:team_pool:{sid}:{nid}:{member}",
                                "kind": "team",
                                "name": sname,
                                "via_name": via_name,
                                "via_ref_id": via_ref,
                                "context": f"{step_label} · via {via_name}",
                            })
                            affected_teams.setdefault(sid, (via_ref, sname))

    # 2. Outer teams nesting an affected team (`kind: "org"` / `org_ref`), transitively.
    changed = True
    while changed and affected_teams:
        changed = False
        for struct in structures:
            sid = struct["meta"]["id"]
            sname = _team_display_name(struct)
            internal = _is_internal_team(struct)
            nodes = (struct.get("graph") or {}).get("nodes") or []
            for node in nodes:
                if not isinstance(node, dict) or not isinstance(node.get("id"), str):
                    continue
                if node.get("kind") != "org":
                    continue
                org_ref = node.get("org_ref")
                if isinstance(org_ref, str) and org_ref in affected_teams and org_ref != sid:
                    via_ref, via_name = affected_teams[org_ref]
                    step_label = _node_context(node, unnamed_index=1, unnamed_total=1, pool=False, internal=internal)
                    item_ref = f"indirect:nested_team:{sid}:{node['id']}:{org_ref}"
                    if item_ref not in seen:
                        _add({
                            "ref_id": item_ref,
                            "kind": "team",
                            "name": sname,
                            "via_name": via_name,
                            "via_ref_id": via_ref,
                            "context": f"{step_label} · via {via_name}",
                        })
                    if sid not in affected_teams:
                        affected_teams[sid] = (via_ref, sname)
                        changed = True

    # 3. Routines relying on an affected Studio/Chat agent OR an affected team.
    for defn in routines:
        rid = defn.get("id")
        if not isinstance(rid, str) or not rid:
            continue
        rname = _safe_label(defn.get("name"), "Untitled routine")
        owner = defn.get("owner") if isinstance(defn.get("owner"), dict) else {}
        if routine_authoring.is_agent_routine(defn):
            aid = owner.get("agent_id")
            if isinstance(aid, str) and aid in affected_custom:
                via_ref, via_name = affected_custom[aid]
                _add({
                    "ref_id": f"indirect:routine:{rid}",
                    "kind": "routine",
                    "name": rname,
                    "via_name": via_name,
                    "via_ref_id": via_ref,
                    "context": f"Scheduled routine · via {via_name}",
                })
        elif isinstance(owner.get("team_id"), str) and owner["team_id"] in affected_teams:
            via_ref, via_name = affected_teams[owner["team_id"]]
            _add({
                "ref_id": f"indirect:routine:{rid}",
                "kind": "routine",
                "name": rname,
                "via_name": via_name,
                "via_ref_id": via_ref,
                "context": f"Team routine · via {via_name}",
            })

    # 4. Chat default pointing at an affected Studio or specialized Chat agent.
    default_agent = chat_defaults.get("agent") if isinstance(chat_defaults, dict) else None
    if isinstance(default_agent, str) and default_agent in affected_custom:
        via_ref, via_name = affected_custom[default_agent]
        _add({
            "ref_id": f"indirect:chat_default:{default_agent}",
            "kind": "chat_default",
            "name": "Chat default",
            "via_name": via_name,
            "via_ref_id": via_ref,
            "context": f"Default account for new chats · via {via_name}",
        })

    return indirect


# ── Discovery ────────────────────────────────────────────────────────────────
def inspect_account(account_id: str) -> dict[str, Any]:
    """Return every dependency pointing at ``account_id`` and available replacement accounts.

    Works whether ``account_id`` still exists (pre-delete / pre-replace) or was already removed.
    """
    account_id = _validate_account_id(account_id)
    with read_scope.scope():
        all_agents = roster.list_agents()
        source_doc = next((a for a in all_agents if a.get("id") == account_id), None)
        preferred_provider = _provider_id(source_doc)
        candidates = _base_candidates(all_agents, exclude_account_id=account_id, preferred_provider=preferred_provider)
        engine_settings = chat_engine.read_settings()
        routine_ok = {c["id"] for c in candidates if _routine_accepts(c)}
        chat_usable = _chat_usable_ids(all_agents)
        chat_default_ok = [c["id"] for c in candidates if c["id"] in chat_usable]
        structures = _read_all_structures()
        routines = routine_store.list_definitions()
        chat_moves = functools.cache(lambda: _ChatMoves(engine_settings))      # 특화 에이전트가 하나도 없으면 읽지 않는다

        dependencies: list[dict[str, Any]] = []

        # 1. Studio agents (schema 2) and specialized v1 Chat agents
        for doc in all_agents:
            aid = doc.get("id")
            if not isinstance(aid, str) or aid == account_id:
                continue
            if roster.is_custom_spec(doc):
                binding = agent_bindings.get(aid)
                if binding and binding.get("base_agent") == account_id:
                    compat = [c["id"] for c in candidates if _studio_agent_accepts(doc, c)]
                    dependencies.append({
                        "ref_id": _ref_studio_agent(aid),
                        "kind": "studio_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Custom agent"),
                        "context": "Studio agent",
                        "status": "bound" if source_doc is not None else "missing_account",
                        "current_account_id": account_id,
                        "can_unbind": True,
                        "compatible_account_ids": compat,
                    })
            elif roster.agent_class(doc) == roster.CUSTOM:
                setting = engine_settings.get(aid) or {}
                if setting.get("base_agent") == account_id:
                    dependencies.append({
                        "ref_id": _ref_chat_agent(aid),
                        "kind": "chat_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Specialized agent"),
                        "context": "Specialized agent",
                        "status": "bound" if source_doc is not None else "missing_account",
                        "current_account_id": account_id,
                        "can_unbind": True,
                        **chat_moves().of(doc, candidates),
                    })

        # 2. Teams (direct node agent_ref and template pool members, including internal teams)
        for struct in structures:
            sid = struct["meta"]["id"]
            sname = _team_display_name(struct)
            internal = _is_internal_team(struct)
            nodes = (struct.get("graph") or {}).get("nodes") or []
            unnamed_nodes = [
                n for n in nodes
                if isinstance(n, dict) and n.get("agent_ref") == account_id
                and not _safe_label((n.get("role") or {}).get("title") if isinstance(n.get("role"), dict) else None, "")
            ]
            unnamed_pools = [
                n for n in nodes
                if isinstance(n, dict) and isinstance(n.get("pool"), list) and account_id in n["pool"]
                and not _safe_label((n.get("role") or {}).get("title") if isinstance(n.get("role"), dict) else None, "")
            ]
            node_idx = 0
            pool_idx = 0
            for node in nodes:
                if not isinstance(node, dict) or not isinstance(node.get("id"), str):
                    continue
                nid = node["id"]
                role = node.get("role") if isinstance(node.get("role"), dict) else {}
                has_title = bool(_safe_label(role.get("title"), ""))
                if node.get("agent_ref") == account_id:
                    if not has_title:
                        node_idx += 1
                    compat = [c["id"] for c in candidates if _team_node_accepts(node, c)]
                    dependencies.append({
                        "ref_id": _ref_team_node(sid, nid),
                        "kind": "team_node",
                        "group": "teams",
                        "name": sname,
                        "context": _node_context(node, unnamed_index=node_idx, unnamed_total=len(unnamed_nodes), pool=False, internal=internal),
                        "status": "bound" if source_doc is not None else "missing_account",
                        "current_account_id": account_id,
                        "can_unbind": False,
                        "compatible_account_ids": compat,
                    })
                pool = node.get("pool")
                if isinstance(pool, list) and account_id in pool:
                    if not has_title:
                        pool_idx += 1
                    compat = [c["id"] for c in candidates if _team_node_accepts(node, c)]
                    dependencies.append({
                        "ref_id": _ref_team_pool(sid, nid, account_id),
                        "kind": "team_pool",
                        "group": "teams",
                        "name": sname,
                        "context": _node_context(node, unnamed_index=pool_idx, unnamed_total=len(unnamed_pools), pool=True, internal=internal),
                        "status": "bound" if source_doc is not None else "missing_account",
                        "current_account_id": account_id,
                        "can_unbind": False,
                        "compatible_account_ids": compat,
                    })

        # 3. Routines (single-agent routines)
        for defn in routines:
            if not routine_authoring.is_agent_routine(defn):
                continue
            if defn["owner"]["agent_id"] != account_id:
                continue
            chat = chat_runs.chat_of(defn)
            compat = [c["id"] for c in candidates if (c["id"] in routine_ok if chat is None else _routine_accepts(c, chat))]
            dependencies.append({
                "ref_id": _ref_routine(defn["id"]),
                "kind": "routine",
                "group": "routines",
                "name": _safe_label(defn.get("name"), "Untitled routine"),
                "context": "Scheduled routine",
                "status": "bound" if source_doc is not None else "missing_account",
                "current_account_id": account_id,
                "can_unbind": False,
                "compatible_account_ids": compat,
            })

        # 4. Chat defaults
        chat_defaults = storage.app_settings().get("chat_defaults") or {}
        if chat_defaults.get("agent") == account_id:
            dependencies.append({
                "ref_id": REF_CHAT_DEFAULT,
                "kind": "chat_default",
                "group": "chat_defaults",
                "name": "Chat default",
                "context": "Default account for new chats",
                "status": "bound" if source_doc is not None else "missing_account",
                "current_account_id": account_id,
                "can_unbind": True,
                "compatible_account_ids": chat_default_ok,
            })

        indirect = _discover_indirect_dependents(dependencies, structures, routines, chat_defaults)
        account_info = {
            "id": account_id,
            "name": _account_display_name(source_doc) if source_doc else "Removed account",
            "provider": _provider_name(source_doc) if source_doc else "Account",
            "exists": source_doc is not None,
            "enabled": bool(source_doc and source_doc.get("enabled") is not False),
        }
        return {
            "account": account_info,
            "dependencies": dependencies,
            "indirect_dependencies": indirect,
            "replacement_accounts": _build_replacement_views(candidates, preferred_provider=preferred_provider),
            "total": len(dependencies),
            "indirect_total": len(indirect),
            "counts": _count_groups(dependencies),
        }


def inspect_orphans() -> dict[str, Any]:
    """Discover all items already orphaned by a previous deletion or left unbound."""
    with read_scope.scope():
        all_agents = roster.list_agents()
        known_ids = {a["id"] for a in all_agents if isinstance(a.get("id"), str)}
        candidates = _base_candidates(all_agents)
        engine_settings = chat_engine.read_settings()
        structures = _read_all_structures()
        routines = routine_store.list_definitions()

        # 고아가 있을 때만 필요한 판정이다 - 에이전트마다 로그인 · 계정을 재어 이 읽기 시간의 거의 전부였다(화면은 이 목록을 열 때마다 읽는다)
        @functools.cache
        def model_ids() -> frozenset[str]:
            return frozenset(m["id"] for m in storage.list_models() if isinstance(m, dict) and m.get("id"))

        @functools.cache
        def routine_ok() -> frozenset[str]:
            return frozenset(c["id"] for c in candidates if _routine_accepts(c))

        @functools.cache
        def chat_usable() -> frozenset[str]:
            return frozenset(_chat_usable_ids(all_agents))

        @functools.cache
        def chat_moves() -> _ChatMoves:
            return _ChatMoves(engine_settings)

        def is_missing(member: Any) -> bool:
            return isinstance(member, str) and bool(member) and member not in known_ids and member not in model_ids()

        dependencies: list[dict[str, Any]] = []

        # 1. Studio agents & specialized Chat agents
        for doc in all_agents:
            aid = doc.get("id")
            if not isinstance(aid, str):
                continue
            if roster.is_custom_spec(doc):
                binding = agent_bindings.get(aid)
                if binding is None:
                    compat = [c["id"] for c in candidates if _studio_agent_accepts(doc, c)]
                    dependencies.append({
                        "ref_id": _ref_studio_agent(aid),
                        "kind": "studio_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Custom agent"),
                        "context": "No account assigned",
                        "status": "unbound",
                        "current_account_id": None,
                        "can_unbind": False,
                        "compatible_account_ids": compat,
                    })
                elif binding.get("base_agent") not in known_ids:
                    compat = [c["id"] for c in candidates if _studio_agent_accepts(doc, c)]
                    dependencies.append({
                        "ref_id": _ref_studio_agent(aid),
                        "kind": "studio_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Custom agent"),
                        "context": "Account removed",
                        "status": "missing_account",
                        "current_account_id": binding.get("base_agent"),
                        "can_unbind": True,
                        "compatible_account_ids": compat,
                    })
            elif roster.agent_class(doc) == roster.CUSTOM:
                setting = engine_settings.get(aid) or {}
                base_id = setting.get("base_agent")
                if setting.get("base_agent_unbound") is True and not base_id:
                    dependencies.append({
                        "ref_id": _ref_chat_agent(aid),
                        "kind": "chat_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Specialized agent"),
                        "context": "No account assigned",
                        "status": "unbound",
                        "current_account_id": None,
                        "can_unbind": False,
                        **chat_moves().of(doc, candidates),
                    })
                elif isinstance(base_id, str) and base_id and base_id not in known_ids:
                    dependencies.append({
                        "ref_id": _ref_chat_agent(aid),
                        "kind": "chat_agent",
                        "group": "studio_agents",
                        "name": _safe_label(doc.get("name"), "Specialized agent"),
                        "context": "Account removed",
                        "status": "missing_account",
                        "current_account_id": base_id,
                        "can_unbind": True,
                        **chat_moves().of(doc, candidates),
                    })

        # 2. Teams with missing agent_ref or missing pool entries (including internal teams)
        for struct in structures:
            sid = struct["meta"]["id"]
            sname = _team_display_name(struct)
            internal = _is_internal_team(struct)
            nodes = (struct.get("graph") or {}).get("nodes") or []
            unnamed_nodes = [
                n for n in nodes
                if isinstance(n, dict) and isinstance(n.get("agent_ref"), str) and n["agent_ref"]
                and n["agent_ref"] not in known_ids
                and not _safe_label((n.get("role") or {}).get("title") if isinstance(n.get("role"), dict) else None, "")
            ]
            unnamed_pools = [
                n for n in nodes
                if isinstance(n, dict) and isinstance(n.get("pool"), list)
                and any(is_missing(m) for m in n["pool"])
                and not _safe_label((n.get("role") or {}).get("title") if isinstance(n.get("role"), dict) else None, "")
            ]
            node_idx = 0
            pool_idx = 0
            for node in nodes:
                if not isinstance(node, dict) or not isinstance(node.get("id"), str):
                    continue
                nid = node["id"]
                role = node.get("role") if isinstance(node.get("role"), dict) else {}
                has_title = bool(_safe_label(role.get("title"), ""))
                ref = node.get("agent_ref")
                if isinstance(ref, str) and ref and ref not in known_ids:
                    if not has_title:
                        node_idx += 1
                    label = _node_context(node, unnamed_index=node_idx, unnamed_total=len(unnamed_nodes), pool=False, internal=internal)
                    compat = [c["id"] for c in candidates if _team_node_accepts(node, c)]
                    dependencies.append({
                        "ref_id": _ref_team_node(sid, nid),
                        "kind": "team_node",
                        "group": "teams",
                        "name": sname,
                        "context": f"{label} · Account removed",
                        "status": "missing_account",
                        "current_account_id": ref,
                        "can_unbind": False,
                        "compatible_account_ids": compat,
                    })
                pool = node.get("pool")
                if isinstance(pool, list):
                    missing_members = [m for m in dict.fromkeys(pool) if is_missing(m)]
                    if missing_members and not has_title:
                        pool_idx += 1
                    for member in missing_members:
                        label = _node_context(node, unnamed_index=pool_idx, unnamed_total=len(unnamed_pools), pool=True, internal=internal)
                        compat = [c["id"] for c in candidates if _team_node_accepts(node, c)]
                        dependencies.append({
                            "ref_id": _ref_team_pool(sid, nid, member),
                            "kind": "team_pool",
                            "group": "teams",
                            "name": sname,
                            "context": f"{label} · Account removed",
                            "status": "missing_account",
                            "current_account_id": member,
                            "can_unbind": False,
                            "compatible_account_ids": compat,
                        })

        # 3. Routines pointing at missing agents
        for defn in routines:
            if not routine_authoring.is_agent_routine(defn):
                continue
            owner_id = defn["owner"]["agent_id"]
            if owner_id not in known_ids:
                chat = chat_runs.chat_of(defn)
                compat = [c["id"] for c in candidates if (c["id"] in routine_ok() if chat is None else _routine_accepts(c, chat))]
                dependencies.append({
                    "ref_id": _ref_routine(defn["id"]),
                    "kind": "routine",
                    "group": "routines",
                    "name": _safe_label(defn.get("name"), "Untitled routine"),
                    "context": "Account removed",
                    "status": "missing_account",
                    "current_account_id": owner_id,
                    "can_unbind": False,
                    "compatible_account_ids": compat,
                })

        # 4. Chat defaults pointing at a removed account or left unbound in agent mode
        chat_defaults = storage.app_settings().get("chat_defaults") or {}
        default_agent = chat_defaults.get("agent")
        if isinstance(default_agent, str) and default_agent and default_agent not in known_ids:
            dependencies.append({
                "ref_id": REF_CHAT_DEFAULT,
                "kind": "chat_default",
                "group": "chat_defaults",
                "name": "Chat default",
                "context": "Default account removed",
                "status": "missing_account",
                "current_account_id": default_agent,
                "can_unbind": True,
                "compatible_account_ids": [c["id"] for c in candidates if c["id"] in chat_usable()],
            })
        elif chat_defaults.get("mode") == "agent" and not default_agent:
            dependencies.append({
                "ref_id": REF_CHAT_DEFAULT,
                "kind": "chat_default",
                "group": "chat_defaults",
                "name": "Chat default",
                "context": "No default account selected",
                "status": "unbound",
                "current_account_id": None,
                "can_unbind": False,
                "compatible_account_ids": [c["id"] for c in candidates if c["id"] in chat_usable()],
            })

        indirect = _discover_indirect_dependents(dependencies, structures, routines, chat_defaults)
        return {
            "dependencies": dependencies,
            "indirect_dependencies": indirect,
            "replacement_accounts": _build_replacement_views(candidates),
            "total": len(dependencies),
            "indirect_total": len(indirect),
            "counts": _count_groups(dependencies),
        }


def unexpected_dependents(account_id: str, allowed_skip_refs: Any = ()) -> list[dict[str, Any]]:
    """Return direct dependents of ``account_id`` not listed in ``allowed_skip_refs``.

    Used at delete time inside locks to prevent silent creation of new orphans if
    another item was attached to ``account_id`` after the user ran the inspector.
    """
    skip = {str(ref) for ref in (allowed_skip_refs or ()) if isinstance(ref, str)}
    report = inspect_account(account_id)
    return [dep for dep in report["dependencies"] if dep["ref_id"] not in skip]


# ── Explicit rebinding (atomic, optimistic-concurrency checked, never auto-switches) ──
def _validate_target(target_id: Any, *, source_account_id: Optional[str]) -> dict[str, Any]:
    if not isinstance(target_id, str) or not target_id.strip():
        raise RebindError("Choose a replacement account explicitly before rebinding")
    if not roster._ID_RE.fullmatch(target_id):
        raise RebindError("Selected replacement account is not valid")
    if source_account_id and target_id == source_account_id:
        raise RebindError("Choose a different account than the one being removed or replaced")
    target = roster.get_agent(target_id)
    if target is None:
        raise RebindError("Selected replacement account is not registered")
    if target.get("enabled") is False:
        raise RebindError("Selected replacement account is turned off")
    if roster.agent_class(target) != roster.BASE:
        raise RebindError("Choose an installed account as the replacement")
    return target


def _apply_node_rebind(node: dict[str, Any], target: dict[str, Any]) -> None:
    """Update a team node's ``agent_ref`` and clear a stale inline model from a different harness."""
    node["agent_ref"] = target["id"]
    inline_model = node.get("model")
    target_model = agent_specs.base_model_id(target)
    if isinstance(inline_model, dict) and inline_model.get("id") and target_model and inline_model.get("id") != target_model:
        node.pop("model", None)


def _apply_pool_rebind(node: dict[str, Any], old_member: str, target_id: str) -> None:
    pool = node.get("pool")
    if not isinstance(pool, list) or old_member not in pool:
        raise RebindConflictError(_STALE_CONFLICT_MSG)
    replaced: list[str] = []
    for entry in pool:
        value = target_id if entry == old_member else entry
        if value not in replaced:
            replaced.append(value)
    node["pool"] = replaced


def _is_missing_agent_error(error: str) -> bool:
    return "is not in registry/roster/" in error or "is neither an agent in registry/roster/" in error


def _snapshot_file(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _restore_file(path: Path, raw: Optional[bytes]) -> None:
    if raw is None:
        atomic_io.unlink(path, missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_io.write_bytes(path, raw)


def _check_expected(live_account_id: Optional[str], live_status: str, item: dict[str, Any]) -> None:
    if item["has_expected_account"] and live_account_id != item["expected_account_id"]:
        raise RebindConflictError(_STALE_CONFLICT_MSG)
    if item["expected_status"] is not None and live_status != item["expected_status"]:
        raise RebindConflictError(_STALE_CONFLICT_MSG)


@contextmanager
def mutation_locks(*, routines: bool, settings: bool):
    """Routine 작성의 정의 잠금 → Repository → Settings 순서를 공유한다.

    정의를 검사하는 작성 경로도 Repository 읽기 잠금을 잡으므로 역순은 금지다.
    개별 Routine의 run 및 history 잠금은 이 문 안쪽에 둔다.
    """
    with ExitStack() as locks:
        if routines:
            locks.enter_context(routine_store.definitions_lock())
        locks.enter_context(repository_edit.transaction())
        if settings:
            if not storage._SETTINGS_LOCK.acquire(timeout=filelock._TIMEOUT_SEC):
                raise TimeoutError("Settings are being edited. Try again")
            locks.callback(storage._SETTINGS_LOCK.release)
        yield


def apply_rebind(decisions: Any, *, source_account_id: Optional[str] = None) -> dict[str, Any]:
    """Apply explicit user rebinding decisions atomically.

    Every item in ``decisions`` must specify ``ref_id`` and ``action`` (``rebind`` or
    ``leave_unbound``), plus ``expected_account_id`` (or inherit ``source_account_id``)
    so stale inspector views never silently overwrite concurrent edits.

    Rebinding requires an explicit ``target_account_id`` and never falls back to another
    account automatically. ``leave_unbound`` is accepted ONLY for items that truly support
    remaining unbound. If any item cannot be applied (including a running routine or I/O
    failure), every earlier write in the batch is rolled back before returning an error.
    """
    if source_account_id is not None:
        source_account_id = _validate_account_id(source_account_id)
    if not isinstance(decisions, list):
        raise RebindError("decisions must be a list")
    if not decisions:
        return {"updated": [], "left_unbound": [], "rebound_count": 0, "left_unbound_count": 0}

    parsed_decisions: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    for row in decisions:
        if not isinstance(row, dict):
            raise RebindError("Each decision must be an object")
        ref_id = row.get("ref_id")
        kind, args = _parse_ref_id(ref_id)
        if ref_id in seen_refs:
            raise RebindError("Duplicate decision for the same item")
        seen_refs.add(ref_id)
        action = row.get("action")
        if action not in ACTIONS:
            raise RebindError("Decision action must be 'rebind' or 'leave_unbound'")
        target_id = row.get("target_account_id")
        if action == "rebind":
            if not isinstance(target_id, str) or not target_id.strip():
                raise RebindError("Rebinding requires an explicit replacement account")
        elif target_id is not None:
            raise RebindError("Leave unbound cannot include a replacement account")

        has_expected_account = "expected_account_id" in row
        if has_expected_account:
            exp_acct = row.get("expected_account_id")
            if exp_acct is not None and not isinstance(exp_acct, str):
                raise RebindError("expected_account_id must be a string or null")
        elif source_account_id is not None:
            has_expected_account = True
            exp_acct = source_account_id
        else:
            raise RebindError("Each decision must include expected_account_id to prevent overwriting concurrent changes")

        exp_status = row.get("expected_status")
        if exp_status is not None and exp_status not in VALID_STATUSES:
            raise RebindError("expected_status is not valid")

        # 화면이 보여 준 모델이다 - 다시 고르면 그사이 바뀐 사용량 때문에 사람이 본 것과 다른 모델로 옮길 수 있다
        if any(row.get(key) is not None and not isinstance(row[key], str) for key in ("model", "effort")):
            raise RebindError("model and effort must be names")

        parsed_decisions.append({
            "ref_id": ref_id,
            "kind": kind,
            "args": args,
            "action": action,
            "target_id": target_id,
            "model": row.get("model"),
            "effort": row.get("effort"),
            "has_expected_account": has_expected_account,
            "expected_account_id": exp_acct,
            "expected_status": exp_status,
        })

    routine_ids = sorted({item["args"][0] for item in parsed_decisions if item["kind"] == "routine"})
    has_chat_default = any(item["kind"] == "chat_default" for item in parsed_decisions)
    has_chat_agent = any(item["kind"] == "chat_agent" for item in parsed_decisions)
    updated: list[dict[str, Any]] = []
    left_unbound: list[dict[str, Any]] = []

    with mutation_locks(routines=bool(routine_ids), settings=has_chat_default), ExitStack() as locks:
        if has_chat_agent:
            locks.enter_context(chat_engine.settings_lock())
        if routine_ids:
            for rid in routine_ids:
                try:
                    locks.enter_context(routine_authoring._idle(rid))
                except ValueError as exc:
                    raise RebindConflictError(str(exc)) from None
            # 이벤트 잠금은 모든 회차 잠금 다음에 잡는다. 잠그는 차례가 늘 같아야 서로를 기다리다 멈추지 않는다.
            for rid in routine_ids:
                locks.enter_context(routine_store.events_lock(rid))

        all_agents = roster.list_agents()
        known_ids = {a["id"] for a in all_agents if isinstance(a.get("id"), str)}
        need_chat_usable = any(item["kind"] == "chat_default" and item["action"] == "rebind" for item in parsed_decisions)
        chat_usable = _chat_usable_ids(all_agents) if need_chat_usable else set()
        effective_now = routine_authoring.clock()

        # Phase 1: validate every decision & live concurrency precondition BEFORE mutating any file.
        studio_ops: list[tuple[str, str, str, Optional[str], Optional[dict[str, Any]]]] = []
        chat_agent_ops: list[tuple[str, str, str, Optional[str], Optional[agent_moves.Move]]] = []
        chat_moves: Optional[_ChatMoves] = None
        team_plans: dict[str, list[dict[str, Any]]] = {}
        chat_default_op: Optional[tuple[str, Optional[str], dict[str, Any]]] = None
        routine_ops: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = []

        engine_settings_cache: Optional[dict[str, dict[str, Any]]] = None

        for item in parsed_decisions:
            kind = item["kind"]
            args = item["args"]
            action = item["action"]
            ref_id = item["ref_id"]
            target = _validate_target(item["target_id"], source_account_id=source_account_id) if action == "rebind" else None

            if kind == "studio_agent":
                aid = args[0]
                doc = roster.get_agent(aid)
                if doc is None or not roster.is_custom_spec(doc):
                    raise RebindConflictError(_STALE_CONFLICT_MSG)
                binding = agent_bindings.get(aid)
                live_acct = binding.get("base_agent") if binding else None
                live_status = "unbound" if binding is None else ("bound" if live_acct in known_ids else "missing_account")
                _check_expected(live_acct, live_status, item)
                if action == "leave_unbound":
                    if binding is None:
                        raise RebindError("This Studio agent is already unbound")
                    studio_ops.append((ref_id, aid, action, None, copy.deepcopy(binding)))
                else:
                    assert target is not None
                    if target["id"] == live_acct:
                        raise RebindError("Choose a different account than the one currently assigned")
                    _, problems = agent_specs.check_binding(doc, target["id"])
                    if problems:
                        raise RebindError("Selected account is not compatible with this Studio agent")
                    studio_ops.append((ref_id, aid, action, target["id"], copy.deepcopy(binding)))

            elif kind == "chat_agent":
                aid = args[0]
                doc = roster.get_agent(aid)
                if doc is None or roster.agent_class(doc) != roster.CUSTOM or roster.is_custom_spec(doc):
                    raise RebindConflictError(_STALE_CONFLICT_MSG)
                if engine_settings_cache is None:
                    try:
                        engine_settings_cache, problem = chat_engine.settings_state()
                        chat_engine._require_readable(problem)
                    except chat_engine.EngineError as exc:
                        raise RebindConflictError(exc.message) from None
                setting = engine_settings_cache.get(aid) or {}
                live_acct = setting.get("base_agent")
                live_unbound = setting.get("base_agent_unbound") is True and not live_acct
                if live_acct:
                    live_status = "bound" if live_acct in known_ids else "missing_account"
                elif live_unbound:
                    live_status = "unbound"
                else:
                    live_status = "unbound"
                _check_expected(live_acct, live_status, item)
                if action == "leave_unbound":
                    if not live_acct:
                        raise RebindError("This specialized agent is already unbound")
                    chat_agent_ops.append((ref_id, aid, action, None, None))
                else:
                    assert target is not None
                    if target["id"] == live_acct:
                        raise RebindError("Choose a different account than the one currently assigned")
                    move = None
                    if not _chat_agent_accepts(doc, target):
                        chat_moves = chat_moves or _ChatMoves(engine_settings_cache)
                        try:
                            move = chat_moves.plan(doc, target["id"], model=item["model"], effort=item["effort"])
                        except chat_engine.EngineError as exc:
                            raise RebindError(exc.message) from None
                    chat_agent_ops.append((ref_id, aid, action, target["id"], move))

            elif kind in ("team_node", "team_pool"):
                if action == "leave_unbound":
                    raise RebindError("Team steps require an account and cannot be left unbound")
                sid = args[0]
                team_plans.setdefault(sid, []).append({**item, "target": target})

            elif kind == "routine":
                if action == "leave_unbound":
                    raise RebindError("Routines require an account and cannot be left unbound")
                rid = args[0]
                try:
                    defn = routine_authoring._current(rid, None)
                except routine_authoring.RoutineNotFoundError:
                    raise RebindConflictError(_STALE_CONFLICT_MSG) from None
                except ValueError as exc:
                    raise RebindError(str(exc)) from None
                if not routine_authoring.is_agent_routine(defn):
                    raise RebindConflictError(_STALE_CONFLICT_MSG)
                live_acct = defn["owner"]["agent_id"]
                live_status = "bound" if live_acct in known_ids else "missing_account"
                _check_expected(live_acct, live_status, item)
                assert target is not None
                if target["id"] == live_acct:
                    raise RebindError("Choose a different account than the one currently assigned")
                if not _routine_accepts(target, chat_runs.chat_of(defn)):
                    raise RebindError("Selected account cannot run this routine")
                candidate_doc = routine_authoring.editable(defn)
                candidate_doc["owner"] = {"agent_id": target["id"]}
                normalized, routine_errs, _ = routine_authoring.validate(
                    candidate_doc,
                    now=effective_now,
                    previous_trigger=defn.get("trigger"),
                    previous_guards=defn.get("guards"),
                    allow_team=True,
                )
                if routine_errs:
                    raise RebindError("This routine cannot be updated with the selected account")
                routine_ops.append((ref_id, rid, target["id"], copy.deepcopy(defn), normalized))

            elif kind == "chat_default":
                try:
                    raw_settings = storage._settings_file_doc()
                except storage.SettingsUnreadable as exc:
                    raise RebindConflictError(str(exc)) from None
                merged_settings = storage._merge_settings(raw_settings)
                chat_defaults = copy.deepcopy(merged_settings.get("chat_defaults") or {})
                live_acct = chat_defaults.get("agent") if isinstance(chat_defaults.get("agent"), str) and chat_defaults.get("agent") else None
                if live_acct:
                    live_status = "bound" if live_acct in known_ids else "missing_account"
                else:
                    live_status = "unbound"
                _check_expected(live_acct, live_status, item)
                if action == "leave_unbound":
                    if live_acct is None:
                        raise RebindError("Chat default is already unbound")
                    chat_default_op = (action, None, chat_defaults)
                else:
                    assert target is not None
                    if target["id"] == live_acct:
                        raise RebindError("Choose a different account than the one currently assigned")
                    if target["id"] not in chat_usable:
                        raise RebindError("Selected account cannot be used in Chat right now")
                    chat_default_op = (action, target["id"], chat_defaults)

        # Validate team mutations on copies before writing any file.
        prepared_teams: list[tuple[str, dict[str, Any], dict[str, Any], bool, list[dict[str, Any]]]] = []
        for sid, ops in team_plans.items():
            rec = _structure_record(sid)
            if rec is None:
                raise RebindConflictError(_STALE_CONFLICT_MSG)
            original = rec["struct"]
            mutated = copy.deepcopy(original)
            nodes_by_id = {
                n["id"]: n for n in (mutated.get("graph") or {}).get("nodes") or []
                if isinstance(n, dict) and isinstance(n.get("id"), str)
            }
            for op in ops:
                nid = op["args"][1]
                node = nodes_by_id.get(nid)
                if node is None:
                    raise RebindConflictError(_STALE_CONFLICT_MSG)
                target = op["target"]
                assert target is not None
                if op["kind"] == "team_node":
                    live_acct = node.get("agent_ref") if isinstance(node.get("agent_ref"), str) and node.get("agent_ref") else None
                    live_status = "bound" if (live_acct in known_ids) else ("missing_account" if live_acct else "unbound")
                    _check_expected(live_acct, live_status, op)
                    if target["id"] == live_acct:
                        raise RebindError("Choose a different account than the one currently assigned")
                    if not _team_node_accepts(node, target):
                        raise RebindError("Selected account cannot run this team step")
                    _apply_node_rebind(node, target)
                else:
                    old_member = op["args"][2]
                    pool = node.get("pool")
                    if not isinstance(pool, list) or old_member not in pool:
                        raise RebindConflictError(_STALE_CONFLICT_MSG)
                    live_status = "bound" if old_member in known_ids else "missing_account"
                    _check_expected(old_member, live_status, op)
                    if target["id"] == old_member:
                        raise RebindError("Choose a different account than the one currently assigned")
                    if not _team_node_accepts(node, target):
                        raise RebindError("Selected account cannot run this team step")
                    _apply_pool_rebind(node, old_member, target["id"])

            before_res = validate_structure(original, registry_dir=storage.registry_dir(), structure_lookup=storage.get_structure)
            after_res = validate_structure(mutated, registry_dir=storage.registry_dir(), structure_lookup=storage.get_structure)
            if not after_res.valid:
                new_errors = [e for e in after_res.errors if e not in set(before_res.errors)]
                if new_errors or not all(_is_missing_agent_error(e) for e in after_res.errors):
                    raise RebindError("Selected account is not valid for this team")
            prepared_teams.append((sid, original, mutated, after_res.valid, ops))

        # Phase 2: commit all writes with reverse-order rollback on ANY failure.
        # Every rollback handler is registered BEFORE its write so post-write exceptions still restore cleanly.
        rollbacks: list[Callable[[], None]] = []
        try:
            for ref_id, aid, action, target_id, _prev_binding in studio_ops:
                binding_path = agent_bindings.path(aid)
                assert binding_path is not None
                prev_binding_raw = _snapshot_file(binding_path)
                rollbacks.append(lambda _p=binding_path, _r=prev_binding_raw: _restore_file(_p, _r))
                if action == "rebind":
                    assert target_id is not None
                    agent_bindings.write(aid, target_id)
                    updated.append({"ref_id": ref_id, "action": "rebind", "target_account_id": target_id})
                else:
                    agent_bindings.remove(aid)
                    left_unbound.append({"ref_id": ref_id, "action": "leave_unbound"})

            if chat_agent_ops:
                engine_path = chat_engine.settings_path()
                prev_engine_raw = _snapshot_file(engine_path)
                rollbacks.append(lambda _p=engine_path, _r=prev_engine_raw: _restore_file(_p, _r))
                for ref_id, aid, action, target_id, move in chat_agent_ops:
                    if action == "rebind":
                        assert target_id is not None
                        if move is not None:
                            rollbacks.append(agent_moves.write(move))
                        else:
                            chat_engine.write_setting(aid, base_agent=target_id)
                        updated.append({"ref_id": ref_id, "action": "rebind", "target_account_id": target_id})
                    else:
                        chat_engine.write_setting(aid, base_agent=None, base_agent_unbound=True)
                        left_unbound.append({"ref_id": ref_id, "action": "leave_unbound"})

            for sid, original, mutated, full_valid, ops in prepared_teams:
                target_file = storage.structures_dir() / f"{sid}.json"
                prev_team_raw = _snapshot_file(target_file)
                rollbacks.append(lambda _p=target_file, _r=prev_team_raw: _restore_file(_p, _r))
                if full_valid:
                    storage.save_structure(mutated, base_version=repository_edit.version_of(original))
                else:
                    # Partial recovery of a team that still has another untouched orphaned node.
                    atomic_io.write_json(target_file, mutated)
                for op in ops:
                    updated.append({"ref_id": op["ref_id"], "action": "rebind", "target_account_id": op["target"]["id"]})

            if chat_default_op is not None:
                action, target_id, _prev_chat_defaults = chat_default_op
                settings_file = storage._settings_path()
                prev_settings_raw = _snapshot_file(settings_file)
                rollbacks.append(lambda _p=settings_file, _r=prev_settings_raw: _restore_file(_p, _r))
                if action == "rebind":
                    assert target_id is not None
                    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": target_id}})
                    updated.append({"ref_id": REF_CHAT_DEFAULT, "action": "rebind", "target_account_id": target_id})
                else:
                    # Keep mode="agent" with agent=None so TUI/Chat stays explicitly unselected
                    # (never falling back to another account) and remains discoverable as unbound.
                    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": None}})
                    left_unbound.append({"ref_id": REF_CHAT_DEFAULT, "action": "leave_unbound"})

            for ref_id, rid, target_id, prev_defn, normalized in routine_ops:
                def_path = routine_store.path("definition", rid)
                state_path = routine_store.path("state", rid, "state.json")
                events_path = routine_store.path("state", rid, "events.json")
                # Run/state/history writers are excluded until commit or rollback.
                # Exact bytes restore even a capped history, failed append, or absent file.
                for path in (def_path, state_path, events_path):
                    raw = _snapshot_file(path)
                    rollbacks.append(lambda _p=path, _r=raw: _restore_file(_p, _r))
                routine_authoring._commit_update(rid, normalized, prev_defn, by=None, now=effective_now,
                                                 strict_history=True)
                updated.append({"ref_id": ref_id, "action": "rebind", "target_account_id": target_id})

        except BaseException:
            for undo in reversed(rollbacks):
                try:
                    undo()
                except Exception:  # noqa: BLE001 — best-effort restore of every prior step
                    _log.exception("Failed to roll back partial account rebind step")
            raise

    availability.forget_checks()                # 어느 CLI 의 로그인도 바뀌지 않았다
    return {
        "updated": updated,
        "left_unbound": left_unbound,
        "rebound_count": len(updated),
        "left_unbound_count": len(left_unbound),
    }
