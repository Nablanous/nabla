"""Hermes 개인 에이전트 연결(P1-A · P3) — 클릭 몇 번으로 Hermes 를 Nabla 개인 에이전트로 잇고 검증한다.

- **종료 코드 0 을 성공으로 믿지 않는다.** Hermes v0.20.2 의 `hermes mcp add` 는 연결 실패 · 취소(`Cancelled.`) ·
  `Save config anyway?` 뒤에도 종료 코드 0 으로 끝난다. 출력에 실패 표지가 없고, `config.yaml` 을 독립적으로 다시 읽어
  `mcp_servers.nabla` 가 기대한 명령 · 인자 · 켜짐 상태로 실제로 기록됐을 때만 성공으로 본다. 실패하면 `config.yaml`
  원본을 되돌린다.
- **비밀을 읽거나 찍지 않는다.** `.env` · `auth.json` · 토큰 원문은 건드리지 않는다. 자식 프로세스는 `clean_env` 로
  환경을 벗기고 `HERMES_YOLO_MODE` · `HERMES_ACCEPT_HOOKS` 도 뺀다.
- **코어 독립(D663).** `backend.mcp` 를 맨 위에서 import 하지 않는다.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import yaml

from backend import atomic_io, connection_reach, harness_catalog, reports, roster, tasks
from backend._winexec import UnsafeShimError
from backend.executor.adapters.cli_common import clean_env, run_sync, strip_ansi
from backend.hermes_import import discovery

log = logging.getLogger("nabla.hermes_connect")

MCP_SERVER_NAME = "nabla"
DEFAULT_CONNECTION_ID = "hermes"
DEFAULT_SERVER_ORIGIN = "http://127.0.0.1:8000"
_SAFE_PROFILE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HERMES_ADD_TIMEOUT_S = 30.0
_HERMES_REMOVE_TIMEOUT_S = 20.0
_FAILURE_MARKERS = (
    "\u2717",               # ✗
    "failed to connect",
    "connection failed",
    "cancelled",
    "canceled",
    "save config anyway",
    "traceback (most recent call last)",
)
_SUCCESS_MARKERS = (
    "\u2713 saved",         # ✓ Saved
    "\u2713 connected",     # ✓ Connected
)
_FALSE_WORDS = frozenset({"0", "false", "no", "off"})


class HermesConnectError(Exception):
    """사람에게 그대로 보일 짧은 제목 · 안내 · 복구 동작과 HTTP 상태."""

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        guidance: str,
        *,
        action: str = "retry",
        detail: str = "",
    ) -> None:
        super().__init__(title)
        self.status = status
        self.code = code
        self.title = title
        self.guidance = guidance
        self.action = action
        self.detail = detail

    def body(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "title": self.title,
            "guidance": self.guidance,
            "action": self.action,
        }
        if self.detail:
            payload["detail"] = self.detail
        return {"error": payload, "detail": self.title}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hermes_bin(which: Callable[[str], Optional[str]] = shutil.which) -> Optional[str]:
    return which("hermes")


def _active_profile_name(root: Path) -> Optional[str]:
    marker = root / "active_profile"
    try:
        if marker.is_file() and not marker.is_symlink():
            raw = marker.read_text(encoding="utf-8").strip().lower()
            if raw and raw != "default" and _SAFE_PROFILE.fullmatch(raw):
                return raw
    except OSError:
        return None
    return None


def _native_profiles(detect_fn: Callable[..., dict[str, Any]] = discovery.detect) -> list[dict[str, Any]]:
    data = detect_fn()
    rows = [p for p in data.get("profiles") or [] if p.get("host") == "native" and not p.get("error")]
    active = None
    for root in discovery.roots():
        active = _active_profile_name(root)
        if active:
            break
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for p in rows:
        name = str(p.get("profile") or "").strip()
        home = str(p.get("home") or "").strip()
        if not name or not home or home in seen:
            continue
        seen.add(home)
        out.append({
            "id": p.get("id") or discovery.profile_id(p),
            "name": name,
            "home": home,
            "active": bool(active and name.lower() == active),
            "named": discovery.is_named_profile(p),
            "job_count": len(p.get("jobs") or []),
        })
    return out


def _pick_profile(profiles: list[dict[str, Any]], requested: Optional[str] = None) -> Optional[dict[str, Any]]:
    if requested:
        wanted = requested.strip().lower()
        for p in profiles:
            if p["name"].lower() == wanted or p["id"] == requested.strip():
                return p
        return None
    for pred in (
        lambda p: p["active"],
        lambda p: p["name"].lower() == "personal",
        lambda p: p["named"],
        lambda p: True,
    ):
        found = next((p for p in profiles if pred(p)), None)
        if found is not None:
            return found
    return None


def _load_yaml_dict(path: Path) -> Optional[dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > 2 * 1024 * 1024:
        return None
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return None
    return parsed if isinstance(parsed, dict) else ({} if parsed is None else None)


def _entry_enabled(spec: dict[str, Any]) -> bool:
    val = spec.get("enabled", True)
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() not in _FALSE_WORDS


def _read_nabla_mcp_spec(profile_home: Path) -> Optional[dict[str, Any]]:
    doc = _load_yaml_dict(profile_home / "config.yaml")
    if not isinstance(doc, dict):
        return None
    servers = doc.get("mcp_servers")
    if not isinstance(servers, dict):
        return None
    spec = servers.get(MCP_SERVER_NAME)
    return spec if isinstance(spec, dict) else None


def verify_mcp_config(
    profile_home: Path,
    *,
    expected_connection: str,
    expected_command: Optional[str] = None,
    expected_args: Optional[list[str]] = None,
) -> tuple[bool, str]:
    """`config.yaml` 을 독립적으로 읽어 `mcp_servers.nabla` 가 기대대로 설정됐는지 증명한다."""
    spec = _read_nabla_mcp_spec(profile_home)
    if spec is None:
        return False, "Nabla entry was not found in Hermes configuration."
    if not _entry_enabled(spec):
        return False, "Nabla entry in Hermes configuration is disabled."
    cmd = spec.get("command")
    args = spec.get("args")
    if not isinstance(cmd, str) or not cmd.strip() or not isinstance(args, list):
        return False, "Nabla entry in Hermes configuration is incomplete."
    arg_strs = [str(a) for a in args]
    if expected_command is not None and cmd.strip() != expected_command:
        return False, "Nabla command in Hermes configuration does not match."
    if expected_args is not None and arg_strs != expected_args:
        return False, "Nabla arguments in Hermes configuration do not match."
    if "--connection" not in arg_strs:
        return False, "Nabla connection flag is missing from Hermes configuration."
    idx = arg_strs.index("--connection")
    if idx + 1 >= len(arg_strs) or arg_strs[idx + 1] != expected_connection:
        return False, "Hermes points to a different Nabla connection."
    return True, ""


def _bridge_command(
    conn_id: str,
    *,
    server_origin: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> tuple[str, list[str]]:
    """Hermes 가 띄울 Nabla stdio MCP 명령과 인자."""
    nabla_exe = which("nabla")
    if nabla_exe:
        cmd = "nabla"
        args = ["mcp", "--connection", conn_id]
    else:
        cmd = sys.executable
        args = ["-m", "backend.cli", "mcp", "--connection", conn_id]
    origin = _loopback_origin(server_origin)
    if origin and origin != DEFAULT_SERVER_ORIGIN:
        args.extend(["--server", origin])
    return cmd, args


def _loopback_origin(raw: Optional[str]) -> Optional[str]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    parts = urlsplit(raw.strip())
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or not parts.port:
        return None
    return f"http://{parts.hostname}:{parts.port}"


def _active_hermes_connection() -> Optional[dict[str, Any]]:
    conns = tasks.list_connections()
    for preferred in (DEFAULT_CONNECTION_ID,):
        hit = next(
            (c for c in conns if c.get("id") == preferred and c.get("kind") == "personal" and not c.get("revoked_at")),
            None,
        )
        if hit is not None:
            return hit
    return next(
        (c for c in conns if c.get("kind") == "personal" and c.get("service") == "hermes" and not c.get("revoked_at")),
        None,
    )


def _next_connection_id() -> str:
    existing = _active_hermes_connection()
    if existing is not None:
        return str(existing["id"])
    taken = {str(c.get("id")) for c in tasks.list_connections()}
    if DEFAULT_CONNECTION_ID not in taken:
        return DEFAULT_CONNECTION_ID
    for n in range(2, 100):
        candidate = f"{DEFAULT_CONNECTION_ID}-{n}"
        if candidate not in taken:
            return candidate
    raise HermesConnectError(
        409,
        "too_many_connections",
        "Couldn't create a new Hermes connection",
        "Too many old Hermes connections exist. Remove unused ones, then try again.",
    )


def _hermes_roster_agent() -> Optional[dict[str, Any]]:
    agents = roster.list_agents()
    candidates = [a for a in agents if roster.hermes_profile_of_agent(a) or str(a.get("id") or "") == "hermes"]
    if not candidates:
        return None
    candidates.sort(key=lambda a: (a.get("enabled") is False, a.get("id") != "hermes", str(a.get("id") or "")))
    return candidates[0]


def _ensure_hermes_roster_agent() -> Optional[str]:
    existing = _hermes_roster_agent()
    if existing is not None:
        if existing.get("enabled") is False:
            roster.save_agent({**existing, "enabled": True})
        return str(existing["id"])
    try:
        imported = harness_catalog.import_harness("hermes", allow_pty=True, confirm=False)
        agent = imported.get("agent") if isinstance(imported, dict) else None
        if isinstance(agent, dict) and isinstance(agent.get("id"), str):
            return agent["id"]
    except (KeyError, ValueError, OSError):
        log.debug("Could not auto-adopt hermes roster entry during connect", exc_info=True)
    return None


def _chat_has_hermes() -> bool:
    try:
        from backend import chat_engines

        listing = chat_engines.owner_listing()
        for row in listing.get("engines") or []:
            if not isinstance(row, dict):
                continue
            driver = str(row.get("driver") or "").lower()
            iid = str(row.get("instanceId") or "").lower()
            name = str(row.get("name") or "").lower()
            if driver == "hermes" or (driver == "acpregistry" and ("hermes" in iid or "hermes" in name)):
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _hermes_subprocess_env(profile_home: Path) -> dict[str, str]:
    env = clean_env()
    for key in ("HERMES_YOLO_MODE", "HERMES_ACCEPT_HOOKS", "HERMES_SAFE_MODE"):
        env.pop(key, None)
    env["HERMES_HOME"] = str(profile_home)
    return env


def _output_has_failure(output: str) -> bool:
    low = strip_ansi(output).lower()
    return any(marker in low for marker in _FAILURE_MARKERS)


def _output_has_success(output: str) -> bool:
    low = strip_ansi(output).lower()
    return any(marker in low for marker in _SUCCESS_MARKERS)


def _restore_config(config_path: Path, backup: Optional[bytes]) -> None:
    try:
        if backup is None:
            atomic_io.unlink(config_path, missing_ok=True)
        else:
            atomic_io.write_bytes(config_path, backup)
    except OSError:
        log.warning("Could not restore Hermes config.yaml after failed connect")


def _run_hermes_mcp_add(
    hermes_bin: str,
    profile_home: Path,
    command: str,
    args: list[str],
    *,
    conn_id: str,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> None:
    """`hermes mcp add` 를 호출하고 출력과 `config.yaml` 재읽기로 성공을 이중 증명한다.

    종료 코드 0 만으로 절대 성공 처리하지 않는다. 실패 시 변경된 `config.yaml` 을 복원한다.
    """
    config_path = profile_home / "config.yaml"
    if config_path.is_symlink():
        raise HermesConnectError(
            409,
            "config_symlink",
            "Couldn't update Hermes settings",
            "Hermes settings file is a link that Nabla won't overwrite. Replace it with a regular file, then try again.",
        )
    backup: Optional[bytes] = None
    if config_path.is_file():
        try:
            backup = config_path.read_bytes()
        except OSError:
            raise HermesConnectError(
                409,
                "config_unreadable",
                "Couldn't read Hermes settings",
                "Check that Hermes isn't locked by another app, then try again.",
            ) from None

    env = _hermes_subprocess_env(profile_home)
    existing_spec = _read_nabla_mcp_spec(profile_home)
    if existing_spec is not None:
        # 이미 등록된 `nabla` 항목이 있으면 제거 후 새로 등록해 덮어쓰기 프롬프트와 불일치를 막는다.
        _run_hermes_mcp_remove(hermes_bin, profile_home, runner=runner, ignore_missing=True)

    argv = [hermes_bin, "mcp", "add", MCP_SERVER_NAME, "--command", command, "--args", *args]
    run = runner or _run_with_input
    try:
        proc = run(argv, timeout=_HERMES_ADD_TIMEOUT_S, env=env, stdin_text="Y\n")
    except subprocess.TimeoutExpired:
        _restore_config(config_path, backup)
        raise HermesConnectError(
            504,
            "mcp_timeout",
            "Hermes took too long to respond",
            "Hermes didn't finish connecting in time. Wait a moment and try again.",
        ) from None
    except (OSError, UnsafeShimError) as exc:
        _restore_config(config_path, backup)
        raise HermesConnectError(
            502,
            "hermes_exec_failed",
            "Couldn't start Hermes",
            "Make sure Hermes is installed and can run on this computer, then try again.",
            detail=str(exc)[:240],
        ) from None

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    failed_output = _output_has_failure(combined)
    confirmed_output = _output_has_success(combined)
    verified, verify_reason = verify_mcp_config(
        profile_home,
        expected_connection=conn_id,
        expected_command=command,
        expected_args=args,
    )

    if proc.returncode != 0 or failed_output or not confirmed_output or not verified:
        _restore_config(config_path, backup)
        reason = verify_reason if (proc.returncode == 0 and not failed_output and not verified) else ""
        snippet = strip_ansi(combined)[-300:].strip()
        detail = " · ".join(part for part in (reason, snippet) if part)
        raise HermesConnectError(
            502,
            "mcp_register_failed",
            "Couldn't finish connecting Hermes",
            "Hermes didn't confirm the connection. Check that Nabla is running and Hermes isn't busy, then try again.",
            detail=detail,
        )


def _run_hermes_mcp_remove(
    hermes_bin: str,
    profile_home: Path,
    *,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    ignore_missing: bool = False,
) -> None:
    env = _hermes_subprocess_env(profile_home)
    argv = [hermes_bin, "mcp", "remove", MCP_SERVER_NAME]
    run = runner or _run_with_input
    try:
        run(argv, timeout=_HERMES_REMOVE_TIMEOUT_S, env=env, stdin_text="Y\n")
    except (OSError, subprocess.TimeoutExpired, UnsafeShimError):
        if not ignore_missing:
            raise


def _run_with_input(
    argv: list[str],
    *,
    timeout: float,
    env: dict[str, str],
    stdin_text: str = "",
) -> subprocess.CompletedProcess:
    from backend import _winexec

    resolved = _winexec.resolve_argv(argv)
    return subprocess.run(
        resolved,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        creationflags=_winexec.NO_WINDOW,
    )


def connect_status(
    *,
    which: Callable[[str], Optional[str]] = shutil.which,
    detect_fn: Callable[..., dict[str, Any]] = discovery.detect,
    cached_only: bool = False,
) -> dict[str, Any]:
    """Hermes 개인 에이전트 연결 상태(읽기 전용, 모델 호출 없음)."""
    installed = bool(_hermes_bin(which))
    profiles = _native_profiles(detect_fn) if installed else []
    selected = _pick_profile(profiles)
    conn = _active_hermes_connection()
    conn_id = str(conn["id"]) if conn else None
    personal = reports.get_agent(conn_id) if conn_id else None
    roster_agent = _hermes_roster_agent()

    mcp_ok = False
    if installed and selected and conn_id:
        mcp_ok, _ = verify_mcp_config(Path(selected["home"]), expected_connection=conn_id)

    connected = bool(installed and conn is not None and personal is not None and mcp_ok)
    if not installed:
        state = "not_installed"
    elif connected:
        state = "connected"
    elif conn is not None or personal is not None:
        state = "partial"
    else:
        state = "not_connected"

    allowed = list(connection_reach.allow(conn).get("agents") or [])
    return {
        "installed": installed,
        "state": state,
        "connected": connected,
        "mcp_configured": mcp_ok,
        "connection_id": conn_id,
        "personal_agent_id": personal["id"] if personal else None,
        "roster_agent_id": roster_agent["id"] if roster_agent else None,
        "selected_profile": selected["name"] if selected else None,
        "profiles": [
            {"id": p["id"], "name": p["name"], "active": p["active"], "job_count": p["job_count"]}
            for p in profiles
        ],
        "allowed_agents": allowed,
        # 설치 표 갱신은 계정 확인을 깨우는 Chat 목록을 읽지 않는다.
        **({} if cached_only else {"chat_ready": _chat_has_hermes()}),
    }


def connect_hermes(
    *,
    profile: Optional[str] = None,
    server_origin: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    detect_fn: Callable[..., dict[str, Any]] = discovery.detect,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> dict[str, Any]:
    """Hermes 를 Nabla 개인 에이전트로 연결하고 검증된 상태만 돌려준다."""
    hermes_bin = _hermes_bin(which)
    if not hermes_bin:
        raise HermesConnectError(
            409,
            "not_installed",
            "Hermes isn't installed on this computer",
            "Install Hermes first, then return here to connect it.",
            action="install",
        )

    profiles = _native_profiles(detect_fn)
    chosen = _pick_profile(profiles, requested=profile)
    if chosen is None:
        raise HermesConnectError(
            409,
            "profile_missing",
            "Hermes isn't set up yet",
            "Open Hermes once to finish its setup, then try connecting again.",
        )

    profile_home = Path(chosen["home"])
    if not profile_home.is_dir():
        raise HermesConnectError(
            409,
            "profile_missing",
            "Hermes profile folder wasn't found",
            "Open Hermes once to finish its setup, then try connecting again.",
        )

    roster_agent_id = _ensure_hermes_roster_agent()
    conn_id = _next_connection_id()
    existing_conn = tasks.get_connection(conn_id)
    # 에이전트를 골라 두지 않은 연결은 이 PC 의 에이전트 · 팀 · 프로젝트를 모두 쓴다(D813). 골라 둔 연결은 그대로다
    existing_allow = dict((existing_conn or {}).get("allow") or {})
    if not existing_allow.get("agents"):
        existing_allow.setdefault("all", True)
    elif roster_agent_id in existing_allow["agents"]:
        existing_allow["agents"] = [a for a in existing_allow["agents"] if a != roster_agent_id]

    existing_can = dict((existing_conn or {}).get("can") or {"threads": True})
    can = {
        **existing_can,
        "report": True,
        "chat_operate": True,
        "team_drafts": True,
        "memory_read": True,
        "memory_write": True,
        "library": True,
        "apps_request": True,
        "routines": True,
    }
    allow = {
        **existing_allow,
        "max_permission": existing_allow.get("max_permission") if existing_allow.get("max_permission") in ("plan", "edits") else "plan",
    }

    try:
        tasks.put_connection(
            conn_id,
            {"kind": "personal", "service": "hermes", "transport": "stdio", "can": can, "allow": allow},
            session=True,
            said="Connected Hermes personal agent",
        )
    except tasks.TaskError as exc:
        raise HermesConnectError(
            409,
            "connection_failed",
            "Couldn't save the Hermes connection",
            "Try again. If this keeps happening, disconnect the old Hermes entry first.",
            detail=str(exc),
        ) from None

    cmd, args = _bridge_command(conn_id, server_origin=server_origin, which=which)
    _run_hermes_mcp_add(
        hermes_bin,
        profile_home,
        cmd,
        args,
        conn_id=conn_id,
        runner=runner,
    )

    existing_personal = reports.get_agent(conn_id)
    duties = list((existing_personal or {}).get("duties") or [])
    personal_body: dict[str, Any] = {
        "name": "Hermes",
        "service": "hermes",
        "connection": conn_id,
        "duties": duties,
    }
    if roster_agent_id:
        personal_body["runtime_agent"] = roster_agent_id
    try:
        reports.put_agent(conn_id, personal_body, now=_now())
    except reports.ReportError as exc:
        raise HermesConnectError(
            409,
            "personal_agent_failed",
            "Couldn't register Hermes in Agent Hub",
            "Try again in a moment.",
            detail=str(exc),
        ) from None

    return connect_status(which=which, detect_fn=detect_fn)


def disconnect_hermes(
    *,
    profile: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    detect_fn: Callable[..., dict[str, Any]] = discovery.detect,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> dict[str, Any]:
    """Hermes 연결을 해제하고 Hermes 설정의 Nabla 항목도 정리한다."""
    hermes_bin = _hermes_bin(which)
    profiles = _native_profiles(detect_fn) if hermes_bin else []
    chosen = _pick_profile(profiles, requested=profile)
    if hermes_bin and chosen is not None:
        profile_home = Path(chosen["home"])
        if _read_nabla_mcp_spec(profile_home) is not None:
            _run_hermes_mcp_remove(hermes_bin, profile_home, runner=runner, ignore_missing=True)

    conn = _active_hermes_connection()
    if conn is not None:
        conn_id = str(conn["id"])
        personal = reports.get_agent(conn_id)
        if personal is not None:
            reports.remove_agent(conn_id)
        else:
            tasks.revoke_connection(conn_id)

    return connect_status(which=which, detect_fn=detect_fn)
