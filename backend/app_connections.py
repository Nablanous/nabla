"""에이전트별 Apps 기록의 쓰기 문: 비밀 없는 정본·CAS·백업·권한 판정.

실행 설정은 이 모듈에서 만들지 않는다. 하네스와 registry/mcp.json은 읽기만 한다.
키링·OAuth는 MK2 계약을 지연 호출하므로 모듈 import가 자격 저장소를 열지 않는다.
"""
from __future__ import annotations

import copy
import asyncio
import contextvars
import importlib
import inspect
import json
import logging
import re
import shutil
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from backend import app_delivery, atomic_io, audit, filelock, roster, safepath, storage
from backend.executor import adapters
from backend.repository_bundle_store import BundleError, _no_secrets

HISTORY_KEEP = 20
_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
_DOWNLOADERS = {"npx", "uvx", "docker", "npm", "pip", "uv"}
#: 카탈로그의 npx 인자에서 걷어 내는 설치 스위치 — 시험은 그 자리에 `--no --offline` 을 둔다
_NPX_SWITCHES = {"--no", "--offline", "-y", "--yes", "--no-install"}
_IN_APP_TEST: contextvars.ContextVar[bool] = contextvars.ContextVar("apps_test_request", default=False)
#: 자격이 남은 채 꺼진, 승인보다 넓은 연결을 승인이 켜지 않을 때의 문장(`attach`)
BROADER_OFF = "This agent has this app turned off with more access than this request. Change it in Apps or deny the request"
#: 범위를 바꾸는 PATCH 가 앞 범위의 자격을 키링에서 지우지 못했을 때의 문장(`patch`) — 기록도 바꾸지 않았다
SIGN_OUT_FAILED = "Secure storage could not remove this app's sign-in. Try again"
#: 제공자 쪽 철회가 되지 않았을 때 화면이 보이는 경고(`close` · `patch`)
REVOKE_TOO = "Revoke access at the provider too"
#: 제공자가 내준 범위를 현재 연결 범위 안이라고 확인할 수 없을 때의 확정 거절
GRANT_OUTSIDE = "The app granted access outside this connection's scopes. Sign in again"


class _HideAppTestRequests(logging.Filter):
    """httpx 는 응답마다 `HTTP Request: POST <주소> …` 를 INFO 로, httpcore 는 응답 머리(옮겨 갈 주소 포함)를 DEBUG 로 남긴다.
    Custom 앱 주소의 경로 · 질의에는 열쇠가 실릴 수 있으므로 연결 시험이 도는 동안의 줄은 버린다. 이 모듈이 시험하는 동안만 켜지는
    문맥 표지로 고른다(`pa_wake_http` 와 같은 꼴) — 다른 요청의 줄은 그대로다."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not _IN_APP_TEST.get()


# 거르개는 그 이름의 로거에 직접 쓴 줄에만 걸린다 — httpcore 는 하위 로거마다 건다
_HIDE_APP_TEST = _HideAppTestRequests()
for _logger in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy", "httpcore.socks"):
    logging.getLogger(_logger).addFilter(_HIDE_APP_TEST)


class AppError(ValueError):
    """응답에 비밀을 되비추지 않는 오류."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class RequestClosed(AppError):
    """확정하려던 로그인의 요청이 그 사이 닫혔다(사람의 Deny 따위) — `commit_secret` 은 키링에 아무것도 쓰지 않았다."""


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value) or safepath.reserved_device_name(value):
        raise AppError("Invalid app or agent id")
    return value


def _path(*parts: str) -> Path:
    base = storage.root()
    for part in ("config", "apps", *parts):
        candidate = safepath.child(base, part)
        if candidate is None or candidate.is_symlink() or (candidate.exists() and
                getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400):
            raise AppError("The Apps folder cannot contain links")
        base = candidate
    return base


