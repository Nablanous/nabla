"""Artificial Analysis 벤치마크 미러 — AA API v2 를 24h 파일 캐시로 반사.

수기 편집하던 registry/benchmarks.json(D24)을 대체하는 읽기 전용 소스.
키(AA_API_KEY)는 데이터 뿌리의 .env(`storage.root()/.env` — 설치본은 데이터 폴더의 것)에 산다. 넣는 길은 Settings › API keys 다 —
`api_keys.set_keys` 가 그 파일과 `os.environ` 을 같이 고치고 여기는 부를 때마다 `os.environ` 을 읽으므로 재시작 없이 먹는다.
손으로 고친 .env 는 `env.load_env` 가 기동 때 한 번만 읽어 백엔드를 다시 켜야 먹는다. 응답은 runs/cache/ 에 캐시 —
키가 없거나 AA 가 죽어도 캐시가 있으면 서빙한다(stale-if-error).
get_models() 는 항상 dict 를 반환하므로 엔드포인트는 200 고정, status 로 구분.

AA 는 못 잰 속도·TTFT·가격을 0.0 으로 보낸다(새 문서는 null 이 "측정 못 함"이고 0 이 아니라고 적는다). 0 은 값이 아니라 모름이므로
`_normalize` 와 캐시를 읽는 자리(`_load_cache`)에서 None 으로 바꾼다 — 화면(Benchmarks 탭)과 설계 어시스턴트가 같은 행을 본다.

설계 도구(`platform_tools.recommend_models`)는 캐시가 `DESIGN_MAX_AGE` 보다 낡았으면 `refresh_if_stale_sync` 로 그 자리에서 새로 받는다 —
백그라운드 루프의 TTL(24h) + 간격(6h) 이 최대 ~30시간 묵은 값을 남기기 때문이다.

키는 `api_key()` 한 곳에서 읽는다 — `AA_API_KEY` 가 정본이고 `ARTIFICIAL_ANALYSIS_API_KEY` 는 셸 · `.env` 에서만 받는 같은 키의 다른 이름이다
(`KEY_NAMES`, 앞의 것이 이긴다). 키 값은 HTTP 머리 하나에만 실린다 — 로그는 닫힌 어휘(`_error_kind`)만 적고, 화면으로 가는 오류 문장은 그 요청에
실제로 실은 키와 지금 환경의 값을 걷은 것이다(`_scrub` — 요청 사이에 키를 바꿔 넣어도 보낸 옛 키가 새지 않게). AA 요청이 도는 동안에는 httpx · httpcore
의 전송 로그를 버린다(`_HideAARequestLogs` — httpcore 의 DEBUG 예외 줄은 응답의 날 바이트를 걷기 전에 싣는다). 받기가 실패하면 경고 한 줄을 남기고
캐시를 그대로 둔다. 키가 없으면 조용히 꺼진다(로그도 오류도 없다).
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

from backend import filelock, storage
from backend.env import load_env

_log = logging.getLogger("nabla.aa_bench")

#: AA 요청이 도는 동안 켜지는 문맥 표지 — 그 문맥(스레드 · 작업)에서 나온 httpx · httpcore 의 줄을 버린다(`_HideAARequestLogs`)
_IN_AA_REQUEST: contextvars.ContextVar[bool] = contextvars.ContextVar("nabla_aa_request", default=False)
#: httpx · httpcore 가 쓰는 로거 전부 — 거르개는 그 이름의 로거에 직접 쓴 줄에만 걸려서 httpcore 는 하위 로거마다 건다(`app_connections` 와 같다)
TRANSPORT_LOGGERS = ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy", "httpcore.socks")


class _HideAARequestLogs(logging.Filter):
    """httpcore 는 DEBUG 로 요청 단계마다 한 줄을 남기고, 실패하면 예외를 `receive_response_body.failed exception=RemoteProtocolError(...)` 처럼 적는다 —
    잘못된 chunk 머리라면 그 머리의 날 바이트(AA 가 되돌려 준 키가 섞일 수 있다)가 그대로다. 이 줄은 `fetch_models_sync` · `get_models` 가 문장을 걷기
    전에 이미 나간다. 그래서 AA 요청이 도는 동안(`_IN_AA_REQUEST`) 그 문맥의 httpx · httpcore 줄은 버린다 — 다른 요청의 줄은 그대로다."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not _IN_AA_REQUEST.get()


_HIDE_AA_REQUEST_LOGS = _HideAARequestLogs()
for _transport_logger in TRANSPORT_LOGGERS:
    logging.getLogger(_transport_logger).addFilter(_HIDE_AA_REQUEST_LOGS)


