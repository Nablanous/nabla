"""실행 준비에서 혼합 첨부의 정의·판·출처를 고정한다. 이 모듈은 모델이나 MCP 프로세스를 시작하지 않는다."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import PurePosixPath

from backend import eval_store, repository_attachments, repository_bundle_store as bundles, repository_edit, roster, skill_store, team_compat
from backend.executor.prompt_composer import REGISTRY_FILE_CAP, SKILL_BUDGET_CHARS

MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_OMISSION_NAMES = 8
MAX_OMISSION_CHARS = 1024


class SnapshotError(ValueError):
    pass


class _Definitions(dict):
    size = 0

    def add(self, digest, value):
        if digest not in self:
            self.size += len(_dump(value).encode("utf-8")) + 128
            if self.size > MAX_SNAPSHOT_BYTES:
                raise SnapshotError("Repository run snapshot exceeds 16 MB. Reduce attached evals or Bundles")
            self[digest] = value


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_dump(value).encode("utf-8")).hexdigest()


def mcp_ids(node: dict, *, teams: list[str] | None = None) -> list[str]:
    """승인 범위를 검사한다. 잘못된 참조도 권한이 없는 것으로 조용히 치환하지 않는다."""
    ids = list(node.get("mcp") or [])
    attached = [*(node.get("repository_bundles") or []), *(teams or team_compat.node_team_bundles(node)),
                *(node.get("agent_repository_bundles") or [])]
    for name in dict.fromkeys(attached):
        try:
            payload = bundles.installed(name, include_disabled=True)
        except bundles.BundleError as exc:
            raise SnapshotError(f"{name}: {exc}") from None
        ids.extend(bundles.server_id(name, server) for server, spec in payload["manifest"].get("mcpServers", {}).items()
                   if spec.get("enabled") is not False)
    return list(dict.fromkeys(ids))


def _notice(omitted: list[dict]) -> str:
    if not omitted:
        return ""
    labels = [item["id"] for item in omitted[:MAX_OMISSION_NAMES]]
    while True:
        text = "싣지 못한 스킬: " + ", ".join(labels)
        if len(omitted) > len(labels):
            text += f". 그 밖에 {len(omitted) - len(labels)}편"
        text += ". 본문을 읽은 것으로 간주하지 마라."
        if len(text) <= MAX_OMISSION_CHARS:
            return text
        labels.pop()


def _skill_cost(item: dict) -> int:
    return len(f"## 스킬 (Skill: {item['id']})\n{item['body']}")


def _context(node: dict, definitions: dict) -> dict:
    skills: dict[tuple, dict] = {}
    evals: dict[tuple, dict] = {}
    metadata: dict[str, dict] = {}
    package_cache = {}
    omitted = []
    mcp_servers = {}

    def definition(kind, content):
        value = {"item_type": kind, "content": content}
        digest = _hash(value)
        definitions.add(digest, value)
        return digest

    def skill(key, label, body, via, *, budget=SKILL_BUDGET_CHARS):
        if key in skills:
            if via not in skills[key]["via"]:
                skills[key]["via"].append(via)
            return
        skills[key] = {"id": label, "body": body.strip() if body else "", "via": [via], "budget": budget}

    def evaluation(key, label, doc, via, *, reason=""):
        if key in evals:
            if via not in evals[key]["via"]:
                evals[key]["via"].append(via)
            return
        entry = {"id": label, "via": [via]}
        if doc:
            entry.update(definition_hash=definition("eval", _dump(doc)), version=doc["version"], kind=doc["kind"])
            why = eval_store.reasons(doc)
            if why:
                reason = "Draft eval: " + why[0]
        if reason:
            entry["reason"] = reason
        evals[key] = entry

    def singles(holder, scope):
        for filename in holder.get("skills") or []:
            parsed = skill_store.load(filename)
            body = parsed.text if parsed and parsed.reasons != ("too_large",) else ""
            skill(("skill", skill_store.reference_key(filename)), filename, body, {"scope": scope})
        for eid in holder.get("evals") or []:
            try:
                doc = eval_store.load(eid)
                reason = "Eval not found" if doc is None else ""
            except eval_store.EvalError as exc:
                doc, reason = None, str(exc)
            evaluation(("eval", eid), eid, doc, {"scope": scope}, reason=reason)

    def package(name, scope, team_id=None):
        route = {"scope": scope, "bundle": name}
        if team_id:
            route["team_id"] = team_id
        if name not in package_cache:
            try:
                payload = bundles.installed(name, include_disabled=True)
                binding = payload["binding"]
                manifest = payload["manifest"]
                metadata[name] = {"name": name, "version": manifest["version"], "revision": manifest["revision"],
                                  "definition_hash": binding["definition_hash"], "enabled": binding["enabled"],
                                  "mcp_hash": bundles.mcp_hash(manifest), "via": []}
                ok, why = repository_attachments.mcp_compatible(node, payload)
                if not binding["enabled"]:
                    why = "Bundle is disabled"
                if why:
                    omitted.append({"item_type": "bundle", "id": name, "reason": why, "via": [route]})
                    payload = None
                package_cache[name] = payload
            except bundles.BundleError as exc:
                omitted.append({"item_type": "bundle", "id": name, "reason": str(exc), "via": [route]})
                package_cache[name] = None
        if name in metadata and route not in metadata[name]["via"]:
            metadata[name]["via"].append(route)
        payload = package_cache[name]
        if payload is None:
            for entry in omitted:
                if entry["item_type"] == "bundle" and entry["id"] == name and route not in entry["via"]:
                    entry["via"].append(route)
            return
        manifest = payload["manifest"]
        budget = payload["binding"]["config"].get("skill_budget_chars", manifest.get("config", {}).get("skill_budget_chars", SKILL_BUDGET_CHARS))
        for member in manifest["skills"]:
            path = member[2:]
            skill((name, skill_store.reference_key(path)), name + "/" + path, payload["members"][path], {**route, "member": path}, budget=budget)
        for member in manifest["evals"]:
            path = member[2:]
            doc = bundles.decode_json(payload["members"][path], limit=eval_store.MAX_BYTES)
            evaluation((name, path), name + "/" + path, doc, {**route, "member": path})
        for server, declaration in manifest.get("mcpServers", {}).items():
            if declaration.get("enabled") is False:
                continue
            sid = bundles.server_id(name, server)
            mcp_servers[sid] = {**declaration, "id": sid, "source": "repository_bundle", "bundle": name,
                                "server_name": server, "bundle_version": manifest["version"],
                                "bundle_revision": manifest["revision"], "declaration_hash": metadata[name]["mcp_hash"]}

    singles(node, "node")
    for name in node.get("repository_bundles") or []:
        package(name, "node_bundle")
    sources = node.get("repository_bundle_scopes") or [{"bundle": name} for name in team_compat.node_team_bundles(node)]
    for source in sources:
        package(source["bundle"], "team_bundle", team_compat.scope_team_id(source))
    singles({"skills": node.get("agent_skills") or [], "evals": node.get("agent_evals") or []}, "agent")
    for name in node.get("agent_repository_bundles") or []:
        package(name, "agent_bundle")
    if len(evals) > repository_attachments.MAX_EFFECTIVE_EVALS:
        raise SnapshotError(f"Node {node['id']} has more than 64 effective evals")
    selected = []
    skill_omissions = []
    used = 0
    package_used = {}
    for item in skills.values():
        body = item["body"]
        cost = _skill_cost(item)
        owner = item["via"][0].get("bundle")
        reason = "Skill not found or unreadable" if not body else "Skill exceeds the per-item budget" if len(body) > REGISTRY_FILE_CAP else ""
        if not reason and (used + cost > SKILL_BUDGET_CHARS or (owner and package_used.get(owner, 0) + cost > item["budget"])):
            reason = "Skill budget exceeded"
        if reason:
            skill_omissions.append({"item_type": "skill", "id": item["id"], "reason": reason, "via": item["via"]})
        else:
            selected.append(item)
            used += cost
            if owner:
                package_used[owner] = package_used.get(owner, 0) + cost
    notice = _notice(skill_omissions)
    while selected and used + len(notice) > SKILL_BUDGET_CHARS:
        item = selected.pop()
        used -= _skill_cost(item)
        skill_omissions.append({"item_type": "skill", "id": item["id"], "reason": "Skill budget exceeded", "via": item["via"]})
        notice = _notice(skill_omissions)
    # 본문은 이미 한 번 읽은 그대로 작게 고정한다. 중간 절단은 하지 않는다.
    included = [{"id": item["id"], "body": item["body"], "definition_hash": definition("skill", item["body"]), "via": item["via"]}
                for item in selected]
    return {"schema_version": 1, "skills": included, "evals": list(evals.values()), "bundles": list(metadata.values()),
            "mcp_servers": list(mcp_servers.values()), "omitted": [*omitted, *skill_omissions], "skill_notice": notice}


def pin_structure(structure: dict) -> dict:
    nodes = structure["graph"]["nodes"]
    pool_documents = {who: roster.get_agent(who) for node in nodes for who in node.get("pool") or []}
    if not repository_edit.has_references(structure) and not any(repository_edit.has_references(doc) for doc in pool_documents.values()):
        return structure
    with repository_edit.transaction(write=False):
        names = {name for node in nodes for field in ("repository_bundles", "team_repository_bundles", team_compat.LEGACY_NODE_BUNDLES, "agent_repository_bundles")
                 for name in node.get(field) or []}
        names.update(name for doc in pool_documents.values() for name in ((doc or {}).get("harness") or {}).get("repository_bundles") or [])
        try:
            bundles.recover(names=sorted(names))
        except (bundles.BundleError, OSError) as exc:
            raise SnapshotError("Repository Bundle recovery failed: " + str(exc)) from None
        return _pin_structure(structure)


def _pin_structure(structure: dict) -> dict:
    pool_documents = {who: roster.get_agent(who) for node in structure["graph"]["nodes"] for who in node.get("pool") or []}
    out = copy.deepcopy(structure)
    definitions = _Definitions()
    pools = {}
    context_bytes = 0
    for node in out["graph"]["nodes"]:
        if node.get("kind", "agent") != "agent":
            continue
        node["repository_context"] = _context(node, definitions)
        context_bytes += len(_dump(node["repository_context"]).encode())
        for who in node.get("pool") or []:
            overlay, variant = repository_attachments.pool_seat(node, who, pool_documents.get(who))
            overlay["repository_context"] = _context(variant, definitions)
            pools.setdefault(node["id"], {})[who] = overlay
            context_bytes += len(_dump(overlay).encode())
        if context_bytes + definitions.size > MAX_SNAPSHOT_BYTES:
            raise SnapshotError("Repository run snapshot exceeds 16 MB. Reduce attached evals or Bundles")
    out["repository_definitions"] = definitions
    if pools:
        out["repository_pool_overlays"] = pools
    if len(_dump({"definitions": definitions, "nodes": [node.get("repository_context") for node in out["graph"]["nodes"]], "pools": pools}).encode()) > MAX_SNAPSHOT_BYTES:
        raise SnapshotError("Repository run snapshot exceeds 16 MB. Reduce attached evals or Bundles")
    return out


def warnings_for(structure: dict) -> list[str]:
    notices = []
    for node in structure.get("graph", {}).get("nodes", []):
        contexts = [(node.get("id", ""), node.get("repository_context") or {})]
        contexts.extend((f"{node['id']} / {who}", overlay.get("repository_context") or {})
                        for who, overlay in structure.get("repository_pool_overlays", {}).get(node["id"], {}).items())
        for label, context in contexts:
            for item in context.get("omitted") or []:
                if item["item_type"] == "bundle":
                    notices.append(f"Node {label}: Bundle {item['id']} - {item['reason']}")
    return list(dict.fromkeys(notices))


def servers_for(node: dict, *, permission: str = "edits") -> list[dict]:
    """고정 선언 중 현재도 허락된 MCP만 전송한다. 고정 기록 자체는 바꾸지 않는다."""
    if permission == "plan" or node.get("repository_grader") is True:
        return []
    context = node.get("repository_context") or {}
    return copy.deepcopy([server for server in context.get("mcp_servers") or [] if mcp_allowed(server)])


def mcp_allowed(server: dict) -> bool:
    """MCP 철회는 새 호출에 즉시 적용한다. 실행 당시의 출력·정의·판정은 보존한다."""
    if server.get("source") != "repository_bundle":
        return True
    try:
        name, member = server["bundle"], server["server_name"]
        current = bundles.installed(name)
        declaration = current["manifest"].get("mcpServers", {}).get(member)
        return bool(declaration and declaration.get("enabled") is not False
                    and server["id"] == bundles.server_id(name, member)
                    and server.get("declaration_hash") == current["binding"]["trusted_mcp_hash"])
    except (bundles.BundleError, repository_edit.DocumentConflict, OSError, ValueError, KeyError, TypeError, TimeoutError):
        return False


def require_mcp(server: dict) -> None:
    if not mcp_allowed(server):
        from backend.mcp.client import MCPError
        raise MCPError("Bundle MCP access was revoked or changed. Review and enable the Bundle before making new calls")


def selection_for(node: dict, *, permission: str = "edits") -> tuple[list[str], list[dict]]:
    servers = servers_for(node, permission=permission)
    bundle_ids = {server["id"] for server in (node.get("repository_context") or {}).get("mcp_servers") or []}
    selection = [sid for sid in node.get("mcp") or [] if sid not in bundle_ids]
    selection.extend(server["id"] for server in servers)
    return list(dict.fromkeys(selection)), servers
