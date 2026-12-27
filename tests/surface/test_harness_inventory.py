"""하네스 인벤토리(`backend/harness_inventory`) — 에이전트 상세 `MCP & plugins` 보기의 API 와 기준 수집기 둘(Claude · Codex).

벤더 출력은 2026-10-28 이 기계에서 잰 모양을 옮긴 것이다(Claude Code 2.1.312 · Codex 0.165.0). 모든 시험은 env · 헤더 · 인자 ·
URL 쿼리 · URL 경로에 같은 표지(`SECRET`)를 심고, 응답 JSON 어디에도 그 표지가 없다고 잰다 — 이 기능의 첫째 약속이다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import harness_inventory, roster
from backend.automations.inventory.redact import sanitize_field
from backend.harness_inventory import context, safe
from backend.main import create_app

#: 키 꼴이 아닌 지어낸 표지(숫자도 `sk-` 같은 토큰 접두도 없다) — 비밀 검사가 키로 읽지 않고, `sanitize_field` 의 꼴 가리기도 못 잡아 구조 · 키 이름으로 가리는 길만 잰다.
SECRET = "fake-placeholder-quux"

CLAUDE_JSON = {
    "oauthAccount": {"emailAddress": "someone@example.com"},
    "mcpServers": {
        "obsidian": {"type": "stdio", "command": "C:\\PROGRA~1\\nodejs\\npx.cmd",
                     "args": ["-y", "@bitbonsai/mcpvault", "--api-key", SECRET], "env": {"VAULT_TOKEN": SECRET}},
        "figma": {"type": "http", "url": f"https://mcp.figma.com/mcp/{SECRET}?token={SECRET}",
                  "headers": {"Authorization": f"Bearer {SECRET}"}},
        "aside": {"command": "C:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe", "args": ["mcp"]},
    },
    "projects": {"C:/Users/me/repo": {"mcpServers": {"local-only": {"command": "x"}}}},
}

CLAUDE_PLUGINS = [
    {"id": "bkit@bkit-marketplace", "version": "2.1.40", "scope": "user", "enabled": True,
     "mcpServers": {"bkit-pdca": {"command": "node", "args": [f"--key={SECRET}"], "env": {"K": SECRET}}}},
    {"id": "figma@claude-plugins-official", "version": "1.0.0", "scope": "user", "enabled": False,
     "mcpServers": {"figma": {"type": "http", "url": "https://mcp.figma.com/mcp", "headers": {"X-Key": SECRET}}}},
]

CLAUDE_MCP_LIST = f"""Checking MCP server health…

