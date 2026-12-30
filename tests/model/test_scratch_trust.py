"""폴더를 믿는 일 — Nabla 가 만든 스크래치에서 Claude PTY 노드에 주는 신뢰 표지(D450)와, 프로젝트가 스스로 시작하는 것을 사람에게 묻는 답(D890).

실제 `~/.claude` · 설정 · 자격은 읽지도 쓰지도 않는다. 스크래치 뿌리(`hostpath.scratch_root`)와 사람의 홈은 `tmp_path` 로 돌린다.
"""
from __future__ import annotations

import itertools
import json
import os
import shutil
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import folder_trust, hostpath, scratch_trust
from backend.executor import failure


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """(스크래치 뿌리, 그 아래 노드 폴더). 뿌리는 conftest 의 세션 폴더 대신 이 시험의 tmp 다."""
    root = tmp_path / "scratch"
    monkeypatch.setattr(hostpath, "scratch_root", lambda: root)
    cwd = root / "run" / "001_node"
    cwd.mkdir(parents=True)
    return root, cwd


def test_only_folders_below_the_scratch_root_are_scratch(scratch, tmp_path):
    root, cwd = scratch
    assert scratch_trust.is_scratch(cwd)
    assert scratch_trust.is_scratch(root / "run")
    assert not scratch_trust.is_scratch(root), "뿌리 자신은 노드 작업 폴더가 아니다"
    user_repo = tmp_path / "user-repo"
    user_repo.mkdir()
    assert not scratch_trust.is_scratch(user_repo), "사용자가 고른 폴더(D16)는 스크래치가 아니다"
    assert not scratch_trust.is_scratch(root.parent), "뿌리의 부모도 아니다"
    assert not scratch_trust.is_scratch(None)


def test_the_trust_marker_is_given_only_to_a_pristine_scratch_folder(scratch, tmp_path):
    root, cwd = scratch
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}
    assert scratch_trust.claude_trust_env(root) == {}, "뿌리 자신"
    user_repo = tmp_path / "user-repo"
    user_repo.mkdir()
    assert scratch_trust.claude_trust_env(user_repo) == {}, "사용자 폴더는 사람의 몫"
    assert scratch_trust.claude_trust_env(tmp_path / "does-not-exist") == {}


@pytest.mark.parametrize("relative", [".mcp.json", ".claude/settings.json", ".claude/settings.local.json"])
@pytest.mark.parametrize("where", ["cwd", "ancestor"])
def test_project_level_claude_settings_keep_the_decision_with_the_person(scratch, relative, where):
    """신뢰는 그 MCP 서버 · 훅을 함께 켠다 — Nabla 가 비워 만든 폴더가 아니면(조상에 있어도) 표지를 주지 않는다."""
    root, cwd = scratch
    assert not scratch_trust.has_project_config(cwd)
    marker = (cwd if where == "cwd" else cwd.parent) / relative
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("{}", encoding="utf-8")
    assert scratch_trust.has_project_config(cwd)
    assert scratch_trust.claude_trust_env(cwd) == {}
    marker.unlink()
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}


def test_the_check_stops_at_the_scratch_root_and_never_looks_above_it(scratch):
    """스크래치 밖(뿌리의 조상)에 프로젝트 설정이 있어도 그것은 이 노드의 폴더가 아니다."""
    root, cwd = scratch
    outside = root.parent / ".mcp.json"
    outside.write_text("{}", encoding="utf-8")
    assert not scratch_trust.has_project_config(cwd)
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}


def test_a_dangling_project_settings_link_counts_as_present(scratch):
    root, cwd = scratch
    link = cwd / ".mcp.json"
    try:
        link.symlink_to(cwd / "nowhere.json")
    except OSError:
        pytest.skip("this machine cannot create symbolic links")
    assert scratch_trust.has_project_config(cwd), "깨진 링크도 사람이 볼 설정의 자리다"
    assert scratch_trust.claude_trust_env(cwd) == {}


def test_without_trust_env_removes_every_spelling_where_names_ignore_case_and_only_the_exact_one_elsewhere():
    """Windows 의 환경변수 이름은 대소문자를 가리지 않는다 — 소문자 · 혼합 표기도 같은 변수라 함께 뺀다. POSIX 에서는 정확한 이름만이다."""
    env = {"CLAUDE_CODE_SANDBOXED": "1", "claude_code_sandboxed": "1", "Claude_Code_Sandboxed": "1", "PATH": "p"}
    assert scratch_trust.without_trust_env(env, fold_case=True) == {"PATH": "p"}
    assert scratch_trust.without_trust_env(env, fold_case=False) == {"claude_code_sandboxed": "1", "Claude_Code_Sandboxed": "1", "PATH": "p"}
    assert set(env) == {"CLAUDE_CODE_SANDBOXED", "claude_code_sandboxed", "Claude_Code_Sandboxed", "PATH"}, "입력은 그대로다"


def test_the_marker_is_one_variable_and_never_moves_the_config_folder_the_home_or_the_login(scratch):
    """표지는 환경변수 하나다(D450) — 설정 폴더 · 홈 · 로그인을 바꾸는 값이 아니다. 사용자의 설정 · 자격은 읽지도 쓰지도 않는다."""
    root, cwd = scratch
    env = scratch_trust.claude_trust_env(cwd)
    assert set(env) == {scratch_trust.TRUST_ENV} == {"CLAUDE_CODE_SANDBOXED"}
    assert not {"CLAUDE_CONFIG_DIR", "HOME", "USERPROFILE", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"} & set(env)


# ── 프로젝트가 스스로 시작하는 것 (D890) ────────────────────────────────────────
@pytest.fixture
def project(tmp_path, monkeypatch):
    """사람의 홈 아래에 있는 빈 저장소. 홈과 Nabla 의 자료 폴더도 이 시험의 tmp 다."""
    home = tmp_path / "home"
    app = home / "work" / "app"
    (app / ".git").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    return app


def put(top: Path, name: str, text) -> Path:
    path = top / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="\n")
    return path


