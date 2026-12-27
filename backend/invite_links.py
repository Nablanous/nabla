"""일회용 초대 링크의 값 검증. 원문은 발급 응답과 로그인 시작 본문에서만 쓰고 해시만 보관한다."""
from __future__ import annotations

import hashlib
import re
import secrets

TOKEN = re.compile(r"niv_[A-Za-z0-9_-]{43}")
ID = re.compile(r"inv_[0-9a-f]{32}")
DIGEST = re.compile(r"[0-9a-f]{64}")
DEFAULT_DAYS = 7
MAX_DAYS = 7
OWNER_HOURLY_LIMIT = 10
EMAIL_DAILY_LIMIT = 3


def issue() -> str:
    return "niv_" + secrets.token_urlsafe(32)


def digest(token: object) -> str | None:
    if not isinstance(token, str) or TOKEN.fullmatch(token) is None:
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def public(invite_id: str, rec: dict) -> dict:
    """목록에는 토큰과 해시가 없고, 폐기 상태도 원문 없이 판정할 수 있다."""
    row = {"id": invite_id, **{key: rec.get(key) for key in ("access_role", "email", "created_at", "expires_at", "used_at", "revoked_at")}}
    if "project_scope" in rec:
        row["project_scope"] = dict(rec["project_scope"])
    return row