def _record_path(agent: str) -> Path:
    return _path("agents", _id(agent) + ".json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe(value: Any) -> None:
    try:
        _no_secrets(value)
    except BundleError:
        raise AppError("App records cannot contain credentials") from None


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError
        _safe(doc)
        return doc
    except (OSError, ValueError):
        raise AppError("The Apps record cannot be read safely", 409) from None


def has_record(agent: str) -> bool:
    """그 id 의 Apps 기록(`config/apps/agents/<id>.json`)이 있는가. 에이전트를 지워도 기록은 남는다 - 같은 id 로 새로 만든 에이전트가 앞선 에이전트의 앱 연결을
    물려받지 않게 만드는 길이 그 id 를 쓰지 않는다(`agent_specs._taken`). 꼴이 틀린 id · 링크가 든 Apps 폴더는 `AppError`."""
    return _record_path(agent).exists()


def read(agent: str) -> dict:
    """비밀 없는 저장본. 읽기만으로 폴더나 키링 항목을 만들지 않는다."""
    path = _record_path(agent)
    if not path.exists():
        return {"schema": 1, "agent_id": agent, "record_id": uuid.uuid4().hex,
                "revision": 0, "generations": {}, "connections": []}
    doc = _read_json(path)
    if (doc.get("schema") != 1 or doc.get("agent_id") != agent or
            type(doc.get("revision")) is not int or doc["revision"] < 0 or
            not isinstance(doc.get("connections"), list)):
        raise AppError("The Apps record cannot be read safely", 409)
    _validate_record(doc)
    return doc


def _validate_record(doc: dict) -> None:
    """기록에 값을 놓을 칸을 열지 않는다. Custom 서버 칸은 요약만 받는다."""
    allowed = {"schema", "agent_id", "record_id", "revision", "generations", "connections"}
    connection_keys = {"app", "source", "name", "enabled", "scopes", "state", "credential", "secret_ref", "added_at", "added_by", "server"}
    valid = (set(doc) == allowed and doc.get("schema") == 1 and
             isinstance(doc.get("agent_id"), str) and bool(_ID.fullmatch(doc["agent_id"])) and
             type(doc.get("revision")) is int and doc["revision"] >= 0 and
             isinstance(doc.get("connections"), list) and isinstance(doc.get("record_id"), str) and
             bool(re.fullmatch(r"[a-f0-9]{32}", doc["record_id"])))
    generations = doc.get("generations")
    valid = valid and isinstance(generations, dict) and all(
        isinstance(k, str) and _ID.fullmatch(k) and type(v) is int and v >= 0 for k, v in generations.items())
    if not valid:
        raise AppError("The Apps record cannot be read safely", 409)
    seen = set()
    required = {"app", "source", "enabled", "scopes", "state", "credential", "secret_ref", "added_at", "added_by"}
    for connection in doc["connections"]:
        if (not isinstance(connection, dict) or set(connection) - connection_keys or
                not required <= set(connection) or
                not isinstance(connection.get("app"), str) or not _ID.fullmatch(connection["app"]) or
                not isinstance(connection.get("source"), str) or connection["source"] not in {"custom", "catalog"} or type(connection.get("enabled")) is not bool or
                type(connection.get("secret_ref")) is not bool or
                not isinstance(connection.get("state"), str) or connection["state"] not in {"connected", "sign_in_needed", "disconnected", "failed"} or
                not isinstance(connection.get("credential"), str) or connection["credential"] not in {"none", "bearer", "oauth_dcr", "oauth_client"} or
                connection.get("added_by") != "session" or not isinstance(connection.get("added_at"), str) or
                not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", connection["added_at"]) or
                not isinstance(connection.get("scopes"), list) or len(connection["scopes"]) > 100 or
                any(not isinstance(s, str) or len(s) > 200 for s in connection["scopes"]) or
                ("name" in connection and (not isinstance(connection["name"], str) or not 1 <= len(connection["name"]) <= 40))):
            raise AppError("The Apps record cannot be read safely", 409)
        if connection["app"] in seen:
            raise AppError("The Apps record cannot be read safely", 409)
        seen.add(connection["app"])
        if connection["source"] == "custom":
            server = connection.get("server")
            if not isinstance(server, dict):
                raise AppError("The Apps record cannot be read safely", 409)
            keys = ({"transport", "host", "header_count"} if server.get("transport") == "http" else
                    {"transport", "program", "arg_count", "env_count", "may_download"})
            if set(server) != keys:
                raise AppError("The Apps record cannot be read safely", 409)
            if server.get("transport") == "http":
                valid = isinstance(server["host"], str) and bool(server["host"]) and len(server["host"]) <= 253
                counts = [server["header_count"]]
            else:
                valid = (server.get("transport") == "stdio" and isinstance(server["program"], str) and
                         (server["program"] == "custom command" or bool(re.fullmatch(r"[A-Za-z0-9._-]{1,64}", server["program"]))) and
                         type(server["may_download"]) is bool)
                counts = [server["arg_count"], server["env_count"]]
            if not valid or any(type(count) is not int or count < 0 for count in counts):
                raise AppError("The Apps record cannot be read safely", 409)
        elif "server" in connection:
            raise AppError("The Apps record cannot be read safely", 409)


@contextmanager
def _editing(agent: str):
    try:
        with _secrets().lock(_id(agent), timeout=30):
            yield
    except TimeoutError:
        raise AppError("Try again", 409) from None


def generation_of(agent: str, app: str) -> int:
    """앱을 지운 뒤에도 남는 세대. 로그인 시작은 read의 record_id도 함께 쥔다."""
    return read(agent)["generations"].get(_id(app), 0)


def _advance(doc: dict, app: str) -> None:
    doc["generations"][app] = doc["generations"].get(app, 0) + 1


def _revision(doc: dict, base: Any) -> None:
    if type(base) is not int or base != doc["revision"]:
        raise AppError("Apps changed. Reload and try again", 409)


def _save(doc: dict, previous: dict) -> dict:
    """앞 판을 먼저 보존한 뒤 원자 쓰기한다. 복원도 판 번호를 되감지 않는다."""
    _safe(doc)
    _validate_record(doc)
    agent = _id(doc["agent_id"])
    path = _record_path(agent)
    history = _path("backups", agent)
    if path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        atomic_io.write_json(_path("backups", agent, f"{stamp}-r{previous['revision']}.json"), previous)
    out = {**copy.deepcopy(doc), "revision": previous["revision"] + 1}
    atomic_io.write_json(path, out)
    if history.exists():
        for old in sorted(history.glob("*.json"))[:-HISTORY_KEEP]:
            if safepath.inside(history, old) and not old.is_symlink():
                atomic_io.unlink(old)
    return out


def _agent(agent: str) -> dict:
    _id(agent)
    doc = roster.get_agent(agent)
    if doc is None:
        raise AppError("Agent not found", 404)
    return doc


#: 측정된 headless argv 가 없는 에이전트(D110 - `surface: pty` 이고 `engine.headless` 가 없다). 검증기가 headless 노드를 막고 러너는 PTY 호출에 다리를
#: 얹지 않으므로 앱이 닿을 길이 없다 - 경고가 아니라 막는다(PR #269 리뷰 c2db2a53 P2). headless 도 되는 터미널 기본 에이전트는 `TERMINAL_DEFAULT` 경고다
TERMINAL_ONLY = "Apps load only in headless runs, and this agent runs only in a terminal"
#: 터미널 전송 · 노드에 묻는 대화의 호출 - 다리는 Nabla 가 띄우는 run 의 호출에만 얹힌다. 옛 글("Apps apply to chat turns and headless runs")은 D654 · D658 이 걷은
#: Nabla 의 채팅 턴을 가리켰다(D661 1 - 엔진 Chat 의 자리는 `surfaces.chat` 이 말한다)
RUNS_ONLY = "Apps load only in runs Nabla starts, not in terminals or follow-up questions to a run"
#: 앱이 다리에 붙지 못하는 까닭(D661 1 · 5) - `surfaces` 가 Runs · Chat 마다 싣는다. 다리의 판정(`app_server` 의 `_entry` · `_bind` · `plan_attach`)을 기록과 카탈로그만
#: 읽어 미리 말하는 것이다(키링 · 앱 서버를 부르지 않는다) - 토큰의 실제 부여 범위 · 설치 여부는 다리가 그때 잰다
NEEDS_SETTING = "Needs a project setting Nabla cannot store yet"
READ_ONLY_APP = "This app has no read-only mode, and access here is read-only"
READ_ONLY_SCOPES = "This connection's scopes go past read-only access, and access here is read-only"
UNAVAILABLE_APP = "This app is not available"
#: 다리가 그 호출의 작업 폴더로 채우는 카탈로그 자리표시(`app_server.WORKSPACE_PLACEHOLDER`, 연결 시험은 빈 실행 폴더로 채운다). 이 밖의 자리표시(Supabase 의
#: `project_ref`)는 연결 기록에 그 값을 둘 칸이 없어 아무도 채우지 못한다(D661 5)
BRIDGE_FILLED = frozenset({"workspace"})
_SETTING = re.compile(r"\{([a-z_]+)\}")


def _model_row(doc: dict) -> dict:
    """에이전트가 가리키는 모델 행의 선언. `roster.model_entry` 를 쓰지 않는다 - 그 길(`storage.list_models`)은 가용성을 재며 CLI 인증 확인을 띄워
    Apps 화면이 그동안 `Loading apps` 에 머문다(16 에이전트 39초, 2026-11-02 실측). 여기서 보는 칸(명령 · 어댑터 · 하네스)은 가용성과 상관없다."""
    model_id = (doc.get("engine") or {}).get("model_id")
    return next((row for row in storage.read_model_rows() if row.get("id") == model_id), {}) if model_id else {}


def _runner(doc: dict) -> tuple[dict, Optional[str], str]:
    """에이전트 문서의 (모델 엔트리, 어댑터 경로, 하네스 행 id 또는 명령의 파일 이름). 카탈로그에 조인되지 않은 등록은 명령 원문이 오므로
    `app_delivery.command_name` 으로 경로 · 실행 확장자를 뗀다 - 절대 경로가 막힌 러너를 비껴가지 못하게."""
    entry = _model_row(doc)
    row = roster.harness_row(doc, entry) or {}
    return entry, adapters.adapter_target(entry), app_delivery.command_name(row.get("id") or entry.get("command") or "")


def _terminal_only(doc: dict) -> bool:
    """검증기(`schema/validator.py` 의 D110 분기)와 같은 판정 - `surface: pty` 이고 측정된 headless argv 가 없다."""
    return doc.get("surface") == "pty" and not (doc.get("engine") or {}).get("headless")


def reachable(agent: dict | str, *, transport: str = "headless", surface: str = "chat") -> dict:
    """모델 호출 없이 판정한다 - 에이전트가 Nabla 안에서 도는가 · 전송로 · 그 러너가 앱 다리를 호출마다 받는가(`app_delivery`, D513).

    D195 의 프로필 행렬(MCP 칸의 판별 실측)은 더 보지 않는다 - 그 칸은 잰 적이 없어 모든 에이전트를 막았다. 러너마다의 수단과 실측은
    `app_delivery.RUNNERS` 한 곳이고 `delivery` 가 그 줄을 화면에 내보낸다(표에 없으면 None)."""
    doc = _agent(agent) if isinstance(agent, str) else agent
    engine = doc.get("engine") or {}
    reason = None
    if doc.get("agent_type") == "personal" or doc.get("runtime") == "external":
        reason = "This agent runs outside Nabla"
    elif engine.get("wsl_distro"):
        reason = "Not available for agents running in WSL yet"
    elif _terminal_only(doc):
        reason = TERMINAL_ONLY
    elif transport != "headless" or surface in {"node_chat", "terminal"}:
        reason = RUNS_ONLY
    entry, target, harness = _runner(doc)
    if reason is None and (harness == "antigravity" or app_delivery.command_name(entry.get("command")) == "agy"):
        reason = "Antigravity's terms don't allow apps to drive it on a consumer plan"
    delivery = app_delivery.verdict(entry, target, harness)
    if reason is None and not delivery["reachable"]:
        reason = delivery["reason"]
    warnings = (["Agents with shell access can read app tokens on this computer"]
                if doc.get("runtime") in {"cli", "dsh"} else [])
    if delivery["runner"] == "codex" and roster.default_harness_mode(doc) == "inherit":
        warnings.append("Your Codex MCP servers stay on")
    if entry.get("adapter") == "acp" and roster.is_hermes_command(entry.get("command")):
        warnings.append("Hermes runs app tools without asking")
    if reason is None and delivery["warning"]:
        warnings.append(delivery["warning"])
    return {"reachable": reason is None, "reason": reason, "warnings": warnings,
            "delivery": app_delivery.public(delivery["runner"])}


def _secrets():
    try:
        return importlib.import_module("backend.app_secrets")
    except ImportError:
        raise AppError("Secure storage is not available on this computer", 503) from None


def _credential_field(connection: dict) -> str:
    return "oauth_tokens" if connection.get("credential", "").startswith("oauth_") else "bearer"


def _has(agent: str, app: str, field: str) -> bool:
    try:
        return bool(_secrets().has(agent, app, field))
    except Exception:
        return False


def _state(agent: str, connection: dict) -> dict:
    out = copy.deepcopy(connection)
    if connection.get("source") == "custom" or connection.get("credential", "none") != "none":
        fields = ["definition"] if connection.get("source") == "custom" else [_credential_field(connection)]
        if not all(_has(agent, connection["app"], f) for f in fields):
            out.update(state="sign_in_needed", secret_ref=False)
    return out


def sign_in_snapshot(agent: str, app: str) -> dict | None:
    """로그인에 쓸 연결 상태 · 범위 · 기록 정체 · 세대를 한 저장본에서 읽는다. 메타데이터는 저장하거나 화면에 내보내지 않는다."""
    _agent(agent)
    record = read(agent)
    connection = next((c for c in record["connections"] if c["app"] == app), None)
    if connection is None:
        return None
    return {**_state(agent, connection), "record_id": record["record_id"], "generation": record["generations"].get(app, 0)}


#: 기본 전송로가 터미널(PTY)이지만 headless 로도 도는 에이전트 - 앱 다리는 PTY 호출에 얹히지 않는다(러너의 `_app_mcp_prepare`). 막지는 않되 더하기 전에
#: 말한다(D513). headless 경로가 아예 없는 에이전트는 `reachable` 이 `TERMINAL_ONLY` 로 막으므로 여기까지 오지 않는다
TERMINAL_DEFAULT = "Apps load only in headless runs. This agent runs in a terminal by default"


def _runs_in_terminal(doc: dict) -> bool:
    try:
        return roster.default_transport(doc) == "pty"
    except Exception:  # noqa: BLE001 - 모르면 말하지 않는다
        return False


def catalog_index() -> dict[str, dict]:
    """다리가 붙일 수 있는 앱 id → 항목 - 한 화면 · 한 목록을 지을 때 한 번 읽어 넘긴다(`app_sources` 는 부를 때마다 파일을 다시 읽는다)."""
    from backend import app_sources

    return {row["id"]: row for row in app_sources.list_apps() if isinstance(row, dict) and isinstance(row.get("id"), str)}


def unfilled_settings(server: Any) -> list[str]:
    """카탈로그 서버 선언에서 아무도 채우지 못하는 자리표시의 이름(이름 순) - 다리가 채우는 `{workspace}`(`BRIDGE_FILLED`)는 뺀다."""
    if not isinstance(server, dict):
        return []
    return sorted(set(_SETTING.findall(json.dumps(server, ensure_ascii=False))) - BRIDGE_FILLED)


def attach_problem(connection: dict, *, read_only: bool = False, catalog: Optional[dict[str, dict]] = None) -> Optional[str]:
    """이 연결이 다리에 붙지 못하는 까닭(영어 한 줄) - 붙으면 None. `read_only` 는 그 자리의 접근이 읽기인가다(엔진 Chat 에서 상한이 plan · research 인 에이전트,
    `chat_engine_apps.chat_reach`). 연결의 범위가 읽기 하나(`["read"]`)이거나 읽기로만 붙는 앱(`reads_only`)이면 어디서든 읽기다(`app_server.plan_attach` 와 같다).
    기록과 앱의 항목만 읽는다."""
    read_only = read_only or list(connection.get("scopes") or []) == ["read"]
    if connection.get("source") == "custom":
        return READ_ONLY_APP if read_only else None                 # Custom 앱에는 읽기 방식이 없다(다리의 `_entry`)
    entry = (catalog if catalog is not None else catalog_index()).get(str(connection.get("app") or ""))
    if entry is None or entry.get("available") is False:
        return str((entry or {}).get("unavailable_reason") or "") or UNAVAILABLE_APP
    if unfilled_settings(entry.get("server")):
        return NEEDS_SETTING
    if not read_only and entry.get("reads_only") is not True:
        return None
    rule = entry.get("read_only") if isinstance(entry.get("read_only"), dict) else {}
    if rule.get("mode") not in ("variant", "tools", "scopes"):
        return READ_ONLY_APP
    if rule.get("mode") == "scopes":
        recorded, allowed = set(connection.get("scopes") or []), set(rule.get("scopes") or [])
        if not recorded or not recorded <= allowed:
            return READ_ONLY_SCOPES
    return None


def surfaces(connection: dict, verdict: dict, chat: dict, *, catalog: Optional[dict[str, dict]] = None) -> dict:
    """한 연결이 닿는 자리(D661 1) - `{runs: {reachable, reason}, chat: {reachable, reason, measured}}`. 키링 · 앱 서버를 부르지 않는다.

    `verdict` 는 Nabla 실행기의 판정(`reachable`), `chat` 은 엔진 Chat 의 판정(`chat_engine_apps.chat_reach`)이고 그 위에 그 앱이 다리에 붙는가(`attach_problem`)를
    얹는다 - 에이전트 쪽 까닭이 먼저다. Chat 은 상한이 읽기 전용인 에이전트면 읽기 자리다. 연결이 꺼졌거나 로그인 전인 것은 줄의 `state` 가 말하므로 여기서 다시
    말하지 않는다(그 앱의 길이 있는가만 말한다). `measured` 는 그 Chat 길을 실제 CLI 로 쟀는가다(D661 6 - 재기 전에는 화면이 `(not yet measured)` 를 단다)."""
    runs_reason = verdict.get("reason") if not verdict.get("reachable") else attach_problem(connection, catalog=catalog)
    chat_reason = (attach_problem(connection, read_only=chat.get("access") == "read", catalog=catalog) if chat.get("reachable")
                   else chat.get("reason"))
    return {"runs": {"reachable": runs_reason is None, "reason": runs_reason},
            "chat": {"reachable": chat_reason is None, "reason": chat_reason, "measured": bool(chat.get("measured")) and chat_reason is None}}


#: `agent_view` 가 엔진 목록을 스스로 읽는다는 표지 - None 은 "목록을 짓지 못했다" 는 값이다(`chat_engine_apps.engine_index`)
_READ_ENGINE: Any = object()


def agent_view(agent: str, *, engine: Any = _READ_ENGINE, catalog: Optional[dict[str, dict]] = None) -> dict:
    """`GET /api/apps/agents/{agent}` 의 꼴. `engine` 은 엔진 목록의 줄(`chat_engine_apps.engine_index` - 짓지 못했으면 None)이고 목록을 짓는 쪽이 한 번 읽어 넘긴다
    (넘기지 않으면 여기서 읽는다)."""
    from backend import chat_engine_apps

    doc = _agent(agent)
    record = read(agent)
    verdict = reachable(doc)
    # 화면이 읽는 자리에서만 잰다(호출마다 부르는 `reachable` 에 카탈로그 읽기를 더하지 않는다)
    if verdict["reachable"] and _runs_in_terminal(doc):
        verdict = {**verdict, "warnings": [*verdict["warnings"], TERMINAL_DEFAULT]}
    catalog = catalog_index() if catalog is None else catalog
    chat = chat_engine_apps.chat_reach(doc, chat_engine_apps.engine_index() if engine is _READ_ENGINE else engine, runs=verdict)
    return {"agent_id": agent, "name": str(doc.get("name") or agent), "revision": record["revision"],
            **verdict, "connections": [{**_state(agent, c), "surfaces": surfaces(c, verdict, chat, catalog=catalog)} for c in record["connections"]],
            # 에이전트 단의 닿는 자리(앱마다의 까닭 전) - 아직 더하지 않은 앱의 줄이 읽는다. Chat 의 전달 줄은 `delivery`(Runs 의 줄)와 짝이다(D661 1)
            "surfaces": {"runs": {"reachable": verdict["reachable"], "reason": verdict["reason"]},
                         "chat": {"reachable": chat["reachable"], "reason": chat["reason"], "measured": chat["measured"]}},
            "chat_delivery": chat["delivery"],
            "registered_mcp": list((doc.get("harness") or {}).get("mcp") or []),
            "registered_mcp_read_only": True,
            "can_restore": bool(list(_path("backups", _id(agent)).glob("*.json")))}


def list_agents() -> list[dict]:
    from backend import chat_engine_apps

    engine, catalog = chat_engine_apps.engine_index(), catalog_index()          # 엔진 목록 · 카탈로그는 에이전트마다가 아니라 한 번 읽는다
    return [agent_view(doc["id"], engine=engine, catalog=catalog) for doc in roster.list_agents()]


def _scopes(value: Any, app: dict) -> list[str]:
    scopes = app.get("default_scopes", []) if value is None else value
    if (not isinstance(scopes, list) or len(scopes) > 100 or
            any(not isinstance(s, str) or len(s) > 200 for s in scopes) or
            not set(scopes) <= set(app.get("scopes") or [])):
        raise AppError("Choose supported app scopes")
    return list(dict.fromkeys(scopes))


def _custom(app: str, body: Any) -> tuple[dict, dict]:
    if not isinstance(body, dict) or set(body) - {"name", "description", "server"}:
        raise AppError("Invalid Custom MCP definition")
    server = copy.deepcopy(body.get("server"))
    allowed = {"transport", "command", "args", "env", "url", "headers"}
    if not isinstance(server, dict) or set(server) - allowed or server.get("transport") not in {"stdio", "http"}:
        raise AppError("Choose stdio or HTTP for Custom MCP")
    for container in ("env", "headers"):
        values = server.get(container, {})
        if not isinstance(values, dict) or len(values) > 100:
            raise AppError("Invalid Custom MCP fields")
        for name, value in values.items():
            if (not isinstance(name, str) or not isinstance(value, str) or len(value) > 65536 or
                    any(c in name + value for c in "\r\n\x00")):
                raise AppError("Invalid Custom MCP fields")
            if container == "headers" and not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
                raise AppError("Invalid Custom MCP header name")
            if container == "env":
                from backend.credentials import env_name_allowed      # MCP 등록과 같은 한 판정 - 공개 코드라 MCP 꾸러미 없는 판에서도 돈다
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) or not env_name_allowed(name.upper()):
                    raise AppError("Invalid Custom MCP environment name")
    if server["transport"] == "http":
        try:
            url = urlsplit(server.get("url", ""))
            if (url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password or
                    url.fragment or
                    (url.scheme == "http" and url.hostname not in {"127.0.0.1", "::1"})):
                raise ValueError
        except (TypeError, ValueError):
            raise AppError("Use an HTTPS MCP URL without user information or a fragment") from None
        summary = {"transport": "http", "host": url.hostname, "header_count": len(server.get("headers", {}))}
        if set(server) - {"transport", "url", "headers"}:
            raise AppError("Invalid Custom MCP server")
    else:
        if (set(server) - {"transport", "command", "args", "env"} or
                not isinstance(server.get("command"), str) or not server["command"].strip() or
                any(c in server["command"] for c in "\r\n\x00") or
                not isinstance(server.get("args", []), list) or
                any(not isinstance(a, str) or "\x00" in a for a in server.get("args", []))):
            raise AppError("Invalid Custom MCP server")
        program = re.split(r"[\\/]", server["command"].strip())[-1]
        summary = {"transport": "stdio", "program": program if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", program) else "custom command",
                   "arg_count": len(server.get("args", [])), "env_count": len(server.get("env", {})),
                   "may_download": Path(program).stem.lower() in _DOWNLOADERS}
    try:
        definition = json.dumps(server, ensure_ascii=False, allow_nan=False)
        if len(definition.encode("utf-8")) > 32768:
            raise ValueError
    except (ValueError, UnicodeError):
        raise AppError("Custom MCP definition must fit in 32 KiB") from None
    public = {"id": app, "name": body.get("name", app), "description": body.get("description", ""),
              "server": summary, "scopes": [], "default_scopes": [], "available": True, "credential": "none"}
    if (not isinstance(public["name"], str) or not 1 <= len(public["name"]) <= 40 or
            not isinstance(public["description"], str) or len(public["description"]) > 2000):
        raise AppError("Invalid Custom MCP name or description")
    _safe(public)
    return public, {"definition": definition}


def _catalog(app: str) -> dict:
    from backend import app_sources
    result = app_sources.get(app)
    if result is None:
        raise AppError("App not found", 404)
    return result


def add(body: Any, *, added_by: str = "session") -> dict:
    """화면의 + Add: 검증을 모두 마친 뒤 대상별 승인 기록과 연결을 만든다."""
    if not isinstance(body, dict) or set(body) - {"app", "agents", "scopes", "custom"}:
        raise AppError("Invalid app connection")
    app_id = _id(body.get("app"))
    agents = body.get("agents")
    if not isinstance(agents, list) or not 1 <= len(agents) <= 100:
        raise AppError("Choose at least one agent")
    agents = list(dict.fromkeys(_id(a) for a in agents))
    secret_values = {}
    if body.get("custom") is not None:
        from backend import app_sources
        if app_sources.get(app_id) is not None:
            raise AppError("Choose a different Custom MCP id")
        app, secret_values = _custom(app_id, body["custom"])
    else:
        app = _catalog(app_id)
    if not app.get("available", True):
        raise AppError(str(app.get("unavailable_reason") or "This app is unavailable"), 409)
    scopes = _scopes(body.get("scopes"), app)
    for agent in agents:
        verdict = reachable(_agent(agent))
        if not verdict["reachable"]:
            raise AppError(verdict["reason"], 409)
        if secret_values or app["credential"] != "none":
            try:
                _secrets().has(agent, app_id, _credential_field(app))
            except Exception:
                raise AppError("Secure storage is not available on this computer", 503) from None
    out, requests = [], []
    with filelock.exclusive(_path("edits.lock")):
        previous = {agent: read(agent) for agent in agents}
        if any(any(c["app"] == app_id for c in d["connections"]) for d in previous.values()):
            raise AppError("This app is already added to an agent", 409)
        for agent in agents:
            with _secrets().lock(agent, timeout=30):
                doc = read(agent)
                if any(c["app"] == app_id for c in doc["connections"]):
                    raise AppError("This app is already added to an agent", 409)
                connection = {"app": app_id, "source": "custom" if body.get("custom") is not None else "catalog",
                              "enabled": True, "scopes": scopes, "credential": app["credential"],
                              "secret_ref": bool(secret_values), "added_at": _now(), "added_by": "session",
                              "state": "connected" if app["credential"] == "none" and not secret_values else "sign_in_needed"}
                if body.get("custom") is not None:
                    connection.update(server=app["server"], name=app["name"])
                request_id = "apr_" + uuid.uuid4().hex
                request = {"id": request_id, "agent_id": agent, "app": app_id, "scopes": scopes,
                           "reason": "", "origin": {"kind": "apps_tab"}, "requested_by": "session",
                           "state": "connected" if connection["state"] == "connected" else "approved",
                           "created_at": _now(), "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
                           "decided_by": added_by[:8]}
                atomic_io.write_json(_path("requests", request_id + ".json"), request)
                updated = copy.deepcopy(doc)
                updated["connections"].append(connection)
                _advance(updated, app_id)
                saved = _save(updated, doc)
                out.append(saved)
                requests.append(request)
                for kind in ("apps.request", "apps.approve", "apps.enable"):
                    audit.record(kind, "App connection added", detail={"agent_id": agent, "app": app_id}, data_root=storage.root())
    if secret_values:
        for index, agent in enumerate(agents):
            staged = out[index]
            try:
                out[index] = commit_secret(agent, app_id, "definition", secret_values["definition"],
                                           record_id=staged["record_id"], generation=staged["generations"][app_id])
            except AppError:
                raise
            except Exception:
                raise AppError("Secure storage is not available on this computer", 503) from None
            requests[index]["state"] = "connected"
            atomic_io.write_json(_path("requests", requests[index]["id"] + ".json"), requests[index])
    return {"agents": out, "requests": requests}


