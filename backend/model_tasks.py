"""과제 이름표 · 가격 · AA 색인 - 등록 모델을 공개 벤치마크(Artificial Analysis)에 잇는 코어 계산 (D142).

라우터(`assignment`) · 에이전트 프로필(`agent_profiles` · `profile_sources`) · 인계(`agent_handoffs`) · 가격표(`aa_prices`) ·
MCP 가 같이 쓰는 코어 모듈이다. 담는 것은 이렇다.

- **과제 이름표** - 과제 종류 `TASKS` 와 옛 별칭까지 푸는 `resolve_task`, 지표 표(`METRICS`, 이름 · 단위)와 AA 행의 지표 값(`metric_value`).
- **가격** - 등록 단가(`registry_price`) · 과금 구분(`billing_of`).
- **AA 색인** - 등록 이름과 AA 행을 effort 변형까지 잇는 `Index`(별칭 `registry/benchmark_aliases.json` 포함).

새 벤치마크를 만들지 않고 종합 점수를 새로 만들지도 않는다 - 과제마다 줄을 세울 주 지표 하나와 근거 지표(`Task.primary` ·
`Task.support`)만 정한다. AA 지수는 0~100 점수, 개별 평가는 0~1 분수라 `metric_value` 가 지표마다 표시 단위로 맞춘다.

같은 이름에 AA 행이 둘 이상이면 입력 순서로 고르지 않는다 — 현재 빌드(밋밋한 슬러그의 주인)를 택하고, 그래도 가려지지 않으면
모호하다고 알린다. 별칭(`registry/benchmark_aliases.json`)이 선언된 이름은 별칭이 정본이라, 가리키는 계열이 사라져도 이름 규칙으로
내려가 옛 빌드에 붙지 않는다(`alias_target_missing`).

이 모듈은 파일·네트워크를 만지지 않는다 — AA 행을 받아 계산만 한다(호출자가 읽고 넘긴다).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, NamedTuple, Optional

from backend import model_catalog
from backend import pricing as pricing_mod

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def clean_text(value: Any, limit: int) -> str:
    """AA 에서 온 문자열 — 제어문자·짝 없는 서로게이트를 지우고 길이를 자른다(결과 크기 상한과 프롬프트 오염, 전송 오류를 막는다)."""
    return _CONTROL.sub("", str(value))[:limit]


# ── 지표 ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str          # "points"(AA 지수, 0~100) | "percent"(평가, 원자료 0~1 분수 → % 로 표시)


# AA 캐시 행의 지표 키(`aa_bench._normalize`) → 표시 이름·단위. 여기 없는 평가 키도 evals 에 있으면 그대로 다룬다(단위는 분수 → %).
# 이름은 AA 문서 기준이다(2026-09-29): tau_banking 은 τ³-Banking, terminalbench_v2_1 은 Terminal-Bench 2.1 — AA 지수의 최신판(v4.3.2)은
# 이 둘을 Terminal-Bench 4.0·AutomationBench-AA 로 바꿨고 옛 API 는 신모델에 이 평가들을 내지 않는다(그래서 신모델은 no_task_data 가 된다).
METRICS: dict[str, Metric] = {
    "intelligence_index": Metric("AA Intelligence Index", "points"),
    "coding_index": Metric("AA Coding Index", "points"),
    "math_index": Metric("AA Math Index", "points"),
    "gpqa": Metric("GPQA Diamond", "percent"),
    "hle": Metric("Humanity's Last Exam", "percent"),
    "mmlu_pro": Metric("MMLU-Pro", "percent"),
    "lcr": Metric("AA-LCR (long-context reasoning)", "percent"),
    "ifbench": Metric("IFBench (instruction following)", "percent"),
    "tau_banking": Metric("tau3-Banking (tool use)", "percent"),
    "tau2": Metric("tau2-Bench (tool use)", "percent"),
    "terminalbench_v2_1": Metric("Terminal-Bench 2.1", "percent"),
    "terminalbench_hard": Metric("Terminal-Bench Hard", "percent"),
    "livecodebench": Metric("LiveCodeBench", "percent"),
    "scicode": Metric("SciCode", "percent"),
    "aime_25": Metric("AIME 2025", "percent"),
    "math_500": Metric("MATH-500", "percent"),
}
_INDEX_KEYS = ("intelligence_index", "coding_index", "math_index", "agentic_index")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        number = float(v)
    except OverflowError:                                    # 10**400 같은 정수
        return None
    return number if math.isfinite(number) else None


def _evals(row: Any) -> dict[str, Any]:
    evals = row.get("evals") if isinstance(row, dict) else None
    return evals if isinstance(evals, dict) else {}


def metric_value(row: dict[str, Any], key: str) -> Optional[float]:
    """AA 행의 지표 하나를 표시 단위(지수=점수, 평가=%)로. 없으면 None. 0 은 값이다(진짜 0점일 수 있다)."""
    raw = row.get(key) if key in _INDEX_KEYS else None
    if raw is None:
        raw = _evals(row).get(key)
    n = _num(raw)
    if n is None:
        return None
    spec = METRICS.get(key)
    if key not in _INDEX_KEYS and (spec is None or spec.unit == "percent") and n <= 1.0:
        n *= 100.0
    return round(n, 2)


# ── 역할(과제) → 지표 ────────────────────────────────────────────────────


@dataclass(frozen=True)
class Task:
    name: str
    primary: str                  # 줄을 세우는 지표 하나
    support: tuple[str, ...]      # 근거로 병기하는 지표
    aliases: tuple[str, ...] = ()
    tolerance: float = 0.85       # `picks` 의 "최고 점수 근처" 문턱 — 품질이 덜 중요한 자리는 낮다
    note: str = ""                # 이 자리에서 무엇이 결정적인지(모델이 읽는다)
    caveat: str = ""              # 이 역할에 직접 맞는 평가가 없거나 한계가 있을 때 정직하게 적는 말


# 역할별 판단은 옛 `model_advisor`(D83)가 검수한 것을 잇는다 — 지표 가중치는 버리고(종합 점수 금지) 판단만 남겼다.
TASKS: dict[str, Task] = {t.name: t for t in (
    Task("coding", "coding_index",
         ("terminalbench_v2_1", "scicode", "terminalbench_hard", "livecodebench"),
         ("code", "code_review", "debugging", "programming", "refactoring", "software"),
         note="한 실행의 토큰 대부분이 나가는 자리라 성능과 가격·속도를 이 자리에서 가장 세게 저울질한다. 파일을 고치거나 명령을 돌리면 "
              "CLI 에이전트여야 한다(needs_files) — API 에이전트는 작업 폴더의 파일을 못 만진다."),
    Task("agentic", "tau_banking",
         ("terminalbench_v2_1", "tau2", "terminalbench_hard"),
         ("tool_use", "automation", "terminal", "agent"),
         note="도구 사용 평가가 낮은 모델은 도구를 쥐여 주면 헤맨다. 등록 MCP 도구를 쓰는 노드는 needs_mcp 로 supports_mcp=true 만 남긴다.",
         caveat="tool-use 지표는 은행 업무 시나리오의 함수 호출 성공률이다 — 다른 도메인에서는 대리 지표다."),
    Task("research", "lcr",
         ("hle", "mmlu_pro", "ifbench"), ("literature", "survey", "analysis"),
         note="진짜 조사 품질은 장문 추론(LCR)이 좌우한다 — 컨텍스트 창 크기와는 다른 축이다.",
         caveat="웹 조사·인용 정확도를 직접 재는 지표는 없다. 장문 추론을 주 지표로, 지식 시험을 근거로 삼은 대리 지표다."),
    Task("verification", "hle",
         ("gpqa", "lcr", "ifbench"), ("fact_check", "judge", "review", "critic", "qa"),
         note="검증자는 작성자와 같은 맹점을 공유하면 안 된다 — 작성자와 **다른 제작사**를 고른다(exclude_makers). "
              "판정자는 정확한 출처로 답해야 판정이 닫힌다(headless).",
         caveat="사실 검증·환각 탐지를 직접 재는 지표는 없다. 최전선 지식·추론 시험을 주 지표로 삼은 대리 지표다."),
    Task("writing", "intelligence_index",
         ("ifbench", "lcr"), ("summary", "summarization", "report", "extraction", "formatting"),
         note="파일로 바로 쓰는 CLI 모델은 후처리를 줄인다. 형식 규칙이 엄격하면 지시 이행(IFBench)을 본다.",
         caveat="글의 질을 직접 재는 지표는 없다. 일반 지능 지수로 줄을 세우고 지시 이행은 재어진 모델에서만 근거로 병기한다."),
    Task("triage", "intelligence_index",
         ("ifbench",), ("routing", "classification", "bulk", "cheap"), tolerance=0.6,
         note="자주·짧게 도는 자리라 일관성과 지연과 가격이 좌우한다 — 최상위 모델을 여기 두면 청구서만 는다. picks 의 cheapest_near_top 을 본다."),
    Task("planning", "intelligence_index",
         ("hle", "gpqa"), ("plan", "design", "architecture"),
         note="계획은 토큰이 적게 들지만 틀린 계획은 뒤의 모든 단계를 망친다 — 품질 우선이다."),
    Task("math", "math_index", ("aime_25", "math_500"), ("quant", "calculation"),
         caveat="AA 는 최근 모델의 수학 세부 점수를 더 내지 않는다 — low_coverage 가 붙거나 표가 비면 '현재 측정 없음'이라고 쓰고 "
                "task=reasoning(또는 metric=hle)으로 다시 본다."),
    Task("reasoning", "hle", ("gpqa", "scicode"), ("science", "physics", "engineering")),
    Task("long_context", "lcr", ("ifbench",), ("long_document", "long_documents")),
    Task("general", "intelligence_index", ("hle", "gpqa"), ("chat", "default")),
)}
_TASK_ALIASES = {alias: t.name for t in TASKS.values() for alias in (t.name, *t.aliases)}


def resolve_task(name: Any) -> Optional[Task]:
    """역할 이름·별칭 → Task. 모르는 이름은 None(호출부가 가능한 이름을 알려 준다)."""
    if not isinstance(name, str):
        return None
    key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return TASKS.get(_TASK_ALIASES.get(key, ""))


# ── AA 행 색인: 모델 계열 → effort 변형 ────────────────────────────────────

def _trailing_group(name: str) -> Optional[tuple[str, str]]:
    """끝 괄호 안에는 닫는 괄호가 없다. 그 앞의 닫는 괄호 뒤부터 한 번만 읽는다."""
    text = name.rstrip()
    if not text.endswith(")"):
        return None
    start = text.find("(", text.rfind(")", 0, -1) + 1)
    return (text[:start].rstrip(), text[start + 1:-1]) if start >= 0 else None


_EFFORT_WORDS = ("xhigh", "max", "high", "medium", "low", "minimal")
LADDER = frozenset(("none", *_EFFORT_WORDS))
_SLUG_EFFORT = re.compile(r"-(xhigh|high|medium|low|minimal|max)$")
_SLUG_NONREASON = re.compile(r"-non-reasoning(-[a-z0-9-]+)?$")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower().replace("+", " plus ")).strip("-")     # "Command A+" 는 command-a-plus 다(AA 슬러그도 그렇다)


def row_variant(name: str) -> Optional[str]:
    """AA 행 이름 끝 괄호의 변형: effort 낱말 | `none`(non-reasoning) | `reasoning`(effort 미표기 추론판) | None(단일)."""
    m = _trailing_group(name)
    inner = m[1].lower() if m else ""
    if "non-reasoning" in inner or "non reasoning" in inner:
        return "none"
    for word in _EFFORT_WORDS:
        if re.search(r"\b" + word + r"\b", inner):
            return word
    if "reasoning" in inner or "thinking" in inner:
        return "reasoning"
    return None


def _row_base(name: str) -> str:
    m = _trailing_group(name)
    if m and row_variant(name) is not None:
        return m[0]
    return name


class Resolved(NamedTuple):
    """등록 서브모델 이름 하나를 AA 계열에 이은 결과."""
    variants: dict[str, dict[str, Any]]    # 라벨 → AA 행(가려진 것만)
    ambiguous: frozenset                    # 같은 라벨에 행이 여럿이라 고를 수 없는 라벨
    embedded: Optional[str]                 # 이름에 박힌 변형(antigravity 표시명의 "(High)")
    key: str                                # 계열 키 — 못 이었으면 ""
    alias_missing: Optional[str]            # 별칭이 선언돼 있는데 가리키는 계열에 행이 없다(가리키는 키)


class Index:
    """AA 행(`aa_bench` 정규화 형태)을 모델 계열별로 묶는다. 계열 키는 이름·슬러그의 effort 접미를 뗀 것이다.

    `aliases` — 이름 규칙으로 못 잇는 등록 서브모델 → AA 계열 키(`registry/benchmark_aliases.json`). 틀린 별칭은 없는 것보다
    나쁘다(다른 모델의 점수를 이 모델 것으로 보고하게 된다) — 확신이 없으면 비워 둔다. 선언된 별칭은 정본이다: 가리키는 계열에 행이
    없어도 이름 규칙으로 내려가지 않는다(별칭이 피하려던 옛 빌드에 다시 붙는다).
    """

    def __init__(self, rows: Iterable[dict[str, Any]], aliases: Optional[dict[str, str]] = None):
        self.rows = [r for r in rows if isinstance(r, dict) and r.get("name")]
        self.aliases = {_norm(k): _norm(v) for k, v in (aliases or {}).items() if isinstance(k, str) and isinstance(v, str)}
        self._families: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.rows:
            for key in {_norm(_row_base(str(row["name"]))), self._plain_slug(row)}:
                if key:
                    self._families[key].append(row)
        self._superseded = self._superseded_ids()

    @staticmethod
    def _plain_slug(row: dict[str, Any]) -> str:
        """행의 슬러그에서 effort·non-reasoning 접미를 뗀 것 — 현재 빌드가 이 이름의 주인이다(옛 빌드는 날짜 슬러그를 받는다)."""
        slug = str(row.get("slug") or "")
        if not slug:
            return ""
        # 슬러그 접미(-high·-max …)는 이름에 변형 표기가 있는 행에서만 effort 로 읽는다 — "Qwen3.8 Max" 의 `-max` 는 모델 이름이다
        return slug if row_variant(str(row["name"])) is None else _SLUG_NONREASON.sub("", _SLUG_EFFORT.sub("", slug))

    def _superseded_ids(self) -> set[int]:
        """별칭의 출발 계열 가운데 도착 계열보다 오래된 행 — 별칭이 일부러 피한 옛 빌드라 "새로 나온 모델" 이 아니다."""
        out: set[int] = set()
        for source, target in self.aliases.items():
            old, new = self._families.get(source), self._families.get(target)
            if source == target or not old or not new:
                continue
            newest = max(str(r.get("release_date") or "") for r in new)
            out.update(id(r) for r in old if str(r.get("release_date") or "") <= newest)
        return out

    def _group(self, rows: list[dict[str, Any]], key: str) -> tuple[dict[str, dict[str, Any]], frozenset]:
        """계열 행 → ({변형 라벨: 행}, {모호한 라벨}). 같은 라벨에 서로 다른 행이 둘 이상이면 밋밋한 슬러그(=계열 키)를 가진 현재
        빌드를 택하고, 그래도 여럿이면 모호하다 — 입력 순서로 고르지 않는다(같은 모델을 이름·슬러그 두 키로 색인해서 행이 두 번 든다)."""
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        seen: set[int] = set()
        for row in rows:
            if id(row) not in seen:
                seen.add(id(row))
                groups[row_variant(str(row["name"])) or "single"].append(row)
        out: dict[str, dict[str, Any]] = {}
        ambiguous: set[str] = set()
        for label, group in groups.items():
            if len(group) > 1:
                group = [r for r in group if self._plain_slug(r) == key] or group
            if len(group) == 1:
                out[label] = group[0]
            else:
                ambiguous.add(label)
        return out, frozenset(ambiguous)

    def resolve(self, submodel: str) -> Resolved:
        """등록 서브모델 이름 → 계열·변형. 못 이으면 variants 가 비고 key 는 ""."""
        text = str(submodel or "")
        raw = text.split("/")[-1]                          # kimi-code/k3 → k3
        m = _trailing_group(raw)
        embedded = row_variant(raw) if m else None         # antigravity 표시명 "Gemini 3.8 Flash (High)"
        if m and embedded is not None:                     # effort·추론 표기가 아닌 괄호("(Aug '24)")는 모델 이름의 일부다
            raw = m[0]
        norm = _norm(raw)
        declared = list(dict.fromkeys(k for k in (self.aliases.get(_norm(text.split(" (")[0])), self.aliases.get(_norm(text)),
                                                  self.aliases.get(norm)) if k))
        for key in declared:
            rows = self._families.get(key)
            if rows:
                variants, ambiguous = self._group(rows, key)
                return Resolved(variants, ambiguous, embedded, key, None)
        if declared:
            return Resolved({}, frozenset(), embedded, "", declared[0])
        rows = self._families.get(norm) if norm else None
        if rows:
            variants, ambiguous = self._group(rows, norm)
            return Resolved(variants, ambiguous, embedded, norm, None)
        return Resolved({}, frozenset(), embedded, "", None)

    def variants(self, submodel: str) -> tuple[dict[str, dict[str, Any]], Optional[str], str]:
        """({변형 라벨: AA 행}, 이름에 박힌 변형, 계열 키) — 라벨은 effort 낱말 | none | reasoning | single."""
        r = self.resolve(submodel)
        return r.variants, r.embedded, r.key

    def unregistered(self, registered: set[str], primary: str, *, since: Optional[str], limit: Optional[int] = 3) -> list[dict[str, Any]]:
        """등록 모델에 이어지지 않은 계열 중 최근 나온 것 — 모델마다 주 지표가 가장 높은 행 하나(주 지표 내림차순). `since`(ISO 날짜) 이후 출시만.
        `limit=None` 이면 전부다(호출부가 총수를 알려야 할 때).

        이어진 계열의 행은 **행 단위로** 뺀다 — 같은 행이 이름 키와 슬러그 키 두 곳에 들어 있어 한쪽만 등록돼도 다른 쪽에서 새어 나왔다.
        """
        taken = {id(r) for key in registered for r in self._families.get(key, ())} | self._superseded
        best: dict[str, dict[str, Any]] = {}
        for rows in self._families.values():
            scored = [(v, r) for r in rows if id(r) not in taken and (v := metric_value(r, primary)) is not None]
            if not scored:
                continue
            value, row = max(scored, key=lambda t: (t[0], str(t[1].get("name")), str(t[1].get("slug"))))
            if since and str(row.get("release_date") or "") < since:
                continue
            base = _norm(_row_base(str(row["name"])))       # 이름 키·슬러그 키로 든 같은 모델은 한 번만
            rank = (value, str(row["name"]), str(row.get("slug")))
            if base not in best or rank > (metric_value(best[base], primary) or -1.0, str(best[base]["name"]), str(best[base].get("slug"))):
                best[base] = row
        ranked = sorted(best.values(), key=lambda r: (-(metric_value(r, primary) or 0.0), str(r.get("name"))))
        return ranked if limit is None else ranked[:limit]


# ── 가격 ─────────────────────────────────────────────────────────────────

def registry_price(entry: Optional[dict[str, Any]], submodel: Optional[str]) -> Optional[dict[str, Any]]:
    """`registry/models.json` 의 `pricing`(백만 토큰당 USD) → {in, out, blended, peak}. 구독·무단가는 None. 0 은 진짜 0(로컬)이다."""
    pricing = (entry or {}).get("pricing")
    if not isinstance(pricing, dict):
        return None
    # 단가 선택은 비용 계산(`pricing.table_for`)과 한 규칙이다 — 카탈로그에 단가가 없는 서브모델은 기본 모델 값으로 어림하지 않는다
    row = pricing_mod.table_for(entry, submodel)
    if row is None:
        return None
    p_in, p_out = _num(row.get("input_per_mtok")), _num(row.get("output_per_mtok"))
    if p_in is None or p_out is None:
        return None
    peak = pricing.get("peak") if isinstance(pricing.get("peak"), dict) else None
    return {"in": p_in, "out": p_out, "blended": round((3 * p_in + p_out) / 4, 4),
            "peak_multiplier": _num((peak or {}).get("multiplier"))}


def billing_of(entry: Optional[dict[str, Any]], price: dict[str, Any]) -> str:
    """가격이 무엇인지 — `subscription`(CLI 구독: 쿼터로 과금, 가격은 참고) | `local`(토큰 비용 0) | `api`(종량).

    모델 카탈로그가 끝점의 과금을 확인한 행은 카탈로그가 답한다(`model_catalog.billing_class`) — CLI 하네스를 API 키 끝점에 향하게 한
    행(Claude Code → DeepSeek)은 `interface` 가 cli 여도 종량이고, 구독으로 읽으면 추천 게이트가 열린다. 카탈로그가 모르는 행은 종전 규칙이다."""
    klass = model_catalog.billing_class(entry)
    if klass is not None:
        return {"metered": "api", "subscription": "subscription", "local": "local"}[klass]
    if (entry or {}).get("interface", "cli") == "cli":
        return "subscription"
    return "local" if price["blended"] == 0 else "api"
