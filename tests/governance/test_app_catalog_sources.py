"""공식 출처·확인 날짜·비밀 없는 선언·기본 안전 정책을 오프라인에서 잠근다.

문서 확인은 사람이 읽기 전용으로 수행한다. 이 시험은 실제 앱·키링·네트워크에
붙지 않으며 설치 명령은 표시용 글과 내려받기 없는 실행 선언으로 구분한다.
"""
from __future__ import annotations

import ast
import json
import re
from datetime import date
from urllib.parse import parse_qs, urlsplit

import pytest

from backend import app_catalog

OFFICIAL_DOCS = {
    "github": "https://github.com/github/github-mcp-server",
    "slack": "https://docs.slack.dev/ai/slack-mcp-server/",
    "notion": "https://developers.notion.com/docs/mcp",
    "linear": "https://linear.app/docs/mcp",
    "google-drive": "https://developers.google.com/workspace/drive/api/guides/configure-mcp-server",
    "filesystem": "https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem",
    "playwright": "https://github.com/microsoft/playwright-mcp",
    "supabase": "https://supabase.com/docs/guides/getting-started/mcp",
    "vercel": "https://vercel.com/docs/agent-resources/vercel-mcp",
    "higgsfield": "https://higgsfield.ai/mcp",
    "runway": "https://mcp.runwayml.com/",
    "luma": "https://docs.agents.lumalabs.ai/mcp/connect/",
    "suno": "https://suno.com/mcp",
    "descript": "https://help.descript.com/developers/mcp/overview",
    "krea": "https://www.krea.ai/docs/developers/mcp",
    "fal": "https://fal.ai/docs/documentation/setting-up/mcp",
    "comfy-cloud": "https://docs.comfy.org/agent-tools/mcp",
    "black-forest-labs": "https://docs.bfl.ai/api_integration/mcp_integration",
    "splice": "https://support.splice.com/en/articles/14442749-getting-started-with-the-splice-mcp-server-beta",
    "wolfram": "https://support.wolfram.com/75237",
}
FIELDS = {
    "id", "name", "description", "category", "docs_url", "verified_at", "transport",
    "server", "credential", "scopes", "default_scopes", "read_only", "network", "safety", "available",
    "unavailable_reason", "install_command", "native", "native_unavailable",
}
ROWS = app_catalog.list_apps()
# 에이전트 자기 설정 경로(`native`)의 근거 문서 — 2026-11-04 사람이 읽은 공식 문서만. 앱이 이 경로에 없으면 None.
SLACK_PLUGIN = "https://github.com/slackapi/slack-mcp-plugin/blob/ad6be88096678812c448b0279390b4d25bce0164"
NATIVE_DOCS = {
    "github": None,
    "slack": ["https://docs.slack.dev/ai/slack-mcp-server/", f"{SLACK_PLUGIN}/.mcp.json", f"{SLACK_PLUGIN}/.cursor-mcp.json"],
    "notion": ["https://developers.notion.com/docs/get-started-with-mcp"],
    "linear": ["https://linear.app/docs/mcp"],
    "google-drive": None,
    "filesystem": ["https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem"],
    "playwright": ["https://github.com/microsoft/playwright-mcp"],
    "supabase": ["https://supabase.com/docs/guides/getting-started/mcp"],
    "vercel": ["https://vercel.com/docs/agent-resources/vercel-mcp"],
    # D809 - 서버 주소와 로그인 방식을 앱마다 한 쪽에서 읽었다
    **{app: [OFFICIAL_DOCS[app]] for app in ("higgsfield", "runway", "luma", "suno", "descript", "krea", "fal", "comfy-cloud", "black-forest-labs", "splice", "wolfram")},
}
NATIVE_FIELDS = {"server", "sign_in", "downloads", "docs", "verified_at", "families", "options"}
NATIVE_FAMILIES = {"claude", "codex", "grok", "agy", "kimi", "opencode", "cursor", "hermes", "gemini"}
OPTION_KINDS = {"choice", "text", "folder"}
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["id"])
def test_every_entry_has_the_public_contract_and_a_verified_primary_source(row):
    assert set(row) == FIELDS
    assert row["docs_url"] == OFFICIAL_DOCS[row["id"]]
    assert date.fromisoformat(row["verified_at"]) >= date(2026, 10, 23)
    assert date.fromisoformat(row["verified_at"]) <= date.today()
    assert row["name"] and row["description"]
    assert row["category"] in app_catalog.CATEGORIES
    assert row["transport"] in {"http", "stdio"}
    assert row["server"]["transport"] == row["transport"]
    assert row["credential"] in {"oauth_dcr", "oauth_client", "bearer", "none"}
    for field in ("scopes", "default_scopes"):
        assert isinstance(row[field], list)
        assert all(isinstance(scope, str) and scope for scope in row[field])
        assert len(row[field]) == len(set(row[field]))
    assert set(row["default_scopes"]) <= set(row["scopes"])
    assert isinstance(row["safety"], dict) and row["safety"]["notes"]
    assert type(row["available"]) is bool
    assert (row["unavailable_reason"] is None) if row["available"] else bool(row["unavailable_reason"])