obsidian: C:\\PROGRA~1\\nodejs\\npx.cmd -y @bitbonsai/mcpvault --api-key {SECRET} - ✔ Connected
figma: https://mcp.figma.com/mcp/{SECRET}?token={SECRET} (HTTP) - ! Needs authentication
aside: C:\\Users\\me\\aside.exe mcp - ✘ Failed to connect — ECONNREFUSED: Unable to connect to http://127.0.0.1:9/{SECRET}?k={SECRET}
plugin:bkit:bkit-pdca: node --key={SECRET} - ⊘ Disabled for this project (re-enable via /mcp)
claude.ai Claude Docs: https://claude.ai/api/mcp/{SECRET} - ✔ Connected
pending-one: npx thing - ⏸ Pending approval (run `claude` to approve)
"""

CODEX_MCP = [
    {"name": "posthog", "enabled": True, "disabled_reason": None, "auth_status": "unsupported",
     "transport": {"type": "streamable_http", "url": f"https://mcp.posthog.com/mcp?mode={SECRET}",
                   "http_headers": {"Authorization": SECRET}, "bearer_token_env_var": "POSTHOG"}},
    {"name": "cad-ir", "enabled": False, "disabled_reason": None, "auth_status": "unsupported",
     "transport": {"type": "stdio", "command": "uv", "args": ["run", "--token", SECRET], "env": {"API_KEY": SECRET}}},
    {"name": "needs-login", "enabled": True, "auth_status": "not_logged_in",
     "transport": {"type": "streamable_http", "url": "https://example.com/mcp"}},
]

CODEX_PLUGINS = {"installed": [
    {"pluginId": "figma@claude-plugins-official", "name": "figma", "marketplaceName": "claude-plugins-official",
     "version": "1.2.0", "installed": True, "enabled": True},
    {"pluginId": "github@openai-curated-remote", "name": "github", "marketplaceName": "openai-curated-remote",
     "installed": True, "enabled": False},
], "available": []}


def _doc(agent_id: str, command: str, **extra) -> dict:
    return {"id": agent_id, "name": agent_id, "runtime": "cli", "engine": {"model_id": agent_id, "command": command},
            "provenance": {"source": "harness-catalog"}, **extra}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """가짜 사용자 프로필 · 로스터 세 편 · 명령 응답표. 응답표에 없는 argv 는 시험이 모르는 명령이라 실패한다."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    (home / ".claude.json").write_text(json.dumps(CLAUDE_JSON), encoding="utf-8")
    docs = {
        "claude": _doc("claude", "C:\\Users\\me\\.local\\bin\\claude.EXE"),
        "codex": _doc("codex", "C:\\Users\\me\\AppData\\Roaming\\npm\\codex.CMD"),
        "deepseek": {"id": "deepseek", "runtime": "openai_compat", "engine": {"model_id": "deepseek"}},
        "wsl-claude": _doc("wsl-claude", "claude", engine={"model_id": "x", "command": "claude", "wsl_distro": "Ubuntu"}),
        "mystery": _doc("mystery", "C:\\tools\\mystery-agent.exe"),
        "iso": _doc("iso", "claude", harness_mode="isolated"),
    }
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    answers: dict[tuple[str, ...], tuple[int, str, str]] = {
        ("claude", "plugin", "list", "--json"): (0, json.dumps(CLAUDE_PLUGINS), ""),
        ("claude", "mcp", "list"): (0, CLAUDE_MCP_LIST, ""),
        ("codex", "mcp", "list", "--json"): (0, json.dumps(CODEX_MCP), "WARNING: proceeding, even though …"),
        ("codex", "plugin", "list", "--json"): (0, json.dumps(CODEX_PLUGINS), ""),
    }
    calls: list[tuple[str, tuple[str, ...], dict]] = []

    def fake(argv, *, env, cwd, timeout):
        exe, tail = safe.exe_name(argv[0]), tuple(argv[1:])
        calls.append((exe, tail, env))
        if (exe, *tail) not in answers:
            raise AssertionError(f"unexpected harness command {argv!r}")
        rc, out, err = answers[(exe, *tail)]
        return subprocess.CompletedProcess(argv, rc, out, err)

    monkeypatch.setattr(context, "run_command", fake)
    return {"home": home, "docs": docs, "answers": answers, "calls": calls}


@pytest.fixture
def client(world):
    with TestClient(create_app()) as c:
        yield c


def _by_name(items):
    """줄의 스위치 칸(`toggle` · 플러그인의 `id`, D693)은 `test_harness_inventory_switches.py` 가 잰다 - 여기서는 읽기만 본다."""
    return {i["name"]: {k: v for k, v in i.items() if k not in ("toggle", "id")} for i in items}


