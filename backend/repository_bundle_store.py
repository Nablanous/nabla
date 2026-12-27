"""혼합 Bundle의 정의·설치 사본·신뢰를 관리한다. 설치와 읽기는 서버나 모델을 시작하지 않는다."""
from __future__ import annotations

import hashlib
import io
import json
from functools import cache
import re
import stat
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qsl, urlparse

from backend import atomic_io, eval_store, repository_edit, safepath, skill_store, storage
from backend.optional_modules import lazy, present

# MCP 처리 코드는 공개판에 없다 — 처음 쓸 때 읽어 MCP 없는 설치에서도 이 모듈이 import 된다(backend/optional_modules.py, 2026-11-14 결정)
mcp_registry = lazy("backend.mcp.registry")

MAX_MANIFEST_BYTES = 64 * 1024
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_EXPANDED_BYTES = 16 * 1024 * 1024
MAX_FILES = 256
MAX_ATTACHMENTS = 8
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_HASH = re.compile(r"[a-f0-9]{64}")
_SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?")
_MEMBER = re.compile(r"(?:skills|evals)/(?:[a-z0-9_-]+/)*[a-z0-9_]{1,64}\.(?:md|json)")
_SECRET = re.compile(r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|xai-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._~+/-]{16,}")
_SECRET_NAME = re.compile(r"(?:^|[_-])(?:key|token|secret|password|credential)s?(?:$|[_-])", re.I)
_SCHEMA = json.loads((Path(__file__).parent / "schema" / "repository_bundle.schema.json").read_text(encoding="utf-8"))
@cache
def _validator():
    from jsonschema import Draft202012Validator

    return Draft202012Validator(_SCHEMA)


class BundleError(ValueError):
    status = 400


class BundleConflict(BundleError):
    status = 409


class BundleMissing(BundleError):
    status = 404


def _json_bytes(value: Any) -> bytes:
    try:
        return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise BundleError("Bundle JSON must contain finite values and valid text") from None


def decode_json(raw: bytes | str, *, limit: int = MAX_MANIFEST_BYTES) -> Any:
    def pairs(values):
        out = {}
        for key, value in values:
            if key in out:
                raise BundleError("Duplicate JSON keys are not allowed")
            out[key] = value
        return out

    def constant(_):
        raise BundleError("Bundle JSON numbers must be finite")

    try:
        data = raw.encode("utf-8") if isinstance(raw, str) else raw
        if not isinstance(data, bytes) or len(data) > limit:
            raise BundleError("Bundle JSON exceeds its size limit")
        out = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
        _json_bytes(out)
        return out
    except (ValueError, UnicodeError, RecursionError, OverflowError) as exc:
        if isinstance(exc, BundleError):
            raise
        raise BundleError("Invalid Bundle JSON") from None


def checked_name(name: Any) -> str:
    if not isinstance(name, str) or len(name) > 64 or not _NAME.fullmatch(name) or safepath.reserved_device_name(name):
        raise BundleError("Use a Bundle name with lowercase letters, digits and single hyphens")
    return name


