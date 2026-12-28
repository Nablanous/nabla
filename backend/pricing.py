"""단가표 → 호출 비용(USD).

엔트리의 `pricing` 을 읽는다 — `registry/model-catalog.json` 의 조합 단가가 `backend/model_catalog.py` 의 투영으로 이 모양이 된다
(`catalog: true` 표지). 구독·무단가(`pricing: null`)는 None 이다 — 0 이 아니라 "모른다" 다(그때는 구독 엔트리에 한해 어댑터가 보고한
비용이 폴백이고, 비-네이티브 끝점은 폴백 없이 모름이다, `SquadRunner._call_cost`).

    "pricing": {
      "input_per_mtok": 0.15,            # 캐시에 안 걸린 입력
      "output_per_mtok": 0.6,
      "cached_input_per_mtok": 0.003,     # 선택 — 캐시에 걸린 입력. 없으면 입력 단가로 센다
      "tiers": [                          # 선택 — 긴 프롬프트 요금. 문턱은 벤더 문구대로 초과(`prompt_tokens_over`) 또는 이상(`prompt_tokens_at_least`)
        {"prompt_tokens_at_least": 200000, "input_per_mtok": 4.0, "output_per_mtok": 12.0, "cached_input_per_mtok": 1.0}
      ],
      "steps": [                          # 선택 — 날짜부터 바뀌는 단가(그 UTC 날짜의 0시부터, 날짜 순)
        {"from": "2026-12-01", "input_per_mtok": 4.0, "output_per_mtok": 20.0, "cached_input_per_mtok": 0.2}
      ],
      "peak": {                           # 선택 — 시간대 요금
        "multiplier": 2.0,
        "utc_windows": [["01:00", "04:00"], ["06:00", "10:00"]],
        "weekdays": [0, 1, 2, 3, 4]       # 월=0. 없으면 매일
      },
      "submodels": {                      # 선택 — 기본 모델과 단가가 다른 서브모델
        "deepseek-v4-pro": {"input_per_mtok": 0.66, "output_per_mtok": 1.98, "cached_input_per_mtok": 0.022}
      }
    }

맨 위 단가는 **기본 모델**(`api.model`)의 것이다. 노드가 다른 서브모델을 골랐고 `submodels` 에 그 행이 있으면 그 행의
단가를 쓴다 — 단가 셋(입력·출력·캐시)과 긴 프롬프트 구간 · 날짜 단계는 행이 **통째로** 갈아 끼우고(행에 캐시 단가가 없으면 캐시분도 그 행의 입력
단가다), `peak` 같은 나머지는 물려받는다. 행이 없는 서브모델은 손으로 쓴 단가표(`catalog` 표지 없음)면 기본 모델 단가로 센다(어림이다).
카탈로그가 채운 단가표(`catalog: true`)는 어림하지 않는다 — 카탈로그에 단가가 없는 모델은 비용을 **모른다**(다른 모델의 값으로 짓지 않는다).
단가 셋의 입력 · 출력 중 하나라도 숫자가 아니면 그 단가표는 없는 것이다(반쪽 단가로 0 을 짓지 않는다).

세 겹은 이 순서로 겹친다. (1) **날짜 단계** — 호출 시각 `at`(UTC) 이하의 마지막 단계가 단가 셋과 구간을 통째로 갈아 끼운다(단계가 구간을
안 적었으면 그 기간에는 긴 프롬프트 요금이 없다 — 카탈로그 검증기가 그래서 단계마다 구간을 명시하게 한다). `at` 이 없으면 맨 위 단가다. (2) **긴 프롬프트
구간** — 요청 하나의 프롬프트 길이(캐시 포함 총 입력)가 문턱에 닿으면 그 요청 **전체**를 그 구간의 단가로 센다(문턱을 넘은 부분만이 아니다 — 벤더 규칙). 닿은
구간 가운데 문턱이 가장 높은 것이고, 구간도 단가 셋을 통째로 갈아 끼운다. (3) **시간대 요금** — 그렇게 센 값에 피크 배수를 곱한다.
깨진 단계 · 구간(날짜 · 문턱 · 단가가 틀린 것)은 없는 것으로 읽는다 — 깨진 피크 선언과 같다(실행을 막지 않는다).

토큰 규약은 어댑터 공통이다(`claude_cli._parse` 의 주석): `tokens.input` 은 **캐시 포함** 총 입력이고
`tokens.cached` 는 그 안의 부분집합이다. 그래서 캐시 단가가 있으면 `input - cached` 와 `cached` 를 따로 센다.
구간은 **요청 하나**의 길이로 고른다. 여러 요청을 합친 토큰(`requests` ≥ 2 — 도구 라운드를 더한 `openai_compat._metered`)은 요청별 사용량
(`per_request`: `[{input, output, cached}]`, 줄 수와 합이 합계와 같아야 한다)이 있으면 요청마다 구간을 골라 더한다. 내역이 없는데 합계가 어느 구간의
문턱에 닿으면 어느 요청이 구간에 들었는지 알 수 없다 — 그 비용은 **모른다**(None, 어림하지 않는다). 합계가 문턱 아래면 어느 요청도 구간에 들 수 없으니
합계 그대로가 정확하다.

보내기 전의 예약(`spend_guard`)은 정산이 고를 수 있는 가장 비싼 단가로 잡는다(`bound_rates` — 지금의 날짜 단계와 하루 안에 올 단계, 입력 상한이 닿는
구간 가운데 최댓값). 승인 카드의 견적(`spend_gate.estimate`)도 같은 선택(`step_at` · `request_cost`)을 쓴다 — 단가를 고르는 규칙은 이 모듈 하나다.

시간대 요금은 벤더가 공휴일을 빼는 경우가 있다(DeepSeek: 중국 공휴일 제외). 그 달력은 여기 없다 —
공휴일의 피크 창은 비싸게 어림된다(덜 세는 쪽이 아니라 더 세는 쪽으로 틀린다).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterator, Optional


def _num(value: Any) -> float:
    """수가 아니면 0 — 단가표의 오타가 실행을 막으면 안 된다."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _clock(text: Any) -> Optional[time]:
    try:
        hh, mm = str(text).split(":", 1)
        return time(int(hh), int(mm))
    except (TypeError, ValueError):
        return None


