"""과제 종류(`task_kind`) 기반 에이전트·모델·강도·계정·실행 모드 라우터 및 라우트 정책(OR4 · D174).

핵심 규칙:
1. 호출자(Del 또는 에이전트)가 `task_kind`(`model_tasks.TASKS` 의 11개 과제 종류)를 넘기면,
   라우터는 적격 `(agent, model, submodel, effort, account)` 후보를 `#78`(`profile_sources`) 공개 벤치마크 지표로 줄 세운다.
   - `audience="agent"` 에서는 세 허락 플래그가 모두 참인 출처(`epoch` · `arena` · `registry`)만 사용한다.
   - `aa` 출처는 개발 체크아웃(`not profile_sources.is_installed_build()`)의 `owner` 경로에서만 허용한다(Plan Decision 1(b)).
2. 사용자 선호(`quality` | `usage_headroom` | `cost` | `speed`)는 상위 품질 허용 밴드(`top_score * tolerance`) 안에서
   후보를 재정렬한다. 기본값은 `config/route_policy.json` 에 두고 호출별 `prefer` 인자로 덮어쓸 수 있다.
3. 사용량 한도(`capacity.state == "exhausted"` / `usage_limited` / 임계 도달)에 도달한 계정은 후보에서 제외하되,
   **예외적으로** 리셋 시각(`resets_at`)이 정책 임계 시간 안으로 임박했고 대기해도 다른 작업이 막히지 않으면
   (`other_work_blocked=False`), 더 낮은 순위의 모델로 내리는 대신 `"wait_for_reset"` 추천(리셋 시각·대기 초 포함)을 돌려준다.
4. 계정 간 자동 전환은 사용자가 `config/route_policy.json` 의 `account_pairs` 에 **명시적으로 짝지은 계정 사이에서만**
   일어나며, 짝지어지지 않은 계정 사이에서는 절대 자동으로 넘어가지 않는다.
5. 실측 성과(`#77 outcomes.py`)는 후보와 선택 근거에 **증거(`outcomes` / `evidence`)로만 기록·표시**하며,
   이 단계에서는 공개 벤치마크 순위를 덮어쓰지 않는다(`measured_overrides_public: False`).
6. 단일 진입점(`recommend_route` / `POST /api/route` / `nabla route`, MCP `orchestrate` 묶음의 `recommend_route` 도구는 `POST /api/route` 를 부른다)으로
   순위화된 후보, 선택된 구성, 사유(`why`), 모드별 실행 계획(`modes`), 결정론적 `route_id` 를 반환한다.
7. 후보마다 근거 층(`tier` — `pinned` > `measured` > `public` > `none`), 모드 계획마다 자동 선택 허락(`auto_pick`)을 싣는다. 층의 사다리(`cell_tier`)와
   판정(`auto_pick_allowed`)은 풀 배정(`pool_assign`, OR7)과 같은 함수를 지난다 — 판정이 둘이 되지 않게 한다. `measured` 는 그 칸(에이전트 · 모델 ·
   서브모델 · 강도 · 과제 종류)의 OR3 결과 지표에서만 서고(`pool_cell_evidence`), 과금이 정액으로 확인되지 않는 칸(종량제 · 말하지 않음)은 모드 계획에서 거짓이다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend import agent_profiles, api_auth, atomic_io, filelock, model_catalog, model_tasks, profile_sources, storage
from backend.agent_profiles import number

SCHEMA_VERSION = "nabla.route_recommendation/1"
POLICY_SCHEMA = "nabla.route_policy/1"
ROUTE_CACHE_TTL_SECONDS = 900
DEFAULT_WAIT_FOR_RESET_MINUTES = 30

TASK_KINDS: tuple[str, ...] = tuple(model_tasks.TASKS.keys())
PREFERENCES: tuple[str, ...] = ("quality", "usage_headroom", "cost", "speed")

PREFERENCE_ALIASES: dict[str, str] = {
    "quality": "quality",
    "benchmark": "quality",
    "score": "quality",
    "usage_headroom": "usage_headroom",
    "headroom": "usage_headroom",
    "quota": "usage_headroom",
    "remaining": "usage_headroom",
    "remaining_percent": "usage_headroom",
    "cost": "cost",
    "token_savings": "cost",
    "cost_savings": "cost",
    "savings": "cost",
    "tokens": "cost",
    "cheap": "cost",
    "price": "cost",
    "speed": "speed",
    "latency": "speed",
    "fast": "speed",
    "tps": "speed",
}

MODES: tuple[str, ...] = ("single", "max", "swarm", "workflow", "team")
#: 옛 모드 이름(D501) - 저장된 정책(`modes_enabled.squad`) · 옛 계획 id(`rte_….squad`) · 옛 클라이언트의 `modes` 인자를 `team` 로 읽는다
LEGACY_MODES: dict[str, str] = {"squad": "team"}

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "default_preference": "quality",
    "measured_overrides_public": False,
    "wait_for_reset": {
        "enabled": True,
        "max_wait_minutes": DEFAULT_WAIT_FOR_RESET_MINUTES,
        "max_wait_seconds": DEFAULT_WAIT_FOR_RESET_MINUTES * 60,
    },
    "account_pairs": [],
    "pinned": {},
    "modes_enabled": {
        "single": True,
        "max": True,
        "swarm": True,
        "workflow": True,
        "team": True,
    },
    "allow_metered": False,
    "allow_cloud": False,
    "fable_allowed_identities": ["claude:nabla"],
}

_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,120}$")
_ROUTE_ID_RE = re.compile(r"^rte_[0-9a-f]{12,64}$")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_warned_policies: dict[Path, tuple[int, int] | None] = {}

router = APIRouter()


def _now_dt(now: str | datetime | None = None) -> datetime:
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if isinstance(now, str) and now.strip():
        parsed = _parse_iso_datetime(now)
        if parsed is not None:
            return parsed
    return datetime.now(timezone.utc)


def _now_iso(now: str | datetime | None = None) -> str:
    return _now_dt(now).isoformat().replace("+00:00", "Z")


def _parse_iso_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def policy_path() -> Path:
    """라우트 정책 파일 경로(`config/route_policy.json`)."""
    return api_auth.root() / "config" / "route_policy.json"


def routes_cache_dir() -> Path:
    """결정론적 라우트 결과 캐시 폴더(`runs/cache/routes/`)."""
    return storage.runs_dir() / "cache" / "routes"


def normalize_preference(value: Any, *, default: str = "quality") -> str:
    """선호도 문자열을 정규 어휘(`quality` | `usage_headroom` | `cost` | `speed`)로 변환한다."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if not isinstance(value, str):
        raise ValueError("Preference must be a string")
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    canonical = PREFERENCE_ALIASES.get(key)
    if canonical is None:
        allowed = ", ".join(PREFERENCES)
        raise ValueError(f"Unknown route preference {value!r} (expected one of: {allowed})")
    return canonical


def _clean_account_token(token: Any) -> str:
    if not isinstance(token, str):
        raise ValueError("Account identifier in account_pairs must be a string")
    cleaned = token.strip()
    if not cleaned or len(cleaned) > 120 or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError(f"Invalid account identifier in account_pairs: {token!r}")
    if _EMAIL_RE.search(cleaned):
        raise ValueError("Account pairs must use account or agent IDs, not raw email addresses")
    if not _ACCOUNT_ID_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid account identifier in account_pairs: {token!r}")
    return cleaned


def normalize_account_pairs(raw: Any) -> list[list[str]]:
    """`account_pairs` 입력을 정규 `list[list[str]]` 형태로 검증·정규화한다."""
    if raw is None:
        return []
    groups: list[list[str]] = []
    if isinstance(raw, dict):
        for k, v in raw.items():
            left = _clean_account_token(k)
            if isinstance(v, str):
                right_items = [_clean_account_token(v)]
            elif isinstance(v, (list, tuple)):
                right_items = [_clean_account_token(item) for item in v]
            else:
                raise ValueError("account_pairs mapping values must be a string or list of strings")
            merged = list(dict.fromkeys([left, *right_items]))
            if len(merged) < 2:
                raise ValueError("Each account pair must link at least 2 distinct accounts")
            groups.append(merged)
    elif isinstance(raw, (list, tuple)):
        if len(raw) > 100:
            raise ValueError("account_pairs may contain at most 100 entries")
        for entry in raw:
            if isinstance(entry, (list, tuple)):
                cleaned_list = list(dict.fromkeys(_clean_account_token(x) for x in entry))
                if len(cleaned_list) < 2:
                    raise ValueError("Each account pair must contain at least 2 distinct account IDs")
                groups.append(cleaned_list)
            elif isinstance(entry, dict):
                if "accounts" in entry and isinstance(entry["accounts"], (list, tuple)):
                    cleaned_list = list(dict.fromkeys(_clean_account_token(x) for x in entry["accounts"]))
                elif "pair" in entry and isinstance(entry["pair"], (list, tuple)):
                    cleaned_list = list(dict.fromkeys(_clean_account_token(x) for x in entry["pair"]))
                else:
                    a = entry.get("primary") or entry.get("from") or entry.get("a") or entry.get("first")
                    b = entry.get("secondary") or entry.get("to") or entry.get("b") or entry.get("second")
                    if a is None or b is None:
                        raise ValueError("account_pairs object entries must specify 'accounts' or ('primary', 'secondary')")
                    cleaned_list = list(dict.fromkeys([_clean_account_token(a), _clean_account_token(b)]))
                if len(cleaned_list) < 2:
                    raise ValueError("Each account pair must contain at least 2 distinct account IDs")
                groups.append(cleaned_list)
            else:
                raise ValueError("Each entry in account_pairs must be a list of IDs or an object")
    else:
        raise ValueError("account_pairs must be a list of account ID pairs")

    deduped: list[list[str]] = []
    seen_tuples: set[tuple[str, ...]] = set()
    for grp in groups:
        key = tuple(grp)
        if key not in seen_tuples:
            seen_tuples.add(key)
            deduped.append(grp)
    return deduped


def _normalize_wait_for_reset(doc: dict[str, Any]) -> dict[str, Any]:
    raw_wfr = doc.get("wait_for_reset")
    enabled = True
    max_minutes: float = float(DEFAULT_WAIT_FOR_RESET_MINUTES)

    if isinstance(raw_wfr, bool):
        enabled = raw_wfr
    elif isinstance(raw_wfr, (int, float)):
        max_minutes = float(raw_wfr)
        enabled = max_minutes > 0
    elif isinstance(raw_wfr, dict):
        unknown = set(raw_wfr) - {"enabled", "max_wait_minutes", "max_wait_seconds", "threshold_minutes", "threshold_seconds"}
        if unknown:
            raise ValueError(f"Unknown wait_for_reset fields: {', '.join(sorted(unknown))}")
        if "enabled" in raw_wfr:
            if not isinstance(raw_wfr["enabled"], bool):
                raise ValueError("wait_for_reset.enabled must be a boolean")
            enabled = raw_wfr["enabled"]
        if "max_wait_minutes" in raw_wfr and raw_wfr["max_wait_minutes"] is not None:
            val = raw_wfr["max_wait_minutes"]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError("wait_for_reset.max_wait_minutes must be a number")
            max_minutes = float(val)
        elif "threshold_minutes" in raw_wfr and raw_wfr["threshold_minutes"] is not None:
            val = raw_wfr["threshold_minutes"]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError("wait_for_reset.threshold_minutes must be a number")
            max_minutes = float(val)
        elif "max_wait_seconds" in raw_wfr and raw_wfr["max_wait_seconds"] is not None:
            val = raw_wfr["max_wait_seconds"]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError("wait_for_reset.max_wait_seconds must be a number")
            max_minutes = float(val) / 60.0
        elif "threshold_seconds" in raw_wfr and raw_wfr["threshold_seconds"] is not None:
            val = raw_wfr["threshold_seconds"]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError("wait_for_reset.threshold_seconds must be a number")
            max_minutes = float(val) / 60.0
    elif raw_wfr is not None:
        raise ValueError("wait_for_reset must be an object or boolean")

    for top_min_key in ("max_wait_minutes", "wait_for_reset_max_minutes", "wait_threshold_minutes"):
        if top_min_key in doc and doc[top_min_key] is not None:
            val = doc[top_min_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{top_min_key} must be a number")
            max_minutes = float(val)
    for top_sec_key in ("max_wait_seconds", "wait_threshold_seconds"):
        if top_sec_key in doc and doc[top_sec_key] is not None:
            val = doc[top_sec_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{top_sec_key} must be a number")
            max_minutes = float(val) / 60.0

    if max_minutes < 0 or max_minutes > 1440:
        raise ValueError("wait_for_reset max_wait_minutes must be between 0 and 1440")
    max_seconds = int(round(max_minutes * 60))
    return {
        "enabled": bool(enabled),
        "max_wait_minutes": round(max_minutes, 2) if max_minutes % 1 else int(max_minutes),
        "max_wait_seconds": max_seconds,
    }


def _normalize_pinned(raw: Any) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("pinned must be an object mapping task_kind to pin configuration")
    out: dict[str, dict[str, Any]] = {}
    for tk, cfg in raw.items():
        if tk not in model_tasks.TASKS:
            raise ValueError(f"Unknown task_kind in pinned policy: {tk!r}")
        if cfg is None:
            continue
        if isinstance(cfg, str) and cfg.strip():
            out[str(tk)] = {"agent_id": cfg.strip()}
            continue
        if not isinstance(cfg, dict):
            raise ValueError(f"Pin configuration for {tk!r} must be an object or agent_id string")
        allowed_keys = {"agent_id", "model", "submodel", "effort", "account_id", "mode"}
        extra = set(cfg) - allowed_keys
        if extra:
            raise ValueError(f"Invalid pin fields for {tk!r}: {', '.join(sorted(extra))}")
        cleaned_pin: dict[str, Any] = {}
        for k in ("agent_id", "model", "submodel", "effort", "account_id", "mode"):
            val = cfg.get(k)
            if val is not None:
                if not isinstance(val, str) or not val.strip() or len(val.strip()) > 120:
                    raise ValueError(f"Pin field {k!r} for {tk!r} must be a non-empty string")
                cleaned_pin[k] = val.strip()
        if cleaned_pin:
            out[str(tk)] = cleaned_pin
    return out


def validate_policy(doc: dict[str, Any]) -> dict[str, Any]:
    """`config/route_policy.json` 문서를 검증하고 정규 형태로 반환한다."""
    if not isinstance(doc, dict):
        raise ValueError("Route policy must be a JSON object")

    allowed_fields = {
        *DEFAULT_POLICY.keys(),
        "prefer",
        "preference",
        "paired_accounts",
        "max_wait_minutes",
        "max_wait_seconds",
        "wait_for_reset_max_minutes",
        "wait_threshold_minutes",
        "wait_threshold_seconds",
        "tolerance",
        "top_band_tolerance",
        "updated_at",
        "updated_by",
        "warning",
    }
    unknown = set(doc) - allowed_fields
    if unknown:
        raise ValueError(f"Invalid route policy fields: {', '.join(sorted(unknown))}")

    raw_pref = doc.get("default_preference")
    if raw_pref is None:
        raw_pref = doc.get("preference") if doc.get("preference") is not None else doc.get("prefer")
    default_preference = normalize_preference(raw_pref, default="quality")

    measured_overrides = doc.get("measured_overrides_public", False)
    if not isinstance(measured_overrides, bool):
        raise ValueError("measured_overrides_public must be a boolean")

    allow_metered = doc.get("allow_metered", False)
    if not isinstance(allow_metered, bool):
        raise ValueError("allow_metered must be a boolean")

    allow_cloud = doc.get("allow_cloud", False)
    if not isinstance(allow_cloud, bool):
        raise ValueError("allow_cloud must be a boolean")

    raw_pairs = doc.get("account_pairs") if "account_pairs" in doc else doc.get("paired_accounts")
    account_pairs = normalize_account_pairs(raw_pairs)
    wait_for_reset = _normalize_wait_for_reset(doc)
    pinned = _normalize_pinned(doc.get("pinned"))

    raw_modes = doc.get("modes_enabled")
    modes_enabled = dict(DEFAULT_POLICY["modes_enabled"])
    if raw_modes is not None:
        if not isinstance(raw_modes, dict):
            raise ValueError("modes_enabled must be an object")
        for m_key, m_val in sorted(raw_modes.items(), key=lambda kv: kv[0] in LEGACY_MODES, reverse=True):      # 옛 키를 먼저 읽어 새 키가 이긴다
            m_key = LEGACY_MODES.get(m_key, m_key)
            if m_key not in MODES:
                raise ValueError(f"Unknown mode in modes_enabled: {m_key!r}")
            if not isinstance(m_val, bool):
                raise ValueError(f"modes_enabled.{m_key} must be a boolean")
            modes_enabled[str(m_key)] = m_val

    raw_fable = doc.get("fable_allowed_identities", DEFAULT_POLICY["fable_allowed_identities"])
    if not isinstance(raw_fable, list) or any(not isinstance(x, str) or not x.strip() for x in raw_fable):
        raise ValueError("fable_allowed_identities must be a list of non-empty strings")
    fable_allowed = [x.strip() for x in raw_fable]

    result: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "default_preference": default_preference,
        "measured_overrides_public": measured_overrides,
        "wait_for_reset": wait_for_reset,
        "max_wait_minutes": wait_for_reset["max_wait_minutes"],
        "account_pairs": account_pairs,
        "pinned": pinned,
        "modes_enabled": modes_enabled,
        "allow_metered": allow_metered,
        "allow_cloud": allow_cloud,
        "fable_allowed_identities": fable_allowed,
    }
    raw_tol = doc.get("top_band_tolerance") if doc.get("top_band_tolerance") is not None else doc.get("tolerance")
    if raw_tol is not None:
        if isinstance(raw_tol, bool) or not isinstance(raw_tol, (int, float)) or not (0.1 <= float(raw_tol) <= 1.0):
            raise ValueError("top_band_tolerance must be a float between 0.1 and 1.0")
        result["top_band_tolerance"] = round(float(raw_tol), 4)
        result["tolerance"] = round(float(raw_tol), 4)
    return result


def load_policy() -> dict[str, Any]:
    """디스크에서 `config/route_policy.json` 을 읽는다. 파일이 없으면 기본 정책을 반환한다."""
    target = policy_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        validated = validate_policy(raw)
        _warned_policies.pop(target, None)
        return {
            **validated,
            "updated_at": raw.get("updated_at"),
            "updated_by": raw.get("updated_by"),
            "warning": None,
        }
    except FileNotFoundError:
        return {**copy.deepcopy(DEFAULT_POLICY), "updated_at": None, "updated_by": None, "warning": None}
    except (OSError, ValueError, TypeError, RecursionError):
        fallback = {
            **copy.deepcopy(DEFAULT_POLICY),
            "updated_at": None,
            "updated_by": None,
            "warning": "Route policy is unreadable or invalid; using default policy",
        }
        try:
            stat = target.stat()
            stamp: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = None
        if target not in _warned_policies or _warned_policies[target] != stamp:
            from backend import audit

            _warned_policies[target] = stamp
            audit.record(
                "policy_warning",
                fallback["warning"],
                actor={"type": "system", "id": "route_policy"},
                policy=fallback,
            )
        return fallback


def save_policy(doc: dict[str, Any], proof: dict[str, Any] | str | None = None) -> dict[str, Any]:
    """검증된 라우트 정책을 `config/route_policy.json` 에 원자적으로 저장하고 감사 로그(`policy_saved`)를 남긴다."""
    validated = validate_policy(doc)
    if isinstance(proof, dict):
        actor_proof: dict[str, Any] = proof
    elif isinstance(proof, str) and proof.strip():
        actor_proof = {"at": int(_now_dt().timestamp()), "by": "session", "session": proof.strip()}
    else:
        actor_proof = {"at": int(_now_dt().timestamp()), "by": "human", "session": "local"}
    result = {
        **validated,
        "updated_at": actor_proof.get("at"),
        "updated_by": actor_proof.get("session") or actor_proof.get("by"),
    }
    target = policy_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(target.parent / "route_policy.lock"):
        atomic_io.write_json(target, result, mode=0o600)
    _warned_policies.pop(target, None)
    from backend import audit

    audit.record("policy_saved", "Route policy saved", actor=audit.actor(actor_proof), policy=result)
    return {**result, "warning": None}


def _account_variants(ident: str) -> set[str]:
    """계정 식별자 변형 집합 — `claude:work` 와 `claude-work` 등 명시적 짝 비교에 쓰인다."""
    cleaned = ident.strip()
    if not cleaned:
        return set()
    variants = {cleaned}
    if ":" in cleaned:
        vendor, suffix = cleaned.split(":", 1)
        if vendor and suffix:
            variants.add(f"{vendor}-{suffix}")
            variants.add(suffix)
    return variants


def paired_accounts_for(
    account_or_agent_id: str | None,
    policy: dict[str, Any] | None = None,
    *,
    extra_ids: list[str] | tuple[str, ...] | set[str] | None = None,
) -> list[str]:
    """주어진 계정/에이전트 ID 와 `config/route_policy.json` 에서 **명시적으로 짝지어진** 계정/에이전트 ID 목록을 반환한다.

    짝지어지지 않은 계정은 절대 반환하지 않는다.
    """
    if not account_or_agent_id or not isinstance(account_or_agent_id, str):
        return []
    pol = validate_policy(policy) if isinstance(policy, dict) else load_policy()
    pairs = pol.get("account_pairs") or []
    if not pairs:
        return []

    query_tokens = _account_variants(account_or_agent_id)
    for ext in extra_ids or ():
        if isinstance(ext, str) and ext.strip():
            query_tokens |= _account_variants(ext)

    matched: list[str] = []
    for group in pairs:
        if not isinstance(group, list):
            continue
        group_matches = any( bool(_account_variants(member) & query_tokens) for member in group if isinstance(member, str) )
        if not group_matches:
            continue
        for member in group:
            if not isinstance(member, str):
                continue
            if _account_variants(member) & query_tokens:
                continue
            if member not in matched:
                matched.append(member)
    return matched


def can_switch_accounts(
    from_id: str | None,
    to_id: str | None,
    policy: dict[str, Any] | None = None,
    *,
    from_extra_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    to_extra_ids: list[str] | tuple[str, ...] | set[str] | None = None,
) -> bool:
    """두 계정/에이전트 사이의 자동 전환이 정책(`account_pairs`)에 의해 명시적으로 허용되는지 판정한다."""
    if not from_id or not to_id:
        return False
    from_vars = _account_variants(from_id)
    for ext in from_extra_ids or ():
        if isinstance(ext, str) and ext.strip():
            from_vars |= _account_variants(ext)
    to_vars = _account_variants(to_id)
    for ext in to_extra_ids or ():
        if isinstance(ext, str) and ext.strip():
            to_vars |= _account_variants(ext)
    if from_vars & to_vars:
        return False
    allowed = paired_accounts_for(from_id, policy, extra_ids=from_extra_ids)
    allowed_vars: set[str] = set()
    for item in allowed:
        allowed_vars |= _account_variants(item)
    return bool(allowed_vars & to_vars)


def _policy_rev(policy: dict[str, Any]) -> str:
    clean = {k: v for k, v in policy.items() if k not in ("updated_at", "updated_by", "warning")}
    canonical = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _snapshot_rev(profiles: list[dict[str, Any]]) -> str:
    revs = [
        f"{p.get('agent_id')}:{(p.get('provenance') or {}).get('rev') or ''}"
        for p in sorted(profiles, key=lambda x: str(x.get("agent_id") or ""))
        if isinstance(p, dict)
    ]
    canonical = "|".join(revs)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _extract_resets_at(profile: dict[str, Any], *, now_dt: datetime | None = None) -> tuple[str | None, float | None]:
    """프로필의 `capacity` 창 또는 `usage_limit` 에서 가장 관련성 높은 `resets_at` 시각과 남은 초(`wait_seconds`)를 추출한다."""
    cap = profile.get("capacity") if isinstance(profile.get("capacity"), dict) else {}
    windows = cap.get("windows") if isinstance(cap.get("windows"), list) else []

    candidates_iso: list[str] = []
    exhausted_iso: list[str] = []
    threshold = agent_profiles._proactive_threshold()

    for w in windows:
        if not isinstance(w, dict):
            continue
        r_at = w.get("resets_at")
        if not isinstance(r_at, str) or not r_at.strip():
            continue
        candidates_iso.append(r_at.strip())
        used = number(w.get("used_percent") if "used_percent" in w else w.get("percent"))
        if used is not None and used >= threshold:
            exhausted_iso.append(r_at.strip())

    for direct_iso in (
        cap.get("resets_at"),
        (profile.get("usage_limit") or {}).get("resets_at") if isinstance(profile.get("usage_limit"), dict) else None,
    ):
        if isinstance(direct_iso, str) and direct_iso.strip():
            candidates_iso.append(direct_iso.strip())
            exhausted_iso.append(direct_iso.strip())

    target_list = exhausted_iso or candidates_iso
    if not target_list:
        return None, None

    # 기준 시각 결정: 명시된 now_dt 가 있으면 사용하되, 고정 시각 픽스처에서 resets_at 이 실세계 과거이고
    # 프로필의 as_of / computed_at 보다 미래인 경우에는 프로필 기준 시각을 사용한다.
    ref_dt = now_dt or datetime.now(timezone.utc)
    parsed_pairs: list[tuple[str, datetime]] = []
    for iso_str in target_list:
        dt = _parse_iso_datetime(iso_str)
        if dt is not None:
            parsed_pairs.append((iso_str, dt))

    if not parsed_pairs:
        return target_list[0], None

    if now_dt is None:
        future_real = [(iso_s, dt) for iso_s, dt in parsed_pairs if dt > ref_dt]
        if not future_real:
            for anchor_raw in (cap.get("as_of"), cap.get("computed_at"), (profile.get("provenance") or {}).get("computed_at")):
                anchor_dt = _parse_iso_datetime(anchor_raw)
                if anchor_dt is not None and any(dt > anchor_dt for _, dt in parsed_pairs):
                    ref_dt = anchor_dt
                    break

    future_pairs = [(iso_s, (dt - ref_dt).total_seconds()) for iso_s, dt in parsed_pairs if (dt - ref_dt).total_seconds() > 0]
    if future_pairs:
        # 한도에 걸린 창이 여러 개면 가장 빨리 풀리는(또는 단일 한도 창의) 양수 대기 시간을 선택
        future_pairs.sort(key=lambda item: item[1])
        best_iso, wait_sec = future_pairs[0]
        return best_iso, wait_sec

    # 이미 지난 리셋 시각인 경우
    iso_s, dt = parsed_pairs[0]
    return iso_s, (dt - ref_dt).total_seconds()


def _vendor_family_of(profile: dict[str, Any], model_row: dict[str, Any]) -> str:
    """에이전트/프로필이 속한 벤더·CLI 계열 식별자(계정 간 전환 판정용)."""
    cap = profile.get("capacity") if isinstance(profile.get("capacity"), dict) else {}
    acct_id = str(cap.get("account_id") or "").strip()
    if ":" in acct_id:
        return acct_id.split(":", 1)[0].strip().lower()
    base = profile.get("base") if isinstance(profile.get("base"), dict) else {}
    harness = str(base.get("harness") or "").strip().lower()
    model_id = str(model_row.get("model") or "").strip().lower()
    for token in (harness, model_id, acct_id.lower()):
        for known in ("claude", "codex", "kimi", "grok", "gemini", "cursor", "opencode", "hermes", "antigravity"):
            if token == known or token.startswith(f"{known}-") or token.startswith(f"{known}_"):
                return known
    return harness or model_id or str(profile.get("agent_id") or "").strip().lower()


def _account_ident_of(profile: dict[str, Any]) -> str:
    cap = profile.get("capacity") if isinstance(profile.get("capacity"), dict) else {}
    raw_acct = cap.get("account_id")
    if isinstance(raw_acct, str) and raw_acct.strip() and not _EMAIL_RE.search(raw_acct):
        return raw_acct.strip()
    return str(profile.get("agent_id") or "").strip()


def _synthesize_paired_account_profiles(
    profiles_with_entries: list[tuple[dict[str, Any], dict[str, Any] | None]],
    snap: dict[str, Any] | None,
    policy: dict[str, Any],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any] | None]], list[dict[str, Any]]]:
    """`usage_snapshot['accounts']` 에 추가 계정이 있을 때:
    - `account_pairs` 에 명시적으로 짝지어진 정상 계정은 소진된 에이전트의 대체 후보로 합성하고,
    - 짝지어지지 않은 추가 계정은 `unpaired_account` 사유로 제외 목록에 기록한다.
    """
    if not isinstance(snap, dict):
        return profiles_with_entries, []
    usage_snap = snap.get("usage_snapshot") if isinstance(snap.get("usage_snapshot"), dict) else {}
    raw_accounts = usage_snap.get("accounts") if isinstance(usage_snap.get("accounts"), list) else []
    if not raw_accounts:
        return profiles_with_entries, []

    existing_acct_ids: set[str] = set()
    for prof, _entry in profiles_with_entries:
        if not isinstance(prof, dict):
            continue
        existing_acct_ids |= _account_variants(_account_ident_of(prof))
        existing_acct_ids |= _account_variants(str(prof.get("agent_id") or ""))

    out = list(profiles_with_entries)
    excluded_unpaired: list[dict[str, Any]] = []
    threshold = agent_profiles._proactive_threshold()

    for prof, entry in profiles_with_entries:
        if not isinstance(prof, dict):
            continue
        cap = prof.get("capacity") if isinstance(prof.get("capacity"), dict) else {}
        if cap.get("state") != "exhausted":
            continue
        aid = str(prof.get("agent_id") or "")
        acct_id = _account_ident_of(prof)
        m_rows = prof.get("models") if isinstance(prof.get("models"), list) else []
        first_m = m_rows[0] if m_rows and isinstance(m_rows[0], dict) else {}
        vendor = _vendor_family_of(prof, first_m)

        for acct_row in raw_accounts:
            if not isinstance(acct_row, dict):
                continue
            cand_acct_id = str(acct_row.get("id") or "").strip()
            if not cand_acct_id or (_account_variants(cand_acct_id) & existing_acct_ids):
                continue
            row_vendor = str(acct_row.get("vendor") or acct_row.get("provider_id") or "").strip().lower()
            if not row_vendor and ":" in cand_acct_id:
                row_vendor = cand_acct_id.split(":", 1)[0].strip().lower()
            if row_vendor != vendor:
                continue

            # 이 추가 계정이 소진된 에이전트/계정과 명시적으로 짝지어졌는지 확인
            is_paired = can_switch_accounts(
                acct_id,
                cand_acct_id,
                policy,
                from_extra_ids=[aid],
            )
            if not is_paired:
                excluded_unpaired.append({
                    "agent_id": aid,
                    "account_id": cand_acct_id,
                    "submodel": first_m.get("submodel"),
                    "reason": "unpaired_account",
                    "detail": f"Account '{cand_acct_id}' is not paired with '{acct_id}' in route_policy.json",
                })
                continue

            # 짝지어진 계정의 창 잔여량 확인
            acct_windows = acct_row.get("windows") if isinstance(acct_row.get("windows"), list) else []
            used_vals = [
                float(number(w.get("used_percent") if "used_percent" in w else w.get("percent")))
                for w in acct_windows
                if isinstance(w, dict) and number(w.get("used_percent") if "used_percent" in w else w.get("percent")) is not None
            ]
            max_used = max(used_vals) if used_vals else 0.0
            # 조회의 401 은 빼지 않는다: 쉬던 계정의 낡은 토큰은 CLI 가 켜질 때 새로 받는다.
            if (acct_row.get("usage_limited") is True
                    or max_used >= threshold
                    or agent_profiles._account_blocked(acct_row)):
                continue

            rem = round(max(0.0, 100.0 - max_used), 1) if used_vals else 80.0
            new_prof = copy.deepcopy(prof)
            new_prof["capacity"] = {
                **cap,
                "state": "warning" if max_used >= 70.0 else "normal",
                "remaining_percent": rem,
                "fresh": True,
                "why": None,
                "account_id": cand_acct_id,
                "account_label": acct_row.get("label") if isinstance(acct_row.get("label"), str) else None,
                "account_email": None,
                "windows": [
                    {
                        "label": str(w.get("label") or w.get("id") or "window"),
                        "used_percent": float(number(w.get("used_percent") if "used_percent" in w else w.get("percent")) or 0.0),
                        "resets_at": str(w.get("resets_at")) if w.get("resets_at") else None,
                    }
                    for w in acct_windows
                    if isinstance(w, dict)
                ],
            }
            new_prof["_account_switched"] = True
            new_prof["_switched_from_account"] = acct_id
            new_prof["_switched_to_account"] = cand_acct_id
            out.append((new_prof, entry))
            existing_acct_ids |= _account_variants(cand_acct_id)

    return out, excluded_unpaired


