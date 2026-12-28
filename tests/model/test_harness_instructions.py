"""에이전트의 CLI 가 스스로 읽는 지시 파일(`backend/harness_instructions.py`, D692) — 하네스마다의 자리 · 갈음 차례 · 글 상한 · 같이 읽는 에이전트 · 안내.

사용자 홈은 시험마다 임시 폴더다(USERPROFILE · HOME · APPDATA · LOCALAPPDATA 를 그 아래로 돌리고 하네스의 홈 변수는 지운다). 파일은 시험이 만든 것뿐이다.
"""
from __future__ import annotations

import errno
import json
import os
import sys
from pathlib import Path

import pytest

from backend import harness_instructions as hi
from backend import harness_inventory, roster

#: 픽스처가 덮기 전의 진짜 `model_entry` - 모델 목록 읽기를 세는 시험이 되살린다
_MODEL_ENTRY = roster.model_entry

HOME_VARS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME", "KIMI_CODE_HOME", "HERMES_HOME", "FACTORY_HOME_OVERRIDE",
             "PI_CODING_AGENT_DIR", "PRIME_AGENT_CODING_AGENT_DIR", "XDG_CONFIG_HOME", "GEMINI_CLI_HOME")


def _doc(agent_id: str, command: str, name: str | None = None, **extra) -> dict:
    return {"id": agent_id, "name": name or agent_id, "runtime": "cli", "engine": {"model_id": agent_id, "command": command},
            "provenance": {"source": "harness-catalog"}, **extra}


DOCS = {
    "claude": _doc("claude", "C:\\Users\\me\\.local\\bin\\claude.EXE", "Claude Code"),
    "codex": _doc("codex", "C:\\Users\\me\\AppData\\Roaming\\npm\\codex.CMD", "Codex"),
    "grok": _doc("grok", "grok", "Grok"),
    "devin": _doc("devin", "devin", "Devin"),
    "opencode": _doc("opencode", "opencode", "OpenCode"),
    "hermes": {**_doc("hermes", "hermes", "Hermes · personal"),
               "engine": {"model_id": "hermes", "command": "hermes", "headless": {"args": ["--profile", "personal", "-z", "{prompt}"]}}},
    "cursor": _doc("cursor", "cursor-agent", "Cursor"),
    "pi": _doc("pi", "C:\\Users\\me\\.pi\\agent\\bin\\pi.cmd", "Pi"),
    "mystery": _doc("mystery", "C:\\tools\\mystery-agent.exe"),
    "wsl-claude": {**_doc("wsl-claude", "claude"), "engine": {"model_id": "x", "command": "claude", "wsl_distro": "Ubuntu"}},
    "deepseek": {"id": "deepseek", "name": "DeepSeek Flash", "runtime": "openai_compat", "engine": {"model_id": "deepseek-api"}, "harness": {}},
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for name, value in (("USERPROFILE", home), ("HOME", home), ("APPDATA", home / "AppData" / "Roaming"),
                        ("LOCALAPPDATA", home / "AppData" / "Local")):
        monkeypatch.setenv(name, str(value))
    for name in HOME_VARS:
        monkeypatch.delenv(name, raising=False)
    docs = dict(DOCS)
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "list_agents", lambda: list(docs.values()))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(roster, "harness_row", lambda doc, *a, **k: None)
    return {"home": home, "docs": docs}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _link_dir(link: Path, target: Path) -> None:
    """폴더 링크 - Windows 는 권한 없이 만드는 junction, 그 밖은 심볼릭 링크."""
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _files(agent_id: str) -> list[dict]:
    return hi.view(agent_id)["files"]


def _by_path(agent_id: str) -> dict[str, dict]:
    return {f["path"]: f for f in _files(agent_id)}


def _hermes_home(home: Path) -> Path:
    root = home / "AppData" / "Local" / "hermes" if sys.platform == "win32" else home / ".hermes"
    return root / "profiles" / "personal"


