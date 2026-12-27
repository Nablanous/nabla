"""저장 시 새 첨부를 검증한다. 런타임의 판 고정은 같은 식별자와 펼침 순서를 쓴다."""
from backend import eval_store, repository_bundle_store as bundles, roster, team_compat, storage

MAX_SINGLE_EVALS = 16
MAX_EFFECTIVE_EVALS = 64


def _schema_valid(doc: object) -> bool:
    from jsonschema import Draft202012Validator

    from backend.schema.validator import load_schema

    return isinstance(doc, dict) and Draft202012Validator(load_schema()).is_valid(doc)


def readable(team: object) -> dict | None:
    """첨부 검사가 읽는 저장 팀 — 실행 준비처럼 파생 칸을 걷고(`repository_edit.clean_document`) 팀 스키마를 지나면 그 문서, 아니면 None.

    손으로 고쳤거나 깨진 파일(그래프 없음 · 칸의 타입이 어긋남)은 고치지 않고는 저장도 실행도 못 하므로 첨부 검사에서 없는 것으로 본다(감사 S-12).
    돌 수 있는 팀은 실행 준비가 같은 스키마 검증을 지나므로 늘 읽힌다. 이렇게 읽은 문서만 다루므로 아래 검사는 칸의 타입을 다시 의심하지 않는다.
    블록이 가리키는 저장본은 `lookup` 이 읽는다.
    """
    from backend import repository_edit

    if not isinstance(team, dict):
        return None
    try:
        doc = repository_edit.clean_document(team)
    except (TypeError, ValueError):                           # JSON 으로 옮길 수 없는 값
        return None
    return doc if _schema_valid(doc) else None


def lookup(team_id: str) -> dict | None:
    """블록(`org_ref`)이 가리키는 저장 팀 — 실행 준비처럼 있는 그대로(파생 칸 포함) 펼친다. 스키마를 지나지 못하면 None 이라 펼치기가 지워진
    블록처럼 `CompositeError` 를 낸다 — 실행 준비도 그런 블록을 든 팀은 검증(블록 안쪽까지 재귀)에서 거절한다."""
    team = storage.get_structure(team_id)
    return team if _schema_valid(team) else None


def _saved_teams(agent_lookup=None):
    """첨부 검사가 훑는 저장 팀마다 (읽힌 문서, 평탄 문서). 읽히지 않는 편과 못 펼치는 편(지워진 블록 · 에이전트, 칸의 타입이 어긋난
    손편집 에이전트 파일)은 건너뛴다. `agent_lookup` 은 노드의 에이전트를 펼칠 문서를 고른다 — 없으면 디스크의 로스터다. 지금 돌 수 있는지(꺼짐 ·
    Builder Studio 거절)는 묻지 않는다 — 켜는 저장은 붙은 번들을 다시 재지 않으므로, 꺼진 동안 노드를 바꾸는 저장이 켜진 뒤 실행 준비가 볼 노드를 잰다."""
    from backend.composite import CompositeError, flatten_structure

    for folder in (storage.structures_dir(), storage.structures_dir() / "generated"):
        for path in folder.glob("*.json"):
            team = readable(storage._structure_file(path))
            if team is None:
                continue
            try:
                flat, _ = flatten_structure(team, lookup, agent_lookup, require_runnable=False)
            except (CompositeError, AttributeError, TypeError):
                continue
            yield team, flat


def _entry(node: dict, agent: dict | None = None) -> dict | None:
    from backend import safepath

    effective = {**(roster.node_overlay(agent, harness_mode=node.get("harness_mode")) if agent else {}), **node}
    mid = (effective.get("model") or {}).get("id")
    path = safepath.child(storage.registry_dir(), "models", ".json")
    try:
        entries = storage._read_json(path) if path and path.exists() else []
    except (OSError, ValueError):
        entries = []
    found = next((entry for entry in entries if isinstance(entry, dict) and entry.get("id") == mid), None)
    return found or (roster.virtual_model_entry(agent) if agent and mid == ((agent.get("engine") or {}).get("model_id") or agent.get("id")) else None)


