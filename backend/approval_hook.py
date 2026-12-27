"""Claude PreToolUse 승인 다리. -I 실행을 위해 stdlib만 쓰며 허락은 빈 출력이다."""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


UNAVAILABLE = "Nabla approval server is unavailable."
DECLINED = "The person declined this action in Nabla."
TOO_LONG = "This is too long for Nabla to ask the person about (over 16 KB). Write long text to a file first, or split it into smaller steps."
LIMIT = 16384               # 서버가 받는 인자의 바이트 수(`approvals_api.ActionBody`)
AWAY = 60                   # 답을 기다리는 동안 서버가 이만큼(초) 말이 없으면 거절한다. 바쁜 한때의 느린 응답은 견딘다
# 서버의 판정이 읽는 칸(`approval_actions.py`). 어디에 있든 줄이지 않는다
JUDGED = frozenset({"command", "cmd", "shell_command", "script", "path", "file", "file_path", "filepath", "filename", "notebook_path",
                    "directory", "cwd", "target_path", "url", "uri", "endpoint"})
SHORTER = ((4000, 100), (1000, 50), (200, 20), (40, 5), (40, 1))       # 넘칠 때 남기는 것: 글 하나의 글자 수, 목록 하나의 줄 수


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                     "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def size(tool_input: dict) -> int:
    return len(json.dumps(tool_input, ensure_ascii=False).encode("utf-8", "replace"))


def judged(value):
    """판정이 읽는 칸만 남긴다."""
    if isinstance(value, dict):
        kept = {key: item if isinstance(item, str) and key.lower() in JUDGED else judged(item) for key, item in value.items()}
        return {key: item for key, item in kept.items() if item}
    if isinstance(value, list):
        return [item for item in map(judged, value[:100]) if item]
    return None


def first_part(text: str, chars: int) -> str:
    """긴 글의 앞부분과 뺀 글자 수. 잘린 낱말은 버린다: 반쪽 열쇠는 거름망이 알아보지 못한다."""
    if len(text) <= chars + 40:
        return text
    head = re.sub(r"[!-~]{1,200}\Z", "", text[:chars])
    return f"{head}… ({len(text) - len(head):,} more characters)"


def shorter(value, chars: int, rows: int):
    """긴 글과 긴 목록의 앞부분만 남기고, 줄인 자리에 얼마를 뺐는지 적는다."""
    if isinstance(value, str):
        return first_part(value, chars)
    if isinstance(value, dict):
        return {key: item if isinstance(item, str) and key.lower() in JUDGED else shorter(item, chars, rows) for key, item in value.items()}
    if isinstance(value, list):
        rest = [item for item in map(judged, value[rows:100]) if item]
        left = [f"… ({len(value) - rows:,} more)"] if len(value) > rows else []
        return [shorter(item, chars, rows) for item in value[:rows]] + rest + left
    return value


def fit(arguments: dict):
    """서버가 받는 크기로 줄인다. 판정이 읽는 칸만으로도 넘치면 None 이다."""
    if size(arguments) <= LIMIT:
        return arguments
    for chars, rows in SHORTER:
        smaller = shorter(arguments, chars, rows)
        if size(smaller) <= LIMIT:
            return smaller
    smaller = {**judged(arguments), "…": "Too long to show in full"}
    return smaller if size(smaller) <= LIMIT else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # 루프백 서버가 돌려준 외부 주소에도 키를 보내지 않는다.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main() -> int:
    try:
        # -I는 PYTHONIOENCODING도 무시한다. Windows 로캘과 무관하게 벤더의 UTF-8 JSON을 읽는다.
        body = json.load(sys.stdin.buffer)
        if (not isinstance(body, dict) or not isinstance(body.get("tool_name"), str)
                or not body["tool_name"] or not isinstance(body.get("tool_input"), dict)
                or not isinstance(body.get("tool_use_id"), str)
                or (body.get("agent_id") is not None and not isinstance(body["agent_id"], str))):
            raise ValueError("Invalid hook input")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        print("Invalid Nabla approval hook input.", file=sys.stderr)
        return 2

    key, base = os.environ.get("NABLA_APPROVAL_KEY"), os.environ.get("NABLA_API_BASE", "")
    try:
        address = urllib.parse.urlsplit(base)
        if (not key or address.scheme != "http" or address.hostname not in {"127.0.0.1", "localhost", "::1"}
                or address.username is not None or address.password is not None
                or address.path not in {"", "/"} or address.query or address.fragment):
            deny(UNAVAILABLE)
            return 0
        # 포트 검증도 요청 전에 끝낸다.
        address.port
    except ValueError:
        deny(UNAVAILABLE)
        return 0

    base = base.rstrip("/")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(path: str, payload=None):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace") if payload is not None else None      # 깨진 글자 하나로 못 묻지 않는다
        req = urllib.request.Request(base + path, data=data,
                                     headers={"X-Nabla-Approval-Key": key, "Content-Type": "application/json"})
        with opener.open(req, timeout=3) as response:
            result = json.loads(response.read(65536))
        if not isinstance(result, dict):
            raise ValueError("Invalid approval response")
        return result

    try:
        tool_input = fit(body["tool_input"])
        if tool_input is None:
            deny(TOO_LONG)
            return 0
        result = request("/api/approvals", {"action": {"source": "claude", "tool": body["tool_name"],
                         "tool_input": tool_input}, "agent_ref": body.get("agent_id")})
        if result.get("state") == "pending":
            ident, expires = result["id"], result["expires_at"]
            if (not isinstance(ident, str) or len(ident) != 32 or any(c not in "0123456789abcdef" for c in ident)
                    or not isinstance(expires, (int, float)) or isinstance(expires, bool) or not math.isfinite(expires)):
                raise ValueError("Invalid approval deadline")
            heard = time.monotonic()
            deadline = heard + max(0, expires - time.time())
            while result.get("state") == "pending":
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    deny(DECLINED + " (timed out)")
                    return 0
                time.sleep(min(0.5, remaining))
                try:
                    result, heard = request("/api/approvals/" + ident), time.monotonic()
                except OSError as exc:
                    gone = isinstance(exc, urllib.error.HTTPError) and exc.code < 500       # 서버가 이 물음을 모른다고 답했다
                    if gone or time.monotonic() - heard > AWAY:
                        raise
        if result.get("state") != "allowed":
            deny(DECLINED + (" (timed out)" if result.get("state") == "expired" else ""))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        deny(UNAVAILABLE)
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("Nabla approval hook failed.", file=sys.stderr)
        sys.exit(2)