def test_claude_reads_its_instructions_then_every_rule_in_name_order(world):
    base = world["home"] / ".claude"
    _write(base / "CLAUDE.md", "Answer in Korean.\n")
    _write(base / "rules" / "b-style.md", "Short sentences.\n")
    _write(base / "rules" / "a-safety.md", "Never force push.\n")
    _write(base / "rules" / "deep" / "c-tests.md", "Run the suite.\n")
    _write(base / "rules" / "notes.txt", "not a rule")
    body = hi.view("claude")
    assert (body["name"], body["family"]) == ("Claude Code", "claude")
    assert [(f["label"], f["path"], f["text"]) for f in body["files"]] == [
        ("User instructions", "~/.claude/CLAUDE.md", "Answer in Korean.\n"),
        ("Rule", "~/.claude/rules/a-safety.md", "Never force push.\n"),
        ("Rule", "~/.claude/rules/b-style.md", "Short sentences.\n"),
        ("Rule", "~/.claude/rules/deep/c-tests.md", "Run the suite.\n"),
    ]
    assert body["files"][0]["bytes"] == len("Answer in Korean.\n") and body["files"][0]["exists"] is True
    assert body["note"] == "Claude Code also uses its own built-in prompt, which it does not show."


def _rule_paths(agent_id: str = "claude") -> list[str]:
    return [f["path"] for f in _files(agent_id) if f["label"] == "Rule" and f["exists"]]


def test_a_claude_rule_with_paths_says_it_loads_only_for_matching_files(world):
    rules = world["home"] / ".claude" / "rules"
    _write(rules / "api.md", "---\npaths:\n  - \"src/api/**/*.ts\"\n---\n\nUse the API style.\n")
    _write(rules / "always.md", "---\ndescription: everywhere\n---\nAlways.\n")
    _write(rules / "plain.md", "No front matter.\npaths: this line is text\n")
    when = {f["path"]: f["when"] for f in _files("claude") if f["label"] == "Rule"}
    assert when == {"~/.claude/rules/always.md": None, "~/.claude/rules/api.md": "Loaded only for matching files.",
                    "~/.claude/rules/plain.md": None}


@pytest.mark.parametrize("loop", ["loop", "deep/up"], ids=["to-the-folder", "to-a-subfolder"])
def test_a_rules_folder_that_links_back_into_itself_lists_each_rule_once(world, loop):
    rules = world["home"] / ".claude" / "rules"
    _write(rules / "a-safety.md", "Never force push.")
    _write(rules / "deep" / "b-tests.md", "Run the suite.")
    link = rules / loop
    _link_dir(link, link.parent if loop == "deep/up" else rules)
    assert _rule_paths() == ["~/.claude/rules/a-safety.md", "~/.claude/rules/deep/b-tests.md"]
    assert hi.view("claude")["notShown"] == []


def test_a_linked_rules_subfolder_is_followed_once(world):
    team = world["home"] / "team-rules"
    _write(team / "shared.md", "Team rule.")
    rules = world["home"] / ".claude" / "rules"
    _link_dir(rules / "a-team", team)
    _link_dir(rules / "b-team", team)
    files = {f["path"]: f["text"] for f in _files("claude") if f["label"] == "Rule"}
    assert files == {"~/.claude/rules/a-team/shared.md": "Team rule."}


def test_a_symlinked_rules_subfolder_is_followed(world):
    team = world["home"] / "team-rules"
    _write(team / "shared.md", "Team rule.")
    link = world["home"] / ".claude" / "rules" / "team"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(team, target_is_directory=True)
    except OSError:
        pytest.skip("This machine does not let this account make symbolic links")
    assert _rule_paths() == ["~/.claude/rules/team/shared.md"]


