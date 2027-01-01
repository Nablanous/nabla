"""모델 카탈로그 — (하네스 × 제공 끝점 × 모델) 조합의 단일 정본 (D487).

`registry/model-catalog.json` 한 파일이 "어느 하네스가 어느 끝점에서 어느 모델을 어떤 강도 · 단가 · 권한 · 과금으로 돌리는가" 의
정본이다. 모델 라인업을 따라가는 도구(24/7 추적기)는 이 파일 한 곳만 고친다. 이 모듈이 하는 일은 넷이다.

1. **읽기 · 검증**(`load` · `validate`) — 파일은 둘이다. 내장 `registry/model-catalog.json` 은 코드와 함께 출하하므로 **코드 트리**에서
   읽는다(설치본의 씨앗 병합을 거치지 않아 앱을 올리면 같이 오른다). 사용자가 화면에서 등록한 끝점은
   `<root>/config/model-endpoints.json` 에 같은 모양으로 쌓이고, 내장 id 는 못 덮는다. 사용자 파일이 깨져도 앱은 선다 —
   깨진 끝점만 건너뛰고 `Catalog.problems` 에 남긴다.
2. **투영**(`project_rows`) — 카탈로그를 기존 `models.json` 행의 모양(`submodels` · `submodel_efforts` · `pricing` ·
   `retire_after` …)으로 바꿔 행에 채운다. 행이 스스로 적은 칸(새로 고침이 쓴 `submodels` 따위)은 이긴다 — 카탈로그는 빈 칸을
   채울 뿐 사용자가 고정한 값을 지우지 않는다. `source: user` 행은 사용자의 정의라 건드리지 않는다. 등록된 끝점은 템플릿 행을
   복제한 **합성 행**으로 나온다(파일에 쓰지 않는다).
3. **판정**(`billing_class` · `endpoint_of`) — 종량 여부와 비-네이티브 끝점인지를 한 곳에서 낸다. 추천 게이트 · 풀 배정 · 비용 계산이
   같은 답을 본다. 하네스가 보고한 비용을 믿어도 되는 행은 없다 - 어느 행이나 비용은 토큰 × 카탈로그 단가뿐이다(`TeamRunner._call_cost`).
4. **끝점 등록**(`register_endpoint` · `delete_endpoint`) — 사용자 파일을 쓴다. 키는 환경변수 **이름**만 받는다. 값은 이 모듈이
   읽지도 쓰지도 않는다(`key_present` 는 비어 있지 않은가만 본다).

단가 단위는 USD / 1M 토큰이다. `null` 은 0 이 아니라 **모른다** 다 — 모르는 단가는 비용도 모른다(`pricing.py`).
조합의 `price` 는 단가 셋(`input` · `cached_input` · `output`)에 긴 프롬프트 구간(`tiers` — 문턱은 벤더 문구대로 `prompt_tokens_over` 초과 ·
`prompt_tokens_at_least` 이상)과 날짜 단계(`steps` — `from` 의 UTC 날짜부터 값 전체를 갈아 끼운다)를 얹을 수 있고, 근거(`note` · `sources` ·
`verified` · `verify_after` 다시 확인할 날)를 함께 든다. 단가를 낼 수 없는 종량 모델은 `null` 대신 까닭을 적은 표지(`status`: `routed` 라우터가 고른 밑 모델의
단가 · `unpublished` 벤더가 안 냈다)를 든다 — 표지도 비용은 모른다. 종량이 아닌 끝점(구독 · 에이전트가 고르는 모델 · 로컬)의 조합은 화면 · API 의 보기에서
단가 칸 자체를 뺀다(`public_view`) — 화면은 토큰당 돈이 나가는 모델에만 단가를 보인다. 비용 계산이 읽는 행의 `pricing` 은 그대로다(로컬 0 원 판정이 그것을 쓴다).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
from datetime import date
from pathlib import Path
from typing import Any, Optional

_log = logging.getLogger("nabla.model_catalog")

SCHEMA = 1
FILE_NAME = "model-catalog.json"
USER_FILE_NAME = "model-endpoints.json"
#: 내장 카탈로그 — 코드 트리의 `registry/`. 시험은 이 모듈 속성을 갈아 끼운다.
BUILTIN_PATH = Path(__file__).resolve().parents[1] / "registry" / FILE_NAME

STATUSES = ("active", "deprecated", "retired")
#: 끝점이 말하는 방언. native = 하네스가 자기 벤더의 서비스에 자기 로그인 · 키로 붙는다(끝점 주소를 우리가 정하지 않는다)
PROTOCOLS = ("native", "anthropic", "openai", "openai_responses", "gemini_interactions")
AUTH_TYPES = ("subscription", "api_key", "none")
ENFORCEMENT = ("enforced", "partial", "prompt-only", "n/a")
PERMISSION_LEVELS = ("plan", "edits", "full")
#: `unverified` 에 적을 수 있는 칸 이름 — 공식 출처로 확인하지 못해 보수적으로 이어 쓴 값이 어느 칸인가
UNVERIFIED_FIELDS = ("efforts", "effort_default", "thinking", "images", "context", "price", "status", "permissions", "metered",
                     "auth_type", "unattended_ok", "model", "cli_id")
#: 벤더 CLI 가 모델마다 붙인 변하지 않는 ID(`cli_id`) 의 꼴 - `--model` 에 그대로 실린다
_CLI_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}")
#: 등록 폼이 받는 하네스 — 끝점을 가리키게 우리가 배선한 것만(`harnesses.<id>.custom_endpoints`)
DEFAULT_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
#: 단가 대신 적는 까닭 — `routed` 는 라우터가 고른 밑 모델의 단가로 매겨 고정 단가가 없다, `unpublished` 는 벤더가 단가를 내지 않았다. 둘 다 비용은 모른다
PRICE_STATUSES = ("routed", "unpublished")
_RATE_FIELDS = ("input", "cached_input", "output")
#: 단가의 근거 칸 — 출처 · 확인한 날 · 다시 확인할 날 · 사람이 읽는 메모
_PRICE_META = ("note", "sources", "verified", "verify_after")
#: 긴 프롬프트 구간의 문턱 — 벤더 문구를 그대로 옮긴다: 초과(`>`) · 이상(`>=`)
_TIER_LIMITS = ("prompt_tokens_over", "prompt_tokens_at_least")

_ENDPOINT_ID = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
#: Windows 가 폴더 이름으로 못 쓰는 장치 이름 - 끝점 id 는 `config/endpoints/<id>/` 폴더가 되므로 이 이름이면 첫 호출이 폴더를 못 만들어 깨진다
RESERVED_IDS = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))})
_ROW_ID = re.compile(r"^[A-Za-z0-9가-힣][A-Za-z0-9가-힣_\-.]{0,79}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
#: 투영이 행에 채우는 계산 칸 — 사용자 입력으로는 받지 않는다(`storage.validate_model_entry`)
COMPUTED_KEYS = ("catalog", "endpoint")
#: 합성 행을 템플릿에서 복제할 때 옮기는 칸 — 나머지(`dynamic_workflow` · `auth_file` · 구독 전용 칸)는 벤더 구독의 것이라 뺀다
_TEMPLATE_KEYS = ("interface", "adapter", "command", "tier", "strengths", "supports_session", "agentic")
_LOCK = threading.RLock()


# ── 읽기 · 검증 ────────────────────────────────────────────────────────────
def _iso(value: Any) -> bool:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _url_ok(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://")) and len(value) <= 500


def url_problem(value: Any) -> Optional[str]:
    """끝점 주소(`base_url`)로 쓸 수 있는가 — 아니면 사용자가 읽는 사유(영어). 키가 주소에 실리거나 평문으로 나가는 모양을 막는다:
    `user:key@host` · 쿼리 · 조각은 거절하고, 이 컴퓨터(루프백)가 아닌 주소는 https 만 받는다(키가 암호화 없이 나가지 않게).
    화면의 `endpointForm.urlProblem` 이 같은 규칙으로 미리 알린다."""
    from urllib.parse import urlsplit

    if not _url_ok(value):
        return "base_url must start with http:// or https://"
    if re.search(r"[\s\x00-\x1f]", value):
        return "base_url must not contain spaces or control characters"
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port                                                       # 숫자가 아닌 포트는 여기서 ValueError
    except ValueError:
        return "base_url is not a valid address"
    if not host:
        return "base_url needs a host name"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "base_url must not contain credentials - put the key in the environment variable named by api_key_env"
    if parts.query or parts.fragment:
        return "base_url must not contain a query string or a fragment - put the key in the environment variable named by api_key_env"
    if parts.scheme == "http" and host.lower() not in _LOOPBACK:
        return "An address that is not on this computer must use https:// - the key would be sent unencrypted"
    return None


#: 다른 서비스의 자격이라 끝점 키로 지목할 수 없는 이름 - 구독 · 다른 하네스 · 개발 도구의 토큰이 이 끝점의 주소로 실려 나가지 않게. 이름을 다 셀 수는 없어서
#: `key_host_problem` 이 "알려진 제공자의 키는 그 제공자의 주소로만" 을 따로 건다.
FOREIGN_SECRET_PREFIXES = ("ANTHROPIC_", "CLAUDE_", "AWS_", "GITHUB_", "GH_", "GITLAB_", "NPM_", "PYPI_", "SLACK_", "SUPABASE_", "VERCEL_", "STRIPE_",
                           "DOCKER_", "KUBE")
FOREIGN_SECRET_NAMES = frozenset({"GOOGLE_APPLICATION_CREDENTIALS", "SSH_AUTH_SOCK", "OP_SERVICE_ACCOUNT_TOKEN"})


def key_name_rules() -> dict[str, Any]:
    """키 변수 이름으로 쓸 수 없는 이름의 규칙 - 화면(`endpointForm.keyNameProblem`)이 같은 판정을 미리 내도록 API 가 싣는다(두 벌의 표를 두지 않는다).
    시스템 · Nabla 가 읽는 이름(`credentials` 의 표), Nabla 소유 이름, 다른 서비스의 자격 이름."""
    from backend import credentials
    from backend.env import ALWAYS_PRIVATE, OWNED_PREFIXES

    return {
        "prefixes": sorted({*credentials._DENY_PREFIX, *OWNED_PREFIXES, *FOREIGN_SECRET_PREFIXES}),
        "names": sorted({*credentials._DENY, *ALWAYS_PRIVATE, *FOREIGN_SECRET_NAMES}),
        "python": True,                       # `PYTHON...` 은 인터프리터가 읽는다 - 정규식은 `credentials._PYTHON_RE` 와 같다
    }


def env_name_problem(name: Any) -> Optional[str]:
    """키 변수 **이름**으로 쓸 수 있는가 - 아니면 사용자가 읽는 사유. 값처럼 보이는 문자열(`sk-…`)은 이름 규칙에서 걸린다. Nabla 가 쥔 비밀의 이름은 받지 않는다:
    알림 채널 비밀(`NOTIFY_*`)과 항상 비공개인 이름(DB 주소 · API 토큰 …) - 받으면 그 값이 이 끝점의 호스트로 실려 나간다. **모든** 끝점 선언(내장 · 사용자)에 걸리는
    최소 규칙이고, 사용자가 적는 이름에는 `user_key_name_problem` 이 더 걸린다."""
    from backend.env import is_private_name

    if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
        return "api_key_env must be an environment variable NAME such as MY_GATEWAY_KEY (letters, digits, _), never the key itself"
    if is_private_name(name):
        return f"api_key_env cannot name {name}: it is a Nabla-owned secret"
    return None


def user_key_name_problem(name: Any) -> Optional[str]:
    """사용자가 적은 키 변수 이름의 사유 - `env_name_problem` 에 더해 시스템 · 하네스가 읽는 이름(`credentials.is_reserved` - 판정은 키 저장 폼과 한 곳이다)과 다른
    서비스의 자격(`FOREIGN_SECRET_*` - 구독 · 개발 도구 토큰)을 받지 않는다. 받으면 그 값이 사용자가 적은 주소로 실려 나간다. 내장 끝점이 자기 제공자의 변수(`ANTHROPIC_API_KEY` 따위)를
    선언하는 것은 이 규칙 밖이다."""
    from backend import credentials

    why = env_name_problem(name)
    if why:
        return why
    if credentials.is_reserved(name):
        return f"api_key_env cannot name {name}: the system, Nabla or the vendor's own sign-in reads it"
    if name.startswith(FOREIGN_SECRET_PREFIXES) or name in FOREIGN_SECRET_NAMES:
        return f"api_key_env cannot name {name}: it belongs to another service's credentials - use a variable of its own for this provider's key"
    return None


def _host(url: Any) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def known_key_hosts(catalog: Optional["Catalog"] = None) -> dict[str, list[str]]:
    """알려진 제공자의 키 변수 이름 → 그 키가 갈 수 있는 호스트들. 내장 끝점(카탈로그)과 HTTP 폼의 프로바이더 프리셋(`providers_api.PROVIDERS`)에서 나온다 -
    `OPENAI_API_KEY` 를 다른 주소의 게이트웨이 키로 지목해 OpenAI 키가 그 주소로 실려 나가는 실수를 막는 표다."""
    cat = catalog if catalog is not None else load(use_user=False)
    out: dict[str, set[str]] = {}
    for e in cat.endpoints.values():
        if e.get("origin", "builtin") == "builtin" and e.get("api_key_env") and e.get("base_url"):
            out.setdefault(e["api_key_env"], set()).add(_host(e["base_url"]))
    try:
        from backend import providers_api

        for p in providers_api.PROVIDERS.values():
            if p.get("api_key_env") and p.get("base_url"):
                out.setdefault(p["api_key_env"], set()).add(_host(p["base_url"]))
    except Exception:  # noqa: BLE001 - 프리셋 표를 못 읽어도 카탈로그의 표만으로 걸린다
        pass
    return {k: sorted(h for h in v if h) for k, v in out.items()}


def key_host_problem(name: Optional[str], base_url: Any, catalog: Optional["Catalog"] = None) -> Optional[str]:
    """알려진 제공자의 키 변수를 그 제공자의 것이 아닌 주소에 쓰려 하면 사유. 같은 호스트(자기 키를 자기 서비스에)면 None."""
    hosts = known_key_hosts(catalog).get(name or "")
    host = _host(base_url)
    if hosts and host not in hosts:
        return (f"api_key_env cannot name {name}: it holds the key of {', '.join(hosts)}, which would be sent to {host or 'this address'} - "
                "use a variable of its own for this endpoint's key")
    return None


def default_key_env(name: str, base_url: Any) -> Optional[str]:
    """키 이름을 적지 않은 API 행이 쓸 기본 키 변수 - 그 키의 제공자 자신의 https 주소일 때만 `name`, 아니면 None. 다른 주소의 행은 적지 않았으면 키가 없는
    행이다: 등록 폼이 그렇게 말하고(`No key needed`) 번들의 검토 창에도 키가 보이지 않으므로, 여기서 제 키를 실으면 사람이 모르는 사이에 그 주소로 나간다.
    모르는 이름이나 표를 못 읽은 때도 None 이다."""
    own = isinstance(base_url, str) and base_url.lower().startswith("https://") and _host(base_url) in known_key_hosts().get(name, ())
    return name if own else None


def _num_or_none(value: Any) -> bool:
    return value is None or (isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0)


def _check_peak(peak: Any, where: str, errs: list[str]) -> None:
    if peak is None:
        return
    if not isinstance(peak, dict):
        errs.append(f"{where}: peak must be an object")
        return
    mult = peak.get("multiplier")
    if not (isinstance(mult, (int, float)) and not isinstance(mult, bool) and mult > 0):
        errs.append(f"{where}: peak.multiplier must be a positive number")
    wins = peak.get("utc_windows")
    if not (isinstance(wins, list) and wins and all(
            isinstance(w, list) and len(w) == 2 and all(isinstance(t, str) and re.fullmatch(r"\d{2}:\d{2}", t) for t in w)
            for w in wins)):
        errs.append(f"{where}: peak.utc_windows must be a list of [HH:MM, HH:MM] pairs")
    days = peak.get("weekdays")
    if days is not None and not (isinstance(days, list) and all(isinstance(d, int) and 0 <= d <= 6 for d in days)):
        errs.append(f"{where}: peak.weekdays must be a list of 0..6")


def _check_sources(obj: dict, where: str, errs: list[str]) -> None:
    sources = obj.get("sources")
    if sources is not None and not (isinstance(sources, list) and all(_url_ok(s) for s in sources)):
        errs.append(f"{where}: sources must be a list of http(s) URLs")
    verified = obj.get("verified")
    if verified is not None and not _iso(verified):
        errs.append(f"{where}: verified must be an ISO date (YYYY-MM-DD) or null")
    unver = obj.get("unverified")
    if unver is not None and not (isinstance(unver, list) and all(isinstance(u, str) and u in UNVERIFIED_FIELDS for u in unver)):
        errs.append(f"{where}: unverified must list field names from {', '.join(UNVERIFIED_FIELDS)}")


def _rate_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def _rates_ok(obj: dict) -> bool:
    """입력 · 출력이 수이고 캐시 단가는 수이거나 비었다 — 구간 · 단계 한 줄이 비용을 지을 수 있는 모양인가."""
    return _rate_num(obj.get("input")) and _rate_num(obj.get("output")) and _num_or_none(obj.get("cached_input"))


def _check_tiers(tiers: Any, where: str, errs: list[str], *, allow_empty: bool = False) -> None:
    """긴 프롬프트 구간 — 구간마다 문턱 하나(초과 · 이상, 양의 토큰 수)와 단가 셋이고, 문턱은 구간마다 올라간다."""
    if not isinstance(tiers, list) or (not tiers and not allow_empty):
        errs.append(f"{where}: price tiers must be a non-empty list")
        return
    floor_before: Optional[int] = None
    for i, t in enumerate(tiers, 1):
        at = f"{where}: price tier #{i}"
        if not (isinstance(t, dict) and set(t) <= {*_TIER_LIMITS, *_RATE_FIELDS}):
            errs.append(f"{at} must be {{prompt_tokens_over or prompt_tokens_at_least, input, cached_input, output}}")
            continue
        limits = [k for k in _TIER_LIMITS if k in t]
        n = t[limits[0]] if len(limits) == 1 else None
        if not (isinstance(n, int) and not isinstance(n, bool) and n > 0):
            errs.append(f"{at} needs exactly one threshold - prompt_tokens_over (>) or prompt_tokens_at_least (>=) - as a positive token count")
            continue
        if not _rates_ok(t):
            errs.append(f"{at}: input and output must be USD per 1M tokens (cached_input may be null)")
        floor = n + 1 if limits[0] == "prompt_tokens_over" else n
        if floor_before is not None and floor <= floor_before:
            errs.append(f"{at}: each tier must start at a longer prompt than the one before")
        floor_before = floor


def _check_steps(steps: Any, tiered: bool, where: str, errs: list[str]) -> None:
    """날짜 단계 — 단계마다 시작 날짜(UTC)와 값 전체(단가 셋 · 구간)이고 날짜 순이다. 맨 위에 구간이 있으면 단계도 자기 구간을 적어야 한다 — 단계는 값을
    통째로 갈아 끼우므로 안 적은 구간은 그 날부터 사라진다(끝났으면 `[]` 이라고 쓴다)."""
    if not (isinstance(steps, list) and steps):
        errs.append(f"{where}: price steps must be a non-empty list")
        return
    day_before: Optional[str] = None
    for i, s in enumerate(steps, 1):
        at = f"{where}: price step #{i}"
        if not (isinstance(s, dict) and set(s) <= {"from", *_RATE_FIELDS, "tiers"}):
            errs.append(f"{at} must be {{from, input, cached_input, output, tiers}}")
            continue
        if not _iso(s.get("from")):
            errs.append(f"{at}: from must be an ISO date (YYYY-MM-DD, the UTC day the price starts)")
            continue
        if not _rates_ok(s):
            errs.append(f"{at}: input and output must be USD per 1M tokens (cached_input may be null)")
        if "tiers" in s:
            _check_tiers(s["tiers"], at, errs, allow_empty=True)
        elif tiered:
            errs.append(f"{at} must list its own tiers ([] when the long-prompt price ends) - a step replaces the whole price")
        if day_before is not None and s["from"] <= day_before:
            errs.append(f"{at}: steps must be in date order, one per day")
        day_before = s["from"]


def _check_price(price: Any, where: str, errs: list[str]) -> None:
    """조합의 `price` — `null`(모름) · 단가 셋(+ 구간 · 단계 · 근거) · 단가 대신 까닭을 적은 표지(`status`) 셋 중 하나다."""
    if price is None:
        return
    shape = (f"{where}: price must be {{input, cached_input, output}} in USD per 1M tokens (null = unknown) with optional tiers, steps, "
             f"note, sources, verified and verify_after - or a marker {{status, note, sources, verified, verify_after}}")
    if not isinstance(price, dict):
        errs.append(shape)
        return
    if "status" in price:
        if price["status"] not in PRICE_STATUSES:
            errs.append(f"{where}: price status must be one of {', '.join(PRICE_STATUSES)}")
        if not set(price) <= {"status", *_PRICE_META}:
            errs.append(f"{where}: a price marker carries no rates, tiers or steps - the cost of this model stays unknown")
        if not (isinstance(price.get("note"), str) and price["note"].strip()):
            errs.append(f"{where}: a price marker needs a note that says why there is no price")
    elif not (set(price) <= {*_RATE_FIELDS, "tiers", "steps", *_PRICE_META} and all(_num_or_none(price.get(k)) for k in _RATE_FIELDS)):
        errs.append(shape)
        return
    else:
        based = _rate_num(price.get("input")) and _rate_num(price.get("output"))
        if "tiers" in price:
            if not based:
                errs.append(f"{where}: price tiers need the base input and output price")
            _check_tiers(price["tiers"], where, errs)
        if "steps" in price:
            if not based:
                errs.append(f"{where}: dated price steps need the base input and output price")
            _check_steps(price["steps"], "tiers" in price, where, errs)
    note = price.get("note")
    if note is not None and not (isinstance(note, str) and note.strip()):
        errs.append(f"{where}: price note must be a non-empty string")
    _check_sources({k: price.get(k) for k in ("sources", "verified")}, f"{where} price", errs)
    after = price.get("verify_after")
    if after is not None and not _iso(after):
        errs.append(f"{where}: price verify_after must be an ISO date (YYYY-MM-DD)")


def _check_endpoint(eid: str, e: Any, errs: list[str]) -> None:
    where = f"endpoint '{eid}'"
    if not _ENDPOINT_ID.fullmatch(eid or ""):
        errs.append(f"{where}: id must be lowercase letters, digits and - only, starting with a letter")
    elif eid in RESERVED_IDS:
        errs.append(f"{where}: '{eid}' is a reserved device name on Windows - pick another id")
    if not isinstance(e, dict):
        errs.append(f"{where}: must be an object")
        return
    if not (isinstance(e.get("label"), str) and e["label"].strip()):
        errs.append(f"{where}: label is required")
    protocol, auth = e.get("protocol"), e.get("auth_type")
    if protocol not in PROTOCOLS:
        errs.append(f"{where}: protocol must be one of {', '.join(PROTOCOLS)}")
    if auth not in AUTH_TYPES:
        errs.append(f"{where}: auth_type must be one of {', '.join(AUTH_TYPES)}")
    metered, unattended = e.get("metered"), e.get("unattended_ok")
    unver = e.get("unverified") or []
    if not isinstance(metered, bool) and not (metered is None and "metered" in unver):
        errs.append(f"{where}: metered must be true or false")
    if not isinstance(unattended, bool) and not (unattended is None and "unattended_ok" in unver):
        errs.append(f"{where}: unattended_ok must be true or false")
    base, key_env = e.get("base_url"), e.get("api_key_env")
    if protocol == "native":
        if base is not None:
            errs.append(f"{where}: a native endpoint has no base_url (the harness reaches its own vendor)")
        if key_env is not None:
            errs.append(f"{where}: a native endpoint has no api_key_env")
    elif protocol in PROTOCOLS:
        why = url_problem(base)
        if why:
            errs.append(f"{where}: {why}")
    if key_env is not None:
        why = env_name_problem(key_env)
        if why:
            errs.append(f"{where}: {why}")
    if auth == "subscription":
        # 구독은 사람이 쓰는 도구에 묶인 쿼터다 — 사람 없이 24시간 돌리는 자동화용이 아니다(공급자 약관의 취지)
        if unattended is not False:
            errs.append(f"{where}: a subscription is not intended for 24/7 unattended automation — unattended_ok must be false")
        if metered is not False and "metered" not in unver:
            errs.append(f"{where}: a subscription is not metered")
        if key_env is not None:
            errs.append(f"{where}: a subscription endpoint takes no api_key_env")
    if auth == "api_key" and protocol != "native" and not key_env:
        errs.append(f"{where}: api_key auth needs api_key_env (the variable NAME that holds the key)")
    if metered is True and auth != "api_key":
        errs.append(f"{where}: a metered endpoint authenticates with an API key")
    _check_peak(e.get("peak"), where, errs)
    hp = e.get("harness_providers")
    if hp is not None and not (isinstance(hp, dict) and all(isinstance(k, str) and isinstance(v, str) and v for k, v in hp.items())):
        errs.append(f"{where}: harness_providers must map a harness name to the provider name that harness uses")
    aliases = e.get("effort_aliases")
    if aliases is not None and not (isinstance(aliases, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items())):
        errs.append(f"{where}: effort_aliases must map effort names to effort names")
    _check_sources(e, where, errs)


def _check_image_tokens(eid: str, e: dict, errs: list[str]) -> None:
    # 그 끝점에서 그림 한 장이 쓰는 입력 토큰의 위 끝(D585) — 벤더 문서가 밝힌 값만 적는다. 없으면 비용 문이 모두에 같은 상한(`inline_images.TOKEN_CEILING`)을 쓴다
    value = e.get("image_tokens")
    if value is not None and not (isinstance(value, int) and not isinstance(value, bool) and value > 0):
        errs.append(f"endpoint {eid}: image_tokens must be a positive token count or null")


def _check_harness(hid: str, h: Any, endpoints: dict, errs: list[str]) -> None:
    where = f"harness '{hid}'"
    if not _ENDPOINT_ID.fullmatch(hid or ""):
        errs.append(f"{where}: id must be lowercase letters, digits and - only, starting with a letter")
    if not isinstance(h, dict):
        errs.append(f"{where}: must be an object")
        return
    if not (isinstance(h.get("label"), str) and h["label"].strip()):
        errs.append(f"{where}: label is required")
    eps = h.get("endpoints")
    if not (isinstance(eps, list) and eps and all(isinstance(x, str) for x in eps)):
        errs.append(f"{where}: endpoints must list at least one endpoint id")
        eps = []
    for x in eps:
        e = endpoints.get(x)
        if e is None:
            errs.append(f"{where}: endpoint '{x}' is not defined")
        elif isinstance(e, dict) and e.get("protocol") != "native" and e.get("protocol") not in (h.get("protocols") or []):
            errs.append(f"{where}: endpoint '{x}' speaks {e.get('protocol')}, which this harness cannot be pointed at")
    rows = h.get("rows")
    if not isinstance(rows, dict):
        errs.append(f"{where}: rows must map models.json row ids to endpoint ids")
        rows = {}
    for rid, eid in rows.items():
        if not _ROW_ID.fullmatch(str(rid)) or ".." in str(rid):
            errs.append(f"{where}: row id '{rid}' is not a valid id")
        if eid not in eps:
            errs.append(f"{where}: row '{rid}' uses endpoint '{eid}', which the harness does not list")
    protocols = h.get("protocols")
    if protocols is not None and not (isinstance(protocols, list) and all(p in PROTOCOLS and p != "native" for p in protocols)):
        errs.append(f"{where}: protocols must list non-native dialects ({', '.join(p for p in PROTOCOLS if p != 'native')})")
    if h.get("custom_endpoints"):
        if h.get("template") not in rows:
            errs.append(f"{where}: template must name one of its rows")
        if not (isinstance(protocols, list) and protocols):
            errs.append(f"{where}: a harness that takes custom endpoints must list the dialects it can be pointed at")
    if "permissions" in h:
        errs.append(f"{where}: permissions are not stored here — they come from the adapter that runs the harness")
    _check_sources(h, where, errs)


def _check_combo(i: int, c: Any, doc: dict, seen: set, errs: list[str]) -> None:
    if not isinstance(c, dict):
        errs.append(f"combo #{i}: must be an object")
        return
    hid, eid, model = c.get("harness"), c.get("endpoint"), c.get("model")
    where = f"combo {hid}/{eid}/{model}"
    h = doc["harnesses"].get(hid)
    if h is None:
        errs.append(f"{where}: harness is not defined")
        return
    if eid not in doc["endpoints"]:
        errs.append(f"{where}: endpoint is not defined")
    elif eid not in (h.get("endpoints") or []):
        errs.append(f"{where}: the harness does not list this endpoint")
    if not (isinstance(model, str) and model.strip() and len(model) <= 120 and not re.search(r"[\x00-\x1f]", model)):
        errs.append(f"{where}: model must be a non-empty name")
        return
    key = (hid, eid, model)
    if key in seen:
        errs.append(f"{where}: duplicate combo")
    seen.add(key)
    status = c.get("status")
    if status not in STATUSES:
        errs.append(f"{where}: status must be one of {', '.join(STATUSES)}")
    if "discovery_only" in c and not isinstance(c["discovery_only"], bool):
        errs.append(f"{where}: discovery_only must be a boolean")
    retires = c.get("retires_on")
    if retires is not None and not _iso(retires):
        errs.append(f"{where}: retires_on must be an ISO date or null")
    if status == "retired" and retires is None:
        errs.append(f"{where}: a retired model needs retires_on (the day it ended)")
    efforts = c.get("efforts")
    ladder = doc.get("efforts") or list(DEFAULT_EFFORTS)
    if efforts is not None:
        if not (isinstance(efforts, list) and all(isinstance(x, str) for x in efforts) and len(set(efforts)) == len(efforts)):
            errs.append(f"{where}: efforts must be a list of unique effort names, or null for unknown")
        else:
            bad = [x for x in efforts if x not in ladder]
            if bad:
                errs.append(f"{where}: efforts {bad} are not in the catalog's effort vocabulary")
    default = c.get("effort_default")
    if default is not None and not (isinstance(efforts, list) and default in efforts):
        errs.append(f"{where}: effort_default must be one of its efforts")
    if c.get("thinking") not in (True, False, None):
        errs.append(f"{where}: thinking must be true, false or null (unknown)")
    if c.get("images") not in (True, False, None):
        # 그 모델이 요청 본문에 실린 그림을 읽는가(D585) — 벤더의 모델 문서가 이미지 입력을 적었을 때만 true 다. null 은 모른다이고 받지 않는 것으로 다룬다
        errs.append(f"{where}: images must be true, false or null (unknown)")
    ctx = c.get("context")
    if ctx is not None and not (isinstance(ctx, int) and not isinstance(ctx, bool) and ctx > 0):
        errs.append(f"{where}: context must be a positive token count or null")
    _check_price(c.get("price"), where, errs)
    sup = c.get("superseded_by")
    if sup is not None and not (isinstance(sup, str) and sup != model):
        errs.append(f"{where}: superseded_by must name another model")
    note = c.get("billing_note")
    if note is not None and not (isinstance(note, str) and note.strip()):
        errs.append(f"{where}: billing_note must be a non-empty string or null")
    rows = c.get("rows")
    if rows is not None:
        valid = [r for r, e in (h.get("rows") or {}).items() if e == eid]
        if not (isinstance(rows, list) and rows and all(r in valid for r in rows)):
            errs.append(f"{where}: rows must be a subset of the harness rows that use this endpoint ({', '.join(valid) or 'none'})")
    label = c.get("label")
    if label is not None and not (isinstance(label, str) and label.strip()):
        errs.append(f"{where}: label must be a non-empty string or null")
    cli_id = c.get("cli_id")
    if cli_id is not None:
        if not (isinstance(cli_id, str) and _CLI_ID.fullmatch(cli_id)):
            errs.append(f"{where}: cli_id must be the id the vendor CLI takes for this model, or null")
        elif (hid, eid, "cli_id", cli_id) in seen:
            errs.append(f"{where}: cli_id '{cli_id}' already belongs to another model")
        else:
            seen.add((hid, eid, "cli_id", cli_id))
    _check_sources(c, where, errs)


def validate(doc: Any) -> list[str]:
    """카탈로그 문서 검증 — 오류 문자열 목록(빈 리스트 = 통과). 문구는 사용자가 읽을 수 있어 영어다."""
    errs: list[str] = []
    if not isinstance(doc, dict):
        return ["the catalog must be an object"]
    if doc.get("schema") != SCHEMA:
        errs.append(f"schema must be {SCHEMA}")
    if doc.get("updated") is not None and not _iso(doc.get("updated")):
        errs.append("updated must be an ISO date")
    ladder = doc.get("efforts")
    if ladder is not None and not (isinstance(ladder, list) and ladder and all(isinstance(x, str) for x in ladder)):
        errs.append("efforts must list the effort vocabulary, lowest first")
    for key in ("endpoints", "harnesses"):
        if not isinstance(doc.get(key), dict):
            errs.append(f"{key} must be an object")
    if not isinstance(doc.get("combos"), list):
        errs.append("combos must be a list")
    if errs:
        return errs
    for eid, e in doc["endpoints"].items():
        _check_endpoint(eid, e, errs)
        if isinstance(e, dict):
            _check_image_tokens(eid, e, errs)
    owner: dict[str, str] = {}
    for hid, h in doc["harnesses"].items():
        _check_harness(hid, h, doc["endpoints"], errs)
        rows_of = h.get("rows") if isinstance(h, dict) and isinstance(h.get("rows"), dict) else {}
        for rid in rows_of:
            if rid in owner:
                errs.append(f"row '{rid}' belongs to both '{owner[rid]}' and '{hid}'")
            owner[rid] = hid
    seen: set = set()
    for i, c in enumerate(doc["combos"]):
        _check_combo(i, c, doc, seen, errs)
    # 대체 관계 — 같은 (하네스, 끝점) 안의 현행 모델을 가리켜야 하고 사슬이 없어야 한다
    by_pair: dict[tuple, dict[str, dict]] = {}
    for c in doc["combos"]:
        if isinstance(c, dict):
            by_pair.setdefault((c.get("harness"), c.get("endpoint")), {})[c.get("model")] = c
    for models in by_pair.values():
        for name, c in models.items():
            newer = c.get("superseded_by")
            if not isinstance(newer, str):
                continue
            target = models.get(newer)
            if target is None:
                errs.append(f"combo {c.get('harness')}/{c.get('endpoint')}/{name}: superseded_by '{newer}' is not a model of the same endpoint")
            elif target.get("status") == "retired" or target.get("superseded_by"):
                errs.append(f"combo {c.get('harness')}/{c.get('endpoint')}/{name}: superseded_by '{newer}' must be a current build (no chains)")
    return errs


class Catalog:
    """읽은 카탈로그(내장 + 사용자 끝점) — 인덱스와 해석된 조합. `doc` 은 합친 문서이고 `problems` 는 건너뛴 사용자 끝점의 사유다."""

    def __init__(self, doc: dict[str, Any], problems: Optional[list[str]] = None):
        self.doc = doc
        self.problems = list(problems or [])
        self.endpoints: dict[str, dict] = doc.get("endpoints") or {}
        self.harnesses: dict[str, dict] = doc.get("harnesses") or {}
        self.combos: list[dict] = doc.get("combos") or []
        self.efforts: list[str] = list(doc.get("efforts") or DEFAULT_EFFORTS)
        self._link: dict[str, tuple[str, str]] = {}
        for hid, h in self.harnesses.items():
            for rid, eid in (h.get("rows") or {}).items():
                self._link.setdefault(rid, (hid, eid))
        self._by_row: dict[str, list[dict]] = {}

    @property
    def empty(self) -> bool:
        return not self.harnesses

    def link(self, row_id: Any) -> Optional[tuple[str, str]]:
        """models.json 행 id → (하네스 id, 끝점 id). 카탈로그가 모르는 행이면 None."""
        return self._link.get(row_id) if isinstance(row_id, str) else None

    def resolve(self, c: dict) -> dict[str, Any]:
        """조합 한 줄 → 하네스 · 끝점이 물려주는 칸까지 채운 해석본. 화면 · API · 투영이 읽는 모양이다."""
        h, e = self.harnesses[c["harness"]], self.endpoints[c["endpoint"]]
        rows = c.get("rows") or [r for r, eid in (h.get("rows") or {}).items() if eid == c["endpoint"]]
        return {
            "id": f"{c['harness']}/{c['endpoint']}/{c['model']}",
            "harness": c["harness"], "endpoint": c["endpoint"], "model": c["model"],
            "label": c.get("label"), "cli_id": c.get("cli_id"), "status": c.get("status", "active"), "retires_on": c.get("retires_on"),
            **({"discovery_only": True} if c.get("discovery_only") else {}),
            "superseded_by": c.get("superseded_by"), "billing_note": c.get("billing_note"),
            "efforts": list(c["efforts"]) if isinstance(c.get("efforts"), list) else None,
            "effort_default": c.get("effort_default"), "thinking": c.get("thinking"), "images": c.get("images"), "context": c.get("context"),
            "price": _price(c.get("price")),
            "auth_type": e.get("auth_type"), "metered": e.get("metered"), "unattended_ok": e.get("unattended_ok"),
            "rows": list(rows), "origin": c.get("origin", "builtin"),
            "sources": list(c.get("sources") or e.get("sources") or h.get("sources") or []),
            "verified": c.get("verified") or e.get("verified") or h.get("verified"),
            "unverified": list(c.get("unverified") or []),
        }

    def row_combos(self, row_id: str) -> list[dict[str, Any]]:
        """이 행이 보이는 조합(해석본) — 파일 순서. 은퇴한 것도 든다(호출부가 거른다)."""
        hit = self._by_row.get(row_id)
        if hit is not None:
            return hit
        link = self.link(row_id)
        out: list[dict[str, Any]] = []
        if link is not None:
            hid, eid = link
            for c in self.combos:
                if c.get("harness") == hid and c.get("endpoint") == eid and (not c.get("rows") or row_id in c["rows"]):
                    out.append(self.resolve(c))
        self._by_row[row_id] = out
        return out

    def combo(self, harness: str, endpoint: str, model: str) -> Optional[dict[str, Any]]:
        for c in self.combos:
            if c.get("harness") == harness and c.get("endpoint") == endpoint and c.get("model") == model:
                return self.resolve(c)
        return None


def _price(raw: Any) -> Optional[dict[str, Any]]:
    """조합 단가의 해석본 — 단가 셋은 늘 세 칸이고(모르면 null), 구간 · 단계 · 근거는 적힌 것만 옮긴다. 단가 대신 까닭을 적은 표지는 단가 칸 없이 그대로다."""
    if not isinstance(raw, dict):
        return None
    if "status" in raw:
        return {k: copy.deepcopy(raw[k]) for k in ("status", *_PRICE_META) if k in raw}
    out: dict[str, Any] = {k: raw.get(k) for k in _RATE_FIELDS}
    out.update({k: copy.deepcopy(raw[k]) for k in ("tiers", "steps", *_PRICE_META) if k in raw})
    return out


def _without_price(view: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in view.items() if k != "price"}
    if isinstance(out.get("unverified"), list):
        out["unverified"] = [u for u in out["unverified"] if u != "price"]
    return out


def public_view(combo: dict[str, Any]) -> dict[str, Any]:
    """화면 · API 가 받는 조합 보기(해석본 — `metered` 칸이 든다) — 종량이 아닌 끝점(구독 · 에이전트가 고르는 모델 · 로컬)이면 단가 칸을 통째로 빼고
    `unverified` 의 `price` 도 지운다. 화면은 토큰당 돈이 나가는 모델에만 단가를 보인다(0 원 · 모름 · 자리 표시 없이). 비용 계산은 이 보기가 아니라 행의
    `pricing` 을 읽는다."""
    return combo if combo.get("metered") is True else _without_price(combo)


def _user_path() -> Path:
    from backend import storage

    return storage.root() / "config" / USER_FILE_NAME


_cache: dict[tuple, "Catalog"] = {}
_EMPTY: dict[str, Any] = {"schema": SCHEMA, "endpoints": {}, "harnesses": {}, "combos": []}


def _remember(key: tuple, cat: "Catalog") -> "Catalog":
    # 파일이 바뀌면 키(mtime · 크기)가 바뀐다 — 옛 키는 버려 캐시가 자라지 않게 한다
    _cache.clear()
    _cache[key] = cat
    return cat


def _stat_key(*paths: Path) -> tuple:
    out = []
    for p in paths:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _merge_user(builtin: dict, user: Any, problems: list[str]) -> dict:
    """내장 문서에 사용자 끝점을 하나씩 얹는다 - 검증을 못 지난 끝점은 건너뛰고 사유만 남긴다(깨진 한 칸이 앱을 막지 않게). **예외 0**: 모양이 통째로 틀린
    파일은 내장 문서 그대로이고 사유만 남는다.

    파일이 정하는 것은 주소 · 키 이름 · 라벨 · 모델뿐이다. 종량 · 인증 방식 · 프로토콜 · 출처는 읽지 않고 등록 때와 같은 함수(`_user_endpoint` · `_user_combo`)가 다시 정한다.
    하네스 연결은 정규 행 id(`<하네스>-<끝점>`) 하나만 받고 내장 행의 연결은 덮지 못한다 - 손으로 고친 파일이 주 구독 행을 사용자 끝점으로 돌릴 수 없다."""
    doc = copy.deepcopy(builtin)
    if not isinstance(user, dict):
        if user is not None:
            problems.append("config/model-endpoints.json is not an object; ignored")
        return doc
    try:
        return _merge_user_inner(doc, user, problems)
    except Exception as exc:  # noqa: BLE001 - 어떤 모양의 파일이든 앱을 막지 않는다
        problems.append(f"config/model-endpoints.json is malformed ({exc.__class__.__name__}); ignored")
        return copy.deepcopy(builtin)


def _merge_user_inner(doc: dict, user: dict, problems: list[str]) -> dict:
    eps = user.get("endpoints") if isinstance(user.get("endpoints"), dict) else {}
    combos = [c for c in (user.get("combos") if isinstance(user.get("combos"), list) else []) if isinstance(c, dict)]
    hrows = user.get("harnesses") if isinstance(user.get("harnesses"), dict) else {}
    for eid, raw in eps.items():
        try:
            if not isinstance(raw, dict):
                problems.append(f"endpoint '{eid}': must be an object; skipped")
                continue
            if eid in doc["endpoints"]:
                problems.append(f"endpoint '{eid}': the id belongs to a built-in endpoint; skipped")
                continue
            hid = next((h for h, spec in hrows.items() if h in doc["harnesses"] and isinstance(spec, dict) and isinstance(spec.get("rows"), dict)
                        and spec["rows"].get(f"{h}-{eid}") == eid), None)
            if hid is None:
                problems.append(f"endpoint '{eid}': no harness row '<harness>-{eid}' points at it; skipped")
                continue
            h, rid = doc["harnesses"][hid], f"{hid}-{eid}"
            if not h.get("custom_endpoints"):
                problems.append(f"endpoint '{eid}': harness '{hid}' does not take custom endpoints; skipped")
                continue
            if rid in (h.get("rows") or {}):
                problems.append(f"endpoint '{eid}': row '{rid}' is already linked; skipped")
                continue
            endpoint = {**_user_endpoint(raw, h, label_default=eid, catalog=Catalog(doc, [])), "origin": "user"}
            mine = [{**_user_combo(hid, eid, c), "origin": "user"} for c in combos if c.get("endpoint") == eid]
            cand = copy.deepcopy(doc)
            cand["endpoints"][eid] = endpoint
            cand["combos"].extend(mine)
            cand["harnesses"][hid]["rows"] = {**(h.get("rows") or {}), rid: eid}
            cand["harnesses"][hid]["endpoints"] = [*(h.get("endpoints") or []), eid]
            errs = validate(cand)
            if errs:
                problems.append(f"endpoint '{eid}': {'; '.join(errs[:3])}; skipped")
                continue
            doc = cand
        except RegistrationError as exc:
            problems.append(f"endpoint '{eid}': {exc.detail}; skipped")
        except (TypeError, AttributeError, KeyError, ValueError):
            problems.append(f"endpoint '{eid}': check the address, key name and model settings; skipped")
    return doc


def load(*, builtin_path: Optional[Path] = None, user_path: Optional[Path] = None, use_user: bool = True) -> Catalog:
    """카탈로그를 읽는다 — 예외 0. 내장이 없거나 깨졌으면 빈 카탈로그(행은 투영 없이 그대로 지나간다)이고 사유는 `problems` 에 있다."""
    builtin_path = builtin_path or BUILTIN_PATH
    upath = (user_path or _user_path()) if use_user else None
    key = _stat_key(builtin_path, *([upath] if upath else []))
    with _LOCK:
        hit = _cache.get(key)
        if hit is not None:
            return hit
        problems: list[str] = []
        try:
            builtin = _read_json(builtin_path)
        except (OSError, ValueError) as exc:
            _log.warning("model catalog unreadable (%s): %s", builtin_path, exc)
            return _remember(key, Catalog(dict(_EMPTY), [f"the built-in catalog could not be read: {exc.__class__.__name__}"]))
        errs = validate(builtin)
        if errs:
            _log.warning("model catalog invalid (%d problems)", len(errs))
            return _remember(key, Catalog(dict(_EMPTY), [f"the built-in catalog is invalid: {errs[0]}"]))
        for e in builtin["endpoints"].values():
            e["origin"] = "builtin"
        for c in builtin["combos"]:
            c["origin"] = "builtin"
        user = None
        if upath is not None and upath.is_file():
            try:
                user = _read_json(upath)
            except (OSError, ValueError):
                problems.append("config/model-endpoints.json could not be read; ignored")
        doc = _merge_user(builtin, user, problems) if user is not None else builtin
        return _remember(key, Catalog(doc, problems))


def clear_cache() -> None:
    with _LOCK:
        _cache.clear()


# ── 투영: 카탈로그 → models.json 행 ────────────────────────────────────────
def _default_name(row: dict) -> Optional[str]:
    api = row.get("api") if isinstance(row.get("api"), dict) else {}
    name = api.get("model") if row.get("interface") == "api" else row.get("cli_model")
    return name if isinstance(name, str) and name else None


def _rates_of(src: dict) -> dict[str, float]:
    out = {"input_per_mtok": src["input"], "output_per_mtok": src["output"]}
    if src.get("cached_input") is not None:
        out["cached_input_per_mtok"] = src["cached_input"]
    return out


def _tiers_of(tiers: list) -> list[dict[str, Any]]:
    return [{**{k: t[k] for k in _TIER_LIMITS if k in t}, **_rates_of(t)} for t in tiers]


def _rate(price: Optional[dict]) -> Optional[dict[str, Any]]:
    """조합 단가 → `pricing.py` 가 읽는 한 벌(구간 · 단계까지). 입력 · 출력 중 하나라도 모르면 None — 반쪽 단가로 비용을 짓지 않는다. 단가 대신 표지를 적은
    조합(`status`)도 None 이다 — 비용은 모른다."""
    if not price or price.get("status") is not None or price.get("input") is None or price.get("output") is None:
        return None
    out: dict[str, Any] = _rates_of(price)
    if price.get("tiers"):
        out["tiers"] = _tiers_of(price["tiers"])
    if price.get("steps"):
        out["steps"] = [{"from": s["from"], **_rates_of(s), **({"tiers": _tiers_of(s["tiers"])} if "tiers" in s else {})}
                        for s in price["steps"]]
    return out


def harness_price(harness: str, model: Optional[str]) -> Optional[dict[str, Any]]:
    """표의 하네스(`harness_acp`)가 이 모델을 부를 때의 단가표(`pricing.table_for` 의 모양) - 그 하네스 자신의 API 의 것이고, 카탈로그가 모르면 None 이다(D880)."""
    cat = load(use_user=False)
    endpoint = next(iter((cat.harnesses.get(harness) or {}).get("endpoints") or []), "")
    combo = cat.combo(harness, endpoint, model) if model else None
    rates = _rate(combo["price"]) if combo is not None and combo["status"] != "retired" else None
    peak = (cat.endpoints.get(endpoint) or {}).get("peak")
    return {"currency": "USD", "catalog": True, **rates, **({"peak": copy.deepcopy(peak)} if peak else {})} if rates else None


def _summary(c: dict) -> dict[str, Any]:
    view = {k: c[k] for k in ("efforts", "effort_default", "thinking", "images", "context", "price", "status", "retires_on",
                              "superseded_by", "billing_note", "sources", "verified", "unverified")}
    return view if c.get("metered") is True else _without_price(view)       # 종량이 아닌 행은 단가 칸을 싣지 않는다(`public_view`)


def _project(row: dict[str, Any], cat: Catalog, link: tuple[str, str]) -> dict[str, Any]:
    hid, eid = link
    h, e = cat.harnesses[hid], cat.endpoints[eid]
    combos = cat.row_combos(row["id"])
    live = [c for c in combos if c["status"] != "retired"]
    retired = [c for c in combos if c["status"] == "retired"]
    explicit = [s for s in (row.get("submodels") or []) if isinstance(s, str)]
    names = explicit or [c["model"] for c in live if not c.get("discovery_only")]
    in_list = set(names)
    out = dict(row)
    out["submodels"] = names

    labels = {c["model"]: c["label"] for c in live if c["label"] and c["model"] in in_list}
    labels.update(row.get("submodel_labels") or {})
    if labels:
        out["submodel_labels"] = labels
    # 저장된 이름 → CLI 의 `--model` 에 실을 ID(D814). 새로 고침이 고정한 목록 밖의 이름도 든다 - 그 이름을 적어 둔 팀이 있다
    ids = {**{c["model"]: c["cli_id"] for c in live if c["cli_id"]}, **(row.get("submodel_ids") or {})}
    if ids:
        out["submodel_ids"] = ids

    sub_eff = {c["model"]: list(c["efforts"]) for c in live if c["efforts"] is not None and c["model"] in in_list}
    sub_eff.update(row.get("submodel_efforts") or {})
    if sub_eff:
        out["submodel_efforts"] = sub_eff

    # 은퇴한 모델은 목록에 있든 없든 표시한다 — 새로 고침이 고정한 목록에 되살아 들어온 이름은 불변식(`validate_model_entry`)이 거절해야 한다
    retire = {c["model"]: c["retires_on"] for c in retired}
    retire.update(row.get("retire_after") or {})
    if retire:
        out["retire_after"] = retire
    sup = {c["model"]: c["superseded_by"] for c in live
           if c["superseded_by"] and c["model"] in in_list and c["superseded_by"] in in_list}
    sup.update(row.get("superseded_by") or {})
    if sup:
        out["superseded_by"] = sup
    notes = {c["model"]: c["billing_note"] for c in live if c["billing_note"] and c["model"] in in_list}
    notes.update(row.get("billing_notes") or {})
    if notes:
        out["billing_notes"] = notes

    # 끝점의 강도 별칭(DeepSeek: minimal → low …)과 벤더 기본은 그 행이 **고를 수 있는** 강도에 대한 말이다 — 이 행의 강도 목록에 없으면(강도를
    # 아직 모르는 조합) 가리킬 단계가 없는 죽은 선언이 되므로 싣지 않는다
    levels = [x for x in (out.get("efforts") or []) if isinstance(x, str)]
    aliases = e.get("effort_aliases")
    if "effort_aliases" not in out and isinstance(aliases, dict) and aliases and all(a in levels for a in aliases):
        out["effort_aliases"] = copy.deepcopy(aliases)
    if "effort_vendor_default" not in out and e.get("effort_vendor_default") in levels:
        out["effort_vendor_default"] = e["effort_vendor_default"]

    # 단가 — 행이 스스로 단가표를 적었으면(사용자 고정) 그것이 이긴다
    if not isinstance(row.get("pricing"), dict) or not row["pricing"]:
        rates = {c["model"]: r for c in live if c["model"] in in_list and (r := _rate(c["price"])) is not None}
        if rates:
            default = _default_name(out)
            pricing: dict[str, Any] = {"currency": "USD", "catalog": True}
            if default in rates:
                pricing.update(rates[default])
            if e.get("peak"):
                pricing["peak"] = copy.deepcopy(e["peak"])
            others = {m: r for m, r in rates.items() if m != default}
            if others:
                pricing["submodels"] = others
            out["pricing"] = pricing
        else:
            out["pricing"] = row.get("pricing")

    if e.get("protocol") != "native" and out.get("interface", "cli") == "cli":
        # CLI 하네스를 다른 벤더의 끝점에 향하게 한 행만 — API 행은 하네스가 곧 그 끝점의 클라이언트라 `api` 칸이 이미 주소 · 키 이름을 든다
        out["endpoint"] = {"id": eid, "label": e.get("label"), "vendor": e.get("vendor"), "protocol": e["protocol"],
                           "base_url": e.get("base_url"), "api_key_env": e.get("api_key_env")}
    perms = _adapter_permissions(out)
    out["catalog"] = {
        "harness": hid, "endpoint": eid, "origin": e.get("origin", "builtin"), "protocol": e.get("protocol"),
        "auth_type": e.get("auth_type"), "metered": e.get("metered"), "unattended_ok": e.get("unattended_ok"),
        "image_tokens": e.get("image_tokens"), "endpoint_unverified": list(e.get("unverified") or []),
        "permissions": perms, "permissions_enforced": enforced_of(perms), "inline_images": _adapter_inline_images(out),
        "combos": {c["model"]: _summary(c) for c in combos if c["model"] in in_list or c["status"] == "retired"},
    }
    return out


def _adapter_permissions(row: dict[str, Any]) -> Optional[dict[str, Optional[str]]]:
    """이 행을 실행하는 어댑터가 권한 단마다 거는 수준(`enforced` · `partial` · `prompt-only` · `n/a`). 정본은 어댑터 클래스의 선언이다
    (`adapters.permission_enforcement`) — 카탈로그 파일이 따로 적으면 두 곳이 갈라진다. 어댑터가 없거나 읽다 실패하면 None(모른다)."""
    try:
        from backend.executor.adapters import permission_enforcement

        levels = {lvl: permission_enforcement(row, lvl) for lvl in PERMISSION_LEVELS}
    except Exception:  # noqa: BLE001 — 능력 조회 실패가 카탈로그 읽기를 막으면 안 된다
        return None
    return levels if any(v is not None for v in levels.values()) else None


def _adapter_inline_images(row: dict[str, Any]) -> bool:
    """이 행의 어댑터가 Chat 첨부의 그림을 요청 본문에 싣는가(D585, `Adapter.inline_images`) — 화면이 행동 없는 상대의 `+` 를 그림만으로 세울지
    읽는다(모델마다의 `images` 와 함께). 정본은 어댑터 클래스의 선언이다. 읽다 실패하면 싣지 않는다고 본다."""
    try:
        from backend.executor.adapters import inline_images

        return inline_images(row)
    except Exception:  # noqa: BLE001 — 능력 조회 실패가 카탈로그 읽기를 막으면 안 된다
        return False


def enforced_of(perms: Optional[dict[str, Optional[str]]]) -> Optional[bool]:
    """권한 모드(plan · edits)를 벤더 장치가 **강제**하는가 — 둘 다 `enforced` 면 참, 하나라도 `partial` · `prompt-only` 면 거짓, 모르거나
    걸 것이 없는 어댑터(`n/a`)면 None."""
    if not perms:
        return None
    gate = [perms.get("plan"), perms.get("edits")]
    if any(x is None or x == "n/a" for x in gate):
        return None
    return all(x == "enforced" for x in gate)


def _synthesize(template: dict, cat: Catalog, hid: str, rid: str, eid: str) -> dict[str, Any]:
    """등록된 끝점의 합성 행 — 하네스의 템플릿 행에서 실행 선언(`command` · `adapter`)만 복제한다. 구독의 것(`auth_file` ·
    `dynamic_workflow` · 기본 모델 · 단가)은 가져오지 않는다."""
    e = cat.endpoints[eid]
    row: dict[str, Any] = {k: copy.deepcopy(template[k]) for k in _TEMPLATE_KEYS if k in template}
    live = [c for c in cat.row_combos(rid) if c["status"] != "retired"]
    first = live[0]["model"] if live else None
    row.update({"id": rid, "provider": e.get("vendor") or "external", "name": f"{cat.harnesses[hid]['label']} · {e['label']}",
                "interface": template.get("interface", "cli"), "submodels": [c["model"] for c in live],
                "notes": f"{cat.harnesses[hid]['label']} pointed at {e['label']} ({e.get('base_url') or 'native'}). "
                         "Nabla supplies the base URL and the key variable named in the endpoint; the key itself stays in your .env."})
    if first:
        row["cli_model"] = first           # 끝점 행의 기본 모델 — `default_submodel` 은 두지 않는다(구독 비서의 "자기 기본" 을 채우는 칸이다)
    row["efforts"] = list(live[0]["efforts"] or []) if live else []
    if e.get("origin") == "user":
        row["source"] = "user"
    return row


def synthesized_row_ids(catalog: Optional[Catalog] = None) -> frozenset:
    """카탈로그가 **합성하는** 행 id(비-네이티브 끝점에 붙은 하네스 행 - 내장 DeepSeek 행 · 사용자 끝점의 `<하네스>-<끝점>`). `models.json` 의 물리 행은 이 id 를 못 쓴다 -
    같은 id 의 행이 있으면 끝점 선언(주소 · 키 이름)이 없는 행이 합성 행을 가리고, 그 행을 가리키던 스쿼드가 조용히 구독 로그인으로 돈다."""
    cat = catalog if catalog is not None else load()
    out = set()
    for h in cat.harnesses.values():
        if not h.get("custom_endpoints"):
            continue                           # 끝점을 받지 않는 하네스(API 행 묶음 따위)의 행은 전부 물리 행이다
        for rid, eid in (h.get("rows") or {}).items():
            if (cat.endpoints.get(eid) or {}).get("protocol") not in (None, "native"):
                out.add(rid)
    return frozenset(out)


def project_rows(rows: list[Any], catalog: Optional[Catalog] = None) -> list[Any]:
    """`models.json` 행 목록 → 카탈로그를 채운 행 목록(원본 불변). 카탈로그가 모르는 행 · 사용자 행은 그대로 지나가고, 등록된 끝점의
    합성 행이 뒤에 붙는다. 합성 행 id 를 쓴 물리 행은 버린다(`synthesized_row_ids`)."""
    cat = catalog if catalog is not None else load()
    if cat.empty:
        return list(rows)
    out: list[Any] = []
    have: dict[str, dict] = {}
    reserved = synthesized_row_ids(cat)
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str):
            out.append(r)
            continue
        if r["id"] in reserved:
            _log.warning("models.json row '%s' uses an id the model catalog reserves for an endpoint row; ignored", r["id"])
            continue
        have[r["id"]] = r
        link = cat.link(r["id"])
        out.append(_project(r, cat, link) if link is not None and r.get("source") != "user" else r)
    for hid, h in cat.harnesses.items():
        tpl = have.get(h.get("template") or "")
        if tpl is None:
            continue
        for rid, eid in (h.get("rows") or {}).items():
            if rid in have:
                continue
            out.append(_project(_synthesize(tpl, cat, hid, rid, eid), cat, (hid, eid)))
    return out


def project_row(row: dict[str, Any], catalog: Optional[Catalog] = None) -> dict[str, Any]:
    """행 하나를 투영한다(카탈로그가 모르거나 사용자 행이면 그대로)."""
    cat = catalog if catalog is not None else load()
    link = cat.link(row.get("id")) if isinstance(row, dict) else None
    if cat.empty or link is None or row.get("source") == "user":
        return row
    return _project(row, cat, link)


# ── 판정 ───────────────────────────────────────────────────────────────────
def endpoint_of(entry: Any) -> Optional[dict[str, Any]]:
    """행이 **네이티브가 아닌** 끝점에 붙어 있으면 그 끝점(`id` · `protocol` · `base_url` · `api_key_env`), 아니면 None.

    어댑터가 이것을 보고 하네스를 그 끝점으로 향하게 하고 캐시 쓰기를 적중으로 세지 않는다."""
    ep = entry.get("endpoint") if isinstance(entry, dict) else None
    return ep if isinstance(ep, dict) and ep.get("base_url") else None


def billing_class(entry: Any, submodel: Optional[str] = None) -> Optional[str]:
    """`metered` | `subscription` | `local` | None(카탈로그가 모른다 → 부르는 쪽의 종전 규칙).

    추천 게이트 · 풀 배정 · 비용 문이 같은 판정을 보게 하는 한 곳이다. 종량 여부를 카탈로그가 **확인하지 못한** 끝점
    (`endpoint_unverified` 에 `metered` · `auth_type`)은 None 이다 — 모르는 것을 정액으로 단정하지 않고 종전 규칙에 맡긴다."""
    cat = entry.get("catalog") if isinstance(entry, dict) else None
    if not isinstance(cat, dict):
        return None
    unver = set(cat.get("endpoint_unverified") or [])
    if unver & {"metered", "auth_type"}:
        return None
    if cat.get("metered") is True:
        return "metered"
    if cat.get("auth_type") == "subscription":
        return "subscription"
    if cat.get("auth_type") == "none" and cat.get("metered") is False:
        return "local"
    return None


def is_metered(entry: Any, submodel: Optional[str] = None) -> bool:
    return billing_class(entry, submodel) == "metered"


#: Grok Build 의 플랜이 내는 모델 이름의 머리와 라우터의 이름(D862). 2.x 의 `/model` 은 플랜에 따라 다른 회사의 모델도 보이는데, 그 호출은 주간 몫이 남아 있어도 첫 요청부터
#: 선불 크레딧으로 나간다(docs.grok.com 의 models-and-pricing · usage-limits, 2026-12-25 확인). `auto-smart` 는 다른 회사의 모델로 보낼 수 있어 플랜의 이름이 아니다.
GROK_PLAN_HEADS = ("grok-", "composer-")
GROK_PLAN_NAMES = ("auto", "default")
OUTSIDE_PLAN_NOTE = "Not part of the Grok Build plan. It is billed from prepaid credit from the first request."


def grok_plan_model(name: Any) -> bool:
    """`grok` 에 줄 이 모델 이름이 플랜 안의 것인가. 모르는 이름은 밖이다."""
    text = str(name or "").strip().lower()
    return text.startswith(GROK_PLAN_HEADS) or text in GROK_PLAN_NAMES


def runs_grok(entry: Any) -> bool:
    """구독 CLI `grok` 으로 도는 행인가 - 명령을 전체 경로나 `grok.exe` 로 적은 행도 같다."""
    if not isinstance(entry, dict) or entry.get("interface") != "cli" or endpoint_of(entry) is not None:
        return False
    command = str(entry.get("command") or "").strip()
    binary = command.replace("\\", "/").rsplit("/", 1)[-1]
    return "\n" not in command and re.fullmatch(r"grok(?:\.(?:exe|cmd|bat|ps1))?", binary, re.IGNORECASE) is not None


def outside_plan(entry: Any, submodel: Any) -> Optional[str]:
    """이 행이 이 서브모델을 구독 밖에서 청구받는가 - 그렇다면 그 까닭(영어 한 줄), 아니면 None. 지금은 구독 CLI `grok` 뿐이다. 이름이 비었거나 "CLI 가 고른다" 는 표지면
    None 이다 - 모델을 고르지 않은 호출이 무엇으로 도는지는 부르는 쪽이 먼저 푼다(`spend_gate.effective_model`)."""
    from backend.default_model import AGENT_DEFAULT

    if str(submodel or "").strip() in ("", AGENT_DEFAULT) or not runs_grok(entry):
        return None
    return None if grok_plan_model(submodel) else OUTSIDE_PLAN_NOTE


def pays_per_token(entry: Any) -> bool:
    """이 행의 호출이 토큰마다 돈이 나가는 길인가 - 카탈로그가 확인한 행은 그 답(`billing_class`), 카탈로그가 모르는 행(사용자 행 · 옛 행)은 종전 규칙이다: 단가가 0 이 아닌 API 행은 종량.
    run 합계가 "비용을 모르는 종량 호출" 을 세는 기준(`TeamRunner._cost_unknown_calls`)이라 추천 게이트의 `billing_of` 와 같은 분류를 따른다."""
    klass = billing_class(entry)
    if klass is not None:
        return klass == "metered"
    if isinstance(entry, dict) and entry.get("interface") == "api":
        price = entry.get("pricing")
        free = isinstance(price, dict) and price.get("input_per_mtok") == 0 and price.get("output_per_mtok") == 0
        return not free
    return False


def key_present(entry: Any) -> Optional[bool]:
    """비-네이티브 끝점의 키 변수가 지금 환경에 **비어 있지 않게** 있는가(값은 읽어도 되돌리지 않는다). 끝점이 없으면 None."""
    ep = endpoint_of(entry)
    if ep is None:
        return None
    name = ep.get("api_key_env")
    if not name:
        return True                      # 키가 필요 없는 끝점(로컬 게이트웨이)
    return bool(os.environ.get(name))


def config_dir_for(entry: Any) -> Optional[Path]:
    """비-네이티브 끝점 행이 하네스 설정 폴더로 쓰는 **사용자 소유 폴더** — 데이터 뿌리 아래 `config/endpoints/<끝점>/<행>`.

    Nabla 가 만들고 비어 있게 둔다: 로그인 · 토큰을 복사해 넣지 않는다(구독의 로그인은 구독의 폴더에만 있다)."""
    ep = endpoint_of(entry)
    if ep is None or not isinstance(entry, dict):
        return None
    from backend import storage

    return storage.root() / "config" / "endpoints" / str(ep["id"]) / str(entry["id"])


# ── 끝점 등록(사용자 파일) ──────────────────────────────────────────────────
class RegistrationError(ValueError):
    """등록 요청이 거절됐다 — 사용자가 읽는 문구(영어)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.detail = message


