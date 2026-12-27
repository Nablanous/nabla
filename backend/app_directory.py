"""카탈로그(`app_catalog`)에 없는 공식 앱의 목록(D727).

발행사가 직접 운영하고 미리 등록하지 않아도 로그인되는 서버를 사람이 하나씩 확인해 싣는다. 공개 레지스트리를 검색하지 않는다 - 이름만 같은
다른 회사의 서버가 함께 나온다. 이 앱들은 설치된 에이전트의 자기 설정(`native_apps`)으로 연결한다. 특화 에이전트에는 읽기만 하는 권한을 확인한
앱만 붙는다(`app_sources`, D861).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PATH = Path(__file__).with_suffix(".json")
INSTALLED_ONLY = "Works with installed agents, like Claude Code"


def _row(app: dict[str, Any], checked: str) -> dict[str, Any]:
    agents = app.get("agents")
    return {
        "id": app["id"], "name": app["name"], "description": app["description"], "category": app["category"], "capabilities": app["tags"],
        "docs_url": app["docs"], "verified_at": app.get("checked", checked), "transport": "http", "credential": "oauth_dcr",
        "available": False, "unavailable_reason": INSTALLED_ONLY, "safety": {"paid": app.get("paid", False)},
        "native": {"server": {"transport": "http", "url": app["url"]}, "sign_in": True, "docs": [app["docs"]],
                   "families": {family: {} for family in agents} if agents else None},
        "native_unavailable": f"{app['name']} doesn't work with this agent yet" if agents else None,
    }


def list_apps() -> list[dict[str, Any]]:
    doc = json.loads(PATH.read_text(encoding="utf-8"))
    return [_row(app, doc["checked"]) for app in doc["apps"]]


def get(app_id: str) -> dict[str, Any] | None:
    return next((row for row in list_apps() if row["id"] == app_id), None)