def test_a_crowded_rules_folder_shows_the_first_files_and_counts_the_rest(world):
    rules = world["home"] / ".claude" / "rules"
    for i in range(hi.MAX_FOLDER_FILES + 5):
        _write(rules / f"r{i:03}.md", f"Rule {i}.")
    shown = _rule_paths()
    assert len(shown) == hi.MAX_FOLDER_FILES and shown[0] == "~/.claude/rules/r000.md" and shown[-1] == "~/.claude/rules/r199.md"
    assert hi.view("claude")["notShown"] == [{"path": "~/.claude/rules", "count": 5, "exact": True}]


def test_rules_stop_at_the_byte_budget_and_the_rest_are_counted(world):
    rules = world["home"] / ".claude" / "rules"
    per_file = hi.MAX_TEXT_BYTES                              # 한 편이 싣는 글의 상한만큼 - 예산이 정확히 몇 편에서 찬다
    for i in range(hi.MAX_FOLDER_BYTES // per_file + 2):
        _write(rules / f"big{i}.md", "x" * per_file)
    assert len(_rule_paths()) == hi.MAX_FOLDER_BYTES // per_file
    assert hi.view("claude")["notShown"] == [{"path": "~/.claude/rules", "count": 2, "exact": True}]


def test_a_huge_folder_stops_counting(world, monkeypatch):
    monkeypatch.setattr(hi, "MAX_FOLDER_FILES", 3)
    monkeypatch.setattr(hi, "MAX_FOLDER_ENTRIES", 8)
    rules = world["home"] / ".claude" / "rules"
    for i in range(20):
        _write(rules / f"r{i:02}.md", "Rule.")
    assert len(_rule_paths()) == 3
    assert hi.view("claude")["notShown"] == [{"path": "~/.claude/rules", "count": 5, "exact": False}]


NAS = "\\\\nas.invalid\\share\\agent"


@pytest.fixture
def share_calls(monkeypatch):
    """원격 공유로 가는 파일 시스템 호출을 막고 적는다 - 그런 호출은 서버에 인증(SMB · NTLM)을 보낸다."""
    touched: list[str] = []

    def guard(real):
        def call(path, *args, **kwargs):
            if str(path).replace("/", "\\").startswith("\\\\"):
                touched.append(str(path))
                raise FileNotFoundError(errno.ENOENT, "blocked network call", str(path))
            return real(path, *args, **kwargs)
        return call

    for module, name in ((os, "stat"), (os, "lstat"), (os, "scandir"), (os.path, "realpath")):
        monkeypatch.setattr(module, name, guard(getattr(module, name)))
    return touched


@pytest.mark.parametrize(("agent_id", "command", "variable"), [
    ("claude", None, "CLAUDE_CONFIG_DIR"), ("codex", None, "CODEX_HOME"), ("grok", None, "GROK_HOME"),
    ("opencode", None, "XDG_CONFIG_HOME"), ("devin", None, "APPDATA"), ("pi", None, "PI_CODING_AGENT_DIR"),
    ("hermes", None, "HERMES_HOME"), ("hermes-default", "hermes", "HERMES_HOME"), ("kimi", "kimi", "KIMI_CODE_HOME"),
    ("droid", "droid", "FACTORY_HOME_OVERRIDE"), ("gemini", "gemini", "GEMINI_CLI_HOME"),
    ("prime-agent", "prime-agent", "PRIME_AGENT_CODING_AGENT_DIR"),
])
def test_a_home_variable_on_a_network_share_is_shown_but_never_opened(world, monkeypatch, share_calls, agent_id, command, variable):
    if command:
        world["docs"][agent_id] = _doc(agent_id, command)
    monkeypatch.setenv(variable, NAS)
    body = hi.view(agent_id)
    assert share_calls == []
    remote = [f for f in body["files"] if f["path"].startswith("\\\\")]
    assert remote, body
    assert all((f["exists"], f["text"], f["ignored"]) == (None, None, hi.NETWORK) for f in remote)


@pytest.mark.parametrize("linked", [".claude", ".claude/rules/share"])
def test_a_link_that_leads_to_a_network_share_is_not_followed(world, monkeypatch, linked):
    from backend.accounts import store as accounts

    team = world["home"] / "team"
    _write(team / "CLAUDE.md", "Shared.")
    _write(team / "shared.md", "Team rule.")
    link = world["home"] / linked
    _link_dir(link, team)
    real = accounts._link_target
    monkeypatch.setattr(accounts, "_link_target", lambda p: NAS if Path(p) == link else real(p))
    texts = [f["text"] for f in _files("claude") if f["text"]]
    assert texts == []


HOME_CLAUDE = "Also loaded when Claude Code works in a folder under your home folder."


def test_claude_follows_its_config_folder_and_also_loads_the_home_file(world, monkeypatch):
    own = world["home"] / "work-claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(own))
    _write(own / "CLAUDE.md", "Work account.")
    # 홈의 파일은 있을 때만 줄이 선다 - 없는 후보 줄에 들지 않는다
    assert [(f["path"], f["exists"], f["text"]) for f in _files("claude")] == [
        ("~/work-claude/CLAUDE.md", True, "Work account."), ("~/work-claude/rules/*.md", False, None)]
    # 홈 아래 폴더에서 일하면 Claude Code 는 위 폴더들의 `.claude/CLAUDE.md` 를 프로젝트 지시로 싣는다 - 홈의 `~/.claude/CLAUDE.md` 도 그 하나다
    _write(world["home"] / ".claude" / "CLAUDE.md", "Home instructions.")
    files = _files("claude")
    assert [f["path"] for f in files] == ["~/work-claude/CLAUDE.md", "~/work-claude/rules/*.md", "~/.claude/CLAUDE.md"]
    assert (files[0]["when"], files[2]["label"], files[2]["text"], files[2]["when"]) == (
        None, "Home folder instructions", "Home instructions.", HOME_CLAUDE)
    assert {"id": "claude", "name": "Claude Code"} in _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]