def _within(scopes: list, approved: list) -> bool:
    """연결의 범위가 승인한 범위 안인가 — 빈 범위는 제공자의 기본값이라(넓이를 모른다) 승인한 범위도 비었을 때만 안이다."""
    return set(scopes) <= set(approved) and (bool(scopes) or not approved)


def _granted(agent: str, app: str) -> list[str] | None:
    """키링의 OAuth 토큰이 실제로 받은 범위 — 제공자가 토큰 응답에 적은 것(없으면 로그인 때 청한 것, `app_oauth.exchange`)을 낱말로 편다.
    쉼표로 이은 꼴(Slack)도 낱말로 나눈다 — 이름에 쉼표가 든 범위였다면 나뉜 조각이 승인한 범위에 없어 넓은 쪽으로 판정된다. 토큰 칸을 읽을 수
    없으면 None 이다(부르는 쪽이 넓은 것으로 본다)."""
    info = importlib.import_module("backend.app_oauth").token_info(agent, app)
    if info is None:
        return None
    return [part for scope in info.scopes for part in scope.split(",") if part]


def _check_oauth_grant(connection: dict, value: str) -> None:
    """확정할 토큰 자체의 범위를 현재 승인 범위와 견준다. 범위를 선언한 앱은 알 수 없는 범위도 거절한다(쉼표 구분 포함)."""
    if not _catalog(connection["app"]).get("scopes"):
        return                 # 범위가 없는 앱의 읽기 전용은 호출마다의 다리가 정한다
    try:
        token = json.loads(value)
    except (TypeError, ValueError):
        token = None
    scope = token.get("scope") if isinstance(token, dict) else None
    granted = [part for word in scope.split() for part in word.split(",") if part] if isinstance(scope, str) else []
    if not granted or not _within(granted, connection["scopes"]):
        raise AppError(GRANT_OUTSIDE, 409)


def attach(agent: str, app: str, *, scopes: Any, request_id: str | None = None, session: str = "") -> tuple[dict, bool]:
    """연결 요청의 승인(MK3, PRD §3.3)이 쓰는 더하기 — 카탈로그 앱 하나를 그 에이전트에 켠다. 요청 기록은 `app_requests` 가 갖는다.

    없으면 승인한 범위(`scopes`)로 만든다. 이미 있고 그 범위가 승인한 범위 안이면 새로 만들지 않고(범위는 그대로 — 넓히는 것은 사람의 PATCH 다)
    꺼져 있으면 켠다. **승인한 범위보다 넓은 연결은 그 승인으로 다시 켜지지 않는다(§5.3):** 켜져 있고 쓸 수 있는 연결(자격이 필요 없거나, 키링에
    자격이 있고 `connected` 다)은 그대로 둔다 — 이 승인이 더 주는 것이 없다. 키링에 자격이 없는 연결(끊긴 연결 · 로그인 전)은 범위를 승인한
    범위로 좁히고 세대를 올린 뒤 켠다 — 다음 로그인이 좁은 범위로 열린다. 자격이 남았는데 쓸 수 있는 상태가 아니면(꺼졌다) 켜지 않고 거절한다
    (`BROADER_OFF`) — 켜거나 로그인을 열면 예전의 넓은 토큰 · 범위가 돌아온다. 사람이 같은 id 로 만들어 끈 Custom 앱도 거절한다 — 무엇을 할 수 있는지 모르는 앱이다.

    `request_id` 를 주면(Inbox 의 `Connect`) 그 요청의 결정과 이 바꾸기를 한 잠금 안에 둔다(`app_requests.approving` — 연결 기록 잠금 안에서 요청
    잠금을 잡는다, 리뷰 e1296d9a 의 P1). 요청이 아직 승인할 수 있을 때만 기록을 쓰고, 그 사이 Deny 가 이겼으면 아무것도 바꾸지 않은 채
    `app_requests.RequestError`(`DECIDED`)가 올라간다. 바꾼 뒤 곧바로 쓸 수 있으면(자격이 필요 없는 앱 · 키링에 자격이 있고 `connected` 인 연결)
    요청도 같은 잠금 안에서 `connected` 로 닫고, 로그인이 이어지면 `approved` 로 둔다 — 이 승인이 연결을 켰으면 그 표지(`turned_on`)와 함께.
    그 요청으로 키링의 자격을 다시 쓰게 될 때는 토큰이 실제로 받은 범위(`_granted`)도 승인한 범위 안이어야 한다 — 넓으면 기록이 좁아도 넓은
    연결로 본다(범위를 선언한 앱의 OAuth 자격만 — 범위가 없는 앱의 읽기 전용은 호출마다의 다리가 정한다).
    `(저장본, 새로 만들었나)` 를 돌려준다. 막힌 앱 · 닿지 않는 에이전트는 `add` 와 같이 거절한다."""
    app_doc = _catalog(_id(app))
    if not app_doc.get("available", True):
        raise AppError(str(app_doc.get("unavailable_reason") or "This app is unavailable"), 409)
    chosen = _scopes(scopes, app_doc)
    verdict = reachable(_agent(agent))
    if not verdict["reachable"]:
        raise AppError(verdict["reason"], 409)
    if app_doc["credential"] != "none":
        try:
            _secrets().has(agent, app, _credential_field(app_doc))
        except Exception:
            raise AppError("Secure storage is not available on this computer", 503) from None
    with _editing(agent):
        doc = read(agent)
        existing = next((c for c in doc["connections"] if c["app"] == app), None)
        credential = app_doc["credential"] if existing is None else existing.get("credential", "none")
        held, wider_token = False, False
        if existing is not None and credential != "none":
            try:   # `_has` 처럼 키링 오류를 "없다" 로 읽지 않는다 — 여기서 없다고 틀리면 넓은 토큰이 남은 연결을 켠다
                held = bool(_secrets().has(agent, app, _credential_field(existing)))
                if held and request_id is not None and credential.startswith("oauth_") and app_doc.get("scopes"):
                    wider_token = not _within(_granted(agent, app) or [], chosen)
            except Exception:
                raise AppError("Secure storage is not available on this computer", 503) from None
        broader = existing is not None and (wider_token or not _within(list(existing.get("scopes") or []), chosen))
        usable = existing is not None and existing["enabled"] and (
            credential == "none" or (held and existing.get("state") == "connected"))
        updated, turned_on = None, False
        if broader and usable:
            connected = True
        elif broader and (held or existing.get("source") == "custom"):
            raise AppError(BROADER_OFF, 409)
        elif existing is not None:
            if not existing["enabled"] or broader:
                updated = copy.deepcopy(doc)
                current = _find(updated, app)
                turned_on = not current["enabled"]
                current["enabled"] = True
                if broader:
                    current["scopes"] = chosen
                    _advance(updated, app)
            connected = credential == "none" or (not broader and held and existing.get("state") == "connected")
        else:
            updated = copy.deepcopy(doc)
            updated["connections"].append({
                "app": app, "source": "catalog", "enabled": True, "scopes": chosen, "credential": app_doc["credential"],
                "secret_ref": False, "added_at": _now(), "added_by": "session",
                "state": "connected" if app_doc["credential"] == "none" else "sign_in_needed"})
            _advance(updated, app)
            turned_on, connected = True, app_doc["credential"] == "none"
        if request_id is None:
            saved = doc if updated is None else _save(updated, doc)
        else:
            from backend import app_requests

            with app_requests.approving(request_id, session=session, connected=connected, turned_on=turned_on):
                saved = doc if updated is None else _save(updated, doc)
    if updated is not None:
        audit.record("apps.enable", "App connection approved", detail={"agent_id": agent, "app": app}, data_root=storage.root())
    return saved, existing is None


def _find(doc: dict, app: str) -> dict:
    _id(app)
    connection = next((c for c in doc["connections"] if c["app"] == app), None)
    if connection is None:
        raise AppError("App connection not found", 404)
    return connection


def commit_secret(agent: str, app: str, field: str, value: str, *, record_id: str, generation: int,
                  request_id: str | None = None) -> dict:
    """MK3·MK5의 확정 문. 시작할 때의 기록 정체·세대가 살아 있을 때만 쓴다.

    `request_id` 를 주면(사람이 승인한 요청의 로그인 · 키 넣기) 키링 쓰기와 기록 저장을 그 요청의 결정과 한 잠금 안에 둔다
    (`app_requests.committing`) — 요청이 아직 `approved` 일 때만 쓰고 같은 잠금 안에서 `connected` 로 닫는다. 그 사이 Deny 가 이겼으면 아무것도
    쓰지 않고 `RequestClosed` 다. 잠금 순서는 이 함수의 연결 기록 잠금 → 요청 잠금 하나다.
    OAuth 토큰은 같은 연결 기록 잠금 안에서 실제 부여 범위도 현재 연결 범위 안인지 확인한 뒤에만 쓴다."""
    _agent(agent)
    with _editing(agent):
        doc = read(agent)
        connection = next((c for c in doc["connections"] if c["app"] == app), None)
        if (connection is None or doc["record_id"] != record_id or type(generation) is not int or
                doc["generations"].get(app, 0) != generation):
            audit.record("apps.sign_in", "App sign-in cancelled", detail={"agent_id": agent, "app": app, "reason": "cancelled"}, data_root=storage.root())
            raise AppError("This connection was removed before sign-in finished", 409)
        expected = "definition" if connection["source"] == "custom" else _credential_field(connection)
        if field != expected:
            raise AppError("Invalid app credential field")
        if field == "oauth_tokens":
            _check_oauth_grant(connection, value)
        updated = copy.deepcopy(doc)
        current = _find(updated, app)
        if field == "definition":
            try:
                public, values = _custom(app, {"name": current["name"], "server": json.loads(value)})
            except (ValueError, TypeError):
                raise AppError("Invalid Custom MCP definition") from None
            current["server"] = public["server"]
            value = values["definition"]
        current.update(state="connected", secret_ref=True)
        _validate_record(updated)
        secrets = _secrets()
        from backend import app_requests

        try:
            with nullcontext() if request_id is None else app_requests.committing(request_id):
                previous = secrets.get(agent, app, field)
                if previous is not None and previous != value:
                    # 갈아 끼우는 값을 지우기 이력에 먼저 남긴다(R6-B 1) - 쓰지 못하면 바꾸지 않는다(닫힌 쪽)
                    _remember_replaced(secrets, agent, app, field, previous, generation)
                else:
                    # 이전 세대의 실패한 정리가 남긴 이력을 첫 새 로그인에서도 다시 지운다(R8-B P2 - 현재 세대의 이력은 남긴다)
                    _purge_stale_scrub_history(secrets, agent, app, generation)
                secrets.put(agent, app, field, value)
                try:
                    saved = _save(updated, doc)
                except BaseException:
                    if previous is None:
                        secrets.delete(agent, app, field)
                    else:
                        secrets.put(agent, app, field, previous)
                    raise
        except app_requests.RequestError as exc:
            if str(exc) == app_requests.BUSY:
                raise AppError("Try again", 409) from None
            audit.record("apps.sign_in", "App sign-in cancelled", detail={"agent_id": agent, "app": app, "reason": "cancelled"}, data_root=storage.root())
            raise RequestClosed(app_requests.DECIDED, 409) from None
        audit.record("apps.sign_in", "App sign-in completed", detail={"agent_id": agent, "app": app, "reason": "connected"}, data_root=storage.root())
        return saved


def mark_sign_in_needed(agent: str, app: str, *, record_id: str, generation: int) -> dict | None:
    """새로 고침을 제공자가 거절했다(PRD §6.2) - 상태를 `sign_in_needed` 로 바꾼다. 다리가 부른다.

    키링은 만지지 않고 세대도 올리지 않는다. 시작할 때의 기록 정체 · 세대가 살아 있고 아직 `connected` 일 때만 쓴다 - 끊기거나 지워진
    연결을 되살리지 못한다. 쓰지 않았으면 None."""
    _agent(agent)
    with _editing(agent):
        doc = read(agent)
        connection = next((c for c in doc["connections"] if c["app"] == app), None)
        if (connection is None or doc["record_id"] != record_id or type(generation) is not int or
                doc["generations"].get(app, 0) != generation or connection["state"] != "connected"):
            return None
        updated = copy.deepcopy(doc)
        _find(updated, app)["state"] = "sign_in_needed"
        return _save(updated, doc)


def patch(agent: str, app: str, body: Any) -> dict:
    """사람의 켜기 · 끄기 · 범위 바꾸기(`base_revision` 의 CAS). 범위를 바꾸면 세대를 올린다 — 로그인 중인 자격의 확정이 막힌다.

    자격이 있는 카탈로그 연결은 앞 범위로 받은 자격을 같은 잠금 안에서 키링에서 지우고(`_sign_out`) 제공자 철회는 잠금 밖에서 부른다(`close` 와
    같은 순서) — 좁힌 기록 아래 넓은 토큰이 남으면 뒤의 읽기 승인이 그 토큰을 다시 켠다(리뷰 e1296d9a 의 P1). 연결은 새 범위로 다시 로그인해야
    한다(`sign_in_needed`). 키링이 지우지 못하면 아무것도 바꾸지 않고 503 이다. 응답은 저장본이고, 자격을 지웠으면 `warning`(철회 실패 때
    `REVOKE_TOO`, 아니면 None)을 함께 싣는다."""
    if not isinstance(body, dict) or set(body) - {"enabled", "scopes", "base_revision"}:
        raise AppError("Invalid app connection update")
    _agent(agent)
    pending: list[Any] = []
    warning, signed_out, advanced = None, False, False
    try:
        with _editing(agent):
            doc = read(agent)
            _revision(doc, body.get("base_revision"))
            connection = _find(doc, app)
            if "enabled" in body:
                if type(body["enabled"]) is not bool:
                    raise AppError("enabled must be true or false")
                if body["enabled"]:
                    verdict = reachable(_agent(agent))
                    if not verdict["reachable"]:
                        raise AppError(verdict["reason"], 409)
                connection["enabled"] = body["enabled"]
            if "scopes" in body:
                definition = _catalog(app) if connection["source"] == "catalog" else {"scopes": []}
                scopes = _scopes(body["scopes"], definition)
                if scopes != connection["scopes"]:
                    before = doc["generations"].get(app, 0)
                    _advance(doc, app)
                    advanced = True
                    if connection["source"] == "catalog" and connection.get("credential", "none") != "none":
                        _, warning, signed_out = _sign_out(agent, app, connection, before, pending=pending)
                connection["scopes"] = scopes
            # 수정 전 판을 다시 읽어 백업한다. 변경 중인 사본을 백업하지 않는다.
            saved = _save(doc, read(agent))
            if advanced:
                _purge_scrub_history(agent, [app])                        # 올린 세대가 저장된 뒤에만 옛 세대의 이력을 지운다(R7-B N4)
    finally:
        # 키링에서 지우려 한 토큰은 부분 삭제나 기록 쓰기 실패에도 제공자에서 철회한다 — 지운 값이 돌아올 길은 없다(R8-B P2)
        for revoke in pending:
            if not _revoked(revoke):
                warning = REVOKE_TOO
    if signed_out:
        audit.record("apps.disconnect", "App sign-in cleared because its access changed",
                     detail={"agent_id": agent, "app": app, "reason": "scopes_changed"}, data_root=storage.root())
    kind = "apps.disable" if body.get("enabled") is False else "apps.enable"
    audit.record(kind, "App connection changed", detail={"agent_id": agent, "app": app}, data_root=storage.root())
    return {**saved, "warning": warning} if signed_out else saved