def test_the_primary_source_allowlist_cannot_silently_drop_an_app():
    assert {row["id"] for row in ROWS} == set(OFFICIAL_DOCS)
    assert len(ROWS) == len(OFFICIAL_DOCS)


def test_installation_is_display_only_and_runtime_commands_refuse_downloads():
    local = {row["id"]: row for row in ROWS if row["transport"] == "stdio"}
    assert set(local) == {"filesystem", "playwright"}
    assert local["filesystem"]["install_command"] == "npx -y @modelcontextprotocol/server-filesystem <dirs>"
    assert local["playwright"]["install_command"] == "npx @playwright/mcp@latest"
    for row in ROWS:
        if row["transport"] == "stdio":
            assert row["server"]["command"] == "npx"
            assert row["server"]["args"][0] == "--no"
            assert "-y" not in row["server"]["args"]
            assert "--yes" not in row["server"]["args"]
        else:
            assert row["install_command"] is None
            assert "command" not in row["server"]
    tree = ast.parse(app_catalog.CATALOG_PATH.with_suffix(".py").read_text(encoding="utf-8"))
    imports = {
        node.module.split(".")[0] if isinstance(node, ast.ImportFrom) else alias.name.split(".")[0]
        for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert imports <= {"__future__", "json", "pathlib", "typing"}
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                   and node.func.id in {"eval", "exec", "compile", "__import__"} for node in ast.walk(tree))


def test_catalog_contains_no_embedded_credentials_or_real_machine_paths():
    text = app_catalog.CATALOG_PATH.read_text(encoding="utf-8")
    assert not re.search(r"(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-[A-Za-z0-9]|AIza[A-Za-z0-9]|sbp_)[A-Za-z0-9_-]{8,}", text)
    assert not re.search(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.", text)
    assert not re.search(r"(?i)(?:[A-Z]:[\\/](?:Users|Windows)|/home/|/Users/)", text)
    forbidden_keys = {"access_token", "refresh_token", "client_secret", "password", "api_key", "authorization", "cookie"}

    def inspect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                assert key.casefold() not in forbidden_keys
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)

    inspect(json.loads(text))
    for row in ROWS:
        if row["transport"] == "http":
            parsed = urlsplit(row["server"]["url"])
            assert parsed.scheme == "https" and parsed.hostname
            assert parsed.username is None and parsed.password is None
            assert not (set(parse_qs(parsed.query)) & {"token", "access_token", "api_key", "key"})
            assert row["server"]["secret_headers"] == ["Authorization"]
            assert "Authorization" not in row["server"].get("headers", {})
        assert not row["server"].get("env")


def test_remote_read_only_defaults_use_official_controls():
    github = app_catalog.get("github")
    assert github["credential"] == "bearer"
    assert github["server"]["url"] == "https://api.githubcopilot.com/mcp/"
    assert github["server"]["headers"] == {
        "X-MCP-Readonly": "true", "X-MCP-Toolsets": "repos,issues,pull_requests",
    }
    linear = app_catalog.get("linear")
    assert linear["server"]["url"] == "https://mcp.linear.app/mcp/readonly"
    assert linear["default_scopes"] == ["read"]
    supabase = app_catalog.get("supabase")
    parsed = urlsplit(supabase["server"]["url"])
    assert (parsed.scheme, parsed.hostname, parsed.path) == ("https", "mcp.supabase.com", "/mcp")
    assert parse_qs(parsed.query) == {"read_only": ["true"], "project_ref": ["{project_ref}"]}
    assert supabase["safety"]["requires_configuration"] == ["project_ref"]
    for row in (github, linear, supabase):
        assert row["safety"]["read_only"] is True


