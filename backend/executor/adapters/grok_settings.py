"""격리한 Grok 에 무엇을 넘기는가(D862) - 환경변수와 설정 파일의 규칙. 파일을 읽고 쓰는 일은 `isolation` 이 한다.

규칙은 둘이다. **남길 것을 적고 나머지는 버린다.** 그리고 **사람이 걸어 둔 제한은 버리지 않는다** - 옮기지 못하면 `Unreadable` 을 올리고 그 노드는 시작하지 않는다.
제한이 조용히 사라진 채 도는 것이 가장 나쁘다. 이름과 뜻은 CLI 에 함께 오는 설명서(`26-config-reference`, 1.0.116 과 2.0.25 가 같다)에서 읽었고,
2026-12-25 에 세 판(1.0.13 · 1.0.116 · 2.0.25)과 가짜 모델로 쟀다.
"""
from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from datetime import date, time
from pathlib import Path
from typing import Any


class Unreadable(OSError):
    """사람의 Grok 설정을 격리 홈으로 다 옮기지 못했다 - 그대로 시작하면 그 안의 제한이 사라지므로 노드를 시작하지 않는다."""


class _Unknown(ValueError):
    """뜻을 모르는 꼴 - 제한일 수 있어 버리지 못한다."""


# ── 환경변수 ────────────────────────────────────────────────────────────
# Grok 과 옛 Cursor CLI 의 이름은 설정 파일보다 앞선다. 사람의 셸에 `GROK_FOLDER_TRUST=0` 하나만 있어도 격리한 노드가 작업 폴더의 허락 규칙과 MCP 와 훅을 그대로 읽었다
# (세 판 모두). 그래서 아는 이름만 남긴다 - 모르는 이름은 버린다.
_OURS = ("GROK_", "CURSOR_", "AGENT_HOST_")
#: 그대로 넘긴다 - 로그인, 서버 주소, 인증서, 샌드박스, 판의 범위처럼 이 PC 와 그 회사에 딸린 것
_ENV_KEEP = frozenset("""
    GROK_AUTH GROK_AUTH_PATH GROK_AUTH_PROVIDER_COMMAND GROK_AUTH_PROVIDER_LABEL GROK_AUTH_TOKEN_TTL GROK_AUTH_EARLY_INVALIDATION_SECS
    GROK_OIDC_ISSUER GROK_OIDC_CLIENT_ID GROK_OIDC_SCOPES GROK_OIDC_AUDIENCE
    GROK_OAUTH2_ISSUER GROK_OAUTH2_CLIENT_ID GROK_OAUTH2_PRINCIPAL_ID GROK_OAUTH2_PRINCIPAL_TYPE GROK_OAUTH2_REFERRER GROK_OAUTH2_SCOPES
    GROK_DEPLOYMENT_KEY GROK_FORCE_LOGIN_TEAM_ID GROK_MANAGED_CONFIG_URL CURSOR_TOKEN_COMMAND CURSOR_REFRESH_TOKEN
    GROK_MODELS_BASE_URL GROK_MODELS_LIST_URL GROK_XAI_API_BASE_URL GROK_CLI_CHAT_PROXY_BASE_URL GROK_CLI_BASE_URL
    GROK_EXTRA_CA_BUNDLE GROK_WEB_FETCH_PROXY GROK_HTTP_COMPATIBILITY GROK_POOL_IDLE_TIMEOUT_SECS GROK_CONNECT_TIMEOUT_SECS GROK_MCP_STARTUP_TIMEOUT_SECS
    GROK_SANDBOX GROK_MINIMUM_VERSION GROK_MAXIMUM_VERSION GROK_REQUIRED_MINIMUM_VERSION GROK_REQUIRED_MAXIMUM_VERSION GROK_DISABLE_AUTOUPDATER
""".split())
#: 켠 값만 넘긴다 - 켜면 좁아진다
_ENV_KEEP_ON = frozenset("""
    GROK_RESPECT_GITIGNORE GROK_DISABLE_API_KEY_AUTH GROK_DISABLE_WEB_FETCH GROK_DISABLE_ZDR_INCOMPATIBLE_TOOLS GROK_MANAGED_CONFIG_FAIL_CLOSED
""".split())
#: 끈 값만 넘긴다 - 끄면 좁아진다
_ENV_KEEP_OFF = frozenset("""
    GROK_SUBAGENTS GROK_WORKFLOWS GROK_GOAL GROK_WRITE_FILE GROK_WEB_FETCH GROK_BACKEND_SEARCH GROK_REMOTE_FETCH GROK_IMAGE_GEN GROK_VIDEO_GEN
    GROK_RELAY_SYNC_ENABLED GROK_TELEMETRY_ENABLED GROK_TELEMETRY_TRACE_UPLOAD GROK_TELEMETRY_MIXPANEL_ENABLED GROK_TRACE_UPLOAD GROK_EXTERNAL_OTEL
    GROK_FEEDBACK_ENABLED GROK_ERROR_REPORTING
""".split())
_OFF_WORDS = frozenset({"0", "false", "off", "no"})
#: 격리한 노드에서 늘 끄는 것 - 앞선 노드가 남긴 메모리(ACP 에는 `--no-memory` 를 줄 자리가 없다)와, 계정에 붙은 원격 MCP
ISOLATED_ENV = {"GROK_MEMORY": "0", "GROK_MANAGED_MCPS_ENABLED": "0", "GROK_MANAGED_MCP_GATEWAY_TOOLS_ENABLED": "0"}


