"""model_ref({"id"} 또는 {"tier"}) → 실제 모델 해석.

규칙(docs/decisions D11):
  - id 가 있으면 id 우선(tier 무시).
  - tier 만 있으면 해당 티어 모델 풀에서 라운드로빈(v0).
  - 매칭 모델이 없으면 예외(실행 불가).
"""
from __future__ import annotations

from typing import Any


class ModelResolutionError(Exception):
    pass


def with_virtual_models(structure: dict[str, Any], models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`models` 에 **모델 행이 없는 pty 에이전트**의 가상 항목을 얹은 목록 (D153).

    구조의 노드 중 `agent_ref` 가 가리키는 로스터 에이전트가 `roster.virtual_model_entry` 를 내고, 노드의 `model.id` 가 그 id 이고,
    `models` 에 같은 id 가 없을 때만 더한다 — 있으면 저장된 행이 정본이다. 더할 것이 없으면 **받은 목록을 그대로** 돌려준다(같은
    객체 — 호출부가 쥔 목록이 바뀌지 않는다). 로스터를 못 읽어도 러너는 서야 하므로(`_session_for` 와 같은 관용) 그 노드는 건너뛴다.
    """
    from backend import roster              # 지연 — roster→storage→validator 순환 회피

    have = {m.get("id") for m in models if isinstance(m, dict)}
    extra: list[dict[str, Any]] = []
    for n in (structure.get("graph") or {}).get("nodes") or []:
        aid = n.get("agent_ref")
        mid = (n.get("model") or {}).get("id") if isinstance(n.get("model"), dict) else None
        if not aid or not mid or mid in have:
            continue
        try:
            doc = roster.get_agent(str(aid))
        except (KeyError, ValueError, OSError):
            continue
        entry = roster.virtual_model_entry(doc)
        if entry is not None and entry["id"] == mid:
            extra.append(entry)
            have.add(mid)
    return [*models, *extra] if extra else models


class ModelResolver:
    def __init__(self, models: list[dict[str, Any]]):
        self.models = models
        self.by_id = {m["id"]: m for m in models}
        self._tier_cursor: dict[str, int] = {}

    @staticmethod
    def _avail(m: dict[str, Any]) -> bool:
        return m.get("available", True) is not False

    def resolve(self, model_ref: dict[str, Any]) -> dict[str, Any]:
        """model_ref 를 models.json 엔트리로 해석해 반환."""
        if model_ref.get("id"):
            mid = model_ref["id"]
            entry = self.by_id.get(mid)
            if entry is None:
                raise ModelResolutionError(f"Model id '{mid}' is not in the registry")
            return entry

        tier = model_ref.get("tier")
        pool = [m for m in self.models if m.get("tier") == tier]
        if not pool:
            raise ModelResolutionError(f"No model matches tier '{tier}'")
        avail = [m for m in pool if self._avail(m)]
        if avail:
            return self._round_robin(tier, avail)
        # 티어에 available 모델이 없음(예: mid 티어 전부 다운) → 전체 available 로 폴백
        fallback = [m for m in self.models if self._avail(m)]
        if not fallback:
            raise ModelResolutionError(f"No available model in tier '{tier}' or anywhere else")
        return self._round_robin(f"__fallback_{tier}", fallback)

    def _round_robin(self, key: str, pool: list[dict[str, Any]]) -> dict[str, Any]:
        idx = self._tier_cursor.get(key, 0)
        entry = pool[idx % len(pool)]
        self._tier_cursor[key] = idx + 1
        return entry
