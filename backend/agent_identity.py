"""외부 CLI의 표시용 신원. 비밀 필드는 해석·캐시하지 않고 벤더 로그인도 갱신하지 않는다."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import subprocess
import time
from contextlib import closing
from pathlib import Path
from threading import Lock
from typing import Any

from backend.executor.adapters.cli_common import clean_env, no_browser_env, run_sync, strip_ansi
from backend.safepath import child, reserved_device_name

_MAX_BYTES = 1024 * 1024
_STATUS_TTL = 300
_STATUS_LOCK = Lock()
# 명령·경로별 (마지막 조회 시각, 자격 파일 stamp, 표시값). 출력·자격 원문은 남기지 않는다.
_status_cache: dict[tuple[str, str], tuple[float, tuple[int, int] | None, dict]] = {}


def result(email: str | None = None, kind: str = "unknown") -> dict:
    return {"email": email, "identity_kind": "email" if email else kind}


def default_sources() -> dict[str, Path]:
    """usage._identity_sources의 봉인을 함께 쓰는 기본 경로. 여기서는 파일을 열지 않는다."""
    home = Path.home()
    native_hermes = (Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / "hermes"
                     if os.name == "nt" else home / ".hermes")
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share") / "opencode"
    devin = Path(os.environ.get("APPDATA") or home / ".config") / "devin"
    return {"hermes": Path(os.environ.get("HERMES_HOME") or native_hermes) / "auth.json",
            "opencode": Path(os.environ.get("OPENCODE_DB") or data / "opencode.db"),
            "opencode_legacy": data / "auth.json",
            "prime-agent": Path(os.environ.get("PRIME_AGENT_CODING_AGENT_DIR") or home / ".prime/agent") / "auth.json",
            "devin": devin / "credentials.toml",
            "codebuff": home / ".config/manicode/credentials.json"}


def _local(path: Path) -> bool:
    from backend.usage import _blocked_network_path
    return path.is_absolute() and not _blocked_network_path(path)


def _text(path: Path) -> str | None:
    if not _local(path):
        return None
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_BYTES:
            return None
        with path.open(encoding="utf-8") as stream:
            value = stream.read(_MAX_BYTES + 1)
        return value if len(value.encode("utf-8")) <= _MAX_BYTES else None
    except (OSError, ValueError):
        return None


def _json(path: Path) -> dict | None:
    try:
        value = _text(path)
        doc = json.loads(value) if value is not None else None
        return doc if isinstance(doc, dict) else None
    except (ValueError, RecursionError):
        return None


def _email(value: Any) -> str | None:
    from backend.usage import _email_of
    return _email_of(value)


def _combine(rows: list[dict]) -> dict:
    """여러 계정이 섞였으면 하나를 임의로 택하지 않는다."""
    if not rows:
        return result(kind="none")
    emails = {row["email"] for row in rows}
    if len(emails) == 1 and None not in emails:
        return result(next(iter(emails)))
    return result(kind="api_key" if all(row["identity_kind"] == "api_key" for row in rows) else "unknown")


def _argument(args: list, flags: tuple[str, ...]) -> str | None:
    for i, arg in enumerate(args):
        if not isinstance(arg, str):
            continue
        if arg == "--":
            break
        if arg in flags:
            return args[i + 1] if i + 1 < len(args) and isinstance(args[i + 1], str) else ""
        for flag in flags:
            if arg.startswith(flag + "="):
                return arg[len(flag) + 1:]
    return None


def _hermes(source: Path, env: dict, args: list) -> dict:
    home = Path(env.get("HERMES_HOME") or source.parent)
    if not _local(home):
        return result()
    root = home.parent.parent if home.parent.name == "profiles" else home
    profile = _argument(args, ("--profile", "-p"))
    supervised = env.get("HERMES_S6_SUPERVISED_CHILD") or os.environ.get("HERMES_S6_SUPERVISED_CHILD")
    if profile is None and home.parent.name != "profiles" and not supervised:
        profile = (_text(root / "active_profile") or "").strip() or None
    if profile is not None:
        # 이름이 경로로 바뀌지 못하게 벤더의 소문자 프로필 한 조각만 허용한다.
        profile = profile.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", profile) or reserved_device_name(profile):
            return result()
        profiles = child(root, "profiles")
        home = root if profile == "default" else child(profiles, profile) if profiles else None
        if home is None:
            return result()
    provider = _argument(args, ("--provider",))
    if provider is None:
        # 가져오기 탐침의 제한된 YAML 이름 판독기를 재사용한다. 값 확장·벤더 모듈 로드는 없다.
        from backend.hermes_import.probe import config_summary
        provider = config_summary(home)["provider"] or None
    doc = _json(home / "auth.json")
    if doc is None:
        return result()
    provider = provider or doc.get("active_provider")
    pools = doc.get("credential_pool") or {}
    providers = doc.get("providers") or {}
    if not isinstance(pools, dict) or not isinstance(providers, dict):
        return result()
    if provider and not isinstance(provider, str):
        return result()
    # 프로필별 선택 공급자만 읽는다. 다른 프로필·공급자의 메일을 빌려오지 않는다.
    selected = [provider] if provider else sorted(set(pools) | set(providers))
    rows = []
    for name in selected:
        entries = pools.get(name)
        if isinstance(entries, list) and entries:
            for entry in entries:
                if not isinstance(entry, dict):
                    rows.append(result())
                    continue
                kind = entry.get("auth_type")
                # label_from_token가 저장한 이메일만 사용한다. 토큰을 디코드하지 않는다.
                rows.append(result(_email(entry.get("label")) if kind == "oauth" else None,
                                   "api_key" if kind == "api_key" else "unknown"))
        elif isinstance(providers.get(name), dict):
            # singleton OAuth는 계정 신원을 따로 저장하지 않는다.
            rows.append(result())
    return _combine(rows) if rows else result()


def _opencode_db(path: Path) -> dict | None:
    if not _local(path) or not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"account", "account_state"} <= tables:
            row = conn.execute("SELECT email FROM account WHERE id = "
                               "(SELECT active_account_id FROM account_state LIMIT 1)").fetchone()
            if row and _email(row[0]):
                return result(_email(row[0]))
        if "control_account" in tables:
            emails = [_email(row[0]) for row in conn.execute("SELECT email FROM control_account WHERE active=1 LIMIT 33")]
            if len(emails) > 32:
                return result()
            if emails:
                return _combine([result(email) for email in emails])
        if "credential" not in tables:
            return None
        # 허용된 JSON 필드만 SQLite에서 꺼낸다. value나 token 열은 Python으로 옮기지 않는다.
        rows = conn.execute("SELECT json_extract(value, '$.type'), json_extract(value, '$.metadata.email') "
                            "FROM credential WHERE active=1 LIMIT 33").fetchall()
        if len(rows) > 32:
            return result()
        return _combine([result(_email(email) if kind == "oauth" else None,
                                "api_key" if kind == "key" else "unknown") for kind, email in rows])


def _opencode(source: Path, legacy: Path | None, env: dict) -> dict:
    data = Path(env["XDG_DATA_HOME"]) / "opencode" if env.get("XDG_DATA_HOME") else source.parent
    db = Path(env.get("OPENCODE_DB") or data / source.name)
    if not _local(data) or not _local(db):
        return result()
    found = _opencode_db(db)
    if found is not None:
        return found
    path = data / "auth.json" if env.get("XDG_DATA_HOME") else legacy
    doc = _json(path) if path else None
    if doc is None:
        return result()
    # V1의 표준 OAuth 형식에는 메일이 없다. API 키와 OAuth의 구분만 읽는다.
    return _combine([result(kind="api_key" if row.get("type") == "api" else "unknown")
                     for row in doc.values() if isinstance(row, dict)])


def _prime(source: Path, env: dict, args: list) -> dict:
    home = Path(env["PRIME_AGENT_CODING_AGENT_DIR"]) if env.get("PRIME_AGENT_CODING_AGENT_DIR") else source.parent
    if not _local(home):
        return result()
    doc = _json(home / source.name)
    if doc is None:
        return result()
    provider = _argument(args, ("--provider",))
    if provider is None:
        settings = _json(home / "settings.json") or {}
        provider = settings.get("defaultProvider")
    if provider and not isinstance(provider, str):
        return result()
    entries = [doc.get(provider)] if provider else [v for k, v in doc.items() if not k.startswith("mcp:")]
    # Prime의 표준 OAuth 형식은 refresh/access/expires뿐이다. 토큰으로 메일을 추측하지 않는다.
    if provider and not isinstance(doc.get(provider), dict):
        return result()
    return _combine([result(kind="api_key" if entry.get("type") == "api_key" else "unknown")
                     for entry in entries if isinstance(entry, dict)])


def _devin(source: Path, command: str, *, cached_only: bool = False) -> dict:
    if not _local(source):
        return result()
    key = (command, str(source))
    if cached_only:
        # 캐시 항목은 통째로 교체된다. 캐시 전용 경로는 파일 stamp나 조회 락을 기다리지 않는다.
        hit = _status_cache.get(key)
        return dict(hit[2]) if hit else result()
    try:
        st = source.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    with _STATUS_LOCK:
        now = time.monotonic()
        hit = _status_cache.get(key)
        if hit:
            same_stamp = hit[1] == stamp
            if same_stamp and hit[2].get("email"):
                return dict(hit[2])
            if not same_stamp:
                # 캐시 전용 읽기도 감지한 계정 변경 뒤에는 이전 메일을 보지 못하게 한다.
                _status_cache[key] = (hit[0], stamp, result())
            if now - hit[0] < _STATUS_TTL:
                # 파일 변경도 300초 제한을 우회하지 않는다. 이전 계정의 메일은 반환하지 않는다.
                return dict(hit[2]) if same_stamp else result()
        found = result()
        try:
            answer = run_sync([command, "auth", "status"], timeout=5, env=no_browser_env(clean_env()))
            if answer.returncode == 0:
                # 상태 출력의 명시적인 Email 줄만 읽는다. 오류·stdout 원문은 저장하지 않는다.
                for line in strip_ansi(answer.stdout).splitlines():
                    match = re.fullmatch(r"\s*(?:User )?Email\s*:\s*(.*?)\s*", line, re.I)
                    if match and (email := _email(match[1])):
                        found = result(email)
                        break
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            pass
        if len(_status_cache) >= 64:
            _status_cache.clear()
        _status_cache[key] = (time.monotonic(), stamp, found)
        return dict(found)


def read(agent: dict, catalog: dict, sources: dict[str, Path], *, cached_only: bool = False) -> dict | None:
    """기존 구독 CLI는 None으로 돌려 원래의 메일 판독기에 맡긴다."""
    engine = agent.get("engine") or {}
    if engine.get("wsl_distro"):
        return result()
    runtime = agent.get("runtime")
    if runtime == "platform":
        return result(kind="none")
    entry = catalog.get(engine.get("model_id")) or {}
    if runtime not in (None, "cli") or entry.get("interface") not in (None, "cli"):
        return result(kind="api_key")
    command = engine.get("command") or entry.get("command") or ""
    name = re.sub(r"\.(exe|cmd|bat|ps1)$", "", re.split(r"[\\/]", str(command))[-1], flags=re.I).lower()
    if name not in ("hermes", "opencode", "prime-agent", "devin", "codebuff"):
        return None
    source = sources.get(name)
    if source is None:
        return result()
    env = engine.get("env") or {}
    # 아직 해석하지 않는 로그인 뿌리가 있으면 서버 계정의 메일을 대신 보여 주지 않는다.
    if any(env.get(key) for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "DEVIN_CONFIG_DIR")):
        return result()
    for key in ("HERMES_HOME", "XDG_DATA_HOME", "OPENCODE_DB", "PRIME_AGENT_CODING_AGENT_DIR"):
        if env.get(key) and (not isinstance(env[key], str) or not _local(Path(env[key]))):
            return result()
    headless = engine.get("headless") or {}
    args = headless.get("args") if isinstance(headless, dict) else None
    if args is None:
        args = (entry.get("cli") or entry.get("acp") or {}).get("args") or []
    if not isinstance(args, list):
        return result()
    try:
        if name == "hermes":
            return _hermes(source, env, args)
        if name == "opencode":
            return _opencode(source, sources.get("opencode_legacy"), env)
        if name == "prime-agent":
            return _prime(source, env, args)
        if name == "devin":
            return _devin(source, command, cached_only=cached_only or agent.get("enabled") is False)
        doc = _json(source)
        account = doc.get("default") if doc is not None else None
        return result(_email(account.get("email"))) if isinstance(account, dict) else result()
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, sqlite3.Error):
        return result()
