"""외부 MCP 앱 1클릭 연결 모델(`frontend/src/components/mcp/mcpApps.js`) 순수 로직 · URL 안전성 · XSS/주입 인코딩 시험."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "components" / "mcp" / "mcpApps.js"
COMPONENT = REPO_ROOT / "frontend" / "src" / "components" / "mcp" / "McpQuickConnectApps.jsx"
OAUTH_COMPONENT = REPO_ROOT / "frontend" / "src" / "components" / "mcp" / "McpOAuthConnect.jsx"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([kind, args]) => {
  if (kind === 'handoffById') {
    const [id, url] = args
    const app = mod.MCP_QUICK_APPS.find((item) => item.id === id)
    return mod.mcpHandoffAction(app, url)
  }
  const value = mod[kind]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "quick-connect-apps.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[kind, args] for kind, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_quick_apps_catalog_and_every_handoff_shape(tmp_path):
    url = "https://mcp.nablanous.com/mcp"
    [apps, default_url, claude, claude_duet, chatgpt, gemini, grok, muse, claude_code, codex, antigravity, hermes, openclaw, other] = _js(
        tmp_path,
        ("MCP_QUICK_APPS", []),
        ("DEFAULT_MCP_URL", []),
        ("handoffById", ["claude", url]),
        ("handoffById", ["claude-duet", url]),
        ("handoffById", ["chatgpt", url]),
        ("handoffById", ["gemini", url]),
        ("handoffById", ["grok-bot", url]),
        ("handoffById", ["muse", url]),
        ("handoffById", ["claude-code", url]),
        ("handoffById", ["codex", url]),
        ("handoffById", ["antigravity", url]),
        ("handoffById", ["hermes", url]),
        ("handoffById", ["openclaw", url]),
        ("handoffById", ["other", url]),
    )
    assert default_url == url
    assert [a["id"] for a in apps] == ["claude", "claude-duet", "chatgpt", "gemini", "grok-bot", "muse", "claude-code", "codex", "antigravity", "hermes",
                                       "openclaw", "other"]
    assert all(set(a) == {"id", "name", "icon", "handoff", "steps"} for a in apps)         # 타일에는 로고와 이름뿐이다(D764)

    # Claude & Claude Duet: pre-filled connector modal link
    for entry in (claude, claude_duet):
        assert entry["kind"] == "open" and entry["copy"] is None and entry["appLink"] is None
        parsed = urlsplit(entry["link"])
        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://claude.ai/customize/connectors"
        assert parse_qs(parsed.query) == {
            "modal": ["add-custom-connector"],
            "connectorName": ["Nabla"],
            "connectorUrl": [url],
        }

    # ChatGPT / Dots: copy URL + open plugins page
    assert chatgpt["kind"] == "copy-url"
    assert chatgpt["link"] == "https://chatgpt.com/plugins"
    assert chatgpt["copy"] == {"text": url, "status": "URL copied"}

    # Gemini: copy URL + open the connected apps page (D772)
    assert gemini["kind"] == "copy-url" and gemini["link"] == "https://gemini.google.com/apps"
    assert gemini["copy"] == {"text": url, "status": "URL copied"}

    # Grok Bot: copy message + grokbot:// app link + https://x.ai/bot fallback
    expected_msg = (f"Add the MCP server {url} and connect it. Then call workspace_overview in Nabla once to confirm the connection, "
                    "and send your name and profile picture to Nabla.")
    assert grok["kind"] == "copy-message"
    assert grok["link"] == "https://x.ai/bot"
    assert grok["copy"] == {"text": expected_msg, "status": "Message copied"}
    assert grok["appLink"].startswith("grokbot://app/v1/prompt?text=")
    assert parse_qs(urlsplit(grok["appLink"]).query) == {"text": [expected_msg]}

    # Muse: copy message + https://muse.ai link
    assert muse["kind"] == "copy-message"
    assert muse["link"] == "https://muse.ai"
    assert muse["appLink"] is None
    assert muse["copy"] == {
        "text": f"Create a custom connector for the MCP server {url}, then call workspace_overview in Nabla once to confirm the connection.",
        "status": "Message copied",
    }

    # Command-line apps: single-quoted terminal commands
    assert claude_code["kind"] == "commands" and claude_code["link"] is None
    assert claude_code["commands"] == [f"claude mcp add --transport http nabla '{url}'", "claude mcp login nabla"]
    assert codex["kind"] == "commands" and codex["link"] is None
    assert codex["commands"] == [f"codex mcp add nabla --url '{url}'", "codex mcp login nabla"]
    # Antigravity: 앱 안에서 주소를 붙여 넣는다 - 웹 주소로 열 수 있는 앱이 아니라 여는 링크가 없다
    assert antigravity["kind"] == "copy-url" and antigravity["link"] is None and antigravity["copy"] == {"text": url, "status": "URL copied"}
    assert hermes["commands"] == [f"hermes mcp add nabla --url '{url}' --auth oauth --connect-timeout 315"]
    assert openclaw["commands"] == ["openclaw gateway stop", f"openclaw mcp add nabla --url '{url}' --transport streamable-http --auth oauth",
                                    "openclaw mcp login nabla", "openclaw gateway start"]

    # Other OAuth MCP app: copy URL only
    assert other["kind"] == "copy-url" and other["link"] is None
    assert other["copy"] == {"text": url, "status": "URL copied"}

    # quickAppForBot maps personal agent service ids to their OAuth quick-connect entries (leftover cue falls back to other)
    mapped = _js(
        tmp_path,
        ("quickAppForBot", ["claude-duet"]),
        ("quickAppForBot", ["dot"]),
        ("quickAppForBot", ["grok-bot"]),
        ("quickAppForBot", ["muse"]),
        ("quickAppForBot", ["gemini"]),
        ("quickAppForBot", ["cue"]),
        ("quickAppForBot", ["other"]),
        ("quickAppForBot", ["__proto__"]),
    )
    assert [m["id"] for m in mapped] == ["claude-duet", "chatgpt", "grok-bot", "muse", "gemini", "other", "other", "other"]


def test_mcp_url_and_open_link_scheme_safety(tmp_path):
    valid_mcp = [
        "https://mcp.nablanous.com/mcp",
        "https://example.org:8443/custom/mcp",
        "http://127.0.0.1:8787/mcp",
        "http://localhost:3000/mcp",
        "http://[::1]:8787/mcp",
    ]
    invalid_mcp = [
        "",
        None,
        123,
        "http://mcp.nablanous.com/mcp",
        "http://evil.example/mcp",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "grokbot://mcp/oauth/callback",
        "https://user:pass@mcp.nablanous.com/mcp",
        "https://@mcp.nablanous.com/mcp",
        "http://@127.0.0.1:8787/mcp",
        "https://mcp.nablanous.com/mcp#frag",
        "https://mcp.nablanous.com/mcp?x=1",
        "https://mcp.nablanous.com/mcp?x=1&evil=$(id)",
        "https://mcp.nablanous.com/mcp;whoami",
        "https://mcp.nablanous.com/mcp|cat</etc/passwd",
        "https://mcp.nablanous.com/mcp`calc`",
        "https://mcp.nablanous.com/mcp'evil'",
        'https://mcp.nablanous.com/mcp"evil"',
        "https://mcp.nablanous.com/mcp\nEvil",
        "https://mcp.nablanous.com/mcp\u0085evil",
        "https://mcp.nablanous.com/mcp\u00a0evil",
        "https://mcp.nablanous.com/mcp\u202eevil",
        "https://mcp.nablanous.com/mcp\u2066evil",
        "https://mcp.nablanous.com/mcp with spaces",
        "https://mcp.nablanous.com\\mcp",
        "https:\\\\@evil.com/mcp",
        "https:/\\@evil.com/mcp",
        "https:\\/@evil.com/mcp",
        "https:/@evil.com/mcp",
        "https:///@evil.com/mcp",
        "https:///evil.com/mcp",
        "https:/evil.com/mcp",
        "https://!PATH!/mcp",
        "https://a~b.example/mcp",
        "https://a=b.example/mcp",
        "https://a+b.example/mcp",
        "https://a,b.example/mcp",
        "http://127.0.0.2:8787/mcp",
    ]
    valid_open_links = [
        "https://claude.ai/customize/connectors",
        "https://chatgpt.com/plugins",
        "https://x.ai/bot",
        "https://gemini.google.com/apps",
    ]
    invalid_open_links = [
        "grokbot://app/v1/prompt?text=Add%20Nabla",
        "http://127.0.0.1:8787/mcp",
        "javascript:alert(1)",
        "data:text/plain,hi",
        "https://user@example.com/a",
        "https://@example.com/a",
        "https:\\\\@evil.com/",
        "https:/\\@evil.com/",
        "https:\\/@evil.com/",
        "https:/@evil.com/",
        "https:///@evil.com/",
        "https:///evil.com/",
        "https:/evil.com/",
        "https://evil.com/path\\backslash",
        "https://!PATH!/",
        "https://a~b.example/",
        "https://claude.ai/\u0085x",
        "https://claude.ai/\u00a0x",
        "https://claude.ai/\u202ex",
        "https://claude.ai/\u2066x",
    ]
    valid_app_links = [
        "grokbot://app/v1/prompt?text=Add%20Nabla",
    ]
    invalid_app_links = [
        "https://x.ai/bot",
        "https://claude.ai/customize/connectors",
        "http://127.0.0.1:8787/mcp",
        "javascript:alert(1)",
        "data:text/plain,hi",
        "grokbot://app/v1/other?text=hi",
        "grokbot://mcp/oauth/callback",
        "grokbot://app/v1/prompt?text=",
        "grokbot://app/v1/prompt?text=a&injected=1",
        "grokbot://app/v1/prompt?text=a#frag",
        "grokbot://app/v1/prompt?text=a\u0085b",
        "grokbot://app/v1/prompt?text=a\u202eb",
        "grokbot://app/v1/prompt?text=a\u2066b",
    ]
    calls = (
        [("isSafeMcpUrl", [u]) for u in valid_mcp]
        + [("isSafeMcpUrl", [u]) for u in invalid_mcp]
        + [("isSafeOpenLink", [u]) for u in valid_open_links]
        + [("isSafeOpenLink", [u]) for u in invalid_open_links]
        + [("isSafeAppLink", [u]) for u in valid_app_links]
        + [("isSafeAppLink", [u]) for u in invalid_app_links]
    )
    out = _js(tmp_path, *calls)
    i1 = len(valid_mcp)
    i2 = i1 + len(invalid_mcp)
    i3 = i2 + len(valid_open_links)
    i4 = i3 + len(invalid_open_links)
    i5 = i4 + len(valid_app_links)
    assert all(out[:i1]), list(zip(valid_mcp, out[:i1]))
    assert not any(out[i1:i2]), list(zip(invalid_mcp, out[i1:i2]))
    assert all(out[i2:i3]), list(zip(valid_open_links, out[i2:i3]))
    assert not any(out[i3:i4]), list(zip(invalid_open_links, out[i3:i4]))
    assert all(out[i4:i5]), list(zip(valid_app_links, out[i4:i5]))
    assert not any(out[i5:]), list(zip(invalid_app_links, out[i5:]))


def test_xss_and_shell_injection_urls_return_null_and_valid_urls_are_encoded(tmp_path):
    custom_url = "https://mcp.example.test:8443/v1/custom_mcp-1"
    [claude, grok, bad_query, bad_semi, bad_pipe, bad_backtick, bad_at, bad_js, bad_http, bad_frag, resolved_cfg, resolved_bad, resolved_off] = _js(
        tmp_path,
        ("handoffById", ["claude", custom_url]),
        ("handoffById", ["grok-bot", custom_url]),
        ("handoffById", ["claude-code", "https://mcp.example.test/mcp?x=1&evil=$(id)"]),
        ("handoffById", ["codex", "https://mcp.example.test/mcp;whoami"]),
        ("handoffById", ["codex", "https://mcp.example.test/mcp|cat</etc/passwd"]),
        ("handoffById", ["claude-code", "https://mcp.example.test/mcp`calc`"]),
        ("handoffById", ["claude-code", "https://@mcp.example.test/mcp"]),
        ("handoffById", ["claude", "javascript:alert(1)"]),
        ("handoffById", ["grok-bot", "http://evil.example/mcp"]),
        ("handoffById", ["codex", "https://mcp.nablanous.com/mcp#frag"]),
        ("resolveMcpUrl", [{"configured": True, "url": "https://custom.example.test/mcp"}]),
        ("resolveMcpUrl", [{"configured": True, "url": "https://custom.example.test/mcp;whoami"}]),
        ("resolveMcpUrl", [{"configured": False, "url": "https://custom.example.test/mcp"}]),
    )
    assert parse_qs(urlsplit(claude["link"]).query) == {
        "modal": ["add-custom-connector"],
        "connectorName": ["Nabla"],
        "connectorUrl": [custom_url],
    }
    assert parse_qs(urlsplit(grok["appLink"]).query) == {
        "text": [f"Add the MCP server {custom_url} and connect it. Then call workspace_overview in Nabla once to confirm the connection, "
                 "and send your name and profile picture to Nabla."],
    }
    assert all(x is None for x in (bad_query, bad_semi, bad_pipe, bad_backtick, bad_at, bad_js, bad_http, bad_frag))
    assert resolved_cfg == "https://custom.example.test/mcp"
    assert resolved_bad == "https://mcp.nablanous.com/mcp"
    assert resolved_off == "https://mcp.nablanous.com/mcp"


def test_component_enforces_noopener_app_link_guard_and_grok_label():
    for path in (COMPONENT, OAUTH_COMPONENT):
        src = path.read_text(encoding="utf-8")
        assert "dangerouslySetInnerHTML" not in src
        assert "noopener,noreferrer" in src
        assert 'rel="noopener noreferrer"' in src
        assert "isSafeOpenLink" in src
        assert "isSafeAppLink" in src
    quick_src = COMPONENT.read_text(encoding="utf-8")
    assert "Get Grok Bot (x.ai/bot)" in quick_src
    assert "Open web fallback" not in quick_src


def test_only_the_hosted_address_says_it_is_by_invitation(tmp_path):
    hosted, own_gateway, local, nothing = _js(
        tmp_path,
        ("hostedInviteNote", ["https://mcp.nablanous.com/mcp"]),
        ("hostedInviteNote", ["https://custom.example.test/mcp"]),
        ("hostedInviteNote", ["http://127.0.0.1:8766/mcp"]),
        ("hostedInviteNote", [None]),
    )
    assert hosted == "For now, only an invited Google account can sign in here"
    assert own_gateway == local == nothing == ""


def test_mcp_data_source_label_identifies_server_vs_loopback(tmp_path):
    [hosted_default, hosted_configured, custom_https, local_loopback, local_unconfigured] = _js(
        tmp_path,
        ("mcpDataSourceLabel", ["https://mcp.nablanous.com/mcp", {"configured": False}]),
        ("mcpDataSourceLabel", ["https://mcp.nablanous.com/mcp", {"configured": True}]),
        ("mcpDataSourceLabel", ["https://mcp.example.test/mcp", {"configured": True}]),
        ("mcpDataSourceLabel", ["http://127.0.0.1:8787/mcp", {"configured": True}]),
        ("mcpDataSourceLabel", ["http://127.0.0.1:8787/mcp", {"configured": False}]),
    )
    assert hosted_default == "Data source: Nabla server (not this computer)"
    assert hosted_configured == "Data source: Nabla server (not this computer)"
    assert custom_https == "Data source: Nabla server (not this computer)"
    assert local_loopback == "Data source: This computer"
    assert local_unconfigured == "Data source: Nabla server (not this computer)"