async def remove(agent: str, app: str, *, base_revision: int | None = None) -> dict:
    """먼저 꺼서 새 호출을 막고 철회 시도 뒤 성공 여부와 무관하게 키링을 지운다."""
    return await asyncio.to_thread(close, agent, app, remove=True, base_revision=base_revision)


def close(agent: str, app: str, *, remove: bool = False, base_revision: int | None = None) -> dict:
    """세대 증가·키링 삭제를 잠금 안에서 확정하고, 이전 자격의 철회는 잠금 밖에서 한다.

    세대를 올린 기록을 키링 삭제(`delete_all` - 자격과 지우기 이력)보다 먼저 저장한다(R7-B N1) - 저장이 실패하면 자격과 이력이 그대로 남고,
    키링 삭제가 반만 되고 실패해도 옛 세대가 이미 내려가 있으며 준비한 철회는 잠금 밖에서 그대로 부른다."""
    _agent(agent)
    revoke = None
    warning = None
    attempted = False
    try:
        with _editing(agent):
            doc = read(agent)
            if base_revision is not None:
                _revision(doc, base_revision)
            connection = copy.deepcopy(_find(doc, app))
            updated = copy.deepcopy(doc)
            _advance(updated, app)
            _find(updated, app).update(enabled=False, state="disconnected", secret_ref=False)
            needs_delete = connection.get("source") == "custom" or connection.get("credential", "none") != "none"
            if needs_delete:
                try:
                    oauth = importlib.import_module("backend.app_oauth")
                    revoke = oauth.prepare_revoke(agent, app)
                except Exception:
                    warning = REVOKE_TOO
            saved = _save(updated, doc)
            if needs_delete:
                attempted = True
                try:
                    _secrets().delete_all(agent, app)
                except Exception:
                    raise AppError("Secure storage could not remove this app's credentials. Try Remove again", 503) from None
            if remove:
                removed = copy.deepcopy(saved)
                removed["connections"] = [c for c in removed["connections"] if c["app"] != app]
                _safe(removed)
                _validate_record(removed)
                atomic_io.write_json(_record_path(agent), removed)
                saved = removed
    finally:
        if attempted and revoke is not None and not _revoked(revoke):
            warning = REVOKE_TOO
    # 그 (에이전트, 앱)의 열린 로그인 `state` 를 지우고 로그인 중인 요청을 `cancelled` 로 닫는다(MK3, PRD §6.2). 이 정리가 늦거나 빠져도 마지막 문은
    # 확정(`commit_secret`)의 세대 대조라서 실패는 끊기를 깨지 않는다. 연결 기록의 잠금을 놓은 뒤에 부른다 — 요청 잠금과 겹쳐 쥐지 않는다.
    try:
        from backend import app_requests

        app_requests.closed(agent, app)
    except Exception:  # noqa: BLE001
        pass
    audit.record("apps.remove" if remove else "apps.disconnect", "App connection closed",
                 detail={"agent_id": agent, "app": app}, data_root=storage.root())
    return {**saved, "warning": warning}


def restore(agent: str, *, base_revision: Any) -> dict:
    _agent(agent)
    with _editing(agent):
        current = read(agent)
        _revision(current, base_revision)
        backups = sorted(_path("backups", _id(agent)).glob("*.json"))
        if not backups:
            raise AppError("No previous Apps record", 404)
        previous = _read_json(_path("backups", agent, backups[-1].name))
        _validate_record(previous)
        if previous.get("schema") != 1 or previous.get("agent_id") != agent or not isinstance(previous.get("connections"), list):
            raise AppError("The Apps backup cannot be restored safely", 409)
        verdict = reachable(_agent(agent))
        if any(c.get("enabled") for c in previous["connections"]) and not verdict["reachable"]:
            raise AppError(verdict["reason"], 409)
        restored = copy.deepcopy(current)
        restored["connections"] = [_state(agent, c) for c in previous["connections"]]
        advanced = {c["app"] for c in current["connections"] + restored["connections"]}
        for app in advanced:
            _advance(restored, app)
        saved = _save(restored, current)
        _purge_scrub_history(agent, sorted(advanced))                     # 세대를 올렸다 - 옛 세대의 지우기 이력을 남기지 않는다(R7-B N4)
        audit.record("apps.restore", "Apps restored", detail={"agent_id": agent}, data_root=storage.root())
        return saved


def _offline_npx(connection: dict, server: dict) -> list[str] | None:
    """카탈로그의 `npx` 항목을 내려받지 않는 꼴 `--no --offline -- <패키지> …` 로 바꾼다(MK5 다리가 띄우는 꼴과 같다).

    2026-10-24 실측: `--no` 만으로는 없는 패키지를 거절하기 전에 레지스트리에 메타데이터를 받으러 가고, 패키지 꼴 앞에 `--` 가 없으면
    그 뒤의 인자를 npm 이 가로챈다. 패키지 꼴(`@latest` 같은 태그 포함)은 그대로 둔다 — npx 의 설치 캐시가 그 글자로 갈린다.
    Custom 정의(사람이 인자를 정한다)와 설치 스위치 밖의 npx 옵션이 있는 항목은 뜻을 다 따질 수 없어 None 이다(시험하지 않는다)."""
    if connection.get("source") != "catalog" or Path(str(server.get("command", ""))).stem.lower() != "npx":
        return None
    args = [str(a) for a in server.get("args") or []]
    while args and args[0] in _NPX_SWITCHES:
        args.pop(0)
    if args[:1] == ["--"]:
        args.pop(0)
    if not args or args[0].startswith("-"):
        return None
    return ["--no", "--offline", "--", *args]


def _run_folder() -> Path:
    """로컬 앱을 띄우는 빈 폴더 `<데이터 뿌리>/config/apps/run`(MK5 다리와 같다). npx 는 현재 폴더의 `node_modules/.bin` 을 먼저 찾으므로
    서버의 현재 폴더에서 띄우면 그곳의 같은 이름 파일이 공식 패키지를 가릴 수 있다."""
    folder = _path("run")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _with_workspace(server: dict) -> dict:
    """연결 시험의 서버 선언 - 다리가 실행 때 채우는 `{workspace}`(`BRIDGE_FILLED`)를 빈 실행 폴더로 채운다(D661 5 - 채우지 않으면 Filesystem 의 Test 가 늘
    409 였다). 다리의 `_bind` 와 같이 stdio 인자만 채운다. 시험은 initialize 와 tools/list 만 하므로 그 폴더의 무엇도 읽지 않는다."""
    args = server.get("args") if server.get("transport") == "stdio" else None
    if not isinstance(args, list) or not any("{workspace}" in str(arg) for arg in args):
        return server
    folder = str(_run_folder())
    return {**server, "args": [str(arg).replace("{workspace}", folder) for arg in args]}


async def test_connection(agent: str, app: str) -> dict:
    """설치나 도구 호출 없이 initialize와 tools/list만 수행한다.

    HTTP 는 리디렉트를 따라가지 않는다 — 따라가면 Custom 비밀 머리가 다른 호스트에도 실린다. 시험이 도는 동안 httpx · httpcore 의 로그 줄은
    버린다(`_HideAppTestRequests`). 내려받을 수 있는 실행기는 카탈로그의 npx 만 내려받지 않는 꼴로 띄운다(`_offline_npx`)."""
    _agent(agent)
    connection = _state(agent, _find(read(agent), app))
    if not connection.get("enabled") or connection.get("state") != "connected":
        raise AppError("Enable and sign in to this app before testing", 409)
    definition = _catalog(app) if connection["source"] == "catalog" else connection
    if connection["source"] == "catalog":
        definition = {**definition, "server": _with_workspace(definition["server"])}
    if connection["source"] == "catalog" and re.search(r"\{[a-z_]+\}", json.dumps(definition["server"])):
        raise AppError("Configure this app's required settings before testing", 409)
    try:
        server = await asyncio.to_thread(_runtime_credentials, agent, app, connection, copy.deepcopy(definition["server"]))
    except Exception:
        return {"ok": False, "tool_count": 0, "error": "App connection test failed"}
    if re.search(r"\{[a-z_]+\}", json.dumps(server)):
        raise AppError("Configure this app's required settings before testing", 409)
    command = server.get("command", "")
    if server.get("transport") == "stdio":
        downloads = Path(command).stem.lower() in _DOWNLOADERS
        args = _offline_npx(connection, server) if downloads else None
        if downloads and args is None:
            raise AppError("Install this server yourself and use its installed executable before testing", 409)
        if not shutil.which(command):
            raise AppError("Install this server in your terminal before testing", 409)
        if args is not None:
            server = {**server, "args": args, "cwd": str(_run_folder())}
    token = _IN_APP_TEST.set(True)
    try:
        from backend.mcp.client import REDIRECT_REFUSED, probe
        result = await probe({"id": app, **server}, follow_redirects=False)
        if result.ok:
            return {"ok": True, "tool_count": len(result.tools), "error": None}
        if REDIRECT_REFUSED in str(getattr(result, "error", "")):
            return {"ok": False, "tool_count": 0, "error": "The app's server redirected the request. Apps don't follow redirects"}
        return {"ok": False, "tool_count": 0, "error": "App connection test failed"}
    except Exception:
        return {"ok": False, "tool_count": 0, "error": "App connection test failed"}
    finally:
        _IN_APP_TEST.reset(token)


def _runtime_credentials(agent: str, app: str, connection: dict, server: dict) -> dict:
    """호출 직전에만 비밀을 메모리에 합친다. 반환 서버는 응답·파일·감사에 싣지 않는다."""
    if connection.get("source") == "custom":
        definition = _secrets().get(agent, app, "definition")
        if definition is None:
            raise AppError("Enter this app's values again", 409)
        return json.loads(definition)
    elif connection.get("credential", "").startswith("oauth_"):
        oauth = importlib.import_module("backend.app_oauth")
        server.setdefault("headers", {})["Authorization"] = "Bearer " + oauth.access_token(agent, app)
    elif connection.get("credential") != "none":
        server.setdefault("headers", {})["Authorization"] = "Bearer " + _secrets().get(agent, app, "bearer")
    return server


def deny_request(agent: str, app: str, request_id: Any, *, by: dict, note: Any = "") -> dict:
    """사람의 Deny(좁히는 동작)를 승인(`attach`) · 확정(`commit_secret`)과 한 줄에 세운다 — 연결 기록 잠금 안에서 요청을 닫는다(잠금 순서는 늘
    연결 기록 → 요청, `app_requests` 머리). 그래서 승인의 결정과 연결 켜기 사이에 Deny 가 끼지 못한다(리뷰 e1296d9a 의 P1).

    그 요청의 승인이 연결을 켰고(`turned_on`) 로그인이 아직 끝나지 않았으면(요청 `approved` · `failed`, 연결 줄이 `connected` 가 아니다) 그 연결을
    먼저 끄고 요청을 닫는다 — 거절된 요청이 켠 연결이 켜진 채 남지 않는다. 그 사이 다른 로그인이 연결을 끝냈으면(`connected`) 끄지 않는다.
    자격 · 범위 · 세대는 건드리지 않는다(끊기와 다르다 — 로그인 중인 확정은 요청의 결정이 막는다). 연결 기록을 못 읽으면 끄지 않고 요청만 닫는다
    (좁히는 동작이 막히지 않게). 연결 기록 잠금을 `app_requests.LOCK_TIMEOUT_SEC` 안에 못 잡으면 `BUSY` 다. 연결 기록을 둘 수 없는 id 거나 키링
    모듈을 부르지 못하면 어떤 승인도 연결을 켤 수 없었으므로 요청만 닫는다."""
    from backend import app_requests

    note = app_requests.note_text(note)
    try:
        guard = _secrets().lock(_id(agent), timeout=app_requests.LOCK_TIMEOUT_SEC)
        _id(app)
    except AppError:
        return app_requests.deny(request_id, by=by, note=note)
    try:
        with guard:
            request = app_requests.get(request_id)
            if (request is not None and request.get("turned_on") is True and request.get("agent_id") == agent and
                    request.get("app") == app and request.get("state") in (app_requests.APPROVED, app_requests.FAILED)):
                _turn_off_unfinished(agent, app)
            return app_requests.deny(request_id, by=by, note=note)
    except TimeoutError:
        raise app_requests.RequestError(app_requests.BUSY, 409) from None


def _turn_off_unfinished(agent: str, app: str) -> None:
    """`deny_request` 의 잠금 안에서 — 켜졌지만 로그인이 끝나지 않은 연결을 끈다. 기록을 못 읽으면 그대로 둔다. 쓰기가 실패하면 그대로 올린다
    (부르는 쪽이 요청을 닫기 전이다 — 사람이 다시 누른다)."""
    try:
        doc = read(agent)
    except AppError:
        return
    connection = next((c for c in doc["connections"] if c["app"] == app), None)
    if connection is None or not connection["enabled"] or connection["state"] == "connected":
        return
    updated = copy.deepcopy(doc)
    _find(updated, app)["enabled"] = False
    _save(updated, doc)
    audit.record("apps.disable", "App connection turned off by a denied request", detail={"agent_id": agent, "app": app},
                 data_root=storage.root())


def _sign_out(agent: str, app: str, connection: dict, generation: int, *,
              pending: Optional[list[Any]] = None) -> tuple[Any, str | None, bool]:
    """범위를 바꾸는 PATCH 의 잠금 안에서 — 앞 범위로 받은 자격(토큰 · 키)을 키링에서 지운다. `(철회 준비, 경고, 지웠나)` 를 돌려주고 연결 줄을
    다시 로그인할 상태로 바꾼다. 앱의 client 등록(`oauth_client`)은 자격이 아니라 남긴다. 키링이 답하지 못하거나 지우지 못하면 `SIGN_OUT_FAILED`
    (503)다 — 부르는 쪽은 기록을 쓰지 않는다(좁힌 기록 아래 넓은 토큰이 남는 꼴을 만들지 않는다).

    지우기 전에 그 자격을 지금 세대(`generation` - 올리기 전의 세대)의 지우기 이력에 둔다(R7-B N1) - 올린 세대의 기록이 저장되지 못하면 옛 세대가 그대로 서고
    다리의 데운 목록은 지운 토큰으로 지었을 수 있다. 저장되면 그 세대의 이력은 읽히지 않고 `patch` 의 정리가 지운다. `secrets.delete` 가 성공했거나
    실패하더라도 실제 값이 키링에서 사라진 부분 삭제(`secrets.get(...) is None`)일 때만 준비한 철회를 `pending` 에 실어 `patch` 의 `finally` 가 부른다
    (R8-B P2 · R9 P2) - 값 삭제 전에 실패해 라이브 값이 키링에 살아 있으면 제공자 자격을 철회하지 않는다."""
    field, secrets = _credential_field(connection), _secrets()
    try:
        held = bool(secrets.has(agent, app, field))
    except Exception:
        raise AppError(SIGN_OUT_FAILED, 503) from None
    revoke = warning = None
    if held:
        try:
            revoke = importlib.import_module("backend.app_oauth").prepare_revoke(agent, app)
        except Exception:
            warning = REVOKE_TOO
        try:
            value = secrets.get(agent, app, field)
            if isinstance(value, str) and value:
                _remember_replaced(secrets, agent, app, field, value, generation)
        except Exception:
            raise AppError(SIGN_OUT_FAILED, 503) from None
        deleted = False
        try:
            secrets.delete(agent, app, field)
            deleted = True
        except Exception:
            try:
                deleted = secrets.get(agent, app, field) is None
            except Exception:
                deleted = False
            raise AppError(SIGN_OUT_FAILED, 503) from None
        finally:
            if deleted and pending is not None and revoke is not None:
                pending.append(revoke)
    # 지우기 이력은 여기서 지우지 않는다(R7-B N1 · N4) - 세대를 올린 기록이 저장되기 전에 지우면, 저장이 실패했을 때 옛 세대의 데운 목록을 덮을 값이 없다.
    # 저장 뒤에 `patch` 가 `_purge_scrub_history` 로 지운다(토큰이 없어도)
    if held or connection["state"] == "connected":
        connection["state"] = "sign_in_needed"
    connection["secret_ref"] = False
    return revoke, warning, held