def test_local_defaults_are_scoped_and_isolated():
    filesystem = app_catalog.get("filesystem")
    assert filesystem["server"]["args"][-1] == "{workspace}"
    assert filesystem["safety"]["allowed_directories"] == ["{workspace}"]
    assert filesystem["safety"]["minimum_node_major"] == 24
    assert {"write_file", "edit_file", "move_file"} <= set(filesystem["safety"]["destructive_tools"])
    playwright = app_catalog.get("playwright")
    assert {"--isolated", "--headless"} <= set(playwright["server"]["args"])
    assert "--extension" not in playwright["server"]["args"]
    assert playwright["safety"]["blocked_args"] == ["--extension"]
    assert playwright["safety"]["blocked_tools"] == ["browser_run_code_unsafe"]
    assert playwright["safety"]["isolated"] is True
    assert playwright["safety"]["headless"] is True


def test_provider_prerequisites_are_visible_instead_of_assuming_public_oauth():
    slack = app_catalog.get("slack")
    assert slack["server"]["url"] == "https://mcp.slack.com/mcp"
    assert slack["credential"] == "oauth_client"
    assert slack["safety"]["requires_client_credentials"] is True
    assert slack["safety"]["dynamic_client_registration"] is False
    assert slack["default_scopes"] == ["search:read.public", "channels:history", "channels:read"]
    drive = app_catalog.get("google-drive")
    assert drive["server"]["url"] == "https://drivemcp.googleapis.com/mcp/v1"
    assert drive["credential"] == "oauth_client"
    assert drive["safety"]["requires_client_credentials"] is True
    assert drive["safety"]["developer_preview"] is True
    assert drive["default_scopes"] == ["https://www.googleapis.com/auth/drive.readonly"]
    assert drive["safety"]["oauth_parameters"] == {"access_type": "offline"}
    notion = app_catalog.get("notion")
    assert notion["server"]["url"] == "https://mcp.notion.com/mcp"
    assert notion["credential"] == "oauth_dcr"
    assert any("guest" in note for note in notion["safety"]["notes"])


def test_vercel_remains_visible_but_unavailable_until_client_approval():
    assert [row["id"] for row in ROWS if not row["available"]] == ["vercel"]
    vercel = app_catalog.get("vercel")
    assert vercel["server"]["url"] == "https://mcp.vercel.com"
    assert vercel["safety"]["requires_approved_client"] is True
    assert "approved" in vercel["unavailable_reason"]


def _server_strings(server: dict) -> list[str]:
    return [server["url"]] if server["transport"] == "http" else [server["command"], *server["args"]]


def _assert_native_server(server: dict) -> None:
    assert server["transport"] in {"http", "stdio"}
    if server["transport"] == "http":
        assert set(server) == {"transport", "url"}
    else:
        assert set(server) == {"transport", "command", "args"} and server["command"] == "npx"
        assert all(isinstance(arg, str) and arg for arg in server["args"])


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["id"])
def test_native_routes_cite_official_sources_and_a_checked_date(row):
    native, reason = row["native"], row["native_unavailable"]
    if NATIVE_DOCS[row["id"]] is None:
        assert native is None
        assert isinstance(reason, str) and 0 < len(reason) <= 90
        return
    assert set(native) == NATIVE_FIELDS
    assert native["docs"] == NATIVE_DOCS[row["id"]]
    assert all(urlsplit(url).scheme == "https" for url in native["docs"])
    assert date(2026, 11, 4) <= date.fromisoformat(native["verified_at"]) <= date.today()
    assert type(native["sign_in"]) is bool
    _assert_native_server(native["server"])
    families = native["families"]
    if families is None:
        assert reason is None
    else:
        # 일부 하네스에만 낼 때는 나머지 하네스에 보일 까닭이 있어야 한다.
        assert set(families) <= NATIVE_FAMILIES and families
        assert isinstance(reason, str) and 0 < len(reason) <= 90
        for override in families.values():
            assert set(override) <= {"server", "oauth", "downloads"}
            if "server" in override:
                _assert_native_server(override["server"])
            if "oauth" in override:
                assert set(override["oauth"]) == {"client_id", "callback_port"}
                assert re.fullmatch(r"[0-9]+\.[0-9]+", override["oauth"]["client_id"])
                assert override["oauth"]["callback_port"] is None or type(override["oauth"]["callback_port"]) is int


