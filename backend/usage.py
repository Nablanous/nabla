"""프로바이더 사용량(Claude / Codex / Kimi / Grok / Antigravity / Gemini / Cursor) + 로컬 run 집계 스냅샷.

프로바이더마다 소스가 다르다:
- Claude  = Anthropic OAuth usage API 실시간 조회 (~/.claude/.credentials.json 토큰).
- Codex   = CLI 세션 로그(rollout-*.jsonl)의 마지막 rate_limits 이벤트 스냅샷 —
            실시간이 아니므로 stale_seconds 를 함께 준다. 어댑터가 --json 실행에서
            관측한 rate_limits 를 update_codex_rate_limits() 훅으로 밀어넣으면
            timestamp 가 더 최신인 쪽을 쓴다.
- Kimi/Grok = CLI 세션 로그 합산(kimi 는 /usages 계정 쿼터 병기, D44).
- Antigravity = 공식 CLI /usage의 계정 쿼터 + Nabla JSON 실행 토큰.
- Cursor·Gemini·Grok billing = usage_sources의 자격 기반 API 읽기. Claude는 선택적 statusLine feed를 먼저 쓴다.

각 프로바이더 dict 는 "quality" 로 수치의 신뢰 등급을 표시한다:
measured(실측) / derived(실측 기반 파생) / estimated(하한 추정).

계약: GET /api/usage. 어떤 경우에도 예외를 밖으로 던지지 않는다(프로바이더별
status: ok/no_auth/auth_expired/no_data/error). 토큰 값은 로그·에러·응답 어디에도
싣지 않는다. 신규 pip 의존성 없음(표준 라이브러리 urllib / zoneinfo 만).

응답의 `accounts[]` 는 계정마다 한 칸이다 — 벤더마다 기본 계정(위 프로바이더 값에서 옮긴다) + Settings 에서 더한
계정(아래 「계정별 사용량」). `providers` 는 옛 모양 그대로 남는다(러너의 쿼터 폴백과 옛 화면이 읽는다).
"""
from __future__ import annotations

import base64
import email.utils
import hashlib
import json
import math
import ntpath
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext, suppress
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from backend import design_assistant, model_catalog, read_scope, storage, usage_sources
from backend.usage_ledger import number
from backend.executor.adapters.isolation import cli_home_root


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(s: Optional[str]) -> Optional[datetime]:
    """ISO8601(Z 접미 포함) → aware datetime. 실패/naive 는 UTC 가정."""
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_epoch(v: Any, *, ms: bool = False) -> Optional[datetime]:
    """epoch(초 또는 밀리초) → aware UTC datetime. 숫자 아님/범위 밖은 None."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    try:
        return datetime.fromtimestamp(v / 1000 if ms else v, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


# ── Claude (Anthropic OAuth usage API) ──────────────────────────────
_CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
_CLAUDE_LABELS = {"session": "Session (5h)", "weekly_all": "Weekly (all)"}
_ENGINE_CLAUDE_SOURCE = "Chat engine (Claude SDK)"
_ENGINE_CLAUDE_MAX_AGE_S = 600.0         # 엔진은 5분마다 읽는다 — 10분 안의 값만 쓴다
_ENGINE_CLAUDE_READ_INTERVAL_S = 30.0    # 엔진 폴링 직후 중복 `read_engine` 호출을 피한다
_claude_feed = None
_claude_feed_lock = Lock()
_claude_oauth = None  # 마지막 성공한 기본 계정 OAuth 창과 자격 stamp
_claude_cache_stamp = None  # 기본 OAuth 캐시를 관측한 자격 stamp(실패 포함)
_engine_claude_lock = Lock()
_engine_claude_read_lock = Lock()
_engine_claude_usage: dict[tuple[Path, str], dict[str, Any]] = {}  # (root, instanceId) -> 엔진 관측
_engine_claude_read_at: tuple[Optional[Path], float] = (None, 0.0)
_claude_sign_in_at: Optional[datetime] = None


def _claude_identity_stamp():
    try:
        path = _claude_creds_path()
        stat = path.stat()
        return (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def _claude_file_stamp(path: Path):
    try:
        st = path.stat()
        return (str(path.resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _claude_sign_in(creds_p: Path) -> dict[str, Any]:
    """자격 파일의 로그인 칸. 없거나 못 읽으면 빈 것이다."""
    if _blocked_network_path(creds_p):
        return {}
    try:
        st = creds_p.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > _PROFILE_MAX_BYTES:
            return {}
        creds = json.loads(creds_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
    return found if isinstance(found, dict) else {}


def _claude_account_stamp(creds_p: Path, profile_p: Optional[Path] = None) -> tuple[Any, ...]:
    """엔진의 값을 읽은 로그인의 지문. 프로필이 구독의 자리(조직 · 계정)를 말하면 그것이다 - 토큰을 새로 받아 자격 파일이 다시 쓰여도 같은
    로그인이다. 모르면 자격 파일의 지문, 토큰의 해시, 메일로 잰다."""
    email = _read_identity("claude", profile_p)[0] if profile_p is not None else None
    seat = (_identity_cache.get(f"claude:{_norm(profile_p)}") or (None,) * 4)[3] if email else None
    if seat is not None:
        return (_norm(creds_p), seat)
    token = _claude_sign_in(creds_p).get("accessToken")
    token_hash = hashlib.sha256(token.encode("utf-8")).digest() if isinstance(token, str) and token else None
    return (_norm(creds_p), _claude_file_stamp(creds_p), token_hash, email)


def _claude_engine_window(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
    """엔진 목록(`GET /api/nabla/engines`)의 창 하나를 Claude 계약 window 로 정규화한다."""
    if not isinstance(raw, dict):
        return None
    wid = raw.get("id")
    pct = number(raw.get("usedPercent"))
    if not isinstance(wid, str) or not wid or pct is None or not 0 <= pct <= 100:
        return None
    resets_raw = raw.get("resetsAt")
    if resets_raw is None:
        resets_at = None
    else:
        parsed = _parse_ts(resets_raw)
        if parsed is None:
            return None
        resets_at = parsed.isoformat()
    if wid == "five_hour":
        return {
            "id": "session", "label": _CLAUDE_LABELS["session"], "percent": pct,
            "resets_at": resets_at, "severity": _severity_of(pct), "scope_families": [],
        }
    if wid == "seven_day":
        return {
            "id": "weekly_all", "label": _CLAUDE_LABELS["weekly_all"], "percent": pct,
            "resets_at": resets_at, "severity": _severity_of(pct), "scope_families": [],
        }
    if wid.startswith("seven_day_"):
        suffix = wid[len("seven_day_"):].strip("_")
        if not suffix:
            return None
        raw_label = raw.get("label")
        scope_model = None
        if isinstance(raw_label, str):
            stripped = raw_label.strip()
            for prefix in ("Weekly · ", "Weekly - ", "Weekly: "):
                if stripped.startswith(prefix) and stripped[len(prefix):].strip():
                    scope_model = stripped[len(prefix):].strip()
                    break
        if not scope_model:
            scope_model = suffix.replace("_", " ").title()
        known = re.search(r"(?:^|[^a-z])(fable|opus|sonnet|haiku)(?:$|[^a-z])", f"{suffix} {scope_model}", re.IGNORECASE)
        if known:
            families = [f"claude-{known.group(1).lower()}"]
        else:
            token = re.sub(r"[^a-z0-9]+", "-", suffix.lower()).strip("-")
            if not token:
                return None
            families = [token if token.startswith("claude-") else f"claude-{token}"]
        return {
            "id": "weekly_scoped", "label": f"Weekly · {scope_model}", "percent": pct,
            "resets_at": resets_at, "severity": _severity_of(pct),
            "scope_model": scope_model, "scope_families": families,
        }
    return None


def _claude_engine_windows(raw_windows: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_windows, list):
        return []
    out = []
    for raw in raw_windows:
        win = _claude_engine_window(raw)
        if win is not None:
            out.append(win)
    return out


def note_engine_claude_limits(
    rows: Optional[list[dict[str, Any]]],
    *,
    homes: Optional[dict[str, str]] = None,
    root: Optional[Path] = None,
) -> None:
    """채팅 엔진의 목록(`GET /api/nabla/engines`)에서 읽은 Claude 인스턴스 사용량을 기억한다.

    인스턴스 id 로만 짝짓는다(`claudeAgent` · `hub-<에이전트 id>`). 엔진이 닿지 않았거나(`rows is None`)
    인스턴스가 꺼졌거나 `usageLimits` 가 빠지면 활성 값은 비우되 마지막 `checkedAt` 과 자격 stamp 는 남겨,
    다른 계정으로 다시 로그인한 직후 엔진이 아직 옛 `checkedAt` 을 돌려줘도 앞 계정의 값이 되살아나지 않게 한다.
    """
    global _engine_claude_read_at
    target_root = storage.root() if root is None else root
    now_mono = time.monotonic()
    if rows is None:
        with _engine_claude_lock:
            _engine_claude_read_at = (target_root, now_mono)
            for key, entry in _engine_claude_usage.items():
                if key[0] == target_root:
                    entry["active"] = False
        return

    home_map = homes or {}
    seen_ids: set[str] = set()
    prepared: dict[str, dict[str, Any]] = {}
    default_profile = _identity_sources().get("claude")
    for row in rows:
        if not isinstance(row, dict):
            continue
        iid = row.get("instanceId")
        kind = row.get("kind")
        if row.get("driver") != "claudeAgent" or not isinstance(iid, str):
            continue
        if kind == "default" and iid == "claudeAgent":
            creds_p, profile_p = _claude_creds_path(), default_profile
        elif kind == "second" and iid in home_map:
            try:
                creds_p, profile_p = _claude_source(home_map[iid])
            except ValueError:
                continue
        else:
            continue
        seen_ids.add(iid)
        limits = row.get("usageLimits")
        usable = (
            row.get("enabled") is True
            and row.get("listed") is True
            and row.get("status") != "disabled"
            and row.get("auth") != "unauthenticated"
            and row.get("authEnded") is not True
            and isinstance(limits, dict)
            and limits.get("unavailable") is None
        )
        if not usable:
            prepared[iid] = {"active": False}
            continue
        checked_at = limits.get("checkedAt")
        checked_dt = _parse_ts(checked_at)
        windows = _claude_engine_windows(limits.get("windows"))
        if checked_dt is None or not windows:
            prepared[iid] = {"active": False}
            continue
        prepared[iid] = {
            "active": True,
            "checked_at": checked_at,
            "checked_dt": checked_dt,
            "windows": windows,
            "stamp": _claude_account_stamp(creds_p, profile_p),
        }

    with _engine_claude_lock:
        _engine_claude_read_at = (target_root, now_mono)
        for key, entry in _engine_claude_usage.items():
            if key[0] == target_root and key[1] not in seen_ids:
                entry["active"] = False
        for iid, item in prepared.items():
            key = (target_root, iid)
            prev = _engine_claude_usage.get(key)
            if not item["active"]:
                if prev is not None:
                    prev["active"] = False
                continue
            if prev is not None and item["checked_dt"] <= prev["checked_dt"]:
                item["stamp"] = prev["stamp"]
            _engine_claude_usage[key] = item


def _fresh_engine_claude_usage(
    instance_id: str,
    creds_p: Path,
    *,
    profile_p: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """엔진이 10분 안에 읽은 Claude 인스턴스 사용량. 묵었거나 다른 계정으로 로그인했으면 None. `profile_p` 가 없으면 기본 계정의 프로필이다."""
    key = (storage.root(), instance_id)
    with _engine_claude_lock:
        entry = _engine_claude_usage.get(key)
        if not entry or not entry.get("active"):
            return None
        snapshot_entry = {
            "checked_at": entry["checked_at"],
            "checked_dt": entry["checked_dt"],
            "windows": [dict(w) for w in entry["windows"]],
            "stamp": entry["stamp"],
        }
    current = now or datetime.now(timezone.utc)
    checked_dt = snapshot_entry["checked_dt"]
    age = (current - checked_dt).total_seconds()
    if age > _ENGINE_CLAUDE_MAX_AGE_S or age < -60.0:
        return None
    if _claude_sign_in_at is not None and checked_dt <= _claude_sign_in_at:
        return None
    if _claude_account_stamp(creds_p, profile_p or _identity_sources().get("claude")) != snapshot_entry["stamp"]:
        return None
    # 요금제의 이름은 직접 조회와 같은 곳(로그인)에서 읽는다. 엔진의 이름(`authLabel`)을 쓰면 화면이 같은 구독을 둘로 가른다(`usageBar.js` 의 `seatsOf`).
    sign_in = _claude_sign_in(creds_p)
    return {
        "status": "ok",
        "plan": _plan_text(sign_in.get("subscriptionType")),
        "plan_detail": _plan_text(sign_in.get("rateLimitTier")),
        "windows": snapshot_entry["windows"],
        "quality": "measured",
        "as_of": snapshot_entry["checked_at"],
        "error": None,
        "source": _ENGINE_CLAUDE_SOURCE,
    }


def _refresh_engine_claude_limits(refresh: bool, poll_interval: Optional[int] = None) -> None:
    """엔진이 구성되어 있으면 목록(`GET /api/nabla/engines`)을 많아야 한 번 읽어 Claude 사용량을 채운다."""
    from backend import chat_engines, engine_threads

    try:
        if not engine_threads.configured():
            return
    except Exception:  # noqa: BLE001 - 사용량 스냅샷은 예외를 밖으로 던지지 않는다
        return
    root = storage.root()
    min_gap = _FORCE_MIN_INTERVAL if refresh else min(_ENGINE_CLAUDE_READ_INTERVAL_S, _effective_ttl("claude", poll_interval))
    with _engine_claude_read_lock:
        with _engine_claude_lock:
            last_root, last_at = _engine_claude_read_at
        if last_root == root and (time.monotonic() - last_at) < min_gap:
            return
        try:
            chat_engines.read_engine(timeout=chat_engines.LISTING_TIMEOUT)
        except Exception:  # noqa: BLE001 - 엔진이 꺼졌거나 느리면 기존 OAuth 경로 그대로 둔다
            note_engine_claude_limits(None, root=root)


def _clean_closed(raw: Any) -> Optional[dict[str, Any]]:
    """엔진이 닫은 계정의 까닭(`why` · `until` · 선택 `because: "plan"`)만 남기고 모르는 값은 버린다."""
    if not isinstance(raw, dict) or raw.get("why") not in ("limit", "refused"):
        return None
    raw_until = raw.get("until")
    until = raw_until if isinstance(raw_until, str) and len(raw_until) <= 40 and _parse_ts(raw_until) is not None else None
    out: dict[str, Any] = {"why": raw["why"], "until": until}
    if raw.get("because") == "plan":
        out["because"] = "plan"
    return out


def _closed_rank(info: Optional[dict[str, Any]]) -> int:
    if not isinstance(info, dict):
        return 0
    if info.get("why") == "refused":
        return 3 if info.get("because") == "plan" else 2
    return 1 if info.get("why") == "limit" else 0


def _closed_accounts() -> dict[str, dict[str, Any]]:
    """엔진이 어느 모델로도 일을 받지 못한다고 한 계정들(D906). 구독이 끝나 거절된 계정은 어느 창에도 나오지 않는다."""
    from backend import chat_engines

    try:
        return {} if _mock_sealed() else chat_engines.closed_accounts()
    except Exception:  # noqa: BLE001 - 사용량 스냅샷은 예외를 밖으로 던지지 않는다
        return {}


def _claude_hub_instances() -> dict[str, str]:
    """둘째 Claude 계정의 정규화 자격 경로 → 엔진 `hub-<에이전트 id>`. 이름으로만 짝짓는다."""
    from backend import chat_engines

    out: dict[str, str] = {}
    try:
        seconds = chat_engines._accounts(assess_setup=False)[1]
    except Exception:  # noqa: BLE001
        return out
    for row in seconds:
        if row.get("driver") != "claudeAgent" or row.get("account") != "second" or not row.get("home"):
            continue
        members = (row, *(row.get("others") or ()))
        if not any(m.get("live") for m in members):
            continue
        try:
            out[_source_key("claude", row["home"])] = row["instanceId"]
        except ValueError:
            continue
    return out


def accept_claude_rate_limits(data: dict[str, Any], fingerprint: str):
    """statusLine의 한도만 받는다. 프롬프트·경로·토큰 등 나머지 입력은 저장하지 않는다.

    공식 계약: https://code.claude.com/docs/en/statusline
    현재 기본 자격 파일에 묶는다. 추가 계정이나 로그인 회전 뒤에는 재사용하지 않는다.
    """
    global _claude_feed
    initial_stamp = _claude_identity_stamp()
    try:
        creds = json.loads(_claude_creds_path().read_text(encoding="utf-8"))
        creds = creds if isinstance(creds, dict) else {}
        token = (creds.get("claudeAiOauth") or {}).get("accessToken")
    except (OSError, ValueError, AttributeError):
        token = None
    if not isinstance(token, str) or fingerprint != hashlib.sha256(token.encode()).hexdigest():
        raise ValueError("Feed does not match the default Claude sign-in")
    windows = []
    for key, kind, label, families in (("five_hour", "session", "Session (5h)", []),
            ("seven_day", "weekly_all", "Weekly (all)", [])):
        block = data.get(key)
        if not isinstance(block, dict):
            continue
        pct = number(block.get("used_percentage"))
        resets = _parse_epoch(block.get("resets_at"))
        if pct is None or not 0 <= pct <= 100 or resets is None:
            continue
        windows.append({"id": kind, "label": label, "percent": pct, "resets_at": resets.isoformat(),
                        "severity": _severity_of(pct), "scope_families": families})
    if not windows:
        raise ValueError("No valid Claude rate-limit windows")
    stamp = _claude_identity_stamp()
    if stamp is None or stamp != initial_stamp:
        raise ValueError("No default Claude sign-in to associate with this feed")
    with _claude_feed_lock:
        _claude_feed = (time.monotonic(), stamp, {"status": "ok", "windows": windows,
                        "plan": _plan_text((creds.get("claudeAiOauth") or {}).get("subscriptionType")),
                        "plan_detail": _plan_text((creds.get("claudeAiOauth") or {}).get("rateLimitTier")),
                        "quality": "measured", "as_of": _now_iso(), "source": "Claude Code statusLine rate_limits"})
    # feed는 OAuth 캐시를 쓰지 않는다. _through_cache의 429 대기와 회복 이력을 그대로 둔다.


def _fresh_claude_feed():
    with _claude_feed_lock:
        if (_claude_feed and time.monotonic() - _claude_feed[0] <= 120
                and _claude_feed[1] == _claude_identity_stamp()):
            return {**_claude_feed[2], "windows": [dict(w) for w in _claude_feed[2]["windows"]]}
    return None


def _claude_creds_path() -> Path:
    """테스트에서 monkeypatch 하기 위한 모듈 함수."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / ".credentials.json"