@contextlib.contextmanager
def _quiet_transport_logs() -> Iterator[None]:
    """이 블록 안(같은 스레드 · 같은 작업)에서 나온 httpx · httpcore 의 줄을 버린다 — AA 키를 싣는 요청을 감싼다."""
    token = _IN_AA_REQUEST.set(True)
    try:
        yield
    finally:
        _IN_AA_REQUEST.reset(token)

AA_URL = "https://artificialanalysis.ai/api/v2/data/llms/models"
#: AA 키를 담는 환경변수 이름 — 앞의 것이 이긴다. `AA_API_KEY` 는 Settings › Connections › API keys 의 Artificial Analysis 칸(D151)이고,
#: `ARTIFICIAL_ANALYSIS_API_KEY` 는 셸 · `.env` 에만 적는 다른 이름이다(Settings 는 이 이름을 쓰지 않고 설정 여부만 보인다, `api_keys.list_keys`).
KEY_ENV = "AA_API_KEY"
KEY_ENV_ALIASES = ("ARTIFICIAL_ANALYSIS_API_KEY",)
KEY_NAMES = (KEY_ENV, *KEY_ENV_ALIASES)
CACHE_TTL = 24 * 3600
_transport: Optional[httpx.AsyncBaseTransport] = None  # 테스트 주입용(openai_compat 패턴)
_fetch_lock = asyncio.Lock()  # 동시 요청의 중복 fetch 차단

# 설계 도구의 동기 갱신 — 화면용 TTL 과 별개다. 한 번의 호출이 ~1초(2026-09-29 실측 0.7~1.1s)라 하루 4번이면 AA 한도(하루 1,000)의 한참 아래다.
DESIGN_MAX_AGE = 6 * 3600       # 이보다 낡은 캐시는 도구가 부를 때 새로 받는다
MIN_ATTEMPT_GAP = 30 * 60       # 갱신에 실패한 뒤 다음 시도까지 — AA 가 죽었을 때 도구 호출마다 10초씩 잃지 않는다
COLD_ATTEMPT_GAP = 60           # 받아 둔 캐시가 아예 없을 때의 쿨다운 — 답할 자료가 없으니 30분씩 기다리게 하지 않는다
SYNC_TIMEOUT = 10.0             # HTTP 한 동작(연결·읽기)의 상한 — 연결은 5초. 총 시간은 SYNC_DEADLINE 이 자른다
SYNC_DEADLINE = 15.0            # 본문을 다 받는 총 상한 — 청크 사이에서 잰다(청크 하나를 기다리는 동안은 SYNC_TIMEOUT 이 자르므로 최악은 이 값 + SYNC_TIMEOUT). 한 바이트씩 흘리는 느린 응답이 락을 쥔 채 설계 턴을 잡지 못하게(동작마다 재는 timeout 은 44초도 통과했다)
MAX_BODY_BYTES = 16 * 1024 * 1024   # 본문 상한 — 지금 응답은 ~1MB 다. 넘으면 못 믿는 응답이라 스트림으로 읽다가 메모리에 다 올리기 전에 자른다
LOCK_WAIT = 3.0                 # 다른 스레드·프로세스가 받는 중이면 이만큼만 기다리고 캐시로 답한다
MIN_MODELS_FOR_SHRINK_CHECK = 20   # 캐시가 이만큼 크면 새 응답이 그 절반보다 작을 때 못 믿는다(작은 캐시는 아무 응답이나 받는다 — 못 헤어난다)
_sync_transport: Optional[httpx.BaseTransport] = None  # 테스트 주입용(동기 클라이언트)
_sync_lock = threading.Lock()   # 같은 프로세스의 스레드끼리 빠르게 줄 세운다 — 파일 락도 스레드를 막지만(핸들마다 따로 연다) 이쪽이 대기 예산을 아낀다

# AA 지수 4종은 전용 컬럼 — evals 잡동사니에 중복 수집하지 않음
_INDEX_FIELDS = (
    "artificial_analysis_intelligence_index",
    "artificial_analysis_agentic_index",
    "artificial_analysis_coding_index",
    "artificial_analysis_math_index",
)
_KNOWN_EVALS = ("mmlu_pro", "gpqa", "hle", "livecodebench", "scicode", "math_500", "aime")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def cache_path() -> Path:
    return storage.runs_dir() / "cache" / "aa_models.json"


def api_key() -> str:
    """AA 키 — `KEY_NAMES` 가운데 처음으로 비지 않은 값(앞뒤 공백을 걷는다), 없으면 빈 글자. `.env` 는 부르는 쪽이 먼저 올린다(`load_env`)."""
    for name in KEY_NAMES:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def has_key() -> bool:
    return bool(api_key())


