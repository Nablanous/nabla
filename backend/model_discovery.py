"""CLI 동적 모델 발견 — codex/claude 에서 실제 선택 가능한 모델을 registry 에 런타임 병합(D31).

registry/models.json 은 선언적 베이스라인(폴백)이다. 이 모듈은 파일을 절대 다시 쓰지 않고
enrich_models() 초크포인트에서 **런타임 additive 병합**만 한다:
  - codex  = ~/.codex/models_cache.json (+ 격리홈 codex*/models_cache.json 중 fetched_at 최신)
  - claude = Anthropic GET /v1/models (OAuth 토큰, ~/.claude/.credentials.json)
  - grok   = ~/.grok/models_cache.json (+ 격리홈 grok-home*/models_cache.json 중 fetched_at 최신)에, 로그인 프로브가 받은 `grok models` 의
             글(`note_grok_models`)을 더한 것. 2.x(Grok Build)는 캐시 파일을 쓰지 않아 그 글이 유일한 원천이다(2.0.25, 2026-12-25 실측, D862).
             플랜이 내는 모델만 들인다 - 같은 목록에 섞여 오는 다른 회사의 모델은 첫 요청부터 선불 크레딧으로 나간다.

병합 규칙:
  - submodels 는 registry 순서 유지(픽커 기본 선택 보존) + 발견됐지만 registry 에 없는 것만
    뒤에 append. registry 항목은 발견 목록에 없어도 유지(additive — 삭제 없음).
  - submodel_labels(신규 계산 필드) = 발견분의 {slug: display_name}.
  - submodel_efforts = 발견분과 entry 수준 efforts 의 **합집합** 위에 registry 명시
    오버라이드가 이긴다. 합집합인 이유: 발견은 절대 registry 가 선언한 능력을 빼앗지
    않는다(additive) — 예: codex 캐시에 'none' 레벨이 없지만 registry efforts 의 'none'
    은 실측(2026-07-16 codex exec -c model_reasoning_effort=none 정상)으로 유효하다.
    claude 날짜접미사 id(base-YYYYMMDD)는 base 키의 registry 오버라이드를 복사받는다.
  - 발견 실패(캐시 없음/네트워크/401 등) → 해당 entry 는 registry 그대로(폴백).
    어떤 예외도 이 모듈 밖으로 새지 않는다.

효과 지점: storage.list_models() → enrich_models() 가 GET /api/registry/models(웹 픽커),
POST /api/runs 의 effort 게이트, CLI 픽커를 전부 관통한다. 가용성을 재지 않고 행만 읽는 쪽(`roster.model_rows` - Chat ·
맡기기 · 계정 옮기기 · 에이전트 시험)은 `with_new_models` 로 같은 이름을 안다. 화면이 고르게 해 준 모델을 Chat 이 거절하지 않게.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from backend.executor.adapters.isolation import cli_home_root
from backend.usage_sources import open_signed_in

# 캐시 TTL — codex 는 로컬 파일 읽기라 짧게, claude 는 네트워크라 성공 시 길게.
# 실패(None)는 짧은 negative TTL 로 캐시해 오프라인에서 요청(60s 웹 폴링)마다 안 막히게.
_TTL_CODEX = 30.0
_TTL_CLAUDE_OK = 21600.0    # 6시간
_TTL_CLAUDE_FAIL = 600.0    # 10분
_REREAD = 0.05              # 쓰는 중이던 목록 파일을 다시 읽기까지
_MAX_CACHE_BYTES = 8 * 1024 * 1024  # codex 캐시 파일당 크기 상한 — 비정상 파일 방어

_CLAUDE_MODELS_URL = "https://api.anthropic.com/v1/models?limit=100"
_DATE_SUFFIX = re.compile(r"-\d{8}$")  # claude 날짜접미사 id (…-20251001)

# codex 캐시에 섞여 있는 **내부 별칭** — 사용자 선택용 모델이 아니다. visibility 한 필드에만
# 의존하면 벤더가 값을 바꾸는 순간 픽커로 샌다(실측: codex-auto-review 가 visibility=list ·
# display_name='GPT-5.6-Terra' 로 바뀌어 'GPT-5.6-Terra' 항목이 두 개 뜬다).
_CODEX_INTERNAL = {"codex-auto-review"}

# {"codex": (monotonic, 결과|None), "claude": (monotonic, 결과|None)}
_cache: dict[str, tuple[float, Optional[dict[str, Any]]]] = {}
_claude_thread: Optional[threading.Thread] = None  # 백그라운드 갱신 중복 방지

# effort 표준 정렬은 모델 카탈로그의 강도 어휘(`registry/model-catalog.json` 의 `efforts`, 낮은 것부터)다 — 합집합 병합 시 이 순서로
# 정돈한다(모르는 값은 뒤에 원래 순서로).


# ── codex: 로컬 모델 캐시 파일 ─────────────────────────────────────
def _codex_cache_paths() -> list[Path]:
    """codex 모델 캐시 후보 — 실홈 + Nabla 격리홈(codex*). 테스트 monkeypatch 지점."""
    return [Path.home() / ".codex" / "models_cache.json"] + sorted(
        cli_home_root().glob("codex*/models_cache.json"))


def _fetched_at(raw: dict[str, Any], path: Path) -> float:
    """fetched_at(ISO) → epoch 초. 파싱 실패 시 파일 mtime 폴백."""
    s = raw.get("fetched_at")
    if isinstance(s, str):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_cache(p: Path) -> Any:
    """목록 파일 하나. CLI 가 고쳐 쓰는 순간에는 반만 읽히므로 잠깐 뒤에 한 번 더 읽는다 - 새 모델로 도는 에이전트가 그동안 "없는 모델" 이 되지 않게."""
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        time.sleep(_REREAD)
        return json.loads(p.read_text(encoding="utf-8"))


def _codex_result(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
    """캐시 JSON → 발견 결과. visibility=='hide' 제외(키 없으면 포함), priority 오름차순."""
    models = [m for m in (raw.get("models") or []) if isinstance(m, dict)
              and isinstance(m.get("slug"), str) and m.get("visibility") != "hide"
              and m["slug"] not in _CODEX_INTERNAL]
    if not models:
        return None

    def _prio(m: dict[str, Any]) -> float:
        p = m.get("priority")
        return float(p) if isinstance(p, (int, float)) else float("inf")

    subs: list[str] = []
    labels: dict[str, str] = {}
    efforts: dict[str, list[str]] = {}
    # 끝나는 모델의 뒤를 잇는 것은 Codex 가 스스로 적는다(`upgrade.model`). 끝나는 모델은 고르는 목록에서는 숨어 있다
    newer = {m["slug"]: m["upgrade"]["model"] for m in raw["models"]
             if isinstance(m, dict) and isinstance(m.get("slug"), str) and isinstance(m.get("upgrade"), dict) and isinstance(m["upgrade"].get("model"), str)}
    for m in sorted(models, key=_prio):
        slug = m["slug"]
        if slug in subs:  # 두 캐시가 아니라 한 파일 안 중복 방어
            continue
        subs.append(slug)
        dn = m.get("display_name")
        if isinstance(dn, str) and dn:
            labels[slug] = dn
        lv = [l["effort"] for l in (m.get("supported_reasoning_levels") or [])
              if isinstance(l, dict) and isinstance(l.get("effort"), str)]
        if lv:
            efforts[slug] = lv
    return {"submodels": subs, "labels": labels, "efforts": efforts, "newer": newer}


def discover_codex() -> Optional[dict[str, Any]]:
    """codex CLI 실선택 가능 모델 — {"submodels","labels","efforts"} 또는 None(폴백).

    후보 캐시 파일들 중 fetched_at 최신 하나를 채택한다(격리홈 쪽이 더 새로울 수 있음).
    """
    now = time.monotonic()
    hit = _cache.get("codex")
    if hit and now - hit[0] < _TTL_CODEX:
        return hit[1]
    val: Optional[dict[str, Any]] = None
    try:
        best: Optional[tuple[float, dict[str, Any]]] = None
        for p in _codex_cache_paths():
            try:
                if not p.is_file() or p.stat().st_size > _MAX_CACHE_BYTES:
                    continue
                raw = _read_cache(p)
                if not isinstance(raw, dict):
                    continue
                ts = _fetched_at(raw, p)
                if best is None or ts > best[0]:
                    best = (ts, raw)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError):
                continue  # 깨진 파일은 스킵 — 다른 후보가 살릴 수 있다
        if best is not None:
            val = _codex_result(best[1])
    except Exception:  # 어떤 예외도 밖으로 안 샌다 — 폴백(None)
        val = None
    _cache["codex"] = (now, val)
    return val


# ── grok: 로컬 모델 캐시 파일(codex 와 동일 원리) + `grok models` 의 글 ──
#: 로그인 프로브가 마지막으로 받은 이름들. 새 명령을 띄우지 않는다 - 프로브가 이미 5분마다 같은 명령을 부른다
_grok_said: list[str] = []
_GROK_LINE = re.compile(r"^\s*[*-]\s+([A-Za-z0-9][\w.:/-]{0,79})(?:\s+\(default\))?\s*$")


def note_grok_models(stdout: str) -> None:
    """로그인된 `grok models` 의 출력에서 모델 이름을 적어 둔다 - `Available models:` 아래의 `  * 이름 (default)` · `  - 이름` 줄(1.0.116 · 2.0.25 가 같다).
    2.x 는 이 글 말고 읽을 목록을 남기지 않는다. `default` 는 모델 이름이 아니라 "정하지 않음" 이라 뺀다."""
    from backend import model_catalog

    global _grok_said
    names: list[str] = []
    for line in stdout.splitlines():
        m = _GROK_LINE.match(line)
        name = m.group(1) if m else ""
        if name and name not in names and model_catalog.grok_plan_model(name) and name.lower() not in ("default", "auto"):
            names.append(name)
    if names != _grok_said:
        _grok_said = names
        _cache.pop("grok", None)


def _grok_cache_paths() -> list[Path]:
    """grok 모델 캐시 후보 — 실홈 + Nabla 격리홈(grok-home*). 테스트 monkeypatch 지점."""
    return [Path.home() / ".grok" / "models_cache.json"] + sorted(
        cli_home_root().glob("grok-home*/models_cache.json"))


def _grok_result(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
    """캐시 JSON({models:{slug:{info:{...}}}}) → 발견 결과. hidden 과 플랜 밖의 모델(`model_catalog.grok_plan_model`) 제외, dict 삽입 순서 유지."""
    from backend import model_catalog

    models = raw.get("models")
    if not isinstance(models, dict):
        return None
    subs: list[str] = []
    labels: dict[str, str] = {}
    efforts: dict[str, list[str]] = {}
    # 옛 계정의 캐시는 지금 계정의 권한을 말해 주지 않는다. 이 이름들은 `grok models` 응답에서만 더한다.
    gated = {c["model"] for c in model_catalog.load().combos if c["harness"] == "grok" and c.get("discovery_only")}
    for slug, entry in models.items():
        if slug in gated:
            continue
        if not isinstance(slug, str) or not isinstance(entry, dict) or slug in subs or not model_catalog.grok_plan_model(slug):
            continue
        info = entry.get("info") if isinstance(entry.get("info"), dict) else {}
        if info.get("hidden") is True:
            continue
        subs.append(slug)
        name = info.get("name")
        if isinstance(name, str) and name:
            labels[slug] = name
        lv = [e["value"] for e in (info.get("reasoning_efforts") or [])
              if isinstance(e, dict) and isinstance(e.get("value"), str)]
        if lv:
            efforts[slug] = lv
    return {"submodels": subs, "labels": labels, "efforts": efforts} if subs else None


def discover_grok() -> Optional[dict[str, Any]]:
    """grok CLI 실선택 가능 모델 — {"submodels","labels","efforts"} 또는 None(폴백).

    codex 와 동일하게 후보 캐시 중 fetched_at 최신 하나를 채택하고(격리홈 쪽이 더 새로울 수 있음), CLI 가 말한 이름(`note_grok_models`)을 뒤에 더한다.
    """
    now = time.monotonic()
    hit = _cache.get("grok")
    if hit and now - hit[0] < _TTL_CODEX:
        return hit[1]
    val: Optional[dict[str, Any]] = None
    try:
        best: Optional[tuple[float, dict[str, Any]]] = None
        for p in _grok_cache_paths():
            try:
                if not p.is_file() or p.stat().st_size > _MAX_CACHE_BYTES:
                    continue
                raw = _read_cache(p)
                if not isinstance(raw, dict):
                    continue
                ts = _fetched_at(raw, p)
                if best is None or ts > best[0]:
                    best = (ts, raw)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError):
                continue
        if best is not None:
            val = _grok_result(best[1])
        if _grok_said:
            known = val or {"submodels": [], "labels": {}, "efforts": {}}
            val = {**known, "submodels": [*known["submodels"], *(n for n in _grok_said if n not in known["submodels"])]}
    except Exception:  # 어떤 예외도 밖으로 안 샌다 — 폴백(None)
        val = None
    _cache["grok"] = (now, val)
    return val


# ── claude: Anthropic /v1/models ────────────────────────────────────
def _fetch_claude_models() -> list[dict[str, Any]]:
    """Anthropic GET /v1/models 호출 — 테스트 monkeypatch 지점. 실패는 예외로 알린다.

    ⚠️ 토큰 값은 로그·예외 메시지 어디에도 싣지 않는다(usage.py 와 동일 규율).
    """
    creds_p = Path.home() / ".claude" / ".credentials.json"
    oauth = (json.loads(creds_p.read_text(encoding="utf-8")) or {}).get("claudeAiOauth") or {}
    token = oauth.get("accessToken")
    if not token:
        raise ValueError("Claude OAuth 토큰 없음")  # 존재 여부만 — 값은 싣지 않음
    req = urllib.request.Request(
        _CLAUDE_MODELS_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "anthropic-version": "2023-06-01",
        },
    )
    with open_signed_in(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [m for m in (data.get("data") or []) if isinstance(m, dict)]


def _claude_result(models: Any) -> Optional[dict[str, Any]]:
    """API 의 목록 → 발견 결과. efforts 는 API 가 안 준다 — registry efforts/submodel_efforts 가 그대로 적용된다."""
    subs: list[str] = []
    labels: dict[str, str] = {}
    for m in models:
        mid = m.get("id") if isinstance(m, dict) else None
        if not isinstance(mid, str) or not mid or mid in subs:
            continue
        subs.append(mid)
        dn = m.get("display_name")
        if isinstance(dn, str) and dn:
            labels[mid] = dn
    return {"submodels": subs, "labels": labels, "efforts": {}} if subs else None


def _claude_kept() -> Path:
    """마지막으로 받은 이름들을 남기는 자리. 테스트 monkeypatch 지점."""
    from backend import storage

    return storage.runs_dir() / "cache" / "claude_models.json"


def _claude_before() -> Optional[tuple[float, dict[str, Any]]]:
    """(받은 때, 지난번에 받은 목록) - 다시 켠 직후나 토큰이 끝난 아침, 인터넷이 없을 때도 새 모델로 도는 에이전트가 그대로 돌게 한다. 아직 낡지 않았으면 다시 켜도 묻지 않는다."""
    path = _claude_kept()
    try:
        age = time.time() - path.stat().st_mtime
        val = _claude_result(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None
    return (time.monotonic() - max(age, 0.0), val) if val else None


def _claude_fetch_and_cache(fetch: Callable[[], list[dict[str, Any]]]) -> None:
    """실제 페치+캐시 — 스레드/동기 공용. fetch 는 스폰 시점 바인딩(테스트 패치 레이스 방지). 받지 못하면 지난번의 것을 그대로 두고 10분 뒤에 다시 묻는다."""
    before = (_cache.get("claude") or (0.0, None))[1]
    try:
        val = _claude_result(fetch())
    except Exception:  # creds 없음·토큰 없음·HTTP·타임아웃 전부 — 폴백(None)
        val = None
    now = time.monotonic()
    if val is None:
        _cache["claude"] = (now, None) if before is None else (now - _TTL_CLAUDE_OK + _TTL_CLAUDE_FAIL, before)
        return
    _cache["claude"] = (now, val)
    from backend import atomic_io

    try:
        atomic_io.write_json(_claude_kept(), [{"id": name, "display_name": val["labels"].get(name)} for name in val["submodels"]])
    except Exception:  # noqa: BLE001 - 남기지 못해도 지금 목록은 쓴다
        pass


def discover_claude(wait: bool = False) -> Optional[dict[str, Any]]:
    """claude 실선택 가능 모델 — API 순서 유지. creds 없음/HTTP 오류/타임아웃 → None.

    성공은 6시간, 실패는 10분(negative TTL) 캐시 — 오프라인에서 요청마다 안 막히게. 한 번이라도 받은 적이 있으면 실패해도 그 목록이다(다시 켜도 남는다).
    네트워크는 **이벤트 루프를 절대 막지 않는다**: TTL 만료 시 백그라운드 스레드로 갱신을
    시작하고 지금은 이전 값(stale-while-revalidate, 없으면 None=registry 폴백)을 즉시
    반환한다. wait=True(테스트/CLI 등 동기 문맥 전용)면 그 자리에서 페치한다.
    """
    global _claude_thread
    now = time.monotonic()
    hit = _cache.get("claude")
    if hit is None and (hit := _claude_before()) is not None:
        _cache["claude"] = hit
    if hit and now - hit[0] < (_TTL_CLAUDE_OK if hit[1] is not None else _TTL_CLAUDE_FAIL):
        return hit[1]
    if wait:
        _claude_fetch_and_cache(_fetch_claude_models)
        return _cache["claude"][1]
    if _claude_thread is None or not _claude_thread.is_alive():
        _claude_thread = threading.Thread(
            target=_claude_fetch_and_cache, args=(_fetch_claude_models,),
            daemon=True, name="nabla-claude-models")
        _claude_thread.start()
    return hit[1] if hit else None  # 만료된 값이라도 신선한 것보다 낫다 — 갱신은 뒤에서


# ── 병합 ────────────────────────────────────────────────────────────
def _effort_union(discovered: list[str], entry_efforts: list[str]) -> list[str]:
    """발견 efforts ∪ entry 수준 efforts — 발견이 registry 선언 능력을 빼앗지 않게.

    카탈로그의 강도 어휘 순서로 정돈, 모르는 값은 뒤에 등장 순서대로 보존.
    """
    from backend import model_catalog

    vals = set(discovered) | set(entry_efforts)
    out = [e for e in model_catalog.load().efforts if e in vals]
    out += [e for e in [*discovered, *entry_efforts] if e not in out]
    return out


def _merge_entry(entry: dict[str, Any], disc: dict[str, Any]) -> dict[str, Any]:
    """registry entry + 발견분 additive 병합 — 새 사본 반환(원본 dict 및 내부 submodel 표 비변경)."""
    e = dict(entry)
    # submodels: registry 순서 유지(기본 선택=첫 항목 보존) + 신규만 뒤에 append
    merged = [s for s in (e.get("submodels") or []) if isinstance(s, str)]
    for s in disc.get("submodels") or []:
        if s not in merged:
            merged.append(s)
    e["submodels"] = merged
    # 새 이름이 목록에 든 뒤에만 같은 투영으로 이름표와 강도, 기본 강도를 채운다.
    if entry.get("catalog") and merged != entry.get("submodels"):
        from backend import model_catalog

        cat = model_catalog.load()
        if any(c.get("discovery_only") and c["model"] in merged for c in cat.row_combos(str(entry.get("id")))):
            e = model_catalog.project_row(e, cat)
    # submodel_labels: 발견분 위에 registry 명시분이 이긴다. 위 submodels 도 아래
    # submodel_efforts 도 additive 인데 여기만 통째 교체면, 라벨을 선언한 엔트리가
    # 캐시 있는 환경에서만 벤더 display_name 으로 되돌아가 환경마다 UI 가 달라진다.
    labels = {**(disc.get("labels") or {}), **(e.get("submodel_labels") or {})}
    if labels:
        e["submodel_labels"] = labels
    # submodel_efforts: (발견분 ∪ entry 수준 efforts) 위에 registry 명시 오버라이드가 이긴다.
    # 합집합인 이유 = 발견 성공/실패에 따라 같은 요청이 200↔400 으로 뒤집히면 안 된다
    # (예: registry codex efforts 의 'none' 은 실측 유효한데 캐시 목록엔 없음).
    reg_eff = e.get("submodel_efforts") if isinstance(e.get("submodel_efforts"), dict) else {}
    entry_eff = [x for x in (e.get("efforts") or []) if isinstance(x, str)]
    eff = {slug: _effort_union(lv, entry_eff)
           for slug, lv in (disc.get("efforts") or {}).items()}
    for slug, lv in reg_eff.items():
        eff[slug] = list(lv) if isinstance(lv, list) else lv
    # claude 날짜접미사: 발견 id 'base-YYYYMMDD' 에 base 키 registry 오버라이드가 있으면
    # dated id 에도 복사(예: claude-haiku-4-5-20251001 ← claude-haiku-4-5)
    for sid in disc.get("submodels") or []:
        if sid in reg_eff:
            continue  # dated id 자체에 명시 오버라이드가 있으면 그쪽이 우선
        m = _DATE_SUFFIX.search(sid)
        if m and sid[: m.start()] in reg_eff:
            eff[sid] = list(reg_eff[sid[: m.start()]])
    if eff:
        e["submodel_efforts"] = eff
    if disc.get("newer"):
        e["newer"] = disc["newer"]
    return e


_VERSION = re.compile(r"(?<![\d.])\d+(?:[.-]\d+)*(?![\w.])")  # 이름 속의 판(5-6 · 6.2 · 4). `120B` 처럼 글자가 붙은 수는 크기다


def _versioned(name: str) -> Optional[tuple[str, tuple[int, ...]]]:
    """모델의 이름 → (판을 뺀 이름, 판). 판이 하나로 읽히지 않으면 None."""
    body = _DATE_SUFFIX.sub("", name)
    found = _VERSION.findall(body)
    return (_VERSION.sub("#", body), tuple(int(x) for x in re.split(r"[.-]", found[0]))) if len(found) == 1 else None


def newer_models(entry: dict[str, Any]) -> dict[str, str]:
    """{모델: 그 뒤를 이은 새 모델}. 카탈로그가 아직 모르는 모델이 벤더의 목록에 떴고 이름은 같은데 판이 더 높으면, 카탈로그가 아는 그 이름의 최신과 그것에 밀린 옛것의 뒤를
    잇는다. 카탈로그가 아는 모델끼리의 일은 `superseded_by` 가 말하므로 재지 않는다. 화면이 권하는 데만 쓴다 - 모델을 고르거나 바꾸는 것은 사람이다."""
    from backend import model_catalog
    from backend.single import split_effort_suffix

    def latest(names: Any) -> dict[str, tuple[tuple[int, ...], str]]:
        out: dict[str, tuple[tuple[int, ...], str]] = {}
        for name in names:
            read = _versioned(name)
            if read and (read[0] not in out or read[1] > out[read[0]][0]):
                out[read[0]] = (read[1], name)
        return out

    def plain(name: Optional[str]) -> str:
        return split_effort_suffix(name or "")[0]

    listed = [name for name in entry.get("submodels") or [] if isinstance(name, str)]
    replaced = {plain(c["model"]): plain(c["superseded_by"]) for c in model_catalog.load().row_combos(str(entry.get("id")))}
    known, fresh = latest(replaced), latest(name for name in listed if name not in replaced)
    out = {known[family][1]: name for family, (version, name) in fresh.items() if family in known and version > known[family][0]}
    out.update({old: out[new] for old, new in replaced.items() if new in out})
    said = entry.get("newer") if isinstance(entry.get("newer"), dict) else {}
    return {**out, **{old: new for old, new in said.items() if new in listed}}


def _claude_fv(sid: str) -> Optional[tuple[str, tuple[int, ...], str]]:
    """claude submodel id → (계열, 버전튜플, 날짜). 파싱 실패 시 None(필터 대상 제외).

    예: claude-opus-4-8 → ('opus',(4,8),'') · claude-haiku-4-5-20251001 → ('haiku',(4,5),'20251001')
        claude-sonnet-5 → ('sonnet',(5,),'') · claude-fable-5 → ('fable',(5,),'')
    """
    if not sid.startswith("claude-"):
        return None
    date, body = "", sid
    m = _DATE_SUFFIX.search(sid)
    if m:
        date, body = m.group(0)[1:], sid[: m.start()]
    parts = body.split("-")  # ['claude','opus','4','8']
    if len(parts) < 3:
        return None
    ver = tuple(int(x) for x in parts[2:] if x.isdigit())
    if not ver:
        return None
    return parts[1], ver, date


def _claude_latest_per_family(entry: dict[str, Any], orig: dict[str, Any]) -> dict[str, Any]:
    """claude submodels 를 계열(opus/sonnet/haiku/fable)별 최신 1개로 축소.

    발견(discovery)이 붙인 구버전(claude-opus-4-7 등)을 픽커에서 감춘다 — 계열마다 최신만.
    버전이 같으면 registry 명시분(orig)을 우선(무날짜 alias 유지). 파싱 불가 id 는 그대로 보존.
    입력 dict 는 변경하지 않는다(깊은 복사본 반환).
    """
    import copy

    e = copy.deepcopy(entry)
    subs = [s for s in (e.get("submodels") or []) if isinstance(s, str)]
    reg = {s for s in (orig.get("submodels") or []) if isinstance(s, str)}
    # 계열별 최우수: (버전, registry여부, 무날짜여부) 가 큰 쪽이 이긴다
    best: dict[str, tuple] = {}
    for s in subs:
        fv = _claude_fv(s)
        if fv is None:
            continue
        fam, ver, date = fv
        rank = (ver, s in reg, date == "")
        if fam not in best or rank > best[fam][0]:
            best[fam] = (rank, s)
    # 카탈로그 기본(default_submodel)은 계열 정리가 걸러도 남긴다 — 상속 에이전트가 안 고르면 평탄화가 그 이름을 싣는데, 목록에서
    # 사라지면 화면(칩 · 에이전트 상세 · CLI /model)이 목록에 없는 이름을 가리킨다. 기본이 낡으면 원본의 등록 불변식이 잡는다.
    pinned = orig.get("default_submodel") if isinstance(orig.get("default_submodel"), str) else None
    # 등장 순서 유지하며 계열별 선정 id 만(파싱 불가 id 는 위치 보존)
    out_subs: list[str] = []
    seen: set[str] = set()
    for s in subs:
        fv = _claude_fv(s)
        picks = [s] if fv is None else [best[fv[0]][1], *([s] if s == pinned else [])]
        for pick in picks:
            if pick not in seen:
                out_subs.append(pick)
                seen.add(pick)
    e["submodels"] = out_subs
    keep = set(out_subs)
    # dated id 가 탈락하고 무날짜 alias 가 남은 경우 라벨을 alias 로 옮긴다(_merge_entry 의
    # efforts base→dated 복사와 대칭). /v1/models 에는 claude-haiku-4-5-20251001 만 있고
    # registry 는 alias 를 쓰므로, 안 옮기면 haiku 만 픽커에서 raw slug 로 튄다.
    labels = e.get("submodel_labels")
    if isinstance(labels, dict):
        for sid, lab in list(labels.items()):
            if sid in keep:
                continue
            m = _DATE_SUFFIX.search(sid)
            base = sid[: m.start()] if m else None
            if base and base in keep and base not in labels:
                labels[base] = lab
    # 레지스트리가 직접 선언한 강도 목록은 숨긴 구버전의 것도 남긴다 — 저장된 팀이 고정한 구버전의 게이트(`supported_efforts`)가 그 선언을 읽는다.
    # 지우면 엔트리 수준 목록(xhigh · ultracode 포함)으로 떨어져 구버전이 못 받는 강도를 받아들인다(claude-haiku-4-5 가 claude-haiku-5-5 에
    # 밀려 숨는 순간 실제로 그랬다). 발견이 얹은 항목(날짜 접미사 id 등)은 전과 같이 지운다.
    declared = orig.get("submodel_efforts") if isinstance(orig.get("submodel_efforts"), dict) else {}
    for k in ("submodel_labels", "submodel_efforts"):
        if isinstance(e.get(k), dict):
            e[k] = {kk: vv for kk, vv in e[k].items() if kk in keep or (k == "submodel_efforts" and kk in declared)}
    return e


def _with_said(entry: dict[str, Any]) -> dict[str, Any]:
    """이 행에 그 CLI 가 말한 모델을 더한 것 — 들은 것이 없으면 받은 그대로다.

    다른 벤더의 끝점으로 향한 행(Claude Code → DeepSeek)은 구독 CLI 의 발견 목록이 이 행의 것이 아니다 - 같은 명령(claude)이라도 발견분이 섞이면 그 끝점에
    구독의 Claude 모델 이름이 실려 나간다."""
    from backend import model_catalog

    if entry.get("interface") != "cli" or model_catalog.endpoint_of(entry) is not None:
        return entry
    cmd = entry.get("command")
    disc = discover_codex() if cmd == "codex" else discover_claude() if cmd == "claude" else discover_grok() if cmd == "grok" else None
    return _merge_entry(entry, disc) if disc else entry


def with_new_models(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """카탈로그 행에 CLI 가 말한 모델을 더하기만 한 것. 고르는 목록(`apply_discovery`)이 감추는 옛 판도 남긴다 - 그 모델로 저장한 에이전트는 더 새 판이 나온 날에도
    그대로 돈다. 프로브를 띄우거나 기다리지 않는다(목록 파일과 이미 받은 이름, 낡은 Claude 목록은 뒤에서 다시 묻는다). 실패하면 받은 그대로다."""
    try:
        return [_with_said(row) for row in rows]
    except Exception:  # noqa: BLE001 - 발견 레이어가 카탈로그를 죽이면 안 된다
        return rows


def apply_discovery(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """models.json 목록에 CLI 발견분을 병합해 반환 — 입력 dict 는 절대 변경하지 않는다. 고르는 목록이 읽는다.

    발견 None(실패)이나 어떤 예외에도 원본을 그대로 돌려준다(레지스트리 폴백 보장).
    """
    try:
        from backend import model_catalog

        out: list[dict[str, Any]] = []
        for entry in models:
            merged = _with_said(entry)
            # claude 는 계열별 최신 1개만 픽커에 노출(발견분 구버전 숨김)
            if entry.get("command") == "claude" and model_catalog.endpoint_of(entry) is None:
                merged = _claude_latest_per_family(merged, entry)
            out.append(merged)
        return out
    except Exception:  # 발견 레이어가 카탈로그를 죽이면 안 된다 — 원본 반환
        return models


def clear_cache() -> None:
    """테스트용 캐시 초기화 — 진행 중인 백그라운드 갱신도 마무리를 기다린다."""
    global _claude_thread
    if _claude_thread is not None and _claude_thread.is_alive():
        _claude_thread.join(timeout=1.0)
    _claude_thread = None
    _cache.clear()