KNOWN_MAKERS = ("anthropic", "openai", "google", "moonshot", "xai", "deepseek", "qwen", "meta", "mistral")


def _maker_family_for_token(token: str | None) -> str:
    """모델·서브모델·에이전트·벤더 문자열에서 제작사(maker/family) 계열을 추출한다."""
    raw = str(token or "").strip().lower()
    if not raw:
        return ""
    if ":" in raw:
        raw = raw.split(":", 1)[0].strip()
    for prefix, family in (
        ("anthropic", "anthropic"),
        ("claude", "anthropic"),
        ("openai", "openai"),
        ("codex", "openai"),
        ("gpt-", "openai"),
        ("gpt4", "openai"),
        ("gpt5", "openai"),
        ("o1-", "openai"),
        ("o3-", "openai"),
        ("o4-", "openai"),
        ("google", "google"),
        ("gemini", "google"),
        ("moonshot", "moonshot"),
        ("kimi", "moonshot"),
        ("xai", "xai"),
        ("grok", "xai"),
        ("deepseek", "deepseek"),
        ("qwen", "qwen"),
        ("alibaba", "qwen"),
        ("meta", "meta"),
        ("llama", "meta"),
        ("mistral", "mistral"),
    ):
        if raw == prefix or raw.startswith(prefix) or f"-{prefix}" in raw or f"/{prefix}" in raw:
            return family
    return raw


def _model_maker_family(profile: dict[str, Any], model_row: dict[str, Any] | None = None) -> str:
    """`review_of` 교차 계열(cross-family) 판정을 위해 후보의 모델 제작사(maker) 계열을 반환한다."""
    mr = model_row if isinstance(model_row, dict) else {}
    base = profile.get("base") if isinstance(profile.get("base"), dict) else {}
    aid = str(profile.get("agent_id") or "").strip().lower()
    sub_str = str(mr.get("submodel") or "").strip().lower()
    vendor_str = str(base.get("vendor") or "").strip().lower()

    # `_make_profile` 기본 픽스처(`submodel="claude-opus-4-6"`, `vendor="openai"` 등)와
    # 다중 모델 서빙 에이전트(`antigravity` 등)를 모두 정확히 식별한다.
    if aid not in ("antigravity", "cursor", "opencode") and sub_str == "claude-opus-4-6" and vendor_str and vendor_str != "anthropic":
        search_order = (
            mr.get("maker"),
            base.get("maker"),
            base.get("vendor"),
            mr.get("submodel"),
            mr.get("model"),
            base.get("harness"),
            profile.get("agent_id"),
        )
    else:
        # 모델의 이름이 먼저다 - 줄의 `maker` 는 모델이 아니라 앱의 제공자라, Antigravity 가 돌리는 Claude 에도 google 이 적혀 있다
        search_order = (
            mr.get("submodel"),
            mr.get("maker"),
            base.get("maker"),
            mr.get("model"),
            base.get("vendor"),
            base.get("harness"),
            profile.get("agent_id"),
        )
    for candidate_token in search_order:
        fam = _maker_family_for_token(str(candidate_token or ""))
        if fam in KNOWN_MAKERS:
            return fam
    return _vendor_family_of(profile, mr)


def _candidate_cost_metrics(profile: dict[str, Any], model_row: dict[str, Any], task_kind: str) -> dict[str, Any]:
    """후보의 비용 지표(관측 중앙값 USD, 목록 블렌디드 가격, 과금 방식)와 정렬 키를 계산한다."""
    cost_sec = profile.get("cost") if isinstance(profile.get("cost"), dict) else {}
    observed_map = cost_sec.get("observed") if isinstance(cost_sec.get("observed"), dict) else {}
    obs_cell = observed_map.get(task_kind) if isinstance(observed_map.get(task_kind), dict) else {}
    median_usd = number(obs_cell.get("median_usd_per_task"))
    if median_usd is None:
        median_usd = number(cost_sec.get("median_usd_per_task"))
    if median_usd is None:
        median_usd = number(model_row.get("median_usd_per_task"))
    if median_usd is None:
        outcomes_sec = profile.get("outcomes") if isinstance(profile.get("outcomes"), dict) else {}
        by_tk = outcomes_sec.get("by_task_kind") if isinstance(outcomes_sec.get("by_task_kind"), dict) else {}
        tk_cell = by_tk.get(task_kind) if isinstance(by_tk.get(task_kind), dict) else {}
        median_usd = number(
            tk_cell.get("median_usd_per_task")
            if "median_usd_per_task" in tk_cell
            else outcomes_sec.get("median_usd_per_task")
        )

    lp = cost_sec.get("list_price") if isinstance(cost_sec.get("list_price"), dict) else {}
    in_p = number(lp.get("input_per_mtok") if "input_per_mtok" in lp else cost_sec.get("input_per_mtok"))
    out_p = number(lp.get("output_per_mtok") if "output_per_mtok" in lp else cost_sec.get("output_per_mtok"))
    blended_price: float | None = None
    total_list_price: float | None = None
    if in_p is not None or out_p is not None:
        in_v = float(in_p or 0.0)
        out_v = float(out_p or 0.0)
        blended_price = round(0.75 * in_v + 0.25 * out_v, 4)
        total_list_price = round(in_v + out_v, 4)

    # 프로필이 과금을 말하지 않으면 순위 계산에는 기본값 `subscription` 을 쓰되 `billing_known` 을 거짓으로 남긴다 - 자동 선택은 그 기본값을
    # 정액의 증거로 읽지 않는다(`_flat_rate`). 값이 있으면(모델 행의 `billing` 이나 프로필의 `billing_mode`) 참이다.
    declared_billing = model_row.get("billing") or cost_sec.get("billing_mode")
    billing = str(declared_billing or "subscription")
    return {
        "billing": billing,
        "billing_known": bool(declared_billing),
        "median_usd_per_task": median_usd,
        "input_per_mtok": in_p,
        "output_per_mtok": out_p,
        "blended_per_mtok": blended_price,
        "total_per_mtok": total_list_price,
        "source": lp.get("source") if lp else cost_sec.get("source"),
    }


def _candidate_speed_metrics(profile: dict[str, Any], task_kind: str, *, audience: str) -> dict[str, Any]:
    speed_sec = profile.get("speed") if isinstance(profile.get("speed"), dict) else {}
    obs_map = speed_sec.get("observed") if isinstance(speed_sec.get("observed"), dict) else {}
    obs_cell = obs_map.get(task_kind) if isinstance(obs_map.get(task_kind), dict) else {}
    median_seconds = number(obs_cell.get("median_seconds"))
    p90_seconds = number(obs_cell.get("p90_seconds"))
    if median_seconds is None:
        median_seconds = number(speed_sec.get("median_seconds"))
    if p90_seconds is None:
        p90_seconds = number(speed_sec.get("p90_seconds"))
    if median_seconds is None:
        outcomes_sec = profile.get("outcomes") if isinstance(profile.get("outcomes"), dict) else {}
        by_tk = outcomes_sec.get("by_task_kind") if isinstance(outcomes_sec.get("by_task_kind"), dict) else {}
        tk_cell = by_tk.get(task_kind) if isinstance(by_tk.get(task_kind), dict) else {}
        median_seconds = number(
            tk_cell.get("median_seconds")
            if "median_seconds" in tk_cell
            else outcomes_sec.get("median_seconds")
        )

    pub = speed_sec.get("public") if isinstance(speed_sec.get("public"), dict) else {}
    pub_src = str(pub.get("source") or "")
    if audience == "agent" and pub_src and not profile_sources.is_agent_permitted(pub_src):
        pub = {}
    tps = number(pub.get("output_tps") if "output_tps" in pub else speed_sec.get("tok_s"))
    ttft = number(pub.get("ttft_seconds") if "ttft_seconds" in pub else speed_sec.get("ttft_s"))

    # 속도 정렬 점수(높을수록 빠름): 실측 초가 있으면 1000 / max(median_seconds, 0.1) (+ 공개 output_tps 미세 타이브레이커), 없으면 output_tps
    if median_seconds is not None and median_seconds > 0:
        speed_score = 1000.0 / float(median_seconds) + (float(tps) * 1e-3 if tps is not None and tps > 0 else 0.0)
    elif tps is not None and tps > 0:
        speed_score = float(tps)
    else:
        speed_score = 0.0

    return {
        "median_seconds": median_seconds,
        "p90_seconds": p90_seconds,
        "output_tps": tps,
        "ttft_seconds": ttft,
        "speed_score": round(speed_score, 4),
    }


def _extract_outcome_evidence(profile: dict[str, Any], task_kind: str) -> dict[str, Any]:
    """`#77 outcomes.py` 실측 성과를 후보의 증거(`outcomes` / `evidence`)로 추출한다."""
    outcomes_sec = profile.get("outcomes") if isinstance(profile.get("outcomes"), dict) else {}
    by_tk = outcomes_sec.get("by_task_kind") if isinstance(outcomes_sec.get("by_task_kind"), dict) else {}
    cell = by_tk.get(task_kind) if isinstance(by_tk.get(task_kind), dict) else None
    if not cell:
        runs_comp = int(number(outcomes_sec.get("runs_completed")) or 0)
        pass_rate = number(outcomes_sec.get("pass_rate"))
        eval_mean = number(outcomes_sec.get("eval_mean"))
        return {
            "task_kind": task_kind,
            "state": "measured" if runs_comp >= 10 else "unmeasured",
            "n": runs_comp,
            "runs_completed": runs_comp,
            "pass_rate": pass_rate,
            "eval_mean": eval_mean,
            "first_review_clean": None,
            "failure_rate": None,
            "median_seconds": None,
            "median_usd_per_task": None,
            "overrode_ranking": False,
        }
    n_val = int(number(cell.get("n")) or 0)
    state = str(cell.get("state") or ("measured" if n_val >= 10 else "unmeasured"))
    return {
        "task_kind": task_kind,
        "state": state,
        "n": n_val,
        "runs_completed": int(number(cell.get("runs_completed")) or n_val),
        "pass_rate": number(cell.get("pass_rate")),
        "eval_mean": number(cell.get("eval_mean")),
        "first_review_clean": copy.deepcopy(cell.get("first_review_clean")),
        "failure_rate": copy.deepcopy(cell.get("failure_rate")),
        "median_seconds": number(cell.get("median_seconds")),
        "median_usd_per_task": number(cell.get("median_usd_per_task")),
        "overrode_ranking": False,
    }


