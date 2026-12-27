"""브라우저발 요청 차단(D117) — Host 허용목록과 교차 출처 거절.

감사 S-1(2026-09-25): 백엔드에 Host·Origin 검사가 없어서 (1) 악성 페이지의 multipart·본문 없는 POST 가 preflight
없이 상태를 바꾸는 라우트에 닿았고(번들 가져오기로 팀·모델 카탈로그 오염), (2) DNS rebinding 으로 같은 출처가 되면
전 API 를 읽고 쓸 수 있었다. 이것은 인증이 아니다 — Origin 없는 CLI·curl·rocket-designer 는 그대로 통과해야 한다.
"""
from __future__ import annotations

import io
import os
import json
import shutil
import zipfile

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import http_guard
from backend.main import ALLOWED_ORIGINS, create_app

from _paths import REPO_ROOT


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.fixture
def client(root):
    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


# ── Host 허용목록(DNS rebinding) ─────────────────────────────────────
@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "[::1]:8000", "LOCALHOST:8001"])
def test_loopback_hosts_pass(client, host):
    assert client.get("/health", headers={"Host": host}).status_code == 200


def test_rebound_domain_is_rejected(client):
    r = client.get("/api/structures", headers={"Host": "attacker.example:8000"})
    assert r.status_code == 403
    assert r.json() == {"detail": "Host not allowed"}


def test_extra_hosts_come_from_env(client, monkeypatch):
    monkeypatch.setenv(http_guard.HOSTS_ENV, "my-pc, my-pc.tail0000.ts.net")
    assert client.get("/health", headers={"Host": "my-pc:5173"}).status_code == 200
    assert client.get("/health", headers={"Host": "testserver"}).status_code == 403