def unwanted_env(env: Mapping[str, str]) -> list[str]:
    """격리한 노드가 물려받지 않는 이름들."""
    out = []
    for name, value in env.items():
        key, word = name.upper(), str(value).strip().lower()
        if not key.startswith(_OURS) or key in _ENV_KEEP:
            continue
        if (key in _ENV_KEEP_OFF and word in _OFF_WORDS) or (key in _ENV_KEEP_ON and word and word not in _OFF_WORDS):
            continue
        out.append(name)
    return out


# ── 설정 파일 ───────────────────────────────────────────────────────────
#: 통째로 옮기는 표와 키 - 로그인, 모델과 그 서버, 판, 도구의 상한, 무엇을 끄기만 하는 것
_WHOLE = frozenset("""
    auth grok_com_config auth_provider endpoints model_providers model models network cli diagnostics tools toolset telemetry workflows goal harness
    disable_web_search disabled_mcp_servers disabled_mcp_tools shell_environment_policy
""".split())
#: 그 표에서도 빼는 칸 - 시작할 때 명령을 돌리는 것과, 이 PC 의 서버로 나가는 길을 여는 것
_NEVER = {("telemetry",): ("otel_headers_helper",), ("toolset", "web_fetch"): ("allow_local",)}
#: 적은 칸만 옮기는 표. 뺀 것: `auto_allow_bash` 는 묻지 않고 명령을 돌리고, `[subagents] models` 는 자식을 다른 모델로 돌린다
_PARTS = {"sandbox": ("profile", "profiles"), "subagents": ("enabled", "toggle", "max_concurrent", "max_depth", "limit_behavior")}
#: `[features]` 는 끈 값을 옮긴다. 다만 이것들은 끄면 넓어진다
_FEATURES_LOOSER_OFF = frozenset({"support_permission", "managed_config", "auto_review_protected_paths"})
#: `[features]` 에서 켠 값도 옮기는 것
_FEATURES_ANY = frozenset({"web_fetch", "telemetry", "proc_protection", "image_gen_model_override", "image_edit_model_override"})
#: 회사의 정책 파일에만 있고 좁히기만 하는 키
_POLICY = frozenset({"fail_closed", "allow_managed_hooks_only"})
#: `[[version_overrides]]` 의 고르는 말. 다른 이름은 CLI 가 무시하고 늘 덮는다(세 판 모두) - 그래서 옮기지 않는다
_OVERRIDE_RANGE = ("minimum_version", "maximum_version")


