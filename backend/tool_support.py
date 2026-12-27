"""API 의 모델이 도구를 쓸 줄 아는가(D799) — 모르는 모델에 도구를 실은 요청은 통째로 거절된다.

OpenRouter 는 모델 목록에 적어 준다. 하루 한 번 받아 두는 그 목록(`profile_sources`)만 읽고 새로 묻지 않는다. 목록에 없거나 다른 회사의 모델이면 안다고 치고 실어
보내며, 도구 때문에 거절한 모델은 한동안 기억해 단계마다 헛걸음하지 않는다. 기억은 이 프로세스에만 있다 — 서버가 다시 뜨면 한 번 더 물어본다.
"""
from __future__ import annotations

import time

REFUSED_FOR = 6 * 3600.0
_refused: dict[tuple[str, str], float] = {}


def refused(base_url: str, model: str) -> None:
    """이 모델이 도구를 실은 요청을 거절했고, 도구 없이는 답했다."""
    _refused[(base_url, model)] = time.monotonic()


def worth_trying(provider: str | None, base_url: str, model: str) -> bool:
    """도구를 실어 보낼 만한가 — 파일을 읽으므로 이벤트 루프 밖에서 부른다."""
    at = _refused.get((base_url, model))
    if at is not None and time.monotonic() - at < REFUSED_FOR:
        return False
    return provider != "openrouter" or _listed(model) is not False


def _listed(model: str) -> bool | None:
    """OpenRouter 의 목록이 그 모델에 도구가 있다고 적었는가, 모르면 None. `:nitro` 같은 꼬리는 목록에 없어 떼고도 찾는다."""
    from backend import profile_sources

    rows = {row.get("id"): row for row in (profile_sources.shared_cache("openrouter") or {}).get("models") or [] if isinstance(row, dict)}
    row = rows.get(model) or rows.get(model.partition(":")[0]) or {}
    return row.get("tools")