def _linked(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _path(*parts: str) -> Path:
    root = storage.root().resolve()
    current = root
    for part in parts:
        child = safepath.child(current, part)
        if child is None or safepath.reserved_device_name(part) or not safepath.inside(root, child) or _linked(child):
            raise BundleConflict("A Bundle path cannot contain links or leave its data folder")
        current = child
    return current


def definition_dir(name: str) -> Path:
    return _path("registry", "repository_bundles", checked_name(name))


def _config_dir(name: str) -> Path:
    return _path("config", "repository_bundles", checked_name(name))


def member_path(path: Any, *, kind: str | None = None) -> str:
    if not isinstance(path, str) or "\\" in path or len(path) > 256:
        raise BundleError("Bundle members need relative forward-slash paths")
    normalized = path[2:] if path.startswith("./") else path
    if not _MEMBER.fullmatch(normalized) or any(safepath.reserved_device_name(part) for part in normalized.split("/")):
        # 파일 이름 줄기가 곧 스킬 · 평가 이름이다(`skill_store.NAME_RE` · `eval_store._ID`, 하이픈 없음) — 폴더 마디만 하이픈을 받는다
        prefix, sep, name = normalized.rpartition("/")
        stem, dot, suffix = name.rpartition(".")
        if name and dot and stem and "-" in stem:
            fixed_name = stem.replace("-", "_") + dot + suffix
            fixed_str = f"{prefix}{sep}{fixed_name}"
            fixed_expected = "skills" if fixed_str.endswith(".md") else "evals"
            if (
                _MEMBER.fullmatch(fixed_str)
                and not any(safepath.reserved_device_name(part) for part in fixed_str.split("/"))
                and fixed_str.split("/")[0] == fixed_expected
                and (kind is None or fixed_expected == kind)
            ):
                raise BundleError("Invalid Bundle member path: file names use lowercase letters, digits and underscores "
                                  f"(rename {name} to {fixed_name})")
        raise BundleError("Invalid Bundle member path")
    expected = "skills" if normalized.endswith(".md") else "evals"
    if normalized.split("/")[0] != expected or (kind is not None and expected != kind):
        raise BundleError("The member path does not match its kind")
    return normalized


def _url(value: str) -> None:
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        raise BundleError("Bundle URLs need http(s) and cannot contain credentials")
    if any(_SECRET_NAME.search(key) for key, _value in parse_qsl(parsed.query)):
        raise BundleError("Put credentials in secret_env, not a Bundle URL")


def _no_secrets(value: Any) -> None:
    if isinstance(value, str):
        if "\0" in value or _SECRET.search(value):
            raise BundleError("Secrets cannot be stored in a Bundle")
    elif isinstance(value, dict):
        for key, item in value.items():
            _no_secrets(key)
            _no_secrets(item)
    elif isinstance(value, list):
        for item in value:
            _no_secrets(item)


def server_id(bundle_name: str, server_name: str) -> str:
    checked_name(bundle_name)
    if not mcp_registry._ID_RE.fullmatch(server_name):
        raise BundleError("Invalid MCP server name")
    return "rb_" + hashlib.sha256((bundle_name + "\0" + server_name).encode()).hexdigest()[:29]


def mcp_hash(manifest: dict) -> str:
    return hashlib.sha256(_json_bytes(manifest.get("mcpServers") or {})).hexdigest()


def validate(manifest: Any, members: Any) -> dict:
    raw = _json_bytes(manifest)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise BundleError("A Bundle manifest is limited to 64 KB")
    if not isinstance(manifest, dict) or type(manifest.get("revision")) is not int or type(manifest.get("schema_version")) is not int:
        raise BundleError("Invalid Bundle revision or schema version")
    error = next(_validator().iter_errors(manifest), None)
    if error:
        field = ".".join(map(str, error.absolute_path)) or "manifest"
        raise BundleError(f"Invalid Bundle field ({field})")
    checked_name(manifest["name"])
    version = _SEMVER.fullmatch(manifest["version"])
    if not version or (version[4] and any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in version[4].split("."))):
        raise BundleError("Bundle version must use SemVer, such as 1.0.0")
    manifest = decode_json(raw)
    expected = []
    for kind in ("skills", "evals"):
        manifest[kind] = ["./" + member_path(path, kind=kind) for path in manifest[kind]]
        expected.extend(path[2:] for path in manifest[kind])
    if len(expected) != len(set(expected)):
        raise BundleError("Bundle member paths must be unique")
    if not isinstance(members, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in members.items()):
        raise BundleError("Bundle members must be a map of relative paths to file text")
    normalized = {}
    total = len(_json_bytes(manifest))
    for key, text in members.items():
        path = member_path(key)
        if path in normalized:
            raise BundleError("Bundle member paths must be unique")
        try:
            data = text.encode("utf-8")
        except UnicodeError:
            raise BundleError("Bundle members must be valid UTF-8") from None
        cap = skill_store.MAX_FILE_BYTES if path.startswith("skills/") else eval_store.MAX_BYTES
        if len(data) > cap:
            raise BundleError(f"Bundle member exceeds its size limit: {path}")
        if path.startswith("evals/"):
            try:
                definition = eval_store.validate(decode_json(data, limit=eval_store.MAX_BYTES), check_path=False)
            except eval_store.EvalError as exc:
                raise BundleError(f"{path}: {exc}") from None
            if definition["id"] != PurePosixPath(path).stem:
                raise BundleError(f"Eval id must match the member file: {path}")
            text = _json_bytes(definition).decode()
        else:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        _no_secrets(text)
        normalized[path] = text
        total += len(text.encode("utf-8"))
    if set(expected) != set(normalized):
        raise BundleError("Every declared member must exist, with no undeclared files")
    if total > MAX_EXPANDED_BYTES:
        raise BundleError("A Bundle is limited to 16 MB of expanded files")
    _no_secrets(manifest)
    for url in [manifest.get("homepage"), (manifest.get("author") or {}).get("url")]:
        if url:
            _url(url)
    config = manifest.get("config") or {}
    if "skill_budget_chars" in config and type(config["skill_budget_chars"]) is not int:
        raise BundleError("The skill budget must be an integer")
    if manifest.get("mcpServers") and not present("backend.mcp.registry"):
        # MCP 처리 코드가 없는 설치(공개판, D663)에는 꾸러미의 MCP 서버를 받을 등록부가 없다 - 검사 전에 그렇다고 거절한다
        raise BundleError("MCP servers are not available in this build of Nabla, so mcpServers must be empty")
    for name, server in (manifest.get("mcpServers") or {}).items():
        if {"HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "COMSPEC", "SYSTEMROOT", "WINDIR"} & (set(server.get("env") or {}) | set(server.get("secret_env") or [])):
            raise BundleError("Bundle MCP cannot override the process home or shell")
        problems = mcp_registry.validate_server({**server, "id": server_id(manifest["name"], name)})
        if problems:
            raise BundleError(f"MCP {name}: " + "; ".join(problems))
        for env_name in server.get("env") or {}:
            if _SECRET_NAME.search(env_name):
                raise BundleError("Put credential names in secret_env, not env")
        if server["transport"] == "http":
            _url(server["url"])
        for argument in server.get("args") or []:
            if argument.startswith("-") and _SECRET_NAME.search(argument.lstrip("-").split("=", 1)[0]):
                raise BundleError("Put credentials in secret_env, not command arguments")
    return {"manifest": manifest, "members": normalized}


def fingerprint(payload: dict, *, distribution: bool = False) -> str:
    manifest = dict(payload["manifest"])
    if distribution:
        manifest.pop("revision", None)
    return hashlib.sha256(_json_bytes({"manifest": manifest, "members": payload["members"]})).hexdigest()


def reasons(payload: dict) -> list[str]:
    manifest = payload["manifest"]
    out = [] if manifest["description"].strip() else ["Add a description"]
    for path in manifest["skills"]:
        name = PurePosixPath(path).stem
        skill = skill_store.parse(name, payload["members"][path[2:]])
        if skill.draft:
            detail = f" ({', '.join(skill.reasons)})" if skill.reasons else ""
            out.append(f"{path[2:]}: finish this skill{detail}")
    for path in manifest["evals"]:
        definition = decode_json(payload["members"][path[2:]], limit=eval_store.MAX_BYTES)
        out.extend(f"{path[2:]}: {reason}" for reason in eval_store.reasons(definition))
    return out


def _require_finished(payload: dict, action: str) -> None:
    """미완성 멤버가 있으면 무엇을 고칠지까지 적어 거절한다 — 앞머리 `Finish all Bundle members before …` 는 그대로 둔다."""
    problems = reasons(payload)
    if problems:
        raise BundleConflict(f"Finish all Bundle members before {action}: " + "; ".join(problems))


def visibility_of(payload: dict | None) -> str:
    if payload is None:
        return "unknown"
    manifest = payload["manifest"]
    visibilities = [manifest.get("visibility", "public")]
    visibilities.extend(skill_store.visibility_bytes(text.encode(), name=PurePosixPath(path).name)
                        for path, text in payload["members"].items() if path.startswith("skills/"))
    visibilities.extend(decode_json(text, limit=eval_store.MAX_BYTES).get("visibility", "public")
                        for path, text in payload["members"].items() if path.startswith("evals/"))
    return "unknown" if "unknown" in visibilities else "internal" if "internal" in visibilities else "public"


def _read_payload(directory: Path) -> dict:
    manifest_file = directory / "manifest.json"
    if _linked(directory) or _linked(manifest_file) or not safepath.inside(storage.root(), directory):
        raise BundleConflict("This Bundle path cannot be read safely")
    with manifest_file.open("rb") as source:
        manifest = decode_json(source.read(MAX_MANIFEST_BYTES + 1))
    if not isinstance(manifest, dict):
        raise BundleConflict("This Bundle manifest cannot be read safely")
    paths = [*manifest.get("skills", [])] if isinstance(manifest.get("skills"), list) else []
    paths += manifest.get("evals", []) if isinstance(manifest.get("evals"), list) else []
    if len(paths) > 128:
        raise BundleConflict("This Bundle has too many members")
    members = {}
    for value in paths:
        member = member_path(value)
        path = directory
        for part in member.split("/"):
            path = path / part
            if _linked(path) or not safepath.inside(directory, path):
                raise BundleConflict("This Bundle member cannot be read safely")
        cap = skill_store.MAX_FILE_BYTES if member.startswith("skills/") else eval_store.MAX_BYTES
        with path.open("rb") as source:
            members[member] = source.read(cap + 1).decode("utf-8")
    return validate(manifest, members)


def _record(name: str, filename: str, *, limit: int = MAX_MANIFEST_BYTES) -> dict | None:
    path = _config_dir(name) / filename
    if _linked(path):
        raise BundleConflict("This Bundle record cannot be read safely")
    if not path.exists():
        return None
    try:
        with path.open("rb") as stream:
            value = decode_json(stream.read(limit + 1), limit=limit)
        if not isinstance(value, dict):
            raise BundleError("Invalid record")
        return value
    except (OSError, BundleError):
        raise BundleConflict("This Bundle record cannot be read safely") from None


def _history(name: str) -> dict:
    history = _record(name, "history.json") or {"revision": 0, "installation_version": 0, "published": {}}
    if (set(history) != {"revision", "installation_version", "published"}
            or any(type(history.get(key)) is not int or history[key] < 0 for key in ("revision", "installation_version"))
            or not isinstance(history.get("published"), dict)
            or any(not isinstance(k, str) or not isinstance(v, str) or not _HASH.fullmatch(v) for k, v in history["published"].items())):
        raise BundleConflict("This Bundle's version history cannot be read safely")
    return history


def _write_history(name: str, history: dict) -> None:
    data = _json_bytes(history)
    if len(data) > MAX_MANIFEST_BYTES:
        raise BundleConflict("This Bundle's version history reached its size limit; the previous history is preserved")
    atomic_io.write_bytes(_config_dir(name) / "history.json", data)


def _state(name: str) -> dict | None:
    state = _record(name, "installation.json")
    return _validate_state(state)


def _validate_state(state: Any) -> dict | None:
    if state is None:
        return None
    if (not isinstance(state, dict) or set(state) != {"definition_hash", "revision", "version", "enabled", "trusted_mcp_hash", "config", "installation_version"}
            or not isinstance(state.get("definition_hash"), str) or not _HASH.fullmatch(state["definition_hash"])
            or not isinstance(state.get("trusted_mcp_hash"), str) or not _HASH.fullmatch(state["trusted_mcp_hash"])
            or type(state.get("enabled")) is not bool or not isinstance(state.get("version"), str)
            or not _SEMVER.fullmatch(state["version"])
            or any(type(state.get(k)) is not int or state[k] < 1 for k in ("revision", "installation_version"))):
        raise BundleConflict("This Bundle's installation cannot be read safely")
    _settings(state.get("config"))
    return state


def _settings(value: Any) -> dict:
    if value is None:
        return {}
    if (not isinstance(value, dict) or set(value) - {"skill_budget_chars"}
            or ("skill_budget_chars" in value and (type(value["skill_budget_chars"]) is not int or not 256 <= value["skill_budget_chars"] <= 24000))):
        raise BundleError("Only a skill_budget_chars setting from 256 to 24000 is supported")
    return dict(value)


def _pending(name: str) -> bool:
    path = _config_dir(name) / "edit.json"
    if _linked(path):
        raise BundleConflict("This Bundle edit cannot be read safely")
    return path.exists()


def _load(name: str) -> dict | None:
    directory = definition_dir(name)
    if _pending(name):
        raise BundleConflict("This Bundle edit needs recovery before it can be read")
    if not directory.exists():
        return None
    try:
        payload = _read_payload(directory)
        if payload["manifest"]["name"] != name or payload["manifest"]["revision"] < 1:
            raise BundleError("Invalid stored Bundle")
        return payload
    except (OSError, UnicodeError, BundleError):
        raise BundleConflict("This Bundle cannot be read safely") from None


@repository_edit.reading
def load(name: str) -> dict | None:
    return _load(checked_name(name))


def preview(manifest: Any, members: Any) -> dict:
    """미리 보기는 경로나 판 기록·잠금·설치를 만들지 않는다."""
    payload = validate(manifest, members)
    why = reasons(payload)
    return {**payload, "item_type": "bundle", "id": payload["manifest"]["name"],
            "display_name": payload["manifest"].get("displayName") or payload["manifest"]["name"],
            "base_version": payload["manifest"]["revision"], "definition_hash": fingerprint(payload),
            "mcp_hash": mcp_hash(payload["manifest"]), "visibility": visibility_of(payload),
            "readable": True, "draft": bool(why), "reasons": why,
            "risks": payload["manifest"].get("mcpServers") or {}}


@repository_edit.reading
def detail(name: str) -> dict | None:
    payload = _load(checked_name(name))
    if payload is None:
        return None
    state = _state(name)
    if state is not None and (state["definition_hash"] != fingerprint(payload) or state["revision"] != payload["manifest"]["revision"]):
        raise BundleConflict("The installed Bundle and Library definition differ; restore the package files from a verified backup")
    servers = payload["manifest"].get("mcpServers") or {}
    # 값이 있는지는 MCP 가 띄울 때 고르는 출처(셸 · `.env` · 키링 `mcp` 칸)로 본다 — 이 프로세스의 환경만 보면 Connections 에서 넣은 토큰이 Missing 이다
    # MCP 서버를 싣지 않은 Bundle 은 물을 것이 없다 - MCP 처리 코드가 없는 설치(공개판, D663)에서도 그 Bundle 의 상세가 선다
    present = mcp_registry.secrets_present({env for server in servers.values() for env in server.get("secret_env") or []}) if servers else {}
    connections = [{"name": key, "id": server_id(name, key), "source": "repository_bundle", "bundle": name,
                    "version": payload["manifest"]["version"], "transport": server["transport"],
                    "enabled": bool(state and state["enabled"] and server.get("enabled") is not False),
                    "status": "off" if not state or not state["enabled"] or server.get("enabled") is False else
                              "missing" if any(not present.get(env) for env in server.get("secret_env") or []) else "configured",
                    "secrets": [{"env": env, "configured": bool(present.get(env))} for env in server.get("secret_env") or []]}
                   for key, server in servers.items()]
    return {**preview(**payload), "connections": connections, "installed": state is not None, "enabled": bool(state and state["enabled"]),
            "installation_version": state["installation_version"] if state else 0,
            "config": state["config"] if state else {}, "references": references(name)}


@repository_edit.reading
def library_names() -> list[str]:
    """Library 정의 폴더의 이름 — 이름순. 폴더 이름만 읽고 정의는 펼치지 않는다."""
    parent = _path("registry", "repository_bundles")
    if not parent.exists():
        return []
    return [directory.name for directory in sorted(parent.iterdir()) if not directory.name.startswith(".") and directory.is_dir()]


@repository_edit.reading
def library(*, q: str = "", tag: str = "", kind: str = "") -> dict:
    rows = []
    for name in library_names():
        try:
            row = detail(name)
        except BundleError:
            row = {"item_type": "bundle", "id": name, "display_name": name,
                   "manifest": {"description": "", "skills": [], "evals": [], "tags": []},
                   "base_version": None, "visibility": "unknown", "readable": False, "draft": True,
                   "reasons": ["Couldn't read this Bundle"], "installed": False, "enabled": False}
        if row:
            rows.append({key: value for key, value in row.items() if key != "members"})
    tags = sorted({tag for row in rows for tag in row["manifest"].get("tags", [])})
    shown = [row for row in rows if (not kind or row["manifest"].get(kind))
             and (not tag or tag in row["manifest"].get("tags", []))
             and all(word in " ".join([row["id"], row["display_name"], row["manifest"]["description"],
                                      *row["manifest"].get("tags", [])]).lower() for word in q.lower().split())]
    return {"bundles": shown, "tags": tags}


def references(name: str) -> list[dict]:
    from backend import roster

    def names(value) -> list:
        return value if isinstance(value, list) else []

    refs = []
    for agent in roster.list_agents():
        if name in ((agent.get("harness") or {}).get("repository_bundles") or []):
            refs.append({"item_type": "agent", "id": agent["id"]})
    # 손으로 고쳤거나 깨진 파일도 읽히는 칸의 이름은 센다(지우기 보호는 넉넉하게) — 타입이 어긋난 칸에서 설치 · 저장 응답이 죽지 않게만 한다
    for folder in (storage.structures_dir(), storage.structures_dir() / "generated"):
        for path in folder.glob("*.json"):
            team = storage._structure_file(path)
            if not team:
                continue
            if name in names(team.get("repository_bundles")):
                refs.append({"item_type": "team", "id": team["meta"]["id"]})
            for node in repository_edit.nodes_of(team):
                if isinstance(node, dict) and any(name in names(node.get(key)) for key in ("repository_bundles", "agent_repository_bundles")):
                    refs.append({"item_type": "node", "id": node.get("id"), "team_id": team["meta"]["id"]})
    return refs


def _check_ids(payload: dict) -> None:
    servers = payload["manifest"].get("mcpServers") or {}
    if not servers:
        return              # 견줄 id 가 없다 — 읽기(`installed`)마다 다른 정의를 모두 펼치지 않는다(Del 의 대화 턴이 번들마다 부른다)
    name = payload["manifest"]["name"]
    ids = {server_id(name, server) for server in servers}
    if len(ids) != len(servers) or ids & {row.get("id") for row in mcp_registry._read()}:
        raise BundleConflict("A Bundle MCP id collides with an existing MCP server")
    parent = _path("registry", "repository_bundles")
    if parent.exists():
        for directory in parent.iterdir():
            if directory.name == name or directory.name.startswith(".") or not directory.is_dir():
                continue
            try:
                other = _load(directory.name)
            except BundleError:
                if ids:
                    raise BundleConflict("Resolve unreadable Bundles before granting MCP servers") from None
                continue
            if other and ids & {server_id(directory.name, server) for server in other["manifest"].get("mcpServers") or {}}:
                raise BundleConflict("A Bundle MCP id collides with another Bundle")


@repository_edit.reading
def owns_server_id(sid: str) -> bool:
    for name in library_names():
        try:
            payload = _load(name)
        except BundleError:
            continue
        if payload and sid in {server_id(name, server) for server in payload["manifest"].get("mcpServers") or {}}:
            return True
    return False


def _trust(payload: dict, confirmed_mcp_hash: str | None, *, current_hash: str | None = None) -> str:
    digest = mcp_hash(payload["manifest"])
    if payload["manifest"].get("mcpServers") and digest != current_hash and confirmed_mcp_hash != digest:
        raise BundleConflict("Review and confirm this exact Bundle MCP declaration")
    _check_ids(payload)
    return digest


def _advance(name: str, *, revision: int | None = None, installation: bool = False) -> dict:
    history = _history(name)
    if revision is not None:
        history["revision"] = max(history["revision"], revision)
    if installation:
        history["installation_version"] += 1
    _write_history(name, history)
    return history


def _write_payload(directory: Path, payload: dict) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    for member, text in payload["members"].items():
        atomic_io.write_text(directory / member, text)
    # manifest를 맨 나중에 공개해 완성되지 않은 사본을 정의로 읽지 않게 한다.
    atomic_io.write_bytes(directory / "manifest.json", _json_bytes(payload["manifest"]))


def _copy(payload: dict) -> Path:
    name = payload["manifest"]["name"]
    digest = fingerprint(payload)
    target = _path("config", "repository_bundles", name, "copies", digest)
    if target.exists():
        if fingerprint(_read_payload(target)) != digest:
            raise BundleConflict("This installed copy has changed; restore the package files from a verified backup")
        return target
    temporary = target.with_name(".copy-" + uuid.uuid4().hex)
    try:
        _write_payload(temporary, payload)
        atomic_io.rename(temporary, target)
    finally:
        if temporary.exists():
            atomic_io.rmtree(temporary)
    return target


def _restore_state(name: str, state: dict | None) -> None:
    path = _config_dir(name) / "installation.json"
    if state is None:
        atomic_io.unlink(path, missing_ok=True)
    else:
        atomic_io.write_json(path, state)


def _recover(name: str) -> None:
    journal = _record(name, "edit.json")
    if journal is None:
        return
    if (set(journal) != {"nonce", "new_hash", "old_state", "new_state", "had_source"}
            or not isinstance(journal.get("nonce"), str) or not re.fullmatch(r"[a-f0-9]{32}", journal["nonce"])
            or not isinstance(journal.get("new_hash"), str) or not _HASH.fullmatch(journal["new_hash"])
            or type(journal.get("had_source")) is not bool):
        raise BundleConflict("This interrupted Bundle edit cannot be recovered safely")
    _validate_state(journal["old_state"])
    _validate_state(journal["new_state"])
    source = definition_dir(name)
    backup = source.with_name(".old-" + journal["nonce"])
    staged = source.with_name(".edit-" + journal["nonce"])
    for path in (source, backup, staged):
        if _linked(path) or not safepath.inside(source.parent, path):
            raise BundleConflict("This interrupted Bundle edit contains an unsafe path")
    try:
        committed = source.exists() and fingerprint(_read_payload(source)) == journal["new_hash"] and _state(name) == journal["new_state"]
    except (OSError, UnicodeError, BundleError):
        committed = False
    if not committed:
        if backup.exists():
            if source.exists():
                atomic_io.rmtree(source)
            atomic_io.rename(backup, source)
        elif not journal["had_source"] and source.exists():
            atomic_io.rmtree(source)
        elif journal["had_source"] and not source.exists():
            raise BundleConflict("The previous Bundle definition is missing; recovery stopped")
        _restore_state(name, journal["old_state"])
    for path in (backup, staged):
        if path.exists():
            atomic_io.rmtree(path)
    atomic_io.unlink(_config_dir(name) / "edit.json")


def recover(*, names: list[str] | None = None) -> None:
    import logging

    parent = _path("config", "repository_bundles")
    if not parent.exists():
        return
    if names is not None:
        pending = [checked_name(name) for name in names if _pending(checked_name(name))]
        if not pending:
            return
        with repository_edit.transaction():
            for name in pending:
                _recover(name)
        return
    with repository_edit.transaction():
        for directory in parent.iterdir():
            if directory.is_dir() and not directory.name.startswith("."):
                try:
                    _recover(checked_name(directory.name))
                except (BundleError, OSError) as exc:
                    logging.getLogger(__name__).warning("Bundle recovery failed for %s (%s: %s)", directory.name, type(exc).__name__, exc)


def _publish(payload: dict, old_state: dict | None, new_state: dict | None) -> None:
    name = payload["manifest"]["name"]
    source = definition_dir(name)
    nonce = uuid.uuid4().hex
    staged, backup = source.with_name(".edit-" + nonce), source.with_name(".old-" + nonce)
    journal = {"nonce": nonce, "new_hash": fingerprint(payload), "old_state": old_state,
               "new_state": new_state, "had_source": source.exists()}
    try:
        _write_payload(staged, payload)
        atomic_io.write_json(_config_dir(name) / "edit.json", journal)
        if source.exists():
            atomic_io.rename(source, backup)
        atomic_io.rename(staged, source)
        _restore_state(name, new_state)
    except BaseException:
        if _pending(name):
            _recover(name)
        elif staged.exists():
            atomic_io.rmtree(staged)
        raise
    # 게시된 편집 뒤 정리 실패는 성공을 실패로 바꾸지 않는다. 다음 쓰기/시작 때 같은 journal을 정리한다.
    try:
        _recover(name)
    except OSError:
        pass


def _binding(payload: dict, *, enabled: bool, config: dict, trusted_hash: str) -> dict:
    _copy(payload)
    history = _advance(payload["manifest"]["name"], installation=True)
    manifest = payload["manifest"]
    return {"definition_hash": fingerprint(payload), "revision": manifest["revision"], "version": manifest["version"],
            "enabled": enabled, "trusted_mcp_hash": trusted_hash, "config": config,
            "installation_version": history["installation_version"]}


def _prepare_save(payload: dict, *, base_version: int | None = None, create: bool = False,
                  confirmed_mcp_hash: str | None = None) -> tuple[dict, dict | None, str]:
    name = payload["manifest"]["name"]
    current = _load(name)
    if create:
        if current is not None:
            raise BundleConflict("A Bundle with this name already exists")
        if payload["manifest"]["revision"] != 0:
            raise BundleError("A new Bundle starts with revision 0")
    elif current is None:
        raise BundleMissing("Bundle not found")
    elif type(base_version) is not int or base_version != current["manifest"]["revision"] or payload["manifest"]["revision"] != base_version:
        raise BundleConflict("This Bundle changed. Reload it before saving")
    state = _state(name)
    previous_mcp = mcp_hash(current["manifest"]) if current else None
    trusted = _trust(payload, confirmed_mcp_hash, current_hash=previous_mcp)
    for path in payload["manifest"]["evals"]:
        member = path[2:]
        definition = decode_json(payload["members"][member], limit=eval_store.MAX_BYTES)
        previous = decode_json(current["members"][member], limit=eval_store.MAX_BYTES) if current and member in current["members"] else None
        if previous:
            if definition["version"] != previous["version"]:
                raise BundleConflict("A Bundle eval member changed. Reload it before saving")
            if definition != previous:
                definition["version"] += 1
        else:
            definition["version"] = max(1, definition["version"])
        payload["members"][member] = _json_bytes(definition).decode()
    published = _history(name)["published"].get(payload["manifest"]["version"])
    if published and published != fingerprint(payload, distribution=True):
        raise BundleConflict("This Bundle version was already shared with different content. Increase version first")
    revision = max(_history(name)["revision"], current["manifest"]["revision"] if current else 0) + 1
    payload["manifest"]["revision"] = revision
    if state:
        _require_finished(payload, "updating an installed Bundle")
    if state:
        from backend.repository_attachments import validate_package
        validate_package(payload)
    return payload, state, trusted


@repository_edit.reading
def plan_save(manifest: Any, members: Any, *, base_version: int | None = None, create: bool = False,
              confirmed_mcp_hash: str | None = None) -> dict:
    """저장을 실행하지 않고 검증과 다음 판 · 멤버 버전 계산까지 마친 저장본 payload 를 돌려준다."""
    payload, _, _ = _prepare_save(validate(manifest, members), base_version=base_version, create=create,
                                  confirmed_mcp_hash=confirmed_mcp_hash)
    return payload


@repository_edit.serialized
def save(manifest: Any, members: Any, *, base_version: int | None = None, create: bool = False,
         confirmed_mcp_hash: str | None = None) -> dict:
    payload = validate(manifest, members)
    name = payload["manifest"]["name"]
    _recover(name)
    payload, state, trusted = _prepare_save(payload, base_version=base_version, create=create,
                                            confirmed_mcp_hash=confirmed_mcp_hash)
    _advance(name, revision=payload["manifest"]["revision"])
    new_state = _binding(payload, enabled=state["enabled"], config=state["config"], trusted_hash=trusted) if state else None
    _publish(payload, state, new_state)
    return detail(name)


def _checked_current(name: str, base_version: int) -> dict:
    _recover(name)
    payload = _load(name)
    if payload is None:
        raise BundleMissing("Bundle not found")
    if type(base_version) is not int or base_version != payload["manifest"]["revision"]:
        raise BundleConflict("This Bundle changed. Reload it before continuing")
    return payload


@repository_edit.serialized
def install(name: str, *, base_version: int, confirmed_mcp_hash: str | None = None, config: Any = None) -> dict:
    payload = _checked_current(checked_name(name), base_version)
    if _state(name) is not None:
        raise BundleConflict("This Bundle is already installed. Reload it and use Enabled to change its state")
    _require_finished(payload, "installing")
    trusted = _trust(payload, confirmed_mcp_hash)
    from backend.repository_attachments import validate_package
    validate_package(payload)
    state = _binding(payload, enabled=True, config=_settings(config), trusted_hash=trusted)
    _restore_state(name, state)
    return detail(name)


@repository_edit.serialized
def set_enabled(name: str, *, enabled: bool, base_version: int, installation_version: int,
                confirmed_mcp_hash: str | None = None) -> dict:
    payload = _checked_current(checked_name(name), base_version)
    state = _state(name)
    if state is None:
        raise BundleConflict("Install this Bundle first")
    if type(enabled) is not bool or type(installation_version) is not int or installation_version != state["installation_version"]:
        raise BundleConflict("The Bundle installation changed. Reload it before continuing")
    if enabled:
        _require_finished(payload, "enabling")
    if enabled:
        from backend.repository_attachments import validate_package
        validate_package(payload)
        state["trusted_mcp_hash"] = _trust(payload, confirmed_mcp_hash)
    state["enabled"] = enabled
    state["installation_version"] = _advance(name, installation=True)["installation_version"]
    _restore_state(name, state)
    return detail(name)


@repository_edit.serialized
def uninstall(name: str, *, base_version: int, installation_version: int) -> dict:
    _checked_current(checked_name(name), base_version)
    state = _state(name)
    if state is None:
        raise BundleConflict("This Bundle is not installed")
    if type(installation_version) is not int or installation_version != state["installation_version"]:
        raise BundleConflict("The Bundle installation changed. Reload it before continuing")
    refs = references(name)
    if refs:
        raise BundleConflict("This Bundle is attached. Remove its references first")
    _advance(name, installation=True)
    _restore_state(name, None)
    # 기록을 먼저 지워 사본 정리 중 죽어도 다음 실행이 제거한 패키지를 다시 켜지 못하게 한다.
    copies = _path("config", "repository_bundles", name, "copies")
    if copies.exists():
        # 제거한 설치는 이미 꺼져 있다. 사본 정리 실패가 완료된 제거를 실패로 보고하지 않게 한다.
        try:
            atomic_io.rmtree(copies)
        except OSError:
            pass
    return detail(name)


@repository_edit.serialized
def delete(name: str, *, base_version: int) -> None:
    payload = _checked_current(checked_name(name), base_version)
    if _state(name) is not None:
        raise BundleConflict("Uninstall this Bundle before deleting its Library definition")
    if references(name):
        raise BundleConflict("This Bundle is attached. Remove its references first")
    _advance(name, revision=payload["manifest"]["revision"])
    source = definition_dir(name)
    trash = source.with_name(".deleted-" + uuid.uuid4().hex)
    atomic_io.rename(source, trash)
    atomic_io.rmtree(trash)


@repository_edit.reading
def installed(name: str, *, include_disabled: bool = False) -> dict:
    name = checked_name(name)
    if _pending(name):
        raise BundleConflict("This Bundle edit needs recovery")
    state = _state(name)
    if state is None:
        raise BundleConflict("Bundle is not installed")
    if not state["enabled"] and not include_disabled:
        raise BundleConflict("Bundle is disabled")
    copy = _path("config", "repository_bundles", name, "copies", state["definition_hash"])
    try:
        payload = _read_payload(copy)
    except (OSError, UnicodeError, BundleError):
        raise BundleConflict("The installed Bundle copy cannot be read safely") from None
    if fingerprint(payload) != state["definition_hash"] or payload["manifest"]["name"] != name or payload["manifest"]["revision"] != state["revision"]:
        raise BundleConflict("The installed Bundle copy does not match its binding")
    if state["trusted_mcp_hash"] != mcp_hash(payload["manifest"]):
        raise BundleConflict("The Bundle MCP declaration has not been trusted")
    _check_ids(payload)
    return {**payload, "binding": state}


@repository_edit.reading
def secret_names() -> set[str]:
    names = set()
    parent = _path("config", "repository_bundles")
    if parent.exists():
        for directory in parent.iterdir():
            if not directory.is_dir() or directory.name.startswith("."):
                continue
            try:
                payload = installed(directory.name, include_disabled=True)
            except BundleError:
                continue
            for server in payload["manifest"].get("mcpServers", {}).values():
                names.update(server.get("secret_env") or [])
    return names


def _public(payload: dict) -> None:
    if visibility_of(payload) != "public":
        raise BundleConflict("This Bundle contains internal or unreadable members and cannot be shared")


@repository_edit.serialized
def export(name: str, *, base_version: int) -> bytes:
    payload = _checked_current(checked_name(name), base_version)
    _public(payload)
    manifest = payload["manifest"]
    history = _history(name)
    digest = fingerprint(payload, distribution=True)
    published = history["published"].get(manifest["version"])
    if published and published != digest:
        raise BundleConflict("This Bundle version was already shared with different content. Increase version first")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", _json_bytes(manifest))
        for path, text in payload["members"].items():
            archive.writestr(path, text.encode("utf-8"))
    data = output.getvalue()
    if len(data) > MAX_ARCHIVE_BYTES:
        raise BundleError("The compressed Bundle exceeds 8 MB")
    history["published"][manifest["version"]] = digest
    _write_history(name, history)
    return data


def read_archive(data: bytes) -> dict:
    """모든 파일을 검증한 뒤 쓴다. Zip의 신고 크기만 신뢰하지 않고 실제 읽기에도 상한을 건다."""
    if not isinstance(data, bytes) or len(data) > MAX_ARCHIVE_BYTES:
        raise BundleError("A Bundle archive is limited to 8 MB")
    files = {}
    directories = set()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_FILES:
                raise BundleError("A Bundle archive is limited to 256 files")
            for entry in entries:
                if entry.filename.removeprefix("./").split("/")[0] == "__MACOSX":
                    raise BundleError("Remove Finder's __MACOSX metadata and zip only manifest.json, skills and evals")
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if entry.is_dir():
                    marker = "_directory.json" if entry.filename.removeprefix("./").startswith("evals/") else "_directory.md"
                    directory = member_path(entry.filename + marker).rsplit("/", 1)[0] + "/"
                    if kind not in (0, stat.S_IFDIR) or entry.flag_bits & 1 or entry.file_size:
                        raise BundleError("Bundle archives cannot contain unsafe directories")
                    if directory in directories:
                        raise BundleError("Bundle archive paths must be unique")
                    directories.add(directory)
                    continue
                if kind not in (0, stat.S_IFREG) or entry.flag_bits & 1:
                    raise BundleError("Bundle archives cannot contain links, special files or encrypted entries")
                path = "manifest.json" if entry.filename == "manifest.json" else member_path(entry.filename)
                if path in files:
                    raise BundleError("Bundle archive paths must be unique")
                cap = MAX_MANIFEST_BYTES if path == "manifest.json" else skill_store.MAX_FILE_BYTES if path.startswith("skills/") else eval_store.MAX_BYTES
                if entry.file_size > cap or entry.file_size + total > MAX_EXPANDED_BYTES:
                    raise BundleError("A Bundle archive exceeds its expanded size limit")
                with archive.open(entry) as stream:
                    raw = stream.read(cap + 1)
                total += len(raw)
                if len(raw) > cap or total > MAX_EXPANDED_BYTES:
                    raise BundleError("A Bundle archive exceeds its expanded size limit")
                files[path] = raw.decode("utf-8")
        if "manifest.json" not in files:
            raise BundleError("Bundle manifest.json is missing")
        manifest = decode_json(files.pop("manifest.json"))
        payload = validate(manifest, files)
        if manifest["revision"] < 1 or any(decode_json(text, limit=eval_store.MAX_BYTES)["version"] < 1
                                          for path, text in payload["members"].items() if path.startswith("evals/")):
            raise BundleError("Shared Bundles need saved revisions and eval member versions")
        _public(payload)
        return payload
    except (OSError, UnicodeError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        raise BundleError("This Bundle archive cannot be read safely") from None


def import_preview(data: bytes) -> dict:
    payload = read_archive(data)
    current = load(payload["manifest"]["name"])
    digest = fingerprint(payload, distribution=True)
    if ((current and current["manifest"]["version"] == payload["manifest"]["version"] and fingerprint(current, distribution=True) != digest)
            or _history(payload["manifest"]["name"])["published"].get(payload["manifest"]["version"]) not in (None, digest)):
        raise BundleConflict("This name and version already has different content")
    return {**preview(**payload), "existing_base_version": current["manifest"]["revision"] if current else 0,
            "unchanged": bool(current and fingerprint(current, distribution=True) == fingerprint(payload, distribution=True))}


@repository_edit.serialized
def import_archive(data: bytes, *, base_version: int, confirmed_mcp_hash: str | None = None, install_package: bool = True) -> dict:
    payload = read_archive(data)
    name = payload["manifest"]["name"]
    _recover(name)
    current = _load(name)
    if type(base_version) is not int or base_version != (current["manifest"]["revision"] if current else 0):
        raise BundleConflict("This Bundle changed. Preview the import again")
    digest = fingerprint(payload, distribution=True)
    previous = fingerprint(current, distribution=True) if current else None
    history = _history(name)
    if ((current and current["manifest"]["version"] == payload["manifest"]["version"] and previous != digest)
            or (history["published"].get(payload["manifest"]["version"]) not in (None, digest))):
        raise BundleConflict("This name and version already has different content")
    trusted = _trust(payload, confirmed_mcp_hash)
    old_state = _state(name)
    if install_package or old_state is not None:
        _require_finished(payload, "importing an installation")
    if install_package or old_state is not None:
        from backend.repository_attachments import validate_package
        validate_package(payload)
    if current and previous == digest:
        payload = current
    else:
        payload["manifest"]["revision"] = max(history["revision"], current["manifest"]["revision"] if current else 0) + 1
        _advance(name, revision=payload["manifest"]["revision"])
    new_state = _binding(payload, enabled=old_state["enabled"] if old_state else True,
                         config=old_state["config"] if old_state else {}, trusted_hash=trusted) if install_package else (
        _binding(payload, enabled=old_state["enabled"], config=old_state["config"], trusted_hash=trusted) if old_state else None)
    # 배포 판의 내용은 먼저 예약한다. 뒤의 실패는 판 결번/예약만 남기고 설치 바인딩을 바꾸지 않는다.
    history = _history(name)
    history["published"][payload["manifest"]["version"]] = digest
    _write_history(name, history)
    if current and previous == digest:
        _restore_state(name, new_state)
    else:
        _publish(payload, old_state, new_state)
    return detail(name)