def mcp_compatible(node: dict, payload: dict, agent: dict | None = None) -> tuple[bool, str]:
    from backend.executor.adapters import adapter_capabilities, bundle_mcp_transports, intercepts_all_tools

    if not payload["manifest"].get("mcpServers"):
        return True, ""
    agent = agent or (roster.get_agent(node["agent_ref"]) if node.get("agent_ref") else None)
    # 전송로를 비운 노드는 실행 준비의 펼치기처럼 에이전트의 기본을 그 노드의 하네스 모드로 고른다(격리면 headless)
    if node.get("transport") == "pty" or (agent and node.get("transport") is None
                                          and roster.node_overlay(agent, harness_mode=node.get("harness_mode"))["transport"] == "pty"):
        return False, "Bundle MCP is unavailable in terminal runs"
    entry = _entry(node, agent)
    if entry is None:
        return False, "This agent has no supported MCP transport"
    capabilities = adapter_capabilities(entry) or {}
    if not capabilities.get("consumes_mcp") or not all(intercepts_all_tools(entry, permission) for permission in ("edits", "full")):
        return False, "This agent cannot enforce Bundle MCP permissions"
    if any(server["transport"] not in bundle_mcp_transports(entry) for server in payload["manifest"]["mcpServers"].values()):
        return False, "This agent does not support this Bundle MCP transport"
    fallbacks = node.get("fallback_models") if "fallback_models" in node else (agent or {}).get("harness", {}).get("fallback_models")
    for fallback in fallbacks or []:
        ok, why = mcp_compatible({**node, "model": fallback, "fallback_models": []}, payload, agent)
        if not ok:
            return False, "Fallback: " + why
    return True, ""


def _new(holder: dict, previous: dict, targets: list[tuple[dict, dict | None]], *, recheck: bool = False) -> None:
    for eid in holder.get("evals") or []:
        if eid in (previous.get("evals") or []):
            continue
        definition = eval_store.load(eid)
        if definition is None:
            raise ValueError(f"{eid} is not in the eval library")
        if eval_store.reasons(definition):
            raise ValueError(f"{eid} is a draft. Finish it before attaching")
    for name in holder.get("repository_bundles") or []:
        existing = name in (previous.get("repository_bundles") or [])
        if existing and not recheck:
            continue
        try:
            payload = bundles.installed(name, include_disabled=True)
        except bundles.BundleError:
            if existing:
                continue  # 낡거나 사라진 참조는 실행 준비에서 사유와 함께 빠진다.
            raise
        if not existing and bundles.reasons(payload):
            raise ValueError(f"{name} is a draft. Finish it before attaching")
        for node, agent in targets:
            ok, why = mcp_compatible(node, payload, agent)
            if not ok:
                raise ValueError(f"{name}: {why}")


def _target_settings(document: dict) -> dict:
    return {key: document.get(key) for key in ("kind", "org_ref", "agent_ref", "model", "transport", "harness_mode", "pool", "fallback_models", "engine")}


def _attached_compatibility(node: dict, agent: dict | None, teams: list[str]) -> None:
    attached = [*(node.get("repository_bundles") or []), *teams,
                *((agent or {}).get("harness") or {}).get("repository_bundles", [])]
    holder = {"repository_bundles": list(dict.fromkeys(attached))}
    _new(holder, holder, [(node, agent)], recheck=True)


def _effective_count(node: dict, agent: dict | None, teams: list[str], overrides: dict | None = None) -> int:
    harness = (agent or {}).get("harness") or {}
    inherited_evals = harness.get("evals") if agent is not None else node.get("agent_evals")
    inherited_bundles = harness.get("repository_bundles") if agent is not None else node.get("agent_repository_bundles")
    identities = {("eval", eid) for eid in [*(node.get("evals") or []), *(inherited_evals or [])]}
    attached = [*(node.get("repository_bundles") or []), *teams,
                *(inherited_bundles or [])]
    for name in dict.fromkeys(attached):
        try:
            payload = overrides[name] if overrides and name in overrides else bundles.installed(name, include_disabled=True)
        except bundles.BundleError:
            continue
        identities.update((name, member) for member in payload["manifest"]["evals"])
    return len(identities)


def pool_seat(node: dict, who: str, doc: dict | None) -> tuple[dict, dict]:
    """풀 담당 `who` 가 자리 `node` 에 앉은 모습 — (실행 준비가 고정하는 덧입힘, 그것을 입힌 노드). 덧입힘은 담당의 로스터 칸(모델 · soul ·
    effort · MCP …)이고 전송로 · 하네스 모드는 자리의 것이다(D138, `TeamRunner._overlay_for`)."""
    overlay = roster.node_overlay(doc, harness_mode=node.get("harness_mode")) if doc else {"model": {"id": who}}
    if doc:
        overlay["agent_ref"] = who
    overlay["transport"] = node.get("transport") or "headless"
    if node.get("harness_mode"):
        overlay["harness_mode"] = node["harness_mode"]
    seat = {key: value for key, value in node.items() if key not in
            ("agent_ref", "model", "agent_skills", "agent_evals", "agent_repository_bundles", "repository_context", "mcp")}
    seat.update(overlay)
    return overlay, seat