_SCRUB_MIN = 4                  # 이보다 짧은 값은 걷지 않는다 — 한두 글자를 걷으면 문장이 망가지고 그런 값은 AA 키가 아니다


def _scrub(text: str, *sent: str) -> str:
    """화면 · 로그로 갈 수 있는 문장에서 키 값을 걷는다 — AA 의 오류 본문이 받은 키를 되돌려 줘도 `/benchmarks/aa` 의 `error` 로 나가지 않게.

    `sent` 는 그 요청에 실제로 실은 키다. 지금 환경의 두 이름 값만 걷으면 요청과 이 자리 사이에 키를 바꿔 넣었을 때(Settings 에서 회전) 보낸 옛 키가
    그대로 샌다 — 그래서 보낸 키와 지금 값을 함께 걷는다. 긴 값부터 걷고(한 키가 다른 키를 품어도 조각이 남지 않게), 본문은 200자에서 잘리므로 문장 끝에
    걸린 키의 앞부분도 걷는다."""
    values = {v.strip() for v in sent if isinstance(v, str)} | {(os.environ.get(name) or "").strip() for name in KEY_NAMES}
    for value in sorted((v for v in values if len(v) >= _SCRUB_MIN), key=lambda v: (-len(v), v)):
        text = text.replace(value, "[redacted]")
        cut = next((n for n in range(len(value) - 1, _SCRUB_MIN - 1, -1) if text.endswith(value[:n])), 0)
        if cut:
            text = text[:-cut] + "[redacted]"
    return text


def _warn_failed(kind: str, cache: Optional[dict[str, Any]]) -> None:
    """받기 실패 한 줄 — 닫힌 어휘(`_error_kind`)와 남은 캐시의 시각만 적는다. 예외 문장 · 본문 · 머리는 싣지 않는다(키가 섞일 수 있다)."""
    if cache:
        _log.warning("Artificial Analysis refresh failed (%s); keeping the cached data from %s", kind, cache.get("fetched_at"))
    else:
        _log.warning("Artificial Analysis refresh failed (%s); no cached data yet", kind)


# 못 잰 값이 0.0 으로 오는 칸 — 물리적으로 0 일 수 없다(0 tok/s · 0초 · $0 의 유료 모델)
_UNMEASURED_IF_ZERO = ("output_tps", "ttft_s", "price_in", "price_out", "price_blended")


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    if not any(isinstance(row.get(k), (int, float)) and not isinstance(row.get(k), bool) and row[k] <= 0
               for k in _UNMEASURED_IF_ZERO):
        return row
    return {**row, **{k: None for k in _UNMEASURED_IF_ZERO
                      if isinstance(row.get(k), (int, float)) and not isinstance(row.get(k), bool) and row[k] <= 0}}


def _load_cache() -> Optional[dict[str, Any]]:
    """{"fetched_at": iso, "models": [...]} 또는 None(없음/손상/모델 0개 = 동일 취급). 못 잰 0.0 은 None 으로 읽는다(옛 캐시도 마찬가지).

    모델이 하나도 없는 캐시는 없는 것으로 읽는다 — 예전 갱신이 `{"data": []}` 를 받아 0행으로 덮은 파일이 디스크에 남아 있을 수 있고, 그것을
    "방금 받은 신선한 캐시" 로 서빙하면 표가 6시간(화면은 24시간) 비어 있다.
    """
    p = cache_path()
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or not doc.get("fetched_at") or not isinstance(doc.get("models"), list) or not doc["models"]:
        return None
    doc["models"] = [_clean_row(m) if isinstance(m, dict) else m for m in doc["models"]]
    return doc


def cache_doc() -> Optional[dict[str, Any]]:
    """캐시 문서({"fetched_at", "models"}) — 네트워크·쓰기 없음. 못 잰 0.0 은 None 으로 읽는다. 없으면 None."""
    return _load_cache()


def cache_stamp() -> tuple:
    """캐시 파일의 (mtime, 크기) — 읽지 않는다. 캐시에서 무언가를 지어 기억하는 쪽(`aa_prices`)이 파일이 바뀌었는지만 본다(읽기는 `cache_doc()`)."""
    try:
        st = cache_path().stat()
    except OSError:
        return (None, None)
    return (st.st_mtime_ns, st.st_size)


def _save_cache(models: list[dict[str, Any]]) -> str:
    """원자 쓰기 — 구현은 `backend/atomic_io.py` 한 곳(Windows 공유 위반 재시도·tmp 정리). 반환 = fetched_at iso."""
    from backend import atomic_io

    fetched_at = datetime.now(timezone.utc).isoformat()
    atomic_io.write_json(cache_path(), {"fetched_at": fetched_at, "models": models},
                         indent=None, trailing_newline=False)
    return fetched_at