def _revoked(revoke: Any) -> bool:
    """잠금 밖에서 철회를 부른다 — 제공자가 받았거나 철회할 것이 없었으면 참. 실패해도 예외를 내지 않는다(키링은 이미 지웠다)."""
    try:
        result = revoke()
        if inspect.isawaitable(result):
            result = asyncio.run(result)
        return not (result is False or (getattr(result, "revoked", None) is False and
                                        getattr(result, "reason", None) != "nothing_stored"))
    except Exception:
        return False


# ── 엔진 Chat 중계가 내보내기 전에 지울 값(R3-660 1, D661 2) ──────────────────────────────
from typing import NamedTuple as _NamedTuple                             # 이 묶음만 쓴다(위의 import 줄은 그대로 둔다)

#: Custom 정의에서 값을 지우는 인자 · 머리 · env · 질의 · DSN 의 이름표 - 이 낱말은 이름표 어디에 들어도 비밀 꼴이다(다리의 `app_server._SECRETISH` 의 낱말에
#: `passphrase` · `passcode` · `creds` · `bearer` · `session` · `cookie` 를 더했다 - `--api-key=<값>` · `--api-key <값>` 꼴)
_REDACT_ARG = re.compile(r"(token|key|secret|passw|passphrase|passcode|creds|auth|credential|bearer|session|cookie)", re.IGNORECASE)
#: 값 자체가 인증 머리의 꼴(`Bearer <토큰>` · `Basic <b64>`) - 머리 · env 의 이름이 비밀 꼴이 아니어도(`X-Upstream: Bearer <토큰>`) 그 값은 자격이다
_AUTH_SCHEME = re.compile(r"\s*(?:bearer|basic|token|digest|bot|apikey)\s+\S", re.IGNORECASE)
#: 짧아서 낱말로 설 때만 비밀 꼴인 이름표 낱말(`DB_PASS` · `--pw` · `GITHUB_PAT` · `githubPat` · SAS 질의의 `sig`) - `PATH` · `bypass` · `SIGNAL` 은 아니다.
#: `pwd` 는 낱말의 끝이어도 된다(`PGPWD`)
_REDACT_WORDS = frozenset({"pass", "pwd", "pw", "pat", "sig"})
_LABEL_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
#: 다른 글 안의 주소(env 값 · 인자 - `postgres://<사용자>:<암호>@<호스트>/<db>` 같은 DSN 도 이 꼴이다)는 `_url_scan` 이 찾는다. 전에는 닻 없는 정규식
#: `[A-Za-z][A-Za-z0-9+.\-]*://[^\s"'<>]+` 이었는데, 주소 하나와 긴 스킴 글자 줄이 섞인 글에서 시작 자리마다 그 줄을 다시 훑어 제곱으로 돌았다(R6-B 6).
#: 그 정규식과 같은 주소를 같은 차례로 내되, 구분자(`://`)를 먼저 찾고 그 앞의 스킴 줄과 뒤의 주소 몸을 한 번씩만 본다
_SCHEME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-")
_URL_BODY = re.compile(r"[^\s\"'<>]+")
#: 주소의 머리에서 사용자 정보의 암호를 `@` 까지 그대로 읽는 꼴 - 암호에 싸지 않은 `/` · `?` · `#` 가 들면 `urlsplit` 은 사용자 정보를 보지 못한다
_RAW_USERINFO = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^:/?#@\s]*:([^@\s]*)@")
#: 인자 가운데 흘림표 이름(`--read-only` · `-y`) - 소문자 낱말을 `-` 로 이은 꼴이라 무작위 키 꼴로 읽지 않는다
_FLAG = re.compile(r"--?[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
#: 뿌리가 있는 경로(드라이브 `C:\` · `C:/`, `/`, UNC `\\`, `~/`, `./` · `../`)
_ROOTED = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/]|~(?:[\\/]|\Z)|\.\.?[\\/])")
#: 판 이름과 판(`mcp-server-kubernetes@2.1.0` · `@scope/server@latest` · `mcp-server-git==2024.1.15`) - 무작위 키가 아니다
_PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
                      r"(?:@(?:[~^]?\d[\w.+-]*|latest|next|beta|alpha|canary|rc)|(?:==|>=|<=|~=)\d[\w.+-]*)")
#: 경로의 끝 구간이 확장자를 단 파일 이름인 꼴(`token2024.json`)
_FILE_NAME = re.compile(r"[^\\/]*[^\\/.]\.[A-Za-z][A-Za-z0-9]{0,7}")
#: `이름=값` 짝의 꼴 - base64 끝의 `=` 채움(`<키>==`)은 짝이 아니다
_PAIR = re.compile(r"[^=]+=(?!=|$).*", re.DOTALL)
#: JSON 칸(OAuth 토큰 · client 자격)에서 값을 지우는 열쇠 - 이름이 비밀로 끝나는 것(`access_token` · `refresh_token` · `client_secret` · `api_key` …).
#: `token_type` · `token_endpoint` 같은 비밀 아닌 칸은 고르지 않는다(그 값 `Bearer` · 주소를 지우면 설명이 망가진다)
_REDACT_JSON_KEY = re.compile(r"(?:^|_)(?:token|secret|password|passwd|key)$", re.IGNORECASE)
#: 조각(공백으로 나눈 값 · URL 의 경로 구간 · 질의 값)과 Custom 정의의 값은 이 길이부터 지운다 - 짧은 조각은 글에 흔한 낱말이다(다리의 `_Secrets.add` 와 같은 기준).
#: 자격 값(`Redactions.names`)도 이 길이부터다
REDACT_PIECE_MIN = 8
#: 이름표 없는 Custom 정의 값(머리 · env 값, 주소의 경로 구간 · 질의 값)을 자격으로 읽는 꼴 - 이만큼 길고 글자와 숫자가 섞였다(무작위 키의 꼴).
#: `production` · `application/json` · 앱의 호스트 같은 낱말은 자격이 아니다
CREDENTIAL_SHAPE_MIN = 16
#: 알아본 비밀 칸의 JSON 을 읽는 예산(R6-B 2) - 깊이와 `json.loads` 에 넘긴 글의 합. 넘으면 그 정의의 비밀을 다 알 수 없으므로 `_Uncoverable` 이다(부르는 쪽은
#: 지우지 못한 것을 넘기지 않는다 - `redaction_values` 는 503)
PARSE_DEPTH_MAX = 32
PARSE_BYTES_MAX = 2 * 1024 * 1024
#: 비밀 꼴 이름표의 끝 낱말이 값의 자리 · 방식을 말하면(`--token-file <경로>` · `--auth-mode interactive` · `--key-type rsa`) 그 값은 769ad356 과 같이 지우되
#: 짧아도 `guard` 로 올리지 않는다 - 값 자체를 비밀이라 말하는 칸(`--password` · `DB_PASS` · `X-Api-Key` · 주소의 암호)만 올린다
_DESCRIBING_WORDS = frozenset({"file", "files", "path", "paths", "dir", "folder", "mode", "type", "url", "uri", "endpoint", "name", "id", "format",
                               "method", "scheme", "kind", "version", "host", "port", "user", "username", "region", "scope", "scopes", "location"})


class Redactions(_NamedTuple):
    """엔진 Chat 의 중계가 지울 값. `text` 는 글(설명 · 스키마의 값 · 결과)에서 지우는 값 전부 - 다리의 결과 거르개와 같이 Custom 정의의 머리 · env 값과 주소도
    든다(그 가운데 무엇이 비밀인지 Nabla 는 모른다). `names` 는 그 가운데 자격으로 읽히는 값이다 - 이름은 호출의 길이라 지울 수 없어 그 값이 든 도구를 빼야
    하는데, 낱말(`production`)이나 호스트(`context7`)로 멀쩡한 도구를 빼지 않으려고 따로 둔다(R3-660 1 의 재검토). 두 집합 모두 값과 그 JSON escape 꼴이다.
    `guard` 는 알아본 비밀 칸(이름표가 값 자체를 비밀이라 말한다 - 암호 · 키 · 인증 칸)인데 `REDACT_PIECE_MIN` 보다 짧아 글에서 지우면 흔한 글이 망가지는
    값과 그 꼴이다(R6-B 2) - 중계는 그 값이 든 도구의 글 · 결과를 통째로 빼고 넘긴다. 세 집합에는 이 세대 동안 갈아 끼운 자격(지우기 이력)도 든다(R6-B 1).
    `overflow` 는 이 세대의 이력이 넘쳤거나 목록과 칸이 어긋난 앱 id 다(값이 아니다, R7-B N1 · R8-B P1) - 중계는 그 앱의 도구를 모두 빼고 호출을 거절한다.
    `custom` 은 그 기록의 Custom 앱 id 다(값이 아니다) - 중계는 그 앱을 엔진에 넘기지 않는다(R7-B). `generations` 는 같은 기록 읽기의 Custom 아닌 연결별
    `(앱, 세대)` 짝이고 `record_id` 는 그 기록의 정체다(R8-B P1 · P2) - 중계가 요청 앞뒤의 기록 · 세대 바뀜과 호출 앞의 허용 앱을 같은 읽기로 대조한다.
    `all_generations` 는 같은 기록의 `generations` 전체 `(앱, 세대)` 짝(Custom · 지운 앱 포함)이다 - 요청 중 더해졌다 지워진 앱도 뒤 검사에서 잡는다."""
    text: frozenset
    names: frozenset
    guard: frozenset = frozenset()
    overflow: frozenset = frozenset()
    custom: frozenset = frozenset()
    generations: frozenset = frozenset()
    record_id: str = ""
    all_generations: frozenset[tuple[str, int]] = frozenset()

    def __or__(self, other: "Redactions") -> "Redactions":              # type: ignore[override]
        same_record = self.record_id == other.record_id
        return Redactions(self.text | other.text, self.names | other.names, self.guard | other.guard, self.overflow | other.overflow,
                          self.custom | other.custom, self.generations & other.generations if same_record else frozenset(),
                          self.record_id if same_record else "",
                          self.all_generations & other.all_generations if same_record else frozenset())


class _Collected:
    def __init__(self) -> None:
        self.text: set[str] = set()
        self.names: set[str] = set()
        self.guard: set[str] = set()
        self.parsed = 0                                                   # 이 수집이 `json.loads` 에 넘긴 글의 합(`PARSE_BYTES_MAX`)


class _Uncoverable(Exception):
    """알아본 칸의 JSON 을 파싱 예산(`PARSE_DEPTH_MAX` · `PARSE_BYTES_MAX`) 안에서 다 읽지 못했다 - 무엇이 비밀인지 다 모른다(R6-B 2)."""


def _value_label(name: Any) -> bool:
    """이름표가 값 자체를 비밀이라 말하는가 - 비밀 꼴이고(`_secret_label`) 끝 낱말이 값의 자리 · 방식(`_DESCRIBING_WORDS`)을 말하지 않는다."""
    if not _secret_label(name):
        return False
    words = [word.lower() for word in _LABEL_WORD.findall(str(name))]
    return not words or words[-1] not in _DESCRIBING_WORDS


def _field_forms(value: str) -> set[str]:
    """알아본 칸의 값 하나의 꼴 - 그대로 · 둘레 공백을 벗긴 것 · 둘레 따옴표를 벗긴 것(짝이 맞는 한 겹과, 옛 짝 규칙의 `strip("\\"'")`)이다(R6-B 2: 머리 · DSN ·
    인자의 길이 따옴표를 저마다 다르게 다뤄, `X-Api-Key: "<값>"` 의 값은 따옴표째로만, `--api-key="<값>"` 의 값도 따옴표째로만 모였다)."""
    stripped = value.strip()
    forms = {value, stripped, stripped.strip("\"'")}
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in "\"'":
        forms.add(stripped[1:-1])
        forms.add(stripped[1:-1].strip())
    return {form for form in forms if form}


def _guard_forms(out: _Collected, value: str) -> None:
    """짧은 비밀 값과 그 꼴(퍼센트로 푼 · 싼 꼴과 JSON escape 꼴 - `_redact_forms` 와 같은 꼴)을 `guard` 에 더한다."""
    held = _Collected()
    _redact_forms(held, value, 1, False)
    out.guard.update(held.text)


def _sensitive(out: _Collected, value: Any, guard: bool = True) -> None:
    """알아본 비밀 칸의 값 하나(R6-B 2) - 일반 글의 휴리스틱보다 먼저, 값 전체를 그대로의 꼴과 벗긴 꼴(`_field_forms`)로 모은다. `REDACT_PIECE_MIN` 자부터는
    글 · 자격에서 지우고(`_redact_forms(…, True)` 와 같다), 더 짧으면 `guard` 가 참일 때 `guard` 에 둔다(지우면 흔한 글이 망가진다)."""
    if not isinstance(value, str):
        return
    for form in _field_forms(value):
        if len(form) >= REDACT_PIECE_MIN:
            _redact_forms(out, form, REDACT_PIECE_MIN, True)
        elif guard:
            _guard_forms(out, form)


def _load_json(out: _Collected, text: str, depth: int) -> Any:
    """`{` · `[` 로 시작하는 글을 파싱 예산 안에서 읽는다 - JSON 이 아니면 None, 예산을 넘거나 너무 깊으면 `_Uncoverable`."""
    if not isinstance(text, str) or text.lstrip()[:1] not in ("{", "["):
        return None
    if depth > PARSE_DEPTH_MAX or out.parsed + len(text) > PARSE_BYTES_MAX:
        raise _Uncoverable()
    out.parsed += len(text)
    try:
        return json.loads(text)
    except ValueError:
        return None
    except RecursionError:
        raise _Uncoverable() from None


def _credential_shaped(value: str) -> bool:
    return len(value) >= CREDENTIAL_SHAPE_MIN and any(c.isalpha() for c in value) and any(c.isdigit() for c in value)


def _secret_label(name: Any) -> bool:
    """이름표(머리 · env 의 이름, 흘림표, 질의 · DSN · JSON 의 이름)가 비밀 꼴인가 - `_REDACT_ARG` 의 낱말이 어디에 들었거나 `_REDACT_WORDS` 가 낱말로 섰다."""
    text = str(name)
    if _REDACT_ARG.search(text):
        return True
    return any(word in _REDACT_WORDS or word.endswith("pwd") for word in (w.lower() for w in _LABEL_WORD.findall(text)))


def _path_shaped(value: str) -> bool:
    """파일 경로의 꼴 - 구분자가 있고 마지막 구간이 확장자를 단 파일 이름이다(`C:\\keys\\token.json` · `./server.py` · `/srv/app/index.js`). 주소는 아니다.
    무작위 키(base64 의 `/` 를 품어도)는 확장자로 끝나지 않는다."""
    if "://" in value:
        return False
    parts = re.split(r"[\\/]", value)
    return len(parts) > 1 and _FILE_NAME.fullmatch(parts[-1]) is not None


def _rooted(value: str) -> bool:
    return "://" not in value and _ROOTED.match(value) is not None


