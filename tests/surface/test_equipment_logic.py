"""에이전트가 장착한 것의 판정(D769) - `features/agent-hub/equipment.js`(상세의 장착판)와 `toolChoices.js`(고르기 창)를 node 로 불러 표로 잰다.

장착판은 네 곳의 답(로스터 문서 · 엔진 목록의 줄 · Studio 도구 목록 · MCP 등록)을 한 줄기로 합친다. 같은 도구가 두 번 서거나 빠지지 않는가, 이름에 메일이 실려 나가지 않는가를
보고, 화면이 "서버와 같은 뜻" 이라 적어 둔 판정 셋은 서버의 함수로 직접 맞대 본다: 읽기 전용 에이전트가 잃는 도구(`chat_engine._read_only_tools`), 붙이고 뗄 수 있는
에이전트(`studio_library.target`), 붙일 수 있는 서버(`chat_engine._overlay_mcp_entry`). 아는 앱을 알아보는 규칙 자체(`resolver.serverApp`)의 표는 test_agent_logo_map.py 에 있다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from backend import builder_library, chat_engine, permissions, roster, skill_store, studio_library

SRC = REPO_ROOT / "frontend" / "src"
LOGOS = SRC / "assets" / "agent-logos" / "MANIFEST.json"

# 호출 한 줄은 [모듈, 이름, 인자들]. 인자의 "@serverApp" 은 로고 표로 만든 진짜 판정으로 바꿔 넣는다. 함수가 아니면 값을 돌려준다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [src, logos, callsPath] = process.argv.slice(2)
const load = (name) => import(pathToFileURL(`${src}/${name}`).href)
const mods = { equipment: await load('features/agent-hub/equipment.js'), choices: await load('features/agent-hub/toolChoices.js') }
const { serverApp } = (await load('lib/agentLogoMap.js')).createLogoResolver(JSON.parse(readFileSync(logos, 'utf8')))
const real = (value) => (value === '@serverApp' ? serverApp : value && typeof value === 'object' && !Array.isArray(value)
  ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, item === '@serverApp' ? serverApp : item])) : value)
process.stdout.write(JSON.stringify(JSON.parse(readFileSync(callsPath, 'utf8')).map(([module, name, args]) => {
  const target = mods[module][name]
  return (typeof target === 'function' ? target(...args.map(real)) : target) ?? null
})))
"""


