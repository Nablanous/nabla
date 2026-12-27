"""벤더의 로그인 토큰을 실은 요청은 다른 출처로 옮겨 가지 않는다. 가짜 벤더 둘(이 PC 의 빈 포트)로 재고, 진짜 자격과 바깥 네트워크는 쓰지 않는다.

urllib 은 리다이렉트를 따라가며 `Authorization` 을 새 주소에도 그대로 싣는다. 같은 출처 안의 이동은 전처럼 따라간다 - 벤더가 경로를 옮겨도 사용량이 보인다.
"""
from __future__ import annotations

import contextlib
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend import model_discovery, usage, usage_sources

TOKEN = "vendor-login-canary"
DOC = {"email": "kimi@example.com", "data": [{"id": "claude-example"}], "access_token": "fresh"}
# 봉인(`tests/conftest.py`)이 갈아 끼우기 전의 진짜 함수들
FETCH_MODELS, FETCH_EMAIL = model_discovery._fetch_claude_models, usage._fetch_kimi_profile_email


class Vendor:
    """요청을 적고, `/landed` 가 아닌 길은 `moved_to` 로 보내는 서버."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str | None]] = []
        self.moved_to = ""
        vendor = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                vendor.asked.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.dumps(DOC).encode() if self.path == "/landed" else b""
                self.send_response(200 if body else 302)
                if not body:
                    self.send_header("Location", vendor.moved_to)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = answer

            def log_message(self, *_args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def vendors(tmp_path, monkeypatch):
    with contextlib.ExitStack() as stack:
        home, elsewhere = Vendor(), Vendor()
        for server in (home, elsewhere):
            stack.callback(server.close)
        monkeypatch.setattr(usage, "_CLAUDE_USAGE_URL", home.url + "/usage")
        monkeypatch.setattr(usage, "_KIMI_USAGES_URL", home.url + "/usages")
        monkeypatch.setattr(usage, "_KIMI_ME_URL", home.url + "/me", raising=False)
        monkeypatch.setenv("KIMI_CODE_OAUTH_HOST", home.url)
        monkeypatch.setattr(model_discovery, "_CLAUDE_MODELS_URL", home.url + "/models")
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": TOKEN}}), encoding="utf-8")
        yield home, elsewhere


CALLS = {
    "claude_usage": lambda: usage._fetch_claude_usage(TOKEN),
    "kimi_usage": lambda: usage._fetch_kimi_usages(TOKEN),
    "kimi_refresh": lambda: usage._fetch_kimi_refresh(TOKEN),
    "claude_models": lambda: FETCH_MODELS(),
}


@pytest.mark.parametrize("name", sorted(CALLS))
def test_a_signed_in_request_stops_at_a_redirect_to_another_origin(vendors, name):
    home, elsewhere = vendors
    home.moved_to = elsewhere.url + "/landed"
    with pytest.raises(urllib.error.HTTPError) as refused:
        CALLS[name]()
    assert refused.value.code == 302
    assert len(home.asked) == 1 and elsewhere.asked == []                         # 토큰만이 아니라 요청 자체가 가지 않는다


@pytest.mark.parametrize("name", sorted(CALLS))
def test_a_move_within_the_same_origin_is_still_followed(vendors, name):
    home, elsewhere = vendors
    home.moved_to = "/landed"
    assert CALLS[name]()
    assert [path for path, _ in home.asked][-1] == "/landed" and elsewhere.asked == []


def test_the_kimi_profile_lookup_keeps_its_token_and_fails_quietly(vendors):
    home, elsewhere = vendors
    home.moved_to = elsewhere.url + "/landed"
    assert FETCH_EMAIL(TOKEN) is None and home.asked == [("/me", "Bearer " + TOKEN)] and elsewhere.asked == []
    home.moved_to = "/landed"
    assert FETCH_EMAIL(TOKEN) == DOC["email"]


@pytest.mark.parametrize("there", ["https://api.example.test:444/v1", "http://api.example.test/v1", "https://other.example.test/v1",
                                   "https://api.example.test.evil.test/v1", "https://api.example.test:port/v1"])
def test_another_scheme_host_or_port_is_another_origin(there):
    """`https` 의 443 은 적지 않아도 같은 출처이고, 앞부분만 같은 호스트나 `http` 로 내려간 주소는 아니다."""
    request = usage_sources.urllib.request.Request("https://api.example.test/v1/models", headers={"Authorization": "Bearer " + TOKEN})
    handler = usage_sources._SameOrigin()
    assert handler.redirect_request(request, None, 302, "Found", {}, there) is None
    kept = handler.redirect_request(request, None, 302, "Found", {}, "https://API.example.test:443/v2/models")
    assert kept is not None and kept.get_header("Authorization") == "Bearer " + TOKEN
