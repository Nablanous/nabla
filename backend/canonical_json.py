"""서명 · 검증이 같은 바이트를 보게 하는 JSON 의 정규 꼴 한 함수 - 키 정렬, 공백 없는 구분자, UTF-8(ASCII 로 바꾸지 않는다), NaN 거절.

라이선스를 서명하는 쪽(`scripts/license_issue.py`, 저장소 밖 열쇠)과 검증하는 쪽(비공개 `backend/tenancy_license.py`)이 이 한 함수를 부른다 - 둘이 따로 적으면
한 글자의 차이로 모든 라이선스가 invalid 가 된다. 이 모듈은 라이선스를 모른다: 파일을 읽지도, 열쇠를 들지도 않는다(공개 코어는 라이선스 파일을 읽지 않는다 - 멀티플레이어 PRD §10.3).
"""
from __future__ import annotations

import json
from typing import Any


def dumps(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
