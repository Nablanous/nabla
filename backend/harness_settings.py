"""에이전트의 사용자 범위 CLI 설정에서 화면에 허용한 값만 읽는다(D695)."""
from __future__ import annotations

import json
import os
import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from backend import api_errors, harness_inventory, opencode_cli, roster
from backend.accounts import store as accounts
from backend.harness_instructions import NETWORK, _remote, _shown
from backend.harness_inventory import agy, claude, codex, droid, gemini, grok, hermes, kimi, opencode, pi, prime_agent
from backend.harness_inventory.context import Ctx, InventoryError

MAX_BYTES = 512 * 1024
MAX_LENGTH = 120
MAX_NAMES = 50
_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+@:/-]*")
_LABEL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+ -]*")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PERMISSION_ACTIONS = ("allow", "ask", "deny")
_LINK = "Nabla skipped a linked settings file."
_TOO_LARGE = "This settings file is too large to read."
_ALIASES = "Nabla skips settings files that use YAML aliases."
_NO_SETTINGS = "This settings file has no top-level settings object."
_NOT_REGULAR = "Nabla skipped a path that is not a regular settings file."
_CHANGED = "The settings file changed before Nabla could read it."


class _Skipped(Exception):
    """경로를 열기 전에 확인한 건너뛰기 사유."""


class _Unreadable(Exception):
    """파일 내용이나 시스템 오류를 담지 않는 영문 안내."""


def _local(path: Path) -> None:
    if _remote(path):
        raise _Skipped(NETWORK)


def _regular(info: os.stat_result) -> None:
    if info.st_nlink > 1 or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise _Skipped(_LINK)
    if not stat.S_ISREG(info.st_mode):
        raise _Skipped(_NOT_REGULAR)


def _file_info(path: Path) -> os.stat_result | None:
    _local(path)
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(info.st_mode):
        raise _Skipped(_LINK)
    _regular(info)
    return info


def _read_text(path: Path, info: os.stat_result, *, limit: int = MAX_BYTES) -> str:
    if info.st_size > limit:
        raise _Unreadable(_TOO_LARGE)
    _local(path)
    with path.open("rb") as file:
        opened = os.fstat(file.fileno())
        _regular(opened)
        if not os.path.samestat(info, opened):
            raise _Skipped(_CHANGED)
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise _Unreadable(_TOO_LARGE)
    return raw.decode("utf-8-sig")


def _yaml(text: str) -> Any:
    if any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text, Loader=yaml.SafeLoader)):
        raise _Unreadable(_ALIASES)
    return yaml.safe_load(text)


def _hermes_profile_text(path: Path) -> str | None:
    info = _file_info(path)
    return _read_text(path, info, limit=1024) if info is not None else None


def _hermes_path(ctx: Ctx) -> Path:
    # _home 은 루트 경로를 resolve 하고 active_profile 을 읽을 수 있다.
    for root in (ctx.env_path("HERMES_HOME"), hermes._native_root(ctx)):
        if root is not None:
            _local(root)
    return hermes._home(ctx, read_text=_hermes_profile_text) / "config.yaml"


def _map(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _short(value: object, pattern: re.Pattern[str] = _TOKEN) -> str:
    if not isinstance(value, str):
        return ""
    clean = "".join(char for char in value if char.isprintable()).strip()
    # 설정 토큰에서 공급자/모델 표기는 허용하고 URL 과 자격을 품은 URI 는 거른다.
    if "//" in clean or (":" in clean and "@" in clean) or not pattern.fullmatch(clean):
        return ""
    return clean[:MAX_LENGTH]


def _list_text(values: Iterable[str]) -> str:
    # 줄 전체를 제한하되 설정 이름을 중간에서 자르지 않는다.
    names: list[str] = []
    for value in filter(None, values):
        if len(names) == MAX_NAMES or len(", ".join([*names, value])) > MAX_LENGTH:
            while names and len(", ".join([*names, "…"])) > MAX_LENGTH:
                names.pop()
            return ", ".join([*names, "…"])
        names.append(value)
    return ", ".join(names)


def _names(values: Iterable[Any], pattern: re.Pattern[str] = _TOKEN) -> list[str]:
    return sorted({value for value in values if isinstance(value, str) and 0 < len(value) <= MAX_LENGTH
                   and _short(value, pattern) == value})


class _Items:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, key: str, label: str, value: str, *, mono: bool = False) -> None:
        if value:
            self.rows.append({"key": key, "label": label, "value": value, "mono": mono})

    def token(self, key: str, label: str, value: object, pattern: re.Pattern[str] = _TOKEN) -> None:
        self.add(key, label, _short(value, pattern), mono=True)

    def names(self, key: str, label: str, values: Iterable[Any], pattern: re.Pattern[str] = _TOKEN) -> None:
        self.add(key, label, _list_text(_names(values, pattern)), mono=True)


