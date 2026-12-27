"""기존 statusLine 스크립트에서 선택적으로 호출하는 한도 전달기. 설정 파일은 수정하지 않는다.

https://code.claude.com/docs/en/statusline 의 stdin JSON에서 한도만 고른다.
stdout·stderr에는 아무것도 쓰지 않으며 실패해도 원래 statusLine을 방해하지 않는다.
"""
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def forward(data):
    limits = data.get("rate_limits")
    if not isinstance(limits, dict):
        return
    safe = {k: {f: v.get(f) for f in ("used_percentage", "resets_at")}
            for k, v in limits.items() if k in ("five_hour", "seven_day") and isinstance(v, dict)}
    if not safe:
        return
    base = os.environ.get("NABLA_API_URL") or "http://127.0.0.1:8000"
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1") or parsed.username or parsed.password:
        return
    root = Path(os.environ.get("NABLA_ROOT") or Path(__file__).resolve().parent.parent)
    api_token = os.environ.get("NABLA_API_TOKEN") or (root / "config" / "api-token").read_text(encoding="utf-8").strip()
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    creds = json.loads((home / ".credentials.json").read_text(encoding="utf-8"))
    token = (creds.get("claudeAiOauth") or {}).get("accessToken")
    if not isinstance(token, str):
        return
    body = {"rate_limits": safe, "credential_fingerprint": hashlib.sha256(token.encode()).hexdigest()}
    req = urllib.request.Request(base.rstrip("/") + "/api/usage/claude-rate-limits",
                                 data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + api_token,
                                 "Content-Type": "application/json"})
    # 리디렉션 뒤의 다른 호스트로 토큰을 보내지 않는다.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    with urllib.request.build_opener(NoRedirect).open(req, timeout=1) as response:
        response.read(1024)


if __name__ == "__main__":
    try:
        forward(json.loads(sys.stdin.read(256 * 1024)))
    except Exception:
        pass