@pytest.fixture
def js(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")

    def run(*calls):
        (tmp_path / "runner.mjs").write_text(RUNNER, encoding="utf-8")
        (tmp_path / "calls.json").write_text(json.dumps([[*call[:2], list(call[2:])] for call in calls], ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run([node, str(tmp_path / "runner.mjs"), str(SRC).replace("\\", "/"), str(LOGOS), str(tmp_path / "calls.json")],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert proc.returncode == 0, proc.stderr[-2000:]
        return json.loads(proc.stdout)
    return run


def icons() -> set[str]:
    """`components/ToolIcon.jsx` 가 아는 그림의 이름 - 모르는 이름은 조용히 렌치가 된다."""
    text = (SRC / "components" / "ToolIcon.jsx").read_text(encoding="utf-8")
    names = set(re.findall(r"(\w+): Icon\w+", text[text.index("const ICONS = {"):text.index("export default")]))
    assert len(names) >= 20
    return names


# ── 하네스가 처음부터 가진 도구 ─────────────────────────────────────────
def test_which_harness_an_agent_runs_on(js):
    cases = [
        (({"harness_id": "claude"},), "claude"),
        (({"harness_id": "Claude"},), "claude"),
        (({"harness_id": "cursor-agent"},), "cursor-agent"),
        (({"harness_id": "claude"}, "codex"), "codex"),                                  # CLI 가 스스로 말한 이름이 먼저다
        (({"engine": {"model_id": "claude-opus-5-6"}},), "claude"),                       # 하네스 칸이 없는 편은 모델이 말한다
        (({"engine": {"model_id": "anthropic/claude-sonnet-5-6"}},), "claude"),
        (({"engine": {"model_id": "Antigravity-Pro"}},), "agy"),
        (({"harness_id": "my-own-cli", "engine": {"model_id": "grok-5"}},), "grok"),
        (({"harness_id": "my-own-cli"},), None),
        (({},), None),
        ((None,), None),
    ]
    out = js(*[("equipment", "harnessFamily", *args) for args, _ in cases])
    assert out == [want for _, want in cases]


def test_every_harness_shows_its_own_tools_once_and_with_a_picture(js):
    """무리에 이름이 없는 도구가 있으면 그 하네스의 상세가 통째로 죽는다 - 표의 모든 하네스를 그려 본다."""
    [table] = js(("equipment", "BUILTIN_TOOLS"))
    assert len(table) >= 14 and all(table.values())
    known = icons()
    kits = js(*[("equipment", "builtinKit", {"harness_id": family}) for family in table])
    for family, kit in zip(table, kits):
        ids = [item["id"] for item in kit]
        assert ids and len(set(ids)) == len(ids), family                                  # 무리마다 한 줄이다
        assert {item["icon"] for item in kit} <= known, family
        assert all(item["kind"] == "builtin" and item["blocked"] is False and item["key"] == f"builtin:{item['id']}" for item in kit), family
        told = [name for item in kit for name in (re.findall(r"\((.*)\)", item["title"]) or [item["name"]])[0].split(", ")]
        assert sorted(told) == sorted(table[family]), family                              # 원래 이름은 하나도 빠지지 않고 툴팁에 남는다


def test_the_claude_kit_reads_as_seven_things(js):
    [kit] = js(("equipment", "builtinKit", {"harness_id": "claude"}))
    assert [(item["name"], item["title"]) for item in kit] == [
        ("Read files", "Read files (Read)"), ("Search files", "Search files (Glob, Grep)"), ("Edit files", "Edit files (Edit, Write, NotebookEdit)"),
        ("Terminal", "Terminal (Bash, PowerShell)"), ("Web", "Web (WebFetch, WebSearch)"), ("Subagents", "Subagents (Agent)"), ("Workflows", "Workflows (Workflow)"),
    ]


def test_a_tool_named_like_its_group_is_not_said_twice(js):
    [cursor, agy, unknown] = js(("equipment", "builtinKit", {"harness_id": "cursor"}), ("equipment", "builtinKit", {"harness_id": "agy"}), ("equipment", "builtinKit", {"harness_id": "nobody"}))
    assert [item["title"] for item in cursor] == ["Read files (Read)", "Edit files (Edit)", "Terminal", "Search files (Search)", "Web (Web search)"]
    assert [item["title"] for item in agy] == ["Read files", "Edit files", "Terminal", "Browser", "Web (Web search)", "Subagents"]
    assert unknown == []                                                                   # 모르는 하네스의 도구를 지어내지 않는다


def test_an_agent_made_in_studio_is_not_said_to_have_tools_its_form_may_block(js):
    """막은 도구를 아는 것은 그 폼뿐이다. 하네스의 목록을 그대로 보이면 막은 터미널을 가진 것처럼 말한다."""
    made = {"harness_id": "opencode", "agent_class": "base", "specialized": True}
    [studio, found] = js(("equipment", "builtinKit", made), ("equipment", "builtinKit", {**made, "specialized": False}))
    assert studio == [] and [item["id"] for item in found] == ["read", "edit", "shell", "search", "web"]


def test_a_group_is_blocked_only_when_nothing_of_it_is_left(js):
    claude = {"harness_id": "claude"}
    [fan, partly, none] = js(
        ("equipment", "builtinKit", claude, {"engineRow": {"disallowedTools": ["Agent", "Workflow"]}}),
        ("equipment", "builtinKit", claude, {"engineRow": {"disallowedTools": ["Write", "NotebookEdit", "WebFetch"]}}),
        ("equipment", "builtinKit", claude, {"engineRow": {"disallowedTools": None}}))
    assert {item["id"]: item["title"] for item in fan if item["blocked"]} == {
        "agents": "Subagents - blocked by this agent’s permission limit", "workflow": "Workflows - blocked by this agent’s permission limit"}
    assert not [item for item in partly if item["blocked"]]
    assert {item["id"]: item["title"] for item in partly}["edit"] == "Edit files (Edit)" and {item["id"]: item["title"] for item in partly}["web"] == "Web (WebSearch)"
    assert not [item for item in none if item["blocked"]]


@pytest.mark.parametrize("family", ["claude", "codex", "antigravity"])
def test_a_read_only_agent_loses_exactly_the_tools_the_chat_engine_takes_away(js, family):
    """상한이 읽기 전용인 Claude 편은 오버레이가 편집 · 셸 도구를 뺀다. 그 목록(서버)과 흐려진 무리(화면)가 어긋나면 없는 도구가 있다고 말하게 된다."""
    [table] = js(("equipment", "BUILTIN_TOOLS"))
    for ceiling in chat_engine.CEILINGS:
        taken = set(chat_engine._read_only_tools([], ceiling, family))
        [kit] = js(("equipment", "builtinKit", {"harness_id": family}, {"engineRow": {"permissionCeiling": ceiling, "disallowedTools": []}}))
        left = [name for item in kit if not item["blocked"] for name in (re.findall(r"\((.*)\)", item["title"]) or [item["name"]])[0].split(", ")]
        assert sorted(left) == sorted(tool for tool in table[family] if tool not in taken), ceiling
        assert bool([item for item in kit if item["blocked"]]) is (family == "claude" and ceiling in permissions.READ_ONLY), ceiling


# ── 누구에게 붙이고 뗄 수 있는가 ─────────────────────────────────────────
MINE = {"id": "writer", "name": "Writer", "source": "user", "runtime": "cli", "provenance": {"made_as": "custom"}}
EQUIPPABLE = {
    "own-specialized": (MINE, True),
    "base-of-a-harness": ({**MINE, "provenance": {"source": "harness-catalog"}}, False),
    "made-by-the-harness-form": ({**MINE, "provenance": {"made_as": "base", "source": "form"}, "specialized": True}, False),
    "shipped": ({**MINE, "source": "builtin"}, False),
    "no-known-source": ({key: value for key, value in MINE.items() if key != "source"}, False),
    "second-account": ({**MINE, "account": {"id": "work", "vendor": "claude"}}, False),
}


@pytest.mark.parametrize("case", EQUIPPABLE)
def test_the_screen_and_the_server_agree_on_who_can_be_equipped(js, monkeypatch, case):
    doc, allowed = EQUIPPABLE[case]
    [answer] = js(("equipment", "canEquip", {**doc, "agent_class": roster.agent_class(doc)}))          # 응답의 `agent_class` 는 서버의 판정이다
    monkeypatch.setattr(roster, "get_agent", lambda ident: doc)
    try:
        server = studio_library.target(doc["id"]) is doc
    except skill_store.SkillError:
        server = False
    assert answer is allowed is server


def test_nobody_is_equippable_without_a_document(js):
    assert js(("equipment", "canEquip", None), ("equipment", "canEquip", {})) == [False, False]


# ── 붙어 있는 Studio 도구 ───────────────────────────────────────────────
TOOLS = [
    {"id": "tag", "name": "Tag", "description": "Make a tag", "operation": "template", "attachedAgentIds": ["writer"]},
    {"id": "outline", "name": "Outline", "description": "", "operation": "template", "attachedAgentIds": []},
    {"id": "notes-server", "name": "Notes", "description": "Search notes", "operation": "mcp", "attachedAgentIds": ["writer", "other"]},
]


def test_tools_come_from_the_document_and_from_the_library_once_each(js):
    agent = {"id": "writer", "studioToolIds": ["outline", "tag"], "harness": {"skills": ["studio_tool_tag.md", "review.md", "studio_tool_Bad.md"]}}
    [items] = js(("equipment", "agentTools", agent, TOOLS))
    assert [(item["key"], item["name"], item["title"]) for item in items] == [
        ("tool:tag", "Tag", "Tag - Make a tag"), ("tool:outline", "Outline", "Outline"), ("tool:notes-server", "Notes", "Notes - Search notes")]
    assert {(item["kind"], item["icon"], item["blocked"]) for item in items} == {("tool", "tool", False)}


def test_a_tool_is_named_by_its_id_until_the_library_answers(js):
    """도서관을 읽기 전에도 문서가 든 도구는 선다. 하이픈이 든 서버의 프리셋은 문서에 해시 열쇠로 남는데(`builder_library.preset_key`), 도서관이 답한 뒤에는 그 열쇠가 아니라 도구로만 선다."""
    preset = builder_library.preset_key("notes-server")
    agent = {"id": "writer", "studioToolIds": ["gone", preset]}
    [before, after, elsewhere] = js(("equipment", "agentTools", agent), ("equipment", "agentTools", agent, TOOLS), ("equipment", "agentTools", {**agent, "id": "reader"}, TOOLS))
    assert [item["id"] for item in before] == ["gone", preset]
    assert [(item["id"], item["name"]) for item in after] == [("gone", "gone"), ("tag", "Tag"), ("notes-server", "Notes")]          # 지워진 도구의 이름은 남고 열쇠는 사라진다
    assert [item["id"] for item in elsewhere] == ["gone"]


def test_a_broken_document_holds_nothing(js):
    broken = [None, {}, {"id": "a", "studioToolIds": "tag", "harness": {"skills": "studio_tool_tag.md", "mcp": {"a": 1}}}, {"id": "a", "studioToolIds": [None, 3, ""], "harness": None}]
    assert js(*[("equipment", "agentTools", doc) for doc in broken]) == [[]] * 4
    assert js(*[("equipment", "agentServers", doc) for doc in broken]) == [[]] * 4


# ── 붙어 있는 MCP 서버 ─────────────────────────────────────────────────
SERVERS = [
    {"id": "linear", "name": "Linear", "transport": "stdio"},
    {"id": "parts-db", "name": "Parts database · owner@example.test", "transport": "stdio"},
    {"id": "mail", "name": "owner@example.test", "transport": "stdio"},
    {"id": "notes-server", "name": "Notes", "transport": "stdio"},
]


def test_a_known_app_stands_as_the_app_and_a_server_of_ones_own_as_a_plug(js):
    agent = {"id": "writer", "harness": {"mcp": ["linear", "parts-db"]}}
    [items] = js(("equipment", "agentServers", agent, {"servers": SERVERS, "serverApp": "@serverApp"}))
    assert [(item["key"], item["app"], item["icon"], item["name"]) for item in items] == [
        ("mcp:linear", "linear", None, "Linear"), ("mcp:parts-db", None, "mcp", "Parts database")]
    assert "@" not in json.dumps(items)                                                    # 이름에 든 주소는 타일에도 툴팁에도 실리지 않는다(D703)


def test_servers_of_the_document_and_of_chat_stand_once_and_tools_are_not_servers(js):
    """빌더의 도구는 Chat 에서 `studio_<id>` 서버로, 프리셋은 제 서버의 이름으로 돈다 - 둘 다 Tools 묶음에 이미 서 있다."""
    agent = {"id": "writer", "studioToolIds": ["tag"], "harness": {"mcp": ["linear", "linear", "notes-server"]}}
    row = {"mcpServers": ["linear", "studio_tag", "studio_other", "extra", "notes-server"]}
    [items, alone] = js(("equipment", "agentServers", agent, {"engineRow": row, "tools": TOOLS, "servers": SERVERS, "serverApp": "@serverApp"}),
                        ("equipment", "agentServers", {"id": "reader", "harness": {"mcp": ["notes-server"]}}, {"tools": TOOLS, "servers": SERVERS, "serverApp": "@serverApp"}))
    assert [item["id"] for item in items] == ["linear", "studio_other", "extra"]
    assert [item["id"] for item in alone] == ["notes-server"]                              # 도구로 붙지 않은 에이전트에게는 그냥 서버다


def test_servers_attached_in_the_studio_form_stand_like_the_others(js):
    [items] = js(("equipment", "agentServers", {"id": "writer", "harness": {"mcp": ["linear"]}}, {"attached": ["parts-db", "linear"], "servers": SERVERS, "serverApp": "@serverApp"}))
    assert [(item["key"], item["name"]) for item in items] == [("mcp:linear", "Linear"), ("mcp:parts-db", "Parts database")]


def test_a_server_that_is_nothing_but_an_address_falls_back_to_its_id(js):
    [items] = js(("equipment", "agentServers", {"id": "writer", "harness": {"mcp": ["mail", "unregistered"]}}, {"servers": SERVERS, "serverApp": "@serverApp"}))
    assert [item["name"] for item in items] == ["mail", "unregistered"]


def test_the_tooltip_keeps_the_given_name_when_the_app_took_its_place(js):
    [own, renamed, plain, bare] = js(
        ("equipment", "serverItem", "mcp:a", "parts", "Parts", "@serverApp"),
        ("equipment", "serverItem", "mcp:b", "linear-mcp", "linear-mcp", "@serverApp"),
        ("equipment", "serverItem", "cli:c", "parts", "Parts", "@serverApp", "parts.example.test"),
        ("equipment", "serverItem", "cli:d", "parts", "Parts", "@serverApp", ""))
    assert (own["name"], own["title"], own["kind"], own["blocked"]) == ("Parts", "Parts - MCP server", "mcp", False)
    assert (renamed["app"], renamed["name"], renamed["title"]) == ("linear", "Linear", "Linear (linear-mcp) - MCP server")
    assert plain["title"] == "Parts - parts.example.test" and bare["title"] == "Parts"


# ── 고르기 창 ─────────────────────────────────────────────────────────
LOCAL = {"id": "parts", "name": "Parts", "transport": "stdio", "command": "parts-server", "args": [], "enabled": True, "env": {}, "secret_env": []}
CHOICES = {
    "local": ({}, None),
    "local-with-an-allowed-variable": ({"env": {"PYTHONUTF8": "1"}}, None),
    "remote": ({"transport": "http", "command": "", "url": "https://parts.example.test/mcp"}, "Remote server. Works in teams"),
    "turned-off": ({"enabled": False}, "Turned off"),
    "needs-a-secret": ({"secret_env": ["PARTS_KEY"]}, "Needs a secret. Works in teams"),
    "id-of-the-engine": ({"id": "t3-notes"}, "Reserved ID. Works in teams"),
    "id-of-nablas-own-tools": ({"id": "nabla-tools"}, "Reserved ID"),
}


@pytest.mark.parametrize("case", CHOICES)
def test_a_server_that_cannot_be_attached_says_why(js, case):
    change, why = CHOICES[case]
    assert js(("choices", "serverBlock", {**LOCAL, **change})) == [why]


OFFERED = {name: change for name, (change, _) in CHOICES.items()} | {
    "local-with-an-ordinary-variable": {"env": {"LOG_LEVEL": "debug"}},
    "allowed-variable-with-a-wrong-value": {"env": {"PYTHONUTF8": "yes"}},
}


@pytest.mark.parametrize("case", OFFERED)
def test_the_picker_offers_exactly_the_servers_the_chat_engine_can_load(js, case):
    """고를 수 있게 둔 서버를 서버가 거절하면 사람은 엉뚱한 까닭("비밀이 없는 켜진 서버만")을 읽고 막힌다. 거절될 서버는 까닭과 함께 눌리지 않아야 한다."""
    server = {**LOCAL, **OFFERED[case]}
    [why] = js(("choices", "serverBlock", server))
    loads = chat_engine._overlay_mcp_entry(server) is not None
    assert (why is None) is loads, f"화면의 까닭 {why!r}, 엔진이 싣는가 {loads}"


def test_the_first_reason_is_the_one_a_person_cannot_change(js):
    [remote, off] = js(("choices", "serverBlock", {**LOCAL, "transport": "http", "enabled": False, "secret_env": ["PARTS_KEY"]}),
                       ("choices", "serverBlock", {**LOCAL, "enabled": False, "secret_env": ["PARTS_KEY"]}))
    assert (remote, off) == ("Remote server. Works in teams", "Turned off")


def test_rows_are_in_name_order_and_answer_to_id_name_and_description(js):
    [tools, servers] = js(
        ("choices", "toolRows", [{"id": "z_tag", "name": "Alpha"}, {"id": "a_tag", "name": "Zulu", "description": "Makes a TAG"}]),
        ("choices", "serverRows", [
            {**LOCAL, "id": "zeta", "name": "", "notes": "Ask owner@example.test first"},
            {**LOCAL, "id": "parts", "name": "Parts · owner@example.test", "transport": "http"},
            {**LOCAL, "id": "notes-server", "name": "Notes"},
        ], TOOLS))
    assert [(row["key"], row["name"], row["description"], row["block"]) for row in tools] == [("tool:z_tag", "Alpha", "", None), ("tool:a_tag", "Zulu", "Makes a TAG", None)]
    assert tools[1]["text"] == "a_tag zulu makes a tag"                                     # 찾기는 소문자로 읽는다
    assert [(row["key"], row["name"], row["block"]) for row in servers] == [("mcp:parts", "Parts", "Remote server. Works in teams"), ("mcp:zeta", "zeta", None)]   # 도구가 데리고 온 서버는 도구로 이미 선다
    assert "@" not in json.dumps(servers)
