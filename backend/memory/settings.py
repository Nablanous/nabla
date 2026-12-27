"""기억의 고급 계층 설정 — `config/memory-settings.json`(D544, PRD §9.3). 임베딩 제공자는 따로다(`embeddings.py` · `config/memory-embeddings.json`).

`confirmed_only`(#357 의 설치 스위치)는 없앴다(D616 — 2026-11-03 결정 원문 "'확정된 메모리만' 옵션은 만들지 않는다"). 세션 꾸러미는 늘 확정과 후보를 함께
싣고 줄마다 상태 · 출처가 붙는다(D157 개정 · multiplayer PRD §8.5). 옛 파일에 남은 그 칸은 읽을 때 버리고(`_clean` 은 아는 칸만 옮긴다) 다음 저장에서 파일에서도
빠진다. 옛 화면 · 스크립트의 끄는 저장(`false`)은 받아 아무것도 바꾸지 않고, 켜는 저장은 까닭을 말하며 거절한다. 확정 상태와 사람의 확정(`store.set_status`)은 그대로다.

`temporal`(사건 날짜 · 과거 시점 질의)과 `core`(에이전트가 고치는 작업 문맥)는 기본 켜짐이다. 설정 파일이나 API 에서 명시적으로 끌 수 있고, 끄는 것은 데이터를
지우지 않는다. 이미 저장한 효력 종료는 꺼져 있어도 지켜진다(PRD §4).

`capture`(run 끝 에피소드 자동 저장, D717 - `backend/memory/capture.py`)는 기본 켜짐이다. 끄면 다음 run 부터 저장하지 않고, 이미 저장한 에피소드는 그대로다.

`curator`(에피소드 정제, D718 - `backend/memory/curator.py`)는 기본 꺼짐이고 정제할 에이전트(`curator_agent`)도 기본은 없다 — 사람이 로스터 에이전트를 고르고
켠 때만 돈다. 에이전트 없이 켜는 저장은 거절한다. 에이전트를 비우는 저장(`null`)은 Curator 도 끈다(고른 에이전트 없이 켜진 채 남지 않게).

`notes_folder`(노트 폴더, D773 - `backend/memory/notes.py`)는 기본이 없음(`null`)이다. 저장할 때 그 폴더를 잰다.

`extraction` 은 기본 꺼짐이며 작업자가 생길 때까지 켜는 저장을 거절한다(`AVAILABLE`). 설정은 사람만 쓴다(라우트의 `require_human`). 파일이 없거나 깨졌으면 기본값을 쓴다.
쓸 때마다 `generation` 이 오르고, 작업은 그 판으로 지은 결과를 낡은 판에서 내지 않는다.

예산은 주인 계정의 하루 · 작업 상한이다(U8 — $1/일 · $0.01/작업). 가격은 사람이 적은 것만 믿는다 — 모델 이름으로 짐작하지 않는다. 키 · 자격은 여기 없다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, storage

_log = logging.getLogger("nabla.memory")

FILE = "memory-settings.json"
SCHEMA = 2
TIERS = ("temporal", "core", "capture", "curator", "extraction")
#: 지금 판에서 켤 수 있는 계층 — 그 계층의 코드가 들어오면 여기에 더한다
AVAILABLE = ("temporal", "core", "capture", "curator")
#: 정제할 로스터 에이전트의 id 꼴(`registry/roster/<id>.json`) — 있는지는 정제할 때 시작 문이 잰다(없으면 404 로 그 줄이 `refused`)
CURATOR_AGENT = "curator_agent"
NOTES_FOLDER = "notes_folder"
_AGENT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
#: 없앤 칸(D616) — 저장에서 `false` 만 받아 버린다
REMOVED = "confirmed_only"
DEFAULT_DAILY_USD = 1.0
DEFAULT_JOB_USD = 0.01
MAX_USD = 10_000.0
_lock = threading.Lock()


def _path() -> Path:
    return storage.root() / "config" / FILE


def defaults() -> dict[str, Any]:
    return {"schema": SCHEMA, "generation": 0, "temporal": True, "core": True, "capture": True, "curator": False, "extraction": False,
            CURATOR_AGENT: None, NOTES_FOLDER: None, "budget": {"daily_usd": DEFAULT_DAILY_USD, "job_usd": DEFAULT_JOB_USD}, "prices": {}}


def _agent(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _AGENT_ID.fullmatch(value):
        raise ValueError("curator_agent must be a roster agent id (lowercase letters, digits, - and _) or null")
    return value


def _number(value: Any, what: str, *, low: float = 0.0, high: float = MAX_USD) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= float(value) <= high:
        raise ValueError(f"{what} must be a number from {low:g} to {high:g}")
    return float(value)


def _when(value: Any, what: str) -> str:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{what} must be an ISO 8601 date or time") from None
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _price(raw: Any) -> dict[str, Any]:
    """사람이 적은 가격 하나 — 단가 · 출처 · 확인 날짜 · 유효기간이 다 있어야 한다(PRD §9.3). 없는 칸을 채워 주지 않는다."""
    if not isinstance(raw, dict) or set(raw) != {"input_usd_per_mtok", "source_url", "checked_at", "expires_at"}:
        raise ValueError("A price holds input_usd_per_mtok, source_url, checked_at and expires_at")
    url = raw["source_url"]
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 500:
        raise ValueError("source_url must be an https address")
    return {"input_usd_per_mtok": _number(raw["input_usd_per_mtok"], "input_usd_per_mtok"), "source_url": url,
            "checked_at": _when(raw["checked_at"], "checked_at"), "expires_at": _when(raw["expires_at"], "expires_at")}


def _clean(doc: Any) -> dict[str, Any]:
    """지원하는 계층의 불리언을 보존하고, 빠진 칸과 잘못된 값에는 기본값을 쓴다.

    schema 1 파일은 옛 기본 꺼짐 시대에 `save()` 가 손대지 않은 계층까지 `false` 로 직렬화했으므로
    Settings 토글이 빠진 뒤 설치가 꺼진 채 갇히지 않게 `AVAILABLE` 계층을 기본 켜짐으로 올린다.
    schema 2 이후(또는 스키마가 없는 명시 파일)의 `false` 는 그대로 보존한다.
    """
    out = defaults()
    if not isinstance(doc, dict):
        return out
    if isinstance(doc.get("generation"), int) and not isinstance(doc.get("generation"), bool) and doc["generation"] >= 0:
        out["generation"] = doc["generation"]
    legacy_schema_1 = doc.get("schema") == 1 and not isinstance(doc.get("schema"), bool)
    for tier in AVAILABLE:
        if tier not in doc:
            continue
        value = doc.get(tier)
        if isinstance(value, bool):
            if legacy_schema_1 and value is False:
                continue
            out[tier] = value
        else:
            _log.warning("memory: ignoring non-boolean %s setting (%s); using default %s", tier, type(value).__name__, out[tier])
    try:
        out[CURATOR_AGENT] = _agent(doc.get(CURATOR_AGENT))
    except ValueError:
        _log.warning("memory: ignoring an invalid %s setting", CURATOR_AGENT)
    if out[CURATOR_AGENT] is None:
        out["curator"] = False          # 고른 에이전트 없이 켜진 Curator 는 없다(손으로 고친 파일도)
    folder = doc.get(NOTES_FOLDER)
    out[NOTES_FOLDER] = folder if isinstance(folder, str) and folder.strip() else None
    budget = doc.get("budget")
    if isinstance(budget, dict):
        for key in ("daily_usd", "job_usd"):
            try:
                out["budget"][key] = _number(budget.get(key), key)
            except ValueError:
                pass
    prices = doc.get("prices")
    if isinstance(prices, dict):
        for key, raw in prices.items():
            try:
                out["prices"][str(key)] = _price(raw)
            except ValueError:
                continue
    return out


def load() -> dict[str, Any]:
    try:
        return _clean(json.loads(_path().read_text(encoding="utf-8")))
    except FileNotFoundError:
        return defaults()
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        _log.warning("memory: %s could not be read (%s); using the defaults", FILE, type(exc).__name__)
        return defaults()


def enabled(tier: str) -> bool:
    return load().get(tier) is True


def curator_agent() -> Optional[str]:
    """켜진 Curator 의 에이전트 — 꺼졌거나 고르지 않았으면 None(D718)."""
    doc = load()
    return doc[CURATOR_AGENT] if doc.get("curator") is True else None


def save(patch: Any) -> dict[str, Any]:
    """사람의 설정 저장 — 준 칸만 바꾸고 나머지는 그대로다(병합). 켤 수 없는 계층을 켜는 저장은 거절한다."""
    if not isinstance(patch, dict):
        raise ValueError("JSON object expected")
    if REMOVED in patch and patch[REMOVED] is not False:
        raise ValueError("Confirmed memories only is no longer a setting. Sessions get confirmed and unconfirmed memories, each marked with its status")
    extra = set(patch) - {*TIERS, REMOVED, CURATOR_AGENT, NOTES_FOLDER, "budget", "prices"}
    if extra:
        raise ValueError("Memory settings hold temporal, core, capture, curator, curator_agent, notes_folder, extraction, budget and prices")
    folder = patch.get(NOTES_FOLDER)
    if folder is not None:
        from backend.memory import notes

        folder = notes.check_folder(folder)
    with _lock:
        doc = load()
        if CURATOR_AGENT in patch:
            doc[CURATOR_AGENT] = _agent(patch[CURATOR_AGENT])
            if doc[CURATOR_AGENT] is None:
                doc["curator"] = False
        if NOTES_FOLDER in patch:
            doc[NOTES_FOLDER] = folder
        for tier in TIERS:
            if tier not in patch:
                continue
            if not isinstance(patch[tier], bool):
                raise ValueError(f"{tier} must be true or false")
            if patch[tier] and tier not in AVAILABLE:
                raise ValueError(f"{tier} is not available in this version")
            if tier == "curator" and patch[tier] and doc[CURATOR_AGENT] is None:
                raise ValueError("Choose the curator agent first (curator_agent). Nabla does not pick one for you")
            doc[tier] = patch[tier]
        if "budget" in patch:
            budget = patch["budget"]
            if not isinstance(budget, dict) or set(budget) - {"daily_usd", "job_usd"}:
                raise ValueError("budget holds daily_usd and job_usd")
            for key, value in budget.items():
                doc["budget"][key] = _number(value, key)
        if "prices" in patch:
            if not isinstance(patch["prices"], dict):
                raise ValueError("prices must map a provider fingerprint to a price")
            doc["prices"] = {**doc["prices"], **{str(k): _price(v) for k, v in patch["prices"].items() if v is not None}}
            for key, value in patch["prices"].items():
                if value is None:
                    doc["prices"].pop(str(key), None)
        doc["generation"] = int(doc["generation"]) + 1
        atomic_io.write_text(_path(), json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return doc


def price_for(fingerprint: Optional[str], *, now: datetime) -> Optional[dict[str, Any]]:
    """그 제공자 지문의 가격 — 없거나 유효기간이 지났으면 None(그 작업은 보류된다. 모델 이름으로 짐작하지 않는다)."""
    price = load()["prices"].get(fingerprint or "")
    if price is None:
        return None
    expires = datetime.fromisoformat(price["expires_at"].replace("Z", "+00:00"))
    return price if now < expires else None