def _utc(at: datetime) -> datetime:
    """시각을 UTC 로 — 시간대가 없는 값은 UTC 로 읽는다(피크 창 · 날짜 단계가 같은 규칙이다)."""
    return at.astimezone(timezone.utc) if at.tzinfo else at.replace(tzinfo=timezone.utc)


def in_peak(peak: Any, at: datetime) -> bool:
    """`at` 이 피크 창 안인가. 창은 [시작, 끝) 이고 UTC 로 읽는다. 선언이 깨졌으면 False."""
    if not isinstance(peak, dict):
        return False
    moment = _utc(at)
    days = peak.get("weekdays")
    if isinstance(days, list) and days and moment.weekday() not in days:
        return False
    now = moment.time().replace(tzinfo=None)
    for window in peak.get("utc_windows") or []:
        if not isinstance(window, (list, tuple)) or len(window) != 2:
            continue
        start, end = _clock(window[0]), _clock(window[1])
        if start is None or end is None:
            continue
        if start <= now < end:
            return True
    return False


def peak_multiplier(pricing: Any, at: Optional[datetime]) -> float:
    """이 시각의 요금 배수 — 피크 선언이 없거나 시각을 모르면 1."""
    if not isinstance(pricing, dict) or at is None:
        return 1.0
    peak = pricing.get("peak")
    if not in_peak(peak, at):
        return 1.0
    mult = _num(peak.get("multiplier"))
    return mult if mult > 0 else 1.0


_RATE_KEYS = ("input_per_mtok", "output_per_mtok", "cached_input_per_mtok")
#: 단가 셋과 함께 행 · 단계가 통째로 갈아 끼우는 칸 — 기본 모델의 긴 프롬프트 구간 · 날짜 단계가 다른 단가의 행으로 새지 않는다
_PRICE_KEYS = (*_RATE_KEYS, "tiers", "steps")
#: 긴 프롬프트 구간의 문턱 — 벤더 문구를 그대로 옮긴다: 초과(`>`)와 이상(`>=`)
_OVER, _AT_LEAST = "prompt_tokens_over", "prompt_tokens_at_least"
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _count(value: Any) -> bool:
    return _is_num(value) and math.isfinite(value) and value >= 0


