"""하네스 인벤토리의 Gemini CLI 수집기와, 설정을 바꾸는 쪽(`native_apps`)이 쓰는 `context_for` · `invalidate`.

Gemini CLI 는 실행 파일을 띄우지 않고 사용자 `settings.json` 만 읽는다 — 명령 이음매는 conftest 의 봉인 그대로 둔다(부르면 시험이 깨진다).
"""
from __future__ import annotations

import json

import pytest

from backend import harness_inventory, roster

SECRET = "fake-placeholder-quux"

SETTINGS = {
    "theme": "dark",
    "mcp": {"excluded": ["old-one"]},
    "mcpServers": {
        "remote": {"httpUrl": f"https://mcp.example.com/mcp/{SECRET}?key={SECRET}", "headers": {"Authorization": SECRET}},
        "events": {"url": "https://sse.example.com/sse"},
        "files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", f"C:\\{SECRET}"],
                  "env": {"TOKEN": SECRET}},
        "old-one": {"command": "uvx", "args": ["thing"]},
    },
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".gemini").mkdir(parents=True)
    (home / ".gemini" / "settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("GEMINI_CLI_HOME", raising=False)
    docs = {"gemini": {"id": "gemini", "name": "Gemini", "runtime": "cli",
                       "engine": {"model_id": "gemini", "command": "C:\\Users\\me\\AppData\\Roaming\\npm\\gemini.cmd"},
                       "provenance": {"source": "harness-catalog"}},
            "mystery": {"id": "mystery", "runtime": "cli", "engine": {"model_id": "x", "command": "C:\\tools\\mystery.exe"}}}
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    return {"home": home, "docs": docs}


def _by_name(items):
    """줄의 스위치 칸(`toggle` · 플러그인의 `id`, D693)은 `test_harness_inventory_switches.py` 가 잰다 - 여기서는 읽기만 본다."""
    return {i["name"]: {k: v for k, v in i.items() if k not in ("toggle", "id")} for i in items}


def test_gemini_reads_user_settings_without_values_or_running_the_cli(world):
    body = harness_inventory.inventory("gemini")
    assert SECRET not in json.dumps(body)
    assert (body["supported"], body["harness"], body["harness_name"], body["isolated"]) == (True, "gemini", "Gemini CLI", False)
    assert body["mcp"]["method"] == {"label": "Read ~/.gemini/settings.json (user scope)", "live": False}
    servers = _by_name(body["mcp"]["items"])
    assert (servers["remote"]["transport"], servers["remote"]["target"], servers["remote"]["status"]) == \
        ("http", "https://mcp.example.com", "configured")
    assert (servers["events"]["transport"], servers["events"]["target"]) == ("sse", "https://sse.example.com")
    assert (servers["files"]["transport"], servers["files"]["target"]) == ("stdio", "npx @modelcontextprotocol/server-filesystem")
    assert servers["old-one"]["status"] == "disabled"
    assert body["plugins"] is None and body["live"] is None


def test_gemini_allow_list_turns_off_unlisted_servers(world):
    data = {**SETTINGS, "mcp": {"allowed": ["events"]}}
    (world["home"] / ".gemini" / "settings.json").write_text(json.dumps(data), encoding="utf-8")
    items = _by_name(harness_inventory.inventory("gemini")["mcp"]["items"])
    assert {n: s["status"] for n, s in items.items()} == {
        "remote": "disabled", "events": "configured", "files": "disabled", "old-one": "disabled"}


def test_gemini_cli_home_moves_the_settings_file(world, tmp_path, monkeypatch):
    other = tmp_path / "gemini-home"
    (other / ".gemini").mkdir(parents=True)
    (other / ".gemini" / "settings.json").write_text(json.dumps({"mcpServers": {"only-here": {"httpUrl": "https://x.example"}}}),
                                                     encoding="utf-8")
    monkeypatch.setenv("GEMINI_CLI_HOME", str(other))
    body = harness_inventory.inventory("gemini")
    assert set(_by_name(body["mcp"]["items"])) == {"only-here"}
    assert "gemini-home" in body["mcp"]["method"]["label"]


def test_broken_settings_file_is_one_safe_error_line(world):
    (world["home"] / ".gemini" / "settings.json").write_text("{ not json", encoding="utf-8")
    body = harness_inventory.inventory("gemini")
    assert body["mcp"]["items"] == [] and body["mcp"]["error"] == "~/.gemini/settings.json is not valid JSON"


def test_invalidate_drops_the_cached_config_layer(world):
    path = world["home"] / ".gemini" / "settings.json"
    assert "remote" in _by_name(harness_inventory.inventory("gemini")["mcp"]["items"])
    path.write_text(json.dumps({"mcpServers": {"fresh": {"httpUrl": "https://fresh.example"}}}), encoding="utf-8")
    assert "remote" in _by_name(harness_inventory.inventory("gemini")["mcp"]["items"])      # 10초 캐시
    harness_inventory.invalidate("gemini")
    assert set(_by_name(harness_inventory.inventory("gemini")["mcp"]["items"])) == {"fresh"}


def test_context_for_gives_the_inventory_context_in_a_scratch_folder(world):
    with harness_inventory.context_for(world["docs"]["gemini"]) as ctx:
        cwd = ctx.cwd
        assert (ctx.agent_id, ctx.family, ctx.isolated) == ("gemini", "gemini", False)
        assert cwd.is_dir() and not any(cwd.iterdir())
        assert ctx.env.get("NO_COLOR") == "1"
    assert not cwd.exists()
    with pytest.raises(ValueError):
        with harness_inventory.context_for(world["docs"]["mystery"]):
            pass