@pytest.mark.parametrize("row", [r for r in ROWS if r["native"]], ids=lambda row: row["id"])
def test_native_urls_are_public_https_without_credentials(row):
    servers = [row["native"]["server"], *(o["server"] for o in (row["native"]["families"] or {}).values() if "server" in o)]
    choices = [c["value"] for o in row["native"]["options"] if o["kind"] == "choice" for c in o["choices"]]
    urls = [s["url"] for s in servers if s["transport"] == "http" and not PLACEHOLDER.fullmatch(s["url"])]
    urls += choices + [a for s in servers if s["transport"] == "stdio" for a in s["args"] if "://" in a]
    for url in urls:
        parsed = urlsplit(url.replace("{", "").replace("}", ""))
        assert parsed.scheme == "https" and parsed.hostname
        assert parsed.username is None and parsed.password is None
        assert not (set(parse_qs(parsed.query)) & {"token", "access_token", "api_key", "key"})


@pytest.mark.parametrize("row", [r for r in ROWS if r["native"]], ids=lambda row: row["id"])
def test_native_options_are_declared_and_every_placeholder_has_one(row):
    native = row["native"]
    ids = [o["id"] for o in native["options"]]
    assert len(ids) == len(set(ids))
    for option in native["options"]:
        assert option["kind"] in OPTION_KINDS and option["label"] and type(option["required"]) is bool
        if option["kind"] == "choice":
            values = [c["id"] for c in option["choices"]]
            assert option["default"] in values and len(values) == len(set(values))
            assert all(set(c) == {"id", "label", "value"} for c in option["choices"])
        if option["kind"] == "text":
            assert option["pattern"].startswith("^") and option["pattern"].endswith("$")
            re.compile(option["pattern"])
    servers = [native["server"], *(o["server"] for o in (native["families"] or {}).values() if "server" in o)]
    used = {name for s in servers for text in _server_strings(s) for name in PLACEHOLDER.findall(text)}
    assert used == set(ids)


@pytest.mark.parametrize("row", [r for r in ROWS if r["native"]], ids=lambda row: row["id"])
def test_native_downloads_name_the_package_npx_fetches(row):
    """npx 로 띄우는 앱은 D500 T 의 예외라(D618) Add 창이 내려받을 패키지 이름을 말한다 — 그 이름이 npx 가 실제로 받는 패키지와 같다."""
    native = row["native"]
    for server, downloads in [(native["server"], native["downloads"]),
                              *((o["server"], o.get("downloads")) for o in (native["families"] or {}).values() if "server" in o)]:
        if server["transport"] == "http":
            assert downloads is None
            continue
        package = next(a for a in server["args"] if not a.startswith("-"))
        at = package.rfind("@")
        assert downloads == (package[:at] if at > 0 else package)


def test_partner_only_apps_list_exactly_their_documented_clients():
    slack = app_catalog.get("slack")["native"]
    assert slack["families"] == {
        "claude": {"oauth": {"client_id": "1601185624273.8899143856786", "callback_port": 3118}},
        "cursor": {"oauth": {"client_id": "3660753192626.8903469228982", "callback_port": None}},
    }
    vercel = app_catalog.get("vercel")["native"]
    assert set(vercel["families"]) == {"claude", "codex", "cursor", "opencode", "gemini"}
    assert vercel["families"]["gemini"] == {
        "server": {"transport": "stdio", "command": "npx", "args": ["mcp-remote", "https://mcp.vercel.com"]},
        "downloads": "mcp-remote"}
    # 다리(bridge) 쪽 판정은 그대로다 — Nabla 는 Vercel 이 승인한 클라이언트가 아니다
    assert app_catalog.get("vercel")["available"] is False


def test_native_read_only_defaults_match_the_bridge():
    linear = app_catalog.get("linear")["native"]
    access = next(o for o in linear["options"] if o["id"] == "access")
    assert access["default"] == "read"
    assert {c["id"]: c["value"] for c in access["choices"]} == {
        "read": "https://mcp.linear.app/mcp/readonly", "write": "https://mcp.linear.app/mcp"}
    supabase = app_catalog.get("supabase")["native"]
    parsed = urlsplit(supabase["server"]["url"])
    assert parse_qs(parsed.query) == {"read_only": ["true"], "project_ref": ["{project_ref}"]}
    assert supabase["options"] == [{"id": "project_ref", "kind": "text", "label": "Project ref",
                                    "pattern": "^[a-z]{20}$", "required": True}]