def _counts(block: dict, actions: tuple[str, ...]) -> str:
    return " · ".join(f"{len(value) if isinstance(value := block.get(action), list) else 0} {action}"
                      for action in actions)


def _claude(data: dict, path: Path, items: _Items) -> None:
    items.token("model", "Model", data.get("model"))
    permissions = _map(data.get("permissions"))
    items.token("permissions.defaultMode", "Permission mode", permissions.get("defaultMode"))
    if permissions:
        items.add("permissions", "Permission rules", _counts(permissions, _PERMISSION_ACTIONS))
    hooks = {name: len(entries) for key, entries in _map(data.get("hooks")).items()
             if isinstance(entries, list) and (name := _short(key))}
    items.add("hooks", "Hook events", _list_text(f"{key} ({hooks[key]})" for key in sorted(hooks)))
    items.names("env", "Environment variables", _map(data.get("env")), _ENV_NAME)
    style = data.get("outputStyle")
    if isinstance(style, str):
        items.token("outputStyle", "Output style", style, _LABEL)
    elif isinstance(style, dict):
        items.add("outputStyle", "Output style", "Set")
    items.add("statusLine", "Status line", "Set" if data.get("statusLine") else "Not set")
    items.add("apiKeyHelper", "API key helper", "Set" if data.get("apiKeyHelper") else "Not set")
    denied_mcp = [row.get("serverName") for row in (data.get("deniedMcpServers") or [])
                  if isinstance(row, dict) and isinstance(row.get("serverName"), str)]
    items.names("deniedMcpServers", "Blocked MCP servers", denied_mcp)
    enabled_plugins = [k for k, v in _map(data.get("enabledPlugins")).items() if v is True]
    items.names("enabledPlugins", "Enabled plugins", enabled_plugins)


def _codex(data: dict, path: Path, items: _Items) -> None:
    for key, label in (("model", "Model"), ("model_reasoning_effort", "Reasoning effort"),
                       ("approval_policy", "Approval policy"), ("sandbox_mode", "Sandbox mode"),
                       ("profile", "Active profile"), ("model_provider", "Model provider")):
        items.token(key, label, data.get(key))
    items.names("profiles", "Profiles", _map(data.get("profiles")))
    providers = _map(data.get("model_providers"))
    items.names("model_providers", "Model providers", providers)
    items.names("model_providers.env_key", "Provider environment variables",
                (_map(row).get("env_key") for row in providers.values()), _ENV_NAME)
    mcp_servers = _map(data.get("mcp_servers"))
    items.names("mcp_servers", "Configured MCP servers", mcp_servers)


def _hermes(data: dict, path: Path, items: _Items) -> None:
    items.token("profile", "Active profile", hermes._profile_name(path.parent))
    model = data.get("model")
    items.token("model", "Model", _map(model).get("default") if isinstance(model, dict) else model)
    items.token("provider", "Provider", _map(model).get("provider") or data.get("provider"))
    toolsets = data.get("toolsets")
    enabled = toolsets if isinstance(toolsets, list) else (key for key, value in _map(toolsets).items() if value is True)
    items.names("toolsets", "Enabled toolsets", enabled)


def _permission_summary(value: object) -> str:
    if value in _PERMISSION_ACTIONS:
        return value
    parts = []
    for key, rule in _map(value).items():
        name = _short(key) if key != "*" else "*"
        if not name:
            continue
        if rule in _PERMISSION_ACTIONS:
            parts.append(f"{name}: {rule}")
        elif isinstance(rule, dict):
            actions = [f"{count} {action}" for action in _PERMISSION_ACTIONS
                       if (count := sum(v == action for v in rule.values()))]
            if actions:
                parts.append(f"{name}: {' / '.join(actions)}")
    return _list_text(sorted(parts))


def _opencode_model(value: object) -> object:
    """`제공자/모델`. 2.x 는 강도를 붙이거나(`제공자/모델#high`) 객체(`{providerID, model}`)로도 적는다."""
    if isinstance(value, dict):
        parts = value.get("providerID"), value.get("model")
        return "/".join(parts) if all(isinstance(part, str) for part in parts) else None
    return value.partition("#")[0] if isinstance(value, str) else None


def _opencode_rules(rules: list) -> dict:
    """2.x 의 규칙 목록(`{action, resource, effect}`)을 1.x 의 꼴(이름 → 행동, 또는 이름 → {무늬: 행동})로."""
    held: dict[str, dict[str, object]] = {}
    for row in map(_map, rules):
        if isinstance(row.get("action"), str):
            held.setdefault(row["action"], {})[str(row.get("resource"))] = row.get("effect")
    return {name: rows["*"] if set(rows) == {"*"} else rows for name, rows in held.items()}


