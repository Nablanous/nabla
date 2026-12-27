"""Studio › Agents 의 폼이 읽는 표와 셈(D769) - `frontend/src/features/studio/agentForm.js` · `dshForm.js` 를 node 로 불러 서버의 표(`backend/studio_harness_builders.py` · `backend/harness.py`)와 맞대 본다.

화면은 켜는 말만 하고 서버의 칸은 끄는 말이 많아, 스위치 하나가 저장되는 설정의 어느 칸인가는 화면 쪽 표가 정한다. 표가 어긋나면 "켰는데 꺼진 채 저장된다" 가 된다 -
그래서 모든 하네스의 모든 줄을 한 번씩 눌러 보고, 그 값을 서버의 점검에 그대로 넣는다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from backend import agent_ids, harness, studio_harness_builders as builders

STUDIO = REPO_ROOT / "frontend" / "src" / "features" / "studio"
TOOL_ICON = REPO_ROOT / "frontend" / "src" / "components" / "ToolIcon.jsx"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [formPath, dshPath, inputPath] = process.argv.slice(2)
const form = await import(pathToFileURL(formPath).href)
const dsh = await import(pathToFileURL(dshPath).href)
const input = JSON.parse(readFileSync(inputPath, 'utf8'))

const rowsOf = (id, s, options) => [...form.kitRows(id, s, options), ...form.advancedRows(id, s)]
const shown = (row) => (row.options ? row.value : row.on)
const plain = ({ turn, ...row }) => row

// 처음 값에서 줄 하나씩 모든 값으로 눌러 본다. 그리고 모두 끄고, 모두 다시 켠다
function walk(id, options) {
  const start = form.formSettings(id, undefined, options)
  const turns = []
  for (const row of rowsOf(id, start, options)) {
    for (const value of row.options ? row.options.map((one) => one.value) : [true, false]) {
      const next = { ...start, ...row.turn(value) }
      const now = rowsOf(id, next, options).find((one) => one.key === row.key)
      const back = { ...next, ...now.turn(shown(row)) }
      turns.push({ key: row.key, value, shown: shown(now), settings: form.savedSettings(id, next), back: form.savedSettings(id, back) })
    }
  }
  const all = (s, want) => rowsOf(id, s, options).map((row) => row.key).reduce((now, key) => {
    const row = rowsOf(id, now, options).find((one) => one.key === key)
    return row.locked ? now : { ...now, ...row.turn(row.options ? (want ? row.options[0].value : row.options.at(-1).value) : want) }
  }, s)
  const off = all(start, false)
  const on = all(off, true)
  const look = (s) => ({ settings: form.savedSettings(id, s), rows: rowsOf(id, s, options).map(plain) })
  return { start: form.savedSettings(id, start), rows: rowsOf(id, start, options).map(plain), turns, off: look(off), on: look(on),
    effort: form.effortChoice(id, options), mode: form.modeChoice(id, options), limits: form.limitsOf(id, { ...start, autonomous: true }), lists: form.listsOf(id), provider: form.usesProvider(id),
    prompt: form.choosesPrompt(id), apps: form.takesApps(id), runsAs: form.runsAs(id) }
}

const out = {
  walks: Object.fromEntries(Object.entries(input.options).map(([id, options]) => [id, walk(id, options)])),
  again: input.saved.map(([id, settings]) => form.savedSettings(id, form.formSettings(id, settings, input.options[id]))),
  ids: input.names.map(([name, taken]) => form.agentIdOf(name, taken)),
  problems: input.drafts.map(([id, draft, taken]) => form.agentProblems(id, { ...draft, settings: { ...form.formSettings(id, undefined, input.options[id]), ...draft.settings } }, taken)),
  dsh: input.dsh.map(([fn, args]) => dsh[fn](...args)),
  plugins: input.plugins.map(([settings, options]) => {
    const { tools, groups } = dsh.pluginGroups(settings, options)
    const turned = (row) => ({ ...plain(row), off: row.turn(false).plugins, on_: row.turn(true).plugins })
    return { tools: tools.map(turned), groups: groups.map((group) => ({ ...group, rows: group.rows.map(turned) })) }
  }),
}
process.stdout.write(JSON.stringify(out))
"""

HARNESSES = sorted(builders.NON_DSH_HARNESSES)
KNOWN_CLI = lambda cmd: f"/bin/{cmd}"  # noqa: E731 - 하네스가 모두 깔린 PC


