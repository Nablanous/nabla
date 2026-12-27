"""`registry/models.json` 을 시험이 읽는 한 길.

모델 목록 · 강도 · 단가 · 은퇴 표지의 정본은 `registry/model-catalog.json` 이고(`backend/model_catalog.py`), `models.json` 의 행은 실행 선언만
든다. 그래서 시험이 "이 행의 submodels" 를 보려면 원본 JSON 이 아니라 카탈로그를 입힌 행을 읽어야 한다 — 이 함수가 그 한 길이다. 가용성 ·
발견 계산은 없다(`storage.list_models()` 가 아니다). 사용자 끝점 파일(`config/model-endpoints.json`)은 읽지 않는다 — 시험은 내장 카탈로그만 본다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from _paths import REPO_ROOT


def load_models(registry: Optional[Path] = None) -> list[dict[str, Any]]:
    """`<registry>/models.json`(기본: 레포의 `registry/`) 행 + 내장 모델 카탈로그의 투영."""
    from backend import model_catalog

    reg = Path(registry) if registry is not None else REPO_ROOT / "registry"
    rows = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    return model_catalog.project_rows(rows, model_catalog.load(use_user=False))