def test_claude_with_its_default_folder_named_explicitly_has_no_second_row(world, monkeypatch):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Home instructions.")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world["home"] / ".claude") + os.sep)
    assert [f["path"] for f in _files("claude")] == ["~/.claude/CLAUDE.md", "~/.claude/rules/*.md"]


def test_a_file_behind_a_linked_folder_shows_the_path_the_cli_opens(world):
    real = world["home"] / "dotfiles" / "claude"
    _write(real / "CLAUDE.md", "Linked instructions.")
    _link_dir(world["home"] / ".claude", real)
    first = _files("claude")[0]
    assert (first["path"], first["text"]) == ("~/.claude/CLAUDE.md", "Linked instructions.")


def test_codex_reads_the_override_in_place_of_agents_md(world):
    base = world["home"] / ".codex"
    _write(base / "AGENTS.md", "Everyday rules.")
    assert [(f["path"], f["exists"], f["text"], f["skippedFor"]) for f in _files("codex")] == [
        ("~/.codex/AGENTS.override.md", False, None, None),
        ("~/.codex/AGENTS.md", True, "Everyday rules.", None),
    ]
    _write(base / "AGENTS.override.md", "Today's rules.")
    override, plain = _files("codex")
    assert (override["text"], override["skippedFor"]) == ("Today's rules.", None)
    assert (plain["exists"], plain["text"], plain["skippedFor"], plain["bytes"]) == (True, None, "~/.codex/AGENTS.override.md", len("Everyday rules."))


def test_an_empty_codex_override_is_skipped_and_does_not_hide_agents_md(world, monkeypatch):
    base = world["home"] / ".codex"
    _write(base / "AGENTS.override.md", "  \n")
    _write(base / "AGENTS.md", "Everyday rules.")
    override, plain = _files("codex")
    assert (override["exists"], override["text"], override["skippedFor"], override["ignored"]) == (
        True, None, None, "Codex skips it because it is empty.")
    assert (plain["text"], plain["skippedFor"]) == ("Everyday rules.", None)
    # Pi 는 처음으로 있는 한 편을 읽는다(빈 편이라도) - 같은 폴더를 쓰면 빈 override 가 이기고, Codex 는 그 편을 읽는 쪽이 아니다
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(base))
    pi = _by_path("pi")
    assert (pi["~/.codex/AGENTS.override.md"]["ignored"], pi["~/.codex/AGENTS.override.md"]["sharedWith"]) == (None, [])
    assert pi["~/.codex/AGENTS.md"]["skippedFor"] == "~/.codex/AGENTS.override.md"