def _path_like(value: str) -> bool:
    """경로 꼴(파일이든 폴더든) - 뿌리가 있거나(`_ROOTED`), 확장자로 끝나거나(`_path_shaped`), 구분자가 있고 어느 구간도 무작위 키 꼴이 아니며 base64 의 표지
    (`+` · 끝의 `=`)가 없다(`owner/repo-2024-tools`). 폴더 경로(`C:\\Users\\<사용자>\\projects` - 사용자 이름에 숫자가 든다)는 통째로는 무작위 키 꼴이라도 자격이
    아니다(merge1 census 1 · 66 의 재검사 - 파일 시스템 · git 앱의 결과 경로가 `[redacted]` 가 되고 도구가 빠졌다). 그 구간은 `_key_segments` 가 따로 본다."""
    if "://" in value:
        return False
    if _rooted(value) or _path_shaped(value):
        return True
    parts = re.split(r"[\\/]", value)
    return len(parts) > 1 and "+" not in value and not value.endswith("=") and not any(_credential_shaped(part) for part in parts)


def _key_segments(out: _Collected, value: str) -> None:
    """경로 꼴 값의 구간 가운데 무작위 키 꼴인 것(`/home/<사용자>/.keys/<키>`)은 자격이다 - 확장자를 단 파일 이름과 판 이름은 아니다."""
    for part in re.split(r"[\\/]", value):
        if _credential_shaped(part) and not _FILE_NAME.fullmatch(part) and not _PACKAGE.fullmatch(part):
            _redact_forms(out, part, REDACT_PIECE_MIN, True)


def _redact_forms(out: _Collected, value: Any, minimum: int, credential: Optional[bool]) -> None:
    """값 하나와 그 꼴들을 더한다 - 퍼센트로 푼 꼴과 퍼센트로 싼 꼴(`quote` · `quote_plus` - 주소의 질의 · 사용자 정보는 싼 채 정의에 들고 앱은 어느 쪽으로든
    되비춘다, merge1 census 59), 그리고 그 각각이 JSON 글 안에 들어갔을 때의 꼴(따옴표 · 역슬래시 · 제어 문자 · 비 ASCII 를 escape 한 것)이다. 꼴도 `minimum`
    자부터다. `credential` 이 참이면(이름표 · 자격 칸) 자격에도, `None` 이면(이름표 없는 정의 값) 꼴이 자격일 때만 자격에도, 거짓이면 글에만 더한다."""
    from urllib.parse import quote, quote_plus, unquote, unquote_plus

    if not isinstance(value, str) or len(value) < max(1, minimum):
        return
    plain = {value, unquote(value), unquote_plus(value)}
    # 짝 없는 서러게이트(JSON 의 `\ud800`)도 UTF-8 로 싸지 못해 오류를 내지 않게 `surrogatepass` 로 싼다 - 그 오류는 그 에이전트의 앱 전부를 503 으로 닫았다
    wrapped = {form for base in plain for form in (base, quote(base, safe="", errors="surrogatepass"), quote(base, errors="surrogatepass"),
                                                   quote_plus(base, safe="", errors="surrogatepass"), quote_plus(base, errors="surrogatepass"))}
    forms = {escaped for form in wrapped for escaped in (form, json.dumps(form)[1:-1], json.dumps(form, ensure_ascii=False)[1:-1])
             if len(escaped) >= max(1, minimum)}
    out.text.update(forms)
    if len(value) >= REDACT_PIECE_MIN and (credential is True or (credential is None and _credential_shaped(value))):
        out.names.update(forms)


def _redact_pieces(out: _Collected, value: Any, credential: Optional[bool]) -> None:
    if isinstance(value, str):
        for part in value.split():
            if part != value:
                _redact_forms(out, part, REDACT_PIECE_MIN, credential)


