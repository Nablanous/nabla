"""계정 폴더가 없는 CLI(Antigravity)로 도는 특화 에이전트의 Chat 몫 — 모델의 두 이름을 잇는 일과 그 CLI 가 지킬 수 있는 권한(D847).

Nabla 의 목록과 저장된 에이전트는 이 CLI 의 모델을 **이름**으로 부른다(D814 — `Gemini 4 Neon (High)`). 채팅 엔진은 CLI 가 받는 **id 와 강도**로 부른다
(`gemini-4-neon` · `high`). 두 말을 잇는 곳은 여기 하나다. 만드는 쪽은 어느 말로 적어도 되고, 저장되는 것은 늘 강도를 뗀 이름과 강도 두 칸이다 — 팀 실행
(`executor/adapters/antigravity_cli.py`)이 같은 두 칸을 읽는다.

이 CLI 에는 읽기 전용 상한을 걸 수 없다(`chat_engine.read_only_refusal`). 새 에이전트에게 줄 수 있는 가장 좁은 권한은 고칠 때마다 사람에게 묻는 것이다(`held_access`).
"""
from __future__ import annotations

from typing import Any, NamedTuple, Optional

from backend import permissions, roster, single


class Named(NamedTuple):
    """목록의 모델 하나 — 저장된 이름(강도를 뗀 것), 엔진의 id, 그 말에 든 강도, 그 모델이 받는 강도들."""
    name: str
    chat_id: str
    effort: Optional[str]
    offered: tuple[str, ...]


def _spellings(row: Optional[dict[str, Any]]) -> dict[str, Named]:
    """이 목록의 모델을 부르는 말 전부(소문자) → 그 모델. 저장된 이름과 id 가 먼저고, 화면이 보이는 지금 이름은 그다음이다 — 한 이름을 둘이 쓰면 먼저 있던 모델이다(D814).
    은퇴한 모델과 id 를 모르는 이름은 엔진에 말할 수 없어 뺀다."""
    row = row or {}
    ids, labels, retired = (row.get(key) or {} for key in ("submodel_ids", "submodel_labels", "retire_after"))
    lines: list[tuple[str, str, str, str, Optional[str]]] = []
    offered: dict[str, list[str]] = {}
    for full in row.get("submodels") or []:
        ident = ids.get(full)
        if not ident or full in retired:
            continue
        name, effort = single.split_effort_suffix(full)
        if effort and ident.endswith(f"-{effort}"):
            lines.append((full, ident, name, ident.removesuffix(f"-{effort}"), effort))
            offered.setdefault(name, []).append(effort)
        else:
            lines.append((full, ident, full, ident, None))
    out: dict[str, Named] = {}

    def says(spelling: str, name: str, chat_id: str, effort: Optional[str]) -> None:
        out.setdefault(spelling.casefold(), Named(name, chat_id, effort, tuple(offered.get(name, ()))))

    for full, ident, name, chat_id, effort in lines:
        says(full, name, chat_id, effort)
        says(ident, name, chat_id, effort)
        says(name, name, chat_id, None)
        says(chat_id, name, chat_id, None)
    for full, _, name, chat_id, effort in lines:
        if label := labels.get(full):
            says(label, name, chat_id, effort)
            says(single.split_effort_suffix(label)[0], name, chat_id, None)
    return out


def find(row: Optional[dict[str, Any]], model: Any) -> Optional[Named]:
    """어느 말로 적었든 목록의 그 모델 — 없으면 None."""
    return _spellings(row).get(model.strip().casefold()) if isinstance(model, str) else None


def chat_choice(doc: dict[str, Any], row: Optional[dict[str, Any]], notes: list[str]) -> tuple[Optional[str], Optional[str]]:
    """이 에이전트가 Chat 에서 도는 (모델 id, 강도). 모델을 고르지 않았으면 둘 다 None 이고 Chat 이 고른 모델로 돈다. 목록에서 사라진 모델도 그렇게 돌되 화면 설명에
    적는다 — 조용히 버리지 않는다. 이름에 든 강도가 따로 적힌 강도를 이긴다(팀 실행과 같다)."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    model = engine.get("submodel")
    if not isinstance(model, str) or not model.strip() or engine.get("model_source") == "cli":
        return None, None
    found = find(row, model)
    if found is None:
        notes.append(f"'{model.strip()[:60]}' is not in this base's model list any more, so the agent runs on the model picked in Chat.")
        return None, None
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    effort = found.effort or harness.get("effort") or None
    if effort is not None and effort not in found.offered:
        notes.append(f"The effort '{str(effort)[:40]}' is not one of this model's effort levels, so chat uses the model's default effort.")
        effort = None
    return found.chat_id, effort


# ── 만들기 ────────────────────────────────────────────────────────────────────
def _on_harness(base_id: Any) -> Optional[dict[str, Any]]:
    """이런 CLI 로 도는 기반 등록이면 그 문서, 아니면 None."""
    from backend import chat_engine

    base = roster.get_agent(base_id) if isinstance(base_id, str) else None
    return base if chat_engine._vendor_of(base) in chat_engine.HARNESS_BASE_DRIVERS else None


def _row_of(base: dict[str, Any]) -> Optional[dict[str, Any]]:
    return roster.model_row((base.get("engine") or {}).get("model_id"))


def prepare(body: dict[str, Any]) -> dict[str, Any]:
    """만들기 본문의 모델과 강도를 저장하는 말로 바꾼다. 목록에 없는 모델은 그대로 두어 `chat_engine._check_model_choice` 가 거절하게 한다. 접근을 "묻고 고친다"로만
    말했으면(`runtimeModeCeiling` 하나) 편집 상한을 함께 적는다 — 다른 기반에서 그 말은 읽기 전용이지만 이 CLI 는 그것을 지키지 못한다."""
    from backend import chat_engine

    base = _on_harness(body.get("baseAgent"))
    if base is None:
        return body
    out = dict(body)
    if out.get("permissionCeiling") is None and out.get("runtimeModeCeiling") == chat_engine.CEILING_MODES["research"]:
        out["permissionCeiling"] = "edits"
    if (found := find(_row_of(base), out.get("model"))) is not None:
        out["model"] = found.name
        if out.get("effort") is None and found.effort:
            out["effort"] = found.effort
    return out


def held_access(base_id: str, ceiling: str) -> dict[str, str]:
    """그 기반이 지킬 수 있는 만큼의 권한 칸 — 읽기 전용을 지키지 못하는 기반에서는 고칠 때마다 사람에게 묻는다."""
    from backend import chat_engine

    if ceiling in permissions.READ_ONLY and _on_harness(base_id) is not None:
        return {"permissionCeiling": "edits", "runtimeModeCeiling": chat_engine.CEILING_MODES[ceiling]}
    return {"permissionCeiling": ceiling}


def said_in_chat(setup: dict[str, Any], bases: dict[str, str]) -> dict[str, Any]:
    """고른 모델(`selection.building.advise` 의 답)을 카드가 쓰는 말로 — 엔진의 id 와 강도다."""
    rows = {vendor: _row_of(base) for ident, vendor in bases.items() if (base := _on_harness(ident)) is not None}

    def said(pick: dict[str, Any]) -> dict[str, Any]:
        found = find(rows.get(pick["provider"]), pick["model"])
        effort = found and (pick.get("effort") or found.effort)
        return pick if found is None else {**pick, "model": found.chat_id, **({"effort": effort} if effort else {})}

    return {**setup, "picks": [said(pick) for pick in setup["picks"]]} if rows else setup