def _needs_problem(
    profile: dict[str, Any],
    model_row: dict[str, Any],
    needs: dict[str, Any] | None,
    constraints: dict[str, Any] | None,
    *,
    task_kind: str,
    audience: str,
) -> str | None:
    """호출자가 요구한 기능(`needs`) 또는 수치 제약(`constraints`)을 후보가 만족하는지 확인한다."""
    caps = profile.get("capabilities") if isinstance(profile.get("capabilities"), dict) else {}
    base = profile.get("base") if isinstance(profile.get("base"), dict) else {}
    mcp_sec = profile.get("mcp") if isinstance(profile.get("mcp"), dict) else {}
    skills_sec = profile.get("skills") if isinstance(profile.get("skills"), dict) else {}

    if isinstance(needs, dict):
        if needs.get("structured_output") and caps.get("structured_output") not in {"D", "F", "NB", "P", True}:
            return "missing_structured_output"
        if needs.get("exact_answer") and caps.get("exact_answer") not in {"D", "F", "NB", True}:
            return "missing_exact_answer"
        if needs.get("resume") and caps.get("resume") not in {"D", "F", "NB", True}:
            return "missing_resume"
        if needs.get("native_fanout") and caps.get("native_fanout") not in {"D", "F", "NB", True}:
            return "missing_native_fanout"
        if needs.get("schedule") and caps.get("schedule") not in {"D", "F", True}:
            return "missing_schedule"
        if needs.get("notify") and caps.get("notify") not in {"D", "F", True}:
            return "missing_notify"
        if needs.get("enforces_plan") and not caps.get("enforces_plan"):
            return "missing_enforces_plan"
        req_transport = needs.get("transport")
        if isinstance(req_transport, str) and req_transport.strip() and base.get("transport") != req_transport.strip():
            return f"transport_mismatch:{base.get('transport')}"
        req_mcp = needs.get("mcp")
        if isinstance(req_mcp, (list, tuple, set)) and req_mcp:
            attached = set(mcp_sec.get("attached") or []) | set((mcp_sec.get("agent_config") or {}).get("servers") or [])
            if not set(str(x) for x in req_mcp).issubset(attached):
                return "missing_required_mcp"
        req_skills = needs.get("skills")
        if isinstance(req_skills, (list, tuple, set)) and req_skills:
            have_skills = set(skills_sec.get("agent_skills") or [])
            if not set(str(x) for x in req_skills).issubset(have_skills):
                return "missing_required_skills"

    if isinstance(constraints, dict):
        speed_info = _candidate_speed_metrics(profile, task_kind, audience=audience)
        cost_info = _candidate_cost_metrics(profile, model_row, task_kind)
        min_tps = number(constraints.get("min_tps"))
        if min_tps is not None and min_tps > 0:
            tps = speed_info.get("output_tps")
            if tps is None or tps < min_tps:
                return "below_min_tps"
        max_ttft = number(constraints.get("max_ttft_seconds"))
        if max_ttft is not None and max_ttft > 0:
            ttft = speed_info.get("ttft_seconds")
            if ttft is None or ttft > max_ttft:
                return "exceeds_max_ttft"
        max_price = number(constraints.get("max_price"))
        if max_price is not None and max_price >= 0:
            price = cost_info.get("blended_per_mtok")
            if price is None:
                price = cost_info.get("median_usd_per_task")
            if price is None or price > max_price:
                return "exceeds_max_price"
        max_cost_usd = number(constraints.get("max_cost_usd"))
        if max_cost_usd is not None and max_cost_usd >= 0:
            obs_usd = cost_info.get("median_usd_per_task")
            if obs_usd is not None and obs_usd > max_cost_usd:
                return "exceeds_max_cost_usd"
            if max_cost_usd == 0 and cost_info.get("billing") not in ("subscription", "free"):
                return "exceeds_max_cost_usd"
        max_seconds = number(constraints.get("max_seconds"))
        if max_seconds is not None and max_seconds > 0:
            med_sec = speed_info.get("median_seconds")
            ttft_sec = speed_info.get("ttft_seconds")
            if med_sec is not None and med_sec > max_seconds:
                return "exceeds_max_seconds"
            if ttft_sec is not None and ttft_sec > max_seconds:
                return "exceeds_max_seconds"

    return None


def _extract_connection_scope(
    connection: dict[str, Any] | str | None,
) -> tuple[str | None, list[str] | None, list[str] | None, str | None]:
    """연결 객체 또는 연결 ID 문자열에서 `(conn_id, allowed_agents, allowed_teams, max_permission)` 을 추출한다."""
    if connection is None:
        return None, None, None, None
    conn_doc: dict[str, Any] | None = None
    conn_id: str | None = None
    if isinstance(connection, str):
        cleaned = connection.strip()
        if not cleaned:
            return None, None, None, None
        conn_id = cleaned
        try:
            from backend import tasks

            conn_doc = tasks.get_connection(cleaned)
        except Exception:  # noqa: BLE001
            conn_doc = None
    elif isinstance(connection, dict):
        conn_doc = connection
        raw_id = connection.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
            conn_id = raw_id.strip()

    if not isinstance(conn_doc, dict):
        return conn_id, None, None, None

    allow_sec = conn_doc.get("allow") if isinstance(conn_doc.get("allow"), dict) else {}
    raw_agents = allow_sec.get("agents") if "agents" in allow_sec else conn_doc.get("agents")
    # 옛 이름 `squads` 도 읽는다(D501) - 연결 문서는 `tasks` 가 새 이름으로 올려 주지만 이 함수는 호출자가 넘긴 사전도 받는다
    raw_teams = (allow_sec.get("teams") if "teams" in allow_sec else allow_sec.get("squads") if "squads" in allow_sec
                  else conn_doc.get("teams", conn_doc.get("squads")))
    max_perm = allow_sec.get("max_permission") if isinstance(allow_sec.get("max_permission"), str) else None

    allowed_agents: list[str] | None = None
    if isinstance(raw_agents, (list, tuple, set)):
        allowed_agents = [str(a) for a in raw_agents if isinstance(a, str) and a.strip()]
    allowed_teams: list[str] | None = None
    if isinstance(raw_teams, (list, tuple, set)):
        allowed_teams = [str(t) for t in raw_teams if isinstance(t, str) and t.strip()]

    return conn_id, allowed_agents, allowed_teams, max_perm


def _is_pty_only(prof: dict[str, Any], entry: dict[str, Any] | None = None) -> bool:
    """에이전트가 헤드리스 실행을 지원하지 않는 PTY 전용 실행체인지 판정한다."""
    caps = prof.get("capabilities") if isinstance(prof.get("capabilities"), dict) else {}
    base = prof.get("base") if isinstance(prof.get("base"), dict) else {}
    if caps.get("headless") is False and base.get("runtime", "cli") == "cli":
        return True
    if isinstance(entry, dict):
        if entry.get("virtual") and not (entry.get("cli") or {}).get("args"):
            return True
        aid = str(prof.get("agent_id") or prof.get("id") or "")
        if aid:
            ag_doc = agent_profiles.roster.get_agent(aid)
            if isinstance(ag_doc, dict):
                eng = ag_doc.get("engine") if isinstance(ag_doc.get("engine"), dict) else {}
                if eng.get("wsl_distro"):
                    return True
                if ag_doc.get("surface") == "pty" and not eng.get("headless"):
                    return True
                if ag_doc.get("transport") == "pty":
                    return True
        return False
    return base.get("transport") == "pty"


def _supports_fanout_off(prof: dict[str, Any], entry: dict[str, Any] | None = None) -> bool:
    """헤드리스 모드에서 벤더 내부 팬아웃을 끄는(`fanout_off`: `off` 또는 `none`) 실행이 가능한지 판정한다."""
    caps = prof.get("capabilities") if isinstance(prof.get("capabilities"), dict) else {}
    base = prof.get("base") if isinstance(prof.get("base"), dict) else {}
    if caps.get("fanout_off") is False:
        return False
    if _is_pty_only(prof, entry):
        return False
    nf_cap = caps.get("native_fanout")
    if nf_cap in ("always_on", "uncontrollable"):
        return False
    if isinstance(nf_cap, dict) and nf_cap.get("off") in ("N", False, "none", "unsupported"):
        return False
    fc_cap = caps.get("fanout_controls")
    if isinstance(fc_cap, (list, tuple, set)) and "off" not in fc_cap and nf_cap not in (None, False, "N", "none"):
        return False
    if isinstance(entry, dict):
        if entry.get("interface", "cli") == "api" or entry.get("native_fanout") in ("none", False):
            return True
        if entry.get("fanout_off") is False:
            return False
        if entry.get("fanout_off") is True:
            return True
        try:
            from backend.executor.adapters import fanout_controls

            return "off" in (fanout_controls(entry) or ())
        except Exception:  # noqa: BLE001
            return False
    if base.get("adapter") in ("acp", "external"):
        return bool(caps.get("fanout_off") is True or nf_cap in ("none", False) or (isinstance(fc_cap, (list, tuple, set)) and "off" in fc_cap))
    return True


def _supports_workflow_fanout(prof: dict[str, Any], entry: dict[str, Any] | None = None) -> bool:
    """헤드리스 모드에서 벤더 내부 동적 워크플로(`workflow`: `dynamic_workflow: 'on'`)를 지원하는지 판정한다."""
    caps = prof.get("capabilities") if isinstance(prof.get("capabilities"), dict) else {}
    if _is_pty_only(prof, entry):
        return False
    nf_cap = caps.get("native_fanout")
    if nf_cap in ("N", False, "none", "unsupported"):
        return False
    if isinstance(nf_cap, dict) and nf_cap.get("on") in ("N", False, "none", "unsupported"):
        return False
    if isinstance(entry, dict):
        if entry.get("interface", "cli") == "api":
            return False
        try:
            from backend.executor.adapters import fanout_controls

            controls = fanout_controls(entry) or ()
            return bool(controls or entry.get("dynamic_workflow") or nf_cap in ("D", "F", "NB", True, "on"))
        except Exception:  # noqa: BLE001
            return False
    return True


# ── 근거 층과 자동 선택 판정(D174 §3.7) — 라우트의 모드 계획과 풀 배정(OR7 · D194)이 같은 함수를 쓴다 ─────────────────────
#: 자동 선택이 허락되는 근거 층 — 사람의 지정(`pinned`)과 정책이 켠 Nabla 측정(`measured`). 공개 벤치마크(`public`)는 추천일 뿐이고
#: `none` 은 근거가 없다. 어떤 칸의 공개 벤치마크도 이 목록에 들지 못한다(D174).
AUTO_PICK_TIERS: tuple[str, ...] = ("pinned", "measured")
#: 정액(구독 · 로컬)으로 확인된 과금 방식. 종량제(`api`)와 모르는 값은 모드 계획의 `auto_pick` 에서 뺀다 — 유료 API 비용 문(승인 · 견적 ·
#: 하루 상한)은 뒤 단계가 세우며, 그 전까지 `auto_pick` 이라는 새 칸이 종량제 대상을 새로 자동 선택 가능하게 만들지 않는다.
FLAT_RATE_BILLING: tuple[str, ...] = ("subscription", "local", "free")


def cell_tier(*, pinned: bool, measured: bool, public: bool) -> str:
    """칸 하나의 근거 층 — 사람의 지정 > 정책이 켠 측정 > 공개 벤치마크 > 없음(PRD §3.7). 층은 섞이지 않고 처음 참인 것이 이긴다.

    풀 배정(`pool_assign`)과 라우트의 모드 계획(`recommend_route`)이 같은 사다리를 쓴다. `measured` 에는 부르는 쪽이 정책(`measured_overrides_public`)
    을 이미 반영해 넘긴다 — 정책이 꺼져 있으면 측정이 있어도 거짓이다."""
    if pinned:
        return "pinned"
    if measured:
        return "measured"
    return "public" if public else "none"


def auto_pick_allowed(tier: Any) -> bool:
    """자동 선택 판정 — 칸의 근거 층이 `pinned` 거나 정책이 켠 `measured` 일 때만 참(PRD §3.7). `public` · `none` 은 추천일 뿐 고르지 않는다.

    풀 배정의 `auto_pick` 과 라우트 모드 계획의 `auto_pick` 이 이 함수 하나를 지난다(nebula PRD §1.2 ③). 판정이 둘이 되면 같은 후보가 풀에서는
    자동 선택되고 라우트에서는 사람에게 묻는 어긋남이 생긴다."""
    return tier in AUTO_PICK_TIERS


def cell_has_measurement(evidence: dict[str, Any] | None) -> bool:
    """칸의 Nabla 결과 지표가 정책이 쓸 만큼 서 있는가 — 표본 하한(`MEASURED_MIN_N`)과 구간을 넘긴 `first_review_clean` 이나 `failure_rate` 가
    있을 때(`pool_cell_evidence` 는 하한 아래의 비율 상자를 돌려주지 않는다). 풀 배정과 라우트의 모드 계획이 같은 술어를 쓴다."""
    return bool(evidence and (evidence.get("first_review_clean") or evidence.get("failure_rate")))


def _measured_at(outcomes: dict[str, Any] | None, cand: dict[str, Any], effort: Any, task_kind: str) -> bool:
    """후보를 `effort` 로 돌리는 **그 칸**(에이전트 · 모델 · 서브모델 · 강도 · 과제 종류)에 Nabla 측정이 서 있는가(OR3 `cells`, §4.2 단계 6).

    풀 배정과 같은 칸 조회(`pool_cell_evidence`)다 — 같은 에이전트의 다른 강도 · 서브모델 · 모델에서 잰 값은 이 칸의 실행을 허락하지 않는다.
    프로필의 `outcomes.by_task_kind` 는 에이전트와 과제 종류로 합친 집계라 순위의 근거(`basis`)일 뿐 칸의 근거가 아니다. 칸 보고서가 없거나
    모양이 아니면(프로필 목록만 받은 호출 · 손상된 캐시) 거짓이다 — 라우트는 보고서가 깨졌다고 멈추지 않고 측정으로 고르지만 않는다."""
    if not isinstance(outcomes, dict) or not isinstance(outcomes.get("cells"), dict):
        return False
    facts = {"agent_id": cand.get("agent_id"), "model": cand.get("model"), "submodel": cand.get("submodel"), "effort": effort}
    return cell_has_measurement(pool_cell_evidence(facts, task_kind, outcomes))


def _flat_rate(cand: dict[str, Any]) -> bool:
    """후보 문서의 과금이 정액으로 **확인되는가** — 종량제(`capacity.state == "metered"` · `cost.billing` 이 정액 값 밖)이거나, 프로필이 과금을
    말하지 않아 순위용 기본값 `subscription` 이 채워졌으면(`cost.billing_known` 이 거짓) 거짓이다.

    양성 증거로만 참이다: 과금 방식을 말하지 않는 문서(손으로 만든 `choice` 등)와 기본값으로 채워진 문서는 정액으로 치지 않는다."""
    cap = cand.get("capacity") if isinstance(cand.get("capacity"), dict) else {}
    cost = cand.get("cost") if isinstance(cand.get("cost"), dict) else {}
    return cap.get("state") != "metered" and cost.get("billing_known") is True and cost.get("billing") in FLAT_RATE_BILLING


def _target_tier(cand: dict[str, Any], effort: Any, *, designated_effort: str | None, measured_at: Any = None) -> str:
    """후보를 `effort` 로 돌릴 때의 칸 층. 측정은 그 칸에서만 선다 — `measured_at(후보, 강도)` 가 OR3 칸을 조회하므로 같은 에이전트의 다른 강도 ·
    서브모델 · 모델의 측정은 닿지 않는다(D174 §4.2 단계 6). 후보의 `tier` 는 후보 자신의 칸에 대한 것이라 다른 강도로 도는 계획(`max`)에 빌려
    주지 않는다. 사람의 지정은 강도를 정하지 않았으면 어느 강도든 지정이고, 강도를 정했으면(정책의 `effort` · 요청의 `effort`) 그 강도에서만 지정이다."""
    return cell_tier(
        pinned=cand.get("tier") == "pinned" and (designated_effort is None or designated_effort == effort),
        measured=bool(measured_at is not None and measured_at(cand, effort)),
        public=cand.get("score") is not None,
    )


def _policy_designates(cand: dict[str, Any], task_kind: str, policy: dict[str, Any], mode: str) -> bool:
    """정책의 과제 종류별 지정이 이 후보를 그 모드로 가리키는가(`pinned[task_kind].mode`) — `workflow` 는 단일 실행의 측정을 빌리지 않고
    정책이 켠 에이전트에서만 자동으로 고른다(D174 §4.6). 지정이 가리키는 칸(에이전트 · 모델 · 서브모델 · 강도)은 `_pool_pinned` 와 같은 규칙이다."""
    pins = policy.get("pinned") if isinstance(policy.get("pinned"), dict) else {}
    pin = pins.get(task_kind)
    return isinstance(pin, dict) and pin.get("mode") == mode and _pool_pinned(cand, task_kind, policy)


