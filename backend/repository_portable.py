"""팀 이동 파일 판 5의 Repository 의존성. 미리보기는 읽기만 하고 실제 가져오기는 공용 편집 잠금 안에서 쓴다."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from backend import atomic_io, eval_store, repository_bundle_store as packages, repository_edit, roster, skill_store, team_compat, storage

FILE = "repository_assets.json"
_DEFAULT_FIELDS = ("skills", "evals", "repository_bundles")


def _defaults(doc: dict) -> dict:
    harness = doc.get("harness") or {}
    return {"id": doc["id"], "harness": {key: list(harness.get(key) or []) for key in _DEFAULT_FIELDS}}


def _agents(teams: list[dict], *, strict: bool = True) -> dict[str, dict]:
    ids = {who for team in teams for node in team.get("graph", {}).get("nodes", [])
           for who in [node.get("agent_ref"), *(node.get("pool") or [])] if who}
    rows = {}
    for aid in sorted(ids):
        doc = roster.get_agent(aid)
        if doc is None:
            if strict:
                raise ValueError(f"Cannot export missing agent: {aid}")
            continue
        rows[aid] = _defaults(doc)
    return rows


def required(teams: list[dict], agents: dict[str, dict]) -> tuple[set[str], set[str]]:
    evals, bundles = set(), set()
    holders = [*teams, *(node for team in teams for node in team.get("graph", {}).get("nodes", [])),
               *(doc.get("harness") or {} for doc in agents.values())]
    for holder in holders:
        for field in ("evals", "agent_evals"):
            evals.update(holder.get(field) or [])
        for field in ("repository_bundles", "agent_repository_bundles", "team_repository_bundles", team_compat.LEGACY_NODE_BUNDLES):
            bundles.update(holder.get(field) or [])
    return evals, bundles


def _agent_safe(doc: dict) -> dict:
    if (not isinstance(doc, dict) or set(doc) != {"id", "harness"} or roster.agent_path(doc.get("id")) is None
            or not isinstance(doc.get("harness"), dict) or set(doc["harness"]) != set(_DEFAULT_FIELDS)):
        raise ValueError("Portable agents contain only an id and Repository defaults")
    for key, cap in (("skills", roster.MAX_AGENT_SKILLS), ("evals", 16), ("repository_bundles", 8)):
        values = doc["harness"][key]
        if (not isinstance(values, list) or len(values) > cap or not all(isinstance(value, str) for value in values)
                or len(set(values)) != len(values)):
            raise ValueError("Invalid portable agent Repository defaults")
        for value in values:
            if key == "skills" and (not roster._SKILL_FILE_RE.fullmatch(value) or skill_store.path_of(value) is None):
                raise ValueError("Invalid portable agent skill")
            if key == "evals":
                eval_store.path_of(value)
            if key == "repository_bundles":
                packages.checked_name(value)
    return _defaults(doc)


@repository_edit.reading
def export(teams: list[dict]) -> dict | None:
    agents = _agents(teams, strict=False)
    eval_ids, bundle_names = required(teams, agents)
    if not eval_ids and not bundle_names:
        return None
    # 옛 판의 id-only 계약을 유지하되 새 의존성이 있으면 누락된 에이전트를 쓰기 전에 거절한다.
    agents = _agents(teams)
    evaluations, bundles = {}, {}
    for eid in sorted(eval_ids):
        doc = eval_store.load(eid)
        if doc is None or doc.get("visibility", "public") != "public":
            raise ValueError(f"Cannot export this eval: {eid}")
        evaluations[eid] = doc
    for name in sorted(bundle_names):
        payload = packages.load(name)
        if payload is None or packages.visibility_of(payload) != "public":
            raise ValueError(f"Cannot export this Bundle: {name}")
        # 단독 공유와 같은 배포 판 불변식을 지킨다. 설치 설정은 포장에 넣지 않는다.
        published = packages._history(name)["published"].get(payload["manifest"]["version"])
        if published and published != packages.fingerprint(payload, distribution=True):
            raise packages.BundleConflict("This Bundle version was already shared with different content. Increase version first")
        bundles[name] = payload
    return {"schema_version": 1, "evals": evaluations, "bundles": bundles,
            "agents": {aid: _agent_safe(doc) for aid, doc in agents.items()}}


def validate(value: object, teams: list[dict]) -> dict:
    if not isinstance(value, dict) or set(value) != {"schema_version", "evals", "bundles", "agents"} or value.get("schema_version") != 1:
        raise ValueError("Invalid Repository dependencies in this team file")
    for key in ("evals", "bundles", "agents"):
        if not isinstance(value[key], dict) or len(value[key]) > 256:
            raise ValueError("Too many Repository dependencies")
    out = {"schema_version": 1, "evals": {}, "bundles": {}, "agents": {}}
    for eid, doc in value["evals"].items():
        checked = eval_store.validate(doc)
        if eid != checked["id"] or checked["version"] < 1 or checked.get("visibility", "public") != "public":
            raise ValueError("Invalid or non-public portable eval")
        out["evals"][eid] = checked
    for name, payload in value["bundles"].items():
        if not isinstance(payload, dict) or set(payload) != {"manifest", "members"}:
            raise ValueError("Invalid portable Bundle fields")
        checked = packages.validate(**payload)
        if name != checked["manifest"]["name"] or checked["manifest"]["revision"] < 1 or packages.visibility_of(checked) != "public":
            raise ValueError("Invalid or non-public portable Bundle")
        if packages.reasons(checked):
            raise ValueError("Finish Bundle members before attaching them in an imported team")
        out["bundles"][name] = checked
    for aid, doc in value["agents"].items():
        if not isinstance(doc, dict) or aid != doc.get("id") or roster.agent_path(aid) is None:
            raise ValueError("Invalid portable agent ID")
        out["agents"][aid] = _agent_safe(doc)
    expected_agents = {who for team in teams for node in team.get("graph", {}).get("nodes", [])
                       for who in [node.get("agent_ref"), *(node.get("pool") or [])] if who}
    if expected_agents != set(out["agents"]):
        raise ValueError("Portable agent dependencies do not match the team references")
    evals, bundles = required(teams, out["agents"])
    if evals != set(out["evals"]) or bundles != set(out["bundles"]):
        raise ValueError("Repository dependencies do not match the team references")
    return out


def _without_version(doc: dict) -> dict:
    return {key: val for key, val in doc.items() if key != "version"}


def preview(payload: dict, local_teams: dict[str, dict | None], *, base_versions: dict | None = None) -> dict:
    """같은 이름의 다른 정의는 거절하고 갱신할 Bundle과 팀의 기준 판을 돌려준다."""
    versions = {"team:" + sid: repository_edit.version_of(doc) for sid, doc in local_teams.items()}
    for eid, doc in payload["evals"].items():
        current = eval_store.load(eid)
        if base_versions is not None and base_versions.get("eval:" + eid, 0) != (current["version"] if current else 0):
            raise repository_edit.DocumentConflict("An eval dependency changed. Preview the import again")
        if current and _without_version(current) != _without_version(doc):
            raise ValueError(f"Eval {eid} differs from the local definition")
        versions["eval:" + eid] = current["version"] if current else 0
    agent_defaults = []
    for aid, doc in payload["agents"].items():
        current = roster.get_agent(aid)
        if current is None:
            raise ValueError(f"Register agent {aid} on this machine before importing this team")
        if base_versions is not None and base_versions.get("agent:" + aid, repository_edit.NEW_DOCUMENT_VERSION) != repository_edit.version_of(current):
            raise repository_edit.DocumentConflict("An agent dependency changed. Preview the import again")
        local = _defaults(current)
        if local != doc:
            agent_defaults.append({"id": aid, "current": local["harness"], "incoming": doc["harness"],
                                   "can_replace": current.get("source") == roster.USER_SOURCE})
        versions["agent:" + aid] = repository_edit.version_of(current)
    risks = []
    for name, unit in payload["bundles"].items():
        current = packages.load(name)
        if base_versions is not None and base_versions.get("bundle:" + name, 0) != (current["manifest"]["revision"] if current else 0):
            raise repository_edit.DocumentConflict("A Bundle dependency changed. Preview the import again")
        row = packages.import_preview(archive(unit))
        versions["bundle:" + name] = row["existing_base_version"]
        if unit["manifest"].get("mcpServers"):
            risks.append({"name": name, "manifest": unit["manifest"], "mcp_hash": row["mcp_hash"]})
    return {"base_versions": versions, "risks": risks, "agent_defaults": agent_defaults}


def archive(unit: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("manifest.json", json.dumps(unit["manifest"], ensure_ascii=False))
        for path, text in unit["members"].items():
            out.writestr(path, text)
    return buf.getvalue()


def install(payload: dict, *, confirm: bool, base_versions: dict | None, replace_agent_defaults: bool = False) -> None:
    if any(unit["manifest"].get("mcpServers") for unit in payload["bundles"].values()) and not confirm:
        raise ValueError("Review and confirm Bundle MCP declarations before importing this team")
    for aid, doc in payload["agents"].items():
        current = roster.get_agent(aid)
        if current is None:
            raise ValueError(f"Register agent {aid} on this machine before importing this team")
        if (base_versions or {}).get("agent:" + aid) != repository_edit.version_of(current):
            raise repository_edit.DocumentConflict("An agent dependency changed. Preview the import again")
        if replace_agent_defaults and _defaults(current) != doc:
            if not confirm:
                raise ValueError("Review and confirm changes to local agent Repository defaults before importing this team")
            if current.get("source") != roster.USER_SOURCE:
                raise ValueError(f"Built-in agent {aid} cannot change its Repository defaults")
    for name, unit in payload["bundles"].items():
        current = packages.load(name)
        base = (base_versions or {}).get("bundle:" + name, 0)
        if current and base_versions is None:
            raise repository_edit.DocumentConflict("Preview Bundle dependencies again before importing")
        packages.import_archive(archive(unit), base_version=base, confirmed_mcp_hash=packages.mcp_hash(unit["manifest"]) if confirm else None)
    for eid, doc in payload["evals"].items():
        current = eval_store.load(eid)
        if current:
            if (base_versions or {}).get("eval:" + eid) != current["version"]:
                raise repository_edit.DocumentConflict("An eval dependency changed. Preview the import again")
            if _without_version(current) != _without_version(doc):
                raise ValueError(f"Eval {eid} differs from the local definition")
        else:
            if (base_versions or {}).get("eval:" + eid, 0) != 0:
                raise repository_edit.DocumentConflict("An eval dependency changed. Preview the import again")
            eval_store.save(doc, create=True)
    for aid, doc in payload["agents"].items():
        current = roster.get_agent(aid)
        if current is None or (base_versions or {}).get("agent:" + aid) != repository_edit.version_of(current):
            raise repository_edit.DocumentConflict("An agent dependency changed. Preview the import again")
        if replace_agent_defaults and _defaults(current) != doc:
            changed = repository_edit.clean_document(current)
            changed.setdefault("harness", {}).update(doc["harness"])
            roster.save_agent(changed, base_version=repository_edit.version_of(current))


class Rollback:
    """변경 대상 파일만 보관한다. 실패한 쓰기의 판 결번은 보존하고 정의·바인딩은 복원한다."""
    def __init__(self):
        self.files: dict[Path, bytes | None] = {}
        self.total = 0
        self.writes: dict[Path, tuple[int, int, bytes] | None] = {}
        self.copies = {}
        self.new_sources = []

    def add(self, path: Path, *, track: bool = False) -> None:
        anchors = [root.absolute() for root in (storage.root(), storage.registry_dir(), storage.structures_dir(), roster.state_root())]
        root = next((anchor for anchor in sorted(anchors, key=lambda p: len(p.parts), reverse=True)
                     if anchor in path.absolute().parents and anchor.resolve() in path.resolve().parents), None)
        if root is None:
            raise ValueError("Import target leaves the data folder")
        for parent in [path, *path.parents]:
            if packages._linked(parent):
                raise ValueError("Import targets cannot contain links")
            if parent == root:
                break
        if path in self.files:
            return
        data = None
        if path.exists():
            with path.open("rb") as stream:
                data = stream.read(100 * 1024 * 1024 - self.total + 1)
        self.total += len(data or b"")
        if self.total > 100 * 1024 * 1024 or len(self.files) >= 1000:
            raise ValueError("Import rollback exceeds its size limit")
        self.files[path] = data
        if track:
            self.writes[path] = None

    def written(self, path: Path, data: bytes) -> None:
        """성공한 쓰기만 기록한다. 외부 편집을 우리 것으로 오인하지 않도록 쓴 바이트를 기준으로 삼는다."""
        info = path.lstat()
        self.writes[path] = (info.st_ino, len(data), hashlib.sha256(data).digest())

    def save_structure(self, team: dict, *, base_version: str | None) -> dict:
        # 충돌로 바뀐 이름까지 실제 대상에서만 원본을 보관한다. 검증 실패나 생성 경합의 패자는 복구 대상이 아니다.
        path = storage.structures_dir() / f"{storage._check_sid(team['meta']['id'])}.json"
        self.add(path, track=True)
        saved = storage.save_structure(team, base_version=base_version)
        self.written(path, atomic_io.json_bytes(saved))
        return saved

    def _unchanged(self, path: Path, expected: tuple[int, int, bytes]) -> bool:
        try:
            if packages._linked(path) or packages._linked(path.parent):
                return False
            info = path.lstat()
            ino, size, digest = expected
            if info.st_ino != ino or info.st_size != size or not path.is_file():
                return False
            with path.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").digest() == digest
        except OSError:
            return False

    def repository(self, payload: dict) -> None:
        for eid in payload["evals"]:
            self.add(eval_store.path_of(eid))
        for aid in payload["agents"]:
            path = roster.agent_path(aid)
            if not path.is_file() and (roster.get_agent(aid) or {}).get("account"):
                from backend.accounts import store as accounts

                path = accounts.path(aid)
            else:
                state = roster.state_path(aid)
                if state is None:
                    raise ValueError("Invalid agent state path")
                self.add(state)
            self.add(path)
        for name, incoming in payload["bundles"].items():
            old = packages.load(name)
            directory = packages.definition_dir(name)
            if not directory.exists():
                self.new_sources.append(directory)
            self.add(directory / "manifest.json")
            for member in set(incoming["members"]) | set((old or {}).get("members", {})):
                path = directory.joinpath(*member.split("/"))
                self.add(path)
            self.add(packages._config_dir(name) / "installation.json")
            copies = packages._path("config", "repository_bundles", name, "copies")
            self.copies[copies] = set(copies.iterdir()) if copies.exists() else set()

    def restore(self) -> None:
        conflicts = []
        for path, data in self.files.items():
            if path in self.writes:
                expected = self.writes[path]
                if expected is None:
                    continue
                if not self._unchanged(path, expected):
                    conflicts.append(path.name)
                    continue
            if data is None:
                if path.exists():
                    atomic_io.unlink(path)
            else:
                atomic_io.write_bytes(path, data)
        for directory, previous in self.copies.items():
            if directory.exists():
                for child in set(directory.iterdir()) - previous:
                    if child.is_dir() and packages._HASH.fullmatch(child.name) and not packages._linked(child):
                        atomic_io.rmtree(child)
        for directory in self.new_sources:
            if directory.exists() and not packages._linked(directory):
                atomic_io.rmtree(directory)
        if conflicts:
            raise repository_edit.DocumentConflict("Import failed. Kept files changed during import: " + ", ".join(conflicts))
