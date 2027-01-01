"""실행 원장에서 에이전트별 계량 범위를 읽는다. 원본 run 파일은 변경하지 않는다."""
from __future__ import annotations

import math
import os
import threading
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from backend.optional_modules import lazy
from backend import agent_ids, run_notes, storage

_db = lazy("backend.db")

# run 기록의 `platform_agent` → 사용량을 붙일 설계 어시스턴트. 옛 Nabla 어시스턴트는 Del 로 합쳐졌다(D136) — 기록은 그대로 두고
# 셀 때만 Del 로 모은다. 꼬리표 · 옛 이름은 코어 이름표(`agent_ids`)의 표다 - 꼬리표를 이름순으로 넣어 표의 순서도 늘 같다.
_ASSISTANT_OF = {tag: agent_ids.LEGACY_NAMES.get(tag, tag) for tag in sorted(agent_ids.ASSISTANT_TAGS)}

# 전체 이력을 순서대로 훑는 Usage 조회에서 보통 크기의 원장은 다음 조회에도 캐시에 남긴다.
_CACHE_MAX = 16_384
_cache: dict[str, tuple[int, int, dict]] = {}
_cache_lock = threading.Lock()


def number(value: Any) -> int | float | None:
    """없음·불리언·음수·NaN은 실제 0과 구분한다."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(value) and value >= 0:
            return value
    return None


def empty() -> dict:
    return {"calls": 0, "measured_calls": 0, "estimated_calls": 0, "unknown_calls": 0,
            "requests": 0, "tokens_cached": 0, "text_estimated_calls": 0,
            "measured_tokens": 0, "estimated_tokens": 0, "tokens_total": None,
            "tokens_in": None, "tokens_out": None, "cost_usd": None, "seconds": 0.0}


def _add(target: dict, entry: dict) -> None:
    target["calls"] += 1
    target["seconds"] += number(entry.get("seconds")) or 0
    cost = number(entry.get("cost_usd"))
    if cost is not None:
        target["cost_usd"] = (target["cost_usd"] or 0) + cost
    tokens = entry.get("tokens")
    tokens = tokens if isinstance(tokens, dict) else {}
    target["requests"] += number(tokens.get("requests")) or 0
    target["tokens_cached"] += number(tokens.get("cached")) or 0
    inp, out = number(tokens.get("input")), number(tokens.get("output"))
    total = number(tokens.get("total"))
    if total is None and inp is not None and out is not None:
        total = inp + out
    if total is None:
        target["unknown_calls"] += 1
        return
    kind = "estimated" if entry.get("tokens_estimated") else "measured"
    target[kind + "_calls"] += 1
    target[kind + "_tokens"] += total
    if entry.get("token_source") == "visible_text_estimate":
        target["text_estimated_calls"] += 1
    target["tokens_total"] = (target["tokens_total"] or 0) + total
    for key, value in (("tokens_in", inp), ("tokens_out", out)):
        if value is not None:
            target[key] = (target[key] or 0) + value


def _compress(doc: dict) -> dict:
    """API로 노출해도 되는 계량 필드만 캐시한다. 프롬프트·답·인증정보 제외.

    `submodel` 과 `ts`(run 의 `timestamp` 원문 - 로컬 naive)는 호출마다 단가를 다시 세는 `usage_api_cost` 가 읽는다.
    """
    fields = ("agent_id", "model", "submodel", "tokens", "tokens_estimated", "cost_usd", "seconds", "status", "effort")
    entries = []
    for row in storage.usage_records(doc):
        if not isinstance(row, dict) or row.get("model") == "human":
            continue
        entry = {k: row[k] for k in fields if k in row}
        tokens = entry.get("tokens")
        tokens = tokens if isinstance(tokens, dict) else {}
        if not any(number(tokens.get(key)) is not None for key in ("input", "output", "total")):
            visible = row.get("visible_text_tokens")
            prompt, answer = row.get("prompt_composed"), row.get("output_raw")
            if isinstance(visible, dict) and number(visible.get("total")) is not None:
                entry.update(tokens=dict(visible), tokens_estimated=True, token_source="visible_text_estimate")
            elif isinstance(prompt, str) and prompt and isinstance(answer, str) and answer:
                # 표시된 텍스트의 UTF-8 바이트/4 근사다. 숨은 추론·도구·CLI 컨텍스트는 알 수 없다.
                inp, out = math.ceil(len(prompt.encode("utf-8")) / 4), math.ceil(len(answer.encode("utf-8")) / 4)
                entry.update(tokens={"input": inp, "output": out, "total": inp + out},
                             tokens_estimated=True, token_source="visible_text_estimate")
        entries.append(entry)
    # 팀 · 작업 폴더는 Usage 화면의 Team · Project 갈래가 읽는다(D671 - `usage_summary`). 색인(`db._run_row`)과 같은 칸에서 같은 규칙으로 꺼낸다
    meta = (doc.get("structure") or {}).get("meta") if isinstance(doc.get("structure"), dict) else None
    meta = meta if isinstance(meta, dict) else {}
    ws = doc.get("workspace")
    ws_path = ws.get("path") if isinstance(ws, dict) else ws
    return {"date": str(doc.get("timestamp") or "")[:10], "ts": str(doc.get("timestamp") or ""),
            "mock": bool(doc.get("mock_run")),
            "platform_agent": doc.get("platform_agent"), "entries": entries,
            "team_id": str(meta.get("id"))[:120] if meta.get("id") else None,
            "team_name": meta.get("name") if isinstance(meta.get("name"), str) else None,
            "workspace": str(ws_path) if isinstance(ws_path, str) and ws_path else None}


def record(path: str | Path, st: os.stat_result | None = None) -> dict | None:
    """run.json 하나의 압축 기록 - 파일이 안 바뀌었으면 캐시를 쓴다. 못 읽으면 None. `st` 는 훑으며 잰 것(`_run_files`)이고 없으면 여기서 잰다."""
    key = str(path)
    with _cache_lock:
        hit = _cache.get(key)
    try:
        st = st or os.stat(key)
        found = _kept(key, st)
        if found is not None:
            return found
        with run_notes.turn:
            found = _kept(key, st)
            if found is None:
                found = _compress(run_notes.parse(key, st, mine=_take))
                _keep(key, st, found)
            return found
    except (OSError, ValueError, TypeError, AttributeError):   # 한 파일이 집계 전체를 죽이지 않게(S-12)
        with _cache_lock:
            if _cache.get(key) is hit:
                _cache.pop(key, None)
        return None


def _kept(key: str, st: os.stat_result) -> dict | None:
    with _cache_lock:
        hit = _cache.get(key)
        if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
            return None
        _cache[key] = _cache.pop(key)
        return hit[2]


def _keep(key: str, st: os.stat_result, rec: dict) -> None:
    with _cache_lock:
        _cache.pop(key, None)
        _cache[key] = (st.st_mtime_ns, st.st_size, rec)
        while len(_cache) > _CACHE_MAX:
            del _cache[next(iter(_cache))]


@run_notes.also
def _take(key: str, st: os.stat_result, doc: dict) -> None:
    _keep(key, st, _compress(doc))


def _before_window(key: str, st: os.stat_result, start: str) -> bool:
    # 폴더 날짜는 실행 시작일이다. 자정을 지나 끝났거나 재개한 run은 완료 기록을 읽는다.
    folder = os.path.basename(os.path.dirname(os.path.dirname(key)))
    try:
        day = date.fromisoformat(folder)
        if day.isoformat() != folder or folder >= start:
            return False
        modified = datetime.fromtimestamp(st.st_mtime).date().isoformat()
        return modified < start
    except (OSError, OverflowError, ValueError):
        return False


def _run_files(*, start: str | None = None) -> Iterator[tuple[str, os.stat_result]]:
    """읽을 run.json 과 그 stat. 미리보기는 원본 실행 기록을 읽기만 한다. 같은 실행이면 작업 브랜치 기록이 우선이다."""
    seen: set[str] = set()
    with _cache_lock:
        unseen = dict(_cache)
    paths = [storage.runs_dir()]
    history_root = os.environ.get("NABLA_USAGE_HISTORY_ROOT")
    if history_root:
        history = Path(history_root).expanduser().resolve() / "runs"
        if history != paths[0].resolve():
            paths.append(history)
    for root in paths:
        for key, st in storage.iter_run_stats(root):
            unseen.pop(key, None)
            ident = storage._run_id_of(key)
            if ident not in seen:
                seen.add(ident)
                if start is None or not _before_window(key, st, start):
                    yield key, st
    with _cache_lock:
        for key, entry in unseen.items():
            if _cache.get(key) is entry:
                del _cache[key]


def _owners(agents: list[dict]) -> dict[str, list[str]]:
    owners: dict[str, list[str]] = {}
    for agent in agents:
        model = (agent.get("engine") or {}).get("model_id")
        if model:
            owners.setdefault(model, []).append(agent["id"])
    return owners


def _merge(target: dict, g: dict) -> None:
    """그룹 합계를 슬롯에 더한다 — `_add` 를 행 대신 (date, model, agent) 묶음에 적용한 것(D114)."""
    for k in ("calls", "measured_calls", "estimated_calls", "unknown_calls", "requests",
              "tokens_cached", "text_estimated_calls", "measured_tokens", "estimated_tokens"):
        target[k] += g[k]
    for k in ("tokens_total", "tokens_in", "tokens_out", "cost_usd"):
        if g[k] is not None:
            target[k] = (target[k] or 0) + g[k]
    target["seconds"] += g["seconds"]


def _aggregate_groups(agents: list[dict], groups: list[dict]) -> dict:
    """DB 모드(D114) — `db.ledger_groups()` 의 묶음에 파일 모드와 같은 귀속 규칙을 적용한다.
    소유자 추론·하네스 행·오늘·14일 창의 규칙은 아래 파일 모드와 글자까지 같아야 한다."""
    owners = _owners(agents)
    by_agent, by_model = {}, {}
    today = date.today().isoformat()
    cutoff = (date.today() - timedelta(days=13)).isoformat()
    days: dict = {}
    for g in groups:
        model = g.get("model") or "?"
        owner = g.get("agent_id")
        candidates = owners.get(model, [])
        if not owner and len(candidates) == 1:
            owner = candidates[0]
        targets = [(by_model, model), (by_agent, owner)]
        platform = _ASSISTANT_OF.get(g.get("platform_agent"))
        if platform and platform != owner:
            targets.append((by_agent, platform))
        for mapping, ident in targets:
            if not ident:
                continue
            slot = mapping.setdefault(ident, {"today": empty(), "total": empty()})
            _merge(slot["total"], g)
            if g["date"] == today:
                _merge(slot["today"], g)
        if g["date"] >= cutoff:
            slot = days.setdefault(g["date"], {}).setdefault(model, empty())
            _merge(slot, g)
    return {"by_agent": by_agent, "by_model": by_model,
            "days": [{"date": day, "models": days[day]} for day in sorted(days)]}


def aggregate(agents: list[dict]) -> dict:
    """agent_id 없는 옛 실행은 모델이 유일한 에이전트만 추론하고, 중복 귀속하지 않는다.

    DB 모드(D114)는 `run_calls` 의 GROUP BY 를 읽는다. 미리보기가 `NABLA_USAGE_HISTORY_ROOT` 로
    다른 저장소의 기록을 읽을 때는 표에 그 기록이 없으므로 파일 모드로 남긴다.
    """
    if _db.available() and not os.environ.get("NABLA_USAGE_HISTORY_ROOT"):
        try:
            return _aggregate_groups(agents, _db.ledger_groups())
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    owners = _owners(agents)
    by_agent, by_model = {}, {}
    today = date.today().isoformat()
    cutoff = (date.today() - timedelta(days=13)).isoformat()
    days = {}
    for path, st in _run_files():
        rec = record(path, st)
        if rec is None:
            continue
        if rec["mock"]:
            continue  # mock 토큰을 실제 계정 사용량·모델 속도에 섞지 않는다
        for entry in rec["entries"]:
            model = entry.get("model") or "?"
            owner = entry.get("agent_id")
            candidates = owners.get(model, [])
            if not owner and len(candidates) == 1:
                owner = candidates[0]
            targets = [(by_model, model), (by_agent, owner)]
            platform = _ASSISTANT_OF.get(rec.get("platform_agent"))
            if platform and platform != owner:
                targets.append((by_agent, platform))
            for mapping, ident in targets:
                if not ident:
                    continue
                slot = mapping.setdefault(ident, {"today": empty(), "total": empty()})
                _add(slot["total"], entry)
                if rec["date"] == today:
                    _add(slot["today"], entry)
            if rec["date"] >= cutoff:
                slot = days.setdefault(rec["date"], {}).setdefault(model, empty())
                _add(slot, entry)
    return {"by_agent": by_agent, "by_model": by_model,
            "days": [{"date": day, "models": days[day]} for day in sorted(days)]}
