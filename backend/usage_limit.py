"""Provider usage/rate-limit classification and reset-time extraction.

Pure helper module with zero logging and zero I/O so any adapter, probe,
runner, or API serializer can classify provider usage-limit errors without
leaking secrets.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


USAGE_LIMITED_STATUS = "usage_limited"
USAGE_LIMITED_LABEL_KO = "연결된 계정 사용량 초과"
USAGE_LIMITED_LABEL_EN = "Connected account usage limit exceeded"

# Fallback fixed offsets for environments (e.g. Windows without tzdata) where
# ZoneInfo may raise ZoneInfoNotFoundError.
_TZ_FALLBACK_HOURS: dict[str, float] = {
    "utc": 0.0,
    "gmt": 0.0,
    "etc/utc": 0.0,
    "z": 0.0,
    "asia/seoul": 9.0,
    "kst": 9.0,
    "asia/tokyo": 9.0,
    "jst": 9.0,
    "asia/shanghai": 8.0,
    "asia/hong_kong": 8.0,
    "asia/singapore": 8.0,
    "asia/taipei": 8.0,
    "asia/kolkata": 5.5,
    "europe/london": 0.0,
    "bst": 1.0,
    "europe/paris": 1.0,
    "europe/berlin": 1.0,
    "cet": 1.0,
    "cest": 2.0,
    "america/new_york": -5.0,
    "est": -5.0,
    "edt": -4.0,
    "america/chicago": -6.0,
    "cst": -6.0,
    "cdt": -5.0,
    "america/denver": -7.0,
    "mst": -7.0,
    "mdt": -6.0,
    "america/los_angeles": -8.0,
    "pst": -8.0,
    "pdt": -7.0,
    "australia/sydney": 10.0,
}

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# ── Secret redaction patterns ────────────────────────────────────────────────

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic|token)\s+)[^\s,;\"')\]}]+"
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|secret[_-]?key|auth[_-]?token|session[_-]?token|password|passwd|x-api-key|x-goog-api-key)\s*[:=]\s*[\"']?)[^\s,;\"')\]}]+"
        ),
        r"\1[REDACTED]",
    ),
    # OpenAI / Anthropic / Kimi / generic sk-* keys
    (
        re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED]",
    ),
    # Google API keys
    (
        re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"),
        "[REDACTED]",
    ),
    # GitHub / Slack / HuggingFace tokens
    (
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|hf_[A-Za-z0-9]{16,})\b"),
        "[REDACTED]",
    ),
    # JWT tokens
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED]",
    ),
]


def redact_secrets(text: Optional[str]) -> str:
    """Redact API keys, bearer tokens, and secrets from a message string."""
    if not text:
        return ""
    cleaned = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


# ── Non-usage-limit false-positive exclusions ───────────────────────────────

_NON_USAGE_EXCLUSION_RE = re.compile(
    r"(?i)(?:"
    r"request\s+limit\s+for\s+one\s+turn"
    r"|tool[-_\s]*call\s+rounds\s+exhausted"
    r"|max(?:imum)?\s+retries\s+exhausted"
    r"|context\s+(?:window|length)\s+(?:exhausted|exceeded|limit)"
    r"|maximum\s+context\s+length"
    r")"
)


# ── Provider & kind classification rules ────────────────────────────────────

_CLAUDE_LIMIT_PREFIX = r"\byou(?:['’]ve|\s+have)\s+(?:hit|reached)\s+your\s+"

_CLASSIFICATION_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    # Claude 5-hour / weekly / usage limit patterns
    (
        "claude",
        "five_hour_limit",
        re.compile(
            r"(?i)\b(?:5[-\s]*hour|5h|five[-\s]*hour)\s+(?:usage\s+)?limit\b"
            rf"|{_CLAUDE_LIMIT_PREFIX}session\s+limit\b"
        ),
    ),
    (
        "claude",
        "weekly_limit",
        re.compile(
            r"(?i)\b(?:weekly\s+(?:usage\s+)?limit|7[-\s]*day\s+(?:usage\s+)?limit|7d\s+(?:usage\s+)?limit)\b"
            rf"|{_CLAUDE_LIMIT_PREFIX}(?:opus|sonnet|haiku|fable|mythos)\s+limit\b"
        ),
    ),
    (
        "claude",
        "usage_limit",
        re.compile(
            r"(?i)(?:"
            r"claude(?:\s+ai|\s+code)?\s+usage\s+limit\s+reached"
            r"|you(?:'ve|\s+have)\s+(?:hit|reached)\s+your\s+(?:claude\s+)?(?:usage\s+)?limit"
            rf"|{_CLAUDE_LIMIT_PREFIX}monthly\s+spend\s+limit\b"
            r"|out\s+of\s+extra\s+usage"
            r"|spending\s+limit\s+reached"
            r"|credit\s+balance\s+is\s+too\s+low"
            r"|usage\s+limit\s+reached\|\d{9,11}"
            r")"
        ),
    ),
    # 새 모델 이름은 초기화나 주간 창을 바로 이어 말할 때만 인정한다.
    (
        "claude",
        "weekly_limit",
        re.compile(
            rf"(?i){_CLAUDE_LIMIT_PREFIX}(?:[\w-]+\s+){{1,2}}limit"
            r"(?:(?:\s*·\s*|\s+)resets\b|\s+for\s+this\s+week\b)"
        ),
    ),
    # Gemini / Google / Antigravity quota & RESOURCE_EXHAUSTED patterns
    (
        "gemini",
        "resource_exhausted",
        re.compile(
            r"(?i)(?:"
            r"\bRESOURCE_EXHAUSTED\b"
            r"|\bResourceExhausted\b"
            r"|\bQuotaFailure\b"
            r"|\brateLimitExceeded\b"
            r"|\buserRateLimitExceeded\b"
            r"|\bquotaExceeded\b"
            r"|exhausted\s+your\s+(?:capacity|quota|daily\s+quota)"
            r"|terminal\s+quota\s+error"
            r"|model\s+quota\s+(?:reached|exceeded|exhausted)"
            r"|quota\s+exceeded\s+for\s+quota\s+metric"
            r")"
        ),
    ),
    # Codex / OpenAI quota & usage limit patterns
    (
        "codex",
        "usage_limit",
        re.compile(r"(?i)\byou hit your spend cap set (?:in|by the owner of) your workspace\b"),
    ),
    (
        "codex",
        "quota_exceeded",
        re.compile(
            r"(?i)(?:"
            r"\binsufficient_quota\b"
            r"|\busage_limit_reached\b"
            r"|\brate_limit_exceeded\b"
            r"|\brate_limit_error\b"
            r"|exceeded\s+your\s+current\s+quota"
            r"|tokens\s+per\s+(?:min|minute|day)\s*\((?:tpm|tpd)\)\s*:\s*limit"
            r"|requests\s+per\s+(?:min|minute|day)\s*\((?:rpm|rpd)\)\s*:\s*limit"
            r"|purchase\s+more\s+credits\s+or\s+try\s+again\s+at"
            r")"
        ),
    ),
    # Hermes backoff / rate_limited / quota_exceeded markers
    (
        "hermes",
        "backoff",
        re.compile(
            r"(?i)(?:"
            r"backoff_reason\s*[:=]\s*['\"]?(?:rate_limited|quota_exceeded)\b"
            r"|\bhermes\b[^\n]{0,80}\b(?:rate[_\s-]*limit(?:ed)?|quota[_\s-]*exceeded|backoff)\b"
            r")"
        ),
    ),
    # Explicit HTTP 429 status patterns (avoiding port/line/pid 429)
    (
        "generic",
        "http_429",
        re.compile(
            r"(?i)(?:"
            r"\b(?:http(?:/\d(?:\.\d)?)?|status(?:\s*code)?|api|error|code|response)\s*[:=]?\s*429\b"
            r"|\b429\s+(?:too\s+many\s+requests|rate\s*limit(?:ed)?|quota|resource[_\s-]*exhausted|client\s+error)\b"
            r"|(?<!line )(?<!lines )(?<!port )(?<!pid )\b429\b(?=.*(?:limit|quota|request|exhaust|error|fail|retry|exceed|한도|초과))"
            r"|\btoo\s+many\s+requests\b"
            r"|\(\s*429\s*\)|\[\s*429\s*\]"
            r")"
        ),
    ),
    # Generic usage / rate / quota limit phrases (EN + KO)
    (
        "generic",
        "usage_limit",
        re.compile(
            r"(?i)(?:"
            r"\busage[_\s-]+limit(?:ed|s)?\b"
            r"|\brate[_\s-]+limit(?:ed|s|ing)?\b"
            r"|\bratelimit(?:ed)?\b"
            r"|\bbilling\s+(?:hard\s+)?limit\b"
            r"|\bquota[_\s-]+(?:exceeded|exhausted|reached|limit)\b"
            r"|\binsufficient[_\s]+(?:quota|credits?|balance|funds)\b"
            r"|\bout\s+of\s+credits?\b"
            r"|\bcredits?\s+(?:exhausted|depleted)\b"
            r"|\b(?:exceeded|reached|hit)\s+(?:your\s+)?(?:[\w-]+\s+)?(?:usage|rate|quota|spending|token|request)\s+limit\b"
            r"|연결된\s*계정\s*사용량\s*초과"
            r"|사용량\s*(?:한도|초과)"
            r"|(?:5\s*시간|주간|일일)\s*(?:사용\s*)?한도"
            r"|요청\s*한도(?:\s*초과)?"
            r"|쿼터\s*(?:초과|소진|한도)"
            r"|잔량\s*(?:부족|소진|초과)"
            r"|토큰\s*제한"
            r")"
        ),
    ),
]

_PROVIDER_HINT_RE: list[tuple[str, re.Pattern[str]]] = [
    ("claude", re.compile(r"(?i)\b(?:claude|anthropic)\b")),
    ("codex", re.compile(r"(?i)\b(?:codex|openai|chatgpt)\b")),
    ("gemini", re.compile(r"(?i)\b(?:gemini|google|antigravity|vertex)\b")),
    ("hermes", re.compile(r"(?i)\bhermes\b")),
    ("kimi", re.compile(r"(?i)\b(?:kimi|moonshot)\b")),
]


# ── Reset time extraction ────────────────────────────────────────────────────

_PIPE_EPOCH_RE = re.compile(r"\|\s*(1[6-9]\d{8}|2\d{9})\b")

_ISO_AFTER_KEYWORD_RE = re.compile(
    r"(?i)(?:resets?(?:\s+at)?|until|backoff_until|retry(?:\s+after|\s+at)?|try\s+again\s+at)\s*[:=]?\s*"
    r"['\"]?(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
)

_STANDALONE_ISO_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)$"
)

_RETRY_DELAY_JSON_RE = re.compile(
    r'(?i)(?:"retryDelay"|retry[_-]?after|retry[_-]?delay)\s*[:=]\s*["\']?(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds|m|min|mins|minutes|h|hr|hrs|hours)?["\']?'
)

_REL_DURATION_RE = re.compile(
    r"(?i)(?:resets?\s+(?:in|after)|try\s+again\s+(?:in|after)|retry\s+(?:in|after)|available\s+(?:in|after)|wait)\s+"
    r"(?:(\d+)\s*(?:d|days?)\s*)?"
    r"(?:(\d+)\s*(?:h|hr|hrs|hours?)\s*)?"
    r"(?:(\d+)\s*(?:m|min|mins|minutes?)\s*)?"
    r"(?:(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?))?"
)

# e.g. "resets Oct 15, 2:00pm (Asia/Seoul)", "resets Oct 15 at 14:00 UTC", "try again at Oct 15, 2026 2:00 PM"
_WALL_DATE_TIME_RE = re.compile(
    r"(?i)(?:resets?(?:\s+at|\s+on)?|try\s+again\s+at|until)\s+"
    r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?"
    r"(?:,?\s*(?:at\s+)?)?"
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
    r"(?:\s*\(\s*([A-Za-z0-9_+/:-]+)\s*\)|\s+([A-Z]{2,5}|UTC[+-]\d{1,2}(?::\d{2})?))?"
)

# e.g. "resets 3pm (Asia/Seoul)", "resets at 15:30 (UTC)", "resets 11:00am"
_WALL_TIME_ONLY_RE = re.compile(
    r"(?i)(?:resets?(?:\s+at)?|try\s+again\s+at)\s+"
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
    r"(?:\s*\(\s*([A-Za-z0-9_+/:-]+)\s*\)|\s+([A-Z]{2,5}|UTC[+-]\d{1,2}(?::\d{2})?))?"
)


def _local_timezone(at: datetime) -> tzinfo:
    # 시스템 시차는 기준 시각과 한도가 풀리는 날에 각각 구한다. 이 PC 가 바꾸지 못하는 해는 UTC 로 읽는다.
    try:
        return at.astimezone().tzinfo or timezone.utc
    except (ValueError, OverflowError, OSError):
        return timezone.utc


def _resolve_tz(tz_name: Optional[str], at: datetime) -> tzinfo:
    if not tz_name:
        return _local_timezone(at)
    cleaned = tz_name.strip()

    m = re.match(r"^(?:UTC|GMT)([+-])(\d{1,2})(?::?(\d{2}))?$", cleaned, re.IGNORECASE)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = int(m.group(2))
        minutes = int(m.group(3) or 0)
        return timezone(sign * timedelta(hours=hours, minutes=minutes))

    if ZoneInfo is not None:
        try:
            return ZoneInfo(cleaned)
        except Exception:
            pass

    lower = cleaned.lower()
    if lower in _TZ_FALLBACK_HOURS:
        hours_f = _TZ_FALLBACK_HOURS[lower]
        return timezone(timedelta(minutes=int(round(hours_f * 60))))

    return timezone.utc


def _normalize_iso(raw: str) -> Optional[str]:
    s = raw.strip().strip("'\"")
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}", s):
        s = s.replace(" ", "T", 1)
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    m = re.search(r"([+-]\d{2})(\d{2})$", s)
    if m:
        s = s[: m.start()] + f"{m.group(1)}:{m.group(2)}"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def parse_reset_time(source: Any, *, now: Optional[datetime] = None) -> Optional[str]:
    """Extract a reset timestamp as an ISO-8601 string, or None when unknown."""
    if source is None:
        return None

    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    if isinstance(source, (int, float)) and not isinstance(source, bool):
        if 1_600_000_000 <= float(source) <= 3_000_000_000:
            return datetime.fromtimestamp(float(source), tz=timezone.utc).isoformat()
        return None

    if isinstance(source, dict):
        nested = source.get("usage_limit")
        if isinstance(nested, dict):
            nested_reset = parse_reset_time(nested.get("resets_at"), now=ref_now)
            if nested_reset:
                return nested_reset

        for key in ("resets_at", "reset_at", "backoff_until", "retry_after_at"):
            val = source.get(key)
            if val is not None and val != "":
                parsed = parse_reset_time(val, now=ref_now)
                if parsed:
                    return parsed

        retry_after = source.get("retry_after")
        if isinstance(retry_after, (int, float)) and not isinstance(retry_after, bool) and retry_after > 0:
            return (ref_now + timedelta(seconds=float(retry_after))).isoformat()

        for text_key in ("error", "last_error", "stderr", "stdout", "answer", "reason", "why", "message", "detail"):
            val = source.get(text_key)
            if isinstance(val, str) and val.strip():
                parsed = parse_reset_time(val, now=ref_now)
                if parsed:
                    return parsed

        for list_key in ("warnings", "attempts", "candidates", "node_executions"):
            items = source.get(list_key)
            if isinstance(items, (list, tuple)):
                parsed = parse_reset_time(items, now=ref_now)
                if parsed:
                    return parsed
        return None

    if isinstance(source, (list, tuple)):
        for item in source:
            parsed = parse_reset_time(item, now=ref_now)
            if parsed:
                return parsed
        return None

    if not isinstance(source, str):
        return None

    text = source.strip()
    if not text:
        return None

    # 1. Direct standalone ISO-8601 string
    m_iso_direct = _STANDALONE_ISO_RE.match(text)
    if m_iso_direct:
        norm = _normalize_iso(m_iso_direct.group(1))
        if norm:
            return norm

    # 2. Claude pipe-epoch format: "Claude AI usage limit reached|1760450400"
    m_pipe = _PIPE_EPOCH_RE.search(text)
    if m_pipe:
        try:
            epoch = int(m_pipe.group(1))
            return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
        except Exception:
            pass

    # 3. ISO timestamp after reset/until/backoff_until keyword
    m_iso_kw = _ISO_AFTER_KEYWORD_RE.search(text)
    if m_iso_kw:
        norm = _normalize_iso(m_iso_kw.group(1))
        if norm:
            return norm

    # 4. Relative duration: "resets in 2h 30m", "try again in 45s", etc.
    m_rel = _REL_DURATION_RE.search(text)
    if m_rel and any(m_rel.groups()):
        days = int(m_rel.group(1) or 0)
        hours = int(m_rel.group(2) or 0)
        minutes = int(m_rel.group(3) or 0)
        seconds = float(m_rel.group(4) or 0)
        total_sec = days * 86400 + hours * 3600 + minutes * 60 + seconds
        if total_sec > 0:
            return (ref_now + timedelta(seconds=total_sec)).isoformat()

    # 5. JSON/header retryDelay / retry-after: `"retryDelay": "42s"`
    m_delay = _RETRY_DELAY_JSON_RE.search(text)
    if m_delay:
        amount = float(m_delay.group(1))
        unit = (m_delay.group(2) or "s").lower()
        mult = 1.0
        if unit.startswith("m"):
            mult = 60.0
        elif unit.startswith("h"):
            mult = 3600.0
        if amount > 0:
            return (ref_now + timedelta(seconds=amount * mult)).isoformat()

    # 6. Wall-clock with month & day: "resets Oct 15, 2:00pm (Asia/Seoul)"
    m_date = _WALL_DATE_TIME_RE.search(text)
    if m_date:
        month_str, day_str, year_str, hour_str, min_str, ampm, tz_paren, tz_bare = m_date.groups()
        month = _MONTHS.get(month_str.lower())
        if month:
            day = int(day_str)
            hour = int(hour_str)
            minute = int(min_str or 0)
            if ampm:
                ampm_l = ampm.lower()
                if ampm_l == "pm" and hour < 12:
                    hour += 12
                elif ampm_l == "am" and hour == 12:
                    hour = 0
            tz_name = tz_paren or tz_bare
            local_now = ref_now.astimezone(_resolve_tz(tz_name, ref_now)).replace(tzinfo=None)
            year = int(year_str) if year_str else local_now.year
            try:
                candidate = datetime(year, month, day, hour, minute)
                if not year_str and candidate < local_now - timedelta(days=1):
                    candidate = candidate.replace(year=year + 1)
                return candidate.replace(tzinfo=_resolve_tz(tz_name, candidate)).isoformat()
            except ValueError:
                pass

    # 7. Wall-clock time only: "resets 3pm (Asia/Seoul)", "resets at 14:00 (UTC)"
    m_time = _WALL_TIME_ONLY_RE.search(text)
    if m_time:
        hour_str, min_str, ampm, tz_paren, tz_bare = m_time.groups()
        if ampm or min_str is not None or tz_paren or tz_bare:
            hour = int(hour_str)
            minute = int(min_str or 0)
            if ampm:
                ampm_l = ampm.lower()
                if ampm_l == "pm" and hour < 12:
                    hour += 12
                elif ampm_l == "am" and hour == 12:
                    hour = 0
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                tz_name = tz_paren or tz_bare
                local_now = ref_now.astimezone(_resolve_tz(tz_name, ref_now)).replace(tzinfo=None)
                candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if candidate <= local_now:
                    candidate = candidate + timedelta(days=1)
                return candidate.replace(tzinfo=_resolve_tz(tz_name, candidate)).isoformat()

    return None


def _infer_provider(text: str, explicit_provider: Optional[str], rule_provider: str) -> str:
    if explicit_provider and explicit_provider.strip():
        return explicit_provider.strip().lower()
    if rule_provider != "generic":
        return rule_provider
    for prov, regex in _PROVIDER_HINT_RE:
        if regex.search(text):
            return prov
    return "generic"


def _summarize_message(text: str, kind: str) -> str:
    """Return a concise, secret-redacted single-line summary of the limit error."""
    redacted = redact_secrets(text).strip()
    if not redacted:
        return USAGE_LIMITED_LABEL_KO
    lines = [ln.strip() for ln in redacted.splitlines() if ln.strip()]
    chosen = lines[0] if lines else redacted
    for ln in lines:
        for _, _, regex in _CLASSIFICATION_RULES:
            if regex.search(ln):
                chosen = ln
                break
        else:
            continue
        break
    if len(chosen) > 240:
        chosen = chosen[:237] + "..."
    return chosen


def classify_usage_limit(
    error_or_state: Any,
    *,
    email: Optional[str] = None,
    resets_at: Optional[str] = None,
    provider: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """Classify whether an error string or state dict is a provider usage/rate limit."""
    if error_or_state is None:
        return None

    resolved_email = email.strip() if isinstance(email, str) and email.strip() else None
    resolved_resets = parse_reset_time(resets_at, now=now) if resets_at else None
    resolved_provider = provider.strip().lower() if isinstance(provider, str) and provider.strip() else None

    if isinstance(error_or_state, dict):
        if not resolved_email:
            for k in ("email", "account_email"):
                v = error_or_state.get(k)
                if isinstance(v, str) and v.strip():
                    resolved_email = v.strip()
                    break
            if not resolved_email and isinstance(error_or_state.get("identity"), dict):
                v = error_or_state["identity"].get("email")
                if isinstance(v, str) and v.strip():
                    resolved_email = v.strip()

        if not resolved_provider:
            for k in ("provider", "cli", "adapter", "family"):
                v = error_or_state.get(k)
                if isinstance(v, str) and v.strip():
                    resolved_provider = v.strip().lower()
                    break

        if not resolved_resets:
            resolved_resets = parse_reset_time(error_or_state, now=now)

        # 1. Existing nested usage_limit dict
        existing_ul = error_or_state.get("usage_limit")
        if isinstance(existing_ul, dict) and (
            existing_ul.get("status") == USAGE_LIMITED_STATUS
            or existing_ul.get("kind")
            or existing_ul.get("label")
        ):
            out = dict(existing_ul)
            out["status"] = USAGE_LIMITED_STATUS
            out["label"] = USAGE_LIMITED_LABEL_KO
            out["label_en"] = USAGE_LIMITED_LABEL_EN
            out["provider"] = out.get("provider") or resolved_provider or "generic"
            out["kind"] = out.get("kind") or "usage_limit"
            out["email"] = resolved_email or out.get("email") or None
            out["resets_at"] = resolved_resets or parse_reset_time(out.get("resets_at"), now=now)
            out["message"] = redact_secrets(out.get("message") or USAGE_LIMITED_LABEL_KO)
            return out

        # 2. Hermes backoff state
        backoff_reason = error_or_state.get("backoff_reason")
        if isinstance(backoff_reason, str) and backoff_reason in ("rate_limited", "quota_exceeded"):
            last_err = str(error_or_state.get("last_error") or error_or_state.get("error") or backoff_reason)
            return {
                "status": USAGE_LIMITED_STATUS,
                "label": USAGE_LIMITED_LABEL_KO,
                "label_en": USAGE_LIMITED_LABEL_EN,
                "provider": resolved_provider or "hermes",
                "kind": backoff_reason,
                "email": resolved_email,
                "resets_at": resolved_resets,
                "message": _summarize_message(last_err, backoff_reason),
            }

        # 3. Pre-marked status / status_detail / reason == "usage_limited"
        if (
            error_or_state.get("status") == USAGE_LIMITED_STATUS
            or error_or_state.get("status_detail") == USAGE_LIMITED_STATUS
            or error_or_state.get("reason") == USAGE_LIMITED_STATUS
        ):
            raw_msg = str(
                error_or_state.get("error")
                or error_or_state.get("last_error")
                or error_or_state.get("stderr")
                or error_or_state.get("reason")
                or USAGE_LIMITED_LABEL_KO
            )
            return {
                "status": USAGE_LIMITED_STATUS,
                "label": USAGE_LIMITED_LABEL_KO,
                "label_en": USAGE_LIMITED_LABEL_EN,
                "provider": _infer_provider(raw_msg, resolved_provider, "generic"),
                "kind": "usage_limit",
                "email": resolved_email,
                "resets_at": resolved_resets,
                "message": _summarize_message(raw_msg, "usage_limit"),
            }

        # 4. Inspect candidate text fields inside the dict
        text_parts: list[str] = []
        for k in ("error", "last_error", "stderr", "stdout", "answer", "reason", "why", "message", "detail"):
            v = error_or_state.get(k)
            if isinstance(v, str) and v.strip():
                text_parts.append(v.strip())
        warnings_list = error_or_state.get("warnings")
        if isinstance(warnings_list, (list, tuple)):
            for w in warnings_list:
                if isinstance(w, str) and w.strip():
                    text_parts.append(w.strip())
        if text_parts:
            combined = "\n".join(text_parts)
            matched = classify_usage_limit(
                combined,
                email=resolved_email,
                resets_at=resolved_resets,
                provider=resolved_provider,
                now=now,
            )
            if matched:
                return matched

        # 5. Inspect nested attempts / candidates / node_executions if present
        for list_key in ("attempts", "candidates", "node_executions"):
            items = error_or_state.get(list_key)
            if isinstance(items, list):
                for item in reversed(items):
                    matched = classify_usage_limit(
                        item,
                        email=resolved_email,
                        resets_at=resolved_resets,
                        provider=resolved_provider,
                        now=now,
                    )
                    if matched:
                        return matched
        return None

    if isinstance(error_or_state, (list, tuple)):
        for item in error_or_state:
            matched = classify_usage_limit(
                item,
                email=resolved_email,
                resets_at=resolved_resets,
                provider=resolved_provider,
                now=now,
            )
            if matched:
                return matched
        return None

    if not isinstance(error_or_state, str):
        return None

    text = error_or_state.strip()
    if not text:
        return None

    scrubbed = _NON_USAGE_EXCLUSION_RE.sub(" ", text)
    if not scrubbed.strip():
        return None

    matched_provider: Optional[str] = None
    matched_kind: Optional[str] = None
    for rule_prov, rule_kind, regex in _CLASSIFICATION_RULES:
        if regex.search(scrubbed):
            matched_provider = rule_prov
            matched_kind = rule_kind
            break

    if not matched_kind or not matched_provider:
        return None

    final_provider = _infer_provider(text, resolved_provider, matched_provider)
    final_resets = resolved_resets or parse_reset_time(text, now=now)

    return {
        "status": USAGE_LIMITED_STATUS,
        "label": USAGE_LIMITED_LABEL_KO,
        "label_en": USAGE_LIMITED_LABEL_EN,
        "provider": final_provider,
        "kind": matched_kind,
        "email": resolved_email,
        "resets_at": final_resets,
        "message": _summarize_message(text, matched_kind),
    }


def is_usage_limit_error(error_or_state: Any) -> bool:
    """Return True if error_or_state classifies as a provider usage/rate limit."""
    return classify_usage_limit(error_or_state) is not None


def recorded_time(value: Any) -> Optional[datetime]:
    """시간대 없는 기록은 이 PC의 현지 시각으로 읽고, 읽지 못하면 현재 시각에 맡긴다."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.strip())
        return stamp.astimezone() if stamp.tzinfo is None else stamp
    except (ValueError, OverflowError, OSError):
        return None


