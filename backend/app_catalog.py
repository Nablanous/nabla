"""공식 MCP 앱의 읽기 전용 카탈로그(D500).

서버 선언과 설치 안내는 데이터일 뿐이다. 설치·검색·키링·앱 접속 없이
같은 패키지의 JSON만 읽으며, 반환값은 호출마다 독립된 사본이다.
scopes는 제공자가 문서화한 인증 범위이고 도구 묶음·읽기 전용 정책과는 다르다.
빈 scopes는 좁은 권한을 보장한다는 뜻이 아니라 별도 범위를 선언하지 않는다는 뜻이다.
`native` 는 같은 앱을 에이전트 자기 설정에 넣는 공식 경로의 서버 선언이고(`native_apps` 가 검증하며 읽는다),
없으면(null) `native_unavailable` 이 화면에 나가는 까닭이다. `native.families` 로 일부 하네스에만 낼 때도 나머지 하네스의 까닭이다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEVELOPER = "Developer"
PRODUCTIVITY = "Productivity"
DATA = "Data"
BROWSER_AND_FILES = "Browser & files"
MEDIA = "Media"
CATEGORIES = (DEVELOPER, PRODUCTIVITY, DATA, BROWSER_AND_FILES, MEDIA)
CATALOG_PATH = Path(__file__).with_suffix(".json")


def list_apps(category: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
    """분류와 검색어를 함께 적용한다. 검색은 대소문자를 가리지 않는 부분 일치다."""
    doc = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    rows = doc["apps"]
    selected = (category or "").strip().casefold()
    needle = (query or "").strip().casefold()
    return [
        row for row in rows
        if (selected in ("", "all") or row["category"].casefold() == selected)
        and (not needle or needle in " ".join(
            row[field] for field in ("id", "name", "description", "category")
        ).casefold())
    ]


def get(app_id: str) -> dict[str, Any] | None:
    """정확히 일치하는 앱 id를 찾는다. 알 수 없는 id면 None이다."""
    return next((row for row in list_apps() if row["id"] == app_id), None)
