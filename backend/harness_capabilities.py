"""에이전트 프로필의 칸 × 하네스 검증 행렬과 켜짐 판정 한 곳(D195 · agent-profiles PRD §7).

행렬은 데이터 파일 하나다 — `registry/harness_capabilities.json`. 칸마다 공식 문서의 판정 표지(`D` · `F` · `NB` · `P` · `L`), 수단,
근거 주소와 원문 한 구절, 한계의 까닭, 그리고 측정(`measured` — 잰 날 · CLI 판 · 결과)을 싣는다. AP1 은 문서 판정만 싣고 측정 칸은
비워 둔다 — 하네스마다의 단계(AP2 ~ AP8)가 실측 E2E 로 채운다(PRD §12.2). 화면은 이 파일과 아래 판정만 읽는다 — 하네스 목록을 화면
코드에 다시 적지 않는다.

**켜짐 판정은 하나다**(PRD §7.3). 칸이 켜지는 조건은 표지가 `D` · `F` · `NB` · `P` 가운데 하나이고 **지금 그 CLI 판에서**
`measured.result == "applied"` 인 것뿐이다. `P` 는 지원 정도의 표지일 뿐 측정을 건너뛰는 예외가 아니다. 화면(회색 칸 · 까닭) ·
저장(`agent_specs` — PRD §4.4 의 2) · 실행 준비(`agent_specs.run_refusal` — `composite.resolve_agents`)가 모두 `enabled` 를 부른다.
화면만 막고 API 가 받으면 행렬은 장식이 된다.

"지금 판" 은 그 실행 파일이 `--version` 으로 말하는 판이다(`current_version` — 모델 호출이 아니다). Probe 의 `last_probe.version` 만
믿지 않는다 — 하네스가 스스로 판을 올리면 기록은 옛 판을 말한다. 측정된 칸이 하나도 없으면 판을 읽지 않는다(어차피 모두 꺼졌다).

까닭 문구는 화면에 그대로 뜨는 표시 문자열이라 영어다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backend import storage

FILE = "harness_capabilities.json"
STATUSES = ("D", "F", "NB", "P", "L")
ENABLING = ("D", "F", "NB", "P")          # 측정이 통과하면 켜질 수 있는 표지 — `L` 은 측정과 무관하게 꺼져 있다
APPLIED = "applied"
FAILED = "failed"
RESULTS = (APPLIED, FAILED)

NOT_VERIFIED = "Not verified on this version yet"
DID_NOT_APPLY = "Didn't apply on this version"
NOT_AVAILABLE = "Not available on this version"

# 칸 id 와 화면 라벨 — 데이터 파일의 `fields` 와 같아야 한다(거버넌스가 잰다).
FIELDS: tuple[tuple[str, str], ...] = (
    ("account_reuse", "Account sign-in"),
    ("persona_append", "Persona (append)"),
    ("persona_replace", "Persona (replace)"),
    ("model", "Model"),
    ("effort", "Effort"),
    ("permission", "Permission"),
    ("tool_rules", "Allowed and denied tools"),
    ("base_clean", "Clean base"),
    ("skills", "Skills"),
    ("mcp", "MCP servers"),
    ("hooks", "Hooks"),
    ("harness_plugins", "Harness plugins"),
    ("nabla_plugins", "Plugins"),
    ("subagents", "Subagents"),
    ("fanout_off", "Fan-out off"),
    ("fanout_on", "Fan-out on"),
    ("fanout_limits", "Fan-out limits"),
)
FIELD_IDS = tuple(f for f, _ in FIELDS)
LABELS = dict(FIELDS)
# 모든 프로필이 싣는 칸 — 비어 보여도 늘 판정한다. `base_clean` 은 바탕이 기본 `Clean` 일 때 같은 대접을 받는다(PRD §7.3).
ALWAYS = ("account_reuse",)
# 범위의 하네스(PRD §2 — 카탈로그 id). 데이터 파일의 `harnesses` 가 이 일곱과 같아야 한다(거버넌스가 잰다). 그 밖(Cursor · Grok ·
# Hermes · API 에이전트)은 이 기능의 하네스가 아니다 — D172 의 BS6 · API 기반 계획 그대로다.
HARNESSES = ("claude", "codex", "opencode", "kimi", "gemini", "antigravity", "prime-agent")

# 덮개 함수가 이 판의 Nabla 에 있는 하네스(카탈로그 id). AP2 ~ AP8 이 하네스마다 덮개와 그 시험을 더할 때 그 id 를 여기 넣는다.
# 없으면 그 하네스의 프로필은 행렬과 무관하게 `Not available on this version` 이다 — 측정이 있어도 실을 길이 없다(PRD §8.1 · §11).
OVERLAY_HARNESSES: frozenset[str] = frozenset()

_EMPTY: dict[str, Any] = {"harnesses": [], "fields": [], "cells": []}
_cache: dict[str, Any] = {}
_versions: dict[tuple[str, int, int], str] = {}


@dataclass(frozen=True)
class Verdict:
    """한 칸의 판정 — 켜졌는가, 꺼졌으면 그 까닭(표시 문자열), 켜진 `P` 칸이면 남는 자리 한 줄."""
    enabled: bool
    reason: Optional[str] = None
    note: Optional[str] = None


def path() -> Path:
    return storage.registry_dir() / FILE


def load() -> dict[str, Any]:
    """행렬 파일 — 없거나 깨졌으면 빈 행렬(모든 칸이 꺼진다). 수정 시각 · 크기가 같으면 앞서 읽은 것을 쓴다."""
    p = path()
    try:
        st = p.stat()
    except OSError:
        return _EMPTY
    key = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)     # 원자 쓰기는 파일을 갈아 끼운다 — 같은 크기여도 다른 파일이다
    if _cache.get("key") == key:
        return _cache["doc"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = _EMPTY
    if not isinstance(doc, dict):
        doc = _EMPTY
    _cache.update(key=key, doc=doc)
    return doc


def harness_rows() -> list[dict[str, Any]]:
    return [h for h in load().get("harnesses") or [] if isinstance(h, dict) and isinstance(h.get("id"), str)]


def harness_row(harness: Optional[str]) -> Optional[dict[str, Any]]:
    return next((h for h in harness_rows() if h["id"] == harness), None)


def cell(harness: str, field: str) -> Optional[dict[str, Any]]:
    return next((c for c in load().get("cells") or []
                 if isinstance(c, dict) and c.get("harness") == harness and c.get("field") == field), None)


def is_measured(c: Optional[dict[str, Any]]) -> bool:
    m = c.get("measured") if isinstance(c, dict) else None
    return isinstance(m, dict) and bool(m)


def enabled(harness: str, field: str, cli_version: Optional[str]) -> Verdict:
    """칸 하나의 켜짐 판정(PRD §7.3) — 표지가 `D` · `F` · `NB` · `P` 이고 지금 판(`cli_version`)에서 측정이 `applied` 일 때만 켜진다.

    | 칸의 상태 | 까닭 |
    |---|---|
    | `L` | 행렬의 까닭 한 줄 |
    | 측정 칸이 비었다 · 잰 판과 지금 판이 다르다 · 지금 판을 모른다 | `Not verified on this version yet` |
    | 지금 판에서 `failed` | `Didn't apply on this version` |
    """
    c = cell(harness, field)
    status = c.get("status") if c else None
    if status == "L":
        return Verdict(False, str(c.get("limit_reason") or NOT_AVAILABLE))
    if status not in ENABLING or not is_measured(c):
        return Verdict(False, NOT_VERIFIED)
    measured = c["measured"]
    if not cli_version or measured.get("cli_version") != cli_version:
        return Verdict(False, NOT_VERIFIED)
    if measured.get("result") != APPLIED:
        return Verdict(False, DID_NOT_APPLY)
    return Verdict(True, note=str(c.get("limit_reason")) if status == "P" and c.get("limit_reason") else None)


def judge(harness: str, fields: Iterable[str], version: Callable[[], Optional[str]]) -> dict[str, Verdict]:
    """여러 칸을 한 번에 — 지금 판은 측정된 칸이 있을 때만 `version()` 으로 읽는다(측정이 없으면 판과 무관하게 모두 꺼졌다)."""
    fields = list(dict.fromkeys(fields))
    needs = any(is_measured(cell(harness, f)) and (cell(harness, f) or {}).get("status") in ENABLING for f in fields)
    current = version() if needs else None
    return {f: enabled(harness, f, current) for f in fields}


def available(harness: Optional[str]) -> Optional[str]:
    """하네스 단의 판정 — 프로필을 지을 수 있으면 None, 아니면 까닭(표시 문자열). 범위 밖의 하네스 · 막힌 하네스(약관 — 행의
    `blocked`) · 이 판의 Nabla 에 덮개 함수가 없는 하네스(`OVERLAY_HARNESSES` 밖)는 지을 수 없다."""
    if harness not in HARNESSES:
        return "Agents can't be built on this harness yet"
    row = harness_row(harness)
    if row is not None and row.get("blocked"):
        return str(row["blocked"])
    if harness not in OVERLAY_HARNESSES:
        return NOT_AVAILABLE
    return None


def current_version(command: Optional[str]) -> Optional[str]:
    """그 실행 파일의 지금 판(`<command> --version`, 모델 호출 아님) — 못 읽으면 None(= 지금 판을 모른다).

    경로 · 크기 · 수정 시각이 같은 실행 파일이면 이 프로세스 수명 동안 앞서 읽은 값을 쓴다(PRD §7.3). 실패는 기억하지 않는다 —
    방금 깐 CLI 가 다음 호출에 보이게."""
    if not command:
        return None
    from backend import harness_catalog

    exe = harness_catalog.installed_path(command)
    if not exe:
        return None
    try:
        st = os.stat(exe)
    except OSError:
        return None
    key = (os.path.normcase(os.path.realpath(exe)), st.st_size, st.st_mtime_ns)
    if key in _versions:
        return _versions[key]
    from backend import harness_probe
    from backend.executor.adapters.cli_common import clean_env
    from backend.executor.adapters.isolation import scratch_workspace

    try:
        with scratch_workspace("version") as ws:
            version = harness_probe.read_version(exe, clean_env(), ws)
    except Exception:  # noqa: BLE001 — 판을 못 읽으면 "모른다" 다(칸이 꺼진다), 저장 · 실행 준비가 죽지 않는다
        version = None
    if version:
        _versions[key] = version
    return version


def view(harness: str, version: Callable[[], Optional[str]]) -> dict[str, Any]:
    """화면이 읽는 한 하네스의 판정 — 하네스 단의 까닭과 칸마다 표지 · 수단 · 켜짐 · 까닭. 화면은 이것을 다시 계산하지 않는다."""
    row = harness_row(harness) or {"id": harness}
    verdicts = judge(harness, FIELD_IDS, version)
    out = []
    for field in FIELD_IDS:
        c = cell(harness, field) or {}
        v = verdicts[field]
        out.append({"id": field, "label": LABELS[field], "status": c.get("status"), "mechanism": c.get("mechanism"),
                    "source_url": c.get("source_url"), "limit": c.get("limit_reason"),
                    "enabled": v.enabled, "reason": v.reason, "note": v.note})
    return {"id": harness, "name": row.get("name") or harness, "unavailable": available(harness),
            "notes": [str(n) for n in row.get("notes") or []], "fields": out}