def _num(v: Any) -> Optional[float]:
    # bool 은 int 서브클래스 — 숫자로 오인 금지(storage.validate_benchmarks 관례)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        number = float(v)
    except OverflowError:               # JSON 정수 리터럴은 자릿수 제한이 없다
        return None
    return number if math.isfinite(number) else None       # NaN·Infinity 는 JSON 리터럴로 올 수 있고 그대로 저장하면 다른 소비자가 못 읽는 JSON 이 된다


def _text(value: Any, limit: int) -> Optional[str]:
    """AA 가 준 문자열 — 제어문자·짝 없는 서로게이트를 지우고 길이를 자른다. 이 값들은 모델이 읽는 도구 결과와 프롬프트에 실린다."""
    if not isinstance(value, str):
        return None
    return _CONTROL.sub("", value)[:limit].strip() or None


def _normalize(raw: Any) -> list[dict[str, Any]]:
    """AA 응답 → 평탄한 행 목록. 필드 부재/형태 변형(중첩·리스트/객체)에 관대."""
    items = raw.get("data") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("AA response format error (not a model list)")
    rows: list[dict[str, Any]] = []
    for m in items:
        name = _text(m.get("name"), 120) if isinstance(m, dict) else None
        if not name:
            continue
        evaluations = m.get("evaluations") if isinstance(m.get("evaluations"), dict) else {}
        pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        src: dict[str, Any] = {**evaluations, **pricing, **m}  # top-level 이 우선
        creator = src.get("model_creator")
        if isinstance(creator, dict):
            creator = creator.get("name")
        evals: dict[str, float] = {}
        for k in _KNOWN_EVALS:  # 알려진 벤치는 top-level 표기도 수용
            n = _num(src.get(k))
            if n is not None:
                evals[k] = n
        for k, v in evaluations.items():  # 그 외 evaluations 하위의 모든 숫자 점수 — 키도 AA 가 준 문자열이라 이름·제작사와 같이 씻는다
            key = _text(k, 60)
            n = _num(v)
            if key is not None and n is not None and key not in _INDEX_FIELDS and key not in evals:
                evals[key] = n
        rows.append({
            "name": name,
            "slug": _text(src.get("slug"), 120),
            "creator": _text(creator, 60),
            "release_date": _text(src.get("release_date"), 32),
            "context_window_tokens": _num(src.get("context_window_tokens")),
            "reasoning_model": src["reasoning_model"] if isinstance(src.get("reasoning_model"), bool) else None,
            "open_weights": src["open_weights"] if isinstance(src.get("open_weights"), bool) else None,
            "intelligence_index": _num(src.get("artificial_analysis_intelligence_index")),
            "agentic_index": _num(src.get("artificial_analysis_agentic_index")),
            "coding_index": _num(src.get("artificial_analysis_coding_index")),
            "math_index": _num(src.get("artificial_analysis_math_index")),
            "output_tps": _num(src.get("median_output_tokens_per_second")),
            "ttft_s": _num(src.get("median_time_to_first_token_seconds")),
            "price_in": _num(src.get("price_1m_input_tokens")),
            "price_out": _num(src.get("price_1m_output_tokens")),
            "price_blended": _num(src.get("price_1m_blended_3_to_1")),
            "evals": evals,
        })
    return [_clean_row(r) for r in rows]


_SCORE_FIELDS = ("intelligence_index", "agentic_index", "coding_index", "math_index")


def _has_score(row: dict[str, Any]) -> bool:
    """점수가 하나라도 있는 행인가 — AA 지수 넷 가운데 하나, 또는 `evals` 의 평가 하나(`_normalize` 가 숫자만 담는다)."""
    return bool(row.get("evals")) or any(row.get(k) is not None for k in _SCORE_FIELDS)


