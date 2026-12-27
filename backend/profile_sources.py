"""벤치마크·모델 메타데이터 출처 레지스트리와 일일 갱신(OR2 · D174 · PRD §3.5, §5.5).

출처마다 라이선스·귀속 문구와 세 허락 플래그(`raw_redistribution`, `derived_output`, `selection_guidance`)를
단일 표(`SOURCES`)로 관리하고, 수신한 정규화 행을 `runs/cache/sources/<id>.json`에 원자적으로 기록한다.
모든 수신기는 모델(LLM 어댑터)을 절대 호출하지 않는다(호출 0).
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend import aa_bench, atomic_io, model_tasks as pr, read_scope, storage

_log = logging.getLogger(__name__)

# ── 상수 · 상태 어휘 ──────────────────────────────────────────────────

STATUS_VALUES: tuple[str, ...] = ("fresh", "stale", "failed", "unknown")
CLOCK_SKEW: int = 300               # 5분 — 이보다 미래인 fetched_at 은 시계 어긋남으로 보아 unknown 처리
DESIGN_MAX_AGE: int = 86_400        # 기본 주기 24시간(초)
PUBLIC_BENCHMARK_MAX_AGE: int = 7 * 86_400  # 추천 표지 자격 문턱 7일(초)
HTTP_TIMEOUT: int = 20
MIN_MODELS: int = 2

# 출처별 최소 모델 수 — 비어 있거나 1건뿐인 조각 응답이 정상 캐시를 덮지 못하게 막는다.
MIN_MODELS_BY_SOURCE: dict[str, int] = {
    "aa": 2,
    "openrouter": 2,
    "epoch": 2,
    "arena": 2,
}

# ── 출처 등록표(SOURCES) ──────────────────────────────────────────────

SOURCES: dict[str, dict[str, Any]] = {
    "aa": {
        "id": "aa",
        "name": "Artificial Analysis",
        "url": aa_bench.AA_URL,
        "source_url": aa_bench.AA_URL,
        "cadence": DESIGN_MAX_AGE,
        "terms": "Artificial Analysis API Terms v1.1 (proprietary; attribution required; no raw redistribution, derived output, or third-party selection guidance without written consent)",
        "attribution": "Artificial Analysis (https://artificialanalysis.ai)",
        "raw_redistribution": False,
        "derived_output": False,
        "selection_guidance": False,
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter Models API",
        "url": "https://openrouter.ai/api/v1/models",
        "source_url": "https://openrouter.ai/api/v1/models",
        "cadence": DESIGN_MAX_AGE,
        "terms": "OpenRouter public catalog API (unauthenticated; reseller reference price and context window only, not benchmark selection guidance)",
        "attribution": "OpenRouter (https://openrouter.ai/api/v1/models)",
        "raw_redistribution": True,
        "derived_output": True,
        "selection_guidance": False,
    },
    "epoch": {
        "id": "epoch",
        "name": "Epoch AI Benchmark Data",
        "url": "https://epoch.ai/data/benchmark_data.zip",
        "source_url": "https://epoch.ai/data/benchmark_data.zip",
        "cadence": DESIGN_MAX_AGE,
        "terms": "CC BY 4.0 (Epoch AI public benchmark dataset)",
        "attribution": "Epoch AI Benchmark Data (https://epoch.ai/data), licensed under CC BY 4.0",
        "raw_redistribution": True,
        "derived_output": True,
        "selection_guidance": True,
    },
    "arena": {
        "id": "arena",
        "name": "Arena Public Dataset",
        "url": "https://datasets-server.huggingface.co/rows?dataset=lmarena-ai/leaderboard-dataset&config=text&split=latest&offset=0&length=100",
        "source_url": "https://datasets-server.huggingface.co/rows?dataset=lmarena-ai/leaderboard-dataset&config=text&split=latest&offset=0&length=100",
        "cadence": DESIGN_MAX_AGE,
        "terms": "CC BY 4.0 (Arena / LMArena public dataset release only; no leaderboard HTML scraping)",
        "attribution": "Arena (formerly LMArena, https://arena.ai), CC BY 4.0 public dataset",
        "raw_redistribution": True,
        "derived_output": True,
        "selection_guidance": True,
    },
}

INTERNAL_SOURCES: dict[str, dict[str, Any]] = {
    "registry": {
        "id": "registry",
        "name": "Nabla Registry",
        "url": "registry/models.json",
        "source_url": "registry/models.json",
        "cadence": DESIGN_MAX_AGE,
        "terms": "Workspace registry metadata",
        "attribution": "Nabla local registry (registry/models.json)",
        "raw_redistribution": True,
        "derived_output": True,
        "selection_guidance": True,
    },
    "nabla": {
        "id": "nabla",
        "name": "Nabla Observed Runs",
        "url": "runs/",
        "source_url": "runs/",
        "cadence": DESIGN_MAX_AGE,
        "terms": "Workspace local execution telemetry",
        "attribution": "Nabla workspace observed runs",
        "raw_redistribution": True,
        "derived_output": True,
        "selection_guidance": True,
    },
}

ALL_SOURCES: dict[str, dict[str, Any]] = {**SOURCES, **INTERNAL_SOURCES}

# 프로세스 내 최근 수신 실패 사유 (캐시 파일은 덮어쓰지 않고 상태 판정에만 반영)
_LAST_ERRORS: dict[str, str] = {}


def clear_runtime_state() -> None:
    """테스트 격리용 — 메모리 내 실패 기록과 읽어 둔 캐시 문서를 비운다."""
    _LAST_ERRORS.clear()
    _shared_docs.clear()


def source_meta(source_id: str | None) -> dict[str, Any] | None:
    if not source_id:
        return None
    return ALL_SOURCES.get(source_id)


def is_agent_permitted(source_id: str | None) -> bool:
    """`agent` 청중 및 내보내기에 실을 수 있는 출처인가 — 세 허락 플래그가 모두 참이어야 한다."""
    meta = source_meta(source_id)
    if not meta:
        return False
    return bool(
        meta.get("raw_redistribution")
        and meta.get("derived_output")
        and meta.get("selection_guidance")
    )


def is_installed_build() -> bool:
    """패키징된 데스크톱 설치본인가(개발 체크아웃과 구분)."""
    if os.environ.get("NABLA_SEED_DIR", "").strip():
        return True
    try:
        from backend import bootstrap
        return bootstrap.read_marker(storage.root()) is not None
    except Exception:
        return False


def is_selection_guidance_permitted(
    source_id: str | None,
    *,
    audience: str = "owner",
    installed_build: bool | None = None,
) -> bool:
    """모델 선택 안내(Recommended 표지 등)에 쓸 수 있는 출처인가.

    - `agent` 청중이거나 설치본(`installed_build=True`)에서는 세 허락 플래그가 모두 참인 출처만 허용한다.
    - 개발 체크아웃의 `owner` 화면에서만 개인 키 기반 AA(`source_id == "aa"`)를 허용한다(PRD §3.5, §5.6).
    """
    if not source_id:
        return False
    if is_agent_permitted(source_id):
        return True
    installed = is_installed_build() if installed_build is None else bool(installed_build)
    if audience == "owner" and not installed and source_id == "aa":
        return True
    return False


# ── 캐시 경로 ─────────────────────────────────────────────────────────

def cache_dir() -> Path:
    return storage.runs_dir() / "cache" / "sources"


def cache_path(source_id: str) -> Path:
    if source_id not in ALL_SOURCES:
        raise ValueError(f"Unknown source id: {source_id!r}")
    return cache_dir() / f"{source_id}.json"


# ── 닫힌 4상태 판정(fresh / stale / failed / unknown) ──────────────────

def _parse_timestamp(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        if math.isnan(f) or math.isinf(f) or f <= 0:
            return None
        return f
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            f = float(s)
            if math.isnan(f) or math.isinf(f) or f <= 0:
                return None
            return f
        except ValueError:
            pass
        try:
            iso = s[:-1] + "+00:00" if s.endswith("Z") else s
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ts = dt.timestamp()
            return ts if ts > 0 else None
        except ValueError:
            return None
    return None


def classify_status(
    fetched_at: Any,
    *,
    now: float | None = None,
    cadence: int = DESIGN_MAX_AGE,
    has_data: bool = True,
    failed: bool = False,
) -> str:
    """출처·행의 신선도 상태를 닫힌 4어휘(`fresh`, `stale`, `failed`, `unknown`)로 판정한다.

    - 미래로 튄 `fetched_at`(`now - ts < -CLOCK_SKEW`)은 언제나 `"unknown"`으로 다룬다.
    - 유효한 데이터가 있고 `age <= cadence`이며 최근 실패가 없으면 `"fresh"`.
    - 유효한 데이터가 있으나 `age > cadence`이거나 갱신이 실패했으면 `"stale"`.
    - 유효한 데이터가 없고 실패 기록이 있으면 `"failed"`, 한 번도 받지 않았으면 `"unknown"`.
    """
    current = float(time.time() if now is None else now)
    ts = _parse_timestamp(fetched_at)
    if ts is not None and (current - ts) < -CLOCK_SKEW:
        return "unknown"
    if ts is None or not has_data:
        return "failed" if failed else "unknown"
    age = max(0.0, current - ts)
    if failed or age > cadence:
        return "stale"
    return "fresh"


def ts_to_iso(fetched_at: Any, *, now: float | None = None) -> str | None:
    """유효한 타임스탬프를 UTC ISO-8601 문자열로 바꾼다. 미래로 튄 값은 None."""
    current = float(time.time() if now is None else now)
    ts = _parse_timestamp(fetched_at)
    if ts is None or (current - ts) < -CLOCK_SKEW:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── 출처·필드별 빈 값 / 0.0 규칙 ──────────────────────────────────────

# 0 이하를 "측정 안 됨(None)"으로 다루는 양수 전용 필드
_POSITIVE_ONLY_FIELDS: dict[str, frozenset[str]] = {
    "aa": frozenset({
        "output_tps",
        "ttft_s",
        "price_in",
        "price_out",
        "price_blended",
        "input_per_mtok",
        "output_per_mtok",
        "blended_per_mtok",
        "context_window_tokens",
        "context_length",
    }),
    "openrouter": frozenset({
        "price_in",
        "price_out",
        "price_blended",
        "input_per_mtok",
        "output_per_mtok",
        "blended_per_mtok",
        "prompt",
        "completion",
        "context_window_tokens",
        "context_length",
    }),
    "epoch": frozenset({
        "context_window_tokens",
        "context_length",
        "training_compute_flop",
        "parameters",
    }),
    "arena": frozenset({
        "context_window_tokens",
        "context_length",
    }),
}

_INT_FIELDS: frozenset[str] = frozenset({
    "context_window_tokens",
    "context_length",
    "votes",
    "num_battles",
})


def normalize_field(source_id: str, field: str, value: Any) -> float | int | None:
    """출처(`source_id`)와 칸(`field`)에 따른 0 / 빈 값 정규화 규칙.

    - AA 의 속도(`output_tps`) · 첫 토큰 지연(`ttft_s`) · 가격(`price_*`) · 문맥 길이의 0.0 은 미측정(`None`).
    - OpenRouter 의 가격 · 문맥 길이 0 이하는 미측정(`None`).
    - 점수 · 지수 · 평가율(`intelligence_index`, `coding_index`, `math_index`, `arena_score`, `elo`, `evals.*`, `score` 등)의
      `0` 또는 `0.0` 은 유효한 측정값 `0.0` 으로 보존한다(음수만 `None`).
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s or s.lower() in {"n/a", "na", "null", "none", "nan", "-"}:
            return None
        try:
            num = float(s)
        except ValueError:
            return None
    elif isinstance(value, (int, float)):
        num = float(value)
    else:
        return None

    if math.isnan(num) or math.isinf(num):
        return None

    pos_only = _POSITIVE_ONLY_FIELDS.get(source_id, frozenset())
    if field in pos_only:
        if num <= 0.0:
            return None
        return int(num) if field in _INT_FIELDS else num

    # 점수·비율·배틀 수 등 음수가 될 수 없는 지표: 0.0 은 유효한 값으로 유지
    if num < 0.0:
        return None
    if field in _INT_FIELDS:
        return int(num)
    return 0.0 if num == 0.0 else num