def _fetch_claude_usage(token: str) -> dict[str, Any]:
    """HTTP 페치 분리 — 테스트에서 monkeypatch 대상."""
    req = urllib.request.Request(
        _CLAUDE_USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
        },
    )
    with usage_sources.open_signed_in(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _severity_of(percent: float) -> str:
    return "critical" if percent >= 90 else ("warning" if percent >= 70 else "normal")


def _f(v: Any, default: float = 0.0) -> float:
    """API 가 percent 에 숫자 아닌 값을 줘도 예외 탈출 없이 기본값으로."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ── 실패 분류 · Retry-After (ux08-sidebar-usage) ────────────────────
# 전부 **상태 코드 · 예외 클래스 · Retry-After 헤더 값에서 파싱한 시각**으로만 만든다(D30) — `str(e)` · `e.reason` ·
# 응답 본문 · 헤더 전체를 어디에도 싣지 않는다. 기존의 `error` 문자열은 그대로 두고 칸만 더한다.
_RETRY_AFTER_MAX_S = 86400.0   # 깨진·악의적 Retry-After 가 며칠씩 조회를 막지 못하게 24시간으로 자른다


def _retry_after_at(headers: Any) -> Optional[str]:
    """429 응답의 Retry-After(초 수 또는 HTTP-date) → 재조회해도 되는 시각(UTC ISO). 읽을 수 없거나 0 이하면 None."""
    try:
        raw = headers.get("Retry-After") if headers is not None else None
    except Exception:  # noqa: BLE001 — 헤더 객체가 이상해도 사용량 조회는 죽지 않는다
        return None
    if raw is None:
        return None
    raw = str(raw).strip()
    now = datetime.now(timezone.utc)
    try:
        seconds = float(raw)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - now).total_seconds()
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return (now + timedelta(seconds=min(seconds, _RETRY_AFTER_MAX_S))).isoformat()


def _http_failure(e: Any) -> dict[str, Any]:
    code = getattr(e, "code", None)
    if code in (401, 403):
        return {"failure_kind": "stale-token"}
    if code == 429:
        out: dict[str, Any] = {"failure_kind": "rate-limited"}
        retry_at = _retry_after_at(getattr(e, "headers", None))
        if retry_at:
            out["retry_at"] = retry_at
        return out
    return {"failure_kind": "server"}


def _failure_of_exc(e: BaseException) -> dict[str, Any]:
    """예외 **종류**만 본다. 분류 못 하면 빈 dict(칸 없음)."""
    if isinstance(e, urllib.error.HTTPError):   # URLError 의 하위 클래스라 먼저 거른다
        return _http_failure(e)
    if isinstance(e, (urllib.error.URLError, OSError, subprocess.TimeoutExpired)):
        return {"failure_kind": "network"}
    if isinstance(e, (ValueError, KeyError, TypeError, AttributeError)):
        return {"failure_kind": "parse"}
    return {}


def _carry_failure(account: dict[str, Any]) -> dict[str, Any]:
    """계정 쿼터 조회의 실패 칸을 프로바이더 최상위로 올린다(kimi · antigravity — 창이 `account` 아래에 있다)."""
    return {k: account[k] for k in ("failure_kind", "retry_at") if account.get(k)}


def _claude_window(lim: dict[str, Any]) -> dict[str, Any]:
    """usage API limits[] 항목 → 계약 window 정규화."""
    kind = str(lim.get("kind") or "?")
    scope_model = None
    scope = lim.get("scope")
    if isinstance(scope, dict):
        model = scope.get("model")
        if isinstance(model, dict):
            scope_model = model.get("display_name")
    if kind == "weekly_scoped":
        label = f"Weekly · {scope_model}" if scope_model else "Weekly (model-scoped)"
    else:
        label = _CLAUDE_LABELS.get(kind, kind)  # 모르는 kind 는 kind 그대로
    # API의 표시명(Fable/Sonnet)과 CLI의 모델 id(claude-fable-5)를 연결한다.
    family = re.search(r"\b(fable|opus|sonnet|haiku)\b", str(scope_model or ""), re.IGNORECASE)
    return {
        "id": kind,
        "label": label,
        "percent": number(lim.get("percent")),
        "resets_at": lim.get("resets_at"),
        "severity": lim.get("severity") or "normal",
        "is_active": bool(lim.get("is_active")),
        "scope_model": scope_model,
        "scope_families": [f"claude-{family.group(1).lower()}"] if family else [],
    }


def claude_usage(force: bool = False) -> dict[str, Any]:
    engine_val = _fresh_engine_claude_usage("claudeAgent", _claude_creds_path())
    if feed := _fresh_claude_feed():
        return _merge_claude_feed(feed, engine_val)
    if engine_val is not None:
        return engine_val
    return _claude_usage_from(_claude_creds_path())


# OAuth 캐시에는 합성 feed를 넣지 않는다. _provider의 테스트용 가짜 reader는 그대로 호출한다.
_CLAUDE_READER = claude_usage


def _read_later(value: dict[str, Any], other: dict[str, Any]) -> bool:
    """`value` 를 `other` 보다 나중에 읽었는가. 읽은 때를 모르는 값은 진다."""
    at, other_at = _parse_ts(value.get("as_of")), _parse_ts(other.get("as_of"))
    return at is not None and (other_at is None or at > other_at)


def _merge_claude_feed(feed: dict[str, Any], engine: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """feed가 주는 id만 덮고 다른 창은 관측 시각, 출처와 함께 보존한다. 마지막 OAuth와 엔진의 값이 다 있으면 나중에 읽은 쪽이다 - 엔진의 값이
    새로운 동안에는 직접 묻지 않으므로 앞서 물은 값이 그대로 묵는다."""
    stamp = _claude_identity_stamp()
    # cached_only는 조회 락을 기다리지 않는다. 캐시·OAuth 성공 스냅샷은 튜플째 교체된다.
    previous = (_cache.get("claude") or (None, {}))[1]
    saved = _claude_oauth
    rest = saved[1] if saved and saved[0] == stamp else {}
    if engine is not None and _read_later(engine, rest):
        rest = engine
    ids = {w["id"] for w in feed["windows"]}
    kept = [{**w, "as_of": rest.get("as_of"), "source": rest.get("source")}
            for w in rest.get("windows", []) if w.get("id") not in ids]
    return {**rest, **feed, "windows": [*feed["windows"], *kept],
            **_carry_failure(previous)}


_CLAUDE_ERROR_BODY_MAX = 4096
_CLAUDE_FORBIDDEN_CODES: dict[str, str] = {
    "oauth_not_allowed_for_organization": "plan-inactive",
}


def _claude_error_code(e: urllib.error.HTTPError) -> Optional[str]:
    """403 응답 본문에서 error_code 낱말 하나만 꺼낸다(최대 4KB). 본문의 다른 글은 저장·로깅하지 않는다."""
    try:
        raw = e.read(_CLAUDE_ERROR_BODY_MAX)
    except Exception:  # noqa: BLE001 — 닫히거나 깨진 스트림은 모르는 403 으로
        return None
    finally:
        with suppress(Exception):
            e.close()
    if not raw:
        return None
    if isinstance(raw, str):
        raw = raw.encode("utf-8", errors="ignore")
    try:
        doc = json.loads(raw.decode("utf-8", errors="ignore"))
    except (ValueError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    err = doc.get("error")
    if not isinstance(err, dict):
        return None
    details = err.get("details")
    code = details.get("error_code") if isinstance(details, dict) else None
    if not isinstance(code, str) or not code:
        code = err.get("error_code")
    return code if isinstance(code, str) and code else None


def _claude_token_is_old(oauth: dict[str, Any]) -> bool:
    """저장된 접근 토큰의 기한(`expiresAt`, 밀리초)이 지났는가. 기한을 모르면 False 다."""
    at = oauth.get("expiresAt")
    return isinstance(at, (int, float)) and not isinstance(at, bool) and at / 1000 <= time.time()


def _claude_usage_from(creds_p: Path) -> dict[str, Any]:
    """자격 파일 하나의 사용량 — 기본 계정(`claude_usage`)과 Settings 의 추가 계정이 같이 쓴다."""
    global _claude_oauth
    stamp = _claude_identity_stamp() if creds_p == _claude_creds_path() else None
    base: dict[str, Any] = {
        "status": "error", "plan": None, "plan_detail": None, "windows": [],
        "quality": "measured",  # 공식 usage API 실측
        "as_of": _now_iso(), "error": None, "source": "Anthropic OAuth usage API",
    }
    if not creds_p.exists():
        return {**base, "status": "no_auth", "failure_kind": "missing-credentials"}
    try:
        oauth = (json.loads(creds_p.read_text(encoding="utf-8")) or {}).get("claudeAiOauth") or {}
    except (json.JSONDecodeError, OSError):
        return {**base, "status": "no_auth", "error": "Could not read the credentials file",
                "failure_kind": "missing-credentials"}
    token = oauth.get("accessToken")
    if not token:
        return {**base, "status": "no_auth", "failure_kind": "missing-credentials"}
    base["plan"] = oauth.get("subscriptionType")
    base["plan_detail"] = oauth.get("rateLimitTier")
    # 로그아웃이 아니다: 쉬던 계정의 토큰은 CLI 가 다음에 돌 때 새로 받는다. 지금 물으면 답은 401 뿐이라 묻지 않는다.
    if _claude_token_is_old(oauth):
        return {**base, "status": "no_data", "failure_kind": "idle-token"}
    try:
        data = _fetch_claude_usage(token)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {**base, "status": "auth_expired", "error": f"HTTP {e.code} — re-login required", **_http_failure(e)}
        if e.code == 403:
            kind = _CLAUDE_FORBIDDEN_CODES.get(_claude_error_code(e) or "", "refused")
            return {**base, "status": "error", "error": "HTTP 403", "failure_kind": kind}
        return {**base, "status": "error", "error": f"HTTP {e.code}", **_http_failure(e)}
    except Exception as e:  # 타임아웃/네트워크 등 — 토큰 값은 어떤 메시지에도 싣지 않는다
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})", **_failure_of_exc(e)}
    windows = [_claude_window(l) for l in (data.get("limits") or []) if isinstance(l, dict)]
    if not windows:  # limits 없는 구형 응답 — five_hour/seven_day 에서 합성
        for key, kind in (("five_hour", "session"), ("seven_day", "weekly_all")):
            blk = data.get(key)
            if isinstance(blk, dict) and blk.get("utilization") is not None and not any(w["id"] == kind for w in windows):
                pct = _f(blk["utilization"])
                windows.append({
                    "id": kind, "label": _CLAUDE_LABELS[kind], "percent": pct,
                    "resets_at": blk.get("resets_at"), "severity": _severity_of(pct),
                    "is_active": False, "scope_model": None, "scope_families": [],
                })
    value = {**base, "status": "ok", "windows": windows}
    if stamp is not None and stamp == _claude_identity_stamp():
        _claude_oauth = (stamp, value)
    return value


# ── Codex (세션 로그 rate_limits 스냅샷 + 어댑터 push) ──────────────
_TAIL_BYTES = 256 * 1024  # rollout 파일은 5MB+ 가능 — 꼬리만 읽는다

# codex 어댑터(--json 실행)가 관측한 실시간 rate_limits — (dt, ts_iso, rl)
_codex_pushed: Optional[tuple[datetime, str, dict[str, Any]]] = None
_codex_account_pushed: dict[str, tuple[datetime, str, dict[str, Any]]] = {}


def update_codex_rate_limits(ts_iso: str, rl: dict[str, Any], *, config_dir: Optional[str] = None) -> None:
    """codex 어댑터 훅 — 방금 실행의 token_count 이벤트에서 본 rate_limits 를 저장.

    rollout 스냅샷은 run 사이에 stale — codex_usage() 는 파일 스캔 결과와 이 캐시 중
    timestamp 가 최신인 쪽을 쓴다. ts_iso 파싱 실패 시 현재 시각으로 대체.
    """
    global _codex_pushed
    if not isinstance(rl, dict):
        return
    dt = _parse_ts(ts_iso) or datetime.now(timezone.utc)
    if config_dir is not None and _norm(config_dir) != _norm(_codex_default_home()):
        key = _norm(config_dir)
        previous = _codex_account_pushed.get(key)
        if previous is None or dt > previous[0]:
            _codex_account_pushed[key] = (dt, dt.isoformat(), dict(rl))
        return
    if _codex_pushed is None or dt > _codex_pushed[0]:
        _codex_pushed = (dt, ts_iso if _parse_ts(ts_iso) else dt.isoformat(), dict(rl))


def _codex_session_roots() -> list[Path]:
    """테스트에서 monkeypatch 하기 위한 모듈 함수."""
    roots = [_codex_default_home() / "sessions"]
    try:  # Nabla 격리 홈의 codex 인스턴스들도 포함
        roots += sorted(cli_home_root().glob("codex*/sessions"))
    except OSError:
        pass
    return roots


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _latest_rate_limits(p: Path) -> Optional[tuple[Optional[str], dict[str, Any]]]:
    """파일 꼬리 256KB 를 역순 스캔해 가장 최신 rate_limits 이벤트 1건."""
    with p.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - _TAIL_BYTES))
        data = f.read()
    for line in reversed(data.decode("utf-8", errors="replace").splitlines()):
        if '"rate_limits"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue  # 꼬리 절단으로 깨진 첫 라인 등
        if not isinstance(obj, dict):
            continue
        payload = obj.get("payload")
        rl = payload.get("rate_limits") if isinstance(payload, dict) else None
        if isinstance(rl, dict):
            return obj.get("timestamp"), rl
    return None


def _codex_window(wid: str, w: dict[str, Any]) -> dict[str, Any]:
    minutes = w.get("window_minutes")
    if isinstance(minutes, (int, float)) and minutes <= 360:
        label = "Session (5h)"
    elif isinstance(minutes, (int, float)) and minutes >= 10080:
        label = "Weekly"
    elif isinstance(minutes, (int, float)):
        label = f"{int(minutes)}min window"
    else:
        label = wid
    resets = w.get("resets_at")  # unix epoch 초
    resets_iso = (
        datetime.fromtimestamp(resets, tz=timezone.utc).isoformat()
        if isinstance(resets, (int, float)) else None
    )
    pct = number(w.get("used_percent"))
    out = {
        "id": wid, "label": label,
        "percent": pct,
        "resets_at": resets_iso, "window_minutes": minutes,
    }
    if pct is not None:   # claude · antigravity 창과 같은 70/90 문턱 — 모르는 값에는 색을 정하지 않는다
        out["severity"] = _severity_of(pct)
    return out


def codex_usage(force: bool = False) -> dict[str, Any]:
    return _codex_usage_from(_codex_session_roots(), _codex_pushed)


def _codex_usage_from(roots: list[Path],
                      pushed: Optional[tuple[datetime, str, dict[str, Any]]]) -> dict[str, Any]:
    """세션 루트들의 마지막 rate_limits — 기본 계정은 실홈 + 격리홈 루트와 어댑터 push 를, 추가 계정은 자기 CODEX_HOME 의
    sessions 하나만 본다(어댑터 push 는 실홈 계정의 실행에서만 온다)."""
    base: dict[str, Any] = {
        "status": "no_data", "plan": None, "windows": [], "as_of": None,
        "quality": "measured", "fresh": False,  # 서버 보고 % 실측 — fresh = 1시간 이내
        "stale_seconds": None, "error": None,
        "source": "codex session log rate_limits snapshot + adapter push",
    }
    try:
        files: list[Path] = []
        for root in roots:
            if root.is_dir():
                # is_file() 가드 — glob 은 FIFO/장치 파일도 매치하며 open 시 영구 블록 가능
                files += (p for p in root.rglob("rollout-*.jsonl") if p.is_file())
        files = sorted(files, key=_mtime, reverse=True)[:15]
        # 루트가 여럿(실홈+격리홈)이라 mtime 순서가 이벤트 순서와 다를 수 있다 —
        # 파일별 최신 후보를 모아 timestamp 가 가장 최신인 1건을 채택.
        best: Optional[tuple[datetime, Optional[datetime], Optional[str], dict[str, Any]]] = None
        for p in files:
            try:
                hit = _latest_rate_limits(p)
            except OSError:
                continue
            if not hit:
                continue
            ts_str, rl = hit
            dt = _parse_ts(ts_str)  # None 이면 정렬용 최솟값, as_of/stale 은 null 로
            sort_dt = dt or datetime.min.replace(tzinfo=timezone.utc)
            if best is None or sort_dt > best[0]:
                best = (sort_dt, dt, ts_str, rl)
        # 어댑터 push 캐시가 파일 스캔보다 최신이면 채택(run 사이 stale 간극 메움)
        if pushed is not None and (best is None or pushed[0] > best[0]):
            best = (pushed[0], pushed[0], pushed[1], pushed[2])
        if best is None:
            return base
        _, ts_dt, ts_str, rl = best
        windows = [
            _codex_window(wid, rl[wid])
            for wid in ("primary", "secondary") if isinstance(rl.get(wid), dict)
        ]
        stale = (
            max(0, int((datetime.now(timezone.utc) - ts_dt).total_seconds()))
            if ts_dt else None
        )
        return {
            **base, "status": "ok", "plan": rl.get("plan_type"), "windows": windows,
            "as_of": ts_str if ts_dt else None,
            "stale_seconds": stale,
            "fresh": stale is not None and stale < 3600,
        }
    except Exception as e:
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})"}


_LA = "America/Los_Angeles"  # 쿼터일 경계 — 태평양 자정(로그 합산 프로바이더 공용)


# ── kimi / grok / antigravity (CLI 로그 기반) ──────────────────────
# kimi 는 D44 부터 공식 /usages API(kimi_account)로 계정 쿼터 실측 — 로그 토큰 합과 병기.
# grok은 headless 계정 쿼터가 없으며 로그에서 실측 토큰을 읽는다. 수동 quota는
# 공급자 한도가 아니라 사용자 예산이다. 로그의 일별 집계 경계는 태평양 자정이다.
# Nabla 는 이들을 격리홈(KIMI_CODE_HOME / GROK_HOME / 격리 HOME)에서 돌리므로 실홈과 격리홈
# 로그를 모두 스캔한다. 어떤 경우에도 예외를 밖으로 던지지 않는다.
_LOG_TAIL_BYTES = 4 * 1024 * 1024


def _quotas_path() -> Path:
    """사용자 설정 quota 파일 경로. 테스트에서 monkeypatch 하기 위한 모듈 함수."""
    return storage.root() / "config" / "usage_quotas.json"


def _load_usage_quotas() -> dict[str, Any]:
    """config/usage_quotas.json — 파일 부재 = quota 없음(게이지 % 미표시).

    형태: {"kimi": {"weekly_tokens": null}, "grok": {"daily_tokens": null}}.
    """
    try:
        p = _quotas_path()
        if not p.is_file():
            return {}
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _quota_value(provider: str, key: str) -> Optional[float]:
    """설정된 quota 숫자값(양수)만 반환 — null/비숫자/음수는 없음 취급."""
    v = (_load_usage_quotas().get(provider) or {}).get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        return float(v)
    return None


def _la_day() -> tuple[datetime, str]:
    """(태평양 자정 aware datetime, 다음 자정 ISO) — '오늘' 경계와 resets_at."""
    start = datetime.now(ZoneInfo(_LA)).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, (start + timedelta(days=1)).isoformat()


def _tail_text(p: Path, tail: int = _LOG_TAIL_BYTES) -> Optional[str]:
    """append-only 로그의 꼬리만 읽어 디코드. is_file/OSError 가드(FIFO 블록 방지)."""
    try:
        if not p.is_file():
            return None
        with p.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - tail))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return None


def _grok_log_paths() -> list[Path]:
    """grok inference 로그 후보 — 실홈 + Nabla 격리홈(grok-home*). 테스트 monkeypatch 지점."""
    roots = [Path.home() / ".grok" / "logs" / "unified.jsonl"]
    try:
        roots += sorted(cli_home_root().glob("grok-home*/logs/unified.jsonl"))
    except OSError:
        pass
    return roots


_GROK_SESSION_BYTES = 8 * 1024 * 1024    # 세션 기록 하나의 상한 - 보통 몇 KB 다


def _grok_session_paths() -> list[Path]:
    """2.x(Grok Build)가 세션마다 남기는 토큰 기록 `agent-host/sessions/<id>/usage.json` — 실홈 + Nabla 격리홈. 테스트 monkeypatch 지점.

    2.x 는 `unified.jsonl` 에 추론 줄을 더는 적지 않는다(2.0.25, 2026-12-25 실측, D862). 한 PC 에 두 판의 기록이 같이 있을 수 있어 둘 다 읽는다 - 같은 호출이
    두 곳에 적히지는 않는다."""
    out: list[Path] = []
    for home in (Path.home() / ".grok", *sorted(cli_home_root().glob("grok-home*"))):
        try:
            out += sorted(home.glob("agent-host/sessions/*/usage.json"))
        except OSError:
            continue
    return out


def _grok_session_turns(since: datetime) -> tuple[bool, list[tuple[datetime, int, Optional[float], Optional[float]]]]:
    """(기록이 있는가, `since` 뒤에 끝난 턴들의 `(끝난 때, 모델 호출 수, 입력, 출력)`). 모델을 부르지 않은 줄은 뺀다 - 한 턴이 빈 머리줄과 실제 줄 둘로 적힌다."""
    found, turns = False, []
    for path in _grok_session_paths():
        try:
            info = path.stat()
            found = True
            if info.st_mtime < since.timestamp() or info.st_size > _GROK_SESSION_BYTES:
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for turn in (doc.get("turns") if isinstance(doc, dict) else None) or []:
            if not isinstance(turn, dict):
                continue
            calls, ended = number(turn.get("modelCalls")), _parse_ts(turn.get("endedAt"))
            if calls and ended and ended >= since:
                turns.append((ended, int(calls), number(turn.get("inputTokens")), number(turn.get("outputTokens"))))
    return found, turns


def grok_usage(force: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "no_data", "plan": "Subscription (grok.com login)", "estimate": True,
        "quality": "measured", "quota_known": False,  # 토큰 합은 실측, 전체 quota 는 미상
        "requests_today": None, "tokens_today": None, "tokens_week": None,
        "coverage": "Observed CLI inference events; rotated or truncated logs may omit earlier calls",
        "quota_note": "Grok Build does not expose an account quota through its documented headless interface",
        "as_of": _now_iso(), "resets_at": None,
        "source": "grok CLI inference log and session usage records, summed (measured)",
    }
    try:
        day_start, resets = _la_day()
        week_start = day_start - timedelta(days=6)
        found = False
        reqs = ti = to = wi = wo = measured = week_measured = unknown = 0
        for p in _grok_log_paths():
            text = _tail_text(p)
            if text is None:
                continue
            found = True
            for line in text.splitlines():
                if "inference_done" not in line:  # 빠른 사전 필터
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(o, dict) or o.get("msg") != "shell.turn.inference_done":
                    continue
                dt = _parse_ts(o.get("ts"))
                if not (dt and dt >= week_start):
                    continue
                ctx = o.get("ctx") if isinstance(o.get("ctx"), dict) else {}
                inp, outp = number(ctx.get("prompt_tokens")), number(ctx.get("completion_tokens"))
                if inp is not None and outp is not None:
                    wi += inp
                    wo += outp
                    week_measured += 1
                if dt >= day_start:
                    reqs += 1
                    if inp is None or outp is None:
                        unknown += 1
                    else:
                        ti += inp
                        to += outp
                        measured += 1
        recorded, turns = _grok_session_turns(week_start)
        found = found or recorded
        for ended, calls, inp, outp in turns:
            known = inp is not None and outp is not None
            if known:
                wi += inp
                wo += outp
                week_measured += 1
            if ended >= day_start:
                reqs += calls
                if known:
                    ti += inp
                    to += outp
                    measured += 1
                else:
                    unknown += calls
        if not found:
            return base
        out = {**base, "status": "ok", "requests_today": reqs,
               "tokens_today": {"input": ti, "output": to, "total": ti + to} if measured else None,
               "tokens_week": {"input": wi, "output": wo, "total": wi + wo} if week_measured else None,
               "unknown_token_calls_today": unknown, "period_timezone": _LA,
               "period_start": day_start.isoformat(), "resets_at": None}
        quota = _quota_value("grok", "daily_tokens")
        if quota and measured and not unknown:  # 수동 예산은 공급자 쿼터와 구분한다
            out.update(quality="derived", quota_known=True,
                       quota={"daily_tokens": quota},
                       percent=round((ti + to) / quota * 100, 1), quota_source="configured_budget",
                       resets_at=resets)
        return out
    except Exception as e:
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})"}


# ── kimi 계정 쿼터 (Kimi Code /usages API, D44) ─────────────────────
# ~/.kimi-code/credentials/kimi-code.json 의 OAuth access_token 으로 실시간 조회 —
# usage(주간 쿼터) + limits[](5시간 창 등) + parallel + membership. 실패는 status 로만.
_KIMI_USAGES_URL = "https://api.kimi.com/coding/v1/usages"
_KIMI_ME_URL = "https://api.kimi.com/coding/v1/me"


def _kimi_creds_path() -> Path:
    """테스트에서 monkeypatch 하기 위한 모듈 함수."""
    fallback = Path(os.environ.get("KIMI_CODE_HOME") or Path.home() / ".kimi-code") / "credentials" / "kimi-code.json"
    return fallback


def _kimi_extra_creds_paths() -> list[Path]:
    """Nabla 격리홈(.cli-home/kimi-code-home*)의 kimi 크레덴셜들. 테스트 monkeypatch 지점.

    ⚠️ 왜 실홈만 보면 안 되는가(2026-08-03 실측): kimi 는 갱신할 때마다 refresh_token 을
    **회전**시킨다(옛 것은 즉시 invalid_grant). 그런데 kimi 어댑터는 크레덴셜을 격리홈으로
    복사해 실행하고 갱신분을 **격리홈 base 로만** 회수하므로(kimi_cli 독스트링), Nabla 로
    kimi 노드를 한 번 돌리면 실홈 파일의 refresh_token 이 그 순간 죽는다. 살아 있는 계보가
    격리홈에 있는 것이다 — 그래서 후보를 모아 **가장 최신 것**으로 갱신하고, 갱신 결과를
    실홈을 포함한 모든 후보에 되써서 계보를 다시 하나로 모은다.

    ⚠️ 다른 계정의 격리홈은 후보가 아니다(D721). 계정을 고른 노드의 격리홈(`kimi-code-home-account-…`)은 그 계정 폴더의 `credentials/`
    를 가리키므로, 섞으면 기본 계정의 갱신 결과를 다른 계정 파일에 되써 그 계정의 로그인을 덮는다. 링크된 `credentials/` 도 기본 폴더의 것만 받는다.
    """
    root = cli_home_root()
    if not root.is_dir():
        return []
    try:
        default = _kimi_creds_path().parent.resolve()
    except OSError:
        default = None
    out = []
    for p in root.glob("kimi-code-home*/credentials/kimi-code.json"):
        if p.parent.parent.name.startswith("kimi-code-home-account-") or not p.is_file():
            continue
        creds = p.parent
        try:
            linked = creds.is_symlink() or bool(getattr(creds, "is_junction", lambda: False)())
            if linked and (default is None or creds.resolve() != default):
                continue
        except OSError:
            continue
        out.append(p)
    return sorted(out)


def _fetch_kimi_usages(token: str) -> dict[str, Any]:
    """HTTP 페치 분리 — 테스트에서 monkeypatch 대상."""
    req = urllib.request.Request(_KIMI_USAGES_URL,
                                 headers={"Authorization": f"Bearer {token}"})
    with usage_sources.open_signed_in(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_kimi_profile_email(token: str) -> Optional[str]:
    """공식 CLI의 /me 조회에서 메일 한 칸만 고른다. 실패가 쿼터 조회를 깨뜨리지 않는다."""
    req = urllib.request.Request(_KIMI_ME_URL,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with usage_sources.open_signed_in(req, timeout=8) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
        return _email_of(doc.get("email")) if isinstance(doc, dict) else None
    except Exception:  # noqa: BLE001 — 토큰·원문·예외 메시지는 밖으로 나가지 않는다
        return None


# ── kimi access token 자동 갱신 ─────────────────────────────────────
# ⚠️ kimi access token 은 **수명이 900초(15분)** 다(크레덴셜 파일 expires_in 실측).
# 그래서 갱신 없이 파일만 읽으면 /usages 는 사실상 항상 401 이고 패널이 늘 비어 보인다
# ("kimi 노드를 방금 돌린 15분" 안에만 성공). CLI 는 실행할 때마다 refresh_token grant 로
# 갱신하므로 대화형 `/usage` 는 늘 나온다 — 여기서 같은 일을 한다.
#
# 값은 kimi CLI 바이너리 실측(2026-08-03): KIMI_CODE_FLOW_CONFIG 의 oauthHost/clientId,
# 엔드포인트 `${oauthHost}/api/oauth/token`, form 3필드(client_id·grant_type·refresh_token).
#
# ⚠️ **새 refresh_token 을 반드시 파일에 되쓴다.** CLI 의 tokenFromResponse 는 응답에
# refresh_token 이 없으면 예외를 던진다 = 서버가 매번 새로 준다(회전). 갱신만 하고 안 쓰면
# 회전된 순간 파일에 남은 옛 refresh_token 이 죽어 **사용자가 kimi 에 다시 로그인**해야 한다.
# 쓰기는 같은 dir 임시파일 → os.replace 원자 교체라, 실패해도 원본은 그대로 남는다.
# (CLI 가 동시에 갱신하면 둘 중 나중 쓰기가 이긴다 — 각자 유효한 토큰이라 무해하다.)
_KIMI_CLIENT_ID = "17e5f671-d194-4dfb-9706-5516cb48c098"
_KIMI_OAUTH_HOST_DEFAULT = "https://auth.kimi.com"
_KIMI_REFRESH_SKEW = 60          # 만료 임박(60초 이내)도 미리 갱신 — 조회 중 만료 방지


def _kimi_oauth_host() -> str:
    """CLI 와 같은 우선순위의 OAuth 호스트(자체 호스팅·스테이징 대응)."""
    import os

    return (os.environ.get("KIMI_CODE_OAUTH_HOST")
            or os.environ.get("KIMI_OAUTH_HOST") or _KIMI_OAUTH_HOST_DEFAULT).rstrip("/")


def _fetch_kimi_refresh(refresh_token: str) -> dict[str, Any]:
    """refresh_token grant — HTTP 분리(테스트 monkeypatch 대상).

    실패는 예외로 올린다(호출부가 잡아 원본 크레덴셜을 건드리지 않고 물러난다).
    """
    body = urllib.parse.urlencode({
        "client_id": _KIMI_CLIENT_ID,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{_kimi_oauth_host()}/api/oauth/token", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with usage_sources.open_signed_in(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _kimi_write_creds(path: Path, creds: dict[str, Any]) -> None:
    """크레덴셜 원자적 교체 — 같은 dir 임시파일에 0600 으로 쓰고 os.replace.

    같은 dir 이어야 os.replace 가 원자적이다(다른 파일시스템이면 아니다).
    """
    import os

    tmp = path.with_name(f".{path.name}.nabla-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(creds, f)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)


def _kimi_refresh_creds(paths: list[Path], creds: dict[str, Any]) -> Optional[str]:
    """만료된 access_token 을 갱신하고 **모든 후보 파일**에 되쓴다. 새 access_token 또는 None.

    여러 곳에 쓰는 이유는 위 _kimi_extra_creds_paths 주석 참조 — 회전 때문에 유효한
    refresh_token 은 항상 하나뿐이라, 갱신할 때마다 실홈·격리홈을 같은 값으로 모아 두면
    대화형 kimi 와 Nabla 가 서로의 토큰을 죽이지 않는다.
    토큰 값은 로그·예외 메시지 어디에도 싣지 않는다.
    """
    rt = creds.get("refresh_token")
    if not isinstance(rt, str) or not rt:
        return None
    try:
        d = _fetch_kimi_refresh(rt)
    except Exception:  # noqa: BLE001 — 갱신 실패는 '사용량 못 봄'일 뿐, 원본은 그대로
        return None
    at = d.get("access_token")
    expires_in = d.get("expires_in")
    if not isinstance(at, str) or not at:
        return None
    try:
        expires_in = int(expires_in)
    except (TypeError, ValueError):
        return None
    merged = dict(creds)          # 모르는 키(device 정보 등)는 보존 — CLI 와 같은 병합 규칙
    merged["access_token"] = at
    merged["refresh_token"] = d.get("refresh_token") or rt   # 회전분 반영, 없으면 기존 유지
    merged["expires_in"] = expires_in
    merged["expires_at"] = int(time.time()) + expires_in
    if isinstance(d.get("scope"), str):
        merged["scope"] = d["scope"]
    if isinstance(d.get("token_type"), str):
        merged["token_type"] = d["token_type"]
    wrote = 0
    for p in paths:
        try:
            _kimi_write_creds(p, merged)
            wrote += 1
        except OSError:
            continue        # 한 곳이 막혀도 나머지는 갱신 — 계보는 하나만 살아도 이어진다
    if not wrote:
        # 어디에도 못 썼으면 갱신분을 버린다 — 회전된 refresh_token 을 아무 데도 못 남긴 채
        # 다음 갱신이 영영 실패하는 상태보다, 이번 조회를 포기하는 편이 안전하다.
        return None
    return at


def _int_or_none(v: Any) -> Optional[int]:
    # /usages 는 숫자를 문자열로 준다("100") — int 외형 외엔 None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _kimi_quota_window(label: str, blk: dict[str, Any]) -> dict[str, Any]:
    limit = _int_or_none(blk.get("limit"))
    used = _int_or_none(blk.get("used"))
    pct = round(used / limit * 100, 1) if (limit and used is not None) else None
    out = {"label": label, "limit": limit, "used": used,
           "remaining": _int_or_none(blk.get("remaining")), "percent": pct,
           "resets_at": blk.get("resetTime")}
    if pct is not None:
        out["severity"] = _severity_of(pct)
    return out


def kimi_account() -> dict[str, Any]:
    """Kimi Code /usages 실시간 계정 쿼터. 어떤 경우에도 예외를 밖으로 던지지 않는다.

    토큰 값은 로그·에러·응답 어디에도 싣지 않는다(claude_usage 와 같은 계약).
    access token 수명이 15분뿐이라 만료 시 CLI 와 같은 refresh_token grant 로 스스로
    갱신한다(_kimi_refresh_creds). 갱신까지 실패하면 auth_expired — `kimi login` 필요."""
    # 후보 = 실홈 + Nabla 격리홈들. 회전 때문에 살아 있는 계보가 실홈이 아닐 수 있다
    # (_kimi_extra_creds_paths 주석) — expires_at 이 가장 늦은 것이 마지막으로 갱신된 계보다.
    # 명시적으로 고른 홈·WSL 로그인은 호스트 기본 계정의 격리 사본과 다른 계보다.
    # 같은 메일이어도 독립 로그인 토큰을 섞거나 회전 결과를 다른 계정 파일에 되쓰지 않는다.
    extras = [] if os.environ.get("KIMI_CODE_HOME") else _kimi_extra_creds_paths()
    return _kimi_account_from([_kimi_creds_path(), *extras])


def _kimi_account_from(candidates: list[Path]) -> dict[str, Any]:
    """한 계보(같은 refresh_token 을 돌려 쓰는 자격 파일들)의 계정 쿼터. 갱신분은 그 계보의 파일에만 되쓴다 —
    Settings 에서 더한 Kimi 계정은 자기 파일 하나가 계보라 기본 계정의 파일을 건드리지 않는다."""
    base: dict[str, Any] = {"status": "error", "error": None, "windows": [],
                            "membership": None, "parallel_limit": None}
    paths = [p for p in candidates if _profile_is_file(p)]
    if not paths:
        return {**base, "status": "no_auth", "failure_kind": "missing-credentials"}
    loaded: list[tuple[int, Path, dict[str, Any]]] = []
    for p in paths:
        try:
            c = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(c, dict) or not c.get("access_token"):
            continue
        loaded.append((_int_or_none(c.get("expires_at")) or 0, p, c))
    if not loaded:
        return {**base, "status": "no_auth", "error": "Could not read the credentials file",
                "failure_kind": "missing-credentials"}
    _, selected_path, creds = max(loaded, key=lambda t: t[0])
    known_email = _read_identity("kimi", selected_path)[0]
    token = creds["access_token"]
    # 만료·임박이면 CLI 와 같은 refresh_token grant 로 갱신(수명 15분 — 위 주석 참조).
    # 실패하면 옛 토큰 그대로 진행한다 — 아래 401 경로가 auth_expired 로 안내한다.
    exp = creds.get("expires_at")
    try:
        expired = int(exp) <= int(time.time()) + _KIMI_REFRESH_SKEW
    except (TypeError, ValueError):
        expired = True          # expires_at 을 못 읽으면 갱신을 시도해 보는 쪽이 낫다
    if expired:
        token = _kimi_refresh_creds(paths, creds) or token
    try:
        d = _fetch_kimi_usages(token)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {**base, "status": "auth_expired",
                    "error": f"HTTP {e.code} — run kimi once in a terminal to refresh", **_http_failure(e)}
        return {**base, "status": "error", "error": f"HTTP {e.code}", **_http_failure(e)}
    except Exception as e:  # 타임아웃/네트워크 등
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})", **_failure_of_exc(e)}
    windows: list[dict[str, Any]] = []
    if isinstance(d.get("usage"), dict):
        windows.append(_kimi_quota_window("Weekly", d["usage"]))
    for w in d.get("limits") or []:
        if not isinstance(w, dict) or not isinstance(w.get("detail"), dict):
            continue
        win = w.get("window") if isinstance(w.get("window"), dict) else {}
        mins = win.get("duration")
        if mins == 300:
            label = "Session (5h)"
        elif isinstance(mins, (int, float)):
            label = f"{int(mins)}min window"
        else:
            label = "Window"
        windows.append(_kimi_quota_window(label, w["detail"]))
    user = d.get("user") if isinstance(d.get("user"), dict) else {}
    email = _email_of(user.get("email")) or known_email or _fetch_kimi_profile_email(token)
    if email:
        for path in paths:
            try:
                stat = path.stat()
                _identity_cache[f"kimi:{_norm(path)}"] = (stat.st_mtime, stat.st_size, (email, None),
                                                         _kimi_identity(token))
            except OSError:
                pass
    membership = (user.get("membership") or {}).get("level") \
        if isinstance(user.get("membership"), dict) else None
    parallel = d.get("parallel") if isinstance(d.get("parallel"), dict) else {}
    return {**base, "status": "ok", "windows": windows, "membership": membership,
            "email": email,
            "parallel_limit": _int_or_none(parallel.get("limit"))}


def _kimi_wire_paths() -> list[Path]:
    """kimi 세션 wire.jsonl 후보 — 구형 실홈(~/.kimi)·신형 실홈(~/.kimi-code) + Nabla 격리홈
    (kimi-share*=구형, kimi-code-home*=신형). 신형 wire 는 sessions/<wd>/session_*/agents/<agent>/
    아래에 있다. 테스트 monkeypatch 지점."""
    roots: list[Path] = []
    legacy = Path.home() / ".kimi" / "sessions"
    if legacy.is_dir():
        roots += [p for p in legacy.glob("*/*/wire.jsonl")]
    new = _kimi_creds_path().parent.parent / "sessions"
    if new.is_dir():
        roots += [p for p in new.glob("*/*/agents/*/wire.jsonl")]
    try:
        roots += list(cli_home_root().glob("kimi-share*/sessions/*/*/wire.jsonl"))
        roots += list(cli_home_root().glob("kimi-code-home*/sessions/*/*/agents/*/wire.jsonl"))
    except OSError:
        pass
    return roots


def kimi_usage(force: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "no_data", "plan": "Subscription (Kimi Code)", "estimate": True,
        "quality": "measured", "quota_known": False,  # 토큰 합은 실측, 전체 quota 는 미상
        "requests_today": None, "tokens_today": None, "tokens_week": None,
        "as_of": _now_iso(), "resets_at": None,
        "source": ("kimi session wire.jsonl usage, summed "
                   "(measured — new usage.record / old StatusUpdate)"),
    }
    try:
        day_start, resets = _la_day()
        week_start = day_start - timedelta(days=6)  # 주간 quota 창(오늘 포함 최근 7일)
        found = False
        reqs = ti = to = wi = wo = 0
        for p in _kimi_wire_paths():
            text = _tail_text(p)
            if text is None:
                continue
            found = True
            for line in text.splitlines():
                if "token_usage" not in line and "usage.record" not in line:  # 빠른 사전 필터
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(o, dict) and o.get("type") == "usage.record":
                    # 신형 standalone kimi(KIMI_CODE_HOME) — 레코드당 API 1회 실측, time=epoch ms
                    tu = o.get("usage")
                    if not isinstance(tu, dict):
                        continue
                    dt = _parse_epoch(o.get("time"), ms=True)
                    i = sum(int(tu.get(k) or 0)
                            for k in ("inputOther", "inputCacheRead", "inputCacheCreation"))
                    o_ = int(tu.get("output") or 0)
                else:
                    # 구형 kimi-cli(KIMI_SHARE_DIR) — StatusUpdate.token_usage, timestamp=epoch 초
                    msg = o.get("message") if isinstance(o, dict) else None
                    payload = msg.get("payload") if isinstance(msg, dict) else None
                    tu = payload.get("token_usage") if isinstance(payload, dict) else None
                    if not isinstance(tu, dict):
                        continue
                    dt = _parse_epoch(o.get("timestamp"))  # epoch 초(float)
                    i = sum(int(tu.get(k) or 0)
                            for k in ("input_other", "input_cache_read", "input_cache_creation"))
                    o_ = int(tu.get("output") or 0)
                if not (dt and dt >= week_start):
                    continue
                wi += i
                wo += o_
                if dt >= day_start:
                    reqs += 1
                    ti += i
                    to += o_
        account = kimi_account()  # D44: 공식 계정 쿼터 — 로그가 없어도 이것만으로 표시 가치
        # 계정 조회의 상태 — `account` 는 ok 일 때만 붙으므로 실패 사유(no_auth · auth_expired …)를 계정 칸(`accounts[]`)이 읽을 자리
        base["account_status"] = account.get("status")
        if not found:
            if account.get("status") == "ok":
                return {**base, "status": "ok", "quota_known": True, "account": account,
                        "source": base["source"] + " + Kimi Code /usages account quota (measured)"}
            return {**base, **_carry_failure(account)}
        out = {**base, "status": "ok", "requests_today": reqs,
               "tokens_today": {"input": ti, "output": to, "total": ti + to},
               "tokens_week": {"input": wi, "output": wo, "total": wi + wo},
               "resets_at": resets}
        quota = _quota_value("kimi", "weekly_tokens")
        if quota:  # 사용자 설정 quota 가 있을 때만 % 파생
            out.update(quality="derived", quota_known=True,
                       quota={"weekly_tokens": quota},
                       percent=round((wi + wo) / quota * 100, 1))
        # 공식 계정 쿼터가 오면 % 는 그쪽이 정본(설정 quota 파생보다 우선)
        if account.get("status") == "ok":
            out["quota_known"] = True
            out["account"] = account
            weekly = next((w for w in account["windows"] if w["label"] == "Weekly"), None)
            if weekly and weekly.get("percent") is not None:
                out["percent"] = weekly["percent"]
                out["quality"] = "measured"
                out.pop("quota", None)
            if account.get("membership"):
                out["plan"] = f"Subscription (Kimi Code · {account['membership']})"
            out["source"] = base["source"] + " + Kimi Code /usages account quota (measured)"
        else:
            if account.get("status") != "no_auth":
                out["account_error"] = account.get("error") or account["status"]
            out.update(_carry_failure(account))   # 창이 `account` 아래라 실패 칸을 최상위로 올린다 — 화면이 사유를 말한다
        return out
    except Exception as e:
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})"}


def _agy_history_paths() -> list[Path]:
    """antigravity history.jsonl 후보 — 실홈 + Nabla 격리홈. 테스트 monkeypatch 지점."""
    roots = [Path.home() / ".gemini" / "antigravity-cli" / "history.jsonl"]
    try:
        roots += sorted(cli_home_root().glob(
            "antigravity-home*/.gemini/antigravity-cli/history.jsonl"))
    except OSError:
        pass
    return roots


AGY_USAGE_TIMEOUT = 12

# Antigravity CLI 실패 출력 분류 표지 — 원문(stderr/stdout)은 메모리 안에서만 판정하고 응답에는 고정 문구만 싣는다(D30).
_AGY_AUTH_MARKERS = (
    "authentication required",
    "not logged in",
    "please sign in",
    "sign in to",
    "unauthenticated",
    "invalid_grant",
    "token expired",
    "auth expired",
    "authentication failed",
    "login required",
    "no controlling terminal",
    "cannot complete interactive login",
    "launch the cli without arguments to sign in",
)
_AGY_RATE_LIMIT_MARKERS = (
    "rate limit",
    "too many requests",
    "resource_exhausted",
    "http 429",
    "status 429",
)
_AGY_NETWORK_MARKERS = (
    "no such host",
    "dial tcp",
    "connection refused",
    "connection reset",
    "network is unreachable",
    "temporary failure in name resolution",
    "i/o timeout",
    "tls handshake",
    "econnrefused",
    "enotfound",
    "host unreachable",
    "deadline exceeded",
    "timed out",
    "timeout",
)


def _classify_antigravity_failure(stdout: str, stderr: str) -> dict[str, Any]:
    """`agy -p /usage` 실패 출력에서 인증 만료 · 429 · 네트워크 실패를 분류한다. 원문은 절대 반환하지 않는다."""
    json_error = ""
    if stdout:
        try:
            doc = json.loads(stdout)
        except ValueError:
            doc = None
        if isinstance(doc, dict) and isinstance(doc.get("error"), str):
            json_error = doc["error"]
    haystack = "\n".join(part for part in (json_error, stderr, stdout) if part).lower()
    if any(marker in haystack for marker in _AGY_AUTH_MARKERS):
        return {"status": "auth_expired", "windows": [], "error": "Sign in to Antigravity again",
                "failure_kind": "stale-token"}
    if any(marker in haystack for marker in _AGY_RATE_LIMIT_MARKERS):
        return {"status": "error", "windows": [], "error": "Antigravity quota lookup rate limited",
                "failure_kind": "rate-limited"}
    if any(marker in haystack for marker in _AGY_NETWORK_MARKERS):
        return {"status": "error", "windows": [], "error": "Antigravity quota lookup failed (network)",
                "failure_kind": "network"}
    return {"status": "error", "windows": [], "error": "Antigravity quota lookup failed"}


def _fetch_antigravity_quota() -> dict[str, Any]:
    """공식 CLI 자체 명령이다. 프롬프트 추론·도구 실행 없이 계정 상태만 읽는다."""
    from backend.executor.adapters.cli_common import agy_env, clean_env, no_browser_env, run_sync

    command = shutil.which("agy")
    if not command:
        return {"status": "unavailable", "windows": []}
    # 환경은 어댑터(antigravity_cli)와 같은 clean_env — Nabla 의 `.env` 키·DB URL 을 넘기지 않는다(D117, V2-A-8). 폴링이 이 호출을
    # 매 주기 띄우므로 agy 의 자기 업데이트를 끄고(S19) 브라우저 실행 억제 환경(`no_browser_env`)과 제어 터미널 없는 `run_sync` 로
    # 미인증 시 대화형 OAuth 창이 뜨지 않게 막는다.
    proc = run_sync([command, "-p", "/usage", "--output-format", "json", "--print-timeout", "10s"],
                    timeout=AGY_USAGE_TIMEOUT, env=no_browser_env(agy_env(clean_env())), console=False)
    if proc.returncode:
        # stderr에 로그인 정보·URL이 섞일 수 있으므로 원문을 응답에 넣지 않고 분류 결과만 반환한다.
        return _classify_antigravity_failure(proc.stdout or "", proc.stderr or "")
    return json.loads(proc.stdout)


def _antigravity_label(group: Any, window: Any) -> str:
    """창의 이름은 다른 벤더처럼 기간이 먼저다(`Weekly · Gemini`, `5h · Claude and GPT`) - `Claude and GPT models · weekly` 는 좁은 칸에서 두 창이 같은 글로 잘렸다."""
    scope = re.sub(r"\s+models$", "", str(group or ""), flags=re.IGNORECASE)
    period = str(window or "")
    return " · ".join(part for part in (period[:1].upper() + period[1:], scope) if part) or "Models"


def antigravity_account() -> dict[str, Any]:
    """2026-09-09 실측 command.data.groups[].buckets[]의 공식 한도를 정규화한다."""
    base = {"status": "no_data", "windows": [], "as_of": _now_iso(),
            "source": "Antigravity CLI /usage (official account quota)"}
    try:
        data = _fetch_antigravity_quota()
        if data.get("status") != "SUCCESS":
            if data.get("status") == "ERROR" and not data.get("failure_kind"):
                data = _classify_antigravity_failure(json.dumps(data), "")
            out: dict[str, Any] = {**base, "status": data.get("status", "no_data"),
                                   "error": data.get("error") or "Account quota is unavailable"}
            for key in ("failure_kind", "retry_at"):
                if data.get(key):
                    out[key] = data[key]
            return out
        command = data.get("command") or {}
        if command.get("name") not in ("usage", "quota"):
            return base
        windows = []
        for group in (command.get("data") or {}).get("groups") or []:
            for bucket in group.get("buckets") or []:
                remaining = number(bucket.get("remaining_fraction"))
                if remaining is None or remaining > 1:
                    continue
                percent = round((1 - remaining) * 100, 3)
                windows.append({"id": bucket.get("id"),
                                "label": _antigravity_label(group.get("name"), bucket.get("window")),
                                "scope_model": group.get("name"),
                                "scope_families": (["gemini"] if str(bucket.get("id", "")).startswith("gemini-")
                                                   else ["claude", "gpt"] if str(bucket.get("id", "")).startswith("3p-") else []),
                                "percent": percent, "remaining_percent": round(remaining * 100, 3),
                                "resets_at": bucket.get("reset_time"), "severity": _severity_of(percent)})
        return {**base, "status": "ok" if windows else "no_data", "windows": windows}
    except Exception as exc:
        return {**base, "status": "error", "error": f"Quota lookup failed ({type(exc).__name__})", **_failure_of_exc(exc)}


def antigravity_usage(force: bool = False) -> dict[str, Any]:
    """프롬프트 기록과 공식 계정 쿼터를 병기한다. 토큰 실측은 실행 원장이 담당한다."""
    base: dict[str, Any] = {
        "status": "no_data", "plan": "Google Antigravity", "estimate": True,
        "quality": "estimated", "quota_known": False, "tokens_today": None,
        "requests_today": None, "as_of": _now_iso(), "resets_at": None,
        "source": "Antigravity CLI history + official /usage",
    }
    try:
        day_start, resets = _la_day()
        found = False
        reqs = 0
        for p in _agy_history_paths():
            text = _tail_text(p)
            if text is None:
                continue
            found = True
            for line in text.splitlines():
                if '"timestamp"' not in line:  # 빠른 사전 필터
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                dt = _parse_epoch(o.get("timestamp"), ms=True) if isinstance(o, dict) else None
                if dt and dt >= day_start and not str(o.get("display") or "").startswith("/"):
                    reqs += 1
        account = antigravity_account()
        out = {**base, "requests_today": reqs if found else None, "period_timezone": _LA,
               "account_status": account.get("status")}
        if account.get("status") == "ok":
            out.update(status="ok", quality="measured", quota_known=True, account=account,
                       windows=account["windows"], as_of=account["as_of"])
        elif found:
            out.update(status="ok", account_error=account.get("error") or account["status"], **_carry_failure(account))
        else:
            acct_status = account.get("status")
            if acct_status in ("auth_expired", "error"):
                out["status"] = acct_status
            out.update(account_error=account.get("error") or acct_status, **_carry_failure(account))
        return out
    except Exception as e:
        return {**base, "status": "error", "error": f"Usage lookup failed ({type(e).__name__})"}


# ── 스냅샷 (TTL 캐시 + 로컬 집계 결합) ──────────────────────────────
_TTL = {"claude": 60.0, "codex": 30.0,
        "kimi": 30.0, "grok": 60.0, "antigravity": 60.0, "cursor": 60.0, "gemini": 60.0}
_FORCE_MIN_INTERVAL = 3.0  # refresh=1 남용(외부 OAuth 호출·파일 스캔 증폭) 방어
_RATE_LIMIT_COOLDOWN = 300.0  # Retry-After 없는 429는 5분부터, 연속 실패면 최대 1시간
_RATE_LIMIT_RECOVERY = 3600.0  # 마지막 대기가 끝난 뒤 한 시간 동안 일반 조회 간격을 유지한다
_NETWORK_FAILURE_BACKOFF = 120.0  # 네트워크·DNS·타임아웃 실패는 2분부터 2배씩, 최대 1시간
_AUTH_FAILURE_BACKOFF = 300.0     # 인증 만료 실패는 5분부터 2배씩, 최대 1시간
_FAILURE_BACKOFF_MAX = 3600.0
_FAILURE_BACKOFF_MAX_STREAK = 6
_rate_limit_streaks: dict[str, int] = {}
_rate_limit_pacing: dict[str, tuple[float, float]] = {}  # key -> (회복 기한 monotonic, 조회 간격 하한)
_failure_backoff: dict[str, tuple[str, int, float]] = {}  # key -> (auth|network, streak, 다음 조회 monotonic)
_sign_in_changes = 0                                      # 로그인 · 로그아웃이 끝난 횟수
_cache: dict[str, tuple[float, dict[str, Any]]] = {}  # name -> (monotonic, value)
_provider_locks = {name: Lock() for name in _TTL}
_account_config_guard = Lock()
_account_generation = 0

# 예열 루프 깨우기 레지스트리 — 폴링 설정(켬·끔·주기)이나 프로바이더 활성 상태 변경을 대기 중인 `main.warm_usage` 에 즉시 알린다.
_poll_wake_lock = Lock()
_poll_wakes: set[tuple[Any, Any]] = set()


def register_poll_wake(loop: Any, event: Any) -> None:
    """실행 중인 예열 루프의 `(event_loop, asyncio.Event)` 를 등록한다."""
    with _poll_wake_lock:
        _poll_wakes.add((loop, event))


def unregister_poll_wake(loop: Any, event: Any) -> None:
    """예열 루프 종료 시 등록을 해제한다."""
    with _poll_wake_lock:
        _poll_wakes.discard((loop, event))


def notify_poll_config_changed() -> None:
    """사용량 폴링 설정이나 프로바이더 활성 상태가 바뀔 때 대기 중인 예열 루프를 즉시 깨운다."""
    with _poll_wake_lock:
        targets = list(_poll_wakes)
    for loop, event in targets:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass


_PROVIDER_INSTANCE_ALIASES: dict[str, str] = {
    "claude": "claude",
    "claudeagent": "claude",
    "claude-code": "claude",
    "codex": "codex",
    "kimi": "kimi",
    "kimi-cli": "kimi",
    "grok": "grok",
    "grok-cli": "grok",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "cursor": "cursor",
    "cursor-agent": "cursor",
    "gemini": "gemini",
    "gemini-cli": "gemini",
}


def _provider_from_instance(instance_id: Any, driver: Any = None) -> Optional[str]:
    """엔진 instance id · 드라이버 이름에서 사용량 프로바이더 id 를 찾는다(`nabla-*` 특화 에이전트는 제외)."""
    if isinstance(driver, str) and driver.strip():
        hit = _PROVIDER_INSTANCE_ALIASES.get(driver.strip().lower())
        if hit is not None:
            return hit
    if isinstance(instance_id, str) and instance_id.strip() and not instance_id.startswith("nabla-"):
        return _PROVIDER_INSTANCE_ALIASES.get(instance_id.strip().lower())
    return None


def _read_json_with_mtime(path: Path) -> Optional[tuple[dict[str, Any], int]]:
    """로컬 JSON 설정 파일과 `st_mtime_ns` 를 읽는다. 없거나 깨졌거나 네트워크 경로면 None."""
    if _blocked_network_path(path):
        return None
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > _PROFILE_MAX_BYTES:
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    return (doc, st.st_mtime_ns) if isinstance(doc, dict) else None


def _provider_states_from_instances(instances: Any) -> dict[str, bool]:
    """`providerInstances` 맵에서 프로바이더별 활성(True) · 비활성(False) 상태를 읽는다."""
    if not isinstance(instances, dict):
        return {}
    states: dict[str, bool] = {}
    for iid, raw in instances.items():
        if not isinstance(iid, str) or iid.startswith("nabla-") or not isinstance(raw, dict):
            continue
        provider = _provider_from_instance(iid, raw.get("driver"))
        if provider is None:
            continue
        cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}
        enabled = not (raw.get("enabled") is False or cfg.get("enabled") is False)
        states[provider] = states.get(provider, False) or enabled
    return states


def _provider_states_from_chat_engines_doc(doc: dict[str, Any]) -> dict[str, bool]:
    """`config/chat-engines.json` 에서 프로바이더별 활성(True) · 비활성(False) 상태를 읽는다."""
    engines = doc.get("engines")
    if not isinstance(engines, dict):
        return {}
    known = doc.get("known") if isinstance(doc.get("known"), dict) else {}
    added_drivers: dict[str, str] = {}
    for row in known.get("added") if isinstance(known.get("added"), list) else ():
        if isinstance(row, dict) and isinstance(row.get("instanceId"), str) and isinstance(row.get("driver"), str):
            added_drivers[row["instanceId"]] = row["driver"]
    states: dict[str, bool] = {}
    for iid, row in engines.items():
        if not isinstance(iid, str) or iid.startswith("nabla-") or iid.startswith("hub-") or not isinstance(row, dict):
            continue
        if not isinstance(row.get("enabled"), bool):
            continue
        provider = _provider_from_instance(iid, added_drivers.get(iid))
        if provider is None:
            continue
        states[provider] = states.get(provider, False) or row["enabled"]
    return states


def _chat_engines_store_path() -> Optional[Path]:
    """`config/chat-engines.json` 경로. 테스트 conftest 가 실 체크아웃 파일을 봉인하는 이음매."""
    from backend import chat_engines

    return chat_engines._store_path()


def _engine_settings_paths() -> list[Path]:
    """채팅 엔진의 `userdata/settings.json` 후보 경로. 테스트 conftest 가 실 머신 경로를 봉인하는 이음매."""
    from backend import chat_engine_supervisor

    candidates: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        if _blocked_network_path(p):
            return
        key = _norm(p)
        if key not in seen:
            seen.add(key)
            candidates.append(p)

    sup = chat_engine_supervisor.current()
    if sup is not None and getattr(sup, "cfg", None) is not None and getattr(sup.cfg, "home", None):
        home = Path(sup.cfg.home)
        if str(home) not in ("", "."):
            add(home / "userdata" / "settings.json")
    env_home = (os.environ.get(chat_engine_supervisor.HOME_ENV) or "").strip()
    if env_home:
        add(Path(env_home) / "userdata" / "settings.json")
    root = storage.root()
    if root.name.lower() == "data":
        add(root.parent / "engine" / "userdata" / "settings.json")
    try:
        add(chat_engine_supervisor.builtin_home(root, Path.home()) / "userdata" / "settings.json")
    except (OSError, RuntimeError):
        pass
    return candidates


def disabled_providers(*, agents: Optional[list[dict[str, Any]]] = None,
                       catalog: Optional[dict[str, dict]] = None) -> set[str]:
    """지금 비활성화된 사용량 프로바이더 집합을 재시작 없이 실시간으로 읽는다.

    출처:
      1. 엔진 `userdata/settings.json` · `registry/settings.json` 의 `providerInstances.<id>.enabled == false`
      2. `config/chat-engines.json` 의 `engines.<id>.enabled == false`
         (1과 2가 같은 프로바이더에 대해 반대 값을 가질 때는 더 최근에 수정된 파일이 이긴다.)
      3. `registry/roster/*.json` 에서 해당 프로바이더의 로스터 에이전트가 하나 이상 있고 전부 `enabled: false`
      4. `registry/models.json` 에서 해당 프로바이더의 기본 CLI 엔트리가 하나 이상 있고 전부 `available: false`
    """
    from backend import roster

    latest_switch: dict[str, tuple[int, bool]] = {}

    def record(states: dict[str, bool], mtime_ns: int) -> None:
        for provider, enabled in states.items():
            prev = latest_switch.get(provider)
            if prev is None or mtime_ns > prev[0] or (mtime_ns == prev[0] and not enabled):
                latest_switch[provider] = (mtime_ns, enabled)

    settings_candidates = list(_engine_settings_paths())
    reg_settings = storage.registry_dir() / "settings.json"
    if all(_norm(p) != _norm(reg_settings) for p in settings_candidates):
        settings_candidates.append(reg_settings)
    for path in settings_candidates:
        loaded = _read_json_with_mtime(path)
        if loaded is not None:
            record(_provider_states_from_instances(loaded[0].get("providerInstances")), loaded[1])

    ce_path = _chat_engines_store_path()
    if ce_path is not None:
        loaded = _read_json_with_mtime(ce_path)
        if loaded is not None:
            record(_provider_states_from_chat_engines_doc(loaded[0]), loaded[1])

    disabled = {provider for provider, (_, enabled) in latest_switch.items() if not enabled}

    cat = _catalog() if catalog is None else catalog
    if agents is None:
        try:
            agents = list(roster.list_agents())
        except Exception:  # noqa: BLE001
            agents = []
    roster_enabled: set[str] = set()
    roster_disabled: set[str] = set()
    for agent in agents:
        if not isinstance(agent, dict):
            continue
        pid = _provider_id(agent, cat)
        if pid is None:
            continue
        if agent.get("enabled") is False:
            roster_disabled.add(pid)
        else:
            roster_enabled.add(pid)
    disabled |= roster_disabled - roster_enabled

    model_enabled: set[str] = set()
    model_disabled: set[str] = set()
    for entry in cat.values():
        if not isinstance(entry, dict) or entry.get("interface", "cli") != "cli":
            continue
        if model_catalog.endpoint_of(entry) is not None:
            continue
        cmd = re.split(r"[\\/]", str(entry.get("command") or ""))[-1]
        cmd = re.sub(r"\.(exe|cmd|bat|ps1)$", "", cmd, flags=re.I).lower()
        pid = _PROVIDER_INSTANCE_ALIASES.get(cmd) or _PROVIDER_INSTANCE_ALIASES.get(str(entry.get("id") or "").lower())
        if pid is None:
            continue
        if entry.get("available") is False:
            model_disabled.add(pid)
        else:
            model_enabled.add(pid)
    disabled |= model_disabled - model_enabled

    return disabled


_DISABLED_PROVIDER: dict[str, Any] = {"status": "no_data", "windows": [], "as_of": None, "disabled": True}


def evict_disabled_providers(names: Iterable[str]) -> None:
    """비활성화된 프로바이더의 캐시와 백오프를 즉시 비워 묵은 값이나 재시도 예고가 남지 않게 한다."""
    targets = {n for n in names if isinstance(n, str) and n in _TTL}
    if not targets:
        return
    for name in targets:
        with _provider_locks[name]:
            _cache.pop(name, None)
            _failure_backoff.pop(name, None)
            _rate_limit_streaks.pop(name, None)
            _rate_limit_pacing.pop(name, None)
    if "grok" in targets:
        with _account_lock("grok-billing"):
            _cache.pop("grok-billing", None)
            _failure_backoff.pop("grok-billing", None)
            _rate_limit_streaks.pop("grok-billing", None)
            _rate_limit_pacing.pop("grok-billing", None)
    with _account_config_guard:
        for key in list(_cache):
            if not key.startswith("acct:"):
                continue
            match = re.search(r":\d+:([a-z]+):", key)
            if match and match.group(1) in targets:
                _cache.pop(key, None)
                _failure_backoff.pop(key, None)
                _rate_limit_streaks.pop(key, None)
                _rate_limit_pacing.pop(key, None)


def _mock_sealed() -> bool:
    """격리 mock 인스턴스(`NABLA_MOCK`)인가 — `main.warm_usage` 가 태스크를 안 만드는 판정과 같다(비어 있지 않은 값)."""
    return bool(os.environ.get("NABLA_MOCK"))


# 봉인된 프로바이더의 모양 — 값은 없고 이유만 있다(`sealed`). 캐시에는 쓰지 않는다.
_SEALED: dict[str, Any] = {"status": "no_data", "windows": [], "as_of": None, "sealed": "mock"}


# 실패 직후에도 마지막 성공값을 보여 주는 시간 — `last_ok` 는 `windows` 와 별개의 새 칸이라 러너의 사전 폴백이 안 읽는다.
_LAST_OK_KINDS = frozenset({"stale-token", "idle-token", "rate-limited", "network", "server", "parse"})   # 로그아웃·미분류는 옛 값을 안 든다
_LAST_OK_MAX_S = 1800.0                  # 일반 실패 — 30분
_LAST_OK_MAX_S_RATE_LIMITED = 86400.0    # 429 — Retry-After 상한과 같게 24시간


def _retry_active(val: dict[str, Any]) -> bool:
    """`retry_at` 이 아직 미래인가 — 429 일 때는 `refresh` 여도 새로 조회하지 않는다."""
    at = _parse_ts(val.get("retry_at"))
    return at is not None and at > datetime.now(timezone.utc)


def _backoff_kind(val: dict[str, Any]) -> Optional[str]:
    """백그라운드 폴링에서 지수 백오프를 걸 실패 종류(429 는 `_rate_limit_*` 가 따로 다룬다)."""
    kind = val.get("failure_kind")
    if kind == "rate-limited":
        return None
    if (kind in ("stale-token", "plan-inactive", "refused")
            or val.get("status") == "auth_expired" or val.get("account_status") == "auth_expired"):
        return "auth"
    if kind == "network":
        return "network"
    return None


def sign_in_changed(vendor: str) -> None:
    """터미널 세션의 락 안에서 불린다 - 조회가 쥐는 락을 잡지 않는다."""
    global _sign_in_changes, _claude_sign_in_at
    _sign_in_changes += 1
    if vendor == "claude":
        _claude_sign_in_at = datetime.now(timezone.utc)
    for key in list(_failure_backoff):
        if vendor in key:
            _failure_backoff.pop(key, None)


def _effective_ttl(name: str, configured_interval: Optional[int] = None) -> float:
    """프로바이더의 기본 캐시 TTL — 사용자가 폴링 주기를 기본(60초)과 다르게 정했으면 그 주기를 따른다."""
    base = _TTL[name]
    if base <= 0:
        return base
    interval = storage.usage_poll_interval() if configured_interval is None else configured_interval
    if interval != storage.USAGE_POLL_INTERVAL_DEFAULT_S:
        return float(interval)
    return base


def _as_of_of(provider: dict[str, Any]) -> Optional[str]:
    account = provider.get("account") or {}
    return (account.get("as_of") if account.get("status") == "ok" else None) or provider.get("as_of")


def _with_last_ok(val: dict[str, Any], prev: Optional[dict[str, Any]]) -> dict[str, Any]:
    """지금 값에 창이 없고 실패 종류가 `_LAST_OK_KINDS` 면 직전 성공값을 `last_ok` 에 둔다(연속 실패면 처음 성공값을 이어 든다).
    `windows` 는 건드리지 않는다 — `_provider_over_threshold` · `_quota` 는 `windows`(와 `account.windows`)만 읽는다."""
    if _windows_of(val):
        return {k: v for k, v in val.items() if k != "last_ok"} if "last_ok" in val else val
    kind = val.get("failure_kind")
    if kind not in _LAST_OK_KINDS or not prev:
        return val
    if _windows_of(prev):
        source: Optional[dict[str, Any]] = {"windows": [dict(w) for w in _windows_of(prev)],
                                            "as_of": _as_of_of(prev), "plan": prev.get("plan")}
        if "cli_account_match" in prev:
            source["cli_account_match"] = prev["cli_account_match"]
    elif isinstance(prev.get("last_ok"), dict):
        source = prev["last_ok"]
    else:
        return val
    seen = _parse_ts(source.get("as_of"))
    cap = _LAST_OK_MAX_S_RATE_LIMITED if kind == "rate-limited" else _LAST_OK_MAX_S
    if seen is None or (datetime.now(timezone.utc) - seen).total_seconds() > cap:
        return val
    return {**val, "last_ok": source}


def _through_cache(key: str, lock: Lock, ttl_s: float, call: Callable[[], dict[str, Any]],
                   refresh: bool, *, generation: Optional[int] = None,
                   cache_valid: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """캐시 문 — 프로바이더와 Settings 의 추가 계정이 같이 지난다. 키마다 락 하나라 같은 자격으로 두 조회가 겹치지 않는다."""
    with lock:
        with _account_config_guard if generation is not None else nullcontext():
            if generation is not None and generation != _account_generation:
                return {"status": "no_data", "windows": [], "as_of": None}
            hit = _cache.get(key)
            if not hit:
                # Settings 가 캐시를 지운 계정은 이전 자격의 대기·백오프 이력도 잇지 않는다.
                _rate_limit_streaks.pop(key, None)
                _rate_limit_pacing.pop(key, None)
                _failure_backoff.pop(key, None)
        # 429 의 Retry-After 는 여기 한 곳에서 지킨다 — warm 루프 · 수동 새로 고침 · 러너가 모두 같은 문을 지난다.
        if hit and _backoff_kind(hit[1]) is None and _retry_active(hit[1]):
            return hit[1]
        pacing = _rate_limit_pacing.get(key)
        cache_stale = cache_valid is not None and not cache_valid()
        backoff = _failure_backoff.get(key)
        # 인증 만료 · 네트워크 실패 백오프는 백그라운드 폴링(`refresh=False`)의 재시도를 억제한다.
        # 수동 새로 고침(`refresh=True`)과 자격 파일 변경(`cache_stale`)은 즉시 재확인을 허용한다.
        if hit and not refresh and not cache_stale and backoff and time.monotonic() < backoff[2]:
            return hit[1]
        ttl = _FORCE_MIN_INTERVAL if refresh else max(ttl_s, pacing[1] if pacing else 0)
        if cache_stale:
            # 자격 재작성 뒤에는 TTL만 우회한다. Retry-After와 429 회복 간격은 그대로 지킨다.
            ttl = _FORCE_MIN_INTERVAL if refresh else (pacing[1] if pacing else 0)
        if hit and (backoff or _backoff_kind(hit[1]) is None) and time.monotonic() - hit[0] < ttl:   # 로그인이 바뀌어 미루기가 풀린 실패는 바로 다시 묻는다
            return hit[1]
        began = _sign_in_changes
        try:
            val = call()
        except Exception as e:  # 인증 헤더·토큰이 섞일 수 있는 예외 문자열은 공개하지 않는다
            val = {"status": "error", "error": f"Usage lookup failed ({type(e).__name__})", "windows": [],
                   **_failure_of_exc(e)}
        with _account_config_guard if generation is not None else nullcontext():
            # Settings 저장이 조회 도중 캐시를 지웠다면 옛 성공값/last_ok 를 다시 넣지 않는다.
            if generation is not None and generation != _account_generation:
                return {"status": "no_data", "windows": [], "as_of": None}
            if val.get("failure_kind") == "rate-limited":
                _failure_backoff.pop(key, None)
                streak = min(5, (_rate_limit_streaks.get(key, 0) if hit else 0) + 1)
                _rate_limit_streaks[key] = streak
                if not _retry_active(val):
                    delay = min(3600.0, _RATE_LIMIT_COOLDOWN * 2 ** (streak - 1))
                    val = {**val, "retry_at": (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()}
                delay = (_parse_ts(val["retry_at"]) - datetime.now(timezone.utc)).total_seconds()
                floor = max(delay, pacing[1] if pacing else 0)
                _rate_limit_pacing[key] = (time.monotonic() + delay + _RATE_LIMIT_RECOVERY, floor)
            elif (bkind := _backoff_kind(val)) is not None and began == _sign_in_changes:   # 로그인 전에 시작한 조회의 실패는 다음 조회를 미루지 않는다
                prev_b = _failure_backoff.get(key) if hit else None
                streak = min(_FAILURE_BACKOFF_MAX_STREAK, (prev_b[1] if prev_b and prev_b[0] == bkind else 0) + 1)
                base = _AUTH_FAILURE_BACKOFF if bkind == "auth" else _NETWORK_FAILURE_BACKOFF
                delay = min(_FAILURE_BACKOFF_MAX, base * 2 ** (streak - 1))
                _failure_backoff[key] = (bkind, streak, time.monotonic() + delay)
                val = {**val, "retry_at": (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()}
            else:
                _failure_backoff.pop(key, None)
                if val.get("status") == "ok" and not val.get("failure_kind") and pacing and time.monotonic() >= pacing[0]:
                    _rate_limit_streaks.pop(key, None)
                    _rate_limit_pacing.pop(key, None)
            val = _with_last_ok(val, hit[1] if hit else None)
            _cache[key] = (time.monotonic(), val)
        return val


def _provider(name: str, fn: Callable[..., dict[str, Any]], refresh: bool, *,
              poll_interval: Optional[int] = None) -> dict[str, Any]:
    # `snapshot` 이 프로바이더 함수를 부르는 유일한 길이 여기다. mock 인스턴스가 이 기계의 OAuth 토큰으로 Anthropic 을
    # 부르거나 실홈에서 `agy -p /usage` 를 띄우거나 kimi 토큰을 회전시키지 않도록 락·캐시보다 앞에서 막는다.
    if _mock_sealed():
        return dict(_SEALED)
    cache_valid = None
    call = lambda: fn(force=refresh)
    if name == "claude" and fn is _CLAUDE_READER:
        if engine_val := _fresh_engine_claude_usage("claudeAgent", _claude_creds_path()):
            if feed := _fresh_claude_feed():
                return _merge_claude_feed(feed, engine_val)
            return engine_val

        def call():
            global _claude_cache_stamp
            stamp = _claude_identity_stamp()
            value = _claude_usage_from(_claude_creds_path())
            _claude_cache_stamp = stamp
            return value
        cache_valid = lambda: _claude_cache_stamp == _claude_identity_stamp()
    value = _through_cache(name, _provider_locks[name], _effective_ttl(name, poll_interval), call, refresh,
                           cache_valid=cache_valid)
    if name == "claude" and (feed := _fresh_claude_feed()):
        return _merge_claude_feed(feed)
    return value


def _catalog() -> dict[str, dict]:
    """채팅 경로는 가용성 프로브 없이 정적 카탈로그만 읽는다."""
    def read() -> dict[str, dict]:
        try:
            # 요청 범위 안의 `storage.read_model_rows()` 투영본을 그대로 나누어 쓴다(D927)
            docs = storage.read_model_rows()
            return {doc["id"]: doc for doc in docs if isinstance(doc, dict) and doc.get("id")}
        except (OSError, ValueError, TypeError):
            return {}

    return read_scope.once("usage.catalog", read)


def _provider_id(agent: dict, catalog: dict) -> str | None:
    if (agent.get("engine") or {}).get("wsl_distro"):
        return None  # WSL 로그인은 Windows의 기본 계정 쿼터·이메일을 공유한다고 단정할 수 없다.
    model = (agent.get("engine") or {}).get("model_id")
    entry = catalog.get(model) or {}
    if agent.get("runtime") not in (None, "cli") or entry.get("interface") not in (None, "cli"):
        return None  # API 청구와 CLI 구독 쿼터는 같은 회사여도 별개다
    if model_catalog.endpoint_of(entry) is not None:
        return None  # 같은 명령(claude)이라도 다른 끝점의 종량 호출이다 — 구독 계정의 쿼터 창과 이메일이 이 행의 것이 아니다
    command = re.split(r"[\\/]", str((agent.get("engine") or {}).get("command") or entry.get("command") or ""))[-1]
    command = re.sub(r"\.(exe|cmd|bat|ps1)$", "", command, flags=re.I).lower()
    aliases = {"claude": "claude", "claude-code": "claude", "codex": "codex",
               "kimi": "kimi", "kimi-cli": "kimi", "grok": "grok", "grok-cli": "grok",
               "agy": "antigravity", "antigravity": "antigravity", "gemini": "gemini", "gemini-cli": "gemini",
               "cursor-agent": "cursor", "cursor": "cursor"}
    return aliases.get(command) or aliases.get(model)


def _windows_of(provider: dict) -> list[dict]:
    """프로바이더의 지금 창 — 계정 쿼터가 ok 면 `account.windows`, 아니면 `windows`(kimi 는 창이 `account` 아래에 있다).
    `_quota` 와 화면(`usageBar.windowsOf`)이 같은 선택을 쓴다. `last_ok` 는 이 자리가 아니다 — 묵은 값이 라우팅에 안 보이는 근거."""
    account = provider.get("account") or {}
    windows = (account.get("windows") if account.get("status") == "ok" else provider.get("windows")) or []
    return [w for w in windows if isinstance(w, dict)]


def window_applies(window: dict, submodel: str | None) -> bool:
    """모델을 모르면 공통 창만 쓴다. Del과 에이전트별 쿼터가 같은 범위 규칙을 읽는다."""
    if window.get("account_only") is True:
        return False
    normalize = lambda value: re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    model = normalize(submodel)
    families = window.get("scope_families") or []
    if families:
        return bool(model) and any(model.startswith(normalize(family)) for family in families if normalize(family))
    scope = normalize(window.get("scope_model"))
    return not scope or bool(model) and scope == model


def fresh_for(source: Any) -> float:
    """담당을 고를 때 그 출처의 값을 신선하다고 보는 나이(초). 채팅 엔진은 5분마다 읽으므로 10분까지다."""
    return _ENGINE_CLAUDE_MAX_AGE_S if source == _ENGINE_CLAUDE_SOURCE else 120.0


def _quota(provider: dict, *, now: datetime | None = None, submodel: str | None = None) -> dict:
    """라우팅에는 신선한 공급자 쿼터만 쓴다. 수동 예산은 account quota가 아니다."""
    account = provider.get("account") or {}
    windows = [dict(w) for w in _windows_of(provider) if number(w.get("percent")) is not None]
    current = now or datetime.now(timezone.utc)
    live_windows = []
    for window in windows:
        reset = _parse_ts(window.get("resets_at"))
        if reset is None or reset > current:
            live_windows.append(window)
    expired_count = len(windows) - len(live_windows)
    all_windows = live_windows
    windows = [w for w in all_windows if window_applies(w, submodel)]
    as_of = account.get("as_of") or provider.get("as_of")
    source = account.get("source") or provider.get("source")
    timestamp = _parse_ts(as_of)
    age = max(0, (current - timestamp).total_seconds()) if timestamp else None
    in_time = age is None or age <= fresh_for(source)
    base_fresh = bool(all_windows and provider.get("status") == "ok" and age is not None and in_time)
    for window in windows:
        observed = _parse_ts(window.get("as_of"))
        if observed is not None:
            seen = (current - observed).total_seconds()
            age = max(age or 0, seen)
            in_time = in_time and seen <= fresh_for(window.get("source") or source)
    known = bool(windows) and provider.get("status") == "ok"
    return {"known": known, "windows": windows, "all_windows": all_windows, "base_fresh": base_fresh,
            "expired_window_count": expired_count,
            "remaining_percent": max(0, 100 - max(w["percent"] for w in windows)) if known else None,
            "as_of": as_of, "stale_seconds": round(age, 1) if age is not None else None,
            "fresh": bool(known and age is not None and in_time),
            "source": source, "scope": "shared_provider_account"}


# ── 계정별 사용량(accounts[]) ───────────────────────────────────────
# 벤더마다 기본 계정 하나는 위 프로바이더 함수가 실홈 자격으로 읽는다 — 러너의 쿼터 폴백(`_quota`)이 보는 계정이 이것이다.
# 그 밖의 계정은 사용자가 Settings › Usage accounts 에서 자격 경로로 더한다: Claude 설정 폴더(CLAUDE_CONFIG_DIR) 또는
# `.credentials.json`, CODEX_HOME(`auth.json` · `sessions/`), Kimi 홈(KIMI_CODE_HOME) 또는 `kimi-code.json`. 경로는 이 기계의
# 것이라 추적 파일 `registry/settings.json` 이 아니라 gitignore 된 `config/usage_accounts.json` 에 둔다(커밋 · 설치본 씨앗에 개인
# 경로가 새지 않는다). 숫자를 지어내지 않는다 — 모르는 메일 · 퍼센트 · 리셋은 null 이고, 계정 쿼터를 내놓지 않는 벤더(grok)는
# status `unknown` 이다. 메일은 자격 · 프로필에서 읽히는 것만 싣는다: Claude 프로필 `.claude.json` 의 oauthAccount.emailAddress,
# Codex `auth.json` 의 id_token `email`, Kimi 토큰의 `email` 클레임(2026-10-10 이 기계의 Kimi 토큰에는 없었다 — 그래서 대개
# null 이다). 토큰 값과 자격 경로는 응답 어디에도 싣지 않는다.
ACCOUNT_VENDORS = ("claude", "codex", "kimi")          # 경로로 계정을 더할 수 있는 벤더
_VENDOR_ORDER = ("claude", "codex", "kimi", "grok", "antigravity", "gemini", "cursor")
_VENDOR_NAMES = {"claude": "Claude", "codex": "Codex", "kimi": "Kimi", "grok": "Grok Build", "antigravity": "Antigravity",
                 "gemini": "Gemini CLI", "cursor": "Cursor"}
_ACCOUNT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ACCOUNT_FIELDS = frozenset({"id", "vendor", "path", "label"})
_ACCOUNTS_MAX = 12
_LABEL_MAX = 40
_PATH_MAX = 1024
_EMAIL = re.compile(r"^[^@\s\"'<>]{1,64}@[^@\s\"'<>]{1,253}\.[A-Za-z0-9-]{2,63}$")
_PLAN = re.compile(r"^[\w .()+-]{1,40}$")
_PROFILE_MAX_BYTES = 16 * 1024 * 1024   # 이보다 큰 프로필은 읽지 않는다(메일은 모름으로 남는다)
_SEVERITIES = ("normal", "warning", "critical")
_WINDOW_UNITS = ("usd",)
# 원값에서 계정 칸으로 옮기는 부가 칸 — 실패 사유 · 재시도 시각 · 신선도. 토큰 · 경로가 든 칸은 여기 없다
_ACCOUNT_PASS = ("error", "failure_kind", "retry_at", "stale_seconds", "quality", "source", "cache_age_seconds", "sealed",
                 "on_demand", "unlimited", "billing", "detail", "disabled")


def _accounts_config_path() -> Path:
    """Settings 의 추가 계정 파일. 테스트 monkeypatch 지점 — conftest 가 봉인한다."""
    return storage.root() / "config" / "usage_accounts.json"


def _identity_sources() -> dict[str, Path]:
    """기본 계정의 메일 · 플랜을 읽는 파일. 테스트 monkeypatch 지점 — conftest 가 봉인한다(이 기계의 메일이 테스트를 가르지 않게)."""
    from backend.agent_identity import default_sources
    claude_home = _claude_creds_path().parent
    nested_profile = claude_home / ".claude.json"
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        claude_profile = nested_profile
    else:
        # Claude Code CLI 는 CLAUDE_CONFIG_DIR 이 없으면 `~/.claude.json` 을 쓴다(D173).
        # 옛 `~/.claude/.claude.json` 이 남아 있어도 활성 홈 프로필을 먼저 읽고, 홈 프로필에
        # 읽을 수 있는 이메일이 없을 때만 nested 프로필로 내려간다.
        home_profile = Path.home() / ".claude.json"
        claude_profile = (
            nested_profile
            if not _read_identity("claude", home_profile)[0] and _read_identity("claude", nested_profile)[0]
            else home_profile
        )
    return {"claude": claude_profile, "codex": _codex_default_home() / "auth.json",
            "kimi": _kimi_creds_path(), "cursor": Path.home() / ".cursor" / "cli-config.json",
            "grok": Path.home() / ".grok" / "auth.json",
            "gemini": Path.home() / ".gemini" / "google_accounts.json",
            "antigravity": Path(os.environ.get("APPDATA") or Path.home() / ".config") /
                           "Antigravity" / "User" / "globalStorage" / "state.vscdb",
            **default_sources(), **_default_source_overrides()}


def _default_source_overrides() -> dict[str, Path]:
    """쿼터가 없는 벤더의 호스트 전용 표시 프로필. Kimi 로그인은 추가 계정으로 다룬다."""
    try:
        doc = json.loads((storage.root() / "config" / "usage_sources.json").read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return {}
        return {vendor: Path(path) for vendor, path in doc.items()
                if vendor in ("gemini", "antigravity", "cursor", "grok") and isinstance(path, str)
                and _clean_text(path, _PATH_MAX) and Path(path).is_absolute()
                and not _blocked_network_path(path)}
    except (OSError, ValueError):
        return {}


def _codex_default_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _claude_source(path: str) -> tuple[Path, Path]:
    """설정 경로 → (자격 파일, 프로필). 폴더면 CLAUDE_CONFIG_DIR 로 본다 — 그 안의 `.credentials.json` · `.claude.json`."""
    p = Path(path)
    if _blocked_network_path(p):
        raise ValueError("Network paths are not supported")
    return (p, p.parent / ".claude.json") if p.name == ".credentials.json" or _profile_is_file(p) else (p / ".credentials.json", p / ".claude.json")


def _codex_source(path: str) -> Path:
    """설정 경로 → CODEX_HOME. `auth.json` 을 직접 가리켰으면 그 폴더다."""
    p = Path(path)
    if _blocked_network_path(p):
        raise ValueError("Network paths are not supported")
    return p.parent if p.name == "auth.json" or _profile_is_file(p) else p


def _kimi_source(path: str) -> Path:
    """설정 경로 → 자격 파일. 폴더면 KIMI_CODE_HOME 으로 본다(`credentials/kimi-code.json`)."""
    p = Path(path)
    if _blocked_network_path(p):
        raise ValueError("Network paths are not supported")
    return p if p.name == "kimi-code.json" or _profile_is_file(p) else p / "credentials" / "kimi-code.json"


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p))


def _source_key(vendor: str, path: str) -> str:
    """같은 계정인지 가르는 열쇠 — 자격 파일(codex 는 CODEX_HOME)의 정규화된 절대 경로."""
    src = _claude_source(path)[0] if vendor == "claude" else _codex_source(path) if vendor == "codex" else _kimi_source(path)
    return _norm(src)


def _default_source_key(vendor: str) -> str:
    src = _claude_creds_path() if vendor == "claude" else _codex_default_home() if vendor == "codex" else _kimi_creds_path()
    return _norm(src)


def _clean_text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > limit or any(ord(c) < 32 or ord(c) == 127 for c in text):
        return None
    return text


def _slug(text: Optional[str]) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (text or "").lower())).strip("-")[:28]


def _validated_row(i: int, row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError(f"Account {i} must be an object")
    unknown = sorted(set(row) - _ACCOUNT_FIELDS)
    if unknown:
        raise ValueError(f"Account {i} has unknown fields: {', '.join(unknown)}")
    vendor = row.get("vendor")
    if vendor not in ACCOUNT_VENDORS:
        raise ValueError(f"Account {i}: vendor must be one of {', '.join(ACCOUNT_VENDORS)}")
    name = _VENDOR_NAMES[vendor]
    path = _clean_text(row.get("path"), _PATH_MAX)
    if not path:
        raise ValueError(f"Account {i}: a credentials path is required")
    if _blocked_network_path(path):
        # 공유 폴더면 사용량을 읽을 때마다 그 서버로 인증이 나간다(V2-S-9 의 SMB 와 같은 부류)
        raise ValueError(f"Account {i}: network paths are not supported")
    if not Path(path).is_absolute():
        raise ValueError(f"Account {i}: the path must be absolute")
    key = _source_key(vendor, path)
    if key == _norm(cli_home_root()) or key.startswith(_norm(cli_home_root()) + os.sep):
        # 격리홈의 자격은 기본 계정의 사본이다 — 따로 갱신하면 kimi 의 refresh_token 회전이 계보를 갈라 다시 로그인해야 한다
        raise ValueError(f"Account {i}: Nabla's isolated agent homes share the default {name} account")
    if key == _default_source_key(vendor):
        raise ValueError(f"Account {i}: this is the default {name} account, which is always shown")
    label = row.get("label")
    if label in (None, ""):
        label = None
    else:
        label = _clean_text(label, _LABEL_MAX)
        if label is None:
            raise ValueError(f"Account {i}: the label must be 1-{_LABEL_MAX} characters")
    ident = row.get("id")
    if ident in (None, ""):
        ident = None
    elif not isinstance(ident, str) or not _ACCOUNT_ID.match(ident):
        raise ValueError(f"Account {i}: the id must be lowercase letters, digits and dashes")
    return {"id": ident, "vendor": vendor, "path": path, "label": label, "_key": key}


def _local_wsl_path(path: str) -> bool:
    """Windows의 로컬 WSL 파일 공급자만 허용한다. SMB 서버·장치 경로·경로 탈출은 허용하지 않는다."""
    return os.name == "nt" and "/" not in path and bool(re.fullmatch(
        r"\\\\(?:wsl\.localhost|wsl\$)\\[A-Za-z0-9_.-]+\\home\\[^\\/.]+(?:\\[^\\]+)+", path, re.I
    )) and not any(part in (".", "..") for part in path.split("\\"))


def _blocked_network_path(path: str | Path) -> bool:
    """혼합 구분자도 Windows UNC로 판정한다. 로컬 WSL 예외는 원래 표기로만 허용한다."""
    raw = str(path)
    return ntpath.splitdrive(raw.replace("/", "\\"))[0].startswith("\\\\") and not _local_wsl_path(raw)


def _profile_is_file(path: Path) -> bool:
    """프로필 하나가 접근 불가여도 다른 계정은 읽는다. 원격 경로에는 stat을 보내지 않는다."""
    if _blocked_network_path(path):
        return False
    try:
        return path.is_file()
    except OSError:
        return False


def validate_account_config(rows: Any) -> list[dict[str, Any]]:
    """저장 전 검증 — 틀리면 ValueError(표시 문자열)이고 아무것도 쓰지 않는다. id 가 없는 행은 이름(없으면 벤더)에서 지어 붙인다."""
    if not isinstance(rows, list):
        raise ValueError("accounts must be a list")
    if len(rows) > _ACCOUNTS_MAX:
        raise ValueError(f"At most {_ACCOUNTS_MAX} extra accounts")
    out = [_validated_row(i, row) for i, row in enumerate(rows, 1)]
    keys: set[str] = set()
    ids: set[str] = set()
    for i, row in enumerate(out, 1):
        if row["_key"] in keys:
            raise ValueError(f"Account {i}: the same {_VENDOR_NAMES[row['vendor']]} account is listed twice")
        keys.add(row["_key"])
        if row["id"]:
            full = f"{row['vendor']}:{row['id']}"
            if full in ids:
                raise ValueError(f"Account {i}: the id '{row['id']}' is used twice")
            ids.add(full)
    for row in out:
        if row["id"]:
            continue
        base = _slug(row["label"]) or row["vendor"]
        cand, n = base, 1
        while f"{row['vendor']}:{cand}" in ids:
            n += 1
            cand = f"{base}-{n}"
        row["id"] = cand
        ids.add(f"{row['vendor']}:{cand}")
    return [{k: v for k, v in row.items() if k != "_key"} for row in out]


def load_account_config() -> list[dict[str, Any]]:
    """저장된 추가 계정. 파일이 없거나 깨졌으면 빈 목록이고, 잘못된 행 하나는 그 행만 버린다(손으로 고친 파일이 화면 전체를 지우지 않게)."""
    try:
        p = _accounts_config_path()
        if not p.is_file():
            return []
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc.get("accounts") if isinstance(doc, dict) else None
    out: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        try:
            out = validate_account_config([*out, row])
        except (OSError, ValueError):
            continue
    return out


def _invalidate_account_cache() -> None:
    """설정 락 안에서 계정 세대와 캐시·대기 이력을 함께 갱신한다."""
    global _account_generation
    _account_generation += 1
    for state in (_cache, _rate_limit_streaks, _rate_limit_pacing, _failure_backoff):
        for key in [k for k in state if k.startswith("acct:")]:
            state.pop(key, None)


def save_account_config(rows: Any) -> list[dict[str, Any]]:
    from backend import atomic_io

    clean = validate_account_config(rows)
    with _account_config_guard:
        atomic_io.write_json(_accounts_config_path(), {"accounts": clean})
        _invalidate_account_cache()
    return clean


def account_config() -> dict[str, Any]:
    """Settings › Usage accounts 전용 모양. 자격 경로는 감추고 표시 메일과 설정 유무만 낸다."""
    sealed = _mock_sealed()
    return {"accounts": [{"id": row["id"], "vendor": row["vendor"], "label": row["label"], "configured": True,
                          "email": None if sealed else _row_identity(row)[0]}
                         for row in load_account_config()],
            "vendors": [{"id": v, "name": _VENDOR_NAMES[v]} for v in ACCOUNT_VENDORS]}


def save_display_account_config(rows: list[dict[str, Any]]) -> None:
    """설정 응답의 경로 없는 행은 저장된 id의 경로를 유지한다. 새 행·벤더 변경은 경로를 다시 받아야 한다."""
    previous = {(row["vendor"], row["id"]): row for row in load_account_config()}
    merged = []
    for row in rows:
        clean = {k: v for k, v in row.items() if k not in ("configured", "email")}
        if "path" not in clean:
            vendor, ident = clean.get("vendor"), clean.get("id")
            old = previous.get((vendor, ident)) if isinstance(vendor, str) and isinstance(ident, str) else None
            if old:
                clean["path"] = old["path"]
        merged.append(clean)
    save_account_config(merged)


def _jwt_claims(token: Any) -> dict[str, Any]:
    """서명을 검증하지 않고 JWT 본문만 읽는다 — 화면에 보일 메일 · 플랜을 고르는 데만 쓴다(권한 판단에 쓰지 않는다)."""
    if not isinstance(token, str) or token.count(".") != 2 or len(token) > 16384:
        return {}
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, UnicodeError):   # binascii.Error 는 ValueError 의 하위 클래스다
        return {}
    return claims if isinstance(claims, dict) else {}


def _email_of(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if len(text) <= 254 and _EMAIL.match(text) else None


def _plan_text(value: Any) -> Optional[str]:
    return value.strip() if isinstance(value, str) and _PLAN.match(value.strip()) else None


def _kimi_identity(token: Any) -> Optional[tuple[Optional[str], Optional[str]]]:
    """표시 이메일의 계정 식별값. 식별 클레임이 없거나 잘못됐으면 회전 뒤 캐시를 잇지 않는다."""
    claims = _jwt_claims(token)
    sub, user_id = claims.get("sub"), claims.get("user_id")
    if any(value is not None and (not isinstance(value, str) or not value.strip()) for value in (sub, user_id)):
        return None
    return (sub, user_id) if sub or user_id else None


def _claude_seat(doc: dict[str, Any]) -> Optional[tuple[str, str]]:
    """프로필이 말하는 구독의 자리(조직, 계정). 견주는 데만 쓰고 밖으로 내지 않는다. 하나라도 모르면 None."""
    acct = doc.get("oauthAccount")
    ids = [acct.get(key) for key in ("organizationUuid", "accountUuid")] if isinstance(acct, dict) else [None]
    return (ids[0], ids[1]) if all(isinstance(value, str) and value.strip() for value in ids) else None


def _identity_of(vendor: str, doc: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """(메일, 플랜) — 자격 · 프로필 문서에서 읽히는 것만. 없으면 None 이다."""
    if vendor == "claude":
        acct = doc.get("oauthAccount")
        return (_email_of(acct.get("emailAddress")) if isinstance(acct, dict) else None), None
    if vendor == "codex":
        tokens = doc.get("tokens")
        claims = _jwt_claims(tokens.get("id_token")) if isinstance(tokens, dict) else {}
        auth = claims.get("https://api.openai.com/auth")
        return _email_of(claims.get("email")), (_plan_text(auth.get("chatgpt_plan_type")) if isinstance(auth, dict) else None)
    if vendor == "kimi":
        return _email_of(_jwt_claims(doc.get("access_token")).get("email")), None
    if vendor == "cursor":
        auth = doc.get("authInfo")
        return _email_of(auth.get("email")) if isinstance(auth, dict) else None, None
    if vendor == "gemini":
        return _email_of(doc.get("active")), None
    if vendor == "antigravity":
        return _email_of(doc.get("email")), None
    if vendor == "grok":
        emails = set()
        for account in doc.values():
            if isinstance(account, dict):
                email = _email_of(account.get("email"))
                if email:
                    emails.add(email)
                for key in ("idToken", "id_token", "accessToken", "access_token"):
                    email = _email_of(_jwt_claims(account.get(key)).get("email"))
                    if email:
                        emails.add(email)
        return (next(iter(emails)) if len(emails) == 1 else None), None
    return None, None


# 프로필 한 장의 (바뀐 시각, 크기, (메일, 플랜), Kimi 계정 식별값) — 파일이 바뀔 때만 다시 읽는다
_identity_cache: dict[str, tuple[float, int, tuple[Optional[str], Optional[str]],
                                Optional[tuple[Optional[str], Optional[str]]]]] = {}


def _read_identity(vendor: str, p: Path) -> tuple[Optional[str], Optional[str]]:
    # 로스터 env도 조회만으로 SMB 인증을 보내지 못하게 한다.
    if _blocked_network_path(p):
        return None, None
    try:
        st = p.stat()
    except (OSError, ValueError):
        return None, None
    if not stat.S_ISREG(st.st_mode) or st.st_size > _PROFILE_MAX_BYTES:
        return None, None
    key = f"{vendor}:{_norm(p)}"
    hit = _identity_cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size and vendor != "antigravity":
        return hit[2]
    try:
        if vendor == "antigravity" and p.name == "state.vscdb":
            # IDE의 로그인 상태 한 칸만 읽는다. 토큰·다른 상태 칸은 조회하지 않는다.
            with closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as conn:
                row = conn.execute("SELECT value FROM ItemTable WHERE key = ?", ("antigravityAuthStatus",)).fetchone()
            doc = json.loads(row[0]) if row else {}
        else:
            doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, sqlite3.Error):
        doc = None
    found = _identity_of(vendor, doc if isinstance(doc, dict) else {})
    identity = None
    if isinstance(doc, dict):
        identity = (_kimi_identity(doc.get("access_token")) if vendor == "kimi" else
                    _claude_seat(doc) if vendor == "claude" else None)
    # 토큰 회전은 메일 클레임을 지울 수 있다. 계정 식별값이 같을 때만 마지막 표시값을 잇는다.
    if vendor == "kimi" and not found[0] and hit and identity is not None and identity == hit[3]:
        found = hit[2]
    _identity_cache[key] = (st.st_mtime, st.st_size, found, identity)
    return found


def agent_email(agent: dict[str, Any], catalog: dict[str, dict] | None = None) -> Optional[str]:
    """화면 전용 파생 메일. 모델 문맥·로스터 파일에는 쓰지 않고 인증이나 권한의 근거로도 쓰지 않는다."""
    return agent_identity(agent, catalog)["email"]


def agent_identity(agent: dict[str, Any], catalog: dict[str, dict] | None = None,
                   *, cached_only: bool = False) -> dict[str, Any]:
    """표시용 메일과 신원 방식. API 키·신원 없음·읽지 못함을 구분하며 쿼터 판정에는 쓰지 않는다."""
    from backend import agent_identity as external_identity

    try:
        if _mock_sealed():
            return external_identity.result()
        catalog = _catalog() if catalog is None else catalog
        if _provider_id(agent, catalog) == "cursor":
            from backend.accounts import identity as account_identity

            target = account_identity.target(agent, catalog, include_cursor=True)
            official = account_identity.status(*target, cached_only=cached_only) if target else None
            return external_identity.result(official.get("email") if official else None)
        found = external_identity.read(agent, catalog, _identity_sources(), cached_only=cached_only)
        if found is not None:
            return found
        official = _official_claude_identity(agent, catalog, cached_only=cached_only)
        if official is not None:
            return official
        email = _agent_email(agent, catalog)
        key_only = ((agent.get("auth") or {}).get("api_key_env") or
                    (agent.get("engine") or {}).get("api_key_env"))
        return external_identity.result(email, "api_key" if key_only else "unknown")
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, sqlite3.Error):
        return external_identity.result()


def _official_claude_identity(agent: dict[str, Any], catalog: dict[str, dict], *,
                              cached_only: bool) -> Optional[dict[str, Any]]:
    """Claude Code 등록의 신원 — 공식 `claude auth status` 의 답(D198). 못 물으면 None 이고 호출부가 프로필 판독으로 내려간다."""
    from backend import agent_identity as external_identity
    from backend.accounts import identity as account_identity

    target = account_identity.target(agent, catalog)
    if not target or target[0] != "claude":
        return None
    official = account_identity.status("claude", target[1], cached_only=cached_only)
    if official is None:
        return None
    if official["logged_in"] and official.get("email"):
        return external_identity.result(official["email"])
    if official["logged_in"] and official.get("auth_method") in ("api_key", "api_key_helper"):
        return external_identity.result(kind="api_key")
    # 로그아웃했으면 프로필에 남은 옛 메일을 보이지 않는다
    return external_identity.result()


def _official_claude_email(path: Optional[str], *, cached_only: bool) -> Optional[tuple[Optional[str], Optional[str]]]:
    """설정 경로(없으면 기본 등록) 하나의 (메일, 플랜) — 공식 상태 명령의 답. 못 물으면 None."""
    from backend.accounts import identity as account_identity

    folder = str(_claude_source(path)[0].parent) if path else None
    official = account_identity.status("claude", folder, cached_only=cached_only)
    if official is None:
        return None
    return (official["email"] if official["logged_in"] else None), official.get("plan")


def _agent_email(agent: dict[str, Any], catalog: dict[str, dict] | None = None) -> Optional[str]:
    if _mock_sealed() or agent.get("runtime") not in (None, "cli"):
        return None
    vendor = _provider_id(agent, _catalog() if catalog is None else catalog)
    sources = _identity_sources()
    source = sources.get(vendor)
    if source is None:
        return None
    env = (agent.get("engine") or {}).get("env") or {}
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME"):
        value = env.get(name)
        if value:
            if not _clean_text(value, _PATH_MAX) or not Path(value).is_absolute():
                return None
            if _blocked_network_path(value):
                return None
    if vendor == "claude" and env.get("CLAUDE_CONFIG_DIR"):
        source = _claude_source(env["CLAUDE_CONFIG_DIR"])[1]
    elif vendor == "codex" and env.get("CODEX_HOME"):
        source = Path(env["CODEX_HOME"]) / "auth.json"
    elif vendor == "kimi" and env.get("KIMI_CODE_HOME"):
        source = _kimi_source(env["KIMI_CODE_HOME"])
    return _read_identity(vendor, source)[0]


def _identity_path(row: dict[str, Any]) -> Path:
    if row["vendor"] == "claude":
        return _claude_source(row["path"])[1]
    if row["vendor"] == "codex":
        return _codex_source(row["path"]) / "auth.json"
    return _kimi_source(row["path"])


def _row_identity(row: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """설정 행 하나의 읽기 실패는 그 행의 메일만 모름으로 남긴다."""
    try:
        return _read_identity(row["vendor"], _identity_path(row))
    except OSError:
        return None, None


def _extra_account_value(vendor: str, path: str) -> dict[str, Any]:
    """추가 계정 한 칸의 원값(프로바이더 모양) — 캐시 문 안에서만 부른다."""
    if vendor == "claude":
        return _claude_usage_from(_claude_source(path)[0])
    if vendor == "codex":
        home = _codex_source(path)
        if not (home / "auth.json").is_file() and not (home / "sessions").is_dir():
            return {"status": "no_auth", "windows": [], "as_of": None, "failure_kind": "missing-credentials"}
        return _codex_usage_from([home / "sessions"], _codex_account_pushed.get(_norm(home)))
    return {**_kimi_account_from([_kimi_source(path)]), "as_of": _now_iso(),
            "source": "Kimi Code /usages account quota (measured)"}


_account_locks: dict[str, Lock] = {}
_account_locks_guard = Lock()


def _account_lock(key: str) -> Lock:
    with _account_locks_guard:
        return _account_locks.setdefault(key, Lock())


def _window_entry(w: dict[str, Any]) -> dict[str, Any]:
    """창 하나 — 계약은 {label, percent|null, resets_at|null}. 모르는 퍼센트는 0 이 아니라 null 이다.

    덧붙임(지금 쓰는 창 표시 `is_active` · 모델 범위 `scope_model` · kimi 의 `used`/`limit`/`remaining`)은 타입이 맞을 때만 옮긴다 —
    화면이 계정 카드에 그대로 싣는다. 없는 값을 거짓이나 0 으로 채우지 않는다."""
    pct = number(w.get("percent"))
    resets = w.get("resets_at")
    out: dict[str, Any] = {"id": str(w.get("id") or w.get("label") or "window"),
                           "label": str(w.get("label") or w.get("id") or "Window"),
                           "percent": pct, "resets_at": resets if isinstance(resets, str) and resets else None}
    minutes = w.get("window_minutes")
    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool):
        out["window_minutes"] = minutes
    if pct is not None:
        out["severity"] = w["severity"] if w.get("severity") in _SEVERITIES else _severity_of(pct)
    if w.get("is_active") is True:
        out["is_active"] = True
    if isinstance(w.get("scope_model"), str) and w["scope_model"]:
        out["scope_model"] = w["scope_model"]
    if _parse_ts(w.get("as_of")):
        out["as_of"] = w["as_of"]
        if isinstance(w.get("source"), str) and w["source"]:
            out["source"] = w["source"]
    if isinstance(w.get("scope_families"), list) and w["scope_families"]:
        out["scope_families"] = list(w["scope_families"])
    for key in ("used", "limit", "remaining"):
        if number(w.get(key)) is not None:
            out[key] = number(w.get(key))
    if w.get("unit") in _WINDOW_UNITS:
        out["unit"] = w["unit"]          # 위 세 수의 단위 — `usd` 면 금액이다(Del 의 월간 한도, D581). 없으면 kimi 처럼 단위 없는 수다
    return out


def _account(ident: str, vendor: str, *, label: Optional[str], default: bool, email: Optional[str],
             plan: Optional[str], status: str, windows: list, as_of: Optional[str], src: dict[str, Any],
             note: Optional[str] = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": ident, "vendor": vendor, "label": label, "default": default, "email": email,
                             "plan": plan, "windows": [_window_entry(w) for w in windows or [] if isinstance(w, dict)],
                             "status": status, "as_of": as_of}
    for key in _ACCOUNT_PASS:
        if src.get(key) is not None:
            entry[key] = src[key]
    if note:
        entry["note"] = note
    ok = src.get("last_ok")
    if isinstance(ok, dict) and not entry["windows"]:
        entry["last_ok"] = {"windows": [_window_entry(w) for w in ok.get("windows") or [] if isinstance(w, dict)],
                            "as_of": ok.get("as_of"), "plan": ok.get("plan")}
    return entry


def _default_account(vendor: str, p: dict[str, Any], email: Optional[str], token_plan: Optional[str]) -> dict[str, Any]:
    """기본 계정 — 프로바이더 값을 옮긴다(다시 조회하지 않는다: kimi 는 조회마다 refresh_token 을 회전시킬 수 있다)."""
    previous = p.get("last_ok") if isinstance(p.get("last_ok"), dict) else {}
    if vendor == "cursor" and (p.get("cli_account_match") is False or
                               not p.get("windows") and previous.get("cli_account_match") is False):
        email, token_plan = None, None
    common: dict[str, Any] = {"label": None, "default": True, "email": email}
    if vendor == "grok":
        # 문서화된 headless 계정 쿼터가 없다 — 창도 퍼센트도 모름이다(로그의 토큰 합은 계정 한도가 아니다)
        billing = p.get("billing") or {}
        status = billing.get("status") if billing.get("status") in ("no_auth", "auth_expired", "error") else "unknown"
        return _account(vendor, vendor, **common, plan=p.get("plan"), status=status, windows=[], as_of=None,
                        src={**billing, "billing": billing, "source": p.get("source"), "sealed": p.get("sealed")},
                        note=p.get("quota_note"))
    if vendor in ("kimi", "antigravity"):
        acct = p.get("account") if isinstance(p.get("account"), dict) else {}
        ok = acct.get("status") == "ok"
        status = "ok" if ok else p.get("account_status") or ("no_data" if p.get("status") in (None, "ok") else p["status"])
        src = {**p, "error": p.get("account_error") or p.get("error"), "source": acct.get("source") or p.get("source")}
        return _account(vendor, vendor, **common, plan=p.get("plan"), status=status,
                        windows=acct.get("windows") if ok else [], as_of=acct.get("as_of") or p.get("as_of"), src=src)
    return _account(vendor, vendor, **common, plan=p.get("plan") or token_plan, status=p.get("status") or "no_data",
                    windows=p.get("windows") or [], as_of=p.get("as_of"), src=p)


def _extra_account(row: dict[str, Any], val: dict[str, Any], email: Optional[str],
                   token_plan: Optional[str]) -> dict[str, Any]:
    vendor = row["vendor"]
    plan = val.get("plan") or token_plan
    if vendor == "kimi":
        membership = val.get("membership")
        plan = f"Subscription (Kimi Code · {membership})" if membership else "Subscription (Kimi Code)"
    return _account(f"{vendor}:{row['id']}", vendor, label=row["label"], default=False, email=email, plan=plan,
                    status=val.get("status") or "error", windows=val.get("windows") or [],
                    as_of=val.get("as_of"), src=val)


def _accounts(providers: dict[str, Any], *, refresh: bool, cached_only: bool,
              poll_interval: Optional[int] = None, disabled: Optional[set[str]] = None) -> list[dict[str, Any]]:
    """계정 목록 — 벤더 순서대로 기본 계정, 그 뒤에 그 벤더의 추가 계정(설정 순서). mock 인스턴스는 메일도 읽지 않는다."""
    sealed = _mock_sealed()
    disabled_set = disabled or set()
    sources = {} if sealed else _identity_sources()
    from backend.accounts import store as registered_accounts
    with _account_config_guard:
        rows = registered_accounts.usage_rows()
        generation = _account_generation
        config_key = _norm(_accounts_config_path())
    asks_claude = not sealed and "claude" not in disabled_set and any(row["vendor"] == "claude" for row in rows)
    hub_by_source = _claude_hub_instances() if asks_claude else {}

    def extra(row: dict[str, Any]) -> dict[str, Any]:
        source = _source_key(row["vendor"], row["path"])
        key = f"acct:{config_key}:{generation}:{row['vendor']}:{row['id']}:{source}"
        engine_val = None
        if row["vendor"] == "claude" and (iid := hub_by_source.get(source)):
            creds_p, profile_p = _claude_source(row["path"])
            engine_val = _fresh_engine_claude_usage(iid, creds_p, profile_p=profile_p)
        if sealed:
            val: dict[str, Any] = dict(_SEALED)
        elif row["vendor"] in disabled_set:
            val = dict(_DISABLED_PROVIDER)
        elif engine_val is not None:
            val = engine_val
        elif cached_only:
            with _account_config_guard:
                hit = _cache.get(key) if generation == _account_generation else None
            val = ({**hit[1], "cache_age_seconds": round(max(0.0, time.monotonic() - hit[0]), 1)} if hit
                   else {"status": "no_data", "windows": [], "as_of": None})
        else:
            # 설정 세대가 바뀌어도 같은 자격의 조회는 직렬화한다(kimi refresh_token 회전 보호).
            lock = _account_lock(f"{row['vendor']}:{source}")
            val = _through_cache(key, lock, _effective_ttl(row["vendor"], poll_interval),
                                 lambda: _extra_account_value(row["vendor"], row["path"]), refresh,
                                 generation=generation)
        try:
            official = (_official_claude_email(row["path"], cached_only=cached_only)
                        if not sealed and row["vendor"] == "claude" and row["vendor"] not in disabled_set else None)
        except (OSError, ValueError):      # 계정 하나의 경로 문제가 다른 계정 · 표면을 비우지 않게 그 칸만 예전 판독으로
            official = None
        email, token_plan = (None, None) if sealed else official if official is not None else _row_identity(row)
        if official is None:
            email = email or (None if sealed else _email_of(val.get("email")))
        return _extra_account(row, val, email, token_plan)

    if len(rows) > 1 and not (sealed or cached_only):
        with ThreadPoolExecutor(max_workers=min(len(rows), 6), thread_name_prefix="usage-account") as pool:
            extras = list(pool.map(extra, rows))
    else:
        extras = [extra(row) for row in rows]
    out: list[dict[str, Any]] = []
    for vendor in _VENDOR_ORDER:
        official = (_official_claude_email(None, cached_only=cached_only)
                    if vendor == "claude" and not sealed and vendor not in disabled_set else None)
        try:
            email, token_plan = (official if official is not None else
                                 _read_identity(vendor, sources[vendor]) if vendor in sources else (None, None))
        except OSError:
            email, token_plan = None, None
        p = providers.get(vendor) if isinstance(providers.get(vendor), dict) else {}
        email = email or _email_of((p.get("account") or {}).get("email"))
        out.append(_default_account(vendor, p, email, token_plan))
        out += [e for e in extras if e["vendor"] == vendor]
    return out


def _assistant_rows(partial: dict[str, Any]) -> dict[str, Any]:
    """설계 어시스턴트가 사용량 몸에 더하는 줄 - 이음매(`design_assistant`)의 `usage_rows` 에 지금까지 지은 몸(`partial`)을 주고 받은 칸 셋을 고른다.
    어시스턴트가 없는 설치(`NO_ASSISTANT`)는 빈 매핑이라 셋 다 빈다. 모르는 칸 · 꼴이 틀린 칸은 버린다.

    - `agents` - 에이전트 줄의 재료(로스터 에이전트와 같은 꼴, `id` 필수). 같은 id 의 로스터 에이전트가 있으면 더하지 않는다.
    - `providers` - `{에이전트 id: 공급자 몸}`. `runtime` 이 `platform` 인 그 id 의 줄은 이 몸으로 쿼터 · 관측치를 읽고 `provider_id` 도 그 id 다
      (같은 id 의 계정 줄이 그것으로 잇는다).
    - `accounts` - 계정 목록 끝에 붙는 계정 줄.

    공급자 안의 장애(한도 장부 손상 같은)는 공급자가 자기 몫으로 다룬다 - Del 은 켜짐이나 장부를 못 읽어도 자기 행은 남긴다. 여기서 감추지 않는다."""
    rows = design_assistant.current().usage_rows(partial)
    rows = rows if isinstance(rows, Mapping) else {}
    agents, providers, accounts = rows.get("agents"), rows.get("providers"), rows.get("accounts")
    return {"agents": [dict(a) for a in agents if isinstance(a, Mapping) and isinstance(a.get("id"), str)]
                      if isinstance(agents, (list, tuple)) else [],
            "providers": {k: dict(v) for k, v in providers.items() if isinstance(k, str) and isinstance(v, Mapping)}
                         if isinstance(providers, Mapping) else {},
            "accounts": [dict(a) for a in accounts if isinstance(a, Mapping)] if isinstance(accounts, (list, tuple)) else []}


def _grok_provider(force=False, *, poll_interval: Optional[int] = None):
    from backend.usage_sources import grok_billing
    billing = _through_cache("grok-billing", _account_lock("grok-billing"),
                             _effective_ttl("grok", poll_interval), grok_billing, force)
    return {**grok_usage(force), "billing": billing}


def plan_windows(name: str, *, cached_only: bool = False) -> list[dict[str, Any]]:
    """그 벤더가 이 PC 의 기본 로그인에 답한 요금제의 남은 양(D863) - 답한 적이 없으면 빈 목록이다. 사람이 적어 둔 한도에서 셈한 값은 들지 않는다.
    한 번도 읽지 않았으면 그 벤더 하나에게만 묻는다. `cached_only` 면 묻지 않는다."""
    hit = _cache.get(name)
    value = hit[1] if hit else {}
    if hit is None and not cached_only and name not in disabled_providers():
        value = _provider(name, {"antigravity": antigravity_usage, "kimi": kimi_usage}[name], False)
    account = value.get("account") if isinstance(value.get("account"), dict) else {}
    found = account.get("windows") if account.get("status") == "ok" else (value.get("last_ok") or {}).get("windows")
    return [w for w in found or [] if isinstance(w, dict)]


def snapshot(refresh: bool = False, *, cached_only: bool = False) -> dict[str, Any]:
    """GET /api/usage. cached_only는 원격 호출·CLI 실행·캐시 락 대기 없이 채팅에 자료를 준다."""
    with read_scope.scope():
        if refresh:
            return _snapshot(True, cached_only)
        return read_scope.once(("usage.snapshot", cached_only), lambda: _snapshot(False, cached_only))


def _snapshot(refresh: bool, cached_only: bool) -> dict[str, Any]:
    from backend import roster, usage_ledger
    from backend.usage_sources import cursor_usage, gemini_usage
    poll_interval = None if cached_only else storage.usage_poll_interval()
    functions = {"claude": claude_usage, "codex": codex_usage, "kimi": kimi_usage,
                 "grok": lambda force=False: _grok_provider(force, poll_interval=poll_interval),
                 "antigravity": antigravity_usage, "cursor": cursor_usage, "gemini": gemini_usage}
    try:
        agents = list(roster.list_agents())
    except Exception:
        agents = []
    catalog = _catalog()
    disabled = set() if _mock_sealed() else disabled_providers(agents=agents, catalog=catalog)
    if disabled and any(name in _cache or name in _failure_backoff for name in disabled):
        evict_disabled_providers(disabled)
    if cached_only:
        # 캐시 값은 나이와 상관없이 준다(TTL 을 안 본다) — `warm_usage` 가 꺼지면 캐시는 굳는다. 그래서 복사본에
        # `cache_age_seconds` 를 얹어 읽는 쪽이 묵은 값을 알아보게 한다. 캐시에 없는 프로바이더는 나이 키가 없다(한 번도 못 읽음).
        now_mono = time.monotonic()
        providers = {
            name: (
                dict(_DISABLED_PROVIDER) if name in disabled
                else {**_cache[name][1], "cache_age_seconds": round(max(0.0, now_mono - _cache[name][0]), 1)}
                if name in _cache else {"status": "no_data", "windows": [], "as_of": None}
            )
            for name in functions
        }
    else:
        if not _mock_sealed() and "claude" not in disabled:
            _refresh_engine_claude_limits(refresh, poll_interval=poll_interval)
        # 공급자끼리 독립이므로 한 곳이 느려도 지연이 순차 합산되지 않는다. 비활성 프로바이더는 호출하지 않는다.
        active = {name: fn for name, fn in functions.items() if name not in disabled}
        providers = {name: dict(_DISABLED_PROVIDER) for name in functions if name in disabled}
        if active:
            with ThreadPoolExecutor(max_workers=len(active), thread_name_prefix="usage") as pool:
                pending = {name: pool.submit(_provider, name, fn, refresh, poll_interval=poll_interval)
                           for name, fn in active.items()}
                for name, future in pending.items():
                    providers[name] = dict(future.result())
    if not _mock_sealed() and "claude" not in disabled:
        engine_val = (_fresh_engine_claude_usage("claudeAgent", _claude_creds_path())
                      if claude_usage is _CLAUDE_READER else None)
        if feed := _fresh_claude_feed():
            providers["claude"] = _merge_claude_feed(feed, engine_val)
        elif engine_val is not None:
            providers["claude"] = engine_val
    try:
        ledger = usage_ledger.aggregate(agents)
    except Exception:
        ledger = {"by_agent": {}, "by_model": {}, "days": []}
    local = ledger
    # 설계 어시스턴트의 줄은 이음매가 준다(`_assistant_rows`) - Del 은 켜져 있으면 자기 행과 월간 한도(D581)의 계정 줄을, 꺼진 Del(새 설치)과 어시스턴트가 없는
    # 설치는 아무것도 내지 않는다. 옛 Nabla 어시스턴트의 기록은 usage_ledger 가 Del 로 센다
    assistant = _assistant_rows({"providers": providers, "agents": list(agents), "local": local})
    for row in assistant["agents"]:
        if not any(agent["id"] == row["id"] for agent in agents):
            agents.append(row)
    # Antigravity의 과거 prompt-only 기록을 토큰으로 추정하지 않는다. 새 JSON 실행부터 실측이다.
    agy = (ledger["by_model"].get("antigravity") or {}).get("today") or {}
    if agy.get("tokens_total") is not None:
        # 품질 — 추정 호출이 있거나 토큰을 모르는 호출이 섞였으면 합계는 **하한**이다(estimated). 예전엔 unknown 을 보지 않아
        # 과소 합계를 measured 로 표시했다 — Measured/Unknown 구분이 무너지는 유일한 경로였다(감사 S-19).
        # 범위 — 이 값은 Nabla 가 돌린 run 만 센 것이지 계정 전체가 아니다(`tokens_scope`).
        partial = bool(agy.get("estimated_calls") or agy.get("unknown_calls"))
        providers["antigravity"].update(tokens_today={
            "input": agy.get("tokens_in"), "output": agy.get("tokens_out"), "total": agy["tokens_total"]},
            tokens_source="Nabla run results", token_quality="estimated" if partial else "measured",
            tokens_scope="nabla_runs")
    rows = []
    from backend.accounts import store as registered_accounts
    try:
        account_rows = registered_accounts.usage_rows()
        accounts = _accounts(providers, refresh=refresh, cached_only=cached_only, poll_interval=poll_interval,
                             disabled=disabled)
    except Exception:  # noqa: BLE001 — 계정 한 편의 손상은 다른 표면으로 전파하지 않는다.
        account_rows, accounts = [], []
    accounts += assistant["accounts"]
    by_account = {a["id"]: a for a in accounts}
    closed = _closed_accounts()
    for agent in agents:
        ident = agent["id"]
        model = (agent.get("engine") or {}).get("model_id")
        provider_id = _provider_id(agent, catalog)
        provider = providers.get(provider_id) or {}
        if agent.get("runtime") == "platform" and ident in assistant["providers"]:
            provider_id, provider = ident, assistant["providers"][ident]
        try:
            account_id = registered_accounts.usage_id(agent, account_rows)
            if provider_id in registered_accounts.ENV_NAMES and registered_accounts.launch_env(agent):
                provider = (providers.get(provider_id) or {}) if account_id == provider_id else by_account.get(account_id) or {}
        except (ValueError, OSError):
            account_id, provider = None, {}
        if ident in closed and account_id in by_account:
            info = _clean_closed(closed[ident])
            if info is not None and _closed_rank(info) >= _closed_rank(by_account[account_id].get("closed")):
                by_account[account_id].update(usage_limited=True, resets_at=info["until"], closed=info)
        from backend import default_model
        try:
            node = roster.node_overlay(agent)
            entry = catalog.get(model or ident) or {}
            submodel = default_model.resolve(entry, agent, harness_mode=node["harness_mode"],
                                            carries=default_model.node_carries(node, entry))["submodel"]
        except (AttributeError, KeyError, TypeError, ValueError):
            # 한 manifest의 손상으로 전체 Usage와 Del의 후보 목록을 잃지 않는다.
            submodel = None
        periods = ledger["by_agent"].get(ident) or {"today": usage_ledger.empty(), "total": usage_ledger.empty()}
        rows.append({"id": ident, "name": agent.get("name") or ident, "model_id": model,
                     **agent_identity(agent, catalog, cached_only=cached_only or provider_id in disabled),
                     "provider_id": provider_id, "account_id": account_id, "runtime": agent.get("runtime"),
                     "scope": "platform_harness" if agent.get("runtime") == "platform" else "registered_agent",
                     "quota": _quota(provider, submodel=submodel), "local": periods,
                     "observed": {"tokens_today": provider.get("tokens_today"),
                                  "tokens_week": provider.get("tokens_week"),
                                  "requests_today": provider.get("requests_today"),
                                  "quality": provider.get("token_quality") or provider.get("quality") or "unknown",
                                  "source": provider.get("tokens_source") or provider.get("source"),
                                  # 계정 전체의 관측치면 shared_provider_account, Nabla run 만 센 값이면 nabla_runs(S-19)
                                  "scope": provider.get("tokens_scope") or "shared_provider_account"}})
    return {"as_of": _now_iso(), "providers": providers, "local": local, "agents": rows, "accounts": accounts}
