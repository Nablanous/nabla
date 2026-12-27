"""기본 모델 · 강도를 읽을 때 해석한다 — 노드도 로스터도 고르지 않은 상속 에이전트에 카탈로그의 기본을 싣는다.

로스터 파일에 씨앗을 심지 않는다: 데스크탑 업데이트의 병합은 `registry/roster/` 를 안 건드리므로 기본은 업데이트가 통째로
바꾸는 카탈로그(`models.json` 의 `default_submodel` · `default_effort`)에 두고, 평탄화(`composite.resolve_agents`)가 그때그때
`fill` 로 노드에 채운다. 화면의 사본은 웹 `lib/chatModel.js` 의 `resolvedDefault` 와 CLI `backend/tui/model.py` 의
`resolved_default` 이고 `tests/model/test_default_submodel.py` 가 셋을 실제 서버 출력으로 잠근다.

규칙(우선순위 순): 고른 값 > 로스터 `engine.submodel` · `harness.effort`(overlay 가 얹는다) > 카탈로그 기본(상속 · 표지 없음 ·
그 전송로가 싣는 다이얼만) > 아무것도 안 실림(CLI 자기 설정). 터미널 노드에서는 출처와 상관없이 그 launch 가 싣는 다이얼의 값만
남는다. 격리 · raw 노드는 건드리지 않는다 — 어댑터가 `cli_model` 을 싣는다.
강도 기본은 실제로 도는 서브모델이 카탈로그 기본과 **같을 때만** 싣는다 — 그 짝은 등록 불변식(`entry_problems`)이 원본에서
보증하고, 다른 서브모델이 그 강도를 받는지는 원본과 발견 목록이 다를 수 있어 묻지 않는다.

이 모듈은 `storage` 가 임포트한다(등록 검증) — 그래서 다른 backend 모듈은 함수 안에서만 부른다.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Optional

CLI_SOURCE = "cli"               # 로스터 engine.model_source 의 유일한 값 — CLI 자기 설정을 명시로 고름(D111 그대로)
DIALS = ("model", "effort")
AGENT_DEFAULT = "agent-default"  # 목록이 없는 엔트리의 표지 — 기본을 둘 수 없다


def _text(value: Any) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def catalog_default(entry: Any) -> tuple[Optional[str], Optional[str]]:
    """카탈로그 기본 (서브모델, 강도). agy 처럼 이름에 강도가 박힌 이름(`Gemini 3.6 Flash (High)`)은 쪼갠다 — 원본 행과
    목록 조회의 쪼갠 행(`single.split_submodel_efforts`)이 같은 답을 낸다."""
    if not isinstance(entry, dict):
        return None, None
    sub = _text(entry.get("default_submodel"))
    if not sub:
        return None, None
    from backend.single import split_effort_suffix

    base, named = split_effort_suffix(sub)
    return base, _text(entry.get("default_effort")) or named


def running_default(entry: Any) -> Optional[str]:
    """격리 노드가 실제로 쓰는 모델 — `availability.default_model_name` 과 같은 규칙(이름 속 강도는 쪼갠 꼴)."""
    if not isinstance(entry, dict):
        return None
    name = _text(_obj(entry.get("api")).get("model")) if entry.get("interface") == "api" else _text(entry.get("cli_model"))
    if not name:
        return None
    from backend.single import split_effort_suffix

    return split_effort_suffix(name)[0]


def entry_problems(entry: dict[str, Any]) -> list[str]:
    """카탈로그 엔트리의 기본 칸 검증 — 오류 목록(사용자가 읽는 400 문구라 영어). `storage.validate_model_entry` 가 끝에 붙인다.

    기본은 목록 안 · 대체 대상 아님 · 과금 표시 없음이어야 하고(은퇴 이름은 목록에 있을 수 없어 목록 검사가 막는다), 강도는 그
    서브모델이 받는 값이어야 한다. 목록 없는 엔트리(`agent-default`)와 API 엔트리에는 둘 수 없다 — 읽는 자리가 없다."""
    has_sub = entry.get("default_submodel") is not None
    has_eff = entry.get("default_effort") is not None
    if not has_sub and not has_eff:
        return []
    errs: list[str] = []
    if has_sub and not _text(entry.get("default_submodel")):
        errs.append("default_submodel must be a non-empty string")
    if has_eff and not _text(entry.get("default_effort")):
        errs.append("default_effort must be a non-empty string")
    if errs:
        return errs
    if not has_sub:
        return ["default_effort needs default_submodel"]
    if entry.get("interface") != "cli":
        return ["default_submodel is read only for desktop (CLI) agents"]
    subs = [s for s in (entry.get("submodels") or []) if isinstance(s, str)]
    if entry.get("cli_model") == AGENT_DEFAULT or subs == [AGENT_DEFAULT]:
        return ["default_submodel: this entry lets the agent pick its own model (agent-default)"]
    sub = str(entry["default_submodel"]).strip()
    if sub not in subs:
        return [f"default_submodel '{sub}' is not in submodels"]
    newer = _obj(entry.get("superseded_by")).get(sub)
    if newer:
        errs.append(f"default_submodel '{sub}' is superseded by '{newer}' — use the current build")
    if _obj(entry.get("billing_notes")).get(sub):
        errs.append(f"default_submodel '{sub}' has a billing note — a default must stay inside the plan quota")
    if has_eff:
        from backend.single import allowed_efforts, levels_hint, split_effort_suffix

        eff = str(entry["default_effort"]).strip()
        base, named = split_effort_suffix(sub)
        if named:
            errs.append("default_effort: the effort is part of the model name here — put it in default_submodel")
        else:
            levels = allowed_efforts(entry, base, harness_mode="inherit")
            if eff not in levels:
                errs.append(f"default_effort '{eff}' is not an effort '{sub}' takes ({levels_hint(levels)})")
    return errs


def manifest_problems(doc: dict[str, Any]) -> list[str]:
    """로스터 manifest 의 표지 검증 — `roster.validate_agent` 가 끝에 붙인다. 화면은 둘을 같이 쓰지 않지만 손으로 고친 파일을 막는다."""
    engine = _obj(doc.get("engine"))
    source = engine.get("model_source")
    if source is not None and source != CLI_SOURCE:
        # 스키마의 enum 과 같은 값만 — 손으로 고친 파일 · 옛 화면이 보낸 값을 조용히 저장하지 않는다(평가 O2)
        return [f"engine.model_source must be '{CLI_SOURCE}' (or left out for the catalog default)"]
    if source == CLI_SOURCE and _text(engine.get("submodel")):
        return ["engine.model_source 'cli' cannot be combined with engine.submodel — pick one"]
    return []


def raw_catalog() -> dict[str, dict[str, Any]]:
    """원본 `registry/models.json` 의 행(id → 행)에 모델 카탈로그를 입힌 것. `storage.list_models()` 가 아니다 — 발견 · 가용성 계산이
    없고, 게이트와 실행이 목록을 읽는 횟수(`test_chat_dials` 의 한 번)를 늘리지 않는다. 기본 칸은 저장 칸이라 원본으로 충분하고,
    모델 목록 · 강도는 카탈로그가 채운 칸이다(`entry_problems` 가 그 칸을 읽는다)."""
    from backend import atomic_io, model_catalog, storage

    p = storage.registry_dir() / "models.json"
    try:
        rows = json.loads(atomic_io.read_text(p))
    except (OSError, ValueError):
        return {}
    if not isinstance(rows, list):
        return {}
    return {r["id"]: r for r in model_catalog.project_rows(rows) if isinstance(r, dict) and isinstance(r.get("id"), str)}


def dials_for(transport: Optional[str], row: Optional[dict[str, Any]]) -> tuple[str, ...]:
    """그 전송로가 싣는 다이얼 — headless 는 둘 다(어댑터가 싣는다), pty 는 하네스 행의 가족이 실측으로 오른 것만."""
    if (transport or "headless") != "pty":
        return DIALS
    if not row:
        return ()
    from backend.terminal import hooks

    return hooks.pty_dials(row)


def node_carries(node: dict[str, Any], entry: Optional[dict[str, Any]]) -> tuple[str, ...]:
    """주 노드의 전송로가 싣는 다이얼. 행은 러너(`sessions.harness_row_for`)와 같은 조인 — 로스터 id → 카탈로그 id → 명령."""
    if (node.get("transport") or "headless") != "pty":
        return DIALS
    from backend import harness_catalog

    return dials_for("pty", harness_catalog.row_for(node.get("agent_ref"), (entry or {}).get("command")))


def fallback_terminal_row(entry: Optional[dict[str, Any]], row_for: Any = None) -> Optional[dict[str, Any]]:
    """PTY 노드의 폴백 후보가 띄울 TUI 행 — 후보의 **명령**으로 찾는다(2차 감사 V2-E-14). 띄울 argv 가 없거나 그 명령에 정확한
    답 리더가 없으면 None(= headless 로 내려가 다이얼을 다 싣는다, D116). 러너(`TeamRunner._fallback_row` — `row_for` 로 바꿔 끼울
    수 있는 `sessions.harness_row_for` 를 넘긴다)와 검증기의 폴백 WARNING 이 이 한 판정을 쓴다."""
    if not isinstance(entry, dict):
        return None
    if row_for is None:
        from backend import harness_catalog

        row = harness_catalog.row_for(None, entry.get("command"))
    else:
        row = row_for(None, entry)
    if not row or not row.get("launch"):
        return None
    from backend import answer_source

    command = row.get("detect") or (row.get("launch") or [None])[0]
    return row if answer_source.spec_for(None, command=command) is not None else None


def _fallback_carries(node: dict[str, Any], entry: Optional[dict[str, Any]]) -> tuple[str, ...]:
    """폴백 후보의 다이얼 — PTY 노드의 폴백은 후보의 **명령**으로 행을 찾는다(`TeamRunner._fallback_row`). 행이 없으면 실제로는
    headless 로 돌지만 여기서는 채우지 않는다(보수적 — 주 노드가 같은 모델이면 주 노드도 같은 행이라 키가 맞물린다)."""
    if (node.get("transport") or "headless") != "pty":
        return DIALS
    from backend import harness_catalog

    return dials_for("pty", harness_catalog.row_for(None, (entry or {}).get("command")))


def resolve(entry: Any, doc: Any, *, harness_mode: Optional[str], carries: tuple[str, ...] = DIALS,
            submodel: Optional[str] = None, effort: Optional[str] = None) -> dict[str, Any]:
    """화면이 말할 것 — 고르지 않은 칸이 실제로 무엇으로 도는가와 그 출처. `fill` 과 같은 규칙이다 — 고른 값도 로스터의 값도 그
    전송로가 싣는 다이얼(`carries`)일 때만 실린다(터미널 노드, Design §18 의 1 · 덧붙임 5).

    반환 `{submodel, model_from, effort, effort_from}` — 출처는 `picked`(노드 · 요청) · `agent`(로스터) · `catalog`(카탈로그 기본) ·
    `running`(격리 — 어댑터의 `cli_model` · `api.model`) · `none`(아무것도 안 실림, CLI 자기 설정)."""
    doc = _obj(doc)
    engine, harness = _obj(doc.get("engine")), _obj(doc.get("harness"))
    isolated = harness_mode != "inherit"
    marked = engine.get("model_source") == CLI_SOURCE
    dsub, deff = (None, None) if (isolated or marked) else catalog_default(entry)
    if _text(submodel) and (isolated or "model" in carries):
        sub, model_from = _text(submodel), "picked"
    elif _text(engine.get("submodel")) and (isolated or "model" in carries):
        sub, model_from = _text(engine.get("submodel")), "agent"
    elif isolated:
        sub = running_default(entry)
        model_from = "running" if sub else "none"
    elif dsub and "model" in carries:
        sub, model_from = dsub, "catalog"
    else:
        sub, model_from = None, "none"
    if _text(effort) and (isolated or "effort" in carries):
        eff, effort_from = _text(effort), "picked"
    elif _text(harness.get("effort")) and (isolated or "effort" in carries):
        eff, effort_from = _text(harness.get("effort")), "agent"
    elif deff and "effort" in carries and sub == dsub:
        eff, effort_from = deff, "catalog"
    else:
        eff, effort_from = None, "none"
    return {"submodel": sub, "model_from": model_from, "effort": eff, "effort_from": effort_from}


def _ended_row(ref: dict[str, Any], catalog: Mapping[str, dict[str, Any]]) -> bool:
    from backend import availability

    row = catalog.get(ref["id"]) if isinstance(ref.get("id"), str) else None
    return row is not None and availability.row_ended(row)


def _fill_ref(ref: Any, node: dict[str, Any], catalog: Mapping[str, dict[str, Any]]) -> Any:
    """폴백 사양 하나 — 주 노드와 같은 규칙으로 서브모델을 채운다(Design §2.4 (2)). `{id}` 폴백이 주 노드와 같은 기본으로 풀려
    러너의 `_fb_key` 가 같은 키를 보고 지금처럼 건너뛴다. 서브모델을 적은 폴백 · 티어 폴백은 그대로다. 새 dict 를 돌려준다."""
    if not isinstance(ref, dict) or not _text(ref.get("id")) or _text(ref.get("submodel")):
        return ref
    entry = catalog.get(str(ref["id"]).strip())
    sub, _eff = catalog_default(entry)
    if sub and "model" in _fallback_carries(node, entry):
        return {**ref, "submodel": sub}
    return ref


def _drop_uncarried(node: dict[str, Any], entry: Optional[dict[str, Any]], catalog: Mapping[str, dict[str, Any]]) -> None:
    """터미널 노드의 모델 · 강도 가운데 그 launch 가 싣지 않는 것을 뺀다 — 노드가 고른 것이든 로스터가 얹은 것이든(Design §18 의
    1 · 덧붙임 5). 남기면 기록(`model_resolution`) · 답 머리가 실리지 않는 이름을 말한다. 원본 구조의 노드 값은 그대로이고
    검증기가 WARNING 으로 알린다. headless 노드는 다이얼을 다 싣으므로 아무것도 빼지 않는다. 모델이 모두 끝난 행의 이름은 남긴다 -
    그 노드는 시작하지 않고, 빼면 시작 전의 거절이 적은 이름 대신 행의 기본 모델이 끝났다고 말한다."""
    if (node.get("transport") or "headless") != "pty":
        return
    carries = node_carries(node, entry)
    ref = node.get("model")
    if "model" not in carries and isinstance(ref, dict) and ref.get("submodel") and not _ended_row(ref, catalog):
        node["model"] = {k: v for k, v in ref.items() if k != "submodel"}
    if "effort" not in carries:
        node.pop("effort", None)


def fill(node: dict[str, Any], doc: dict[str, Any], catalog: Mapping[str, dict[str, Any]]) -> None:
    """평탄화한 agent 노드(overlay 뒤)의 빈 모델 · 강도를 카탈로그 기본으로 채운다 — 제자리 변경.

    아무것도 안 하는 경우: 격리 · raw(어댑터가 `cli_model`), 로스터 표지 `engine.model_source: "cli"`, 노드가 그 에이전트의 엔트리가
    아닌 모델을 가리킴(그 노드의 선택), 기본이 없는 엔트리, 그 전송로가 싣지 않는 다이얼(실측 전 PTY). 강도는 키가 **없을 때만** —
    `effort: null` 을 적은 노드(Del 의 실행체)는 '보내지 않음' 을 고른 것이다. 터미널 노드에서는 채우기 전에 launch 가 싣지 않는
    모델 · 강도를 출처와 상관없이 먼저 뺀다(`_drop_uncarried`)."""
    from backend.executor.adapters.isolation import INHERIT, harness_mode_of

    if harness_mode_of(node) != INHERIT:
        return
    engine = _obj(doc.get("engine"))
    if engine.get("model_source") == CLI_SOURCE:
        _drop_uncarried(node, catalog.get(_text(engine.get("model_id")) or _text(doc.get("id")) or ""), catalog)
        return
    own = _text(engine.get("model_id")) or _text(doc.get("id"))
    entry = catalog.get(own) if own else None
    _drop_uncarried(node, entry, catalog)
    ref = node.get("model")
    if isinstance(ref, dict) and ref.get("id") == own and entry is not None:
        carries = node_carries(node, entry)
        sub, eff = catalog_default(entry)
        if sub and "model" in carries and not _text(ref.get("submodel")):
            node["model"] = ref = {**ref, "submodel": sub}
        if eff and "effort" in carries and "effort" not in node and _text(ref.get("submodel")) == sub:
            node["effort"] = eff
    fallbacks = node.get("fallback_models")
    if isinstance(fallbacks, list) and fallbacks:
        node["fallback_models"] = [_fill_ref(r, node, catalog) for r in fallbacks]