def test_opencode_reads_its_own_file_when_it_exists_even_empty(world):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    _write(world["home"] / ".config" / "opencode" / "AGENTS.md", "")
    files = _by_path("opencode")
    assert files["~/.claude/CLAUDE.md"]["skippedFor"] == "~/.config/opencode/AGENTS.md"
    assert (files["~/.config/opencode/AGENTS.md"]["exists"], files["~/.config/opencode/AGENTS.md"]["ignored"]) == (True, None)


@pytest.mark.parametrize("flag", ["OPENCODE_DISABLE_CLAUDE_CODE_PROMPT", "OPENCODE_DISABLE_CLAUDE_CODE"])
def test_opencode_does_not_read_claude_codes_file_when_its_switch_is_on(world, monkeypatch, flag):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    monkeypatch.setenv(flag, "1")
    assert [f["path"] for f in _files("opencode")] == ["~/.config/opencode/AGENTS.md"]
    assert [row["id"] for row in _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]] == ["claude", "devin"]


def test_hermes_reads_the_soul_and_memories_of_its_profile(world):
    profile = _hermes_home(world["home"])
    _write(profile / "SOUL.md", "You are Hermes.")
    _write(profile / "memories" / "USER.md", "Lives in Seoul.")
    _write(profile.parent / "librarian" / "SOUL.md", "Another profile.")
    files = _files("hermes")
    assert [(f["label"], f["exists"], f["text"]) for f in files] == [
        ("Soul", True, "You are Hermes."), ("Memory", False, None), ("About you", True, "Lives in Seoul.")]
    assert files[0]["path"].endswith("/profiles/personal/SOUL.md") and files[0]["path"].startswith("~/")


def test_grok_reads_the_claude_code_file_through_its_compatibility(world, monkeypatch):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    grok_home = world["home"] / "grok-home"
    monkeypatch.setenv("GROK_HOME", str(grok_home))
    _write(grok_home / "rules" / "one.md", "Grok rule.")
    files = _files("grok")
    assert [(f["label"], f["path"], f["text"]) for f in files] == [
        ("User instructions", "~/grok-home/AGENTS.md", None),
        ("Rule", "~/grok-home/rules/one.md", "Grok rule."),
        ("Claude Code instructions", "~/.claude/CLAUDE.md", "Shared instructions."),
    ]


def test_a_shared_file_names_the_other_agents_that_read_it(world):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    claude, devin, opencode = {"id": "claude", "name": "Claude Code"}, {"id": "devin", "name": "Devin"}, {"id": "opencode", "name": "OpenCode"}
    assert _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"] == [claude, devin, opencode]
    assert _by_path("claude")["~/.claude/CLAUDE.md"]["sharedWith"] == [{"id": "grok", "name": "Grok"}, devin, opencode]
    # OpenCode 는 자기 AGENTS.md 가 생기면 Claude Code 의 파일을 읽지 않는다 - 같이 읽는 쪽에서 빠진다
    _write(world["home"] / ".config" / "opencode" / "AGENTS.md", "OpenCode's own.")
    assert _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"] == [claude, devin]
    opencode = _by_path("opencode")
    assert opencode["~/.claude/CLAUDE.md"]["skippedFor"] == "~/.config/opencode/AGENTS.md"
    assert opencode["~/.config/opencode/AGENTS.md"]["sharedWith"] == []


ISOLATION = ("In agent teams and runs, this agent starts in an isolated home that doesn't load these files. "
             "Nabla gives it its own instructions instead. Chat doesn't run it.")