def _has_rates(table: Any) -> bool:
    return isinstance(table, dict) and all(_is_num(table.get(k)) for k in ("input_per_mtok", "output_per_mtok"))


def _step_day(step: Any) -> Optional[date]:
    raw = step.get("from") if isinstance(step, dict) else None
    if not isinstance(raw, str) or not _DAY.fullmatch(raw):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def step_at(table: Optional[dict[str, Any]], at: Optional[datetime]) -> Optional[dict[str, Any]]:
    """이 시각에 유효한 단가표 — 날짜 단계(`steps`)가 있으면 `at`(UTC 날짜) 이하인 마지막 단계의 단가 셋과 구간이 맨 위를 통째로 갈아 끼운 사본이다
    (단계 목록은 빠진다 — 그 순간의 단가표다). 단계가 없거나 `at` 이 없으면 그대로이고, 아직 어느 단계도 오지 않았으면 맨 위 단가 그대로다."""
    if not isinstance(table, dict) or at is None or "steps" not in table:
        return table
    day = _utc(at).date()
    current: Optional[tuple[date, dict[str, Any]]] = None
    for step in table.get("steps") if isinstance(table.get("steps"), list) else []:
        start = _step_day(step)
        if start is None or start > day or not _has_rates(step):
            continue
        if current is None or start >= current[0]:
            current = (start, step)
    out = {k: v for k, v in table.items() if k != "steps"}
    if current is None:
        return out
    out = {k: v for k, v in out.items() if k not in _PRICE_KEYS}
    out.update({k: current[1][k] for k in (*_RATE_KEYS, "tiers") if k in current[1]})
    return out


def _threshold(tier: Any) -> Optional[tuple[int, bool]]:
    """구간의 문턱 `(토큰 수, 이상인가)` — 문턱 칸이 꼭 하나이고 양의 정수가 아니면 None(깨진 구간)."""
    if not isinstance(tier, dict):
        return None
    keys = [k for k in (_OVER, _AT_LEAST) if k in tier]
    if len(keys) != 1:
        return None
    n = tier[keys[0]]
    if not (isinstance(n, int) and not isinstance(n, bool) and n > 0):
        return None
    return n, keys[0] == _AT_LEAST


def _valid_tiers(table: Any) -> Iterator[tuple[tuple[int, bool], dict[str, Any]]]:
    """단가표의 깨지지 않은 구간들 — `(문턱, 구간)`. 문턱이 틀리거나 단가가 반쪽인 구간은 없는 것이다."""
    tiers = table.get("tiers") if isinstance(table, dict) else None
    for tier in tiers if isinstance(tiers, list) else []:
        limit = _threshold(tier)
        if limit is not None and _has_rates(tier):
            yield limit, tier


def _reaches(limit: tuple[int, bool], prompt: float) -> bool:
    """초과 문턱(`prompt_tokens_over: N`)은 N 을 넘어야 닿고 이상 문턱(`prompt_tokens_at_least: N`)은 N 에서 닿는다."""
    n, inclusive = limit
    return prompt >= n if inclusive else prompt > n


def tier_rates(table: dict[str, Any], prompt: float) -> dict[str, Any]:
    """이 프롬프트 길이에 매기는 단가 셋 — 닿은 구간 가운데 문턱이 가장 높은 것의 단가 셋, 닿은 구간이 없으면 맨 위 단가 셋."""
    best: Optional[tuple[tuple[int, bool], dict[str, Any]]] = None
    for limit, tier in _valid_tiers(table):
        if not _reaches(limit, prompt):
            continue
        rank = (limit[0], not limit[1])               # 같은 N 이면 초과 문턱이 더 높다(N + 1 부터)
        if best is None or rank > best[0]:
            best = (rank, tier)
    source = best[1] if best is not None else table
    return {k: source[k] for k in _RATE_KEYS if k in source}


def tiered(table: Any) -> bool:
    """단가표나 그 날짜 단계 어느 하나에라도 긴 프롬프트 구간이 있는가 — 여러 요청을 합친 사용량에 요청별 내역이 필요한지 가른다(`usage_api_cost`)."""
    if not isinstance(table, dict):
        return False
    steps = table.get("steps") if isinstance(table.get("steps"), list) else []
    return any(next(_valid_tiers(t), None) is not None for t in (table, *steps))


