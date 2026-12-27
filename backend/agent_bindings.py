"""Builder Studio 에이전트의 바인딩 — 이 PC 의 것(D195 · agent-profiles PRD §4.1).

정의(`registry/roster/<id>.json`)는 다른 PC 로 옮길 수 있는 것만 갖는다 — 어느 계정으로 도는가는 이 PC 의 사실이라
`config/agent-bindings/<id>.json` 에 둔다(`/config/` 는 gitignore). 바인딩은 기반 등록 하나를 가리킨다: 계정 = 기반 등록
(D173 의 계정 등록 또는 계정 칸 없는 기본 등록 — 터미널의 그 CLI). 정의를 다른 PC 로 옮기면 바인딩이 없으니 받는 쪽에서 계정을 다시
고른다(`Needs an account`). 쓰기는 `agent_specs` 의 저장 문 안(같은 `repository_edit.transaction`)에서만 한다.

AP1 의 꼴은 `{agent, base_agent}` 둘이다. 훅 신뢰의 해시(`hooks_trusted_sha256`)는 그것을 읽는 코드와 함께 AP2 가 더한다.

선택 칸 `billing`(`subscription` · `metered` · `local`)은 **사람의 과금 선언**이다(Nebula N1 design §6.2) — 공식 상태 같은 증거가 없는 하네스를 위한 칸이고, 종량 증거가
있으면 선언이 지지 않는다. 브라우저 세션이 누른 쓰기(`spend_api`)만 이 칸을 쓴다. Builder Studio 가 에이전트를 다시 저장해도 선언은 이어진다(`write`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, safepath, storage

DIRNAME = "agent-bindings"
KEYS = ("agent", "base_agent")
BILLING = ("subscription", "metered", "local")
_KEEP = object()


def directory() -> Path:
    return storage.root() / "config" / DIRNAME


def path(agent_id: Any) -> Optional[Path]:
    """바인딩 파일 경로 — id 가 로스터 id 꼴이고 해석된 경로가 바인딩 폴더 안일 때만(D117)."""
    from backend import roster

    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id):
        return None
    return safepath.child(directory(), agent_id, ".json")


def get(agent_id: Any) -> Optional[dict[str, Any]]:
    """바인딩 — 없거나 꼴이 어긋나면 None(없는 것과 같다 — 실행 준비가 `Needs an account` 로 막는다)."""
    p = path(agent_id)
    if p is None:
        return None
    try:
        doc = json.loads(atomic_io.read_text(p))
    except (OSError, ValueError):
        return None
    if (not isinstance(doc, dict) or set(doc) not in (set(KEYS), {*KEYS, "billing"}) or doc.get("agent") != agent_id
            or not isinstance(doc.get("base_agent"), str) or ("billing" in doc and doc["billing"] not in BILLING)):
        return None
    return doc


def write(agent_id: str, base_agent: str, billing: Any = _KEEP) -> dict[str, Any]:
    """바인딩을 쓴다. 과금 선언은 따로 주지 않으면 지금 것을 잇는다 — Builder Studio 의 저장이 사람의 선언을 지우지 않게."""
    p = path(agent_id)
    if p is None:
        raise ValueError("Invalid agent id")
    kept = (get(agent_id) or {}).get("billing") if billing is _KEEP else billing
    if kept is not None and kept not in BILLING:
        raise ValueError("billing must be subscription, metered or local")
    doc = {"agent": agent_id, "base_agent": base_agent, **({"billing": kept} if kept else {})}
    atomic_io.write_json(p, doc)
    return doc


def declare_billing(agent_id: str, billing: Optional[str]) -> bool:
    """이미 있는 바인딩의 과금 선언만 바꾼다(`None` 이면 지운다). 바인딩이 없으면 False — 선언을 둘 곳이 없다."""
    current = get(agent_id)
    if current is None:
        return False
    write(agent_id, current["base_agent"], billing)
    return True


def remove(agent_id: str) -> None:
    p = path(agent_id)
    if p is not None:
        atomic_io.unlink(p, missing_ok=True)