@pytest.mark.parametrize("command", ["claude", "codex", "grok", "agy"])
def test_an_isolated_agent_says_its_runs_do_not_load_these_files(world, command):
    world["docs"]["made"] = {**_doc("made", command), "provenance": {"source": "form"}}
    assert hi.view("made")["isolation"] == ISOLATION
    world["docs"]["made"]["harness_mode"] = "inherit"
    assert hi.view("made")["isolation"] is None


def test_a_harness_whose_runs_keep_the_real_home_has_no_isolation_line(world):
    # Kimi 는 KIMI_CODE_HOME 만 옮겨 `~/.agents/AGENTS.md` 가 남는다 - Hermes · OpenCode 는 D721 부터 격리 홈이 있다
    world["docs"]["kimi"] = {**_doc("kimi", "kimi", "Kimi"), "harness_mode": "isolated"}
    assert hi.view("kimi")["isolation"] is None
    world["docs"]["hermes"]["harness_mode"] = "isolated"
    assert hi.view("hermes")["isolation"] is not None


def test_an_isolated_agent_is_not_counted_as_reading_a_shared_file(world):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    world["docs"]["team-claude"] = {**_doc("team-claude", "claude", "Team Claude"), "harness_mode": "isolated"}
    assert [row["id"] for row in _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]] == ["claude", "devin", "opencode"]


