"""시험 준비 도구 — 저장된 팀의 `meta.status` 만 바꿔 다시 저장한다(사람이 팀을 고친 것처럼 보이게 하는 자리).

옛 `storage.promote_structure` 의 본문을 그대로 옮겼다. 그 함수를 부르던 것은 `POST /api/structures/{structure_id}/promote`
라우트와 시험 셋뿐이었고 라우트가 없어지면서 제품 코드에서 빠졌다. 저장은 지금 판(`base_version`)을 들고 `storage.save_structure`
를 지나므로 검증 · 판 대조 · 원자 쓰기는 제품 길 그대로다.
"""
from __future__ import annotations

import json
from typing import Any

from backend import repository_edit, storage

STATUSES = ("draft", "testing", "verified")


def set_status(structure_id: str, status: str) -> dict[str, Any]:
    """`structure_id` 의 `meta.status` 를 `status` 로 바꿔 저장하고 저장본을 돌려준다. 없는 팀은 KeyError, 모르는 상태는 ValueError."""
    if status not in STATUSES:
        raise ValueError(f"Invalid status: {status}")
    src = storage.get_structure(structure_id)
    if src is None:
        raise KeyError(structure_id)
    base_version = repository_edit.version_of(src)
    src = json.loads(json.dumps(src))
    src["meta"]["status"] = status
    return storage.save_structure(src, base_version=base_version)