def _table(name: str, value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _Unknown(f"{name} is not a table")
    return value


def _permission(table: dict[str, Any]) -> dict[str, Any]:
    """막거나 묻게 하는 규칙만. 허락하는 규칙은 노드의 권한 단보다 앞선다 - 사람의 `allow = ["Edit", "Bash"]` 하나로 plan 이 파일을 쓰고 명령을 돌렸다.
    규칙의 속은 읽지 않고 그대로 옮긴다 - 뜻을 정하는 것은 Grok 이다. 뜻을 모르는 동작이나 키는 제한일 수 있어 멈춘다."""
    kept: dict[str, Any] = {}
    for key, value in table.items():
        if key in ("deny", "ask"):
            kept[key] = value
        elif key == "rules":
            if not isinstance(value, list) or not all(isinstance(rule, dict) for rule in value):
                raise _Unknown("[permission] rules is not a list of tables")
            actions = [str(rule.get("action") or "").strip().lower() for rule in value]
            if unknown := [action for action in actions if action not in ("allow", "ask", "deny")]:
                raise _Unknown(f"[permission] rules has an unknown action: {unknown[0] or 'none'}")
            if rules := [{**rule, "action": action} for rule, action in zip(value, actions) if action != "allow"]:
                kept[key] = rules
        elif key != "allow":
            raise _Unknown(f"[permission] has an unknown key: {key}")
    return kept


def _features(table: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in table.items()
            if key in _FEATURES_ANY or (value in (False, "off") and key not in _FEATURES_LOOSER_OFF)}


def _without(path: tuple[str, ...], value: Any) -> Any:
    """`_NEVER` 의 칸을 뺀 값."""
    if not isinstance(value, dict):
        return value
    return {key: _without((*path, key), item) for key, item in value.items() if key not in _NEVER.get(path, ())}


def _reduce(data: dict[str, Any], whole: frozenset[str] = _WHOLE) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    for key, value in data.items():
        if key in whole:
            kept[key] = _without((key,), value)
            continue
        if key == "version_overrides":
            if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
                raise _Unknown("version_overrides is not a list of tables")
            patches = [({name: entry[name] for name in _OVERRIDE_RANGE if name in entry},
                        _reduce({name: item for name, item in entry.items() if name not in _OVERRIDE_RANGE}, whole)) for entry in value]
            part: Any = [{**span, **patch} for span, patch in patches if patch]
        elif key == "permission":
            part = _permission(_table(key, value))
        elif key == "features":
            part = _features(_table(key, value))
        elif key == "relay":
            part = {name: item for name, item in _table(key, value).items() if name == "enabled" and item is False}
        elif key in _PARTS:
            part = {name: item for name, item in _table(key, value).items() if name in _PARTS[key]}
        else:
            continue
        if part:
            kept[key] = part
    return kept


def _value(value: object) -> str:
    if isinstance(value, str):
        # JSON 의 이스케이프는 TOML 기본 문자열의 부분집합이다. 다른 것은 TOML 이 날것으로 받지 않는 DEL 하나다
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (date, time)):                     # datetime 은 date 의 하위 형이다
        return value.isoformat()
    if isinstance(value, list):
        return f"[{', '.join(map(_value, value))}]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_key(name)} = {_value(item)}" for name, item in value.items()) + " }"
    raise ValueError(f"unsupported value: {type(value).__name__}")


def _key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else _value(name)


def _lines(data: dict[str, Any], path: tuple[str, ...] = ()) -> list[str]:
    """표는 `[a.b]`, 표의 목록은 `[[a.b]]` 로 적는다 - CLI 가 이 파일에 자기 값을 고쳐 적는 표가 있다."""
    plain, tables = [], []
    for name, value in data.items():
        if isinstance(value, dict):
            tables.append(("[{}]", name, [value]))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            tables.append(("[[{}]]", name, value))
        else:
            plain.append(f"{_key(name)} = {_value(value)}")
    for head, name, bodies in tables:
        here = (*path, _key(name))
        for body in bodies:
            plain += ["", head.format(".".join(here)), *_lines(body, here)]
    return plain


def _rewrite(text: str, reduce: Callable[[dict[str, Any]], dict[str, Any]]) -> str:
    """줄인 글. 뺄 것이 없으면 받은 글 그대로다(회사의 정책 파일은 글자가 그대로여야 서명이 맞는다). 다 옮긴 것을 증명하지 못하면 `ValueError`."""
    data = tomllib.loads(text)
    kept = reduce(data)
    if kept == data:
        return text
    out = "\n".join(_lines(kept)).strip() + "\n" if kept else ""
    if tomllib.loads(out) != kept:
        raise ValueError("Nabla could not write the same settings again")
    return out


def config(text: str) -> str:
    """사람의 `config.toml` → 격리 홈에 둘 것."""
    return _rewrite(text, _reduce)