def test_claude_configured_lists_user_and_enabled_plugin_servers_without_values(client, world):
    body = client.get("/api/registry/roster/claude/inventory").json()
    assert SECRET not in json.dumps(body) and "someone@example.com" not in json.dumps(body)
    assert (body["supported"], body["harness"], body["harness_name"], body["isolated"]) == (True, "claude", "Claude Code", False)
    servers = _by_name(body["mcp"]["items"])
    assert set(servers) == {"aside", "figma", "obsidian", "plugin:bkit:bkit-pdca"}      # 꺼진 플러그인 · 프로젝트 범위는 없다
    assert servers["obsidian"] == {"name": "obsidian", "transport": "stdio", "target": "npx @bitbonsai/mcpvault",
                                   "source": "user", "status": "configured", "detail": None, "tools": None}
    assert (servers["figma"]["transport"], servers["figma"]["target"]) == ("http", "https://mcp.figma.com")
    assert (servers["aside"]["target"], servers["plugin:bkit:bkit-pdca"]["source"]) == ("aside", "plugin bkit")
    assert body["mcp"]["method"] == {"label": "Read ~/.claude.json (user scope), `deniedMcpServers` in ~/.claude/settings.json "
                                               "and `claude plugin list --json`", "live": False}
    plugins = _by_name(body["plugins"]["items"])
    assert plugins["bkit"] == {"name": "bkit", "version": "2.1.40", "enabled": True, "source": "bkit-marketplace · user",
                               "mcp": ["bkit-pdca"]}
    assert plugins["figma"]["enabled"] is False
    assert body["live"] == {"method": {"label": "`claude mcp list` (starts each server to check it)", "live": True},
                            "items": [], "error": None, "checked_at": None}
    assert [c[1] for c in world["calls"]] == [("plugin", "list", "--json")]                # 두 구역이 한 번의 출력을 나눠 쓴다


def test_configured_reads_are_cached_and_never_start_servers(client, world):
    client.get("/api/registry/roster/claude/inventory")
    client.get("/api/registry/roster/claude/inventory")
    assert ("mcp", "list") not in [c[1] for c in world["calls"]]
    assert len(world["calls"]) == 1


def test_account_folder_decides_which_claude_json_is_read(client, world, tmp_path, monkeypatch):
    account = tmp_path / "account"
    account.mkdir()
    (account / ".claude.json").write_text(json.dumps({"mcpServers": {"only-here": {"url": "http://localhost:5678/x"}}}),
                                          encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(account))
    body = client.get("/api/registry/roster/claude/inventory").json()
    assert "only-here" in _by_name(body["mcp"]["items"])
    assert all(c[2].get("CLAUDE_CONFIG_DIR") == str(account) for c in world["calls"])


def test_claude_check_reads_live_statuses_and_keeps_them_for_the_next_read(client, world):
    checked = client.post("/api/registry/roster/claude/inventory/check")
    assert checked.status_code == 200, checked.text
    body = checked.json()
    assert SECRET not in json.dumps(body)
    live = _by_name(body["live"]["items"])
    assert {n: s["status"] for n, s in live.items()} == {
        "obsidian": "connected", "figma": "needs_auth", "aside": "failed", "plugin:bkit:bkit-pdca": "disabled",
        "claude.ai Claude Docs": "connected", "pending-one": "pending"}
    assert live["aside"]["detail"] == "ECONNREFUSED: Unable to connect to http://127.0.0.1:9"
    assert (live["claude.ai Claude Docs"]["source"], live["claude.ai Claude Docs"]["target"]) == ("claude.ai", "https://claude.ai")
    assert live["plugin:bkit:bkit-pdca"]["source"] == "plugin bkit"
    assert body["live"]["checked_at"] and body["live"]["method"]["live"] is True
    again = client.get("/api/registry/roster/claude/inventory").json()
    assert again["live"] == body["live"]


QUOTED_DOT = '"review-owner·workspace"@example.test'                                # 따옴표 로컬 부분에 `·` 가 든 주소


def test_a_long_live_failure_never_carries_any_part_of_an_address(client, world):
    """D703 - `claude mcp list` 의 실패 문장 속 주소는 통째로 `***` 다. 옛 메일 꼴은 atext 로컬 부분의 뒤쪽(`private@example.test`)만 가려
    `review-owner!***` 를 남겼고, 160자 자르기 뒤 MCP 줄의 title 에 `review-owner!…` 가 날 글로 섰다. 따옴표 로컬 부분은 예전에 아예 안 가렸다."""
    world["answers"][("claude", "mcp", "list")] = (0, "".join([
        "aside: C:\\Users\\me\\aside.exe mcp - ✘ Failed to connect — " + "x" * 145 + " review-owner!private@example.test\n",
        "quoted: npx thing - ✘ Failed to connect — " + "x" * 130 + f" signed in as {QUOTED_DOT} could not open the workspace\n"]), "")
    body = client.post("/api/registry/roster/claude/inventory/check").json()
    live = _by_name(body["live"]["items"])
    assert live["aside"]["detail"] == "x" * 145 + " ***"
    assert live["quoted"]["detail"] == "x" * 130 + " signed in as *** could not o…"
    assert "review-owner" not in json.dumps(body)