def _breakdown(tokens: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    """요청별 사용량(`tokens.per_request`)이 합계와 맞으면 그 줄들, 아니면 None. 줄마다 입력 · 출력이 0 이상의 수여야 하고, 요청 수(`requests`)와
    입력 · 출력 · 캐시의 합이 합계 칸과 같아야 한다 — 어긋난 내역으로 비용을 짓지 않는다."""
    rows = tokens.get("per_request")
    if not (isinstance(rows, list) and rows and all(
            isinstance(r, dict) and _count(r.get("input")) and _count(r.get("output")) and (r.get("cached") is None or _count(r.get("cached")))
            for r in rows)):
        return None
    n = tokens.get("requests")
    if isinstance(n, int) and not isinstance(n, bool) and n != len(rows):
        return None
    for key in ("input", "output", "cached"):
        total = tokens.get(key)
        if _count(total) and not math.isclose(math.fsum(_num(r.get(key)) for r in rows), float(total), abs_tol=1e-9):
            return None
    return rows


def requests_of(table: dict[str, Any], tokens: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    """이 사용량을 이루는 요청들 — 맞는 요청별 내역이 있으면 그 줄들, 요청 하나이거나 합계가 어느 구간의 문턱에도 닿지 않으면 사용량 그대로 한 줄.
    여러 요청을 합쳤는데(`requests` ≥ 2) 내역이 없고 합계가 문턱에 닿으면 None — 어느 요청이 구간에 들었는지 알 수 없어 정확한 비용을 셀 수 없다."""
    rows = _breakdown(tokens)
    if rows is not None:
        return rows
    n = tokens.get("requests")
    several = isinstance(n, int) and not isinstance(n, bool) and n > 1
    if several and any(_reaches(limit, _num(tokens.get("input"))) for limit, _ in _valid_tiers(table)):
        return None
    return [tokens]


def request_cost(table: dict[str, Any], usage: dict[str, Any]) -> float:
    """요청 하나의 비용(USD, 반올림 · 피크 배수 전) — 그 요청의 프롬프트 길이(캐시 포함 총 입력)로 고른 구간의 단가 셋. `table` 은 그 시각의 단가표다(`step_at`)."""
    total_in = _num(usage.get("input"))
    rates = tier_rates(table, total_in)
    rate_in = _num(rates.get("input_per_mtok"))
    cached_rate = rates.get("cached_input_per_mtok")
    if _is_num(cached_rate):
        # 캐시분은 입력의 부분집합이다 — 입력보다 크게 보고돼도 입력을 넘겨 세지 않는다
        cached = min(max(_num(usage.get("cached")), 0.0), total_in)
        cost_in = (total_in - cached) / 1e6 * rate_in + cached / 1e6 * float(cached_rate)
    else:
        cost_in = total_in / 1e6 * rate_in
    return cost_in + _num(usage.get("output")) / 1e6 * _num(rates.get("output_per_mtok"))


#: 예약이 내다보는 거리 — 요청 하나가 정산까지 하루를 넘기지 않는다고 본다. 그 안에 시작하는 날짜 단계의 단가도 예약에 든다
BOUND_HORIZON = timedelta(days=1)


def bound_rates(table: Optional[dict[str, Any]], *, prompt: float, at: Optional[datetime]) -> dict[str, float]:
    """보내기 전 예약에 쓰는 가장 비싼 단가(입력 · 출력, USD / 1M) — `at` 의 날짜 단계와 `at` 뒤 하루 안에 시작하는 단계 각각에서, 맨 위 단가와
    `prompt`(입력 토큰의 상한) 이하로 닿을 수 있는 모든 구간 가운데 최댓값이다. 캐시 할인은 쓰지 않는다(입력은 입력 · 캐시 단가 가운데 큰 쪽).
    정산(`cost_usd`)은 실제 길이 · 시각으로 그 가운데 하나를 고르므로 이 값을 넘지 않는다. `at` 이 없으면 모든 단계를 본다."""
    if not isinstance(table, dict):
        return {"input_per_mtok": 0.0, "output_per_mtok": 0.0}
    if at is not None:
        tables = [step_at(table, at), step_at(table, at + BOUND_HORIZON)]
    else:
        starts = [d for d in (_step_day(s) for s in (table.get("steps") if isinstance(table.get("steps"), list) else [])) if d is not None]
        tables = [{k: v for k, v in table.items() if k != "steps"},
                  *(step_at(table, datetime.combine(d, time(), tzinfo=timezone.utc)) for d in starts)]
    best_in = best_out = 0.0
    for t in tables:
        if not isinstance(t, dict):
            continue
        for rates in (t, *(tier for limit, tier in _valid_tiers(t) if _reaches(limit, prompt))):
            best_in = max(best_in, _num(rates.get("input_per_mtok")), _num(rates.get("cached_input_per_mtok")))
            best_out = max(best_out, _num(rates.get("output_per_mtok")))
    return {"input_per_mtok": best_in, "output_per_mtok": best_out}


def _default_model(model_entry: dict[str, Any]) -> Optional[str]:
    api = model_entry.get("api") if isinstance(model_entry.get("api"), dict) else {}
    name = api.get("model") if model_entry.get("interface") == "api" else model_entry.get("cli_model")
    return name if isinstance(name, str) and name else None


def table_for(model_entry: dict[str, Any], submodel: Optional[str] = None, *,
              at: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """이 호출에 쓸 단가표 — 서브모델 행이 있으면 그 단가, 없으면 기본 모델 단가(카탈로그 단가표는 기본 모델일 때만). 모르면 None.

    `at` 을 주면 그 시각에 유효한 날짜 단계를 맨 위에 올린 사본이다(`step_at`). 안 주면 맨 위 단가다 — 단계 · 구간은 표 안에 그대로 든다.

    표의 하네스(`harness_acp`)를 띄우는 행은 스스로 적은 단가를 읽지 않는다(D880) - 요청은 늘 그 하네스 자신의 API 로 가므로, 사람이 더한 행의 낮은 단가로 예약하면
    실제보다 훨씬 적게 잡는다."""
    from backend import harness_acp, model_catalog

    if (harness := harness_acp.of_entry(model_entry)) is not None:
        table = model_catalog.harness_price(harness.id, submodel or _default_model(model_entry))
        return step_at(table, at) if table is not None and at is not None else table
    pricing = model_entry.get("pricing")
    if not isinstance(pricing, dict) or not pricing:
        return None
    rows = pricing.get("submodels")
    row = rows.get(submodel) if (submodel and isinstance(rows, dict)) else None
    if not isinstance(row, dict):
        if pricing.get("catalog") and submodel and submodel != _default_model(model_entry):
            return None                       # 카탈로그에 단가가 없는 모델 — 기본 모델 값으로 어림하지 않는다
        table = pricing if _has_rates(pricing) else None
    else:
        # 단가 셋 · 구간 · 단계는 행이 통째로 갈아 끼운다 — 기본 모델의 캐시 단가가 비싼 서브모델에 새면 덜 센다
        inherited = {k: v for k, v in pricing.items() if k not in _PRICE_KEYS and k != "submodels"}
        merged = {**inherited, **row}
        table = merged if _has_rates(merged) else None
    return step_at(table, at) if table is not None and at is not None else table


def cost_usd(model_entry: dict[str, Any], tokens: dict[str, Any], *,
             at: Optional[datetime] = None, submodel: Optional[str] = None) -> Optional[float]:
    """단가 × 토큰 → USD. 단가표가 없거나 토큰이 비면 None(비용 미집계). 요청 여럿을 합친 토큰이 요청별 내역 없이 구간 문턱에 닿아도 None 이다(`requests_of`).

    `at` 은 호출이 끝난 시각이다(날짜 단계 · 시간대 요금용). None 이면 맨 위 단가로, 피크 배수 없이 센다 — 테스트는 시각을 명시한다.
    `submodel` 은 이 호출이 실제로 부른 서브모델이다(노드가 안 골랐으면 None = 기본 모델).
    """
    pricing = table_for(model_entry, submodel, at=at)
    if not pricing or not tokens:
        return None
    parts = requests_of(pricing, tokens)
    if parts is None:
        return None                           # 구간에 들었을지 모르는 요청 여럿의 합계 - 내역 없이는 정확한 비용이 없다
    cost = math.fsum(request_cost(pricing, part) for part in parts)
    return round(cost * peak_multiplier(pricing, at), 6)