def policy(text: str) -> str:
    """회사의 `requirements.toml` · `managed_config.toml` → 격리 홈에 둘 것. 사람이 스스로 적은 파일일 수도 있어 같은 규칙으로 줄인다."""
    return _rewrite(text, lambda data: _reduce(data, _WHOLE | _POLICY))


def sandbox(text: str) -> str:
    """사람의 `sandbox.toml` → 지어 둔 샌드박스의 정의만."""
    return _rewrite(text, lambda data: {"profiles": _table("profiles", data["profiles"])} if "profiles" in data else {})


def carry(source: Path, raw: bytes, rule: Callable[[str], str]) -> bytes:
    """파일 하나의 내용을 규칙대로 줄인다. 앞머리의 BOM 은 CLI 도 받는다(세 판 모두) - 그것 때문에 제한을 잃지 않는다."""
    try:
        text = raw.decode("utf-8-sig")
        kept = rule(text)
    except ValueError as error:                             # UnicodeDecodeError · TOMLDecodeError · 우리가 모르는 꼴
        raise Unreadable(f"Grok Build was not started: Nabla can't read every limit in its {source.name} ({error}), and an isolated run has to keep them."
                         " Fix the file and try again.") from error           # 경로는 싣지 않는다 - 화면의 문(`api_errors.safe_api_detail`)이 경로가 든 글을 통째로 버린다
    return raw if kept is text else kept.encode("utf-8")


# ── 자식의 모델 ─────────────────────────────────────────────────────────
# 노드의 모델은 돈의 문(D320)이 보지만, 그 노드가 띄우는 자식은 다른 모델을 고를 수 있다 - 세 판 모두 `spawn_subagent` · `Task` · 워크플로가 다른 회사의 모델로 요청을 보냈다.
# Grok Build 의 플랜은 다른 회사의 모델을 따로 청구한다. 그래서 그 실행의 설정(`GROK_CONFIG`)에 플랜 밖의 이름을 모두 적어 목록에서 뺀다. 받는 이름만 적는 `allowed_models` 는
# 2.x 가 자식에게 묻지 않아, 막을 이름을 적는 `disabled_models` 를 쓴다. `[!…]` 를 받는 glob 이라 "이 이름들 말고 전부" 를 적을 수 있다(세 판 모두).
def _glob(text: str) -> str:
    return "".join(f"[{char}]" if char in "*?[]{}!\\" else char for char in text)


def _other_than(chars: set[str]) -> str:
    """이 글자들이 아닌 한 글자. `]` 는 맨 앞, `-` 는 맨 뒤에 두어야 글자로 읽힌다."""
    return "[!" + "".join(sorted(chars, key=lambda char: (char != "]", char == "-", char))) + "]"


def models_except(heads: Iterable[str], names: Iterable[str]) -> list[str]:
    """`heads` 로 시작하는 이름과 `names` 말고 모든 이름을 가리키는 glob 들."""
    heads, names = tuple(heads), set(names)
    out = []
    for start in sorted({word[:n] for word in (*heads, *names) for n in range(len(word) + 1)}, key=lambda word: (len(word), word)):
        if start.startswith(heads):
            continue                                        # 여기서부터는 모두 받는다
        following = {word[len(start)] for word in (*heads, *names) if len(word) > len(start) and word.startswith(start)}
        out.append(_glob(start) + (_other_than(following) if following else "?") + "*")
        if start and start not in names:
            out.append(_glob(start))
    return out


def _overlay(env: Mapping[str, str]) -> dict[str, Any]:
    """사람이 셸에 둔 덮어쓰기(상속 모드에만 있다). `GROK_CONFIG` 가 있으면 `GROK_CONFIG_PATH` 는 읽히지 않으므로 우리가 앞의 것을 쓰려면 뒤의 것을 옮겨 적어야 한다.
    읽지 못하는 것은 CLI 도 버린다(공식 설명)."""
    path = env.get("GROK_CONFIG_PATH")
    for read in (lambda: env.get("GROK_CONFIG") or "", lambda: Path(path).read_text(encoding="utf-8-sig") if path else ""):
        try:
            text = read()
            data = json.loads(text) if text.lstrip().startswith("{") else tomllib.loads(text)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data:
            return data
    return {}