def _loopback(base_url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(base_url).hostname or "").lower()
    return host in _LOOPBACK


def build_registration(payload: dict[str, Any], catalog: Optional[Catalog] = None) -> tuple[str, dict, list[dict], str, str]:
    """등록 본문 → (끝점 id, 끝점 문서, 조합 문서들, 하네스 id, 행 id). 쓰지 않는다. 거절은 `RegistrationError`.

    본문: `harness`(필수) · `id` · `label` · `base_url` · `api_key_env`(이름만) · `models: [{model, label?, context?, efforts?,
    thinking?, price?: {input, cached_input, output}}]`. 종량 · 구독은 사용자가 고르지 못한다 — 루프백 주소에 키가 없으면 로컬
    (종량 아님), 그 밖은 전부 API 키 종량이다. 모르면 막는 쪽이 기본이다."""
    cat = catalog if catalog is not None else load()
    if not isinstance(payload, dict):
        raise RegistrationError("the request must be an object")
    hid = payload.get("harness")
    h = cat.harnesses.get(hid) if isinstance(hid, str) else None
    if h is None or not h.get("custom_endpoints"):
        ok = ", ".join(sorted(k for k, v in cat.harnesses.items() if v.get("custom_endpoints"))) or "none"
        raise RegistrationError(f"harness must be one that can be pointed at a custom endpoint ({ok})")
    eid = str(payload.get("id") or "").strip().lower()
    if not eid:
        raise RegistrationError("id is required")
    if eid in cat.endpoints and cat.endpoints[eid].get("origin") != "user":
        raise RegistrationError(f"'{eid}' is a built-in endpoint and cannot be replaced")
    endpoint = _user_endpoint(payload, h, label_default=eid, catalog=cat)
    models = payload.get("models")
    if not (isinstance(models, list) and models):
        raise RegistrationError("models must list at least one model")
    combos = [_user_combo(hid, eid, m) for m in models]
    rid = f"{hid}-{eid}"
    return eid, endpoint, combos, hid, rid