def test_codex_lists_configured_servers_and_installed_plugins(client, world):
    body = client.get("/api/registry/roster/codex/inventory").json()
    assert SECRET not in json.dumps(body)
    servers = _by_name(body["mcp"]["items"])
    assert (servers["posthog"]["transport"], servers["posthog"]["target"], servers["posthog"]["status"]) == \
        ("http", "https://mcp.posthog.com", "configured")
    assert (servers["cad-ir"]["status"], servers["cad-ir"]["target"]) == ("disabled", "uv")
    assert servers["needs-login"]["detail"] == "Not signed in"
    assert _by_name(body["plugins"]["items"])["github"] == {
        "name": "github", "version": None, "enabled": False, "source": "openai-curated-remote", "mcp": []}
    assert body["live"] is None


def test_check_is_refused_where_the_harness_has_no_connection_check(client):
    r = client.post("/api/registry/roster/codex/inventory/check")
    assert r.status_code == 400 and r.json()["detail"] == "This agent has no connection check"


def test_unsupported_agents_say_why(client):
    assert client.get("/api/registry/roster/nope/inventory").status_code == 404
    assert client.post("/api/registry/roster/nope/inventory/check").status_code == 404
    reasons = {aid: client.get(f"/api/registry/roster/{aid}/inventory").json() for aid in ("deepseek", "wsl-claude", "mystery")}
    assert {aid: (b["supported"], b["reason"]) for aid, b in reasons.items()} == {
        "deepseek": (False, "This agent is a model endpoint without a tool of its own"),
        "wsl-claude": (False, "Agents that run inside WSL aren't checked yet"),
        "mystery": (False, "Nabla doesn't know how to read this agent's MCP setup"),
    }
    assert all(b["mcp"] is None and b["plugins"] is None and b["live"] is None for b in reasons.values())


def test_an_agent_without_a_command_is_matched_through_its_catalog_row(world, monkeypatch):
    """dsh 로스터는 명령 없이 models.json 행(`delp`)을 가리키는데 그 행이 없다 — 카탈로그 행의 `detect` 로 하네스를 정한다."""
    doc = {"id": "dsh", "runtime": "cli", "engine": {"model_id": "delp"}}
    monkeypatch.setattr(roster, "harness_row", lambda d, *a, **k: {"id": "dsh", "command": None, "detect": "dsh"})
    assert harness_inventory.family_of(doc) == "dsh"
    monkeypatch.setattr(roster, "harness_row", lambda d, *a, **k: None)
    assert harness_inventory.family_of(doc) is None


def test_isolated_agents_are_marked_so_the_view_can_say_runs_do_not_get_these(client):
    assert client.get("/api/registry/roster/iso/inventory").json()["isolated"] is True


def test_a_failing_command_becomes_one_masked_line_and_the_rest_still_shows(client, world, caplog):
    world["answers"][("claude", "plugin", "list", "--json")] = (
        1, "", f"Error: auth token={SECRET} rejected for https://x.example/{SECRET}")
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = client.get("/api/registry/roster/claude/inventory").json()
    assert SECRET not in json.dumps(body) and SECRET not in caplog.text
    assert body["plugins"]["error"] == "Could not check tools. Try again."
    assert "`claude plugin list` exited with code 1: Error: auth token=***" in caplog.text
    assert {"aside", "figma", "obsidian"} == set(_by_name(body["mcp"]["items"]))