def _opencode(data: dict, path: Path, items: _Items) -> None:
    """1.x 의 열쇠(`agent` · `permission` · `small_model`)와 2.x 의 열쇠(`agents` · `permissions` · `agents.title.model`). 2.x 는 한 파일에 섞여 있으면 2.x 의 것을 쓴다
    (공식 문서의 Migrate from V1, 2026-12-27)."""
    agents = _map(data.get("agents"))
    items.token("model", "Model", _opencode_model(data.get("model")))
    items.token("small_model", "Small model", _opencode_model(_map(agents.get("title")).get("model") or data.get("small_model")))
    items.names("agent", "Agents", agents or _map(data.get("agent")))
    rules = data.get("permissions")
    items.add("permission", "Permissions", _permission_summary(_opencode_rules(rules) if isinstance(rules, list) else data.get("permission")))
    instructions = data.get("instructions")
    if isinstance(instructions, list):
        items.add("instructions", "Instruction files or patterns", str(sum(isinstance(v, str) for v in instructions)))


def _pi(data: dict, path: Path, items: _Items) -> None:
    items.token("defaultProvider", "Default provider", data.get("defaultProvider"))
    items.token("defaultModel", "Default model", data.get("defaultModel"))
    items.token("thinkingLevel", "Thinking level", data.get("defaultThinkingLevel") or data.get("thinkingLevel") or data.get("thinking"))


def _prime_agent(data: dict, path: Path, items: _Items) -> None:
    items.token("defaultProvider", "Default provider", data.get("defaultProvider"))
    items.token("defaultModel", "Default model", data.get("defaultModel"))
    items.token("model", "Model", data.get("model"))


def _gemini(data: dict, path: Path, items: _Items) -> None:
    model = data.get("model")
    items.token("model", "Model", _map(model).get("name") if isinstance(model, dict) else model)
    items.token("security.auth.selectedType", "Authentication type",
                _map(_map(data.get("security")).get("auth")).get("selectedType"))
    files = _map(data.get("context")).get("fileName")
    items.names("context.fileName", "Context files", files if isinstance(files, list) else [files], _LABEL)


def _droid(data: dict, path: Path, items: _Items) -> None:
    items.token("model", "Model", data.get("model"))
    items.token("autonomy", "Autonomy", data.get("autonomy") or data.get("autonomyLevel"))


def _model(data: dict, path: Path, items: _Items) -> None:
    items.token("model", "Model", data.get("model"))


def _grok(data: dict, path: Path, items: _Items) -> None:
    """공식 `config.toml`(https://docs.grok.com/build/settings/reference, 2026-12-25). 1.x 와 2.x 가 같은 파일을 읽는다(D862)."""
    models = _map(data.get("models"))
    items.token("models.default", "Default model", models.get("default"))
    items.token("models.default_reasoning_effort", "Reasoning effort", models.get("default_reasoning_effort"))
    items.token("ui.permission_mode", "Permission mode", _map(data.get("ui")).get("permission_mode"))
    permission = _map(data.get("permission"))
    if permission:
        # 규칙은 두 꼴로 적힌다: `allow = ["Bash(git *)"]` 과 `rules = [{ action = "allow", tool = "bash" }]`
        rows = rules if isinstance(rules := permission.get("rules"), list) else []
        items.add("permission.rules", "Permission rules", _counts({
            action: [*(plain if isinstance(plain := permission.get(action), list) else []),
                     *(row for row in rows if _map(row).get("action") == action)]
            for action in _PERMISSION_ACTIONS}, _PERMISSION_ACTIONS))
    items.names("mcp_servers", "Configured MCP servers", _map(data.get("mcp_servers")))


def _kimi(data: dict, path: Path, items: _Items) -> None:
    items.token("default_model", "Default model", data.get("default_model") or data.get("model"))


def _cursor(data: dict, path: Path, items: _Items) -> None:
    _model(data, path, items)
    permissions = _map(data.get("permissions"))
    if permissions:
        items.add("permissions", "Permission rules", _counts(permissions, ("allow", "deny")))


def _agy(data: dict, path: Path, items: _Items) -> None:
    _model(data, path, items)
    plugins = _map(data.get("plugins"))
    enabled = [name for name, row in plugins.items() if _map(row).get("enabled") is not False]
    items.names("plugins", "Enabled plugins", enabled)


@dataclass(frozen=True)
class _Harness:
    path: Callable[[Ctx], Path]
    summarize: Callable[[dict, Path, _Items], None]
    format: str = "JSON"
    alternates: tuple[str, ...] = ()