def _reject_implausible(models: list[dict[str, Any]], cache: Optional[dict[str, Any]]) -> None:
    """받은 목록이 못 믿을 모양이면 ValueError(→ bad_payload) — 좋은 캐시를 빈 목록·거의 빈 목록·지표 없는 껍데기로 덮지 않는다.

    stale-if-error 는 예외에만 듣는다. HTTP 200 에 `{"data": []}` 가 오면 예외 없이 캐시가 0행으로 바뀌고 "방금 받음" 이 되어 6시간(화면은
    24시간) 동안 빈 시장을 서빙했다. 절반 넘는 행에 점수가 하나도 없으면 스키마가 바뀐 것이다(평가 묶음 `evaluations` 의 이름이 바뀌면 모든 행이
    껍데기가 된다) — 조용히 받는 것보다 낡은 캐시로 답하고 실패를 알리는 쪽이 낫다. `cache` 를 주면 이전 행 수의 절반 미만도 거부한다(사람이
    누른 새로고침은 이 비율 검사를 건너뛴다).

    지능 지수 하나의 비율로 재지 않는다. AA 는 2026-10-28 의 마지막 정상 받기 뒤로 지수를 새 판으로 다시 매기면서 2026년 3월 이후 모델의 일부
    (2026-11-04 실측 723행 중 97행)에만 값을 내고 코딩 · 수학 지수는 모두 비웠다. 지수 비율을 재던 옛 검사는 그 뒤의 모든 응답(사람이 누른
    새로고침까지)을 거절해 캐시가 그날에 멈췄다. 평가 점수는 그때도 대부분의 행에 있었다.
    """
    if not models:
        raise ValueError("AA response has no usable model rows")
    scored = sum(1 for m in models if _has_score(m))
    if scored * 2 < len(models):
        raise ValueError("AA response has too few scored models")
    old = (cache or {}).get("models") or []
    if len(old) >= MIN_MODELS_FOR_SHRINK_CHECK and len(models) * 2 < len(old):
        raise ValueError("AA response is much smaller than the cache")


def _check_declared_size(resp: httpx.Response) -> None:
    """선언된 본문 크기가 상한을 넘으면 한 바이트도 읽기 전에 거른다(압축된 크기 기준 — 풀린 크기는 읽는 도중에 잰다)."""
    declared = resp.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ValueError("AA response is too large")