def test_websocket_with_foreign_host_is_closed_before_accept(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/runs/nope/stream", headers={"Host": "attacker.example"}) as ws:
            ws.receive_json()
    assert exc.value.code == 1008


# ── Origin(CSRF) ─────────────────────────────────────────────────────
# 상태를 바꾸는 가벼운 POST 하나 - 이 시험 뿌리에 읽음 표시만 적는다(옛 예시였던 `POST /api/chat/sessions` 는 D651 3단계에 걷혔다)
SEEN = ("/api/session-state/seen", {"key": "chat:guard-check"})


def test_state_change_from_foreign_origin_is_rejected(client):
    r = client.post(SEEN[0], json=SEEN[1], headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert r.json() == {"detail": "Cross-origin request blocked"}


def test_multipart_upload_from_foreign_origin_writes_nothing(client, root):
    r = client.post("/api/uploads", files={"file": ("a.txt", b"x", "text/plain")},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert not (root / "runs" / "uploads").exists() or not any((root / "runs" / "uploads").iterdir())


def test_bundle_import_from_foreign_origin_is_rejected(client, root):
    before = (root / "registry" / "models.json").read_text(encoding="utf-8")
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 1}))
        z.writestr("structure.json", json.dumps({"meta": {"id": "x"}}))
    r = client.post("/api/structures/import?on_conflict=overwrite",
                    files={"file": ("b.nabla.zip", bio.getvalue(), "application/zip")},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert (root / "registry" / "models.json").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_allowed_origins_pass(client, origin):
    assert client.post(SEEN[0], json=SEEN[1], headers={"Origin": origin}).status_code == 200


def test_no_origin_passes_cli_and_curl(client):
    """Origin 을 안 붙이는 클라이언트(CLI·curl·rocket-designer)는 통과한다 — 막으면 로컬 도구가 깨진다."""
    assert client.post(SEEN[0], json=SEEN[1]).status_code == 200


def test_cross_site_subresource_without_origin_is_rejected(client):
    """img·script 의 no-cors GET 은 Origin 을 안 붙인다 — Fetch Metadata 로 가린다."""
    r = client.get("/api/registry/providers", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert client.get("/api/registry/providers", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


@pytest.fixture
def consent_client(root):
    return TestClient(create_app(remote_oauth=True), base_url="http://127.0.0.1:8000")


NAVIGATION = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


@pytest.mark.parametrize("path", ["/api/mcp-oauth/consent", "/api/mcp-oauth/requests/synthetic-ticket", "/api/mcp-oauth/public/consent",
                                  "/api/mcp-oauth/public/consent-callback"])
def test_no_mcp_consent_path_is_a_cross_site_document_exception(consent_client, path):
    """원격 MCP 의 동의 화면은 이 PC 의 화면이 아니라 게이트웨이의 공개 이름에 있다(D553) - 백엔드는 그 어느 경로의 교차 사이트 문서 이동도 받지 않는다."""
    response = consent_client.get(path, params={"ticket": "synthetic-ticket"}, headers=NAVIGATION)
    assert response.status_code == 403 and response.json() == {"detail": "Cross-site request blocked"}
    assert not http_guard.oauth_document_navigation(method="GET", path=path, fetch_mode="navigate", fetch_dest="document")


@pytest.mark.parametrize("method,path,mode,dest", [
    ("POST", "/api/auth/callback", "navigate", "document"),
    ("HEAD", "/api/auth/callback", "navigate", "document"),
    ("PUT", "/api/auth/callback", "navigate", "document"),
    ("PATCH", "/api/auth/callback", "navigate", "document"),
    ("DELETE", "/api/auth/callback", "navigate", "document"),
    ("GET", "/api/auth/callback", "cors", "empty"),
    ("GET", "/api/auth/callback", "cors", "document"),
    ("GET", "/api/auth/callback", "navigate", "iframe"),
    ("GET", "/api/auth/callback", "navigate", "frame"),
    ("GET", "/api/auth/callback", "no-cors", "image"),
    ("GET", "/api/auth/callback", "no-cors", "script"),
    ("GET", "/api/auth/callback", "navigate", None),
    ("GET", "/api/auth/callback", None, "document"),
    ("GET", "/api/auth/callback", None, None),
    ("GET", "/api/auth/callback/", "navigate", "document"),
    ("GET", "/api/auth/callback-extra", "navigate", "document"),
    ("GET", "/api/mcp-oauth/public/authorize", "navigate", "document"),
    ("GET", "/api/mcp-oauth/context", "navigate", "document"),
    ("GET", "/api/structures", "navigate", "document"),
])
def test_the_login_callback_navigation_exception_stays_narrow(consent_client, method, path, mode, dest):
    headers = {"Sec-Fetch-Site": "cross-site"}
    if mode is not None:
        headers["Sec-Fetch-Mode"] = mode
    if dest is not None:
        headers["Sec-Fetch-Dest"] = dest
    response = consent_client.request(method, path, headers=headers)
    assert response.status_code == 403
    if method != "HEAD":
        assert response.json() == {"detail": "Cross-site request blocked"}


@pytest.mark.parametrize("extra,detail", [
    ({"Host": "evil.example"}, "Host not allowed"),
    ({"Origin": "https://evil.example"}, "Cross-origin request blocked"),
])
def test_the_login_callback_navigation_keeps_host_and_origin_checks(consent_client, extra, detail):
    response = consent_client.get("/api/auth/callback", headers={**NAVIGATION, **extra})
    assert response.status_code == 403
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize("headers", [{"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"}])
def test_custom_provider_probe_is_not_reachable_cross_site(client, monkeypatch, headers):
    """`custom` 프리셋은 임의 호스트로 `GET <url>/models` 를 보낸다(감사 S-20·어댑터 A-22) — 남의 페이지가 이 GET 으로
    내부망을 두드리지 못해야 한다. 판정은 요청이 나가기 **전**이다(프록시 함수가 불리지 않는다)."""
    from backend import providers_api

    calls: list = []
    monkeypatch.setattr(providers_api, "list_models", lambda *a, **k: calls.append((a, k)) or {"ok": True, "models": []})
    r = client.get("/api/registry/providers/custom/models", params={"base_url": "http://10.0.0.1:8080/v1"},
                   headers=headers)
    assert r.status_code == 403 and calls == []
    assert client.get("/api/registry/providers/custom/models",
                      params={"base_url": "http://10.0.0.1:8080/v1"}).status_code == 200    # Origin 없는 로컬 도구는 된다


def test_preflight_is_left_to_cors(client):
    r = client.options("/api/chat/sessions", headers={
        "Origin": ALLOWED_ORIGINS[0], "Access-Control-Request-Method": "POST"})
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == ALLOWED_ORIGINS[0]


def test_guard_shares_the_origin_list_object():
    """CORS·WS·가드가 같은 목록을 본다 — 갈라지면 한쪽만 잠긴 구멍이 생긴다(test_ws_origin 과 같은 원칙)."""
    app = create_app()
    guard = [m for m in app.user_middleware if m.cls is http_guard.BrowserGuard]
    assert guard and guard[0].kwargs["allowed_origins"] is ALLOWED_ORIGINS


def test_dev_origins_can_be_dropped():
    """데스크톱 셸은 `NABLA_DEV_ORIGINS=0` 으로 기본 5173 둘을 뺀다(D146) — env 의 출처는 더하기만 해서, 빼지 않으면 다른 프로젝트의
    vite dev 서버 페이지가 설치본 백엔드에 쓰기와 터미널 WS 로 닿는다. 계산은 목록 처음 모양 하나뿐이고 모듈의 목록 객체는 그대로다."""
    own = "http://127.0.0.1:47218,http://localhost:47218"
    assert http_guard._initial_origins({"NABLA_DEV_ORIGINS": "0", "NABLA_ALLOWED_ORIGINS": own}) == own.split(",")
    assert http_guard._initial_origins({"NABLA_ALLOWED_ORIGINS": own}) == [*http_guard.DEV_ORIGINS, *own.split(",")]
    assert http_guard._initial_origins({}) == list(http_guard.DEV_ORIGINS)            # 상주 · 개발 — 지금과 같다
    assert http_guard._initial_origins({"NABLA_DEV_ORIGINS": "1"}) == list(http_guard.DEV_ORIGINS)
    assert http_guard.ALLOWED_ORIGINS is ALLOWED_ORIGINS


# ── 판정 함수 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("value, name", [
    ("127.0.0.1:8000", "127.0.0.1"), ("[::1]:8000", "::1"), ("LocalHost.", "localhost"),
    ("my-pc:5173", "my-pc"), ("", ""),
])
def test_host_name(value, name):
    assert http_guard.host_name(value) == name


# ── 부작용 있는 GET 은 same-origin·none 만(2차 감사 V2-S-9) ─────────────────────
SENSITIVE_GETS = ["/api/folders", "/api/folders/recent", "/api/registry/providers/custom/models?base_url=http://10.0.0.1/v1",
                  "/api/usage?refresh=true", "/api/registry/roster/scan", "/api/agent-catalog?refresh=true",
                  "/api/registry/roster/fake-wsl/status?fresh=true",
                  "/api/projects/sources", "/api/projects/github/repositories"]


@pytest.mark.parametrize("path", SENSITIVE_GETS)
def test_side_effect_gets_refuse_same_site_requests_without_origin(client, monkeypatch, path):
    """같은 루프백의 다른 포트 페이지·옛 브라우저의 하위 요청(`same-site`, Origin 없음)이 예전엔 200 이었다 — 폴더 목록은
    UNC 로 SMB 를 열고, custom 프로바이더는 임의 호스트로 나가고, usage 새로고침·스캔은 CLI 를 띄운다."""
    from backend import agent_catalog, folders, harness_catalog, project_add, providers_api, roster, usage

    touched: list = []

    async def github_status():
        touched.append("github-status")
        return {"available": False, "reason": "Synthetic CLI is unavailable"}

    async def github_repositories(**kwargs):
        touched.append("github-repositories")
        return {"available": False, "reason": "Synthetic CLI is unavailable", "repositories": []}

    monkeypatch.setattr(project_add, "github_status", github_status)
    monkeypatch.setattr(project_add, "github_repositories", github_repositories)
    monkeypatch.setattr(folders, "list_dir", lambda *a, **k: touched.append("folders") or {"entries": []})
    monkeypatch.setattr(folders, "recent_workspaces", lambda *a, **k: touched.append("recent") or [])
    monkeypatch.setattr(providers_api, "list_models", lambda *a, **k: touched.append("models") or {"ok": True})
    monkeypatch.setattr(usage, "snapshot", lambda *a, **k: touched.append("usage") or {"providers": {}})
    monkeypatch.setattr(harness_catalog, "scan", lambda *a, **k: touched.append("scan") or [])
    monkeypatch.setattr(agent_catalog, "detections", lambda *a, **k: touched.append("catalog") or {"installed": [], "distros": [], "errors": []})
    monkeypatch.setattr(roster, "get_agent", lambda *a: {"id": "fake-wsl", "engine": {"command": "claude", "wsl_distro": "Ubuntu"}})
    r = client.get(path, headers={"Sec-Fetch-Site": "same-site"})
    assert r.status_code == 403 and touched == []
    for site in ("same-origin", "none"):
        assert client.get(path, headers={"Sec-Fetch-Site": site}).status_code == 200
    assert client.get(path).status_code == 200                       # CLI·curl — Fetch Metadata 없음


def test_other_gets_keep_the_same_site_rule(client):
    """부작용 없는 읽기는 예전 규칙 그대로 — same-site 는 통과, cross-site 만 거절."""
    assert client.get("/api/runs", headers={"Sec-Fetch-Site": "same-site"}).status_code == 200
    assert client.get("/api/runs", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


@pytest.mark.parametrize("raw", ["\\\\198.51.100.7\\share", "//198.51.100.7/share", "\\\\?\\UNC\\198.51.100.7\\s"])
def test_folder_picker_refuses_network_paths(client, raw):
    """UNC 경로는 해석하기 전에 400 — `resolve()`·`is_dir()` 만으로 Windows 가 그 호스트에 SMB 인증을 보낸다."""
    if raw.startswith("//") and os.name != "nt":
        pytest.skip("POSIX 의 //x 는 평범한 경로다")
    for method, path, body in (("get", "/api/folders", None), ("post", "/api/folders", {"parent": raw, "name": "x"}),
                               ("post", "/api/folders/git-init", {"path": raw})):
        r = client.get(path, params={"path": raw}) if method == "get" else client.post(path, json=body)
        assert r.status_code == 400 and "UNC" in r.json()["detail"], (method, path, r.text)