def run_usage_limit(
    run_doc: Optional[dict[str, Any]], *, now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """Extract or classify usage-limit details from a run document or summary."""
    if not isinstance(run_doc, dict):
        return None

    if now is None:
        now = recorded_time(run_doc.get("timestamp"))

    existing = run_doc.get("usage_limit")
    if isinstance(existing, dict) and (
        existing.get("status") == USAGE_LIMITED_STATUS or existing.get("kind") or existing.get("label")
    ):
        return classify_usage_limit(run_doc, now=now)

    outcome = run_doc.get("outcome")
    if isinstance(outcome, dict) and isinstance(outcome.get("usage_limit"), dict):
        return classify_usage_limit(outcome["usage_limit"], now=now)

    status = run_doc.get("status")
    if status in ("ok", "completed", "running"):
        return None

    execs = run_doc.get("node_executions")
    if status == "verification_failed" and isinstance(execs, list):
        # 끝까지 돈 run — 한도 초과가 원인일 수 있는 것은 끝내 판정하지 못한 판정자의 마지막 호출뿐이다. 앞 회차에서 회복한 429 가
        # 검증 실패를 한도 초과로 보이게 하지 않는다(D413)
        checkers = {u.get("checker") for u in ((outcome or {}).get("unresolved") or []) if isinstance(u, dict)}
        last = {ex.get("node"): ex for ex in execs if isinstance(ex, dict)}
        execs = [last[c] for c in checkers if c in last]
    if isinstance(execs, list):
        for ex in reversed(execs):
            if not isinstance(ex, dict):
                continue
            if ex.get("status") in ("ok", "completed"):
                continue
            ul = classify_usage_limit(ex, now=now)
            if ul:
                return ul

    nodes = run_doc.get("nodes")
    if isinstance(nodes, dict):
        for nstate in nodes.values():
            if not isinstance(nstate, dict):
                continue
            if nstate.get("status") in ("ok", "completed"):
                continue
            ul = classify_usage_limit(nstate, now=now)
            if ul:
                return ul

    if isinstance(outcome, dict) and outcome.get("error"):
        ul = classify_usage_limit(outcome.get("error"), now=now)
        if ul:
            return ul

    if run_doc.get("error"):
        ul = classify_usage_limit(run_doc.get("error"), now=now)
        if ul:
            return ul

    return None