class _AAHttpError(RuntimeError):
    """화면용 경로(`get_models`)의 비-200 — 문장(Benchmarks 의 Details)은 그대로 두고 상태 코드를 같이 든다. 로그는 코드만 적는다."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


async def _fetch_live(key: Optional[str] = None) -> list[dict[str, Any]]:
    """`key` 는 부르는 쪽이 이 요청에 싣기로 잡은 키다(없으면 지금 환경의 값) — 오류 문장을 걷는 쪽(`get_models`)이 같은 값을 쥔다."""
    import httpx

    key = api_key() if key is None else key
    body = bytearray()
    with _quiet_transport_logs():       # httpcore 의 DEBUG 줄은 응답의 날 바이트를 오류 문장보다 먼저 남긴다
        async with httpx.AsyncClient(timeout=30.0, transport=_transport) as client:
            async with client.stream("GET", AA_URL, headers={"x-api-key": key}) as resp:
                if resp.status_code != 200:
                    async for chunk in resp.aiter_bytes():          # 오류 본문은 머리만 읽는다 — 어떤 크기든 메모리에 다 올리지 않는다
                        body += chunk
                        if len(body) >= 200:
                            break
                    raise _AAHttpError(resp.status_code,
                                       f"AA api {resp.status_code}: {_text(bytes(body[:200]).decode('utf-8', 'replace'), 200) or ''}")
                _check_declared_size(resp)
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BODY_BYTES:      # 헤더 없이(청크 전송) 오거나 압축을 풀면 커지는 본문은 읽는 도중에 자른다
                        raise ValueError("AA response is too large")
    return _normalize(json.loads(bytes(body)))  # 비-JSON 이면 ValueError 전파


def _is_fresh(cache: Optional[dict[str, Any]]) -> bool:
    age = _age_s(cache, datetime.now(timezone.utc))
    return age is not None and age < CACHE_TTL


def _served(cache: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"status": "ok", "source": "cache", "fetched_at": cache["fetched_at"],
            "error": None, "models": cache["models"], **extra}


async def get_models(refresh: bool = False) -> dict[str, Any]:
    """캐시 상태기계 — 항상 dict 반환(호출부는 200 고정, status 로 구분).

    fresh 캐시 → 그대로 / 키 없음 → 캐시 or no_key / 그 외 라이브 fetch,
    실패 시 만료 캐시라도 서빙(stale) — 캐시조차 없으면 error.
    """
    import httpx

    load_env()
    cache = _load_cache()
    if _is_fresh(cache) and not refresh:
        return _served(cache)
    if not has_key():
        if cache:  # 키가 사라져도 만료 캐시로 계속 동작 — UI 가 key_missing 안내
            return _served(cache, key_missing=True)
        # 호스트 무관 문장(S19) — Settings 의 AA 칸은 재시작 없이 먹고, 설치본에는 레포의 .env 도 백엔드만 다시 켜는 길도 없다
        return {"status": "no_key", "source": None, "fetched_at": None,
                "error": "No AA_API_KEY — add it in Settings › API keys", "models": []}
    async with _fetch_lock:
        cache = _load_cache()  # 락 대기 중 다른 요청이 갱신했으면 재사용(중복 fetch 방지)
        if _is_fresh(cache) and not refresh:
            return _served(cache)
        key = api_key()                             # 이 요청에 실을 키를 한 번만 읽는다 — 오류 문장은 이 값으로 걷는다(그사이 키가 바뀌어도 보낸 키가 새지 않게)
        try:
            models = await _fetch_live(key)
            _reject_implausible(models, None if refresh else cache)
            fetched_at = _save_cache(models)        # 쓰기 실패도 같은 자리에서 받는다 — 이 함수는 항상 dict 를 돌려준다
        except (httpx.HTTPError, RuntimeError, ValueError, OSError, TypeError) as e:
            kind = _error_kind(e)
            _warn_failed(kind, cache)
            error = _scrub(str(e), key)
            if cache:
                return {"status": "stale", "source": "cache", "fetched_at": cache["fetched_at"],
                        "error": error, "error_kind": kind, "models": cache["models"]}
            return {"status": "error", "source": None, "fetched_at": None,
                    "error": error, "error_kind": kind, "models": []}
        return {"status": "ok", "source": "live", "fetched_at": fetched_at,
                "error": None, "models": models}


# ── 설계 도구용 동기 갱신 ─────────────────────────────────────────────────
# 도구 핸들러는 작업 스레드에서 도는 동기 함수다(PlatformToolSession.call_tool → to_thread). 위 async 경로(`_fetch_lock`)는
# 이벤트 루프 하나에 묶인 asyncio.Lock 이라 여기서 못 쓴다 — 스레드끼리는 threading.Lock, 프로세스끼리는 filelock 이다
# (claude 같은 CLI 실행체는 도구를 별도 프로세스(`platform_server`)로 띄운다). 예외 본문은 돌려주지 않는다 — 도구 결과는 모델이 읽는다.

class _AAStatusError(Exception):
    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


def _lock_path() -> Path:
    return cache_path().with_name("aa_models.lock")


def _attempt_path() -> Path:
    return cache_path().with_name("aa_models.attempt.json")


CLOCK_SKEW = 300                # 이보다 미래인 fetched_at 은 시계 오차가 아니라 못 믿는 값이다


def _age_s(cache: Optional[dict[str, Any]], now: datetime) -> Optional[float]:
    """캐시 나이(초) — 모르면 None. 몇 초 앞선 시각(같은 프로세스에서 기다리던 쪽의 `now` 가 받은 쪽의 fetched_at 보다 이르다)은 0 으로 자르되,
    시계가 튀어 하루 뒤·100년 뒤로 찍힌 값은 나이를 모르는 것으로 본다 — 0 으로 자르면 실제 시각이 따라잡을 때까지 영원히 신선하다."""
    if not cache:
        return None
    try:
        fetched = datetime.fromisoformat(str(cache["fetched_at"]))
    except (KeyError, ValueError):
        return None
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    try:
        delta = (now - fetched).total_seconds()
    except OverflowError:
        return None
    return None if delta < -CLOCK_SKEW else max(0.0, delta)


def cache_status(now: Optional[datetime] = None) -> dict[str, Any]:
    """캐시 나이만 본다(네트워크·쓰기 없음) — {"fetched_at": iso|None, "age_s": float|None}."""
    cache = _load_cache()
    return {"fetched_at": (cache or {}).get("fetched_at"), "age_s": _age_s(cache, now or datetime.now(timezone.utc))}


_KIND_OK = re.compile(r"http_\d{3}|timeout|network|bad_payload|io|error")


def _error_kind(exc: BaseException) -> str:
    """닫힌 어휘 — 예외 문구·URL·헤더는 모델이 읽는 도구 결과와 로그에 실리면 안 된다."""
    import httpx

    if isinstance(exc, (_AAStatusError, _AAHttpError)):
        return f"http_{exc.code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return "network"
    if isinstance(exc, ValueError):
        return "bad_payload"
    if isinstance(exc, OSError):
        return "io"
    return "error"


def _fetch_live_sync(key: Optional[str] = None) -> list[dict[str, Any]]:
    """`key` 는 부르는 쪽이 이 요청에 싣기로 잡은 키다(없으면 지금 환경의 값). 예외 문장은 걷지 않는다 — 문장을 밖으로 내는 쪽은 `fetch_models_sync` 를
    지나고, 설계 도구(`refresh_if_stale_sync`)는 닫힌 어휘만 낸다."""
    import httpx

    key = api_key() if key is None else key
    deadline = time.monotonic() + SYNC_DEADLINE
    body = bytearray()
    # httpcore 의 DEBUG 줄은 응답의 날 바이트를 오류 문장보다 먼저 남긴다 — 이 요청이 도는 동안 그 줄을 버린다
    with _quiet_transport_logs(), httpx.Client(timeout=httpx.Timeout(SYNC_TIMEOUT, connect=5.0), transport=_sync_transport) as client:
        with client.stream("GET", AA_URL, headers={"x-api-key": key}) as resp:
            if resp.status_code != 200:
                raise _AAStatusError(resp.status_code)
            _check_declared_size(resp)
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > MAX_BODY_BYTES:
                    raise ValueError("AA response is too large")
                if time.monotonic() > deadline:            # timeout 은 동작마다 재서 한 바이트씩 오는 응답을 못 자른다
                    raise httpx.ReadTimeout("AA response is too slow")
    return _normalize(json.loads(bytes(body)))      # 비-JSON 이면 ValueError


class AAFetchError(RuntimeError):
    """동기 받기(`fetch_models_sync`)의 실패. 문장은 그 요청에 실은 키와 지금 환경의 키를 걷은 것이고(`_scrub`), `kind` 는 닫힌 어휘(`_error_kind`)다.
    원래 예외는 사슬로 붙이지 않는다 — httpx 가 내는 문장(잘못된 chunk 머리라면 그 머리의 날 바이트)에 키가 섞여 있을 수 있다."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def fetch_models_sync(key: Optional[str] = None) -> list[dict[str, Any]]:
    """AA 를 한 번 받는다(동기, 캐시는 쓰지 않는다) — 이 모듈 밖에서 받은 결과나 오류 문장을 쓰는 쪽(`profile_sources`)이 부르는 문.
    `key` 는 그 요청에 실을 키다(없으면 지금 환경의 값). 어떤 실패든 키를 걷은 `AAFetchError` 하나로 바꾼다 — 부르는 쪽이 그 문장을 로그 · 화면에 실어도
    보낸 키가 나가지 않는다(요청 사이에 키를 바꿔 넣었어도)."""
    key = api_key() if key is None else key
    try:
        return _fetch_live_sync(key)
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 문장을 걷어 다시 낸다
        kind, text = _error_kind(exc), _scrub(f"{type(exc).__name__}: {exc}", key)
    raise AAFetchError(kind, text)          # except 밖에서 낸다 — 원래 예외가 `__context__` 로 따라가지 않게