def _run(tmp_path, **given) -> dict:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    runner = tmp_path / "agent-form.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "input.json"
    data.write_text(json.dumps({"options": {}, "saved": [], "names": [], "drafts": [], "dsh": [], "plugins": [], **given}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(STUDIO / "agentForm.js"), str(STUDIO / "dshForm.js"), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture
def options(tmp_path, monkeypatch) -> dict:
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(tmp_path / "hermes-home"))
    return builders.catalog(which=KNOWN_CLI)["options"]


def _bag(settings: dict) -> dict:
    """차례가 뜻이 없는 목록(도구 이름들)을 차례 없이 견준다."""
    return {key: sorted(value) if isinstance(value, list) else value for key, value in settings.items()}


def _server(hid: str, settings: dict) -> tuple[dict, list[str]]:
    """서버의 점검 - (다듬은 설정, 까닭들)."""
    normalized, problems = builders._validate_and_normalize(
        {"harness": hid, "id": "form_agent", "name": "Form agent", "settings": settings}, which=KNOWN_CLI)
    return normalized["settings"], problems


def test_every_switch_and_choice_saves_what_the_screen_shows(tmp_path, options):
    walks = _run(tmp_path, options=options)["walks"]
    assert sorted(walks) == HARNESSES
    for hid, walk in walks.items():
        kept, problems = _server(hid, walk["start"])
        assert not problems and kept == walk["start"], (hid, problems)              # 처음 값 - 화면이 보이는 값을 모두 보내므로 서버가 채워 넣을 것이 없다
        for turn in walk["turns"]:
            at = (hid, turn["key"], turn["value"])
            kept, problems = _server(hid, turn["settings"])
            assert not problems and kept == turn["settings"], (at, problems)
            assert turn["shown"] == turn["value"], at                                # 누른 값이 그 줄에 그대로 보인다
            assert _bag(turn["back"]) == _bag(walk["start"]), at                     # 되돌리면 처음 값이다 - 다른 칸에 흔적이 남지 않는다


def test_turning_everything_off_and_on_again_never_leaves_a_hidden_state(tmp_path, options):
    for hid, walk in _run(tmp_path, options=options)["walks"].items():
        for name in ("off", "on"):
            kept, problems = _server(hid, walk[name]["settings"])
            assert not problems and kept == walk[name]["settings"], (hid, name, problems)
        still_on = [row["key"] for row in walk["off"]["rows"] if not row.get("options") and row["on"]]
        locked = [row["key"] for row in walk["off"]["rows"] if row.get("locked")]
        assert still_on == locked, hid                                                # 못 끄는 줄만 켜진 채 남는다(Hermes 의 마지막 도구)
        assert all(row["on"] for row in walk["on"]["rows"] if not row.get("options")), hid


def test_saved_settings_survive_the_form(tmp_path, options):
    saved = [
        ("hermes", {"source_profile": "personal", "provider": "nous", "model": "hermes-4", "effort": "high", "toolsets": ["web", "file"], "max_turns": 15, "connect_personal": True}),
        ("claude", {"model": "claude-opus-5-6", "effort": "max", "permission_mode": "plan", "prompt_mode": "replace", "allowed_tools": ["Read"], "disallowed_tools": ["Bash"], "strict_mcp": True,
                    "disable_slash_commands": True, "mcp": []}),
        ("codex", {"model": "gpt-5.6", "effort": "xhigh", "sandbox": "read-only", "web_search": "live", "prompt_mode": "append", "disable_subagents": False, "max_concurrent_agents": 4, "max_depth": 2,
                   "ignore_user_config": True}),
        ("opencode", {"mode": "subagent", "model": "", "variant": "low", "prompt_mode": "append", "permissions": {"bash": "ask", "edit": "deny"}, "pure": True, "disable_claude_code": True, "mcp": []}),
        ("kimi", {"model": "kimi-k3", "effort": "low", "permission_mode": "auto", "prompt_mode": "append", "allowed_tools": [], "disallowed_tools": ["Bash"], "disable_fanout": True, "max_swarm_concurrency": 8}),
        ("grok", {"model": "", "effort": "high", "permission_mode": "plan", "prompt_mode": "append", "allowed_tools": ["read_file"], "disallowed_tools": [], "disable_web_search": True,
                  "disable_subagents": True, "disable_memory": True, "max_turns": 30}),
        ("gemini", {"model": "gemini-4-pro", "approval_mode": "yolo", "disable_extensions": False, "extensions": ["lint", "docs"], "allowed_mcp_servers": ["docs"]}),
        ("pi", {"provider": "openai", "model": "gpt-5.6", "thinking": "xhigh", "prompt_mode": "append", "no_builtin_tools": False, "tools": ["read"], "exclude_tools": ["bash"], "no_extensions": True,
                "no_mcp": True, "no_skills": False, "no_context_files": True, "offline": True}),
        ("prime-agent", {"provider": "", "model": "", "thinking": "", "prompt_mode": "append", "no_builtin_tools": False, "tools": [], "no_extensions": False, "no_skills": True, "no_context_files": False,
                         "offline": False, "autonomous": True, "autonomous_max_turns": 12}),
    ]
    assert sorted(hid for hid, _ in saved) == HARNESSES
    for hid, settings in saved:
        kept, problems = _server(hid, settings)
        assert not problems and kept == settings, (hid, problems)                    # 이 시험의 값이 서버가 저장하는 꼴 그대로다
    assert _run(tmp_path, options=options, saved=saved)["again"] == [settings for _, settings in saved]


def test_every_tool_has_a_plain_name_and_a_drawn_icon(tmp_path, options):
    drawn = set(re.findall(r"\b(\w+): Icon\w+", TOOL_ICON.read_text(encoding="utf-8").split("const ICONS = {")[1].split("\n}")[0]))
    for hid, walk in _run(tmp_path, options=options)["walks"].items():
        kit = [row for row in walk["rows"] if row.get("icon")]
        raws = options[hid].get("tools") or options[hid].get("toolsets") or []
        assert set(raws) <= {row["key"] for row in kit}, hid                         # 서버가 받는 도구가 빠짐없이 선다
        assert {row["icon"] for row in kit} <= drawn, hid
        assert [row["key"] for row in kit if row["key"] in raws and row["icon"] == "tool"] == [], hid     # 표에 없는 이름은 렌치로 떨어진다 - 새 도구가 생기면 여기서 걸린다
        names = [row["name"] for row in walk["rows"]]
        assert len(set(names)) == len(names), hid                                    # 한 화면에 같은 이름의 줄이 둘 서지 않는다
        assert not [name for name in names if re.search(r"_|\b[a-z]+[A-Z]", name)], hid   # `web_fetch` · `todowrite` 같은 원래 이름은 툴팁에만 남는다


def test_choices_carry_the_values_the_server_knows(tmp_path, options):
    walks = _run(tmp_path, options=options)["walks"]
    for hid, walk in walks.items():
        for choice, lists in ((walk["effort"], ("efforts", "variants", "thinking")), (walk["mode"], ("permissions", "sandboxes", "approval_modes"))):
            known = next((options[hid][name] for name in lists if name in options[hid]), None)
            assert (choice is None) == (known is None), hid
            if choice is None:
                continue
            assert sorted(one["value"] for one in choice["options"]) == sorted(known), hid
            labels = [one["label"] for one in choice["options"]]
            assert all(labels) and len(set(labels)) == len(labels), hid
            assert choice["key"] in walk["start"], hid
        assert walk["prompt"] == ("prompt_modes" in options[hid]), hid
        assert walk["provider"] == ("provider" in walk["start"]) and walk["apps"] == ("mcp" in walk["start"]), hid
    assert [one["value"] for one in walks["opencode"]["runsAs"]] == ["primary", "subagent", "all"] and set(options["opencode"]["modes"]) == {"primary", "subagent", "all"}
    # 권한은 좁은 것부터 넓은 것으로 선다
    assert [one["label"] for one in walks["claude"]["mode"]["options"]] == ["Default", "Plan", "Allowed tools only", "Auto-edit", "Auto", "Full access"]
    assert [one["label"] for one in walks["codex"]["mode"]["options"]] == ["Read-only", "Edit files", "Full access"]


def test_numbers_and_names_are_refused_where_the_server_refuses_them(tmp_path, options):
    walks = _run(tmp_path, options=options)["walks"]
    draft = {"name": "Form agent", "description": "", "instructions": "", "id": None, "knowledge": {}}
    cases = []
    for hid, walk in walks.items():
        for limit in walk["limits"]:
            for value in (limit["min"] - 1, limit["min"], limit["max"], limit["max"] + 1):
                cases.append((hid, limit["key"], value, {**walk["start"], **({"autonomous": True} if hid == "prime-agent" else {})}))
        for text in ("gpt-5.6", "vendor/model:1@2+3", "two words", "x" * 121, "한글"):
            cases.append((hid, "model", text, walk["start"]))
        if walk["provider"]:
            for text in ("nous", "a b", "x" * 65, "vendor/model"):
                cases.append((hid, "provider", text, walk["start"]))
        for row in walk["lists"]:
            for text in ("read", "mcp__docs__*", "sp ace", "tool!"):
                cases.append((hid, row["key"], text, walk["start"]))
    listed = {(hid, row["key"]) for hid, walk in walks.items() for row in walk["lists"]}
    drafts = [[hid, {**draft, "settings": {key: str(value), **({"autonomous": True} if hid == "prime-agent" else {})}}, []] for hid, key, value, _ in cases]
    shown = _run(tmp_path, options=options, drafts=drafts)["problems"]
    for (hid, key, value, start), problems in zip(cases, shown):
        # 목록 칸은 빈칸도 이름 사이를 가른다 - 서버에는 갈라진 이름들이 간다
        sent = value.split() if (hid, key) in listed else value
        _, refused = _server(hid, {**start, key: sent})
        assert bool(problems) == bool(refused), (hid, key, value, problems, refused)
        assert not problems or list(problems) == [key], (hid, key, value, problems)


def test_ids_are_made_from_the_name_and_the_server_takes_them(tmp_path):
    names = [["Security auditor", []], ["보안 점검", []], ["보안 점검", ["agent"]], ["1st reviewer", []], ["Security auditor", ["security-auditor", "security-auditor-2"]], ["Nabla", []], ["del", []],
             ["CON", []], ["A very long name for an agent that never ends", ["a-very-long-name-for-an"]], ["", []], ["---", []]]
    ids = _run(tmp_path, names=names)["ids"]
    assert ids[0] == "security-auditor" and ids[4] == "security-auditor-3" and ids[1] == "agent" and ids[2] == "agent-2"
    for (name, taken), made in zip(names, ids):
        assert builders._ID_RE.fullmatch(made) and made not in agent_ids.RESERVED and made not in taken, (name, made)
        _, problems = builders._validate_and_normalize({"harness": "claude", "id": made, "name": "x", "settings": {}}, which=KNOWN_CLI)
        assert not problems, (name, made, problems)


# ── DeepSeek harness ──────────────────────────────────────────────────────────

DSH = {
    "permissions": list(harness.PERMISSIONS),
    "model_presets": [{"provider": "deepseek-official", "model": "deepseek-v4", "label": "DeepSeek V4", "api_key_env": "DEEPSEEK_API_KEY"}],
    "provider_keys": {"openrouter": "OPENROUTER_API_KEY"},
    "groups": [{"key": key, "hint": hint} for key, hint in harness.GROUP_ORDER],
    "presets": [{"id": "coder", "name": "Coder", "description": "Writes code", "broken": "", "headless": {"status": "ok"}}, {"id": "tui-only", "name": "", "description": "", "broken": "", "headless": {"status": "fails"}}],
    "plugins": [
        {"id": "tool-goal", "name": "@deepseek-ai/dsh-tool-goal", "group": "tools", "disabled": True, "conditional": False},
        {"id": "tool-bash", "name": "@deepseek-ai/dsh-tool-bash", "group": "tools", "disabled": False, "conditional": True},
        {"id": "tool-fs-search", "name": "@deepseek-ai/dsh-tool-fs-search", "group": "tools", "disabled": False, "conditional": False},
        {"id": "tool-fs", "name": "@deepseek-ai/dsh-tool-fs", "group": "tools", "disabled": False, "conditional": False},
        {"id": "tool-cordis", "name": "@deepseek-ai/dsh-tool-cordis", "group": "tools", "disabled": True, "conditional": False},
        {"id": "plan-mode", "name": "@deepseek-ai/dsh-plan-mode", "group": "agent", "disabled": True, "conditional": False},
    ],
}


def test_dsh_sends_only_what_differs_from_its_defaults(tmp_path):
    fresh = {"preset": "", "provider": "deepseek-official", "model": "deepseek-v4", "permission": "workspace-write", "plugins": {}, "mcp": [], "key": "", "keyName": None}
    own_key = {**fresh, "keyName": "MY_KEY", "key": "typed", "provider": " openrouter ", "model": " some/model "}
    saved = {"preset": "coder", "provider": "openrouter", "model": "some/model", "permission": "read-only", "plugins": {"tool-fs": False}, "mcp": ["docs"], "api_key_env": "OPENROUTER_API_KEY"}
    out = _run(tmp_path, dsh=[["dshSettings", [None, DSH]], ["dshBody", [fresh, DSH]], ["dshBody", [own_key, DSH]], ["dshSettings", [saved, DSH]], ["dshBody", [{**saved, "key": "", "keyName": None}, DSH]],
                              ["dshSettings", [{**saved, "api_key_env": "OTHER_KEY"}, DSH]], ["presetChoices", [DSH]], ["permissionChoices", [DSH]]],
               plugins=[[fresh, DSH], [{**fresh, "plugins": {"tool-fs": False, "tool-goal": True}}, DSH]])
    start, first, own, again, resent, other, presets, permissions = out["dsh"]
    assert start == fresh
    assert first == {"preset": "", "provider": "deepseek-official", "model": "deepseek-v4", "permission": "workspace-write", "plugins": {}, "mcp": [], "api_key": {"name": "DEEPSEEK_API_KEY", "value": ""}}
    assert own["provider"] == "openrouter" and own["model"] == "some/model" and own["api_key"] == {"name": "MY_KEY", "value": "typed"} and "key" not in own and "keyName" not in own
    assert again["keyName"] is None and again["key"] == "" and "api_key_env" not in again       # 제공자의 이름 그대로면 사람이 정한 이름이 아니다 - 제공자를 바꾸면 따라 바뀐다
    assert resent["plugins"] == {"tool-fs": False} and resent["api_key"]["name"] == "OPENROUTER_API_KEY"
    assert other["keyName"] == "OTHER_KEY"
    assert [(one["value"], one["label"], bool(one.get("disabled"))) for one in presets] == [("", "Default", False), ("coder", "Coder", False), ("tui-only", "Tui Only", True)]
    assert [one["value"] for one in permissions] == list(harness.PERMISSIONS)

    plain, changed = out["plugins"]
    # 다른 하네스와 같은 이름 · 그림 · 차례
    assert [(row["icon"], row["name"]) for row in plain["tools"]] == [("read", "Files"), ("search", "Search files"), ("shell", "Terminal"), ("todo", "Goals"), ("tool", "Cordis")]
    assert [(group["title"], [row["name"] for row in group["rows"]]) for group in plain["groups"]] == [("Agent", ["Plan mode"])]
    by_key = {row["key"]: row for row in plain["tools"]}
    assert by_key["tool-bash"]["on"] is True and by_key["tool-bash"]["on_"] == {} and by_key["tool-bash"]["off"] == {"tool-bash": False}     # 운영체제가 정하는 것은 끄는 것만 싣는다
    assert by_key["tool-goal"]["on"] is False and by_key["tool-goal"]["on_"] == {"tool-goal": True} and by_key["tool-goal"]["off"] == {}
    now = {row["key"]: row for row in changed["tools"]}
    assert now["tool-fs"]["on"] is False and now["tool-goal"]["on"] is True
    assert now["tool-fs"]["on_"] == {"tool-goal": True}                                         # 기본값으로 되돌리면 적지 않는다


def test_dsh_problems_name_the_field(tmp_path):
    draft = {"name": "Coder", "description": "", "instructions": "", "id": None, "knowledge": {}}
    good = {"preset": "", "provider": "deepseek-official", "model": "deepseek-v4", "permission": "workspace-write", "plugins": {}, "mcp": [], "key": "", "keyName": None}
    cases = [({}, []), ({"model": " "}, ["model"]), ({"provider": ""}, ["provider"]), ({"keyName": "MY KEY"}, ["keyName"]), ({"model": "two words"}, ["model"])]
    out = _run(tmp_path, dsh=[["dshProblems", [{**draft, "settings": {**good, **more}}, [], DSH]] for more, _ in cases]
               + [["dshProblems", [{**draft, "name": " ", "id": "Bad id", "settings": good}, [], DSH]], ["dshProblems", [{**draft, "id": "used", "settings": good}, ["used"], DSH]]])["dsh"]
    assert [list(problems) for problems in out[:-2]] == [fields for _, fields in cases]
    assert list(out[-2]) == ["name", "id"] and out[-1] == {"id": "Already in use"}