def _pool_seats(node: dict) -> list[tuple[dict, dict | None]]:
    """풀 담당마다 (자리 `node` 에 앉힌 노드, 담당 문서). 손으로 고쳐 칸의 타입이 어긋난 담당 파일(`engine` 이 글 …)은 자리를 짓지 못해 빠진다 —
    실행 준비의 고정(`repository_runtime._pin_structure`)도 같은 `pool_seat` 에서 멈추므로 고치기 전에는 그 자리에 앉지 못한다. 같은 풀의 다른 담당은 잰다."""
    seats = []
    for who in node.get("pool") or []:
        doc = roster.get_agent(who)
        try:
            seats.append((pool_seat(node, who, doc)[1], doc))
        except (AttributeError, TypeError):
            continue
    return seats


def _targets(flat: dict) -> list[tuple[dict, dict | None]]:
    targets = []
    for node in flat["graph"]["nodes"]:
        if node.get("kind", "agent") != "agent":
            continue
        targets.append((node, roster.get_agent(node["agent_ref"]) if node.get("agent_ref") else None))
        targets.extend(_pool_seats(node))
    return targets


def validate_package(payload: dict) -> None:
    """설치/편집할 새 내용으로 기존 첨부 전체를 읽기만 검증한다. 설치 상태를 먼저 바꾸지 않는다."""
    name = payload["manifest"]["name"]
    overrides = {name: payload}
    targets = []
    for path in (storage.registry_dir() / "roster").glob("*.json"):
        doc = roster.get_agent(path.stem)
        if doc and name in (doc.get("harness") or {}).get("repository_bundles", []):
            targets.append(({}, doc, []))
    for team, flat in _saved_teams():
        for node, doc in _targets(flat):
            teams = team_compat.node_team_bundles(node) or team.get("repository_bundles") or []
            attached = [*(node.get("repository_bundles") or []), *teams,
                        *((doc or {}).get("harness") or {}).get("repository_bundles", [])]
            if name in attached:
                targets.append((node, doc, teams))
    for node, doc, teams in targets:
        if _effective_count(node, doc, teams, overrides) > MAX_EFFECTIVE_EVALS:
            raise bundles.BundleConflict("This Bundle would give an attached agent or node more than 64 effective evals")
        ok, why = mcp_compatible(node, payload, doc)
        if not ok:
            raise bundles.BundleConflict("This Bundle is incompatible with an attached agent or node: " + why)


def validate_agent(document: dict, previous: dict) -> None:
    harness = document.get("harness") or {}
    changed = (_target_settings(document) != _target_settings(previous)
               or harness.get("fallback_models") != (previous.get("harness") or {}).get("fallback_models"))
    # 노드의 eval 수는 에이전트 저장 중에는 그 에이전트의 eval · 번들 목록으로만 바뀐다 — 그 둘이 그대로인 저장(켜기 · 끄기 · 이름)은 재지 않는다
    counted = any(harness.get(key) != (previous.get("harness") or {}).get(key) for key in ("evals", "repository_bundles"))
    _new(harness, previous.get("harness") or {}, [({}, document)], recheck=changed)
    if _effective_count({}, document, []) > MAX_EFFECTIVE_EVALS:
        raise ValueError("An agent can have at most 64 effective evals")
    # 저장 뒤 실행 준비가 보는 노드를 잰다 — 디스크의 옛 편이 아니라 이 문서로 펼치고, 풀 담당이면 그 자리에 앉힌다
    for team, flat in _saved_teams(lambda aid: document if aid == document["id"] else roster.get_agent(aid)):
        for node in flat["graph"]["nodes"]:
            seats = [node] if node.get("agent_ref") == document["id"] else []
            if document["id"] in (node.get("pool") or []):
                seats.append(pool_seat(node, document["id"], document)[1])
            for seat in seats:
                inherited = team_compat.node_team_bundles(seat) or team.get("repository_bundles") or []
                if counted and _effective_count(seat, document, inherited) > MAX_EFFECTIVE_EVALS:
                    raise ValueError(f"Agent defaults would give node {seat['id']} more than 64 effective evals")
                _new(harness, previous.get("harness") or {}, [(seat, document)])
                if changed:
                    _attached_compatibility(seat, document, inherited)


