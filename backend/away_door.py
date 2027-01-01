"""본인의 다른 컴퓨터가 이 컴퓨터의 대화에 선 카드를 누르는 길(D886)들이 함께 쓰는 규칙. 길은 `away_agents`(에이전트) · `away_cards`(팀 · 도구 · 평가 · 능력 · 루틴 · 공급자) ·
`away_runs`(스웜 · 시험)이고, 모두 `own_computers.Door` 로만 닿는다.

- **부탁한 쪽은 승인한 그 컴퓨터뿐이다**(`asked_here`). 쓰기 바로 앞에서 승인을 다시 본다(`let_in`) - 저장하는 사이에 이 컴퓨터 앞의 사람이 거두었을 수 있다.
- **카드가 만드는 꼴만 받는다**(`expect`). 모르는 칸이 있거나 있어야 할 칸이 없으면 부탁한 쪽이 새 판이거나 카드가 아니다 - 말없이 버리거나 채워 저장하지 않는다.
- **카드에 필요한 것만 말한다**(`only` · `sayable`). 경로 · 명령 · 키 · 끝점 주소는 어떤 답에도 싣지 않는다.
"""
from __future__ import annotations

import asyncio
import contextvars
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from fastapi import HTTPException, Request

from backend import api_auth, api_refusals, ingress, model_catalog, skill_store, storage

NOWHERE = object()
_COUNTED = ("base_version", "version")            # 저장할 때마다 새로 매겨지는 판 번호(`builderDocs.js` 의 `SAVE_COUNTS`)
_MODEL = ("id", "interface", "provider", "cli_model", "model_disabled", "retire_after", "efforts", "submodels", "submodel_labels", "submodel_efforts", "submodel_ids",
          "submodel_variants", "superseded_by")
_line = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nabla-away-cards")


def asked_here(request: Request) -> ingress.Device:
    """부탁한 그 컴퓨터. 이 컴퓨터의 세션 · 토큰도, 에이전트와 비서의 연결도, 초대받은 사람도 이 길로는 아무것도 못 한다 - 이 컴퓨터의 카드는 제 라우트로 저장한다."""
    device = api_auth.own_device(request)
    if device is None:
        raise HTTPException(403, "Only your other computers can use this")
    return device


def let_in(device: ingress.Device) -> None:
    if not device.let_in():
        raise HTTPException(403, "Allow Remote access for this computer there first")


async def in_line(work: Callable[..., Any], *args: Any) -> Any:
    """저장과 견주기는 한 줄로 선다 - 저장하는 중에 끊긴 화면이 곧바로 물어도 그 저장이 끝난 뒤의 것을 듣는다."""
    return await asyncio.get_running_loop().run_in_executor(_line, contextvars.copy_context().run, work, *args)


# ── 받는 것 ───────────────────────────────────────────────────────────────────────────
def expect(value: Any, shape: Any) -> Any:
    """`value` 가 카드가 만드는 꼴인가. 아니면 옛 판이라 이 카드를 모른다고 답한다 - 그 글은 화면이 그대로 보인다. 이름이 `?` 로 끝나는 칸은 없어도 되고 나머지는 다 있어야 한다."""
    if not _fits(value, shape):
        raise api_refusals.Explained(409, "Update Nabla on that computer to use this card", {"code": "update_needed"})
    return value


def _fits(value: Any, shape: Any) -> bool:
    if isinstance(shape, dict):
        known = {name.removesuffix("?"): one for name, one in shape.items()}
        return isinstance(value, dict) and set(value) <= set(known) and all(name.endswith("?") or name in value for name in shape) and all(_fits(one, known[key]) for key, one in value.items())
    if isinstance(shape, list):
        return isinstance(value, list) and all(_fits(one, shape[0]) for one in value)
    if isinstance(shape, frozenset):
        return isinstance(value, str) and value in shape
    return isinstance(value, shape) and (shape is bool or not isinstance(value, bool))


def holds(saved: Any, planned: Any) -> bool:
    """저장된 것이 카드의 것 그대로인가 - 화면의 규칙(`builderDocs.js` 의 `holds`)과 같다."""
    if isinstance(planned, str):
        return isinstance(saved, str) and saved.strip() == planned.strip()
    if isinstance(planned, dict):
        return all(key in _COUNTED or holds(saved.get(key, NOWHERE) if isinstance(saved, dict) else NOWHERE, one) for key, one in planned.items())
    if isinstance(planned, list):
        return isinstance(saved, list) and len(saved) == len(planned) and all(map(holds, saved, planned))
    return isinstance(saved, bool) == isinstance(planned, bool) and saved == planned


# ── 말하는 것 ─────────────────────────────────────────────────────────────────────────
def only(row: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: row[key] for key in keys if key in row} if isinstance(row, dict) else {}


def sayable(value: Any) -> Any:
    """사람이 적은 모델 행에는 파일의 자리, 서버의 주소, 잘못 붙인 키가 들 수 있다 - 그런 글은 빼고 남은 것만."""
    if isinstance(value, str):
        return NOWHERE if value.lstrip()[:1] in ("/", "~") or "://" in value or skill_store.warnings_in(value) else value
    if isinstance(value, list):
        return [one for one in map(sayable, value) if one is not NOWHERE]
    if isinstance(value, dict):
        kept = {key: sayable(one) for key, one in value.items() if sayable(key) is not NOWHERE}
        return {key: one for key, one in kept.items() if one is not NOWHERE}
    return value


def key_name(row: Any) -> str | None:
    """모델 행이나 에이전트가 말하는 키의 이름 - 이름의 꼴이 아니면 값을 붙여 넣은 것일 수 있어 없는 것으로 본다."""
    name = row.get("api_key_env") if isinstance(row, dict) else None
    return None if model_catalog.env_name_problem(name) else name


def models(ids: set[str] | None = None) -> list[dict[str, Any]]:
    """카드가 모델의 이름과 강도를 읽는 이 컴퓨터의 모델 행들. 끝점 주소와 명령은 없고, 사람이 적은 칸은 `sayable` 이 거른다."""
    rows = storage.list_models() if ids is None else [row for row in storage.list_models() if row.get("id") in ids]
    return sayable([{**only(row, _MODEL), "dynamic_workflow": only(row.get("dynamic_workflow"), ("effort",)),
                     "api": {**only(row.get("api"), ("format", "model")), "api_key_env": key_name(row.get("api"))}} for row in rows])