# ── 출처별 행 정규화 ──────────────────────────────────────────────────

def _clean_id(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return pr.clean_text(val, 160).strip()


def normalize_aa_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    """AA API v2 원본 행 또는 캐시 행을 정규화한다(점수 0.0 보존, 속도·가격 0.0 은 None)."""
    if not isinstance(raw, dict):
        return None
    slug = _clean_id(raw.get("slug") or raw.get("id"))
    name = _clean_id(raw.get("name") or slug)
    if not slug and not name:
        return None
    slug = slug or name.lower().replace(" ", "-")

    ev_raw = raw.get("evaluations") if isinstance(raw.get("evaluations"), dict) else {}
    evals_in = raw.get("evals") if isinstance(raw.get("evals"), dict) else {}
    pr_raw = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    cr_raw = raw.get("model_creators") if isinstance(raw.get("model_creators"), dict) else {}

    # 전용 지수 3종 — 원본 키와 정규화 키 모두 지원하되 0.0 점수를 보존한다.
    intel_val = raw.get(
        "intelligence_index",
        ev_raw.get("artificial_analysis_intelligence_index"),
    )
    coding_val = raw.get(
        "coding_index",
        ev_raw.get("artificial_analysis_coding_index"),
    )
    math_val = raw.get(
        "math_index",
        ev_raw.get("artificial_analysis_math_index"),
    )

    dedicated = {
        "artificial_analysis_intelligence_index",
        "artificial_analysis_coding_index",
        "artificial_analysis_math_index",
    }
    evals: dict[str, float] = {}
    for k, v in {**ev_raw, **evals_in}.items():
        if k in dedicated:
            continue
        nv = normalize_field("aa", k, v)
        if nv is not None:
            evals[str(k)] = float(nv)

    ctx_raw = (
        raw.get("context_window_tokens")
        or raw.get("context_window")
        or raw.get("context_length")
        or raw.get("max_input_tokens")
    )

    creator = _clean_id(raw.get("creator") or cr_raw.get("name")) or None
    creator_slug = _clean_id(raw.get("creator_slug") or cr_raw.get("slug")) or None

    return {
        "id": _clean_id(raw.get("id")) or slug,
        "name": name,
        "slug": slug,
        "release_date": _clean_id(raw.get("release_date")) or None,
        "creator": creator,
        "creator_slug": creator_slug,
        "intelligence_index": normalize_field("aa", "intelligence_index", intel_val),
        "coding_index": normalize_field("aa", "coding_index", coding_val),
        "math_index": normalize_field("aa", "math_index", math_val),
        "evals": evals,
        "output_tps": normalize_field(
            "aa",
            "output_tps",
            raw.get("output_tps", raw.get("median_output_tokens_per_second")),
        ),
        "ttft_s": normalize_field(
            "aa",
            "ttft_s",
            raw.get("ttft_s", raw.get("median_time_to_first_token_seconds")),
        ),
        "ttfat_s": normalize_field(
            "aa",
            "ttft_s",
            raw.get("ttfat_s", raw.get("median_time_to_first_answer_token")),
        ),
        "price_in": normalize_field(
            "aa",
            "price_in",
            raw.get("price_in", pr_raw.get("price_1m_input_tokens")),
        ),
        "price_out": normalize_field(
            "aa",
            "price_out",
            raw.get("price_out", pr_raw.get("price_1m_output_tokens")),
        ),
        "price_blended": normalize_field(
            "aa",
            "price_blended",
            raw.get("price_blended", pr_raw.get("price_1m_blended_3_to_1")),
        ),
        "context_window_tokens": normalize_field("aa", "context_window_tokens", ctx_raw),
    }


def _openrouter_price_per_mtok(raw_val: Any) -> float | None:
    """OpenRouter 단가(토큰당 USD 문자열 또는 1M 토큰당 USD)를 1M 토큰당 USD 로 변환한다."""
    v = normalize_field("openrouter", "price_in", raw_val)
    if v is None:
        return None
    f = float(v)
    # OpenRouter `/api/v1/models` 의 pricing.prompt / completion 은 토큰 1개당 USD (예: "0.000003" = $3/Mtok)
    if 0.0 < f < 0.01:
        return round(f * 1_000_000.0, 6)
    return round(f, 6)


def normalize_openrouter_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    """OpenRouter `/api/v1/models` 항목을 정규화한다."""
    if not isinstance(raw, dict):
        return None
    full_id = _clean_id(raw.get("id") or raw.get("slug"))
    name = _clean_id(raw.get("name") or full_id)
    if not full_id and not name:
        return None

    # "anthropic/claude-sonnet-4-6" -> creator="anthropic", slug="claude-sonnet-4-6"
    creator = _clean_id(raw.get("creator")) or None
    if "/" in full_id:
        prefix, _, tail = full_id.partition("/")
        creator = creator or prefix
        base_slug = tail
    else:
        base_slug = full_id or name.lower().replace(" ", "-")
    # OpenRouter 버전 접미(예: ":free", ":beta") 제거한 기본 슬러그
    clean_slug = base_slug.split(":", 1)[0].replace(".", "-") if base_slug else ""
    slug = _clean_id(raw.get("slug")) or clean_slug or full_id

    # 표시 이름에서 "Anthropic: " 같은 접두가 있으면 모델명도 깨끗이 유지
    if ":" in name:
        _, _, after = name.partition(":")
        if after.strip():
            name = after.strip()

    pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    top_prov = raw.get("top_provider") if isinstance(raw.get("top_provider"), dict) else {}

    if "input_per_mtok" in raw or "price_in" in raw or "input_per_mtok" in pricing:
        price_in = normalize_field(
            "openrouter",
            "price_in",
            raw.get("input_per_mtok", raw.get("price_in", pricing.get("input_per_mtok"))),
        )
    else:
        price_in = _openrouter_price_per_mtok(pricing.get("prompt"))

    if "output_per_mtok" in raw or "price_out" in raw or "output_per_mtok" in pricing:
        price_out = normalize_field(
            "openrouter",
            "price_out",
            raw.get("output_per_mtok", raw.get("price_out", pricing.get("output_per_mtok"))),
        )
    else:
        price_out = _openrouter_price_per_mtok(pricing.get("completion"))

    price_blended = normalize_field(
        "openrouter",
        "price_blended",
        raw.get("blended_per_mtok", raw.get("price_blended", pricing.get("blended_per_mtok"))),
    )
    if price_blended is None and price_in is not None and price_out is not None:
        price_blended = round((3.0 * float(price_in) + float(price_out)) / 4.0, 6)

    ctx_raw = (
        raw.get("context_window_tokens")
        or raw.get("context_length")
        or top_prov.get("context_length")
    )
    ctx = normalize_field("openrouter", "context_window_tokens", ctx_raw)

    return {
        "id": full_id or slug,
        "name": name or slug,
        "slug": slug,
        "raw_slug": base_slug,
        "creator": creator,
        "context_window_tokens": ctx,
        "price_in": float(price_in) if price_in is not None else None,
        "price_out": float(price_out) if price_out is not None else None,
        "price_blended": float(price_blended) if price_blended is not None else None,
        "input_per_mtok": float(price_in) if price_in is not None else None,
        "output_per_mtok": float(price_out) if price_out is not None else None,
        "blended_per_mtok": float(price_blended) if price_blended is not None else None,
        # 도구를 쓸 줄 아는가(D799, `tool_support`) — 목록이 적어 준 때만
        **({"tools": "tools" in raw["supported_parameters"]} if isinstance(raw.get("supported_parameters"), list) else {}),
    }


_EPOCH_BENCH_KEY_MAP: dict[str, str] = {
    "gpqa": "gpqa",
    "gpqa_diamond": "gpqa",
    "gpqa diamond": "gpqa",
    "math_500": "math_500",
    "math-500": "math_500",
    "math_level_5": "math_500",
    "math level 5": "math_500",
    "aime": "aime",
    "aime_2025": "aime_25",
    "aime 2025": "aime_25",
    "aime_25": "aime_25",
    "otis_mock_aime_2024_2025": "aime_25",
    "swe_bench_verified": "coding_index",
    "swe-bench verified": "coding_index",
    "frontierswe_external": "frontierswe",
    "frontiercode_external": "frontiercode",
    "deepswe_external": "deepswe",
    "livecodebench": "livecodebench",
    "live_bench_external": "livecodebench",
    "scicode": "scicode",
    "scicode_external": "scicode",
    "mmlu_pro": "mmlu_pro",
    "mmlu-pro": "mmlu_pro",
    "tau2": "tau2",
    "tau_bench": "tau2",
    "terminalbench_hard": "terminalbench_hard",
    "terminalbench_external": "terminalbench_hard",
    "terminal-bench": "terminalbench_hard",
    "simpleqa_verified": "simpleqa",
    "frontiermath": "frontiermath",
    "ifbench": "ifbench",
    "lcr": "lcr",
    "hle": "hle",
    "hle_external": "hle",
    "humanitys_last_exam": "hle",
    "eci": "intelligence_index",
    "ECI": "intelligence_index",
    "eci_score": "intelligence_index",
    "ECI Score": "intelligence_index",
    "Epoch Capabilities Index": "intelligence_index",
    "epoch_capabilities_index": "intelligence_index",
    "capabilities_index": "intelligence_index",
}

_EPOCH_ZIP_BENCH_FILES: tuple[str, ...] = (
    "epoch_capabilities_index/eci_scores.csv",
    "swe_bench_verified.csv",
    "frontierswe_external.csv",
    "frontiercode_external.csv",
    "deepswe_external.csv",
    "gpqa_diamond.csv",
    "math_level_5.csv",
    "otis_mock_aime_2024_2025.csv",
    "frontiermath.csv",
    "simpleqa_verified.csv",
    "terminalbench_external.csv",
    "live_bench_external.csv",
    "hle_external.csv",
    "scicode_external.csv",
)

_EFFORT_SUFFIX_RE = re.compile(
    r"^(?P<base>.+?)[-_](?P<effort>minimal|low|medium|high|xhigh|max|none|unknown|thinking)$",
    re.IGNORECASE,
)


def _strip_effort_slug(raw_slug: str) -> tuple[str, str | None]:
    m = _EFFORT_SUFFIX_RE.match(raw_slug.strip())
    if m:
        eff = m.group("effort").lower()
        return pr._norm(m.group("base")), (None if eff == "unknown" else eff)
    return pr._norm(raw_slug), None


def normalize_epoch_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Epoch AI 벤치마크 데이터 행(CC BY 4.0)을 정규화한다."""
    if not isinstance(raw, dict):
        return None
    raw_slug = _clean_id(
        raw.get("slug")
        or raw.get("model_id")
        or raw.get("Model version")
        or raw.get("Model")
        or raw.get("model")
        or raw.get("id")
    )
    name = _clean_id(
        raw.get("name")
        or raw.get("Display name")
        or raw.get("model_name")
        or raw.get("Model name")
        or raw.get("Model")
        or raw.get("Model version")
        or raw.get("model")
        or raw_slug
    )
    if not raw_slug and not name:
        return None
    slug, effort = _strip_effort_slug(raw_slug or name)
    if not slug:
        return None
    if "(" not in name:
        m_name = _EFFORT_SUFFIX_RE.match(name)
        if m_name:
            name = m_name.group("base")
        if effort:
            name = f"{name} ({effort})"

    creator = _clean_id(
        raw.get("creator")
        or raw.get("organization")
        or raw.get("Organization")
        or raw.get("developer")
    ) or None
    release_date = _clean_id(
        raw.get("release_date")
        or raw.get("Release date")
        or raw.get("publication_date")
        or raw.get("Publication date")
        or raw.get("date")
    ) or None

    evals: dict[str, float] = {}
    raw_evals = raw.get("evals") if isinstance(raw.get("evals"), dict) else {}
    scores_dict = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}

    for k, v in {**scores_dict, **raw_evals}.items():
        mapped = _EPOCH_BENCH_KEY_MAP.get(str(k), _EPOCH_BENCH_KEY_MAP.get(str(k).lower(), str(k)))
        nv = normalize_field("epoch", mapped, v)
        if nv is not None:
            evals[mapped] = float(nv)

    # 단일 (benchmark, score) 롱 포맷 또는 ZIP 내 개별 CSV 행 지원
    bench_name = _clean_id(raw.get("benchmark") or raw.get("task") or raw.get("Benchmark"))
    has_score_col = any(
        k in raw for k in ("score", "value", "Score", "Best score (across scorers)", "mean_score")
    )
    if bench_name and has_score_col:
        raw_score = raw.get("score")
        if raw_score is None or raw_score == "":
            raw_score = raw.get("value")
        if raw_score is None or raw_score == "":
            raw_score = raw.get("Score")
        if raw_score is None or raw_score == "":
            raw_score = raw.get("Best score (across scorers)")
        if raw_score is None or raw_score == "":
            raw_score = raw.get("mean_score")
        mapped = _EPOCH_BENCH_KEY_MAP.get(
            bench_name,
            _EPOCH_BENCH_KEY_MAP.get(bench_name.lower(), bench_name.lower().replace(" ", "_")),
        )
        nv = normalize_field("epoch", mapped, raw_score)
        if nv is not None:
            evals[mapped] = float(nv)

    # 탑레벨에 알려진 벤치마크 키가 직접 있는 와이드 포맷(예: eci_scores.csv 의 eci / ECI Score) 지원
    for k, mapped in _EPOCH_BENCH_KEY_MAP.items():
        if k in raw and mapped not in evals:
            nv = normalize_field("epoch", mapped, raw.get(k))
            if nv is not None:
                evals[mapped] = float(nv)
                if k in ("eci", "ECI", "eci_score", "ECI Score", "Epoch Capabilities Index", "epoch_capabilities_index"):
                    evals["eci"] = float(nv)

    intel = normalize_field(
        "epoch",
        "intelligence_index",
        raw.get("intelligence_index", evals.pop("intelligence_index", None)),
    )
    coding = normalize_field(
        "epoch",
        "coding_index",
        raw.get("coding_index", evals.pop("coding_index", None)),
    )
    if coding is not None:
        evals.setdefault("swe_bench_verified", float(coding))
        evals.setdefault("swe_bench", float(coding))
    math_idx = normalize_field(
        "epoch",
        "math_index",
        raw.get("math_index", evals.pop("math_index", None)),
    )

    # 지수가 비어 있고 대표 세부 지표가 있으면 호환 필드로도 노출(0.0 은 0.0 그대로 보존)
    if intel is None and "gpqa" in evals:
        gpqa_val = evals["gpqa"]
        intel = round(gpqa_val * 100.0, 2) if 0.0 < gpqa_val <= 1.0 else gpqa_val
    if coding is None:
        for ck in ("frontiercode", "frontierswe", "deepswe", "livecodebench"):
            if ck in evals:
                c_val = evals[ck]
                coding = round(c_val * 100.0, 2) if 0.0 < c_val <= 1.0 else c_val
                break
    if math_idx is None and "math_500" in evals:
        m_val = evals["math_500"]
        math_idx = round(m_val * 100.0, 2) if 0.0 < m_val <= 1.0 else m_val

    return {
        "id": _clean_id(
            raw.get("model_id")
            or raw.get("Model version")
            or raw.get("slug")
            or raw.get("id")
        ) or slug,
        "name": name,
        "slug": slug,
        "effort": effort,
        "release_date": release_date,
        "creator": creator,
        "intelligence_index": float(intel) if intel is not None else None,
        "coding_index": float(coding) if coding is not None else None,
        "math_index": float(math_idx) if math_idx is not None else None,
        "evals": evals,
        "context_window_tokens": normalize_field(
            "epoch",
            "context_window_tokens",
            raw.get("context_window_tokens", raw.get("context_length")),
        ),
    }


def normalize_arena_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Arena(옛 LMArena) CC BY 4.0 공개 데이터셋 행을 정규화한다."""
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("row"), dict):
        raw = raw["row"]
    # Arena 텍스트 리더보드에 여러 카테고리가 섞여 있을 때는 overall 또는 카테고리 미지정 행만 기본 점수로 삼는다
    cat = _clean_id(raw.get("category")).lower()
    if cat and cat not in ("overall", "full", "text", "coding", "math", "hard_prompts"):
        return None

    raw_slug = _clean_id(
        raw.get("slug")
        or raw.get("model_id")
        or raw.get("model")
        or raw.get("model_name")
        or raw.get("key")
        or raw.get("id")
    )
    name = _clean_id(
        raw.get("name")
        or raw.get("display_name")
        or raw.get("model_name")
        or raw.get("model")
        or raw_slug
    )
    if not raw_slug and not name:
        return None
    slug, effort = _strip_effort_slug(raw_slug or name)
    if not slug:
        return None
    if "(" not in name:
        m_name = _EFFORT_SUFFIX_RE.match(name)
        if m_name:
            name = m_name.group("base")
        if effort:
            name = f"{name} ({effort})"

    creator = _clean_id(raw.get("creator") or raw.get("organization") or raw.get("provider")) or None
    release_date = _clean_id(
        raw.get("release_date") or raw.get("leaderboard_publish_date") or raw.get("date")
    ) or None

    elo = normalize_field(
        "arena",
        "arena_score",
        raw.get("arena_score", raw.get("elo", raw.get("rating", raw.get("arena_elo")))),
    )
    coding_elo = normalize_field(
        "arena",
        "coding_index",
        raw.get("coding_index", raw.get("coding_elo", raw.get("coding"))),
    )
    math_elo = normalize_field(
        "arena",
        "math_index",
        raw.get("math_index", raw.get("math_elo", raw.get("math"))),
    )
    intel = normalize_field(
        "arena",
        "intelligence_index",
        raw.get("intelligence_index", elo),
    )

    evals: dict[str, float] = {}
    if isinstance(raw.get("evals"), dict):
        for k, v in raw["evals"].items():
            nv = normalize_field("arena", str(k), v)
            if nv is not None:
                evals[str(k)] = float(nv)
    if elo is not None:
        evals.setdefault("arena_elo", float(elo))
    if coding_elo is not None:
        evals.setdefault("coding_elo", float(coding_elo))
    if math_elo is not None:
        evals.setdefault("math_elo", float(math_elo))

    for extra_key in ("hard_prompts_elo", "instruction_following_elo", "multi_turn_elo", "longer_query_elo"):
        if extra_key in raw:
            nv = normalize_field("arena", extra_key, raw.get(extra_key))
            if nv is not None:
                evals[extra_key] = float(nv)

    return {
        "id": _clean_id(
            raw.get("model_id")
            or raw.get("model")
            or raw.get("model_name")
            or raw.get("slug")
            or raw.get("id")
        ) or slug,
        "name": name,
        "slug": slug,
        "effort": effort,
        "release_date": release_date,
        "creator": creator,
        "arena_score": float(elo) if elo is not None else None,
        "intelligence_index": float(intel) if intel is not None else None,
        "coding_index": float(coding_elo) if coding_elo is not None else None,
        "math_index": float(math_elo) if math_elo is not None else None,
        "evals": evals,
        "votes": normalize_field("arena", "votes", raw.get("votes", raw.get("num_battles", raw.get("vote_count")))),
    }


