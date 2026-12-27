"""다리가 특화 에이전트에 붙일 수 있는 앱을 찾는 한 자리(D861) - 카탈로그와, 목록 가운데 읽기만 하는 권한을 확인한 앱이다.

- 카탈로그(`app_catalog`)의 앱은 그 줄 그대로다.
- 목록(`app_directory`, D727)의 줄에는 무슨 권한을 청할지가 없다. 만든 곳이 "읽기만 한다" 고 적은 권한을 그 문장과 함께 `app_read_only.json` 에 적어 둔 앱만
  카탈로그의 꼴로 입혀 내놓는다. 이 앱들은 어느 자리에서나 읽기로만 붙는다(`reads_only`) - 쓰는 권한을 청하지 않으므로 받은 토큰으로는 쓸 수 없다.
- 입히지 않는 앱은 전처럼 설치된 에이전트에만 붙는다: 목록의 주소가 확인한 주소와 다른 앱, 만든 곳이 받는 에이전트를 정해 둔 앱, 쓸 때마다 사람의 크레딧이 나가는 앱.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend import app_catalog, app_directory

PATH = Path(__file__).with_name("app_read_only.json")
READS_ONLY = "Specialized agents can only read from this app"


def _checked() -> dict[str, dict[str, Any]]:
    return {app["id"]: app for app in json.loads(PATH.read_text(encoding="utf-8"))["apps"]}


def _dressed(row: dict[str, Any], checked: dict[str, dict[str, Any]]) -> dict[str, Any]:
    found, native = checked.get(row["id"]), row["native"]
    if found is None or found["url"] != native["server"]["url"] or native["families"] is not None or row["safety"]["paid"]:
        return row
    scopes = found["scopes"]
    return {**row, "available": True, "unavailable_reason": None, "reads_only": True, "network": True, "safety": {**row["safety"], "read_only": True},
            "server": {"transport": "http", "url": found.get("read_only_url", found["url"]), "secret_headers": ["Authorization"],
                       **({"resource": found["resource"]} if "resource" in found else {})},
            "scopes": [*scopes], "default_scopes": [*scopes], "read_only": {"mode": "scopes", "scopes": [*scopes]}}


def directory() -> list[dict[str, Any]]:
    """목록의 모든 앱 - 다리가 붙일 수 있는 것은 입힌 꼴이고 나머지는 목록의 꼴 그대로다."""
    checked = _checked()
    return [_dressed(row, checked) for row in app_directory.list_apps()]


def list_apps() -> list[dict[str, Any]]:
    """다리가 아는 앱 전부 - 카탈로그가 먼저다."""
    return [*app_catalog.list_apps(), *(row for row in directory() if row["available"])]


def get(app_id: str) -> dict[str, Any] | None:
    return app_catalog.get(app_id) or next((row for row in directory() if row["available"] and row["id"] == app_id), None)