def _read_attempt() -> Optional[dict[str, Any]]:
    try:
        doc = json.loads(_attempt_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return doc if isinstance(doc, dict) else None


def _write_attempt(now: datetime, ok: bool, kind: Optional[str]) -> None:
    from backend import atomic_io

    try:
        atomic_io.write_json(_attempt_path(), {"at": now.isoformat(), "ok": ok, "kind": kind},
                             indent=None, trailing_newline=False)
    except OSError:
        pass                            # 표식이 안 써져도 갱신 결과는 그대로 유효하다 — 다음 호출이 한 번 더 시도할 뿐이다


def _cooling_down(now: datetime, *, cold: bool) -> Optional[str]:
    """최근 실패가 쿨다운 안이면 그 종류(닫힌 어휘)를, 아니면 None. `cold`(캐시 없음)는 짧은 쿨다운이다.

    `now` 는 호출이 시작될 때 잰 값이라 락을 기다린 쪽의 `now` 가 표식을 쓴 쪽보다 이를 수 있다 — 몇 초 앞선 표식도 쿨다운으로 본다(안 보면 먼저
    들어와 기다린 쪽이 앞선 쪽의 실패를 못 보고 AA 를 다시 두드린다). 시계가 튀어 `CLOCK_SKEW` 보다 더 미래로 찍힌 표식은 못 믿는 값이라 무시한다.
    """
    marker = _read_attempt()
    if not marker or marker.get("ok") is not False:
        return None
    try:
        last = datetime.fromisoformat(str(marker["at"]))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if -CLOCK_SKEW <= (now - last).total_seconds() < (COLD_ATTEMPT_GAP if cold else MIN_ATTEMPT_GAP):
            kind = marker.get("kind")
            return kind if isinstance(kind, str) and _KIND_OK.fullmatch(kind) else "error"
    except (KeyError, ValueError, OverflowError):
        pass
    return None


def refresh_if_stale_sync(max_age: float = DESIGN_MAX_AGE, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """캐시가 `max_age` 초보다 낡았으면 AA 에서 새로 받는다(동기). 항상 dict — 캐시가 있으면 어떤 실패에도 그 캐시가 서빙된다.

    status: `fresh`(받지 않음) · `refreshed`(방금 받음) · `stale`(받기 실패 — 낡은 캐시) · `no_key`(키 없음 — 캐시로 답) ·
    `no_data`(키도 캐시도 없음) · `error`(캐시 없이 받기 실패) · `cooldown`(최근 실패 — 30분간, 캐시가 없으면 1분간 다시 안 건다) ·
    `busy`(다른 쪽이 받는 중). 받은 목록이 못 믿을 모양이면(`_reject_implausible`) 캐시를 덮지 않고 `stale` + `bad_payload` 다.
    """
    load_env()
    now = now or datetime.now(timezone.utc)
    cache = _load_cache()

    def out(status: str, **extra: Any) -> dict[str, Any]:
        return {"status": status, "fetched_at": (cache or {}).get("fetched_at"), "age_s": _age_s(cache, now), **extra}

    def fresh() -> bool:
        age = _age_s(cache, now)
        return age is not None and age < max_age

    if fresh():
        return out("fresh")
    if not has_key():
        return out("no_key" if cache else "no_data")
    if kind := _cooling_down(now, cold=not cache):
        return out("cooldown", error_kind=kind)
    started = time.monotonic()
    if not _sync_lock.acquire(timeout=LOCK_WAIT):
        return out("busy")
    try:
        try:
            with filelock.exclusive(_lock_path(), timeout=max(0.1, LOCK_WAIT - (time.monotonic() - started))):
                cache = _load_cache()           # 락을 기다리는 사이 다른 쪽이 이미 받았을 수 있다
                if fresh():
                    return out("fresh")
                if kind := _cooling_down(now, cold=not cache):      # 앞선 쪽이 방금 실패했으면 그 표식을 따른다(줄 선 N 명이 AA 를 N 번 두드리지 않게)
                    return out("cooldown", error_kind=kind)
                try:
                    models = _fetch_live_sync()
                    _reject_implausible(models, cache)
                except Exception as exc:        # noqa: BLE001 — 도구 호출은 죽지 않는다: 낡은 캐시로 답한다
                    kind = _error_kind(exc)
                    _write_attempt(now, False, kind)
                    _warn_failed(kind, cache)
                    return out("stale" if cache else "error", error_kind=kind)
                try:
                    fetched_at = _save_cache(models)
                except OSError:                 # 로컬 쓰기 실패는 AA 의 잘못이 아니다 — 쿨다운을 걸지 않는다(다음 호출이 바로 다시 시도한다)
                    _warn_failed("io", cache)
                    return out("stale" if cache else "error", error_kind="io")
                except (ValueError, TypeError) as exc:      # 받은 값을 JSON 으로 못 쓴다 — 같은 응답은 다시 받아도 같으니 쿨다운을 건다(도구 호출은 죽지 않는다)
                    kind = _error_kind(exc)
                    _write_attempt(now, False, kind)
                    _warn_failed(kind, cache)
                    return out("stale" if cache else "error", error_kind=kind)
                _write_attempt(now, True, None)
                cache = {"fetched_at": fetched_at, "models": models}
                return out("refreshed")
        except TimeoutError:
            return out("busy")
        except OSError:                         # 잠금 파일을 못 여는 경우 — 캐시로 답한다(경로·문구는 싣지 않는다)
            return out("stale" if cache else "error", error_kind="io")
    finally:
        _sync_lock.release()


# ── 백그라운드 자동 갱신(D42) — 탭 접속이 없어도 캐시를 신선하게 ──────────
AUTO_REFRESH_INTERVAL = 6 * 3600  # TTL(24h)의 1/4 간격으로 만료 감지


async def refresh_once() -> dict[str, Any]:
    """루프의 한 바퀴 — `get_models()`(캐시가 24시간 안이면 받지 않는다 · 실패는 거기서 경고 한 줄)를 부른 뒤, 키가 있으면 받아 둔 AA 가격과
    카탈로그 공식 단가의 어긋남을 로그에 남긴다(`aa_prices.log_mismatches` — 같은 어긋남은 한 번만). 화면을 아무도 안 열어도 하루 한 번 알린다."""
    res = await get_models()
    if has_key():
        from backend import aa_prices

        try:
            await asyncio.to_thread(aa_prices.log_mismatches)
        except Exception as exc:  # noqa: BLE001 — 가격 점검이 갱신 루프를 죽이지 않는다
            _log.warning("Artificial Analysis price check failed (%s)", type(exc).__name__)
    return res


async def auto_refresh_loop(interval: float = AUTO_REFRESH_INTERVAL) -> None:
    """주기적으로 `refresh_once()` 호출 — 신선 캐시면 no-op, 만료면 그때만 라이브 fetch(하루 한 번).

    get_models() 가 예외를 밖으로 던지지 않지만(상태 dict 반환), 루프 생존을 위해
    방어적으로 삼킨다. CancelledError 는 Exception 이 아니라 shutdown 시 정상 전파."""
    while True:
        try:
            await refresh_once()
        except Exception:  # noqa: BLE001 — 갱신 루프는 죽지 않는다
            pass
        await asyncio.sleep(interval)