def test_a_large_file_is_cut_at_the_cap_without_a_broken_character(world):
    cap = hi.MAX_TEXT_BYTES
    text = "a" + "ä" * (cap // 2 + 10)                    # 한 글자가 2바이트라 상한이 글자 한가운데에 떨어진다
    _write(world["home"] / ".claude" / "CLAUDE.md", text)
    first = _files("claude")[0]
    assert first["truncated"] is True and first["bytes"] == len(text.encode("utf-8"))
    assert first["text"] == text[:len(first["text"])] and len(first["text"].encode("utf-8")) == cap - 1
    _write(world["home"] / ".claude" / "CLAUDE.md", "\ufeffSmall.")
    small = _files("claude")[0]
    assert (small["text"], small["truncated"]) == ("Small.", False)


def test_an_api_agent_has_no_file_and_its_note_names_the_identity_line(world):
    assert hi.view("deepseek") == {"agent_id": "deepseek", "name": None, "family": None, "files": [], "notShown": [], "isolation": None,
                                   "inherited_from": None,
                                   "note": "This agent has no instruction file. Nabla sends it a short line saying it runs on Nabla, followed by Nabla's prompt below."}


def test_cursor_says_where_it_reads_instructions_instead(world):
    body = hi.view("cursor")
    assert (body["name"], body["files"]) == ("Cursor", [])
    assert body["note"] == "Cursor has no user-level instruction file. It reads AGENTS.md and .cursor/rules in project folders."


def test_an_unknown_cli_and_a_wsl_agent_say_why_nothing_is_shown(world):
    assert hi.view("mystery")["note"] == "Nabla doesn't know where this CLI keeps its instructions."
    assert hi.view("mystery")["files"] == []
    assert hi.view("wsl-claude")["files"] == []
    assert "WSL" in hi.view("wsl-claude")["note"]


def test_pi_is_found_by_its_command_and_its_system_md_replaces_the_builtin_prompt(world):
    base = world["home"] / ".pi" / "agent"
    _write(base / "AGENTS.md", "Pi rules.")
    body = hi.view("pi")
    assert (body["name"], body["family"]) == ("Pi", "pi")
    assert [(f["path"], f["exists"]) for f in body["files"]] == [
        ("~/.pi/agent/SYSTEM.md", False), ("~/.pi/agent/APPEND_SYSTEM.md", False), ("~/.pi/agent/AGENTS.override.md", False),
        ("~/.pi/agent/AGENTS.md", True), ("~/.pi/agent/CLAUDE.md", False)]
    assert body["note"] == "Pi also uses its own built-in prompt, which it does not show."
    _write(base / "SYSTEM.md", "Replace everything.")
    assert hi.view("pi")["note"] == "Pi uses SYSTEM.md in place of its built-in prompt."


def test_pi_is_also_found_by_its_catalog_row(world, monkeypatch):
    world["docs"]["pi-work"] = _doc("pi-work", "node")
    monkeypatch.setattr(roster, "harness_row", lambda doc, *a, **k: {"id": "pi"} if doc.get("id") == "pi-work" else None)
    assert hi.view("pi-work")["family"] == "pi"


def test_every_harness_the_inventory_knows_has_a_row(world):
    assert set(harness_inventory._FAMILIES) <= set(hi.HARNESSES)


def test_reading_writes_nothing_in_the_home(world):
    home = world["home"]
    _write(home / ".claude" / "CLAUDE.md", "Shared instructions.")
    _write(home / ".codex" / "AGENTS.md", "Everyday rules.")
    def tree():
        return {p: p.read_bytes() if p.is_file() else None for p in home.rglob("*")}

    before = tree()
    for agent_id in world["docs"]:
        hi.view(agent_id)
    assert tree() == before


def test_an_unusable_account_folder_is_a_note_not_an_error(world):
    world["docs"]["claude-work"] = {**_doc("claude-work", "claude"),
                                    "engine": {"model_id": "claude-work", "command": "claude", "env": {"CLAUDE_CONFIG_DIR": "relative\\claude"}}}
    body = hi.view("claude-work")
    assert (body["files"], body["note"]) == ([], "Account config directory must be an absolute local directory")


@pytest.mark.parametrize("damage, reason", [
    ({"label": ""}, "Account label must be 1-80 characters"),
    ({"vendor": "grok"}, "Accounts support Claude Code, Codex and Kimi Code"),
    ({"credentials_ref": "elsewhere"}, "Credential reference must point to the account's native credential file"),
    ({"extra": 1}, "Account requires vendor, label, config_dir and credentials_ref"),
])
def test_a_damaged_account_says_what_is_wrong_with_it(world, damage, reason):
    folder = str(world["home"] / ".claude-work")
    account = {"vendor": "claude", "label": "Work", "config_dir": folder, "credentials_ref": str(Path(folder) / ".credentials.json")}
    world["docs"]["claude-work"] = {**_doc("claude-work", "claude"), "account": {**account, **damage}}
    assert hi.view("claude-work")["note"] == reason


def test_what_nabla_could_not_read_is_said_and_the_rest_stays_in_the_log(world, monkeypatch, caplog):
    from backend.harness_inventory.context import InventoryError

    def fails(error):
        def raising(*args, **kwargs):
            raise error
        monkeypatch.setattr(harness_inventory, "_ctx", raising)
        return hi.view("claude")["note"]

    said = "The agent declares a dsh profile name Nabla won't pass to dsh"
    assert fails(InventoryError(said, diagnostic="private")) == said
    with caplog.at_level("WARNING"):
        assert fails(ValueError("private diagnostic")) == "Nabla couldn't determine this agent's settings location."
    assert "private diagnostic" in caplog.text


def test_a_settings_folder_that_cannot_be_read_is_a_note_not_an_error(world, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(harness_inventory, "_ctx", denied)
    body = hi.view("claude")
    assert (body["files"], body["note"]) == ([], "Nabla couldn't read this agent's settings (PermissionError).")


def test_a_broken_roster_entry_does_not_break_other_agents_views(world):
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    world["docs"]["broken"] = {"id": "broken", "name": "Broken", "runtime": "cli", "engine": "not a mapping"}
    shared = _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]
    assert [row["id"] for row in shared] == ["claude", "devin", "opencode"]


def test_one_view_reads_the_model_list_once(world, tmp_path, monkeypatch):
    from backend import availability

    root = tmp_path / "root"
    (root / "registry").mkdir(parents=True)
    rows = [{"id": doc["engine"]["model_id"], "interface": "api", "api": {"format": "openai"}} for doc in world["docs"].values()]
    (root / "registry" / "models.json").write_bytes(json.dumps(rows).encode("utf-8"))
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(roster, "model_entry", _MODEL_ENTRY)
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")      # 같이 읽는 쪽을 세려고 로스터의 모든 에이전트를 푼다
    reads = []
    real = availability.enrich_models
    monkeypatch.setattr(availability, "enrich_models", lambda batch: reads.append(1) or real(batch))
    assert hi.view("grok")["files"]
    assert len(reads) == 1


def test_a_missing_agent_is_a_key_error(world):
    with pytest.raises(KeyError):
        hi.view("nobody")


# ── 2차 검토(r2) ────────────────────────────────────────────────────────────────

def test_files_that_are_not_rules_do_not_use_up_the_entry_cap(world, monkeypatch):
    """`.md` 가 아닌 항목 수천이 뒤의 규칙을 "0 more" 로 지우지 않는다 - 상한은 들어간 폴더와 `*.md` 만 센다."""
    monkeypatch.setattr(hi, "MAX_FOLDER_ENTRIES", 8)
    rules = world["home"] / ".claude" / "rules"
    _write(rules / "a-safety.md", "Rule.")
    for i in range(20):
        _write(rules / "b-pics" / f"p{i:02}.png", "x")
    _write(rules / "c-late.md", "Rule.")
    assert _rule_paths() == ["~/.claude/rules/a-safety.md", "~/.claude/rules/c-late.md"]
    assert hi.view("claude")["notShown"] == []


def test_a_studio_agent_that_inherits_its_base_layer_runs_in_chat_and_counts_as_a_reader(world):
    """명세 v2 의 `base_layer: inherit` 편은 팀에서 격리지만 Chat 은 그 계정 홈으로 돌린다(`chat_engine._build` 의 규칙)."""
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    world["docs"]["studio"] = {**_doc("studio", "claude", "Studio Claude"), "schema": roster.SPEC_VERSION,
                               "provenance": {"source": "form", "origin": "Builder Studio"}, "harness": {"base_layer": "inherit"}}
    isolation = hi.view("studio")["isolation"]
    assert isolation is not None and "Chat" not in isolation
    assert "studio" in [row["id"] for row in _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]]