def test_without_the_seam_open_nothing_runs(tmp_path, monkeypatch, caplog):
    """conftest 의 봉인 그대로 — 명령은 띄우지 않고 이유 한 줄이 된다."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(roster, "get_agent", lambda aid: _doc("codex", "codex"))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = harness_inventory.inventory("codex")
    assert body["mcp"]["error"] == "Could not run tool check."
    assert "`codex mcp list` could not start: hermetic tests must not run" in caplog.text


@pytest.mark.parametrize(("command", "args", "shown"), [
    ("C:\\PROGRA~1\\nodejs\\npx.cmd", ["-y", "@scope/pkg@latest", "--token", SECRET], "npx @scope/pkg@latest"),
    ("uvx", ["--from", "x", SECRET], "uvx"),
    ("cmd", ["/c", "npx", "-y", "mcp-gsheets@latest"], "npx mcp-gsheets@latest"),
    ("uv", ["run", "--project", "C:\\cad", "python", "-m", "cad_mcp"], "uv"),
    ("/usr/bin/node", [f"--key={SECRET}"], "node"),
    ("cmd.exe", ["/d", "/s", "/c", "C:\\tools\\app-server.exe", "--token", SECRET], "app-server"),
    ("cmd.exe", ["/d", "/s"], "cmd"),
    ("cmd", ["/c", f"npx -y @scope/pkg --token {SECRET}"], "npx @scope/pkg"),
    (f"server --token abc/{SECRET}", [], "server"),
    ("C:\\Program Files\\nodejs\\npx.cmd", ["-y", "pkg"], "npx pkg"),
    ("", [], None),
])
def test_command_targets_keep_only_the_executable_and_a_launcher_package(command, args, shown):
    assert safe.command_target(command, args) == shown


@pytest.mark.parametrize(("url", "shown"), [
    (f"https://user:{SECRET}@mcp.example.com:8443/a/{SECRET}?token={SECRET}#x", "https://mcp.example.com:8443"),
    ("http://127.0.0.1:27182/mcp", "http://127.0.0.1:27182"),
    ("not a url", None),
])
def test_url_targets_keep_only_scheme_host_and_port(url, shown):
    assert safe.url_target(url) == shown


def test_reasons_mask_tokens_and_cut_urls_to_their_origin():
    text = f"\x1b[31mfailed\x1b[0m Authorization: Bearer {SECRET} at https://h.example/{SECRET}?api_key={SECRET}"
    out = safe.reason(text)
    assert SECRET not in out and out.startswith("failed Authorization: Bearer ***") and "https://h.example" in out


#: 옛 메일 꼴(`\b[\w.+-]+@…`)이 뒤쪽만 가리거나 아예 못 가리던 주소 - RFC 5322 atext · 따옴표 로컬 부분 · 대괄호 주소 · 결합 문자가 든 국제화 도메인
WHOLE_ADDRESSES = ("review-owner!private@example.test", QUOTED_DOT, '"o connor"@example.test', "a{b}c|d~e'f#g$h%i&j*k/l=m?n^o`p@example.test",
                   "owner@[192.0.2.1]", "owner@" + "".join(map(chr, (0x0909, 0x0926, 0x093E, 0x0939, 0x0930, 0x0923))) + ".example")


def test_reasons_mask_every_address_whole():
    """주소는 `sanitize_field` 가 화면과 같은 판정(`backend.private_text.email_spans`)으로 통째로 `***` 로 바꾼다 - 로컬 부분의 앞머리가 남지 않는다."""
    for email in WHOLE_ADDRESSES:
        assert sanitize_field(f"signed in as {email} today") == "signed in as *** today", email
        assert safe.reason("x" * 145 + " " + email) == "x" * 145 + " ***", email
    # 예전 결과 그대로 - URL 자격 증명은 호스트를 남기고, 판 번호 · 끝자리 한 글자 · 호스트 라벨의 `_` 는 옛 꼴처럼 통째로 가린다
    assert sanitize_field("https://user:pass@mcp.example.com/x") == "https://***:***@mcp.example.com/x"
    assert sanitize_field("codex@0.120.0 · @scope/pkg@1.2.3 · u@my_host.example.com") == "*** · @scope/*** · ***"
    assert sanitize_field("Signed in as owner@example.test.") == "Signed in as ***."
    assert safe.reason("y" * 200) == "y" * 159 + "…"
    assert safe.reason("w" * 5000) == "***"                                           # 아주 긴 글은 예전처럼 통째로 가린다


def test_addresses_and_key_value_pairs_are_masked_together():
    """주소와 키 · 값 쌍은 한 글에서 같이 모아 가린다 - 키 · 값을 먼저 가리면 `review-owner!token=private@example.test` 에서 `token=` 의 값만 가려
    `review-owner!token=***` 가 남고, 160자 자르기 뒤 MCP 줄의 title 에 `review-owner!…` 가 선다. 주소 자리 맨 앞의 민감 키(`key=`)는 키 · 값 쌍의
    키라 남기고, 민감하지 않은 앞머리(`alice=`)는 로컬 부분일 수 있어 통째로 가린다."""
    email = "review-owner!token=private@example.test"
    assert sanitize_field(f"signed in as {email} today") == "signed in as *** today"
    assert safe.reason("x" * 145 + " " + email) == "x" * 145 + " ***"
    assert sanitize_field("key=alice@example.com token=secret-value-here") == "key=*** token=***"
    assert sanitize_field("token=review-owner!private@example.test · api.key=alice@example.com") == "token=*** · api.key=***"
    assert sanitize_field("alice=bob@example.com · user=private@example.invalid") == "*** · ***"


def test_overlapping_masks_are_merged_so_no_value_tail_is_left():
    """가릴 자리는 겹치거나 맞닿으면 하나로 합쳐 한 번에 바꾼다 - 주소를 먼저 가리면 `config=token=alice@example.test/opaque-suffix` 의 `token=`
    이 사라져 그 값의 꼬리 `/opaque-suffix` 가 남았다. 민감 키의 값이 주소에서 시작해 더 이어져도(`token=foo@bar.com/secret`) 값 끝까지 가린다."""
    for text, want in (("config=token=alice@example.test/opaque-suffix", "***"), ("token=foo@bar.com/secret", "token=***"),
                       ("foo=password=x@y.com/z", "***"), ("review-owner!token=private@example.test", "***")):
        assert sanitize_field(text) == want, text
        assert sanitize_field(f"set {text} now") == f"set {want} now", text
        assert safe.reason("x" * 145 + " " + text) == "x" * 145 + " " + want, text


def test_a_key_inside_a_quoted_local_part_is_not_read_as_a_pair():
    """따옴표 로컬 부분 안의 `token=` 과 닫는 따옴표를 키 · 값으로 읽지 않는다 - 읽으면 닫히지 않은 따옴표 값이 글 끝까지 이어져
    `Signed in as "review token=west"@example.test. Retry the connection.` 의 뒤 문장까지 가렸다. 따옴표 주소가 민감 키의 값이면 값 끝까지 가린다."""
    for text, want in (('Signed in as "review token=west"@example.test. Retry the connection.', "Signed in as ***. Retry the connection."),
                       ('token="review token=west"@example.test/opaque-suffix Retry.', "token=*** Retry."),
                       ('token="review token=west"@example.test and more', "token=*** and more")):
        assert sanitize_field(text) == want, text
        assert safe.reason(text) == want, text


def test_only_a_masked_url_credential_keeps_its_host():
    """URL 자격 증명을 가린 `scheme://***:***@host` 의 `***@host` 만 호스트를 남긴다 - 로컬 부분이 `***` 인 맨 주소는 주소째 가린다."""
    assert sanitize_field("https://user:pass@mcp.example.com/x") == "https://***:***@mcp.example.com/x"
    assert sanitize_field("https://***:***@mcp.example.com/x") == "https://***:***@mcp.example.com/x"
    assert sanitize_field("***@example.test") == "***"
    assert sanitize_field("login ***@example.test failed") == "login *** failed"
    assert safe.reason("***@example.test") == "***"


def test_home_labels_use_a_tilde(tmp_path):
    assert safe.home_label(tmp_path / ".claude.json", tmp_path) == "~/.claude.json"
    assert safe.home_label(Path("Z:/elsewhere/x.json"), tmp_path).endswith("x.json")