def normalize_row(source_id: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    if source_id == "aa":
        return normalize_aa_row(raw)
    if source_id == "openrouter":
        return normalize_openrouter_row(raw)
    if source_id == "epoch":
        return normalize_epoch_row(raw)
    if source_id == "arena":
        return normalize_arena_row(raw)
    raise ValueError(f"Unsupported source_id: {source_id!r}")


_EFFORT_RANK = {
    "max": 7,
    "xhigh": 6,
    "high": 5,
    "thinking": 4,
    "reasoning": 4,
    "medium": 3,
    "low": 2,
    "minimal": 1,
    "none": 0,
}


def _merge_epoch_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """롱 포맷·ZIP 다중 CSV 로 들어온 Epoch 행들을 슬러그 단위로 병합한다."""
    by_slug: dict[str, dict[str, Any]] = {}
    for r in rows:
        slug = r["slug"]
        if slug not in by_slug:
            by_slug[slug] = dict(r, evals=dict(r.get("evals") or {}))
            continue
        cur = by_slug[slug]
        r_eff = r.get("effort")
        c_eff = cur.get("effort")
        if r_eff and (not c_eff or _EFFORT_RANK.get(r_eff, 0) > _EFFORT_RANK.get(c_eff, 0)):
            cur["effort"] = r_eff
            cur["name"] = r.get("name") or cur.get("name")
        for field in ("release_date", "creator", "context_window_tokens"):
            if cur.get(field) is None and r.get(field) is not None:
                cur[field] = r[field]
        for num_field in ("intelligence_index", "coding_index", "math_index"):
            rv = r.get(num_field)
            cv = cur.get(num_field)
            if rv is not None and (cv is None or float(rv) > float(cv)):
                cur[num_field] = rv
        for ek, ev in (r.get("evals") or {}).items():
            cev = cur["evals"].get(ek)
            if cev is None or float(ev) > float(cev):
                cur["evals"][ek] = ev
    return list(by_slug.values())


def _parse_epoch_zip(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Epoch AI `benchmark_data.zip` 바이트에서 ECI 및 핵심 벤치마크 CSV 들을 읽어 병합한다."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"epoch: invalid zip archive: {exc}") from exc
    names = set(zf.namelist())
    collected: list[dict[str, Any]] = []
    for target in _EPOCH_ZIP_BENCH_FILES:
        if target not in names:
            continue
        text = zf.read(target).decode("utf-8", errors="replace")
        stem = Path(target).stem
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            item = dict(row)
            if stem != "eci_scores" and "benchmark" not in item and "Benchmark" not in item:
                item["benchmark"] = stem
            norm = normalize_epoch_row(item)
            if norm is not None:
                collected.append(norm)
    return _merge_epoch_rows(collected)


def parse_payload(source_id: str, payload: Any) -> list[dict[str, Any]]:
    """수신한 원본(JSON 문자열·dict·list 또는 Epoch ZIP/CSV)을 정규화된 모델 행 목록으로 파싱한다."""
    if payload is None:
        raise ValueError(f"{source_id}: empty payload")

    if isinstance(payload, (bytes, bytearray)):
        raw_bytes = bytes(payload)
        if source_id == "epoch" and raw_bytes.startswith(b"PK\x03\x04"):
            return _parse_epoch_zip(raw_bytes)
        payload = raw_bytes.decode("utf-8", errors="replace")

    if isinstance(payload, str):
        stripped = payload.lstrip()
        if not stripped:
            raise ValueError(f"{source_id}: blank payload")
        # Arena 등 어떤 출처도 HTML 스크래핑 응답은 거절한다
        if stripped.lower().startswith(("<!doctype html", "<html")) or "<table" in stripped.lower():
            raise ValueError(f"{source_id}: HTML payload rejected (dataset API/JSON required)")
        try:
            payload = json.loads(stripped)
        except ValueError as exc:
            if source_id in ("epoch", "arena") and "," in stripped.splitlines()[0]:
                reader = csv.DictReader(io.StringIO(stripped))
                raw_list = [dict(r) for r in reader]
                norm = [x for r in raw_list if (x := normalize_row(source_id, r)) is not None]
                return _merge_epoch_rows(norm) if source_id == "epoch" else norm
            raise ValueError(f"{source_id}: invalid JSON payload: {exc}") from exc

    raw_items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        raw_items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            raw_items = [x for x in payload["data"] if isinstance(x, dict)]
        elif isinstance(payload.get("models"), list):
            raw_items = [x for x in payload["models"] if isinstance(x, dict)]
        elif isinstance(payload.get("leaderboard"), list):
            raw_items = [x for x in payload["leaderboard"] if isinstance(x, dict)]
        elif isinstance(payload.get("rows"), list):
            raw_items = [
                x["row"] if isinstance(x.get("row"), dict) else x
                for x in payload["rows"]
                if isinstance(x, dict)
            ]
        elif source_id == "arena" and all(isinstance(v, dict) for v in payload.values()) and payload:
            # {"model-a": {"elo": 1300, ...}, "model-b": {"elo": 1250, ...}} 형태 지원
            raw_items = [
                {"slug": str(k), "name": str(k), **v}
                for k, v in payload.items()
                if isinstance(v, dict)
            ]
        else:
            raise ValueError(f"{source_id}: payload missing models/data list")
    else:
        raise ValueError(f"{source_id}: unexpected payload type {type(payload).__name__}")

    normalized = [row for item in raw_items if (row := normalize_row(source_id, item)) is not None]
    if source_id == "epoch":
        normalized = _merge_epoch_rows(normalized)
    return normalized


def _has_meaningful_metrics(source_id: str, models: list[dict[str, Any]]) -> bool:
    if source_id == "openrouter":
        return any(
            m.get("price_in") is not None
            or m.get("price_out") is not None
            or m.get("context_window_tokens") is not None
            for m in models
        )
    if source_id == "arena":
        return any(
            m.get("arena_score") is not None
            or m.get("intelligence_index") is not None
            or bool(m.get("evals"))
            for m in models
        )
    # aa, epoch
    return any(
        m.get("intelligence_index") is not None
        or m.get("coding_index") is not None
        or m.get("math_index") is not None
        or bool(m.get("evals"))
        for m in models
    )


def _reject_implausible(
    source_id: str,
    models: list[dict[str, Any]],
    *,
    existing_count: int = 0,
    min_models: int | None = None,
) -> None:
    """빈 목록·초소형 목록·지표가 전무한 응답이 기존 정상 캐시를 덮어쓰지 못하게 거절한다."""
    if not isinstance(models, list):
        raise ValueError(f"{source_id}: models must be a list")
    floor = min_models if min_models is not None else MIN_MODELS_BY_SOURCE.get(source_id, MIN_MODELS)
    if existing_count >= 4:
        floor = max(floor, existing_count // 3)
    if len(models) < floor:
        raise ValueError(f"{source_id}: payload has {len(models)} models (< {floor})")
    if not _has_meaningful_metrics(source_id, models):
        raise ValueError(f"{source_id}: payload has no usable metrics or pricing fields")


# ── 캐시 읽기 · 쓰기 · 상태 ───────────────────────────────────────────

def load_cache(source_id: str) -> dict[str, Any] | None:
    """출처 캐시 문서를 읽는다. `aa`는 전용 캐시가 없으면 `aa_bench.cache_doc()`으로 폴백한다."""
    if source_id not in ALL_SOURCES:
        return None
    p = cache_path(source_id)
    if p.exists():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("models"), list):
                return doc
        except (OSError, ValueError):
            return None
    if source_id == "aa":
        aa_doc = aa_bench.cache_doc()
        if isinstance(aa_doc, dict) and isinstance(aa_doc.get("models"), list):
            models = [
                norm
                for m in aa_doc["models"]
                if isinstance(m, dict) and (norm := normalize_aa_row(m)) is not None
            ]
            return {
                "source": "aa",
                "source_url": SOURCES["aa"]["url"],
                "fetched_at": aa_doc.get("fetched_at"),
                "models": models,
            }
    return None


# 목록이 읽는 출처 캐시의 마지막 파싱 - 출처 → (파일들의 자리 · 수정 시각 · 크기, 문서). 행의 신원이 `_index_for` 의 열쇠라 파일이 그대로면 색인도 다시 짓지 않는다.
_shared_docs: dict[str, tuple[tuple, dict[str, Any] | None]] = {}


def shared_cache(source_id: str) -> dict[str, Any] | None:
    """`load_cache` 와 같은 답을 파일이 바뀔 때만 다시 읽는다. 여러 요청이 나눠 쓰는 객체라 읽기만 하는 쪽이 부른다."""
    if source_id not in ALL_SOURCES:
        return None
    p = cache_path(source_id)
    try:
        st = p.stat()
        stamp: tuple = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = (str(p),)
    if source_id == "aa":                                      # 전용 캐시가 없으면 `aa_bench` 의 것이 답이다
        stamp += (str(storage.runs_dir()), *aa_bench.cache_stamp())
    held = _shared_docs.get(source_id)
    if held is None or held[0] != stamp:
        held = _shared_docs[source_id] = (stamp, load_cache(source_id))
    return held[1]


def write_cache(source_id: str, models: list[dict[str, Any]], *, fetched_at: float | None = None) -> dict[str, Any]:
    """검증된 모델 목록을 `runs/cache/sources/<id>.json`에 원자적으로 기록한다."""
    meta = SOURCES.get(source_id) or ALL_SOURCES.get(source_id)
    if not meta:
        raise ValueError(f"Unknown source id: {source_id!r}")
    existing = load_cache(source_id)
    existing_count = len(existing.get("models") or []) if existing else 0
    _reject_implausible(source_id, models, existing_count=existing_count)

    ts = float(time.time() if fetched_at is None else fetched_at)
    doc = {
        "source": source_id,
        "source_url": meta["url"],
        "attribution": meta["attribution"],
        "terms": meta["terms"],
        "fetched_at": ts,
        "stale_after": int(meta.get("cadence", DESIGN_MAX_AGE)) * 2,
        "models": models,
    }
    atomic_io.write_json(cache_path(source_id), doc)
    _LAST_ERRORS.pop(source_id, None)
    return doc


def source_status(source_id: str, *, now: float | None = None) -> dict[str, Any]:
    """출처 한 곳의 상태 요약을 돌려준다(`state` 는 닫힌 4어휘 `fresh|stale|failed|unknown`)."""
    meta = source_meta(source_id)
    if not meta:
        raise ValueError(f"Unknown source id: {source_id!r}")
    current = float(time.time() if now is None else now)
    cadence = int(meta.get("cadence") or DESIGN_MAX_AGE)
    doc = load_cache(source_id)
    models = doc.get("models") if isinstance(doc, dict) and isinstance(doc.get("models"), list) else []
    raw_ts = doc.get("fetched_at") if isinstance(doc, dict) else None
    last_err = _LAST_ERRORS.get(source_id) or (doc.get("error") if isinstance(doc, dict) else None)

    state = classify_status(
        raw_ts,
        now=current,
        cadence=cadence,
        has_data=bool(models),
        failed=bool(last_err),
    )
    ts = _parse_timestamp(raw_ts)
    future_skewed = ts is not None and (current - ts) < -CLOCK_SKEW
    valid_ts = None if future_skewed else ts
    age_seconds = round(max(0.0, current - valid_ts), 1) if valid_ts is not None and models else None

    return {
        "id": source_id,
        "source": source_id,
        "name": meta.get("name", source_id),
        "url": meta["url"],
        "source_url": meta["url"],
        "cadence": cadence,
        "stale_after": cadence * 2,
        "terms": meta["terms"],
        "attribution": meta["attribution"],
        "raw_redistribution": bool(meta["raw_redistribution"]),
        "derived_output": bool(meta["derived_output"]),
        "selection_guidance": bool(meta["selection_guidance"]),
        "status": state,
        "state": state,
        "fetched_at": valid_ts,
        "as_of": ts_to_iso(valid_ts, now=current),
        "age_seconds": age_seconds,
        "model_count": len(models),
        "error": last_err,
    }


# ── 별칭(`registry/benchmark_aliases.json`) + D142 이름 매칭 ──────────

_RESTRICTED_MODEL_TOKENS = frozenset({"fable", "best", "auto", "latest", "default", "agent-default"})


def is_restricted_model_token(submodel: Any) -> bool:
    """Fable · `best` 등 추천·자동 선택 후보에서 제외하는 모델/별칭 토큰인가(PRD §4.5, §5.6)."""
    if not isinstance(submodel, str) or not submodel.strip():
        return True
    s = submodel.strip().lower()
    if s in _RESTRICTED_MODEL_TOKENS:
        return True
    tokens = set(re.split(r"[^a-z0-9]+", s))
    return bool(tokens & {"fable", "best"})


# 별칭 문서의 마지막 파싱 - (경로, 수정 시각, 크기) 가 같으면 다시 읽지 않는다. 프로필 한 벌이 이 파일을 백 번 넘게 찾는다.
_aliases_doc: tuple[tuple[str, int, int], Any] | None = None


def _read_aliases_doc(p: Path) -> Any:
    global _aliases_doc
    st = p.stat()
    sig = (str(p), st.st_mtime_ns, st.st_size)
    held = _aliases_doc
    if held is not None and held[0] == sig:
        return held[1]
    doc = json.loads(p.read_text(encoding="utf-8"))
    _aliases_doc = (sig, doc)
    return doc


def load_aliases(source_id: str | None = None) -> tuple[dict[str, str], bool]:
    """`registry/benchmark_aliases.json`에서 서브모델 → 슬러그 별칭 표를 읽는다."""
    p = storage.registry_dir() / "benchmark_aliases.json"
    try:
        doc = _read_aliases_doc(p)
    except (OSError, ValueError):
        return {}, False
    if not isinstance(doc, dict):
        return {}, False
    base = doc.get("aliases") if isinstance(doc.get("aliases"), dict) else doc.get("submodel_to_aa_slug")
    if not isinstance(base, dict):
        return {}, False
    out = {
        str(k): str(v)
        for k, v in base.items()
        if isinstance(k, str) and isinstance(v, str) and v
    }
    if source_id:
        override = doc.get(f"submodel_to_{source_id}_slug") or doc.get(f"{source_id}_aliases")
        if not isinstance(override, dict) and isinstance(doc.get("sources"), dict):
            override = doc["sources"].get(source_id)
        if isinstance(override, dict):
            for k, v in override.items():
                if isinstance(k, str) and isinstance(v, str) and v:
                    out[k] = v
    return out, True


_DATE_SUFFIX_RE = re.compile(r"-(?:20\d{2}[-_]?\d{2}[-_]?\d{2}|20\d{6}|\d{4})$")

# 색인 재사용 - `Index` 는 행 전체를 정규화해 묶고, 프로필 한 벌이 같은 행으로 `match_submodel` 을 백 번 넘게 부른다. 열쇠는 행 객체의 신원과 별칭이다.
# 캐시 파일이 바뀌면 행을 새로 읽으므로(`shared_cache`) 새 색인을 짓는다. 항목이 행을 붙들고 있어 쓰는 동안 id 가 재사용되지 않는다.
_INDEX_KEEP = 16
_indexes: OrderedDict[tuple, tuple[tuple, pr.Index]] = OrderedDict()
_indexes_lock = threading.Lock()


def _index_for(rows: list[dict[str, Any]], aliases: dict[str, str]) -> pr.Index:
    key = (tuple(map(id, rows)), repr(aliases))
    with _indexes_lock:
        hit = _indexes.get(key)
        if hit is not None:
            _indexes.move_to_end(key)
            return hit[1]
    idx = pr.Index(rows, aliases=aliases)
    with _indexes_lock:
        _indexes[key] = (tuple(rows), idx)
        while len(_indexes) > _INDEX_KEEP:
            _indexes.popitem(last=False)
    return idx


def match_submodel(
    submodel: str,
    rows: list[dict[str, Any]],
    *,
    effort: str | None = None,
    aliases: dict[str, str] | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    """등록 서브모델 이름을 D142 규칙(`model_tasks.Index`)과 별칭 표로 출처 행에 잇는다.

    - 별칭(`benchmark_aliases.json`)이 선언된 이름은 별칭이 정본이라, 대상이 행 목록에 없으면
      이름 규칙으로 폴백하지 않고 `broken_alias` 로 보고한다.
    - 평문 슬러그(현재 빌드)와 날짜 박힌 옛 슬러그가 함께 있으면 평문 슬러그를 우선한다.
    - 평문 슬러그 없이 여러 날짜 슬러그나 여러 계열이 걸리면 `ambiguous` 로 판정한다.
    """
    if aliases is None:
        aliases, _ = read_scope.once(("profile_sources.aliases", str(storage.registry_dir()), source_id), lambda: load_aliases(source_id))
    idx = _index_for(rows or [], aliases)
    res = idx.resolve(submodel)
    if res.alias_missing:
        return {
            "matched": False,
            "status": "broken_alias",
            "alias_missing": res.alias_missing,
            "family_key": "",
            "row": None,
            "variants": {},
            "ambiguous": frozenset(),
            "note": f"alias target missing: {res.alias_missing}",
        }

    text = str(submodel or "")
    raw = text.split("/")[-1]
    m_paren = pr._TRAIL_PAREN.search(raw)
    embedded = pr.row_variant(raw) if m_paren else None
    if m_paren and embedded is not None:
        raw = raw[:m_paren.start()]
    norm = pr._norm(raw)
    is_alias = any(
        k in idx.aliases
        for k in (pr._norm(text.split(" (")[0]), pr._norm(text), norm)
        if k
    )

    variants = res.variants
    ambiguous = res.ambiguous
    family_key = res.key
    base_status = "alias" if is_alias else "exact"

    if not family_key and not is_alias and norm:
        dated_rows: list[dict[str, Any]] = []
        for fk, frows in idx._families.items():
            if fk != norm and _DATE_SUFFIX_RE.sub("", fk) == norm:
                dated_rows.extend(frows)
        if dated_rows:
            variants, ambiguous = idx._group(dated_rows, norm)
            family_key = norm
            base_status = "dated"

    if not family_key:
        return {
            "matched": False,
            "status": "unmatched",
            "alias_missing": None,
            "family_key": "",
            "row": None,
            "variants": {},
            "ambiguous": frozenset(),
            "note": "no matching family",
        }

    wanted_eff = pr._norm(effort) if isinstance(effort, str) and effort.strip() else res.embedded
    if wanted_eff:
        if wanted_eff in ambiguous:
            return {
                "matched": False,
                "status": "ambiguous",
                "alias_missing": None,
                "family_key": family_key,
                "row": None,
                "variants": variants,
                "ambiguous": ambiguous,
                "note": f"ambiguous variant: {wanted_eff}",
            }
        if wanted_eff in variants:
            row = variants[wanted_eff]
            if base_status == "exact" and _DATE_SUFFIX_RE.search(str(row.get("slug") or "")) and idx._plain_slug(row) != family_key:
                base_status = "dated"
            return {
                "matched": True,
                "status": base_status,
                "alias_missing": None,
                "family_key": family_key,
                "row": row,
                "variants": variants,
                "ambiguous": ambiguous,
                "note": None,
            }
        if not ambiguous and ("single" in variants or "reasoning" in variants) and not any(k in pr.LADDER for k in variants):
            lbl = "single" if "single" in variants else "reasoning"
            row = variants[lbl]
            if base_status == "exact" and _DATE_SUFFIX_RE.search(str(row.get("slug") or "")) and idx._plain_slug(row) != family_key:
                base_status = "dated"
            return {
                "matched": True,
                "status": base_status,
                "alias_missing": None,
                "family_key": family_key,
                "row": row,
                "variants": variants,
                "ambiguous": ambiguous,
                "note": lbl,
            }
        st = "ambiguous" if ambiguous else "unmeasured_effort"
        return {
            "matched": False,
            "status": st,
            "alias_missing": None,
            "family_key": family_key,
            "row": None,
            "variants": variants,
            "ambiguous": ambiguous,
            "note": st,
        }

    if ambiguous and not variants:
        return {
            "matched": False,
            "status": "ambiguous",
            "alias_missing": None,
            "family_key": family_key,
            "row": None,
            "variants": variants,
            "ambiguous": ambiguous,
            "note": "ambiguous family rows",
        }
    if "single" in variants:
        row = variants["single"]
    elif "reasoning" in variants:
        row = variants["reasoning"]
    elif variants:
        effort_order = ("max", "xhigh", "high", "medium", "low", "minimal", "none")
        row = next((variants[e] for e in effort_order if e in variants), next(iter(variants.values())))
    else:
        return {
            "matched": False,
            "status": "unmatched",
            "alias_missing": None,
            "family_key": "",
            "row": None,
            "variants": {},
            "ambiguous": frozenset(),
            "note": "no matching family",
        }

    if base_status == "exact" and _DATE_SUFFIX_RE.search(str(row.get("slug") or "")) and idx._plain_slug(row) != family_key:
        base_status = "dated"
    return {
        "matched": True,
        "status": base_status,
        "alias_missing": None,
        "family_key": family_key,
        "row": row,
        "variants": variants,
        "ambiguous": ambiguous,
        "note": None,
    }


# ── 네트워크 수신 + 갱신 루프 (모델 호출 0) ──────────────────────────

def _default_http_get(url: str, *, timeout: float = HTTP_TIMEOUT) -> str | bytes:
    """표준 HTTP GET 으로 출처 데이터를 받는다(테스트에서는 conftest 가 봉인한다)."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json, text/csv;q=0.9, application/zip;q=0.8",
            "User-Agent": "nabla-profile-sources/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if raw.startswith(b"PK\x03\x04"):
        return raw
    return raw.decode("utf-8", errors="replace")


def _aa_api_key() -> str:
    aa_bench.load_env()
    return aa_bench.api_key()           # 키 이름(정본과 다른 이름)은 `aa_bench.KEY_NAMES` 한 곳이 정한다


def _default_fetch_url(source_id: str) -> Any:
    """표준 HTTP GET 으로 출처 데이터를 받는다(테스트에서는 conftest 가 봉인한다)."""
    if source_id == "aa":
        key = _aa_api_key()
        if not key:
            raise RuntimeError("AA_API_KEY not configured")
        # 실패는 이 요청에 실은 키와 지금 환경의 키를 걷은 `aa_bench.AAFetchError` 로 온다 — 아래 `refresh_source` 가 그 문장을 로그 · `_LAST_ERRORS` ·
        # 반환값에 싣는다(httpx 의 잘못된 chunk 머리 오류는 응답의 날 바이트를 문장에 담는다)
        return aa_bench.fetch_models_sync(key)
    meta = SOURCES.get(source_id)
    if not meta:
        raise ValueError(f"Unknown source id: {source_id!r}")
    env_override = os.environ.get(f"NABLA_{source_id.upper()}_URL", "").strip()
    target_url = env_override or meta["url"]
    return _default_http_get(target_url, timeout=HTTP_TIMEOUT)


def refresh_source(
    source_id: str,
    *,
    force: bool = False,
    fetcher: Callable[[str], Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """출처 한 곳을 동기 갱신한다. 실패하거나 응답이 못 믿을 모양이면 기존 캐시를 보존한다."""
    if source_id not in SOURCES:
        raise ValueError(f"Unknown source id: {source_id!r}")
    current = float(time.time() if now is None else now)
    status = source_status(source_id, now=current)
    if not force and status["state"] == "fresh":
        doc = load_cache(source_id) or {}
        return {**status, "models": doc.get("models") or [], "refreshed": False}

    fetch_fn = fetcher or _default_fetch_url
    try:
        raw_payload = fetch_fn(source_id)
        models = parse_payload(source_id, raw_payload)
        doc = write_cache(source_id, models, fetched_at=current)
        next_status = source_status(source_id, now=current)
        return {**next_status, "models": doc["models"], "refreshed": True}
    except Exception as exc:
        # 이 문장은 로그 · `_LAST_ERRORS`(→ `source_status` 의 `error`) · 반환값 세 곳으로 나간다 — 어느 받기 함수가 냈든 AA 키(두 이름의 지금 값)를 걷는다.
        # 기본 AA 받기는 보낸 키까지 이미 걷어 온다(`aa_bench.fetch_models_sync`)
        msg = aa_bench._scrub(f"{type(exc).__name__}: {exc}")
        _LAST_ERRORS[source_id] = msg
        _log.warning("profile_sources refresh failed for %s: %s", source_id, msg)
        fallback_doc = load_cache(source_id)
        next_status = source_status(source_id, now=current)
        return {
            **next_status,
            "error": msg,
            "models": (fallback_doc or {}).get("models") or [],
            "refreshed": False,
        }


def refresh_all(
    *,
    force: bool = False,
    include_models: bool = False,
    fetcher: Callable[[str], Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """등록된 외부 출처(`SOURCES`)와 선택적으로 로컬 모델 목록(`model_refresh`)을 갱신한다.

    어댑터(LLM) 호출은 0건이다.
    """
    results: dict[str, Any] = {}
    for sid in SOURCES:
        if sid == "aa" and fetcher is None and not _aa_api_key():
            # AA 키가 없는 환경에서는 불필요한 실패 기록을 남기지 않고 현재 캐시 상태만 유지
            results[sid] = source_status(sid, now=now)
            continue
        results[sid] = refresh_source(sid, force=force, fetcher=fetcher, now=now)

    model_results: dict[str, Any] = {}
    if include_models:
        try:
            from backend import model_refresh, roster
            for agent in roster.list_agents():
                aid = agent.get("id")
                if not aid or agent.get("enabled") is False:
                    continue
                try:
                    model_results[aid] = model_refresh.refresh_agent(aid)
                except Exception as exc:
                    model_results[aid] = {"agent_id": aid, "written": False, "error": str(exc)}
        except Exception as exc:
            _log.warning("model_refresh sweep failed: %s", exc)

    return {"sources": results, "models": model_results, **({"selection": _refresh_selection(force)} if fetcher is None else {})}


def _refresh_selection(force: bool) -> dict[str, Any] | None:
    """모델 · 강도 · 하네스를 고르는 눈금(D800)도 같은 하루 주기로 다시 잰다. 그 모듈이 없는 설치(공개판)에서는 하지 않고, 실패하면 앞의 눈금이 남는다."""
    from backend import optional_modules

    if not optional_modules.present("backend.selection.service"):
        return None
    from backend.selection import service

    try:
        return service.refresh(force=force)
    except Exception as exc:                    # noqa: BLE001
        _log.warning("selection refresh failed: %s: %s", type(exc).__name__, exc)
        return {"refreshed": False, "error": type(exc).__name__}


async def refresh_all_async(
    *,
    force: bool = False,
    include_models: bool = False,
    fetcher: Callable[[str], Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        refresh_all,
        force=force,
        include_models=include_models,
        fetcher=fetcher,
        now=now,
    )


async def auto_refresh_loop() -> None:
    """앱 수명주기 백그라운드 루프 — `refresh_sources_daily` 설정이 켜져 있을 때 하루 주기로 갱신한다."""
    enabled = True
    while True:
        try:
            forced = storage.sources_refresh_override()
            if forced is not None:
                enabled = forced
            else:
                choice = await asyncio.to_thread(storage.sources_refresh_choice)
                if choice is not None:
                    enabled = choice
            if enabled:
                await refresh_all_async(force=False, include_models=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _log.warning("profile_sources auto_refresh_loop error: %s", aa_bench._scrub(str(exc)))     # 이 루프가 AA 받기를 감싼다 — 키는 싣지 않는다
        await asyncio.sleep(DESIGN_MAX_AGE)