@pytest.mark.skipif(sys.platform != "win32", reason="extended-length paths are a Windows form")
def test_an_extended_length_local_path_is_not_called_a_network_folder(world, monkeypatch):
    config = world["home"] / "claude-config"
    _write(config / "CLAUDE.md", "Mine.")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "\\?\\" + str(config))
    mine = [f for f in _files("claude") if "claude-config" in f["path"] and f["path"].endswith("CLAUDE.md")]
    # 확장 접두사의 로컬 경로는 원격이 아니다 - 예전에는 "network folder" 로 잘못 읽혔다(검토 r2). 그 꼴의 파일 열기는 다루지 않는다
    assert [f["ignored"] for f in mine] == [None]


def test_when_the_first_file_of_a_group_is_on_a_share_the_next_is_not_counted_as_read(world, monkeypatch, share_calls):
    """OpenCode 의 자기 파일이 공유 위에 있으면 Claude Code 의 파일로 물러나는지 알 수 없다 - 읽는다고 그리지 않고 같이 읽는 쪽에도 세지 않는다."""
    _write(world["home"] / ".claude" / "CLAUDE.md", "Shared instructions.")
    monkeypatch.setenv("XDG_CONFIG_HOME", NAS)
    fallback = _by_path("opencode")["~/.claude/CLAUDE.md"]
    assert fallback["exists"] is True and "network folder" in (fallback["ignored"] or "")
    assert share_calls == []
    assert "opencode" not in [row["id"] for row in _by_path("grok")["~/.claude/CLAUDE.md"]["sharedWith"]]