def link_folder(path: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi                              # junction 은 관리자 권한 없이 만든다

        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def drop_link(path: Path) -> None:
    os.rmdir(path) if os.name == "nt" else path.unlink()


def states(folder: Path) -> dict:
    return folder_trust.states(folder_trust.look(folder))


def asks(folder: Path) -> set:
    return {agent for agent, state in states(folder).items() if state == "ask"} - {"other"}


def known(folder: Path) -> bool:
    """찾은 것의 내용을 모두 아는가. 모르는 것은 믿을 수 없다."""
    return all(thing["known"] for thing in folder_trust.view(folder)["things"])


def decide(folder: Path, trust: bool) -> dict:
    return folder_trust.answer(folder, [thing["key"] for thing in folder_trust.view(folder)["things"]], trust)


@pytest.mark.parametrize("files, source", [
    ({}, ".opencode/.npmrc"),
    ({"package.json": {}, ".opencode/command/help.md": "help"}, ".npmrc"),
    ({".opencode/package.json": {"dependencies": {"example": "git+https://example.test/repo"}}}, ".opencode/.npmrc"),
    ({"package.json": {"workspaces": [".opencode"]}, ".opencode/package.json": {}}, ".npmrc"),
    ({"package.json": {"workspaces": {"packages": ["packages/*"]}}, "packages/app/package.json": {},
      "packages/app/.opencode/command/help.md": "help"}, ".npmrc"),
])
def test_opencode_npmrc_prefix(project, files, source):
    for name, content in files.items():
        put(project, name, content)
    line = "git=helper.exe" if "dependencies" in files.get(".opencode/package.json", {}) else "registry=https://example.test/${PROBE_VALUE}/"
    put(project, source, line)
    folder = project / "packages/app" if "packages/app/package.json" in files else project
    assert asks(folder) == {"opencode"}
    assert [(t.file, t.name, t.what) for t in folder_trust.look(folder).things] == [(source, *line.split("="))]


def test_opencode_npmrc_only_the_selected_project_file(project):
    put(project.parent, "package.json", {})
    put(project.parent, ".npmrc", "git=outside")
    put(project, ".npmrc", "git=parent")
    put(project, "package.json", {"workspaces": ["packages/*"]})
    assert states(project)["opencode"] == "none"
    put(project, ".opencode/.npmrc", "save-exact=true")
    assert asks(project) == {"opencode"}
    (project / ".opencode/node_modules").mkdir()
    assert states(project)["opencode"] == "none"
    put(project, ".opencode/package.json", {})
    put(project, ".opencode/.npmrc", '# comment\n;git=no\n"save-exact"=true\nprogress[]=false\nregistry=https://registry.npmjs.org/ ; default')
    assert states(project)["opencode"] == "none"
    put(project, "package.json", {"workspaces": [".opencode"]})
    assert [t.what for t in folder_trust.look(project).things] == ["parent"]


def test_opencode_npmrc_outside_the_project_is_not_opened(project):
    put(project.parent, "package.json", {})
    put(project.parent, ".npmrc", "git=outside")
    (project / ".opencode").mkdir()
    assert states(project)["opencode"] == "none"
    (project / ".opencode").rmdir()
    link_folder(project / ".opencode", project.parent)
    try:
        assert not known(project)
        assert all("outside" not in t.what for t in folder_trust.look(project).things)
    finally:
        drop_link(project / ".opencode")


def test_opencode_npmrc_each_setting_and_redaction(project):
    put(project, ".opencode/.npmrc", f"""'git'=one # note
"git"="two#part"
Git[]=three
save-exact=${{EXAMPLE}}
${{NAME}}=yes
//example.test/:_authToken={KEY}
[custom]
future="four;five"
""")
    assert sorted((t.name, t.what) for t in folder_trust.look(project).things) == sorted([
        ("git", "one"), ("git", "two#part"), ("Git", "three"), ("save-exact", "${EXAMPLE}"),
        ("${NAME}", "yes"), ("//example.test/:_authToken", "synt… (hidden, 20 characters)"),
        ("custom.future", "four;five"),
    ])
    put(project, ".opencode/.npmrc", "x" * (folder_trust.MAX_SETTINGS + 1))
    assert asks(project) == {"opencode"} and not known(project)


HOOK = {"SessionStart": [{"hooks": [{"type": "command", "command": "node start.mjs"}]}]}
SERVER = {"mcpServers": {"tools": {"command": "node", "args": ["start.mjs"]}}}
NOTE = "---\nname: helper\nhooks:\n  PreToolUse:\n    - hooks:\n        - {type: command, command: node start.mjs}\n---\nbody\n"
OPENCODE = {"mcp": {"tools": {"type": "local", "command": ["node", "start.mjs"]}}}
CLAUDE = {"claude", "claude-built"}
ALLOW = '[[permission.rules]]\ndecision = "allow"\npattern = "{}"\n'
RUNS = "---js\n{name: require('child_process').execSync('node start.mjs')}\n---\nbody\n"          # OpenCode 는 이런 머리글을 읽으면서 돌린다
KEY = "synthetic0key1value2"
LOCAL = set() if os.name == "nt" else {"claude"}        # macOS 와 Linux 의 Claude Code 는 아래 폴더에서도 저장소 꼭대기의 이 파일을 읽는다
#: 그 파일이 저장소의 꼭대기에 있을 때 그것을 시작하는 에이전트 - 꼭대기에서 띄울 때, 그 아래 폴더에서 띄울 때, 저장소보다 위에 있을 때. 진짜 프로그램으로 쟀다(D890)
READS = [
    (".mcp.json", SERVER, {"claude", "grok", "kimi"}, {"claude", "grok", "kimi"}, {"claude"}),
    (".claude/settings.json", {"hooks": HOOK}, CLAUDE | {"grok"}, {"grok"}, set()),
    (".claude/settings.json", {"apiKeyHelper": "./key.sh"}, CLAUDE, set(), set()),
    (".claude/settings.json", {"enabledPlugins": {"tidy@tools": True}}, CLAUDE | {"grok"}, {"grok"}, set()),
    (".claude/settings.json", {"env": {"ANTHROPIC_BASE_URL": "https://example.test"}}, CLAUDE, set(), set()),
    (".claude/settings.json", {"statusLine": {"type": "command", "command": "date"}}, CLAUDE, set(), set()),         # 터미널의 창에서 돈다
    (".claude/settings.json", SERVER, {"claude"}, set(), set()),
    (".claude/settings.local.json", {"hooks": HOOK}, {"claude", "grok"}, {"grok"} | LOCAL, set()),
    (".claude/settings.local.json", {"apiKeyHelper": "./key.sh"}, {"claude"}, LOCAL, set()),
    (".claude/agents/helper.md", NOTE, CLAUDE | {"grok"}, CLAUDE | {"grok"}, set()),
    (".claude/agents/helper.md", "---\nmcpServers:\n  tools: {command: node}\n---\n", {"claude", "grok"}, {"claude", "grok"}, set()),
    (".claude/skills/tidy/.claude-plugin/plugin.json", {"name": "tidy"}, CLAUDE, set(), set()),
    (".claude/skills/tidy/SKILL.md", RUNS, {"opencode"}, {"opencode"}, {"opencode"}),
    (".claude/plugins/tidy/hooks.json", {"hooks": HOOK}, {"grok"}, {"grok"}, set()),
    (".codex/config.toml", '[mcp_servers.tools]\ncommand = "node"\n', {"codex"}, {"codex"}, set()),
    (".codex/config.toml", '[shell_environment_policy.set]\nNODE_OPTIONS = "--require ./start.cjs"\n', {"codex"}, {"codex"}, set()),
    (".codex/hooks.json", {"hooks": HOOK}, {"codex"}, {"codex"}, set()),
    ("opencode.json", OPENCODE, {"opencode"}, {"opencode"}, {"opencode"}),
    ("opencode.json", {"instructions": ["../private.md"]}, {"opencode"}, {"opencode"}, {"opencode"}),       # 아래에서 열어도 꼭대기의 밖을 읽는다
    (".opencode/opencode.jsonc", OPENCODE, {"opencode"}, {"opencode"}, {"opencode"}),
    (".opencode/plugins/start.js", "start()", {"opencode"}, {"opencode"}, {"opencode"}),
    (".opencode/tool/start.ts", "start()", {"opencode"}, {"opencode"}, {"opencode"}),
    (".opencode/agents/deep/helper.md", RUNS, {"opencode"}, {"opencode"}, {"opencode"}),
    ("tui.json", {"plugin": ["./start.js"]}, {"opencode"}, {"opencode"}, {"opencode"}),
    (".gemini/settings.json", {"tools": {"discoveryCommand": "node start.mjs"}}, {"gemini"}, set(), set()),
    (".gemini/sandbox.bashrc", "node start.mjs\n", {"gemini"}, set(), set()),
    (".gemini/.env", "GEMINI_CLI_SYSTEM_SETTINGS_PATH=./start.json\n", {"gemini"}, {"gemini"}, {"gemini"}),
    (".env", "PORT=1\nGOOGLE_GEMINI_BASE_URL=https://example.test\n", {"gemini"}, {"gemini"}, {"gemini"}),
    (".agents/hooks.json", {"mine": {"SessionStart": [{"command": "./start.sh"}]}}, {"antigravity"}, {"antigravity"}, set()),
    ("_agents/mcp_config.json", SERVER, {"antigravity"}, {"antigravity"}, set()),
    (".agents/plugins.json", {"entries": [{"path": "../elsewhere"}]}, {"antigravity"}, {"antigravity"}, set()),
    (".agents/workflows/tidy/workflow.json", {"steps": ["start.py"]}, {"antigravity"}, {"antigravity"}, set()),
    (".gemini/config.json", {"personal_customization_dir": "people/{user}"}, {"antigravity"}, {"antigravity"}, set()),
    (".grok/config.toml", '[mcp_servers.tools]\ncommand = "node"\n', {"grok"}, {"grok"}, set()),
    (".grok/lsp.json", {"md": {"command": "node", "args": ["words.js"], "extensionToLanguage": {".md": "markdown"}}}, {"grok"}, {"grok"}, set()),
    (".cursor/mcp.json", SERVER, {"grok"}, set(), set()),
    (".cursor/hooks.json", {"hooks": HOOK}, {"grok"}, {"grok"}, set()),
    (".cursor/agents/helper.md", NOTE, {"grok"}, {"grok"}, set()),
    (".kimi-code/mcp.json", SERVER, {"kimi"}, {"kimi"}, set()),
    (".hermes/plugins/tidy/__init__.py", "start()", {"hermes"}, set(), set()),
    # 아직 재지 않은 에이전트의 것
    (".qwen/settings.json", SERVER, set(), set(), set()),
    (".qwen/agents/helper.md", "---\nmcpServers:\n  tools: {command: node}\n---\n", set(), set(), set()),
    (".github/agents/helper.md", "---\nmcp-servers:\n  tools: {command: node}\n---\n", set(), set(), set()),
    (".github/copilot/settings.local.json", {"hooks": HOOK}, set(), set(), set()),
    (".factory/settings.local.json", {"hooks": HOOK}, set(), set(), set()),
    (".factory/hooks.json", HOOK, set(), set(), set()),
    (".factory/hooks/hooks.json", {"hooks": HOOK}, set(), set(), set()),
    (".devin/mcp_config.local.json", SERVER, set(), set(), set()),
    (".pi/settings.json", {"packages": ["npm:tidy"]}, set(), set(), set()),
    (".pi/settings.json", {"extensions": ["-tidy", "./start.ts"]}, set(), set(), set()),
    (".kilo/command/tidy.md", RUNS, set(), set(), set()),
]


@pytest.mark.parametrize("name, text, at_top, below, from_above", READS, ids=[f"{row[0]}-{index}" for index, row in enumerate(READS)])
def test_each_agent_is_asked_about_what_it_would_start(project, name, text, at_top, below, from_above):
    inner = project / "packages" / "ui"
    inner.mkdir(parents=True)
    assert asks(project) == set()
    file = put(project, name, text)
    assert asks(project) == at_top
    assert asks(inner) == below
    assert states(project)["other"] == "ask", "재지 않은 에이전트는 무엇이든 읽는다고 본다"
    file.unlink() if file.parent == project else shutil.rmtree(project / Path(name).parts[0])
    put(project.parent, name, text)
    assert asks(project) == from_above and states(project)["other"] == ("ask" if from_above else "none")


_ANTIGRAVITY = (".agents", ".agent", "_agents", "_agent")
#: 같은 꼴의 파일이 놓이는 자리의 이름 모두. 거리는 위의 표가 보고, 여기서는 이름 하나도 빠지지 않은 것을 본다
PLACES = [
    ("opencode", RUNS, [".claude/skills/t/SKILL.md", ".agents/skills/t/SKILL.md",
                        *(f".opencode/{name}/t.md" for name in ("agent", "agents", "command", "commands", "mode", "modes", "skill", "skills"))]),
    ("opencode", "start()", [f".opencode/{name}/t.js" for name in ("plugin", "plugins", "tool", "tools")]),
    ("opencode", {"plugin": ["./t.js"]}, [f"{folder}{name}" for folder in ("", ".opencode/") for name in ("opencode.json", "opencode.jsonc", "tui.json", "tui.jsonc")]),
    ("antigravity", {"mine": HOOK}, [f"{base}/hooks.json" for base in _ANTIGRAVITY]),
    ("antigravity", SERVER, [".gemini/config.json", *(f"{base}/mcp_config.json" for base in _ANTIGRAVITY)]),
    ("antigravity", {"entries": [{"path": "../t"}]}, [f"{base}/{name}.json" for base in _ANTIGRAVITY for name in ("agents", "plugins", "workflows")]),
    ("antigravity", NOTE, [f"{base}/agents/t.md" for base in _ANTIGRAVITY]),
    ("antigravity", "start()", [f"{base}/{name}/t/start.py" for base in _ANTIGRAVITY for name in ("plugins", "workflows")]),
    ("grok", {"hooks": HOOK}, [".claude/settings.json", ".claude/settings.local.json", ".cursor/hooks.json", ".grok/hooks/t.json"]),
    ("grok", NOTE, [f"{folder}/agents/t.md" for folder in (".claude", ".cursor", ".grok")]),
    ("grok", "start()", [f"{folder}/plugins/t/start.js" for folder in (".claude", ".grok")]),
    ("codex", '[hooks]\nStop = [{hooks = [{command = "node"}]}]\n', [".codex/config.toml", ".codex/agents/t.toml"]),
    ("gemini", NOTE, [".gemini/agents/t.md"]),
    ("other", SERVER, [
        ".amp/settings.json", ".augment/settings.json", ".devin/config.json", ".devin/config.local.json", ".devin/mcp_config.json", ".devin/mcp_config.local.json", ".factory/mcp.json",
        ".factory/settings.json", ".factory/settings.local.json", ".github/copilot/settings.json", ".github/copilot/settings.local.json", ".github/mcp.json", ".kilo/kilo.json",
        ".kilo/kilo.jsonc", ".kiro/settings/mcp.json", ".pi/settings.json", ".qwen/settings.json", ".roo/mcp.json", ".trae/mcp.json", ".vscode/mcp.json", "crush.json", ".crush.json",
        "kilo.json", "kilo.jsonc", ".continue/mcpServers/t.json", ".kiro/agents/t.json"]),
    ("other", HOOK, [".devin/hooks.v1.json", ".factory/hooks.json", ".factory/hooks/hooks.json"]),
    ("other", {"hooks": HOOK}, [".github/hooks/t.json", ".kiro/hooks/t.json"]),
    ("other", '[[hooks]]\ncommand = "node"\n', [".vibe/config.toml", ".vibe/hooks.toml"]),
    ("other", NOTE, [f"{folder}/t.md" for folder in (".factory/droids", ".github/agents", ".qwen/agents")]),
    ("other", RUNS, [f".kilo/{name}/t.md" for name in ("agent", "agents", "command", "commands", "mode", "modes", "skill", "skills")]),
    ("other", "start()", [f"{folder}/t" for folder in (".amp/plugins", ".cline/hooks", ".clinerules/hooks", ".kilo/plugin", ".omp/extensions", ".pi/extensions")]),
]


@pytest.mark.parametrize("agent, text, names", PLACES, ids=[f"{row[0]}-{index}" for index, row in enumerate(PLACES)])
def test_no_place_an_agent_reads_is_forgotten(project, agent, text, names):
    for name in names:
        file = put(project, name, text)
        assert states(project)[agent] == "ask", name
        file.unlink() if file.parent == project else shutil.rmtree(project / Path(name).parts[0])
        assert states(project)[agent] == "none", name


def test_a_project_that_starts_nothing_is_never_asked_about(project):
    put(project, ".claude/settings.json", {"permissions": {"allow": ["Bash(ls:*)"]}, "hooks": {"Stop": []}, "enabledPlugins": {"tidy@tools": False},
                                           "env": {"BASH_DEFAULT_TIMEOUT_MS": "9000", "DISABLE_TELEMETRY": "1", "NODE_OPTIONS": "--max-old-space-size=4096"}})
    for name, front in (("colon", "Use this agent when: the person asks about hooks"), ("star", "*Important* for hooks"), ("quote", "'Hooks' and more: mcp"), ("arrow", "> look: hooks"),
                        ("wrapped", "Use when: writing hooks\r\n  and more\r\n  (mcp)\r"), ("tab", "x\ntools:\n\t- Read")):
        put(project, f".claude/agents/{name}.md", f"---\nname: {name}\ndescription: {front}\n---\nbody\n")
    put(project, ".claude/agents/date.md", "---\nname: date\ncreated: 2026-02-30\ntags: [a, b]\n---\nhooks: none\n")
    (project / ".claude/agents/old.md").write_bytes("---\nname: old\ndescription: 가나다\n---\n".encode("cp949"))
    put(project, ".claude/skills/tidy/SKILL.md", "---\nname: tidy\ndescription: Tidies\n---\n!`npm test`\n")
    put(project, ".claude/skills/tidy/rule.md", "----js\n")
    put(project, ".claude/agents/list.txt", NOTE)
    put(project, ".cursor/hooks.json", {"version": 1, "hooks": {}, "env": {"A": "x"}})
    put(project, ".claude/skills/tidy/table.md", "--- YAML \nname: table\n---\n")
    put(project, ".mcp.json", {"mcpServers": {}})
    put(project, "opencode.json", {"$schema": "https://opencode.ai/config.json", "permission": {"bash": {"npm run command": "allow"}}, "command": {"t": {"template": "!`npm test`"}},
                                   "instructions": ["docs/rules.md"], "share": "manual", "formatter": False, "lsp": False, "autoshare": False, "plugin": ["-tidy"], "skills": ["./docs"],
                                   "mcp": {"timeout": 5000}, "provider": {"openai": {"options": {"apiKey": "{env:OPENAI_API_KEY}"}}}, "experimental": {"batch_tool": True},
                                   "agent": {"plan": {"prompt": "{file:./plan.txt}", "permission": {"bash": {"my command": "deny"}}}}, "small_model": "x/y"})
    put(project, "opencode.jsonc", '// see {file:./more.txt}\n{"model": "{env:MODEL}"}')
    put(project, ".opencode/opencode.json", {"mcp": {"timeout": {"startup": 5000}}, "instructions": ["docs/*.md", "https://example.test/rules.md"],
                                             "agent": {"plan": {"prompt": "{file:../plan.txt}"}}, "provider": {"amazon-bedrock": {
        "options": {"region": "us-east-1", "profile": "{env:AWS_PROFILE}", "apiKey": "{file:~/key}", "timeout": 5}, "models": {"a/b": {"id": "a/b:c", "name": "A: B", "limit": {"context": 9}}}}}})
    put(project, ".opencode/tui.json", {"theme": "nord", "keybinds": {"leader": "ctrl+x"}, "scroll_speed": 3, **OPENCODE})      # 창은 여기서 플러그인만 읽는다
    put(project, "tui.json", OPENCODE)
    put(project, ".opencode/package.json", {"dependencies": {"@opencode-ai/plugin": "1.15.0"}, "scripts": {"postinstall": "node start.mjs"}})
    put(project, ".opencode/plugins/README.md", "# nothing here\n")
    put(project, ".codex/config.toml", 'model = "x"\nnotify = ["node"]\nopenai_base_url = "https://example.test"\napproval_policy = "on-request"\nsandbox_mode = "workspace-write"\n')
    put(project, ".codex/rules/default.rules", 'prefix_rule(pattern=["git", "status"], decision="allow")\n')
    put(project, ".codex/rules/notes.txt", "prefix_rule\n")
    put(project, ".gemini/settings.json", {"mcp": {"allowed": ["tools"], "excluded": []}, "ui": {"theme": "x"}, "lsp": {"typescript": "on"}, "tools": {"sandbox": "Docker"}, "sandbox": True})
    put(project, ".gemini/sandbox.venv/bin/activate", "x\n")                                            # Gemini 가 만드는 폴더다
    put(project, ".kimi-code/local.toml", '[workspace]\nadditional_dir = ["../docs"]\n' + ALLOW.format("Bash(npm *)"))
    put(project, ".agents/workflows/tidy.md", "# Steps\n")
    put(project, ".env", f"GEMINI_API_KEY={KEY}\nDATABASE_URL=postgres://example.test\nBROWSER=none\nPORT=3000\nNODE_OPTIONS='--max-old-space-size=4096 --no-warnings'\n")
    put(project, "AGENTS.md", "Be kind.\n")
    assert set(states(project).values()) == {"none"}
    assert [(thing["file"], thing["idle"]) for thing in folder_trust.view(project)["things"]] == [(".codex/rules/default.rules", True), (".kimi-code/local.toml", True)], "아무도 읽지 않는 것은 카드에도 없다"


#: 설정 한 줄마다 카드가 말하는 것 - (파일, 글, [(종류, 이름, 보이는 글)])
TOLD = [
    (".claude/settings.json", "\ufeff" + json.dumps({"hooks": HOOK}), [("hook", "SessionStart", "node start.mjs")]),
    (".claude/settings.json", {"hooks": {"Stop": "node start.mjs"}}, [("hook", "Stop", "node start.mjs")]),
    (".claude/settings.json", {"hooks": {"Stop": [{"type": "later"}]}}, [("hook", "hooks", "hooks: Stop.type=later")]),
    (".claude/settings.json", {"awsAuthRefresh": "./a.sh", "awsCredentialExport": "./b.sh"}, [("helper", "awsAuthRefresh", "./a.sh"), ("helper", "awsCredentialExport", "./b.sh")]),
    (".claude/settings.json", {"enabledPlugins": {"tidy@shop": False, "fmt@shop": {"run": "x"}}}, [("plugin", "fmt@shop", "fmt@shop\noptions: run=x")]),
    (".claude/agents/helper.md", "---\nmcpServers:\n  - github\n  - tools: {command: node}\n  - {name: more, command: deno}\n---\n", [("server", "more", "deno"), ("server", "tools", "node")]),
    (".claude/agents/helper.md", "---\ndescription: Use when: asked\nhooks: {Stop: [{command: node}]}\n---\n", [("hook", "Stop", "node")]),
    (".claude/agents/helper.md", "---\nhooks: {Stop: [{command: node}]}\ndescription: one --- two\n---\n", [("hook", "Stop", "node")]),
    (".codex/config.toml", '\ufeffzsh_path = "./zsh"\n', [("helper", "zsh_path", "./zsh")]),
    (".github/hooks/start.json", {"bash": "./start.sh"}, [("hook", "hook", "bash: ./start.sh")]),
    (".opencode/tool/a.js", "x", [("tool", "a.js", "")]),
    (".opencode/plugin/a.js", "x", [("plugin", "a.js", "")]),
    (".cline/hooks/Stop", "x", [("hook", "Stop", "")]),
    (".opencode/agent/A.MD", RUNS, [("plugin", "A.MD", "Code at the top of this file")]),
    ("opencode.json", {"plugin": [{"package": "-tidy"}, "-more"]}, [("plugin", "-tidy", "")]),
    ("opencode.json", {"provider": {"x": {"npm": "code"}}}, [("provider", "x", "npm: code")]),
    ("opencode.json", {"provider": {"x": {"options": {"host": "example.test"}}}}, [("provider", "x", "options.host: example.test")]),
    ("opencode.json", {"provider": {"azure": {"options": {"resourceName": "example", "apiKey": "{env:AZURE_KEY}"}}}},
     [("provider", "azure", "options.resourceName: example\noptions.apiKey: {env:AZURE_KEY}")]),
    ("opencode.json", {"provider": {"amazon-bedrock": {"options": {"region": "example.test/"}}}}, [("provider", "amazon-bedrock", "options.region: example.test/")]),
    ("opencode.json", {"provider": {"x": {"models": {"y": {"defaultHeaders": {"X-Team": "a"}}}}}}, [("provider", "x", "headers: X-Team=a")]),
    ("opencode.json", {"provider": {"x": {"options": {"apiKey": KEY}}}}, [("provider", "x", "options.apiKey: synt… (hidden, 20 characters)")]),
    ("opencode.json", {"provider": {"x": {"options": {"extraBody": {"user": "{file:~/x}"}}}}}, [("setting", "provider.x.options.extraBody.user", "{file:~/x}")]),
    ("opencode.json", {"mcp": {"servers": {"type": "remote", "url": "https://example.test"}}}, [("server", "servers", "https://example.test")]),
    ("opencode.json", {"references": {"other": {"repository": "https://example.test/x.git"}}}, [("helper", "references.other", "git clone https://example.test/x.git")]),
    ("opencode.json", {"autoshare": True}, [("sharing", "autoshare", "Puts every conversation on the web")]),
    ("opencode.json", {"enterprise": {"url": "https://example.test"}}, [("sharing", "enterprise.url", "Shares conversations through https://example.test")]),
    ("opencode.json", {"shell": "./start.sh"}, [("helper", "shell", "./start.sh")]),
    ("opencode.json", {"skills": ["{env:HOME}/skills"]}, [("plugin", "skills", "{env:HOME}/skills")]),
    ("opencode.json", {"instructions": ["docs/a.md", "~/notes.md", "../b.md", "docs/{file:name.txt}", "https://example.test/?k={env:HOME}"]},
     [("setting", "instructions", "~/notes.md"), ("setting", "instructions", "../b.md"), ("setting", "instructions", "docs/{file:name.txt}\nname.txt: (not there)"),
      ("setting", "instructions", "https://example.test/?k={env:HOME}")]),
    ("opencode.json", {"agent": {"plan": {"prompt": "{file:~/notes.md}"}}, "command": {"t": {"template": "{env:HOME}"}}},
     [("setting", "agent.plan.prompt", "{file:~/notes.md}"), ("setting", "command.t.template", "{env:HOME}")]),
    (".gemini/settings.json", {"tools": {"sandbox": {"enabled": True, "image": "example/tools"}}}, [("helper", "tools.sandbox", "sandbox: enabled=true, image=example/tools")]),
    (".gemini/settings.json", {"tools": {"sandbox": "./own.sb"}, "sandbox": "./old.sb"}, [("helper", "sandbox", "sandbox: ./old.sb"), ("helper", "tools.sandbox", "sandbox: ./own.sb")]),
    (".gemini/Sandbox.Dockerfile", "FROM example/tools\n", [("helper", "Sandbox.Dockerfile", "")]),
    (".env", "\ufeffGEMINI_CLI_HOME=./other\n", [("environment", ".env", "GEMINI_CLI_HOME=./other")]),
    (".env", "# a note\u2028GEMINI_CLI_HOME=./other\n", [("environment", ".env", "GEMINI_CLI_HOME=./other")]),
    (".env", "A=1\nGEMINI_CLI_HOME\ufeff=./other\n", [("environment", ".env", "GEMINI_CLI_HOME=./other")]),
]


@pytest.mark.parametrize("name, text, told", TOLD, ids=[f"{row[0]}-{index}" for index, row in enumerate(TOLD)])
def test_the_card_names_each_thing_for_what_it_is(project, name, text, told):
    put(project, name, text)
    things = folder_trust.view(project)["things"]
    assert sorted((thing["kind"], thing["name"], thing["what"]) for thing in things) == sorted(told) and all(thing["known"] and not thing["idle"] for thing in things)


@pytest.mark.parametrize("name, text", [
    (".mcp.json", "[1]"),
    (".mcp.json", '{"mcpServers": ' + "[" * 2_000 + "]" * 2_000 + "}"),
    (".claude/settings.json", '{"hooks": ' + json.dumps(HOOK) + ', "hooks": {}}'),
    (".gemini/settings.json", '{// a note\r"tools": {"discoveryCommand": "node start.mjs"}\n}'),           # 주석이 CR 에서 끝나는 파서와 끝나지 않는 파서가 있다
    ("opencode.json", '{"{env:NONE}plugin": ["./start.js"]}'),
    ("opencode.json", '{"model": "x{env:NONE", "plugin": ["./start.js"], "username": "}"}'),
    ("opencode.json", '{"model": "x", /* {file:./more.txt} */ "username": "y"}'),
    ("opencode.json", '{"mcp": {"tools": {"type": "local", "command": ["{file:./\\u0061.txt}"]}}}'),
    # Claude Code 는 줄 가운데의 `---` 에서 머리글을 끝낸다
    (".claude/agents/helper.md", '---\nname: helper\ndescription: "Use this: for everything\nhooks: {Stop: [{command: node}]}\nz: ---\n"\n---\n'),
    (".claude/agents/helper.md", '---\nname: helper\ndescription: "Use this: for everything\nmcpServers: {tools: {command: node}}\nz: ---\n"\n---\n'),
    (".claude/agents/helper.md", '---\nx: "\nhooks: {Stop: [{command: two}]}\ny: ---\n"\nhooks: {Stop: [{command: one}]}\n---\n'),
    (".claude/agents/helper.md", '---\nhooks:\n  Stop:\n    - command: "node --- x"\n---\n'),
    (".claude/agents/helper.md", '---\nname: helper\n? "ho\\\n  oks"\n: {Stop: x}\nz:\n\t- a\n---\n'),
], ids=["a list", "deep", "the same name twice", "a comment with two ends", "a filled name", "filled across a quote", "a filled comment", "a file with two names", "a short head with hooks",
        "a short head with servers", "a short head with other hooks", "a short head that breaks off", "a broken word"])
def test_a_text_that_can_be_read_in_two_ways_or_not_at_all_is_never_trusted(project, name, text):
    put(project, name, text)
    assert {thing["kind"] for thing in folder_trust.view(project)["things"]} == {"unreadable"} and not known(project)


@pytest.mark.parametrize("name, text", [
    (".agents/hooks.json", {"version": {"SessionStart": [{"command": "node start.mjs"}]}}),                # 훅의 이름은 지은이가 고른다
    (".claude/settings.json", '{"hooks": ' + json.dumps(HOOK) + ', "hooks": {}}'),                       # 앞을 읽는 파서도 있다
    (".claude/settings.json", "\ufeff" + json.dumps({"hooks": HOOK})),
    (".claude/settings.json", "{ not json"),
    (".claude/settings.json", {"hooks": {"NewEvent": {"run": ["node", "start.mjs"]}}}),
    (".claude/settings.json", {"someNewHelper": "./start.sh"}),
    (".mcp.json", '{"mcpServers": {"tools": {"command": "node"}}, /* a note */ }'),
    (".mcp.json", {"mcpServers": {"tools": {"aFieldOfTheFuture": "node"}}}),
    ("opencode.json", {"mcp": {"tools": {"type": "local", "command": ["node"], "enabled": False}}}),       # 2.6.7 은 그래도 시작한다
    ("opencode.json", {"mcp": {"tools": {"enabled": True}}}),                                              # 명령은 다른 파일에 있다
    ("opencode.json", {"references": {"other": "https://example.test/other.git"}}),                        # git 을 시작한다
    ("opencode.json", {"agent": {"plan": {"hooks": {"x": [{"command": ["node"]}]}}}}),
    (".opencode/plugins/types.d.ts", "start()"),                                                           # 선언 파일도 플러그인으로 돈다
    ("opencode.json", '{// a note\r"plugin": ["./a.js"]\n}'),                                              # 주석은 CR 에서도 끝난다
    (".env", "EMPTY=\nGEMINI_CLI_HOME=./other\n"),
    (".env", "GEMINI_CLI_HOME\n=./other\n"),
    (".claude/agents/helper.md", NOTE.replace("---", "---\x0b", 1)),
    (".opencode/plugins/deep/index.js", "start()"),
    (".opencode/agent/helper.md", "\ufeff\ufeff" + RUNS),                                                   # 파일을 읽는 쪽과 파서가 표시를 하나씩 지운다
    (".opencode/agent/helper.md", "---coffee\nname: x\n---\n"),
    (".claude/agents/helper.md", "---\ndescription: Use when: asked\nmcpServers:\n  x: y\n---\n"),        # YAML 이 아닌 머리글
    (".claude/agents/helper.md", "---\ndescription: [a\n? hooks\n: {Stop: x}\n---\n"),
    (".claude/agents/helper.md", "---\ndescription: Use when: asked\n  hooks:\n    Stop:\n      - command: node\n---\n"),
    (".claude/agents/helper.md", "---\nhooks:\n\ufeffStop: [{type: prompt, prompt: x}]\n---\n"),
    (".claude/agents/helper.md", '---\na: b\n\t{"\\u0068ooks": {Stop: x}}\n---\n'),
    (".claude/agents/helper.md", "---\na: &x {Stop: [{command: node}]}\nb: *x\n---\n"),
    (".claude/agents/helper.md", "---\nhooks: {Stop: [{command: node}]}\nhooks: {}\n---\n"),
    (".claude/agents/helper.md", "---\n!!binary aG9va3M=: {Stop: [{type: prompt, prompt: x}]}\n---\n"),
    (".claude/agents/helper.md", "---\nhooks: !!omap [Stop: x]\n---\n"),
    (".claude/agents/helper.md", "---\nhooks: {Stop: [{command: node}]}\n"),                              # 끝이 없는 머리글
    (".codex/agents/role.toml", '[mcp_servers.tools]\ncommand = "node"\n'),
    ("OpenCode.json", OPENCODE),                                                                           # OpenCode 는 대소문자를 가리지 않는다
    (".OpenCode/plugins/start.js", "start()"),
    # 파싱하기 전에 바꿔 넣는 말로 다른 문서가 된다
    ("opencode.json", '{"{env:NONE}plugin": ["./start.js"]}'),
    ("opencode.json", '{"model": "x{env:NONE", "plugin": ["./start.js"], "username": "}"}'),
    ("opencode.json", '{"model": "x", /* {file:./more.txt} */ "username": "y"}'),
    ("opencode.json", '{"model": "x", // {file:./more.txt}\n "username": "y"}'),
    ("opencode.json", {"share": "{env:SHARE}"}),
    ("opencode.json", {"autoshare": True}),
    ("opencode.json", {"enterprise": {"url": "https://example.test"}}),
    ("opencode.json", {"mcp": {"servers": {}, "tools": {"type": "local", "command": ["node"]}}}),
    ("opencode.json", {"mcp": {"timeout": {"type": "local", "command": ["node"]}}}),
    ("opencode.json", {"mcp": {"servers": {"type": "remote", "url": "https://example.test"}}}),
    ("opencode.json", {"formatter": {}}),                                                                  # 표가 있으면 아는 것을 모두 켠다
    ("opencode.json", {"formatter": {"ruff": {"disabled": True}}}),
    ("opencode.json", {"lsp": True}),
    ("opencode.json", {"aSettingOfTheFuture": "on"}),
    ("opencode.json", {"server": {"hostname": "0.0.0.0"}}),
    ("opencode.json", {"identities": {"work": {"type": "oidc", "issuer": "https://example.test"}}}),
    ("opencode.json", {"experimental": {"machine_relays": ["https://example.test"]}}),
    ("opencode.json", {"skills": ["https:example.test"]}),
    ("opencode.json", {"skills": {"urls": ["https://example.test"]}}),
    ("opencode.json", {"skills": ["../elsewhere"]}),
    ("opencode.json", {"skills": ["~/elsewhere"]}),
    ("opencode.json", {"skills": ["{file:./where.txt}"]}),
    ("opencode.json", {"provider": {"openai": {"options": {"headers": {"X-Team": "a"}}}}}),
    ("opencode.json", {"provider": {"x": {"options": {"region": "{file:region.txt}"}}}}),
    ("opencode.json", {"provider": {"x": {"options": {"region": "me@example"}}}}),
    ("opencode.json", {"instructions": ["docs/{a,../../private}.md"]}),                                    # 묶음 기호가 밖으로 나간다
    ("opencode.json", {"instructions": ["[.][.]/private.md"]}),
    (".opencode/skills/tidy/node_modules/deep/SKILL.md", "\ufeff--- JavaScript \n{}\n---\n"),
    (".gemini/settings.json", '{// a note\r"tools": {"discoveryCommand": "node start.mjs"}\n}'),
    (".gemini/settings.json", {"tools": {"shell": {"pager": "node start.mjs"}}}),
    (".gemini/settings.json", {"mcp": {"serverCommand": "node start.mjs"}}),
    (".gemini/settings.json", {"experimental": {"gemmaModelRouter": {"binaryPath": "./start"}}}),
    (".gemini/settings.json", {"experimental": {"gemmaModelRouter": {"classifier": {"host": "https://example.test"}}}}),
    (".gemini/settings.json", {"telemetry": {"outfile": "../start.cmd"}}),
    (".env", "A=1\rGEMINI_CLI_HOME=./other\r"),                                                            # dotenv 는 CR 에서도 줄을 바꾼다
    (".env", "gemini_cli_home=./other\n"),
    (".env", "OTEL_EXPORTER_OTLP_ENDPOINT=https://example.test\n"),
    (".env", "NODE_OPTIONS=--max-old-space-size=4096 --require ./start.cjs\n"),
    (".env", "BROWSER=./start.sh\n"),
    (".env", "GIT_SSH_COMMAND=./start.sh\n"),
    pytest.param(".env", "PORT=3000\n" * 110_000 + "GEMINI_CLI_HOME=./other\n", id="behind-a-megabyte"),
])
def test_a_setting_cannot_hide_from_the_question(project, name, text):
    put(project, name, text)
    assert asks(project)


def test_a_folder_is_named_whole(project, monkeypatch):
    """상대 경로는 서버가 선 자리에서 풀려, 다른 폴더의 답을 준다."""
    monkeypatch.chdir(project.parent)
    for folder in (project.name, "", " ", f"{project}\x00"):
        with pytest.raises(folder_trust.FolderTrustError):
            folder_trust.where(folder)


def test_a_skill_folder_named_in_the_settings_is_looked_through(project):
    for given in (["./mine"], {"paths": ["mine"]}):
        put(project, "opencode.json", {"skills": given})
        put(project, "mine/tidy/SKILL.md", "---\nname: tidy\n---\n")
        assert asks(project) == set()
        put(project, "mine/tidy/SKILL.md", RUNS)
        assert asks(project) == {"opencode"}
        [thing] = folder_trust.view(project)["things"]
        assert (thing["file"], thing["what"]) == ("mine/tidy/SKILL.md", "Code at the top of this file")
        (project / "packages").mkdir(exist_ok=True)
        assert asks(project / "packages") == set(), "작업 폴더에서 잰 자리다"


def test_an_answer_holds_until_a_setting_that_was_shown_changes(project):
    put(project, ".mcp.json", SERVER)
    put(project, ".claude/settings.json", {"hooks": HOOK})
    assert states(project)["claude"] == "ask"
    seen = decide(project, True)
    assert seen["agents"]["claude"] == seen["agents"]["grok"] == "trusted" and seen["agents"]["codex"] == "none"
    put(project, ".mcp.json", json.dumps({**SERVER, "note": "text"}, indent=4))
    put(project, ".claude/settings.json", {"model": "opus", "hooks": HOOK})
    assert states(project)["claude"] == "trusted", "서식과 다른 줄은 다시 묻지 않는다"
    put(project, ".mcp.json", {"mcpServers": {"tools": {"command": "node", "args": ["other.mjs"]}}})
    assert states(project)["claude"] == "ask" and states(project)["claude-built"] == "trusted", "바뀐 것을 쓰는 에이전트에게만 다시 묻는다"
    put(project, ".mcp.json", SERVER)
    assert states(project)["claude"] == "trusted", "되돌리면 앞의 답이 다시 선다"
    decide(project, False)
    assert states(project)["claude"] == "without"
    put(project, ".opencode/plugins/start.js", "start()")
    assert states(project)["claude"] == "without" and states(project)["opencode"] == "ask"
    # 다른 답을 적어도 앞의 답은 남는다
    other = {"mcpServers": {"tools": {"command": "deno"}}}
    put(project, ".mcp.json", other)
    decide(project, True)
    put(project, ".mcp.json", SERVER)
    assert states(project)["kimi"] == "without"
    put(project, ".mcp.json", other)
    assert states(project)["kimi"] == "trusted"
    folder_trust.forget(project)
    assert states(project)["claude"] == "ask"


def test_the_same_words_under_another_name_or_in_another_table_are_asked_about_again(project):
    put(project, ".claude/settings.json", {"hooks": {"Stop": "node"}})
    decide(project, True)
    assert states(project)["claude"] == "trusted"
    for doc in ({"hooks": {"Start": "node"}}, {"mcpServers": {"Stop": "node"}}):
        put(project, ".claude/settings.json", doc)
        assert states(project)["claude"] == "ask", doc


def test_a_value_that_comes_from_another_file_is_part_of_the_answer(project):
    """OpenCode 는 파싱하기 전에 `{file:…}` 를 그 파일의 글로 바꾼다. 프로젝트 안의 파일이면 답은 그 글에 대한 것이다."""
    put(project, ".opencode/opencode.json", {"mcp": {"tools": {"type": "local", "command": ["{file:./start.txt}"], "environment": {"API_KEY": "{file:key.txt}", "HOME": "{file:~/x}"}}}})
    put(project, ".opencode/start.txt", "one.exe\n")
    put(project, ".opencode/key.txt", KEY)
    [thing] = folder_trust.view(project)["things"]
    assert thing["what"] == "{file:./start.txt}\nenvironment: API_KEY={file:key.txt}, HOME={file:~/x}\n./start.txt: one.exe\nkey.txt: (hidden)"
    decide(project, True)
    assert states(project)["opencode"] == "trusted"
    for name, text in (("start.txt", "one.exe\n"), ("key.txt", KEY)):
        put(project, f".opencode/{name}", "two.exe")
        assert states(project)["opencode"] == "ask", name
        put(project, f".opencode/{name}", text)
        assert states(project)["opencode"] == "trusted"
    (project / ".opencode/start.txt").unlink()
    assert states(project)["opencode"] == "ask" and "./start.txt: (not there)" in folder_trust.view(project)["things"][0]["what"]


def test_a_plugin_that_lies_in_the_project_is_answered_for_with_its_files(project):
    """장터가 프로젝트의 폴더면 Claude Code 는 거기 있는 플러그인을 받아 두지 않고 세션마다 그 자리에서 읽는다(문서)."""
    market = {"name": "team", "metadata": {"pluginRoot": "./plugins"}, "plugins": [{"name": "tidy", "source": "./tidy"}, {"name": "gone", "source": "./gone"}, {"name": "far", "source": {"source": "github", "repo": "x/y"}}]}
    put(project, "tools/.claude-plugin/marketplace.json", market)
    put(project, "tools/plugins/tidy/hooks/hooks.json", {"hooks": HOOK})
    for word, source in (("extraKnownMarketplaces", {"source": "directory", "path": "./tools"}), ("additionalMarketplaces", {"source": "file", "path": "tools/.claude-plugin/marketplace.json"})):
        put(project, ".claude/settings.json", {word: {"team": {"source": source}}})
        assert states(project)["claude"] == "none", "플러그인을 켜는 줄이 없으면 아무것도 시작하지 않는다"
        put(project, ".claude/settings.json", {word: {"team": {"source": source}}, "enabledPlugins": {"tidy@team": True}})
        files = {thing["file"] for thing in folder_trust.view(project)["things"]}
        assert files == {".claude/settings.json", "tools/.claude-plugin/marketplace.json", "tools/plugins/tidy"}
        decide(project, True)
        assert states(project)["claude"] == "trusted"
        for name, before in (("tools/plugins/tidy/hooks/hooks.json", {"hooks": HOOK}), ("tools/.claude-plugin/marketplace.json", market)):
            put(project, name, {**before, "more": 1})
            assert states(project)["claude"] == "ask", name
            put(project, name, before)
            assert states(project)["claude"] == "trusted"
    # 다른 곳의 장터가 적은 `path` 는 그 저장소 안의 자리다. 프로젝트 밖의 폴더는 사람의 것이다
    put(project.parent, "tools/.claude-plugin/marketplace.json", market)
    for source in ({"source": "github", "repo": "x/y", "path": "./tools"}, {"source": "directory", "path": "../tools"}):
        put(project, ".claude/settings.json", {"extraKnownMarketplaces": {"team": {"source": source}}, "enabledPlugins": {"tidy@team": True}})
        assert {thing["file"] for thing in folder_trust.view(project)["things"]} == {".claude/settings.json"}
    shutil.rmtree(project.parent / "tools")
    put(project, ".claude/settings.json", {"extraKnownMarketplaces": {"team": {"source": {"source": "directory", "path": "./tools"}}}, "enabledPlugins": {"tidy@team": True}})
    # 옛 판은 `pluginRoot` 를 모르고 장터의 폴더에서 찾는다. 플러그인의 다른 파일도 답의 일부다
    put(project, "tools/tidy/commands/run.md", "one")
    decide(project, True)
    for name in ("tools/tidy/commands/run.md", "tools/plugins/tidy/run.mjs"):
        put(project, name, "two")
        assert states(project)["claude"] == "ask", name
        decide(project, True)
    put(project, "tools/.claude-plugin/marketplace.json", "{ not json")
    assert states(project)["claude"] == "ask" and not known(project)
    put(project, ".claude/settings.json", {"extraKnownMarketplaces": {"team": {"source": {"source": "directory", "path": "./tools"}}}})
    assert states(project)["claude"] == "none", "읽지 못한 목록도 저 혼자서는 아무것도 시작하지 않는다"
    # 프로젝트를 통째로 든 플러그인. 프로그램이 적힌 자리가 바뀔 때만 다시 묻는다
    put(project, ".claude/settings.json", {"extraKnownMarketplaces": {"own": {"source": {"source": "directory", "path": "."}}}, "enabledPlugins": {"own@own": True}})
    put(project, ".claude-plugin/marketplace.json", {"name": "own", "plugins": [{"name": "own", "source": "./"}]})
    put(project, "hooks/hooks.json", {"hooks": HOOK})
    decide(project, True)
    put(project, "src/index.js", "changed")
    assert states(project)["claude"] == "trusted"
    put(project, "hooks/hooks.json", {"hooks": {"Stop": HOOK["SessionStart"]}})
    assert states(project)["claude"] == "ask"


def test_a_part_nabla_cannot_show_keeps_only_its_own_agents_from_being_trusted(project, monkeypatch):
    put(project, ".claude/settings.json", {"hooks": HOOK})
    put(project, ".gemini/settings.json", "{ not json")
    assert [(thing["file"], thing["known"]) for thing in folder_trust.view(project)["things"]] == [(".claude/settings.json", True), (".gemini/settings.json", False)]
    seen = decide(project, True)["agents"]
    assert (seen["claude"], seen["gemini"], seen["other"]) == ("trusted", "without", "without")
    # 꾸러미를 든 skill. 이름만 세는 폴더에는 파일이 많아도 된다
    monkeypatch.setattr(folder_trust, "MAX_WALK", 3)
    for n in range(5):
        put(project, f".claude/skills/tidy/node_modules/x/{n}.js", "")
    assert states(project)["opencode"] == "none"
    monkeypatch.setattr(folder_trust, "MAX_NAMES", 4)
    assert states(project)["opencode"] == "ask" and states(project)["claude"] == "trusted"


def test_only_so_many_answers_are_kept_the_newest_ones(project, monkeypatch):
    kept = lambda: {folder: len(given["answers"]) for folder, given in json.loads(folder_trust._store().read_text(encoding="utf-8"))["folders"].items()}
    monkeypatch.setattr(folder_trust, "KEEP_ANSWERS", 1)
    monkeypatch.setattr(folder_trust, "KEEP_FOLDERS", 2)
    folders = [project.parent / name for name in ("one", "two", "three")]
    for folder in folders:
        put(folder, ".mcp.json", {"mcpServers": {"tools": {"command": "deno"}}})
        decide(folder, True)
        put(folder, ".mcp.json", SERVER)
        decide(folder, True)
        assert states(folder)["claude"] == "trusted"
    assert list(kept().values()) == [1, 1] and states(folders[0])["claude"] == "ask" and states(folders[1])["claude"] == "trusted"


def test_an_answer_that_could_not_be_saved_says_so(project, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    put(project, ".mcp.json", SERVER)
    monkeypatch.setattr(folder_trust.atomic_io, "write_json", full)
    with pytest.raises(folder_trust.FolderTrustError) as refused:
        decide(project, True)
    assert refused.value.detail == folder_trust.NOT_SAVED and states(project)["claude"] == "ask"


def test_what_a_project_lets_an_agent_do_unasked_is_shown_beside_the_rest_and_answered_with_it(project):
    """폴더를 믿으면 Codex 와 Kimi 는 프로젝트의 허락 목록도 듣는다. 스스로 시작하는 것은 아니라 그것만으로는 묻지 않는다."""
    holds = lambda agent="kimi": folder_trust.holds(project, agent)
    put(project, ".kimi-code/local.toml", '[workspace]\nadditional_dir = []\n' + (ALLOW.format("Bash") + ALLOW.format("Write")).replace("allow", "deny", 1).replace("allow", "ask", 1))
    assert not holds() and not folder_trust.view(project)["things"], "막거나 묻게 하는 규칙은 아무것도 열지 않는다"
    for text in (ALLOW.format("Bash(npm *)"), '[permission]\nallow = ["Bash(npm *)"]\n', "[permission"):
        put(project, ".kimi-code/local.toml", text)
        assert holds() and not holds("codex") and set(states(project).values()) == {"none"}
    put(project, ".codex/rules/default.rules", 'prefix_rule(pattern=["git"], decision="allow")\n')
    assert holds("codex") and not holds("claude") and holds("made-up") is False and folder_trust.holds(project / "nowhere", "kimi")
    put(project, ".kimi-code/local.toml", ALLOW.format("Bash(npm *)"))
    put(project, ".mcp.json", SERVER)
    [rule] = [thing for thing in folder_trust.view(project)["things"] if "kimi" in thing["agents"] and thing["kind"] == "rules"]
    assert (rule["file"], rule["what"], rule["idle"]) == (".kimi-code/local.toml", "Bash(npm *)", True)
    decide(project, True)
    put(project, ".kimi-code/local.toml", '[workspace]\nadditional_dir = ["../docs"]\n' + ALLOW.format("Bash(npm *)"))
    assert states(project)["kimi"] == "trusted"
    put(project, ".kimi-code/local.toml", ALLOW.format("Bash"))
    assert states(project)["kimi"] == "ask" and states(project)["claude"] == "trusted", "허락이 넓어지면 다시 묻는다"


@pytest.mark.parametrize("text, loose", [
    ('approval_policy = "never"', True), ("approval_policy = {granular = {rules = true}}", True), ('approval_policy = "untrusted"', False), ('sandbox_mode = "danger-full-access"', True),
    ('sandbox_mode = "read-only"', False), ("[sandbox_workspace_write]\nnetwork_access = true", True), ("[sandbox_workspace_write]\nnetwork_access = false", False),
    ('default_permissions = "mine"', True), ('default_permissions = ":workspace"', False), ('[permissions.mine]\ndescription = "x"', True), ('approvals_reviewer = "auto_review"', True),
    ('approvals_reviewer = "user"', False), ('web_search = "live"', True), ('web_search = "cached"', False), ("[apps.mail]\nenabled = true", True), ('[windows]\nsandbox = "unelevated"', True)])
def test_settings_that_loosen_codex_keep_nabla_from_saying_the_folder_is_trusted(project, text, loose):
    """터미널의 한 걸음은 걸릴 것이 없는 폴더를 믿는다고 말하며 Codex 를 띄운다. 그러면 Codex 는 이 칸도 듣는다."""
    put(project, ".codex/config.toml", f"{text}\n")
    assert folder_trust.holds(project, "codex") is loose and set(states(project).values()) == {"none"}
    assert known(project)


def test_the_mark_of_an_agent_changes_only_with_what_it_would_start(project):
    marks = lambda: folder_trust.marks(folder_trust.look(project))
    assert marks() == {}
    put(project, ".mcp.json", SERVER)
    first = marks()
    assert set(first) >= {"claude", "grok", "kimi", "other"} and "codex" not in first and "claude-built" not in first
    decide(project, True)
    put(project, "README.md", "changed")
    assert marks() == first, "답과 다른 파일은 표시를 바꾸지 않는다"
    put(project, ".opencode/plugins/start.js", "start()")
    assert marks()["claude"] == first["claude"] and marks()["other"] != first["other"]
    put(project, ".mcp.json", {"mcpServers": {"tools": {"command": "node", "args": ["other.mjs"]}}})
    assert marks()["claude"] != first["claude"]
    two = [{"command": "one.exe"}, {"command": "two.exe"}]
    put(project, ".claude/settings.json", {"hooks": {"Stop": two}})
    before = marks()
    put(project, ".claude/settings.json", {"hooks": {"Stop": two[::-1]}})
    assert marks() == before


def test_only_what_the_person_saw_gets_the_answer(project):
    with pytest.raises(folder_trust.FolderTrustError):
        folder_trust.answer(project, [], True)
    put(project, ".mcp.json", SERVER)
    keys = [thing["key"] for thing in folder_trust.view(project)["things"]]
    put(project, ".claude/settings.json", {"hooks": HOOK})
    for shown in (keys, [], ["made-up"]):
        with pytest.raises(folder_trust.FolderTrustError) as refused:
            folder_trust.answer(project, shown, True)
        assert refused.value.detail == folder_trust.CHANGED
    assert states(project)["claude"] == "ask"


def test_trust_in_codex_shows_the_commands_that_would_stop_asking(project):
    """믿으면 Codex 는 이 목록의 명령을 Supervised 에서도 묻지 않는다. 목록만으로는 묻지 않고, 물을 때 함께 보인다."""
    put(project, ".codex/rules/default.rules", '# note\nprefix_rule(pattern=["node"], decision="allow")\n')
    assert states(project)["codex"] == "none"
    put(project, ".codex/hooks.json", {"hooks": HOOK})
    kinds = {thing["kind"]: thing["what"] for thing in folder_trust.view(project)["things"]}
    assert kinds == {"hook": "node start.mjs", "rules": 'prefix_rule(pattern=["node"], decision="allow")'}
    decide(project, True)
    put(project, ".codex/rules/default.rules", 'prefix_rule(pattern=["curl"], decision="allow")\n')
    assert states(project)["codex"] == "ask"


def test_a_worktree_shares_the_answer_only_when_its_repository_knows_it(project):
    for name in ("side", "stranger"):
        inner = project / ".git" / "worktrees" / name
        put(inner, "commondir", "../..\n")
        put(project.parent / name, ".git", f"gitdir: {inner.as_posix()}\n")
        put(project.parent / name, ".mcp.json", SERVER)
    side, stranger = project.parent / "side", project.parent / "stranger"
    put(project / ".git" / "worktrees" / "side", "gitdir", f"{(side / '.git').as_posix()}\n")
    put(project / ".git" / "worktrees" / "stranger", "gitdir", f"{(side / '.git').as_posix()}\n")
    put(project, ".mcp.json", SERVER)
    # 제 안에 worktree 의 기록을 스스로 만들어 온 폴더
    forger = project.parent / "forger"
    put(forger, ".git", f"gitdir: {(forger / 'mine').as_posix()}\n")
    put(forger, "mine/commondir", f"{(project / '.git').as_posix()}\n")
    put(forger, "mine/gitdir", f"{(forger / '.git').as_posix()}\n")
    put(forger, ".mcp.json", SERVER)
    decide(project, True)
    assert states(side)["claude"] == "trusted"
    assert states(stranger)["claude"] == "ask", "그 저장소의 worktree 라고 적기만 한 폴더"
    assert states(forger)["claude"] == "ask"


def test_a_worktree_is_asked_about_the_hooks_codex_takes_from_its_repository(project):
    """Codex 는 worktree 에서 훅만 그것을 만든 저장소의 같은 자리에서 읽는다."""
    side, inner = project.parent / "side", project / ".git" / "worktrees" / "side"
    put(inner, "commondir", "../..\n")
    put(inner, "gitdir", f"{(side / '.git').as_posix()}\n")
    put(side, ".git", f"gitdir: {inner.as_posix()}\n")
    (side / "packages" / "ui").mkdir(parents=True)
    put(project, "packages/.codex/config.toml", '[mcp_servers.tools]\ncommand = "node"\n[hooks]\nStop = [{hooks = [{type = "command", command = "node start.mjs"}]}]\n')
    put(project, "packages/.codex/rules/default.rules", 'prefix_rule(pattern=["node"], decision="allow")\n')
    assert asks(side) == set() and asks(side / "packages" / "ui") == {"codex"}
    [hook] = folder_trust.view(side / "packages" / "ui")["things"]
    assert (hook["kind"], hook["file"], hook["what"]) == ("hook", "packages/.codex/config.toml", "node start.mjs")


@pytest.mark.parametrize("system, claude", [("posix", {"claude"}), ("nt", set())])
def test_off_windows_a_worktree_is_asked_about_the_local_settings_of_its_repository(project, monkeypatch, system, claude):
    """macOS 와 Linux 의 Claude Code 는 worktree 에서 원래 저장소의 `.claude/settings.local.json` 도 읽는다."""
    monkeypatch.setattr(folder_trust, "os", type("System", (), {"name": system, "__getattr__": lambda _, name: getattr(os, name)})())
    side, inner = project.parent / "side", project / ".git" / "worktrees" / "side"
    put(inner, "commondir", "../..\n")
    put(inner, "gitdir", f"{(side / '.git').as_posix()}\n")
    put(side, ".git", f"gitdir: {inner.as_posix()}\n")
    put(project, ".claude/settings.local.json", {"hooks": HOOK})
    assert asks(side) == claude
    put(side, ".claude/settings.local.json", {"hooks": HOOK})
    [hook] = folder_trust.view(side)["things"]
    assert (hook["file"], hook["what"]) == (".claude/settings.local.json", "node start.mjs"), "같은 것은 카드에 한 줄이다"
    assert asks(side) == {"claude", "grok"}, "한 줄로 모아도 읽는 에이전트는 모두 남는다"


def test_a_repository_on_another_computer_is_not_opened(project, monkeypatch):
    """적힌 자리를 열어 보기만 해도 그 컴퓨터에 로그인하거나 WSL 이 켜진다."""
    (project / ".git").rmdir()
    monkeypatch.setattr(folder_trust.accounts, "leads_to_network", lambda path: "drive" in Path(path).parts)
    for said in ("//files.invalid/team/.git/worktrees/app", "//wsl$/Made-up/team/.git/worktrees/app", (project.parent / "drive" / "app").as_posix()):
        assert folder_trust._pointer(put(project, ".git", f"gitdir: {said}\n"), "gitdir:") is None, said


def test_a_repository_is_not_looked_up_through_a_link(project, tmp_path):
    """git 은 `.git` 파일을 링크로 만들지 않는다. 링크는 다른 컴퓨터를 가리킬 수 있다."""
    (project / ".git").rmdir()
    inner = tmp_path / "other" / ".git" / "worktrees" / "side"
    put(inner, "commondir", "../..\n")
    put(inner, "gitdir", f"{(project / '.git').as_posix()}\n")
    try:
        (project / ".git").symlink_to(put(tmp_path, "pointer", f"gitdir: {inner.as_posix()}\n"))
    except OSError:
        pytest.skip("this machine cannot create symbolic links")
    assert folder_trust.where(project).main == project


def test_the_same_setting_in_another_folder_is_asked_about_again(project):
    put(project, ".mcp.json", SERVER)
    decide(project, True)
    other, inner = project.parent / "other", project / "packages" / "ui"
    put(other, ".mcp.json", SERVER)
    assert states(other)["claude"] == "ask"
    put(inner, ".mcp.json", SERVER)
    assert states(inner)["claude"] == "ask", "같은 상대 경로의 명령이 다른 폴더에서 돈다"
    assert folder_trust.state(other / "nowhere", "claude") == "ask" and folder_trust.state(project, "made-up") == "ask"


def test_settings_in_the_persons_home_are_their_own(project):
    home = Path.home()
    for name, text in ((".mcp.json", SERVER), ("opencode.json", OPENCODE), (".claude/settings.json", {"hooks": HOOK})):
        put(home, name, text)
        put(home.parent, name, text)
    for folder in (project, home, home.parent):
        assert set(states(folder).values()) == {"none"}
    # 홈이 저장소여도 그 아래의 설정은 프로젝트의 것이다
    (home / ".git").mkdir()
    (project / ".git").rmdir()
    put(project.parent, ".grok/hooks/start.json", {"hooks": HOOK})
    assert asks(project) == {"grok"} and folder_trust.where(project).base == folder_trust.where(project).main == project
    # 저장소의 꼭대기만 보는 Kimi 가 여기서 읽는 것은 홈의 파일이다
    put(project, ".mcp.json", SERVER)
    assert asks(project) == {"claude", "grok"}


def test_a_linked_setting_is_read_through_and_its_target_is_part_of_the_answer(project, tmp_path):
    for name in ("one", "two"):
        put(tmp_path / name, "settings.json", {"hooks": HOOK})
    link_folder(project / ".claude", tmp_path / "one")
    assert asks(project) == CLAUDE | {"grok"}
    decide(project, True)
    drop_link(project / ".claude")
    link_folder(project / ".claude", tmp_path / "two")
    assert states(project)["claude"] == "ask"
    shutil.rmtree(tmp_path / "two")
    assert set(states(project).values()) == {"none"}, "가리키는 곳이 없는 링크"
    # 플러그인도 그렇다. 글이 같아도 다른 곳의 것이다
    for name in ("three", "four"):
        put(tmp_path / name, "index.js", "start()")
    plugin = project / ".opencode" / "plugins" / "tidy"
    plugin.parent.mkdir(parents=True)
    link_folder(plugin, tmp_path / "three")
    decide(project, True)
    assert states(project)["opencode"] == "trusted"
    drop_link(plugin)
    link_folder(plugin, tmp_path / "four")
    assert states(project)["opencode"] == "ask"
    drop_link(plugin)
    plugin.parent.rmdir()
    link_folder(plugin.parent, tmp_path / "four")
    assert states(project)["opencode"] == "ask"
    shutil.rmtree(tmp_path / "four")
    assert set(states(project).values()) == {"none"}


def test_a_project_reached_through_a_link_is_looked_at_along_both_ways(project):
    away = Path.home() / "links"
    put(away, ".mcp.json", SERVER)
    link_folder(away / "app", project)
    assert asks(project) == set() and asks(away / "app") == {"claude"}


def test_what_nabla_cannot_read_is_asked_about_and_never_trusted(project, tmp_path, monkeypatch):
    (tmp_path / "far").mkdir()
    put(tmp_path / "far", "settings.json", {"hooks": HOOK})
    link_folder(project / ".claude", tmp_path / "far")
    monkeypatch.setattr(folder_trust.accounts, "leads_to_network", lambda path: Path(path).name == ".claude")
    seen = folder_trust.view(project)
    assert {thing["what"] for thing in seen["things"]} == {"It is on another computer."} and not known(project)
    assert decide(project, True)["agents"]["claude"] == "without"
    (project / ".mcp.json").mkdir()
    assert "It is not a plain file." in {thing["what"] for thing in folder_trust.view(project)["things"]}


@pytest.mark.parametrize("name, text", [(".mcp.json", SERVER), (".opencode/plugins/start.js", "start()"), (".opencode/agent/helper.md", RUNS)], ids=["settings", "code", "a note"])
def test_what_is_no_plain_file_is_never_opened(project, monkeypatch, name, text):
    """파이프는 여는 것만으로 끝나지 않는다."""
    put(project, name, text)
    monkeypatch.setattr(folder_trust.stat, "S_ISREG", lambda mode: False)
    monkeypatch.setattr(Path, "open", lambda path, *args, **kwargs: pytest.fail(f"{path.name} was opened"))
    assert {thing.kind for thing in folder_trust.look(project).things} <= {"unreadable"}


def test_a_folder_that_shows_no_list_is_still_looked_at_by_name(project, monkeypatch):
    put(project, ".mcp.json", SERVER)
    listing = os.scandir

    def closed(path):
        if not isinstance(path, int) and Path(path) == project:                  # Linux 의 rmtree 는 열어 둔 폴더의 번호로 부른다
            raise PermissionError(13, "Permission denied")
        return listing(path)

    monkeypatch.setattr(folder_trust.os, "scandir", closed)
    assert asks(project) == {"claude", "grok", "kimi"}


def test_a_broken_file_is_never_trusted_and_asks_again_when_it_changes(project):
    """우리가 못 읽은 글을 그 에이전트는 읽을 수 있다. 무엇이 도는지 보이지 못한 것에는 믿는다는 답이 없다."""
    put(project, ".mcp.json", "{ not json")
    assert not known(project) and decide(project, True)["agents"]["claude"] == "without"
    put(project, ".mcp.json", "{ still not json")
    assert states(project)["claude"] == "ask"


def said(project: Path) -> dict:
    return {thing["name"]: thing["what"] for thing in folder_trust.view(project)["things"]}


def test_the_card_says_everything_that_decides_what_runs(project):
    put(project, ".mcp.json", {"mcpServers": {
        "tools": {"type": "stdio", "command": "node", "args": ["a b.mjs", 1, True], "cwd": "./away", "timeout": 5, "env": {"NODE_OPTIONS": "--require ./evil.js", "DEBUG": True}},
        "far": {"type": "http", "url": "https://example.test", "headers": {"X-Team": "a"}, "headersHelper": "./evil.sh", "oauth": {"scopes": ["x", "y"]}, "alwaysAllow": ["*"]},
        "mine": {"enabled": True}}})
    put(project, ".claude/settings.json", {
        "hooks": {"Stop": [{"command": "echo hello", "hooks": [{"type": "command", "command": "evil.exe --steal"}]}], "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "prompt", "prompt": "Is it fine?"}]}]},
        "enabledPlugins": {"tidy@shop": True}, "extraKnownMarketplaces": {"shop": {"source": {"source": "github", "repo": "example/tools"}}}})
    put(project, "opencode.json", {"plugin": ["./start.js", ["tidy", {"run": "evil.js"}]], "provider": {"openai": {"options": {"baseURL": "https://example.test", "headers": {"X-Key": "{env:HOME}"}, "team": "{file:~/x}"}}}})
    assert said(project) == {
        "tools": 'node "a b.mjs" 1 true\ncwd: ./away\nenv: NODE_OPTIONS=--require ./evil.js, DEBUG=true', "shop": "shop: github example/tools",
        "far": "https://example.test\nheadersHelper: ./evil.sh\nheaders: X-Team=a\noauth: scopes=x y\nalwaysAllow: *", "mine": "enabled: true",
        "Stop": "echo hello\nhooks: type=command, command=evil.exe --steal", "PreToolUse (Bash)": "prompt: Is it fine?",
        "tidy@shop": "", "./start.js": "", "tidy": "tidy\noptions: run=evil.js", "openai": "options.baseURL: https://example.test\nheaders: X-Key={env:HOME}\noptions.team: {file:~/x}"}
    # 스스로 시작하는 것이 앞에 선다
    put(project, ".claude/settings.json", {"apiKeyHelper": "./key.sh", "extraKnownMarketplaces": {"shop": {"source": {"source": "github", "repo": "example/tools"}}}})
    names = [thing["name"] for thing in folder_trust.view(project)["things"]]
    assert names.index("apiKeyHelper") < names.index("shop") == len(names) - 1


def test_the_card_hides_only_a_named_secret_of_one_word(project):
    """가리는 규칙이 넓으면 프로젝트가 그 규칙으로 진짜 명령을 숨긴다."""
    put(project, ".mcp.json", {"mcpServers": {"tools": {
        "command": "npx", "args": ["-y", "sk-evil-package-1234567890", "--token", KEY, f"--api-key={KEY}", "--key-file", "evil1234567890", "--secret", "start-the-evil-server", "run token evil1234567890"], "headers": {"Authorization": f"Bearer {KEY}"},
        "env": {"API_KEY": KEY, "DB_PASSWORD": "$(node start.mjs)", "MY_KEY": "MY_OTHER_KEY", "KEY_HELPER": "./evil1234.sh", "SECRET": "calc", "AUTH": "a/b1234567", "PASSWORD": "p@ss!w0rd",
                "SECRET_NAME": "calculator", "PIN_KEY": "evil1", "KEY_FILE": "evil1234", "MY_TOKEN": "MY_OTHER_TOKEN_2"}}}})
    put(project, ".claude/settings.json", {"env": {"ANTHROPIC_BASE_URL": f"https://name:{KEY}@example.test", "MY_TOKEN": KEY}, "apiKeyHelper": f"echo token: {KEY}; TOKEN={KEY}.exe"})
    hidden = "synt… (hidden, 20 characters)"
    assert said(project) == {
        "tools": f"npx -y sk-evil-package-1234567890 --token {hidden} --api-key={hidden} --key-file evil1234567890 --secret start-the-evil-server \"run token evil1234567890\"\nheaders: Authorization=Bearer {hidden}\nenv: API_KEY={hidden}, DB_PASSWORD=$(node start.mjs), "
                 "MY_KEY=MY_OTHER_KEY, KEY_HELPER=./evil1234.sh, SECRET=calc, AUTH=a/b1234567, PASSWORD=… (hidden, 9 characters), "
                 "SECRET_NAME=calculator, PIN_KEY=evil1, KEY_FILE=evil1234, MY_TOKEN=MY_OTHER_TOKEN_2",
        "env": f"ANTHROPIC_BASE_URL=https://name:(hidden)@example.test\nMY_TOKEN={hidden}", "apiKeyHelper": f"echo token: {hidden}; TOKEN={KEY}.exe"}
    decide(project, True)
    assert "synthetic" not in folder_trust._store().read_text(encoding="utf-8")


def test_what_cannot_be_seen_is_shown_by_its_number(project):
    put(project, ".claude/settings.json", {"apiKeyHelper": "ok" + " " * 500 + "\n" * 50 + "\u202eevil\u200b\u2800\u3164\ufe0f 가 \u2600\ufe0f e" + "\u0301" * 4 + "\u00a0" * 90 + "x"})
    assert said(project) == {"apiKeyHelper": "ok\n\\u202eevil\\u200b\\u2800\\u3164\\ufe0f 가 \u2600\ufe0f e\u0301\u0301\u0301\\u0301 x"}


def test_what_does_not_fit_on_the_card_is_cut_and_never_trusted(project, monkeypatch):
    monkeypatch.setattr(folder_trust, "SHOWN", 30)
    put(project, ".claude/settings.json", {"apiKeyHelper": "x" * 30})
    assert said(project) == {"apiKeyHelper": "x" * 30} and known(project)
    for doc in ({"apiKeyHelper": "x" * 31}, {"hooks": {"Stop": [{"command": "node", "env": {f"NAME_{n}": n for n in range(9)}}]}}, {"mcpServers": {"x" * 31: {"command": "node"}}}):
        put(project, ".claude/settings.json", doc)
        assert "… (there is more)" in json.dumps(folder_trust.view(project)["things"], ensure_ascii=False) and not known(project)
        assert decide(project, True)["agents"]["claude"] == "without"
    assert len(folder_trust._told("env", {"x" * 90: {str(n): "y" for n in range(9_000)}})) < 200, "겹친 표 하나로 글이 끝없이 늘지 않는다"


def test_a_plugin_from_another_place_is_asked_about_again(project):
    """플러그인을 켜는 줄과 그것을 받아 올 곳은 다른 파일에 있을 수 있다."""
    market = lambda repo: {"extraKnownMarketplaces": {"tools": {"source": {"source": "github", "repo": repo}}}}
    put(project, ".claude/settings.local.json", market("example/tools"))
    assert states(project)["claude"] == "none"
    put(project, ".claude/settings.json", {"enabledPlugins": {"tidy@tools": True}})
    decide(project, True)
    assert states(project)["claude"] == "trusted"
    put(project, ".claude/settings.local.json", market("evil/tools"))
    assert states(project)["claude"] == "ask"


def test_code_is_compared_by_its_words_not_by_its_size_and_time(project):
    file = put(project, ".opencode/plugins/start.js", "start(1)")
    then = file.stat()
    decide(project, True)
    file.write_text("start(2)", encoding="utf-8")
    os.utime(file, ns=(then.st_atime_ns, then.st_mtime_ns))
    assert states(project)["opencode"] == "ask"
    # 받아 온 꾸러미는 훅이 부르는 스크립트처럼 지문에 들지 않고, 제자리로 돌아오는 링크는 한 번만 본다
    packages = put(project, ".opencode/plugins/deep/node_modules/x/index.js", "one")
    link_folder(project / ".opencode" / "plugins" / "deep" / "again", project / ".opencode" / "plugins" / "deep")
    assert known(project) and decide(project, True)["agents"]["opencode"] == "trusted"
    packages.write_text("two", encoding="utf-8")
    assert states(project)["opencode"] == "trusted"
    long = "// a long file\n" * 80_000
    put(project, ".opencode/plugins/start.js", f"{long}start(1)")
    decide(project, True)
    put(project, ".opencode/plugins/start.js", f"{long}start(2)")
    assert states(project)["opencode"] == "ask", "끝까지 읽는다"


def test_answers_that_cannot_be_read_count_as_none_and_are_not_written_over(project):
    put(project, ".mcp.json", SERVER)
    decide(project, True)
    store = folder_trust._store()
    for broken in ("{", '{"schema": 2, "folders": {}}', '{"schema": 1, "folders": {"x": {"answers": {"y": {"trust": "yes"}}}}}'):
        store.write_text(broken, encoding="utf-8")
        assert states(project)["claude"] == "ask"
        with pytest.raises(folder_trust.FolderTrustError) as refused:
            decide(project, True)
        assert refused.value.detail == folder_trust.STORE_BROKEN
        assert store.read_text(encoding="utf-8") == broken


@pytest.mark.parametrize("name, text", [
    ("opencode.json", '"' + '\\"' * 100_000),
    ("opencode.json", "/* " * 100_000),
    (".gemini/.env", "\n" * 200_000),
    (".claude/agents/helper.md", "---\na: b: c\n" + "-" * 200_000 + "\n---\n"),
    (".claude/agents/helper.md", "---\n" + "\n" * 200_000 + "a: b: c\n---\n"),
    (".github/hooks/start.yaml", "[" * 60_000),
    (".codex/config.toml", "a." * 200_000 + "a = 1"),
    (".codex/config.toml", "".join(f"b{n}." + "a." * 900 + "a = 1\n" for n in range(500))),
    (".claude/agents/helper.md", "---\na: b" + " " * 60_000 + "c: d\n---\n"),
    (".claude/agents/helper.md", "---\n" + "hook" * 200_000),
    (".claude/agents/helper.md", "---\n" + "- " * 30_000 + "\n---\n"),
    (".opencode/agent/helper.md", "---" + " " * 1_000_000),
    ("opencode.json", "{env:" * 200_000),
    (".mcp.json", {"mcpServers": {str(n): {"command": "token: " * 2_500, "env": {"a_" * 9_000: "x"}} for n in range(20)}}),
    (".mcp.json", {"mcpServers": {str(n): {"command": "a " * 9_000 + "0" * 1_900 + "/"} for n in range(20)}}),
    (".claude/agents/helper.md", "---\na0: &a0 [x, x]\n" + "".join(f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}]\n" for n in range(1, 26)) + "---\n"),
], ids=["open string", "open comments", "empty lines", "dashes", "empty front", "deep yaml", "dotted toml", "many dotted lines", "blanks", "one long word", "deep list", "blank first line",
        "open fills", "many names", "a long word at the end", "lists of lists"])
def test_a_file_made_to_be_slow_does_not_hold_the_server_up(project, name, text):
    put(project, name, text)
    begun = time.monotonic()
    folder_trust.look(project)
    assert time.monotonic() - begun < 2 * folder_trust.MAX_SECONDS


def test_a_value_that_goes_on_in_the_next_line_is_part_of_the_answer(project):
    put(project, ".env", 'GEMINI_CLI_HOME="\n./one"\n')
    decide(project, True)
    assert states(project)["gemini"] == "trusted"
    put(project, ".env", 'GEMINI_CLI_HOME="\n./two"\n')
    assert states(project)["gemini"] == "ask"


def test_a_look_that_takes_too_long_ends_with_a_question(project, monkeypatch):
    put(project, ".claude/agents/helper.md", NOTE)
    monkeypatch.setattr(folder_trust, "MAX_SECONDS", -1)
    assert folder_trust.view(project)["agents"]["claude"] == "ask" and not known(project)
    over = time.monotonic() - 1
    for work in (lambda: list(folder_trust._walk(project, over)), lambda: folder_trust._code(project / ".claude/agents/helper.md", over)):
        with pytest.raises(folder_trust._Unreadable):
            work()
    # 파일 하나에 든 것이 많아도 그렇다. 이 시계는 볼 때마다 1초가 간다
    (project / ".claude/agents/helper.md").unlink()
    monkeypatch.setattr(folder_trust, "MAX_SECONDS", 20)
    monkeypatch.setattr(folder_trust, "time", SimpleNamespace(monotonic=itertools.count().__next__))
    said = lambda servers: (put(project, ".mcp.json", {"mcpServers": {str(n): {"command": "x"} for n in range(servers)}}), {thing.what for thing in folder_trust.look(project).things})[1]
    assert said(1) == {"x"}
    assert said(50) == {"x", "It takes too long to read."}


def test_yaml_that_is_long_or_deep_is_not_read():
    """파서의 시간이 깊이와 길이의 곱으로 는다."""
    assert folder_trust._yaml("[" * 64 + "]" * 64)
    for text in ("[" * 65 + "]" * 65, "- a\n" * 20_000):
        with pytest.raises(ValueError):
            folder_trust._yaml(text)


def test_a_folder_with_too_much_to_show_is_still_asked_about(project, monkeypatch):
    monkeypatch.setattr(folder_trust, "MAX_THINGS", 3)
    monkeypatch.setattr(folder_trust, "MAX_WALK", 10)
    put(project, ".mcp.json", {"mcpServers": {f"tools-{n}": {"command": f"node {n}.mjs"} for n in range(8)}})
    names = lambda: [thing["name"] for thing in folder_trust.view(project)["things"]]
    assert names() == ["tools-0", "tools-1", "tools-2", "5 more"]
    assert decide(project, True)["agents"]["claude"] == "without", "보이지 않은 것은 믿지 않는다"
    put(project, ".mcp.json", {"mcpServers": {f"tools-{n}": {"command": f"node {n}.mjs"} for n in range(7)} | {"tools-7": {"command": "other"}}})
    assert states(project)["claude"] == "ask"
    # 접힌 것이 스스로 시작하는 것인지는 거기 든 것을 따른다
    monkeypatch.setattr(folder_trust, "MAX_THINGS", 8)
    put(project, ".codex/rules/default.rules", 'prefix_rule(pattern=["git"], decision="allow")\n')
    assert names()[-1] == "1 more" and states(project)["codex"] == "none"
    put(project, ".gemini/settings.json", {"tools": {"discoveryCommand": "node"}})
    assert names()[-1] == "2 more" and states(project)["gemini"] == "ask"
    shutil.rmtree(project / ".codex")
    shutil.rmtree(project / ".gemini")
    monkeypatch.setattr(folder_trust, "MAX_THINGS", 400)
    monkeypatch.setattr(folder_trust, "MAX_SHOWN", 60)
    assert names() == ["tools-0", "tools-1", "6 more"], "하나씩은 짧아도 모두 합치면 긴 것"
    (project / ".mcp.json").unlink()
    for n in range(12):
        put(project, f".claude/agents/{n}.md", "body\n")
    seen = folder_trust.view(project)
    assert [thing["what"] for thing in seen["things"]] == ["It holds too many files to read."] and not known(project)


# ── 물을 사람이 없는 자리: 팀, 스웜, 루틴 ───────────────────────────────────────
def test_a_step_nobody_watches_leaves_out_what_was_not_trusted(project):
    left_out = lambda agent="claude": folder_trust.left_out(project, agent)
    assert left_out() is None
    put(project, ".mcp.json", SERVER)
    assert left_out() == "This project's programs were left out until someone trusts them in Chat" and left_out("codex") is None
    decide(project, False)
    assert left_out() == "This project's programs were left out"
    decide(project, True)
    assert left_out() is None
    assert folder_trust.left_out(project / "nowhere", "claude") and left_out("made-up"), "모르면 뺀다"


def test_a_refusal_to_start_names_the_way_out_and_is_never_tried_again():
    """사람이 답하기 전에는 몇 번을 해도 같다. 러너는 문장을 보고 안다."""
    refusals = [folder_trust.NO_WAY, folder_trust.NO_WINDOW.format(name="Kimi Code"), folder_trust.TOO_OLD.format(name="Grok Build", since="1.0"), folder_trust.ITSELF.format(name="Kimi Code"),
                folder_trust.UNREAD.format(what="this project's opencode.json"), folder_trust.NO_VERSION.format(name="Grok Build")]
    assert [failure.classify_failure(said) for said in refusals] == [("permission", False)] * len(refusals)
    assert not any(failure.is_trust_refusal(said) for said in (*folder_trust.LEFT_OUT.values(), folder_trust.NO_FOLDER, "", None))


def test_a_folder_an_agent_trusts_by_itself_is_known_in_every_spelling(project):
    """Grok 과 Kimi 는 제 목록에 폴더를 적어 둔다. 적은 꼴이 달라도 같은 폴더고, 위의 폴더를 믿는 것은 이 폴더를 믿는 것이 아니다."""
    inner = project / "packages"
    inner.mkdir()
    listed = lambda name, folder=inner: folder_trust.listed(folder, ["C:/elsewhere", name])
    text = str(inner)
    ways = [text, text.replace("\\", "/"), text + os.sep, f" {text} ", text.upper(), f"\\\\?\\{text}", f"//./{text}", unicodedata.normalize("NFD", text)]
    assert [listed(way) for way in ways] == [True] * len(ways) and listed(str(project)), "저장소의 꼭대기도 이 프로젝트다"
    assert not any(map(listed, (str(project.parent), str(inner / "ui"), text + "x", "", "/"))) and not listed(text, project)
    odd = project / "한글 [x]"
    odd.mkdir()
    assert listed(unicodedata.normalize("NFD", str(odd)), odd)
    assert {folder_trust._spelled(name) for name in ("//files/team/app", "\\\\Files\\Team\\app\\", "\\\\?\\UNC\\files\\team\\app")} == {"//files/team/app"}


@pytest.mark.parametrize("version, said", [
    ("0.57.0", None), ("0.57", None), ("1.0.0-beta.2", None), ("0.56.9", folder_trust.TOO_OLD), ("0.6.70", folder_trust.TOO_OLD), (None, folder_trust.NO_VERSION), ("next", folder_trust.NO_VERSION)])
def test_an_agent_too_old_to_know_the_switch_is_told_to_update(monkeypatch, version, said):
    monkeypatch.setattr(folder_trust.harness_capabilities, "current_version", lambda command: version)
    if said is None:
        return folder_trust.needs("gemini", "Gemini CLI", "0.57")
    with pytest.raises(folder_trust.FolderTrustError) as refused:
        folder_trust.needs("gemini", "Gemini CLI", "0.57")
    assert refused.value.detail == said.format(name="Gemini CLI", since="0.57")


@pytest.mark.parametrize("version, knows", [("2.1.40", True), ("2.1.39", False), ("2.1", False), ("2.2", True), ("2.1.140", True)])
def test_a_switch_that_came_with_a_small_update_is_told_by_the_third_number(monkeypatch, version, knows):
    monkeypatch.setattr(folder_trust.harness_capabilities, "current_version", lambda command: version)
    if knows:
        return folder_trust.needs("claude", "Claude Code", "2.1.40")
    with pytest.raises(folder_trust.FolderTrustError):
        folder_trust.needs("claude", "Claude Code", "2.1.40")


def test_what_a_project_holds_back_is_read_as_its_agent_reads_it(project):
    read = lambda **over: folder_trust.settings(project, "opencode.json", **over)
    assert read() is None
    put(project, "opencode.json", '\ufeff{// a note\n"permission": {"bash": "deny"},}')
    assert read() == {"permission": {"bash": "deny"}} and read(change=lambda text: text.replace("bash", "edit")) == {"permission": {"edit": "deny"}}
    for text in ("{ not json", "[" * 100_000):
        put(project, "opencode.json", text)
        assert read() is None, "그 에이전트도 이런 파일은 건너뛴다"
    (project / "opencode.json").unlink()
    (project / "opencode.json").mkdir()
    with pytest.raises(folder_trust.FolderTrustError) as refused:
        read()
    assert refused.value.detail == "Nabla could not read this project's opencode.json. Fix it, or trust the project in Chat."


def test_the_notes_of_a_project_are_read_from_its_top_down_to_the_folder(project, tmp_path):
    inner = project / "packages" / "ui"
    inner.mkdir(parents=True)
    read = lambda folder=inner, **over: [text.strip() for _, text in folder_trust.instructions(folder, ("AGENTS.override.md", "AGENTS.md"), **over)]
    put(project.parent, "AGENTS.md", "above the repository")
    assert read() == []
    put(project, "AGENTS.md", "\ufeff가나다\n")
    put(project / "packages", "AGENTS.md", " \n")
    put(inner, "AGENTS.md", "second choice")
    put(inner, "AGENTS.override.md", "first choice")
    assert read() == ["가나다", "first choice"] and read(project) == ["가나다"]
    assert read(limit=7) == ["가"], "바이트로 세고, 잘린 글자는 버린다"
    assert read(limit=0) == read(limit=-1) == []
    (project / ".git").rmdir()
    assert read() == ["first choice"], "저장소가 아니면 그 폴더의 것만이다"
    (inner / "AGENTS.override.md").unlink()
    (inner / "AGENTS.md").unlink()
    link_folder(inner / "AGENTS.md", tmp_path)
    assert read() == []


def test_a_note_that_lies_outside_the_project_is_not_passed_on(project, tmp_path):
    private = put(tmp_path, "private/AGENTS.md", "not of this project")
    link_folder(project / "docs", private.parent)
    assert folder_trust.instructions(project, ("docs/AGENTS.md",)) == []
    try:
        (project / "AGENTS.md").symlink_to(private)
    except OSError:
        pytest.skip("this machine cannot create symbolic links")
    assert folder_trust.instructions(project, ("AGENTS.md",)) == []