def validate_team(document: dict, previous: dict) -> None:
    from backend.composite import CompositeError, flatten_structure

    previous = readable(previous) or {}                      # 깨진 저장본은 앞 첨부가 없는 것으로 본다 — 모두 새것으로 잰다
    try:
        # 지금 돌 수 있는지는 묻지 않는다 — 꺼진 에이전트가 있어도 블록 안쪽까지 켜진 뒤 돌 모습으로 잰다(`_saved_teams` 와 같다)
        flat, _ = flatten_structure(document, lookup, require_runnable=False)
    except (CompositeError, AttributeError, TypeError):
        flat = None   # 실행 불가와 저장 불가를 섞지 않는다(칸의 타입이 어긋난 손편집 에이전트 파일 포함). 직접 첨부·대상 검사는 원 노드에 한다.
    # 직접 첨부도 실행 준비가 펼친 노드(전송로 · 하네스 모드가 채워진 자리)로 잰다 — 풀 담당은 그 자리에 앉는다
    seats = {node["id"]: node for node in flat["graph"]["nodes"]} if flat is not None else {}
    targets = []
    old_nodes = {node["id"]: node for node in (previous.get("graph") or {}).get("nodes") or []}
    teams = document.get("repository_bundles") or []
    for node in document["graph"]["nodes"]:
        if node.get("kind", "agent") != "agent":
            continue
        agent = roster.get_agent(node["agent_ref"]) if node.get("agent_ref") else None
        seat = seats.get(node["id"], node)
        candidates = [(seat, agent), *_pool_seats(seat)]
        targets.extend(candidates)
        _new(node, old_nodes.get(node["id"], {}), candidates)
        if _effective_count(node, agent, teams) > MAX_EFFECTIVE_EVALS:
            raise ValueError(f"Node {node['id']} can have at most 64 effective evals")
    if flat is not None:
        targets = _targets(flat)
    changed = {node["id"]: _target_settings(node) for node in document["graph"]["nodes"]} != {
        key: _target_settings(node) for key, node in old_nodes.items()}
    _new(document, previous, targets, recheck=changed)
    for node, agent in targets:
        inherited = team_compat.node_team_bundles(node) or teams
        if changed:
            _attached_compatibility(node, agent, inherited)
        if _effective_count(node, agent, inherited) > MAX_EFFECTIVE_EVALS:
            raise ValueError(f"Node {node['id']} can have at most 64 effective evals")
        for who in node.get("pool") or []:
            doc = roster.get_agent(who)
            variant = {**node, "agent_evals": (doc or {}).get("harness", {}).get("evals") or [],
                       "agent_repository_bundles": (doc or {}).get("harness", {}).get("repository_bundles") or []}
            if _effective_count(variant, doc, inherited) > MAX_EFFECTIVE_EVALS:
                raise ValueError(f"Pool agent {who} can give node {node['id']} more than 64 effective evals")


def apply_patch(document: dict, *, field: str, value: str, remove: bool = False, node_id: str | None = None) -> dict:
    """서버의 최신 문서에서 지정한 첨부 배열만 바꾼다. HTTP 경로는 호출 전 같은 잠금에서 기준 판을 대조한다."""
    import copy

    if field not in ("skills", "evals", "repository_bundles") or type(remove) is not bool or not isinstance(value, str):
        raise ValueError("Choose a skill, eval or Bundle attachment")
    out = copy.deepcopy(document)
    if "graph" in out:
        if node_id is None:
            if field != "repository_bundles":
                raise ValueError("Only Bundles can be attached to a team")
            holder = out
        else:
            holder = next((node for node in out["graph"]["nodes"] if node.get("id") == node_id), None)
            if holder is None or holder.get("kind", "agent") != "agent":
                raise ValueError("Choose one agent node")
    else:
        if out.get("source") != roster.USER_SOURCE:
            raise ValueError("Built-in agents cannot be edited")
        holder = out.setdefault("harness", {})
    values = list(holder.get(field) or [])
    holder[field] = [item for item in values if item != value] if remove else list(dict.fromkeys([*values, value]))
    return out