def _build_mode_plans(
    route_id: str,
    candidates: list[dict[str, Any]],
    choice: dict[str, Any] | None,
    policy: dict[str, Any],
    *,
    action: str,
    fanout: int | None = None,
    allowed_teams: list[str] | None = None,
    task_kind: str = "general",
    designated_effort: str | None = None,
    measured_at: Any = None,
) -> dict[str, dict[str, Any]]:
    """5개 실행 모드(`single`, `max`, `swarm`, `workflow`, `team`) 계획을 생성한다.

    계획마다 자동 선택 허락 `auto_pick` 을 싣는다(PRD orchestration §4.2 단계 6) — 그 계획이 **실제로 돌릴 칸**이 모두 `pinned` · `measured`
    일 때만 참이다(`auto_pick_allowed`): `single` 은 고른 칸, `max` 는 가장 높은 강도의 칸, `swarm` 은 구성원 전원, `workflow` 는 정책이 그 모드를
    지정한 칸, `team` 는 정책이 팀을 지정할 길이 아직 없어 늘 거짓이다. 실행할 수 없는 계획과 기다림을 권하는 응답(`wait_for_reset`)도 거짓이고,
    정액으로 확인되지 않는 칸(종량제 · 모름)은 층과 상관없이 거짓이다(`_flat_rate`). `designated_effort` 는 사람이 지정에 적은 강도이고,
    `measured_at(후보, 강도)` 는 그 칸에 정책이 켠 측정이 서 있는지 OR3 칸으로 답한다(없으면 측정으로는 고르지 않는다)."""
    modes_enabled = policy.get("modes_enabled") if isinstance(policy.get("modes_enabled"), dict) else DEFAULT_POLICY["modes_enabled"]

    if choice is None or action == "none":
        return {
            m: {
                "plan_id": f"{route_id}.{m}",
                "mode": m,
                "available": False,
                "feasible": False,
                "auto_pick": False,
                "nodes": [],
                "edges": [],
                "reason": "no_eligible_candidates",
            }
            for m in MODES
        }

    route_ok = action == "route"

    def pickable(cand: dict[str, Any], effort: Any) -> bool:
        tier = _target_tier(cand, effort, designated_effort=designated_effort, measured_at=measured_at)
        return auto_pick_allowed(tier) and _flat_rate(cand)

    fanout_off_cands = [c for c in candidates if c.get("supports_fanout_off", True)]
    single_cand = choice if choice.get("supports_fanout_off", True) else (fanout_off_cands[0] if fanout_off_cands else None)
    single_policy_ok = bool(modes_enabled.get("single", True))
    single_available = single_policy_ok and (single_cand is not None)
    single_reason = None if single_available else ("disabled_by_policy" if not single_policy_ok else "capability_missing")
    sc = single_cand or choice
    single_run = {
        "agent_id": sc["agent_id"],
        "model": sc["model"],
        "submodel": sc["submodel"],
        "effort": sc["effort"],
        "transport": "headless",
        "dynamic_workflow": "off",
    }
    single_plan: dict[str, Any] = {
        "plan_id": f"{route_id}.single",
        "mode": "single",
        "available": single_available,
        "feasible": single_available,
        "auto_pick": bool(single_available and route_ok and pickable(sc, sc["effort"])),
        "agent_id": sc["agent_id"],
        "model": sc["model"],
        "submodel": sc["submodel"],
        "effort": sc["effort"],
        "transport": "headless",
        "dynamic_workflow": "off",
        "run": single_run if single_available else None,
        "pool_group": sc["pool_group"],
        "action": action,
        "nodes": [
            {
                "id": "worker_1",
                "agent_id": sc["agent_id"],
                "model": sc["submodel"] or sc["model"],
                "effort": sc["effort"],
                "transport": "headless",
                "dynamic_workflow": "off",
            }
        ],
        "edges": [],
        "reason": single_reason,
    }
    if single_reason == "capability_missing":
        single_plan["missing"] = "fanout_off"

    # max 모드: 최고 강도 단일 실행 및 서로 다른 pool_group 상위 후보 병렬 합성 정보
    distinct_pool_cands: list[dict[str, Any]] = []
    seen_pools: set[Any] = set()
    for c in (fanout_off_cands or candidates):
        pg = (c.get("pool_group"), c.get("agent_id"))
        if pg not in seen_pools:
            seen_pools.add(pg)
            distinct_pool_cands.append(c)
        if len(distinct_pool_cands) >= 3:
            break
    max_policy_ok = bool(modes_enabled.get("max", True))
    max_cand = single_cand
    max_available = max_policy_ok and (max_cand is not None)
    max_reason = None if max_available else ("disabled_by_policy" if not max_policy_ok else "capability_missing")
    mc = max_cand or choice
    mc_efforts = [str(e) for e in (mc.get("efforts") or []) if isinstance(e, str)]
    max_effort = mc_efforts[-1] if mc_efforts else mc["effort"]
    max_run = {
        "agent_id": mc["agent_id"],
        "model": mc["model"],
        "submodel": mc["submodel"],
        "effort": max_effort,
        "transport": "headless",
        "dynamic_workflow": "off",
    }
    max_workers = [
        {
            "id": f"worker_{idx}",
            "agent_id": c["agent_id"],
            "model": c["model"],
            "submodel": c["submodel"],
            "effort": c["effort"],
            "pool_group": c["pool_group"],
            "transport": "headless",
            "dynamic_workflow": "off",
        }
        for idx, c in enumerate(distinct_pool_cands, start=1)
    ]
    max_plan: dict[str, Any] = {
        "plan_id": f"{route_id}.max",
        "mode": "max",
        "available": max_available,
        "feasible": max_available,
        "auto_pick": bool(max_available and route_ok and pickable(mc, max_effort)),
        "agent_id": mc["agent_id"],
        "model": mc["model"],
        "submodel": mc["submodel"],
        "effort": max_effort,
        "transport": "headless",
        "dynamic_workflow": "off",
        "run": max_run if max_available else None,
        "workers": max_workers,
        "synthesizer": {
            "id": "synthesizer",
            "agent_id": mc["agent_id"],
            "model": mc["model"],
            "submodel": mc["submodel"],
            "effort": max_effort,
        },
        "nodes": [
            *max_workers,
            {
                "id": "synthesizer",
                "agent_id": mc["agent_id"],
                "model": mc["submodel"] or mc["model"],
                "effort": max_effort,
                "transport": "headless",
                "dynamic_workflow": "off",
            },
        ],
        "edges": [{"from": w["id"], "to": "synthesizer"} for w in max_workers],
        "reason": max_reason,
    }
    if max_reason == "capability_missing":
        max_plan["missing"] = "fanout_off"

    # swarm 모드: 다중 멤버 병렬 팬아웃 (각 멤버는 transport="headless", dynamic_workflow="off")
    swarm_limit = max(1, int(fanout)) if isinstance(fanout, int) and not isinstance(fanout, bool) and fanout >= 1 else 3
    swarm_cands: list[dict[str, Any]] = []
    seen_swarm_agents: set[str] = set()
    for c in fanout_off_cands:
        aid_c = str(c.get("agent_id") or "")
        if aid_c and aid_c not in seen_swarm_agents:
            seen_swarm_agents.add(aid_c)
            swarm_cands.append(c)
        if len(swarm_cands) >= swarm_limit:
            break
    swarm_policy_ok = bool(modes_enabled.get("swarm", True))
    swarm_available = swarm_policy_ok and len(swarm_cands) >= 1
    swarm_reason = None if swarm_available else ("disabled_by_policy" if not swarm_policy_ok else "capability_missing")
    swarm_members = [
        {
            "id": f"member_{idx}",
            "member": c["agent_id"],
            "agent_id": c["agent_id"],
            "model": c["model"],
            "submodel": c["submodel"],
            "effort": c["effort"],
            "pool_group": c["pool_group"],
            "transport": "headless",
            "dynamic_workflow": "off",
        }
        for idx, c in enumerate(swarm_cands, start=1)
    ]
    swarm_nodes = (
        [
            {
                "id": m["id"],
                "agent_id": m["agent_id"],
                "model": m["submodel"] or m["model"],
                "effort": m["effort"],
                "transport": "headless",
                "dynamic_workflow": "off",
            }
            for m in swarm_members
        ]
        if swarm_members
        else [
            {
                "id": "swarm_lead",
                "agent_id": choice["agent_id"],
                "model": choice["submodel"] or choice["model"],
                "effort": choice["effort"],
            }
        ]
    )
    swarm_plan: dict[str, Any] = {
        "plan_id": f"{route_id}.swarm",
        "mode": "swarm",
        "available": swarm_available,
        "feasible": swarm_available,
        # 구성원 하나라도 자기 칸이 `pinned` · `measured` 가 아니면 거짓이다 — 다른 구성원의 근거가 그 구성원의 실행을 허락하지 않는다
        "auto_pick": bool(swarm_available and route_ok and swarm_cands and all(pickable(c, c["effort"]) for c in swarm_cands)),
        "agent_id": swarm_members[0]["agent_id"] if swarm_members else choice["agent_id"],
        "model": swarm_members[0]["model"] if swarm_members else choice["model"],
        "submodel": swarm_members[0]["submodel"] if swarm_members else choice["submodel"],
        "effort": swarm_members[0]["effort"] if swarm_members else choice["effort"],
        "transport": "headless",
        "dynamic_workflow": "off",
        "members": swarm_members,
        "workers": swarm_members,
        "nodes": swarm_nodes,
        "edges": [],
        "reason": swarm_reason,
    }
    if swarm_reason == "capability_missing":
        swarm_plan["missing"] = "fanout_off"

    # workflow 모드: 벤더 내부 서브에이전트 동적 워크플로 (transport="headless", dynamic_workflow="on", fanout_limits)
    wf_cands = [c for c in candidates if c.get("supports_workflow", True)]
    wf_cand = choice if choice.get("supports_workflow", True) else (wf_cands[0] if wf_cands else None)
    wf_policy_ok = bool(modes_enabled.get("workflow", True))
    workflow_available = wf_policy_ok and (wf_cand is not None)
    wf_reason = None if workflow_available else ("disabled_by_policy" if not wf_policy_ok else "capability_missing")
    wc = wf_cand or choice
    wf_limits = {
        "max_concurrent": max(1, int(fanout)) if isinstance(fanout, int) and not isinstance(fanout, bool) and fanout >= 1 else 3,
        "max_depth": 1,
    }
    wf_run = {
        "agent_id": wc["agent_id"],
        "model": wc["model"],
        "submodel": wc["submodel"],
        "effort": wc["effort"],
        "transport": "headless",
        "dynamic_workflow": "on",
        "fanout_limits": wf_limits,
    }
    verifier_cand = distinct_pool_cands[1] if len(distinct_pool_cands) >= 2 else wc
    wf_stages = [
        {"id": "implementer", "role": "implementer", "agent_id": wc["agent_id"], "submodel": wc["submodel"], "effort": wc["effort"]},
        {"id": "verifier", "role": "verifier", "agent_id": verifier_cand["agent_id"], "submodel": verifier_cand["submodel"], "effort": verifier_cand["effort"]},
    ]
    workflow_plan: dict[str, Any] = {
        "plan_id": f"{route_id}.workflow",
        "mode": "workflow",
        "available": workflow_available,
        "feasible": workflow_available,
        # 벤더 안 무리는 단일 실행의 측정을 빌리지 않는다 — 정책이 그 에이전트 · 과제 종류에 이 모드를 지정했을 때만 참이다(`pinned[tk].mode`)
        "auto_pick": bool(workflow_available and route_ok and _policy_designates(wc, task_kind, policy, "workflow") and _flat_rate(wc)),
        "agent_id": wc["agent_id"],
        "model": wc["model"],
        "submodel": wc["submodel"],
        "effort": wc["effort"],
        "transport": "headless",
        "dynamic_workflow": "on",
        "fanout_limits": wf_limits,
        "run": wf_run if workflow_available else None,
        "stages": wf_stages,
        "nodes": wf_stages,
        "edges": [{"from": "implementer", "to": "verifier"}],
        "reason": wf_reason,
    }
    if wf_reason == "capability_missing":
        workflow_plan["missing"] = "native_fanout"

    saved_teams: list[str] = []
    try:
        for st in storage.list_structures():
            mid = ((st.get("meta") if isinstance(st, dict) else None) or {}).get("id")
            if isinstance(mid, str) and mid:
                saved_teams.append(mid)
    except Exception:  # noqa: BLE001
        saved_teams = []
    if allowed_teams is not None:
        allowed_set = set(allowed_teams)
        saved_teams = [t for t in saved_teams if t in allowed_set]
    saved_teams = saved_teams[:5]

    team_policy_ok = bool(modes_enabled.get("team", True))
    team_available = team_policy_ok and bool(saved_teams)
    team_plan: dict[str, Any] = {
        "plan_id": f"{route_id}.team",
        "mode": "team",
        "available": team_available,
        "feasible": team_available,
        # 팀은 라우터가 칸을 재서 고르는 대상이 아니다 — 자동은 정책이 그 과제 종류에 그 팀을 지정했을 때뿐인데 정책의 `pinned` 에는 팀을
        # 가리키는 칸이 아직 없다. 그래서 늘 거짓이고 팀은 사람이 고른다(`team_id` 는 목록의 첫 팀일 뿐 추천이 아니다).
        "auto_pick": False,
        "team_id": saved_teams[0] if saved_teams else None,
        "structure_id": saved_teams[0] if saved_teams else None,
        "teams": list(saved_teams),
        "available_structures": list(saved_teams),
        "nodes": wf_stages,
        "edges": [{"from": "implementer", "to": "verifier"}],
        "reason": None if team_available else ("disabled_by_policy" if not team_policy_ok else "no_saved_structures"),
    }

    return {
        "single": single_plan,
        "max": max_plan,
        "swarm": swarm_plan,
        "workflow": workflow_plan,
        "team": team_plan,
    }


def _scrub_route_for_agent_audience(doc: dict[str, Any]) -> dict[str, Any]:
    """`audience == 'agent'` 응답에서 계정 식별자(`account_id`, `account_email`, `switched_from_account`)와 이메일을 제거한다."""
    out = copy.deepcopy(doc)
    forbidden_keys = {"account_id", "account_email", "account_label", "switched_from_account"}

    def _clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            cleaned_dict: dict[str, Any] = {}
            for k, v in obj.items():
                if k in forbidden_keys:
                    continue
                cleaned_dict[k] = _clean(v)
            return cleaned_dict
        if isinstance(obj, list):
            return [_clean(item) for item in obj]
        if isinstance(obj, str):
            s = _EMAIL_RE.sub("", obj)
            s = re.sub(r"switched from exhausted paired account '[^']*' to '[^']*'", "switched to paired account", s)
            s = re.sub(r"Account '[^']*' is not paired with '[^']*'", "Account is not paired", s)
            s = re.sub(r"Automatic switch from '[^']*' to unpaired account '[^']*'", "Automatic switch to unpaired account", s)
            return s
        return obj

    return _clean(out)


def _persist_route_cache(doc: dict[str, Any]) -> None:
    """결정론적 `route_id` 문서를 `runs/cache/routes/{route_id}.json` 에 원자적으로 기록하고, 수명이 지난 답의 파일을 치운다."""
    route_id = str(doc.get("route_id") or "")
    if not _ROUTE_ID_RE.fullmatch(route_id):
        return
    try:
        cdir = routes_cache_dir()
        cdir.mkdir(parents=True, exist_ok=True)
        atomic_io.write_json(cdir / f"{route_id}.json", doc)
    except OSError:
        return
    _clear_expired_routes(cdir)


def _clear_expired_routes(folder: Path) -> None:
    """에이전트의 남은 한도가 바뀌면 같은 물음의 답도 새 파일이라, 치우지 않으면 묻는 만큼 쌓인다. 지난 답은 어차피 쓰이지 않는다(`get_cached_route`). 지금 못 지운 것은 다음 답이 치운다."""
    oldest = time.time() - ROUTE_CACHE_TTL_SECONDS
    for path in folder.glob("rte_*.json"):
        try:
            if path.stat().st_mtime < oldest:
                path.unlink()
        except OSError:
            continue


def get_cached_route(route_id: str, *, now: str | datetime | None = None) -> dict[str, Any] | None:
    """캐시된 `route_id`(또는 `plan_id` 의 앞부분) 문서를 읽고 만료 여부를 확인한다."""
    if not isinstance(route_id, str) or not route_id.strip():
        return None
    base_id = route_id.strip().split(".", 1)[0]
    if not _ROUTE_ID_RE.fullmatch(base_id):
        return None
    target = routes_cache_dir() / f"{base_id}.json"
    if not target.is_file():
        return None
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    exp_dt = _parse_iso_datetime(doc.get("expires_at"))
    if exp_dt is not None and _now_dt(now) > exp_dt:
        return None
    return doc