def _user_endpoint(raw: dict, harness: dict, *, label_default: str, catalog: Optional[Catalog] = None) -> dict:
    """사용자 끝점 선언 → 저장하는 문서. **종량 · 인증 방식은 사용자가 고르지 못한다** - 주소와 키 이름에서 이 함수가 정한다(루프백 주소에 키가 없으면 로컬,
    그 밖은 API 키 종량). 파일을 손으로 고쳐 원격 끝점을 로컬 · 무료로 적어 종량 기본 거절을 피하는 길도 같은 함수가 닫는다(읽기 쪽 `_merge_user` 도 부른다)."""
    base = str(raw.get("base_url") or "").strip().rstrip("/")
    key_env = raw.get("api_key_env")
    key_env = key_env.strip() if isinstance(key_env, str) and key_env.strip() else None
    why = url_problem(base)
    if why:
        raise RegistrationError(why)
    local = _loopback(base) and key_env is None
    if key_env is not None:
        why = user_key_name_problem(key_env) or key_host_problem(key_env, base, catalog)
        if why:
            raise RegistrationError(why)
    elif not local:
        raise RegistrationError("api_key_env is required unless the endpoint is on this computer (localhost) — "
                                "name the variable that holds the key; the key itself goes in your .env")
    return {
        "label": (str(raw.get("label") or "").strip()[:80] or label_default), "vendor": "external", "protocol": harness["protocols"][0],
        "base_url": base, "api_key_env": key_env, "auth_type": "none" if local else "api_key", "metered": not local, "unattended_ok": True,
        "sources": [], "verified": None,
    }