#: 머리 꼴의 글(`Authorization: Bearer <값>` · `Authorization:Bearer <값>`)의 이름 - 값은 콜론 뒤를 `strip` 한 것이다(값을 정규식으로 잡으면 안쪽 공백이
#: 길 때 게으른 수량자가 제곱으로 돈다 - 32000 칸에 3.8초였다)
_HEADER_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9_-]*)\s*:(?!//)")


def _redact_header(out: _Collected, value: Any) -> None:
    """머리 꼴의 글(인자 · env 값) - 이름이 비밀 꼴이거나 값이 인증 머리의 꼴(`_AUTH_SCHEME`)이면 값 전체와 그 조각이 자격이다(`Bearer` 같은 짧은 낱말은 조각의
    길이 기준에서 빠진다). 값의 `이름=값` 짝(`Cookie: a=1; sid=<값>`)의 값도 자격이다."""
    shaped = _HEADER_NAME.match(value) if isinstance(value, str) else None
    rest = value[shaped.end():].strip() if shaped is not None else ""
    if not rest or not (_secret_label(shaped.group(1)) or _AUTH_SCHEME.match(rest)):
        return
    _redact_forms(out, rest, REDACT_PIECE_MIN, True)
    _sensitive(out, rest, _value_label(shaped.group(1)))                 # 따옴표를 벗긴 꼴도(R6-B 2) - 짧으면 값 자체가 비밀인 이름표일 때만 `guard`
    _redact_scheme_value(out, rest)
    _redact_pieces(out, rest, True)
    _redact_pairs(out, rest, True)


def _redact_scheme_value(out: _Collected, value: Any) -> None:
    """인증 머리 꼴의 값(`Bearer <토큰>` · `Basic <b64>`)에서 방식 낱말 뒤의 자격 - 온전한 칸이므로 짧아도 `guard` 다(R6-B 2: 8자보다 짧은 토큰은 조각의 길이
    기준에서 빠져 어디에도 모이지 않았다)."""
    if not isinstance(value, str):
        return
    for form in _field_forms(value):
        if _AUTH_SCHEME.match(form):
            parts = form.split(None, 1)
            if len(parts) == 2:
                _sensitive(out, parts[1], True)


def _redact_shaped(out: _Collected, value: Any) -> None:
    """이름표 없는 정의 글(인자)과 그 조각 가운데 무작위 키 꼴인 것만 자격으로 더한다 - 흘림표 이름 · 경로(`_path_like` - 그 구간은 `_key_segments`) · 주소 ·
    `이름=값` 짝 · 판 이름(`<패키지>@2.1.0`)은 아니다(주소는 `_redact_urls_in`, 짝은 `_redact_pairs`). 낱말 · 패키지 이름은 더하지 않는다(글에서도 지우지 않는다)."""
    if not isinstance(value, str):
        return
    for part in {value, *value.split()}:
        if not _credential_shaped(part) or _FLAG.fullmatch(part) or "://" in part or _PAIR.fullmatch(part) or _PACKAGE.fullmatch(part):
            continue
        if _path_like(part):
            _key_segments(out, part)
        else:
            _redact_forms(out, part, REDACT_PIECE_MIN, True)


def _redact_pairs(out: _Collected, value: Any, credential: bool = False) -> None:
    """DSN · 질의 꼴의 `이름=값` 짝(`host=db password=<값>` · `Server=x;Password=<값>;` · `--pat=<값>`) - 글 전체가 자격이면(`Cookie: sid=<값>`) 값은 자격이고,
    이름이 비밀 꼴이면 흘림표의 값과 같이 무엇이든 자격이고(`_redact_flag_value`), 아니면 값이 무작위 키 꼴일 때 자격이다."""
    if not isinstance(value, str) or "=" not in value:
        return
    # 공백으로도 나눈 짝(`host=db password=<값>`)과 `;` · `&` 로만 나눈 짝(`Password=a b c;` · `Authorization=Bearer <값>` - 값에 공백이 든다)을 모두 본다
    chunks = set(re.split(r"[;&\s]+", value)) | {chunk.strip() for chunk in re.split(r"[;&]", value)}
    for chunk in chunks:
        name, eq, raw = chunk.partition("=")
        name = name.strip()
        if not eq:
            continue
        piece = raw.strip("\"'")
        if credential:
            _redact_forms(out, piece, REDACT_PIECE_MIN, True)
            _redact_forms(out, raw.strip(), REDACT_PIECE_MIN, True)          # 따옴표째의 꼴도(R6-B 2)
        elif _secret_label(name):
            _redact_flag_value(out, piece, _value_label(name))
            _sensitive(out, raw, _value_label(name))
        else:
            _redact_shaped(out, piece)
    for name, inner in _quoted_pairs(value):                              # `password='a b c'` - 따옴표로 싼 값은 공백이 들어도 한 칸이다(R6-B 2)
        if credential:
            _redact_forms(out, inner, REDACT_PIECE_MIN, True)
        elif _secret_label(name):
            _redact_flag_value(out, inner, _value_label(name))
        else:
            _redact_shaped(out, inner)


def _quoted_pairs(value: str) -> list[tuple[str, str]]:
    """`이름="값"` · `이름='값'` 짝(값에 공백 · `;` 가 들어도 된다)의 (이름, 따옴표 안) - `=` 를 먼저 찾고 그 둘레를 한 번씩만 본다(정규식의 되짚기 없이 선형이다)."""
    found: list[tuple[str, str]] = []
    size, eq = len(value), value.find("=")
    while eq != -1:
        start = eq + 1
        while start < size and value[start] in " \t":
            start += 1
        end = value.find(value[start], start + 1) if start < size and value[start] in "\"'" else -1
        if end == -1:
            eq = value.find("=", eq + 1)
            continue
        stop = eq
        while stop > 0 and value[stop - 1] in " \t":
            stop -= 1
        begin = stop
        while begin > 0 and (value[begin - 1].isalnum() or value[begin - 1] in "_.-"):
            begin -= 1
        found.append((value[begin:stop], value[start + 1:end]))
        eq = value.find("=", end + 1)
    return found


def _redact_secret_tree(out: _Collected, value: Any, depth: int = 0, guard: bool = True) -> None:
    """비밀 꼴 열쇠 밑의 값 전부 - 글과 숫자(그 글)는 깊이와 상관없이 자격이다(`{"credentials": [{"value": <값>}]}`). 글이 다시 JSON 이면 그 안도 같다(R6-B 2 -
    비밀 칸 밑의 글 잎을 끝으로 읽어 `{"credentials": "{\\"client_secret\\": <값>}"}` 의 안쪽 값이 따로 모이지 않았다). `guard` 는 짧은 값을 `guard` 로 올릴지다
    (그 자리의 이름표가 값 자체를 비밀이라 말하는가 - 객체 안에서는 그 열쇠가 정하고, 목록은 물려받는다. 서비스 계정 JSON 의 `"type": "service_account"` ·
    `"version": 1` 같은 칸까지 `guard` 로 올리면 흔한 글이 모두 빠진다). 파싱 예산을 넘으면 `_Uncoverable`."""
    if depth > PARSE_DEPTH_MAX:
        raise _Uncoverable()
    if isinstance(value, str):
        _redact_forms(out, value, REDACT_PIECE_MIN, True)
        _sensitive(out, value, guard)
        _redact_scheme_value(out, value)
        _redact_pieces(out, value, True)
        inner = _load_json(out, value, depth + 1)
        if isinstance(inner, (dict, list)):
            _redact_secret_tree(out, inner, depth + 1, guard)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        _redact_forms(out, str(value), REDACT_PIECE_MIN, True)
        _sensitive(out, str(value), guard)
    elif isinstance(value, dict):
        for key, item in value.items():
            _redact_secret_tree(out, item, depth + 1, isinstance(key, str) and _value_label(key))
    elif isinstance(value, list):
        for item in value:
            _redact_secret_tree(out, item, depth + 1, guard)


def _redact_secret_json(out: _Collected, value: Any, guard: bool = True) -> None:
    """비밀 꼴 이름표(env · 머리의 이름, 흘림표)의 값이 JSON 글이면 그 안의 글과 숫자도 모두 자격이다(`--credentials '{"value": <값>}'`) - 비밀 꼴 열쇠 밑과 같다."""
    for form in _field_forms(value) if isinstance(value, str) else ():
        doc = _load_json(out, form, 1)
        if isinstance(doc, (dict, list)):
            _redact_secret_tree(out, doc, 1, guard)


#: 이름 · 값 짝 객체(`[{"name": "Authorization", "value": <값>}]` - 머리 목록의 흔한 꼴)에서 이름을 싣는 열쇠와 값을 싣는 열쇠. 열쇠의 대소문자는 가리지 않는다
#: (`{"Name": …, "Value": …}` · `{"key": …, "val": …}` 도 같은 짝이다, merge1 독립 검사 P3) - 더 모으기만 한다
_PAIR_NAME_KEYS = ("name", "key", "header")
_PAIR_VALUE_KEYS = ("value", "val")


def _redact_leaves(out: _Collected, items: list, depth: int) -> None:
    """JSON 안의 글 잎(비밀 꼴이 아닌 열쇠 밑 · 목록의 글)은 맨 인자와 같은 규칙을 지난다(`_redact_args` - 주소 · `이름=값` 짝 · 머리 꼴 글 · 무작위 키 꼴 ·
    그 안의 JSON · 목록 안 비밀 꼴 흘림표의 다음 글). 값이 인증 머리의 꼴(`Bearer <값>`)이면 머리 · env 값과 같이 그 값과 조각이 자격이다(merge1 census k1 의
    마지막 재검사 P2 - 비밀 꼴 열쇠 밑만 보아 `{"value": <무작위 키>}` · `{"upstream": "Bearer <값>"}` 이 어디에도 모이지 않았다)."""
    _redact_args(out, items, depth)
    for item in items:
        if isinstance(item, str) and _AUTH_SCHEME.match(item):
            _redact_forms(out, item, REDACT_PIECE_MIN, True)
            _redact_scheme_value(out, item)
            _redact_pieces(out, item, True)


def _redact_embedded(out: _Collected, value: Any, depth: int = 0) -> None:
    """env · 머리 값과 인자(`--config '{"braveApiKey": …}'` · `--config=<JSON>` - Smithery CLI 의 문서 꼴)에 든 JSON(서비스 계정 JSON 도) - 이름이 비밀 꼴인
    열쇠 밑의 값은 글이든 목록 · 객체 안이든 자격이다(`_redact_secret_tree`, merge1 census 재검사 P1). 그 밖의 글 잎은 맨 인자와 같은 규칙을 지나고
    (`_redact_leaves`), 이름 칸이 비밀 꼴인 이름 · 값 짝 객체(`{"name": "X-Api-Key", "value": <값>}`)의 값은 비밀 꼴 열쇠 밑과 같다."""
    if depth > PARSE_DEPTH_MAX:
        raise _Uncoverable()                                              # 다 읽지 못한 JSON 안의 비밀을 모른다(R6-B 2 - 전에는 조용히 멈췄다)
    if isinstance(value, str):
        value = _load_json(out, value, depth)
        if value is None:
            return
    if isinstance(value, dict):
        for name, item in value.items():
            if _secret_label(name):
                _redact_secret_tree(out, item, depth + 1, _value_label(name))
            elif isinstance(item, str):
                _redact_leaves(out, [item], depth + 1)
            elif isinstance(item, (dict, list)):
                _redact_embedded(out, item, depth + 1)
        labels = [label for key, label in value.items()
                  if isinstance(key, str) and key.casefold() in _PAIR_NAME_KEYS and isinstance(label, str) and _secret_label(label)]
        if labels:
            for key, item in value.items():
                if isinstance(key, str) and key.casefold() in _PAIR_VALUE_KEYS:
                    _redact_secret_tree(out, item, depth + 1, any(_value_label(label) for label in labels))
    elif isinstance(value, list):
        _redact_leaves(out, value, depth + 1)
        for item in value:
            if isinstance(item, (dict, list)):
                _redact_embedded(out, item, depth + 1)


def _redact_url(out: _Collected, value: Any, *, embedded: bool = False) -> None:
    """주소 전체는 글에서만 지운다(호스트 · 경로의 낱말로 도구를 빼지 않는다). 경로 구간 · 질의 값은 조각이다 - 질의의 이름이 비밀 꼴이면 자격이다. 사용자 정보의
    암호(`https://<사용자>:<암호>@` · DSN `postgres://<사용자>:<암호>@`)는 자격이고, 사용자 칸은 무작위 키 꼴일 때만 자격이다(`https://<토큰>@github.com` -
    `postgres` 같은 사용자 이름은 지우지 않는다). `embedded` 는 env 값 · 인자 안의 주소다 - 경로 구간은 무작위 키 꼴일 때만 더한다(정의의 `url` 은 다리와 같이
    조각을 모두 글에서 지운다). 이름표 없는 질의 값은 어느 주소에서든 글에서 지우고 무작위 키 꼴이면 자격이다."""
    from urllib.parse import parse_qsl, unquote_plus

    if not isinstance(value, str):
        return
    _redact_forms(out, value, REDACT_PIECE_MIN, False)
    try:
        parts = urlsplit(value)
        segments = [seg for seg in parts.path.split("/") if seg]
        query = parse_qsl(parts.query) + parse_qsl(parts.fragment)
        user, password = parts.username, parts.password
    except ValueError:
        return
    if password:
        _redact_forms(out, password, REDACT_PIECE_MIN, True)
        _sensitive(out, password, True)                                   # 주소의 암호는 온전한 칸이다 - 짧아도 `guard`(R6-B 2)
    raw = _RAW_USERINFO.match(value)                                      # 싸지 않은 `/` · `?` · `#` 가 든 암호(`postgres://u:ab/cd@h`) - `urlsplit` 은 그것을 경로로 읽는다
    if raw and any(mark in raw.group(1) for mark in "/?#"):
        _redact_forms(out, raw.group(1), REDACT_PIECE_MIN, True)
        _sensitive(out, raw.group(1), True)
    # 질의 · 조각의 짝을 정의에 적힌 그대로의 꼴로도 읽는다(R6-B 2) - `parse_qsl` 은 푼 꼴만 내고 다시 싼 꼴은 대문자 hex 라, `%2f` 처럼 적힌 값을 앱이 그대로
    # 되비추면 모은 꼴 어디에도 맞지 않았다. 그대로의 꼴은 `_redact_forms` 가 푼 꼴 · 다시 싼 꼴도 더한다
    for chunk in re.split(r"[&;]", parts.query) + re.split(r"[&;]", parts.fragment):
        name_raw, eq, piece_raw = chunk.partition("=")
        if not eq or not piece_raw:
            continue
        name_plain = unquote_plus(name_raw)
        if _secret_label(name_plain) or _secret_label(name_raw):
            _sensitive(out, piece_raw, _value_label(name_plain))
            _sensitive(out, unquote_plus(piece_raw), _value_label(name_plain))
        else:
            _redact_forms(out, piece_raw, REDACT_PIECE_MIN, None)
    _redact_shaped(out, user)
    for piece in segments:
        if embedded:
            _redact_shaped(out, piece)
        else:
            _redact_forms(out, piece, REDACT_PIECE_MIN, None)
    for name, piece in query:                                             # 이름표 없는 질의 값은 어디의 주소든 글에서 지운다(무작위 키 꼴이면 자격)
        if not _secret_label(name):
            _redact_forms(out, piece, REDACT_PIECE_MIN, None)
    for name, piece in query:
        if _secret_label(name):
            _redact_forms(out, piece, REDACT_PIECE_MIN, True)


def _url_scan(value: str) -> tuple[list[str], int]:
    """글 안의 주소들(옛 정규식 `[A-Za-z][A-Za-z0-9+.\\-]*://[^\\s"'<>]+` 의 `findall` 과 같은 목록)과 그 일의 양 - 구분자마다 그 앞의 스킴 줄을 거꾸로
    한 번, 주소 몸을 앞으로 한 번 본다. 스킴 줄은 `:` · `/` 에서 끊기므로 구분자마다의 줄이 겹치지 않고, 주소 몸 안의 구분자는 건너뛴다 - 일의 양은 글 길이에
    비례한다(시험이 그 수를 센다). 스킴은 그 줄의 첫 글자에서 시작한다(정규식의 가장 왼쪽 맞춤과 같다)."""
    found: list[str] = []
    work, floor, sep = 0, 0, value.find("://")
    while sep != -1:
        work += 1
        start = sep
        while start > floor and value[start - 1] in _SCHEME_CHARS:
            start -= 1
            work += 1
        letter = next((i for i in range(start, sep) if value[i].isascii() and value[i].isalpha()), None)
        work += (letter - start + 1) if letter is not None else (sep - start)
        body = _URL_BODY.match(value, sep + 3) if letter is not None else None
        if body is not None:
            found.append(value[letter:body.end()])
            work += body.end() - sep
            floor = body.end()
            sep = value.find("://", floor)
        else:
            sep = value.find("://", sep + 1)
    return found, work


def _redact_urls_in(out: _Collected, value: Any) -> None:
    """글(env · 머리 값, 인자) 안의 주소마다 `_redact_url`."""
    if isinstance(value, str) and "://" in value:
        for found in _url_scan(value)[0]:
            _redact_url(out, found, embedded=True)


def _redact_flag_value(out: _Collected, value: str, guard: bool = True) -> None:
    """비밀 꼴 흘림표의 값(`--api-key <값>` · `--api-key=<값>` · 짝 `password=<값>`)과 그 조각은 무엇이든 자격이다 - 경로(`--token-file <경로>`) · 방식 낱말
    (`--auth-mode interactive`) · 흘림표 꼴(`--api-key -hunterword`)도 그렇다. 하드 스톱의 비밀 경로라 `feat/release-stack`(769ad356)의 규칙보다 느슨하게 하지
    않는다(그 규칙이 이 값을 자격으로 읽었다 - 경로 · 낱말을 자격에서 빼는 것은 주인의 승인을 기다린다, D661 「남은 것」). 값이 JSON 이면 그 안의 글과
    숫자도 모두 자격이다(`--credentials '{"key": <값>}'`). 값 전체는 따옴표를 벗긴 꼴로도 모으고(`_sensitive`), `guard` 가 참이면(흘림표가 값 자체를 비밀이라
    말한다 - `--password` 이고 `--token-file` 이 아니다) 8자보다 짧아도 `guard` 에 둔다(R6-B 2)."""
    _redact_forms(out, value, REDACT_PIECE_MIN, True)
    _sensitive(out, value, guard)
    _redact_scheme_value(out, value)
    _redact_pieces(out, value, True)
    _redact_secret_json(out, value, guard)


def _redact_definition(out: _Collected, raw: str) -> None:
    """Custom MCP 정의(키링의 `definition`) - 무엇이 비밀인지는 정의가 말하지 않으므로 꼴로 고른다(merge1 census 1).

    - 머리 · env 값은 모두 글에서 지운다(다리의 결과 거르개와 같다). 이름이 비밀 꼴이면(`_secret_label` - `DB_PASS` · `PGPWD` · `GITHUB_PAT` · `X-Session` …)
      그 값과 조각이 자격이고, 값이 인증 머리의 꼴(`Bearer <값>`)이어도 그렇다. 아니면 무작위 키 꼴인 것만 자격이다. 값 안의 주소(사용자 정보의 암호 · 경로
      구간 · 질의), DSN 꼴의 `이름=값` 짝, 머리 꼴의 글(그 안의 쿠키 짝도), JSON(비밀 꼴 열쇠 밑과 맨 인자처럼 읽는 그 밖의 글 잎 - `_redact_embedded`)도 본다.
    - 정의의 주소(`url`)는 `_redact_url` 이다.
    - 인자마다 그 안의 주소 · `이름=값` 짝 · 머리 꼴의 글(`--header "Authorization: Bearer <값>"`)을 보고, 무작위 키 꼴인 인자(이름표 없는 자리 인자 ·
      흘림표가 무엇이든 그 다음 인자)와 조각은 자격이다 - 경로 꼴의 인자(`_path_like`, 폴더도)와 판 이름은 통째로는 아니고 무작위 키 꼴인 구간만 자격이다.
      비밀 꼴 인자(다리와 같은 낱말이 든 인자 · 비밀 꼴 흘림표 `--pat` · `--pw`)의 `=` 뒤는 자격이고, `=` 가 없으면 인자 자체는 글에서 지우고(다리와 같다) 다음
      인자를 무엇이든 자격으로 지운다(`--api-key <값>` - 다리의 `_bind` 는 그 꼴을 놓친다, D661 「남은 것」). 경로 · 방식 낱말 · 흘림표 꼴의 다음 인자도
      그렇다 - 769ad356 의 규칙이고 하드 스톱의 비밀 경로라 느슨하게 하지 않는다(`_redact_flag_value`).
    - 정의의 나머지(명령 · 패키지 이름 · 흘림표 이름 · 경로)는 비밀이 아니다. 무작위 키 꼴이 아닌 이름표 없는 자리 인자는 알아볼 수 없다(D661 「남은 것」)."""
    try:
        server = json.loads(raw)
    except ValueError:
        _redact_forms(out, raw, REDACT_PIECE_MIN, None)
        return
    if not isinstance(server, dict):
        return
    for container in ("headers", "env"):
        values = server.get(container)
        for name, value in (values.items() if isinstance(values, dict) else ()):
            credential = True if _secret_label(name) or (isinstance(value, str) and _AUTH_SCHEME.match(value)) else None   # `X-Upstream: Bearer <값>` 도
            if credential is True:                                        # 알아본 칸을 먼저, 온전한 값으로(R6-B 2) - 따옴표를 벗긴 꼴 · 방식 낱말 뒤의 자격도
                _sensitive(out, value, _value_label(name))
                _redact_scheme_value(out, value)
            _redact_forms(out, value, REDACT_PIECE_MIN, credential)
            _redact_pieces(out, value, credential)
            _redact_urls_in(out, value)
            _redact_pairs(out, value, credential is True)
            _redact_header(out, value)
            _redact_embedded(out, value)
            if credential is True:
                _redact_secret_json(out, value)
    _redact_url(out, server.get("url"))
    _redact_args(out, server.get("args") if isinstance(server.get("args"), list) else [])


def _redact_args(out: _Collected, args: list, depth: int = 0) -> None:
    """인자 목록(정의의 `args`, JSON 안의 글 목록 · 글 잎 - `_redact_leaves`)의 규칙 - `_redact_definition` 의 셋째 항목이다. `depth` 는 JSON 안의 깊이다."""
    for index, arg in enumerate(args):
        if not isinstance(arg, str):
            continue
        _redact_urls_in(out, arg)
        _redact_pairs(out, arg)
        _redact_header(out, arg)                                          # `Authorization: Bearer <값>`(mcp-remote 의 `--header` 꼴) - 머리 값과 그 조각은 자격이다
        _redact_shaped(out, arg)
        _redact_embedded(out, arg, depth)                                 # `--config '{"braveApiKey": <값>}'` - 인자 자체가 JSON 이다
        _redact_embedded(out, arg.partition("=")[2], depth)               # `--config={"apiKey": <값>}`
        flag, colon, attached = arg.partition(":")
        if arg.startswith("-") and colon and "=" not in flag:            # `--token:<값>` · `-H:Authorization: Bearer <값>` - 콜론으로 붙인 흘림표의 값(R6-B 2)
            if _secret_label(flag):
                _redact_flag_value(out, attached, _value_label(flag))
            _redact_header(out, attached)
            _redact_pairs(out, attached)
            _redact_embedded(out, attached, depth)
        if not (_REDACT_ARG.search(arg) or (arg.startswith("-") and _secret_label(arg.partition("=")[0]))):
            continue
        if "=" in arg:                                                    # `--api-key=<값>`
            label = arg.partition("=")[0]
            _redact_flag_value(out, arg.partition("=")[2], label.startswith("-") and _value_label(label))
            continue
        _redact_forms(out, arg, REDACT_PIECE_MIN, None)                   # 다리와 같이 이름표 자체도 글에서 지운다 - 무작위 키 꼴이면(경로여도) 자격이다(769ad356 과 같다)
        _redact_pieces(out, arg, None)
        following = args[index + 1] if index + 1 < len(args) else None   # `--api-key <값>` · `--pat <값>` - 값이 다음 인자다(비밀 꼴 경로의 다음 인자 · 흘림표 꼴도 같다)
        if isinstance(following, str):
            _redact_flag_value(out, following, arg.startswith("-") and ":" not in arg and _value_label(arg))


def _redact_json(out: _Collected, value: Any, key: str = "", depth: int = 0) -> None:
    """JSON 칸(OAuth 토큰 · client 자격)에서 이름이 비밀 꼴인 열쇠의 글 값 - 그 꼴(`access_token` · `refresh_token` · `client_secret` …)은 짧아도 지운다.
    `PARSE_DEPTH_MAX` 보다 깊으면 `_Uncoverable` 이다(R6-B 2 - 전에는 16 에서 조용히 멈췄다)."""
    if depth > PARSE_DEPTH_MAX:
        raise _Uncoverable()
    if isinstance(value, dict):
        for name, item in value.items():
            _redact_json(out, item, str(name), depth + 1)
    elif isinstance(value, list):
        for item in value:
            _redact_json(out, item, key, depth + 1)
    elif isinstance(value, str) and _REDACT_JSON_KEY.search(key):
        _redact_forms(out, value, 1, True)
        _redact_pieces(out, value, True)


# ── 갈아 끼운 자격의 지우기 이력(R6-B 1, R7-B N1) ───────────────────────────────────────
# 다리는 한 세대 동안 처음 발견한 도구의 설명 · 스키마를 들고 있다가 그대로 다시 내놓는다(`app_server` 의 `Link.tools` - 하드 스톱이라 고치지 않는다). 그 세대 안에서
# 자격이 갈렸으면(OAuth 새로 고침 · 다시 로그인 · Custom 정의 고침 - 모두 `commit_secret` 하나를 지나고 세대를 올리지 않는다) 그 도구 목록은 지금 키링에 없는 값을
# 품을 수 있다. 그래서 갈아 끼운 값을 같은 키링의 칸(`scrub.<n>`)에 지우기만을 위해 남기고 그 목록(`scrub.meta` - 세대 · 칸마다의 원래 칸 이름 · 넘침 표지)을 둔다.
# 세대가 바뀌면(다리가 도구를 새로 짓는다) 읽는 쪽은 옛 세대의 이력을 읽지 않고, 세대를 올린 저장 뒤의 정리와 다음 확정이 그 칸을 지운다.
#
# 칸은 `SCRUB_HISTORY_MAX` 개까지이고 칸을 덮어쓰지 않는다(R7-B N1). 다 찼으면 먼저 그 앱의 넘침 표지(`overflow`)를 키링에 쓰고 더 담지 않는다 - 표지가
# 쓰인 뒤에야 부르는 쪽이 새 값을 쓴다. 표지가 선 동안 중계는 그 앱의 도구를 모두 빼고 호출을 거절한다(`Redactions.overflow`, R8-B P1).
# 표지는 그 세대의 것이라 세대가 바뀌면(도구를 새로 발견한다) 이력과 함께 사라진다. 순서는 시각에 기대지 않는다 - 덮어쓰지 않으니 고를 칸이 없다(전의
# `time.time()` 은 시계가 뒤로 가면 순서가 틀렸다). 목록과 칸이 어긋나면(목록을 읽지 못한다 · 목록의 칸이 없다 · 목록에 없는 칸이 있다) 읽는 쪽도 쓰는 쪽도
# 넘친 것으로 친다. 값은 지우는 데만 쓰고 다리 · 화면 · 파일에 내보내지 않는다.
#
# 이력은 다리가 들고 있는 도구 목록 때문에만 둔다. 그래서 그 에이전트의 Chat 다리가 하나도 없는 때에 중계가 비운다(`redaction_values(forget=True)`, D867) - 한 시간마다
# 토큰을 새로 받는 앱은 세대가 바뀌지 않은 채 열여섯 번을 넘기므로, 비우지 않으면 며칠 만에 넘침 표지가 서서 다시 연결할 때까지 Chat 에서 멈춘다.
SCRUB_HISTORY_MAX = 16
_SCRUB_META = "scrub.meta"
_SCRUB_PREFIX = "scrub."


def _scrub_meta(secrets: Any, agent: str, app: str) -> tuple[Optional[dict], bool]:
    """이력 목록과 그것을 읽었는가 - 없으면 `(None, True)`, 꼴이 틀렸으면(전의 꼴 `lost` · `at` 도) `(None, False)`."""
    raw = secrets.get(agent, app, _SCRUB_META)
    if raw is None:
        return None, True
    try:
        meta = json.loads(raw)
        if (isinstance(meta, dict) and type(meta.get("generation")) is int and meta["generation"] >= 0
                and isinstance(meta.get("slots"), dict) and type(meta.get("overflow")) is bool and all(
                    isinstance(slot, str) and slot.isdigit() and isinstance(entry, dict) and isinstance(entry.get("field"), str)
                    for slot, entry in meta["slots"].items())):
            return meta, True
    except ValueError:
        pass
    return None, False


def _history_slots(names: Any) -> set[str]:
    """키링 색인의 이름 가운데 이력 칸(`scrub.<n>`)의 번호."""
    return {name[len(_SCRUB_PREFIX):] for name in names or () if name.startswith(_SCRUB_PREFIX) and name != _SCRUB_META}


def _drop_scrub_history(secrets: Any, agent: str, app: str) -> None:
    """그 (에이전트, 앱)의 이력 칸을 모두 지운다 - 색인에 적힌 `scrub.*` 칸 전부와 목록에 적힌 칸."""
    meta, readable = _scrub_meta(secrets, agent, app)
    names = {_SCRUB_PREFIX + slot for slot in (meta or {}).get("slots", {})}
    names |= {name for name in secrets.fields(agent, app) if name.startswith(_SCRUB_PREFIX)} if hasattr(secrets, "fields") else set()
    if meta is not None or not readable:
        names.add(_SCRUB_META)
    for name in sorted(names - {_SCRUB_META}) + sorted(names & {_SCRUB_META}):  # 목록은 마지막에 - 끊겨도 남은 칸을 목록이 가리킨다
        secrets.delete(agent, app, name)


def _purge_scrub_history(agent: str, apps: list[str]) -> None:
    """세대를 올린 기록을 저장한 뒤(잠금 안) - 그 앱들의 옛 세대 이력을 키링에서 지운다(R7-B N4: 되돌리기 · 범위 바꾸기가 세대만 올리고 이력을 남겨 두었다).
    실패해도 올리지 않는다 - 읽는 쪽은 기록의 세대보다 앞 세대의 이력을 읽지 않고(`_collect_history`), 다음 확정(`_remember_replaced` · `_purge_stale_scrub_history`)과
    다음 세대 올림이 남은 칸을 다시 지운다."""
    try:
        store = _secrets()
    except Exception:
        return
    for app in apps:
        try:
            _drop_scrub_history(store, agent, app)
        except Exception:
            continue


def _purge_stale_scrub_history(secrets: Any, agent: str, app: str, generation: int) -> None:
    """`commit_secret` 의 잠금 안에서 앞 값이 없는 첫 새 로그인(또는 같은 값 재확정)일 때 - 이전 세대(`meta["generation"] < generation`)의 실패한 정리가 남긴
    이력을 지운다(R8-B P2). 현재 세대의 이력(예: 기록 저장이 실패한 범위 바꾸기가 남긴 것)은 건드리지 않는다. 실패해도 본 로그인을 깨지 않는다."""
    try:
        meta, readable = _scrub_meta(secrets, agent, app)
        if readable and meta is not None and meta["generation"] < generation:
            _drop_scrub_history(secrets, agent, app)
    except Exception:
        pass


def _remember_replaced(secrets: Any, agent: str, app: str, field: str, previous: str, generation: int) -> None:
    """`commit_secret` · 범위 바꾸기의 잠금 안에서 - 갈아 끼우거나 지우는 값(`previous`)을 이 세대(`generation`)의 이력에 둔다. 앞 세대의 이력이면 먼저 지운다.
    칸을 덮어쓰지 않는다: 다 찼거나 목록과 칸이 어긋났으면 넘침 표지를 쓰고 담지 않는다(R7-B N1). 키링이 쓰지 못하면 그대로 올린다(부르는 쪽은 새 값을 쓰지
    않는다 - 이력에도 표지에도 없는 값으로 갈지 않는다)."""
    meta, readable = _scrub_meta(secrets, agent, app)
    # 색인이 없는 저장소(시험의 가짜)는 목록 밖의 칸을 알 수 없다 - 목록의 칸이 있는 것으로 친다
    present = _history_slots(secrets.fields(agent, app)) if hasattr(secrets, "fields") else set((meta or {}).get("slots", {}))
    if meta is not None and meta["generation"] != generation:
        _drop_scrub_history(secrets, agent, app)
        meta, readable, present = None, True, set()
    if meta is None and readable and not present:
        meta = {"generation": generation, "slots": {}, "overflow": False}
    elif meta is None or present != set(meta["slots"]):
        # 목록과 칸이 어긋났다 - 무엇을 잃었는지 모른다. 남은 칸을 모두 이 세대의 칸으로 적고 넘침 표지를 세운다(담지 않는다)
        listed = (meta or {}).get("slots", {})
        secrets.put(agent, app, _SCRUB_META, json.dumps({"generation": generation, "overflow": True,
                                                        "slots": {slot: listed.get(slot, {"field": field})
                                                                  for slot in sorted(present) if slot.isdigit()}}))
        return
    if meta["overflow"]:
        return                                                             # 이미 넘쳤다 - 표지가 서 있으니 더 담지 않는다
    slot = next((str(n) for n in range(SCRUB_HISTORY_MAX) if str(n) not in meta["slots"]), None)
    if slot is None:                                                       # 다 찼다 - 칸을 덮어쓰지 않고 표지를 먼저 쓴다
        meta["overflow"] = True
        secrets.put(agent, app, _SCRUB_META, json.dumps(meta))
        return
    secrets.put(agent, app, _SCRUB_PREFIX + slot, previous)               # 칸을 먼저 - 끊기면 목록에 없는 칸이 남고 읽는 쪽이 넘친 것으로 친다
    meta["slots"][slot] = {"field": field}
    secrets.put(agent, app, _SCRUB_META, json.dumps(meta))


def _collect_field(out: _Collected, name: Optional[str], value: str) -> None:
    """키링 칸 하나의 값을 모은다 - `definition` 은 정의의 규칙, JSON 은 비밀 꼴 열쇠, 그 밖은 값 전체와 조각. 칸 이름을 모르면(`None`) 세 규칙을 모두 쓴다."""
    if name in ("definition", None):
        _redact_definition(out, value)
        if name == "definition":
            return
    try:
        doc = json.loads(value)
    except ValueError:
        doc = None
    if isinstance(doc, (dict, list)):
        _redact_json(out, doc)
    else:
        _redact_forms(out, value, 1, True)
        _redact_pieces(out, value, True)


def _collect_history(out: _Collected, store: Any, agent: str, app: str, names: list[str], generation: int, field: str) -> bool:
    """그 (에이전트, 앱)의 지우기 이력을 모으고 넘쳤는가를 돌려준다 - 목록의 넘침 표지, 또는 목록과 칸이 어긋났다(목록을 읽지 못한다 · 목록의 칸이 없다 · 목록에
    없는 칸이 있다 - 그 칸도 그 앱의 칸 이름 `field` 의 규칙으로 모은다). 목록의 세대가 기록의 세대(`generation`)보다 앞이면 읽지 않는다(R7-B N4) - 세대가
    바뀌면 다리가 도구를 새로 지으므로 옛 세대의 값을 품은 데운 목록이 없다(그 칸은 다음 쓰개가 지운다). 기록을 이 칸들보다 먼저 읽으므로 목록의 세대가 더 뒤일
    수는 있다 - 그때는 읽는다. 쓰개의 차례(칸 → 목록 → 자격 칸)와 읽는 차례(자격 칸 → 목록 → 칸)가 엇갈려, 한 확정과 겹친 읽기도 갈린 값을 자격 칸이나 이력
    가운데 한 곳에서 본다."""
    meta, readable = _scrub_meta(store, agent, app)
    if meta is not None and meta["generation"] < generation:
        return False
    slots = (meta or {}).get("slots", {})
    overflow = not readable or bool((meta or {}).get("overflow"))
    for slot, entry in slots.items():
        value = store.get(agent, app, _SCRUB_PREFIX + slot)
        if isinstance(value, str) and value:
            _collect_field(out, entry["field"], value)
        else:
            overflow = True                                                # 목록의 칸이 없다 - 그 값을 잃었다
    for slot in sorted(_history_slots(names) - set(slots)):
        overflow = True                                                    # 목록에 없는 칸 - 목록과 칸이 어긋났다
        value = store.get(agent, app, _SCRUB_PREFIX + slot)
        if isinstance(value, str) and value:
            _collect_field(out, field, value)
    return overflow


def redaction_values(agent: str, *, custom: bool = True, forget: bool = False) -> Redactions:
    """그 에이전트의 앱 연결이 쥔 비밀 값들(`Redactions` - 글에서 지울 값 · 그 가운데 자격) - 엔진 Chat 의 중계(`chat_engine_apps`)가 앱의 도구 목록 · 호출 결과를
    엔진에 넘기기 전에 지우는 목록이다(R3-660 1). 값은 어디에도 내보내지 않는다(돌려준 집합은 지우고 견주는 데만 쓴다).

    자격이 있는 연결(Custom 이거나 `credential` 이 `none` 이 아니다)만 키링을 읽는다 - 그런 연결이 없으면 키링을 부르지 않는다(자격 없는 앱만 둔 에이전트는 키링이
    없는 판에서도 그대로 돈다). 칸은 색인(`app_secrets.fields`)대로 모두 읽는다: Custom 정의는 다리와 같은 자리를(`_redact_definition`), 다른 JSON 칸은 이름이 비밀
    꼴인 열쇠의 값을, 그 밖의 칸(베어러 · 비밀 머리 · env)은 값 전체와 그 조각을 지운다 - 정의 밖의 칸은 모두 자격이다. OAuth 칸의 JSON 은 `app_oauth` 가 쓰는 꼴이지만
    여기서는 그 꼴에 기대지 않고 이름표로만 고른다. 기록이나 키링을 읽지 못하면 `AppError`(503) - 무엇을 지울지 모르면 부르는 쪽이 아무것도 넘기지 않는다.

    `custom` 이 거짓이면 Custom 연결의 정의는 읽지 않는다(R7-B, D661 「R7-B 뒤」 - 이 판에서 Chat 의 중계는 Custom 앱을 엔진에 넘기지 않으므로 그 정의를 지울
    값으로 읽지 않는다. 그래서 정의의 짧은 비밀(`guard`)과 파싱 예산이 다른 앱의 목록 · 결과에 닿지 않는다). 수집기 자체(`_redact_definition`)는 그대로다.
    `custom` 칸에는 어느 쪽이든 그 기록의 Custom 앱 id 가 든다 - 중계가 그 앱의 도구를 빼고 그 이름의 호출을 거절한다.

    `forget` 이 참이면 읽기 전에 같은 잠금 안에서 읽을 앱들의 지난 자격(이력과 넘침 표지)을 키링에서 지운다(D867). 그 에이전트의 Chat 다리가 하나도 없고 이 읽기가
    끝날 때까지 새로 뜨지도 않음을 부르는 쪽이 지킨다(`chat_engine_apps._first_read`) - 지난 값으로 지은 도구 목록이 어디에도 없어야 한다. 지우다 끊기면 `AppError`
    이고, 남은 칸은 목록과 어긋나 넘친 것으로 읽힌다(닫힌 쪽) - 다음에 다시 지운다."""
    def _snapshot(rec: dict) -> tuple[str, frozenset[str], frozenset[tuple[str, int]], frozenset[tuple[str, int]], list[dict]]:
        raw_gens = rec.get("generations", {})
        rid = str(rec["record_id"]) if rec["connections"] or raw_gens else ""
        cust = frozenset(c["app"] for c in rec["connections"]
                         if isinstance(c, dict) and isinstance(c.get("app"), str) and c.get("source") == "custom")
        active_gens = frozenset((c["app"], int(raw_gens.get(c["app"], 0))) for c in rec["connections"]
                                if isinstance(c, dict) and isinstance(c.get("app"), str) and c.get("source") != "custom")
        all_g = frozenset((app, int(gen)) for app, gen in raw_gens.items() if isinstance(app, str))
        needed = [c for c in rec["connections"]
                  if isinstance(c, dict) and isinstance(c.get("app"), str) and
                  ((custom and c.get("source") == "custom") or
                   (c.get("source") != "custom" and str(c.get("credential") or "none") != "none"))]
        return rid, cust, active_gens, all_g, needed

    record = read(agent)
    rec_id, customs, gens, all_gens, needs = _snapshot(record)
    out = _Collected()
    if not needs:
        return Redactions(frozenset(), frozenset(), custom=customs, generations=gens, record_id=rec_id, all_generations=all_gens)
    store = _secrets()
    overflow: set[str] = set()
    oauth_apps: list[str] = []
    try:
        # `read(agent)` 와 에이전트 소유 키링 읽기를 같은 `store.lock(agent)` 안에서 묶어 동시 변경(`close` · `patch` · `restore`)과의 엇갈림을 막는다.
        with store.lock(agent):
            record = read(agent)
            rec_id, customs, gens, all_gens, needs = _snapshot(record)
            for connection in needs:
                app = connection["app"]
                names = list(store.fields(agent, app))
                if forget and any(name.startswith(_SCRUB_PREFIX) for name in names):
                    _drop_scrub_history(store, agent, app)
                    names = list(store.fields(agent, app))
                for name in names:
                    if name.startswith(_SCRUB_PREFIX):                    # 지우기 이력은 아래에서 그 원래 칸의 규칙으로 읽는다
                        continue
                    value = store.get(agent, app, name)
                    if isinstance(value, str) and value:
                        _collect_field(out, name, value)
                # 이 세대 동안 갈아 끼운 값(R6-B 1) - 다리가 들고 있는 도구 목록은 그 값으로 지었을 수 있다. 넘쳤으면 그 앱을 적는다(R7-B N1)
                field = "definition" if connection.get("source") == "custom" else _credential_field(connection)
                if _collect_history(out, store, agent, app, names, int(record["generations"].get(app, 0)), field):
                    overflow.add(app)
                if str(connection.get("credential") or "").startswith("oauth"):
                    oauth_apps.append(app)
        # 전역 OAuth client 자격(`APP_CLIENT`)은 에이전트 잠금을 놓은 뒤에 읽어 잠금 중첩을 두지 않는다.
        for app in oauth_apps:
            for name in list(store.fields(store.APP_CLIENT, app)):
                if name.startswith(_SCRUB_PREFIX):
                    continue
                value = store.get(store.APP_CLIENT, app, name)
                if isinstance(value, str) and value:
                    _collect_field(out, name, value)
    except AppError:
        raise
    except Exception:                                                   # 키링을 못 읽었다(저장소 없음 · 잠금 시간 · 꼴) 또는 알아본 칸을 다 읽지 못했다(`_Uncoverable`) - 무엇을 지울지 모른다
        raise AppError("Secure storage is not available on this computer", 503) from None
    return Redactions(frozenset(out.text), frozenset(out.names), frozenset(out.guard), frozenset(overflow), customs, gens, rec_id, all_gens)