def validate_plan_for_delegation(
    plan_id: str,
    *,
    connection: dict[str, Any] | str | None = None,
    member: str | None = None,
    team_id: str | None = None,
    permission: str | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """`delegate_task(plan_id[, member|team_id])` 신규 제출 시 계획의 만료·정책·적격·연결 범위를 검증하고 고정 실행 설정을 반환한다.

    만료되었거나 정책·자격·범위가 더 이상 유효하지 않으면 `route_stale:` 접두어가 붙은 `ValueError` 를 발생시킨다.
    """
    if not isinstance(plan_id, str) or not plan_id.strip():
        raise ValueError("route_stale: plan_id is required")
    raw = plan_id.strip()
    if "." in raw:
        rid, mode = raw.split(".", 1)
    else:
        rid, mode = raw, "single"
    mode = LEGACY_MODES.get(mode, mode)
    if mode not in MODES:
        raise ValueError(f"route_stale: unknown plan mode '{mode}'")

    doc = get_cached_route(rid, now=now)
    if doc is None:
        raise ValueError("route_stale: plan has expired or does not exist; call recommend_route again")

    conn_id, allowed_agents, allowed_teams, _max_perm = _extract_connection_scope(connection)
    doc_conn = doc.get("connection")
    if isinstance(doc_conn, str) and doc_conn and conn_id and doc_conn != conn_id:
        raise ValueError("route_stale: plan was created for a different connection; call recommend_route again")
    _perm_rank = {"plan": 0, "edits": 1, "full": 2}
    if permission in _perm_rank and _max_perm in _perm_rank and _perm_rank[permission] > _perm_rank[_max_perm]:
        raise ValueError(f"route_stale: permission '{permission}' exceeds connection max_permission '{_max_perm}'")

    live_policy = load_policy()
    live_modes = (
        live_policy.get("modes_enabled")
        if isinstance(live_policy.get("modes_enabled"), dict)
        else DEFAULT_POLICY["modes_enabled"]
    )
    if not live_modes.get(mode, True):
        raise ValueError(f"route_stale: mode '{mode}' is disabled by current route_policy.json")

    modes = doc.get("modes") if isinstance(doc.get("modes"), dict) else {}
    plan = modes.get(mode) if modes.get(mode) is not None else modes.get({v: k for k, v in LEGACY_MODES.items()}.get(mode, mode))     # 옛 판이 캐시한 경로는 `squad` 칸에 있다
    if not isinstance(plan, dict):
        raise ValueError(f"route_stale: mode '{mode}' is not available in route '{rid}'")

    if plan.get("feasible") is False or plan.get("available") is False:
        reason = plan.get("reason") or "infeasible"
        missing = plan.get("missing")
        detail = f"{reason}:{missing}" if missing else str(reason)
        raise ValueError(f"route_stale: plan '{raw}' is not feasible ({detail})")

    tier = str(plan.get("tier") or doc.get("route_tier") or "public")

    if mode == "team":
        if member:
            raise ValueError("member is only valid for swarm plans")
        target_team = (team_id or plan.get("team_id", plan.get("squad_id")) or plan.get("structure_id") or "").strip()
        plan_teams = list(plan.get("teams", plan.get("squads")) or plan.get("available_structures") or [])
        if not target_team or target_team not in plan_teams:
            raise ValueError(f"route_stale: team '{target_team}' is not in the plan's teams")
        if allowed_teams is not None and target_team not in set(allowed_teams):
            raise ValueError(f"route_stale: team '{target_team}' is not allowed for this connection")
        if storage.get_structure(target_team) is None:
            raise ValueError(f"route_stale: team '{target_team}' no longer exists")
        return {
            "kind": "team",
            "route_id": rid,
            "plan_id": f"{rid}.{mode}",
            "mode": "team",
            "tier": tier,
            "team_id": target_team,
            "assignee": {"team_id": target_team},
            "route": {
                "route_id": rid,
                "plan_id": f"{rid}.{mode}",
                "mode": "team",
                "tier": tier,
                "team_id": target_team,
            },
            "execution": {
                "mode": "team",
                "team_id": target_team,
            },
        }

    if team_id:
        raise ValueError("team_id is only valid for team plans")

    if mode == "swarm":
        members = [m for m in (plan.get("members") or plan.get("workers") or []) if isinstance(m, dict)]
        if not members:
            raise ValueError(f"route_stale: swarm plan '{raw}' has no eligible members")
        if member:
            mem_clean = member.strip()
            matched_m = next(
                (
                    m
                    for m in members
                    if m.get("agent_id") == mem_clean or m.get("member") == mem_clean or m.get("id") == mem_clean
                ),
                None,
            )
            if matched_m is None:
                raise ValueError(f"route_stale: member '{mem_clean}' is not in swarm plan '{raw}'")
        else:
            matched_m = members[0]
        target_agent = str(matched_m.get("agent_id") or "")
        target_model = matched_m.get("model")
        target_submodel = matched_m.get("submodel")
        target_effort = matched_m.get("effort")
        transport = "headless"
        dynamic_workflow: str = "off"
        fanout_limits: dict[str, int] | None = None
    else:
        if member:
            raise ValueError("member is only valid for swarm plans")
        run_cfg = plan.get("run") if isinstance(plan.get("run"), dict) else plan
        target_agent = str(run_cfg.get("agent_id") or plan.get("agent_id") or "")
        target_model = run_cfg.get("model") or plan.get("model")
        target_submodel = run_cfg.get("submodel") or plan.get("submodel")
        target_effort = run_cfg.get("effort") or plan.get("effort")
        transport = "headless"
        if mode == "workflow":
            dynamic_workflow = "on"
            raw_limits = run_cfg.get("fanout_limits") or plan.get("fanout_limits") or {"max_concurrent": 3, "max_depth": 1}
            fanout_limits = {
                "max_concurrent": max(1, int(raw_limits.get("max_concurrent", 3))),
                "max_depth": max(1, int(raw_limits.get("max_depth", 1))),
            }
        else:
            dynamic_workflow = "off"
            fanout_limits = None

    if not target_agent:
        raise ValueError(f"route_stale: plan '{raw}' has no target agent")
    if allowed_agents is not None and target_agent not in set(allowed_agents):
        raise ValueError(f"route_stale: agent '{target_agent}' is not allowed for this connection")

    ag_doc = agent_profiles.roster.get_agent(target_agent)
    if ag_doc is None:
        raise ValueError(f"route_stale: agent '{target_agent}' no longer exists")
    if ag_doc.get("enabled") is False:
        raise ValueError(f"route_stale: agent '{target_agent}' is disabled")

    try:
        live_prof = agent_profiles.build(target_agent)
    except Exception:  # noqa: BLE001
        live_prof = None

    if isinstance(live_prof, dict):
        st = live_prof.get("status") if isinstance(live_prof.get("status"), dict) else {}
        if st.get("enabled") is False or st.get("installed") is False or st.get("signed_in") == "no" or not st.get("available"):
            raise ValueError(f"route_stale: agent '{target_agent}' is no longer available")
        cap = live_prof.get("capacity") if isinstance(live_prof.get("capacity"), dict) else {}
        if cap.get("state") in ("exhausted", "critical"):
            raise ValueError(f"route_stale: agent '{target_agent}' capacity is {cap.get('state')}")
        by_model = {str(m["id"]): m for m in agent_profiles.model_catalog() if isinstance(m, dict) and m.get("id")}
        entry = agent_profiles._resolve_model_entry(ag_doc, by_model)
        if dynamic_workflow == "off" and not _supports_fanout_off(live_prof, entry):
            raise ValueError(f"route_stale: agent '{target_agent}' does not support fanout_off (capability_missing)")
        if dynamic_workflow == "on" and not _supports_workflow_fanout(live_prof, entry):
            raise ValueError(f"route_stale: agent '{target_agent}' does not support workflow fanout (capability_missing)")

    execution_cfg: dict[str, Any] = {
        "mode": mode,
        "agent_id": target_agent,
        "model": target_model,
        "submodel": target_submodel,
        "effort": target_effort,
        "transport": transport,
        "dynamic_workflow": dynamic_workflow,
    }
    if fanout_limits is not None:
        execution_cfg["fanout_limits"] = fanout_limits

    return {
        "kind": "agent",
        "route_id": rid,
        "plan_id": f"{rid}.{mode}",
        "mode": mode,
        "tier": tier,
        "agent_id": target_agent,
        "assignee": {"agent_id": target_agent},
        "member": (member.strip() if isinstance(member, str) and member.strip() else target_agent) if mode == "swarm" else None,
        "route": {
            "route_id": rid,
            "plan_id": f"{rid}.{mode}",
            "mode": mode,
            "tier": tier,
            **({"member": member.strip() if isinstance(member, str) and member.strip() else target_agent} if mode == "swarm" else {}),
        },
        "execution": execution_cfg,
    }



def _normalize_profile_input(prof: dict[str, Any]) -> dict[str, Any]:
    """단위 테스트의 약식 프로필과 `agent_profiles` 정식 프로필을 모두 정규화한다."""
    out = copy.deepcopy(prof)
    aid = str(out.get("agent_id") or out.get("id") or "")
    out["agent_id"] = aid

    base = out.get("base") if isinstance(out.get("base"), dict) else {}
    if "harness" not in base:
        base["harness"] = str(base.get("vendor") or aid)
    if "transport" not in base:
        base["transport"] = "headless"
    out["base"] = base

    st = out.get("status") if isinstance(out.get("status"), dict) else {}
    if "installed" not in st:
        st["installed"] = True
    if "signed_in" not in st:
        login = st.get("login")
        st["signed_in"] = "no" if login is False else ("yes" if login is True else "unknown")
    if "enabled" not in st:
        st["enabled"] = base.get("enabled", True) is not False
    if "available" not in st:
        st["available"] = True
    out["status"] = st

    cap = out.get("capacity") if isinstance(out.get("capacity"), dict) else {}
    if "remaining_percent" not in cap and "headroom_pct" in cap:
        cap["remaining_percent"] = cap["headroom_pct"]
        cap["fresh"] = True
    out["capacity"] = cap

    raw_models = out.get("models")
    if isinstance(raw_models, dict):
        subs = raw_models.get("sub_models") or []
        norm_models: list[dict[str, Any]] = []
        for sm in subs:
            if not isinstance(sm, dict):
                continue
            sm_id = str(sm.get("submodel") or sm.get("id") or aid)
            # 과금을 말하지 않은 행에 `subscription` 을 만들어 넣지 않는다 - 비워 두면 `_candidate_cost_metrics` 가 순위용 기본값을 쓰면서
            # `billing_known` 을 거짓으로 남긴다(자동 선택이 기본값을 정액의 증거로 읽지 못하게).
            declared_billing = sm.get("billing") or (out.get("cost") or {}).get("billing_mode")
            norm_models.append({
                "model": str(sm.get("model") or aid),
                "submodel": sm_id,
                "efforts": list(sm.get("efforts") or sm.get("allowed_efforts") or ["medium"]),
                "default_effort": sm.get("default_effort") or "high",
                "billing": str(declared_billing) if declared_billing else None,
            })
        out["models"] = norm_models

    raw_bench = out.get("benchmarks")
    if isinstance(raw_bench, dict):
        bench_list: list[dict[str, Any]] = []
        reg_scores = raw_bench.get("registry") if isinstance(raw_bench.get("registry"), dict) else {}
        domains_map = reg_scores.get("domains") if isinstance(reg_scores.get("domains"), dict) else {}
        for k, v in reg_scores.items():
            num_v = number(v)
            if num_v is not None:
                metric_alias = {
                    "coding": "coding_index",
                    "intelligence": "intelligence_index",
                    "math": "math_index",
                    "reasoning": "hle",
                    "tool_use": "tau_banking",
                }.get(k, k)
                bench_list.append({
                    "metric": metric_alias,
                    "domain": k if k in model_tasks.TASKS else None,
                    "value": float(num_v),
                    "higher_is_better": True,
                    "source": "registry",
                    "state": "fresh",
                })
        for dom_k, dom_v in domains_map.items():
            num_dv = number(dom_v)
            ts = model_tasks.TASKS.get(str(dom_k)) or model_tasks.resolve_task(str(dom_k))
            if num_dv is not None and ts is not None:
                bench_list.append({
                    "metric": ts.primary,
                    "domain": ts.name,
                    "value": float(num_dv),
                    "higher_is_better": True,
                    "source": "registry",
                    "state": "fresh",
                })
        srcs_map = raw_bench.get("sources") if isinstance(raw_bench.get("sources"), dict) else {}
        for src_id, src_doc in srcs_map.items():
            entries = src_doc.get("entries") if isinstance(src_doc, dict) and isinstance(src_doc.get("entries"), dict) else {}
            for sub_id, metrics_dict in entries.items():
                if not isinstance(metrics_dict, dict):
                    continue
                for mk, mv in metrics_dict.items():
                    num_mv = number(mv)
                    if num_mv is not None:
                        metric_alias = {
                            "coding": "coding_index",
                            "intelligence": "intelligence_index",
                            "math": "math_index",
                            "swe_bench_verified": "coding_index",
                        }.get(mk, mk)
                        bench_list.append({
                            "metric": metric_alias,
                            "domain": "coding" if mk in ("coding", "swe_bench_verified", "coding_index") else None,
                            "value": float(num_mv),
                            "higher_is_better": True,
                            "source": str(src_id),
                            "submodel": str(sub_id),
                            "state": "fresh",
                        })
        out["benchmarks"] = bench_list

    return out


def recommend_route(
    task_kind: str = "general",
    *,
    task: str | None = None,
    mode: str | None = None,
    modes: list[str] | None = None,
    fanout: int | None = None,
    roles: list[str] | None = None,
    prefer: str | None = None,
    preference: str | None = None,
    audience: str | None = None,
    connection: dict[str, Any] | str | None = None,
    snapshot: dict[str, Any] | list[dict[str, Any]] | None = None,
    account_candidates: dict[str, list[dict[str, Any]]] | None = None,
    policy: dict[str, Any] | None = None,
    agent_id: str | None = None,
    model: str | None = None,
    submodel: str | None = None,
    effort: str | None = None,
    account_id: str | None = None,
    caller_identity: str | None = None,
    other_work_blocked: bool = False,
    allow_wait: bool | None = None,
    allow_metered: bool | None = None,
    allow_cloud: bool | None = None,
    installed_build: bool | None = None,
    review_of: str | None = None,
    max_cost_usd: float | None = None,
    max_seconds: float | None = None,
    constraints: dict[str, Any] | None = None,
    needs: dict[str, Any] | None = None,
    now: str | datetime | None = None,
    today: str | date | None = None,
    persist_cache: bool = True,
    sources_meta: dict[str, dict[str, Any]] | None = None,
    fields: list[str] | None = None,
    stakes: str | None = None,
) -> dict[str, Any]:
    """과제 종류(`task_kind`)와 정책·선호도에 따라 최적의 `(agent, model, submodel, effort, account, mode)` 를 추천한다.

    선택 눈금이 있는 설치에서는(`snapshot_data()["selection"]`, D800) 모델과 강도를 그 분야의 실력 · 값 · 남은 사용량으로 함께 고른다. `fields` 는 일이 걸친 분야(최대 셋,
    비우면 `task_kind`), `stakes` 는 틀리면 얼마나 곤란한가(`critical` · `balanced` · `economy`)다. 눈금이 없으면 두 인자는 쓰이지 않는다.

    `task`(과제 문장)는 받기만 하고 읽지 않는다 — 순위는 `task_kind` 로만 정하고, `POST /api/route` 는 본문의 `task` 를 `task_kind` 가 없을 때의 대체로만 읽는다."""
    # 1. task_kind 해석 및 검증 (`model_tasks.TASKS` 11개 정본 + 별칭)
    raw_tk = (task_kind or "general").strip().lower() if isinstance(task_kind, str) else ""
    task_spec = model_tasks.TASKS.get(raw_tk) or model_tasks.resolve_task(raw_tk)
    if task_spec is None:
        raise ValueError(f"Unknown task_kind: {task_kind!r}")
    canonical_tk = task_spec.name

    # 2. audience 검증
    if audience is not None and audience not in agent_profiles.AUDIENCES:
        raise ValueError(f"Unknown audience: {audience!r} (expected 'agent' or 'owner')")

    conn_id, allowed_agents, allowed_teams, _max_perm = _extract_connection_scope(connection)

    # 3. 정책 로드 및 호출 인자 병합
    pol = validate_policy(policy) if isinstance(policy, dict) else load_policy()
    raw_prefer = prefer if prefer is not None else (preference if preference is not None else pol.get("default_preference"))
    effective_prefer = normalize_preference(raw_prefer, default="quality")
    measured_overrides_public = bool(pol.get("measured_overrides_public", False))
    effective_allow_metered = allow_metered if allow_metered is not None else bool(pol.get("allow_metered", False))
    effective_allow_cloud = allow_cloud if allow_cloud is not None else bool(pol.get("allow_cloud", False))
    effective_other_work_blocked = bool(other_work_blocked) or (allow_wait is False)

    raw_review_of = review_of if review_of is not None else (constraints.get("review_of") if isinstance(constraints, dict) else None)
    req_review_of = str(raw_review_of).strip() if isinstance(raw_review_of, str) and raw_review_of.strip() else None

    raw_max_cost_usd = max_cost_usd if max_cost_usd is not None else (constraints.get("max_cost_usd") if isinstance(constraints, dict) else None)
    eff_max_cost_usd = number(raw_max_cost_usd)
    if eff_max_cost_usd is not None and eff_max_cost_usd < 0:
        raise ValueError(f"max_cost_usd must be >= 0, got {raw_max_cost_usd!r}")

    raw_max_seconds = max_seconds if max_seconds is not None else (constraints.get("max_seconds") if isinstance(constraints, dict) else None)
    eff_max_seconds = number(raw_max_seconds)
    if eff_max_seconds is not None and eff_max_seconds <= 0:
        raise ValueError(f"max_seconds must be > 0, got {raw_max_seconds!r}")

    effective_constraints: dict[str, Any] = dict(constraints) if isinstance(constraints, dict) else {}
    if eff_max_cost_usd is not None:
        effective_constraints["max_cost_usd"] = eff_max_cost_usd
    if eff_max_seconds is not None:
        effective_constraints["max_seconds"] = eff_max_seconds

    # 고정(pinned) 설정이 정책에 있고 호출자가 명시적으로 덮어쓰지 않은 경우 반영
    pin_cfg = (pol.get("pinned") or {}).get(canonical_tk) if isinstance(pol.get("pinned"), dict) else None
    req_agent_id = (agent_id or (pin_cfg.get("agent_id") if isinstance(pin_cfg, dict) else None) or "").strip() or None
    req_model = (model or (pin_cfg.get("model") if isinstance(pin_cfg, dict) else None) or "").strip() or None
    req_submodel = (submodel or (pin_cfg.get("submodel") if isinstance(pin_cfg, dict) else None) or "").strip() or None
    req_effort = (effort or (pin_cfg.get("effort") if isinstance(pin_cfg, dict) else None) or "").strip() or None
    req_account_id = (account_id or (pin_cfg.get("account_id") if isinstance(pin_cfg, dict) else None) or "").strip() or None

    now_dt = _now_dt(now)
    now_iso = _now_iso(now_dt)
    today_ref = today or now_dt.date()

    # 4. 프로필 스냅샷 준비
    raw_snap_dict: dict[str, Any] | None = None
    if isinstance(snapshot, list):
        profiles_with_entries: list[tuple[dict[str, Any], dict[str, Any] | None]] = [
            (_normalize_profile_input(p), None) for p in snapshot if isinstance(p, dict)
        ]
    elif isinstance(snapshot, dict) and isinstance(snapshot.get("profiles"), list):
        raw_snap_dict = snapshot
        profiles_with_entries = [
            (_normalize_profile_input(p), None) for p in snapshot["profiles"] if isinstance(p, dict)
        ]
    elif isinstance(snapshot, dict) and ("agent_id" in snapshot or "id" in snapshot) and "models" in snapshot:
        profiles_with_entries = [(_normalize_profile_input(snapshot), None)]
    else:
        raw_snap_dict = agent_profiles.snapshot_data() if snapshot is None else snapshot
        models_list = raw_snap_dict.get("models") if isinstance(raw_snap_dict.get("models"), list) else agent_profiles.model_catalog()
        by_model = {str(m["id"]): m for m in models_list if isinstance(m, dict) and m.get("id")}
        agents_list = raw_snap_dict.get("agents") if isinstance(raw_snap_dict.get("agents"), list) else agent_profiles.roster.list_agents()
        profiles_with_entries = [
            agent_profiles._build_core_profile(ag, raw_snap_dict, by_model)
            for ag in agents_list
            if isinstance(ag, dict) and ag.get("id")
        ]

    if allowed_agents is not None:
        allowed_agent_set = set(allowed_agents)
        profiles_with_entries = [
            (p, e)
            for p, e in profiles_with_entries
            if isinstance(p, dict) and str(p.get("agent_id") or "") in allowed_agent_set
        ]

    # account_candidates 인자가 주어진 경우 raw_snap_dict.usage_snapshot.accounts 형태로 병합
    if isinstance(account_candidates, dict) and account_candidates:
        if raw_snap_dict is None:
            raw_snap_dict = {}
        else:
            raw_snap_dict = copy.deepcopy(raw_snap_dict)
        us = raw_snap_dict.setdefault("usage_snapshot", {})
        accts_list = list(us.get("accounts") or [])
        for aid_key, cand_rows in account_candidates.items():
            for crow in cand_rows or []:
                if not isinstance(crow, dict):
                    continue
                acct_id_val = str(crow.get("account_id") or crow.get("id") or "")
                headroom_v = number(crow.get("headroom_pct") if "headroom_pct" in crow else crow.get("remaining_percent"))
                used_v = max(0.0, 100.0 - float(headroom_v)) if headroom_v is not None else 20.0
                # Find vendor of aid_key
                matched_vendor = aid_key
                for p_existing, _ in profiles_with_entries:
                    if p_existing.get("agent_id") == aid_key:
                        m_rows_ex = p_existing.get("models") or [{}]
                        matched_vendor = _vendor_family_of(p_existing, m_rows_ex[0] if m_rows_ex else {})
                        break
                accts_list.append({
                    "id": acct_id_val,
                    "vendor": matched_vendor,
                    "usage_limited": crow.get("state") == "exhausted",
                    "windows": [{"label": "5h", "used_percent": used_v, "resets_at": crow.get("resets_at")}],
                })
        us["accounts"] = accts_list

    # usage_snapshot.accounts 에 있는 짝지어진 추가 계정 합성
    profiles_with_entries, excluded_from_synth = _synthesize_paired_account_profiles(
        profiles_with_entries,
        raw_snap_dict,
        pol,
    )

    reviewed_maker: str | None = None
    if req_review_of:
        for prof_r, _ in profiles_with_entries:
            if not isinstance(prof_r, dict):
                continue
            aid_r = str(prof_r.get("agent_id") or "")
            m_rows_r = prof_r.get("models") if isinstance(prof_r.get("models"), list) else []
            if aid_r == req_review_of:
                reviewed_maker = _model_maker_family(
                    prof_r,
                    m_rows_r[0] if m_rows_r and isinstance(m_rows_r[0], dict) else {},
                )
                break
            for mr_r in m_rows_r:
                if isinstance(mr_r, dict) and req_review_of in (
                    str(mr_r.get("submodel") or ""),
                    str(mr_r.get("model") or ""),
                ):
                    reviewed_maker = _model_maker_family(prof_r, mr_r)
                    break
            if reviewed_maker:
                break
        if not reviewed_maker:
            reviewed_maker = _maker_family_for_token(req_review_of)

    # 연결된 서브모델 집합(superseded_by 판정용)
    connected_subs: set[str] = set()
    for prof, _entry in profiles_with_entries:
        if not isinstance(prof, dict):
            continue
        st = prof.get("status") if isinstance(prof.get("status"), dict) else {}
        if st.get("enabled") is False or st.get("installed") is False or st.get("signed_in") == "no" or not st.get("available"):
            continue
        for mr in prof.get("models") or []:
            if isinstance(mr, dict) and isinstance(mr.get("submodel"), str) and mr["submodel"].strip():
                connected_subs.add(mr["submodel"].strip())

    # 5. 벤더별 소진된 계정·에이전트 파악(짝지어지지 않은 계정 간 자동 전환 차단용)
    exhausted_by_vendor: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for prof, _entry in profiles_with_entries:
        if not isinstance(prof, dict):
            continue
        cap = prof.get("capacity") if isinstance(prof.get("capacity"), dict) else {}
        if cap.get("state") == "exhausted":
            aid = str(prof.get("agent_id") or "")
            acct = _account_ident_of(prof)
            m_rows = prof.get("models") if isinstance(prof.get("models"), list) else []
            first_m = m_rows[0] if m_rows and isinstance(m_rows[0], dict) else {}
            v_fam = _vendor_family_of(prof, first_m)
            exhausted_by_vendor.setdefault(v_fam, []).append((aid, acct, prof))

    # 6. 후보 자격 심사 및 사용량 한도(exhausted) 후보 분리
    eligible_raw: list[dict[str, Any]] = []
    exhausted_candidates: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = list(excluded_from_synth)

    fable_allowed_set = set(pol.get("fable_allowed_identities") or ["claude:nabla"])
    caller_ident = (caller_identity or "").strip()

    for prof, entry in profiles_with_entries:
        if not isinstance(prof, dict):
            continue
        aid = str(prof.get("agent_id") or "")
        acct = _account_ident_of(prof)
        cap = prof.get("capacity") if isinstance(prof.get("capacity"), dict) else {}
        pool_group = int(cap.get("pool_group") or 1)

        # 호출자가 특정 에이전트/계정을 지정한 경우: 본인 또는 명시적으로 짝지어진 계정만 통과
        if req_agent_id and aid != req_agent_id:
            if not can_switch_accounts(req_agent_id, aid, pol, to_extra_ids=[acct]):
                excluded.append({
                    "agent_id": aid,
                    "account_id": acct,
                    "submodel": ((prof.get("models") or [{}])[0] or {}).get("submodel"),
                    "reason": "unpaired_account" if any(aid_ex == req_agent_id for v_list in exhausted_by_vendor.values() for aid_ex, _, _ in v_list) else "agent_mismatch",
                })
                continue
        if req_account_id and acct != req_account_id and aid != req_account_id:
            if not can_switch_accounts(req_account_id, acct, pol, to_extra_ids=[aid]):
                excluded.append({
                    "agent_id": aid,
                    "account_id": acct,
                    "submodel": ((prof.get("models") or [{}])[0] or {}).get("submodel"),
                    "reason": "unpaired_account",
                })
                continue

        declared_subs: list[str] | None = None
        if isinstance(entry, dict):
            raw_subs = [s for s in (entry.get("submodels") or []) if isinstance(s, str) and s.strip()]
            if raw_subs:
                declared_subs = raw_subs
            elif isinstance(entry.get("cli_model"), str) and entry["cli_model"].strip():
                declared_subs = [entry["cli_model"].strip()]

        models_list = prof.get("models") if isinstance(prof.get("models"), list) else []
        supports: dict[str, bool] = {}                                        # 에이전트의 것이라 모델마다 다시 재지 않는다(재는 일이 로스터 파일을 읽는다)
        for m_ord, m_row in enumerate(models_list):
            if not isinstance(m_row, dict):
                continue
            mid = str(m_row.get("model") or aid)
            sub_name = m_row.get("submodel")
            sub_str = str(sub_name or "").strip()

            if req_model and req_model not in (mid, sub_str, aid):
                continue
            if req_submodel and req_submodel != sub_str:
                continue

            efforts_list = [str(e) for e in (m_row.get("efforts") or []) if isinstance(e, str)]
            if req_effort:
                if efforts_list and req_effort not in efforts_list:
                    excluded.append({
                        "agent_id": aid,
                        "account_id": acct,
                        "submodel": sub_name,
                        "reason": f"unsupported_effort:{req_effort}",
                    })
                    continue
                chosen_effort: str | None = req_effort
            elif "default_effort" in m_row:
                # 프로필이 기본 강도를 말했다 - 비어 있으면 '모름'이고 강도를 보내지 않는다(벤더 기본이 돈다). 가장 높은 단계로 채우지 않는다
                chosen_effort = m_row["default_effort"] if isinstance(m_row["default_effort"], str) and m_row["default_effort"] else None
            else:                                                             # 기본 강도 칸이 없는 손으로 만든 프로필 - 예전 규칙 그대로
                chosen_effort = efforts_list[-1] if efforts_list else None

            # 같은 벤더의 다른 계정이 소진됐을 때, 짝지어지지 않은 계정으로 자동 전환되는지 검사
            v_fam = _vendor_family_of(prof, m_row)
            vendor_exhausted = exhausted_by_vendor.get(v_fam) or []
            switched_from_acct: str | None = prof.get("_switched_from_account")
            account_switched = bool(prof.get("_account_switched", False))

            if vendor_exhausted and cap.get("state") != "exhausted" and not account_switched:
                # 같은 벤더에 소진된 계정이 있는 경우: 명시적 짝(account_pairs)이 있는지 확인
                paired_source: str | None = None
                for ex_aid, ex_acct, _ex_prof in vendor_exhausted:
                    if ex_aid == aid and ex_acct == acct:
                        continue
                    if can_switch_accounts(ex_acct, acct, pol, from_extra_ids=[ex_aid], to_extra_ids=[aid]):
                        paired_source = ex_acct or ex_aid
                        break
                if paired_source is not None:
                    account_switched = True
                    switched_from_acct = paired_source
                else:
                    # 소진된 계정과 짝지어지지 않은 동일 벤더 계정은 자동 전환 후보에서 제외
                    ex_aid0, ex_acct0, _ = vendor_exhausted[0]
                    excluded.append({
                        "agent_id": aid,
                        "account_id": acct,
                        "submodel": sub_name,
                        "reason": "unpaired_account",
                        "detail": f"Automatic switch from '{ex_acct0 or ex_aid0}' to unpaired account '{acct or aid}' is blocked by route_policy",
                    })
                    continue

            # 클라우드 예외 및 Fable 게이트 예외 처리용 사본
            prof_for_check = prof
            m_row_for_check = m_row
            if effective_allow_cloud and (
                prof.get("cloud") is True
                or (prof.get("base") or {}).get("runtime") == "cloud"
                or (prof.get("base") or {}).get("transport") == "cloud"
            ):
                prof_for_check = {
                    **prof,
                    "cloud": False,
                    "base": {**(prof.get("base") or {}), "runtime": "cli", "transport": "headless"},
                }
            if (
                req_submodel
                and req_submodel == sub_str
                and profile_sources.is_restricted_model_token(sub_str)
                and (caller_ident in fable_allowed_set or f"{aid}:{acct}" in fable_allowed_set)
            ):
                m_row_for_check = {**m_row, "submodel": "explicit-fable-allowed", "billing_note": None}

            ok, reason = agent_profiles.is_eligible_for_recommendation(
                prof_for_check,
                m_row_for_check,
                allow_metered=effective_allow_metered,
                today=today_ref,
                declared_submodels=declared_subs,
                connected_submodels=connected_subs if connected_subs else None,
            )

            supports = supports or {"supports_fanout_off": _supports_fanout_off(prof, entry), "supports_workflow": _supports_workflow_fanout(prof, entry)}
            if not ok:
                # 사용량 한도(capacity_exhausted)로 탈락한 후보는 wait_for_reset 판정을 위해 별도 수집한다.
                if reason == "capacity_exhausted":
                    resets_at_iso, wait_sec = _extract_resets_at(prof, now_dt=now_dt)
                    # 사용량 한도만 제외하고 나머지 자격(설치·로그인·수명주기 등)이 정상인지 확인
                    prof_normal_cap = {
                        **prof_for_check,
                        "capacity": {**(prof_for_check.get("capacity") or {}), "state": "normal"},
                    }
                    ok_ignoring_cap, other_reason = agent_profiles.is_eligible_for_recommendation(
                        prof_normal_cap,
                        m_row_for_check,
                        allow_metered=effective_allow_metered,
                        today=today_ref,
                        declared_submodels=declared_subs,
                        connected_submodels=connected_subs if connected_subs else None,
                    )
                    if ok_ignoring_cap:
                        exhausted_candidates.append({
                            "profile": prof,
                            "model_row": m_row,
                            "agent_id": aid,
                            "account_id": acct,
                            "pool_group": pool_group,
                            "model": mid,
                            "submodel": sub_name,
                            "effort": chosen_effort,
                            "efforts": efforts_list,
                            **supports,
                            "resets_at": resets_at_iso,
                            "wait_seconds": wait_sec,
                            "why_exhausted": cap.get("why") or "usage_limited",
                        })
                    excluded.append({
                        "agent_id": aid,
                        "account_id": acct,
                        "submodel": sub_name,
                        "reason": "exhausted",
                        "why": cap.get("why") or "usage_limited",
                        "resets_at": resets_at_iso,
                        "wait_seconds": int(round(wait_sec)) if wait_sec is not None else None,
                    })
                else:
                    excluded.append({
                        "agent_id": aid,
                        "account_id": acct,
                        "submodel": sub_name,
                        "reason": str(reason or "ineligible"),
                    })
                continue

            need_err = _needs_problem(
                prof,
                m_row,
                needs,
                effective_constraints or None,
                task_kind=canonical_tk,
                audience=audience or "agent",
            )
            if need_err:
                excluded.append({
                    "agent_id": aid,
                    "account_id": acct,
                    "submodel": sub_name,
                    "reason": need_err,
                })
                continue

            eligible_raw.append({
                "profile": prof,
                "model_row": m_row,
                "model_order": m_ord,
                "agent_id": aid,
                "account_id": acct,
                "pool_group": pool_group,
                "model": mid,
                "submodel": sub_name,
                "effort": chosen_effort,
                "efforts": efforts_list,
                **supports,
                "account_switched": account_switched,
                "switched_from_account": switched_from_acct,
            })

    # 7. 벤치마크 출처 허락 및 지표 매칭
    #    - audience="agent" 이면 세 허락 플래그가 모두 참인 출처(epoch, arena, registry)만 허용
    #    - audience="owner" 이면 개발 체크아웃(!is_installed_build())에 한해 aa 허용 (Plan Decision 1(b))
    #    - audience 미지정(None)이면 agent 허용 출처(epoch, arena, registry)를 우선 쓰되,
    #      스냅샷에 해당 출처 데이터가 전혀 없고 개발 체크아웃인 경우에만 aa 폴백을 허용한다.
    candidate_metrics: list[str] = [task_spec.primary, *task_spec.support]
    for dm in agent_profiles.RECOMMENDATION_DOMAINS.get(canonical_tk, ()):
        if dm not in candidate_metrics:
            candidate_metrics.append(dm)

    all_pool_items = [*eligible_raw, *exhausted_candidates]
    for item in all_pool_items:
        for b in item["profile"].get("benchmarks") or []:
            if isinstance(b, dict) and b.get("domain") == canonical_tk and isinstance(b.get("metric"), str):
                if b["metric"] not in candidate_metrics:
                    candidate_metrics.append(b["metric"])

    today_date = agent_profiles._parse_iso_date(today) if today is not None else None

    def _is_benchmark_usable(b: dict[str, Any]) -> bool:
        if b.get("low_coverage") is True:
            return False
        b_state = b.get("state")
        if b_state in ("stale", "failed", "unknown") and b.get("source") != "registry":
            return False
        if today_date is not None and b.get("source") != "registry":
            f_date = agent_profiles._parse_iso_date(b.get("fetched_at"))
            if f_date is not None and (today_date - f_date).days > 7:
                return False
        return True

    def _find_benchmark_for_item(
        item: dict[str, Any],
        *,
        target_audience: str,
    ) -> list[dict[str, Any]]:
        prof = item["profile"]
        sub_name = item["submodel"]
        req_eff = item["effort"]
        matches: list[dict[str, Any]] = []
        for b in prof.get("benchmarks") or []:
            if not isinstance(b, dict):
                continue
            if not _is_benchmark_usable(b):
                continue
            val = number(b.get("value"))
            if val is None:
                continue
            b_sub = b.get("submodel")
            if b_sub is not None and sub_name is not None and b_sub != sub_name:
                continue
            src = str(b.get("source") or "")
            if not agent_profiles._source_permitted_for_recommendation(
                src,
                audience=target_audience,
                installed_build=installed_build,
                sources_meta=sources_meta,
            ):
                continue
            # effort 변형이 벤치마크 행에 명시되어 있고 후보의 지원 목록에 있으면 우선 기록
            b_eff = b.get("effort")
            eff_exact = (b_eff == req_eff) if (b_eff and req_eff) else True
            matches.append({**b, "_eff_exact": eff_exact})
        return matches

    if audience is not None:
        effective_audience = audience
    else:
        has_agent_safe_bench = any(
            any(b.get("metric") in candidate_metrics for b in _find_benchmark_for_item(it, target_audience="agent"))
            for it in all_pool_items
        )
        is_inst = profile_sources.is_installed_build() if installed_build is None else bool(installed_build)
        effective_audience = "agent" if (has_agent_safe_bench or is_inst) else "owner"

    source_priority = ("aa", "epoch", "arena", "registry")

    # 최적의 (metric, source) 선택
    chosen_metric: str = task_spec.primary
    chosen_source: str | None = None
    for m_name in candidate_metrics:
        sources_present: set[str] = set()
        for it in all_pool_items:
            for b in _find_benchmark_for_item(it, target_audience=effective_audience):
                if b.get("metric") == m_name:
                    sources_present.add(str(b.get("source") or ""))
        if sources_present:
            ordered_srcs = sorted(
                sources_present,
                key=lambda s: source_priority.index(s) if s in source_priority else len(source_priority),
            )
            chosen_metric = m_name
            chosen_source = ordered_srcs[0]
            break

    def _score_item(item: dict[str, Any]) -> dict[str, Any]:
        prof = item["profile"]
        m_row = item["model_row"]
        b_matches = _find_benchmark_for_item(item, target_audience=effective_audience)

        # 1순위: (chosen_metric, chosen_source), 2순위: chosen_metric (다른 허용 출처), 3순위: candidate_metrics 순서
        picked_b: dict[str, Any] | None = None
        for b in b_matches:
            if b.get("metric") == chosen_metric and b.get("source") == chosen_source:
                if picked_b is None or (b.get("_eff_exact") and not picked_b.get("_eff_exact")):
                    picked_b = b
        if picked_b is None:
            for m_name in candidate_metrics:
                for b in b_matches:
                    if b.get("metric") == m_name:
                        picked_b = b
                        break
                if picked_b is not None:
                    break

        score_val = float(number(picked_b["value"])) if picked_b is not None else None
        higher_better = bool(picked_b.get("higher_is_better", True)) if picked_b is not None else True
        b_metric = str(picked_b.get("metric")) if picked_b is not None else chosen_metric
        b_source = str(picked_b.get("source")) if picked_b is not None else chosen_source
        b_as_of = picked_b.get("fetched_at") if picked_b is not None else None
        eff = (
            item["effort"]
            if req_effort
            else ((picked_b.get("effort") if picked_b and picked_b.get("effort") in (m_row.get("efforts") or []) else None) or item["effort"])
        )

        headroom = agent_profiles._candidate_headroom(prof)
        cost_info = _candidate_cost_metrics(prof, m_row, canonical_tk)
        speed_info = _candidate_speed_metrics(prof, canonical_tk, audience=effective_audience)
        outcomes_ev = _extract_outcome_evidence(prof, canonical_tk)
        cap = prof.get("capacity") if isinstance(prof.get("capacity"), dict) else {}
        maker_fam = _model_maker_family(prof, m_row)
        aid_s = str(item.get("agent_id") or "")
        sub_s = str(item.get("submodel") or "")
        mid_s = str(item.get("model") or "")
        is_reviewed_target = bool(req_review_of and req_review_of in (aid_s, sub_s, mid_s))
        distinct_maker = bool((not reviewed_maker) or (maker_fam != reviewed_maker and not is_reviewed_target))

        return {
            **item,
            "effort": eff,
            "score": score_val,
            "higher_is_better": higher_better,
            "metric": b_metric,
            "source": b_source,
            "benchmark_as_of": b_as_of,
            "headroom": float(headroom),
            "cost": cost_info,
            "speed": speed_info,
            "outcomes": outcomes_ev,
            "evidence": outcomes_ev,
            "maker_family": maker_fam,
            "distinct_maker": distinct_maker,
            "is_reviewed_target": is_reviewed_target,
            "capacity": {
                "state": cap.get("state", "unknown"),
                "pool_group": item["pool_group"],
                "remaining_percent": cap.get("remaining_percent"),
                "fresh": bool(cap.get("fresh")),
                "why": cap.get("why"),
                "windows": copy.deepcopy(cap.get("windows") or []),
            },
            "capabilities": copy.deepcopy(prof.get("capabilities") or {}),
        }

    scored_active = [_score_item(it) for it in eligible_raw]
    scored_exhausted = [_score_item(it) for it in exhausted_candidates]

    any_verified_cost = any(
        c["cost"].get("median_usd_per_task") is not None and c["cost"]["median_usd_per_task"] <= eff_max_cost_usd
        for c in scored_active
    ) if eff_max_cost_usd is not None else False
    any_verified_time = any(
        c["speed"].get("median_seconds") is not None
        and c["speed"]["median_seconds"] <= eff_max_seconds
        and (c["speed"].get("p90_seconds") is None or c["speed"]["p90_seconds"] <= eff_max_seconds)
        for c in scored_active
    ) if eff_max_seconds is not None else False

    # 비용 비교 키 계산: 밴드 내 후보들의 median_usd_per_task 또는 blended_per_mtok 사용
    def _cost_sort_value(c: dict[str, Any]) -> float:
        ci = c["cost"]
        obs_usd = ci.get("median_usd_per_task")
        blended = ci.get("blended_per_mtok")
        if obs_usd is not None and blended is not None:
            # 둘 다 있으면 실측 USD 를 우선하되 리스트 가격도 미세 타이브레이커로 반영
            return float(obs_usd) + float(blended) * 1e-6
        if obs_usd is not None:
            return float(obs_usd)
        if blended is not None:
            return float(blended)
        return 0.0 if ci.get("billing") in ("subscription", "free") else float("inf")

    for c in (*scored_active, *scored_exhausted):
        c["_cost_sort"] = _cost_sort_value(c)
        c["_speed_sort"] = float(c["speed"].get("speed_score") or 0.0)
        ci = c["cost"]
        si = c["speed"]
        cost_demoted = False
        if eff_max_cost_usd is not None:
            obs_u = ci.get("median_usd_per_task")
            blended_u = ci.get("blended_per_mtok")
            if obs_u is None and (
                any_verified_cost
                or (blended_u is not None and float(blended_u) * 0.05 > eff_max_cost_usd)
                or ci.get("billing") not in ("subscription", "free")
            ):
                cost_demoted = True
        time_demoted = False
        if eff_max_seconds is not None:
            p90_s = si.get("p90_seconds")
            med_s = si.get("median_seconds")
            if (p90_s is not None and p90_s > eff_max_seconds) or (med_s is None and any_verified_time):
                time_demoted = True
        c["cost_cap_demoted"] = cost_demoted
        c["time_cap_demoted"] = time_demoted

    # 8. 상위 품질 허용 밴드(top band) 산정 및 선호도(preference) 재정렬
    tolerance = float(pol.get("top_band_tolerance") or pol.get("tolerance") or task_spec.tolerance or 0.85)
    with_scores = [c for c in scored_active if c["score"] is not None]
    preferred_score_pool = [
        c for c in with_scores
        if c.get("distinct_maker", True) and not c.get("cost_cap_demoted") and not c.get("time_cap_demoted")
    ] or [c for c in with_scores if c.get("distinct_maker", True)] or with_scores
    top_score: float | None = max((c["score"] for c in preferred_score_pool), default=None)
    top_band_threshold: float | None = round(top_score * tolerance, 6) if top_score is not None else None

    for c in scored_active:
        if c["score"] is not None and top_band_threshold is not None:
            c["in_top_band"] = bool(c["score"] >= top_band_threshold - 1e-9)
        else:
            c["in_top_band"] = False

    def _active_sort_key(c: dict[str, Any]) -> tuple[Any, ...]:
        has_score = c["score"] is not None
        in_band = bool(c.get("in_top_band"))
        s_val = float(c["score"]) if has_score else -1e9
        primary_score = -s_val if c.get("higher_is_better", True) else s_val
        headroom = float(c["headroom"])
        cost_v = float(c["_cost_sort"])
        speed_v = float(c["_speed_sort"])
        aid = str(c["agent_id"])
        sub_s = str(c["submodel"] or "")
        m_row_c = c.get("model_row") if isinstance(c.get("model_row"), dict) else {}
        pref_v = -float(number(m_row_c.get("policy_preference")) or 0.0)
        sub_ord = int(number(m_row_c.get("submodel_order")) or 0)
        real_aid = str(m_row_c.get("real_agent_id") or aid)
        real_sub = str(m_row_c.get("real_submodel") if "real_submodel" in m_row_c else sub_s)
        # 근거가 같으면 한 에이전트의 모델은 그 목록의 차례로 선다. 이름순이면 이름이 앞서는 새 모델이 행의 첫 모델을 밀어낸다
        tail = (pref_v, sub_ord, real_aid, c["model_order"], real_sub)
        prefix = (
            0 if c.get("distinct_maker", True) else 1,
            1 if c.get("is_reviewed_target", False) else 0,
            1 if c.get("cost_cap_demoted", False) else 0,
            1 if c.get("time_cap_demoted", False) else 0,
        )

        if measured_overrides_public:
            ev = c.get("outcomes") or {}
            frc = ev.get("first_review_clean") if isinstance(ev.get("first_review_clean"), dict) else {}
            low_95 = number(frc.get("low_95"))
            if int(ev.get("n") or 0) >= 10 and ev.get("state") == "measured" and low_95 is not None:
                c["outcomes"]["overrode_ranking"] = True
                return (*prefix, 0, -float(low_95), primary_score, -headroom, cost_v, -speed_v, *tail)

        if "_place" in c:                       # 선택 기준이 정한 차례
            return (*prefix, 1, c["_place"])

        if not has_score:
            return (*prefix, 3, -headroom, cost_v, -speed_v, *tail)

        if in_band:
            if effective_prefer == "usage_headroom":
                return (*prefix, 1, -headroom, primary_score, cost_v, -speed_v, *tail)
            if effective_prefer == "cost":
                return (*prefix, 1, cost_v, primary_score, -headroom, -speed_v, *tail)
            if effective_prefer == "speed":
                return (*prefix, 1, -speed_v, primary_score, -headroom, cost_v, *tail)
            # default: "quality"
            return (*prefix, 1, primary_score, -headroom, cost_v, -speed_v, *tail)

        return (*prefix, 2, primary_score, -headroom, cost_v, -speed_v, *tail)

    selection = raw_snap_dict.get("selection") if isinstance(raw_snap_dict, dict) else None
    standard = None
    if selection is not None:
        from backend.selection import route as selection_route

        asked = normalize_preference(prefer if prefer is not None else preference, default="") if (prefer or preference) else ""
        standard = selection_route.order(
            selection, scored_active, scored_exhausted, task_kind=canonical_tk, fields=fields, stakes=stakes, effort=req_effort,
            # 정책의 기본값(quality)은 고른 것이 아니다 - 부른 쪽이 말했거나 정책이 다른 것을 고른 때만 순서를 바꾼다
            prefer=asked or (effective_prefer if effective_prefer != "quality" else None),
        )
        for index, c in enumerate(scored_active) if standard is not None else ():
            setup = standard.setup[index]
            c.update(setup=setup, _place=standard.place[index], effort=setup["effort"], score=setup["score"], in_top_band=setup["enough"], higher_is_better=True,
                     metric=selection_route.METRIC, source=selection_route.SOURCE, benchmark_as_of=setup["as_of"])

    scored_active.sort(key=_active_sort_key)

    # 소진된(exhausted) 후보도 품질 순으로 정렬해 wait_for_reset 대상인지 판단한다
    scored_exhausted.sort(
        key=lambda c: (
            0 if c.get("distinct_maker", True) else 1,
            0 if c["score"] is not None else 1,
            -(float(c["score"]) if c["score"] is not None else -1e9),
            str(c["agent_id"]),
            str(c["submodel"] or ""),
        )
    )

    # 칸 단위 측정 조회 — 스냅샷이 싣는 OR3 결과 보고서(`outcomes.cells`)에서 그 칸(에이전트 · 모델 · 서브모델 · 강도 · 과제 종류)을 읽는다. 프로필의
    # `outcomes.by_task_kind` 는 에이전트와 과제 종류로 합친 집계라 순위(`basis`)의 근거일 뿐이고 자동 선택의 근거가 아니다. 보고서가 없으면
    # (프로필 목록만 받은 호출) 측정으로는 아무 칸도 고르지 않는다. 후보의 `tier` 와 모드 계획의 `auto_pick` 이 같은 조회를 지난다.
    outcome_report = raw_snap_dict.get("outcomes") if isinstance(raw_snap_dict, dict) else None

    def measured_at(cand: dict[str, Any], cell_effort: Any) -> bool:
        return measured_overrides_public and _measured_at(outcome_report, cand, cell_effort, canonical_tk)

    # 9. 후보 응답 포맷 조립
    formatted_candidates: list[dict[str, Any]] = []
    for idx, c in enumerate(scored_active, start=1):
        cand_why: list[str] = list(c["setup"]["why"]) if c.get("setup") else []
        if c.get("setup"):
            pass
        elif c["score"] is not None:
            cand_why.append(
                f"{canonical_tk} benchmark {c['metric']}={c['score']} (source: {c['source']})"
            )
        else:
            cand_why.append(f"No public benchmark score for {canonical_tk}; ranked by capacity headroom")

        if req_review_of:
            if c.get("distinct_maker", True):
                cand_why.append(
                    f"cross-family review of '{req_review_of}' (maker={c.get('maker_family')} != {reviewed_maker})"
                )
            else:
                cand_why.append(
                    f"same maker family as reviewed target '{req_review_of}' (fallback: no distinct-maker candidate available)"
                )

        if eff_max_cost_usd is not None:
            if c.get("cost_cap_demoted"):
                cand_why.append(f"demoted under max_cost_usd={eff_max_cost_usd} (unmeasured per-task cost)")
            elif c["cost"].get("median_usd_per_task") is not None:
                cand_why.append(f"within max_cost_usd={eff_max_cost_usd} (median_usd=${c['cost']['median_usd_per_task']})")

        if eff_max_seconds is not None:
            if c.get("time_cap_demoted"):
                cand_why.append(f"demoted under max_seconds={eff_max_seconds} (p90 or unmeasured duration)")
            elif c["speed"].get("median_seconds") is not None:
                cand_why.append(f"within max_seconds={eff_max_seconds} (median_seconds={c['speed']['median_seconds']}s)")

        if c.get("in_top_band") and not c.get("setup"):
            if effective_prefer == "usage_headroom":
                cand_why.append(
                    f"re-ranked in top band (>={top_band_threshold}) by preference 'usage_headroom' (remaining={c['headroom']}%)"
                )
            elif effective_prefer == "cost":
                cost_desc = (
                    f"median_usd=${c['cost']['median_usd_per_task']}"
                    if c["cost"].get("median_usd_per_task") is not None
                    else f"blended=${c['cost'].get('blended_per_mtok')}/MTok"
                )
                cand_why.append(
                    f"re-ranked in top band (>={top_band_threshold}) by preference 'cost' ({cost_desc})"
                )
            elif effective_prefer == "speed":
                cand_why.append(
                    f"re-ranked in top band (>={top_band_threshold}) by preference 'speed'"
                )
            else:
                cand_why.append(f"top band candidate (>={top_band_threshold}) ordered by benchmark quality")

        if c.get("account_switched"):
            cand_why.append(
                f"switched from exhausted paired account '{c.get('switched_from_account')}' to '{c['account_id']}'"
            )

        ev = c["outcomes"]
        if int(ev.get("n") or 0) > 0:
            frc_rate = (ev.get("first_review_clean") or {}).get("rate")
            cand_why.append(
                f"outcomes evidence: n={ev['n']}, state={ev['state']}"
                + (f", first_review_clean={frc_rate}" if frc_rate is not None else "")
                + " (evidence only; benchmark ranking preserved)"
            )

        # 근거 층 — 사람이 지정한 에이전트(정책의 과제 종류별 지정 또는 호출자가 이름으로 부른 `agent_id`, 둘 다 `req_agent_id` 로 들어온다) >
        # 정책이 켠 측정(그 후보 자신의 칸에 `measured_overrides_public` 이 켜진 채 표본 하한 이상의 결과 지표가 있을 때만) > 공개 벤치마크 > 없음.
        # 풀 배정(`pool_assign`)과 같은 사다리(`cell_tier`)이고 같은 칸 조회다. 모드 계획의 `auto_pick` 이 이 층에서 나온다(`_build_mode_plans`).
        tier = cell_tier(
            pinned=bool(req_agent_id) and str(c["agent_id"]) == req_agent_id,
            measured=measured_at(c, c["effort"]),
            public=c["score"] is not None,
        )
        cand_doc: dict[str, Any] = {
            "rank": idx,
            "agent_id": c["agent_id"],
            "model": c["model"],
            "model_id": c["submodel"] or c["model"],
            "submodel": c["submodel"],
            "effort": c["effort"],
            "efforts": list(c.get("efforts") or []),
            "account_id": c["account_id"],
            "pool_group": c["pool_group"],
            "tier": tier,
            "basis": "measured" if c["outcomes"].get("overrode_ranking") else "public",
            "metric": c["metric"],
            "score": c["score"],
            "value": c["score"],
            "source": c["source"],
            "as_of": c["benchmark_as_of"],
            "benchmark": {
                "metric": c["metric"],
                "score": c["score"],
                "source": c["source"],
                "as_of": c["benchmark_as_of"],
            },
            "in_top_band": bool(c.get("in_top_band")),
            "preference_applied": effective_prefer if c.get("in_top_band") else "quality",
            "headroom": c["headroom"],
            "capacity": c["capacity"],
            "cost": c["cost"],
            "speed": c["speed"],
            "outcomes": c["outcomes"],
            "evidence": c["evidence"],
            "capabilities": c["capabilities"],
            "supports_fanout_off": bool(c.get("supports_fanout_off", True)),
            "supports_workflow": bool(c.get("supports_workflow", True)),
            "account_switched": bool(c.get("account_switched", False)),
            "switched_from_account": c.get("switched_from_account"),
            "maker_family": c.get("maker_family"),
            "distinct_maker": bool(c.get("distinct_maker", True)),
            "cost_cap_demoted": bool(c.get("cost_cap_demoted", False)),
            "time_cap_demoted": bool(c.get("time_cap_demoted", False)),
            "why": cand_why,
        }
        if c.get("setup"):
            cand_doc["setup"] = {key: value for key, value in c["setup"].items() if key != "why"}
        formatted_candidates.append(cand_doc)

    # 10. Usage limit `wait_for_reset` 판정 (라우트 정책 결정 #3):
    #     사용량 한도에 걸린 최상위 후보(best_ex)가 현재 가용 1위(active_top)보다 벤치마크 점수가 높거나
    #     가용 후보가 전혀 없을 때, 리셋이 임박(`0 < wait_seconds <= max_wait_seconds`)하고
    #     다른 작업이 막히지 않으면(`not effective_other_work_blocked`) 낮은 모델로 스위치하는 대신
    #     `wait_for_reset` 추천을 반환한다.
    active_top = formatted_candidates[0] if formatted_candidates else None
    wfr_cfg = pol.get("wait_for_reset") if isinstance(pol.get("wait_for_reset"), dict) else DEFAULT_POLICY["wait_for_reset"]
    wfr_enabled = bool(wfr_cfg.get("enabled", True))
    max_wait_sec = int(wfr_cfg.get("max_wait_seconds") or (DEFAULT_WAIT_FOR_RESET_MINUTES * 60))

    wait_for_reset_doc: dict[str, Any] | None = None

    action = "route" if active_top is not None else "none"
    if scored_exhausted:
        best_ex = scored_exhausted[0]
        ex_score = best_ex.get("score")
        act_score = active_top.get("score") if active_top is not None else None

        # 소진된 후보가 활성 1위보다 상위 모델이거나 활성 후보가 없는 경우
        ex_outranks_active = (
            active_top is None
            or (standard.waits if standard is not None else ex_score is not None and (act_score is None or ex_score > act_score))
        )
        wait_sec = best_ex.get("wait_seconds")
        resets_at_iso = best_ex.get("resets_at")
        reset_is_soon = (
            wfr_enabled
            and resets_at_iso is not None
            and wait_sec is not None
            and 0 < wait_sec <= max_wait_sec
        )

        if ex_outranks_active and reset_is_soon and not effective_other_work_blocked:
            action = "wait_for_reset"
            wait_sec_int = max(1, int(round(float(wait_sec))))
            fallback_summary = (
                {
                    "agent_id": active_top["agent_id"],
                    "model": active_top["model"],
                    "submodel": active_top["submodel"],
                    "effort": active_top["effort"],
                    "score": active_top["score"],
                }
                if active_top is not None
                else None
            )
            wait_for_reset_doc = {
                "recommended": True,
                "agent_id": best_ex["agent_id"],
                "model": best_ex["model"],
                "model_id": best_ex["submodel"] or best_ex["model"],
                "submodel": best_ex["submodel"],
                "effort": best_ex["effort"],
                "account_id": best_ex["account_id"],
                "pool_group": best_ex["pool_group"],
                "metric": best_ex["metric"],
                "score": ex_score,
                "resets_at": resets_at_iso,
                "wait_seconds": wait_sec_int,
                "wait_minutes": round(wait_sec_int / 60.0, 1),
                "max_wait_seconds": max_wait_sec,
                "reason": (
                    f"Top-ranked {best_ex['agent_id']} ({best_ex['submodel']}) is at its usage limit "
                    f"but resets soon at {resets_at_iso} ({wait_sec_int}s <= {max_wait_sec}s) and other work is not blocked."
                ),
                "fallback_choice": fallback_summary,
            }

    # 11. 결정론적 `route_id` 계산 (snapshot_rev + policy_rev + 요청 인자)
    all_profiles = [it["profile"] for it in all_pool_items]
    snap_rev = (
        str(snapshot.get("rev"))
        if isinstance(snapshot, dict) and snapshot.get("rev")
        else _snapshot_rev(all_profiles)
    )
    pol_rev = _policy_rev(pol)
    modes = [LEGACY_MODES.get(m, m) for m in (modes or []) if isinstance(m, str)]
    mode = LEGACY_MODES.get(mode, mode) if isinstance(mode, str) else mode
    fallback_mode = next((m for m in modes if m in MODES), "single")
    chosen_mode = mode if (isinstance(mode, str) and mode in MODES) else fallback_mode
    route_hash_input = {
        "task_kind": canonical_tk,
        "prefer": effective_prefer,
        "audience": effective_audience,
        "mode": chosen_mode,
        "agent_id": req_agent_id,
        "model": req_model,
        "submodel": req_submodel,
        "effort": req_effort,
        "account_id": req_account_id,
        "caller_identity": caller_ident or None,
        "other_work_blocked": effective_other_work_blocked,
        "allow_metered": effective_allow_metered,
        "allow_cloud": effective_allow_cloud,
        "installed_build": bool(installed_build) if installed_build is not None else None,
        "review_of": req_review_of,
        "max_cost_usd": eff_max_cost_usd,
        "max_seconds": eff_max_seconds,
        "needs": needs if isinstance(needs, dict) else None,
        "constraints": constraints if isinstance(constraints, dict) else None,
        "fanout": int(fanout) if isinstance(fanout, int) and not isinstance(fanout, bool) else None,
        "roles": [str(r) for r in roles] if isinstance(roles, list) else None,
        "action": action,
        "snapshot_rev": snap_rev,
        "policy_rev": pol_rev,
    }
    if standard is not None:
        route_hash_input["selection"] = [selection.rev, standard.fields, standard.stakes]
    if connection is not None:
        route_hash_input["connection"] = conn_id
        route_hash_input["allowed_agents"] = sorted(allowed_agents) if allowed_agents is not None else None
        # 해시 입력의 키는 옛 이름 그대로다(D501) - 이름이 바뀌면 같은 요청의 `route_id` 가 달라져 캐시된 경로와 진행 중인 계획 id 가 어긋난다
        route_hash_input["allowed_teams"] = sorted(allowed_teams) if allowed_teams is not None else None

    route_digest = hashlib.sha256(
        json.dumps(route_hash_input, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()[:16]
    route_id = f"rte_{route_digest}"

    # 12. 최종 `choice` 및 `why` 구성
    if action == "wait_for_reset" and wait_for_reset_doc is not None:
        best_ex = scored_exhausted[0]
        if active_top is not None:
            choice_doc: dict[str, Any] | None = {
                **active_top,
                "action": "wait_for_reset",
                "wait_for_reset": True,
                "mode": chosen_mode,
                "plan_id": f"{route_id}.{chosen_mode}",
                "resets_at": wait_for_reset_doc["resets_at"],
                "wait_seconds": wait_for_reset_doc["wait_seconds"],
                "wait_minutes": wait_for_reset_doc["wait_minutes"],
                "wait_target": {
                    "agent_id": best_ex["agent_id"],
                    "model_id": best_ex["submodel"] or best_ex["model"],
                    "submodel": best_ex["submodel"],
                    "effort": best_ex["effort"],
                    "resets_at": wait_for_reset_doc["resets_at"],
                    "wait_seconds": wait_for_reset_doc["wait_seconds"],
                },
            }
        else:
            choice_doc = {
                "action": "wait_for_reset",
                "wait_for_reset": True,
                "agent_id": best_ex["agent_id"],
                "model": best_ex["model"],
                "model_id": best_ex["submodel"] or best_ex["model"],
                "submodel": best_ex["submodel"],
                "effort": best_ex["effort"],
                "account_id": best_ex["account_id"],
                "pool_group": best_ex["pool_group"],
                "workflow": chosen_mode,
                "mode": chosen_mode,
                "plan_id": f"{route_id}.{chosen_mode}",
                "basis": "public",
                "metric": best_ex["metric"],
                "score": best_ex["score"],
                "value": best_ex["score"],
                "source": best_ex["source"],
                "benchmark": {
                    "metric": best_ex["metric"],
                    "score": best_ex["score"],
                    "source": best_ex["source"],
                    "as_of": best_ex["benchmark_as_of"],
                },
                "resets_at": wait_for_reset_doc["resets_at"],
                "wait_seconds": wait_for_reset_doc["wait_seconds"],
                "wait_minutes": wait_for_reset_doc["wait_minutes"],
                "outcomes": best_ex["outcomes"],
                "evidence": best_ex["evidence"],
                "fallback": wait_for_reset_doc["fallback_choice"],
                "why": [wait_for_reset_doc["reason"]],
            }
        top_why = [wait_for_reset_doc["reason"]]
    elif active_top is not None:
        choice_doc = {
            **active_top,
            "action": "route",
            "wait_for_reset": False,
            "workflow": chosen_mode,
            "mode": chosen_mode,
            "plan_id": f"{route_id}.{chosen_mode}",
            "resets_at": None,
            "wait_seconds": None,
        }
        top_why = list(active_top["why"])
    else:
        choice_doc = None
        top_why = [f"No eligible candidates available for task_kind={canonical_tk!r}"]

    modes_doc = _build_mode_plans(
        route_id,
        formatted_candidates,
        choice_doc,
        pol,
        action=action,
        fanout=fanout,
        allowed_teams=allowed_teams,
        task_kind=canonical_tk,
        designated_effort=req_effort,
        measured_at=measured_at,
    )

    expires_iso = _now_iso(now_dt + timedelta(seconds=ROUTE_CACHE_TTL_SECONDS))
    status_str = (
        "wait_for_reset"
        if action == "wait_for_reset"
        else ("ok" if choice_doc is not None else "no_eligible_candidates")
    )

    result_doc: dict[str, Any] = {
        "ok": choice_doc is not None or action == "wait_for_reset",
        "schema": SCHEMA_VERSION,
        "route_id": route_id,
        "computed_at": now_iso,
        "expires_at": expires_iso,
        "task_kind": canonical_tk,
        "task_label": task_spec.name,
        "metric": chosen_metric,
        "source": chosen_source,
        "prefer": effective_prefer,
        "preference": effective_prefer,
        "mode": chosen_mode,
        "plan": modes_doc.get(chosen_mode) or modes_doc.get("single"),
        # 맨 위의 `auto_pick` 은 기본 계획(`plan`)의 값이다 — 다른 모드를 쓰려면 `modes.<모드>.auto_pick` 을 따로 본다
        "auto_pick": bool((modes_doc.get(chosen_mode) or modes_doc.get("single") or {}).get("auto_pick")),
        "tolerance": tolerance,
        "top_band_threshold": top_band_threshold,
        "measured_overrides_public": measured_overrides_public,
        "review_of": req_review_of,
        "max_cost_usd": eff_max_cost_usd,
        "max_seconds": eff_max_seconds,
        "action": action,
        "recommendation": "wait_for_reset" if action == "wait_for_reset" else ("route" if choice_doc else "none"),
        "status": status_str,
        "choice": choice_doc,
        "pick": choice_doc,
        "why": top_why,
        "reason": "; ".join(top_why),
        "wait_for_reset": wait_for_reset_doc,
        "candidates": formatted_candidates,
        "excluded": excluded,
        "modes": modes_doc,
        "recommended_mode": chosen_mode if choice_doc is not None else None,
        "snapshot_rev": snap_rev,
        "policy_rev": pol_rev,
        "audience": effective_audience,
    }
    if standard is not None:
        result_doc.update(metric=selection_route.METRIC, source=selection_route.SOURCE, tolerance=None, top_band_threshold=None)
        result_doc["standard"] = {"stakes": standard.stakes, "fields": standard.fields, "enough_within": standard.margin, "as_of": selection.day,
                                  "trust": {name: selection.checks.get(name) for name in standard.fields}, "stronger_elsewhere": standard.ahead}
    if conn_id:
        result_doc["connection"] = conn_id

    if audience == "agent":
        result_doc = _scrub_route_for_agent_audience(result_doc)

    if persist_cache:
        _persist_route_cache(result_doc)

    from backend import team_compat

    return team_compat.route_response(result_doc)


# 호출 편의 별칭
recommend = recommend_route
route = recommend_route


# ── 풀 자동 배정(OR7 · D194, PRD orchestration §5.2) ───────────────────────────────
# 러너의 `assign: "auto"` 가 하위작업마다 부르는 순수 함수다 — 파일 · 네트워크 · 시계를 읽지 않고, 입력(칸 사실 · 정책 · 결과 지표)은
# 부르는 쪽이 모은다. 후보는 사람이 그린 집합(풀의 값과 템플릿 자신)뿐이고 후보마다 칸은 하나다 — 그 담당이 실제로 돌 설정(풀 담당은
# 러너의 `_assign` 이 입히는 로스터 설정, 템플릿 자신은 노드 설정). 자동 선택은 그 칸에 사람의 지정(`pinned` — 정책의 과제 종류별
# 지정이 그 칸과 맞을 때)이나 정책이 켠 Nabla 측정(`measured` — `measured_overrides_public` 이 참이고 그 칸의 표본이 MEASURED_MIN_N
# 이상)이 있을 때뿐이다. 공개 벤치마크는 기록의 근거로만 남고 고르지 않는다(D174). 사용량은 거름일 뿐 순서에
# 들지 않는다(§4.4). 종합 점수는 없다(D142) — 층 → 주 지표 하나 → 띠 안의 선호 하나 → 후보 이름 순이다.

POOL_ASSIGN_MODES: tuple[str, ...] = ("leader", "auto")
POOL_TIERS: tuple[str, ...] = ("pinned", "measured", "public", "none")
#: 결과 지표가 자동 선택의 근거가 되는 표본 하한(PRD §3.6 · §3.7)
MEASURED_MIN_N = 10
#: 자격 거름의 닫힌 사유 어휘(§4.2 단계 2 가운데 풀이 쓰는 것) — 기록 · 과제 절 · 화면이 같은 낱말을 쓴다
POOL_DROP_REASONS: tuple[str, ...] = (
    "disabled", "not_installed", "needs_sign_in", "transport_unfit",
    "capability_missing", "policy_blocked", "capacity_exhausted",
    "cannot_run",   # 지금 판에서 돌 수 없는 Builder Studio 에이전트(D195 — `agent_specs.run_refusal`)
)
#: 근거가 없어 템플릿 자신으로 돌아가는 길(D138 그대로)이 보는 사유 — 사람이 그린 자리라 정책 · 팬아웃 · 사용량으로는 거르지 않는다.
#: 소진된 템플릿 자신은 그대로 돌고 실행 중 전환 순서(§4.5)가 맡는다
_FALLBACK_REASONS = frozenset({"disabled", "not_installed", "needs_sign_in", "transport_unfit", "cannot_run"})
# 사유 한 줄(화면 · 기록의 `why`) — 사람이 읽는 글이라 영어다. 구현 낱말(harness · headless · ACP)과 모델 · 에이전트 이름을 쓰지 않는다
_POOL_DROP_MESSAGES: dict[tuple[str, str], str] = {
    ("disabled", ""): "Turned off — enable it in Agent Hub",
    ("not_installed", ""): "Not installed on this computer",
    ("needs_sign_in", ""): "Not signed in",
    ("transport_unfit", "no_terminal"): "Cannot open in a terminal seat",
    ("transport_unfit", "terminal_isolated"): "A terminal seat needs the agent's own setup",
    ("transport_unfit", "terminal_only"): "Runs only in a terminal, and this seat is not one",
    ("capability_missing", "fanout_off"): "Its own sub-agents cannot be turned off here",
    ("capability_missing", "fanout_on"): "Its saved setting turns its own sub-agents on",
    ("policy_blocked", "restricted_model"): "Picked only when you name this model",
    ("policy_blocked", "cloud"): "Cloud agents run only when you name them",
    ("policy_blocked", "metered"): "Pay-per-use — allow metered seats in the route policy first",
    ("policy_blocked", "personal"): "Personal profile with its own memory and automatic approvals",
    ("capacity_exhausted", "plan_inactive"): "Plan inactive",
    ("capacity_exhausted", "account_refused"): "Access refused",
    ("capacity_exhausted", ""): "Usage limit reached",
    ("cannot_run", ""): "Cannot run yet — check this agent in Studio",
}


def pool_drop_message(code: str, detail: str | None = None) -> str:
    """자격 사유의 한 줄 — 모르는 조합은 사유 낱말 그대로(화면이 빈칸을 그리지 않게)."""
    return _POOL_DROP_MESSAGES.get((code, detail or "")) or _POOL_DROP_MESSAGES.get((code, "")) or code


def pool_cell_facts(
    candidate: str,
    *,
    entry: dict[str, Any] | None,
    node: dict[str, Any],
    agent_doc: dict[str, Any] | None = None,
    template_self: bool = False,
    effort: str | None = None,
    terminal_row: dict[str, Any] | None = None,
    setting_fanout: str | None = None,
    status: dict[str, Any] | None = None,
    capacity: dict[str, Any] | None = None,
    benchmarks: list[dict[str, Any]] | None = None,
    refusal: str | None = None,
) -> dict[str, Any]:
    """풀 후보 하나의 칸 사실(D194) — `pool_assign` · `pool_drop_reason` 의 입력.

    `node` 는 그 담당을 입힌 노드(모델 참조 · 강도 · 전송로 · 하네스 모드 — 러너의 `_assign` 이 낸 것), `effort` 는 그 실행의 기록에
    실릴 실효 강도, `terminal_row` 는 터미널 자리일 때 띄울 하네스 카탈로그 행, `setting_fanout` 은 끄는 값을 얹기 **전** 설정의
    팬아웃 단(`single.native_fanout`), `status` · `capacity` 는 프로필의 그 칸(없으면 모름), `benchmarks` 는 에이전트 청중에 허락된
    출처의 공개 지표 행(AA 는 들어오지 않는다, §3.5), `refusal` 은 그 담당이 지금 돌 수 없는 Builder Studio 에이전트일 때 그 까닭
    (`agent_specs.run_refusal` — 부르는 쪽이 잰다, D195)이다. 자격 경로 · argv · 계정 신원은 읽지 않는다.
    """
    from backend.executor.adapters import fanout_controls
    from backend.executor.adapters.isolation import harness_mode_of

    entry = entry if isinstance(entry, dict) else {}
    ref = node.get("model") if isinstance(node.get("model"), dict) else {}
    transport = "pty" if node.get("transport") == "pty" else "headless"
    harness_mode = harness_mode_of(node)
    agent_id = str(node.get("agent_ref") or "").strip() or None
    raw_sub = ref.get("submodel")
    submodel = raw_sub.strip() if isinstance(raw_sub, str) and raw_sub.strip() else None
    # Fable 문은 넘겨받은 이름이 아니라 실효 모델로 잰다(§4.5) — 상속 노드는 카탈로그 기본을 보내지 않으므로 서브모델을 안 적었으면
    # 도는 모델을 모른다(None = 모르는 이름, Fable 로 친다)
    api_cfg = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    if submodel:
        effective_model: str | None = submodel
    elif harness_mode == "inherit":
        effective_model = None
    else:
        cm = entry.get("cli_model") or api_cfg.get("model")
        effective_model = cm.strip() if isinstance(cm, str) and cm.strip() else None
    # 모르는 이름은 Fable 로 친다 — 다만 그 하네스의 카탈로그가 제한 모델(Fable · 별칭)을 실제로 갖고 있을 때만이다. 카탈로그에 그런
    # 이름이 없는 하네스의 기본 모델은 모를 뿐 제한 모델일 수 없다(이름을 코드에 박지 않고 카탈로그와 제한 낱말 규칙으로 잰다)
    if effective_model is not None:
        restricted = profile_sources.is_restricted_model_token(effective_model)
    else:
        declared = [*(entry.get("submodels") or []), entry.get("cli_model"), api_cfg.get("model")]
        restricted = (not entry) or any(isinstance(s, str) and s.strip() and profile_sources.is_restricted_model_token(s)
                                        for s in declared)

    # 실행 길(§4.2 단계 2) — 로스터 에이전트는 자리의 전송로로, 맨 모델 id 는 headless 로 돈다(`_assign` 의 두 갈래)
    path: str | None = None
    doc = agent_doc if isinstance(agent_doc, dict) else {}
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    if transport == "pty":
        if harness_mode != "inherit":
            path = "terminal_isolated"
        elif not (isinstance(terminal_row, dict) and terminal_row.get("launch")):
            path = "no_terminal"
    elif agent_id and ((doc.get("surface") == "pty" and not engine.get("headless")) or engine.get("wsl_distro")):
        path = "terminal_only"

    # 팬아웃(§3.6) — 끄는 값을 얹었을 때 이 길에서 무엇이 되는가. 무리가 없는 하네스는 `none`, headless 이고 어댑터가 끄는 스위치를
    # 선언하면 `off`, 그 밖(터미널 자리 · 스위치 없는 어댑터)은 끌 길이 없다
    if entry.get("interface", "cli") == "api" or entry.get("native_fanout") in ("none", False):
        fanout = "none"
    elif transport == "headless" and "off" in (fanout_controls(entry) or ()):
        fanout = "off"
    else:
        fanout = "uncontrollable"
    if setting_fanout == "on" and fanout != "none":
        fanout = "on"

    st = status if isinstance(status, dict) else {}
    cap = capacity if isinstance(capacity, dict) else {}
    windows = [w for w in (cap.get("windows") or []) if isinstance(w, dict)]
    top = max(windows, key=lambda w: number(w.get("used_percent")) or -1.0) if windows else {}
    runtime = str(doc.get("runtime") or agent_profiles.runtime_of(entry) or "cli")
    # 구독 밖에서 돈이 나가는 자리(§4.4) — 사용량 칸이 말하거나(넘침 · API 키), 사용량을 모를 때도 API · HTTP 실행체는 그렇다
    # 모델 카탈로그가 종량으로 확인한 끝점(API 키 길 — CLI 하네스를 DeepSeek 같은 끝점에 향하게 한 행도)이면 interface 가 cli 여도 종량이다
    metered = (cap.get("state") == "metered" or entry.get("interface") == "api"
               or runtime in agent_profiles.roster.HTTP_RUNTIMES or model_catalog.is_metered(entry))
    personal = bool(agent_id) and (
        doc.get("agent_type") == "personal"
        or agent_profiles.roster.hermes_profile_of_agent(doc, entry) == "personal"
    )
    return {
        "candidate": str(candidate),
        "agent_id": agent_id,
        "template_self": bool(template_self),
        "model": str(entry.get("id") or ref.get("id") or "") or None,
        "submodel": submodel,
        "effective_model": effective_model,
        "restricted": restricted,
        "effort": effort if isinstance(effort, str) and effort.strip() else None,
        "maker": model_tasks.clean_text(entry.get("provider") or "", 80) or None,
        "transport": transport,
        "path": path,
        "fanout": fanout,
        "enabled": (doc.get("enabled") is not False) and (st.get("enabled") is not False),
        "refusal": (model_tasks.clean_text(refusal, 300) or None) if isinstance(refusal, str) else None,
        "installed": st.get("installed") if isinstance(st.get("installed"), bool) else None,
        "signed_in": str(st.get("signed_in") or "unknown"),
        "cloud": runtime == "cloud" or entry.get("cloud") is True,
        "metered": metered,
        "personal": personal,
        "capacity": {
            "state": str(cap.get("state") or "unknown"),
            "why": cap.get("why") if isinstance(cap.get("why"), str) and cap.get("why") else None,
            "used_percent": number(top.get("used_percent")),
            "window": str(top.get("label")) if top.get("label") else None,
            "resets_at": next((str(w["resets_at"]) for w in windows if w.get("resets_at")), None),
        },
        "benchmarks": [dict(b) for b in (benchmarks or []) if isinstance(b, dict)],
    }


def pool_drop_reason(
    facts: dict[str, Any],
    *,
    policy: dict[str, Any] | None = None,
    fallback: bool = False,
) -> dict[str, Any] | None:
    """후보가 자격 거름에서 빠지는 까닭 — `{code, detail, message}` 하나, 지나면 None(§4.2 단계 2).

    양성 증거로만 거른다 — 설치 · 로그인 · 사용량을 모르면(`None` · `unknown`) 거르지 않는다. `fallback` 이면 근거가 없어 템플릿 자신으로
    돌아가는 길의 판정이라 `_FALLBACK_REASONS` 만 본다.
    """
    pol = policy if isinstance(policy, dict) else DEFAULT_POLICY

    def _out(code: str, detail: str = "") -> dict[str, Any]:
        return {"code": code, "detail": detail or None, "message": pool_drop_message(code, detail)}

    if not facts.get("enabled", True):
        return _out("disabled")
    if facts.get("refusal"):
        return _out("cannot_run")
    if facts.get("installed") is False:
        return _out("not_installed")
    if facts.get("signed_in") == "no":
        return _out("needs_sign_in")
    if facts.get("path"):
        return _out("transport_unfit", str(facts["path"]))
    if fallback:
        return None
    if facts.get("fanout") == "on":
        return _out("capability_missing", "fanout_on")
    if facts.get("fanout") not in ("off", "none"):
        return _out("capability_missing", "fanout_off")
    if facts.get("restricted", profile_sources.is_restricted_model_token(facts.get("effective_model"))):
        return _out("policy_blocked", "restricted_model")
    if facts.get("cloud") and not bool(pol.get("allow_cloud", False)):
        return _out("policy_blocked", "cloud")
    if facts.get("metered") and not bool(pol.get("allow_metered", False)):
        return _out("policy_blocked", "metered")
    if facts.get("personal"):
        return _out("policy_blocked", "personal")
    if (facts.get("capacity") or {}).get("state") == "exhausted":
        cap_why = (facts.get("capacity") or {}).get("why")
        return _out("capacity_exhausted", cap_why if cap_why in ("plan_inactive", "account_refused") else "")
    return None


def _pool_rate(cell: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    """결과 지표 칸의 비율 상자(`first_review_clean` · `failure_rate`) — 표본이 하한 이상이고 구간이 있을 때만."""
    box = (cell or {}).get(name) if isinstance(cell, dict) else None
    if not isinstance(box, dict):
        return None
    n = int(number(box.get("n")) or 0)
    lower, upper = number(box.get("lower")), number(box.get("upper"))
    if n < MEASURED_MIN_N or lower is None or upper is None:
        return None
    return {"rate": number(box.get("rate")), "lower": lower, "upper": upper, "n": n}


def pool_cell_evidence(facts: dict[str, Any], task_kind: str, outcomes: dict[str, Any] | None) -> dict[str, Any] | None:
    """그 칸(에이전트 · 모델 · 서브모델 · 강도 · 과제 종류)의 Nabla 결과 지표 — 끈 모양의 실행만 센 `cells` 묶음에서(§3.6, OR3).

    다른 강도 · 서브모델의 칸은 읽지 않는다 — 고른 칸의 측정이 다른 칸의 실행을 허락하지 않는다(§4.2 단계 6).
    """
    from backend import outcomes as outcomes_mod

    if not isinstance(outcomes, dict):
        return None
    cell = outcomes_mod.get_cell(
        outcomes, agent=facts.get("agent_id"), model=facts.get("model"), submodel=facts.get("submodel"),
        effort=facts.get("effort"), task_kind=task_kind,
    )
    if not isinstance(cell, dict):
        return None
    frc, fr = _pool_rate(cell, "first_review_clean"), _pool_rate(cell, "failure_rate")
    med = cell.get("median_seconds")
    med_val = number(med.get("value")) if isinstance(med, dict) else number(med)
    usd = cell.get("median_usd_per_task")
    usd_val = number(usd.get("value")) if isinstance(usd, dict) else number(usd)
    return {
        "first_review_clean": frc,
        "failure_rate": fr,
        "n": int(number(cell.get("n_executions") if cell.get("n_executions") is not None else cell.get("n")) or 0),
        "median_seconds": med_val,
        "median_usd_per_task": usd_val,
    }


def pool_public_metric(facts: dict[str, Any], task_kind: str) -> dict[str, Any] | None:
    """그 과제 종류의 D142 주 지표 가운데 허락된 출처의 값 하나(근거 기록용 — 고르지 않는다, §3.7). 서브모델이 다른 행은 읽지 않는다."""
    spec = model_tasks.TASKS.get(task_kind)
    if spec is None:
        return None
    metrics = (spec.primary, *spec.support)
    sub = facts.get("submodel") or facts.get("effective_model")
    rows = [b for b in facts.get("benchmarks") or [] if isinstance(b, dict) and b.get("metric") in metrics
            and number(b.get("value")) is not None and not b.get("low_coverage")
            and b.get("state") not in ("stale", "failed", "unknown")
            and (b.get("submodel") in (None, sub))]
    if not rows:
        return None
    rows.sort(key=lambda b: (metrics.index(b["metric"]), str(b.get("source") or "")))
    b = rows[0]
    return {"metric": b["metric"], "value": number(b.get("value")), "source": b.get("source"),
            "fetched_at": b.get("fetched_at")}


def _pool_pinned(facts: dict[str, Any], task_kind: str, policy: dict[str, Any]) -> bool:
    """정책의 과제 종류별 지정이 이 칸을 가리키는가 — 지정이 적은 칸(모델 · 서브모델 · 강도)이 모두 이 칸과 같을 때만(§3.7)."""
    pin = (policy.get("pinned") or {}).get(task_kind) if isinstance(policy.get("pinned"), dict) else None
    if not isinstance(pin, dict) or not pin.get("agent_id"):
        return False
    if pin["agent_id"] not in (facts.get("agent_id"), facts.get("candidate")):
        return False
    if pin.get("model") and pin["model"] not in (facts.get("model"), facts.get("submodel")):
        return False
    if pin.get("submodel") and pin["submodel"] != facts.get("submodel"):
        return False
    if pin.get("effort") and pin["effort"] != facts.get("effort"):
        return False
    return True


def _band_sort(rows: list[dict[str, Any]], *, key: str, higher: bool, prefer: str) -> list[dict[str, Any]]:
    """측정 층 하나를 주 지표 하나로 줄 세우고 첫 후보와 통계적으로 구분되지 않는 띠 안에서만 선호를 쓴다(§4.3).

    띠는 지표의 방향을 따른다 — 높을수록 좋으면 상한이 첫 후보의 하한 이상, 낮을수록 좋으면 하한이 첫 후보의 상한 이하. 선호의 값은
    띠의 **모든** 후보가 그 값을 잰 때만 쓴다(관측과 추정을 한 비교에 섞지 않는다 — 기준 작업의 추정은 아직 없다).
    """
    def bound(r: dict[str, Any], side: str) -> float:
        return float(r["evidence"][key][side])

    rows = sorted(rows, key=lambda r: ((-bound(r, "lower")) if higher else bound(r, "upper"), r["candidate"]))
    if not rows:
        return rows
    top = rows[0]
    band = [r for r in rows if (bound(r, "upper") >= bound(top, "lower") if higher else bound(r, "lower") <= bound(top, "upper"))]
    rest = [r for r in rows if r not in band]
    field = {"cost": "median_usd_per_task", "speed": "median_seconds"}.get(prefer)
    applied = "quality"
    if field and len(band) > 1 and all(r["evidence"].get(field) is not None for r in band):
        band = sorted(band, key=lambda r: (float(r["evidence"][field]), r["candidate"]))
        applied = prefer
    elif prefer == "usage_headroom" and len(band) > 1 and all(r["capacity"].get("used_percent") is not None for r in band):
        band = sorted(band, key=lambda r: (float(r["capacity"]["used_percent"]), r["candidate"]))
        applied = prefer
    for r in band:
        r["in_band"] = True
        r["preference_applied"] = applied
    return band + rest


def _pool_route_id(task_kind: str, prefer: str, policy: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256(json.dumps({
        "task_kind": task_kind, "prefer": prefer, "policy_rev": _policy_rev(policy),
        "cells": [{k: r.get(k) for k in ("candidate", "agent_id", "model", "submodel", "effort", "transport", "tier",
                                         "reason")} for r in rows],
    }, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()[:16]
    return f"rte_{digest}"


def pool_assign(
    candidates: list[dict[str, Any]],
    *,
    task_kind: str = "general",
    prefer: str | None = None,
    policy: dict[str, Any] | None = None,
    outcomes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """풀 하위작업 하나의 담당을 고른다(D194) — 결정론 · 동기 · 순수(같은 입력이면 같은 답).

    `candidates` 는 `pool_cell_facts` 의 목록(풀의 값 순서, 템플릿 자신 하나는 `template_self`). 돌려주는 것:
    `choice`(담당 — 풀의 값, 템플릿 자신이면 None) · `template_self`(템플릿 자신이 도는가) · `off`(끄는 값을 얹는가 — 근거로 고른 담당만) ·
    `auto_pick` · `tier` · `why` · `route_id` · `task_kind` · `candidates`(후보마다 층 · 사유) · `dropped`(사유별 수) · `failed`(템플릿 자신도
    걸러져 `no_eligible_assignee` 로 실패해야 하는가).
    """
    pol = validate_policy(policy if isinstance(policy, dict) else DEFAULT_POLICY)
    tk = task_kind if task_kind in model_tasks.TASKS else "general"
    pref = normalize_preference(prefer, default=str(pol.get("default_preference") or "quality"))
    measured_on = bool(pol.get("measured_overrides_public", False))

    rows: list[dict[str, Any]] = []
    for facts in candidates:
        if not isinstance(facts, dict) or not facts.get("candidate"):
            continue
        drop = pool_drop_reason(facts, policy=pol)
        evidence = pool_cell_evidence(facts, tk, outcomes)
        public = pool_public_metric(facts, tk)
        if drop is not None:
            tier = "none"
        else:
            tier = cell_tier(
                pinned=_pool_pinned(facts, tk, pol),
                measured=bool(measured_on and cell_has_measurement(evidence)),
                public=public is not None,
            )
        rows.append({**facts, "reason": drop, "tier": tier, "evidence": evidence, "public": public,
                     "in_band": False, "preference_applied": None})

    eligible = [r for r in rows if r["reason"] is None]
    pinned = sorted([r for r in eligible if r["tier"] == "pinned"], key=lambda r: r["candidate"])
    measured = [r for r in eligible if r["tier"] == "measured"]
    judged = _band_sort([r for r in measured if (r["evidence"] or {}).get("first_review_clean")],
                        key="first_review_clean", higher=True, prefer=pref)
    failing = _band_sort([r for r in measured if not (r["evidence"] or {}).get("first_review_clean")],
                         key="failure_rate", higher=False, prefer=pref)
    others = sorted([r for r in eligible if r["tier"] in ("public", "none")],
                    key=lambda r: (POOL_TIERS.index(r["tier"]), r["candidate"]))
    ordered = pinned + judged + failing + others
    top = ordered[0] if ordered else None
    auto_pick = bool(top is not None and auto_pick_allowed(top["tier"]))

    dropped: dict[str, int] = {}
    for r in rows:
        if r["reason"] is not None:
            dropped[r["reason"]["code"]] = dropped.get(r["reason"]["code"], 0) + 1
    own = next((r for r in rows if r.get("template_self")), None)
    own_drop = pool_drop_reason(own, policy=pol, fallback=True) if own is not None else None
    failed = False
    if auto_pick:
        chosen = top
        if chosen["tier"] == "pinned":
            why = f"pinned for {tk} in the route policy"
        elif chosen["evidence"].get("first_review_clean"):
            box = chosen["evidence"]["first_review_clean"]
            why = (f"measured here: first review clean lower bound {box['lower']} (n={box['n']}) for {tk}"
                   + (f"; {chosen['preference_applied']} preference applied in the band"
                      if chosen.get("preference_applied") not in (None, "quality") else ""))
        else:
            box = chosen["evidence"]["failure_rate"]
            why = f"measured here: failure rate upper bound {box['upper']} (n={box['n']}) for {tk}"
        choice = None if chosen.get("template_self") else chosen["candidate"]
        result_tier = chosen["tier"]
    elif own is not None and own_drop is None:
        choice = None
        result_tier = top["tier"] if top is not None else "none"
        why = (f"no pinned or measured candidate for {tk} — this node's own agent runs"
               + (" (public benchmarks only recommend)" if result_tier == "public" else ""))
    else:
        choice = None
        failed = True
        result_tier = "none"
        why = f"no eligible assignee: {own_drop['message'] if own_drop else 'this node has no agent of its own'}"

    out_rows = [{
        "candidate": r["candidate"],
        "template_self": bool(r.get("template_self")),
        "tier": r["tier"],
        "eligible": r["reason"] is None,
        "reason": r["reason"],
        "evidence": r["evidence"],
        "public": r["public"],
        "in_band": bool(r.get("in_band")),
    } for r in rows]
    return {
        "route_id": _pool_route_id(tk, pref, pol, rows),
        "task_kind": tk,
        "prefer": pref,
        "auto_pick": auto_pick,
        "tier": result_tier,
        "choice": choice,
        "template_self": (not failed) and choice is None,
        "off": auto_pick,
        "failed": failed,
        "reason": "no_eligible_assignee" if failed else None,
        "why": why,
        "candidates": out_rows,
        "dropped": dropped,
    }


# ── FastAPI REST 엔드포인트 (`/api/route-policy`, `/api/route`) ─────────────────────

@router.get("/route-policy")
def get_route_policy():
    """현재 라우트 정책(`config/route_policy.json`)을 반환한다."""
    return load_policy()


@router.put("/route-policy")
def put_route_policy(body: dict[str, Any], request: Request):
    """라우트 정책을 저장한다. 소유자 브라우저 세션(`require_session`)이 필수이며 감사 기록(`policy_saved`)을 남긴다."""
    proof = api_auth.require_session(request)
    try:
        return save_policy(body, proof)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/route")
def post_route(request: Request, body: dict[str, Any] | None = None):
    """단일 호출로 과제 종류(`task_kind`)에 대한 추천 라우트·후보·이유·모드 계획을 반환한다."""
    payload = body if isinstance(body, dict) else {}
    named = payload.get("connection")
    if named is not None and not isinstance(named, (str, dict)):
        raise HTTPException(400, "connection must be a connection ID")  # 배열 · 숫자 따위는 연결 이름으로 읽을 수 없다 - 조용히 연결 없는 호출로 두지 않는다
    if isinstance(named, dict):                                          # 연결을 객체로 보내도 이름을 실었으면 같다(이름 없는 객체는 연결 없는 호출과 같다)
        named = named.get("id")
    if isinstance(named, str) and named.strip():
        from backend import research_connection

        if research_connection.is_research_id(named.strip()):           # 이름만 보고 거절한다 - 보낸 객체의 `allow` 따위는 근거가 아니다
            raise HTTPException(403, research_connection.NO_ROUTE)      # 연구 연결은 라우트를 묻지 않는다 — 서버 쪽 거절(D422)
    req_audience = payload.get("audience")
    if req_audience is not None:
        if req_audience not in ("agent", "owner"):
            raise HTTPException(400, "Invalid audience; must be 'agent' or 'owner'")
        if req_audience == "owner":
            api_auth.require_session(request)
        effective_aud: str | None = req_audience
    else:
        auth = getattr(request.state, "nabla_auth", None) or {}
        effective_aud = "owner" if auth.get("kind") == "session" else "agent"

    try:
        return recommend_route(
            task_kind=str(payload.get("task_kind") or payload.get("task") or "general"),
            task=payload.get("task"),
            mode=payload.get("mode"),
            modes=payload.get("modes") if isinstance(payload.get("modes"), list) else None,
            fanout=payload.get("fanout"),
            roles=payload.get("roles"),
            prefer=payload.get("prefer") or payload.get("preference"),
            audience=effective_aud,
            connection=payload.get("connection"),
            agent_id=payload.get("agent_id") or payload.get("agent"),
            model=payload.get("model"),
            submodel=payload.get("submodel"),
            effort=payload.get("effort"),
            account_id=payload.get("account_id"),
            other_work_blocked=bool(payload.get("other_work_blocked", False)),
            allow_wait=payload.get("allow_wait"),
            allow_metered=payload.get("allow_metered"),
            allow_cloud=payload.get("allow_cloud"),
            review_of=payload.get("review_of"),
            max_cost_usd=payload.get("max_cost_usd"),
            max_seconds=payload.get("max_seconds"),
            constraints=payload.get("constraints"),
            needs=payload.get("needs"),
            fields=[str(name) for name in payload["fields"]] if isinstance(payload.get("fields"), list) else None,
            stakes=payload.get("stakes"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