_CURSOR = _Harness(lambda ctx: ctx.home / ".cursor" / "cli-config.json", _cursor)
HARNESSES = {
    "claude": _Harness(claude.settings_file, _claude),
    "codex": _Harness(codex.config_file, _codex, "TOML"),
    "hermes": _Harness(_hermes_path, _hermes, "YAML"),
    "opencode": _Harness(lambda ctx: opencode._global_dir(ctx) / "opencode.json", _opencode, "JSONC",
                         alternates=("opencode.jsonc", "config.json")),
    "pi": _Harness(lambda ctx: pi._dir(ctx) / "settings.json", _pi),
    "prime-agent": _Harness(lambda ctx: prime_agent._dir(ctx) / "settings.json", _prime_agent),
    "gemini": _Harness(gemini.settings_file, _gemini),
    "droid": _Harness(droid._settings_file, _droid),
    "grok": _Harness(grok.config_file, _grok, "TOML"),
    "kimi": _Harness(lambda ctx: kimi._home(ctx) / "config.toml", _kimi, "TOML"),
    "cursor": _CURSOR,
    "cursor-agent": _CURSOR,
    "agy": _Harness(lambda ctx: agy._config_dir(ctx) / "config.json", _agy),
}
_PARSE = {"JSON": json.loads, "JSONC": opencode_cli.parse_settings, "TOML": tomllib.loads, "YAML": _yaml}


#: 특화 에이전트의 요약에서 빼는 줄 - 기반 계정의 도구(MCP 서버 · 플러그인 · 도구 묶음)다. 특화 에이전트는 그것을 물려받지 않고 빈 채로 시작한다
#: (`harness_inventory.SPECIALIZED`). 모델 · 권한 같은 계정의 사실은 그 에이전트가 도는 계정의 것이라 남긴다
_ACCOUNT_TOOLS = frozenset({"deniedMcpServers", "enabledPlugins", "mcp_servers", "plugins", "toolsets"})


def _unsupported(doc: dict, family: str | None) -> str | None:
    if (doc.get("engine") or {}).get("wsl_distro"):
        return "Nabla doesn't read settings for agents that run inside WSL."
    if family == "dsh":
        return "This agent uses a built-in profile. See Technical details for its profile."
    if doc.get("runtime") != "cli":
        return "This agent uses a model endpoint and has no CLI settings file."
    if family not in HARNESSES:
        return "Nabla doesn't have a settings summary for this CLI."
    return None


def view(agent_id: str) -> dict[str, Any]:
    """로스터에 등록된 에이전트의 읽기 전용 설정 요약. 등록이 없으면 KeyError."""
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    family = harness_inventory.family_of(doc)
    _, inherited = harness_inventory.resolved_account_doc(doc)
    note = _unsupported(doc, family)
    items = _Items()
    body = dict(agent_id=agent_id, name=doc.get("name"), family=family, supported=note is None,
                source=None, exists=None, items=items.rows, note=note, error=None, inherited_from=inherited)
    if note is not None:
        return body

    harness = HARNESSES[family]
    try:
        ctx = harness_inventory._ctx(doc, family, Path.home())
    except (ValueError, OSError) as exc:
        if exc.args == (accounts.NETWORK_PATH,):
            body["note"] = NETWORK
        else:
            body["error"] = "Nabla couldn't determine this agent's settings location."
        return body

    try:
        path = harness.path(ctx)
        for candidate in (path, *(path.with_name(name) for name in harness.alternates)):
            body["source"] = _shown(candidate, ctx.home)
            info = _file_info(candidate)
            if info is None:
                continue
            body["exists"] = True
            data = _PARSE[harness.format](_read_text(candidate, info))
            if not isinstance(data, dict):
                raise _Unreadable(_NO_SETTINGS)
            harness.summarize(data, candidate, items)
            if harness_inventory.is_specialized(doc):
                items.rows[:] = [row for row in items.rows if row["key"] not in _ACCOUNT_TOOLS]
            break
        else:
            body.update(source=_shown(path, ctx.home), exists=False, note="No user settings file found.")
    except _Skipped as exc:
        body.update(exists=None, note=api_errors.known_detail(exc, NETWORK, _LINK, _NOT_REGULAR, _CHANGED, fallback="Nabla skipped this settings file."))
    except _Unreadable as exc:
        body["error"] = api_errors.known_detail(exc, _TOO_LARGE, _ALIASES, _NO_SETTINGS, fallback="Nabla couldn't read this settings file.")
    except InventoryError:
        body["error"] = "Nabla couldn't determine this agent's settings location."
    except OSError:
        body["error"] = "Nabla couldn't read this settings file."
    except (ValueError, yaml.YAMLError, RecursionError, OverflowError):
        body["error"] = f"This settings file is not valid {harness.format}."
    return body