def _own_disabled(table: Mapping[str, Any]) -> list[str]:
    listed = table.get("disabled_models")
    return [name for name in listed if isinstance(name, str)] if isinstance(listed, list) else []


#: CLI 가 제목 · 검색 · 그림 설명에 따로 부르는 모델의 설정 이름과 환경변수. 목록에서 빼도 적힌 이름 그대로 부른다(1.0.13 · 1.0.116). 빈 글은 정하지 않은 것과 같다(같은 실측)
_HELPER_MODELS = {"session_summary": "GROK_SESSION_SUMMARY_MODEL", "prompt_suggestion": "GROK_PROMPT_SUGGESTIONS_MODEL",
                  "web_search": "GROK_WEB_SEARCH_MODEL", "image_description": "GROK_IMAGE_DESCRIPTION_MODEL"}


def read_config(home: Path) -> dict[str, Any]:
    """그 홈의 `config.toml`. 없거나 못 읽으면 빈 표."""
    try:
        return tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def default_model(env: Mapping[str, str], home: Path) -> str | None:
    """`-m` 없이 부른 실행이 쓰는 모델의 이름 - 사람이 셸이나 설정에 정해 둔 것. 정한 것이 없으면 None(그 계정의 기본이다)."""
    table = read_config(home).get("models")
    return (env.get("GROK_DEFAULT_MODEL") or (table.get("default") if isinstance(table, dict) else None)) or None


def custom_model(home: Path, name: str | None) -> dict[str, Any]:
    """사람이 `[model.<이름>]` 으로 지은 모델. 없으면 빈 표. `model` 은 서버에 보내는 진짜 이름이고, `base_url` 이 있으면 xAI 가 아니라 그 서버가 청구한다."""
    table = read_config(home).get("model")
    found = table.get(name) if isinstance(table, dict) and name else None
    return found if isinstance(found, dict) else {}


def billed_model(env: Mapping[str, str], home: Path, name: str | None = None) -> str | None:
    """`name`(없으면 사람의 기본)으로 도는 실행을 Grok 이 무슨 이름으로 청구하는가. 정한 것이 없거나 사람이 자기 서버를 적어 둔 모델이면 None 이다 - 그 값은 그 서버와 사람 사이의 일이라
    여기서 말할 수 없다."""
    name, endpoints = name or default_model(env, home), read_config(home).get("endpoints")
    own = custom_model(home, name)
    if own.get("base_url") or own.get("model_provider") or env.get("GROK_MODELS_BASE_URL") or (isinstance(endpoints, dict) and endpoints.get("models_base_url")):
        return None
    return own.get("model") or name


def fence_models(env: MutableMapping[str, str], home: Path, *, heads: Iterable[str], names: Iterable[str], model: str | None) -> None:
    """이 실행과 그 자식이 `heads` 로 시작하는 모델 · `names` · 이 실행의 모델만 쓰게 한다. 이 실행의 모델은 노드가 고른 `model` 이고, 고르지 않았으면 사람의 기본이다 - 어느 쪽이든 돈의
    문이 이미 본 것이다(`spend_gate.effective_model`). 사람이 지은 이름이면 서버에 보내는 이름도 함께 둔다 - CLI 는 둘 다 맞대 본다(2026-12-25 실측).
    사람이 스스로 막아 둔 모델은 그대로 막힌다(목록은 덮어쓰면 갈아 끼워진다)."""
    model = model or default_model(env, home)
    names = {*names, *(name for name in (model, custom_model(home, model).get("model")) if isinstance(name, str) and name)}
    heads, overlay, config = tuple(heads), _overlay(env), read_config(home).get("models")
    config = config if isinstance(config, dict) else {}
    table = {**overlay["models"]} if isinstance(overlay.get("models"), dict) else {}
    table["disabled_models"] = [*_own_disabled(table if "disabled_models" in table else config), *models_except(heads, names)]
    for pin, variable in _HELPER_MODELS.items():
        for value in (env.get(variable), table.get(pin, config.get(pin))):
            if value and not (str(value).startswith(heads) or value in names):
                env.pop(variable, None)
                table[pin] = ""
    env["GROK_CONFIG"] = json.dumps({**overlay, "models": table}, ensure_ascii=False, default=str)
