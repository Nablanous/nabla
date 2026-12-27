"""Artificial Analysis 참고 가격 — 모델 카탈로그의 **보기**에 AA 가 낸 단가를 얹는다(공식 단가는 바꾸지 않는다).

공식 카탈로그 단가(`registry/model-catalog.json`, D487)가 정본이다. 이 모듈은 화면 · API 로 나가는 두 보기(`GET /api/registry/models` 의 행
`catalog.combos` · `GET /api/registry/model-catalog` 의 `combos`)에만 칸 둘을 더한다.

- `reference_price` — 토큰마다 돈이 나가는 조합인데 공식 단가가 없을 때(`price` 가 null 이거나 입력 · 출력이 둘 다 null) AA 의 입력 · 출력 단가를
  `source: "artificialanalysis"` 와 출처 주소 · 받은 시각과 함께 싣는다. `price` 는 null 그대로다 — 비용 계산(`pricing.cost_usd`) · 비용 문
  (`spend_guard` · `spend_gate`) · Usage · run 기록은 행의 `pricing`(카탈로그 단가)만 읽으므로 AA 숫자는 거기 닿지 않고 비용은 계속 모름이다.
  바깥 데이터가 하루 상한을 매기는 길이 생기지 않게 일부러 보기에만 둔다(상한 증거는 이 서버가 재고 사람이 저장한 것뿐이다, D320 · D835).
- `price_check` — 공식 단가가 있는 종량 조합에서 AA 단가와의 차이. 입력 · 출력 어느 쪽이든 `threshold_pct()`(기본 10%, env
  `NABLA_AA_PRICE_MISMATCH_PCT`)를 넘으면 `mismatch: true` 이고 로그에 경고 한 줄을 남긴다(같은 어긋남은 프로세스마다 한 번). 문턱은 반올림하지 않은
  차이로 재고(10.01% 는 10% 문턱을 넘는다) 반올림은 보이는 값(`diff_pct`)에만 한다. 시간대 요금이 있는 끝점(DeepSeek)은 AA 가 피크 단가를 정가로
  싣는 일이 있어 비피크 단가 쌍과 피크 단가 쌍을 둘 다 견주고 더 잘 맞는 쪽(`basis`)을 쓴다 — 입력 · 출력은 늘 **같은 배수**로 견준다(입력은 비피크와,
  출력은 피크와 맞춰 어긋남을 숨기지 않게). 날짜로 바뀌는 단가(`price.steps`)가 있으면 오늘 효력이 있는 단계와 견준다.

얹지 않는 곳 — 구독 · 에이전트가 고르는 모델 · 로컬 행(종량이 아니면 단가를 아예 보이지 않는다), 종량인지 카탈로그가 확인하지 못한 끝점
(`model_catalog.billing_class` 가 None), 은퇴한 조합, 사람이 조사해 까닭을 적은 가격 표지(`price.status` — 라우터 단가 · 미공개), 입력 · 출력 가운데
하나만 아는 공식 단가(AA 값과 섞지 않는다), 행이 손으로 적은 단가표(`pricing` 에 `catalog` 표지가 없다 — 그 행의 비용은 그 표로 센다).

데이터는 `aa_bench` 의 디스크 캐시만 읽는다(`cache_doc()` — 파일이 바뀌었는지는 `cache_stamp()`) — 이 모듈은 AA 를 부르지 않는다(받기는 하루 한 번의 백그라운드 루프
`aa_bench.auto_refresh_loop` 와 기존 화면 · 도구의 몫이다). 키(`aa_bench.api_key`)가 없으면 아무것도 얹지 않고 로그도 남기지 않는다.
이름 잇기는 Del 의 후보표와 같은 색인(`model_tasks.Index` + `registry/benchmark_aliases.json`)이다 — 틀린 짝은 짝이 없는 것보다 나쁘므로
같은 이름에 행이 여럿이라 못 고르거나 effort 변형끼리 단가가 갈리면 싣지 않는다.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import aa_bench, model_catalog, storage

_log = logging.getLogger("nabla.aa_prices")

SOURCE = "artificialanalysis"
SOURCE_LABEL = "Artificial Analysis"
SOURCE_URL = "https://artificialanalysis.ai/"
THRESHOLD_ENV = "NABLA_AA_PRICE_MISMATCH_PCT"
DEFAULT_THRESHOLD_PCT = 10.0
MAX_THRESHOLD_PCT = 1000.0
_MAX_NOTED = 2000               # 이미 로그에 적은 어긋남의 기억 — 넘으면 비우고 다시 적는다(자라지 않게)

_LOCK = threading.Lock()
_memo: dict[str, Any] = {"key": None, "prices": None}
_noted: set[tuple] = set()
_bad_threshold: set[str] = set()


# ── 문턱 ───────────────────────────────────────────────────────────────────
def threshold_pct() -> float:
    """어긋남 문턱(%) — env `NABLA_AA_PRICE_MISMATCH_PCT`(0 이상 1000 이하, 끝의 % 는 받는다), 없거나 못 읽으면 10. 못 읽은 값은 한 번 경고한다(값은 적지 않는다)."""
    raw = (os.environ.get(THRESHOLD_ENV) or "").strip()
    if not raw:
        return DEFAULT_THRESHOLD_PCT
    try:
        value = float(raw.removesuffix("%").strip())
    except ValueError:
        value = math.nan
    if math.isfinite(value) and 0 <= value <= MAX_THRESHOLD_PCT:
        return value
    with _LOCK:
        first = raw not in _bad_threshold
        _bad_threshold.add(raw)
    if first:
        _log.warning("%s is not a percentage between 0 and %g; using %g", THRESHOLD_ENV, MAX_THRESHOLD_PCT, DEFAULT_THRESHOLD_PCT)
    return DEFAULT_THRESHOLD_PCT


# ── AA 가격 색인(캐시 파일이 바뀔 때만 다시 짓는다) ────────────────────────────
def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _stat(path: Path) -> tuple:
    try:
        st = path.stat()
        return str(path), st.st_mtime_ns, st.st_size
    except OSError:
        return str(path), None, None


def _aliases_path() -> Path:
    return storage.registry_dir() / "benchmark_aliases.json"


def _load_aliases() -> dict[str, str]:
    """`registry/benchmark_aliases.json` 의 별칭 표 — 없거나 깨졌으면 빈 표(이름 규칙만으로 잇는다)."""
    try:
        doc = json.loads(_aliases_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("aliases") if isinstance(doc, dict) else None
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(raw, dict) else {}


class _Prices:
    """AA 캐시 한 벌 → 등록 모델 이름별 AA 단가. 이름마다 한 번 풀고 기억한다."""

    def __init__(self, doc: dict[str, Any], aliases: dict[str, str]):
        from backend import model_tasks as pr

        self._pr = pr
        self.fetched_at = doc.get("fetched_at")
        self.index = pr.Index([m for m in doc.get("models") or [] if isinstance(m, dict)], aliases)
        self._hits: dict[str, Optional[dict[str, Any]]] = {}

    def lookup(self, model: Any) -> Optional[dict[str, Any]]:
        if not isinstance(model, str) or not model:
            return None
        if model not in self._hits:
            self._hits[model] = self._resolve(model)
        return self._hits[model]

    def _resolve(self, model: str) -> Optional[dict[str, Any]]:
        got = self.index.resolve(model)
        if not got.variants or got.ambiguous:           # 못 이었거나, 같은 라벨에 행이 여럿이라 고를 수 없다
            return None
        priced = [(row, p_in, p_out) for row in got.variants.values()
                  if (p_in := _num(row.get("price_in"))) is not None and (p_out := _num(row.get("price_out"))) is not None
                  and (p_in > 0 or p_out > 0)]
        if not priced or len({(round(p_in, 6), round(p_out, 6)) for _, p_in, p_out in priced}) != 1:
            return None                                 # 잰 단가가 없거나 effort 변형끼리 갈린다 — 어느 것이 이 모델의 단가인지 모른다
        row, p_in, p_out = priced[0]
        name = self._pr.clean_text(self._pr._row_base(str(row.get("name") or "")).strip(), 90)
        return {"input": p_in, "output": p_out, "aa_model": name or None}


def _prices() -> Optional[_Prices]:
    """받아 둔 AA 캐시의 단가 색인 — 캐시가 없으면 None. 캐시 · 별칭 파일의 (mtime, 크기)가 같으면 지은 것을 다시 쓴다."""
    key = (str(storage.runs_dir()), aa_bench.cache_stamp(), _stat(_aliases_path()))
    with _LOCK:
        if _memo["key"] == key:
            return _memo["prices"]
    doc = aa_bench.cache_doc()
    prices = _Prices(doc, _load_aliases()) if doc else None
    with _LOCK:
        _memo.update(key=key, prices=prices)
    return prices


def clear_cache() -> None:
    with _LOCK:
        _memo.update(key=None, prices=None)
        _noted.clear()
        _bad_threshold.clear()


# ── 조합 하나 ──────────────────────────────────────────────────────────────
def _is_marker(price: Any) -> bool:
    """사람이 조사해 단가 대신 까닭을 적은 표지(`{status: routed | unpublished, …}`) — AA 로 채우지도 견주지도 않는다."""
    return isinstance(price, dict) and "status" in price


def _unpriced(price: Any) -> bool:
    """공식 단가가 아예 없다 — null, 또는 입력 · 출력이 둘 다 null 인 단가 칸."""
    return price is None or (isinstance(price, dict) and not _is_marker(price)
                             and price.get("input") is None and price.get("output") is None)


def _official(price: Any, today: str) -> Optional[tuple[float, float]]:
    """오늘 효력이 있는 공식 (입력, 출력) 단가 — 날짜 단계(`steps`)가 있으면 `from` 이 오늘 이하인 마지막 단계, 아니면 맨 위 단가. 하나라도 모르면 None."""
    if not isinstance(price, dict) or _is_marker(price):
        return None
    rates = price
    steps = price.get("steps")
    if isinstance(steps, list):
        due = [s for s in steps if isinstance(s, dict) and isinstance(s.get("from"), str) and s["from"] <= today]
        if due:
            rates = max(due, key=lambda s: s["from"])
    p_in, p_out = _num(rates.get("input")), _num(rates.get("output"))
    return (p_in, p_out) if p_in is not None and p_out is not None else None


def _peak_multiplier(peak: Any) -> Optional[float]:
    mult = _num(peak.get("multiplier")) if isinstance(peak, dict) else None
    return mult if mult is not None and mult > 0 and mult != 1 else None


def _gap_pct(official: float, aa: float) -> Optional[float]:
    """공식 단가 대비 AA 단가의 차이(%) — 반올림하지 않은 값이다(문턱은 이 값으로 잰다). 공식이 0 인데 AA 가 0 이 아니면 None(끝없이 다르다)."""
    if official > 0:
        return abs(aa - official) / official * 100.0
    return 0.0 if aa == 0 else None


def _over(gap: Optional[float], threshold: float) -> bool:
    """문턱을 넘었는가 — 반올림 전 값으로 잰다. 부동소수 잡음(1.1 대 1.0 이 10.000000000000009% 로 나오는 일)은 문턱과 같은 값으로 본다."""
    return gap is None or (gap > threshold and not math.isclose(gap, threshold, rel_tol=1e-9, abs_tol=1e-9))


def _pair_gaps(official: tuple[float, float], aa: dict[str, Any],
               peak: Optional[float]) -> tuple[str, dict[str, Optional[float]]]:
    """입력 · 출력 한 쌍을 같은 배수로 견준다 — 기본(비피크) 단가 쌍, 피크 배수가 있으면 피크 단가 쌍도 견주고, 두 칸 가운데 큰 차이가 더 작은 쪽을 고른다
    (비기면 기본). 칸마다 따로 가까운 쪽을 고르면 입력은 비피크와, 출력은 피크와 맞춰 실제 어긋남을 숨긴다. 반환은 (`base` | `peak`, 칸별 차이)."""
    best: Optional[tuple[float, str, dict[str, Optional[float]]]] = None
    for basis, mult in (("base", 1.0), *((("peak", peak),) if peak else ())):
        gaps = {"input": _gap_pct(official[0] * mult, aa["input"]), "output": _gap_pct(official[1] * mult, aa["output"])}
        worst = max(math.inf if g is None else g for g in gaps.values())
        if best is None or worst < best[0]:
            best = (worst, basis, gaps)
    return best[1], best[2]


class _Context:
    """한 요청 동안의 판정 재료 — AA 색인 · 문턱 · 오늘(UTC) · 카탈로그 끝점(피크 선언)."""

    def __init__(self, prices: _Prices, threshold: float, today: str, endpoints: dict[str, dict]):
        self.prices, self.threshold, self.today, self.endpoints = prices, threshold, today, endpoints

    def _source(self, aa: dict[str, Any]) -> dict[str, Any]:
        return {"source": SOURCE, "source_label": SOURCE_LABEL, "source_url": SOURCE_URL,
                "fetched_at": self.prices.fetched_at, "aa_model": aa["aa_model"]}

    def attribution(self) -> dict[str, Any]:
        return {"source": SOURCE, "label": SOURCE_LABEL, "url": SOURCE_URL, "fetched_at": self.prices.fetched_at,
                "threshold_pct": self.threshold}

    def apply(self, combo_id: str, model: Any, combo: Any, endpoint_id: Any) -> Any:
        """조합 보기 하나 → 칸을 더한 새 사본(바꿀 것이 없으면 받은 것 그대로). 받은 사전은 고치지 않는다 — 카탈로그 캐시가 같은 객체를 쥐고 있다."""
        if not isinstance(combo, dict) or combo.get("status") == "retired":
            return combo
        price = combo.get("price")
        if _is_marker(price):
            return combo
        aa = self.prices.lookup(model)
        if aa is None:
            return combo
        official = _official(price, self.today)
        if official is None:
            if not _unpriced(price):
                return combo                            # 입력 · 출력 가운데 하나만 아는 공식 단가 — AA 값과 섞지 않는다
            return {**combo, "reference_price": {"input": aa["input"], "cached_input": None, "output": aa["output"], **self._source(aa)}}
        peak = _peak_multiplier((self.endpoints.get(endpoint_id) or {}).get("peak"))
        basis, gaps = _pair_gaps(official, aa, peak)
        over = [k for k, g in gaps.items() if _over(g, self.threshold)]
        check = {**self._source(aa), "input": aa["input"], "output": aa["output"],
                 "official": {"input": official[0], "output": official[1]},
                 "diff_pct": {k: None if g is None else round(g, 2) for k, g in gaps.items()},      # 보이는 값만 반올림한다 — 판정은 위의 원래 값이다
                 "basis": basis, "threshold_pct": self.threshold, "peak_multiplier": peak, "mismatch": bool(over), "fields": over}
        if over:
            _note_mismatch(combo_id, check)
        return {**combo, "price_check": check}


def _context() -> Optional[_Context]:
    """판정 재료 — 키가 없거나(조용히 꺼진다) 받아 둔 AA 데이터가 없으면 None."""
    aa_bench.load_env()
    if not aa_bench.has_key():
        return None
    prices = _prices()
    if prices is None:
        return None
    return _Context(prices, threshold_pct(), datetime.now(timezone.utc).date().isoformat(), model_catalog.load().endpoints)


def _fmt(n: Any) -> str:
    return f"{n:g}" if isinstance(n, (int, float)) else "?"


def _note_mismatch(combo_id: str, check: dict[str, Any]) -> None:
    """어긋남 경고 한 줄 — 같은 (조합, 데이터 시각, 단가, 문턱)은 프로세스마다 한 번. 키 · 오류 본문은 없다(카탈로그 id 와 숫자뿐이다)."""
    off = check["official"]
    key = (combo_id, check["fetched_at"], off["input"], off["output"], check["input"], check["output"], check["threshold_pct"])
    with _LOCK:
        if key in _noted:
            return
        if len(_noted) >= _MAX_NOTED:
            _noted.clear()
        _noted.add(key)
    rate = f" (compared at the x{check['peak_multiplier']:g} peak rate)" if check.get("basis") == "peak" else ""
    _log.warning("Artificial Analysis price for %s differs from the catalog by more than %g%%: catalog $%s in / $%s out%s, "
                 "Artificial Analysis $%s in / $%s out per 1M tokens (data from %s)", combo_id, check["threshold_pct"],
                 _fmt(off["input"]), _fmt(off["output"]), rate, _fmt(check["input"]), _fmt(check["output"]), check["fetched_at"])


# ── 두 보기 ────────────────────────────────────────────────────────────────
def _metered(catalog_facts: dict[str, Any]) -> bool:
    """카탈로그가 종량이라고 **확인한** 조합인가 — 판정은 `model_catalog.billing_class` 한 곳이다(구독 · 로컬 · 확인 못 한 끝점은 아니다)."""
    return model_catalog.billing_class({"catalog": catalog_facts}) == "metered"


def overlay_models(rows: Any) -> Any:
    """`GET /api/registry/models` 의 행 목록 → 종량 행의 `catalog.combos` 에 칸을 더한 새 목록. 꺼져 있으면 받은 것 그대로다."""
    if not isinstance(rows, list):
        return rows
    ctx = _context()
    if ctx is None:
        return rows
    return [_overlay_row(r, ctx) for r in rows]


def _overlay_row(row: Any, ctx: _Context) -> Any:
    cat = row.get("catalog") if isinstance(row, dict) else None
    if not isinstance(cat, dict) or not _metered(cat):
        return row
    pricing = row.get("pricing")
    if isinstance(pricing, dict) and pricing and not pricing.get("catalog"):
        return row                                      # 행이 손으로 적은 단가표 — 그 행의 비용은 그 표로 센다
    combos = cat.get("combos")
    if not isinstance(combos, dict):
        return row
    changed = {}
    for model, combo in combos.items():
        new = ctx.apply(f"{cat.get('harness')}/{cat.get('endpoint')}/{model}", model, combo, cat.get("endpoint"))
        if new is not combo:
            changed[model] = new
    if not changed:
        return row
    return {**row, "catalog": {**cat, "combos": {**combos, **changed}}}


def overlay_catalog(view: Any) -> Any:
    """`GET /api/registry/model-catalog` 의 평면 보기 → 종량 조합에 칸을 더하고 맨 위에 출처(`price_reference`)를 단 새 보기. 꺼져 있으면 그대로다."""
    if not isinstance(view, dict) or not isinstance(view.get("combos"), list):
        return view
    ctx = _context()
    if ctx is None:
        return view
    unverified = {e.get("id"): list(e.get("unverified") or []) for e in view.get("endpoints") or [] if isinstance(e, dict)}
    out = []
    for c in view["combos"]:
        if isinstance(c, dict) and _metered({"metered": c.get("metered"), "auth_type": c.get("auth_type"),
                                             "endpoint_unverified": unverified.get(c.get("endpoint"), [])}):
            c = ctx.apply(str(c.get("id")), c.get("model"), c, c.get("endpoint"))
        out.append(c)
    return {**view, "combos": out, "price_reference": ctx.attribution()}


def log_mismatches() -> list[dict[str, Any]]:
    """카탈로그 전체를 한 번 견줘 어긋남을 로그에 남기고(이미 적은 것은 건너뛴다) 그 목록을 돌려준다 — 백그라운드 갱신 루프가 하루 한 번 부른다.
    꺼져 있으면 빈 목록이다."""
    view = overlay_catalog(model_catalog.flat_view())
    return [{"id": c.get("id"), **c["price_check"]} for c in (view.get("combos") or [])
            if isinstance(c, dict) and isinstance(c.get("price_check"), dict) and c["price_check"].get("mismatch")]
