"""알림 채널(D182) — 에이전트 · Routine 마다 사람이 켠 사건을 Slack · Buzz 의 수신 웹훅으로 보낸다. 이 모듈은 정의 · 비밀 · 글을 맡는다.

보내기(대기열 · 재시도 · 속도 제한)는 `notify_delivery`, 라우트는 `notifications_api` 다.

세 가지 규칙.

1. **정의에는 비밀 값이 없다.** `config/notifications.json`(gitignore)이 채널(종류 · 이름 · 켜짐 · 주소의 호스트)과 구독(채널 · 사건 ·
   선택)을 갖는다. 추적되는 로스터 · Routine 정의에는 쓰지 않는다 — 고를 때마다 레포가 dirty 가 되고, 정의를 옮기는 소비자가 사용자의
   목적지를 들고 나간다.
2. **비밀은 API 키와 같은 저장소다.** 웹훅 주소와 Buzz 의 `X-Webhook-Secret` 은 `credentials.put(..., owned=True)` 로 데이터 뿌리의
   `.env` 에만 쓴다. 이름은 채널 id 에서 짓는다(`env_names`). `NOTIFY_` 는 이 기능이 소유한 접두(`env.OWNED_PREFIXES`)라 일반 쓰기 ·
   이름 선언 · API 어댑터의 키 읽기 · MCP 는 그 이름을 받지 않는다. 서버 환경에 올라간 이름은 `env.mark_nabla` 로 기록돼 자식
   프로세스에서 벗겨진다(D117). 값을 이 모듈 밖으로 내는 길은 보내는 자리(`channel_for_send`) 하나다 — 화면 · 응답 · 로그 · 감사 · 상태
   파일 · Routine 장부에는 가린 꼴(호스트 + 꼬리 4자)만 간다. 정의에 적은 호스트와 `.env` 의 주소가 어긋나면 보내지 않는다.
3. **보내는 글은 짧은 사실뿐이다.** 사건 · 이름 · 상태 · 시간 · run id · 보고 제목. 출력 · 보고 본문 · 프롬프트 · 명령은 싣지 않는다 —
   구독이 `excerpt` 를 켰을 때만 공용 거름망(`redact.audit_text`)을 지난 앞부분을 덧붙인다.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from backend import atomic_io, audit, credentials, filelock, hostpath, storage

_log = logging.getLogger("nabla.notifications")

KINDS = ("slack", "buzz")
KIND_LABEL = {"slack": "Slack", "buzz": "Buzz"}
EVENTS = {"agent": ("run_finished", "run_failed", "approval_needed"),
          "routine": ("routine_result", "routine_failed", "approval_needed")}
# 화면이 처음 구독을 만들 때 미리 고르는 사건 — 사람의 손이 필요한 것부터다(끝남은 고르면 켜진다)
DEFAULT_EVENTS = {"agent": ("run_failed", "approval_needed"), "routine": ("routine_result", "routine_failed")}
STORE = credentials.STORE_NABLA
MAX_CHANNELS = 20
NAME_MAX = 60
URL_MAX = 2048
EXCERPT_CHARS = 300
NAMES_SHOWN = 10          # 한 글에 이름을 싣는 에이전트 수 — 나머지는 "and N more"(구독 맞추기는 run 의 에이전트 전부로 한다)
_NAME_CHARS = 80          # 글에 싣는 에이전트 · 팀 · Routine 이름
_TITLE_CHARS = 120        # Routine 보고 제목(보고 스키마의 상한과 같다)

_CHANNEL_ID = re.compile(r"[a-f0-9]{10}")
_TARGET_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")       # 로스터 id(`roster._ID_RE`)와 Routine id(`store.ID`)를 다 담는 바깥 틀
_SECRET = re.compile(r"[\x21-\x7e]{8,256}")
_SLACK_PATH = re.compile(r"/(?:services|workflows|triggers)/[A-Za-z0-9_/-]{8,1000}")
_BUZZ_PATH = re.compile(r"/hooks/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
# 공개 DNS 에 없는 특수 용도 이름(RFC 6761 · 6762 · 8375 · ICANN 의 `.internal`)과 흔한 사설 접미 — 이름만으로 거절할 수 있는 것만이다
_PRIVATE_SUFFIXES = ("localhost", "local", "internal", "home.arpa", "lan", "home", "corp", "test", "invalid", "onion")
_OCTET = re.compile(r"25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]")
# 글에 실을 수 없는 글자 — 제어 문자 · 줄 나눔 · 보이지 않는 방향 표시. 이름 · 제목은 한 줄 평문으로 만든다
_INVISIBLE = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩﻿]")

HEADLINE = {"run_finished": "Run finished", "run_failed": "Run failed", "routine_result": "Routine result",
            "routine_failed": "Routine failed", "test": "Test alert"}
_STATUS_TEXT = {"completed": "completed", "failed": "failed", "aborted_budget": "stopped at the budget limit",
                "verification_failed": "verification did not pass", "parse_error": "invalid report output",
                "launch_failed": "could not start"}
_CATEGORY_TEXT = {"delete": "deletion", "external_send": "external sending", "payment": "payment",
                  "credential_use": "credential use"}
_AUDIT_ACTOR = {"type": "system", "id": "notifications"}


class ConfigError(ValueError):
    """정의 파일을 못 읽는다 — 쓰기는 거절하고, 보내기는 빈 정의로 본다."""


class SecretCleanupError(RuntimeError):
    """채널은 지웠는데 `.env` 의 이름을 못 지웠다 — 문장이 이름을 말한다(이름은 비밀이 아니다)."""


@dataclass
class Alert:
    """한 채널로 갈 알림 하나. 값은 이미 자르고 평문으로 만든 것이다 — 그리기(`render`)는 종류별 이스케이프만 한다."""
    key: str                      # 같은 채널에 두 번 넣지 않는 열쇠(사건 · run · 노드 · 회차 · 승인)
    event: str
    headline: str
    lines: list[str]
    fields: dict[str, str] = field(default_factory=dict)
    excerpt: Optional[str] = None
    agent: Optional[str] = None   # 감사의 에이전트 칸(id)
    run_id: Optional[str] = None
    routine_id: Optional[str] = None


# ── 경로 · 이름 ────────────────────────────────────────────────────────

def config_path() -> Path:
    return storage.root() / "config" / "notifications.json"


def state_path() -> Path:
    return storage.root() / "config" / "notifications-state.json"


def _lock_path() -> Path:
    return storage.root() / "config" / "notifications.lock"


def _state_lock_path() -> Path:
    return storage.root() / "config" / "notifications-state.lock"


def env_names(channel_id: str) -> tuple[str, str]:
    """채널의 두 비밀 이름(주소 · Buzz 비밀). 정의에 적지 않고 id 에서 다시 짓는다 — `credentials.is_env_name` 을 지나는 꼴이다."""
    up = channel_id.upper()
    return f"NOTIFY_{up}_URL", f"NOTIFY_{up}_SECRET"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def plain(value: Any, limit: int) -> str:
    """한 줄 평문 — 보이지 않는 글자를 빈칸으로, 빈칸을 하나로, 길면 말줄임표로 자른다."""
    if not isinstance(value, str):
        return ""
    text = " ".join(_INVISIBLE.sub(" ", value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _given(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


# ── 검사 ───────────────────────────────────────────────────────────────

def _host_problem(host: str) -> bool:
    """공개 DNS 이름만 받는다 — IP 주소 · 점 없는 이름 · 숫자로 끝나는 이름(`127.1` · `0x7f.1` 류) · 특수 용도 이름(`localhost` · `.local` ·
    `.internal` · `home.arpa` …) · IPv4 를 품은 이름(`127.0.0.1.nip.io` 류)은 거절한다. 사설 주소로 풀리는 그 밖의 이름은 이름만으로는 모른다."""
    if not host or len(host) > 253:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels):
        return True
    last = labels[-1]
    if not re.search(r"[a-z]", last) or re.fullmatch(r"0x[0-9a-f]+", last):
        return True
    if any(host == s or host.endswith("." + s) for s in _PRIVATE_SUFFIXES):
        return True
    return any(all(_OCTET.fullmatch(x) for x in labels[i:i + 4]) for i in range(len(labels) - 3))


def check_url(kind: Any, raw: Any) -> tuple[str, Optional[str]]:
    """웹훅 주소를 검사해 정규화한다 — (주소, 쿼리에서 꺼낸 Buzz 비밀). 문장은 입력값을 싣지 않는다(비밀이다)."""
    url = raw.strip() if isinstance(raw, str) else ""
    if not url:
        raise ValueError("Enter the webhook URL")
    if len(url) > URL_MAX or any(ch.isspace() or not ch.isprintable() for ch in url):
        raise ValueError("The webhook URL is not valid")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValueError("The webhook URL is not valid") from None
    if parts.scheme.lower() != "https":
        raise ValueError("The webhook URL must start with https://")
    if "@" in parts.netloc or parts.fragment:
        raise ValueError("The webhook URL is not valid")
    host = (parts.hostname or "").rstrip(".")
    if _host_problem(host):
        raise ValueError("The webhook URL must use a public host name, not an IP address or a local name")
    if kind == "slack":
        if host != "hooks.slack.com" or port not in (None, 443) or parts.query or not _SLACK_PATH.fullmatch(parts.path):
            raise ValueError("Use a Slack webhook URL that starts with https://hooks.slack.com/")
        return urlunsplit(("https", "hooks.slack.com", parts.path, "", "")), None
    if kind != "buzz":
        raise ValueError("Choose Slack or Buzz")
    if not _BUZZ_PATH.fullmatch(parts.path):
        raise ValueError("Use the Buzz webhook URL that ends in /hooks/<workflow id>")
    found = None
    if parts.query:
        # Buzz 는 쿼리 `?secret=` 도 받지만 주소는 프록시 로그에 남는다 — 머리(`X-Webhook-Secret`)로 옮긴다
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        if len(pairs) != 1 or pairs[0][0] != "secret":
            raise ValueError("Remove the query string from the Buzz webhook URL")
        found = pairs[0][1]
    if port is not None and port != 443 and port < 1024:
        raise ValueError("Use port 443 or a port above 1023 for the Buzz relay")
    netloc = host if port in (None, 443) else f"{host}:{port}"
    return urlunsplit(("https", netloc, parts.path, "", "")), found


def netloc_of(url: str) -> str:
    """정규화된 주소의 호스트[:포트] — 정의에 적어 두고 보낼 때 `.env` 의 주소와 맞춰 본다(비밀은 경로 쪽이다)."""
    try:
        return urlsplit(url).netloc
    except ValueError:
        return ""


def is_webhook_url(url: Any) -> bool:
    """알림 채널의 웹훅 주소 꼴인가 — httpx 의 요청 로그(INFO)에서 이 주소를 걸러 내는 데 쓴다(`notify_delivery`)."""
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return False
    return parts.scheme == "https" and bool(
        (parts.hostname == "hooks.slack.com" and _SLACK_PATH.fullmatch(parts.path)) or _BUZZ_PATH.fullmatch(parts.path))


def check_secret(raw: Any) -> str:
    value = raw.strip() if isinstance(raw, str) else ""
    if not _SECRET.fullmatch(value):
        raise ValueError("The webhook secret must be 8 to 256 visible characters with no spaces")
    return value


def check_name(raw: Any) -> str:
    name = plain(raw, NAME_MAX)
    if not name:
        raise ValueError("Enter a channel name")
    return name


def _buzz_secret(given: Any, from_query: Optional[str]) -> Optional[str]:
    """Buzz 의 비밀 — 칸에 넣은 것과 주소의 `?secret=` 중 하나. 둘이 다르면 어느 것인지 모르므로 거절한다."""
    typed = check_secret(given) if _given(given) else None
    queried = check_secret(from_query) if from_query is not None else None
    if typed and queried and typed != queried:
        raise ValueError("The URL and the secret field hold different secrets — keep one")
    return typed or queried


# ── 정의 읽기 · 쓰기 ────────────────────────────────────────────────────

def _clean(raw: Any) -> dict[str, Any]:
    """정의를 아는 모양으로 줄인다. 모르는 칸 · 깨진 편은 버린다 — 한 편 때문에 전체가 죽지 않는다."""
    out: dict[str, Any] = {"channels": {}, "subscriptions": {target: {} for target in EVENTS}}
    if not isinstance(raw, dict):
        return out
    channels = raw.get("channels") if isinstance(raw.get("channels"), dict) else {}
    for ident, ch in channels.items():
        if not (isinstance(ident, str) and _CHANNEL_ID.fullmatch(ident) and isinstance(ch, dict) and ch.get("kind") in KINDS):
            continue
        out["channels"][ident] = {
            "kind": ch["kind"], "name": plain(ch.get("name"), NAME_MAX) or ident, "enabled": ch.get("enabled") is not False,
            "host": ch["host"] if isinstance(ch.get("host"), str) and not _host_problem(ch["host"].split(":")[0]) else "",
            "created_at": str(ch.get("created_at") or ""), "updated_at": str(ch.get("updated_at") or "")}
    subscriptions = raw.get("subscriptions") if isinstance(raw.get("subscriptions"), dict) else {}
    for target, allowed in EVENTS.items():
        rows = subscriptions.get(target) if isinstance(subscriptions.get(target), dict) else {}
        for ident, sub in rows.items():
            if not (isinstance(ident, str) and _TARGET_ID.fullmatch(ident) and isinstance(sub, dict)):
                continue
            picked = [c for c in dict.fromkeys(_strings(sub.get("channels"))) if c in out["channels"]]
            events = [e for e in dict.fromkeys(_strings(sub.get("events"))) if e in allowed]
            if picked and events:
                out["subscriptions"][target][ident] = {
                    "channels": picked, "events": events, "chat": target == "agent" and sub.get("chat") is True,
                    "excerpt": sub.get("excerpt") is True, "updated_at": str(sub.get("updated_at") or "")}
    return out


def load() -> dict[str, Any]:
    """정의. 없으면 빈 정의, 못 읽으면 `ConfigError`(값을 싣지 않는 문장)."""
    try:
        text = config_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return _clean({})
    except (OSError, UnicodeDecodeError):
        raise ConfigError("config/notifications.json could not be read — fix or remove it") from None
    try:
        raw = json.loads(text)
    except ValueError:
        raise ConfigError("config/notifications.json could not be read — fix or remove it") from None
    if not isinstance(raw, dict):
        raise ConfigError("config/notifications.json could not be read — fix or remove it")
    return _clean(raw)


_warned = False


def load_quiet() -> dict[str, Any]:
    """보내는 쪽의 읽기 — 못 읽는 정의는 구독이 없는 것으로 본다(run 을 막지 않는다). 화면은 `view` 의 warning 으로 알리고,
    로그는 고쳐질 때까지 한 번만 남긴다."""
    global _warned
    try:
        doc = load()
    except ConfigError:
        if not _warned:
            _warned = True
            _log.warning("Notification settings could not be read; no alerts are sent until config/notifications.json is fixed")
        return _clean({})
    _warned = False
    return doc


def _save(doc: dict[str, Any]) -> None:
    atomic_io.write_json(config_path(), doc)


def _audit_saved(summary: str, actor: Optional[dict[str, Any]], **detail: Any) -> None:
    audit.record("notification_channel_saved", summary, actor=actor or audit.current_actor(), detail=detail,
                 data_root=storage.root())


def _new_id(doc: dict[str, Any]) -> str:
    while True:
        ident = secrets.token_hex(5)
        if ident not in doc["channels"]:
            return ident


def _drop_secrets(ident: str) -> list[str]:
    """두 이름을 `.env` 와 서버 환경에서 지운다. 못 지운 이름을 돌려준다."""
    left = []
    for name in env_names(ident):
        try:
            credentials.drop(STORE, name, owned=True)
        except (OSError, ValueError):
            left.append(name)
    return left


def create_channel(kind: Any, name: Any, url: Any, secret: Any = None, *, actor: Optional[dict[str, Any]] = None) -> str:
    """채널 하나를 만든다. 검사를 다 지난 뒤에만 비밀을 쓰고, 정의 쓰기가 실패하면 쓴 비밀을 지운다."""
    if kind not in KINDS:
        raise ValueError("Choose Slack or Buzz")
    name = check_name(name)
    url, from_query = check_url(kind, url)
    if kind == "slack":
        if _given(secret) or from_query is not None:
            raise ValueError("Slack webhooks do not use a secret")
        token = None
    else:
        token = _buzz_secret(secret, from_query)
        if token is None:
            raise ValueError("Enter the Buzz webhook secret (X-Webhook-Secret)")
    with filelock.exclusive(_lock_path()):
        doc = load()
        if len(doc["channels"]) >= MAX_CHANNELS:
            raise ValueError(f"Remove a channel first — up to {MAX_CHANNELS} notification channels")
        ident = _new_id(doc)
        url_env, secret_env = env_names(ident)
        stamp = _now()
        try:
            credentials.put(STORE, url_env, url, owned=True)
            if token:
                credentials.put(STORE, secret_env, token, owned=True)
            doc["channels"][ident] = {"kind": kind, "name": name, "enabled": True, "host": netloc_of(url),
                                      "created_at": stamp, "updated_at": stamp}
            _save(doc)
        except BaseException:
            _drop_secrets(ident)
            raise
    _audit_saved("Notification channel added", actor, channel=ident, kind=kind)
    return ident


def update_channel(ident: str, *, name: Any = None, url: Any = None, secret: Any = None,
                   enabled: Optional[bool] = None, actor: Optional[dict[str, Any]] = None) -> None:
    """이름 · 켜짐을 바꾸고 주소 · 비밀을 덮어쓴다. 빈 주소 · 비밀은 그대로 둔다(읽어 되돌려 주는 길이 없다)."""
    with filelock.exclusive(_lock_path()):
        doc = load()
        ch = doc["channels"].get(ident)
        if ch is None:
            raise LookupError("Notification channel not found")
        url_env, secret_env = env_names(ident)
        new_url, from_query = check_url(ch["kind"], url) if _given(url) else (None, None)
        token = None
        if ch["kind"] == "slack":
            if _given(secret) or from_query is not None:
                raise ValueError("Slack webhooks do not use a secret")
        else:
            token = _buzz_secret(secret, from_query)
        if name is not None:
            ch["name"] = check_name(name)
        if enabled is not None:
            ch["enabled"] = bool(enabled)
        # 정의 쓰기가 실패하면 바꾼 비밀을 되돌린다 — 새 주소와 옛 호스트가 어긋난 채 남지 않게
        before = {n: os.environ.get(n) for n, v in ((url_env, new_url), (secret_env, token)) if v}
        try:
            if new_url:
                credentials.put(STORE, url_env, new_url, owned=True)
                ch["host"] = netloc_of(new_url)
            if token:
                credentials.put(STORE, secret_env, token, owned=True)
            ch["updated_at"] = _now()
            _save(doc)
        except BaseException:
            for n, old in before.items():
                try:
                    credentials.put(STORE, n, old, owned=True) if old else credentials.drop(STORE, n, owned=True)
                except (OSError, ValueError):
                    _log.warning("A notification channel secret could not be restored after a failed save")
            raise
    if new_url or token:
        _reset_failures(ident)
    changed = [k for k, v in (("name", name), ("enabled", enabled), ("url", new_url), ("secret", token)) if v is not None]
    _audit_saved("Notification channel updated", actor, channel=ident, kind=ch["kind"], changed=changed)


def delete_channel(ident: str, *, actor: Optional[dict[str, Any]] = None) -> None:
    """정의 · 구독의 참조 · `.env` 두 줄 · 상태를 지운다. 이름을 못 지우면 정의를 지운 뒤 그 이름을 말한다."""
    with filelock.exclusive(_lock_path()):
        doc = load()
        ch = doc["channels"].pop(ident, None)
        if ch is None:
            raise LookupError("Notification channel not found")
        for rows in doc["subscriptions"].values():
            for target_id, sub in list(rows.items()):
                if ident in sub["channels"]:
                    sub["channels"] = [c for c in sub["channels"] if c != ident]
                    if not sub["channels"]:
                        del rows[target_id]
        _save(doc)
        left = _drop_secrets(ident)
    _forget_state(ident)
    _audit_saved("Notification channel removed", actor, channel=ident, kind=ch["kind"])
    if left:
        raise SecretCleanupError("The channel was removed, but " + " and ".join(left)
                                 + " could not be removed from .env — remove them by hand")


def set_subscription(target: str, ident: str, *, channels: list[str], events: list[str], chat: bool = False,
                     excerpt: bool = False, actor: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """대상 하나의 구독을 통째로 바꾼다. 채널이나 사건이 비면 끈다(None). 대상의 실재는 호출부가 본다."""
    if target not in EVENTS:
        raise ValueError("Alerts are set per agent or per Routine")
    if not isinstance(ident, str) or not _TARGET_ID.fullmatch(ident):
        raise LookupError("Alert target not found")
    if not (isinstance(channels, list) and isinstance(events, list)
            and all(isinstance(v, str) for v in [*channels, *events])):
        raise ValueError("Channels and events must be lists of names")
    picked_events = list(dict.fromkeys(events))
    if any(e not in EVENTS[target] for e in picked_events):
        raise ValueError("Unknown alert event")
    with filelock.exclusive(_lock_path()):
        doc = load()
        picked = list(dict.fromkeys(channels))
        if any(c not in doc["channels"] for c in picked):
            raise ValueError("Unknown notification channel")
        rows = doc["subscriptions"][target]
        if picked and picked_events:
            sub: Optional[dict[str, Any]] = {"channels": picked, "events": picked_events,
                                             "chat": target == "agent" and chat is True, "excerpt": excerpt is True,
                                             "updated_at": _now()}
            rows[ident] = sub
        else:
            sub = None
            rows.pop(ident, None)
        _save(doc)
    _audit_saved("Alerts updated", actor, target=target, target_id=ident, channels=picked, events=picked_events)
    return sub


def forget_target(target: str, ident: str) -> None:
    """지운 대상(Routine)의 구독을 걷는다. 없으면 아무것도 안 한다."""
    if target not in EVENTS or not config_path().is_file():
        return
    with filelock.exclusive(_lock_path()):
        doc = load()
        if doc["subscriptions"][target].pop(ident, None) is not None:
            _save(doc)


# ── 보내는 자리 ─────────────────────────────────────────────────────────

def channel_for_send(ident: str) -> Optional[dict[str, Any]]:
    """보내기 직전의 채널 — 값을 이 모듈 밖으로 내는 유일한 길(`notify_delivery` 만 부른다). 정의 · 비밀을 다시 읽고 주소를 다시 검사한다.

    값은 서버 환경에서 읽는다 — `credentials.put` 이 저장 즉시 올리고 기동 때 `env.load_env` 가 `.env` 를 올린다(API 키 · MCP 토큰과 같다).
    모양이 어긋나면 값 대신 `problem` 에 고정된 분류(missing_url · invalid_url · missing_secret)를 싣는다.
    """
    ch = load_quiet()["channels"].get(ident)
    if ch is None:
        return None
    url_env, secret_env = env_names(ident)
    out = {"id": ident, "kind": ch["kind"], "name": ch["name"], "enabled": ch["enabled"],
           "url": None, "secret": None, "problem": None}
    raw = (os.environ.get(url_env) or "").strip()
    if not raw:
        out["problem"] = "missing_url"
        return out
    try:
        url, _ = check_url(ch["kind"], raw)
    except ValueError:
        out["problem"] = "invalid_url"
        return out
    if netloc_of(url) != ch["host"]:
        # `.env` 를 이 화면 밖에서 고쳤다 — 화면이 보인 호스트와 다른 곳으로 비밀 머리를 보내지 않는다(Replace URL 로 다시 넣는다)
        out["problem"] = "host_changed"
        return out
    out["url"] = url
    if ch["kind"] == "buzz":
        token = (os.environ.get(secret_env) or "").strip()
        if not _SECRET.fullmatch(token):
            out["problem"] = "missing_secret"
            return out
        out["secret"] = token
    return out


# ── 상태(전달 결과) ─────────────────────────────────────────────────────

def load_state() -> dict[str, Any]:
    try:
        raw = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    channels = raw.get("channels") if isinstance(raw, dict) else None
    return {k: v for k, v in channels.items() if isinstance(v, dict)} if isinstance(channels, dict) else {}


def _write_state(change: Callable[[dict[str, Any]], None]) -> None:
    with filelock.exclusive(_state_lock_path()):
        channels = load_state()
        change(channels)
        atomic_io.write_json(state_path(), {"channels": channels})


def _reset_failures(ident: str) -> None:
    def change(channels):
        if ident in channels:
            channels[ident]["consecutive_failures"] = 0
    try:
        _write_state(change)
    except OSError:
        _log.warning("Notification channel state could not be updated")


def _forget_state(ident: str) -> None:
    try:
        _write_state(lambda channels: channels.pop(ident, None))
    except OSError:
        _log.warning("Notification channel state could not be updated")


def record_outcome(channel_id: str, kind: Optional[str], alert: Alert, outcome: dict[str, Any], at: str, *,
                   test: bool = False) -> None:
    """한 전달의 결과를 상태 · 감사 · Routine 장부에 남긴다. 사건 · 결과 · 오류 분류뿐이다 — 주소 · 비밀 · 글은 없다."""
    status, error = outcome.get("status"), outcome.get("error")
    kind = kind or load_quiet()["channels"].get(channel_id, {}).get("kind") or "channel"
    entry = {"at": at, "event": alert.event, "status": status, "error": error}

    known = channel_id in load_quiet()["channels"]

    def change(channels):
        if not known:
            return                    # 보내는 사이 지운 채널 — 상태를 되살리지 않는다(감사에는 남는다)
        st = channels.setdefault(channel_id, {})
        if test:
            st["last_test"] = {"at": at, "status": status, "error": error}
            return
        st["last"] = entry
        if status in ("sent", "failed", "suppressed"):
            st[status] = int(st.get(status) or 0) + 1
        if status == "sent":
            st["consecutive_failures"] = 0
            st["last_sent_at"] = at
        elif status == "failed":
            st["consecutive_failures"] = int(st.get("consecutive_failures") or 0) + 1

    try:
        _write_state(change)
    except OSError:
        _log.warning("Notification channel state could not be updated")
    label = KIND_LABEL.get(kind, "Notification")
    what = alert.headline
    summary = f"{label} alert sent: {what}" if status == "sent" else f"{label} alert not sent: {what} ({error})"
    audit.record("notification_sent" if status == "sent" else "notification_failed", summary, actor=_AUDIT_ACTOR,
                 detail={"channel": channel_id, "kind": kind, "event": alert.event, "status": status, "error": error,
                         "test": test},
                 run_id=alert.run_id, agent=alert.agent, data_root=storage.root())
    if alert.routine_id and not test:
        from backend.automations import store

        try:
            # 지운 Routine 의 장부를 되살리지 않는다 — 정의가 있을 때만 적는다
            if store.definition(alert.routine_id):
                store.event(alert.routine_id, at, "alert." + str(status), channel=channel_id, run_id=alert.run_id,
                            reason=error)
        except (OSError, ValueError):
            _log.warning("Routine alert result could not be saved")


# ── 화면 ────────────────────────────────────────────────────────────────

def _mask(channel_id: str, ch: dict[str, Any]) -> dict[str, Any]:
    url_env, secret_env = env_names(channel_id)
    url = credentials.status(STORE, url_env)
    live = (os.environ.get(url_env) or "").strip()
    try:
        live_host = netloc_of(check_url(ch["kind"], live)[0]) if live else None
    except ValueError:
        live_host = ""
    view = {"url": {"configured": url["configured"], "source": url["source"],
                    "masked": (f"{ch['host']}/{url['masked']}" if ch["host"] else url["masked"]) if url["configured"] else None,
                    "host_changed": live_host is not None and live_host != ch["host"]}}
    if ch["kind"] == "buzz":
        secret = credentials.status(STORE, secret_env)
        view["secret"] = {"configured": secret["configured"], "source": secret["source"], "masked": secret["masked"]}
    return view


def view() -> dict[str, Any]:
    """GET 의 몸 — 값은 가린 꼴만. 정의를 못 읽으면 빈 목록과 warning."""
    warning = None
    try:
        doc = load()
    except ConfigError as exc:
        doc, warning = _clean({}), str(exc)
    state = load_state()
    used: dict[str, dict[str, list[str]]] = {cid: {target: [] for target in EVENTS} for cid in doc["channels"]}
    for target, rows in doc["subscriptions"].items():
        for target_id, sub in rows.items():
            for cid in sub["channels"]:
                used[cid][target].append(target_id)
    channels = []
    for cid, ch in sorted(doc["channels"].items(), key=lambda kv: (kv[1]["created_at"], kv[0])):
        st = state.get(cid) or {}
        channels.append({
            "id": cid, "kind": ch["kind"], "name": ch["name"], "enabled": ch["enabled"],
            "created_at": ch["created_at"], "updated_at": ch["updated_at"], **_mask(cid, ch),
            "env": dict(zip(("url", "secret"), env_names(cid))) if ch["kind"] == "buzz" else {"url": env_names(cid)[0]},
            "status": {k: st.get(k) for k in ("last", "last_test", "last_sent_at")}
                      | {k: int(st.get(k) or 0) for k in ("sent", "failed", "suppressed", "consecutive_failures")},
            "used_by": used[cid]})
    return {"channels": channels, "subscriptions": doc["subscriptions"],
            "events": {k: list(v) for k, v in EVENTS.items()}, "defaults": {k: list(v) for k, v in DEFAULT_EVENTS.items()},
            "kinds": list(KINDS), "env_path": str(credentials.store_path(STORE)),
            "file_mode_enforced": hostpath.FILE_MODE_IS_ENFORCED, "warning": warning}


# ── 글 짓기 ─────────────────────────────────────────────────────────────

def _duration(seconds: Any) -> Optional[str]:
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return None
    if total < 0:
        return None
    if total < 60:
        return f"{total} s"
    minutes, sec = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {sec} s" if sec else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def _excerpt(text: Any, workspace: Any = None) -> Optional[str]:
    """구독이 켰을 때만 붙는 앞부분 — 경로 · 키 꼴 · Bearer · 개인키 블록을 가린 뒤 자른다."""
    if not isinstance(text, str) or not text.strip():
        return None
    from backend.redact import audit_text

    try:
        cleaned = audit_text(text[:8000], data_root=storage.root(), workspace=workspace)
    except Exception:  # noqa: BLE001 — 거름망이 실패하면 싣지 않는다(가리지 못한 글을 내보내지 않는다)
        return None
    return plain(cleaned, EXCERPT_CHARS) or None


def _fields(event: str, **values: Optional[str]) -> dict[str, str]:
    """Buzz 본문의 낱칸 — 사건마다 같은 키를 다 싣는다(Buzz 템플릿은 없는 키를 `{{trigger.x}}` 글자 그대로 남긴다)."""
    out = {key: "" for key in ("status", "agent", "team", "routine", "run_id")}
    out.update({k: v or "" for k, v in values.items()})
    out["squad"] = out["team"]        # 옛 템플릿 변수 `{{trigger.squad}}` 를 쓰는 Buzz 워크플로가 깨지지 않게 같은 값을 싣는다(D501, 이전 버전과 호환)
    out["at"] = _now()
    return out


def _names(ids: list[str], name_of: Callable[[str], Optional[str]]) -> tuple[list[str], str]:
    """글에 싣는 에이전트 이름 — (푼 이름들, 한 줄). 앞의 `NAMES_SHOWN` 개만 풀고(이름 풀기도 그만큼만) 나머지는 수로 말한다.
    구독 맞추기는 이보다 먼저 run 의 에이전트 전부로 끝난다 — 글을 줄이려고 구독을 버리지 않는다."""
    shown = [plain(name_of(i) or i, _NAME_CHARS) for i in ids[:NAMES_SHOWN]]
    more = len(ids) - len(shown)
    return shown, ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def plan_run_end(doc: dict[str, Any], ctx: dict[str, Any], summary: dict[str, Any],
                 name_of: Callable[[str], Optional[str]],
                 task_of: Optional[Callable[[], bool]] = None) -> list[tuple[str, Alert]]:
    """run 끝 → (채널, 알림). 에이전트의 구독만 본다 — Routine run(`automation_id`)은 스케줄러가 Routine 의 구독으로 보낸다.
    `task_of` 는 문맥이 모르는 Task 표지(재개를 재개한 run 의 원본)를 Chat 턴 거르기가 정말 갈릴 때만 묻는다 — 기록을 읽는 일이다."""
    status = summary.get("status")
    event = {"completed": "run_finished", "failed": "run_failed", "aborted_budget": "run_failed",
             "verification_failed": "run_failed"}.get(status)       # 검증 미통과(D410)는 끝났어도 성공 알림이 아니다
    # 재개된 Routine run 은 `origin` 없이 `source: automation` 만 이어받는다 — 그것도 Routine 의 것이라 에이전트로 보내지 않는다
    if not event or ctx.get("automation_id") or ctx.get("source") == "automation" or ctx.get("platform_agent"):
        return []
    # 에이전트에게 맡긴 위임 Task 는 채팅 턴으로 돈다(`source: chat`) — 대화가 아니라 맡긴 일이므로 Chat 턴 거르기를 받지 않는다.
    # 재개한 Task run 도 같다(`task` 는 원본 기록에서 온다 — `notify_delivery.run_context`)
    chat = ctx.get("source") == "chat"
    task: Optional[bool] = True if ctx.get("task") else None          # None — 아직 모른다
    slots: dict[str, dict[str, Any]] = {}
    for agent_id in ctx.get("agents") or []:
        sub = doc["subscriptions"]["agent"].get(agent_id)
        if not sub or event not in sub["events"]:
            continue
        if chat and not sub["chat"]:
            if task is None:
                task = bool(task_of and task_of())
            if not task:
                continue
        for cid in sub["channels"]:
            if doc["channels"].get(cid, {}).get("enabled"):
                slot = slots.setdefault(cid, {"agents": [], "excerpt": False})
                slot["agents"].append(agent_id)
                slot["excerpt"] = slot["excerpt"] or sub["excerpt"]
    run_id = str(ctx.get("run_id") or "")
    out = []
    for cid, slot in slots.items():
        _, listed = _names(slot["agents"], name_of)
        lines = [("Agent: " if len(slot["agents"]) == 1 else "Agents: ") + listed]
        team = plain(ctx.get("team", ctx.get("squad")), _NAME_CHARS)
        if team:
            lines.append("Team: " + team)
        took = _duration(summary.get("seconds"))
        lines.append("Status: " + _STATUS_TEXT[status] + (f" · {took}" if took else ""))
        lines.append("Run " + run_id)
        out.append((cid, Alert(
            key=f"{event}:{run_id}", event=event, headline=HEADLINE[event], lines=lines,
            fields=_fields(event, status=status, agent=listed, team=team, run_id=run_id),
            excerpt=_excerpt(summary.get("output"), summary.get("workspace")) if slot["excerpt"] else None,
            agent=slot["agents"][0], run_id=run_id)))
    return out


def plan_approval(doc: dict[str, Any], ctx: dict[str, Any], summary: dict[str, Any],
                  name_of: Callable[[str], Optional[str]],
                  routine_name: Callable[[str], Optional[str]]) -> list[tuple[str, Alert]]:
    """승인 · 입력 대기 → (채널, 알림). 도구 승인은 그 노드의 에이전트에, 사람 노드 · 게이트는 run 의 에이전트 모두에 맞는다.
    Routine run 이면 Routine 의 구독이다. 명령 · 경로 · 사람 노드의 질문은 싣지 않는다 — 도구 이름과 위험 분류까지다."""
    routine_id = ctx.get("automation_id")
    if ctx.get("platform_agent") or (ctx.get("source") == "automation" and not routine_id):
        return []                     # 재개된 Routine run 은 어느 Routine 인지 모른다 — 에이전트로도 보내지 않는다
    action = summary.get("kind") == "action"
    agents = [summary["agent"]] if action and summary.get("agent") else list(ctx.get("agents") or [])
    picked: list[str] = []
    if routine_id:
        sub = doc["subscriptions"]["routine"].get(routine_id)
        if sub and "approval_needed" in sub["events"]:
            picked = list(sub["channels"])
    else:
        for agent_id in agents:
            sub = doc["subscriptions"]["agent"].get(agent_id)
            if sub and "approval_needed" in sub["events"]:
                picked += sub["channels"]
    channels = [cid for cid in dict.fromkeys(picked) if doc["channels"].get(cid, {}).get("enabled")]
    if not channels:
        return []
    run_id = str(ctx.get("run_id") or "")
    node = plain(summary.get("node"), 64)
    names, listed = _names(agents, name_of)
    lines = []
    if routine_id:
        lines.append("Routine: " + plain(routine_name(routine_id) or routine_id, _NAME_CHARS))
    if action:
        tool = plain(summary.get("tool"), 64) or "an action"
        cats = [_CATEGORY_TEXT[c] for c in summary.get("categories") or [] if c in _CATEGORY_TEXT]
        who = names[0] if names else "An agent"
        lines.append(f"{who} wants to use {tool}" + (f" ({', '.join(cats)})" if cats else ""))
        if node:
            lines.append("Node: " + node)
        lines.append("Open Nabla to allow or deny.")
        headline = "Needs approval"
    else:
        if names:
            lines.append(("Agent: " if len(agents) == 1 else "Agents: ") + listed)
        lines.append((f"Node {node}" if node else "A node") + " is waiting for your input")
        lines.append("Open Nabla to respond.")
        headline = "Needs your input"
    lines.append("Run " + run_id)
    key = ":".join(["approval_needed", run_id, node, str(summary.get("iteration") or ""),
                    str(summary.get("approval_id") or ("input" if not action else ""))])
    routine = plain(routine_name(routine_id) or routine_id, _NAME_CHARS) if routine_id else ""
    return [(cid, Alert(key=key, event="approval_needed", headline=headline, lines=list(lines),
                        fields=_fields("approval_needed", status="waiting", agent=listed, routine=routine,
                                       run_id=run_id),
                        agent=agents[0] if agents else None, run_id=run_id, routine_id=routine_id))
            for cid in channels]


def plan_routine_end(doc: dict[str, Any], summary: dict[str, Any]) -> list[tuple[str, Alert]]:
    """Routine run 끝 → (채널, 알림). 결과는 그 Routine 의 `notify.when` 이 보내라고 한 보고(`notify.sent`)일 때만, 실패는
    `failed` · `aborted_budget` · `verification_failed` · `parse_error` · 시작 실패. `stopped`(사람 · 재시작 복구)는 보내지 않는다."""
    routine_id = summary.get("id")
    sub = doc["subscriptions"]["routine"].get(routine_id) if isinstance(routine_id, str) else None
    result = summary.get("result")
    if result == "completed":
        event = "routine_result" if summary.get("notice") == "notify.sent" else None
    else:
        event = ("routine_failed" if result in ("failed", "aborted_budget", "verification_failed", "parse_error", "launch_failed")
                 else None)
    if not sub or not event or event not in sub["events"]:
        return []
    run_id = str(summary.get("run_id") or "")
    name = plain(summary.get("name") or routine_id, _NAME_CHARS)
    lines = ["Routine: " + name]
    title = plain(summary.get("title"), _TITLE_CHARS) if event == "routine_result" else ""
    if title:
        lines.append("Report: " + title)
    if event == "routine_failed":
        lines.append("Result: " + _STATUS_TEXT.get(result, "failed"))
    if run_id:
        lines.append("Run " + run_id)
    excerpt = _excerpt(summary.get("body")) if sub["excerpt"] and event == "routine_result" else None
    return [(cid, Alert(key=f"{event}:{routine_id}:{run_id or summary.get('at', '')}", event=event,
                        headline=HEADLINE[event], lines=list(lines),
                        fields=_fields(event, status=str(result or ""), routine=name, run_id=run_id),
                        excerpt=excerpt, run_id=run_id or None, routine_id=routine_id))
            for cid in sub["channels"] if doc["channels"].get(cid, {}).get("enabled")]


def check_alert(name: str) -> Alert:
    lines = [f'Channel "{plain(name, NAME_MAX)}" is connected to Nabla.']
    return Alert(key="test", event="test", headline=HEADLINE["test"], lines=lines, fields=_fields("test", status="test"))


def slack_escape(text: str) -> str:
    """Slack 의 제어 문자 셋만 바꾼다 — 바꾸지 않으면 글 속의 `<!channel>` 이 채널 전체를 부른다."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render(kind: str, alert: Alert, suppressed: int = 0) -> dict[str, Any]:
    """종류별 본문. 비밀 머리는 보내는 쪽이 붙인다."""
    lines = list(alert.lines)
    note = (f"{suppressed} earlier alert{'s were' if suppressed != 1 else ' was'} not sent (rate limit)"
            if suppressed else None)
    if kind == "slack":
        body = [slack_escape(line) for line in lines]
        if alert.excerpt:
            body.append("> " + slack_escape(alert.excerpt))
        if note:
            body.append("_" + note + "_")
        return {"text": f"*Nabla · {alert.headline}*\n" + "\n".join(body)}
    if alert.excerpt:
        lines.append(alert.excerpt)
    if note:
        lines.append(note)
    return {"source": "nabla", "event": alert.event, "title": alert.headline,
            "message": f"Nabla · {alert.headline}\n" + "\n".join(lines), **alert.fields,
            "excerpt": alert.excerpt or ""}