def _user_combo(hid: str, eid: str, raw: Any) -> dict:
    """사용자가 적은 모델 하나 → 조합 문서. 읽는 칸은 `model` · `label` · `efforts` · `thinking` · `images` · `context` · `price` 뿐이고 나머지(상태 · 출처)는 이 함수가 정한다."""
    name = raw.get("model") if isinstance(raw, dict) else raw
    if not (isinstance(name, str) and name.strip()):
        raise RegistrationError("every model needs a name")
    spec = raw if isinstance(raw, dict) else {}
    return {
        "harness": hid, "endpoint": eid, "model": name.strip(), "label": (spec.get("label") or None),
        "status": "active", "efforts": spec.get("efforts") if isinstance(spec.get("efforts"), list) else None,
        "thinking": spec.get("thinking") if spec.get("thinking") in (True, False) else None,
        "images": spec.get("images") if spec.get("images") in (True, False) else None,
        "context": spec.get("context") if isinstance(spec.get("context"), int) and not isinstance(spec.get("context"), bool) and spec["context"] > 0 else None,
        "price": _clean_price(spec.get("price")), "sources": [], "verified": None,
        "unverified": ["efforts", "thinking", "images", "context", "price"],
    }


def _clean_price(raw: Any) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    out = {k: raw.get(k) for k in ("input", "cached_input", "output")}
    for k, v in out.items():
        if v is not None and not (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
            raise RegistrationError(f"price.{k} must be a number of USD per 1M tokens, or empty if unknown")
    return out if any(v is not None for v in out.values()) else None


def _user_doc_shape_ok(doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    eps, combos, hrows = doc.get("endpoints", {}), doc.get("combos", []), doc.get("harnesses", {})
    return (isinstance(eps, dict) and all(isinstance(v, dict) for v in eps.values())
            and isinstance(combos, list) and all(isinstance(c, dict) for c in combos)
            and isinstance(hrows, dict) and all(isinstance(s, dict) and isinstance(s.get("rows", {}), dict) for s in hrows.values()))


def _read_user_doc() -> dict:
    """등록 · 삭제가 고치는 사용자 문서. 모양이 틀리거나 읽을 수 없는 파일은 한 벌(`.broken`)만 남기고 빈 문서로 시작한다 - 그래야 화면에서 다시 등록할 수 있다."""
    p = _user_path()
    empty = {"schema": SCHEMA, "endpoints": {}, "harnesses": {}, "combos": []}
    if not p.is_file():
        return empty
    try:
        doc = _read_json(p)
    except (OSError, ValueError):
        doc = None
    if _user_doc_shape_ok(doc):
        return doc
    try:
        p.replace(p.with_name(p.name + ".broken"))
    except OSError:
        pass
    return empty


def _write_user_doc(doc: dict) -> None:
    from backend import atomic_io

    p = _user_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(p, doc)
    clear_cache()


def register_endpoint(payload: dict[str, Any]) -> dict[str, Any]:
    """끝점 + 모델을 사용자 파일에 등록한다(같은 id 는 교체). 반환 `{endpoint, row, models}` — 행 id 는 `<하네스>-<끝점>` 이다.

    검증은 합친 카탈로그 전체를 한 번 더 지난다(`validate`) — 사용자 파일이 내장 불변식을 깨는 일이 없다."""
    with _LOCK:
        cat = load()
        eid, endpoint, combos, hid, rid = build_registration(payload, cat)
        doc = _read_user_doc()
        doc["schema"] = SCHEMA
        doc.setdefault("endpoints", {})[eid] = endpoint
        doc["combos"] = [c for c in doc.get("combos", []) if c.get("endpoint") != eid] + combos
        spec = doc.setdefault("harnesses", {}).setdefault(hid, {"rows": {}})
        spec["rows"] = {r: x for r, x in spec.get("rows", {}).items() if x != eid}
        spec["rows"][rid] = eid
        # 합쳐 검증 — 실패하면 아무것도 쓰지 않는다
        problems: list[str] = []
        merged = _merge_user(_builtin_doc(), doc, problems)
        if eid not in merged["endpoints"]:
            raise RegistrationError(problems[0] if problems else "the endpoint is not valid")
        _write_user_doc(doc)
        return {"endpoint": {"id": eid, **endpoint}, "row": rid, "models": [c["model"] for c in combos]}


def _builtin_doc() -> dict:
    cat = load(use_user=False)
    return copy.deepcopy(cat.doc)


def delete_endpoint(endpoint_id: str) -> dict[str, Any]:
    """사용자 끝점을 지운다. 내장 끝점은 못 지운다(`RegistrationError`), 없으면 `KeyError`. 반환 `{id, rows}` — 지워진 행 id 들."""
    with _LOCK:
        cat = load()
        e = cat.endpoints.get(endpoint_id)
        if e is not None and e.get("origin") != "user":
            raise RegistrationError(f"'{endpoint_id}' is a built-in endpoint and cannot be deleted")
        doc = _read_user_doc()
        if endpoint_id not in (doc.get("endpoints") or {}):
            raise KeyError(endpoint_id)
        rows: list[str] = []
        for spec in (doc.get("harnesses") or {}).values():
            rows += [r for r, x in (spec.get("rows") or {}).items() if x == endpoint_id]
            spec["rows"] = {r: x for r, x in (spec.get("rows") or {}).items() if x != endpoint_id}
        doc["endpoints"].pop(endpoint_id)
        doc["combos"] = [c for c in doc.get("combos", []) if c.get("endpoint") != endpoint_id]
        _write_user_doc(doc)
        return {"id": endpoint_id, "rows": rows}


# ── 읽기 전용 평면 보기(API · 화면) ─────────────────────────────────────────
def flat_view(catalog: Optional[Catalog] = None, rows: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """`GET /registry/model-catalog` 의 본문 — 화면이 한 번에 읽는 평면 보기. 키 값은 없고 변수 **이름**과 설정 여부(bool)뿐이다. 종량이 아닌 조합은
    단가 칸이 없다(`public_view`).

    `rows` 는 투영을 마친 `models.json` 행(`storage.read_model_rows`)이다 — 조합마다 그 행을 실행하는 어댑터의 권한 강제 수준을 싣는다
    (정본은 어댑터 선언이라 카탈로그 파일에는 없다). 안 주면 그 칸은 비어 있다."""
    cat = catalog if catalog is not None else load()
    by_row = {r["id"]: r for r in (rows or []) if isinstance(r, dict) and isinstance(r.get("id"), str)}

    def permissions_of(combo: dict) -> dict[str, Any]:
        for rid in combo["rows"]:
            c = (by_row.get(rid) or {}).get("catalog")
            if isinstance(c, dict) and c.get("permissions") is not None:
                return {"permissions": c["permissions"], "permissions_enforced": c.get("permissions_enforced")}
        return {"permissions": None, "permissions_enforced": None}

    endpoints = []
    for eid, e in cat.endpoints.items():
        name = e.get("api_key_env")
        endpoints.append({
            "id": eid, "label": e.get("label"), "vendor": e.get("vendor"), "protocol": e.get("protocol"),
            "base_url": e.get("base_url"), "api_key_env": name, "key_set": bool(os.environ.get(name)) if name else None,
            "auth_type": e.get("auth_type"), "metered": e.get("metered"), "unattended_ok": e.get("unattended_ok"),
            "origin": e.get("origin", "builtin"), "unverified": list(e.get("unverified") or []),
            "sources": list(e.get("sources") or []), "verified": e.get("verified"),
        })
    harnesses = [{
        "id": hid, "label": h.get("label"), "command": h.get("command"), "endpoints": list(h.get("endpoints") or []),
        "custom_endpoints": bool(h.get("custom_endpoints")), "protocols": list(h.get("protocols") or []),
        "permissions": h.get("permissions"), "rows": dict(h.get("rows") or {}),
    } for hid, h in cat.harnesses.items()]
    return {"schema": SCHEMA, "updated": cat.doc.get("updated"), "efforts": list(cat.efforts), "harnesses": harnesses,
            "endpoints": endpoints, "combos": [public_view({**r, **permissions_of(r)}) for r in (cat.resolve(c) for c in cat.combos)],
            "problems": list(cat.problems),
            # 등록 폼이 서버와 같은 판정을 미리 내는 데 쓰는 규칙 - 키 변수로 못 쓰는 이름 · 알려진 제공자의 키 변수가 갈 수 있는 호스트(값은 없다)
            "key_name_rules": key_name_rules(), "key_hosts": known_key_hosts(cat)}
